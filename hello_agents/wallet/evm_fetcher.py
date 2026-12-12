"""EVM 链余额：原生 + 预置/环境 ERC20；Alchemy RPC 时可用 alchemy_getTokenBalances 发现持仓。"""

from __future__ import annotations

from decimal import Decimal
import os
from typing import Any, Dict, List, Optional, Tuple

import requests

from .balance_types import ChainId, ChainBalance, NativeBalance, TokenBalance
from .evm_token_logos import native_logo_uri, token_logo_uri
from .evm_tokens import merged_contract_addresses, preset_map_for_chain
from .fetcher import ChainBalanceFetcher

# 链 -> 原生代币符号
NATIVE_SYMBOL: dict[ChainId, str] = {
    ChainId.ETHEREUM: "ETH",
    ChainId.BSC: "BNB",
    ChainId.POLYGON: "MATIC",
}

# ERC20 balanceOf(address)
BALANCE_OF_SELECTOR = "0x70a08231"
# decimals()
DECIMALS_SELECTOR = "0x313ce567"


def _wei_to_human(wei: int, decimals: int = 18) -> str:
    if wei == 0:
        return "0"
    scale = Decimal(10) ** max(0, int(decimals))
    text = format(Decimal(wei) / scale, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _encode_address(addr: str) -> str:
    a = addr.lower().replace("0x", "")
    return a.zfill(64)


def _is_alchemy_error_balance(hex_str: str) -> bool:
    """Alchemy 用 max uint256 表示该 token 查询失败。"""
    if not hex_str or hex_str == "0x":
        return True
    try:
        v = int(hex_str, 16)
        return v >= 2**256 - 1
    except ValueError:
        return True


class EVMBalanceFetcher(ChainBalanceFetcher):
    """EVM：原生 + 预置 ERC20；RPC 为 Alchemy 时自动用索引类方法拉全量 ERC20。"""

    def __init__(
        self,
        chain_id: ChainId,
        rpc_url: str,
        timeout: int = 15,
        token_contracts: List[str] | None = None,
    ):
        if chain_id not in NATIVE_SYMBOL:
            raise ValueError(f"不支持的 EVM 链: {chain_id}")
        self._chain_id = chain_id
        self._rpc_url = rpc_url.rstrip("/")
        self._timeout = timeout
        self._token_contracts = token_contracts or []
        self._max_alchemy = max(
            1, min(500, int(os.environ.get("EVM_ALCHEMY_MAX_TOKENS", "100")))
        )
        self._disable_presets = os.environ.get("EVM_ERC20_PRESETS", "1").strip() in (
            "0",
            "false",
            "no",
        )

    @property
    def chain_id(self) -> ChainId:
        return self._chain_id

    def _rpc(self, method: str, params: List[Any]) -> Any:
        try:
            resp = requests.post(
                self._rpc_url,
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                timeout=self._timeout,
            )
            resp.raise_for_status()
            data = resp.json()
        except requests.RequestException:
            raise RuntimeError(
                "[WALLET_RPC_UNAVAILABLE] 链上节点暂时不可用，请稍后重试。"
            ) from None
        except (TypeError, ValueError):
            raise RuntimeError(
                "[WALLET_RPC_INVALID_RESPONSE] 链上节点返回无效数据，请稍后重试。"
            ) from None
        if not isinstance(data, dict):
            raise RuntimeError(
                "[WALLET_RPC_INVALID_RESPONSE] 链上节点返回无效数据，请稍后重试。"
            )
        if "error" in data:
            raise RuntimeError(
                "[WALLET_RPC_REJECTED] 链上节点拒绝了余额查询，请稍后重试。"
            )
        return data.get("result")

    def _fetch_balance_of(self, contract: str, holder: str) -> int:
        data_hex = BALANCE_OF_SELECTOR + _encode_address(holder)
        result = self._rpc("eth_call", [{"to": contract, "data": data_hex}, "latest"])
        if not result or result == "0x":
            return 0
        return int(result, 16)

    def _fetch_decimals_rpc(self, contract: str) -> int:
        try:
            result = self._rpc(
                "eth_call", [{"to": contract, "data": DECIMALS_SELECTOR}, "latest"]
            )
            if not result or result == "0x":
                return 18
            d = int(result, 16)
            if d < 0 or d > 36:
                return 18
            return d
        except Exception:
            return 18

    def _resolve_decimals(
        self,
        contract: str,
        preset: Dict[str, Tuple[str, int]],
        cache: Dict[str, int],
    ) -> int:
        key = contract.lower()
        if key in cache:
            return cache[key]
        if key in preset:
            cache[key] = preset[key][1]
            return cache[key]
        d = self._fetch_decimals_rpc(contract)
        cache[key] = d
        return d

    def _token_balance_row(
        self,
        contract: str,
        amount: int,
        preset: Dict[str, Tuple[str, int]],
        dec_cache: Dict[str, int],
    ) -> TokenBalance:
        dec = self._resolve_decimals(contract, preset, dec_cache)
        sym = ""
        pk = contract.lower()
        if pk in preset:
            sym = preset[pk][0]
        logo = token_logo_uri(self._chain_id, contract)
        nm = sym if sym else ""
        return TokenBalance(
            mint=contract,
            symbol=sym,
            name=nm,
            decimals=dec,
            amount_raw=str(amount),
            amount_human=_wei_to_human(amount, dec),
            logo_uri=logo,
        )

    def _fetch_alchemy_pairs(self, user_address: str) -> Optional[List[Tuple[str, int]]]:
        try:
            raw = self._rpc("alchemy_getTokenBalances", [user_address, "erc20"])
        except Exception:
            return None
        if not isinstance(raw, dict):
            return None
        tbs = raw.get("tokenBalances")
        if not isinstance(tbs, list):
            return None
        out: List[Tuple[str, int]] = []
        for item in tbs:
            if not isinstance(item, dict):
                continue
            ca = item.get("contractAddress")
            tb = item.get("tokenBalance")
            if not ca or not tb:
                continue
            if _is_alchemy_error_balance(str(tb)):
                continue
            try:
                amt = int(str(tb), 16)
            except ValueError:
                continue
            if amt == 0:
                continue
            out.append((ca, amt))
        preset = preset_map_for_chain(self._chain_id)
        out.sort(
            key=lambda item: (item[0].lower() in preset, item[1]),
            reverse=True,
        )
        return out[: self._max_alchemy]

    def _merged_contracts(self) -> List[str]:
        return merged_contract_addresses(
            self._chain_id,
            self._token_contracts,
            include_presets=not self._disable_presets,
        )

    def fetch(self, address: str) -> ChainBalance:
        raw_balance = self._rpc("eth_getBalance", [address, "latest"])
        wei = int(raw_balance, 16)
        symbol = NATIVE_SYMBOL[self._chain_id]
        native = NativeBalance(
            symbol=symbol,
            amount_raw=str(wei),
            amount_human=_wei_to_human(wei),
            decimals=18,
            logo_uri=native_logo_uri(self._chain_id),
        )

        preset = preset_map_for_chain(self._chain_id)
        dec_cache: Dict[str, int] = {}
        tokens: List[TokenBalance] = []

        use_alchemy = "alchemy.com" in self._rpc_url.lower()
        if use_alchemy:
            pairs = self._fetch_alchemy_pairs(address)
            if pairs is not None:
                for contract, amount in pairs:
                    tokens.append(
                        self._token_balance_row(contract, amount, preset, dec_cache)
                    )
                return ChainBalance(
                    chain_id=self._chain_id,
                    address=address,
                    native=native,
                    tokens=tokens,
                )

        contracts = self._merged_contracts()
        for contract in contracts:
            try:
                amount = self._fetch_balance_of(contract, address)
                if amount == 0:
                    continue
                tokens.append(
                    self._token_balance_row(contract, amount, preset, dec_cache)
                )
            except Exception:
                continue

        return ChainBalance(
            chain_id=self._chain_id,
            address=address,
            native=native,
            tokens=tokens,
        )

"""Async Jupiter Tokens V2 and Swap V2 adapter."""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import time
from typing import Any, Dict, List, Optional

import httpx

from hello_agents.infrastructure.http_client import get_http_limits


SOL_MINT = "So11111111111111111111111111111111111111112"
_logger = logging.getLogger(__name__)


class JupiterError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        payload: Any = None,
        code: str | None = None,
        provider: str = "jupiter",
    ):
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload
        self.code = code
        self.provider = provider


class JupiterClient:
    def __init__(
        self,
        *,
        api_key: str | None = None,
        swap_base_url: str | None = None,
        tokens_base_url: str | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        self.api_key = (api_key if api_key is not None else os.getenv("JUPITER_API_KEY", "")).strip()
        self.swap_base_url = (
            swap_base_url or os.getenv("JUPITER_SWAP_V2_URL") or "https://api.jup.ag/swap/v2"
        ).rstrip("/")
        self.tokens_base_url = (
            tokens_base_url or os.getenv("JUPITER_TOKENS_V2_URL") or "https://api.jup.ag/tokens/v2"
        ).rstrip("/")
        self.timeout_seconds = timeout_seconds or float(os.getenv("JUPITER_TIMEOUT_SECONDS", "15"))
        self.solana_rpc_url = (
            os.getenv("SOLANA_RPC_URL") or "https://api.mainnet-beta.solana.com"
        ).strip()
        self._client = self._new_http_client()
        self._retired_clients: List[httpx.AsyncClient] = []
        self._client_in_flight: Dict[int, int] = {}
        self._client_recovery_lock = asyncio.Lock()
        self._dex_filter: tuple[float, frozenset[str], str] | None = None
        self.referral_account = os.getenv("TOKENLYFY_REFERRAL_ACCOUNT", "").strip()
        try:
            self.referral_fee_bps = int(os.getenv("TOKENLYFY_REFERRAL_FEE_BPS", "0") or "0")
        except ValueError:
            self.referral_fee_bps = 0
        if self.referral_account or self.referral_fee_bps != 0:
            _logger.warning(
                "jupiter_referral_disabled reason=semantic_policy_unsupported"
            )

    @property
    def referral_enabled(self) -> bool:
        return False

    @property
    def headers(self) -> Dict[str, str]:
        return {"x-api-key": self.api_key} if self.api_key else {}

    async def search_tokens(self, query: str) -> List[Dict[str, Any]]:
        data = await self._request(
            "GET",
            f"{self.tokens_base_url}/search",
            params={"query": query},
            retry_read_once=True,
        )
        if not isinstance(data, list):
            raise JupiterError("Jupiter Tokens V2 返回格式异常", payload=data)
        return [row for row in data if isinstance(row, dict)]

    async def category(
        self,
        category: str = "toporganicscore",
        interval: str = "1h",
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        if category not in {"toporganicscore", "toptraded", "toptrending"}:
            raise ValueError("unsupported token category")
        if interval not in {"5m", "1h", "6h", "24h"}:
            raise ValueError("unsupported category interval")
        data = await self._request(
            "GET",
            f"{self.tokens_base_url}/{category}/{interval}",
            params={"limit": max(1, min(int(limit), 100))},
            # Leave enough room inside the public discovery deadline for one
            # clean-connection retry when a pooled keep-alive socket stalls.
            timeout=self._discovery_attempt_timeout_seconds(),
            retry_read_once=True,
        )
        if not isinstance(data, list):
            raise JupiterError("Jupiter Tokens V2 返回格式异常", payload=data)
        return [row for row in data if isinstance(row, dict)]

    async def order(
        self,
        *,
        input_mint: str,
        output_mint: str,
        amount: str,
        taker: Optional[str] = None,
        slippage_bps: Optional[int] = None,
        exclude_dexes: tuple[str, ...] = (),
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "inputMint": input_mint,
            "outputMint": output_mint,
            "amount": amount,
            # The independent validator supports only this router family.
            "excludeRouters": "jupiterz,dflow,okx",
            "swapMode": "ExactIn",
        }
        excluded = set(filter(None, (await self._unsupported_dexes()).split(",")))
        # Per-request exclusions only narrow the existing policy. Do not cache
        # a failed variant as a global ban on that DEX or another wallet's pair.
        excluded.update(exclude_dexes)
        params["excludeDexes"] = ",".join(sorted(excluded))
        if taker:
            from .semantic_validation import MAX_NETWORK_FEE, SIGNATURE_FEE_LAMPORTS

            params["taker"] = taker
            # Bound the provider's automatic priority fee before assembly. Leave
            # one lamport for compute-unit price rounding; the binary validator
            # independently checks the total fee, including the signature fee.
            params["priorityFeeLamports"] = MAX_NETWORK_FEE - SIGNATURE_FEE_LAMPORTS - 1
            params["broadcastFeeType"] = "maxCap"
        params["slippageBps"] = slippage_bps if slippage_bps is not None else 50
        if self.referral_enabled:
            params["referralAccount"] = self.referral_account
            params["referralFee"] = self.referral_fee_bps
        data = await self._request("GET", f"{self.swap_base_url}/order", params=params)
        if not isinstance(data, dict):
            raise JupiterError("Jupiter Swap V2 返回格式异常", payload=data)
        return data

    async def _unsupported_dexes(self) -> str:
        """Request supported routes; the binary verifier remains authoritative."""
        from .semantic_validation import supported_dex_labels

        active_labels = supported_dex_labels()
        if (
            self._dex_filter
            and time.monotonic() < self._dex_filter[0]
            and self._dex_filter[1] == active_labels
        ):
            return self._dex_filter[2]

        data = await self._request("GET", f"{self.swap_base_url}/program-id-to-label")
        if not isinstance(data, dict) or not data or not all(isinstance(v, str) for v in data.values()):
            raise JupiterError("Jupiter DEX 列表返回格式异常")
        excluded = ",".join(sorted(set(data.values()) - active_labels))
        self._dex_filter = (time.monotonic() + 300, active_labels, excluded)
        return excluded

    async def execute(
        self,
        *,
        signed_transaction: str,
        request_id: str,
        last_valid_block_height: Optional[int] = None,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "signedTransaction": signed_transaction,
            "requestId": request_id,
        }
        if last_valid_block_height is not None:
            # Swap V2 /execute expects a string, even when /order or our
            # persisted record represents the block height as an integer.
            body["lastValidBlockHeight"] = str(last_valid_block_height)
        data = await self._request("POST", f"{self.swap_base_url}/execute", json=body)
        if not isinstance(data, dict):
            raise JupiterError("Jupiter Swap V2 执行返回格式异常", payload=data)
        return data

    async def signature_status(self, signature: str, *, min_context_slot: int = 0) -> Dict[str, Any] | None:
        """Return Solana's canonical status for a submitted transaction signature."""
        payload = await self._rpc(
            "getSignatureStatuses",
            [[signature], {"searchTransactionHistory": True}],
        )
        result = payload.get("result")
        context = result.get("context") if isinstance(result, dict) else None
        slot = context.get("slot") if isinstance(context, dict) else None
        values = result.get("value") if isinstance(result, dict) else None
        # An unavailable/malformed or lagging RPC is not evidence of absence.
        if (type(slot) is not int or slot < min_context_slot
                or not isinstance(values, list) or len(values) != 1):
            raise JupiterError("Solana 交易状态查询结果不完整", provider="solana_rpc")
        value = values[0]
        if value is not None and (not isinstance(value, dict) or "err" not in value):
            raise JupiterError("Solana 交易状态返回格式异常", provider="solana_rpc")
        return value

    async def expired_blockhash_slot(self, transaction: str, last_valid_block_height: Any) -> int | None:
        """Prove expiry using finalized chain state, never wall-clock quote TTL.

        Both the stored message's blockhash and its last-valid block height must
        be past validity. The caller must then recheck signature history at a
        context slot at least this new before concluding the swap did not land.
        """
        from solders.transaction import VersionedTransaction

        if type(last_valid_block_height) is not int or last_valid_block_height <= 0:
            return None
        try:
            tx = VersionedTransaction.from_bytes(base64.b64decode(transaction, validate=True))
        except (ValueError, TypeError):
            return None
        payload = await self._rpc("isBlockhashValid", [
            str(tx.message.recent_blockhash), {"commitment": "finalized"},
        ])
        result = payload.get("result")
        context = result.get("context") if isinstance(result, dict) else None
        slot = context.get("slot") if isinstance(context, dict) else None
        if (not isinstance(result, dict) or type(result.get("value")) is not bool
                or type(slot) is not int or slot < 0):
            raise JupiterError("Solana 区块哈希校验结果不完整", provider="solana_rpc")
        if result["value"]:
            return None
        height = (await self._rpc("getBlockHeight", [{
            "commitment": "finalized", "minContextSlot": slot,
        }])).get("result")
        if type(height) is not int or height < 0:
            raise JupiterError("Solana 区块高度返回格式异常", provider="solana_rpc")
        return slot if height > last_valid_block_height else None

    async def wallet_balance_atomic(self, wallet_address: str, mint: str) -> int:
        """Return the wallet's spendable input balance in atomic units."""

        if mint == SOL_MINT:
            payload = await self._rpc("getBalance", [wallet_address, {"commitment": "confirmed"}])
            return max(0, int((payload.get("result") or {}).get("value") or 0))
        payload = await self._rpc(
            "getTokenAccountsByOwner",
            [
                wallet_address,
                {"mint": mint},
                {"encoding": "jsonParsed", "commitment": "confirmed"},
            ],
        )
        total = 0
        for row in (payload.get("result") or {}).get("value") or []:
            try:
                token_amount = row["account"]["data"]["parsed"]["info"]["tokenAmount"]
                total += int(token_amount.get("amount") or 0)
            except (KeyError, TypeError, ValueError):
                continue
        return max(0, total)

    async def rpc_call(self, method: str, params: Optional[List[Any]] = None) -> Any:
        """Forward a single validated Solana JSON-RPC call and return its result field."""
        payload = await self._rpc(method, list(params or []))
        return payload.get("result")

    async def _rpc(self, method: str, params: List[Any]) -> Dict[str, Any]:
        client = self._client
        client_id = id(client)
        self._client_in_flight[client_id] = self._client_in_flight.get(client_id, 0) + 1
        try:
            response = await client.post(
                self.solana_rpc_url,
                json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            )
        except httpx.TimeoutException as exc:
            raise JupiterError(
                "Solana RPC 响应超时",
                status_code=504,
                code="UPSTREAM_TIMEOUT",
                provider="solana_rpc",
            ) from exc
        except httpx.HTTPError as exc:
            raise JupiterError("Solana RPC 请求失败", provider="solana_rpc") from exc
        finally:
            remaining_refs = self._client_in_flight.get(client_id, 1) - 1
            if remaining_refs <= 0:
                self._client_in_flight.pop(client_id, None)
            else:
                self._client_in_flight[client_id] = remaining_refs
        try:
            payload = response.json()
        except ValueError as exc:
            raise JupiterError("Solana RPC 返回非 JSON 数据", provider="solana_rpc") from exc
        if response.is_error or payload.get("error"):
            raise JupiterError(
                str(payload.get("error") or response.text[:500]),
                status_code=response.status_code,
                payload=payload,
                provider="solana_rpc",
            )
        return payload

    async def aclose(self) -> None:
        clients = [self._client, *self._retired_clients]
        self._retired_clients = []
        seen: set[int] = set()
        for client in clients:
            identity = id(client)
            if identity in seen:
                continue
            seen.add(identity)
            await client.aclose()

    def _new_http_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=self.timeout_seconds,
            limits=get_http_limits(),
        )

    def _discovery_attempt_timeout_seconds(self) -> float:
        raw = os.getenv("JUPITER_DISCOVERY_ATTEMPT_TIMEOUT_SECONDS", "2.5")
        try:
            configured = float(raw)
        except (TypeError, ValueError):
            configured = 2.5
        return max(0.25, min(configured, self.timeout_seconds, 3.0))

    async def _promote_recovered_client(
        self,
        failed_client: httpx.AsyncClient,
        recovered_client: httpx.AsyncClient,
    ) -> None:
        """Replace a stalled read client without interrupting concurrent requests."""
        stale_idle: List[httpx.AsyncClient] = []
        async with self._client_recovery_lock:
            if self._client is failed_client:
                self._client = recovered_client
                remaining: List[httpx.AsyncClient] = []
                for retired in self._retired_clients:
                    if retired is not failed_client and self._client_in_flight.get(id(retired), 0) <= 0:
                        stale_idle.append(retired)
                    else:
                        remaining.append(retired)
                remaining.append(failed_client)
                self._retired_clients = remaining
            else:
                stale_idle.append(recovered_client)
        for client in stale_idle:
            await client.aclose()

    async def _request(self, method: str, url: str, **kwargs: Any) -> Any:
        retry_read_once = bool(kwargs.pop("retry_read_once", False))
        headers = dict(self.headers)
        headers.update(kwargs.pop("headers", {}) or {})
        failed_client = self._client
        client_id = id(failed_client)
        self._client_in_flight[client_id] = self._client_in_flight.get(client_id, 0) + 1
        try:
            response = await failed_client.request(method, url, headers=headers, **kwargs)
        except httpx.HTTPError as first_exc:
            if method.upper() != "GET" or not retry_read_once:
                self._raise_request_error(first_exc)
            recovered_client = self._new_http_client()
            promoted = False
            try:
                try:
                    response = await recovered_client.request(method, url, headers=headers, **kwargs)
                except httpx.HTTPError as retry_exc:
                    self._raise_request_error(retry_exc)
                await self._promote_recovered_client(failed_client, recovered_client)
                promoted = True
            finally:
                if not promoted:
                    await recovered_client.aclose()
        finally:
            remaining_refs = self._client_in_flight.get(client_id, 1) - 1
            if remaining_refs <= 0:
                self._client_in_flight.pop(client_id, None)
            else:
                self._client_in_flight[client_id] = remaining_refs
        payload: Any
        try:
            payload = response.json()
        except ValueError:
            payload = response.text[:1000]
        if response.is_error:
            if response.status_code in (401, 403) and not self.api_key:
                message = "Jupiter API 拒绝访问，请配置 JUPITER_API_KEY"
            elif isinstance(payload, dict):
                message = str(payload.get("error") or payload.get("message") or payload)
            else:
                message = str(payload)
            lower_message = message.lower()
            if response.status_code == 429 or "too many requests" in lower_message:
                public_code = "UPSTREAM_RATE_LIMITED"
            elif "failed to get quotes" in lower_message:
                # This is Jupiter's documented HTTP-400 envelope. It is not
                # enough on its own to decide between liquidity and wallet
                # reserve problems; the service layer adds wallet context.
                public_code = "JUPITER_QUOTES_UNAVAILABLE"
            else:
                public_code = "UPSTREAM_ERROR"
            raise JupiterError(
                message,
                status_code=response.status_code,
                payload=payload,
                code=public_code,
            )
        return payload

    @staticmethod
    def _raise_request_error(exc: httpx.HTTPError) -> None:
        if isinstance(exc, httpx.TimeoutException):
            raise JupiterError(
                "Jupiter 报价响应超时",
                status_code=504,
                code="UPSTREAM_TIMEOUT",
            ) from exc
        raise JupiterError("Jupiter 请求失败") from exc

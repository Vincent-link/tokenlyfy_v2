"""Solana JSON-RPC 代理：避免浏览器直连公共 RPC 触发 403。"""

from __future__ import annotations

import base64
from typing import Any, Dict, List, Optional, Tuple

import requests

from hello_agents.trading.solana_cluster import get_rpc_url


def _rpc_url() -> str:
    return get_rpc_url()


def _rpc_call(method: str, params: List[Any], timeout: int = 30) -> Tuple[Optional[Any], Optional[str]]:
    try:
        r = requests.post(
            _rpc_url(),
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            timeout=timeout,
        )
        if r.status_code == 403:
            return None, (
                "Solana RPC 拒绝访问（403）。请在 .env 配置可用的 SOLANA_RPC_URL"
                "（如 Helius / QuickNode 免费节点）"
            )
        data = r.json()
        if not isinstance(data, dict):
            return None, "RPC 返回格式异常"
        if data.get("error"):
            err = data["error"]
            if isinstance(err, dict):
                return None, f"RPC {err.get('code', '')}: {err.get('message', err)}"
            return None, str(err)
        return data.get("result"), None
    except requests.RequestException as e:
        return None, str(e)


def simulate_transaction_b64(tx_b64: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    result, err = _rpc_call(
        "simulateTransaction",
        [
            tx_b64,
            {
                "encoding": "base64",
                "sigVerify": True,
                "commitment": "confirmed",
            },
        ],
    )
    if err:
        return None, err
    if not isinstance(result, dict):
        return None, "模拟交易无返回"
    value = result.get("value") if isinstance(result.get("value"), dict) else result
    return value if isinstance(value, dict) else None, None


def send_raw_transaction_b64(tx_b64: str) -> Tuple[Optional[str], Optional[str]]:
    result, err = _rpc_call(
        "sendTransaction",
        [
            tx_b64,
            {
                "encoding": "base64",
                "skipPreflight": True,
                "maxRetries": 2,
            },
        ],
    )
    if err:
        return None, err
    if isinstance(result, str) and result:
        return result, None
    return None, "广播交易无返回签名"


def get_latest_blockhash() -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    result, err = _rpc_call("getLatestBlockhash", [{"commitment": "confirmed"}])
    if err:
        return None, err
    if not isinstance(result, dict):
        return None, "未返回 blockhash"
    value = result.get("value")
    return value if isinstance(value, dict) else result, None


def get_signature_status(signature: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    result, err = _rpc_call(
        "getSignatureStatuses",
        [[signature], {"searchTransactionHistory": True}],
    )
    if err:
        return None, err
    if not isinstance(result, dict):
        return None, None
    values = result.get("value")
    if not isinstance(values, list) or not values or not isinstance(values[0], dict):
        return None, None
    return values[0], None


def serialize_tx_to_b64(serialized: bytes | str) -> str:
    if isinstance(serialized, str):
        return serialized
    return base64.b64encode(serialized).decode("ascii")

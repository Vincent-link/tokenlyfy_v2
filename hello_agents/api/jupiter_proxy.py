"""Jupiter Swap API 代理（v1）；避免前端直连已下线的 v6 端点及 CORS 问题。"""

from __future__ import annotations

import os
from typing import Any, Dict, Optional, Tuple

import requests

_DEFAULT_BASE = "https://api.jup.ag/swap/v1"
_FALLBACK_BASE = "https://lite-api.jup.ag/swap/v1"


def _bases() -> Tuple[str, ...]:
    custom = (os.getenv("JUPITER_SWAP_BASE") or "").strip().rstrip("/")
    if custom:
        return (custom,)
    return (_DEFAULT_BASE, _FALLBACK_BASE)


def _headers() -> Dict[str, str]:
    key = (os.getenv("JUPITER_API_KEY") or "").strip()
    if key:
        return {"x-api-key": key}
    return {}


def _request_json(
    method: str,
    path: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    json_body: Optional[Dict[str, Any]] = None,
    timeout: int = 20,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    last_err: Optional[str] = None
    for base in _bases():
        url = f"{base}{path}"
        try:
            r = requests.request(
                method,
                url,
                params=params,
                json=json_body,
                headers=_headers(),
                timeout=timeout,
            )
            if r.status_code >= 400:
                last_err = f"Jupiter HTTP {r.status_code}: {r.text[:200]}"
                continue
            data = r.json()
            if isinstance(data, dict):
                return data, None
            last_err = "Jupiter 返回格式异常"
        except requests.RequestException as e:
            last_err = str(e)
    return None, last_err or "Jupiter 请求失败"


def fetch_swap_quote(
    input_mint: str,
    output_mint: str,
    amount: str,
    slippage_bps: int = 100,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    data, err = _request_json(
        "GET",
        "/quote",
        params={
            "inputMint": input_mint,
            "outputMint": output_mint,
            "amount": amount,
            "slippageBps": slippage_bps,
        },
    )
    if err:
        return None, err
    if not data or not data.get("outAmount"):
        return None, "未返回 outAmount"
    return data, None


def build_swap_transaction(
    quote_response: Dict[str, Any],
    user_public_key: str,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    data, err = _request_json(
        "POST",
        "/swap",
        json_body={
            "quoteResponse": quote_response,
            "userPublicKey": user_public_key,
            "wrapAndUnwrapSol": True,
            "dynamicComputeUnitLimit": True,
        },
    )
    if err:
        return None, err
    if not data or not data.get("swapTransaction"):
        return None, "未返回 swapTransaction"
    return data, None

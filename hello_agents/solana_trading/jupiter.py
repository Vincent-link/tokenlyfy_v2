"""Async Jupiter Tokens V2 and Swap V2 adapter."""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

import httpx


class JupiterError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None, payload: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload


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
        self.referral_account = os.getenv("TOKENLYFY_REFERRAL_ACCOUNT", "").strip()
        try:
            self.referral_fee_bps = int(os.getenv("TOKENLYFY_REFERRAL_FEE_BPS", "0") or "0")
        except ValueError:
            self.referral_fee_bps = 0

    @property
    def referral_enabled(self) -> bool:
        return bool(self.referral_account and 50 <= self.referral_fee_bps <= 255)

    @property
    def headers(self) -> Dict[str, str]:
        return {"x-api-key": self.api_key} if self.api_key else {}

    async def search_tokens(self, query: str) -> List[Dict[str, Any]]:
        data = await self._request("GET", f"{self.tokens_base_url}/search", params={"query": query})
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
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "inputMint": input_mint,
            "outputMint": output_mint,
            "amount": amount,
        }
        if taker:
            params["taker"] = taker
        if slippage_bps is not None:
            params["slippageBps"] = slippage_bps
        if self.referral_enabled:
            params["referralAccount"] = self.referral_account
            params["referralFee"] = self.referral_fee_bps
        data = await self._request("GET", f"{self.swap_base_url}/order", params=params)
        if not isinstance(data, dict):
            raise JupiterError("Jupiter Swap V2 返回格式异常", payload=data)
        return data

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
            body["lastValidBlockHeight"] = last_valid_block_height
        data = await self._request("POST", f"{self.swap_base_url}/execute", json=body)
        if not isinstance(data, dict):
            raise JupiterError("Jupiter Swap V2 执行返回格式异常", payload=data)
        return data

    async def _request(self, method: str, url: str, **kwargs: Any) -> Any:
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds, headers=self.headers) as client:
                response = await client.request(method, url, **kwargs)
        except httpx.HTTPError as exc:
            raise JupiterError(f"Jupiter 请求失败：{exc}") from exc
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
            raise JupiterError(message, status_code=response.status_code, payload=payload)
        return payload

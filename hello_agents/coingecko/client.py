"""Async CoinGecko Onchain API client for Solana long-tail execution audits.

Supports:
- CoinGecko Pro / Analyst Onchain API (`pro-api.coingecko.com/api/v3/onchain`)
  when `COINGECKO_API_KEY` is configured (header `x-cg-pro-api-key`).
- CoinGecko Demo API key (`COINGECKO_API_TIER=demo`, header `x-cg-demo-api-key`)
  paired with CoinGecko's official Onchain DEX endpoint.
- Zero-config live fallback to CoinGecko's official GeckoTerminal Onchain API
  (`api.geckoterminal.com/api/v2`, identical JSON:API schema) so evaluators can
  run live audits immediately without provisioning paid credentials.
"""

from __future__ import annotations

import asyncio
import os
import time
from typing import Any, Dict, List, Literal, Optional, Tuple

import httpx

from .models import (
    CoinGeckoPoolSnapshot,
    CoinGeckoTokenSecurity,
    CoinGeckoTokenSnapshot,
    OhlcvCandle,
)

PRO_ONCHAIN_BASE_URL = "https://pro-api.coingecko.com/api/v3/onchain"
GECKOTERMINAL_BASE_URL = "https://api.geckoterminal.com/api/v2"


class CoinGeckoError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str = "COINGECKO_UPSTREAM_ERROR",
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


class CoinGeckoOnchainClient:
    """Read-only, TTL-cached CoinGecko Onchain Solana client."""

    def __init__(
        self,
        *,
        api_key: str | None = None,
        tier: str | None = None,
        base_url: str | None = None,
        timeout_seconds: float | None = None,
        cache_ttl_seconds: float | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.api_key = (
            api_key if api_key is not None else os.getenv("COINGECKO_API_KEY", "")
        ).strip()
        raw_tier = (
            tier if tier is not None else os.getenv("COINGECKO_API_TIER", "")
        ).strip().lower()
        if raw_tier in {"pro", "analyst"}:
            self.tier = "pro"
        elif raw_tier == "demo":
            self.tier = "demo"
        elif self.api_key:
            # CoinGecko Pro/Analyst keys start with CG- and work on pro-api.
            self.tier = "pro"
        else:
            self.tier = "public"

        env_base = (os.getenv("COINGECKO_ONCHAIN_BASE_URL") or "").strip()
        if base_url:
            self.base_url = base_url.rstrip("/")
        elif env_base:
            self.base_url = env_base.rstrip("/")
        elif self.tier == "pro" and self.api_key:
            self.base_url = PRO_ONCHAIN_BASE_URL
        else:
            self.base_url = GECKOTERMINAL_BASE_URL

        self.timeout_seconds = timeout_seconds or float(
            os.getenv("COINGECKO_TIMEOUT_SECONDS", "12")
        )
        self.cache_ttl_seconds = (
            cache_ttl_seconds
            if cache_ttl_seconds is not None
            else float(os.getenv("COINGECKO_CACHE_TTL_SECONDS", "90"))
        )
        self._cache: Dict[str, Tuple[float, Any]] = {}
        self._sem = asyncio.Semaphore(6 if self.tier == "pro" else 2)
        self._client = httpx.AsyncClient(
            timeout=self.timeout_seconds,
            transport=transport,
            headers={
                "Accept": "application/json",
                "User-Agent": "NoaSolanaExecutionGuard/1.0",
            },
        )

    @property
    def source_mode(self) -> Literal["live_coingecko", "live_geckoterminal"]:
        if "coingecko.com" in self.base_url:
            return "live_coingecko"
        return "live_geckoterminal"

    @property
    def _auth_headers(self) -> Dict[str, str]:
        if not self.api_key:
            return {}
        if "pro-api.coingecko.com" in self.base_url or self.tier == "pro":
            return {"x-cg-pro-api-key": self.api_key}
        if "coingecko.com" in self.base_url:
            return {"x-cg-demo-api-key": self.api_key}
        return {}

    async def aclose(self) -> None:
        await self._client.aclose()

    def _cache_get(self, key: str) -> Any | None:
        if self.cache_ttl_seconds <= 0:
            return None
        entry = self._cache.get(key)
        if not entry:
            return None
        expires_at, value = entry
        if time.monotonic() >= expires_at:
            self._cache.pop(key, None)
            return None
        return value

    def _cache_set(self, key: str, value: Any) -> None:
        if self.cache_ttl_seconds <= 0:
            return
        now = time.monotonic()
        self._cache.pop(key, None)
        # Bound cache cardinality without wiping all hot entries at once.
        if len(self._cache) >= 512:
            expired = [k for k, (exp, _) in self._cache.items() if now >= exp]
            for k in expired:
                self._cache.pop(k, None)
            while len(self._cache) >= 512:
                self._cache.pop(next(iter(self._cache)), None)
        self._cache[key] = (now + self.cache_ttl_seconds, value)

    async def _get_json(self, path: str, params: Dict[str, Any] | None = None) -> Dict[str, Any]:
        clean_path = "/" + path.lstrip("/")
        cache_key = f"{clean_path}?{sorted((params or {}).items())}"
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached

        url = f"{self.base_url}{clean_path}"
        last_status: int | None = None
        last_reason = "network_error"
        for attempt in range(3):
            try:
                async with self._sem:
                    response = await self._client.get(
                        url,
                        params=params,
                        headers=self._auth_headers,
                    )
                last_status = response.status_code
                if response.status_code == 404:
                    raise CoinGeckoError(
                        "Token or pool was not found on CoinGecko Solana Onchain API.",
                        status_code=404,
                        code="COINGECKO_NOT_FOUND",
                    )
                if response.status_code in {429, 500, 502, 503, 504}:
                    last_reason = f"HTTP {response.status_code}"
                    if attempt < 2:
                        retry_after = response.headers.get("retry-after")
                        delay = (
                            min(3.0, max(0.4, float(retry_after)))
                            if retry_after and retry_after.replace(".", "", 1).isdigit()
                            else 0.6 * (2**attempt)
                        )
                        await asyncio.sleep(delay)
                        continue
                    raise CoinGeckoError(
                        f"CoinGecko Onchain API temporarily unavailable ({last_reason}).",
                        status_code=response.status_code,
                        code="COINGECKO_RATE_LIMITED"
                        if response.status_code == 429
                        else "COINGECKO_UPSTREAM_ERROR",
                    )
                if response.status_code >= 400:
                    raise CoinGeckoError(
                        f"CoinGecko Onchain API rejected request (HTTP {response.status_code}).",
                        status_code=response.status_code,
                        code="COINGECKO_UPSTREAM_ERROR",
                    )
                payload = response.json()
                if not isinstance(payload, dict):
                    raise CoinGeckoError(
                        "CoinGecko Onchain API returned an unexpected payload format.",
                        status_code=response.status_code,
                    )
                self._cache_set(cache_key, payload)
                return payload
            except CoinGeckoError:
                raise
            except (httpx.TransportError, ValueError) as exc:
                last_reason = type(exc).__name__
                if attempt < 2:
                    await asyncio.sleep(0.25 * (2**attempt))
                    continue
                raise CoinGeckoError(
                    f"CoinGecko Onchain API request failed ({last_reason}).",
                    status_code=last_status,
                ) from exc

        raise CoinGeckoError(
            f"CoinGecko Onchain API request failed ({last_reason}).",
            status_code=last_status,
        )

    async def fetch_token(self, mint: str) -> CoinGeckoTokenSnapshot:
        payload = await self._get_json(f"/networks/solana/tokens/{mint}")
        return CoinGeckoTokenSnapshot.from_onchain_payload(payload, fallback_mint=mint)

    async def fetch_token_pools(
        self, mint: str, *, limit: int = 5
    ) -> List[CoinGeckoPoolSnapshot]:
        payload = await self._get_json(
            f"/networks/solana/tokens/{mint}/pools",
            params={"page": 1},
        )
        rows = payload.get("data")
        if not isinstance(rows, list):
            return []
        pools = [
            CoinGeckoPoolSnapshot.from_onchain_item(item)
            for item in rows
            if isinstance(item, dict)
        ]
        pools.sort(key=lambda p: p.reserve_usd or 0.0, reverse=True)
        return pools[: max(1, min(limit, 10))]

    async def fetch_token_info(self, mint: str) -> Optional[CoinGeckoTokenSecurity]:
        try:
            payload = await self._get_json(f"/networks/solana/tokens/{mint}/info")
            return CoinGeckoTokenSecurity.from_onchain_info(payload)
        except CoinGeckoError as exc:
            if exc.status_code in {404, 429}:
                return None
            return None

    async def fetch_pool_ohlcv(
        self,
        pool_address: str,
        *,
        timeframe: str = "hour",
        aggregate: int = 1,
        limit: int = 24,
    ) -> List[OhlcvCandle]:
        try:
            payload = await self._get_json(
                f"/networks/solana/pools/{pool_address}/ohlcv/{timeframe}",
                params={"aggregate": aggregate, "limit": max(2, min(limit, 168))},
            )
        except CoinGeckoError:
            return []
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        attrs = data.get("attributes") if isinstance(data.get("attributes"), dict) else {}
        raw_list = attrs.get("ohlcv_list")
        if not isinstance(raw_list, list):
            return []
        candles: List[OhlcvCandle] = []
        for row in raw_list:
            parsed = OhlcvCandle.from_row(row)
            if parsed is not None:
                candles.append(parsed)
        candles.sort(key=lambda c: c.timestamp)
        return candles

    async def fetch_solana_market_bundle(
        self, mint: str, *, pool_limit: int = 5
    ) -> Tuple[
        CoinGeckoTokenSnapshot,
        List[CoinGeckoPoolSnapshot],
        Optional[CoinGeckoTokenSecurity],
        List[OhlcvCandle],
    ]:
        token = await self.fetch_token(mint)
        pools_task = asyncio.create_task(self.fetch_token_pools(mint, limit=pool_limit))
        info_task = asyncio.create_task(self.fetch_token_info(mint))
        try:
            pools = await pools_task
        except CoinGeckoError:
            pools = []
        security = await info_task
        ohlcv: List[OhlcvCandle] = []
        if pools and pools[0].address:
            ohlcv = await self.fetch_pool_ohlcv(
                pools[0].address, timeframe="hour", aggregate=1, limit=24
            )
        return token, pools, security, ohlcv

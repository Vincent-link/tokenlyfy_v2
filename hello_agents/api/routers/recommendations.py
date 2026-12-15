"""Noa recommendations responsibilities."""

from __future__ import annotations
import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import JSONResponse
import hello_agents.api.diagnostics as diagnostics_module
import hello_agents.api.recommended_prompts as recommended_prompts_module
import hello_agents.api.wallet_auth as wallet_auth_module
from hello_agents.api.dependencies import ApplicationServices
from hello_agents.api.schemas import RecommendedPromptsResponse

logger = logging.getLogger(__name__)


def build(services: ApplicationServices):
    app = APIRouter()
    _expensive_endpoint_rate_limit_response = (
        services.expensive_endpoint_rate_limit_response
    )
    _storage = services.storage
    auth_store = services.auth_store
    expensive_rate_limits = services.expensive_rate_limits
    profile_store = services.profile_store

    @app.get(
        "/prompts/recommended",
        responses={200: {"model": RecommendedPromptsResponse}},
    )
    async def prompts_recommended(
        req: Request,
        user_id: str | None = Query(None),
        x_user_id: str | None = Header(None, alias="x-user-id"),
    ):
        """缓存钱包相关推荐池；每次请求轮换一批并记录曝光。"""
        uid = (user_id or x_user_id or "").strip() or None
        if not uid:
            prompts = recommended_prompts_module.select_recommendation_batch(
                recommended_prompts_module.get_recommended_prompts(connected=False)
            )
            return JSONResponse(
                content={
                    "ok": True,
                    "user_id": None,
                    "prompts": prompts,
                    "source": "static",
                    "cache_hit": False,
                }
            )

        auth_uid, auth_error = await wallet_auth_module.require_auth_user_async(
            req.headers if req else None, auth_store
        )
        if auth_error:
            return JSONResponse(
                status_code=401, content={"ok": False, "error": auth_error}
            )
        if auth_uid != uid:
            return JSONResponse(
                status_code=403,
                content={"ok": False, "error": "user_id 与登录凭证不一致"},
            )

        profile = await asyncio.to_thread(profile_store.get, uid)
        connected = bool(profile and (profile.wallet_connections or []))
        balance_summary = profile.wallet_summary_only() if profile else ""
        token_snapshot = getattr(profile, "wallet_tokens_snapshot", None) or {}
        memories = await asyncio.to_thread(_storage.list_memories, uid, limit=20)
        events = await asyncio.to_thread(
            _storage.list_memory_events,
            uid,
            namespace="trading",
            limit=12,
        )
        recent_messages = await asyncio.to_thread(
            _storage.list_recent_user_messages,
            uid,
            40,
        )
        context_hash = recommended_prompts_module.recommendation_context_hash(
            wallet_tokens_snapshot=token_snapshot,
            memories=memories,
            events=events,
            recent_user_messages=recent_messages,
            connected=connected,
        )
        now = datetime.now(timezone.utc)
        cooldown_hours = max(
            1, min(int(os.getenv("RECOMMENDED_PROMPTS_COOLDOWN_HOURS", "24")), 168)
        )
        since = (now - timedelta(hours=cooldown_hours)).isoformat()
        cached = await asyncio.to_thread(
            _storage.get_prompt_recommendation_cache, uid, context_hash
        )
        pool = recommended_prompts_module.normalize_recommended_prompts(
            cached.get("prompts") if cached else None,
            limit=recommended_prompts_module.RECOMMENDATION_POOL_SIZE,
        )
        cache_hit = bool(
            cached
            and len(pool) >= recommended_prompts_module.RECOMMENDATION_BATCH_SIZE * 2
        )
        source = str(cached.get("source") or "rules") if cache_hit else "rules"
        generated_at = cached.get("created_at") if cache_hit else now.isoformat()
        cooldown_relaxed = False
        if not cache_hit:
            limited = await _expensive_endpoint_rate_limit_response(
                req,
                uid,
                bucket="recommended-prompts-generation",
                user_limit=expensive_rate_limits.recommended_generation_user,
                ip_limit=expensive_rate_limits.recommended_generation_ip,
                code="RECOMMENDED_PROMPTS_GENERATION_RATE_LIMITED",
            )
            if limited is not None:
                return limited

            candidate_context = {
                "connected": connected,
                "balance_summary": balance_summary,
                "wallet_tokens_snapshot": token_snapshot,
                "memories": memories,
                "events": events,
            }
            use_llm = os.getenv("RECOMMENDED_PROMPTS_LLM_ENABLED", "1").lower() not in (
                "0",
                "false",
                "no",
            )
            try:
                total_timeout = max(
                    1.0,
                    min(
                        float(os.getenv("RECOMMENDED_PROMPTS_TOTAL_TIMEOUT", "5")), 15.0
                    ),
                )
            except (TypeError, ValueError):
                total_timeout = 5.0
            try:
                result = await asyncio.wait_for(
                    asyncio.to_thread(
                        recommended_prompts_module.generate_personalized_recommendations,
                        **candidate_context,
                        recent_user_messages=recent_messages,
                        limit=recommended_prompts_module.RECOMMENDATION_POOL_SIZE,
                        use_llm=use_llm,
                    ),
                    timeout=total_timeout,
                )
                pool = recommended_prompts_module.normalize_recommended_prompts(
                    result.get("prompts"),
                    limit=recommended_prompts_module.RECOMMENDATION_POOL_SIZE,
                )
                source = str(result.get("source") or "rules")
                cooldown_relaxed = bool(result.get("cooldown_relaxed"))
            except Exception as exc:
                diagnostics_module._log_safe_failure(
                    "recommended_prompt_generation_failed", exc
                )
                pool = []
            if len(pool) < recommended_prompts_module.RECOMMENDATION_BATCH_SIZE * 2:
                # Timeout / malformed model output must retain wallet-specific
                # candidates and enough questions for subsequent batches.
                fallback = recommended_prompts_module.build_recommendation_candidates(
                    **candidate_context
                )
                pool = recommended_prompts_module.normalize_recommended_prompts(
                    pool + fallback,
                    limit=recommended_prompts_module.RECOMMENDATION_POOL_SIZE,
                )
                source = "rules"
            cache_seconds = max(
                60,
                min(
                    int(os.getenv("RECOMMENDED_PROMPTS_CACHE_SECONDS", "1800")), 86_400
                ),
            )
            await asyncio.to_thread(
                _storage.set_prompt_recommendation_cache,
                uid,
                context_hash,
                pool,
                source=source,
                created_at=generated_at,
                expires_at=(now + timedelta(seconds=cache_seconds)).isoformat(),
            )
        prompts = await asyncio.to_thread(
            _storage.take_prompt_recommendation_batch,
            uid,
            pool,
            since=since,
            recent_user_messages=recent_messages,
        )
        return JSONResponse(
            headers={"Cache-Control": "no-store"},
            content={
                "ok": True,
                "user_id": uid,
                "prompts": prompts,
                "source": source,
                "cache_hit": cache_hit,
                "generated_at": generated_at,
                "candidate_count": len(pool),
                "cooldown_relaxed": cooldown_relaxed,
            },
        )

    return app

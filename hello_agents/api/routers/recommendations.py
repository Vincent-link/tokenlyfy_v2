"""Noa recommendations responsibilities."""

from __future__ import annotations
import asyncio
import inspect
import logging
import os
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import JSONResponse
import hello_agents.api.diagnostics as diagnostics_module
import hello_agents.api.recommended_prompts as recommended_prompts_module
from hello_agents.api.dependencies import ApplicationServices
from hello_agents.api.i18n import get_locale, normalize_locale, t
from hello_agents.api.schemas import RecommendedPromptsResponse
from hello_agents.api.services.auth import authenticate_request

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
        locale: str = Query("zh"),
    ):
        """缓存钱包相关推荐池；每次请求轮换一批并记录曝光。"""
        prompt_locale = (
            normalize_locale(locale)
            if "locale" in req.query_params and locale
            else get_locale()
        )
        uid = (user_id or x_user_id or "").strip() or None
        if not uid:
            prompts = recommended_prompts_module.select_recommendation_batch(
                recommended_prompts_module.get_recommended_prompts(
                    connected=False, locale=prompt_locale
                )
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

        auth_session, auth_error = await authenticate_request(
            req.headers if req else None,
            auth_store,
            services.auth_lookup_timeout_seconds,
        )
        if auth_error is not None:
            return auth_error
        auth_uid = str(auth_session["user_id"]) if auth_session else ""
        if auth_uid != uid:
            return JSONResponse(
                status_code=403,
                content={"ok": False, "error": t("error.user_id_mismatch")},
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
        hash_kwargs: dict[str, object] = {
            "wallet_tokens_snapshot": token_snapshot,
            "memories": memories,
            "events": events,
            "recent_user_messages": recent_messages,
            "connected": connected,
        }
        if "locale" in inspect.signature(
            recommended_prompts_module.recommendation_context_hash
        ).parameters:
            hash_kwargs["locale"] = prompt_locale
        context_hash = recommended_prompts_module.recommendation_context_hash(
            **hash_kwargs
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
                if (
                    recommended_prompts_module.generate_personalized_recommendations
                    is recommended_prompts_module._NATIVE_GENERATE_PERSONALIZED_RECOMMENDATIONS
                ):
                    async_kwargs = {
                        **candidate_context,
                        "recent_user_messages": recent_messages,
                        "limit": recommended_prompts_module.RECOMMENDATION_POOL_SIZE,
                        "use_llm": use_llm,
                    }
                    if "locale" in inspect.signature(
                        recommended_prompts_module.agenerate_personalized_recommendations
                    ).parameters:
                        async_kwargs["locale"] = prompt_locale
                    result = await asyncio.wait_for(
                        recommended_prompts_module.agenerate_personalized_recommendations(
                            **async_kwargs
                        ),
                        timeout=total_timeout,
                    )
                else:
                    sync_kwargs = {
                        **candidate_context,
                        "recent_user_messages": recent_messages,
                        "limit": recommended_prompts_module.RECOMMENDATION_POOL_SIZE,
                        "use_llm": use_llm,
                    }
                    if "locale" in inspect.signature(
                        recommended_prompts_module.generate_personalized_recommendations
                    ).parameters:
                        sync_kwargs["locale"] = prompt_locale
                    result = await asyncio.wait_for(
                        asyncio.to_thread(
                            recommended_prompts_module.generate_personalized_recommendations,
                            **sync_kwargs,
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
                fb_kwargs = dict(candidate_context)
                if "locale" in inspect.signature(
                    recommended_prompts_module.build_recommendation_candidates
                ).parameters:
                    fb_kwargs["locale"] = prompt_locale
                fallback = recommended_prompts_module.build_recommendation_candidates(
                    **fb_kwargs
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

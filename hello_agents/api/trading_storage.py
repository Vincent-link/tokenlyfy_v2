"""Compatibility facade over product repositories; no SQL belongs here."""

from __future__ import annotations
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple
from hello_agents.models.profile import UserProfile
from hello_agents.infrastructure.paths import DEFAULT_DATA_DIR
from hello_agents.infrastructure.database import create_database, is_postgres_dsn
from hello_agents.infrastructure.schema import initialize_product_schema
from hello_agents.infrastructure.repositories.common import (
    PushSubscriptionLimitExceeded,
    PushSubscriptionOwnershipConflict,
)
from hello_agents.infrastructure.repositories.profiles import ProfilesRepository
from hello_agents.infrastructure.repositories.sessions import SessionsRepository
from hello_agents.infrastructure.repositories.recommendations import (
    RecommendationsRepository,
)
from hello_agents.infrastructure.repositories.ledger import LedgerRepository
from hello_agents.infrastructure.repositories.memory import MemoryRepository
from hello_agents.infrastructure.repositories.alerts import AlertsRepository
from hello_agents.infrastructure.repositories.metadata import MetadataRepository
from .recommended_prompts import select_recommendation_batch


class TradingStorage:
    def __init__(self, db_path: Optional[str] = None, migrate_json: bool = True):
        env_database_url = (os.getenv("DATABASE_URL") or "").strip()
        if db_path is None and is_postgres_dsn(env_database_url):
            self.database = create_database(dsn=env_database_url)
        else:
            resolved = db_path or os.getenv(
                "USER_PROFILE_DB_PATH", str(DEFAULT_DATA_DIR / "user_profiles.db")
            )
            self.database = create_database(path=resolved)
        self.db_path = self.database.db_path
        initialize_product_schema(self.database)
        self.profiles = ProfilesRepository(self.database)
        self.sessions = SessionsRepository(self.database)
        self.recommendations = RecommendationsRepository(
            self.database, select_batch=select_recommendation_batch
        )
        self.ledger = LedgerRepository(self.database)
        self.memory = MemoryRepository(self.database)
        self.alerts = AlertsRepository(self.database)
        self.metadata = MetadataRepository(self.database)

        if migrate_json and os.getenv(
            "USER_PROFILE_SKIP_JSON_MIGRATE", ""
        ).lower() not in ("1", "true", "yes"):
            self.profiles._migrate_json_profiles_once()

    @property
    def dialect(self) -> str:
        return str(getattr(self.database, "dialect", "sqlite"))

    def connect(self):
        return self.database.connect()

    def close(self) -> None:
        close_fn = getattr(self.database, "close", None)
        if callable(close_fn):
            close_fn()

    def _connect(self):
        """Compatibility for local maintenance scripts predating repository extraction."""
        return self.database.open_connection()

    def get_profile(self, user_id: str) -> Optional[UserProfile]:
        return self.profiles.get_profile(user_id)

    def set_profile(self, profile: UserProfile) -> None:
        return self.profiles.set_profile(profile)

    def update_profile(self, user_id: str, **kwargs: Any) -> UserProfile:
        return self.profiles.update_profile(user_id, **kwargs)

    def get_session_owner(self, session_id: str) -> Optional[str]:
        return self.sessions.get_session_owner(session_id)

    def create_session(self, session_id: str, user_id: str, title: str = "") -> None:
        return self.sessions.create_session(session_id, user_id, title)

    def touch_session(self, session_id: str) -> None:
        return self.sessions.touch_session(session_id)

    def list_messages(
        self,
        session_id: str,
        *,
        limit: Optional[int] = None,
        after_id: Optional[int] = None,
        before_id: Optional[int] = None,
        latest: bool = False,
    ) -> List[Dict[str, Any]]:
        return self.sessions.list_messages(
            session_id,
            limit=limit,
            after_id=after_id,
            before_id=before_id,
            latest=latest,
        )

    def append_messages(
        self, session_id: str, pairs: List[Tuple[str, str, Optional[str]]]
    ) -> List[int]:
        return self.sessions.append_messages(session_id, pairs)

    def append_post_swap_follow_up_once(
        self, session_id: str, request_id: str, content: str, suggestions: list,
    ) -> Dict[str, Any]:
        return self.sessions.append_post_swap_follow_up_once(session_id, request_id, content, suggestions)

    def append_trade_status_once(
        self, session_id: str, content: str, status: Dict[str, Any]
    ) -> bool:
        return self.sessions.append_trade_status_once(session_id, content, status)

    def get_message(self, session_id: str, message_id: int) -> Optional[Dict[str, Any]]:
        return self.sessions.get_message(session_id, message_id)

    def update_message_meta(
        self, session_id: str, message_id: int, patch: Dict[str, Any]
    ) -> bool:
        return self.sessions.update_message_meta(session_id, message_id, patch)

    def list_sessions(self, user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
        return self.sessions.list_sessions(user_id, limit)

    def delete_session_if_empty(self, session_id: str, user_id: str) -> bool:
        return self.sessions.delete_session_if_empty(session_id, user_id)

    def count_messages(self, session_id: str) -> int:
        return self.sessions.count_messages(session_id)

    def list_recent_user_messages(self, user_id: str, limit: int = 40) -> List[str]:
        return self.sessions.list_recent_user_messages(user_id, limit)

    def get_prompt_recommendation_cache(
        self, user_id: str, context_hash: str, *, now: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        return self.recommendations.get_prompt_recommendation_cache(
            user_id, context_hash, now=now
        )

    def set_prompt_recommendation_cache(
        self,
        user_id: str,
        context_hash: str,
        prompts: Sequence[Dict[str, Any]],
        *,
        source: str,
        created_at: Optional[str] = None,
        expires_at: str,
    ) -> None:
        return self.recommendations.set_prompt_recommendation_cache(
            user_id,
            context_hash,
            prompts,
            source=source,
            created_at=created_at,
            expires_at=expires_at,
        )

    def list_recent_prompt_ids(self, user_id: str, since: str) -> List[str]:
        return self.recommendations.list_recent_prompt_ids(user_id, since)

    def record_prompt_impressions(
        self, user_id: str, prompt_ids: Sequence[str], *, shown_at: Optional[str] = None
    ) -> None:
        return self.recommendations.record_prompt_impressions(
            user_id, prompt_ids, shown_at=shown_at
        )

    def take_prompt_recommendation_batch(
        self,
        user_id: str,
        candidates: Sequence[Dict[str, Any]],
        *,
        since: str,
        recent_user_messages: Sequence[str] = (),
    ) -> List[Dict[str, Any]]:
        return self.recommendations.take_prompt_recommendation_batch(
            user_id, candidates, since=since, recent_user_messages=recent_user_messages
        )

    def record_trade_attribution(
        self,
        *,
        signature: str,
        user_id: str,
        wallet_address: str,
        source: str = "noa_assisted",
        chain: str = "solana",
        session_id: Optional[str] = None,
        request_id: Optional[str] = None,
        input_mint: Optional[str] = None,
        output_mint: Optional[str] = None,
        input_symbol: Optional[str] = None,
        output_symbol: Optional[str] = None,
        input_amount: Optional[str] = None,
    ) -> None:
        return self.ledger.record_trade_attribution(
            signature=signature,
            user_id=user_id,
            wallet_address=wallet_address,
            source=source,
            chain=chain,
            session_id=session_id,
            request_id=request_id,
            input_mint=input_mint,
            output_mint=output_mint,
            input_symbol=input_symbol,
            output_symbol=output_symbol,
            input_amount=input_amount,
        )

    def get_trade_attributions(
        self, user_id: str, signatures: List[str], *, chain: str = "solana"
    ) -> Dict[str, Dict[str, Any]]:
        return self.ledger.get_trade_attributions(user_id, signatures, chain=chain)

    def get_historical_sol_prices(
        self, timestamps: Sequence[int]
    ) -> Dict[int, Dict[str, Any]]:
        return self.ledger.get_historical_sol_prices(timestamps)

    def save_historical_sol_prices(
        self, prices: Dict[int, Any], checked_at: int
    ) -> None:
        return self.ledger.save_historical_sol_prices(prices, checked_at)

    def list_wallet_cost_basis(
        self, user_id: str, wallet_address: str
    ) -> List[Dict[str, Any]]:
        return self.ledger.list_wallet_cost_basis(user_id, wallet_address)

    def save_wallet_cost_basis(
        self,
        user_id: str,
        wallet_address: str,
        signature: str,
        mint: str,
        cost_usd: str | None,
        note: str = "",
    ) -> None:
        return self.ledger.save_wallet_cost_basis(
            user_id, wallet_address, signature, mint, cost_usd, note
        )

    def upsert_wallet_activities(
        self,
        *,
        user_id: str,
        wallet_address: str,
        activities: Sequence[Dict[str, Any]],
        chain: str = "solana",
    ) -> int:
        return self.ledger.upsert_wallet_activities(
            user_id=user_id,
            wallet_address=wallet_address,
            activities=activities,
            chain=chain,
        )

    def list_wallet_activities(
        self,
        *,
        user_id: str,
        wallet_address: str,
        limit: Optional[int] = 50,
        offset: int = 0,
        chain: str = "solana",
    ) -> List[Dict[str, Any]]:
        return self.ledger.list_wallet_activities(
            user_id=user_id,
            wallet_address=wallet_address,
            limit=limit,
            offset=offset,
            chain=chain,
        )

    def update_wallet_activity_sync(
        self,
        *,
        user_id: str,
        wallet_address: str,
        newest_signature: Optional[str],
        oldest_signature: Optional[str],
        oldest_block_time: Optional[int],
        history_complete: bool,
        last_error: Optional[str] = None,
        advance_oldest: bool = False,
        chain: str = "solana",
    ) -> Dict[str, Any]:
        return self.ledger.update_wallet_activity_sync(
            user_id=user_id,
            wallet_address=wallet_address,
            newest_signature=newest_signature,
            oldest_signature=oldest_signature,
            oldest_block_time=oldest_block_time,
            history_complete=history_complete,
            last_error=last_error,
            advance_oldest=advance_oldest,
            chain=chain,
        )

    def get_wallet_activity_sync(
        self, *, user_id: str, wallet_address: str, chain: str = "solana"
    ) -> Dict[str, Any]:
        return self.ledger.get_wallet_activity_sync(
            user_id=user_id, wallet_address=wallet_address, chain=chain
        )

    def delete_portfolio_checkpoint(
        self, *, user_id: str, wallet_address: str, chain: str | None = "solana"
    ) -> None:
        return self.ledger.delete_portfolio_checkpoint(
            user_id=user_id, wallet_address=wallet_address, chain=chain
        )

    def get_portfolio_checkpoint(
        self, *, user_id: str, wallet_address: str, chain: str = "solana"
    ) -> Optional[Dict[str, Any]]:
        return self.ledger.get_portfolio_checkpoint(
            user_id=user_id, wallet_address=wallet_address, chain=chain
        )

    def save_portfolio_checkpoint(
        self,
        *,
        user_id: str,
        wallet_address: str,
        schema_version: int,
        activity_count: int,
        fingerprint: str,
        state_json: str,
        chain: str = "solana",
    ) -> None:
        return self.ledger.save_portfolio_checkpoint(
            user_id=user_id,
            wallet_address=wallet_address,
            schema_version=schema_version,
            activity_count=activity_count,
            fingerprint=fingerprint,
            state_json=state_json,
            chain=chain,
        )

    def get_portfolio_ledger_fingerprint(
        self,
        *,
        user_id: str,
        wallet_address: str,
        schema_version: int = 1,
        chain: str = "solana",
    ) -> str:
        return self.ledger.get_portfolio_ledger_fingerprint(
            user_id=user_id,
            wallet_address=wallet_address,
            schema_version=schema_version,
            chain=chain,
        )

    def get_session_summary(self, session_id: str) -> Optional[Dict[str, Any]]:
        return self.memory.get_session_summary(session_id)

    def upsert_session_summary(
        self,
        session_id: str,
        *,
        summary: str,
        state: Dict[str, Any],
        summarized_through_message_id: int,
        token_count: int,
        version: int = 1,
    ) -> None:
        return self.memory.upsert_session_summary(
            session_id,
            summary=summary,
            state=state,
            summarized_through_message_id=summarized_through_message_id,
            token_count=token_count,
            version=version,
        )

    def upsert_memory(
        self,
        *,
        memory_id: str,
        owner_id: str,
        namespace: str,
        memory_type: str,
        content: str,
        memory_key: Optional[str] = None,
        structured_value: Optional[Dict[str, Any]] = None,
        asset_symbol: Optional[str] = None,
        asset_mint: Optional[str] = None,
        source_session_id: Optional[str] = None,
        source_message_id: Optional[int] = None,
        confidence: float = 1.0,
        importance: float = 0.5,
        expires_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self.memory.upsert_memory(
            memory_id=memory_id,
            owner_id=owner_id,
            namespace=namespace,
            memory_type=memory_type,
            content=content,
            memory_key=memory_key,
            structured_value=structured_value,
            asset_symbol=asset_symbol,
            asset_mint=asset_mint,
            source_session_id=source_session_id,
            source_message_id=source_message_id,
            confidence=confidence,
            importance=importance,
            expires_at=expires_at,
        )

    def get_memory(self, owner_id: str, memory_id: str) -> Optional[Dict[str, Any]]:
        return self.memory.get_memory(owner_id, memory_id)

    def list_memories(
        self,
        owner_id: str,
        *,
        namespace: Optional[str] = None,
        memory_type: Optional[str] = None,
        status: str = "active",
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        return self.memory.list_memories(
            owner_id,
            namespace=namespace,
            memory_type=memory_type,
            status=status,
            limit=limit,
        )

    def search_memories(
        self,
        owner_id: str,
        query: str,
        *,
        namespace: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        return self.memory.search_memories(
            owner_id, query, namespace=namespace, limit=limit
        )

    def update_memory(
        self,
        owner_id: str,
        memory_id: str,
        *,
        content: Optional[str] = None,
        structured_value: Optional[Dict[str, Any]] = None,
        importance: Optional[float] = None,
        expires_at: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        return self.memory.update_memory(
            owner_id,
            memory_id,
            content=content,
            structured_value=structured_value,
            importance=importance,
            expires_at=expires_at,
        )

    def forget_memory(self, owner_id: str, memory_id: str) -> bool:
        return self.memory.forget_memory(owner_id, memory_id)

    def forget_memories(
        self,
        owner_id: str,
        *,
        namespace: Optional[str] = None,
        query: Optional[str] = None,
    ) -> int:
        return self.memory.forget_memories(owner_id, namespace=namespace, query=query)

    def touch_memories(
        self,
        owner_id: str,
        memory_ids: List[str],
        *,
        min_interval_seconds: int = 0,
    ) -> None:
        return self.memory.touch_memories(
            owner_id,
            memory_ids,
            min_interval_seconds=min_interval_seconds,
        )

    def record_memory_event(
        self,
        *,
        event_id: str,
        owner_id: str,
        namespace: str,
        event_type: str,
        payload: Dict[str, Any],
        event_key: Optional[str] = None,
        session_id: Optional[str] = None,
        transaction_signature: Optional[str] = None,
        occurred_at: Optional[str] = None,
        expires_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self.memory.record_memory_event(
            event_id=event_id,
            owner_id=owner_id,
            namespace=namespace,
            event_type=event_type,
            payload=payload,
            event_key=event_key,
            session_id=session_id,
            transaction_signature=transaction_signature,
            occurred_at=occurred_at,
            expires_at=expires_at,
        )

    def list_memory_events(
        self,
        owner_id: str,
        *,
        namespace: Optional[str] = None,
        event_type: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        return self.memory.list_memory_events(
            owner_id, namespace=namespace, event_type=event_type, limit=limit
        )

    def create_price_alert(
        self,
        *,
        alert_id: str,
        user_id: str,
        mint: str,
        symbol: str,
        direction: str,
        threshold_usd: float,
        last_price_usd: Optional[float] = None,
        expires_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self.alerts.create_price_alert(
            alert_id=alert_id,
            user_id=user_id,
            mint=mint,
            symbol=symbol,
            direction=direction,
            threshold_usd=threshold_usd,
            last_price_usd=last_price_usd,
            expires_at=expires_at,
        )

    def get_price_alert(self, user_id: str, alert_id: str) -> Optional[Dict[str, Any]]:
        return self.alerts.get_price_alert(user_id, alert_id)

    def list_price_alerts(
        self, user_id: str, *, limit: int = 100
    ) -> List[Dict[str, Any]]:
        return self.alerts.list_price_alerts(user_id, limit=limit)

    def list_open_price_alerts(self, user_id: str) -> List[Dict[str, Any]]:
        return self.alerts.list_open_price_alerts(user_id)

    def list_active_price_alerts(self) -> List[Dict[str, Any]]:
        return self.alerts.list_active_price_alerts()

    def expire_due_price_alerts(self) -> int:
        return self.alerts.expire_due_price_alerts()

    def set_price_alert_status(
        self, user_id: str, alert_id: str, status: str
    ) -> Optional[Dict[str, Any]]:
        return self.alerts.set_price_alert_status(user_id, alert_id, status)

    def process_price_sample(
        self, alert_id: str, price_usd: float, *, required_hits: int = 2
    ) -> Optional[Dict[str, Any]]:
        return self.alerts.process_price_sample(
            alert_id, price_usd, required_hits=required_hits
        )

    def list_alert_notifications(
        self, user_id: str, *, unread_only: bool = False, limit: int = 50
    ) -> List[Dict[str, Any]]:
        return self.alerts.list_alert_notifications(
            user_id, unread_only=unread_only, limit=limit
        )

    def mark_alert_notification_read(self, user_id: str, notification_id: str) -> bool:
        return self.alerts.mark_alert_notification_read(user_id, notification_id)

    def mark_all_alert_notifications_read(self, user_id: str) -> int:
        return self.alerts.mark_all_alert_notifications_read(user_id)

    def upsert_push_subscription(
        self,
        *,
        user_id: str,
        endpoint: str,
        p256dh: str,
        auth: str,
        max_per_user: int = 10,
    ) -> bool:
        return self.alerts.upsert_push_subscription(
            user_id=user_id,
            endpoint=endpoint,
            p256dh=p256dh,
            auth=auth,
            max_per_user=max_per_user,
        )

    def list_push_subscriptions(self, user_id: str) -> List[Dict[str, Any]]:
        return self.alerts.list_push_subscriptions(user_id)

    def delete_push_subscription(self, user_id: str, endpoint: str) -> bool:
        return self.alerts.delete_push_subscription(user_id, endpoint)

    def get_app_meta(self, key: str) -> Optional[str]:
        return self.metadata.get_app_meta(key)

    def set_app_meta(self, key: str, value: str) -> None:
        return self.metadata.set_app_meta(key, value)


class TradingProfileAdapter:
    """与 `UserProfileStore` 的 get/set/update 兼容，供 `app.py` 注入。"""

    def __init__(self, storage: TradingStorage):
        self._s = storage

    def get(self, user_id: str) -> Optional[UserProfile]:
        return self._s.get_profile(user_id)

    def set(self, profile: UserProfile) -> None:
        self._s.set_profile(profile)

    def update(self, user_id: str, **kwargs: Any) -> UserProfile:
        return self._s.update_profile(user_id, **kwargs)

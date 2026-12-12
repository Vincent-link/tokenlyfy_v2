"""Storage values and errors shared across repositories."""

from datetime import datetime, timezone


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class PushSubscriptionLimitExceeded(RuntimeError):
    """The authenticated user already has the maximum number of endpoints."""


class PushSubscriptionOwnershipConflict(RuntimeError):
    """The endpoint is already registered to a different authenticated user."""

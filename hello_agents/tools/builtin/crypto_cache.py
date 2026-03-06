"""TTL cache for crypto tool results - reduces repeated API calls within a short window."""

from __future__ import annotations

import threading
import time
from typing import Any, Optional

# Default TTL and max entries (avoid unbounded growth)
_DEFAULT_TTL_SECONDS = 45
_DEFAULT_MAX_ENTRIES = 200


class TTLCache:
    """Process-in-memory cache with TTL and max size. Thread-safe."""

    def __init__(
        self,
        ttl_seconds: int = _DEFAULT_TTL_SECONDS,
        max_entries: int = _DEFAULT_MAX_ENTRIES,
    ):
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._store: dict[str, tuple[Any, float]] = {}
        self._lock = threading.Lock()

    def get(self, key: str) -> Optional[str]:
        """Return cached value if present and not expired, else None."""
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            value, expiry = entry
            if time.time() > expiry:
                del self._store[key]
                return None
            return value

    def set(self, key: str, value: str) -> None:
        """Store value with TTL. Evict oldest if at capacity."""
        with self._lock:
            # Evict expired first
            now = time.time()
            expired = [k for k, (_, exp) in self._store.items() if exp <= now]
            for k in expired:
                del self._store[k]
            # If still at capacity, remove one oldest by expiry
            while len(self._store) >= self.max_entries and self._store:
                oldest_key = min(self._store.keys(), key=lambda k: self._store[k][1])
                del self._store[oldest_key]
            self._store[key] = (value, now + self.ttl_seconds)


def get_crypto_cache() -> TTLCache:
    """Return the module-level crypto cache (lazy init with env)."""
    import os
    ttl = int(os.getenv("CRYPTO_TOOLS_CACHE_TTL_SECONDS", str(_DEFAULT_TTL_SECONDS)))
    ttl = max(10, min(300, ttl))  # clamp 10–300s
    if not hasattr(get_crypto_cache, "_instance"):
        get_crypto_cache._instance = TTLCache(ttl_seconds=ttl)  # type: ignore[attr-defined]
    return get_crypto_cache._instance  # type: ignore[attr-defined]

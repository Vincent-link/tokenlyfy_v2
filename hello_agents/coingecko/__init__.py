"""CoinGecko Onchain Solana market-intelligence and pre-trade execution audit.

Built for the Superteam x CoinGecko Long Tail Hackathon (Dec 2026).
All scoring and risk verdicts in this package are strictly deterministic and
cannot be weakened or bypassed by LLM prose.
"""

from .client import CoinGeckoError, CoinGeckoOnchainClient
from .execution_audit import (
    ATTRIBUTION_TEXT,
    HACKATHON_PRESETS,
    audit_execution_quality,
    build_thin_pool_trap_replay,
    compute_ohlcv_stats,
)
from .models import (
    CoinGeckoPoolSnapshot,
    CoinGeckoTokenSecurity,
    CoinGeckoTokenSnapshot,
    ExecutionQualityAudit,
    ExecutionQualityMetrics,
    OhlcvCandle,
)

__all__ = [
    "ATTRIBUTION_TEXT",
    "CoinGeckoError",
    "CoinGeckoOnchainClient",
    "CoinGeckoPoolSnapshot",
    "CoinGeckoTokenSecurity",
    "CoinGeckoTokenSnapshot",
    "ExecutionQualityAudit",
    "ExecutionQualityMetrics",
    "HACKATHON_PRESETS",
    "OhlcvCandle",
    "audit_execution_quality",
    "build_thin_pool_trap_replay",
    "compute_ohlcv_stats",
]

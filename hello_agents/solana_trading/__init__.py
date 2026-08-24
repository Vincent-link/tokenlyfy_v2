"""Solana-first on-chain trading domain.

This package intentionally does not depend on the crypto research assistant.  It
owns token discovery, deterministic risk information, swap proposals and execution.
The LLM may call read-only capabilities, but transaction creation/execution stays
behind the API policy boundary.
"""

from .jupiter import JupiterClient, JupiterError
from .models import (
    DiscoveryCandidate,
    SolanaToken,
    SwapExecutionRequest,
    SwapOrderRequest,
    TokenRiskAssessment,
    TradeAction,
)
from .risk import assess_token_risk
from .service import SolanaTradingService
from .storage import TradeIntentStore

__all__ = [
    "DiscoveryCandidate",
    "JupiterClient",
    "JupiterError",
    "SolanaToken",
    "SolanaTradingService",
    "SwapExecutionRequest",
    "SwapOrderRequest",
    "TokenRiskAssessment",
    "TradeAction",
    "TradeIntentStore",
    "assess_token_risk",
]

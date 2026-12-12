"""Explicit release capabilities for safety-critical Solana operations.

Keep incomplete controls fail-closed.  A capability may only be changed to
``True`` together with the implementation and adversarial regression tests
that prove the documented security property.
"""

from __future__ import annotations


# The Metis verifier admits only its explicitly supported v0 routes, including
# reviewed SOL wrapping, idempotent ATAs and inert Token-2022 extensions.
# Every prepared order still has to pass that verifier,
# RPC simulation and a persisted message-bound review; this flag is not a bypass.
# Unknown programs, behavioral token extensions and other setup patterns fail closed.
SEMANTIC_TRANSACTION_VALIDATION_AVAILABLE = True

"""Redacted operational logging shared by HTTP handlers."""

from __future__ import annotations
import logging

logger = logging.getLogger(__name__)


def _log_safe_failure(event: str, exc: BaseException) -> None:
    """Log operational failure metadata without exception text or traceback.

    HTTP client exceptions commonly embed credential-bearing provider URLs in
    their string representation, so production logs must never interpolate the
    exception object itself.
    """

    logger.error("%s exception_type=%s", event, type(exc).__name__)

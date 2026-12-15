"""Noa runtime exception hierarchy."""

from __future__ import annotations


class NoaRuntimeException(Exception):
    """Base exception for Noa agent runtime operations."""


# Compatibility alias retained for existing runtime imports.
HelloAgentsException = NoaRuntimeException


class LLMException(NoaRuntimeException):
    """Raised when an LLM transport or protocol operation fails."""


class AgentException(NoaRuntimeException):
    """Raised when agent orchestration encounters an unrecoverable error."""


class ConfigException(NoaRuntimeException):
    """Raised on invalid runtime configuration."""


class ToolException(NoaRuntimeException):
    """Raised when tool schema or execution invariants fail."""

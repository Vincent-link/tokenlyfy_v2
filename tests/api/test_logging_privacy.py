from __future__ import annotations

import logging

from hello_agents.api.diagnostics import _log_safe_failure


def test_operational_failure_log_never_includes_exception_text_or_provider_url(caplog):
    secret_url = "https://rpc.invalid/private-api-key?token=do-not-log"

    with caplog.at_level(logging.ERROR, logger="hello_agents.api.app"):
        _log_safe_failure(
            "solana_activity_sync_failed",
            RuntimeError(f"request failed for {secret_url}"),
        )

    messages = "\n".join(record.getMessage() for record in caplog.records)
    assert "solana_activity_sync_failed" in messages
    assert "exception_type=RuntimeError" in messages
    assert secret_url not in messages
    assert "do-not-log" not in messages

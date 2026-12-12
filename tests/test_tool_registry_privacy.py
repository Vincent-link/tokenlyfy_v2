import logging
from pathlib import Path

from hello_agents.tools.registry import ToolRegistry


LOGGER_NAME = "hello_agents.tools.registry"
REPOSITORY_ROOT = Path(__file__).resolve().parents[1]


def _messages(caplog):
    return "\n".join(record.getMessage() for record in caplog.records)


def test_tool_audit_is_disabled_by_default(monkeypatch, caplog):
    monkeypatch.delenv("TRADING_AUDIT_LOG", raising=False)
    registry = ToolRegistry()
    registry.register_function("lookup", "Lookup", lambda value: "ok")

    with caplog.at_level(logging.INFO, logger=LOGGER_NAME):
        assert registry.execute_tool_call(
            "lookup",
            {"input": "private query", "wallet_address": "wallet-secret"},
        ) == "ok"

    assert "tool_execute name=" not in _messages(caplog)


def test_enabled_tool_audit_logs_only_declared_keys_and_types(monkeypatch, caplog):
    monkeypatch.setenv("TRADING_AUDIT_LOG", "1")
    registry = ToolRegistry()
    registry.register_function("lookup", "Lookup", lambda value: "ok")
    private_query = "show every transaction for this person"
    wallet = "Ezvpc33YPrivateWalletAddress"

    with caplog.at_level(logging.INFO, logger=LOGGER_NAME):
        assert registry.execute_tool_call(
            "lookup",
            {
                "input": private_query,
                "wallet_address": wallet,
                wallet: "smuggled-as-key",
                "options": {"raw": private_query},
            },
        ) == "ok"

    messages = _messages(caplog)
    assert "tool_execute name=lookup" in messages
    assert "input:string" in messages
    assert "<undeclared_object>:1" in messages
    assert "<undeclared_string>:2" in messages
    assert private_query not in messages
    assert wallet not in messages
    assert "wallet_address" not in messages
    assert "smuggled-as-key" not in messages


def test_tool_exception_result_and_log_do_not_expose_exception_text(monkeypatch, caplog):
    monkeypatch.setenv("TRADING_AUDIT_LOG", "1")
    registry = ToolRegistry()
    secret = "provider-key=do-not-expose"

    def fail(_value):
        raise RuntimeError(secret)

    registry.register_function("explode", "Explode", fail)
    with caplog.at_level(logging.INFO, logger=LOGGER_NAME):
        result = registry.execute_tool_call("explode", {"input": "private query"})

    assert result == "错误：执行工具 'explode' 时发生内部异常，请稍后重试"
    assert secret not in result
    assert secret not in _messages(caplog)
    assert "exception_type=RuntimeError" in _messages(caplog)


def test_unknown_tool_name_cannot_smuggle_private_data_into_audit_log(monkeypatch, caplog):
    monkeypatch.setenv("TRADING_AUDIT_LOG", "true")
    registry = ToolRegistry()
    private_name = "Ezvpc33YPrivateWalletAddress"

    with caplog.at_level(logging.INFO, logger=LOGGER_NAME):
        result = registry.execute_tool_call(private_name, {"private-query-as-key": "value"})

    assert result == f"错误：未找到名为 '{private_name}' 的工具。"
    messages = _messages(caplog)
    assert "tool_execute name=<unknown>" in messages
    assert private_name not in messages
    assert "private-query-as-key" not in messages


def test_production_configuration_keeps_tool_audit_opt_in():
    compose = (REPOSITORY_ROOT / "compose.yaml").read_text(encoding="utf-8")
    example = (REPOSITORY_ROOT / ".env.example").read_text(encoding="utf-8")

    assert "TRADING_AUDIT_LOG: ${TRADING_AUDIT_LOG:-0}" in compose
    assert "# TRADING_AUDIT_LOG=0" in example
    assert "TRADING_AUDIT_LOG:-1" not in compose

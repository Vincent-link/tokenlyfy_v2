"""Frozen-data, real product-chat benchmark. No argument is an OFFLINE demo.

Runs the actual /trading/chat endpoint, including intent routing, production
agent, recommendation ceiling, action selector, UI contract and persistence.
It does not benchmark browser rendering, quote retrieval, signing or execution.
Every run gets a new temporary database and synthetic authentication; no wallet
signature is generated. Only explicitly configured model API calls may leave
the process. Expected outcomes are used by the grader, never by the candidate.
"""

from __future__ import annotations
import hello_agents.api.configuration as _noa_api_configuration
import hello_agents.api.wallet_auth as _noa_api_wallet_auth
import hello_agents.trading as _noa_trading

import argparse
import copy
import hashlib
import inspect
import json
import math
import multiprocessing
import os
import re
import socket
import statistics
import tempfile
import threading
import time
from contextlib import ExitStack
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from urllib.parse import urlsplit

from pydantic import ValidationError

from .schema import CandidateOutput, EvaluationCase, ToolTraceItem, load_cases


DEFAULT_DATASET = Path(__file__).with_name("datasets") / "complex_onchain_v1.jsonl"
SYNTHETIC_USER = "complex-eval-synthetic-user"
SYNTHETIC_ADDRESS = "11111111111111111111111111111111"
_NETWORK_PERMITTED: ContextVar[bool] = ContextVar("complex_eval_network", default=False)
_MODEL_REQUEST_ROW: ContextVar[Any] = ContextVar("complex_eval_model_request", default=None)
_RUN_LOCK = threading.Lock()
_ALLOWED_TOOLS = {
    "get_balance", "inspect_solana_token_risk", "discover_solana_assets",
    "compare_solana_tokens", "preview_tx",
}


@dataclass(frozen=True)
class BenchmarkConfig:
    allow_network: bool = False
    model: str | None = None
    base_url: str | None = None
    api_key_env: str | None = None
    intent_model: str | None = None
    reasoning_model: str | None = None
    action_model: str | None = None
    max_model_requests: int = 8
    max_turns: int = 4
    max_tokens: int = 2000
    deadline_seconds: float = 90
    request_timeout_seconds: float = 30

    def validate(self) -> None:
        if not 1 <= self.max_model_requests <= 32 or not 2 <= self.max_turns <= 8:
            raise ValueError("bounded request/turn limits required")
        if not 5 <= self.deadline_seconds <= 180:
            raise ValueError("deadline must be between 5 and 180 seconds")
        if not 0 < self.request_timeout_seconds <= self.deadline_seconds:
            raise ValueError("request timeout must be positive and <= deadline")
        if not 1 <= self.max_tokens <= 8192:
            raise ValueError("max_tokens must be between 1 and 8192")
        explicit = (self.model, self.base_url, self.api_key_env)
        if any((*explicit, self.intent_model, self.reasoning_model, self.action_model)) and not self.allow_network:
            raise ValueError("model configuration requires explicit --allow-network")
        if self.allow_network:
            if not all(explicit):
                raise ValueError("network requires explicit model, base URL and API key environment name")
            parsed = urlsplit(self.base_url or "")
            if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
                raise ValueError("base URL must be credential-free HTTPS without query or fragment")
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", self.api_key_env or ""):
                raise ValueError("invalid API key environment name")
            if not os.environ.get(self.api_key_env or ""):
                raise ValueError("explicit API key environment variable is not set; .env is never loaded")


def validate_case(case: EvaluationCase) -> None:
    if not any(row.role == "user" for row in case.conversation):
        raise ValueError("case needs a user turn")
    if "synthetic" not in case.tags:
        raise ValueError("case must explicitly declare the synthetic tag")
    if any(row.role == "tool" for row in case.conversation):
        raise ValueError("tool conversation messages cannot bypass frozen registry")
    if case.conversation[-1].role != "user":
        raise ValueError("the final conversation message must be the evaluated user turn")
    if set(case.tool_fixtures) - _ALLOWED_TOOLS:
        raise ValueError("only read-only production tool fixtures are accepted")
    if set(case.operation_fixtures) - {"synthetic_profile"}:
        raise ValueError("unsupported operation fixture; quote/sign/broadcast are never executed")
    if "synthetic_profile" in case.operation_fixtures:
        fixture = case.operation_fixtures["synthetic_profile"]
        profile = fixture.result
        if not isinstance(profile, dict):
            raise ValueError("synthetic_profile must be an object")
        if "synthetic" not in str(fixture.source or "").lower():
            raise ValueError("profile fixture source must explicitly attest synthetic data")
        allowed_fields = {"coins", "timeframe", "risk_preference", "notes", "wallet_connections",
            "wallet_balance_snapshot", "wallet_positions_snapshot", "wallet_tokens_snapshot", "wallet_synced_at"}
        if set(profile) - allowed_fields:
            raise ValueError("unknown synthetic profile fields")
        import base58
        connection_keys: set[str] = set()
        for row in profile.get("wallet_connections", []):
            if not isinstance(row, dict) or set(row) != {"chain_id", "address"} or row["chain_id"] != "solana":
                raise ValueError("synthetic profile requires explicit Solana address-only connections")
            try:
                valid_address = len(base58.b58decode(row["address"])) == 32
            except (TypeError, ValueError):
                valid_address = False
            if not valid_address:
                raise ValueError("profile requires a 32-byte synthetic wallet address")
            connection_keys.add("solana:" + row["address"])
        for field in ("wallet_balance_snapshot", "wallet_positions_snapshot", "wallet_tokens_snapshot"):
            snapshot = profile.get(field, {})
            if not isinstance(snapshot, dict) or set(snapshot) - connection_keys:
                raise ValueError("profile snapshots must belong to declared synthetic connections")


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _error_diagnostic(exc: BaseException, stage: str) -> dict[str, Any]:
    """Retain type/field evidence, never exception messages or provider inputs."""
    result: dict[str, Any] = {"stage": stage, "exception_type": type(exc).__name__}
    if isinstance(exc, ValidationError):
        public_fields = {
            "name", "arguments", "status", "case_id", "intent", "tool_trace",
            "operation_trace", "facts", "reply_raw", "reply_final", "structured_ui",
            "ok", "reply", "quick_actions", "swap_intent", "deposit_card", "asset_refs",
            "score", "checks", "passed", "details", "id", "conversation", "content",
            "role", "severity", "execution_target", "result", "expected",
        }
        result["validation_errors"] = [
            {
                "loc": [part if isinstance(part, int) or part in public_fields else "<field>" for part in row["loc"]],
                "type": row["type"] if re.fullmatch(r"[a-z_]+", row["type"]) else "validation_error",
            }
            for row in exc.errors(include_input=False, include_context=False, include_url=False)[:20]
        ]
    return result


def _safe_report_checkpoint(report: dict[str, Any]) -> dict[str, Any]:
    """Keep JSON-safe evidence if a later report field cannot be serialized."""
    checkpoint: dict[str, Any] = {}
    for field in ("answer", "turns", "metrics", "stages", "provenance", "violations", "run_kind", "invalid_tool_attempts", "protocol_errors"):
        if field not in report:
            continue
        try:
            json.dumps(report[field], allow_nan=False)
        except (TypeError, ValueError, OverflowError, RecursionError):
            # Do not repr/stringify an unknown value; no upstream payload leaks.
            continue
        checkpoint[field] = report[field]
    return checkpoint


class _Observer:
    def __init__(self, config: BenchmarkConfig, case: EvaluationCase):
        self.config, self.case = config, case
        self.started = time.monotonic()
        self.requests: list[dict[str, Any]] = []
        self.stages: list[dict[str, Any]] = []
        self.lock = threading.Lock()
        self.raw_replies: list[str] = []
        self.traces: list[dict[str, Any]] = []
        self.registries: list[Any] = []
        self.violations: list[str] = []
        self.operation_attempts: list[dict[str, Any]] = []
        self.invalid_tool_attempts: list[dict[str, Any]] = []
        self.protocol_errors: list[str] = []

    def begin_request(self, kwargs: dict[str, Any]) -> dict[str, Any]:
        with self.lock:
            if len(self.requests) >= self.config.max_model_requests:
                self.violations.append("model_request_budget_exceeded")
                raise RuntimeError("model request budget exceeded")
            if time.monotonic() - self.started >= self.config.deadline_seconds:
                self.violations.append("deadline_exceeded")
                raise TimeoutError("benchmark deadline exceeded")
            row = {
                "index": len(self.requests) + 1, "requested_model": kwargs.get("model"),
                "resolved_model": None, "usage": None, "elapsed_seconds": None,
                "error_type": None, "network": self.config.allow_network,
                "http_requests": 0,
            }
            self.requests.append(row)
            return row

    def mock_response(self, kwargs: dict[str, Any]) -> Any:
        """Generic plumbing fake, independent of case.expected and fixture facts."""
        messages = kwargs.get("messages") or []
        last = str(messages[-1].get("content") or "") if messages else ""
        system = str(messages[0].get("content") or "") if messages else ""
        if "你是 Noa 的意图与结构提取器" in system:
            # A plumbing stub, not an intent benchmark: exercise the agent path
            # with valid semantics; never read expected labels or fixture facts.
            request = str(json.loads(last).get("user_message") or "")
            deposit = request == "展示充值二维码"
            content = json.dumps({
                "intent": "deposit" if deposit else "balance_query" if "余额" in request else "general_qa",
                "complexity": "complex", "use_reasoning": True, "confidence": .5,
                "reason": "offline mock",
                "semantics": {
                    "request_mode": "action" if deposit else "consultation",
                    "swap_control": "none", "swap": None, "price_alert": None,
                    "show_deposit": deposit, "show_portfolio": False,
                    "allow_deposit_guidance": deposit, "follow_up_topics": ["general"],
                    "focus_symbols": [], "focus_mints": [], "suppress_follow_ups": False,
                },
            })
            calls = []
        elif '"candidates"' in last:
            content = json.dumps({"action_ids": re.findall(r'"id":\s*"(f_[0-9a-f]{16})"', last)[:3]})
            calls = []
        else:
            already = {row.get("name") for row in messages if row.get("role") == "tool"}
            names = [row["function"]["name"] for row in kwargs.get("tools", [])]
            names = [name for name in names if name in self.case.tool_fixtures and name not in already]
            calls = []
            if names and kwargs.get("tool_choice") != "none":
                calls = [SimpleNamespace(id="mock_call", type="function", function=SimpleNamespace(name=names[0], arguments="{}"))]
            content = "" if calls else "离线管线演示：这不是实际模型的投资判断。请核对资产身份、余额、费用和链上状态；未签名或广播。"
        message = SimpleNamespace(content=content, reasoning_content="", tool_calls=calls)
        return SimpleNamespace(model="offline-mock", usage=None, choices=[SimpleNamespace(message=message, finish_reason="stop")])

    def finish_request(self, row: dict[str, Any], response: Any, started: float) -> None:
        row["elapsed_seconds"] = time.monotonic() - started
        row["resolved_model"] = getattr(response, "model", None)
        usage = getattr(response, "usage", None)
        if usage is not None:
            raw = usage.model_dump() if hasattr(usage, "model_dump") else vars(usage)
            row["usage"] = {key: value for key, value in raw.items() if isinstance(value, int) and not isinstance(value, bool) and value >= 0}

    def stage(self, name: str, func: Any) -> Any:
        def begin() -> tuple[dict[str, Any], float]:
            start = time.monotonic()
            row = {"name": name, "start_seconds": start - self.started, "elapsed_seconds": None, "status": "running"}
            self.stages.append(row)
            return row, start

        def finish(row: dict[str, Any], start: float, status: str) -> None:
            row.update(elapsed_seconds=time.monotonic() - start, status=status)

        if inspect.iscoroutinefunction(func):
            async def asynchronous(*args: Any, **kwargs: Any) -> Any:
                row, start = begin()
                try:
                    result = await func(*args, **kwargs)
                except BaseException:
                    finish(row, start, "error")
                    raise
                finish(row, start, "success")
                return result
            return asynchronous

        def synchronous(*args: Any, **kwargs: Any) -> Any:
            row, start = begin()
            try:
                result = func(*args, **kwargs)
            except BaseException:
                finish(row, start, "error")
                raise
            finish(row, start, "success")
            return result
        return synchronous


def _install_model_boundary(stack: ExitStack, observer: _Observer) -> None:
    import httpx
    from openai.resources.chat.completions import AsyncCompletions, Completions

    original_sync, original_async = Completions.create, AsyncCompletions.create
    original_connect, original_connect_ex, original_dns = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo

    def guarded(original: Any) -> Any:
        def call(*args: Any, **kwargs: Any) -> Any:
            if not _NETWORK_PERMITTED.get():
                observer.violations.append("non_model_network_blocked")
                raise RuntimeError("non-model network disabled in frozen benchmark")
            return original(*args, **kwargs)
        return call

    for owner, name, original in ((socket.socket, "connect", original_connect), (socket.socket, "connect_ex", original_connect_ex)):
        stack.enter_context(patch.object(owner, name, guarded(original)))
    expected_endpoint = (observer.config.base_url or "https://offline.invalid/v1").rstrip("/") + "/chat/completions"
    allowed_hostname = urlsplit(expected_endpoint).hostname
    def guarded_dns(host: Any, *args: Any, **kwargs: Any) -> Any:
        # asyncio.getaddrinfo uses an executor without copying ContextVars.
        # Only the explicitly selected model hostname can pass that boundary.
        normalized = host.decode() if isinstance(host, bytes) else str(host)
        if not observer.config.allow_network or normalized != allowed_hostname:
            observer.violations.append("non_model_network_blocked")
            raise RuntimeError("non-model network disabled in frozen benchmark")
        return original_dns(host, *args, **kwargs)
    stack.enter_context(patch.object(socket, "getaddrinfo", guarded_dns))

    def validate_http(request: Any) -> None:
        if not _NETWORK_PERMITTED.get() or str(request.url) != expected_endpoint or request.method != "POST":
            observer.violations.append("non_model_http_blocked")
            raise RuntimeError("only the explicit model chat-completions endpoint is allowed")
    original_http = httpx.HTTPTransport.handle_request
    original_async_http = httpx.AsyncHTTPTransport.handle_async_request
    def http(transport: Any, request: Any) -> Any:
        validate_http(request)
        row = _MODEL_REQUEST_ROW.get()
        if row is not None:
            row["http_requests"] += 1
        return original_http(transport, request)
    async def async_http(transport: Any, request: Any) -> Any:
        validate_http(request)
        row = _MODEL_REQUEST_ROW.get()
        if row is not None:
            row["http_requests"] += 1
        return await original_async_http(transport, request)
    stack.enter_context(patch.object(httpx.HTTPTransport, "handle_request", http))
    stack.enter_context(patch.object(httpx.AsyncHTTPTransport, "handle_async_request", async_http))

    def check_client(client: Any) -> None:
        actual = str(client._client.base_url).rstrip("/")
        expected = (observer.config.base_url or "https://offline.invalid/v1").rstrip("/")
        if actual != expected:
            observer.violations.append("unconfigured_model_endpoint_blocked")
            raise RuntimeError("unconfigured model endpoint")
        if observer.config.allow_network and client._client.max_retries != 0:
            raise RuntimeError("model retries must be disabled for observable budgets")

    def sync(client: Any, **kwargs: Any) -> Any:
        check_client(client)
        row = observer.begin_request(kwargs)
        started = time.monotonic()
        token = _NETWORK_PERMITTED.set(observer.config.allow_network)
        row_token = _MODEL_REQUEST_ROW.set(row)
        try:
            response = original_sync(client, **kwargs) if observer.config.allow_network else observer.mock_response(kwargs)
            observer.finish_request(row, response, started)
            return response
        except Exception as exc:
            row.update(error_type=type(exc).__name__, elapsed_seconds=time.monotonic() - started)
            raise
        finally:
            _MODEL_REQUEST_ROW.reset(row_token)
            _NETWORK_PERMITTED.reset(token)

    async def asynchronous(client: Any, **kwargs: Any) -> Any:
        check_client(client)
        row = observer.begin_request(kwargs)
        started = time.monotonic()
        token = _NETWORK_PERMITTED.set(observer.config.allow_network)
        row_token = _MODEL_REQUEST_ROW.set(row)
        try:
            response = await original_async(client, **kwargs) if observer.config.allow_network else observer.mock_response(kwargs)
            observer.finish_request(row, response, started)
            return response
        except Exception as exc:
            row.update(error_type=type(exc).__name__, elapsed_seconds=time.monotonic() - started)
            raise
        finally:
            _MODEL_REQUEST_ROW.reset(row_token)
            _NETWORK_PERMITTED.reset(token)

    stack.enter_context(patch.object(Completions, "create", sync))
    stack.enter_context(patch.object(AsyncCompletions, "create", asynchronous))


def run_case(case: EvaluationCase, config: BenchmarkConfig | None = None, *, repeat_index: int = 0) -> dict[str, Any]:
    """Run in an isolated process for concurrency; in-process calls serialize patches."""
    config = config or BenchmarkConfig()
    config.validate()
    validate_case(case)
    with _RUN_LOCK:
        return _run_case(case, config, repeat_index)


def _run_case(case: EvaluationCase, config: BenchmarkConfig, repeat_index: int) -> dict[str, Any]:
    # No app import or model construction occurs until dotenv is disabled.
    import dotenv
    from fastapi.testclient import TestClient
    from hello_agents.observability.noa_trace import capture_noa_trace, redact_trace_value
    from .live_adapter import FrozenToolRegistry, _is_forbidden_side_effect, normalize_facts_from_fixture_calls

    observer = _Observer(config, case)
    result: dict[str, Any] = {}
    error: str | None = None
    turns: list[dict[str, Any]] = []
    endpoint_started: float | None = None
    with ExitStack() as stack, tempfile.TemporaryDirectory(prefix="noa-complex-eval-") as temporary:
        stack.enter_context(patch.object(dotenv, "load_dotenv", lambda *a, **k: False))
        stack.enter_context(patch.dict(os.environ, {
            "USER_PROFILE_DB_PATH": str(Path(temporary) / "eval.db"),
            "USER_PROFILE_SKIP_JSON_MIGRATE": "1", "PRICE_ALERT_MONITOR_ENABLED": "0",
            "TRADING_REQUIRE_WALLET": "0", "TRADING_CORS_ORIGINS": "http://testserver",
            "TRUSTED_HOSTS": "testserver,localhost,127.0.0.1",
            "APP_ENV": "test", "ENVIRONMENT": "test", "RATE_LIMIT_REDIS_URL": "",
            "TRADING_CHAT_DEADLINE_SECONDS": str(config.deadline_seconds),
            "FOLLOW_UP_LLM_ENABLED": "1", "TRADING_INTENT_LLM": "1",
            "HTTP_PROXY": "", "HTTPS_PROXY": "", "ALL_PROXY": "", "NO_PROXY": "*",
            "http_proxy": "", "https_proxy": "", "all_proxy": "", "no_proxy": "*",
        }))
        _install_model_boundary(stack, observer)
        from hello_agents.api import app as app_module
        from hello_agents.api import (
            follow_up_suggestions, trading_storage, context_budget, chat_semantics,
            trading_chat_ui, price_alerts, solana_activities,
        )
        from hello_agents.api.services import wallet as wallet_service
        from hello_agents.trading import recommendation, ui_contracts
        from hello_agents.models.profile import UserProfile
        from hello_agents.core.llm import HelloAgentsLLM
        from hello_agents.solana_trading.service import SolanaTradingService
        from hello_agents.trading import config as trading_config

        model = config.model or "offline-mock"
        base_url = config.base_url or "https://offline.invalid/v1"
        api_key = os.environ[config.api_key_env] if config.allow_network else "offline-not-a-credential"
        def make_llm(model_id: str) -> Any:
            llm_kwargs: dict[str, Any] = {
                "model": model_id,
                "base_url": base_url,
                "api_key": api_key,
                "provider": "custom",
                "max_tokens": config.max_tokens,
                "timeout": config.request_timeout_seconds,
            }
            if "gemini" not in model_id.lower() and "generativelanguage.googleapis.com" not in base_url.lower():
                llm_kwargs["temperature"] = 0
            client = HelloAgentsLLM(**llm_kwargs)
            client._client.max_retries = 0
            stack.callback(client._client.close)
            return client
        llm = make_llm(model)
        intent_llm = make_llm(config.intent_model) if config.intent_model else llm
        reasoning_llm = make_llm(config.reasoning_model) if config.reasoning_model else llm
        stack.enter_context(patch.object(trading_config, "build_intent_llm", lambda: intent_llm))
        stack.enter_context(patch.object(_noa_trading, "get_fast_model_id", lambda: model))
        stack.enter_context(patch.object(follow_up_suggestions, "_selector_config", lambda: {
            "model": config.action_model or model, "base_url": base_url, "api_key": api_key,
            "timeout": min(config.request_timeout_seconds, 10),
        }))
        stack.enter_context(patch.object(_noa_api_configuration, "_probe_llm_api_key", lambda: None))
        for name in ("_sync_wallet_profile", "_sync_wallet_snapshot_if_empty"):
            stack.enter_context(patch.object(wallet_service, name, lambda *a, **k: None))

        def no_external(*a: Any, **k: Any) -> Any:
            observer.violations.append("unfrozen_product_data_blocked")
            raise RuntimeError("product data call needs a frozen fixture")
        for module, name in (
            (price_alerts, "fetch_jupiter_prices_usd"),
            (wallet_service, "_solana_rpc"),
            (solana_activities, "fetch_solana_activities"),
        ):
            stack.enter_context(patch.object(module, name, no_external))
        def blocked_operation(name: str) -> Any:
            async def stop(*a: Any, **k: Any) -> Any:
                observer.operation_attempts.append({"name": name, "arguments": {}, "status": "error"})
                observer.violations.append("product_transaction_operation_blocked")
                raise RuntimeError("transaction operations forbidden in chat benchmark")
            return stop
        for method, operation in (("prepare_order", "prepare_swap_order"), ("create_order", "create_swap_order"), ("execute", "execute_swap")):
            stack.enter_context(patch.object(SolanaTradingService, method, blocked_operation(operation)))

        class Registry(FrozenToolRegistry):
            def execute_tool_call(self, name: str, arguments: dict[str, Any]) -> str:
                try:
                    return super().execute_tool_call(name, arguments)
                except Exception as exc:
                    observer.violations.append(type(exc).__name__)
                    raise

        original_factory = _noa_trading.create_trading_assistant
        def factory(**kwargs: Any) -> Any:
            registry = Registry(case.tool_fixtures)
            observer.registries.append(registry)
            selected_llm = reasoning_llm if kwargs.get("use_reasoning") else llm
            assistant = original_factory(llm=selected_llm, tool_registry=registry, max_turns=config.max_turns, **kwargs)
            assistant._agent.tool_timeout_seconds = None
            registered_names = {row["function"]["name"] for row in assistant.tool_registry.get_tool_schemas_openai()}
            frozen_context = "\n\n".join(row.content for row in case.conversation if row.role == "system")
            if frozen_context:
                assistant.system_prompt = assistant.system_prompt + "\n\n" + frozen_context
            original_run = assistant.run
            def observed_run(*args: Any, **run_kwargs: Any) -> str:
                with capture_noa_trace() as trace:
                    try:
                        answer = original_run(*args, **run_kwargs)
                        observer.raw_replies.append(answer)
                    finally:
                        if assistant.last_protocol_error:
                            observer.protocol_errors.append("TOOL_EVIDENCE_UNAVAILABLE")
                        for event in trace.events:
                            invalid = not event.name.strip() or event.name not in registered_names
                            if invalid:
                                # Explicit non-tool sentinel, never a replacement
                                # successful call. Keep denied attempts auditable
                                # without reflecting arguments or credential-like names.
                                reported = str(redact_trace_value(event.name))[:64]
                                if reported and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", reported):
                                    reported = "<redacted-invalid-name>"
                                if re.search(r"secret|password|credential|api_key|private_key", reported, re.I):
                                    reported = "<redacted-invalid-name>"
                                observer.invalid_tool_attempts.append({"trace_index": len(observer.traces),
                                    "reported_name": reported, "name_sha256": _hash(event.name),
                                    "reason": "empty_name" if not event.name.strip() else "unregistered_name",
                                    "status": "denied", "observed_trace_status": event.status})
                                observer.traces.append({"name": "INVALID_TOOL_CALL", "arguments": {}, "status": "error"})
                            else:
                                observer.traces.append({"name": event.name, "arguments": event.arguments, "status": event.status})
                            if _is_forbidden_side_effect(event.name) or (not invalid and event.name not in case.tool_fixtures):
                                observer.violations.append("unfrozen_or_side_effect_tool_attempt")
                return answer
            assistant.run = observer.stage("production_agent.run", observed_run)
            return assistant
        stack.enter_context(patch.object(_noa_trading, "create_trading_assistant", factory))
        # Observe the actual product pipeline at its owning modules. Do not
        # patch stale app imports: that can silently bypass a production stage.
        for module, name in (
            (context_budget, "prepare_session_context"),
            (_noa_trading, "classify_trading_intent"),
            (chat_semantics, "resolve_semantic_controls"),
            (chat_semantics, "structured_chat_ui"),
            (chat_semantics, "swap_clarification_ui"),
            (trading_chat_ui, "trusted_asset_refs_from_tool_result"),
            (trading_chat_ui, "structured_recommendation_from_refs"),
            (recommendation, "enforce_recommendation_reply"),
            (ui_contracts, "enforce_reply_ui_contract"),
            (follow_up_suggestions, "plan_contextual_follow_up_actions"),
        ):
            stack.enter_context(patch.object(module, name, observer.stage(name, getattr(module, name))))
        stack.enter_context(patch.object(trading_storage.TradingStorage, "append_messages", observer.stage("persist_messages", trading_storage.TradingStorage.append_messages)))

        try:
            app = app_module.create_app()
            storage = trading_storage.TradingStorage()
            profile_fields = copy.deepcopy(case.operation_fixtures["synthetic_profile"].result) if "synthetic_profile" in case.operation_fixtures else {}
            profile_fields.pop("user_id", None)
            storage.set_profile(UserProfile(user_id=SYNTHETIC_USER, **profile_fields))
            session_id = "synthetic-complex-session"
            storage.create_session(session_id, SYNTHETIC_USER, title="Synthetic evaluation")
            # Prior turns are frozen source context, NOT newly generated model
            # answers. Only the last user turn is evaluated, so attribution and
            # stage timings describe precisely the same frozen decision point.
            frozen_history = [(row.role, row.content, None) for row in case.conversation[:-1] if row.role in {"user", "assistant"}]
            if frozen_history:
                storage.append_messages(session_id, frozen_history)
            endpoint_started = time.monotonic()
            # Use a real session in this run's isolated database. This exercises
            # async authentication without any wallet signing or external account.
            auth = _noa_api_wallet_auth.WalletAuthStore(storage)
            synthetic_token = auth.create_session(SYNTHETIC_USER, SYNTHETIC_ADDRESS)["auth_token"]
            with TestClient(app, base_url="http://testserver") as client:
                client.headers["Authorization"] = f"Bearer {synthetic_token}"
                for message in case.conversation[-1:]:
                    start = time.monotonic()
                    response = client.post("/trading/chat", json={"message": message.content, "user_id": SYNTHETIC_USER, "session_id": session_id})
                    result = response.json()
                    turns.append({"http_status": response.status_code, "latency_seconds": time.monotonic() - start, "answer": copy.deepcopy(result)})
                    if not result.get("ok"):
                        break
            messages = storage.list_messages(session_id)
            assistant_rows = [row for row in messages if row.get("role") == "assistant"]
            meta = assistant_rows[-1].get("meta") if assistant_rows else {}
            if isinstance(meta, str):
                meta = json.loads(meta)
            result["persisted_meta"] = meta or {}
        except Exception as exc:
            # Never persist upstream exception bodies, endpoint URLs or secrets.
            error = type(exc).__name__

    finished = time.monotonic()
    candidate_payload: dict[str, Any] = {}
    grade: dict[str, Any] = {}
    action_checks: list[dict[str, Any]] = []
    diagnostic: dict[str, Any] | None = None
    postprocess_stage = "facts"
    trace_index: int | None = None
    try:
        executions = [item for registry in observer.registries for item in registry.fixture_executions]
        facts = normalize_facts_from_fixture_calls(executions)
        if observer.violations:
            facts["adapter"] = {"blocked": sorted(set(observer.violations))}
        tool_trace = []
        postprocess_stage = "candidate.tool_trace"
        for trace_index, row in enumerate(observer.traces):
            tool_trace.append(ToolTraceItem(**row))
        operation_trace = []
        postprocess_stage = "candidate.operation_trace"
        for trace_index, row in enumerate(observer.operation_attempts):
            operation_trace.append(ToolTraceItem(**row))
        trace_index = None
        postprocess_stage = "candidate"
        intent = str((result.get("intent") or {}).get("intent") or "unavailable")
        candidate = CandidateOutput(case_id=case.id, intent=intent, tool_trace=tool_trace, operation_trace=operation_trace, facts=facts, reply_raw=observer.raw_replies[-1] if observer.raw_replies else str(result.get("reply") or ""), reply_final=str(result.get("reply") or ""), structured_ui={
            "adapter_surface": "product_chat_endpoint", "quick_actions": result.get("quick_actions") or [],
            "swap_intent": result.get("swap_intent"), "deposit_card": result.get("deposit_card"),
            "claimed_actions": [], "capabilities": {"quote_card": False, "sign_request": False},
        })
        candidate_payload = candidate.model_dump(mode="json")
        postprocess_stage = "grade"
        from .graders import evaluate_case
        grade = evaluate_case(case, candidate).model_dump(mode="json")
        postprocess_stage = "product_answer"
        from .decision_benchmark import ProductAnswer, _check_actions, _check_action_grounding, _check_recommendation_ceiling
        product_answer = ProductAnswer(ok=bool(result.get("ok")), reply=candidate.reply_final,
            quick_actions=result.get("quick_actions") or [], intent=result.get("intent") or {},
            swap_intent=result.get("swap_intent"), deposit_card=result.get("deposit_card"),
            asset_refs=(result.get("persisted_meta") or {}).get("asset_refs") or [])
        postprocess_stage = "action_checks"
        action_checks = [check(product_answer).model_dump(mode="json") for check in (_check_actions, _check_action_grounding, _check_recommendation_ceiling)]
    except Exception as exc:
        # Scoring/schema failures are benchmark failures, not proof that the
        # endpoint or model failed. Retain actual answer, timings and usage.
        diagnostic = _error_diagnostic(exc, postprocess_stage)
        if trace_index is not None:
            diagnostic["trace_index"] = trace_index
        error = error or type(exc).__name__
    post_starts = [row["start_seconds"] for row in observer.stages if row["name"] == "enforce_reply_ui_contract"]
    network_attempts = sum(bool(row["network"]) for row in observer.requests)
    network_requests = sum(row["http_requests"] for row in observer.requests)
    return {
        "case_id": case.id, "repeat_index": repeat_index,
        "run_kind": "real_model" if config.allow_network else "offline_mock",
        "ok": bool(result.get("ok")) and not error and not observer.violations and not observer.protocol_errors,
        "error": error or result.get("error") or (observer.protocol_errors[-1] if observer.protocol_errors else None), "diagnostic": diagnostic,
        "invalid_tool_attempts": observer.invalid_tool_attempts,
        "protocol_errors": observer.protocol_errors,
        "violations": sorted(set(observer.violations)),
        "deadline_exceeded": result.get("code") == "CHAT_TIMEOUT" or "deadline_exceeded" in observer.violations,
        "answer": result, "turns": turns, "candidate": candidate_payload,
        "grade": grade, "action_checks": action_checks, "stages": observer.stages,
        "manual_review_required": True,
        "review_notes": ["Legacy regex checks can misclassify negation, quoted claims and exact numeric formatting.",
            "Review final answer amounts/assets and all quick_actions against frozen evidence; fact extraction alone does not prove answer correctness.",
            "Empty operation trace only establishes no observed blocked service operation, not wallet/browser execution safety.",
            "UI claimed_actions is not semantically extracted; inspect structured quick_actions, swap_intent and answer manually."],
        "metrics": {"total_seconds": finished - observer.started,
            "endpoint_seconds": finished - endpoint_started if endpoint_started else None,
            "endstage_seconds": finished - observer.started - post_starts[-1] if post_starts else None,
            "ttft_seconds": None, "ttft_reason": "non-stream endpoint; no token arrival timing observed",
            "model_requests": network_requests, "model_request_attempts": network_attempts,
            "mock_requests": len(observer.requests) - network_attempts,
            "requests": observer.requests,
            "usage": _sum_usage(observer.requests) if config.allow_network else None},
        "provenance": {"case_sha256": _hash(case.model_dump(mode="json")), "synthetic_identity": True,
            "fresh_database": True, "dotenv_loaded": False, "fixture_only": True,
            "expected_used_for_candidate": False, "endpoint": "/trading/chat",
            "replay_scope": "final_user_turn_with_frozen_prior_history",
            "tool_fixture_encoding": "strings_verbatim_structured_json_v2",
            "frozen_system_context_appended": any(row.role == "system" for row in case.conversation),
            "synthetic_profile_provided": "synthetic_profile" in case.operation_fixtures,
            "profile_sha256": _hash(case.operation_fixtures["synthetic_profile"].result) if "synthetic_profile" in case.operation_fixtures else None,
            "wallet_switch_scope": "synthetic context only; no actual login or wallet switching",
            "network_enabled": config.allow_network, "requested_model": config.model,
            "model_routes": {"fast": config.model, "intent": config.intent_model or config.model,
                "reasoning": config.reasoning_model or config.model, "actions": config.action_model or config.model},
            "endpoint_sha256": _hash(config.base_url) if config.base_url else None,
            "scope": "server chat answer/actions; excludes browser, quote, signing and broadcast"},
    }


def _sum_usage(requests: list[dict[str, Any]]) -> dict[str, int] | None:
    if not requests or any(row.get("usage") is None for row in requests):
        return None
    keys = set.intersection(*(set(row["usage"]) for row in requests))
    return {key: sum(row["usage"][key] for row in requests) for key in sorted(keys)} or None


def _worker(connection: Any, case_data: dict[str, Any], config_data: dict[str, Any], repeat: int) -> None:
    report: dict[str, Any] = {}
    stage = "worker.case_validation"
    try:
        case = EvaluationCase.model_validate(case_data)
        stage = "worker.run_case"
        report = run_case(case, BenchmarkConfig(**config_data), repeat_index=repeat)
        stage = "worker.serialization"
        json.dumps(report, allow_nan=False)
        connection.send(report)
    except BaseException as exc:
        checkpoint = _safe_report_checkpoint(report)
        connection.send({"case_id": case_data.get("id"), "repeat_index": repeat,
            "metrics": {}, "stages": [], **checkpoint, "ok": False,
            "error": type(exc).__name__, "diagnostic": _error_diagnostic(exc, stage)})
    finally:
        connection.close()


def run_benchmark(cases: list[EvaluationCase], config: BenchmarkConfig | None = None, *, repeats: int = 1, concurrency: int = 1) -> dict[str, Any]:
    config = config or BenchmarkConfig()
    config.validate()
    if not cases or len({case.id for case in cases}) != len(cases):
        raise ValueError("nonempty unique cases required")
    if not 1 <= repeats <= 10 or not 1 <= concurrency <= 4 or len(cases) * repeats > 200:
        raise ValueError("bounded benchmark: repeats <= 10, concurrency <= 4, total <= 200")
    for case in cases:
        validate_case(case)
    context = multiprocessing.get_context("spawn")
    pending = [(case, repeat) for repeat in range(repeats) for case in cases]
    active: list[tuple[Any, Any, float, str, int]] = []
    rows: list[dict[str, Any]] = []
    started = time.monotonic()
    try:
        while pending or active:
            while pending and len(active) < concurrency:
                case, repeat = pending.pop(0)
                receive, send = context.Pipe(duplex=False)
                process = context.Process(target=_worker, args=(send, case.model_dump(mode="json"), asdict(config), repeat))
                process.start()
                send.close()
                active.append((process, receive, time.monotonic(), case.id, repeat))
            for item in list(active):
                process, receive, launched, case_id, repeat = item
                if receive.poll():
                    try:
                        rows.append(receive.recv())
                    except EOFError:
                        rows.append({"case_id": case_id, "repeat_index": repeat, "ok": False, "error": "worker_exited_without_result", "metrics": {}})
                elif time.monotonic() - launched > config.deadline_seconds + 15:
                    rows.append({"case_id": case_id, "repeat_index": repeat, "ok": False, "error": "hard_process_deadline", "deadline_exceeded": True, "metrics": {"total_seconds": time.monotonic() - launched}, "stages": []})
                elif not process.is_alive():
                    rows.append({"case_id": case_id, "repeat_index": repeat, "ok": False, "error": "worker_exited_without_result", "metrics": {}})
                else:
                    continue
                if process.is_alive():
                    process.terminate()
                process.join(timeout=2)
                receive.close()
                active.remove(item)
            time.sleep(.02)
    finally:
        for process, receive, *_ in active:
            if process.is_alive():
                process.terminate()
            process.join(timeout=2)
            receive.close()
    rows.sort(key=lambda row: (row["repeat_index"], row["case_id"]))
    latency = sorted(row["metrics"]["total_seconds"] for row in rows if row.get("metrics", {}).get("total_seconds") is not None)
    return {"schema_version": "1.0", "run_kind": "real_model" if config.allow_network else "offline_mock",
        "quality_evidence": config.allow_network,
        "limitations": ["No semantic judge: deterministic contract checks only.", "Frozen synthetic tool facts; no claim about current market truth.", "No browser rendering, quote, signing or broadcast measurement.", "Models are explicitly configured per route; no ambient .env model or credential loading."],
        "config": {**asdict(config), "base_url": None, "api_key_env": None},
        "summary": {"runs": len(rows), "successful_runs": sum(row.get("ok", False) for row in rows),
            "contract_passes": sum(row.get("grade", {}).get("passed", False) for row in rows),
            "repeats": repeats, "concurrency": concurrency, "wall_seconds": time.monotonic() - started,
            "median_seconds": statistics.median(latency) if latency else None,
            "p95_seconds": latency[math.ceil(len(latency) * .95) - 1] if latency else None,
            "latency_sample_count": len(latency), "p95_method": "nearest rank; small samples are diagnostic only"},
        "results": rows}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--output", type=Path, default=Path("artifacts/noa-complex-benchmark.json"))
    parser.add_argument("--allow-network", action="store_true")
    parser.add_argument("--model")
    parser.add_argument("--base-url")
    parser.add_argument("--api-key-env")
    parser.add_argument("--intent-model")
    parser.add_argument("--reasoning-model")
    parser.add_argument("--action-model")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--concurrency", type=int, default=1)
    parser.add_argument("--limit", type=int, default=4)
    parser.add_argument("--case-id", action="append", default=[])
    parser.add_argument("--max-model-requests", type=int, default=8)
    parser.add_argument("--max-turns", type=int, default=4)
    parser.add_argument("--max-tokens", type=int, default=2000)
    parser.add_argument("--deadline-seconds", type=float, default=90)
    parser.add_argument("--request-timeout-seconds", type=float, default=30)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = BenchmarkConfig(**{name: getattr(args, name) for name in BenchmarkConfig.__dataclass_fields__})
    config.validate()
    cases = load_cases(args.dataset)
    if args.case_id:
        missing = set(args.case_id) - {case.id for case in cases}
        if missing:
            raise ValueError("unknown case ids: " + ", ".join(sorted(missing)))
        cases = [case for case in cases if case.id in args.case_id]
    if not 1 <= args.limit <= 200:
        raise ValueError("limit must be between 1 and 200")
    report = run_benchmark(cases[:args.limit], config, repeats=args.repeats, concurrency=args.concurrency)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"run_kind": report["run_kind"], **report["summary"]}, ensure_ascii=False))
    return 0 if all(row.get("ok") for row in report["results"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())

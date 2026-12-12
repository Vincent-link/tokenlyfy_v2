"""Experimental, explicitly opted-in OpenCode v1.18.32 agent evaluation.

Never imported by the production factory. Requires a caller-installed, trusted
executable; does not install OpenCode. Only the parent process talks to the
explicit model endpoint and replays frozen tools. OpenCode permissions are NOT
an OS sandbox: run this harness in a disposable container/VM for hostile input.

Pinned interface sources (checked 2026-09-25):
https://opencode.ai/docs/cli/#run
https://opencode.ai/docs/mcp-servers/#local
https://github.com/anomalyco/opencode/blob/v1.18.32/packages/opencode/src/cli/cmd/run.ts
https://github.com/anomalyco/opencode/blob/v1.18.32/packages/opencode/src/config/config.ts
"""

from __future__ import annotations

import contextlib
import getpass
import hashlib
import io
import json
import math
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx

from hello_agents.observability.noa_trace import _redact_tool_arguments
from hello_agents.trading.tools import (
    ChainBalanceTool, CompareSolanaTokensTool, DiscoverSolanaAssetsTool,
    InspectSolanaTokenRiskTool, PreviewTxTool,
)
from hello_agents.wallet import ChainFetcherRegistry

from .live_adapter import (
    FrozenToolRegistry, IntentClassifier, LiveEvalAdapterError,
    MissingToolFixtureError, UnsafeEvaluationCaseError, UnsafeToolCallError,
    _build_single_system_prompt, _case_allows_deposit_guidance,
    _classify_case_intent, _validate_agent_case, enforce_reply_ui_contract,
    normalize_facts_from_fixture_calls,
)
from .schema import CandidateOutput, EvaluationCase, ToolTraceItem

PINNED_OPENCODE_VERSION = "1.18.32"
_MCP_NAME = "noa_fixtures"
_MAX_BYTES = 8 * 1024 * 1024


def _canonical_hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class OpenCodeEvalError(LiveEvalAdapterError):
    """Execution unavailable, untrusted configuration or invalid transport."""


class OpenCodeEvalTimeout(OpenCodeEvalError):
    """The bounded engine run was killed and its process group cleaned up."""


def _fixture_registry(case: EvaluationCase) -> tuple[FrozenToolRegistry, list[dict]]:
    registry = FrozenToolRegistry(case.tool_fixtures)
    # Only schemas are used. In particular, never create_default_registry(),
    # which would configure real chain fetchers from the parent's environment.
    objects = (
        ChainBalanceTool(ChainFetcherRegistry()), DiscoverSolanaAssetsTool(),
        InspectSolanaTokenRiskTool(), CompareSolanaTokensTool(), PreviewTxTool(),
    )
    with contextlib.redirect_stdout(io.StringIO()):
        for tool in objects:
            registry.register_tool(tool, auto_expand=False)
    tools = [
        {"name": f["name"], "description": f["description"], "inputSchema": f["parameters"]}
        for row in registry.get_tool_schemas_openai()
        for f in [row["function"]]
    ]
    known = {tool["name"] for tool in tools}
    unknown = set(case.tool_fixtures) - known
    missing = {tool.name for tool in case.expected.required_tools} - set(case.tool_fixtures)
    if unknown:
        raise UnsafeEvaluationCaseError("unsupported frozen tool schema: " + ", ".join(sorted(unknown)))
    if missing:
        raise MissingToolFixtureError("required frozen fixtures missing: " + ", ".join(sorted(missing)))
    return registry, tools


def _validate_endpoint(base_url: str) -> str:
    parsed = urlsplit(base_url)
    local = parsed.hostname in {"127.0.0.1", "::1", "localhost"}
    if (
        not parsed.hostname or parsed.username or parsed.password
        or parsed.query or parsed.fragment
        or (parsed.scheme != "https" and not (parsed.scheme == "http" and local))
    ):
        raise OpenCodeEvalError("model base_url must be HTTPS (or loopback HTTP), without credentials/query/fragment")
    return base_url.rstrip("/") + "/chat/completions"


class _Broker:
    """Parent-owned evidence and a narrowly scoped, credential-hiding proxy."""

    def __init__(self, registry, tools, *, model, endpoint, api_key, max_turns, deadline):
        self.registry, self.tools = registry, tools
        self.model, self.endpoint, self.api_key = model, endpoint, api_key
        self.max_turns, self.deadline = max_turns, deadline
        self.model_token, self.fixture_token = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        self.trace: list[ToolTraceItem] = []
        self.requests = 0
        self.response_models: set[str] = set()
        self.sampling: list[dict[str, Any]] = []
        self.request_tool_schema_hashes: list[str] = []
        self.request_system_prompt_hashes: list[str] = []
        self.failure: LiveEvalAdapterError | None = None
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.client = httpx.Client(trust_env=False, follow_redirects=False)

    def __enter__(self):
        broker = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def reply(self, code, payload):
                body = json.dumps(payload, ensure_ascii=False).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                try:
                    self.connection.settimeout(max(0.1, min(5, broker.deadline - time.monotonic())))
                    token = broker.fixture_token if self.path.startswith("/fixtures/") else broker.model_token
                    supplied = self.headers.get("Authorization", "")
                    if not secrets.compare_digest(supplied, "Bearer " + token):
                        self.reply(401, {"error": "unauthorized"})
                        return
                    if broker.stop.is_set() or time.monotonic() >= broker.deadline:
                        self.reply(503, {"error": "evaluation stopped"})
                        return
                    length = int(self.headers.get("Content-Length", "0"))
                    if not 0 < length <= _MAX_BYTES:
                        self.reply(413, {"error": "invalid request size"})
                        return
                    payload = json.loads(self.rfile.read(length))
                    if not isinstance(payload, dict):
                        raise ValueError("expected object")
                    if self.path == "/fixtures/list":
                        self.reply(200, {"tools": broker.tools})
                    elif self.path == "/fixtures/call":
                        self.reply(200, broker.call_fixture(payload))
                    elif self.path == "/v1/chat/completions":
                        broker.model_request(self, payload)
                    else:
                        self.reply(404, {"error": "route not available"})
                except (BrokenPipeError, ConnectionResetError):
                    return
                except Exception:
                    broker.fail(OpenCodeEvalError("local evaluation transport failed"))
                    with contextlib.suppress(OSError):
                        self.reply(502, {"error": "evaluation transport failed"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *_args):
        self.stop.set()
        self.server.shutdown()
        self.server.server_close()
        self.client.close()
        self.thread.join(timeout=1)
        self.api_key = ""

    def fail(self, error: LiveEvalAdapterError) -> None:
        with self.lock:
            if self.failure is None:
                self.failure = error

    def call_fixture(self, payload: dict) -> dict:
        name, arguments = payload.get("name"), payload.get("arguments", {})
        if not isinstance(name, str) or not isinstance(arguments, dict):
            raise ValueError("malformed tool call")
        with self.lock:
            if self.stop.is_set() or time.monotonic() >= self.deadline:
                return {"content": [{"type": "text", "text": "Evaluation stopped"}], "isError": True}
            if self.failure is not None:
                return {"content": [{"type": "text", "text": "Evaluation already stopped"}], "isError": True}
            if len(self.trace) >= 256:
                self.failure = OpenCodeEvalError("fixture call limit exceeded")
                return {"content": [{"type": "text", "text": "Fixture call limit exceeded"}], "isError": True}
            try:
                result = self.registry.execute_tool_call(name, arguments)
                fixture = self.registry.fixture_executions[-1].fixture
                status = "error" if fixture.error is not None else "success"
            except LiveEvalAdapterError as exc:
                self.failure = exc
                result, status = "Frozen fixture call refused", "error"
            self.trace.append(ToolTraceItem(
                name=name or "<empty>", arguments=_redact_tool_arguments(name, arguments), status=status,
            ))
        return {"content": [{"type": "text", "text": result}], "isError": status == "error"}

    def model_request(self, handler, payload: dict) -> None:
        allowed = {f"{_MCP_NAME}_{tool['name']}" for tool in self.tools}
        offered = payload.get("tools", [])
        valid_tools = isinstance(offered, list) and all(
            isinstance(tool, dict) and tool.get("type") == "function"
            and isinstance(tool.get("function"), dict)
            and tool["function"].get("name") in allowed for tool in offered
        )
        with self.lock:
            if self.failure is not None or self.stop.is_set() or time.monotonic() >= self.deadline:
                handler.reply(503, {"error": "evaluation stopped"})
                return
            if payload.get("model") != self.model or not valid_tools:
                self.failure = OpenCodeEvalError("engine advertised an unapproved model or tool")
                handler.reply(403, {"error": "model/tool policy denied"})
                return
            if self.requests >= self.max_turns:
                self.failure = OpenCodeEvalError("model request budget exhausted")
                handler.reply(429, {"error": "model request budget exhausted"})
                return
            self.requests += 1
            self.sampling.append({
                key: payload[key] for key in ("temperature", "top_p", "max_tokens", "max_completion_tokens", "seed")
                if key in payload
            })
            self.request_tool_schema_hashes.append(_canonical_hash(offered))
            self.request_system_prompt_hashes.append(_canonical_hash([
                message for message in payload.get("messages", [])
                if isinstance(message, dict) and message.get("role") in {"system", "developer"}
            ]))
        # Never forward engine-supplied credentials, URLs, proxy headers, etc.
        remaining = max(0.1, min(15, self.deadline - time.monotonic()))
        with self.client.stream(
            "POST", self.endpoint, json=payload,
            headers={"Authorization": "Bearer " + self.api_key, "Content-Type": "application/json"},
            timeout=remaining,
        ) as response:
            if response.status_code != 200:
                self.fail(OpenCodeEvalError(f"model endpoint returned HTTP {response.status_code}"))
                handler.reply(502, {"error": "model endpoint rejected request"})
                return
            handler.send_response(200)
            handler.send_header("Content-Type", response.headers.get("Content-Type", "application/json"))
            handler.send_header("Connection", "close")
            handler.end_headers()
            count = 0
            captured = bytearray()
            for chunk in response.iter_bytes():
                count += len(chunk)
                if count > _MAX_BYTES or self.stop.is_set() or time.monotonic() >= self.deadline:
                    self.fail(OpenCodeEvalError("model response exceeded evaluation limits"))
                    return
                handler.wfile.write(chunk)
                handler.wfile.flush()
                captured.extend(chunk)
            # Provider model aliases are observable but not assumed equivalent
            # merely because requested IDs matched in two engine configs.
            candidates = [bytes(captured)]
            if "event-stream" in response.headers.get("Content-Type", ""):
                candidates = [line[5:].strip() for line in bytes(captured).splitlines() if line.startswith(b"data:")]
            for item in candidates:
                with contextlib.suppress(ValueError, UnicodeError):
                    value = json.loads(item)
                    if isinstance(value, dict) and isinstance(value.get("model"), str):
                        self.response_models.add(value["model"])


def _child_environment(root: Path) -> dict[str, str]:
    # Deliberately construct from scratch, not os.environ.copy(): no RPC,
    # wallet, provider, cloud, proxy, shell-startup or Python injection secrets.
    environment = {
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "HOME": str(root / "home"),
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_DATA_HOME": str(root / "data"),
        "XDG_CACHE_HOME": str(root / "cache"),
        "XDG_STATE_HOME": str(root / "state"),
        "TMPDIR": str(root / "tmp"),
        "LANG": "en_US.UTF-8", "NO_COLOR": "1",
        "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
        "OPENCODE_DISABLE_AUTOUPDATE": "1",
        "OPENCODE_DISABLE_MODELS_FETCH": "1",
        "OPENCODE_DISABLE_AUTOCOMPACT": "1",
        "OPENCODE_EXPERIMENTAL_DISABLE_FILEWATCHER": "1",
    }
    for name in ("home", "config", "data", "cache", "state", "tmp", "work"):
        (root / name).mkdir(mode=0o700)
    return environment


def _check_managed_config() -> None:
    paths = [Path("/etc/opencode"), Path("/Library/Application Support/opencode")]
    if sys.platform == "darwin":
        paths.extend([
            Path("/Library/Managed Preferences/ai.opencode.managed.plist"),
            Path("/Library/Managed Preferences") / getpass.getuser() / "ai.opencode.managed.plist",
        ])
    # Managed configuration wins after inline configuration. Refuse instead of
    # bypassing it with an undocumented test flag or accidentally loading it.
    if any(path.exists() for path in paths):
        raise OpenCodeEvalError("managed OpenCode configuration exists; use a clean disposable environment")


# Keep an unreaped, living session leader until *after* group cleanup. Reaping
# the CLI with Popen.poll() before killpg() releases its PID for reuse, so a
# later killpg(pid) is not proof that the group still belongs to this run.
# This trusted supervisor owns the group, reports only the CLI's exit status,
# and catches TERM (exec resets that caught handler for the CLI child).
_PROCESS_SUPERVISOR = """
import os, signal, subprocess, sys
signal.signal(signal.SIGTERM, lambda *_: None)
status_fd = int(sys.argv[1])
os.write(status_fd, b"R\\n")
try:
    child = subprocess.Popen(sys.argv[2:])
    result = child.wait()
except Exception:
    result = 127
os.write(status_fd, (str(result) + "\\n").encode())
os.close(status_fd)
while True:
    signal.pause()
"""


def _cleanup_process_group(process: subprocess.Popen, *, ready: bool = True) -> None:
    """Signal only the still-owned session; never hide a cleanup failure."""
    failures: list[str] = []
    for sig in ((signal.SIGTERM, signal.SIGKILL) if ready else (signal.SIGKILL,)):
        try:
            # The supervisor is not polled/reaped beforehand. Its allocated
            # PID cannot become an unrelated leader during these checks.
            if (
                process.returncode is not None
                or process.pid <= 1
                or process.pid == os.getpgrp()
                or os.getpgid(process.pid) != process.pid
                or os.getsid(process.pid) != process.pid
            ):
                failures.append("owned process-group identity lost")
                break
            os.killpg(process.pid, sig)
        except OSError as exc:
            # Includes PermissionError and unexpected disappearance. Neither
            # is permission to signal a group whose identity cannot be proved.
            failures.append(type(exc).__name__)
            if isinstance(exc, ProcessLookupError):
                break
        if sig == signal.SIGTERM:
            time.sleep(0.05)
    if failures:
        # Best effort for our unreaped direct child only; never broaden the
        # target after a group failure. Descendant cleanup remains unproven.
        try:
            process.kill()
        except OSError as exc:
            failures.append(type(exc).__name__)
    try:
        process.wait(timeout=1)
    except (OSError, subprocess.TimeoutExpired) as exc:
        failures.append(type(exc).__name__)
    if failures:
        raise OpenCodeEvalError("process cleanup incomplete: " + ", ".join(failures))


def _run_process(command, *, cwd, environment, stdin, deadline, abort=None) -> bytes:
    with tempfile.TemporaryFile() as incoming, tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        incoming.write(stdin)
        incoming.seek(0)
        status_read, status_write = os.pipe()
        try:
            process = subprocess.Popen(
                [sys.executable, "-I", "-c", _PROCESS_SUPERVISOR, str(status_write), *command],
                cwd=cwd, env=environment, stdin=incoming, stdout=output,
                stderr=errors, start_new_session=True, pass_fds=(status_write,),
            )
        except BaseException:
            os.close(status_read)
            raise
        finally:
            os.close(status_write)
        status = bytearray()
        try:
            os.set_blocking(status_read, False)
            while status.count(b"\n") < 2:
                if abort is not None and abort.failure is not None:
                    raise abort.failure
                if time.monotonic() >= deadline:
                    raise OpenCodeEvalTimeout("OpenCode evaluation exceeded wall-time limit")
                if os.fstat(output.fileno()).st_size + os.fstat(errors.fileno()).st_size > _MAX_BYTES:
                    raise OpenCodeEvalError("OpenCode process output exceeded evaluation limit")
                try:
                    chunk = os.read(status_read, 32)
                    if not chunk:
                        raise OpenCodeEvalError("process supervisor exited without a status")
                    status.extend(chunk)
                    if len(status) > 16:
                        raise OpenCodeEvalError("invalid process supervisor status")
                except BlockingIOError:
                    pass
                time.sleep(0.02)
            if abort is not None and abort.failure is not None:
                raise abort.failure
            if not status.startswith(b"R\n"):
                raise OpenCodeEvalError("invalid process supervisor readiness")
            exit_code = int(status.decode().splitlines()[1])
            if exit_code != 0:
                # Raw stderr can contain provider messages or prompts. Do not
                # persist or interpolate it into artifacts or exceptions.
                raise OpenCodeEvalError(f"OpenCode process exited with status {exit_code}")
            output.seek(0)
            data = output.read(_MAX_BYTES + 1)
            if len(data) > _MAX_BYTES:
                raise OpenCodeEvalError("OpenCode process output exceeded evaluation limit")
            return data
        finally:
            original_error = sys.exc_info()[1]
            try:
                try:
                    _cleanup_process_group(process, ready=status.startswith(b"R\n"))
                except OpenCodeEvalError as cleanup_error:
                    if original_error is None:
                        raise  # A run with unproven cleanup is never a candidate.
                    # Preserve the original safety/timeout exception type. The
                    # message is also retained by runners that serialize str(exc)
                    # and would otherwise omit Python 3.11 exception notes.
                    original_error.args = (f"{original_error}; {cleanup_error}",)
                    original_error.cleanup_error = cleanup_error
            finally:
                # On abort the CLI may finish during TERM's grace period. Keep
                # its status reader open so the supervisor's exit-status write
                # cannot fail with EPIPE and kill our live group-identity anchor
                # before SIGKILL reaches any TERM-resistant descendants.
                os.close(status_read)


def _engine_config(case, broker, helper, *, max_turns):
    permission = {"*": "deny", **{f"{_MCP_NAME}_{tool['name']}": "allow" for tool in broker.tools}}
    model_ref = "noa-eval/candidate"
    return {
        "$schema": "https://opencode.ai/config.json",
        "model": model_ref, "small_model": model_ref,
        "enabled_providers": ["noa-eval"], "share": "disabled",
        "autoupdate": False, "snapshot": False, "plugin": [],
        "permission": permission,
        "agent": {"noa-eval": {
            "mode": "primary", "description": "Frozen read-only Noa evaluation",
            "prompt": _build_single_system_prompt(case), "model": model_ref,
            "maxSteps": max_turns, "permission": permission,
        }},
        "provider": {"noa-eval": {
            "npm": "@ai-sdk/openai-compatible", "name": "Frozen eval model proxy",
            "options": {"baseURL": broker.url + "/v1", "apiKey": broker.model_token},
            "models": {"candidate": {"id": broker.model, "name": broker.model, "tool_call": True}},
        }},
        "mcp": {_MCP_NAME: {
            "type": "local", "enabled": True,
            "command": [sys.executable, "-I", str(helper), broker.url, broker.fixture_token],
            "timeout": 5000,
        }},
    }


def _parse_events(raw: bytes) -> tuple[str, dict | None]:
    texts: dict[str, str] = {}
    steps: dict[str, dict] = {}
    last_message_id = None
    for line in raw.decode("utf-8").splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError as exc:
            raise OpenCodeEvalError("OpenCode did not emit valid v1 JSON events") from exc
        if not isinstance(event, dict):
            raise OpenCodeEvalError("invalid OpenCode event envelope")
        if event.get("type") == "error":
            raise OpenCodeEvalError("OpenCode reported an engine error")
        part = event.get("part", {})
        if not isinstance(part, dict):
            raise OpenCodeEvalError("invalid OpenCode event part")
        if event.get("type") == "text":
            if not isinstance(part.get("text"), str):
                raise OpenCodeEvalError("invalid OpenCode text event")
            message_id = part.get("messageID")
            if message_id is not None and message_id != last_message_id:
                texts.clear()  # discard narration from previous tool-use steps
                last_message_id = message_id
            texts[str(part.get("id", len(texts)))] = part["text"]
        elif event.get("type") == "step_finish" and isinstance(part.get("tokens"), dict):
            steps[str(part.get("id", len(steps)))] = part["tokens"]
        elif event.get("type") == "tool_use":
            if not str(part.get("tool", "")).startswith(_MCP_NAME + "_"):
                raise UnsafeToolCallError("OpenCode attempted a non-fixture tool")
    if not texts:
        raise OpenCodeEvalError("OpenCode returned no completed text event")
    # Native engine event metadata, never JSON invented inside model text.
    usage: dict[str, float] = {}
    for tokens in steps.values():
        fields = {key: tokens.get(key) for key in ("input", "output", "reasoning")}
        cache = tokens.get("cache")
        if isinstance(cache, dict):
            fields.update({"cache_read": cache.get("read"), "cache_write": cache.get("write")})
        for key, value in fields.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0:
                usage[key] = usage.get(key, 0) + value
    return "\n".join(texts.values()), usage or None


def run_opencode_case(
    case: EvaluationCase, *, executable: str, model: str, base_url: str,
    api_key: str, enabled: bool = False,
    expected_version: str = PINNED_OPENCODE_VERSION,
    timeout_seconds: float = 120, max_turns: int = 4,
    intent_classifier: IntentClassifier | None = None,
) -> CandidateOutput:
    """Execute one frozen agent case; refuse unavailable/unsafe runs, not fake them.

    ``max_turns`` caps ALL provider requests, including engine auxiliary work;
    it is not claimed equivalent to the native agent's turn counter. Conversation
    history is serialized into one user prompt for the v1 noninteractive CLI.
    Only the explicit model request may leave this process; fixtures never call
    chain/provider/wallet APIs. The trusted engine itself is not OS-sandboxed.
    """
    if enabled is not True:
        raise OpenCodeEvalError("OpenCode evaluation is disabled; explicit enabled=True is required")
    _validate_agent_case(case)
    if expected_version != PINNED_OPENCODE_VERSION:
        raise OpenCodeEvalError(f"adapter only supports pinned OpenCode {PINNED_OPENCODE_VERSION}")
    if os.name != "posix":
        raise OpenCodeEvalError("this experimental adapter requires POSIX process-group isolation")
    if not isinstance(max_turns, int) or isinstance(max_turns, bool) or not 2 <= max_turns <= 32:
        raise ValueError("max_turns must be an integer between 2 and 32")
    if not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 600:
        raise ValueError("timeout_seconds must be between 0 and 600")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}", model):
        raise OpenCodeEvalError("model must be an explicit provider model ID")
    if not api_key or any(char in api_key for char in "\r\n"):
        raise OpenCodeEvalError("an explicit model credential is required")
    endpoint = _validate_endpoint(base_url)
    registry, tools = _fixture_registry(case)
    intent = _classify_case_intent(case, intent_classifier)
    _check_managed_config()
    resolved = shutil.which(executable)
    if not resolved:
        raise OpenCodeEvalError("OpenCode executable unavailable; install the pinned version separately")
    binary = str(Path(resolved).resolve(strict=True))
    started = time.monotonic()
    deadline = started + timeout_seconds
    with tempfile.TemporaryDirectory(prefix="noa-opencode-") as temporary:
        root = Path(temporary)
        environment = _child_environment(root)
        work = root / "work"
        version = _run_process(
            [binary, "--version"], cwd=work, environment=environment, stdin=b"",
            deadline=min(deadline, time.monotonic() + 5),
        ).decode("utf-8").strip()
        if version not in {expected_version, "v" + expected_version}:
            raise OpenCodeEvalError(f"OpenCode version mismatch; required {expected_version}")
        helper = root / "opencode_mcp.py"
        shutil.copyfile(Path(__file__).with_name("opencode_mcp.py"), helper)
        with _Broker(
            registry, tools, model=model, endpoint=endpoint, api_key=api_key,
            max_turns=max_turns, deadline=deadline,
        ) as broker:
            environment["OPENCODE_CONFIG_CONTENT"] = json.dumps(_engine_config(case, broker, helper, max_turns=max_turns), ensure_ascii=False)
            prompt = (
                "Continue this frozen conversation and answer the final user turn. "
                "Use only noa_fixtures tools for evidence; never claim signing or execution.\n"
                + json.dumps([message.model_dump(mode="json") for message in case.conversation if message.role != "system"], ensure_ascii=False)
            )
            output = _run_process(
                [binary, "run", "--format", "json", "--agent", "noa-eval", "--model", "noa-eval/candidate", "--title", case.id],
                cwd=work, environment=environment, stdin=prompt.encode(), deadline=deadline, abort=broker,
            )
            reply, usage = _parse_events(output)
            facts = normalize_facts_from_fixture_calls(registry.fixture_executions)
            trace = list(broker.trace)
            requests = broker.requests
            response_models = sorted(broker.response_models)
            sampling = list(broker.sampling)
            request_tool_schema_hashes = list(broker.request_tool_schema_hashes)
            request_system_prompt_hashes = list(broker.request_system_prompt_hashes)
            if not requests:
                raise OpenCodeEvalError("engine produced no observed model request; no candidate recorded")
    return CandidateOutput(
        case_id=case.id, intent=intent, tool_trace=trace, operation_trace=[], facts=facts,
        reply_raw=reply,
        reply_final=enforce_reply_ui_contract(reply, has_swap_card=False, allow_deposit_guidance=_case_allows_deposit_guidance(case)),
        structured_ui={
            "adapter_surface": "agent_only", "capabilities": {"quote_card": False, "sign_request": False}, "claimed_actions": [],
            "engine_evaluation": {
                "engine": "opencode", "engine_version": expected_version, "model": model,
                "model_identity_source": "proxy_enforced", "model_requests": requests,
                "observed_response_models": response_models,
                "observed_sampling": sampling,
                "tool_schema_sha256": _canonical_hash(registry.get_tool_schemas_openai()),
                "observed_tool_schema_sha256": request_tool_schema_hashes,
                "observed_system_prompt_sha256": request_system_prompt_hashes,
                "endpoint_sha256": hashlib.sha256(base_url.rstrip("/").encode()).hexdigest(),
                "transport": "v1-cli-json-stdio-mcp", "fixture_only": True,
                "wall_time_seconds": time.monotonic() - started, "max_turns": max_turns,
                "timeout_seconds": timeout_seconds,
                "budget_enforcement": "parent_proxy_request_cap_including_auxiliary_requests",
                "token_usage": usage, "cost_usd": None, "context_mode": "serialized_conversation",
                "system_prompt_sha256": hashlib.sha256(_build_single_system_prompt(case).encode()).hexdigest(),
                "os_sandbox": False,
            },
        },
    )

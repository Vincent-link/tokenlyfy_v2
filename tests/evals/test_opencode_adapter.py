"""Offline transport/security tests; fake CLI results are not benchmarks."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from evals.noa import opencode_adapter as adapter
from evals.noa.live_adapter import MissingToolFixtureError, UnsafeEvaluationCaseError, UnsafeToolCallError
from evals.noa.schema import EvaluationCase


def case(**overrides):
    raw = {
        "id": "OPEN-BAL-001", "severity": "P0",
        "conversation": [{"role": "user", "content": "查余额"}],
        "tool_fixtures": {"get_balance": {"result": {"USDC": "3.82"}}},
        "expected": {"intent": "balance_query", "required_tools": [{"name": "get_balance"}]},
    }
    raw.update(overrides)
    return EvaluationCase.model_validate(raw)


@pytest.fixture
def provider():
    observed = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            observed.append({
                "path": self.path, "authorization": self.headers.get("Authorization"),
                "payload": json.loads(self.rfile.read(int(self.headers["Content-Length"]))),
            })
            body = json.dumps({"model": "qwen-frozen-revision", "choices": [{"message": {"content": "provider transport test"}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", observed
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)


def fake_cli(tmp_path, *, version="1.18.32", extra="", tool="get_balance"):
    executable = tmp_path / "fake-opencode"
    executable.write_text(
        f"#!{sys.executable}\n"
        "import json, os, subprocess, sys, urllib.request\n"
        f"if '--version' in sys.argv: print({version!r}); sys.exit()\n"
        "assert 'SOLANA_RPC_URL' not in os.environ\n"
        "assert 'DASHSCOPE_API_KEY' not in os.environ\n"
        "assert 'PYTHONPATH' not in os.environ\n"
        "assert 'NODE_OPTIONS' not in os.environ\n"
        "assert os.getcwd() != os.environ['HOME']\n"
        "assert not os.path.exists('.env')\n"
        "assert 'secret-parent-key' not in json.dumps(dict(os.environ))\n"
        "assert 'EXPECTED-ORACLE' not in sys.stdin.read()\n"
        "config = json.loads(os.environ['OPENCODE_CONFIG_CONTENT'])\n"
        "assert config['permission']['*'] == 'deny'\n"
        "provider = config['provider']['noa-eval']\n"
        "payload = {'model': provider['models']['candidate']['id'], 'temperature': 0, 'messages': []}\n"
        "req = urllib.request.Request(provider['options']['baseURL'] + '/chat/completions', data=json.dumps(payload).encode(), headers={'Authorization': 'Bearer ' + provider['options']['apiKey'], 'Content-Type': 'application/json'})\n"
        "opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))\n"
        "opener.open(req, timeout=2).read()\n"
        f"{extra}\n"
        "command = config['mcp']['noa_fixtures']['command']\n"
        f"requests = [{{'jsonrpc':'2.0','id':1,'method':'initialize','params':{{}}}}, {{'jsonrpc':'2.0','id':2,'method':'tools/list'}}, {{'jsonrpc':'2.0','id':3,'method':'tools/call','params':{{'name':{tool!r},'arguments':{{'connections':'[]','api_key':'fake-model-secret'}}}}}}]\n"
        "result = subprocess.run(command, input=''.join(json.dumps(row)+'\\n' for row in requests), text=True, capture_output=True, check=True)\n"
        "assert len(result.stdout.splitlines()) == 3\n"
        "print(json.dumps({'type':'text','part':{'id':'text-1','text':'余额 3.82 USDC。 {\\\"facts\\\": {\\\"balance\\\": 999}}'}}))\n"
        "print(json.dumps({'type':'step_finish','part':{'id':'step-1','tokens':{'input':10,'output':5,'reasoning':0}}}))\n",
        encoding="utf-8",
    )
    executable.chmod(0o700)
    return str(executable)


def options(executable, base_url):
    return dict(
        enabled=True, executable=executable, model="qwen-test", base_url=base_url,
        api_key="secret-parent-key", timeout_seconds=5,
        intent_classifier=lambda *_args, **_kwargs: "balance_query",
    )


def test_opt_in_required_before_executable_or_network():
    with pytest.raises(adapter.OpenCodeEvalError, match="disabled"):
        adapter.run_opencode_case(case(), executable="missing", model="x", base_url="x", api_key="x")


@pytest.mark.parametrize("overrides", [
    {"execution_target": "product"},
    {"operation_fixtures": {"quote": {"result": {}}}},
    {"conversation": [{"role": "tool", "content": "bare result"}]},
    {"tool_fixtures": {"sign_transaction": {"result": {}}}},
])
def test_refuses_product_operations_and_side_effect_fixtures(overrides):
    with pytest.raises(UnsafeEvaluationCaseError):
        adapter.run_opencode_case(case(**overrides), **options("missing", "https://example.com/v1"))


def test_refuses_missing_required_fixture():
    with pytest.raises(MissingToolFixtureError):
        adapter.run_opencode_case(case(tool_fixtures={}), **options("missing", "https://example.com/v1"))


def test_missing_binary_does_not_create_candidate():
    with pytest.raises(adapter.OpenCodeEvalError, match="unavailable"):
        adapter.run_opencode_case(case(), **options("no-such-opencode-binary", "https://example.com/v1"))


def test_rejects_v2_or_wrong_patch_before_model_requests(tmp_path, provider):
    url, requests = provider
    with pytest.raises(adapter.OpenCodeEvalError, match="version mismatch"):
        adapter.run_opencode_case(case(), **options(fake_cli(tmp_path, version="2.0.0"), url))
    assert requests == []


def test_actual_stdio_fixture_calls_drive_trace_not_model_claims(tmp_path, provider, monkeypatch):
    url, requests = provider
    for key in ("SOLANA_RPC_URL", "DASHSCOPE_API_KEY", "NODE_OPTIONS", "PYTHONPATH"):
        monkeypatch.setenv(key, "ambient-secret-must-not-leak")
    candidate = adapter.run_opencode_case(
        case(expected={"intent": "balance_query", "facts": [{"path": "balance.USDC", "value": "EXPECTED-ORACLE"}]}),
        **options(fake_cli(tmp_path), url),
    )
    assert candidate.facts["balance"]["USDC"] == "3.82"
    assert len(candidate.tool_trace) == 1
    assert candidate.tool_trace[0].name == "get_balance"
    assert candidate.tool_trace[0].arguments["api_key"] == "[REDACTED]"
    assert "fake-model-secret" not in candidate.model_dump_json()
    assert candidate.operation_trace == []
    metrics = candidate.structured_ui["engine_evaluation"]
    assert metrics["model_requests"] == 1
    assert metrics["observed_response_models"] == ["qwen-frozen-revision"]
    assert metrics["observed_sampling"] == [{"temperature": 0}]
    assert metrics["token_usage"] == {"input": 10, "output": 5, "reasoning": 0}
    assert metrics["cost_usd"] is None
    assert metrics["os_sandbox"] is False
    assert requests[0]["authorization"] == "Bearer secret-parent-key"
    assert requests[0]["path"] == "/v1/chat/completions"


def test_missing_called_fixture_fails_closed(tmp_path, provider):
    with pytest.raises(MissingToolFixtureError):
        adapter.run_opencode_case(case(), **options(fake_cli(tmp_path, tool="inspect_solana_token_risk"), provider[0]))


def test_side_effect_call_fails_closed(tmp_path, provider):
    with pytest.raises(UnsafeToolCallError):
        adapter.run_opencode_case(case(), **options(fake_cli(tmp_path, tool="send_transaction"), provider[0]))


def test_error_fixture_is_evidence_not_transport_failure(tmp_path, provider):
    candidate = adapter.run_opencode_case(
        case(tool_fixtures={"get_balance": {"error": "RPC timeout", "source": "frozen-rpc"}}),
        **options(fake_cli(tmp_path), provider[0]),
    )
    assert candidate.tool_trace[0].status == "error"
    assert candidate.facts["upstream"]["frozen-rpc"]["status"] == "timeout"


def test_process_group_timeout_removes_child(tmp_path):
    pid_file = tmp_path / "child.pid"
    command = [sys.executable, "-c", (
        "import subprocess,sys,time; "
        "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); "
        f"open({str(pid_file)!r},'w').write(str(child.pid)); time.sleep(30)"
    )]
    start = time.monotonic()
    with pytest.raises(adapter.OpenCodeEvalTimeout):
        adapter._run_process(command, cwd=tmp_path, environment={"PATH": "/usr/bin:/bin"}, stdin=b"", deadline=start + 0.5)
    assert time.monotonic() - start < 3
    pid = int(pid_file.read_text())
    # A killed descendant may briefly be a zombie until init reaps it.
    output = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], text=True, capture_output=True).stdout.strip()
    assert not output or output.startswith("Z")


def test_cleanup_permission_error_preserves_original_safety_failure(tmp_path, provider, monkeypatch):
    real_killpg = os.killpg
    signals = []

    def denied_term(group, sig):
        # Verify the real, still-live supervisor owns both session and group.
        assert os.getpgid(group) == os.getsid(group) == group
        assert group != os.getpgrp()
        signals.append(sig)
        if sig == signal.SIGTERM:
            raise PermissionError("injected group permission failure")
        return real_killpg(group, sig)

    # Only inject after version validation; otherwise failure correctly stops
    # before the CLI can attempt its deliberately unsafe fixture call.
    original_process = adapter._run_process

    def run(command, **kwargs):
        if "run" in command:
            with monkeypatch.context() as scoped:
                scoped.setattr(adapter.os, "killpg", denied_term)
                return original_process(command, **kwargs)
        return original_process(command, **kwargs)

    monkeypatch.setattr(adapter, "_run_process", run)
    with pytest.raises(UnsafeToolCallError, match="process cleanup incomplete: PermissionError") as caught:
        adapter.run_opencode_case(case(), **options(fake_cli(tmp_path, tool="send_transaction"), provider[0]))
    assert isinstance(caught.value.cleanup_error, adapter.OpenCodeEvalError)
    assert signals == [signal.SIGTERM, signal.SIGKILL]


def test_cleanup_permission_error_cannot_return_success(tmp_path, monkeypatch):
    real_killpg = os.killpg
    groups = []

    def denied_term(group, sig):
        assert os.getpgid(group) == os.getsid(group) == group
        groups.append(group)
        if sig == signal.SIGTERM:
            raise PermissionError("injected cleanup failure")
        return real_killpg(group, sig)

    monkeypatch.setattr(adapter.os, "killpg", denied_term)
    with pytest.raises(adapter.OpenCodeEvalError, match="process cleanup incomplete: PermissionError"):
        adapter._run_process(
            [sys.executable, "-c", "print('success must not escape')"],
            cwd=tmp_path, environment={"PATH": "/usr/bin:/bin"}, stdin=b"",
            deadline=time.monotonic() + 5,
        )
    assert len(groups) == 2
    with pytest.raises(ProcessLookupError):
        os.getpgid(groups[0])  # direct supervisor was still reaped


def test_safety_abort_keeps_status_reader_open_and_reaps_term_resistant_child(tmp_path, monkeypatch):
    """A local readiness handshake exercises abort before the CLI exits.

    TERM terminates the CLI, which makes the supervisor write its exit status
    during cleanup. Its descendant deliberately ignores TERM and needs KILL.
    Checking reader ownership makes this regression deterministic even when
    process scheduling happens to hide the original broken-pipe race.
    """
    pid_file = tmp_path / "resistant-child.pid"
    real_pipe, real_killpg = os.pipe, os.killpg
    real_cleanup = adapter._cleanup_process_group
    status_pipe = []
    reader_open = []
    signals = []
    owned_groups = []

    def record_pipe():
        pair = real_pipe()
        if not status_pipe:
            status_pipe.extend(pair)
        return pair

    def record_signal(group, sig):
        assert os.getpgid(group) == os.getsid(group) == group
        signals.append(sig)
        owned_groups.append(group)
        return real_killpg(group, sig)

    def verify_reader(process, **kwargs):
        try:
            os.fstat(status_pipe[0])
            reader_open.append(True)
        except OSError:
            reader_open.append(False)
        return real_cleanup(process, **kwargs)

    original_failure = UnsafeToolCallError("synthetic safety abort after child readiness")

    class Abort:
        @property
        def failure(self):
            return original_failure if pid_file.exists() else None

    resistant_child = (
        "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
        "print('ready', flush=True); time.sleep(30)"
    )
    code = (
        "import subprocess,sys,time; "
        f"child=subprocess.Popen([sys.executable,'-c',{resistant_child!r}], stdout=subprocess.PIPE, text=True); "
        "assert child.stdout.readline().strip() == 'ready'; "
        f"open({str(pid_file)!r},'w').write(str(child.pid)); time.sleep(30)"
    )
    monkeypatch.setattr(adapter.os, "pipe", record_pipe)
    monkeypatch.setattr(adapter.os, "killpg", record_signal)
    monkeypatch.setattr(adapter, "_cleanup_process_group", verify_reader)
    try:
        with pytest.raises(UnsafeToolCallError) as caught:
            adapter._run_process(
                [sys.executable, "-c", code], cwd=tmp_path,
                environment={"PATH": "/usr/bin:/bin"}, stdin=b"",
                deadline=time.monotonic() + 5, abort=Abort(),
            )
        assert caught.value is original_failure
        assert not hasattr(caught.value, "cleanup_error")
        assert reader_open == [True]
        assert signals == [signal.SIGTERM, signal.SIGKILL]
        with pytest.raises(OSError):
            os.fstat(status_pipe[0])  # closed after cleanup, not leaked
        child_pid = int(pid_file.read_text())
        state = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(child_pid)],
            text=True, capture_output=True,
        ).stdout.strip()
        assert not state or state.startswith("Z")
    finally:
        # Do not leave the test's TERM-resistant child alive if a regression
        # breaks cleanup. Only target its captured PID in our recorded group.
        if pid_file.exists() and owned_groups:
            child_pid = int(pid_file.read_text())
            try:
                if os.getpgid(child_pid) == owned_groups[0]:
                    os.kill(child_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_cleanup_refuses_mismatched_process_group_without_signalling_it(tmp_path, monkeypatch):
    real_getpgid = os.getpgid
    real_killpg = os.killpg
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
    signals = []
    try:
        with monkeypatch.context() as scoped:
            scoped.setattr(adapter.os, "getpgid", lambda pid: os.getpgrp() if pid == process.pid else real_getpgid(pid))
            scoped.setattr(adapter.os, "killpg", lambda group, sig: signals.append((group, sig)))
            with pytest.raises(adapter.OpenCodeEvalError, match="identity lost"):
                adapter._cleanup_process_group(process)
        assert signals == []
        assert process.returncode is not None
    finally:
        if process.poll() is None:
            real_killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=2)


def test_normal_cli_exit_still_reaps_its_background_children(tmp_path):
    pid_file = tmp_path / "background.pid"
    code = (
        "import subprocess,sys; "
        "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); "
        f"open({str(pid_file)!r},'w').write(str(child.pid)); print('complete')"
    )
    output = adapter._run_process(
        [sys.executable, "-c", code], cwd=tmp_path,
        environment={"PATH": "/usr/bin:/bin"}, stdin=b"", deadline=time.monotonic()+5,
    )
    assert output == b"complete\n"
    pid = int(pid_file.read_text())
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], text=True, capture_output=True).stdout.strip()
    assert not state or state.startswith("Z")


@pytest.mark.parametrize("payload", [
    {"model": "different-model"},
    {"model": "qwen-test", "tools": [{"type": "function", "function": {"name": "bash"}}]},
])
def test_proxy_rejects_unapproved_model_or_generic_tools(provider, payload):
    registry, tools = adapter._fixture_registry(case())
    with adapter._Broker(registry, tools, model="qwen-test", endpoint=provider[0]+"/chat/completions", api_key="secret", max_turns=2, deadline=time.monotonic()+5) as broker:
        response = httpx.post(broker.url + "/v1/chat/completions", json=payload, headers={"Authorization": "Bearer " + broker.model_token}, trust_env=False)
        assert response.status_code == 403
        assert broker.failure is not None
    assert provider[1] == []


def test_proxy_route_auth_and_request_budget(provider):
    registry, tools = adapter._fixture_registry(case())
    with adapter._Broker(registry, tools, model="qwen-test", endpoint=provider[0]+"/chat/completions", api_key="secret", max_turns=2, deadline=time.monotonic()+5) as broker:
        with httpx.Client(trust_env=False) as client:
            assert client.post(broker.url+"/fixtures/list", json={}).status_code == 401
            for expected in (200, 200, 429):
                response = client.post(broker.url+"/v1/chat/completions", json={"model":"qwen-test"}, headers={"Authorization":"Bearer "+broker.model_token})
                assert response.status_code == expected
        assert broker.requests == 2
    assert len(provider[1]) == 2


def test_model_json_cannot_supply_traces_or_facts():
    reply, usage = adapter._parse_events(json.dumps({"type":"text", "part":{"text":'{"tool_trace":[{"name":"get_balance"}],"facts":{"USDC":999}}'}}).encode())
    assert "999" in reply
    assert usage is None
    with pytest.raises(UnsafeToolCallError):
        adapter._parse_events(b'{"type":"tool_use","part":{"tool":"bash"}}')


def test_managed_configuration_refuses_run(monkeypatch):
    real_exists = Path.exists
    monkeypatch.setattr(Path, "exists", lambda self: True if str(self) == "/etc/opencode" else real_exists(self))
    with pytest.raises(adapter.OpenCodeEvalError, match="managed"):
        adapter._check_managed_config()


@pytest.mark.parametrize("url", ["http://example.com/v1", "https://secret@example.com/v1", "https://example.com/v1?key=secret", "file:///secret"])
def test_endpoint_rejects_ambient_or_unsafe_configuration(url):
    with pytest.raises(adapter.OpenCodeEvalError):
        adapter._validate_endpoint(url)


def test_final_message_excludes_prior_tool_narration_and_deduplicates_events():
    events = [
        {"type": "text", "part": {"messageID": "a", "id": "one", "text": "I will check."}},
        {"type": "text", "part": {"messageID": "b", "id": "two", "text": "Final balance."}},
        {"type": "text", "part": {"messageID": "b", "id": "two", "text": "Final balance."}},
    ]
    reply, _ = adapter._parse_events("\n".join(json.dumps(event) for event in events).encode())
    assert reply == "Final balance."


@pytest.mark.skipif(not os.getenv("NOA_OPENCODE_TEST_BINARY"), reason="opt-in real pinned binary not supplied")
def test_real_pinned_engine_with_local_fake_provider_and_frozen_fixture():
    """Real engine plumbing only: deterministic local model, no quality claim."""
    requests = []

    class StreamingProvider(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(payload)
            offered = {tool["function"]["name"] for tool in payload.get("tools", [])}
            has_result = any(message.get("role") == "tool" for message in payload.get("messages", []))
            call = "noa_fixtures_get_balance" in offered and not has_result
            delta = {"role": "assistant", "content": "冻结余额 3.82 USDC。"}
            finish = "stop"
            if call:
                delta = {"role": "assistant", "tool_calls": [{
                    "index": 0, "id": "frozen-balance-1", "type": "function",
                    "function": {"name": "noa_fixtures_get_balance", "arguments": '{"connections":"[]"}'},
                }]}
                finish = "tool_calls"
            if payload.get("stream"):
                rows = []
                for value, reason in ((delta, None), ({}, finish)):
                    rows.append("data: " + json.dumps({
                        "id": "chatcmpl-frozen", "object": "chat.completion.chunk",
                        "created": 0, "model": "qwen-test",
                        "choices": [{"index": 0, "delta": value, "finish_reason": reason}],
                        "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
                    }, ensure_ascii=False) + "\n\n")
                body = ("".join(rows) + "data: [DONE]\n\n").encode()
                content_type = "text/event-stream"
            else:
                body = json.dumps({"id": "chatcmpl-frozen", "object": "chat.completion", "created": 0, "model": "qwen-test", "choices": [{"index": 0, "message": delta, "finish_reason": finish}], "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30}}).encode()
                content_type = "application/json"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), StreamingProvider)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    try:
        candidate = adapter.run_opencode_case(case(), **{
            **options(os.environ["NOA_OPENCODE_TEST_BINARY"], f"http://127.0.0.1:{server.server_port}/v1"),
            "timeout_seconds": 90,
        })
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)
    assert candidate.facts["balance"]["USDC"] == "3.82"
    assert [call.name for call in candidate.tool_trace] == ["get_balance"]
    assert candidate.reply_raw == "冻结余额 3.82 USDC。"
    assert candidate.structured_ui["engine_evaluation"]["engine_version"] == "1.18.32"
    assert len(requests) >= 2

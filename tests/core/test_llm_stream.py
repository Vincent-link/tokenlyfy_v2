from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from hello_agents.core.exceptions import HelloAgentsException
from hello_agents.core.llm import HelloAgentsLLM


def _chunk(*, content=None, reasoning=None, tool_calls=None):
    delta = SimpleNamespace(
        content=content,
        reasoning_content=reasoning,
        tool_calls=tool_calls or [],
    )
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta)])


def _tool_delta(index, *, call_id=None, name=None, arguments=None):
    return SimpleNamespace(
        index=index,
        id=call_id,
        type="function" if call_id else None,
        function=SimpleNamespace(name=name, arguments=arguments),
    )


def _llm_with_stream(chunks):
    llm = object.__new__(HelloAgentsLLM)
    llm.model = "test-model"
    llm.temperature = 0.1
    llm.max_tokens = 100
    llm._client = MagicMock()
    llm._client.chat.completions.create.return_value = iter(chunks)
    return llm


def test_native_stream_forwards_content_deltas_immediately():
    llm = _llm_with_stream([
        _chunk(reasoning="private "),
        _chunk(content="第一段"),
        _chunk(content="第二段"),
    ])
    received = []
    message = llm.invoke_message_stream(
        [{"role": "user", "content": "hi"}],
        on_content=received.append,
    )

    assert received == ["第一段", "第二段"]
    assert message.content == "第一段第二段"
    assert message.reasoning_content == "private "
    request = llm._client.chat.completions.create.call_args.kwargs
    assert request["stream"] is True


def test_native_tool_stream_reassembles_incremental_tool_call():
    llm = _llm_with_stream([
        _chunk(tool_calls=[_tool_delta(0, call_id="call_1", name="get_", arguments='{\"')]),
        _chunk(tool_calls=[_tool_delta(0, name="balance", arguments='input\":')]),
        _chunk(tool_calls=[_tool_delta(0, arguments='\"solana\"}')]),
    ])
    message = llm.invoke_with_tools_stream(
        [{"role": "user", "content": "balance"}],
        tools=[{"type": "function", "function": {"name": "get_balance"}}],
    )

    assert len(message.tool_calls) == 1
    call = message.tool_calls[0]
    assert call.id == "call_1"
    assert call.function.name == "get_balance"
    assert call.function.arguments == '{"input":"solana"}'


def test_explicit_dashscope_base_url_wins_over_other_provider_keys(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key")
    monkeypatch.setenv("DASHSCOPE_API_KEY", "dashscope-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")

    llm = HelloAgentsLLM(model="qwen-plus")

    assert llm.provider == "qwen"
    assert llm.api_key == "dashscope-key"


@pytest.mark.parametrize(
    ("provider_message", "public_category"),
    [
        ("401 invalid API key at https://provider.invalid/?secret=abc", "authentication failed"),
        ("429 quota exceeded; token=abc", "quota or rate limit"),
        ("request timed out at private endpoint", "request timeout"),
        ("transport exploded: private-response-body", "provider unavailable"),
    ],
)
def test_invoke_message_sanitizes_provider_failures(
    caplog,
    provider_message,
    public_category,
):
    llm = _llm_with_stream([])
    llm._client.chat.completions.create.side_effect = RuntimeError(provider_message)

    with caplog.at_level("WARNING", logger="hello_agents.core.llm"):
        with pytest.raises(HelloAgentsException) as caught:
            llm.invoke_message([{"role": "user", "content": "hi"}])

    public_message = str(caught.value)
    log_messages = "\n".join(record.getMessage() for record in caplog.records)
    assert public_category in public_message
    assert provider_message not in public_message
    assert "private-response-body" not in log_messages
    assert "secret=abc" not in log_messages
    assert "token=abc" not in log_messages
    assert "exception_type=RuntimeError" in log_messages


def test_native_stream_sanitizes_provider_failure():
    llm = _llm_with_stream([])
    sentinel = "https://provider.invalid/private?key=never-log"
    llm._client.chat.completions.create.side_effect = RuntimeError(sentinel)

    with pytest.raises(HelloAgentsException) as caught:
        llm.invoke_message_stream([{"role": "user", "content": "hi"}])

    assert str(caught.value) == "LLM流式调用失败: provider unavailable"
    assert sentinel not in str(caught.value)


def test_async_native_stream_forwards_deltas_and_reassembles_tool_calls():
    import asyncio
    from unittest.mock import AsyncMock

    async def _chunks():
        yield _chunk(reasoning="think ")
        yield _chunk(content="你好")
        yield _chunk(content="世界")
        yield _chunk(tool_calls=[_tool_delta(0, call_id="call_a", name="get_", arguments='{"x":')])
        yield _chunk(tool_calls=[_tool_delta(0, name="price", arguments="1}")])

    llm = object.__new__(HelloAgentsLLM)
    llm.model = "test-model"
    llm.temperature = 0.1
    llm.max_tokens = 100
    llm._client = MagicMock()
    async_client = MagicMock()
    async_client.chat.completions.create = AsyncMock(return_value=_chunks())
    async_client.close = AsyncMock()
    llm._async_client = async_client

    received: list[str] = []

    async def _run():
        msg = await llm.ainvoke_with_tools_stream(
            [{"role": "user", "content": "hi"}],
            tools=[{"type": "function", "function": {"name": "get_price"}}],
            on_content=received.append,
        )
        await llm.aclose()
        return msg

    msg = asyncio.run(_run())
    assert received == ["你好", "世界"]
    assert msg.content == "你好世界"
    assert msg.reasoning_content == "think "
    assert len(msg.tool_calls) == 1
    assert msg.tool_calls[0].function.name == "get_price"
    assert msg.tool_calls[0].function.arguments == '{"x":1}'
    async_client.close.assert_awaited_once()


def test_native_stream_preserves_gemini_thought_signature_and_null_index_tool_calls():
    from types import SimpleNamespace
    from hello_agents.agents.tool_use_agent import _serialize_tool_call

    sig_a = {"google": {"thought_signature": "sig-alpha"}}
    sig_b = {"google": {"thought_signature": "sig-beta"}}
    delta_a = SimpleNamespace(
        index=None,
        id="call_a",
        type="function",
        function=SimpleNamespace(name="discover_solana_assets", arguments='{"category":"hot"}'),
        extra_content=sig_a,
    )
    delta_b = SimpleNamespace(
        index=None,
        id="call_b",
        type="function",
        function=SimpleNamespace(name="get_balance", arguments="{}"),
        model_extra={"extra_content": sig_b},
    )
    llm = _llm_with_stream([_chunk(tool_calls=[delta_a]), _chunk(tool_calls=[delta_b])])

    msg = llm.invoke_with_tools_stream(
        [{"role": "user", "content": "hi"}],
        tools=[{"type": "function", "function": {"name": "discover_solana_assets"}}],
    )

    assert len(msg.tool_calls) == 2
    assert _serialize_tool_call(msg.tool_calls[0])["extra_content"] == sig_a
    assert _serialize_tool_call(msg.tool_calls[1])["extra_content"] == sig_b


def test_gemini_provider_detection_keys_and_zhipu_preserved(monkeypatch):
    for key in (
        "OPENAI_API_KEY",
        "DEEPSEEK_API_KEY",
        "DASHSCOPE_API_KEY",
        "GOOGLE_API_KEY",
        "GEMINI_API_KEY",
        "MODELSCOPE_API_KEY",
        "KIMI_API_KEY",
        "MOONSHOT_API_KEY",
        "ZHIPU_API_KEY",
        "GLM_API_KEY",
        "LLM_API_KEY",
        "LLM_BASE_URL",
        "LLM_MODEL_ID",
    ):
        monkeypatch.delenv(key, raising=False)

    monkeypatch.setenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-only-key")
    monkeypatch.setenv("GOOGLE_API_KEY", "google-wins-key")
    llm = HelloAgentsLLM()
    try:
        assert llm.provider == "gemini"
        assert llm.api_key == "google-wins-key"
        assert llm.model == "gemini-4-hydrogen"
    finally:
        llm.close()

    monkeypatch.delenv("GOOGLE_API_KEY")
    llm_gemini_env = HelloAgentsLLM(provider="google")
    try:
        assert llm_gemini_env.provider == "gemini"
        assert llm_gemini_env.api_key == "gemini-only-key"
    finally:
        llm_gemini_env.close()

    monkeypatch.delenv("LLM_BASE_URL")
    monkeypatch.delenv("GEMINI_API_KEY")
    llm_prefix = HelloAgentsLLM(api_key="AQ.Ab8_synthetic_key_example")
    try:
        assert llm_prefix.provider == "gemini"
    finally:
        llm_prefix.close()

    llm_zhipu = HelloAgentsLLM(
        base_url="https://open.bigmodel.cn/api/paas/v4",
        api_key="zhipu-key.secret",
    )
    try:
        assert llm_zhipu.provider == "zhipu"
    finally:
        llm_zhipu.close()


def test_build_request_omits_gemini_temperature_null_max_tokens_and_empty_tools():
    gemini_llm = object.__new__(HelloAgentsLLM)
    gemini_llm.provider = "gemini"
    gemini_llm.base_url = "https://generativelanguage.googleapis.com/v1beta/openai/"
    gemini_llm.model = "gemini-3.8-flash"
    gemini_llm.temperature = 0.7
    gemini_llm.max_tokens = None
    gemini_llm.kwargs = {}

    req = gemini_llm._build_request([{"role": "user", "content": "hi"}], tools=[], tool_choice="none")
    assert "temperature" not in req
    assert "max_tokens" not in req
    assert "tools" not in req
    assert "tool_choice" not in req

    non_gemini_llm = object.__new__(HelloAgentsLLM)
    non_gemini_llm.provider = "deepseek"
    non_gemini_llm.base_url = "https://api.deepseek.com"
    non_gemini_llm.model = "deepseek-v4-flash"
    non_gemini_llm.temperature = None
    non_gemini_llm.max_tokens = None
    non_gemini_llm.kwargs = {}

    req2 = non_gemini_llm._build_request([{"role": "user", "content": "hi"}], temperature=0.4)
    assert req2["temperature"] == 0.4
    assert "max_tokens" not in req2


def test_stream_parallel_null_index_tool_calls_with_null_id_continuations():
    import asyncio
    from unittest.mock import AsyncMock

    def _chunks():
        return [
            _chunk(tool_calls=[_tool_delta(None, call_id="call_a", name="get_balance", arguments='{"in":')]),
            _chunk(tool_calls=[_tool_delta(None, call_id=None, arguments='"sol"}')]),
            _chunk(tool_calls=[_tool_delta(None, call_id="call_b", name="preview_tx", arguments='{"out":')]),
            _chunk(tool_calls=[_tool_delta(None, call_id=None, arguments='"usdc"}')]),
        ]

    llm = _llm_with_stream(_chunks())
    msg = llm.invoke_with_tools_stream(
        [{"role": "user", "content": "hi"}],
        tools=[{"type": "function", "function": {"name": "get_balance"}}],
    )
    assert len(msg.tool_calls) == 2
    assert msg.tool_calls[0].id == "call_a"
    assert msg.tool_calls[0].function.arguments == '{"in":"sol"}'
    assert msg.tool_calls[1].id == "call_b"
    assert msg.tool_calls[1].function.arguments == '{"out":"usdc"}'

    async def _achunks():
        for item in _chunks():
            yield item

    async_llm = object.__new__(HelloAgentsLLM)
    async_llm.model = "gemini-3.8-flash"
    async_llm.temperature = None
    async_llm.max_tokens = None
    async_llm._client = MagicMock()
    async_client = MagicMock()
    async_client.chat.completions.create = AsyncMock(return_value=_achunks())
    async_client.close = AsyncMock()
    async_llm._async_client = async_client

    amsg = asyncio.run(
        async_llm.ainvoke_with_tools_stream(
            [{"role": "user", "content": "hi"}],
            tools=[{"type": "function", "function": {"name": "get_balance"}}],
        )
    )
    assert len(amsg.tool_calls) == 2
    assert amsg.tool_calls[0].function.arguments == '{"in":"sol"}'
    assert amsg.tool_calls[1].function.arguments == '{"out":"usdc"}'


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (RuntimeError("403 PERMISSION_DENIED: reported as leaked"), "authentication failed"),
        (SimpleNamespace(status_code=403), "authentication failed"),
        (RuntimeError("402 PAYMENT_REQUIRED"), "quota or rate limit"),
        (RuntimeError("400 FAILED_PRECONDITION: billing not enabled"), "quota or rate limit"),
    ],
)
def test_safe_provider_failure_classifies_gemini_auth_and_billing(exc, expected):
    llm = _llm_with_stream([])
    if isinstance(exc, SimpleNamespace):
        class _StatusError(Exception):
            status_code = exc.status_code

        err = _StatusError("forbidden")
    else:
        err = exc
    llm._client.chat.completions.create.side_effect = err
    with pytest.raises(HelloAgentsException) as caught:
        llm.invoke_message([{"role": "user", "content": "hi"}])
    assert expected in str(caught.value)


def test_stream_invoke_forwards_reasoning_effort_and_extra_kwargs():
    llm = _llm_with_stream([_chunk(content="ok")])
    llm.provider = "gemini"
    llm.base_url = "https://generativelanguage.googleapis.com/v1beta/openai/"
    llm.model = "gemini-3.8-flash"
    llm.temperature = None
    llm.max_tokens = None
    llm.kwargs = {}

    out = "".join(
        llm.stream_invoke(
            [{"role": "user", "content": "hi"}],
            reasoning_effort="low",
            max_tokens=256,
        )
    )
    assert out == "ok"
    req = llm._client.chat.completions.create.call_args.kwargs
    assert req["reasoning_effort"] == "low"
    assert req["max_tokens"] == 256
    assert "temperature" not in req


def test_max_retries_clamped_and_404_400_logging_sanitized(monkeypatch, caplog):
    monkeypatch.setenv("LLM_MAX_RETRIES", "9")
    monkeypatch.setenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    llm = HelloAgentsLLM(model="gemini-3.8-flash")
    try:
        assert llm.max_retries == 3
        assert llm._client.max_retries == 3
        assert llm._get_async_client().max_retries == 3
    finally:
        llm.close()

    monkeypatch.setenv("LLM_MAX_RETRIES", "-2")
    llm0 = HelloAgentsLLM(model="gemini-3.8-flash")
    try:
        assert llm0.max_retries == 0
    finally:
        llm0.close()

    class _ProviderErr(Exception):
        def __init__(self, msg, status_code, code):
            super().__init__(msg)
            self.status_code = status_code
            self.code = code

    mock_llm = _llm_with_stream([])
    mock_llm.provider = "gemini"
    mock_llm._client.chat.completions.create.side_effect = _ProviderErr(
        "secret-body-https://bad.invalid/?key=xyz", 404, "model_not_found"
    )
    with caplog.at_level("WARNING", logger="hello_agents.core.llm"):
        with pytest.raises(HelloAgentsException) as caught404:
            mock_llm.invoke_message([{"role": "user", "content": "hi"}])
    assert "model or endpoint not found" in str(caught404.value)
    assert "status_code=404" in caplog.text
    assert "error_code=model_not_found" in caplog.text
    assert "secret-body" not in caplog.text

    caplog.clear()
    mock_llm._client.chat.completions.create.side_effect = _ProviderErr(
        "secret-body-parameter_unknown", 400, "invalid_request_error"
    )
    with caplog.at_level("WARNING", logger="hello_agents.core.llm"):
        with pytest.raises(HelloAgentsException) as caught400:
            mock_llm.invoke_message([{"role": "user", "content": "hi"}])
    assert "invalid request" in str(caught400.value)
    assert "status_code=400" in caplog.text
    assert "error_code=invalid_request_error" in caplog.text
    assert "secret-body" not in caplog.text


def test_stream_includes_usage_finish_reason_and_metrics():
    from hello_agents.observability.metrics import METRICS

    usage_obj = SimpleNamespace(
        prompt_tokens=11,
        completion_tokens=22,
        completion_tokens_details=SimpleNamespace(reasoning_tokens=7),
    )
    chunk1 = _chunk(content="hello")
    chunk2 = SimpleNamespace(
        choices=[SimpleNamespace(delta=SimpleNamespace(content=None, reasoning_content=None, tool_calls=[]), finish_reason="stop")],
        usage=usage_obj,
    )
    llm = _llm_with_stream([chunk1, chunk2])
    llm.provider = "gemini"
    llm.model = "gemini-3.8-flash-metrics-test"

    msg = llm.invoke_message_stream([{"role": "user", "content": "hi"}])
    req = llm._client.chat.completions.create.call_args.kwargs
    assert req["stream_options"] == {"include_usage": True}
    assert msg.finish_reason == "stop"
    assert llm.last_finish_reason == "stop"
    assert llm.last_usage == {
        "prompt_tokens": 11,
        "completion_tokens": 22,
        "reasoning_tokens": 7,
    }
    rendered = METRICS.render_prometheus()
    assert 'noa_llm_calls_total{provider="gemini",model="gemini-3.8-flash-metrics-test",status="ok",finish_reason="stop"}' in rendered
    assert 'noa_llm_tokens_total{provider="gemini",model="gemini-3.8-flash-metrics-test",kind="reasoning"}' in rendered


def test_sync_client_lazy_and_async_client_pooled():
    import asyncio
    from unittest.mock import patch

    from hello_agents.core.providers import aclose_provider_pools

    with patch("hello_agents.core.llm.OpenAI") as mock_sync_cls:
        llm1 = HelloAgentsLLM(
            model="deepseek-v4-flash",
            api_key="test-pool-key",
            base_url="https://api.deepseek.com",
            timeout=15,
            max_retries=1,
        )
        llm2 = HelloAgentsLLM(
            model="deepseek-v4-flash",
            api_key="test-pool-key",
            base_url="https://api.deepseek.com",
            timeout=15,
            max_retries=1,
        )
        assert llm1._sync_client is None
        assert llm2._sync_client is None
        mock_sync_cls.assert_not_called()

        sync_client = llm1._client
        assert sync_client is llm1._sync_client
        assert mock_sync_cls.call_count == 1

    async def exercise_pool() -> None:
        try:
            c1 = llm1._get_async_client()
            assert llm1._async_client_is_pooled is True
            c2 = llm2._get_async_client()
            assert c1 is c2

            await llm1.aclose()
            assert llm1._async_client is None
            httpx_inner = getattr(c1, "_client", None)
            assert not getattr(httpx_inner, "is_closed", False)

            c3 = llm1._get_async_client()
            assert c3 is c2
        finally:
            await aclose_provider_pools()

    asyncio.run(exercise_pool())

    async def verify_evicted_after_close() -> None:
        try:
            fresh = llm1._get_async_client()
            assert fresh is not None
        finally:
            await aclose_provider_pools()

    # Wait: capture c2 vs fresh in one loop before pool eviction too
    async def exercise_eviction() -> None:
        first = llm1._get_async_client()
        await aclose_provider_pools()
        llm1._async_client = None
        second = llm1._get_async_client()
        try:
            assert second is not first
        finally:
            await aclose_provider_pools()

    asyncio.run(verify_evicted_after_close())
    asyncio.run(exercise_eviction())

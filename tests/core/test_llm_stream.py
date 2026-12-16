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

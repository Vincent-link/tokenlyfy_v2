from types import SimpleNamespace
from unittest.mock import MagicMock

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

"""
单元测试：ToolUseAgent 循环与工具执行。
Mock LLM 返回 tool_calls，验证执行后再请求、最终返回无 tool_calls 的 content。
"""

import unittest
from unittest.mock import MagicMock

from hello_agents.agents.tool_use_agent import ToolUseAgent
from hello_agents.tools.registry import ToolRegistry


def _make_tool_call(id: str, name: str, arguments: str):
    f = MagicMock()
    f.name = name
    f.arguments = arguments
    tc = MagicMock()
    tc.id = id
    tc.type = "function"
    tc.function = f
    return tc


class TestToolUseAgent(unittest.TestCase):
    def test_run_without_tools_single_invoke(self):
        """无 tool_registry 时单次 invoke 返回 content"""
        llm = MagicMock()
        llm.invoke = MagicMock(return_value="Hello, no tools.")
        agent = ToolUseAgent(llm, tool_registry=None)
        out = agent.run([{"role": "user", "content": "Hi"}])
        self.assertEqual(out, "Hello, no tools.")
        llm.invoke.assert_called_once()
        llm.invoke_with_tools.assert_not_called()

    def test_run_with_mock_tool_calls_loop(self):
        """有 tool_registry 时：第一次返回 tool_calls，执行后第二次返回纯文本"""
        reg = ToolRegistry()
        reg.register_function("get_balance", "Get balance", lambda x: f"balance:{x}")
        schemas = reg.get_tool_schemas_openai()
        self.assertEqual(len(schemas), 1)
        self.assertEqual(schemas[0]["function"]["name"], "get_balance")

        llm = MagicMock()
        first_msg = MagicMock()
        first_msg.content = None
        first_msg.reasoning_content = "I should call get_balance."
        first_msg.tool_calls = [
            _make_tool_call("call_1", "get_balance", '{"input": "solana"}'),
        ]
        second_msg = MagicMock()
        second_msg.content = "Your balance is 10 SOL."
        second_msg.tool_calls = []
        second_msg.reasoning_content = "Checked tool result and summarized."
        llm.invoke_with_tools = MagicMock(side_effect=[first_msg, second_msg])

        agent = ToolUseAgent(llm, tool_registry=reg, max_turns=5)
        out = agent.run([{"role": "user", "content": "What is my balance?"}])
        self.assertEqual(out, "Your balance is 10 SOL.")
        self.assertEqual(llm.invoke_with_tools.call_count, 2)
        self.assertIn("Checked tool result", agent.last_thinking)
        # 第一次调用后应追加 assistant + tool 消息
        call_args = llm.invoke_with_tools.call_args_list[1][0][0]
        roles = [m["role"] for m in call_args]
        self.assertIn("assistant", roles)
        self.assertIn("tool", roles)
        # DeepSeek V4：assistant tool 轮次回传 reasoning_content
        assistant_msgs = [m for m in call_args if m.get("role") == "assistant" and m.get("tool_calls")]
        self.assertTrue(assistant_msgs)
        self.assertEqual(assistant_msgs[0].get("reasoning_content"), "I should call get_balance.")
        self.assertIn("I should call get_balance", agent.last_thinking)

    def test_captures_reasoning_without_tools(self):
        """无工具时从 invoke_message 提取 reasoning_content"""
        llm = MagicMock()
        msg = MagicMock()
        msg.content = "Final answer"
        msg.reasoning_content = "Step-by-step analysis here."
        llm.invoke_message = MagicMock(return_value=msg)
        agent = ToolUseAgent(llm, tool_registry=None)
        out = agent.run([{"role": "user", "content": "Analyze"}])
        self.assertEqual(out, "Final answer")
        self.assertEqual(agent.last_thinking, "Step-by-step analysis here.")
        llm.invoke_message.assert_called_once()

    def test_cancel_check_aborts_loop(self):
        """cancel_check 返回 True 时中止并返回已有 content"""
        reg = ToolRegistry()
        reg.register_function("ping", "Ping", lambda x: "pong")
        llm = MagicMock()
        msg_with_tools = MagicMock()
        msg_with_tools.content = "Thinking..."
        msg_with_tools.tool_calls = [_make_tool_call("id1", "ping", '{"input":""}')]
        llm.invoke_with_tools = MagicMock(return_value=msg_with_tools)

        agent = ToolUseAgent(llm, tool_registry=reg, max_turns=3)
        cancel_called = []

        def cancel():
            cancel_called.append(1)
            return len(cancel_called) >= 2  # 第二轮后取消

        out = agent.run(
            [{"role": "user", "content": "Go"}],
            cancel_check=cancel,
        )
        self.assertEqual(out, "Thinking...")
        self.assertEqual(len(cancel_called), 2)

    def test_run_stream_forwards_provider_tokens_after_tool_call(self):
        reg = ToolRegistry()
        reg.register_function("get_balance", "Get balance", lambda x: f"balance:{x}")
        llm = MagicMock()

        first = MagicMock()
        first.content = ""
        first.reasoning_content = "Need balance"
        first.tool_calls = [_make_tool_call("call_1", "get_balance", '{"input":"solana"}')]

        final = MagicMock()
        final.content = "余额是 10 SOL。"
        final.reasoning_content = ""
        final.tool_calls = []

        def stream_side_effect(_messages, **kwargs):
            if stream_side_effect.calls == 0:
                stream_side_effect.calls += 1
                return first
            for delta in ("余额", "是 ", "10 SOL。"):
                kwargs["on_content"](delta)
            return final

        stream_side_effect.calls = 0
        llm.invoke_with_tools_stream = MagicMock(side_effect=stream_side_effect)
        tokens = []
        tools = []
        agent = ToolUseAgent(llm, tool_registry=reg, max_turns=5)
        out = agent.run_stream(
            [{"role": "user", "content": "余额？"}],
            on_token=tokens.append,
            on_tool_call=tools.append,
        )

        self.assertEqual(tokens, ["余额", "是 ", "10 SOL。"])
        self.assertEqual(tools, ["get_balance"])
        self.assertEqual(out, "余额是 10 SOL。")
        self.assertEqual(llm.invoke_with_tools_stream.call_count, 2)


if __name__ == "__main__":
    unittest.main()

"""
单元测试：ToolUseAgent 循环与工具执行。
Mock LLM 返回 tool_calls，验证执行后再请求、最终返回无 tool_calls 的 content。
"""

import unittest
import time
import threading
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
        self.assertEqual(
            agent.last_tool_results,
            [{"name": "get_balance", "result": "balance:solana"}],
        )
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
        """模型返回后已取消：不分发工具，也不接受取消后的模型正文。"""
        reg = ToolRegistry()
        reg.register_function("ping", "Ping", lambda x: "pong")
        llm = MagicMock()
        msg_with_tools = MagicMock()
        msg_with_tools.content = "Thinking..."
        msg_with_tools.tool_calls = [_make_tool_call("id1", "ping", '{"input":""}')]
        cancelled = threading.Event()

        def respond(*_args, **_kwargs):
            cancelled.set()
            return msg_with_tools

        llm.invoke_with_tools = MagicMock(side_effect=respond)

        agent = ToolUseAgent(llm, tool_registry=reg, max_turns=3)
        out = agent.run(
            [{"role": "user", "content": "Go"}],
            cancel_check=cancelled.is_set,
        )
        self.assertEqual(out, "")
        self.assertEqual(agent.last_tool_results, [])
        llm.invoke_with_tools.assert_called_once()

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
        self.assertEqual(
            agent.last_tool_results,
            [{"name": "get_balance", "result": "balance:solana"}],
        )

    def test_run_stream_times_out_slow_tool_and_continues_to_final_answer(self):
        reg = ToolRegistry()

        def slow_tool(_input):
            time.sleep(0.25)
            return "late"

        reg.register_function("get_balance", "Get balance", slow_tool)
        llm = MagicMock()
        first = MagicMock()
        first.content = ""
        first.reasoning_content = ""
        first.tool_calls = [_make_tool_call("call_1", "get_balance", '{"input":"solana"}')]
        final = MagicMock()
        final.content = "实时余额查询超时，以下使用已同步快照说明。"
        final.reasoning_content = ""
        final.tool_calls = []
        llm.invoke_with_tools = MagicMock(side_effect=[first, final])
        tool_results = []

        started = time.monotonic()
        agent = ToolUseAgent(
            llm,
            tool_registry=reg,
            max_turns=3,
            tool_timeout_seconds=0.05,
        )
        out = agent.run_stream(
            [{"role": "user", "content": "余额？"}],
            on_tool_result=lambda name, result: tool_results.append((name, result)),
        )

        self.assertLess(time.monotonic() - started, 0.2)
        self.assertIn("已同步快照", out)
        self.assertEqual(tool_results[0][0], "get_balance")
        self.assertIn("响应超时", tool_results[0][1])
        second_call_messages = llm.invoke_with_tools.call_args_list[1][0][0]
        tool_message = next(row for row in second_call_messages if row.get("role") == "tool")
        self.assertIn("响应超时", tool_message["content"])

    def test_tool_call_budget_skips_extra_calls_but_completes_protocol(self):
        reg = ToolRegistry()
        executions = []
        reg.register_function(
            "lookup",
            "Lookup",
            lambda value: executions.append(value) or f"result:{value}",
        )
        llm = MagicMock()
        first = MagicMock()
        first.content = ""
        first.reasoning_content = ""
        first.tool_calls = [
            _make_tool_call("call_1", "lookup", '{"input":"first"}'),
            _make_tool_call("call_2", "lookup", '{"input":"second"}'),
        ]
        final = MagicMock()
        final.content = "只基于一次查询回答。"
        final.reasoning_content = ""
        final.tool_calls = []
        llm.invoke_with_tools = MagicMock(side_effect=[first, final])

        agent = ToolUseAgent(llm, tool_registry=reg, max_turns=3, max_tool_calls=1)
        output = agent.run([{"role": "user", "content": "查两次"}])

        self.assertEqual(output, "只基于一次查询回答。")
        self.assertEqual(executions, ["first"])
        self.assertEqual(len(agent.last_tool_results), 2)
        self.assertIn("预算已用完", agent.last_tool_results[1]["result"])
        next_messages = llm.invoke_with_tools.call_args_list[1][0][0]
        self.assertEqual(
            len([row for row in next_messages if row.get("role") == "tool"]),
            2,
        )

    def test_negative_tool_call_budget_is_rejected(self):
        with self.assertRaises(ValueError):
            ToolUseAgent(MagicMock(), max_tool_calls=-1)


if __name__ == "__main__":
    unittest.main()

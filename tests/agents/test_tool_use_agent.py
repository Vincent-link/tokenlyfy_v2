"""
单元测试：ToolUseAgent 循环与工具执行。
Mock LLM 返回 tool_calls，验证执行后再请求、最终返回无 tool_calls 的 content。
"""

import unittest
import time
import threading
from unittest.mock import MagicMock

from hello_agents.agents.tool_use_agent import (
    ToolResultClassifier,
    ToolUseAgent,
    _ToolResult,
)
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

    def test_gemini_does_not_echo_reasoning_content_and_registry_syncs_defaults(self):
        from hello_agents.tools.base import Tool, ToolParameter

        class _DemoTool(Tool):
            def __init__(self):
                super().__init__(name="demo_tool", description="demo")

            def run(self, parameters):
                return "ok"

            def get_parameters(self):
                return [
                    ToolParameter(
                        name="risk",
                        type="string",
                        description="risk level",
                        required=False,
                        default="balanced",
                        enum=["low", "balanced", "high"],
                    )
                ]

        reg = ToolRegistry()
        reg.register_tool(_DemoTool(), auto_expand=False)
        schema_prop = reg.get_tool_schemas_openai()[0]["function"]["parameters"]["properties"]["risk"]
        self.assertIn("(默认: balanced)", schema_prop["description"])
        self.assertEqual(schema_prop["enum"], ["low", "balanced", "high"])

        llm = MagicMock()
        llm.provider = "gemini"
        llm.model = "gemini-3.8-flash"
        llm.base_url = "https://generativelanguage.googleapis.com/v1beta/openai/"
        first_msg = MagicMock()
        first_msg.content = None
        first_msg.reasoning_content = "internal-thought"
        first_msg.tool_calls = [_make_tool_call("call_1", "demo_tool", '{"risk":"low"}')]
        second_msg = MagicMock()
        second_msg.content = "done"
        second_msg.reasoning_content = ""
        second_msg.tool_calls = []
        llm.invoke_with_tools = MagicMock(side_effect=[first_msg, second_msg])

        agent = ToolUseAgent(llm, tool_registry=reg, max_turns=3)
        self.assertEqual(agent.run([{"role": "user", "content": "hi"}]), "done")
        second_call_msgs = llm.invoke_with_tools.call_args_list[1][0][0]
        assistant_msgs = [m for m in second_call_msgs if m.get("role") == "assistant"]
        self.assertTrue(assistant_msgs)
        self.assertNotIn("reasoning_content", assistant_msgs[0])

    def test_arun_and_arun_stream_execute_async_and_cancel_cleanly(self):
        import asyncio
        from types import SimpleNamespace

        reg = ToolRegistry()
        reg.register_function("get_balance", "Get balance", lambda x: f"balance:{x}")

        class AsyncFakeLLM:
            provider = "gemini"
            model = "gemini-3.8-flash"
            base_url = "https://generativelanguage.googleapis.com/v1beta/openai/"

            def __init__(self):
                self.calls = []
                self.turn = 0

            async def ainvoke_with_tools(self, messages, **_kwargs):
                self.calls.append(messages)
                self.turn += 1
                if self.turn == 1:
                    return SimpleNamespace(
                        content=None,
                        reasoning_content="should-not-echo",
                        tool_calls=[_make_tool_call("c1", "get_balance", '{"input":"sol"}')],
                    )
                return SimpleNamespace(content="async-done", reasoning_content="", tool_calls=[])

            async def ainvoke_with_tools_stream(self, messages, *, on_content=None, **_kwargs):
                resp = await self.ainvoke_with_tools(messages)
                if resp.content and on_content:
                    await on_content(resp.content)
                return resp

        async def _exercise():
            llm1 = AsyncFakeLLM()
            agent1 = ToolUseAgent(llm1, tool_registry=reg, max_turns=3)
            out1 = await agent1.arun([{"role": "user", "content": "bal"}])
            self.assertEqual(out1, "async-done")
            self.assertNotIn("reasoning_content", llm1.calls[1][1])

            llm2 = AsyncFakeLLM()
            agent2 = ToolUseAgent(llm2, tool_registry=reg, max_turns=3)
            tokens = []
            out2 = await agent2.arun_stream(
                [{"role": "user", "content": "bal"}],
                on_token=tokens.append,
            )
            self.assertEqual(out2, "async-done")
            self.assertEqual(tokens, ["async-done"])

            # CancelledError propagates out cleanly.
            class SlowAsyncLLM(AsyncFakeLLM):
                async def ainvoke_with_tools(self, messages, **_kwargs):
                    await asyncio.sleep(5)
                    return SimpleNamespace(content="never", reasoning_content="", tool_calls=[])

            slow_agent = ToolUseAgent(SlowAsyncLLM(), tool_registry=reg, max_turns=2)
            task = asyncio.create_task(slow_agent.arun([{"role": "user", "content": "wait"}]))
            await asyncio.sleep(0.01)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        asyncio.run(_exercise())

    def test_tool_result_classifier_defaults_and_agent_override(self):
        classifier = ToolResultClassifier()
        self.assertEqual(classifier.classify(_ToolResult("x", "timeout"), "lookup"), "timeout")
        self.assertEqual(classifier.classify("错误：失败", "lookup"), "error")
        self.assertEqual(classifier.classify("error: bad input", "lookup"), "error")
        self.assertEqual(classifier.classify('{"ok": false}', "lookup"), "error")
        self.assertEqual(classifier.classify("无连接", "get_balance"), "error")
        self.assertEqual(classifier.classify("[sol]: 未获取到余额", "get_balance"), "error")
        self.assertEqual(classifier.classify("10 SOL", "get_balance"), "success")

        reg = ToolRegistry()
        reg.register_function("get_balance", "Get balance", lambda _x: "RETRY_LATER")

        llm = MagicMock()
        first = MagicMock()
        first.content = None
        first.reasoning_content = ""
        first.tool_calls = [_make_tool_call("c1", "get_balance", '{"input":"sol"}')]
        second = MagicMock()
        second.content = "Recovered"
        second.reasoning_content = ""
        second.tool_calls = []
        llm.invoke_with_tools = MagicMock(side_effect=[first, second])

        # Default classifier treats "RETRY_LATER" as success; custom rule treats it as error.
        default_agent = ToolUseAgent(llm, tool_registry=reg, required_tools={"get_balance"})
        self.assertEqual(default_agent.run([{"role": "user", "content": "bal"}]), "Recovered")

        llm.invoke_with_tools = MagicMock(side_effect=[first, second, second])
        strict_classifier = ToolResultClassifier(
            tool_rules={"get_balance": lambda out: "error" if "RETRY_LATER" in out else None}
        )
        strict_agent = ToolUseAgent(
            llm,
            tool_registry=reg,
            required_tools={"get_balance"},
            max_turns=2,
            result_classifier=strict_classifier,
        )
        out = strict_agent.run([{"role": "user", "content": "bal"}])
        self.assertEqual(strict_agent.last_protocol_error, "TOOL_EVIDENCE_UNAVAILABLE")
        self.assertNotEqual(out, "Recovered")

        # Empty tool_rules overrides get_balance special-casing cleanly
        no_rules = ToolResultClassifier(tool_rules={})
        self.assertEqual(no_rules.classify("无连接", "get_balance"), "success")


if __name__ == "__main__":
    unittest.main()

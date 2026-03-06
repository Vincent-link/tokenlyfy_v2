"""
加密投研助手 MVP - Gradio 产品演示

使用 Gradio Blocks + 自定义会话列表，演示完整 MVP 功能：
- 个性化分析助手（先结论再四部分）
- 行情/技术/资金面与情绪工具调用
- 记忆系统（session 匿名 ID 持久化）
- RAG 知识库 + Memory Recall + 用户画像
- 流式输出（报告阶段逐字输出）
- 左侧历史对话列表（Gradio 4.x 的 save_history 在 4.44 中未实现或不可见，故自定义实现）

运行：uv run python examples/web_demo/gradio_demo.py
依赖：uv sync 后需安装 evaluation 组，如 uv pip install -e ".[evaluation]"
"""

import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

from hello_agents.assistants import create_crypto_assistant  # noqa: E402

try:
    import gradio as gr
except ImportError:
    raise ImportError(
        "Gradio 未安装。请运行: uv pip install -e \".[evaluation]\" 或 pip install gradio"
    )

_agent = None
# 取消/追问：每个请求有自己的取消事件，用请求 ID（时间戳）作为键
_cancel_events = {}
_cancel_lock = threading.Lock()
# 是否在回复中展示 Agent 思考过程（Thought / Action / Observation）
SHOW_THINKING = True
EXAMPLES = ["分析 BTC 短线", "ETH 1h 技术面怎么看", "SUI 能抄底吗", "当前恐惧贪婪指数"]

# 历史对话持久化：与 memory_data 同目录，刷新/重启后恢复
_PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
_SESSIONS_FILE = _PROJECT_ROOT / "memory_data" / "gradio_chat_sessions.json"
_sessions_file_lock = threading.Lock()


def _load_sessions_from_file():
    """从磁盘读取会话列表。返回 (sessions, next_id, current_id)。"""
    with _sessions_file_lock:
        try:
            if not _SESSIONS_FILE.exists():
                return [], 0, None
            with open(_SESSIONS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            sessions = data.get("sessions", [])
            next_id = int(data.get("next_id", 0))
            current_id = data.get("current_id")
            if current_id is not None and not any(s.get("id") == current_id for s in sessions):
                current_id = None
            return sessions, next_id, current_id
        except Exception:
            return [], 0, None


def _save_sessions_to_file(sessions, next_id, current_id):
    """将会话列表写入磁盘。"""
    with _sessions_file_lock:
        try:
            _SESSIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
            with open(_SESSIONS_FILE, "w", encoding="utf-8") as f:
                json.dump(
                    {"sessions": sessions, "next_id": next_id, "current_id": current_id},
                    f,
                    ensure_ascii=False,
                    indent=2,
                )
        except Exception:
            pass


def _get_agent():
    """懒加载 Agent，避免启动时加载 heavy 依赖导致 500。页面加载后后台预加载。"""
    global _agent
    if _agent is None:
        _agent = create_crypto_assistant(
            persist_session=True,
            max_steps=5,
            use_rag=False,  # 关闭 RAG 可节省报告准备 ~50s，改用静态知识库
        )
    return _agent


def _make_title(msg: str, max_len: int = 20) -> str:
    return (msg[:max_len] + "…") if len(msg) > max_len else msg


def _format_steps_md(steps: list) -> str:
    """将步骤列表格式化为 Markdown，便于在聊天中展示。"""
    if not steps:
        return ""
    lines = []
    for i, s in enumerate(steps, 1):
        thought = (s.get("thought") or "").strip()
        action = (s.get("action") or "").strip()
        obs = (s.get("observation") or "").strip()
        lines.append(f"**步骤 {i}**")
        if thought:
            lines.append(f"- 🤔 思考：{thought}")
        if action:
            lines.append(f"- 🎬 行动：`{action}`")
        if obs:
            # 观察可能很长，截断展示
            obs_show = obs if len(obs) <= 500 else obs[:500] + "…"
            lines.append(f"- 👀 观察：{obs_show}")
        lines.append("")
    return "\n".join(lines)


def _run_agent_in_thread(message: str, result_container: list, cancel_event: threading.Event):
    """在后台线程中运行 Agent，结果写入 result_container。"""
    try:
        agent = _get_agent()
        steps = []

        def on_step(thought: str, action: str, observation: str):
            steps.append({"thought": thought, "action": action, "observation": observation})

        final = agent.run(
            message.strip(),
            step_callback=on_step if SHOW_THINKING else None,
            cancel_check=lambda: cancel_event.is_set(),
        )
        if SHOW_THINKING and steps:
            steps_md = _format_steps_md(steps)
            response = f"### 思考过程\n\n{steps_md}\n---\n\n### 回答\n\n{final}"
        else:
            response = final
        result_container.append(("ok", response))
    except Exception as e:
        result_container.append(("err", f"❌ 错误: {str(e)}"))


def submit_msg(message, history, sessions, next_id, current_id):
    """用户发送消息：Generator 先立即展示「思考中…」，后台跑完后更新为最终回复。
    trigger_mode='always_last' 确保 Gradio 自动取消之前的执行，每个请求有独立的取消事件和结果容器。"""
    if not message or not message.strip():
        return history, sessions, next_id, current_id, gr.Dropdown(choices=[])

    # 创建本次请求的取消事件和结果容器
    cancel_event = threading.Event()
    result_container = []
    request_id = time.time()  # 使用时间戳作为请求 ID
    
    # 保存到全局字典，供其他请求可能需要取消时使用
    with _cancel_lock:
        # 取消所有之前的请求（虽然 trigger_mode='always_last' 会取消 generator，但后台线程需要手动取消）
        for old_event in _cancel_events.values():
            old_event.set()
        _cancel_events.clear()
        _cancel_events[request_id] = cancel_event

    # 追加本条用户消息 + 占位「思考中…」
    new_history = list(history) + [
        {"role": "user", "content": message.strip()},
        {"role": "assistant", "content": "思考中…"},
    ]
    title = _make_title(message.strip())
    now = datetime.now().strftime("%H:%M")
    if current_id is not None:
        updated = []
        for s in sessions:
            if s["id"] == current_id:
                updated.append({"id": s["id"], "title": f"{title} ({now})", "history": new_history})
            else:
                updated.append(s)
        updated_sessions = updated
        sid = current_id
    else:
        sid = str(next_id)
        new_session = {"id": sid, "title": f"{title} ({now})", "history": new_history}
        updated_sessions = sessions + [new_session]
        next_id = next_id + 1
    choices = [(s["title"], s["id"]) for s in updated_sessions]
    dropdown = gr.Dropdown(choices=choices, value=sid)

    # 先立即返回「思考中…」，让 UI 马上更新
    yield (new_history, updated_sessions, next_id, sid, dropdown)

    # 后台跑 Agent
    t = threading.Thread(
        target=_run_agent_in_thread,
        args=(message.strip(), result_container, cancel_event),
        daemon=True
    )
    t.start()
    
    # 轮询等待结果，定期 yield 以保持连接
    while t.is_alive():
        time.sleep(0.4)
        yield (new_history, updated_sessions, next_id, sid, dropdown)

    # 清理本次请求的取消事件
    with _cancel_lock:
        _cancel_events.pop(request_id, None)

    # 用最终回复替换「思考中…」
    if result_container:
        status, response = result_container[0]
        final_history = new_history[:-1] + [{"role": "assistant", "content": response}]
        out_sessions = []
        for s in updated_sessions:
            if s["id"] == sid:
                out_sessions.append({**s, "history": final_history})
            else:
                out_sessions.append(s)
        _save_sessions_to_file(out_sessions, next_id, sid)
        yield (final_history, out_sessions, next_id, sid, gr.Dropdown(choices=[(x["title"], x["id"]) for x in out_sessions], value=sid))
    else:
        # 如果被取消（Gradio 的 trigger_mode），result_container 可能为空
        cancelled_history = new_history[:-1] + [{"role": "assistant", "content": "（已取消）"}]
        out_sessions = []
        for s in updated_sessions:
            if s["id"] == sid:
                out_sessions.append({**s, "history": cancelled_history})
            else:
                out_sessions.append(s)
        _save_sessions_to_file(out_sessions, next_id, sid)
        yield (cancelled_history, out_sessions, next_id, sid, gr.Dropdown(choices=[(x["title"], x["id"]) for x in out_sessions], value=sid))


def new_chat(history, sessions, next_id):
    """新建对话：若有内容则保存到列表，并清空当前区域。清空后 current_id=None。history 为 messages 格式。"""
    if history:
        # 取第一条用户消息作为标题（messages 格式下为 {"role":"user","content":"..."}）
        first_content = ""
        for m in history:
            if isinstance(m, dict) and m.get("role") == "user":
                first_content = m.get("content", "")
                break
            elif isinstance(m, (list, tuple)) and len(m) >= 1:
                first_content = m[0] if isinstance(m[0], str) else ""
                break
        title = _make_title(first_content)
        now = datetime.now().strftime("%H:%M")
        sid = str(next_id)
        new_session = {"id": sid, "title": f"{title} ({now})", "history": history}
        updated_sessions = sessions + [new_session]
        _save_sessions_to_file(updated_sessions, next_id + 1, None)
        choices = [(s["title"], s["id"]) for s in updated_sessions]
        return [], updated_sessions, next_id + 1, gr.Dropdown(choices=choices), None
    choices = [(s["title"], s["id"]) for s in sessions]
    return [], sessions, next_id, gr.Dropdown(choices=choices), None


def _history_to_messages(history):
    """将 history 统一转为 Gradio 6.x messages 格式 [{"role":..., "content":...}]。兼容旧版元组格式。"""
    if not history:
        return []
    out = []
    for m in history:
        if isinstance(m, dict) and "role" in m and "content" in m:
            out.append(m)
        elif isinstance(m, (list, tuple)) and len(m) >= 2:
            out.append({"role": "user", "content": m[0] if isinstance(m[0], str) else str(m[0])})
            out.append({"role": "assistant", "content": m[1] if isinstance(m[1], str) else str(m[1])})
    return out


def load_session(choice, sessions):
    """选择历史对话：加载对应 history 到聊天区域，并设为当前会话。返回 messages 格式。"""
    if not choice or not sessions:
        return [], None
    for s in sessions:
        if s["id"] == choice:
            return _history_to_messages(s["history"]), choice
    return [], None


def restore_sessions():
    """页面加载时从磁盘恢复会话列表与当前对话，用于刷新后保留历史。"""
    sessions, next_id, current_id = _load_sessions_from_file()
    if not sessions:
        return [], [], 0, None, gr.Dropdown(choices=[], value=None)
    choices = [(s["title"], s["id"]) for s in sessions]
    dropdown = gr.Dropdown(choices=choices, value=current_id)
    if current_id:
        for s in sessions:
            if s["id"] == current_id:
                messages = _history_to_messages(s["history"])
                return messages, sessions, next_id, current_id, dropdown
    return [], sessions, next_id, current_id, dropdown


def build_demo():
    with gr.Blocks(title="加密投研助手 MVP") as demo:
        gr.Markdown("## 加密投研助手 MVP")
        gr.Markdown("分析加密货币行情、技术面、资金面与情绪。支持 BTC、ETH、SOL、SUI 等。回答需 30 秒～2 分钟，请耐心等待。")

        sessions = gr.State([])
        next_id = gr.State(0)
        current_id = gr.State(None)

        with gr.Row():
            with gr.Column(scale=1):
                gr.Markdown("### 历史对话")
                new_btn = gr.Button("➕ 新建对话", variant="secondary")
                session_dropdown = gr.Dropdown(
                    choices=[],
                    label="",
                    value=None,
                    allow_custom_value=False,
                    interactive=True,
                )

            with gr.Column(scale=3):
                chatbot = gr.Chatbot(label="", height=500)
                msg = gr.Textbox(placeholder="输入您的问题…", label="", show_label=False, container=False)
                with gr.Row():
                    submit_btn = gr.Button("发送", variant="primary")

        gr.Examples(examples=EXAMPLES, inputs=msg, label="示例问题")

        # 发送消息（msg 不在 outputs 里，回答时用户仍可输入）
        # trigger_mode='always_last' 确保追问时立即取消上一轮并开始新一轮
        submit_btn.click(
            submit_msg,
            inputs=[msg, chatbot, sessions, next_id, current_id],
            outputs=[chatbot, sessions, next_id, current_id, session_dropdown],
            trigger_mode='always_last',
        )
        msg.submit(
            submit_msg,
            inputs=[msg, chatbot, sessions, next_id, current_id],
            outputs=[chatbot, sessions, next_id, current_id, session_dropdown],
            trigger_mode='always_last',
        )

        # 新建对话
        new_btn.click(
            new_chat,
            inputs=[chatbot, sessions, next_id],
            outputs=[chatbot, sessions, next_id, session_dropdown, current_id],
        )

        # 切换历史对话
        session_dropdown.change(
            load_session,
            inputs=[session_dropdown, sessions],
            outputs=[chatbot, current_id],
        )

        # 页面加载时从磁盘恢复历史对话，刷新后不丢失
        demo.load(
            restore_sessions,
            inputs=[],
            outputs=[chatbot, sessions, next_id, current_id, session_dropdown],
        )

    return demo


demo = build_demo()

if __name__ == "__main__":
    # default_concurrency_limit=2：用户追问时新消息能立即进入队列并触发取消上一轮（Gradio 6）
    demo.queue(default_concurrency_limit=2)
    threading.Thread(target=_get_agent, daemon=True).start()
    demo.launch(
        server_name="0.0.0.0",
        server_port=7861,
        share=False,
        theme=gr.themes.Soft(),
        css="""
        .session-list { max-height: 60vh; overflow-y: auto; }
        """,
    )

"""报告生成器 - 基于搜索观察生成加密分析报告

从 ReActAgent 中抽离的报告生成逻辑，支持：
- 技术分析方法论知识库（静态/RAG）
- 历史行情案例参考
- 前次预测回顾
- 可选：Memory Recall 注入用户上下文
"""

from typing import Optional, List, Any, Iterator
import os
import re
import time
import logging
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError

logger = logging.getLogger(__name__)


def _report_timeout_seconds() -> int:
    """报告生成 LLM 调用超时（秒），环境变量 CRYPTO_REPORT_TIMEOUT_SECONDS，默认 60。"""
    try:
        v = int(os.getenv("CRYPTO_REPORT_TIMEOUT_SECONDS", "60"))
        return max(10, min(120, v))
    except ValueError:
        return 60


def _observations_max_chars() -> int:
    """报告 prompt 中 observations 最大字符数，环境变量 CRYPTO_REPORT_OBSERVATIONS_MAX_CHARS，默认 6000。"""
    try:
        v = int(os.getenv("CRYPTO_REPORT_OBSERVATIONS_MAX_CHARS", "6000"))
        return max(2000, min(15000, v))
    except ValueError:
        return 6000


def _report_max_tokens() -> int:
    """报告生成 LLM max_tokens，环境变量 CRYPTO_REPORT_MAX_TOKENS；默认 2000，设为 0 则不传。"""
    try:
        v = int(os.getenv("CRYPTO_REPORT_MAX_TOKENS", "2000"))
        if v <= 0:
            return 0
        return max(500, min(4000, v))
    except ValueError:
        return 2000


def _truncate_observations(observations: str, max_chars: int) -> str:
    """按块截断 observations，优先保留核心数据块（crypto_analysis/技术/情绪/资金等），避免从块中间截断。"""
    if not observations or len(observations) <= max_chars:
        return observations
    # 按 "Action: " / "Observation: " 分块（保留完整行与多行内容）
    blocks = re.split(r"\n(?=Action: |Observation: )", observations)
    if not blocks:
        return observations[:max_chars] + "\n\n（以上为部分收集数据，过长部分已省略，请仅基于上述内容撰写报告。）"
    # 第一段可能是空或非 Action/Observation 前缀，保留
    intro = blocks[0].strip()
    rest = blocks[1:]
    if not rest:
        # 无 Action/Observation 块，按字符截断
        if len(intro) <= max_chars:
            return observations
        return intro[:max_chars] + "\n\n（以上为部分收集数据，过长部分已省略，请仅基于上述内容撰写报告。）"
    # 为每块打优先级：2=核心数据(价格/技术/情绪/资金)，1=其他 Observation，0=Action
    def priority(block: str) -> int:
        block_lower = block.lower()
        if block.strip().startswith("Action:"):
            return 0
        if block.strip().startswith("Observation:"):
            if any(k in block for k in ("价格", "RSI", "MACD", "恐惧", "资金费率", "布林", "crypto_analysis", "技术指标")):
                return 2
            return 1
        return 0

    ordered = [(priority(b), i, b) for i, b in enumerate(rest)]
    ordered.sort(key=lambda x: (-x[0], x[1]))
    out_parts = []
    total = len(intro)
    if intro:
        out_parts.append(intro)
    for _pri, _idx, blk in ordered:
        blk_strip = blk.strip()
        if not blk_strip:
            continue
        need = len(blk) + (1 if out_parts else 0)
        if total + need > max_chars:
            break
        if out_parts:
            out_parts.append("\n" + blk)
        else:
            out_parts.append(blk)
        total += need
    result = "".join(out_parts) if out_parts else intro
    if len(result) < len(observations):
        result += "\n\n（以上为部分收集数据，过长部分已省略，请仅基于上述内容撰写报告。）"
    return result


def _get_knowledge_dir() -> str:
    """获取 hello_agents/knowledge 目录路径"""
    return os.path.join(
        os.path.dirname(os.path.dirname(__file__)),
        "knowledge"
    )


def _load_static_file(filename: str, max_len: int = 2800) -> str:
    """静态加载文件内容，超长则截断"""
    path = os.path.join(_get_knowledge_dir(), filename)
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
        if len(content) > max_len:
            content = content[:max_len] + "\n... (更多内容已省略)"
        return content
    except FileNotFoundError:
        logger.debug(f"知识文件未找到: {path}")
        return ""


def _get_previous_prediction_from_history(history: List[Any], max_content_len: int = 600) -> str:
    """从对话历史中提取最近一次分析预测"""
    if not history:
        return ""
    markers = ("置信度", "偏向", "结论", "预测", "短线", "中线", "建议", "抄底", "减仓")
    for m in reversed(history):
        role = getattr(m, "role", None) or (m.get("role") if isinstance(m, dict) else None)
        content = getattr(m, "content", None) or (m.get("content", "") if isinstance(m, dict) else "")
        if role != "assistant" or not content:
            continue
        content = (content or "").strip()
        if any(kw in content for kw in markers):
            if len(content) > max_content_len:
                content = content[:max_content_len] + "…"
            return content
    return ""


class ReportGenerator:
    """加密分析报告生成器

    接收搜索阶段的 observations，结合知识库、历史案例、用户记忆生成完整报告。
    """

    # 通用分析原则（精简以减 token）
    ANALYSIS_RULES = """## 分析原则
1. **数据交叉验证**：结合 RSI、恐惧贪婪、布林带等指标综合判断，不单列数据。
2. **多空论据对比**：分别列出看多/看空论据，结论给出置信度（如「偏向震荡反弹，置信度 65%」）。
3. **引用具体数值**：必须写出指标数值（如 RSI=28.5），关键数据可标来源 [来源](url)。
4. **历史/前次**：若有历史案例或前次预测回顾，可简要引用并提醒用户对照验证。"""

    def __init__(
        self,
        llm: Any,
        *,
        use_rag: bool = False,
        rag_tool: Optional[Any] = None,
        memory_tool: Optional[Any] = None,
        user_id: Optional[str] = None,
        user_profile_store: Optional[Any] = None,
    ):
        """
        Args:
            llm: LLM 实例
            use_rag: 是否使用 RAG 检索知识（否则静态加载）
            rag_tool: RAG 工具实例（use_rag=True 时必需）
            memory_tool: 记忆工具，报告前可做 recall 注入
            user_id: 用户 ID，用于 memory recall 与用户画像
            user_profile_store: 用户画像存储，用于注入报告
        """
        self.llm = llm
        self.use_rag = use_rag
        self.rag_tool = rag_tool
        self.memory_tool = memory_tool
        self.user_id = user_id
        self.user_profile_store = user_profile_store

    def _load_knowledge(self, query: str) -> str:
        """加载技术分析方法论：RAG 检索或静态文件"""
        if self.use_rag and self.rag_tool:
            try:
                # 偏向技术分析内容的检索
                search_query = f"{query} 技术分析 RSI MACD 布林带 指标解读"
                result = self.rag_tool.run({
                    "action": "search",
                    "query": search_query,
                    "namespace": "crypto_knowledge",
                    "limit": 5,
                    "max_chars": 2800,
                })
                if result and not result.startswith("❌"):
                    return result
            except Exception as e:
                logger.warning(f"RAG 检索失败，回退静态加载: {e}")
        return _load_static_file("crypto_analysis.md", max_len=2800)

    def _load_history_cases(self, query: str) -> str:
        """加载历史行情案例：RAG 检索或静态文件"""
        if self.use_rag and self.rag_tool:
            try:
                # 偏向历史复盘案例的检索
                search_query = f"{query} 历史案例 复盘 恐惧贪婪 RSI 走势"
                result = self.rag_tool.run({
                    "action": "search",
                    "query": search_query,
                    "namespace": "crypto_knowledge",
                    "limit": 3,
                    "max_chars": 2200,
                })
                if result and not result.startswith("❌"):
                    return result
            except Exception as e:
                logger.warning(f"RAG 历史案例检索失败，回退静态加载: {e}")
        return _load_static_file("crypto_history_cases.md", max_len=2200)

    def _recall_memory(self, question: str, observations_summary: str) -> str:
        """从记忆中召回用户相关上下文"""
        if not self.memory_tool:
            return ""
        try:
            query = f"用户偏好 币种 风险偏好 历史分析 {question[:80]}"
            result = self.memory_tool.run({
                "action": "search",
                "query": query,
                "limit": 5,
            })
            if result and not result.startswith("❌") and len(result.strip()) > 20:
                return result.strip()
        except Exception as e:
            logger.debug(f"Memory recall 失败: {e}")
        return ""

    def _get_profile_section(self) -> str:
        """加载用户画像 section 字符串（供并行调用）。"""
        if not self.user_profile_store or not self.user_id:
            return ""
        try:
            profile = self.user_profile_store.get(self.user_id)
            if profile and getattr(profile, "to_summary", None):
                summary = profile.to_summary()
                if summary:
                    return f"""
## 用户画像（投研偏好）
{summary}
"""
        except Exception as e:
            logger.debug(f"加载用户画像失败: {e}")
        return ""

    def generate(
        self,
        question: str,
        observations: str,
        recent_dialogue: str,
        current_date: str,
        conversation_history: Optional[List[Any]] = None,
        is_fixed_template: bool = False,
        **kwargs
    ) -> str:
        """生成分析报告

        Args:
            question: 用户问题
            observations: 搜索阶段收集的数据（history_str）
            recent_dialogue: 最近对话摘要
            current_date: 当前日期时间
            conversation_history: 对话历史（用于前次预测回顾）
            is_fixed_template: 是否使用固定四部分报告结构
            **kwargs: 传给 LLM 的参数
        """
        t0 = time.time()
        _log = os.getenv("CRYPTO_ASSISTANT_LOG_TIMING", "").strip() == "1"
        query_for_rag = f"{question} {observations[:500]}" if observations else question

        # 前次预测回顾（轻量，主线程）
        prev_pred = _get_previous_prediction_from_history(conversation_history or [])
        prev_section = ""
        if prev_pred:
            prev_section = f"""
## 前次预测回顾
上次分析中我们的结论/建议摘要如下。可在报告中简要提及，并提醒用户对照近期走势自行验证，提升可信度。
---
{prev_pred}
---
"""

        # 并行加载：knowledge、history_cases、memory、profile
        with ThreadPoolExecutor(max_workers=4) as ex:
            f_k = ex.submit(self._load_knowledge, query_for_rag)
            f_h = ex.submit(self._load_history_cases, query_for_rag)
            f_m = ex.submit(self._recall_memory, question, observations[:500])
            f_p = ex.submit(self._get_profile_section)
            try:
                knowledge = f_k.result()
            except Exception as e:
                logger.debug(f"报告准备 knowledge 失败: {e}")
                knowledge = ""
            try:
                history_cases = f_h.result()
            except Exception as e:
                logger.debug(f"报告准备 history_cases 失败: {e}")
                history_cases = ""
            try:
                memory_context = f_m.result()
            except Exception as e:
                logger.debug(f"报告准备 memory recall 失败: {e}")
                memory_context = ""
            try:
                profile_section = f_p.result()
            except Exception as e:
                logger.debug(f"报告准备 profile 失败: {e}")
                profile_section = ""

        t1 = time.time()
        if _log:
            logger.info("[CRYPTO_TIMING] phase=report_prepare_ms=%d", int((t1 - t0) * 1000))

        knowledge_section = ""
        if knowledge:
            knowledge_section = f"""## 技术分析方法论参考（请依据此框架解读指标）
{knowledge}
"""

        history_section = ""
        if history_cases:
            history_section = f"""
## 历史类似案例参考（P2：上次类似情况怎么走的）
请根据当前数据（恐惧贪婪、RSI、资金费率等）挑选最相近的 1～2 个案例作参考，在报告中简要提及，增强结论的可比性。不要机械套用，仅作参考。
{history_cases}
"""

        memory_section = ""
        if memory_context:
            memory_section = f"""
## 用户上下文（来自记忆）
{memory_context}
"""

        # 对 observations 做按块长度限制后再放入 prompt
        observations_for_prompt = _truncate_observations(observations, _observations_max_chars())

        if is_fixed_template:
            report_prompt = f"""你是专业加密货币分析师。根据下方数据写一份完整分析报告。

{self.ANALYSIS_RULES}

## 报告结构
1. **结论**：1～2 句走势判断 + 置信度
2. **价格位置**：当前报价、多空；引用数据
3. **技术面**：RSI/MACD/布林带/EMA/支撑阻力具体数值与判断
4. **市场情绪与资金面**：恐惧贪婪指数、资金费率等
5. **多空博弈**：看多/看空论据与权重（表格）
6. **操作提示**：策略、关键价位、短线/中长线建议；结尾一句互动提问

## 最近对话
{recent_dialogue}

## 基本信息
- 当前日期：{current_date}
- 用户问题：{question}

{knowledge_section}
{history_section}
{prev_section}
{memory_section}
{profile_section}
## 收集到的数据
{observations_for_prompt}

请直接输出完整报告（只输出报告）："""
        else:
            report_prompt = f"""你是专业加密货币分析师。根据下方数据和用户问题写一份紧扣问题的分析回答。

{self.ANALYSIS_RULES}

## 回答方式
1. 结论或总述（1～2 句 + 置信度）
2. 2～4 个小标题，每点引用具体数值分析
3. 含多空论据对比；结尾一句互动提问

## 最近对话
{recent_dialogue}

## 基本信息
- 当前日期：{current_date}
- 用户问题：{question}

{knowledge_section}
{history_section}
{prev_section}
{memory_section}
{profile_section}
## 收集到的数据
{observations_for_prompt}

请直接输出完整回答（只输出回答）："""

        timeout_sec = _report_timeout_seconds()

        def _invoke_llm():
            inv_kwargs = dict(kwargs)
            mt = _report_max_tokens()
            if mt > 0:
                inv_kwargs["max_tokens"] = mt
            return self.llm.invoke([{"role": "user", "content": report_prompt}], **inv_kwargs)

        report = None
        t_llm_start = time.time()
        with ThreadPoolExecutor(max_workers=1) as ex:
            fut = ex.submit(_invoke_llm)
            try:
                report = fut.result(timeout=timeout_sec)
            except FuturesTimeoutError:
                logger.warning("报告生成超时（%s 秒）", timeout_sec)
        t_llm_end = time.time()

        report_duration_ms = int((time.time() - t0) * 1000)
        if _log:
            logger.info(
                "[CRYPTO_TIMING] phase=report_llm_invoke_ms=%d | phase=report_generate report_duration_ms=%d",
                int((t_llm_end - t_llm_start) * 1000),
                report_duration_ms,
            )
        if report is None:
            return "报告生成超时，请稍后重试。"
        return (report or "").strip() or "抱歉，报告生成失败，请重试。"

    def generate_stream(
        self,
        question: str,
        observations: str,
        recent_dialogue: str,
        current_date: str,
        conversation_history: Optional[List[Any]] = None,
        is_fixed_template: bool = False,
        **kwargs
    ) -> Iterator[str]:
        """流式生成报告，逐 token 产出（供 Gradio 等流式展示）"""
        _log = os.getenv("CRYPTO_ASSISTANT_LOG_TIMING", "").strip() == "1"
        t0 = time.time()
        query_for_rag = f"{question} {observations[:500]}" if observations else question

        prev_pred = _get_previous_prediction_from_history(conversation_history or [])
        prev_section = f"\n## 前次预测回顾\n---\n{prev_pred}\n---\n" if prev_pred else ""

        with ThreadPoolExecutor(max_workers=4) as ex:
            f_k = ex.submit(self._load_knowledge, query_for_rag)
            f_h = ex.submit(self._load_history_cases, query_for_rag)
            f_m = ex.submit(self._recall_memory, question, observations[:500])
            f_p = ex.submit(self._get_profile_section)
            try:
                knowledge = f_k.result()
            except Exception:
                knowledge = ""
            try:
                history_cases = f_h.result()
            except Exception:
                history_cases = ""
            try:
                mc = f_m.result()
            except Exception:
                mc = ""
            try:
                profile_section = f_p.result()
            except Exception:
                profile_section = ""

        knowledge_section = f"\n## 技术分析方法论参考（请依据此框架解读指标）\n{knowledge}\n" if knowledge else ""
        history_section = f"\n## 历史类似案例参考\n{history_cases}\n" if history_cases else ""
        memory_section = f"\n## 用户上下文（来自记忆）\n{mc}\n" if mc else ""

        observations_for_prompt = _truncate_observations(observations, _observations_max_chars())

        report_prompt = f"""你是一个专业的加密货币分析师。根据以下收集到的数据写出一份**紧扣问题**的分析回答。

{self.ANALYSIS_RULES}

## 回答方式：先结论再分点分析，含多空对比与操作建议。

## 最近对话
{recent_dialogue}

## 基本信息
- 当前日期：{current_date}
- 用户问题：{question}
{knowledge_section}{history_section}{prev_section}{memory_section}{profile_section}

## 收集到的数据
{observations_for_prompt}

请直接输出完整回答（只输出回答）："""
        if _log:
            logger.info("[CRYPTO_TIMING] phase=report_stream_prepare_ms=%d", int((time.time() - t0) * 1000))

        stream_kwargs = dict(kwargs)
        mt = _report_max_tokens()
        if mt > 0:
            stream_kwargs["max_tokens"] = mt

        stream = getattr(self.llm, "stream_invoke", None) or getattr(self.llm, "think", None)
        if not stream:
            full = self.llm.invoke([{"role": "user", "content": report_prompt}], **stream_kwargs)
            yield full or ""
            return
        t_llm_start = time.time()
        for chunk in stream([{"role": "user", "content": report_prompt}], **stream_kwargs):
            if chunk:
                yield chunk
        if _log:
            logger.info("[CRYPTO_TIMING] phase=report_stream_llm_ms=%d", int((time.time() - t_llm_start) * 1000))

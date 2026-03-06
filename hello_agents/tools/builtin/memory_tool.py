"""记忆工具

为HelloAgents框架提供记忆能力的工具实现。
可以作为工具添加到任何Agent中，让Agent具备记忆功能。
"""

import os
import re
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime

from ..base import Tool, ToolParameter, tool_action
from ...memory import MemoryManager, MemoryConfig

class MemoryTool(Tool):
    """记忆工具

    为Agent提供记忆功能：
    - 添加记忆
    - 检索相关记忆
    - 获取记忆摘要
    - 管理记忆生命周期
    """

    def __init__(
        self,
        user_id: str = "default_user",
        memory_config: MemoryConfig = None,
        memory_types: List[str] = None,
        expandable: bool = False,
        profile_store: Optional[Any] = None,
        llm: Optional[Any] = None,
    ):
        super().__init__(
            name="memory",
            description="记忆工具 - 可以存储和检索对话历史、知识和经验",
            expandable=expandable
        )

        self.user_id = user_id
        self.profile_store = profile_store  # 可选：存记忆时同步更新用户画像
        self.llm = llm  # 可选：情景记忆模型层回退（EPISODIC_USE_LLM_FALLBACK 时使用）

        # 初始化记忆管理器
        self.memory_config = memory_config or MemoryConfig()
        self.memory_types = memory_types or ["working", "episodic", "semantic"]

        self.memory_manager = MemoryManager(
            config=self.memory_config,
            user_id=user_id,
            enable_working="working" in self.memory_types,
            enable_episodic="episodic" in self.memory_types,
            enable_semantic="semantic" in self.memory_types,
            enable_perceptual="perceptual" in self.memory_types
        )

        # 会话状态
        self.current_session_id = None
        self.conversation_count = 0

    def _normalize_parameters(self, parameters: Dict[str, Any]) -> Dict[str, Any]:
        """将 ReAct/ToolRegistry 传入的 input 格式解析为完整参数字典。

        支持简写：memory[store=内容] / memory[recall=查询] / memory[action=summary]
        ToolRegistry 只传 {"input": input_text}，此处将 input 解析为 action/content/query 等。
        """
        if parameters.get("action") is not None:
            return parameters

        raw = parameters.get("input") or parameters.get("query") or ""
        if not raw or not isinstance(raw, str):
            return parameters

        raw = raw.strip()
        out: Dict[str, Any] = dict(parameters)

        # 先尝试 key=value 对（逗号分隔）
        if "=" in raw:
            # store=xxx 或 recall=xxx 或 action=summary
            if raw.startswith("store="):
                out["action"] = "add"
                out["content"] = raw[6:].strip()
                return out
            if raw.startswith("recall="):
                out["action"] = "search"
                out["query"] = raw[7:].strip()
                return out
            # action=summary 或 action=add,content=...
            for part in raw.split(","):
                part = part.strip()
                if "=" in part:
                    k, v = part.split("=", 1)
                    k, v = k.strip().lower(), v.strip()
                    if k == "action":
                        out["action"] = v.lower()
                    elif k == "store":
                        out["action"] = "add"
                        out["content"] = v
                    elif k == "recall":
                        out["action"] = "search"
                        out["query"] = v
                    elif k == "limit":
                        try:
                            out["limit"] = int(v)
                        except ValueError:
                            out["limit"] = 10
                    elif k in ("content", "query", "memory_type", "importance"):
                        out[k] = v
            if out.get("action"):
                return out

        # 无等号：纯关键词
        lower = raw.lower()
        if lower in ("summary", "摘要"):
            out["action"] = "summary"
        elif lower in ("stats", "统计"):
            out["action"] = "stats"
        elif raw:
            # 整段视为检索查询
            out["action"] = "search"
            out["query"] = raw
        return out

    def run(self, parameters: Dict[str, Any]) -> str:
        """执行工具（非展开模式）

        Args:
            parameters: 工具参数字典，须含 action 或由 input 解析得到（ReAct 简写：store= / recall= / action=summary）

        Returns:
            执行结果字符串
        """
        parameters = self._normalize_parameters(parameters)
        if not self.validate_parameters(parameters):
            return "❌ 参数验证失败：缺少必需的参数（可用 store=内容 / recall=查询 / action=summary）"

        action = parameters.get("action")

        # 根据action调用对应的方法，传入提取的参数
        if action == "add":
            return self._add_memory(
                content=parameters.get("content", ""),
                memory_type=parameters.get("memory_type", "working"),
                importance=parameters.get("importance", 0.5),
                file_path=parameters.get("file_path"),
                modality=parameters.get("modality")
            )
        elif action == "search":
            return self._search_memory(
                query=parameters.get("query"),
                limit=parameters.get("limit", 5),
                memory_type=parameters.get("memory_type"),
                min_importance=parameters.get("min_importance", 0.1)
            )
        elif action == "summary":
            return self._get_summary(limit=parameters.get("limit", 10))
        elif action == "stats":
            return self._get_stats()
        elif action == "update":
            return self._update_memory(
                memory_id=parameters.get("memory_id"),
                content=parameters.get("content"),
                importance=parameters.get("importance")
            )
        elif action == "remove":
            return self._remove_memory(memory_id=parameters.get("memory_id"))
        elif action == "forget":
            return self._forget(
                strategy=parameters.get("strategy", "importance_based"),
                threshold=parameters.get("threshold", 0.1),
                max_age_days=parameters.get("max_age_days", 30)
            )
        elif action == "consolidate":
            return self._consolidate(
                from_type=parameters.get("from_type", "working"),
                to_type=parameters.get("to_type", "episodic"),
                importance_threshold=parameters.get("importance_threshold", 0.7)
            )
        elif action == "clear_all":
            return self._clear_all()
        else:
            return f"❌ 不支持的操作: {action}"

    def get_parameters(self) -> List[ToolParameter]:
        """获取工具参数定义 - Tool基类要求的接口"""
        return [
            ToolParameter(
                name="action",
                type="string",
                description=(
                    "要执行的操作："
                    "add(添加记忆), search(搜索记忆), summary(获取摘要), stats(获取统计), "
                    "update(更新记忆), remove(删除记忆), forget(遗忘记忆), consolidate(整合记忆), clear_all(清空所有记忆)"
                ),
                required=True
            ),
            ToolParameter(name="content", type="string", description="记忆内容（add/update时可用；感知记忆可作描述）", required=False),
            ToolParameter(name="query", type="string", description="搜索查询（search时可用）", required=False),
            ToolParameter(name="memory_type", type="string", description="记忆类型：working, episodic, semantic, perceptual（默认：working）", required=False, default="working"),
            ToolParameter(name="importance", type="number", description="重要性分数，0.0-1.0（add/update时可用）", required=False),
            ToolParameter(name="limit", type="integer", description="搜索结果数量限制（默认：5）", required=False, default=5),
            ToolParameter(name="memory_id", type="string", description="目标记忆ID（update/remove时必需）", required=False),
            ToolParameter(name="file_path", type="string", description="感知记忆：本地文件路径（image/audio）", required=False),
            ToolParameter(name="modality", type="string", description="感知记忆模态：text/image/audio（不传则按扩展名推断）", required=False),
            ToolParameter(name="strategy", type="string", description="遗忘策略：importance_based/time_based/capacity_based（forget时可用）", required=False, default="importance_based"),
            ToolParameter(name="threshold", type="number", description="遗忘阈值（forget时可用，默认0.1）", required=False, default=0.1),
            ToolParameter(name="max_age_days", type="integer", description="最大保留天数（forget策略为time_based时可用）", required=False, default=30),
            ToolParameter(name="from_type", type="string", description="整合来源类型（consolidate时可用，默认working）", required=False, default="working"),
            ToolParameter(name="to_type", type="string", description="整合目标类型（consolidate时可用，默认episodic）", required=False, default="episodic"),
            ToolParameter(name="importance_threshold", type="number", description="整合重要性阈值（默认0.7）", required=False, default=0.7),
        ]

    @tool_action("memory_add", "添加新记忆到记忆系统中")
    def _add_memory(
        self,
        content: str = "",
        memory_type: str = "working",
        importance: float = 0.5,
        file_path: str = None,
        modality: str = None
    ) -> str:
        """添加记忆

        Args:
            content: 记忆内容
            memory_type: 记忆类型：working(工作记忆), episodic(情景记忆), semantic(语义记忆), perceptual(感知记忆)
            importance: 重要性分数，0.0-1.0
            file_path: 感知记忆：本地文件路径（image/audio）
            modality: 感知记忆模态：text/image/audio（不传则按扩展名推断）

        Returns:
            执行结果
        """
        metadata = {}
        try:
            # 确保会话ID存在
            if self.current_session_id is None:
                self.current_session_id = f"session_{datetime.now().strftime('%Y%m%d_%H%M%S')}"

            # 感知记忆文件支持：注入 raw_data 与模态
            if memory_type == "perceptual" and file_path:
                inferred = modality or self._infer_modality(file_path)
                metadata.setdefault("modality", inferred)
                metadata.setdefault("raw_data", file_path)

            # 添加会话信息到元数据
            metadata.update({
                "session_id": self.current_session_id,
                "timestamp": datetime.now().isoformat()
            })

            memory_id = self.memory_manager.add_memory(
                content=content,
                memory_type=memory_type,
                importance=importance,
                metadata=metadata,
                auto_classify=False  # 禁用自动分类，使用明确指定的类型
            )
            if self.profile_store and content and getattr(self.profile_store, "update_from_memory_content", None):
                try:
                    self.profile_store.update_from_memory_content(self.user_id, content)
                except Exception:
                    pass
            return f"✅ 记忆已添加 (ID: {memory_id[:8]}...)"

        except Exception as e:
            return f"❌ 添加记忆失败: {str(e)}"

    def _infer_modality(self, path: str) -> str:
        """根据扩展名推断模态（默认image/audio/text）"""
        try:
            ext = (path.rsplit('.', 1)[-1] or '').lower()
            if ext in {"png", "jpg", "jpeg", "bmp", "gif", "webp"}:
                return "image"
            if ext in {"mp3", "wav", "flac", "m4a", "ogg"}:
                return "audio"
            return "text"
        except Exception:
            return "text"

    @tool_action("memory_search", "搜索相关记忆")
    def _search_memory(
        self,
        query: str,
        limit: int = 5,
        memory_type: str = None,
        min_importance: float = 0.1
    ) -> str:
        """搜索记忆

        Args:
            query: 搜索查询内容
            limit: 搜索结果数量限制
            memory_type: 限定记忆类型：working/episodic/semantic/perceptual
            min_importance: 最低重要性阈值

        Returns:
            搜索结果
        """
        try:
            # 处理memory_type参数
            memory_types = [memory_type] if memory_type else None

            results = self.memory_manager.retrieve_memories(
                query=query,
                limit=limit,
                memory_types=memory_types,
                min_importance=min_importance
            )

            if not results:
                return f"🔍 未找到与 '{query}' 相关的记忆"

            # 格式化结果
            formatted_results = []
            formatted_results.append(f"🔍 找到 {len(results)} 条相关记忆:")

            for i, memory in enumerate(results, 1):
                memory_type_label = {
                    "working": "工作记忆",
                    "episodic": "情景记忆",
                    "semantic": "语义记忆",
                    "perceptual": "感知记忆"
                }.get(memory.memory_type, memory.memory_type)

                content_preview = memory.content[:80] + "..." if len(memory.content) > 80 else memory.content
                formatted_results.append(
                    f"{i}. [{memory_type_label}] {content_preview} (重要性: {memory.importance:.2f})"
                )

            return "\n".join(formatted_results)

        except Exception as e:
            return f"❌ 搜索记忆失败: {str(e)}"

    @tool_action("memory_summary", "获取记忆系统摘要（包含重要记忆和统计信息）")
    def _get_summary(self, limit: int = 10) -> str:
        """获取记忆摘要

        Args:
            limit: 显示的重要记忆数量

        Returns:
            记忆摘要
        """
        try:
            stats = self.memory_manager.get_memory_stats()

            summary_parts = [
                f"📊 记忆系统摘要",
                f"总记忆数: {stats['total_memories']}",
                f"当前会话: {self.current_session_id or '未开始'}",
                f"对话轮次: {self.conversation_count}"
            ]

            # 各类型记忆统计
            if stats['memories_by_type']:
                summary_parts.append("\n📋 记忆类型分布:")
                for memory_type, type_stats in stats['memories_by_type'].items():
                    count = type_stats.get('count', 0)
                    avg_importance = type_stats.get('avg_importance', 0)
                    type_label = {
                        "working": "工作记忆",
                        "episodic": "情景记忆",
                        "semantic": "语义记忆",
                        "perceptual": "感知记忆"
                    }.get(memory_type, memory_type)

                    summary_parts.append(f"  • {type_label}: {count} 条 (平均重要性: {avg_importance:.2f})")

            # 获取重要记忆 - 修复重复问题
            important_memories = self.memory_manager.retrieve_memories(
                query="",
                memory_types=None,  # 从所有类型中检索
                limit=limit * 3,  # 获取更多候选，然后去重
                min_importance=0.5  # 降低阈值以获取更多记忆
            )

            if important_memories:
                # 去重：使用记忆ID和内容双重去重
                seen_ids = set()
                seen_contents = set()
                unique_memories = []
                
                for memory in important_memories:
                    # 使用ID去重
                    if memory.id in seen_ids:
                        continue
                    
                    # 使用内容去重（防止相同内容的不同记忆）
                    content_key = memory.content.strip().lower()
                    if content_key in seen_contents:
                        continue
                    
                    seen_ids.add(memory.id)
                    seen_contents.add(content_key)
                    unique_memories.append(memory)
                
                # 按重要性排序
                unique_memories.sort(key=lambda x: x.importance, reverse=True)
                summary_parts.append(f"\n⭐ 重要记忆 (前{min(limit, len(unique_memories))}条):")

                for i, memory in enumerate(unique_memories[:limit], 1):
                    content_preview = memory.content[:60] + "..." if len(memory.content) > 60 else memory.content
                    summary_parts.append(f"  {i}. {content_preview} (重要性: {memory.importance:.2f})")

            return "\n".join(summary_parts)

        except Exception as e:
            return f"❌ 获取摘要失败: {str(e)}"

    @tool_action("memory_stats", "获取记忆系统的统计信息")
    def _get_stats(self) -> str:
        """获取统计信息

        Returns:
            统计信息
        """
        try:
            stats = self.memory_manager.get_memory_stats()

            stats_info = [
                f"📈 记忆系统统计",
                f"总记忆数: {stats['total_memories']}",
                f"启用的记忆类型: {', '.join(stats['enabled_types'])}",
                f"会话ID: {self.current_session_id or '未开始'}",
                f"对话轮次: {self.conversation_count}"
            ]

            return "\n".join(stats_info)

        except Exception as e:
            return f"❌ 获取统计信息失败: {str(e)}"

    def _should_write_episodic(self, user_input: str, agent_response: str) -> Tuple[bool, float]:
        """规则层：判断本轮对话是否应写入情景记忆（快速、零成本）。
        规则1：用户明确表达「要记住」或偏好 -> importance=0.85
        规则2：用户做出可引用决策（就按/仓位就/就选等）-> importance=0.75
        规则3：用户在问建议/仓位且助手给出明确结论 -> importance=0.7
        未命中且 EPISODIC_USE_LLM_FALLBACK=1 且已注入 llm 时调用 _should_write_episodic_llm。
        """
        u = (user_input or "").strip()
        r = (agent_response or "").strip()
        if not u:
            return (False, 0.0)
        preference_keywords = [
            "记住", "别忘了", "别忘", "我的偏好", "主要看", "风险偏好", "仓位偏好",
            "偏好是", "以后就", "以后都", "帮我记", "记得", "重要"
        ]
        if any(kw in u for kw in preference_keywords):
            return (True, 0.85)
        decision_patterns = [
            r"就按\s*", r"仓位就\s*", r"就选\s*", r"就用\s*", r"就这个", r"就这样",
            r"按这个来", r"按\s*%\s*来", r"先做\s*\w+", r"先看\s*\w+"
        ]
        for pat in decision_patterns:
            if re.search(pat, u):
                return (True, 0.75)
        if any(kw in u for kw in ["建议", "仓位", "怎么买", "买多少", "投多少", "要不要买", "能买吗"]) and r:
            if any(kw in r for kw in ["建议仓位", "止损", "止盈", "置信度", "目标价"]):
                return (True, 0.7)
            if re.search(r"建议\s*[%\d]", r) or re.search(r"仓位\s*[%\d]", r):
                return (True, 0.7)
        if os.getenv("EPISODIC_USE_LLM_FALLBACK", "").strip().lower() in ("1", "true", "yes") and self.llm:
            return self._should_write_episodic_llm(u, r)
        return (False, 0.0)

    def _should_write_episodic_llm(self, user_input: str, agent_response: str) -> Tuple[bool, float]:
        """可选模型层：LLM 判断是否为重要经历（更准、有成本）。需 EPISODIC_USE_LLM_FALLBACK 且注入 llm。"""
        if not self.llm or not user_input.strip():
            return (False, 0.0)
        try:
            prompt = "判断下面这轮对话是否值得作为重要经历写入长期情景记忆（用户明确偏好/决策或可引用选择）。仅回答 YES 或 NO。"
            text = f"用户: {user_input[:300]}\n助手: {(agent_response or '')[:300]}"
            messages = [{"role": "user", "content": f"{prompt}\n\n{text}"}]
            out = (self.llm.invoke(messages, temperature=0.0, max_tokens=10) or "").strip().upper()
            if "YES" in out or "是" in out:
                return (True, 0.7)
        except Exception:
            pass
        return (False, 0.0)

    def auto_record_conversation(self, user_input: str, agent_response: str) -> None:
        """自动记录对话到记忆（working + 规则/模型判定重要时 episodic），供报告生成时召回用户上下文。
        建议在每轮对话结束后由 Agent 调用；情景记忆仅在被 _should_write_episodic 判定为重要时写入。
        """
        if not user_input or not user_input.strip():
            return
        self.conversation_count += 1
        # 记录用户输入（working）
        self._add_memory(
            content=f"用户: {user_input.strip()}",
            memory_type="working",
            importance=0.6,
        )
        # 记录助手回复（working）
        self._add_memory(
            content=f"助手: {agent_response.strip()}" if agent_response else "助手: （无回复）",
            memory_type="working",
            importance=0.7,
        )
        # 仅当规则/模型层判定为重要经历时写入情景记忆
        should_episodic, importance = self._should_write_episodic(user_input.strip(), (agent_response or "").strip())
        if should_episodic and "episodic" in self.memory_types and (agent_response or "").strip():
            interaction_content = f"对话 - 用户: {user_input.strip()}\n助手: {agent_response.strip()}"
            self._add_memory(
                content=interaction_content,
                memory_type="episodic",
                importance=importance,
            )

    @tool_action("memory_update", "更新已存在的记忆")
    def _update_memory(self, memory_id: str, content: str = None, importance: float = None) -> str:
        """更新记忆

        Args:
            memory_id: 要更新的记忆ID
            content: 新的记忆内容
            importance: 新的重要性分数

        Returns:
            执行结果
        """
        try:
            metadata = {}
            success = self.memory_manager.update_memory(
                memory_id=memory_id,
                content=content,
                importance=importance,
                metadata=metadata or None
            )
            return "✅ 记忆已更新" if success else "⚠️ 未找到要更新的记忆"
        except Exception as e:
            return f"❌ 更新记忆失败: {str(e)}"

    @tool_action("memory_remove", "删除指定的记忆")
    def _remove_memory(self, memory_id: str) -> str:
        """删除记忆

        Args:
            memory_id: 要删除的记忆ID

        Returns:
            执行结果
        """
        try:
            success = self.memory_manager.remove_memory(memory_id)
            return "✅ 记忆已删除" if success else "⚠️ 未找到要删除的记忆"
        except Exception as e:
            return f"❌ 删除记忆失败: {str(e)}"

    @tool_action("memory_forget", "按照策略批量遗忘记忆")
    def _forget(self, strategy: str = "importance_based", threshold: float = 0.1, max_age_days: int = 30) -> str:
        """遗忘记忆（支持多种策略）

        Args:
            strategy: 遗忘策略：importance_based(基于重要性)/time_based(基于时间)/capacity_based(基于容量)
            threshold: 遗忘阈值（importance_based时使用）
            max_age_days: 最大保留天数（time_based时使用）

        Returns:
            执行结果
        """
        try:
            count = self.memory_manager.forget_memories(
                strategy=strategy,
                threshold=threshold,
                max_age_days=max_age_days
            )
            return f"🧹 已遗忘 {count} 条记忆（策略: {strategy}）"
        except Exception as e:
            return f"❌ 遗忘记忆失败: {str(e)}"

    @tool_action("memory_consolidate", "将重要的短期记忆整合为长期记忆")
    def _consolidate(self, from_type: str = "working", to_type: str = "episodic", importance_threshold: float = 0.7) -> str:
        """整合记忆（将重要的短期记忆提升为长期记忆）

        Args:
            from_type: 来源记忆类型
            to_type: 目标记忆类型
            importance_threshold: 整合的重要性阈值

        Returns:
            执行结果
        """
        try:
            count = self.memory_manager.consolidate_memories(
                from_type=from_type,
                to_type=to_type,
                importance_threshold=importance_threshold,
            )
            return f"🔄 已整合 {count} 条记忆为长期记忆（{from_type} → {to_type}，阈值={importance_threshold}）"
        except Exception as e:
            return f"❌ 整合记忆失败: {str(e)}"

    @tool_action("memory_clear", "清空所有记忆（危险操作，请谨慎使用）")
    def _clear_all(self) -> str:
        """清空所有记忆

        Returns:
            执行结果
        """
        try:
            self.memory_manager.clear_all_memories()
            return "🧽 已清空所有记忆"
        except Exception as e:
            return f"❌ 清空记忆失败: {str(e)}"

    def add_knowledge(self, content: str, importance: float = 0.9):
        """添加知识到语义记忆

        便捷方法，用于添加重要知识
        """
        return self._add_memory(
            content=content,
            memory_type="semantic",
            importance=importance,
            knowledge_type="factual",
            source="manual"
        )

    def get_context_for_query(self, query: str, limit: int = 3) -> str:
        """为查询获取相关上下文

        这个方法可以被Agent调用来获取相关的记忆上下文
        """
        results = self.memory_manager.retrieve_memories(
            query=query,
            limit=limit,
            min_importance=0.3
        )

        if not results:
            return ""

        context_parts = ["相关记忆:"]
        for memory in results:
            context_parts.append(f"- {memory.content}")

        return "\n".join(context_parts)

    def clear_session(self):
        """清除当前会话"""
        self.current_session_id = None
        self.conversation_count = 0

        # 清理工作记忆
        wm = self.memory_manager.memory_types.get('working') if hasattr(self.memory_manager, 'memory_types') else None
        if wm:
            wm.clear()

    def consolidate_memories(self):
        """整合记忆"""
        return self.memory_manager.consolidate_memories()

    def forget_old_memories(self, max_age_days: int = 30):
        """遗忘旧记忆"""
        return self.memory_manager.forget_memories(
            strategy="time_based",
            max_age_days=max_age_days
        )


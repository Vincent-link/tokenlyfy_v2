"""工具注册表 - HelloAgents原生工具系统"""

import logging
import os
from typing import Optional, Any, Callable, Dict, List

from .base import Tool

_logger = logging.getLogger(__name__)


def _audit_log_enabled() -> bool:
    """Return whether privacy-preserving tool audit events are enabled."""

    return os.getenv("TRADING_AUDIT_LOG", "0").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _audit_value_type(value: Any) -> str:
    """Describe only a value's JSON-like type, never its content."""

    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, (list, tuple, set)):
        return "array"
    return "unknown"


def _map_parameter_type(param_type: str) -> str:
    """将工具参数类型映射为 JSON Schema 类型"""
    n = (param_type or "").lower()
    if n in ("string", "number", "integer", "boolean", "array", "object"):
        return n
    return "string"


class ToolRegistry:
    """
    HelloAgents工具注册表

    提供工具的注册、管理和执行功能。
    支持两种工具注册方式：
    1. Tool对象注册（推荐）
    2. 函数直接注册（简便）
    """

    def __init__(self):
        self._tools: dict[str, Tool] = {}
        self._functions: dict[str, dict[str, Any]] = {}

    def register_tool(self, tool: Tool, auto_expand: bool = True):
        """
        注册Tool对象

        Args:
            tool: Tool实例
            auto_expand: 是否自动展开可展开的工具（默认True）
        """
        # 检查工具是否可展开
        if auto_expand and hasattr(tool, 'expandable') and tool.expandable:
            expanded_tools = tool.get_expanded_tools()
            if expanded_tools:
                # 注册所有展开的子工具
                for sub_tool in expanded_tools:
                    if sub_tool.name in self._tools:
                        print(f"⚠️ 警告：工具 '{sub_tool.name}' 已存在，将被覆盖。")
                    self._tools[sub_tool.name] = sub_tool
                print(f"✅ 工具 '{tool.name}' 已展开为 {len(expanded_tools)} 个独立工具")
                return

        # 普通工具或不展开的工具
        if tool.name in self._tools:
            print(f"⚠️ 警告：工具 '{tool.name}' 已存在，将被覆盖。")

        self._tools[tool.name] = tool
        print(f"✅ 工具 '{tool.name}' 已注册。")

    def register_function(self, name: str, description: str, func: Callable[[str], str]):
        """
        直接注册函数作为工具（简便方式）

        Args:
            name: 工具名称
            description: 工具描述
            func: 工具函数，接受字符串参数，返回字符串结果
        """
        if name in self._functions:
            print(f"⚠️ 警告：工具 '{name}' 已存在，将被覆盖。")

        self._functions[name] = {
            "description": description,
            "func": func
        }
        print(f"✅ 工具 '{name}' 已注册。")

    def unregister(self, name: str):
        """注销工具"""
        if name in self._tools:
            del self._tools[name]
            print(f"🗑️ 工具 '{name}' 已注销。")
        elif name in self._functions:
            del self._functions[name]
            print(f"🗑️ 工具 '{name}' 已注销。")
        else:
            print(f"⚠️ 工具 '{name}' 不存在。")

    def get_tool(self, name: str) -> Optional[Tool]:
        """获取Tool对象"""
        return self._tools.get(name)

    def get_function(self, name: str) -> Optional[Callable]:
        """获取工具函数"""
        func_info = self._functions.get(name)
        return func_info["func"] if func_info else None

    def execute_tool(self, name: str, input_text: str) -> str:
        """
        执行工具

        Args:
            name: 工具名称
            input_text: 输入参数

        Returns:
            工具执行结果
        """
        return self.execute_tool_call(name, {"input": input_text})

    def execute_tool_call(self, name: str, arguments: Dict[str, Any]) -> str:
        """
        按结构化参数执行工具（供 Tool Use / 函数调用范式使用）。

        Args:
            name: 工具名称
            arguments: 参数字典，与 LLM 返回的 function.arguments 解析后一致

        Returns:
            工具执行结果字符串
        """
        name = name.strip().strip("`")
        if _audit_log_enabled():
            audit_name = name if name in self._tools or name in self._functions else "<unknown>"
            _logger.info(
                "tool_execute name=%s argument_shape=%s",
                audit_name,
                self._audit_argument_shape(name, arguments),
            )
        if name in self._tools:
            tool = self._tools[name]
            try:
                typed = self._convert_parameter_types(name, arguments)
                result = tool.run(typed)
                if isinstance(result, str) and result.lstrip().startswith("错误"):
                    _logger.warning("tool_execute_failed name=%s result_type=declared_error", name)
                return result
            except Exception as exc:
                _logger.warning(
                    "tool_execute_failed name=%s exception_type=%s",
                    name,
                    type(exc).__name__,
                )
                return f"错误：执行工具 '{name}' 时发生内部异常，请稍后重试"
        if name in self._functions:
            func = self._functions[name]["func"]
            try:
                inp = arguments.get("input", str(arguments))
                result = func(inp)
                if isinstance(result, str) and result.lstrip().startswith("错误"):
                    _logger.warning("tool_execute_failed name=%s result_type=declared_error", name)
                return result
            except Exception as exc:
                _logger.warning(
                    "tool_execute_failed name=%s exception_type=%s",
                    name,
                    type(exc).__name__,
                )
                return f"错误：执行工具 '{name}' 时发生内部异常，请稍后重试"
        return f"错误：未找到名为 '{name}' 的工具。"

    def _audit_argument_shape(self, tool_name: str, arguments: Dict[str, Any]) -> str:
        """Return declared argument names and types without logging any values.

        Parameter names come from developer-controlled tool schemas. Undeclared
        keys are deliberately collapsed so a model or caller cannot smuggle a
        query, wallet address, or other user data into log output as a key.
        """

        declared: set[str] = set()
        tool = self._tools.get(tool_name)
        if tool is not None:
            try:
                declared = {str(parameter.name) for parameter in tool.get_parameters()}
            except Exception:
                declared = set()
        elif tool_name in self._functions:
            declared = {"input"}

        parts = [
            f"{key}:{_audit_value_type(arguments[key])}"
            for key in sorted(declared.intersection(arguments))
        ]
        undeclared_types: Dict[str, int] = {}
        for key, value in arguments.items():
            if key in declared:
                continue
            value_type = _audit_value_type(value)
            undeclared_types[value_type] = undeclared_types.get(value_type, 0) + 1
        parts.extend(
            f"<undeclared_{value_type}>:{count}"
            for value_type, count in sorted(undeclared_types.items())
        )
        return ",".join(parts) if parts else "<none>"

    def _convert_parameter_types(self, tool_name: str, param_dict: Dict[str, Any]) -> Dict[str, Any]:
        """根据工具参数定义转换类型"""
        tool = self._tools.get(tool_name)
        if not tool:
            return param_dict
        try:
            tool_params = tool.get_parameters()
        except Exception:
            return param_dict
        type_map = {p.name: (p.type or "string").lower() for p in tool_params}
        out: Dict[str, Any] = {}
        for k, v in param_dict.items():
            t = type_map.get(k)
            if not t:
                out[k] = v
                continue
            try:
                if t in ("number", "float"):
                    out[k] = float(v)
                elif t in ("integer", "int"):
                    out[k] = int(v)
                elif t in ("boolean", "bool"):
                    out[k] = v if isinstance(v, bool) else str(v).lower() in ("true", "1", "yes")
                else:
                    out[k] = v
            except (TypeError, ValueError):
                out[k] = v
        return out

    def get_tool_schemas_openai(self) -> List[Dict[str, Any]]:
        """
        生成 OpenAI/Anthropic 兼容的 tools 列表（type=function）。
        供 invoke_with_tools / ToolUseAgent 使用。
        """
        schemas: List[Dict[str, Any]] = []
        for tool in self._tools.values():
            properties: Dict[str, Any] = {}
            required: List[str] = []
            try:
                params = tool.get_parameters()
            except Exception:
                params = []
            for p in params:
                param_type = _map_parameter_type(p.type)
                prop: Dict[str, Any] = {"type": param_type, "description": p.description or ""}
                if param_type == "array":
                    prop["items"] = {"type": "string"}
                if getattr(p, "default", None) is not None:
                    prop["default"] = p.default
                properties[p.name] = prop
                if getattr(p, "required", True):
                    required.append(p.name)
            schema: Dict[str, Any] = {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description or "",
                    "parameters": {"type": "object", "properties": properties},
                },
            }
            if required:
                schema["function"]["parameters"]["required"] = required
            schemas.append(schema)
        for name, info in self._functions.items():
            schemas.append({
                "type": "function",
                "function": {
                    "name": name,
                    "description": info.get("description", ""),
                    "parameters": {
                        "type": "object",
                        "properties": {"input": {"type": "string", "description": "输入文本"}},
                        "required": ["input"],
                    },
                },
            })
        return schemas

    def get_tools_description(self) -> str:
        """
        获取所有可用工具的格式化描述字符串

        Returns:
            工具描述字符串，用于构建提示词
        """
        descriptions = []

        # Tool对象描述
        for tool in self._tools.values():
            descriptions.append(f"- {tool.name}: {tool.description}")

        # 函数工具描述
        for name, info in self._functions.items():
            descriptions.append(f"- {name}: {info['description']}")

        return "\n".join(descriptions) if descriptions else "暂无可用工具"

    def list_tools(self) -> list[str]:
        """列出所有工具名称"""
        return list(self._tools.keys()) + list(self._functions.keys())

    def get_all_tools(self) -> list[Tool]:
        """获取所有Tool对象"""
        return list(self._tools.values())

    def clear(self):
        """清空所有工具"""
        self._tools.clear()
        self._functions.clear()
        print("🧹 所有工具已清空。")

# 全局工具注册表
global_registry = ToolRegistry()

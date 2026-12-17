"""Clean-room tool registry with privacy-preserving audit metadata for Noa."""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Callable, Dict, List, Optional

from .base import Tool

_logger = logging.getLogger(__name__)

_JSON_TYPE_ALIASES: Dict[str, str] = {
    "str": "string",
    "string": "string",
    "int": "integer",
    "integer": "integer",
    "float": "number",
    "number": "number",
    "bool": "boolean",
    "boolean": "boolean",
    "list": "array",
    "array": "array",
    "dict": "object",
    "object": "object",
}


def _audit_log_enabled() -> bool:
    return os.getenv("TRADING_AUDIT_LOG", "0").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _audit_value_type(value: Any) -> str:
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
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "other"


def _map_parameter_type(raw_type: str) -> str:
    return _JSON_TYPE_ALIASES.get((raw_type or "string").strip().lower(), "string")


class ToolRegistry:
    """Explicit registry of structured tools and lightweight callables."""

    def __init__(self) -> None:
        self._tools: Dict[str, Tool] = {}
        self._functions: Dict[str, Dict[str, Any]] = {}

    def register_tool(self, tool: Tool, auto_expand: bool = True) -> None:
        if auto_expand and getattr(tool, "expandable", False):
            expanded = tool.get_expanded_tools()
            if expanded:
                for child in expanded:
                    if child.name in self._tools:
                        _logger.warning("tool_override name=%s", child.name)
                    self._tools[child.name] = child
                _logger.debug("tool_expanded name=%s count=%d", tool.name, len(expanded))
                return
        if tool.name in self._tools:
            _logger.warning("tool_override name=%s", tool.name)
        self._tools[tool.name] = tool
        _logger.debug("tool_registered name=%s", tool.name)

    def register_function(
        self,
        name: str,
        description: str,
        func: Callable[[str], str],
    ) -> None:
        if name in self._functions:
            _logger.warning("tool_override name=%s", name)
        self._functions[name] = {"description": description, "func": func}
        _logger.debug("tool_registered name=%s", name)

    def unregister(self, name: str) -> None:
        if name in self._tools:
            del self._tools[name]
            _logger.debug("tool_unregistered name=%s", name)
        elif name in self._functions:
            del self._functions[name]
            _logger.debug("tool_unregistered name=%s", name)
        else:
            _logger.debug("tool_unregister_missing name=%s", name)

    def get_tool(self, name: str) -> Optional[Tool]:
        return self._tools.get(name)

    def get_function(self, name: str) -> Optional[Callable[[str], str]]:
        entry = self._functions.get(name)
        return entry["func"] if entry else None

    def execute_tool(self, name: str, input_text: str) -> str:
        return self.execute_tool_call(name, {"input": input_text})

    def execute_tool_call(self, name: str, arguments: Dict[str, Any]) -> str:
        cleaned_name = name.strip().strip("`")
        if _audit_log_enabled():
            audit_name = (
                cleaned_name
                if cleaned_name in self._tools or cleaned_name in self._functions
                else "<unknown>"
            )
            _logger.info(
                "tool_execute name=%s argument_shape=%s",
                audit_name,
                self._audit_argument_shape(cleaned_name, arguments),
            )

        if cleaned_name in self._tools:
            tool = self._tools[cleaned_name]
            try:
                coerced = self._coerce_arguments(cleaned_name, arguments)
                result = tool.run(coerced)
                if isinstance(result, str) and result.lstrip().startswith("错误"):
                    _logger.warning(
                        "tool_execute_failed name=%s result_type=declared_error",
                        cleaned_name,
                    )
                return result
            except Exception as exc:
                _logger.warning(
                    "tool_execute_failed name=%s exception_type=%s",
                    cleaned_name,
                    type(exc).__name__,
                )
                return f"错误：执行工具 '{cleaned_name}' 时发生内部异常，请稍后重试"

        if cleaned_name in self._functions:
            func = self._functions[cleaned_name]["func"]
            try:
                inp = arguments.get("input", str(arguments))
                result = func(inp)
                if isinstance(result, str) and result.lstrip().startswith("错误"):
                    _logger.warning(
                        "tool_execute_failed name=%s result_type=declared_error",
                        cleaned_name,
                    )
                return result
            except Exception as exc:
                _logger.warning(
                    "tool_execute_failed name=%s exception_type=%s",
                    cleaned_name,
                    type(exc).__name__,
                )
                return f"错误：执行工具 '{cleaned_name}' 时发生内部异常，请稍后重试"

        return f"错误：未找到名为 '{cleaned_name}' 的工具。"

    async def aexecute_tool_call(self, name: str, arguments: Dict[str, Any]) -> str:
        return await asyncio.to_thread(self.execute_tool_call, name, arguments)

    def _audit_argument_shape(self, tool_name: str, arguments: Dict[str, Any]) -> str:
        declared: set[str] = set()
        tool = self._tools.get(tool_name)
        if tool is not None:
            try:
                declared = {str(param.name) for param in tool.get_parameters()}
            except Exception:
                declared = set()
        elif tool_name in self._functions:
            declared = {"input"}

        parts = [
            f"{key}:{_audit_value_type(arguments[key])}"
            for key in sorted(declared.intersection(arguments))
        ]
        undeclared: Dict[str, int] = {}
        for key, value in arguments.items():
            if key in declared:
                continue
            vtype = _audit_value_type(value)
            undeclared[vtype] = undeclared.get(vtype, 0) + 1
        parts.extend(
            f"<undeclared_{vtype}>:{count}" for vtype, count in sorted(undeclared.items())
        )
        return ",".join(parts) if parts else "<none>"

    def _coerce_arguments(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        tool = self._tools.get(tool_name)
        if tool is None:
            return arguments
        try:
            params = tool.get_parameters()
        except Exception:
            return arguments
        types = {param.name: (param.type or "string").lower() for param in params}
        coerced: Dict[str, Any] = {}
        for key, value in arguments.items():
            expected = types.get(key)
            if not expected:
                coerced[key] = value
                continue
            try:
                if expected in {"number", "float"}:
                    coerced[key] = float(value)
                elif expected in {"integer", "int"}:
                    coerced[key] = int(value)
                elif expected in {"boolean", "bool"}:
                    coerced[key] = (
                        value
                        if isinstance(value, bool)
                        else str(value).lower() in {"true", "1", "yes"}
                    )
                else:
                    coerced[key] = value
            except (TypeError, ValueError):
                coerced[key] = value
        return coerced

    def get_tool_schemas_openai(self) -> List[Dict[str, Any]]:
        schemas: List[Dict[str, Any]] = []
        for tool in self._tools.values():
            properties: Dict[str, Any] = {}
            required: List[str] = []
            try:
                params = tool.get_parameters()
            except Exception:
                params = []
            for param in params:
                ptype = _map_parameter_type(param.type)
                description = param.description or ""
                default = getattr(param, "default", None)
                if default is not None and f"(默认: {default})" not in description:
                    description = f"{description} (默认: {default})".strip()
                prop: Dict[str, Any] = {"type": ptype, "description": description}
                if ptype == "array":
                    prop["items"] = {"type": "string"}
                if default is not None:
                    prop["default"] = default
                enum_values = getattr(param, "enum", None)
                if isinstance(enum_values, (list, tuple)) and enum_values:
                    prop["enum"] = list(enum_values)
                properties[param.name] = prop
                if getattr(param, "required", True):
                    required.append(param.name)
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
            schemas.append(
                {
                    "type": "function",
                    "function": {
                        "name": name,
                        "description": info.get("description", ""),
                        "parameters": {
                            "type": "object",
                            "properties": {
                                "input": {"type": "string", "description": "输入文本"}
                            },
                            "required": ["input"],
                        },
                    },
                }
            )
        return schemas

    def get_tools_description(self) -> str:
        lines = [f"- {tool.name}: {tool.description}" for tool in self._tools.values()]
        lines.extend(
            f"- {name}: {info['description']}" for name, info in self._functions.items()
        )
        return "\n".join(lines) if lines else "暂无可用工具"

    def list_tools(self) -> list[str]:
        return list(self._tools.keys()) + list(self._functions.keys())

    def get_all_tools(self) -> list[Tool]:
        return list(self._tools.values())

    def clear(self) -> None:
        self._tools.clear()
        self._functions.clear()
        _logger.debug("tools_cleared")


global_registry = ToolRegistry()

"""多链余额查询工具：调用 wallet.registry.fetch_all_chains，返回摘要"""

from __future__ import annotations

import json
from typing import Any, Dict, List

from hello_agents.tools.base import Tool, ToolParameter
from hello_agents.wallet import (
    ChainFetcherRegistry,
    Connection,
    parse_chain_id,
)


class ChainBalanceTool(Tool):
    """查询已连接钱包在多条链上的余额汇总"""

    def __init__(self, registry: ChainFetcherRegistry, name: str = "get_balance", description: str = ""):
        desc = description or (
            "查询用户已连接钱包在多条链上的余额。参数 connections 为 JSON 数组字符串，每项 { chain_id, address }。"
            "若 system 提示中已给出「服务端已绑定钱包」的 JSON，应直接将该 JSON 作为字符串传入，勿向用户索要。"
        )
        super().__init__(name=name, description=desc, expandable=False)
        self._registry = registry

    def get_parameters(self) -> List[ToolParameter]:
        return [
            ToolParameter(
                name="connections",
                type="string",
                description='JSON 数组字符串，每项 { "chain_id", "address" }。优先使用 system 中「服务端已绑定钱包」给出的整段 JSON。',
                required=True,
            ),
        ]

    def run(self, parameters: Dict[str, Any]) -> str:
        raw = parameters.get("connections")
        if raw is None:
            return "错误：缺少参数 connections。"
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError:
                return "错误：connections 不是合法 JSON 数组。"
        if not isinstance(raw, list):
            return "错误：connections 应为数组。"
        connections: List[Connection] = []
        for c in raw:
            if not isinstance(c, dict):
                continue
            chain_id = parse_chain_id(c.get("chain_id") or "")
            addr = (c.get("address") or "").strip()
            if chain_id and addr:
                connections.append(Connection(chain_id=chain_id, address=addr))
        if not connections:
            return "错误：未解析出有效连接（需 chain_id 与 address）。"
        try:
            agg = self._registry.fetch_all_chains(connections)
            return agg.to_summary()
        except Exception as e:
            return f"查询余额失败：{e}"

"""多链余额查询工具：调用 wallet.registry.fetch_all_chains，返回摘要"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional

from hello_agents.tools.base import Tool, ToolParameter
from hello_agents.wallet import (
    AggregatedBalance,
    ChainFetcherRegistry,
    Connection,
    parse_chain_id,
)


def normalize_bound_connections(
    connections: Optional[List[Dict[str, Any]]],
) -> Optional[List[Dict[str, str]]]:
    """Snapshot trusted server context; never derive it from model/user text.

    ``None`` preserves standalone library behavior. An explicit empty list means
    the server has no authenticated wallet and must not fall back to model input.
    Invalid server rows fail closed instead of silently retaining a partial set.
    """
    if connections is None:
        return None
    if not isinstance(connections, list):
        raise ValueError("bound_connections must be a server-provided list")
    normalized: List[Dict[str, str]] = []
    for row in connections:
        if not isinstance(row, dict):
            raise ValueError("invalid bound wallet connection")
        chain_value = row.get("chain_id")
        if not isinstance(chain_value, str):
            raise ValueError("invalid bound wallet connection")
        chain = parse_chain_id(chain_value)
        address = row.get("address")
        if chain is None or not isinstance(address, str) or not address.strip():
            raise ValueError("invalid bound wallet connection")
        value = {"chain_id": chain.value, "address": address.strip()}
        if value not in normalized:
            normalized.append(value)
    return normalized


class ChainBalanceTool(Tool):
    """查询已连接钱包在多条链上的余额汇总"""

    def __init__(self, registry: ChainFetcherRegistry, name: str = "get_balance", description: str = "", *, bound_connections: Optional[List[Dict[str, Any]]] = None):
        self._bound_connections = normalize_bound_connections(bound_connections)
        desc = description or (
            "查询用户已连接钱包在多条链上的余额。参数 connections 为 JSON 数组字符串，每项 { chain_id, address }。"
            "若 system 提示中已给出「服务端已绑定钱包」的 JSON，应直接将该 JSON 作为字符串传入，勿向用户索要。"
        )
        if self._bound_connections is not None and not description:
            desc = "查询服务端当前已绑定钱包的多链余额。钱包连接由服务端注入；不要复制、猜测或自行选择地址。"
        super().__init__(name=name, description=desc, expandable=False)
        self._registry = registry

    def get_parameters(self) -> List[ToolParameter]:
        return [
            ToolParameter(
                name="connections",
                type="string",
                description=('服务端已绑定此参数；可省略，模型提供的地址不会替代当前钱包。' if self._bound_connections is not None else 'JSON 数组字符串，每项 { "chain_id", "address" }。优先使用 system 中「服务端已绑定钱包」给出的整段 JSON。'),
                required=self._bound_connections is None,
            ),
        ]

    def run(self, parameters: Dict[str, Any]) -> str:
        raw = self._bound_connections if self._bound_connections is not None else parameters.get("connections")
        if self._bound_connections == []:
            return "错误：当前没有服务端已绑定的钱包，请先连接钱包后重新查询。"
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
            if isinstance(agg, AggregatedBalance) and (
                agg.errors
                or any(f"{conn.chain_id.value}:{conn.address}" not in agg.by_chain for conn in connections)
            ):
                # A partial result is not complete evidence for the requested
                # wallet set. Do not expose provider errors or let the model
                # calculate balances/fees from an incomplete snapshot.
                return (
                    "[WALLET_BALANCE_QUERY_FAILED] 查询余额未完整成功："
                    "部分或全部钱包数据暂不可用，请稍后重新查询。"
                )
            return agg.to_summary()
        except Exception:
            return (
                "[WALLET_BALANCE_QUERY_FAILED] 查询余额失败："
                "链上数据服务暂时不可用，请稍后重试。"
            )

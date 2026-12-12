"""Explicit asset selections travel separately from the user's display text."""

from __future__ import annotations

import json

from .chat_runtime import ChatRequestProblem
from .trading_chat_ui import _valid_asset_ref


def parse_selected_assets(raw: object) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, list) or len(raw) > 4:
        raise ChatRequestProblem(400, "INVALID_SELECTED_ASSETS", "请选择有效的 Solana 资产，最多 4 项")
    result = []
    for item in raw:
        if (not isinstance(item, dict) or item.get("chain") != "solana"
                or not isinstance(item.get("symbol"), str)
                or not isinstance(item.get("mint"), str)):
            raise ChatRequestProblem(400, "INVALID_SELECTED_ASSETS", "资产引用需要币名、Solana 链和完整地址")
        valid = _valid_asset_ref({"symbol": item["symbol"], "mint": item["mint"]})
        if valid is None:
            raise ChatRequestProblem(400, "INVALID_SELECTED_ASSETS", "资产地址无效或与币名不符，请重新选币")
        ref = {"chain": "solana", "symbol": valid["symbol"], "mint": valid["mint"]}
        if ref not in result:
            result.append(ref)
    return result


def selected_assets_from_meta(meta: object) -> list[dict]:
    try:
        if isinstance(meta, str):
            meta = json.loads(meta)
        return parse_selected_assets(meta.get("selected_assets")) if isinstance(meta, dict) else []
    except (ValueError, ChatRequestProblem):
        return []


def message_with_asset_context(message: str, assets: list[dict]) -> str:
    if not assets:
        return message
    return message + "\n\n用户本轮选择的资产（仅标识币种，不提供数量、价格或操作授权）：\n" + json.dumps(assets, ensure_ascii=False)

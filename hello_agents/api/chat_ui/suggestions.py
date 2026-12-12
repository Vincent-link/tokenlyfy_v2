"""Chat UI suggestions policy."""

from __future__ import annotations

from typing import Any, Dict, List, Optional
from hello_agents.trading.recommendation import build_recommendation_actions
from hello_agents.trading.schemas import normalize_swap_intent

from .assets import (
    _asset_identity,
    _visible_exact_refs,
    _wallet_action_assets,
    structured_recommendation_from_refs,
)
from .reply_contract import (
    user_context_allows_deposit_guidance,
)


def _profile_sol_balance(profile: Any) -> Optional[float]:
    """从服务端钱包快照提取原生 SOL；无法确认时返回 None，绝不猜测可交易金额。"""
    snapshot = getattr(profile, "wallet_tokens_snapshot", None) if profile else None

    def walk(value: Any) -> Optional[float]:
        if isinstance(value, dict):
            symbol = str(value.get("symbol") or "").upper()
            kind = str(value.get("kind") or "").lower()
            if symbol == "SOL" and kind in ("", "native"):
                raw = value.get("amount_human")
                try:
                    return float(str(raw).replace(",", ""))
                except (TypeError, ValueError):
                    pass
            for child in value.values():
                found = walk(child)
                if found is not None:
                    return found
        elif isinstance(value, list):
            for child in value:
                found = walk(child)
                if found is not None:
                    return found
        return None

    return walk(snapshot)


def _fee_reserve_actions(profile: Any) -> List[Dict[str, Any]]:
    """Build wallet-grounded follow-ups for an explicit SOL fee-reserve question."""

    assets = _wallet_action_assets(profile)
    sol = next((row for row in assets if row["symbol"] == "SOL"), None)
    actions: List[Dict[str, Any]] = []
    if sol is not None:
        actions.append(
            {
                "id": "check_sol_fee_reserve",
                "label": f"✨ 核对 {sol['amount']} SOL 网络费储备",
                "description": f"当前钱包快照 · SOL mint {sol['mint']}",
                "kind": "message",
                "message": (
                    f"请查询我钱包中 {sol['amount']} SOL（mint: {sol['mint']}）"
                    "的最新链上余额，并评估当前网络费储备是否足够"
                ),
            }
        )
    actions.extend(
        [
            {"id": "deposit_sol", "label": "✨ 充值 SOL", "kind": "deposit"},
            {
                "id": "portfolio",
                "label": "✨ 查看投资组合",
                "kind": "navigate",
                "target": "portfolio",
            },
        ]
    )
    return actions[:3]


def _wallet_grounded_actions(
    profile: Any,
    *,
    include_discover: bool = False,
) -> List[Dict[str, Any]]:
    """Build actions from the authenticated wallet snapshot without model-filled slots."""
    assets = _wallet_action_assets(profile)
    if not assets:
        return []
    primary = assets[0]
    actions: List[Dict[str, Any]] = [
        {
            "id": "check_balance",
            "label": f"✨ 核对 {primary['amount']} {primary['symbol']}",
            "description": f"当前快照资产 · mint {primary['mint']}",
            "kind": "message",
            "message": (
                f"请查询我钱包中 {_asset_identity(primary, include_amount=True)} 的最新链上余额，"
                f"并核对当前快照数量 {primary['amount']} {primary['symbol']}"
            ),
        }
    ]
    # 风险检查优先选择非核心持仓，避免把稳定币/原生币检查冒充个性化建议。
    risk_asset = next(
        (row for row in assets if row["symbol"] not in {"SOL", "USDC", "USDT", "JUP"}),
        None,
    )
    if risk_asset is not None:
        actions.append(
            {
                "id": "inspect_wallet_asset",
                "label": f"✨ 检查 {risk_asset['amount']} {risk_asset['symbol']} 风险",
                "description": f"钱包持仓 · mint {risk_asset['mint']}",
                "kind": "message",
                "message": (
                    f"请检查我钱包中的 {_asset_identity(risk_asset, include_amount=True)} 的权限、"
                    "流动性、持仓集中度和退出风险"
                ),
            }
        )
    actions.append(
        {
            "id": "open_discover" if include_discover else "portfolio",
            "label": "✨ 打开发现资产" if include_discover else "✨ 查看投资组合",
            "kind": "navigate",
            "target": "discover" if include_discover else "portfolio",
        }
    )
    return actions[:3]


def build_safe_follow_up_actions(
    *,
    user_message: str,
    assistant_reply: str,
    profile: Any = None,
    swap_intent: Optional[Dict[str, Any]] = None,
    intent_name: str = "",
    asset_refs: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """根据结构化意图和本轮工具证据生成 2～3 个可执行动作。

    ``assistant_reply`` 只用于保持调用兼容，不再用正文关键词判断是否已经存在
    候选资产或风险检查结果；否则一段能力介绍也会被误认为真实查询结果。
    """
    intent_key = str(intent_name or "").strip().lower()
    user_text = str(user_message or "").lower()
    sol_balance = _profile_sol_balance(profile)

    # Pure protocol education stays closed-book and action-free.  A fee-reserve
    # question is different: the user explicitly asks how to keep the wallet
    # operable, so expose deterministic reserve/deposit controls even when the
    # intent classifier still labels the answer as a concept explanation.
    if intent_key == "concept_explanation":
        if user_context_allows_deposit_guidance(user_message):
            return _fee_reserve_actions(profile)
        return []

    if swap_intent:
        exact_swap = normalize_swap_intent(swap_intent)
        if exact_swap is None:
            return _wallet_grounded_actions(profile) or [
                {
                    "id": "portfolio",
                    "label": "✨ 查看投资组合",
                    "kind": "navigate",
                    "target": "portfolio",
                }
            ]
        amount = exact_swap["amount"]
        input_symbol = exact_swap["input_symbol"]
        output_symbol = exact_swap["output_symbol"]
        input_mint = exact_swap["input_mint"]
        output_mint = exact_swap["output_mint"]
        pair_description = (
            f"{input_symbol} mint {input_mint} → {output_symbol} mint {output_mint}"
        )
        # 报价按钮仍是本地卡片控件，message 保持稳定；精确金额、交易对和
        # 双方 mint 都随同结构化动作展示，用户无需从上下文猜是哪一笔交易。
        return [
            {
                "id": "show_quote",
                "label": f"✨ 查看 {amount} {input_symbol} → {output_symbol} 报价",
                "description": pair_description,
                "kind": "trade_control",
                "control": "quote",
            },
            {
                "id": "check_balance",
                "label": f"✨ 核对 {amount} {input_symbol} 可用余额",
                "description": f"输入资产 mint {input_mint}",
                "kind": "message",
                "message": (
                    f"请查询 {input_symbol}（mint: {input_mint}）的最新链上余额，"
                    f"并核对本次交易需要的 {amount} {input_symbol}"
                ),
            },
            {
                "id": "portfolio",
                "label": "✨ 查看投资组合",
                "kind": "navigate",
                "target": "portfolio",
            },
        ]

    refs = [ref for ref in list(asset_refs or []) if isinstance(ref, dict)]
    discovered_refs = _visible_exact_refs(
        refs,
        sources={"discover_solana_assets"},
        assistant_reply=assistant_reply,
    )
    discovered_symbols = [row["symbol"] for row in discovered_refs]

    # 本轮真实工具证据优先于可能误判的文本意图。只要发现工具确实返回了候选，
    # 后续动作就必须围绕这些可见候选，而不能退化成泛化的持仓操作。
    if intent_key == "asset_discovery" or discovered_symbols:
        recommendation = structured_recommendation_from_refs(
            refs,
            sources={"discover_solana_assets"},
        )
        if recommendation is not None:
            return build_recommendation_actions(
                recommendation,
                visible_symbols=discovered_symbols,
                maximum=3,
            )
        if len(discovered_refs) >= 2:
            # 两个完整 Solana mint 已接近前端动作消息长度上限；比较动作固定
            # 为精确二元比较，第三个候选另开一轮，避免因截断再次产生歧义。
            compared = discovered_refs[:2]
            compared_symbols = "、".join(row["symbol"] for row in compared)
            compared_identities = "；".join(_asset_identity(row) for row in compared)
            return [
                {
                    "id": "compare_candidates",
                    "label": f"✨ 比较 {compared[0]['symbol']} 和 {compared[1]['symbol']}",
                    "description": " · ".join(
                        f"{row['symbol']} mint {row['mint']}" for row in compared
                    ),
                    "kind": "message",
                    "message": (
                        f"请比较 {compared_symbols} 的流动性、持仓集中度和市场风险；"
                        f"精确资产：{compared_identities}"
                    ),
                },
                {
                    "id": "inspect_candidate",
                    "label": f"✨ 查看 {compared[0]['symbol']} 风险",
                    "description": f"mint {compared[0]['mint']}",
                    "kind": "message",
                    "message": f"请检查 {_asset_identity(compared[0])} 的完整链上风险",
                },
                {
                    "id": "open_discover",
                    "label": "✨ 打开发现资产",
                    "kind": "navigate",
                    "target": "discover",
                },
            ]
        if len(discovered_refs) == 1:
            subject = discovered_refs[0]
            return [
                {
                    "id": "inspect_candidate",
                    "label": f"✨ 查看 {subject['symbol']} 风险",
                    "description": f"mint {subject['mint']}",
                    "kind": "message",
                    "message": f"请检查 {_asset_identity(subject)} 的完整链上风险",
                },
                {
                    "id": "retry_discovery",
                    "label": "✨ 继续筛选更多资产",
                    "kind": "message",
                    "message": "请重新筛选 Solana 候选资产并列出名称和 mint",
                },
                {
                    "id": "open_discover",
                    "label": "✨ 打开发现资产",
                    "kind": "navigate",
                    "target": "discover",
                },
            ]
        return [
            {
                "id": "retry_discovery",
                "label": "✨ 重新筛选资产",
                "kind": "message",
                "message": "请重新筛选 Solana 候选资产并列出名称和 mint",
            },
            {
                "id": "explain_metrics",
                "label": "✨ 解释筛选指标",
                "kind": "message",
                "message": "请解释资产发现使用的流动性、权限和持仓分布指标",
            },
            {
                "id": "open_discover",
                "label": "✨ 打开发现资产",
                "kind": "navigate",
                "target": "discover",
            },
        ]

    if intent_key in {"token_detail", "risk_research"}:
        inspected_refs = _visible_exact_refs(
            refs,
            sources={"inspect_solana_token_risk", "compare_solana_tokens"},
            assistant_reply=assistant_reply,
        )
        inspected_symbols = [row["symbol"] for row in inspected_refs]
        comparison = structured_recommendation_from_refs(
            refs,
            sources={"compare_solana_tokens", "inspect_solana_token_risk"},
        )
        if comparison is not None:
            return build_recommendation_actions(
                comparison,
                visible_symbols=inspected_symbols,
                maximum=3,
            )
        if not inspected_refs:
            grounded = _wallet_grounded_actions(profile, include_discover=True)
            if grounded:
                return grounded
            return [
                {
                    "id": "specify_token",
                    "label": "✨ 选择已验证的候选资产",
                    "kind": "navigate",
                    "target": "discover",
                },
                {
                    "id": "portfolio",
                    "label": "✨ 查看投资组合",
                    "kind": "navigate",
                    "target": "portfolio",
                },
            ]
        subject = inspected_refs[0]
        return [
            {
                "id": "inspect_risk",
                "label": f"✨ 查看 {subject['symbol']} 完整检查",
                "description": f"mint {subject['mint']}",
                "kind": "message",
                "message": f"请继续说明 {_asset_identity(subject)} 的权限、流动性和持仓集中风险",
            },
            {
                "id": "market_risk",
                "label": f"✨ 分析 {subject['symbol']} 市场风险",
                "description": f"mint {subject['mint']}",
                "kind": "message",
                "message": f"请单独分析 {_asset_identity(subject)} 的价格波动和退出流动性风险",
            },
            {
                "id": "open_discover",
                "label": "✨ 打开发现资产",
                "kind": "navigate",
                "target": "discover",
            },
        ]

    if intent_key in {"swap", "quote"} or (
        not intent_key and any(key in user_text for key in ("兑换", "swap", "报价"))
    ):
        grounded = _wallet_grounded_actions(profile)
        actions: List[Dict[str, Any]] = grounded[:1] if grounded else []
        actions.append(
            {
                "id": "portfolio",
                "label": "✨ 查看投资组合",
                "kind": "navigate",
                "target": "portfolio",
            }
        )
        # 没有结构化交易草稿时不能凭 SOL 余额发明交易数量。只有用户明确谈到
        # 充值或网络费不足，才提供充值入口；具体可花数量由真实交易预检决定。
        if sol_balance is not None and user_context_allows_deposit_guidance(
            user_message
        ):
            actions.insert(
                0, {"id": "deposit_sol", "label": "✨ 充值 SOL", "kind": "deposit"}
            )
        return actions[:3]

    if intent_key == "deposit" or (
        intent_key == "strategy_planning"
        and any(
            key in user_text
            for key in ("gas", "手续费", "充值", "补充 sol", "sol 不足", "sol不足")
        )
    ):
        return [
            {"id": "deposit_sol", "label": "✨ 充值 SOL", "kind": "deposit"},
            {
                "id": "portfolio",
                "label": "✨ 查看投资组合",
                "kind": "navigate",
                "target": "portfolio",
            },
        ]

    if intent_key in {"balance_query", "portfolio_analysis", "allocation_advice"}:
        grounded = _wallet_grounded_actions(profile, include_discover=True)
        if grounded:
            return grounded
        return [
            {
                "id": "portfolio",
                "label": "✨ 查看投资组合",
                "kind": "navigate",
                "target": "portfolio",
            },
            {
                "id": "open_discover",
                "label": "✨ 发现候选资产",
                "kind": "navigate",
                "target": "discover",
            },
        ]

    grounded = _wallet_grounded_actions(profile)
    if grounded:
        return grounded
    return [
        {
            "id": "portfolio",
            "label": "✨ 查看投资组合",
            "kind": "navigate",
            "target": "portfolio",
        },
        {
            "id": "open_discover",
            "label": "✨ 打开发现资产",
            "kind": "navigate",
            "target": "discover",
        },
    ]

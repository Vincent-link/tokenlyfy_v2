"""Validate Flash's structured chat controls without interpreting prose.

The model extracts intent. These functions only bind identities, amounts and
stored drafts; they never quote, create an order, or request a wallet signature.
"""

from __future__ import annotations

import json
import math
from decimal import Decimal, InvalidOperation, ROUND_DOWN, localcontext
from typing import Any

from hello_agents.trading.schemas import MINT_BY_SYMBOL, build_swap_intent, normalize_swap_intent

from .trading_chat_ui import _valid_asset_ref, pick_deposit_address
from .chat_assets import parse_selected_assets, selected_assets_from_meta

_SWAP_FIELDS = ("amount", "amount_percent", "input_symbol", "input_mint", "output_symbol", "output_mint")


def _positive_percentage(value: Any) -> str | None:
    amount = _positive_amount(value)
    return amount if amount and Decimal(amount) <= 100 else None


def _percentage_of_balance(balance: dict, percent: str) -> str | None:
    """Round down to the mint's smallest unit; never ask the model to do money math."""
    amount = _positive_amount(balance.get("amount"))
    decimals = balance.get("decimals")
    if isinstance(decimals, str) and decimals.isascii() and decimals.isdecimal() and len(decimals) <= 3:
        decimals = int(decimals)
    if not amount or type(decimals) is not int or not 0 <= decimals <= 255:
        return None
    with localcontext() as context:
        context.prec = 400
        units = Decimal(amount).scaleb(decimals)
        if units != units.to_integral_value():
            return None
        units = (units * Decimal(percent) / 100).to_integral_value(rounding=ROUND_DOWN)
        result = format(units.scaleb(-decimals), "f")
        return result.rstrip("0").rstrip(".") if "." in result else result


def _metadata(row: dict) -> dict:
    value = row.get("meta")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, TypeError):
            return {}
    return value if isinstance(value, dict) else {}


def _positive_amount(value: Any) -> str | None:
    if not isinstance(value, str) or not value or len(value) > 80:
        return None
    if any(char not in "0123456789.eE+-" for char in value):
        return None
    try:
        amount = Decimal(value)
    except InvalidOperation:
        return None
    return value if amount.is_finite() and 0 < amount < Decimal("1e30") and float(amount) > 0 else None


def _identities(history: list[dict], wallet_assets: list[dict]) -> list[dict]:
    refs = list(wallet_assets)
    for row in history:
        if row.get("role") == "user":
            refs.extend(selected_assets_from_meta(row.get("meta")))
            continue
        if row.get("role") != "assistant":
            continue
        meta = _metadata(row)
        for key in ("asset_refs", "follow_up_asset_refs"):
            for ref in meta.get(key, []) if isinstance(meta.get(key), list) else []:
                if isinstance(ref, dict) and ref.get("source") in {
                    "inspect_solana_token_risk", "compare_solana_tokens", "discover_solana_assets",
                }:
                    refs.append(ref)
        swap = normalize_swap_intent(meta.get("swap_intent"))
        if swap:
            refs.extend({"symbol": swap[f"{side}_symbol"], "mint": swap[f"{side}_mint"]}
                        for side in ("input", "output"))
        partial = meta.get("swap_clarification")
        if isinstance(partial, dict):
            refs.extend({"symbol": partial.get(f"{side}_symbol"), "mint": partial.get(f"{side}_mint")}
                        for side in ("input", "output"))
    return [valid for raw in refs if (valid := _valid_asset_ref(raw)) is not None]


def _bind_asset(symbol: Any, mint: Any, refs: list[dict], user_message: str,
                selected_assets: list[dict] | None = None,
                authorized_mints: list[str] | None = None) -> dict | None:
    if not isinstance(symbol, (str, type(None))) or not isinstance(mint, (str, type(None))):
        return None
    symbol = (symbol or "").strip().upper()
    supplied = (mint or "").strip()
    if not symbol and supplied:
        if (supplied not in user_message and supplied not in (authorized_mints or [])
                and not any(ref["mint"] == supplied for ref in refs)):
            return None
        # Mint is the identity; display symbols can be recovered from exact
        # trusted matches, including the canonical core-token registry.
        names = {name for name, address in MINT_BY_SYMBOL.items() if address == supplied}
        names.update(r["symbol"] for r in refs if r["mint"] == supplied)
        if len(names) != 1:
            return None
        symbol = next(iter(names))
    if not symbol:
        return None
    explicit = supplied in user_message or supplied in (authorized_mints or [])
    known = {r["mint"] for r in refs if r["symbol"] == symbol}
    selected = {r["mint"] for r in selected_assets or [] if r["symbol"] == symbol}
    # An explicit current selection is as authoritative as an address typed by
    # the user. A model cannot replace it with another same-symbol contract.
    if selected and (not supplied or supplied not in user_message):
        if len(selected) != 1 or supplied and supplied not in selected:
            return None
        supplied = next(iter(selected))
    if symbol in MINT_BY_SYMBOL:
        if supplied and supplied != MINT_BY_SYMBOL[symbol]:
            return None
        supplied = MINT_BY_SYMBOL[symbol]
    elif supplied:
        # A model may copy an explicit query identity, never invent a contract.
        if supplied not in known and not explicit:
            return None
        if len(known) > 1 and not explicit and supplied not in selected:
            return None
    elif len(known) == 1:
        supplied = next(iter(known))
    else:
        return None
    return _valid_asset_ref({"symbol": symbol, "mint": supplied})


def _saved_swap_parameters(raw: dict) -> dict:
    """Carry identities validated in an earlier draft through short replies."""
    return {**{field: raw.get(field) for field in _SWAP_FIELDS}, "_bound_assets": [
        {"chain": "solana", **asset}
        for side in ("input", "output")
        if (asset := _valid_asset_ref({"symbol": raw.get(f"{side}_symbol"),
                                      "mint": raw.get(f"{side}_mint")}))
    ], "_bound_mints": [raw[f"{side}_mint"] for side in ("input", "output")
                         if _valid_asset_ref({"symbol": "SPL", "mint": raw.get(f"{side}_mint")})]}


def _pending_swap_request(history: list[dict]) -> dict | None:
    """Only the immediately preceding assistant turn can await more parameters."""
    for row in reversed(history):
        if row.get("role") != "assistant":
            continue
        meta = _metadata(row)
        draft = meta.get("trade_draft") or {}
        if (meta.get("trade_status") or normalize_swap_intent(meta.get("swap_intent"))
                or isinstance(draft, dict) and draft.get("state") == "cancelled"):
            return None
        partial = meta.get("swap_clarification")
        if isinstance(partial, dict):
            return _saved_swap_parameters(partial)
        if meta.get("semantic_schema_version") == 1:
            # A current turn that failed to recover a draft is not a new draft.
            return None
        # Older chats persisted Flash's incomplete parameters only inside the
        # intent metadata. Recover those without parsing the assistant's prose.
        intent = meta.get("intent") or {}
        semantics = intent.get("semantics") if isinstance(intent, dict) else None
        raw = semantics.get("swap") if isinstance(semantics, dict) else None
        if (isinstance(raw, dict) and semantics.get("request_mode") == "action"
                and semantics.get("swap_control") != "cancel"
                and not all(raw.get(field) for field in ("amount", "input_symbol", "output_symbol"))):
            # Older Flash outputs sometimes guessed ALL for a bare sell.
            # Re-extract the quantity from user turns, rather than trusting
            # that old inferred authorization during migration.
            return {field: raw.get(field) if field != "amount" else None for field in _SWAP_FIELDS}
        return None
    return None


def _editable_swap_request(history: list[dict]) -> dict | None:
    """An explicit modify control may edit only the adjacent unsubmitted draft."""
    for row in reversed(history):
        if row.get("role") != "assistant":
            continue
        meta = _metadata(row)
        draft = meta.get("trade_draft") or {}
        if meta.get("trade_status") or (isinstance(draft, dict)
                and draft.get("state") not in {None, "proposed", "collecting"}):
            return None
        partial = _pending_swap_request([row])
        if partial:
            return partial
        swap = normalize_swap_intent(meta.get("swap_intent"))
        return _saved_swap_parameters(swap) if swap and _positive_amount(swap["amount"]) else None
    return None


def _stored_draft(history: list[dict], *, repeat_target: dict | None = None) -> dict | None:
    for row in reversed(history):
        if row.get("role") != "assistant":
            continue
        meta = _metadata(row)
        if repeat_target is None and _pending_swap_request([row]) is not None:
            return None
        status = meta.get("trade_status") or {}
        draft = meta.get("trade_draft") or {}
        if (isinstance(status, dict) and status.get("status") in {"pending", "unknown"}
                or isinstance(draft, dict) and draft.get("state") in {"submitting", "submitted", "unknown"}):
            return None
        if repeat_target is None and (
            isinstance(status, dict) and status.get("status") == "success"
            or isinstance(draft, dict) and draft.get("state") == "cancelled"
        ):
            return None
        swap = normalize_swap_intent(meta.get("swap_intent"))
        if swap and _positive_amount(swap["amount"]):
            if repeat_target and swap["output_mint"] != repeat_target["mint"]:
                continue
            return swap
    return None


def _merge_swap_parameters(pending: dict, update: dict) -> dict:
    merged = dict(pending)
    for side in ("input", "output"):
        symbol = update.get(f"{side}_symbol")
        mint = update.get(f"{side}_mint")
        changed = (
            isinstance(symbol, str) and symbol.strip().upper() != str(pending.get(f"{side}_symbol") or "").upper()
            or isinstance(mint, str) and mint != pending.get(f"{side}_mint")
        )
        if changed:
            merged[f"{side}_mint"] = None
            if isinstance(mint, str) and not symbol:
                merged[f"{side}_symbol"] = None
            if side == "input":
                # An amount authorized for JUP does not authorize the same
                # number (or all holdings) of a newly selected input asset.
                merged["amount"] = None
                merged["amount_percent"] = None
    if update.get("amount") is not None:
        merged["amount_percent"] = None
    if update.get("amount_percent") is not None:
        merged["amount"] = None
    merged.update({field: update[field] for field in _SWAP_FIELDS if update.get(field) is not None})
    return merged


def _resolve_swap_parameters(raw: dict, refs: list[dict], wallet_assets: list[dict],
                             user_message: str, selected_assets: list[dict] | None = None,
                             *, balance_verified: bool = False) -> tuple[dict | None, dict]:
    partial = {field: None for field in _SWAP_FIELDS}
    assets = {}
    missing = []
    for side in ("input", "output"):
        mint = raw.get(f"{side}_mint")
        authorized_mints = raw.get("_bound_mints", [])
        asset = _bind_asset(raw.get(f"{side}_symbol"), mint, refs, user_message, selected_assets, authorized_mints)
        assets[side] = asset
        symbol = raw.get(f"{side}_symbol")
        partial[f"{side}_symbol"] = symbol.strip().upper()[:80] if isinstance(symbol, str) and symbol.strip() else None
        if asset:
            partial[f"{side}_symbol"] = asset["symbol"]
            partial[f"{side}_mint"] = asset["mint"]
        else:
            # Keep an explicitly supplied address even if metadata is unavailable;
            # the API can look it up without asking the user to repeat it.
            if (_valid_asset_ref({"symbol": "SPL", "mint": mint})
                    and (mint in user_message or mint in authorized_mints
                         or any(ref["mint"] == mint for ref in refs))):
                partial[f"{side}_mint"] = mint
            missing.append(f"{side}_asset")
    amount = raw.get("amount")
    percent = raw.get("amount_percent")
    partial["amount"] = "__ALL__" if amount == "__ALL__" else _positive_amount(amount)
    partial["amount_percent"] = _positive_percentage(percent)
    if percent is not None and (not partial["amount_percent"] or amount is not None):
        # Conflicting quantities must not silently pick either interpretation.
        amount = partial["amount"] = partial["amount_percent"] = None
        missing.append("amount")
    elif amount == "__ALL__" or partial["amount_percent"]:
        inp = assets["input"]
        balances = [r for r in wallet_assets
                    if inp and r.get("symbol") == inp["symbol"] and r.get("mint") == inp["mint"]]
        balance = balances[0] if len(balances) == 1 else {}
        raw_balance_amount = balance.get("amount")
        amount = (_percentage_of_balance(balance, partial["amount_percent"])
                  if partial["amount_percent"] else raw_balance_amount)
        if partial["amount_percent"] and amount is not None and Decimal(amount).is_zero():
            missing.append("amount")
            partial["quantity_too_small"] = True
        elif not _positive_amount(amount):
            missing.append("balance")
            if balance_verified and inp is not None and not _positive_amount(raw_balance_amount):
                partial["zero_balance"] = True
                held_alternatives = []
                for ref in wallet_assets:
                    if (
                        ref.get("mint")
                        and ref.get("mint") != inp["mint"]
                        and (not assets["output"] or ref.get("mint") != assets["output"]["mint"])
                        and _positive_amount(ref.get("amount"))
                        and (valid_ref := _valid_asset_ref(ref)) is not None
                    ):
                        item = {"chain": "solana", "symbol": valid_ref["symbol"], "mint": valid_ref["mint"]}
                        if item not in held_alternatives:
                            held_alternatives.append(item)
                if held_alternatives:
                    partial["held_input_alternatives"] = held_alternatives[:3]
    elif not partial["amount"]:
        missing.append("amount")
    amount = _positive_amount(amount)
    inp, out = assets["input"], assets["output"]
    if inp and out and inp["mint"] == out["mint"]:
        missing.append("different_output_asset")
    swap = None
    if not missing and amount:
        swap = normalize_swap_intent(build_swap_intent(
            inp["symbol"], out["symbol"], amount,
            input_mint=inp["mint"], output_mint=out["mint"],
        ))
    partial.update(missing=missing, resolved_amount=amount)
    choices = []
    for side in ("input", "output"):
        if f"{side}_asset" not in missing:
            continue
        for ref in refs:
            choice = {"side": side, "chain": "solana", "symbol": ref["symbol"], "mint": ref["mint"]}
            if ref["symbol"] == partial.get(f"{side}_symbol") and choice not in choices:
                choices.append(choice)
    if choices:
        partial["asset_choices"] = choices[:6]
    return swap, partial


def swap_clarification_ui(partial: dict) -> tuple[str, list[dict]]:
    """Ask only for unfilled fields; suggestions are user messages, not orders."""
    missing = partial["missing"]
    symbol = partial.get("input_symbol") or "该资产"
    output_symbol = partial.get("output_symbol")
    output_mint = partial.get("output_mint")
    amount = partial.get("resolved_amount")
    if partial.get("amount") == "__ALL__":
        text = f"已记下：卖出全部 {symbol}" + (f"（当前余额 {amount} {symbol}）。" if amount else "。")
    elif partial.get("amount_percent"):
        text = f"已记下：卖出 {symbol} 可用余额的 {partial['amount_percent']}%"
        text += f"（按最新余额计算为 {amount} {symbol}）。" if amount else "。"
    elif amount and "input_asset" not in missing:
        text = f"已记下：用 {amount} {symbol} 兑换。"
    elif partial.get("input_symbol") and output_symbol and "output_asset" not in missing:
        text = f"已记下兑换请求：用 {symbol} 兑换 {output_symbol}。"
    elif partial.get("input_symbol"):
        text = f"已记下兑换请求：卖出 {symbol}。"
    elif output_symbol and "output_asset" not in missing:
        short_mint = (
            f"（{output_mint[:4]}…{output_mint[-4:]}）"
            if isinstance(output_mint, str) and len(output_mint) >= 8
            else ""
        )
        text = f"已记下兑换请求：买入 {output_symbol}{short_mint}。"
    else:
        text = "已记下兑换请求。"
    prompts = []
    if "input_asset" in missing:
        if partial.get("input_mint"):
            prompts.append("已保留支付资产的 mint，暂时无法读取该资产信息，请稍后重试或重新选币。")
        elif "amount" in missing and not partial.get("quantity_too_small"):
            prompts.append("请选择要支付的资产并说明支付数量（例如「用 0.1 SOL 支付」或点击下方快捷选项）；同名币请核对缩略地址。")
        else:
            prompts.append("请选择要支付的资产；同名币请核对缩略地址。")
    if "amount" in missing and (
        "input_asset" not in missing
        or partial.get("input_mint")
        or partial.get("quantity_too_small")
    ):
        prompts.append("所选比例不足该币的最小交易单位，请提高比例或填写具体数量。"
                       if partial.get("quantity_too_small") else
                       f"你要卖出多少 {symbol}？可以选择 25%、50%、全部，也可以输入具体数量。")
    if "balance" in missing:
        if partial.get("zero_balance"):
            prompts.append(
                f"当前钱包可用 {symbol} 余额为 0，无法按比例卖出。请更换其他已持有的支付资产，或充值后再重试。"
            )
        else:
            prompts.append(f"暂时无法核实可用的 {symbol} 余额或代币精度，请重试或明确填写数量。")
    if "output_asset" in missing or "different_output_asset" in missing:
        prompts.append("目标资产不能与支付资产相同，请选择另一种资产。" if "different_output_asset" in missing
                       else "已保留接收资产的 mint，暂时无法读取该资产信息，请稍后重试或重新选币。"
                       if partial.get("output_mint") else "希望换成哪种资产？")
    actions = []
    choices = partial.get("asset_choices") or []
    if choices:
        prompts.append("请从下面选择本次使用的币种。")
        for ref in choices:
            mint, name = ref["mint"], ref["symbol"]
            side_label = "支付" if ref["side"] == "input" else "接收"
            actions.append({
                "id": f"select_{ref['side']}:{mint}", "kind": "message",
                "label": f"{side_label} {name} · {mint[:4]}…{mint[-4:]}",
                "description": "Solana · 核对地址后选择",
                "message": f"{side_label}资产选择 {name}",
                "selected_assets": [{key: ref[key] for key in ("chain", "symbol", "mint")}],
            })
    elif any(f"{side}_asset" in missing and (partial.get(f"{side}_symbol") or partial.get(f"{side}_mint")) for side in ("input", "output")):
        actions.append({"id": "choose_asset", "kind": "navigate", "target": "discover", "label": "打开资产发现并选币"})
    else:
        if "input_asset" in missing and not partial.get("input_symbol") and not partial.get("input_mint"):
            actions.extend(
                {
                    "id": f"swap_input_{source.lower()}",
                    "label": f"用 {source} 支付",
                    "kind": "message",
                    "message": f"用 {source} 支付",
                }
                for source in ("SOL", "USDC", "USDT")
                if source != output_symbol
            )
        if "amount" in missing and "input_asset" not in missing:
            actions.extend({"id": f"swap_amount_{percent}", "label": f"卖出 {percent}%",
                            "kind": "message", "message": f"卖出 {percent}%",
                            "description": "按最新可用余额计算"}
                           for percent in (25, 50))
            actions.append({"id": "swap_amount_all", "label": "卖出全部", "kind": "message", "message": "全部"})
        if "output_asset" in missing or "different_output_asset" in missing:
            actions.extend({"id": f"swap_output_{target.lower()}", "label": f"换成 {target}",
                            "kind": "message", "message": f"换成 {target}"}
                           for target in ("USDC", "USDT", "SOL") if target != symbol)
        if "balance" in missing:
            if partial.get("zero_balance"):
                for alt in partial.get("held_input_alternatives") or []:
                    alt_mint, alt_name = alt["mint"], alt["symbol"]
                    actions.append({
                        "id": f"swap_input_held:{alt_mint}",
                        "label": f"改用 {alt_name} 支付",
                        "description": f"当前钱包已持有 · {alt_mint[:4]}…{alt_mint[-4:]}",
                        "kind": "message",
                        "message": f"改用 {alt_name} 支付",
                        "selected_assets": [{"chain": "solana", "symbol": alt_name, "mint": alt_mint}],
                    })
            actions.append({"id": "swap_retry_balance", "label": "重新核对可用余额", "kind": "message",
                            "message": "保留刚才的兑换参数，重新核对可用余额并继续报价"})
    return "\n\n".join([text, *prompts]), actions


def resolve_semantic_controls(
    semantics: dict,
    *,
    user_message: str,
    history: list[dict],
    wallet_assets: list[dict],
    selected_assets: list[dict] | None = None,
    trusted_assets: list[dict] | None = None,
    balance_verified: bool = False,
) -> dict:
    result = {"swap_intent": None, "swap_control": None, "swap_clarification": None,
              "price_alert": None, "price_alert_clarification": None}
    if semantics.get("request_mode") != "action":
        return result
    selected_assets = parse_selected_assets(selected_assets)
    refs = _identities(history, wallet_assets) + selected_assets
    refs.extend(valid for ref in trusted_assets or [] if (valid := _valid_asset_ref(ref)))
    control = semantics.get("swap_control")
    raw = semantics.get("swap")
    if isinstance(raw, dict):
        raw = {field: raw.get(field) for field in _SWAP_FIELDS}
        if control in {"modify", "clarify"}:
            for side in ("input", "output"):
                symbol = str(raw.get(f"{side}_symbol") or "").strip().upper()
                choices = {ref["mint"] for ref in selected_assets if ref["symbol"] == symbol}
                if len(choices) == 1 and raw.get(f"{side}_mint") is None:
                    raw[f"{side}_mint"] = next(iter(choices))
    pending = _pending_swap_request(history)
    if control == "modify":
        result["swap_control"] = "modify"
        editable = _editable_swap_request(history)
        if editable is None or not isinstance(raw, dict) or not any(raw.get(field) is not None for field in _SWAP_FIELDS):
            return result
        raw = _merge_swap_parameters(editable, raw)
    elif control in {"quote", "confirm", "cancel", "repeat"}:
        result["swap_control"] = control
        if control in {"quote", "confirm"}:
            has_parameters = isinstance(raw, dict) and any(raw.get(field) is not None for field in _SWAP_FIELDS)
            has_both_assets = has_parameters and all(raw.get(f"{side}_symbol") or raw.get(f"{side}_mint") for side in ("input", "output"))
            if control == "quote" and has_parameters and (pending is None or has_both_assets):
                # A new quote owns its parameters, even if incomplete/invalid.
                # Never substitute an old trade when validation below fails.
                pass
            elif pending is not None:
                raw = _merge_swap_parameters(pending, raw if isinstance(raw, dict) else {})
                result["swap_control"] = "clarify"
            else:
                result["swap_intent"] = _stored_draft(history)
                return result
        elif control == "repeat":
            symbols = semantics.get("focus_symbols") or []
            mints = semantics.get("focus_mints") or []
            if len(symbols) == 1 and len(mints) <= 1:
                target = _bind_asset(symbols[0], mints[0] if mints else None, refs, user_message, selected_assets)
                if target:
                    result["swap_intent"] = _stored_draft(history, repeat_target=target)
        if control in {"cancel", "repeat"}:
            return result
    elif control == "clarify":
        result["swap_control"] = "clarify"
        if pending is None:
            selected_mints = {ref["mint"] for ref in selected_assets}
            starts_from_selection = (
                isinstance(raw, dict)
                and bool(selected_mints)
                and any(raw.get(f"{side}_mint") in selected_mints for side in ("input", "output"))
            )
            if not starts_from_selection:
                return result
        else:
            raw = _merge_swap_parameters(pending, raw if isinstance(raw, dict) else {})

    if isinstance(raw, dict):
        # Only a merged, validated partial request carries these bindings.
        # Keep the user's same-symbol choice through subsequent amount replies.
        bindings = list(selected_assets)
        for ref in raw.get("_bound_assets", []):
            if (not any(current["symbol"] == ref["symbol"] for current in bindings)
                    and any(raw.get(f"{side}_symbol") == ref["symbol"] and raw.get(f"{side}_mint") == ref["mint"]
                            for side in ("input", "output"))):
                bindings.append(ref)
        result["swap_intent"], partial = _resolve_swap_parameters(
            raw, refs, wallet_assets, user_message, bindings, balance_verified=balance_verified,
        )
        if result["swap_intent"] is None:
            result["swap_clarification"] = partial

    alert = semantics.get("price_alert")
    if isinstance(alert, dict) and not raw:
        asset = _bind_asset(alert.get("symbol"), alert.get("mint"), refs, user_message, selected_assets)
        direction = alert.get("direction")
        if asset and direction in {"above", "below", None}:
            threshold = _positive_amount(alert.get("threshold_usd"))
            threshold_number = float(threshold) if threshold else None
            if threshold_number is not None and math.isfinite(threshold_number) and threshold_number > 0 and direction:
                result["price_alert"] = {
                    "action": "price_alert", "chain": "solana", **asset,
                    "direction": direction, "threshold_usd": threshold_number, "one_shot": True,
                }
            else:
                result["price_alert_clarification"] = {
                    "action": "price_alert_clarification", "chain": "solana", **asset,
                    "direction": direction,
                }
    return result


def structured_chat_ui(profile: Any, semantics: dict, *, swap_intent=None, quick_actions=None) -> dict:
    deposit = None
    if semantics.get("request_mode") == "action" and semantics.get("show_deposit") is True:
        rows = list(getattr(profile, "wallet_connections", None) or []) if profile else []
        deposit = pick_deposit_address(rows) if rows else None
    return {
        "swap_intent": normalize_swap_intent(swap_intent),
        "quick_actions": list(quick_actions or []),
        "deposit_card": deposit,
    }

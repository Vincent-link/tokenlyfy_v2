"""Deterministic wallet cost basis and PnL analytics for the portfolio UI.

This is intentionally not a tax engine.  It uses weighted-average cost and only
claims USD cost basis when a swap has a stablecoin leg.  Transfers and assets
that pre-date the synced history remain explicitly unknown instead of receiving
an invented cost.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List


SOL_MINT = "So11111111111111111111111111111111111111112"
STABLE_MINTS = {
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",  # USDC
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",  # USDT
}
STABLE_SYMBOLS = {"USDC", "USDT"}
EPSILON = Decimal("0.000000001")


def _d(value: Any) -> Decimal:
    try:
        return Decimal(str(value or "0"))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(0)


def _f(value: Decimal | None) -> float | None:
    return None if value is None else float(value)


def _mint_for_token(row: Dict[str, Any]) -> str:
    mint = str(row.get("mint") or "").strip()
    if mint:
        return mint
    if str(row.get("symbol") or "").upper() == "SOL" or row.get("kind") == "native":
        return SOL_MINT
    return ""


def _is_stable(mint: str, symbol: str = "") -> bool:
    return mint in STABLE_MINTS or symbol.upper() in STABLE_SYMBOLS


def _state(states: Dict[str, Dict[str, Any]], mint: str, symbol: str = "") -> Dict[str, Any]:
    if mint not in states:
        states[mint] = {
            "mint": mint,
            "symbol": symbol,
            "known_qty": Decimal(0),
            "unknown_qty": Decimal(0),
            "cost_usd": Decimal(0),
            "realized_pnl_usd": Decimal(0),
            "source_qty": {},
        }
    elif symbol and not states[mint].get("symbol"):
        states[mint]["symbol"] = symbol
    return states[mint]


def _add_source(state: Dict[str, Any], source: str, qty: Decimal) -> None:
    if qty <= 0:
        return
    source_qty = state["source_qty"]
    source_qty[source] = source_qty.get(source, Decimal(0)) + qty


def _remove_quantity(state: Dict[str, Any], qty: Decimal) -> tuple[Decimal, Decimal]:
    """Remove quantity proportionally; return (known_removed, cost_removed)."""
    qty = max(Decimal(0), qty)
    total = state["known_qty"] + state["unknown_qty"]
    if total <= EPSILON or qty <= 0:
        return Decimal(0), Decimal(0)
    remove = min(qty, total)
    known_removed = min(state["known_qty"], remove * state["known_qty"] / total)
    if remove >= total - EPSILON:
        known_removed = state["known_qty"]
    avg_cost = state["cost_usd"] / state["known_qty"] if state["known_qty"] > EPSILON else Decimal(0)
    cost_removed = min(state["cost_usd"], known_removed * avg_cost)
    state["known_qty"] -= known_removed
    state["unknown_qty"] -= remove - known_removed
    state["cost_usd"] -= cost_removed

    for source, source_amount in list(state["source_qty"].items()):
        left = source_amount * (total - remove) / total
        if left <= EPSILON:
            state["source_qty"].pop(source, None)
        else:
            state["source_qty"][source] = left
    return known_removed, cost_removed


def _activity_deltas(activity: Dict[str, Any]) -> List[Dict[str, Any]]:
    rows = activity.get("asset_deltas") or []
    return [row for row in rows if isinstance(row, dict) and str(row.get("mint") or "").strip()]


def calculate_portfolio_analytics(
    token_rows: Iterable[Dict[str, Any]],
    activities: Iterable[Dict[str, Any]],
) -> Dict[str, Any]:
    """Return weighted-average analytics reconciled to the current wallet snapshot."""
    current: Dict[str, Dict[str, Any]] = {}
    for row in token_rows:
        if not isinstance(row, dict):
            continue
        mint = _mint_for_token(row)
        if not mint:
            continue
        qty = max(Decimal(0), _d(row.get("amount_human")))
        usd = _d(row.get("usd_estimate")) if row.get("usd_estimate") not in (None, "") else None
        current[mint] = {
            **row,
            "mint": mint,
            "qty": qty,
            "usd": usd,
            "symbol": str(row.get("symbol") or ""),
        }

    activity_list = [row for row in activities if isinstance(row, dict)]
    activity_list.sort(key=lambda row: int(row.get("block_time") or 0))
    states: Dict[str, Dict[str, Any]] = {}

    for activity in activity_list:
        if activity.get("status") != "Success":
            continue
        deltas = _activity_deltas(activity)
        negative = sorted(
            [row for row in deltas if _d(row.get("amount")) < 0],
            key=lambda row: abs(_d(row.get("amount"))),
            reverse=True,
        )
        positive = sorted(
            [row for row in deltas if _d(row.get("amount")) > 0],
            key=lambda row: abs(_d(row.get("amount"))),
            reverse=True,
        )
        source = "noa_assisted" if activity.get("source") == "noa_assisted" else "external"

        if activity.get("type") == "Swap" and negative and positive:
            spent, received = negative[0], positive[0]
            spent_mint, got_mint = str(spent["mint"]), str(received["mint"])
            spent_symbol, got_symbol = str(spent.get("symbol") or ""), str(received.get("symbol") or "")
            spent_qty, got_qty = abs(_d(spent.get("amount"))), _d(received.get("amount"))
            spent_stable = _is_stable(spent_mint, spent_symbol)
            got_stable = _is_stable(got_mint, got_symbol)

            if spent_stable and not got_stable:
                target = _state(states, got_mint, got_symbol)
                target["known_qty"] += got_qty
                target["cost_usd"] += spent_qty
                _add_source(target, source, got_qty)
            elif got_stable and not spent_stable:
                source_state = _state(states, spent_mint, spent_symbol)
                known_removed, cost_removed = _remove_quantity(source_state, spent_qty)
                known_share = known_removed / spent_qty if spent_qty > EPSILON else Decimal(0)
                source_state["realized_pnl_usd"] += got_qty * known_share - cost_removed
            elif not spent_stable and not got_stable:
                source_state = _state(states, spent_mint, spent_symbol)
                known_removed, cost_removed = _remove_quantity(source_state, spent_qty)
                target = _state(states, got_mint, got_symbol)
                if known_removed > EPSILON and spent_qty > EPSILON:
                    known_got = got_qty * known_removed / spent_qty
                    target["known_qty"] += known_got
                    target["cost_usd"] += cost_removed
                    _add_source(target, source, known_got)
                unknown_got = got_qty - (got_qty * known_removed / spent_qty if spent_qty > EPSILON else 0)
                target["unknown_qty"] += max(Decimal(0), unknown_got)
                _add_source(target, source, max(Decimal(0), unknown_got))
            continue

        # Non-swap transfers never manufacture a cost basis.
        for row in negative:
            mint = str(row["mint"])
            _remove_quantity(_state(states, mint, str(row.get("symbol") or "")), abs(_d(row.get("amount"))))
        for row in positive:
            mint = str(row["mint"])
            target = _state(states, mint, str(row.get("symbol") or ""))
            qty = _d(row.get("amount"))
            target["unknown_qty"] += qty
            _add_source(target, "imported", qty)

    # The wallet snapshot is canonical.  History-window gaps become unknown basis.
    for mint, row in current.items():
        state = _state(states, mint, str(row.get("symbol") or ""))
        tracked = state["known_qty"] + state["unknown_qty"]
        target = row["qty"]
        if target > tracked + EPSILON:
            missing = target - tracked
            state["unknown_qty"] += missing
            _add_source(state, "imported", missing)
        elif tracked > target + EPSILON:
            _remove_quantity(state, tracked - target)

    tokens: List[Dict[str, Any]] = []
    total_realized = Decimal(0)
    total_unrealized = Decimal(0)
    known_value = Decimal(0)
    noa_value = Decimal(0)
    external_value = Decimal(0)

    for mint, row in current.items():
        state = _state(states, mint, row["symbol"])
        qty, usd = row["qty"], row["usd"]
        price = usd / qty if usd is not None and qty > EPSILON else None
        stable = _is_stable(mint, row["symbol"])
        known_qty, unknown_qty = state["known_qty"], state["unknown_qty"]
        avg_cost = state["cost_usd"] / known_qty if known_qty > EPSILON else None
        unrealized = None
        if not stable and price is not None and known_qty > EPSILON:
            unrealized = price * known_qty - state["cost_usd"]
            total_unrealized += unrealized
            known_value += price * known_qty
        total_realized += state["realized_pnl_usd"]

        active_sources = [key for key, value in state["source_qty"].items() if value > EPSILON]
        if len(active_sources) > 1:
            source = "mixed"
        elif active_sources:
            source = active_sources[0]
        else:
            source = "imported"
        if price is not None:
            noa_value += price * state["source_qty"].get("noa_assisted", Decimal(0))
            external_value += price * (
                state["source_qty"].get("external", Decimal(0))
                + state["source_qty"].get("imported", Decimal(0))
            )

        if stable:
            basis_status = "not_applicable"
        elif known_qty <= EPSILON:
            basis_status = "unknown"
        elif unknown_qty > EPSILON:
            basis_status = "partial"
        else:
            basis_status = "complete"
        pnl_percent = (
            unrealized / state["cost_usd"] * Decimal(100)
            if unrealized is not None and state["cost_usd"] > EPSILON
            else None
        )
        tokens.append(
            {
                "mint": mint,
                "symbol": row["symbol"],
                "source": source,
                "cost_basis_status": basis_status,
                "known_quantity": _f(known_qty),
                "unknown_quantity": _f(unknown_qty),
                "average_cost_usd": _f(avg_cost),
                "current_price_usd": _f(price),
                "cost_basis_usd": _f(state["cost_usd"]) if known_qty > EPSILON else None,
                "unrealized_pnl_usd": _f(unrealized),
                "realized_pnl_usd": _f(state["realized_pnl_usd"]),
                "pnl_percent": _f(pnl_percent),
            }
        )

    return {
        "method": "weighted_average",
        "history_transaction_count": len(activity_list),
        "history_complete": False,
        "disclaimer": "盈亏基于已同步链上记录；历史不足或外部转入资产的成本显示为未知，不构成税务报告。",
        "summary": {
            "realized_pnl_usd": _f(total_realized),
            "unrealized_pnl_usd": _f(total_unrealized),
            "known_cost_position_value_usd": _f(known_value),
            "noa_assisted_position_value_usd": _f(noa_value),
            "external_position_value_usd": _f(external_value),
        },
        "tokens": tokens,
    }

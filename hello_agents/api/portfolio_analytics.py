"""Deterministic wallet cost basis and PnL analytics for the portfolio UI.

This is intentionally not a tax engine.  It uses weighted-average cost and only
claims USD cost basis when a swap has a stablecoin leg.  Transfers and assets
that pre-date the synced history remain explicitly unknown instead of receiving
an invented cost.
"""

from __future__ import annotations

import math
import re
from decimal import Decimal, InvalidOperation
from typing import Any, Dict, Iterable, List


from hello_agents.api.i18n import t
from hello_agents.solana_trading.constants import SOL_MINT, USDC_MINT, USDT_MINT

STABLE_MINTS = {
    USDC_MINT,
    USDT_MINT,
}
EPSILON = Decimal("0.000000001")
LAMPORTS_PER_SOL = Decimal(1_000_000_000)
_THOUSANDS_GROUPED_RE = re.compile(r"^[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?$")


def _d(value: Any) -> Decimal:
    number = _finite_decimal(value)
    return number if number is not None else Decimal(0)


def _finite_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        raw = str(value).strip()
        if "," in raw and _THOUSANDS_GROUPED_RE.match(raw):
            raw = raw.replace(",", "")
        number = Decimal(raw)
        return number if number.is_finite() and math.isfinite(float(number)) else None
    except (InvalidOperation, TypeError, ValueError, OverflowError):
        return None


def _f(value: Decimal | None) -> float | None:
    number = _finite_decimal(value)
    return None if number is None else float(number)


def _mint_for_token(row: Dict[str, Any]) -> str:
    mint = str(row.get("mint") or "").strip()
    if mint:
        return mint
    if str(row.get("symbol") or "").upper() == "SOL" or row.get("kind") == "native":
        return SOL_MINT
    return ""


def _is_stable(mint: str, symbol: str = "") -> bool:
    # A token named USDC is not evidence of a dollar-denominated stablecoin leg.
    return mint in STABLE_MINTS


def _state(states: Dict[str, Dict[str, Any]], mint: str, symbol: str = "") -> Dict[str, Any]:
    if mint not in states:
        states[mint] = {
            "mint": mint,
            "symbol": symbol,
            "known_qty": Decimal(0),
            "unknown_qty": Decimal(0),
            "cost_usd": Decimal(0),
            "realized_pnl_usd": Decimal(0),
            "known_disposed_qty": Decimal(0),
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
    if total <= 0 or qty <= 0:
        return Decimal(0), Decimal(0)
    remove = min(qty, total)
    known_removed = min(state["known_qty"], remove * state["known_qty"] / total)
    if remove == total:
        known_removed = state["known_qty"]
    avg_cost = state["cost_usd"] / state["known_qty"] if state["known_qty"] > 0 else Decimal(0)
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
    return [row for row in rows if isinstance(row, dict) and str(row.get("mint") or "").strip()] if isinstance(rows, list) else []


def _wallet_fee_sol(activity: Dict[str, Any]) -> Decimal | None:
    """Only versioned wallet-specific RPC evidence establishes who paid."""
    version = activity.get("fee_evidence_version")
    amount = activity.get("wallet_fee_lamports")
    if type(version) is not int or version != 1 or type(amount) is not int or not 0 <= amount < 2**64:
        return None
    return Decimal(amount) / LAMPORTS_PER_SOL


def _activity_sol_price(activity: Dict[str, Any]) -> Decimal | None:
    historical = activity.get("historical_sol_price")
    if isinstance(historical, dict):
        price = _finite_decimal(historical.get("usd"))
        source = historical.get("source")
        timestamp = historical.get("block_time")
        if (
            price is not None and price > 0 and math.isfinite(float(price))
            and isinstance(source, str) and source.strip()
            and type(timestamp) is int and timestamp == activity.get("block_time")
        ):
            return price
    if activity.get("status") != "Success" or activity.get("type") != "Swap":
        return None
    amounts: Dict[str, Decimal] = {}
    for row in _activity_deltas(activity):
        amount = _finite_decimal(row.get("amount"))
        if amount is None:
            return None
        mint = str(row["mint"])
        amounts[mint] = amounts.get(mint, Decimal(0)) + amount
    amounts = {mint: amount for mint, amount in amounts.items() if amount != 0}
    stable = next((mint for mint in amounts if mint in STABLE_MINTS), None)
    if len(amounts) != 2 or SOL_MINT not in amounts or stable is None:
        return None
    sol, usd = amounts[SOL_MINT], amounts[stable]
    if sol * usd >= 0:
        return None
    price = abs(usd / sol)
    return price if math.isfinite(float(price)) else None


def _unique_activities(activities: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """A signature pays one fee; prefer an enriched version of a duplicate."""
    rows: List[Dict[str, Any]] = []
    indexes: Dict[str, int] = {}

    def quality(row: Dict[str, Any]) -> tuple[bool, int]:
        return _wallet_fee_sol(row) is not None, len(_activity_deltas(row))

    for row in activities:
        if not isinstance(row, dict):
            continue
        signature = str(row.get("signature") or row.get("id") or "").strip()
        if signature and signature in indexes:
            index = indexes[signature]
            if quality(row) > quality(rows[index]):
                rows[index] = row
        else:
            if signature:
                indexes[signature] = len(rows)
            rows.append(row)
    rows.sort(key=lambda row: _d(row.get("block_time")))
    return rows


def _transfer_quantity(
    src: Dict[str, Any], dst: Dict[str, Any], qty: Decimal
) -> Decimal:
    """Move up to qty proportionally between buckets without counting a disposal."""
    qty = max(Decimal(0), qty)
    total = src["known_qty"] + src["unknown_qty"]
    if total <= 0 or qty <= 0:
        return Decimal(0)
    move = min(qty, total)
    known_moved = src["known_qty"] if move == total else min(src["known_qty"], move * src["known_qty"] / total)
    unknown_moved = move - known_moved
    avg_cost = src["cost_usd"] / src["known_qty"] if src["known_qty"] > 0 else Decimal(0)
    cost_moved = src["cost_usd"] if known_moved == src["known_qty"] else min(src["cost_usd"], known_moved * avg_cost)
    src["known_qty"] -= known_moved
    src["unknown_qty"] -= unknown_moved
    src["cost_usd"] -= cost_moved
    dst["known_qty"] += known_moved
    dst["unknown_qty"] += unknown_moved
    dst["cost_usd"] += cost_moved
    for source, source_amount in list(src["source_qty"].items()):
        moved_src = source_amount * move / total
        left = source_amount - moved_src
        if left <= EPSILON:
            src["source_qty"].pop(source, None)
        else:
            src["source_qty"][source] = left
        _add_source(dst, source, moved_src)
    return move


def _apply_asset_activity(
    states: Dict[str, Dict[str, Any]],
    activity: Dict[str, Any],
    *,
    staked_sol: Dict[str, Any] | None = None,
) -> bool:
    """Apply successful asset changes and report whether their basis is known."""
    if activity.get("status") != "Success":
        return True
    deltas = _activity_deltas(activity)
    complete = all(_finite_decimal(row.get("amount")) is not None for row in deltas)
    negative = sorted([row for row in deltas if _d(row.get("amount")) < 0],
                      key=lambda row: abs(_d(row.get("amount"))), reverse=True)
    positive = sorted([row for row in deltas if _d(row.get("amount")) > 0],
                      key=lambda row: abs(_d(row.get("amount"))), reverse=True)
    source = "noa_assisted" if activity.get("source") == "noa_assisted" else "external"
    if activity.get("type") == "Swap":
        if not negative or not positive:
            return False
        # The existing weighted-cost model covers a single input/output pair.
        # Do not claim complete net PnL for an unaccounted multi-leg transaction.
        complete = complete and len(negative) == len(positive) == 1
        spent, received = negative[0], positive[0]
        spent_mint, got_mint = str(spent["mint"]), str(received["mint"])
        spent_symbol, got_symbol = str(spent.get("symbol") or ""), str(received.get("symbol") or "")
        spent_qty, got_qty = abs(_d(spent.get("amount"))), _d(received.get("amount"))
        spent_stable, got_stable = _is_stable(spent_mint), _is_stable(got_mint)
        if spent_stable and not got_stable:
            target = _state(states, got_mint, got_symbol)
            target["known_qty"] += got_qty
            target["cost_usd"] += spent_qty
            _add_source(target, source, got_qty)
        elif got_stable and not spent_stable:
            state = _state(states, spent_mint, spent_symbol)
            known_removed, cost_removed = _remove_quantity(state, spent_qty)
            state["known_disposed_qty"] += known_removed
            state["realized_pnl_usd"] += got_qty * known_removed / spent_qty - cost_removed
            complete = complete and known_removed == spent_qty
        elif not spent_stable and not got_stable:
            state = _state(states, spent_mint, spent_symbol)
            known_removed, cost_removed = _remove_quantity(state, spent_qty)
            target = _state(states, got_mint, got_symbol)
            known_got = got_qty * known_removed / spent_qty
            target["known_qty"] += known_got
            target["cost_usd"] += cost_removed
            target["unknown_qty"] += got_qty - known_got
            _add_source(target, source, got_qty)
            complete = complete and known_removed == spent_qty
        elif spent_qty != got_qty:
            complete = False
        return complete
    is_stake = activity.get("type") == "Stake" and staked_sol is not None
    for row in negative:
        mint = str(row["mint"])
        state = _state(states, mint, str(row.get("symbol") or ""))
        qty = abs(_d(row.get("amount")))
        if is_stake and mint == SOL_MINT and staked_sol is not None:
            _transfer_quantity(state, staked_sol, qty)
        else:
            _remove_quantity(state, qty)
    for row in positive:
        mint = str(row["mint"])
        target = _state(states, mint, str(row.get("symbol") or ""))
        qty = _d(row.get("amount"))
        if is_stake and mint == SOL_MINT and staked_sol is not None:
            restored = _transfer_quantity(staked_sol, target, qty)
            qty = max(Decimal(0), qty - restored)
            if qty <= EPSILON:
                continue
        record = (activity.get("cost_basis_overrides") or {}).get(mint) or {}
        manual_cost = _finite_decimal(record.get("cost_usd"))
        if manual_cost is not None and manual_cost >= 0:
            target["known_qty"] += qty
            target["cost_usd"] += manual_cost
        else:
            target["unknown_qty"] += qty
        _add_source(target, "imported", qty)
    return complete


PORTFOLIO_FOLD_SCHEMA_VERSION = 1


def _serialize_decimal_map(values: Dict[str, Any]) -> Dict[str, str]:
    return {str(key): str(val) for key, val in values.items()}


def _deserialize_decimal_map(raw: Any) -> Dict[str, Decimal]:
    if not isinstance(raw, dict):
        return {}
    return {str(key): Decimal(str(val)) for key, val in raw.items()}


def _copy_state_bucket(bucket: Dict[str, Any]) -> Dict[str, Any]:
    return {
        **bucket,
        "source_qty": dict(bucket.get("source_qty") or {}),
    }


def serialize_portfolio_fold(fold: Dict[str, Any]) -> Dict[str, Any]:
    """Serialize Decimal-heavy ledger fold state into lossless JSON-safe primitives."""
    serialized_states: Dict[str, Dict[str, Any]] = {}
    for mint, bucket in (fold.get("states") or {}).items():
        serialized_states[str(mint)] = {
            "mint": str(bucket.get("mint") or mint),
            "symbol": str(bucket.get("symbol") or ""),
            "known_qty": str(bucket["known_qty"]),
            "unknown_qty": str(bucket["unknown_qty"]),
            "cost_usd": str(bucket["cost_usd"]),
            "realized_pnl_usd": str(bucket["realized_pnl_usd"]),
            "known_disposed_qty": str(bucket["known_disposed_qty"]),
            "source_qty": _serialize_decimal_map(bucket.get("source_qty") or {}),
        }
    staked = fold.get("staked_sol") or {}
    return {
        "states": serialized_states,
        "staked_sol": {
            "known_qty": str(staked.get("known_qty", Decimal(0))),
            "unknown_qty": str(staked.get("unknown_qty", Decimal(0))),
            "cost_usd": str(staked.get("cost_usd", Decimal(0))),
            "source_qty": _serialize_decimal_map(staked.get("source_qty") or {}),
        },
        "pnl_complete": bool(fold.get("pnl_complete", True)),
        "paid_sol": str(fold.get("paid_sol", Decimal(0))),
        "priced_usd": str(fold.get("priced_usd", Decimal(0))),
        "fee_disposal_pnl": str(fold.get("fee_disposal_pnl", Decimal(0))),
        "known_fee_cost": str(fold.get("known_fee_cost", Decimal(0))),
        "estimated_price_count": int(fold.get("estimated_price_count") or 0),
        "unknown_fees": int(fold.get("unknown_fees") or 0),
        "unpriced_fees": int(fold.get("unpriced_fees") or 0),
        "unknown_fee_basis": int(fold.get("unknown_fee_basis") or 0),
        "paid_count": int(fold.get("paid_count") or 0),
        "verified_fee_count": int(fold.get("verified_fee_count") or 0),
        "history_transaction_count": int(fold.get("history_transaction_count") or 0),
    }


def deserialize_portfolio_fold(raw: Dict[str, Any]) -> Dict[str, Any]:
    """Restore a serialized ledger fold state with exact Decimal quantities."""
    states: Dict[str, Dict[str, Any]] = {}
    for mint, bucket in (raw.get("states") or {}).items():
        if not isinstance(bucket, dict):
            continue
        states[str(mint)] = {
            "mint": str(bucket.get("mint") or mint),
            "symbol": str(bucket.get("symbol") or ""),
            "known_qty": Decimal(str(bucket.get("known_qty", "0"))),
            "unknown_qty": Decimal(str(bucket.get("unknown_qty", "0"))),
            "cost_usd": Decimal(str(bucket.get("cost_usd", "0"))),
            "realized_pnl_usd": Decimal(str(bucket.get("realized_pnl_usd", "0"))),
            "known_disposed_qty": Decimal(str(bucket.get("known_disposed_qty", "0"))),
            "source_qty": _deserialize_decimal_map(bucket.get("source_qty")),
        }
    staked_raw = raw.get("staked_sol") or {}
    return {
        "states": states,
        "staked_sol": {
            "known_qty": Decimal(str(staked_raw.get("known_qty", "0"))),
            "unknown_qty": Decimal(str(staked_raw.get("unknown_qty", "0"))),
            "cost_usd": Decimal(str(staked_raw.get("cost_usd", "0"))),
            "source_qty": _deserialize_decimal_map(staked_raw.get("source_qty")),
        },
        "pnl_complete": bool(raw.get("pnl_complete", True)),
        "paid_sol": Decimal(str(raw.get("paid_sol", "0"))),
        "priced_usd": Decimal(str(raw.get("priced_usd", "0"))),
        "fee_disposal_pnl": Decimal(str(raw.get("fee_disposal_pnl", "0"))),
        "known_fee_cost": Decimal(str(raw.get("known_fee_cost", "0"))),
        "estimated_price_count": int(raw.get("estimated_price_count") or 0),
        "unknown_fees": int(raw.get("unknown_fees") or 0),
        "unpriced_fees": int(raw.get("unpriced_fees") or 0),
        "unknown_fee_basis": int(raw.get("unknown_fee_basis") or 0),
        "paid_count": int(raw.get("paid_count") or 0),
        "verified_fee_count": int(raw.get("verified_fee_count") or 0),
        "history_transaction_count": int(raw.get("history_transaction_count") or 0),
    }


def fold_portfolio_activities(activities: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """Fold deduplicated activity rows into reusable cost-basis and fee state."""
    activity_list = _unique_activities(activities)
    states: Dict[str, Dict[str, Any]] = {}
    staked_sol: Dict[str, Any] = {
        "known_qty": Decimal(0),
        "unknown_qty": Decimal(0),
        "cost_usd": Decimal(0),
        "source_qty": {},
    }
    pnl_complete = True
    paid_sol = Decimal(0)
    priced_usd = Decimal(0)
    fee_disposal_pnl = Decimal(0)
    known_fee_cost = Decimal(0)
    estimated_price_count = 0
    unknown_fees = unpriced_fees = unknown_fee_basis = paid_count = verified_fee_count = 0
    for activity in activity_list:
        pnl_complete = _apply_asset_activity(states, activity, staked_sol=staked_sol) and pnl_complete
        fee_sol = _wallet_fee_sol(activity)
        if fee_sol is None:
            unknown_fees += 1
            continue
        verified_fee_count += 1
        if fee_sol == 0:
            continue
        paid_count += 1
        paid_sol += fee_sol
        # Version 1 asset deltas exclude this wallet's network fee. Apply it
        # exactly once, after swap/transfer changes, including failed tx fees.
        sol_state = _state(states, SOL_MINT, "SOL")
        known_removed, cost_removed = _remove_quantity(sol_state, fee_sol)
        known_fee_cost += cost_removed
        if known_removed < fee_sol:
            unknown_fee_basis += 1
        price = _activity_sol_price(activity)
        new_priced_usd = priced_usd + fee_sol * price if price is not None else None
        new_disposal_pnl = fee_disposal_pnl + known_removed * price - cost_removed if price is not None else None
        if (
            price is None
            or new_priced_usd is None
            or new_disposal_pnl is None
            or _f(new_priced_usd) is None
            or _f(new_disposal_pnl) is None
        ):
            unpriced_fees += 1
        else:
            priced_usd = new_priced_usd
            if (activity.get("historical_sol_price") or {}).get("estimated"):
                estimated_price_count += 1
            # Fee SOL has its own cost basis. This offset prevents subtracting
            # the appreciated part twice when the USD expense is deducted.
            fee_disposal_pnl = new_disposal_pnl
    return {
        "states": states,
        "staked_sol": staked_sol,
        "pnl_complete": pnl_complete,
        "paid_sol": paid_sol,
        "priced_usd": priced_usd,
        "fee_disposal_pnl": fee_disposal_pnl,
        "known_fee_cost": known_fee_cost,
        "estimated_price_count": estimated_price_count,
        "unknown_fees": unknown_fees,
        "unpriced_fees": unpriced_fees,
        "unknown_fee_basis": unknown_fee_basis,
        "paid_count": paid_count,
        "verified_fee_count": verified_fee_count,
        "history_transaction_count": len(activity_list),
    }


def finalize_portfolio_analytics(
    token_rows: Iterable[Dict[str, Any]],
    fold: Dict[str, Any],
) -> Dict[str, Any]:
    """Reconcile a folded ledger state against current wallet token holdings."""
    current: Dict[str, Dict[str, Any]] = {}
    pnl_complete = bool(fold.get("pnl_complete", True))
    for row in token_rows:
        if not isinstance(row, dict):
            continue
        mint = _mint_for_token(row)
        if not mint:
            continue
        raw_qty = _finite_decimal(row.get("amount_human"))
        qty = max(Decimal(0), raw_qty or Decimal(0))
        if raw_qty is None or raw_qty < 0:
            pnl_complete = False
        usd = _finite_decimal(row.get("usd_estimate"))
        if usd is not None and usd < 0:
            usd = None
        current[mint] = {
            **row,
            "mint": mint,
            "qty": qty,
            "usd": usd,
            "symbol": str(row.get("symbol") or ""),
        }

    states: Dict[str, Dict[str, Any]] = {
        str(mint): _copy_state_bucket(bucket)
        for mint, bucket in (fold.get("states") or {}).items()
    }
    paid_sol: Decimal = fold["paid_sol"]
    priced_usd: Decimal = fold["priced_usd"]
    fee_disposal_pnl: Decimal = fold["fee_disposal_pnl"]
    known_fee_cost: Decimal = fold["known_fee_cost"]
    estimated_price_count = int(fold["estimated_price_count"])
    unknown_fees = int(fold["unknown_fees"])
    unpriced_fees = int(fold["unpriced_fees"])
    unknown_fee_basis = int(fold["unknown_fee_basis"])
    paid_count = int(fold["paid_count"])
    verified_fee_count = int(fold["verified_fee_count"])
    history_transaction_count = int(fold["history_transaction_count"])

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
            pnl_complete = False
            _remove_quantity(state, tracked - target)
    if any(
        mint not in current and state["known_qty"] + state["unknown_qty"] > EPSILON
        for mint, state in states.items() if not _is_stable(mint)
    ):
        pnl_complete = False

    tokens: List[Dict[str, Any]] = []
    # Realized gains belong to the activity ledger, including mints that are
    # absent from the current wallet after a full disposal.
    total_realized = sum((state["realized_pnl_usd"] for state in states.values()), Decimal(0))
    closed_positions = [
        {
            "mint": mint,
            "symbol": state["symbol"],
            "realized_pnl_usd": _f(state["realized_pnl_usd"]),
        }
        for mint, state in states.items()
        if not _is_stable(mint, state["symbol"])
        and state["known_disposed_qty"] > 0
        and state["known_qty"] + state["unknown_qty"] <= EPSILON
        and (mint not in current or current[mint]["qty"] <= EPSILON)
    ]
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
        if not stable and qty > EPSILON and (unknown_qty > EPSILON or price is None):
            pnl_complete = False
        avg_cost = state["cost_usd"] / known_qty if known_qty > EPSILON else None
        unrealized = None
        if not stable and price is not None and known_qty > EPSILON:
            unrealized = price * known_qty - state["cost_usd"]
            total_unrealized += unrealized
            known_value += price * known_qty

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

    fees_complete = unknown_fees == unpriced_fees == unknown_fee_basis == 0
    total_fees_usd = priced_usd if unknown_fees == unpriced_fees == 0 else None
    raw_net_pnl = total_realized + total_unrealized + fee_disposal_pnl - priced_usd
    net_complete = fees_complete and pnl_complete and _f(raw_net_pnl) is not None
    has_known_pnl = any(state["known_qty"] > EPSILON or state["known_disposed_qty"] > EPSILON for state in states.values())
    net_status = "complete" if net_complete else ("partial" if has_known_pnl or verified_fee_count else "unknown")
    net_pnl = raw_net_pnl if net_complete else None
    # For the known-cost portion, fee disposal gains and the fee expense
    # cancel to the removed SOL cost. This remains calculable when other
    # assets or the unknown-cost portion of fee SOL have no acquisition data.
    known_net = total_realized + total_unrealized - known_fee_cost
    return {
        "method": "weighted_average",
        "history_transaction_count": history_transaction_count,
        "history_complete": False,
        "disclaimer": t("portfolio.disclaimer"),
        "summary": {
            "realized_pnl_usd": _f(total_realized),
            "unrealized_pnl_usd": _f(total_unrealized),
            "known_cost_position_value_usd": _f(known_value),
            "noa_assisted_position_value_usd": _f(noa_value),
            "external_position_value_usd": _f(external_value),
            "net_pnl_usd": _f(net_pnl),
            "net_pnl_status": net_status,
            "known_net_pnl_usd": _f(known_net) if has_known_pnl else None,
        },
        "fees": {
            "paid_sol": _f(paid_sol),
            "priced_usd": _f(priced_usd),
            "total_usd": _f(total_fees_usd),
            "unknown_count": unknown_fees,
            "unpriced_count": unpriced_fees,
            "unknown_basis_count": unknown_fee_basis,
            "paid_count": paid_count,
            "disposal_pnl_usd": _f(fee_disposal_pnl),
            "known_cost_usd": _f(known_fee_cost),
            "estimated_price_count": estimated_price_count,
            "coverage": "complete" if fees_complete else ("partial" if verified_fee_count else "unknown"),
        },
        "tokens": tokens,
        "closed_positions": closed_positions,
    }


def calculate_portfolio_analytics(
    token_rows: Iterable[Dict[str, Any]],
    activities: Iterable[Dict[str, Any]],
) -> Dict[str, Any]:
    """Return weighted-average analytics reconciled to the current wallet snapshot."""
    return finalize_portfolio_analytics(
        token_rows,
        fold_portfolio_activities(activities),
    )

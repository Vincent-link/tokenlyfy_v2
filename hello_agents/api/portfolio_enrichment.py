"""Bounded historical price repair and explicit, wallet-scoped cost evidence."""
from __future__ import annotations

import json
import math
import os
import time
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from hello_agents.infrastructure.http_client import http_get

from .portfolio_analytics import _activity_sol_price, _wallet_fee_sol
from .trading_storage import TradingStorage

PRICE_SOURCE = "defillama:coingecko:solana"
MAX_PRICE_DISTANCE_SECONDS = 1800
MISSING_PRICE_RETRY_SECONDS = 3600


def _timestamps(activities: list[dict]) -> list[int]:
    return list(dict.fromkeys(
        row['block_time'] for row in activities
        if type(row.get('block_time')) is int and row['block_time'] > 0
        and (_wallet_fee_sol(row) or 0) > 0 and _activity_sol_price(row) is None
    ))


def sync_historical_sol_prices(storage: TradingStorage, activities: list[dict], *,
                               timeout: float = 5, limit: int = 24) -> None:
    if os.getenv('PORTFOLIO_HISTORICAL_PRICES_ENABLED', '1') != '1':
        return
    timestamps = _timestamps(activities)
    cached = storage.get_historical_sol_prices(timestamps)
    now = int(time.time())
    pending = [ts for ts in timestamps if ts not in cached or (
        cached[ts]['evidence'] is None and now - cached[ts]['checked_at'] >= MISSING_PRICE_RETRY_SECONDS
    )][:max(1, min(limit, 50))]
    if not pending:
        return
    points: list[dict] = []
    try:
        response = http_get(
            'https://coins.llama.fi/batchHistorical',
            params={'coins': json.dumps({'coingecko:solana': pending}), 'searchWidth': '30m'},
            timeout=max(0.2, min(timeout, 8)),
        )
        response.raise_for_status()
        points = response.json().get('coins', {}).get('coingecko:solana', {}).get('prices', [])
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        pass
    valid = []
    for point in points if isinstance(points, list) else []:
        if not isinstance(point, dict):
            continue
        price, timestamp, confidence = point.get('price'), point.get('timestamp'), point.get('confidence')
        if (type(price) in (int, float) and math.isfinite(price) and 0 < price < 1_000_000
                and type(timestamp) is int and type(confidence) in (int, float)
                and math.isfinite(confidence) and confidence >= 0.9):
            valid.append(point)
    prices = {}
    for ts in pending:
        point = min(valid, key=lambda p: abs(p['timestamp'] - ts), default=None)
        prices[ts] = None
        if point and abs(point['timestamp'] - ts) <= MAX_PRICE_DISTANCE_SECONDS:
            prices[ts] = {
                'usd': point['price'], 'source': PRICE_SOURCE, 'block_time': ts,
                'price_timestamp': point['timestamp'], 'confidence': point['confidence'],
                'estimated': point['timestamp'] != ts,
            }
    # Cache misses too: an absent market price must not cause endless requests.
    storage.save_historical_sol_prices(prices, checked_at=now)


def attach_portfolio_evidence(storage: TradingStorage, activities: list[dict],
                              user_id: str, address: str) -> dict[str, Any]:
    timestamps = _timestamps(activities)
    cached = storage.get_historical_sol_prices(timestamps)
    basis = {(r['signature'], r['mint']): r for r in storage.list_wallet_cost_basis(user_id, address)}
    pending_prices = unavailable_prices = 0
    now = int(time.time())
    for ts in timestamps:
        row = cached.get(ts)
        if row and row['evidence']:
            continue
        if row and now - row['checked_at'] < MISSING_PRICE_RETRY_SECONDS:
            unavailable_prices += 1
        else:
            pending_prices += 1
    for activity in activities:
        cached_row = cached.get(activity.get('block_time'))
        if cached_row and cached_row['evidence']:
            activity['historical_sol_price'] = cached_row['evidence']
        # This metadata is supplied exclusively by server storage, never RPC.
        activity['cost_basis_overrides'] = {
            mint: record for (signature, mint), record in basis.items()
            if signature == activity.get('signature')
        }
    return {
        'pending_fee_count': sum(_wallet_fee_sol(row) is None for row in activities),
        'pending_price_count': pending_prices,
        'unavailable_price_count': unavailable_prices,
        'price_source': PRICE_SOURCE,
        'manual_cost_count': len(basis),
    }


def cost_basis_candidates(activities: list[dict], records: list[dict]) -> list[dict]:
    saved = {(r['signature'], r['mint']): r for r in records}
    result = []
    for activity in activities:
        if activity.get('status') != 'Success' or activity.get('type') == 'Swap':
            continue
        for delta in activity.get('asset_deltas') or []:
            try:
                amount = Decimal(str(delta.get('amount')))
            except (InvalidOperation, TypeError, ValueError):
                continue
            if not amount.is_finite() or amount <= 0:
                continue
            signature, mint = activity.get('signature'), delta.get('mint')
            if not signature or not mint:
                continue
            record = saved.get((signature, mint)) or {}
            result.append({
                'signature': signature, 'mint': mint, 'symbol': delta.get('symbol') or mint,
                'quantity': format(amount, 'f'), 'time': activity.get('time'),
                'cost_usd': record.get('cost_usd'), 'note': record.get('note', ''),
            })
    return result

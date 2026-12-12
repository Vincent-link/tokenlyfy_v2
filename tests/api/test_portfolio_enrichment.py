import json

import pytest
import requests

from hello_agents.api.portfolio_enrichment import (
    attach_portfolio_evidence, cost_basis_candidates, sync_historical_sol_prices,
)
from hello_agents.api.portfolio_analytics import SOL_MINT, calculate_portfolio_analytics
from hello_agents.api.trading_storage import TradingStorage


def fee_row(ts=1700000000):
    return {'signature': str(ts), 'block_time': ts, 'fee_evidence_version': 1,
            'wallet_fee_lamports': 10000, 'status': 'Failed', 'asset_deltas': []}


@pytest.fixture
def storage(tmp_path):
    return TradingStorage(str(tmp_path / 'prices.db'), migrate_json=False)


def mock_prices(monkeypatch, points):
    calls = []
    class Response:
        def raise_for_status(self): pass
        def json(self): return {'coins': {'coingecko:solana': {'prices': points}}}
    def get(url, **kwargs):
        calls.append((url, kwargs))
        return Response()
    monkeypatch.setenv('PORTFOLIO_HISTORICAL_PRICES_ENABLED', '1')
    monkeypatch.setattr('hello_agents.api.portfolio_enrichment.requests.get', get)
    return calls


def test_price_batch_persists_timestamp_provenance_and_reuses_cache(storage, monkeypatch):
    ts = 1700000000
    calls = mock_prices(monkeypatch, [{'timestamp': ts - 20, 'price': 150, 'confidence': .99}])
    rows = [fee_row(ts), fee_row(ts + 60)]
    sync_historical_sol_prices(storage, rows)
    sync_historical_sol_prices(storage, rows)
    assert len(calls) == 1
    assert json.loads(calls[0][1]['params']['coins']) == {'coingecko:solana': [ts, ts + 60]}
    summary = attach_portfolio_evidence(storage, rows, 'a', 'wallet-a')
    assert summary['pending_price_count'] == 0
    assert rows[0]['historical_sol_price']['block_time'] == ts
    assert rows[0]['historical_sol_price']['price_timestamp'] == ts - 20
    assert rows[0]['historical_sol_price']['estimated'] is True
    fees = calculate_portfolio_analytics([], rows)['fees']
    assert fees['unpriced_count'] == 0
    assert fees['total_usd'] == pytest.approx(.003)


@pytest.mark.parametrize('point', [
    {'timestamp': 1700000000 - 1801, 'price': 150, 'confidence': .99},
    {'timestamp': 1700000000, 'price': float('nan'), 'confidence': .99},
    {'timestamp': 1700000000, 'price': 150, 'confidence': .2},
    {'timestamp': 1700000000, 'price': -1, 'confidence': .99},
    {'timestamp': 1700000000, 'price': 150},
])
def test_unreliable_quotes_stay_unknown_without_repeated_requests(storage, monkeypatch, point):
    calls = mock_prices(monkeypatch, [point])
    rows = [fee_row()]
    sync_historical_sol_prices(storage, rows)
    sync_historical_sol_prices(storage, rows)
    assert len(calls) == 1
    status = attach_portfolio_evidence(storage, rows, 'a', 'wallet-a')
    assert status['unavailable_price_count'] == 1
    assert status['pending_price_count'] == 0
    assert 'historical_sol_price' not in rows[0]


def test_network_failure_preserves_other_analytics(storage, monkeypatch):
    monkeypatch.setenv('PORTFOLIO_HISTORICAL_PRICES_ENABLED', '1')
    def fail(*a, **kw): raise requests.Timeout()
    monkeypatch.setattr('hello_agents.api.portfolio_enrichment.requests.get', fail)
    sync_historical_sol_prices(storage, [fee_row()])
    assert storage.get_historical_sol_prices([1700000000])[1700000000]['evidence'] is None


def test_manual_cost_is_wallet_scoped_reversible_and_never_taken_from_market_price(storage):
    row = {**fee_row(), 'signature': 'deposit', 'status': 'Success', 'type': 'Send',
           'wallet_fee_lamports': 0, 'asset_deltas': [{'mint': SOL_MINT, 'symbol': 'SOL', 'amount': '1'}]}
    snapshot = [{'mint': SOL_MINT, 'symbol': 'SOL', 'amount_human': '1', 'usd_estimate': '200'}]
    storage.save_wallet_cost_basis('a', 'wallet-a', 'deposit', SOL_MINT, '100', 'original purchase')
    attach_portfolio_evidence(storage, [row], 'b', 'wallet-b')
    assert calculate_portfolio_analytics(snapshot, [row])['tokens'][0]['cost_basis_status'] == 'unknown'
    attach_portfolio_evidence(storage, [row], 'a', 'wallet-a')
    assert calculate_portfolio_analytics(snapshot, [row])['summary']['net_pnl_usd'] == 100
    storage.save_wallet_cost_basis('a', 'wallet-a', 'deposit', SOL_MINT, None)
    attach_portfolio_evidence(storage, [row], 'a', 'wallet-a')
    assert calculate_portfolio_analytics(snapshot, [row])['summary']['known_net_pnl_usd'] is None


def test_known_net_keeps_unknown_airdrops_separate_and_deducts_fee_cost_once():
    deposit = {**fee_row(1), 'status': 'Success', 'type': 'Send', 'wallet_fee_lamports': 0,
               'asset_deltas': [{'mint': SOL_MINT, 'symbol': 'SOL', 'amount': '1'}],
               'cost_basis_overrides': {SOL_MINT: {'cost_usd': '100'}}}
    fee = {**fee_row(2), 'wallet_fee_lamports': 100000000}
    snapshot = [{'mint': SOL_MINT, 'symbol': 'SOL', 'amount_human': '.9', 'usd_estimate': '180'},
                {'mint': 'unknown', 'symbol': 'AIRDROP', 'amount_human': '99', 'usd_estimate': None}]
    result = calculate_portfolio_analytics(snapshot, [deposit, fee])
    assert result['summary']['net_pnl_usd'] is None
    assert result['summary']['known_net_pnl_usd'] == 80
    assert result['fees']['known_cost_usd'] == 10
    assert result['fees']['unpriced_count'] == 1


def test_cost_candidates_only_include_successful_incoming_non_swaps():
    row = {'signature': 's', 'type': 'Send', 'status': 'Success',
           'asset_deltas': [{'mint': 'a', 'amount': '2'}, {'mint': 'b', 'amount': '-1'}]}
    candidates = cost_basis_candidates([row, {**row, 'type': 'Swap'}, {**row, 'status': 'Failed'}], [])
    assert len(candidates) == 1
    assert candidates[0]['mint'] == 'a'

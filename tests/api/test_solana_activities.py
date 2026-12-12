from threading import Event, Lock
from time import monotonic

import pytest

from hello_agents.api.solana_activities import enrich_solana_activity_rows, fetch_solana_activities


ADDRESS = "Ezyvc33YNxnoqT4d3oXAg9JexrxpN1uHZGww3zmN9az5"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"
CATE = "Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump"
JUPITER = "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4"
SOL = "So11111111111111111111111111111111111111112"
SPONSOR = "11111111111111111111111111111111"


def _fetch_transaction_activity(tx, *, signature_error=None, enrich_limit=1):
    def rpc(method, _params):
        if method == "getSignaturesForAddress":
            return [{"signature": "fee-evidence-test", "err": signature_error, "blockTime": 1_700_000_000}]
        assert enrich_limit != 0, "disabled enrichment should not fetch a transaction"
        return tx

    return fetch_solana_activities(ADDRESS, rpc=rpc, limit=1, enrich_limit=enrich_limit)[0]


@pytest.mark.parametrize(("post_balance", "asset_amount"), [
    (1_099_995_000, "0.1"),  # Net SOL received after paying the fee.
    (899_995_000, "-0.1"),  # SOL spent plus the same fee.
    (1_000_000_000, "0.000005"),  # Receipt exactly offsets the fee.
])
def test_wallet_paid_fee_is_separate_from_both_sides_of_sol_movement(post_balance, asset_amount):
    row = _fetch_transaction_activity({
        "transaction": {"message": {"accountKeys": [{"pubkey": ADDRESS}, JUPITER]}},
        "meta": {"err": None, "fee": 5_000, "preBalances": [1_000_000_000, 0],
                 "postBalances": [post_balance, 0]},
    })
    assert row["asset_deltas"] == [{"mint": SOL, "symbol": "SOL", "amount": asset_amount}]
    assert row["fee_lamports"] == 5_000
    assert row["wallet_fee_lamports"] == 5_000
    assert row["fee_payer"] == ADDRESS
    assert row["fee_evidence_version"] == 1


def test_sponsored_transaction_fee_is_not_charged_to_wallet_or_added_to_income():
    row = _fetch_transaction_activity({
        "transaction": {"message": {"accountKeys": [SPONSOR, ADDRESS, JUPITER]}},
        "meta": {"err": None, "fee": 5_000, "preBalances": [10_000, 1_000_000_000, 0],
                 "postBalances": [5_000, 1_100_000_000, 0]},
    })
    assert row["asset_deltas"] == [{"mint": SOL, "symbol": "SOL", "amount": "0.1"}]
    assert row["fee_lamports"] == 5_000
    assert row["wallet_fee_lamports"] == 0
    assert row["fee_payer"] == SPONSOR
    assert row["fee_evidence_version"] == 1


@pytest.mark.parametrize("signature_error", [None, {"InstructionError": [0, "failed"]}])
def test_failed_transaction_keeps_paid_fee_without_counting_it_as_asset_sale(signature_error):
    row = _fetch_transaction_activity({
        "transaction": {"message": {"accountKeys": [ADDRESS]}},
        "meta": {"err": {"InstructionError": [0, "failed"]}, "fee": 12_345,
                 "preBalances": [1_000_000_000], "postBalances": [999_987_655]},
    }, signature_error=signature_error)
    assert row["status"] == "Failed"
    assert row["type"] == "Failed"
    assert row["err"] is True
    assert row["asset_deltas"] == []
    assert row["fee_lamports"] == 12_345
    assert row["wallet_fee_lamports"] == 12_345
    assert row["fee_evidence_version"] == 1


@pytest.mark.parametrize("raw_fee", [None, True, -1, 5_000.5, "5000", 2**64])
@pytest.mark.parametrize("payer", [ADDRESS, SPONSOR])
def test_invalid_fee_stays_unknown_including_sponsored_transactions(raw_fee, payer):
    row = _fetch_transaction_activity({
        "transaction": {"message": {"accountKeys": [payer]}},
        "meta": {"err": None, "fee": raw_fee},
    })
    assert row["fee_lamports"] is None
    assert row["wallet_fee_lamports"] is None
    assert row["fee_payer"] == payer
    assert row["fee_evidence_version"] == 1


def test_unknown_first_account_does_not_shift_wallet_into_fee_payer_position():
    row = _fetch_transaction_activity({
        "transaction": {"message": {"accountKeys": [{}, {"pubkey": ADDRESS}]}},
        "meta": {"err": None, "fee": 5_000, "preBalances": [100, 1_000_000_000],
                 "postBalances": [100, 1_100_000_000]},
    })
    assert row["fee_payer"] is None
    assert row["wallet_fee_lamports"] is None
    assert row["fee_lamports"] == 5_000
    assert row["asset_deltas"] == [{"mint": SOL, "symbol": "SOL", "amount": "0.1"}]


@pytest.mark.parametrize("enrich_limit", [0, 1])
def test_unavailable_transaction_has_unknown_fee_and_no_evidence_version(enrich_limit):
    row = _fetch_transaction_activity(None, enrich_limit=enrich_limit)
    assert row["fee_lamports"] is None
    assert row["wallet_fee_lamports"] is None
    assert row["fee_payer"] is None
    assert row["fee_evidence_version"] is None


def test_zero_fee_is_known_zero_not_unknown():
    row = _fetch_transaction_activity({
        "transaction": {"message": {"accountKeys": [ADDRESS]}},
        "meta": {"err": None, "fee": 0},
    })
    assert row["fee_lamports"] == 0
    assert row["wallet_fee_lamports"] == 0


def test_persisted_enrichment_skips_current_version_and_respects_request_budget():
    original = [
        {"signature": "already-parsed", "fee_evidence_version": 1, "wallet_fee_lamports": 1},
        {"signature": "legacy-1", "asset_deltas": [], "source": "noa_assisted"},
        {"signature": "legacy-2", "asset_deltas": []},
        {"signature": "legacy-3", "asset_deltas": []},
    ]
    calls = []

    def rpc(method, params):
        calls.append((method, params[0]))
        return {"transaction": {"message": {"accountKeys": [ADDRESS]}}, "meta": {"fee": 5_000}}

    enriched = enrich_solana_activity_rows(ADDRESS, original, rpc=rpc, enrich_limit=2, enrich_workers=1)
    assert calls == [("getTransaction", "legacy-1"), ("getTransaction", "legacy-2")]
    assert [row["signature"] for row in enriched] == [row["signature"] for row in original]
    assert enriched[0] == original[0]
    assert enriched[1]["source"] == "noa_assisted"
    assert enriched[1]["wallet_fee_lamports"] == enriched[2]["wallet_fee_lamports"] == 5_000
    assert enriched[1]["fee_evidence_version"] == enriched[2]["fee_evidence_version"] == 1
    assert enriched[3] == original[3]
    assert "fee_evidence_version" not in original[1]  # Caller-owned rows are not mutated.


@pytest.mark.parametrize("response", [None, {}, {"meta": {}}, {"transaction": {}}, RuntimeError("offline")])
def test_failed_persisted_enrichment_keeps_existing_asset_and_fee_data(response):
    original = [{
        "signature": "old", "fee_lamports": 5_000,
        "asset_deltas": [{"mint": SOL, "symbol": "SOL", "amount": "0.1"}],
        "detail": "legacy observed transfer",
    }]
    calls = []

    def rpc(method, _params):
        calls.append(method)
        if isinstance(response, Exception):
            raise response
        return response

    assert enrich_solana_activity_rows(ADDRESS, original, rpc=rpc) == original
    assert calls == ["getTransaction"]


@pytest.mark.parametrize("workers", [1, 3])
def test_enrichment_total_deadline_preserves_rows_without_waiting_for_slow_rpc(workers):
    release = Event()
    started = Event()
    original = [{"signature": "slow", "fee_lamports": 5_000, "detail": "existing evidence"}]

    def rpc(method, _params):
        assert method == "getTransaction"
        started.set()
        release.wait(timeout=1)
        return {"transaction": {"message": {"accountKeys": [ADDRESS]}}, "meta": {"fee": 5_000}}

    try:
        started_at = monotonic()
        result = enrich_solana_activity_rows(
            ADDRESS, original, rpc=rpc, enrich_workers=workers, deadline_seconds=0.02,
        )
        elapsed = monotonic() - started_at
        assert started.is_set()
        assert elapsed < 0.5
        assert result == original
    finally:
        release.set()


def test_signature_fetch_and_ledger_reparse_use_identical_transaction_parser():
    tx = {
        "transaction": {"message": {"accountKeys": [ADDRESS, JUPITER]}},
        "meta": {"fee": 5_000, "preBalances": [1_000_000_000, 0],
                 "postBalances": [1_099_995_000, 0]},
    }
    calls = []

    def rpc(method, _params):
        calls.append(method)
        if method == "getSignaturesForAddress":
            return [{"signature": "shared-parser", "err": None, "blockTime": 1_700_000_000}]
        return tx

    signatures = fetch_solana_activities(ADDRESS, rpc=rpc, enrich_limit=0)
    assert calls == ["getSignaturesForAddress"]
    calls.clear()
    reparsed = enrich_solana_activity_rows(ADDRESS, signatures, rpc=rpc)
    assert calls == ["getTransaction"]
    direct = fetch_solana_activities(ADDRESS, rpc=rpc, enrich_limit=1)
    assert reparsed == direct


@pytest.mark.parametrize("kwargs", [{"enrich_limit": 0}, {"deadline_seconds": 0}])
def test_zero_budget_does_not_fetch_transaction_details(kwargs):
    calls = []
    rows = [{"signature": "pending"}]
    result = enrich_solana_activity_rows(ADDRESS, rows, rpc=lambda *args: calls.append(args), **kwargs)
    assert result == rows
    assert calls == []


def test_swap_activity_shows_wallet_asset_delta():
    signature = "5AbZ8NLC" + "x" * 70

    def rpc(method, _params):
        if method == "getSignaturesForAddress":
            return [{"signature": signature, "err": None, "blockTime": 1_700_000_000}]
        return {
            "transaction": {"message": {"accountKeys": [ADDRESS, JUPITER]}},
            "meta": {
                "err": None,
                "fee": 5_000,
                "preBalances": [2_000_000_000, 0],
                "postBalances": [1_899_995_000, 0],
                "preTokenBalances": [{
                    "owner": ADDRESS,
                    "mint": USDC,
                    "uiTokenAmount": {"uiAmountString": "0", "decimals": 6},
                }],
                "postTokenBalances": [{
                    "owner": ADDRESS,
                    "mint": USDC,
                    "uiTokenAmount": {"uiAmountString": "7.5", "decimals": 6},
                }],
            },
        }

    rows = fetch_solana_activities(ADDRESS, rpc=rpc, limit=1, enrich_limit=1)
    assert rows[0]["type"] == "Swap"
    assert rows[0]["detail"] == "0.1 SOL → 7.5 USDC"
    assert rows[0]["explorer_url"].endswith(signature)


def test_failed_activity_keeps_clear_status():
    signature = "failed" + "x" * 70

    def rpc(method, _params):
        if method == "getSignaturesForAddress":
            return [{"signature": signature, "err": {"InstructionError": [0, "x"]}, "blockTime": None}]
        return {"transaction": {"message": {"accountKeys": [ADDRESS]}}, "meta": {"err": {"x": 1}}}

    row = fetch_solana_activities(ADDRESS, rpc=rpc, limit=1, enrich_limit=1)[0]
    assert row["type"] == "Failed"
    assert row["detail"] == "交易失败"
    assert row["status"] == "Failed"


def test_token_in_and_out_is_classified_as_swap_with_portfolio_symbol():
    signature = "v2swap" + "x" * 70

    def rpc(method, _params):
        if method == "getSignaturesForAddress":
            return [{"signature": signature, "err": None, "blockTime": 1_700_000_000}]
        return {
            "transaction": {"message": {"accountKeys": [ADDRESS]}},
            "meta": {
                "err": None,
                "preTokenBalances": [{
                    "owner": ADDRESS,
                    "mint": USDT,
                    "uiTokenAmount": {"uiAmountString": "5", "decimals": 6},
                }],
                "postTokenBalances": [
                    {
                        "owner": ADDRESS,
                        "mint": USDT,
                        "uiTokenAmount": {"uiAmountString": "0", "decimals": 6},
                    },
                    {
                        "owner": ADDRESS,
                        "mint": CATE,
                        "uiTokenAmount": {"uiAmountString": "229.324046", "decimals": 6},
                    },
                ],
            },
        }

    row = fetch_solana_activities(
        ADDRESS,
        rpc=rpc,
        limit=1,
        enrich_limit=1,
        token_symbols={CATE: "CATE"},
    )[0]
    assert row["type"] == "Swap"
    assert row["detail"] == "5 USDT → 229.324046 CATE"
    assert row["asset_deltas"] == [
        {"mint": CATE, "symbol": "CATE", "amount": "229.324046"},
        {"mint": USDT, "symbol": "USDT", "amount": "-5"},
    ]


def test_activity_enrichment_can_run_concurrently_without_reordering_rows():
    signatures = [f"signature-{index}" for index in range(4)]
    lock = Lock()
    release = Event()
    active = 0
    peak_active = 0

    def rpc(method, params):
        nonlocal active, peak_active
        if method == "getSignaturesForAddress":
            return [
                {"signature": signature, "err": None, "blockTime": 1_700_000_000 + index}
                for index, signature in enumerate(signatures)
            ]

        signature = params[0]
        with lock:
            active += 1
            peak_active = max(peak_active, active)
            if active >= 2:
                release.set()
        release.wait(timeout=1)
        with lock:
            active -= 1
        return {
            "transaction": {"message": {"accountKeys": [ADDRESS]}},
            "meta": {"err": None, "logMessages": [signature]},
        }

    rows = fetch_solana_activities(
        ADDRESS,
        rpc=rpc,
        limit=4,
        enrich_limit=4,
        enrich_workers=3,
    )

    assert peak_active >= 2
    assert [row["signature"] for row in rows] == signatures

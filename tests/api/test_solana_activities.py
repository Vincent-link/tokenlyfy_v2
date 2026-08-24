from threading import Event, Lock

from hello_agents.api.solana_activities import fetch_solana_activities


ADDRESS = "Ezyvc33YNxnoqT4d3oXAg9JexrxpN1uHZGww3zmN9az5"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"
CATE = "Ai66LHZG9MCzg1WKdawwqduVAXpNDUuV8M3uyq5ppump"
JUPITER = "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4"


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

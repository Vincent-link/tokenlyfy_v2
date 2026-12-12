from hello_agents.wallet.solana_stake import (
    STAKE_PROGRAM_ID,
    fetch_native_stake_positions,
)


CANONICAL_STAKE_PROGRAM_ID = "Stake11111111111111111111111111111111111111"


def test_native_stake_queries_use_canonical_program_id() -> None:
    calls = []

    def rpc_call(method, params):
        calls.append((method, params))
        return []

    positions = fetch_native_stake_positions(
        rpc_call,
        "Ezvpc33YNxnogT4d3oXAq9JexrxpN1uHZGww3zmN9aZ5",
        wsol_usd=None,
        enable_usd=False,
    )

    assert positions == []
    assert STAKE_PROGRAM_ID == CANONICAL_STAKE_PROGRAM_ID
    assert [method for method, _ in calls] == [
        "getProgramAccounts",
        "getProgramAccounts",
    ]
    assert [params[0] for _, params in calls] == [
        CANONICAL_STAKE_PROGRAM_ID,
        CANONICAL_STAKE_PROGRAM_ID,
    ]
    assert [
        params[1]["filters"][0]["memcmp"]["offset"] for _, params in calls
    ] == [12, 44]


def test_native_stake_position_keeps_account_address_and_asset_identity() -> None:
    stake_account = "StakeAccount111111111111111111111111111111111"
    account_row = {
        "pubkey": stake_account,
        "account": {
            "data": {
                "parsed": {
                    "type": "delegated",
                    "info": {
                        "meta": {
                            "authorized": {
                                "staker": "Ezvpc33YNxnogT4d3oXAq9JexrxpN1uHZGww3zmN9aZ5",
                                "withdrawer": "Ezvpc33YNxnogT4d3oXAq9JexrxpN1uHZGww3zmN9aZ5",
                            }
                        },
                        "stake": {"delegation": {"stake": "123456789"}},
                    },
                }
            },
            "lamports": 125739669,
        },
    }

    def rpc_call(method, params):
        if method == "getProgramAccounts":
            # The same account may match both authorized staker and withdrawer filters.
            return [account_row]
        if method == "getStakeActivation":
            assert params == [stake_account]
            return {"state": "active"}
        raise AssertionError(f"unexpected RPC method: {method}")

    positions = fetch_native_stake_positions(
        rpc_call,
        "Ezvpc33YNxnogT4d3oXAq9JexrxpN1uHZGww3zmN9aZ5",
        wsol_usd=100.0,
        enable_usd=True,
    )

    assert len(positions) == 1
    assert positions[0].account_address == stake_account
    assert positions[0].title == "SOL"
    assert positions[0].subtitle == "Solana · 质押"
    assert positions[0].amount_human == "0.125739669"
    assert positions[0].delegated_amount_raw == "123456789"
    assert positions[0].status == "Active"
    assert positions[0].account_balance_raw == "125739669"
    assert positions[0].can_deactivate is True
    assert positions[0].can_withdraw is True


def test_inactive_stake_account_remains_visible_for_withdrawal() -> None:
    owner = "Ezvpc33YNxnogT4d3oXAq9JexrxpN1uHZGww3zmN9aZ5"
    stake_account = "InactiveStake11111111111111111111111111111111"
    account_row = {
        "pubkey": stake_account,
        "account": {
            "lamports": 2282880,
            "data": {
                "parsed": {
                    "type": "initialized",
                    "info": {
                        "meta": {
                            "authorized": {
                                "staker": owner,
                                "withdrawer": owner,
                            }
                        }
                    },
                }
            },
        },
    }

    def rpc_call(method, _params):
        if method == "getProgramAccounts":
            return [account_row]
        raise AssertionError(f"inactive accounts do not need activation RPC: {method}")

    positions = fetch_native_stake_positions(
        rpc_call,
        owner,
        wsol_usd=100.0,
        enable_usd=True,
    )

    assert len(positions) == 1
    assert positions[0].account_address == stake_account
    assert positions[0].amount_raw == "2282880"
    assert positions[0].amount_human == "0.00228288"
    assert positions[0].status == "Inactive"
    assert positions[0].status_is_estimated is False
    assert positions[0].can_withdraw is True


def test_stake_status_falls_back_to_delegation_epochs_when_rpc_method_is_missing() -> None:
    owner = "Ezvpc33YNxnogT4d3oXAq9JexrxpN1uHZGww3zmN9aZ5"
    account_row = {
        "pubkey": "OldStake11111111111111111111111111111111111",
        "account": {
            "lamports": 26022145,
            "data": {
                "parsed": {
                    "type": "delegated",
                    "info": {
                        "meta": {
                            "authorized": {"staker": owner, "withdrawer": owner}
                        },
                        "stake": {
                            "delegation": {
                                "activationEpoch": "941",
                                "deactivationEpoch": "983",
                                "stake": "23739265",
                            }
                        },
                    },
                }
            },
        },
    }

    def rpc_call(method, _params):
        if method == "getProgramAccounts":
            return [account_row]
        if method == "getStakeActivation":
            raise RuntimeError("Method not found")
        if method == "getEpochInfo":
            return {"epoch": 1038}
        raise AssertionError(method)

    positions = fetch_native_stake_positions(
        rpc_call,
        owner,
        wsol_usd=None,
        enable_usd=False,
    )

    assert len(positions) == 1
    assert positions[0].status == "Inactive"
    assert positions[0].amount_human == "0.026022145"
    assert positions[0].status_is_estimated is True

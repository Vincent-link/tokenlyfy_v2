"""Shared Solana transaction validation primitives deduplicated across
``semantic_validation.py`` and ``extended_validation.py``.
"""

from __future__ import annotations

import base64
import time
from typing import Any, Awaitable, Callable, Dict, List, Tuple

from solders.address_lookup_table_account import AddressLookupTable
from solders.message import MessageV0
from solders.transaction import VersionedTransaction

from . import rust_accelerator

ALT = "AddressLookupTab1e1111111111111111111111111"
SYSTEM = "11111111111111111111111111111111"
COMPUTE = "ComputeBudget111111111111111111111111111111"
JUPITER = "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4"
ASSOCIATED_TOKEN = "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL"
MAX_NETWORK_FEE = 100_000
SIGNATURE_FEE_LAMPORTS = 5_000


def decode_and_sanitize_v0_tx(
    encoded: str,
    wallet: str,
    *,
    require_fn: Callable[..., None],
) -> Tuple[VersionedTransaction, MessageV0, List[str], List[bool]]:
    """Decode, sanitize, and verify canonical unsigned Solana v0 transaction envelope."""
    raw = base64.b64decode(encoded, validate=True)
    require_fn(len(raw) <= 1232)
    tx = VersionedTransaction.from_bytes(raw)
    tx.sanitize()
    require_fn(bytes(tx) == raw)
    message = tx.message
    require_fn(
        isinstance(message, MessageV0),
        "TRANSACTION_ROUTE_UNSUPPORTED",
        route_reason="transaction_version",
    )
    assert isinstance(message, MessageV0)
    require_fn(
        message.header.num_required_signatures == 1
        and message.header.num_readonly_signed_accounts == 0
    )
    require_fn(len(tx.signatures) == 1 and bytes(tx.signatures[0]) == bytes(64))
    keys = list(map(str, message.account_keys))
    require_fn(keys[0] == wallet and not tx.uses_durable_nonce())
    # Cross-check wire header and fee payer via Rust/accelerated envelope verifier.
    _, num_req, num_ro_signed, _, fee_payer = rust_accelerator.verify_v0_envelope(raw)
    require_fn(num_req == 1 and num_ro_signed == 0 and fee_payer == wallet)
    static_count = len(keys)
    writable = [
        i < static_count - message.header.num_readonly_unsigned_accounts
        for i in range(static_count)
    ]
    return tx, message, keys, writable


async def resolve_address_lookup_tables(
    *,
    fetch_accounts: Callable[[List[str], int], Awaitable[Tuple[int, List[Any]]]],
    message: MessageV0,
    keys: List[str],
    writable: List[bool],
    require_fn: Callable[..., None],
    raw_fn: Callable[[Any], bytes],
) -> Tuple[int, Dict[str, List[str]], List[str], List[bool], List[Any]]:
    """Resolve active Address Lookup Tables and fetch all referenced accounts."""
    slot = 0
    loaded: Dict[str, List[str]] = {"writable": [], "readonly": []}
    if message.address_table_lookups:
        lookup_keys = [str(x.account_key) for x in message.address_table_lookups]
        require_fn(len(set(lookup_keys)) == len(lookup_keys))
        slot, tables = await fetch_accounts(lookup_keys, 0)
        for lookup, account in zip(message.address_table_lookups, tables):
            require_fn(
                account is not None
                and account.get("owner") == ALT
                and not account.get("executable")
            )
            table = AddressLookupTable.deserialize(raw_fn(account))
            require_fn(table.meta.deactivation_slot == 2**64 - 1)
            active = (
                len(table.addresses)
                if table.meta.last_extended_slot < slot
                else table.meta.last_extended_slot_start_index
            )
            for name, indexes in (
                ("writable", lookup.writable_indexes),
                ("readonly", lookup.readonly_indexes),
            ):
                for idx in indexes:
                    require_fn(idx < active)
                    loaded[name].append(str(table.addresses[idx]))
        keys = keys + loaded["writable"] + loaded["readonly"]
        writable = (
            writable
            + [True] * len(loaded["writable"])
            + [False] * len(loaded["readonly"])
        )
    require_fn(len(keys) <= 100 and len(set(keys)) == len(keys))
    slot, accounts = await fetch_accounts(keys, slot)
    require_fn(
        accounts[0]["owner"] == SYSTEM
        and not accounts[0].get("executable")
        and not raw_fn(accounts[0])
    )
    return slot, loaded, keys, writable, accounts


def parse_compute_budget_and_route(
    *,
    instructions: Any,
    keys: List[str],
    writable: List[bool],
    allow_extra_instructions: bool,
    require_fn: Callable[..., None],
) -> Tuple[Any, int, List[Tuple[int, Any]], int]:
    """Parse ComputeBudget + Jupiter route instructions and enforce network fee cap."""
    route_ix = None
    route_index = -1
    other: List[Tuple[int, Any]] = []
    seen_compute: set[int] = set()
    cu_limit = 0
    cu_price = 0

    for index, ix in enumerate(instructions):
        program = keys[ix.program_id_index]
        require_fn(not writable[ix.program_id_index])
        if program == COMPUTE:
            require_fn(
                route_ix is None
                and not other
                and not ix.accounts
                and len(ix.data) > 0
            )
            kind = ix.data[0]
            require_fn(kind in (2, 3) and kind not in seen_compute)
            seen_compute.add(kind)
            require_fn(len(ix.data) == (5 if kind == 2 else 9))
            if kind == 2:
                cu_limit = int.from_bytes(ix.data[1:], "little")
                require_fn(0 < cu_limit <= 1_400_000)
            else:
                cu_price = int.from_bytes(ix.data[1:], "little")
        elif allow_extra_instructions:
            if program == JUPITER:
                require_fn(route_ix is None)
                route_ix, route_index = ix, index
            else:
                other.append((index, ix))
        else:
            # Strict v1 policy rejects all outer transfers, approvals, ATA creation, tips.
            require_fn(
                program == JUPITER and route_ix is None,
                "TRANSACTION_ROUTE_UNSUPPORTED",
                route_reason="account_setup"
                if program == ASSOCIATED_TOKEN
                else "extra_instruction",
            )
            route_ix, route_index = ix, index

    require_fn(route_ix is not None and cu_limit > 0)
    expected_fee = SIGNATURE_FEE_LAMPORTS + (cu_limit * cu_price + 999_999) // 1_000_000
    require_fn(expected_fee <= MAX_NETWORK_FEE, "NETWORK_FEE_LIMIT_EXCEEDED")
    return route_ix, route_index, other, expected_fee


def check_proof_record(
    intent: Dict[str, Any],
    *,
    expected_version: str,
    allow_expired: bool,
    swap_context_cls: Any,
    digest_fn: Callable[[Any], str],
    message_hash_fn: Callable[[str], str],
    require_fn: Callable[..., None],
) -> Dict[str, Any]:
    """Validate stored proof integrity, binding to intent fields, and review expiry."""
    proof = intent.get("validation")
    require_fn(isinstance(proof, dict) and proof.get("version") == expected_version)
    assert isinstance(proof, dict)
    body = {k: v for k, v in proof.items() if k != "summaryHash"}
    require_fn(digest_fn(body) == proof.get("summaryHash"))
    ctx = swap_context_cls(**proof["context"])
    require_fn(
        (ctx.request_id, ctx.wallet, ctx.input_mint, ctx.output_mint, str(ctx.amount))
        == (
            intent["request_id"],
            intent["wallet_address"],
            intent["input_mint"],
            intent["output_mint"],
            intent["amount"],
        )
    )
    require_fn(message_hash_fn(intent["order"]["transaction"]) == proof["messageHash"])
    require_fn(allow_expired or time.time() < ctx.expires_at, "TRANSACTION_REVIEW_EXPIRED")
    return proof


def _normalize_loaded_addresses(value: Any) -> Dict[str, list[Any]]:
    if not isinstance(value, dict):
        return {"writable": [], "readonly": []}
    writable = value.get("writable")
    readonly = value.get("readonly")
    return {
        "writable": list(writable) if isinstance(writable, list) else [],
        "readonly": list(readonly) if isinstance(readonly, list) else [],
    }


async def verify_confirmed_transaction(
    *,
    client: Any,
    proof: Dict[str, Any],
    signature: str,
    message_hash_fn: Callable[[str], str],
    check_effects_fn: Callable[[Dict[str, Any], Dict[str, Any]], None],
    require_fn: Callable[..., None],
) -> bool:
    """Verify a confirmed on-chain transaction matches the pre-signed review proof."""
    reply = await client._rpc(
        "getTransaction",
        [
            signature,
            {
                "encoding": "base64",
                "commitment": "confirmed",
                "maxSupportedTransactionVersion": 0,
            },
        ],
    )
    result = reply.get("result")
    if result is None:
        return False
    require_fn(message_hash_fn(result["transaction"][0]) == proof["messageHash"])
    meta = result["meta"]
    require_fn(
        meta["err"] is None
        and _normalize_loaded_addresses(meta.get("loadedAddresses"))
        == _normalize_loaded_addresses(proof.get("loadedAddresses"))
    )
    check_effects_fn(proof, meta)
    return True

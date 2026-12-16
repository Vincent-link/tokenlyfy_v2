"""Parity and capability tests for the native Rust PyO3 Solana verifier."""

from __future__ import annotations

import hashlib
import os
import struct
import time

import pytest
from solders.hash import Hash
from solders.instruction import Instruction
from solders.message import MessageV0, to_bytes_versioned
from solders.pubkey import Pubkey
from solders.signature import Signature
from solders.transaction import VersionedTransaction

from hello_agents.solana_trading import rust_accelerator
from hello_agents.solana_trading.semantic_validation import (
    DIRECT_ROUTE_DISCRIMINATOR,
    ROUTE_DISCRIMINATOR,
    SwapContext,
    _route,
)


def test_native_rust_verifier_is_loaded():
    require_native = os.getenv("REQUIRE_NATIVE_RUST", "0").strip().lower() in {
        "1",
        "true",
        "yes",
    }
    info = rust_accelerator.backend_info()
    assert info["baseline_dex_variants"] == 7
    assert info["extended_dex_variants"] == 6
    if require_native or rust_accelerator.NATIVE_RUST_AVAILABLE:
        assert rust_accelerator.NATIVE_RUST_AVAILABLE is True
        assert info["engine"] == "rust"
    else:
        assert info["engine"] == "python"


def test_token2022_tlv_rust_and_python_parity():
    # Base size (no extensions)
    base = bytes(165)
    assert rust_accelerator.parse_token2022_tlv(base, 2, 165) == {}
    assert rust_accelerator.parse_token2022_tlv_python(base, 2, 165) == {}

    # Valid TLV with extensions 7 (ImmutableOwner) and 15 (MemoTransfer) + trailing zeros
    valid = bytearray(166)
    valid[165] = 2
    valid += struct.pack("<HH", 7, 0)
    valid += struct.pack("<HHB", 15, 1, 0)
    valid += bytes(12)
    raw_valid = bytes(valid)
    assert rust_accelerator.parse_token2022_tlv(
        raw_valid, 2, 165
    ) == rust_accelerator.parse_token2022_tlv_python(raw_valid, 2, 165)

    # Error vectors must fail closed identically in both implementations
    bad_355 = bytearray(355)
    bad_355[165] = 2
    bad_pad = bytearray(170)
    bad_pad[100] = 1
    bad_pad[165] = 2
    bad_dup = bytearray(166)
    bad_dup[165] = 2
    bad_dup += struct.pack("<HHHH", 7, 0, 7, 0)
    bad_trunc = bytearray(166)
    bad_trunc[165] = 2
    bad_trunc += struct.pack("<HH", 15, 10)

    for bad, base_size in (
        (bytes(bad_355), 165),
        (bytes(bad_pad), 82),
        (bytes(bad_dup), 165),
        (bytes(bad_trunc), 165),
    ):
        with pytest.raises(ValueError):
            rust_accelerator.parse_token2022_tlv(bad, 2, base_size)
        with pytest.raises(ValueError):
            rust_accelerator.parse_token2022_tlv_python(bad, 2, base_size)


def test_token_account_rust_and_python_parity():
    mint = Pubkey.from_string("EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v")
    owner = Pubkey.from_string("JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4")
    raw = bytearray(165)
    raw[0:32] = bytes(mint)
    raw[32:64] = bytes(owner)
    raw[64:72] = (123_456_789).to_bytes(8, "little")
    raw[108] = 1  # initialized

    assert rust_accelerator.parse_token_account(
        bytes(raw), False
    ) == rust_accelerator.parse_token_account_python(bytes(raw), False)

    # Token-2022 with ImmutableOwner extension
    t22 = bytearray(raw)
    t22.append(2)
    t22 += struct.pack("<HH", 7, 0)
    assert rust_accelerator.parse_token_account(
        bytes(t22), True
    ) == rust_accelerator.parse_token_account_python(bytes(t22), True)

    # Delegate present must fail in both
    delegated = bytearray(raw)
    delegated[72] = 1
    with pytest.raises(ValueError):
        rust_accelerator.parse_token_account(bytes(delegated), False)
    with pytest.raises(ValueError):
        rust_accelerator.parse_token_account_python(bytes(delegated), False)


def _encode_route(shared: bool, step_bytes: bytes, *, amount: int = 1000, out: int = 2000) -> bytes:
    header = (
        ROUTE_DISCRIMINATOR + bytes([3]) if shared else DIRECT_ROUTE_DISCRIMINATOR
    )
    return header + struct.pack("<QQHHHI", amount, out, 50, 0, 0, 1) + step_bytes


@pytest.mark.parametrize(
    "variant,extra_bytes,expected_label,extended",
    [
        (17, bytes([1]), "Whirlpool", False),
        (38, b"", "Meteora DLMM", False),
        (47, bytes([1, 1]) + struct.pack("<I", 0), "Whirlpool", False),
        (75, struct.pack("<I", 0), "Meteora DLMM", False),
        (108, b"", "Meteora DAMM v2", False),
        (141, bytes([0]), "BisonFi", False),
        (177, bytes([1]), "BisonFi", False),
        (4, b"", "Raydium", True),
        (20, b"", "Lifinity V2", True),
        (29, bytes([1]), "Phoenix", True),
        (32, b"", "Raydium CLMM", True),
        (66, b"", "Raydium CP", True),
        (100, bytes([0]), "Pump.fun Amm", True),
    ],
)
def test_jupiter_route_v2_rust_and_python_parity(variant, extra_bytes, expected_label, extended):
    step = bytes([variant]) + extra_bytes + struct.pack("<HBB", 10_000, 0, 1)
    raw = _encode_route(True, step)

    if extended:
        with pytest.raises(ValueError, match="UNSUPPORTED_VARIANT"):
            rust_accelerator.decode_jupiter_route_v2(raw, allow_extended_dexes=False)
        with pytest.raises(ValueError, match="UNSUPPORTED_VARIANT"):
            rust_accelerator.decode_jupiter_route_v2_python(raw, allow_extended_dexes=False)

    rust_decoded = rust_accelerator.decode_jupiter_route_v2(raw, allow_extended_dexes=extended)
    py_decoded = rust_accelerator.decode_jupiter_route_v2_python(raw, allow_extended_dexes=extended)
    assert rust_decoded == py_decoded
    assert rust_decoded["steps"][0]["label"] == expected_label


def test_extended_dex_flag_enables_raydium_in_semantic_route(monkeypatch):
    mint_a = str(Pubkey.new_unique())
    mint_b = str(Pubkey.new_unique())
    pool = str(Pubkey.new_unique())
    ctx = SwapContext(
        request_id="req-ext",
        wallet=str(Pubkey.new_unique()),
        input_mint=mint_a,
        output_mint=mint_b,
        amount=1000,
        quoted_output=2000,
        minimum_output=1990,
        slippage_bps=50,
        platform_fee_bps=0,
        expires_at=int(time.time()) + 60,
    )
    step = bytes([32]) + struct.pack("<HBB", 10_000, 0, 1)
    raw = _encode_route(True, step)
    api_plan = [
        {
            "bps": 10_000,
            "swapInfo": {
                "label": "Raydium CLMM",
                "ammKey": pool,
                "inputMint": mint_a,
                "outputMint": mint_b,
            },
        }
    ]
    # Strict default rejects extended DEX variant
    monkeypatch.delenv("SOLANA_EXTENDED_DEX_VARIANTS", raising=False)
    with pytest.raises(Exception):
        _route(raw, ctx, api_plan)

    # Explicit opt-in accepts extended DEX variant
    monkeypatch.setenv("SOLANA_EXTENDED_DEX_VARIANTS", "1")
    authority_id, programs, steps = _route(raw, ctx, api_plan)
    assert authority_id == 3
    assert "CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK" in programs
    assert steps[0]["variant"] == 32


def test_v0_envelope_matches_solders_hash_and_fee_payer():
    payer = Pubkey.new_unique()
    program = Pubkey.new_unique()
    ix = Instruction(program, b"\x02\x40\x0d\x03\x00", [])
    msg = MessageV0.try_compile(payer, [ix], [], Hash.default())
    tx = VersionedTransaction.populate(msg, [Signature.default()])
    raw = bytes(tx)

    rust_env = rust_accelerator.verify_v0_envelope(raw)
    py_env = rust_accelerator.verify_v0_envelope_python(raw)
    assert rust_env == py_env

    expected_hash = hashlib.sha256(to_bytes_versioned(msg)).hexdigest()
    assert rust_env[0] == expected_hash
    assert rust_env[1] == 1
    assert rust_env[2] == 0
    assert rust_env[4] == str(payer)

    # Non-zero signature rejected by both
    signed = bytearray(raw)
    signed[10] = 0xFF
    with pytest.raises(ValueError, match="TX_SIGNATURE_NOT_EMPTY"):
        rust_accelerator.verify_v0_envelope(bytes(signed))
    with pytest.raises(ValueError, match="TX_SIGNATURE_NOT_EMPTY"):
        rust_accelerator.verify_v0_envelope_python(bytes(signed))


def test_rust_route_decode_throughput():
    step = bytes([47, 1, 1]) + struct.pack("<I", 0) + struct.pack("<HBB", 10_000, 0, 1)
    raw = _encode_route(True, step)
    started = time.perf_counter()
    for _ in range(1000):
        rust_accelerator.decode_jupiter_route_v2(raw, False)
    elapsed = time.perf_counter() - started
    assert elapsed < 0.25

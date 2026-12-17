"""Optional native Rust PyO3 accelerator for Solana binary transaction verification.

Automatically loads the compiled ``noa_tx_verifier`` PyO3 extension when
installed in the Python environment and falls back seamlessly to pure-Python
implementations with identical fail-closed semantics when absent (e.g., pure
Python wheel builds).
"""

from __future__ import annotations

import hashlib
import os
import struct
from typing import Any, Dict, List, Optional, Tuple

import base58

try:
    import noa_tx_verifier as _rust_mod  # type: ignore[import-not-found]
except Exception:  # pragma: no cover - pure-Python fallback path
    _rust_mod = None

NATIVE_RUST_AVAILABLE: bool = _rust_mod is not None

ROUTE_DISCRIMINATOR = bytes.fromhex("d19853937cfed8e9")
DIRECT_ROUTE_DISCRIMINATOR = bytes.fromhex("bb64facc31c4af14")
MAX_TX_BYTES = 1232

BASELINE_DEX_VARIANTS: Dict[int, Tuple[str, str, bool]] = {
    17: ("Whirlpool", "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc", True),
    38: ("Meteora DLMM", "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo", False),
    47: ("Whirlpool", "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc", True),
    75: ("Meteora DLMM", "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo", False),
    108: ("Meteora DAMM v2", "cpamdpZCGKUy5JxQXB4dcpGPiikHawvSWAd6mEn1sGG", False),
    141: ("BisonFi", "BiSoNHVpsVZW2F7rx2eQ59yQwKxzU5NvBcmKshCSUypi", True),
    177: ("BisonFi", "BiSoNHVpsVZW2F7rx2eQ59yQwKxzU5NvBcmKshCSUypi", True),
}

EXTENDED_DEX_VARIANTS: Dict[int, Tuple[str, str, bool]] = {
    4: ("Raydium", "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8", False),
    20: ("Lifinity V2", "2wT8Yq49kHgDzXuPxZSaeLaH1qbmGXtEyPy64bL7aD3c", False),
    29: ("Phoenix", "PhoeNiXZ8ByJGLkxNfZRnkUfjvmuYqLR89jjFHGqdXY", True),
    32: ("Raydium CLMM", "CAMMCzo5YL8w4VFF8KVHrK22GGUsp5VTaW7grrKgrWqK", False),
    66: ("Raydium CP", "CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C", False),
    100: ("Pump.fun Amm", "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA", True),
}


def extended_dex_variants_enabled() -> bool:
    """Return True only when opt-in extended DEX variants are explicitly enabled."""
    return os.getenv("SOLANA_EXTENDED_DEX_VARIANTS", "0").strip() == "1"


def native_rust_required(env_value: Optional[str] = None) -> bool:
    """Return True when the caller explicitly requires the compiled Rust verifier."""
    raw = os.getenv("REQUIRE_NATIVE_RUST", "0") if env_value is None else env_value
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def backend_info() -> Dict[str, Any]:
    if _rust_mod is not None:
        return dict(_rust_mod.backend_info())
    return {
        "engine": "python",
        "crate_version": None,
        "baseline_dex_variants": len(BASELINE_DEX_VARIANTS),
        "extended_dex_variants": len(EXTENDED_DEX_VARIANTS),
    }


def parse_token2022_tlv_python(
    raw: bytes,
    account_type: int,
    base_size: int,
) -> Dict[int, bytes]:
    if len(raw) == base_size:
        return {}
    if len(raw) < 166 or len(raw) == 355 or raw[165] != account_type:
        raise ValueError("INVALID_TLV_HEADER")
    if base_size > 165 or any(raw[base_size:165]):
        raise ValueError("INVALID_TLV_PADDING")
    extensions: Dict[int, bytes] = {}
    cursor = 166
    while cursor < len(raw):
        if not any(raw[cursor:]):
            break
        if cursor + 4 > len(raw):
            raise ValueError("TRUNCATED_TLV_ENTRY")
        kind, size = struct.unpack_from("<HH", raw, cursor)
        cursor += 4
        if kind == 0 or kind in extensions or cursor + size > len(raw):
            raise ValueError("INVALID_TLV_ENTRY")
        extensions[kind] = raw[cursor : cursor + size]
        cursor += size
    return extensions


def parse_token2022_tlv(
    raw: bytes,
    account_type: int,
    base_size: int,
) -> Dict[int, bytes]:
    if _rust_mod is not None:
        return dict(_rust_mod.parse_token2022_tlv(raw, account_type, base_size))
    return parse_token2022_tlv_python(raw, account_type, base_size)


def parse_token_account_python(
    raw: bytes,
    is_token2022: bool,
) -> Tuple[str, str, int, Dict[int, bytes]]:
    if len(raw) < 165 or raw[108] != 1:
        raise ValueError("INVALID_TOKEN_ACCOUNT_STATE")
    if is_token2022:
        extensions = parse_token2022_tlv_python(raw, 2, 165)
        if raw[109:113] != bytes(4):
            raise ValueError("UNSUPPORTED_NATIVE_TOKEN2022")
    else:
        if len(raw) != 165:
            raise ValueError("INVALID_CLASSIC_TOKEN_ACCOUNT_LEN")
        extensions = {}
    if raw[72:76] != bytes(4) or raw[129:133] != bytes(4):
        raise ValueError("UNSUPPORTED_DELEGATE_OR_CLOSE_AUTHORITY")
    mint = base58.b58encode(raw[:32]).decode("ascii")
    owner = base58.b58encode(raw[32:64]).decode("ascii")
    amount = int.from_bytes(raw[64:72], "little")
    return mint, owner, amount, extensions


def parse_token_account(
    raw: bytes,
    is_token2022: bool,
) -> Tuple[str, str, int, Dict[int, bytes]]:
    if _rust_mod is not None:
        mint, owner, amount, ext = _rust_mod.parse_token_account(raw, is_token2022)
        return str(mint), str(owner), int(amount), dict(ext)
    return parse_token_account_python(raw, is_token2022)


def decode_jupiter_route_v2_python(
    data: bytes,
    allow_extended_dexes: bool = False,
) -> Dict[str, Any]:
    if len(data) < 34 or data[:8] not in (ROUTE_DISCRIMINATOR, DIRECT_ROUTE_DISCRIMINATOR):
        raise ValueError("UNSUPPORTED_ROUTE_INSTRUCTION")
    shared = data[:8] == ROUTE_DISCRIMINATOR
    if shared and len(data) < 35:
        raise ValueError("MALFORMED_ROUTE")
    authority_id: Optional[int] = data[8] if shared else None
    amount, out_amount, slippage_bps, fee_bps, positive_fee_bps, count = struct.unpack_from(
        "<QQHHHI", data, 9 if shared else 8
    )
    if count <= 0 or count > 8:
        raise ValueError("MALFORMED_ROUTE")
    if not shared and count != 1:
        raise ValueError("UNSUPPORTED_ROUTE_INSTRUCTION")

    allowed = (
        {**BASELINE_DEX_VARIANTS, **EXTENDED_DEX_VARIANTS}
        if allow_extended_dexes
        else BASELINE_DEX_VARIANTS
    )
    cursor = 35 if shared else 34
    steps: List[Dict[str, Any]] = []
    for step_idx in range(count):
        if cursor >= len(data):
            raise ValueError("MALFORMED_ROUTE")
        variant = data[cursor]
        cursor += 1
        if variant not in allowed:
            raise ValueError(f"UNSUPPORTED_VARIANT:{step_idx}:{variant}")
        label, program, has_bool = allowed[variant]
        if has_bool:
            if cursor >= len(data) or data[cursor] not in (0, 1):
                raise ValueError("MALFORMED_ROUTE")
            cursor += 1
        remaining_info = variant == 75
        if variant == 47:
            if cursor >= len(data) or data[cursor] not in (0, 1):
                raise ValueError("MALFORMED_ROUTE")
            remaining_info = data[cursor] == 1
            cursor += 1
        if remaining_info:
            if cursor + 4 > len(data):
                raise ValueError("MALFORMED_ROUTE")
            slices = struct.unpack_from("<I", data, cursor)[0]
            if slices != 0:
                raise ValueError(f"UNSUPPORTED_REMAINING_ACCOUNTS:{step_idx}:{variant}")
            cursor += 4
        if cursor + 4 > len(data):
            raise ValueError("MALFORMED_ROUTE")
        bps, input_index, output_index = struct.unpack_from("<HBB", data, cursor)
        cursor += 4
        if bps <= 0 or bps > 10_000 or input_index == output_index:
            raise ValueError("MALFORMED_ROUTE")
        steps.append(
            {
                "variant": variant,
                "label": label,
                "program": program,
                "bps": bps,
                "input_index": input_index,
                "output_index": output_index,
            }
        )
    if cursor != len(data):
        raise ValueError("MALFORMED_ROUTE")
    return {
        "shared": shared,
        "authority_id": authority_id,
        "amount": amount,
        "out_amount": out_amount,
        "slippage_bps": slippage_bps,
        "fee_bps": fee_bps,
        "positive_fee_bps": positive_fee_bps,
        "steps": steps,
    }


def decode_jupiter_route_v2(
    data: bytes,
    allow_extended_dexes: bool = False,
) -> Dict[str, Any]:
    if _rust_mod is not None:
        return dict(_rust_mod.decode_jupiter_route_v2(data, allow_extended_dexes))
    return decode_jupiter_route_v2_python(data, allow_extended_dexes)


def _read_short_u16(data: bytes, cursor: int) -> Tuple[int, int]:
    val = 0
    shift = 0
    for idx in range(3):
        if cursor >= len(data):
            raise ValueError("INVALID_SHORT_U16")
        byte = data[cursor]
        cursor += 1
        if idx == 2 and (byte & 0xFC) != 0:
            raise ValueError("INVALID_SHORT_U16")
        val |= (byte & 0x7F) << shift
        if (byte & 0x80) == 0:
            return val, cursor
        shift += 7
    raise ValueError("INVALID_SHORT_U16")


def verify_v0_envelope_python(raw: bytes) -> Tuple[str, int, int, int, str]:
    if not raw or len(raw) > MAX_TX_BYTES:
        raise ValueError("TX_SIZE_INVALID")
    sig_count, cursor = _read_short_u16(raw, 0)
    if sig_count != 1:
        raise ValueError("TX_SIGNATURE_COUNT_INVALID")
    if cursor + 64 > len(raw):
        raise ValueError("TX_SIGNATURE_TRUNCATED")
    if any(raw[cursor : cursor + 64]):
        raise ValueError("TX_SIGNATURE_NOT_EMPTY")
    cursor += 64
    if cursor >= len(raw):
        raise ValueError("TX_MESSAGE_EMPTY")
    message_bytes = raw[cursor:]
    if message_bytes[0] != 0x80:
        raise ValueError("TX_NOT_VERSION_0")
    if len(message_bytes) < 4:
        raise ValueError("TX_HEADER_TRUNCATED")
    num_req, num_ro_signed, num_ro_unsigned = (
        message_bytes[1],
        message_bytes[2],
        message_bytes[3],
    )
    if num_req != 1 or num_ro_signed != 0:
        raise ValueError("TX_HEADER_POLICY_REJECTED")
    key_count, msg_cursor = _read_short_u16(message_bytes, 4)
    if key_count == 0 or msg_cursor + 32 > len(message_bytes):
        raise ValueError("TX_ACCOUNT_KEYS_INVALID")
    fee_payer = base58.b58encode(message_bytes[msg_cursor : msg_cursor + 32]).decode("ascii")
    msg_hash = hashlib.sha256(message_bytes).hexdigest()
    return msg_hash, num_req, num_ro_signed, num_ro_unsigned, fee_payer


def verify_v0_envelope(raw: bytes) -> Tuple[str, int, int, int, str]:
    if _rust_mod is not None:
        return tuple(_rust_mod.verify_v0_envelope(raw))  # type: ignore[return-value]
    return verify_v0_envelope_python(raw)

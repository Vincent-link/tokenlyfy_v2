"""Minimal Solana transaction binding and wallet-signature verification.

This deliberately parses only the signed transaction envelope and the static
account-key prefix required for signer verification. It does not interpret
instructions or make policy decisions about programs.
"""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass
from typing import Tuple

import base58
from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey

from .errors import TradingPolicyError


@dataclass(frozen=True)
class ValidatedSignedTransaction:
    prepared_message_hash: str
    signed_message_hash: str
    wallet_signature: str
    transaction_signature: str | None


def _shortvec(data: bytes, offset: int) -> Tuple[int, int]:
    value = 0
    shift = 0
    for _ in range(5):
        if offset >= len(data):
            raise ValueError("truncated compact-u16")
        byte = data[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        if byte & 0x80 == 0:
            return value, offset
        shift += 7
    raise ValueError("invalid compact-u16")


def _envelope(encoded: str) -> tuple[list[bytes], bytes]:
    try:
        raw = base64.b64decode(encoded, validate=True)
        signature_count, offset = _shortvec(raw, 0)
    except Exception as exc:
        raise ValueError("transaction is not valid base64") from exc
    if signature_count < 1 or signature_count > 64:
        raise ValueError("invalid signature count")
    signatures_end = offset + signature_count * 64
    if signatures_end >= len(raw):
        raise ValueError("truncated transaction envelope")
    signatures = [
        raw[offset + index * 64 : offset + (index + 1) * 64]
        for index in range(signature_count)
    ]
    return signatures, raw[signatures_end:]


def _required_signers(message: bytes) -> list[bytes]:
    if len(message) < 4:
        raise ValueError("truncated transaction message")
    versioned = bool(message[0] & 0x80)
    if versioned:
        if message[0] & 0x7F != 0:
            raise ValueError("unsupported transaction message version")
        header_offset = 1
    else:
        header_offset = 0
    if len(message) < header_offset + 3:
        raise ValueError("truncated message header")
    required = message[header_offset]
    account_count, keys_offset = _shortvec(message, header_offset + 3)
    keys_end = keys_offset + account_count * 32
    if required < 1 or required > account_count or keys_end > len(message):
        raise ValueError("invalid required signer list")
    return [
        message[keys_offset + index * 32 : keys_offset + (index + 1) * 32]
        for index in range(required)
    ]


def validate_signed_transaction(
    prepared_transaction: str,
    signed_transaction: str,
    wallet_address: str,
) -> ValidatedSignedTransaction:
    """Bind signed bytes to the prepared message and verify the active wallet."""

    try:
        prepared_signatures, prepared_message = _envelope(prepared_transaction)
        signed_signatures, signed_message = _envelope(signed_transaction)
        required_signers = _required_signers(signed_message)
        wallet_key = bytes(base58.b58decode(wallet_address))
        if len(wallet_key) != 32:
            raise ValueError("wallet public key must be 32 bytes")
    except TradingPolicyError:
        raise
    except Exception as exc:
        raise TradingPolicyError(
            "签名交易格式无效",
            code="SIGNED_TRANSACTION_INVALID",
        ) from exc

    if prepared_message != signed_message:
        raise TradingPolicyError(
            "签名交易与已审核交易不一致，请重新准备交易",
            code="TRANSACTION_MESSAGE_MISMATCH",
        )
    if len(prepared_signatures) != len(signed_signatures):
        raise TradingPolicyError(
            "签名数量与已准备交易不一致",
            code="TRANSACTION_SIGNATURE_COUNT_MISMATCH",
        )
    try:
        signer_index = required_signers.index(wallet_key)
    except ValueError as exc:
        raise TradingPolicyError(
            "当前登录钱包不是这笔交易的必要签名人",
            code="WALLET_NOT_REQUIRED_SIGNER",
        ) from exc
    if signer_index >= len(signed_signatures):
        raise TradingPolicyError(
            "签名交易缺少当前钱包签名",
            code="WALLET_SIGNATURE_MISSING",
        )
    wallet_signature = signed_signatures[signer_index]
    if not any(wallet_signature):
        raise TradingPolicyError(
            "签名交易缺少当前钱包签名",
            code="WALLET_SIGNATURE_MISSING",
        )
    try:
        VerifyKey(wallet_key).verify(signed_message, wallet_signature)
    except BadSignatureError as exc:
        raise TradingPolicyError(
            "当前钱包签名校验失败",
            code="WALLET_SIGNATURE_INVALID",
        ) from exc

    prepared_hash = hashlib.sha256(prepared_message).hexdigest()
    signed_hash = hashlib.sha256(signed_message).hexdigest()
    first_signature = signed_signatures[0]
    return ValidatedSignedTransaction(
        prepared_message_hash=prepared_hash,
        signed_message_hash=signed_hash,
        wallet_signature=base58.b58encode(wallet_signature).decode("ascii"),
        transaction_signature=(
            base58.b58encode(first_signature).decode("ascii")
            if any(first_signature)
            else None
        ),
    )

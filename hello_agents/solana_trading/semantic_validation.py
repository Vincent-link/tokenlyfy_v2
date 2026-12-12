"""Independent, deliberately narrow verifier for Metis swaps.

Only v0 ExactIn, classic SPL endpoints, existing token accounts, and the explicitly
listed DEX variants are supported. Restricted Token-2022 intermediate vaults
are checked separately. Unknown instructions/accounts fail closed.
The Solana SDK parses the wire format; a trusted RPC resolves ALTs and simulates
the unchanged unsigned message. No method in this module broadcasts a transaction.

Route layout: Jupiter's on-chain IDL C88XWfp26heEmDkmfSzeXP7Fd7GQJ2j9dDTUsyiZbUTa
(owned by JUP6...), shared_accounts_route_v2 / route_v2 / RoutePlanStepV2. See the release
notes at https://t.me/s/jup_dev/146 and docs/solana-swap-validation.md.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import struct
import time
from dataclasses import asdict, dataclass
from typing import Any

from solders.address_lookup_table_account import AddressLookupTable
from solders.message import MessageV0, to_bytes_versioned
from solders.pubkey import Pubkey
from solders.transaction import VersionedTransaction

from .constants import SOL_MINT
from .errors import TradingPolicyError

_logger = logging.getLogger(__name__)

POLICY_VERSION = "metis-spl-v1"
TOKEN = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
SYSTEM = "11111111111111111111111111111111"
COMPUTE = "ComputeBudget111111111111111111111111111111"
MEMO = "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"
JUPITER = "JUP6LkbZbjS1jKKwapdHNy74zcZ3tLUZoi5QNyVTaV4"
ALT = "AddressLookupTab1e1111111111111111111111111"
ASSOCIATED_TOKEN = "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL"
ROUTE_DISCRIMINATOR = bytes.fromhex("d19853937cfed8e9")
DIRECT_ROUTE_DISCRIMINATOR = bytes.fromhex("bb64facc31c4af14")
MAX_NETWORK_FEE = 100_000  # 0.0001 SOL; no tips/rent/SOL transfers are supported.
SIGNATURE_FEE_LAMPORTS = 5_000  # This policy accepts exactly one signature.
MAX_PLATFORM_FEE_BPS = 10
# Enum discriminants from Jupiter's deployed IDL, not API-provided program IDs.
DEX_VARIANTS = {
    17: ("Whirlpool", "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc", True),
    38: ("Meteora DLMM", "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo", False),
    47: ("Whirlpool", "whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc", True),
    75: ("Meteora DLMM", "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo", False),
    108: ("Meteora DAMM v2", "cpamdpZCGKUy5JxQXB4dcpGPiikHawvSWAd6mEn1sGG", False),
    141: ("BisonFi", "BiSoNHVpsVZW2F7rx2eQ59yQwKxzU5NvBcmKshCSUypi", True),
    # BisonFiMarketBacked: deployed IDL variant 177 has one a_to_b bool,
    # uses the same BisonFi program, and retains the API label "BisonFi".
    177: ("BisonFi", "BiSoNHVpsVZW2F7rx2eQ59yQwKxzU5NvBcmKshCSUypi", True),
}
SUPPORTED_DEX_LABELS = frozenset(row[0] for row in DEX_VARIANTS.values())


def _require_supported_variant(condition: bool, row: dict) -> None:
    if condition:
        return
    details = {"route_reason": "dex_variant"}
    label = (row.get("swapInfo") or {}).get("label")
    if isinstance(label, str) and label in SUPPORTED_DEX_LABELS:
        # An API label is only a hint for excluding a route on a fresh quote.
        # It never authorizes an unknown instruction. Kept out of public errors.
        details["unsupported_dex"] = label
    raise TradingPolicyError("交易池指令版本暂不支持", code="TRANSACTION_ROUTE_UNSUPPORTED", details=details)


def require(condition: bool, code: str = "TRANSACTION_POLICY_REJECTED", *,
            route_reason: str | None = None) -> None:
    if not condition:
        raise TradingPolicyError("交易未通过独立校验", code=code,
                                 details={"route_reason": route_reason} if route_reason else None)


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _log_rejection(error: Exception) -> None:
    """Log only our source check, never provider data, keys or transaction bytes."""
    check, line = "unknown", 0
    tb = error.__traceback__
    while tb:
        code = tb.tb_frame.f_code
        if code.co_filename.rsplit("/", 1)[-1] in {
            "semantic_validation.py", "extended_validation.py", "account_lifecycle.py", "transaction_effects.py",
        } and code.co_name not in {"verify", "require"}:
            check, line = code.co_name, tb.tb_lineno
        tb = tb.tb_next
    _logger.warning("solana_transaction_validation_rejected check=%s:%s", check, line)


def message_hash(encoded: str) -> str:
    tx = VersionedTransaction.from_bytes(base64.b64decode(encoded, validate=True))
    return hashlib.sha256(to_bytes_versioned(tx.message)).hexdigest()


@dataclass(frozen=True)
class SwapContext:
    request_id: str
    wallet: str
    input_mint: str
    output_mint: str
    amount: int
    quoted_output: int
    minimum_output: int
    slippage_bps: int
    platform_fee_bps: int
    expires_at: int

    @classmethod
    def from_order(cls, request: Any, wallet: str, order: dict) -> "SwapContext":
        require(order.get("router") == "metis" and order.get("mode") == "manual",
                "TRANSACTION_ROUTE_UNSUPPORTED", route_reason="router")
        require(order.get("gasless") is False and order.get("swapMode", "ExactIn") == "ExactIn",
                "TRANSACTION_ROUTE_UNSUPPORTED", route_reason="swap_mode")
        require(SOL_MINT not in (request.input_mint, request.output_mint),
                "TRANSACTION_ROUTE_UNSUPPORTED", route_reason="native_sol")
        require(order.get("inputMint") == request.input_mint and order.get("outputMint") == request.output_mint)
        require(order.get("taker") == wallet)
        require(not order.get("referralAccount") and order.get("receiver") in (None, "", wallet))
        require(order.get("feePayer") in (None, "", wallet) and order.get("rentPayer") in (None, "", wallet))
        amount, out = int(order["inAmount"]), int(order["outAmount"])
        slippage = int(order["slippageBps"])
        fee = int(order["feeBps"])
        require(amount == int(request.amount) and 0 < amount < 2**64 and 0 < out < 2**64)
        require(slippage == (request.slippage_bps if request.slippage_bps is not None else 50))
        require(10 <= slippage <= 300 and 0 <= fee <= MAX_PLATFORM_FEE_BPS)
        require(int((order.get("platformFee") or {}).get("feeBps", 0)) == fee)
        require(order.get("feeMint") in (None, request.output_mint))
        minimum = out * (10_000 - slippage) // 10_000
        require(minimum > 0 and int(order["otherAmountThreshold"]) == minimum)
        return cls(str(order["requestId"]), wallet, request.input_mint, request.output_mint,
                   amount, out, minimum, slippage, fee, int(time.time()) + 45)


def _raw(account: dict | None) -> bytes:
    require(isinstance(account, dict))
    data = account.get("data")
    require(isinstance(data, list) and len(data) == 2 and data[1] == "base64")
    return base64.b64decode(data[0], validate=True)


def _token2022_extensions(raw: bytes, *, account_type: int, base_size: int) -> dict[int, bytes]:
    """Decode the SPL TLV envelope; unknown extensions are rejected by callers."""
    if len(raw) == base_size:
        return {}
    require(len(raw) >= 166 and len(raw) != 355 and raw[165] == account_type)
    require(not any(raw[base_size:165]))
    extensions, cursor = {}, 166
    while cursor < len(raw):
        if not any(raw[cursor:]):  # Unallocated, zero-filled trailing space.
            break
        require(cursor + 4 <= len(raw))
        kind, size = struct.unpack_from("<HH", raw, cursor)
        cursor += 4
        require(kind > 0 and kind not in extensions and cursor + size <= len(raw))
        extensions[kind] = raw[cursor:cursor + size]
        cursor += size
    return extensions


def _check_intermediate_mint(account: dict) -> None:
    require(account.get("owner") == TOKEN_2022 and not account.get("executable"))
    raw = _raw(account)
    require(len(raw) >= 82 and raw[45] == 1)
    extensions = _token2022_extensions(raw, account_type=1, base_size=82)
    # Metadata has no transfer behavior. A TransferHook extension is accepted
    # only with a null program ID, which means no hook is invoked. Transfer
    # fees, permanent delegates, confidential transfers, etc. remain unsupported.
    require(set(extensions) <= {14, 18, 19}, "TRANSACTION_ROUTE_UNSUPPORTED", route_reason="token_program")
    if 14 in extensions:
        require(len(extensions[14]) == 64)
        require(extensions[14][32:] == bytes(32), "TRANSACTION_ROUTE_UNSUPPORTED", route_reason="token_program")
    if 18 in extensions:
        require(len(extensions[18]) == 64)
    if 19 in extensions:
        require(len(extensions[19]) >= 80)


def token_account(account: dict | None, *, allow_token2022: bool = False) -> tuple[str, str, int]:
    require(isinstance(account, dict) and not account.get("executable"))
    program = account.get("owner")
    require(program == TOKEN or (allow_token2022 and program == TOKEN_2022),
            "TRANSACTION_ROUTE_UNSUPPORTED", route_reason="token_program")
    raw = _raw(account)
    require(len(raw) >= 165 and raw[108] == 1)
    if program == TOKEN_2022:
        extensions = _token2022_extensions(raw, account_type=2, base_size=165)
        require(set(extensions) <= {7, 15}, "TRANSACTION_ROUTE_UNSUPPORTED", route_reason="token_program")
        require(extensions.get(7, b"") == b"" and extensions.get(15, b"\0") == b"\0")
        require(raw[109:113] == bytes(4))  # No wrapped-native Token-2022 accounts.
    else:
        require(len(raw) == 165)
    # No delegates or custom close authority in this first supported subset.
    require(raw[72:76] == bytes(4) and raw[129:133] == bytes(4))
    return str(Pubkey(raw[:32])), str(Pubkey(raw[32:64])), int.from_bytes(raw[64:72], "little")


def _route(data: bytes, ctx: SwapContext, api_plan: list) -> tuple[int | None, set[str], list[dict]]:
    require(len(data) >= 34 and data[:8] in (ROUTE_DISCRIMINATOR, DIRECT_ROUTE_DISCRIMINATOR),
            "TRANSACTION_ROUTE_UNSUPPORTED", route_reason="route_instruction")
    shared = data[:8] == ROUTE_DISCRIMINATOR
    authority_id = data[8] if shared else None
    amount, out, slippage, fee, positive_fee, count = struct.unpack_from("<QQHHHI", data, 9 if shared else 8)
    require((amount, out, slippage, fee, positive_fee) ==
            (ctx.amount, ctx.quoted_output, ctx.slippage_bps, ctx.platform_fee_bps, 0))
    require(0 < count <= 8 and len(api_plan) == count)
    # Non-shared routes currently support a single pool only. Multi-hop routes
    # need separate wallet-intermediate-account validation before acceptance.
    require(shared or count == 1, "TRANSACTION_ROUTE_UNSUPPORTED", route_reason="route_instruction")
    cursor, programs, steps, allocation = (35 if shared else 34), set(), [], {}
    for row in api_plan:
        require(cursor < len(data))
        variant = data[cursor]
        cursor += 1
        _require_supported_variant(variant in DEX_VARIANTS, row)
        label, program, has_bool = DEX_VARIANTS[variant]
        if has_bool:
            require(cursor < len(data) and data[cursor] in (0, 1))
            cursor += 1
        # Deployed IDL: WhirlpoolSwapV2 has Option<RemainingAccountsInfo>;
        # MeteoraDlmmSwapV2 has RemainingAccountsInfo directly. Only the empty
        # form is supported here; hooks/supplemental accounts need separate
        # validation, not a blind skip over provider-controlled bytes.
        remaining_info = variant == 75
        if variant == 47:
            require(cursor < len(data) and data[cursor] in (0, 1))
            remaining_info = data[cursor] == 1
            cursor += 1
        if remaining_info:
            require(cursor + 4 <= len(data))
            slices = struct.unpack_from("<I", data, cursor)[0]
            _require_supported_variant(slices == 0, row)
            cursor += 4
        require(cursor + 4 <= len(data))
        bps, src, dst = struct.unpack_from("<HBB", data, cursor)
        cursor += 4
        require(0 < bps <= 10_000 and src != dst)
        info = row.get("swapInfo") or {}
        require(info.get("label") == label and row.get("bps") == bps)
        allocation[src] = allocation.get(src, 0) + bps
        programs.add(program)
        steps.append({"variant": variant, "program": program, "pool": str(Pubkey.from_string(info["ammKey"])),
                      "inputMint": info["inputMint"], "outputMint": info["outputMint"],
                      "inputIndex": src, "outputIndex": dst})
    require(cursor == len(data) and all(x == 10_000 for x in allocation.values()))
    # Bind the route graph to the two requested mints, including intermediate hops.
    nodes: dict[int, str] = {0: ctx.input_mint}
    for step in steps:
        src, dst = step["inputIndex"], step["outputIndex"]
        require(nodes.get(src) == step["inputMint"])
        require(dst not in nodes or nodes[dst] == step["outputMint"])
        nodes[dst] = step["outputMint"]
    sinks = set(nodes) - set(allocation)
    require(len(sinks) == 1 and nodes[next(iter(sinks))] == ctx.output_mint)
    return authority_id, programs, steps


class MetisTransactionValidator:
    def __init__(self, client: Any):
        self.client = client

    async def _accounts(self, keys: list[str], slot: int = 0) -> tuple[int, list]:
        require(0 < len(keys) <= 100)
        reply = await self.client._rpc("getMultipleAccounts", [keys, {
            "encoding": "base64", "commitment": "confirmed", "minContextSlot": slot,
        }])
        result = reply["result"]
        require(result["context"]["slot"] >= slot and len(result["value"]) == len(keys))
        return result["context"]["slot"], result["value"]

    async def verify(self, *, request: Any, wallet: str, order: dict) -> dict:
        try:
            from .extended_validation import ExtendedMetisTransactionValidator
            if SOL_MINT in (request.input_mint, request.output_mint):
                return await ExtendedMetisTransactionValidator(self.client)._verify(request=request, wallet=wallet, order=order)
            try:
                return await self._verify(request=request, wallet=wallet, order=order)
            except TradingPolicyError as exc:
                if exc.code != "TRANSACTION_ROUTE_UNSUPPORTED" or exc.details.get("route_reason") not in {"token_program", "account_setup"}:
                    raise
                # The extended policy repeats the complete review, never skips
                # a failed legacy check. Legacy receipts retain their policy.
                return await ExtendedMetisTransactionValidator(self.client)._verify(request=request, wallet=wallet, order=order)
        except TradingPolicyError as exc:
            _log_rejection(exc)
            raise
        except (ValueError, TypeError, KeyError, IndexError, struct.error) as exc:
            _log_rejection(exc)
            raise TradingPolicyError("交易数据无法完整解析", code="TRANSACTION_POLICY_REJECTED") from exc

    async def _verify(self, *, request: Any, wallet: str, order: dict) -> dict:
        ctx = SwapContext.from_order(request, wallet, order)
        encoded = order["transaction"]
        raw = base64.b64decode(encoded, validate=True)
        require(len(raw) <= 1232)
        tx = VersionedTransaction.from_bytes(raw)
        tx.sanitize()
        require(bytes(tx) == raw)
        m = tx.message
        require(isinstance(m, MessageV0), "TRANSACTION_ROUTE_UNSUPPORTED", route_reason="transaction_version")
        require(m.header.num_required_signatures == 1 and m.header.num_readonly_signed_accounts == 0)
        require(len(tx.signatures) == 1 and bytes(tx.signatures[0]) == bytes(64))
        keys = list(map(str, m.account_keys))
        require(keys[0] == wallet and not tx.uses_durable_nonce())
        static_count = len(keys)
        writable = [i < static_count - m.header.num_readonly_unsigned_accounts for i in range(static_count)]
        slot, loaded = 0, {"writable": [], "readonly": []}
        if m.address_table_lookups:
            lookup_keys = [str(x.account_key) for x in m.address_table_lookups]
            require(len(set(lookup_keys)) == len(lookup_keys))
            slot, tables = await self._accounts(lookup_keys)
            for lookup, account in zip(m.address_table_lookups, tables):
                require(account is not None and account.get("owner") == ALT and not account.get("executable"))
                table = AddressLookupTable.deserialize(_raw(account))
                require(table.meta.deactivation_slot == 2**64 - 1)
                active = len(table.addresses) if table.meta.last_extended_slot < slot else table.meta.last_extended_slot_start_index
                for name, indexes in (("writable", lookup.writable_indexes), ("readonly", lookup.readonly_indexes)):
                    for i in indexes:
                        require(i < active)
                        loaded[name].append(str(table.addresses[i]))
            keys += loaded["writable"] + loaded["readonly"]
            writable += [True] * len(loaded["writable"]) + [False] * len(loaded["readonly"])
        require(len(keys) <= 100 and len(set(keys)) == len(keys))
        slot, accounts = await self._accounts(keys, slot)
        require(accounts[0]["owner"] == SYSTEM and not accounts[0]["executable"] and not _raw(accounts[0]))
        by_key = dict(zip(keys, accounts))
        route_ix, seen_compute, cu_limit, cu_price = None, set(), 0, 0
        for ix in m.instructions:
            program = keys[ix.program_id_index]
            require(not writable[ix.program_id_index])
            if program == COMPUTE:
                require(route_ix is None and not ix.accounts and len(ix.data) > 0)
                kind = ix.data[0]
                require(kind in (2, 3) and kind not in seen_compute)
                seen_compute.add(kind)
                if kind == 2:
                    require(len(ix.data) == 5)
                    cu_limit = int.from_bytes(ix.data[1:], "little")
                    require(0 < cu_limit <= 1_400_000)
                else:
                    require(len(ix.data) == 9)
                    cu_price = int.from_bytes(ix.data[1:], "little")
            else:
                # Reject ALL outer transfers, approvals, close/authority changes,
                # ATA creation, tips, and additional Jupiter calls.
                require(program == JUPITER and route_ix is None, "TRANSACTION_ROUTE_UNSUPPORTED",
                        route_reason="account_setup" if program == ASSOCIATED_TOKEN else "extra_instruction")
                route_ix = ix
        require(route_ix is not None and cu_limit > 0)
        expected_fee = SIGNATURE_FEE_LAMPORTS + (cu_limit * cu_price + 999_999) // 1_000_000
        require(expected_fee <= MAX_NETWORK_FEE, "NETWORK_FEE_LIMIT_EXCEEDED")
        authority_id, programs, steps = _route(bytes(route_ix.data), ctx, order.get("routePlan") or [])
        a = [keys[i] for i in route_ix.accounts]
        event = str(Pubkey.find_program_address([b"__event_authority"], Pubkey.from_string(JUPITER))[0])
        direct = authority_id is None
        authority = fee_account = shared_source = shared_destination = None
        if direct:
            require(len(a) >= 10)
            require(a[5:7] == [TOKEN, TOKEN], "TRANSACTION_ROUTE_UNSUPPORTED", route_reason="token_program")
            require(len(a) >= 10 and a[0] == wallet and
                    a[3:7] == [ctx.input_mint, ctx.output_mint, TOKEN, TOKEN])
            # Optional alternate destination must be absent (Anchor's sentinel).
            require(a[7:10] == [JUPITER, event, JUPITER])
            source, destination = a[1:3]
            remaining_start = 10
            if ctx.platform_fee_bps:
                require(len(a) > 10)
                fee_account = a[10]
                fee_token = token_account(by_key.get(fee_account))
                require(fee_token[0] == ctx.output_mint and fee_token[1] != wallet)
                require(fee_account not in (source, destination) and writable[keys.index(fee_account)])
                remaining_start += 1
            token_bindings = [(source, ctx.input_mint, wallet), (destination, ctx.output_mint, wallet)]
        else:
            require(len(a) >= 12)
            require(a[8:10] == [TOKEN, TOKEN], "TRANSACTION_ROUTE_UNSUPPORTED", route_reason="token_program")
            require(len(a) >= 12 and a[1] == wallet and a[6:10] == [ctx.input_mint, ctx.output_mint, TOKEN, TOKEN])
            authority = str(Pubkey.find_program_address([b"authority", bytes([authority_id])], Pubkey.from_string(JUPITER))[0])
            require(a[0] == authority and a[10:12] == [event, JUPITER])
            source, destination, shared_source, shared_destination = a[2], a[5], a[3], a[4]
            require(wallet not in a[12:] and source not in a[12:] and destination not in a[12:])
            remaining_start = 12
            token_bindings = [(source, ctx.input_mint, wallet), (destination, ctx.output_mint, wallet),
                              (shared_source, ctx.input_mint, authority), (shared_destination, ctx.output_mint, authority)]
        require(source != destination)
        for key, mint, owner in token_bindings:
            token = token_account(by_key.get(key))
            require(token[:2] == (mint, owner) and writable[keys.index(key)])
        for mint in (ctx.input_mint, ctx.output_mint):
            require(by_key[mint]["owner"] == TOKEN and len(_raw(by_key[mint])) == 82 and not writable[keys.index(mint)])
        used = set(route_ix.accounts)
        pools = {step["pool"] for step in steps}
        for step in steps:
            require(step["pool"] in a[remaining_start:] and by_key[step["pool"]]["owner"] == step["program"])
        mint_set = {step[k] for step in steps for k in ("inputMint", "outputMint")}
        intermediate_mints = set()
        for mint in mint_set:
            account = by_key.get(mint)
            if account and account.get("owner") == TOKEN_2022:
                require(mint not in (ctx.input_mint, ctx.output_mint) and not writable[keys.index(mint)])
                _check_intermediate_mint(account)
                intermediate_mints.add(mint)
        intermediate_accounts, direct_accounts = {}, {}
        # Whirlpool SwapV2 requires the Memo program even on classic SPL pairs.
        # It may only appear read-only within the reviewed Jupiter instruction.
        auxiliary_programs = {MEMO} if any(step["variant"] == 47 for step in steps) else set()
        allowed_programs = programs | auxiliary_programs | {JUPITER, TOKEN, COMPUTE}
        if intermediate_mints:
            allowed_programs.add(TOKEN_2022)
        for i, (key, account) in enumerate(zip(keys, accounts)):
            if account and account.get("executable"):
                require(key in allowed_programs and not writable[i])
            if not writable[i] or i == 0:
                continue
            require(i in used and account is not None and not account.get("executable"))
            if account["owner"] in (TOKEN, TOKEN_2022):
                mint, owner, _ = token_account(account, allow_token2022=True)
                require(mint in mint_set)
                if account["owner"] == TOKEN_2022:
                    require(mint in intermediate_mints and owner != wallet)
                    intermediate_accounts[key] = mint
                if owner == wallet:
                    require(key in (source, destination))
                elif direct and key == fee_account:
                    # This declared output-fee account may have an on-curve
                    # owner. Its only permitted credit is the capped output fee;
                    # it cannot receive the user's input or existing balances.
                    continue
                else:
                    # Pool vault authorities may be DEX PDAs, not pool addresses.
                    require(owner == authority or owner in pools or owner in a[remaining_start:])
                    require(not Pubkey.from_string(owner).is_on_curve())
                    if direct:
                        direct_accounts[key] = mint
            else:
                require(account["owner"] in programs)
        if direct:
            require(set(direct_accounts.values()) == {ctx.input_mint, ctx.output_mint})
        post_keys = [source, destination, *sorted(intermediate_accounts)] + ([fee_account] if fee_account else [])
        reply = await self.client._rpc("simulateTransaction", [encoded, {
            "encoding": "base64", "sigVerify": False, "replaceRecentBlockhash": False,
            "commitment": "confirmed", "minContextSlot": slot, "innerInstructions": True,
            "accounts": {"encoding": "base64", "addresses": post_keys},
        }])
        sim = reply["result"]["value"]
        require(reply["result"]["context"]["slot"] >= slot)
        require(sim.get("err") is None, "TRANSACTION_SIMULATION_FAILED")
        require(sim.get("loadedAddresses", {"writable": [], "readonly": []}) == loaded)
        proof = {
            "version": POLICY_VERSION, "context": asdict(ctx), "messageHash": message_hash(encoded),
            "accountKeys": keys, "loadedAddresses": loaded,
            "source": source, "destination": destination, "sharedSource": shared_source, "sharedDestination": shared_destination,
            "routeKind": "direct" if direct else "shared", "directTokenAccounts": direct_accounts,
            "outputFeeAccount": fee_account,
            "intermediateToken2022Accounts": intermediate_accounts,
            "auxiliaryPrograms": sorted(auxiliary_programs),
            "programs": sorted(programs), "networkFeeLamports": expected_fee,
            "simulationSlot": reply["result"]["context"]["slot"],
        }
        self._check_effects(proof, sim)
        post = sim.get("accounts")
        require(isinstance(post, list) and len(post) == len(post_keys))
        for key, after in zip(post_keys, post):
            # Outside the amount field, a normal SPL swap cannot mutate authority,
            # delegation, close authority, state, rent, or account ownership.
            before_raw, after_raw = _raw(by_key[key]), _raw(after)
            require(after["owner"] == by_key[key]["owner"] and not after.get("executable"))
            require(before_raw[:64] == after_raw[:64] and before_raw[72:] == after_raw[72:])
            require(after["lamports"] == by_key[key]["lamports"])
        require(time.time() < ctx.expires_at, "TRANSACTION_REVIEW_EXPIRED")
        proof["summaryHash"] = digest(proof)
        return proof

    @staticmethod
    def _check_effects(proof: dict, meta: dict) -> None:
        ctx = SwapContext(**proof["context"])
        keys = proof["accountKeys"]
        direct = proof.get("routeKind", "shared") == "direct"
        direct_accounts = proof.get("directTokenAccounts", {})
        fee_account = proof.get("outputFeeAccount")
        intermediate_accounts = proof.get("intermediateToken2022Accounts", {})
        auxiliary_programs = set(proof.get("auxiliaryPrograms", []))
        require(auxiliary_programs <= {MEMO})
        pre, post = meta.get("preBalances"), meta.get("postBalances")
        require(isinstance(pre, list) and isinstance(post, list) and len(pre) == len(keys) == len(post))
        fee = meta.get("fee")
        require(type(fee) is int and fee == proof["networkFeeLamports"] and 0 < fee <= MAX_NETWORK_FEE)
        require(pre[0] - post[0] == fee)
        # Wrapped SOL inside the route moves lamports with its token amount.
        # All other accounts must retain their lamports (no tips/rent/closures).
        native_before = {r["accountIndex"]: int(r["uiTokenAmount"]["amount"])
                         for r in meta.get("preTokenBalances", []) if r.get("mint") == SOL_MINT}
        native_after = {r["accountIndex"]: int(r["uiTokenAmount"]["amount"])
                        for r in meta.get("postTokenBalances", []) if r.get("mint") == SOL_MINT}
        require(set(native_before) == set(native_after))
        for i in range(1, len(keys)):
            require(post[i] - pre[i] == native_after.get(i, 0) - native_before.get(i, 0))
        balances = []
        for name in ("preTokenBalances", "postTokenBalances"):
            rows = meta.get(name)
            require(isinstance(rows, list) and bool(rows))
            own = {}
            seen_intermediates = set()
            for row in rows:
                idx = row["accountIndex"]
                require(type(idx) is int and 0 <= idx < len(keys))
                key = keys[idx]
                if row.get("programId") == TOKEN_2022 or key in intermediate_accounts:
                    require(key in intermediate_accounts and row.get("programId") == TOKEN_2022)
                    require(row["mint"] == intermediate_accounts[key] and row.get("owner") != ctx.wallet)
                    require(key not in seen_intermediates)
                    seen_intermediates.add(key)
                if row.get("owner") == ctx.wallet:
                    require(row.get("programId") == TOKEN)
                    idx = row["accountIndex"]
                    require(type(idx) is int and 0 <= idx < len(keys) and idx not in own)
                    own[idx] = (row["mint"], int(row["uiTokenAmount"]["amount"]))
            require(seen_intermediates == set(intermediate_accounts))
            balances.append(own)
        si, di = keys.index(proof["source"]), keys.index(proof["destination"])
        before, after = balances
        require(set(before) == set(after) == {si, di})
        require(before[si][0] == after[si][0] == ctx.input_mint and before[di][0] == after[di][0] == ctx.output_mint)
        require(before[si][1] - after[si][1] == ctx.amount)
        require(after[di][1] - before[di][1] >= ctx.minimum_output)
        inner = meta.get("innerInstructions")
        require(isinstance(inner, list) and bool(inner))
        spent = received = paid_fee = 0
        for group in inner:
            for ix in group.get("instructions", []):
                program = ix.get("programId")
                # getTransaction(base64) uses compiled CPI instructions.
                if program is None:
                    program = keys[ix["programIdIndex"]]
                token_programs = {TOKEN, TOKEN_2022} if intermediate_accounts else {TOKEN}
                require(program in set(proof["programs"]) | auxiliary_programs | token_programs | {JUPITER})
                if program == MEMO:
                    require(not ix.get("accounts"))
                    if "parsed" in ix:
                        require(isinstance(ix["parsed"], str) and len(ix["parsed"].encode()) <= 256)
                    else:
                        import base58
                        memo = base58.b58decode(ix["data"])
                        require(len(memo) <= 256)
                        memo.decode("utf-8", errors="strict")
                if program not in token_programs:
                    continue
                mint = None
                if "parsed" in ix:
                    parsed = ix["parsed"]
                    require(parsed.get("type") in ("transfer", "transferChecked"))
                    require(program != TOKEN_2022 or parsed.get("type") == "transferChecked")
                    info = parsed["info"]
                    src, dst = info["source"], info["destination"]
                    mint = info.get("mint")
                    amount = int(info.get("amount", (info.get("tokenAmount") or {}).get("amount", -1)))
                else:
                    import base58
                    data = base58.b58decode(ix["data"])
                    require(len(data) in (9, 10) and data[0] in (3, 12))
                    require(len(data) == (9 if data[0] == 3 else 10))
                    require(program != TOKEN_2022 or data[0] == 12)
                    indexes = ix["accounts"]
                    require(len(indexes) == (3 if data[0] == 3 else 4))
                    src, dst = keys[indexes[0]], keys[indexes[1 if data[0] == 3 else 2]]
                    if data[0] == 12:
                        mint = keys[indexes[1]]
                    amount = int.from_bytes(data[1:9], "little")
                if program == TOKEN_2022:
                    require(src in intermediate_accounts and dst in intermediate_accounts)
                    require(mint == intermediate_accounts[src] == intermediate_accounts[dst])
                if direct:
                    require(program == TOKEN and amount >= 0)
                    if src == proof["source"]:
                        require(direct_accounts.get(dst) == ctx.input_mint)
                        spent += amount
                    elif dst == proof["destination"]:
                        require(direct_accounts.get(src) == ctx.output_mint)
                        received += amount
                    elif src == proof["destination"] and fee_account and dst == fee_account:
                        paid_fee += amount
                        # Fees can spend only newly received output, never an
                        # existing wallet balance; cap against actual proceeds.
                        require(paid_fee <= received * ctx.platform_fee_bps // 10_000)
                    else:
                        require(False)
                    continue
                if src == proof["source"]:
                    require(dst == proof["sharedSource"])
                    spent += amount
                if dst == proof["destination"]:
                    require(src == proof["sharedDestination"])
                    received += amount
                require(src != proof["destination"] and dst != proof["source"])
        require(spent == ctx.amount and received - paid_fee >= ctx.minimum_output)
        if direct:
            require(after[di][1] - before[di][1] == received - paid_fee)
            if fee_account:
                amounts = []
                for name in ("preTokenBalances", "postTokenBalances"):
                    rows = [r for r in meta[name] if keys[r["accountIndex"]] == fee_account]
                    require(len(rows) == 1 and rows[0].get("programId") == TOKEN and rows[0]["mint"] == ctx.output_mint)
                    amounts.append(int(rows[0]["uiTokenAmount"]["amount"]))
                require(amounts[1] - amounts[0] == paid_fee)

    def check_record(self, intent: dict, *, allow_expired: bool = False) -> dict:
        proof = intent.get("validation")
        if isinstance(proof, dict) and proof.get("version") == "metis-accounts-v2":
            from .extended_validation import ExtendedMetisTransactionValidator
            return ExtendedMetisTransactionValidator(self.client).check_record(intent, allow_expired=allow_expired)
        require(isinstance(proof, dict) and proof.get("version") == POLICY_VERSION)
        body = {k: v for k, v in proof.items() if k != "summaryHash"}
        require(digest(body) == proof.get("summaryHash"))
        ctx = SwapContext(**proof["context"])
        require((ctx.request_id, ctx.wallet, ctx.input_mint, ctx.output_mint, str(ctx.amount)) ==
                (intent["request_id"], intent["wallet_address"], intent["input_mint"], intent["output_mint"], intent["amount"]))
        require(message_hash(intent["order"]["transaction"]) == proof["messageHash"])
        require(allow_expired or time.time() < ctx.expires_at, "TRANSACTION_REVIEW_EXPIRED")
        return proof

    async def verify_confirmed(self, intent: dict) -> bool:
        if (intent.get("validation") or {}).get("version") == "metis-accounts-v2":
            from .extended_validation import ExtendedMetisTransactionValidator
            return await ExtendedMetisTransactionValidator(self.client).verify_confirmed(intent)
        proof = self.check_record(intent, allow_expired=True)
        reply = await self.client._rpc("getTransaction", [intent["signature"], {
            "encoding": "base64", "commitment": "confirmed", "maxSupportedTransactionVersion": 0,
        }])
        result = reply.get("result")
        if result is None:
            return False
        require(message_hash(result["transaction"][0]) == proof["messageHash"])
        require(result["meta"]["err"] is None and result["meta"].get("loadedAddresses") == proof["loadedAddresses"])
        self._check_effects(proof, result["meta"])
        return True

    @staticmethod
    def summary(proof: dict) -> dict:
        ctx = proof["context"]
        summary = {"version": proof["version"], "summaryHash": proof["summaryHash"],
                "messageHash": proof["messageHash"], "wallet": ctx["wallet"],
                "inputMint": ctx["input_mint"], "outputMint": ctx["output_mint"],
                "inputAmount": str(ctx["amount"]), "minimumOutputAmount": str(ctx["minimum_output"]),
                "networkFeeLamports": proof["networkFeeLamports"],
                "simulationSlot": proof["simulationSlot"], "expiresAt": ctx["expires_at"]}
        if proof["version"] == "metis-accounts-v2":
            plan = proof["accountPlan"]
            created = plan["creates"]
            native = plan["nativeAccount"]
            native_before = proof["tokenAccounts"].get(native, {})
            summary.update(
                accountRentLamports=sum(c["rent"] for c in created.values() if c["new"]),
                refundableRentLamports=sum(
                    created[k]["rent"] if k in created and created[k]["new"] else
                    proof["tokenAccounts"][k]["lamports"] - proof["tokenAccounts"][k]["amount"]
                    for k in plan["closes"]
                ),
                existingWrappedSolLamports=native_before.get("amount", 0),
                requiredSolLamports=proof["requiredSolLamports"],
            )
        return summary

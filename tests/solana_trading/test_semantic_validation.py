"""Adversarial binary fixtures. All keys/data are synthetic; RPC never broadcasts."""

import asyncio
import base64
import copy
import struct
import time

import pytest
from solders.address_lookup_table_account import AddressLookupTableAccount
from solders.hash import Hash
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.message import MessageV0
from solders.pubkey import Pubkey
from solders.signature import Signature
from solders.transaction import VersionedTransaction

from hello_agents.solana_trading.errors import TradingPolicyError
from hello_agents.solana_trading.models import SwapOrderRequest
from hello_agents.solana_trading.semantic_validation import (
    ALT, ASSOCIATED_TOKEN, COMPUTE, DEX_VARIANTS, JUPITER, MEMO, ROUTE_DISCRIMINATOR, SYSTEM, TOKEN, TOKEN_2022,
    MetisTransactionValidator, digest,
)


def pk(value):
    return Pubkey.from_string(value)


def account(owner, data=b"", *, lamports=2_039_280, executable=False):
    return {"owner": owner, "lamports": lamports, "executable": executable,
            "data": [base64.b64encode(data).decode(), "base64"]}


def token(mint, owner, amount):
    data = bytearray(165)
    data[:32], data[32:64] = bytes(pk(mint)), bytes(pk(owner))
    data[64:72], data[108] = amount.to_bytes(8, "little"), 1
    return account(TOKEN, data)


class Fixture:
    def __init__(self, *, alt=False, dex_variant=17, direction=1):
        self.wallet = str(Keypair.from_seed(bytes([41]) * 32).pubkey())
        self.input, self.output = str(Pubkey.new_unique()), str(Pubkey.new_unique())
        self.source, self.destination = str(Pubkey.new_unique()), str(Pubkey.new_unique())
        self.shared_source, self.shared_destination = str(Pubkey.new_unique()), str(Pubkey.new_unique())
        assert dex_variant in (17, 47, 75, 177)
        # Independent wire fixture for Jupiter's deployed BisonFiMarketBacked
        # variant; do not derive its discriminant/layout from the parser.
        self.dex, label = {
            17: ("whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc", "Whirlpool"),
            47: ("whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc", "Whirlpool"),
            75: ("LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo", "Meteora DLMM"),
            177: ("BiSoNHVpsVZW2F7rx2eQ59yQwKxzU5NvBcmKshCSUypi", "BisonFi"),
        }[dex_variant]
        self.pool = str(Pubkey.find_program_address([b"pool"], pk(self.dex))[0])
        self.authority = str(Pubkey.find_program_address([b"authority", bytes([0])], pk(JUPITER))[0])
        self.event = str(Pubkey.find_program_address([b"__event_authority"], pk(JUPITER))[0])
        self.accounts = {
            self.wallet: account(SYSTEM, lamports=10_000_000),
            self.source: token(self.input, self.wallet, 1000),
            self.destination: token(self.output, self.wallet, 0),
            self.shared_source: token(self.input, self.authority, 0),
            self.shared_destination: token(self.output, self.authority, 0),
            self.input: account(TOKEN, bytes(82)), self.output: account(TOKEN, bytes(82)),
            self.authority: account(SYSTEM), self.event: account(SYSTEM),
            self.pool: account(self.dex, b"pool data"),
            **{p: account(SYSTEM, executable=True) for p in (COMPUTE, JUPITER, TOKEN, self.dex)},
        }
        keys = [self.authority, self.wallet, self.source, self.shared_source,
                self.shared_destination, self.destination, self.input, self.output,
                TOKEN, TOKEN, self.event, JUPITER, self.dex, self.pool]
        self.metas = [AccountMeta(pk(k), k == self.wallet, k in {
            self.source, self.destination, self.shared_source, self.shared_destination, self.pool,
        }) for k in keys]
        if dex_variant == 47:
            self.accounts[MEMO] = account(SYSTEM, executable=True)
            self.metas.append(AccountMeta(pk(MEMO), False, False))
        swap_data = bytes([dex_variant]) + (bytes(4) if dex_variant == 75 else bytes([direction]))
        if dex_variant == 47:
            swap_data += b"\x00"  # None: no supplemental account slices.
        self.route_data = (ROUTE_DISCRIMINATOR + struct.pack("<BQQHHHI", 0, 1000, 2000, 50, 0, 0, 1)
                           + swap_data + struct.pack("<HBB", 10_000, 0, 1))
        self.prefix = [Instruction(pk(COMPUTE), b"\x02" + struct.pack("<I", 200_000), []),
                       Instruction(pk(COMPUTE), b"\x03" + struct.pack("<Q", 1000), [])]
        self.tables = []
        if alt:
            self.lookup = str(Pubkey.new_unique())
            addresses = [pk(self.input), pk(self.output), pk(TOKEN), pk(self.dex), pk(self.pool)]
            self.tables = [AddressLookupTableAccount(pk(self.lookup), addresses)]
            meta = struct.pack("<IQQBB", 1, 2**64 - 1, 5, 0, 0).ljust(56, b"\0")
            self.accounts[self.lookup] = account(ALT, meta + b"".join(map(bytes, addresses)))
        self.order = {"requestId": "fixture-request", "inputMint": self.input, "outputMint": self.output,
                      "taker": self.wallet, "router": "metis", "mode": "manual", "gasless": False,
                      "inAmount": "1000", "outAmount": "2000", "otherAmountThreshold": "1990",
                      "slippageBps": 50, "feeBps": 0, "platformFee": {"feeBps": 0},
                      "routePlan": [{"bps": 10_000, "swapInfo": {"label": label, "ammKey": self.pool,
                                       "inputMint": self.input, "outputMint": self.output}}]}
        self.request = SwapOrderRequest(input_mint=self.input, output_mint=self.output, amount="1000", slippage_bps=50)
        self.sim_mutation = lambda sim: None
        self.calls = []
        self.compile()
        self.validator = MetisTransactionValidator(self)

    def compile(self, *, extra=None):
        ix = Instruction(pk(JUPITER), self.route_data, self.metas)
        self.message = MessageV0.try_compile(pk(self.wallet), self.prefix + [ix] + (extra or []), self.tables, Hash.new_unique())
        tx = VersionedTransaction.populate(self.message, [Signature.default()] * self.message.header.num_required_signatures)
        self.order["transaction"] = base64.b64encode(bytes(tx)).decode()
        self.loaded = {"writable": [], "readonly": []}
        for lookup in self.message.address_table_lookups:
            table = next(t for t in self.tables if t.key == lookup.account_key)
            self.loaded["writable"] += [str(table.addresses[i]) for i in lookup.writable_indexes]
            self.loaded["readonly"] += [str(table.addresses[i]) for i in lookup.readonly_indexes]
        self.keys = list(map(str, self.message.account_keys)) + self.loaded["writable"] + self.loaded["readonly"]

    def simulate(self):
        pre = [self.accounts[k]["lamports"] for k in self.keys]
        post = pre.copy()
        post[0] -= 5200
        def balance(key, mint, amount):
            return {"accountIndex": self.keys.index(key), "mint": mint, "owner": self.wallet,
                    "programId": TOKEN, "uiTokenAmount": {"amount": str(amount)}}
        def transfer(src, dst, amount):
            return {"programId": TOKEN, "parsed": {"type": "transfer", "info": {
                "source": src, "destination": dst, "amount": str(amount), "authority": self.wallet}}}
        sim = {"err": None, "fee": 5200, "preBalances": pre, "postBalances": post,
               "loadedAddresses": self.loaded,
               "preTokenBalances": [balance(self.source, self.input, 1000), balance(self.destination, self.output, 0)],
               "postTokenBalances": [balance(self.source, self.input, 0), balance(self.destination, self.output, 2000)],
               "innerInstructions": [{"index": 2, "instructions": [
                   transfer(self.source, self.shared_source, 1000), transfer(self.shared_destination, self.destination, 2000)]}],
               "accounts": [token(self.input, self.wallet, 0), token(self.output, self.wallet, 2000)]}
        self.sim_mutation(sim)
        return sim

    async def _rpc(self, method, params):
        self.calls.append((method, params))
        assert method in {"getMultipleAccounts", "simulateTransaction", "getTransaction"}
        if method == "getMultipleAccounts":
            return {"result": {"context": {"slot": 100}, "value": [self.accounts.get(k) for k in params[0]]}}
        if method == "getTransaction":
            return {"result": {"transaction": [self.order["transaction"], "base64"], "meta": self.simulate()}}
        assert params[0] == self.order["transaction"]
        assert params[1]["replaceRecentBlockhash"] is False and params[1]["sigVerify"] is False
        return {"result": {"context": {"slot": 101}, "value": self.simulate()}}

    def verify(self):
        return asyncio.run(self.validator.verify(request=self.request, wallet=self.wallet, order=self.order))

    def intent(self, proof):
        return {"validation": proof, "request_id": self.order["requestId"], "wallet_address": self.wallet,
                "input_mint": self.input, "output_mint": self.output, "amount": "1000", "order": self.order,
                "signature": "test-signature"}


@pytest.mark.parametrize("alt", [False, True])
def test_valid_swap_resolves_alts_binds_message_and_confirms_effects(alt):
    f = Fixture(alt=alt)
    proof = f.verify()
    assert proof["networkFeeLamports"] == 5200
    assert f.validator.check_record(f.intent(proof)) == proof
    assert asyncio.run(f.validator.verify_confirmed(f.intent(proof))) is True


@pytest.mark.parametrize("alt", [False, True])
@pytest.mark.parametrize("direction", [0, 1])
def test_bison_market_backed_route_is_verified_and_confirmed(alt, direction):
    f = Fixture(alt=alt, dex_variant=177, direction=direction)
    proof = f.verify()
    assert proof["programs"] == ["BiSoNHVpsVZW2F7rx2eQ59yQwKxzU5NvBcmKshCSUypi"]
    assert proof["context"]["amount"] == 1000
    assert proof["context"]["minimum_output"] == 1990
    assert proof["networkFeeLamports"] == 5200
    assert asyncio.run(f.validator.verify_confirmed(f.intent(proof))) is True


@pytest.mark.parametrize("mutation", [
    "invalid_bool", "missing_bool", "truncated_step", "trailing_bytes",
    "wrong_pool_owner", "wrong_label", "wrong_receiver", "extra_wallet_token",
])
def test_bison_market_backed_keeps_binary_and_account_boundaries(mutation):
    f = Fixture(dex_variant=177)
    if mutation == "invalid_bool":
        f.route_data = f.route_data[:36] + b"\x02" + f.route_data[37:]
    elif mutation == "missing_bool":
        f.route_data = f.route_data[:36] + f.route_data[37:]
    elif mutation == "truncated_step":
        f.route_data = f.route_data[:-1]
    elif mutation == "trailing_bytes":
        f.route_data += b"\x00"
    elif mutation == "wrong_pool_owner":
        f.accounts[f.pool]["owner"] = DEX_VARIANTS[17][1]
    elif mutation == "wrong_label":
        f.order["routePlan"][0]["swapInfo"]["label"] = "Whirlpool"
    elif mutation == "wrong_receiver":
        f.accounts[f.destination] = token(f.output, str(Pubkey.new_unique()), 0)
    else:
        extra = str(Pubkey.new_unique())
        f.accounts[extra] = token(f.input, f.wallet, 100)
        f.metas.append(AccountMeta(pk(extra), False, True))
    f.compile()
    with pytest.raises(TradingPolicyError):
        f.verify()
    assert not any(method == "simulateTransaction" for method, _ in f.calls)


@pytest.mark.parametrize("program,data", [(SYSTEM, b"\x02\0\0\0" + bytes(8)),
                                        (TOKEN, b"\x04" + bytes(8)), (TOKEN, b"\x06"), (TOKEN, b"\x09"),
                                        (str(Pubkey.new_unique()), b"unknown")])
def test_outer_transfers_approvals_authorities_closures_and_unknown_programs_rejected(program, data):
    f = Fixture()
    f.accounts[program] = account(SYSTEM, executable=True)
    f.compile(extra=[Instruction(pk(program), data, [AccountMeta(pk(f.wallet), True, True)])])
    with pytest.raises(TradingPolicyError): f.verify()
    assert not any(method == "simulateTransaction" for method, _ in f.calls)


@pytest.mark.parametrize("dex_variant", [17, 47, 75, 177])
@pytest.mark.parametrize("offset,value", [(9, 1001), (17, 1999), (25, 300), (27, 1000), (29, 100)])
def test_decoded_input_output_slippage_and_fees_must_match(offset, value, dex_variant):
    f = Fixture(dex_variant=dex_variant)
    data = bytearray(f.route_data)
    struct.pack_into("<Q" if offset < 25 else "<H", data, offset, value)
    f.route_data = bytes(data)
    f.compile()
    with pytest.raises(TradingPolicyError): f.verify()


def test_replaced_receiver_unknown_wallet_token_and_extra_signer_rejected():
    f = Fixture()
    other = str(Pubkey.new_unique())
    f.accounts[f.destination] = token(f.output, other, 0)
    with pytest.raises(TradingPolicyError): f.verify()
    f = Fixture()
    extra = str(Pubkey.new_unique())
    f.accounts[extra] = token(f.input, f.wallet, 100)
    f.metas.append(AccountMeta(pk(extra), False, True))
    f.compile()
    with pytest.raises(TradingPolicyError): f.verify()
    f.metas[-1] = AccountMeta(pk(extra), True, True)
    f.compile()
    with pytest.raises(TradingPolicyError): f.verify()


@pytest.mark.parametrize("mutation", ["owner", "deactivated", "not_active", "replaced", "missing"])
def test_malicious_lookup_tables_rejected(mutation):
    f = Fixture(alt=True)
    table = f.accounts[f.lookup]
    if mutation == "owner": table["owner"] = SYSTEM
    elif mutation == "missing": del f.accounts[f.lookup]
    else:
        raw = bytearray(base64.b64decode(table["data"][0]))
        if mutation == "deactivated": struct.pack_into("<Q", raw, 4, 50)
        elif mutation == "not_active": struct.pack_into("<Q", raw, 12, 100)
        else: raw[56:88] = bytes(Pubkey.new_unique())
        table["data"][0] = base64.b64encode(raw).decode()
    with pytest.raises(TradingPolicyError): f.verify()


@pytest.mark.parametrize("dex_variant", [17, 47, 75, 177])
@pytest.mark.parametrize("mutation", ["loss", "output", "input", "delegate", "simulation", "loaded", "inner", "extra_writable"])
def test_simulation_catches_value_and_authority_changes(mutation, dex_variant):
    f = Fixture(alt=True, dex_variant=dex_variant)
    def mutate(sim):
        if mutation == "loss": sim["postBalances"][0] -= 1
        elif mutation == "output": sim["postTokenBalances"][1]["uiTokenAmount"]["amount"] = "1989"
        elif mutation == "input": sim["postTokenBalances"][0]["uiTokenAmount"]["amount"] = "1"
        elif mutation == "delegate":
            data = bytearray(base64.b64decode(sim["accounts"][0]["data"][0]));data[72] = 1
            sim["accounts"][0]["data"][0] = base64.b64encode(data).decode()
        elif mutation == "simulation": sim["err"] = {"InstructionError": [2, "failure"]}
        elif mutation == "loaded": sim["loadedAddresses"] = {"writable": [], "readonly": []}
        elif mutation == "inner": sim["innerInstructions"][0]["instructions"][0]["parsed"]["type"] = "approve"
        else: sim["postBalances"][f.keys.index(f.pool)] += 1
    f.sim_mutation = mutate
    with pytest.raises(TradingPolicyError): f.verify()


def test_unreviewed_tampered_expired_and_cross_wallet_records_rejected():
    f = Fixture()
    proof = f.verify()
    for change in (lambda i: i.update(validation=None),
                   lambda i: i["validation"]["context"].update(amount=1),
                   lambda i: i.update(wallet_address=str(Pubkey.new_unique()))):
        intent = copy.deepcopy(f.intent(proof));change(intent)
        with pytest.raises(TradingPolicyError): f.validator.check_record(intent)
    expired = copy.deepcopy(proof)
    expired["context"]["expires_at"] = int(time.time()) - 1
    expired["summaryHash"] = digest({k: v for k, v in expired.items() if k != "summaryHash"})
    with pytest.raises(TradingPolicyError, match="独立校验"):
        f.validator.check_record(f.intent(expired))


def test_chain_result_is_independently_checked_again():
    f = Fixture()
    proof = f.verify()
    f.sim_mutation = lambda sim: sim["postBalances"].__setitem__(0, 1)
    with pytest.raises(TradingPolicyError):
        asyncio.run(f.validator.verify_confirmed(f.intent(proof)))


@pytest.mark.parametrize("field,value", [("gasless", True), ("router", "jupiterz"), ("taker", "other"),
                                        ("receiver", "other"), ("feePayer", "other"), ("swapMode", "ExactOut"),
                                        ("inAmount", "2000"), ("slippageBps", 300), ("otherAmountThreshold", "100")])
def test_quote_context_is_frozen_from_user_request(field, value):
    f = Fixture()
    f.order[field] = value
    with pytest.raises(TradingPolicyError): f.verify()


def test_service_persists_review_and_blocks_tampering_replay_and_abnormal_confirmation(tmp_path, monkeypatch):
    from hello_agents.api.trading_storage import TradingStorage
    from hello_agents.solana_trading.service import SolanaTradingService
    from hello_agents.solana_trading.storage import TradeIntentStore

    for flag in ("TRADING_ENABLED", "TRADE_PIPELINE_V2", "PREPARE_ENABLED", "SUBMIT_ENABLED", "RECONCILE_ENABLED"):
        monkeypatch.setenv("SOLANA_" + flag, "1")
    f = Fixture(alt=True)
    f.order.update(inUsdValue="10", priceImpactPct="0.1")
    async def search(_query):
        return [{"id": m, "symbol": "TOKEN", "name": "Token", "decimals": 6} for m in (f.input, f.output)]
    async def fixture_order(**_kwargs): return f.order
    broadcasts = []
    async def fixture_execute(**kwargs):
        broadcasts.append(kwargs)
        return {"status": "Pending", "signature": "synthetic-signature"}
    async def status(_signature): return {"confirmationStatus": "confirmed", "err": None}
    f.search_tokens, f.order_response = search, f.order
    # The fixture uses f.order as data; give the service a thin client adapter.
    class Client:
        _rpc = f._rpc
        search_tokens = staticmethod(search)
        order = staticmethod(fixture_order)
        execute = staticmethod(fixture_execute)
        signature_status = staticmethod(status)
    store = TradeIntentStore(TradingStorage(db_path=str(tmp_path / "review.db"), migrate_json=False))
    service = SolanaTradingService(Client(), store)
    prepared = asyncio.run(service.prepare_order(user_id="fixture-user", wallet_address=f.wallet, request=f.request))
    assert prepared["submission"]["enabled"] is True
    assert prepared["validation"]["wallet"] == f.wallet
    persisted = store.get_owned(prepared["requestId"], "fixture-user", f.wallet)
    assert persisted["validation"]["summaryHash"] == prepared["validation"]["summaryHash"]
    signing_key = Keypair.from_seed(bytes([41]) * 32)
    signed = base64.b64encode(bytes(VersionedTransaction(f.message, [signing_key]))).decode()
    async def submit(value=signed):
        return await service.execute(user_id="fixture-user", wallet_address=f.wallet,
                                     request_id=prepared["requestId"], signed_transaction=value)
    altered = MessageV0.try_compile(pk(f.wallet), [], [], Hash.new_unique())
    malicious = base64.b64encode(bytes(VersionedTransaction(altered, [signing_key]))).decode()
    with pytest.raises(TradingPolicyError): asyncio.run(submit(malicious))
    assert not broadcasts
    asyncio.run(submit())
    with pytest.raises(TradingPolicyError): asyncio.run(submit())
    assert len(broadcasts) == 1
    # A confirmed signature alone must never turn a bad value flow into success.
    f.sim_mutation = lambda sim: sim["postBalances"].__setitem__(0, 1)
    with pytest.raises(TradingPolicyError) as halted:
        asyncio.run(service.reconcile_intent(user_id="fixture-user", wallet_address=f.wallet, request_id=prepared["requestId"]))
    assert halted.value.code == "WALLET_TRADING_HALTED" and store.wallet_halted(f.wallet)
    assert store.get_owned(prepared["requestId"], "fixture-user", f.wallet)["state"] != "confirmed"
    with pytest.raises(TradingPolicyError) as blocked:
        asyncio.run(service.prepare_order(user_id="fixture-user", wallet_address=f.wallet, request=f.request))
    assert blocked.value.code == "WALLET_TRADING_HALTED" and len(broadcasts) == 1


def test_unknown_writable_account_and_trailing_route_bytes_rejected():
    f = Fixture()
    unknown = str(Pubkey.new_unique())
    f.accounts[unknown] = account(SYSTEM)
    f.metas.append(AccountMeta(pk(unknown), False, True))
    f.compile()
    with pytest.raises(TradingPolicyError): f.verify()
    f = Fixture()
    f.route_data += b"hidden instruction"
    f.compile()
    with pytest.raises(TradingPolicyError): f.verify()


@pytest.mark.parametrize("failure,code,reason", [
    (None, None, None),
    ("bison_market_backed", None, None),
    ("token2022_intermediate", None, None),
    ("direct", None, None),
    ("network_fee", "NETWORK_FEE_LIMIT_EXCEEDED", None),
    ("account_setup", "TRANSACTION_ROUTE_UNSUPPORTED", "account_setup"),
    ("route_instruction", "TRANSACTION_ROUTE_UNSUPPORTED", "route_instruction"),
    ("dex_variant", "TRANSACTION_ROUTE_UNSUPPORTED", "dex_variant"),
    ("simulation", "TRANSACTION_SIMULATION_FAILED", None),
    ("missing_transaction", "TRANSACTION_NOT_READY", None),
])
def test_preview_validates_wallet_route_without_intent_or_transaction_exposure(monkeypatch, failure, code, reason):
    from hello_agents.solana_trading.service import SolanaTradingService

    for flag in ("TRADING_ENABLED", "TRADE_PIPELINE_V2", "PREPARE_ENABLED", "SUBMIT_ENABLED"):
        monkeypatch.setenv("SOLANA_" + flag, "1")
    f = (DirectFixture(alt=True, fee_bps=0) if failure == "direct" else
         intermediate_fixture() if failure == "token2022_intermediate" else
         Fixture(alt=True, dex_variant=177 if failure == "bison_market_backed" else 17))
    f.order.update(inUsdValue="10", priceImpactPct="0.1")
    order_calls = []

    def add_account_setup():
        f.accounts[ASSOCIATED_TOKEN] = account(SYSTEM, executable=True)
        f.compile(extra=[Instruction(pk(ASSOCIATED_TOKEN), b"\x01", [])])

    if failure == "account_setup":
        add_account_setup()
    elif failure == "route_instruction":
        f.route_data = b"unknown!" + f.route_data[8:]
        f.compile()
    elif failure == "dex_variant":
        data = bytearray(f.route_data)
        data[35] = 255
        f.route_data = bytes(data)
        f.compile()
    elif failure == "simulation":
        f.sim_mutation = lambda sim: sim.update(err={"InstructionError": [2, "InvalidArgument"]})
    elif failure == "missing_transaction":
        f.order["transaction"] = None
    elif failure == "network_fee":
        f.prefix[1] = Instruction(pk(COMPUTE), b"\x03" + struct.pack("<Q", 475_005), [])
        f.compile()

    class Client:
        _rpc = f._rpc

        async def search_tokens(self, _query):
            return [{"id": m, "symbol": "TOKEN", "name": "Token", "decimals": 6,
                     "tokenProgram": TOKEN} for m in (f.input, f.output)]

        async def order(self, **kwargs):
            order_calls.append(kwargs)
            assert kwargs["taker"] == f.wallet
            assert kwargs["input_mint"] == f.input and kwargs["output_mint"] == f.output
            assert kwargs["amount"] == "1000" and kwargs["slippage_bps"] == 50
            return f.order

        async def execute(self, **_kwargs):
            raise AssertionError("a preview must never broadcast")

    class NoIntentWrites:
        def wallet_halted(self, wallet):
            assert wallet == f.wallet
            return False

        def __getattr__(self, name):
            raise AssertionError(f"must not persist an intent: {name}")

    service = SolanaTradingService(Client(), NoIntentWrites())
    preview = asyncio.run(service.preview(f.request, wallet_address=f.wallet))
    assert len(order_calls) == (2 if failure == "dex_variant" else 1)
    if failure == "dex_variant":
        assert order_calls[1]["exclude_dexes"] == ("Whirlpool",)
    assert preview["output"]["amount"] == "0.002"
    assert not {"transaction", "requestId", "validation"}.intersection(preview)
    if f.order.get("transaction"):
        assert f.order["transaction"] not in str(preview)
    if code:
        assert preview["submission"]["enabled"] is False
        assert preview["submission"]["code"] == code
        assert preview["submission"]["details"].get("route_reason") == reason
    else:
        assert preview["submission"] == {"enabled": True}
        assert any(method == "simulateTransaction" for method, _ in f.calls)
        # A successful preview must not authorize a different route at prepare.
        add_account_setup()
        with pytest.raises(TradingPolicyError) as changed:
            asyncio.run(service.prepare_order(user_id="fixture-user", wallet_address=f.wallet, request=f.request))
        assert changed.value.code == "TRANSACTION_ROUTE_UNSUPPORTED"
        assert changed.value.details == {"route_reason": "account_setup"}
        assert len(order_calls) == 2


@pytest.mark.parametrize("stage", ["preview", "prepare"])
@pytest.mark.parametrize("tamper", [None, "amount", "output", "minimum", "slippage", "mint", "wallet", "simulation"])
def test_unknown_variant_requotes_and_fully_validates_final_transaction(monkeypatch, stage, tamper):
    from hello_agents.solana_trading.service import SolanaTradingService

    for flag in ("TRADING_ENABLED", "TRADE_PIPELINE_V2", "PREPARE_ENABLED", "SUBMIT_ENABLED"):
        monkeypatch.setenv("SOLANA_" + flag, "1")
    f = Fixture(alt=True)
    f.order.update(inUsdValue="10", priceImpactPct="0.1")
    good = copy.deepcopy(f.order)
    data = bytearray(f.route_data)
    data[35] = 255  # Unknown binary version, despite a familiar API label.
    f.route_data = bytes(data)
    f.compile()
    bad = copy.deepcopy(f.order)
    bad["requestId"] = "rejected-request"
    bad["routePlan"][0]["swapInfo"]["label"] = "BisonFi"
    if tamper:
        if tamper == "simulation":
            f.sim_mutation = lambda sim: sim.update(err={"InstructionError": [2, "InvalidArgument"]})
        else:
            field, value = {
                "amount": ("inAmount", "1001"),
                "output": ("outAmount", "2500"),
                "minimum": ("otherAmountThreshold", "1"),
                "slippage": ("slippageBps", 300),
                "mint": ("outputMint", str(Pubkey.new_unique())),
                "wallet": ("taker", str(Pubkey.new_unique())),
            }[tamper]
            good[field] = value
    f.order = good
    calls, saved = [], []

    class Client:
        _rpc = f._rpc

        async def search_tokens(self, _query):
            return [{"id": m, "symbol": "TOKEN", "name": "Token", "decimals": 6,
                     "tokenProgram": TOKEN} for m in (f.input, f.output)]

        async def order(self, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                assert "exclude_dexes" not in kwargs
                return bad
            assert kwargs["exclude_dexes"] == ("BisonFi",)
            assert kwargs["taker"] == f.wallet and kwargs["amount"] == "1000"
            assert kwargs["slippage_bps"] == 50
            return good

        async def execute(self, **_kwargs):
            raise AssertionError("route selection cannot broadcast")

    class Store:
        def wallet_halted(self, _wallet):
            return False

        def create(self, **kwargs):
            saved.append(kwargs)

    service = SolanaTradingService(Client(), Store())
    if tamper:
        expected = "TRANSACTION_SIMULATION_FAILED" if tamper == "simulation" else "TRANSACTION_POLICY_REJECTED"
        if stage == "preview":
            result = asyncio.run(service.preview(f.request, wallet_address=f.wallet))
            assert result["submission"]["enabled"] is False
            assert result["submission"]["code"] == expected
        else:
            with pytest.raises(TradingPolicyError) as error:
                asyncio.run(service.prepare_order(user_id="test-user", wallet_address=f.wallet, request=f.request))
            assert error.value.code == expected
        assert saved == []
    elif stage == "preview":
        result = asyncio.run(service.preview(f.request, wallet_address=f.wallet))
        assert result["submission"] == {"enabled": True}
        assert saved == []
        assert not {"transaction", "requestId", "validation"}.intersection(result)
    else:
        result = asyncio.run(service.prepare_order(user_id="test-user", wallet_address=f.wallet, request=f.request))
        assert result["requestId"] == good["requestId"]
        assert result["transaction"] == good["transaction"]
        assert len(saved) == 1 and saved[0]["order"] == good
        assert saved[0]["validation"]["context"]["request_id"] == good["requestId"]
        assert service._semantic_validator.check_record(f.intent(saved[0]["validation"]))
    assert len(calls) == 2
    simulations = [params for method, params in f.calls if method == "simulateTransaction"]
    assert len(simulations) == (1 if tamper in (None, "simulation") else 0)
    if simulations:
        assert simulations[0][0] == good["transaction"]
        assert simulations[0][1]["sigVerify"] is False


@pytest.mark.parametrize('variant', [47, 75])
@pytest.mark.parametrize('alt', [False, True])
def test_v2_dex_routes_with_empty_remaining_accounts(variant, alt):
    f = Fixture(dex_variant=variant, alt=alt)
    proof = f.verify()
    assert proof['auxiliaryPrograms'] == ([MEMO] if variant == 47 else [])
    assert asyncio.run(f.validator.verify_confirmed(f.intent(proof)))


def test_whirlpool_v2_accepts_some_empty_remaining_accounts():
    f = Fixture(dex_variant=47)
    f.route_data = f.route_data[:37] + b'\x01' + bytes(4) + f.route_data[38:]
    f.compile()
    f.verify()


@pytest.mark.parametrize('variant', [47, 75])
@pytest.mark.parametrize('mutation', ['nonempty', 'truncated', 'overflow', 'trailing'])
def test_v2_remaining_account_payloads_fail_closed(variant, mutation):
    f = Fixture(dex_variant=variant)
    prefix = bytes([47, 1, 1]) if variant == 47 else bytes([75])
    remaining = {
        'nonempty': struct.pack('<I', 1) + bytes([6, 3]),
        'truncated': b'\x00',
        'overflow': bytes([255]) * 4,
        'trailing': bytes(4),
    }[mutation]
    f.route_data = f.route_data[:35] + prefix + remaining
    if mutation != 'truncated':
        f.route_data += struct.pack('<HBB', 10000, 0, 1)
    if mutation == 'trailing':
        f.route_data += b'\x00'
    f.compile()
    with pytest.raises(TradingPolicyError):
        f.verify()
    assert not any(method == 'simulateTransaction' for method, _ in f.calls)


def test_whirlpool_v2_invalid_option_tag_rejected():
    f = Fixture(dex_variant=47)
    f.route_data = f.route_data[:37] + b'\x02' + f.route_data[38:]
    f.compile()
    with pytest.raises(TradingPolicyError):
        f.verify()


def tlv(kind, value):
    return struct.pack('<HH', kind, len(value)) + value


def token2022(mint, owner, amount):
    raw = base64.b64decode(token(mint, owner, amount)['data'][0])
    return account(TOKEN_2022, raw + b'\x02' + tlv(7, b'') + tlv(15, b'\x00'))


def intermediate_fixture(*, alt=True):
    """Synthetic split route: SPL -> Token-2022 -> SPL, plus a direct SPL leg."""
    f = Fixture(dex_variant=75, alt=alt)
    f.mid = str(Pubkey.new_unique())
    whirlpool = 'whirLbMiicVdio4qvUfM5KAg6Ct8VwpYzGff3uctyCc'
    pool_b = str(Pubkey.find_program_address([b'pool-b'], pk(whirlpool))[0])
    pool_c = str(Pubkey.find_program_address([b'pool-c'], pk(f.dex))[0])
    f.vault_a, f.shared_mid, f.vault_b = [str(Pubkey.new_unique()) for _ in range(3)]
    f.mid_accounts = {f.vault_a: (5000, 4000, f.pool), f.shared_mid: (0, 0, f.authority),
                      f.vault_b: (0, 1000, pool_b)}
    mint_base = bytearray(165)
    mint_base[44:46] = bytes([6, 1])
    f.mint_extensions = tlv(14, bytes(pk(f.authority)) + bytes(32)) + tlv(18, bytes(64)) + tlv(19, bytes(80))
    f.accounts[f.mid] = account(TOKEN_2022, mint_base + b'\x01' + f.mint_extensions)
    for key, (pre, _, owner) in f.mid_accounts.items():
        f.accounts[key] = token2022(f.mid, owner, pre)
    f.accounts[pool_b] = account(whirlpool, b'pool-b')
    f.accounts[pool_c] = account(f.dex, b'pool-c')
    for program in (TOKEN_2022, MEMO, whirlpool):
        f.accounts[program] = account(SYSTEM, executable=True)
    for key in (f.mid, f.vault_a, f.shared_mid, f.vault_b, pool_b, pool_c, TOKEN_2022, MEMO, whirlpool):
        f.metas.append(AccountMeta(pk(key), False, key in {*f.mid_accounts, pool_b, pool_c}))
    f.route_data = (ROUTE_DISCRIMINATOR + struct.pack('<BQQHHHI', 0, 1000, 2000, 50, 0, 0, 3)
                    + bytes([75]) + bytes(4) + struct.pack('<HBB', 6000, 0, 1)
                    + bytes([47, 1, 0]) + struct.pack('<HBB', 10000, 1, 2)
                    + bytes([38]) + struct.pack('<HBB', 4000, 0, 2))
    f.order['routePlan'] = [
        {'bps': bps, 'swapInfo': {'label': label, 'ammKey': pool, 'inputMint': src, 'outputMint': dst}}
        for bps, label, pool, src, dst in [
            (6000, 'Meteora DLMM', f.pool, f.input, f.mid),
            (10000, 'Whirlpool', pool_b, f.mid, f.output),
            (4000, 'Meteora DLMM', pool_c, f.input, f.output),
        ]
    ]
    f.compile()
    base_simulate = f.simulate
    f.route_sim_mutation = lambda sim: None

    def simulate_route():
        sim = base_simulate()
        for key, (before, after, owner) in f.mid_accounts.items():
            for name, amount in [('preTokenBalances', before), ('postTokenBalances', after)]:
                sim[name].append({'accountIndex': f.keys.index(key), 'mint': f.mid, 'owner': owner,
                                  'programId': TOKEN_2022, 'uiTokenAmount': {'amount': str(amount)}})
        for key in sorted(f.mid_accounts):
            _, after, owner = f.mid_accounts[key]
            sim['accounts'].append(token2022(f.mid, owner, after))
        for src, dst in [(f.vault_a, f.shared_mid), (f.shared_mid, f.vault_b)]:
            sim['innerInstructions'][0]['instructions'].append({
                'programId': TOKEN_2022, 'parsed': {'type': 'transferChecked', 'info': {
                    'source': src, 'destination': dst, 'mint': f.mid,
                    'tokenAmount': {'amount': '1000'}, 'authority': f.authority}}})
        sim['innerInstructions'][0]['instructions'].append({'programId': MEMO, 'parsed': 'Orca Swap'})
        f.route_sim_mutation(sim)
        return sim

    f.simulate = simulate_route
    return f


@pytest.mark.parametrize("index,offset,label", [(0, 35, "Meteora DLMM"), (1, 44, "Whirlpool"), (2, 51, "Meteora DLMM")])
def test_split_route_identifies_only_the_unsupported_step(index, offset, label):
    f = intermediate_fixture()
    data = bytearray(f.route_data)
    data[offset] = 255
    f.route_data = bytes(data)
    f.compile()
    with pytest.raises(TradingPolicyError) as error:
        f.verify()
    assert error.value.code == "TRANSACTION_ROUTE_UNSUPPORTED"
    assert error.value.details == {"route_reason": "dex_variant", "unsupported_dex": label}
    assert f.order["routePlan"][index]["swapInfo"]["label"] == label
    assert not any(method == "simulateTransaction" for method, _ in f.calls)


@pytest.mark.parametrize("variant,label", [(47, "Whirlpool"), (75, "Meteora DLMM")])
def test_nonempty_remaining_accounts_supply_a_narrow_exclusion_hint(variant, label):
    f = Fixture(dex_variant=variant)
    prefix = bytes([47, 1, 1]) if variant == 47 else bytes([75])
    f.route_data = f.route_data[:35] + prefix + struct.pack('<I', 1) + bytes([6, 3]) + struct.pack('<HBB', 10000, 0, 1)
    f.compile()
    with pytest.raises(TradingPolicyError) as error:
        f.verify()
    assert error.value.code == "TRANSACTION_ROUTE_UNSUPPORTED"
    assert error.value.details["unsupported_dex"] == label


@pytest.mark.parametrize('alt', [False, True])
@pytest.mark.parametrize('compiled_cpi', [False, True])
def test_split_token2022_intermediate_route_and_confirmed_effects(alt, compiled_cpi):
    f = intermediate_fixture(alt=alt)
    if compiled_cpi:
        import base58
        def compile_cpi(sim):
            for ix in sim['innerInstructions'][0]['instructions']:
                program = ix.pop('programId')
                parsed = ix.pop('parsed')
                ix['programIdIndex'] = f.keys.index(program)
                if program == MEMO:
                    ix.update(accounts=[], data=base58.b58encode(parsed.encode()).decode())
                    continue
                info = parsed['info']
                checked = parsed['type'] == 'transferChecked'
                amount = int(info['tokenAmount']['amount'] if checked else info['amount'])
                keys = [info['source']] + ([info['mint']] if checked else []) + [info['destination'], info['authority']]
                ix['accounts'] = [f.keys.index(k) for k in keys]
                ix['data'] = base58.b58encode(bytes([12 if checked else 3]) + struct.pack('<Q', amount)
                                             + (bytes([6]) if checked else b'')).decode()
        f.route_sim_mutation = compile_cpi
    proof = f.verify()
    assert proof['intermediateToken2022Accounts'] == {k: f.mid for k in f.mid_accounts}
    assert proof['auxiliaryPrograms'] == [MEMO]
    sim_call = next(p for method, p in f.calls if method == 'simulateTransaction')
    assert sim_call[1]['accounts']['addresses'] == [f.source, f.destination, *sorted(f.mid_accounts)]
    assert asyncio.run(f.validator.verify_confirmed(f.intent(proof)))


@pytest.mark.parametrize('mutation', [
    'active_hook', 'transfer_fee', 'permanent_delegate', 'unknown_mint_extension',
    'truncated_tlv', 'duplicate_tlv', 'invalid_account_type', 'mint_padding', 'uninitialized_mint',
    'account_delegate', 'close_authority', 'account_extension', 'transferring', 'wallet_owned',
    'missing_mint', 'writable_mint', 'unknown_program', 'writable_memo', 'outer_memo',
    'wrong_route_mint', 'wrong_route_allocation',
])
def test_intermediate_route_account_and_extension_boundaries(mutation):
    f = intermediate_fixture()
    def change_raw(key, mutate):
        raw = bytearray(base64.b64decode(f.accounts[key]['data'][0]))
        mutate(raw)
        f.accounts[key]['data'][0] = base64.b64encode(raw).decode()
    if mutation == 'active_hook':
        change_raw(f.mid, lambda r: r.__setitem__(202, 1))
    elif mutation in {'transfer_fee', 'permanent_delegate', 'unknown_mint_extension'}:
        kind = {'transfer_fee': 1, 'permanent_delegate': 12, 'unknown_mint_extension': 65535}[mutation]
        change_raw(f.mid, lambda r: r.extend(tlv(kind, bytes(32))))
    elif mutation == 'truncated_tlv':
        change_raw(f.mid, lambda r: r.extend(struct.pack('<HH', 18, 64) + b'x'))
    elif mutation == 'duplicate_tlv':
        change_raw(f.mid, lambda r: r.extend(tlv(14, bytes(64))))
    elif mutation == 'invalid_account_type':
        change_raw(f.vault_a, lambda r: r.__setitem__(165, 1))
    elif mutation == 'mint_padding':
        change_raw(f.mid, lambda r: r.__setitem__(82, 1))
    elif mutation == 'uninitialized_mint':
        change_raw(f.mid, lambda r: r.__setitem__(45, 0))
    elif mutation in {'account_delegate', 'close_authority'}:
        change_raw(f.vault_a, lambda r: r.__setitem__(72 if mutation == 'account_delegate' else 129, 1))
    elif mutation == 'account_extension':
        change_raw(f.vault_a, lambda r: r.extend(tlv(2, bytes(8))))
    elif mutation == 'transferring':
        change_raw(f.vault_a, lambda r: r.__setitem__(-1, 1))
    elif mutation == 'wallet_owned':
        change_raw(f.vault_a, lambda r: r.__setitem__(slice(32, 64), bytes(pk(f.wallet))))
    elif mutation == 'missing_mint':
        del f.accounts[f.mid]
    elif mutation in {'writable_mint', 'writable_memo'}:
        key = f.mid if mutation == 'writable_mint' else MEMO
        f.metas = [AccountMeta(m.pubkey, m.is_signer, True) if str(m.pubkey) == key else m for m in f.metas]
        f.compile()
    elif mutation == 'unknown_program':
        other = str(Pubkey.new_unique())
        f.accounts[other] = account(SYSTEM, executable=True)
        f.metas.append(AccountMeta(pk(other), False, False))
        f.compile()
    elif mutation == 'outer_memo':
        f.compile(extra=[Instruction(pk(MEMO), b'Orca Swap', [])])
    elif mutation == 'wrong_route_mint':
        f.order['routePlan'][1]['swapInfo']['inputMint'] = f.input
    else:
        f.order['routePlan'][0]['bps'] = 6001
    with pytest.raises(TradingPolicyError):
        f.verify()
    assert not any(method == 'simulateTransaction' for method, _ in f.calls)


@pytest.mark.parametrize('mutation', [
    'approve', 'unchecked_transfer', 'wrong_cpi_mint', 'unknown_cpi_destination', 'hook_cpi',
    'memo_accounts', 'wrong_balance_mint', 'missing_balance', 'wallet_loss', 'low_output',
    'post_delegate', 'post_extension', 'post_owner', 'post_rent',
])
def test_intermediate_simulation_and_confirmation_reject_tampering(mutation):
    f = intermediate_fixture()
    proof = f.verify()
    def mutate(sim):
        ix = sim['innerInstructions'][0]['instructions'][2]
        if mutation in {'approve', 'unchecked_transfer'}:
            ix['parsed']['type'] = 'approve' if mutation == 'approve' else 'transfer'
        elif mutation == 'wrong_cpi_mint':
            ix['parsed']['info']['mint'] = f.input
        elif mutation == 'unknown_cpi_destination':
            ix['parsed']['info']['destination'] = f.destination
        elif mutation == 'hook_cpi':
            ix['programId'] = SYSTEM
        elif mutation == 'memo_accounts':
            sim['innerInstructions'][0]['instructions'][-1]['accounts'] = [0]
        elif mutation == 'wrong_balance_mint':
            sim['postTokenBalances'][-1]['mint'] = f.input
        elif mutation == 'missing_balance':
            sim['postTokenBalances'].pop()
        elif mutation == 'wallet_loss':
            sim['postBalances'][0] -= 1
        elif mutation == 'low_output':
            sim['postTokenBalances'][1]['uiTokenAmount']['amount'] = '1989'
        elif mutation in {'post_delegate', 'post_extension'}:
            raw = bytearray(base64.b64decode(sim['accounts'][2]['data'][0]))
            raw[72 if mutation == 'post_delegate' else -1] = 1
            sim['accounts'][2]['data'][0] = base64.b64encode(raw).decode()
        elif mutation == 'post_owner':
            sim['accounts'][2]['owner'] = TOKEN
        else:
            sim['accounts'][2]['lamports'] += 1
    f.route_sim_mutation = mutate
    with pytest.raises(TradingPolicyError):
        f.verify()
    if not mutation.startswith('post_'):
        with pytest.raises(TradingPolicyError):
            asyncio.run(f.validator.verify_confirmed(f.intent(proof)))


def test_rejection_log_identifies_check_without_exposing_transaction_or_provider_data(caplog):
    f = Fixture()
    f.order['taker'] = 'private-provider-sentinel'
    with pytest.raises(TradingPolicyError):
        f.verify()
    assert 'solana_transaction_validation_rejected check=from_order:' in caplog.text
    assert 'private-provider-sentinel' not in caplog.text
    assert f.wallet not in caplog.text
    assert f.order['transaction'] not in caplog.text


class DirectFixture(Fixture):
    """Independent one-pool route_v2 wire fixture with existing wallet funds."""
    def __init__(self, *, alt=False, fee_bps=10, compiled=False):
        super().__init__(alt=alt)
        self.compiled_cpi, self.fee_bps = compiled, fee_bps
        self.vault_in, self.vault_out, self.fee_account = map(str, [Pubkey.new_unique() for _ in range(3)])
        self.fee_owner = str(Keypair.from_seed(bytes([42]) * 32).pubkey())
        self.accounts.update({self.vault_in: token(self.input, self.pool, 9000),
                              self.vault_out: token(self.output, self.pool, 9000),
                              self.fee_account: token(self.output, self.fee_owner, 25),
                              self.destination: token(self.output, self.wallet, 100)})
        self.net = 2000 - 2000 * fee_bps // 10_000
        self.order.update(outAmount=str(self.net), otherAmountThreshold=str(self.net * 9950 // 10_000),
                          feeBps=fee_bps, platformFee={"feeBps": fee_bps}, feeMint=self.output)
        self.route_data = (bytes.fromhex('bb64facc31c4af14')
                           + struct.pack('<QQHHHI', 1000, self.net, 50, fee_bps, 0, 1)
                           + b'\x11\x01' + struct.pack('<HBB', 10_000, 0, 1))
        # Anchor optional destination is absent; source/destination and signer
        # legitimately recur in DEX remaining accounts for non-shared routes.
        keys = [self.wallet, self.source, self.destination, self.input, self.output,
                TOKEN, TOKEN, JUPITER, self.event, JUPITER]
        if fee_bps:
            keys.append(self.fee_account)
        keys += [self.dex, self.pool, self.vault_in, self.vault_out, self.source, self.destination, self.wallet]
        writable = {self.source, self.destination, self.pool, self.vault_in, self.vault_out, self.fee_account}
        self.metas = [AccountMeta(pk(k), k == self.wallet, k in writable) for k in keys]
        self.compile()

    def simulate(self):
        pre = [self.accounts[k]['lamports'] for k in self.keys]
        post = pre.copy(); post[0] -= 5200
        def balance(key, mint, owner, amount):
            return {'accountIndex': self.keys.index(key), 'mint': mint, 'owner': owner,
                    'programId': TOKEN, 'uiTokenAmount': {'amount': str(amount)}}
        def transfer(src, dst, amount):
            if self.compiled_cpi:
                import base58
                authority = self.wallet if src in (self.source, self.destination) else self.pool
                return {'programIdIndex': self.keys.index(TOKEN),
                        'accounts': [self.keys.index(k) for k in (src, dst, authority)],
                        'data': base58.b58encode(b'\x03' + struct.pack('<Q', amount)).decode()}
            return {'programId': TOKEN, 'parsed': {'type': 'transfer', 'info': {
                'source': src, 'destination': dst, 'amount': str(amount)}}}
        before = [balance(self.source, self.input, self.wallet, 1000),
                  balance(self.destination, self.output, self.wallet, 100)]
        after = [balance(self.source, self.input, self.wallet, 0),
                 balance(self.destination, self.output, self.wallet, 100 + self.net)]
        transfers = [transfer(self.source, self.vault_in, 1000), transfer(self.vault_out, self.destination, 2000)]
        accounts = [token(self.input, self.wallet, 0), token(self.output, self.wallet, 100 + self.net)]
        if self.fee_bps:
            fee = 2000 - self.net
            before.append(balance(self.fee_account, self.output, self.fee_owner, 25))
            after.append(balance(self.fee_account, self.output, self.fee_owner, 25 + fee))
            transfers.append(transfer(self.destination, self.fee_account, fee))
            accounts.append(token(self.output, self.fee_owner, 25 + fee))
        sim = {'err': None, 'fee': 5200, 'preBalances': pre, 'postBalances': post,
               'loadedAddresses': self.loaded, 'preTokenBalances': before, 'postTokenBalances': after,
               'innerInstructions': [{'index': 2, 'instructions': transfers}], 'accounts': accounts}
        self.sim_mutation(sim)
        return sim


@pytest.mark.parametrize('alt', [False, True])
@pytest.mark.parametrize('compiled', [False, True])
@pytest.mark.parametrize('fee_bps', [0, 10])
def test_direct_route_verifies_wallet_net_output_and_capped_fee(alt, compiled, fee_bps):
    f = DirectFixture(alt=alt, compiled=compiled, fee_bps=fee_bps)
    proof = f.verify()
    assert proof['routeKind'] == 'direct'
    assert proof['context']['minimum_output'] == f.net * 9950 // 10_000
    assert proof['outputFeeAccount'] == (f.fee_account if fee_bps else None)
    assert f.validator.check_record(f.intent(proof)) == proof
    assert asyncio.run(f.validator.verify_confirmed(f.intent(proof))) is True


@pytest.mark.parametrize('mutation', [
    'recipient', 'alternate_recipient', 'fee_mint', 'fee_delegate', 'fee_wallet_owned',
    'pool_owner', 'extra_wallet_account', 'extra_signer', 'amount', 'fee_bps',
    'positive_slippage_fee', 'slippage', 'truncated', 'trailing', 'multi_hop',
])
def test_direct_route_rejects_wire_and_account_tampering(mutation):
    f = DirectFixture()
    if mutation == 'recipient':
        f.accounts[f.destination] = token(f.output, f.fee_owner, 100)
    elif mutation == 'alternate_recipient':
        f.metas[7] = AccountMeta(pk(f.fee_account), False, True)
    elif mutation == 'fee_mint':
        f.accounts[f.fee_account] = token(f.input, f.fee_owner, 25)
    elif mutation == 'fee_delegate':
        raw = bytearray(base64.b64decode(f.accounts[f.fee_account]['data'][0]));raw[72] = 1
        f.accounts[f.fee_account]['data'][0] = base64.b64encode(raw).decode()
    elif mutation == 'fee_wallet_owned':
        f.accounts[f.fee_account] = token(f.output, f.wallet, 25)
    elif mutation == 'pool_owner':
        f.accounts[f.pool]['owner'] = SYSTEM
    elif mutation in {'extra_wallet_account', 'extra_signer'}:
        k = str(Pubkey.new_unique());f.accounts[k] = token(f.input, f.wallet, 100)
        f.metas.append(AccountMeta(pk(k), mutation == 'extra_signer', True))
    elif mutation in {'amount', 'fee_bps', 'positive_slippage_fee', 'slippage'}:
        offset, fmt, value = {'amount': (8, '<Q', 1001), 'fee_bps': (26, '<H', 11),
                              'positive_slippage_fee': (28, '<H', 1), 'slippage': (24, '<H', 51)}[mutation]
        raw = bytearray(f.route_data);struct.pack_into(fmt, raw, offset, value);f.route_data = bytes(raw)
    elif mutation == 'truncated': f.route_data = f.route_data[:-1]
    elif mutation == 'trailing': f.route_data += b'\x00'
    else:
        raw = bytearray(f.route_data);struct.pack_into('<I', raw, 30, 2);f.route_data = bytes(raw) + f.route_data[34:]
        f.order['routePlan'] *= 2
    f.compile()
    with pytest.raises(TradingPolicyError): f.verify()
    assert not any(method == 'simulateTransaction' for method, _ in f.calls)


@pytest.mark.parametrize('mutation', [
    'input_to_fee', 'output_from_fee', 'wrong_fee_recipient', 'oversized_fee', 'fee_before_proceeds',
    'extra_input', 'extra_output_debit', 'low_net_output', 'fee_balance_mismatch', 'missing_fee_balance',
    'approve', 'extra_transfer', 'sol_loss', 'post_delegate', 'post_fee_owner',
])
def test_direct_route_checks_cpis_and_net_effects_before_prepare_and_at_confirmation(mutation):
    f = DirectFixture()
    proof = f.verify()
    def mutate(sim):
        transfers = sim['innerInstructions'][0]['instructions']
        first, second, fee = [ix['parsed']['info'] for ix in transfers]
        if mutation == 'input_to_fee': first['destination'] = f.fee_account
        elif mutation == 'output_from_fee': second['source'] = f.fee_account
        elif mutation == 'wrong_fee_recipient': fee['destination'] = f.vault_out
        elif mutation == 'oversized_fee': fee['amount'] = '3'
        elif mutation == 'fee_before_proceeds': transfers.insert(0, transfers.pop())
        elif mutation == 'extra_input': first['amount'] = '1001'
        elif mutation == 'extra_output_debit': sim['postTokenBalances'][1]['uiTokenAmount']['amount'] = str(100 + f.net - 1)
        elif mutation == 'low_net_output': sim['postTokenBalances'][1]['uiTokenAmount']['amount'] = '101'
        elif mutation == 'fee_balance_mismatch': sim['postTokenBalances'][2]['uiTokenAmount']['amount'] = '28'
        elif mutation == 'missing_fee_balance': sim['postTokenBalances'].pop()
        elif mutation == 'approve': transfers[-1]['parsed']['type'] = 'approve'
        elif mutation == 'extra_transfer': transfers.append(copy.deepcopy(transfers[-1]))
        elif mutation == 'sol_loss': sim['postBalances'][0] -= 1
        elif mutation == 'post_fee_owner': sim['accounts'][2]['owner'] = TOKEN_2022
        else:
            raw = bytearray(base64.b64decode(sim['accounts'][1]['data'][0]));raw[72] = 1
            sim['accounts'][1]['data'][0] = base64.b64encode(raw).decode()
    f.sim_mutation = mutate
    with pytest.raises(TradingPolicyError): f.verify()
    if not mutation.startswith('post_'):
        with pytest.raises(TradingPolicyError): asyncio.run(f.validator.verify_confirmed(f.intent(proof)))


@pytest.mark.parametrize('fee', [99_999, 100_000, 100_001])
def test_binary_network_fee_cap_includes_signature_even_if_provider_claims_less(fee):
    f = Fixture()
    f.order['prioritizationFeeLamports'] = 1  # Provider metadata is not authoritative.
    f.prefix[1] = Instruction(pk(COMPUTE), b'\x03' + struct.pack('<Q', (fee - 5000) * 5), [])
    f.compile()
    def simulate_fee(sim):
        sim['fee'] = fee
        sim['postBalances'][0] = sim['preBalances'][0] - fee
    f.sim_mutation = simulate_fee
    if fee <= 100_000:
        assert f.verify()['networkFeeLamports'] == fee
    else:
        with pytest.raises(TradingPolicyError) as error: f.verify()
        assert error.value.code == 'NETWORK_FEE_LIMIT_EXCEEDED'
        assert not any(method == 'simulateTransaction' for method, _ in f.calls)


def _set_shared_authority(f: Fixture, authority_id: int, *, event_account: str | None = None) -> str:
    authority = str(Pubkey.find_program_address([b"authority", bytes([authority_id])], pk(JUPITER))[0])
    f.authority = authority
    f.accounts[authority] = account(SYSTEM)
    f.accounts[f.shared_source] = token(f.input, authority, 0)
    f.accounts[f.shared_destination] = token(f.output, authority, 0)
    raw = bytearray(f.route_data)
    raw[8] = authority_id
    f.route_data = bytes(raw)
    f.metas[0] = AccountMeta(pk(authority), False, False)
    f.metas[10] = AccountMeta(pk(event_account or authority), False, False)
    f.compile()
    return authority


@pytest.mark.parametrize('alt', [False, True])
@pytest.mark.parametrize('authority_id', [0, 9, 15])
def test_shared_route_accepts_program_authority_as_event_authority_below_16(alt, authority_id):
    f = Fixture(alt=alt)
    _set_shared_authority(f, authority_id)
    proof = f.verify()
    assert proof['version'] == 'metis-spl-v1'
    assert f.validator.check_record(f.intent(proof)) == proof
    assert asyncio.run(f.validator.verify_confirmed(f.intent(proof))) is True


def test_shared_route_with_id_16_still_accepts_standard_event_authority():
    f = Fixture(alt=True)
    _set_shared_authority(f, 16, event_account=f.event)
    proof = f.verify()
    assert proof['version'] == 'metis-spl-v1'
    assert asyncio.run(f.validator.verify_confirmed(f.intent(proof))) is True


@pytest.mark.parametrize('case', ['id_16_as_event', 'id_255_as_event', 'wrong_authority_pda', 'arbitrary_event', 'direct_non_event'])
def test_event_authority_boundaries_fail_closed(case):
    if case == 'direct_non_event':
        f = DirectFixture()
        other = str(Pubkey.new_unique())
        f.accounts[other] = account(SYSTEM)
        f.metas[8] = AccountMeta(pk(other), False, False)
        f.compile()
    else:
        f = Fixture()
        if case == 'id_16_as_event':
            _set_shared_authority(f, 16)
        elif case == 'id_255_as_event':
            _set_shared_authority(f, 255)
        elif case == 'wrong_authority_pda':
            wrong_pda = str(Pubkey.find_program_address([b"authority", bytes([1])], pk(JUPITER))[0])
            f.accounts[wrong_pda] = account(SYSTEM)
            _set_shared_authority(f, 9, event_account=wrong_pda)
        else:
            other = str(Pubkey.new_unique())
            f.accounts[other] = account(SYSTEM)
            _set_shared_authority(f, 9, event_account=other)
    with pytest.raises(TradingPolicyError) as error:
        f.verify()
    assert error.value.code == 'TRANSACTION_POLICY_REJECTED'
    assert not any(method == 'simulateTransaction' for method, _ in f.calls)


def test_classic_spl_shared_route_uninitialized_on_curve_account_is_rejected():
    f = Fixture()
    on_curve = str(Keypair.from_seed(bytes([99]) * 32).pubkey())
    assert pk(on_curve).is_on_curve()
    f.accounts[on_curve] = None
    f.metas.append(AccountMeta(pk(on_curve), False, True))
    f.compile()
    with pytest.raises(TradingPolicyError) as error:
        f.verify()
    assert error.value.code == 'TRANSACTION_POLICY_REJECTED'
    assert not any(method == 'simulateTransaction' for method, _ in f.calls)

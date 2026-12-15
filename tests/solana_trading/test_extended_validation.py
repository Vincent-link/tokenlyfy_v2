"""Synthetic native-SOL/ATA/Token-2022 transactions; no real signing or sending."""
import asyncio
import base64
import copy
import struct
import time

import base58
import pytest
from solders.hash import Hash
from solders.instruction import AccountMeta, Instruction
from solders.keypair import Keypair
from solders.message import MessageV0
from solders.pubkey import Pubkey
from solders.signature import Signature
from solders.transaction import VersionedTransaction
from solders.address_lookup_table_account import AddressLookupTableAccount

from hello_agents.solana_trading.constants import SOL_MINT
from hello_agents.solana_trading.models import SwapOrderRequest
from hello_agents.solana_trading.errors import TradingPolicyError
from hello_agents.solana_trading.semantic_validation import (
    MetisTransactionValidator, SYSTEM, TOKEN, TOKEN_2022, COMPUTE, JUPITER, MEMO,
    ASSOCIATED_TOKEN, ALT, digest,
)
from tests.solana_trading.test_semantic_validation import account, pk

RENT = 1_488_440
DEX = 'LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo'


def ata(wallet, mint, program):
    return str(Pubkey.find_program_address([bytes(pk(wallet)), bytes(pk(program)), bytes(pk(mint))], pk(ASSOCIATED_TOKEN))[0])


def mint_account(program):
    b = bytearray(82); b[44] = 9; b[45] = 1
    if program == TOKEN_2022:
        b = b.ljust(165, b'\0') + b'\x01' + struct.pack('<HH', 14, 64) + bytes(64)
    return account(program, b)


def token_account(mint, owner, amount, program):
    b = bytearray(165)
    b[:32], b[32:64], b[64:72], b[108] = bytes(pk(mint)), bytes(pk(owner)), struct.pack('<Q', amount), 1
    if mint == SOL_MINT:
        b[109:113], b[113:121] = struct.pack('<I', 1), struct.pack('<Q', RENT)
    elif program == TOKEN_2022:
        b += b'\x02' + struct.pack('<HH', 7, 0) + struct.pack('<HH', 15, 1) + b'\0'
    return account(program, b, lamports=RENT + (amount if mint == SOL_MINT else 0))


class NativeFixture:
    def __init__(self, *, buying=False, shared=False, existing_native=False, new_output=False, token2022=True, alt=False, compiled=False, native=True):
        self.buying, self.shared, self.compiled = buying, shared, compiled
        self.wallet = str(Keypair.from_seed(bytes([82]) * 32).pubkey())
        self.coin = str(Pubkey.new_unique()); self.tp = TOKEN_2022 if token2022 else TOKEN
        other_mint = SOL_MINT if native else str(Pubkey.new_unique())
        self.input, self.output = (other_mint, self.coin) if buying else (self.coin, other_mint)
        self.ip, self.op = (TOKEN, self.tp) if buying else (self.tp, TOKEN)
        self.source, self.destination = ata(self.wallet, self.input, self.ip), ata(self.wallet, self.output, self.op)
        self.native = (self.source if buying else self.destination) if native else None
        self.pool = str(Pubkey.find_program_address([b'pool'], pk(DEX))[0])
        self.authority = str(Pubkey.find_program_address([b'authority', b'\x00'], pk(JUPITER))[0])
        self.event = str(Pubkey.find_program_address([b'__event_authority'], pk(JUPITER))[0])
        self.vault_in, self.vault_out = str(Pubkey.new_unique()), str(Pubkey.new_unique())
        self.shared_in, self.shared_out = str(Pubkey.new_unique()), str(Pubkey.new_unique())
        self.fee_mint, self.fee_program = (self.input, self.ip) if buying else (self.output, self.op)
        self.fee_account = (self.shared_in if buying else self.shared_out) if shared else str(Pubkey.new_unique())
        self.fee_owner = self.authority if shared else str(Keypair.from_seed(bytes([83])*32).pubkey())
        self.amount, self.gross_output = 10_000_000, 12_000_000
        self.fee = (self.amount if buying else self.gross_output) // 1000
        self.output_amount = self.gross_output if buying else self.gross_output-self.fee
        self.token_specs = {
            self.source: (self.input, self.wallet, 0 if buying else 50_000_000, self.ip),
            self.destination: (self.output, self.wallet, 100 if buying else 0, self.op),
            self.vault_in: (self.input, self.pool, 100_000_000, self.ip),
            self.vault_out: (self.output, self.pool, 100_000_000, self.op),
        }
        if shared:
            self.token_specs[self.shared_in] = (self.input, self.authority, 0, self.ip)
            self.token_specs[self.shared_out] = (self.output, self.authority, 0, self.op)
        else:
            self.token_specs[self.fee_account] = (self.fee_mint, self.fee_owner, 25, self.fee_program)
        if existing_native:
            m, o, _, p = self.token_specs[self.native]
            self.token_specs[self.native] = (m, o, 1_000_000, p)
        self.created = [self.native] if native and not existing_native else []
        if new_output and self.destination not in self.created: self.created.append(self.destination)
        self.accounts = {k: token_account(*spec) for k, spec in self.token_specs.items()}
        self.accounts.update({
            self.wallet: account(SYSTEM, lamports=100_000_000), self.pool: account(DEX, b'pool'),
            self.input: mint_account(self.ip), self.output: mint_account(self.op),
            self.authority: account(SYSTEM), self.event: account(SYSTEM),
            **{p: account(SYSTEM, executable=True) for p in (SYSTEM, TOKEN, TOKEN_2022, COMPUTE, JUPITER, DEX, MEMO, ASSOCIATED_TOKEN)},
        })
        for key in self.created: self.accounts[key] = None
        def ix(program, data, keys):
            return Instruction(pk(program), data, [AccountMeta(pk(k), k == self.wallet, k in self.token_specs or k in (self.wallet, self.pool)) for k in keys])
        self.make_ix = ix
        self.prefix = [ix(COMPUTE, b'\x02'+struct.pack('<I',200_000), []), ix(COMPUTE,b'\x03'+struct.pack('<Q',1000), [])]
        self.setup = {}
        # Idempotent creation is emitted even if the WSOL ATA already exists.
        setup_keys = ([self.native] if native else []) + ([self.destination] if new_output and self.destination != self.native else [])
        for key in setup_keys:
            mint, _, _, program = self.token_specs[key]
            self.setup[key] = len(self.prefix)
            self.prefix.append(ix(ASSOCIATED_TOKEN,b'\x01',[self.wallet,key,self.wallet,mint,SYSTEM,program]))
        if buying and native:
            self.prefix += [ix(SYSTEM,struct.pack('<IQ',2,self.amount),[self.wallet,self.source]), ix(TOKEN,b'\x11',[self.source])]
        self.route_index = len(self.prefix)
        if shared:
            self.route_keys = [self.authority,self.wallet,self.source,self.shared_in,self.shared_out,self.destination,self.input,self.output,self.ip,self.op,self.event,JUPITER,self.fee_account]
            discriminator, start = bytes.fromhex('d19853937cfed8e9'), b'\x00'
        else:
            self.route_keys = [self.wallet,self.source,self.destination,self.input,self.output,self.ip,self.op,JUPITER,self.event,JUPITER,self.fee_account]
            discriminator, start = bytes.fromhex('bb64facc31c4af14'), b''
        self.route_keys += [DEX,self.pool,self.vault_in,self.vault_out,MEMO]
        self.route_data = discriminator+start+struct.pack('<QQHHHI',self.amount,self.output_amount,100,10,0,1)+b'\x4b'+bytes(4)+struct.pack('<HBB',10000,0,1)
        self.suffix = [ix(TOKEN,b'\x09',[self.native,self.wallet,self.wallet])] if native else []
        self.tables = []
        if alt:
            key = Pubkey.new_unique(); addresses=list(map(pk,[self.input,self.output,self.vault_in,self.vault_out,DEX,TOKEN,TOKEN_2022]))
            self.tables=[AddressLookupTableAccount(key,addresses)]
            metadata=struct.pack('<IQQBB',1,2**64-1,5,0,0).ljust(56,b'\0')
            self.accounts[str(key)]=account(ALT,metadata+b''.join(map(bytes,addresses)))
        self.order = {'requestId':'native-fixture', 'inputMint':self.input,'outputMint':self.output,'taker':self.wallet,
                      'router':'metis','mode':'manual','gasless':False,'inAmount':str(self.amount),'outAmount':str(self.output_amount),
                      'otherAmountThreshold':str(self.output_amount*9900//10000),'slippageBps':100,'feeBps':10,'platformFee':{'feeBps':10},'feeMint':self.fee_mint,
                      'routePlan':[{'bps':10000,'swapInfo':{'label':'Meteora DLMM','ammKey':self.pool,'inputMint':self.input,'outputMint':self.output}}]}
        self.request=SwapOrderRequest(input_mint=self.input,output_mint=self.output,amount=str(self.amount),slippage_bps=100)
        self.calls=[]; self.mutate=lambda sim:None
        self.compile(); self.validator=MetisTransactionValidator(self)

    def compile(self):
        msg=MessageV0.try_compile(pk(self.wallet),self.prefix+[self.make_ix(JUPITER,self.route_data,self.route_keys)]+self.suffix,self.tables,Hash.new_unique())
        tx=VersionedTransaction.populate(msg,[Signature.default()]*msg.header.num_required_signatures)
        self.order['transaction']=base64.b64encode(bytes(tx)).decode()
        self.loaded={'writable':[],'readonly':[]}
        for lookup in msg.address_table_lookups:
            table=next(t for t in self.tables if t.key==lookup.account_key)
            for kind,ids in [('writable',lookup.writable_indexes),('readonly',lookup.readonly_indexes)]:self.loaded[kind]+=[str(table.addresses[i]) for i in ids]
        self.keys=list(map(str,msg.account_keys))+self.loaded['writable']+self.loaded['readonly']

    def cpi(self, program, kind, info, raw, accounts):
        if not self.compiled:return {'programId':program,'parsed':{'type':kind,'info':info}}
        return {'programIdIndex':self.keys.index(program),'accounts':[self.keys.index(k) for k in accounts],'data':base58.b58encode(raw).decode()}

    def simulate(self):
        pre=[(self.accounts.get(k) or {}).get('lamports',0) for k in self.keys];post=pre.copy();post[0]-=5200
        amounts={k:(0 if k in self.created else spec[2]) for k,spec in self.token_specs.items()};before=amounts.copy()
        snapshots=copy.deepcopy(self.accounts);groups=[]
        for key,index in self.setup.items():
            if key not in self.created:continue
            mint,_,_,program=self.token_specs[key];size=175 if program==TOKEN_2022 else 165
            rows=[self.cpi(program,'getAccountDataSize',{'mint':mint,'extensionTypes':['immutableOwner']},b'\x15\x07\x00',[mint]),
                  self.cpi(SYSTEM,'createAccount',{'source':self.wallet,'newAccount':key,'lamports':RENT,'space':size,'owner':program},struct.pack('<IQQ',0,RENT,size)+bytes(pk(program)),[self.wallet,key]),
                  self.cpi(program,'initializeImmutableOwner',{'account':key},b'\x16',[key]),
                  self.cpi(program,'initializeAccount3',{'account':key,'mint':mint,'owner':self.wallet},b'\x12'+bytes(pk(self.wallet)),[key,mint])]
            groups.append({'index':index,'instructions':rows});post[0]-=RENT;post[self.keys.index(key)]+=RENT
        if self.buying and self.native:amounts[self.source]+=self.amount;post[0]-=self.amount;post[self.keys.index(self.source)]+=self.amount
        transfers=[]
        def move(src,dst,amount):
            mint,owner,_,program=self.token_specs[src]
            amounts[src]-=amount;amounts[dst]+=amount
            if mint==SOL_MINT:post[self.keys.index(src)]-=amount;post[self.keys.index(dst)]+=amount
            transfers.append(self.cpi(program,'transferChecked',{'source':src,'destination':dst,'authority':owner,'mint':mint,'tokenAmount':{'amount':str(amount),'decimals':9}},b'\x0c'+struct.pack('<Q',amount)+b'\x09',[src,mint,dst,owner]))
        if self.shared:
            move(self.source,self.shared_in,self.amount)
            move(self.shared_in,self.vault_in,self.amount-(self.fee if self.buying else 0))
            move(self.vault_out,self.shared_out,self.gross_output)
            move(self.fee_account,self.fee_account,self.fee)
            move(self.shared_out,self.destination,self.output_amount)
        else:
            move(self.source,self.vault_in,self.amount-(self.fee if self.buying else 0))
            move(self.vault_out,self.destination,self.gross_output)
            move(self.source if self.buying else self.destination,self.fee_account,self.fee)
        groups.append({'index':self.route_index,'instructions':transfers})
        if self.native:
            post[0]+=post[self.keys.index(self.native)];post[self.keys.index(self.native)]=0
        before_rows=[];after_rows=[]
        for key,(mint,owner,_,program) in self.token_specs.items():
            def row(amount, *, _key=key, _mint=mint, _owner=owner, _program=program):
                return {'accountIndex':self.keys.index(_key),'mint':_mint,'owner':_owner,'programId':_program,'uiTokenAmount':{'amount':str(amount)}}
            if key not in self.created:before_rows.append(row(before[key]))
            if key!=self.native:
                after_rows.append(row(amounts[key]));snapshots[key]=token_account(mint,owner,amounts[key],program)
            else:snapshots[key]=account(SYSTEM,lamports=0)
        sim={'err':None,'fee':5200,'preBalances':pre,'postBalances':post,'preTokenBalances':before_rows,'postTokenBalances':after_rows,
             'innerInstructions':groups,'loadedAddresses':self.loaded,'snapshots':snapshots}
        self.mutate(sim);return sim

    async def _rpc(self,method,params):
        self.calls.append(method)
        if method=='getMultipleAccounts':return {'result':{'context':{'slot':100},'value':[self.accounts.get(k) for k in params[0]]}}
        if method=='getMinimumBalanceForRentExemption':return {'result':RENT}
        sim=self.simulate()
        if method=='getTransaction':return {'result':{'transaction':[self.order['transaction'],'base64'],'meta':sim}}
        assert method=='simulateTransaction' and params[0]==self.order['transaction']
        assert params[1]['replaceRecentBlockhash'] is False
        sim['accounts']=[sim['snapshots'].get(k) for k in params[1]['accounts']['addresses']]
        return {'result':{'context':{'slot':101},'value':sim}}

    def verify(self):return asyncio.run(self.validator.verify(wallet=self.wallet,request=self.request,order=self.order))
    def intent(self,proof):return {'validation':proof,'request_id':self.order['requestId'],'wallet_address':self.wallet,'input_mint':self.input,'output_mint':self.output,'amount':str(self.amount),'order':self.order,'signature':'fixture'}


@pytest.mark.parametrize('buying',[False,True])
@pytest.mark.parametrize('shared',[False,True])
@pytest.mark.parametrize('existing_native',[False,True])
@pytest.mark.parametrize('token2022',[False,True])
@pytest.mark.parametrize('alt',[False,True])
@pytest.mark.parametrize('compiled',[False,True])
def test_native_swap_and_chain_receipt(buying,shared,existing_native,token2022,alt,compiled):
    f=NativeFixture(buying=buying,shared=shared,existing_native=existing_native,token2022=token2022,alt=alt,compiled=compiled,new_output=buying)
    proof=f.verify()
    assert proof['version']=='metis-accounts-v2'
    summary=f.validator.summary(proof)
    assert summary['networkFeeLamports']==5200
    assert summary['existingWrappedSolLamports']==(1_000_000 if existing_native else 0)
    assert summary['requiredSolLamports']==5200+(f.amount if buying else 0)+RENT*len(f.created)
    assert f.validator.check_record(f.intent(proof))==proof
    assert asyncio.run(f.validator.verify_confirmed(f.intent(proof))) is True


@pytest.mark.parametrize('mutation',['close_recipient','close_account','close_authority','extra_close','wrap_amount','missing_sync','sync_before_deposit','ata_owner','ata_mint','ata_address','ata_program','extra_transfer','active_hook','transfer_fee','delegate','extra_signer','insufficient_sol'])
def test_reject_invalid_setup_and_permissions_before_simulation(mutation):
    f=NativeFixture(buying=True)
    stranger=str(Pubkey.new_unique())
    if mutation.startswith('close_'):
        fields=[f.native,f.wallet,f.wallet];fields[{'close_account':0,'close_recipient':1,'close_authority':2}[mutation]]=stranger
        f.suffix=[f.make_ix(TOKEN,b'\x09',fields)]
    elif mutation=='extra_close':f.suffix*=2
    elif mutation=='wrap_amount':f.prefix[-2]=f.make_ix(SYSTEM,struct.pack('<IQ',2,f.amount+1),[f.wallet,f.source])
    elif mutation=='missing_sync':f.prefix.pop()
    elif mutation=='sync_before_deposit':f.prefix[-1],f.prefix[-2]=f.prefix[-2],f.prefix[-1]
    elif mutation.startswith('ata_'):
        fields=[f.wallet,f.native,f.wallet,SOL_MINT,SYSTEM,TOKEN]
        fields[{'ata_owner':2,'ata_mint':3,'ata_address':1,'ata_program':5}[mutation]]=stranger
        f.prefix[2]=f.make_ix(ASSOCIATED_TOKEN,b'\x01',fields)
    elif mutation=='extra_transfer':f.suffix.append(f.make_ix(SYSTEM,struct.pack('<IQ',2,1),[f.wallet,stranger]))
    elif mutation in ('active_hook','transfer_fee'):
        b=bytearray(base64.b64decode(f.accounts[f.coin]['data'][0]))
        if mutation=='active_hook':b[202:234]=bytes(pk(stranger))
        else:b[166:168]=struct.pack('<H',1)
        f.accounts[f.coin]['data'][0]=base64.b64encode(b).decode()
    elif mutation=='delegate':
        b=bytearray(base64.b64decode(f.accounts[f.destination]['data'][0]));b[72:76]=struct.pack('<I',1)
        f.accounts[f.destination]['data'][0]=base64.b64encode(b).decode()
    elif mutation=='extra_signer':
        f.prefix.append(Instruction(pk(COMPUTE),b'\x02'+struct.pack('<I',200000),[AccountMeta(pk(stranger),True,False)]))
    else:f.accounts[f.wallet]['lamports']=f.amount
    f.compile()
    with pytest.raises(TradingPolicyError):f.verify()
    assert 'simulateTransaction' not in f.calls


@pytest.mark.parametrize('mutation',['wallet_drain','rent_drain','wrong_rent_cpi','wrong_setup_owner','foreign_cpi','extra_route_group','extra_wallet_token','output_short','fee_overcharge','closed_not_empty','changed_owner','simulation_error'])
def test_simulation_and_confirmed_effects_reject_tampering(mutation):
    f=NativeFixture()
    proof=f.verify()
    def mutate(sim):
        if mutation=='wallet_drain':sim['postBalances'][0]-=1
        elif mutation=='rent_drain':sim['postBalances'][f.keys.index(f.vault_in)]-=1
        elif mutation=='wrong_rent_cpi':sim['innerInstructions'][0]['instructions'][1]['parsed']['info']['lamports']+=1
        elif mutation=='wrong_setup_owner':sim['innerInstructions'][0]['instructions'][-1]['parsed']['info']['owner']=f.pool
        elif mutation=='foreign_cpi':sim['innerInstructions'][-1]['instructions'].append({'programId':SYSTEM,'parsed':{'type':'transfer','info':{'source':f.wallet,'destination':f.pool,'lamports':1}}})
        elif mutation=='extra_route_group':sim['innerInstructions'].append({'index':99,'instructions':sim['innerInstructions'][-1]['instructions']})
        elif mutation=='extra_wallet_token':sim['postTokenBalances'].append({'accountIndex':f.keys.index(f.pool),'owner':f.wallet,'mint':f.input,'programId':f.ip,'uiTokenAmount':{'amount':'1'}})
        elif mutation=='output_short':sim['innerInstructions'][-1]['instructions'][1]['parsed']['info']['tokenAmount']['amount']='1'
        elif mutation=='fee_overcharge':sim['innerInstructions'][-1]['instructions'][-1]['parsed']['info']['tokenAmount']['amount']=str(f.gross_output)
        elif mutation=='closed_not_empty':sim['snapshots'][f.native]=token_account(SOL_MINT,f.wallet,0,TOKEN)
        elif mutation=='changed_owner':sim['snapshots'][f.source]=token_account(f.input,f.pool,40_000_000,f.ip)
        else:sim['err']={'InstructionError':[3,'Custom']}
    f.mutate=mutate
    with pytest.raises(TradingPolicyError):f.verify()
    if mutation not in ('closed_not_empty','changed_owner'):
        with pytest.raises(TradingPolicyError):asyncio.run(f.validator.verify_confirmed(f.intent(proof)))


def test_proof_tampering_expiry_and_old_receipts():
    f=NativeFixture();proof=f.verify();intent=f.intent(proof)
    for field in ('requiredSolLamports','networkFeeLamports','routeIndex'):
        altered=copy.deepcopy(intent);altered['validation'][field]+=1
        with pytest.raises(TradingPolicyError):f.validator.check_record(altered)
    proof['context']['expires_at']=int(time.time())-1
    proof['summaryHash']=digest({k:v for k,v in proof.items() if k!='summaryHash'})
    with pytest.raises(TradingPolicyError):f.validator.check_record(intent)
    assert asyncio.run(f.validator.verify_confirmed(intent))
    from tests.solana_trading.test_semantic_validation import Fixture
    old=Fixture();p=old.verify()
    assert p['version']=='metis-spl-v1'
    assert asyncio.run(old.validator.verify_confirmed(old.intent(p)))


@pytest.mark.parametrize('shared', [False, True])
@pytest.mark.parametrize('new_output', [False, True])
def test_token2022_to_classic_and_optional_ata(shared, new_output):
    f = NativeFixture(native=False, shared=shared, new_output=new_output)
    proof = f.verify()
    assert proof['version'] == 'metis-accounts-v2'
    assert proof['accountPlan']['wrapAmount'] == 0
    assert not proof['accountPlan']['closes']
    assert asyncio.run(f.validator.verify_confirmed(f.intent(proof)))


@pytest.mark.parametrize('mutation', ['snapshot_amount', 'snapshot_lamports', 'negative_program', 'negative_account'])
def test_rpc_snapshot_and_compiled_indices_are_consistent(mutation):
    f = NativeFixture(compiled=True)
    def mutate(sim):
        if mutation == 'snapshot_amount':
            sim['snapshots'][f.source] = token_account(f.input, f.wallet, 1, f.ip)
        elif mutation == 'snapshot_lamports':
            sim['snapshots'][f.vault_out]['lamports'] += 1
        elif mutation == 'negative_program':
            sim['innerInstructions'][-1]['instructions'][0]['programIdIndex'] = -1
        else:
            sim['innerInstructions'][-1]['instructions'][0]['accounts'][0] = -1
    f.mutate = mutate
    with pytest.raises(TradingPolicyError):
        f.verify()


@pytest.mark.parametrize('mutation', ['wrong_account', 'wrong_amount', 'double_fee'])
def test_shared_fee_self_transfer_cannot_hide_funds(mutation):
    f = NativeFixture(shared=True)
    proof = f.verify()
    def mutate(sim):
        rows = sim['innerInstructions'][-1]['instructions']
        row = next(r for r in rows if r['parsed']['info']['source'] == r['parsed']['info']['destination'])
        if mutation == 'wrong_account':
            row['parsed']['info'].update(source=f.shared_in, destination=f.shared_in, mint=f.input)
            row['programId'] = f.ip
        elif mutation == 'wrong_amount':
            row['parsed']['info']['tokenAmount']['amount'] = str(f.fee + 1)
        else:
            rows.append(copy.deepcopy(row))
    f.mutate = mutate
    with pytest.raises(TradingPolicyError):
        f.verify()
    with pytest.raises(TradingPolicyError):
        asyncio.run(f.validator.verify_confirmed(f.intent(proof)))


@pytest.mark.parametrize('buying', [False, True])
def test_preview_and_prepare_expose_costs_without_authorizing_preview(buying, monkeypatch, tmp_path):
    from hello_agents.api.trading_storage import TradingStorage
    from hello_agents.solana_trading.storage import TradeIntentStore
    from hello_agents.solana_trading.service import SolanaTradingService
    from tests.solana_trading.test_service import TRADE_STAGE_FLAGS
    for flag in TRADE_STAGE_FLAGS:
        monkeypatch.setenv(flag, '1')
    f = NativeFixture(buying=buying, new_output=buying)
    async def search_tokens(_query):
        return [{'id': mint, 'symbol': symbol, 'name': symbol, 'decimals': 9, 'tokenProgram': program}
                for mint, symbol, program in ((f.input, 'INPUT', f.ip), (f.output, 'OUTPUT', f.op))]
    async def order(**kwargs):
        assert kwargs['taker'] == f.wallet
        return f.order | {'inUsdValue': '1', 'priceImpactPct': '0.1'}
    from types import SimpleNamespace
    client = SimpleNamespace(search_tokens=search_tokens, order=order, _rpc=f._rpc)
    store = TradeIntentStore(TradingStorage(db_path=str(tmp_path / 'trades.db'), migrate_json=False))
    service = SolanaTradingService(client, store)
    preview = asyncio.run(service.preview(f.request, wallet_address=f.wallet))
    assert preview['submission']['enabled'] is True
    assert preview['costs']['requiredSolLamports'] == 5200 + len(f.created) * RENT + (f.amount if buying else 0)
    assert not {'transaction', 'requestId', 'validation'} & preview.keys()
    assert not {'messageHash', 'summaryHash', 'expiresAt'} & preview['costs'].keys()
    prepared = asyncio.run(service.prepare_order(user_id='fixture', wallet_address=f.wallet, request=f.request))
    assert prepared['validation']['version'] == 'metis-accounts-v2'
    assert prepared['costs'] == preview['costs']
    persisted = store.get_owned(prepared['requestId'], user_id='fixture', wallet_address=f.wallet)
    assert persisted['state'] == 'awaiting_signature'
    assert persisted['validation']['messageHash'] == prepared['validation']['messageHash']
    assert set(f.calls) <= {'getMultipleAccounts', 'getMinimumBalanceForRentExemption', 'simulateTransaction'}


def _set_native_shared_authority(f: NativeFixture, authority_id: int, *, event_account: str | None = None) -> str:
    authority = str(Pubkey.find_program_address([b'authority', bytes([authority_id])], pk(JUPITER))[0])
    f.authority = authority
    f.fee_owner = authority
    f.accounts[authority] = account(SYSTEM)
    f.token_specs[f.shared_in] = (f.input, authority, 0, f.ip)
    f.token_specs[f.shared_out] = (f.output, authority, 0, f.op)
    f.accounts[f.shared_in] = token_account(*f.token_specs[f.shared_in])
    f.accounts[f.shared_out] = token_account(*f.token_specs[f.shared_out])
    raw = bytearray(f.route_data)
    raw[8] = authority_id
    f.route_data = bytes(raw)
    f.route_keys[0] = authority
    f.route_keys[10] = event_account or authority
    f.compile()
    return authority


@pytest.mark.parametrize('buying', [False, True])
@pytest.mark.parametrize('authority_id', [0, 11, 15])
@pytest.mark.parametrize('with_empty_pda', [False, True])
def test_classic_spl_shared_route_with_platform_fee_and_program_event_authority(buying, authority_id, with_empty_pda):
    f = NativeFixture(buying=buying, shared=True, token2022=False, native=False, new_output=False)
    if buying:
        # Non-native input already holds SPL balance (no WSOL wrap deposit).
        f.token_specs[f.source] = (f.input, f.wallet, 50_000_000, f.ip)
        f.accounts[f.source] = token_account(*f.token_specs[f.source])
    empty_pda = None
    if with_empty_pda:
        empty_pda = str(Pubkey.find_program_address([b'optional_tick_array'], pk(DEX))[0])
        assert not pk(empty_pda).is_on_curve()
        f.accounts[empty_pda] = None
        def make_ix_with_empty(program, data, keys):
            return Instruction(
                pk(program), data,
                [AccountMeta(pk(k), k == f.wallet, k in f.token_specs or k in (f.wallet, f.pool, empty_pda)) for k in keys],
            )
        f.make_ix = make_ix_with_empty
        f.route_keys.append(empty_pda)
    _set_native_shared_authority(f, authority_id)
    proof = f.verify()
    assert proof['version'] == 'metis-accounts-v2'
    assert proof['routeKind'] == 'shared'
    assert proof['feeAccount'] == f.fee_account
    assert proof['emptyAccounts'] == ([empty_pda] if with_empty_pda else [])
    # Pre-RPC handoff avoids a wasted getMultipleAccounts round-trip.
    assert f.calls.count('getMultipleAccounts') == 1
    assert f.validator.check_record(f.intent(proof)) == proof
    assert asyncio.run(f.validator.verify_confirmed(f.intent(proof))) is True


def test_classic_spl_zero_fee_with_optional_uninitialized_amm_pda_hands_off_to_v2():
    f = NativeFixture(buying=False, shared=True, token2022=False, native=False, new_output=False)
    # Zero platform fee: hits v1 first and hands off cleanly to v2 on uninitialized AMM PDA.
    f.fee = 0
    f.output_amount = f.gross_output
    f.order.update(
        outAmount=str(f.output_amount),
        otherAmountThreshold=str(f.output_amount * 9900 // 10000),
        feeBps=0,
        platformFee={'feeBps': 0},
        feeMint=None,
    )
    f.route_keys.pop(12)  # No fee account when platform_fee_bps == 0.
    raw = bytearray(f.route_data)
    struct.pack_into('<Q', raw, 17, f.output_amount)
    struct.pack_into('<H', raw, 27, 0)
    f.route_data = bytes(raw)
    empty_pda = str(Pubkey.find_program_address([b'optional_tick_array'], pk(DEX))[0])
    assert not pk(empty_pda).is_on_curve()
    f.accounts[empty_pda] = None
    def make_ix_with_empty(program, data, keys):
        return Instruction(
            pk(program), data,
            [AccountMeta(pk(k), k == f.wallet, k in f.token_specs or k in (f.wallet, f.pool, empty_pda)) for k in keys],
        )
    f.make_ix = make_ix_with_empty
    f.route_keys.append(empty_pda)
    _set_native_shared_authority(f, 9)
    # Remove the 0-amount self-transfer emitted by NativeFixture.simulate() when fee == 0.
    f.mutate = lambda sim: sim['innerInstructions'][-1]['instructions'].__setitem__(
        slice(None),
        [ix for ix in sim['innerInstructions'][-1]['instructions']
         if ix['parsed']['info']['source'] != ix['parsed']['info']['destination']],
    )
    proof = f.verify()
    assert proof['version'] == 'metis-accounts-v2'
    assert proof['feeAccount'] is None
    assert proof['emptyAccounts'] == [empty_pda]
    assert asyncio.run(f.validator.verify_confirmed(f.intent(proof))) is True


@pytest.mark.parametrize('case', ['id_16', 'wrong_authority_pda', 'stranger', 'empty_pda_initialized', 'fee_overcharge'])
def test_classic_spl_shared_route_extended_boundaries_fail_closed(case):
    f = NativeFixture(buying=False, shared=True, token2022=False, native=False, new_output=False)
    if case == 'id_16':
        _set_native_shared_authority(f, 16)
    elif case == 'wrong_authority_pda':
        wrong_pda = str(Pubkey.find_program_address([b'authority', bytes([2])], pk(JUPITER))[0])
        f.accounts[wrong_pda] = account(SYSTEM)
        _set_native_shared_authority(f, 11, event_account=wrong_pda)
    elif case == 'stranger':
        stranger = str(Pubkey.new_unique())
        f.accounts[stranger] = account(SYSTEM)
        _set_native_shared_authority(f, 11, event_account=stranger)
    elif case == 'empty_pda_initialized':
        empty_pda = str(Pubkey.find_program_address([b'optional_tick_array'], pk(DEX))[0])
        f.accounts[empty_pda] = None
        def make_ix_with_empty(program, data, keys):
            return Instruction(
                pk(program), data,
                [AccountMeta(pk(k), k == f.wallet, k in f.token_specs or k in (f.wallet, f.pool, empty_pda)) for k in keys],
            )
        f.make_ix = make_ix_with_empty
        f.route_keys.append(empty_pda)
        _set_native_shared_authority(f, 11)
        f.mutate = lambda sim: sim['snapshots'].__setitem__(empty_pda, account(DEX, b'init', lamports=1000))
    else:
        _set_native_shared_authority(f, 11)
        def overcharge(sim):
            rows = sim['innerInstructions'][-1]['instructions']
            self_ix = next(r for r in rows if r['parsed']['info']['source'] == r['parsed']['info']['destination'])
            self_ix['parsed']['info']['tokenAmount']['amount'] = str(f.fee + 1)
        f.mutate = overcharge
    with pytest.raises(TradingPolicyError):
        f.verify()
    if case in {'id_16', 'wrong_authority_pda', 'stranger'}:
        assert 'simulateTransaction' not in f.calls

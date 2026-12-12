"""Versioned Metis policy for native SOL, ATAs and inert Token-2022 extensions.

Legacy proofs keep their original verifier. This policy must validate the full
message and its effects; it is never a fallback that skips an old check.
"""
from __future__ import annotations

import base64
import time
from dataclasses import asdict
from decimal import Decimal

from solders.address_lookup_table_account import AddressLookupTable
from solders.message import MessageV0
from solders.pubkey import Pubkey
from solders.transaction import VersionedTransaction

from .constants import SOL_MINT
from .errors import TradingPolicyError
from .semantic_validation import (
    MetisTransactionValidator, SwapContext, require, _raw, _route, token_account,
    _check_intermediate_mint, digest, message_hash, ALT, SYSTEM, COMPUTE, JUPITER,
    TOKEN, TOKEN_2022, MEMO, ASSOCIATED_TOKEN, MAX_NETWORK_FEE,
    MAX_PLATFORM_FEE_BPS, SIGNATURE_FEE_LAMPORTS,
)
from .account_lifecycle import parse_lifecycle

EXTENDED_POLICY_VERSION = 'metis-accounts-v2'


def extended_context(request, wallet, order):
    require(order.get('router') == 'metis' and order.get('mode') == 'manual',
            'TRANSACTION_ROUTE_UNSUPPORTED', route_reason='router')
    require(order.get('gasless') is False and order.get('swapMode', 'ExactIn') == 'ExactIn',
            'TRANSACTION_ROUTE_UNSUPPORTED', route_reason='swap_mode')
    require(request.input_mint != request.output_mint)
    require(order.get('inputMint') == request.input_mint and order.get('outputMint') == request.output_mint)
    require(order.get('taker') == wallet and order.get('receiver') in (None, '', wallet))
    require(not order.get('referralAccount') and order.get('feePayer') in (None, '', wallet) and order.get('rentPayer') in (None, '', wallet))
    amount, out, slippage, fee = int(order['inAmount']), int(order['outAmount']), int(order['slippageBps']), int(order['feeBps'])
    require(amount == int(request.amount) and 0 < amount < 2**64 and 0 < out < 2**64)
    require(slippage == (request.slippage_bps if request.slippage_bps is not None else 50) and 10 <= slippage <= 300)
    require(0 <= fee <= MAX_PLATFORM_FEE_BPS and int((order.get('platformFee') or {}).get('feeBps', 0)) == fee)
    require(order.get('feeMint') in (None, request.input_mint, request.output_mint))
    minimum = out * (10_000 - slippage) // 10_000
    require(minimum > 0 and int(order['otherAmountThreshold']) == minimum)
    return SwapContext(str(order['requestId']), wallet, request.input_mint, request.output_mint,
                       amount, out, minimum, slippage, fee, int(time.time()) + 45)


class ExtendedMetisTransactionValidator(MetisTransactionValidator):
    async def _verify(self, *, request, wallet, order):
        ctx = extended_context(request, wallet, order)
        encoded = order['transaction']
        raw = base64.b64decode(encoded, validate=True)
        require(len(raw) <= 1232)
        tx = VersionedTransaction.from_bytes(raw)
        tx.sanitize()
        require(bytes(tx) == raw)
        m = tx.message
        require(isinstance(m, MessageV0), 'TRANSACTION_ROUTE_UNSUPPORTED', route_reason='transaction_version')
        require(m.header.num_required_signatures == 1 and m.header.num_readonly_signed_accounts == 0)
        require(len(tx.signatures) == 1 and bytes(tx.signatures[0]) == bytes(64))
        keys = list(map(str, m.account_keys))
        require(keys[0] == wallet and not tx.uses_durable_nonce())
        count = len(keys)
        writable = [i < count - m.header.num_readonly_unsigned_accounts for i in range(count)]
        slot, loaded = 0, {'writable': [], 'readonly': []}
        if m.address_table_lookups:
            lookup_keys = [str(x.account_key) for x in m.address_table_lookups]
            require(len(set(lookup_keys)) == len(lookup_keys))
            slot, tables = await self._accounts(lookup_keys)
            for lookup, account in zip(m.address_table_lookups, tables):
                require(account is not None and account.get('owner') == ALT and not account.get('executable'))
                table = AddressLookupTable.deserialize(_raw(account))
                require(table.meta.deactivation_slot == 2**64 - 1)
                active = len(table.addresses) if table.meta.last_extended_slot < slot else table.meta.last_extended_slot_start_index
                for name, indexes in (('writable', lookup.writable_indexes), ('readonly', lookup.readonly_indexes)):
                    for i in indexes:
                        require(i < active)
                        loaded[name].append(str(table.addresses[i]))
            keys += loaded['writable'] + loaded['readonly']
            writable += [True] * len(loaded['writable']) + [False] * len(loaded['readonly'])
        require(len(keys) <= 100 and len(set(keys)) == len(keys))
        slot, accounts = await self._accounts(keys, slot)
        require(accounts[0]['owner'] == SYSTEM and not accounts[0].get('executable') and not _raw(accounts[0]))
        by_key = dict(zip(keys, accounts))
        route_ix, route_index, other, seen_compute, cu_limit, cu_price = None, -1, [], set(), 0, 0
        for index, ix in enumerate(m.instructions):
            program = keys[ix.program_id_index]
            require(not writable[ix.program_id_index])
            if program == COMPUTE:
                require(route_ix is None and not other and not ix.accounts and len(ix.data) > 0)
                kind = ix.data[0]
                require(kind in (2, 3) and kind not in seen_compute)
                seen_compute.add(kind)
                require(len(ix.data) == (5 if kind == 2 else 9))
                if kind == 2:
                    cu_limit = int.from_bytes(ix.data[1:], 'little')
                    require(0 < cu_limit <= 1_400_000)
                else:
                    cu_price = int.from_bytes(ix.data[1:], 'little')
            elif program == JUPITER:
                require(route_ix is None)
                route_ix, route_index = ix, index
            else:
                other.append((index, ix))
        require(route_ix is not None and cu_limit > 0)
        fee = SIGNATURE_FEE_LAMPORTS + (cu_limit * cu_price + 999_999) // 1_000_000
        require(fee <= MAX_NETWORK_FEE, 'NETWORK_FEE_LIMIT_EXCEEDED')
        authority_id, programs, steps = _route(bytes(route_ix.data), ctx, order.get('routePlan') or [])
        a = [keys[i] for i in route_ix.accounts]
        event = str(Pubkey.find_program_address([b'__event_authority'], Pubkey.from_string(JUPITER))[0])
        mints = {step[k] for step in steps for k in ('inputMint', 'outputMint')}
        mint_programs, decimals = {}, {}
        for mint in mints:
            account = by_key.get(mint)
            # Token-2022 mints must be present for extension inspection. Classic
            # intermediate mints not in the message are bound via vault data.
            if account is None:
                require(mint not in (ctx.input_mint, ctx.output_mint))
                continue
            require(not writable[keys.index(mint)] and not account.get('executable'))
            program = account['owner']
            require(program in (TOKEN, TOKEN_2022), 'TRANSACTION_ROUTE_UNSUPPORTED', route_reason='token_program')
            if program == TOKEN_2022:
                _check_intermediate_mint(account)
            else:
                require(len(_raw(account)) == 82)
            mint_programs[mint], decimals[mint] = program, _raw(account)[44]
        ip, op = mint_programs[ctx.input_mint], mint_programs[ctx.output_mint]
        direct = authority_id is None
        fee_mint = order.get('feeMint') or ctx.output_mint
        fee_account = authority = shared_source = shared_destination = None
        if direct:
            require(len(a) >= 10 and a[0] == wallet and a[3:7] == [ctx.input_mint, ctx.output_mint, ip, op])
            require(a[7:10] == [JUPITER, event, JUPITER])
            source, destination, remaining_start = a[1], a[2], 10
            if ctx.platform_fee_bps:
                require(len(a) > 10)
                fee_account, remaining_start = a[10], 11
            bindings = [(source, ctx.input_mint, wallet), (destination, ctx.output_mint, wallet)]
        else:
            require(len(a) >= 12 and a[1] == wallet and a[6:10] == [ctx.input_mint, ctx.output_mint, ip, op])
            authority = str(Pubkey.find_program_address([b'authority', bytes([authority_id])], Pubkey.from_string(JUPITER))[0])
            require(a[0] == authority and a[10:12] == [event, JUPITER])
            source, destination, shared_source, shared_destination, remaining_start = a[2], a[5], a[3], a[4], 12
            if ctx.platform_fee_bps:
                require(len(a) > 12)
                fee_account, remaining_start = a[12], 13
            require(wallet not in a[remaining_start:] and source not in a[remaining_start:] and destination not in a[remaining_start:])
            bindings = [(source, ctx.input_mint, wallet), (destination, ctx.output_mint, wallet),
                        (shared_source, ctx.input_mint, authority), (shared_destination, ctx.output_mint, authority)]
        require(source != destination)
        plan = parse_lifecycle(instructions=other, keys=keys, writable=writable, route_index=route_index,
                               ctx=ctx, source=source, destination=destination, mint_programs=mint_programs, by_key=by_key)
        rent_cache = {}
        for create in plan['creates'].values():
            if create['space'] not in rent_cache:
                reply = await self.client._rpc('getMinimumBalanceForRentExemption', [create['space'], {'commitment': 'confirmed'}])
                rent = reply['result']
                require(type(rent) is int and 0 < rent <= 10_000_000)
                rent_cache[create['space']] = rent
            create['rent'] = rent_cache[create['space']]
        token_accounts, empty_accounts = {}, []
        used = set(route_ix.accounts)
        pools = {step['pool'] for step in steps}
        for step in steps:
            require(step['pool'] in a[remaining_start:] and by_key[step['pool']]['owner'] == step['program'])
        auxiliary = {MEMO} if any(step['variant'] in (47, 75) for step in steps) else set()
        allowed_programs = programs | auxiliary | {JUPITER, COMPUTE, TOKEN, TOKEN_2022}
        if plan['creates']:
            allowed_programs |= {ASSOCIATED_TOKEN, SYSTEM}
        elif plan['wrapAmount']:
            allowed_programs.add(SYSTEM)
        for i, (key, account) in enumerate(zip(keys, accounts)):
            if account and account.get('executable'):
                require(key in allowed_programs and not writable[i])
            if not writable[i] or i == 0:
                continue
            require(i in used and (account is None or not account.get('executable')))
            create = plan['creates'].get(key)
            if account is None:
                if create is None:
                    # AMMs can include an uninitialized optional tick-array PDA.
                    # It gets no spending permission: require no lamport change,
                    # no initialization CPI, and a null post-simulation account.
                    require(key not in (source, destination) and not Pubkey.from_string(key).is_on_curve())
                    empty_accounts.append(key)
                    continue
                require(create['new'])
                token_accounts[key] = {'mint': create['mint'], 'owner': wallet, 'program': create['program'], 'amount': 0, 'lamports': 0}
                continue
            if account['owner'] not in (TOKEN, TOKEN_2022):
                require(account['owner'] in programs)
                continue
            mint, owner, amount = token_account(account, allow_token2022=True)
            require(mint in mints)
            if account['owner'] == TOKEN_2022:
                require(mint_programs.get(mint) == TOKEN_2022)
            else:
                require(mint_programs.get(mint, TOKEN) == TOKEN)
            if owner == wallet:
                require(key in (source, destination))
            elif key == fee_account:
                pass
            else:
                require(owner == authority or owner in pools or owner in a[remaining_start:])
                require(not Pubkey.from_string(owner).is_on_curve())
            raw_token = _raw(account)
            if mint == SOL_MINT:
                require(account['owner'] == TOKEN and raw_token[109:113] == b'\x01\0\0\0')
                reserve = int.from_bytes(raw_token[113:121], 'little')
                # Pool vaults may hold unsynchronized donations. They cannot
                # be synced/closed by this policy and their excess must remain
                # unchanged by the lamport/token-delta checks below.
                require(account['lamports'] >= amount + reserve)
                if owner == wallet:
                    require(account['lamports'] == amount + reserve)
            else:
                require(raw_token[109:113] == bytes(4))
            token_accounts[key] = {'mint': mint, 'owner': owner, 'program': account['owner'], 'amount': amount, 'lamports': account['lamports']}
        for key, mint, owner in bindings:
            require(key in token_accounts and token_accounts[key]['mint'] == mint and token_accounts[key]['owner'] == owner)
            require(token_accounts[key]['program'] == mint_programs[mint])
        if fee_account:
            require(fee_account in token_accounts and fee_account not in (source, destination))
            require(token_accounts[fee_account]['mint'] == fee_mint and token_accounts[fee_account]['owner'] != wallet)
        required_sol = fee + plan['wrapAmount'] + sum(c['rent'] for c in plan['creates'].values() if c['new'])
        if accounts[0]['lamports'] < required_sol:
            raise TradingPolicyError('SOL 余额不足以覆盖支付、网络费及账户租金',
                                     code='INSUFFICIENT_SOL_RESERVE', details={
                'asset': 'SOL', 'available': str(Decimal(accounts[0]['lamports']) / 10**9),
                'requested': str(Decimal(plan['wrapAmount']) / 10**9),
                'required_estimate': str(Decimal(required_sol) / 10**9),
                'can_adjust_amount': ctx.input_mint == SOL_MINT,
            })
        proof = {'version': EXTENDED_POLICY_VERSION, 'context': asdict(ctx), 'messageHash': message_hash(encoded),
                 'accountKeys': keys, 'loadedAddresses': loaded, 'source': source, 'destination': destination,
                 'sharedSource': shared_source, 'sharedDestination': shared_destination, 'routeKind': 'direct' if direct else 'shared',
                 'routeIndex': route_index, 'accountPlan': plan, 'tokenAccounts': token_accounts,
                 'emptyAccounts': empty_accounts,
                 'feeMint': fee_mint, 'feeAccount': fee_account, 'programs': sorted(programs), 'auxiliaryPrograms': sorted(auxiliary),
                 'mintDecimals': decimals, 'networkFeeLamports': fee, 'requiredSolLamports': required_sol}
        post_keys = list(token_accounts) + empty_accounts
        reply = await self.client._rpc('simulateTransaction', [encoded, {
            'encoding': 'base64', 'sigVerify': False, 'replaceRecentBlockhash': False, 'commitment': 'confirmed',
            'minContextSlot': slot, 'innerInstructions': True, 'accounts': {'encoding': 'base64', 'addresses': post_keys},
        }])
        sim = reply['result']['value']
        require(reply['result']['context']['slot'] >= slot)
        require(sim.get('err') is None, 'TRANSACTION_SIMULATION_FAILED')
        require(sim.get('loadedAddresses', {'writable': [], 'readonly': []}) == loaded)
        from .transaction_effects import check_extended_effects
        check_extended_effects(proof, sim)
        require(isinstance(sim.get('accounts'), list) and len(sim['accounts']) == len(post_keys))
        post_amounts = {keys[row['accountIndex']]: int(row['uiTokenAmount']['amount'])
                        for row in sim['postTokenBalances']}
        for key, after in zip(post_keys, sim['accounts']):
            if key in plan['closes'] or key in empty_accounts:
                require(after is None or (after.get('owner') == SYSTEM and after.get('lamports') == 0
                                           and not after.get('executable') and not _raw(after)))
                continue
            info, before = token_accounts[key], by_key[key]
            mint, owner, amount = token_account(after, allow_token2022=True)
            require((mint, owner) == (info['mint'], info['owner']) and amount == post_amounts[key])
            require(after['owner'] == info['program'])
            require(after['lamports'] == sim['postBalances'][keys.index(key)])
            if before is not None:
                rb, ra = _raw(before), _raw(after)
                require(rb[:64] == ra[:64] and rb[72:] == ra[72:])
                if info['mint'] != SOL_MINT:
                    require(after['lamports'] == before['lamports'])
            else:
                create = plan['creates'][key]
                require(len(_raw(after)) == create['space'] and after['lamports'] == create['rent'])
        require(time.time() < ctx.expires_at, 'TRANSACTION_REVIEW_EXPIRED')
        proof['simulationSlot'] = reply['result']['context']['slot']
        proof['summaryHash'] = digest(proof)
        return proof

    def check_record(self, intent, *, allow_expired=False):
        proof = intent.get('validation')
        require(isinstance(proof, dict) and proof.get('version') == EXTENDED_POLICY_VERSION)
        require(digest({k: v for k, v in proof.items() if k != 'summaryHash'}) == proof.get('summaryHash'))
        ctx = SwapContext(**proof['context'])
        require((ctx.request_id, ctx.wallet, ctx.input_mint, ctx.output_mint, str(ctx.amount)) ==
                (intent['request_id'], intent['wallet_address'], intent['input_mint'], intent['output_mint'], intent['amount']))
        require(message_hash(intent['order']['transaction']) == proof['messageHash'])
        require(allow_expired or time.time() < ctx.expires_at, 'TRANSACTION_REVIEW_EXPIRED')
        return proof

    async def verify_confirmed(self, intent):
        proof = self.check_record(intent, allow_expired=True)
        reply = await self.client._rpc('getTransaction', [intent['signature'], {'encoding': 'base64', 'commitment': 'confirmed', 'maxSupportedTransactionVersion': 0}])
        result = reply.get('result')
        if result is None:
            return False
        require(message_hash(result['transaction'][0]) == proof['messageHash'])
        require(result['meta']['err'] is None and result['meta'].get('loadedAddresses') == proof['loadedAddresses'])
        from .transaction_effects import check_extended_effects
        check_extended_effects(proof, result['meta'])
        return True

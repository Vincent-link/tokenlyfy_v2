"""Balance and CPI invariants shared by pre-sign simulation and chain receipts."""
from __future__ import annotations

from .constants import SOL_MINT
from .semantic_validation import SwapContext, require, TOKEN, TOKEN_2022, JUPITER, MEMO, MAX_NETWORK_FEE
from .account_lifecycle import check_setup_cpis, decode_cpi


def check_extended_effects(proof: dict, meta: dict) -> None:
    ctx = SwapContext(**proof['context'])
    keys, accounts, plan = proof['accountKeys'], proof['tokenAccounts'], proof['accountPlan']
    pre, post, fee = meta.get('preBalances'), meta.get('postBalances'), meta.get('fee')
    require(isinstance(pre, list) and isinstance(post, list) and len(pre) == len(post) == len(keys))
    require(all(type(v) is int and v >= 0 for v in pre + post))
    require(type(fee) is int and fee == proof['networkFeeLamports'] and 0 < fee <= MAX_NETWORK_FEE)
    groups = {}
    require(isinstance(meta.get('innerInstructions'), list))
    for group in meta['innerInstructions']:
        index = group['index']
        require(type(index) is int and index >= 0 and index not in groups and isinstance(group.get('instructions'), list))
        groups[index] = group['instructions']
    check_setup_cpis(proof, groups)
    route_rows = groups.pop(proof['routeIndex'], [])
    require(route_rows and not any(groups.values()))
    delta = {key: 0 for key in accounts}
    source, destination, fee_account = proof['source'], proof['destination'], proof.get('feeAccount')
    spent = received = paid_fee = 0
    self_fee = None
    input_fee = proof['feeMint'] == ctx.input_mint
    for ix in route_rows:
        program, kind, info = decode_cpi(ix, keys)
        require(program in set(proof['programs']) | set(proof['auxiliaryPrograms']) | {TOKEN, TOKEN_2022, JUPITER})
        if program == MEMO:
            if 'parsed' in ix:
                require(not ix.get('accounts') and isinstance(info, str) and len(info.encode()) <= 256)
            else:
                require(not info['accounts'] and len(info['raw']) <= 256)
                info['raw'].decode('utf-8', errors='strict')
            continue
        if program not in (TOKEN, TOKEN_2022):
            continue
        require(kind in ('transfer', 'transferChecked'))
        require(program != TOKEN_2022 or kind == 'transferChecked')
        src, dst = info['source'], info['destination']
        require(src in accounts and dst in accounts)
        si, di = accounts[src], accounts[dst]
        require(si['program'] == di['program'] == program and si['mint'] == di['mint'])
        require(info.get('authority') == si['owner'])
        value = info.get('tokenAmount') or {}
        amount = int(info.get('amount', value.get('amount', -1)))
        require(0 <= amount < 2**64)
        if kind == 'transferChecked':
            require(info.get('mint') == si['mint'])
            require(info.get('decimals', value.get('decimals')) == proof['mintDecimals'].get(si['mint']))
        if src == dst:
            # Jupiter can retain its output fee in the shared destination and
            # emit a Token self-transfer. It moves no funds. Accept only this
            # declared fee account and bind its amount to the actual net fee.
            require(proof['routeKind'] == 'shared' and src == fee_account and self_fee is None)
            require(src in (proof['sharedSource'], proof['sharedDestination']) and si['mint'] == proof['feeMint'])
            require(si['owner'] != ctx.wallet)
            self_fee = amount
            continue
        delta[src] -= amount
        delta[dst] += amount
        if proof['routeKind'] == 'direct':
            if src == source:
                require(di['owner'] != ctx.wallet and si['mint'] == ctx.input_mint)
                spent += amount
                if dst == fee_account:
                    require(input_fee)
                    paid_fee += amount
            elif dst == destination:
                require(si['owner'] != ctx.wallet and di['mint'] == ctx.output_mint and src != fee_account)
                received += amount
            elif src == destination and dst == fee_account:
                require(not input_fee)
                paid_fee += amount
                # Never pay a fee from an existing output balance.
                require(paid_fee <= received * ctx.platform_fee_bps // 10_000)
            else:
                require(False)
        else:
            if src == source:
                require(dst == proof['sharedSource'] or (input_fee and dst == fee_account))
                spent += amount
            if dst == destination:
                require(src == proof['sharedDestination'])
                received += amount
            require(src != destination and dst != source)
    require(spent == ctx.amount)
    if fee_account:
        if proof['routeKind'] == 'shared':
            # Shared-account routes retain their fee in the declared account,
            # which can also be the shared source/destination. Verify its NET
            # increase, not total routed funds passing through that account.
            paid_fee = delta[fee_account]
        cap_base = ctx.amount if input_fee else received + (paid_fee if proof['routeKind'] == 'shared' else 0)
        require(0 <= paid_fee <= cap_base * ctx.platform_fee_bps // 10_000)
        require(delta[fee_account] == paid_fee)
        require(self_fee is None or self_fee == paid_fee)
    else:
        require(ctx.platform_fee_bps == 0)
    net_received = received - (paid_fee if proof['routeKind'] == 'direct' and not input_fee else 0)
    require(net_received >= ctx.minimum_output)
    if proof['routeKind'] == 'shared':
        for key in (proof['sharedSource'], proof['sharedDestination']):
            require(delta[key] == (paid_fee if key == fee_account else 0))

    # Independently bind all token balance rows to the resolved on-chain accounts.
    rows_by_phase = []
    for name in ('preTokenBalances', 'postTokenBalances'):
        rows = meta.get(name)
        require(isinstance(rows, list))
        balances = {}
        for row in rows:
            idx = row['accountIndex']
            require(type(idx) is int and 0 <= idx < len(keys) and idx not in balances)
            key = keys[idx]
            amount = int(row['uiTokenAmount']['amount'])
            require(0 <= amount < 2**64)
            if key in accounts:
                info = accounts[key]
                require((row.get('mint'), row.get('owner'), row.get('programId')) == (info['mint'], info['owner'], info['program']))
            else:
                require(row.get('owner') != ctx.wallet)
            balances[idx] = amount
        rows_by_phase.append(balances)
    before, after = rows_by_phase
    rent_locked = sum(c['rent'] for c in plan['creates'].values() if c['new'])
    wallet_delta = -fee - plan['wrapAmount'] - rent_locked
    for i, key in enumerate(keys):
        if i == 0:
            continue
        info = accounts.get(key)
        if info is None:
            require(pre[i] == post[i])
            continue
        create = plan['creates'].get(key)
        created = bool(create and create['new'])
        if created:
            require(i not in before and pre[i] == 0)
        else:
            require(i in before)
        deposit = plan['wrapAmount'] if key == plan['nativeAccount'] else 0
        resulting_tokens = before.get(i, 0) + deposit + delta[key]
        require(resulting_tokens >= 0)
        if key in plan['closes']:
            require(info['mint'] == SOL_MINT and i not in after and post[i] == 0)
            # Existing WSOL is explicitly reviewed as an additional unwrap.
            require(pre[i] == info['lamports'] and before.get(i, 0) == info['amount'])
            wallet_delta += pre[i] + (create['rent'] if created else 0) + deposit + delta[key]
        else:
            require(i in after and after[i] == resulting_tokens)
            expected_lamports = delta[key] if info['mint'] == SOL_MINT else 0
            if created:
                expected_lamports += create['rent']
            require(post[i] - pre[i] == expected_lamports)
    require(post[0] - pre[0] == wallet_delta)

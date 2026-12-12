"""Strict wallet account setup/cleanup for Jupiter transactions.

This module never builds, signs or broadcasts transactions. It recognizes only
idempotent ATAs, an exact native-input deposit, SyncNative, and a wallet-bound
WSOL close. All instruction bytes and account positions are checked.
"""
from __future__ import annotations

import struct
from solders.pubkey import Pubkey

from .constants import SOL_MINT
from .semantic_validation import (
    ASSOCIATED_TOKEN, SYSTEM, TOKEN, TOKEN_2022, _raw,
    _token2022_extensions, require, token_account,
)


def associated_address(wallet: str, mint: str, program: str) -> str:
    return str(Pubkey.find_program_address(
        [bytes(Pubkey.from_string(wallet)), bytes(Pubkey.from_string(program)), bytes(Pubkey.from_string(mint))],
        Pubkey.from_string(ASSOCIATED_TOKEN),
    )[0])


def account_size(mint_account: dict) -> int:
    if mint_account['owner'] == TOKEN:
        return 165
    extensions = _token2022_extensions(_raw(mint_account), account_type=1, base_size=82)
    # ATA ImmutableOwner, plus TransferHookAccount when the (disabled) mint hook
    # exists. Behavioral extensions are rejected before this helper is called.
    return 170 + (5 if 14 in extensions else 0)


def parse_lifecycle(*, instructions, keys, writable, route_index, ctx, source, destination,
                    mint_programs, by_key) -> dict:
    endpoints = {source: ctx.input_mint, destination: ctx.output_mint}
    native = source if ctx.input_mint == SOL_MINT else destination if ctx.output_mint == SOL_MINT else None
    plan = {'creates': {}, 'closes': [], 'wrapAmount': 0, 'nativeAccount': native, 'setupIndexes': []}
    synced = False
    for index, ix in instructions:
        program, data = keys[ix.program_id_index], bytes(ix.data)
        a = [keys[i] for i in ix.accounts]
        if program == ASSOCIATED_TOKEN:
            require(index < route_index and data == b'\x01' and len(a) == 6,
                    'TRANSACTION_ROUTE_UNSUPPORTED', route_reason='account_setup')
            payer, address, owner, mint, system, token_program = a
            require(payer == owner == ctx.wallet and system == SYSTEM)
            require(endpoints.get(address) == mint and mint_programs[mint] == token_program)
            require(address == associated_address(ctx.wallet, mint, token_program) and writable[keys.index(address)])
            require(address not in plan['creates'])
            before = by_key.get(address)
            if before is not None:
                require(token_account(before, allow_token2022=True)[:2] == (mint, ctx.wallet))
            plan['creates'][address] = {'mint': mint, 'program': token_program, 'index': index,
                                        'new': before is None, 'space': account_size(by_key[mint])}
            plan['setupIndexes'].append(index)
        elif program == SYSTEM:
            require(ctx.input_mint == SOL_MINT and index < route_index and not synced)
            require(a == [ctx.wallet, source] and len(data) == 12 and data[:4] == struct.pack('<I', 2))
            require(plan['wrapAmount'] == 0 and int.from_bytes(data[4:], 'little') == ctx.amount)
            require(by_key.get(source) is not None or source in plan['creates'])
            plan['wrapAmount'] = ctx.amount
        elif program == TOKEN and data == b'\x11':
            require(ctx.input_mint == SOL_MINT and index < route_index and a == [source])
            require(plan['wrapAmount'] == ctx.amount and not synced)
            synced = True
        elif program == TOKEN and data == b'\x09':
            require(native is not None and index > route_index and a == [native, ctx.wallet, ctx.wallet])
            require(not plan['closes'])
            plan['closes'].append(native)
        else:
            require(False, 'TRANSACTION_ROUTE_UNSUPPORTED', route_reason='extra_instruction')
    if native:
        require(plan['closes'] == [native])
        require(ctx.input_mint != SOL_MINT or (synced and plan['wrapAmount'] == ctx.amount))
    return plan


def decode_cpi(ix: dict, keys: list[str]) -> tuple[str, str, dict]:
    """Normalize parsed RPC and compiled getTransaction instructions equally."""
    program = ix.get('programId')
    if program is None:
        index = ix['programIdIndex']
        require(type(index) is int and 0 <= index < len(keys))
        program = keys[index]
    require(program in keys)
    if 'parsed' in ix:
        parsed = ix['parsed']
        if program not in (TOKEN, TOKEN_2022, SYSTEM):
            return program, 'other', parsed
        require(isinstance(parsed, dict) and isinstance(parsed.get('info'), dict))
        return program, parsed.get('type'), parsed['info']
    import base58
    raw = base58.b58decode(ix['data'])
    a = []
    for index in ix.get('accounts', []):
        if type(index) is int:
            require(0 <= index < len(keys))
            a.append(keys[index])
        else:
            a.append(index)
    require(all(k in keys for k in a))
    if program == SYSTEM:
        require(len(raw) == 52 and raw[:4] == bytes(4) and len(a) == 2)
        lamports, space = struct.unpack_from('<QQ', raw, 4)
        return program, 'createAccount', {'source': a[0], 'newAccount': a[1], 'lamports': lamports,
                                          'space': space, 'owner': str(Pubkey(raw[20:52]))}
    if program not in (TOKEN, TOKEN_2022):
        return program, 'other', {'raw': raw, 'accounts': a}
    require(bool(raw))
    if raw[0] in (3, 12):
        checked = raw[0] == 12
        require(len(raw) == (10 if checked else 9) and len(a) == (4 if checked else 3))
        info = {'source': a[0], 'destination': a[2 if checked else 1],
                'authority': a[3 if checked else 2], 'amount': str(int.from_bytes(raw[1:9], 'little'))}
        if checked:
            info.update(mint=a[1], decimals=raw[9])
        return program, 'transferChecked' if checked else 'transfer', info
    if raw[0] == 21:
        require(len(a) == 1 and len(raw) == 3 and raw[1:] == b'\x07\x00')
        return program, 'getAccountDataSize', {'mint': a[0], 'extensionTypes': ['immutableOwner']}
    if raw[0] == 22:
        require(len(a) == 1 and len(raw) == 1)
        return program, 'initializeImmutableOwner', {'account': a[0]}
    if raw[0] == 18:
        require(len(a) == 2 and len(raw) == 33)
        return program, 'initializeAccount3', {'account': a[0], 'mint': a[1], 'owner': str(Pubkey(raw[1:]))}
    require(False)


def check_setup_cpis(proof: dict, groups: dict) -> None:
    wallet = proof['context']['wallet']
    for address, create in proof['accountPlan']['creates'].items():
        rows = groups.pop(create['index'], [])
        if not create['new']:
            require(not rows)
            continue
        require(len(rows) == 4)
        decoded = [decode_cpi(ix, proof['accountKeys']) for ix in rows]
        program, mint = create['program'], create['mint']
        p, kind, info = decoded[0]
        require(p == program and kind == 'getAccountDataSize' and info == {'mint': mint, 'extensionTypes': ['immutableOwner']})
        p, kind, info = decoded[1]
        require(p == SYSTEM and kind == 'createAccount')
        require(info == {'source': wallet, 'newAccount': address, 'owner': program,
                         'lamports': create['rent'], 'space': create['space']})
        p, kind, info = decoded[2]
        require(p == program and kind == 'initializeImmutableOwner' and info == {'account': address})
        p, kind, info = decoded[3]
        require(p == program and kind == 'initializeAccount3' and
                info == {'account': address, 'mint': mint, 'owner': wallet})

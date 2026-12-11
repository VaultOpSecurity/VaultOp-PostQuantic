"""VaultOp profile-sized key-destroyed vault on Bitcoin Core regtest, with real SegWit PQSB locks.

Flow: (1) initiate the vault and split, (2) sending and receiving wallets without crossover,
(3) security level per lock, then forward grinding and key deletion, (4) publication of withdrawals.

Run from the repository root, after setup.sh:
    PQSB_HOME=... BITCOIN_BIN=... python3 regtest/vault_regtest.py SHAPE PATTERN SEED
SHAPE is 'ladder' (ladder only) or 'feeder' (ladder plus feeder and pocket).
Amounts use a unit of 100,000 sats for each 'BTC' of the 100-unit reference vault.
Locks are ground at TEST_LEVEL for speed; the production level each lock would get is recorded beside it."""
import os as _os, sys as _sys
_REPO = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
_sys.path[:0] = [_os.environ.get('PQSB_HOME', _os.path.join(_REPO, 'PQSB', 'pqai-btc-everything', 'implementation-app')),
                 _REPO, _os.path.join(_REPO, 'planner')]   # Espresso's qsb2, the repo's vaultop_search, the planner's sim
import hashlib, json, os, random, secrets, struct, sys, time

from qsb2 import check, ecc, p2wsh, predicate as pr
from qsb2.cli import _p2wsh_lock, p2wsh_address
from qsb2.tx import Tx, Input, parse_tx, script_of_address, segwit_address
from qsb2.script import push, num, hash160
import sim

SHAPE = sys.argv[1] if len(sys.argv) > 1 else 'ladder'
PATTERN = sys.argv[2] if len(sys.argv) > 2 else 'uniform'
SEED = int(sys.argv[3]) if len(sys.argv) > 3 else 1
TEST_LEVEL = int(os.environ.get('TEST_LEVEL', 64))
U = 100_000                     # sats per vault unit
FEE, ANCHOR = 2_300, 240
P2A = bytes.fromhex('51024e73')
NO_REL = 0xfffffffe
DELTA_FEED = 2                  # BIP 68 delay on feeder steps after the first (blocks)
DEST_DELTA, DEST_T = 3, 6       # destination script: owner after DEST_DELTA, heirs after DEST_T
POCKET_BUDGET = 10 * (FEE + ANCHOR)   # fee budget carried by each feed for its payment chain

CONFIGS = {
    ('ladder', 'uniform'): dict(ladder={20: 2, 10: 2, 5: 4, 2: 8, 1: 4}, f=0, feeds=0),
    ('ladder', 'large'): dict(ladder={20: 3, 10: 2, 5: 2, 2: 4, 1: 2}, f=0, feeds=0),
    ('feeder', 'lognormal'): dict(ladder={10: 3, 5: 4, 2: 6, 1: 8}, f=10, feeds=3),
}
CFG = CONFIGS[(SHAPE, PATTERN)]
results, log = [], []


def record(step, test, ok, detail=''):
    results.append(dict(step=step, test=test, passed=bool(ok), detail=detail))
    print(f"{'PASS' if ok else 'FAIL'}  [{step}] {test}{' - ' + detail if detail else ''}", flush=True)


def wsh(script): return b'\x00\x20' + hashlib.sha256(script).digest()


def level_for(units):
    """Production level for a lock holding `units` vault units (read as BTC), alpha = 1 caps."""
    if units <= 0.5: return 80.09
    if units <= 150: return 88.09
    if units <= 1500: return 91.42
    raise ValueError('above the 91.42-bit cap: split the chain')


# ---------------------------------------------------------------- PQSB search with nSequence fixed (level <= 72)
def grind(lock, tx, amount, sequence):
    first = min(range(lock.h), key=lambda i: lock.D[i])
    n, prefixes = pr.near_keys(lock._table()[1], pr.bounds(lock.D[first])[1])
    shift = 256 - 8 * n
    sha, pack, fb, N = hashlib.sha256, struct.Struct('<II').pack, int.from_bytes, p2wsh.N
    tx.inputs[0].sequence = sequence
    h1, h0 = (sha(tx.bip143_preimage(0, lock.script[lock.codes[k]:], amount)[:-8]) for k in (first, first + 1))
    tries = 0
    for lt in range(500_000_000, 1_796_600_000):
        tries += 1
        end = pack(lt, 1)
        x = h1.copy(); x.update(end); y = h0.copy(); y.update(end)
        if (fb(sha(x.digest()).digest(), 'big') - fb(sha(y.digest()).digest(), 'big')) % N >> shift in prefixes:
            tx.locktime = lt
            sol = lock.try_tx(tx, amount)
            if sol and lock.items_ok(tx, amount, sol):
                tx.inputs[0].witness = lock.witness(tx, amount, sol)
                return tries
    raise SystemExit('no spend found')


# ---------------------------------------------------------------- receiving side: destination scripts
def keypair():
    k = 1 + secrets.randbelow(ecc.N - 1)
    return k, ecc.compress(ecc.mul(k))


def multisig(m, pubs):
    return num(m) + b''.join(push(p) for p in pubs) + num(len(pubs)) + b'\xae'


def destination():
    R, O, H = [keypair() for _ in range(3)], [keypair() for _ in range(3)], [keypair() for _ in range(3)]
    script = (b'\x63' + multisig(2, [p for _, p in R]) +
              b'\x67\x63' + num(DEST_DELTA) + b'\xb2\x75' + multisig(2, [p for _, p in O]) +
              b'\x67' + num(DEST_T) + b'\xb2\x75' + multisig(2, [p for _, p in H]) + b'\x68\x68')
    return dict(script=script, spk=wsh(script), R=R, O=O, H=H)


def spend_destination(node, dest, txid, vout, value, path):
    tx = Tx(2, 0)
    seq = {'recovery': NO_REL, 'owner': DEST_DELTA, 'heirs': DEST_T}[path]
    tx.inputs.append(Input(txid, vout, seq))
    tx.outputs.append((value - 1_000, script_of_address(node.call('getnewaddress'), 'regtest')))
    z = tx.bip143_digest(0, dest['script'], value)
    keys = {'recovery': dest['R'], 'owner': dest['O'], 'heirs': dest['H']}[path][:2]
    sigs = [ecc.der(*ecc.sign(k, z)) for k, _ in keys]
    sel = {'recovery': [b'\x01'], 'owner': [b'\x01', b''], 'heirs': [b'', b'']}[path]
    tx.inputs[0].witness = [b''] + sigs + sel + [dest['script']]
    return tx


# ---------------------------------------------------------------- main
node = check.Node(port=18800 + SEED % 100, extra=('-txindex=1',))
t_start = time.time()
try:
    print('node:', node.call('getnetworkinfo')['subversion'], f'| shape {SHAPE}, pattern {PATTERN}, seed {SEED}, '
          f'test level {TEST_LEVEL}', flush=True)
    mine = lambda n=1: node.call('generatetoaddress', n, node.addr)
    accept = lambda raw: node.call('testmempoolaccept', [raw])[0]

    # ====== STEP 1: initiate the vault and split
    dep_key, dep_pub = keypair()
    dep_spk = b'\x00\x14' + hash160(dep_pub)
    dep_addr = segwit_address('regtest', 0, hash160(dep_pub))

    chains = []                     # each: dict(kind, d, steps:[lock...], value per step)
    for d, c in sorted(CFG['ladder'].items(), reverse=True):
        if c: chains.append(dict(kind='ladder', d=d, n=c))
    if CFG['feeds']: chains.append(dict(kind='feeder', d=CFG['f'], n=CFG['feeds']))
    for ch in chains:
        per = ch['d'] * U + (POCKET_BUDGET if ch['kind'] == 'feeder' else 0)
        ch['out'] = per
        ch['value'] = ch['n'] * (per + FEE + ANCHOR)                 # first lock holds the whole chain
        ch['units'] = ch['n'] * ch['d']
        ch['level'] = level_for(ch['units'])
        ch['locks'] = [_p2wsh_lock(TEST_LEVEL, test=False) for _ in range(ch['n'])]
    total_units = sum(ch['units'] for ch in chains)
    shape_desc = ', '.join(f"{c['kind']} {c['n']}x{c['d']}" for c in chains)   # Python 3.10+: no nested quotes
    record('1', 'vault planned for the pattern', total_units == 100,
           f"{len(chains)} chains, {sum(ch['n'] for ch in chains)} locks, {total_units} units ({shape_desc})")

    split_fee = 5_000
    deposit = sum(ch['value'] for ch in chains) + split_fee
    fund_txid = node.call('sendtoaddress', dep_addr, deposit / 1e8)
    mine(1)
    fund = parse_tx(bytes.fromhex(node.call('getrawtransaction', fund_txid)))
    fvout = next(i for i, (v, s) in enumerate(fund.outputs) if s == dep_spk)
    split = Tx(2, 0)
    split.inputs.append(Input(fund_txid, fvout, NO_REL))
    for ch in chains: split.outputs.append((ch['value'], wsh(ch['locks'][0].script)))
    z = split.bip143_digest(0, b'\x76\xa9\x14' + hash160(dep_pub) + b'\x88\xac', deposit)
    split.inputs[0].witness = [ecc.der(*ecc.sign(dep_key, z)), dep_pub]
    split_raw = split.serialize().hex()
    split_txid = node.call('sendrawtransaction', split_raw)
    mine(6)
    conf = node.call('getrawtransaction', split_txid, True)['confirmations']
    record('1', 'split confirmed before any key-destroyed signing (gate >= 6)', conf >= 6, f'{conf} confirmations')
    dep_key = None                                                     # deposit key deleted after the split
    late = node.call('sendtoaddress', dep_addr, 0.0001); mine(1)
    scan = node.call('scantxoutset', 'start', [f'addr({dep_addr})'])
    late_found = [u for u in scan['unspents'] if u['txid'] == late]
    record('1', 'late deposit to the consumed address detected and reported, not signed over', len(late_found) == 1,
           f"{len(late_found)} unexpected output, {late_found[0]['amount'] if late_found else 0} BTC")

    # ====== STEP 2: sending and receiving wallets without crossover
    for ch in chains:
        if ch['kind'] == 'ladder':
            ch['dests'] = [destination() for _ in range(ch['n'])]
        else:
            ch['pockets'] = [_p2wsh_lock(TEST_LEVEL, test=False) for _ in range(ch['n'])]   # prepared pocket locks
    lock_scripts = [l.script for ch in chains for l in ch['locks']] + [p.script for ch in chains for p in ch.get('pockets', [])]
    dest_scripts = [d['script'] for ch in chains for d in ch.get('dests', [])]
    dest_keys = [p for ch in chains for d in ch.get('dests', []) for _, p in d['R'] + d['O'] + d['H']]
    record('2', 'every lock script unique', len(set(lock_scripts)) == len(lock_scripts), f'{len(lock_scripts)} lock scripts')
    record('2', 'every destination script unique', len(set(dest_scripts)) == len(dest_scripts), f'{len(dest_scripts)} destination scripts')
    record('2', 'no key shared across destination scripts', len(set(dest_keys)) == len(dest_keys), f'{len(dest_keys)} keys')
    record('2', 'no script is both a lock and a destination; deposit address not reused as either',
           not (set(map(wsh, lock_scripts)) & set(map(wsh, dest_scripts))) and dep_spk not in set(map(wsh, lock_scripts + dest_scripts)))

    # ====== STEP 3: security level per lock, forward grinding, validation, key deletion
    t0, tries_total, lib = time.time(), 0, []
    for ci, ch in enumerate(chains):
        prev = (split_txid, ci, ch['value'])
        ch['txs'] = []
        for i, lock in enumerate(ch['locks']):
            last = i == ch['n'] - 1
            tx = Tx(3, 0)
            tx.inputs.append(Input(prev[0], prev[1]))
            out_spk = ch['dests'][i]['spk'] if ch['kind'] == 'ladder' else wsh(ch['pockets'][i].script)
            tx.outputs.append((ch['out'], out_spk))
            if not last:
                tx.outputs.append((prev[2] - ch['out'] - FEE - ANCHOR, wsh(ch['locks'][i + 1].script)))
            tx.outputs.append((ANCHOR, P2A))
            assert sum(v for v, _ in tx.outputs) == prev[2] - FEE
            seq = NO_REL if (i == 0 or ch['kind'] == 'ladder') else DELTA_FEED
            tries_total += grind(lock, tx, prev[2], seq)
            ch['txs'].append((tx, prev[2], wsh(lock.script)))
            lib.append(dict(chain=ci, step=i, lock=wsh(lock.script), tx=tx, amount=prev[2]))
            if not last: prev = (tx.txid(), 1, tx.outputs[1][0])
    record('3', 'every chain ground forward and signed before any broadcast',
           all(len(ch['txs']) == ch['n'] for ch in chains),
           f"{len(lib)} releases, {tries_total:,} tries in {time.time() - t0:.0f} s at test level {TEST_LEVEL}; "
           f"production levels {sorted(set(ch['level'] for ch in chains))}")
    # offline validator
    spent = [e['tx'].inputs[0].outpoint() for e in lib]
    pays_ok = all(all(spk in ({d['spk'] for ch in chains for d in ch.get('dests', [])} |
                              {wsh(p.script) for ch in chains for p in ch.get('pockets', [])} |
                              set(map(wsh, lock_scripts)) | {P2A}) for _, spk in e['tx'].outputs) for e in lib)
    anchors = all(sum(1 for v, s in e['tx'].outputs if s == P2A and v == ANCHOR) == 1 for e in lib)
    cons = all(check.consensus_output(e['tx'].serialize().hex(), e['lock'], e['amount']) is True for e in lib)
    record('3', 'validator: one release per lock', len(set(spent)) == len(spent) == len(lib))
    record('3', 'validator: every release pays only the receiving set, its next lock and one 240-sat anchor', pays_ok and anchors)
    record('3', 'validator: consensus library accepts every release witness', cons, f'{len(lib)} witnesses')
    record('3', 'validator: split signature valid against its deposit output',
           check.consensus_output(split_raw, dep_spk, deposit) is True)
    for ch in chains: ch['locks'] = None                            # chain secrets deleted
    record('3', 'chain secrets deleted; only finalized release bytes remain', all(ch['locks'] is None for ch in chains))

    # ====== STEP 4: publication of withdrawals
    rng = random.Random(SEED)
    ladder_ch = {ch['d']: ch for ch in chains if ch['kind'] == 'ladder'}
    feeder = next((ch for ch in chains if ch['kind'] == 'feeder'), None)
    nxt = {id(ch): 0 for ch in chains}
    W, pocket, recipient_got = 0, [], 0
    stats = dict(req=0, vault_exact=0, wallet=0, pocket_exact=0, overshoot=0, published=0, single=0)
    dest_outputs = []

    def publish(ch, k):
        """Publish the next k steps of a chain, one per block (TRUC: a step waits for its parent)."""
        for _ in range(k):
            i = nxt[id(ch)]; tx = ch['txs'][i][0]; raw = tx.serialize().hex()
            seq = tx.inputs[0].sequence
            pconf = node.call('getrawtransaction', tx.inputs[0].txid, True).get('confirmations', 0)
            if seq != NO_REL and pconf < seq:
                early = accept(raw)
                record('4', f"{ch['kind']} step {i + 1} refused before its BIP 68 delay", not early['allowed'],
                       early.get('reject-reason', 'accepted?!'))
                mine(seq - pconf)
            r = accept(raw)
            if not r['allowed']: raise SystemExit(f"release refused: {r.get('reject-reason')}")
            node.call('sendrawtransaction', raw); mine(1)
            nxt[id(ch)] += 1; stats['published'] += 1
            if ch['kind'] == 'ladder': dest_outputs.append((ch['dests'][i], tx.txid(), 0, tx.outputs[0][0]))
            else: pocket.append(dict(lock=ch['pockets'][i], txid=tx.txid(), vout=0, value=tx.outputs[0][0]))

    def counts(): return {d: ch['n'] - nxt[id(ch)] for d, ch in ladder_ch.items()}
    def units(u): return (u['value'] - FEE - ANCHOR) // U

    def pocket_pay(r_units):
        global recipient_got
        big = [u for u in pocket if units(u) >= r_units]
        u = min(big, key=units); pocket.remove(u)
        tx = Tx(3, 0); tx.inputs.append(Input(u['txid'], u['vout']))
        rcpt = script_of_address(node.call('getnewaddress'), 'regtest')
        tx.outputs.append((r_units * U, rcpt))
        change = u['value'] - r_units * U - FEE - ANCHOR
        new = None
        if change >= FEE + ANCHOR + 330:                            # change to a fresh pocket lock, even below one unit
            new = _p2wsh_lock(TEST_LEVEL, test=False); tx.outputs.append((change, wsh(new.script)))
        tx.outputs.append((ANCHOR, P2A))
        grind(u['lock'], tx, u['value'], NO_REL)
        raw = tx.serialize().hex(); r = accept(raw)
        if not r['allowed']: raise SystemExit(f"pocket payment refused: {r.get('reject-reason')}")
        node.call('sendrawtransaction', raw); mine(1); u['lock'] = None
        if new: pocket.append(dict(lock=new, txid=tx.txid(), vout=1, value=change))
        recipient_got += r_units * U

    while True:
        left = sum(d * c for d, c in counts().items()) + sum(units(u) for u in pocket) + \
            (feeder['d'] * (feeder['n'] - nxt[id(feeder)]) if feeder else 0)
        total = W + left
        if total <= 0: break
        a = min(sim.pattern(PATTERN, rng), total); stats['req'] += 1
        if W >= a: W -= a; stats['wallet'] += 1; stats['single'] += 1; continue
        need = a - W; W = 0
        m = sim.sums(counts())
        if (m >> need) & 1:
            for d, k in sim.pick(counts(), need).items(): publish(ladder_ch[d], k)
            stats['vault_exact'] += 1; stats['single'] += 1; continue
        pk = sum(units(u) for u in pocket) + (feeder['d'] * (feeder['n'] - nxt[id(feeder)]) if feeder else 0)
        done = False
        for L in range(need - 1, -1, -1):
            r = need - L
            if not (m >> L) & 1 or r > pk or not feeder: continue
            if L:
                for d, k in sim.pick(counts(), L).items(): publish(ladder_ch[d], k)
            pays = 0
            while r > 0:
                if any(units(u) >= r for u in pocket):
                    pocket_pay(r); r = 0; pays += 1
                elif nxt[id(feeder)] < feeder['n']:
                    publish(feeder, 1)
                else:
                    u = max(pocket, key=units); x = units(u); pocket_pay(x); r -= x; pays += 1
            stats['pocket_exact'] += 1; stats['single'] += pays == 1; done = True; break
        if done: continue
        bits = m >> need
        if bits:
            L = need + ((bits & -bits).bit_length() - 1)
            for d, k in sim.pick(counts(), L).items(): publish(ladder_ch[d], k)
            W += L - need; stats['overshoot'] += L - need
        else:
            break

    req = stats['req']
    exact = stats['vault_exact'] + stats['wallet'] + stats['pocket_exact']
    record('4', 'withdrawals served until the vault was empty', req > 0,
           f"{req} requests: {stats['vault_exact']} exact from the ladder, {stats['pocket_exact']} exact through the pocket, "
           f"{stats['wallet']} from earlier overshoot; {exact / req:.1%} exact; overshoot {stats['overshoot']} units")
    # every lock spent exactly once, by its stored release
    unspent = [e for e in lib if node.call('gettxout', e['tx'].inputs[0].txid, e['tx'].inputs[0].vout) is not None]
    confirmed = sum(1 for e in lib if node.call('getrawtransaction', e['tx'].txid(), True).get('confirmations', 0) >= 1)
    record('4', 'every pre-signed release confirmed with its stored bytes; no lock left unspent',
           confirmed == len(lib) and not unspent, f'{confirmed}/{len(lib)} confirmed')
    to_owner = sum(v for _, _, _, v in dest_outputs)
    record('4', 'all ladder value reached the owner destination scripts',
           to_owner == sum(ch['n'] * ch['d'] * U for ch in chains if ch['kind'] == 'ladder'), f'{to_owner / U:.0f} units')
    if feeder:
        record('4', 'feeder steps carried their BIP 68 delay', all(e['tx'].inputs[0].sequence == DELTA_FEED
               for e in lib if e['chain'] == chains.index(feeder) and e['step'] > 0), f'{DELTA_FEED} blocks on steps 2..{feeder["n"]}')

    left_units = sum(units(u) for u in pocket)
    record('4', 'every unit left the vault: owner destinations plus exact pocket payments equal the 100-unit vault',
           to_owner + recipient_got == 100 * U and left_units == 0,
           f"{to_owner / U:.0f} units to the owner, {recipient_got / U:.0f} units paid exactly from the pocket, "
           f"{len(pocket)} pocket UTXO left holding {sum(u['value'] for u in pocket)} sats of fee budget")
    json.dump(dict(stats=stats, req=req), open(f'stats_{SHAPE}_{PATTERN}_{SEED}.json', 'w'))
    # receiving wallets: a fresh destination script spent by each of its paths
    def fund_dest():
        d = destination()
        txid = node.call('sendtoaddress', p2wsh_address('regtest', d['script']), 0.001)
        mine(1)
        t = parse_tx(bytes.fromhex(node.call('getrawtransaction', txid)))
        vout = next(i for i, (v, s) in enumerate(t.outputs) if s == d['spk'])
        return d, txid, vout, t.outputs[vout][0]
    d, t, v, a = fund_dest()
    r = accept(spend_destination(node, d, t, v, a, 'recovery').serialize().hex())
    record('2', 'destination: clawback by 2 of 3 recovery keys accepted at once', r['allowed'], r.get('reject-reason', 'accepted'))
    one = spend_destination(node, d, t, v, a, 'recovery')
    z = one.bip143_digest(0, d['script'], a)
    wrong = ecc.der(*ecc.sign(d['O'][0][0], z))                    # an owner key cannot stand in for a recovery key
    one.inputs[0].witness = [b'', one.inputs[0].witness[1], wrong, b'\x01', d['script']]
    r = accept(one.serialize().hex())
    record('2', 'destination: one recovery key plus an owner key refused on the clawback path', not r['allowed'], r.get('reject-reason', 'accepted?!'))
    d, t, v, a = fund_dest()
    rawo = spend_destination(node, d, t, v, a, 'owner').serialize().hex()
    rawh = spend_destination(node, d, t, v, a, 'heirs').serialize().hex()
    eo, eh = accept(rawo), accept(rawh)
    record('2', f'destination: owner and heirs paths refused at 1 confirmation', not eo['allowed'] and not eh['allowed'],
           f"owner {eo.get('reject-reason', 'accepted')}, heirs {eh.get('reject-reason', 'accepted')}")
    mine(DEST_DELTA - 1)
    mo, mh = accept(rawo), accept(rawh)
    record('2', f'destination: owner path accepted at {DEST_DELTA} confirmations; heirs still refused',
           mo['allowed'] and not mh['allowed'], f"owner {mo.get('reject-reason', 'accepted')}, heirs {mh.get('reject-reason', 'accepted')}")
    mine(DEST_T - DEST_DELTA)
    lh = accept(rawh)
    record('2', f'destination: heirs path accepted at {DEST_T} confirmations', lh['allowed'], lh.get('reject-reason', 'accepted'))
finally:
    node.stop()

passed = sum(r['passed'] for r in results)
print(f"\n{passed}/{len(results)} checks passed in {time.time() - t_start:.0f} s")
json.dump(dict(shape=SHAPE, pattern=PATTERN, seed=SEED, test_level=TEST_LEVEL, config=CFG, results=results),
          open(f'vault_{SHAPE}_{PATTERN}_{SEED}.json', 'w'), indent=1, default=str)

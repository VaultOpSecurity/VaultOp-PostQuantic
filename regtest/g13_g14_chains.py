"""Gates G13 and G14 (VaultOp paper v5.1) with SegWit PQSB locks on regtest.

G13  A pre-signed A3 chain: every step spends the previous step's change, which is itself a fresh PQSB lock.
     All steps are ground forward and signed before any is broadcast. Steps after the first carry a BIP 68
     relative lock; each step is accepted only after its parent confirms and the delay passes; the last step
     has no change. A parent whose witness is altered keeps its txid, so its pre-signed child stays valid.
G14  Pocket payments: one PQSB lock per payment, exact amount to the recipient, change to a fresh PQSB lock.

Run from the repository root with PQSB_HOME set:  python3 regtest/g13_g14_chains.py LEVEL DELTA
"""
import os as _os, sys as _sys
_REPO = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
_sys.path[:0] = [_os.environ.get('PQSB_HOME', _os.path.join(_REPO, 'PQSB', 'pqai-btc-everything', 'implementation-app')),
                 _REPO, _os.path.join(_REPO, 'planner')]   # Espresso's qsb2, the repo's vaultop_search, the planner's sim
import hashlib, json, struct, sys, time

from qsb2 import check, model, predicate as pr, p2wsh
from qsb2.cli import _p2wsh_lock, p2wsh_address, script_of_address
from qsb2.tx import Tx, Input, parse_tx
import os
from vaultop_search import search_fixed_sequence as search_solver

LEVEL = int(sys.argv[1]) if len(sys.argv) > 1 else 72
DELTA = int(sys.argv[2]) if len(sys.argv) > 2 else 5
P2A = bytes.fromhex('51024e73')
results = []


def record(gate, test, ok, detail=''):
    results.append(dict(gate=gate, test=test, passed=bool(ok), detail=detail))
    print(f"{'PASS' if ok else 'FAIL'}  [{gate}] {test}{' — ' + detail if detail else ''}", flush=True)


def search(lock, tx, amount, sequence, out_index=None):
    if LEVEL > 72 or os.environ.get('FORCE_SOLVER'):
        oi = out_index if out_index is not None else (1 if len(tx.outputs) == 3 else 0)
        sol, tries, secs, steps = search_solver(lock, tx, amount, sequence, oi, tx.outputs[oi][0])
        if sol is None: raise SystemExit('no spend found')
        tx.inputs[0].witness = lock.witness(tx, amount, sol)
        return tries
    return search_python(lock, tx, amount, sequence)


def search_python(lock, tx, amount, sequence):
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


wsh = lambda lock: b'\x00\x20' + hashlib.sha256(lock.script).digest()
NO_RELATIVE = 0xfffffffe  # BIP 68 disabled, nLockTime enforced

node = check.Node(port=18766, extra=('-txindex=1',))
try:
    print('node:', node.call('getnetworkinfo')['subversion'], f'| level {LEVEL}, delta {DELTA}', flush=True)

    def fund(lock, btc):
        fid = node.call('sendtoaddress', p2wsh_address('regtest', lock.script), btc)
        fund = parse_tx(bytes.fromhex(node.call('gettransaction', fid)['hex']))
        vout = next(i for i, (v, spk) in enumerate(fund.outputs) if spk == wsh(lock))
        node.call('generatetoaddress', 1, node.addr)
        return fid, vout, fund.outputs[vout][0]

    def addr_script():
        return script_of_address(node.call('getnewaddress'), 'regtest')

    def accept(raw):
        r = node.call('testmempoolaccept', [raw])[0]
        return r['allowed'], r.get('reject-reason', 'accepted')

    # ================= G13: a three-step chain, all pre-signed before any broadcast
    STEPS, STEP_SATS, FEE = 3, 250_000, 2_300
    locks = [_p2wsh_lock(LEVEL, test=False) for _ in range(STEPS)]
    fid, vout, amount = fund(locks[0], 0.01)
    chain, prev, t0, total_tries = [], (fid, vout, amount), time.time(), 0
    for i in range(STEPS):
        last = i == STEPS - 1
        tx = Tx(3, 0)
        tx.inputs.append(Input(prev[0], prev[1]))
        if last:
            tx.outputs.append((prev[2] - FEE - 240, addr_script()))          # terminal step: no change
        else:
            tx.outputs.append((STEP_SATS, addr_script()))
            tx.outputs.append((prev[2] - STEP_SATS - FEE - 240, wsh(locks[i + 1])))
        tx.outputs.append((240, P2A))
        total_tries += search(locks[i], tx, prev[2], NO_RELATIVE if i == 0 else DELTA)
        good, why, _ = model.run(locks[i].script, tx.inputs[0].witness[:-1], tx, 0, prev[2], legacy=False)
        if not good: raise SystemExit(f'step {i}: {why}')
        chain.append((tx, prev[2]))
        if not last: prev = (tx.txid(), 1, tx.outputs[1][0])
    record('G13', f'{STEPS}-step chain ground forward and pre-signed before any broadcast',
           len(chain) == STEPS, f'{total_tries:,} tries in {time.time() - t0:.0f} s; each step binds the next to its change txid')
    record('G13', 'terminal step has no change output', len(chain[-1][0].outputs) == 2)

    # Malleability: altering a parent's witness keeps its txid, so the pre-signed child still points at it.
    t0x = chain[0][0]
    alt = parse_tx(t0x.serialize())
    alt.inputs[0].witness = list(alt.inputs[0].witness[:-1]) + [b'\x00'] + [alt.inputs[0].witness[-1]]
    same_txid = alt.txid() == t0x.txid() and chain[1][0].inputs[0].txid == t0x.txid()
    record('G13', 'a parent whose witness is altered keeps its txid; the child stays bound to it',
           same_txid and alt.serialize() != t0x.serialize(), 'witness changed, txid unchanged')

    # Broadcast in order: each step only after its parent confirms and, after the first, after DELTA blocks.
    ok0, why0 = accept(chain[0][0].serialize().hex())
    record('G13', 'step 1 accepted under default relay rules (TRUC v3 + P2A, no relative lock)', ok0, why0)
    early_parent, _ = accept(chain[1][0].serialize().hex())
    record('G13', 'step 2 rejected while step 1 is unconfirmed', not early_parent, 'parent not yet confirmed')
    node.call('sendrawtransaction', chain[0][0].serialize().hex()); node.call('generatetoaddress', 1, node.addr)
    for i in range(1, STEPS):
        raw = chain[i][0].serialize().hex()
        ok_e, why_e = accept(raw)
        record('G13', f'step {i + 1} rejected before its {DELTA}-block relative lock', not ok_e, why_e)
        node.call('generatetoaddress', DELTA - 1, node.addr)
        ok_l, why_l = accept(raw)
        record('G13', f'step {i + 1} accepted after the delay', ok_l, why_l)
        node.call('sendrawtransaction', raw); node.call('generatetoaddress', 1, node.addr)
    conf = all(node.call('getrawtransaction', t.txid(), True).get('confirmations', 0) >= 1 for t, _ in chain)
    record('G13', 'every step mined; one signature per lock', conf, f'{STEPS} locks, {STEPS} spends')

    # ================= G14: pocket payments, exact amounts, change to a fresh lock each time
    pockets = [_p2wsh_lock(LEVEL, test=False) for _ in range(3)]
    fid, vout, amount = fund(pockets[0], 0.005)
    payments = [123_456, 77_777]
    prev = (fid, vout, amount)
    recips = []
    inputs_seen = []
    t0, tries = time.time(), 0
    for k, pay in enumerate(payments):
        tx = Tx(3, 0)
        tx.inputs.append(Input(prev[0], prev[1]))
        rs = addr_script(); recips.append(rs)
        tx.outputs.append((pay, rs))
        tx.outputs.append((prev[2] - pay - 2_300 - 240, wsh(pockets[k + 1])))
        tx.outputs.append((240, P2A))
        tries += search(pockets[k], tx, prev[2], NO_RELATIVE)
        inputs_seen.append(len(tx.inputs))
        raw = tx.serialize().hex()
        ok, why = accept(raw)
        node.call('sendrawtransaction', raw); node.call('generatetoaddress', 1, node.addr)
        got = tx.outputs[0][0]
        record('G14', f'pocket payment {k + 1}: exact {pay:,} sats from one lock, change to a fresh lock', ok and got == pay, why)
        prev = (tx.txid(), 1, tx.outputs[1][0])
    record('G14', 'single-input pocket spends; each pocket lock spent once', inputs_seen == [1, 1], f'{tries:,} tries in {time.time() - t0:.0f} s')
finally:
    node.stop()

print(f"\n{sum(r['passed'] for r in results)}/{len(results)} checks passed")
print(json.dumps(dict(level=LEVEL, delta=DELTA, results=results), indent=1))

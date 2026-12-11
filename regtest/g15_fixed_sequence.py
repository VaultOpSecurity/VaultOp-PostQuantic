"""Gate G15 experiment (VaultOp paper v5.1): a SegWit PQSB spend whose nSequence is FIXED to a BIP 68
relative lock of DELTA blocks, in a TRUC version 3 transaction with a P2A anchor. The search varies only
nLockTime (timestamps in the past), instead of Espresso's search, which also varies nSequence with the
BIP 68 disable bit set. Run from the repository root with PQSB_HOME set (setup.sh prints it).

    python3 regtest/g15_fixed_sequence.py LEVEL DELTA
"""
import os as _os, sys as _sys
_REPO = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
_sys.path[:0] = [_os.environ.get('PQSB_HOME', _os.path.join(_REPO, 'PQSB', 'pqai-btc-everything', 'implementation-app')),
                 _REPO, _os.path.join(_REPO, 'planner')]   # Espresso's qsb2, the repo's vaultop_search, the planner's sim
import hashlib, math, struct, sys, time

from qsb2 import check, model, predicate as pr, p2wsh
from vaultop_search import search_fixed_sequence as search_solver
from qsb2.cli import _p2wsh_lock, p2wsh_address, script_of_address, _yes
from qsb2.tx import Tx, Input, parse_tx

LEVEL = int(sys.argv[1]) if len(sys.argv) > 1 else 64
DELTA = int(sys.argv[2]) if len(sys.argv) > 2 else 10
P2A = bytes.fromhex('51024e73')
results = []


def record(gate, test, ok, detail=''):
    results.append(dict(gate=gate, test=test, pass_=bool(ok), detail=detail))
    print(f"{'PASS' if ok else 'FAIL'}  [{gate}] {test}{' — ' + detail if detail else ''}")


def search_fixed_sequence(lock, tx, amount, sequence, lt_start=500_000_000, lt_count=1 << 29):
    """Espresso's Python search (p2wsh.Lock.search) with the sequence number held fixed: only nLockTime varies."""
    tries = 0
    first = min(range(lock.h), key=lambda i: lock.D[i])
    n, prefixes = pr.near_keys(lock._table()[1], pr.bounds(lock.D[first])[1])
    shift = 256 - 8 * n
    sha, pack, from_bytes, N = hashlib.sha256, struct.Struct('<II').pack, int.from_bytes, p2wsh.N
    tx.inputs[0].sequence = sequence
    h1, h0 = (sha(tx.bip143_preimage(0, lock.script[lock.codes[k]:], amount)[:-8]) for k in (first, first + 1))
    for lt in range(lt_start, lt_start + lt_count):
        tries += 1
        end = pack(lt, 1)
        x = h1.copy(); x.update(end); y = h0.copy(); y.update(end)
        z1 = from_bytes(sha(x.digest()).digest(), 'big'); z0 = from_bytes(sha(y.digest()).digest(), 'big')
        if (z1 - z0) % N >> shift in prefixes:
            tx.locktime = lt
            sol = lock.try_tx(tx, amount)
            if sol and lock.items_ok(tx, amount, sol):
                return sol, tries
    return None, tries


lock = _p2wsh_lock(LEVEL, test=False)
print(f'lock: level {LEVEL}, {lock.n} commitments, lengths {list(lock.D)}, {len(lock.script):,} bytes, {lock.ops()} ops')
node = check.Node()
try:
    print('node:', node.call('getnetworkinfo')['subversion'])
    addr = p2wsh_address('regtest', lock.script)
    fid = node.call('sendtoaddress', addr, 0.001)
    fund_hex = node.call('gettransaction', fid)['hex']
    fund = parse_tx(bytes.fromhex(fund_hex))
    vout = next(i for i, (v, spk) in enumerate(fund.outputs) if spk == b'\x00\x20' + hashlib.sha256(lock.script).digest())
    node.call('generatetoaddress', 1, node.addr)
    amount = fund.outputs[vout][0]

    tx = Tx(3, 0)  # TRUC
    tx.inputs.append(Input(fid, vout))
    fee = 2_200
    tx.outputs.append((amount - fee - 240, script_of_address(node.call('getnewaddress'), 'regtest')))
    tx.outputs.append((240, P2A))
    t0 = time.time()
    if LEVEL <= 72 and not __import__('os').environ.get('FORCE_SOLVER'):
        sol, tries = search_fixed_sequence(lock, tx, amount, DELTA); steps = 0
        secs = time.time() - t0
        how = 'Python, only nLockTime varied'
    else:
        sol, tries, secs, steps = search_solver(lock, tx, amount, DELTA, 0, amount - fee - 240)
        how = f'solver, nLockTime over past timestamps, fee moved by {steps} sat'
    record('G15', f'search finds a spend with nSequence fixed to a {DELTA}-block BIP 68 lock ({how})',
           sol is not None, f'{tries:,} tries in {secs:.1f} s')
    if sol is None:
        raise SystemExit('no solution within the nLockTime range')
    tx.inputs[0].witness = lock.witness(tx, amount, sol)
    raw = tx.serialize().hex()
    seq_ok = tx.inputs[0].sequence == DELTA and not (tx.inputs[0].sequence >> 31)
    record('G15', 'nSequence carries the relative lock (disable bit clear)', seq_ok, f'sequence {tx.inputs[0].sequence}, locktime {tx.locktime}')
    good, why, _ = model.run(lock.script, tx.inputs[0].witness[:-1], tx, 0, amount, legacy=False)
    cons = check.consensus(raw, fund_hex, vout)
    record('G1', 'consensus library accepts the PQSB witness', good and cons is True, f'model: {why}; consensus: {_yes(cons)}; vsize {tx.vsize():,}')
    early = node.call('testmempoolaccept', [raw])[0]
    record('G15', f'rejected before {DELTA} blocks', not early['allowed'], early.get('reject-reason', 'accepted?!'))
    node.call('generatetoaddress', DELTA - 1, node.addr)
    later = node.call('testmempoolaccept', [raw])[0]
    record('G15', f'accepted after {DELTA} blocks under default relay rules (TRUC v3 + P2A)', later['allowed'], later.get('reject-reason', 'accepted'))
    node.call('sendrawtransaction', raw)
    node.call('generatetoaddress', 1, node.addr)
    conf = node.call('getrawtransaction', tx.txid(), True, node.call('getbestblockhash')).get('confirmations', 0)
    record('G15', 'mined', conf == 1)
finally:
    node.stop()

print(f"\n{sum(r['pass_'] for r in results)}/{len(results)} checks passed")
import json
print(json.dumps(dict(level=LEVEL, delta=DELTA, results=results), indent=1))

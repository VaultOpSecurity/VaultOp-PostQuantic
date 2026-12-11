"""Crash the trial kit at every state save (before and after the write), resume it, and check that nothing is
lost and no one-time lock is ever signed twice. Runs against the local mempool.space stand-in."""
import json, os, re, signal, subprocess, sys, time, urllib.request, collections

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.join(HERE, '..', 'vault_public.py')
SHIM = os.path.join(HERE, 'esplora_shim.py')
PORT = int(os.environ.get('HARNESS_PORT', 18951))
ENV = dict(os.environ, BITCOIN_BIN=os.environ['BITCOIN_BIN'],
           PQSB_HOME=os.environ.get('HARNESS_PQSB', os.environ.get('PQSB_HOME', '')),
           ESPLORA_URL=f'http://127.0.0.1:{PORT}', POLL_SECONDS='1', SHIM_NODE_PORT=str(PORT + 100))
BASE = os.path.join(os.environ.get('HARNESS_DIR', '/tmp/vaultop_crash'), 'cases') + os.environ.get('HARNESS_TAG', '')
EXPECTED = None
WITHDRAWALS = [20_700, 9_660, 24_840, 'close']        # U = 1,380 sats for the 123,457-sat shim deposit

def returned(addr):
    u = json.loads(urllib.request.urlopen(f'http://127.0.0.1:{PORT}/address/{addr}/utxo').read())
    return sum(x['value'] for x in u)

def case(label, crash):
    d = os.path.join(BASE, label); subprocess.run(['rm', '-rf', d]); os.makedirs(d)
    sl = os.path.join(d, 'sigs.log'); st = os.path.join(d, 't')
    for attempt in range(8):                                    # the last case's node may still be releasing its port
        shim = subprocess.Popen([sys.executable, SHIM, str(PORT), st], env=ENV, stdout=subprocess.PIPE, text=True)
        line = shim.stdout.readline().split()
        if len(line) > 1: ret = line[1]; break
        shim.kill(); shim.wait(); time.sleep(5)
    else: raise RuntimeError('test node did not start')
    env = dict(ENV, VAULT_TEST_SIGLOG=sl, VAULT_TEST_SAVECOUNT=os.path.join(d, 'saves'))
    try:
        subprocess.run([sys.executable, KIT, '--dir', st, 'plan', '--network', 'regtest-esplora', '--return', ret,
                        '--level', os.environ.get('HARNESS_LEVEL', '64'), '--feerate', '3', '--i-accept-the-risk', '--skip-rehearsal'],
                       env=env, check=True, capture_output=True)
        runs, codes = 0, []
        crashed = [bool(crash)]
        def go(args):                                           # one command; after a crash, resume with run
            e = dict(env, VAULT_TEST_CRASH_SAVE=crash) if crashed[0] else env
            p = subprocess.run([sys.executable, KIT, '--dir', st] + args, env=e, stdout=out, stderr=out)
            codes.append(p.returncode)
            if p.returncode == 9: crashed[0] = False
            k = 0
            while p.returncode != 0 and k < 4:
                p = subprocess.run([sys.executable, KIT, '--dir', st, 'run'], env=env, stdout=out, stderr=out)
                codes.append(p.returncode); k += 1
            return p.returncode
        def asked():
            o = subprocess.run([sys.executable, KIT, '--dir', st, 'status'], env=env, capture_output=True, text=True).stdout
            return int(re.search(r'withdrawals asked: (\d+)', o).group(1))
        with open(os.path.join(d, 'out.log'), 'w') as out:
            go(['run'])
            for i, w in enumerate(WITHDRAWALS):
                go(['close'] if w == 'close' else ['withdraw', str(w)])
                if asked() < i + 1: go(['close'] if w == 'close' else ['withdraw', str(w)])   # crash before it was recorded
        log = open(os.path.join(st, 'trial.log')).read()
        sigs = collections.Counter(l.split()[0] for l in open(sl)) if os.path.exists(sl) else {}
        full = collections.defaultdict(set)
        for l in open(sl) if os.path.exists(sl) else []:
            f = l.split(); full[f[0]].add(f[2] if len(f) > 2 else f[1])
        twice = [k for k, v in full.items() if len(v) > 1]     # two DIFFERENT signed transactions for one lock
        got = returned(ret)
        rc = os.path.join(st, 'regtest-esplora-receipt.json')
        names = sorted(re.sub(r'pocket-sweep-.*', 'pocket-sweep', k) for k in json.load(open(rc))['txs']) if os.path.exists(rc) else []
        same = names == EXPECTED if EXPECTED else None
        return dict(case=label, codes=codes, done='DONE' in log, loss='LOSS' in log, returned=got,
                    signatures=sum(sigs.values()), signed_twice=len(twice), same_txs_as_clean_run=same, n_txs=len(names),
                    _names=names)
    finally:
        shim.send_signal(signal.SIGINT)
        try: shim.wait(20)
        except subprocess.TimeoutExpired: shim.kill()
        subprocess.run(['pkill', '-f', f'rpcport={PORT + 100} '])     # the test node of this shard, if the shim left it
        
        time.sleep(2)

if __name__ == '__main__':
    os.makedirs(BASE, exist_ok=True)
    res = open(os.path.join(os.environ.get('HARNESS_DIR', '/tmp/vaultop_crash'), 'results') + os.environ.get('HARNESS_TAG', '') + '.jsonl', 'a')
    start = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    base = case('baseline', None); EXPECTED = base['_names']; print(base, flush=True)
    res.write(json.dumps(base) + '\n'); res.flush()
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    if not n:                                                   # count the saves of a clean run
        n = sum(1 for _ in open(os.path.join(BASE, 'baseline', 'saves')))
        print('saves in a clean run (plan + run):', n, flush=True)
    step = int(os.environ.get('HARNESS_STEP', 1))
    todo = [c for c in os.environ.get('HARNESS_CASES', '').split(',') if c] or \
           [f'{k}-{m}' for k in range(start, n + 1, step) for m in ('before', 'after')]
    for c in todo:                                              # HARNESS_CASES: resume a list of cases, e.g. 8-after,49-before
        k, mode = c.split('-')
        r = case(c, f'{k}:{mode}'); print(r, flush=True); res.write(json.dumps(r) + '\n'); res.flush()

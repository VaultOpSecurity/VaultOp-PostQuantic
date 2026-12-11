"""Crash the trial kit at every state save (before and after the write), resume it, and check that nothing is
lost and no one-time lock is ever signed twice. Runs against the local mempool.space stand-in."""
import json, os, re, signal, subprocess, sys, time, urllib.request, collections

KIT = '/home/claude/mainnet_kit/vault_public.py'
SHIM = '/home/claude/mainnet_kit/tests/esplora_shim.py'
PORT = int(os.environ.get('HARNESS_PORT', 18951))
ENV = dict(os.environ, BITCOIN_BIN='/home/claude/build/bitcoin/build/bin',
           PQSB_HOME='/home/claude/build/PQSB/pqai-btc-everything/implementation-app',
           ESPLORA_URL=f'http://127.0.0.1:{PORT}', POLL_SECONDS='1', SHIM_NODE_PORT=str(PORT + 100))
BASE = '/home/claude/crashtest/cases' + os.environ.get('HARNESS_TAG', '')
EXPECTED = None

def returned(addr):
    u = json.loads(urllib.request.urlopen(f'http://127.0.0.1:{PORT}/address/{addr}/utxo').read())
    return sum(x['value'] for x in u)

def case(label, crash):
    d = os.path.join(BASE, label); subprocess.run(['rm', '-rf', d]); os.makedirs(d)
    sl = os.path.join(d, 'sigs.log'); st = os.path.join(d, 't')
    shim = subprocess.Popen([sys.executable, SHIM, str(PORT), st], env=ENV, stdout=subprocess.PIPE, text=True)
    ret = shim.stdout.readline().split()[1]
    env = dict(ENV, VAULT_TEST_SIGLOG=sl, VAULT_TEST_SAVECOUNT=os.path.join(d, 'saves'))
    try:
        subprocess.run([sys.executable, KIT, '--dir', st, 'plan', '--network', 'regtest-esplora', '--return', ret,
                        '--level', '64', '--feerate', '3', '--i-accept-the-risk', '--skip-rehearsal'],
                       env=env, check=True, capture_output=True)
        runs, codes = 0, []
        e = dict(env, VAULT_TEST_CRASH_SAVE=crash) if crash else env
        with open(os.path.join(d, 'out.log'), 'w') as out:
            while runs < 4:
                p = subprocess.run([sys.executable, KIT, '--dir', st, 'run'], env=e, stdout=out, stderr=out)
                codes.append(p.returncode); runs += 1; e = env
                if p.returncode == 0: break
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
        
        time.sleep(2)

if __name__ == '__main__':
    os.makedirs(BASE, exist_ok=True)
    res = open('/home/claude/crashtest/results' + os.environ.get('HARNESS_TAG', '') + '.jsonl', 'a')
    start = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    base = case('baseline', None); EXPECTED = base['_names']; print(base, flush=True)
    res.write(json.dumps(base) + '\n'); res.flush()
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    if not n:                                                   # count the saves of a clean run
        n = sum(1 for _ in open(os.path.join(BASE, 'baseline', 'saves')))
        print('saves in a clean run (plan + run):', n, flush=True)
    step = int(os.environ.get('HARNESS_STEP', 1))
    for k in range(start, n + 1, step):
        for mode in ('before', 'after'):
            r = case(f'{k}-{mode}', f'{k}:{mode}'); print(r, flush=True); res.write(json.dumps(r) + '\n'); res.flush()

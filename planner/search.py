import os as _os, sys as _sys
_REPO = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
_sys.path[:0] = [_os.environ.get('PQSB_HOME', _os.path.join(_REPO, 'PQSB', 'pqai-btc-everything', 'implementation-app')),
                 _REPO, _os.path.join(_REPO, 'planner')]   # Espresso's qsb2, the repo's vaultop_search, the planner's sim
import sys, random, time, json
from sim import evaluate, PATTERNS
pat = sys.argv[1]; budget = float(sys.argv[2])
rng = random.Random(7); t0 = time.time(); best = []
while time.time() - t0 < budget:
    F = rng.choice([0, 5, 10, 15, 20, 30]); f = rng.choice([5, 10]) if F else 5
    if F and F % f: continue
    L = 100 - F
    c20 = rng.randint(0, L // 20); c10 = rng.randint(0, (L - 20*c20) // 10)
    rem = L - 20*c20 - 10*c10; c5 = rng.randint(0, rem // 5); rem -= 5*c5
    c2 = rng.randint(0, rem // 2); c1 = rem - 2*c2
    cfg = {'ladder': {20: c20, 10: c10, 5: c5, 2: c2, 1: c1}, 'f': f, 'feeds': F // f if F else 0}
    r = evaluate(cfg, pat, 40, seed=3)
    locks = c20 + c10 + c5 + c2 + c1 + cfg['feeds']
    if r['ladder'] >= 0.89:
        best.append((locks, -r['exact'], cfg, r))
best.sort(key=lambda x: (x[0], x[1]))
out = []
for locks, _, cfg, _ in best[:15]:
    r = evaluate(cfg, pat, 400, seed=11)
    if r['ladder'] >= 0.89: out.append(dict(locks=locks, cfg=cfg, r=r))
json.dump(out[:5], open(f'best_{pat}.json', 'w'), indent=1)
print(pat, len(best), json.dumps(out[:2]))

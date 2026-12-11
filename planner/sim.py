"""Ladder + feeder sizing. Vault V BTC (integer units). Ladder = key-destroyed chains, one chain per
denomination d with c_d steps of size d (uniform steps, so a chain releases any count of its next steps).
Feeder = one key-destroyed chain of steps of size f into fresh pocket locks (one UTXO per feed).
Pocket pays one UTXO per payment, change to a fresh lock."""
import random, math, itertools, sys, json
POLICY='big'; BIGMIN=5

def pattern(name, rng):
    if name == 'uniform': return rng.randint(1, 30)
    if name == 'small': return rng.randint(1, 5)
    if name == 'large': return rng.randint(20, 50)
    if name == 'lognormal': return max(1, round(rng.lognormvariate(math.log(6), 0.9)))
    if name == 'bimodal': return rng.randint(1, 5) if rng.random() < 0.8 else rng.randint(20, 50)
PATTERNS = ['uniform', 'small', 'large', 'lognormal', 'bimodal']

def sums(counts):
    m = 1
    for d, c in counts.items():
        for _ in range(c): m |= m << d
    return m

def pick(counts, target):
    # greedy reconstruction via DP over items: build list of items, standard subset-sum backtrack
    items = [d for d, c in sorted(counts.items(), reverse=True) for _ in range(c)]
    reach = [1]
    for d in items: reach.append(reach[-1] | (reach[-1] << d))
    if not (reach[-1] >> target) & 1: return None
    used, t = {}, target
    for i in range(len(items) - 1, -1, -1):
        d = items[i]
        if (reach[i] >> t) & 1: continue
        used[d] = used.get(d, 0) + 1; t -= d
    return used

def run(cfg, pat, rng, V=100):
    counts = dict(cfg['ladder']); f = cfg['f']; feeds = cfg['feeds']
    W = 0; pocket = []; st = dict(req=0, ladder_exact=0, exact=0, single=0, txs=0, excess=0, peak=0, wallet=0)
    while True:
        total = W + sum(d*c for d, c in counts.items()) + sum(pocket) + f*feeds
        if total <= 0: break
        a = min(pattern(pat, rng), total); st['req'] += 1
        if W >= a: W -= a; st['wallet'] += 1; st['ladder_exact'] += 1; st['exact'] += 1; st['single'] += 1; continue
        need = a - W; W = 0
        m = sums(counts)
        if (m >> need) & 1:
            u = pick(counts, need)
            for d, k in u.items(): counts[d] -= k
            st['txs'] += sum(u.values()); st['ladder_exact'] += 1; st['exact'] += 1; st['single'] += 1; continue
        pk = sum(pocket) + f*feeds
        done = False
        cand = []
        if POLICY == 'big':  # coarse part from large steps only, keep small steps for later exact fills
            g = need; u0 = {}
            for d in sorted(counts, reverse=True):
                if d < BIGMIN: continue
                k = min(counts[d], g // d); u0[d] = k; g -= k * d
            cand = [(need - g, u0)]
        else:
            cand = [(L, None) for L in range(need - 1, -1, -1) if (m >> L) & 1]
        for L, u in cand:
            r = need - L
            if r > pk: continue
            u = u if u is not None else (pick(counts, L) if L else {})
            for d, k in u.items(): counts[d] -= k
            st['txs'] += sum(u.values())
            pays = 0; one = True
            while r > 0:
                big = [x for x in pocket if x >= r]
                if big:
                    x = min(big); pocket.remove(x); pocket.append(x - r) if x - r else None; r = 0; pays += 1
                elif feeds and (not pocket or max(pocket) < r):
                    pocket.append(f); feeds -= 1; st['txs'] += 1
                else:
                    x = max(pocket); pocket.remove(x); r -= x; pays += 1; one = False
                st['peak'] = max(st['peak'], sum(pocket))
            st['txs'] += pays; st['exact'] += 1; st['single'] += one and pays == 1
            done = True; break
        if done: continue
        # overshoot: smallest ladder sum >= need
        bits = m >> need; k = (bits & -bits).bit_length() - 1 if bits else None
        if k is not None:
            L = need + k; u = pick(counts, L)
            for d, kk in u.items(): counts[d] -= kk
            st['txs'] += sum(u.values()); W += L - need; st['excess'] += L - need
        else:  # ladder empty: take everything remaining from pocket/feeder
            while feeds: pocket.append(f); feeds -= 1; st['txs'] += 1
            W += sum(pocket) - need if sum(pocket) >= need else 0; pocket = []
    return st

def evaluate(cfg, pat, n=300, seed=1):
    rng = random.Random(seed); agg = dict(req=0, ladder_exact=0, exact=0, single=0, txs=0, excess=0, peak=0, wallet=0)
    for _ in range(n):
        s = run(cfg, pat, rng)
        for k in agg: agg[k] = max(agg[k], s[k]) if k == 'peak' else agg[k] + s[k]
    r = agg['req']
    # vault / vault_total exclude withdrawals paid from earlier overshoot already in the owner's wallet (paper §3)
    return dict(vault=(agg['ladder_exact']-agg['wallet'])/r, vault_total=(agg['exact']-agg['wallet'])/r,
                ladder=agg['ladder_exact']/r, exact=agg['exact']/r, single=agg['single']/r,
                tx_per_req=agg['txs']/r, excess=agg['excess']/n, peak=agg['peak'])

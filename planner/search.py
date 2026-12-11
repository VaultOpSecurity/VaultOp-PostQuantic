"""Planner search (paper v7.7, Section 3), exhaustive over ladders of 20/10/5/2/1-unit chains in a 100-unit vault.

Stage 1, ladder only: keep ladders that release at least VAULT_MIN of withdrawals exactly from the vault itself
(not from earlier overshoot already in the owner's wallet) with lifetime overshoot under OVER_MAX units; pick the
fewest locks, then the highest exact share.
Stage 2, only if stage 1 finds none: ladder plus feeder (feeder share F, step f); keep configurations that pay at
least TOTAL_MIN exactly (ladder plus pocket, again excluding earlier overshoot) with overshoot under OVER_MAX; pick the
fewest locks (ladder steps plus feeder steps), then the highest exact share.
Fallback, only if stage 2 also finds none: the feeder configuration with the highest exact share, then fewest locks.
Screening uses 40 vaults (seed 3) with a small margin; finalists are re-evaluated on 400 vaults (seed 11).
Usage: python3 planner/search.py PATTERN [MIN_STEP]   (MIN_STEP: smallest step allowed, e.g. 5 when a fee floor rules out 1 and 2)
"""
import sys, json
from sim import evaluate
VAULT_MIN, TOTAL_MIN, OVER_MAX, V = 0.89, 0.95, 5.0, 100
pat = sys.argv[1]
MIN_STEP = int(sys.argv[2]) if len(sys.argv) > 2 else 1
DS = tuple(d for d in (20, 10, 5, 2, 1) if d >= MIN_STEP)

def ladders(L, i=0):
    """Every ladder of DS-unit chains holding exactly L units."""
    d = DS[i]
    if i == len(DS) - 1:
        if L % d == 0: yield {d: L // d}
        return
    for c in range(L // d + 1):
        for rest in ladders(L - c*d, i + 1):
            yield {d: c, **rest}

def locks(cfg): return sum(cfg['ladder'].values()) + cfg['feeds']

def stage(cands, key, minimum):
    screened = []
    for cfg in cands:
        r = evaluate(cfg, pat, 40, seed=3)
        if r[key] >= minimum - 0.03 and r['excess'] < OVER_MAX * 1.3:
            screened.append((locks(cfg), -r[key], cfg))
    screened.sort(key=lambda x: (x[0], x[1]))
    for _, _, cfg in screened[:60]:
        r = evaluate(cfg, pat, 400, seed=11)
        if r[key] >= minimum and r['excess'] < OVER_MAX:
            return cfg, r
    return None, None

ladder_only = [dict(ladder=l, f=0, feeds=0) for l in ladders(V)]
cfg, r = stage(ladder_only, 'vault', VAULT_MIN); shape = 'ladder only'
if cfg is None:
    feeders = [dict(ladder=l, f=f, feeds=F // f) for F in (10, 20, 30, 40) for f in (5, 10) if F % f == 0
               for l in ladders(V - F)]
    cfg, r = stage(feeders, 'vault_total', TOTAL_MIN); shape = 'ladder plus feeder'
    if cfg is None:
        best = max(feeders, key=lambda c: (evaluate(c, pat, 40, seed=3)['vault_total'], -locks(c)))
        cfg, r = best, evaluate(best, pat, 400, seed=11); shape = 'ladder plus feeder (fallback: no configuration met the targets)'
out = dict(pattern=pat, min_step=MIN_STEP, shape=shape, locks=locks(cfg), config=cfg, result=r)
json.dump(out, open(f'best_{pat}_min{MIN_STEP}.json', 'w'), indent=1, default=str)
print(json.dumps(out, default=str))

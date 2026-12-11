"""VaultOp's PQSB SegWit search with nSequence FIXED (BIP 68 relative lock) and a one-satoshi fee step as the outer
nonce, on Espresso's solver (GPU build when present, else CPU). Mirrors qsb2.solver.search, which varies nSequence
with the BIP 68 disable bit set instead."""
import math
from qsb2 import solver as sv

PAST_TIMESTAMPS = (500_000_000, 1_280_000_000)  # nLockTime values safely in the past (before late Nov 2026)


def search_fixed_sequence(lock, tx, amount, sequence, out_index, base_out, max_steps=8192, log=print):
    """Holds tx.inputs[0].sequence = `sequence`; varies nLockTime over past timestamps and, as the outer nonce,
    lowers tx.outputs[out_index] one satoshi at a time from `base_out`. Returns (solution, tries, seconds, fee_steps)."""
    path = sv.default_solver()
    if not path:
        raise SystemExit('no solver build: run solver/build.sh')
    cpu = sv.is_cpu(path)
    lt_start, lt_count = PAST_TIMESTAMPS
    expected = lock.owner_tries()
    group = 1 if cpu else max(1, min(sv.JOBS_A_RUN, math.ceil(4 * expected / lt_count)))
    batch = sv.launch_tries(expected, path, sv.CPU_FULL_BATCH if cpu else sv.FULL_LOAD_BATCH)
    args = ['--max-hits', 1] + ([] if cpu else ['--batch', batch])
    tx.inputs[0].sequence = sequence
    spk = tx.outputs[out_index][1]
    tries = seconds = 0
    first = 0
    while first < max_steps:
        jobs = []
        for k in range(first, first + group):
            tx.outputs[out_index] = (base_out - k, spk)
            jobs.append(sv.job(lock, tx, amount, lt_start, lt_count))
        lines = sv._run(path, jobs, args, cpu_batch=batch)
        for line in lines:
            if line and line[0] == 'DONE':
                d = dict(w.split('=') for w in line[1:]); tries += int(d['searched']); seconds += float(d['seconds'])
        j = 0
        for line in lines:
            if line and line[0] == 'JOB':
                j = int(line[1])
            elif line and line[0] == 'HIT':
                lt = int(dict(w.split('=') for w in line[1:])['b'])
                tx.outputs[out_index] = (base_out - (first + j), spk)
                tx.locktime = lt
                sol = lock.try_tx(tx, amount)
                if sol and lock.items_ok(tx, amount, sol):
                    return sol, tries, seconds, first + j
        if log: log(f'  fee steps {first}..{first + group - 1}: {tries:,} tries in {seconds:,.0f} s, no spend yet')
        first += group
    return None, tries, seconds, first

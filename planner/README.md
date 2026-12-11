# Planner

The planner behind Table 2 of the paper: for an owner's withdrawal pattern, it picks the ladder (and, if needed, a feeder and pocket) with the fewest locks that still pays most withdrawals exactly.

- `sim.py`: the simulator. It runs a 100-unit vault through random withdrawals of a pattern (`uniform`, `small`, `large`, `lognormal`, `bimodal`) and counts exact payments, overshoot and pocket peak. Withdrawals paid from earlier overshoot already in the owner's wallet do not count as exact.
- `search.py PATTERN [MIN_STEP]`: exhaustive search over ladders of 20, 10, 5, 2 and 1-unit chains. MIN_STEP is the smallest step allowed (for example 5, when a fee floor rules out 1 and 2-unit locks). It writes `best_PATTERN_minMIN_STEP.json` and prints the result.

```
python3 planner/search.py large 1     # ladder only: 13 locks, 93.9% exact
python3 planner/search.py large 5     # ladder plus feeder: 7 locks, 100% exact
```

Each of the 10 rows of Table 2 is one run: the five patterns with MIN_STEP 1 and 5.

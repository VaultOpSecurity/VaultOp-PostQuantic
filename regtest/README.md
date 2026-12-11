# Regtest experiments of the paper

Run from the repository root after `bash setup.sh`, with `PQSB_HOME` and `BITCOIN_BIN` set (see the main README).

- `vault_regtest.py SHAPE PATTERN SEED`: a complete profile-sized vault, from deposit and split through key deletion to withdrawals until empty. SHAPE is `ladder` or `feeder`; PATTERN is `uniform`, `large`, `lognormal`, `bimodal` or `small`. Locks are ground at test level 64 (`TEST_LEVEL=72` for slower); the production level is recorded per chain.
- `g15_fixed_sequence.py LEVEL DELTA`: a SegWit PQSB spend with nSequence fixed to a BIP 68 delay of DELTA blocks, in a TRUC v3 transaction with a P2A anchor.
- `g13_g14_chains.py LEVEL DELTA`: a pre-signed three-step chain with relative locks, and pocket payments with change to a fresh lock.
- `results/`: logs and JSON of all 65 vaults in the paper (seeds 1-25 uniform, 1-15 large, 1-25 lognormal).

Regtest only, unaudited.

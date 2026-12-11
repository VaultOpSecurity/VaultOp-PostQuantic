# Local tests

Crash-recovery harness and local Esplora shim. Run with regtest and test funds only.

`harness.py` crashes the kit at every state save, before and after the write, then resumes it and checks: the vault finishes, nothing is lost, no lock gets two different signatures, and the transactions match a clean run.

```
BITCOIN_BIN=/path/to/bitcoin/bin PQSB_HOME=/path/to/PQSB/pqai-btc-everything/implementation-app python3 tests/harness.py 0
```

`0` counts the saves of a clean run first. `HARNESS_DIR` sets where cases and results go (default `/tmp/vaultop_crash`).

Published results, in `../results/` (a local run writes its own to `HARNESS_DIR`):
- `crash_test_v5.jsonl`: kit v5, 142 of 142 cases passed (level 64, deposit, sealing, three withdrawals, close).
- `crash_test_v3_mainnet_trial.jsonl`: kit v3, the mainnet-trial code, 138 of 138 cases passed.

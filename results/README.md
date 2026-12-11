# Results

- `crash_test_v5.jsonl`: kit v5 (this repo's main folder). A crash at every state save, before and after each write, across deposit, sealing, three withdrawals and close, at level 64 on a local regtest node. 142 of 142 cases passed: every vault finished, nothing was lost, no lock got two different signatures, and every case produced the same transactions as a clean run. The first line is the clean run.
- `crash_test_v3_mainnet_trial.jsonl`: kit v3 (`mainnet-trial-2026-12-10/`), the code that ran the mainnet trial. 138 of 138 cases passed.

Each line is one case: `codes` are the exit codes of the commands run (9 = the planned crash), `returned` is what came back to the owner's address in sats, `signatures` counts one-time signatures made, and `signed_twice` counts locks with two different signed transactions (always 0).

The mainnet trial itself (10 December 2026): `mainnet_trial_2026-12-10.md`, with every transaction id, and the full report `VaultOp_Mainnet_Trial_Report_2026-12-10.pdf`.

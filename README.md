# Key-destroyed post-quantum Bitcoin vault: trial kit

A small command-line tool that builds and runs a complete key-destroyed vault on Bitcoin, today, with no soft fork. Releases are signed with Espresso Systems' PQSB one-time introspection signatures (SegWit P2WSH). The signing keys are destroyed before any funds enter the vault.

The vault design ran on Bitcoin mainnet on 10 December 2026 (see the end of this file). This version keeps that structure and lets the user choose: deposit any amount, then withdraw what you want, when you want. It is experimental and unaudited: use small amounts only.

## How it works

1. **Plan.** Prints a deposit address. No amount needs to be fixed in advance.
2. **Deposit.** Send one deposit of any amount (from about 85,000 sats at 3 sat/vB up to about 1.25 BTC of vault, since each lock is capped at 0.5 BTC at level 80). The kit waits until it is buried (6 confirmations on mainnet).
3. **Build and seal.** The vault is sized from what arrived: 50 units, split into two ladder chains (10 and 5 units, two steps each) and a two-step feeder of 10 units that refills a live pocket for exact payments. The kit signs the funding split and stores it without broadcasting it, grinds and signs every chain release, checks them all with Bitcoin Core's consensus library, writes the release library in 3 copies, and destroys the chain keys. Only then does it broadcast the split. The vault is now sealed.
4. **Withdraw.** `withdraw AMOUNT` pays any amount, whenever you want, to your address, rounded to the nearest step of the vault (1/50 of it). The kit uses ladder steps and, for the exact remainder, a payment from the pocket. If an amount cannot be paid exactly from what is left, the ladder pays a little more and the extra is credited to your next withdrawal. Everything goes to your address, so nothing stays locked in the vault.
5. **Close.** `close` releases everything left to your address and writes a receipt that links to every transaction.

Safety rules in the code:
- **One signature per one-time lock.** Signing is resumable and never produces two different signatures for the same lock.
- **Pre-broadcast check.** No transaction is broadcast unless each of its outputs can be spent by something the vault holds: a stored, valid next step, or a saved pocket key with its fee covered.
- **Crash-safe resume.** Every step is resumable after a crash. Nothing is repeated or paid twice, and no lock ever gets two different signatures: a step signed but not yet saved is signed again into the identical bytes, which is safe because the first signature never left the program.
- **Same bytes again.** After a reorganization the kit re-sends the stored bytes and never re-signs.
- **BIP 68 only where it is needed.** Ladder steps pay your address directly, with no delay. The one relative timelock is on the feeder's second step (2 blocks): feeder steps refill the live pocket, and this delay is the limit a thief who stole both the pocket key and the release library would face. Steps on different chains go out in the same block; a chain's next step waits for its parent to confirm, because a TRUC child over 1,000 vB needs a confirmed parent.

## Requirements

Linux or macOS (on Windows, use WSL Ubuntu), Python 3.10 or later, git, a C compiler and Rust (`rustup.rs`). No Bitcoin node is needed for testnet4 or mainnet: the kit talks to mempool.space. A GPU is used for grinding if one is present; a laptop CPU is enough at level 80.

```
bash setup.sh
```

`setup.sh` fetches Espresso's PQSB at commit `4fac166`, the lock validated on mainnet, and builds the solver and the consensus verifier. To try Espresso's newer tagged lock instead, run `PQSB_COMMIT=3580b122962cca4089b92ae11cbd0ab1791682c5 bash setup.sh`. It signs about 16 times faster, but has not run on a public network.

## Try it

**1. Locally, with no money.** You need Bitcoin Core binaries (`bitcoind`, `bitcoin-cli`); point `BITCOIN_BIN` at their folder:

```
BITCOIN_BIN=/path/to/bitcoin/bin python3 vault_public.py --dir selftest selftest
```

**2. On testnet4.** Use coins from a testnet4 faucet:

```
python3 vault_public.py --dir trial-testnet4 plan --network testnet4 --return auto
python3 vault_public.py --dir trial-testnet4 run
python3 vault_public.py --dir trial-testnet4 withdraw 20000
python3 vault_public.py --dir trial-testnet4 close
```

**3. On mainnet, with a small amount.**

```
python3 vault_public.py --dir trial-mainnet plan --network mainnet --return <your address> --i-accept-the-risk
python3 vault_public.py --dir trial-mainnet run
python3 vault_public.py --dir trial-mainnet withdraw <sats>
python3 vault_public.py --dir trial-mainnet status
python3 vault_public.py --dir trial-mainnet close
```

Run the testnet4 rehearsal first: mainnet `plan` looks for its `testnet4-receipt.json` next to the folder (`--skip-rehearsal` skips that check, at your own risk). Mainnet takes level 80 only. `plan` prints the deposit address and the accepted range. `run` waits for the deposit, builds and seals the vault, and tells you how much you can withdraw and in what steps. Then withdraw as often as you like, and `close` when you are done. If sealing fails or you change your mind before the split is broadcast, `refund` sends the deposit back with the deposit key. If any command stops for any reason, run `run` again: it resumes where it left off with the same stored bytes. `trial-*/state.pkl` holds live keys until the vault is closed, so keep it private. Key destruction in this kit is logical: the chain secrets are removed from `state.pkl` and the file is rewritten, but earlier copies may survive on the disk (especially an SSD). The air-gapped, volatile-memory ceremony of the paper is not part of this kit.

Options:
- `plan --amount SATS`: fix the vault size in advance instead of sizing it from the deposit.
- `--level 88` (regtest and testnet4 only): the production level, with a cap of 150 BTC per lock. A complete vault has not run at this level yet, so mainnet refuses it.
- `VAULT_ALLOW_IPV6=1`: allows IPv6. By default the kit uses IPv4 only, because IPv6 connections hung inside WSL.

Limits to know:
- Amounts go in steps of 1/50 of the vault; the kit rounds to the nearest step and says so.
- Each pocket refill gives about two exact payments; the vault has two refills. After that, withdrawals come in ladder steps (5 or 10 units) and any extra is credited to the next withdrawal.
- Payouts go to the address given at `plan`. The keys are destroyed, so it cannot be changed later.

## Cost

Fees are paid per transaction, not per amount. Each release or pocket payment is about 1,110 vB, plus a 240-sat anchor: about 3,570 sats at 3 sat/vB. The fee share depends on how much each release moves: at 3 sat/vB it is under 1% once each release moves more than about 0.0035 BTC. Building and sealing a vault costs about 55,000 sats in fees and pocket budget at 3 sat/vB, whatever its size; part of the pocket budget comes back at `close`. On a small vault that is a large share. That is expected.

## What changed since the mainnet trial

- **Configurable:** deposit any amount; withdraw any amount at any time with `withdraw`; `close` returns the rest. In the trial the amounts and the four withdrawals were fixed.
- **No protected destinations:** the optional recovery/owner/heirs destination scripts are gone. Payouts go straight to the owner's address. The feeder keeps its 2-block BIP 68 delay.
- **Parallel publishing:** steps on different chains go out in the same block.
- **Exact last steps:** a chain's last step keeps the payment exact. Each step gets its own fee-step room (256 sats at level 80, 8,192 at level 88), and the last step's anchor holds what is left, never below 240 sats. In the trial, one payment came out 5 sats short.
- **Safer mainnet defaults:** mainnet takes level 80 only, and `refund` returns a deposit if sealing fails before the split is broadcast.
- **Pre-broadcast check:** as described above.
- **Connections:** IPv4 only by default.
- **Testing:** a crash test at every state save, before and after each write, across deposit, sealing, three withdrawals and close, on a local node: 142 of 142 cases passed (no loss, no lock with two different signatures, the same transactions as a clean run; the returned amount varies by a few sats between runs because fee steps vary). The crash test runs at level 64; level 88 has not been run in a complete vault. This version has not yet run on mainnet. To rerun the test: `BITCOIN_BIN=... PQSB_HOME=... python3 tests/harness.py <saves> 1`. Results are in `results/`.

## The mainnet trial, 10 December 2026

The trial ran on a Windows laptop at level 80 with a 109,000-sat deposit. It paid withdrawals of 15,000, 7,000, 17,995 and 10,000 sats, and the chain keys were destroyed 6 minutes before the split was broadcast. Split: `bc73fe886c8a0374c110ddb5b9a619b79ed77f82dd8c69bdfd8013aa22238159` (view at mempool.space/tx/<txid>). Every transaction, the accounting and the full report are in `results/`.

## Reproducing the paper

The paper's regtest, planner and GPU experiments are in `regtest/`, `planner/` and `gpu/`. They use the same Espresso PQSB checkout as the kit:

```
# Bitcoin Core v32.1 built from source; BITCOIN_BIN points at its binaries
bash setup.sh                                 # Espresso PQSB at commit 4fac166, solver and verifier
export PQSB_HOME=$PWD/PQSB/pqai-btc-everything/implementation-app
python3 regtest/vault_regtest.py ladder uniform 1
python3 regtest/vault_regtest.py feeder lognormal 1
python3 planner/search.py small 1             # one row of Table 2; second argument = smallest step (1 or 5)
python3 regtest/g15_fixed_sequence.py 88 10
python3 regtest/g13_g14_chains.py 88 5
bash gpu/run_vaultop_gpu_tests.sh             # about 3 h on an NVIDIA L4
```

`regtest/results/` holds the logs and JSON of the paper's 65 complete vaults. At level 88 the two chain scripts need a GPU; at level 64 or 72 they run on a CPU in seconds (for example `python3 regtest/g15_fixed_sequence.py 64 2`).

## Versions

- **This folder (kit v5):** the current kit. Deposit any amount up to about 1.25 BTC, withdraw any amount at any time, `close` to take the rest. Level 80 only on mainnet. Passed a crash test at every state save on a local node (`results/crash_test_v5.jsonl`); it has not yet run on mainnet.
- **`mainnet-trial-2026-12-10/` (kit v3):** the exact code that ran the mainnet trial on 10 December 2026 (fixed plan, four withdrawals), kept unchanged so anyone can check the trial against the code. Its crash test (138 of 138 cases) is in `results/crash_test_v3_mainnet_trial.jsonl`. Superseded by v5: do not use it for new vaults.

## Licence

No licence is granted. The code and results are published for review: you may read them and run them to check the paper's claims. For any other use, contact inquiries@vaultop.com.

## Status

Research release. Experimental and unaudited: small amounts only.

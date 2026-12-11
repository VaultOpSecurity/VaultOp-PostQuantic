# Mainnet trial, 10 December 2026

The first key-destroyed post-quantum vault on Bitcoin mainnet, run with kit v3 (`../mainnet-trial-2026-12-10/`) on a Windows laptop (WSL Ubuntu, CPU only, no node) through mempool.space. Level 80 (80.09 bits), Espresso PQSB SegWit at commit 4fac166, 3 sat/vB.

**Result.** A 109,000-sat deposit paid four withdrawals of 15,000, 7,000, 18,000 and 10,000 sats; withdrawal 3 came out 5 sats short (17,995). The chain secrets were destroyed at 12:39:38 CST, after all 6 chain releases were signed and accepted by Bitcoin Core's consensus library, and 6 minutes before the split was broadcast. Every satoshi is accounted for. All 15 transactions below are confirmed.

- Deposit address: `bc1qd9exjjatjxka6gqpnux5ufe8d9sefsx8hx22qj`
- Owner address: `3PcUPkxMJeroKqWUbwNUQQKSbTV2RMRcE1`

## Transactions

Open any of them at `https://mempool.space/tx/<txid>`.

| Step | txid | Block | vB | Fee (sats) | To the owner (sats) |
|---|---|---|---|---|---|
| Deposit (from an exchange) | `cf11ed200fc944b9de57fa9306504b6e4bb97aa2acb1dd309e9efd002446b4f8` | 979580 | | paid by sender | 109,000 in |
| Split: signed and stored, broadcast after key destruction | `bc73fe886c8a0374c110ddb5b9a619b79ed77f82dd8c69bdfd8013aa22238159` | 979588 | 240 | 780 | 1,020 surplus |
| W1: ladder 5, step 1 | `a3ddbc4071354b1a44f6dfdc7afdeed0d58dcb20a785ba79c375bcb3568bb3a5` | 979589 | 1,128 | 3,540 | via destination 3 |
| W1: ladder 10, step 1 | `25e6dc98c3f3a02bdd99d2cbd8d3bcde32c5fac5ca870f1587c8dfdf0c436d1c` | 979592 | 1,128 | 3,548 | via destination 1 |
| W2: ladder 5, step 2 (last) | `0ac7461f6af8fde8f9f591e38735ed12283b3051a732c12082dcfc0001b38432` | 979594 | 1,085 | 3,540 | via destination 4 |
| W2: feeder step 1 (fills the pocket) | `dd646be1125425b3231b99776c0060f3f3de5efb6abacfd0470531fd7bc00e9e` | 979596 | 1,128 | 3,540 | |
| W2: pocket payment 1 | `eb6bbc3ac3ee1b4cba322b2c53fe684b38a297cd66213fb2aad62ce866a9a881` | 979598 | 1,117 | 3,542 | 2,000 |
| W3: ladder 10, step 2 (last) | `91bc20cb4f1d2d545321294d6d65e037448df71c8f8a8cba98fde63ee9ff00d6` | 979599 | 1,085 | 3,537 | via destination 2 |
| W3: pocket payment 2 | `9ab4575ff0b2b8b9242be7399b1ee2219ea2f0267b6236568b4683727ad5ba0e` | 979602 | 1,106 | 3,541 | 8,000 + 7,777 fee budget returned |
| W4: feeder step 2 (BIP 68, 2 blocks) | `a092afb1d101e8b04e7364db2a8e16a7ce803bb32644f6a59c6391d74dcd4c8e` | 979603 | 1,085 | 3,541 | |
| W4: pocket payment 3 | `7876d6cab55e5677b0daef226f2860ea00d5585217c819e6c388dfc52bec2981` | 979605 | 1,106 | 3,549 | 10,000 + 11,550 fee budget returned |
| Destination 1: recovery path, immediate | `775517ddb06c440447b2a5fa400356ab7aa63cd6a4d559ead524dbc134c0315b` | 979611 | 203 | 960 | 10,000 |
| Destination 2: owner path, after delay | `67d1a864f42ee5db10b0a3967118220dfd76dfb14dd58743f7bd3a944d6c3876` | 979615 | 203 | 960 | 9,995 |
| Destination 3: heirs path, after longer delay | `6ab254a51d32168964c60f5fae820419c86278c0adfcfc1ccce157006871b8dc` | 979615 | 203 | 960 | 5,000 |
| Destination 4: owner path, after delay | `a954352c0ffd5c264cffdaa8efe183c7996633a059c9d1b7d8cfa5e04a8261b8` | 979615 | 204 | 960 | 5,000 |

The trial used the protected destination scripts (recovery, owner, heirs) to prove each path on mainnet. Kit v5 pays the owner's address directly.

## Where the 109,000 sats went

| Item | Sats |
|---|---|
| Returned to the owner (10 payments) | 70,342 |
| Fees: split | 780 |
| Fees: 9 chain releases and pocket payments | 31,878 |
| Fees: 4 destination spends | 3,840 |
| P2A anchors (9 x 240, keyless) | 2,160 |
| **Total** | **109,000** |

70,342 = 49,995 of withdrawals + 1,020 split surplus + 19,327 of unused pocket fee budget.

## Timeline (CST)

| Time | Event |
|---|---|
| 10:59 | Plan: 3 sat/vB, level 80 |
| 11:31 | Deposit of 109,000 sats sent |
| 12:25 | Deposit at 6 confirmations; split signed and stored, not broadcast |
| 12:39 | 6 releases signed in 14 min on CPU and validated; chain secrets destroyed |
| 12:45 | Split broadcast (confirmed 12:52; deposit key deleted) |
| 12:53 to 16:02 | Withdrawals 1 to 4 |
| 16:49 to 17:14 | Destination spends, built offline by the kit and pushed through mempool.space/tx/push after the kit's connection hung inside WSL |

## Issues found, fixed in later kits

- Withdrawal 3 was 5 sats short: a chain's last step took its fee steps from the payment. Kits v4 and v5 take them from the anchor, so the payment stays exact.
- The kit's connection to mempool.space hung inside WSL (likely IPv6). Kits v4 and v5 use IPv4 by default.

The full report is `VaultOp_Mainnet_Trial_Report_2026-12-10.pdf` in this folder.

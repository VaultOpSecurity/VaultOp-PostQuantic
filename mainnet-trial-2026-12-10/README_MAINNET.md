# Key-destroyed post-quantum vault: code of the 10 Dec 2026 mainnet trial

This folder holds the exact code that ran the first key-destroyed post-quantum Bitcoin vault on mainnet, on 10 December 2026. Nothing has been changed since that run, except this README.

## What ran

- **Kit:** trial kit v3 (`vault_public.py`, `vaultop_search.py`, `ripemd_fallback.py`, `setup.sh`).
- **Post-quantum primitive:** Espresso Systems PQSB, SegWit P2WSH lock, commit `4fac166eaac22ac97fdf49d3242f35451c57f1d9`, fetched and built by `setup.sh`.
- **Level:** 80, about 2^80 work to forge, with a cap of 0.5 BTC per lock.
- **One line added during the run:** the first line of `vault_public.py` forces IPv4, because Python's connections to mempool.space hung inside WSL.
- **`tools/spend_destinations_offline.py`:** the script that built destination spends 2 to 4 offline. They were then broadcast by hand at mempool.space/tx/push.
- **Machine:** Windows laptop, WSL Ubuntu, CPU only, no Bitcoin node. The network was reached through mempool.space.

## Commands

```
bash setup.sh
python3 vault_public.py --dir trial-mainnet plan --network mainnet --return <owner address> --i-accept-the-risk --skip-rehearsal
# send at least the amount shown to the deposit address
python3 vault_public.py --dir trial-mainnet run
python3 vault_public.py --dir trial-mainnet status
```

`trial-mainnet/state.pkl` holds live keys until the run ends. Keep it private.

## Result

The 109,000-sat deposit paid withdrawals of 15,000, 7,000, 17,995 and 10,000 sats, against requests of 15,000, 7,000, 18,000 and 10,000. The chain keys were destroyed at 12:39:38 CST, 6 minutes before the split was broadcast. The vault ended empty: 70,342 sats returned to the owner, 36,498 sats went to fees and 2,160 sats stayed in the P2A anchors.

| Step | Transaction |
| --- | --- |
| Split | bc73fe886c8a0374c110ddb5b9a619b79ed77f82dd8c69bdfd8013aa22238159 |
| W1 ladder 5, ladder 10 | a3ddbc4071354b1a44f6dfdc7afdeed0d58dcb20a785ba79c375bcb3568bb3a5, 25e6dc98c3f3a02bdd99d2cbd8d3bcde32c5fac5ca870f1587c8dfdf0c436d1c |
| W2 ladder 5, feeder 1, pocket 2,000 | 0ac7461f6af8fde8f9f591e38735ed12283b3051a732c12082dcfc0001b38432, dd646be1125425b3231b99776c0060f3f3de5efb6abacfd0470531fd7bc00e9e, eb6bbc3ac3ee1b4cba322b2c53fe684b38a297cd66213fb2aad62ce866a9a881 |
| W3 ladder 10, pocket 8,000 | 91bc20cb4f1d2d545321294d6d65e037448df71c8f8a8cba98fde63ee9ff00d6, 9ab4575ff0b2b8b9242be7399b1ee2219ea2f0267b6236568b4683727ad5ba0e |
| W4 feeder 2, pocket 10,000 | a092afb1d101e8b04e7364db2a8e16a7ce803bb32644f6a59c6391d74dcd4c8e, 7876d6cab55e5677b0daef226f2860ea00d5585217c819e6c388dfc52bec2981 |
| Destinations: recovery, owner, heirs, owner | 775517ddb06c440447b2a5fa400356ab7aa63cd6a4d559ead524dbc134c0315b, 67d1a864f42ee5db10b0a3967118220dfd76dfb14dd58743f7bd3a944d6c3876, 6ab254a51d32168964c60f5fae820419c86278c0adfcfc1ccce157006871b8dc, a954352c0ffd5c264cffdaa8efe183c7996633a059c9d1b7d8cfa5e04a8261b8 |

Each transaction can be viewed at `https://mempool.space/tx/<txid>`.

## Known issues in this code (not fixed here)

- **Short payment on a chain's last step.** On a chain's last step the fee nonce lowers the payment itself: withdrawal 3 paid 5 sats short.
- **IPv6 hang in WSL.** Without the IPv4 line, broadcasts from WSL can hang. The offline script is the fallback.
- **Destination scripts are always used.** Every ladder step pays a three-path destination script (recovery, owner after a delay, heirs after a longer delay), which costs 4 extra spends. Direct payment to the owner is planned as the default in a later version.
- **Experimental and unaudited.** Not for use beyond small trial amounts.

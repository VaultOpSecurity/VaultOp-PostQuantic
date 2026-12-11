#!/usr/bin/env bash
# Fixed-nSequence release and pre-signed chain at 88.09 bits, on an NVIDIA GPU (about 3 h on an L4).
# Needs: setup.sh run with the CUDA toolkit installed (Espresso's solver then builds its GPU `search`),
# BITCOIN_BIN pointing at Bitcoin Core binaries, and PQSB_HOME as setup.sh prints it.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${BITCOIN_BIN:?set BITCOIN_BIN to the folder with bitcoind and bitcoin-cli}"
export PQSB_HOME="${PQSB_HOME:-$PWD/PQSB/pqai-btc-everything/implementation-app}"
ls "$PQSB_HOME"/solver/search* >/dev/null 2>&1 || { echo "solver not built: run setup.sh"; exit 1; }
mkdir -p gpu/out
python3 regtest/g15_fixed_sequence.py 88 10 | tee gpu/out/g15_88.log      # fixed-nSequence release, BIP 68 delay 10
python3 regtest/g13_g14_chains.py 88 5 | tee gpu/out/g13_g14_88.log       # three-step chain and pocket payments
echo "done: logs in gpu/out/"

#!/usr/bin/env bash
# VaultOp public-network trial: one-time setup on your computer (macOS or Linux; on Windows use WSL with Ubuntu).
set -euo pipefail
cd "$(dirname "$0")"
need() { command -v "$1" >/dev/null 2>&1 || { echo "Missing: $1. $2"; exit 1; }; }
need git "Install git."
need python3 "Install Python 3.10 or newer."
command -v g++ >/dev/null 2>&1 || command -v clang++ >/dev/null 2>&1 || {
  echo "Missing a C++ compiler. macOS: xcode-select --install   Linux: sudo apt install build-essential"; exit 1; }
if ! command -v cargo >/dev/null 2>&1; then
  [ -f "$HOME/.cargo/env" ] && . "$HOME/.cargo/env"
fi
need cargo "Install Rust from https://rustup.rs (one command), then open a new terminal."

# Default: the lock validated on mainnet on 10 Dec 2026 (Espresso PQSB 4fac166, level 80).
# PQSB_COMMIT=3580b122962cca4089b92ae11cbd0ab1791682c5 selects Espresso's tagged lock (about 16x less signing work),
# which has passed the local tests but has not run on a public network.
COMMIT=${PQSB_COMMIT:-4fac166eaac22ac97fdf49d3242f35451c57f1d9}
echo "== Espresso PQSB at commit ${COMMIT%${COMMIT#???????}}"
[ -d PQSB ] || git clone -q https://github.com/EspressoSystems/PQSB.git
git -C PQSB fetch -q origin "$COMMIT" 2>/dev/null || true
git -C PQSB checkout -q "$COMMIT"
APP=PQSB/pqai-btc-everything/implementation-app
echo "== building the signing solver (uses the GPU on Apple silicon or with CUDA, else the CPU)"
sh "$APP/solver/build.sh"
echo "== building Espresso's consensus verifier (Bitcoin Core's script interpreter, used before anything is broadcast)"
(cd "$APP/verifier" && cargo build --release -q)
echo "== checking the Python side"
python3 - <<'PY'
import sys; sys.path[:0] = ['.', 'PQSB/pqai-btc-everything/implementation-app']
import ripemd_fallback; patched = ripemd_fallback.install()
from qsb2.cli import _p2wsh_lock
from qsb2 import solver as sv
l = _p2wsh_lock(64); print('PQSB lock: ok', '| RIPEMD-160 fallback in use' if patched else '')
print('solver:', sv.default_solver())
PY
echo
echo "Setup finished. Next: python3 vault_public.py --dir trial-testnet4 plan --network testnet4 --return auto"

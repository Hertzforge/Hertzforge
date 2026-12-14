#!/usr/bin/env bash
# Start the analysis service, the control service, the control service that runs
# simulations only (the Simulate workspace's, on 8793) and the shell together.
# The analysis service is the hertzforge package (pip install -e . first).
# Ctrl-C stops all four.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
trap 'kill 0' EXIT INT TERM
(cd "$ROOT" && hertzforge serve --port 8791) &
# one build, then two services from it: two `cargo run`s would wait on each other's lock
cargo build -q -p sds-control
CONTROL="${CARGO_TARGET_DIR:-$ROOT/target}/debug/sds-control"
"$CONTROL" --port 8792 &
"$CONTROL" --simulate --port 8793 &
npm --prefix ui run dev -- --port 5191 --strictPort

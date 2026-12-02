#!/usr/bin/env bash
# The test runner `scripts/rust_tests.sh parallel` gives cargo, so that the
# timing tests are left out of the parallel pass without naming all of them on
# one command line:
#
#   rust_test_runner.sh SKIPS BINARY [ARGS...]
#
# SKIPS is a file of test names, one a line (every name in
# scripts/rust_timing_tests.txt). Cargo calls this with each test binary it
# runs and that binary's arguments; it runs the binary with them and with
# `--skip NAME` for each name in SKIPS the binary lists as one of its tests.
#
# Why. The parallel pass used to hand cargo `--exact --skip NAME` for every
# timing test, and cargo hands the same arguments to every test binary. Past
# about 450 timing tests that is over the 32,767 characters a Windows command
# line holds (`Argument list too long`). With `--exact`, a skip leaves out the
# test of exactly that name, so a binary given only the names it has leaves out
# the same tests it did given all of them: each binary's command line holds its
# own timing tests alone, the longest 29 today.
#
# Written for bash 3.2, the bash macOS ships.
set -uo pipefail
[ $# -ge 2 ] || {
  echo "rust_test_runner: usage: rust_test_runner.sh SKIPS BINARY [ARGS...]" >&2
  exit 2
}
SKIPS="$1"
BIN="$2"
shift 2
# cargo names the binary as Windows writes paths; Git Bash takes its own form
if command -v cygpath >/dev/null 2>&1; then
  SKIPS="$(cygpath -u "$SKIPS")"
  BIN="$(cygpath -u "$BIN")"
fi
[ -f "$SKIPS" ] || {
  echo "rust_test_runner: no list of tests to skip at $SKIPS" >&2
  exit 2
}
# A binary that cannot list its tests would run every timing test here; stop.
LISTED="$("$BIN" --list --format terse </dev/null)" || {
  echo "rust_test_runner: $BIN did not list its tests" >&2
  exit 2
}
skips=()
while read -r name; do
  skips+=(--skip "$name")
done < <(printf '%s\n' "$LISTED" | sed -n -e 's/\r$//' -e 's/: test$//p' | LC_ALL=C sort -u |
  LC_ALL=C comm -12 - <(sed -e 's/\r$//' "$SKIPS" | LC_ALL=C sort -u))
exec "$BIN" "$@" ${skips[@]+"${skips[@]}"}

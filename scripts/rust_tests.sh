#!/usr/bin/env bash
# Run the Rust workspace's tests in the two passes CI runs:
#
#   scripts/rust_tests.sh parallel   every test except the timing tests, at
#                                    cargo's normal parallelism
#   scripts/rust_tests.sh timing     the timing tests, one at a time
#   scripts/rust_tests.sh [all]      both, in that order
#
# Anything after the pass name goes to `cargo test` before its `--`, such as
# `--no-fail-fast` or `--release`.
#
# Each pass first builds the guest control laws to WebAssembly
# (scripts/build_laws.sh): the law host's tests load them and fail when one
# is missing.
#
# The timing tests are listed in scripts/rust_timing_tests.txt, which says
# what belongs there. Each pass checks its count against that list, so an
# entry that no longer names exactly one test (renamed, removed, listed under
# the wrong target, or a name another test binary shares) fails the run
# instead of leaving a test that neither pass runs.
#
# The parallel pass leaves the timing tests out through a test runner,
# scripts/rust_test_runner.sh, which hands each test binary a `--skip` for
# each listed name that binary has. Given to cargo itself, the whole list is
# longer than a Windows command line may be; the runner says more.
#
# The timing pass builds one package at a time (`cargo test -p`), which on its
# own would build that package with only its default features. The parallel
# pass builds the whole workspace, where features are unified: a package gets
# every feature any other member turns on for it, and a target whose
# `required-features` are among them is built. So each timing run is given the
# features the workspace build resolves for its package, plus its target's
# `required-features`, both read from `cargo metadata` (python3 reads the
# JSON).
#
# Written for bash 3.2, the bash macOS ships.
set -uo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LIST="$ROOT/scripts/rust_timing_tests.txt"
cd "$ROOT" || exit 1

fail() {
  echo "rust_tests: $*" >&2
  exit 1
}

# The list as "package target test" lines: comments, blank lines and carriage
# returns (a Windows checkout) dropped. A line that is not three fields is an
# error, not something to guess at.
entries() {
  sed -e 's/\r$//' -e 's/#.*//' "$LIST" | awk '
    NF == 3 { print $1, $2, $3; next }
    NF != 0 { print "malformed line " NR ": " $0 > "/dev/stderr"; bad = 1 }
    END { exit bad }'
}

# Sum one count ("passed", "failed", "ignored" or "filtered out") over every
# "test result:" line of a cargo test log.
total() {
  sed -e 's/\r$//' "$2" | grep '^test result:' |
    sed -E "s/.* ([0-9]+) $1.*/\\1/" | awk '{ s += $1 } END { print s + 0 }'
}

entries >/dev/null || fail "fix $LIST"

laws() {
  bash "$ROOT/scripts/build_laws.sh" || fail "the guest laws did not build (scripts/build_laws.sh)"
}
LOG="$(mktemp)"
FEATURES="$(mktemp)"
SKIPS="$(mktemp)"
trap 'rm -f "$LOG" "$FEATURES" "$SKIPS"' EXIT

# The host's target triple, which cargo builds and runs the tests for.
host() {
  local h
  h=$(rustc -vV | sed -n 's/^host: //p' | tr -d '\r')
  [ -n "$h" ] || fail "rustc -vV names no host"
  echo "$h"
}

# Every workspace target as "package target features" lines, target as the
# list names it (lib, test:NAME, bin:NAME) and features comma-separated, or
# "-" for none: the features the workspace build resolves for the package on
# this host, plus the target's own required-features.
features() {
  local triple
  triple=$(host) || exit 1
  cargo metadata --locked --format-version 1 --filter-platform "$triple" </dev/null |
    python3 -c '
import json, sys
m = json.load(sys.stdin)
members = set(m["workspace_members"])
resolved = {n["id"]: n["features"] for n in m["resolve"]["nodes"]}
libs = {"lib", "rlib", "dylib", "cdylib", "staticlib", "proc-macro"}
for p in m["packages"]:
    if p["id"] not in members:
        continue
    for t in p["targets"]:
        if libs & set(t["kind"]):
            target = "lib"
        elif t["kind"] in (["test"], ["bin"]):
            target = t["kind"][0] + ":" + t["name"]
        else:
            continue
        f = sorted(set(resolved.get(p["id"], [])) | set(t.get("required-features", [])))
        print(p["name"], target, ",".join(f) or "-")
'
}

parallel() {
  local n=0 pkg target name triple shell runner skips
  : >"$SKIPS"
  while read -r pkg target name; do
    echo "$name" >>"$SKIPS"
    n=$((n + 1))
  done < <(entries)
  [ "$n" -gt 0 ] || fail "$LIST lists no tests"
  triple=$(host) || exit 1
  # The runner as cargo starts it: this bash and the script by full path (on
  # Windows a bare `bash` may be found in the system folder before Git's), in
  # TOML literal strings, so each path is as written.
  shell="$BASH"
  runner="$ROOT/scripts/rust_test_runner.sh"
  skips="$SKIPS"
  if command -v cygpath >/dev/null 2>&1; then
    shell="$(cygpath -m "$shell")"
    runner="$(cygpath -m "$runner")"
    skips="$(cygpath -m "$skips")"
  fi
  case "$shell$runner$skips" in
    *"'"*) fail "a path holds a single quote, which the runner's setting cannot: $shell $runner $skips" ;;
  esac
  laws
  echo "rust_tests: the workspace, without the $n timing tests"
  cargo test --workspace --locked \
    --config "target.$triple.runner = ['$shell', '$runner', '$skips']" \
    ${CARGO_ARGS[@]+"${CARGO_ARGS[@]}"} -- --exact </dev/null 2>&1 | tee "$LOG"
  local status=${PIPESTATUS[0]}
  [ "$status" -eq 0 ] || return "$status"
  local skipped
  skipped=$(total "filtered out" "$LOG")
  [ "$skipped" -eq "$n" ] ||
    fail "the list names $n timing tests but $skipped were left out of this pass;" \
      "an entry no longer names exactly one test in the workspace"
  echo "rust_tests: $(total passed "$LOG") passed, $(total ignored "$LOG") ignored," \
    "$skipped left for the timing pass"
}

timing() {
  local status=0 n=0 passed=0 failed=0 ignored=0 broken="" pkg target name names sel feat s p f i
  laws
  features >"$FEATURES" || fail "cargo metadata did not give the workspace's targets and features"
  # One cargo invocation per package and test target, in the order listed. A
  # failing target does not stop the ones after it.
  while read -r pkg target <&3; do
    names=()
    while read -r name; do
      names+=("$name")
    done < <(entries | awk -v p="$pkg" -v t="$target" '$1 == p && $2 == t { print $3 }')
    case "$target" in
      lib) sel=(--lib) ;;
      test:*) sel=(--test "${target#test:}") ;;
      bin:*) sel=(--bin "${target#bin:}") ;;
      *) fail "unknown target '$target' for $pkg in $LIST (lib, test:NAME or bin:NAME)" ;;
    esac
    feat=$(awk -v p="$pkg" -v t="$target" '$1 == p && $2 == t { print $3 }' "$FEATURES")
    [ -n "$feat" ] || fail "$LIST names $pkg $target, which is not a target in the workspace"
    [ "$feat" = - ] || sel+=(--features "$feat")
    echo "rust_tests: ${#names[@]} timing tests in $pkg ${sel[*]}, one at a time"
    cargo test --locked -p "$pkg" "${sel[@]}" ${CARGO_ARGS[@]+"${CARGO_ARGS[@]}"} \
      -- --exact --test-threads=1 "${names[@]}" </dev/null 2>&1 | tee "$LOG"
    s=${PIPESTATUS[0]}
    p=$(total passed "$LOG")
    f=$(total failed "$LOG")
    i=$(total ignored "$LOG")
    if [ "$s" -ne 0 ]; then
      status=$s
      broken="$broken
  $pkg ${sel[*]}: exit $s"
    elif [ $((p + f + i)) -ne "${#names[@]}" ]; then
      status=1
      broken="$broken
  $pkg ${sel[*]}: the list names ${#names[@]} tests, $((p + f + i)) ran"
    fi
    n=$((n + ${#names[@]}))
    passed=$((passed + p))
    failed=$((failed + f))
    ignored=$((ignored + i))
  done 3< <(entries | awk '!seen[$1 " " $2]++ { print $1, $2 }')
  echo "rust_tests: the $n timing tests: $passed passed, $failed failed, $ignored ignored"
  [ -z "$broken" ] || echo "rust_tests: failed:$broken" >&2
  return "$status"
}

PASS="${1:-all}"
[ $# -eq 0 ] || shift
CARGO_ARGS=("$@")
case "$PASS" in
  parallel) parallel ;;
  timing) timing ;;
  all) parallel && timing ;;
  *) fail "usage: scripts/rust_tests.sh [parallel|timing] [cargo test options]" ;;
esac

#!/usr/bin/env bash
# Run every BMO regression suite against this source tree.
# Uses throwaway data dirs so tests can never touch ~/.bemo.
# The test files run BEMO_TEST_JOBS at a time (default: half the computer's threads, at most 8; 1 is one after
# another), each in its own process with its own data dir; their results print in the usual order once each is done.
# The self-test and the soak run after them. (2026-12-22 on the 5700U: 5 min 40 s one at a time, 67 s 8 at a time.)
set -uo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${BEMO_TEST_PYTHON:-$ROOT/.venv/bin/python}"  # another Python folder to test with (BMO's own Python, 2026-12-22)
TMP_DATA="$(mktemp -d)"
trap 'rm -rf "$TMP_DATA"' EXIT
# The tests' own temporary files go in it too, so they go when the run ends. Left in /tmp, the next boot cleared them
# before the desktop came up: 238,000 files from one day's runs, up to two minutes of black screen (2026-12-24).
export TMPDIR="$TMP_DATA/tmp"
mkdir -p "$TMPDIR"
export BEMO_TEST_CODE_ROOT="$ROOT" BEMO_DATA_DIR="$TMP_DATA" PYTHONDONTWRITEBYTECODE=1
HALF=$(( $(nproc 2>/dev/null || echo 2) / 2 ))
JOBS="${BEMO_TEST_JOBS:-$(( HALF < 1 ? 1 : HALF > 8 ? 8 : HALF ))}"
RESULTS="$TMP_DATA/results"
mkdir -p "$RESULTS"
STARTED=$SECONDS
FAILED=0
run_one() {  # $1 its place in the list, $2 the test file
  local data="$TMP_DATA/data-$1"
  mkdir -p "$data"
  BEMO_DATA_DIR="$data" "$PY" "$2" -q > "$RESULTS/$1.out" 2>&1
  echo $? > "$RESULTS/$1.code.part" && mv "$RESULTS/$1.code.part" "$RESULTS/$1.code"
}
export -f run_one
export PY TMP_DATA RESULTS
TESTS=()
for TEST in "$ROOT"/tests/legacy/test_*.py "$ROOT"/tests/test_*.py; do
  [[ -f "$TEST" ]] && TESTS+=("$TEST")
done
for i in "${!TESTS[@]}"; do printf '%s\0%s\0' "$i" "${TESTS[$i]}"; done |
  xargs -0 -n 2 -P "$JOBS" bash -c 'run_one "$0" "$1"' &
POOL=$!
for i in "${!TESTS[@]}"; do
  TEST="${TESTS[$i]}"
  while [[ ! -f "$RESULTS/$i.code" ]] && kill -0 "$POOL" 2>/dev/null; do sleep 0.2; done
  echo "== $(basename "$TEST")"
  OUT="$(cat "$RESULTS/$i.out" 2>/dev/null)"; CODE="$(cat "$RESULTS/$i.code" 2>/dev/null || echo 1)"
  printf '%s\n' "$OUT" | grep -E '^(Ran |OK|FAILED|ERROR|FAIL:|Traceback)' || true
  [[ $CODE -eq 0 ]] || { printf '%s\n' "$OUT" | tail -40; echo "FAILED: $TEST"; FAILED=1; }
done
wait "$POOL"
FILES_DONE=$SECONDS
# The broad non-audio self-test (projects, Git, export, backup, games, USB import, Supervisor).
# It had been failing at its first check since before the transfer; brought up to date 2026-10-19.
echo "== self_test.py"
OUT="$(cd "$ROOT" && BEMO_DATA_DIR="$TMP_DATA/self-test" "$PY" self_test.py 2>&1)"; CODE=$?
printf '%s\n' "$OUT" | grep -E 'self-test: PASS|Traceback|AssertionError' || true
[[ $CODE -eq 0 ]] || { printf '%s\n' "$OUT" | grep -v DEBUG | tail -40; echo "FAILED: self_test.py"; FAILED=1; }
SELF_DONE=$SECONDS
# Offline soak, short: persistence, projects, Git, USB export, backup and restore, three times over.
echo "== soak_test.py --cycles 3"
OUT="$(cd "$ROOT" && BEMO_DATA_DIR="$TMP_DATA/soak" "$PY" soak_test.py --cycles 3 2>&1)"; CODE=$?
printf '%s\n' "$OUT" | grep -E 'soak test: PASS|Traceback|AssertionError' || true
[[ $CODE -eq 0 ]] || { printf '%s\n' "$OUT" | grep -v DEBUG | tail -40; echo "FAILED: soak_test.py"; FAILED=1; }
echo "== took $((SECONDS - STARTED)) s: test files $((FILES_DONE - STARTED)) s ($JOBS at a time), self-test" \
     "$((SELF_DONE - FILES_DONE)) s, soak $((SECONDS - SELF_DONE)) s"
exit $FAILED

#!/bin/sh
# By hand only: the live Xephyr suite. It starts a second X desktop (Xephyr on :7, inside a holder window
# that never takes focus) with scratch apps, and is never run by run_all.sh or make test.
# CLICKY_LIVE=1 is required. CLICKY_REPO / CLICKY_PY / CLICKY_STATE as in ../run_all.sh.
# CLICKY_SUITES: which live suites (default: xephyr_hands; xephyr_own_pixels needs the privacy code).
cd "$(dirname "$0")"
if [ "$CLICKY_LIVE" != 1 ]; then
  echo "The live suite starts Xephyr on :7 with scratch apps. To run it on purpose: CLICKY_LIVE=1 $0"
  exit 2
fi
P=${CLICKY_REPO:-$(cd ../.. && pwd)}
PY=${CLICKY_PY:-$P/.venv/bin/python}
if [ ! -x "$PY" ]; then
  echo "No Python at $PY: run make install, or set CLICKY_PY to a Python that has Clicky's packages."
  exit 2
fi
if [ -n "$CLICKY_STATE" ]; then
  S=$CLICKY_STATE; mkdir -p "$S"; TEMP_STATE=0
else
  S=$(mktemp -d "${TMPDIR:-/tmp}/clicky-tests-live.XXXXXX") || exit 2; TEMP_STATE=1
fi
FAILED=0
finish() {
  # Anything a test world left running is listed here (nothing is killed automatically).
  "$PY" xephyr_desk.py --sweep | tail -1
  if [ "$TEMP_STATE" = 1 ]; then
    if [ "$FAILED" = 0 ]; then rm -rf "$S"; else echo "state folder kept for a look: $S"; fi
  fi
}
trap finish EXIT
trap 'FAILED=1; exit 130' INT TERM
echo "Starting the live suite on :7 (refused if :7 is in use; never --replace). Your keys never reach :7."
for t in ${CLICKY_SUITES:-xephyr_hands}; do
  out=$("$PY" $t.py "$P" "$S" 2>&1)
  res=$(echo "$out" | grep -E '^[0-9]+/[0-9]+ passed')
  printf "%-18s %s\n" "$t" "${res:-CRASHED}"
  echo "$out" | grep -E "^(FAIL|SKIP|REFUSED)|interrupted by user" | sed 's/^/    /'
  [ -n "$res" ] || echo "$out" | grep -E "Error|Traceback" | tail -3 | sed 's/^/    /'
  n=${res%%/*}; m=${res#*/}; m=${m%% *}
  { [ -z "$res" ] || [ "$n" != "$m" ] || [ "$m" = 0 ]; } && FAILED=1
done
[ "$FAILED" = 0 ]

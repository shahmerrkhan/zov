#!/bin/sh
# Runs every offline suite against the project; prints one line per suite plus any FAIL and SKIP lines.
cd "$(dirname "$0")"
# CLICKY_REPO: the project to test (default: the folder above tests/). CLICKY_PY: the interpreter
# (default: that project's .venv; a git worktree has none, so pass another checkout's .venv python).
# CLICKY_SUITES: a list of suites to run instead of the full one below.
# CLICKY_STATE: the state folder, kept afterwards (default: a new temp folder for this run, deleted at
# the end, kept and its path printed if a suite failed).
P=${CLICKY_REPO:-$(cd .. && pwd)}
PY=${CLICKY_PY:-$P/.venv/bin/python}
if [ ! -x "$PY" ]; then
  echo "No Python at $PY: run make install, or set CLICKY_PY to a Python that has Clicky's packages."
  exit 2
fi
if [ -n "$CLICKY_STATE" ]; then
  S=$CLICKY_STATE; mkdir -p "$S"; TEMP_STATE=0
else
  S=$(mktemp -d "${TMPDIR:-/tmp}/clicky-tests-state.XXXXXX") || exit 2; TEMP_STATE=1
fi
FAILED=0
finish() {
  if [ "$TEMP_STATE" = 1 ]; then
    if [ "$FAILED" = 0 ]; then rm -rf "$S"; else echo "state folder kept for a look: $S"; fi
  fi
}
trap finish EXIT
trap 'FAILED=1; exit 130' INT TERM
ALL="offline_test2b offline_test3 offline_test4 offline_test5 offline_test6 offline_speak offline_test7 offline_test8 offline_length offline_fields offline_fill offline_place offline_privacy_log offline_speed offline_text_only offline_bubble_top offline_acting_guard offline_acting_switch offline_acting_check offline_acting_loop offline_acting_apps offline_acting_press offline_followup_fixes offline_acting_reask offline_blank offline_browsers offline_gmail_paths offline_latency offline_acting_click offline_background offline_bg_tries offline_bg_acting offline_handoff offline_taskstore offline_reminder offline_quick_replies offline_clear_memory offline_security offline_fix_logs offline_fix_boxes offline_fix_followup offline_fix_followup_acting offline_guard_pins offline_xephyr_desk offline_fake_desktop offline_hands_api offline_hands_see offline_hands_guard offline_privacy_check offline_privacy_gate offline_privacy_mask offline_webhands offline_code_guard offline_webhands_lock offline_code_answer offline_textfind"
for t in ${CLICKY_SUITES:-$ALL} ${EXTRA_TESTS}; do
  case "$t" in
    xephyr_*|real_*|live/*) echo "$t: refused, live and real-desktop tests run only by hand (tests/live/run_live.sh)"
                            FAILED=1; continue ;;
  esac
  out=$(timeout 600 "$PY" $t.py "$P" "$S" 2>&1)
  res=$(echo "$out" | grep -E '^[0-9]+/[0-9]+ passed')
  printf "%-16s %s\n" "$t" "${res:-CRASHED}"
  echo "$out" | grep -E "^(FAIL|SKIP)" | sed 's/^/    /'
  [ -n "$res" ] || echo "$out" | grep -E "Error|Traceback" | tail -3 | sed 's/^/    /'
  n=${res%%/*}; m=${res#*/}; m=${m%% *}
  { [ -z "$res" ] || [ "$n" != "$m" ]; } && FAILED=1
done
[ "$FAILED" = 0 ]

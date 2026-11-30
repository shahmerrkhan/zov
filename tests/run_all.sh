#!/bin/sh
# Runs every offline suite against the project; prints one line per suite plus any FAIL lines.
cd "$(dirname "$0")"
# CLICKY_REPO: the project to test (default: the main tree). CLICKY_PY: the interpreter (default:
# that project's .venv; a git worktree has none, so pass the main .venv's python).
# CLICKY_SUITES: a list of suites to run instead of the full one below.
# CLICKY_STATE: the state folder (default: state_ui); give a second session its own.
P=${CLICKY_REPO:-/media/geekrar/D/clicky-linux}
PY=${CLICKY_PY:-$P/.venv/bin/python}
S=${CLICKY_STATE:-state_ui}; mkdir -p "$S"
ALL="offline_test2b offline_test3 offline_test4 offline_test5 offline_test6 offline_speak offline_test7 offline_test8 offline_length offline_fields offline_fill offline_place offline_privacy_log offline_speed offline_text_only offline_bubble_top offline_acting_guard offline_acting_switch offline_acting_check offline_acting_loop offline_acting_apps offline_acting_press offline_followup_fixes offline_acting_reask offline_blank offline_browsers offline_gmail_paths offline_latency offline_acting_click offline_background offline_bg_tries offline_bg_acting offline_handoff offline_taskstore offline_reminder offline_quick_replies offline_clear_memory offline_security offline_fix_logs offline_fix_boxes offline_fix_followup offline_fix_followup_acting offline_guard_pins offline_xephyr_desk offline_fake_desktop offline_hands_api offline_hands_see offline_hands_guard offline_privacy_check offline_privacy_gate offline_privacy_mask"
for t in ${CLICKY_SUITES:-$ALL} ${EXTRA_TESTS}; do
  out=$(timeout 600 "$PY" $t.py "$P" $S 2>&1)
  printf "%-16s %s\n" "$t" "$(echo "$out" | grep -E '^[0-9]+/[0-9]+ passed' || echo 'CRASHED')"
  echo "$out" | grep -E "^FAIL" | sed 's/^/    /'
  echo "$out" | grep -q -E '^[0-9]+/[0-9]+ passed' || echo "$out" | grep -E "Error|Traceback" | tail -3 | sed 's/^/    /'
done

#!/bin/sh
# Runs every offline suite against the project; prints one line per suite plus any FAIL, SKIP and WHY lines.
# Never on your own screen: with xvfb-run the whole run goes on one private virtual screen; without it the
# display is taken away and the suites that need one are skipped.
if [ "$CLICKY_TEST_SCREEN" != virtual ]; then
  if command -v xvfb-run >/dev/null 2>&1; then
    CLICKY_TEST_SCREEN=virtual exec xvfb-run -a -s "-screen 0 1920x1080x24 -nolisten tcp" sh "$0" "$@"
  fi
  unset DISPLAY WAYLAND_DISPLAY
  echo "No xvfb-run: suites that need a screen are skipped (install xvfb to run them). Your screen is not used."
fi
cd "$(dirname "$0")"
# No real key reaches a suite, whatever your .env or shell holds (an empty variable wins over .env).
export GEMINI_API_KEY="" GROQ_API_KEY="" OPENROUTER_API_KEY="" TAVILY_API_KEY=""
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
ALL="offline_test2b offline_test3 offline_test4 offline_test5 offline_test6 offline_speak offline_test7 offline_test8 offline_length offline_fields offline_fill offline_place offline_privacy_log offline_speed offline_text_only offline_bubble_top offline_acting_guard offline_acting_switch offline_acting_check offline_acting_loop offline_acting_apps offline_acting_press offline_followup_fixes offline_acting_reask offline_blank offline_browsers offline_gmail_paths offline_latency offline_acting_click offline_background offline_bg_tries offline_bg_acting offline_handoff offline_taskstore offline_reminder offline_quick_replies offline_clear_memory offline_security offline_fix_logs offline_fix_boxes offline_fix_followup offline_fix_followup_acting offline_guard_pins offline_xephyr_desk offline_fake_desktop offline_hands_api offline_hands_see offline_hands_guard offline_privacy_check offline_privacy_gate offline_privacy_mask offline_webhands offline_code_guard offline_webhands_lock offline_webhands_popup offline_code_answer offline_answer_shape offline_ask_unsure_flow offline_ask_unsure_moved offline_ask_unsure_ocr offline_ask_unsure_paste offline_band_diff offline_bands offline_bubble_wrap_restore offline_desktop offline_groq_pictures_on offline_launcher offline_logging offline_math_bare offline_math_tex offline_math_wrap offline_merge_pictures offline_onepic_early offline_onepic_flow offline_onepic_hints offline_onepic_ocr offline_onepic_private_values offline_openrouter_off offline_own_windows offline_pad_1600 offline_pad_probe offline_panel offline_picture_wiring offline_point_gate offline_point_probe offline_privacy_ocr offline_provider_chain offline_provider_door offline_provider_errors offline_provider_groq offline_provider_live offline_provider_openrouter offline_provider_state offline_provider_vision offline_provider_wiring offline_restart offline_single_instance offline_solid_black offline_sp0_timing offline_sp1 offline_strong_cap offline_strong_fallback offline_textfind offline_privacy_model"
# Suites that open a real window or X connection: run only on the virtual screen.
NEEDS_SCREEN="offline_acting_loop offline_acting_reask offline_ask_unsure_flow offline_bg_acting offline_bubble_top offline_fix_followup_acting offline_groq_pictures_on offline_logging offline_merge_pictures offline_openrouter_off offline_place offline_point_gate offline_privacy_gate offline_privacy_log offline_provider_state offline_restart offline_security offline_single_instance offline_speak offline_speed offline_test5 offline_test6 offline_test7 offline_test8 offline_webhands offline_webhands_popup"
for t in ${CLICKY_SUITES:-$ALL} ${EXTRA_TESTS}; do
  case "$t" in
    xephyr_*|real_*|live/*) echo "$t: refused, live and real-desktop tests run only by hand (tests/live/run_live.sh)"
                            FAILED=1; continue ;;
  esac
  if [ "$CLICKY_TEST_SCREEN" != virtual ]; then
    case " $NEEDS_SCREEN " in *" $t "*)
      printf "%-16s %s\n" "$t" "SKIPPED"; echo "    SKIP the whole suite: it needs a virtual screen (install xvfb)"
      # the privacy gate must never pass unrun
      [ "$t" = offline_privacy_gate ] && { echo "    the privacy gate did not run, so this run counts as failed"; FAILED=1; }
      continue ;;
    esac
  fi
  out=$(timeout 600 "$PY" $t.py "$P" "$S" 2>&1)
  res=$(echo "$out" | grep -E '^[0-9]+/[0-9]+ passed')
  printf "%-16s %s\n" "$t" "${res:-CRASHED}"
  echo "$out" | grep -E "^(FAIL|SKIP|WHY)" | cut -c1-200 | sed 's/^/    /'
  [ -n "$res" ] || echo "$out" | grep -E "Error|Traceback" | tail -3 | sed 's/^/    /'
  n=${res%%/*}; m=${res#*/}; m=${m%% *}
  { [ -z "$res" ] || [ "$n" != "$m" ]; } && FAILED=1
done
[ "$FAILED" = 0 ]

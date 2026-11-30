# Clicky's test suites

Plain Python scripts, not pytest. Each one is `python <suite>.py <repo> <state folder>` and prints `PASS`,
`FAIL` and `SKIP` lines, then `N/M passed`. They use fakes: no screen grab, no typing into your apps, no
network and no API key. A `.env` is not needed; the suites set fake keys themselves.

## Offline suites (safe to run anywhere)

```bash
make install         # once
make test            # = sh tests/run_all.sh: one line per suite, FAIL and SKIP lines underneath
```

| Setting | What it does | Default |
|---|---|---|
| `CLICKY_REPO` | the project under test | the folder above `tests/` |
| `CLICKY_PY` | the Python to run with | `$CLICKY_REPO/.venv/bin/python` (stops with a message if missing; a git worktree has none, so point it at another checkout's `.venv`) |
| `CLICKY_STATE` | the state folder (`XDG_STATE_HOME` for the suites), kept afterwards | a new temp folder per run, deleted at the end, kept and printed if a suite failed |
| `CLICKY_SUITES` | run only these suites, e.g. `"offline_test3 offline_fill"` | all suites listed in `run_all.sh` |
| `EXTRA_TESTS` | suites to run after the list | none |
| `VOICE_DIR` | whisper-cli and Piper for `offline_test5` | `~/.local/share/clicky/voice` |
| `CLICKY_TEST_CLIP` | a 5-minute 16 kHz mono speech clip for `offline_test5` | `~/.local/share/clicky/test-files/clip16k.wav` |

Without the voice programs or the clip, the checks that need them print `SKIP` (never a pass) and the
rest of `offline_test5` still runs. The run exits non-zero when any suite has a FAIL or crashed.

`run_all.sh` refuses `xephyr_*` and `real_*` names, whatever `CLICKY_SUITES` says.

## Live suite (by hand only)

`tests/live/` holds the Xephyr test desktop (`xephyr_desk.py`) and the suites that use it. They start a
second X desktop on `:7` inside a holder window that never takes focus, with scratch apps (scratch Firefox
profile, xed, zenity, xfce4-terminal) in a temp HOME. Needs Xephyr, xfwm4 and those apps installed.
`make test` never runs them.

```bash
CLICKY_LIVE=1 tests/live/run_live.sh                                  # xephyr_hands
CLICKY_LIVE=1 CLICKY_SUITES=xephyr_own_pixels tests/live/run_live.sh  # needs the privacy code
python tests/live/xephyr_desk.py --sweep          # list processes a crashed run left (--yes ends them)
```

It is refused if `:7` is in use and never uses `--replace`. At the end it lists anything left running and
kills nothing by itself.

## Checks that fail on main (code on another branch)

The suites were copied from the shared test folder, which already holds checks for work that hasn't
merged into main yet. These fail on main and are left failing on purpose. Measured on main (bbfc239), on
the privacy branch (69af5bc) and on the speed branch (speed-sp1, ab2f5c6):

| Suite | On main | Needs |
|---|---|---|
| offline_test3 | crashes (`text_first_word_timeout_s`) | speed: passes 57/57 on speed-sp1 |
| offline_bg_tries | 34/35 ("every writing try fails" bubble text) | speed: passes 35/35 on speed-sp1 |
| offline_hands_see | crashes (no `clicky.privacy`) | privacy: passes 182/182 there |
| offline_privacy_check | crashes (no `clicky.privacy`) | privacy: passes 436/436 there |
| offline_privacy_mask | crashes (no `clicky.privacy`) | privacy: passes 58/58 there |
| offline_bubble_top | 90/108 (screenshot hide/timing checks) | privacy: 106/108 there; the last 2 also need privacy's own copy of this suite |
| offline_test5 | crashes (no `clicky.privacy`) after the voice checks | privacy code plus privacy's own copy of the suite (still crashes with the shared copy) |
| offline_test6 | crashes (no `clicky.privacy`) | same as offline_test5 |
| offline_speak | crashes (no `clicky.privacy`) | same as offline_test5 |
| offline_clear_memory | crashes (no `clicky.privacy`) | same as offline_test5 (18/20 with the shared copy) |
| offline_privacy_gate | crashes (no `clicky.privacy`) | same as offline_test5 |
| offline_length | 102/103 | not speed (same result there); crashes with the shared copy on privacy, so most likely privacy's copy of the suite |
| offline_speed | 86/89 (window crop) | same as offline_length |
| offline_text_only | 77/78 (screenshot plan) | same as offline_length |
| offline_test8 | crashes (`'tuple' object has no attribute 'role'`) | fails on all three: needs privacy and speed together |
| offline_test7 | 60/63 (footer comes back empty) | fails the same 3 checks on all three: a stale check in the suite, not a branch |

Every other suite passes on main. When privacy and speed merge, their versions of the suites come into
`tests/` (merged on top of the first, unedited import commit) and this table should shrink to nothing.

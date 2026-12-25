# Clicky's test suites

Plain Python scripts, not pytest. Each one is `python <suite>.py <repo> <state folder>` and prints `PASS`,
`FAIL` and `SKIP` lines, then `N/M passed`. They use fakes: no typing into your apps, no network and no
API key. A `.env` is not needed; the suites set fake keys themselves.

## Offline suites

```bash
make install                 # once
sudo apt install xvfb        # once, for the virtual screen (Debian or Ubuntu)
make test                    # = sh tests/run_all.sh: one line per suite, FAIL, SKIP and WHY lines underneath
```

`make test` runs every `offline_*` suite and takes more than 10 minutes.

**Your screen is never used.** With `xvfb-run` installed, the whole run goes on one private virtual screen.
Without it, the display is taken away and the suites that need a screen (`NEEDS_SCREEN` in `run_all.sh`)
print `SKIP` with the reason; the run then counts as failed, because the privacy gate didn't run. The
runner also blanks the API key variables, so no key from your `.env` or shell reaches a suite. A suite
started by hand (`python tests/offline_x.py ...`) gets neither protection: it may take a real screenshot
of your desktop (given only to a fake model) and read the list of open windows.

| Setting | What it does | Default |
|---|---|---|
| `CLICKY_REPO` | the project under test | the folder above `tests/` |
| `CLICKY_PY` | the Python to run with | `$CLICKY_REPO/.venv/bin/python` (stops with a message if missing; a git worktree has none, so point it at another checkout's `.venv`) |
| `CLICKY_STATE` | the state folder (`XDG_STATE_HOME` for the suites), kept afterwards | a new temp folder per run, deleted at the end, kept and printed if a suite failed |
| `CLICKY_SUITES` | run only these suites, e.g. `"offline_test3 offline_fill"` | all suites listed in `run_all.sh` |
| `EXTRA_TESTS` | suites to run after the list | none |
| `VOICE_DIR` | whisper-cli and Piper for `offline_test5` | `~/.local/share/clicky/voice` |
| `CLICKY_TEST_CLIP` | a 5-minute 16 kHz mono speech clip for `offline_test5` | `~/.local/share/clicky/test-files/clip16k.wav` |

The run exits non-zero when any suite has a FAIL or crashed. A new suite must be added to `run_all.sh`, and
to `NEEDS_SCREEN` if it opens a window. `run_all.sh` refuses `xephyr_*` and `real_*` names, whatever
`CLICKY_SUITES` says.

### Skips

| Skipped | Because |
|---|---|
| parts of `offline_test5` | no voice programs, no test clip, or no `/dev/input` |
| 7 checks in `offline_test3`, all of `offline_sp1` and `offline_sp0_timing` | they cover speed work that isn't on this branch; they run by themselves once it is |
| 1 check in `offline_privacy_ocr` | no systemd user manager |

### What fails today

| Suite | Why |
|---|---|
| `offline_privacy_gate` | 2 checks: of six flagged call sites, spots 1, 5 and 6 were approved on 2026-12-22 (in `bypass_sites.toml`); spots 2, 3 and 4 are still not approved. One line added since (`_sensitive_spans` in `privacy/ocr.py`) is also flagged and not reviewed |
| `offline_privacy_ocr` | out of date: checks still expect the removed zoom re-read, and fake reads sit on blank pages that are now skipped; a rewrite is pending |

## Live suite (by hand only)

`tests/live/` holds the Xephyr test desktop (`xephyr_desk.py`), the suites that use it, and a few provider
probes that make real API calls with the keys in `.env`. The desktop suites start a
second X desktop on `:7` inside a holder window that never takes focus, with scratch apps (scratch Firefox
profile, xed, zenity, xfce4-terminal) in a temp HOME. Needs Xephyr, xfwm4 and those apps installed.
`make test` never runs them.

```bash
CLICKY_LIVE=1 tests/live/run_live.sh              # xephyr_own_pixels
CLICKY_LIVE=1 .venv/bin/python tests/live/webhands_live.py  # the browser extension, in throwaway Chrome and Opera
python tests/live/xephyr_desk.py --sweep          # list processes a crashed run left (--yes ends them)
```

It is refused if `:7` is in use and never uses `--replace`. At the end it lists anything left running and
kills nothing by itself.

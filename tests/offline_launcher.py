"""Offline tests: scripts/clicky-launch against a fake python, fake xmodmap and fake notify-send.

No real Clicky starts, the real keyboard map is never read or changed, no real notification pops up.
"""
import os, sys, signal, subprocess, tempfile, time
from pathlib import Path
REPO = Path(sys.argv[1])
SCRATCH = Path(tempfile.mkdtemp(prefix="launcher-", dir=os.path.abspath(sys.argv[2])))
LAUNCH = REPO / "scripts" / "clicky-launch"

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

FAKE_PY = """#!/bin/sh
D={d}
if [ "$1" = "-c" ]; then [ -e "$D/display_gone" ] && exit 1; exit 0; fi
echo "$$ $(date +%s.%N)" >> "$D/runs"
n=$(wc -l < "$D/runs")
code=$(sed -n "${{n}}p" "$D/codes")
[ -z "$code" ] && code=0
echo "$$" > "$D/child"
case $code in
  hang) trap 'echo TERM >> "$D/term"; exit 0' TERM; while :; do sleep 0.1; done ;;
  *) echo "boom on stderr run $n" >&2; exit "$code" ;;
esac
"""
FAKE_XMODMAP = """#!/bin/sh
D={d}
echo "$*" >> "$D/xmodmap_calls"
if [ "$1" = "-pke" ]; then
  echo "keycode   7 = Escape"
  echo "keycode   8 = $(cat "$D/bound" 2>/dev/null)"
  echo "keycode   9 = Escape"
elif [ "$1" = "-e" ]; then
  : > "$D/bound"
fi
"""
FAKE_NOTIFY = """#!/bin/sh
echo "$*" >> {d}/notify
"""

def setup(name, codes, bound=""):
    d = SCRATCH / name; (d / "bin").mkdir(parents=True); (d / "state").mkdir()
    for fname, body in (("python", FAKE_PY), ("xmodmap", FAKE_XMODMAP), ("notify-send", FAKE_NOTIFY)):
        p = d / "bin" / fname; p.write_text(body.format(d=d)); p.chmod(0o755)
    (d / "codes").write_text("\n".join(codes) + "\n")
    (d / "bound").write_text(bound)
    env = dict(os.environ, CLICKY_PYTHON=str(d / "bin" / "python"), XDG_STATE_HOME=str(d / "state"),
               PATH=f"{d / 'bin'}:{os.environ['PATH']}")
    return d, env

def read(p):
    return p.read_text() if p.exists() else ""

def leftovers(d):
    out = subprocess.run(["pgrep", "-f", str(d)], capture_output=True, text=True).stdout.split()
    return [pid for pid in out if int(pid) != os.getpid()]

def start(d, env, *args):
    return subprocess.Popen(["/bin/sh", str(LAUNCH), *args], env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)

def runs(d):
    return [ln.split() for ln in read(d / "runs").splitlines()]

def wait_for(cond, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False

# 1. clean Quit (exit 0): no restart, no keycode check
d, env = setup("quit", ["0"], bound="eacute")
rc = start(d, env).wait(20); log = read(d / "state/clicky/launcher.log")
check("Quit: launcher exits 0", rc == 0, rc)
check("Quit: Clicky ran once", len(runs(d)) == 1, runs(d))
check("Quit: logged 'not restarting'", "clean exit (Quit or already running); not restarting" in log)
check("Quit: xmodmap never touched (even with keycode 8 bound)", read(d / "xmodmap_calls") == "")
check("Quit: no notice", read(d / "notify") == "")
check("Quit: nothing left running", leftovers(d) == [], leftovers(d))

# 2. one crash then Quit: restart, keycode 8 unbound -> left alone
d, env = setup("crash1", ["1", "0"])
t0 = time.monotonic(); rc = start(d, env).wait(30); log = read(d / "state/clicky/launcher.log")
r = runs(d)
check("one crash: restarted once, then stopped on Quit", rc == 0 and len(r) == 2, (rc, r))
check("one crash: waited ~2 s before restarting", len(r) == 2 and 1.8 < float(r[1][1]) - float(r[0][1]) < 4,
      len(r) == 2 and float(r[1][1]) - float(r[0][1]))
check("one crash: logged exit code and 1/3", "exit code 1 after" in log and "(1/3 this minute)" in log)
check("one crash: keycode 8 checked read-only, left alone",
      "keycode 8 not bound; left alone" in log and read(d / "xmodmap_calls").split("\n")[:1] == ["-pke"]
      and "-e" not in read(d / "xmodmap_calls"))
check("one crash: Clicky's stderr lands in launcher.log", "boom on stderr run 1" in log)

# 3. keycode 8 bound after a crash -> cleared, only keycode 8
d, env = setup("keycode", ["1", "0"], bound="eacute Eacute")
start(d, env).wait(30); log = read(d / "state/clicky/launcher.log"); calls = read(d / "xmodmap_calls").splitlines()
check("bound keycode 8: cleared once with exactly 'keycode 8 ='", calls == ["-pke", "-e keycode 8 ="], calls)
check("bound keycode 8: logged what it did", "keycode 8 was bound (eacute Eacute); cleared it" in log, log[-300:])

# 4. crash loop: 3 restarts in a minute, then give up with one notice
d, env = setup("loop", ["1", "1", "1", "1", "1"])
rc = start(d, env).wait(60); log = read(d / "state/clicky/launcher.log")
check("crash loop: ran 4 times (first + 3 restarts)", len(runs(d)) == 4, len(runs(d)))
check("crash loop: launcher exits 1", rc == 1, rc)
check("crash loop: logs 1/3, 2/3, 3/3 and 'giving up'",
      all(f"({k}/3 this minute)" in log for k in (1, 2, 3)) and "giving up" in log)
check("crash loop: exactly one notice", len(read(d / "notify").splitlines()) == 1, read(d / "notify"))
check("crash loop: nothing left running", leftovers(d) == [], leftovers(d))

# 5. SIGTERM to the launcher (logout / pkill of the launcher): passed on, no restart
d, env = setup("term", ["hang", "0"])
p = start(d, env); wait_for(lambda: (d / "child").exists()); time.sleep(0.3)
t0 = time.monotonic(); p.send_signal(signal.SIGTERM); rc = p.wait(15); took = time.monotonic() - t0
log = read(d / "state/clicky/launcher.log")
check("TERM to launcher: Clicky got SIGTERM", read(d / "term").strip() == "TERM")
check("TERM to launcher: exits 0 within 2 s, no restart", rc == 0 and took < 2 and len(runs(d)) == 1, (rc, took, runs(d)))
check("TERM to launcher: logged", "launcher was asked to stop; not restarting" in log)
check("TERM to launcher: nothing left running", leftovers(d) == [], leftovers(d))

# 6. SIGTERM to Clicky only (pkill -TERM -f "python -m clicky"): clean exit 0 -> no restart
d, env = setup("pkill", ["hang", "0"])
p = start(d, env); wait_for(lambda: (d / "child").exists()); time.sleep(0.3)
os.kill(int(read(d / "child")), signal.SIGTERM); rc = p.wait(15)
check("TERM to Clicky: launcher stops, no restart", rc == 0 and len(runs(d)) == 1, (rc, runs(d)))

# 7. kill -9 Clicky: counts as a crash, restarts
d, env = setup("kill9", ["hang", "0"])
p = start(d, env); wait_for(lambda: (d / "child").exists()); time.sleep(0.3)
os.kill(int(read(d / "child")), signal.SIGKILL); rc = p.wait(20); log = read(d / "state/clicky/launcher.log")
check("kill -9: logged as signal 9 and restarted", "killed by signal 9" in log and len(runs(d)) == 2, (len(runs(d)), log[-300:]))

# 8. display gone (logging out): no restart
d, env = setup("display", ["1"]); (d / "display_gone").write_text("")
rc = start(d, env).wait(20); log = read(d / "state/clicky/launcher.log")
check("display gone: no restart, exits 0", rc == 0 and len(runs(d)) == 1, (rc, runs(d)))
check("display gone: logged", "display is gone (logging out); not restarting" in log)
check("display gone: keycode 8 not touched", read(d / "xmodmap_calls") == "")

# 9. --delay 5 (autostart)
d, env = setup("delay", ["0"])
t0 = time.time(); start(d, env, "--delay", "5").wait(30); log = read(d / "state/clicky/launcher.log")
r = runs(d)
check("--delay 5: Clicky starts ~5 s later", r and 4.9 < float(r[0][1]) - t0 < 7, r and float(r[0][1]) - t0)
check("--delay 5: logged", "waiting 5 s before starting" in log)

# 10. TERM during the delay: stops, never starts, no stray sleep
d, env = setup("delayterm", ["0"])
p = start(d, env, "--delay", "5"); time.sleep(1); t0 = time.monotonic(); p.send_signal(signal.SIGTERM); rc = p.wait(10)
check("TERM during delay: exits quickly, Clicky never starts", rc == 0 and time.monotonic() - t0 < 1.5 and runs(d) == [],
      (rc, runs(d)))
check("TERM during delay: logged", "stopped during the wait; not starting" in read(d / "state/clicky/launcher.log"))
time.sleep(0.2)
check("TERM during delay: no stray sleep left", leftovers(d) == [], leftovers(d))

# 11. launcher.log over 1 MB is moved to .1 at start
d, env = setup("rotate", ["0"])
(d / "state/clicky").mkdir(parents=True); (d / "state/clicky/launcher.log").write_text("x" * 1_100_000)
start(d, env).wait(20)
check("log rotation: old log moved to .1", (d / "state/clicky/launcher.log.1").stat().st_size == 1_100_000)
check("log rotation: fresh log is small", (d / "state/clicky/launcher.log").stat().st_size < 2000)

# 12. no .venv python: doesn't start, tells the user once
d, env = setup("nopy", ["0"]); env["CLICKY_PYTHON"] = str(d / "missing-python")
rc = start(d, env).wait(10)
check("no python: exits 1 with a log line and one notice",
      rc == 1 and "run 'make install' first" in read(d / "state/clicky/launcher.log") and len(read(d / "notify").splitlines()) == 1)

# 13. the script itself carries no personal paths
text = LAUNCH.read_text()
check("script has no home/media/user paths", not any(s in text for s in ("/home/", "/media/", os.environ.get("USER", "@@"))))
check("script is executable", os.access(LAUNCH, os.X_OK))

print(f"\n{sum(PASS)}/{len(PASS)} passed")

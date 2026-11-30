"""Offline tests: tray Restart with a dummy program (clean exec, hung shutdown, failed exec). No real Clicky starts."""
import os, sys, subprocess, tempfile, textwrap, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
REPO = sys.argv[1]
SCRATCH = Path(tempfile.mkdtemp(prefix="restart-", dir=sys.argv[2]))

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

DUMMY = """
import os, sys, time
sys.path.insert(0, {repo!r})
os.environ["QT_QPA_PLATFORM"] = "offscreen"; os.environ["GEMINI_API_KEY"] = "fake"
from pathlib import Path
runs = Path({runs!r})
n = len(runs.read_text().splitlines()) if runs.exists() else 0
from clicky.single_instance import SingleInstance
inst = SingleInstance(Path({lock!r})); got = inst.acquire()
with open(runs, "a") as f: f.write(f"{{os.getpid()}} {{got}} {{time.monotonic():.2f}}\\n")
if n >= 1: sys.exit(0)            # the fresh copy: record and stop
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication
import clicky.app as A
app = QApplication([])
r = A.RestartRequest(app.quit, timeout_s={timeout})
QTimer.singleShot(100, r.request); QTimer.singleShot(150, r.request)   # a double click is ignored
app.exec()
if {mode!r} == "hang": time.sleep(30)      # shutdown hangs: the timer must exec anyway
if {mode!r} == "badexec": sys.executable = "/nonexistent/python"
if {mode!r} == "race":           # the timer thread is mid-exec when the main thread gets there
    import threading
    def slow_exec():
        time.sleep(1); os.execv(sys.executable, [sys.executable, *sys.orig_argv[1:]])
    r._exec_lock.acquire(); threading.Thread(target=slow_exec, daemon=True).start()
if r.requested: r.exec_now()
"""

def run(mode, timeout=5.0):
    d = SCRATCH / mode; d.mkdir()
    runs, lock = d / "runs", d / "clicky.lock"
    code = DUMMY.format(repo=REPO, runs=str(runs), lock=str(lock), timeout=timeout, mode=mode)
    t0 = time.monotonic()
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    lines = [ln.split() for ln in runs.read_text().splitlines()] if runs.exists() else []
    return p, lines, time.monotonic() - t0

p, lines, took = run("clean")
check("clean: ran twice (fresh copy started)", len(lines) == 2, lines)
check("clean: same pid after restart", len(lines) == 2 and lines[0][0] == lines[1][0])
check("clean: both runs held the lock (exec released it)", all(ln[1] == "True" for ln in lines), lines)
check("clean: exits 0", p.returncode == 0, (p.returncode, p.stderr[-300:]))
check("clean: quick (no waiting on the timer)", len(lines) == 2 and float(lines[1][2]) - float(lines[0][2]) < 4, took)

p, lines, took = run("hang", timeout=5.0)
gap = float(lines[1][2]) - float(lines[0][2]) if len(lines) == 2 else None
check("hung shutdown: still restarts", len(lines) == 2, lines)
check("hung shutdown: after ~5 s, not 30 s", gap is not None and 4.5 < gap < 9, gap)
check("hung shutdown: fresh copy got the lock", len(lines) == 2 and lines[1][1] == "True", lines)
check("hung shutdown: warns in the log", "restarting anyway" in p.stderr, p.stderr[-300:])

p, lines, took = run("race")
check("race: main thread waits for the other thread's exec (no exit 0 first)", len(lines) == 2 and p.returncode == 0,
      (lines, p.returncode))

p, lines, took = run("badexec")
check("failed exec: exits 1 (launcher counts it as a crash)", p.returncode == 1, p.returncode)
check("failed exec: logged", "restart failed" in p.stderr)

# Tray has the item, in the right place, wired to the signal
from PyQt6.QtWidgets import QApplication
app = QApplication([])
from clicky.ui.tray import TrayController
tc = TrayController()
labels = [a.text() for a in tc._tray.contextMenu().actions() if not a.isSeparator()]
check("tray: Restart sits just before Quit", labels[-2:] == ["Restart", "Quit"], labels)
hit = []
tc.restart_requested.connect(lambda: hit.append(1))
next(a for a in tc._tray.contextMenu().actions() if a.text() == "Restart").trigger()
check("tray: Restart emits restart_requested", hit == [1])

print(f"\n{sum(PASS)}/{len(PASS)} passed")

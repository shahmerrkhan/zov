"""Offline tests: log file when there's no terminal, rotation, crash logging, fallbacks. No real Clicky starts."""
import os, sys, subprocess, tempfile, textwrap
from pathlib import Path
sys.path.insert(0, sys.argv[1])
REPO = sys.argv[1]
SCRATCH = Path(tempfile.mkdtemp(prefix="logging-", dir=sys.argv[2]))

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

PRELUDE = f"""
import ctypes, logging, os, sys
ctypes.CDLL(None).prctl(4, 0)   # PR_SET_DUMPABLE 0: an abort leaves no core dump
sys.path.insert(0, {REPO!r})
os.environ["QT_QPA_PLATFORM"] = "offscreen"; os.environ["GEMINI_API_KEY"] = "fake"
import clicky.app as A
A._configure_logging()
log = logging.getLogger("probe")
"""

def run(body, state, tty=False):
    env = dict(os.environ, XDG_STATE_HOME=str(state))
    err_path = SCRATCH / f"stderr-{state.name}.txt"
    code = PRELUDE + textwrap.dedent(body)
    if tty:
        master, slave = os.openpty()
        p = subprocess.run([sys.executable, "-c", code], env=env, stderr=slave, stdout=subprocess.DEVNULL, timeout=60)
        os.close(slave)
        err = os.read(master, 65536).decode(errors="replace"); os.close(master)
    else:
        with open(err_path, "w") as f:
            p = subprocess.run([sys.executable, "-c", code], env=env, stderr=f, stdout=subprocess.DEVNULL, timeout=60)
        err = err_path.read_text()
    return p.returncode, err

# --- no terminal: goes to the file, not stderr ---
st = SCRATCH / "plain"
rc, err = run('log.info("hello file")', st)
logf = st / "clicky" / "clicky.log"
check("no terminal: clicky.log is created", logf.exists())
check("no terminal: line is in the file", logf.exists() and "INFO probe: hello file" in logf.read_text())
check("no terminal: nothing on stderr", "hello file" not in err, err[:200])

# --- terminal: stderr as before, no file ---
st = SCRATCH / "tty"
rc, err = run('log.info("hello tty")', st, tty=True)
check("terminal: line on stderr", "INFO probe: hello tty" in err, err[:200])
check("terminal: no log file", not (st / "clicky" / "clicky.log").exists())

# --- rotation: 1 MB x 3 files ---
st = SCRATCH / "rotate"
run('[log.info("x" * 200) for _ in range(15000)]', st)
d = st / "clicky"
files = sorted(p.name for p in d.iterdir())
check("rotation keeps clicky.log, .1, .2 only", files == ["clicky.log", "clicky.log.1", "clicky.log.2"], files)
check("each file <= 1 MB", all((d / f).stat().st_size <= 1_000_000 for f in files),
      [(d / f).stat().st_size for f in files])

# --- crash in a Qt slot: logged, still aborts like before ---
st = SCRATCH / "crash"
rc, err = run("""
    from PyQt6.QtCore import QTimer
    from PyQt6.QtWidgets import QApplication
    app = QApplication([])
    def boom(): raise RuntimeError("slot boom")
    QTimer.singleShot(0, boom)
    QTimer.singleShot(2000, lambda: (print("STILL RUNNING", file=sys.stderr), app.quit()))
    app.exec()
""", st)
text = (st / "clicky" / "clicky.log").read_text() if (st / "clicky" / "clicky.log").exists() else ""
check("slot crash: process aborts (as before)", rc == -6, rc)
check("slot crash: did not carry on", "STILL RUNNING" not in err)
check("slot crash: clicky.log has the traceback", "uncaught exception" in text and "slot boom" in text)
check("slot crash: stderr (launcher.log) has it too", "slot boom" in err)

# --- crash outside Qt: same ---
st = SCRATCH / "crash2"
rc, err = run('raise ValueError("top boom")', st)
text = (st / "clicky" / "clicky.log").read_text() if (st / "clicky" / "clicky.log").exists() else ""
check("top-level crash: non-zero exit", rc != 0, rc)
check("top-level crash: logged", "top boom" in text)

# --- unwritable state folder: falls back to stderr ---
blocker = SCRATCH / "notadir"; blocker.write_text("file, not a folder")
rc, err = run('log.info("fallback ok")', blocker)
check("unwritable folder: still starts, logs to stderr", rc == 0 and "fallback ok" in err, (rc, err[:200]))

print(f"\n{sum(PASS)}/{len(PASS)} passed")

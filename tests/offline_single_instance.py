"""Offline tests: single-copy lock, old-style copy detection, main() exits early. No real Clicky starts."""
import os, sys, subprocess, signal, time, tempfile, textwrap
from pathlib import Path
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"
REPO = Path(sys.argv[1])
SCRATCH = Path(tempfile.mkdtemp(prefix="single-", dir=sys.argv[2]))
os.environ["XDG_RUNTIME_DIR"] = str(SCRATCH)   # never the real lock

from clicky import single_instance as S

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

lock = SCRATCH / "clicky.lock"
check("lock path follows XDG_RUNTIME_DIR", S.default_lock_path() == lock, S.default_lock_path())

# --- a second holder fails while the first lives; kill -9 frees it ---
holder = subprocess.Popen([sys.executable, "-c", textwrap.dedent(f"""
    import sys, time; sys.path.insert(0, {str(REPO)!r})
    from pathlib import Path
    from clicky.single_instance import SingleInstance
    s = SingleInstance(Path({str(lock)!r})); print(s.acquire(), flush=True); time.sleep(60)
""")], stdout=subprocess.PIPE, text=True)
check("first copy takes the lock", holder.stdout.readline().strip() == "True")
second = S.SingleInstance(lock)
check("second copy is refused", second.acquire() is False)
check("holder pid is readable", second.holder_pid() == holder.pid, second.holder_pid())
holder.send_signal(signal.SIGKILL); holder.wait()
third = S.SingleInstance(lock)
check("kill -9 frees the lock", third.acquire() is True)
check("lock fd is not inherited (exec releases it)", os.get_inheritable(third._fd) is False)
check("lock file holds our pid", third.holder_pid() == os.getpid())
os.close(third._fd)

# --- older_clicky_process against a fake /proc ---
fake = SCRATCH / "proc"
root = SCRATCH / "repo"; (root).mkdir(); (SCRATCH / "elsewhere").mkdir()
def entry(pid, argv, cwd, start, comm="python"):
    d = fake / str(pid); d.mkdir(parents=True)
    (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
    os.symlink(cwd, d / "cwd")
    fields = ["S"] + ["0"] * 18 + [str(start)] + ["0"] * 10
    (d / "stat").write_text(f"{pid} ({comm}) " + " ".join(fields))
entry(os.getpid(), ["python3", "-m", "clicky"], root, 1000)
entry(11, ["/bin/sh", "scripts/clicky-launch"], root, 10)
entry(12, ["make", "run"], root, 10)
entry(13, [".venv/bin/python", "-m", "clicky"], SCRATCH / "elsewhere", 10)
entry(14, [".venv/bin/python", "-m", "clicky"], root, 2000)        # younger: ignored
entry(15, ["python3", "-c", "x", "-m", "clicky"], root, 10, comm="py (odd) name")
check("python -c ... -m clicky still counts as -m clicky", S.older_clicky_process(root, fake) == 15)
(fake / "15" / "cmdline").write_bytes(b"python3\0-m\0clickyx\0")
check("'-m clickyx' is not clicky", S.older_clicky_process(root, fake) is None)
entry(16, ["/usr/bin/python3.12", "-m", "clicky"], root, 999)
check("older python -m clicky in this repo is found", S.older_clicky_process(root, fake) == 16)
check("comm with spaces and ')' parses", S._start_ticks(fake / "15") == 10)

# --- real /proc: a fake 'clicky' package started before the checker ---
pkg = SCRATCH / "realrepo" / "clicky"; pkg.mkdir(parents=True)
(pkg / "__init__.py").write_text(""); (pkg / "__main__.py").write_text("import time; time.sleep(60)\n")
old = subprocess.Popen([sys.executable, "-m", "clicky"], cwd=pkg.parent)
time.sleep(0.3)
out = subprocess.run([sys.executable, "-c", textwrap.dedent(f"""
    import sys; sys.path.insert(0, {str(REPO)!r})
    from pathlib import Path
    from clicky.single_instance import older_clicky_process
    print(older_clicky_process(Path({str(pkg.parent)!r})))
""")], capture_output=True, text=True).stdout.strip()
check("real /proc: older copy in the repo is found", out == str(old.pid), out)
young = subprocess.run([sys.executable, "-c", textwrap.dedent(f"""
    import sys; sys.path.insert(0, {str(REPO)!r})
    from pathlib import Path
    from clicky.single_instance import older_clicky_process
    print(older_clicky_process(Path({str(SCRATCH / 'elsewhere')!r})))
""")], capture_output=True, text=True).stdout.strip()
check("real /proc: other folder finds nothing", young == "None", young)
old.kill(); old.wait()

# --- main() exits with 0 before building any window ---
import clicky.app as A
def no_qt(*a, **k):
    raise AssertionError("QApplication reached: a real Clicky would have started")
A.QApplication = no_qt
blocker = S.SingleInstance(lock); blocker.acquire()
try:
    rc = A.main(); check("main() returns 0 when the lock is held", rc == 0, rc)
except AssertionError as e:
    check("main() returns 0 when the lock is held", False, e)
os.close(blocker._fd)
A.older_clicky_process = lambda: 4242
try:
    rc = A.main(); check("main() returns 0 when an old-style copy runs", rc == 0, rc)
except AssertionError as e:
    check("main() returns 0 when an old-style copy runs", False, e)

print(f"\n{sum(PASS)}/{len(PASS)} passed")

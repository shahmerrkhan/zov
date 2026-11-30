"""Offline tests for the Xephyr test-desktop harness (xephyr_desk.py, plan-hands T1).

No Xephyr, X client, D-Bus call or real process starts here: refusal when :7 is in use, never
--replace, standalone flags, the isolated world (temp folders, copied xfwm4.xml, bus config that can
start only xfconfd), the fake link route, the window-ownership check and the marker sweep.
"""
import ast
import hashlib
import os
import shutil
import socket
import sys
import tempfile
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent / "live"  # xephyr_desk.py lives with the live suite
sys.path.insert(0, str(HERE))
STATE = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(tempfile.gettempdir())
SCRATCH = Path(tempfile.mkdtemp(prefix="xdesk-", dir=STATE))

import xephyr_desk as X  # noqa: E402

PASS = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))


def refused(fn, *a, **k):
    try:
        fn(*a, **k)
    except X.Refused as e:
        return str(e)
    return None


# ---------------------------------------------------------------- :7 in use
locks, socks = SCRATCH / "locks", SCRATCH / "socks"
locks.mkdir()
socks.mkdir()
prefix = f"\0clicky-offline-{uuid.uuid4().hex}/X"
free = X.display_in_use(7, locks, socks, prefix)
check("free display: nothing in use", free is None, free)
(locks / ".X7-lock").write_text("      4242\n")
check("lock file -> in use", "lock" in (X.display_in_use(7, locks, socks, prefix) or ""))
check("stale lock (dead pid) still counts as in use", X.display_in_use(7, locks, socks, prefix) is not None)
(locks / ".X7-lock").unlink()
(socks / "X7").write_text("")
check("socket file -> in use", "X7" in (X.display_in_use(7, locks, socks, prefix) or ""))
(socks / "X7").unlink()
srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
srv.bind(f"{prefix}7")
srv.listen(1)
check("abstract socket answering -> in use", "abstract" in (X.display_in_use(7, locks, socks, prefix) or ""))
srv.close()
check("X server answering (probe) -> in use",
      "answers" in (X.display_in_use(7, locks, socks, prefix, probe=lambda n: n == 7) or ""))
check("other display number in use does not block :7",
      X.display_in_use(7, locks, socks, prefix, probe=lambda n: n == 8) is None)

spawned = []


def recorder(argv, **kw):
    spawned.append(argv)
    raise AssertionError("must not spawn")


d = X.Desk(spawn=recorder, in_use=lambda: "/tmp/.X7-lock exists", root_parent=SCRATCH)
why = refused(d.start)
check("start refused when :7 in use", why is not None and "in use" in why, why)
check("refusal names 'never takes it over'", why is not None and "never takes it over" in why)
check("refused start spawned nothing", spawned == [] and d.argv_log == [])
check("refused start built no temp root", d.root is None)
check("refused start: launch also refused", refused(d.launch, "zenity") is not None)
check("refused start: stop is a no-op", d.stop() == {"killed_late": [], "left": [], "root_removed": False})

# ---------------------------------------------------------------- never --replace
bad = {
    "xfwm4 --replace": ["xfwm4", "--display=:7", "--replace"],
    "xfwm4 --replace=yes": ["xfwm4", "--display=:7", "--replace=yes"],
    "xfwm4 -r": ["xfwm4", "--display=:7", "-r"],
    "xfwm4 -cr (combined)": ["xfwm4", "--display=:7", "-cr"],
    "/usr/bin/xfwm4 --replace": ["/usr/bin/xfwm4", "--display=:7", "--replace"],
    "any WM --replace": ["openbox", "--replace"],
    "xfwm4 on :0": ["xfwm4", "--display=:0"],
    "xfwm4 without --display": ["xfwm4"],
    "Xephyr on :0": ["Xephyr", ":0", "-parent", "0x1"],
    "Xephyr on :8": ["Xephyr", ":8", "-parent", "0x1"],
    "Xephyr without the holder": ["Xephyr", ":7", "-screen", "1280x800"],
    "real xdg-open": ["xdg-open", "https://example.org"],
    "/usr/bin/xdg-open": ["/usr/bin/xdg-open", "https://example.org"],
    "gio open": ["gio", "open", "https://example.org"],
    "sensible-browser": ["sensible-browser", "https://example.org"],
    "empty": [],
}
for name, argv in bad.items():
    check(f"refused: {name}", refused(X.check_argv, argv) is not None)
good = {
    "xfwm4 as the harness runs it": ["xfwm4", "--display=:7", "--compositor=off", "--sm-client-disable"],
    "Xephyr as the harness runs it": ["Xephyr", ":7", "-parent", "0x3a00001", "-screen", "1280x800",
                                      "-nolisten", "tcp", "-noreset", "-no-host-grab", "-br"],
    "wmctrl": ["wmctrl", "-lp"],
}
for name, argv in good.items():
    check(f"allowed: {name}", refused(X.check_argv, argv) is None, refused(X.check_argv, argv))

src = (HERE / "xephyr_desk.py").read_text()
tree = ast.parse(src)
outside = []
for fn in ast.walk(tree):
    if isinstance(fn, ast.FunctionDef):
        for node in ast.walk(fn):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and "--replace" in node.value \
                    and fn.name != "check_argv":
                outside.append(fn.name)
check("'--replace' appears in code only inside the refusal check", outside == [], outside)
xfwm_lines = [ln for ln in src.splitlines() if '"xfwm4", f"--display' in ln]
check("the one xfwm4 command line has --display=:7 and no replace",
      len(xfwm_lines) == 1 and "replace" not in xfwm_lines[0] and "-r" not in xfwm_lines[0].split(), xfwm_lines)
check("every spawn goes through check_argv", src.count("check_argv(argv)") >= 2 and "self._popen(" in src
      and src.count("self._popen(") == 1)

# ---------------------------------------------------------------- the isolated world
real_xml = X.REAL_XFWM4_XML
real_before = (hashlib.sha256(real_xml.read_bytes()).hexdigest(), real_xml.stat().st_mtime_ns) if real_xml.is_file() else None
env_before = dict(os.environ)
d = X.Desk(spawn=recorder, in_use=lambda: None, root_parent=SCRATCH)
root = d.build_root()
check("temp root inside the given parent, harness prefix", root.parent == SCRATCH and root.name.startswith(X.ROOT_PREFIX))
copy = root / "config/xfce4/xfconf/xfce-perchannel-xml/xfwm4.xml"
if real_before:
    check("xfwm4.xml copied byte for byte", copy.read_bytes() == real_xml.read_bytes())
    check("your xfwm4.xml unchanged (hash and mtime)",
          (hashlib.sha256(real_xml.read_bytes()).hexdigest(), real_xml.stat().st_mtime_ns) == real_before)
    check("the copy is a separate file", copy.stat().st_ino != real_xml.stat().st_ino)
else:
    check("no xfwm4.xml on this machine: nothing copied", not copy.exists())
check("runtime folder is private (0700)", (root / "runtime").stat().st_mode & 0o777 == 0o700)
conf = (root / "session.conf").read_text()
check("bus config: no standard service folders", "standard_session_servicedirs" not in conf)
check("bus config: only the root's service folder", conf.count("<servicedir>") == 1
      and f"<servicedir>{root / 'services'}</servicedir>" in conf)
check("bus config: listens inside the root", f"unix:dir={root / 'runtime'}" in conf)
check("bus config: includes no system or local config", "<include" not in conf and "<includedir" not in conf)
services = sorted(p.name for p in (root / "services").iterdir())
check("bus can start only xfconfd", services == ["org.xfce.Xfconf.service"], services)
check("xfconf service runs the real xfconfd binary path",
      f"Exec={X.XFCONFD}" in (root / "services/org.xfce.Xfconf.service").read_text())
mime = (root / "config/mimeapps.list").read_text()
for m in ("text/html", "x-scheme-handler/http", "x-scheme-handler/https"):
    check(f"{m} opens with the fake link command", f"{m}=clicky-test-link.desktop" in mime)
desk_file = (root / "data/applications/clicky-test-link.desktop").read_text()
link = root / "bin/clicky-test-open-link"
check("link .desktop runs the fake link command", f"Exec={link} %u" in desk_file)
ls = link.read_text()
check("fake link command: new throwaway profile + --no-remote", "--no-remote --profile" in ls and "mktemp -d" in ls)
check("fake link command: accessibility on, X11", "GNOME_ACCESSIBILITY=1" in ls and "MOZ_ENABLE_WAYLAND=0" in ls)
check("fake link command never calls xdg-open", "xdg-open" not in ls.replace("Never calls the real xdg-open", ""))
check("fake link command refuses outside the world", "[ -n \"$CLICKY_TEST_ROOT\" ] || exit 3" in ls)
shim = (root / "bin/xdg-open").read_text()
check("xdg-open shim forwards to the fake link command", f'exec "{link}"' in shim)
check("scripts are executable", os.access(link, os.X_OK) and os.access(root / "bin/xdg-open", os.X_OK))
ujs = (root / "user.js").read_text()
check("user.js turns accessibility on", 'user_pref("accessibility.force_disabled", -1);' in ujs)
check("user.js: no default-browser check, no telemetry, no updates",
      all(f'user_pref("{k}", false);' in ujs for k in ("browser.shell.checkDefaultBrowser",
                                                       "datareporting.healthreport.uploadEnabled",
                                                       "app.update.auto", "app.normandy.enabled")))

env = d.world_env()
check("world env: no bus address before the world's bus exists", "DBUS_SESSION_BUS_ADDRESS" not in env)
for k in ("SESSION_MANAGER", "XAUTHORITY", "AT_SPI_BUS_ADDRESS", "WAYLAND_DISPLAY", "SSH_AUTH_SOCK",
          "GNOME_KEYRING_CONTROL", "DBUS_STARTER_ADDRESS", "XDG_SESSION_ID", "DESKTOP_STARTUP_ID",
          "GNOME_ACCESSIBILITY"):
    check(f"world env: {k} not passed in", k not in env)
for k in ("HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR"):
    check(f"world env: {k} inside the root", Path(env[k]).is_relative_to(root))
check("world env: DISPLAY=:7", env["DISPLAY"] == ":7")
check("world env: settings stay in memory (no dconf)", env["GSETTINGS_BACKEND"] == "memory")
check("world env: shim folder first on PATH", env["PATH"].split(":")[0] == str(root / "bin"))
check("world env: carries this run's marker", env[X.MARKER] == d.run_id)
check("world env: only allowlisted outside keys",
      set(env) - set(X.ENV_KEEP) <= {"HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME",
                                     "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "DISPLAY", "GSETTINGS_BACKEND",
                                     "GTK_USE_PORTAL", "GIO_USE_VFS", "GVFS_DISABLE_FUSE", "GTK_IM_MODULE",
                                     "QT_IM_MODULE", "XMODIFIERS", "GTK_MODULES", "BROWSER",
                                     "CLICKY_TEST_ROOT", X.MARKER}, sorted(set(env) - set(X.ENV_KEEP)))
d.bus = f"unix:path={root / 'runtime'}/bus-x"
check("world env: the world's own bus once it exists", d.world_env()["DBUS_SESSION_BUS_ADDRESS"] == d.bus)
check("harness's own environment untouched", dict(os.environ) == env_before)
check("_spawn refuses a process without the marker",
      refused(d._spawn, ["wmctrl", "-l"], {"PATH": "/usr/bin"}) is not None and spawned == [])

# ---------------------------------------------------------------- standalone flags
for app, flag in (("terminal", "--disable-server"), ("firefox", "--no-remote"), ("xed", "--standalone")):
    argv = X.scratch_argv(app, root)
    check(f"{app} starts with {flag}", flag in argv, argv)
    check(f"{app} command passes the scratch check", refused(X.check_scratch_argv, app, argv, root) is None)
ff = X.scratch_argv("firefox", root, "file:///x.html")
prof = Path(ff[ff.index("--profile") + 1])
check("firefox profile is a new folder inside the root", prof.is_dir() and prof.is_relative_to(root / "profiles"))
check("firefox profile has the user.js", (prof / "user.js").read_text() == ujs)
ff2 = X.scratch_argv("firefox", root)
check("each firefox gets its own profile", ff2[ff2.index("--profile") + 1] != str(prof))
check("zenity has no server to join (no flag needed)", X.scratch_argv("zenity", root, "--info")[0] == "zenity")
check("unknown scratch app refused", refused(X.scratch_argv, "opera", root) is not None)
check("chrome refused as a scratch app", refused(X.scratch_argv, "chrome", root) is not None)
check("firefox without --no-remote refused",
      refused(X.check_scratch_argv, "firefox", ["firefox", "--profile", str(prof)], root) is not None)
check("firefox with your real profile refused",
      refused(X.check_scratch_argv, "firefox", ["firefox", "--no-remote", "--profile",
                                                str(Path.home() / ".mozilla/firefox/x.default")], root) is not None)
check("firefox without --profile refused",
      refused(X.check_scratch_argv, "firefox", ["firefox", "--no-remote"], root) is not None)
check("terminal without --disable-server refused",
      refused(X.check_scratch_argv, "terminal", ["xfce4-terminal"], root) is not None)
check("xed without --standalone refused", refused(X.check_scratch_argv, "xed", ["xed", "a.txt"], root) is not None)

# ---------------------------------------------------------------- ownership and the sweep
ME = os.getpid()
UID = os.getuid()


class FakeProc:
    def __init__(self, table):
        self.t = table  # pid -> dict(ppid, ticks, env, uid, cmd)

    def pids(self):
        return list(self.t)

    def stat(self, pid):
        r = self.t.get(pid)
        return (r["ppid"], r["ticks"]) if r else None

    def environ(self, pid):
        return self.t.get(pid, {}).get("env", {})

    def cmdline(self, pid):
        return self.t.get(pid, {}).get("cmd", [])

    def uid(self, pid):
        return self.t.get(pid, {}).get("uid")

    def now_ticks(self):
        return 1000


class FakePopen:
    def __init__(self, pid):
        self.pid = pid


def desk_with(table, rows):
    dd = X.Desk(spawn=recorder, proc=FakeProc(table), in_use=lambda: None, root_parent=SCRATCH)
    dd.start_ticks = 1000
    dd.preexisting = {111: 50}
    dd.windows = lambda: rows
    return dd


def proc_row(ppid=ME, ticks=1200, run=None, uid=UID):
    return {"ppid": ppid, "ticks": ticks, "env": {X.MARKER: run} if run else {}, "uid": uid, "cmd": ["app"]}


dd = desk_with({}, [])
run = dd.run_id
dd.proc.t.update({500: proc_row(run=run)})
s = X.Scratch("zenity", FakePopen(500), ["zenity"], 1200)
s.wids = [0x700001]
dd.scratch.append(s)
dd.windows = lambda: [(0x700001, 0, 500, "Form")]
check("own window, own child, own marker -> owned", dd.owned(0x700001) == (True, ""), dd.owned(0x700001))
check("window never recorded -> not owned", dd.owned(0x700099)[0] is False)
dd.windows = lambda: []
check("window gone -> not owned", dd.owned(0x700001) == (False, "the window is gone"))
dd.windows = lambda: [(0x700001, 0, 501, "Form")]
check("window now belongs to another pid -> not owned", "changed" in dd.owned(0x700001)[1])
dd.windows = lambda: [(0x700001, 0, 500, "Form")]
dd.proc.t[500] = proc_row(ppid=1, run=run)
check("process not the harness's child -> not owned", "child" in dd.owned(0x700001)[1])
dd.proc.t[500] = proc_row(ticks=1300, run=run)
check("pid reused (start time differs) -> not owned", "start time" in dd.owned(0x700001)[1])
dd.proc.t[500] = proc_row(ticks=900, run=run)
s.start_ticks = 900
check("process started before the harness -> not owned", "start time" in dd.owned(0x700001)[1])
s.start_ticks = 1200
dd.proc.t[500] = proc_row(run="another-run")
check("another run's marker -> not owned", "marker" in dd.owned(0x700001)[1])
dd.proc.t[500] = proc_row(run=None)
check("no marker -> not owned", "marker" in dd.owned(0x700001)[1])
del dd.proc.t[500]
check("process gone -> not owned", dd.owned(0x700001) == (False, "the process is gone"))
dd.proc.t[111] = proc_row(ticks=50, run=run)
s2 = X.Scratch("xed", FakePopen(111), ["xed"], 50)
s2.wids = [0x700002]
dd.scratch.append(s2)
dd.windows = lambda: [(0x700002, 0, 111, "x")]
check("pid that existed before the start -> not owned", "existed before" in dd.owned(0x700002)[1])
check("require_owned raises for a foreign window", refused(dd.require_owned, 0x700002) is not None)
check("moving a foreign window refused", refused(dd.move_to_workspace, 0x700002, 1) is not None)
dd.proc.t[500] = proc_row(run=run)
dd.windows = lambda: [(0x700001, 0, 500, "Form")]
dd.workspace_count = lambda: 4
check("moving to a workspace that doesn't exist refused", "does not exist" in (refused(dd.move_to_workspace, 0x700001, 4) or ""))
check("moving to workspace -1 refused", refused(dd.move_to_workspace, 0x700001, -1) is not None)

table = {601: proc_row(run=run), 602: proc_row(run="other"), 603: proc_row(), 604: proc_row(run=run, uid=UID + 1)}
fp = FakeProc(table)
check("sweep for this run: only its own marked processes", X.marked(fp, run) == [601], X.marked(fp, run))
check("sweep for any run: marked processes, yours only", sorted(X.marked(fp)) == [601, 602], X.marked(fp))
check("unmarked processes never swept", 603 not in X.marked(fp))
real_marked = X.marked(X.Proc())
check("no test-world process is running now", real_marked == [], real_marked)

shutil.rmtree(SCRATCH, ignore_errors=True)
check("scratch folder removed", not SCRATCH.exists())
print(f"\n{sum(PASS)}/{len(PASS)} passed")

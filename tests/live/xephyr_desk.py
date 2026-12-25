"""Xephyr test desktop on :7 for the hands steps (plan-hands T1). Test-only, never part of Clicky.

What it builds (plan section 7, R20, S8, S13):
- display :7, 1280x800, refused if :7 is in use in any way; xfwm4 started with --display=:7, never --replace;
  the workspace count and names come from a byte copy of your xfwm4.xml and are never changed.
- one temporary root holding HOME, XDG_CONFIG/DATA/CACHE/STATE/RUNTIME, profiles and pages;
- its own D-Bus session (dbus-run-session with a config that can start only xfconfd), so xfwm4's
  xfconfd reads and writes only the copied xfwm4.xml;
- its own accessibility bus (at-spi-bus-launcher started inside that session, DISPLAY=:7);
- the Xephyr window drawn inside a holder window that never takes focus and takes no keyboard
  input (WM_HINTS input=False, _NET_WM_USER_TIME=0), so your keys never reach :7;
- scratch apps only with their standalone flag (xfce4-terminal --disable-server, firefox --no-remote
  --profile <tmp>, xed --standalone, zenity); the scratch Firefox has accessibility on
  (GNOME_ACCESSIBILITY=1 in its own environment + the pref in its throwaway user.js);
- links go to a fake link command that opens a new scratch Firefox, never the real xdg-open;
- every process it starts carries CLICKY_TEST_WORLD=<run id>; stop() ends them, sweeps any that
  carry the marker, deletes the root and reports anything that had to be killed late.

Nothing here writes a setting outside the temporary root. The environment of the world is built
from a short allowlist, so your session's D-Bus, session manager, keyring, ssh agent and Wayland
addresses never reach it.

CLI: `python xephyr_desk.py --sweep` lists (and with --yes ends) processes left by a crashed run.
"""
from __future__ import annotations

import hashlib
import os
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

DISPLAY_NUM = 7
SIZE = (1280, 800)
MARKER = "CLICKY_TEST_WORLD"
ROOT_PREFIX = "clicky-xephyr-"
REAL_XFWM4_XML = Path.home() / ".config/xfce4/xfconf/xfce-perchannel-xml/xfwm4.xml"
XFCONFD = "/usr/lib/x86_64-linux-gnu/xfce4/xfconf/xfconfd"
ATSPI_LAUNCHER = "/usr/libexec/at-spi-bus-launcher"
ENV_KEEP = ("PATH", "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE", "LC_MESSAGES", "LC_NUMERIC", "LC_TIME",
            "LC_COLLATE", "LC_MONETARY", "USER", "LOGNAME", "SHELL", "TERM", "TZ",
            "XDG_DATA_DIRS", "XDG_CONFIG_DIRS")
HOLDER_TITLE = "Clicky test desktop :7 (no keyboard)"


class Refused(Exception):
    """The harness will not do this (display in use, a forbidden argument, not its own window...)."""


# ---------------------------------------------------------------- display in use
def display_in_use(num=DISPLAY_NUM, lock_dir="/tmp", sock_dir="/tmp/.X11-unix",
                   abstract_prefix="\0/tmp/.X11-unix/X", probe=None):
    """Why display `num` is taken, or None when it's free. A stale lock counts as taken."""
    lock = Path(lock_dir) / f".X{num}-lock"
    if lock.exists():
        return f"{lock} exists"
    sock = Path(sock_dir) / f"X{num}"
    if sock.exists():
        return f"{sock} exists"
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.settimeout(1)
        s.connect(f"{abstract_prefix}{num}")
        return f"something answers on the abstract socket for :{num}"
    except OSError:
        pass
    finally:
        s.close()
    if probe is not None and probe(num):
        return f"an X server answers on :{num}"
    return None


def _xdpyinfo_answers(num):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "DISPLAY": f":{num}"}
    try:
        return subprocess.run(["xdpyinfo", "-display", f":{num}"], check=False, env=env, capture_output=True,
                              timeout=3).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# ---------------------------------------------------------------- argument checks
STANDALONE = {  # scratch app -> the flag that keeps it from joining an instance on your desktop
    "terminal": ("xfce4-terminal", "--disable-server"),
    "firefox": ("firefox", "--no-remote"),
    "xed": ("xed", "--standalone"),
    "zenity": ("zenity", None),  # zenity has no server: every run is its own process
}


def check_argv(argv):
    """Refuse an argument list the harness must never run. Called on every spawn."""
    if not argv:
        raise Refused("empty command")
    prog = os.path.basename(argv[0])
    for a in argv[1:]:
        if a == "--replace" or a.startswith("--replace="):
            raise Refused(f"{prog}: --replace is never used")
        if prog == "xfwm4" and (a == "-r" or (a.startswith("-") and not a.startswith("--") and "r" in a)):
            raise Refused("xfwm4: -r (replace) is never used")
    if argv[0] in ("xdg-open", "/usr/bin/xdg-open", "sensible-browser", "x-www-browser", "gio"):
        raise Refused(f"{argv[0]}: links go only to the fake link command")
    if prog == "xfwm4" and f"--display=:{DISPLAY_NUM}" not in argv:
        raise Refused(f"xfwm4 only with --display=:{DISPLAY_NUM}")
    if prog == "Xephyr" and (len(argv) < 2 or argv[1] != f":{DISPLAY_NUM}"):
        raise Refused(f"Xephyr only on :{DISPLAY_NUM}")
    if prog == "Xephyr" and "-parent" not in argv:
        raise Refused("Xephyr only inside the no-focus holder (-parent)")


def scratch_argv(app, root, *args):
    """The command line for a scratch app, standalone flag first."""
    if app not in STANDALONE:
        raise Refused(f"{app!r} is not a scratch app")
    root = Path(root)
    if app == "terminal":
        return ["xfce4-terminal", "--disable-server", "--working-directory", str(root / "home"), *args]
    if app == "xed":
        return ["xed", "--standalone", *args]
    if app == "zenity":
        return ["zenity", *args]
    profile = Path(tempfile.mkdtemp(prefix="ff-", dir=root / "profiles"))
    shutil.copy(root / "user.js", profile / "user.js")
    return ["firefox", "--no-remote", "--profile", str(profile), *args]


def check_scratch_argv(app, argv, root):
    """Every scratch launch carries its standalone flag; Firefox's profile lies inside the root."""
    prog, flag = STANDALONE[app]
    if os.path.basename(argv[0]) != prog:
        raise Refused(f"{app}: expected {prog}")
    if flag and flag not in argv:
        raise Refused(f"{app}: {flag} missing")
    if app == "firefox":
        i = argv.index("--profile") if "--profile" in argv else -1
        if i < 0 or not Path(argv[i + 1]).resolve().is_relative_to(Path(root).resolve()):
            raise Refused("firefox: --profile must be a throwaway profile inside the test root")


FIREFOX_PREFS = {
    "accessibility.force_disabled": -1,  # -1 = accessibility always on
    "browser.shell.checkDefaultBrowser": False,
    "browser.shell.didSkipDefaultBrowserCheckOnFirstRun": True,
    "browser.aboutwelcome.enabled": False,
    "trailhead.firstrun.didSeeAboutWelcome": True,
    "browser.startup.homepage_override.mstone": "ignore",
    "startup.homepage_welcome_url": "",
    "startup.homepage_welcome_url.additional": "",
    "browser.startup.page": 0,
    "browser.newtabpage.enabled": False,
    "browser.sessionstore.resume_from_crash": False,
    "browser.tabs.warnOnClose": False,
    "browser.uitour.enabled": False,
    "datareporting.policy.dataSubmissionEnabled": False,
    "datareporting.policy.firstRunURL": "",
    "datareporting.healthreport.uploadEnabled": False,
    "toolkit.telemetry.reportingpolicy.firstRun": False,
    "toolkit.telemetry.enabled": False,
    "app.update.auto": False,
    "app.normandy.enabled": False,
    "extensions.update.enabled": False,
    "browser.safebrowsing.malware.enabled": False,
    "browser.safebrowsing.phishing.enabled": False,
    "browser.safebrowsing.downloads.remote.enabled": False,
    "network.captive-portal-service.enabled": False,
    "network.connectivity-service.enabled": False,
    "browser.region.network.url": "",
    "widget.use-xdg-desktop-portal.file-picker": 0,
    "widget.use-xdg-desktop-portal.mime-handler": 0,
    "widget.use-xdg-desktop-portal.open-uri": 0,
}


def user_js():
    def val(v):
        if isinstance(v, bool):
            return "true" if v else "false"
        return str(v) if isinstance(v, int) else '"' + v + '"'
    return "".join(f'user_pref("{k}", {val(v)});\n' for k, v in FIREFOX_PREFS.items())


DBUS_CONF = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <keep_umask/>
  <listen>unix:dir={runtime}</listen>
  <auth>EXTERNAL</auth>
  <servicedir>{services}</servicedir>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
"""

LINK_SCRIPT = """#!/bin/sh
# Fake link command of the Xephyr test desktop: opens the URL in a NEW scratch Firefox
# (throwaway profile, --no-remote, accessibility on). Never calls the real xdg-open.
set -e
[ -n "$CLICKY_TEST_ROOT" ] || exit 3
printf '%s\\n' "$1" >> "$CLICKY_TEST_ROOT/links.log"
p=$(mktemp -d "$CLICKY_TEST_ROOT/profiles/link-XXXXXX")
cp "$CLICKY_TEST_ROOT/user.js" "$p/user.js"
GNOME_ACCESSIBILITY=1 MOZ_ENABLE_WAYLAND=0 exec firefox --no-remote --profile "$p" "$1"
"""

LINK_DESKTOP = """[Desktop Entry]
Type=Application
Name=Clicky test link opener
Exec={script} %u
NoDisplay=true
MimeType=text/html;x-scheme-handler/http;x-scheme-handler/https;
"""

START_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>{title}</title></head>
<body><h1>Scratch page</h1><button id="b1">Scratch button</button>
<a href="#x">Scratch link</a> <input aria-label="Scratch box" value=""></body></html>
"""


# ---------------------------------------------------------------- /proc
class Proc:
    """Read-only view of /proc (swappable in the offline suite)."""

    def pids(self):
        return [int(p) for p in os.listdir("/proc") if p.isdigit()]

    def stat(self, pid):
        """(ppid, start ticks) or None when the process is gone."""
        try:
            raw = Path(f"/proc/{pid}/stat").read_text()
        except OSError:
            return None
        rest = raw[raw.rindex(")") + 2:].split()
        return int(rest[1]), int(rest[19])

    def environ(self, pid):
        try:
            raw = Path(f"/proc/{pid}/environ").read_bytes()
        except OSError:
            return {}
        out = {}
        for item in raw.split(b"\0"):
            k, _, v = item.partition(b"=")
            if k:
                out[k.decode(errors="replace")] = v.decode(errors="replace")
        return out

    def cmdline(self, pid):
        try:
            return [a.decode(errors="replace") for a in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0") if a]
        except OSError:
            return []

    def uid(self, pid):
        try:
            return os.stat(f"/proc/{pid}").st_uid
        except OSError:
            return None

    def now_ticks(self):
        return int(float(Path("/proc/uptime").read_text().split()[0]) * os.sysconf("SC_CLK_TCK"))


def marked(proc, marker_value=None):
    """Pids of your own processes that carry the test-world marker (any run, or one run)."""
    me = os.getuid()
    out = []
    for pid in proc.pids():
        if pid == os.getpid() or proc.uid(pid) != me:
            continue
        v = proc.environ(pid).get(MARKER)
        if v is not None and (marker_value is None or v == marker_value):
            out.append(pid)
    return out


# ---------------------------------------------------------------- the desk
class Scratch:
    def __init__(self, app, popen, argv, start_ticks):
        self.app, self.popen, self.argv, self.start_ticks = app, popen, argv, start_ticks
        self.pid = popen.pid
        self.wids = []


class Desk:
    def __init__(self, spawn=subprocess.Popen, proc=None, in_use=None, root_parent=None, log=None):
        self._popen = spawn
        self.proc = proc or Proc()
        self._in_use = in_use or (lambda: display_in_use(DISPLAY_NUM, probe=_xdpyinfo_answers))
        self.root_parent = root_parent
        self.log = log or (lambda msg: print("  desk: " + msg, flush=True))
        self.run_id = uuid.uuid4().hex
        self.root = None
        self.argv_log = []      # every command the harness started, in order
        self.children = {}      # pid -> start ticks of every process the harness started
        self.scratch = []       # Scratch apps
        self.preexisting = set()
        self.start_ticks = None
        self.bus = None
        self._keeper = self._holder = self._xephyr = self._xfwm = self._atspi = None
        self.holder_wid = None
        self._popens = []
        self.started = False

    # -- world -------------------------------------------------------------
    def build_root(self):
        """Create the temporary root, copied xfwm4.xml, bus config, link command. No process starts."""
        self.root = Path(tempfile.mkdtemp(prefix=ROOT_PREFIX, dir=self.root_parent))
        r = self.root
        for d in ("home", "config/xfce4/xfconf/xfce-perchannel-xml", "data/applications", "cache",
                  "state", "runtime", "profiles", "pages", "files", "bin", "services"):
            (r / d).mkdir(parents=True, exist_ok=True)
        os.chmod(r / "runtime", 0o700)
        if REAL_XFWM4_XML.is_file():
            shutil.copyfile(REAL_XFWM4_XML, r / "config/xfce4/xfconf/xfce-perchannel-xml/xfwm4.xml")
        (r / "services/org.xfce.Xfconf.service").write_text(
            f"[D-BUS Service]\nName=org.xfce.Xfconf\nExec={XFCONFD}\n")
        (r / "session.conf").write_text(DBUS_CONF.format(runtime=r / "runtime", services=r / "services"))
        (r / "user.js").write_text(user_js())
        script = r / "bin/clicky-test-open-link"
        script.write_text(LINK_SCRIPT)
        shim = r / "bin/xdg-open"
        shim.write_text(f'#!/bin/sh\n# test-desktop shim: links go to the fake link command\nexec "{script}" "$@"\n')
        for f in (script, shim):
            f.chmod(0o755)
        (r / "data/applications/clicky-test-link.desktop").write_text(LINK_DESKTOP.format(script=script))
        mime = "[Default Applications]\n" + "".join(
            f"{m}=clicky-test-link.desktop\n" for m in ("text/html", "x-scheme-handler/http", "x-scheme-handler/https"))
        (r / "config/mimeapps.list").write_text(mime)
        (r / "files/scratch.txt").write_text("Scratch file for the Xephyr test desktop.\n")
        return r

    def world_env(self, display=f":{DISPLAY_NUM}", **extra):
        """Environment for every process of the test world, built from an allowlist."""
        r = self.root
        env = {k: os.environ[k] for k in ENV_KEEP if k in os.environ}
        env.update({
            "PATH": f"{r / 'bin'}:{env.get('PATH', '/usr/bin:/bin')}",
            "HOME": str(r / "home"),
            "XDG_CONFIG_HOME": str(r / "config"),
            "XDG_DATA_HOME": str(r / "data"),
            "XDG_CACHE_HOME": str(r / "cache"),
            "XDG_STATE_HOME": str(r / "state"),
            "XDG_RUNTIME_DIR": str(r / "runtime"),
            "DISPLAY": display,
            "GSETTINGS_BACKEND": "memory",
            "GTK_USE_PORTAL": "0",
            "GIO_USE_VFS": "local",
            "GVFS_DISABLE_FUSE": "1",
            "GTK_IM_MODULE": "gtk-im-context-simple",
            "QT_IM_MODULE": "simple",
            "XMODIFIERS": "@im=none",
            "GTK_MODULES": "gail:atk-bridge",
            "BROWSER": str(r / "bin/clicky-test-open-link"),
            "CLICKY_TEST_ROOT": str(r),
            MARKER: self.run_id,
        })
        if self.bus:
            env["DBUS_SESSION_BUS_ADDRESS"] = self.bus
        env.update(extra)
        return env

    def _spawn(self, argv, env, **kw):
        check_argv(argv)
        if env.get(MARKER) != self.run_id:
            raise Refused("every test-world process carries the marker")
        self.argv_log.append(list(argv))
        p = self._popen(argv, env=env, stdin=kw.pop("stdin", subprocess.DEVNULL),
                        stdout=kw.pop("stdout", subprocess.DEVNULL), stderr=kw.pop("stderr", subprocess.DEVNULL),
                        cwd=str(self.root), **kw)
        st = self.proc.stat(p.pid)
        self.children[p.pid] = st[1] if st else None
        self._popens.append(p)
        return p

    def run_in_world(self, argv, timeout=10, **extra):
        """Run a short read-only tool inside the world (wmctrl, xprop, gdbus...) and return it."""
        check_argv(argv)
        return subprocess.run(argv, check=False, env=self.world_env(**extra), capture_output=True, text=True,
                              timeout=timeout, cwd=str(self.root))

    # -- start -------------------------------------------------------------
    def start(self):
        why = self._in_use()
        if why:
            raise Refused(f":{DISPLAY_NUM} is in use ({why}); the test desktop never takes it over")
        self.start_ticks = self.proc.now_ticks()
        self.preexisting = {pid: (self.proc.stat(pid) or (0, 0))[1] for pid in self.proc.pids()}
        self.build_root()
        self.started = True
        try:
            self._start_bus()
            self._start_x()
            self._start_atspi()
            self._start_wm()
        except BaseException:
            self.stop()
            raise
        return self

    def _wait(self, what, cond, timeout, proc=None):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return
            if proc is not None and proc.poll() is not None:
                raise Refused(f"{what}: the process ended (code {proc.returncode})")
            time.sleep(0.1)
        raise Refused(f"{what}: not ready within {timeout} s")

    def _start_bus(self):
        addr_file = self.root / "bus-address"
        self._keeper = self._spawn(
            ["dbus-run-session", f"--config-file={self.root / 'session.conf'}", "--", "sh", "-c",
             'printf "%s" "$DBUS_SESSION_BUS_ADDRESS" > "$1.tmp" && mv "$1.tmp" "$1" && exec cat >/dev/null',
             "sh", str(addr_file)], self.world_env(), stdin=subprocess.PIPE)
        self._wait("own D-Bus session", addr_file.exists, 10, self._keeper)
        self.bus = addr_file.read_text().strip()
        if str(self.root / "runtime") not in self.bus:
            raise Refused("the test bus is not inside the test root")
        self.log("own D-Bus session up")

    def _start_x(self):
        w, h = SIZE
        real_x = {"DISPLAY": os.environ.get("DISPLAY", ":0")}
        if os.environ.get("XAUTHORITY"):
            real_x["XAUTHORITY"] = os.environ["XAUTHORITY"]
        self._holder = self._spawn([sys.executable, str(Path(__file__).resolve()), "--holder", str(w), str(h)],
                                   self.world_env(**real_x), stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        ready, _, _ = select.select([self._holder.stdout], [], [], 10)
        line = self._holder.stdout.readline().decode().strip() if ready else ""
        if not line.startswith("0x"):
            raise Refused("the no-focus holder window did not open")
        self.holder_wid = line
        self._xephyr = self._spawn(["Xephyr", f":{DISPLAY_NUM}", "-parent", line, "-screen", f"{w}x{h}",
                                    "-nolisten", "tcp", "-noreset", "-no-host-grab", "-br"],
                                   self.world_env(**real_x))
        self._wait("Xephyr", lambda: _xdpyinfo_answers(DISPLAY_NUM), 15, self._xephyr)
        lock = Path(f"/tmp/.X{DISPLAY_NUM}-lock")
        owner = lock.read_text().strip() if lock.exists() else ""
        if owner != str(self._xephyr.pid):
            raise Refused(f":{DISPLAY_NUM} is not held by the harness's Xephyr (lock says {owner!r})")
        self.log(f"Xephyr up on :{DISPLAY_NUM} inside holder {line}")

    def _start_atspi(self):
        self._atspi = self._spawn([ATSPI_LAUNCHER, "--launch-immediately"], self.world_env())
        has = lambda: "true" in self.run_in_world(
            ["gdbus", "call", "--session", "--dest", "org.freedesktop.DBus", "--object-path",
             "/org/freedesktop/DBus", "--method", "org.freedesktop.DBus.NameHasOwner", "org.a11y.Bus"]).stdout
        self._wait("accessibility bus", has, 10, self._atspi)
        self.run_in_world(["gdbus", "call", "--session", "--dest", "org.a11y.Bus", "--object-path",
                           "/org/a11y/bus", "--method", "org.freedesktop.DBus.Properties.Set",
                           "org.a11y.Status", "IsEnabled", "<true>"])
        self.log("own accessibility bus up")

    def wm_running(self):
        out = self.run_in_world(["xprop", "-root", "_NET_SUPPORTING_WM_CHECK"]).stdout
        return "window id" in out

    def _start_wm(self):
        if self.wm_running():
            raise Refused(f"a window manager already runs on :{DISPLAY_NUM}; never replaced")
        self._xfwm = self._spawn(["xfwm4", f"--display=:{DISPLAY_NUM}", "--compositor=off",
                                  "--sm-client-disable"], self.world_env())
        self._wait("xfwm4", self.wm_running, 15, self._xfwm)
        self._wait("workspaces", lambda: self.workspace_count() > 0, 5, self._xfwm)
        self.log(f"xfwm4 up, {self.workspace_count()} workspaces")

    # -- reading :7 ----------------------------------------------------------
    def workspace_count(self):
        out = self.run_in_world(["xprop", "-root", "_NET_NUMBER_OF_DESKTOPS"]).stdout
        try:
            return int(out.rsplit("=", 1)[1])
        except (IndexError, ValueError):
            return 0

    def windows(self):
        """[(wid as int, workspace, pid, title)] of the windows managed on :7."""
        out = self.run_in_world(["wmctrl", "-lp"]).stdout
        rows = []
        for line in out.splitlines():
            parts = line.split(None, 4)
            if len(parts) >= 4:
                rows.append((int(parts[0], 16), int(parts[1]), int(parts[2]), parts[4] if len(parts) > 4 else ""))
        return rows

    # -- scratch apps --------------------------------------------------------
    def launch(self, app, *args, timeout=40, extra_env=None):
        """Start a scratch app inside :7 and wait for its first window. Returns the Scratch."""
        if not self.started or self._xfwm is None:
            raise Refused("the test desktop is not running")
        argv = scratch_argv(app, self.root, *args)
        check_scratch_argv(app, argv, self.root)
        env = dict(extra_env or {})
        if app == "firefox":
            env.update(GNOME_ACCESSIBILITY="1", MOZ_ENABLE_WAYLAND="0")
        return self._track(app, argv, env, timeout)

    def open_link(self, url, via_shim=False, timeout=40):
        """Open a link the way the test world does: the fake link command (or the xdg-open shim)."""
        cmd = self.root / "bin" / ("xdg-open" if via_shim else "clicky-test-open-link")
        return self._track("firefox", [str(cmd), url], {}, timeout)

    def _track(self, app, argv, env, timeout):
        before = {w[0] for w in self.windows()}
        p = self._spawn(argv, self.world_env(**env))
        s = Scratch(app, p, argv, self.children.get(p.pid))
        self.scratch.append(s)

        def mine():
            s.wids = [w[0] for w in self.windows() if w[2] == p.pid and w[0] not in before]
            return bool(s.wids)
        self._wait(f"{app} window", mine, timeout, p)
        return s

    def owned(self, wid):
        """(True, "") only when `wid` is on :7 now, was recorded at its launch, and its process is a
        child this harness started (same start time, after the harness started, carrying the marker)."""
        s = next((s for s in self.scratch if wid in s.wids), None)
        if s is None:
            return False, "the window was not opened by this harness"
        row = next((w for w in self.windows() if w[0] == wid), None)
        if row is None:
            return False, "the window is gone"
        pid = row[2]
        if pid != s.pid:
            return False, "the window's process changed"
        st = self.proc.stat(pid)
        if st is None:
            return False, "the process is gone"
        ppid, ticks = st
        if ppid != os.getpid():
            return False, "the process is not the harness's child"
        if pid in self.preexisting and self.preexisting[pid] == ticks:
            return False, "the process existed before the harness started"
        if ticks != s.start_ticks or self.start_ticks is None or ticks < self.start_ticks:
            return False, "the process start time does not match the launch"
        if self.proc.environ(pid).get(MARKER) != self.run_id:
            return False, "the process does not carry this run's marker"
        return True, ""

    def require_owned(self, wid):
        ok, why = self.owned(wid)
        if not ok:
            raise Refused(f"window {wid:#x}: {why}")

    def move_to_workspace(self, wid, n):
        """Move one of the harness's own windows to workspace n (0-based) and read it back."""
        self.require_owned(wid)
        if not 0 <= n < self.workspace_count():
            raise Refused(f"workspace {n} does not exist (count never changes)")
        self.run_in_world(["wmctrl", "-i", "-r", hex(wid), "-t", str(n)])
        end = time.monotonic() + 3
        while time.monotonic() < end:
            if any(w[0] == wid and w[1] == n for w in self.windows()):
                return True
            time.sleep(0.1)
        return False

    # -- stop ----------------------------------------------------------------
    def _end(self, pids, grace=5.0):
        for pid in pids:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        end = time.monotonic() + grace
        left = list(pids)
        while left and time.monotonic() < end:
            self._reap()
            left = [pid for pid in left if self._alive(pid)]
            time.sleep(0.1)
        for pid in left:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        return left

    def _reap(self):
        for p in self._popens:
            poll = getattr(p, "poll", None)
            if poll is not None:
                poll()

    def _alive(self, pid):
        st = self.proc.stat(pid)
        if st is None:
            return False
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except OSError:
            return False
        return state != "Z"

    def stop(self):
        """End everything the harness started. Returns a report dict."""
        report = {"killed_late": [], "left": [], "root_removed": False}
        if not self.started:
            return report
        self._end([s.pid for s in self.scratch])
        for p in (self._xfwm, self._atspi, self._xephyr):
            if p is not None:
                self._end([p.pid])
        for p in (self._holder, self._keeper):
            if p is not None and p.stdin:
                try:
                    p.stdin.close()
                except OSError:
                    pass
        for p in (self._holder, self._keeper):
            if p is not None:
                try:
                    p.wait(5)
                except subprocess.TimeoutExpired:
                    self._end([p.pid])
        time.sleep(0.5)
        self._reap()
        late = marked(self.proc, self.run_id)
        if late:
            report["killed_late"] = [(pid, " ".join(self.proc.cmdline(pid))[:80]) for pid in late]
            self._end(late, grace=3)
        report["left"] = [pid for pid in marked(self.proc, self.run_id) if self._alive(pid)]
        if self.root and self.root.name.startswith(ROOT_PREFIX) and self.root.is_dir():
            shutil.rmtree(self.root, ignore_errors=True)
            report["root_removed"] = not self.root.exists()
        self.started = False
        return report

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.last_report = self.stop()
        return False


# ---------------------------------------------------------------- your keyboard and mouse (read only)
IDLE_NEEDED_S = 10  # a live run starts only once you have been still this long
IDLE_WAIT_MAX_S = 300
_idle_display = None


def idle_s():
    global _idle_display
    from Xlib import display
    from Xlib.ext import screensaver  # noqa: F401

    if _idle_display is None:
        _idle_display = display.Display()
    return _idle_display.screen().root.screensaver_query_info().idle / 1000.0


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ---------------------------------------------------------------- holder (runs on your display)
def holder_main(w, h):
    """A window that never takes focus and takes no keyboard input; prints its id, waits for EOF."""
    from Xlib import X, Xatom, Xutil, display

    d = display.Display()
    s = d.screen()
    win = s.root.create_window(0, 0, w, h, 0, s.root_depth, X.InputOutput, X.CopyFromParent,
                               background_pixel=s.black_pixel, event_mask=X.StructureNotifyMask)
    win.set_wm_name(HOLDER_TITLE)
    win.set_wm_class("clicky-xephyr-holder", "ClickyXephyrHolder")
    win.set_wm_hints(flags=Xutil.InputHint, input=0)
    win.set_wm_normal_hints(flags=Xutil.PMinSize | Xutil.PMaxSize, min_width=w, min_height=h,
                            max_width=w, max_height=h)
    win.change_property(d.intern_atom("_NET_WM_USER_TIME"), Xatom.CARDINAL, 32, [0])
    win.change_property(d.intern_atom("_NET_WM_PID"), Xatom.CARDINAL, 32, [os.getpid()])
    win.map()
    d.sync()
    print(hex(win.id), flush=True)
    while True:
        r, _, _ = select.select([sys.stdin, d.fileno()], [], [], 1)
        if sys.stdin in r and not sys.stdin.buffer.read1(4096):
            break
        while d.pending_events():
            ev = d.next_event()
            if ev.type == X.DestroyNotify and ev.window.id == win.id:
                return
    win.destroy()
    d.sync()


def _sweep(yes):
    proc = Proc()
    pids = marked(proc)
    for pid in pids:
        print(pid, " ".join(proc.cmdline(pid))[:100])
    if yes:
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
    print(f"{len(pids)} test-world process(es)" + (" ended" if yes and pids else ""))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--holder"]:
        holder_main(int(sys.argv[2]), int(sys.argv[3]))
    elif sys.argv[1:2] == ["--sweep"]:
        _sweep("--yes" in sys.argv)
    else:
        print(__doc__)

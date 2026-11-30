"""By-hand Xephyr suite (plan-hands S7): only when :7 is free; never in run_all, make or Clicky.

T1 checks: the test desktop starts on :7 in its own D-Bus session, temp folders and accessibility bus,
inside a holder window that never takes focus; scratch windows on 2 workspaces, each proven to be
the harness's own child; the scratch Firefox lists elements through Clicky's helper; links reach a
scratch Firefox only; a second start is refused while :7 is in use; stop leaves nothing; and your
real session's xfconf, window-manager, keyboard, D-Bus and browser state is the same before and after.

Usage: .venv/bin/python xephyr_hands.py [repo] <state dir>  (or tests/live/run_live.sh)
"""
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import xephyr_desk as X

REPO = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]  # default: the repo holding tests/live/
HELPER = REPO / "clicky/writing/atspi_helper.py"
BROWSERS = {"firefox", "firefox-bin", "opera", "chrome", "google-chrome", "chromium", "chromium-browser", "brave"}
IDLE_NEEDED_S = 10
IDLE_WAIT_MAX_S = 300
ATSPI_APPS = ("import gi,json;gi.require_version('Atspi','2.0');from gi.repository import Atspi;"
              "d=Atspi.get_desktop(0);c=[d.get_child_at_index(i) for i in range(d.get_child_count())];"
              "print(json.dumps([a.get_process_id() for a in c if a]))")

PASS, INTR = [], []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""), flush=True)
    PASS.append(bool(cond))


def interrupted(name, extra=""):
    print(f"INTR {name}: interrupted by user" + (f"  [{extra}]" if extra else ""), flush=True)
    INTR.append(name)


def run(argv, timeout=10):
    """A read-only tool on YOUR session (xfconf-query, xprop, wmctrl, busctl...)."""
    try:
        return subprocess.run(argv, check=False, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"<{e.__class__.__name__}>"


_idle_display = None


def idle_s():
    global _idle_display
    from Xlib import display
    from Xlib.ext import screensaver  # noqa: F401

    if _idle_display is None:
        _idle_display = display.Display()
    return _idle_display.screen().root.screensaver_query_info().idle / 1000.0


# ---------------------------------------------------------------- your real session (read only)
def xfconf_all():
    out = {}
    for ch in [ln.strip() for ln in run(["xfconf-query", "-l"]).splitlines()[1:] if ln.strip()]:
        out[ch] = run(["xfconf-query", "-c", ch, "-lv"])
    return out


def xfconf_files():
    d = Path.home() / ".config/xfce4/xfconf/xfce-perchannel-xml"
    return {p.name: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
            for p in sorted(d.glob("*")) if p.is_file()}


def procs_named(names, proc):
    rows = {}
    for pid in proc.pids():
        # Chromium browsers rewrite their argv into one space-separated string: split it again.
        words = " ".join(proc.cmdline(pid)).split()
        if not words or os.path.basename(words[0]) not in names:
            continue
        if X.MARKER in proc.environ(pid):
            continue
        st = proc.stat(pid)
        rows[pid] = (st[1] if st else None, os.path.basename(words[0]), any(a.startswith("--type=") for a in words))
    return rows


def bus_names():
    """{name: pid} on your session bus (busctl, read only)."""
    names = {}
    for ln in run(["busctl", "--user", "list", "--no-legend", "--no-pager"]).splitlines():
        parts = ln.split()
        if len(parts) >= 2:
            names[parts[0]] = parts[1]
    return names


def real_windows():
    rows = {}
    for ln in run(["wmctrl", "-lp"]).splitlines():
        parts = ln.split(None, 4)
        if len(parts) >= 4:
            rows[int(parts[0], 16)] = (int(parts[2]), parts[4] if len(parts) > 4 else "")
    return rows


def focus_now():
    return (run(["xprop", "-root", "_NET_ACTIVE_WINDOW"]).strip(), run(["xdotool", "getwindowfocus"]).strip())


def snapshot(proc):
    browsers = procs_named(BROWSERS, proc)
    bpids = set(browsers)
    wins = real_windows()
    return {
        "xfconf": xfconf_all(),
        "xfconf_files": xfconf_files(),
        "root_props": run(["xprop", "-root", "_NET_NUMBER_OF_DESKTOPS", "_NET_DESKTOP_NAMES",
                           "_NET_DESKTOP_GEOMETRY", "_NET_DESKTOP_LAYOUT", "_NET_SUPPORTING_WM_CHECK"]),
        "wm": procs_named({"xfwm4"}, proc),
        "xfconfd": procs_named({"xfconfd"}, proc),
        "keyboard": (run(["setxkbmap", "-query"]), hashlib.sha256(run(["xmodmap", "-pke"]).encode()).hexdigest()),
        "bus": bus_names(),
        "browser_main": {p: v for p, v in browsers.items() if not v[2]},
        "browser_windows": {w: v for w, v in wins.items() if v[0] in bpids},
    }


def compare(name, a, b, keys=None):
    diff = [k for k in (keys or set(a) | set(b)) if a.get(k) != b.get(k)]
    return diff


# ---------------------------------------------------------------- H2: seeing
PROBE = HERE / "xephyr_see_probe.py"
PY = REPO / ".venv/bin/python"


def probe(desk, tag):
    out = desk.root / f"see-{tag}.jpg"
    raw = desk.run_in_world([str(PY), str(PROBE), str(REPO), str(out)], timeout=90).stdout
    try:
        return json.loads(raw.strip().splitlines()[-1]), out
    except (ValueError, IndexError):
        return {"refused": f"no answer: {raw[-200:]}"}, out


def see_checks(desk, zen, xed, term, ff):
    from PIL import Image
    sys.path.insert(0, str(REPO))
    from clicky.hands import marks as M

    for s in (zen, xed, term):
        ok, why = desk.owned(s.wids[0])
        if not ok:
            check(f"H2: {s.app} is the harness's own window before acting on :7", False, why)
            return
    desk.run_in_world(["wmctrl", "-i", "-a", hex(zen.wids[0])])
    end = time.monotonic() + 5
    while time.monotonic() < end and hex(zen.wids[0])[2:] not in desk.run_in_world(
            ["xprop", "-root", "_NET_ACTIVE_WINDOW"]).stdout:
        time.sleep(0.1)
    def placed():  # what observe could move: window, workspace, process (titles change on their own)
        return sorted(w[:3] for w in desk.windows())
    before_rows = placed()
    before_titles = sorted(desk.windows())
    before_active = desk.run_in_world(["xprop", "-root", "_NET_ACTIVE_WINDOW"]).stdout
    got, shot = {}, None
    end = time.monotonic() + 30
    while time.monotonic() < end:  # zenity's accessibility tree can take a moment to appear
        got, shot = probe(desk, "form")
        if got.get("elements") or "refused" in got:
            break
        time.sleep(1)
    check("H2: the probe ran inside :7 only", "refused" not in got, got.get("refused"))
    if "refused" in got:
        return
    after_rows = placed()
    after_active = desk.run_in_world(["xprop", "-root", "_NET_ACTIVE_WINDOW"]).stdout
    check("H2: observe moved nothing on :7 (windows, workspaces, active window)",
          after_rows == before_rows and after_active == before_active,
          (set(before_rows) ^ set(after_rows), before_active.strip()[-24:], after_active.strip()[-24:],
           [t for t in set(before_titles) ^ set(sorted(desk.windows()))][:4]))
    check("H2: workspace count and current workspace", (got["workspaces"], got["workspace"])
          == (desk.workspace_count(), 0), (got["workspaces"], got["workspace"]))
    ws = {w[0]: w[1] for w in desk.windows()}
    seen = {w[0]: w for w in got["windows"]}
    for s in (zen, xed, term, ff):
        wid = s.wids[0]
        check(f"H2: list_windows gives {s.app} its workspace ({ws.get(wid)})",
              wid in seen and seen[wid][1] == ws.get(wid), seen.get(wid, [None, None])[:3])
    check("H2: the zenity form is the active window", got["active"] == zen.wids[0], (got["active"], zen.wids[0]))
    els = got["elements"]
    names = [e[2] for e in els]
    boxes = [e for e, k in zip(els, got["kinds"]) if k == "box"]
    check("H2: `elements` on the zenity form lists its two fields", len(boxes) >= 2, [(e[1], e[2]) for e in els])
    check("H2: `elements` on the zenity form lists its OK and Cancel buttons",
          {"OK", "Cancel"} <= {n.replace("_", "") for n in names}, names)
    check("H2: numbers run 1..N in reading order", [e[0] for e in els] == list(range(1, len(els) + 1))
          and [(e[3][1], e[3][0]) for e in els] == sorted((e[3][1], e[3][0]) for e in els))
    check("H2: no note when all was read", got["note"] == "", got["note"])
    img = Image.open(shot).convert("RGB") if shot.exists() else None
    check("H2: the marked screenshot is the 1280x800 test screen", img is not None and img.size == (1280, 800))
    if img is not None and els:
        bad = []
        for n, _, _, box in els:
            x0, y0, x1, y1 = M.badge_box(n, tuple(box), (0, 0), img.size)
            cx, cy = M.centre(tuple(box))
            px = [img.getpixel((x, y)) for x in (x0 + 1, x1 - 2) for y in (y0 + 1, y1 - 2)]
            fill = all(sum(abs(a - b) for a, b in zip(p, M.BADGE)) <= 90 for p in px)
            centred = abs((x0 + x1) / 2 - cx) <= 1 and abs((y0 + y1) / 2 - cy) <= 1
            if not (fill and centred):
                bad.append((n, px[0]))
        check(f"H2: all {len(els)} badges sit on their element centres (pixel)", bad == [], bad[:4])

    # a sticky window and a minimized one, made on :7 by the harness (its own windows only)
    desk.run_in_world(["wmctrl", "-i", "-r", hex(xed.wids[0]), "-b", "add,sticky"])
    desk.run_in_world(["xdotool", "windowminimize", str(term.wids[0])])
    time.sleep(1.0)
    got2, _ = probe(desk, "states")
    seen2 = {w[0]: w for w in got2.get("windows", [])}
    check("H2: a sticky window reads workspace -1", seen2.get(xed.wids[0], [0, None])[1] == -1,
          seen2.get(xed.wids[0], [None, None])[:2])
    check("H2: a minimized window reads minimized", seen2.get(term.wids[0], [0, 0, False])[2] is True)
    check("H2: the others read not minimized", all(not seen2[s.wids[0]][2] for s in (zen, xed, ff) if s.wids[0] in seen2))
    desk.run_in_world(["wmctrl", "-i", "-r", hex(xed.wids[0]), "-b", "remove,sticky"])


# ---------------------------------------------------------------- run
def main():
    proc = X.Proc()
    why = X.display_in_use(X.DISPLAY_NUM, probe=X._xdpyinfo_answers)
    if why:
        print(f"REFUSED: :{X.DISPLAY_NUM} is in use ({why}); nothing was started.")
        print("\n0/0 passed")
        return 2
    left = X.marked(proc)
    if left:
        print(f"REFUSED: {len(left)} process(es) from an earlier test world still run "
              "(python xephyr_desk.py --sweep lists them)")
        return 2

    waited = 0.0
    while idle_s() < IDLE_NEEDED_S:
        if waited >= IDLE_WAIT_MAX_S:
            print(f"STOPPED: you were not idle for {IDLE_NEEDED_S} s within {IDLE_WAIT_MAX_S} s; nothing started.")
            return 3
        time.sleep(1)
        waited += 1
    print(f"Starting the test desktop on :{X.DISPLAY_NUM} now (a black 1280x800 window appears; it takes no keys).",
          flush=True)

    before = snapshot(proc)
    focus_before = focus_now()
    seen = run(["pgrep", "-x", "opera|chrome|firefox|chromium"]).split()
    check("the browser watch sees each browser main process you have running",
          {int(p) for p in seen} <= set(procs_named(BROWSERS, proc))
          and (not seen or before["browser_main"]), (len(seen), sorted(before["browser_main"])))
    if before["browser_main"]:
        print(f"  watching {len(before['browser_main'])} browser main process(es), "
              f"{len(before['browser_windows'])} browser window(s) on your desktop", flush=True)
    t_start = time.monotonic()
    real_wm_pids = set(before["wm"])
    desk = X.Desk()
    try:
        desk.start()
        root = desk.root
        check("started on :7, lock held by the harness's Xephyr",
              Path("/tmp/.X7-lock").read_text().strip() == str(desk._xephyr.pid))
        hints = run(["xprop", "-id", desk.holder_wid, "WM_HINTS", "_NET_WM_USER_TIME", "WM_NAME"])
        check("holder window takes no keyboard input", "input or input focus: False" in hints, hints.strip()[:120])
        check("holder window asks not to be focused on map", "_NET_WM_USER_TIME(CARDINAL) = 0" in hints)
        time.sleep(1.0)
        f = focus_now()
        if f == focus_before:
            check("your focus did not move when the test desktop opened", True)
        elif idle_s() < time.monotonic() - t_start:
            interrupted("your focus did not move when the test desktop opened")
        else:
            check("your focus did not move when the test desktop opened", False, f"{focus_before} -> {f}")

        # window manager
        check("your window manager was not replaced", set(procs_named({"xfwm4"}, proc))
              >= real_wm_pids and before["root_props"] == run(["xprop", "-root", "_NET_NUMBER_OF_DESKTOPS",
              "_NET_DESKTOP_NAMES", "_NET_DESKTOP_GEOMETRY", "_NET_DESKTOP_LAYOUT", "_NET_SUPPORTING_WM_CHECK"]))
        check("xfwm4 on :7 is the harness's child", desk._xfwm.pid not in real_wm_pids
              and proc.stat(desk._xfwm.pid)[0] == os.getpid()
              and proc.environ(desk._xfwm.pid).get(X.MARKER) == desk.run_id)
        check("no xfwm4 ever started with --replace", all("--replace" not in a and "-r" not in a
                                                           for a in desk.argv_log if "xfwm4" in a[0]), desk.argv_log)
        n7 = desk.workspace_count()
        real_n = int(before["root_props"].split("_NET_NUMBER_OF_DESKTOPS(CARDINAL) = ")[1].split()[0])
        check("workspaces on :7 come from the copied xfwm4.xml", n7 == real_n, (n7, real_n))
        q = desk.run_in_world(["xfconf-query", "-c", "xfwm4", "-p", "/general/workspace_count"]).stdout.strip()
        check("the world's xfconf reads the copy", q == str(real_n), q)

        # own D-Bus session
        check("the world's bus lives inside the temp root", str(root / "runtime") in desk.bus)
        listed = desk.run_in_world(["gdbus", "call", "--session", "--dest", "org.freedesktop.DBus",
                                    "--object-path", "/org/freedesktop/DBus", "--method",
                                    "org.freedesktop.DBus.ListNames"]).stdout
        check("the world's bus has its own xfconfd and accessibility bus",
              "org.xfce.Xfconf" in listed and "org.a11y.Bus" in listed)
        pid_out = desk.run_in_world(["gdbus", "call", "--session", "--dest", "org.freedesktop.DBus",
                                     "--object-path", "/org/freedesktop/DBus", "--method",
                                     "org.freedesktop.DBus.GetConnectionUnixProcessID", "org.xfce.Xfconf"]).stdout
        try:
            xpid = int(pid_out.split("uint32")[1].strip(" ,)\n"))
        except (IndexError, ValueError):
            xpid = -1
        check("the world's xfconfd is not yours and carries the marker",
              xpid not in before["xfconfd"] and proc.environ(xpid).get(X.MARKER) == desk.run_id, (xpid, pid_out[:60]))
        check("the world's xfconfd runs with the temp config folder",
              proc.environ(xpid).get("XDG_CONFIG_HOME") == str(root / "config"))

        # own accessibility bus
        a7 = desk.run_in_world(["gdbus", "call", "--session", "--dest", "org.a11y.Bus", "--object-path",
                                "/org/a11y/bus", "--method", "org.a11y.Bus.GetAddress"]).stdout
        real_has = "true" in run(["gdbus", "call", "--session", "--dest", "org.freedesktop.DBus", "--object-path",
                                  "/org/freedesktop/DBus", "--method", "org.freedesktop.DBus.NameHasOwner",
                                  "org.a11y.Bus"])
        areal = run(["gdbus", "call", "--session", "--dest", "org.a11y.Bus", "--object-path", "/org/a11y/bus",
                     "--method", "org.a11y.Bus.GetAddress"]) if real_has else "(none running)"
        check("the world's accessibility bus is its own", str(root) in a7 and a7 != areal, a7.strip()[:90])

        # scratch windows
        (root / "pages/start.html").write_text(X.START_PAGE.format(title="Scratch start"))
        (root / "pages/link.html").write_text(X.START_PAGE.format(title=f"Scratch link {desk.run_id[:8]}"))
        zen = desk.launch("zenity", "--forms", "--title", "Scratch form", "--add-entry", "Name", "--add-entry", "Email")
        xed = desk.launch("xed", str(root / "files/scratch.txt"))  # scratch_argv adds --standalone
        term = desk.launch("terminal", "--title", "Scratch terminal")
        ff = desk.launch("firefox", f"file://{root / 'pages/start.html'}", timeout=60)
        for s in (zen, xed, term, ff):
            check(f"{s.app}: started with its standalone flag", X.check_scratch_argv(s.app, s.argv, root) is None,
                  s.argv[:3])
        check("firefox: GNOME_ACCESSIBILITY=1 in its own environment only",
              proc.environ(ff.pid).get("GNOME_ACCESSIBILITY") == "1" and "GNOME_ACCESSIBILITY" not in os.environ
              and proc.environ(zen.pid).get("GNOME_ACCESSIBILITY") is None)
        check("move firefox to workspace 2 (read back)", desk.move_to_workspace(ff.wids[0], 1))
        check("move the terminal to workspace 2 (read back)", desk.move_to_workspace(term.wids[0], 1))
        rows = desk.windows()
        out = desk.run_in_world(["wmctrl", "-l"]).stdout
        on = {w[1] for w in rows}
        check("scratch windows visible to `DISPLAY=:7 wmctrl -l`, on 2 workspaces",
              len(out.splitlines()) >= 3 and on == {0, 1}, out.strip().replace("\n", " | ")[:200])
        for s in (zen, xed, term, ff):
            for wid in s.wids:
                ok, why = desk.owned(wid)
                check(f"{s.app} window {wid:#x}: the harness's own child", ok, why)
        strangers = [w for w in rows if not desk.owned(w[0])[0]]
        check("no window on :7 that the harness did not start", strangers == [], strangers)
        check("the user's processes never own a :7 window",
              all(w[2] not in desk.preexisting for w in rows))

        # H2: seeing, read only (Clicky's Desktop.observe run inside :7 by xephyr_see_probe.py)
        see_checks(desk, zen, xed, term, ff)

        # Firefox through Clicky's helper
        got, end = {}, time.monotonic() + 30
        while time.monotonic() < end:
            raw = desk.run_in_world(["/usr/bin/python3", "-I", str(HELPER), "buttons", str(ff.pid)], timeout=20).stdout
            try:
                got = json.loads(raw)
            except ValueError:
                got = {}
            if got.get("ok") and any(b.get("name") == "Scratch button" for b in got.get("buttons", [])):
                break
            time.sleep(1)
        names = [b.get("name") for b in got.get("buttons", [])]
        check("scratch Firefox lists elements through the helper", bool(got.get("ok") and names), names[:6])
        check("the page's own button is among them", "Scratch button" in names, names[:12])
        apps = desk.run_in_world(["/usr/bin/python3", "-I", "-c", ATSPI_APPS], timeout=20).stdout
        try:
            apids = json.loads(apps)
        except ValueError:
            apids = []
        check("the world's accessibility tree shows only test-world apps",
              bool(apids) and all(proc.environ(p).get(X.MARKER) == desk.run_id for p in apids), apids)
        check("none of your apps (Opera, Clicky...) is in the world's accessibility tree",
              not (set(apids) & set(before["browser_main"])) and all(p not in desk.preexisting for p in apids))

        # bus isolation while the world runs
        during = bus_names()
        from_world = [n for n, p in during.items() if p.isdigit() and proc.environ(int(p)).get(X.MARKER)]
        check("your session's D-Bus has no connection from the test world", from_world == [], from_world)
        new_named = sorted(n for n in set(during) - set(before["bus"]) if not n.startswith(":"))
        check("your session's D-Bus gained no well-known name", new_named == [], new_named)

        # links
        b_main, b_wins = before["browser_main"], before["browser_windows"]
        # read-only query; the harness refuses to spawn `gio` itself (no `gio open`)
        mime = subprocess.run(["gio", "mime", "x-scheme-handler/https"], check=False, capture_output=True, text=True,
                           env=desk.world_env(), timeout=10).stdout
        check("inside :7, https links open with the fake link command", "clicky-test-link.desktop" in mime,
              mime.strip()[:100])
        link_url = f"file://{root / 'pages/link.html'}"
        l1 = desk.open_link(link_url)
        l2 = desk.open_link(link_url + "#shim", via_shim=True)
        for s, how in ((l1, "fake link command"), (l2, "xdg-open shim")):
            ok, why = desk.owned(s.wids[0])
            check(f"link via the {how} reached a scratch Firefox (harness's own child)", ok, why)
            prof = s.popen and proc.cmdline(s.pid)
            check(f"link via the {how}: throwaway profile inside the root, --no-remote",
                  "--no-remote" in prof and any(a.startswith(str(root / "profiles")) for a in prof), prof[:5])
        logged = (root / "links.log").read_text().split()
        check("both links logged by the fake link command", logged == [link_url, link_url + "#shim"], logged)
        time.sleep(2)
        titles = [w[3] for w in desk.windows() if w[0] in l1.wids + l2.wids]
        check("the link page is showing in the scratch Firefox", any(desk.run_id[:8] in t for t in titles), titles)
        a_main = procs_named(BROWSERS, proc)
        a_main = {p: v for p, v in a_main.items() if not v[2]}
        check("no other browser process started", a_main == b_main, (sorted(b_main), sorted(a_main)))
        bp = set(procs_named(BROWSERS, proc))
        a_wins = {w: v for w, v in real_windows().items() if v[0] in bp}
        if set(a_wins) != set(b_wins) or a_wins != b_wins:
            if idle_s() < time.monotonic() - t_start:
                interrupted("no browser on your desktop gained a window or tab (titles unchanged)")
            else:
                check("no browser on your desktop gained a window or tab (titles unchanged)", False,
                      (len(b_wins), len(a_wins)))
        else:
            check("no browser on your desktop gained a window or tab (titles unchanged)", True)

        # second start refused while :7 is in use
        other = X.Desk()
        why2 = None
        try:
            other.start()
            other.stop()
        except X.Refused as e:
            why2 = str(e)
        check("a second start is refused while :7 is in use", why2 is not None and "in use" in why2, why2)
        check("the refused start ran nothing", other.argv_log == [] and other.root is None)
        check("the running test desktop is untouched", len(desk.windows()) == len(rows) + 2)

        during_x = xfconf_all()
        check("your xfconf settings unchanged while the world runs", during_x == before["xfconf"],
              [k for k in before["xfconf"] if during_x.get(k) != before["xfconf"][k]])
    finally:
        holder = desk.holder_wid
        report = desk.stop()

    # after stop
    check("stop: nothing had to be killed late", report["killed_late"] == [], report["killed_late"])
    check("stop: no test-world process left", report["left"] == [] and X.marked(proc) == [], report["left"])
    pg = run(["pgrep", "-af", "Xephyr|xfwm4 --display=:7|clicky-xephyr-"])
    check("pgrep: no Xephyr, xfwm4 on :7 or scratch app", pg.strip() == "", pg.strip())
    check("stop: :7 lock and socket gone", not Path("/tmp/.X7-lock").exists() and not Path("/tmp/.X11-unix/X7").exists())
    check("stop: temp root and profiles deleted", report["root_removed"])
    check("stop: holder window gone from your desktop", "BadWindow" in subprocess.run(
        ["xprop", "-id", holder or "0x0", "WM_NAME"], check=False, capture_output=True, text=True).stderr)

    time.sleep(1)
    after = snapshot(proc)
    xd = compare("xfconf", before["xfconf"], after["xfconf"])
    check(f"all {len(before['xfconf'])} xfconf channels byte-identical before and after (incl. xfwm4)",
          xd == [] and "xfwm4" in before["xfconf"], xd)
    check(f"all {len(before['xfconf_files'])} xfconf files unchanged (hash and mtime)",
          before["xfconf_files"] == after["xfconf_files"], compare("f", before["xfconf_files"], after["xfconf_files"]))
    check("your workspaces, names, layout and WM identity unchanged", before["root_props"] == after["root_props"])
    check("your window manager: same process", before["wm"] == after["wm"], (before["wm"], after["wm"]))
    check("your xfconfd: same process", before["xfconfd"] == after["xfconfd"])
    check("your keyboard layout and key map unchanged", before["keyboard"] == after["keyboard"])
    newb = sorted(n for n in set(after["bus"]) - set(before["bus"]) if not n.startswith(":"))
    check("your session's D-Bus: no new well-known name after the run", newb == [], newb)
    check("your browsers: same main processes", before["browser_main"] == after["browser_main"])
    f2 = focus_now()
    if f2 != focus_before and idle_s() < time.monotonic() - t_start:
        interrupted("your focus is where it was before the run")
    else:
        check("your focus is where it was before the run", f2 == focus_before, (focus_before, f2))

    print(f"\n{sum(PASS)}/{len(PASS)} passed" + (f", {len(INTR)} interrupted by user" if INTR else ""))
    return 0 if all(PASS) else 1


if __name__ == "__main__":
    sys.exit(main())

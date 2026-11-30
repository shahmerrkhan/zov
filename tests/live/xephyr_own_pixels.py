"""Privacy B2 by hand, on the Xephyr test desktop :7 only (plan-privacy §8 B2, S57, S58).

- xfwm4 on :7 is started with its `--compositor=on` launch flag (never xfconf-query); the copied
  xfwm4.xml is byte-identical before and after, and your own xfwm4.xml is untouched.
- Own-pixels self-test: two zenity windows, one partly covering the other. The covered window's
  named pixmap holds its own pixels and none of the covering window's.
- The colour depth of zenity, xed, xfce4-terminal and the scratch Firefox is printed.
- The exact window match (S33, 4 px) on each real window: the helper's frame vs X11's.
Read only towards your session: nothing is typed or clicked anywhere; windows are moved only on :7.
Usage: python xephyr_own_pixels.py [repo]
"""
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent

if len(sys.argv) > 1 and sys.argv[1] == "--probe":
    # ---- runs INSIDE :7 only (through Desk.run_in_world) -------------------------------------
    if os.environ.get("DISPLAY") != ":7" or not os.environ.get("CLICKY_TEST_WORLD"):
        print(json.dumps({"refused": "not inside the :7 test world"}))
        sys.exit(2)
    repo, mode, args = sys.argv[2], sys.argv[3], sys.argv[4:]
    sys.path.insert(0, repo)
    os.environ.setdefault("GEMINI_API_KEY", "fake")
    from PIL import Image
    from Xlib import X, display

    from clicky.acting import windows as WIN
    from clicky.privacy import check as C

    d = display.Display()
    tree = WIN.x_tree(d)
    by_client = {t.client_id: t for t in tree if t.client_id}
    if mode == "depths":
        print(json.dumps({wid: by_client[int(wid)].depth if int(wid) in by_client else None for wid in args}))
        sys.exit(0)
    if mode == "frames":  # args: wid pid wid pid ...
        out = {}
        for wid, pid in zip(args[::2], args[1::2]):
            t = by_client.get(int(wid))
            helper, end = {}, time.monotonic() + 30
            while time.monotonic() < end:
                raw = subprocess.run(["/usr/bin/python3", "-I", os.path.join(repo, "clicky/writing/atspi_helper.py"),
                                      "elements", pid], capture_output=True, text=True, timeout=20).stdout
                try:
                    helper = json.loads(raw)
                except ValueError:
                    helper = {}
                if helper.get("ok") and helper.get("complete") and helper.get("frame"):
                    break
                time.sleep(1)
            box = C.client_box(t) if t else None
            frame = helper.get("frame")
            whole = (t.x, t.y, t.width, t.height) if t else None
            out[wid] = {"confirmed": C.confirmed(helper, t.pid if t else None, t.title if t else None, (box, whole)),
                        "helper_ok": helper.get("ok"), "complete": helper.get("complete"),
                        "pid_same": helper.get("pid") == (t.pid if t else None),
                        "title_same": (helper.get("window") or "").strip() == ((t.title or "").strip() if t else None),
                        "x11_box": box, "helper_frame": frame,
                        "x11_frame": [t.x, t.y, t.width, t.height] if t else None,
                        "frame_delta": [a - b for a, b in zip(frame, [t.x, t.y, t.width, t.height])] if frame and t else None,
                        "delta": [a - b for a, b in zip(frame, box)] if frame and box else None}
        print(json.dumps(out))
        sys.exit(0)
    # mode == "pixels": args: back_wid front_wid
    back, front = by_client[int(args[0])], by_client[int(args[1])]
    frames = [back, front]
    before = C.read_compositor(d, frames)
    after = C.read_compositor(d, frames)
    path, proven = C.choose_path(before, after)
    imgs = C.read_own_pixels(d, frames)
    root = d.screen().root
    g = root.get_geometry()
    raw = root.get_image(0, 0, g.width, g.height, X.ZPixmap, 0xFFFFFFFF)
    screen = Image.frombytes("RGB", (g.width, g.height), raw.data, "raw", "BGRX")
    res = {"owner": before.owner is not None if before else None, "path": path, "proven": proven,
           "read": imgs is not None}
    if imgs is not None:
        ox0, oy0 = max(back.x, front.x), max(back.y, front.y)
        ox1, oy1 = min(back.x + back.width, front.x + front.width), min(back.y + back.height, front.y + front.height)
        n = same_front = same_back_screen = same_front_screen = 0
        for y in range(oy0, oy1, 3):
            for x in range(ox0, ox1, 3):
                s = screen.getpixel((x, y))
                b = imgs[back.frame_id].getpixel((x - back.x, y - back.y))
                f = imgs[front.frame_id].getpixel((x - front.x, y - front.y))
                n += 1
                same_front += b == f
                same_back_screen += b == s
                same_front_screen += f == s
        # outside the overlap the back window's own pixels match the screen
        m = outside_same = 0
        for y in range(back.y, back.y + back.height, 5):
            for x in range(back.x, back.x + back.width, 5):
                if ox0 <= x < ox1 and oy0 <= y < oy1:
                    continue
                m += 1
                outside_same += imgs[back.frame_id].getpixel((x - back.x, y - back.y)) == screen.getpixel((x, y))
        res.update(overlap_samples=n, back_equals_front=same_front / max(n, 1),
                   back_equals_screen_in_overlap=same_back_screen / max(n, 1),
                   front_equals_screen_in_overlap=same_front_screen / max(n, 1),
                   back_outside_equals_screen=outside_same / max(m, 1))
    print(json.dumps(res))
    sys.exit(0)

# ---- the harness side (your session) ---------------------------------------------------------
sys.path.insert(0, str(HERE))
import xephyr_desk as X  # noqa: E402
from xephyr_hands import IDLE_NEEDED_S, IDLE_WAIT_MAX_S, idle_s  # noqa: E402

REPO = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]  # default: the repo holding tests/live/
PY = REPO / ".venv/bin/python"
PASS = []


def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""), flush=True)
    PASS.append(bool(cond))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class CompositingDesk(X.Desk):
    """The harness's test desktop, with xfwm4's compositor switched on by its launch flag only."""
    copied_sha_before = None

    def _start_wm(self):
        if self.wm_running():
            raise X.Refused(f"a window manager already runs on :{X.DISPLAY_NUM}; never replaced")
        self.copied = self.root / "config/xfce4/xfconf/xfce-perchannel-xml/xfwm4.xml"
        self.copied_sha_before = sha(self.copied)
        self._xfwm = self._spawn(["xfwm4", f"--display=:{X.DISPLAY_NUM}", "--compositor=on",
                                  "--sm-client-disable"], self.world_env())
        self._wait("xfwm4", self.wm_running, 15, self._xfwm)
        self._wait("workspaces", lambda: self.workspace_count() > 0, 5, self._xfwm)
        self.log("xfwm4 up with its compositor on")


def probe(desk, *args, timeout=90):
    out = desk.run_in_world([str(PY), str(Path(__file__).resolve()), "--probe", str(REPO), *args],
                            timeout=timeout).stdout
    try:
        return json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {"error": out[-300:]}


def main():
    why = X.display_in_use(X.DISPLAY_NUM, probe=X._xdpyinfo_answers)
    if why:
        print(f"REFUSED: :{X.DISPLAY_NUM} is in use ({why}); nothing was started.\n0/0 passed")
        return 2
    if X.marked(X.Proc()):
        print("REFUSED: processes from an earlier test world still run (xephyr_desk.py --sweep)\n0/0 passed")
        return 2
    waited = 0
    while idle_s() < IDLE_NEEDED_S:
        if waited >= IDLE_WAIT_MAX_S:
            print("STOPPED: you were not idle long enough; nothing started.")
            return 3
        time.sleep(1)
        waited += 1
    print(f"Starting the test desktop on :{X.DISPLAY_NUM} now (a black window appears; it takes no keys).", flush=True)
    real_sha = sha(X.REAL_XFWM4_XML)
    real_cmd = subprocess.run(["xfconf-query", "-c", "xfwm4", "-p", "/general/use_compositing"],
                              capture_output=True, text=True).stdout
    desk = CompositingDesk()
    try:
        desk.start()
        check("xfwm4 on :7 started with --compositor=on, never --replace, never xfconf-query",
              any(a[0] == "xfwm4" and "--compositor=on" in a for a in desk.argv_log)
              and not any("xfconf-query" in a[0] for a in desk.argv_log), [a[:3] for a in desk.argv_log])
        root = desk.root
        (root / "pages/start.html").write_text(X.START_PAGE.format(title="Scratch start"))
        zb =desk.launch("zenity", "--text-info", "--title", "Scratch back",
                         "--filename", str(root / "user.js"), "--width", "520", "--height", "420")
        zf = desk.launch("zenity", "--color-selection", "--title", "Scratch front")
        xed = desk.launch("xed", str(root / "user.js"))
        term = desk.launch("terminal", "--title", "Scratch terminal")
        ff = desk.launch("firefox", f"file://{root / 'pages/start.html'}", timeout=60)
        for s, geom in ((xed, "0,700,20,500,400"), (term, "0,700,420,500,350"), (ff, "0,20,450,640,340"),
                        (zb, "0,40,40,520,420"), (zf, "0,300,220,500,400")):
            desk.require_owned(s.wids[0])
            desk.run_in_world(["wmctrl", "-i", "-r", hex(s.wids[0]), "-e", geom])
        for s in (zb, zf):  # back above the (maximized) Firefox, then front on top (inside :7 only)
            desk.require_owned(s.wids[0])
            desk.run_in_world(["wmctrl", "-i", "-a", hex(s.wids[0])])
            time.sleep(0.7)
        time.sleep(2.0)

        got = probe(desk, "pixels", str(zb.wids[0]), str(zf.wids[0]))
        check("compositor owner present on :7", got.get("owner") is True, got)
        check("mask path on :7: own pixels, opaque proven", (got.get("path"), got.get("proven")) == ("own_pixels", True), got)
        check("own pixels were read for both windows", got.get("read") is True, got)
        if got.get("read"):
            check("the covered window's pixmap holds its own pixels, not the covering window's "
                  "(overlap: back ≠ front)", got["back_equals_front"] < 0.5, round(got["back_equals_front"], 3))
            check("in the overlap the screen shows the front window, and the back pixmap differs from it",
                  got["front_equals_screen_in_overlap"] > 0.95 and got["back_equals_screen_in_overlap"] < 0.5,
                  (round(got["front_equals_screen_in_overlap"], 3), round(got["back_equals_screen_in_overlap"], 3)))
            check("outside the overlap the back pixmap equals the screen", got["back_outside_equals_screen"] > 0.95,
                  round(got["back_outside_equals_screen"], 3))

        apps = {"zenity": zb, "xed": xed, "xfce4-terminal": term, "firefox": ff}
        depths = probe(desk, "depths", *[str(s.wids[0]) for s in apps.values()])
        print("  colour depth: " + ", ".join(f"{a} {depths.get(str(s.wids[0]))}" for a, s in apps.items()), flush=True)
        check("depths read for all four apps", all(depths.get(str(s.wids[0])) for s in apps.values()), depths)

        args = []
        for s in apps.values():
            args += [str(s.wids[0]), str(s.pid)]
        frames = probe(desk, "frames", *args, timeout=200)
        for a, s in apps.items():
            r = frames.get(str(s.wids[0]), {})
            check(f"exact window match (4 px) on the real {a} window", r.get("confirmed") is True,
                  {k: r.get(k) for k in ("helper_ok", "complete", "pid_same", "title_same", "x11_box",
                                          "helper_frame", "delta", "x11_frame", "frame_delta")})
        check("the copied xfwm4.xml is byte-identical after the run",
              desk.copied_sha_before == sha(desk.copied))
    finally:
        report = desk.stop()
    check("your xfwm4.xml is untouched", sha(X.REAL_XFWM4_XML) == real_sha)
    check("your compositor setting is unchanged", subprocess.run(
        ["xfconf-query", "-c", "xfwm4", "-p", "/general/use_compositing"], capture_output=True, text=True).stdout == real_cmd)
    check("clean up: nothing left, test root removed", not report["left"] and report["root_removed"], report)
    left = subprocess.run(["pgrep", "-af", "Xephyr|CLICKY_TEST"], capture_output=True, text=True).stdout.strip()
    check("pgrep shows no Xephyr left", "Xephyr :7" not in left, left[:200])
    print(f"\n{sum(PASS)}/{len(PASS)} passed")
    return 0 if all(PASS) else 1


if __name__ == "__main__":
    sys.exit(main())

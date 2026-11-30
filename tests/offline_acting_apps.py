"""Acting, step 5: the app menu — installed apps from .desktop files, starting one, switching to
an open window of it, and matching the window it opens.

Fakes only: scratch .desktop folders, a fake gtk-launch and fake app programs in a scratch bin
folder (they only write their arguments to a file), a fake window list. Nothing real is started,
switched or typed. No network."""
import asyncio, os, stat, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
TMP = Path(tempfile.mkdtemp(prefix="clicky-actapps-"))
os.environ["XDG_STATE_HOME"] = str(TMP / "state")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"

from clicky.acting import apps as AP
from clicky.acting import actor as A
from clicky.acting import guard as G
from clicky.acting import options as O
from clicky.acting import windows as WN

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

home, system = TMP / "home-apps", TMP / "sys-apps"
for d in (home, system, system / "kde"): d.mkdir(parents=True, exist_ok=True)
def desktop(base, name, **values):
    lines = ["[Desktop Entry]"] + [f"{k}={v}" for k, v in values.items()] + ["", "[Desktop Action new]", "Name=Ignored", "Exec=ignored"]
    (base / name).write_text("\n".join(lines))
desktop(system, "thunderbird.desktop", Type="Application", Name="Thunderbird Mail", Exec="env MOZ_X=1 thunderbird %u",
        Categories="Network;Email;", StartupWMClass="thunderbird")
desktop(home, "thunderbird.desktop", Type="Application", Name="Thunderbird (my copy)", Exec="thunderbird --a11y %u",
        Categories="Network;Email;")
desktop(system, "mousepad.desktop", Type="Application", Name="Mousepad", Exec="/usr/bin/mousepad %F",
        Categories="Utility;TextEditor;")
desktop(system, "hidden.desktop", Type="Application", Name="Hidden", Exec="x", Categories="Email;", NoDisplay="true")
desktop(system, "gone.desktop", Type="Application", Name="Gone", Exec="x", Categories="Email;", Hidden="true")
desktop(system, "kdeonly.desktop", Type="Application", Name="KMail", Exec="kmail", Categories="Email;", OnlyShowIn="KDE;")
desktop(system, "notinstalled.desktop", Type="Application", Name="Ghost", Exec="ghost", Categories="Email;", TryExec="no-such-program-xyz")
desktop(system, "link.desktop", Type="Link", Name="A web link", URL="https://x", Categories="Email;")
desktop(system, "game.desktop", Type="Application", Name="A game", Exec="game", Categories="Game;")
desktop(system / "kde", "writer.desktop", Type="Application", Name="Writer", Exec="writer %U", Categories="Office;WordProcessor;")

apps = AP.installed_apps([home, system], desktop_env="XFCE")
by_id = {a.id: a for a in apps}
check("the user's own copy of a launcher wins over the system one", by_id["thunderbird.desktop"].name == "Thunderbird (my copy)", by_id)
check("hidden, removed, other-desktop-only, not-installed and non-app entries are skipped",
      not ({"hidden.desktop", "gone.desktop", "kdeonly.desktop", "notinstalled.desktop", "link.desktop"} & set(by_id)), sorted(by_id))
check("apps in sub-folders get the standard id (kde-writer.desktop)", "kde-writer.desktop" in by_id, sorted(by_id))
check("only [Desktop Entry] counts (actions ignored)", by_id["mousepad.desktop"].exec == "/usr/bin/mousepad %F")
os.environ["XDG_DATA_HOME"], os.environ["XDG_DATA_DIRS"] = str(TMP / "home-root"), str(TMP / "sys-root")
(TMP / "home-root").mkdir(); (TMP / "sys-root").mkdir()
os.symlink(home, TMP / "home-root" / "applications"); os.symlink(system, TMP / "sys-root" / "applications")
AP._cache = None
useful = AP.apps_for_text()
check("offered to the check: only apps that take text, mail first, games left out",
      [a.name for a in useful] == ["Thunderbird (my copy)", "Writer", "Mousepad"], [a.name for a in useful])
opts = AP.app_options(useful)
check("as places to open: ids A1…, with the purpose", [(o.id, o.label) for o in opts][:2]
      == [("A1", "Thunderbird (my copy) (email)"), ("A2", "Writer (document)")], opts)
check("the program behind a launcher (env and field codes removed)",
      AP.DesktopApp("x", "x", (), "env MOZ_X=1 thunderbird %u").program == "thunderbird"
      and by_id["mousepad.desktop"].program == "mousepad")
tb_sys = AP.parse_desktop_file(system / "thunderbird.desktop", "thunderbird.desktop", "XFCE")
check("a window belongs to an app by its WM_CLASS, its program name, or its process",
      tb_sys.owns("thunderbird", None) and by_id["mousepad.desktop"].owns("Mousepad", None)
      and not by_id["mousepad.desktop"].owns("Firefox", None))
me = AP.DesktopApp("me", "me", (), f"{Path(sys.executable).name} %f")
check("…or by the window's process (/proc/<pid>/comm)", me.owns("Whatever", os.getpid()), Path(f"/proc/{os.getpid()}/comm").read_text())

# ---------- starting: a fake gtk-launch, then the direct way (never a shell)
bin_dir = TMP / "bin"; bin_dir.mkdir()
calls_file = TMP / "calls.txt"
def script(name, body):
    p = bin_dir / name
    p.write_text(f"#!/bin/sh\necho \"{name} $*\" >> {calls_file}\n{body}\n")
    p.chmod(p.stat().st_mode | stat.S_IXUSR)
script("gtk-launch", "exit 0")
script("fakeapp", "exit 0")
real_path = os.environ["PATH"]
os.environ["PATH"] = f"{bin_dir}:/usr/bin:/bin"
fake = AP.DesktopApp("fake-app.desktop", "Fake App", ("Email",), f"fakeapp --open %u ; touch {TMP}/injected")
ok, why = asyncio.run(AP.start(fake))
time.sleep(0.2)
check("started with gtk-launch and the desktop id", ok and calls_file.read_text().strip() == "gtk-launch fake-app", calls_file.read_text())
calls_file.write_text("")
(bin_dir / "gtk-launch").unlink()
ok, why = asyncio.run(AP.start(fake))
time.sleep(0.3)
recorded = calls_file.read_text().strip()
check("without gtk-launch: the Exec line runs directly, field codes removed",
      ok and recorded.startswith("fakeapp --open ;"), recorded)
check("…and never through a shell (a ';' in Exec is just an argument)", not (TMP / "injected").exists())
ok, why = asyncio.run(AP.start(AP.DesktopApp("x.desktop", "Nope", (), "no-such-program-xyz")))
check("a missing program: not started, with the reason", not ok and "isn't installed" in why, why)
os.environ["PATH"] = real_path

# ---------- the actor: start an app and find its window
WINS, ACTIVE = {}, [10]
WN.list_windows = lambda limit=20: list(WINS.values())
WN.window_info = lambda wid: WINS.get(wid)
WN.active_window_id = lambda: ACTIVE[0]
async def act(wid, wait_s=2.0): ACTIVE[0] = wid; return wid in WINS
WN.activate = act
async def no_fields(pid): return []
A.list_fields = no_fields
A.POLL_S = 0.01
WINS[10] = WN.WindowInfo(10, 100, "Opera", "Instagram")
started = []
async def fake_start(app, appear=None):
    started.append(app.id)
    w = APPEAR.pop(0) if APPEAR else None
    if w is not None:
        WINS[w.window_id] = w; ACTIVE[0] = w.window_id
    return True, ""
A.start_app = fake_start
tb = by_id["thunderbird.desktop"]
APPEAR = [WN.WindowInfo(20, 200, "thunderbird", "Write: (no subject) - Thunderbird")]
task = G.ActTask(); task.expected = G.ExpectedWindow(10, 100, "Opera")
actor = A.Actor(task, lambda: True, "opera-gx", lambda t: None)
target, why = asyncio.run(actor.open(O.OpenOption("A1", O.APP, "Thunderbird", "email", "", tb)))
check("start an app: its new window is the one to work in next",
      target is not None and target.window_id == 20 and started == ["thunderbird.desktop"] and task.expected.window_id == 20, (target, why))
check("…counted as an opened window", task.opened == 1 and task.steps_used == 1)
A.START_GUESS_S = 0.05
APPEAR = [WN.WindowInfo(30, 300, "Org.gnome.Weird", "Untitled")]
odd = AP.DesktopApp("odd.desktop", "Odd", ("TextEditor",), "odd-editor")
target, why = asyncio.run(actor.open(O.OpenOption("A2", O.APP, "Odd", "text editor", "", odd)))
check("an app whose windows can't be matched: its one new focused window, after a few seconds",
      target is not None and target.window_id == 30, (target, why))
APPEAR = [None]
A.OPEN_WAIT_S = 0.3
task3 = G.ActTask(); task3.expected = G.ExpectedWindow(30, 300, "Org.gnome.Weird")
actor3 = A.Actor(task3, lambda: True, "x", lambda t: None)
target, why = asyncio.run(actor3.open(O.OpenOption("A1", O.APP, "Thunderbird", "email", "", tb)))
check("no window appears: stops with the reason", target is None and "didn't open a window" in why, why)
task4 = G.ActTask(); task4.expected = G.ExpectedWindow(10, 100, "Opera")
actor4 = A.Actor(task4, lambda: False, "x", lambda t: None)
started.clear()
target, why = asyncio.run(actor4.open(O.OpenOption("A1", O.APP, "Thunderbird", "email", "", tb)))
check("the tray switch off: no app is started", target is None and started == [], why)

# ---------- cheapest: an app that already has a window → switch, don't start another
win_opt = O.OpenOption("W1", O.WINDOW, "thunderbird", "", "", WN.WindowInfo(20, 200, "thunderbird", "Inbox"))
app_opt = O.OpenOption("A1", O.APP, "Thunderbird", "email", "", tb)
check("an app already open → switch to its window instead of starting it", O.cheapest(app_opt, [win_opt, app_opt]).id == "W1")
check("an app not open → start it", O.cheapest(app_opt, [app_opt]).id == "A1")

# ---------- the state machine offers them
from PyQt6.QtWidgets import QApplication
qapp = QApplication([])
from clicky import state as ST
import gate_fakes; gate_fakes.install(ST)  # B3: the working window checked clear (fake)
from clicky.ui.overlay import Overlay
from clicky.writing.target import WritingTarget
sm = ST.CompanionStateMachine(Overlay())
ctx = sm._acting_context(WritingTarget(10, 100, "Opera", "Instagram", 0, 0, 1, 1))
kinds = [o.kind for o in ctx.options]
check("the check's places: links first, then open windows (not the current one), then apps",
      kinds.index(O.LINK) < kinds.index(O.WINDOW) < kinds.index(O.APP)
      and not any(o.kind == O.WINDOW and o.ref.window_id == 10 for o in ctx.options)
      and any(o.kind == O.APP and o.ref.id == "thunderbird.desktop" for o in ctx.options), [(o.id, o.label) for o in ctx.options])

print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)

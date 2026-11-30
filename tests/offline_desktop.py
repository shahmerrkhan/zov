"""Offline tests: logo files, tray icon and fallback. No real Clicky starts."""
import os, sys, shutil, tempfile
from pathlib import Path
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
REPO = Path(sys.argv[1])
SCRATCH = Path(tempfile.mkdtemp(prefix="desktop-", dir=sys.argv[2]))

from PIL import Image
from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import QSize
app = QApplication([])
from clicky.ui import tray as T

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

assets = REPO / "clicky" / "assets"
orig = Image.open(assets / "clicky.png")
check("original logo still 1254x1254 RGBA", orig.size == (1254, 1254) and orig.mode == "RGBA", (orig.size, orig.mode))
for size in T.ICON_SIZES:
    p = assets / f"clicky-{size}.png"
    ok = p.is_file()
    im = Image.open(p) if ok else None
    check(f"clicky-{size}.png is {size}x{size} RGBA", ok and im.size == (size, size) and im.mode == "RGBA",
          im and (im.size, im.mode))
    if ok:
        a = im.getchannel("A")
        w = size - 1
        check(f"clicky-{size}.png corners transparent", all(a.getpixel(c) == 0 for c in ((0, 0), (w, 0), (0, w), (w, w))))

icon = T.load_app_icon()
check("tray icon loads the logo", not icon.isNull() and len(icon.availableSizes()) == len(T.ICON_SIZES),
      icon.availableSizes())
check("22 px is an exact size (no rescale)", QSize(22, 22) in icon.availableSizes())
empty = SCRATCH / "no-assets"; empty.mkdir()
fallback = T.load_app_icon(empty)
check("missing files: drawn triangle fallback", not fallback.isNull() and fallback.availableSizes() == [QSize(22, 22)],
      fallback.availableSizes())
partial = SCRATCH / "partial"; partial.mkdir(); shutil.copy(assets / "clicky-48.png", partial)
check("only one size present: still used", T.load_app_icon(partial).availableSizes() == [QSize(48, 48)])
tc = T.TrayController()
check("TrayController builds with the logo", not tc._tray.icon().isNull())

# --- make desktop-install / desktop-uninstall, only ever into scratch folders ---
import subprocess
REAL = [Path.home() / ".local/share/applications/clicky.desktop", Path.home() / ".config/autostart/clicky.desktop"]
real_before = [p.exists() for p in REAL]

def make(target, home, *extra, dry=False, env_only=False):
    env = dict(os.environ, HOME=str(home), XDG_DATA_HOME=str(home / "data"), XDG_CONFIG_HOME=str(home / "config"))
    args = ["make", "-s", "-C", str(REPO)] + (["-n"] if dry else []) + [target]
    if not env_only:
        args += [f"APPS_DIR={home / 'data/applications'}", f"AUTOSTART_DIR={home / 'config/autostart'}"]
    return subprocess.run(args + list(extra), env=env, capture_output=True, text=True)

def entries(home):
    return home / "data/applications/clicky.desktop", home / "config/autostart/clicky.desktop"

def keys(path):
    return dict(ln.split("=", 1) for ln in path.read_text().splitlines() if "=" in ln)

h = SCRATCH / "home1"; h.mkdir()
dry = make("desktop-install", h, dry=True).stdout + make("desktop-install", h, dry=True, env_only=True).stdout
check("dry run: only scratch paths", str(Path.home() / ".local") not in dry and str(Path.home() / ".config") not in dry
      and str(h / "data/applications") in dry, dry[:300])
r = make("desktop-install", h)
menu, auto = entries(h)
check("install: exits 0", r.returncode == 0, r.stderr[-300:])
check("install: both entries written", menu.exists() and auto.exists())
for p in (menu, auto):
    v = subprocess.run(["desktop-file-validate", str(p)], capture_output=True, text=True)
    check(f"{p.parent.name}: desktop-file-validate clean", v.returncode == 0 and not v.stdout.strip(), v.stdout + v.stderr)
m, a = keys(menu), keys(auto)
launch = str(REPO / "scripts/clicky-launch")
check("menu: Exec runs the launcher, no delay", m["Exec"] == f'"{launch}"', m["Exec"])
check("autostart: Exec waits 5 s", a["Exec"] == f'"{launch}" --delay 5', a["Exec"])
check("entries: paths filled in at install time", "@" not in menu.read_text() + auto.read_text()
      and m["TryExec"] == launch and m["Icon"] == str(REPO / "clicky/assets/clicky-256.png"))
check("entries: icon and launcher exist", Path(m["Icon"]).is_file() and os.access(m["TryExec"], os.X_OK))
check("entries: Utility, no terminal, no busy cursor",
      m["Categories"] == "Utility;" and m["Terminal"] == "false" and m["StartupNotify"] == "false")
check("entries: carry the install mark", m.get("X-Clicky-Installed-By") == "make" == a.get("X-Clicky-Installed-By"))
check("install again: fine (own files)", make("desktop-install", h).returncode == 0)

# unticked in Session and Startup -> stays off after a reinstall
with open(auto, "a") as f: f.write("Hidden=true\n")
r = make("desktop-install", h)
check("reinstall keeps autostart switched off", auto.read_text().count("Hidden=true") == 1 and "kept switched off" in r.stdout,
      r.stdout)

r = make("desktop-uninstall", h)
check("uninstall: removes both", not menu.exists() and not auto.exists(), r.stdout)
check("uninstall again: nothing to do, exits 0", make("desktop-uninstall", h).returncode == 0)

# a clicky.desktop someone else wrote is never overwritten or removed
h2 = SCRATCH / "home2"; menu2, auto2 = entries(h2); menu2.parent.mkdir(parents=True)
menu2.write_text("[Desktop Entry]\nName=Someone else's\n")
r = make("desktop-install", h2)
check("foreign file: install refuses", r.returncode != 0 and "leaving it alone" in r.stdout, r.stdout)
check("foreign file: untouched, nothing else written", menu2.read_text() == "[Desktop Entry]\nName=Someone else's\n"
      and not auto2.exists())
r = make("desktop-uninstall", h2)
check("foreign file: uninstall leaves it", menu2.exists() and "left alone" in r.stdout)

# no XDG_* set: defaults under $HOME (scratch)
h3 = SCRATCH / "home3"; h3.mkdir()
env = {k: v for k, v in os.environ.items() if k not in ("XDG_DATA_HOME", "XDG_CONFIG_HOME")}; env["HOME"] = str(h3)
r = subprocess.run(["make", "-s", "-C", str(REPO), "desktop-install"], env=env, capture_output=True, text=True)
check("no XDG_*: defaults to ~/.local/share and ~/.config",
      (h3 / ".local/share/applications/clicky.desktop").exists() and (h3 / ".config/autostart/clicky.desktop").exists(),
      r.stdout + r.stderr)

# a repo path with a character Exec can't hold is refused before writing
h4 = SCRATCH / "home4"; h4.mkdir()
r = make("desktop-install", h4, 'CURDIR=/tmp/odd"path')
check("odd repo path: refused, nothing written", r.returncode != 0 and not any(p.exists() for p in entries(h4)), r.stdout)

check("real app menu / autostart untouched", [p.exists() for p in REAL] == real_before, real_before)

print(f"\n{sum(PASS)}/{len(PASS)} passed")

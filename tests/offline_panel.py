"""Offline tests: tray control panel closes with Esc, ×, or losing focus; Quit is mouse-only. Offscreen, no real windows."""
import os, sys
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QPushButton, QLabel, QWidget
app = QApplication([])
from clicky.ui.panel import ControlPanel

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

def settle():
    for _ in range(5):
        app.processEvents()

panel = ControlPanel("Ctrl+Alt+Space")
quits = []
panel.quit_requested.connect(lambda: quits.append(1))
buttons = {b.text(): b for b in panel.findChildren(QPushButton)}
quit_btn, close_btn = buttons.get("Quit Clicky"), buttons.get("×")
other = QWidget(); other.resize(200, 100)   # stands in for "somewhere else"

def press(key):
    """Through the window, like a real key press (goes to whatever has focus)."""
    QTest.keyClick(panel.windowHandle(), key); settle()

def open_panel():
    # The offscreen platform never hands focus back after the focused window hides
    # (a plain QWidget does the same), so a reshow wouldn't activate. A real window
    # manager returns focus to the previous window; do that here first.
    other.show(); other.activateWindow(); settle(); other.hide(); settle()
    panel.show_near_cursor(); settle()

# --- shape ---
check("panel has a × and a Quit Clicky button only", set(buttons) == {"×", "Quit Clicky"}, list(buttons))
check("× and Quit never take keyboard focus",
      close_btn.focusPolicy() == Qt.FocusPolicy.NoFocus == quit_btn.focusPolicy())
hints = [l.text() for l in panel.findChildren(QLabel) if l.objectName() == "hint"]
check("hint is about the input bar",
      hints == ["In the input bar: Enter sends · Shift+Enter new line · Esc closes · ◫ selects an area"], hints)

# --- still takes focus when opened, but nothing in it is focused ---
open_panel()
check("panel takes focus when opened (as before)", panel.isVisible() and panel.isActiveWindow())
check("Quit is not the focused widget", app.focusWidget() is not quit_btn, app.focusWidget())

# --- keys never quit ---
for name, key in (("Space", Qt.Key.Key_Space), ("Enter", Qt.Key.Key_Enter), ("Return", Qt.Key.Key_Return)):
    press(key)
    check(f"{name} does not quit", quits == [] and panel.isVisible(), (quits, panel.isVisible()))
press(Qt.Key.Key_Tab); press(Qt.Key.Key_Space); press(Qt.Key.Key_Tab); press(Qt.Key.Key_Return)
check("Tab then Space/Return does not quit", quits == [] and app.focusWidget() is not quit_btn, app.focusWidget())

# --- Esc hides, no quit ---
press(Qt.Key.Key_Escape)
check("Esc hides the panel", not panel.isVisible())
check("Esc sends no quit", quits == [])

# --- reopen works, and Esc works again ---
open_panel()
check("reopens after Esc", panel.isVisible() and panel.isActiveWindow())
press(Qt.Key.Key_Escape)
check("Esc hides it again after reopening", not panel.isVisible() and quits == [])

# --- × hides, no quit ---
open_panel()
QTest.mouseClick(close_btn, Qt.MouseButton.LeftButton); settle()
check("× hides the panel", not panel.isVisible())
check("× sends no quit", quits == [])

# --- losing focus hides it (after it had focus) ---
open_panel()
other.show(); other.activateWindow(); settle()
check("focus going elsewhere hides the panel", not panel.isVisible() and quits == [], panel.isVisible())
other.hide(); settle()

# --- guard: never had focus -> a deactivation can't hide it ---
# The offscreen platform activates any window it shows, so fake the flicker directly:
# a focus-change event arriving before the panel was ever active.
from PyQt6.QtCore import QEvent
panel.show()                                # no event processing yet: not active
was_active = panel.isActiveWindow()
QApplication.sendEvent(panel, QEvent(QEvent.Type.ActivationChange))
check("never-focused panel is not hidden by a focus change", not was_active and panel.isVisible(),
      (was_active, panel.isVisible()))
panel.hide(); settle()

# --- after a focus-loss close, reopen and Esc still work ---
open_panel()
check("reopens after a click-away close", panel.isVisible() and panel.isActiveWindow())
press(Qt.Key.Key_Escape)
check("Esc works after a click-away close", not panel.isVisible())

# --- a mouse click on Quit still quits ---
open_panel()
QTest.mouseClick(quit_btn, Qt.MouseButton.LeftButton); settle()
check("a click on Quit Clicky emits quit (once)", quits == [1], quits)

print(f"\n{sum(PASS)}/{len(PASS)} passed")

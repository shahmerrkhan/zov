"""The answer bubble at the top centre: placement, the roll-down/roll-up, Hide and the Unhide pill,
the dot, Clicky bringing it back, and the instant hides for screenshots and the backup click.

Offscreen Qt only, made-up screen areas, fake captures, a fake click, fake router and listener.
Nothing is shown, clicked, typed or captured on the real desktop. No network."""
import asyncio, os, sys, time
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["TAVILY_API_KEY"] = ""

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

from PyQt6.QtCore import QPoint, QPointF, QRect, QSize, Qt
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QApplication, QPushButton
app = QApplication([])
from clicky.ui import overlay as O
from clicky.ui import response_bubble as R
from clicky.ui.design import Motion, Sizes

AREA = QRect(0, 25, 1920, 1055)  # the usable area of a 1920x1080 screen under a 25 px top panel
SECOND = QRect(1920, 0, 2560, 1440)  # a second screen to the right, no panel
def pump(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents(); time.sleep(0.003)
def settle(): pump(Motion.BUBBLE_OPEN_MS / 1000 + 0.12)
def roll_time(b, start):
    """Run until the roll ends; returns (seconds, shares seen)."""
    t0, shares = time.monotonic(), []
    while b._rolling and time.monotonic() - t0 < 2:
        app.processEvents(); shares.append(b.shown_share()); time.sleep(0.002)
    return time.monotonic() - t0, shares

# ============ placement
b = R.ResponseBubble()
b.set_text("first answer"); b.show_at_top_centre(AREA); settle()
c = b.card_rect()
check("card is 600 px wide, centred", c.width() == Sizes.BUBBLE_WIDTH == 600 and c.x() + c.width() // 2 == 960, c)
check("card top 8 px under the usable area's top (y 33)", c.y() == 33, c)
check("the window starts at the usable area's top: nothing over the top panel", b.geometry().y() == 25, b.geometry())
check("the text keeps its full 560 px inside the 600 px card", R.WRAP_WIDTH == 560 and b._label.width() == 560, b._label.width())
b.show_at_top_centre(SECOND); settle()
check("already open: asking again (another screen) doesn't move it", b.card_rect().topLeft() == c.topLeft(), b.card_rect())
b.hide(); b.show_at_top_centre(SECOND); settle()
c2 = b.card_rect()
check("on a second screen: centred on that screen, 8 px from its top", c2.x() + c2.width() // 2 == 1920 + 1280 and c2.y() == 8, c2)
b.hide(); b.show_at_top_centre(AREA); settle()
top, h0 = b.card_rect().y(), b.card_rect().height()
b.set_text("line\n" * 8); app.processEvents()
check("more text: it grows downward only (top fixed, width fixed)", b.card_rect().y() == top and b.card_rect().height() > h0
      and b.card_rect().width() == 600, b.card_rect())
b.set_text("word " * 3000); app.processEvents()
check("a long answer stops at 520 px of text and scrolls", b._scroll.height() == 520 and b._scroll.verticalScrollBar().maximum() > 0, b._scroll.height())
check("...and still fits: no 2/3-of-the-screen cap on the window", b.card_rect().height() > 520 and b.card_rect().y() == 33, b.card_rect())
check("the old near-the-cursor call is gone", not hasattr(b, "show_at_global"))

def press_move(local, by):
    ev = lambda t, p, btns: QMouseEvent(t, QPointF(p), QPointF(b._card.mapToGlobal(p)), Qt.MouseButton.LeftButton, btns,
                                        Qt.KeyboardModifier.NoModifier)
    b._card.mousePressEvent(ev(QMouseEvent.Type.MouseButtonPress, local, Qt.MouseButton.LeftButton))
    b._card.mouseMoveEvent(ev(QMouseEvent.Type.MouseMove, local + by, Qt.MouseButton.LeftButton))
    b._card.mouseReleaseEvent(ev(QMouseEvent.Type.MouseButtonRelease, local + by, Qt.MouseButton.NoButton))
    app.processEvents()
b.set_mode("vision"); b.set_text("short"); app.processEvents()
pos0 = b.pos()
press_move(b._mode_tag.mapTo(b._card, QPoint(3, 3)), QPoint(150, 90)); press_move(QPoint(8, 8), QPoint(-200, 60))
check("nothing drags it (header, card padding)", b.pos() == pos0 and not b._user_sized, b.pos())
size0 = b.size(); press_move(QPoint(b._card.width() - 4, b._card.height() - 4), QPoint(80, 40))
check("the corner still resizes it, the top-left stays put", b.size() == size0 + QSize(80, 40) and b.pos() == pos0 and b._user_sized)
b.set_text("…"); app.processEvents()
check("the next answer goes back to the auto size, centred again", not b._user_sized and b.card_rect().width() == 600
      and b.card_rect().x() + 300 == 960, b.card_rect())

# ============ the roll
b.hide(); b.set_text("an answer to roll"); b.show_at_top_centre(AREA)
check("rolling down: the card is hidden under a still picture", b._rolling and not b._card.isVisibleTo(b) and b._still.isVisibleTo(b))
pic = b._still._picture.toImage(); g = b.geometry(); cr = b.card_rect()
check("the still picture holds the card", pic.pixelColor(cr.x() - g.x() + 20, cr.y() - g.y() + 20).alpha() > 200)
dt, shares = roll_time(b, 0)
check(f"the open takes about 260 ms ({dt*1000:.0f} ms)", 0.2 <= dt <= 0.45, dt)
check("the share only goes up, from 0 to 1", shares == sorted(shares) and shares[-1] == 1.0 and b.shown_share() == 1.0, shares[:3])
check("ease-out: most of it is shown in the first half", any(s > 0.7 for s in shares[: len(shares) // 2]), shares[::5])
check("after the roll: the real card, the still picture gone", b._card.isVisibleTo(b) and not b._still.isVisibleTo(b) and b.is_open())
ups = []; b.rolled_up.connect(lambda: ups.append(1))
b.roll_up()
check("rolling up: still visible, not open any more", b.isVisible() and not b.is_open())
dt, shares = roll_time(b, 1)
check(f"the close takes about 260 ms ({dt*1000:.0f} ms), then it's really hidden", 0.2 <= dt <= 0.45 and not b.isVisible() and ups == [1], dt)
check("ease-in: most of it is still shown in the first half", any(s > 0.7 for s in shares[len(shares) // 3: len(shares) // 2]), shares[::5])
b.show_at_top_centre(AREA); settle()
b.roll_up(); pump(0.12); at = b.shown_share(); b.roll_down()
dt, _ = roll_time(b, 0)
check(f"Open while closing: turns round at {at:.2f}, back in about that share of 260 ms ({dt*1000:.0f} ms)",
      0.1 < at < 1 and dt <= 260 * (1 - at) / 1000 + 0.12 and b.is_open(), (at, dt))
b.roll_up(); settle(); b.show_at_top_centre(AREA); pump(0.08); at = b.shown_share(); b.roll_up()
dt, _ = roll_time(b, 1)
check(f"Close while opening: turns round at {at:.2f}, hidden in about that share of 260 ms ({dt*1000:.0f} ms)",
      0 < at < 1 and dt <= 260 * at / 1000 + 0.12 and not b.isVisible(), (at, dt))
b.set_text("one line"); b.show_at_top_centre(AREA); settle()
h_before = b.height(); b.roll_up(); settle(); b.show_at_top_centre(AREA); pump(0.05)
b.set_text("one line\n" + "a line that arrived during the roll\n" * 6); app.processEvents()
held = b.height() == h_before and b._still.isVisibleTo(b)
pump(0.05); share_mid = b.shown_share()
b.show_at_top_centre(AREA)  # a new answer while it rolls down
no_restart = b._rolling and b.shown_share() >= share_mid
settle()
check("text arriving mid-roll is held: same size, still picture", held)
check("a new show mid-roll doesn't restart the roll", no_restart)
check("...and when the roll ends the card grows downward with it", b.height() > h_before and b.card_rect().y() == 33
      and "arrived during the roll" in b._label.text())
b.roll_up(); pump(0.05); b.hide()
check("instant hide mid-roll: gone at once, no roll left, card back under it", not b.isVisible() and not b._rolling
      and b._card.isVisibleTo(b) and not b._still.isVisibleTo(b))
b.show_at_top_centre(AREA); pump(0.05); b.restore_now()
check("restore mid-roll: fully open at once", b.is_open() and not b._rolling and b.shown_share() == 1.0)
b.hide()

# ============ the overlay: Hide, the pill, the dot
O_REAL_AREA, REAL_QCURSOR = O._usable_area_at_cursor, O.QCursor
O._usable_area_at_cursor = lambda: QRect(AREA)  # "the screen with the mouse"
ov = O.Overlay(); bb, pill = ov._bubble, ov._pill
def fresh():
    ov.dismiss(); settle(); ov.update_bubble_text("an answer"); ov.update_bubble_footer(""); ov.set_bubble_explanation("")
    ov.show_bubble(); settle()
fresh()
check("overlay: the bubble opens at the top centre of the screen with the mouse", bb.card_rect().y() == 33 and bb.is_open())
check("the Hide button: '–', same size as ×, tooltip, can't take focus",
      bb._hide_btn.text() == "–" and bb._hide_btn.size() == bb._stop.size() and bb._hide_btn.toolTip() == "hide (the answer keeps going)"
      and bb._hide_btn.focusPolicy() == Qt.FocusPolicy.NoFocus)
check("the pill can't take focus (window never focused, shown without activating, button no focus)",
      bool(pill.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus) and pill.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
      and all(w.focusPolicy() == Qt.FocusPolicy.NoFocus for w in pill.findChildren(QPushButton)) and pill.focusPolicy() == Qt.FocusPolicy.NoFocus)
bb._hide_btn.click(); pump(0.05)
check("–: the bubble rolls up; no pill until the roll ends", bb.isVisible() and bb._rolling and not pill.isVisible())
settle()
pr = pill.button_rect()
check("after the roll: bubble hidden, the Unhide pill 8 px from the bottom-right corner",
      not bb.isVisible() and pill.isVisible() and pr.right() == AREA.right() - 8 and pr.bottom() == AREA.bottom() - 8, pr)
check("the pill says Unhide, no dot yet", pill._button.text() == "Unhide" and not pill.has_dot())
ov.set_bubble_said("where is it"); ov.set_bubble_mode("vision")
check("the 'you said' line or mode changing doesn't light the dot", not pill.has_dot())
ov.update_bubble_text("an answer")
check("the same text again doesn't light the dot", not pill.has_dot())
ov.update_bubble_text("an answer, and more")
check("new answer text while hidden lights the dot, the bubble stays hidden", pill.has_dot() and not bb.isVisible())
ov.show_bubble(); settle()
check("a new question while hidden: it stays hidden (Hide lasts until Unhide)", not bb.isVisible() and pill.isVisible())
ov.show_input(); app.processEvents()
check("the input bar opening while hidden: the pill stays", pill.isVisible() and ov.input_visible())
ov.hide_input()
pill._button.click(); app.processEvents()
check("Unhide: the pill goes, the dot is cleared, the bubble rolls down", not pill.isVisible() and not pill.has_dot() and bb._rolling)
settle()
check("...at the top centre again, with the newest text", bb.is_open() and bb.card_rect().y() == 33 and bb.text() == "an answer, and more")
for name, change in [("footer", lambda: ov.update_bubble_footer("sources: x")), ("explanation", lambda: ov.set_bubble_explanation("Typed into Notes."))]:
    fresh(); bb._hide_btn.click(); settle(); change()
    check(f"a {name} change while hidden lights the dot", pill.has_dot())
fresh(); bb._hide_btn.click(); settle()
bb._stop.click() if bb.isVisible() else ov.dismiss()  # × isn't on screen while hidden: Esc closes it
settle()
check("closing while hidden (Esc): the pill goes too, nothing left", not pill.isVisible() and not bb.isVisible() and not ov.bubble_hidden_by_user())
fresh(); bb._stop.click(); settle()
check("× closes it completely", not bb.isVisible() and not pill.isVisible())
fresh(); ov.dismiss(); settle(); ov.update_bubble_text("x"); ov.show_bubble(); pump(0.1); at = bb.shown_share()
bb._still.pressed.emit(bb._hide_btn.geometry().translated(bb._card.pos()).center()); app.processEvents()
check(f"– on the still picture mid roll-down ({at:.2f}): it turns round", bb._rolling and bb._roll_target == 0.0 and ov.bubble_hidden_by_user())
settle()
check("...and ends hidden with the pill", not bb.isVisible() and pill.isVisible())
pill._button.click(); pump(0.08)
bb._still.pressed.emit(bb._stop.geometry().translated(bb._card.pos()).center()); settle()
check("× on the still picture mid-roll closes it", not bb.isVisible() and not pill.isVisible())
fresh(); ov.show_input(); app.processEvents()
check("the input bar opening rolls the bubble up (animated, not instant)", bb.isVisible() and bb._rolling)
settle()
check("...then it's hidden, and no pill (it wasn't hidden with –)", not bb.isVisible() and not pill.isVisible())
ov.hide_input()

# ============ the input bar and the listening pill at the top centre too
from PyQt6.QtTest import QTest
ic, lp = ov._input_card, ov._listening
ov.dismiss(); settle()
ov.show_input(); app.processEvents()
r = ic.card_rect()
check("bar: 640 px card, centred on the screen with the mouse", r.width() == 640 and r.x() + 320 == 960, r)
check("bar: top 8 px under the usable area (y 33), window starting at it (panel clear)", r.y() == 33 and ic.geometry().y() == 25, (r, ic.geometry()))
QTest.keyClicks(ic._line_edit, "first line"); QTest.keyClick(ic._line_edit, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
QTest.keyClicks(ic._line_edit, "second line"); QTest.keyClick(ic._line_edit, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
QTest.keyClicks(ic._line_edit, "third line"); QTest.qWait(80)  # the bar refits a moment later
r2 = ic.card_rect()
check("bar: more lines grow it downward (top and width fixed)", r2.y() == 33 and r2.x() == r.x() and r2.height() > r.height(), (r, r2))
ov.hide_input()
O._usable_area_at_cursor = lambda: QRect(SECOND)
ov.show_input(); app.processEvents(); r3 = ic.card_rect()
check("bar on a second screen: centred on it, 8 px from its top", r3.x() + 320 == 1920 + 1280 and r3.y() == 8, r3)
ov.hide_input()
ov.show_listening(0); app.processEvents(); l3 = lp.card_rect()
check("pill on a second screen: centred on it, 8 px from its top", abs(l3.center().x() - (1920 + 1280)) <= 1 and l3.y() == 8, l3)
ov.hide_listening()
class FakeCursor:
    at = QPoint(50, 50)
    @staticmethod
    def pos(): return FakeCursor.at
O._usable_area_at_cursor = O_REAL_AREA
O.QCursor = FakeCursor
places = []
for at in (QPoint(40, 40), QPoint(700, 500), QPoint(5, 590)):
    FakeCursor.at = at
    ov.show_input(); app.processEvents(); places.append(ic.card_rect().topLeft()); ov.hide_input()
    ov.show_listening(3); app.processEvents(); places.append(lp.card_rect().topLeft()); ov.hide_listening()
check("bar and pill never follow the mouse: the same spot wherever the mouse is on that screen",
      len(set((p.x(), p.y()) for p in places[0::2])) == 1 and len(set((p.x(), p.y()) for p in places[1::2])) == 1, places)
O.QCursor = REAL_QCURSOR
O._usable_area_at_cursor = lambda: QRect(AREA)
ov.show_listening(0); app.processEvents(); l = lp.card_rect()
check("pill: centred, top 8 px under the usable area (y 33), window starting at it", abs(l.center().x() - 960) <= 1 and l.y() == 33
      and lp.geometry().y() == 25, l)
w0 = lp.width(); lp.set_seconds(67); app.processEvents(); l2 = lp.card_rect()
check("pill: the timer ticking keeps it centred", abs(l2.center().x() - 960) <= 1 and l2.y() == 33, (w0, l2))
check("pill: never takes focus (as before)", bool(lp.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus) and lp.focusPolicy() == Qt.FocusPolicy.NoFocus)
ov.hide_listening()
fresh(); ov.show_input(); app.processEvents()
check("bar over an answer: the bar is up at once, the bubble rolls up underneath", ic.isVisible() and bb.isVisible() and bb._rolling)
settle()
check("...then only the bar is left", ic.isVisible() and not bb.isVisible())
ov.hide_input()
check("closing the bar records when (for the screenshot wait)", 0 < time.monotonic() - ic.closed_at < 1 and ov.wait_before_shot_s() > 0)
pump(0.2)
check("...and 0.15 s later there's nothing left to wait for", ov.wait_before_shot_s() == 0.0)

# ============ instant hides (screenshots, the backup click)
fresh(); ov.hide_bubble()
check("screenshot hide: gone at once", not bb.isVisible() and not pill.isVisible())
ov.restore_bubble()
check("...and back fully open at once, no roll", bb.is_open() and not bb._rolling and bb.card_rect().y() == 33)
fresh(); bb._hide_btn.click(); settle(); ov.update_bubble_text("new while hidden")
ov.hide_bubble()
check("screenshot hide while hidden: the pill is off the screen too", not pill.isVisible() and not bb.isVisible())
ov.restore_bubble()
check("...the pill comes back (dot kept), the bubble stays hidden", pill.isVisible() and pill.has_dot() and not bb.isVisible())
fresh(); bb._hide_btn.click(); pump(0.08); ov.hide_bubble(); ov.restore_bubble()
check("a screenshot cutting a – roll-up short: the pill still appears", pill.isVisible() and not bb.isVisible())
fresh(); bb._hide_btn.click(); pump(0.08); ov.show_listening(0)
check("the talk key cutting a – roll-up short: the pill still appears", pill.isVisible())
ov.hide_listening()
fresh()
cr = bb.card_rect()
check("covers: a point on the card yes, beside it no", ov.covers(cr.center().x(), cr.center().y()) and not ov.covers(cr.x() - 30, cr.y()))
bb._hide_btn.click(); settle(); pr = pill.button_rect()
check("covers: the pill counts too, the hidden bubble doesn't", ov.covers(pr.center().x(), pr.center().y()) and not ov.covers(cr.center().x(), cr.center().y()))
ov.dismiss(); settle()

# ============ through Clicky: the screenshot paths, the backup click, Clicky needing the user
asyncio.set_event_loop(loop := asyncio.new_event_loop())
from clicky import state as st
import gate_fakes; gate_fakes.install(st)  # B3: the working window checked clear (fake)
st.CompanionStateMachine._warm_up = lambda self: None  # no network here
from google.genai import types
from clicky.llm.gemini import GeminiReply
from clicky.llm.model_router import ModelChoice, RoutedAnswer
from clicky.llm.prefixes import AskOptions
from clicky.screen.capture import CapturedScreen
from clicky.screen.monitors import MonitorInfo
from clicky.writing import fields as F
from clicky.writing import fill as FL
from clicky.writing.target import WritingTarget
ov2 = O.Overlay(); sm = st.CompanionStateMachine(ov2); b2, p2 = ov2._bubble, ov2._pill
def run(coro):
    task = asyncio.ensure_future(coro, loop=loop)
    while not task.done():
        loop.run_until_complete(asyncio.sleep(0.004)); app.processEvents()
    return task.result()
def pump2(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        loop.run_until_complete(asyncio.sleep(0.004)); app.processEvents()
SEEN = []
def seen(): SEEN.append((b2.isVisible(), p2.isVisible()))
SHOT = CapturedScreen(MonitorInfo(1, 0, 0, 1920, 1080), __import__("gate_fakes").jpeg(), 1600, 900, True)
st.cleared_screens = lambda *a, **k: seen() or [SHOT]
st.cleared_region = lambda *a, **k: seen() or SHOT
st.enumerate_monitors = lambda: [MonitorInfo(1, 0, 0, 1920, 1080)]
WIN = WritingTarget(61, 6161, "Mousepad", "notes", 100, 100, 1200, 800)
st.refresh_target = lambda t: t
class Router:
    def __init__(self, text="Here you go."): self.text = text
    async def answer(self, request, system_prompt, on_text, on_status, prefer_strong=False, strong_timeout_s=None, fast_tries=None):
        on_text(self.text)
        return RoutedAnswer(GeminiReply(text=self.text, finish_reason=types.FinishReason.STOP), ModelChoice("fast", "m", "low", 10), 1, None)
class Gem:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    async def generate_text(self, *a, **k): return ""
    async def aclose(self): pass
sm._gemini = Gem(); sm._web_search = None
sm._say = lambda *a, **k: None
clip = []
async def fake_clip(text): clip.append(text); return True
st.set_clipboard_text = fake_clip

def open_answer(hidden=False):
    ov2.dismiss(); pump2(0.35); ov2.update_bubble_text("earlier answer"); ov2.show_bubble(); pump2(0.35)
    if hidden:
        b2._hide_btn.click(); pump2(0.35)
    SEEN.clear()

for hidden in (False, True):
    what = "hidden with –" if hidden else "open"
    open_answer(hidden)
    run(sm._capture_target_window(WIN))
    check(f"where-to-type screenshot ({what}): bubble and pill off the screen during the shot", SEEN == [(False, False)], SEEN)
    check(f"...then back as they were, without rolling",
          (b2.is_open() and not b2._rolling and not p2.isVisible()) if not hidden else (p2.isVisible() and not b2.isVisible()))
    open_answer(hidden)
    run(sm._capture_for_writing(WIN))
    check(f"Write [NEED_SCREEN] screenshot ({what}): off the screen during the shot, back after", SEEN == [(False, False)]
          and ((b2.is_open() and not b2._rolling) if not hidden else p2.isVisible()), SEEN)
    open_answer(hidden)
    run(sm._capture_without_clicky(None, 1))
    check(f"typed Vision screenshot ({what}): off the screen during the shot, back after", SEEN == [(False, False)]
          and ((b2.is_open() and not b2._rolling) if not hidden else p2.isVisible()), SEEN)
    open_answer(hidden)
    run(sm._capture_without_clicky(QRect(10, 10, 300, 200), 1))
    check(f"typed Vision picked-area screenshot ({what}): off the screen during the shot", SEEN == [(False, False)], SEEN)

# a real typed Vision question: the "…" bubble comes only after the screenshot, never in it
SHOT_AT = []
def timed_capture(*a, **k):
    SHOT_AT.append(time.monotonic()); seen(); return [SHOT]
st.cleared_screens = timed_capture
real_sleep = asyncio.sleep
PAUSES = []
async def watch_sleep(d, *a, **k):
    if abs(d - 0.15) < 1e-9: PAUSES.append(d)
    return await real_sleep(d, *a, **k)
st.asyncio.sleep = watch_sleep
def typed_vision(start):
    """start: 'nothing' (bar just closed), 'open' (an answer still up), 'pill' (hidden with –)."""
    ov2.dismiss(); pump2(0.35)
    if start in ("open", "pill"):
        ov2.update_bubble_text("earlier answer"); ov2.show_bubble(); pump2(0.35)
    if start == "pill":
        b2._hide_btn.click(); pump2(0.35)
    SEEN.clear(); SHOT_AT.clear(); PAUSES.clear()
    sm._persisted.agent_mode = "vision"; sm._router = Router("The button is at the top.")
    t0 = time.monotonic()
    ov2.prompt_submitted.emit("where is the button", None, AskOptions())
    shown_right_after_enter = b2.isVisible()
    run(asyncio.gather(sm._current_task, return_exceptions=True)); pump2(0.4)
    return t0, shown_right_after_enter
t0, early = typed_vision("nothing")
check("typed Vision (nothing on screen): no bubble right after Enter, none in the screenshot", not early and SEEN == [(False, False)], SEEN)
check("...taken at once: no 0.15 s pause, no hide", PAUSES == [] and SHOT_AT and SHOT_AT[0] - t0 < 0.14, (PAUSES, SHOT_AT[0] - t0 if SHOT_AT else None))
check("...then the bubble rolls down with the answer", b2.isVisible() and "The button is at the top." in b2.text(), b2.text())
t0, _ = typed_vision("open")
check("typed Vision with an earlier answer still up: it's hidden for the shot (with the pause)", SEEN == [(False, False)] and PAUSES == [0.15], (SEEN, PAUSES))
check("...and the new answer shows after", b2.isVisible() and "The button is at the top." in b2.text())
t0, _ = typed_vision("pill")
check("typed Vision while hidden with –: the pill is off the screen for the shot", SEEN == [(False, False)] and PAUSES == [0.15], (SEEN, PAUSES))
check("...the pill is back with the dot, the bubble stays hidden", p2.isVisible() and p2.has_dot() and not b2.isVisible())
st.asyncio.sleep = real_sleep
st.cleared_screens = lambda *a, **k: seen() or [SHOT]
# the screenshot after the input bar or the listening pill closes waits 0.15 s from that moment
ic2, lp2 = ov2._input_card, ov2._listening
BAR_AT_SHOT = []
def timed_capture2(*a, **k):
    SHOT_AT.append(time.monotonic()); BAR_AT_SHOT.append((ic2.isVisible(), lp2.isVisible())); seen(); return [SHOT]
st.cleared_screens = timed_capture2
ov2.dismiss(); pump2(0.35); SEEN.clear(); SHOT_AT.clear(); BAR_AT_SHOT.clear()
sm._persisted.agent_mode = "vision"; sm._router = Router("The tab is at the top.")
ov2.show_input(); pump2(0.3)
ic2._line_edit.setText("which tab is open"); ic2._line_edit.returnPressed.emit()
closed = ic2.closed_at
run(asyncio.gather(sm._current_task, return_exceptions=True)); pump2(0.4)
check("typed Vision from the bar: the shot waits until 0.15 s after the bar closed",
      SHOT_AT and SHOT_AT[0] - closed >= 0.145, (SHOT_AT[0] - closed) if SHOT_AT else None)
check("...the bar, bubble and pill aren't on screen at the shot", BAR_AT_SHOT[:1] == [(False, False)] and SEEN[:1] == [(False, False)], (BAR_AT_SHOT, SEEN))
check("...not much more than that either (no extra delay)", SHOT_AT and SHOT_AT[0] - closed < 0.4, (SHOT_AT[0] - closed) if SHOT_AT else None)
ov2.dismiss(); pump2(0.35); SEEN.clear(); SHOT_AT.clear(); BAR_AT_SHOT.clear()
sm._router = Router("Voice answer.")
class Listener2:
    async def finish(self): return "what is this"
    async def cancel(self): pass
ov2.show_listening(0); pump2(0.2); ov2.hide_listening(); closed = lp2.closed_at
run(sm._finish_voice(Listener2(), None, None)); pump2(0.4)
check("voice Vision: the release shot waits until 0.15 s after the listening pill closed",
      SHOT_AT and SHOT_AT[0] - closed >= 0.145, (SHOT_AT[0] - closed) if SHOT_AT else None)
check("...and the pill isn't on screen at the shot", BAR_AT_SHOT[:1] == [(False, False)], BAR_AT_SHOT)
# the bar comes back in place after a where-to-type screenshot
ov2.dismiss(); pump2(0.35); ov2.show_input(); pump2(0.2); before = ic2.card_rect()
run(sm._capture_target_window(WIN)); pump2(0.1)
check("the bar is hidden for a screenshot and comes back in the same place", ic2.isVisible() and ic2.card_rect() == before, (before, ic2.card_rect()))
ov2.hide_input()
# a voice Vision question: the pill is off the screen at the release screenshot, then back
class Listener:
    def __init__(self, text): self.text = text
    async def finish(self): return self.text
    async def cancel(self): pass
open_answer(hidden=True); sm._router = Router("Voice answer.")
run(sm._finish_voice(Listener("where is the save button"), None, None)); pump2(0.4)
check("voice Vision question while hidden: the pill is off the screen at the release screenshot", SEEN and SEEN[0] == (False, False), SEEN)
check("...the pill is back with the dot, the bubble stays hidden", p2.isVisible() and p2.has_dot() and not b2.isVisible())

# the backup click
moves = []
async def fake_move(target, place): moves.append((b2.isVisible(), p2.isVisible())); return True, "", None
st.move_to = fake_move
open_answer(); cr = b2.card_rect()
run(sm._move_to_clear(WIN, F.Place(point=(cr.center().x(), cr.center().y()))))
check("backup click under the bubble: the bubble is off the screen for the click", moves == [(False, False)], moves)
check("...and back fully open after, without rolling", b2.is_open() and not b2._rolling)
moves.clear(); run(sm._move_to_clear(WIN, F.Place(point=(cr.x() - 50, cr.y() + 500))))
check("backup click elsewhere: the bubble stays put", moves == [(True, False)], moves)
open_answer(hidden=True); pr = p2.button_rect(); moves.clear()
run(sm._move_to_clear(WIN, F.Place(point=(pr.center().x(), pr.center().y()))))
check("backup click under the pill: the pill is off the screen for the click, then back", moves == [(False, False)] and p2.isVisible(), moves)
moves.clear(); run(sm._move_to_clear(WIN, F.Place(field=F.Field("0:1", "entry", "x", "", False, True, 0, 0, 5, 5, True, "", 0))))
check("a box reached through accessibility (no click): nothing hidden", moves == [(False, True)], moves)

# Clicky needs the user: it comes back by itself
open_answer(hidden=True)
run(sm._nothing_typed("draft", "Not typed: no box.", "Didn't type anything: no box.\n\ndraft"))
check("'Not typed' while hidden: the bubble rolls back down, the pill goes", not p2.isVisible() and b2.isVisible() and not ov2.bubble_hidden_by_user())
pump2(0.35)
open_answer(hidden=True)
run(sm._nothing_typed("draft", "Stopped before typing.", "draft", needs_user=False))
check("'Stopped before typing' (your own Esc): it stays hidden, the dot lights", p2.isVisible() and p2.has_dot() and not b2.isVisible())
open_answer(hidden=True)
outcome = FL.FillOutcome(rest=[F.Step("rest", "message")], why="couldn't reach the box")
run(sm._report_fill(outcome, F.CheckResult(F.GO), WIN))
check("part not typed while hidden: it comes back", b2.isVisible() and not p2.isVisible())
open_answer(hidden=True)
stopped = FL.FillOutcome(rest=[F.Step("rest", "message")], stopped=True)
run(sm._report_fill(stopped, F.CheckResult(F.GO), WIN))
check("typing stopped with Esc while hidden: it stays hidden", p2.isVisible() and not b2.isVisible())
open_answer(hidden=True)
st.WAIT_S = 0.2
run(sm._ask_name())
st.WAIT_S = 30.0
check("the name question while hidden: it comes back to ask", b2.isVisible() and not p2.isVisible())
open_answer(hidden=True)
async def short_wait():
    t = asyncio.ensure_future(sm._click_wait([F.Step("the text", "message", main=True)], F.CheckResult(F.UNSURE, steps=[F.Step("the text")])))
    await asyncio.sleep(0.05); t.cancel()
    await asyncio.gather(t, return_exceptions=True)
run(short_wait())
check("the click wait while hidden: it comes back (you need to see what to click)", b2.isVisible() and not p2.isVisible())
ov2.dismiss(); pump2(0.35)

print(f"{sum(PASS)}/{len(PASS)} passed")

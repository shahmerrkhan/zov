"""The web hands' "may I?" in the bubble: who can answer it, and what counts as no.

Usage: python offline_webhands_popup.py <repo> <state folder>. Fakes (harness_bg.py) on Qt's offscreen
screen; then the real bubble and a real mouse pointer in a child process, on the private virtual screen
of run_all.sh only. Never on your own screen.
"""
import os
import subprocess
import sys

if len(sys.argv) > 3 and sys.argv[3] == "pointer":  # the child: a real X screen, a real pointer
    sys.path.insert(0, sys.argv[1])
    import time

    from PyQt6.QtCore import QRect
    from PyQt6.QtWidgets import QApplication, QLineEdit
    from Xlib import X, display
    from Xlib.ext import xtest

    from clicky.ui.response_bubble import ResponseBubble

    app = QApplication([])
    x = display.Display()

    def pump(seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.005)

    mine = QLineEdit()  # stands for the window the user is typing in
    mine.setGeometry(100, 700, 300, 40)
    mine.show()
    pump(0.4)
    x.set_input_focus(int(mine.winId()), X.RevertToParent, X.CurrentTime)
    x.sync()
    bubble, answers, focus = ResponseBubble(), [], []
    bubble.ask_answered.connect(answers.append)

    def ask():
        bubble.set_text("May I?")
        bubble.set_ask(("Send", "Don't send"))
        bubble.show_at_top_centre(QRect(0, 0, 1920, 1080))

    def click(which):
        button = bubble.ask_buttons()[which]
        at = button.mapToGlobal(button.rect().center())
        for kind, detail, where in ((X.MotionNotify, 0, (at.x(), at.y())), (X.ButtonPress, 1, (0, 0)), (X.ButtonRelease, 1, (0, 0))):
            xtest.fake_input(x, kind, detail, x=where[0], y=where[1])
            x.sync()
            pump(0.1)
        focus.append(x.get_input_focus().focus.id == int(mine.winId()))

    ask()
    pump(1.5)
    focus.append(x.get_input_focus().focus.id == int(mine.winId()))
    click(0)
    click(1)
    bubble.set_ask(None)
    ask()
    pump(0.05)
    click(0)  # at once, before the question has been up for a moment
    print(answers, focus, flush=True)
    os._exit(0)

from harness_bg import *
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest

from clicky.ui import response_bubble as R

R._AskButton.WAIT_S = 0.0
R.Motion.BUBBLE_OPEN_MS = R.Motion.BUBBLE_CLOSE_MS = 20  # quicker, nothing here is about the roll
SAY = f"Press {MARK} on example.org?"


def begin(**more):
    """Nothing going on in the bubble, then the question."""
    setup(**more)
    ov.dismiss()
    sm._cancel_current_task()
    until(lambda: sm._state == st.CompanionState.IDLE)
    return asyncio.ensure_future(sm.ask_hands(SAY, "Send", "Don't send"), loop=loop)


def inside(call):
    """Run it as the app does: from the running event loop."""
    async def run():
        call()
    loop.run_until_complete(run())
    app.processEvents()


def shown():
    return [b.text() for b in ov._bubble.ask_buttons()]


def answer(task, limit=3.0):
    until(task.done, limit)
    return task.result() if task.done() and not task.cancelled() else None


def up(task):
    until(lambda: len(shown()) == 2)
    spin(0.08)  # the bubble has finished opening
    return task


def press(which):
    QTest.mouseClick(ov._bubble.ask_buttons()[which], Qt.MouseButton.LeftButton)
    app.processEvents()


task = up(begin())
check("the question and its two buttons are shown", bubble_text() == SAY and shown() == ["Send", "Don't send"], (bubble_text(), shown()))
check("the buttons never take focus, and showing the bubble doesn't either",
      all(b.focusPolicy() == Qt.FocusPolicy.NoFocus for b in ov._bubble.ask_buttons())
      and ov._bubble.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))
check("while it is up the bubble takes no focus, not even when clicked",
      bool(ov._bubble.windowHandle().flags() & Qt.WindowType.WindowDoesNotAcceptFocus))
check("they aren't quick replies (those can be typed or spoken)", ov.bubble_replies() == [])
inside(lambda: sm.report_hands("a result line", True))
spin(0.1)
check("another web-hands line waits: the question stays up", bubble_text() == SAY and shown() == ["Send", "Don't send"])
second = asyncio.ensure_future(sm.ask_hands("another", "Do it", "Don't"), loop=loop)
check("a second question while one is up: no, and the first one stays", answer(second) is False and bubble_text() == SAY)
press(0)
check("a mouse click on yes: yes", answer(task) is True)
check("...and the buttons are gone, and answers can be selected again", shown() == []
      and not ov._bubble.windowHandle().flags() & Qt.WindowType.WindowDoesNotAcceptFocus)
until(lambda: "a result line" in bubble_text())
check("...then the waiting line is shown", "a result line" in bubble_text(), bubble_text())
task = up(begin())
press(1)
check("a mouse click on no: no", answer(task) is False)

for what, attempt in {
    "a program's click()": lambda: ov._bubble.ask_buttons()[0].click(),
    "the space bar": lambda: QTest.keyClick(ov._bubble.ask_buttons()[0], Qt.Key.Key_Space),
    "Enter": lambda: QTest.keyClick(ov._bubble.ask_buttons()[0], Qt.Key.Key_Return),
    "the right mouse button": lambda: QTest.mouseClick(ov._bubble.ask_buttons()[0], Qt.MouseButton.RightButton),
    "a quick reply with the same word": lambda: None,
}.items():
    task = up(begin())
    attempt()
    app.processEvents()
    spin(0.1)
    check(f"{what} doesn't answer it", not task.done() and len(shown()) == 2)
    press(1)
    answer(task)

R._AskButton.WAIT_S = 30.0
task = up(begin())
press(0)
spin(0.1)
check("a click that was already on its way when it appeared doesn't answer it", not task.done())
R._AskButton.WAIT_S = 0.0
ov.dismiss()
answer(task)

for what, no in {
    "Esc": sm.escape_pressed,
    "the x": ov._bubble.stop_requested.emit,
    "opening the input bar": sm.trigger_open_input,
    "a new typed question, even the word on the button": lambda: ask("Send"),
}.items():
    task = up(begin())
    inside(no)
    check(f"{what} means no", answer(task) is False)
    check(f"...and the buttons are gone ({what})", shown() == [])
    ov.dismiss()
    until(lambda: sm._state == st.CompanionState.IDLE)

kept, st.HANDS_ASK_S = st.HANDS_ASK_S, 0.6
check("60 seconds is the wait", kept == 60.0)
task = begin()
check("no answer in time means no", answer(task) is False and shown() == [])
st.HANDS_ASK_S = kept
task = up(begin())
task.cancel()
spin(0.1)
check("the asker gives up (the page changed): the question goes", task.cancelled() and shown() == [] and sm._ask is None)

task = up(begin())
sm._act_task = object()
press(0)
check("a desktop acting task started meanwhile: even yes means no", answer(task) is False)
task = asyncio.ensure_future(sm.ask_hands(SAY, "Send", "Don't send"), loop=loop)
check("while a desktop acting task runs: no at once, nothing shown", answer(task) is False and shown() == [])
sm._act_task = None
setup()
ov.show_input()
app.processEvents()
task = asyncio.ensure_future(sm.ask_hands(SAY, "Send", "Don't send"), loop=loop)
check("while the input bar is open: no at once, and the bar stays", answer(task) is False and ov.input_visible())
ov.dismiss()
begun = begin()
up(begun)
ov.user_hide()
spin(0.5)
check("hidden with \"-\": nothing is answered", not begun.done())
sm._decline_ask()
answer(begun)
task = up(begin())
check("a question brings a hidden bubble back", ov._bubble.is_open() and len(shown()) == 2)
sm._decline_ask()
answer(task)
check("the question's words are never logged", not logged(MARK), logged(MARK)[:2])

if os.environ.get("CLICKY_TEST_SCREEN") == "virtual":
    env = dict(os.environ, QT_QPA_PLATFORM="xcb")
    done = subprocess.run([sys.executable, os.path.abspath(__file__), sys.argv[1], sys.argv[2], "pointer"], env=env,
                          capture_output=True, text=True, timeout=60, check=False)
    out = done.stdout.strip().splitlines()[-1:] or [done.stderr[-300:]]
    check("real bubble, real pointer: yes then no are heard, one clicked too soon isn't, focus never moves",
          out == ["[True, False] [True, True, True, True]"], out)
else:
    print("SKIP the real pointer: only on run_all.sh's virtual screen")
finish()

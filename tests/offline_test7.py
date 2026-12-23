"""UI redo checks (offscreen Qt): input box, modes, bubble, focus, listening pill, footer colour."""
import os, sys
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"  # no .env needed; a real key is never used
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
STEP = int(os.environ.get("UI_STEP", "99"))

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

from PyQt6.QtCore import QMimeData, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
app = QApplication([])
from clicky.ui.overlay import Overlay, _InputCard

# ---------- step 2: the growing input box
card = _InputCard(); card.apply_mode("vision", "", False); card.show_at_global(100, 100); app.processEvents()
le = card._line_edit
sent, cancelled = [], []
card.submitted.connect(sent.append); card.cancelled.connect(lambda: cancelled.append(1))
le.clear(); QTest.keyClicks(le, "first line"); QTest.keyClick(le, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
QTest.keyClicks(le, "second line"); app.processEvents()
check("Shift+Enter adds a line and doesn't send", sent == [] and le.text() == "first line\nsecond line", repr(le.text()))
QTest.keyClick(le, Qt.Key.Key_Return); app.processEvents()
check("Enter sends the exact text, line breaks kept", sent == ["first line\nsecond line"], sent)
sent.clear(); le.clear(); QTest.keyClicks(le, "keypad"); QTest.keyClick(le, Qt.Key.Key_Enter); app.processEvents()
check("keypad Enter sends too", sent == ["keypad"], sent)
sent.clear(); le.clear(); QTest.keyClick(le, Qt.Key.Key_Return); app.processEvents()
check("Enter on an empty box sends nothing", sent == [])

le.clear(); app.processEvents(); h1 = le.height(); heights = [h1]
for i in range(11):
    QTest.keyClick(le, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier); QTest.keyClicks(le, f"line {i}"); app.processEvents()
    heights.append(le.height())
grow = [b - a for a, b in zip(heights, heights[1:])]
check("box grows one line at a time", all(g > 0 for g in grow[:7]), heights)
check("stops growing at 8 lines, then scrolls", heights[7] == heights[-1] and le.visible_lines() == 8 and le.verticalScrollBar().maximum() > 0, (heights, le.visible_lines()))
le.clear(); app.processEvents()
check("shrinks back to one line when cleared", le.height() == h1, (le.height(), h1))
long = "word " * 60
le.setText(long); app.processEvents()
check("long text wraps and grows the box", le.visible_lines() > 1 and card.height() > 60, (le.visible_lines(), card.height()))

le.clear(); QTest.keyClicks(le, "half typed question"); QTest.keyClick(le, Qt.Key.Key_Escape); app.processEvents()
check("Esc closes the bar when it has text (nothing sent)", cancelled == [1] and sent == [])
le.clear(); QTest.keyClick(le, Qt.Key.Key_Escape); app.processEvents()
check("Esc closes the bar when empty", cancelled == [1, 1])
le.clear(); md = QMimeData(); md.setText("pasted\nwith a break"); le.insertFromMimeData(md); app.processEvents()
check("paste keeps line breaks, plain text only", le.text() == "pasted\nwith a break")
check("Tab doesn't type a tab", le.tabChangesFocus())

ov = Overlay(); ov.show_input_with_text("Fix the failing test."); app.processEvents()
ic = ov._input_card
check("voice Code-mode pre-fill still lands in the box, cursor at the end",
      ic._line_edit.text() == "Fix the failing test." and ic._line_edit.cursorPosition() == len("Fix the failing test."))

# ---------- step 3: input bar look, modes, chips
if STEP >= 3:
    import json
    from clicky import state as st
    import gate_fakes; gate_fakes.install(st)  # B3: the working window checked clear (fake)
    from clicky.state_store import load_state
    ov3 = Overlay(); sm3 = st.CompanionStateMachine(ov3); c3 = ov3._input_card
    ov3.apply_agent_mode("vision", "", False); sm3._persisted.agent_mode = "vision"
    ov3.show_input(); app.processEvents()
    sw = c3._mode_switch
    def saved_mode():
        path = os.path.join(sys.argv[2], "clicky", "state.json")
        return json.load(open(path)).get("agent_mode") if os.path.exists(path) else None
    sw.button("code").click(); app.processEvents()
    check("click Code: switches; nothing is saved", c3._mode == "code" and sm3._persisted.agent_mode == "code" and saved_mode() is None and c3._code_row.isVisibleTo(c3))
    check("after a reload Clicky starts in Vision (also after Code)", load_state().agent_mode == "vision")
    sm3._on_workspace_changed("/tmp/ws-check"); sm3._on_allow_shell_changed(True); sm3.set_voice_on(False)
    reloaded = load_state()
    check("workspace, shell and Voice settings are still remembered after a reload",
          reloaded.claude_code_workspace == "/tmp/ws-check" and reloaded.claude_code_allow_shell is True and reloaded.voice_on is False and saved_mode() is None)
    sm3._on_allow_shell_changed(False); sm3.set_voice_on(True)
    QTest.keyClick(c3._line_edit, Qt.Key.Key_1, Qt.KeyboardModifier.AltModifier); app.processEvents()
    check("Alt+1 switches to vision", c3._mode == "vision" and sm3._persisted.agent_mode == "vision" and sw.button("vision").isChecked())
    QTest.keyClick(c3._line_edit, Qt.Key.Key_2, Qt.KeyboardModifier.AltModifier); app.processEvents()
    check("Alt+2 switches to code", c3._mode == "code" and sm3._persisted.agent_mode == "code")
    emitted = []; c3.mode_changed.connect(emitted.append)
    check("Write is enabled", sw.button("writing").isEnabled() and "Alt+3" in sw.button("writing").toolTip())
    QTest.keyClick(c3._line_edit, Qt.Key.Key_3, Qt.KeyboardModifier.AltModifier); app.processEvents()
    check("Alt+3 and Write switch to writing; nothing saved", c3._mode == "writing" and emitted == ["writing"] and sm3._persisted.agent_mode == "writing" and saved_mode() is None and sw.button("writing").isChecked())
    sw.button("code").click(); app.processEvents(); emitted.clear()
    sw.button("writing").click(); app.processEvents()
    check("clicking Write switches to writing too", c3._mode == "writing" and emitted == ["writing"])
    ov3.apply_agent_mode("writing", "", False); app.processEvents()
    check("writing is accepted on screen", c3._mode == "writing")
    ov3.apply_agent_mode("bogus", "", False); app.processEvents()
    check("an unknown mode falls back to vision on screen", c3._mode == "vision")
    ov3.apply_agent_mode("code", "", False); sm3._persisted.agent_mode = "code"; app.processEvents()
    ov3.apply_agent_mode("vision", "", False)
    check("typed text unaffected by Alt shortcuts", "1" not in c3._line_edit.text() and "2" not in c3._line_edit.text(), repr(c3._line_edit.text()))
    le3 = c3._line_edit; le3.clear(); QTest.keyClicks(le3, "who won"); app.processEvents()
    row = [c3._options.button(n) for n in ("strong", "search", "write", "speak", "extra_short", "short", "medium", "long")]
    no_focus = [w for w in [*sw._buttons.values(), c3._area_btn, c3._badge_clear, c3._workspace_btn, c3._shell_btn, c3._options, *row]
                if w.focusPolicy() != Qt.FocusPolicy.NoFocus]
    check("no button in the bar can take focus", no_focus == [], no_focus)
    sw.button("code").click(); app.processEvents()
    check("clicking a mode keeps typing focus in the box", app.focusWidget() in (le3, None))
    sw.button("vision").click(); app.processEvents()
    check("hint line mentions the talk key (voice on)", "Fn+F5" in c3._hint.text())
    check("bar is 640 px wide inside", c3._card.width() == 640)

# ---------- step 4: bubble look and layout
if STEP >= 4:
    from PyQt6.QtCore import QPoint
    from PyQt6.QtWidgets import QLineEdit, QWidget
    from clicky.ui.response_bubble import ResponseBubble
    # a stand-in "user window" that has focus
    other = QWidget(); other.setWindowTitle("other app"); field = QLineEdit(other); other.show(); other.activateWindow(); field.setFocus(); app.processEvents()
    focus_before = app.focusWidget()
    from PyQt6.QtCore import QRect, QSize
    b = ResponseBubble(); b.show_at_top_centre(QRect(0, 25, 1920, 1055)); QTest.qWait(320)  # the roll-down takes 260 ms
    b.set_text("…"); b.set_text("streaming " * 40); b.set_footer("sources: <a href='https://python.org'>python.org</a>"); b.set_mode("vision"); b.set_said("where is it"); b.set_explanation("typed it"); app.processEvents()
    # (Whether the window gets activated is checked on the real screen in real_focus_test.py;
    #  the offscreen test platform activates every window it shows.)
    grabby = [type(w).__name__ + ":" + w.objectName() for w in b.findChildren(QWidget)
              if w.focusPolicy() not in (Qt.FocusPolicy.NoFocus, Qt.FocusPolicy.ClickFocus)]
    check("nothing in the bubble takes focus by itself (Tab/wheel/show)", grabby == [], grabby)
    check("answer text takes focus only when clicked (for copy)", b._label.focusPolicy() == Qt.FocusPolicy.ClickFocus)
    check("× and footer can't take focus", b._stop.focusPolicy() == Qt.FocusPolicy.NoFocus and b._footer.focusPolicy() == Qt.FocusPolicy.NoFocus)
    check("bubble text max width is 560 px", b._label.maximumWidth() == 560 and b._footer.maximumWidth() == 560)
    b.set_text("x " * 2000); app.processEvents()
    check("long answers stop growing at the max height and scroll", b._scroll.height() <= 520 and b._scroll.verticalScrollBar().maximum() > 0)
    sb = b._scroll.verticalScrollBar(); b.set_text("y " * 2100); app.processEvents(); app.processEvents()
    check("auto-follow keeps the newest text in view", sb.value() >= sb.maximum() - 12, (sb.value(), sb.maximum()))
    check("mode tag shows the mode", b._mode_tag.text() == "Vision" and b._mode_tag.isVisibleTo(b))
    b.set_mode("code"); check("mode tag follows the mode", b._mode_tag.text() == "Code")
    b.set_mode(None); check("no mode -> no tag", not b._mode_tag.isVisibleTo(b))
    check("'you said' line shown for voice", b._said.text() == "you said: where is it" and b._said.isVisibleTo(b))
    b.set_said(""); check("'you said' hidden when empty", not b._said.isVisibleTo(b))
    check("explanation strip shown when set", b._explain.isVisibleTo(b) and b._explain.text() == "typed it")
    b.set_explanation(""); check("explanation strip hidden when empty", not b._explain.isVisibleTo(b))
    links = []; b.link_clicked.connect(links.append); b._footer.linkActivated.emit("https://python.org")
    check("footer links still clickable", links == ["https://python.org"])
    b.set_text("…"); app.processEvents()
    check("thinking dots still show and clear the footer", b._stack.currentIndex() == b._thinking_index and not b._footer.isVisibleTo(b))
    b.set_mode("vision"); b.set_said("drag me"); b.set_text("answer"); app.processEvents()
    check("a short answer after a long one gets a short bubble, scrolled to the top", b._label.height() < 40 and b._scroll.height() < 60 and b._label.y() == 0, (b._label.geometry(), b._scroll.height()))
    hdr = b._mode_tag.mapTo(b._card, QPoint(3, 3)); said = b._said.mapTo(b._card, QPoint(3, 3)); body = b._label.mapTo(b._card, QPoint(3, 3))
    from PyQt6.QtCore import QPointF
    from PyQt6.QtGui import QMouseEvent
    def press_move(local, by):
        ev = lambda t, p, btns: QMouseEvent(t, QPointF(p), QPointF(b._card.mapToGlobal(p)), Qt.MouseButton.LeftButton, btns, Qt.KeyboardModifier.NoModifier)
        b._card.mousePressEvent(ev(QMouseEvent.Type.MouseButtonPress, local, Qt.MouseButton.LeftButton))
        b._card.mouseMoveEvent(ev(QMouseEvent.Type.MouseMove, local + by, Qt.MouseButton.LeftButton))
        b._card.mouseReleaseEvent(ev(QMouseEvent.Type.MouseButtonRelease, local + by, Qt.MouseButton.NoButton))
        app.processEvents()
    pos0 = b.pos(); press_move(hdr, QPoint(120, 80)); press_move(said, QPoint(-90, 40))
    check("nothing drags the bubble (header, 'you said' line)", b.pos() == pos0 and not b._user_sized, (pos0, b.pos()))
    size0 = b.size(); corner = QPoint(b._card.width() - 4, b._card.height() - 4); press_move(corner, QPoint(60, 50))
    check("...the corner still resizes", b.size() == size0 + QSize(60, 50) and b._user_sized and b.pos() == pos0, (size0, b.size()))
    b._card.user_resized.emit(); b.set_text("z " * 3000); app.processEvents()
    check("after a manual resize, new text doesn't resize the bubble", b._user_sized)
    b.set_text("…"); check("next answer goes back to auto size", not b._user_sized)
    b.hide(); other.hide()

# ---------- step 5: wiring (mode tag, "you said", footer colour rename)
if STEP >= 5:
    import asyncio
    from google.genai import types
    from clicky import state as st
    import gate_fakes; gate_fakes.install(st)  # B3: the working window checked clear (fake)
    from clicky.llm import web_search as W
    from clicky.llm.gemini import GeminiReply
    from clicky.llm.model_router import ModelChoice, RoutedAnswer
    from clicky.screen.capture import CapturedScreen
    from clicky.screen.monitors import MonitorInfo
    from clicky.ui.design import Colors
    st.cleared_screens = lambda i: [CapturedScreen(MonitorInfo(1, 0, 0, 1920, 1080), __import__("gate_fakes").jpeg(), 1600, 900, True)]
    src = open(os.path.join(sys.argv[1], "clicky", "state.py")).read()
    check("state.py no longer uses the old link colour name", "ACCENT_BLUE_DEEP" not in src)
    ov5 = Overlay(); sm5 = st.CompanionStateMachine(ov5); b5 = ov5._bubble
    ov5.show_cursor_at = lambda x, y: None; ov5.fly_cursor_to = lambda x, y: None
    class R:
        CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
        async def answer(self, request, system_prompt, on_text, on_status, prefer_strong=False):
            on_text("the format menu is at the bottom. [POINT:none]")
            return RoutedAnswer(GeminiReply(text="the format menu is at the bottom. [POINT:none]", finish_reason=types.FinishReason.STOP), ModelChoice("fast", "m", "medium", 10), 1, None)
    class S:
        CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
        async def search(self, q): return W.SearchOutcome(q, [W.SearchResult("Py", "https://python.org", "x")], credits_used=2)
        async def aclose(self): pass
    sm5._router = R(); sm5._web_search = S(); sm5._persisted.agent_mode = "vision"
    opened = []; st.open_with_command = lambda url, cmd: opened.append(url)
    from clicky.llm.prefixes import AskOptions, ParsedPrompt
    ov5.prompt_submitted.emit("where is the export format", None, AskOptions(search=True)); app.processEvents()
    QTest.qWait(320)  # the roll-down takes 260 ms
    check("typed question: mode tag 'Vision', no 'you said' line", b5._mode_tag.text() == "Vision" and b5._mode_tag.isVisibleTo(b5) and not b5._said.isVisibleTo(b5))
    asyncio.run(sm5._current_task) if False else None
    loop = asyncio.new_event_loop()
    loop.run_until_complete(sm5._run_vision(ParsedPrompt(__import__("gate_fakes").words("where is the export format"), search=True), 1, None))
    foot = b5._footer.text()
    check("footer renders with sources in the new link colour", f"color: {Colors.LINK}" in foot and "python.org</a>" in foot, foot[:120])
    check("usage merged into one quieter line, still says 'today (estimate)'",
          foot.count("today (estimate)") == 1 and "search credits:" in foot and "search credits this month" not in foot and f"color: {Colors.TEXT_FAINT}" in foot)
    b5._footer.linkActivated.emit("https://python.org"); app.processEvents()
    check("clicking a footer link still opens it", opened == ["https://python.org"])
    check("answer text has no 'you said' mixed in", b5._label.text() == "the format menu is at the bottom.")
    sm5._persisted.agent_mode = "code"
    class FakeClaude:
        async def stream_response(self, request):
            yield "done"
    sm5._claude_code = FakeClaude()
    ov5.prompt_submitted.emit("fix it", None, AskOptions()); app.processEvents()
    check("code question: mode tag 'Code'", b5._mode_tag.text() == "Code")
    loop.run_until_complete(asyncio.sleep(0.05))
    sm5._persisted.agent_mode = "vision"

# ---------- step 6/7: pill, panel, area picker, cursor
if STEP >= 7:
    from PyQt6.QtCore import QPoint, QRect
    from PyQt6.QtWidgets import QWidget
    from clicky.ui.listening import ListeningPill
    from clicky.ui.panel import ControlPanel
    from clicky.ui.area_selector import AreaSelectorOverlay
    from clicky.ui.cursor import BlueCursor
    pill = ListeningPill(); pill.show_near(200, 200); pill.set_seconds(67); app.processEvents()
    check("pill shows the timer", pill.text() == "Listening  1:07 · let go to send", pill.text())
    check("pill can never take focus", bool(pill.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)
          and all(w.focusPolicy() == Qt.FocusPolicy.NoFocus for w in [pill, *pill.findChildren(QWidget)]))
    pill.hide()
    panel = ControlPanel("Ctrl+Alt+Space", " Or hold <b>Fn+F5</b> to ask by voice."); quit_clicks = []
    panel.quit_requested.connect(lambda: quit_clicks.append(1)); panel.show_near_cursor(); app.processEvents()
    img = panel.grab().toImage()
    check("tray panel paints", not img.isNull() and img.width() > 300)
    from PyQt6.QtWidgets import QPushButton
    panel.findChild(QPushButton, "quit").click()
    check("panel's Quit still works", quit_clicks == [1])
    panel.hide()
    sel = AreaSelectorOverlay(); sel.begin(); app.processEvents()
    QTest.mousePress(sel, Qt.MouseButton.LeftButton, pos=QPoint(100, 100)); QTest.mouseMove(sel, QPoint(400, 300)); app.processEvents()
    check("area picker paints mid-drag", not sel.grab().toImage().isNull())
    QTest.keyClick(sel, Qt.Key.Key_Escape); app.processEvents()
    cur = BlueCursor(); cur.show_at(300, 300); app.processEvents()
    check("cursor paints (recoloured, same shape)", not cur.grab().toImage().isNull())
    cur.hide()

# ---------- step 8: old names gone
if STEP >= 8:
    import glob
    from clicky.ui import design
    check("old link colour name no longer exists", not hasattr(design.Colors, "ACCENT_BLUE_DEEP"))
    leftovers = [f for f in glob.glob(os.path.join(sys.argv[1], "clicky", "**", "*.py"), recursive=True)
                 if any(n in open(f).read() for n in ("ACCENT_BLUE_DEEP", "SURFACE_METAL", "TEXT_ON_METAL", "METAL_"))]
    check("nothing in the project uses the old colour names", leftovers == [], leftovers)

print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)

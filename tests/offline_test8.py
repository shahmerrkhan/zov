"""Writing mode checks (offscreen Qt + fakes). Anything that types runs in real_writing_test.py
against scratch windows only."""
import asyncio, os, sys
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["TAVILY_API_KEY"] = ""
STEP = int(os.environ.get("WRITING_STEP", "99"))

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
app = QApplication([])

# ---------- step 2: the write button and "write mode"
from clicky.llm.prefixes import parse_spoken_prefixes
spoken = {
    "Write mode, tell Sarah the deploy slipped.": (True, False, False, "Tell Sarah the deploy slipped."),
    "write-mode power mode: answer this": (True, True, False, "Answer this"),
    "Web search write mode reply with the price": (True, False, True, "Reply with the price"),
    "What does write mode do?": (False, False, False, "What does write mode do?"),
    "Power mode, where is it?": (False, True, False, "Where is it?"),
}
bad = [(k, (r.write, r.strong, r.search, r.question)) for k, v in spoken.items() if ((r := parse_spoken_prefixes(k)).write, r.strong, r.search, r.question) != v]
check(f"'write mode' keyword at the start only ({len(spoken)} cases)", not bad, bad)
check("keyword label", parse_spoken_prefixes("write mode x").prefix_text == "write mode")
from clicky.ui.overlay import _InputCard
card = _InputCard(); card.apply_mode("vision", "", False); card.show_at_global(100, 100); app.processEvents()
check("write button shown in Vision", card._options.button("write").isVisibleTo(card))
card.apply_mode("writing", "", False)
check("no write button in Write mode (already on)", not card._options.button("write").isVisibleTo(card))
card.apply_mode("code", "", False)
check("no write button in Code mode", not card._options.button("write").isVisibleTo(card))

# ---------- step 3: drafting in the bubble (no typing)
if STEP >= 3:
    from google.genai import types
    from clicky import state as st
    import gate_fakes; gate_fakes.install(st)  # B3: the working window checked clear (fake)
    st.CompanionStateMachine._warm_up = lambda self: None  # no network here; the warm-up is tested in offline_speed
    from clicky.config import settings
    from clicky.llm.gemini import GeminiReply
    from clicky.llm.model_router import ModelChoice, ModelRouter, RoutedAnswer, RouterError
    from clicky.llm.prompts import COMPANION_TEXT_RESPONSE_SYSTEM_PROMPT, WRITING_SYSTEM_PROMPT
    from clicky.ui.overlay import Overlay
    from clicky.screen.capture import CapturedScreen
    from clicky.screen.monitors import MonitorInfo
    st.cleared_screens = lambda i: [CapturedScreen(MonitorInfo(1, 0, 0, 1920, 1080), __import__("gate_fakes").jpeg(), 1600, 900, True)]
    # The where-to-type check (fields.py / fill.py have their own suites): a fake that puts the
    # whole draft in one box, and a fake focus move. Nothing real is listed, focused or clicked.
    from clicky.writing import fields as WF
    PLAN_BOX = WF.Field("0:1", "text", "Message Body", "", True, False, 10, 20, 500, 300, True, "", 0)
    plan_checks = []; plan_earlier = []
    async def fake_check(draft, request, target, client, fast, strong, limits, capture, *a, **k):
        plan_checks.append((draft, request, target)); plan_earlier.append(list(k.get("earlier", [])))
        if target is None:
            return WF.CheckResult(WF.FAILED, why="there was no window to type into")
        return WF.CheckResult(WF.GO, steps=[WF.Step(draft, "message", WF.TYPE, WF.Place(field=PLAN_BOX), True)], decided_by="fast")
    async def fake_move(target, place): return True, "", PLAN_BOX
    st.check_plan, st.move_to = fake_check, fake_move
    class Limits:
        def is_daily_limited(self, m): return False
        def mark_daily_limited(self, m): pass
    FAST = ModelChoice("fast", "gemini-3.5-flash-lite", "medium", 10); STRONG = ModelChoice("strong", "gemini-3.8-flash", "medium", 20)
    r = ModelRouter(None, FAST, STRONG, 90, Limits())
    plan_w = r._plan(True, 30); plan_p = r._plan(True); plan_d = r._plan(False)
    check("router: writing gives the strong model 30 s first", plan_w[0][1].role == "strong" and plan_w[0][1].first_word_timeout_s == 30 and plan_w[1][1].role == "fast")
    check("router: /p keeps 90 s, default order unchanged", plan_p[0][1].first_word_timeout_s == 90 and plan_d[0][1].role == "fast")
    plan_f = r._plan(False, None, 2)
    check("router: plain Write drafts go fast, fast, strong (takeover timer)",
          [c.role for _, c in plan_f] == ["fast", "fast", "strong"] and plan_f[2][1].first_word_timeout_s == STRONG.first_word_timeout_s)
    check("setting WRITING_STRONG_TIMEOUT_S defaults to 30", settings.writing_strong_timeout_s == 30)
    DRAFT = "Hi Sarah, the deploy slipped because the migration failed twice. Could we move the demo to Friday?"
    class R:
        def __init__(self, text=DRAFT, error=None): self.text, self.error, self.calls = text, error, []
        async def answer(self, request, system_prompt, on_text, on_status, prefer_strong=False, strong_timeout_s=None, fast_tries=None):
            self.calls.append(dict(request=request, system=system_prompt, strong=prefer_strong, timeout=strong_timeout_s, fast_tries=fast_tries))
            if self.error: raise self.error
            on_text(self.text)
            return RoutedAnswer(GeminiReply(text=self.text, finish_reason=types.FinishReason.STOP), STRONG, 1, None)
    ov = Overlay(); sm = st.CompanionStateMachine(ov); b = ov._bubble
    ov.show_cursor_at = lambda x, y: None; ov.fly_cursor_to = lambda x, y: None
    loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)
    from clicky.llm.prefixes import AskOptions
    def submit(text, mode="vision", router=None, write=False, strong=False):
        sm._persisted.agent_mode = mode; sm._router = router or R(); sm._web_search = None
        ov.prompt_submitted.emit(text, None, AskOptions(write=write, strong=strong)); app.processEvents()
        if sm._current_task is not None:
            loop.run_until_complete(sm._current_task)
        return sm._router
    q0 = sm._usage.usage.questions
    rt = submit("ok so tell sarah the deploy slipped bc migration failed twice, demo friday?", write=True)
    c = rt.calls[0]
    check("write button in vision -> writing: fast first (fast, fast, strong), no strong timer",
          c["strong"] is False and c["timeout"] is None and c["fast_tries"] == 2 and c["system"].startswith(WRITING_SYSTEM_PROMPT[:40]), c)
    check("request text exactly as typed", c["request"].user_prompt == "ok so tell sarah the deploy slipped bc migration failed twice, demo friday?")
    check("writing reads no screen by default (no images sent)", c["request"].images == [])
    check("bubble: Write tag and the draft", b._mode_tag.text() == "Write" and DRAFT in b._label.text())
    check("no window remembered: the check fails, nothing typed, the approved wording above the draft",
          b._label.text() == WF.FAILED_TEXT + "\n\n" + DRAFT and plan_checks[-1] == (DRAFT, "ok so tell sarah the deploy slipped bc migration failed twice, demo friday?", None), b._label.text())
    check("draft remembered and counted", sm._memory.recent[-1].assistant_text == DRAFT and sm._usage.usage.questions == q0 + 1)
    rt = submit("tell sarah the demo moved to friday", write=True, strong=True)
    c = rt.calls[0]
    check("write + strong button: unchanged, strong first with the 30 s limit, then fast",
          c["strong"] is True and c["timeout"] == 30 and c["fast_tries"] is None, c)
    rt = submit("where is the export button")
    check("ordinary vision question unchanged", rt.calls[0]["system"].startswith(COMPANION_TEXT_RESPONSE_SYSTEM_PROMPT[:40]) and rt.calls[0]["strong"] is False and rt.calls[0]["timeout"] is None and rt.calls[0]["fast_tries"] is None)
    rt = submit("   ", write=True)
    check("write with nothing typed asks what to write", rt.calls == [] and b._label.text() == "type what to write first.", b._label.text())
    class FakeClaude:
        def __init__(self): self.prompts = []
        async def stream_response(self, request):
            self.prompts.append(request.prompt); yield "done"
    sm._claude_code = FakeClaude()
    rt = submit("fix it", mode="code", write=True)
    check("write ignored in Code mode (goes to Claude Code as typed)", sm._claude_code.prompts == ["fix it"] and rt.calls == [])
    rt = submit("say thanks", write=True, router=R(text="Thanks for the update! [POINT:none]"))
    check("stray tags never reach the draft", b._label.text().endswith("\n\nThanks for the update!") and "POINT" not in b._label.text())
    rt = submit("say thanks", write=True, router=R(error=RouterError("both gemini models were busy. try again in a bit.")))
    check("router error shown in the bubble", b._label.text() == "both gemini models were busy. try again in a bit.")

# ---------- step 4: screen only when asked
if STEP >= 4:
    from clicky.llm.prefixes import ParsedPrompt
    from clicky.writing.screen_request import NEED_SCREEN, SCREENSHOT_LABEL, voice_asks_for_screen
    captures = []
    def fake_capture(i):
        captures.append({"bubble_visible": ov._bubble.isVisible(), "input_visible": ov._input_card.isVisible()})
        return [CapturedScreen(MonitorInfo(1, 0, 0, 1920, 1080), __import__("gate_fakes").jpeg(), 1600, 900, True),
                CapturedScreen(MonitorInfo(2, 1920, 0, 1920, 1080), __import__("gate_fakes").jpeg(), 1600, 900, False)]
    st.cleared_screens = fake_capture
    st._monitor_index_at_cursor = lambda: 1
    class Seq(R):
        def __init__(self, replies): super().__init__(); self.replies = list(replies)
        async def answer(self, request, system_prompt, on_text, on_status, prefer_strong=False, strong_timeout_s=None, fast_tries=None):
            self.calls.append(dict(images=list(request.images), system=system_prompt, request=request))
            text = self.replies.pop(0); on_text(text)
            return RoutedAnswer(GeminiReply(text=text, finish_reason=types.FinishReason.STOP), STRONG, 1, None)
    captures.clear(); shown = []
    orig_update = ov.update_bubble_text; ov.update_bubble_text = lambda t: (shown.append(t), orig_update(t))
    rt = submit("tell sarah thanks for the quick fix", write=True, router=Seq([DRAFT]))
    check("words-only draft: one call, no screenshot", len(rt.calls) == 1 and captures == [] and rt.calls[0]["images"] == [] and "[NEED_SCREEN]" in rt.calls[0]["system"])
    captures.clear(); shown.clear()
    rt = submit("reply to this saying yes", write=True, router=Seq([NEED_SCREEN, DRAFT]))
    check("[NEED_SCREEN] -> exactly one screenshot, then a second call with it", len(rt.calls) == 2 and len(captures) == 1 and rt.calls[1]["images"] and rt.calls[1]["images"][0].label == SCREENSHOT_LABEL)
    check("only the screen under the cursor is sent", len(rt.calls[1]["images"]) == 1)
    check("Clicky's bubble and input bar hidden during the screenshot", captures[0] == {"bubble_visible": False, "input_visible": False}, captures)
    check("the marker is never shown in the bubble", not any("NEED_SCREEN" in t for t in shown) and b._label.text().endswith(DRAFT))
    check("second call says the screenshot is attached", "screenshot of the window the user was in is attached" in rt.calls[1]["system"])
    captures.clear()
    rt = submit("reply to this", write=True, router=Seq([NEED_SCREEN, NEED_SCREEN]))
    check("model asking twice -> 'empty draft', no third call", len(rt.calls) == 2 and len(captures) == 1 and "empty draft" in b._label.text())
    ov.update_bubble_text = orig_update
    phrases = {"reply to this saying I'm in": True, "Answer this email, tell them no": True, "respond to that message politely": True,
               "reply to this comment": True, "tell sarah thanks": False, "write a note about the reply": False, "answer the phone later": False}
    bad = [k for k, v in phrases.items() if voice_asks_for_screen(k) != v]
    check(f"voice phrase list ({len(phrases)} cases)", not bad, bad)
    captures.clear(); sm._router = Seq([DRAFT])
    loop.run_until_complete(sm._run_writing(ParsedPrompt(question=__import__("gate_fakes").words("Reply to this saying I'm in"), write=True), said="write mode, reply to this saying I'm in"))
    check("voice phrase -> screenshot right away, first call already has it", len(captures) == 1 and len(sm._router.calls) == 1 and sm._router.calls[0]["images"])
    captures.clear(); sm._router = Seq([DRAFT])
    loop.run_until_complete(sm._run_writing(ParsedPrompt(question=__import__("gate_fakes").words("Tell sarah thanks"), write=True), said="write mode tell sarah thanks"))
    check("voice without a phrase -> no screenshot (model decides)", captures == [] and sm._router.calls[0]["images"] == [])
    captures.clear(); sm._router = Seq([NEED_SCREEN, DRAFT])
    loop.run_until_complete(sm._run_writing(ParsedPrompt(question=__import__("gate_fakes").words("Say yes to the invite"), write=True), said="write mode say yes to the invite"))
    check("voice without a phrase, model asks -> screenshot then", len(captures) == 1 and len(sm._router.calls) == 2)

# ---------- step 5: remembering where you were
if STEP >= 5:
    # fake Esc grab from here on: no step may grab the real Esc key on the user's display
    grabs = []
    class FakeEsc:
        ok = True
        def __init__(self, on_escape, deadline_s, what="typing"):
            self.on_escape, self.deadline_s, self.what, self.released, self.expired = on_escape, deadline_s, what, False, False
            grabs.append(self)
        def acquire(self): return FakeEsc.ok
        def extend(self, seconds): self.deadline_s += seconds
        def release(self): self.released = True
    st.EscGrab = FakeEsc
    from clicky.writing import target as T
    term = T.WritingTarget(11, 999, "Xfce4-terminal", "bash", 0, 0, 800, 600)
    web = T.WritingTarget(22, 998, "Opera", "Gmail", 10, 20, 1200, 900)
    check("terminal detected by program name", term.is_terminal and not web.is_terminal and term.app_name == "xfce4-terminal")
    from clicky.writing import typer as TY
    check("explanation names the app and the method", TY.explanation(TY.TypeResult(True, TY.Method.PASTE, "x", 1), web, False) == "Typed into opera (pasted).")
    check("explanation for no target", TY.explanation(TY.TypeResult(False, why_not="there was no window to type into"), None, True)
          == "Not typed: there was no window to type into. The draft is copied to your clipboard.")
    seen = []
    st.active_window_target = lambda: seen.append("noted") or web
    sm._writing_target = None; sm.trigger_open_input(); app.processEvents()
    check("hotkey notes the target before the input bar opens", sm._writing_target == web and seen == ["noted"])
    st.active_window_target = lambda: None  # e.g. Clicky's own window was active
    sm.trigger_open_input(); app.processEvents()
    check("Clicky's own window active -> previous target kept", sm._writing_target == web)
    ov.dismiss(); app.processEvents()
    typed_calls = []
    class FakeTyper:
        result = None
        async def activate(self, target): return True
        async def type_draft(self, target, draft, cancel, where="caret"):
            typed_calls.append((target, draft)); return FakeTyper.result or TY.TypeResult(True, TY.Method.PASTE, draft, len(draft))
        async def rewrite_part(self, target, old, new, cancel): raise AssertionError('no rewrite expected')
        async def aclose(self): pass
    clipboard = []
    async def fake_set_clip(text): clipboard.append(text); return True
    st.set_clipboard_text = fake_set_clip
    sm._typer = FakeTyper()
    regions = []
    st.refresh_target = lambda t: t
    st.cleared_region = lambda x, y, w, h: regions.append((x, y, w, h)) or CapturedScreen(MonitorInfo(1, 0, 0, 1920, 1080), __import__("gate_fakes").jpeg(), w, h, True)
    captures.clear(); sm._writing_target = web
    rt = submit("reply to this", write=True, router=Seq([NEED_SCREEN, DRAFT]))
    check("screenshot = only the remembered window", regions == [(10, 20, 1200, 900)] and captures == [] and len(rt.calls[1]["images"]) == 1)
    QTest.qWait(320)  # the roll-down takes 260 ms
    check("bubble explains where it typed", b._explain.text() == "Typed into Message Body. Nothing was sent: check it and press Send yourself." and b._explain.isVisibleTo(b), b._explain.text())
    check("the check ran first, on the draft and the request, for the remembered window", plan_checks[-1] == (DRAFT, "reply to this", web))
    st.refresh_target = lambda t: None; regions.clear(); captures.clear()
    rt = submit("reply to this", write=True, router=Seq([NEED_SCREEN, DRAFT]))
    check("remembered window gone -> falls back to the screen under the cursor", regions == [] and len(captures) == 1)

# ---------- step 6: typing (logic only; real typing in real_writing_test.py on scratch windows)
if STEP >= 6:
    check("terminal text: line breaks become spaces, no trailing newline", TY.text_for_target("Line one.\nLine two.\n", term) == "Line one. Line two.")
    check("other apps keep line breaks", TY.text_for_target("Line one.\nLine two.\n", web) == "Line one.\nLine two.")
    tr = TY.TypeResult(True, TY.Method.PASTE, "x", 1)
    check("terminal explanation (approved wording)", TY.explanation(tr, term, False) ==
          "Typed into xfce4-terminal (pasted). Enter was not pressed. If you press Enter, the terminal will run this text as a command (or send it to the program running there).")
    typed_calls.clear(); clipboard.clear(); sm._writing_target = web
    submit("tell sarah thanks", write=True, router=Seq([DRAFT]))
    check("draft typed once into the remembered window, clipboard untouched", typed_calls == [(web, DRAFT)] and clipboard == [])
    FakeTyper.result = TY.TypeResult(False, why_not="opera was closed"); clipboard.clear()
    submit("tell sarah thanks", write=True, router=Seq([DRAFT]))
    check("not typed -> full draft copied, bubble says why", clipboard == [DRAFT] and b._explain.text() == "Nothing was typed. Stopped: opera was closed (in Message Body). The rest is above, in full. It's copied to your clipboard." and b._label.text() == DRAFT, b._explain.text())
    FakeTyper.result = TY.TypeResult(True, TY.Method.KEYS, DRAFT[:10], 10, "focus moved away while typing"); clipboard.clear()
    submit("tell sarah thanks", write=True, router=Seq([DRAFT]))
    check("partly typed -> full draft copied, bubble says so", clipboard == [DRAFT] and b._explain.text().startswith("Typed 10 characters into Message Body. Stopped: focus moved away while typing"), b._explain.text())
    FakeTyper.result = None; typed_calls.clear()
    submit("say thanks", write=True, router=R(error=RouterError("both gemini models were busy. try again in a bit.")))
    check("failed draft -> nothing typed", typed_calls == [])

# ---------- step 7: Esc grab and every stop path (fakes; real Esc tests in real_writing_test.py)
if STEP >= 7:
    started = []
    class SlowTyper:
        """Types 'slowly' until cancelled: reports how far it got."""
        async def activate(self, target): return True
        async def type_draft(self, target, draft, cancel, where="caret"):
            started.append(1)
            try:
                await asyncio.wait_for(cancel.wait(), 5)
                return TY.TypeResult(True, TY.Method.KEYS, draft[:12], 12, "stopped", stopped=True)
            except TimeoutError:
                return TY.TypeResult(True, TY.Method.KEYS, draft, len(draft))
        async def rewrite_part(self, target, old, new, cancel): raise AssertionError('no rewrite expected')
        async def aclose(self): pass
    sm._typer = SlowTyper(); sm._writing_target = web
    def start_typing():
        grabs.clear(); started.clear(); clipboard.clear()
        sm._persisted.agent_mode = "vision"; sm._router = Seq([DRAFT]); sm._web_search = None
        ov.prompt_submitted.emit("tell sarah thanks", None, AskOptions(write=True)); app.processEvents()
        task = sm._current_task
        loop.run_until_complete(asyncio.sleep(0.2))  # let it reach the typing step
        return task
    for name, action in [("Esc", sm.escape_pressed), ("tray stop", sm.stop_voice)]:
        task = start_typing()
        typing_now = sm._typing_cancel is not None and started == [1]
        action(); loop.run_until_complete(task)
        check(f"{name} while typing: typing stops, bubble stays open with 'stopped after N characters'",
              typing_now and b.isVisible() and b._explain.text().startswith("Typed 12 characters into Message Body. Stopped; the rest is above, in full.") and b._label.text() == DRAFT, b._explain.text())
        check(f"{name}: full draft copied, Esc grab released", clipboard == [DRAFT] and grabs and grabs[0].released)
    for name, action in [("closing the bubble", lambda: b.stop_requested.emit()), ("input bar hotkey", sm.trigger_open_input)]:
        task = start_typing()
        action(); app.processEvents()
        loop.run_until_complete(asyncio.gather(task, return_exceptions=True))
        check(f"{name} while typing: typing cancelled, Esc grab released", task.cancelled() and grabs and grabs[0].released and sm._typing_cancel is None)
        ov.dismiss(); app.processEvents()
    # talk key: a fake listener so no real recording starts
    class FakeListener:
        def __init__(self, *a, **k): self.seconds_recorded = 0
        async def start(self): pass
        async def cancel(self): pass
        async def finish(self): return ""
    st.VoiceListener = FakeListener
    from pathlib import Path as _P
    sm._voice_files = type("VF", (), {"missing_for_listening": lambda self: [], "missing_for_speaking": lambda self: ["x"],
                                      "whisper_cli": _P("/nonexistent"), "whisper_model": _P("/nonexistent"),
                                      "error_sound": _P("/nonexistent")})()
    task = start_typing()
    sm.talk_pressed(); app.processEvents()
    loop.run_until_complete(asyncio.gather(task, return_exceptions=True))
    check("talk key while typing: typing cancelled, Esc grab released", task.cancelled() and grabs and grabs[0].released)
    sm._stop_voice_processes(); sm._listener = None; ov.dismiss(); app.processEvents()
    task = start_typing()
    loop.run_until_complete(sm.aclose())
    check("quitting while typing: typing cancelled, Esc grab released", task.cancelled() and grabs and grabs[0].released)
    # B2: Esc can't be grabbed -> nothing typed, draft to the clipboard
    FakeEsc.ok = False; started.clear(); clipboard.clear(); grabs.clear()
    sm._typer = SlowTyper(); sm._router = Seq([DRAFT])
    ov.prompt_submitted.emit("tell sarah thanks", None, AskOptions(write=True)); app.processEvents(); loop.run_until_complete(sm._current_task)
    check("Esc can't be grabbed -> nothing typed, draft copied, bubble says why",
          started == [] and clipboard == [DRAFT] and "couldn't hold the Esc key" in b._explain.text() and "copied to your clipboard" in b._explain.text(), b._explain.text())
    FakeEsc.ok = True
    from clicky.writing.esc_guard import typing_deadline_s
    check("watchdog deadline = typing time + 5 s margin", typing_deadline_s("x" * 1000) == 35.0 and typing_deadline_s("short") == 10.0)

# ---------- step 8: follow-ups replace the previous draft only when provably untouched
if STEP >= 8:
    ops = []
    class RecTyper:
        replace_result = None
        async def activate(self, target): return True
        async def type_draft(self, target, draft, cancel, where="caret"):
            ops.append(("type", draft)); return TY.TypeResult(True, TY.Method.PASTE, draft, len(draft))
        async def replace_previous(self, previous, new, cancel):
            ops.append(("replace", previous.text, new))
            return RecTyper.replace_result or TY.TypeResult(True, TY.Method.REPLACE, new, len(new))
        async def rewrite_part(self, target, old, new, cancel): raise AssertionError('no rewrite expected')
        async def aclose(self): pass
    loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)
    ov8 = Overlay(); sm8 = st.CompanionStateMachine(ov8); b8 = ov8._bubble
    sm8._typer = RecTyper(); sm8._writing_target = web
    st.refresh_target = lambda t: t
    def submit8(text, replies):
        sm8._persisted.agent_mode = "vision"; sm8._router = Seq(replies); sm8._web_search = None
        ov8.prompt_submitted.emit(text, None, AskOptions(write=True)); app.processEvents(); loop.run_until_complete(sm8._current_task)
        return sm8._router
    clipboard.clear(); ops.clear()
    submit8("tell sarah the deploy slipped", [DRAFT])
    check("first draft (checked) typed; what went where is remembered for that window",
          ops == [("type", DRAFT)] and sm8._last_draft is None and sm8._last_fill is not None
          and sm8._last_fill[0] == web.window_id and [e.text for e in sm8._last_fill[1]] == [DRAFT], sm8._last_fill)
    SHORT = "Hi Sarah, the deploy slipped; can we move the demo to Friday?"
    n = len(plan_checks)
    rt = submit8("make it shorter", ["[REVISION] " + SHORT])
    check("follow-up marked as a revision after a checked draft -> goes through the check, nothing replaced in place",
          len(plan_checks) == n + 1 and plan_checks[-1] == (SHORT, "make it shorter", web)
          and not any(o[0] == "replace" for o in ops), ops)
    check("...the check gets what Clicky typed last time, and where", [e.text for e in plan_earlier[-1]] == [DRAFT]
          and plan_earlier[-1][0].label == PLAN_BOX.label, plan_earlier[-1])
    check("the marker is never shown", b8._label.text() == SHORT, b8._label.text())
    check("follow-up request carried the previous draft in memory", any(t.assistant_text == DRAFT for t in rt.calls[0]["request"].history))
    other = T.WritingTarget(44, 996, "Mousepad", "notes", 0, 0, 800, 600)
    sm8._writing_target = other
    submit8("now a thank-you note to tom", ["Thanks for your help today, Tom."])
    check("a request in another window -> checked with nothing from before", plan_earlier[-1] == [])
    # terminals keep the plain typing, so a follow-up there replaces in place (and terminals can't be read)
    sm8._writing_target = term; ops.clear()
    submit8("tell sarah the deploy slipped", [DRAFT])
    check("terminal: typed plainly, remembered for replacing", ops == [("type", DRAFT)] and sm8._last_draft is not None and sm8._last_draft.text == DRAFT)
    # like the real typer: a terminal replace is always refused (Clicky can't read a terminal)
    TERM_WHY = "Zov can't read a terminal, so it can't be sure the old draft is untouched"
    RecTyper.replace_result = TY.TypeResult(False, why_not=TERM_WHY); clipboard.clear()
    rt = submit8("make it shorter", ["[REVISION] " + SHORT])
    check("terminal follow-up marked as a revision -> replaces the previous draft", ops[-1] == ("replace", DRAFT, SHORT), ops[-1])
    check("...bubble says it wasn't replaced and the new version is copied",
          clipboard == [SHORT] and b8._explain.text() == f"Not replaced: {TERM_WHY}. The new version is copied to your clipboard.", b8._explain.text())
    check("remembered draft is still the first one after the refused replace", sm8._last_draft.text == DRAFT)
    RecTyper.replace_result = TY.TypeResult(False, why_not="Zov can't read a terminal"); clipboard.clear()
    submit8("make it shorter", ["[REVISION] Short!"])
    check("can't be sure -> nothing replaced, new version copied, bubble says why",
          clipboard == ["Short!"] and b8._explain.text() == "Not replaced: Zov can't read a terminal. The new version is copied to your clipboard.", b8._explain.text())
    check("after a refused replace the old draft is still the remembered one", sm8._last_draft.text == DRAFT)
    RecTyper.replace_result = None; sm8._last_draft = None; ops.clear()
    submit8("make it shorter", ["[REVISION] Short one."])
    check("revision with no typed draft to replace -> typed normally", ops == [("type", "Short one.")])
    sm8._writing_target = web
    # terminals are never replaced (Clicky can't read them)
    prev = TY.TypedDraft(term, "old draft")
    real_refresh = TY.refresh_target; TY.refresh_target = lambda t: t
    real_typer = TY.DraftTyper()
    r = loop.run_until_complete(real_typer.replace_previous(prev, "new draft", asyncio.Event()))
    TY.refresh_target = real_refresh
    check("terminal -> never replaced", not r.typed and "can't read a terminal" in r.why_not)

# ---------- step 9: Write mode on, voice
if STEP >= 9:
    from clicky.state_store import load_state
    from clicky.ui.overlay import _InputCard
    card9 = _InputCard(); card9.apply_mode("writing", "", False); card9.show_at_global(100, 100); app.processEvents()
    check("Write mode placeholder", "dump your thoughts" in card9._line_edit.placeholderText())
    o9 = card9._options
    check("Write mode buttons: search shown, no strong, no write",
          o9.button("search").isVisibleTo(card9) and not o9.button("strong").isVisibleTo(card9) and not o9.button("write").isVisibleTo(card9))
    # voice: a fake listener returns a transcript; no real recording
    loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)
    ov9 = Overlay(); sm9 = st.CompanionStateMachine(ov9); b9 = ov9._bubble
    typed9 = []
    class T9:
        async def activate(self, target): return True
        async def type_draft(self, target, draft, cancel, where="caret"): typed9.append(draft); return TY.TypeResult(True, TY.Method.PASTE, draft, len(draft))
        async def replace_previous(self, previous, new, cancel): return TY.TypeResult(False, why_not="x")
        async def rewrite_part(self, target, old, new, cancel): raise AssertionError('no rewrite expected')
        async def aclose(self): pass
    sm9._typer = T9(); sm9._writing_target = web
    release_shots = []
    st.cleared_screens = lambda i: release_shots.append(i) or [CapturedScreen(MonitorInfo(1, 0, 0, 1920, 1080), __import__("gate_fakes").jpeg(), 1600, 900, True)]
    class L9:
        def __init__(self, text): self.text = text
        async def finish(self): return self.text
        async def cancel(self): pass
    def voice(mode, transcript):
        release_shots.clear(); typed9.clear()
        sm9._persisted.agent_mode = mode; sm9._router = Seq([DRAFT]); sm9._web_search = None
        loop.run_until_complete(sm9._finish_voice(L9(transcript), None, None)); app.processEvents()
        return sm9._router
    rt = voice("writing", "ok so tell sarah the deploy slipped to thursday")
    check("voice in Write mode -> straight to drafting, draft typed", typed9 == [DRAFT] and b9._mode_tag.text() == "Write" and b9._said.text().startswith("you said: ok so tell sarah"))
    check("voice in Write mode -> no screenshot at release", release_shots == [] and rt.calls[0]["images"] == [])
    rt = voice("code", "write mode, tell tom thanks for the review")
    check("'write mode' in Code mode -> one-off draft, not into the input bar", typed9 == [DRAFT] and not ov9._input_card.isVisible() and rt.calls[0]["request"].user_prompt == "Tell tom thanks for the review")
    check("... and you stay in Code mode", sm9._persisted.agent_mode == "code")
    rt = voice("vision", "write mode reply with a short thank you")
    check("'write mode' from Vision -> one-off draft, stays in Vision", typed9 == [DRAFT] and sm9._persisted.agent_mode == "vision")
    rt = voice("writing", "write mode tell sarah thanks")
    check("'write mode' while already in Write mode -> just a draft (no effect)", typed9 == [DRAFT] and sm9._persisted.agent_mode == "writing")
    rt = voice("vision", "where is the export button")
    check("ordinary voice question in Vision still answered, not typed", typed9 == [] and len(rt.calls) == 1)
    sm9._persisted.agent_mode = "writing"
    check("after a restart Clicky starts in Vision (even from Write)", load_state().agent_mode == "vision")

print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)

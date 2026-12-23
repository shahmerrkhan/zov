"""Answer length: levels and instruction lines, trigger matching, the four-step check chain.

Fake fast and strong models only (slow, busy, rate-limited, daily-limited, junk). No network."""
import asyncio, os, sys, time
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"

from google.genai import errors
from clicky.llm import length as L

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

# ============ 1. levels and instruction lines
check("four levels in order", L.LEVELS == ("extra_short", "short", "medium", "long"))
check("no pick: nothing added, every mode", all(L.instruction(None, m) == "" for m in ("vision", "writing", "code")))
v = {lv: L.instruction(lv, "vision") for lv in L.LEVELS}
w = {lv: L.instruction(lv, "writing") for lv in L.LEVELS}
c = {lv: L.instruction(lv, "code") for lv in L.LEVELS}
check("vision sizes", "1 sentence, about 25 words at most" in v["extra_short"] and "3 to 5 sentences, about 60 to 110 words" in v["short"]
      and "2 short paragraphs, about 120 to 180 words" in v["medium"] and "3 to 6 short paragraphs, about 200 to 400 words" in v["long"])
check("write sizes", "1 to 2 sentences, about 35 words at most" in w["extra_short"] and "3 to 6 sentences, about 60 to 120 words" in w["short"]
      and "2 short paragraphs, about 120 to 170 words" in w["medium"] and "2 to 4 paragraphs, about 200 to 300 words" in w["long"])
check("code report sizes", "1 sentence, about 25 words at most" in c["extra_short"] and "2 to 4 sentences, about 40 to 80 words" in c["short"]
      and "1 to 2 short paragraphs, about 100 to 160 words" in c["medium"] and "3 to 5 short paragraphs, about 200 to 350 words" in c["long"])
check("vision line overrides the default and keeps the POINT tag", "overrides the default length rule" in v["short"] and "[POINT]" in v["short"])
check("write line: the button beats words in the request", "any length words in the user's request" in w["short"])
check("code line: only the closing report, never the work", "only to that final report" in c["long"] and "Never let it limit" in c["long"])

# ============ 2. trigger matching
def levels(t): return [(x.text.lower(), x.level) for x in L.find_triggers(t)]
all_phrases = [(p, lv) for lv, ps in L.TRIGGERS.items() for p in ps]
bad = [(p, lv, levels(f"x {p} y")) for p, lv in all_phrases if (p.lower().replace("-", " "), lv) not in
       [(t.replace("-", " "), l) for t, l in levels(f"x {p} y")]]
check(f"every listed phrase ({len(all_phrases)}) is found at its own level", not bad, bad[:5])
dupes = [p for p in {p for p, _ in all_phrases} if len({lv for q, lv in all_phrases if q == p}) > 1]
check("no phrase sits in two levels", not dupes, dupes)
check("case doesn't matter", levels("Explain IN DETAIL") == [("in detail", "long")])
check("hyphen or space", levels("an in-depth look") == [("in-depth", "long")] and levels("one liner please") == [("one liner", "extra_short")]
      and levels("a one-liner") == [("one-liner", "extra_short")] and levels("go step-by-step") == [("step-by-step", "long")])
check("tl;dr, tldr, TL DR", levels("tl;dr") == [("tl;dr", "extra_short")] and levels("TLDR it") == [("tldr", "extra_short")]
      and levels("TL DR") == [("tl dr", "extra_short")])
check("don't with or without apostrophe", levels("dont go into detail")[0][1] == "short" and levels("don’t hold back")[0][1] == "long")
check("bare words never trigger", all(levels(f"a {wd} b") == [] for wd in
      ("quick", "quickly", "short", "brief", "long", "detail", "deep", "more", "full", "explain", "summary")))
check("not inside other words", levels("shortcomings in depthless") == [] and levels("briefly") and levels("debriefly") == [])
check("longest wins: 'not too detailed' is short, not long", levels("keep it not too detailed") == [("not too detailed", "short")])
check("longest wins: 'don't go into detail' beats 'go into detail'", levels("don't go into detail") == [("don't go into detail", "short")])
check("longest wins across levels, partial overlap: 'in a paragraph or two' → medium",
      levels("in a paragraph or two") == [("a paragraph or two", "medium")])
check("longest wins: 'very detailed' one trigger", levels("very detailed") == [("very detailed", "long")])
check("two separate triggers both found", levels("briefly, but in detail") == [("briefly", "short"), ("in detail", "long")])
check("no triggers in plain text", levels("what is this error on my screen") == [])

# ============ 3. step c rules
def rule(t):
    return [L.rule_verdict(t, x) for x in L.find_triggers(t)]
check("rules: 'tell Sam I'll be brief' has no trigger (bare 'brief')", rule("tell Sam I'll be brief") == [])
check("rules: 'tell Sam I'll explain briefly' doesn't count", rule("tell Sam I'll explain briefly") == [L.NO])
check("rules: 'say that we'll keep it short' doesn't count", rule("say that we'll keep it short") == [L.NO])
check("rules: 'write that the review was thorough and in depth' doesn't count", rule("write that the review was thorough and in depth") == [L.NO])
check("rules: 'let Sam know it's comprehensive' doesn't count", rule("let Sam know it's comprehensive") == [L.NO])
check("rules: quoted phrase doesn't count", rule('what does "in a nutshell" mean here') == [L.NO])
check("rules: at the start counts", rule("briefly, what is this button") == [L.COUNTS])
check("rules: at the end counts", rule("what is this button, in detail") == [L.COUNTS])
check("rules: at the end before 'please' counts", rule("what is this in detail please") == [L.COUNTS])
check("rules: 'tell me' is an instruction, not dictation", rule("tell me in detail how this works") == [L.COUNTS])
check("rules: 'explain this in detail to me' counts (cue)", rule("could I get you to explain this in detail to me now") == [L.COUNTS])
check("rules: 'tell Sam ... in detail' at the end still doesn't count", rule("tell Sam I reviewed it in detail") == [L.NO])
check("rules: new sentence after dictation is judged on its own", rule("tell Sam hi. what is this, briefly") == [L.COUNTS])
check("rules: middle with no cue is unsure", rule("is the shortest path here the left one") == [L.UNSURE])

# ============ 4. the chain, with fake models
class Limits:
    def __init__(self, limited=()): self.limited = set(limited)
    def is_daily_limited(self, m): return m in self.limited
    def mark_daily_limited(self, m): self.limited.add(m)

def api_error(code, details=None):
    return errors.APIError(code, {"error": {"code": code, "message": "x", "status": "S", "details": details or []}})

class FakeModels:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    """Per-model behaviour: a reply string, an exception, or ('sleep', seconds)."""
    def __init__(self, **by_model):
        self.by_model, self.calls = by_model, []
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        self.calls.append((model, thinking_level, request.user_prompt, system_prompt, request.images))
        b = self.by_model.get(model, "")
        if isinstance(b, tuple):
            await asyncio.sleep(b[1]); return "1: instruction"
        if isinstance(b, BaseException): raise b
        return b

def run(t, mode, models, limits=None, ft=0.3, stt=0.5):
    return asyncio.run(L.decide_length(__import__("gate_fakes").words(t), mode, models, "fast", "strong", limits or Limits(), ft, stt))

m = FakeModels(fast="1: content")
d = run("what is this", "vision", m)
check("no trigger: no call, no note, no length", d == L.LengthDecision() and m.calls == [])

m = FakeModels(fast="1: instruction")
d = run("explain this in detail", "vision", m)
check("a. fast model says instruction → length + note", d.length == "long" and d.note == "length: long" and d.decided_by == "fast")
check("a. one text-only call, thinking low, fast model", len(m.calls) == 1 and m.calls[0][0] == "fast" and m.calls[0][1] == "low" and not m.calls[0][4])
check("a. the prompt names the phrase and transcript", '"in detail"' in m.calls[0][2] and "explain this in detail" in m.calls[0][2])

m = FakeModels(fast="1: content")
d = run("write mode tell Sam I'll explain briefly", "writing", m)
check("a. content → normal length, no note", d.length is None and d.note == "" and d.decided_by == "fast")
check("a. write-mode wording mentions dictated content", "tell sam i'll be brief" in m.calls[0][3])
m = FakeModels(fast="1: content")
run("break it down into functions", "code", m)
check("a. code-mode wording: closing report vs the work", "closing report" in m.calls[0][3] and "break it down into functions" in m.calls[0][3])

m = FakeModels(fast="1: instruction\n2: content")
d = run("briefly tell Sam the review was in depth", "vision", m)
check("a. one call covers all triggers, verdict per phrase", d.length == "short" and len(m.calls) == 1 and "2." in m.calls[0][2])
m = FakeModels(fast="1: instruction\n2: instruction")
d = run("briefly, but in detail", "vision", m)
check("two levels left → none + note", d.length is None and d.note == "heard two lengths, so normal length")
m = FakeModels(fast="1: instruction\n2: instruction")
d = run("briefly, keep it short", "vision", m)
check("two triggers, same level → that level", d.length == "short")

for name, err in (("busy", api_error(503)), ("rate-limited", api_error(429)), ("bad key", api_error(401)),
                  ("network", RuntimeError("down"))):
    m = FakeModels(fast=err, strong="1: instruction")
    d = run("explain in detail", "vision", m)
    check(f"b. fast {name} → strong model decides", d.length == "long" and d.decided_by == "strong" and [c[0] for c in m.calls] == ["fast", "strong"])
m = FakeModels(fast="sure thing!", strong="1: instruction")
d = run("explain in detail", "vision", m)
check("b. fast unreadable reply → strong model", d.decided_by == "strong")
m = FakeModels(fast="1: instruction", strong="1: instruction")
d = run("briefly, but in detail", "vision", FakeModels(fast="1: instruction", strong="1: instruction\n2: content"))
check("b. reply missing a phrase counts as unreadable", d.decided_by == "strong" and d.length == "short")

lim = Limits()
m = FakeModels(fast=api_error(429, [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]), strong="1: instruction")
d = run("explain in detail", "vision", m, lim)
check("b. fast daily limit → remembered, strong decides", d.decided_by == "strong" and lim.is_daily_limited("fast"))
m = FakeModels(fast="1: instruction", strong="1: instruction")
t0 = time.monotonic(); d = run("explain in detail", "vision", m, Limits({"fast"}))
check("skip a daily-limited fast model, no delay", [c[0] for c in m.calls] == ["strong"] and time.monotonic() - t0 < 0.1)
m = FakeModels(fast="1: instruction", strong="1: instruction")
d = run("explain in detail", "vision", m, Limits({"fast", "strong"}))
check("both daily-limited → straight to the rules, no calls", m.calls == [] and d.decided_by == "rules")

m = FakeModels(fast=("sleep", 2), strong="1: instruction")
t0 = time.monotonic(); d = run("explain in detail", "vision", m, ft=0.3, stt=0.5); dt = time.monotonic() - t0
check("fast too slow → stopped at its timeout, strong decides", d.decided_by == "strong" and 0.28 < dt < 0.45, f"{dt:.2f}s")
m = FakeModels(fast=("sleep", 2), strong=("sleep", 2))
t0 = time.monotonic(); d = run("explain in detail", "vision", m, ft=0.3, stt=0.5); dt = time.monotonic() - t0
check("both too slow → worst case = fast + strong timeouts, then rules", d.decided_by == "rules" and 0.78 < dt < 0.95, f"{dt:.2f}s")
check("real timeouts are 3 s and 5 s", L.FAST_TIMEOUT_S == 3.0 and L.STRONG_TIMEOUT_S == 5.0)

down = FakeModels(fast=RuntimeError("x"), strong=RuntimeError("y"))
d = run("explain in detail", "vision", down)
check("c. rules count → 'checked by simple rules'", d.length == "long" and d.note == "length: long (checked by simple rules)" and d.decided_by == "rules")
d = run("tell Sam I reviewed it in detail", "writing", down)
check("c. rules say no → normal, no note", d.length is None and d.note == "" and d.decided_by == "rules")
d = run("is the shortest path here the left one", "vision", down)
check("d. Vision: unsure → trigger used, 'not double-checked'", d.length == "extra_short" and d.note == "length: extra short (not double-checked)" and d.decided_by == "default")
d = run("is the shortest path here the left one", "writing", down)
check("d. Write: unsure → normal length + note", d.length is None and d.note == "length words not checked, so normal length")
d = run("is the shortest path here the left one", "code", down)
check("d. Code: unsure → normal length (button unlit) + note", d.length is None and d.note == "length words not checked, so normal length")
d = run("no client at all, in detail", "vision", None)
check("no Gemini client → rules", d.decided_by == "rules" and d.length == "long")

async def cancelled():
    m = FakeModels(fast=("sleep", 5))
    task = asyncio.ensure_future(L.decide_length(__import__("gate_fakes").words("explain in detail"), "vision", m, "fast", "strong", Limits(), 3, 5))
    await asyncio.sleep(0.05); task.cancel()
    try:
        await task; return False
    except asyncio.CancelledError:
        return True
check("cancelling during the check cancels it cleanly", asyncio.run(cancelled()))


# ============ 5. wired into Clicky: the real state machine and bar, offscreen, everything else fake
import json, shutil, tempfile
TMPROOT = tempfile.mkdtemp(prefix="length-", dir=sys.argv[2])
from pathlib import Path
from PyQt6.QtWidgets import QApplication
app = QApplication([])
from google.genai import types
from clicky import state as st
import gate_fakes; gate_fakes.install(st)  # B3: the working window checked clear (fake)
st.CompanionStateMachine._warm_up = lambda self: None  # no network here; the warm-up is tested in offline_speed
from clicky.config import settings
from clicky.llm.claude_code import ClaudeCodeClient, ClaudeCodeRequest
from clicky.llm.gemini import GeminiReply
from clicky.llm.model_router import ModelChoice, RoutedAnswer
from clicky.llm.prefixes import AskOptions
from clicky.screen.capture import CapturedScreen
from clicky.screen.monitors import MonitorInfo
from clicky.ui.overlay import Overlay
from clicky import state_store

# Never the user's desktop: no real window lookup, no typing, no key grab, no clipboard, no screenshots.
class FakeEsc:
    def __init__(self, *a, **k): self.released = False
    def acquire(self): return True
    def extend(self, s): pass
    def release(self): self.released = True
st.EscGrab = FakeEsc
st.active_window_target = lambda: None
async def fake_clip(text): return True
st.set_clipboard_text = fake_clip
shot = CapturedScreen(MonitorInfo(1, 0, 0, 1920, 1080), __import__("gate_fakes").jpeg(), 1600, 900, True)
st.cleared_screens = lambda i: [shot]
st.cleared_region = lambda *a: shot
st._monitor_index_at_cursor = lambda: 1
class NoTyper:
    async def type_draft(self, *a): raise AssertionError("must not type")
    async def replace_previous(self, *a): raise AssertionError("must not type")
    async def aclose(self): pass

FASTM, STRONGM = settings.gemini_fast_model, settings.gemini_model
class Router:
    def __init__(self, text="ok. [POINT:none]"): self.text, self.calls = text, []
    async def answer(self, request, system_prompt, on_text, on_status, prefer_strong=False, strong_timeout_s=None, fast_tries=None):
        self.calls.append((request, system_prompt)); on_text(self.text)
        return RoutedAnswer(GeminiReply(text=self.text, finish_reason=types.FinishReason.STOP), ModelChoice("fast", FASTM, "low", 10), 1, None)
class Gem:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    """Judge replies per model; a search-query request gets a query."""
    def __init__(self, fast="1: instruction", strong="1: instruction", delay=0.0):
        self.by = {FASTM: fast, STRONGM: strong}; self.delay = delay; self.calls = []
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        self.calls.append((model, system_prompt[:40]))
        if "search query" in system_prompt: return "latest python"
        await asyncio.sleep(self.delay)
        b = self.by[model]
        if isinstance(b, BaseException): raise b
        return b
    async def aclose(self): pass
class Claude:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    def __init__(self): self.requests = []
    async def stream_response(self, request, outcome=None):
        self.requests.append(request); yield "Done."
class Search:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    def __init__(self): self.queries = []
    async def search(self, q):
        from clicky.llm import web_search as W
        self.queries.append(q); return W.SearchOutcome(q, [W.SearchResult("Py", "https://python.org", "x")], credits_used=2)
    async def aclose(self): pass

ov = Overlay(); ov.show_cursor_at = lambda x, y: None; ov.fly_cursor_to = lambda x, y: None
sm = st.CompanionStateMachine(ov); sm._typer = NoTyper(); card = ov._input_card; bubble = ov._bubble
shown = []
_real_show = ov.update_bubble_text
ov.update_bubble_text = lambda t: (shown.append(t), _real_show(t))
loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)

def typed(text, mode="vision", **opts):
    sm._persisted.agent_mode = mode; sm._router = Router(); sm._gemini = Gem(); sm._web_search = None
    sm._claude_code = Claude(); sm._persisted.speak_on = False
    ov.prompt_submitted.emit(text, None, AskOptions(**opts)); app.processEvents()
    if sm._current_task is not None:
        loop.run_until_complete(asyncio.gather(sm._current_task, return_exceptions=True))
    return sm._router

r = typed("where is send", length="short")
sysp = r.calls[0][1]
check("typed Vision + short: the length line is the very end of the system prompt", sysp.endswith(L.instruction("short", "vision")))
check("...the question itself is untouched", r.calls[0][0].user_prompt == "where is send")
check("...and the length line is never saved into chat memory", "length for this" not in json.dumps([t.__dict__ for t in sm._memory.recent]))
r = typed("where is send")
check("typed Vision, no pick: no length line (exactly today)", "length for this" not in r.calls[0][1])
r = typed("tell sam thanks", write=True, length="long")
check("typed Write + long: the Write length line ends the system prompt", r.calls[0][1].endswith(L.instruction("long", "writing")))
r = typed("tell sam thanks", mode="writing", length="extra_short")
check("Write mode + extra short: Write sizes", r.calls[0][1].endswith(L.instruction("extra_short", "writing")))
sm._persisted.claude_code_workspace = tempfile.mkdtemp(dir=TMPROOT)
typed("fix it", mode="code", length="medium")
req = sm._claude_code.requests[-1]
check("typed Code + medium: report length passed separately, prompt untouched",
      req.append_system_prompt == L.instruction("medium", "code") and req.prompt == "fix it")
typed("fix it", mode="code")
check("typed Code, no pick: nothing extra", sm._claude_code.requests[-1].append_system_prompt is None)
client = ClaudeCodeClient(binary_path="claude")
cmd = client._build_command(ClaudeCodeRequest("p", Path("."), append_system_prompt="X"))
check("claude -p gets --append-system-prompt only when a length is picked",
      cmd[cmd.index("--append-system-prompt") + 1] == "X" and "--append-system-prompt" not in client._build_command(ClaudeCodeRequest("p", Path("."))))
typed("hello there")
check("typed text is never searched for length words", sm._gemini.calls == [])
r = typed("explain this in detail")
check("typed 'in detail' sets no length (buttons only)", "length for this" not in r.calls[0][1] and sm._gemini.calls == [])

# speak switch saved
old_home = os.environ["XDG_STATE_HOME"]; os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp(dir=TMPROOT)
check("speak switch is off on first run", state_store.load_state().speak_on is False)
(Path(os.environ["XDG_STATE_HOME"]) / "clicky").mkdir(parents=True)
(Path(os.environ["XDG_STATE_HOME"]) / "clicky" / "state.json").write_text(json.dumps({"voice_on": True}))
check("an older state file without it loads as off", state_store.load_state().speak_on is False)
sm._persisted.speak_on = False; sm.set_speak_on(True)
check("turning it on is saved across restarts", state_store.load_state().speak_on is True and sm.speak_on)
sm.set_speak_on(False)
check("turning it off is saved too", state_store.load_state().speak_on is False)
ov._input_card._options.toggle_speak(); app.processEvents()
check("flipping the switch in the bar saves it", state_store.load_state().speak_on is True and sm.speak_on)
ov_r = Overlay(); sm_r = st.CompanionStateMachine(ov_r)
check("a restarted Clicky shows the saved switch on", ov_r._input_card._options.speak_on())
ov._input_card._options.toggle_speak(); app.processEvents()
check("...and off again", state_store.load_state().speak_on is False)
os.environ["XDG_STATE_HOME"] = old_home

# voice
class Listener:
    transcript = ""
    def __init__(self, *a, **k): self.seconds_recorded = 0
    async def start(self): pass
    async def cancel(self): pass
    async def finish(self): return Listener.transcript
st.VoiceListener = Listener
sm._voice_files = type("VF", (), {"missing_for_listening": lambda self: [], "missing_for_speaking": lambda self: ["piper"],
                                  "whisper_cli": Path("/nonexistent"), "whisper_model": Path("/nonexistent"),
                                  "error_sound": Path("/nonexistent")})()
sm._play_error_sound = lambda: None
sm._persisted.voice_on = True

def voice(transcript, mode="vision", gem=None, search=None, finish=True):
    shown.clear(); ov.dismiss(); app.processEvents()
    sm._persisted.agent_mode = mode; sm._router = Router(); sm._gemini = gem or Gem(); sm._web_search = search
    sm._claude_code = Claude()
    Listener.transcript = transcript
    sm.talk_pressed(); sm.talk_released("key")
    task = sm._current_task
    if finish:
        loop.run_until_complete(asyncio.gather(task, return_exceptions=True))
    return task

voice("explain this in detail")
r = sm._router
check("voice Vision: judged instruction → long line in the system prompt", r.calls and r.calls[0][1].endswith(L.instruction("long", "vision")))
check("...footer says 'length: long'", "length: long" in bubble._footer.text(), bubble._footer.text()[:200])
check("...bubble said 'checking length words…' while it ran", "checking length words…" in shown)
check("...the judge used the fast model only, text only", [c[0] for c in sm._gemini.calls] == [FASTM])
voice("what is this button")
check("voice, no trigger: no check, no wait message, no length", sm._gemini.calls == [] and "checking length words…" not in shown
      and "length for this" not in sm._router.calls[0][1])
voice("write mode tell Sam I'll explain briefly", gem=Gem(fast="1: content"))
check("voice Write: judged content → normal length, no note", sm._router.calls and "length for this" not in sm._router.calls[0][1]
      and "length" not in bubble._footer.text())
down = RuntimeError("down")
voice("write mode is the shortest route ok for Sam", gem=Gem(fast=down, strong=down))
check("voice Write, both models down, rules unsure → normal length + note",
      "length for this" not in sm._router.calls[0][1] and "length words not checked, so normal length" in bubble._footer.text(), bubble._footer.text()[:200])
voice("is the shortest route ok here", gem=Gem(fast=down, strong=down))
check("voice Vision, both down, unsure → trigger used + 'not double-checked'",
      sm._router.calls[0][1].endswith(L.instruction("extra_short", "vision")) and "length: extra short (not double-checked)" in bubble._footer.text())
voice("briefly, but in detail")
check("two levels → none + note", "length for this" not in sm._router.calls[0][1] and "heard two lengths, so normal length" in bubble._footer.text())
s_ = Search()
voice("web search latest python in detail", search=s_)
check("voice search + trigger: query written and length checked, both applied",
      s_.queries == ["latest python"] and sm._router.calls[0][1].endswith(L.instruction("long", "vision")))

# voice Code: the bar opens with the button lit and the note in the hint line
voice("walk me through the fix for the failing test", mode="code")
check("voice Code: transcript in the bar, nothing sent yet", card.isVisible() and sm._claude_code.requests == [])
check("voice Code: long lit in the bar", card._options.length() == "long")
check("voice Code: note in the hint line", card._hint.text().startswith("length: long"), card._hint.text())
check("voice Code: the check asked about the closing report", any("length words" in c[1] for c in sm._gemini.calls))
card._line_edit.returnPressed.emit(); app.processEvents()
loop.run_until_complete(asyncio.gather(sm._current_task, return_exceptions=True))
check("Enter: Claude gets the long report line", sm._claude_code.requests[-1].append_system_prompt == L.instruction("long", "code"))
voice("is the shortest fix ok here", mode="code", gem=Gem(fast=down, strong=down))
check("voice Code, both down, unsure → button unlit + note in the hint line",
      card._options.length() is None and card._hint.text().startswith("length words not checked, so normal length"), card._hint.text())
ov.show_input(); app.processEvents()
check("a fresh bar clears the lit length and the note", card._options.length() is None and "length" not in card._hint.text())
ov.dismiss()

task = voice("explain this in detail", gem=Gem(delay=3), finish=False)
loop.run_until_complete(asyncio.sleep(0.2))
waiting = "checking length words…" in shown
ov._bubble.stop_requested.emit(); app.processEvents()
loop.run_until_complete(asyncio.gather(task, return_exceptions=True))
check("closing the bubble during the check cancels it, nothing asked", waiting and task.cancelled() and sm._router.calls == [])
task = voice("explain this in detail", gem=Gem(delay=3), finish=False)
loop.run_until_complete(asyncio.sleep(0.2))
sm.talk_pressed(); sm._stop_voice_processes(); sm._listener = None
loop.run_until_complete(asyncio.gather(task, return_exceptions=True))
check("Fn+F5 again during the check cancels it", task.cancelled() and sm._router.calls == [])
ov.dismiss()
loop.run_until_complete(asyncio.sleep(0.1))
left = [t for t in asyncio.all_tasks(loop) if not t.done()]
check("no check left running", left == [], left)

shutil.rmtree(TMPROOT, ignore_errors=True)
print(f"{sum(PASS)}/{len(PASS)} passed")

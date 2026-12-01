"""Answer-shape checks (Vision): tags, the user's own words, which model, offer then yes, the spoken line.
Fake model and fake search only: no screen grabs, no network, nothing typed."""
import asyncio
import logging
import os
import sys

sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["TAVILY_API_KEY"] = ""

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

class Logs(logging.Handler):
    def __init__(self): super().__init__(); self.lines = []
    def emit(self, record): self.lines.append(record.getMessage())
LOGS = Logs(); logging.getLogger().addHandler(LOGS); logging.getLogger().setLevel(logging.INFO)

from clicky.config import settings
from clicky.llm import answer_shape as A
from clicky.privacy import gate


def W(t): return gate.user_words(t)
def M(t): return gate.model_reply(t, gate._new_serial())

# ---------- 1. tags
text, tags = A.split_tags("[SHAPE:solution]\ngiven: m = 2 kg\nF = m a = 4 N\ni can look up g if you want. [OFFER:standard gravity value]\n[POINT:none]")
check("shape tag read and removed", tags.shape == "solution" and "[SHAPE" not in text and "[OFFER" not in text)
check("offer query read", tags.offer_query == "standard gravity value", tags.offer_query)
check("the point tag stays for the point parser", text.rstrip().endswith("[POINT:none]"))
check("the offer sentence stays visible", "i can look up g if you want." in text)
mt, mtags = A.split_tags(M("[SHAPE:fix]\ncause here.\n[OFFER:python fix]\n[POINT:none]"))
check("model text keeps its type through the split", type(mt) is type(M("x")) and type(mtags.offer_query) is type(M("x")))
check("no tags: the reply is returned unchanged", A.split_tags("ok. [POINT:none]") == ("ok. [POINT:none]", A.AnswerTags()))
check("an unknown shape word gives no shape", A.split_tags("[SHAPE:poem]\nhi")[1].shape is None)
check("an empty offer query gives no offer", A.split_tags("hi [OFFER:  ]")[1].offer_query is None)
check("leading_shape: complete tag", A.leading_shape("[SHAPE:fix]\nthe cause") == "fix")
check("leading_shape: half a tag or none", A.leading_shape("[SHAPE:fi") is None and A.leading_shape("hello") is None)
check("streaming hides a half-written leading tag", A.hide_tags("[SHA") == "" and A.hide_tags("[SHAPE:sol") == "")
check("streaming hides the shape tag and keeps the text", A.hide_tags("[SHAPE:fact]\nnine.") == "nine.")
check("streaming hides the offer and point tags", A.hide_tags("yes. [OFFER:x]\n[POINT:none]") == "yes.")
check("streaming hides a half-written tag at the end", A.hide_tags("yes. [OFF") == "yes." and A.hide_tags("yes. [POI") == "yes.")

# ---------- 2. the user's own words
check("'short' → short", A.user_override("keep it short, what is a mutex") == "short")
check("'explain fully' → full", A.user_override("explain fully how a mutex works") == "full")
check("'step by step' → full", A.user_override("solve this step by step") == "full")
check("no such words → none", A.user_override("what is a mutex") is None)
check("'shortcut' is not 'short'", A.user_override("what is the shortcut for copy") is None)
check("both kinds → none (no guess)", A.user_override("short but step by step") is None)
parts = A.system_parts(W("explain fully the lens equation"))
check("full override adds the override line after the shapes", len(parts) == 2 and "beats the answer shape" in parts[1])
check("short override adds a different line", "short answer" in A.system_parts(W("brief please"))[1])
check("no override: only the shape guidance", len(A.system_parts(W("what is this"))) == 1)
check("the override line holds no length-button wording", all("length for this" not in str(p) for p in A.system_parts(W("brief"))))
settings.answer_shapes_on = False
check("switch off: nothing is added", A.system_parts(W("explain fully")) == [])
settings.answer_shapes_on = True

# ---------- 3. which model
HARD_Q = "derive the final velocity of a ball thrown at 12 m/s with acceleration 9.8"
EASY_Q = "what time is it in tokyo right now"
check("hard score: physics words and a unit", A.hard_score(HARD_Q) >= settings.hard_score_hard, A.hard_score(HARD_Q))
check("hard score: a plain question is zero", A.hard_score(EASY_Q) == 0)
check("hard score: a number with a unit counts", A.hard_score("it is 5 kg") == 1)

class Fast:
    def __init__(self, reply="easy", boom=False, slow=0.0): self.reply, self.boom, self.slow, self.calls, self.images = reply, boom, slow, [], []
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        self.calls.append((model, str(request.user_prompt))); self.images.append(list(request.images))
        if self.slow: await asyncio.sleep(self.slow)
        if self.boom: raise RuntimeError("busy")
        return self.reply

def run(coro): return asyncio.new_event_loop().run_until_complete(coro)
FAST = settings.gemini_fast_model
f = Fast()
r = run(A.pick_route(f, FAST, W(HARD_Q)))
check("clear hard → strong, no model call, a footer note", r.strong and f.calls == [] and "strong" in r.note)
r = run(A.pick_route(f, FAST, W(EASY_Q)))
check("clear simple → fast, no model call", not r.strong and f.calls == [] and r.note == "")
r = run(A.pick_route(f, FAST, W("solve this")))
check("too short to be worth a check → fast, no call", not r.strong and f.calls == [])
UNSURE = "why does this thing keep happening to me"
check("the unsure question really is unsure", 0 < A.hard_score(UNSURE) < settings.hard_score_hard, A.hard_score(UNSURE))
f = Fast("Hard."); r = run(A.pick_route(f, FAST, W(UNSURE)))
check("unsure + fast model says hard → strong (one call, on the fast model)", r.strong and len(f.calls) == 1 and f.calls[0][0] == FAST)
f = Fast("easy"); r = run(A.pick_route(f, FAST, W(UNSURE)))
check("unsure + fast model says easy → fast", not r.strong and len(f.calls) == 1)
for label, ff in (("an error", Fast(boom=True)), ("rubbish", Fast("maybe?")), ("a timeout", Fast(slow=0.5))):
    settings.hard_check_timeout_s = 0.1
    r = run(A.pick_route(ff, FAST, W(UNSURE)))
    settings.hard_check_timeout_s = 4.0
    check(f"unsure + {label} from the check → fast", not r.strong)
f = Fast("hard"); run(A.pick_route(f, FAST, W(UNSURE)))
check("the check sends words only: no screenshot in its request", f.images == [[]] and "question:" in f.calls[0][1])
r = run(A.pick_route(Fast(), FAST, W(EASY_Q), strong_button=True))
check("the strong button always wins, with no extra note", r.strong and r.note == "")
settings.auto_escalate_on = False
check("auto-escalate off → fast", not run(A.pick_route(Fast(), FAST, W(HARD_Q))).strong)
settings.auto_escalate_on = True
try:
    run(A.pick_route(Fast("hard"), FAST, UNSURE)); refused = False
except gate.Refused: refused = True
check("plain text (not the user's words) is refused by the check", refused)
settings.hard_strong_words = "zzzword"; settings.hard_score_hard = 2
check("word lists and thresholds come from config", A.hard_score("a zzzword b") == 2 and run(A.pick_route(Fast(), FAST, W("a zzzword b c"))).strong)
settings.hard_strong_words = type(settings).model_fields["hard_strong_words"].default; settings.hard_score_hard = 3

# ---------- 4. yes
for yes in ("yes", "Yes please", "yeah, do it", "ok", "go ahead", "Sure!", "yes, please do it now"):
    check(f"'{yes}' is a yes", A.is_yes(yes))
for no in ("no", "yes but not that", "thanks", "now do part b", "ok what about part b", "", "don't", "what is the value of g", "sure no"):
    check(f"'{no}' is not a yes", not A.is_yes(no))
settings.offer_yes_words = "banana"
check("yes words come from config", A.is_yes("banana") and not A.is_yes("yes"))
settings.offer_yes_words = type(settings).model_fields["offer_yes_words"].default

# ---------- 5. spoken line
check("solution → the one line", A.spoken_line("solution", "x = 1\ny = 2") == settings.spoken_line_solution)
check("fix → its line", A.spoken_line("fix", "") == settings.spoken_line_fix)
check("draft → its line", A.spoken_line("draft", "") == settings.spoken_line_draft)
check("fact → spoken the usual way", A.spoken_line("fact", "nine.") is None and A.spoken_line("other", "a b") is None)
EQ = "v = u + a t\nv = 0 + 9.8 * 2\nv = 19.6 m/s\nso it lands fast."
check("untagged answer full of equations → the solution line", A.spoken_line(None, EQ) == settings.spoken_line_solution)
check("untagged plain answer → usual way", A.spoken_line(None, "it is nine. the end.") is None)
check("the spoken line holds no equation", "=" not in settings.spoken_line_solution)
settings.spoken_line_solution = "worked answer is up."
check("spoken lines come from config", A.spoken_line("solution", "") == "worked answer is up.")
settings.spoken_line_solution = type(settings).model_fields["spoken_line_solution"].default


# ============ wired into Clicky: the real state machine and bar, offscreen, everything else fake
import json, tempfile
from pathlib import Path
from PyQt6.QtWidgets import QApplication
app = QApplication([])
from google.genai import types
from clicky import state as st
import gate_fakes; gate_fakes.install(st)  # the working window checked clear (fake); no real screen look
st.CompanionStateMachine._warm_up = lambda self: None  # no network here
from clicky.llm.gemini import GeminiReply
from clicky.llm.model_router import ModelChoice, RoutedAnswer
from clicky.llm.prefixes import AskOptions
from clicky.screen.capture import CapturedScreen
from clicky.screen.monitors import MonitorInfo
from clicky.ui.overlay import Overlay

class FakeEsc:
    def __init__(self, *a, **k): self.released = False
    def acquire(self): return True
    def extend(self, s): pass
    def release(self): self.released = True
st.EscGrab = FakeEsc
st.active_window_target = lambda: None
async def fake_clip(text): return True
st.set_clipboard_text = fake_clip
shot = CapturedScreen(MonitorInfo(1, 0, 0, 1920, 1080), gate_fakes.jpeg(), 1600, 900, True)
st.cleared_screens = lambda i: [shot]   # a made-up picture: never the real desktop
st.cleared_region = lambda *a: shot
st._monitor_index_at_cursor = lambda: 1

FASTM, STRONGM = settings.gemini_fast_model, settings.gemini_model
PHYS_Q = "a 2 kg cart is pushed with 6 N for 3 s from rest, find the final velocity"
ERR_Q = "i get this error on this line, what is wrong"
SOLUTION = ("[SHAPE:solution]\ngiven: m = 2 kg, F = 6 N, t = 3 s, u = 0\nF = m a\na = F / m = 6 / 2 = 3 m/s2\n"
            "v = u + a t = 0 + 3 * 3 = 9 m/s\nfinal answer: v = 9 m/s\n"
            "i can look up the exact value if you want. [OFFER:cart acceleration formula]\n[POINT:none]")
FIX = ("[SHAPE:fix]\nthe list is empty so index 0 fails.\nnow: first = items[0]\n"
       "change to: first = items[0] if items else None\n[POINT:none]")
QUICK = "[SHAPE:fact]\nnine. [POINT:none]"

class Router:
    """A fake model that only gives the shaped reply when the system prompt asks for shapes."""
    def __init__(self, text=None): self.text, self.calls = text, []
    async def answer(self, request, system_prompt, on_text, on_status, prefer_strong=False, strong_timeout_s=None, fast_tries=None):
        q = str(request.user_prompt)
        self.calls.append((request, str(system_prompt), prefer_strong))
        shaped = "answer shapes." in str(system_prompt)
        text = self.text or (SOLUTION if "cart" in q else FIX if "error" in q else QUICK if shaped else "ok. [POINT:none]")
        if not shaped: text = "ok. [POINT:none]"
        for i in range(8, len(text) + 8, 8): on_text(text[:i])   # streamed in pieces
        role, model = ("strong", STRONGM) if prefer_strong else ("fast", FASTM)
        return RoutedAnswer(GeminiReply(text=text, finish_reason=types.FinishReason.STOP), ModelChoice(role, model, "low", 10), 1, None)

class Gem:
    CHECKS_SEAL = True
    def __init__(self, verdict="easy"): self.verdict, self.calls = verdict, []
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        self.calls.append((model, str(system_prompt)[:30], len(request.images)))
        if "search query" in system_prompt: return "latest python"
        if "hard or easy" in system_prompt: return self.verdict
        return "1: instruction"
    async def aclose(self): pass

class Search:
    CHECKS_SEAL = True
    def __init__(self): self.queries = []
    async def search(self, q):
        from clicky.llm import web_search as W
        self.queries.append(str(q)); return W.SearchOutcome(q, [W.SearchResult("Phys", "https://example.org", "g is 9.80665")], credits_used=2)
    async def aclose(self): pass

class NoTyper:
    async def type_draft(self, *a): raise AssertionError("must not type")
    async def replace_previous(self, *a): raise AssertionError("must not type")
    async def aclose(self): pass

class FakeSpeech:
    started = False
    def __init__(self): self.fed, self.final, self.ended = [], None, False
    def feed(self, t): self.fed.append(t); FakeSpeech.started = True
    def end(self, final=None): self.final, self.ended = final, True

ov = Overlay(); ov.show_cursor_at = lambda x, y: None; ov.fly_cursor_to = lambda x, y: None
sm = st.CompanionStateMachine(ov); sm._typer = NoTyper(); bubble = ov._bubble
shown = []
_real_show = ov.update_bubble_text
ov.update_bubble_text = lambda t: (shown.append(t), _real_show(t))
loop = asyncio.new_event_loop(); asyncio.set_event_loop(loop)
SAID = []
sm._say = lambda text: SAID.append(text)   # what the speak switch would read out
ENDS = []
sm._end_speech = lambda speech, final, error: ENDS.append((speech, final, error))
sm._memory.clear()

def typed(text, router=None, gem=None, search=None, speak=False, memory_clear=True, **opts):
    if memory_clear: sm._memory.clear()
    shown.clear(); SAID.clear(); ENDS.clear()
    sm._persisted.agent_mode = "vision"; sm._router = router or Router(); sm._gemini = gem or Gem(); sm._web_search = search
    sm._persisted.speak_on = speak; sm._persisted.voice_on = True
    sm._voice_files = type("VF", (), {"missing_for_speaking": lambda self: [], "error_sound": Path("/nonexistent")})()
    ov.prompt_submitted.emit(text, None, AskOptions(**opts)); app.processEvents()
    if sm._current_task is not None:
        loop.run_until_complete(asyncio.gather(sm._current_task, return_exceptions=True))
    return sm._router

# a. a physics-style problem gets the full worked-solution shape
r = typed(PHYS_Q)
sysp = r.calls[0][1]
check("a. the system prompt asks for the shapes, with the worked-solution recipe",
      "answer shapes." in sysp and "step by step" in sysp and "what we're doing and why" in sysp and "then the math for that step" in sysp and "final answer" in sysp and "no slang" in sysp)
final = shown[-1]
check("a. the bubble shows the full worked solution (plain math with no $ stays as written)", all(p in final for p in ("m = 2 kg", "F = m a", "a = ", "= 3 m/s2", "v = 9 m/s")), final[:120])
check("a. no tag is ever visible (final or streaming)", not any(tag in t for t in shown for tag in ("[SHAPE", "[OFFER", "[POINT", "[SHA", "[OFF", "[POI")))
check("a. the offer sentence is visible, its tag is not", "i can look up the exact value if you want." in final)
check("a. memory keeps the answer without the shape and offer tags", "m = 2 kg" in sm._memory.recent[-1].assistant_text and "[SHAPE" not in sm._memory.recent[-1].assistant_text and "[OFFER" not in sm._memory.recent[-1].assistant_text)

# b. an error message gets the cause, the exact old line and the exact new line
r = typed(ERR_Q)
sysp = r.calls[0][1]
check("b. the system prompt asks for cause, then the exact current and replacement lines", "exact current line" in sysp and "exact replacement line" in sysp)
final = shown[-1]
check("b. the bubble has the cause, the old line and the new line", "index 0 fails" in final and "now: first = items[0]" in final and "change to: first = items[0] if items else None" in final, final[:120])

# c. the user's own words override the picker
r = typed("keep it short: " + PHYS_Q)
check("c. 'short' adds the short-answer line, after the shapes", r.calls[0][1].index("answer shapes.") < r.calls[0][1].index("asked for a short answer"))
r = typed("explain fully " + PHYS_Q)
check("c. 'explain fully' adds the full-answer line", "asked for a full explanation" in r.calls[0][1] and "asked for a short answer" not in r.calls[0][1])
r = typed("what is a mutex")
check("c. no such words: no override line", "beats the answer shape" not in r.calls[0][1])
r = typed("keep it short: " + PHYS_Q, length="long")
check("c. a length button is still the very last line (it wins over everything)", r.calls[0][1].rstrip().endswith("do not cut it off.") or "length for this" in r.calls[0][1][-600:], r.calls[0][1][-200:])

# e. a hard question goes to the strong model, a simple one to the fast model
g = Gem(); r = typed(PHYS_Q, gem=g)
check("e. hard question → strong model first", r.calls[0][2] is True and g.calls == [])
check("e. ...the footer says why (and which model answered)", "hard question: strong model first" in bubble._footer.text() and STRONGM in bubble._footer.text(), bubble._footer.text()[:200])
g = Gem(); r = typed("what time is it in tokyo right now", gem=g)
check("e. simple question → fast model, no check call", r.calls[0][2] is False and g.calls == [] and "hard question" not in bubble._footer.text() and FASTM in bubble._footer.text())
g = Gem("hard"); r = typed(UNSURE, gem=g)
check("e. unsure → one text-only check call; 'hard' → strong", r.calls[0][2] is True and len(g.calls) == 1 and g.calls[0][2] == 0)
g = Gem("easy"); r = typed(UNSURE, gem=g)
check("e. unsure → 'easy' → fast", r.calls[0][2] is False and len(g.calls) == 1)
g = Gem(); r = typed("what time is it in tokyo right now", gem=g, strong=True)
check("e. the strong button still forces strong, no note", r.calls[0][2] is True and "hard question" not in bubble._footer.text())
settings.answer_shapes_on = False
r = typed(PHYS_Q)
check("switch off: today's prompt (no shapes), no escalation", "answer shapes." not in r.calls[0][1] and r.calls[0][2] is False)
settings.answer_shapes_on = True

# d. long answers show in full, the voice says one short line
r = typed(PHYS_Q, speak=True)
check("d. typed + speak switch: the spoken text is the one short line", SAID == [settings.spoken_line_solution], SAID)
check("d. ...with no equation in it", all(c not in SAID[0] for c in "=+*/0123456789"))
r = typed(ERR_Q, speak=True)
check("d. a fix is spoken as its own one short line", SAID == [settings.spoken_line_fix], SAID)
r = typed("what is four plus five", speak=True)
check("d. a quick fact is still spoken as it is", SAID == ["nine."], SAID)

class Listener:
    transcript = ""
    def __init__(self, *a, **k): self.seconds_recorded = 0
    async def start(self): pass
    async def cancel(self): pass
    async def finish(self): return Listener.transcript
st.VoiceListener = Listener
VOICE_FILES = type("VF", (), {"missing_for_listening": lambda self: [], "missing_for_speaking": lambda self: [],
                              "whisper_cli": Path("/nonexistent"), "whisper_model": Path("/nonexistent"),
                              "error_sound": Path("/nonexistent")})()
sm._play_error_sound = lambda: None
def voice(transcript, router=None, gem=None, search=None):
    sm._voice_files = VOICE_FILES
    shown.clear(); SAID.clear(); ENDS.clear(); ov.dismiss(); app.processEvents(); sm._memory.clear()
    FakeSpeech.started = False; sp = FakeSpeech()
    sm._new_spoken_answer = lambda kind="voice": sp
    sm._persisted.agent_mode = "vision"; sm._router = router or Router(); sm._gemini = gem or Gem(); sm._web_search = search
    sm._persisted.voice_on = True
    Listener.transcript = transcript
    sm.talk_pressed(); sm.talk_released("key")
    loop.run_until_complete(asyncio.gather(sm._current_task, return_exceptions=True))
    return sp
sp = voice(PHYS_Q)
check("d. voice: a worked solution is never fed to Piper while it streams", sp.fed == [], sp.fed)
check("d. voice: Piper gets only the one short line at the end", len(ENDS) == 1 and ENDS[0][0] is sp and ENDS[0][1] == settings.spoken_line_solution and not ENDS[0][2], ENDS)
check("d. voice: the bubble still shows the full solution", "v = u + a t = 0 + 3 * 3 = 9 m/s" in shown[-1])
sp = voice("what is four plus five")
check("d. voice: a quick fact streams to Piper as before", sp.fed and ENDS[0][1] == "nine.", (sp.fed, ENDS))
sp = voice(PHYS_Q, router=Router("v = u + a t\nv = 0 + 3 * 3\nv = 9 m/s\nit is nine. [POINT:none]"))
check("d. voice: an untagged equation-filled answer, nothing fed yet at the end → the line", ENDS[0][1] == settings.spoken_line_solution or sp.started, (sp.fed, ENDS))

# f. an offer followed by "yes" runs exactly one search; no yes, no search
S1 = Search()
typed(PHYS_Q, search=S1)
check("f. the answer with an offer runs no search by itself", S1.queries == [])
check("f. ...the offer is kept for one question (not in the bubble as a tag)", sm._offer is not None and str(sm._offer) == "cart acceleration formula")
typed("yes", search=S1, memory_clear=False)
check("f. 'yes' right after the offer runs exactly one search, with the offered query", S1.queries == ["cart acceleration formula"], S1.queries)
check("f. ...the search results are given to the model, the question stays 'yes'",
      "9.80665" in str(sm._router.calls[0][0].search_context) and str(sm._router.calls[0][0].user_prompt) == "yes")
check("f. ...the offer is used up", sm._offer is None)
typed("yes", search=S1, memory_clear=False)
check("f. a second 'yes' with no new offer searches nothing", S1.queries == ["cart acceleration formula"])
S2 = Search()
typed(PHYS_Q, search=S2)
typed("no thanks", search=S2, memory_clear=False)
check("f. 'no thanks' → no search", S2.queries == [] and sm._offer is None)
typed(PHYS_Q, search=S2)
typed("now do part b", search=S2, memory_clear=False)
check("f. any other question → no search, and the offer is dropped", S2.queries == [] and sm._offer is None)
typed(PHYS_Q, search=S2)
typed("yes", search=S2, memory_clear=False)
typed("yes", search=S2, memory_clear=False)
check("f. 'yes' once = one search, even asked twice", len(S2.queries) == 1, S2.queries)
typed(PHYS_Q, search=S2)
typed("ok what about part b", search=S2, memory_clear=False)
check("f. 'ok what about part b' is a new question, not a yes", len(S2.queries) == 1)
typed(PHYS_Q, search=S2)
typed("write an email to sam", search=S2, memory_clear=False, write=True)
typed("yes", search=S2, memory_clear=False)
check("f. a Write request in between drops the offer", len(S2.queries) == 1, S2.queries)
typed(PHYS_Q, search=None)
typed("yes", search=None, memory_clear=False)
check("f. 'yes' with web search off: answered without search, with the usual note", "web search is off" in bubble._footer.text(), bubble._footer.text()[:200])
typed("yes", search=S2)
check("f. 'yes' with no offer at all searches nothing", len(S2.queries) == 1)
settings.answer_shapes_on = False
typed(PHYS_Q, search=S2); typed("yes", search=S2, memory_clear=False)
check("f. switch off: no offer is kept, no search", len(S2.queries) == 1 and sm._offer is None)
settings.answer_shapes_on = True
n_before = len(S2.queries)
S3 = Search(); g = Gem()
sp = voice(PHYS_Q, search=S3)
check("f. a voice answer with an offer runs no search by itself", S3.queries == [] and sm._offer is not None)
sm._voice_files = VOICE_FILES; sm._new_spoken_answer = lambda kind="voice": FakeSpeech(); Listener.transcript = "yes please"; shown.clear(); sm._persisted.agent_mode = "vision"; sm._router = Router(); sm._web_search = S3
sm.talk_pressed(); sm.talk_released("key"); loop.run_until_complete(asyncio.gather(sm._current_task, return_exceptions=True))
check("f. voice 'yes please' → exactly one search, with the offered query (no query writer call)", S3.queries == ["cart acceleration formula"], S3.queries)

# g. a follow-up sees the previous answer
r = typed(PHYS_Q)
r = typed("now do part b", memory_clear=False)
hist = r.calls[0][0].history
check("g. 'now do part b' is sent with the previous question and answer as history",
      len(hist) == 1 and "2 kg cart" in hist[0].user_text and "v = 9 m/s" in hist[0].assistant_text, [h.user_text[:30] for h in hist])
check("g. ...the history holds no shape or offer tag", "[SHAPE" not in hist[0].assistant_text and "[OFFER" not in hist[0].assistant_text)
check("g. ...the follow-up is sent as typed, not rewritten", str(r.calls[0][0].user_prompt) == "now do part b")

check("log lines hold no question text", not any(w in l for l in LOGS.lines for w in ("velocity", "tokyo", "mutex", "cart", "TypeError")))

n = sum(PASS)
print(f"{n}/{len(PASS)} passed")

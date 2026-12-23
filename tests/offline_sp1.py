"""SP1: stop waiting on dead calls (Gemini only).

Step 1: one try per model for Vision (no rounds, no round pause), no busy pause (switch at once),
the strong button and Write's fast-fast-strong order unchanged; a background draft that fails the
same Gemini way twice in a row goes to the bubble after the 2nd failure.
Step 2 (STEP2 section): the SP0b first-word limits (image fast 5 s, image strong 15 s, text 3 s).
Fakes only; no network. The "never answers" runs take real time at the configured limits.
Run: python offline_sp1.py <repo> <state dir>"""
import asyncio, inspect, logging, os, sys, time
sys.path.insert(0, sys.argv[1])
from clicky import tasks as _T
if not hasattr(_T, "SAME_FAILURE_LIMIT"):
    print("SKIP the whole SP1 suite  [skipped (speed work SP1 is not on this branch)]\n\n0/0 passed"); sys.exit(0)
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from types import SimpleNamespace as NS
import httpx
from google.genai import types
from clicky import tasks as T
from clicky.llm import model_router as R
from clicky.llm.gemini import GeminiReply, GeminiRequest, LabeledImage
from clicky.config import settings

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))
RECORDS = []
class Keep(logging.Handler):
    def emit(self, record): RECORDS.append(record.getMessage())
logging.getLogger().addHandler(Keep(level=logging.DEBUG)); logging.getLogger().setLevel(logging.DEBUG)
STEP2 = hasattr(settings, "text_first_word_timeout_s")

class Limits:
    def is_daily_limited(self, m): return False
    def mark_daily_limited(self, m): pass

class Fake:
    """A fake Gemini client. `plan` per call: "hang" (never a first word), "busy" (503-style
    transport error at once), or a number (seconds to the first word, then the answer)."""
    def __init__(self, *plan, default="hang"): self.plan, self.default, self.calls = list(plan), default, []
    async def stream_response(self, request, system_prompt, model, thinking_level):
        self.calls.append((model, round(time.monotonic(), 3)))
        what = self.plan.pop(0) if self.plan else self.default
        if what == "hang":
            await asyncio.sleep(3600)
        if what == "busy":
            raise httpx.ConnectError("busy")
        await asyncio.sleep(what)
        yield GeminiReply(text="Hello")
        yield GeminiReply(text="Hello there", finish_reason=types.FinishReason.STOP)

def real_router(client):
    """Built exactly as state.py `_ensure_clients` builds it, from the settings."""
    kw = dict(client=client,
              fast=R.ModelChoice("fast", "fast-m", "medium", settings.fast_first_word_timeout_s),
              strong=R.ModelChoice("strong", "strong-m", "medium", settings.strong_takeover_timeout_s),
              strong_on_request_timeout_s=settings.strong_request_timeout_s, limits=Limits())
    if STEP2:
        kw["text_first_word_timeout_s"] = settings.text_first_word_timeout_s
    return R.ModelRouter(**kw)

def small_router(client, fast=0.3, strong=0.5, text=None):
    kw = dict(client=client, fast=R.ModelChoice("fast", "fast-m", "medium", fast),
              strong=R.ModelChoice("strong", "strong-m", "medium", strong), strong_on_request_timeout_s=0.8,
              limits=Limits())
    if STEP2:
        kw["text_first_word_timeout_s"] = text if text is not None else fast
    return R.ModelRouter(**kw)

IMG = [LabeledImage(b"x", "screen")]
def ask(router, images=True, **kw):
    req = GeminiRequest(user_prompt="q", images=list(IMG) if images else [])
    async def go():
        t0 = time.monotonic()
        try:
            a = await router.answer(req, "sys", lambda t: None, lambda s: None, **kw)
            return a, None, time.monotonic() - t0
        except R.RouterError as exc:
            return None, exc, time.monotonic() - t0
    return asyncio.run(go())
def models(c): return [m for m, _ in c.calls]

# ====================== settings and wiring
check("the rounds, round pause and busy wait settings are gone",
      not any(hasattr(settings, n) for n in ("fallback_rounds", "round_pause_s", "retry_wait_s")))
params = inspect.signature(R.ModelRouter.__init__).parameters
check("the router takes no rounds, round pause or busy wait", not {"rounds", "round_pause_s", "retry_wait_s"} & set(params))
src = open(os.path.join(sys.argv[1], "clicky/state.py")).read()
check("state.py passes none of the removed settings", "fallback_rounds" not in src and "round_pause_s" not in src
      and "retry_wait_s" not in src)
env = open(os.path.join(sys.argv[1], ".env.example")).read()
check(".env.example lists none of the removed settings", not any(n in env for n in ("FALLBACK_ROUNDS", "ROUND_PAUSE_S", "RETRY_WAIT_S")))
check("the strong button keeps its long timer (90 s) and Write's strong-first keeps 30 s",
      settings.strong_request_timeout_s == 90.0 and settings.writing_strong_timeout_s == 30.0)

# ====================== Vision: a model that never answers
c = Fake(); a, err, took = ask(real_router(c))
limit = settings.fast_first_word_timeout_s + settings.strong_takeover_timeout_s
check(f"Vision, never answers: one fast try and one strong try, nothing more", models(c) == ["fast-m", "strong-m"], models(c))
check(f"Vision, never answers: ends with the error text after the two timers ({limit:g} s), not 40 s+",
      err is not None and str(err) == "neither gemini model started answering in time. try again in a bit."
      and limit - 0.1 < took < limit + 1.0, (str(err), round(took, 2)))
check("the error says how every try failed (kind too slow)", err is not None and err.kind == R.FailureKind.TOO_SLOW)
gap = c.calls[1][1] - c.calls[0][1] if len(c.calls) == 2 else -1
check("the strong model starts right when the fast timer ends (no pause)",
      abs(gap - settings.fast_first_word_timeout_s) < 0.3, round(gap, 2))

# ====================== a fake that answers after 1 s: nothing changes
c = Fake(1.0); a, err, took = ask(real_router(c))
check("answers after 1 s: one call, the answer, try 1", err is None and models(c) == ["fast-m"] and a.tries == 1
      and a.reply.text == "Hello there" and 0.9 < a.first_word_s < 1.3, (models(c), err))
check("answers after 1 s: no failure reason in the footer", a is not None and a.first_failure_reason is None)
c = Fake(1.0); a, err, took = ask(real_router(c), images=False, fast_tries=2)
check("Write draft answering after 1 s: one call, unchanged", err is None and models(c) == ["fast-m"] and a.tries == 1)

# ====================== busy: switch at once, no 2 s pause, no second ask
RECORDS.clear()
c = Fake("busy", 0.05); a, err, took = ask(small_router(c, fast=5.0, strong=5.0))
check("fast busy: the strong model takes over at once (no busy pause, fast not asked again)",
      err is None and models(c) == ["fast-m", "strong-m"] and took < 0.5 and a.tries == 2, (models(c), round(took, 2)))
check("no 'busy, retrying' line any more", not any("retrying in" in r for r in RECORDS))
c = Fake("busy", "busy"); a, err, took = ask(small_router(c, fast=5.0, strong=5.0))
check("both busy: the error at once, the 'both busy' text and kind", err is not None and took < 0.5
      and str(err) == "both gemini models were busy. try again in a bit." and err.kind == R.FailureKind.BUSY
      and models(c) == ["fast-m", "strong-m"], (str(err), round(took, 2)))
c = Fake("busy", "hang"); a, err, took = ask(small_router(c, fast=5.0, strong=0.3))
check("mixed failures (busy, then too slow): no shared kind, both named in the text", err is not None and err.kind is None
      and "busy" in str(err) and "in time" in str(err), str(err))

# ====================== the other orders are unchanged, and pause-free
c = Fake(); a, err, took = ask(small_router(c), images=False, fast_tries=2)
check("Write draft without the strong button: fast, fast, strong, then the error",
      models(c) == ["fast-m", "fast-m", "strong-m"] and err is not None, models(c))
c = Fake(); a, err, took = ask(small_router(c), prefer_strong=True)
check("the strong button: strong (its long timer) then fast, then the error",
      models(c) == ["strong-m", "fast-m"] and err is not None and 0.8 + 0.3 - 0.1 < took < 0.8 + 0.3 + 0.4, (models(c), round(took, 2)))
c = Fake("hang", 0.05); a, err, took = ask(small_router(c))
check("fast too slow, strong answers: the footer names the fast model", err is None and a.first_failure_reason
      and a.first_failure_reason.startswith("the fast model didn't start answering within"), a and a.first_failure_reason)

# ====================== background drafts: the same Gemini failure twice → the bubble
class Clock:
    def __init__(self): self.now, self.sleeps = 1000.0, []
    def __call__(self): return self.now
    async def sleep(self, s): self.sleeps.append(s); self.now += s; await asyncio.sleep(0)
WIN = NS(window_id=7, app_name="notes")
BUSY = "both gemini models were busy. try again in a bit."
SLOW_MIXED = "gemini couldn't answer after 3 tries: the fast model didn't start answering in time, and the strong model was busy. try again in a bit."
def world(errors):
    c = Clock(); w = NS(clock=c, writes=0, untyped=[], delivered=[])
    async def write(task):
        w.writes += 1
        e = errors[w.writes - 1] if w.writes <= len(errors) else None
        if e is not None: raise e
        return "the draft"
    async def deliver(task):
        w.delivered.append(1); return T.Delivery(T.TYPED)
    async def show(task, why): w.untyped.append((task.end_code, why))
    w.m = T.BackgroundTasks(write, deliver, lambda: True, lambda t: None, show, idle_seconds=lambda: 10.0,
                            clock=c, sleep=c.sleep, wall=c, show_wait_s=1.0)
    return w
def drive(w):
    async def go():
        t = w.m.start("r", WIN); await asyncio.gather(t.job, return_exceptions=True); return t
    return asyncio.run(go())
def gaps(w): return [s for s in w.clock.sleeps if s != T.BUSY_POLL_S]

check("the limit is 2 in a row", T.SAME_FAILURE_LIMIT == 2)
w = world([R.RouterError(BUSY)] * 9); t = drive(w)
check("both busy twice in a row: written twice, then the bubble with that reason (not 6 writes, 125 s)",
      w.writes == 2 and gaps(w) == [5.0] and w.untyped == [("no_draft", BUSY)] and w.delivered == [], (w.writes, gaps(w), w.untyped))
w = world([R.RouterError(SLOW_MIXED)] * 9); t = drive(w)
check("the Nov 12 case (too slow + busy, the same text twice): stops after the 2nd",
      w.writes == 2 and w.untyped == [("no_draft", SLOW_MIXED)], (w.writes, w.untyped))
w = world([R.RouterError(BUSY), R.RouterError(SLOW_MIXED), R.RouterError(BUSY), None]); t = drive(w)
check("different Gemini failures in a row are not 'the same': rewrites go on, the 4th works and is typed",
      w.writes == 4 and gaps(w) == [5.0, 10.0, 20.0] and w.delivered == [1] and w.untyped == [], (w.writes, gaps(w)))
w = world([R.RouterError(BUSY), RuntimeError("Gemini didn't finish the draft"), R.RouterError(BUSY), None]); t = drive(w)
check("a cut-off draft in between resets the count", w.writes == 4 and w.delivered == [1], w.writes)
w = world([RuntimeError("Gemini didn't finish the draft")] * 9); t = drive(w)
check("an empty or cut-off draft still gets every rewrite (6 writes, 5 to 60 s apart)",
      w.writes == 6 and gaps(w) == list(T.DRAFT_GAPS_S) and w.untyped == [("no_draft", "Gemini didn't finish the draft")],
      (w.writes, gaps(w)))
w = world([R.RouterError(BUSY), None]); t = drive(w)
check("one failure, then a draft: typed as before", w.writes == 2 and w.delivered == [1] and w.untyped == [])

# ====================== STEP2: the SP0b first-word limits
if STEP2:
    check("SP0b limits: fast with a screenshot 5 s, strong with a screenshot 15 s, text only 3 s",
          (settings.fast_first_word_timeout_s, settings.strong_takeover_timeout_s, settings.text_first_word_timeout_s)
          == (5.0, 15.0, 3.0))
    check(".env.example sets the same three", "FAST_FIRST_WORD_TIMEOUT_S=5\n" in env and "STRONG_TAKEOVER_TIMEOUT_S=15\n" in env
          and "TEXT_FIRST_WORD_TIMEOUT_S=3\n" in env)
    check("state.py passes the text limit", "text_first_word_timeout_s=settings.text_first_word_timeout_s" in src)
    c = Fake(); a, err, took = ask(real_router(c), images=False, fast_tries=2)
    check("text Write draft, never answers: fast 3 s, fast 3 s, strong 3 s = ends after ≈ 9 s",
          models(c) == ["fast-m", "fast-m", "strong-m"] and err is not None and 8.9 < took < 10.0, (models(c), round(took, 2)))
    c = Fake(); a, err, took = ask(real_router(c), images=False)
    check("text call, default order, never answers: 3 s + 3 s", models(c) == ["fast-m", "strong-m"] and 5.9 < took < 7.0, round(took, 2))
    c = Fake("hang", 0.05); a, err, took = ask(real_router(c), images=False)
    check("the footer names the text limit (3 s)", a is not None and a.first_failure_reason == "the fast model didn't start answering within 3 s",
          a and a.first_failure_reason)
    c = Fake("hang", 0.05); a, err, took = ask(real_router(c))
    check("the footer names the image limit (5 s)", a is not None and a.first_failure_reason == "the fast model didn't start answering within 5 s",
          a and a.first_failure_reason)
    c = Fake(4.0); a, err, took = ask(real_router(c))
    check("an image answer at 4 s still counts (under the 5 s image limit)", err is None and models(c) == ["fast-m"])
    c = Fake(4.0, 0.05); a, err, took = ask(real_router(c), images=False)
    check("a text answer at 4 s is cut at 3 s and the strong model answers", err is None and models(c) == ["fast-m", "strong-m"])
    c = Fake(); a, err, took = ask(small_router(c, fast=0.3, strong=0.5, text=0.2), prefer_strong=True, images=False)
    check("the strong button keeps its own long timer on text calls too (then fast at the text limit)",
          models(c) == ["strong-m", "fast-m"] and 0.8 + 0.2 - 0.1 < took < 0.8 + 0.2 + 0.4, round(took, 2))
    c = Fake(); a, err, took = ask(small_router(c, fast=0.3, strong=0.5, text=0.2), prefer_strong=True, strong_timeout_s=0.6, images=False)
    check("Write's strong-first timer (30 s in real use) is kept on text calls", 0.6 + 0.2 - 0.1 < took < 0.6 + 0.2 + 0.4, round(took, 2))

print(f"{sum(PASS)}/{len(PASS)} passed")

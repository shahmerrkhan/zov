"""The one backup step after strong (plan-providers section 6, commit 2, llm/model_router.py).

Fake client and fake backup only: no key, no network, no screen. Shows that with a `Backup` the order is
strong, backup, fast; that every strong failure reaches the backup and every backup failure reaches fast;
how the door's refusals, daily limits and all-failed messages behave; and that the backup reports once."""
import asyncio, logging, os, sys, types as T
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from google.genai import errors as genai_errors
from clicky.privacy import gate as G
from clicky.llm import model_router as MR
from clicky.llm.gemini import GeminiReply, GeminiRequest
from clicky.llm.model_router import Backup, FailureKind, ModelChoice, ModelRouter, RouterError
from clicky.llm.providers import errors as E

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

class Grab(logging.Handler):
    def __init__(self): super().__init__(); self.lines = []
    def emit(self, r): self.lines.append(r.getMessage())
grab = Grab()
logging.getLogger("clicky").addHandler(grab)
logging.getLogger("clicky").setLevel(logging.DEBUG)

def gem(code, details=None):
    return genai_errors.APIError(code, {"error": {"code": code, "status": "X", "message": "m",
                                                  "details": details or []}})

def http(status):
    exc = type("HTTPStatusError", (Exception,), {})("SECRET-BODY")
    exc.response = T.SimpleNamespace(status_code=status, headers={}, text="")
    return exc

class Limits:
    def __init__(self, *limited): self.limited, self.marked = set(limited), []
    def is_daily_limited(self, model): return model in self.limited
    def mark_daily_limited(self, model): self.marked.append(model)

class Run:
    """`how[name]` for "s", "f", "b": 'ok', 'stall', 'empty', 'blocked', 'break' or an exception to raise."""
    def __init__(self, **how):
        self.how, self.calls, self.closed, self.reports, self.status = how, [], [], [], []
    async def _gen(self, name):
        try:
            how = self.how.get(name, "ok")
            if isinstance(how, BaseException):
                raise how
            if how == "stall":
                await asyncio.sleep(30)
            if how == "empty":
                return
            if how == "blocked":
                yield GeminiReply(block_reason="SAFETY")
                return
            yield GeminiReply(text=name)
            if how == "break":
                raise http(503)
        finally:
            self.closed.append(name)
    def stream_response(self, request, system_prompt, model, thinking_level):
        self.calls.append(model)
        return self._gen(model)
    def backup(self, cap=0.05):
        def open_stream(*, request, system_prompt, model, thinking_level):
            self.calls.append("b")
            return self._gen("b")
        return Backup("groq", ModelChoice("strong", "b-model", "high", cap), open_stream, self.reports.append)

def router(run, limits=None, strong_s=0.05, fast_s=0.05):
    return ModelRouter(run, ModelChoice("fast", "f", "low", fast_s), ModelChoice("strong", "s", "high", strong_s),
                       strong_s, limits or Limits(), rounds=1, round_pause_s=0, retry_wait_s=0.01)

def ask(run, limits=None, backup=True, prefer_strong=True, **kw):
    async def go():
        return await router(run, limits).answer(
            GeminiRequest(user_prompt="q"), "sys", lambda t: None, run.status.append,
            prefer_strong=prefer_strong, backup=run.backup() if backup is True else backup, **kw)
    try:
        return asyncio.run(go())
    except (RouterError, G.Refused) as exc:
        return exc

def kinds(run):
    return [None if f is None else f.kind for f in run.reports]

# ---------- order and timers
r = Run(s="stall", b="stall")
timed = []
real = ModelRouter._attempt
async def spy(self, choice, request, system_prompt, on_text, deadline, backup=None):
    timed.append(round(deadline - asyncio.get_running_loop().time(), 2))
    return await real(self, choice, request, system_prompt, on_text, deadline, backup)
ModelRouter._attempt = spy
async def timers():
    rt = ModelRouter(r, ModelChoice("fast", "f", "low", 10.0), ModelChoice("strong", "s", "high", 20.0), 90.0,
                     Limits(), retry_wait_s=0.01, strong_cap_s=15.0)
    r.how = {"s": gem(404), "b": http(500)}
    return await rt.answer(GeminiRequest(user_prompt="q"), "sys", lambda t: None, r.status.append,
                           prefer_strong=True, backup=r.backup(cap=10.0))
a = asyncio.run(timers())
ModelRouter._attempt = real
check("order: strong, backup, fast", r.calls == ["s", "b", "f"] and a.choice.role == "fast", r.calls)
check("timers 15 / 10 / today's fast", timed == [15.0, 10.0, 10.0], timed)
check("status names each step", r.status == ["asking s…", "trying groq…", "trying f…"], r.status)

r = Run()
a = ask(r)
check("strong answers: no backup, no report", r.calls == ["s"] and r.reports == [] and a.provider == "")
for label, kw in (("not strong", {"prefer_strong": False}), ("drafts", {"prefer_strong": False, "fast_tries": 2})):
    r = Run(s="stall", f="stall")
    ask(r, **kw)
    check(f"{label}: the backup is never tried", "b" not in r.calls and r.reports == [], r.calls)

# ---------- every strong failure reaches the backup
STRONG = {"too slow": "stall", "busy": gem(503), "per minute": gem(429), "daily": gem(429, [{"q": "PerDay"}]),
          "empty": "empty", "bad key": gem(401), "unknown model": gem(404), "bad request": gem(400),
          "other": ValueError("x")}
for label, how in STRONG.items():
    r = Run(s=how)
    a = ask(r)
    calls = [c for i, c in enumerate(r.calls) if i == 0 or c != r.calls[i - 1]]  # strong may retry a busy one
    check(f"strong {label}: the backup answers",
          calls == ["s", "b"] and a.provider == "groq" and a.choice.model == "b-model" and r.reports == [None], r.calls)
a = ask(Run(s=gem(404)))
check("footer after a fatal strong failure", a.first_failure_reason == "the strong model couldn't take this request",
      a.first_failure_reason)
a = ask(Run(s=gem(400), b="empty"))
check("same footer when fast makes up for it", a.provider == "" and
      a.first_failure_reason == "the strong model couldn't take this request", a.first_failure_reason)
check("a backup answer counts as the second try", ask(Run(s="empty")).tries == 2)

# ---------- every backup failure reaches fast, reported once
BACKUP = {"too slow": ("stall", E.FailureKind.TIMEOUT), "empty": ("empty", E.FailureKind.OTHER),
          "busy": (http(503), E.FailureKind.BUSY), "per minute": (http(429), E.FailureKind.RATE),
          "bad key": (http(401), E.FailureKind.BAD_KEY), "bad request": (http(400), E.FailureKind.BAD_REQUEST),
          "too large": (http(413), E.FailureKind.TOO_LARGE), "other": (ValueError("x"), E.FailureKind.OTHER),
          "a Gemini-type error": (gem(503), E.FailureKind.BUSY)}
for label, (how, kind) in BACKUP.items():
    r, limits = Run(s="empty", b=how), Limits()
    a = ask(r, limits)
    check(f"backup {label}: one try, then fast, one report",
          r.calls == ["s", "b", "f"] and a.choice.model == "f" and kinds(r) == [kind] and limits.marked == [],
          (r.calls, kinds(r)))
check("the backup's error text stays out of the log", not any("SECRET-BODY" in line for line in grab.lines))
r = Run(s="empty", b="blocked")
a = ask(r)
check("a blocked backup reply is the answer, reported as success",
      a.reply.was_blocked and a.provider == "groq" and r.reports == [None] and r.calls == ["s", "b"])
r = Run(s="empty", b="break")
a = ask(r)
check("a backup stream broken mid-answer is kept, reported as success",
      a.reply.text == "b" and a.interrupted_error == "HTTPStatusError" and r.reports == [None])

# ---------- the door's refusals
for name in ("s", "b"):
    refusal = G.Refused("the gate's words")
    r = Run(**{"s": "empty", name: refusal})
    out = ask(r)
    check(f"gate.Refused on {name}: raised as is, nothing after, no report",
          out is refusal and r.calls[-1] == name and r.reports == [], (out, r.calls))
r = Run(s=E.UnknownProvider("no"))
a = ask(r)
check("ProviderRefused on strong: straight to fast, no report",
      r.calls == ["s", "f"] and a.choice.model == "f" and r.reports == [], r.calls)
check("... and the footer says the door", a.first_failure_reason == "zov's door refused the strong model's request",
      a.first_failure_reason)
r = Run(s="empty", b=E.ImagesNotAllowed("no"))
a = ask(r)
check("ProviderRefused on the backup: fast, no report", r.calls == ["s", "b", "f"] and r.reports == [], r.calls)
out = ask(Run(s=E.UnknownProvider("no"), f=E.UnknownProvider("no")))
check("both Gemini tries refused: the message says so", isinstance(out, RouterError)
      and str(out) == "zov's door refused the request for both gemini models.", out)
out = ask(Run(s=E.UnknownProvider("no"), f="empty"))
check("refused strong, failed fast: both named", "the strong model was refused by zov's door" in str(out)
      and "the fast model sent back an empty answer" in str(out), out)
refusal = E.UnknownProvider("no")
r = Run(s=refusal)
check("no backup: a ProviderRefused comes out as itself", ask(r, backup=None) is refusal and r.calls == ["s"])
refusal = G.Refused("the gate's words")
r = Run(s=refusal)
check("no backup: a gate.Refused comes out as itself", ask(r, backup=None) is refusal and r.calls == ["s"])

# ---------- daily limits
r = Run()
a = ask(r, Limits("s"))
check("strong remembered at its limit: the backup is tried", r.calls == ["b"] and a.provider == "groq"
      and a.first_failure_reason == "the strong model's daily limit is used up", r.calls)
r = Run(b="empty")
a = ask(r, Limits("s"))
check("... backup fails: fast, with its status", r.calls == ["b", "f"] and r.status[-1] == "trying f…", r.status)
r = Run()
a = ask(r, Limits("s", "f"))
check("both at their limits: the backup is still tried", r.calls == ["b"] and a.provider == "groq", r.calls)
r = Run(b="empty")
out = ask(r, Limits("s", "f"))
check("... and when it fails: today's both-limited message and kind",
      str(out) == MR._SAME_FAILURE_MESSAGES[FailureKind.DAILY_QUOTA] and out.kind == FailureKind.DAILY_QUOTA
      and r.calls == ["b"] and kinds(r) == [E.FailureKind.OTHER], out)
r = Run()
out = ask(r, Limits("s", "f"), backup=None)
check("both limited, no backup: nothing is called", r.calls == [] and out.kind == FailureKind.DAILY_QUOTA)

# ---------- everything fails
r = Run(s="empty", b=http(429), f="stall")
out = ask(r)
check("all fail: no backup in the message or the count", str(out) ==
      "gemini couldn't answer after 2 tries: the strong model sent back an empty answer, and the fast model "
      "didn't start answering in time. try again in a bit.", out)
for label, how, kind in (("bad key", gem(401), FailureKind.BAD_KEY),
                         ("unknown model", gem(404), FailureKind.MODEL_NOT_FOUND),
                         ("bad request", gem(400), FailureKind.OTHER)):
    alone = ask(Run(s=how), backup=None)
    for flabel, fast in (("busy", gem(503)), ("fatal", gem(401)), ("refused", E.UnknownProvider("no"))):
        r = Run(s=how, b=http(500), f=fast)
        out = ask(r)
        check(f"strong {label}, backup fails, fast {flabel}: strong's message and kind",
              isinstance(out, RouterError) and str(out) == str(alone) and out.kind == kind and "f" in r.calls, out)
r = Run(s=gem(404))
out = ask(r, backup=None)
check("no backup: a fatal strong failure stops", r.calls == ["s"] and out.kind == FailureKind.MODEL_NOT_FOUND)
r = Run(s="empty", b="empty", f=gem(401))
out = ask(r)
check("fast fatal after a soft strong failure: fast's message", out.kind == FailureKind.BAD_KEY, out)

# ---------- cancel
async def cancel():
    r = Run(s="empty", b="stall")
    task = asyncio.create_task(router(r).answer(GeminiRequest(user_prompt="q"), "sys", lambda t: None,
                                                r.status.append, prefer_strong=True, backup=r.backup(cap=30)))
    while "b" not in r.calls:
        await asyncio.sleep(0.001)
    await asyncio.sleep(0.01)
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    return r
r = asyncio.run(cancel())
check("cancel: no report, nothing after, the stream is closed",
      r.reports == [] and r.calls == ["s", "b"] and "b" in r.closed, (r.calls, r.closed))

print(f"{sum(PASS)}/{len(PASS)} passed")

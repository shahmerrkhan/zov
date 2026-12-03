"""The 15 s cap on the strong model's first word (today's Gemini router, llm/model_router.py).

Fake client only: no key, no network, no screen. Shows that every strong try's timer is the shorter of its
setting and the cap, that the fast timer, rounds, order, busy retry and backup don't change, that an answer
already started is never cut off, and that Clicky passes 15 s."""
import asyncio, os, pathlib, sys
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from clicky.llm.gemini import GeminiReply, GeminiRequest
from clicky.llm.model_router import ModelChoice, ModelRouter, RouterError
from clicky.llm.providers.chain import STRONG_CAP_S

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

class Limits:
    def is_daily_limited(self, model): return False
    def mark_daily_limited(self, model): pass

class Client:
    """`how[model]`: 'ok', 'stall' or 'slow_end' (a first word at once, the rest after the cap)."""
    def __init__(self, how): self.how, self.calls = how, []
    def stream_response(self, request, system_prompt, model, thinking_level):
        self.calls.append(model)
        return self._gen(self.how.get(model, "ok"))
    async def _gen(self, how):
        if how == "stall":
            await asyncio.sleep(30)
        yield GeminiReply(text="a")
        if how == "slow_end":
            await asyncio.sleep(0.3)
            yield GeminiReply(text="a b")

def router(client=None, cap=15.0, fast_s=10.0, takeover_s=20.0, request_s=90.0, rounds=3):
    return ModelRouter(client, ModelChoice("fast", "f", "low", fast_s), ModelChoice("strong", "s", "high", takeover_s),
                       request_s, Limits(), rounds=rounds, round_pause_s=0, retry_wait_s=0.01, strong_cap_s=cap)

def timers(r, *a):
    return [(c.role, c.first_word_timeout_s) for _, c in r._plan(*a)]

check("the cap Clicky uses is 15 s", STRONG_CAP_S == 15.0)
check("normal: three rounds, fast 10 s, strong 20 -> 15 s",
      timers(router(), False) == [("fast", 10.0), ("strong", 15.0)] * 3)
check("strong button: 90 -> 15 s, fast backup unchanged", timers(router(), True) == [("strong", 15.0), ("fast", 10.0)])
check("Write, strong button: 30 -> 15 s", timers(router(), True, 30.0) == [("strong", 15.0), ("fast", 10.0)])
check("Write drafts: fast, fast, strong 15 s",
      timers(router(), False, None, 2) == [("fast", 10.0), ("fast", 10.0), ("strong", 15.0)])
check("a shorter setting is kept", timers(router(takeover_s=5.0, request_s=8.0), True) == [("strong", 8.0), ("fast", 10.0)])
check("a long fast timer is not capped", timers(router(fast_s=40.0), False)[0] == ("fast", 40.0))
check("no cap given: as before", timers(router(cap=None), True) == [("strong", 90.0), ("fast", 10.0)])

def ask(r, **kw):
    said = []
    async def go():
        return await r.answer(GeminiRequest(user_prompt="q"), "sys", lambda t: None, said.append, **kw)
    try:
        return asyncio.run(go()), said
    except RouterError as exc:
        return exc, said

c = Client({"s": "stall"})
answer, said = ask(router(c, cap=0.05), prefer_strong=True)
check("a stalled strong model is left at the cap and the fast one answers",
      c.calls == ["s", "f"] and answer.choice.role == "fast", c.calls)
check("the footer reason names the capped time", "within 0.05 s" in (answer.first_failure_reason or ""),
      answer.first_failure_reason)
check("capped: the status doesn't promise a minute", said[0] == "asking s…", said)
_, said = ask(router(Client({}), cap=None), prefer_strong=True)
check("no cap: the old status line", said == ["asking s — this can take a minute…"], said)
answer, _ = ask(router(Client({"s": "slow_end"}), cap=0.05), prefer_strong=True)
check("an answer that started is not cut off", answer.reply.text == "a b" and answer.interrupted_error is None)

src = pathlib.Path(sys.argv[1], "clicky", "state.py").read_text()
check("Clicky builds its router with the cap", "strong_cap_s=STRONG_CAP_S" in src)

print(f"{sum(PASS)}/{len(PASS)} passed")

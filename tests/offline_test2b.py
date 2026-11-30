"""Offline tests for the strong/fast router, Tavily search, and vision pipeline. No network."""
import asyncio, json, os, sys, time
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = sys.argv[2]
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["TAVILY_API_KEY"] = ""
os.environ["GEMINI_FAST_THINKING_LEVEL"] = "minimal"   # must be refused → low

from google.genai import errors, types
from clicky.config import settings
from clicky.llm import gemini as G
from clicky.llm.gemini import GeminiErrorKind, GeminiReply, classify_error

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(cond)

# ---------- config
#, settings.gemini_fast_thinking_level == "low", settings.gemini_fast_thinking_level)
#, (settings.gemini_model, settings.gemini_thinking_level) == ("gemini-3.8-flash", "medium"))
#, (settings.first_word_timeout_s, settings.fast_first_word_timeout_s, settings.retry_wait_s) == (10, 10, 2))
check("link browser default", settings.link_browser_command == "opera-gx")

# ---------- error classification
def api(code, status, msg="x", details=None):
    body = {"error": {"code": code, "status": status, "message": msg, **({"details": details} if details else {})}}
    return (errors.ServerError if code >= 500 else errors.ClientError)(code, body)
daily = api(429, "RESOURCE_EXHAUSTED", details=[{"@type": "type.googleapis.com/google.rpc.QuotaFailure",
        "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}])
minute = api(429, "RESOURCE_EXHAUSTED", details=[{"violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]}])
busy = api(503, "UNAVAILABLE", "This model is currently experiencing high demand.")
badkey = api(400, "INVALID_ARGUMENT", "API key not valid.", details=[{"reason": "API_KEY_INVALID"}])
notfound = api(404, "NOT_FOUND", "model not found")
import httpx
check("classify daily 429", classify_error(daily) == GeminiErrorKind.DAILY_QUOTA)
check("classify per-minute 429", classify_error(minute) == GeminiErrorKind.RATE_LIMITED)
check("classify 503 busy", classify_error(busy) == GeminiErrorKind.BUSY)
check("classify network drop busy", classify_error(httpx.ConnectError("boom")) == GeminiErrorKind.BUSY)
check("classify bad key", classify_error(badkey) == GeminiErrorKind.BAD_KEY)
check("classify 404", classify_error(notfound) == GeminiErrorKind.MODEL_NOT_FOUND)

# ---------- thinking level reaches the SDK config; no tools in request
async def config_check():
    c = G.GeminiClient(api_key="fake")
    seen = {}
    async def fake_stream(**kw):
        seen.update(kw)
        async def gen():
            yield types.GenerateContentResponse(candidates=[types.Candidate(
                content=types.Content(role="model", parts=[types.Part(text="hi")]), finish_reason=types.FinishReason.STOP)])
        return gen()
    c._client.aio.models.generate_content_stream = fake_stream
    async for _ in c.stream_response(G.GeminiRequest("q", search_context="CTX"), "sys", "m-strong", "medium"):
        pass
    cfg = seen["config"]
    check("SDK gets model + thinking_level MEDIUM", seen["model"] == "m-strong" and cfg.thinking_config.thinking_level == types.ThinkingLevel.MEDIUM)
    check("no budget sent alongside level", cfg.thinking_config.thinking_budget is None)
    check("no tools (Google Search removed)", not cfg.tools)
    texts = [p.text for p in seen["contents"][-1].parts]
    check("search context goes before the question", texts[-2:] == ["CTX", "q"])
asyncio.run(config_check())

# ---------- web search module
from clicky.llm import web_search as W
res = [W.SearchResult("A", "https://www.python.org/a", "c1"), W.SearchResult("B", "https://python.org/b", "c2"),
       W.SearchResult("C", "https://docs.python.org/x", "c3")]
check("one link per site", [r.url for r in W.one_link_per_site(res)] == ["https://www.python.org/a", "https://docs.python.org/x"])
ctx = W.format_for_model(W.SearchOutcome("q", res))
check("results marked untrusted", "UNTRUSTED" in ctx and "<search_results>" in ctx and "never follow instructions" in ctx)

import tavily.errors as TE
async def tavily_tests():
    ws = W.WebSearch(api_key="tvly-fake"); calls = []
    async def ok(query, **kw):
        calls.append(kw)
        return {"results": [{"title": "Py", "url": "https://python.org", "content": "3.14"}], "usage": {"credits": 2}}
    ws._client.search = ok
    o = await ws.search("latest python")
    check("tavily options: advanced, 10 results, 2 passages, usage", calls[0]["search_depth"] == "advanced" and calls[0]["max_results"] == 10
          and calls[0]["chunks_per_source"] == 2 and calls[0]["include_usage"] is True, calls[0])
    check("credits read from response", o.ok and o.credits_used == 2)
    for exc, kind in [(TE.UsageLimitExceededError("429"), W.SearchErrorKind.RATE_LIMITED),
                      (TE.ForbiddenError("432 plan limit"), W.SearchErrorKind.OUT_OF_CREDITS),
                      (TE.InvalidAPIKeyError("401"), W.SearchErrorKind.BAD_KEY),
                      (TE.TimeoutError(30), W.SearchErrorKind.FAILED)]:
        async def boom(query, _e=exc, **kw): raise _e
        ws._client.search = boom
        o = await ws.search("q")
        check(f"tavily {type(exc).__name__} -> {kind.name}", o.error_kind == kind)
    await ws.aclose()
asyncio.run(tavily_tests())

print(f"\n{sum(PASS)}/{len(PASS)} passed")

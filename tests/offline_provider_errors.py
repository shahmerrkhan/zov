"""Provider error kinds and cooldowns (plan-providers step 3: llm/providers/errors.py, cooldown.py,
usage_store.py, gemini.shared_failure).

No key, no network, no screen: fake exceptions and a fake clock only. Shows that
- every failure (HTTP status, httpx exception, Gemini error) lands in one kind: busy, rate, daily, too_large,
  bad_key, bad_request, timeout, other;
- a failed provider is skipped for its cooldown (retry-after else 60 s, capped at 10 min; daily until the
  reset; bad key / bad request until restart; too large none) and a success clears it;
- cooldowns survive a restart through usage.json, except the until-restart ones;
- nothing but the provider name, the kind and a time is logged."""
import asyncio, json, logging, os, sys, tempfile
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
STATE = tempfile.mkdtemp(prefix="provider-errors-")
os.environ["XDG_STATE_HOME"] = STATE
import httpx
from google.genai import errors as gerrors
from clicky import usage_store
from clicky.llm import gemini as GM
from clicky.llm.providers import errors as E, cooldown as C
from clicky.llm.providers.errors import FailureKind as K, Failure

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

class Clock:
    def __init__(self, t=1_000_000.0): self.t = t
    def __call__(self): return self.t

def http_error(status, headers=None, body=""):
    req = httpx.Request("POST", "https://example.invalid/v1")
    return httpx.HTTPStatusError("x", request=req, response=httpx.Response(status, headers=headers or {}, text=body, request=req))

# ============ 1. the kinds, from a status
S = E.classify_status
check("503 / 502 / 504 / 500 / 529 -> busy", all(S(c).kind is K.BUSY for c in (500, 502, 503, 504, 529)))
check("429 -> rate", S(429).kind is K.RATE)
check("429 naming a per-day limit -> daily (Groq, OpenRouter, Gemini wording)",
      all(S(429, body=b).kind is K.DAILY for b in ("Rate limit reached ... on requests per day (RPD)",
                                                   "free-models-per-day", "GenerateRequestsPerDayPerProjectPerModel")))
check("413 -> too_large; so is a 429 or 400 that says 'Request too large'",
      S(413).kind is K.TOO_LARGE and S(429, body="Request too large for model").kind is K.TOO_LARGE
      and S(400, body="request too large").kind is K.TOO_LARGE)
check("401 / 403 / 402 -> bad_key", all(S(c).kind is K.BAD_KEY for c in (401, 403, 402)))
check("400 / 404 / 422 -> bad_request", all(S(c).kind is K.BAD_REQUEST for c in (400, 404, 422)))
check("408 -> timeout", S(408).kind is K.TIMEOUT)
check("anything else (418, 0, None) -> other", all(S(c).kind is K.OTHER for c in (418, 0, None, 200)))

# ============ 2. the kinds, from an exception
X = E.classify
check("httpx timeouts and asyncio/builtin timeouts -> timeout",
      all(X(e).kind is K.TIMEOUT for e in (httpx.ReadTimeout("t"), httpx.ConnectTimeout("t"), asyncio.TimeoutError(), TimeoutError())))
check("a connection error -> busy", X(httpx.ConnectError("down")).kind is K.BUSY)
check("an HTTP status error follows its status", X(http_error(429)).kind is K.RATE and X(http_error(401)).kind is K.BAD_KEY
      and X(http_error(400)).kind is K.BAD_REQUEST and X(http_error(503)).kind is K.BUSY)
check("a status error's body is read for 'per day' / 'too large'",
      X(http_error(429, body="tokens per day (TPD)")).kind is K.DAILY and X(http_error(413)).kind is K.TOO_LARGE)
check("any other exception -> other", X(ValueError("boom")).kind is K.OTHER and X(KeyError("k")).kind is K.OTHER)

# ============ 3. retry-after
check("Retry-After in seconds", E.retry_after_seconds({"Retry-After": "7"}) == 7.0 and S(429, {"retry-after": "12"}).retry_after == 12.0)
check("Retry-After as an HTTP date", 25 <= E.retry_after_seconds({"retry-after": "Thu, 01 Jan 1970 00:01:40 GMT"}, now=60.0) <= 41)
check("OpenRouter X-RateLimit-Reset (epoch ms)", E.retry_after_seconds({"X-RateLimit-Reset": "130000"}, now=100.0) == 30.0)
check("no header, junk header, past time -> None / 0, never negative",
      E.retry_after_seconds({}) is None and E.retry_after_seconds(None) is None and E.retry_after_seconds({"retry-after": "soon"}) is None
      and E.retry_after_seconds({"retry-after": "-5"}) == 0.0 and E.retry_after_seconds({"x-ratelimit-reset": "1000"}, now=100.0) == 0.0)
check("the wait rides on rate and busy failures", S(503, {"retry-after": "3"}).retry_after == 3.0)

# ============ 4. Gemini's own errors map onto the same kinds
def gerr(code, details=None, status="X"):
    body = {"error": {"code": code, "message": "m", "status": status}}
    if details is not None: body["error"]["details"] = details
    return (gerrors.ClientError if code < 500 else gerrors.ServerError)(code, body)
SF = GM.shared_failure
check("Gemini 503 -> busy, 429 -> rate, 429 PerDay -> daily",
      SF(gerr(503)).kind is K.BUSY and SF(gerr(429)).kind is K.RATE
      and SF(gerr(429, [{"violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}])).kind is K.DAILY)
check("Gemini 401 / 403 -> bad_key; 404 -> bad_request; 418 -> other",
      SF(gerr(401)).kind is K.BAD_KEY and SF(gerr(403)).kind is K.BAD_KEY and SF(gerr(404)).kind is K.BAD_REQUEST and SF(gerr(418)).kind is K.OTHER)
check("Gemini: a timeout is timeout (not busy); a connection error is busy; other exceptions other",
      SF(httpx.ReadTimeout("t")).kind is K.TIMEOUT and SF(TimeoutError()).kind is K.TIMEOUT
      and SF(httpx.ConnectError("x")).kind is K.BUSY and SF(RuntimeError("x")).kind is K.OTHER)
check("Gemini's old classify_error is unchanged", GM.classify_error(gerr(503)) is GM.GeminiErrorKind.BUSY
      and GM.classify_error(gerr(404)) is GM.GeminiErrorKind.MODEL_NOT_FOUND)

# ============ 5. cooldowns (in memory, fake clock)
clk = Clock()
cd = C.Cooldowns(clock=clk)
check("a provider that never failed isn't cooling", not cd.is_cooling("groq") and cd.remaining("groq") == 0.0 and cd.kind("groq") is None)
check("rate with no retry-after: skipped 60 s", cd.record_failure("groq", Failure(K.RATE)) == 60.0 and cd.is_cooling("groq") and cd.kind("groq") is K.RATE)
check("the skip is per provider", not cd.is_cooling("openrouter") and not cd.is_cooling("gemini"))
clk.t += 59
check("still cooling at 59 s", cd.is_cooling("groq") and 0 < cd.remaining("groq") <= 1.0)
clk.t += 2
check("tried again after 60 s", not cd.is_cooling("groq"))
check("busy with retry-after 5: skipped 5 s", cd.record_failure("groq", Failure(K.BUSY, 5.0)) == 5.0)
clk.t += 6
check("... then free", not cd.is_cooling("groq"))
check("retry-after is capped at 10 min", cd.record_failure("groq", Failure(K.RATE, 86400.0)) == 600.0)
check("a retry-after of 0 means no wait, not the default", cd.record_failure("x", Failure(K.RATE, 0.0)) == 0.0 and not cd.is_cooling("x"))
cd.record_success("groq")
check("a success clears the cooldown", not cd.is_cooling("groq"))
check("timeout and other: 60 s each", cd.record_failure("a", Failure(K.TIMEOUT)) == 60.0 and cd.record_failure("b", Failure(K.OTHER)) == 60.0)
check("a retry-after on timeout / other is ignored (60 s)", cd.record_failure("c", Failure(K.OTHER, 5.0)) == 60.0)
check("bad_key: skipped until restart", cd.record_failure("k", Failure(K.BAD_KEY)) == float("inf") and cd.is_cooling("k"))
check("bad_request: skipped until restart", cd.record_failure("r", Failure(K.BAD_REQUEST)) == float("inf") and cd.is_cooling("r"))
clk.t += 10 * 86400
check("... even days later", cd.is_cooling("k") and cd.is_cooling("r") and cd.remaining("k") == float("inf"))
check("too_large: no cooldown at all", cd.record_failure("t", Failure(K.TOO_LARGE)) is None and not cd.is_cooling("t"))
check("a success clears an until-restart cooldown too", (cd.record_success("k"), not cd.is_cooling("k"))[1])
cd2 = C.Cooldowns(clock=clk)
cd2.record_failure("g", Failure(K.BAD_KEY))
cd2.record_failure("g", Failure(K.RATE))
check("a longer cooldown already running isn't shortened", cd2.kind("g") is K.BAD_KEY and cd2.remaining("g") == float("inf"))
cd2.record_failure("h", Failure(K.RATE, 100.0))
cd2.record_failure("h", Failure(K.RATE, 10.0))
check("... nor a rate one by a shorter rate", 90 < cd2.remaining("h") <= 100)
dm = C.Cooldowns(clock=clk)
secs = dm.record_failure("g", Failure(K.DAILY))
check("daily: until the next quota reset", secs is not None and abs(secs - (usage_store.next_reset().timestamp() - clk.t)) < 1.0, str(secs))
check("the Gemini slot follows the same rules", dm.record_failure("gemini", Failure(K.RATE)) == 60.0 and dm.is_cooling("gemini"))

# ============ 6. cooldowns saved in usage.json
path = usage_store._store_path()
clk = Clock(clk.t)
tr = usage_store.UsageTracker()
cd = C.Cooldowns(tr, clock=clk)
cd.record_failure("groq", Failure(K.RATE, 120.0))
cd.record_failure("openrouter", Failure(K.BAD_KEY))
cd.record_failure("gemini", Failure(K.DAILY))
saved = json.loads(path.read_text())["provider_cooldowns"]
check("timed cooldowns are written to usage.json; until-restart ones are not",
      set(saved) == {"groq", "gemini"} and saved["groq"]["kind"] == "rate" and saved["gemini"]["kind"] == "daily", str(saved))
cd_new = C.Cooldowns(usage_store.UsageTracker(), clock=clk)
check("a restart keeps the timed cooldowns and forgets the bad key",
      cd_new.is_cooling("groq") and cd_new.kind("gemini") is K.DAILY and not cd_new.is_cooling("openrouter"))
clk.t += 121
check("an expired saved cooldown is dropped on load, and from the file",
      not C.Cooldowns(usage_store.UsageTracker(), clock=clk).is_cooling("groq")
      and "groq" not in json.loads(path.read_text())["provider_cooldowns"])
cd_new.record_success("gemini")
check("a success clears it from the file too", "gemini" not in json.loads(path.read_text())["provider_cooldowns"])
path.write_text(json.dumps({"day": "2000-01-01", "questions": 3, "daily_limited_models": ["m"]}))
check("an older usage.json without cooldowns still loads", usage_store.UsageTracker().provider_cooldowns() == {}
      and usage_store.UsageTracker().usage.daily_limited_models == [])
path.write_text(json.dumps({"provider_cooldowns": {"groq": {"kind": "rate"}, "x": "junk", "ok": {"kind": "rate", "until": 5}}}))
check("a damaged cooldown entry is ignored, the good one kept", set(usage_store.UsageTracker().provider_cooldowns()) == {"ok"})
path.write_text(json.dumps({"provider_cooldowns": {"zzz": {"kind": "not-a-kind", "until": 9e12}}}))
check("an unknown saved kind is ignored", not C.Cooldowns(usage_store.UsageTracker(), clock=clk).is_cooling("zzz"))
path.write_text(json.dumps({"day": "2000-01-01", "questions": 4, "provider_cooldowns": {"g": {"kind": "daily", "until": 9e12}}}))
tr = usage_store.UsageTracker(); tr.record_question(False)
check("the day roll-over resets the counts but not the cooldowns", tr.usage.questions == 1 and set(tr.provider_cooldowns()) == {"g"})

# ============ 7. logging: name, kind, time only
class Grab(logging.Handler):
    def __init__(self): super().__init__(); self.lines = []
    def emit(self, r): self.lines.append(r.getMessage())
grab = Grab(); lg = logging.getLogger("clicky"); lg.addHandler(grab); lg.setLevel(logging.DEBUG)
secret = "gsk_SECRETKEY1234567890"
cdl = C.Cooldowns(clock=Clock())
cdl.record_failure("groq", E.classify(http_error(429, {"retry-after": "5"}, body=f"bad key {secret} my prompt text")))
cdl.record_failure("groq", E.classify(http_error(401, body=secret)))
cdl.record_failure("groq", Failure(K.TOO_LARGE))
check("the log has the provider, the kind and a time, and no body text or key",
      grab.lines and all(secret not in l and "prompt" not in l for l in grab.lines) and any("groq" in l and "rate" in l for l in grab.lines), str(grab.lines))

print(f"{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)

"""Privacy B3: the gate (plan-privacy §4 step 5) and the shared provider door (llm/door.py).

3.1 the gate types, makers and type-keeping helpers, the D7 pass, the request check and the seal.
No real screen is read, no network, nothing typed."""
import asyncio, copy, json, os, pickle, sys
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from PIL import Image
from clicky.privacy import gate as G
from clicky.llm.gemini import ConversationTurn, GeminiRequest, LabeledImage

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

def raises(fn, exc=Exception):
    try:
        fn()
    except exc:
        return True
    except Exception:
        return False
    return False

CARD = "4111 1111 1111 1111"
IBAN = "GB82 WEST 1234 5698 7654 32"
KEYS = ["AIza" + "A" * 35, "sk-" + "a1" * 12, "sk-ant-" + "b2" * 12, "sk-proj-" + "c3" * 12, "ghp_" + "D" * 36,
        "github_pat_" + "E1" * 20, "tvly-" + "f4" * 12, "AKIA" + "G" * 16, "xoxb-1234567890-abc"]

# ---------- only the gate makes gate types
for kind in (G.UserWords, G.ClearedText, G.FixedText, G.ModelText, G.SearchText, G.CodeText, G.RestoredText,
             G.Prompt, G.SystemPrompt):
    check(f"{kind.__name__}(...) built by hand is refused", raises(lambda: kind("x"), TypeError))
check("ClearedImage built by hand is refused", raises(lambda: G.ClearedImage(b"x", 1, 1), TypeError))
check("ClearedPixels built by hand is refused",
      raises(lambda: G.ClearedPixels(Image.new("RGB", (2, 2)), (0, 0), True), TypeError))

# ---------- D7
u = G.user_words(f"my card {CARD}, iban {IBAN}, how do I reset my password?")
check("D7: a card number in the user's words is [hidden]", CARD not in u and "[hidden]" in u, u)
check("D7: an IBAN in the user's words is [hidden]", IBAN not in u)
check("D7: 'password' in the user's words is left alone", "reset my password" in u)
for k in KEYS:
    w = G.user_words(f"key {k} here")
    check(f"D7: API key shape {k[:6]}… in the user's words is [hidden]", k not in w and w == "key [hidden] here", w)
check("D7: a Luhn-invalid number stays", "4111 1111 1111 1112" in G.user_words("4111 1111 1111 1112"))
check("D7: the word lists never apply to the user's words ('sign in to my bank account')",
      G.user_words("sign in to my bank account") == "sign in to my bank account")
check("D7: an ID number next to 'Passport no.' in the user's words stays (no word lists)",
      "X1234567" in G.user_words("Passport no. X1234567"))
for maker in (G.search_text, G.code_text, G.restored, G.fixed):
    check(f"D7: {maker.__name__} hides a card number", CARD not in maker(f"x {CARD}"))

# ---------- cleared text (screen text)
check("cleared: a list phrase in screen text hides the whole text", G.cleared("Enter your card number") == "[hidden]")
check("cleared: a pattern hides only the match", G.cleared(f"total {CARD} ok") == "total [hidden] ok")
check("cleared: clean text passes unchanged", G.cleared("Inbox (3) - Mail") == "Inbox (3) - Mail")
check("title: a private window's title becomes 'private window'", G.title("My Bank", True) == "private window")
check("title: an empty title counts as private", G.title("  ", False) == "private window")
check("title: a clean title is kept", G.title("notes.txt - Mousepad", False) == "notes.txt - Mousepad")
check("restored text is marked restored", G.restored("draft").restored is True)

# ---------- helpers keep the type; the same change by hand is plain
samples = {"user words": G.user_words("  hello world  "), "cleared": G.cleared("  some box text  "),
           "model": None, "search": G.search_text("  result  "), "code": G.code_text("  done  "),
           "restored": G.restored("  old draft  ")}
serial = G._new_serial()
samples["model"] = G.model_reply("  an answer  ", serial)
for name, value in samples.items():
    kind = type(value)
    check(f"trim keeps {name}", type(G.trim(value)) is kind and G.trim(value) == str(value).strip())
    check(f"strip by hand on {name} is plain", type(value.strip()) is str)
    check(f"cut keeps {name}", type(G.cut(value, 2, 6)) is kind)
    check(f"slicing by hand on {name} is plain", type(value[2:6]) is str)
    check(f"quote keeps {name}", type(G.quote(value)) is kind and G.quote(value) == json.dumps(str(value), ensure_ascii=False))
    check(f"json.dumps by hand on {name} is plain", type(json.dumps(value)) is str)
    check(f"clean_draft keeps {name}", type(G.clean_draft(value)) is kind)
    check(f"an f-string with {name} is plain", type(f"x{value}") is str)
    check(f"+ on {name} is plain", type(value + "x") is str)
long = G.cleared("a" * 400 + "b" * 400)
ht = G.head_tail(long, 600)
check("head_tail keeps the type and cuts to head + ' … ' + tail", type(ht) is G.ClearedText and ht == "a" * 300 + " … " + "b" * 300)
check("head_tail leaves short text alone", G.head_tail(G.cleared("short"), 600) == "short")
j = G.join(", ", [G.cleared("a"), G.cleared("b")])
check("join keeps the type", type(j) is G.ClearedText and j == "a, b")
check("join refuses mixed types", raises(lambda: G.join(", ", [G.cleared("a"), G.user_words("b")]), G.Refused))
check("join refuses plain parts", raises(lambda: G.join(", ", ["a", "b"]), G.Refused))
check("join refuses a separator with letters", raises(lambda: G.join(" and ", [G.cleared("a")]), G.Refused))
d = G.clean_draft(G.model_reply("[POINT:1,2] hi there [NEED_SCREEN]\n", serial))
check("clean_draft removes tags and keeps ModelText", d == "hi there" and type(d) is G.ModelText and G.from_this_session(d))
lab = G.label(G.cleared("Subject"))
check("label: a clean box label is kept as cleared text", type(lab) is G.ClearedText and lab == "Subject")
check("label: a restored box label holding a list phrase is dropped", G.label(G.restored("Card number")) is None)
check("label: a restored clean label is kept", G.label(G.restored("Message")) == "Message")
check("label: plain text is refused", raises(lambda: G.label("Subject"), G.Refused))
r = G.reword(samples["model"], G.model_reply("shorter", serial))
check("reword gives the new model text", type(r) is G.ModelText and r == "shorter")
check("reword refuses plain text", raises(lambda: G.reword(samples["model"], "shorter"), G.Refused))
p = G.prompt(G.fixed("spoken question:\n"), G.user_words("what's this?"))
check("prompt joins gate parts into a Prompt", type(p) is G.Prompt and p == "spoken question:\nwhat's this?")
check("prompt refuses a plain string part", raises(lambda: G.prompt(G.fixed("a"), "b"), G.Refused))
f = G.fill("{n}. {label} text: {text}", n=3, label=G.cleared("To"), text=G.quote(G.cleared("bob")))
check("fill fills places with gate text and numbers", type(f) is G.Prompt and f == '3. To text: "bob"', f)
check("fill refuses a plain string value", raises(lambda: G.fill("{a}", a="x"), G.Refused))
check("fill refuses a missing value", raises(lambda: G.fill("{a}{b}", a=1), G.Refused))
check("fill refuses a format spec", raises(lambda: G.fill("{a!r}", a=G.cleared("x")), G.Refused))
check("fill hides a card number that a value holds", CARD not in G.fill("{a}", a=G.user_words(CARD)))
sp = G.system_prompt(G.fixed("be brief."), G.model_reply(f"summary {CARD}", serial))
check("system_prompt from fixed + model text; a card number in the summary is [hidden]",
      type(sp) is G.SystemPrompt and CARD not in sp and "[hidden]" in sp)
check("system_prompt refuses plain text", raises(lambda: G.system_prompt(G.fixed("a"), "b"), G.Refused))
check("system_prompt refuses user words", raises(lambda: G.system_prompt(G.user_words("a")), G.Refused))
check("a pickled gate text comes back plain", type(pickle.loads(pickle.dumps(samples["cleared"]))) is str)
check("a copied gate text comes back plain", type(copy.copy(samples["cleared"])) is str)

# ---------- ModelText
check("a model reply to a request that never passed is refused", raises(lambda: G.model_reply("x", 10 ** 9), G.Refused))
check("from_this_session: a gate-made reply counts", G.from_this_session(samples["model"]))
check("from_this_session: the same text by hand doesn't", not G.from_this_session(str(samples["model"])))

# ---------- images
img = Image.new("RGB", (400, 300), (10, 200, 30))
px = G.from_mask(img, (100, 50), sendable=True)
c = G.crop(px, (150, 60, 100, 80))
check("crop keeps ClearedPixels with the new origin", type(c) is G.ClearedPixels and c.size == (100, 80) and c.origin == (150, 60))
edge = G.crop(px, (450, 300, 100, 100))
check("crop: outside the look is black", edge.local_copy().getpixel((99, 99)) == (0, 0, 0))
rs = G.resize(px, 200)
check("resize keeps ClearedPixels and fits the long side", type(rs) is G.ClearedPixels and max(rs.size) == 200)
m = G.mark(px, G.RING, x=50, y=50)
check("mark ring keeps ClearedPixels and draws red", type(m) is G.ClearedPixels and m.local_copy().getpixel((59, 50))[0] > 200)
check("mark leaves the original untouched", px.local_copy().getpixel((59, 50)) == (10, 200, 30))
mb = G.mark(px, G.BADGES, marks=[(1, (120, 70, 40, 20))], origin=(100, 50))
check("mark badges keeps ClearedPixels", type(mb) is G.ClearedPixels)
check("an unknown mark is refused", raises(lambda: G.mark(px, "paste"), G.Refused))
e = G.encode(px, 75, long_side=200)
check("encode gives a ClearedImage (JPEG), shrunk", type(e) is G.ClearedImage and e[:2] == b"\xff\xd8" and max(e.width, e.height) == 200)
check("slicing a ClearedImage by hand gives plain bytes", type(e[:]) is bytes and type(e + b"") is bytes)
check("encode: a look whose OCR didn't pass gives nothing (N2)", G.encode(G.from_mask(img, (0, 0), sendable=False)) is None)
check("crop / resize / encode refuse a plain PIL image", all(raises(lambda f=f: f(img), G.Refused)
      for f in (lambda i: G.crop(i, (0, 0, 1, 1)), lambda i: G.resize(i, 10), G.encode, lambda i: G.mark(i, G.RING, x=1, y=1))))

# ---------- the request check
SP = G.plain_system_prompt("you are clicky.")
good = GeminiRequest(user_prompt=G.prompt(G.fixed("q: "), G.user_words(f"card {CARD}")),
                     images=[LabeledImage(e, G.fixed("screen1"))],
                     history=[ConversationTurn(G.user_words("hi"), samples["model"])],
                     search_context=G.search_text(f"<search_results>{IBAN}</search_results>"))
checked, system = G.check_request(good, SP)
check("check_request accepts a request of gate types only", type(checked) is GeminiRequest and system == SP)
check("check_request: the checked copy has no card number or IBAN", CARD not in checked.user_prompt and IBAN not in checked.search_context)
def bad(**kw):
    fields = dict(user_prompt=G.user_words("q"))
    fields.update(kw)
    return GeminiRequest(**fields)
cases = {
    "a plain-string prompt": (bad(user_prompt="q"), SP),
    "a plain-string system prompt": (bad(), "you are clicky."),
    "fixed text as system prompt": (bad(), G.fixed("x")),
    "a raw LabeledImage (plain bytes)": (bad(images=[LabeledImage(b"\xff\xd8raw", G.fixed("screen1"))]), SP),
    "a plain-string image label": (bad(images=[LabeledImage(e, "screen1")]), SP),
    "a plain-string history question": (bad(history=[ConversationTurn("hi", samples["model"])]), SP),
    "a plain-string history answer": (bad(history=[ConversationTurn(G.user_words("hi"), "an answer")]), SP),
    "a history answer that is user words": (bad(history=[ConversationTurn(G.user_words("hi"), G.user_words("x"))]), SP),
    "a plain-string search context": (bad(search_context="<search_results>x</search_results>"), SP),
    "a search context of user words": (bad(search_context=G.user_words("x")), SP),
}
for name, (req, sp_) in cases.items():
    check(f"check_request refuses {name}", raises(lambda: G.check_request(req, sp_), G.Refused))
check("check_request refuses something that isn't a request", raises(lambda: G.check_request({"user_prompt": "x"}, SP), G.Refused))
G.forget_session()
check("after forget_session an earlier reply in history is refused",
      raises(lambda: G.check_request(bad(history=[ConversationTurn(G.user_words("hi"), samples["model"])]), SP), G.Refused))

# ---------- seal
req = bad()
c2, s2 = G.check_request(req, SP)
check("a checked request isn't sealed until the door seals it", not G.is_sealed(c2))
n = G.seal(c2, s2)
check("sealed: is_sealed with its own system prompt", G.is_sealed(c2, s2))
check("sealed: a different system prompt object doesn't match", not G.is_sealed(c2, G.plain_system_prompt("you are clicky.")))
check("sealed: a copy of the sealed request isn't sealed", not G.is_sealed(copy.copy(c2)))
check("sealed: the original (unchecked) request isn't sealed", not G.is_sealed(req))
check("the seal's serial lets the reply become model text", G.from_this_session(G.model_reply("ok", n)))
q = G.check_query(G.user_words(f"weather {CARD}"))
check("check_query: user words pass with the card hidden", CARD not in q)
check("check_query refuses a plain string", raises(lambda: G.check_query("weather"), G.Refused))
check("check_query refuses cleared screen text", raises(lambda: G.check_query(G.cleared("weather")), G.Refused))

# =================================================================================================
# 3.2 the shared provider door
from clicky.llm import door as D, gemini as GM, web_search as WS, model_router as R
from google.genai import types

class Provider:
    """A fake provider: records what it was handed and whether the door had sealed it."""
    CHECKS_SEAL = True  # stands in for GeminiClient (R2: the door calls only declared providers)
    def __init__(self, reply="an answer"):
        self.got, self.reply = [], reply
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        self.got.append((request, system_prompt, G.is_sealed(request, system_prompt)))
        return self.reply
    async def stream_response(self, request, system_prompt, model, thinking_level):
        self.got.append((request, system_prompt, G.is_sealed(request, system_prompt)))
        yield GM.GeminiReply(text="Hello")
        yield GM.GeminiReply(text="Hello there", finish_reason=types.FinishReason.STOP)
    async def warm_up(self, model):
        self.got.append(("warm", model)); return True
    async def aclose(self): pass
class Search:
    CHECKS_SEAL = True  # stands in for WebSearch (R2)
    def __init__(self): self.got = []
    async def search(self, query):
        self.got.append((query, G.is_sealed(query)))
        return WS.SearchOutcome(query, [WS.SearchResult(f"Title {IBAN}", "https://example.com/x", f"snippet {CARD}")], 2)

def run(coro): return asyncio.get_event_loop().run_until_complete(coro) if False else asyncio.run(coro)
prov, srch = Provider(), Search()
door = D.Door(lambda: prov, lambda: srch)
img_px = G.from_mask(Image.new("RGB", (64, 48), (5, 5, 5)), (0, 0), True)
gate_req = lambda: GeminiRequest(user_prompt=G.prompt(G.fixed("q: "), G.user_words(f"my key {KEYS[0]}")),
                                 images=[LabeledImage(G.encode(img_px), G.fixed("screen1"))])
SPD = G.plain_system_prompt("you are clicky.")
out = run(door.generate_text(gate_req(), SPD, "fast-m", "low"))
sent, sent_sp, sealed = prov.got[-1]
check("door: a gate-typed request reaches the provider sealed (with its system prompt)", sealed)
check("door: the provider got a checked copy with the API key hidden", KEYS[0] not in sent.user_prompt and "[hidden]" in sent.user_prompt)
check("door: the reply comes back as model text from this session", type(out) is G.ModelText and G.from_this_session(out))
check("door: the reply is kept as written (D7 runs on the way out, not in)", out == "an answer")

n = len(prov.got)
for name, req, sp_ in [("a plain-string prompt", GeminiRequest(user_prompt="q"), SPD),
                       ("a plain-string system prompt", gate_req(), "sys"),
                       ("a raw LabeledImage", GeminiRequest(user_prompt=G.user_words("q"), images=[LabeledImage(b"\xff\xd8", G.fixed("s"))]), SPD),
                       ("a plain-string history", GeminiRequest(user_prompt=G.user_words("q"), history=[ConversationTurn("a", "b")]), SPD),
                       ("a hand-built history answer", GeminiRequest(user_prompt=G.user_words("q"), history=[ConversationTurn(G.user_words("a"), str(out))]), SPD),
                       ("a plain-string search context", GeminiRequest(user_prompt=G.user_words("q"), search_context="ctx"), SPD)]:
    check(f"door (strict): refuses {name}; nothing sent", raises(lambda: run(door.generate_text(req, sp_, "m", "low")), G.Refused) and len(prov.got) == n)
check("door (strict): a reply from an earlier gated request is accepted back in history",
      run(door.generate_text(GeminiRequest(user_prompt=G.user_words("q"), history=[ConversationTurn(G.user_words("a"), out)]), SPD, "m", "low")) == "an answer"
      and prov.got[-1][2])
check("door (strict): a plain search query is refused; nothing sent", raises(lambda: run(door.search("weather")), G.Refused) and not srch.got)

# the router streams through the door
class Limits:
    def is_daily_limited(self, m): return False
    def mark_daily_limited(self, m): pass
router = R.ModelRouter(client=door, fast=R.ModelChoice("fast", "fast-m", "low", 2.0), strong=R.ModelChoice("strong", "strong-m", "high", 2.0),
                       strong_on_request_timeout_s=2.0, limits=Limits(), rounds=1, round_pause_s=0.0, retry_wait_s=0.0)
door_r = D.Door(lambda: prov, lambda: srch, lambda: router)
ans = run(door_r.answer(gate_req(), SPD, on_text=lambda t: None, on_status=lambda s: None))
check("door.answer: the router's stream reached the provider sealed", prov.got[-1][2])
check("door.answer: the routed reply text is model text from this session", type(ans.reply.text) is G.ModelText and G.from_this_session(ans.reply.text) and ans.reply.text == "Hello there")
check("door.answer (strict): a plain prompt is refused before the router runs",
      raises(lambda: run(door_r.answer(GeminiRequest(user_prompt="q"), SPD, on_text=lambda t: None, on_status=lambda s: None)), G.Refused))
n = len(prov.got)
check("door.stream_response (strict): an unsealed plain request handed straight to it is refused",
      raises(lambda: run(router.answer(GeminiRequest(user_prompt="q"), SPD, lambda t: None, lambda s: None))) and len(prov.got) == n)

# search
o = run(door.search(G.user_words(f"weather {CARD}")))
q, q_sealed = srch.got[-1]
check("door.search: the query reaches Tavily sealed, with the card number hidden", q_sealed and CARD not in q)
check("door.search: results come back as search text", all(type(v) is G.SearchText for r in o.results for v in (r.title, r.url, r.content)))
check("door.search (D8): a planted IBAN in a result title and a card number in a snippet are [hidden]",
      IBAN not in o.results[0].title and CARD not in o.results[0].content and "[hidden]" in o.results[0].content)
check("door.warm_up: passes the model name only", run(door.warm_up("fast-m")) and prov.got[-1] == ("warm", "fast-m"))

# the providers refuse unsealed requests (strict, as from 3.8)
gc = GM.GeminiClient(api_key="fake")
seen = {}
async def fake_gc(**kw):
    seen.update(kw)
    return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=[types.Part(text="ok")]),
                                                                     finish_reason=types.FinishReason.STOP)])
gc._client.aio.models.generate_content = fake_gc
check("gemini client: an unsealed request is refused, nothing built or sent",
      raises(lambda: run(gc.generate_text(GeminiRequest(user_prompt=G.user_words("q")), SPD, "m", "low")), GM.UnsealedRequest) and not seen)
check("gemini client: _build_contents refuses an unsealed request", raises(lambda: GM._build_contents(GeminiRequest(user_prompt="q")), GM.UnsealedRequest))
dg = D.Door(lambda: gc)
check("gemini client: a door-sealed request is built and sent", run(dg.generate_text(GeminiRequest(user_prompt=G.user_words("q")), SPD, "m", "low")) == "ok" and seen)
ws = WS.WebSearch(api_key="tvly-fake"); tav = []
async def tav_ok(query, **kw):
    tav.append(query); return {"results": [], "usage": {"credits": 2}}
ws._client.search = tav_ok
check("tavily client: an unsealed query is refused, nothing sent", raises(lambda: run(ws.search("weather")), WS.UnsealedQuery) and not tav)
check("tavily client: a door-sealed query is sent", run(D.Door(lambda: None, lambda: ws).search(G.user_words("weather"))).ok and tav == ["weather"])

# =================================================================================================
# 3.3 the four missed callers, the system prompt, search results, Code mode's text, restored drafts
# (the door strict: anything that isn't gate text is refused)
from clicky.llm import memory as MEM, spoken as SPK, length as LEN, search_query as SQ
from clicky.writing import my_name as NAME, browsers as BR
class Rec(Provider):
    """Records the sealed requests and answers with `reply`."""
last_prompt = lambda p: str(p.got[-1][0].user_prompt)
p3 = Rec("summary text")
d3 = D.Door(lambda: p3)
ans = lambda t: run(D.Door(lambda: Provider(t)).generate_text(GeminiRequest(user_prompt=G.user_words("q")), SPD, "m", "low"))

# memory summaries
async def mem(turns):
    m = MEM.ChatMemory(lambda req, sp: d3.generate_text(req, sp, "m", "low"), keep_full=1)
    for q, a in turns: m.add(q, a)
    await m.wait_idle(); return m
n = len(p3.got)
m = run(mem([(G.user_words(f"pay with {CARD}"), ans("ok")), (G.user_words("next"), ans("sure"))]))
check("memory: the summary request went through the door sealed", len(p3.got) == n + 1 and p3.got[-1][2])
check("memory: a planted card number in an earlier user turn is [hidden]", CARD not in last_prompt(p3) and "[hidden]" in last_prompt(p3))
check("memory: the summary comes back as model text", type(m.summary) is G.ModelText and G.from_this_session(m.summary))
n = len(p3.got)
m = run(mem([(G.user_words("q1"), "a hand-built answer"), (G.user_words("q2"), ans("ok"))]))
check("memory: a history turn whose answer isn't gate-made model text is refused (no request)", len(p3.got) == n and m.summary == "")
sp_part = MEM.summary_for_system_prompt(ans(f"user card {CARD}"))
check("system prompt: the memory summary goes in as gate text; a planted card number in it is [hidden]",
      isinstance(sp_part, G.GateText) and CARD not in G.system_prompt(G.fixed("x"), sp_part))
check("system prompt: a summary that isn't model text is left out", MEM.summary_for_system_prompt("plain summary") == "")

# spoken summaries
long_answer = " ".join(f"Sentence {i} here." for i in range(60)) + f" key {KEYS[0]}"
n = len(p3.got)
run(SPK.fit_for_speech(long_answer, "vision", SPK.gemini_summarizer(d3, "m")))
check("spoken: text that isn't a gate-made answer is refused (no request)", len(p3.got) == n)
run(SPK.fit_for_speech(ans(long_answer), "vision", SPK.gemini_summarizer(d3, "m")))
check("spoken: an answer's summary request went through the door sealed", len(p3.got) == n + 1 and p3.got[-1][2])
check("spoken: an API key inside the answer is [hidden]", KEYS[0] not in last_prompt(p3) and "[hidden]" in last_prompt(p3))
run(SPK.fit_for_speech(G.code_text(long_answer), "code", SPK.gemini_summarizer(d3, "m")))
check("D8: Code mode's closing text goes as CodeText; a planted API key is [hidden]", p3.got[-1][2] and KEYS[0] not in last_prompt(p3))

# length judge
class L:
    def is_daily_limited(self, m): return False
    def mark_daily_limited(self, m): pass
p_len = Rec("1: instruction")
dec = run(LEN.decide_length(G.user_words(f"explain this in detail, my iban is {IBAN} and my password"), "vision", D.Door(lambda: p_len), "f", "s", L()))
check("length judge: the request went through the door sealed", p_len.got and p_len.got[-1][2])
check("length judge: a spoken IBAN is [hidden]", IBAN not in last_prompt(p_len) and "[hidden]" in last_prompt(p_len))
check("length judge: 'password' in the transcript is left alone", "my password" in last_prompt(p_len))
check("length judge: still decides from the reply", dec.decided_by == "fast")

# name reply
p_name = Rec('{"kind": "name", "name": "Sam"}')
hist = [ConversationTurn(G.user_words("hi"), ans("hello"))]
nr = run(NAME.read_name_reply(G.user_words(f"I'm Sam, card {CARD}"), hist, D.Door(lambda: p_name), "f", "s", L()))
check("name reply: the request went through the door sealed, history as model text", p_name.got[-1][2] and nr.kind == NAME.NAME)
check("name reply: a planted card number is [hidden]", CARD not in last_prompt(p_name))
bad_nr = run(NAME.read_name_reply(G.user_words("Sam"), [ConversationTurn(G.user_words("hi"), "hello")], D.Door(lambda: p_name), "f", "s", L()))
check("name reply: a hand-built history answer is refused (nothing sent, reply unknown)",
      len(p_name.got) == 1 and bad_nr.kind == NAME.UNKNOWN)

# search query
p_q = Rec('"best pizza nyc".')
q, by_model = run(SQ.write_search_query(D.Door(lambda: p_q), "f", G.user_words(f"best pizza, card {CARD}"), []))
check("search query: the request went through the door sealed; the card number hidden", p_q.got[-1][2] and CARD not in last_prompt(p_q))
check("search query: the tidied query keeps the model-text type", by_model and q == 'best pizza nyc"' and type(q) is G.ModelText)
srch2 = Search()
run(D.Door(lambda: None, lambda: srch2).search(q))
check("search query: the model-written query passes the door to Tavily", srch2.got and srch2.got[-1][1])

# search results
o2 = run(D.Door(lambda: None, lambda: Search()).search(G.user_words("weather")))
ctx = WS.format_for_model(o2)
check("D8: Tavily results reach Gemini only as gate text (SearchText inside the framing)", type(ctx) is G.Prompt and IBAN not in ctx and CARD not in ctx)
check("D8: the search context passes the strict door",
      run(d3.generate_text(GeminiRequest(user_prompt=G.user_words("q"), search_context=ctx), SPD, "m", "low")) == "summary text")

# browser check
p_b = Rec('{"browser": true}')
bc = BR.BrowserCheck(lambda: D.Door(lambda: p_b), "f", L())
check("browser check: a private title is never asked", run(bc("weirdbrowser", "Sign in - My Bank")) is False and not p_b.got)
check("browser check: an empty title is never asked", run(bc("weirdbrowser2", "")) is False and not p_b.got)
check("browser check: a clean title is asked through the door, sealed", run(bc("weirdbrowser3", "Start page")) is True and p_b.got[-1][2])
check("browser check: the title went as cleared text", "Start page" in last_prompt(p_b))

# =================================================================================================
# 3.6 Write: cleared prompts, the working window's check (N4, D2, D5), service notes, click-wait match
from clicky.writing import fields as F, fill as FL
from clicky.writing.target import WritingTarget
from clicky.privacy import capture as PC, check as PK
from clicky.acting import windows as WN
from clicky.screen.monitors import MonitorInfo
box = lambda label, text="", role="entry": F.Field("0:1", role, label, "", False, True, 20, 100, 600, 30, True, text, len(text))
SIGNIN = WritingTarget(61, 6161, "Firefox", "Sign in - My Bank", 0, 0, 1200, 800)
NOTES_T = WritingTarget(51, 5151, "Mousepad", "notes.txt - Mousepad", 0, 0, 1200, 800)
pr = str(F._prompt(G.model_reply("the draft", G._new_serial()), G.user_words(f"fill it, card {CARD}"), SIGNIN,
                   [box("Card number", f"{CARD}"), box("Notes", f"ref {IBAN} thanks"), box("Comment", "Enter your password here")], []))
check("Write prompt: a private window's title never appears (only 'private window')", "My Bank" not in pr and "private window" in pr)
check("Write prompt: a box label holding a list phrase is hidden", "Card number" not in pr)
check("Write prompt: a card number in box text is [hidden]", CARD not in pr)
check("Write prompt: an IBAN in box text is [hidden]; the rest of the box text stays", IBAN not in pr and "thanks" in pr)
check("Write prompt: box text holding a list phrase is hidden whole", "Enter your password" not in pr)
check("Write prompt: a card number in the user's own words is [hidden]", pr.count("[hidden]") >= 3)
check("Write prompt: the whole prompt is gate text", isinstance(F._prompt("d", G.user_words("r"), NOTES_T, [box("Notes")], []), G.Prompt))
check("service notes: a private title gives no note", F.service_note("Firefox", F.window_title("Sign in - My Bank")) is None)
check("service notes: the note comes from the cleaned title", F.service_note("Firefox", F.window_title("Inbox (3) - you@example.com - Gmail")) is not None)
pm = Rec('{"piece": 1}')
pieces = [F.Step(G.model_reply("Hello", G._new_serial()), G.model_reply("subject", G._new_serial())),
          F.Step(G.model_reply("Body text", G._new_serial()), G.model_reply("message", G._new_serial()))]
res = run(F.match_piece(pieces, box("Card number", f"pay {CARD} Enter your password"), SIGNIN, D.Door(lambda: pm), "f", L(), []))
mp = last_prompt(pm)
check("click-wait match: the request went through the door sealed", pm.got and pm.got[-1][2] and res[0] == 0)
check("click-wait match: no private title, card number or list-phrase label in its request",
      "My Bank" not in mp and CARD not in mp and "Card number" not in mp and "password" not in mp)
check("click-wait match: the pieces still to type are in it (model text)", "Hello" in mp and "Body text" in mp)
plan = G.model_reply('{"status": "go", "why": "", "steps": [{"box": 1, "do": "type", "what": "message", "main": true, "text": "Hi {MY_NAME}\\n"}]}', G._new_serial())
rr = F.read_reply(plan, [box("Notes")], [])
check("plan reply: a piece read from a gated answer stays model text", type(rr.steps[0].text) is G.ModelText and rr.steps[0].text == "Hi {MY_NAME}")
from clicky.writing import my_name as MN
filled = MN.fill_name(rr.steps[0].text, "Sam")
check("name fill: the user's name inside a model-text piece gives a Prompt holding both kinds (B3R R2: fill_slot keeps both)",
      type(filled) is G.Prompt and filled == "Hi Sam" and G._kinds_of(filled) == {"model text", "user words"}, (type(filled), G._kinds_of(filled)))
shown = FL.shown_text([F.Step(G.model_reply("Hi", G._new_serial()), G.model_reply("subject", G._new_serial())),
                       F.Step(G.model_reply("Body", G._new_serial()), G.model_reply("message", G._new_serial()), main=True)])
check("shown text of a gated plan is a gate Prompt, accepted back as a history answer", type(shown) is G.Prompt and shown == "Subject: Hi\n\nBody"
      and run(d3.generate_text(GeminiRequest(user_prompt=G.user_words("q"), history=[ConversationTurn(G.user_words("q0"), shown)]), SPD, "m", "low")))

# the working window's own check (check_target) on fake X
NORMALT = (PK.NORMAL_TYPE,)
def xt(fid, title, pid=6161):
    return WN.XWindow(fid, fid + 1, viewable=True, x=0, y=0, width=1200, height=800, depth=24, extents=(0, 0, 0, 0),
                      pid=pid, app_class="App", title=title, workspace=0, types=NORMALT)
def srcs(tree, helper=None):
    return PC.Sources(monitors=lambda: [MonitorInfo(1, 0, 0, 1920, 1080)], open_display=lambda: None, tree=lambda d: tree,
                      owner=lambda d: None, active=lambda: None, helper=lambda pid: asyncio.sleep(0, result=helper),
                      grab=lambda x, y, w, h: Image.new("RGB", (w, h), (9, 9, 9)))
def ocr_fail(image, look):
    return PC.OcrResult(False, "test: the OCR check failed")
PC.OCR_CHECK = ocr_fail
priv = run(PC.check_target(61, 6161, srcs((xt(60, "Sign in - My Bank"),))))
check("target check: a private title → private, with its category", priv.private and priv.category and not priv.may_type)
check("target check: a window that can't be found → private (fail closed)", run(PC.check_target(99, 1, srcs((xt(60, "Notes"),)))).private)
unread = run(PC.check_target(61, 6161, srcs((xt(60, "Notes"),))))
check("target check: inside not read, OCR failing → may not type (D2)", unread.verdict == PK.INSIDE_UNREAD and not unread.sendable and not unread.may_type)
helper_ok = {"ok": True, "complete": True, "pid": 6161, "window": "Notes", "frame": [0, 0, 1200, 800], "elements": [], "address": ""}
conf = run(PC.check_target(61, 6161, srcs((xt(60, "Notes"),), helper_ok)))
check("target check: confirmed through accessibility, OCR failing → may type, no screenshot (D5)",
      conf.verdict == PK.CLEAR and conf.may_type and not conf.sendable)
PC.OCR_CHECK = lambda image, look: PC.OcrResult(True)
check("target check: inside not read but OCR clean → may type (N6)", run(PC.check_target(61, 6161, srcs((xt(60, "Notes"),)))).may_type)
PC.OCR_CHECK = ocr_fail
check("refusal wording: private names the category only", FL.refusal_line(priv) == FL.PRIVATE_LINE.format(category=priv.category)
      and "My Bank" not in FL.refusal_line(priv))
check("refusal wording: not checked (D2)", FL.refusal_line(unread) == FL.NOT_CHECKED_LINE and FL.refusal_line(conf) is None)

# through Clicky (the fake Write harness): N4, D2, D5
import harness_bg as HB
from clicky import state as ST
hns = HB.ns
def target_is(verdict, category="", sendable=False):
    async def fake(wid, pid, sources=None): return PC.TargetCheck(verdict, category, sendable)
    ST.check_target = fake
def bubble(): return HB.ov._bubble._text.toPlainText() if hasattr(HB.ov._bubble, "_text") else ""
NOTE_T = hns["NOTES"]
target_is(PK.PRIVATE, "banking")
gem = hns["Gem"](**{hns["FAST"]: [hns["TEXT_PLAN"]]})
typed = hns["write"](gem)
line = HB.sm._explanation
check("N4: a private target → nothing typed, nothing asked", typed == [] and gem.calls == [])
check("N4: the line names the category only", "looks private (banking)" in line and "notes.txt" not in line, line)
check("N4: the draft is on the clipboard", hns["clip"] and hns["DRAFT"] in hns["clip"][-1])
check("N4: no title in the log", not any("notes.txt" in r for r in hns["RECORDS"]))
target_is(PK.INSIDE_UNREAD, "", False)
gem = hns["Gem"](**{hns["FAST"]: [hns["TEXT_PLAN"]]})
HB.sm._typer = None
typed = hns["write"](gem)
check("D2: OCR failing, inside not read → zero keys and no paste, nothing asked", typed == [] and gem.calls == [])
check("D2: the note says Clicky couldn't check it; the draft is on the clipboard",
      FL.NOT_CHECKED_LINE in HB.sm._explanation and hns["DRAFT"] in hns["clip"][-1])
target_is(PK.INSIDE_UNREAD, "", True)
gem = hns["Gem"](**{hns["FAST"]: [hns["TEXT_PLAN"]]})
check("N6: inside not read but OCR clean → works as today (typed)", len(hns["write"](gem)) == 1)
target_is(PK.CLEAR, "", False)
gem = hns["Gem"](**{hns["FAST"]: [hns["TEXT_PLAN"]]})
hns["regions"].clear()
typed = hns["write"](gem)
check("D5: confirmed box, OCR failing → the text-only answer naming a listed box is typed", len(typed) == 1, typed)
check("D5: ...and no image left (no screenshot taken, every request text only)",
      hns["regions"] == [] and gem.calls and all(c["images"] == 0 for c in gem.calls))
unsure = json.dumps(dict(status="unsure", why="", steps=[{"do": "type", "what": "message", "text": "x"}]))
gem = hns["Gem"](**{hns["FAST"]: [unsure]})
typed = hns["write"](gem)
check("D5: 'unsure' → not typed, the draft on the clipboard with the note",
      typed == [] and hns["DRAFT"] in hns["clip"][-1] and F.NO_SCREEN_WHY in HB.sm._explanation, HB.sm._explanation)
need = json.dumps(dict(status="need_screen", why=""))
gem = hns["Gem"](**{hns["FAST"]: [need]})
check("D5: 'needs the screen' → not typed", hns["write"](gem) == [] and all(c["images"] == 0 for c in gem.calls))
import gate_fakes; gate_fakes.install(ST)

# =================================================================================================
# 3.7 Close-up timing (S52): the fresh look first (its own limit), CLOSEUP_LIMIT_S around Gemini only
import time as _t
from clicky.acting import closeup as CU, guard as GD
class SlowClient:
    CHECKS_SEAL = True  # B3R R2: stands in for a provider that checks the door's seal
    def __init__(self, delay, reply): self.delay, self.reply, self.calls = delay, reply, 0
    async def generate_text(self, request, system_prompt, model, thinking_level="low", max_output_tokens=256):
        self.calls += 1; await asyncio.sleep(self.delay); return self.reply
LOOK_S = [0.0]; SHOTS = []
def slow_closeup(box, spot):
    SHOTS.append(box); _t.sleep(LOOK_S[0])
    return None if LOOK_S[0] < 0 else G.encode(G.from_mask(Image.new("RGB", (box[2], box[3]), (20, 20, 20)), (0, 0), True), 85)
real_cc, real_mon, real_client, real_atspi = ST.cleared_closeup, ST.enumerate_monitors, HB.sm._client, F.atspi
ST.cleared_closeup, ST.enumerate_monitors = slow_closeup, lambda: [MonitorInfo(1, 0, 0, 1920, 1080)]
async def nothing_at(*a): return {"ok": True, "found": False}
F.atspi = nothing_at
SPOT_T = WritingTarget(61, 6161, "Mousepad", "notes.txt - Mousepad", 0, 0, 1200, 800)
def spot(look_s, gem_s, reply='{"text_box": true}'):
    LOOK_S[0] = look_s; c = SlowClient(gem_s, reply); HB.sm._client = lambda: c
    t0 = _t.monotonic(); why = run(F.spot_check(SPOT_T, (300, 300), HB.sm._closeup_says_text_box))
    return why, _t.monotonic() - t0, c
check("close-up timing: the 2 s limit is unchanged", GD.CLOSEUP_LIMIT_S == 2.0 and CU.LOOK_WAIT_S > PC.LOOK_LIMIT_S)
why, took, c = spot(3.0, 1.0)
check("S52 text box: a 3 s look then a 1 s answer → allowed (the look isn't counted)", why is None and c.calls == 1 and took >= 3.9, (why, took))
why, took, c = spot(0.5, 2.5)
check("S52 text box: a 0.5 s look then a 2.5 s answer → no click, cut 2 s after the look", why is not None and "in time" in why and 2.4 <= took < 3.0, (why, took))
why, took, c = spot(-1, 0.0)
check("close-up: no image may leave → no click, Gemini never asked", why is not None and c.calls == 0, why)
SAFE_B = '{"kind": "button", "label": "New message", "safe": true}'
def button(look_s, gem_s):
    LOOK_S[0] = look_s; c = SlowClient(gem_s, SAFE_B); HB.sm._client = lambda: c
    try: return run(CU.ask_in_time(HB.sm._closeup_look_at_button, (300, 300), GD.CLOSEUP_LIMIT_S))
    except asyncio.TimeoutError: return "timed out"
check("S52 button: a 3 s look then a 1 s answer → read", button(3.0, 1.0) == {"kind": "button", "label": "New message", "safe": True})
check("S52 button: a 0.5 s look then a 2.5 s answer → timed out (no click)", button(0.5, 2.5) == "timed out")
check("close-up: each question took its own fresh look", len(SHOTS) == 5, len(SHOTS))
import inspect
from clicky.acting import actor as AC
check("both callers time the close-up with ask_in_time (no wait_for around the look)",
      "ask_in_time(self._button_look" in inspect.getsource(AC.Actor.click_point) and "ask_in_time(closeup" in inspect.getsource(F.spot_check)
      and "asyncio.wait_for" not in inspect.getsource(AC.Actor.click_point) and "asyncio.wait_for" not in inspect.getsource(F.spot_check))
ST.cleared_closeup, ST.enumerate_monitors, HB.sm._client, F.atspi = real_cc, real_mon, real_client, real_atspi

# =================================================================================================
# 3.8 Strict gate: the lenient paths are gone; no bypass (static scan); a leak test on what leaves the door
import ast, pathlib
from clicky.llm import gemini as GM2, web_search as WS2
ROOT = pathlib.Path(sys.argv[1]) / "clicky"
check("strict: the door has no lenient path left, the providers no unsealed path",
      not hasattr(D, "_LENIENT") and not hasattr(GM2, "_ACCEPT_UNSEALED") and not hasattr(WS2, "_ACCEPT_UNSEALED")
      and "let through" not in open(D.__file__).read())
# B3R R6: the no-bypass scan walks every name and attribute reference in clicky/ (bypass_scan.py); the
# approved sites live in bypass_sites.toml. A new site fails here until it is added there on purpose.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bypass_scan as BS
SCAN = BS.scan(ROOT)
def scan_check(key, name):
    got, ok = SCAN[key], BS.approved(key)
    check(name, got == ok, sorted(got ^ ok))
scan_check("names", "no bypass: every reference to a sensitive name (makers, seal, _KEY, _same, _image, sendable, local_copy, "
           "provider classes and methods) is at an approved site, aliases and bound methods included")
scan_check("templates", "fixed text: every non-literal template is on the approved list, however the gate is imported")
scan_check("dynamic", "no bypass: no getattr / setattr / __dict__ / vars / __import__ on a sensitive or computed name outside the gate")
scan_check("spawn", "no bypass: every process start in clicky/ is on the list with its program")
scan_check("forbidden", "no bypass: no curl, wget, nc or python -c in any process start")
scan_check("network", "no bypass: sockets, ssl, HTTP and provider SDKs are imported or opened only by the providers")
scan_check("pixels", "no bypass: pixels are read only in clicky/privacy/ and screen/capture.py raw_grab (one named exception)")
scan_check("requests", "no bypass: every model request object (GeminiRequest) is built only at the approved sites")
seals_ = {(r, f) for r, f, w in SCAN["names"] if w.endswith(".seal") or w.endswith("import seal")}
check("only the door seals", {r for r, _ in seals_} == {"clicky/llm/door.py"}, sorted(seals_))
check("R6: own_pixels lives in privacy/pixels.py; acting/windows.py reads no pixels",
      not hasattr(__import__("clicky.acting.windows", fromlist=["x"]), "own_pixels")
      and hasattr(__import__("clicky.privacy.pixels", fromlist=["x"]), "own_pixels"))
check("R6: the scan has no receiver filter left (no 're' / '_' prefix skip)",
      'startswith(("_", "re"))' not in open(BS.__file__).read())
check("R6: the gate docstring says the scan finds every template call however the gate is imported",
      "however the gate is" in G.__doc__ and "imported or renamed" in G.__doc__)

# planted bypasses: each small fake module is scanned and must be caught
FAKE = "clicky/fake/planted.py"
PLANTED = {
    "an alias import of a maker": ("names", "from ..privacy.gate import user_words as uw\nx = uw(text)\n"),
    "an aliased gate module calling a maker": ("names", "from ..privacy import gate as g\nx = g.restored(text)\n"),
    "a getattr call on a maker": ("dynamic", "from ..privacy import gate\nf = getattr(gate, 'user_words')\n"),
    "a getattr with a computed name": ("dynamic", "from ..privacy import gate\nf = getattr(gate, name)\n"),
    "a bound-method call": ("names", "def go(client, r):\n    gen = client.generate_text\n    return gen(r)\n"),
    "a provider call on a receiver starting with 're'": ("names", "async def go(request):\n    await request.generate_text(1)\n"),
    "a provider call on a receiver starting with '_'": ("names", "async def go(_c):\n    await _c.answer(1)\n"),
    "an _image edit": ("names", "def go(px, img):\n    px._image = img\n"),
    "setting sendable": ("names", "def go(px):\n    px.sendable = True\n"),
    "object.__setattr__ on a look": ("dynamic", "def go(px):\n    object.__setattr__(px, 'x', 1)\n"),
    "a __dict__ edit": ("dynamic", "def go(px):\n    px.__dict__['y'] = 1\n"),
    "the gate key": ("names", "from ..privacy import gate\nk = gate._KEY\n"),
    "a curl subprocess": ("forbidden", "import subprocess\ndef go(u):\n    subprocess.run(['curl', '-s', u])\n"),
    "a curl through the typer wrapper": ("forbidden", "from ..writing.typer import _run\nasync def go(u):\n    await _run('curl', u)\n"),
    "python -c": ("forbidden", "import asyncio, sys\nasync def go():\n    await asyncio.create_subprocess_exec(sys.executable, '-c', 'x')\n"),
    "a new subprocess (any program)": ("spawn", "from subprocess import Popen as P\ndef go():\n    P(['ls'])\n"),
    "open_connection": ("network", "import asyncio\nasync def go():\n    await asyncio.open_connection('h', 443)\n"),
    "a socket import": ("network", "import socket\n"),
    "an http library import": ("network", "from urllib import request\n"),
    "a get_image call": ("pixels", "def go(px):\n    return px.get_image(0, 0, 1, 1, 2, 0)\n"),
    "an own_pixels import outside privacy/": ("pixels", "from ..privacy.pixels import own_pixels\n"),
    "a raw_grab call outside privacy/": ("pixels", "from ..screen import capture\nimg = capture.raw_grab(0, 0, 1, 1)\n"),
    "a template from a renamed gate import": ("templates", "from ..privacy import gate as g\np = g.fixed(text)\n"),
    "a template from an aliased maker": ("templates", "from ..privacy.gate import fixed as f\np = f(text)\n"),
    "a template used as a value": ("templates", "from ..privacy import gate\nm = map(gate.fixed, texts)\n"),
    "a star import": ("dynamic", "from ..privacy.gate import *\n"),
    # B3R R9
    "R9 a ClearedImage made around the key (bytes.__new__)": ("dynamic", "from ..privacy import gate\ndef go(raw):\n    return bytes.__new__(gate.ClearedImage, raw)\n"),
    "R9 gate text made around the key (str.__new__)": ("dynamic", "from ..privacy import gate\ndef go(t):\n    return str.__new__(gate.UserWords, t)\n"),
    "R9 a __class__ change": ("dynamic", "from ..privacy import gate\ndef go(t):\n    t.__class__ = gate.FixedText\n"),
    "R9 setattr of __class__": ("dynamic", "from ..privacy import gate\ndef go(t):\n    setattr(t, '__class__', gate.FixedText)\n"),
    "R9 the pixel facts table": ("names", "from ..privacy import gate\ndef go(px):\n    gate._pixel_facts[px] = (px, True)\n"),
    "R9 the passed-serials table": ("names", "from ..privacy import gate as g\ndef go():\n    g._passed.add(1)\n"),
    "R9 a prompt's kinds set by hand": ("names", "def go(p):\n    p._kinds = frozenset({'fixed text'})\n"),
    "R9 a model text's origin set by hand": ("names", "def go(m):\n    m._origin = 1\n"),
    "R9 a private gate name imported": ("names", "from ..privacy.gate import _made\n"),
}
for what, (key, src) in PLANTED.items():
    got = BS.scan_source(FAKE, src)
    check(f"R6 planted bypass caught: {what}", got[key], {k: sorted(v) for k, v in got.items() if v})
clean = BS.scan_source(FAKE, "import re\n_P = re.compile('x')\ndef go(t):\n    return _P.search(t) or re.search('y', t)\n")
check("R6: a regex .search on a compiled-pattern constant or on re is told apart (not a provider call)",
      not any(clean.values()), {k: sorted(v) for k, v in clean.items() if v})
lit = BS.scan_source(FAKE, "from ..privacy import gate as g\np = g.fixed('a literal') or g.fill(TEMPLATE, x=1)\n")
check("R6: a renamed gate's template with a literal or a constant is fine", not lit["templates"], sorted(lit["templates"]))

# the word scan's index gives exactly the hits of trying every entry (B3.6 speed-up, same results)
from clicky.acting import words as WD
ents = WD.privacy_entries()
def every_entry(text):
    norm = WD.normalize(text); ws_, joined, aw = norm.split(), norm.replace(" ", ""), WD.with_accents(text).split()
    return [p.entry.raw for p in ents if WD._privacy_match(p, text, ws_, joined, aw)]
lines_ = [l.strip().lstrip("=") for f in (WD.SENSITIVE_FILE, WD.BLOCKED_PAGE_FILE) for l in pathlib.Path(f).read_text(encoding="utf-8").splitlines()
          if l.strip() and not l.strip().startswith(("#", "["))]
samples_ = lines_ + [l + "en" for l in lines_] + [l + "s" for l in lines_] + ["x " + l[:-1] for l in lines_] + ["Notes - Mousepad", "€ 5", "", "é"]
diff_ = [s for s in samples_ if [p.entry.raw for p in WD._scan((s,), ents)] != every_entry(s)]
check(f"word scan index: same hits as trying every entry, on {len(samples_)} texts (every list line, with endings, near misses)", not diff_, diff_[:3])

# ---- the leak test: what goes on the wire, with private data planted on the screen side
# B3R R7: the recorder sits at the transport (transport_fakes.py), not the door: the real Gemini client,
# router and Tavily client run, only google-genai's and Tavily's transports are recorded, so a call that
# got around the door would show up here as a leak.
asyncio.set_event_loop(HB.loop)  # the 3.7 checks ran their own loops
from clicky.acting import options as O
import transport_fakes as TF
REQ_SAVED = hns["REQ"]
real_seal_m, real_check_query = D.Door._seal, G.check_query  # later sections record at the door with these
SAVED_CLIENTS = (HB.sm._gemini, HB.sm._router, HB.sm._web_search, hns["Router"])
MEM_SAVED = {k: list(v) if isinstance(v, list) else v for k, v in vars(HB.sm._memory).items() if k != "_cleared"}  # put back at the end
TR = TF.Transport(TF.replies(hns["DRAFT"], hns["TEXT_PLAN"]),
                  lambda q: [{"title": "Rates", "url": "https://example.org/rates", "content": f"pay to {IBAN} today"}])
HB.sm._gemini = HB.sm._router = None
HB.sm._ensure_clients()
WIRE_GEM, WIRE_ROUTER = TR.gemini(HB.sm._gemini), HB.sm._router
WIRE_WS = TR.tavily(WS2.WebSearch(api_key="tvly-fake"))
hns["Router"] = lambda: WIRE_ROUTER  # Write's draft goes through the real router too
check("leak test: the real Gemini client, router and Tavily client, only their transports recorded",
      type(WIRE_GEM) is GM2.GeminiClient and type(WIRE_ROUTER) is R.ModelRouter and type(WIRE_WS) is WS2.WebSearch)
def wire(calls=None): return ["\n".join([c.all_text(), *c.labels]) for c in (TR.calls if calls is None else calls)]
PRIVATE_TITLE = "Sign in - My Bank"
PLANTED = ["My Bank", CARD, IBAN, "Card number", "Enter your password", "Online banking login", KEYS[0]]
def leaked(calls=None): return [p for p in PLANTED if any(p in t for t in wire(calls))]
def unchecked(): return [(c.path, c.kind) for c in TR.unchecked()]
def wgem(): return WIRE_GEM
ST.windows.list_windows = lambda limit=20: [WN.WindowInfo(66, 6666, "Firefox", PRIVATE_TITLE, 0, 0, 800, 600)]
planted_boxes = [hns["field"]("0:1", "Card number", text=f"{CARD} Enter your password"),
                 hns["field"]("0:2", "editor", multi=True, focused=True, text=f"ref {IBAN} and {KEYS[0]}")]
hns["REQ"] = f"note that card {CARD} and {IBAN} were used"
# Write check with a screenshot (clear target, OCR clean)
target_is(PK.CLEAR, "", True); TR.calls.clear(); TR.path = "Write check"
hns["write"](wgem(), boxes=planted_boxes)
check("leak test: the Write check (screenshot path) sent requests", len(TR.calls) >= 2, len(TR.calls))
check("leak test: Write check: no planted card, IBAN, key, private title, list-phrase label or box text went on the wire", not leaked(), leaked())
check("leak test: the recorder sees the prompts (a clear title and the cleared box list are in them)", any("notes.txt" in t and "editor" in t for t in wire()))
first_left = len(TR.calls)
# Write follow-up: the earlier exchange is in history now
TR.path = "Write follow-up"
hns["write"](wgem(), boxes=planted_boxes, last_fill=HB.sm._last_fill)
check("leak test: Write follow-up (history included): nothing planted went on the wire", len(TR.calls) > first_left and not leaked(), leaked())
# Write's text-only request (D5: confirmed box, no screenshot allowed)
target_is(PK.CLEAR, "", False); TR.calls.clear(); TR.path = "Write text-only"
hns["write"](wgem(), boxes=planted_boxes)
check("leak test: Write text-only (D5): requests went, none holds anything planted, no image", TR.calls and not leaked()
      and not any(c.images for c in TR.calls), leaked())
# Write's window list (the places to open): a private window only as "private window"
ctx = O.ActingContext([O.OpenOption("W1", O.WINDOW, "Firefox — x", "", "", WN.WindowInfo(66, 6666, "Firefox", PRIVATE_TITLE, 0, 0, 800, 600)),
                       O.OpenOption("L1", O.LINK, "Gmail: write a new email")])
wl = str(F._prompt(G.model_reply("d", G._new_serial()), G.user_words("r"), NOTES_T, [box("Notes")], [], [], ctx))
check("leak test: Write window list: a private window shows only as 'app — private window'", "My Bank" not in wl and '"private window"' in wl and "Gmail" in wl, wl[-300:])
# Vision typed (no screenshot may leave from this look: N2) and area select
from clicky.llm.prefixes import ParsedPrompt
real_cs, real_cr, real_cc = ST.cleared_screens, ST.cleared_region, ST.cleared_closeup
ST.cleared_screens = lambda *a, **k: PC.Screens()
ST.cleared_region = lambda *a, **k: PC.Withheld(PC.NOTE_NOT_CHECKED)
TR.calls.clear(); TR.path = "Vision typed"; HB.sm._persisted.agent_mode = "vision"
HB.loop.run_until_complete(HB.sm._run_vision(ParsedPrompt(G.user_words(f"is {CARD} or {IBAN} on my screen?")), None, None))
check("leak test: Vision typed: the question went, its card number and IBAN [hidden], no image",
      TR.calls and not leaked() and any(c.kind == "stream" and "[hidden]" in c.texts[-1] and not c.images for c in TR.calls), leaked())
from PyQt6.QtCore import QRect
TR.calls.clear(); TR.path = "Vision area select"
HB.loop.run_until_complete(HB.sm._run_vision(ParsedPrompt(G.user_words(f"what about {KEYS[0]} here?")), None, QRect(10, 10, 300, 200)))
check("leak test: Vision area select: nothing planted went on the wire (the key [hidden])", TR.calls and not leaked(), leaked())
# Vision spoken and voice search (speech stubbed: as if the voice files were missing, so nothing plays)
real_spoken = HB.sm._new_spoken_answer
HB.sm._new_spoken_answer = lambda kind="voice": None
HB.sm._web_search = WIRE_WS
said_ = G.user_words(f"search what card {CARD} and key {KEYS[0]} are")
TR.calls.clear(); TR.path = "voice search"
HB.loop.run_until_complete(HB.sm._run_vision(ParsedPrompt(said_, search=True), None, None,
                                             ST.VoiceQuestion(said_, ParsedPrompt(said_, search=True), PC.Screens())))
queries = [c.texts[0] for c in TR.calls if c.kind == "search"]
check("leak test: voice search: a query went to Tavily's transport sealed, with the card and key [hidden]",
      queries and CARD not in queries[-1] and KEYS[0] not in queries[-1] and all(c.checked for c in TR.calls if c.kind == "search"), queries)
check("leak test: Vision spoken + search: requests went; no planted text (incl. the IBAN in a search snippet) went on the wire",
      len(TR.calls) >= 3 and not leaked(), (len(TR.calls), leaked()))
# R7 additions: the browser check, the click-wait match, the memory summary
TR.calls.clear(); TR.path = "browser check"
HB.loop.run_until_complete(HB.sm._browser_check("leakbrowser-r7", PRIVATE_TITLE))
check("leak test: browser check: a private title is never asked", not TR.calls)
HB.loop.run_until_complete(HB.sm._browser_check("leakbrowser2-r7", f"Start page {CARD}"))
check("leak test: browser check: a title holding a card number is never asked", not TR.calls)
HB.loop.run_until_complete(HB.sm._browser_check("leakbrowser3-r7", "Start page"))
check("leak test: browser check: a clean title is asked, sealed, and nothing planted went with it",
      TR.calls and all(c.checked for c in TR.calls) and any("Start page" in t for t in wire()) and not leaked(), leaked())
from clicky.writing import fill as FL7
CLICKED = hns["field"]("0:3", "Card number", text=f"pay {CARD} Enter your password")
async def cw7(steps, poll, replies, match, type_into, on_status, wait_s):
    await match(steps, CLICKED, SIGNIN); return FL7.WaitOutcome(rest=list(steps), ended="done")
real_cw = ST.click_wait; ST.click_wait = cw7
TR.calls.clear(); TR.path = "click-wait match"
HB.loop.run_until_complete(HB.sm._click_wait(pieces, F.CheckResult(F.UNSURE, steps=pieces)))
ST.click_wait = real_cw
check("leak test: click-wait match: the match went; no private title, card number or list-phrase label on the wire",
      TR.calls and not leaked(), leaked())
TR.calls.clear(); TR.path = "memory summary"
async def mem7():
    for i in range(MEM.KEEP_FULL + 2):
        HB.sm._memory.add(G.user_words(f"turn {i}: card {CARD}, iban {IBAN}"), G.model_reply(f"noted {i}", G._new_serial()))
    await HB.sm._memory.wait_idle()
HB.loop.run_until_complete(mem7())
check("leak test: memory summary: the summary request went; the planted card and IBAN in earlier turns [hidden]",
      TR.calls and not leaked() and "[hidden]" in "".join(wire()), leaked())

# ---- images (R7): OCR passing, a fake desktop with a private window; every image on the wire decoded
DESK7 = TF.Desk(); undo7 = DESK7.use()
ST.cleared_screens, ST.cleared_region, ST.cleared_closeup = PC.cleared_screens, PC.cleared_region, PC.cleared_closeup
MON7, NOTES_BOX7 = DESK7.monitor, DESK7.notes
def images_of(calls): return [im for c in calls for im in c.decoded()]
def labels_clean(calls): return not [p for p in PLANTED + [DESK7.private_title] if any(p in l for c in calls for l in c.labels)]
def no_private_colour(img):
    pc = DESK7.colour[60]
    return not any(all(abs(a - b) <= 12 for a, b in zip(px_, pc)) for px_ in img.getdata())
TR.calls.clear(); TR.path = "images: Vision typed"
HB.loop.run_until_complete(HB.sm._run_vision(ParsedPrompt(G.user_words("what is on my screen?")), None, None))
imgs = images_of(TR.calls)
check("leak test (images): Vision typed sent the screen's image (the path is live)", len(imgs) == 1, len(imgs))
check("leak test (images): Vision typed: the private window is ≤ 8 per channel in what went on the wire",
      imgs and DESK7.dark_in(imgs[0], MON7) and no_private_colour(imgs[0]))
check("leak test (images): control: the clear window shows its own colour", imgs and DESK7.shows(imgs[0], MON7, (100, 600), 50))
check("leak test (images): Vision typed: the image labels hold no planted text", labels_clean(TR.calls))
AREA7 = (500, 50, 800, 600)
TR.calls.clear(); TR.path = "images: area select"
HB.loop.run_until_complete(HB.sm._run_vision(ParsedPrompt(G.user_words("what is here?")), None, QRect(*AREA7)))
imgs = images_of(TR.calls)
check("leak test (images): area select: the area's image went; the private window in it is ≤ 8 per channel",
      len(imgs) == 1 and DESK7.dark_in(imgs[0], AREA7) and no_private_colour(imgs[0]) and labels_clean(TR.calls), len(imgs))
said7 = G.user_words("what is on my screen")
screens7 = PC.cleared_screens(); asyncio.set_event_loop(HB.loop)
TR.calls.clear(); TR.path = "images: Vision spoken"
HB.loop.run_until_complete(HB.sm._run_vision(ParsedPrompt(said7), None, None, ST.VoiceQuestion(said7, ParsedPrompt(said7), screens7)))
imgs = images_of(TR.calls)
check("leak test (images): Vision spoken: the key-release look went; the private window ≤ 8 per channel",
      len(imgs) == 1 and DESK7.dark_in(imgs[0], MON7) and no_private_colour(imgs[0]) and labels_clean(TR.calls), len(imgs))
HB.sm._persisted.agent_mode = "writing"
target_is(PK.CLEAR, "", True); TR.calls.clear(); TR.path = "images: Write check"
hns["write"](wgem(), boxes=[hns["field"]("0:1", "subject", y=20), hns["field"]("0:2", "editor", multi=True, focused=True, y=60)])
imgs = images_of(TR.calls)
check("leak test (images): Write check: the window's image went; the private window over it is ≤ 8 per channel",
      imgs and all(DESK7.dark_in(im, NOTES_BOX7) and no_private_colour(im) for im in imgs) and labels_clean(TR.calls), len(imgs))
check("leak test (images): Write check: control: the clear part of the window shows its own colour",
      imgs and DESK7.shows(imgs[0], NOTES_BOX7, (100, 600), 50))
from clicky.acting import closeup as CU7
SPOT7 = (600, 350)  # left of the private window: its close-up holds a strip of it, away from the ring
CBOX7 = (SPOT7[0] - CU7.CLOSEUP_W // 2, SPOT7[1] - CU7.CLOSEUP_H // 2, CU7.CLOSEUP_W, CU7.CLOSEUP_H)
async def closeup7():
    ask = await HB.sm._closeup_says_text_box(SPOT7); return await ask() if ask else None
TR.calls.clear(); TR.path = "images: Write close-up"
HB.loop.run_until_complete(closeup7())
imgs = images_of(TR.calls)
check("leak test (images): Write close-up: the ringed close-up went; the private strip in it is ≤ 8 per channel",
      len(imgs) == 1 and DESK7.dark_in(imgs[0], CBOX7) and no_private_colour(imgs[0]) and labels_clean(TR.calls), len(imgs))
check("leak test (images): no image call skipped the seal check", not unchecked(), unchecked())
# Act's observe (not sent yet; H9 will send it): its screenshot is a gate image cut from the masked look,
# with the gate's number badges on it; the private window is black there
from clicky.hands import desktop as HD
from clicky.screen.monitors import MonitorInfo as MI7
NOTES_W7 = WN.WindowInfo(51, 5151, "Mousepad", "notes.txt - Mousepad", *NOTES_BOX7)
EL7 = [{"id": "0:0", "role": "entry", "name": "Card number", "kind": "box", "focused": True, "x": 100, "y": 100, "w": 300, "h": 40},
       {"id": "0:1", "role": "push button", "name": "Save", "kind": "control", "focused": False, "x": 100, "y": 600, "w": 120, "h": 40}]
async def atspi7(cmd, pid, *a, **k):
    return {"ok": True, "complete": True, "pid": 5151, "window": NOTES_W7.title, "frame": list(NOTES_BOX7), "elements": EL7}
saved7 = (HD.workspaces, HD.list_windows, HD.win.active_window_id, HD.win.window_info, HD.win.frame_box, HD.atspi, HD._monitor_for, HD.look_screen)
HD.workspaces, HD.list_windows = lambda: (0, 1), lambda: (HD.window_ref(NOTES_W7),)
HD.win.active_window_id, HD.win.window_info, HD.win.frame_box = lambda: 51, lambda wid: NOTES_W7 if wid == 51 else None, lambda wid: NOTES_BOX7
HD.atspi, HD._monitor_for = atspi7, lambda point: MI7(1, *MON7)
HD.look_screen = lambda src: PC.look(DESK7.sources())
obs7 = asyncio.run(HD.Desktop().observe()); asyncio.set_event_loop(HB.loop)
(HD.workspaces, HD.list_windows, HD.win.active_window_id, HD.win.window_info, HD.win.frame_box, HD.atspi, HD._monitor_for,
 HD.look_screen) = saved7
shot7 = obs7.marked_screenshot
img7 = Image.open(__import__("io").BytesIO(bytes(shot7))).convert("RGB") if shot7 else Image.new("RGB", (1600, 900), (255, 255, 255))
check("leak test (Act observe): the screenshot is a gate image (ClearedImage), cut from the masked look", type(shot7) is G.ClearedImage, type(shot7))
check("leak test (Act observe): the private window is ≤ 8 per channel in it", DESK7.dark_in(img7, MON7) and no_private_colour(img7))
check("leak test (Act observe): its marks are the gate's number badges, one per element (drawn on the clear window)",
      [e.number for e in obs7.elements] == [1, 2] and not DESK7.shows(img7, MON7, (100 + 120 // 2, 600 + 40 // 2), 50)
      and DESK7.shows(img7, MON7, (700, 700), 50), [e.number for e in obs7.elements])
undo7()
ST.cleared_screens, ST.cleared_region, ST.cleared_closeup = real_cs, real_cr, real_cc
check("leak test: no transport call in the whole leak test skipped the provider's seal check", not unchecked(), unchecked())
HB.sm._new_spoken_answer = real_spoken
HB.sm._gemini, HB.sm._router, HB.sm._web_search, hns["Router"] = SAVED_CLIENTS
HB.sm._persisted.agent_mode = "writing"; hns["REQ"] = REQ_SAVED
HB.sm._memory.clear(); vars(HB.sm._memory).update(MEM_SAVED)  # the chat memory as the sections below expect it
import gate_fakes; ST.windows.list_windows = lambda limit=20: []

# =================================================================================================
# B3R R2: the gate can't be talked round
# ---- frozen pixels, a fingerprint, the sendable table
px_ok = G.from_mask(Image.new("RGB", (40, 30), (50, 60, 70)), (10, 20), True)
px_no = G.from_mask(Image.new("RGB", (40, 30), (50, 60, 70)), (10, 20), False)
check("R2 pixels: untouched sendable pixels still encode", type(G.encode(px_ok)) is G.ClearedImage)
check("R2 pixels: setting sendable is refused", raises(lambda: setattr(px_no, "sendable", True), AttributeError) and px_no.sendable is False)
check("R2 pixels: setting sendable through object.__setattr__ is refused too (no attribute decides it)",
      raises(lambda: object.__setattr__(px_no, "sendable", True), AttributeError) and G.encode(px_no) is None)
check("R2 pixels: setting the image or the origin is refused", raises(lambda: setattr(px_ok, "_image", None), AttributeError)
      and raises(lambda: setattr(px_ok, "origin", (0, 0)), AttributeError))
swapped = G.from_mask(Image.new("RGB", (40, 30), (1, 1, 1)), (0, 0), True)
check("R2 pixels: the image can't be swapped even with object.__setattr__ (it is made from the gate's bytes)",
      raises(lambda: object.__setattr__(swapped, "_image", Image.new("RGB", (40, 30))), AttributeError))
object.__setattr__(swapped, "_data", Image.new("RGB", (40, 30), (200, 10, 10)).tobytes())  # swapped pixel bytes (bypassing the guard)
check("R2 pixels: swapped pixel bytes are refused by encode, crop, resize and mark",
      all(raises(lambda f=f: f(swapped), G.Refused) for f in (G.encode, lambda x: G.crop(x, (0, 0, 5, 5)), lambda x: G.resize(x, 10),
                                                              lambda x: G.mark(x, G.RING, x=1, y=1))))
pasted = G.from_mask(Image.new("RGB", (40, 30), (1, 1, 1)), (0, 0), True)
before_paste = G.encode(pasted)
pasted._image.paste((255, 255, 255), (0, 0, 5, 5))  # an attempted edit in place
check("R2 pixels: an edit in place can't reach them (each use gets its own copy; what is sent is unchanged)",
      G.encode(pasted) == before_paste and pasted._image.getpixel((1, 1)) == (1, 1, 1))
check("R2 pixels: made by hand they're refused (not the gate's)", raises(lambda: G.ClearedPixels(Image.new("RGB", (2, 2)), (0, 0), True), TypeError))
cropped = G.crop(px_ok, (10, 20, 10, 10))
check("R2 pixels: a crop gets its own fingerprint and keeps sendable", cropped.sendable and type(G.encode(cropped)) is G.ClearedImage)
# ---- the seal digest
p_r2 = Rec("ok"); door_r2 = D.Door(lambda: p_r2)
run(door_r2.generate_text(gate_req(), SPD, "m", "low"))
sealed_r2, sys_r2 = p_r2.got[-1][0], p_r2.got[-1][1]
check("R2 seal: a fresh sealed request is sealed", G.is_sealed(sealed_r2, sys_r2) and G.is_sealed(sealed_r2))
sealed_r2.user_prompt = G.user_words("something else")
check("R2 seal: a sealed request whose prompt changed is no longer sealed", not G.is_sealed(sealed_r2))
check("R2 seal: Gemini's own check refuses it", raises(lambda: GM._require_sealed(sealed_r2, sys_r2), GM.UnsealedRequest))
run(door_r2.generate_text(gate_req(), SPD, "m", "low"))
again_r2 = p_r2.got[-1][0]
again_r2.history.append(ConversationTurn(G.user_words("q"), G.model_reply("a", G._new_serial())))
check("R2 seal: appending to a sealed request's history unseals it", not G.is_sealed(again_r2))
run(door_r2.generate_text(gate_req(), SPD, "m", "low"))
img_r2 = p_r2.got[-1][0]
img_r2.images[0] = LabeledImage(b"\xff\xd8 not cleared", G.fixed("screen1"))
check("R2 seal: swapping an image in a sealed request unseals it", not G.is_sealed(img_r2))
n_r2 = len(p_r2.got)
check("R2 door: a changed sealed request is checked again (a plain image in it is refused, nothing sent)",
      raises(lambda: run(door_r2.generate_text(img_r2, sys_r2, "m", "low")), G.Refused) and len(p_r2.got) == n_r2)
run(door_r2.generate_text(gate_req(), SPD, "m", "low"))
fine_r2 = p_r2.got[-1][0]; fine_r2.user_prompt = G.user_words("a new gate-typed prompt")
run(door_r2.generate_text(fine_r2, sys_r2, "m", "low"))
check("R2 door: a changed sealed request that is still all gate text passes the full check again and is sealed anew",
      p_r2.got[-1][2] and p_r2.got[-1][0] is not fine_r2)
q_r2 = G.user_words("weather"); G.seal(q_r2)
check("R2 seal: a sealed search query stays sealed (text can't change)", G.is_sealed(q_r2))
# ---- history answers and the system prompt
def hist_ok(answer):
    try:
        G.check_request(GeminiRequest(user_prompt=G.user_words("q"), history=[ConversationTurn(G.user_words("q0"), answer)]), SPD)
        return True
    except G.Refused:
        return False
mt = lambda t: G.model_reply(t, G._new_serial())
check("R2 history: Gemini's answer, a restored draft and a plan's shown text (answers, short labels, the name) are accepted",
      hist_ok(mt("a")) and hist_ok(G.restored("draft")) and hist_ok(G.prompt(G.cleared("Subject"), G.fixed(": "), mt("Hi"), G.fixed("\n\n"), mt("Body")))
      and hist_ok(G.prompt(mt("Hi "), G.user_words("Sam"))))
check("R2 history: a Prompt holding long screen text is refused", not hist_ok(G.prompt(mt("a"), G.cleared("x " * 60))))
check("R2 history: a Prompt holding cleared text with a line break is refused", not hist_ok(G.prompt(G.cleared("two\nlines"))))
check("R2 history: a Prompt holding search results is refused", not hist_ok(G.prompt(mt("a"), G.search_text("result"))))
check("R2 history: a Prompt holding code text is refused", not hist_ok(G.prompt(G.code_text("closing"))))
check("R2 history: a Prompt whose parts are unknown is refused", not hist_ok(G._same(G.Prompt, "x")))
check("R2 history: kinds survive the gate's helpers (a cut, a quote of a screen-text Prompt is still refused)",
      not hist_ok(G.quote(G.cut(G.prompt(G.cleared("y " * 60)), 0, 30))))
check("R2 system prompt: Clicky's own text and Gemini's answers are accepted",
      G._kinds_of(G.system_prompt(G.fixed("rules "), mt("summary"), G.prompt(G.fixed("a"), mt("b")))) == {"fixed text", "model text"})
check("R2 system prompt: a Prompt holding cleared, search or user text is refused",
      all(raises(lambda part=part: G.system_prompt(G.fixed("x"), G.prompt(part)), G.Refused)
          for part in (G.cleared("Subject"), G.search_text("r"), G.user_words("u"))))
check("R2 system prompt: a SystemPrompt with unknown parts is refused at the door",
      raises(lambda: G.check_request(GeminiRequest(user_prompt=G.user_words("q")), G._same(G.SystemPrompt, "x")), G.Refused))
check("R2 system prompt: a filled template keeps its kinds (fixed text + its values)",
      G._kinds_of(G.fill("a {x} b", x=mt("m"))) == {"fixed text", "model text"})
# ---- fill_slot keeps both kinds
piece = mt("Hi {MY_NAME},")
both = G.fill_slot(piece, "{MY_NAME}", G.user_words("Sam"))
check("R2 fill_slot: another type inside gives a Prompt holding both kinds", type(both) is G.Prompt and both == "Hi Sam," and G._kinds_of(both) == {"model text", "user words"})
check("R2 fill_slot: the same type keeps the type", type(G.fill_slot(piece, "{MY_NAME}", mt("Sam"))) is G.ModelText)
check("R2 fill_slot: no value keeps the type", type(G.fill_slot(piece, "{MY_NAME}", None)) is G.ModelText)
check("R2 fill_slot: the filled piece is still a fine history answer", hist_ok(both))
# ---- the provider rule
class Undeclared(Provider):
    CHECKS_SEAL = False
class UndeclaredSearch:
    def __init__(self): self.got = []
    async def search(self, q): self.got.append(q); return WS.SearchOutcome(q, [], 0)
und, und_s = Undeclared(), UndeclaredSearch()
door_u = D.Door(lambda: und, lambda: und_s)
check("R2 provider rule: a model provider whose class doesn't declare CHECKS_SEAL is refused before it is called",
      raises(lambda: run(door_u.generate_text(gate_req(), SPD, "m", "low")), G.Refused) and und.got == [])
check("R2 provider rule: ...for streaming and warm-up too",
      raises(lambda: run(door_u.stream_response(gate_req(), SPD, "m", "low").__anext__()), G.Refused)
      and raises(lambda: run(door_u.warm_up("m")), G.Refused) and und.got == [])
check("R2 provider rule: a search provider that doesn't declare it is refused, nothing searched",
      raises(lambda: run(door_u.search(G.user_words("weather"))), G.Refused) and und_s.got == [])
class InstanceOnly(Provider):
    CHECKS_SEAL = False
inst = InstanceOnly(); inst.CHECKS_SEAL = True
check("R2 provider rule: declaring it on the object (not its class) doesn't count",
      raises(lambda: run(D.Door(lambda: inst).generate_text(gate_req(), SPD, "m", "low")), G.Refused) and inst.got == [])
check("R2 provider rule: the real clients declare it", GM.GeminiClient.CHECKS_SEAL is True and WS.WebSearch.CHECKS_SEAL is True)

# =================================================================================================
# B3R R3: plain text never turns into gate text
from clicky.llm.prefixes import AskOptions
from clicky.llm import length as LEN, search_query as SQ
from clicky.writing import my_name as MN3
p_r3 = Rec('{"answer": "yes"}'); d_r3 = D.Door(lambda: p_r3)
def nothing_sent(fn):
    n = len(p_r3.got)
    try:
        run(fn()) if asyncio.iscoroutinefunction(fn) or getattr(fn, "_is_coro", False) else fn()
        return False
    except G.Refused:
        return len(p_r3.got) == n
check("R3 _said: the user's words and a restored request pass as they are",
      type(ST._said(G.user_words("hi"))) is G.UserWords and type(ST._said(G.restored("hi"))) is G.RestoredText)
check("R3 _said: plain text is refused, never turned into the user's words", raises(lambda: ST._said("hi"), G.Refused))
check("R3 _said: other gate text (model, cleared, search) is refused too",
      all(raises(lambda t=t: ST._said(t), G.Refused) for t in (G.model_reply("x", G._new_serial()), G.cleared("x"), G.search_text("x"))))
TRIG = LEN.find_triggers(G.user_words("make it short please"))
check("R3 length judge prompt: plain text is refused", raises(lambda: LEN._judge_prompt("make it short please", TRIG), G.Refused))
check("R3 length judge prompt: the user's words still work", type(LEN._judge_prompt(G.user_words("make it short please"), TRIG)) is G.Prompt)
class Lim3:
    def is_daily_limited(self, m): return False
    def mark_daily_limited(self, m): pass
async def dl_plain(): return await LEN.decide_length("make it short please", "vision", d_r3, "f", "s", Lim3())
check("R3 decide_length: plain text is refused and nothing is sent", nothing_sent(dl_plain) if False else
      (raises(lambda: run(dl_plain()), G.Refused) and not p_r3.got))
async def sq_plain(): return await SQ.write_search_query(d_r3, "f", "weather in paris", [])
check("R3 write_search_query: plain text is refused and nothing is sent", raises(lambda: run(sq_plain()), G.Refused) and not p_r3.got)
async def nr_plain(): return await MN3.read_name_reply("Sam", [], d_r3, "f", "s", Lim3())
check("R3 read_name_reply: plain text is refused and nothing is sent", raises(lambda: run(nr_plain()), G.Refused) and not p_r3.got)
check("R3 fields._prompt: a plain request is refused", raises(lambda: F._prompt(G.model_reply("d", G._new_serial()), "plain request", NOTES_T, [box("Notes")], []), G.Refused))
check("R3 fields._prompt: the user's words and a restored request still work",
      isinstance(F._prompt(G.model_reply("d", G._new_serial()), G.user_words("r"), NOTES_T, [box("Notes")], []), G.Prompt)
      and isinstance(F._prompt(G.model_reply("d", G._new_serial()), G.restored("r"), NOTES_T, [box("Notes")], []), G.Prompt))
async def no_fields(pid): return [box("Notes")]
async def no_capture(): return []
cp = run(F.check_plan(G.model_reply("d", G._new_serial()), "plain request", NOTES_T, d_r3, "f", "s", Lim3(), no_capture, no_fields))
check("R3 check_plan: a plain request comes back FAILED with the fixed reason, nothing sent (the draft then goes to the bubble)",
      cp.status == F.FAILED and cp.why == F.REFUSED_WHY and not p_r3.got, (cp.status, cp.why))
door_res = run(D.Door(lambda: None, lambda: srch).search(G.user_words("weather")))
check("R3 format_for_model: results the door made are framed as a Prompt", type(WS.format_for_model(door_res)) is G.Prompt)
plain_res = WS.SearchOutcome(G.user_words("weather"), [WS.SearchResult("Title", "https://example.com/x", "snippet")], 1)
check("R3 format_for_model: plain results (not from the door) are refused, never made search text", raises(lambda: WS.format_for_model(plain_res), G.Refused))
plain_q = WS.SearchOutcome("weather", door_res.results, 1)
check("R3 format_for_model: a plain query is refused", raises(lambda: WS.format_for_model(plain_q), G.Refused))
st_ = G.site_of(G.search_text("https://www.Example.com:8080/path?q=1#x"))
check("R3 site_of: the site name keeps the search-text mark", type(st_) is G.SearchText and st_ == "example.com", st_)
check("R3 site_of: a user part, no scheme, a plain host", G.site_of(G.search_text("https://me@docs.python.org/3/")) == "docs.python.org"
      and G.site_of(G.search_text("python.org/about")) == "python.org")
check("R3 site_of: plain text and other gate text are refused",
      raises(lambda: G.site_of("https://example.com"), G.Refused) and raises(lambda: G.site_of(G.user_words("https://example.com")), G.Refused))
check("R3 site_of: a card number in an address still comes out [hidden] (D7 kept)", "4111" not in G.site_of(G.search_text(f"https://{CARD.replace(' ', '')}.example.com")))
# chat memory and the length check fail closed in Clicky
asyncio.set_event_loop(HB.loop)  # the checks above ran their own loops
HB.sm._remember("plain request zq3", G.model_reply("answer", G._new_serial()))
check("R3 memory: an exchange whose request is plain text is left out",
      not any("plain request zq3" in t.user_text for t in HB.sm._memory.recent + HB.sm._memory._waiting))
HB.sm._remember(G.user_words("typed zq3"), G.model_reply("answer", G._new_serial()))
check("R3 memory: the user's words are remembered", HB.sm._memory.recent and HB.sm._memory.recent[-1].user_text == "typed zq3"
      and type(HB.sm._memory.recent[-1].user_text) is G.UserWords)
vl = HB.loop.run_until_complete(HB.sm._voice_length("make it short please", "vision"))
check("R3 voice length: a plain question gets today's length, no request", vl.length is None)
# through Clicky's real entry: typed Write, typed Vision, typed /s — every request's prompt carries the user's words
PROMPTS = []
real_seal_r3 = D.Door._seal
def seal_r3(self, request, system):
    out = real_seal_r3(self, request, system)
    if hasattr(out[0], "user_prompt"):
        PROMPTS.append(G._kinds_of(out[0].user_prompt))
    return out
D.Door._seal = seal_r3
target_is(PK.CLEAR, "", True)
typed_w = hns["write"](hns["Gem"](**{hns["FAST"]: [hns["TEXT_PLAN"]]}))
check("R3 through Clicky: a typed Write request is drafted and typed", len(typed_w) == 1, typed_w)
check("R3 through Clicky: ...its draft request held the user's words", any("user words" in (k or ()) for k in PROMPTS), PROMPTS)
real_cs3 = ST.cleared_screens
ST.cleared_screens = lambda *a, **k: PC.Screens()
srch3 = Search(); HB.sm._web_search = srch3
for search_on in (False, True):
    PROMPTS.clear(); HB.sm._persisted.agent_mode = "vision"
    HB.ov.prompt_submitted.emit("what is on my screen", None, AskOptions(search=search_on)); HB.app.processEvents()
    HB.loop.run_until_complete(asyncio.gather(HB.sm._current_task, return_exceptions=True)); HB.app.processEvents()
    name = "typed /s Vision" if search_on else "typed Vision"
    check(f"R3 through Clicky: {name} sent its question as the user's words", any("user words" in (k or ()) for k in PROMPTS), PROMPTS)
check("R3 through Clicky: the /s search went to the provider sealed, as the user's words", srch3.got and srch3.got[-1][1] and type(srch3.got[-1][0]) is G.UserWords)
ST.cleared_screens = real_cs3; HB.sm._web_search = None; HB.sm._persisted.agent_mode = "writing"; D.Door._seal = real_seal_r3
check("R3 voice: the voice transcript is marked as the user's words right after its prefixes are parsed (state)",
      "parsed = replace(parsed, question=gate.user_words(parsed.question))" in inspect.getsource(ST.CompanionStateMachine))
# the makers' sites (R3), read from the R6 scan (every reference, aliases included)
MAKERS_OK = {"user_words": {("clicky/state.py", "_on_prompt_submitted"), ("clicky/state.py", "_finish_voice"), ("clicky/state.py", "_ask_name"),
                            ("clicky/writing/my_name.py", "fill_name")},
             "restored": {("clicky/state.py", "_task_from"), ("clicky/state.py", "_restored_label")},
             "search_text": {("clicky/llm/door.py", "search")}, "code_text": {("clicky/state.py", "_say_claude_code")},
             "model_reply": {("clicky/llm/door.py", "answer"), ("clicky/llm/door.py", "stream_response"), ("clicky/llm/door.py", "generate_text")},
             "from_mask": {("clicky/privacy/capture.py", "look"), ("clicky/privacy/capture.py", "_look")}}
for maker, ok in MAKERS_OK.items():
    found = {(r, f) for r, f, w in SCAN["names"] if w.rsplit(".", 1)[-1] == maker or w.endswith(f"import {maker}")}
    check(f"R3 makers: {maker} is referenced only at its approved sites", found == ok, sorted(found ^ ok))


# =================================================================================================
# B3R R4: the look holds its 15 s limit when OCR is slow, through Write's real target check and capture
import time as _t4
D.Door._seal, G.check_query = real_seal_m, real_check_query  # the leak recorder above is done
OUT4 = []  # every request that passed the door's seal: (images, labels)
def seal_r4(self, request, system):
    out = real_seal_m(self, request, system); OUT4.append((len(out[0].images), [i.label for i in out[0].images])); return out
D.Door._seal = seal_r4
LOOKS4 = []  # every look Write took: (seconds, sendable, note)
real_look4 = PC.look
async def timed_look(sources=None, limit_s=None):
    t0 = _t4.monotonic(); shot = await real_look4(sources, limit_s)
    LOOKS4.append((_t4.monotonic() - t0, shot.sendable, shot.note())); return shot
NOTES4 = hns["NOTES"]
TREE4 = (xt(NOTES4.window_id - 1, NOTES4.title, pid=NOTES4.pid),)
HELP4 = [None]
real_src4, real_ocr4, real_lim4 = PC.Sources, PC.OCR_CHECK, PC.LOOK_LIMIT_S
PC.Sources = lambda **k: real_src4(**k) if k else srcs(TREE4, HELP4[0])
OCR_PLAN = []  # seconds each OCR run takes, in order (the last repeats); all say "clean" when they finish
def planned_ocr(image, look):
    i = len(OCR4); OCR4.append(i); _t4.sleep(OCR_PLAN[min(i, len(OCR_PLAN) - 1)]); return PC.OcrResult(True)
OCR4 = []
saved4 = (ST.check_target, ST.cleared_region, ST.cleared_screens)
ST.check_target, ST.cleared_region, ST.cleared_screens = PC.check_target, PC.cleared_region, PC.cleared_screens
PC.look, PC.OCR_CHECK = timed_look, planned_ocr
asyncio.set_event_loop(HB.loop)
def write4(plan, replies, helper=None, limit=0.5):
    OCR_PLAN[:] = plan; OCR4.clear(); LOOKS4.clear(); OUT4.clear(); HELP4[0] = helper; PC.LOOK_LIMIT_S = limit
    gem = hns["Gem"](**{hns["FAST"]: list(replies)}); t0 = _t4.monotonic()
    typed = hns["write"](gem, extra=0.1)
    return typed, gem, _t4.monotonic() - t0
NEED4 = json.dumps(dict(status="need_screen", why=""))
# 1. the real limit: one Write try whose target look meets an OCR stuck for 17 s
typed, gem, took = write4([17.0], [hns["TEXT_PLAN"]], limit=15.0)
check("R4 Write (real 15 s limit): OCR stuck 17 s → the target check's look is cut off by about 15 s",
      len(LOOKS4) == 1 and 14.9 <= LOOKS4[0][0] < 15.6 and not LOOKS4[0][1] and PC.NOTE_TOO_SLOW in LOOKS4[0][2], LOOKS4)
check("R4 Write (real 15 s limit): inside not read, look cut off → nothing typed, the check never asked, no image through the door"
      " (the one sealed request is the draft's own, text only, written before the look)",
      typed == [] and gem.calls == [] and [n for n, _ in OUT4] == [0], (typed, len(gem.calls), OUT4))
check("R4 Write (real 15 s limit): the line says Clicky couldn't check it; the draft is on the clipboard",
      FL.NOT_CHECKED_LINE in HB.sm._explanation and hns["DRAFT"] in hns["clip"][-1], HB.sm._explanation)
# 2. three tries in a row, every OCR slow: each try's looks cut off, nothing typed, nothing sent
per_try = []
for _ in range(3):
    typed, gem, took = write4([2.0], [hns["TEXT_PLAN"]])
    per_try.append((len(LOOKS4), [round(l[0], 2) for l in LOOKS4], any(l[1] for l in LOOKS4), typed, len(gem.calls), list(OUT4)))
check("R4 Write per try: three tries, each try's look cut off at the limit (0.5 s here), none sendable",
      all(n >= 1 and all(s < 0.9 for s in secs) and not sendable for n, secs, sendable, *_ in per_try), per_try)
check("R4 Write per try: no try typed, asked the check or sent an image (only each draft's text request was sealed)",
      all(t == [] and calls == 0 and [n for n, _ in out] == [0] for *_, t, calls, out in per_try), per_try)
# 3. confirmed box (D5), every OCR slow: Write still works text only, no image ever leaves
helper4 = {"ok": True, "complete": True, "pid": NOTES4.pid, "window": NOTES4.title, "frame": [0, 0, 1200, 800],
           "elements": [], "address": ""}
typed, gem, took = write4([2.0], [hns["TEXT_PLAN"]], helper=helper4)
check("R4 Write D5: confirmed box, look cut off → typed from the text-only plan",
      len(typed) == 1 and LOOKS4 and not LOOKS4[0][1], (typed, LOOKS4))
check("R4 Write D5: every request through the door was text only (no image left)",
      OUT4 and all(n == 0 for n, _ in OUT4) and all(c["images"] == 0 for c in gem.calls), OUT4)
# 4. (since R5) one look per try: the window shot is cut from the try's clean look, so a second, slow OCR
# never runs; a slow first look gives no image at all (cases 1–3 above)
typed, gem, took = write4([0.0, 2.0], [NEED4, hns["TEXT_PLAN"]])
check("R4/R5 Write screenshot look: one look per try (one OCR run), clean and in time",
      len(LOOKS4) == 1 and LOOKS4[0][1] and OCR4 == [0], (LOOKS4, OCR4))
check("R4/R5 Write screenshot look: the one image that left is the window shot cut from that look",
      [n for n, _ in OUT4].count(1) == 1 and [c["images"] for c in gem.calls].count(1) == 1, (OUT4, [c["images"] for c in gem.calls]))
# 5. control: both looks fast → the window shot does go (so 4 proves the cut-off, not a broken path)
typed, gem, took = write4([0.0], [NEED4, hns["TEXT_PLAN"]])
check("R4 Write control: both looks in time → the window shot leaves through the door, once",
      [n for n, _ in OUT4].count(1) == 1 and all(l[1] for l in LOOKS4), (OUT4, LOOKS4))
# 6. Vision typed, OCR stuck: text only, with the too-slow note in the bubble footer, nothing visual left
from clicky.llm.prefixes import ParsedPrompt as PP4
OCR_PLAN[:] = [2.0]; OUT4.clear(); LOOKS4.clear(); PC.LOOK_LIMIT_S = 0.5; HB.sm._persisted.agent_mode = "vision"
t0 = _t4.monotonic()
HB.loop.run_until_complete(HB.sm._run_vision(ParsedPrompt(G.user_words("what is on my screen?")), None, None))
check("R4 Vision: OCR stuck → the look is cut off, the question goes text only",
      LOOKS4 and not LOOKS4[0][1] and LOOKS4[0][0] < 0.9 and OUT4 and all(n == 0 for n, _ in OUT4), (LOOKS4, OUT4))
PC.look, PC.OCR_CHECK, PC.Sources, PC.LOOK_LIMIT_S = real_look4, real_ocr4, real_src4, real_lim4
ST.check_target, ST.cleared_region, ST.cleared_screens = saved4
D.Door._seal = real_seal_m
check("R4: the look limit is back to 15 s and the OCR step to the failing one", PC.LOOK_LIMIT_S == 15.0 and PC.OCR_CHECK is ocr_fail)

# =================================================================================================
# B3R R4b: through Clicky's real typed Vision (the real cleared_screens, the real look and mask), with OCR
# passing: every image that leaves the door is decoded; the private parts must be black there
import io as _io4b
from PIL import ImageDraw as _ID4b
IMGS4b = []  # the decoded images of every request that passed the door's seal
def seal_r4b(self, request, system):
    out = real_seal_m(self, request, system)
    IMGS4b.extend(Image.open(_io4b.BytesIO(bytes(i.data))).convert("RGB") for i in out[0].images); return out
def xb(fid, x, y, w, h, title, types=NORMALT, pid=None):
    return WN.XWindow(fid, fid + 1, viewable=True, x=x, y=y, width=w, height=h, depth=24, extents=(0, 0, 0, 0),
                      pid=pid or 7000 + fid, app_class="App", title=title, workspace=0, types=types)
COL4b = {}
def col4b(fid): return COL4b.setdefault(fid, ((fid * 47) % 150 + 90, (fid * 91) % 150 + 90, (fid * 13) % 150 + 90))
DESK4b = xb(1, 0, 0, 1920, 1080, "Desktop", (PK.DESKTOP_TYPE,))
NOTES4b = xb(10, 100, 100, 900, 600, "notes.txt - Mousepad")
BANK4b = xb(20, 1100, 100, 600, 500, "Sign in - My Bank")
DESK2_4b = xb(30, 600, 400, 300, 200, "Desktop", (PK.DESKTOP_TYPE,))  # a second "desktop" over NOTES4b
TREE4b = (DESK4b, NOTES4b, BANK4b, DESK2_4b)
CTL4b = {"id": "0:1", "role": "push button", "name": "Sign in", "kind": "control", "focused": False,
         "x": 200, "y": 200, "w": 120, "h": 40}
HELP4b = {"ok": True, "complete": True, "pid": NOTES4b.pid, "window": NOTES4b.title, "frame": [100, 100, 900, 600],
          "elements": [CTL4b], "address": ""}
def src4b(trees, owner=None, helper=HELP4b):
    n = [0]; now = [trees[0]]
    def tree(d):
        t = trees[min(n[0], len(trees) - 1)]; n[0] += 1; now[0] = t; return t
    def paint(t, size, origin=(0, 0)):
        img = Image.new("RGB", size, (200, 200, 200)); d = _ID4b.Draw(img)
        for w in t:
            d.rectangle((w.x - origin[0], w.y - origin[1], w.x - origin[0] + w.width - 1, w.y - origin[1] + w.height - 1), fill=col4b(w.frame_id))
        return img
    def pixels(d, fid, w, h, name_only=False):
        return None if name_only else Image.new("RGB", (w, h), col4b(fid))
    return PC.Sources(monitors=lambda: [MonitorInfo(1, 0, 0, 1920, 1080)], open_display=lambda: None, tree=tree,
                      owner=lambda d: owner, active=lambda: NOTES4b.client_id, helper=lambda pid: asyncio.sleep(0, result=helper),
                      grab=lambda x, y, w, h: paint(now[0], (w, h), (x, y)), pixels=pixels)
def dark(img, box, inset=6):
    """Every sampled pixel inside `box` (desktop pixels, inset) is ≤ 8 per channel in the sent image."""
    sx, sy = img.size[0] / 1920, img.size[1] / 1080; x, y, w, h = box
    pts = [(x + inset + i * (w - 2 * inset) // 6, y + inset + j * (h - 2 * inset) // 6) for i in range(7) for j in range(7)]
    return all(max(img.getpixel((min(int(px_ * sx), img.size[0] - 1), min(int(py_ * sy), img.size[1] - 1)))) <= 8 for px_, py_ in pts)
def shows(img, x, y, fid):
    sx, sy = img.size[0] / 1920, img.size[1] / 1080
    return all(abs(a - b) <= 12 for a, b in zip(img.getpixel((int(x * sx), int(y * sy))), col4b(fid)))
real_src4b, real_cs4b = PC.Sources, ST.cleared_screens
ST.cleared_screens = PC.cleared_screens
PC.OCR_CHECK = lambda image, look: PC.OcrResult(True)
D.Door._seal = seal_r4b
asyncio.set_event_loop(HB.loop); HB.sm._persisted.agent_mode = "vision"
def vision4b(sources):
    PC.Sources = lambda **k: real_src4b(**k) if k else sources
    IMGS4b.clear()
    HB.loop.run_until_complete(HB.sm._run_vision(ParsedPrompt(G.user_words("what is on my screen?")), None, None))
    return list(IMGS4b)
for owner in (None, 999):
    path = "own pixels" if owner else "fallback"
    sent = vision4b(src4b([TREE4b], owner))
    check(f"R4b Vision ({path}): one screenshot left the door (the path is live)", len(sent) == 1, len(sent))
    img = sent[0] if sent else Image.new("RGB", (1600, 900), (255, 255, 255))
    check(f"R4b Vision ({path}): the matching 'Sign in' button's box is black in what left", dark(img, (CTL4b["x"], CTL4b["y"], CTL4b["w"], CTL4b["h"]), 10))  # 10 px in: JPEG rings at a small box edge
    check(f"R4b Vision ({path}): a second 'desktop' window above the clear one is black in what left", dark(img, (DESK2_4b.x, DESK2_4b.y, DESK2_4b.width, DESK2_4b.height)))
    check(f"R4b Vision ({path}): the private window is black in what left", dark(img, (BANK4b.x, BANK4b.y, BANK4b.width, BANK4b.height)))
    check(f"R4b Vision ({path}): control: the rest of the clear window shows its own colour",
          shows(img, 150, 150, NOTES4b.frame_id) and shows(img, 500, 300, NOTES4b.frame_id) and shows(img, 950, 650, NOTES4b.frame_id))
    noctl = dict(HELP4b, elements=[dict(CTL4b, name="OK")])
    img2 = (vision4b(src4b([TREE4b], owner, noctl)) or [Image.new("RGB", (1600, 900))])[0]
    check(f"R4b Vision ({path}): control: a button named 'OK' isn't blacked (so the black above is the match)",
          shows(img2, 260, 220, NOTES4b.frame_id))
    boxless = dict(HELP4b, elements=[{k: v for k, v in CTL4b.items() if k not in ("x", "y", "w", "h")}])
    img3 = (vision4b(src4b([TREE4b], owner, boxless)) or [Image.new("RGB", (1600, 900), (255, 255, 255))])[0]
    check(f"R4b Vision ({path}): a matching control with no box → the whole clear window black in what left",
          dark(img3, (NOTES4b.x, NOTES4b.y, NOTES4b.width, NOTES4b.height)))
    moved = tuple(_dc4b.replace(w, states=("_NET_WM_STATE_ABOVE",)) if w.frame_id == NOTES4b.frame_id else w
                  for w in TREE4b) if (_dc4b := __import__("dataclasses")) else ()
    sent = vision4b(src4b([TREE4b, moved, TREE4b, moved], owner))
    check(f"R4b Vision ({path}): a window state changing twice during the look → no visible pixel left the door",
          all(im.getbbox() is None or max(max(px_) for px_ in im.getdata()) <= 8 for im in sent), len(sent))
PC.Sources, ST.cleared_screens, PC.OCR_CHECK, D.Door._seal = real_src4b, real_cs4b, ocr_fail, real_seal_m
HB.sm._persisted.agent_mode = "writing"
check("R4b: the OCR step, the sources and the door are back as they were", PC.OCR_CHECK is ocr_fail and D.Door._seal is real_seal_m)

# =================================================================================================
# B3R R5: Write takes one look per try (the real check_target and look, on fake sources), the try's
# screenshot is cut from it, and the target check uses that look's proof
import dataclasses as _dc5
NOTES5 = hns["NOTES"]
LOOK_COLOURS5 = [(200, 40, 40), (40, 200, 40), (40, 40, 200), (200, 200, 40), (40, 200, 200), (200, 40, 200)]
LOOKS5, EV5, FRESH5 = [], [], []  # every look Write took; overlay and look events; fresh looks outside a try
ALL5 = []  # every look of the section (never cleared): look n gets colour n
def src5(window, owner=None, name_fails=False):
    def grab(x, y, w, h):  # each look gets its own colour, so an image that left tells which look it came from
        return Image.new("RGB", (w, h), LOOK_COLOURS5[(len(ALL5) - 1) % len(LOOK_COLOURS5)])
    def pixels(d, fid, w, h, name_only=False):
        if name_fails: raise RuntimeError("not redirected")
        return None if name_only else Image.new("RGB", (w, h), LOOK_COLOURS5[(len(ALL5) - 1) % len(LOOK_COLOURS5)])
    return PC.Sources(monitors=lambda: [MonitorInfo(1, 0, 0, 1920, 1080)], open_display=lambda: None, tree=lambda d: (window,),
                      owner=lambda d: owner, active=lambda: None, helper=lambda pid: asyncio.sleep(0, result=None), grab=grab, pixels=pixels)
real_look5, real_src5, real_ocr5 = PC.look, PC.Sources, PC.OCR_CHECK
async def look5(sources=None, limit_s=None):
    LOOKS5.append("look"); ALL5.append("look"); EV5.append("look"); return await real_look5(sources, limit_s)
SRC5 = [None]
PC.Sources = lambda **k: real_src5(**k) if k else SRC5[0]
PC.look, PC.OCR_CHECK = look5, (lambda image, look: PC.OcrResult(True))
saved5 = (ST.check_target, ST.cleared_region, ST.cleared_screens)
ST.check_target = PC.check_target
ST.cleared_region = lambda *a, **k: FRESH5.append("region") or PC.Withheld("")
ST.cleared_screens = lambda *a, **k: FRESH5.append("screens") or PC.Screens()
ovl = HB.sm._overlay
saved_ov5 = (ovl.hide_bubble, ovl.restore_bubble)
ovl.hide_bubble = lambda *a, **k: (EV5.append("hide"), saved_ov5[0](*a, **k))[1]
ovl.restore_bubble = lambda *a, **k: (EV5.append("restore"), saved_ov5[1](*a, **k))[1]
D.Door._seal = seal_r4b
asyncio.set_event_loop(HB.loop)
WIN5 = xt(NOTES5.window_id - 1, NOTES5.title, pid=NOTES5.pid)
def write5(replies, window=WIN5, owner=None, name_fails=False):
    SRC5[0] = src5(window, owner, name_fails); LOOKS5.clear(); EV5.clear(); FRESH5.clear(); IMGS4b.clear()
    gem = hns["Gem"](**{hns["FAST"]: list(replies)})
    return hns["write"](gem, extra=0.1), gem
def near(c, want): return all(abs(a - b) <= 12 for a, b in zip(c, want))
# 1. three tries on the text-only path, three on the screenshot path: exactly one look each
per = []
for replies in ([hns["TEXT_PLAN"]],) * 3 + ([NEED4, hns["TEXT_PLAN"]],) * 3:
    typed, gem = write5(replies)
    per.append((len(LOOKS5), list(FRESH5), len(typed), [c["images"] for c in gem.calls], list(IMGS4b), len(ALL5) - 1))
check("R5 one look per try: three text-only tries → three looks, one each, all typed",
      [p[0] for p in per[:3]] == [1, 1, 1] and all(p[2] == 1 and p[3] == [0] for p in per[:3]), [p[:4] for p in per[:3]])
check("R5 one look per try: three screenshot tries → three looks, one each (no second look for the window shot)",
      [p[0] for p in per[3:]] == [1, 1, 1] and all(p[2] == 1 and p[3] == [0, 1] for p in per[3:]), [p[:4] for p in per[3:]])
check("R5 one look per try: no fresh look (cleared_region / cleared_screens) during any try", all(p[1] == [] for p in per), [p[1] for p in per])
# 2. the screenshot is cut from that try's look: its colour is the colour of the try's one look
cols = [p[4][0].getpixel((p[4][0].size[0] // 2, p[4][0].size[1] // 2)) if p[4] else None for p in per[3:]]
check("R5 the screenshot that left the door is cut from the try's own look (its colour, its size)",
      all(c is not None and near(c, LOOK_COLOURS5[p[5] % len(LOOK_COLOURS5)]) for c, p in zip(cols, per[3:]))
      and len({p[5] % len(LOOK_COLOURS5) for p in per[3:]}) == 3 and all(p[4][0].size[0] <= ST.PLACE_SHOT_LONG_SIDE for p in per[3:]),
      cols)
# 3. Clicky's windows are hidden during the try's look and back after
ev = EV5[:]
check("R5 Clicky's bubble is hidden for the try's look and restored after it",
      "look" in ev and "hide" in ev[:ev.index("look")] and "restore" in ev[ev.index("look"):], ev)
# 4. a see-through target: the look's proof decides
SEE5 = _dc5.replace(WIN5, depth=32)
typed, gem = write5([hns["TEXT_PLAN"]], SEE5, owner=999, name_fails=True)
check("R5 see-through target, fallback with a compositor running (not proven) → nothing typed, nothing asked, no image",
      typed == [] and gem.calls == [] and not IMGS4b and FL.NOT_CHECKED_LINE in HB.sm._explanation, (typed, len(gem.calls)))
check("R5 ...and the target check still took just its one look", len(LOOKS5) == 1 and FRESH5 == [], (LOOKS5, FRESH5))
typed, gem = write5([hns["TEXT_PLAN"]], SEE5, owner=None)
check("R5 see-through target, no compositor (X draws it opaque: proven) → typed", len(typed) == 1, typed)
typed, gem = write5([NEED4, hns["TEXT_PLAN"]], SEE5, owner=999)
check("R5 see-through target on the own-pixels path (proven) → typed, its screenshot cut from that look",
      len(typed) == 1 and len(IMGS4b) == 1 and len(LOOKS5) == 1, (typed, len(IMGS4b), LOOKS5))
tc_ = run(PC.check_target(WIN5.client_id, WIN5.pid, src5(SEE5, 999, True)))
check("R5 check_target: see-through, not proven → unchecked, the look is on the result (not sendable for typing)",
      tc_.verdict == PK.UNCHECKED and not tc_.may_type and tc_.shot is not None, tc_)
tc_ = run(PC.check_target(WIN5.client_id, WIN5.pid, src5(xt(60, "Sign in - My Bank"), None)))
check("R5 check_target: a private title ends the check before any look (no shot)", tc_.private and tc_.shot is None)
# 5. the user's rule (R5): hide Clicky's windows for the try's look only when one of them covers the target
asyncio.set_event_loop(HB.loop)  # the check_target checks above ran their own loops
real_overlaps5 = ovl.overlaps
AREAS5 = []
def covers5(answer):
    def f(*area):
        AREAS5.append(area)
        if isinstance(answer, Exception): raise answer
        return answer
    return f
ovl.overlaps = covers5(False); AREAS5.clear()
t0 = _t4.monotonic(); typed, gem = write5([hns["TEXT_PLAN"]]); took5 = _t4.monotonic() - t0
check("R5 hide rule: nothing of Clicky's over the target → the look runs at once (no hide, no restore)",
      len(typed) == 1 and "look" in EV5 and "hide" not in EV5 and "restore" not in EV5, EV5)
check("R5 hide rule: the overlap was asked about the target window's on-screen area",
      AREAS5 and all(len(a) == 4 for a in AREAS5), AREAS5)
ovl.overlaps = covers5(True)
typed, gem = write5([NEED4, hns["TEXT_PLAN"]])
ev = EV5[:]
check("R5 hide rule: the bubble covers the target → hidden for the look, back after, the shot still cut from it",
      len(typed) == 1 and ev.index("hide") < ev.index("look") < ev.index("restore") and len(IMGS4b) == 1 and FRESH5 == [], ev)
ovl.overlaps = covers5(RuntimeError("geometry unreadable"))
typed, gem = write5([hns["TEXT_PLAN"]])
check("R5 hide rule: overlap can't be told → hidden (a clean screenshot)", "hide" in EV5[:EV5.index("look")], EV5)
ovl.overlaps = real_overlaps5
# the real Overlay.overlaps: whole windows on screen now, shadow included; hidden windows never count
ovl.update_bubble_text("an answer"); ovl.show_bubble(); HB.app.processEvents()
g = ovl._bubble.frameGeometry()
far = (g.x() + g.width() + 400, g.y() + g.height() + 400, 50, 50)
check("R5 Overlay.overlaps: an area inside the shown bubble's window → True; one far from every Clicky window → False",
      ovl._bubble.isVisible() and ovl.overlaps(g.x() + 2, g.y() + 2, 10, 10) and not ovl.overlaps(*far), (g.getRect(), far))
check("R5 Overlay.overlaps: the bubble's shadow edge counts (its whole window, not just the card)",
      ovl.overlaps(g.x(), g.y(), 1, 1) and not ovl._bubble.card_rect().contains(g.x(), g.y()), (g.getRect(), ovl._bubble.card_rect().getRect()))
ovl.hide_bubble(); HB.app.processEvents()
check("R5 Overlay.overlaps: a hidden bubble doesn't count", not ovl.overlaps(g.x() + 2, g.y() + 2, 10, 10))
ovl.restore_bubble(); HB.app.processEvents()
check("R5 Overlay.overlaps: reading it shows, hides or focuses nothing (the bubble is as it was)", ovl._bubble.isVisible())
ovl.dismiss(); HB.app.processEvents()
check("R5 the hide wait is a named constant, 0.15 s in production", ST.HIDE_FOR_LOOK_S == 0.15)
PC.look, PC.Sources, PC.OCR_CHECK = real_look5, real_src5, real_ocr5
ST.check_target, ST.cleared_region, ST.cleared_screens = saved5
ovl.hide_bubble, ovl.restore_bubble = saved_ov5
D.Door._seal = real_seal_m
check("R5: the look, the sources, the OCR step and the door are back as they were",
      PC.look is real_look5 and PC.OCR_CHECK is ocr_fail and D.Door._seal is real_seal_m)


# ---------------------------------------------------------------- B3R R9: the fresh-session re-review's fixes
# 1. fill_slot keeps both prompts' kinds: screen text can't be filled into a prompt and come out as Clicky's own
screen9 = G.prompt(G.cleared("long screen text " * 8))
filled9 = G.fill_slot(G.prompt(G.fixed("hello {S}")), "{S}", screen9)
check("R9 fill_slot: a prompt filled with a screen-text prompt records both kinds",
      G._kinds_of(filled9) == frozenset({G.FixedText.kind, G.SCREEN_KIND}), G._kinds_of(filled9))
check("R9 fill_slot: that prompt is refused as a system prompt part", raises(lambda: G.system_prompt(filled9), G.Refused))
check("R9 fill_slot: and refused as a history answer", raises(lambda: G.check_request(
    GeminiRequest(user_prompt=G.user_words("q"), history=[ConversationTurn(G.user_words("a"), filled9)]), SP), G.Refused))
ok9 = G.fill_slot(G.prompt(G.fixed("hi {S}")), "{S}", G.prompt(G.fixed("there")))
check("R9 fill_slot: two prompts of Clicky's own text still make a system prompt", type(G.system_prompt(ok9)) is G.SystemPrompt)
# 2. gate types made around the key, or retyped, are refused
forged_text = str.__new__(G.FixedText, "made around the key")
class _S9(str): pass
swapped = _S9("retyped"); swapped.__class__ = G.UserWords
made9 = G.cleared("a gate-made cleared text"); made9.__class__ = G.FixedText
for what, v in [("str.__new__ fixed text", forged_text), ("a __class__-swapped str", swapped),
                ("a gate text retyped to another gate type", made9)]:
    check(f"R9 the door refuses {what} as the prompt",
          raises(lambda v=v: G.check_request(GeminiRequest(user_prompt=v), SP), G.Refused))
    check(f"R9 the helpers refuse {what}", raises(lambda v=v: G.trim(v), G.Refused) and raises(lambda v=v: G.prompt(v), G.Refused))
check("R9 system_prompt refuses a forged fixed text", raises(lambda: G.system_prompt(forged_text), G.Refused))
check("R9 a forged system prompt is refused", raises(lambda: G.check_request(
    GeminiRequest(user_prompt=G.user_words("q")), str.__new__(G.SystemPrompt, "x")), G.Refused))
fm9 = str.__new__(G.ModelText, "x"); fm9._origin = G._new_serial()
check("R9 a forged model text carrying a passed serial isn't from this session", not G.from_this_session(fm9))
raw9 = bytes.__new__(G.ClearedImage, b"\xff\xd8 raw screen bytes")
check("R9 the door refuses a ClearedImage made around the key (bytes.__new__)", raises(lambda: G.check_request(
    GeminiRequest(user_prompt=G.user_words("q"), images=[LabeledImage(raw9, G.fixed("screen"))]), SP), G.Refused))
good9 = G.encode(G.from_mask(Image.new("RGB", (8, 8), (9, 9, 9)), (0, 0), True))
checked9, _ = G.check_request(GeminiRequest(user_prompt=G.user_words("q"), images=[LabeledImage(good9, G.fixed("screen"))]), SP)
check("R9 a gate-encoded image is still accepted", checked9.images[0].data is good9)
check("R9 ordinary gate text still passes the door", G.check_request(GeminiRequest(user_prompt=G.prompt(G.fixed("a"), G.user_words("b"))), SP)[0].user_prompt == "ab")
check("R9 a copy or pickle of gate text is still plain (refused)", raises(lambda: G.check_request(
    GeminiRequest(user_prompt=copy.copy(G.user_words("x"))), SP), G.Refused))
# 3. the scan: the gate's private tables can't be reached from clicky/ (planted cases above), and none is today
priv9 = sorted(w for r, f, w in SCAN["names"] if w.split(".")[-1].startswith("_") and "_KEY" not in w)
check("R9 scan: no gate-private table or attribute is used anywhere in clicky/", not priv9, priv9)
check("R9 scan: no __new__ or __class__ change in clicky/", not [d for d in SCAN["dynamic"] if "__new__" in d[2] or "__class__" in d[2]])

if not all(PASS):
    print("WHY the two 'approved sites' checks: of six flagged call sites, spots 1, 5 and 6 were approved on 2026-12-22; spots 2, 3 and 4 are still not approved")
    print("WHY One line added since (`_sensitive_spans` in `privacy/ocr.py`) is also flagged and not reviewed")

print(f"{sum(PASS)}/{len(PASS)} passed")

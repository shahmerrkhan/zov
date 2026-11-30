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

D._LENIENT = False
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
GM._ACCEPT_UNSEALED = WS._ACCEPT_UNSEALED = False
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
GM._ACCEPT_UNSEALED = WS._ACCEPT_UNSEALED = True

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
dec = run(LEN.decide_length(f"explain this in detail, my iban is {IBAN} and my password", "vision", D.Door(lambda: p_len), "f", "s", L()))
check("length judge: the request went through the door sealed", p_len.got and p_len.got[-1][2])
check("length judge: a spoken IBAN is [hidden]", IBAN not in last_prompt(p_len) and "[hidden]" in last_prompt(p_len))
check("length judge: 'password' in the transcript is left alone", "my password" in last_prompt(p_len))
check("length judge: still decides from the reply", dec.decided_by == "fast")

# name reply
p_name = Rec('{"kind": "name", "name": "Sam"}')
hist = [ConversationTurn(G.user_words("hi"), ans("hello"))]
nr = run(NAME.read_name_reply(f"I'm Sam, card {CARD}", hist, D.Door(lambda: p_name), "f", "s", L()))
check("name reply: the request went through the door sealed, history as model text", p_name.got[-1][2] and nr.kind == NAME.NAME)
check("name reply: a planted card number is [hidden]", CARD not in last_prompt(p_name))
bad_nr = run(NAME.read_name_reply("Sam", [ConversationTurn(G.user_words("hi"), "hello")], D.Door(lambda: p_name), "f", "s", L()))
check("name reply: a hand-built history answer is refused (nothing sent, reply unknown)",
      len(p_name.got) == 1 and bad_nr.kind == NAME.UNKNOWN)

# search query
p_q = Rec('"best pizza nyc".')
q, by_model = run(SQ.write_search_query(D.Door(lambda: p_q), "f", f"best pizza, card {CARD}", []))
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
check("Write prompt: the whole prompt is gate text", isinstance(F._prompt("d", "r", NOTES_T, [box("Notes")], []), G.Prompt))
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
check("name fill keeps the piece's type", type(filled) is G.ModelText and filled == "Hi Sam" and G.from_this_session(filled))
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

D._LENIENT = True

print(f"{sum(PASS)}/{len(PASS)} passed")

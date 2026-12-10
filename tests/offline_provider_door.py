"""The provider door with an ordered list of named providers (plan-providers step 2, llm/door.py).

Fake providers only: no key, no network, no screen. Shows that
- Gemini-only behaviour is unchanged (a door built the old way: one provider, no names),
- a client that doesn't declare CHECKS_SEAL is refused before anything is sent,
- an image goes only to a client declared TAKES_IMAGES (Groq and OpenRouter default to not),
- every provider gets the same sealed, checked copy (the same blacked-out image, the same D7 pass)."""
import asyncio, os, sys
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from PIL import Image
from google.genai import types
from clicky.privacy import gate as G
from clicky.llm import door as D, gemini as GM
from clicky.llm.gemini import GeminiRequest, LabeledImage
from clicky.llm.providers import base, errors

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

def run(coro): return asyncio.run(coro)

def raises(fn, exc=Exception):
    try:
        fn()
    except exc:
        return True
    except Exception:
        return False
    return False

KEY = "AIza" + "A" * 35
SPD = G.plain_system_prompt("you are clicky.")
PX = G.from_mask(Image.new("RGB", (64, 48), (5, 5, 5)), (0, 0), True)

def text_req():
    return GeminiRequest(user_prompt=G.prompt(G.fixed("q: "), G.user_words(f"my key {KEY}")))

def image_req():
    return GeminiRequest(user_prompt=G.prompt(G.fixed("q: "), G.user_words(f"my key {KEY}")),
                         images=[LabeledImage(G.encode(PX), G.fixed("screen1"))])

class Fake:
    """Records what it was handed and whether the door had sealed it. Subclasses set the declaration."""
    def __init__(self, reply="an answer"):
        self.got, self.reply, self.closed = [], reply, 0
    async def generate_text(self, request, system_prompt, model, thinking_level, max_output_tokens=1024):
        self.got.append((request, system_prompt, G.is_sealed(request, system_prompt)))
        return self.reply
    async def stream_response(self, request, system_prompt, model, thinking_level):
        self.got.append((request, system_prompt, G.is_sealed(request, system_prompt)))
        yield GM.GeminiReply(text="Hello")
        yield GM.GeminiReply(text="Hello there", finish_reason=types.FinishReason.STOP)
    async def warm_up(self, model): return True
    async def aclose(self): self.closed += 1

class OldGemini(Fake):  # how every older suite builds its provider: CHECKS_SEAL only (it knows no image flag)
    CHECKS_SEAL = True
class Groq(Fake):  # declared the way a new client will be, text only until the image test passes
    CHECKS_SEAL = True
    TAKES_IMAGES = False
class OpenRouter(Fake):
    CHECKS_SEAL = True
class SeeingGroq(Fake):
    CHECKS_SEAL = True
    TAKES_IMAGES = True
class Silent(Fake):  # does not declare anything
    pass

async def collect(stream):
    out = []
    async for r in stream:
        out.append(r)
    return out

# ============ 1. Gemini only: a door built the old way behaves as before
old = OldGemini()
door = D.Door(lambda: old)
check("old door: the only provider is gemini", door.names() == ["gemini"])
out = run(door.generate_text(text_req(), SPD, "m", "low"))
sent, sp, sealed = old.got[-1]
check("old door: a text request reaches the provider sealed, key hidden", sealed and KEY not in sent.user_prompt and "[hidden]" in sent.user_prompt)
check("old door: the reply is model text from this session", type(out) is G.ModelText and G.from_this_session(out) and out == "an answer")
run(door.generate_text(image_req(), SPD, "m", "low"))
sent, sp, sealed = old.got[-1]
check("old door: an image still reaches a provider that has no image flag (the Gemini slot)", sealed and len(sent.images) == 1)
replies = run(collect(door.stream_response(image_req(), SPD, "m", "low")))
check("old door: stream_response with an image streams model text", replies[-1].text == "Hello there" and type(replies[-1].text) is G.ModelText and old.got[-1][2])
check("old door: takes_images('gemini') is true", door.takes_images("gemini"))
check("old door: no provider -> 'no model provider', as before", raises(lambda: run(D.Door(lambda: None).generate_text(text_req(), SPD, "m", "low")), RuntimeError))
check("old door: no provider -> no names", D.Door(lambda: None).names() == [])
check("old door: an undeclared Gemini slot is refused, nothing sent (as before)",
      raises(lambda: run(D.Door(lambda: Silent()).generate_text(text_req(), SPD, "m", "low")), G.Refused))
check("old door: the real GeminiClient class declares both flags", GM.GeminiClient.CHECKS_SEAL is True and GM.GeminiClient.TAKES_IMAGES is True)
run(door.aclose())
check("old door: aclose closes the provider", old.closed == 1)

# ============ 2. the chain: order, names, missing keys
groq, orr, gem = Groq(), OpenRouter(), OldGemini()
chain = D.Door(lambda: gem, providers=lambda: [("groq", groq), ("openrouter", orr)])
check("chain: groq, openrouter, then gemini last", chain.names() == ["groq", "openrouter", "gemini"])
check("chain: a provider with no key (None) is skipped", D.Door(lambda: gem, providers=lambda: [("groq", None), ("openrouter", orr)]).names() == ["openrouter", "gemini"])
check("chain: no gemini slot -> the others only", D.Door(lambda: None, providers=lambda: [("groq", groq)]).names() == ["groq"])
run(chain.generate_text(text_req(), SPD, "m", "low", provider="groq"))
check("chain: a named provider gets the call", len(groq.got) == 1 and not orr.got and not gem.got)
run(chain.generate_text(text_req(), SPD, "m", "low"))
check("chain: no name goes to gemini, as before", len(gem.got) == 1 and len(groq.got) == 1)
run(chain.generate_text(text_req(), SPD, "m", "low", provider="gemini"))
check("chain: 'gemini' by name is the same slot", len(gem.got) == 2)
out = run(chain.generate_text(text_req(), SPD, "m", "low", provider="openrouter"))
check("chain: a named provider's reply is model text from this session", type(out) is G.ModelText and G.from_this_session(out))
replies = run(collect(chain.stream_response(text_req(), SPD, "m", "low", provider="groq")))
check("chain: a named provider streams model text, sealed", replies[-1].text == "Hello there" and type(replies[-1].text) is G.ModelText and groq.got[-1][2])
n = door.refused
for label, mk in [("an unknown name", lambda: chain.generate_text(text_req(), SPD, "m", "low", provider="cerebras")),
                  ("a repeated name", lambda: D.Door(lambda: gem, providers=lambda: [("groq", groq), ("groq", orr)]).generate_text(text_req(), SPD, "m", "low", provider="groq")),
                  ("the reserved name 'gemini' as an extra", lambda: D.Door(lambda: gem, providers=lambda: [("gemini", groq)]).generate_text(text_req(), SPD, "m", "low", provider="gemini"))]:
    before = (len(groq.got), len(orr.got), len(gem.got))
    check(f"chain: {label} is refused, nothing sent",
          raises(lambda: run(mk()), errors.UnknownProvider) and (len(groq.got), len(orr.got), len(gem.got)) == before)
check("chain: those refusals are gate.Refused too (existing handlers catch them)", issubclass(errors.ProviderRefused, G.Refused))
check("chain: the refusals were counted", chain.refused >= 1)

# ============ 3. an undeclared provider is refused before any byte leaves
for label, cls in [("no declaration", Silent), ("CHECKS_SEAL = False", type("F", (Fake,), {"CHECKS_SEAL": False})),
                   ("CHECKS_SEAL = 'yes' (not exactly True)", type("S", (Fake,), {"CHECKS_SEAL": "yes"}))]:
    p = cls()
    d = D.Door(lambda: gem, providers=lambda: [("groq", p)])
    before = len(gem.got)
    check(f"undeclared ({label}): generate_text refused, nothing sent",
          raises(lambda: run(d.generate_text(text_req(), SPD, "m", "low", provider="groq")), errors.UndeclaredProvider) and not p.got)
    check(f"undeclared ({label}): stream_response refused, nothing sent",
          raises(lambda: run(collect(d.stream_response(text_req(), SPD, "m", "low", provider="groq"))), errors.UndeclaredProvider) and not p.got)
    check(f"undeclared ({label}): an image request is refused too", raises(lambda: run(d.generate_text(image_req(), SPD, "m", "low", provider="groq")), G.Refused) and not p.got)
    check(f"undeclared ({label}): it is not usable for images either", not d.takes_images("groq"))
inst = Silent()
inst.CHECKS_SEAL = True  # set on the object, not the class: doesn't count
d = D.Door(lambda: gem, providers=lambda: [("groq", inst)])
check("undeclared: a flag set on the instance (not the class) is refused", raises(lambda: run(d.generate_text(text_req(), SPD, "m", "low", provider="groq")), errors.UndeclaredProvider) and not inst.got)
d0 = D.Door(lambda: gem, providers=lambda: [("groq", Silent())])
check("undeclared: counted as refused", (lambda: (raises(lambda: run(d0.generate_text(text_req(), SPD, "m", "low", provider="groq"))), d0.refused)[1])() == 1)

# ============ 4. an image goes only to a provider declared image-capable
g1, o1 = Groq(), OpenRouter()
d = D.Door(lambda: gem, providers=lambda: [("groq", g1), ("openrouter", o1)])
check("images: the defaults for groq and openrouter are not image-capable", not d.takes_images("groq") and not d.takes_images("openrouter"))
check("images: gemini is image-capable", d.takes_images("gemini"))
check("images: an unknown name is not image-capable", not d.takes_images("cerebras"))
for name, p in [("groq", g1), ("openrouter", o1)]:
    check(f"images: {name} gets text", run(d.generate_text(text_req(), SPD, "m", "low", provider=name)) == "an answer" and len(p.got) == 1)
    check(f"images: generate_text with an image to {name} is blocked, nothing sent",
          raises(lambda: run(d.generate_text(image_req(), SPD, "m", "low", provider=name)), errors.ImagesNotAllowed) and len(p.got) == 1)
    check(f"images: stream_response with an image to {name} is blocked, nothing sent",
          raises(lambda: run(collect(d.stream_response(image_req(), SPD, "m", "low", provider=name))), errors.ImagesNotAllowed) and len(p.got) == 1)
check("images: the block is a gate.Refused and counted", issubclass(errors.ImagesNotAllowed, G.Refused) and d.refused >= 4)
for label, cls in [("TAKES_IMAGES = 'yes' (not exactly True)", type("Y", (Fake,), {"CHECKS_SEAL": True, "TAKES_IMAGES": "yes"}))]:
    p = cls()
    dd = D.Door(lambda: gem, providers=lambda: [("groq", p)])
    check(f"images: {label} is blocked", raises(lambda: run(dd.generate_text(image_req(), SPD, "m", "low", provider="groq")), errors.ImagesNotAllowed) and not p.got)
inst = Groq()
inst.TAKES_IMAGES = True  # on the object, not the class: doesn't count
dd = D.Door(lambda: gem, providers=lambda: [("groq", inst)])
check("images: a flag set on the instance is blocked", raises(lambda: run(dd.generate_text(image_req(), SPD, "m", "low", provider="groq")), errors.ImagesNotAllowed) and not inst.got)
see = SeeingGroq()
dd = D.Door(lambda: gem, providers=lambda: [("groq", see)])
check("images: a class that declares TAKES_IMAGES is image-capable", dd.takes_images("groq"))
run(dd.generate_text(image_req(), SPD, "m", "low", provider="groq"))
sent, sp, sealed = see.got[-1]
check("images: an image-capable provider gets the image, sealed", sealed and len(sent.images) == 1 and type(sent.images[0].data) is G.ClearedImage)
n = len(gem.got)
run(d.generate_text(image_req(), SPD, "m", "low", provider="gemini"))
check("images: gemini still gets images", len(gem.got) == n + 1 and len(gem.got[-1][0].images) == 1)

# ============ 5. every provider gets the same sealed copy
a, b, c = SeeingGroq(), SeeingGroq(), OldGemini()
d = D.Door(lambda: c, providers=lambda: [("groq", a), ("openrouter", b)])
run(d.generate_text(image_req(), SPD, "m", "low", provider="groq"))
first, first_sp, _ = a.got[-1]
run(d.generate_text(first, first_sp, "m", "low", provider="openrouter"))  # the router's hand-back: already sealed
run(d.generate_text(first, first_sp, "m", "low"))
second, third = b.got[-1][0], c.got[-1][0]
check("same copy: the sealed request is handed to every provider unchanged (same object)", second is first and third is first)
check("same copy: one serial for all of them", G.serial_of(first) == G.serial_of(second) == G.serial_of(third) and G.serial_of(first))
check("same copy: the same system prompt object", b.got[-1][1] is first_sp and c.got[-1][1] is first_sp)
check("same copy: the key is hidden in what every provider got", all(KEY not in r.user_prompt and "[hidden]" in r.user_prompt for r in (first, second, third)))
check("same copy: the same cleared image bytes everywhere", first.images[0].data == second.images[0].data == third.images[0].data and type(third.images[0].data) is G.ClearedImage)
e1, e2 = SeeingGroq(), OldGemini()
d = D.Door(lambda: e2, providers=lambda: [("groq", e1)])
run(d.generate_text(image_req(), SPD, "m", "low", provider="groq"))
run(d.generate_text(image_req(), SPD, "m", "low"))
check("same copy: two separate calls give the same checked content (image bytes and prompt)",
      e1.got[-1][0].images[0].data == e2.got[-1][0].images[0].data and e1.got[-1][0].user_prompt == e2.got[-1][0].user_prompt)
n = len(e1.got) + len(e2.got)
check("same copy: a plain-string prompt is refused for a named provider too, nothing sent",
      raises(lambda: run(d.generate_text(GeminiRequest(user_prompt="q"), SPD, "m", "low", provider="groq")), G.Refused) and len(e1.got) + len(e2.got) == n)
check("same copy: a raw (not gate-made) image is refused for a named provider too, nothing sent",
      raises(lambda: run(d.generate_text(GeminiRequest(user_prompt=G.user_words("q"), images=[LabeledImage(b"\xff\xd8", G.fixed("s"))]), SPD, "m", "low", provider="groq")), G.Refused)
      and len(e1.got) + len(e2.got) == n)

# ============ 6. closing and warm-up
x, y, z = Groq(), OpenRouter(), OldGemini()
class Bad(Groq):
    async def aclose(self): raise OSError("boom")
d = D.Door(lambda: z, providers=lambda: [("groq", Bad()), ("openrouter", y), ("none", None)])
run(d.aclose())
check("aclose: every provider is closed even when one fails", y.closed == 1 and z.closed == 1)
check("warm_up is still the Gemini slot's", run(D.Door(lambda: z, providers=lambda: [("groq", x)]).warm_up("m")) is True and not x.got)

print(f"{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)

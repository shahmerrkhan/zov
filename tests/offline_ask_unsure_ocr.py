"""Which hidden spots may be offered to the user ("Send it" / "Keep hidden"): only the unsure ones, never one
that is, or touches, something hidden for a clear reason. And offering changes nothing in the picture. Made-up
OCR lines through the real check (no tesseract, no screen, no network)."""
import os, sys, time
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from PIL import Image
from clicky.privacy import check as C
from clicky.privacy import ocr as O

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

SIZE = (800, 600)
LINES = []
O._read_cells = lambda image, deadline, picture=False: (
    [O._Line(t, (x, y, w, 14), conf, (i, 0)) for i, (t, x, y, w, conf) in enumerate(LINES)], [], [], [])

def lines(*rows):
    """(text, x, y, confidence) each; 200 px wide."""
    LINES[:] = [(t, x, y, 200, conf) for t, x, y, conf in rows]

def region(*rows):
    lines(*rows)
    return O.check_region(Image.new("RGB", SIZE, "white"), time.monotonic() + 30, picture=True)

def reasons(r):
    return [a[1] for a in r.asks]

r = region(("blur gr xq", 40, 100, 40))
check("an unreadable line is offered", reasons(r) == [O.ASK_FAINT] and r.asks[0][0] in r.boxes, r)
r = region(("Bus 4410 leaves 08:15", 40, 100, 70))
check("a doubtful line with 4 digits is offered", reasons(r) == [O.ASK_UNSURE], r)
r = region(("total 17 28 39 40 51 62 units", 40, 100, 90))
check("a long unlisted number is offered", reasons(r) == [O.ASK_NUMBER], r)
check("a clear line is neither hidden nor offered", not region(("hello there", 40, 100, 95)).boxes)

for name, text, conf in (("a card number", "4111 1111 1111 1111", 70), ("a faint card number", "4111 1111 1111 1111", 40),
                         ("an API key", "sk-proj-abcdefghijklmnopqrstuvwx123456", 70),
                         ("a listed word", "password hunter2 4410", 70), ("a faint listed word", "online banking", 40),
                         ("a misspelled listed word", "passwrd 4410", 70), ("password dots", "••••••••", 40)):
    r = region((text, 40, 100, conf))
    check(f"no offer: {name}", r.boxes and not r.asks, r.asks)

r = region(("online banking", 40, 100, 40), ("xq9 gr blur", 40, 130, 40))
check("no offer: an unreadable line under a faint sensitive label", r.boxes and not r.asks, r.asks)
r = region(("4111 1111 1111 1111", 40, 100, 95), ("xq9 gr blur", 40, 116, 40))
check("no offer: an unsure spot touching a card number's box", len(r.boxes) >= 2 and not r.asks, r)
r = region(("4111 1111 1111 1111", 40, 100, 95), ("xq9 gr blur", 40, 400, 40))
check("an unsure spot far from the card is still offered", reasons(r) == [O.ASK_FAINT], r)

# ---- the one-picture check: caller's boxes and private areas drop offers; the picture is as before
lines(("blur gr xq", 40, 100, 40), ("zzz qq vv", 40, 400, 40))
image = Image.effect_noise(SIZE, 60).convert("RGB")
p = O.check_picture(image)
check("picture: both spots offered", len(p.asks) == 2 and all(a[1] is None for a in p.asks), p.asks)
check("picture: offered spots are blacked", all(set(p.image.crop(b).getdata()) == {(0, 0, 0)} for b, *_ in p.asks))
hint = (30, 90, 40, 20)
q = O.check_picture(image, (hint,))
check("picture: a spot touching a private field's box is not offered", [a[0][1] > 300 for a in q.asks] == [True], q.asks)
check("picture: its pixels are the hidden ones plus that field",
      q.spots == p.spots + 1 and set(q.image.crop((30, 90, 70, 110)).getdata()) == {(0, 0, 0)})

# ---- the old look: asks carry the painted mask; windows above and private windows drop or cut them
def verdict(frame, box, kind=C.CLEAR):
    return C.Verdict(frame, frame, kind, box=box)

real = O.check_region
found = []
O.check_region = lambda pixels, deadline, browser=False, picture=False: found.pop(0) if found else O.Region()
def screen(look, *regions):
    found[:] = regions
    O.clear_cache()
    return O.check_screen(image, look)

spot = ((100, 100, 200, 30), O.ASK_FAINT, (106, 106, 188, 18))
unsure = O.Region(boxes=(spot[0],), rules=("unreadable spot",), asks=(spot,))
one = C.Look(verdicts=(verdict(1, (0, 0, *SIZE)),))
s = screen(one, unsure)
check("old look: offered, with the mask it painted",
      [(a[0], a[1].size, a[2]) for a in s.asks] == [((100, 100, 300, 130), (200, 30), O.ASK_FAINT)], s.asks)
check("old look: a whole hidden window offers nothing",
      not screen(one, O.Region(boxes=(spot[0],), strong="password dots", asks=(spot,))).asks)
covered = C.Look(verdicts=(verdict(1, (0, 0, *SIZE)), verdict(2, (305, 90, 100, 60), C.PRIVATE)))
check("old look: a spot beside a private window (its margin) is not offered", not screen(covered, unsure).asks)
away = C.Look(verdicts=(verdict(1, (0, 0, *SIZE)), verdict(2, (500, 400, 100, 60), C.PRIVATE)))
check("old look: a private window elsewhere changes nothing", len(screen(away, unsure).asks) == 1)
over = C.Look(verdicts=(verdict(1, (0, 0, *SIZE)), verdict(2, (250, 90, 100, 60))))
s = screen(over, O.Region(), unsure)
check("old look: under a clear window only the visible pixels are in the mask",
      len(s.asks) == 1 and s.asks[0][1].getpixel((10, 10)) == 255 and s.asks[0][1].getpixel((180, 10)) == 0, s.asks)

print(f"{sum(PASS)}/{len(PASS)} passed")

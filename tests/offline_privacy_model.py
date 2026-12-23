"""The local model next to the hiding rules (`privacy/pii.py`): what either finds is blacked, and the rules
still run when the model is missing, crashes, hangs or runs out of time. A fake helper process and a faked
read for most of it; the real model too where it is installed. Made-up words and images; no screen, no
network."""
import logging, os, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from PIL import Image, ImageDraw
from clicky.privacy import ocr as O
from clicky.privacy import pii as P

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

class Catch(logging.Handler):
    lines = []
    def emit(self, record):
        self.lines.append(record.getMessage())
logging.getLogger("clicky").addHandler(Catch())
logging.getLogger("clicky").setLevel(logging.DEBUG)

# ---------------------------------------------------------------- the fake helper
TMP = Path(tempfile.mkdtemp(prefix="clicky-pii-test-"))
FAKE = TMP / "helper.py"
FAKE.write_text('''import json, sys, time
from pathlib import Path
here = Path(sys.argv[1])
with open(here / "starts", "a") as f:
    f.write("x")
for line in sys.stdin:
    q = json.loads(line)
    mode = (here / "mode").read_text()
    if q["words"] and mode == "crash":
        sys.exit(3)
    if q["words"] and mode == "error":
        print(json.dumps({"error": "ImportError"}), flush=True); sys.exit(1)
    if q["words"] and mode == "garbage":
        print("not json", flush=True); continue
    if q["words"] and mode == "slow":
        time.sleep(30)
    boxes = [box for text, box in q["words"] if "zq" in text]
    print(json.dumps({"id": q["id"], "boxes": boxes}), flush=True)
    if mode == "leave":
        sys.exit(0)
''')
REAL_WORKER, REAL_DIR = P.WORKER, P.MODEL_DIR
MODELS = TMP / "model"
MODELS.mkdir()
for name in P.FILES:
    (MODELS / name).write_text("x")
P.WORKER, P.MODEL_DIR = FAKE, MODELS

def mode(name, fresh=True):
    if fresh:
        P.stop()
        P._failed_at = None
        (MODELS / "starts").write_text("")
    (MODELS / "mode").write_text(name)
def starts():
    return len((MODELS / "starts").read_text())
def soon(s=20.0):
    return time.monotonic() + s

WORDS = [("Weekly", (10, 10, 50, 12)), ("zqhunter2", (70, 10, 60, 12))]

# ---------------------------------------------------------------- asking it
mode("ok")
check("a hit comes back as its box", P.find(WORDS, soon()) == [(70, 10, 60, 12)])
first = P._proc
check("the next question uses the same helper", P.find(WORDS, soon()) == [(70, 10, 60, 12)] and P._proc is first
      and starts() == 1, starts())
check("no words: nothing asked", P.find([], soon()) == [] and starts() == 1)
P.stop()
check("stop ends the helper", first.poll() is not None)

mode("leave")
P.find(WORDS, soon()); first = P._proc; first.wait(5)
check("a helper that had gone (idle) is started again", P.find(WORDS, soon()) == [(70, 10, 60, 12)]
      and starts() == 2, starts())

for kind in ("crash", "error", "garbage"):
    mode(kind)
    check(f"{kind}: no answer, and no error raised", P.find(WORDS, soon()) is None)
    n = starts()
    check(f"{kind}: not started again straight away", P.find(WORDS, soon()) is None and starts() == n, starts())
    mode("ok", fresh=False)
    P._failed_at -= P.COOLDOWN_S
    check(f"{kind}: tried again later", P.find(WORDS, soon()) == [(70, 10, 60, 12)])

mode("slow")
began = time.monotonic()
got = P.find(WORDS, soon(P.RESERVE_S + 1.0))
took = time.monotonic() - began
check("a slow model is given up on, leaving the look its last seconds", got is None and 0.5 < took < 2.5,
      round(took, 2))
mode("slow")
began = time.monotonic()
check("no time left: not waited for at all", P.find(WORDS, soon(P.RESERVE_S - 1)) is None
      and time.monotonic() - began < 0.5 and starts() == 0)
mode("slow")
began = time.monotonic()
check("a cancelled look stops waiting", P.find(WORDS, soon(), lambda: True) is None
      and time.monotonic() - began < 1.0)

mode("ok")
P.MODEL_DIR = TMP / "nothing"
check("no model installed: no boxes, no helper", P.find(WORDS, soon()) == [] and P._proc is None and starts() == 0)
P.warm()
check("no model installed: warming up starts nothing", P._proc is None)
P.MODEL_DIR = MODELS
P.warm()
check("warming up starts the helper", P._proc is not None and P._proc.poll() is None)
check("... and the next question is answered by it", P.find(WORDS, soon()) == [(70, 10, 60, 12)] and starts() == 1)

check("nothing read from the screen is logged", not [li for li in Catch.lines if "zqhunter2" in li or "Weekly" in li])

# ---------------------------------------------------------------- next to the rules
# One strip of writing; the read is faked: a card number the rules know, and a word only the model knows.
IMAGE = Image.new("RGB", (400, 60), "white")
ImageDraw.Draw(IMAGE).text((20, 22), "4111 1111 1111 1111      zqhunter2", fill="black")

def fake_read(sheet, lang, psm, deadline):
    top = O.BAND_GAP_PX + 2
    card = [O.Word(t, (O.SIDE_PX + 10 + i * 30, top, 25, 10), 96.0, (1, 1, 1))
            for i, t in enumerate(("4111", "1111", "1111", "1111"))]
    return card + [O.Word("zqhunter2", (O.SIDE_PX + 250, top, 60, 10), 96.0, (2, 1, 1))]
O.read = fake_read

def region():
    O.clear_cache()
    return O.check_region(IMAGE, soon())
def black_at(boxes, x):
    return any(bx <= x < bx + bw for bx, _, bw, _ in boxes)

P.MODEL_DIR = TMP / "nothing"
rules = region()
check("rules alone black the card, not the other word", black_at(rules.boxes, 40) and not black_at(rules.boxes, 270)
      and not rules.rules_only, rules.boxes)
P.MODEL_DIR = MODELS
mode("ok")
both = region()
check("with the model, what either finds is blacked", black_at(both.boxes, 40) and black_at(both.boxes, 270)
      and set(rules.boxes) <= set(both.boxes), both.boxes)
check("... under its own rule name, and the answer is whole", O.MODEL_RULE in both.rules and not both.rules_only)
check("... and is never offered to be shown", not [a for a in both.asks if black_at([a[0]], 270)])
for kind in ("crash", "slow"):
    mode(kind)
    O.clear_cache()
    found = O.check_region(IMAGE, soon(P.RESERVE_S + 1.0))
    check(f"model {kind}: the rules' boxes, unchanged", found.boxes == rules.boxes and found.rules == rules.rules,
          found.boxes)
    check(f"model {kind}: marked as rules only", found.rules_only)

mode("crash")
O.clear_cache()
_, cached = O._cached_region(5, IMAGE, soon(), False)
mode("ok")
found, cached = O._cached_region(5, IMAGE, soon(), False)
check("a rules-only answer isn't kept: the next look asks the model", not cached and black_at(found.boxes, 270))
_, cached = O._cached_region(5, IMAGE, soon(), False)
check("a whole answer is kept", cached)

O.clear_cache(); mode("ok")
picture = O.check_picture(IMAGE, deadline=soon())
check("the one-picture check blacks both too", picture.ok and picture.image.getpixel((40, 25)) == (0, 0, 0)
      and picture.image.getpixel((270, 25)) == (0, 0, 0))
O.clear_cache(); mode("crash")
picture = O.check_picture(IMAGE, deadline=soon())
check("one picture, model crashed: the rules still run and it is sent", picture.ok
      and picture.image.getpixel((40, 25)) == (0, 0, 0))
P.stop()

# ---------------------------------------------------------------- the real helper
P.WORKER = REAL_WORKER
P._failed_at = None
P.MODEL_DIR = MODELS  # files that are not a model
check("a broken model file: no answer, and no error raised", P.find(WORDS, soon()) is None)
P.stop()
P._failed_at, P.MODEL_DIR = None, REAL_DIR
if not P.installed():
    print("SKIP the real model: it isn't installed here")
else:
    P.IDLE_S = 3.0
    line = [("Phone", (10, 10, 45, 14)), ("+1", (60, 10, 18, 14)), ("416-555-0134", (82, 10, 100, 14))]
    got = P.find(line, soon(60))
    check("the real model finds a phone number, with its padding", got is not None and (79, 7, 106, 20) in got, got)
    proc = P._proc
    try:
        proc.wait(P.IDLE_S + 5)
    except Exception:
        pass
    check("the helper ends by itself after the idle time", proc.poll() == 0, proc.poll())
    got = P.find(line, soon(60))
    check("... and the next question starts it again", got is not None and P._proc is not proc, got)
    P.stop()

print(f"{sum(PASS)}/{len(PASS)} passed")

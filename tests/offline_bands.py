"""Screen check speed, steps 1-2: the numbers-only OCR log lines, the cut into cells, the band cache, reuse of
an early job's bands, Esc, and the backstop. Made-up images and a fake read only: no screen, no tesseract,
no network, nothing typed."""
import logging, os, sys, threading, time
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from PIL import Image, ImageDraw
from clicky.privacy import ocr as O

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

# ---------------------------------------------------------------- a log catcher
class Catch(logging.Handler):
    def __init__(self):
        super().__init__(logging.INFO)
        self.lines = []
    def emit(self, record):
        self.lines.append(record.getMessage())
    def find(self, start):
        return [m for m in self.lines if m.startswith(start)]
CATCH = Catch()
logging.getLogger("clicky.privacy.ocr").addHandler(CATCH)
logging.getLogger("clicky.privacy.ocr").setLevel(logging.INFO)

# ---------------------------------------------------------------- a fake read
# Ink is drawn as rectangles in a unique grey; the fake read "reads" each grey it finds as one word.
TEXT = {}   # grey -> text
CONF = {}   # grey -> confidence
READS = []  # one entry per fake read: (sheet size, the greys it found)
def ink(draw, box, grey, text="word", conf=95):
    draw.rectangle(box, fill=(grey, grey, grey))
    TEXT[grey], CONF[grey] = text, conf
def fake_read(image, lang, psm, deadline):
    if deadline <= time.monotonic():
        raise O.OutOfTime("out of time")
    gray = image.convert("L")
    found = []
    for grey in sorted(TEXT):
        box = gray.point(lambda v, g=grey: 255 if v == g else 0).getbbox()
        if box:
            found.append(O.Word(TEXT[grey], (box[0], box[1], box[2] - box[0], box[3] - box[1]), CONF[grey], (grey, 1, 1)))
    READS.append((image.size, tuple(w.line[0] for w in found)))
    return found
O.read = fake_read
def soon(s=20.0):
    return time.monotonic() + s

# ---------------------------------------------------------------- a Gmail-like page
def page(size=(1000, 700)):
    """A top bar (search box), a sidebar of five labels, a mail list with a line under each row, all on white."""
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    ink(d, (200, 10, 700, 40), 20, "search")
    for i in range(5):
        ink(d, (20, 100 + i * 50, 150, 114 + i * 50), 31 + i, f"label{i}")
    for i in range(8):
        y = 100 + i * 40
        ink(d, (260, y, 900, y + 14), 50 + i, f"mail{i}")
        d.line((240, y + 30, 960, y + 30), fill=(230, 230, 230))
    return img

# ---------------------------------------------------------------- step 1: the log lines
O.clear_cache()
CATCH.lines.clear()
img = page()
O.check_region(img, soon())
cut = CATCH.find("privacy: band cut:")
check("step 1: one 'band cut' line says how many pieces the window was cut into", len(cut) == 1, str(cut))
check("step 1: it holds counts, sizes and short hashes only (no word from the page)",
      len(cut) == 1 and "hashes" in cut[0] and not any(t in cut[0] for t in TEXT.values()))
CATCH.lines.clear()
TEXT[88], CONF[88] = "blurred", 20
d = ImageDraw.Draw(img)
d.rectangle((300, 600, 500, 620), fill=(88, 88, 88))
O.clear_cache()
O.check_region(img, soon())
rule = CATCH.find("privacy: blacked by rule:")
check("step 1: a 'blacked by rule' line says which rule blacked how many spots and pixels",
      len(rule) == 1 and "unreadable spot 1 spot(s)" in rule[0] and "text area" in rule[0], str(rule))
check("step 1: it holds numbers only", len(rule) == 1 and not any(t in rule[0] for t in TEXT.values() if t != "unreadable"))

print(f"{sum(PASS)}/{len(PASS)} passed")

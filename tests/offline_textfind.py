"""The text detector that decides which pieces with nothing read hold writing (`privacy/textfind.py`), with the
real model. Made-up images; no screen, no network, no tesseract (the read is faked to give nothing)."""
import glob, logging, os, sys, time
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from PIL import Image, ImageDraw, ImageFont
from clicky.privacy import ocr as O
from clicky.privacy import textfind as T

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

DEJAVU = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
def font(px, path=DEJAVU):
    return ImageFont.truetype(path, px)
def soon():
    return time.monotonic() + 60
def writing(text, page, ink, px=14, path=DEJAVU):
    f = font(px, path)
    image = Image.new("RGB", (int(f.getlength(text)) + 16, px + 14), (page,) * 3)
    ImageDraw.Draw(image).text((8, 5), text, font=f, fill=(ink,) * 3)
    return image
def corner(page, card, size=12):
    """What is left of a rounded card's corner once the card is cut into pieces."""
    image = Image.new("RGB", (size * 8, size * 8), (page,) * 3)
    ImageDraw.Draw(image).rounded_rectangle((size * 4, size * 4, size * 12, size * 12), size * 4, fill=(card,) * 3)
    return image.crop((size * 4, size * 4, size * 8, size * 8)).resize((size, size), Image.Resampling.LANCZOS)

# ---------------------------------------------------------------- writing is found, faint or not
for page, sign in ((255, -1), (225, -1), (128, 1), (30, 1), (0, 1)):
    missed = [(shades, px, text) for shades in (4, 8, 16, 40) for px in (11, 14, 22) for text in ("hunter2 Qx9", "4417")
              if T.has_writing(writing(text, page, page + sign * shades, px), soon()) is not True]
    check(f"writing 4 to 40 shades off a page of shade {page} is found", not missed, missed[:4])
beside = writing("hunter2 Qx9", 255, 247)
ImageDraw.Draw(beside).ellipse((beside.width - 14, 6, beside.width - 2, 18), fill=(0, 0, 0))
check("faint writing next to a black dot is found", T.has_writing(beside, soon()) is True)
for name, text, pattern in (("Arabic", "كلمة السر", "NotoKufiArabic-*"), ("Hebrew", "סיסמה סודית", "NotoSansHebrew-*"),
                            ("Cyrillic", "пароль тайна", "NotoMono-*"), ("Devanagari", "पासवर्ड", "NotoSansDevanagari-*"),
                            ("Thai", "รหัสผ่าน", "NotoLoopedThai-*"), ("Chinese", "密码账户", "DroidSansFallback*")):
    found = sorted(glob.glob(f"/usr/share/fonts/**/{pattern}.*f", recursive=True))
    if not found:
        print(f"SKIP {name}: no font for it here")
        continue
    check(f"{name} writing is found", all(T.has_writing(writing(text, 255, ink, 16, found[0]), soon()) is True
                                          for ink in (40, 231)))
big = Image.new("RGB", (2000, 1300), "white")
ImageDraw.Draw(big).text((1700, 1150), "hunter2 Qx9", font=font(14), fill=(200, 200, 200))
check("writing in the far corner of a piece bigger than one tile is found", T.has_writing(big, soon()) is True)

# ---------------------------------------------------------------- plain shapes are not writing
check("a blank piece has no writing", T.has_writing(Image.new("RGB", (300, 60), (225, 225, 228)), soon()) is False)
corners = [corner(page, card, size) for page, card in ((255, 225), (30, 52), (240, 40)) for size in (10, 14, 20)]
corners += [c.transpose(turn) for c in corners for turn in (Image.Transpose.FLIP_LEFT_RIGHT, Image.Transpose.ROTATE_180)]
said = sum(T.has_writing(c, soon()) is not False for c in corners)
check("card corners have no writing", said <= len(corners) // 20, f"{said} of {len(corners)}")
for name, draw in (("a thin frame", lambda p: p.rectangle((3, 3, 122, 16), outline=(42, 42, 42))),
                   ("a thick line", lambda p: p.line((3, 10, 122, 10), fill=(90, 90, 90), width=3))):
    image = Image.new("RGB", (126, 20), "white")
    draw(ImageDraw.Draw(image))
    check(f"{name} has no writing", T.has_writing(image, soon()) is False)

# ---------------------------------------------------------------- can't tell: blacked, never sent
text, plain = writing("hunter2", 255, 40), Image.new("RGB", (126, 20), "white")
ImageDraw.Draw(plain).rectangle((3, 3, 122, 16), outline=(42, 42, 42))
check("out of time: can't tell", T.has_writing(plain, time.monotonic() - 1) is None)
screen = Image.new("RGB", (600, 500), "white")
screen.paste(plain, (40, 40))
screen.paste(text, (40, 300))
O.read = lambda *a: []

def black(image, x, y):
    return image.getpixel((x, y)) == (0, 0, 0)

def sent():
    O.clear_cache()
    return O.check_picture(screen, deadline=soon())

got = sent()
check("the whole check: the writing is black and listed, the frame is left alone",
      got.ok and black(got.image, 60, 310) and not black(got.image, 100, 50) and len(got.asks) == 1, got.asks)
real_model, real_session = T.MODEL, T._session
for name, broke in (("no model file", "missing"), ("the detector crashes", "crash")):
    Catch.lines.clear()
    T._session = None
    if broke == "missing":
        T.MODEL = real_model.with_name("not-there.onnx")
    else:
        class Broken:
            def get_inputs(self):
                raise MemoryError("made up")
        T._session = Broken()
    check(f"{name}: can't tell", T.has_writing(plain, soon()) is None)
    got = sent()
    check(f"{name}: both pieces go out black and listed",
          got.ok and black(got.image, 60, 310) and black(got.image, 43, 43) and len(got.asks) == 2, got.asks)
    check(f"{name}: the log says how many couldn't be told",
          any("2 piece(s): 0 with writing, 2 couldn't be told" in line for line in Catch.lines))
    T.MODEL, T._session = real_model, real_session
got = O.check_picture(screen, deadline=soon())  # no clear_cache: a "can't tell" must not have been remembered
check("once it works again the frame is left alone", not black(got.image, 43, 43))

asked = []
real_has = T.has_writing
T.has_writing = lambda *a: (asked.append(1), real_has(*a))[1]
sent()
n = len(asked)
O.check_picture(screen, deadline=soon())
check("a yes or no is remembered by the piece's pixels", n == 2 and len(asked) == 2, asked)
O.clear_cache()
O.check_picture(screen, deadline=soon())
check("...until the memory is cleared", len(asked) == 4, len(asked))
T.has_writing = real_has
check("no screen text is in the log", not any("hunter" in line for line in Catch.lines))

print(f"{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)

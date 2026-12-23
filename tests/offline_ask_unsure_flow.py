"""Hidden unsure pieces, end to end: the real state machine, look and bubble, with a fake model and made-up
screens. No question comes up; unsure spots go out black; unhiding sends nothing and counts from the next
question; Write and Act's close-up never send an unhidden piece. Both looks (one_picture off and on)."""
import asyncio, io, os, sys
sys.argv = sys.argv[:3]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness_bg import *  # noqa: F403
from PIL import Image, ImageDraw, ImageFont
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QPushButton
from clicky.privacy import capture as P
from clicky.privacy import check as C
from clicky.privacy import ocr as O
from clicky.screen.monitors import MonitorInfo

SIZE = (1200, 800)
def page(spots=((40, 100, 60), (40, 300, 96))):
    """A white page with a row of dark marks per unsure line: (x, y, width of the marks)."""
    image = Image.new("RGB", SIZE, "white")
    draw = ImageDraw.Draw(image)
    for x0, y, w in spots:
        for x in range(x0, x0 + w, 12):
            draw.rectangle((x, y + 2, x + 7, y + 11), fill=(0, 150, 0))  # green: nothing else on these screens is
    return image

SCREEN = [page()]
UNSURE = [("blur gr xq", 40, 100, 40), ("Bus 4410 leaves", 40, 300, 70)]
LINES = list(UNSURE)
real_cells = O._read_cells
O._read_cells = lambda image, deadline, picture=False: (
    [O._Line(t, (x, y, 200, 14), c, (i, 0)) for i, (t, x, y, c) in enumerate(LINES)], [], [], [])
LOOK = C.Look(verdicts=(C.Verdict(1, 1, C.CLEAR, box=(0, 0, *SIZE)),))
P._read_x = lambda src, disp: P._Read([], None, False, None)
P._paint = lambda src, disp, before, helper, boxes, origin, size: (LOOK, SCREEN[0].copy(), C.FALLBACK, before, True, None)
P._same_screen = lambda a, b: True

class Disp:
    def close(self): pass

SOURCES = P.Sources(monitors=lambda: [MonitorInfo(1, 0, 0, *SIZE)], open_display=Disp,
                    grab=lambda x, y, w, h: SCREEN[0].copy(), active=lambda: None)
real_look = P.look
P.look = lambda sources=None, limit_s=None: real_look(SOURCES, limit_s)
st.cleared_screens, st.cleared_region = P.cleared_screens, P.cleared_region

class Router:
    def __init__(self, texts=("an answer",)): self.sent, self.texts = [], list(texts)
    async def answer(self, request, system_prompt, on_text, on_status, **kwargs):
        self.sent.append([bytes(i.data) for i in request.images])
        text = self.texts.pop(0) if len(self.texts) > 1 else self.texts[0]
        on_text(text)
        return RoutedAnswer(GeminiReply(text=text, finish_reason=types.FinishReason.STOP),
                            ModelChoice("fast", ns["FAST"], "low", 20), 1, None)

settings.answer_shapes_on = False

def fresh(mode="vision", texts=("an answer",)):
    ov.dismiss(); spin(0.05)
    sm._writing_target = NOTES
    sm._persisted.agent_mode = mode
    sm._persisted.speak_on = False
    sm._router = Router(texts)
    O.clear_cache()
    return sm._router

def question(mode="vision", texts=("an answer",)):
    """Ask and wait for the answer; returns what the model was sent."""
    r = fresh(mode, texts)
    ask("what is on my screen")
    until(lambda: r.sent and sm._current_task.done())
    return r

def listed():
    return ov._bubble.hidden_count()

def buttons(text=None):
    inside = ov._bubble._hidden_list.widget()
    found = inside.findChildren(QPushButton) if inside is not None else []
    return [b for b in found if text is None or b.text() == text]

def click(button):
    button.click(); app.processEvents()

def picture(data):
    return Image.open(io.BytesIO(data)).convert("RGB")

def seen(r, x=40, y=100, call=0):
    """Is the white page between the marks of the spot at (x, y) in the picture sent (not blacked)?"""
    return picture(r.sent[call][0]).getpixel((x + 9, y + 7))[0] > 200

def black(r, x=40, y=100, call=0):
    return picture(r.sent[call][0]).getpixel((x + 9, y + 7))[0] < 40

def green(data):
    """Marks visible in a picture: its clearly green pixels."""
    return sum(1 for r, g, b in zip(*(iter(picture(data).tobytes()),) * 3) if g > 90 and r < 70 and b < 70)

def unhide_first_two():
    click(ov._bubble._hidden_button)
    for b in buttons("Unhide"):
        click(b)

for one in (False, True):
    settings.one_picture = one
    name = "one_picture on" if one else "one_picture off"
    sm._unhidden.clear()
    SCREEN[0] = page(); LINES[:] = UNSURE

    r = question()
    check(f"{name}: no question comes up, the answer comes at once", len(r.sent) == 1 and sm._waiting is None
          and bubble_text() == "an answer", bubble_text())
    check(f"{name}: unsure spots go out black", black(r) and black(r, 40, 300))
    check(f"{name}: a Hidden (2) button, the list closed", listed() == 2 and ov._bubble._hidden_button.text()
          == "Hidden (2)" and not buttons(), ov._bubble._hidden_button.text())
    click(ov._bubble._hidden_button)
    check(f"{name}: it opens two rows", len(buttons("Unhide")) == 2)
    check(f"{name}: no button takes focus", all(b.focusPolicy() == Qt.FocusPolicy.NoFocus
                                                for b in [ov._bubble._hidden_button, *buttons()]))
    click(buttons("Unhide")[0]); spin(0.3)
    check(f"{name}: unhiding sends nothing", len(r.sent) == 1 and len(sm._unhidden) == 1)
    check(f"{name}: the row can be hidden again", len(buttons("Hide again")) == 1)

    r = question()
    shown = [seen(r), seen(r, 40, 300)]
    check(f"{name}: the next question sends the unhidden piece and only it", sorted(shown) == [False, True], shown)
    x, y = (40, 100) if shown[0] else (40, 300)
    wide = 60 if y == 100 else 96
    SCREEN[0] = page(((317, 420, wide),)); LINES[:] = [("blur gr xq", 317, 420, 40)]
    r = question()
    check(f"{name}: remembered after the screen changes and the line moves", seen(r, 317, 420))
    SCREEN[0] = page(((317, 420, wide + 12),))
    r = question()
    check(f"{name}: changed content is hidden again", black(r, 317, 420))

    SCREEN[0] = page(); LINES[:] = UNSURE
    r = question(); click(ov._bubble._hidden_button)
    click(buttons("Hide again")[0])
    r = question()
    check(f"{name}: hidden again from the next question", black(r) and black(r, 40, 300) and not sm._unhidden)

    # --- Write and Act's close-up never send an unhidden piece
    unhide_first_two()
    check(f"{name}: both unhidden for the next checks", len(sm._unhidden) == 2)
    shown = question()
    check(f"{name}: a Vision question does show the unhidden marks", green(shown.sent[0][0]) > 500,
          green(shown.sent[0][0]))
    r = question("writing", ("[NEED_SCREEN]", "a draft"))
    until(lambda: len(r.sent) == 2)
    check(f"{name}: Write never sends an unhidden piece", len(r.sent) == 2 and r.sent[1]
          and all(green(d) == 0 for d in r.sent[1]), [green(d) for d in r.sent[-1]])
    near = loop.run_until_complete(sm._closeup_image((70, 107)))
    check(f"{name}: nor does Act's close-up", near is not None and green(bytes(near)) == 0)
    where = loop.run_until_complete(sm._capture_target_window(NOTES))
    check(f"{name}: nor Write's where-to-type look", where and all(green(bytes(w.image_data)) == 0 for w in where))

    sm.clear_memory()
    check(f"{name}: clear memory forgets unhidden pieces and drops the list", not sm._unhidden and listed() == 0)
    r = question()
    check(f"{name}: so they go out black again", black(r) and black(r, 40, 300))
    ov.dismiss(); spin(0.1)
    check(f"{name}: closing the answer drops the pieces", listed() == 0 and not buttons())

    # --- private: never listed, and a remembered piece that turns private stays black
    r = question(); unhide_first_two()
    LINES[:] = [("password hunter2", 40, 100, 40), ("password hunter3", 40, 300, 40)]
    r = question()
    check(f"{name}: private lines are black and never listed, even when remembered",
          black(r) and black(r, 40, 300) and listed() == 0, listed())
    LINES[:] = UNSURE
    sm._unhidden.clear()

    LINES[:] = [("hello there", 40, 100, 95)]
    question()
    check(f"{name}: nothing hidden for being unsure, no button", listed() == 0)
    LINES[:] = UNSURE

    # --- spoken
    question(); unhide_first_two()
    r = fresh()
    async def spoken():
        with sm._with_unhidden():
            screens = await asyncio.to_thread(st.cleared_screens, 1)
        parsed = st.parse_spoken_prefixes("what is on my screen")
        parsed = st.replace(parsed, question=st.gate.user_words(parsed.question))
        await sm._run_vision(parsed, 1, None, voice=st.VoiceQuestion("what is on my screen", parsed, screens))
    sm._current_task = loop.create_task(spoken())
    until(lambda: r.sent and sm._current_task.done())
    check(f"{name}: a spoken question sends the unhidden pieces and lists them",
          seen(r) and seen(r, 40, 300) and listed() == 2)

# --- a piece blacked because nothing in it was read: listed, unhidden and forgotten like an unsure spot
O._read_cells, fake_cells = real_cells, O._read_cells
real_read, O.read = O.read, lambda *a: []
def unread_page(spots=((40, 100, "orchard"), (40, 300, "lantern harbour"))):
    """Two rows of writing (a mark, a gap for `seen` and `black` to look at, a word) that the read gives nothing for."""
    image = Image.new("RGB", SIZE, "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 16)
    for x, y, word in spots:  # two words: the same pixels would count as one piece
        draw.rectangle((x, y + 2, x + 7, y + 11), fill=(0, 150, 0))
        draw.text((x + 14, y - 3), word, font=font, fill=(0, 150, 0))
    return image
for one in (False, True):
    settings.one_picture = one
    name = "one_picture on" if one else "one_picture off"
    sm._unhidden.clear()
    SCREEN[0] = unread_page()
    r = question()
    check(f"{name}: empty pieces go out black", black(r) and black(r, 40, 300))
    check(f"{name}: and are listed", listed() == 2, listed())
    click(ov._bubble._hidden_button); click(buttons("Unhide")[0]); spin(0.3)
    check(f"{name}: unhiding an empty piece sends nothing yet", len(r.sent) == 1 and len(sm._unhidden) == 1)
    r = question()
    shown = [seen(r), seen(r, 40, 300)]
    check(f"{name}: the next question sends that piece and only it", sorted(shown) == [False, True], shown)
    r = question("writing", ("[NEED_SCREEN]", "a draft"))
    until(lambda: len(r.sent) == 2)
    check(f"{name}: Write never sends an unhidden empty piece", len(r.sent) == 2 and r.sent[1]
          and all(green(d) == 0 for d in r.sent[1]), [green(d) for d in r.sent[-1]])
    near = loop.run_until_complete(sm._closeup_image((70, 107)))
    check(f"{name}: nor does Act's close-up, for an empty piece", near is not None and green(bytes(near)) == 0)
    sm.clear_memory()
    r = question()
    check(f"{name}: clear memory forgets it", black(r) and black(r, 40, 300) and not sm._unhidden)
    ov.dismiss(); spin(0.1)
O._read_cells, O.read = fake_cells, real_read

check("no screen text from the made-up lines is in the log", not logged("blur gr") and not logged("4410")
      and not logged("hunter"))
finish()

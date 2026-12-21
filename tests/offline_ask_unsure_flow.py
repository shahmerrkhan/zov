"""Asking about unsure spots, end to end: the real state machine, look and bubble, with a fake model and made-up
screenshots. Nothing is sent before the answer, or after Esc, ×, tray stop, a new question or the time limit.
Both looks (one_picture off and on). Vision typed and spoken, and Write when the draft needs the screen."""
import asyncio, io, os, sys
sys.argv = sys.argv[:3]
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness_bg import *  # noqa: F403
from PIL import Image, ImageChops
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QPushButton
from clicky.privacy import capture as P
from clicky.privacy import check as C
from clicky.privacy import ocr as O
from clicky.screen.monitors import MonitorInfo

SIZE = (1200, 800)
NOISE = Image.effect_noise(SIZE, 60).convert("RGB")
UNSURE = [("blur gr xq", 40, 100, 40), ("Bus 4410 leaves", 40, 300, 70)]
LINES = list(UNSURE)
O._read_cells = lambda image, deadline, picture=False: (
    [O._Line(t, (x, y, 200, 14), c, (i, 0)) for i, (t, x, y, c) in enumerate(LINES)], [], [], [])
LOOK = C.Look(verdicts=(C.Verdict(1, 1, C.CLEAR, box=(0, 0, *SIZE)),))
P._read_x = lambda src, disp: P._Read([], None, False, None)
P._paint = lambda src, disp, before, helper, boxes, origin, size: (LOOK, NOISE.copy(), C.FALLBACK, before, True, None)
P._same_screen = lambda a, b: True

class Disp:
    def close(self): pass

SOURCES = P.Sources(monitors=lambda: [MonitorInfo(1, 0, 0, *SIZE)], open_display=Disp,
                    grab=lambda x, y, w, h: NOISE.copy(), active=lambda: None)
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

def asked():
    return len(ov._bubble.offer_numbers()) > 0

def press(text, index=0):
    [b for b in ov._bubble._offers.findChildren(QPushButton) if b.text() == text][index].click()
    app.processEvents()

def pictures(sent):
    return [Image.open(io.BytesIO(data)).convert("RGB") for data in sent]

def dark(image, y):  # the share of near-black pixels around the spot at height y (the picture is 1200 wide)
    part = image.crop((50, y + 2, 200, y + 10)).convert("L")
    return sum(v < 20 for v in part.tobytes()) / (part.width * part.height)

for one in (False, True):
    settings.one_picture = one
    name = "one_picture on" if one else "one_picture off"

    r = fresh(); ask("what is on my screen")
    check(f"{name}: it asks, with a row per spot", until(asked) and len(ov._bubble.offer_numbers()) == 2,
          ov._bubble.offer_numbers())
    spin(0.3)
    check(f"{name}: nothing is sent while it waits", r.sent == [])
    buttons = ov._bubble._offers.findChildren(QPushButton)
    check(f"{name}: the buttons never take focus",
          len(buttons) == 5 and all(b.focusPolicy() == Qt.FocusPolicy.NoFocus for b in buttons),
          [b.text() for b in buttons])
    press("Keep all hidden")
    check(f"{name}: Keep all hidden sends once, both spots black",
          until(lambda: r.sent) and len(r.sent) == 1 and all(dark(pictures(r.sent[0])[0], y) > 0.95 for y in (100, 300)))
    blacked = pictures(r.sent[0])[0]
    check(f"{name}: the rows and previews are gone", not asked() and not ov._bubble._offers.findChildren(QPushButton))

    r = fresh(); ask("what is on my screen"); until(asked)
    check(f"{name}: asking again asks again (nothing is remembered)", len(ov._bubble.offer_numbers()) == 2)
    press("Send it", 0)
    spin(0.2)
    check(f"{name}: one answered row sends nothing yet", r.sent == [])
    press("Keep hidden", 1)  # the second row's button (the first row's is disabled but still listed)
    until(lambda: r.sent)
    out = pictures(r.sent[0])[0]
    diff = ImageChops.difference(out, blacked).convert("L").point(lambda v: 255 if v > 40 else 0).getbbox()
    check(f"{name}: only the approved spot differs from the blacked picture",
          diff is not None and diff[1] >= 80 and diff[3] <= 130 and dark(out, 100) < 0.2 and dark(out, 300) > 0.95, diff)

    for how, act in (("Esc", lambda: sm.escape_pressed()), ("×", lambda: ov.dismiss()),
                     ("tray stop", lambda: sm.stop_voice())):
        r = fresh(); ask("what is on my screen"); until(asked)
        act(); spin(0.3)
        check(f"{name}: {how} cancels, nothing is sent", r.sent == [] and not asked() and sm._waiting is None
              and (sm._current_task is None or sm._current_task.done()))

    r = fresh(); ask("what is on my screen"); until(asked)
    LINES[:] = []  # the second question's picture has nothing unsure
    O.clear_cache(); ask("send it"); until(lambda: r.sent); spin(0.3)
    check(f"{name}: a typed reply is a new question: the first picture is never sent",
          len(r.sent) == 1 and not asked())
    LINES[:] = UNSURE

    st.UNSURE_WAIT_S = 0.3
    r = fresh(); ask("what is on my screen"); until(asked); spin(0.8)
    check(f"{name}: no answer in time: nothing is sent, and the bubble says so",
          r.sent == [] and not asked() and bubble_text() == st.NOTHING_SENT and sm._state == st.CompanionState.IDLE,
          (r.sent and "sent", bubble_text(), sm._state))
    st.UNSURE_WAIT_S = 60.0

    LINES[:] = [("hello there", 40, 100, 95)]
    r = fresh(); ask("what is on my screen")
    check(f"{name}: nothing unsure, no question", until(lambda: r.sent) and not asked())
    LINES[:] = [("blur gr %d" % i, 40, 60 + 80 * i, 40) for i in range(8)]
    r = fresh(); ask("what is on my screen"); until(asked)
    check(f"{name}: five rows at most", len(ov._bubble.offer_numbers()) == 5)
    press("Keep all hidden"); until(lambda: r.sent)
    LINES[:] = UNSURE

    # --- spoken: the picture was taken on release; asked before it is sent
    r = fresh()
    async def spoken():
        with sm._asking():
            screens = await asyncio.to_thread(st.cleared_screens, 1)
        parsed = st.parse_spoken_prefixes("what is on my screen")
        parsed = st.replace(parsed, question=st.gate.user_words(parsed.question))
        await sm._run_vision(parsed, 1, None, voice=st.VoiceQuestion("what is on my screen", parsed, screens))
    sm._current_task = loop.create_task(spoken())
    check(f"{name}: a spoken question asks too", until(asked) and r.sent == [])
    press("Keep all hidden")
    check(f"{name}: and then sends", until(lambda: r.sent))

    # --- Write: the draft needs the screen
    r = fresh("writing", ("[NEED_SCREEN]", "a draft"))
    ask("reply to this")
    check(f"{name}: Write asks before the picture goes", until(asked) and r.sent == [[]], r.sent and len(r.sent))
    sm.escape_pressed(); spin(0.3)
    check(f"{name}: Write, Esc: the picture is never sent", r.sent == [[]] and not asked())

# --- Write and the background handoff
from types import SimpleNamespace
r = fresh("writing")
got = loop.run_until_complete(sm._capture_for_writing(NOTES, may_ask=lambda: False))
check("a background task is never asked: it gets the blacked picture", len(got) == 1 and not asked()
      and dark(pictures([got[0].data])[0], 100) > 0.95)
marks = []
sm._job = SimpleNamespace(clock=SimpleNamespace(pause=lambda: marks.append("pause"), resume=lambda: marks.append("resume")))
sm._current_task = task = loop.create_task(sm._capture_for_writing(NOTES))
check("the question is up", until(asked))
check("the handoff clock stands still while it is", marks == ["pause"], marks)
press("Keep all hidden"); until(task.done)
check("and runs again after the answer", marks == ["pause", "resume"], marks)
sm._job = None

check("no screen text from the made-up lines is in the log", not logged("blur gr") and not logged("4410"))
finish()

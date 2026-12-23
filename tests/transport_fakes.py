"""Recorded transports for the real provider clients (plan-privacy §15 R7).

The real `GeminiClient` and `WebSearch` run unchanged; only what would go on the wire is replaced:
google-genai's `aio.models.generate_content`, `generate_content_stream` and `get`, and the Tavily
client's `search`. Every transport call is recorded with
- whether the provider's own seal check ran for it and passed (`_require_sealed` for Gemini, the
  check in `WebSearch.search` for Tavily): a call with no check skipped the door;
- whether what went out is what was checked (the request's prompt is the last text part);
- what it carried: every text part, the system prompt, every image's bytes and the label after it.

Also a fake desktop with a private window for the image checks (`Desk`), read through the real look.
Settings are in bypass_runtime.toml. Nothing here reaches the network or the real screen."""
from __future__ import annotations

import asyncio
import io
import os
import sys
import tomllib
from dataclasses import dataclass, field

from google.genai import types
from PIL import Image, ImageDraw

from clicky.llm import gemini as GM
from clicky.llm import web_search as WS
from clicky.privacy import gate as G

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "bypass_runtime.toml"), "rb") as _f:
    CONF = tomllib.load(_f)


# ---------------------------------------------------------------------------------------------------
# the providers' seal checks, watched: which task last ran one, on what, with what result

_PENDING: dict[tuple[int, str], tuple[bool, object]] = {}
_real_is_sealed = G.is_sealed
_CHECKS = {GM._require_sealed.__code__: "gemini", WS.WebSearch.search.__code__: "tavily"}


def _task_key() -> int:
    try:
        task = asyncio.current_task()
    except RuntimeError:
        task = None
    return id(task)


def _watched_is_sealed(*a, **k):
    ok = _real_is_sealed(*a, **k)
    which = _CHECKS.get(sys._getframe(1).f_code)
    if which is not None:
        _PENDING[(_task_key(), which)] = (bool(ok), a[0] if a else k.get("request"))
    return ok


G.is_sealed = _watched_is_sealed


def _take_check(which: str) -> tuple[bool, object] | None:
    return _PENDING.pop((_task_key(), which), None)


# ---------------------------------------------------------------------------------------------------
# the record

@dataclass
class Call:
    kind: str  # "generate", "stream", "search" or "get" (Gemini's warm-up: no content)
    path: str  # what the suite was driving
    checked: bool  # the provider's seal check ran for this call and passed
    matches: bool  # what went out is what that check passed
    model: str = ""
    system: str = ""
    texts: list[str] = field(default_factory=list)
    images: list[bytes] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)

    def all_text(self) -> str:
        return "\n".join([self.system, *self.texts])

    def decoded(self) -> list[Image.Image]:
        return [Image.open(io.BytesIO(b)).convert("RGB") for b in self.images]


def _response(text: str, finish=types.FinishReason.STOP) -> types.GenerateContentResponse:
    return types.GenerateContentResponse(candidates=[types.Candidate(
        content=types.Content(role="model", parts=[types.Part(text=text)]), finish_reason=finish)])


def _contents(contents) -> tuple[list[str], list[bytes], list[str]]:
    texts, images, labels, after_image = [], [], [], False
    for content in contents or []:
        for part in content.parts or []:
            if part.inline_data is not None:
                images.append(bytes(part.inline_data.data)); after_image = True
            elif part.text is not None:
                texts.append(part.text)
                if after_image:
                    labels.append(part.text)
                after_image = False
    return texts, images, labels


class Transport:
    """`reply(call)` gives the text to answer a Gemini call with (or an exception to raise);
    `results(query)` the Tavily results. `path` names what the suite drives now (set it before)."""

    def __init__(self, reply=lambda call: "", results=lambda query: []):
        self.reply, self.results, self.calls, self.path = reply, results, [], ""

    # ---- what the suites read
    def of(self, path: str | None = None) -> list[Call]:
        return [c for c in self.calls if path is None or c.path == path]

    def unchecked(self) -> list[Call]:
        return [c for c in self.calls if c.kind != "get" and not (c.checked and c.matches)]

    # ---- Gemini
    def _gemini_call(self, kind, model, contents, config) -> Call:
        check = _take_check("gemini")
        texts, images, labels = _contents(contents)
        system = str(getattr(config, "system_instruction", "") or "") if config is not None else ""
        checked = check is not None and check[0]
        prompt = getattr(check[1], "user_prompt", None) if check is not None else None
        matches = checked and prompt is not None and bool(texts) and texts[-1] == str(prompt)
        call = Call(kind, self.path, checked, matches, model, system, texts, images, labels)
        self.calls.append(call)
        return call

    def _answer(self, call: Call) -> str:
        out = self.reply(call)
        if isinstance(out, BaseException):
            raise out
        return out or ""

    def gemini(self, client: GM.GeminiClient) -> GM.GeminiClient:
        """Replace the real client's transport (only that): the client's own code runs as it is."""
        models = client._client.aio.models

        async def generate_content(*, model, contents, config=None, **_):
            return _response(self._answer(self._gemini_call("generate", model, contents, config)))

        async def generate_content_stream(*, model, contents, config=None, **_):
            text = self._answer(self._gemini_call("stream", model, contents, config))
            half = len(text) // 2

            async def chunks():
                yield _response(text[:half], None)
                yield _response(text[half:])
            return chunks()

        async def get(*, model, **_):
            self.calls.append(Call("get", self.path, True, True, model))
            return types.Model(name=model)

        models.generate_content, models.generate_content_stream, models.get = generate_content, generate_content_stream, get
        return client

    # ---- Tavily
    def tavily(self, search: WS.WebSearch) -> WS.WebSearch:
        async def recorded_search(query, **_):
            check = _take_check("tavily")
            checked = check is not None and check[0]
            matches = checked and str(check[1]) == str(query)
            self.calls.append(Call("search", self.path, checked, matches, texts=[str(query)]))
            return {"results": list(self.results(query)), "usage": {"credits": 2}}

        search._client.search = recorded_search
        return search


def replies(stream_text: str, plan_text: str):
    """A reply function for `Transport`: the router's stream answers with `stream_text`, the Write
    check with `plan_text`, every other fast-model question with a fitting answer, picked by the fixed
    start of its system prompt (which reaches the transport as plain text since R7)."""
    from clicky.acting import closeup as CU
    from clicky.llm import length as LEN, memory as MEM, search_query as SQ, spoken as SPK
    from clicky.writing import browsers as BR, fields as F, my_name as MN

    table = [  # BUTTON before CLOSEUP: they share their first sentence
        (F.PLAN_SYSTEM_PROMPT, plan_text), (F.MATCH_SYSTEM_PROMPT, '{"piece": 1}'),
        (MN.NAME_SYSTEM_PROMPT, '{"kind": "name", "name": "Sam"}'), (SPK.SUMMARY_SYSTEM_PROMPT, "A short summary."),
        (MEM.SUMMARY_SYSTEM_PROMPT, "The user asked about lunch."), (SQ.SEARCH_QUERY_SYSTEM_PROMPT, '"lunch places".'),
        (CU.BUTTON_PROMPT, '{"kind": "button", "label": "New message", "safe": true}'), (CU.CLOSEUP_PROMPT, '{"text_box": true}'),
        (BR.SYSTEM_PROMPT, '{"browser": false}'), (LEN.JUDGE_SYSTEM_PROMPT, "1: instruction"),
    ]
    starts = [(start.split("{")[0], answer) for start, answer in table]

    def reply(call: Call) -> str:
        if call.kind == "stream":
            return stream_text
        return next((answer for start, answer in starts if call.system.startswith(start)), "")
    return reply


# ---------------------------------------------------------------------------------------------------
# a fake desktop with a private window, seen through the real look

class Desk:
    """X11 tree, pixels and monitors for `privacy.capture.look` (fake `Sources`): a desktop window, a
    clear notes window, a private window on top of it and a clear second window, each painted its own
    colour. `use()` makes every fresh look (cleared_screens / region / closeup) read this desk."""

    def __init__(self):
        from clicky.acting import windows as WN
        from clicky.privacy import check as PK
        from clicky.screen.monitors import MonitorInfo

        d = CONF["desk"]
        self.monitor = tuple(d["monitor"])
        self.notes, self.private, self.other = tuple(d["notes"]), tuple(d["private"]), tuple(d["other"])
        self.private_title = d["private_title"]
        self._MonitorInfo = MonitorInfo

        def xw(fid, box, title, kind=PK.NORMAL_TYPE, pid=None):
            return WN.XWindow(fid, fid + 1, viewable=True, x=box[0], y=box[1], width=box[2], height=box[3], depth=24,
                              extents=(0, 0, 0, 0), pid=pid or 7000 + fid, app_class="App", title=title, workspace=0,
                              types=(kind,))
        self.windows = (xw(1, self.monitor, "Desktop", PK.DESKTOP_TYPE), xw(50, self.notes, "notes.txt - Mousepad", pid=5151),
                        xw(60, self.private, self.private_title), xw(70, self.other, "Start page - Firefox"))
        self.colour = {1: (200, 200, 200), 50: (90, 160, 220), 60: (230, 120, 40), 70: (120, 210, 120)}

    def sources(self):
        from clicky.privacy import capture as PC

        def paint(size, origin):
            img = Image.new("RGB", size, (200, 200, 200)); dr = ImageDraw.Draw(img)
            for w in self.windows:
                dr.rectangle((w.x - origin[0], w.y - origin[1], w.x - origin[0] + w.width - 1, w.y - origin[1] + w.height - 1),
                             fill=self.colour[w.frame_id])
            return img
        m = self.monitor
        return PC.Sources(monitors=lambda: [self._MonitorInfo(1, *m)], open_display=lambda: None, tree=lambda disp: self.windows,
                          owner=lambda disp: None, active=lambda: self.windows[1].client_id,
                          helper=lambda pid: asyncio.sleep(0, result=None), grab=lambda x, y, w, h: paint((w, h), (x, y)),
                          pixels=lambda disp, fid, w, h, name_only=False: None if name_only else Image.new("RGB", (w, h), self.colour[fid]))

    def use(self):
        """Every look without its own sources reads this desk; OCR passes (a stub until B6b). Returns undo()."""
        from clicky.privacy import capture as PC
        real_sources, real_ocr, mine = PC.Sources, PC.OCR_CHECK, self.sources()
        PC.Sources = lambda **k: real_sources(**k) if k else mine
        PC.OCR_CHECK = lambda image, look: PC.OcrResult(True)

        def undo():
            PC.Sources, PC.OCR_CHECK = real_sources, real_ocr
        return undo

    def dark_in(self, img: Image.Image, view: tuple[int, int, int, int], box: tuple[int, int, int, int] | None = None) -> bool:
        """Every sampled pixel of `box` (desktop pixels; the private window by default) that falls inside
        `view` (the desktop area the image shows) is at most dark_max per channel in `img`."""
        c = CONF["image"]
        vx, vy, vw, vh = view
        x, y, w, h = box or self.private
        x0, y0, x1, y1 = max(x, vx) + c["inset"], max(y, vy) + c["inset"], min(x + w, vx + vw) - c["inset"], min(y + h, vy + vh) - c["inset"]
        if x1 <= x0 or y1 <= y0:
            return True  # none of it is in this image
        sx, sy, n = img.size[0] / vw, img.size[1] / vh, c["samples"]
        pts = [(x0 + i * (x1 - x0) // (n - 1), y0 + j * (y1 - y0) // (n - 1)) for i in range(n) for j in range(n)]
        return all(max(img.getpixel((min(int((px - vx) * sx), img.size[0] - 1), min(int((py - vy) * sy), img.size[1] - 1))))
                   <= c["dark_max"] for px, py in pts)

    def shows(self, img: Image.Image, view: tuple[int, int, int, int], point: tuple[int, int], fid: int) -> bool:
        """Control: the image shows window `fid`'s own colour at desktop `point` (so black is the mask)."""
        vx, vy, vw, vh = view
        px = img.getpixel((min(int((point[0] - vx) * img.size[0] / vw), img.size[0] - 1),
                           min(int((point[1] - vy) * img.size[1] / vh), img.size[1] - 1)))
        return all(abs(a - b) <= 12 for a, b in zip(px, self.colour[fid]))


def guard_loaded() -> bool:
    """The test guard (guard/sitecustomize.py) is active in this process: its network block is on."""
    return bool(getattr(sys.modules.get("sitecustomize"), "NETWORK_GUARD", False))

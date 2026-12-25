"""Web hands, Zov's side: the socket, the real relay program with a fake browser, and the terminal.

Usage: python offline_webhands.py <repo> <state folder>. No browser, no network, nothing typed.
"""
import asyncio
import io
import json
import logging
import os
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(ROOT))
SCRATCH = Path(tempfile.mkdtemp(prefix="zov-webhands-"))
os.environ["ZOV_WEBHANDS_SOCKET"] = str(SCRATCH / "zov.sock")
os.environ["XDG_CONFIG_HOME"] = str(SCRATCH / "config")
os.environ["XDG_STATE_HOME"] = str(SCRATCH / "state")

from clicky import app as APP
from clicky.webhands import __main__ as CLI
from clicky.webhands import server as S
from clicky.webhands import setup as SETUP

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'} {name}" + ("" if ok else f"  [{str(detail)[:150]}]"))


SECRET = "zqxsecret"
LOG = io.StringIO()
logging.basicConfig(level=logging.DEBUG, stream=LOG)
logging.getLogger("asyncio").setLevel(logging.WARNING)


class FakeBrowser:
    """The real host.py, with this class as the extension on its stdin and stdout."""

    def __init__(self, name):
        self.proc = subprocess.Popen([str(ROOT / "clicky/webhands/host.py")], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, env=dict(os.environ))
        self.seen = []
        self.items = {}   # the last list it gave, by number
        self.looks = {}   # number -> what a look at it answers instead, or on top of, the usual
        self.looked = 0
        self.unlimited = None  # the server whose step count is kept at nothing
        self.send({"role": "browser", "browser": name})

    def send(self, message):
        data = json.dumps(message).encode()
        self.proc.stdin.write(struct.pack("=I", len(data)) + data)
        self.proc.stdin.flush()

    def read(self):
        head = self.proc.stdout.read(4)
        return json.loads(self.proc.stdout.read(struct.unpack("=I", head)[0]))

    def look(self, n):
        """A look at number n: the item on top, as it was listed."""
        cursor = "pointer" if self.items.get(n, {}).get("role") == "clickable" else "default"
        special = self.looks.get(n, {})
        if isinstance(special, list):  # one for each look in turn, the last one repeats
            special = special.pop(0) if len(special) > 1 else special[0]
        usual = dict(self.items.get(n, {}), ok=True, same=True, frames=[MAIN], popup=None,
                     under={"inside": True, "uncovered": True, "chain": [part(item=True, cursor=cursor)]})
        return dict(usual, **special)

    async def next(self):
        """The next command for the page itself: looks are answered on the way."""
        while True:
            message = await asyncio.to_thread(self.read)
            if message["cmd"] != "peek" or self.looks is None:
                return message
            self.looked += 1
            self.send(dict(self.look(message["args"]["n"]), id=message["id"]))

    async def answer(self, **reply):
        if self.unlimited and self.unlimited._request:
            self.unlimited._request.steps = 0  # these parts are about something else than the limits
        message = await self.next()
        self.seen.append(message)
        if message["cmd"] == "list" and isinstance(reply.get("items"), list):
            self.items = {i["n"]: i for i in reply["items"] if isinstance(i, dict)}
        self.send(dict(reply, id=message["id"]))
        return message

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(5)


async def connected(zov, count):
    for _ in range(100):
        if len(zov._browsers) == count:
            return True
        await asyncio.sleep(0.05)
    return False


def thing(n, label="", role="button", **more):
    """One item as the extension lists it. Its texts can be given one by one."""
    texts = dict(dict.fromkeys(("label", "visible", "title", "value", "alt", "name", "description", "inner"), ""),
                 visible=label)
    texts.update(more.pop("texts", {}))
    return dict({"n": n, "role": role, "label": label, "filled": False, "input": "", "texts": texts,
                 "full": {"label": len(label), "visible": len(label)}, "frame": 0}, **more)


MAIN = {"url": "https://example.org/page", "title": "A page", "fields": [], "read": True, "parent": None,
        "password_page": False}


def part(**more):
    """One thing at the spot, as a look reports it."""
    return dict({"tag": "div", "role": "", "href": False, "onclick": False, "tabindex": False, "editable": False,
                 "control": False, "own": False, "cursor": "default", "item": False}, **more)


def as_shown(items):
    return [{k: i[k] for k in ("n", "role", "label", "filled")} for i in items]


class Asker:
    """Stands for the bubble's question. `says`: an answer, or a function returning one (it may wait)."""

    def __init__(self):
        self.asked, self.says = [], False

    async def __call__(self, question, yes, no):
        self.asked.append((question, yes, no))
        return await self.says() if callable(self.says) else self.says


ASKER = Asker()


async def terminal(*words):
    message = CLI.parse(list(words))
    assert message is not None, words
    return await asyncio.to_thread(CLI.ask, message)


async def naming(zov, chrome, reports):
    """Commit 1: nothing unnamed is pressed, judged on what the last list said and only while it is fresh."""
    async def listing(*items):
        await asyncio.gather(terminal("list"), chrome.answer(ok=True, items=list(items), skipped=0))

    async def refused(*words):
        """The command's answer; the browser must have been sent nothing."""
        ids = next(zov._ids)
        r = await terminal(*words)
        return r if not r["ok"] and next(zov._ids) == ids + 1 else {"text": "it reached the browser", **r}

    nameless = {
        "no text at all": thing(1),
        "only an HTML name": thing(1, texts={"name": "submit_btn"}),
        "only a description": thing(1, texts={"description": "Sends the form"}),
        "only blanks and invisible characters": thing(1, texts={"visible": "\u200b \u00ad\u2060"}),
        "only an icon font's private code": thing(1, texts={"visible": "\ue8b6"}),
        "a checkbox without words": thing(1, role="checkbox"),
        "a button-type input without words": thing(1, input="button"),
        "texts missing from the report": {"n": 1, "role": "button", "label": ""},
        "texts that aren't texts": dict(thing(1), texts=[SECRET]),
    }
    for what, item in nameless.items():
        await listing(item)
        r = await refused("click", "1")
        check(f"unnamed, not pressed: {what}", "no name Zov can read" in r["text"], r)
    named = {kind: thing(1, texts={kind: "Next"}) for kind in ("label", "visible", "title", "value", "alt", "inner")}
    named |= {"a symbol": thing(1, "\u2713"), "a word in another script": thing(1, "\u6b21"),
              "a bare submit input": thing(1, input="submit"), "a text box without a name": thing(1, role="text box")}
    ASKER.says = True  # the bare submit input is asked about first (commit 5)
    for what, item in named.items():
        await listing(item)
        r, _ = await asyncio.gather(terminal("click", "1"), chrome.answer(ok=True, role="button"))
        check(f"named, pressed: {what}", r["ok"], r)

    ASKER.says = False
    await listing(thing(1, "Next"))
    r = await refused("click", "2")
    check("a number that isn't in the list is refused by Zov", "no number 2" in r["text"], r)
    chrome.send({"event": "changed"})
    await asyncio.sleep(0.2)
    before = len(reports)
    for words in (("click", "1"), ("type", "1", "x")):
        r = await refused(*words)
        check(f"the page changed: {words[0]} refused, list again", "page changed" in r["text"] and "list again" in r["text"], r)
    check("...told in the bubble only as an answer to a command", len(reports) == before + 2, reports[before:])
    await listing(thing(1, "Next"))
    r, _ = await asyncio.gather(terminal("click", "1"), chrome.answer(ok=True, role="button"))
    check("...and a new list works again", r["ok"], r)

    async def changes_midway():
        message = await chrome.next()
        chrome.send({"event": "changed"})
        chrome.send({"id": message["id"], "ok": True, "items": [thing(1, "Next")], "skipped": 0})
    await asyncio.gather(terminal("list"), changes_midway())
    r = await refused("click", "1")
    check("a page that changed while it was listed: refused, list again", "list again" in r["text"], r)
    for what, words, reply in (("a failed list", ("list",), {"ok": False, "code": "error"}),
                               ("open", ("open", "https://example.org/"), {"ok": True}),
                               ("end", ("end",), {"ok": True})):
        await listing(thing(1, "Next"))
        await asyncio.gather(terminal(*words), chrome.answer(**reply))
        r = await refused("click", "1")
        check(f"{what} clears the old list", "Run list" in r["text"], r)
    await listing(thing(1, "Next"))
    chrome.send({"event": "allowed"})
    await asyncio.sleep(0.2)
    r = await refused("click", "1")
    check("turning the permission off or on clears it too", "Run list" in r["text"], r)


async def on_top(zov, chrome):
    """Commit 2: the item itself is under the mouse; a thing of unknown kind must plainly be a button."""
    async def attempt(item, look, *words):
        """(clicked or typed?, the answer). A look is answered; anything after it counts as done."""
        await asyncio.gather(terminal("list"), chrome.answer(ok=True, items=[item], skipped=0))
        chrome.looks = {1: look}
        done = []

        async def browser():
            message = await chrome.next()
            done.append(message["cmd"])
            chrome.send({"id": message["id"], "ok": True, "role": item["role"]})
        waiting = asyncio.ensure_future(browser())
        r = await terminal(*words)
        if not done:  # nothing came: end the wait with a command that does get through
            await terminal("scroll", "down")
        await waiting
        chrome.looks = {}
        return done[:1] == [words[0]], r

    def spot(*parts, uncovered=True):
        return {"under": {"inside": bool(parts and parts[-1].get("item")), "uncovered": uncovered, "chain": list(parts)}}

    button, box = thing(1, "Next"), thing(1, "Message", "text box")
    it = part(tag="button", item=True)
    fine = {"the item itself": spot(it), "its plain text": spot(part(tag="span"), it),
            "its icon": spot(part(tag="path"), part(tag="svg"), it),
            "a pointing hand it got from the item": spot(part(tag="span", cursor="pointer"), part(tag="button", item=True, cursor="pointer"))}
    for what, look in fine.items():
        done, r = await attempt(button, look, "click", "1")
        check(f"on top: {what}: clicked", done and r["ok"], r)
    done, r = await attempt(thing(1, "Choose", "button"), spot(part(tag="input", own=True), part(tag="label", item=True)), "click", "1")
    check("on top: the box behind a label that is the item: clicked", done, r)
    bad = {"a cover": spot(part(role="button"), part(tag="body")), "nothing": spot(), "another frame's cover": spot(it, uncovered=False),
           "a link": spot(part(tag="a", href=True), it), "another button": spot(part(tag="button"), it),
           "a field": spot(part(tag="input"), it), "a page inside": spot(part(tag="iframe"), it),
           "another control's label": spot(part(tag="label", control=True), it), "something with a role": spot(part(role="switch"), it),
           "something with onclick": spot(part(onclick=True), it), "something with tabindex": spot(part(tabindex=True), it),
           "an editable box": spot(part(editable=True), it), "its own pointing hand": spot(part(cursor="pointer"), it),
           "a control under plain text": spot(part(tag="span"), part(tag="a", href=True), it),
           "a report that makes no sense": {"under": "x"}, "a report without a spot": {"under": None}}
    for what, look in bad.items():
        done, r = await attempt(button, look, "click", "1")
        check(f"on top: {what}: no click", not done and "covered" in r["text"], r)
    written = part(role="textbox", editable=True, item=True)
    done, r = await attempt(box, spot(part(tag="p", editable=True), written), "type", "1", "x")
    check("typing: the box's own text on top: typed", done and r["ok"], r)
    done, r = await attempt(box, spot(part(role="button", editable=True), written), "type", "1", "x")
    check("typing: a homemade button inside the box at the spot: nothing typed", not done and "covered" in r["text"], r)
    done, r = await attempt(button, {"ok": False, "code": "gone"}, "click", "1")
    check("a look that fails: its reason is given and nothing is clicked", not done and "no longer there" in r["text"], r)

    hand = part(item=True, cursor="pointer")
    async def homemade(label, visible=None, look=None, **full):
        item = thing(1, label[:80], "clickable", texts={"visible": label if visible is None else visible})
        item["full"] = {"label": len(label), "visible": len(label if visible is None else visible), **full}
        return await attempt(item, look or spot(hand), "click", "1")
    for what, call in {"pointing hand, short name": homemade("Next page"), "40 characters": homemade("a" * 40),
                       "a word in another script": homemade("\u6b21\u3078")}.items():
        done, r = await call
        check(f"homemade: {what}: clicked", done and r["ok"], r)
    for what, call in {"no pointing hand": homemade("Next page", look=spot(part(item=True))),
                       "a picture as cursor": homemade("Next page", look=spot(part(item=True, cursor="url(x.png), pointer"))),
                       "41 characters": homemade("a" * 41), "only a symbol": homemade("\u2713"),
                       "a short name on a long block": homemade("Next", "word " * 20), "lengths missing": homemade("Next", look=dict(spot(hand), full={})),
                       }.items():
        done, r = await call
        check(f"homemade: {what}: only looked at", not done and "only looks" in r["text"], r)
    done, r = await homemade("Next", look=spot(part(role="button"), part(tag="body")))
    check("homemade: covered: no click", not done and "covered" in r["text"], r)


async def stop_pages(zov, chrome):
    """Commit 3: nothing is clicked or typed on sign-in, password, payment and captcha pages."""
    async def attempt(item, *frames, at=0, cmd="click", **look):
        await asyncio.gather(terminal("list"), chrome.answer(ok=True, items=[item], skipped=0, frames=[MAIN]))
        chrome.looks = {1: dict(look, frames=list(frames), frame=at)}
        words = (cmd, "1", "x") if cmd == "type" else (cmd, "1")
        got = asyncio.ensure_future(chrome.answer(ok=True, role=item["role"]))
        r = await terminal(*words)
        if not got.done():
            await asyncio.sleep(0.05)
        reached = got.done() and got.result()["cmd"] == cmd
        if not got.done():
            await terminal("scroll", "down")
            await got
        chrome.looks = {}
        return reached, r

    def frame(title="Fine", url="https://example.org/fine", parent=0, **more):
        return dict({"url": url, "title": title, "fields": [], "read": True, "shown": True, "parent": parent}, **more)

    def field(kind="text", hint=""):
        return {"type": kind, "autocomplete": hint}

    button, box = thing(1, "Next"), thing(1, "Notes", "text box")
    stops = {
        "a checkout title": [dict(MAIN, title="Checkout - Shop")],
        "a sign-in title in another language": [dict(MAIN, title="Anmelden")],
        "a sign-in title with an invisible hyphen": [dict(MAIN, title="Pass\u00adword")],
        "a payment address": [dict(MAIN, url="https://shop.example/payment/3")],
        "a coded address": [dict(MAIN, url="https://x.example/sign%2Din")],
        "a route after #": [dict(MAIN, url="https://x.example/#/checkout")],
        "a password box": [dict(MAIN, fields=[field("password")])],
        "a card field": [dict(MAIN, fields=[field(hint="section-a billing cc-number")])],
        "a one-time code field": [dict(MAIN, fields=[field(hint="one-time-code")])],
        "a captcha in a frame from another site": [MAIN, frame("", "https://other.example/recaptcha/api2/anchor")],
        "a card field in a frame inside a frame": [MAIN, frame(), frame(parent=1, fields=[field(hint="cc-csc")])],
        "a frame that can't be read but whose address says it": [MAIN, frame("", "https://pay.example/checkout", read=False)],
    }
    for what, frames in stops.items():
        for item, cmd in ((button, "click"), (box, "type")):
            reached, r = await attempt(item, *frames, cmd=cmd)
            check(f"stop page: {what}: no {cmd}", not reached and "This part is yours" in r["text"], r)
    stops["a password shown as plain text"] = [dict(MAIN, fields=[dict(field(), words="Show password")])]
    stops["a box named for a password"] = [dict(MAIN, fields=[dict(field(), words="user Password")])]
    for what in ("a password shown as plain text", "a box named for a password"):
        for item, cmd in ((button, "click"), (box, "type")):
            reached, r = await attempt(item, *stops[what], cmd=cmd)
            check(f"stop page: {what}: no {cmd}", not reached and "This part is yours" in r["text"], r)
    for item, cmd in ((button, "click"), (box, "type")):  # the extension's yes/no for the password rule
        reached, r = await attempt(item, dict(MAIN, password_page=True), cmd=cmd)
        check(f"stop page: \"password\" and a plain text box: no {cmd}", not reached and "This part is yours" in r["text"], r)
    for what, answer in (("no answer", None), ("an answer that isn't yes or no", "no")):
        reached, r = await attempt(button, dict(MAIN, password_page=answer))
        check(f"the password rule gave {what}: no click", not reached and "couldn't check" in r["text"], r)
    fine = {"an ordinary page": [MAIN], "an ordinary search box": [dict(MAIN, fields=[dict(field("search"), words="Search Go")])],
            "a frame that isn't shown and can't be read": [MAIN, frame(shown=False, read=False)],
            "a word only in the site's name or the question part": [dict(MAIN, url="https://payment.example/news?next=login#login")],
            "a field with an ordinary hint": [dict(MAIN, fields=[field(hint="street-address")])],
            "a password box in a frame that isn't shown": [MAIN, frame(shown=False, fields=[field("password")])]}
    for what, frames in fine.items():
        reached, r = await attempt(button, *frames)
        check(f"not a stop page: {what}: clicked", reached and r["ok"], r)
    for what, frames in {"a hidden frame": [MAIN, frame("Login", shown=False)],
                         "a frame inside a hidden frame": [MAIN, frame(shown=False), frame("Login", parent=1)]}.items():
        reached, r = await attempt(button, *frames)
        check(f"{what} that hits: no click, with a reason of its own", not reached and "hidden part" in r["text"], r)
        check("...and its own code in the log", "webhands: click stop_hidden" in LOG.getvalue())
    unread = frame(read=False)
    for what, frames, at in (("the item's own frame", [MAIN, unread], 1), ("a frame around it", [MAIN, unread, frame(parent=1)], 2),
                             ("the page itself", [dict(MAIN, read=False)], 0)):
        reached, r = await attempt(button, *frames, at=at)
        check(f"{what} can't be read: no click", not reached and "couldn't check" in r["text"], r)
    for what, frames, at in (("no frames", [], 0), ("a frame that isn't there", [MAIN], 4), ("no frame given", [MAIN], None),
                             ("frames in a circle", [MAIN, frame(parent=2), frame(parent=1)], 1),
                             ("a frame with no page around it", [MAIN, frame(parent=None)], 1),
                             ("fields that make no sense", [dict(MAIN, fields="x")], 0)):
        reached, r = await attempt(button, *frames, at=at)
        check(f"a report with {what}: no click", not reached and "couldn't check" in r["text"], r)
    # A frame on show that can't be read: one more look, and then no.
    bad, good = {"frames": [MAIN, frame("", "https://ads.example/x", read=False)]}, {"frames": [MAIN, frame()]}
    for item, cmd in ((button, "click"), (box, "type")):
        for what, looks, works in (("reads on the second look", [bad, good], True), ("never reads", [bad], False)):
            await asyncio.gather(terminal("list"), chrome.answer(ok=True, items=[item], skipped=0, frames=[MAIN]))
            chrome.looks, chrome.looked = {1: [dict(look, frame=0) for look in looks]}, 0
            got = asyncio.ensure_future(chrome.answer(ok=True, role=item["role"]))
            r = await terminal(*((cmd, "1", "x") if cmd == "type" else (cmd, "1")))
            await asyncio.sleep(0.05)
            reached = got.done() and got.result()["cmd"] == cmd
            if not got.done():
                await terminal("scroll", "down")
                await got
            twice = chrome.looked == 2
            chrome.looks = {}
            check(f"another frame that {what}: {cmd if works else 'no ' + cmd}, after two looks",
                  reached == works and twice and (r["ok"] if works else "couldn't check" in r["text"]), (r, reached, twice))
    for what, item in {"I'm not a robot": thing(1, "I'm not a robot", "checkbox"), "Sign in": thing(1, "Sign in"),
                       "a description that says it": thing(1, "Next", texts={"description": "Goes to checkout"}),
                       "an HTML name that says it": thing(1, "Next", texts={"name": "login"})}.items():
        reached, r = await attempt(item, MAIN)
        check(f"item: {what}: left to the user", not reached and "left it to you" in r["text"], r)
    reached, r = await attempt(thing(1, "Verification code", "text box"), MAIN, cmd="type")
    check("item: a box for a code: nothing typed", not reached and "left it to you" in r["text"], r)
    kept = S.checks.words.BLOCKED_PAGE_FILE
    for what, content in (("missing", None), ("empty", "# nothing\n")):
        S.checks.words.BLOCKED_PAGE_FILE = SCRATCH / f"{what}.txt"
        if content is not None:
            S.checks.words.BLOCKED_PAGE_FILE.write_text(content)
        reached, r = await attempt(button, MAIN)
        check(f"the word list is {what}: no click", not reached and "couldn't check" in r["text"], r)
    S.checks.words.BLOCKED_PAGE_FILE = kept
    r, _ = await asyncio.gather(terminal("list"), chrome.answer(ok=True, items=[button], skipped=0, frames=stops["a password box"]))
    check("a stop page can still be listed", r["ok"], r)
    r, _ = await asyncio.gather(terminal("scroll", "down"), chrome.answer(ok=True))
    check("...and scrolled", r["ok"], r)


async def ask_first(zov, chrome):
    """Commit 5: send, pay, delete, merge and comment are asked about first, and only "yes" clicks."""
    async def attempt(item, looks=None, cmd="click", says=False):
        """(clicked or typed?, the answer, what was asked)"""
        await asyncio.gather(terminal("list"), chrome.answer(ok=True, items=[item], skipped=0))
        chrome.looks, chrome.looked = ({1: looks} if looks else {}), 0
        ASKER.asked, ASKER.says = [], says
        words = (cmd, "1", "x") if cmd == "type" else (cmd, "1")
        got = asyncio.ensure_future(chrome.answer(ok=True, role=item["role"]))
        r = await terminal(*words)
        await asyncio.sleep(0.02)
        reached = got.done() and got.result()["cmd"] == cmd
        chrome.looks = {}
        if not got.done():
            await terminal("scroll", "down")
            await got
        return reached, r, list(ASKER.asked)

    asks = {"send": ["Send", "Post", "Submit", "Publish", "Share", "Upload", "Reply all", "Enviar", "\u53d1\u9001", "\u27a4", "paper plane"],
            "pay": ["Pay", "Buy now", "Place order", "Add to cart", "Subscribe", "Kaufen", "\U0001f6d2"],
            "delete": ["Delete", "Remove", "Discard", "Close account", "Empty trash", "L\u00f6schen", "\U0001f5d1\ufe0f"],
            "merge": ["Merge", "Merge pull request"], "comment": ["Comment"]}
    for family, labels in asks.items():
        for label in labels:
            reached, r, asked = await attempt(thing(1, label))
            check(f"{family}: {label!r} asks first, and no answer of yes means no click",
                  not reached and len(asked) == 1 and "didn't say yes" in r["text"], (r, asked))
            check("...with the right buttons", asked and asked[0][1:] == (("Send", "Don't send") if family == "send" else ("Do it", "Don't")), asked)
    for label in ("OK", "Continue", "Accept", "Yes", "Save", "Log out", "Next", "12 comments", "Archive", "Unfollow", "Block",
                  "Reset", "\u2713", "\u2764", "Signature", "Payroll"):
        reached, r, asked = await attempt(thing(1, label))
        check(f"{label!r} is just clicked", reached and r["ok"] and not asked, (r, asked))
    for kind in ("label", "visible", "title", "value", "alt", "name", "description", "inner"):
        reached, r, asked = await attempt(thing(1, texts={"visible": "OK", kind: "Delete"}))
        check(f"a word in its {kind} counts", not reached and len(asked) == 1, asked)
    reached, r, asked = await attempt(thing(1, input="submit"))
    check("a bare submit input asks", not reached and asked and "submit" in asked[0][0], asked)
    reached, r, asked = await attempt(thing(1, "word " * 100))
    check("a text too long to have been read to its end asks", not reached and len(asked) == 1, asked)
    for what, label in {"a soft hyphen": "De\u00adlete", "a zero-width space": "De\u200blete", "a joiner": "Se\u200cnd",
                        "a soft hyphen in another language": "L\u00f6\u00adschen", "an invisible letter": "De\u3164lete",
                        "a Cyrillic letter that looks the same": "D\u0435lete", "a Greek one": "Send m\u03bfre"}.items():
        reached, r, asked = await attempt(thing(1, label))
        check(f"{what} inside the word: still asks", not reached and len(asked) == 1, (r, asked))
    reached, r, asked = await attempt(thing(1, "Fine", unread=True))
    check("words in it that couldn't be read: asks", not reached and asked and "\u201cFine\u201d" in asked[0][0], asked)
    reached, r, asked = await attempt(thing(1, "10 \u00b5m"))
    check("a unit is no trick", reached and not asked, asked)
    for label in ("\u041f\u0440\u0438\u0432\u0435\u0442", "T\u30b7\u30e3\u30c4", "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645", "Zoom-\u0437\u0432\u043e\u043d\u043e\u043a"):
        reached, r, asked = await attempt(thing(1, label))
        check(f"an ordinary word in another alphabet is just clicked: {label!r}", reached and not asked, (r, asked))
    hand = {"under": {"inside": True, "uncovered": True, "chain": [part(item=True, cursor="pointer")]}}
    reached, r, asked = await attempt(thing(1, "Delete", "clickable"), looks=hand)
    check("a homemade Delete box asks, and no means no click", not reached and len(asked) == 1, asked)
    reached, r, asked = await attempt(thing(1, "Delete", "clickable"), looks=hand, says=True)
    check("...and yes clicks", reached, r)

    def popup(*lines, long=False):
        return {"popup": {"text": list(lines), "long": long, "missing": 0}}
    for line in ("Delete this?", "Send the message now?", "De\u00adlete this?", "D\u0435lete this?", "Merge"):
        reached, r, asked = await attempt(thing(1, "OK"), looks=popup("Are you sure?", line, "OK"))
        check(f"\"OK\" in a popup that says {line!r} asks first, with Do it",
              not reached and len(asked) == 1 and asked[0][1:] == ("Do it", "Don't") and "\u201cOK\u201d (" in asked[0][0], (r, asked))
    reached, r, asked = await attempt(thing(1, "OK"), looks=popup("Delete this?", "OK"), says=True)
    check("...and yes clicks", reached and r["ok"], r)
    reached, r, asked = await attempt(thing(1, "OK"), looks=popup("Saved.", "OK"))
    check("\"OK\" under \"Saved.\" is just clicked", reached and not asked, (r, asked))
    reached, r, asked = await attempt(thing(1, "OK"), looks=popup("Saved.", long=True))
    check("a popup too long to check asks", not reached and len(asked) == 1 and "too long" in asked[0][0], asked)
    for what, sent in (("isn't there", "x"), ("makes no sense", {"popup": "x"}), ("has no length", {"popup": {"text": []}})):
        if sent == "x":
            old, chrome.look = chrome.look, lambda n, look=chrome.look: {k: v for k, v in look(n).items() if k != "popup"}
        reached, r, asked = await attempt(thing(1, "OK"), looks=None if sent == "x" else sent, says=True)
        if sent == "x":
            chrome.look = old
        check(f"word on the popup {what}: no click", not reached and not asked and "couldn't check" in r["text"], r)
    reached, r, asked = await attempt(thing(1, "Notes", "text box"), looks=popup("Delete this?"), cmd="type")
    check("typing in a box in such a popup asks nothing", reached and not asked, (r, asked))

    reached, r, asked = await attempt(thing(1, "Send"), says=True)
    check("yes: clicked, after a second look", reached and r["ok"] and chrome.looked == 2, (r, chrome.looked))
    check("the question names the button and the site", asked == [("May I press \u201cSend\u201d on example.org?", "Send", "Don't send")], asked)
    reached, r, asked = await attempt(thing(1, "OK", texts={"description": "Delete  the\u202e\n account " + "x" * 90}))
    check("the word that made it ask is shown too, cleaned and short", asked and "\u201cOK\u201d (Delete the account x" in asked[0][0]
          and asked[0][0].isprintable() and len(asked[0][0]) < 200, asked)
    for says in (1, "yes", None):
        reached, r, asked = await attempt(thing(1, "Send"), says=says)
        check(f"only a plain yes counts, not {says!r}", not reached, r)
    reached, r, asked = await attempt(thing(1, "Send", "text box"), cmd="type")
    check("typing in a box called Send asks nothing", reached and not asked, (r, asked))

    # A second look taken for an unreadable frame must not forget what the first one saw change.
    dark = {"frames": [MAIN, dict(MAIN, parent=0, read=False, shown=True)]}
    reached, r, asked = await attempt(thing(1, "Send"), looks=[{}, dict(dark, same=False), {}], says=True)
    check("after yes: changed, then one frame unreadable for a moment: still no click",
          not reached and "changed just before" in r["text"], (r, chrome.looked))

    # Fix 4: after yes everything must be as it was, and the page is judged again.
    for what, second, why in (("the button's row, its boxes or the address changed", {"same": False}, "changed just before"),
                              ("no word on whether anything changed", {"same": None}, "changed just before"),
                              ("it became a payment page", {"frames": [dict(MAIN, title="Checkout")]}, "This part is yours"),
                              ("something slid over it", {"under": {"uncovered": True, "chain": [part(role="button")]}}, "covered"),
                              ("it went away", {"ok": False, "code": "gone"}, "no longer there")):
        reached, r, asked = await attempt(thing(1, "Send"), looks=[{}, second], says=True)
        check(f"yes, but meanwhile {what}: no click", not reached and len(asked) == 1 and why in r["text"], r)

    async def page_changes():
        chrome.send({"event": "changed"})
        await asyncio.sleep(5)
        return True
    reached, r, asked = await attempt(thing(1, "Send"), says=page_changes)
    check("the page changes while the question is up: the question ends, no click", not reached and "page changed" in r["text"], r)

    async def breaks():
        raise RuntimeError(SECRET)
    reached, r, asked = await attempt(thing(1, "Send"), says=breaks)
    check("a question that can't be shown: no click", not reached and "couldn't" in r["text"], r)
    zov._ask_user = None
    reached, r, asked = await attempt(thing(1, "Send"), says=True)
    check("no way to ask: no click", not reached and "couldn't" in r["text"], r)
    zov._ask_user = ASKER

    kept = S.checks.ASK_FILE
    whole = kept.read_text(encoding="utf-8")
    broken = {"missing": None, "empty": b"", "only comments": b"# x\n[send]\n", "unreadable": b"[send]\nen: \xff\xfe send\n",
              "without its delete part": whole.replace("[delete]", "[other]").encode()}
    for what, content in broken.items():
        S.checks.ASK_FILE = SCRATCH / f"asks {what}"
        if content is not None:
            S.checks.ASK_FILE.write_bytes(content)
        for item, cmd in ((thing(1, "Next"), "click"), (thing(1, "Notes", "text box"), "type")):
            reached, r, asked = await attempt(item, cmd=cmd, says=True)
            check(f"the ask-first list is {what}: no {cmd}", not reached and "clicks nothing" in r["text"], r)
    S.checks.ASK_FILE = kept
    old = {e.raw for e in S.checks.words.load(S.checks.words.FORBIDDEN_FILE)}
    new = {e.raw for entries in S.checks.load_asks(kept).values() for e in entries}
    check("every entry but comment and merge comes from the old list", new - old == {"=comment", "merge"}, new - old)


class Esc:
    """Stands for the hold on the Esc key. `press()` is the user pressing it, from another thread as in real life."""

    def __init__(self):
        self.free, self.tried, self.held, self.on_escape = True, 0, 0, None

    def __call__(self, on_escape, _seconds):
        self.on_escape = on_escape
        return self

    def acquire(self):
        self.tried += 1
        self.held += self.free
        return self.free

    def release(self):
        self.held -= 1

    async def press(self):
        await asyncio.to_thread(self.on_escape)


ESC = Esc()


AWAY = [False]


class Clock:
    """Seconds that pass only when a test says so."""
    now = 0.0

    def __call__(self):
        return self.now


CLOCK = Clock()


def kept(zov):
    """The words of the request Zov holds, "" for none."""
    return getattr(zov._request, "text", zov._request) or ""


async def confirm(text):
    """The user sets a request in the terminal and clicks yes in the bubble."""
    ASKER.says = True
    r = await terminal("request", *text.split(" "))
    ASKER.says, ASKER.asked = False, []
    return r


async def the_request(zov, chrome):
    """Commit 6: the request is the user's, and only its own https addresses are opened."""
    async def opens(url, **more):
        got = asyncio.ensure_future(chrome.answer(ok=True))
        r = await asyncio.to_thread(CLI.ask, {"cmd": "open", "args": dict({"url": url}, **more)})
        await asyncio.sleep(0.02)
        reached = got.done()
        if not reached:
            await terminal("list")
            await got
        return reached, r

    url = "https://example.org/a?b=1"
    zov._request = None
    reached, r = await opens(url)
    check("open with no request: refused", not reached and "doesn't know what you asked" in r["text"], r)
    reached, r = await opens(url, request=f"open {url}", text=f"open {url}")
    check("a request sent along with the command is ignored", not reached and "doesn't know what you asked" in r["text"], r)
    try:
        S.check_command({"cmd": "request", "args": {"text": "x"}})
        refused = False
    except S.Refused:
        refused = True
    r = await zov._run({"cmd": "request", "args": {"text": f"open {url}"}})
    check("request isn't one of the commands a model can give", refused and not r["ok"] and not kept(zov), r)

    ASKER.says, ASKER.asked = False, []
    r = await terminal("request", "open", url)
    check("a request without a yes in the bubble isn't kept", not r["ok"] and not kept(zov) and "didn't say yes" in r["text"], r)
    check("...and the bubble showed all of it", ASKER.asked == [(f"Use this as your request to Zov?\n\nopen {url}", "Use it", "Don't")], ASKER.asked)
    for bad in ("", "   ", "a\nb", "x" * 501, 5, None):
        ASKER.asked = []
        ASKER.says = True
        r = await zov._set_request({"cmd": "request", "args": {"text": bad}})
        check(f"no request: {str(bad)[:8]!r}", not r["ok"] and not kept(zov) and not ASKER.asked, r)
    r = await zov._set_request({"cmd": "request", "args": url})
    check("...nor something that isn't one", not r["ok"] and not kept(zov), r)
    zov._ask_user = None
    r = await terminal("request", "open", url)
    check("no way to ask: not kept", not r["ok"] and not kept(zov), r)
    zov._ask_user = ASKER

    async def page_changes():
        chrome.send({"event": "changed"})
        await asyncio.sleep(0.2)
        return True
    ASKER.says = page_changes
    r = await terminal("request", f"open ({url}), then \u201chttps://example.org/q\u201d and http://example.org/plain now")
    check("yes in the bubble: kept, whatever the page does meanwhile", r["ok"] and url in kept(zov), r)
    ASKER.says = False
    for good in (url, "https://example.org/q"):
        reached, r = await opens(good)
        check(f"an address written in the request is opened: {good}", reached and r["ok"], r)
    for bad, why in {"https://example.org/a": "isn't written", "https://example.org/a?b=12": "isn't written", "https://EXAMPLE.org/a?b=1": "isn't written",
                     "https://evil.example/": "isn't written", "http://example.org/plain": "only https", "https://": "didn't understand",
                     "http://127.0.0.1:80/x": "only https"}.items():
        reached, r = await opens(bad)
        check(f"not opened: {bad}", not reached and why in r["text"], r)
    r, _ = await asyncio.gather(terminal("end"), chrome.answer(ok=True))
    check("end keeps the request", r["ok"] and bool(kept(zov)))
    check("the request is never in the log", "example.org/q" not in LOG.getvalue() and "webhands: request ok" in LOG.getvalue())


async def no_made_up(zov, chrome):
    """Commit 7: typed text brings in no contact the user didn't write."""
    async def types(text, **more):
        await asyncio.gather(terminal("list"), chrome.answer(ok=True, items=[thing(1, "Notes", "text box")], skipped=0))
        got = asyncio.ensure_future(chrome.answer(ok=True, role="text box"))
        r = await asyncio.to_thread(CLI.ask, {"cmd": "type", "args": dict({"n": 1, "text": text}, **more)})
        await asyncio.sleep(0.02)
        reached = got.done()
        if not reached:
            await terminal("list")
            await got
        return reached, r

    zov._request = None
    reached, r = await types("hello")
    check("type with no request: refused", not reached and "doesn't know what you asked" in r["text"], r)
    reached, r = await types("ann@example.org", request="write to ann@example.org")
    check("a contact only in the command's own request field: refused", not reached, r)
    await confirm("tell ann@example.org or 0300 123 4567 about https://example.org/x and https://example.org/")
    for text in ("ann@example.org", "Call 0300 123 4567", "see https://example.org/x.", "just words", "at 5 pm on 2026-12-24",
                 "example.org", "example.org/x", "e.g. 3.50 at 5 p.m.", "wait...what", "No.4 is v1.2"):
        reached, r = await types(text)
        check(f"typed: {text!r}", reached and r["ok"], r)
    for text in ("bob@example.org", "Call 0300 999 4567", "see https://evil.example/x", "ann@example.org and bob@example.org",
                 "evil.example", "go to evil.example/reset?x=1.", "bob [at] evil.example", "Example.org.evil.example", ".evil.example/x",
                 "evil.example-"):
        reached, r = await types(text)
        check(f"not typed: {text!r}", not reached and "isn't in your request" in r["text"], r)
    check("...and the refusal repeats none of it", "bob@" not in LOG.getvalue() and "evil" not in LOG.getvalue())


async def limits(zov, chrome):
    """Commit 8: 30 actions, 5 minutes and 4 new tabs for one request, and only a new request starts over."""
    url = "https://example.org/x"

    async def does(*words, looks=None, **reply):
        """(did it reach the page?, the answer)"""
        chrome.looks = {1: looks} if looks else {}
        got = asyncio.ensure_future(chrome.answer(**dict({"ok": True, "role": "button", "items": [thing(1, "Next")]}, **reply)))
        r = await terminal(*words)
        await asyncio.sleep(0.01)
        reached = got.done()
        if not reached:
            await terminal("end")
            await got
        chrome.looks = {}
        return reached, r

    async def fresh():
        """A new request the user said yes to, and a list."""
        await confirm(f"open {url}")
        await does("list")

    zov._request = None
    await does("list")
    for words in (("click", "1"), ("type", "1", "x"), ("scroll", "down"), ("open", url)):
        reached, r = await does(*words)
        check(f"without a request nothing is done: {words[0]}", not reached and "doesn't know what you asked" in r["text"], r)
        await does("list")
    await fresh()
    done = [(await does("scroll", "down"))[0] for _ in range(29)]
    reached, r = await does("click", "1")
    check("30 actions are done", all(done) and reached, r)
    for words in (("click", "1"), ("scroll", "down"), ("open", url)):
        await does("list")
        reached, r = await does(*words)
        check(f"the 31st isn't: {words[0]}", not reached and "30 things" in r["text"], r)
    reached, r = await does("list")
    check("looking still works", reached and r["ok"], r)
    await does("end")
    reached, r = await does("scroll", "down")
    check("end starts nothing over", not reached and "30 things" in r["text"], r)
    ASKER.says = False
    await terminal("request", "something", "else")
    reached, r = await does("scroll", "down")
    check("nor does a request without a yes", not reached and "30 things" in r["text"], r)
    await fresh()
    reached, r = await does("scroll", "down")
    check("a new request does", reached and r["ok"], r)

    CLOCK.now += 299
    reached, r = await does("scroll", "down")
    check("just under 5 minutes: done", reached, r)

    async def slowly():
        CLOCK.now += 50
        return True
    await does("list", items=[thing(1, "Send")])
    ASKER.says = slowly
    reached, r = await does("click", "1", items=[])
    check("the time you take to answer doesn't count", reached and r["ok"], r)
    CLOCK.now += 1
    reached, r = await does("scroll", "down")
    check("5 minutes: no more", not reached and "5 minutes" in r["text"], r)

    await fresh()
    CLOCK.now += 299
    await does("list")

    def later():  # time passes between the look and the click
        CLOCK.now += 5
        return {}
    usual, chrome.look = chrome.look, lambda n: (later(), usual(n))[1]
    reached, r = await does("click", "1")
    chrome.look = usual
    check("the time is checked again right before the click", not reached and "5 minutes" in r["text"], r)

    await fresh()
    opened = [(await does("open", url))[0] for _ in range(4)]
    reached, r = await does("open", url)
    check("4 tabs are opened, the 5th isn't", all(opened) and not reached and "4 new tabs" in r["text"], r)
    await does("list")
    reached, r = await does("click", "1", looks={"opens_tab": True})
    check("...nor by a link that opens one", not reached and "4 new tabs" in r["text"], r)
    await does("list")
    reached, r = await does("click", "1", new_tab=True)
    check("a page's own script can still open one more", reached and r["ok"], r)
    await does("list")
    reached, r = await does("click", "1")
    check("...and then nothing more is done for this request", not reached and "4 new tabs" in r["text"], r)
    await fresh()
    await does("click", "1", new_tab=True)
    check("a tab a click opened counts", zov._request.tabs == 1 and zov._request.steps == 1, vars(zov._request))
    await does("click", "1", ok=False, code="error")
    check("an action that failed counts too", zov._request.steps == 2, vars(zov._request))


async def esc_stops(zov, chrome):
    """Commit 9: Esc is held only while Zov acts or asks, and ends everything."""
    url = "https://example.org/x"

    async def fresh(label="Next"):
        await confirm(f"open {url}")
        await asyncio.gather(terminal("list"), chrome.answer(ok=True, items=[thing(1, label)], skipped=0))
        ESC.tried = 0

    async def ended():
        """The next thing the browser is told, which must be to let go."""
        message = await asyncio.to_thread(chrome.read)
        chrome.send({"id": message["id"], "ok": True})
        return message["cmd"]

    await fresh()
    check("not held for looking", ESC.tried == 0 and ESC.held == 0)
    during = []

    async def clicked():
        message = await chrome.next()
        during.append(ESC.held)
        chrome.send({"id": message["id"], "ok": True, "role": "button"})
    r, _ = await asyncio.gather(terminal("click", "1"), clicked())
    check("held during a click, and let go after it", r["ok"] and during == [1] and ESC.held == 0 and ESC.tried == 1, (r, during, ESC.held))

    for how in ("taken by another program", "with no way to hold it"):
        await fresh()
        ESC.free = False
        zov._make_esc = ESC if how.startswith("taken") else None
        looked = chrome.looked
        for words in (("click", "1"), ("scroll", "down"), ("open", url), ("request", "another", "thing")):
            ESC.tried = 0
            ASKER.says, ASKER.asked = True, []
            r = await terminal(*words)
            check(f"Esc {how}: no {words[0]}, tried once at most", not r["ok"] and "Esc key" in r["text"] and ESC.tried <= 1
                  and chrome.looked == looked and not ASKER.asked, r)
        ESC.free, ESC.held, zov._make_esc = True, 0, ESC
        check("...the request is still the old one", url in kept(zov))

    async def pressed_while_asked():
        asked_with.append(ESC.held)
        await ESC.press()
        await asyncio.sleep(5)
        return True
    asked_with = []
    await fresh("Send")
    ASKER.says = pressed_while_asked
    r, told = await asyncio.gather(terminal("click", "1"), answer_look_then(chrome, ended))
    check("Esc while the question is up: no click, the tab is let go", not r["ok"] and "Stopped with Esc" in r["text"] and told == "end"
          and asked_with == [1], (r, told))
    check("...and the request is gone", kept(zov) == "" and ESC.held == 0)
    for words in (("open", url), ("type", "1", "x"), ("click", "1"), ("scroll", "down")):
        r = await terminal(*words)
        check(f"after Esc: {words[0]} refused", not r["ok"] and "doesn't know what you asked" in r["text"], r)

    await fresh()

    async def pressed_while_clicking():
        first = await chrome.next()
        await ESC.press()
        return first["cmd"], await ended()
    r, told = await asyncio.gather(terminal("click", "1"), pressed_while_clicking())
    check("Esc during a click: told honestly that it may have happened, tab let go, request gone",
          not r["ok"] and "may already have happened" in r["text"] and told == ("click", "end") and kept(zov) == "", (r, told))

    await fresh()
    ASKER.says = pressed_while_asked
    r, told = await asyncio.gather(terminal("request", "something", "new"), ended())
    check("Esc while a request is being confirmed: not kept, and the old one is gone too",
          not r["ok"] and "Stopped with Esc" in r["text"] and kept(zov) == "", (r, told))


async def answer_look_then(chrome, then):
    """Answers looks by itself and hands the first thing that isn't one to `then`."""
    message = await asyncio.to_thread(chrome.read)
    assert message["cmd"] == "peek"
    chrome.send(dict(chrome.look(message["args"]["n"]), id=message["id"]))
    return await then()


async def away(zov, chrome):
    """Commit 10: with the user gone or the screen locked, Zov only looks."""
    url = "https://example.org/x"
    await confirm(f"open {url}")
    AWAY[0] = True
    r, _ = await asyncio.gather(terminal("list"), chrome.answer(ok=True, items=[thing(1, "Next")], skipped=0))
    check("away: list still works", r["ok"], r)
    looked = chrome.looked
    for words in (("click", "1"), ("type", "1", "x"), ("scroll", "down"), ("open", url), ("end",), ("request", "x")):
        ASKER.says, ASKER.asked = True, []
        r = await terminal(*words)
        check(f"away: {words[0]} refused", not r["ok"] and "away" in r["text"] and chrome.looked == looked and not ASKER.asked, r)
    AWAY[0] = False
    ASKER.says = False
    usual = chrome.look

    def leaves(n):
        AWAY[0] = True
        return usual(n)
    chrome.look = leaves
    got = asyncio.ensure_future(chrome.answer(ok=True, role="button"))
    r = await terminal("click", "1")
    await asyncio.sleep(0.02)
    reached = got.done()
    chrome.look, AWAY[0] = usual, False
    check("left between the look and the click: no click", not reached and not r["ok"] and "away" in r["text"], r)
    if not reached:
        await terminal("end")
        await got
    await asyncio.gather(terminal("list"), chrome.answer(ok=True, items=[thing(1, "Next")], skipped=0))
    r, _ = await asyncio.gather(terminal("click", "1"), chrome.answer(ok=True, role="button"))
    check("back again: it clicks", r["ok"], r)
    zov_without = S.WebHandsServer(SCRATCH / "x.sock", lambda *_: None)
    check("no way to tell: counts as away", zov_without._away() is True)

    from Xlib import display

    from clicky.input import idle
    screen = display.Display()  # kept open: a test screen starts over each time its last program leaves
    kept_idle, kept_lock, kept_login = idle.idle_seconds, idle.screen_locked, idle._login_session
    for seconds, locked, expected in ((0.0, False, False), (59.9, False, False), (60.0, False, True), (None, False, True),
                                      (0.0, True, True), (0.0, None, True)):
        idle.idle_seconds, idle.screen_locked = lambda s=seconds: s, lambda v=locked: v
        check(f"idle {seconds}, locked {locked}: away is {expected}", idle.is_away() is expected)
    idle.idle_seconds, idle.screen_locked = kept_idle, kept_lock
    for session, expected in (({"Active": True, "LockedHint": False}, False), ({"Active": True, "LockedHint": True}, True),
                              ({"Active": False, "LockedHint": False}, True), (None, None), ({}, None)):
        idle._login_session = lambda s=session: s
        check(f"the login service says {session}: locked is {expected}", idle.screen_locked() is expected, idle.screen_locked())
    idle._login_session = kept_login
    screen.close()


def model_list():
    """Commit 11: what a model may see of a list. Nothing sends it anywhere yet (step 7 does)."""
    from clicky.privacy import gate
    see = S.checks.for_model
    main_page = dict(MAIN, title="Weekly notes")
    ordinary = [thing(1, "Next"), thing(2, "Notes", "text box", filled=True), thing(3, "Row", "odd role")]
    got = see({"items": ordinary, "frames": [main_page]})
    check("an ordinary list: number, kind, name, filled", got == [(1, "button", "Next", False), (2, "text box", "Notes", True),
                                                                  (3, "clickable", "Row", False)], got)
    check("...its names are text the privacy gate cleared", all(type(i.label) is gate.ClearedText for i in got))
    card = "4111 1111 1111 1111"
    for what, item in {"a card number": thing(1, f"Card {card}"), "a private word": thing(1, "My password"), "a private word with an invisible hyphen": thing(1, "My pass\u00adword"),
                       "a card number only in a longer text": thing(1, "Row", texts={"visible": "x " * 60 + card}),
                       "a card number the short name cuts": dict(thing(1, "y" * 68 + f" {card}"), label=("y" * 68 + f" {card}")[:80])}.items():
        got = see({"items": [item, thing(2, "Next")], "frames": [main_page]})
        check(f"{what}: that item is dropped, the rest stays", [i.n for i in got] == [2], got)
    for what, page in {"a private title": dict(main_page, title="Your bank account statement"), "no title": dict(main_page, title=""),
                       "a private address": dict(main_page, url="https://example.org/medical-records"), "a government address": dict(main_page, url="https://www.irs.gov/x"),
                       "a sign-in page": dict(main_page, title="Log in"), "a password box": dict(main_page, fields=[{"type": "password", "autocomplete": ""}]),
                       "a page that couldn't be read": dict(main_page, read=False)}.items():
        got = see({"items": ordinary, "frames": [page]})
        check(f"{what}: nothing at all", got == [], got)
    inner = {"url": "https://example.org/medical-records", "title": "", "fields": [], "read": True, "shown": True, "parent": 0}
    deeper = dict(inner, url="https://example.org/fine", parent=1)
    got = see({"items": [thing(1, "Next"), thing(2, "Row", frame=1), thing(3, "Row", frame=2)], "frames": [main_page, inner, deeper]})
    check("a private frame gives none of its items, nor do frames inside it", [i.n for i in got] == [1], got)
    for what, reply in {"empty": {}, "no frames": {"items": ordinary}, "frames that aren't": {"items": ordinary, "frames": "x"},
                        "items that aren't": {"items": "x", "frames": [main_page]}, "an item without texts": {"items": [{"n": 1, "label": "x"}], "frames": [main_page]},
                        "an item in no frame": {"items": [thing(1, "Next", frame=9)], "frames": [main_page]}}.items():
        check(f"a reply that makes no sense ({what}): nothing", see(reply) == [], see(reply))
    words_file, S.checks.words.SENSITIVE_FILE = S.checks.words.SENSITIVE_FILE, SCRATCH / "none"
    check("the privacy word list is missing: nothing", see({"items": ordinary, "frames": [main_page]}) == [])
    S.checks.words.SENSITIVE_FILE = words_file


async def main():
    reports = []
    path = S.socket_path()
    zov = S.WebHandsServer(path, lambda text, ok: reports.append((text, ok)), terminal_commands=True,
                           is_relay=lambda _pid: True, reply_timeout_s=3, ask=ASKER, clock=CLOCK, esc=ESC, away=lambda: AWAY[0])
    await zov.start()
    check("the socket is the user's only", stat.S_IMODE(path.stat().st_mode) == 0o600)

    r = await terminal("list")
    check("with no browser connected it says so, in the terminal and the bubble",
          not r["ok"] and "isn't connected" in r["text"] and reports[-1] == (r["text"], False), r)

    chrome = FakeBrowser("chrome")
    check("the relay connects and says which browser", await connected(zov, 1))
    r, _ = await asyncio.gather(terminal("list"), chrome.answer(ok=False, code="not_allowed"))
    check("before the browser allows it, the refusal says how to allow",
          not r["ok"] and "Ctrl+Shift+Y" in r["text"], r)
    check("the terminal has no command that allows", CLI.parse(["allow"]) is None and CLI.parse(["start", "chrome"]) is None)
    for cmd in ("allow", "start"):
        try:
            S.check_command({"cmd": cmd, "args": {}})
            refused = False
        except S.Refused:
            refused = True
        check(f"Zov passes no '{cmd}' command to the browser", refused)

    chrome.send({"event": "allowed"})
    for _ in range(100):
        if zov._current == "chrome":
            break
        await asyncio.sleep(0.02)
    check("when the browser allows, the bubble says so, and until when",
          "Browser allowed" in reports[-1][0] and "until you turn it off" in reports[-1][0], reports[-1])

    await confirm("open https://example.org/ and look")
    chrome.unlimited = zov
    items = [thing(1, SECRET + "\x1b[2J", "text box"), thing(7, "Seven")]
    r, _ = await asyncio.gather(terminal("list"), chrome.answer(ok=True, items=items, skipped=1))
    check("list: items reach the terminal", r["ok"] and r["items"] == as_shown(items), r)
    check("list: the bubble gets a count, never page text", "2 thing" in reports[-1][0] and SECRET not in reports[-1][0]
          and "embedded" in reports[-1][0], reports[-1])
    out = "\n".join(CLI.format_items(r["items"]))
    check("terminal output can't carry escape codes from a page", "\x1b" not in out and SECRET in out, repr(out))

    r, seen = await asyncio.gather(terminal("type", "1", SECRET, "two"), chrome.answer(ok=True, role="text box"))
    check("type passes the words joined", seen["args"] == {"n": 1, "text": SECRET + " two"}, seen)
    check("type: the bubble doesn't repeat the text", SECRET not in r["text"] and "still there" in r["text"], r)

    r, _ = await asyncio.gather(terminal("click", "7"), chrome.answer(ok=False, code="gone"))
    check("a gone number says nothing was clicked", not r["ok"] and "7" in r["text"] and "Nothing was clicked" in r["text"], r)
    r, _ = await asyncio.gather(terminal("click", "1"), chrome.answer(ok=True, role=SECRET, new_tab=True))
    check("a role the page invented never reaches the bubble", SECRET not in r["text"] and "(item)" in r["text"]
          and "still on yours" in r["text"], r)
    r, _ = await asyncio.gather(terminal("click", "1"), chrome.answer(ok=False, code=SECRET))
    check("an unknown failure code becomes a plain error", SECRET not in r["text"] and "error" in r["text"], r)

    frames = [{"url": "https://example.org/" + SECRET, "title": SECRET, "fields": [], "read": True, "parent": None}]
    r, _ = await asyncio.gather(terminal("list"), chrome.answer(ok=True, items=[*items, "junk"], frames=frames, skipped=0))
    check("list: the extra facts stay inside Zov", r["ok"] and r["items"] == as_shown(items) and set(r) == {"ok", "text", "items"}, r)
    try:
        S.check_command({"cmd": "peek", "args": {"n": 1}})
        refused = False
    except S.Refused:
        refused = True
    check("peek is Zov's own: not a terminal command", refused and CLI.parse(["peek", "1"]) is None)
    before = chrome.looked
    await asyncio.gather(terminal("click", "7"), chrome.answer(ok=True, role="button"))
    check("...and Zov looks once before a click", chrome.looked == before + 1)

    await naming(zov, chrome, reports)
    await on_top(zov, chrome)
    await stop_pages(zov, chrome)
    await ask_first(zov, chrome)
    await the_request(zov, chrome)
    await no_made_up(zov, chrome)
    chrome.unlimited = None
    await limits(zov, chrome)
    await esc_stops(zov, chrome)
    await away(zov, chrome)
    model_list()
    await confirm(f"open https://example.org/{SECRET} please")
    await asyncio.gather(terminal("list"), chrome.answer(ok=True, items=items, skipped=0))

    for bad in (["type", "1", "a\nb"], ["type", "1", "a\tb"], ["type", "1", "a\u2028b"], ["open", "file:///etc/passwd"],
                ["open", "javascript:alert(1)"], ["click", "-1"], ["start", "firefox"], ["scroll", "left"]):
        check(f"refused in the terminal: {bad!r}", CLI.parse(bad) is None)
    for bad in ({"cmd": "type", "args": {"n": 1, "text": "a\r"}}, {"cmd": "click", "args": {"n": True}},
                {"cmd": "eval", "args": {}}, "nonsense"):
        try:
            S.check_command(bad)
            refused = False
        except S.Refused:
            refused = True
        check(f"refused by Zov too: {bad!r}", refused)

    async def slow():
        message = await chrome.next()
        second = await terminal("scroll", "down")
        chrome.send({"id": message["id"], "ok": True, "role": "button"})
        return second
    r, second = await asyncio.gather(terminal("click", "1"), slow())
    check("a second command while one runs is refused", r["ok"] and not second["ok"] and "still running" in second["text"], second)

    r, _ = await asyncio.gather(terminal("click", "1"), chrome.next())   # the click itself is never answered
    check("no answer in time is reported", not r["ok"] and "didn't answer" in r["text"], r)

    await asyncio.gather(terminal("list"), chrome.answer(ok=True, items=items, skipped=0))
    other = FakeBrowser("chrome")
    await connected(zov, 2)
    r = await terminal("list")
    check("two copies of one browser: nothing is done", not r["ok"] and "Two copies" in r["text"], r)
    other.close()
    await connected(zov, 1)

    opera = FakeBrowser("opera")
    await connected(zov, 2)
    opera.send({"event": "allowed"})
    old = await asyncio.wait_for(chrome.answer(ok=True), 5)
    check("allowing in the other browser lets go of the first one's tab", old["cmd"] == "end" and zov._current == "opera", old)
    r, seen = await asyncio.gather(terminal("list"), opera.answer(ok=True, items=[]))
    check("commands then go to the browser you allowed", r["ok"] and seen["cmd"] == "list", r)
    r, seen = await asyncio.gather(terminal("end"), opera.answer(ok=True))
    check("end lets go of the tab and keeps the browser used last", r["ok"] and seen["cmd"] == "end" and zov._current == "opera", r)
    memory = SCRATCH / "last-browser"
    kept = S.WebHandsServer(SCRATCH / "other.sock", lambda *_: None, memory=memory)
    kept._use("opera")
    check("the browser used last survives a Zov restart, as a name only",
          S.WebHandsServer(SCRATCH / "other.sock", lambda *_: None, memory=memory)._current == "opera"
          and memory.read_text() == "opera")
    memory.write_text("anything else")
    check("a damaged memory file is ignored", S.WebHandsServer(SCRATCH / "o.sock", lambda *_: None, memory=memory)._current == "")
    check("a saved name is no permission: Zov keeps nothing else", S.memory_path().parent.name == "clicky")
    zov._current = "chrome"
    r, got = await asyncio.gather(terminal("list"), chrome.answer(ok=True, items=[]))
    check("with two browsers, commands go to the one used last", r["ok"] and got["cmd"] == "list", (r, got))
    zov._current = "opera"
    opera.send({"event": "off"})
    for _ in range(100):
        if zov._current == "chrome":
            break
        await asyncio.sleep(0.02)
    check("turning one browser off: the bubble says so, commands go to the other",
          zov._current == "chrome" and "Turned off" in reports[-1][0], reports[-1])
    opera.close()
    await connected(zov, 1)

    r, seen = await asyncio.gather(terminal("open", "https://example.org/" + SECRET), chrome.answer(ok=True))
    check("open is passed to the one connected browser, which decides", r["ok"] and seen["cmd"] == "open", r)
    check("open: the bubble doesn't show the address", SECRET not in r["text"], r)
    check("nothing from the page, the address or the typed text is in the log", SECRET not in LOG.getvalue()
          and "webhands: open ok" in LOG.getvalue(), LOG.getvalue()[-300:])

    await zov.close()
    told = await asyncio.wait_for(asyncio.to_thread(chrome.read), 5)
    check("when Zov quits the relay ends the task in the browser", told["cmd"] == "end", told)
    check("the socket is removed on quit", not path.exists())
    r = await terminal("list")
    check("with Zov gone the terminal says so", not r["ok"] and "isn't answering" in r["text"], r)
    again = S.WebHandsServer(path, lambda text, ok: reports.append((text, ok)), is_relay=lambda _pid: True)
    await again.start()
    check("the relay reconnects when Zov is back", await connected(again, 1))
    again._request = S.checks.Request("x")
    again._listed = (again._browsers[0], {1: thing(1, "Next")})
    for words in (("list",), ("click", "1"), ("open", "https://example.org/"), ("end",), ("request", "anything")):
        r = await terminal(*words)
        check(f"not in developer mode, the terminal is refused: {words[0]}",
              not r["ok"] and "developer mode" in r["text"] and reports[-1] == (r["text"], False), r)
    chrome.close()
    await connected(again, 0)
    check("a browser that disconnects takes its list with it", again._listed is None)
    await again.close()
    check("the relay exits when the browser closes its pipe", chrome.proc.returncode == 0)

    # The real browser check: this process is no relay, and a relay not started by a browser is turned away.
    strict = S.WebHandsServer(path, lambda *_: None, terminal_commands=True)
    await strict.start()
    impostor = socket.socket(socket.AF_UNIX)
    impostor.connect(str(path))
    impostor.sendall(b'{"role": "browser", "browser": "chrome"}\n')
    impostor.settimeout(3)
    closed = await asyncio.to_thread(impostor.recv, 10) == b""
    check("a program claiming to be a browser is turned away", closed and not strict._browsers)
    impostor.close()
    loose = FakeBrowser("chrome")
    await asyncio.sleep(1.0)
    check("our relay started by something that isn't a browser is turned away", not strict._browsers)
    loose.close()
    await strict.close()
    check("the parent check reads the real process", not S.our_relay(os.getpid()) and not S.our_relay(2 ** 22 + 1))

    for flag, expected in ((["x"], False), (["x", "--terminal-commands"], True)):
        made = APP._web_hands(type("M", (), {"report_hands": None, "ask_hands": "ask"})(), APP.DEVELOPER_FLAG in flag[1:])
        check(f"Zov takes terminal commands only with the developer flag ({expected})", made._terminal_commands is expected)
        check("...and gives it the bubble's question and the Esc key", made._ask_user == "ask"
              and type(made._make_esc(lambda: None, 5.0)).__name__ == "EscGrab" and made._away.__name__ == "is_away" and not made._local_http)
    makefile = (ROOT / "Makefile").read_text()
    check("only 'make dev' passes the flag", makefile.count("--terminal-commands") == 1
          and "--terminal-commands" not in (ROOT / "scripts/clicky-launch").read_text())

    path.write_text("not a socket")
    try:
        await S.WebHandsServer(path, lambda *_: None).start()
        kept = False
    except OSError:
        kept = path.read_text() == "not a socket"
    check("an ordinary file in the socket's place is never removed", kept)

    with redirect_stdout(io.StringIO()) as shown:
        SETUP.install(ask=lambda _q: "n")
    target = SETUP.everyday_manifest_path()
    check("install shows the file and writes nothing without a yes", not target.exists() and str(target) in shown.getvalue())
    with redirect_stdout(io.StringIO()):
        SETUP.install(ask=lambda _q: "y")
    manifest = json.loads(target.read_text())
    check("the host file names the relay and only this extension",
          manifest["path"] == str(ROOT / "clicky/webhands/host.py")
          and manifest["allowed_origins"] == [f"chrome-extension://{SETUP.extension_id()}/"], manifest)
    check("the relay is executable", os.access(manifest["path"], os.X_OK))
    ext = json.loads((ROOT / "extension/manifest.json").read_text())
    check("the extension asks for only the debugger, native messaging and its own storage",
          sorted(ext["permissions"]) == ["debugger", "nativeMessaging", "storage"] and "host_permissions" not in ext)
    src = "".join(p.read_text() for p in (ROOT / "extension").glob("*.js"))
    rule = (ROOT / "extension/permission.js").read_text()
    others = "".join(p.read_text() for p in (ROOT / "extension").glob("*.js") if p.name != "permission.js")
    check("only the permission file listens for the click and reads or writes the permission",
          all(w in rule and w not in others for w in ("chrome.action.onClicked", "chrome.storage")))
    check("nothing that comes from Zov can allow: actions has no such command",
          "export const actions = { list, click, type, scroll, open, end:" in src
          and "setAllowed" not in (ROOT / "extension/actions.js").read_text()
          and src.count("setAllowed(on)") == 2 and src.count("setAllowed(false)") == 1)
    check("the shortcut is set", ext["commands"]["_execute_action"]["suggested_key"]["default"] == "Ctrl+Shift+Y")
    check("the extension writes no console logs", "console." not in src)
    check("the extension never sends Enter, Escape or Delete",
          not any(k in src for k in ("'Enter'", "'Escape'", "'Delete'", "'Backspace'")))


asyncio.run(main())
shutil.rmtree(SCRATCH, ignore_errors=True)
print(f"{sum(RESULTS)}/{len(RESULTS)} passed")

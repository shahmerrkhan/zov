"""Zov's end of the web hands: one local socket, used by the browser relays and the terminal.

Zov only passes commands through; the extension holds the locked tab and the numbers. What goes to
the bubble and the log is built here from fixed words and numbers, never from page text. (The one
exception is the bubble's "may I?", which names the button and the site. It is never logged.)

What the user asked for lives here, never in a command: `request` is a terminal command of its own, is
kept only after a mouse click in the bubble, and is not among the commands a model can give.

One JSON object per line. A connection's first line says who it is: {"role": "browser",
"browser": "chrome"} or {"role": "terminal"}.

The lock. Permission to act on tabs lives in the extension (extension/permission.js), not here:
only a click in the browser grants it, and it stays until you turn it off there. Zov saves only the
name of the browser last used, which permits nothing. On this side, terminal commands are taken only when Zov was
started in developer mode, only this user's programs are answered, and a "browser" must be our relay
started by a browser. None of that stops a program that sets out to attack Zov while running as you.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import os
import socket
import stat
import struct
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from urllib.parse import urlsplit

from . import checks
from .checks import Refused

logger = logging.getLogger(__name__)

SOCKET_ENV = "ZOV_WEBHANDS_SOCKET"
BROWSERS = {"chrome": "Chrome", "opera": "Opera GX"}
COMMANDS = ("list", "click", "type", "scroll", "open", "end")
ACTIONS = ("click", "type", "scroll", "open")  # what a request's limits count; looking and letting go are free
ROLES = frozenset({"link", "button", "text box", "password box", "checkbox", "radio button", "dropdown",
                   "file picker", "tab", "menu item", "option", "switch", "clickable"})
# The extension reports more than this about each item; the rest is for Zov's own checks only.
SHOWN = ("n", "role", "label", "filled")
LINE_LIMIT = 16 * 1024 * 1024  # a big page's list, with every text escaped
RELAY_PROGRAM = str(Path(__file__).resolve().parent / "host.py")
BROWSER_PROGRAMS = frozenset({"chrome", "opera"})  # the running program's file name
MAX_TYPE_CHARS = 2000
ASK_LIMIT_S = 70.0  # longer than the bubble waits for an answer
MAX_REQUEST_CHARS = 500  # all of it fits in the bubble, where the user says yes to it
REPLY_TIMEOUT_S = 40.0
SECOND_LOOK_S = 0.5  # a frame that couldn't be read gets this long before the one more look

# Why a command didn't happen. {n} is the number, {browser} the browser's name.
FAILURES = {
    "bad_command": "Zov didn't understand that command, so nothing was done.",
    "busy": "Another command is still running, so nothing was done.",
    "not_connected": "{browser} isn't connected. Is it open, with the extension loaded?",
    "two_browsers": "Two copies of {browser} are connected, so nothing was done. Close one.",
    "not_allowed": "Not allowed, so nothing was done. In the browser, click the Zov icon or press Ctrl+Shift+Y. It stays on.",
    "no_list": "Nothing is listed yet, so nothing was done. Run list first.",
    "page_changed": "The page changed since the list, so nothing was done. Run list again.",
    "unnamed": "Number {n} has no name Zov can read, so it wasn't pressed.",
    "stop_page": "This looks like a sign-in, password, payment or captcha page, so Zov did nothing. This part is yours.",
    "stop_hidden": "A hidden part of this page looks like sign-in, payment or a captcha, so Zov did nothing.",
    "stop_item": "Number {n} is about signing in, a password, payment or a captcha, so Zov left it to you.",
    "unchecked": "Zov couldn't check the page around number {n}, so nothing was done.",
    "declined": "You didn't say yes, so number {n} wasn't pressed. Everything is as it was.",
    "cannot_ask": "Zov has to ask you before pressing number {n} and couldn't, so nothing was done.",
    "no_request": "Zov doesn't know what you asked for, so nothing was done. Set it with: request \"...\"",
    "not_in_request": "That address isn't written in your request, so it wasn't opened.",
    "away": "You're away or the screen is locked, so nothing was done. Zov acts only while you're there.",
    "stopped": "Stopped with Esc. Zov let go of the tab and dropped your request. The last step may already have happened: check the page.",
    "no_esc": "Zov couldn't take the Esc key (another program holds it), so nothing was done.",
    "limit_steps": "Zov has done 30 things for this request, its limit. Give it a new request to go on.",
    "limit_time": "Zov has worked 5 minutes on this request, its limit. Give it a new request to go on.",
    "limit_tabs": "Zov has opened 4 new tabs for this request, its limit. Give it a new request to go on.",
    "made_up": "That text has an address, phone number or link that isn't in your request, so nothing was typed.",
    "not_https": "Zov opens only https addresses, so nothing was opened.",
    "request_declined": "You didn't say yes, so your request wasn't changed.",
    "no_ask_words": "Zov's list of things to ask about can't be read, so it clicks nothing.",
    "look_only": "Number {n} isn't clearly a button, so Zov only looks at it. Nothing was clicked.",
    "changed": "Something about number {n} changed just before the click, so nothing was done. Run list again.",
    "no_tab": "There is no browser tab in front to use, so nothing was done.",
    "terminal_off": "Terminal commands only work when Zov is started in developer mode (make dev).",
    "tab_closed": "The listed tab was closed, so nothing was done. Run list on another tab.",
    "detached": "Debugging was cancelled in the browser, so the permission is off. Click the Zov icon to allow again.",
    "cannot_debug": "The browser doesn't allow this page to be controlled, so nothing was done.",
    "gone": "Number {n} is no longer there. Nothing was clicked or typed. Run list again.",
    "no_number": "There is no number {n}. Run list to see the numbers.",
    "covered": "Number {n} is covered or off screen, so nothing was clicked or typed.",
    "not_a_box": "Number {n} isn't a box to type in, so nothing was typed.",
    "password": "Number {n} is a password box. Zov never types in those.",
    "dropdown": "Number {n} opens a dropdown list, which Zov can't use yet, so nothing was done.",
    "file_picker": "Number {n} opens a file picker, which Zov doesn't use, so nothing was done.",
    "file_asked": "The click asked for a file, so Zov kept the file picker closed.",
    "no_focus": "Box {n} didn't take the cursor, so nothing was typed.",
    "cannot_append": "Zov couldn't put the cursor after the existing text in box {n}, so nothing was typed.",
    "too_long": "Box {n} is too small for the old text plus the new, so nothing was typed.",
    "changed_box": "Zov typed in box {n}, but the box doesn't read as old text plus new. Check it.",
    "dialog": "The page opened a pop-up question. Answer it in the browser; Zov won't.",
    "no_scroll": "The page didn't scroll (it may already be at the end).",
    "load_failed": "The page didn't finish loading in time. The tab is open but not locked.",
    "no_answer": "The browser didn't answer in time. Check the page before trying again.",
    "browser_gone": "The browser disconnected during the command. Check the page.",
    "error": "The browser reported an error, so the command may not have happened.",
}


def socket_path() -> Path | None:
    """The socket's place; None when there is no private runtime folder to put it in."""
    if os.environ.get(SOCKET_ENV):
        return Path(os.environ[SOCKET_ENV])
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    return Path(runtime) / "zov-webhands.sock" if runtime else None


def memory_path() -> Path:
    """Where the name of the browser used last is kept."""
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "clicky" / "web-hands-browser"


def check_command(message: object) -> tuple[str, dict]:
    """The command and only the arguments it may have. Raises Refused."""
    if not isinstance(message, dict) or message.get("cmd") not in COMMANDS:
        raise Refused("bad_command")
    cmd, args = message["cmd"], message.get("args")
    args = args if isinstance(args, dict) else {}
    clean: dict = {}
    if cmd in ("click", "type"):
        n = args.get("n")
        if not isinstance(n, int) or isinstance(n, bool) or not 0 < n < 100_000:
            raise Refused("bad_command")
        clean["n"] = n
    if cmd == "type":
        text = args.get("text")
        # No line break or control character of any kind: Zov never presses Enter.
        if not isinstance(text, str) or not 0 < len(text) <= MAX_TYPE_CHARS or not text.isprintable():
            raise Refused("bad_command")
        clean["text"] = text
    if cmd == "scroll":
        if args.get("direction") not in ("up", "down"):
            raise Refused("bad_command")
        clean["direction"] = args["direction"]
    if cmd == "open":
        url = args.get("url")
        if not isinstance(url, str) or not url.isprintable() or " " in url:
            raise Refused("bad_command")
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise Refused("bad_command")
        clean["url"] = url
        if args.get("browser") in BROWSERS:
            clean["browser"] = args["browser"]
    return cmd, clean


def describe(cmd: str, args: dict, reply: dict, browser: str) -> str:
    """One sentence about what happened, from fixed words and numbers only."""
    name = BROWSERS.get(browser, "The browser")
    n = args.get("n", "")
    if not reply.get("ok"):
        code = reply.get("code")
        return FAILURES.get(code if isinstance(code, str) else "", FAILURES["error"]).format(n=n, browser=name)
    role = reply.get("role") if reply.get("role") in ROLES else "item"
    if cmd == "list":
        items = reply.get("items")
        count = len(items) if isinstance(items, list) else 0
        skipped = reply.get("skipped")
        more = f" {skipped} embedded box(es) couldn't be read." if isinstance(skipped, int) and skipped else ""
        return f"Listed {count} thing(s) on the page. They're in the terminal.{more}"
    if cmd == "click":
        extra = ""
        if reply.get("new_tab"):
            extra = " It opened a new tab; you're still on yours."
        if reply.get("new_window"):
            extra = " The page opened a new window."
        return f"Clicked number {n} ({role}).{extra}"
    if cmd == "type":
        return f"Added your text to box {n}. What was there is still there."
    if cmd == "scroll":
        return f"Scrolled {args['direction']}. Run list for new numbers."
    if cmd == "open":
        return f"Opened the page in a background tab in {name} and locked onto it."
    return "Let go of the tab."


def our_relay(pid: int, proc: Path = Path("/proc")) -> bool:
    """Is this process our relay, started by a browser? Turns away careless impostors, not a determined one."""
    try:
        argv = (proc / str(pid) / "cmdline").read_bytes().split(b"\0")
        if not any(os.path.realpath(os.fsdecode(a)) == RELAY_PROGRAM for a in argv[1:3] if a):
            return False
        parent = int((proc / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()[1])
        program = os.readlink(proc / str(parent) / "exe")
    except (OSError, ValueError, IndexError):
        return False
    # " (deleted)" is what a browser updated while running looks like.
    return Path(program.removesuffix(" (deleted)")).name in BROWSER_PROGRAMS


def _peer(writer: asyncio.StreamWriter) -> tuple[int, int]:
    """(process id, user id) of the other end, as the kernel knows them."""
    raw = writer.get_extra_info("socket").getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    pid, uid, _gid = struct.unpack("3i", raw)
    return pid, uid


class _Browser:
    def __init__(self, name: str, writer: asyncio.StreamWriter) -> None:
        self.name = name
        self.writer = writer
        self.waiting: dict[int, asyncio.Future] = {}


class WebHandsServer:
    """`report(text, ok)` shows each command's result to the user (Zov's bubble).
    `ask(question, yes, no)` asks there first, and is True only when the user clicked yes.
    `esc(on_escape, seconds)` makes a hold on the Esc key (`writing/esc_guard.EscGrab`): it is held only
    while Zov acts or asks. Without one, or when Esc can't be held, nothing is done.
    `away()` says whether the user has left the computer or locked it (`input/idle.is_away`): then only
    `list` runs. Without it the user counts as away."""

    def __init__(self, path: Path, report: Callable[[str, bool], None], *, terminal_commands: bool = False,
                 is_relay: Callable[[int], bool] = our_relay, reply_timeout_s: float = REPLY_TIMEOUT_S,
                 memory: Path | None = None,
                 ask: Callable[[str, str, str], Awaitable[bool]] | None = None,
                 esc: Callable[[Callable[[], None], float], object] | None = None,
                 away: Callable[[], bool] | None = None,
                 local_http_for_tests: bool = False, clock: Callable[[], float] = time.monotonic) -> None:
        self._path = path
        self._report = report
        self._timeout = reply_timeout_s
        self._ask_user = ask
        self._make_esc = esc
        self._away = away or (lambda: True)
        self._question: asyncio.Task | None = None  # what the user is being asked about this page right now
        self._request: checks.Request | None = None  # what the user asked for, and what is left to do for it
        self._clock = clock
        self._local_http = local_http_for_tests  # the live test's own pages; nothing in Zov turns it on
        self._terminal_commands = terminal_commands
        self._is_relay = is_relay
        self._tasks: set[asyncio.Task] = set()
        self._server: asyncio.AbstractServer | None = None
        self._browsers: list[_Browser] = []
        self._memory = memory       # a file holding only that name, so it survives a restart
        self._current = self._recall()  # the browser used last
        self._busy = False
        self._ids = itertools.count(1)
        self._writers: set[asyncio.StreamWriter] = set()
        # What the last list said about each number, kept only until the page or the locked tab changes.
        self._listed: tuple[_Browser, dict[int, dict]] | None = None
        self._unlisted = "no_list"  # why there is no list: the code a click is refused with
        self._forgotten = 0         # how many times it was cleared, to notice a change during a list

    def _recall(self) -> str:
        try:
            name = self._memory.read_text().strip() if self._memory else ""
        except (OSError, ValueError):
            return ""
        return name if name in BROWSERS else ""

    def _use(self, name: str) -> None:
        """Remember the browser used last ("" forgets it)."""
        self._current = name
        if self._memory is None:
            return
        try:
            self._memory.parent.mkdir(parents=True, exist_ok=True)
            self._memory.write_text(name)
        except OSError as exc:
            logger.warning("webhands: couldn't save the browser's name (%s)", type(exc).__name__)

    def _forget_list(self, why: str) -> None:
        self._listed = None
        self._unlisted = why
        if self._question is not None:
            self._question.cancel()  # it was about a page that isn't there any more
        self._forgotten += 1

    def _keep_list(self, browser: _Browser, reply: dict, since: int) -> None:
        if self._forgotten != since:
            return  # the page changed while it was being listed
        items = reply.get("items")
        self._listed = (browser, {item["n"]: item for item in items if isinstance(item, dict)
                                  and type(item.get("n")) is int} if isinstance(items, list) else {})

    def _item(self, browser: _Browser, n: int) -> dict:
        """What the list said about number n. Raises Refused when nothing fresh is known."""
        if self._listed is None:
            raise Refused(self._unlisted)
        if self._listed[0] is not browser:
            raise Refused("no_list")
        if n not in self._listed[1]:
            raise Refused("no_number")
        return self._listed[1][n]

    async def start(self) -> None:
        # Zov runs once, so a socket already here is left over. Anything else is not ours to remove.
        if self._path.is_symlink() or self._path.exists():
            info = self._path.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
                raise OSError(f"{self._path} is not a socket owned by this user")
            self._path.unlink()
        old = os.umask(0o177)  # private from the moment it exists
        try:
            self._server = await asyncio.start_unix_server(self._serve, str(self._path), limit=LINE_LIMIT)
        finally:
            os.umask(old)

    async def close(self) -> None:
        if self._server is None:
            return
        self._server.close()
        for writer in list(self._writers):
            writer.close()
        self._server = None
        self._path.unlink(missing_ok=True)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._writers.add(writer)
        try:
            pid, uid = _peer(writer)
            if uid != os.getuid():
                return
            hello = await _read(reader)
            if hello.get("role") == "browser" and hello.get("browser") in BROWSERS:
                if not self._is_relay(pid):
                    logger.warning("webhands: a connection claiming to be a browser was turned away")
                    return
                await self._serve_browser(_Browser(hello["browser"], writer), reader)
            elif hello.get("role") == "terminal":
                message = await _read(reader)
                reply = await (self._set_request if message.get("cmd") == "request" else self._run)(message)
                writer.write(json.dumps(reply).encode() + b"\n")
                await writer.drain()
        except (OSError, ValueError, asyncio.IncompleteReadError):
            pass  # a broken or oversized line: drop the connection
        finally:
            self._writers.discard(writer)
            writer.close()

    async def _serve_browser(self, browser: _Browser, reader: asyncio.StreamReader) -> None:
        self._browsers.append(browser)
        logger.info("webhands: %s connected", browser.name)
        try:
            while True:
                message = await _read(reader)
                if "event" in message:
                    # At once, not in the task below: the next command must already see it.
                    self._forget_list("page_changed" if message["event"] == "changed" else "no_list")
                    task = asyncio.ensure_future(self._event(browser, message))
                    self._tasks.add(task)
                    task.add_done_callback(self._tasks.discard)
                    continue
                future = browser.waiting.pop(message.get("id"), None)
                if future is not None and not future.done():
                    future.set_result(message)
        finally:
            self._browsers.remove(browser)
            if self._listed and self._listed[0] is browser:
                self._forget_list("no_list")
            for future in browser.waiting.values():
                if not future.done():
                    future.set_result({"ok": False, "code": "browser_gone"})
            logger.info("webhands: %s disconnected", browser.name)

    async def _event(self, browser: _Browser, message: dict) -> None:
        """The user turned the permission on or off in the browser."""
        name = BROWSERS[browser.name]
        if message.get("event") == "allowed":
            self._use(browser.name)
            for other in [b for b in self._browsers if b is not browser]:
                await self._ask(other, "end", {})  # one locked tab at a time
            logger.info("webhands: %s allowed", browser.name)
            self._report(f"Browser allowed: Zov can use your tabs in {name} until you turn it off "
                         "(click the icon again).", True)
        elif message.get("event") == "off":
            if self._current == browser.name:
                others = {b.name for b in self._browsers} - {browser.name}
                self._use(others.pop() if len(others) == 1 else "")
            logger.info("webhands: %s turned off", browser.name)
            self._report(f"Turned off: Zov can't use your tabs in {name} now.", True)

    def _pick(self, name: str) -> _Browser:
        found = [b for b in self._browsers if b.name == name]
        if not found:
            raise Refused("not_connected")
        if len(found) > 1:
            raise Refused("two_browsers")
        return found[0]

    async def _ask(self, browser: _Browser, cmd: str, args: dict) -> dict:
        if cmd in ("list", "open", "end"):
            self._forget_list("no_list")
        if cmd in ("list", "peek"):
            args = {**args, "stop": checks.stop_words()}
        number = next(self._ids)
        since = self._forgotten
        future = asyncio.get_running_loop().create_future()
        browser.waiting[number] = future
        browser.writer.write(json.dumps({"id": number, "cmd": cmd, "args": args}).encode() + b"\n")
        try:
            await browser.writer.drain()
            reply = await asyncio.wait_for(future, self._timeout)
        except TimeoutError:
            return {"ok": False, "code": "no_answer"}
        finally:
            browser.waiting.pop(number, None)
        if cmd == "list" and reply.get("ok"):
            self._keep_list(browser, reply, since)
        return reply

    async def _peek(self, browser: _Browser, n: int) -> dict:
        """A fresh look with the mouse there, taken once more if a frame on show couldn't be read."""
        look = await self._ask(browser, "peek", {"n": n})
        if not look.get("ok") or not checks.unread_frame(look):
            return look
        await asyncio.sleep(SECOND_LOOK_S)
        again = await self._ask(browser, "peek", {"n": n})
        # "same" is measured from one look to the next: both steps must say so.
        again["same"] = again.get("same") is True and look.get("same") is True
        return again

    async def _press(self, browser: _Browser, cmd: str, args: dict) -> dict:
        """A click, or the click before typing: judged on the last list, then on a fresh look with the
        mouse already there. The extension clicks only if nothing changed since that look."""
        checks.check_named(self._item(browser, args["n"]))
        look = await self._peek(browser, args["n"])
        if not look.get("ok"):
            return look
        checks.check_look(look)
        question = checks.question(look)
        if question is not None and cmd == "click":  # putting the cursor in a box needs no asking
            if not await self._may_i(*question):
                raise Refused("declined")
            look = await self._peek(browser, args["n"])  # you took your time: judged again
            if not look.get("ok"):
                return look
            checks.check_look(look)
            if look.get("same") is not True:
                raise Refused("changed")
        if cmd == "click" and look.get("opens_tab"):
            self._request.check_new_tab()
        return await self._do(browser, cmd, args)

    async def _do(self, browser: _Browser, cmd: str, args: dict) -> dict:
        """The action itself. It counts against the request's limits from the moment it is sent."""
        request = self._request
        request.check()
        if self._away():  # you may have left since the command started
            raise Refused("away")
        request.steps += 1
        request.tabs += cmd == "open"
        reply = await self._ask(browser, cmd, args)
        if cmd == "click" and (reply.get("new_tab") or reply.get("new_window")):
            request.tabs += 1
        return reply

    async def _until_esc(self, work: Callable[[], Awaitable], seconds: float):
        """Do it while holding Esc. Esc drops the request, ends the work and lets go of the tab."""
        loop = asyncio.get_running_loop()
        pressed = asyncio.Event()
        hold = self._make_esc(lambda: loop.call_soon_threadsafe(pressed.set), seconds) if self._make_esc else None
        if hold is None or not await asyncio.to_thread(hold.acquire):
            raise Refused("no_esc")  # tried once: no fighting over the key
        doing, stop = asyncio.ensure_future(work()), asyncio.ensure_future(pressed.wait())
        try:
            await asyncio.wait({doing, stop}, return_when=asyncio.FIRST_COMPLETED)
            if pressed.is_set():
                self._request = None  # first: nothing can go on after this, whatever happens below
                doing.cancel()
                await asyncio.wait({doing})
                for browser in list(self._browsers):
                    await self._ask(browser, "end", {})
                raise Refused("stopped")
            return doing.result()
        finally:
            stop.cancel()
            doing.cancel()
            await asyncio.to_thread(hold.release)

    async def _set_request(self, message: dict) -> dict:
        """The terminal's `request`: kept only if the user clicks yes in the bubble, which shows all of it.
        Zov can't tell who is typing in a terminal, but only you can click there."""
        args = message.get("args")
        text = args.get("text") if isinstance(args, dict) else None
        try:
            if not self._terminal_commands:
                raise Refused("terminal_off")
            if not isinstance(text, str) or not text.strip() or len(text) > MAX_REQUEST_CHARS or not text.isprintable():
                raise Refused("bad_command")
            if self._busy:
                raise Refused("busy")
            if self._away():
                raise Refused("away")
            self._busy = True
            try:
                question = f"Use this as your request to Zov?\n\n{text}"
                if not await self._until_esc(
                        lambda: self._may_i(question, "Use it", "Don't", about_page=False), ASK_LIMIT_S):
                    raise Refused("request_declined")
                self._request = checks.Request(text, self._clock)  # the limits start again, here only
            finally:
                self._busy = False
        except Refused as refused:
            logger.info("webhands: request %s", refused.code)
            told = FAILURES[refused.code].format(n="", browser="The browser")
        else:
            logger.info("webhands: request ok")
            told = "Got your request."
        ok = told == "Got your request."
        self._tell(told, ok)
        return {"ok": ok, "text": told}

    async def _may_i(self, question: str, yes: str, no: str, about_page: bool = True) -> bool:
        """The user's own answer, in Zov's bubble. Raises Refused if the page it is about changes meanwhile."""
        if self._ask_user is None:
            raise Refused("cannot_ask")
        waiting_for = self._request
        if waiting_for is not None:
            waiting_for.pause()  # your time to think isn't Zov's
        asked = asyncio.ensure_future(self._ask_user(question, yes, no))
        self._question = asked if about_page else None
        try:
            await asyncio.wait({asked})
        finally:
            self._question = None
            if waiting_for is not None:
                waiting_for.resume()
            asked.cancel()
        if asked.cancelled():
            raise Refused(self._unlisted)
        if asked.exception() is not None:
            logger.warning("webhands: asking the user failed (%s)", type(asked.exception()).__name__)
            raise Refused("cannot_ask")
        return asked.result() is True

    def _tell(self, text: str, ok: bool) -> None:
        try:
            self._report(text, ok)
        except Exception as exc:  # noqa: BLE001 - a bubble problem must not lose the terminal's answer
            logger.warning("webhands: the bubble report failed (%s)", type(exc).__name__)

    async def _run(self, message: dict) -> dict:
        started = time.monotonic()
        cmd, args, name = "?", {}, ""
        try:
            cmd, args = check_command(message)
            if not self._terminal_commands:
                raise Refused("terminal_off")
            if self._busy:
                raise Refused("busy")
            if cmd != "list" and self._away():
                raise Refused("away")
            if cmd in ACTIONS:
                if self._request is None:
                    raise Refused("no_request")
                self._request.check()
            if cmd == "open":
                checks.check_open(args["url"], self._request.text, local_http=self._local_http)
                self._request.check_new_tab()
            if cmd == "type":
                checks.check_text(args["text"], self._request.text)
            self._busy = True
            try:
                connected = {b.name for b in self._browsers}
                name = args.get("browser") or self._current
                if not args.get("browser") and name not in connected and len(connected) == 1:
                    name = next(iter(connected))
                if not name:
                    raise Refused("not_allowed" if connected else "not_connected")
                browser = self._pick(name)
                if cmd in ("list", "open") and name != self._current:
                    for other in [b for b in self._browsers if b.name == self._current]:
                        await self._ask(other, "end", {})  # one locked tab at a time
                if cmd in ACTIONS:
                    step = self._press if cmd in ("click", "type") else self._do
                    reply = await self._until_esc(lambda: step(browser, cmd, args), 4 * self._timeout + ASK_LIMIT_S)
                else:
                    reply = await self._ask(browser, cmd, args)
                if reply.get("ok") and cmd != "end":
                    self._use(name)
            finally:
                self._busy = False
        except Refused as refused:
            reply = {"ok": False, "code": refused.code}
        ok = bool(reply.get("ok"))
        text = describe(cmd, args, reply, name)
        code = reply.get("code")
        # Command, result code and time only: no page text, address or typed text.
        logger.info("webhands: %s %s in %.1f s", cmd,
                    "ok" if ok else code if code in FAILURES else "error", time.monotonic() - started)
        self._tell(text, ok)
        answer = {"ok": ok, "text": text}
        if ok and cmd == "list" and isinstance(reply.get("items"), list):
            answer["items"] = [{k: item[k] for k in SHOWN if k in item}
                               for item in reply["items"] if isinstance(item, dict)]
        return answer


async def _read(reader: asyncio.StreamReader) -> dict:
    line = await reader.readline()
    if not line.endswith(b"\n"):
        raise asyncio.IncompleteReadError(line, None)
    message = json.loads(line)
    if not isinstance(message, dict):
        raise ValueError("not an object")  # noqa: TRY004 - caught with the other bad lines
    return message

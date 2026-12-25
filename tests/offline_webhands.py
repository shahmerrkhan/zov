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
        self.send({"role": "browser", "browser": name})

    def send(self, message):
        data = json.dumps(message).encode()
        self.proc.stdin.write(struct.pack("=I", len(data)) + data)
        self.proc.stdin.flush()

    def read(self):
        head = self.proc.stdout.read(4)
        return json.loads(self.proc.stdout.read(struct.unpack("=I", head)[0]))

    async def answer(self, **reply):
        message = await asyncio.to_thread(self.read)
        self.seen.append(message)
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


def as_shown(items):
    return [{k: i[k] for k in ("n", "role", "label", "filled")} for i in items]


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
    for what, item in named.items():
        await listing(item)
        r, _ = await asyncio.gather(terminal("click", "1"), chrome.answer(ok=True, role="button"))
        check(f"named, pressed: {what}", r["ok"], r)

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
        message = await asyncio.to_thread(chrome.read)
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


async def main():
    reports = []
    path = S.socket_path()
    zov = S.WebHandsServer(path, lambda text, ok: reports.append((text, ok)), terminal_commands=True,
                           is_relay=lambda _pid: True, reply_timeout_s=3)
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
    reply, seen = await asyncio.gather(zov._ask(zov._browsers[0], "peek", {"n": 1}), chrome.answer(ok=True, texts={}))
    check("...and Zov can send it to the browser", reply["ok"] and seen["cmd"] == "peek" and seen["args"] == {"n": 1}, seen)

    await naming(zov, chrome, reports)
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
        message = await asyncio.to_thread(chrome.read)
        second = await terminal("scroll", "down")
        chrome.send({"id": message["id"], "ok": True, "role": "button"})
        return second
    r, second = await asyncio.gather(terminal("click", "1"), slow())
    check("a second command while one runs is refused", r["ok"] and not second["ok"] and "still running" in second["text"], second)

    r = await terminal("click", "1")   # the fake browser never answers this one
    check("no answer in time is reported", not r["ok"] and "didn't answer" in r["text"], r)
    await asyncio.to_thread(chrome.read)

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
    again._listed = (again._browsers[0], {1: thing(1, "Next")})
    for words in (("list",), ("click", "1"), ("open", "https://example.org/"), ("end",)):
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
        made = APP._web_hands(type("M", (), {"report_hands": None})(), APP.DEVELOPER_FLAG in flag[1:])
        check(f"Zov takes terminal commands only with the developer flag ({expected})", made._terminal_commands is expected)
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

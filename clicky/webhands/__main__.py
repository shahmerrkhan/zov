"""Terminal commands for Zov's web hands: python -m clicky.webhands <command>."""

from __future__ import annotations

import json
import socket
import sys

from . import server, setup

USAGE = """python -m clicky.webhands <command>
Commands need Zov started in developer mode (make dev), and a browser you allowed: click the Zov icon
in it, or press Ctrl+Shift+Y. Once is enough; it stays on until you click again.

  list                   number the things on the tab in front
  click N                click number N
  type N some text       add the text after what box N holds (never replaces, never Enter)
  scroll up|down         scroll about one screen
  request some text      what you want done; asks you in Zov's bubble, and only a click there counts
  open https://...       open a page your request names, in a background tab, and lock onto it
  end                    let go of the tab (you stay allowed)
  browser chrome|opera   open a throwaway browser with the extension loaded
  install / uninstall    let your everyday Chrome and Opera GX reach Zov"""


def parse(argv: list[str]) -> dict | None:
    """The message for Zov, or None if the words don't make a command."""
    if not argv:
        return None
    cmd, rest = argv[0], argv[1:]
    args: dict = {}
    if cmd == "request":
        text = " ".join(rest)
        return {"cmd": cmd, "args": {"text": text}} if text.strip() else None
    if cmd in ("list", "end") and not rest:
        pass
    elif cmd == "click" and len(rest) == 1 and rest[0].isdigit():
        args = {"n": int(rest[0])}
    elif cmd == "type" and len(rest) >= 2 and rest[0].isdigit():
        args = {"n": int(rest[0]), "text": " ".join(rest[1:])}
    elif cmd == "scroll" and len(rest) == 1:
        args = {"direction": rest[0]}
    elif cmd == "open" and len(rest) in (1, 2):
        args = {"url": rest[0], "browser": rest[1] if len(rest) == 2 else None}
    else:
        return None
    try:
        server.check_command({"cmd": cmd, "args": args})
    except server.Refused:
        return None
    return {"cmd": cmd, "args": args}


def ask(message: dict) -> dict:
    path = server.socket_path()
    if path is None:
        return {"ok": False, "text": "There is no XDG_RUNTIME_DIR, so Zov has no socket to listen on."}
    with socket.socket(socket.AF_UNIX) as zov:
        zov.settimeout(server.REPLY_TIMEOUT_S * 4 + 60)  # Zov may look twice and ask you in between
        try:
            zov.connect(str(path))
            zov.sendall(b'{"role": "terminal"}\n' + json.dumps(message).encode() + b"\n")
            line = zov.makefile("rb").readline()
            return json.loads(line)
        except (OSError, ValueError):
            return {"ok": False, "text": "Zov isn't answering. Is it running (restarted since this was added)?"}


def safe(text: object) -> str:
    """Page text for the terminal: nothing that could move the cursor or recolour it."""
    return "".join(c if c.isprintable() else " " for c in str(text))


def format_items(items: list) -> list[str]:
    lines = []
    for item in items:
        if not isinstance(item, dict):
            continue
        filled = "  (has text)" if item.get("filled") else ""
        label = f"  {safe(item['label'])}" if item.get("label") else ""
        lines.append(f"{safe(item.get('n')):>4}  {safe(item.get('role')):<13}{label}{filled}")
    return lines


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["browser"] and len(argv) == 2 and argv[1] in server.BROWSERS:
        return setup.throwaway(argv[1])
    if argv == ["install"]:
        return setup.install()
    if argv == ["uninstall"]:
        return setup.uninstall()
    message = parse(argv)
    if message is None:
        print(USAGE)
        return 2
    reply = ask(message)
    for line in format_items(reply.get("items") or []):
        print(line)
    print(safe(reply.get("text", "")))
    return 0 if reply.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())

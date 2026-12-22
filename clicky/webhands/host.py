#!/usr/bin/python3 -I
"""The relay the browser starts (native messaging): extension on stdin/stdout, Zov on its local socket.

Standard library only; it stores and logs nothing. It stays up while the browser holds the pipe,
reconnecting to Zov when Zov restarts, and ends the extension's task when Zov goes away.
"""
import json
import os
import select
import socket
import struct
import time


def zov_path():
    if os.environ.get("ZOV_WEBHANDS_SOCKET"):
        return os.environ["ZOV_WEBHANDS_SOCKET"]
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    return os.path.join(runtime, "zov-webhands.sock") if runtime else None


def to_browser(data):
    view = struct.pack("=I", len(data)) + data
    while view:
        view = view[os.write(1, view):]


def main():
    path = zov_path()
    if not path:
        return
    incoming = outgoing = b""
    hello = zov = None
    retry_at = 0.0
    while True:
        if zov is None and hello is not None and time.monotonic() >= retry_at:
            zov = socket.socket(socket.AF_UNIX)
            try:
                zov.connect(path)
                zov.sendall(hello + b"\n")
                outgoing = b""
            except OSError:
                zov.close()
                zov, retry_at = None, time.monotonic() + 1.0
        ready = select.select([0] + ([zov] if zov else []), [], [], 1.0)[0]
        if 0 in ready:
            chunk = os.read(0, 1 << 16)
            if not chunk:
                return  # the browser closed the pipe
            incoming += chunk
            while len(incoming) >= 4:
                size = struct.unpack("=I", incoming[:4])[0]
                if len(incoming) < 4 + size:
                    break
                body, incoming = incoming[4:4 + size], incoming[4 + size:]
                # Re-encoded, so a message can never hold a raw line break on Zov's side.
                line = json.dumps(json.loads(body)).encode()
                if b'"role": "browser"' in line and hello is None:
                    hello = line
                elif zov is not None:
                    try:
                        zov.sendall(line + b"\n")
                    except OSError:
                        pass  # seen as closed on the next read
        if zov is not None and zov in ready:
            try:
                chunk = zov.recv(1 << 16)
            except OSError:
                chunk = b""
            if not chunk:
                zov.close()
                zov, retry_at = None, time.monotonic() + 1.0
                to_browser(b'{"id": 0, "cmd": "end", "args": {}}')
                continue
            outgoing += chunk
            while b"\n" in outgoing:
                line, outgoing = outgoing.split(b"\n", 1)
                to_browser(line)


if __name__ == "__main__":
    main()

"""Registering the relay with a browser, and the throwaway browsers for trying the extension."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import select
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path

from ..config import PROJECT_ROOT

HOST_NAME = "com.zov.hands"
EXTENSION_DIR = PROJECT_ROOT / "extension"
HOST_PROGRAM = Path(__file__).resolve().parent / "host.py"


def extension_id(extension_dir: Path = EXTENSION_DIR) -> str:
    """The id Chrome derives from the manifest's key."""
    key = base64.b64decode(json.loads((extension_dir / "manifest.json").read_text())["key"])
    return "".join(chr(ord("a") + int(c, 16)) for c in hashlib.sha256(key).hexdigest()[:32])


def host_manifest() -> str:
    return json.dumps({"name": HOST_NAME, "description": "Zov web hands", "path": str(HOST_PROGRAM),
                       "type": "stdio", "allowed_origins": [f"chrome-extension://{extension_id()}/"]},
                      indent=2) + "\n"


def everyday_manifest_path() -> Path:
    """Opera GX reads Chrome's folder too (measured), so one file serves both."""
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return config / "google-chrome" / "NativeMessagingHosts" / f"{HOST_NAME}.json"


def install(ask=input) -> int:
    path = everyday_manifest_path()
    text = host_manifest()
    print(f"This writes one file, for Chrome and Opera GX:\n\n{path}\n\n{text}")
    if ask("Write it? [y/N] ").strip().lower() != "y":
        print("Nothing written.")
        return 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    print(f"Written. Now use \"Load unpacked\" on {EXTENSION_DIR} in each browser (Developer mode on).")
    return 0


def uninstall() -> int:
    path = everyday_manifest_path()
    if path.exists():
        path.unlink()
        print(f"Removed {path}")
    else:
        print("Nothing to remove.")
    return 0


def _start_browser(name: str, arguments: list[str], options: dict):
    """The only two programs web hands ever start, each written out (the privacy scan lists them)."""
    if name == "chrome":
        return subprocess.Popen(["google-chrome-stable", *arguments], **options)
    if name == "opera":
        return subprocess.Popen(["opera-gx", *arguments], **options)
    raise ValueError(f"not a browser web hands starts: {name!r}")


class ThrowawayBrowser:
    """A browser with its own empty profile and the extension loaded. The profile is deleted on close,
    unless `keep` names a folder: then it stays there, and a later start with it is a browser restart.

    Google Chrome ignores --load-extension, so it is loaded over the browser's private debugging pipe.
    """

    def __init__(self, name: str, url: str = "about:blank", env: dict | None = None,
                 extra: tuple[str, ...] = (), keep: Path | None = None) -> None:
        self._keep = keep is not None
        self.root = keep if keep is not None else Path(tempfile.mkdtemp(prefix="zov-browser-"))
        profile = self.root / "profile"
        config = self.root / "config"
        for folder in (profile, config / "google-chrome"):  # Chrome looks in the first, Opera the second
            (folder / "NativeMessagingHosts").mkdir(parents=True, exist_ok=True)
            (folder / "NativeMessagingHosts" / f"{HOST_NAME}.json").write_text(host_manifest())
        to_read, self._to = os.pipe()
        self._from, from_write = os.pipe()

        def pipes() -> None:  # the browser expects the pipe as descriptors 3 and 4
            a, b = os.dup(to_read), os.dup(from_write)
            os.dup2(a, 3)
            os.dup2(b, 4)

        env = dict(os.environ if env is None else env, XDG_CONFIG_HOME=str(config))
        arguments = [f"--user-data-dir={profile}", "--remote-debugging-pipe", "--enable-unsafe-extension-debugging",
                     "--no-first-run", "--no-default-browser-check", "--password-store=basic", *extra, url]
        options = {"env": env, "preexec_fn": pipes, "pass_fds": (3, 4),
                   "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                   "start_new_session": True}  # its own process group, so close() gets the helpers too
        self.process = _start_browser(name, arguments, options)
        os.close(to_read)
        os.close(from_write)

    def load_extension(self, timeout: float = 30.0) -> None:
        os.write(self._to, json.dumps({"id": 1, "method": "Extensions.loadUnpacked",
                                       "params": {"path": str(EXTENSION_DIR)}}).encode() + b"\0")
        data, end = b"", time.monotonic() + timeout
        while time.monotonic() < end:
            if not select.select([self._from], [], [], 0.5)[0]:
                continue
            chunk = os.read(self._from, 65536)
            if not chunk:
                break
            data += chunk
            for part in data.split(b"\0")[:-1]:
                message = json.loads(part)
                if message.get("id") == 1:
                    if "result" not in message:
                        raise RuntimeError(f"the browser refused the extension: {message.get('error')}")
                    return
        raise RuntimeError("the browser didn't answer while loading the extension")

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(5)
            except subprocess.TimeoutExpired:
                self.process.kill()  # Opera GX doesn't always leave when asked
                self.process.wait(5)
        # Helpers can outlive the browser and write into the profile again: end our whole group first.
        for _ in range(50):
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        for fd in (self._to, self._from):
            os.close(fd)
        if not self._keep:
            shutil.rmtree(self.root, ignore_errors=True)


def throwaway(name: str) -> int:
    browser = ThrowawayBrowser(name)
    try:
        browser.load_extension()
        print("Throwaway browser open with the extension. Close its window (or Ctrl+C here) when done.")
        browser.process.wait()
    except KeyboardInterrupt:
        pass
    finally:
        browser.close()
    return 0

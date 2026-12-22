"""Claude Code subprocess client.

Spawns the `claude` CLI in non-interactive `-p` mode and reads its
`--output-format stream-json --include-partial-messages` output. While Claude works,
the stream yields only a short `Working` line ("searching files..."), made from fixed
words; at the end it yields the final answer (Claude's text after its last tool call),
tidied for a bubble that shows plain text. Tool calls are never shown.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import AsyncIterator

from ..config import DEFAULT_CODE_FOLDER, PROJECT_ROOT

logger = logging.getLogger(__name__)


# Tools we never allow by default, even in safe mode. Bash gets re-enabled when
# the user explicitly toggles "allow shell" in the input card.
DEFAULT_DISALLOWED_TOOLS: tuple[str, ...] = ("Bash", "WebFetch", "WebSearch")

# Zov's own repo, symlinks resolved. Code mode never starts in it and can't write to it: a deny rule for
# the edit tools, and a sandbox (_sandboxed) that holds for the shell and anything it starts.
REPO = PROJECT_ROOT.resolve()
# Denied whatever the switches say. One Edit rule also covers Write and NotebookEdit; "//" = absolute path.
# EnterWorktree would make Claude Code itself add files under the repo's .git.
REPO_DENY_RULES: tuple[str, ...] = (f"Edit(/{REPO}/**)", "EnterWorktree")

IN_REPO_MESSAGE = "Code mode can't work in Zov's own folder. Pick a folder outside it, or leave out the @ path."
NO_SANDBOX_MESSAGE = "Code mode didn't start: its protective sandbox (bwrap) "


def inside_repo(folder: str | Path) -> bool:
    """Whether the folder is Zov's repo or lies inside it, by any path that leads there."""
    try:
        real = Path(folder).expanduser().resolve()
        return any(p == REPO or (p.exists() and os.path.samefile(p, REPO)) for p in (real, *real.parents))
    except (OSError, RuntimeError, ValueError):
        return False  # not a usable path: the run itself then fails on it


def code_folder(folder: str) -> str:
    """The saved or configured Code folder, or the default one if it points into Zov's repo."""
    return str(DEFAULT_CODE_FOLDER) if inside_repo(folder) else folder


def _sandboxed(bwrap: str, cmd: list[str], cwd: Path) -> list[str]:
    """`cmd` inside bwrap: everything as usual, except that the repo is read-only, other programs are
    out of sight (own process list) and the user's runtime folder (Zov's socket, D-Bus, systemd) is empty."""
    runtime = {os.environ.get("XDG_RUNTIME_DIR") or "", f"/run/user/{os.getuid()}"}
    hidden = sorted({os.path.realpath(d) for d in runtime if d and os.path.isdir(d)} - {"/"})
    return [
        bwrap,
        "--dev-bind", "/", "/",
        "--ro-bind", str(REPO), str(REPO),
        "--unshare-pid", "--proc", "/proc",
        *[part for d in hidden for part in ("--tmpfs", d)],
        "--chdir", str(cwd.resolve()),
        "--die-with-parent",
        "--",
        *cmd,
    ]


# Sent with every run. A request, not a guarantee: the model decides how it answers.
ANSWER_STYLE = (
    "Your final report (your message after the last tool call) is shown to the user in a small window "
    "that draws no Markdown. Answer only what was asked, short and plain. Do not offer or suggest "
    "further work. If code was asked for, give it in full. If a length for the final report is given "
    "below, it wins over 'short'. This never limits the work itself."
)

# The line shown while Claude works. Fixed words only: nothing from the run goes into it.
WORKING_LINE = "working..."
_WORKING_LINES: dict[str, str] = {
    **dict.fromkeys(("Glob", "Grep"), "searching files..."),
    "Read": "reading files...",
    **dict.fromkeys(("Edit", "MultiEdit", "Write", "NotebookEdit"), "editing files..."),
    "Bash": "running a command...",
}


class Working(str):
    """A line to show while Claude works: not part of the answer."""


@dataclass
class ClaudeCodeRequest:
    prompt: str
    cwd: Path
    allow_shell: bool = False
    model: str | None = None
    max_turns: int | None = None
    # Extra system-prompt text (the closing report's length), passed with --append-system-prompt.
    append_system_prompt: str | None = None


@dataclass
class ClaudeCodeOutcome:
    """Filled in while a run streams: what the speak switch reads aloud instead of the whole bubble."""

    edited_files: list[str] = field(default_factory=list)  # in first-edit order, no repeats
    closing_text: str = ""  # Claude's text after its last tool call (its own summary)


class ClaudeCodeError(RuntimeError):
    """Raised when the `claude` binary is missing or exits non-zero."""


class ClaudeCodeClient:
    """Thin asyncio wrapper around `claude -p`.

    Lives for the whole app session; each call to `stream_response` spawns a
    fresh subprocess. No session reuse for now — every prompt is a new Claude
    Code conversation (we manage chat history at the Clicky layer if/when we
    want to wire it up).
    """

    def __init__(self, binary_path: str = "claude") -> None:
        self._binary = binary_path

    async def stream_response(
        self,
        request: ClaudeCodeRequest,
        outcome: ClaudeCodeOutcome | None = None,
    ) -> AsyncIterator[str]:
        if inside_repo(request.cwd):
            raise ClaudeCodeError(IN_REPO_MESSAGE)
        if request.cwd == DEFAULT_CODE_FOLDER:
            try:
                request.cwd.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise ClaudeCodeError(f"Couldn't create the folder {request.cwd}: {exc}") from exc
        if not request.cwd.exists():
            raise ClaudeCodeError(
                f"Workspace directory does not exist: {request.cwd}"
            )
        # From the system folders only: a "bwrap" planted earlier on PATH (by Code mode, say) is never used.
        bwrap = shutil.which("bwrap", path=os.defpath)
        if bwrap is None:
            raise ClaudeCodeError(NO_SANDBOX_MESSAGE + "isn't installed. Install the bubblewrap package.")
        not_found = (
            f"`{self._binary}` not found on PATH. "
            "Install Claude Code: https://docs.anthropic.com/en/docs/claude-code"
        )
        if shutil.which(self._binary) is None:
            raise ClaudeCodeError(not_found)

        style = "\n\n".join(filter(None, (ANSWER_STYLE, request.append_system_prompt)))
        cmd = self._build_command(dataclasses.replace(request, append_system_prompt=style))
        # Never the prompt itself: its length only.
        logger.info("spawn: %s with %d options, a prompt of %d characters (cwd=%s)", self._binary, len(cmd) - 3,
                    len(request.prompt), request.cwd)
        cmd = _sandboxed(bwrap, cmd, request.cwd)

        env = dict(os.environ)
        # Stop Claude Code from probing for a TTY-friendly UI.
        env["CLAUDE_CODE_NONINTERACTIVE"] = "1"

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(request.cwd),
                env=env,
            )
        except FileNotFoundError as exc:
            raise ClaudeCodeError(NO_SANDBOX_MESSAGE + "could not be started.") from exc

        parser = _StreamParser(outcome)
        shown = Working(WORKING_LINE)
        assert proc.stdout is not None
        try:
            yield shown
            async for raw in proc.stdout:
                line = raw.decode(errors="replace").strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    logger.debug("non-json output (%d characters)", len(line))
                    continue

                parser.handle(event)
                if parser.working != shown:
                    shown = Working(parser.working)
                    yield shown

            return_code = await proc.wait()
            stderr_bytes = b""
            if proc.stderr is not None:
                stderr_bytes = await proc.stderr.read()
            if return_code != 0:
                err = stderr_bytes.decode(errors="replace").strip()
                if err.startswith("bwrap:"):  # it stopped before claude was started
                    raise ClaudeCodeError(NO_SANDBOX_MESSAGE + f"can't run here ({err.splitlines()[0]})")
                raise ClaudeCodeError(
                    f"claude exited with code {return_code}: {err or '(no stderr)'}"
                )
            answer = clean_answer(parser.answer())
            if answer:
                yield answer
        except asyncio.CancelledError:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=3.0)
            except asyncio.TimeoutError:
                proc.kill()
            raise

    def _build_command(self, request: ClaudeCodeRequest) -> list[str]:
        cmd: list[str] = [
            self._binary,
            "-p",
            # A prompt starting with "-" would be read as an option of the program: a space in front stops that.
            " " + request.prompt if request.prompt.startswith("-") else request.prompt,
            "--output-format",
            "stream-json",
            "--include-partial-messages",
            "--verbose",
            "--permission-mode",
            "acceptEdits",
        ]

        disallowed = [t for t in DEFAULT_DISALLOWED_TOOLS if not (request.allow_shell and t == "Bash")]
        cmd += ["--disallowedTools", *disallowed, *REPO_DENY_RULES]

        if request.model:
            cmd += ["--model", request.model]
        if request.max_turns is not None:
            cmd += ["--max-turns", str(request.max_turns)]
        if request.append_system_prompt:
            cmd += ["--append-system-prompt", request.append_system_prompt]

        return cmd


class _StreamParser:
    """Stateful parser for Claude Code's `stream-json` events.

    The interesting events are `stream_event` envelopes that carry Anthropic
    streaming primitives: `content_block_start`, `content_block_delta`,
    `content_block_stop`. We accumulate per-block state (a text block grows by
    text_delta; a tool_use block grows by input_json_delta). `handle` returns
    the new answer text, never anything about a tool.
    """

    def __init__(self, outcome: ClaudeCodeOutcome | None = None) -> None:
        self._blocks: dict[int, dict] = {}
        self._outcome = outcome if outcome is not None else ClaudeCodeOutcome()
        self._closing: list[str] = []  # text blocks since the last tool call
        self._last_text = ""
        self.working = WORKING_LINE

    def answer(self) -> str:
        """The finished run's answer: the text after the last tool call, or, if none followed it,
        the last thing Claude wrote."""
        for block in self._blocks.values():  # text whose end never arrived still counts
            if block["type"] == "text":
                self._note_text(block["text"])
        self._blocks.clear()
        if not self._outcome.closing_text:
            self._outcome.closing_text = self._last_text
        return self._outcome.closing_text

    def handle(self, event: dict) -> str:
        if event.get("type") != "stream_event":
            return ""
        inner = event.get("event") or {}
        kind = inner.get("type")

        if kind == "content_block_start":
            return self._on_block_start(inner)
        if kind == "content_block_delta":
            return self._on_block_delta(inner)
        if kind == "content_block_stop":
            return self._on_block_stop(inner)
        return ""

    def _on_block_start(self, inner: dict) -> str:
        idx = inner.get("index", 0)
        block = inner.get("content_block") or {}
        self._blocks[idx] = {
            "type": block.get("type"),
            "name": block.get("name"),
            "text": "",
            "input_json": "",
        }
        if block.get("type") == "tool_use":
            self.working = _WORKING_LINES.get(block.get("name"), WORKING_LINE)
        return ""

    def _on_block_delta(self, inner: dict) -> str:
        idx = inner.get("index", 0)
        state = self._blocks.get(idx)
        if state is None:
            return ""
        delta = inner.get("delta") or {}
        dtype = delta.get("type")
        if dtype == "text_delta":
            piece = delta.get("text", "")
            state["text"] += piece
            return piece
        if dtype == "input_json_delta":
            state["input_json"] += delta.get("partial_json", "")
            return ""
        return ""

    def _on_block_stop(self, inner: dict) -> str:
        idx = inner.get("index", 0)
        state = self._blocks.pop(idx, None)
        if state is None:
            return ""
        if state.get("type") == "text":
            self._note_text(state["text"])
            return ""
        if state.get("type") != "tool_use":
            return ""
        try:
            tool_input = json.loads(state["input_json"]) if state["input_json"] else {}
        except json.JSONDecodeError:
            tool_input = {}
        name = state.get("name") or "tool"
        self._note_tool(name, tool_input)
        return ""

    def _note_text(self, text: str) -> None:
        if not text.strip():
            return
        self._last_text = text.strip()
        self._closing.append(text.strip())
        self._outcome.closing_text = "\n\n".join(self._closing)

    def _note_tool(self, name: str, tool_input: dict) -> None:
        self._closing = []
        self._outcome.closing_text = ""
        if name in _EDIT_TOOLS:
            path = tool_input.get("file_path") or tool_input.get("notebook_path") or tool_input.get("path")
            if path and path not in self._outcome.edited_files:
                self._outcome.edited_files.append(str(path))


_EDIT_TOOLS = frozenset({"Edit", "MultiEdit", "Write", "NotebookEdit"})

# The marks of a tool line ("› Read: x.py"), taken out before text is spoken.
_TOOL_LINE = re.compile(r"^\s*(?:›|✎|\$|🔎|→|🌐|☐) [A-Za-z]\w*(?::.*)?$", re.MULTILINE)


def strip_tool_lines(text: str) -> str:
    """Text without tool lines (for speaking it aloud)."""
    return re.sub(r"\n{3,}", "\n\n", _TOOL_LINE.sub("", text)).strip()


_FENCE = re.compile(r"^\s*(`{3,}|~{3,})[^`]*$")
_CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
_HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+")
# "**bold**", not the stars of a path pattern like src/**/*.py or of a power like 2 ** 3.
_BOLD = re.compile(r"(?<![\w/*\\])\*\*(?=[^\s*/])(.+?)(?<=[^\s*/])\*\*(?![\w/*])")


def _clean_line(line: str) -> str:
    """One line of prose without Markdown marks; what stood between backticks is left as it was."""
    spans: list[str] = []

    def keep(match: re.Match) -> str:
        inner = match.group(2)
        if len(inner) > 2 and inner[0] == inner[-1] == " ":
            inner = inner[1:-1]
        spans.append(inner)
        return f"\0{len(spans) - 1}\0"

    line = _CODE_SPAN.sub(keep, line.replace("\0", ""))
    line = _BOLD.sub(r"\1", _HEADING.sub("", line).replace("`", ""))
    return re.sub("\0(\\d+)\0", lambda m: spans[int(m.group(1))], line).rstrip()


def clean_answer(text: str) -> str:
    """The answer for a plain-text bubble: no code fences, stray backticks, bold or heading marks,
    and never two empty lines in a row. The code inside a fence is not touched."""
    out: list[str] = []
    fence = ""  # the mark that opened the code block we are in
    blank = True  # nothing yet: leading empty lines are dropped
    for line in text.splitlines():
        mark = _FENCE.match(line)
        if fence:
            if mark and mark.group(1).startswith(fence) and line.strip() == mark.group(1):
                fence = ""
            else:
                out.append(line)
                blank = False
            continue
        if mark:
            fence = mark.group(1)
            continue
        line = _clean_line(line)
        if line or not blank:
            out.append(line)
        blank = not line
    return "\n".join(out).rstrip()

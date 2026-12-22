"""Code mode's answers: a working line, then only a clean final answer; never a tool line.

Usage: python offline_code_answer.py <repo> <state folder>. No network, no real claude, nothing typed.
A stand-in program plays claude, inside the real bwrap sandbox.
"""
import asyncio
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(ROOT))
os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp(prefix="code-answer-", dir=sys.argv[2])
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from clicky.llm import claude_code as CC

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'} {name}" + ("" if ok else f"  [{str(detail)[:200]}]"))


def event(**inner):
    return {"type": "stream_event", "event": inner}


def text(words):
    return [event(type="content_block_start", index=0, content_block={"type": "text"}),
            event(type="content_block_delta", index=0, delta={"type": "text_delta", "text": words}),
            event(type="content_block_stop", index=0)]


def tool(name, **inputs):
    return [event(type="content_block_start", index=1, content_block={"type": "tool_use", "name": name}),
            event(type="content_block_delta", index=1,
                  delta={"type": "input_json_delta", "partial_json": json.dumps(inputs)}),
            event(type="content_block_stop", index=1)]


CODE = "def f():\n    return `x` ** 2\n\n\n\n# not a heading **kept**"
FINAL = ("## Result\n\n\n\nThe **main** file is `app.py`; it matches `**/*.py` and src/**/*.js, lib/**/*.js.\n"
         "A stray ` mark.\n\n\n\n```python\n" + CODE + "\n```\n\n\n")
CLEAN = ("Result\n\nThe main file is app.py; it matches **/*.py and src/**/*.js, lib/**/*.js.\n"
         "A stray  mark.\n\n" + CODE)
RUN = (text("Let me look around first.") + tool("Glob", pattern="**/*") + tool("Grep", pattern="secretpattern")
       + tool("Read", file_path="/w/app.py") + tool("Edit", file_path="/w/app.py") + tool("Bash", command="ls -la")
       + tool("TodoWrite", todos=[1]) + text(FINAL))
STEPS = ["working...", "searching files...", "reading files...", "editing files...", "running a command...",
         "working..."]

TMP = Path(tempfile.mkdtemp(prefix="zov-code-answer-")).resolve()
EVENTS, ARGS = TMP / "events.json", TMP / "args.json"
program = TMP / "claude.py"
program.write_text(f"""#!{sys.executable}
import json, sys
json.dump(sys.argv[1:], open({str(ARGS)!r}, "w"))
for e in json.load(open({str(EVENTS)!r})):
    print(json.dumps(e), flush=True)
""")
program.chmod(0o755)
client = CC.ClaudeCodeClient(str(program))


def run(events, outcome=None, **request):
    EVENTS.write_text(json.dumps(events))

    async def collect():
        return [c async for c in client.stream_response(CC.ClaudeCodeRequest("p", TMP, **request), outcome)]

    return asyncio.run(collect())


def working(chunks):
    return [str(c) for c in chunks if isinstance(c, CC.Working)]


def answers(chunks):
    return [c for c in chunks if not isinstance(c, CC.Working)]


def style_sent():
    args = json.loads(ARGS.read_text())
    return args.count("--append-system-prompt"), args[args.index("--append-system-prompt") + 1]


# ---------- the stream
outcome = CC.ClaudeCodeOutcome()
chunks = run(RUN, outcome)
check("working lines name what is happening, in order", working(chunks) == STEPS, working(chunks))
check("one answer, and it comes last", answers(chunks) == [chunks[-1]], chunks)
everything = "\n".join(chunks)
check("no tool line, tool name or tool input anywhere",
      not any(x in everything for x in ("Glob", "Grep", "Read", "Edit", "Bash", "TodoWrite", "secretpattern",
                                        "ls -la", "/w/app.py", "›", "✎", "🔎")), everything)
check("the notes before the last tool call are not shown", "look around" not in everything, everything)
check("the answer: marks and big gaps gone, code and path patterns untouched", chunks[-1] == CLEAN, repr(chunks[-1]))
check("speaking still gets Claude's own text and the edited files",
      outcome.closing_text == FINAL.strip() and outcome.edited_files == ["/w/app.py"], outcome)

count, sent = style_sent()
check("every run asks for a short plain answer with no offers",
      count == 1 and sent == CC.ANSWER_STYLE and "Do not offer" in sent, sent)
run(text("ok"), append_system_prompt="LENGTH LINE")
count, sent = style_sent()
check("a picked length goes after it, in the same option",
      count == 1 and sent == CC.ANSWER_STYLE + "\n\nLENGTH LINE", sent)

outcome = CC.ClaudeCodeOutcome()
chunks = run(text("All `done`.") + tool("TodoWrite", todos=[]), outcome)
check("nothing after the last tool: the last thing Claude wrote is the answer",
      answers(chunks) == ["All done."] and outcome.closing_text == "All `done`.", (chunks, outcome))
chunks = run(tool("Write", file_path="/w/x.py"))
check("no text at all: only working lines", answers(chunks) == [] and working(chunks), chunks)

# ---------- cleaning, on its own
for before, after in (
    ("2 ** 3 is 8, and pass **kwargs and **args.", "2 ** 3 is 8, and pass **kwargs and **args."),
    ("**`x`** is set", "x is set"),
    ("Type `` ` `` to quote", "Type ` to quote"),
    ("issue #4 stays", "issue #4 stays"),
    ("~~~\n**a**\n```\n~~~", "**a**\n```"),
    ("open fence:\n```\n  kept `b`", "open fence:\n  kept `b`"),
):
    check(f"cleaning {before!r}", CC.clean_answer(before) == after, repr(CC.clean_answer(before)))

# ---------- the bubble
from PyQt6.QtWidgets import QApplication

app = QApplication([])
from clicky import state as st
from clicky.ui.overlay import Overlay

loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)
overlay = Overlay()
sm = st.CompanionStateMachine(overlay)
sm._claude_code = client
shown = []
overlay.update_bubble_text = shown.append
EVENTS.write_text(json.dumps(RUN))
loop.run_until_complete(sm._run_claude_code("p", str(TMP)))
check("bubble: the working line shows under the folder while Claude works",
      len(shown) == len(STEPS) + 1
      and all(s.startswith("workspace: ") and s.endswith("\n\n" + step) for s, step in zip(shown, STEPS)), shown)
check("bubble: the answer replaces it: no working line, no folder line", shown[-1:] == [CLEAN], shown[-1:])
EVENTS.write_text(json.dumps(tool("Write", file_path="/w/x.py")))
shown.clear()
loop.run_until_complete(sm._run_claude_code("p", str(TMP)))
check("bubble: with no text the working line still goes", shown[-1:] == ["(no output)"], shown)

shutil.rmtree(TMP, ignore_errors=True)
print(f"{sum(RESULTS)}/{len(RESULTS)} passed")

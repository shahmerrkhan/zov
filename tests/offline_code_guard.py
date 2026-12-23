"""Code mode's guard: never in Zov's own repo, deny rules, and the bwrap sandbox.

Usage: python offline_code_guard.py <repo> <state folder>. No network, no real claude, nothing typed.
The sandbox checks run the real bwrap around a stand-in program, with a scratch folder playing the repo.
"""
import asyncio
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(ROOT))
os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp(prefix="code-guard-", dir=sys.argv[2])
os.environ["QT_QPA_PLATFORM"] = "offscreen"

from clicky import config
from clicky.llm import claude_code as CC

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'} {name}" + ("" if ok else f"  [{str(detail)[:200]}]"))


TMP = Path(tempfile.mkdtemp(prefix="zov-code-guard-")).resolve()
WORK = TMP / "work"
WORK.mkdir()
(TMP / "link").symlink_to(ROOT)
(TMP / "deep").symlink_to(ROOT / "clicky")
DEFAULT = TMP / "zov-code"
REAL_DEFAULT = config.DEFAULT_CODE_FOLDER

# ---------- which folders count as the repo
check("the default Code folder is ~/zov-code, outside the repo",
      REAL_DEFAULT == Path.home() / "zov-code" and not CC.inside_repo(REAL_DEFAULT)
      and config.Settings.model_fields["claude_code_workspace"].default == str(REAL_DEFAULT))
for name, path in (("the repo", ROOT), ("a folder inside it", ROOT / "clicky"), ("a folder not made yet", ROOT / "zz/y"),
                   ("a symlink to it", TMP / "link"), ("a symlink into it", TMP / "deep"),
                   ("the /proc/self/root path", f"/proc/self/root{ROOT}"), ("a .. path", ROOT / "clicky" / "..")):
    check(f"counts as the repo: {name}", CC.inside_repo(path), path)
for name, path in (("a scratch folder", WORK), ("the repo's parent", ROOT.parent), ("a sibling", f"{ROOT}-x")):
    check(f"not the repo: {name}", not CC.inside_repo(path), path)
check("a saved folder inside the repo becomes the default, others stay",
      CC.code_folder(str(TMP / "link")) == str(REAL_DEFAULT) and CC.code_folder(str(WORK)) == str(WORK))

# ---------- the command
client = CC.ClaudeCodeClient("claude")
for shell in (False, True):
    built = client._build_command(CC.ClaudeCodeRequest("p", WORK, allow_shell=shell))
    denied = built[built.index("--disallowedTools") + 1:]
    check(f"deny rules for the repo and EnterWorktree (shell {'on' if shell else 'off'})",
          built[0] == "claude" and f"Edit(/{ROOT}/**)" in denied and "EnterWorktree" in denied
          and ("Bash" in denied) != shell and str(ROOT).startswith("/"), denied)


async def run(c, request):
    """(the last text, the error message or None)"""
    text = ""
    try:
        async for text in c.stream_response(request):
            pass
    except CC.ClaudeCodeError as exc:
        return text, str(exc)
    return text, None


SPAWNS = []
real_exec, real_which = asyncio.create_subprocess_exec, shutil.which


async def no_exec(*cmd, **kw):
    SPAWNS.append(cmd)
    raise FileNotFoundError


# ---------- refusals: nothing is started
CC.asyncio.create_subprocess_exec = no_exec
CC.DEFAULT_CODE_FOLDER = DEFAULT
for name, path in (("the repo", ROOT), ("a symlink into the repo", TMP / "deep")):
    _, err = asyncio.run(run(client, CC.ClaudeCodeRequest("p", path)))
    check(f"refused in {name}, told plainly, nothing started", err == CC.IN_REPO_MESSAGE and not SPAWNS, err)
CC.shutil.which = lambda name, **kw: None if name == "bwrap" else real_which(name, **kw)
_, err = asyncio.run(run(client, CC.ClaudeCodeRequest("p", WORK)))
check("no bwrap: refused with a plain message, nothing started", err and "bubblewrap" in err and not SPAWNS, err)
CC.shutil.which = real_which
_, err = asyncio.run(run(CC.ClaudeCodeClient("zz-no-such-program"), CC.ClaudeCodeRequest("p", WORK)))
check("no claude: the 'not found' message, nothing started", err and "not found" in err and not SPAWNS, err)
_, err = asyncio.run(run(CC.ClaudeCodeClient(sys.executable), CC.ClaudeCodeRequest("p", DEFAULT)))
check("the default folder is created when first used", DEFAULT.is_dir(), err)
spawned = list(SPAWNS[-1]) if SPAWNS else []
check("what is started is bwrap, with claude's command after '--'",
      spawned[:1] == [real_which("bwrap", path=os.defpath)] and spawned[spawned.index("--") + 1] == sys.executable
      and "--unshare-pid" in spawned and "--die-with-parent" in spawned, spawned[:20])
CC.asyncio.create_subprocess_exec = real_exec

# ---------- a planted bwrap earlier on PATH is not used
planted = TMP / "planted"
planted.mkdir()
(planted / "bwrap").write_text("#!/bin/sh\n")
(planted / "bwrap").chmod(0o755)
old_path = os.environ["PATH"]
os.environ["PATH"] = f"{planted}:{old_path}"
CC.asyncio.create_subprocess_exec = no_exec
asyncio.run(run(CC.ClaudeCodeClient(sys.executable), CC.ClaudeCodeRequest("p", WORK)))
CC.asyncio.create_subprocess_exec = real_exec
os.environ["PATH"] = old_path
check("a 'bwrap' planted earlier on PATH is never used", SPAWNS[-1][0] != str(planted / "bwrap"), SPAWNS[-1][0])

# ---------- bwrap that can't run
broken = TMP / "bwrap"
broken.write_text("#!/bin/sh\necho 'bwrap: setting up uid map: Permission denied' >&2\nexit 1\n")
broken.chmod(0o755)
CC.shutil.which = lambda name, **kw: str(broken) if name == "bwrap" else real_which(name, **kw)
# a stand-in "claude" that exists on any machine: the client refuses a missing claude before it tries bwrap
_, err = asyncio.run(run(CC.ClaudeCodeClient(sys.executable), CC.ClaudeCodeRequest("p", WORK)))
check("bwrap can't run: refused with a plain message", err and err.startswith(CC.NO_SANDBOX_MESSAGE), err)
CC.shutil.which = real_which

# ---------- the real sandbox around a stand-in program; a scratch folder plays the repo
fake_repo, runtime = TMP / "repo", TMP / "runtime"
fake_repo.mkdir()
runtime.mkdir()
(fake_repo / "kept").write_text("kept")
(runtime / "zov-webhands.sock").write_text("")
(TMP / "repo-link").symlink_to(fake_repo)
probe = TMP / "probe.py"
probe.write_text(f"""#!{sys.executable}
import json, os
out = []
def tried(name, work):
    try:
        work()
        out.append(name + "=done")
    except OSError:
        out.append(name + "=refused")
repo, link = {str(fake_repo)!r}, {str(TMP / "repo-link")!r}
tried("new", lambda: open(repo + "/new", "w").close())
tried("change", lambda: open(repo + "/kept", "a").write("x"))
tried("symlink", lambda: open(link + "/new2", "w").close())
tried("remove", lambda: os.remove(repo + "/kept"))
tried("rename", lambda: os.rename(repo, repo + "-moved"))
tried("own", lambda: open("made-here", "w").close())
out.append("runtime=" + str(os.listdir({str(runtime)!r})))
out.append("outsider=" + str(os.path.exists("/proc/{os.getpid()}")))
def emit(e):
    print(json.dumps({{"type": "stream_event", "event": e}}))
emit({{"type": "content_block_start", "index": 0, "content_block": {{"type": "text"}}}})
emit({{"type": "content_block_delta", "index": 0, "delta": {{"type": "text_delta", "text": " ".join(out)}}}})
""")
probe.chmod(0o755)
real_repo, old_runtime = CC.REPO, os.environ.get("XDG_RUNTIME_DIR")
CC.REPO, os.environ["XDG_RUNTIME_DIR"] = fake_repo, str(runtime)
text, err = asyncio.run(run(CC.ClaudeCodeClient(str(probe)), CC.ClaudeCodeRequest("p", WORK)))
CC.REPO = real_repo
if old_runtime is None:
    del os.environ["XDG_RUNTIME_DIR"]
else:
    os.environ["XDG_RUNTIME_DIR"] = old_runtime
check("the sandbox runs", err is None and "new=" in text, err or text)
for what in ("new", "change", "symlink", "remove", "rename"):
    check(f"inside the sandbox, the repo refuses: {what}", f"{what}=refused" in text, text)
check("...and on disk the repo is unchanged",
      sorted(p.name for p in fake_repo.iterdir()) == ["kept"] and (fake_repo / "kept").read_text() == "kept")
check("its own folder is still writable", "own=done" in text and (WORK / "made-here").exists(), text)
check("the runtime folder looks empty", "runtime=[]" in text, text)
check("other programs are out of sight", "outsider=False" in text, text)

# ---------- Zov's own handling of the folder
from PyQt6.QtWidgets import QApplication

app = QApplication([])
from clicky import state as st
from clicky import state_store as SS
from clicky.ui.overlay import Overlay

loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)
CC.DEFAULT_CODE_FOLDER = REAL_DEFAULT  # only compared below, never created
SS.save_state(SS.PersistedState(claude_code_workspace=str(TMP / "link")))
overlay = Overlay()
sm = st.CompanionStateMachine(overlay)
check("a saved repo folder is moved to the default when Zov starts, and saved",
      sm._persisted.claude_code_workspace == str(REAL_DEFAULT)
      and SS.load_state().claude_code_workspace == str(REAL_DEFAULT), SS.load_state())
sm._on_workspace_changed(str(WORK))
check("a folder outside the repo is kept as picked", SS.load_state().claude_code_workspace == str(WORK))
sm._on_workspace_changed(str(ROOT / "clicky"))
check("picking a repo folder gives the default instead, on the button too",
      SS.load_state().claude_code_workspace == str(REAL_DEFAULT)
      and overlay._input_card._workspace == str(REAL_DEFAULT), SS.load_state())
SPAWNS.clear()
CC.asyncio.create_subprocess_exec = no_exec
shown = []
overlay.update_bubble_text = shown.append
workspace, rest = sm._parse_workspace_prefix(f"@{TMP / 'deep'} fix it")
loop.run_until_complete(sm._run_claude_code(rest, workspace))
check("@ path inside the repo: Code mode doesn't start and says why",
      shown[-1:] == [CC.IN_REPO_MESSAGE] and not SPAWNS, shown)
CC.asyncio.create_subprocess_exec = real_exec

shutil.rmtree(TMP, ignore_errors=True)
print(f"{sum(RESULTS)}/{len(RESULTS)} passed")

"""Pending background tasks on disk: the private state file, resuming after a restart, Quit.
Part 1: the file alone (clicky/taskstore.py) in a scratch folder. Part 2: through Clicky (harness_bg.py)."""
import json, os, stat, sys, tempfile, time
SCRATCH = tempfile.mkdtemp(prefix="clicky-taskstore-")
sys.argv = sys.argv[:2] + [SCRATCH]   # this suite's own state folder
from harness_bg import *
from clicky import taskstore as TS
PATH = TS.store_path()
def rec(i=1, **k):
    r = dict(id=f"id{i}", request=f"request {MARK}", draft=f"draft {MARK}", target=dict(window_id=7, pid=70, app_class="Mousepad", app_name="mousepad"),
             follow_up=False, earlier=[], tries=0, attempts=0, typing_started=False, ready_at=None, length=None, strong=False)
    r.update(k); return r
def mode(p): return stat.S_IMODE(os.lstat(p).st_mode)

# ====================== Part 1: the file
check("the file is background.json in Clicky's state folder", PATH == os.path.join(SCRATCH, "clicky", "background.json") or str(PATH) == os.path.join(SCRATCH, "clicky", "background.json"))
check("nothing saved yet: loading gives no tasks, and no file is made", TS.load() == [] and not os.path.exists(PATH))
ok = TS.save([rec(1), rec(2)])
check("saving writes the tasks, and loading gives them back", ok and TS.load() == [rec(1), rec(2)])
check("the file is owner-only (0600)", mode(PATH) == 0o600, oct(mode(PATH)))
check("no temporary file is left behind", sorted(os.listdir(os.path.dirname(PATH))) == ["background.json"], os.listdir(os.path.dirname(PATH)))
TS.save([rec(3)])
check("every save rewrites the whole list", TS.load() == [rec(3)] and mode(PATH) == 0o600)
check("saving an empty list deletes the file", TS.save([]) and not os.path.exists(PATH))
check("deleting a file that isn't there is fine", TS.delete() is True)

victim = os.path.join(SCRATCH, "victim.txt"); open(victim, "w").write("keep me")
os.symlink(victim, PATH)
got = TS.load()
check("a link where the file should be is never followed when loading", got == [] and open(victim).read() == "keep me" and not os.path.islink(PATH))
os.symlink(victim, PATH); TS.save([rec(1)])
check("saving replaces a link with a real file; what the link pointed at is untouched",
      not os.path.islink(PATH) and open(victim).read() == "keep me" and TS.load() == [rec(1)] and mode(PATH) == 0o600)
tmp = PATH.with_name(f".background.json.{os.getpid()}.tmp"); os.symlink(victim, tmp); TS.save([rec(2)])
check("a link planted at the temporary name isn't written through either", open(victim).read() == "keep me" and TS.load() == [rec(2)])
TS.delete(); LOG.clear()
open(PATH, "w").write('{"version": 1, "tasks": [{"id": "x", "requ')
got = TS.load(); aside = PATH.with_name("background.json.damaged")
check("a damaged file: no tasks, no crash, the file is moved aside", got == [] and not os.path.exists(PATH) and os.path.exists(aside))
check("and that is logged as a code", any("the saved file is ignored (damaged)" in x for x in LOG), LOG[-2:])
for bad, code in (('[1, 2]', "unknown_format"), ('{"version": 99, "tasks": []}', "unknown_format"), ('{"tasks": "x", "version": 1}', "unknown_format")):
    open(PATH, "w").write(bad); LOG.clear()
    check(f"a file in an unknown shape is ignored ({bad[:24]})", TS.load() == [] and any(code in x for x in LOG))
open(PATH, "w").write(json.dumps({"version": 1, "tasks": [rec(1), {"id": 5}, "x", rec(2, target={"window_id": "seven", "app_class": "x"}), rec(3)]}))
check("entries that can't be used are dropped, the good ones are kept", [t["id"] for t in TS.load()] == ["id1", "id3"])
os.makedirs(str(PATH) + ".d", exist_ok=True); TS.delete(); os.rmdir(str(PATH) + ".d"); os.mkdir(PATH)
check("a folder where the file should be: no tasks, no crash", TS.load() == [])
if os.path.isdir(PATH): os.rmdir(PATH)
for p in (aside,):
    if os.path.exists(p): os.unlink(p)
check("nothing about the tasks' text is ever logged by the store", MARK not in "".join(LOG))

# ====================== Part 2: through Clicky
def on_disk(): return json.load(open(PATH))["tasks"] if os.path.exists(PATH) else []
def restart(drop=False):
    """What a shutdown does to the tasks, then a fresh start that reads the file again."""
    sm._drop_tasks = drop
    loop.run_until_complete(sm._close_tasks())
    sm._tasks._tasks.clear(); sm._tasks._typed_boxes.clear(); sm._tasks._closed = False
    sm._store_frozen = False; sm._drop_tasks = False

setup(idle=0.0); ask(BG_REQ); until(lambda: logged("draft ready"))
disk = on_disk(); raw = open(PATH).read()
check("a pending task is saved with its request, draft, window ids, app class and name, tries and times",
      len(disk) == 1 and disk[0]["request"] == BG_REQ and disk[0]["draft"] == f"BG draft {MARK}"
      and disk[0]["target"] == dict(window_id=NOTES.window_id, pid=NOTES.pid, app_class="Mousepad", app_name="mousepad")
      and disk[0]["tries"] == 0 and disk[0]["typing_started"] is False and isinstance(disk[0]["ready_at"], float), disk)
check("the page title is not in the file", "notes.txt" not in raw)
check("the file is owner-only", mode(PATH) == 0o600)
IDLE[0] = 10.0; until(lambda: sm._typer.calls != []); spin(0.1)
check("delivered: the task leaves the file, and the empty file is deleted", sm._typer.calls == [f"BG typed {MARK}"] and not os.path.exists(PATH))
setup(idle=0.0); ask(BG_REQ); until(lambda: on_disk() != []); sm.cancel_background(); spin(0.1)
check("cancelled from the tray: the file is deleted", not os.path.exists(PATH) and sm._typer.calls == [])
setup(script=[STOP_REPLY]); sm._tasks._gaps_s = (0.01,); ask(BG_REQ); until(lambda: clip != [], 6.0); spin(0.1)
check("failed after its tries: the file is deleted", not os.path.exists(PATH))

class MarkTyper(Typer):
    async def type_draft(self, target, draft, cancel, where="caret"):
        self.on_disk_mark = [t["typing_started"] for t in on_disk()]
        return await super().type_draft(target, draft, cancel, where)
setup(idle=0.0); sm._typer = MarkTyper(); ask(BG_REQ); until(lambda: logged("draft ready")); IDLE[0] = 10.0
until(lambda: sm._typer.calls != [])
check("'typing started' is on disk before the first character is typed", sm._typer.on_disk_mark == [True], getattr(sm._typer, "on_disk_mark", None))

# ---- a tray Restart (or a crash): the task carries on
setup(idle=0.0); ask(BG_REQ); until(lambda: logged("draft ready"))
restart()
check("a Restart stops the task but keeps it in the file", len(on_disk()) == 1 and sm.background_count() == 0 and sm._typer.calls == [])
calls_before = len(sm._router.calls); n = sm.resume_background()
check("after the restart the task is resumed", n == 1 and sm.background_count() == 1 and logged("resumed after a restart (draft ready"))
IDLE[0] = 10.0; ok = until(lambda: sm._typer.calls != [])
check("its draft is typed once and is not written again by Gemini", ok and sm._typer.calls == [f"BG typed {MARK}"] and len(sm._router.calls) == calls_before)
spin(0.2)
check("then the file is gone and nothing is typed twice", not os.path.exists(PATH) and sm._typer.calls == [f"BG typed {MARK}"])

setup(delay=0.5); ask(BG_REQ); spin(0.1); restart()
check("a task saved while its draft was still being written has no draft in the file", len(on_disk()) == 1 and on_disk()[0]["draft"] == "")
sm._router = SlowRouter(0.05); n = sm.resume_background(); ok = until(lambda: sm._typer.calls != [])
check("after the restart its draft is written and typed, once", n == 1 and ok and sm._typer.calls == [f"BG typed {MARK}"] and len(sm._router.calls) == 1)

setup(); TS.save([rec(1, typing_started=True, target=dict(window_id=NOTES.window_id, pid=NOTES.pid, app_class="Mousepad", app_name="mousepad"), ready_at=time.time())])
n = sm.resume_background(); ok = until(lambda: clip != [])
spin(0.3)
check("a task that had started typing before the restart is never typed again",
      n == 1 and ok and sm._typer.calls == [] and sm._gemini.prompts == [] and clip == [f"draft {MARK}"], (sm._typer.calls, clip))
check("its draft goes to the bubble and the clipboard, saying it may have been partly typed",
      "may have been partly typed" in sm._explanation and logged("bubble: showed background_restarted_mid_typing"), sm._explanation)
check("and it leaves the file", not os.path.exists(PATH))

HERE = dict(window_id=NOTES.window_id, pid=NOTES.pid, app_class="Mousepad", app_name="mousepad")
setup(); INFO.clear(); CURRENT[0] = None; sm._tasks._gaps_s = (0.01,)
TS.save([rec(1, target=HERE, ready_at=time.time())]); sm.resume_background(); ok = until(lambda: clip != [], 6.0)
check("after a restart the window id is gone: every try counts as 'window closed', nothing is typed anywhere",
      ok and sm._typer.calls == [] and len(logged("retry (window_gone)")) == 10 and "closed or hidden" in sm._explanation, len(logged("retry (window_gone)")))
setup(); INFO[NOTES.window_id] = WN.WindowInfo(NOTES.window_id, 9999, "Mousepad", "other", 0, 0, 10, 10); sm._tasks._gaps_s = (0.01,)
TS.save([rec(1, target=HERE, ready_at=time.time())]); sm.resume_background(); ok = until(lambda: clip != [], 6.0)
check("the same window number now belongs to another process: never typed into", ok and sm._typer.calls == [] and logged("retry (window_gone)"))
setup(); TS.save([rec(1, target=HERE, ready_at=time.time() - 700)]); sm.resume_background(); ok = until(lambda: clip != [])
check("the 10-minute cap counts real time, also while Clicky wasn't running: an old task fails at once",
      ok and sm._typer.calls == [] and logged("background_failed_cap_reached") and sm._explanation.startswith("Zov tried but couldn't"), sm._explanation)
setup(script=[STOP_REPLY]); TS.save([rec(1, target=HERE, ready_at=time.time(), tries=9, attempts=9)]); sm.resume_background(); ok = until(lambda: clip != [])
check("the tries used before the restart still count: one more failed try is the 10th", ok and len(logged("delivery try")) == 1 and logged("delivery try 10: retry") and logged("background_failed_tries_used"), logged("delivery try"))
mine = field("0:1", "editor", multi=True, focused=True, y=60, text=f"old words here {MARK}")
setup(boxes=[mine], idle=0.0); sm._last_fill = (NOTES.window_id, [st.Earlier(f"old words here {MARK}", "message", "editor", mine)])
ask(BG_REQ); until(lambda: logged("draft ready")); restart(); sm._last_fill = None; sm.resume_background()
IDLE[0] = 10.0; until(lambda: sm._gemini.prompts != [])
check("a follow-up stays a follow-up after the restart (decided when it was asked, kept in the file)",
      any("what clicky typed last time" in p for p in sm._gemini.prompts) and logged("where-to-type: a follow-up"))
sm.cancel_background(); spin(0.2)

setup(); open(PATH, "w").write("not json at all {{{")
n = sm.resume_background()
check("a damaged file at start: no task, no crash, and Clicky works as usual", n == 0 and sm.background_count() == 0 and not os.path.exists(PATH))
aside = PATH.with_name("background.json.damaged")
if os.path.exists(aside): os.unlink(aside)
setup(); TS.save([rec(i, target=dict(HERE, window_id=300 + i), ready_at=time.time()) for i in range(1, 6)]); n = sm.resume_background()
check("at most 3 tasks are resumed", n == 3 and sm.background_count() == 3, n)
sm.cancel_background(); spin(0.2)

# ---- Quit drops the pending tasks
setup(idle=0.0, delay=0.05); ask(BG_REQ); until(lambda: logged("draft ready"))
sm._tasks.start(__import__("gate_fakes").words(f"second very long {MARK}"), st.WritingTarget(88, 5151, "Mousepad", "x", 0, 0, 10, 10), payload=st.ParsedPrompt(__import__("gate_fakes").words(f"second very long {MARK}")))
until(lambda: len(logged("draft ready")) == 2)
newest = max(sm._tasks.running(), key=lambda t: t.ready_at).draft
sm.user_quit(); loop.run_until_complete(sm._close_tasks()); IDLE[0] = 10.0; spin(0.3)
check("Quit drops the pending tasks: nothing is typed and none is left running", sm._typer.calls == [] and sm.background_count() == 0)
check("the newest finished draft is copied to the clipboard", clip == [newest], clip)
check("and the state file is deleted", not os.path.exists(PATH))
check("a start after Quit resumes nothing", (setattr(sm._tasks, "_closed", False), setattr(sm, "_store_frozen", False), sm.resume_background())[2] == 0)
check("the log never holds a request or a draft", MARK not in "".join(LOG))
check("the tray's and the panel's Quit are wired to drop the tasks; Restart is not",
      "tray.quit_requested.connect(state_machine.user_quit)" in open(os.path.join(sys.argv[1], "clicky/app.py")).read()
      and "panel.quit_requested.connect(state_machine.user_quit)" in open(os.path.join(sys.argv[1], "clicky/app.py")).read()
      and "restart_requested.connect(state_machine.user_quit)" not in open(os.path.join(sys.argv[1], "clicky/app.py")).read())
import shutil; shutil.rmtree(SCRATCH, ignore_errors=True)
finish()

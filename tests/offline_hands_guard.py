"""H3a-H3c (plan-hands): the acting guard for Act mode, not wired. clicky/acting/guard.py.

H3a: Act kinds, limits 30 / 300 s / 4, the Act-mode gate, one model answer per batch (R9).
H3b: per-kind rules: app allowlist (R2), unknown role (R3), one line (R4), word list only (R6), Page
keys (R12), shortcut list (R11), link scope (R1), projects folder (R18), close only own windows (D9).
H3c: the away gate (R15, R16, R17) and the end-of-task focus check (D14).
Every rule has ALLOWED and REFUSED checks, so a guard that refuses (or allows) everything fails
about half of this suite. Pure Python: no X, no input, no network, nothing on the desktop."""
import os, sys, tempfile
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp(prefix="clicky-handsguard-")
os.environ["GEMINI_API_KEY"] = "fake"
from clicky.acting import guard as G
from clicky.acting.guard import ActTask, AgentTask, Limits
from clicky.hands import api as H
from clicky.hands.api import Action, ElementRef, Observation, WindowRef

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

class Clock:
    def __init__(self): self.t = 1000.0
    def __call__(self): return self.t

# ---------- a fake observation: a browser, an editor Clicky opened, a terminal
FF = WindowRef(101, 1001, "firefox", "Page", 0)
XED = WindowRef(102, 1002, "xed", "Notes", 1, opened_by_clicky=True)
TERM = WindowRef(103, 1003, "xfce4-terminal", "Terminal", 0)
TAB = ElementRef(1, 101, "a11y", "page tab", "Next tab", (10, 10, 50, 20))
BOX = ElementRef(2, 101, "a11y", "entry", "Search", (10, 40, 200, 20))
ROW = ElementRef(3, 101, "a11y", "list item", "Inbox", (10, 70, 200, 20))
TBOX = ElementRef(4, 103, "a11y", "terminal", "Terminal", (0, 0, 800, 600))
LINK = ElementRef(5, 101, "a11y", "link", "Docs", (10, 100, 60, 20))
OBS = Observation(0, 4, (FF, XED, TERM), 101, LINK, (TAB, BOX, ROW, TBOX, LINK))

# A well-formed action of every Act kind (ALLOWED by the guard in H3a-H3c with this observation).
GOOD = {
    H.LIST_WINDOWS: {},
    H.OBSERVE: {},
    H.SWITCH_WORKSPACE: {"n": 1},
    H.MOVE_WINDOW: {"window": 102, "n": 2},
    H.FOCUS_WINDOW: {"window": 101},
    H.LAUNCH: {"app": "xed"},
    H.OPEN_LINK: {"link": "https://docs.new"},
    H.CLOSE_WINDOW: {"window": 102},
    H.CLICK: {"element": 1},
    H.TYPE: {"element": 2, "text": "hello"},
    H.SCROLL: {"element": 3, "direction": "down"},
    H.READ_PAGE: {"window": 101},
    H.SHORTCUT: {"name": "next_tab"},
    H.RUN_TEMPLATE: {"template": "mkdir", "path": "demo"},
}
LABEL = {H.CLICK: "Next tab", H.TYPE: "Search", H.SCROLL: "Inbox"}

def act(kind, args=None, tag="", **kw):
    a = dict(args if args is not None else GOOD[kind])
    return Action(kind, a, label=kw.pop("label", LABEL.get(kind, "")), does=kw.pop("does", "goes on"), tag=tag, **kw)

def task(**kw):
    return AgentTask(clock=kw.pop("clock", Clock()), **kw)

def run(t, actions, obs=OBS, switch_on=True, act_mode=True, **kw):
    """Accept one answer for these actions, then authorize each: the list of refusals (None = ran)."""
    tag = t.answer_tag()
    if not t.accept_answer(tag, len(actions)):
        return ["answer refused"]
    out = []
    for a in actions:
        a = Action(a.kind, a.args, a.label, a.does, a.safe, a.why, tag)
        out.append(t.authorize(a, obs, switch_on=switch_on, act_mode=act_mode, **kw))
    return out

def one(kind, args=None, t=None, **kw):
    t = t or task()
    return run(t, [act(kind, args, **{k: v for k, v in kw.items() if k in ("label", "does", "safe")})],
               **{k: v for k, v in kw.items() if k not in ("label", "does", "safe")})[0]

def code(r): return getattr(r, "code", None)

# ================= H3a: kinds, limits, mode gate =================
check("ACT_KINDS is exactly the hands' action kinds", G.ACT_KINDS == frozenset(H.ACTION_KINDS))
check("GOOD covers every Act kind", set(GOOD) == set(G.ACT_KINDS), set(G.ACT_KINDS) ^ set(GOOD))
check("ACT_KINDS has no finish, ask_user or drag", not ({"finish", "ask_user", "drag"} & G.ACT_KINDS))
check("Write's ALLOWED_KINDS untouched (6 kinds, no Act kind)",
      G.ALLOWED_KINDS == frozenset({"open link", "start app", "switch window", "press button", "click point",
                                    "ask again with the buttons"}) and not (G.ALLOWED_KINDS & G.ACT_KINDS))
check("ACT_LIMITS is 30 / 300 s / 4", (G.ACT_LIMITS.steps, G.ACT_LIMITS.seconds, G.ACT_LIMITS.opened) == (30, 300.0, 4))
check("Write's limits are 8 / 60 s / 2", (G.MAX_STEPS, G.TASK_LIMIT_S, G.MAX_OPENED) == (8, 60.0, 2))
wt = ActTask()
check("ActTask defaults still 8 / 60 s / 2", (wt._max_steps, wt._limit_s, wt._max_opened) == (8, 60.0, 2))
check("Act quota share is a constant between 0 and 1", 0 < G.ACT_QUOTA_SHARE < 1)

# ---------- ALLOWED: every kind in Act mode with the switch on and room left; counters move exactly
for kind in sorted(GOOD):
    t = task()
    r = one(kind, t=t)
    opens = kind in (H.LAUNCH, H.OPEN_LINK)
    check(f"ALLOWED: {kind} in Act mode", r is None, r)
    check(f"counters: {kind} moves steps by 1 and opened by {int(opens)}",
          (t.steps_used, t.opened) == (1, int(opens)), (t.steps_used, t.opened))

# ---------- REFUSED: every kind with Esc set, switch off, Act mode off
for kind in sorted(GOOD):
    t = task(); tag = t.answer_tag(); t.accept_answer(tag, 1); t.stop("Esc")
    r = t.authorize(act(kind, tag=tag), OBS, switch_on=True, act_mode=True)
    check(f"REFUSED: {kind} after Esc", code(r) == H.STOPPED and t.steps_used == 0, r)
    t = task(); r = one(kind, t=t, switch_on=False)
    check(f"REFUSED: {kind} with the tray switch off", code(r) == H.REFUSED and t.steps_used == 0, r)
    t = task(); r = one(kind, t=t, act_mode=False)
    check(f"REFUSED: {kind} with Act mode off", code(r) == H.REFUSED and t.steps_used == 0, r)

# ---------- REFUSED: every kind at the step and time limits; opening kinds at the opened limit
for kind in sorted(GOOD):
    t = task(); t.steps_used = 30
    r = one(kind, t=t)
    check(f"REFUSED: {kind} at 30 steps used", code(r) == H.LIMIT and t.stopped, r)
    clk = Clock(); t = task(clock=clk); clk.t += 300.0
    r = one(kind, t=t)
    check(f"REFUSED: {kind} after 300 s", code(r) == H.LIMIT and t.stopped, r)
    t = task(); t.opened = 4
    r = one(kind, t=t)
    if kind in (H.LAUNCH, H.OPEN_LINK):
        check(f"REFUSED: {kind} with 4 already opened", code(r) == H.LIMIT and t.opened == 4, r)
    else:
        check(f"ALLOWED: {kind} with 4 opened (opens nothing)", r is None, r)
clk = Clock(); t = task(clock=clk); clk.t += 299.0
check("ALLOWED: an action at 299 s", one(H.OBSERVE, t=t) is None)
clk = Clock(); t = task(clock=clk); t.pause(); clk.t += 1000.0; t.resume()
check("ALLOWED: time waiting for the user doesn't count", one(H.OBSERVE, t=t) is None)

# ---------- the 30th step allowed, the 31st refused (batches of 3 and 1, all real)
t = task(); results = []
for _ in range(10):
    results += run(t, [act(H.OBSERVE)] * 3)
check("30 steps over 10 answers all allowed", all(r is None for r in results) and t.steps_used == 30, t.steps_used)
r = run(t, [act(H.OBSERVE)])[0]
check("REFUSED: the 31st step", code(r) == H.LIMIT and t.stopped and t.steps_used == 30, r)
t = task(); t.steps_used = 29
check("ALLOWED: the 30th step", run(t, [act(H.OBSERVE)])[0] is None and t.steps_used == 30)

# ---------- a batch of 3 uses one answer and 3 steps
t = task(); rs = run(t, [act(H.OBSERVE), act(H.SCROLL), act(H.CLICK)])
check("a batch of 3: all allowed", rs == [None, None, None], rs)
check("a batch of 3: one answer, 3 steps", (t.answers, t.steps_used) == (1, 3), (t.answers, t.steps_used))

# ---------- the same answer tag used again is refused
t = task(); tag = t.answer_tag()
check("ALLOWED: first use of an answer tag", t.accept_answer(tag, 2))
check("REFUSED: the same answer tag accepted again", not t.accept_answer(tag, 2))
a = act(H.OBSERVE, tag=tag)
check("ALLOWED: action 1 of 2 under the tag", t.authorize(a, OBS, switch_on=True, act_mode=True) is None)
check("ALLOWED: action 2 of 2 under the tag", t.authorize(a, OBS, switch_on=True, act_mode=True) is None)
r = t.authorize(a, OBS, switch_on=True, act_mode=True)
check("REFUSED: a 3rd action under a 2-action answer", code(r) == H.REFUSED and t.steps_used == 2, r)
new = t.answer_tag(); t.accept_answer(new, 1)
r = t.authorize(act(H.OBSERVE, tag=tag), OBS, switch_on=True, act_mode=True)
check("REFUSED: an old answer's tag after a new answer", code(r) == H.REFUSED, r)
check("REFUSED: that refusal ended the new answer's batch too",
      t.authorize(act(H.OBSERVE, tag=new), OBS, switch_on=True, act_mode=True) is not None)
t = task(); old = t.answer_tag(); t.accept_answer(old, 1); new = t.answer_tag(); t.accept_answer(new, 1)
check("ALLOWED: the new answer's action", t.authorize(act(H.OBSERVE, tag=new), OBS, switch_on=True, act_mode=True) is None)
t = task()
check("REFUSED: an answer tag of another task", not t.accept_answer(task().answer_tag(), 1))
check("REFUSED: an answer for a future request", not t.accept_answer(f"{t.id}:5", 1))
check("REFUSED: an answer with 4 actions", not t.accept_answer(t.answer_tag(), 4))
check("REFUSED: an answer with 0 actions", not t.accept_answer(t.answer_tag(), 0))
check("REFUSED: an answer count that is True", not t.accept_answer(t.answer_tag(), True))
check("REFUSED: an answer with no tag", not t.accept_answer(None, 1))
r = t.authorize(act(H.OBSERVE), OBS, switch_on=True, act_mode=True)
check("REFUSED: an action with no answer accepted", code(r) == H.REFUSED and t.steps_used == 0, r)
t.stop("Stop all")
check("REFUSED: an answer after Stop all", not t.accept_answer(t.answer_tag(), 1))

# ---------- a batch of 3 starting at step 29 runs one action and stops at the limit
t = task(); t.steps_used = 29
rs = run(t, [act(H.OBSERVE)] * 3)
check("batch at step 29: the first runs", rs[0] is None, rs)
check("batch at step 29: the second hits the limit", code(rs[1]) == H.LIMIT, rs)
check("batch at step 29: the task is stopped, 30 steps", t.stopped and t.steps_used == 30)
check("batch at step 29: the third is refused too", rs[2] is not None)

# ---------- a batch stops at its first refusal
t = task(); rs = run(t, [act(H.OBSERVE), act("drag", {}), act(H.OBSERVE)])
check("a batch stops at its first refusal", rs[0] is None and code(rs[1]) == H.REFUSED and rs[2] is not None
      and t.steps_used == 1, rs)

# ---------- a Write task (old ActTask) asking for any Act kind is refused
for kind in sorted(GOOD):
    wt = ActTask()
    check(f"REFUSED: Write's ActTask asked for {kind}", wt.authorize(kind, True, check_window=False) is not None
          and wt.steps_used == 0)
check("ALLOWED: Write's ActTask still allows its own kinds",
      all(ActTask().authorize(k, True, check_window=False) is None for k in G.ALLOWED_KINDS))
t = task(); r = one(H.OBSERVE, t=t)
for k in sorted(G.ALLOWED_KINDS):
    t = task(); r = run(t, [Action(k, {})])[0]
    check(f"REFUSED: AgentTask asked for Write's kind {k!r}", code(r) == H.REFUSED and t.steps_used == 0, r)
t = task(); r = run(t, [Action("drag", {})])[0]
check("REFUSED: drag in Act mode", code(r) == H.REFUSED, r)
for k in ("finish", "ask_user"):
    t = task(); r = run(t, [Action(k, {"answer": "x"} if k == "finish" else {"question": "q", "replies": ["a"]})])[0]
    check(f"REFUSED: {k} is not an action to authorize", code(r) == H.REFUSED, r)
t = task(); r = run(t, [act(H.CLICK, {"element": 99})])[0]
check("REFUSED: a number not drawn in the last observation", code(r) == H.REFUSED, r)

# ---------- custom limits are honoured (a smaller task)
t = task(limits=Limits(2, 10.0, 1))
rs = run(t, [act(H.LAUNCH), act(H.LAUNCH)])
check("custom limits: the 2nd launch past 1 opened is refused", rs[0] is None and code(rs[1]) == H.LIMIT, rs)

# ================= H3b: per-kind rules =================
from pathlib import Path
SET = WindowRef(201, 2001, "xfce4-settings-manager", "Settings", 0)
PANEL = WindowRef(202, 2002, "xfce4-panel", "Panel", -1)
DESK = WindowRef(203, 2003, "xfdesktop", "Desktop", -1)
FM = WindowRef(204, 2004, "thunar", "Home", 0)
GH = WindowRef(205, 2005, "firefox", "Pull request #4 · GitHub", 0)
def el(n, win, role, name, source="a11y", box=None):
    return ElementRef(n, win.id, source, role, name, box or (n * 10, n * 10, 40, 20))
E = {
    "tab": el(1, FF, "page tab", "Next tab"), "row": el(3, FF, "list item", "Inbox"),
    "delrow": el(10, FF, "list item", "Delete"), "pw": el(11, FF, "password text", "Password"),
    "box": el(2, FF, "entry", "Search"), "term": el(4, TERM, "terminal", "Terminal"),
    "xedtext": el(12, XED, "text", "Document"), "unknown": el(13, FF, "", "Thing"),
    "screen": el(14, FF, "push button", "Next", source="screen"), "check": el(15, FF, "check box", "Remember"),
    "label": el(16, FF, "label", "Title"), "merge": el(17, GH, "push button", "Merge pull request"),
    "ghnext": el(18, GH, "link", "Files changed"), "button_box": el(19, FF, "push button", "Next"),
    "noname": el(20, FF, "push button", " "),
}
for i, w in enumerate((SET, PANEL, DESK, FM)):
    E[f"btn_{w.app_class}"] = el(30 + i, w, "push button", "Apply")
    E[f"box_{w.app_class}"] = el(40 + i, w, "entry", "Name")
WINS = (FF, XED, TERM, SET, PANEL, DESK, FM, GH)
def obs(active=101, focused="tab"):
    return Observation(0, 4, WINS, active, E.get(focused) if isinstance(focused, str) else focused,
                       tuple(E.values()))
O = obs()
def why(kind, args, o=None, **kw):
    a = Action(kind, args, label=kw.pop("label", ""), does=kw.pop("does", "goes on"), safe=kw.pop("safe", None))
    return G.action_refusal(a, o or O, **kw)
def refused(name, w): check("REFUSED: " + name, w is not None, w)
def allowed(name, w): check("ALLOWED: " + name, w is None, w)

# click (D8, words, R6)
refused('click on a "Delete" row', why(H.CLICK, {"element": 10}, label="Delete"))
refused('click on a "Delete" row, the model naming it harmlessly', why(H.CLICK, {"element": 10}, label="row"))
allowed('click on a "Next tab" tab', why(H.CLICK, {"element": 1}, label="Next tab"))
allowed("click on a plain list row", why(H.CLICK, {"element": 3}, label="Inbox", does="opens the inbox"))
allowed("click on a link", why(H.CLICK, {"element": 18}, label="Files changed"))
allowed("click on a push button", why(H.CLICK, {"element": 19}, label="Next"))
refused("click on a check box (not a D8 role)", why(H.CLICK, {"element": 15}))
refused("click on a label (not a D8 role)", why(H.CLICK, {"element": 16}))
refused("click on a button with no name", why(H.CLICK, {"element": 20}))
refused('click whose "does" hits a forbidden word', why(H.CLICK, {"element": 3}, does="deletes the inbox"))
refused("click on a never-press word in that app (GitHub Merge)", why(H.CLICK, {"element": 17}))
refused('click with safe=true but a forbidden name (R6)', why(H.CLICK, {"element": 10}, safe=True))
allowed('click with safe=false but a clean name and role (R6)', why(H.CLICK, {"element": 1}, safe=False))
allowed('click with no safe at all, clean (R6)', why(H.CLICK, {"element": 3}, safe=None))
# R2: look-only apps
for w in (SET, PANEL, DESK, FM):
    refused(f"click in {w.app_class} (R2)", why(H.CLICK, {"element": E[f"btn_{w.app_class}"].number}))
    refused(f"type in {w.app_class} (R2)", why(H.TYPE, {"element": E[f"box_{w.app_class}"].number, "text": "x"}))
xbtn = el(70, XED, "push button", "Find next"); ox = Observation(0, 4, WINS, 102, xbtn, (xbtn,))
allowed("click on a button in an editor (xed)", why(H.CLICK, {"element": 70}, ox))
zbtn = el(71, WindowRef(206, 2006, "Zenity", "Form", 0), "push button", "Next")
oz = Observation(0, 4, (WindowRef(206, 2006, "Zenity", "Form", 0),), 206, zbtn, (zbtn,))
allowed("click on Next in a zenity scratch window", why(H.CLICK, {"element": 71}, oz))
refused("click on OK in a zenity window (OK is on the word list)", why(H.CLICK, {"element": 71}, Observation(0, 4, oz.windows, 206, None, (el(71, oz.windows[0], "push button", "OK"),))))
check("ACT_APP_CLASSES has browsers, editors, terminals, zenity and none of the look-only apps",
      {"firefox", "google-chrome", "opera", "xed", "mousepad", "xfce4-terminal", "zenity"} <= G.ACT_APP_CLASSES
      and not ({"xfce4-settings-manager", "xfce4-panel", "xfdesktop", "thunar", "nautilus", "clicky", "python3"}
               & G.ACT_APP_CLASSES))
# R3: unknown role
refused("click where the role is empty (R3)", why(H.CLICK, {"element": 13}))
refused("type where the role is empty (R3)", why(H.TYPE, {"element": 13, "text": "x"}))
refused("click on a screen-numbered element (role not read, R3)", why(H.CLICK, {"element": 14}))
refused("type into a screen-numbered element (R3)", why(H.TYPE, {"element": 14, "text": "x"}))
refused("click on a raw point where nothing can be read (R3)", why(H.CLICK, {"point": H.Point(0, 500, 500)}))
spot_unknown = ElementRef(0, 101, "a11y", "", "x", (500, 500, 5, 5))
refused("click on a raw point whose role is unknown (R3)", why(H.CLICK, {"point": H.Point(0, 500, 500)}, at_point=spot_unknown))
spot_numbered = ElementRef(0, 101, "a11y", "page tab", "Next tab", E["tab"].box)
refused("click on a raw point where a number is drawn (D5)", why(H.CLICK, {"point": H.Point(0, 1, 1)}, at_point=spot_numbered))
spot_ok = ElementRef(0, 101, "a11y", "link", "About", (600, 600, 40, 10))
allowed("click on a raw point with a clean, readable link", why(H.CLICK, {"point": H.Point(0, 600, 600)}, at_point=spot_ok))
spot_del = ElementRef(0, 101, "a11y", "push button", "Delete", (600, 600, 40, 10))
refused('click on a raw point reading "Delete"', why(H.CLICK, {"point": H.Point(0, 600, 600)}, at_point=spot_del))
spot_fm = ElementRef(0, 204, "a11y", "push button", "Apply", (600, 600, 40, 10))
refused("click on a raw point in a file manager (R2)", why(H.CLICK, {"point": H.Point(0, 600, 600)}, at_point=spot_fm))
# type (D7, R4)
refused("type into a password box", why(H.TYPE, {"element": 11, "text": "secret"}))
refused("type into a push button (not editable)", why(H.TYPE, {"element": 19, "text": "x"}))
refused("type into a tab (not editable)", why(H.TYPE, {"element": 1, "text": "x"}))
allowed("type into a plain text box", why(H.TYPE, {"element": 2, "text": "weather tomorrow"}))
allowed("type one line into a terminal", why(H.TYPE, {"element": 4, "text": "ls -la"}))
allowed("type one line into an editor", why(H.TYPE, {"element": 12, "text": "Dear Sam, thanks."}))
allowed("type accented and emoji text", why(H.TYPE, {"element": 2, "text": "café 👍 naïve"}))
refused("terminal text with a line break", why(H.TYPE, {"element": 4, "text": "ls\nrm -rf x"}))
for name, br in (("\\n", "\n"), ("\\r", "\r"), ("\\r\\n", "\r\n"), ("\\v", "\v"), ("\\f", "\f"), ("U+0085", "\x85"),
                 ("U+2028", " "), ("U+2029", " "), ("\\x1e", "\x1e")):
    for box in (2, 4, 12):
        refused(f"a {name} line break in Act text, box {box} (R4)", why(H.TYPE, {"element": box, "text": f"a{br}b"}))
refused("a tab character in Act text", why(H.TYPE, {"element": 2, "text": "a\tb"}))
refused("an escape character in Act text", why(H.TYPE, {"element": 2, "text": "a\x1bb"}))
check("act_text_refusal: one plain line allowed", G.act_text_refusal("one line") is None)
check("act_text_refusal: empty refused", G.act_text_refusal("") is not None)
# close (D9)
refused("close of a window not opened by Clicky", why(H.CLOSE_WINDOW, {"window": 101}))
refused("close of a window not in the observation", why(H.CLOSE_WINDOW, {"window": 999}))
allowed("close of a window Clicky opened", why(H.CLOSE_WINDOW, {"window": 102}))
# shortcut (R11)
for name in H.SHORTCUT_NAMES:
    allowed(f"listed shortcut {name} in Firefox, focus on a tab", why(H.SHORTCUT, {"name": name}))
for name in ("close_tab", "reload", "enter", "ctrl+w", "back"):
    refused(f"shortcut not on the list: {name}", why(H.SHORTCUT, {"name": name}))
refused("listed shortcut with focus in a text box", why(H.SHORTCUT, {"name": "next_tab"}, obs(focused="box")))
refused("listed shortcut with focus in a password box", why(H.SHORTCUT, {"name": "address_bar"}, obs(focused="pw")))
refused("listed shortcut with focus unreadable", why(H.SHORTCUT, {"name": "next_tab"}, obs(focused=None)))
refused("listed shortcut in an editor (xed)", why(H.SHORTCUT, {"name": "next_tab"}, obs(active=102, focused="xedtext")))
refused("listed shortcut in a terminal", why(H.SHORTCUT, {"name": "next_tab"}, obs(active=103, focused="term")))
chrome = WindowRef(301, 3001, "Google-chrome", "Page", 0); ctab = el(50, chrome, "page tab", "Docs")
oc = Observation(0, 4, (chrome,), 301, ctab, (ctab,))
allowed("listed shortcut in Chrome (class case ignored)", why(H.SHORTCUT, {"name": "previous_tab"}, oc))
brave = WindowRef(302, 3002, "brave-browser", "Page", 0); btab = el(51, brave, "page tab", "Docs")
refused("listed shortcut in a browser off the R11 list (Brave)",
        why(H.SHORTCUT, {"name": "next_tab"}, Observation(0, 4, (brave,), 302, btab, (btab,))))
# Page keys (R12)
refused("Page_Down with focus in a terminal", G.page_keys_refusal(obs(active=103, focused="term")))
refused("Page_Down with focus unreadable", G.page_keys_refusal(obs(focused=None)))
refused("Page_Down with focus on a screen-numbered element", G.page_keys_refusal(obs(focused="screen")))
refused("Page_Down with focus in a text box", G.page_keys_refusal(obs(focused="box")))
refused("Page_Down with focus in an editor's text", G.page_keys_refusal(obs(active=102, focused="xedtext")))
for role in ("slider", "spin button", "list box", "combo box"):
    refused(f"Page_Down with focus in a {role}", G.page_keys_refusal(obs(focused=el(60, FF, role, "x"))))
refused("Page_Down with no active window", G.page_keys_refusal(obs(active=None)))
allowed("Page_Down with focus on a tab in Firefox", G.page_keys_refusal(obs()))
allowed("Page_Down with focus on a document in Firefox",
        G.page_keys_refusal(obs(focused=el(61, FF, "document web", "Page"))))
allowed("scroll itself (the rung is chosen later)", why(H.SCROLL, {"element": 3, "direction": "down"}))
# open_link (R1)
REQ = "please open https://example.org/notes/today. and read it"
allowed("open_link with an https URL copied from your request", why(H.OPEN_LINK, {"link": "https://example.org/notes/today"}, request=REQ))
allowed("open_link with a table link by URL", why(H.OPEN_LINK, {"link": "https://docs.new"}))
allowed("open_link with a table link by key", why(H.OPEN_LINK, {"link": "gmail_compose"}))
allowed("open_link with a URL in brackets in the request",
        why(H.OPEN_LINK, {"link": "https://a.example/x?y=1"}, request="see (https://a.example/x?y=1)"))
refused("open_link with a URL not in the table and not in your request", why(H.OPEN_LINK, {"link": "https://evil.example/"}, request=REQ))
refused("open_link with a URL only part of one in the request", why(H.OPEN_LINK, {"link": "https://example.org/notes"}, request=REQ))
refused("open_link with a longer URL than the request's", why(H.OPEN_LINK, {"link": "https://example.org/notes/today/x"}, request=REQ))
refused("open_link with an http URL from the request",
        why(H.OPEN_LINK, {"link": "http://example.org/"}, request="open http://example.org/"))
refused("open_link with a file: URL from the request", why(H.OPEN_LINK, {"link": "file:///etc/passwd"}, request="file:///etc/passwd"))
refused("open_link with javascript: from the request", why(H.OPEN_LINK, {"link": "javascript:alert(1)"}, request="javascript:alert(1)"))
refused("open_link with no request at all", why(H.OPEN_LINK, {"link": "https://example.org/"}))
refused("open_link with an https URL from page text, not the request",
        why(H.OPEN_LINK, {"link": "https://x.example/"}, Observation(0, 4, WINS, 101, None, (), page_text="https://x.example/"), request="open the link on the page"))
# run_template (D10, R18)
ROOT = Path(tempfile.mkdtemp(prefix="clicky-proj-"))
OUT = Path(tempfile.mkdtemp(prefix="clicky-out-"))
(ROOT / "escape").symlink_to(OUT)
def tpl(template, path, url=None, root=ROOT):
    a = {"template": template, "path": path}
    if url is not None: a["url"] = url
    return why(H.RUN_TEMPLATE, a, projects_root=root)
allowed("run_template mkdir with a good path (still waits for Run)", tpl("mkdir", "demo"))
allowed("run_template mkdir nested", tpl("mkdir", "a/b/c"))
allowed("run_template mkdir absolute path inside the root", tpl("mkdir", str(ROOT / "x")))
allowed("run_template git_clone with a good path and https URL", tpl("git_clone", "repo", "https://github.com/a/b.git"))
refused("run_template with a path outside the folder (absolute)", tpl("mkdir", "/etc/clicky"))
refused("run_template with a path elsewhere in home", tpl("mkdir", str(Path.home() / "Documents" / "x")))
refused("run_template with ..", tpl("mkdir", "../x"))
refused("run_template with .. inside", tpl("mkdir", "a/../../x"))
refused("run_template with .. that stays inside", tpl("mkdir", "a/../b"))
refused("run_template with the root itself", tpl("mkdir", "."))
refused("run_template with a symlink out of the root", tpl("mkdir", "escape/x"))
refused("run_template with an option-looking path", tpl("mkdir", "-p"))
refused("run_template with an option-looking part", tpl("mkdir", "a/--force"))
refused("run_template with ~", tpl("mkdir", "~/x"))
refused("run_template with a line break in the path", tpl("mkdir", "a\nb"))
refused("run_template git_clone with an http URL", tpl("git_clone", "repo", "http://github.com/a/b.git"))
refused("run_template git_clone with an ssh URL", tpl("git_clone", "repo", "git@github.com:a/b.git"))
refused("run_template git_clone with ext:: URL", tpl("git_clone", "repo", "ext::sh -c touch% /tmp/x"))
refused("run_template git_clone with no URL", tpl("git_clone", "repo"))
refused("run_template mkdir with a URL", tpl("mkdir", "repo", "https://github.com/a/b.git"))
refused("run_template with an unknown template", tpl("rm", "repo"))
refused("run_template with a relative root", tpl("mkdir", "x", root="Projects"))
check("default projects folder is ~/Projects", G.default_projects_root() == Path.home() / "Projects")
# drag
refused("drag", why("drag", {}))
refused("an unknown kind", why("press_enter", {}))
# through the task: a per-kind refusal is `refused`, counts no step and ends the batch
t = task(); rs = run(t, [act(H.CLICK, {"element": 10}, label="Delete"), act(H.OBSERVE)], obs=O)
check("task: a refused click is code refused, no step, batch ended",
      code(rs[0]) == H.REFUSED and rs[1] is not None and t.steps_used == 0, rs)
t = task(); rs = run(t, [act(H.CLICK, {"element": 1}, label="Next tab")], obs=O)
check("task: an allowed click counts one step", rs == [None] and t.steps_used == 1, rs)
t = task(); r = run(t, [act(H.OPEN_LINK, {"link": "https://example.org/notes/today"})], obs=O, request=REQ)[0]
check("task: open_link from your request allowed and counted as opened", r is None and t.opened == 1, r)
t = task(); r = run(t, [act(H.OPEN_LINK, {"link": "https://evil.example/"})], obs=O, request=REQ)[0]
check("task: open_link not in your request refused, nothing opened", code(r) == H.REFUSED and t.opened == 0, r)
t = task(); r = run(t, [act(H.RUN_TEMPLATE, {"template": "mkdir", "path": "../x"})], obs=O, projects_root=ROOT)[0]
check("task: run_template outside the folder refused", code(r) == H.REFUSED, r)
t = task(); r = run(t, [act(H.CLICK, {"point": H.Point(0, 600, 600)}, label="About")], obs=O, at_point=spot_ok)[0]
check("task: a raw point click with a readable spot allowed", r is None, r)
import shutil; shutil.rmtree(ROOT); shutil.rmtree(OUT)

# ================= H3c: away gate and end focus =================
AWAY_OK = (H.OBSERVE, H.LIST_WINDOWS, H.MOVE_WINDOW)
WAITS = (H.CLICK, H.TYPE, H.SHORTCUT, H.SCROLL, H.FOCUS_WINDOW, H.SWITCH_WORKSPACE, H.LAUNCH, H.OPEN_LINK,
         H.CLOSE_WINDOW, H.RUN_TEMPLATE)
check("every Act kind is either away-allowed, read_page or waits", set(AWAY_OK) | {H.READ_PAGE} | set(WAITS) == set(G.ACT_KINDS))
for kind in AWAY_OK:
    t = task(); r = one(kind, t=t, away=True)
    check(f"ALLOWED while away: {kind}", r is None and t.steps_used == 1, r)
t = task(); r = one(H.READ_PAGE, t=t, away=True, rung=G.RUNG_A11Y)
check("ALLOWED while away: read_page through accessibility", r is None and t.steps_used == 1, r)
for rung in ("scroll", "wheel", "page keys", ""):
    t = task(); r = one(H.READ_PAGE, t=t, away=True, rung=rung)
    check(f"WAITS while away: read_page by {rung or 'an unnamed rung'}", code(r) == H.WAITING_FOR_YOU and t.steps_used == 0, r)
for kind in WAITS:
    t = task(); r = one(kind, t=t, away=True)
    check(f"WAITS while away: {kind}", code(r) == H.WAITING_FOR_YOU and t.steps_used == 0 and t.opened == 0, r)
for rung in ("page keys", "wheel", G.RUNG_A11Y):
    t = task(); r = one(H.SCROLL, t=t, away=True, rung=rung)
    check(f"WAITS while away: scroll by {rung}", code(r) == H.WAITING_FOR_YOU, r)
for kind in WAITS:
    t = task(); r = one(kind, t=t, away=False)
    check(f"ALLOWED when back: {kind}", r is None, r)
check("away_refusal: not away is never waiting", all(G.away_refusal(k, False) is None for k in G.ACT_KINDS))
# the gate comes after Esc and the switch, and before the per-kind rules
t = task(); tag = t.answer_tag(); t.accept_answer(tag, 1); t.stop("Esc")
r = t.authorize(act(H.CLICK, tag=tag), OBS, switch_on=True, act_mode=True, away=True)
check("REFUSED (stopped, not waiting) after Esc while away", code(r) == H.STOPPED, r)
r = one(H.CLICK, switch_on=False, away=True)
check("REFUSED (switch off, not waiting) while away", code(r) == H.REFUSED, r)
# waiting drops the rest of the batch (R17): on return, a new answer is needed
t = task(); tag = t.answer_tag(); t.accept_answer(tag, 3)
rs = [t.authorize(act(k, tag=tag), OBS, switch_on=True, act_mode=True, away=a)
      for k, a in ((H.OBSERVE, True), (H.CLICK, True), (H.CLICK, False))]
check("a batch: observe runs while away, click waits", rs[0] is None and code(rs[1]) == H.WAITING_FOR_YOU, rs)
check("the waiting batch's next action is dropped on return (R17)", rs[2] is not None and t.steps_used == 1, rs)
r = run(t, [act(H.CLICK)])[0]
check("a fresh answer after return runs", r is None and t.steps_used == 2, r)
# end focus (D14)
def ftask():
    t = task(); t.note_window(FF); return t
t = ftask()
check("ALLOWED end focus: a window of the task, not away, not stopped", t.end_focus_refusal(101, OBS, away=False) is None)
t = task(); t.note_window(XED)
check("ALLOWED end focus: a window Clicky opened in the task", t.end_focus_refusal(102, OBS, away=False) is None)
t = ftask(); r = t.end_focus_refusal(103, OBS, away=False)
check("REFUSED end focus: a window that isn't the task's", code(r) == H.REFUSED, r)
t = ftask(); r = t.end_focus_refusal(999, OBS, away=False)
check("REFUSED end focus: an unknown window", code(r) == H.REFUSED, r)
t = ftask(); r = t.end_focus_refusal(None, OBS, away=False)
check("REFUSED end focus: no window", code(r) == H.REFUSED, r)
t = ftask(); r = t.end_focus_refusal(101, OBS, away=True)
check("REFUSED end focus: while away", code(r) == H.REFUSED, r)
t = ftask(); t.stop("Esc"); r = t.end_focus_refusal(101, OBS, away=False)
check("REFUSED end focus: after Esc", code(r) == H.STOPPED, r)
t = ftask(); t.stop("Stop all"); r = t.end_focus_refusal(101, OBS, away=False)
check("REFUSED end focus: after Stop all", code(r) == H.STOPPED, r)
t = ftask(); t.steps_used = 30; one(H.OBSERVE, t=t); r = t.end_focus_refusal(101, OBS, away=False)
check("REFUSED end focus: after the step limit stopped the task", code(r) == H.STOPPED, r)
gone = Observation(0, 4, (XED, TERM), 102, None, ())
t = ftask(); r = t.end_focus_refusal(101, gone, away=False)
check("REFUSED end focus: the task's window is gone", code(r) == H.WINDOW_CHANGED, r)
swapped = Observation(0, 4, (WindowRef(101, 9999, "firefox", "Page", 0),), 101, None, ())
t = ftask(); r = t.end_focus_refusal(101, swapped, away=False)
check("REFUSED end focus: same id, another process", code(r) == H.WINDOW_CHANGED, r)
other_app = Observation(0, 4, (WindowRef(101, 1001, "xterm", "Page", 0),), 101, None, ())
t = ftask(); r = t.end_focus_refusal(101, other_app, away=False)
check("REFUSED end focus: same id, another app", code(r) == H.WINDOW_CHANGED, r)
t = ftask(); r = task().end_focus_refusal(101, OBS, away=False)
check("REFUSED end focus: another task's window", code(r) == H.REFUSED, r)

print(f"\n{sum(PASS)}/{len(PASS)} passed")

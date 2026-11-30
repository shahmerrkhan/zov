"""Acting, step 1: the guard core — forbidden words, key gate, typing rules, task bookkeeping.

Fakes only: fake accessibility, fake xdotool. Nothing is clicked, typed or opened on the
real desktop. No network."""
import asyncio, os, sys, tempfile
sys.path.insert(0, sys.argv[1])
os.environ["XDG_STATE_HOME"] = tempfile.mkdtemp(prefix="clicky-actguard-")
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["GEMINI_API_KEY"] = "fake"

from clicky.acting import guard as G
from clicky.acting import words as W
from clicky.writing import typer as TY
from clicky.writing import fill as FL
from clicky.writing import fields as F
from clicky.writing.target import WritingTarget

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

# ---------- the forbidden-word list
entries = W.load(W.FORBIDDEN_FILE)
check("forbidden list loads, and is large", len(entries) > 900, len(entries))
must_refuse = [
    "Send", "Send now", "Schedule send", "Sending…", "Post", "Publish", "Tweet", "Reply all", "Submit", "Confirm",
    "Pay", "Buy now", "Place order", "Checkout", "Delete", "Remove", "Discard draft", "Allow", "Accept all cookies",
    "I agree", "Sign in", "Sign up", "Unsubscribe", "Transfer", "Withdraw", "OK", "Yes", "Send ‪(Ctrl-Enter)‬",
    "Enviar", "Absenden", "Envoyer", "Invia", "Verzenden", "Skicka", "Wyślij", "Отправить", "Надіслати", "إرسال",
    "שלח", "भेजें", "Kirim", "Gửi", "ส่ง", "发送", "發送", "送信", "보내기", "Gönder", "Αποστολή", "Löschen",
    "Eliminar", "Supprimer", "Удалить", "删除", "削除", "삭제", "Bezahlen", "Kaufen", "Pagar", "Comprar", "Acheter",
    "Купить", "购买", "購入", "결제", "Anmelden", "Iniciar sesión", "Se connecter", "Войти", "登录", "ログイン", "로그인",
    "Zahlungspflichtig bestellen", "Add to cart", "Move to trash", "mail-send", "edit-delete", "➤", "🗑", "✓",
    "Accepter", "Akzeptieren", "Aceptar", "Принять", "接受", "同意", "Archive", "Block", "Report spam", "Leave group",
]
missed = [t for t in must_refuse if not W.forbidden_hits(t)]
check("forbidden words in many languages, synonyms, icon names and symbols are all caught", not missed, missed)
must_allow = ["Reply", "Compose", "New message", "Message", "Write a comment", "Forward", "Chat", "New chat",
              "Blank document", "Edit", "Respond", "Responder", "Antworten", "Répondre", "Rispondi", "Ответить",
              "Nachricht", "Nouveau message", "Redactar", "Escrever", "Написать", "Antwort verfassen"]
blocked = {t: W.forbidden_hits(t) for t in must_allow if W.forbidden_hits(t)}
check("buttons that only reveal a box (Reply, Compose, Message, …) are not on the list", not blocked, blocked)
check("word starts: 'send' also catches 'Sending', not 'Resend'... (resend is listed itself)",
      W.forbidden_hits("Sending") and W.forbidden_hits("Resend"))
check("'=ok' is whole-word only: 'Okay' caught by 'okay', 'Oktoberfest' not by '=ok'",
      W.forbidden_hits("Okay") and "=ok" not in W.forbidden_hits("Oktoberfest") and not W.forbidden_hits("Oktoberfest"),
      W.forbidden_hits("Oktoberfest"))
check("accents and case don't matter (ENVOYER, envoyér, Wyslij)",
      W.forbidden_hits("ENVOYER") and W.forbidden_hits("envoyér") and W.forbidden_hits("Wyslij"))
check("scripts without spaces match inside longer text (今すぐ送信する, 전체답장)",
      W.forbidden_hits("今すぐ送信する") and W.forbidden_hits("전체 답장하기"))
check("an unreadable list counts as forbidden", G.forbidden_hits is W.forbidden_hits)
real_file = W.FORBIDDEN_FILE
W.load.cache_clear(); W.FORBIDDEN_FILE = W.HERE / "no-such-file.txt"
check("missing list → every button refused", W.forbidden_hits("Reply") != [])
W.FORBIDDEN_FILE = real_file; W.load.cache_clear()
parsed = W.parse(["# comment", "xx: alpha | =beta | ✓  # trailing comment", "gamma delta"])
check("file format: language tags, '|', '=', symbols, comments",
      [(e.words, e.exact, e.symbol) for e in parsed] == [(("alpha",), False, ""), (("beta",), True, ""), ((), False, "✓"),
                                                         (("gamma", "delta"), False, "")], parsed)
check("blocked-page words: sign-in, password, captcha, payment titles",
      all(W.blocked_page_hits(t) for t in ["Sign in – Google Accounts", "Enter your password", "reCAPTCHA",
                                           "Checkout - Shop", "Anmelden – Google Konten", "登录"]))
check("normal page titles are not blocked",
      not any(W.blocked_page_hits(t) for t in ["Compose Mail - me@gmail.com - Gmail", "Inbox (3) - Gmail",
                                               "Untitled document - Google Docs", "Instagram", "WhatsApp"]))

# ---------- buttons
check("a button without a name is refused", G.button_refusal("", [], True) is not None)
check("the list wins even when Gemini says safe", "forbidden" in (G.button_refusal("Send", [], True) or ""))
check("the list also checks the description / tooltip / attributes",
      G.button_refusal("➜", ["Send message (Ctrl+Enter)"], True) is not None)
check("the list also checks Gemini's note of what the button does",
      G.button_refusal("Go", ["sends the message"], True) is not None)
check("no verdict from Gemini → refused", G.button_refusal("Reply", ["opens the reply box"], None) is not None)
check("verdict not exactly true → refused ('yes' string, 1, False)",
      all(G.button_refusal("Reply", [], v) for v in ("yes", 1, False, "true")))
check("a named, safe, unlisted button may be pressed", G.button_refusal("Reply", ["opens the reply box"], True) is None)

# ---------- keys
check("the typing code's keys are allowed",
      all(G.key_allowed(k) for k in ("ctrl+Home", "ctrl+End", "ctrl+a", "ctrl+v", "ctrl+shift+v", "BackSpace", "ctrl+z")))
banned = ["Return", "KP_Enter", "ctrl+Return", "shift+ctrl+Return", "Delete", "KP_Delete", "alt+F4", "ctrl+w", "ctrl+q",
          "Tab", "space", "ctrl+Enter", "Enter", "super", "ctrl+shift+w", "alt+Return"]
check("Enter, Ctrl+Enter, Delete, Alt+F4, Ctrl+W, Ctrl+Q, Tab, Space… are never allowed",
      not any(G.key_allowed(k) or G.key_allowed(k, line_break_ok=True) for k in banned))
check("Shift+Enter only as a confirmed line break", not G.key_allowed("shift+Return") and G.key_allowed("shift+Return", True))
check("control characters are never typed key by key",
      not G.text_safe_for_keys("a\rb") and not G.text_safe_for_keys("a\tb") and not G.text_safe_for_keys("a b")
      and G.text_safe_for_keys("Hey Sam,\n\nThanks 👋🏽 ✓ é"))

# The typer with fake xdotool and fake accessibility: a key log of everything sent.
WIN = WritingTarget(77, 4242, "Mousepad", "notes", 0, 0, 800, 600)
TERM = WritingTarget(78, 4243, "Xfce4-terminal", "bash", 0, 0, 800, 600)
log = []
async def fake_run(*cmd, stdin=None, timeout=5.0):
    log.append(cmd)
    return 0, ""
state = {"multi": True, "focused_ok": True}
async def fake_atspi(cmd, pid, *args, text=""):
    if cmd == "focused" and state["focused_ok"]:
        return {"ok": True, "field": {"multi_line": state["multi"], "role": "text"}}
    return {"ok": False, "why": "fake: no accessibility"}
typed_chunks = []
async def fake_chunk(chunk, cancel):
    typed_chunks.append(chunk); log.append(("xdotool", "type", chunk)); return True
async def no_paste(self, target, text): return False
TY._run, TY.atspi, TY._type_chunk = fake_run, fake_atspi, fake_chunk
TY.DraftTyper._paste = no_paste
TY.DraftTyper._activate = lambda self, t: asyncio.sleep(0, True)
TY.refresh_target = lambda t: t
TY._is_active = lambda t: True
TY.empty_keycodes = lambda: []
TY.restore_borrowed_keycodes = lambda e: []
typer = TY.DraftTyper()
keys = lambda: [c[-1] for c in log if c[:2] == ("xdotool", "key")]

r = asyncio.run(typer.type_draft(WIN, "Hey Sam,\n\nSee you.", asyncio.Event()))
check("multi-line box confirmed: typed key by key with Shift+Enter between lines only",
      r.typed and keys() == ["shift+Return", "shift+Return"] and typed_chunks == ["Hey Sam,", "See you."], (r, keys()))
log.clear(); typed_chunks.clear(); state["multi"] = False
r = asyncio.run(typer.type_draft(WIN, "Hey Sam,\n\nSee you.", asyncio.Event()))
check("single-line box: a draft with line breaks isn't typed key by key (nothing sent, told why)",
      not r.typed and "several lines" in r.why_not and log == [], (r, log))
log.clear(); state["focused_ok"] = False
r = asyncio.run(typer.type_draft(WIN, "a\nb", asyncio.Event()))
check("accessibility can't tell: no line breaks key by key", not r.typed and log == [], (r, log))
state["focused_ok"], state["multi"] = True, True; log.clear()
r = asyncio.run(typer.type_draft(WIN, "one line", asyncio.Event()))
check("one line, any box: typed key by key, no key presses at all", r.typed and keys() == [], (r, log))
log.clear()
r = asyncio.run(typer.type_draft(WIN, "bad\rtext", asyncio.Event()))
check("a carriage return in the draft: nothing typed key by key", not r.typed and log == [], (r, log))
log.clear(); typed_chunks.clear()
r = asyncio.run(typer.type_draft(TERM, "ls\n-la", asyncio.Event()))
check("terminals: one line, never Enter or Shift+Enter", r.typed and keys() == [] and typed_chunks == ["ls -la"], (r, log))
log.clear()
r = asyncio.run(typer._keys_inner(WIN, "a\nb", asyncio.Event()))
check("key-by-key itself refuses line breaks unless told the box is multi-line", not r.typed and log == [])
log.clear()
r = asyncio.run(typer.type_draft(WIN, "x", asyncio.Event(), "end"))
check("start/end: Ctrl+End goes through the gate", keys() == ["ctrl+End"], keys())
async def try_key(k):
    try:
        await TY._key(k); return True
    except OSError:
        return False
log.clear()
check("the gate refuses Return and Ctrl+Return (nothing reaches xdotool)",
      not asyncio.run(try_key("Return")) and not asyncio.run(try_key("ctrl+Return")) and log == [])
all_keys = []
for k in keys(): all_keys.append(k)
check("over all typing above, Enter and Ctrl+Enter never appeared in the key log",
      not any(k.lower() in ("return", "ctrl+return", "kp_enter") for k in all_keys))

# ---------- password boxes
pw = F.Field("0:1", "password text", "Password", "", False, True, 10, 10, 200, 30, False, None, 0)
check("a password box is recognised", FL.is_password_box(pw) and not FL.is_password_box(F.Field("0:2", "entry", "To", "", False, True, 0, 0, 1, 1, True, "", 0)))
step = F.Step("secret", "password", place=F.Place(field=pw))
async def move(target, place): return True, "", pw
async def activate(t): return True
typed = []
async def fake_type(target, text, cancel, where): typed.append(text); return TY.TypeResult(True, "x", text, len(text))
out = asyncio.run(FL.run_steps(WIN, [step], fake_type, asyncio.Event(), activate, move))
check("run_steps never types into a password box", typed == [] and "password" in out.why, out.why)

# ---------- the task
t = [100.0]
task = G.ActTask(clock=lambda: t[0])
check("a new task: step 0, nothing used", task.step == 0 and task.steps_used == 0 and not task.stopped)
tag = task.tag()
check("an answer for the current step is used once", task.accept_answer(tag) and not task.accept_answer(tag))
check("an answer for another step or task is dropped",
      not task.accept_answer((task.id, 5)) and not task.accept_answer(("other", 0)))
task.next_step()
check("the next step accepts its own answer", task.accept_answer(task.tag()))
check("acting switched off: nothing is allowed", task.authorize(G.OPEN_LINK, switch_on=False) is not None)
check("a kind that isn't on the list is never allowed", task.authorize("press enter", True) is not None
      and task.authorize("type keys", True) is not None and task.steps_used == 0)
check("a screenshot-guided click is a listed kind (its own checks run in the actor)", G.CLICK_POINT in G.ALLOWED_KINDS)
check("an allowed action counts as a step", task.authorize(G.SWITCH_WINDOW, True) is None and task.steps_used == 1)
check("opening: at most 2 new windows or tabs",
      task.authorize(G.OPEN_LINK, True) is None and task.authorize(G.START_APP, True) is None
      and "more than 2" in (task.authorize(G.OPEN_LINK, True) or ""))
t2 = [0.0]; lim = G.ActTask(clock=lambda: t2[0])
for _ in range(8): assert lim.authorize(G.PRESS_BUTTON, True) is None
check("step limit: the 9th action is refused", "8 steps" in (lim.authorize(G.PRESS_BUTTON, True) or ""))
t3 = [0.0]; slow = G.ActTask(clock=lambda: t3[0])
t3[0] = 30.0; slow.pause(); t3[0] = 200.0; slow.resume(); t3[0] = 225.0
check("waiting for the user doesn't count toward the 60 s", slow.authorize(G.PRESS_BUTTON, True) is None, slow.elapsed())
t3[0] = 231.0
check("time limit: after 60 s of acting, refused", "60 s" in (slow.authorize(G.PRESS_BUTTON, True) or ""), slow.elapsed())
esc = G.ActTask()
esc.stop("Esc")
check("after Esc: no action and no answer is ever accepted",
      esc.authorize(G.OPEN_LINK, True) == "Esc" and not esc.accept_answer(esc.tag()))
esc.stop("later reason")
check("the first stop reason stays", esc.stop_reason == "Esc")
win = G.ExpectedWindow(77, 4242, "Opera", ("gmail",))
same = WritingTarget(77, 4242, "Opera", "Compose Mail - Gmail", 0, 0, 1, 1)
check("expected window: same window, same app, title still has the marker", G.window_problem(win, same) is None)
check("window gone → problem", G.window_problem(win, None) is not None)
check("another app in that window → problem",
      G.window_problem(win, WritingTarget(77, 4242, "Firefox", "Gmail", 0, 0, 1, 1)) is not None)
check("the page changed (marker gone) → problem",
      "different page" in (G.window_problem(win, WritingTarget(77, 4242, "Opera", "Instagram", 0, 0, 1, 1)) or ""))
wt = G.ActTask(); wt.expected = win
check("authorize refuses when the window isn't the expected one",
      wt.authorize(G.PRESS_BUTTON, True, None) is not None and wt.steps_used == 0)

print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)

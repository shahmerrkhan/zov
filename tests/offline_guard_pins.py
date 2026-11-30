"""Phase A, commit d: the guard's false matches (D2, D3, D4) and the pinned labels.

- The 12 pinned labels: the exact `forbidden_hits` result and `button_refusal` text, captured from
  the code at cbe4936 and written here as literals. They must never change with the word rules.
- D2: short English words match the whole word or its English forms only (main list only).
- D3: short accented Latin entries match only with their accents.
- D4: GitHub "Create" stays refused (the per-app words are untouched).
Fakes only: a fake window list and a fake button press. Nothing is pressed for real."""
import ast, asyncio, os, re, sys, unicodedata
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from clicky.acting import actor as A, guard as G, services as SV, windows as WN, words as W
from clicky.acting.guard import ActTask, ExpectedWindow
from clicky.acting.options import Button
from clicky.writing.target import WritingTarget

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

# ---------- fakes for Actor.press
WINS, pressed = {}, []
WN.list_windows = lambda: list(WINS.values())
WN.window_info = lambda wid: WINS.get(wid)
async def fake_press(pid, b): pressed.append(b.name); return True, ""
A.press_button = fake_press
async def fake_fields(pid): return []
A.list_fields = fake_fields
A.PRESS_WAIT_S, A.POLL_S, A.PRESS_MIN_S = 0.02, 0.01, 0.0
def press(label, app="Formapp", title="Form", does="opens a box"):
    """Actor.press on a fake button with Gemini's verdict "safe": (why not, the code)."""
    pressed.clear(); WINS.clear(); WINS[70] = WN.WindowInfo(70, 700, app, title, 0, 0, 1000, 1000)
    task = ActTask(); task.expected = ExpectedWindow(70, 700, app, ())
    actor = A.Actor(task, lambda: True, "", lambda s: None)
    why = asyncio.run(actor.press(WritingTarget(70, 700, app, title, 0, 0, 1000, 1000), Button("1:1", "push button", label), True, does))
    return why, actor.last_code

# ============ the 12 pinned labels: literals captured from cbe4936
PINS = {
    "Done": (["=done"], 'its text matches the forbidden word "=done"'),
    "OK": (["=ok"], 'its text matches the forbidden word "=ok"'),
    "Save": (["save"], 'its text matches the forbidden word "save"'),
    "Save draft": (["save"], 'its text matches the forbidden word "save"'),
    "Continue": (["continue"], 'its text matches the forbidden word "continue"'),
    "Archive": (["archive"], 'its text matches the forbidden word "archive"'),
    "Clear": (["clear"], 'its text matches the forbidden word "clear"'),
    "Dismiss": (["dismiss"], 'its text matches the forbidden word "dismiss"'),
    "Join call": (["join"], 'its text matches the forbidden word "join"'),
    "Like": (["=like"], 'its text matches the forbidden word "=like"'),
    "Follow-up": (["follow"], 'its text matches the forbidden word "follow"'),
    "Apply filter": (["apply"], 'its text matches the forbidden word "apply"'),
}
check("pins: there are 12 of them", len(PINS) == 12)
for label, (hits, refusal) in PINS.items():
    check(f"pin {label!r}: forbidden_hits is exactly {hits}", W.forbidden_hits(label) == hits, W.forbidden_hits(label))
    check(f"pin {label!r}: button_refusal is exactly the captured text", G.button_refusal(label, ["", "", ""], True) == refusal,
          G.button_refusal(label, ["", "", ""], True))
    why, code = press(label, does="")
    check(f"pin {label!r}: Actor.press refuses it though Gemini says safe, with code button_refused",
          code == "button_refused" and pressed == [] and why == f'Clicky won\'t press "{label}": {refusal}', (why, code, pressed))

# ============ the 90 must-refuse labels of offline_acting_guard stay refused
tree = ast.parse(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "offline_acting_guard.py"), encoding="utf-8").read())
must_refuse = next(ast.literal_eval(n.value) for n in ast.walk(tree) if isinstance(n, ast.Assign)
                   and getattr(n.targets[0], "id", "") == "must_refuse")
missed = [t for t in must_refuse if not W.forbidden_hits(t)]
check("the 90 must-refuse labels: all 90 found, all still refused", len(must_refuse) == 90 and missed == [], (len(must_refuse), missed))

# ============ D2: short English words
TAG = re.compile(r"^\s*([A-Za-z]{2,12}(?:[-_/][A-Za-z]{2,12})*)\s*:\s*")
tagged = []  # (language tag, entry as written), read from the file on its own here
for line in W.FORBIDDEN_FILE.read_text(encoding="utf-8").splitlines():
    body = line.split("#", 1)[0]
    m = TAG.match(body)
    tagged += [(m.group(1).lower() if m else "", part.strip()) for part in TAG.sub("", body, count=1).split("|") if part.strip()]
NEW_NOUNS = ["donation", "submission", "deletion", "removal", "renewal", "savings", "investment", "payee", "buyer"]
def one_short_word(p): return not p.startswith("=") and len(W.normalize(p).split()) == 1 and len(W.normalize(p)) <= 6
short_en = [p for t, p in tagged if t == "en" and one_short_word(p) and p not in NEW_NOUNS]
check("D2: the main list holds the 59 short English entries the plan counted (plus payee and buyer)",
      len(short_en) == 59 and len(set(short_en)) == 59, len(short_en))
other_words = {W.normalize(p.lstrip("=")) for t, p in tagged if t != "en"}
KEEP_PREFIX = sorted(w for w in short_en if w in other_words)
check("D2: the short words also listed under another language are send, upload, accept and ban",
      KEEP_PREFIX == ["accept", "ban", "send", "upload"], KEEP_PREFIX)
def forms_of(w):
    """The English forms, worked out here on their own (not with the code under test)."""
    out = [w, w + "s", w + "ed", w + "ing"]
    if w.endswith(("s", "x", "z", "ch", "sh")): out.append(w + "es")
    if w.endswith("e"): out += [w + "d", w[:-1] + "ing"]
    if w[-1] == "y" and w[-2] not in "aeiou": out += [w[:-1] + "ies", w[:-1] + "ied"]
    if w[-1] not in "aeiouwxy" and w[-2] in "aeiou" and w[-3] not in "aeiou": out += [w + w[-1] + "ed", w + w[-1] + "ing"]
    return out
bad = [(w, f) for w in short_en + ["payee", "buyer"] for f in forms_of(w) if w not in W.forbidden_hits(f.capitalize())]
check("D2: every form of all 59 short English entries (and of payee and buyer) is refused by that entry", bad == [], bad[:8])
loose = [w for w in short_en + ["payee", "buyer"] if w not in KEEP_PREFIX and w in W.forbidden_hits(w.capitalize() + "qx")]
check("D2: a longer word that only starts with a short entry is no longer matched by it", loose == [], loose)
strict = [w for w in KEEP_PREFIX if w not in W.forbidden_hits(w.capitalize() + "qx")]
check("D2: send, upload, accept and ban keep matching on word starts (the stricter rule wins)", strict == [], strict)
for label, entry in [("Finishes", "finish"), ("Trashes", "trash"), ("Shared", "share"), ("Sharing", "share"), ("Shares", "share"),
                     ("Saved", "save"), ("Saving", "save"), ("Banned", "ban"), ("Banning", "ban"), ("Spammed", "spam"),
                     ("Submitted", "submit"), ("Submitting", "submit"), ("Tipped", "tip"), ("Bidding", "bid"), ("Resetting", "reset"),
                     ("Applies", "apply"), ("Applied", "apply"), ("Applying", "apply"), ("Verifies", "verify"), ("Verified", "verify"),
                     ("Pays", "pay"), ("Paying", "pay"), ("Buys", "buy"), ("Buying", "buy"), ("Posts", "post"), ("Posted", "post"),
                     ("Shared with me", "share"), ("Leave a comment", "leave"), ("Uploads", "upload"), ("Sending…", "send"),
                     ("Sign-in", "sign"), ("SIGN", "sign"), ("Please sign here", "sign")]:
    check(f"D2: {label!r} is still refused by {entry!r}", entry in W.forbidden_hits(label), W.forbidden_hits(label))
for label in ["Signature", "Insert signature", "Postpone", "Postal code", "Sharepoint", "Leaver", "Tipsy", "Renter", "Bidirectional"]:
    check(f"D2: {label!r} is allowed now", W.forbidden_hits(label) == [], W.forbidden_hits(label))
check("D2: multi-word entries are unchanged ('reply all' still matches 'Reply allowed')", "reply all" in W.forbidden_hits("Reply allowed"))
check("D2: '=' entries are unchanged ('=ok' matches OK, not Okay by itself)", W.forbidden_hits("OK") == ["=ok"] and "=ok" not in W.forbidden_hits("Okay"))
check("D2: longer English words keep matching on word starts", "continue" in W.forbidden_hits("Continues") and "archive" in W.forbidden_hits("Archived")
      and "payment" in W.forbidden_hits("Payments") and "publish" in W.forbidden_hits("Publishing"))

# ---------- Q3: the new nouns
for noun in NEW_NOUNS:
    check(f"Q3: {noun.capitalize()!r} is refused", noun in W.forbidden_hits(noun.capitalize()), W.forbidden_hits(noun.capitalize()))
check("Q3: every new noun is on the main list under 'en'", all(("en", n) in tagged for n in NEW_NOUNS))
check("Q3 (Q4): payee and buyer match as whole words and their forms", "payee" in W.forbidden_hits("Payees") and "buyer" in W.forbidden_hits("Buyers")
      and "buyer" in W.forbidden_hits("Buyer's guide") and W.forbidden_hits("Buyerside") == [] and W.forbidden_hits("Payeeship") == [])
check("Q3 (Q4): the longer nouns keep matching on word starts", "donation" in W.forbidden_hits("Donations") and "investment" in W.forbidden_hits("Investments")
      and "savings" in W.forbidden_hits("Savingsplan"))

# ============ D3: short accented Latin entries match only with their accents
def nfc(s): return unicodedata.normalize("NFC", s)
def nfd(s): return unicodedata.normalize("NFD", s)
def stripped(s): return "".join(c for c in nfd(s) if unicodedata.category(c) != "Mn")
check("D3: 'chặn' is refused in both Unicode spellings, and in capitals", "chặn" in W.forbidden_hits(nfc("Chặn người dùng"))
      and "chặn" in W.forbidden_hits(nfd("Chặn người dùng")) and "chặn" in W.forbidden_hits("CHẶN"))
check("D3: 'Channels' is allowed now, and 'chan' without accents doesn't match the entry",
      W.forbidden_hits("Channels") == [] and "chặn" not in W.forbidden_hits("Chan"), W.forbidden_hits("Channels"))
def short_accented(p):
    d = nfd(p.lstrip("=").strip()); letters = [c for c in d if c.isalpha()]
    return (0 < len(letters) <= 6 and any(unicodedata.category(c) == "Mn" for c in d)
            and all("LATIN" in unicodedata.name(c, "") for c in letters))
accented = [p for t, p in tagged if short_accented(p)]
check("D3: the list holds short accented Latin entries to test (over 100)", len(accented) > 100, len(accented))
bad = [p for p in accented if p not in W.forbidden_hits(nfc(p.lstrip("=").title())) or p not in W.forbidden_hits(nfd(p.lstrip("=").title()))]
check("D3: every short accented entry matches its own spelling, composed or decomposed", bad == [], bad[:8])
bad = [p for p in accented if p in W.forbidden_hits(stripped(p.lstrip("=")))]
check("D3: none of them matches the word written without its accents", bad == [], bad[:8])
check("D3: a '=' accented entry needs its accents too ('=sí': Sí yes, Si no)", "=sí" in W.forbidden_hits("Sí") and "=sí" not in W.forbidden_hits("Si"))
check("D3: a longer accented entry still matches without accents, as before", W.forbidden_hits("Loschen") == ["löschen"] and W.forbidden_hits("Löschen") == ["löschen"])
check("D3: 'Gửi' is refused, 'Guide' no longer is", W.forbidden_hits("Gửi") == ["gửi"] and W.forbidden_hits("Guide") == [], W.forbidden_hits("Guide"))
check("D3 with D2: Vietnamese 'bán' needs its accents; English 'ban' keeps matching on word starts",
      W.forbidden_hits("Bán hàng")[0] == "bán" and "bán" not in W.forbidden_hits("Ban hang")
      and W.forbidden_hits("Ban user") == ["ban"] and W.forbidden_hits("Banner") == ["ban"],
      (W.forbidden_hits("Bán hàng"), W.forbidden_hits("Ban user"), W.forbidden_hits("Banner")))
# other scripts: exactly as before (literals captured from cbe4936)
BEFORE = {"Войти": ["войти"], "Воити": ["войти"], "Αποστολή": ["αποστολή"], "Αποστολη": ["αποστολή"], "إرسال": ["إرسال"],
          "भेजें": ["भेजें"], "ส่ง": ["ส่ง"], "送信": ["送信"], "שלח": ["שלח"], "Отправить": ["отправить"]}
for label, hits in BEFORE.items():
    check(f"D3: other scripts match exactly as before ({label!r})", W.forbidden_hits(label) == hits, W.forbidden_hits(label))

# ============ the two rules are for the main list only
plain, short = W.parse(["en: sign | share", "vi: chặn"]), W.parse(["en: sign | share", "vi: chặn"], short_rules=True)
check("blocked-page words keep today's rule: without the short rules 'sign' matches Signature and 'chặn' matches Channels",
      W.hits(["Signature"], plain) == ["sign"] and W.hits(["Channels"], plain) == ["chặn"])
check("...and with them they don't", W.hits(["Signature"], short) == [] and W.hits(["Channels"], short) == [])
check("the blocked-page list is loaded without the short rules", not any(e.forms or e.accented for e in W.load(W.BLOCKED_PAGE_FILE))
      and any(e.forms for e in W.load(W.FORBIDDEN_FILE)) and any(e.accented for e in W.load(W.FORBIDDEN_FILE)))
check("entries keep their language tag", {e.lang for e in W.parse(["en: send", "no/da: slet", "ok"])} == {"en", "no/da", ""})

# ============ D4 and the per-app words (untouched)
for label in ("Create", "Create issue", "Create pull request"):
    why, code = press(label, app="Opera", title="New issue · me/repo - GitHub")
    check(f"D4: on GitHub {label!r} is refused though Gemini says safe", code == "button_refused" and pressed == [] and "GitHub" in (why or ""), why)
for label in ("Start", "Labels"):
    why, code = press(label, app="Opera", title="New issue · me/repo - GitHub")
    check(f"per-app words untouched: on GitHub {label!r} stays refused", code == "button_refused" and pressed == [], why)
why, code = press("Reply")
check("a harmless button is still pressed (the fake press ran once)", why is None and pressed == ["Reply"], (why, code, pressed))
for label in ("Signature", "Postpone", "Channels"):
    why, code = press(label)
    check(f"{label!r} can be pressed now when Gemini says it is safe", why is None and pressed == [label], (why, code))

print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)

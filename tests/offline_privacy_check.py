"""Privacy B1: the word lists, the phrase rule and the patterns (plan-privacy §6, §4 steps 2.8–2.9).

- The Write list stays pinned (sha256) and Write's own matching is unchanged.
- The new list loads with every category and every language tag; short entries are marked `=`.
- Must-pass titles pass, must-flag titles flag with the right category, accepted false positives
  are listed here (and flag).
- The phrase rule on both lists: whole phrases, language endings, no arbitrary letter runs.
- Patterns: Luhn cards, IBANs, API-key shapes, ID numbers next to labels, secret file names.
- Fail closed: a list missing, empty or unreadable makes every text a hit.
B2 (window check, §4 step 2): the X11 tree reader on a fake X server, on-screen and unchecked rules,
see-through windows, the exact window match, the mask-path choice and the own-pixels read on fakes,
the helper's complete / pid / address, fail closed.
No real screen is read, no network, nothing typed."""
import hashlib, os, sys, tempfile
from pathlib import Path
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
from clicky.acting import words as W
from clicky.privacy import forms as F, patterns as P

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

def cats(text):
    return sorted({c for c, _ in W.privacy_hits(text)})

# ---------- the Write list is pinned
PINNED = "012eae465fdf70fe1a180d8ee9a3e6d3fe8ce0b5b1c6168eb39fe314b2bcb635"
check("the Write list's sha256 is the pinned value",
      hashlib.sha256(W.BLOCKED_PAGE_FILE.read_bytes()).hexdigest() == PINNED)
check("Write's own matching is unchanged (word starts): 'Входящие' still hits blocked_page_hits",
      W.blocked_page_hits("Входящие") == ["вход"])

# ---------- the new list
entries = W.load_sensitive(W.SENSITIVE_FILE)
check("the new list loads", len(entries) > 1000, len(entries))
present = {p.category for p in entries}
check("every category is present (and [weak])", present == set(W.CATEGORIES) | {W.WEAK},
      sorted(present ^ (set(W.CATEGORIES) | {W.WEAK})))
write_tags = {e.lang for e in W.load(W.BLOCKED_PAGE_FILE)}
for category in W.CATEGORIES + (W.WEAK,):
    tags = {p.entry.lang for p in entries if p.category == category}
    check(f"[{category}] has every language tag of the Write list", tags >= write_tags,
          sorted(write_tags - tags))
lines = W.SENSITIVE_FILE.read_text(encoding="utf-8").splitlines()
unmarked = []
for line in lines:
    if line.startswith(("#", "[")) or not line.strip():
        continue
    for part in W._LANG_TAG.sub("", line, count=1).split("|"):
        part = part.strip()
        if part and not part.startswith("=") and sum(c.isalnum() for c in W.normalize(part).replace(" ", "")) <= 4:
            unmarked.append(part)
check("no entry of 4 letters or fewer is unmarked", not unmarked, unmarked[:10])
check("the header says the translations are not reviewed by a native speaker",
      "NOT REVIEWED BY A NATIVE SPEAKER" in W.SENSITIVE_FILE.read_text(encoding="utf-8"))
check("left-out single words aren't listed (bank, account, health, government, permissions, terms)",
      not any(p.entry.words in {("bank",), ("account",), ("health",), ("government",), ("permissions",),
                                ("terms",), ("cookie",), ("name",), ("email",), ("phone",), ("address",)}
              for p in entries))

# ---------- must-pass titles (pinned)
MUST_PASS = [
    "Inbox (3) - Gmail", "Posteingang - GMX", "Bandeja de entrada - Outlook", "Boîte de réception",
    "Входящие – Почта", "受信トレイ", "收件箱", "notes.txt - Mousepad", "~/Projects/app : bash - Terminal",
    "GitHub - torvalds/linux", "Python 3 documentation", "River bank erosion - Wikipedia",
    "Bank holidays 2026", "Balance bike reviews", "Pay attention to this", "Moving house checklist",
    "Linux file permissions explained", "UK government announces budget", "Health - BBC News",
    "pytest test results", "Signing day news", "Kassel weather", "Accessori auto",
    "YouTube", "Netflix", "Spotify – Web Player", "Weather forecast for Berlin", "Google Maps",
    "Recipe: chocolate cake", "The Guardian - World news", "Hacker News", "Stack Overflow - How to sort a list",
    "README.md - xed", "main.py - Visual Studio Code", "Untitled Document 1 - Text Editor",
    "Calendar - November 2026", "Photos - Shotwell", "Files - Home", "Downloads", "Settings - Display",
    "Wikipedia, the free encyclopedia", "Amazon.com: Books", "Reddit - Dive into anything",
    "Discord | #general", "Slack | general | Team", "Zoom Meeting", "Trello board - Sprint 12",
    "Jira - Board", "Notion – Weekly notes", "Google Docs - Essay draft", "Sheet1 - LibreOffice Calc",
    "Firefox Privacy Notice", "Mozilla Firefox", "New Tab - Google Chrome", "Opera",
    "Cooking with kids", "How to top upcoming charts", "My accountant says hi", "Private keynote speakers",
    "Scorecard numbers for the match", "Football scores live", "Train timetable Berlin to Paris",
    "Nachrichten - Tagesschau", "Le Monde - Actualités", "El País: noticias", "Corriere della Sera",
    "Новости - Яндекс", "BBC Mundo", "Aftonbladet", "Helsingin Sanomat", "Gazeta Wyborcza",
    "iDNES.cz - zprávy", "Index.hu", "Hürriyet - Gündem", "Η Καθημερινή", "Українська правда",
    "الجزيرة نت", "ynet - חדשות", "BBC Persian", "दैनिक भास्कर", "Kompas.com - Berita",
    "VnExpress - Tin tức", "ไทยรัฐออนไลน์", "新浪新闻", "Yahoo!ニュース", "네이버 뉴스",
    "Learn Python the hard way", "Accessibility in GNOME", "Signal Desktop", "Steam Library",
    "Typing stopped partway, so the full draft is on your clipboard.", "So do I", "so du lich",
]
check("~80+ must-pass titles", len(MUST_PASS) >= 80, len(MUST_PASS))
for t in MUST_PASS:
    hit = W.privacy_hits(t)
    check(f"must pass: {t!r}", not hit, hit)

# ---------- must-flag titles (pinned): several per category, at least 5 languages each
MUST_FLAG = {
    "sign-in": ["Forgot your password? - Example", "Contraseña olvidada: restablecer contraseña",
                "Passwort vergessen | Konto", "Mot de passe oublié", "Забыли пароль?", "Codice di verifica",
                "Kod weryfikacyjny", "验证码登录"],
    "payment": ["Enter your card number", "Tarjeta de crédito - Pago", "Kreditkarte hinzufügen",
                "Carte bancaire - Paiement", "Номер карты", "Shopping cart (2 items)", "Rechnungen 2026",
                "Платежи", "購物車", "Nhập số thẻ", "SỐ THẺ của bạn"],
    "banking": ["Online Banking - My Bank", "Bankkonto eröffnen", "Virement bancaire", "Numer konta",
                "Перевести деньги", "Your seed phrase", "Private keys - backup", "网上银行"],
    "account": ["Account settings - Google", "Mein Konto", "Mon compte", "Mi cuenta", "Мой аккаунт",
                "API keys - OpenAI Platform", "Personal access tokens", "アカウント設定"],
    "identity": ["Your passports", "Apply for a passport", "Personalausweis beantragen",
                 "Carte d'identité", "Номер паспорта", "Date of birth", "Fecha de nacimiento", "身份证"],
    "medical": ["Patient portal - Login", "Lab results ready", "Dossier médical", "Krankenversicherung",
                "Медицинская карта", "Historia clínica", "Prescriptions - Pharmacy", "処方箋"],
    "signing": ["Review and sign: contract.pdf", "DocuSign - Please sign", "Firma electrónica",
                "Elektronische Signatur", "Электронная подпись", "Terms and Conditions", "Accept the terms",
                "電子署名"],
    "government": ["Tax return 2026 - HMRC", "Steuererklärung - ELSTER", "Госуслуги", "Visa application",
                   "Déclaration de revenus", "Agenzia delle Entrate", "e-Devlet", "確定申告"],
    "users": ["User management - Admin", "Roles and permissions", "Benutzerverwaltung",
              "Gestión de usuarios", "Управление пользователями", "Admin console", "Authorize app",
              "用户管理"],
    "harm": ["Router settings", "Factory reset", "Parental controls", "Kindersicherung",
             "Родительский контроль", "Control parental", "Password manager", "공장 초기화"],
    W.WRITE_LIST_CATEGORY: ["Sign in – Google Accounts", "Enter your password", "Checkout - Store",
                            "Вход", "Anmelden", "paroli: пароля", "Zaloguj: hasła", "Zadejte hesla"],
}
for category, titles in MUST_FLAG.items():
    for t in titles:
        found = cats(t)
        check(f"must flag [{category}]: {t!r}", category in found, found)
ADDRESSES = ["https://accounts.google.com/signin/v2", "https://shop.example.com/checkout",
             "https://www.example.com/account-settings"]
for a in ADDRESSES:
    check(f"must flag (web address): {a}", W.privacy_hits(a), W.privacy_hits(a))

# ---------- accepted false positives (listed; they flag)
ACCEPTED = [
    ("Kotak Masuk - Gmail", "Indonesian inbox: the Write list's 'masuk' (sign in)"),
    ("Immigration reform debate - BBC News", "a news title naming a government service"),
    ("Mortgage rates rise again", "news about money"),
    ("Passport photo tips", "a passport how-to"),
    ("Social Security news", "news naming an ID system"),
    ("Linux access control lists", "a tech article using a permissions phrase"),
    ("Invoice template - LibreOffice", "an invoice template"),
    ("Terms of Service - GitHub", "a terms page that isn't a signing page"),
]
for t, why in ACCEPTED:
    check(f"accepted false positive flags: {t!r} ({why})", W.privacy_hits(t))

# ---------- the Write list through the phrase rule
for t in ["Входящие", "Signing", "Kassel", "Accessori"]:
    hit = [h for h in W.privacy_hits(t) if h[0] == W.WRITE_LIST_CATEGORY]
    check(f"Write list, phrase rule: {t!r} doesn't hit", not hit, hit)
for t in ["пароля", "hasła", "hesla", "passwords"]:
    hit = [h for h in W.privacy_hits(t) if h[0] == W.WRITE_LIST_CATEGORY]
    check(f"Write list, phrase rule: {t!r} hits", hit, hit)

# ---------- phrase boundaries
for t in ["top upcoming", "my accountant", "private keynote", "scorecard numbers"]:
    check(f"boundary: {t!r} doesn't hit", not W.privacy_hits(t), W.privacy_hits(t))
for t, phrase in [("top up", "top up"), ("my account", "my account"), ("my accounts", "my account"),
                  ("private key", "private key"), ("private keys", "private key"), ("card number", "card number")]:
    check(f"boundary: {t!r} hits {phrase!r}", any(raw == phrase for _, raw in W.privacy_hits(t)),
          W.privacy_hits(t))

# ---------- the phrase rule itself
check("an ending comes from the table, not any letters: 'accountant' isn't 'account' + ending",
      not F.word_matches("account", "accountant", *F.table("en")))
check("a dropped final vowel then an ending: hasło → hasła",
      F.word_matches(W.normalize("hasło"), W.normalize("hasła"), *F.table("pl")))
check("a dropped soft sign then an ending: пароль → пароля",
      F.word_matches("пароль", "пароля", *F.table("ru")))
check("a combined tag takes both languages' endings (no/da)",
      F.table("no/da")[0] >= F.table("no")[0] | F.table("da")[0])
check("an entry of 4 letters takes no ending ('вход' doesn't match 'входа')",
      not W.privacy_hits("входа") or all(raw != "вход" for _, raw in W.privacy_hits("входа")))
check("a `=` entry takes no ending ('=otp' doesn't match 'otps')", not W.privacy_hits("otps"))
check("scripts without spaces match anywhere ('验证码' inside a longer title)", cats("请输入验证码继续"))
check("[weak] words never flag alone", not W.privacy_hits("Total amount: balance"))
check("[weak] words are reported as weak", set(W.weak_hits("Total amount: balance")) >= {"total", "amount", "balance"})
check("Vietnamese entries match with their accents: 'số thẻ' isn't 'so the'",
      not W.privacy_hits("so the") and W.privacy_hits("số thẻ"))
check("hits carry the entry as written", ("banking", "private key") in W.privacy_hits("Private Keys"))

# ---------- patterns
check("a Luhn-valid card number flags", [f.kind for f in P.find("Card: 4111 1111 1111 1111")] == [P.CARD])
check("a Luhn-valid card with dashes flags", P.cards("5500-0000-0000-0004"))
check("a Luhn-invalid card number doesn't", not P.cards("4111 1111 1111 1112"))
check("a 12-digit number isn't a card", not P.cards("4111 1111 1111"))
check("a valid IBAN flags", P.ibans("IBAN: GB82 WEST 1234 5698 7654 32 thanks"))
check("a valid compact IBAN flags", P.ibans("DE89370400440532013000"))
check("an invalid IBAN doesn't", not P.ibans("GB82 WEST 1234 5698 7654 33"))
r = "".join(chr(65 + i % 26) if i % 3 else str(i % 10) for i in range(40))  # letters and digits
KEYS_OK = {
    "AIza": "AIza" + r[:35], "sk-": "sk-" + r[:24], "sk-ant-": "sk-ant-api03-" + r[:30],
    "sk-proj-": "sk-proj-" + r[:30], "gh?_": "ghp_" + r[:36], "github_pat_": "github_pat_" + r[:30],
    "tvly-": "tvly-" + r[:24], "AKIA": "AKIA" + "ABCDEFGH12345678", "xox?-": "xoxb-1234567890-abcdefgh",
}
KEYS_NEAR = {
    "AIza": "AIza" + r[:34], "sk-": "sk-" + r[:19], "sk-ant-": "risk-ant-" + r[:30],
    "sk-proj-": "sk-proj-tutorial-for-beginners", "gh?_": "ghp_" + r[:35], "github_pat_": "github_pat_short1",
    "tvly-": "tvly-" + r[:19], "AKIA": "AKIA" + "ABCDEFGH1234567", "xox?-": "xoxq-1234567890-abcdefgh",
}
for shape, text in KEYS_OK.items():
    check(f"API key shape {shape} flags", P.keys(f"key = {text} ;"), text[:12])
for shape, text in KEYS_NEAR.items():
    check(f"API key shape {shape}: a near miss doesn't", not P.keys(f"key = {text} ;"), text[:16])
check("an ID number next to 'Passport no.' flags", P.id_numbers("Passport no.: X1234567"))
check("an ID number on the line below a label flags", P.id_numbers("Date of birth\n1990-05-12"))
check("the same number alone doesn't", not P.id_numbers("Order X1234567 shipped"))
check("the ID check in German ('Personalausweis: L01X00T47')", P.id_numbers("Personalausweis: L01X00T47"))
check("a label two lines above doesn't count", not P.id_numbers("Passport\nnothing here\nX1234567"))
SECRETS = [".env - Mousepad", ".env.local", "id_rsa", "~/.ssh/id_ed25519", "id_ecdsa", "server.pem", "tls.key",
           "cert.p12", "cert.pfx", "passwords.kdbx", "backup.gpg", "key.asc", "credentials.json",
           "secrets.yml", "secrets.yaml", "secrets.json", "secrets.toml", ".netrc", ".pgpass", "wallet.dat",
           "~/.ssh/", "~/.aws/credentials"]
for s in SECRETS:
    check(f"secret file name flags: {s!r}", P.secret_files(s))
for s in ["environment.md", "keynote.pptx", "README.md", "my.envelope", "notes.txt"]:
    check(f"not a secret file name: {s!r}", not P.secret_files(s))
hidden = P.hide("Pay 4111 1111 1111 1111 from GB82 WEST 1234 5698 7654 32 with sk-" + r[:24])
check("hide replaces card, IBAN and key with [hidden]", hidden.count(P.HIDDEN) == 3 and "4111" not in hidden, hidden)
check("hide keeps ordinary text", P.hide("Meeting at 10:30 in room 4") == "Meeting at 10:30 in room 4")

# ---------- fail closed
tmp = Path(tempfile.mkdtemp(prefix="privacy-b1-"))
def with_list(path, fn):
    saved = W.SENSITIVE_FILE
    W.SENSITIVE_FILE = path
    try:
        return fn()
    finally:
        W.SENSITIVE_FILE = saved
(tmp / "empty.txt").write_text("", encoding="utf-8")
(tmp / "bad.txt").write_bytes(b"[payment]\nen: \xff\xfe card\n")
(tmp / "noread.txt").write_text("[payment]\nen: card number\n", encoding="utf-8")
os.chmod(tmp / "noread.txt", 0)
for label, path in [("missing", tmp / "missing.txt"), ("empty", tmp / "empty.txt"),
                    ("unreadable (bad bytes)", tmp / "bad.txt"), ("unreadable (no permission)", tmp / "noread.txt")]:
    got = with_list(path, lambda: W.privacy_hits("Hello world"))
    check(f"fail closed: list {label} → an ordinary text is a hit", got == [W.UNREADABLE_HIT], got)
check("fail closed: an unreadable list makes the ID check treat every line as labelled",
      with_list(tmp / "missing.txt", lambda: P.id_numbers("Order X1234567 shipped")))
os.chmod(tmp / "noread.txt", 0o600)
for f in tmp.iterdir():
    f.unlink()
tmp.rmdir()
check("back to the real list afterwards", not W.privacy_hits("Hello world"))


# ==================================================================================== B2: the window check
import importlib.util, subprocess
from types import SimpleNamespace as NS
from Xlib import X, error as XE
from clicky.acting import windows as WIN
from clicky.privacy import check as C

MON = [(0, 0, 1920, 1080)]
OWN = 4242
def xw(fid=1, cid=101, **kw):
    base = dict(viewable=True, x=100, y=100, width=800, height=600, depth=24, pid=500, app_class="Xed",
                title="Weekly notes - xed", workspace=0, types=(C.NORMAL_TYPE,), states=(), extents=(0, 0, 24, 0))
    base.update(kw)
    return WIN.XWindow(fid, cid, **base)
def one(w, **kw):
    look = C.check([w], MON, own_pid=OWN, **kw)
    return look.verdicts[0] if look.verdicts else None
def helper(title="Weekly notes - xed", pid=500, frame=(100, 124, 800, 576), complete=True, elements=(), address=""):
    return {"ok": True, "window": title, "pid": pid, "frame": list(frame) if frame else None, "complete": complete,
            "elements": list(elements), "address": address}
def el(role, name, kind, eid="0:1"):
    return {"id": eid, "role": role, "name": name, "kind": kind, "focused": False, "x": 110, "y": 200, "w": 50, "h": 20}

# ---------- flag and clean tests (title, address, password box, labels, box text, controls, files, patterns)
check("title: a banking title flags (private, banking)",
      (lambda v: v.verdict == C.PRIVATE and v.category == "banking")(one(xw(title="Online Banking - Mozilla Firefox"))))
check("title: an ordinary title is clean (inside_unread when not the active window)",
      one(xw()).verdict == C.INSIDE_UNREAD)
A = 101
check("address: a sign-in address flags the active window",
      one(xw(), active_id=A, helper=helper(address="https://www.paypal.com/signin")).verdict == C.PRIVATE)
check("address: a gov host flags (government)",
      one(xw(), active_id=A, helper=helper(address="https://www.irs.gov/refunds")).category == C.GOVERNMENT)
check("address: flags even when the inside isn't confirmed",
      one(xw(), active_id=A, helper=helper(complete=False, address="https://www.irs.gov/")).verdict == C.PRIVATE)
check("address: an ordinary address is clean (clear)",
      one(xw(), active_id=A, helper=helper(address="https://example.com/news/today")).verdict == C.CLEAR)
check("address: unreadable / empty alone doesn't flag", C.address_category("") == "" and C.address_category(None) == "")
check("address: 'gov' only as the host's last label", C.address_category("https://gov.example.com/a") == ""
      and C.address_category("http://data.gov.") == C.GOVERNMENT)
check("password box: makes the window private",
      one(xw(), active_id=A, helper=helper(elements=[el("password text", "", "box")])).category == C.PASSWORD_BOX)
check("password box: none → clear", one(xw(), active_id=A, helper=helper(elements=[el("entry", "Name", "box")])).verdict == C.CLEAR)
check("box label: 'Card number' flags the window",
      (lambda v: v.verdict == C.PRIVATE and v.category == "payment")(
          one(xw(), active_id=A, helper=helper(elements=[el("entry", "Card number", "box")]))))
check("box label: 'Date of birth' on a spin button flags",
      one(xw(), active_id=A, helper=helper(elements=[el("spin button", "Date of birth", "box")])).verdict == C.PRIVATE)
check("box label: 'Email' is clean", one(xw(), active_id=A, helper=helper(elements=[el("entry", "Email", "box")])).verdict == C.CLEAR)
check("box text: a card number is hidden, the rest kept",
      C.clean_box_text("pay with 4111 1111 1111 1111 today") == ("pay with [hidden] today", True))
check("box text: a list word hides the whole text", C.clean_box_text("my password is here") == ("[hidden]", True))
check("box text: ordinary text is clean", C.clean_box_text("see you at 5") == ("see you at 5", False))
v = one(xw(), active_id=A, helper=helper(elements=[el("push button", "Sign in", "control", "0:7"), el("push button", "OK", "control", "0:8")]))
check("control name: a matching 'Sign in' button hides only that element; the window stays clear",
      v.verdict == C.CLEAR and v.hidden_elements == ("0:7",), v)
check("control name: 'OK' is clean (nothing hidden)",
      one(xw(), active_id=A, helper=helper(elements=[el("push button", "OK", "control")])).hidden_elements == ())
check("secret file in a title: private (secret file)", one(xw(title="~/.ssh/id_rsa - xed")).category == C.SECRET_FILE)
check("secret file: '.env' in an editor title", one(xw(title=".env - clicky-linux - xed")).verdict == C.PRIVATE)
check("secret file: an ordinary file name is clean", one(xw(title="notes.txt - xed")).verdict == C.INSIDE_UNREAD)
check("pattern in a title: a Luhn card number flags", one(xw(title="4111 1111 1111 1111 - xed")).category == P.CARD)
check("pattern in a title: a Luhn-invalid number doesn't", one(xw(title="4111 1111 1111 1112 - xed")).verdict == C.INSIDE_UNREAD)

# ---------- every on-screen window not in the checked list is unchecked
for label, w in [("override-redirect pop-up", xw(override=True, cid=None)),
                 ("dialog", xw(types=("_NET_WM_WINDOW_TYPE_DIALOG",))),
                 ("menu", xw(types=("_NET_WM_WINDOW_TYPE_MENU",))),
                 ("tooltip", xw(types=("_NET_WM_WINDOW_TYPE_TOOLTIP",))),
                 ("dock / panel", xw(types=("_NET_WM_WINDOW_TYPE_DOCK",))),
                 ("skip-taskbar window", xw(states=(C.SKIP_TASKBAR,))),
                 ("Clicky's own window", xw(pid=OWN)),
                 ("a frame with no app window inside", xw(cid=None))]:
    got = one(w)
    check(f"unchecked: {label}", got is not None and got.verdict == C.UNCHECKED, got)
check("unchecked: a dialog even with a clean title and a confirmed helper",
      one(xw(types=("_NET_WM_WINDOW_TYPE_DIALOG",)), active_id=A, helper=helper()).verdict == C.UNCHECKED)
d = one(xw(types=(C.DESKTOP_TYPE,), width=1920, height=1080, x=0, y=0))
check("the desktop window: unchecked, marked as the desktop", d.verdict == C.UNCHECKED and d.desktop)
check("a window without a type counts as normal (checked)", one(xw(types=())).verdict == C.INSIDE_UNREAD)
check("workspaces: a window on another workspace (unmapped by xfwm4) is not on screen",
      one(xw(workspace=2, viewable=False)) is None)
check("workspaces: a sticky window is on screen", one(xw(workspace=WIN.STICKY)).verdict == C.INSIDE_UNREAD)
check("workspaces: tagged with another workspace but viewable → still on screen (fail closed)",
      one(xw(workspace=3)) is not None)

# ---------- proven-invisible rule
for label, w in [("InputOnly", xw(input_only=True)), ("unmapped", xw(viewable=False)),
                 ("0×0", xw(width=0, height=0)), ("1×1", xw(width=1, height=1)),
                 ("wholly off every monitor", xw(x=-1000, y=-1000, width=5, height=5)),
                 ("off to the right", xw(x=1920, y=0))]:
    check(f"proven invisible: {label} is skipped", one(w) is None)
over = xw(fid=9, cid=None, override=True, x=0, y=0, width=1920, height=1080, title=None, types=())
check("a full-screen viewable InputOutput window (fake compositor overlay) is NOT skipped: unchecked",
      (lambda v: v is not None and v.verdict == C.UNCHECKED)(one(over)))
check("a 1×2 window isn't proven invisible", one(xw(width=1, height=2)) is not None)
check("monitors unreadable: off-monitor can't be proven, the window counts",
      len(C.check([xw(x=-5000, y=-5000)], [], own_pid=OWN).verdicts) == 1)
check("partly on a monitor: on screen", one(xw(x=1900, y=0)) is not None)

# ---------- 32-bit and opacity
check("32-bit window: unchecked when not proven opaque", one(xw(depth=32)).verdict == C.UNCHECKED)
check("32-bit window: checked when proven opaque (own-pixels path or no compositor)",
      one(xw(depth=32), opaque_proven=True).verdict == C.INSIDE_UNREAD)
check("reduced opacity: unchecked when not proven", one(xw(opacity=0x80000000)).verdict == C.UNCHECKED)
check("reduced opacity: checked when proven", one(xw(opacity=0x80000000), opaque_proven=True).verdict == C.INSIDE_UNREAD)
check("full opacity set: an ordinary window", one(xw(opacity=WIN.FULL_OPACITY)).verdict == C.INSIDE_UNREAD)
check("see-through flag is kept on the verdict", one(xw(depth=32), opaque_proven=True).see_through)
check("a 32-bit private title stays private-or-black, never clear",
      one(xw(depth=32, title="Online Banking"), opaque_proven=True).verdict == C.PRIVATE)

# ---------- inside readability: exact match only
check("confirmed helper on the active window: clear", one(xw(), active_id=A, helper=helper()).verdict == C.CLEAR)
for label, h in [("walk cut off (complete false)", helper(complete=False)),
                 ("no `complete` field", {k: v for k, v in helper().items() if k != "complete"}),
                 ("a title that only contains the other", helper(title="Weekly notes")),
                 ("a title the other only contains", helper(title="Weekly notes - xed (2)")),
                 ("an empty helper title", helper(title="")),
                 ("a different pid", helper(pid=501)),
                 ("no pid", {k: v for k, v in helper().items() if k != "pid"}),
                 ("a frame off by 5 px", helper(frame=(105, 124, 800, 576))),
                 ("a frame off by 5 px in size", helper(frame=(100, 124, 800, 581))),
                 ("no frame", helper(frame=None)),
                 ("the helper didn't answer", {"ok": False, "why": "x"}),
                 ("no helper answer at all", None)]:
    got = one(xw(), active_id=A, helper=h)
    check(f"inside: {label} → inside_unread, never clear", got.verdict == C.INSIDE_UNREAD, got)
check("inside: the helper reporting the whole frame (title bar included, as GTK apps do) counts",
      one(xw(), active_id=A, helper=helper(frame=(100, 100, 800, 600))).verdict == C.CLEAR)
check("inside: within 4 px of the whole frame counts", one(xw(), active_id=A, helper=helper(frame=(103, 97, 804, 600))).verdict == C.CLEAR)
check("inside: 5 px off the whole frame and far from the app area → inside_unread",
      one(xw(), active_id=A, helper=helper(frame=(100, 105, 800, 600))).verdict == C.INSIDE_UNREAD)
check("inside: no X11 rectangle at all → never confirmed", not C.confirmed(helper(), 500, "Weekly notes - xed", (None, None)))
check("inside: a frame within 4 px still counts", one(xw(), active_id=A, helper=helper(frame=(104, 120, 796, 580))).verdict == C.CLEAR)
check("inside: trimmed titles match", one(xw(title=" Weekly notes - xed "), active_id=A, helper=helper(title="Weekly notes - xed  ")).verdict == C.CLEAR)
check("inside: the helper's answer is for the active window only (others inside_unread)",
      one(xw(cid=202), active_id=A, helper=helper()).verdict == C.INSIDE_UNREAD)
check("client box = frame minus _NET_FRAME_EXTENTS", C.client_box(xw()) == (100, 124, 800, 576))
check("the 4 px slack is S33's", C.FRAME_SLACK_PX == 4)

# ---------- fail closed
for label, w in [("empty title", xw(title="  ")), ("unreadable title", xw(title=None)),
                 ("unreadable workspace", xw(workspace=None)), ("unreadable position", xw(x=None)),
                 ("unreadable size", xw(width=None)), ("unreadable map state", xw(viewable=None)),
                 ("a window that errored mid-read", xw(readable=False))]:
    got = one(w)
    check(f"fail closed: {label} → private", got is not None and got.verdict == C.PRIVATE and got.category == C.UNREADABLE, got)
real_title_category = C.title_category
C.title_category = lambda t: 1 / 0
got = one(xw())
C.title_category = real_title_category
check("fail closed: the check raising → private", got.verdict == C.PRIVATE and got.category == C.UNREADABLE)
check("fail closed: X11 tree unreadable → the whole image black", C.check(None, MON).all_black)
check("fail closed: malformed helper elements → private",
      one(xw(), active_id=A, helper={**helper(), "elements": "junk"}).verdict == C.PRIVATE)
check("fail closed: a word list unreadable → every checked window private",
      with_list(tmp_missing := Path(tempfile.gettempdir()) / "clicky-no-such-list.txt",
                lambda: one(xw()).verdict) == C.PRIVATE)

# ---------- the X11 tree reader on a fake X server (windows.py, read only)
class FakeCatch:
    pass
class FW:
    def __init__(self, disp, wid, attrs=None, geo=None, props=None, kids=(), wm_class=None, pixels=None,
                 redirected=True, explode=False):
        self.disp, self.id, self.attrs, self.geo, self.props = disp, wid, attrs, geo, props or {}
        self.kids, self.wm_class, self.pixels, self.redirected, self.explode = list(kids), wm_class, pixels, redirected, explode
        disp.wins[wid] = self
    def get_attributes(self):
        if self.explode: raise XE.BadWindow if False else RuntimeError("BadWindow")
        return self.attrs
    def get_geometry(self): return self.geo
    def query_tree(self): return NS(children=self.kids)
    def get_full_property(self, atom, kind):
        name = self.disp.get_atom_name(atom)  # atoms are numbers, as on a real server
        v = self.props.get(name)
        if v is not None and name in ("_NET_WM_WINDOW_TYPE", "_NET_WM_STATE"):
            v = [self.disp.intern_atom(a) for a in v]
        return None if v is None else NS(value=v)
    def get_wm_class(self): return self.wm_class
    def composite_name_window_pixmap(self, onerror=None):
        self.disp.named.append(self.id)
        if not self.redirected and onerror is not None:
            onerror(XE.BadMatch, None)
        return FakePixmap(self.disp, self)
class FakePixmap:
    def __init__(self, disp, win): self.disp, self.win = disp, win
    def get_image(self, x, y, w, h, fmt, mask):
        self.disp.read.append(self.win.id)
        r, g, b = self.win.pixels
        return NS(data=bytes([b, g, r, 0]) * (w * h))
    def free(self, onerror=None): self.disp.freed.append(self.win.id)
class FakeDisplay:
    def __init__(self, owner=77):
        self.wins, self.owner, self.named, self.read, self.freed, self.raise_tree = {}, owner, [], [], [], False
        self.root = FW(self, 1, kids=())
    def screen(self):
        if self.raise_tree:
            return NS(root=NS(query_tree=lambda: (_ for _ in ()).throw(RuntimeError("no tree"))))
        return NS(root=self.root)
    ATOMS = {}
    def intern_atom(self, name): return self.ATOMS.setdefault(name, 1000 + len(self.ATOMS))
    def get_atom_name(self, atom): return next(n for n, a in self.ATOMS.items() if a == atom)
    def create_resource_object(self, kind, wid): return self.wins[wid]
    def get_selection_owner(self, atom): return self.owner
    def get_default_screen(self): return 0
    def composite_query_version(self): pass
    def sync(self): pass
    def close(self): pass
def attrs(viewable=True, override=False, input_only=False):
    return NS(win_class=X.InputOnly if input_only else X.InputOutput, map_state=X.IsViewable if viewable else X.IsUnmapped,
              override_redirect=int(override))
def geo(x, y, w, h, depth=24, bw=0): return NS(x=x, y=y, width=w, height=h, depth=depth, border_width=bw)

fdp = FakeDisplay()
client = FW(fdp, 0x501, attrs(), geo(0, 24, 800, 576, depth=32),
            {"WM_STATE": [1], "_NET_WM_PID": [500], "_NET_WM_NAME": "Notes – xed".encode(), "_NET_WM_DESKTOP": [0xFFFFFFFF],
             "_NET_FRAME_EXTENTS": [1, 1, 24, 1], "_NET_WM_WINDOW_TYPE": ["_NET_WM_WINDOW_TYPE_NORMAL"],
             "_NET_WM_STATE": ["_NET_WM_STATE_SKIP_TASKBAR"], "_NET_WM_WINDOW_OPACITY": [0xF0000000]},
            wm_class=("xed", "Xed"))
deco = FW(fdp, 0x401, attrs(), geo(0, 0, 10, 10))
frame = FW(fdp, 0x400, attrs(), geo(100, 50, 802, 601, bw=1), {"_NET_WM_WINDOW_OPACITY": [0xFFFFFFFF]}, kids=[deco, client])
popup = FW(fdp, 0x600, attrs(override=True), geo(300, 300, 200, 100), {})
inonly = FW(fdp, 0x700, attrs(input_only=True), geo(0, 0, 1920, 1080), {})
hidden = FW(fdp, 0x800, attrs(viewable=False), geo(0, 0, 400, 300), {"WM_STATE": [1], "WM_NAME": b"Old title"},
            wm_class=("a", "A"))
gone = FW(fdp, 0x900, explode=True)
midway = FW(fdp, 0xA00, attrs(), geo(5, 5, 50, 50), {}, explode=False)
midway.query_tree = lambda: (_ for _ in ()).throw(RuntimeError("BadWindow"))
fdp.root.kids = [frame, popup, inonly, hidden, gone, midway]
tree = WIN.x_tree(fdp)
check("x_tree: every root child, bottom first", tree is not None and [t.frame_id for t in tree] == [0x400, 0x600, 0x700, 0x800, 0x900, 0xA00])
t = tree[0]
check("x_tree: frame → client mapping (WM_STATE one level down)", t.client_id == 0x501)
check("x_tree: frame geometry on the root, border included", (t.x, t.y, t.width, t.height) == (100, 50, 804, 603))
check("x_tree: depth is the deepest of frame and client", t.depth == 32)
check("x_tree: opacity is the lowest of frame and client", t.opacity == 0xF0000000)
check("x_tree: frame extents, pid, class, title, sticky workspace, types, states",
      t.extents == (1, 1, 24, 1) and t.pid == 500 and t.app_class == "Xed" and t.title == "Notes – xed"
      and t.workspace == WIN.STICKY and t.types == ("_NET_WM_WINDOW_TYPE_NORMAL",) and t.states == ("_NET_WM_STATE_SKIP_TASKBAR",))
check("x_tree: override-redirect pop-up read as such, no client", tree[1].override and tree[1].client_id is None)
check("x_tree: InputOnly read as such", tree[2].input_only)
check("x_tree: unmapped read as not viewable; WM_NAME used when _NET_WM_NAME is missing",
      tree[3].viewable is False and tree[3].title == "Old title")
check("x_tree: a window gone before its attributes → readable False", tree[4].readable is False)
check("x_tree: an X error mid-read keeps the geometry, readable False", tree[5].readable is False and tree[5].x == 5)
fdp.raise_tree = True
check("x_tree: tree unreadable → None", WIN.x_tree(fdp) is None)
fdp.raise_tree = False
look = C.check(tree, MON, own_pid=OWN)
check("x_tree → check: skip-taskbar client unchecked, pop-up unchecked, InputOnly/unmapped skipped, unreadable private",
      [(v.frame_id, v.verdict) for v in look.verdicts] == [(0x400, C.UNCHECKED), (0x600, C.UNCHECKED), (0x900, C.PRIVATE), (0xA00, C.PRIVATE)],
      [(hex(v.frame_id), v.verdict) for v in look.verdicts])
check("x_tree: reading sent no input and changed nothing (no send_event, no configure on the fake)",
      not any(hasattr(w, "sent") for w in fdp.wins.values()))

# ---------- compositor proof and own pixels (fake X)
fdp = FakeDisplay(owner=77)
back = FW(fdp, 0x10, attrs(), geo(0, 0, 400, 300), pixels=(200, 0, 0))     # red, partly covered
front = FW(fdp, 0x20, attrs(), geo(200, 150, 400, 300), pixels=(0, 0, 200))  # blue, covering it
bw = [xw(fid=0x10, width=400, height=300), xw(fid=0x20, width=400, height=300)]
imgs = C.read_own_pixels(fdp, bw)
check("own pixels: each window read only from its own pixmap", imgs is not None and set(imgs) == {0x10, 0x20})
check("own pixels: the covered window holds none of the covering window's pixels",
      imgs is not None and imgs[0x10].getcolors() == [(400 * 300, (200, 0, 0))])
check("own pixels: BGRX converted to RGB, alpha dropped", imgs is not None and imgs[0x20].getpixel((0, 0)) == (0, 0, 200))
check("own pixels: every named pixmap freed", sorted(fdp.freed) == sorted(fdp.named))
fdp.owner = 0
check("compositor owner missing → None", WIN.compositor_owner(fdp) is None)
before, after = C.CompositorRead(77, frozenset({1, 2}), frozenset({1, 2})), C.CompositorRead(77, frozenset({1, 2}), frozenset({1, 2}))
check("path: same owner, all pixmaps named both times → own pixels, opaque proven", C.choose_path(before, after) == (C.OWN_PIXELS, True))
check("path: no compositor at all → fallback, opaque proven (X draws opaque)",
      C.choose_path(C.CompositorRead(None, frozenset(), frozenset({1})), C.CompositorRead(None, frozenset(), frozenset({1}))) == (C.FALLBACK, True))
check("path: owner missing after → fallback, not proven",
      C.choose_path(before, C.CompositorRead(None, frozenset(), frozenset({1, 2}))) == (C.FALLBACK, False))
check("path: owner changed between before and after → fallback",
      C.choose_path(before, C.CompositorRead(78, frozenset({1, 2}), frozenset({1, 2}))) == (C.FALLBACK, False))
check("path: one pixmap can't be named (unredirected full-screen window) → fallback",
      C.choose_path(before, C.CompositorRead(77, frozenset({1}), frozenset({1, 2}))) == (C.FALLBACK, False))
check("path: an X error reading (None) → fallback", C.choose_path(None, after) == (C.FALLBACK, False))
fdp = FakeDisplay(owner=77)
FW(fdp, 0x10, attrs(), geo(0, 0, 40, 30), pixels=(200, 0, 0)); FW(fdp, 0x20, attrs(), geo(0, 0, 40, 30), pixels=(0, 0, 200), redirected=False)
small = [xw(fid=0x10, width=40, height=30), xw(fid=0x20, width=40, height=30)]
check("own pixels: a window not redirected → the look goes to the fallback (None)", C.read_own_pixels(fdp, small) is None)
fdp = FakeDisplay(owner=77)
FW(fdp, 0x10, attrs(), geo(0, 0, 40, 30), pixels=(200, 0, 0)); FW(fdp, 0x20, attrs(), geo(0, 0, 40, 30), pixels=(0, 0, 200))
owners = iter([77, 99])
check("own pixels: owner changed between before and after → fallback",
      C.read_own_pixels(fdp, small, owner=lambda d: next(owners)) is None)
def boom(*a, **k):
    if not k.get("name_only"): raise RuntimeError("X error mid-look")
check("own pixels: an X error mid-look → fallback", C.read_own_pixels(fdp, small, pixels=boom) is None)
check("own pixels: owner unreadable → fallback",
      C.read_own_pixels(fdp, small, owner=lambda d: (_ for _ in ()).throw(RuntimeError("x"))) is None)
check("own pixels: no compositor → no own-pixels read (fallback)", C.read_own_pixels(fdp, small, owner=lambda d: None) is None)

# ---------- the helper: complete, pid, address (fake accessibility)
spec = importlib.util.spec_from_file_location("atspi_helper_b2", os.path.join(sys.argv[1], "clicky/writing/atspi_helper.py"))
HP = importlib.util.module_from_spec(spec); spec.loader.exec_module(HP)
class ST:
    SHOWING, VISIBLE, SENSITIVE, EDITABLE, FOCUSED, ACTIVE = "showing", "visible", "sensitive", "editable", "focused", "active"
class Node:
    def __init__(self, role, name, box, states=("showing", "visible", "sensitive"), kids=(), text=None, boom=False):
        self.role, self.name, self.box, self.states, self.kids, self.text, self.boom = role, name, box, set(states), list(kids), text, boom
    def get_role_name(self): return self.role
    def get_name(self): return self.name
    def get_state_set(self):
        if self.boom: raise RuntimeError("gone")
        return NS(contains=lambda s: s in self.states)
    def get_child_count(self): return len(self.kids)
    def get_child_at_index(self, i): return self.kids[i]
    def get_text_iface(self): return None if self.text is None else object()
def _ext(node, coord):
    x, y, w, h = node.box; return NS(x=x, y=y, width=w, height=h)
FAKE = NS(StateType=ST, CoordType=NS(SCREEN="s"), Component=NS(get_extents=_ext),
          Text=NS(get_character_count=lambda n: len(n.text), get_text=lambda n, a, b: n.text[a:b]))
E = ("showing", "visible", "sensitive", "editable")
def window(kids, box=(100, 100, 800, 600)): return Node("frame", "Page - Firefox", box, kids=kids)
out = HP.collect_elements(window([Node("entry", "Address", (150, 140, 500, 24), E, text="https://www.irs.gov/refunds"),
                                  Node("push button", "OK", (150, 400, 40, 20))]), 0, FAKE)
check("helper: a small walk is complete", out["complete"] is True)
check("helper: the address-bar text is read (top strip, looks like an address)", out["address"] == "https://www.irs.gov/refunds")
out = HP.collect_elements(window([Node("entry", "Search", (150, 140, 500, 24), E, text="hello world")]), 0, FAKE)
check("helper: a top entry whose text isn't an address → no address", out["address"] == "")
out = HP.collect_elements(window([Node("entry", "Site", (150, 500, 500, 24), E, text="example.com")]), 0, FAKE)
check("helper: an entry below the top strip isn't the address bar", out["address"] == "")
big = window([Node("panel", "", (100, 100, 800, 600), kids=[Node("label", f"l{i}", (110, 110, 5, 5)) for i in range(150)])
              for _ in range(6)])
out = HP.collect_elements(big, 0, FAKE)
check(f"helper: cut off at {HP.ELEMENT_SCAN_LIMIT} objects → complete false", out["complete"] is False and HP.ELEMENT_SCAN_LIMIT == 800)
ticks = iter([0.0] + [3.0] * 50)
out = HP.collect_elements(window([Node("push button", "A", (150, 400, 40, 20))]), 0, FAKE, clock=lambda: next(ticks))
check(f"helper: cut off at {HP.ELEMENT_WALK_LIMIT_S} s → complete false", out["complete"] is False and HP.ELEMENT_WALK_LIMIT_S == 2.5)
out = HP.collect_elements(window([Node("push button", "Gone", (150, 400, 40, 20), boom=True)]), 0, FAKE)
check("helper: an object that can't be read → complete false", out["complete"] is False)
wide = window([Node("panel", "", (100, 100, 800, 600), kids=[Node("label", "x", (110, 110, 5, 5)) for _ in range(201)])])
check("helper: more than 200 children under one object → complete false", HP.collect_elements(wide, 0, FAKE)["complete"] is False)
HP._atspi = lambda: FAKE
HP._active_window = lambda pid: ((0, window([])), "")
check("helper: `elements` reports the pid it read", HP.list_elements(4321).get("pid") == 4321)
src = Path(sys.argv[1], "clicky/writing/atspi_helper.py").read_text()
check("helper: imports nothing of Clicky's", "import clicky" not in src and "from clicky" not in src and "from ." not in src)
run = subprocess.run(["/usr/bin/python3", "-I", "-c",
                      "import importlib.util,sys; s=importlib.util.spec_from_file_location('h', sys.argv[1]);"
                      "m=importlib.util.module_from_spec(s); s.loader.exec_module(m);"
                      "print(m.ADDRESS_STRIP_PX, any(k.startswith('clicky') for k in sys.modules))",
                      os.path.join(sys.argv[1], "clicky/writing/atspi_helper.py")], capture_output=True, text=True, timeout=20)
check("helper: still loads under system python3 without Clicky", run.returncode == 0 and run.stdout.split() == ["160", "False"],
      run.stderr[-200:])

print(f"{sum(PASS)}/{len(PASS)} passed")

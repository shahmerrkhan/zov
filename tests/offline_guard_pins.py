"""Phase A, commit d: the guard's false matches (D2, D3, D4) and the pinned labels.

- The 12 pinned labels: the exact `forbidden_hits` result, captured from
  the code at cbe4936 and written here as literals. They must never change with the word rules.
- D2: short English words match the whole word or its English forms only (main list only).
- D3: short accented Latin entries match only with their accents.
Words only: nothing is pressed."""
import ast, asyncio, os, re, sys, unicodedata
sys.path.insert(0, sys.argv[1])
os.environ["GEMINI_API_KEY"] = "fake"
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from clicky.acting import words as W

PASS = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))
    PASS.append(bool(cond))

# ============ the 12 pinned labels: literals captured from cbe4936
PINS = {
    "Done": ["=done"],
    "OK": ["=ok"],
    "Save": ["save"],
    "Save draft": ["save"],
    "Continue": ["continue"],
    "Archive": ["archive"],
    "Clear": ["clear"],
    "Dismiss": ["dismiss"],
    "Join call": ["join"],
    "Like": ["=like"],
    "Follow-up": ["follow"],
    "Apply filter": ["apply"],
}
check("pins: there are 12 of them", len(PINS) == 12)
for label, hits in PINS.items():
    check(f"pin {label!r}: forbidden_hits is exactly {hits}", W.forbidden_hits(label) == hits, W.forbidden_hits(label))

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

for label in ("Reply", "Signature", "Postpone", "Channels"):
    check(f"{label!r} isn't on the list", W.forbidden_hits(label) == [], W.forbidden_hits(label))

print(f"\n{sum(PASS)}/{len(PASS)} passed")
sys.exit(0 if all(PASS) else 1)

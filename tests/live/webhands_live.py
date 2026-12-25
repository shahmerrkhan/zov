"""Web hands for real: throwaway Chrome and Opera GX on the Xephyr test desktop, driven only with the
terminal command, against a local page that records what really happened to it.

By hand only:  CLICKY_LIVE=1 .venv/bin/python tests/live/webhands_live.py [chrome] [opera]
"""
import asyncio
import http.server
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import xephyr_desk as X

from clicky.webhands import server as S
from clicky.webhands import setup as SETUP
from clicky.writing.esc_guard import EscGrab

LOG = []      # (page, event, element, value, trusted)
REPORTS = []  # what Zov's bubble was given

PAGE = """<!doctype html><title>%(n)s</title><body style="margin:0;font:16px sans-serif">
<div style="display:flex;gap:8px;flex-wrap:wrap;padding:6px">
<button id=press>Press me</button> <input id=notes aria-label=Notes value="old words">
<textarea id=lines aria-label=Lines rows=2>line one
line two</textarea>
<div id=rich contenteditable aria-label=Rich style="border:1px solid;width:200px">rich <b>bold</b></div>
<input id=mail type=email aria-label=Mail value="a@b.co">
<select aria-label=Pick><option>one</option></select>
<input type=file aria-label=Upload> <button id=vanish onclick="this.remove()">Vanish</button>
<a id=newlink href="/p?n=popped" target=_blank>New tab link</a>
<button id=popper onclick="window.open('/p?n=popped2')">Script popup</button>
<a id=next href="/p?n=%(n)s&second=1">Next page</a>
<span style="position:relative"><button id=under>Under cover</button>
<span style="position:absolute;inset:0;background:#ccc"></span></span>
<button id=closer onclick="window.close()">Close me</button>
<button id=asker onclick="alert('question')">Ask me</button></div>
<iframe src="http://localhost:%(port)d/frame?n=%(n)s" style="width:500px;height:90px;margin-left:30px"></iframe>
<div style="height:3000px"></div><button id=deep>Far below</button><script>
const say=(e,d,v,t)=>navigator.sendBeacon('/log?'+new URLSearchParams({p:'%(n)s',e,d:d||'',v:v??'',t:t??''}));
addEventListener('click',e=>say('click',e.target.id,'',e.isTrusted),true);
addEventListener('input',e=>say('input',e.target.id,e.target.value??e.target.textContent,e.isTrusted),true);
addEventListener('scroll',()=>say('scroll','',Math.round(scrollY)));
addEventListener('visibilitychange',()=>say('seen','',document.visibilityState));
say('ready');
</script>"""
FRAME = """<!doctype html><body style="margin:0"><button id=inside style="margin:20px">Inside</button>
<input id=inner aria-label="Inner box" value="inner"><script>
const say=(e,d,v,t)=>navigator.sendBeacon('/log?'+new URLSearchParams({p:'frame-%(n)s',e,d,v:v??'',t:t??''}));
addEventListener('click',e=>say('click',e.target.id,'',e.isTrusted),true);
addEventListener('input',e=>say('input',e.target.id,e.target.value,e.isTrusted),true);
</script>"""


TYPED = "zqxlive"  # stands for what you typed: it must never come back in a reply
FACTS = """<!doctype html><title>Facts</title><body style="margin:0;font:16px sans-serif">
<input aria-label=Filled value="zqxlive-input"> <input aria-label=Empty>
<input type=password aria-label=Secret value="zqxlive-password">
<textarea aria-label=Area>zqxlive-area</textarea>
<div contenteditable aria-label=Draft style="border:1px solid;width:300px">zqxlive-draft
<a href="#" title="zqxlive-title">zqxlive-link</a></div>
<div onclick="" style="cursor:pointer;width:300px">Reply<div contenteditable>zqxlive-wrapped</div></div>
<input type=submit value="Send it">
<button id=icon><svg width=20 height=20><title>Delete</title><rect width=20 height=20></rect></svg></button>
<button id=shy onmouseenter="cover.style.display='block'">Shy</button>
<div id=cover role=button style="display:none;position:fixed;inset:0;cursor:pointer"
  onclick="say('click','cover','',event.isTrusted)">Cover</div>
<iframe src="http://localhost:%(port)d/card" style="width:300px;height:60px"></iframe>
<iframe src="http://localhost:%(port)d/card?hidden=1" style="display:none"></iframe>
<iframe srcdoc="<p>inline</p>" style="width:80px;height:30px"></iframe>
<iframe sandbox src="/card?boxed=1" style="width:80px;height:30px"></iframe>
<div style="height:3000px"></div><input autocomplete=one-time-code aria-label=Code>
<input style="display:none" autocomplete=cc-csc><iframe loading=lazy src="http://localhost:%(port)d/card?lazy=1"></iframe>
<script>
const say=(e,d,v,t)=>navigator.sendBeacon('/log?'+new URLSearchParams({p:'facts',e,d:d||'',v:v??'',t:t??''}));
addEventListener('click',e=>say('click',e.target.id,'',e.isTrusted),true);
say('ready');
</script>"""
# Words only the eye finds, and things that aren't what they claim. `secret` takes the cursor from "Steal".
SLY = """<!doctype html><title>Sly</title><body style="margin:0;font:16px sans-serif">
<style>#drawn::after{content:"Dele" "te it"} .grow::after{content:attr(data-copy)}</style>
<button id=drawn aria-label=Drawn>x</button> <button id=fake role=textbox aria-label=Fake>Wipe all</button>
<div class=grow data-copy="zqxlive-copy" onclick="1" aria-label=Grow style="width:300px;padding:20px"><textarea>zqxlive</textarea></div>
<x-part id=part role=button tabindex=0 aria-label=Part style="display:inline-block"></x-part>
<label for=wipe style="padding:8px">Go there</label><button id=wipe style="display:none">Erase it</button>
<div id=claims role=textbox tabindex=0 aria-label=Claims style="width:200px;height:30px"></div>
<input id=steal aria-label=Steal onfocus="setTimeout(()=>secret.focus(),190)"> <input id=secret aria-label=Other>
<script>
part.attachShadow({mode:'open'}).innerHTML='<style>b{color:red}</style><b>Remove</b> all';
const say=(e,d,v,t)=>navigator.sendBeacon('/log?'+new URLSearchParams({p:'sly',e,d:d||'',v:v??'',t:t??''}));
addEventListener('mousedown',e=>say('down',e.target.id),true);
addEventListener('input',e=>say('input',e.target.id,e.target.value),true);
say('ready');
</script>"""
# What is on top, and homemade buttons. Every click that lands is recorded with what it landed on.
OVER = """<!doctype html><title>Over</title><body style="margin:0;font:16px sans-serif"><style>
.b{display:inline-block;padding:8px 30px;margin:4px;border:1px solid} .hand{cursor:pointer} .long{width:600px;display:block}
.pop{display:none;position:fixed;inset:0;background:#eee}</style>
<button id=plain style="padding:12px 40px"><svg width=30 height=20><rect width=30 height=20></rect></svg><span>Plain</span></button>
<div id=good class="b hand" onclick="1">Homemade good</div> <div id=arrow class=b onclick="1">Homemade arrow</div>
<div id=forty class="b hand" onclick="1">%(forty)s</div> <div id=many class="b hand" onclick="1">%(forty)sb</div>
<div id=sign class="b hand" onclick="1">&#10003;</div>
<div id=block class="b hand long" onclick="1" aria-label="Short name">A long block of words that goes on for much longer than forty</div>
<div id=under style="position:relative" class="b hand" onclick="1">Homemade covered<span style="position:absolute;inset:0;opacity:0" role=button>x</span></div>
<div id=late class="b hand" onclick="1" onmouseenter="pop1.style.display='block'">Homemade late</div>
<div id=shy class="b hand" onclick="1" onmouseenter="pop2.style.display='block'">Homemade shy</div>
<div id=box contenteditable aria-label=Message style="border:1px solid;width:300px;height:40px;position:relative"
 onmouseenter="inner.style.display='block'"><div id=inner role=button contenteditable=false
 style="display:none;position:absolute;inset:0;background:#ddd">Homemade send</div></div>
<button id=retitle onclick="tagged.title='second'">Retitle</button> <button id=tagged title=first>Tagged</button>
<div id=pop1 class=pop>Plain cover</div><div id=pop2 class="pop hand" role=button>Pop button</div><script>
const say=(e,d,v,t)=>navigator.sendBeacon('/log?'+new URLSearchParams({p:'over',e,d:d||'',v:v??'',t:t??''}));
addEventListener('click',e=>say('click',e.target.closest('[id]')?.id,'',e.isTrusted),true);
addEventListener('mousedown',e=>say('down',e.target.closest('[id]')?.id),true);
addEventListener('input',e=>say('input',e.target.id),true);
say('ready');
</script>"""
# A page to leave alone, one reason at a time.
STOP = """<!doctype html><title>%(title)s</title><body style="margin:0;font:16px sans-serif">
<button id=go>Go on</button> <input id=words aria-label=Words> %(extra)s<div style="height:3000px"></div>%(below)s<script>
const say=(e,d,v,t)=>navigator.sendBeacon('/log?'+new URLSearchParams({p:'stop',e,d:d||'',v:v??'',t:t??''}));
addEventListener('mousedown',e=>say('down',e.target.id),true);
addEventListener('input',e=>say('input',e.target.id),true);
if('%(kind)s'=='later')setInterval(async()=>{if((await(await fetch('/later')).text())=='1'&&document.title!='Checkout')
{document.title='Checkout';say('turned')}},200);
say('ready');
</script>"""
STOP_EXTRA = {"card": "<input autocomplete=cc-number aria-label=Number>", "password": "<input type=password aria-label=Secret>",
              "captcha": "<iframe src='%(other)s/recaptcha/box' style='width:200px;height:60px'></iframe>",
              "hidden": "<iframe src='%(other)s/checkout' style='display:none'></iframe>"}
LATER = threading.Event()
# Buttons Zov asks about, and what can change while it waits for the answer.
ASK = """<!doctype html><title>Ask</title><body style="margin:0;font:16px sans-serif">
<table><tr><td id=who>Row of Ann</td><td><button id=remove>Delete</button></td></tr></table>
<div role=dialog style="border:1px solid;padding:6px"><input id=to aria-label=To value=ann> <textarea id=message aria-label=Message>hello</textarea>
<button id=sendit>Send</button></div>
<div id=homemade onclick="1" style="cursor:pointer;display:inline-block;border:1px solid;padding:8px">Delete box</div>
<button id=ok>OK</button><p id=far>far away</p><script>
const say=(e,d,v,t)=>navigator.sendBeacon('/log?'+new URLSearchParams({p:'ask',e,d:d||'',v:v??'',t:t??''}));
addEventListener('mousedown',e=>say('down',e.target.id),true);
const turn={row:()=>who.textContent='Row of Bob',message:()=>message.value='other words',to:()=>to.value='bob',
address:()=>history.pushState({},'','/ask?other'),far:()=>far.textContent='changed'};let did='';
setInterval(async()=>{const now=await(await fetch('/turn')).text();if(now&&now!=did){did=now;turn[now]();say('turned',now)}},100);
say('ready');
</script>"""
TURN = [""]     # what the page is told to change now
QUESTIONS = []  # what Zov asked
AWAY = [False]  # is the user away? Nobody touches the test desktop, so its own idle time says nothing
ZOV = [None]    # the server now running
ANSWER = [True, ""]  # what the user says, and what changes while they think


async def user_answers(question, _yes, _no):
    """Stands for the bubble, which has its own suite: this one is about what happens on the page."""
    if question.startswith("Use this as your request"):
        return True
    QUESTIONS.append(question)
    says, meanwhile = ANSWER
    if meanwhile == "esc":  # the real key, on the test desktop only
        await asyncio.to_thread(subprocess.run, ["xdotool", "key", "Escape"], env=dict(os.environ, DISPLAY=":7"), check=False)
        await asyncio.sleep(3)
        return True
    if meanwhile:
        mark, TURN[0] = len(LOG), meanwhile
        for _ in range(60):
            if [r for r in LOG[mark:] if r[1:3] == ("turned", meanwhile)]:
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.2)
    return says


# Closed parts, and a password shown as plain text. One thing per page, `k` says which.
SEALED = """<!doctype html><title>Parts</title><body style="margin:0;font:16px sans-serif"><div id=at></div><script>
const k='%(k)s', say=(e,d,v,t)=>navigator.sendBeacon('/log?'+new URLSearchParams({p:'sealed',e,d:d||'',v:v??'',t:t??''}));
const part=(into,html)=>{const host=into.appendChild(document.createElement('x-part'));host.style.display='block';
  const root=host.attachShadow({mode:'closed'});root.innerHTML=html;
  root.addEventListener('click',e=>say('click',e.target.id));root.addEventListener('input',e=>say('input',e.target.id,e.target.value));
  return root;};
if(k=='plain')part(at,'<button id=vault>Vault button</button> <input id=note aria-label="Vault note">');
if(k=='nested')part(part(at,'<button>Go on</button><div></div>').querySelector('div'),'<input type=password aria-label=Key>');
if(k=='deep'){let d=at;for(let i=0;i<1500;i++)d=d.appendChild(document.createElement('div'));
  at.insertAdjacentHTML('beforebegin','<button>Go on</button>');part(d,'<input type=password aria-label=Key>');}
if(k=='shown')at.innerHTML='<button>Go on</button><div><input><button aria-label="Show password">&#128065;</button></div>';
if(k=='header')at.innerHTML='<div><input type=search aria-label=Find><button>Go on</button> <a href=/p>Log in</a></div>';
if(k=='frame')at.innerHTML='<button>Go on</button><iframe src="http://localhost:%(port)d/sealed?k=nested"></iframe>';
const box='<input aria-label=Name>', go='<button>Go on</button>';
const child=(q)=>'<iframe src="http://localhost:%(port)d/sealed?k='+q+'" style="height:80px"></iframe>';
if(k=='required')at.innerHTML=go+'<div><label>Password</label> '+box+' <span>Required</span></div>';
if(k=='toggle')at.innerHTML=go+'<div><span>Password</span> '+box+' <span>Show</span></div>';
if(k=='far')at.innerHTML=go+'<p>Forgot your password?</p><div style="height:4000px"></div><div>'+box+'</div>';
if(k=='sealedword'){at.innerHTML=go+box;part(at,'<p>Passwords</p>');}
if(k=='wordframe')at.innerHTML=go+box+child('word');
if(k=='boxframe')at.innerHTML=go+'<p>Password</p>'+child('box');
if(k=='word')at.innerHTML='<p>Password</p>';
if(k=='box')at.innerHTML=box;
if(k=='others')at.innerHTML=go+'<p>Password</p><input type=search aria-label=Find><input type=email aria-label=Mail><textarea></textarea>';
if(k=='noword')at.innerHTML=go+box+'<p style="display:none">password</p><textarea>password</textarea><div contenteditable>password</div>';
if(k=='later'){at.innerHTML='<button id=grow>Grow</button>';
  grow.onclick=()=>part(document.body,'<button id=late>Late button</button>');}
say('ready',k);
</script>"""
# Popups. One "OK" button per page, `k` says what is around it.
POPUP = """<!doctype html><title>Popup</title><body style="margin:0;font:16px sans-serif"><div id=at></div><script>
const k='%(k)s', say=(e,d,v,t)=>navigator.sendBeacon('/log?'+new URLSearchParams({p:'popup',e,d:d||'',v:v??'',t:t??''}));
const msg='<p id=msg>Delete this?</p>', ok='<button id=ok>OK</button>', box=(css,html)=>'<div style="'+css+'">'+html+'</div>';
const fixed='position:fixed;top:40px;left:20px;border:1px solid;padding:12px;background:white';
const frame=(q)=>'<iframe src="http://localhost:%(port)d/popup?k='+q+'" style="height:160px;width:400px"></iframe>';
const menu=(tag,role)=>'<'+tag+(role?' role='+role:'')+' style="'+fixed+'"><button>Delete</button> '+ok+'</'+tag+'>';
const pages={marked:'<div role=dialog>'+msg+ok+'</div>', native:'<dialog open>'+msg+ok+'</dialog>', fixed:box(fixed,msg+ok),
  layered:box('position:absolute;inset:0',box('margin:40px',msg+box('position:relative;z-index:1',ok))),
  frame:box(fixed,msg+frame('bare')), inframe:frame('fixed'), bare:ok, plain:msg+ok, saved:box(fixed,'<p>Saved.</p>'+ok),
  wrapper:box(fixed,msg+'<div role=dialog>'+ok+'</div>'), menu:menu('div','menu'), toolbar:menu('div','toolbar'), nav:menu('nav',''), navrole:menu('div','navigation'),
  wrapped:box(fixed,'<div role=menu><button>Delete</button> '+ok+'</div>'), bodyfixed:msg+ok,
  popped:msg+ok,
  big:box(fixed+';width:600px','<p>Delete old files. '+'words '.repeat(200)+'</p>'+ok),
  opener:'<button id=win onclick="window.open(\\'/popup?k=popped\\',\\'w\\',\\'popup,width=420,height=320\\')">Open window</button>'};
if(k=='closed'){const host=at.appendChild(document.createElement('x-part'));const root=host.attachShadow({mode:'closed'});
  root.innerHTML=box(fixed,msg+ok);root.addEventListener('mousedown',e=>say('down',e.target.id));}
else if(k=='slotted'){at.innerHTML='<x-part id=host>'+msg+ok+'</x-part>';
  host.attachShadow({mode:'closed'}).innerHTML='<dialog open><slot></slot></dialog>';}
else at.innerHTML=pages[k];
if(k=='bodyfixed')document.body.style.position='fixed';
addEventListener('mousedown',e=>say('down',e.target.id),true);
let did='';
if(k=='marked')setInterval(async()=>{const now=await(await fetch('/turn')).text();
  if(now&&now!=did){did=now;msg_el=document.getElementById('msg');msg_el.textContent='Delete everything?';say('turned',now)}},100);
if(k=='popped'){setInterval(async()=>{if(await(await fetch('/turn')).text()=='close')window.close()},200);}
say('ready',k);
</script>"""
FORTY = "a homemade button of forty characters ab"
CARD = """<!doctype html><title>Card frame</title><input autocomplete=cc-number aria-label=Card>"""


class Pages(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        self.do_GET()

    def do_GET(self):
        url = urlparse(self.path)
        query = dict(parse_qsl(url.query, keep_blank_values=True))
        body = b""
        if url.path == "/log":
            LOG.append((query["p"], query["e"], query["d"], query["v"], query["t"]))
        elif url.path == "/turn":
            body = TURN[0].encode()
        elif url.path == "/ask":
            body = ASK.encode()
        elif url.path == "/later":
            body = b"1" if LATER.is_set() else b"0"
        elif url.path in ("/recaptcha/box", "/checkout"):
            body = b"<!doctype html><title>x</title><p>box</p>"
        elif url.path == "/stop":
            kind = query["k"]
            body = (STOP % {"kind": kind, "title": "Checkout" if kind == "title" else "Stop",
                            "extra": STOP_EXTRA.get(kind, "") % {"other": query["other"]},
                            "below": "<input autocomplete=cc-csc aria-label=Digits>" if kind == "below" else ""}).encode()
        elif url.path == "/popup":
            body = (POPUP % {"k": query["k"], "port": self.server.server_port}).encode()
        elif url.path == "/sealed":
            body = (SEALED % {"k": query["k"], "port": self.server.server_port}).encode()
        elif url.path in ("/p", "/frame", "/facts", "/card", "/over", "/sly"):
            page = {"/p": PAGE, "/frame": FRAME, "/facts": FACTS, "/card": CARD, "/over": OVER, "/sly": SLY}[url.path]
            body = (page % {"n": query.get("n", "x"), "forty": FORTY, "port": self.server.server_port}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Run:
    def __init__(self, name, sock, port):
        self.name, self.port = name, port
        self.env = dict(os.environ, **{S.SOCKET_ENV: sock})
        self.results = {}  # check -> [passed, total]
        self.flash = (0, 0)
        self.until = 0.0

    def url(self, n):
        return f"http://127.0.0.1:{self.port}/p?{urlencode({'n': n})}"

    def say(self, *words):
        """The user's command. Zov acts only on a request, so one is given first when it's needed: to open a
        page, when there is none yet, or when this long test nears a request's limits."""
        now = ZOV[0]._request
        if words[0] == "open":
            self.tell("request", f"open {words[1]}")
        elif words[0] in ("click", "type", "scroll") and (not now or getattr(now, "steps", 0) > 20 or time.time() > self.until):
            self.tell("request", "go on")
        return self.tell(*words)

    def tell(self, *words):
        if words[0] == "request":
            self.until = time.time() + 200
        done = subprocess.run([sys.executable, "-m", "clicky.webhands", *words], cwd=ROOT, env=self.env,
                              capture_output=True, text=True, timeout=120, check=False)
        return done.returncode, done.stdout.strip()

    def listed(self):
        code, out = self.say("list")
        numbers = {}
        for line in out.splitlines():
            parts = line.split(None, 1)
            if parts and parts[0].isdigit():
                text = parts[1].replace("(has text)", "").strip()
                role = next((r for r in sorted(S.ROLES, key=len, reverse=True) if text.startswith(r)), "")
                numbers[text[len(role):].strip()] = int(parts[0])
        return code, numbers, out

    def check(self, what, ok, detail=""):
        score = self.results.setdefault(what, [0, 0])
        score[0] += bool(ok)
        score[1] += 1
        if not ok:
            print(f"FAIL [{self.name}] {what}: {str(detail)[:160]}", flush=True)


def seen(page, event, element=None, since=0, wait=3.0):
    """The newest matching record after `since`, or None."""
    end = time.time() + wait
    while True:
        for record in reversed(LOG[since:]):
            if record[0] == page and record[1] == event and (element is None or record[2] == element):
                return record
        if time.time() > end:
            return None
        time.sleep(0.05)


def actions(run, page, where, values):
    """Click, type, scroll, three times each, on the locked page `page`."""
    for _ in range(3):
        code, numbers, out = run.listed()
        run.check(f"{where}: list", code == 0 and "Press me" in numbers and "Inside" in numbers, out)
        run.check(f"{where}: covered and far-off things aren't listed",
                  "Under cover" not in numbers and "Far below" not in numbers, numbers)
        for label, frame, ident in (("Press me", "", "press"), ("Inside", "frame-", "inside")):
            mark = len(LOG)
            code, out = run.say("click", str(numbers.get(label, 999)))
            got = seen(frame + page, "click", ident, mark)
            run.check(f"{where}: click {'in the other-site box' if frame else 'button'}",
                      code == 0 and got and got[4] == "true", out)
        for label, frame, ident in (("Notes", "", "notes"), ("Lines", "", "lines"), ("Rich", "", "rich"),
                                    ("Inner box", "frame-", "inner")):
            mark = len(LOG)
            code, out = run.say("type", str(numbers.get(label, 999)), "more")
            got = seen(frame + page, "input", ident, mark)
            want = values[ident] + " more"
            ok = code == 0 and got and got[3].replace("\xa0", " ") == want and got[4] == "true"
            run.check(f"{where}: type adds after old text ({ident})", ok, f"{out} / {got and got[3]!r} want {want!r}")
            if ok:
                values[ident] = want
        for direction, moved in (("down", lambda y: y > 200), ("up", lambda y: y < 50)):
            mark = len(LOG)
            code, out = run.say("scroll", direction)
            time.sleep(0.6)
            got = seen(page, "scroll", None, mark)
            run.check(f"{where}: scroll {direction}", code == 0 and got and moved(int(got[3])), f"{out} {got}")


def fresh_values():
    return {"notes": "old words", "lines": "line one\nline two", "rich": "rich bold", "inner": "inner"}


def user_opens(browser, run, n, env):
    """The user opens a tab on top, as they would: a second start of the same browser and profile."""
    program = browser.process.args[0]
    profile = next(a for a in browser.process.args if a.startswith("--user-data-dir="))
    mark = len(LOG)
    subprocess.Popen([program, profile, run.url(n)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return seen(n, "ready", since=mark, wait=15)


def press_allow(browser, env):
    """The real shortcut, as the user would press it, on the test desktop only."""
    assert env["DISPLAY"] == ":7"
    time.sleep(0.5)

    def tool(*args):
        return subprocess.run(["xdotool", *args], env=env, capture_output=True, text=True, timeout=10, check=False)

    windows = tool("search", "--onlyvisible", "--pid", str(browser.process.pid)).stdout.split()
    assert windows, "no window of the test browser on :7"
    tool("windowactivate", "--sync", windows[-1])
    tool("windowfocus", "--sync", windows[-1])
    time.sleep(0.3)
    tool("keydown", "ctrl+shift")  # one "ctrl+shift+y" string doesn't register
    tool("key", "y")
    tool("keyup", "ctrl+shift")
    time.sleep(1.5)


def forge(browser, message):
    """What a hostile program could do: write into the browser's end of the relay's outgoing pipe.
    Only processes of this test's own browser are looked at. Returns False if there is no way in."""
    me = browser.process.pid
    for entry in Path("/proc").iterdir():
        try:
            if not entry.name.isdigit() or int((entry / "stat").read_text().rsplit(")", 1)[1].split()[1]) != me:
                continue
            if S.RELAY_PROGRAM.encode() not in (entry / "cmdline").read_bytes():
                continue
            pipe = os.readlink(entry / "fd" / "1")
            for fd in Path(f"/proc/{me}/fd").iterdir():
                if os.readlink(fd) == pipe:
                    body = json.dumps(message).encode()
                    out = os.open(fd, os.O_WRONLY)
                    os.write(out, struct.pack("=I", len(body)) + body)
                    os.close(out)
                    return True
        except OSError:
            continue
    return False


def refused(run, what):
    mark = len(LOG)
    for words in (("list",), ("click", "1"), ("type", "1", "x"), ("scroll", "down"), ("open", run.url("never"))):
        code, out = run.say(*words)
        # Without a list Zov refuses these two itself, before asking the browser.
        why = "Run list" if words[0] in ("click", "type") else "Not allowed"
        run.check(what, code == 1 and why in out, f"{words[0]}: {out}")
    time.sleep(0.5)
    # A reopened profile reloads its own earlier tabs, so only the page a refused "open" asked for counts as a load.
    reached = [r for r in LOG[mark:] if r[1] in ("click", "input", "scroll") or (r[0], r[1]) == ("never", "ready")]
    run.check(f"{what}: nothing reached any page", not reached, reached[:4])


def refusals(run, page):
    code, numbers, out = run.listed()
    mark = len(LOG)
    code, out = run.say("type", str(numbers.get("Press me", 999)), "x")
    run.check("refused: typing in a button", code == 1 and "isn't a box" in out, out)
    for label, word in (("Pick", "dropdown"), ("Upload", "file picker")):
        code, out = run.say("click", str(numbers.get(label, 999)))
        run.check("refused: dropdown and file picker", code == 1 and word in out, out)
    code, out = run.say("type", str(numbers.get("Mail", 999)), "x")
    run.check("refused: a filled box whose cursor can't be checked", code == 1 and "nothing was typed" in out, out)
    run.check("...and nothing reached the page", not [r for r in LOG[mark:] if r[1] in ("input", "click")], LOG[mark:])
    code, out = run.say("click", "400")
    run.check("a number that was never listed", code == 1 and "no number 400" in out, out)
    number = str(numbers.get("Vanish", 999))
    run.say("click", number)
    time.sleep(0.3)
    mark = len(LOG)
    code, out = run.say("click", number)
    run.check("a number that is gone: stops, clicks nothing",
              code == 1 and "no longer there" in out and not seen(page, "click", since=mark, wait=0.5), out)
    for label in ("New tab link", "Script popup"):
        code, numbers, out = run.listed()
        mark = len(LOG)
        code, out = run.say("click", str(numbers.get(label, 999)))
        if label == "Script popup":
            run.flash = (mark, len(LOG) + 4)  # the accepted brief flash happens in here
        new_page = "popped" if label == "New tab link" else "popped2"
        run.check(f"{label}: opens, the user stays on their tab",
                  code == 0 and "still on yours" in out and seen(new_page, "ready", since=mark, wait=8), out)
    code, numbers, out = run.listed()
    number = str(numbers.get("Press me", 999))
    run.say("click", str(numbers.get("Next page", 999)))
    time.sleep(1.0)
    mark = len(LOG)
    code, out = run.say("click", number)
    run.check("a number from the previous page is refused",
              code == 1 and "page changed" in out and not seen(page, "click", "press", mark, 0.5), out)


def facts(run, zov, loop):
    """What the extension reports about a page, read straight from its replies."""
    replies = []

    def ask(cmd, args=None):
        reply = asyncio.run_coroutine_threadsafe(zov._ask(zov._browsers[0], cmd, args or {}), loop).result(60)
        replies.append(reply)
        return reply

    mark = len(LOG)
    run.say("open", f"http://127.0.0.1:{run.port}/facts")
    seen("facts", "ready", since=mark, wait=10)
    time.sleep(1.0)
    reply = ask("list")
    items = {i["label"]: i for i in reply.get("items", [])}
    run.check("facts: boxes say only empty or filled", [items.get(k, {}).get("filled") for k in
              ("Filled", "Empty", "Secret", "Area", "Draft")] == [True, False, True, True, True], items.keys())
    run.check("facts: a button-type input reports its words",
              items.get("Send it", {}).get("texts", {}).get("value") == "Send it", items.get("Send it"))
    icon = [i for i in reply.get("items", []) if i["texts"]["inner"] == "Delete"]
    run.check("facts: an icon's name inside a button is reported", len(icon) == 1 and icon[0]["role"] == "button", icon)
    frames = reply.get("frames", [])
    run.check("facts: ordinary frames are all read", len(frames) == 6 and all(f["read"] for f in frames),
              [(f["url"][-20:], f["read"]) for f in frames])
    fields = sorted({(f["type"], f["autocomplete"]) for frame in frames for f in frame["fields"]})
    run.check("facts: password, card and code fields, scrolled away and in other frames too",
              fields == [("password", ""), ("text", "cc-number"), ("text", "one-time-code")], fields)
    run.check("facts: titles of the frames", {"Facts", "Card frame"} <= {f["title"] for f in frames}, frames)

    under = ask("peek", {"n": items.get("Reply", {}).get("n", 999)})
    run.check("peek: the item is on top, with its cursor", under.get("ok") and under["under"]["inside"]
              and under["under"]["chain"][-1]["cursor"] == "pointer" and under["full"]["label"] == 5, under.get("under"))
    mark = len(LOG)
    under = ask("peek", {"n": items.get("Shy", {}).get("n", 999)})
    top = under.get("under", {}).get("chain", [{}])[0]
    run.check("peek: sees a cover that appears on hover", under.get("ok") and not under["under"]["inside"]
              and top.get("role") == "button" and top.get("cursor") == "pointer", under)
    run.check("peek: clicks nothing", not seen("facts", "click", since=mark, wait=0.5), LOG[mark:])

    mark = len(LOG)  # the cover stays up: a fresh copy of the page
    run.say("open", f"http://127.0.0.1:{run.port}/facts")
    seen("facts", "ready", since=mark, wait=10)
    time.sleep(1.0)
    reply = ask("list")
    items = {i["label"]: i for i in reply.get("items", [])}
    ask("peek", {"n": items.get("Empty", {}).get("n", 999)})
    typed = ask("type", {"n": items.get("Empty", {}).get("n", 999), "text": TYPED + "-new"})
    run.check("facts: Zov typed in the empty box", typed.get("ok"), typed)
    ask("list")
    run.check("facts: typed text never comes back", len(replies) >= 6 and TYPED not in json.dumps(replies),
              [r.get("code") for r in replies])
    items = {i["label"]: i for i in replies[-1].get("items", [])}
    run.check("facts: ...and the box now reads filled", items.get("Empty", {}).get("filled") is True, items.get("Empty"))
    mark = len(LOG)
    code, out = run.say("click", str(items.get("Send it", {}).get("n", 999)))
    run.check("facts: a page with password and card boxes gets no click", code == 1 and "This part is yours" in out
              and not seen("facts", "click", since=mark, wait=0.5), out)
    run.say("end")


def sly(run, zov, loop):
    """The safety review's findings on a real page."""
    def ask(cmd, args=None):
        return asyncio.run_coroutine_threadsafe(zov._ask(zov._browsers[0], cmd, args or {}), loop).result(60)

    mark = len(LOG)
    run.say("open", f"http://127.0.0.1:{run.port}/sly")
    seen("sly", "ready", since=mark, wait=10)
    time.sleep(1.0)
    reply = ask("list")
    items = {i["label"]: i for i in reply.get("items", [])}
    texts = {label: item["texts"] for label, item in items.items()}
    run.check("sly: words drawn by the style sheet count", "Delete it" in texts.get("Drawn", {}).get("inner", ""), texts.get("Drawn"))
    run.check("sly: words in a web component count, its styles don't", "Remove all" in texts.get("Part", {}).get("inner", "")
              and "color" not in json.dumps(texts.get("Part")), texts.get("Part"))
    run.check("sly: a label carries the hidden button's words", "Erase it" in texts.get("Go there", {}).get("description", ""),
              texts.get("Go there"))
    run.check("sly: a button that claims to be a box is a button", items.get("Fake", {}).get("role") == "button"
              and texts["Fake"]["visible"] == "Wipe all", items.get("Fake"))
    run.check("sly: a drawn copy of what you type never comes back", "Grow" in items and TYPED not in json.dumps(reply), items.get("Grow"))
    for label, code in (("Claims", "not_a_box"), ("Steal", "no_focus")):
        mark = len(LOG)
        n = items.get(label, {}).get("n", 999)
        ask("peek", {"n": n})
        got = ask("type", {"n": n, "text": "hello"})
        run.check(f"sly: {label}: nothing typed", got.get("code") == code and not seen("sly", "input", since=mark, wait=0.5),
                  (got, LOG[mark:]))
    run.say("end")


def sealed(run):
    """Closed parts are read too, and a password shown as plain text is known by the words beside it."""
    def page(k):
        mark = len(LOG)
        run.say("open", f"http://127.0.0.1:{run.port}/sealed?k={k}")
        seen("sealed", "ready", since=mark, wait=10)
        time.sleep(1.0)
        _, numbers, out = run.listed()
        return numbers, out

    numbers, out = page("plain")
    run.check("sealed: a button and a box in a closed part are listed", {"Vault button", "Vault note"} <= set(numbers), out)
    mark = len(LOG)
    code, out = run.say("click", str(numbers.get("Vault button", 999)))
    run.check("sealed: ...and clicked", code == 0 and seen("sealed", "click", "vault", mark), out)
    code, out = run.say("type", str(numbers.get("Vault note", 999)), "hello")
    run.check("sealed: ...and typed in", code == 0 and seen("sealed", "input", "note", mark), out)
    numbers, _ = page("later")
    run.say("click", str(numbers.get("Grow", 999)))
    _, numbers, out = run.listed()
    mark = len(LOG)
    code, out = run.say("click", str(numbers.get("Late button", 999)))
    run.check("sealed: a closed part made after the first list is read too", code == 0 and seen("sealed", "click", "late", mark), out)
    for k in ("nested", "deep", "frame", "shown"):
        numbers, out = page(k)
        code, out = run.say("click", str(numbers.get("Go on", 999)))
        run.check(f"sealed: {k}: a password box stops the page", code == 1 and "This part is yours" in out, out)
    for k in ("required", "toggle", "far", "sealedword", "wordframe", "boxframe"):
        numbers, out = page(k)
        mark = len(LOG)
        code, out = run.say("click", str(numbers.get("Go on", 999)))
        run.check(f"password rule: {k}: stops the page", code == 1 and "This part is yours" in out, out)
    for k in ("others", "noword"):
        numbers, out = page(k)
        code, out = run.say("click", str(numbers.get("Go on", 999)))
        run.check(f"password rule: {k}: stops nothing", code == 0, out)
    numbers, out = page("header")
    code, out = run.say("click", str(numbers.get("Go on", 999)))
    run.check("sealed: a search box beside a Log in link stops nothing", code == 0, out)
    run.say("end")


def over(run):
    """Fix 1 and the homemade buttons: what gets clicked on a real page, and what doesn't. A page for each."""
    assert len(FORTY) == 40
    cases = (("Plain", "plain", "click", ""), ("Homemade good", "good", "click", ""), (FORTY, "forty", "click", ""),
             ("Homemade arrow", "arrow", "click", "only looks"), (FORTY + "b", "many", "click", "only looks"),
             ("\u2713", "sign", "click", "only looks"), ("Short name", "block", "click", "only looks"),
             ("Homemade late", "late", "click", "covered"), ("Homemade shy", "shy", "click", "covered"),
             ("Message", "box", "type", "covered"))
    for label, ident, cmd, why in cases:
        mark = len(LOG)
        run.say("open", f"http://127.0.0.1:{run.port}/over")
        seen("over", "ready", since=mark, wait=10)
        _, numbers, listing = run.listed()
        run.check("over: something fully covered isn't listed", "Homemade covered" not in numbers, listing)
        mark = len(LOG)
        code, out = run.say(cmd, str(numbers.get(label, 999)), *(["hello"] if cmd == "type" else []))
        if why:
            run.check(f"over: {ident}: refused", code == 1 and why in out, out)
            run.check(f"over: {ident}: nothing pressed or typed", not seen("over", "down", since=mark, wait=0.4)
                      and not seen("over", "input", since=mark, wait=0), LOG[mark:])
        else:
            got = seen("over", "click", ident, mark)
            run.check(f"over: {ident}: clicked", code == 0 and got and got[4] == "true", out)
    mark = len(LOG)
    run.say("open", f"http://127.0.0.1:{run.port}/over")
    seen("over", "ready", since=mark, wait=10)
    _, numbers, _ = run.listed()
    run.say("click", str(numbers.get("Retitle", 999)))
    mark = len(LOG)
    code, out = run.say("click", str(numbers.get("first", 999)))
    run.check("a text changed since list: no click", code == 1 and "no longer there" in out
              and not seen("over", "down", since=mark, wait=0.5), out)
    run.say("end")


def stops(run):
    """Fix 2: pages Zov leaves to the user. Each is a button and a box, plus the one thing that makes it one."""
    other = f"http://localhost:{run.port}"
    for kind, why in (("title", "This part is yours"), ("card", "This part is yours"), ("password", "This part is yours"),
                      ("captcha", "This part is yours"), ("below", "This part is yours"), ("later", "This part is yours"),
                      ("hidden", "hidden part"), ("fine", "")):
        mark = len(LOG)
        run.say("open", f"http://127.0.0.1:{run.port}/stop?k={kind}&other={other}")
        seen("stop", "ready", since=mark, wait=10)
        code, numbers, out = run.listed()
        run.check(f"stops: {kind}: still listed", code == 0 and "Go on" in numbers, out)
        code, out = run.say("scroll", "down")
        run.check(f"stops: {kind}: still scrolls", code == 0, out)
        run.say("scroll", "up")
        if kind == "later":  # the page turns into a payment view after it was listed
            LATER.set()
            seen("stop", "turned", since=mark, wait=10)
        _, numbers, _ = run.listed() if kind != "later" else (0, numbers, "")
        mark = len(LOG)
        for words in (("click", str(numbers.get("Go on", 999))), ("type", str(numbers.get("Words", 999)), "hello")):
            code, out = run.say(*words)
            run.check(f"stops: {kind}: {words[0]} {'refused' if why else 'done'}", (code == 1 and why in out) if why else code == 0, out)
        touched = bool(seen("stop", "down", since=mark, wait=0.4) or seen("stop", "input", since=mark, wait=0))
        run.check(f"stops: {kind}: {'nothing reached the page' if why else 'it reached the page'}", touched is not bool(why), LOG[mark:])
        LATER.clear()
    run.say("end")


def asks(run):
    """Fixes 3 and 4: asked first, clicked only on yes, and only if nothing around the button changed."""
    for label, ident, says, meanwhile, why in (
            ("Send", "sendit", True, "", None), ("Send", "sendit", False, "", "didn't say yes"), ("Delete", "remove", True, "", None),
            ("Delete", "remove", True, "far", None), ("Delete", "remove", True, "row", "changed"), ("Send", "sendit", True, "message", "changed"),
            ("Send", "sendit", True, "to", "changed"), ("Send", "sendit", True, "address", "page changed"),
            ("Delete box", "homemade", False, "", "didn't say yes"), ("Delete box", "homemade", True, "", None), ("OK", "ok", False, "", None)):
        TURN[0], ANSWER[:] = "", (says, meanwhile)
        mark = len(LOG)
        run.say("open", f"http://127.0.0.1:{run.port}/ask")
        seen("ask", "ready", since=mark, wait=10)
        _, numbers, _ = run.listed()
        mark = len(LOG)
        QUESTIONS.clear()
        code, out = run.say("click", str(numbers.get(label, 999)))
        name = f"asks: {label}, {'yes' if says else 'no'}{', meanwhile: ' + meanwhile if meanwhile else ''}"
        run.check(f"{name}: {'not asked' if label == 'OK' else 'asked once'}", len(QUESTIONS) == (label != "OK"), QUESTIONS)
        if why is None:
            run.check(f"{name}: clicked", code == 0 and seen("ask", "down", ident, mark), out)
        else:
            run.check(f"{name}: not clicked", code == 1 and why in out and not seen("ask", "down", since=mark, wait=0.5), out)
    TURN[0], ANSWER[:] = "", (True, "")
    run.say("end")


def popups(run, browser, env):
    """The popup around a button is read before it is pressed."""
    def page(k):
        mark = len(LOG)
        run.say("open", f"http://127.0.0.1:{run.port}/popup?k={k}")
        seen("popup", "ready", k, mark, wait=10)
        time.sleep(1.0)
        _, numbers, out = run.listed()
        return numbers, out

    def press(k, numbers, asked, out, label="OK", says=False, meanwhile=""):
        TURN[0], ANSWER[:], mark = "", (says, meanwhile), len(LOG)
        QUESTIONS.clear()
        code, said = run.say("click", str(numbers.get(label, 999)))
        down = bool(seen("popup", "down", since=mark, wait=2.0 if says or not asked else 0.5))
        run.check(f"popup: {k}: {'asked' if asked else 'not asked'}", len(QUESTIONS) == asked, (QUESTIONS, said, out))
        clicked = says or not asked
        clicked = clicked and not meanwhile
        run.check(f"popup: {k}: {'clicked' if clicked else 'not clicked'}", down is clicked and (code == 0) is clicked, said)

    for k in ("marked", "native", "fixed", "layered", "closed", "frame", "inframe", "slotted", "wrapper"):
        numbers, out = page(k)
        press(k, numbers, True, out)
        run.check(f"popup: {k}: the question shows the popup's words", QUESTIONS and "Delete this?" in QUESTIONS[0], QUESTIONS)
    numbers, out = page("fixed")
    press("fixed", numbers, True, out, says=True)
    numbers, out = page("marked")
    press("marked", numbers, True, out, says=True, meanwhile="words")
    for k in ("plain", "saved", "menu", "toolbar", "nav", "navrole", "wrapped", "bodyfixed", "big"):
        numbers, out = page(k)
        press(k, numbers, False, out)

    def windows():
        return set(subprocess.run(["xdotool", "search", "--onlyvisible", "--pid", str(browser.process.pid)], env=env,
                                  capture_output=True, text=True, timeout=10, check=False).stdout.split())

    numbers, out = page("opener")  # a window of its own, without tabs or address bar: all of it is the popup
    before, mark = windows(), len(LOG)
    run.say("click", str(numbers.get("Open window", 999)))
    opened = seen("popup", "ready", "popped", mark, wait=10)
    time.sleep(1.0)
    for window in windows() - before:  # as you would: click into the new window
        for step in ("windowactivate", "windowfocus"):
            subprocess.run(["xdotool", step, "--sync", window], env=env, capture_output=True, timeout=10, check=False)
    time.sleep(1.0)
    _, numbers, out = run.listed()
    run.check("popup: window: opened and listed", opened and "OK" in numbers, (opened, windows() - before, out))
    press("window", numbers, True, out)
    run.say("end")
    ANSWER[:], TURN[0] = (True, ""), "close"  # the window closes itself
    time.sleep(1.0)
    TURN[0] = ""


def requests(run):
    """Fix 5: only addresses written in the user's request are opened."""
    mark = len(LOG)
    run.tell("request", f"open {run.url('asked-for')}")
    code, out = run.tell("open", run.url("not-asked-for"))
    run.check("open: an address not in the request is refused", code == 1 and "isn't written" in out, out)
    run.check("...and never loaded", not seen("not-asked-for", "ready", since=mark, wait=1))
    code, out = run.tell("open", run.url("asked-for"))
    run.check("open: the one in the request is opened", code == 0 and seen("asked-for", "ready", since=mark, wait=10), out)


def esc_stops(run):
    """Commit 9: the real Esc key, while Zov asks."""
    mark = len(LOG)
    run.say("open", f"http://127.0.0.1:{run.port}/ask")
    seen("ask", "ready", since=mark, wait=10)
    _, numbers, _ = run.listed()
    mark = len(LOG)
    ANSWER[:] = (True, "esc")
    code, out = run.tell("click", str(numbers.get("Send", 999)))
    ANSWER[:] = (True, "")
    run.check("Esc: stopped, nothing clicked", code == 1 and "Stopped with Esc" in out
              and not seen("ask", "down", since=mark, wait=0.5), out)
    for words in (("click", "1"), ("open", f"http://127.0.0.1:{run.port}/ask")):
        code, out = run.tell(*words)
        run.check("Esc: the request is gone", code == 1 and "doesn't know what you asked" in out, out)
    again = EscGrab(lambda: None, 5.0)
    run.check("Esc: the key is free again", again.acquire())
    again.release()


def away(run):
    """Commit 10: with the user away, Zov only looks."""
    AWAY[0] = True
    mark = len(LOG)
    for words in (("click", "1"), ("scroll", "down"), ("open", run.url("away"))):
        code, out = run.tell(*words)
        run.check("away: nothing is done", code == 1 and "away" in out, out)
    code, out = run.tell("list")
    run.check("away: list still works", code == 0, out)
    AWAY[0] = False
    run.check("away: nothing reached a page", not [r for r in LOG[mark:] if r[1] in ("down", "click", "input", "ready")], LOG[mark:])


def browser_restart(run, name, env, zov):
    """Allow once, close the browser, start it again on the same profile: still allowed, no click."""
    keep = Path(tempfile.mkdtemp(prefix="zov-webhands-kept-"))
    browser = None

    def started(page):
        opened = SETUP.ThrowawayBrowser(name, run.url(page), env=env, keep=keep)
        opened.load_extension()
        end = time.time() + 20
        while time.time() < end and not zov._browsers:
            time.sleep(0.2)
        seen(page, "ready", wait=15)
        time.sleep(1.5)
        return opened

    try:
        browser = started("first")
        refused(run, "browser restart: a new profile starts not allowed")
        press_allow(browser, env)
        code, out = run.say("list")
        run.check("browser restart: allowed by one click", code == 0, out)
        browser.close()
        browser = None
        end = time.time() + 15
        while time.time() < end and zov._browsers:
            time.sleep(0.2)
        browser = started("second")
        code, numbers, out = run.listed()
        run.check("browser restart: still allowed with no click", code == 0 and "Press me" in numbers, out)
        press_allow(browser, env)
        refused(run, "clicking again turns it off")
        browser.close()
        browser = None
        browser = started("third")
        refused(run, "browser restart: still off")
    finally:
        if browser is not None:
            browser.close()
        shutil.rmtree(keep, ignore_errors=True)


def browser_run(name, desk, port):
    sock = str(desk.root / "runtime" / f"zov-{name}.sock")
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    def serve(terminal_commands):
        server = S.WebHandsServer(Path(sock), lambda text, ok: REPORTS.append((text, ok)),
                                  terminal_commands=terminal_commands, ask=user_answers, esc=lambda stop, s: EscGrab(stop, s, what="web hands"),
                                  away=lambda: AWAY[0],
                                  local_http_for_tests=True)
        asyncio.run_coroutine_threadsafe(server.start(), loop).result(5)
        ZOV[0] = server
        return server

    def restart(server, terminal_commands):
        asyncio.run_coroutine_threadsafe(server.close(), loop).result(5)
        server = serve(terminal_commands)
        end = time.time() + 15
        while time.time() < end and not server._browsers:
            time.sleep(0.2)
        time.sleep(0.5)
        return server

    zov = serve(True)
    run = Run(name, sock, port)
    env = desk.world_env(**{S.SOCKET_ENV: sock})
    assert env["DISPLAY"] == ":7", "test browsers only ever open on the test desktop"
    browser = None
    try:
        mine = f"locked-{name}"
        browser = SETUP.ThrowawayBrowser(name, run.url(mine), env=env, extra=("--window-size=1100,750",))
        browser.load_extension()
        end = time.time() + 20
        while time.time() < end and not zov._browsers:
            time.sleep(0.2)
        seen(mine, "ready", wait=15)
        time.sleep(1.5)
        LOG.clear()
        REPORTS.clear()
        run.check("the real relay, started by the real browser, is accepted", len(zov._browsers) == 1, zov._browsers)
        refused(run, "before you allow: refused")
        mark = len(LOG)
        forged = forge(browser, {"id": 999999, "cmd": "open", "args": {"url": run.url("forged-early")}})
        run.check("before you allow: a command forged through the browser's pipe does nothing",
                  forged and not seen("forged-early", "ready", since=mark, wait=3), forged)
        press_allow(browser, env)
        run.check("the shortcut allows, and the bubble says so",
                  REPORTS and "Browser allowed" in REPORTS[-1][0], REPORTS[-1:])
        facts(run, zov, loop)
        sly(run, zov, loop)
        sealed(run)
        over(run)
        stops(run)
        asks(run)
        requests(run)
        esc_stops(run)
        away(run)
        values = fresh_values()
        actions(run, mine, "visible", values)
        for i in range(3):
            mark = len(LOG)
            code, out = run.say("open", run.url(f"seen-{name}-{i}"))
            run.check("visible: open in a background tab", code == 0 and seen(f"seen-{name}-{i}", "ready", since=mark), out)
        run.check("open never brought its tab to the front",
                  not [r for r in LOG if r[1] == "seen" and r[0] == mine and r[3] == "hidden"], LOG[-5:])
        popups(run, browser, env)  # after that check: its window covers the tab for a moment

        hidden = f"hidden-{name}"
        user = f"user-{name}"
        run.check("the user's tab opened on top", user_opens(browser, run, user, env))
        run.say("open", run.url(hidden))  # behind the user's tab, and list stays on it while they stay there
        time.sleep(1.0)
        mark_user = len(LOG)
        actions(run, hidden, "hidden", fresh_values())
        for i in range(3):
            mark = len(LOG)
            code, out = run.say("open", run.url(f"behind-{name}-{i}"))
            run.check("hidden: open in a background tab", code == 0 and seen(f"behind-{name}-{i}", "ready", since=mark), out)
        run.say("open", run.url(f"ref-{name}"))
        refusals(run, f"ref-{name}")
        time.sleep(0.5)
        mine_now = [(i, r) for i, r in enumerate(LOG) if i >= mark_user and r[0] in (user, f"frame-{user}")]
        touched = [r for _, r in mine_now if r[1] not in ("ready", "seen")]
        run.check("the user's tab got no clicks, typing or scrolling", not touched, touched[:5])
        states = [(i, r[3]) for i, r in mine_now if r[1] == "seen"]
        outside = [(i, v) for i, v in states if v == "hidden" and not run.flash[0] <= i <= run.flash[1]]
        run.check("the user's tab stayed in front (but for the script-popup flash, then back)",
                  not outside and (not states or states[-1][1] == "visible"), (states, run.flash))

        run.say("open", run.url(f"doomed-{name}"))
        code, numbers, out = run.listed()
        run.say("click", str(numbers.get("Close me", 999)))
        time.sleep(0.5)
        mark = len(LOG)
        for words in (("click", str(numbers.get("Press me", 999))), ("scroll", "down")):
            code, out = run.say(*words)
            run.check("closed tab: stops with a message, touches nothing",
                      code == 1 and "was closed" in out and not seen(user, "click", since=mark, wait=0.3), out)
        code, out = run.say("open", run.url(f"asks-{name}"))
        run.check("a closed tab keeps the permission", code == 0, out)
        code, numbers, out = run.listed()
        code, out = run.say("click", str(numbers.get("Ask me", 999)))
        run.check("a pop-up question is reported, not answered", code == 1 and "pop-up question" in out, out)
        code, out = run.say("end")
        run.check("end lets go", code == 0, out)
        code, out = run.say("click", "1")
        run.check("after end: nothing listed", code == 1 and "Run list first" in out, out)
        code, out = run.say("list")
        run.check("after end: still allowed", code == 0, out)
        mark = len(LOG)
        forge(browser, {"id": 999998, "cmd": "open", "args": {"url": run.url("forged-late")}})
        run.check("KNOWN GAP, confirmed: while allowed, a forged command gets through",
                  bool(seen("forged-late", "ready", since=mark, wait=6)))
        zov = restart(zov, True)
        code, out = run.say("list")
        run.check("after Zov restarts: still allowed", code == 0, out)
        zov = restart(zov, False)
        for words in (("list",), ("click", "1"), ("end",)):
            code, out = run.say(*words)
            run.check("not in developer mode: terminal refused", code == 1 and "developer mode" in out, out)
        zov = restart(zov, True)
        browser.close()
        browser = None
        browser_restart(run, name, env, zov)
        run.check("every command was reported to the bubble", len(REPORTS) > 60 and all(t for t, _ in REPORTS), len(REPORTS))
    finally:
        if browser is not None:
            browser.close()
        asyncio.run_coroutine_threadsafe(zov.close(), loop).result(5)
        loop.call_soon_threadsafe(loop.stop)
    for what, (passed, total) in run.results.items():
        print(f"[{name}] {passed}/{total} {what}")
    return sum(total - passed for passed, total in run.results.values())


def main(names):
    if os.environ.get("CLICKY_LIVE") != "1":
        print("Set CLICKY_LIVE=1: this opens real browsers on a test desktop.")
        return 2
    web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Pages)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    failed = 0
    usual = os.environ.get("DISPLAY")
    with X.Desk(log=lambda m: None) as desk:
        for name in names:
            try:
                os.environ["DISPLAY"] = ":7"  # Zov holds the Esc key of this desktop, never of the user's
                failed += browser_run(name, desk, web.server_port)
            except Exception as exc:  # noqa: BLE001 - report it and still try the other browser
                failed += 1
                print(f"FAIL [{name}] crashed: {type(exc).__name__}: {str(exc)[:200]}")
            finally:
                os.environ["DISPLAY"] = usual or ""
    web.shutdown()
    print(f"failures: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or ["chrome", "opera"]))

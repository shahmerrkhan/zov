"""Web hands' lock: the real extension code, run by node with a stand-in for the browser.

Usage: python offline_webhands_lock.py <repo> <state folder>. No browser, no network, nothing typed.
Each "browser start" is a fresh node process; only the extension's storage file is carried over.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
SCRATCH = Path(tempfile.mkdtemp(prefix="zov-lock-"))
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'} {name}" + ("" if ok else f"  [{str(detail)[:200]}]"))


# The stand-in browser: storage in a file, and a record of everything the extension does.
FAKE = r"""
import fs from 'node:fs';
const [store, script] = process.argv.slice(2);
const load = () => { try { return JSON.parse(fs.readFileSync(store)); } catch { return {}; } };
const save = (d) => fs.writeFileSync(store, JSON.stringify(d));
const event = () => { const all = []; return { addListener: (f) => all.push(f), removeListener() {},
  fire: (...a) => Promise.all(all.map((f) => f(...a))) }; };
const log = { attached: [], input: [], told: [], badge: '' };
let front = 1, port = null, replies = [];
const onClicked = event(), onDetach = event(), onRemoved = event();
const closed = new Set();
globalThis.chrome = {
  storage: { local: {
    get: async (k) => (k in load() ? { [k]: load()[k] } : {}),
    set: async (o) => save({ ...load(), ...o }),
    remove: async (k) => { const d = load(); delete d[k]; save(d); } } },
  action: { onClicked, setBadgeText: async ({ text }) => { log.badge = text; } },
  runtime: { onStartup: event(), onInstalled: event(), connectNative: () => {
    port = { onMessage: event(), onDisconnect: event(),
      postMessage: (m) => { if ('id' in m) replies.push(m); else if (m.event) log.told.push(m.event); } };
    return port; } },
  tabs: { onRemoved, onCreated: event(), onActivated: event(),
    query: async () => [{ id: front, windowId: 7 }],
    get: async (id) => { if (closed.has(id)) throw new Error('gone'); return { id, status: 'complete' }; },
    create: async () => ({ id: 50 }), update: async () => {} },
  windows: { getAll: async () => [], update: async () => {} },
  debugger: { onEvent: event(), onDetach,
    attach: async ({ tabId }) => { log.attached.push(tabId); }, detach: async () => {},
    sendCommand: async (_t, method) => {
      if (method.startsWith('Input.')) log.input.push(method);
      if (method === 'Page.getFrameTree') return { frameTree: { frame: { id: 'main' } } };
      if (method === 'Page.createIsolatedWorld') return { executionContextId: 1 };
      if (method === 'Runtime.evaluate') return { result: { objectId: 'list', value: '' } };
      if (method === 'Runtime.getProperties') return { result: [] };
      return {}; } },
};
const settle = () => new Promise((done) => setTimeout(done, 450));
let number = 0;
async function ask(cmd, args = {}) {
  const id = ++number;
  port.onMessage.fire({ id, cmd, args });
  for (let i = 0; i < 100; i += 1) {
    const got = replies.find((r) => r.id === id);
    if (got) return got.ok ? 'ok' : got.code;
    await new Promise((done) => setTimeout(done, 50));
  }
  return 'silent';
}
const steps = {
  ask,
  click: async () => { await onClicked.fire({ id: front }); await settle(); return log.badge; },
  cancel: async () => { await onDetach.fire({ tabId: front }, 'canceled_by_user'); await settle(); },
  close: async () => { closed.add(front); await onDetach.fire({ tabId: front }, 'target_closed');
    await onRemoved.fire(front); await settle(); },
  front: async (id) => { front = id; },
  zovGone: async () => { await port.onDisconnect.fire(); await new Promise((done) => setTimeout(done, 3300)); },
};
await import(process.env.EXTENSION + '/background.js');
await settle();
const out = { start: log.badge, results: [] };
for (const [step, ...args] of JSON.parse(script)) out.results.push(await steps[step](...args) ?? null);
console.log(JSON.stringify({ ...out, ...log }));
process.exit(0);
"""

extension = SCRATCH / "extension"
shutil.copytree(ROOT / "extension", extension)
(extension / "package.json").write_text('{"type": "module"}')
(SCRATCH / "fake.mjs").write_text(FAKE)


def start(store, *steps):
    """One browser start: what each step answered, and what the extension did."""
    done = subprocess.run(["node", str(SCRATCH / "fake.mjs"), str(SCRATCH / store), json.dumps(steps)],
                          capture_output=True, text=True, timeout=60, check=False,
                          env=dict(os.environ, EXTENSION=extension.as_uri()))
    if done.returncode or not done.stdout:
        raise RuntimeError(done.stderr[-800:])
    return json.loads(done.stdout.splitlines()[-1])


COMMANDS = [["ask", "list"], ["ask", "click", {"n": 1}], ["ask", "type", {"n": 1, "text": "x"}],
            ["ask", "scroll", {"direction": "down"}], ["ask", "open", {"url": "https://example.org/"}]]

r = start("a", *COMMANDS)
check("before the first click every command is refused", r["results"] == ["not_allowed"] * 5, r)
check("...nothing was attached or sent to a page, and no badge", not r["attached"] and not r["input"] and r["badge"] == "", r)
r = start("a", ["ask", "list"])
check("a restart without a click allows nothing", r["results"] == ["not_allowed"] and not r["attached"], r)

r = start("a", ["click"])
check("one click allows: ON badge, Zov told, no tab attached yet",
      r["results"] == ["ON"] and r["told"] == ["allowed"] and not r["attached"], r)
r = start("a", ["ask", "click", {"n": 1}], ["front", 3], ["ask", "list"], ["front", 4], ["ask", "scroll", {"direction": "up"}],
          ["ask", "list"])
check("after a restart it is still allowed, with no click", r["start"] == "ON" and r["results"][2] == "ok", r)
check("click before any list: refused, says to list", r["results"][0] == "no_list", r)
check("list locks the tab in front; other commands stay on it until the next list", r["attached"] == [3, 4], r)

r = start("a", ["ask", "open", {"url": "https://example.org/"}], ["ask", "list"])
check("open works without a list first", r["results"][0] == "ok" and r["attached"] == [50], r)
check("...and the next list stays on the page it opened", r["results"][1] == "ok" and r["attached"] == [50], r)
r = start("a", ["ask", "open", {"url": "https://example.org/"}], ["front", 3], ["ask", "list"])
check("...until you switch tabs: then list takes the one in front", r["attached"] == [50, 3], r)
r = start("a", ["ask", "list"], ["ask", "end"], ["ask", "click", {"n": 1}], ["ask", "list"])
check("end lets go of the tab and you stay allowed", r["results"] == ["ok", "ok", "no_list", "ok"] and r["badge"] == "ON", r)
r = start("a", ["ask", "list"], ["zovGone"], ["ask", "click", {"n": 1}], ["ask", "list"])
check("Zov going away lets go and keeps the permission", r["results"] == ["ok", None, "no_list", "ok"], r)
r = start("a", ["ask", "list"], ["close"], ["ask", "click", {"n": 1}], ["front", 2], ["ask", "list"])
check("a closed tab keeps the permission", r["results"] == ["ok", None, "tab_closed", None, "ok"] and r["badge"] == "ON", r)

r = start("a", ["ask", "list"], ["click"], ["ask", "list"])
check("clicking again turns it off, and Zov is told", r["results"] == ["ok", "", "not_allowed"] and r["told"] == ["off"], r)
r = start("a", ["ask", "list"])
check("...and it stays off after a restart", r["results"] == ["not_allowed"] and r["start"] == "", r)

r = start("b", ["click"], ["ask", "list"], ["cancel"], ["ask", "click", {"n": 1}], ["ask", "list"])
check("Cancel on the debugging bar turns it off", r["results"][-2:] == ["detached", "not_allowed"] and r["badge"] == ""
      and r["told"] == ["allowed", "off"], r)
r = start("b", ["ask", "list"])
check("...and it stays off after a restart", r["results"] == ["not_allowed"], r)
r = start("b", ["click"], ["ask", "list"])
check("a click after that allows again", r["results"] == ["ON", "ok"], r)

shutil.rmtree(SCRATCH, ignore_errors=True)
print(f"{sum(RESULTS)}/{len(RESULTS)} passed")

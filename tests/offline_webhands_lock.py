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
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
SCRATCH = Path(tempfile.mkdtemp(prefix="zov-lock-"))
RESULTS = []

sys.path.insert(0, str(ROOT))
from clicky.acting import words as WORDS
from clicky.webhands import checks as CHECKS

STOP = CHECKS.stop_words()  # what Zov hands the extension with every list and peek


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(f"{'PASS' if ok else 'FAIL'} {name}" + ("" if ok else f"  [{str(detail)[:200]}]"))


# The stand-in browser: storage in a file, and a record of everything the extension does.
FAKE = r"""
import fs from 'node:fs';
const [store, script] = process.argv.slice(2);
const world = await import(process.env.PAGE_FAKE);
const held = [];
const hold = (object) => ({ objectId: String(held.push(object) - 1) });
const load = () => { try { return JSON.parse(fs.readFileSync(store)); } catch { return {}; } };
const save = (d) => fs.writeFileSync(store, JSON.stringify(d));
const event = () => { const all = []; return { addListener: (f) => all.push(f), removeListener() {},
  fire: (...a) => Promise.all(all.map((f) => f(...a))) }; };
const log = { attached: [], input: [], told: [], badge: '' };
let front = 1, port = null, replies = [], windowType = 'normal';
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
    get: async (id) => { if (closed.has(id)) throw new Error('gone'); return { id, windowId: 7, status: 'complete' }; },
    create: async () => ({ id: 50 }), update: async () => {} },
  windows: { getAll: async () => [], update: async () => {}, get: async () => ({ type: windowType }) },
  debugger: { onEvent: event(), onDetach,
    attach: async ({ tabId }) => { log.attached.push(tabId); }, detach: async () => {},
    sendCommand: async (_t, method, params) => {
      if (method.startsWith('Input.')) log.input.push(params.type || method);
      if (method === 'Input.dispatchMouseEvent') world.mouse(params);
      if (method === 'Input.insertText') world.insert(params.text);
      if (method === 'Page.getFrameTree') return { frameTree: { frame: { id: 'main', url: 'https://example.org/' } } };
      if (method === 'Page.createIsolatedWorld') return { executionContextId: 1 };
      if (method === 'Runtime.evaluate') {
        const value = world.run(`return ${params.expression}`);
        return { result: params.returnByValue ? { value } : hold(value) };
      }
      if (method === 'DOMSnapshot.captureSnapshot') return world.snapshot();
      if (method === 'DOM.resolveNode') return { object: hold(world.node(params.backendNodeId)) };
      if (method === 'Runtime.callFunctionOn') {
        const agent = world.run(`return (${params.functionDeclaration})`);
        const given = (params.arguments || []).map((a) => ('objectId' in a ? held[a.objectId] : a.value));
        const value = agent.apply(held[params.objectId], given);
        return { result: params.returnByValue === false ? hold(value) : { value } };
      }
      if (method === 'Runtime.getProperties') {
        return { result: held[params.objectId].map((o, i) => ({ name: String(i), value: hold(o) })) };
      }
      if (method === 'DOM.describeNode') {
        const node = held[params.objectId];
        return { node: { frameId: node.frameId, attributes: Object.entries(node.attrs).flat() } };
      }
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
  during: async (wait, cmd, args) => { const first = ask(cmd, args); await new Promise((done) => setTimeout(done, wait));
    await ask('end'); return first; },
  reply: async (cmd, args = {}) => { await ask(cmd, args); return replies.find((r) => r.id === number); },
  page: async (...change) => { world.change(...change); },
  click: async () => { await onClicked.fire({ id: front }); await settle(); return log.badge; },
  cancel: async () => { await onDetach.fire({ tabId: front }, 'canceled_by_user'); await settle(); },
  close: async () => { closed.add(front); await onDetach.fire({ tabId: front }, 'target_closed');
    await onRemoved.fire(front); await settle(); },
  loads: async (parentId) => { await chrome.debugger.onEvent.fire({ tabId: front }, 'Page.frameNavigated',
    { frame: { id: parentId ? 'inner' : 'main', parentId } }); },
  address: async (frameId) => { await chrome.debugger.onEvent.fire({ tabId: front }, 'Page.navigatedWithinDocument',
    { frameId, url: 'https://example.org/other' }); },
  front: async (id) => { front = id; },
  window: async (type) => { windowType = type; },
  zovGone: async () => { await port.onDisconnect.fire(); await new Promise((done) => setTimeout(done, 3300)); },
};
await import(process.env.EXTENSION + '/background.js');
await settle();
const out = { start: log.badge, results: [] };
for (const [step, ...args] of JSON.parse(script)) out.results.push(await steps[step](...args) ?? null);
console.log(JSON.stringify({ ...out, ...log }));
process.exit(0);
"""

# A stand-in page, small but enough for the real page.js: elements, attributes, boxes and what is on top.
PAGE = r"""
let nodes = [], byId = {}, hover = null, active = null, steal = null;
function simple(el, part) {
  let rest = part.trim();
  const tag = rest.match(/^[a-z*]+/i);
  if (tag) { if (tag[0] !== '*' && el.localName !== tag[0]) return false; rest = rest.slice(tag[0].length); }
  while (rest) {
    let m = rest.match(/^:not\(([^()]*)\)/);
    if (m) { if (simple(el, m[1])) return false; }
    else {
      m = rest.match(/^\[([a-z-]+)(?:="?([^"\]]*)"?)?\]/i);
      if (!m) throw new Error(`selector ${part}`);
      if (!el.hasAttribute(m[1]) || (m[2] !== undefined && el.getAttribute(m[1]) !== m[2])) return false;
    }
    rest = rest.slice(m[0].length);
  }
  return true;
}
const under = (node) => node.childNodes.filter((c) => c.nodeType === 1).flatMap((c) => [c, ...under(c)]);
class Text { constructor(text) { this.nodeType = 3; this.textContent = text; this.childNodes = []; } }
class Element {
  constructor(tag, attrs = {}, kids = [], more = {}) {
    Object.assign(this, { nodeType: 1, localName: tag, attrs, childNodes: [], parentNode: null, shadowRoot: null,
      style: {}, rect: null, disabled: false, readOnly: false, maxLength: -1 }, more);
    for (const kid of kids) this.add(typeof kid === 'string' ? new Text(kid) : kid);
    if (['input', 'textarea', 'select'].includes(tag)) {
      this.value = more.value ?? '';
      this.selectionStart = this.selectionEnd = this.value.length;
    }
  }
  add(kid) { kid.parentNode = this; this.childNodes.push(kid); return kid; }
  getAttribute(name) { return this.attrs[name] ?? null; }
  hasAttribute(name) { return name in this.attrs; }
  get name() { return this.attrs.name ?? ''; }
  get type() { // as a browser says it: no type, or one it doesn't know, is "text"
    const known = ['password', 'search', 'email', 'url', 'tel', 'number', 'submit', 'button', 'reset', 'checkbox'];
    return known.includes(this.attrs.type) ? this.attrs.type : 'text';
  }
  get options() { return this.querySelectorAll('option'); }
  get selectedOptions() { return this.options.slice(0, 1); }
  get parentElement() { return this.parentNode?.nodeType === 1 ? this.parentNode : null; }
  get isContentEditable() { return 'contenteditable' in this.attrs || Boolean(this.parentElement?.isContentEditable); }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(''); }
  get innerText() { return this.textContent; }
  matches(selector) { return selector.split(',').some((part) => simple(this, part)); }
  querySelectorAll(selector) { return under(this).filter((el) => selector === '*' || el.matches(selector)); }
  querySelector(selector) { return this.querySelectorAll(selector)[0] ?? null; }
  closest(selector) { for (let el = this; el; el = el.parentElement) if (el.matches(selector)) return el; return null; }
  contains(other) { for (let el = other; el; el = el.parentNode) if (el === this) return true; return false; }
  get isConnected() { return true; }
  getRootNode() { let top = this; while (top.parentNode) top = top.parentNode; return top.nodeType === 11 ? top : document; }
  checkVisibility() { return this.style.display !== 'none'; }
  getClientRects() { return this.rect ? [this.rect] : []; }
  getBoundingClientRect() { const r = this.rect; return { width: r ? r.right - r.left : 0, height: r ? r.bottom - r.top : 0 }; }
  focus() {}
  setSelectionRange(a, b) { this.selectionStart = a; this.selectionEnd = b; }
}
const body = new Element('body');
const document = {
  title: 'A page', childNodes: [body], documentElement: body,
  createRange: () => ({ selectNodeContents(node) { this.node = node; },
    getClientRects() { return this.node.parentNode.getClientRects(); } }),
  querySelectorAll: (s) => [body, ...under(body)].filter((el) => s === '*' || el.matches(s)),
  querySelector: (s) => document.querySelectorAll(s)[0] ?? null,
  getElementById: (id) => byId[id] ?? null,
  elementFromPoint: (x, y) => document.querySelectorAll('*').filter((el) => el.rect && x >= el.rect.left
    && x < el.rect.right && y >= el.rect.top && y < el.rect.bottom).pop() ?? body,
  get activeElement() { return active; },
};
const rect = (row) => ({ left: 0, right: 300, top: row * 20, bottom: row * 20 + 18 });
let row = 0;
function put(id, el) { byId[id] = el; el.attrs.id = id; el.rect = rect(row++); body.add(el); return el; }
const E = (tag, attrs, kids, more) => new Element(tag, attrs, kids, more);
const S = process.env.SECRET || '';
if (S) {
  put('notes', E('input', { 'aria-label': 'Notes' }, [], { value: `${S}-input` }));
  put('empty', E('input', { 'aria-label': 'Empty' }, []));
  put('secret', E('input', { type: 'password', 'aria-label': 'Password', autocomplete: 'current-password' }, [],
    { value: `${S}-password` }));
  put('lines', E('textarea', { 'aria-label': 'Lines' }, [`${S}-default`], { value: `${S}-area` }));
  put('pick', E('select', { 'aria-label': 'Pick' }, [E('option', {}, [`${S}-option`])], { value: `${S}-option` }));
  put('rich', E('div', { contenteditable: '', 'aria-label': 'Draft' },
    [`${S}-draft `, E('a', { href: '#', title: `${S}-linktitle` }, [`${S}-link`])]));
  byId.rich.childNodes[1].rect = { left: 100, right: 200, top: byId.rich.rect.top, bottom: byId.rich.rect.bottom };
  put('custom', E('div', { role: 'textbox', 'aria-label': 'Custom' }, [E('span', {}, [`${S}-custom`])]));
  put('wrap', E('div', { onclick: '', 'aria-describedby': 'lines' },
    ['Reply', E('div', { contenteditable: '' }, [`${S}-wrapped`]), E('textarea', {}, [`${S}-inwrap`])]));
  put('pointed', E('button', { 'aria-labelledby': 'lines rich' }, ['Pointed']));
  put('send', E('input', { type: 'submit', value: 'Send it' }, [], { value: 'Send it' }));
  put('icon', E('button', {}, [E('svg', {}, [E('title', {}, ['Delete'])]), E('img', { alt: 'bin' }),
    E('i', { title: 'trash-can' })]));
  const row = put('row', E('div', { role: 'row' }, ['Row of Ann']));
  put('rowsend', E('button', {}, ['Go'])).rect = rect(40);
  row.add(byId.rowsend);
  const dialog = put('dialog', E('div', { role: 'dialog' }, ['To a friend']));
  for (const kid of [put('message', E('textarea', { 'aria-label': 'Message' }, [], { value: `${S}-message` })),
    put('list', E('ul', {}, [E('li', {}, [])]))]) dialog.add(kid);
  put('dialogsend', E('button', {}, ['Go on'])).rect = rect(41);
  byId.list.childNodes[0].add(byId.dialogsend);
  for (const box of [byId.row, byId.dialog, byId.list]) box.rect = null;
  put('fake', E('button', { role: 'textbox', 'aria-label': 'Fake box' }, ['Wipe all']));
  put('drawn', E('button', { 'aria-label': 'Drawn' }, [E('i', {}, [], { before: '"Dele" counter(x) "te\\"d"' })]));
  put('grown', E('div', { onclick: '', 'aria-label': 'Grown' }, [E('textarea', {}, [])], { after: `"${S}-copy"` }));
  put('part', E('button', { 'aria-label': 'Part' }, []));
  const inside = E('shadow', {}, ['Remove', E('style', {}, ['zstyle']), E('b', {}, ['all'])]);
  inside.elementFromPoint = () => null;
  byId.part.shadowRoot = Object.assign(inside, { nodeType: 11, host: byId.part });
  put('mixed', E('button', { 'aria-label': 'Mixed' }, []));
  byId.mixed.shadowRoot = E('shadow', {}, [`${S}-copy`, E('textarea', {}, [])]);
  byId.mixed.shadowRoot.elementFromPoint = () => null;
  Object.assign(byId.mixed.shadowRoot, { nodeType: 11, host: byId.mixed }); // as a real shadow root is
  put('closed', E('button', { 'aria-label': 'Closed' }, [E('x-words', {}, [])]));
  put('choice', E('div', { role: 'combobox', 'aria-label': 'Choice' }, ['Discard']));
  put('inlabel', E('span', { onclick: '' }, ['Sure']));
  byId.inlabel.closest = (s) => (s === 'label' ? { control: hidden } : null);
  const hidden = E('button', { name: 'wipe' }, ['Erase it']);
  put('stands', E('label', { onclick: '' }, ['Go there'], { control: hidden }));
  put('frame', E('iframe', { src: 'https://other.example/pay' }, [], { frameId: 'never-connected' }));
}
// A closed part: no script sees it from its host; only the debugger's snapshot names what is in it.
const sealedRoots = [];
let unreadable = false;
function seal(host, kids) {
  const root = { nodeType: 11, childNodes: [], host, mode: 'closed', add: Element.prototype.add,
    querySelectorAll: Element.prototype.querySelectorAll, querySelector: Element.prototype.querySelector,
    getElementById: (id) => under(root).find((el) => el.attrs.id === id) ?? null,
    elementFromPoint: (x, y) => under(root).filter((el) => el.rect && x >= el.rect.left && x < el.rect.right
      && y >= el.rect.top && y < el.rect.bottom).pop() ?? null,
    get activeElement() { return under(root).includes(active) ? active : (under(root).find((el) => sealedRoots.some(
      (r) => r.host === el && under(r).includes(active))) ?? null); } };
  for (const kid of kids) root.add(kid);
  sealedRoots.push(root);
  return host;
}
// The password rule's pages, one thing each, all on show.
function on(el) { el.rect = { left: 0, right: 300, top: 900, bottom: 918, width: 300, height: 18 }; el.childNodes.filter((c) => c.nodeType === 1).forEach(on); return el; }
function rule(which) {
  body.childNodes.length = 0;
  on(body);
  const add = (...els) => els.forEach((el) => body.add(on(el)));
  const div = (...kids) => E('div', {}, kids);
  const inline = (...kids) => E('span', {}, kids, { style: { display: 'inline' } });
  const box = (attrs = {}, more = {}) => E('input', attrs, [], more);
  const word = div('Password');
  const cases = {
    required: () => add(div('Password', box(), inline('Required'))),
    show: () => add(div('Password', box(), inline('Show'))),
    far: () => add(div('Forgot your PASSWORD?'), ...Array.from({ length: 40 }, () => div('filler')), div(div(box()))),
    sealedword: () => { const host = div(); add(div(box()), host); seal(host, [on(div('Passwords'))]); },
    sealedbox: () => { const host = div(); add(word, host); seal(host, [on(box())]); },
    glued: () => add(div(inline('Password'), inline('Required')), box()),
    split: () => add(div(inline('Pass'), inline('word')), box()),
    one: () => add(div('1Password'), box()),
    less: () => add(div('Passwordless'), box()),
    unknown: () => add(word, box({ type: 'txt' })),
    placeholder: () => add(box({ placeholder: 'Password' })),
    button: () => add(box({ type: 'submit' }, { value: 'Reset password' }), box()),
    choice: () => add(E('select', {}, [E('option', {}, ['Password'])]), box()),
    styled: () => add(E('div', {}, [], { after: '"password"' }), box()),
    others: () => add(word, box({ type: 'search' }), box({ type: 'email' }), box({ type: 'url' }), box({ type: 'tel' }),
      box({ type: 'number' }), E('textarea', {}, [])),
    noword: () => add(div('Name', box())),
    typed: () => add(box({}, { value: 'password' }), E('textarea', {}, ['password'], { value: 'password' }),
      E('div', { contenteditable: '' }, ['my password']), E('div', { role: 'textbox' }, ['password'])),
    hidden: () => add(E('div', {}, ['password'], { style: { display: 'none' } }),
      E('div', {}, ['password'], { style: { visibility: 'hidden' } }), E('div', { 'aria-label': 'password' }, []), box()),
    hiddenbox: () => add(word, box({}, { style: { display: 'none' } })),
  };
  cases[which]();
}
// Popup pages: one "OK" button and, around it, the box the case is about.
function popup(which) {
  body.childNodes.length = 0;
  body.style = {};
  on(body);
  const div = (attrs, kids, style = {}) => E('div', attrs, kids, { style });
  const ok = () => E('button', {}, ['OK']);
  const ask = () => div({}, ['Delete this?']);
  const inline = { display: 'inline' };
  const fixed = { position: 'fixed' };
  const box = (attrs, style = {}) => div(attrs, [ask(), ok()], style);
  const menu = (attrs, tag = 'div') => E(tag, attrs, [E('button', {}, ['Delete']), ok()], { style: fixed });
  let top;
  const cases = {
    dialog: () => box({ role: 'dialog' }), alert: () => box({ role: 'alertdialog' }), modal: () => box({ 'aria-modal': 'true' }),
    tag: () => E('dialog', {}, [ask(), ok()]), popover: () => box({ popover: '' }),
    fixed: () => box({}, fixed), sticky: () => box({}, { position: 'sticky' }), absolute: () => box({}, { position: 'absolute' }),
    raised: () => box({}, { position: 'relative', zIndex: '5' }),
    flexed: () => div({}, [box({}, { zIndex: '2' })], { display: 'flex' }),
    row: () => div({}, [ask(), div({}, [ok()], { position: 'relative', zIndex: '1' })], fixed),
    sealed: () => { const host = div({}, []); seal(host, [on(box({}, fixed))]); return host; },
    around: () => { const host = div({}, []); const card = div({}, [ask(), host], fixed); seal(host, [on(ok())]); return card; },
    plain: () => box({}), relative: () => box({}, { position: 'relative' }), flat: () => box({}, { zIndex: '5' }),
    menu: () => menu({ role: 'menu' }), menubar: () => menu({ role: 'menubar' }), toolbar: () => menu({ role: 'toolbar' }),
    navigation: () => menu({ role: 'navigation' }), nav: () => menu({}, 'nav'), popmenu: () => menu({ role: 'menu', popover: '' }),
    wrapped: () => div({}, [menu({ role: 'menu' })], fixed),
    message: () => div({}, [ask(), menu({ role: 'menu' })], fixed),
    navdialog: () => E('nav', {}, [box({ role: 'dialog' })]),
    slotted: () => { const host = E('x-dialog', {}, [ask(), ok()]), slot = E('slot', {}, [], { style: inline });
      slot.assignedNodes = () => host.childNodes; seal(host, [on(E('dialog', {}, [slot]))]); return host; },
    wrapper: () => div({}, [ask(), div({ role: 'dialog' }, [ok()])], fixed),
    choice: () => div({}, [E('div', { role: 'combobox' }, [`${S}-chosen`]), ok()], fixed),
    editor: () => E('div', { role: 'textbox' }, [div({}, [`${S}-written`, ok()], fixed)]),
    cut: () => E('dialog', {}, [E('img', { alt: 'a '.repeat(10001) }, []), ask(), ok()]),
    big: () => div({}, [div({}, ['Delete this? ' + 'words '.repeat(200)]), ok()], fixed),
    biground: () => div({}, [div({}, ['Share ' + 'words '.repeat(200)]), box({}, fixed)], fixed),
    huge: () => div({ role: 'dialog' }, [div({}, ['words '.repeat(800)]), ok()]),
    long: () => div({ role: 'dialog' }, [div({}, ['words '.repeat(300)]), ok()]),
    body: () => { body.style = fixed; return box({}); },
    glued: () => div({}, [E('button', {}, ['Delete'], { style: { display: 'inline-block' } }),
      E('button', {}, ['OK'], { style: { display: 'inline-block' } })], fixed),
    split: () => div({}, [div({}, [E('span', {}, ['De'], { style: inline }), E('b', {}, ['lete'], { style: inline })]), ok()], fixed),
    icon: () => div({}, [E('i', { 'aria-label': 'Delete file' }, []), ok()], fixed),
    written: () => div({}, [E('input', {}, [], { value: `${S} typed` }), E('textarea', {}, [`${S}-default`], { value: `${S}-area` }),
      E('select', {}, [E('option', {}, [`${S}-option`])], { value: `${S}-option` }),
      E('div', { contenteditable: '' }, [`${S}-draft `, E('a', { title: `${S}-title` }, [`${S}-link`])]),
      E('div', { role: 'textbox' }, [`${S}-custom`]), ok()], fixed),
  };
  top = cases[which]();
  body.add(on(top));
}
export const snapshot = () => {
  if (unreadable) throw new Error('no snapshot');
  return { strings: ['main', 'closed'], documents: [{ frameId: 0, nodes: {
    parentIndex: sealedRoots.map((_, i) => i), backendNodeId: sealedRoots.map((_, i) => i),
    shadowRootType: { index: sealedRoots.map((_, i) => i), value: sealedRoots.map(() => 1) } } }] };
};
export const node = (i) => sealedRoots[i].childNodes[0];
function hosted(el) { el.rect = rect(row++); return el; }
const location = { href: 'https://example.org/' };
export const run = (code) => new Function('location', 'document', 'getComputedStyle', 'innerWidth', 'innerHeight', code)(
  location, document, (el, side) => (side ? { content: el[side.slice(2)] ?? 'none' } : { cursor: 'default', display: 'block', visibility: 'visible', webkitTextSecurity: 'none', ...el.style }),
  1000, 1000);
const deepest = (x, y) => {
  let top = document.elementFromPoint(x, y);
  for (let root; (root = sealedRoots.find((r) => r.host === top)) && root.elementFromPoint(x, y); ) top = root.elementFromPoint(x, y);
  return top;
};
export function mouse({ type, x, y }) {
  if (type === 'mousePressed') { active = deepest(x, y); steal?.(); }
  if (type === 'mouseMoved' && hover) { hover(); hover = null; }
}
export function insert(text) { if (active) active.value += text; }
export function change(what, id, value, type) {
  if (what === 'closed') { // a closed part with a button and a box, and a password box in a closed part inside it
    const inner = E('x-inner', {}, []), vault = E('x-vault', {}, []);
    const press = hosted(E('button', {}, ['Vault button'])), note = hosted(E('input', { 'aria-label': 'Vault note' }, []));
    hosted(vault); inner.rect = rect(row++);
    const secret = E('input', { type: 'password', 'aria-label': 'Vault key' }, []);
    secret.rect = inner.rect;
    seal(vault, [press, note, inner]);
    seal(inner, [secret]);
    vault.rect = { ...press.rect, bottom: inner.rect.bottom };
    body.add(vault);
  }
  if (what === 'shown') { // a password switched to plain text, with no names: only the toggle beside it says so
    const block = E('div', {}, [E('input', {}, []), E('button', { 'aria-label': 'Show password' }, [E('svg', {}, [])])]);
    body.add(block);
  }
  if (['copied', 'header', 'search', 'required', 'long', 'txt'].includes(what)) body.childNodes.length = 0; // alone on the page
  if (what === 'copied') { // a page that shows what you type beside its box, as code editors do
    body.add(E('div', {}, [E('input', {}, [], { value: `password ${process.env.SECRET}` }),
      E('div', { 'aria-label': `Editing ${process.env.SECRET}` }, [`password ${process.env.SECRET}`])]));
  }
  if (what === 'search') { // search and email boxes are never a shown password
    body.add(E('div', {}, [E('input', { type: 'search' }, []), E('input', { type: 'email' }, []),
      E('button', {}, ['Sign up'])]));
  }
  if (what === 'required') { // the walk stops before it reaches into another box's block
    body.add(E('div', {}, [E('div', {}, [E('input', { 'aria-label': 'City' }, []), E('button', {}, ['Go'])]),
      E('div', {}, ['Password', E('input', { type: 'password' }, [])])]));
  }
  if (what === 'long') { // a long paragraph beside the label doesn't hide the label
    body.add(E('div', {}, ['Password', E('input', {}, []), E('p', {}, ['rules '.repeat(50)])]));
  }
  if (what === 'txt') body.add(E('div', {}, ['Password', E('input', { type: 'txt' }, [])])); // an unknown kind is a text box
  if (what === 'entries') {
    for (const entry of JSON.parse(process.env.STOP)) body.add(E('input', { 'aria-label': entry }, []));
  }
  if (what === 'header') { // a search box beside a link to sign in
    body.add(E('div', {}, [E('input', { 'aria-label': 'Find' }, []), E('button', {}, ['Search']),
      E('a', { href: '/login' }, ['Log in'])]));
  }
  if (what === 'rule') rule(id);
  if (what === 'popup') popup(id);
  if (what === 'popupText') body.childNodes[0].childNodes[0].childNodes[0].textContent = id;
  if (what === 'unreadable') unreadable = true;
  if (what === 'attr') byId[id].attrs.title = value;
  if (what === 'inner') byId[id].childNodes[0].childNodes[0].childNodes[0].textContent = value;
  if (what === 'address') location.href = value;
  if (what === 'value') byId[id].value = value;
  if (what === 'text') byId[id].childNodes[0].textContent = value;
  if (what === 'hide') byId[id].style.display = 'none';
  if (what === 'coverNow') body.add(E('div', { role: 'button' }, ['Cover'])).rect = byId[id].rect;
  if (what === 'steal') steal = () => setTimeout(() => { active = byId[id]; if (type) byId[id].attrs.type = type; }, value);
  if (what === 'cover') {
    hover = () => {
      const cover = body.add(E('div', { role: 'button' }, ['Cover'], { style: { cursor: 'pointer' } }));
      cover.rect = byId[id].rect;
    };
  }
}
"""

extension = SCRATCH / "extension"
shutil.copytree(ROOT / "extension", extension)
(extension / "package.json").write_text('{"type": "module"}')
(SCRATCH / "fake.mjs").write_text(FAKE)
(SCRATCH / "page.mjs").write_text(PAGE)


def start(store, *steps, secret=""):
    """One browser start: what each step answered, and what the extension did."""
    done = subprocess.run(["node", str(SCRATCH / "fake.mjs"), str(SCRATCH / store), json.dumps(steps)],
                          capture_output=True, text=True, timeout=60, check=False,
                          env=dict(os.environ, EXTENSION=extension.as_uri(),
                                   PAGE_FAKE=(SCRATCH / "page.mjs").as_uri(), SECRET=secret, STOP=json.dumps(STOP)))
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
for wait, attached in ((60, []), (220, [50])):  # while the page loads; while the tab is being taken
    r = start("a", ["during", wait, "open", {"url": "https://example.org/"}], ["ask", "scroll", {"direction": "down"}])
    check(f"let go {wait} ms into an open: the new tab isn't kept", r["results"] == ["no_list", "no_list"]
          and r["attached"] == attached and not r["input"], r)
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

for what, step, told in (("a page load", ["loads"], True), ("an address change without a load", ["address", "main"], True),
                         ("a frame inside loading", ["loads", "main"], False),
                         ("a frame inside changing its address", ["address", "inner"], False)):
    r = start("b", ["ask", "list"], step)
    check(f"{what}: Zov is {'told' if told else 'not told'}", r["told"] == (["changed"] if told else []), r["told"])

# What the extension reports, from the real page.js on the stand-in page.
SECRET = "zqxtyped"
r = start("c", ["click"], ["reply", "list"], secret=SECRET)
seen = r["results"][1]
items = {i["label"]: i for i in seen.get("items", [])}
n = {label: i["n"] for label, i in items.items()}
check("the stand-in page is listed", {"Notes", "Empty", "Password", "Lines", "Pick", "Draft", "Custom", "Send it"}
      <= set(items), sorted(items))
check("every box says only empty or filled",
      [items[k]["filled"] for k in ("Notes", "Empty", "Password", "Lines", "Pick", "Draft", "Custom")]
      == [True, False, True, True, True, True, True], items)
check("a button-type input still reports the words on the button",
      items["Send it"]["texts"]["value"] == "Send it" and items["Send it"]["input"] == "submit", items["Send it"])
icon = [i for i in seen["items"] if "Delete" in i["texts"]["inner"]]
check("names of icons and pictures inside a button count as its texts",
      len(icon) == 1 and icon[0]["role"] == "button" and {"Delete", "bin", "trash-can"} <= set(icon[0]["texts"]["inner"].split()),
      icon)
check("a button that claims to be a text box is a button", items["Fake box"]["role"] == "button"
      and items["Fake box"]["texts"]["visible"] == "Wipe all", items["Fake box"])
check("words drawn by the style sheet count", "Dele te\"d" in items["Drawn"]["texts"]["inner"], items["Drawn"]["texts"])
check("...but never next to a box, where they may repeat what you type", SECRET not in json.dumps(items["Grown"]), items["Grown"])
check("words inside a web component count, not its styles or boxes", "Remove all" in items["Part"]["texts"]["inner"]
      and "zstyle" not in json.dumps(items["Part"]) and SECRET not in json.dumps(items["Part"]), items["Part"]["texts"])
check("words Zov can't be given are told as unread, and only then", {k for k, i in items.items() if i["unread"]}
      == {"Custom", "Grown", "Mixed", "Closed"} and SECRET not in json.dumps(items), {k: i["unread"] for k, i in items.items()})
check("what a homemade dropdown shows is judged, but isn't its name", "Discard" in items["Choice"]["texts"]["description"]
      and items["Choice"]["label"] == "Choice", items["Choice"])
check("a thing inside a label carries the hidden button's words too", "Erase it" in items["Sure"]["texts"]["description"], items["Sure"])
check("a label carries the words of the hidden button it presses", "Erase it" in items["Go there"]["texts"]["description"],
      items["Go there"]["texts"])
wrap = [i for i in seen["items"] if i["label"] == "Reply"]
check("a clickable thing around a draft is named by the page's words only",
      len(wrap) == 1 and wrap[0]["texts"]["visible"] == "Reply", wrap)
lost = [f for f in seen["frames"] if not f["read"]]
check("a frame box with no frame behind it is listed as unreadable",
      len(lost) == 1 and lost[0]["url"] == "https://other.example/pay" and lost[0]["parent"] == 0
      and lost[0]["shown"] is True, seen["frames"])
r = start("c", ["page", "hide", "frame"], ["reply", "list"], secret=SECRET)
check("...and says so when the page doesn't show that box",
      [f["shown"] for f in r["results"][-1]["frames"]] == [True, False], r["results"][-1]["frames"])
check("...and changes nothing else: the page is listed, nothing refused", seen["ok"] and seen["skipped"] == 0, seen["skipped"])
top = dict(seen["frames"][0])
fields = top.pop("fields")
check("the read frame reports its title, address and password field",
      top == {"url": "https://example.org/", "title": "A page", "read": True, "shown": True, "parent": None,
              "password_page": False}
      and [f for f in fields if f["type"] == "password"] == [{"type": "password", "autocomplete": "current-password"}], seen["frames"][0])
check("no box on this page is named for a stop word", not any("words" in f for f in fields), fields)


def boxes(reply):
    return reply["frames"][0]["fields"]


r = start("c", ["page", "closed"], ["reply", "list"], secret=SECRET)
closed = r["results"][-1]
labels = {i["label"]: i for i in closed.get("items", [])}
check("a button inside a closed part is listed", "Vault button" in labels, sorted(labels))
check("a password box in a closed part inside a closed part is reported",
      {"type": "password", "autocomplete": ""} in boxes(closed), boxes(closed))
if "Vault note" in labels:
    at = {"n": labels["Vault note"]["n"]}
    r = start("c", ["page", "closed"], ["reply", "list"], ["ask", "peek", at], ["ask", "type", dict(at, text="hi")], secret=SECRET)
    check("a box in a closed part takes the cursor and the text", r["results"][-1] == "ok"
          and "Input.insertText" in r["input"], (r["results"][2:], r["input"]))
else:
    check("a box in a closed part takes the cursor and the text", False, sorted(labels))
listing = ["reply", "list", {"stop": STOP}]
r = start("c", ["page", "shown"], listing, secret=SECRET)
check("a nameless box beside a Show password toggle says so, in Zov's own word",
      [f.get("words") for f in boxes(r["results"][-1]) if f.get("words")] == ["password"], boxes(r["results"][-1]))
r = start("c", ["page", "copied"], listing, secret=SECRET)
check("a copy of your typing beside its box stays in the browser",
      r["results"][-1]["ok"] and SECRET not in json.dumps(r["results"][-1])
      and any("password" in f.get("words", "") for f in boxes(r["results"][-1])), boxes(r["results"][-1]))
for what, stopped in (("header", False), ("search", False), ("required", False), ("long", True), ("txt", True)):
    r = start("c", ["page", what], listing, secret=SECRET)
    said = [f["words"] for f in boxes(r["results"][-1]) if f.get("words")]
    check(f"{what}: {'the box says password' if stopped else 'no box says a stop word'}",
          bool(said) is stopped, said)
for what, stopped in (("required", True), ("show", True), ("far", True), ("sealedword", True), ("sealedbox", True),
                      ("glued", True), ("split", True), ("one", True), ("unknown", True), ("placeholder", True),
                      ("button", True), ("choice", True), ("styled", True), ("others", False), ("less", False),
                      ("noword", False), ("typed", False), ("hidden", False), ("hiddenbox", False)):
    reply = start("c", ["page", "rule", what], listing, secret=SECRET)["results"][-1]
    check(f"password rule: {what}: {'a stop page' if stopped else 'not a stop page'}",
          reply["ok"] and reply["frames"][0]["read"] is True and reply["frames"][0]["password_page"] is stopped,
          reply.get("frames", reply))

# The word in one frame and the box in another: only a page's shown frames count, and only yes/no comes out.
FRAMES = r"""
const [extension, cases] = process.argv.slice(2);
const { frameFacts } = await import(extension + '/frames.js');
const out = [];
for (const { rules, shown } of JSON.parse(cases)) {
  const inner = Object.keys(rules).filter((id) => id !== 'main');
  const parent = (id) => (id === 'main' ? null : id === 'deep' ? 'child' : 'main');
  globalThis.chrome = { debugger: { sendCommand: async (_t, method, p) => {
    if (method === 'Page.createIsolatedWorld') return { executionContextId: p.frameId };
    if (method === 'Runtime.evaluate') {
      if (p.expression.includes('"frameBoxes"')) return { result: { objectId: `boxes of ${p.contextId}` } };
      if (p.expression.includes('"passwordRule"')) return { result: { value: rules[p.contextId] } };
      return { result: { value: p.expression === 'document.title' ? '' : [] } };
    }
    if (method === 'Runtime.getProperties') return { result: inner.filter((id) => `boxes of ${parent(id)}` === p.objectId)
      .map((id, i) => ({ name: String(i), value: { objectId: id } })) };
    if (method === 'DOM.describeNode') return { node: { frameId: p.objectId, attributes: [] } };
    return { result: { value: shown[p.objectId] ?? true } };
  } } };
  const frames = new Map(Object.keys(rules).map((id) => [id, { id, sessionId: '', parentId: parent(id), url: '' }]));
  out.push((await frameFacts({ tabId: 1 }, frames, [])).frames[0].password_page);
}
console.log(JSON.stringify(out));
"""
(SCRATCH / "frames.mjs").write_text(FRAMES)
WORD, BOX, NONE = {"word": True, "box": False}, {"word": False, "box": True}, {"word": False, "box": False}
split = (
    ("the word on the page, the box in a frame", {"main": WORD, "child": BOX}, {}, True),
    ("the word in a frame, the box on the page", {"main": BOX, "child": WORD}, {}, True),
    ("the word and box in two frames", {"main": NONE, "child": WORD, "other": BOX}, {}, True),
    ("the word in a frame in a frame", {"main": BOX, "child": NONE, "deep": WORD}, {}, True),
    ("the word in a hidden frame", {"main": BOX, "child": WORD}, {"child": False}, False),
    ("the word in a frame inside a hidden frame", {"main": BOX, "child": NONE, "deep": WORD}, {"child": False}, False),
    ("only the word, anywhere", {"main": WORD, "child": WORD}, {}, False),
)
done = subprocess.run(["node", str(SCRATCH / "frames.mjs"), extension.as_uri(),
                       json.dumps([{"rules": rules, "shown": shown} for _, rules, shown, _ in split])],
                      capture_output=True, text=True, timeout=60, check=False)
got = json.loads(done.stdout or "[]")
for i, (what, _, _, stopped) in enumerate(split):
    check(f"password rule: {what}: {'a stop page' if stopped else 'not a stop page'}",
          got[i:i + 1] == [stopped], (got, done.stderr[-300:]))
r = start("c", ["page", "entries"], listing, secret=SECRET)
said = " | ".join(f.get("words", "") for f in boxes(r["results"][-1])).split(" | ")
check("the extension finds every entry of the stop list, in every script", not set(STOP) - set(said), set(STOP) - set(said))
check("...as Zov's own matcher does", all(WORDS.blocked_page_hits(entry) for entry in STOP), "")
r = start("c", ["page", "unreadable"], ["reply", "list"], secret=SECRET)
check("sealed parts that can't be had: the frame counts as not read", r["results"][-1]["frames"][0]["read"] is False,
      r["results"][-1]["frames"][0])

steps = [["reply", "list"]]
for label in ("Notes", "Lines", "Password", "Draft", "Reply", "Send it"):
    steps.append(["reply", "peek", {"n": n[label]}])
steps += [["reply", "peek", {"n": n["Empty"]}], ["reply", "type", {"n": n["Empty"], "text": "hello"}],
          ["reply", "peek", {"n": n["Notes"]}], ["reply", "type", {"n": n["Notes"], "text": "more"}],
          ["reply", "peek", {"n": n["Empty"]}],
          ["reply", "peek", {"n": n["Send it"]}], ["reply", "click", {"n": n["Send it"]}], ["reply", "list"]]
r = start("c", *steps, secret=SECRET)
replies = r["results"]
check("every list, peek, type and click answered", all(x["ok"] for x in replies),
      [x.get("code") for x in replies])
check("typed text never appears in any reply", SECRET not in json.dumps(replies),
      json.dumps(replies)[max(0, json.dumps(replies).find(SECRET) - 150):][:200])
check("...including what Zov itself just typed", "hello" not in json.dumps(replies), "")
check("an empty box reads filled once Zov typed in it", replies[-4]["filled"] is True, replies[-4])

r = start("c", ["reply", "list"], ["page", "attr", "send", "Now with a title"],
          ["ask", "peek", {"n": n["Send it"]}], ["ask", "click", {"n": n["Send it"]}], secret=SECRET)
check("a text that changed since list: no click", r["results"][-2:] == ["gone", "changed"] and "mousePressed" not in r["input"], r["results"][-2:])
r = start("c", ["reply", "list"], ["page", "inner", "icon", "Archive"],
          ["ask", "peek", {"n": icon[0]["n"]}], ["ask", "click", {"n": icon[0]["n"]}], secret=SECRET)
check("...an icon's name changing counts too", r["results"][-2:] == ["gone", "changed"] and "mousePressed" not in r["input"], r["results"][-1])

for step in (["loads"], ["address", "main"]):
    r = start("c", ["reply", "list"], ["ask", "peek", {"n": n["Send it"]}], step,
              ["ask", "click", {"n": n["Send it"]}], secret=SECRET)
    check(f"numbers from before the page changed point at nothing ({step[0]})",
          r["results"][-1] == "gone" and "mousePressed" not in r["input"], r["results"][-1])

r = start("c", ["reply", "list"], ["reply", "peek", {"n": n["Send it"]}], secret=SECRET)
under = r["results"][-1]["under"]
check("peek moves the mouse and presses nothing", r["input"] == ["mouseMoved"], r["input"])
check("...and finds the item itself on top", under["inside"] and under["uncovered"] and under["chain"][0]["item"], under)
r = start("c", ["reply", "list"], ["page", "cover", "send"], ["reply", "peek", {"n": n["Send it"]}],
          secret=SECRET)
under = r["results"][-1]["under"]
check("peek sees what appears on hover, and its cursor", not under["inside"] and under["chain"][0]["role"] == "button"
      and under["chain"][0]["cursor"] == "pointer", under)


# One look, one click: the extension presses only what Zov has just looked at, unchanged.
send, empty = {"n": n["Send it"]}, {"n": n["Empty"], "text": "x"}


def pressed(r):
    return "mousePressed" in r["input"] or "Input.insertText" in r["input"]


for wait in (60, 200):
    r = start("c", ["reply", "list"], ["ask", "peek", empty], ["page", "steal", "secret", wait], ["ask", "type", empty], secret=SECRET)
    check(f"the page moves the cursor to a password box {wait} ms after the click: nothing typed",
          r["results"][-1] == "no_focus" and "Input.insertText" not in r["input"], (r["results"], r["input"]))
r = start("c", ["reply", "list"], ["ask", "peek", empty], ["page", "steal", "empty", 200, "password"], ["ask", "type", empty], secret=SECRET)
check("the box turns into a password box after the click: nothing typed",
      r["results"][-1] == "no_focus" and "Input.insertText" not in r["input"], (r["results"], r["input"]))
fake = {"n": n["Custom"], "text": "x"}
r = start("c", ["reply", "list"], ["ask", "peek", fake], ["ask", "type", fake], secret=SECRET)
check("something that only claims to be a box: nothing typed, not even clicked",
      r["results"][-1] == "not_a_box" and not pressed(r), (r["results"], r["input"]))


def together(cases):
    """Independent page visits, a few at a time: name -> what start() gave for its steps after the list."""
    with ThreadPoolExecutor(4) as pool:
        runs = {name: pool.submit(start, "c", ["reply", "list"], *steps, secret=SECRET) for name, steps in cases.items()}
        return {name: run.result() for name, run in runs.items()}


look = ["ask", "peek", send]
click = ["ask", "click", send]
cases = {"without a look: no click": [click], "without a look: nothing typed": [["ask", "type", empty]],
         "a look at one number is no look at another": [look, ["ask", "type", empty]],
         "a new list ends an old look": [look, ["reply", "list"], click]}
for what, change in (("something slid over it", "coverNow"), ("one of its texts changed", "attr")):
    for cmd, args, where in (("click", send, "send"), ("type", empty, "empty")):
        cases[f"after the look {what}: no {cmd}"] = [["ask", "peek", args], ["page", change, where, "New"], ["ask", cmd, args]]
got = together({**cases, "twice": [look, click, click], "once": [look, click]})
for name in cases:
    check(name, got[name]["results"][-1] == "changed" and not pressed(got[name]), got[name]["results"][1:])
check("a look is good for one click only", got["twice"]["results"][1:] == ["ok", "ok", "changed"]
      and got["twice"]["input"].count("mousePressed") == 1, got["twice"]["results"][1:])
check("the mouse is moved before the look, never between the look and the press",
      got["once"]["input"] == ["mouseMoved", "mousePressed", "mouseReleased"], got["once"]["input"])

# Fix 4: what is around the button is compared inside the extension, from one look to the next and at the press.
go, on = ({"n": n[label]} for label in ("Go", "Go on"))
changes = {"the row's text": (go, ["text", "row", "Row of Bob"]), "the dialog's text": (on, ["text", "dialog", "To someone else"]),
           "what the dialog's message box holds": (on, ["value", "message", "other words"]),
           "the address, without a page load": (go, ["address", "", "https://example.org/other"]),
           "nothing": (go, None), "a box somewhere else on the page": (go, ["value", "message", "other words"])}
runs = {}
for what, (which, change) in changes.items():
    step = [["page", *change]] if change else []
    runs[f"look: {what}"] = [["reply", "peek", which], *step, ["reply", "peek", which]]
    runs[f"click: {what}"] = [["reply", "peek", which], *step, ["ask", "click", which]]
got = together(runs)
for what, (_, change) in changes.items():
    same = what in ("nothing", "a box somewhere else on the page")
    first, second = got[f"look: {what}"]["results"][1], got[f"look: {what}"]["results"][-1]
    check(f"changed between two looks: {what}: told {'the same' if same else 'not the same'}",
          first.get("same") is False and second.get("same") is same, (first.get("code"), second.get("code"), second.get("same")))
    r = got[f"click: {what}"]
    check(f"changed before the press: {what}: {'clicked' if same else 'no click'}",
          (r["results"][-1], pressed(r)) == (("ok", True) if same else ("changed", False)), r["results"][-1])
check("what the boxes hold never leaves the extension, nor the words around a button outside a popup",
      not any(w in json.dumps(got) for w in (SECRET, "Row of")), "")

# Popups: what the extension says is around the button. What the words mean is Zov's to judge (offline_webhands).
def around(which, window="normal"):
    """The popup reported for the OK button of a popup page."""
    steps = [["window", window], ["page", "popup", which], ["reply", "list"]]
    listed = start("c", *steps, secret=SECRET)["results"][-1]
    at = next((i["n"] for i in listed.get("items", []) if i["label"] == "OK"), 0)
    reply = start("c", *steps, ["reply", "peek", {"n": at}], secret=SECRET)["results"][-1]
    return reply.get("popup", reply)


ASKS = ("dialog", "alert", "modal", "tag", "popover", "fixed", "sticky", "absolute", "raised", "flexed", "row", "sealed",
        "around", "message", "navdialog",
        "slotted", "wrapper")
NONE = ("plain", "relative", "flat", "menu", "menubar", "toolbar", "navigation", "nav", "popmenu", "wrapped", "big", "body")
with ThreadPoolExecutor(4) as pool:
    pages = {which: pool.submit(around, which) for which in (*ASKS, *NONE, "biground", "huge", "long", "glued", "split",
                                                             "icon", "written", "choice", "editor", "cut")}
    pages["window"] = pool.submit(around, "plain", "popup")
    found = {which: page.result() for which, page in pages.items()}


def said(which):
    return (found[which] or {}).get("text", [])


for which in (*ASKS, "window"):
    check(f"popup: {which}: its words are reported", "Delete this?" in said(which) and found[which]["long"] is False,
          found[which])
for which in NONE:
    check(f"popup: {which}: none", found[which] is None, found[which])
check("popup: a small one inside page layout: only the small one", "Delete this?" in said("biground")
      and not any(line.startswith("Share") for line in said("biground")), found["biground"])
check("popup: a marked one over 4,000 characters says it is too long", (found["huge"] or {}).get("long") is True,
      str(found["huge"])[:100])
check("...and one under that does not", (found["long"] or {}).get("long") is False, str(found["long"])[:100])
check("popup: buttons drawn side by side keep their own words", {"OK", "Delete"} <= set(said("glued")), found["glued"])
check("popup: a word split over elements is one word", "Delete" in said("split"), found["split"])
check("popup: an icon's name counts", "Delete file" in said("icon"), found["icon"])
check("popup: a chosen value and words written around it stay out", said("choice") == ["OK"] and SECRET not in json.dumps(
    [found["choice"], found["editor"]]), [found["choice"], found["editor"]])
check("popup: more than is handed on counts as too long", (found["cut"] or {}).get("long") is True, str(found["cut"])[-200:])
check("popup: nothing you write or choose is in it", said("written") == ["OK"] and SECRET not in json.dumps(found),
      found["written"])

asked = {"n": 1}
changed = [["page", "popup", "fixed"], ["reply", "list"], ["reply", "peek", asked]]
r = start("c", *changed, ["ask", "click", asked], secret=SECRET)
check("popup: unchanged: clicked", r["results"][-1] == "ok" and pressed(r), r["results"][-1])
for which in ("fixed", "dialog"):
    r = start("c", ["page", "popup", which], ["reply", "list"], ["reply", "peek", asked], ["page", "popup", which],
              ["page", "popupText", "Delete everything?"], ["ask", "click", asked], secret=SECRET)
    check(f"popup: {which}: its words change before the click: nothing pressed",
          r["results"][-1] != "ok" and not pressed(r), r["results"][-1])
check("a browser's confirm box is never answered",
      not any("handleJavaScriptDialog" in f.read_text() for f in (ROOT / "extension").glob("*.js")), "")

shutil.rmtree(SCRATCH, ignore_errors=True)
print(f"{sum(RESULTS)}/{len(RESULTS)} passed")

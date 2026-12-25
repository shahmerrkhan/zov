// What each command does. Every check comes before the input it guards.
import { send, sleep, Fail } from './debugger.js';
import { readFrames, unseal, inFrame, onElement, entries, frameFacts, hasCursor, origin, uncovered, popupOf } from './frames.js';
import { lock, end, current, allowed, ends, front, task } from './task.js';

// Locks onto the tab, and lets go again if the permission was turned off meanwhile.
async function lockAllowed(tab) {
  await lock(tab);
  try {
    await allowed();
  } catch (failure) {
    await end();
    throw failure;
  }
}

async function list({ stop }) {
  await allowed();
  const tab = await front();
  // A page "open" put behind your tab stays the target until you switch tabs yourself, or end.
  if (!task || task.dead || ![task.tabId, task.behind].includes(tab.id)) await lockAllowed(tab);
  const t = await current();
  for (const sessionId of ['', ...t.sessions.keys()]) {
    await send(t, 'Runtime.releaseObjectGroup', { objectGroup: 'zov' }, sessionId).catch(() => {});
  }
  t.items.clear();
  t.looked = null;
  let { frames, skipped } = await readFrames(t);
  await unseal(t, frames);
  const items = [];
  const facts = await frameFacts(t, frames, stop);
  for (const frame of frames.values()) {
    try {
      const at = await origin(t, frames, frame);
      const array = await inFrame(t, frame, 'collect');
      for (const objectId of await entries(t, frame.sessionId, array)) {
        const seen = await onElement(t, frame.sessionId, objectId, 'describe');
        if (!seen.point || !await uncovered(t, frames, frame, at.x + seen.point.x, at.y + seen.point.y)) continue;
        const n = items.length + 1;
        t.items.set(n, { frameId: frame.id, sessionId: frame.sessionId, objectId, role: seen.role, label: seen.label,
          words: wording(seen) });
        items.push({ n, role: seen.role, label: seen.label, filled: seen.filled, input: seen.input, texts: seen.texts, unread: seen.unread,
          full: seen.full, frame: facts.index.get(frame.id) });
      }
    } catch (failure) {
      if (failure.code !== 'covered') skipped += 1; // a box that is off screen is not "unreadable"
    }
  }
  t.listed = items.length;
  return { items, skipped, frames: facts.frames };
}

// All that an item said about itself, to tell whether any of it changed.
const wording = (seen) => JSON.stringify([seen.input, seen.texts, seen.full, seen.unread]);

// Number n, only if it is still the same thing and really on top at the spot we would click.
async function locate(t, n) {
  const item = t.items.get(n);
  if (!item) throw new Fail(n <= t.listed ? 'gone' : 'no_number');
  const { frames } = await readFrames(t);
  await unseal(t, frames);
  let seen;
  try {
    seen = await onElement(t, item.sessionId, item.objectId, 'describe');
  } catch {
    throw new Fail('gone');
  }
  if (!seen.connected || seen.role !== item.role || seen.label !== item.label || wording(seen) !== item.words) {
    throw new Fail('gone');
  }
  if (!seen.point) throw new Fail('covered');
  const frame = frames.get(item.frameId);
  if (!frame) throw new Fail('gone');
  const at = await origin(t, frames, frame);
  const x = at.x + seen.point.x, y = at.y + seen.point.y;
  if (!await uncovered(t, frames, frame, x, y)) throw new Fail('covered');
  return { item, x, y, local: seen.point, frames, frame };
}

// Mouse input, stopping if the page answers it with a pop-up question.
async function mouse(t, events) {
  const dialog = new Promise((done) => { t.onDialog = () => done('dialog'); });
  const sent = (async () => {
    for (const event of events) await send(t, 'Input.dispatchMouseEvent', event);
  })();
  sent.catch(() => {});
  if (await Promise.race([sent, dialog]) === 'dialog' || t.dialog) throw new Fail('dialog');
  t.onDialog = null;
}

// A window a page opened without tabs or address bar: all of it is a popup.
const popupWindow = async (t) => (await chrome.windows.get((await chrome.tabs.get(t.tabId)).windowId)).type === 'popup';

// What is at the spot right now. `state` is everything Zov judges, the addresses, and the words and
// boxes around the item, to notice when any of it changes. It stays here.
async function look(t, { item, x, y, local, frames, frame }) {
  let seen, under, around, addresses, popup;
  try {
    seen = await onElement(t, item.sessionId, item.objectId, 'describe');
    under = await onElement(t, item.sessionId, item.objectId, 'under', local.x, local.y);
    around = await onElement(t, item.sessionId, item.objectId, 'around');
    addresses = [await inFrame(t, frames.get(t.main), 'address'), await inFrame(t, frame, 'address')];
    popup = await popupOf(t, frames, item, frame, await popupWindow(t));
  } catch {
    throw new Fail('gone');
  }
  const at = await origin(t, frames, frame);
  const still = Math.abs(at.x + local.x - x) < 1 && Math.abs(at.y + local.y - y) < 1; // its frame didn't move
  under.uncovered = still && await uncovered(t, frames, frame, x, y);
  return { seen, under, popup, state: JSON.stringify([seen.connected, seen.role, seen.label, wording(seen), under,
    around, addresses, popup]) };
}

// Moves the mouse to number n, lets hover effects happen, then says what is there now. No click.
const darkIds = (frames) => [...frames.values()].filter((frame) => frame.dark).map((frame) => frame.id);

async function peek({ n, stop }) {
  const t = await current();
  const before = t.looked;
  t.looked = null;
  const spot = await locate(t, n);
  await mouse(t, [{ type: 'mouseMoved', x: spot.x, y: spot.y }]);
  await sleep(150);
  await unseal(t, spot.frames); // the mouse may have made the page draw something new
  const { seen, under, popup, state } = await look(t, spot);
  const facts = await frameFacts(t, spot.frames, stop);
  t.looked = { n, spot, state, dark: darkIds(spot.frames), when: Date.now() };
  const { frame, item } = spot;
  const opensTab = await onElement(t, item.sessionId, item.objectId, 'opensTab');
  return { opens_tab: opensTab, role: seen.role, label: seen.label, filled: seen.filled, input: seen.input, texts: seen.texts,
    full: seen.full, unread: seen.unread, same: before?.n === n && before.state === state, under, popup, frame: facts.index.get(frame.id), frames: facts.frames };
}

// The spot Zov has just looked at and judged, and only while nothing there has changed since.
// Every click goes through here, right before the button goes down; the mouse is already there.
function looked(t, n) {
  if (!t.items.has(n)) throw new Fail(n <= t.listed ? 'gone' : 'no_number');
  if (t.looked?.n !== n || Date.now() - t.looked.when > 10000) throw new Fail('changed');
  return t.looked.spot;
}

async function judged(t, n) {
  looked(t, n);
  const last = t.looked;
  t.looked = null; // one look, one click
  await unseal(t, last.spot.frames);
  if (darkIds(last.spot.frames).some((id) => !last.dark.includes(id))) throw new Fail('changed');
  if ((await look(t, last.spot)).state !== last.state) throw new Fail('changed');
}

const press = (t, x, y, modifiers = 0) => mouse(t, ['mousePressed', 'mouseReleased']
  .map((type) => ({ type, x, y, modifiers, button: 'left', clickCount: 1 })));

// Clicks, and if the click opens a tab in front of the user, puts their tab straight back. Only a
// click the locked page itself answered by opening something (or our own Ctrl+click) counts, so a
// tab the user opens at that moment is left alone. (The new tab's "opener" can't be used: Chrome
// names whichever tab is in front, not the one that opened it.)
async function clickKeepingPlace(t, x, y, newTabLink) {
  const front = new Map((await chrome.tabs.query({ active: true })).map((tab) => [tab.windowId, tab.id]));
  const focused = (await chrome.windows.getAll()).find((w) => w.focused);
  const made = new Map();
  const ours = () => newTabLink || t.opened;
  const back = async (tabId) => {
    const windowId = made.get(tabId);
    if (windowId === undefined || !ours()) return;
    if (front.has(windowId)) await chrome.tabs.update(front.get(windowId), { active: true }).catch(() => {});
    else if (focused) await chrome.windows.update(focused.id, { focused: true }).catch(() => {});
  };
  const sweep = async () => {
    for (const tab of await chrome.tabs.query({ active: true })) await back(tab.id);
  };
  const created = (tab) => {
    made.set(tab.id, tab.windowId);
    if (tab.active) back(tab.id);
  };
  const activated = ({ tabId }) => back(tabId);
  t.opened = false;
  t.onOpened = sweep;
  chrome.tabs.onCreated.addListener(created);
  chrome.tabs.onActivated.addListener(activated);
  try {
    await press(t, x, y, newTabLink ? 2 : 0); // 2 = Ctrl: opens behind
    await sleep(800);
    await sweep();
  } finally {
    chrome.tabs.onCreated.removeListener(created);
    chrome.tabs.onActivated.removeListener(activated);
    t.onOpened = null;
  }
  const opened = ours() ? [...made.values()] : [];
  return { new_tab: opened.length > 0, new_window: opened.some((id) => !front.has(id)) };
}

async function click({ n }) {
  const t = await current();
  const { item, x, y } = looked(t, n);
  if (item.role === 'dropdown') throw new Fail('dropdown');
  if (item.role === 'file picker') throw new Fail('file_picker');
  const newTabLink = await onElement(t, item.sessionId, item.objectId, 'opensTab');
  t.fileAsked = false;
  await judged(t, n);
  const result = await clickKeepingPlace(t, x, y, newTabLink);
  if (t.fileAsked) throw new Fail('file_asked');
  return { role: item.role, ...result };
}

const plain = (s) => s.replace(/\u00a0/g, ' ').replace(/\n+$/, '');

// Adds text after what the box holds. If that can't be done without wiping, nothing is typed.
async function type({ n, text }) {
  const t = await current();
  const { item, x, y, frames, frame } = looked(t, n);
  if (item.role === 'password box') throw new Fail('password');
  if (item.role !== 'text box') throw new Fail('not_a_box');
  const ask = (operation) => onElement(t, item.sessionId, item.objectId, operation);
  const before = await ask('box');
  if (!before.usable) throw new Fail('not_a_box');
  if (!before.cursor) throw new Fail('cannot_append'); // known before the box is even clicked
  const old = before.value;
  const gap = old && !/\s$/.test(old) && !/^\s/.test(text) ? ' ' : '';
  if (before.max !== null && old.length + gap.length + text.length > before.max) throw new Fail('too_long');
  await judged(t, n);
  await press(t, x, y);
  await sleep(150);
  const where = await ask('toEnd');
  if (where === 'no_focus') throw new Fail('no_focus');
  await sleep(80); // a page that selects everything on focus does it about now
  if (where === 'moved' && !await ask('atEnd')) throw new Fail('cannot_append');
  if ((await ask('box')).value !== old) throw new Fail('cannot_append');
  // The very last thing: the page may have moved the cursor meanwhile, to a password box for example.
  if (!await hasCursor(t, frames, item, frame)) throw new Fail('no_focus');
  await send(t, 'Input.insertText', { text: gap + text }, item.sessionId);
  await sleep(150);
  if (plain((await ask('box')).value) !== plain(old + gap + text)) throw new Fail('changed_box');
  return { role: item.role };
}

async function scrollState(t) {
  const { frames } = await readFrames(t);
  const states = [];
  for (const frame of frames.values()) states.push(await inFrame(t, frame, 'scrollState').catch(() => ''));
  return states.join(';');
}

async function scroll({ direction }) {
  const t = await current();
  const { cssVisualViewport: view } = await send(t, 'Page.getLayoutMetrics');
  await unseal(t, (await readFrames(t)).frames);
  const before = await scrollState(t);
  await send(t, 'Input.dispatchMouseEvent', { type: 'mouseWheel', x: view.clientWidth / 2, y: view.clientHeight / 2,
    deltaX: 0, deltaY: view.clientHeight * (direction === 'down' ? 0.8 : -0.8) });
  let last = before;
  for (let i = 0; i < 20; i += 1) {
    await sleep(150);
    const now = await scrollState(t);
    if (now !== before && now === last) return {};
    last = now;
  }
  if (last === before) throw new Fail('no_scroll');
  return {};
}

// A new tab behind the one the user is looking at, and that becomes the locked tab.
async function open({ url }) {
  const before = ends;
  await allowed();
  if (task?.dialog && !task.dead) throw new Fail('dialog');
  const { id: inFront, windowId } = await front();
  const tab = await chrome.tabs.create({ windowId, url, active: false });
  for (let i = 0; i < 100; i += 1) {
    await sleep(150);
    const { status } = await chrome.tabs.get(tab.id);
    await allowed(); // you may have turned it off while the page loaded
    if (ends !== before) throw new Fail('no_list'); // Esc, or Zov went away: the new tab isn't taken
    if (status === 'complete') {
      await lockAllowed(tab);
      task.behind = inFront;
      return {};
    }
  }
  throw new Fail('load_failed');
}

export const actions = { list, click, type, scroll, open, end: async () => { await end(); return {}; }, peek };

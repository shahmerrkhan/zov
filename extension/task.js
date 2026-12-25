// The locked tab: which one it is, what each number points to, and what happens to them.
import { send, sleep, Fail } from './debugger.js';
import { isAllowed, setAllowed } from './permission.js';

export let task = null;

let cancelled = () => {};
// Told when the user presses Cancel on the browser's debugging bar.
export const onUserCancels = (handler) => { cancelled = handler; };

let changed = () => {};
// Told when the locked page loads again or its address changes: its numbers mean nothing then.
export const onPageChanges = (handler) => { changed = handler; };

function pageChanged(t) {
  t.items.clear();
  changed();
}

async function prepare(t, sessionId) {
  await send(t, 'Page.enable', {}, sessionId);
  await send(t, 'DOM.enable', {}, sessionId);
  // A hidden tab ignores the mouse unless the page is told it is in front.
  await send(t, 'Emulation.setFocusEmulationEnabled', { enabled: true }, sessionId);
  await send(t, 'Page.setInterceptFileChooserDialog', { enabled: true }, sessionId);
  await send(t, 'Target.setAutoAttach', { autoAttach: true, waitForDebuggerOnStart: false, flatten: true }, sessionId);
}

// Counts every letting go, so that work begun before one can tell and stop.
export let ends = 0;

export async function end() {
  ends += 1;
  const old = task;
  task = null;
  if (old && !old.dead) await chrome.debugger.detach({ tabId: old.tabId }).catch(() => {});
}

export async function lock(tab) {
  const before = ends + 1; // its own letting go, on the next line
  await end();
  try {
    await chrome.debugger.attach({ tabId: tab.id }, '1.3');
  } catch {
    throw new Fail('cannot_debug');
  }
  if (ends !== before) { // let go meanwhile: it stays let go
    await chrome.debugger.detach({ tabId: tab.id }).catch(() => {});
    throw new Fail('no_list');
  }
  task = { tabId: tab.id, behind: null, main: null, windowId: tab.windowId, sessions: new Map(), items: new Map(), listed: 0, looked: null,
    dead: null, dialog: false, onDialog: null, fileAsked: false, opened: false, onOpened: null };
  try {
    await send(task, 'DOM.getDocument', { depth: 0 });
    await prepare(task, '');
    task.main ??= (await send(task, 'Page.getFrameTree')).frameTree.frame.id;
  } catch {
    await end();
    throw new Fail('cannot_debug');
  }
  await sleep(300); // boxes from other sites attach just after
  if (ends !== before) throw new Fail('no_list');
}

export async function allowed() {
  if (!await isAllowed()) throw new Fail('not_allowed');
}

// The listed tab, only if it is still there and you have allowed Zov. Never picks another tab.
export async function current() {
  if (task && !task.dead) await chrome.tabs.get(task.tabId).catch(() => { task.dead = 'tab_closed'; });
  if (task?.dead) throw new Fail(task.dead);
  await allowed();
  if (!task) throw new Fail('no_list');
  if (task.dialog) throw new Fail('dialog');
  return task;
}

// The tab in front of you, in the browser window you used last.
export async function front() {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  if (!tab) throw new Fail('no_tab');
  return tab;
}

chrome.debugger.onEvent.addListener((source, method, params) => {
  const t = task;
  if (!t || source.tabId !== t.tabId) return;
  if (method === 'Target.attachedToTarget' && params.targetInfo.type === 'iframe') {
    t.sessions.set(params.sessionId, true);
    prepare(t, params.sessionId).catch(() => {});
  } else if (method === 'Target.detachedFromTarget') {
    t.sessions.delete(params.sessionId);
  } else if (method === 'Page.javascriptDialogOpening') {
    t.dialog = true;
    t.onDialog?.();
  } else if (method === 'Page.javascriptDialogClosed') {
    t.dialog = false;
  } else if (method === 'Page.windowOpen') {
    t.opened = true;
    t.onOpened?.();
  } else if (method === 'Page.fileChooserOpened') {
    t.fileAsked = true;
  } else if (method === 'Page.frameNavigated') {
    if (!source.sessionId && !params.frame.parentId) {
      t.main = params.frame.id;
      pageChanged(t);
    } else for (const [n, item] of t.items) if (item.frameId === params.frame.id) t.items.delete(n);
  } else if (method === 'Page.navigatedWithinDocument') {
    if (!source.sessionId && params.frameId === t.main) pageChanged(t);
  }
});

// Cancel on the debugging bar is your stop button: it turns the permission off. A closed tab doesn't.
chrome.debugger.onDetach.addListener(async (source, reason) => {
  if (task && source.tabId === task.tabId) task.dead = reason === 'target_closed' ? 'tab_closed' : 'detached';
  if (reason !== 'canceled_by_user') return;
  await setAllowed(false);
  cancelled();
});

chrome.tabs.onRemoved.addListener((tabId) => {
  if (!task || tabId !== task.tabId) return;
  task.dead = 'tab_closed';
});

// Zov hands. Takes commands from Zov through the relay and answers with a result code.
// Nothing read from a page is stored, logged or sent anywhere but back to Zov on this computer.
import { actions } from './actions.js';
import { Fail } from './debugger.js';
import { isAllowed, onUserClicks, setAllowed, showBadge } from './permission.js';
import { end, onPageChanges, onUserCancels } from './task.js';

const HOST = 'com.zov.hands';
let port = null;

function connect() {
  if (port) return;
  port = chrome.runtime.connectNative(HOST);
  port.onMessage.addListener(async ({ id, cmd, args }) => {
    const own = port;
    let reply;
    try {
      if (!Object.hasOwn(actions, cmd)) throw new Fail('bad_command');
      reply = { id, ok: true, ...await actions[cmd](args || {}) };
    } catch (failure) {
      reply = { id, ok: false, code: failure instanceof Fail ? failure.code : 'error' };
    }
    try { own.postMessage(reply); } catch { /* Zov or the relay went away meanwhile */ }
  });
  port.onDisconnect.addListener(() => {
    void chrome.runtime.lastError;
    port = null;
    end(); // no relay: let go of the tab. The permission stays.
    setTimeout(connect, 3000);
  });
  port.postMessage({ role: 'browser', browser: /\bOPR\//.test(navigator.userAgent) ? 'opera' : 'chrome' });
}

function tell(message) {
  try { port?.postMessage(message); } catch { /* the relay went away meanwhile */ }
}

// The only way in, and the way out. Zov shows that it heard, so a click with no message in its bubble
// means Zov isn't there. One click at a time, so two quick ones can't both read the same state.
let clicks = Promise.resolve();
onUserClicks(() => {
  clicks = clicks.then(async () => {
    connect();
    const on = !await isAllowed();
    await setAllowed(on);
    await end();
    tell({ event: on ? 'allowed' : 'off' });
  }).catch(() => {});
});
onUserCancels(() => tell({ event: 'off' }));
onPageChanges(() => tell({ event: 'changed' }));

// Listening for these wakes the extension when the browser starts.
chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);
connect();
showBadge();

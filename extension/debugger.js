// The one way commands reach the locked tab: the debugger, with a time limit on every call.
export class Fail extends Error {
  constructor(code) { super(code); this.code = code; }
}

export const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

export async function send(task, method, params = {}, sessionId = '', limit = 8000) {
  const target = sessionId ? { tabId: task.tabId, sessionId } : { tabId: task.tabId };
  let timer;
  const late = new Promise((_, no) => { timer = setTimeout(() => no(new Fail('no_answer')), limit); });
  try {
    return await Promise.race([chrome.debugger.sendCommand(target, method, params), late]);
  } finally {
    clearTimeout(timer);
  }
}

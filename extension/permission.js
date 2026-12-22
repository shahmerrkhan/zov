// The permission rule, all in one place: who allows, and for how long.
//
// Who: only a click on the Zov icon, or its keyboard shortcut, in the browser. No message from Zov
//      can grant it. How long: until you click again, or press Cancel on the browser's debugging bar.
//      Saved in this browser profile's extension storage, so it survives a browser or Zov restart.
const KEY = 'allowed';

export async function isAllowed() {
  return (await chrome.storage.local.get(KEY))[KEY] === true;
}

export async function showBadge() {
  await chrome.action.setBadgeText({ text: await isAllowed() ? 'ON' : '' });
}

export async function setAllowed(on) {
  if (on) await chrome.storage.local.set({ [KEY]: true });
  else await chrome.storage.local.remove(KEY);
  await showBadge();
}

export const onUserClicks = (handler) => chrome.action.onClicked.addListener(handler);

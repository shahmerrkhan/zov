// The page's frames, including boxes from other sites (each of those has its own debugger session),
// and where each one sits in the tab's view.
import { pageAgent } from './page.js';
import { send, Fail } from './debugger.js';

const AGENT = `(${pageAgent})`;

export async function readFrames(task) {
  const frames = new Map();
  let skipped = 0;
  for (const sessionId of ['', ...task.sessions.keys()]) {
    try {
      const { frameTree } = await send(task, 'Page.getFrameTree', {}, sessionId);
      const walk = (node, root) => {
        const { id, parentId, url, urlFragment } = node.frame;
        frames.set(id, { id, sessionId, parentId: parentId || null, root, url: `${url || ''}${urlFragment || ''}` });
        (node.childFrames || []).forEach((child) => walk(child, false));
      };
      walk(frameTree, true);
    } catch { skipped += 1; }
  }
  return { frames, skipped };
}

// The frame's isolated world, made once per command.
export async function world(task, frame) {
  if (!frame.context) {
    const made = await send(task, 'Page.createIsolatedWorld', { frameId: frame.id, worldName: 'zov' }, frame.sessionId);
    frame.context = made.executionContextId;
  }
  return frame.context;
}

export async function inFrame(task, frame, operation, x = null) {
  const asObject = operation === 'collect' || operation === 'frameBoxes';
  const reply = await send(task, 'Runtime.evaluate', { contextId: await world(task, frame),
    expression: `${AGENT}(null, ${JSON.stringify(operation)}, ${JSON.stringify(x)})`, returnByValue: !asObject,
    objectGroup: 'zov' }, frame.sessionId);
  if (reply.exceptionDetails) throw new Fail('error');
  return asObject ? reply.result.objectId : reply.result.value;
}

// The elements of an array held in the page, one remote object each.
export async function entries(task, sessionId, objectId) {
  const { result } = await send(task, 'Runtime.getProperties', { objectId, ownProperties: true }, sessionId);
  return result.filter((entry) => /^\d+$/.test(entry.name)).map((entry) => entry.value.objectId);
}

// Hands our world every sealed part (closed shadow root) of these frames, which no script can reach by
// itself. The debugger's flat snapshot names a node in each; it has no limit on how deep a page is nested.
// A frame whose sealed parts can't all be had is marked `dark`: it counts as not read.
const KEEP = `function (...nodes) {
  for (const node of nodes) {
    const root = node.getRootNode();
    if (root !== node && root.host) (globalThis.zovSealed ??= new WeakMap()).set(root.host, root);
  }
}`;

async function keep(task, frame, nodes, strings) {
  const { index = [], value = [] } = nodes.shadowRootType || {};
  const pseudo = new Set(nodes.pseudoType?.index);
  const under = new Map(); // a few nodes for each place a sealed part has something in
  index.forEach((i, k) => {
    if (strings[value[k]] !== 'closed' || pseudo.has(i)) return;
    const some = under.get(nodes.parentIndex[i]) || [];
    if (some.length < 3) under.set(nodes.parentIndex[i], [...some, nodes.backendNodeId[i]]);
  });
  const places = [...under.values()];
  if (!places.length) return;
  if (places.length > 20000) throw new Fail('error');
  const executionContextId = await world(task, frame);
  // The page may have redrawn one meanwhile: then another from the same place does.
  const one = async (ids) => {
    for (const backendNodeId of ids) {
      try {
        const { object } = await send(task, 'DOM.resolveNode',
          { backendNodeId, executionContextId, objectGroup: 'zov' }, frame.sessionId);
        return object.objectId;
      } catch { /* try the next */ }
    }
    throw new Fail('error');
  };
  for (let from = 0; from < places.length; from += 200) {
    const found = await Promise.all(places.slice(from, from + 200).map(one));
    const reply = await send(task, 'Runtime.callFunctionOn', { objectId: found[0], functionDeclaration: KEEP,
      arguments: found.map((objectId) => ({ objectId })) }, frame.sessionId);
    if (reply.exceptionDetails) throw new Fail('error');
  }
}

export async function unseal(task, frames) {
  const read = new Set();
  for (const sessionId of new Set([...frames.values()].map((frame) => frame.sessionId))) {
    try {
      const { documents, strings } = await send(task, 'DOMSnapshot.captureSnapshot', { computedStyles: [] }, sessionId);
      for (const { frameId, nodes } of documents) {
        const frame = frames.get(strings[frameId]);
        if (!frame || frame.sessionId !== sessionId) continue;
        await keep(task, frame, nodes, strings).then(() => read.add(frame.id), () => {});
      }
    } catch { /* none of its frames counts as read */ }
  }
  for (const frame of frames.values()) frame.dark = !read.has(frame.id);
}

// What each frame says it is: address, title, asked-for fields, and whether the page shows it. A frame that can't be read, or a
// frame box on a page with no frame read behind it, is listed with read: false.
export async function frameFacts(task, frames, stop) {
  const facts = [];
  const index = new Map();
  const unread = [];
  const drawn = new Map();
  const rules = new Map(); // per frame: the password rule's two yes/nos
  for (const frame of frames.values()) {
    const fact = { url: frame.url.slice(0, 2000), title: '', fields: [], read: !frame.dark, shown: true, parent: null };
    const at = facts.push(fact) - 1;
    index.set(frame.id, at);
    try {
      const { result } = await send(task, 'Runtime.evaluate',
        { contextId: await world(task, frame), expression: 'document.title', returnByValue: true }, frame.sessionId);
      fact.title = String(result.value ?? '').slice(0, 500);
      fact.fields = await inFrame(task, frame, 'fields', stop);
      rules.set(frame.id, await inFrame(task, frame, 'passwordRule'));
      for (const objectId of await entries(task, frame.sessionId, await inFrame(task, frame, 'frameBoxes'))) {
        const { node } = await send(task, 'DOM.describeNode', { objectId }, frame.sessionId);
        const shown = await onElement(task, frame.sessionId, objectId, 'drawn');
        drawn.set(node.frameId, shown);
        if (frames.has(node.frameId)) continue;
        const src = node.attributes?.indexOf('src') ?? -1;
        unread.push({ url: src < 0 ? '' : String(node.attributes[src + 1]).slice(0, 2000), title: '', fields: [],
          read: false, shown, parent: at });
      }
    } catch {
      fact.read = false;
    }
  }
  for (const frame of frames.values()) {
    const fact = facts[index.get(frame.id)];
    fact.parent = index.get(frame.parentId) ?? null;
    fact.shown = drawn.get(frame.id) ?? true; // not known: treated as shown
  }
  // The word may be in one frame and the box in another. A frame the page doesn't show counts for neither.
  const onShow = (frame) => !frame || (drawn.get(frame.id) !== false && onShow(frames.get(frame.parentId)));
  const seen = [...frames.values()].filter(onShow).map((frame) => rules.get(frame.id));
  if (facts.length) facts[0].password_page = seen.some((r) => r?.word) && seen.some((r) => r?.box);
  return { frames: [...facts, ...unread], index };
}

export async function onElement(task, sessionId, objectId, operation, x, y) {
  const reply = await send(task, 'Runtime.callFunctionOn', { objectId, returnByValue: true,
    functionDeclaration: `function (operation, x, y) { return ${AGENT}(this, operation, x, y); }`,
    arguments: [{ value: operation }, { value: x ?? null }, { value: y ?? null }] }, sessionId);
  if (reply.exceptionDetails) throw new Fail('error');
  return reply.result.value;
}

async function owner(task, frames, frame) {
  const parent = frames.get(frame.parentId);
  if (!parent) throw new Fail('covered');
  const { backendNodeId } = await send(task, 'DOM.getFrameOwner', { frameId: frame.id }, parent.sessionId);
  return { parent, backendNodeId };
}

// Where the frame's own view starts, in the tab's view. Refuses a turned or resized box.
export async function origin(task, frames, frame) {
  if (!frame.parentId && frame.sessionId === '') return { x: 0, y: 0 };
  const { parent, backendNodeId } = await owner(task, frames, frame);
  const { model } = await send(task, 'DOM.getBoxModel', { backendNodeId }, parent.sessionId);
  const [x1, y1, x2, y2, x3] = model.content;
  if (Math.abs(y1 - y2) > 0.5 || Math.abs(x2 - x3) > 0.5 || x2 <= x1) throw new Fail('covered');
  const { result } = await send(task, 'Runtime.evaluate',
    { contextId: await world(task, frame), expression: 'innerWidth', returnByValue: true }, frame.sessionId);
  if (Math.abs(x2 - x1 - result.value) > 2) throw new Fail('covered');
  const root = [...frames.values()].find((f) => f.sessionId === parent.sessionId && f.root);
  const base = parent.sessionId === '' ? { x: 0, y: 0 } : await origin(task, frames, root);
  return { x: base.x + x1, y: base.y + y1 };
}

// Is the cursor in this element, and in its frame, all the way up? Typed text goes where the cursor is.
export async function hasCursor(task, frames, { sessionId, objectId }, frame) {
  if (!await onElement(task, sessionId, objectId, 'focused')) return false;
  for (let child = frame; child.parentId || child.sessionId !== ''; ) {
    const { parent, backendNodeId } = await owner(task, frames, child);
    const { object } = await send(task, 'DOM.resolveNode',
      { backendNodeId, executionContextId: await world(task, parent), objectGroup: 'zov' }, parent.sessionId);
    if (!await onElement(task, parent.sessionId, object.objectId, 'focused')) return false;
    child = parent;
  }
  return true;
}

// Is this spot of the tab's view really showing this frame, all the way up?
export async function uncovered(task, frames, frame, x, y) {
  for (let child = frame; child.parentId || child.sessionId !== ''; ) {
    const { parent, backendNodeId } = await owner(task, frames, child);
    const at = await origin(task, frames, parent);
    const { object } = await send(task, 'DOM.resolveNode',
      { backendNodeId, executionContextId: await world(task, parent), objectGroup: 'zov' }, parent.sessionId);
    if (!await onElement(task, parent.sessionId, object.objectId, 'hits', x - at.x, y - at.y)) return false;
    child = parent;
  }
  return true;
}

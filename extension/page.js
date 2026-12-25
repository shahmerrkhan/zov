// Everything that runs against a page. It is sent over the debugger into an isolated world (the
// page's own scripts can't see or change it) and leaves nothing behind. It must be self-contained.
export function pageAgent(element, operation, x, y) {
  const NATIVE = 'a[href],button,input,select,textarea,summary';
  const ROLES = 'button,link,checkbox,radio,tab,menuitem,menuitemcheckbox,menuitemradio,option,switch,'
    + 'combobox,textbox,searchbox,treeitem';
  const BY_ARIA = { button: 'button', link: 'link', checkbox: 'checkbox', radio: 'radio button', tab: 'tab',
    menuitem: 'menu item', menuitemcheckbox: 'menu item', menuitemradio: 'menu item', option: 'option',
    switch: 'switch' }; // claiming to be a text box doesn't make it one: only something you can write in is
  const TYPED = ['', 'text', 'search', 'email', 'url', 'tel', 'number'];
  // What these hold is yours, not the page's: it is never among the words reported.
  // (A real button or link that only claims to be a box holds the page's words, and those count.)
  const claims = (...roles) => roles.map((r) => `[role=${r}]:not(button):not(summary):not(a)`).join(',');
  const BOXES = `input,textarea,select,[contenteditable]:not([contenteditable="false"]),${
    claims('textbox', 'searchbox')},[role=combobox]`;
  const up = (node) => node.assignedSlot || node.parentNode || node.host;

  const editable = (el) => el.isContentEditable && !(el.parentElement && el.parentElement.isContentEditable);
  const kind = (el) => (el.getAttribute('type') || '').toLowerCase();
  const masked = (el) => getComputedStyle(el).webkitTextSecurity !== 'none' && el.matches('input,textarea');

  function role(el) {
    const tag = el.localName;
    if (tag === 'input') {
      if (kind(el) === 'password' || masked(el)) return 'password box';
      if (kind(el) === 'file') return 'file picker';
      if (kind(el) === 'checkbox') return 'checkbox';
      if (kind(el) === 'radio') return 'radio button';
      if (['button', 'submit', 'reset', 'image'].includes(kind(el))) return 'button';
      return TYPED.includes(kind(el)) ? 'text box' : 'clickable';
    }
    if (tag === 'textarea') return masked(el) ? 'password box' : 'text box';
    if (tag === 'select') return 'dropdown';
    if (tag === 'label' && el.control && el.control.type === 'file') return 'file picker';
    if (editable(el)) return 'text box';
    const aria = BY_ARIA[el.getAttribute('role')];
    if (aria) return aria;
    if (tag === 'a' && el.hasAttribute('href')) return 'link';
    return tag === 'button' || tag === 'summary' ? 'button' : 'clickable';
  }

  const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
  const holds = (el) => el.matches(BOXES) || el.isContentEditable;

  // Inside something being written in: every word there may be typed.
  function typed(el) {
    for (let node = up(el); node; node = up(node)) {
      if (node.nodeType === 1 && (node.isContentEditable
        || node.matches(claims('textbox', 'searchbox')))) return true;
    }
    return false;
  }

  // The words in an element, leaving out every box. `drawn` leaves out what the page hides too.
  function words(el, drawn) {
    if (holds(el) || typed(el)) return '';
    if (!el.querySelector(BOXES)) return (drawn ? el.innerText : el.textContent) || '';
    let out = '';
    for (const node of el.childNodes) {
      if (node.nodeType === 3) out += node.textContent;
      if (node.nodeType !== 1) continue;
      const style = drawn && getComputedStyle(node);
      if (!style || (style.display !== 'none' && style.visibility !== 'hidden')) out += ` ${words(node, drawn)} `;
    }
    return out;
  }

  const referenced = (el, attribute) => (el.getAttribute(attribute) || '').split(/\s+/)
    .map((id) => id && el.getRootNode().getElementById?.(id)).filter(Boolean)
    .map((node) => words(node, false)).join(' ');
  const labelled = (el) => (el.labels ? [...el.labels].map((l) => words(l, true)).join(' ') : '');
  const pictured = (el) => (holds(el) ? '' : el.querySelector('img[alt]')?.alt);

  // The name shown for an item, uncut.
  function name(el) {
    if (typed(el)) return '';
    const text = clean(el.getAttribute('aria-label')) || clean(referenced(el, 'aria-labelledby'))
      || clean(labelled(el)) || clean(el.getAttribute('alt')) || clean(el.getAttribute('placeholder'))
      || clean(el.getAttribute('title'));
    if (text) return text;
    const what = role(el);
    if (what === 'text box' || what === 'password box' || what === 'dropdown') return clean(el.getAttribute('name'));
    if (el.localName === 'input') return clean(['button', 'submit', 'reset'].includes(kind(el)) ? el.value : el.name);
    return clean(words(el, true)) || clean(pictured(el));
  }

  // Words the page draws around an element from its style sheet, not from its text.
  function drawnBy(el) {
    return ['::before', '::after'].flatMap((side) => ((getComputedStyle(el, side).content || '')
      .match(/"(?:[^"\\]|\\.)*"/g) || []).map((s) => s.slice(1, -1).replace(/\\(.)/g, '$1')));
  }

  // ...left out when a box is inside: some pages keep a copy of what you type there (`unread` tells).
  const styled = (el) => (holds(el) || el.querySelector(BOXES) ? [] : drawnBy(el));
  const mirrors = (root) => Boolean(root.querySelector(BOXES)); // a component with a box may do the same

  // The words inside a web component, which the element's own text leaves out. Never what a box holds.
  function component(root) {
    if (mirrors(root)) return '';
    let out = '';
    for (const node of root.childNodes) {
      if (node.nodeType === 3) out += node.textContent;
      if (node.nodeType !== 1 || ['style', 'script'].includes(node.localName) || holds(node)) continue;
      out += ` ${component(node)} ${node.shadowRoot ? component(node.shadowRoot) : ''} `;
    }
    return out;
  }

  // Names of the icons and pictures inside an item, and the words only the eye finds there.
  function inner(el) {
    if (holds(el)) return '';
    const found = [...styled(el), el.shadowRoot ? component(el.shadowRoot) : ''];
    for (const root of [el, el.shadowRoot]) {
      for (const node of root ? everything(root) : []) {
        if (typed(node)) continue;
        found.push(...styled(node), node.shadowRoot && !holds(node) ? component(node.shadowRoot) : '');
        found.push(node.getAttribute('aria-label'), node.getAttribute('title'),
          node.localName === 'img' ? node.getAttribute('alt') : '',
          node.localName === 'title' ? node.textContent : '');
      }
    }
    return [...new Set(found.map(clean).filter(Boolean))].join(' ');
  }

  // A label presses the control it stands for, even one the page hides: that one's words count too.
  function behind(el) {
    const control = el.closest('label')?.control;
    if (!control || control === el) return '';
    const button = control.localName === 'input' && ['button', 'submit', 'reset', 'image'].includes(kind(control));
    return [name(control), words(control, false), inner(control), control.getAttribute('title'), control.getAttribute('name'),
      button ? control.getAttribute('value') || kind(control) : ''].join(' ');
  }

  // What a homemade dropdown shows. Only for judging: it is no part of the name.
  const shown = (el) => [el, ...everything(el)].filter((node) => node.getAttribute('role') === 'combobox'
    && !node.isContentEditable && !node.matches('input,textarea,select')).map(component).join(' ');

  // Are there words here that Zov doesn't get to judge? They sit where typed text may be too, or where no
  // extension can look. Zov asks before it presses such a thing.
  function unread(el) {
    if (el.matches('input,textarea,select') || el.isContentEditable) return false;
    return [el, ...everything(el)].some((node) => (node.matches(claims('textbox', 'searchbox')) && !node.isContentEditable
        && !node.matches('input,textarea'))
      || (node.shadowRoot && mirrors(node.shadowRoot))
      || (!holds(node) && node.querySelector(BOXES) && drawnBy(node).some((s) => clean(s)))
      || (node.localName.includes('-') && !node.shadowRoot && !node.childNodes.length));
  }

  // Every text an item carries, kind by kind.
  function texts(el) {
    const all = typed(el) ? {} : {
      label: [el.getAttribute('aria-label'), referenced(el, 'aria-labelledby'), labelled(el),
        el.getAttribute('placeholder')].join(' '),
      visible: words(el, true),
      title: el.getAttribute('title'),
      // A button-type input's value is the words on the button. No other value is ever read out.
      value: el.localName === 'input' && ['button', 'submit', 'reset', 'image'].includes(kind(el))
        ? el.getAttribute('value') : '',
      alt: el.getAttribute('alt'),
      name: el.getAttribute('name'),
      description: `${el.getAttribute('aria-description') || ''} ${referenced(el, 'aria-describedby')} ${behind(el)} ${shown(el)}`,
      inner: inner(el),
    };
    return Object.fromEntries(['label', 'visible', 'title', 'value', 'alt', 'name', 'description', 'inner']
      .map((key) => [key, clean(all[key]).slice(0, 500)]));
  }

  const value = (el) => ('value' in el && !editable(el) ? el.value : el.textContent);

  // Is it something you write or choose in, so that "empty or filled" means anything?
  const fillable = (el) => ['text box', 'password box', 'dropdown'].includes(role(el))
    || el.matches('[role=textbox],[role=searchbox]') || (el.localName === 'input'
    && !['button', 'submit', 'reset', 'image', 'checkbox', 'radio', 'file', 'range', 'color', 'hidden'].includes(kind(el)));

  function topAt(px, py) {
    let top = document.elementFromPoint(px, py);
    while (top && top.shadowRoot) {
      const inside = top.shadowRoot.elementFromPoint(px, py);
      if (!inside || inside === top) break;
      top = inside;
    }
    return top;
  }

  // What holds this element, stepping over shadow roots.
  function outer(node) {
    let next = up(node);
    while (next && next.nodeType !== 1) next = up(next);
    return next;
  }
  const cursorOf = (node) => (node ? getComputedStyle(node).cursor : '');
  // The item, or the label that stands for it.
  const itself = (node, el) => node === el || (node.localName === 'label' && node.control === el);
  // The box behind an item that is itself a label.
  const own = (node, el) => el.localName === 'label' && el.control === node;

  // Would a click on this part of the page, inside the item, be its own click and not the item's?
  function another(node, el) {
    if (node.nodeType !== 1 || own(node, el)) return false;
    return node.matches(`${NATIVE},[role],[onclick],[tabindex],iframe,frame,object,embed,audio,video`)
      || (node.localName === 'label' && Boolean(node.control))
      || (node.isContentEditable && !el.isContentEditable)
      || (cursorOf(node) === 'pointer' && cursorOf(outer(node)) !== 'pointer');
  }

  function hits(el, px, py) {
    for (let node = topAt(px, py); node; node = up(node)) {
      if (itself(node, el)) return true;
      if (another(node, el)) return false;
    }
    return false;
  }

  function point(el) {
    if (el.disabled || el.getAttribute('aria-disabled') === 'true' || el.closest('[inert]')) return null;
    if (!el.checkVisibility({ opacityProperty: true, visibilityProperty: true })) return null;
    for (const r of el.getClientRects()) {
      const left = Math.max(r.left, 0), right = Math.min(r.right, innerWidth);
      const top = Math.max(r.top, 0), bottom = Math.min(r.bottom, innerHeight);
      if (right - left < 2 || bottom - top < 2) continue;
      const cx = (left + right) / 2, cy = (top + bottom) / 2;
      for (const [px, py] of [[cx, cy], [left + Math.min(8, (right - left) / 2), cy],
        [cx, top + Math.min(4, (bottom - top) / 2)]]) {
        if (hits(el, px, py)) return { x: px, y: py };
      }
    }
    return null;
  }

  function* everything(root) {
    for (const el of root.querySelectorAll('*')) {
      yield el;
      if (el.shadowRoot) yield* everything(el.shadowRoot);
    }
  }

  if (operation === 'collect') {
    const found = [];
    const taken = new Set();
    const inside = (el) => {
      for (let node = el.parentNode; node; node = node.parentNode || node.host) if (taken.has(node)) return true;
      return false;
    };
    for (const el of everything(document)) {
      const named = el.matches(`${NATIVE},[onclick],[tabindex]:not([tabindex="-1"])`)
        || ROLES.split(',').includes(el.getAttribute('role')) || editable(el)
        || (el.localName === 'label' && el.control && !point(el.control));
      const pointer = !named && !inside(el) && getComputedStyle(el).cursor === 'pointer'
        && !(el.parentElement && getComputedStyle(el.parentElement).cursor === 'pointer');
      if ((!named && !pointer) || kind(el) === 'hidden' || el.localName === 'iframe') continue;
      if (!point(el)) continue;
      taken.add(el);
      found.push(el);
      if (found.length >= 500) break;
    }
    return found;
  }

  if (operation === 'describe') {
    const whole = name(element);
    return { connected: element.isConnected, role: role(element), label: whole.slice(0, 80),
      input: element.localName === 'input' ? kind(element) || 'text' : '', texts: texts(element), unread: unread(element),
      full: { label: whole.length, visible: clean(words(element, true)).length }, point: point(element),
      filled: fillable(element) && value(element).trim() !== '' };
  }

  // What is on top at a spot, from there up to the item (or to the top of the page).
  if (operation === 'under') {
    const chain = [];
    for (let node = topAt(x, y); node && chain.length < 30; node = up(node)) {
      if (node.nodeType !== 1) continue;
      chain.push({ tag: node.localName, role: node.getAttribute('role') || '', href: node.hasAttribute('href'),
        onclick: node.hasAttribute('onclick'), tabindex: node.hasAttribute('tabindex'),
        editable: Boolean(node.isContentEditable),
        control: node.localName === 'label' && Boolean(node.control) && node.control !== element,
        own: own(node, element), cursor: cursorOf(node).slice(0, 100), item: itself(node, element) });
      if (itself(node, element)) break;
    }
    return { inside: chain.some((node) => node.item), chain };
  }

  // The password and autofill fields the page draws, on screen or not: kind and autofill hint only.
  if (operation === 'fields') {
    const found = new Map();
    for (const el of everything(document)) {
      if (!el.matches('input,textarea,select') || kind(el) === 'hidden'
        || !el.checkVisibility({ visibilityProperty: true })) continue;
      const type = kind(el) === 'password' || masked(el) ? 'password'
        : el.localName === 'input' ? kind(el) || 'text' : el.localName;
      const autocomplete = clean(el.getAttribute('autocomplete')).toLowerCase().slice(0, 100);
      if (type !== 'password' && ['', 'on', 'off'].includes(autocomplete)) continue;
      found.set(`${type} ${autocomplete}`, { type, autocomplete });
    }
    return [...found.values()].slice(0, 200);
  }

  if (operation === 'frameBoxes') {
    return [...everything(document)].filter((el) => el.localName === 'iframe' || el.localName === 'frame');
  }

  if (operation === 'address') return location.href;

  // The words around an item and what the boxes there hold, to notice a button that now stands for
  // something else. The nearest row, list item, article, form or dialog holding more than the item
  // itself (or else the nearest box of the page that does), and the form or dialog around that.
  // Compared inside the extension only, never sent to Zov.
  if (operation === 'around') {
    const WINDOWS = 'form,dialog,[role=form],[role=dialog],[role=alertdialog]';
    const HOLDERS = `tr,li,article,[role=row],[role=listitem],[role=article],${WINDOWS}`;
    const content = (box) => {
      const held = [clean(words(box, true))];
      for (const el of everything(box)) {
        if (el.shadowRoot) held.push(clean(el.shadowRoot.textContent));
        if (el.matches(BOXES) || editable(el)) held.push(value(el), Boolean(el.checked));
      }
      return JSON.stringify(held);
    };
    const mine = clean(words(element, true)).length;
    const more = (box) => clean(words(box, true)).length > mine
      || [...everything(box)].some((el) => el !== element && (el.matches(BOXES) || editable(el)));
    let holder = null, plain = null;
    for (let node = outer(element); node && !holder; node = outer(node)) {
      if (!more(node)) continue;
      plain ??= node;
      if (node.matches(HOLDERS)) holder = node;
    }
    const near = holder || plain;
    let around = near;
    while (around && !around.matches(WINDOWS)) around = outer(around);
    return JSON.stringify([near ? content(near) : '', around && around !== near ? content(around) : '']);
  }

  // Does the page show this frame box at all?
  if (operation === 'drawn') {
    const r = element.getBoundingClientRect();
    return element.checkVisibility({ visibilityProperty: true }) && r.width > 0 && r.height > 0;
  }

  if (operation === 'hits') return hits(element, x, y);

  if (operation === 'opensTab') {
    const link = element.closest('a[href],area[href]');
    if (!link) return false;
    const target = (link.getAttribute('target') || document.querySelector('base[target]')?.getAttribute('target')
      || '').toLowerCase();
    if (!target || ['_self', '_top', '_parent'].includes(target)) return false;
    return target === '_blank' || ![...document.querySelectorAll('iframe,frame')].some((f) => f.name === target);
  }

  // Is the cursor in this very thing, here in its frame? For a writing area also in its own text, but not in
  // a box of its own that sits inside.
  if (operation === 'focused') {
    let at = document.activeElement;
    while (at?.shadowRoot?.activeElement) at = at.shadowRoot.activeElement;
    // The box itself (it may have become a password box meanwhile), or the frame box around it.
    if (!element.matches('iframe,frame') && role(element) !== 'text box') return false;
    return at === element || Boolean(at && element.isContentEditable && element.contains(at)
      && at.isContentEditable && !at.matches('input,textarea,select,button,iframe'));
  }

  if (operation === 'box') {
    // Email and number boxes don't say where the cursor is, so only an empty one is safe to type in.
    const cursor = !element.matches('input') || element.selectionStart !== null || element.value === '';
    return { usable: (element.matches('input,textarea') || element.isContentEditable) && !element.readOnly && !element.disabled, cursor, value: value(element),
      max: element.maxLength > 0 ? element.maxLength : null };
  }

  // Put the cursor after everything the box holds. Nothing is selected, so typing only adds.
  if (operation === 'toEnd') {
    const focused = element.getRootNode().activeElement;
    if (focused !== element && !element.contains(focused)) return 'no_focus';
    if (element.matches('input,textarea')) {
      if (element.selectionStart === null) return 'end'; // empty: checked before the click
      element.setSelectionRange(element.value.length, element.value.length);
      return 'moved';
    }
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    let last = null;
    while (walker.nextNode()) if (walker.currentNode.length) last = walker.currentNode;
    const range = document.createRange();
    if (last) range.setStart(last, last.length);
    else { range.selectNodeContents(element); range.collapse(false); }
    const selection = element.getRootNode().getSelection?.() || getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    return 'moved';
  }

  if (operation === 'atEnd') {
    if (element.matches('input,textarea')) {
      return element.selectionStart === element.value.length && element.selectionEnd === element.value.length;
    }
    const selection = element.getRootNode().getSelection?.() || getSelection();
    if (!selection.rangeCount || !selection.isCollapsed || !element.contains(selection.anchorNode)) return false;
    const rest = document.createRange();
    rest.selectNodeContents(element);
    rest.setStart(selection.anchorNode, selection.anchorOffset);
    return rest.toString().trim() === '';
  }

  if (operation === 'scrollState') {
    const state = [scrollX, scrollY];
    for (const el of everything(document)) if (el.scrollTop || el.scrollLeft) state.push(el.scrollTop, el.scrollLeft);
    return state.join(',');
  }
  return null;
}

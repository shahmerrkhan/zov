// Everything that runs against a page. It is sent over the debugger into an isolated world (the
// page's own scripts can't see or change it) and leaves nothing behind. It must be self-contained.
export function pageAgent(element, operation, x, y) {
  const NATIVE = 'a[href],button,input,select,textarea,summary';
  const ROLES = 'button,link,checkbox,radio,tab,menuitem,menuitemcheckbox,menuitemradio,option,switch,'
    + 'combobox,textbox,searchbox,treeitem';
  const BY_ARIA = { button: 'button', link: 'link', checkbox: 'checkbox', radio: 'radio button', tab: 'tab',
    menuitem: 'menu item', menuitemcheckbox: 'menu item', menuitemradio: 'menu item', option: 'option',
    switch: 'switch', textbox: 'text box', searchbox: 'text box' };
  const TYPED = ['', 'text', 'search', 'email', 'url', 'tel', 'number'];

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

  function label(el) {
    const clean = (s) => (s || '').replace(/\s+/g, ' ').trim().slice(0, 80);
    const by = (el.getAttribute('aria-labelledby') || '').split(/\s+/)
      .map((id) => id && el.getRootNode().getElementById?.(id)?.textContent).filter(Boolean).join(' ');
    let text = clean(el.getAttribute('aria-label')) || clean(by)
      || clean(el.labels && [...el.labels].map((l) => l.innerText).join(' '))
      || clean(el.getAttribute('alt')) || clean(el.getAttribute('placeholder')) || clean(el.getAttribute('title'));
    if (text) return text;
    const what = role(el);
    if (what === 'text box' || what === 'password box' || what === 'dropdown') return clean(el.getAttribute('name'));
    if (el.localName === 'input') return clean(['button', 'submit', 'reset'].includes(kind(el)) ? el.value : el.name);
    return clean(el.innerText) || clean(el.querySelector('img[alt]')?.alt);
  }

  const value = (el) => ('value' in el && !editable(el) ? el.value : el.textContent);

  function hits(el, px, py) {
    let top = document.elementFromPoint(px, py);
    while (top && top.shadowRoot) {
      const inner = top.shadowRoot.elementFromPoint(px, py);
      if (!inner || inner === top) break;
      top = inner;
    }
    for (let node = top; node; node = node.assignedSlot || node.parentNode || node.host) {
      if (node === el) return true;
      if (node.localName === 'label' && node.control === el) return true;
      // Another control sits between the point and the element: a click there would be its click.
      if (node.matches?.(NATIVE) && !(el.localName === 'label' && el.control === node)) return false;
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
    const what = role(element);
    return { connected: element.isConnected, role: what, label: label(element), point: point(element),
      filled: what === 'text box' && value(element).trim() !== '' };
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

  if (operation === 'box') {
    // Email and number boxes don't say where the cursor is, so only an empty one is safe to type in.
    const cursor = !element.matches('input') || element.selectionStart !== null || element.value === '';
    return { usable: !element.readOnly && !element.disabled, cursor, value: value(element),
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

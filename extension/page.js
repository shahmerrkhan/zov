// Everything that runs against a page. It is sent over the debugger into an isolated world (the
// page's own scripts can't see or change it) and leaves nothing behind. It must be self-contained.
export function pageAgent(element, operation, x, y) {
  const NATIVE = 'a[href],button,input,select,textarea,summary';
  const ROLES = 'button,link,checkbox,radio,tab,menuitem,menuitemcheckbox,menuitemradio,option,switch,'
    + 'combobox,textbox,searchbox,treeitem';
  const BY_ARIA = { button: 'button', link: 'link', checkbox: 'checkbox', radio: 'radio button', tab: 'tab',
    menuitem: 'menu item', menuitemcheckbox: 'menu item', menuitemradio: 'menu item', option: 'option',
    switch: 'switch' }; // claiming to be a text box doesn't make it one: only something you can write in is
  // Inputs you don't write text in. Any other kind, one the browser doesn't know included, is a text box.
  const UNTYPED = ['date', 'datetime-local', 'month', 'week', 'time', 'color', 'range', 'hidden'];
  // What these hold is yours, not the page's: it is never among the words reported.
  // (A real button or link that only claims to be a box holds the page's words, and those count.)
  const claims = (...roles) => roles.map((r) => `[role=${r}]:not(button):not(summary):not(a)`).join(',');
  const BOXES = `input,textarea,select,[contenteditable]:not([contenteditable="false"]),${
    claims('textbox', 'searchbox')},[role=combobox]`;
  // Parts a page seals off (closed shadow roots) can't be reached from script: the debugger hands them in
  // (`unseal` in frames.js). Every walk over the page goes through `shadowOf` and `up`.
  const sealed = globalThis.zovSealed;
  const shadowOf = (el) => el.shadowRoot || sealed?.get(el) || null;
  // A sealed part doesn't tell which of its slots shows an element.
  const slotted = (node) => {
    const root = node.parentNode && sealed?.get(node.parentNode);
    return root ? [...root.querySelectorAll('slot')].find((slot) => slot.assignedNodes().includes(node)) : null;
  };
  const up = (node) => node.assignedSlot || slotted(node) || node.parentNode || node.host;
  // `closest`, but on out of sealed and open parts.
  const nearest = (el, selector) => {
    if (el.closest(selector)) return el.closest(selector);
    for (let node = up(el); node; node = up(node)) if (node.nodeType === 1 && node.matches(selector)) return node;
    return null;
  };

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
      return UNTYPED.includes(kind(el)) ? 'clickable' : 'text box';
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
      out += ` ${component(node)} ${shadowOf(node) ? component(shadowOf(node)) : ''} `;
    }
    return out;
  }

  // Names of the icons and pictures inside an item, and the words only the eye finds there.
  function inner(el) {
    if (holds(el)) return '';
    const found = [...styled(el), shadowOf(el) ? component(shadowOf(el)) : ''];
    for (const root of [el, shadowOf(el)]) {
      for (const node of root ? everything(root) : []) {
        if (typed(node)) continue;
        found.push(...styled(node), shadowOf(node) && !holds(node) ? component(shadowOf(node)) : '');
        found.push(node.getAttribute('aria-label'), node.getAttribute('title'),
          node.localName === 'img' ? node.getAttribute('alt') : '',
          node.localName === 'title' ? node.textContent : '');
      }
    }
    return [...new Set(found.map(clean).filter(Boolean))].join(' ');
  }

  // A label presses the control it stands for, even one the page hides: that one's words count too.
  function behind(el) {
    const control = nearest(el, 'label')?.control;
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
      || (shadowOf(node) && mirrors(shadowOf(node)))
      || (!holds(node) && node.querySelector(BOXES) && drawnBy(node).some((s) => clean(s)))
      || (node.localName.includes('-') && !shadowOf(node) && !node.childNodes.length));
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
    while (top && shadowOf(top)) {
      const inside = shadowOf(top).elementFromPoint(px, py);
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
    if (el.disabled || el.getAttribute('aria-disabled') === 'true' || nearest(el, '[inert]')) return null;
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

  // What a box calls itself. Never what it holds.
  const calls = (el) => (typed(el) ? [] : [el.getAttribute('aria-label'), referenced(el, 'aria-labelledby'),
    labelled(el), el.getAttribute('placeholder'), el.getAttribute('name'), el.getAttribute('id')]
    .map((s) => clean(s).replace(/(\p{Ll})(\p{Lu})/gu, '$1 $2').slice(0, 200)));

  // The words drawn in a block: `all` of them, and the `prose` that isn't on a button. Links are left out
  // (they lead elsewhere), so is what boxes hold, and so is any one piece too long to be a label. `boxes`:
  // how many there are to write in. Each block is read once.
  const blocks = new Map();
  const add = (sum, piece) => {
    const text = clean(piece);
    return text && text.length <= 200 && sum.length <= 200 ? clean(`${sum} ${text}`) : sum;
  };
  function block(node) {
    let found = blocks.get(node);
    if (found) return found;
    found = { all: '', prose: '', boxes: 0 };
    blocks.set(node, found);
    const root = node.nodeType === 1 && shadowOf(node);
    for (const child of [...node.childNodes, ...(root ? root.childNodes : [])]) {
      if (child.nodeType === 3) {
        found.all = add(found.all, child.textContent);
        found.prose = add(found.prose, child.textContent);
      }
      if (child.nodeType !== 1 || child.matches('style,script,a[href],[role=link]')) continue;
      const style = getComputedStyle(child);
      if (style.display === 'none' || style.visibility === 'hidden') continue;
      if (['text box', 'password box'].includes(role(child))) found.boxes += 1;
      for (const name of ['aria-label', 'title', 'alt']) found.all = add(found.all, child.getAttribute(name));
      if (child.localName === 'input' && ['button', 'submit', 'reset', 'image'].includes(kind(child))) {
        found.all = add(found.all, child.getAttribute('value'));
      }
      if (holds(child)) continue;
      const inside = block(child);
      found.boxes += inside.boxes;
      found.all = add(found.all, inside.all);
      if (!child.matches('button,[role=button]')) found.prose = add(found.prose, inside.prose);
    }
    return found;
  }

  // The words right beside a box: the nearest block with words, then on to the nearest with words that
  // aren't a button's, but never on into a block with another box.
  function beside(box) {
    let near = '';
    for (let node = outer(box); node; node = outer(node)) {
      const own = node.getAttribute('aria-label'), found = block(node);
      if (near && found.boxes > 1) break;
      const said = add(add('', own), found.prose);
      near ||= add(add('', own), found.all);
      if (near.length > 200 || said.length > 200) return near.length > 200 ? '' : near; // too much to be "beside"
      if (/[\p{L}\p{N}]/u.test(said)) return `${near} ${said}`;
    }
    return near;
  }

  // Which of Zov's stop words (`entries`, handed in by Zov) are in a text: at the start of a word, or
  // anywhere in scripts written without spaces. Only those entries are ever told, never the page's words,
  // so nothing you typed can leave with them.
  const fold = (s) => s.normalize('NFKD').replace(/[\p{Mn}\p{Cf}]/gu, '').toLowerCase()
    .replace(/[^\p{L}\p{N}\p{M}]+/gu, ' ').trim();
  const UNSPACED = /[\p{sc=Thai}\p{sc=Lao}\p{sc=Myanmar}\p{sc=Khmer}\p{sc=Hangul}\p{sc=Hiragana}\p{sc=Katakana}\p{sc=Han}]/u;
  function stops(text, entries) {
    const plain = fold(text), joined = plain.replace(/ /g, '');
    return entries.filter((entry) => {
      const wanted = fold(entry);
      return wanted && (UNSPACED.test(entry) ? joined.includes(wanted.replace(/ /g, '')) : ` ${plain}`.includes(` ${wanted}`));
    });
  }

  function* everything(root) {
    for (const el of root.querySelectorAll('*')) {
      yield el;
      if (shadowOf(el)) yield* everything(shadowOf(el));
    }
  }

  // Walks what the page draws under a node, in order, and never what a box holds. `see` gets each piece of
  // text, is told where a line ends (`apart` says which elements start one), and each element drawn.
  function drawnWalk(from, see) {
    const sized = (rects) => [...rects].some((r) => r.width > 0 && r.height > 0);
    const walk = (node, parent, typing) => {
      if (node.nodeType === 3) {
        if (typing || getComputedStyle(parent).visibility !== 'visible') return;
        const range = document.createRange();
        range.selectNodeContents(node);
        if (sized(range.getClientRects())) see.piece(node.textContent);
        return;
      }
      if (node.nodeType !== 1 || see.skip?.(node)) return;
      const style = getComputedStyle(node);
      // An element with no box of its own (display: contents) can still show what is inside it.
      if (style.display !== 'contents' && !node.checkVisibility({ opacityProperty: true })) return;
      const apart = node.localName === 'br' || see.apart(node, style);
      if (apart) see.flush();
      const visible = style.visibility === 'visible';
      if (visible && !typing) {
        for (const text of drawnBy(node)) see.piece(text);
        see.element?.(node);
      }
      if (node.matches('input,textarea,select')) {
        if (!visible || !sized(node.getClientRects())) return;
        if (node.localName === 'select') {
          const choices = node.multiple || node.size > 1 ? node.options : node.selectedOptions;
          if (see.choices) for (const choice of choices) see.piece(` ${choice.textContent} `);
        } else if (node.localName === 'input' && ['button', 'submit', 'reset'].includes(node.type)) {
          see.piece(` ${node.value} `);
        } else {
          see.textBox?.(node);
          if (!node.value) see.piece(` ${node.getAttribute('placeholder') || ''} `);
        }
      } else {
        const written = typing || node.isContentEditable || node.matches(claims('textbox', 'searchbox'))
          || see.written?.(node);
        const children = see.children?.(node) || [...(shadowOf(node)?.childNodes || []), ...node.childNodes];
        for (const child of children) walk(child, node, written);
      }
      if (apart) see.flush();
    };
    walk(from, null, Boolean(see.inside));
    see.flush();
  }

  // Popups. A marked dialog is one. So is any box the page lifts above itself, unless it is marked a menu,
  // toolbar or navigation. Never the page's own html or body.
  const MENUS = '[role=menu],[role=menubar],[role=toolbar],[role=navigation],nav';
  const DIALOGS = 'dialog,[role=dialog],[role=alertdialog],[aria-modal=true],[popover]';
  const marked = (el) => !el.matches(MENUS) && el.matches(DIALOGS);
  const lifted = (el) => {
    const style = getComputedStyle(el);
    if (['fixed', 'sticky', 'absolute'].includes(style.position)) return true;
    if (!(Number(style.zIndex) > 0)) return false;
    return style.position === 'relative' || Boolean(outer(el) && /(flex|grid)$/.test(getComputedStyle(outer(el)).display));
  };

  // What a popup says: each line it draws, each piece of one (buttons drawn side by side leave no space
  // between their words), and the names of its pictures and icons. `size` counts the drawn lines only.
  function popupWords(box, skip) {
    const lines = new Set(), frames = [];
    let run = '', size = 0, kept = 0, cut = false;
    const keep = (text) => {
      const line = clean(text);
      if (!line || lines.has(line)) return;
      if (kept > 20000) { cut = true; return; } // more than is handed on: not all of it gets judged
      lines.add(line);
      kept += line.length;
    };
    drawnWalk(box, {
      skip,
      // What you write or choose stays yours, also when the box asked about sits inside such a thing.
      inside: typed(box) || Boolean(outer(box) && nearest(outer(box), claims('combobox'))),
      written: (node) => node.matches(claims('combobox')),
      // As drawn: a component shows its own parts, and each slot in them what it was given.
      children: (node) => {
        if (shadowOf(node)) return [...shadowOf(node).childNodes];
        const given = node.localName === 'slot' ? node.assignedNodes() : [];
        return given.length ? given : [...node.childNodes];
      },
      piece: (text) => { run += text; keep(text); },
      flush: () => { size += clean(run).length; keep(run); run = ''; },
      apart: (node, style) => style.display !== 'inline' && style.display !== 'contents'
        || node.matches('a,button,[role=button],[role=link]'),
      element: (node) => {
        for (const name of ['aria-label', 'title', 'alt']) keep(node.getAttribute(name));
        if (node.localName === 'svg') keep(node.querySelector('title')?.textContent);
        if (node.localName === 'iframe' || node.localName === 'frame') frames.push(node);
      },
    });
    return { lines: [...lines], size, cut, frames };
  }

  // The boxes around an item that may be popups, inner to outer: the marked and the lifted ones.
  if (operation === 'popupBoxes') {
    const found = [];
    for (let node = element; node; node = outer(node)) {
      if (['html', 'body'].includes(node.localName)) continue;
      if (marked(node) || (!node.matches(MENUS) && lifted(node))) found.push(node);
    }
    return found;
  }

  if (operation === 'marked') return marked(element);

  if (operation === 'popupRead') {
    const box = element || document.documentElement; // no element: the whole frame
    const { lines, size, cut, frames } = popupWords(box);
    // A box around a menu, with no words of its own outside it, is that menu.
    const menuOnly = !marked(box) && !frames.length && [...everything(box)].some((el) => el.matches(MENUS))
      && !popupWords(box, (node) => node.matches(MENUS)).lines.some((line) => /[\p{L}\p{N}]/u.test(line));
    return { lines, size, cut, menuOnly };
  }

  if (operation === 'popupFrames') return popupWords(element || document.documentElement).frames;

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

  // The password rule, on top of the box checks: is the word "password" on show in this frame, and is a
  // one-line plain text box? Only these two yes/nos leave. Words in something you write in don't count.
  if (operation === 'passwordRule') {
    const found = { word: false, box: false };
    const says = (text) => /(?<!\p{L})passwords?(?!\p{L})/u.test(fold(text));
    let run = ''; // what the page draws in one line, so a word split over several elements still counts
    drawnWalk(document.documentElement, {
      piece: (text) => { found.word ||= says(text); run += text; },
      flush: () => { found.word ||= says(run); run = ''; },
      apart: (node, style) => !/^(inline|contents|ruby)/.test(style.display),
      choices: true,
      textBox: (node) => { if (node.localName === 'input' && node.type === 'text' && !masked(node)) found.box = true; },
    });
    return found;
  }

  // The boxes the page draws, on screen or not: kind, autofill hint, and for a text box the stop words
  // among its own names and, if it is a plain one (what a shown password is), the words beside it.
  if (operation === 'fields') {
    const found = new Map();
    for (const el of everything(document)) {
      const own = el.matches('input,textarea,select');
      if ((!own && !editable(el)) || kind(el) === 'hidden' || !el.checkVisibility({ visibilityProperty: true })) continue;
      const type = kind(el) === 'password' || masked(el) ? 'password'
        : el.localName === 'input' ? kind(el) || 'text' : own ? el.localName : 'text';
      const autocomplete = clean(el.getAttribute('autocomplete')).toLowerCase().slice(0, 100);
      let words = '';
      if (type !== 'password' && role(el) === 'text box' && x) {
        const plain = el.localName === 'input' && !['search', 'email', 'url', 'tel', 'number'].includes(type);
        words = stops([...calls(el), plain ? beside(el) : ''].join(' | '), x).join(' | ');
      }
      if (type !== 'password' && ['', 'on', 'off'].includes(autocomplete) && !words) continue;
      found.set(`${type} ${autocomplete} ${words}`, words ? { type, autocomplete, words } : { type, autocomplete });
    }
    return [...found.values()];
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
        if (shadowOf(el)) held.push(clean(shadowOf(el).textContent));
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
    const link = nearest(element, 'a[href],area[href]');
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
    while (at && shadowOf(at)?.activeElement) at = shadowOf(at).activeElement;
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

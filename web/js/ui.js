// Small M3 Expressive component kit: plain DOM, styled by css/components.css. No app logic here.
import { t } from './strings.js';
import { reducedMotion } from './theme.js';
import { dateLocale } from './i18n.js';

let uid = 0;
export const nextId = (p = 'id') => `${p}-${++uid}`;

export function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'style' && typeof v === 'object') {
      for (const [sk, sv] of Object.entries(v)) { if (sk.startsWith('--')) el.style.setProperty(sk, sv); else el.style[sk] = sv; }   // custom properties need setProperty
    }
    else if (k === 'dataset') Object.assign(el.dataset, v);
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === 'html') el.innerHTML = v;
    else if (v === true) el.setAttribute(k, '');
    else el.setAttribute(k, v);
  }
  append(el, children);
  return el;
}

function append(el, children) {
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
  }
}

export function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); delete el._shows; return el; }
export function mount(el, ...children) { clear(el); append(el, children); return el; }

// A view that refreshes itself (a timer, every status event) must leave alone what did not change: an element removed and
// built again under the pointer replays its hover motion, and loses focus, an opened <details> and half-typed text.

// Rebuild el's content only when `key` (everything that content shows) differs from what it shows now
export function remount(el, key, build) {
  const k = JSON.stringify(key) ?? 'null';
  if (el._shows !== k) { mount(el, build()); el._shows = k; }
  return el;
}

// Make el's children exactly `nodes`, without detaching the ones already in their place
export function setChildren(el, nodes) {
  const want = nodes.filter(Boolean);
  const keep = new Set(want);
  for (const c of [...el.childNodes]) if (!keep.has(c)) c.remove();
  want.forEach((n, i) => { if (el.childNodes[i] !== n) el.insertBefore(n, el.childNodes[i] || null); });
  delete el._shows;
  return el;
}

export const icon = (name, cls = '') => h('span', { class: `ms ${cls}`, 'aria-hidden': 'true' }, name);

// ---------------------------------------------------------------- buttons
export function button({ label, icon: ic, variant = 'filled', size = 'm', onClick, disabled, title, type = 'button', cls = '' } = {}) {
  const b = h('button', {
    class: `btn btn-${variant} btn-${size} ${cls}`, type, disabled, title,
    onclick: e => { if (!b.disabled && onClick) onClick(e); },
  }, ic ? icon(ic) : null, label ? h('span', { class: 'btn-label' }, label) : null);
  if (!label && ic) b.classList.add('btn-icon-only');
  return b;
}

export function iconButton({ icon: ic, label, onClick, variant = 'standard', disabled, toggled }) {
  return h('button', {
    class: `icon-btn icon-btn-${variant}${toggled ? ' toggled' : ''}`, type: 'button', 'aria-label': label, title: label,
    disabled, 'aria-pressed': toggled === undefined ? undefined : String(!!toggled), onclick: onClick,
  }, icon(ic));
}

// Split button: a main action and a menu of related ones.
export function splitButton({ label, icon: ic, onClick, menuLabel, items, variant = 'filled', size = 'l', disabled }) {
  const main = button({ label, icon: ic, variant, size, onClick, disabled, cls: 'split-main' });
  const more = h('button', {
    class: `btn btn-${variant} btn-${size} split-more`, type: 'button', 'aria-label': menuLabel, title: menuLabel,
    'aria-haspopup': 'menu', disabled,
    onclick: () => { more.classList.add('open'); menu(more, items(), () => more.classList.remove('open')); },
  }, icon('keyboard_arrow_down', 'chev'));
  return h('div', { class: 'split-btn' }, main, more);
}

// ---------------------------------------------------------------- menus
export function menu(anchor, items, onClose) {
  document.querySelectorAll('.menu-surface').forEach(m => m.remove());
  const list = h('div', { class: 'menu-surface', role: 'menu' });
  const close = () => { list.remove(); document.removeEventListener('pointerdown', outside, true); onClose && onClose(); anchor.focus(); };
  const outside = e => { if (!list.contains(e.target) && !anchor.contains(e.target)) close(); };
  if (!items.length) items = [{ label: '(none)', disabled: true }];
  for (const it of items) {
    if (it.divider) { list.appendChild(h('div', { class: 'menu-divider' })); continue; }
    list.appendChild(h('button', {
      class: 'menu-item', role: 'menuitem', type: 'button', disabled: it.disabled,
      onclick: () => { close(); it.onClick && it.onClick(); },
    }, it.icon ? icon(it.icon) : h('span', { class: 'ms-space' }), h('span', {}, it.label),
    it.hint ? h('span', { class: 'menu-hint' }, it.hint) : null));
  }
  document.body.appendChild(list);
  const r = anchor.getBoundingClientRect();
  const w = list.offsetWidth, hgt = list.offsetHeight;
  let left = Math.min(r.right - w, window.innerWidth - w - 8);
  left = Math.max(8, left);
  let top = r.bottom + 4;
  if (top + hgt > window.innerHeight - 8) top = Math.max(8, r.top - hgt - 4);
  Object.assign(list.style, { left: left + 'px', top: top + 'px' });
  list.addEventListener('keydown', e => {
    const btns = [...list.querySelectorAll('.menu-item:not([disabled])')];
    const i = btns.indexOf(document.activeElement);
    if (e.key === 'Escape') { e.preventDefault(); close(); }
    if (e.key === 'ArrowDown') { e.preventDefault(); btns[(i + 1) % btns.length]?.focus(); }
    if (e.key === 'ArrowUp') { e.preventDefault(); btns[(i - 1 + btns.length) % btns.length]?.focus(); }
  });
  setTimeout(() => document.addEventListener('pointerdown', outside, true));
  list.querySelector('.menu-item:not([disabled])')?.focus();
  return close;
}

// ---------------------------------------------------------------- inputs
export function switchEl({ checked, onChange, label, description, disabled, id = nextId('sw') }) {
  const input = h('input', { type: 'checkbox', role: 'switch', id, class: 'switch-input', disabled });
  input.checked = !!checked;
  input.addEventListener('change', () => onChange && onChange(input.checked));
  return h('label', { class: `switch-row${disabled ? ' disabled' : ''}`, for: id },
    h('span', { class: 'switch-text' }, h('span', { class: 'switch-label' }, label),
      description ? h('span', { class: 'switch-desc' }, description) : null),
    h('span', { class: 'switch' }, input, h('span', { class: 'switch-track' }, h('span', { class: 'switch-handle' },
      icon('check', 'on'), icon('close', 'off')))));
}

// ---- a selection marker that survives its page being rebuilt
// Many pages build their option controls again after every change. The new control would then show the new choice at once,
// with nothing to slide. So each control remembers where its marker sat (`key` names the control); a control built right
// after a click or key press, while the one it replaces is gone from the page, starts its marker at that old place and slides.
let lastInteract = 0;
for (const ev of ['pointerdown', 'keydown']) addEventListener(ev, () => { lastInteract = performance.now(); }, true);
const lastSeen = new Map();
function carryRegister(key, el) {
  const p = lastSeen.get(key) || null;
  const e = { el, geom: null, prev: p && !p.geom ? p.prev : p };       // one that was never drawn has nothing to hand on
  lastSeen.set(key, e);
  return e;
}
function carryTake(e) {                                   // call when the control is on the page for the first time
  const p = e.prev;
  e.prev = null;
  if (!p || p.el.isConnected || !p.geom || performance.now() - lastInteract > 2500) return null;
  // while it is still sliding, leave from where it is now (`live`, followed frame by frame), so a page chosen in the middle of
  // a slide carries on from the middle instead of jumping to the end first; otherwise from where it stands
  return p.live && performance.now() - p.movedAt < 900 ? p.live : p.geom;
}
const readGeom = el => {                                  // where a sliding marker is drawn right now
  const cs = getComputedStyle(el), m = new DOMMatrix(cs.transform);
  return { x: m.m41, y: m.m42, w: parseFloat(cs.width), h: parseFloat(cs.height) };
};
function trackLive(reg, el, from) {                       // a slide starts: note where it began and follow it
  reg.live = from;
  reg.movedAt = performance.now();
  if (reg.tracking) return;
  reg.tracking = true;
  const tick = () => {
    if (el.isConnected) reg.live = readGeom(el);
    if (performance.now() - reg.movedAt < 900) requestAnimationFrame(tick); else reg.tracking = false;
  };
  requestAnimationFrame(tick);
}
// Where an element sits in the layout, whatever a transform (a hover lift, a press) is doing to it at the moment
function layoutPos(el) {
  let x = el.offsetLeft, y = el.offsetTop;
  for (let p = el.offsetParent; p; p = p.offsetParent) { x += p.offsetLeft + p.clientLeft; y += p.offsetTop + p.clientTop; }
  return { x, y };
}
const sameGeom = (a, b) => Math.abs(a.x - b.x) < 1 && Math.abs(a.y - b.y) < 1 && Math.abs(a.w - b.w) < 1 && Math.abs(a.h - b.h) < 1;

// A marker (a child of `host`, painted behind the content) that sits on whatever `target()` returns and slides there when
// the choice changes. Used for the navigation rail, the colour swatches and the profile list.
export function slideMarker({ host, key, target, cls = '' }) {
  const marker = h('span', { class: `slide-mark ${cls}`, 'aria-hidden': 'true' });
  host.append(marker);
  const reg = carryRegister(key, marker);
  let placedAt = 0, tries = 0;
  const measure = () => {
    const t = target();
    if (!t || !t.offsetWidth) return null;
    // not getBoundingClientRect: a rail item is usually clicked with the pointer on it, while it is scaled up
    const o = layoutPos(host), r = layoutPos(t);
    return { x: r.x - o.x - host.clientLeft, y: r.y - o.y - host.clientTop, w: t.offsetWidth, h: t.offsetHeight, t };
  };
  const put = g => {
    marker.style.width = g.w + 'px'; marker.style.height = g.h + 'px';
    marker.style.transform = `translate(${g.x}px, ${g.y}px)`;
    if (g.t) marker.style.setProperty('--mark-c', getComputedStyle(g.t).getPropertyValue('--c') || '');
  };
  const place = () => {
    const g = measure();
    if (!g) { marker.style.opacity = '0'; return false; }
    const first = marker.style.opacity !== '1';
    if (first) {
      const from = carryTake(reg);
      marker.style.transition = 'none';
      put(from && !sameGeom(from, g) ? from : g);
      marker.style.opacity = '1';
      void marker.offsetWidth;
      marker.style.transition = '';
      if (from && !sameGeom(from, g)) { put(g); placedAt = performance.now(); trackLive(reg, marker, from); }
    } else if (!reg.geom || !sameGeom(reg.geom, g)) {
      marker.style.transition = '';
      put(g);
      placedAt = performance.now();
    }
    reg.geom = { x: g.x, y: g.y, w: g.w, h: g.h };
    return true;
  };
  const settle = () => { if (!host.isConnected) { if (tries++ < 30) setTimeout(settle, 100); return; } if (!place() && tries++ < 30) setTimeout(settle, 100); };
  settle();
  let again = 0;
  const refit = () => {
    const wait = 500 - (performance.now() - placedAt);
    if (wait <= 0) { const g = measure(); if (g) { marker.style.transition = 'none'; put(g); void marker.offsetWidth; marker.style.transition = ''; reg.geom = { x: g.x, y: g.y, w: g.w, h: g.h }; } }
    else { clearTimeout(again); again = setTimeout(refit, wait + 20); }
  };
  new ResizeObserver(refit).observe(host);
  return { place, refit };
}

// Single-select button group. The items are built once; a block (the "thumb") sits behind the selected item and slides
// to the new one with a spring when the choice changes. It is not drawn before the group is on the page and never
// animates from "nowhere": the first placement is instant, later ones travel.
export function buttonGroup({ options, value, onChange, label, disabled, size = 'm' }) {
  const g = h('div', { class: `btn-group btn-group-${size}`, role: 'radiogroup', 'aria-label': label });
  const thumb = h('span', { class: 'btn-group-thumb', 'aria-hidden': 'true' });
  g.append(thumb);
  let placedAt = 0;
  const items = options.map(o => {
    const b = h('button', {
      class: 'btn-group-item', type: 'button', role: 'radio', disabled: disabled || o.disabled, title: o.title,
      onclick: () => pick(o.value),
    }, h('span', { class: 'bgi-seg', 'aria-hidden': 'true' }), icon('check', 'sel-check'), o.icon ? icon(o.icon) : null, h('span', { class: 'bgi-label' }, o.label));
    g.append(b);
    return b;
  });
  const reg = carryRegister(`bg|${label}|${options.map(o => o.value).join(',')}`, g);
  const put = q => {
    thumb.style.width = q.w + 'px';
    thumb.style.height = q.h + 'px';
    thumb.style.transform = `translate(${q.x}px, ${q.y}px)`;
  };
  const place = animate => {
    const sel = items.find(b => b.classList.contains('selected'));
    if (!sel || !sel.offsetWidth) { thumb.style.opacity = '0'; return; }
    const q = { x: sel.offsetLeft, y: sel.offsetTop, w: sel.offsetWidth, h: sel.offsetHeight };
    const first = thumb.style.opacity !== '1';
    const from = first ? carryTake(reg) : null;                       // rebuilt right after a click: start where the old one was
    if (from && !sameGeom(from, q)) {
      thumb.style.transition = 'none';
      put(from);
      thumb.style.opacity = '1';
      void thumb.offsetWidth;
      thumb.style.transition = '';
      put(q);
      placedAt = performance.now();
      trackLive(reg, thumb, from);
    } else {
      if (!animate || first) thumb.style.transition = 'none';
      thumb.style.opacity = '1';
      put(q);
      if (!animate || first) { void thumb.offsetWidth; thumb.style.transition = ''; }
      else {
        if (reg.geom && !sameGeom(reg.geom, q)) trackLive(reg, thumb, reg.live && performance.now() - reg.movedAt < 900 ? reg.live : reg.geom);
        placedAt = performance.now();
      }
    }
    reg.geom = q;
  };
  const apply = animate => {
    options.forEach((o, i) => {
      const sel = String(o.value) === String(value);
      items[i].classList.toggle('selected', sel);
      items[i].setAttribute('aria-checked', String(sel));
      items[i].tabIndex = sel || (value === undefined && i === 0) ? 0 : -1;
    });
    place(animate);
  };
  const ensurePlaced = () => { if (thumb.style.opacity !== '1') place(false); };      // never drawn yet (page was hidden): sit on the current choice first
  function pick(v) {
    if (String(value) === String(v)) return;
    ensurePlaced();
    value = v;
    g.classList.add('picked');
    apply(true);
    onChange && onChange(v);
    g.querySelector('.selected')?.focus();
  }
  g.addEventListener('keydown', e => {
    if (!['ArrowLeft', 'ArrowRight'].includes(e.key)) return;
    const live = items.filter(b => !b.disabled);
    const i = live.indexOf(document.activeElement);
    const n = live[(i + (e.key === 'ArrowRight' ? 1 : -1) + live.length) % live.length];
    n?.focus(); n?.click(); e.preventDefault();
  });
  g.addEventListener('pointerenter', ensurePlaced);
  g.addEventListener('focusin', ensurePlaced);
  // placed when the group gets its size (also after fonts load or the window changes); not while a slide is under way
  // (the group itself can be as wide as its column whatever its items do, so the items are watched too; a change that
  // arrives during a slide is applied when the slide is over)
  // A few pixels off (the chosen words get bolder, so wider, while the block travels) is closed by gliding, not by a jump
  const near = () => {
    const sel = items.find(b => b.classList.contains('selected')), q = reg.geom;
    return !!(sel && q) && Math.max(Math.abs(sel.offsetLeft - q.x), Math.abs(sel.offsetTop - q.y), Math.abs(sel.offsetWidth - q.w), Math.abs(sel.offsetHeight - q.h)) < 8;
  };
  let again = 0;
  const refit = () => {
    const wait = 500 - (performance.now() - placedAt);
    if (wait <= 0) place(near());
    else { clearTimeout(again); again = setTimeout(refit, wait + 20); }
  };
  const ro = new ResizeObserver(refit);
  ro.observe(g);
  items.forEach(b => ro.observe(b));
  document.fonts?.ready.then(() => { if (g.isConnected) refit(); });
  apply(false);
  // belt and braces: while it has not been drawn, try again every 100 ms for a few seconds (a page that loads while hidden or
  // before its fonts are ready can give the observer nothing to report)
  const settle = left => { if (thumb.style.opacity === '1' || left <= 0) return; if (g.isConnected) place(false); setTimeout(() => settle(left - 1), 100); };
  settle(60);
  g.setValue = v => { value = v; apply(true); };
  return g;
}

// What a number field accepts. Whole numbers unless `step` is 'any' or a fraction; a minus sign only when `min` is below 0
// (or not given). A browser's own number field still lets anything be typed and only flags it, so `type: 'number'` is a
// text field that refuses, as it is typed or pasted, whatever could not become a valid value.
function numberRule(min, max, step) {
  const lo = min === undefined || min === null || min === '' ? null : Number(min);
  const hi = max === undefined || max === null || max === '' ? null : Number(max);
  const whole = step !== 'any' && Number.isInteger(Number(step ?? 1));
  const neg = lo === null || lo < 0;
  const shape = new RegExp(`^${neg ? '-?' : ''}\\d*${whole ? '' : '(\\.\\d*)?'}$`);
  const fits = s => {
    if (!shape.test(s)) return false;
    const n = Number(s);
    if (!Number.isFinite(n) || s === '' || s === '-' || s === '.' || s === '-.') return true;
    if (hi !== null && n > hi) return false;               // more digits only make it larger
    if (lo !== null && n < lo && n < 0) return false;      // or, below zero, smaller
    return true;
  };
  // the value as it is kept: inside min..max, and '' when nothing (or only a sign) was typed
  const settle = s => {
    const n = Number(s);
    if (s === '' || !/\d/.test(s) || !Number.isFinite(n)) return '';
    let v = n;
    if (lo !== null && v < lo) v = lo;
    if (hi !== null && v > hi) v = hi;
    return String(v);
  };
  const stepBy = (s, dir) => {
    const size = step === 'any' || step === undefined ? 1 : Number(step);
    const places = (String(size).split('.')[1] || '').length;
    const n = s === '' || !Number.isFinite(Number(s)) ? (lo ?? 0) : Number(s) + dir * size;
    return settle(n.toFixed(places).replace(/\.?0+$/, places ? '' : '$&') || '0');
  };
  return { whole, fits, settle, stepBy };
}

function guardNumber(input, rule, onInput, onChange) {
  let good = input.value;
  input.addEventListener('focus', () => { good = input.value; });      // the page may have set it meanwhile
  const fire = () => { onInput && onInput(input.value); onChange && onChange(input.value); };
  input.addEventListener('beforeinput', e => {
    if (!e.inputType.startsWith('insert')) return;
    const text = e.data ?? e.dataTransfer?.getData('text/plain') ?? '';
    const start = input.selectionStart ?? input.value.length, end = input.selectionEnd ?? start;
    if (!rule.fits(input.value.slice(0, start) + text + input.value.slice(end))) e.preventDefault();
  });
  input.addEventListener('input', () => {          // what beforeinput could not stop (an input method, autofill)
    if (rule.fits(input.value)) good = input.value; else input.value = good;
  });
  input.addEventListener('keydown', e => {
    if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
    e.preventDefault();
    input.value = good = rule.stepBy(input.value, e.key === 'ArrowUp' ? 1 : -1);
    fire();
  });
  input.addEventListener('change', () => { input.value = good = rule.settle(input.value); });   // before onChange: added first
}

export function textField({ label, value, type = 'text', placeholder, suffix, onChange, onInput, error, min, max, step,
  readonly, mono, width, id = nextId('tf'), list }) {
  const rule = type === 'number' ? numberRule(min, max, step) : null;
  const input = h('input', {
    id, type: rule ? 'text' : type, inputmode: rule ? (rule.whole ? 'numeric' : 'decimal') : undefined,
    class: `tf-input${mono ? ' mono' : ''}${rule ? ' tf-number' : ''}`, placeholder: placeholder ?? ' ', readonly,
    min: rule ? undefined : min, max: rule ? undefined : max, step: rule ? undefined : step,
    'aria-invalid': error ? 'true' : undefined, list, autocomplete: 'off', spellcheck: 'false',
  });
  input.value = value ?? '';
  if (rule) guardNumber(input, rule, onInput, onChange);
  input.addEventListener('change', () => onChange && onChange(input.value));
  input.addEventListener('input', () => onInput && onInput(input.value));
  const wrap = h('div', { class: `tf${error ? ' tf-error' : ''}`, style: width ? { width } : undefined },
    h('div', { class: 'tf-box' }, input, h('label', { class: 'tf-label', for: id }, label),
      suffix ? h('span', { class: 'tf-suffix' }, suffix) : null),
    error ? h('div', { class: 'tf-support' }, error) : null);
  wrap.input = input;
  return wrap;
}

// A drop-down in the design language (an M3E exposed menu; a native <select> would show the system's own list).
// `wrap.input` is the closed field: `.value` reads and writes the choice, `.disabled` works. An option label written as
// "name · details" shows the name large and the details under it.
export function selectField({ label, options, value, onChange, id = nextId('sel'), disabled }) {
  let current = options.find(o => String(o.value) === String(value)) || options[0];
  const text = h('span', { class: 'sel-text', id: `${id}-value` });
  const btn = h('button', { id, type: 'button', class: 'tf-input sel-btn', disabled, 'aria-haspopup': 'listbox', 'aria-expanded': 'false',
    'aria-labelledby': `${id}-label ${id}-value` }, text);
  const show = () => { text.textContent = current ? current.label : ''; };
  show();
  Object.defineProperty(btn, 'value', {
    get: () => String(current?.value ?? ''),
    set: v => { current = options.find(o => String(o.value) === String(v)) || current; show(); },
  });
  const wrap = h('div', { class: 'tf tf-select' }, h('div', { class: 'tf-box' }, btn,
    h('label', { class: 'tf-label', id: `${id}-label`, for: id }, label), icon('arrow_drop_down', 'tf-caret')));

  let list = null, frame = 0;
  const close = focus => {
    if (!list) return;
    cancelAnimationFrame(frame);
    document.removeEventListener('pointerdown', outside, true);
    list.remove(); list = null;
    btn.setAttribute('aria-expanded', 'false');
    wrap.classList.remove('open');
    if (focus) btn.focus();
  };
  const outside = e => { if (!list.contains(e.target) && !btn.contains(e.target)) close(false); };
  const pick = o => {
    const changed = o !== current;
    current = o; show(); close(true);
    if (changed && onChange) onChange(String(o.value));
  };
  // keeps the list beside its field while the page scrolls, and closes it if the field is rebuilt away
  const place = () => {
    if (!btn.isConnected) return close(false);
    const r = btn.getBoundingClientRect();
    const below = window.innerHeight - r.bottom - 12, above = r.top - 12;
    const up = below < Math.min(list.scrollHeight, 240) && above > below;
    list.classList.toggle('up', up);
    Object.assign(list.style, { left: Math.max(8, Math.min(r.left, window.innerWidth - r.width - 8)) + 'px', width: r.width + 'px',
      maxHeight: Math.min(400, up ? above : below) + 'px', top: up ? 'auto' : r.bottom + 4 + 'px', bottom: up ? window.innerHeight - r.top + 4 + 'px' : 'auto' });
    frame = requestAnimationFrame(place);
  };
  const open = () => {
    if (list || btn.disabled) return;
    const items = options.map(o => {
      const [head, ...rest] = String(o.label).split(' · ');
      const selected = o === current;
      return h('button', { type: 'button', class: `select-option${selected ? ' selected' : ''}`, role: 'option', 'aria-selected': String(selected),
        disabled: o.disabled, tabindex: '-1', onclick: () => pick(o) },
      h('span', { class: 'so-text' }, h('span', { class: 'so-head' }, head), rest.length ? h('span', { class: 'so-sub' }, rest.join(' · ')) : null),
      selected ? icon('check', 'so-check') : null);
    });
    list = h('div', { class: 'select-menu', role: 'listbox', popover: 'manual', 'aria-labelledby': `${id}-label` }, items);
    let typed = '', typedAt = 0;
    list.addEventListener('keydown', e => {
      const on = items.filter(x => !x.disabled), i = on.indexOf(document.activeElement);
      const go = x => { e.preventDefault(); x?.focus(); };
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(true); }
      else if (e.key === 'Tab') close(true);
      else if (e.key === 'ArrowDown') go(on[Math.min(on.length - 1, i + 1)]);
      else if (e.key === 'ArrowUp') go(on[Math.max(0, i - 1)]);
      else if (e.key === 'Home') go(on[0]);
      else if (e.key === 'End') go(on[on.length - 1]);
      else if (e.key.length === 1 && e.key !== ' ' && !e.ctrlKey && !e.metaKey) {
        typed = (Date.now() - typedAt > 700 ? '' : typed) + e.key.toLowerCase(); typedAt = Date.now();
        go(on.find(x => x.textContent.toLowerCase().startsWith(typed)));
      }
    });
    (btn.closest('dialog') || document.body).appendChild(list);      // inside a modal dialog, or it could not be clicked
    list.showPopover?.();                                              // the top layer: never clipped by a card or dialog
    btn.setAttribute('aria-expanded', 'true');
    wrap.classList.add('open');
    place();
    const first = items.find(x => x.classList.contains('selected') && !x.disabled) || items.find(x => !x.disabled);
    first?.focus({ preventScroll: true });
    first?.scrollIntoView({ block: 'nearest' });
    setTimeout(() => document.addEventListener('pointerdown', outside, true));
  };
  btn.addEventListener('click', () => (list ? close(true) : open()));
  btn.addEventListener('keydown', e => { if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); open(); } });
  wrap.input = btn;
  return wrap;
}

// M3E slider with a thick track. `stops` (optional) snaps to listed values, e.g. powers of two.
export function slider({ min = 0, max = 100, step = 1, value, stops, onInput, onChange, format = v => v, label, disabled }) {
  const useStops = Array.isArray(stops) && stops.length > 1;
  const toIdx = v => {
    if (!useStops) return v;
    let best = 0;
    stops.forEach((s, i) => { if (Math.abs(s - v) < Math.abs(stops[best] - v)) best = i; });
    return best;
  };
  const fromIdx = i => (useStops ? stops[Math.round(i)] : i);
  // a value between two stops (typed in by hand): the thumb sits on the nearest stop, the label shows the real value
  let exact = useStops && !stops.includes(value) ? value : null;
  const input = h('input', {
    type: 'range', class: 'slider-input', min: useStops ? 0 : min, max: useStops ? stops.length - 1 : max,
    step: useStops ? 1 : step, 'aria-label': label, disabled,
  });
  input.value = toIdx(value);
  const valueLabel = h('span', { class: 'slider-value' }, format(value));
  const fill = h('div', { class: 'slider-fill' });
  const ticks = h('div', { class: 'slider-ticks' });
  if (useStops && stops.length <= 24) stops.forEach(() => ticks.appendChild(h('span')));
  const update = () => {
    const lo = Number(input.min), hi = Number(input.max);
    const pct = ((Number(input.value) - lo) / (hi - lo || 1)) * 100;
    wrap.style.setProperty('--p', pct + '%');
    const v = exact ?? fromIdx(Number(input.value));
    valueLabel.textContent = format(v);
    input.setAttribute('aria-valuetext', format(v));
    return v;
  };
  input.addEventListener('input', () => { exact = null; const v = update(); onInput && onInput(v); });
  input.addEventListener('change', () => { exact = null; const v = update(); onChange && onChange(v); });
  // with stops: − / + move one stop at a time (also for a value between two stops), for people who do not want to aim
  const nudge = dir => {
    const cur = update();
    const next = dir < 0 ? [...stops].reverse().find(s => s < cur) : stops.find(s => s > cur);
    if (next === undefined) return;
    exact = null; input.value = toIdx(next);
    const v = update();
    onInput && onInput(v); onChange && onChange(v);
  };
  const dec = useStops ? iconButton({ icon: 'remove', label: `${label}: one step down`, onClick: () => nudge(-1), disabled }) : null;
  const inc = useStops ? iconButton({ icon: 'add', label: `${label}: one step up`, onClick: () => nudge(1), disabled }) : null;
  const wrap = h('div', { class: `slider${disabled ? ' disabled' : ''}${useStops ? ' has-steps' : ''}` },
    dec, h('div', { class: 'slider-main' }, h('div', { class: 'slider-track' }, fill, ticks), input), inc, valueLabel);
  update();
  wrap.setValue = v => { exact = useStops && !stops.includes(v) ? v : null; input.value = toIdx(v); update(); };
  return wrap;
}

// ---------------------------------------------------------------- feedback
export function loadingIndicator(size = 48, label = t.common.loading) {
  return h('div', { class: 'loader', role: 'progressbar', 'aria-label': label, style: { width: size + 'px', height: size + 'px' } },
    h('div', { class: 'loader-shape' }));
}

// Wavy progress (M3E): determinate when `value` is a number 0..1, indeterminate otherwise.
export function wavyProgress(value = null, label = 'Progress') {
  const svgNS = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(svgNS, 'svg');
  svg.setAttribute('class', 'wavy-svg');
  svg.setAttribute('preserveAspectRatio', 'none');
  const track = document.createElementNS(svgNS, 'path');
  track.setAttribute('class', 'wavy-track');
  const wave = document.createElementNS(svgNS, 'path');
  wave.setAttribute('class', 'wavy-active');
  svg.append(track, wave);
  const el = h('div', { class: 'wavy', role: 'progressbar', 'aria-label': label, 'aria-valuemin': '0', 'aria-valuemax': '100' }, svg);
  let phase = 0, raf = 0, cur = value, shown = value ?? 0;
  const W = 600, H = 16, amp = 3, wl = 24;
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  const draw = () => {
    const det = typeof cur === 'number';
    if (det) shown += (cur - shown) * 0.12;
    let x0 = 0, x1;
    if (det) x1 = Math.max(0, Math.min(1, shown)) * W;
    else { const p = (performance.now() / 1400) % 1; x0 = Math.max(0, (p * 1.4 - 0.4) * W); x1 = Math.min(W, p * 1.4 * W); }
    let d = '';
    for (let x = x0; x <= x1; x += 2) {
      const y = H / 2 + amp * Math.sin(((x + phase) / wl) * Math.PI * 2);
      d += (d ? 'L' : 'M') + x.toFixed(1) + ' ' + y.toFixed(2);
    }
    wave.setAttribute('d', d || `M0 ${H / 2}`);
    const gap = 8;
    const ts = det ? Math.min(W, x1 + gap) : 0;
    track.setAttribute('d', det ? `M${ts} ${H / 2} L${W} ${H / 2}` : `M0 ${H / 2} L${W} ${H / 2}`);
    if (det) el.setAttribute('aria-valuenow', String(Math.round(cur * 100)));
    else el.removeAttribute('aria-valuenow');
    if (!reducedMotion()) phase -= 0.9;
    frames++;
    if (el.isConnected || frames < 30) raf = requestAnimationFrame(draw);   // stops once removed from the page
  };
  let frames = 0;
  raf = requestAnimationFrame(draw);
  el.set = v => { cur = v; };
  return el;
}

let snackTimer = 0;
export function snackbar(message, { action, onAction, error, timeout = 4500 } = {}) {
  let host = document.getElementById('snackbar-host');
  if (!host) { host = h('div', { id: 'snackbar-host', 'aria-live': 'polite' }); document.body.appendChild(host); }
  clear(host);
  const bar = h('div', { class: `snackbar${error ? ' snackbar-error' : ''}`, role: error ? 'alert' : 'status' },
    error ? icon('error') : null, h('span', { class: 'snack-text' }, message),
    action ? h('button', { class: 'snack-action', type: 'button', onclick: () => { onAction && onAction(); bar.remove(); } }, action) : null,
    h('button', { class: 'snack-close', type: 'button', 'aria-label': t.common.close, onclick: () => bar.remove() }, icon('close')));
  host.appendChild(bar);
  clearTimeout(snackTimer);
  snackTimer = setTimeout(() => bar.classList.add('leaving'), timeout);
  setTimeout(() => { if (bar.classList.contains('leaving')) bar.remove(); }, timeout + 400);
}

export function dialog({ title, body, actions = [{ label: t.common.ok, value: true, variant: 'text' }], icon: ic, wide, danger }) {
  return new Promise(resolve => {
    const dlg = h('dialog', { class: `dialog${wide ? ' dialog-wide' : ''}${danger ? ' dialog-danger' : ''}` });
    const done = v => { dlg.classList.add('closing'); setTimeout(() => { dlg.close(); dlg.remove(); resolve(v); }, reducedMotion() ? 0 : 150); };
    dlg.append(...[
      ic ? h('div', { class: 'dialog-icon' }, icon(ic)) : null,
      h('h2', { class: 'dialog-title' }, title),
      h('div', { class: 'dialog-body' }, body),
      h('div', { class: 'dialog-actions' }, actions.map(a => button({ label: a.label, variant: a.variant || 'text', onClick: () => done(a.value) }))),
    ].filter(Boolean));
    dlg.addEventListener('cancel', e => { e.preventDefault(); done(undefined); });
    document.body.appendChild(dlg);
    dlg.showModal();
  });
}

export const confirmDialog = (title, text, okLabel = t.common.confirm, danger = false) => dialog({
  title, body: h('p', {}, text), icon: danger ? 'warning' : undefined, danger,
  actions: [{ label: t.common.cancel, value: false }, { label: okLabel, value: true, variant: danger ? 'filled-error' : 'filled' }],
});

export function helpTip(text, lossy) {
  const id = nextId('tip');
  return h('span', { class: `help${lossy ? ' help-lossy' : ''}`, tabindex: '0', role: 'button', 'aria-describedby': id, 'aria-label': 'Description' },
    icon(lossy ? 'warning' : 'help'), h('span', { class: 'tip', role: 'tooltip', id }, text));
}

export async function copyText(text, what = '') {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const ta = h('textarea', { style: { position: 'fixed', opacity: '0' } });
    ta.value = text; document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove();
  }
  snackbar(`${t.common.copied}${what ? ': ' + what : ''}`);
}

export function card(title, { icon: ic, actions, cls = '', subtitle } = {}, ...children) {
  return h('section', { class: `card ${cls}` },
    title ? h('header', { class: 'card-head' }, ic ? icon(ic, 'card-icon') : null,
      h('div', { class: 'card-titles' }, h('h3', { class: 'card-title' }, title), subtitle ? h('div', { class: 'card-sub' }, subtitle) : null),
      actions ? h('div', { class: 'card-actions' }, actions) : null) : null,
    ...children);
}

export function chip(label, { icon: ic, tone = 'neutral', title } = {}) {
  return h('span', { class: `chip chip-${tone}`, title }, ic ? icon(ic) : null, label);
}

export const fmt = {
  gib: b => (b / 2 ** 30).toFixed(b >= 10 * 2 ** 30 ? 1 : 2) + ' GiB',
  mib: m => (m >= 1024 ? (m / 1024).toFixed(m >= 10240 ? 1 : 2) + ' GiB' : Math.round(m) + ' MiB'),
  ctx: n => n >= 1048576 ? (n / 1048576) + 'M' : n >= 1024 ? (n / 1024) + 'K' : String(n),
  int: n => (n ?? 0).toLocaleString(dateLocale()),
  dur: s => { if (s == null) return '—'; const h_ = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), ss = s % 60; return h_ ? `${h_} h ${m} m` : m ? `${m} min ${ss} s` : `${ss} s`; },
  time: ts => new Date(ts * 1000).toLocaleString(dateLocale(), { hour12: false }),
  size: n => { if (n == null) return '—'; let v = n, u = 0; const U = ['B', 'KiB', 'MiB', 'GiB', 'TiB']; while (v >= 1024 && u < U.length - 1) { v /= 1024; u++; } return u ? `${v.toFixed(1)} ${U[u]}` : `${Math.round(v)} B`; },
  speed: b => (!b || b <= 0 ? '—' : fmt.size(b) + '/s'),
  eta: s => { if (s == null || s < 0) return '—'; const t = Math.round(s); if (t < 60) return `About ${t} s`; if (t < 3600) return `About ${Math.floor(t / 60)} min ${t % 60} s`; return `About ${Math.floor(t / 3600)} hr ${Math.floor(t % 3600 / 60)} min`; },
};

// Markdown from outside (release notes, changelogs) as plain DOM: headings, bullets, code, **bold**, `code`.
// Text only — never innerHTML — so nothing in the notes can run in the page.
export function markdownLite(md) {
  const root = h('div', { class: 'md' });
  let list = null, code = null;
  const inline = text => {
    const out = [];
    const re = /(`[^`]+`|\*\*[^*]+\*\*|\[[^\]]+\]\([^)]+\))/g;
    let last = 0, m;
    while ((m = re.exec(text))) {
      if (m.index > last) out.push(text.slice(last, m.index));
      const tok = m[0];
      if (tok.startsWith('`')) out.push(h('code', {}, tok.slice(1, -1)));
      else if (tok.startsWith('**')) out.push(h('b', {}, tok.slice(2, -2)));
      else out.push(tok.slice(1, tok.indexOf(']')));          // a link: keep its text only
      last = m.index + tok.length;
    }
    if (last < text.length) out.push(text.slice(last));
    return out;
  };
  for (const line of String(md || '').replace(/\r/g, '').split('\n')) {
    if (line.startsWith('```')) {
      if (code) { root.append(code); code = null; } else { list = null; code = h('pre', { class: 'code mono' }); }
      continue;
    }
    if (code) { code.append(line + '\n'); continue; }
    const hm = /^(#{1,6})\s+(.*)$/.exec(line);
    if (hm) { list = null; root.append(h(hm[1].length <= 2 ? 'h4' : 'h5', {}, inline(hm[2]))); continue; }
    const lm = /^\s*[-*]\s+(.*)$/.exec(line);
    if (lm) { if (!list) { list = h('ul', {}); root.append(list); } list.append(h('li', {}, inline(lm[1]))); continue; }
    if (!line.trim()) { list = null; continue; }
    if (list && /^\s{2,}/.test(line)) { list.lastChild.append(' ', ...inline(line.trim())); continue; }
    list = null;
    root.append(h('p', {}, inline(line)));
  }
  if (code) root.append(code);
  return root;
}

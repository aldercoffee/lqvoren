// The engine's state as a pill (stopped / starting / running ...). It is built once and changes in place: the colour fades with
// the card, a shape behind the icon morphs into the new state's shape (the same polygons the card's decoration uses) and
// turns a little, the old icon spins out while the new one springs in, the words slide up out of the way of the new ones,
// and the pill grows or shrinks to the new width. Reduced motion: it just changes.
import { h, icon } from './ui.js';
import { SHAPES } from './shapes.js';
import { tr } from './i18n.js';

export function statePill() {
  const shape = h('span', { class: 'sp-shape' });
  const badge = h('span', { class: 'sp-badge', 'aria-hidden': 'true' }, shape);
  const label = h('span', { class: 'sp-label' });
  const el = h('span', { class: 'state-pill', role: 'status' }, badge, label);
  let cur = null, turns = 0, bumpTimer = 0, fitTries = 0;

  const retire = (parent, sel) => {                                    // the old icon / words leave, then go
    for (const old of parent.querySelectorAll(sel)) {
      if (old.classList.contains('sp-out')) continue;
      old.classList.remove('sp-in');
      old.classList.add('sp-out');
      setTimeout(() => old.remove(), 450);
    }
  };
  const fit = span => {                                                // the label is as wide as the words it shows
    const w = span.getBoundingClientRect().width;
    if (w > 0) { label.style.width = w + 'px'; fitTries = 0; return; }
    if (fitTries++ < 30) requestAnimationFrame(() => fit(span));       // not on the page yet
  };

  // { key, text, icon, shape }: what to show; nothing happens when `key` is what is already shown
  el.set = s => {
    if (cur === s.key) return;
    const first = cur === null;
    cur = s.key;
    shape.style.clipPath = SHAPES[s.shape] || SHAPES.circle;
    turns += 1;
    shape.style.rotate = (turns * 50) + 'deg';
    if (!first) retire(badge, '.state-ic');
    badge.append(icon(s.icon, `state-ic${first ? '' : ' sp-in'}`));
    if (!first) retire(label, '.sp-text');
    // translated here, not by the page-wide pass: the width is measured at once and must be that of the words shown
    const text = h('span', { class: `sp-text${first ? '' : ' sp-in'}` }, tr(s.text));
    label.append(text);
    fit(text);
    if (!first) {
      el.classList.remove('sp-bump'); void el.offsetWidth; el.classList.add('sp-bump');
      clearTimeout(bumpTimer);
      bumpTimer = setTimeout(() => el.classList.remove('sp-bump'), 700);
    }
  };
  return el;
}

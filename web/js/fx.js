// Small motion effects: the press ripple every button gets, and the "ignition" that carries a click on Start to the
// model's name (the button flies there along an arc, narrows into a bar of light and sweeps across the name, which lights up). Everything is skipped for people who
// asked for reduced motion; the state of the page does not depend on any of it.
import { h, icon } from './ui.js';
import { reducedMotion } from './theme.js';

// ---------------------------------------------------------------- press ripple (one listener for the whole page)
const RIPPLE_ON = '.btn, .icon-btn, .btn-group-item, .menu-item, .profile-item, .fab-btn, .nav-item, .nav-brand';

function rippleTarget(el) {
  const t = el?.closest?.(RIPPLE_ON);
  if (!t || t.disabled) return null;
  // On a navigation rail item, the ripple lives inside the pill indicator rather than the whole 80x56 box
  if (t.classList.contains('nav-item')) return t.querySelector('.nav-ind') || t;
  return t;
}

function ripple(target, x, y) {
  let host = target.querySelector(':scope > .ripple-host');
  if (!host) { host = h('span', { class: 'ripple-host', 'aria-hidden': 'true' }); target.append(host); }
  const r = target.getBoundingClientRect();
  const px = x - r.left, py = y - r.top;
  const d = 2 * Math.hypot(Math.max(px, r.width - px), Math.max(py, r.height - py));
  const el = h('span', { class: 'ripple', style: { left: px + 'px', top: py + 'px', width: d + 'px', height: d + 'px' } });
  host.append(el);
  el.addEventListener('animationend', () => el.remove(), { once: true });
}

export function initPressEffects() {
  document.addEventListener('pointerdown', e => {
    if (reducedMotion() || e.button !== 0) return;
    const t = rippleTarget(e.target);
    if (t) ripple(t, e.clientX, e.clientY);
  }, true);
  document.addEventListener('keydown', e => {                 // Enter / Space on a button: the ripple starts from its centre
    if (reducedMotion() || e.repeat || (e.key !== 'Enter' && e.key !== ' ')) return;
    const raw = e.target?.closest?.(RIPPLE_ON);
    const t = rippleTarget(e.target);
    if (t && raw && (raw.tagName === 'BUTTON' || raw.tagName === 'A')) {
      const r = t.getBoundingClientRect(); ripple(t, r.left + r.width / 2, r.top + r.height / 2);
    }
  }, true);
}

// ---------------------------------------------------------------- the button itself flies into the name
const ease = k => (k < .5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2);
const easeOut = k => 1 - Math.pow(1 - k, 3);
const bez = (a, b, c, k) => (1 - k) * (1 - k) * a + 2 * (1 - k) * k * b + k * k * c;
const lerp = (a, b, k) => a + (b - a) * k;
const clamp01 = k => Math.max(0, Math.min(1, k));
const smooth = (a, b, k) => { const t = clamp01((k - a) / (b - a)); return t * t * (3 - 2 * t); };

function inView(r) {
  return r.width > 0 && r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth;
}

// The Start button is carried to the model's name and becomes its light. A copy of `from` (the real button, hidden
// meanwhile) rises, travels along an arc to the left edge of `to` while its shape narrows into a thin glowing bar of the
// name's own colours, then the bar sweeps across the name and every letter it passes is lit (`--rv` drives the reveal in
// CSS). `onTakeoff` runs when it leaves (the page can already show "starting"), `onLand` when the sweep is almost done.
// Resolves with {flew, restore}: `restore()` brings the real button back (when the start did not work out).
export function flyButton(from, to, { ms = 1300, onTakeoff, onLand } = {}) {
  return new Promise(resolve => {
    const skip = () => { onTakeoff && onTakeoff(); onLand && onLand(); resolve({ flew: false, restore() {} }); };
    if (!from || !to || reducedMotion()) return skip();
    const a = from.getBoundingClientRect();
    if (!inView(a) || !inView(to.getBoundingClientRect())) return skip();
    const copy = from.cloneNode(true);
    copy.classList.add('fx-copy');
    const blob = h('span', { class: 'fx-blob' });
    const fly = h('div', { class: 'fx-flyer', 'aria-hidden': 'true', style: { left: a.left + 'px', top: a.top + 'px', width: a.width + 'px', height: a.height + 'px' } }, blob, copy);
    document.body.append(fly);
    const prevVis = from.style.visibility;
    from.style.visibility = 'hidden';
    const BAR = 9, K1 = .1, K2 = .6, K3 = .92;                       // gather | travel and narrow | sweep | the bar goes out
    const c0 = { x: a.left + a.width / 2, y: a.top + a.height / 2 };
    const b0 = to.getBoundingClientRect();
    const lift = Math.max(80, Math.abs((b0.top + b0.height / 2) - c0.y) * .5);
    let took = false, landed = false, sweeping = false;
    const t0 = performance.now();
    const finish = () => {
      fly.remove();
      to.style.removeProperty('--rv');
      setTimeout(() => to.classList.remove('sweeping'), 250);        // the overlay fades while the real colours fade in underneath
      resolve({ flew: true, restore() {
        if (!from.isConnected) return;
        from.style.visibility = prevVis;
        from.classList.remove('fx-return'); void from.offsetWidth; from.classList.add('fx-return');
      } });
    };
    const step = now => {
      const k = Math.min(1, (now - t0) / ms);
      if (!took && k > .06) { took = true; onTakeoff && onTakeoff(); }
      const b = to.isConnected ? to.getBoundingClientRect() : b0;      // the name may move while this runs
      const cy = b.top + b.height / 2;
      const end = { x: b.left - BAR / 2, y: cy };
      const c1 = { x: (c0.x + end.x) / 2 + (end.x < c0.x ? -40 : 40), y: Math.min(c0.y, cy) - lift };
      let x, y, w, hgt, op = 1, glow;
      if (k < K3) {
        const ke = ease(clamp01((k - K1) / (K2 - K1)));
        if (k < K2) {
          x = bez(c0.x, c1.x, end.x, ke); y = bez(c0.y, c1.y, end.y, ke);
          const sh = smooth(.12, K2, k);                                   // from a button to a bar
          w = lerp(a.width, BAR, sh); hgt = lerp(a.height, Math.max(b.height * .95, 24), sh);
          glow = 10 + 26 * sh;
        } else {
          const sk = easeOut(clamp01((k - K2) / (K3 - K2)));              // the bar crosses the name
          x = b.left + sk * b.width; y = cy; w = BAR; hgt = Math.max(b.height * .95, 24);
          glow = 36;
          if (!sweeping) { sweeping = true; to.classList.add('sweeping'); }
          to.style.setProperty('--rv', String(sk * 100));
        }
      } else {
        const out = smooth(K3, 1, k);                                      // the bar goes out at the far end
        x = b.right; y = cy; w = lerp(BAR, 2, out); hgt = Math.max(b.height * .95, 24); op = 1 - out; glow = 36 * (1 - out);
        to.style.setProperty('--rv', '100');
      }
      const squash = k < K1 ? 1 - .09 * Math.sin(k / K1 * Math.PI / 2) : 1;
      fly.style.left = (x - w / 2) + 'px'; fly.style.top = (y - hgt / 2) + 'px';
      fly.style.width = w + 'px'; fly.style.height = hgt + 'px';
      fly.style.transform = `scale(${squash})`; fly.style.opacity = String(op);
      copy.style.opacity = String(1 - smooth(.04, .34, k));            // the label and the button's own look fade out ...
      copy.style.filter = `blur(${smooth(.1, .4, k) * 5}px)`;
      blob.style.opacity = String(smooth(.04, .3, k));                 // ... as the light takes over
      blob.style.borderRadius = lerp(a.height / 2, BAR / 2, smooth(.12, K2, k)) + 'px';
      blob.style.boxShadow = `0 0 ${glow}px ${glow / 4}px color-mix(in srgb, var(--md-sys-color-primary) 60%, transparent)`;
      if (!landed && k > .86) { landed = true; onLand && onLand(); }
      if (k < 1) return requestAnimationFrame(step);
      finish();
    };
    requestAnimationFrame(step);
  });
}

// The model's name catches fire: brighter and bigger for a moment, then the colours stay while it is running
export function ignite(el) {
  if (!el) return;
  el.classList.remove('ignite', 'fizzle');
  void el.offsetWidth;                                       // restart the animation if it was playing
  el.classList.add('ignite');
  el.onanimationend = e => { if (e.animationName === 'ignite') el.classList.remove('ignite'); };
}

// The start did not go through: the name shivers and stays dark
export function fizzle(el) {
  if (!el) return;
  el.classList.remove('ignite', 'fizzle');
  void el.offsetWidth;
  el.classList.add('fizzle');
  el.addEventListener('animationend', () => el.classList.remove('fizzle'), { once: true });
}

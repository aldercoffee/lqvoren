// The lqvoren mark and wordmark, drawn from the files in assets/brand (served under /brand/). They are put in the page
// as inline SVG, so the mark takes the colour scheme's roles and the wordmark the colour of the text around it.
// The shapes are never redrawn here: change assets/brand/generate_icons.py or wordmark.py and regenerate.
import { h } from './ui.js';

const files = {};          // file -> promise of its text
let seq = 0;

function svgText(file) {
  return files[file] ||= fetch(`brand/${file}`).then(r => (r.ok ? r.text() : Promise.reject(new Error(r.status))))
    .catch(() => { delete files[file]; return ''; });
}

// Fills `host` with the file's <svg>. Gradient ids are made unique: two copies on a page must not share one.
function inline(host, file) {
  svgText(file).then(text => {
    if (!text) return;
    const n = ++seq;
    const svg = new DOMParser().parseFromString(text.replace(/\blv-g([a-z0-9-]*)\b/g, `lv-g$1-${n}`), 'image/svg+xml').documentElement;
    if (svg.nodeName !== 'svg') return;
    for (const el of svg.querySelectorAll('metadata, title')) el.remove();
    for (const a of ['width', 'height', 'role', 'aria-label']) svg.removeAttribute(a);
    svg.setAttribute('aria-hidden', 'true');
    host.replaceChildren(document.importNode(svg, true));
  });
  return host;
}

// The mark alone. Add the class `lv-busy` to the element to let the core breathe.
export const mark = (cls = '') => inline(h('span', { class: `lv-mark ${cls}` }), 'lqvoren-mark.svg');

// The wordmark alone, `height` px tall. `halo`: the special edition, whose o is the halo in the colour scheme's tones;
// it is only used where the wordmark stands without the mark (docs/brand/logo.md).
export function wordmark(height = 40, { halo = false } = {}) {
  return inline(h('span', { class: `lv-word lv-word-alone${halo ? ' lv-word-halo' : ''}`, role: 'img', 'aria-label': 'lqvoren',
    style: { '--lv-h': `${height}px` } }), `wordmark/lqvoren-wordmark${halo ? '-halo' : ''}-mono.svg`);
}

// The horizontal lockup (mark + wordmark) in the proportions of docs/brand/logo.md; `height` is the wordmark's box.
export function lockup(height = 40) {
  return h('span', { class: 'lv-lockup', role: 'img', 'aria-label': 'lqvoren', style: { '--lv-h': `${height}px` } },
    mark(), inline(h('span', { class: 'lv-word' }), 'wordmark/lqvoren-wordmark-mono.svg'));
}

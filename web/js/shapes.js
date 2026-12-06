// A few shapes in the spirit of the M3 Expressive shape library, as polygons with the same number of points so the
// browser can morph between them with a clip-path transition. Used only for the status card's decoration, the
// loading indicator and empty states.
const N = 96;

function poly(r) {
  const pts = [];
  let max = 0;
  const raw = [];
  for (let i = 0; i < N; i++) {
    const th = (i / N) * Math.PI * 2 - Math.PI / 2;
    const rr = r(th);
    max = Math.max(max, rr);
    raw.push([th, rr]);
  }
  for (const [th, rr] of raw) {
    const x = 50 + (rr / max) * 50 * Math.cos(th);
    const y = 50 + (rr / max) * 50 * Math.sin(th);
    pts.push(`${x.toFixed(2)}% ${y.toFixed(2)}%`);
  }
  return `polygon(${pts.join(', ')})`;
}

const soft = (c, p) => Math.sign(c) * Math.pow(Math.abs(c), p);

export const SHAPES = {
  circle: poly(() => 1),
  cookie4: poly(t => 1 + 0.1 * Math.cos(4 * t)),
  cookie7: poly(t => 1 + 0.07 * Math.cos(7 * t)),
  cookie9: poly(t => 1 + 0.06 * Math.cos(9 * t)),
  clover4: poly(t => 1 + 0.28 * soft(Math.cos(4 * t), 0.6)),
  flower8: poly(t => 1 + 0.16 * soft(Math.cos(8 * t), 0.7)),
  sunny: poly(t => 1 + 0.09 * soft(Math.cos(12 * t), 0.5)),
  burst: poly(t => 1 + 0.2 * soft(Math.cos(12 * t), 2.2)),
  pentagon: poly(t => 1 + 0.06 * Math.cos(5 * t)),
  gem: poly(t => 1 + 0.12 * soft(Math.cos(6 * t), 0.4)),
};

// what each engine state wears
export const STATE_SHAPE = {
  stopped: 'cookie4', starting: 'flower8', loading: 'flower8', running: 'cookie9', busy: 'sunny',
  unloaded: 'pentagon', stopping: 'clover4', error: 'burst', external: 'gem',
};

let injected = false;
export function injectLoaderKeyframes() {
  if (injected) return;
  injected = true;
  const seq = ['cookie9', 'flower8', 'clover4', 'sunny', 'pentagon', 'gem', 'cookie9'];
  const frames = seq.map((s, i) => `${((i / (seq.length - 1)) * 100).toFixed(1)}% { clip-path: ${SHAPES[s]}; }`).join('\n');
  const style = document.createElement('style');
  style.textContent = `@keyframes m3e-loader-morph {\n${frames}\n}`;
  document.head.appendChild(style);
}

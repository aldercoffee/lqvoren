// Colour and motion tokens. Colours come from one seed through Material Color Utilities (Expressive or Vibrant
// scheme); springs are pre-computed into CSS linear() easing functions. Everything lands in CSS custom properties.
import {
  Hct, SchemeExpressive, SchemeVibrant, MaterialDynamicColors, argbFromHex, hexFromArgb,
} from '../vendor/mcu/index.js';

const ROLES = [
  'primary', 'onPrimary', 'primaryContainer', 'onPrimaryContainer', 'inversePrimary',
  'secondary', 'onSecondary', 'secondaryContainer', 'onSecondaryContainer',
  'tertiary', 'onTertiary', 'tertiaryContainer', 'onTertiaryContainer',
  'error', 'onError', 'errorContainer', 'onErrorContainer',
  'background', 'onBackground', 'surface', 'onSurface', 'surfaceVariant', 'onSurfaceVariant',
  'surfaceDim', 'surfaceBright', 'surfaceContainerLowest', 'surfaceContainerLow', 'surfaceContainer',
  'surfaceContainerHigh', 'surfaceContainerHighest', 'inverseSurface', 'inverseOnSurface',
  'outline', 'outlineVariant', 'shadow', 'scrim', 'surfaceTint',
  'primaryFixed', 'primaryFixedDim', 'onPrimaryFixed', 'onPrimaryFixedVariant',
  'secondaryFixed', 'secondaryFixedDim', 'tertiaryFixed', 'tertiaryFixedDim',
];
const kebab = s => s.replace(/[A-Z]/g, c => '-' + c.toLowerCase());

let current = { seed: '#5B5BD6', variant: 'expressive', theme: 'system' };
const media = window.matchMedia('(prefers-color-scheme: dark)');

export function isDark() {
  return current.theme === 'dark' || (current.theme === 'system' && media.matches);
}

export function applyTheme(opts = {}) {
  current = { ...current, ...opts };
  const dark = isDark();
  const hct = Hct.fromInt(argbFromHex(current.seed));
  const Scheme = current.variant === 'vibrant' ? SchemeVibrant : SchemeExpressive;
  const scheme = new Scheme(hct, dark, 0.0);
  const root = document.documentElement;
  for (const role of ROLES) {
    const dc = MaterialDynamicColors[role];
    if (!dc) continue;
    root.style.setProperty(`--md-sys-color-${kebab(role)}`, hexFromArgb(dc.getArgb(scheme)));
  }
  // the mark keeps the soft tones of the dark scheme in both themes, still following the seed (app.css, .lv-mark)
  const markScheme = dark ? scheme : new Scheme(hct, true, 0.0);
  for (const role of ['primary', 'secondary', 'tertiary', 'onPrimaryContainer']) {
    root.style.setProperty(`--lv-mark-${kebab(role)}`, hexFromArgb(MaterialDynamicColors[role].getArgb(markScheme)));
  }
  // chart colours: primary, tertiary, secondary first, then other tones of the same palettes, alternating lightness
  // so neighbouring series differ in brightness as well as hue (never colour alone: legends carry names)
  const P = scheme.primaryPalette, T = scheme.tertiaryPalette, S = scheme.secondaryPalette, N = scheme.neutralVariantPalette;
  const chart = dark
    ? [[P, 80], [T, 60], [S, 90], [P, 55], [T, 90], [S, 60], [P, 95], [N, 60]]
    : [[P, 40], [T, 60], [S, 30], [P, 70], [T, 35], [S, 65], [P, 20], [N, 50]];
  chart.forEach(([pal, tone], i) => root.style.setProperty(`--chart-${i + 1}`, hexFromArgb(pal.tone(tone))));
  const heat = dark ? [30, 45, 65, 85] : [85, 70, 50, 30];
  heat.forEach((tone, i) => root.style.setProperty(`--heat-${i + 1}`, hexFromArgb(P.tone(tone))));
  root.dataset.theme = dark ? 'dark' : 'light';
  root.style.colorScheme = dark ? 'dark' : 'light';
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = hexFromArgb(MaterialDynamicColors.surface.getArgb(scheme));
}

media.addEventListener('change', () => { if (current.theme === 'system') applyTheme(); });

// ---------------------------------------------------------------- springs
// M3 Expressive motion scheme (Jetpack Compose MotionScheme.expressive()): damping ratio and stiffness.
const SPRINGS = {
  'spatial-fast': [0.6, 800], 'spatial-default': [0.8, 380], 'spatial-slow': [0.8, 200],
  'effects-fast': [1.0, 3800], 'effects-default': [1.0, 1600], 'effects-slow': [1.0, 800],
};

function springCurve(zeta, k) {
  const w0 = Math.sqrt(k);
  const x = t => {
    if (zeta < 1) {
      const wd = w0 * Math.sqrt(1 - zeta * zeta);
      return 1 - Math.exp(-zeta * w0 * t) * (Math.cos(wd * t) + (zeta * w0 / wd) * Math.sin(wd * t));
    }
    return 1 - Math.exp(-w0 * t) * (1 + w0 * t);
  };
  // settle: the envelope under 0.1 %
  let T = 0.05;
  while (T < 3) {
    const env = zeta < 1 ? Math.exp(-zeta * w0 * T) / Math.sqrt(1 - zeta * zeta) : Math.exp(-w0 * T) * (1 + w0 * T);
    if (env < 0.001) break;
    T += 0.005;
  }
  const n = 48;
  const pts = [];
  for (let i = 0; i <= n; i++) {
    const t = (T * i) / n;
    pts.push(i === n ? '1' : `${x(t).toFixed(4)} ${((i / n) * 100).toFixed(1)}%`);
  }
  return { easing: `linear(0, ${pts.slice(1).join(', ')})`, ms: Math.round(T * 1000) };
}

export function applyMotion() {
  const root = document.documentElement;
  for (const [name, [z, k]] of Object.entries(SPRINGS)) {
    const { easing, ms } = springCurve(z, k);
    root.style.setProperty(`--md-motion-${name}`, easing);
    root.style.setProperty(`--md-motion-${name}-dur`, `${ms}ms`);
  }
}

export const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

// a small JS spring for interruptible drags (slider thumb)
export function spring(from, to, onFrame, { zeta = 0.8, k = 380 } = {}) {
  let x = from, v = 0, last = performance.now(), raf = 0, stopped = false;
  const step = now => {
    if (stopped) return;
    const dt = Math.min(0.032, (now - last) / 1000);
    last = now;
    const a = -k * (x - to) - 2 * zeta * Math.sqrt(k) * v;
    v += a * dt; x += v * dt;
    onFrame(x);
    if (Math.abs(x - to) < 0.001 && Math.abs(v) < 0.01) { onFrame(to); return; }
    raf = requestAnimationFrame(step);
  };
  if (reducedMotion()) { onFrame(to); return () => {}; }
  raf = requestAnimationFrame(step);
  return () => { stopped = true; cancelAnimationFrame(raf); };
}

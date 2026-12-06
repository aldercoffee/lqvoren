// Small hand-written charts (no library): colours only from the scheme's roles, springs for growth, reduced motion
// respected. Bars are HTML boxes (their heights transition), lines and rings are SVG.
import { h, mount } from './ui.js';
import { linePath, areaPath } from './lib/sparkpath.js';
import { niceTicks } from './lib/ticks.js';
import { yearGrid, levels, levelOf, streaks, dayKey } from './lib/heatgrid.js';
import { compact, exact } from './lib/numfmt.js';
import { reducedMotion } from './theme.js';

// categorical colours: primary, tertiary, secondary, then their containers / fixed tones; never more than 8
// (theme.js sets --chart-1..8 from the primary, tertiary and secondary tonal palettes)
export const SERIES = [1, 2, 3, 4, 5, 6, 7, 8].map(i => `var(--chart-${i})`);
export const seriesColor = i => SERIES[Math.min(i, SERIES.length - 1)];

const svgNS = 'http://www.w3.org/2000/svg';
const svg = (tag, attrs = {}) => { const e = document.createElementNS(svgNS, tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); return e; };

// ---------------------------------------------------------------- sparkline (line + fading fill)
let gradSeq = 0;
export function sparkline({ width = 240, height = 56, color = 'var(--md-sys-color-primary)', label = '' } = {}) {
  const id = 'sg' + (++gradSeq);
  const s = svg('svg', { viewBox: `0 0 ${width} ${height}`, preserveAspectRatio: 'none', class: 'spark', role: 'img', 'aria-label': label });
  const defs = svg('defs');
  const grad = svg('linearGradient', { id, x1: 0, y1: 0, x2: 0, y2: 1 });
  grad.append(svg('stop', { offset: '0%', 'stop-color': color, 'stop-opacity': '.32' }), svg('stop', { offset: '100%', 'stop-color': color, 'stop-opacity': '0' }));
  defs.append(grad);
  const area = svg('path', { fill: `url(#${id})` });
  const line = svg('path', { fill: 'none', stroke: color, 'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round', 'vector-effect': 'non-scaling-stroke' });
  s.append(defs, area, line);
  let last = '';
  s.update = (values, opts = {}) => {
    const key = JSON.stringify(values) + JSON.stringify(opts);
    if (key === last) return;                    // redraw only when the numbers change
    last = key;
    const vals = (values || []).map(v => (v == null || !isFinite(v) ? null : v));
    const o = { pad: 3, min: 0, ...opts };
    if (o.max === undefined) o.max = Math.max(1e-9, ...vals.filter(v => v != null));
    line.setAttribute('d', linePath(vals, width, height, o) || '');
    area.setAttribute('d', areaPath(vals, width, height, o) || '');
  };
  return s;
}

// ---------------------------------------------------------------- a number that rolls to its new value
export function rollingNumber(format = v => compact(v), cls = 'roll') {
  const el = h('span', { class: `${cls} tnum` });
  let cur = null, raf = 0;
  el.set = (v, title) => {
    if (title !== undefined) el.title = title;
    if (v == null || !isFinite(v)) { cancelAnimationFrame(raf); cur = null; el.textContent = format(null); return; }
    if (cur == null || reducedMotion()) { cur = v; el.textContent = format(v); return; }
    const from = cur, to = v, t0 = performance.now(), dur = 280;
    cancelAnimationFrame(raf);
    const step = now => {
      const k = Math.min(1, (now - t0) / dur);
      const e = 1 - Math.pow(1 - k, 3);
      cur = from + (to - from) * e;
      el.textContent = format(k >= 1 ? to : cur);
      if (k < 1) raf = requestAnimationFrame(step); else cur = to;
    };
    raf = requestAnimationFrame(step);
  };
  return el;
}

// ---------------------------------------------------------------- stacked bars (HTML, heights transition)
export function stackedBars({ height = 220, onBar } = {}) {
  const plot = h('div', { class: 'sbars-plot', style: { height: height + 'px' } });
  const axis = h('div', { class: 'sbars-axis' });
  const xlab = h('div', { class: 'sbars-x' });
  const tip = h('div', { class: 'chart-tip', role: 'tooltip', hidden: true });
  const el = h('div', { class: 'sbars' }, axis, h('div', { class: 'sbars-main' }, plot, xlab), tip);
  el.update = ({ values, labels, groups, xLabels, fmtValue = compact, titleOf }) => {
    const sums = values.map(v => v.reduce((a, b) => a + b, 0));
    const t = niceTicks(0, Math.max(1, ...sums), 4);
    mount(axis, [...t.ticks].reverse().map(v => h('span', {}, compact(v))));
    // reuse columns so heights transition instead of the chart being rebuilt
    while (plot.children.length > values.length) plot.lastChild.remove();
    values.forEach((stack, i) => {
      let col = plot.children[i];
      if (!col) {
        col = h('div', { class: 'sbars-col', tabindex: '0' });
        col.addEventListener('mouseenter', () => show(col));
        col.addEventListener('focus', () => show(col));
        col.addEventListener('mouseleave', () => { tip.hidden = true; });
        col.addEventListener('blur', () => { tip.hidden = true; });
        col.addEventListener('click', () => onBar && onBar(col._i));
        plot.append(col);
      }
      col._i = i;
      col._title = titleOf ? titleOf(i) : xLabels[i];
      col._rows = groups.map((g, j) => [labels[g] || g, stack[j], j]).filter(r => r[1] > 0);
      col._sum = sums[i];
      col.setAttribute('aria-label', `${col._title}: ${exact(sums[i])}`);
      while (col.children.length > groups.length) col.lastChild.remove();
      groups.forEach((g, j) => {
        let seg = col.children[j];
        if (!seg) { seg = h('div', { class: 'sbars-seg' }); col.append(seg); seg.style.height = '0%'; }
        seg.style.background = seriesColor(j);
        requestAnimationFrame(() => { seg.style.height = (t.hi ? (stack[j] / t.hi) * 100 : 0) + '%'; });
      });
    });
    const every = Math.ceil(values.length / 8);
    mount(xlab, xLabels.map((l, i) => h('span', { style: { visibility: i % every === 0 ? 'visible' : 'hidden' } }, l)));
    el._fmt = fmtValue;
  };
  function show(col) {
    mount(tip, h('b', {}, col._title), h('div', {}, 'Total ', h('span', { class: 'tnum' }, exact(col._sum))),
      col._rows.map(([name, v, j]) => h('div', { class: 'tip-row' }, h('i', { style: { background: seriesColor(j) } }), name, h('span', { class: 'tnum' }, exact(v)))));
    tip.hidden = false;
    const r = col.getBoundingClientRect(), pr = el.getBoundingClientRect();
    tip.style.left = Math.min(pr.width - 200, Math.max(0, r.left - pr.left - 60)) + 'px';
  }
  return el;
}

// ---------------------------------------------------------------- donut (SVG rings, dash transitions)
export function donut({ size = 180, thickness = 22, onPick } = {}) {
  const r = (size - thickness) / 2, c = 2 * Math.PI * r;
  const s = svg('svg', { viewBox: `0 0 ${size} ${size}`, class: 'donut', role: 'img' });
  const track = svg('circle', { cx: size / 2, cy: size / 2, r, fill: 'none', stroke: 'var(--md-sys-color-surface-container-highest)', 'stroke-width': thickness });
  s.append(track);
  const center = h('div', { class: 'donut-center' });
  const el = h('div', { class: 'donut-wrap', style: { width: size + 'px', height: size + 'px' } }, s, center);
  el.update = (items, centerContent) => {
    const total = items.reduce((a, b) => a + b.value, 0) || 1;
    const rings = [...s.querySelectorAll('.donut-seg')];
    while (rings.length > items.length) rings.pop().remove();
    let offset = 0;
    items.forEach((it, i) => {
      let ring = rings[i];
      if (!ring) {
        ring = svg('circle', { class: 'donut-seg', cx: size / 2, cy: size / 2, r, fill: 'none', 'stroke-width': thickness,
          transform: `rotate(-90 ${size / 2} ${size / 2})`, 'stroke-dasharray': `0 ${c}`, tabindex: '0' });
        ring.addEventListener('click', () => onPick && onPick(ring._key));
        s.append(ring);
      }
      ring._key = it.key;
      const len = (it.value / total) * c;
      const gap = items.length > 1 ? Math.min(3, len / 3) : 0;
      ring.setAttribute('stroke', seriesColor(i));
      ring.setAttribute('aria-label', `${it.label} ${(it.value / total * 100).toFixed(1)}%`);
      const start = offset;                      // captured now: the frame callback runs after the loop
      requestAnimationFrame(() => {
        ring.style.strokeDasharray = `${Math.max(0, len - gap)} ${c}`;
        ring.style.strokeDashoffset = `${-start}`;
      });
      offset += len;
    });
    mount(center, centerContent);
  };
  return el;
}

// ---------------------------------------------------------------- one-year heatmap and the 7 x 24 week view
const WD = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
export function heatmap({ onDay } = {}) {
  const grid = h('div', { class: 'heat-grid' });
  const months = h('div', { class: 'heat-months' });
  const tip = h('div', { class: 'chart-tip', role: 'tooltip', hidden: true });
  const el = h('div', { class: 'heat' }, h('div', { class: 'heat-scroll' }, months, h('div', { class: 'heat-body' },
    h('div', { class: 'heat-wd' }, WD.map((w, i) => h('span', {}, i % 2 === 0 ? w : ''))), grid)), tip);
  el.updateDays = (days, todayKey, valueOf = d => d.tokens) => {
    const cols = yearGrid(todayKey);
    const vals = Object.values(days).map(valueOf).filter(v => v > 0);
    const cuts = levels(vals);
    const single = new Set(vals).size <= 1;          // one distinct value: show it at full strength
    mount(grid);
    grid.className = 'heat-grid';
    let lastMonth = '';
    const ml = [];
    cols.forEach((col, ci) => {
      const m = col[0].key.slice(5, 7);
      ml.push(m !== lastMonth ? `${Number(m)}` : '');
      lastMonth = m;
      const c = h('div', { class: 'heat-col' });
      for (const cell of col) {
        const d = days[cell.key];
        const v = d ? valueOf(d) : 0;
        const lv = cell.inRange ? (single && v > 0 ? 4 : levelOf(v, cuts)) : -1;
        const b = h('button', { class: `heat-cell lv${lv}`, type: 'button', disabled: !cell.inRange,
          'aria-label': `${cell.key}: ${exact(v)} tokens` });
        b.addEventListener('mouseenter', () => showTip(b, cell.key, d));
        b.addEventListener('focus', () => showTip(b, cell.key, d));
        b.addEventListener('mouseleave', () => { tip.hidden = true; });
        b.addEventListener('click', () => onDay && onDay(cell.key));
        c.append(b);
      }
      grid.append(c);
    });
    mount(months, ml.map(t => h('span', {}, t)));
    return streaks(Object.fromEntries(Object.entries(days).map(([k, d]) => [k, valueOf(d)])), todayKey);
  };
  el.updateHours = hours => {
    const flat = hours.flat();
    const cuts = levels(flat.filter(v => v > 0));
    mount(months, Array.from({ length: 24 }, (_, i) => h('span', {}, i % 3 === 0 ? String(i) : '')));
    mount(grid);
    grid.className = 'heat-grid heat-hours';
    for (let hr = 0; hr < 24; hr++) {
      const c = h('div', { class: 'heat-col' });
      for (let wd = 0; wd < 7; wd++) {
        const v = hours[wd][hr];
        const b = h('div', { class: `heat-cell lv${levelOf(v, cuts)}`, title: `${WD[wd]} ${hr}:00–${hr + 1}:00: ${exact(v)} tokens` });
        c.append(b);
      }
      grid.append(c);
    }
    tip.hidden = true;
  };
  function showTip(b, key, d) {
    mount(tip, h('b', {}, key), h('div', {}, d ? `${exact(d.tokens)} tokens · ${d.requests} requests` : 'Not used'),
      d?.model ? h('div', { class: 'muted' }, 'Main model: ' + d.model) : null);
    tip.hidden = false;
    const r = b.getBoundingClientRect(), pr = el.getBoundingClientRect();
    tip.style.left = Math.max(0, Math.min(pr.width - 200, r.left - pr.left - 80)) + 'px';
    tip.style.top = (r.top - pr.top - 64) + 'px';
  }
  el.todayKey = () => dayKey(new Date());
  return el;
}

// a horizontal proportion bar with a legend
export function shareBar(parts) {
  const total = parts.reduce((a, b) => a + b.value, 0) || 1;
  return h('div', { class: 'share' },
    h('div', { class: 'share-bar' }, parts.map((p, i) => h('i', { style: { flexGrow: String(p.value), background: seriesColor(i) }, title: `${p.label} ${(p.value / total * 100).toFixed(1)}%` }))),
    h('div', { class: 'share-legend' }, parts.map((p, i) => h('span', {}, h('i', { style: { background: seriesColor(i) } }), p.label,
      h('b', { class: 'tnum' }, ` ${(p.value / total * 100).toFixed(0)}%`)))));
}

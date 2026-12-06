// Drafted by the local Inkling 2 Mini (via Basalt), reviewed, fixed where noted and tested by Claude.
// SVG path strings for small charts; numbers rounded to 1 decimal.

function r1(n) { return Math.round(n * 10) / 10; }

function linePath(values, width, height, { pad = 2, min, max } = {}) {
  // Build an SVG path through values, breaking at null gaps.
  const nums = values.filter(v => v !== null && v !== undefined);
  if (nums.length === 0) return '';
  const lo = min !== undefined ? min : Math.min(...nums);
  const hi = max !== undefined ? max : Math.max(...nums);
  const n = values.length;
  const span = width - 2 * pad;
  const step = n > 1 ? span / (n - 1) : 0;
  const flat = lo === hi;
  const yFor = v => flat ? r1(height / 2) : r1(height - pad - ((v - lo) / (hi - lo)) * (height - 2 * pad));
  const parts = [];
  let needM = true;
  for (let i = 0; i < n; i++) {
    const v = values[i];
    if (v === null || v === undefined) { needM = true; continue; }
    const x = r1(pad + i * step);
    const y = yFor(v);
    parts.push((needM ? 'M' : 'L') + x + ' ' + y);
    needM = false;
  }
  return parts.join(' ');
}

function areaPath(values, width, height, opts = {}) {
  // Line path closed down to the bottom for each non-null run.
  const { pad = 2 } = opts;
  const nums = values.filter(v => v !== null && v !== undefined);
  if (nums.length === 0) return '';
  const lo = opts.min !== undefined ? opts.min : Math.min(...nums);
  const hi = opts.max !== undefined ? opts.max : Math.max(...nums);
  const n = values.length;
  const span = width - 2 * pad;
  const step = n > 1 ? span / (n - 1) : 0;
  const flat = lo === hi;
  const yFor = v => flat ? r1(height / 2) : r1(height - pad - ((v - lo) / (hi - lo)) * (height - 2 * pad));
  const bottom = r1(height - pad);
  const runs = [];
  let cur = [];
  for (let i = 0; i < n; i++) {
    const v = values[i];
    if (v === null || v === undefined) { if (cur.length) runs.push(cur); cur = []; continue; }
    cur.push({ x: r1(pad + i * step), y: yFor(v) });
  }
  if (cur.length) runs.push(cur);
  return runs.map(run => {
    const pts = run.map((p, i) => (i === 0 ? 'M' : 'L') + p.x + ' ' + p.y);
    pts.push('L' + run[run.length - 1].x + ' ' + bottom);
    pts.push('L' + run[0].x + ' ' + bottom);
    pts.push('Z');
    return pts.join(' ');
  }).join(' ');
}

function barRects(stacks, width, height, { gap = 2, max } = {}) {
  // Rectangles for each stacked series segment, bottom-up, scaled to max.
  const n = stacks.length;
  if (n === 0) return [];
  const barW = (width - gap * (n - 1)) / n;
  const sums = stacks.map(s => s.reduce((a, b) => a + b, 0));
  const top = max !== undefined ? max : Math.max(...sums);
  const scale = top > 0 ? height / top : 0;
  const rects = [];
  for (let i = 0; i < n; i++) {
    const x = r1(i * (barW + gap));
    let cum = 0;
    for (let j = 0; j < stacks[i].length; j++) {
      const v = stacks[i][j];
      const h = r1(v * scale);
      if (h <= 0) continue;
      const y = r1(height - cum - h);
      rects.push({ x, y, w: r1(barW), h, bar: i, series: j });
      cum += h;
    }
  }
  return rects;
}

function selfTest() {
  function check(cond, msg) { if (!cond) throw new Error('FAIL: ' + msg); }
  const lp = linePath([0, 10], 100, 50);
  check(lp.startsWith('M2 48'), 'linePath start');
  check(lp.endsWith('98 2'), 'linePath end');
  const flat = linePath([1, 1, 1], 10, 10);
  check(flat.split(' ').every((t, i) => i % 2 === 0 || t === '5'), 'flat line y=5');
  check((linePath([1, null, 3], 10, 10).match(/M/g) || []).length === 2, 'two M after gap');
  check(areaPath([0, 10], 100, 50).endsWith('Z'), 'area ends with Z');
  const rects = barRects([[1, 1], [2, 0]], 10, 10, { gap: 0 });
  check(rects.length === 3, '3 rects');
  const bar1 = rects.filter(r => r.bar === 1);
  check(bar1.length === 1 && bar1[0].h === 10, 'second bar full height');
  return 'ok';
}

export { linePath, areaPath, barRects, selfTest };

// Drafted by the local Inkling 2 Mini (via Basalt), reviewed, fixed where noted and tested by Claude.
// heatgrid.js - one-year calendar heatmap data helpers
export function dayKey(date) {
  const y = date.getFullYear();
  const m = String(date.getMonth() + 1).padStart(2, '0');
  const d = String(date.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

function parseKey(key) {
  const [y, m, d] = key.split('-').map(Number);
  return new Date(y, m - 1, d);
}

function addDays(date, n) {
  const d = new Date(date);
  d.setDate(d.getDate() + n);
  return d;
}

export function yearGrid(endKey, weeks = 53) {
  const end = parseKey(endKey);
  const dow = (end.getDay() + 6) % 7; // Monday=0
  const lastMonday = addDays(end, -dow);
  const firstMonday = addDays(lastMonday, -(weeks - 1) * 7);
  const grid = [];
  for (let w = 0; w < weeks; w++) {
    const col = [];
    const mon = addDays(firstMonday, w * 7);
    for (let i = 0; i < 7; i++) {
      const cell = addDays(mon, i);
      const key = dayKey(cell);
      col.push({ key, inRange: key <= endKey });
    }
    grid.push(col);
  }
  return grid;
}

export function levels(values, steps = 4) {
  const nums = values.filter(v => v !== 0).slice().sort((a, b) => a - b);
  const n = nums.length;
  const cuts = [];
  for (let i = 1; i < steps; i++) {
    const q = i / steps;
    const rank = Math.min(n, Math.max(1, Math.ceil(q * n)));
    cuts.push(nums[rank - 1]);
  }
  return cuts;
}

export function levelOf(v, cuts) {
  if (v <= 0) return 0;
  let c = 0;
  for (const cut of cuts) if (v > cut) c++;
  return 1 + c;
}

export function streaks(map, endKey) {
  const active = new Map();
  for (const [k, v] of Object.entries(map)) if (v > 0) active.set(k, v);
  const keys = [...active.keys()].sort();
  const activeDays = keys.length;
  let sum = 0, maxDay = null;
  for (const k of keys) {
    const v = active.get(k);
    sum += v;
    if (!maxDay || v > maxDay.value) maxDay = { key: k, value: v };
  }
  const avgPerActiveDay = activeDays ? sum / activeDays : 0;
  let longest = 0, run = 0, prev = null;
  for (const k of keys) {
    if (prev && dayKey(addDays(parseKey(prev), 1)) === k) run++;
    else run = 1;
    if (run > longest) longest = run;
    prev = k;
  }
  let cur = parseKey(endKey);
  if (!active.has(dayKey(cur))) cur = addDays(cur, -1);
  let current = 0;
  while (active.has(dayKey(cur))) {
    current++;
    cur = addDays(cur, -1);
  }
  return { activeDays, avgPerActiveDay, maxDay, longest, current };
}

export function selfTest() {
  function check(cond, msg) { if (!cond) throw new Error('FAIL: ' + msg); }
  const grid = yearGrid('2026-12-02');
  check(grid.length === 53, '53 columns');
  check(grid.every(c => c.length === 7), '7 cells per column');
  check(grid[52][0].key === '2026-11-30', 'last column Monday');
  check(grid[52][2].key === '2026-12-02' && grid[52][2].inRange === true, 'Wednesday in range');
  check(grid[52][3].key === '2026-12-03' && grid[52][3].inRange === false, 'Thursday out of range');
  check(grid[0][0].key === '2025-12-01', 'first cell');
  const s = streaks({ '2026-11-28': 5, '2026-11-29': 3, '2026-12-01': 2, '2026-12-02': 4 }, '2026-12-02');
  check(s.activeDays === 4, 'activeDays');
  check(s.longest === 2, 'longest');
  check(s.current === 2, 'current');
  check(s.maxDay && s.maxDay.key === '2026-11-28' && s.maxDay.value === 5, 'maxDay');
  check(Math.abs(s.avgPerActiveDay - 3.5) < 1e-9, 'avg');
  const cuts = levels([0, 1, 2, 3, 4, 5, 6, 7, 8]);
  check(cuts.length === 3, '3 cuts');
  check(cuts[0] < cuts[1] && cuts[1] < cuts[2], 'ascending cuts');
  check(levelOf(8, cuts) === 4, 'levelOf(8)');
  check(levelOf(0, cuts) === 0, 'levelOf(0)');
  check(levelOf(1, cuts) === 1, 'levelOf(1)');
  return 'ok';
}

// Drafted by the local Inkling 2 Mini (via Basalt), reviewed, fixed where noted and tested by Claude.
// ticks.js - chart axis helpers (nice ticks and time buckets)

/** Compute nice tick values covering [min, max]. */
export function niceTicks(min, max, count = 5) {
  if (min === max) {
    if (min === 0) { min = 0; max = 1; }
    else { min = 0; max = max; }
    if (max < min) { const t = min; min = max; max = t; }
  }
  const range = max - min;
  const raw = range / Math.max(1, count);
  const exp = Math.floor(Math.log10(raw));
  const base = Math.pow(10, exp);
  let step = 10 * base;
  for (const m of [1, 2, 2.5, 5, 10]) {
    if (m * base >= raw) { step = m * base; break; }
  }
  const lo = Math.floor(min / step) * step;
  const hi = Math.ceil(max / step) * step;
  const ticks = [];
  const n = Math.round((hi - lo) / step);
  for (let i = 0; i <= n; i++) {
    ticks.push(Number((lo + i * step).toPrecision(12)));
  }
  return { ticks, step: Number(step.toPrecision(12)), lo: Number(lo.toPrecision(12)), hi: Number(hi.toPrecision(12)) };
}

/** Align a timestamp to the start of its bucket (hour / local midnight / local Monday midnight). */
function alignBucket(ms, size) {
  const d = new Date(ms);
  if (size === 'hour') { d.setMinutes(0, 0, 0); }
  else if (size === 'day') { d.setHours(0, 0, 0, 0); }
  else {
    d.setHours(0, 0, 0, 0);
    const dow = (d.getDay() + 6) % 7; // Monday = 0
    d.setDate(d.getDate() - dow);
  }
  return d.getTime();
}

/** Choose hour/day/week buckets covering [startMs, endMs]. */
export function timeBuckets(startMs, endMs, maxBuckets = 48) {
  const sizes = [
    { size: 'hour', ms: 3600000 },
    { size: 'day', ms: 86400000 },
    { size: 'week', ms: 604800000 },
  ];
  let fallback = null;
  for (const { size, ms } of sizes) {
    const s = alignBucket(startMs, size);
    const e = alignBucket(endMs, size);
    const starts = [];
    // step in calendar units, not fixed milliseconds, so daylight saving cannot shift the starts
    for (let d = new Date(s); d.getTime() <= e;) {
      starts.push(d.getTime());
      if (size === 'hour') d.setHours(d.getHours() + 1);
      else d.setDate(d.getDate() + (size === 'day' ? 1 : 7));
    }
    fallback = { size, ms, starts };
    if (starts.length <= maxBuckets) return fallback;
  }
  return fallback;
}

/** Run self-checks for the module. */
export function selfTest() {
  function check(cond, msg) { if (!cond) throw new Error('FAIL: ' + msg); }

  const r1 = niceTicks(0, 97);
  check(r1.step === 20, 'step 20');
  check(JSON.stringify(r1.ticks) === JSON.stringify([0, 20, 40, 60, 80, 100]), 'ticks [0..100]');

  const r2 = niceTicks(0, 0);
  check(r2.lo === 0 && r2.hi === 1, 'lo 0 hi 1');
  check(r2.ticks[0] === 0 && r2.ticks[r2.ticks.length - 1] === 1, 'ticks span [0,1]');

  const r3 = niceTicks(0.1, 0.87, 4);
  check(r3.step === 0.2 || r3.step === 0.25, 'step 0.2 or 0.25');
  check(r3.hi >= 0.87, 'hi >= 0.87');

  const t0 = new Date(2024, 0, 1, 10, 30, 0).getTime();
  const r4 = timeBuckets(t0, t0 + 6 * 3600000);
  check(r4.size === 'hour', '6h -> hour');
  check(r4.starts.length <= 7, '<= 7 starts');

  const r5 = timeBuckets(t0, t0 + 30 * 86400000);
  check(r5.size === 'day', '30d -> day');
  for (const s of r5.starts) {
    const d = new Date(s);
    check(d.getHours() === 0 && d.getMinutes() === 0 && d.getSeconds() === 0 && d.getMilliseconds() === 0, 'day start is local midnight');
  }

  const r6 = timeBuckets(t0, t0 + 365 * 86400000);
  check(r6.size === 'week', '365d -> week');

  return 'ok';
}

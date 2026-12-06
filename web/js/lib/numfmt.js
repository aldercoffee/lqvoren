// Drafted by the local Inkling 2 Mini (via Basalt), reviewed, fixed where noted and tested by Claude.
// numfmt.js — number formatting for a stats dashboard (Chinese UI)
export function compact(n) {
  if (n === null || n === undefined || Number.isNaN(n)) return '—';
  const sign = n < 0 ? '-' : '';
  const abs = Math.abs(n);
  const drop = s => (s.endsWith('.0') ? s.slice(0, -2) : s);
  if (Math.round(abs) < 1000) return sign + Math.round(abs);   // 999.6 rounds to 1000: fall through to "1k"
  if (abs < 1e6) {
    const v = abs / 1e3;
    if (parseFloat(v.toFixed(1)) >= 1000) {
      const m = abs / 1e6;
      return sign + drop(m.toFixed(1)) + 'M';
    }
    return sign + drop(v.toFixed(1)) + 'k';
  }
  if (abs < 1e9) {
    const v = abs / 1e6;
    if (parseFloat(v.toFixed(1)) >= 1000) {
      const b = abs / 1e9;
      return sign + drop(b.toFixed(1)) + 'B';
    }
    return sign + drop(v.toFixed(1)) + 'M';
  }
  const b = abs / 1e9;
  return sign + drop(b.toFixed(1)) + 'B';
}

export function exact(n) {
  if (n === null || n === undefined || Number.isNaN(n)) return '—';
  const r = Math.round(n);
  const s = Math.abs(r).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return (r < 0 ? '-' : '') + s;
}

export function money(x, symbol = '$') {
  if (x === null || x === undefined || Number.isNaN(x)) return '—';
  if (x > 0 && x < 0.01) return '< ' + symbol + '0.01';
  const sign = x < 0 ? '-' : '';
  return sign + symbol + Math.abs(x).toFixed(2);
}

export function pct(part, total, digits = 1) {
  if (part === null || part === undefined || total === null || total === undefined ||
      Number.isNaN(part) || Number.isNaN(total) || total === 0) return '—';
  return (part / total * 100).toFixed(digits) + '%';
}

export function duration(ms) {
  if (ms === null || ms === undefined || Number.isNaN(ms)) return '—';
  if (ms < 1000) return Math.round(ms) + ' ms';
  if (ms < 60000) return (ms / 1000).toFixed(1) + ' s';
  let m = Math.floor(ms / 60000);
  let s = Math.round((ms % 60000) / 1000);
  if (s === 60) { m += 1; s = 0; }
  return m + ' min ' + s + ' s';
}

export function selfTest() {
  function check(cond, msg) { if (!cond) throw new Error('FAIL: ' + msg); }
  check(compact(0) === '0', 'compact 0');
  check(compact(999) === '999', 'compact 999');
  check(compact(1234) === '1.2k', 'compact 1234');
  check(compact(12345) === '12.3k', 'compact 12345');
  check(compact(999949) === '999.9k', 'compact 999949');
  check(compact(999950) === '1M', 'compact 999950');
  check(compact(1234567) === '1.2M', 'compact 1234567');
  check(compact(9400000) === '9.4M', 'compact 9400000');
  check(compact(1.5e9) === '1.5B', 'compact 1.5e9');
  check(compact(1000) === '1k', 'compact 1000');
  check(compact(2000000) === '2M', 'compact 2000000');
  check(compact(-1200) === '-1.2k', 'compact negative');
  check(compact(null) === '—', 'compact null');
  check(exact(1234567.4) === '1,234,567', 'exact rounding');
  check(exact(null) === '—', 'exact null');
  check(money(12.345) === '$12.35', 'money rounding');
  check(money(0) === '$0.00', 'money zero');
  check(money(0.004) === '< $0.01', 'money tiny');
  check(money(null) === '—', 'money null');
  check(money(3, '€') === '€3.00', 'money euro');
  check(money(-1.5) === '-$1.50', 'money negative');
  check(pct(1, 3) === '33.3%', 'pct default');
  check(pct(1, 3, 0) === '33%', 'pct digits 0');
  check(pct(1, 0) === '—', 'pct zero total');
  check(pct(1, null) === '—', 'pct null total');
  check(duration(850) === '850 ms', 'duration ms');
  check(duration(1200) === '1.2 s', 'duration s');
  check(duration(125000) === '2 min 5 s', 'duration min');
  check(duration(null) === '—', 'duration null');
  return 'ok';
}

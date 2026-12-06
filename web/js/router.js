// Hash routes: #run, #models, #profiles?id=..., #api, #logs?errors=1, #settings
const subs = new Set();

export function current() {
  const raw = location.hash.replace(/^#/, '') || 'run';
  const [page, qs] = raw.split('?');
  return { page, params: Object.fromEntries(new URLSearchParams(qs || '')) };
}

export function go(page, params = {}) {
  const qs = new URLSearchParams(params).toString();
  const target = '#' + page + (qs ? '?' + qs : '');
  if (location.hash === target) subs.forEach(fn => fn(current()));
  else location.hash = target;
}

export function onRoute(fn) { subs.add(fn); return () => subs.delete(fn); }
window.addEventListener('hashchange', () => subs.forEach(fn => fn(current())));

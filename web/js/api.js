// Thin client for the launcher's HTTP/JSON API. No logic lives here beyond transport.
export class ApiError extends Error {
  constructor(message, status, details) { super(message); this.status = status; this.details = details || []; }
}

async function call(method, path, body) {
  const opts = { method, headers: { 'X-Launcher': '1' } };
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  let res;
  // A request that gets no answer for a long time is usually not a dead backend but a browser with all of its 6
  // connections to this address in use (many launcher tabs open): say so instead of leaving a click that does nothing.
  const slow = setTimeout(() => api.onSlow && api.onSlow(path), 10000);
  try {
    res = await fetch(path, opts);
  } catch (e) {
    throw new ApiError('Cannot reach the lqvoren backend (did it quit?)', 0);
  } finally {
    clearTimeout(slow);
  }
  let data = null;
  try { data = await res.json(); } catch { /* empty */ }
  if (!res.ok) throw new ApiError((data && data.error) || `HTTP ${res.status}`, res.status, data && data.details);
  return data;
}

export const api = {
  onSlow: null,
  get: p => call('GET', p),
  post: (p, b = {}) => call('POST', p, b),
  put: (p, b) => call('PUT', p, b),
  del: p => call('DELETE', p),
};

// Server-sent events with automatic reconnect; `handlers` maps event names to callbacks.
export function stream(url, handlers, { onState } = {}) {
  let es = null, closed = false, retry = 500;
  const open = () => {
    if (closed) return;
    const u = typeof url === 'function' ? url() : url;
    es = new EventSource(u);
    es.onopen = () => { retry = 500; onState && onState(true); };
    for (const [ev, fn] of Object.entries(handlers)) {
      es.addEventListener(ev, e => { try { fn(JSON.parse(e.data)); } catch (err) { console.error(err); } });
    }
    es.onerror = () => {
      onState && onState(false);
      es.close();
      if (!closed) setTimeout(open, retry);
      retry = Math.min(retry * 2, 8000);
    };
  };
  open();
  return { close() { closed = true; es && es.close(); } };
}

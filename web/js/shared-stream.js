// One live connection for all open tabs of the launcher.
//
// Browsers allow only 6 simultaneous connections per address, and a server-sent-events stream holds one for as long as
// the page is open. A few forgotten launcher tabs (every restart opens another) used up all six: from then on nothing
// the page asked for got an answer, and it looked like the backend had died. So here one tab - whichever holds the
// Web Lock - keeps the stream open and hands every event to the other tabs through a BroadcastChannel. When that tab
// is closed another one takes over. Without these two APIs it falls back to a stream of its own.
import { stream } from './api.js';

export function sharedStream(key, url, handlers, { onState } = {}) {
  if (!('locks' in navigator) || typeof BroadcastChannel === 'undefined') return stream(url, handlers, { onState });

  const bc = new BroadcastChannel(`lqvoren-${key}`);
  const last = {};                        // newest event of each kind, for a tab that opens later
  let lastOk = null, closed = false, release = null, own = null;

  const deliver = (ev, data) => { try { handlers[ev] && handlers[ev](data); } catch (e) { console.error(e); } };
  const setState = ok => { try { onState && onState(ok); } catch (e) { console.error(e); } };

  bc.onmessage = e => {
    const m = e.data || {};
    if (m.t === 'hello') {                // someone just opened: if this tab is the one with the stream, catch it up
      if (own) {
        if (lastOk !== null) bc.postMessage({ t: 'state', ok: lastOk });
        for (const [ev, data] of Object.entries(last)) bc.postMessage({ t: 'ev', ev, data });
      }
    } else if (m.t === 'ev') deliver(m.ev, m.data);
    else if (m.t === 'state') setState(m.ok);
  };

  navigator.locks.request(`lqvoren-${key}`, () => new Promise(resolve => {
    if (closed) return resolve();
    release = resolve;
    const wrapped = {};
    for (const ev of Object.keys(handlers)) {
      wrapped[ev] = data => { last[ev] = data; deliver(ev, data); bc.postMessage({ t: 'ev', ev, data }); };
    }
    own = stream(url, wrapped, { onState: ok => { lastOk = ok; setState(ok); bc.postMessage({ t: 'state', ok }); } });
  })).catch(e => console.error(e));

  bc.postMessage({ t: 'hello' });
  return {
    close() {
      closed = true;
      if (own) own.close();
      own = null;
      if (release) release();
      bc.close();
    },
  };
}

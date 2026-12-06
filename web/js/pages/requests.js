// Requests: the requests Basalt keeps in memory (the last 100 per model) with their input, output, thinking, tool calls
// and raw response; the queue, best figures, conversation cache and totals; answer now and clear.
import { h, mount, remount, setChildren, icon, button, card, chip, snackbar, confirmDialog, copyText, fmt, iconButton,
  loadingIndicator } from '../ui.js';
import { api } from '../api.js';
import { store, on } from '../store.js';
import { SHAPES } from '../shapes.js';
import { compact, exact, money, duration } from '../lib/numfmt.js';
import { PHASE } from './monitor.js';
import { current, go } from '../router.js';
import { dateLocale } from '../i18n.js';

const APIS = { '/v1/chat/completions': 'OpenAI Chat', '/v1/messages': 'Anthropic', '/v1/responses': 'Responses' };
const STATES = { queued: 'Queued', prompt: 'Reading prompt', thinking: 'Thinking…', answering: 'Answering', generating: 'Generating', completed: 'Done', error: 'Error', cancelled: 'Cancelled' };
const RUNNING = r => !r.finished_at;

export function requestsPage(root) {
  let list = [], selected = current().params.id || null, detail = null, loadingDetail = false;
  const listEl = h('div', { class: 'rq-list', role: 'list' });
  const detailEl = h('aside', { class: 'rq-detail', 'aria-label': 'Request details' });
  const sideEl = h('div', { class: 'rq-side' });
  const empty = h('div', { class: 'empty' }, h('div', { class: 'empty-shape', style: { clipPath: SHAPES.pentagon } }),
    h('h3', {}, 'The engine is not running'), h('p', { class: 'muted' }, 'After starting, recent requests show up here (the engine keeps only the last 100 per model in memory; they are gone after a restart).'));
  const main = h('div', { class: 'rq-main' }, sideEl, h('div', { class: 'rq-layout' }, h('div', { class: 'rq-left' }, listEl), detailEl));
  mount(root, h('div', { class: 'page page-requests' },
    h('div', { class: 'page-title-row' }, h('h1', { class: 'display' }, 'Requests'),
      h('div', { class: 'title-actions' },
        button({ label: 'Refresh', icon: 'refresh', variant: 'text', onClick: () => load() }),
        button({ label: 'Clear list', icon: 'delete_sweep', variant: 'text', onClick: clearAll }))),
    empty, main));

  async function load() {
    if (!store.live?.state && store.status?.state !== 'external') { empty.hidden = false; main.hidden = true; return; }
    try {
      const d = await api.get('/api/requests');
      list = d.requests || [];
      empty.hidden = true; main.hidden = false;
    } catch (e) {
      if (e.status === 503) { empty.hidden = false; main.hidden = true; return; }
      mount(listEl, h('p', { class: 'error-text' }, e.message)); return;
    }
    renderList();
    if (selected) loadDetail(selected, false);
  }

  const rows = new Map();                     // request id -> its button, kept so a refresh only rewrites what it shows
  function renderList() {
    if (!list.length) { rows.clear(); mount(listEl, h('p', { class: 'muted pad-s' }, 'No requests yet.')); return; }
    for (const id of rows.keys()) if (!list.some(r => r.id === id)) rows.delete(id);
    setChildren(listEl, list.map(r => {
      const t = r.timings || {}, u = r.usage || {};
      const inTok = (t.prompt_n ?? null) != null ? (t.prompt_n + (t.cache_n || 0)) : (u.prompt_tokens ?? u.input_tokens);
      const outTok = t.predicted_n ?? u.completion_tokens ?? u.output_tokens;
      const st = r.error ? 'error' : (r.state || '');
      let row = rows.get(r.id);
      if (!row) {
        const id = r.id;
        row = h('button', { type: 'button', role: 'listitem', onclick: () => { selected = id; renderList(); loadDetail(id, true); } });
        rows.set(id, row);
      }
      row.className = `rq-item${r.id === selected ? ' selected' : ''}${RUNNING(r) ? ' running' : ''}${r.error ? ' failed' : ''}`;
      const name = APIS[r.path] || r.path;
      const tone = r.error ? 'error' : RUNNING(r) ? 'primary' : 'neutral';
      const when = new Date(r.started_at * 1000).toLocaleTimeString(dateLocale(), { hour12: false });
      const meta = `${r.model || ''} · in ${compact(inTok)} · out ${compact(outTok)}`
        + (t.predicted_per_second ? ` · ${t.predicted_per_second} tok/s` : '') + (r.wallclock_s ? ` · ${r.wallclock_s.toFixed(1)} s` : '');
      return remount(row, [name, st, tone, when, meta], () => [
        h('span', { class: 'rq-top' }, h('b', {}, name), chip(STATES[st] || st, { tone }), h('span', { class: 'rq-time tnum muted small' }, when)),
        h('span', { class: 'rq-meta muted small tnum' }, meta)]);
    }));
  }

  async function loadDetail(id, spin) {
    if (loadingDetail) return;
    loadingDetail = true;
    if (spin) mount(detailEl, h('div', { class: 'center-pad' }, loadingIndicator(40)));
    try {
      detail = await api.get('/api/requests/' + encodeURIComponent(id));
      renderDetail();
    } catch (e) {
      mount(detailEl, h('p', { class: 'muted pad-s' }, e.message));
    } finally { loadingDetail = false; }
  }

  // The detail panel is refreshed while its request runs. Its parts are kept as long as the same request is shown, so
  // that an opened section, its scroll position and the button under the pointer stay.
  const parts = new Map();
  let partsFor = null;
  const part = (name, key, build) => {                    // built again only when what it shows changes
    const k = JSON.stringify(key);
    let p = parts.get(name);
    if (!p || p.key !== k) parts.set(name, p = { key: k, el: build() });
    return p.el;
  };
  const pretty = text => { try { return JSON.stringify(JSON.parse(text), null, 2); } catch { return text; } };
  const setText = (el, text) => { if (el.textContent !== text) el.textContent = text; };

  function section(title, text, { open = false, mono = false, json = false } = {}) {
    if (!text) return null;
    let p = parts.get('sec:' + title);
    if (!p) {
      const count = h('span', { class: 'muted small' });
      const pre = h('pre', { class: `rq-text${mono ? ' mono' : ''}` });
      const el = h('details', { class: 'rq-sec', open: open || undefined },
        h('summary', {}, icon('expand_more', 'adv-chev'), h('span', {}, title), count, h('span', { class: 'param-spacer' }),
          iconButton({ icon: 'content_copy', label: 'Copy' + title, onClick: e => { e.preventDefault(); copyText(pre.textContent, title); } })),
        pre);
      parts.set('sec:' + title, p = { el, pre, count, text: null });
    }
    if (p.text !== text) {                                // the text grows while the answer streams: only it is rewritten
      p.text = text;
      const shown = json ? pretty(text) : text;
      p.pre.textContent = shown;
      p.count.textContent = ` ${compact(shown.length)} chars`;
    }
    return p.el;
  }

  function toolCalls(calls) {
    if (!calls.length) return null;
    let p = parts.get('calls');
    if (!p) {
      const label = h('span', {}), box = h('div', {});
      const el = h('details', { class: 'rq-sec', open: true }, h('summary', {}, icon('expand_more', 'adv-chev'), label), box);
      parts.set('calls', p = { el, label, box, items: [] });
    }
    setText(p.label, `Tool calls (${calls.length})`);
    setChildren(p.box, calls.map((tc, i) => {
      let it = p.items[i];
      if (!it) {
        const name = h('b', { class: 'mono', translate: 'no' }), id = h('span', { class: 'muted small mono' }), pre = h('pre', { class: 'rq-text mono' });
        const el = h('div', { class: 'rq-tool' }, h('div', { class: 'rq-tool-head' }, icon('build'), name, id, h('span', { class: 'param-spacer' }),
          iconButton({ icon: 'content_copy', label: 'Copy parameters', onClick: () => copyText(pre.textContent, 'Parameters') })), pre);
        it = p.items[i] = { el, name, id, pre };
      }
      setText(it.name, tc.name || '?');
      setText(it.id, tc.id || '');
      setText(it.pre, pretty(tc.arguments || ''));
      return it.el;
    }));
    return p.el;
  }

  function renderDetail() {
    const d = detail;
    if (!d) { mount(detailEl, h('p', { class: 'muted pad-s' }, 'Select a request to see details')); return; }
    const t = d.timings || {}, u = d.usage || {};
    const run = RUNNING(d);
    const phase = run ? (store.live?.state?.live?.phase) : null;
    detailEl.classList.toggle('running', run);
    if (partsFor !== d.id) { parts.clear(); partsFor = d.id; }
    const state = run ? [STATES[d.state] || d.state || 'Running', phase ? ` · ${PHASE[phase] || phase}` : ''] : null;
    const kpis = [
      ['Input', exact((t.prompt_n ?? 0) + (t.cache_n ?? 0) || u.prompt_tokens || u.input_tokens)],
      ['of which cache reused', exact(t.cache_n ?? (u.prompt_tokens_details || {}).cached_tokens)],
      ['Output', exact(t.predicted_n ?? u.completion_tokens ?? u.output_tokens)],
      ['Decode', t.predicted_per_second ? `${t.predicted_per_second} tok/s` : '—'],
      ['Prefill', t.prompt_per_second && (t.prompt_n ?? 0) >= 64 ? `${Math.round(t.prompt_per_second)} tok/s` : (t.prompt_per_second ? '— (prompt too short)' : '—')],
      ['First token', d.first_token_s != null ? `${d.first_token_s.toFixed(2)} s` : '—'],
      ['Total time', d.wallclock_s != null ? duration(d.wallclock_s * 1000) : '—'],
      ['Draft accepted', t.draft_n ? `${Math.round(t.draft_n_accepted / t.draft_n * 100)}%` : '—']];
    const truncated = [d.input_truncated, d.output_truncated, d.reasoning_truncated, d.response_truncated].some(Boolean);
    setChildren(detailEl, [
      part('head', [run, d.path, d.model, d.started_at, d.stream, d.response_format], () => h('div', { class: 'rq-dhead' },
        iconButton({ icon: 'arrow_back', label: 'Back to the list', onClick: () => { selected = null; detail = null; detailEl.classList.remove('open'); renderList(); } }),
        h('div', { class: 'card-titles' }, h('h3', { class: 'card-title' }, `${APIS[d.path] || d.path} · ${d.model || ''}`),
          h('div', { class: 'card-sub mono' }, `${d.id} · ${fmt.time(d.started_at)}${d.stream ? ' · streaming' : ''}${d.response_format ? ' · ' + d.response_format : ''}`)),
        run ? button({ label: 'Answer now', icon: 'fast_forward', variant: 'tonal', onClick: answerNow,
          title: 'Stop thinking and start answering' }) : null)),
      state ? part('live', state, () => h('p', { class: 'rq-live' }, icon('bolt'), state[0], state[1])) : null,
      d.error ? part('error', [d.error, d.http_status], () => h('div', { class: 'error-box' },
        h('div', { class: 'error-title' }, icon('report'), `Error (HTTP ${d.http_status ?? '—'})`),
        h('code', { class: 'error-line' }, typeof d.error === 'string' ? d.error : JSON.stringify(d.error)))) : null,
      part('kpis', kpis, () => h('div', { class: 'rq-kpis' }, kpis.map(([k, v]) => kpi(k, v)))),
      section('Input', d.input, { mono: true, json: true }),
      section('Reasoning', d.reasoning, {}),
      section('Output', d.output, { open: true }),
      toolCalls(d.tool_calls || []),
      (d.tools || []).length ? part('tools', d.tools, () => h('details', { class: 'rq-sec' },
        h('summary', {}, icon('expand_more', 'adv-chev'), `Tools provided in the request (${d.tools.length})`),
        h('ul', { class: 'rq-tools', translate: 'no' }, d.tools.map(tl => h('li', {}, h('b', { class: 'mono' }, tl.name), tl.description ? ' — ' + tl.description : '',
          (tl.params || []).length ? h('div', { class: 'muted small mono' }, tl.params.map(p => `${p.name}${p.required ? '*' : ''}: ${p.type}`).join(' · ')) : null))))) : null,
      section('Raw response', d.response, { mono: true, json: !d.stream }),
      truncated ? part('truncated', true, () => h('p', { class: 'muted small' }, icon('content_cut'),
        'Some content is too long; the engine keeps only the first 131,072 characters.')) : null]);
    detailEl.classList.add('open');
  }
  const kpi = (k, v) => h('div', { class: 'kstat' }, h('span', { class: 'muted small' }, k), h('b', { class: 'tnum' }, v ?? '—'));

  async function answerNow() {
    try { await api.post(`/api/requests/${encodeURIComponent(detail.id)}/answer-now`); snackbar('Asked it to stop thinking and answer'); }
    catch (e) { snackbar(e.status === 409 ? 'Answering or finished' : e.message, { error: e.status !== 409 }); }
  }

  async function clearAll() {
    if (!(await confirmDialog('Clear the request list?', "Clears finished request records from the engine's memory (running ones are kept). Statistics page data is not affected.", 'Clear', true))) return;
    try { await api.post('/api/requests/clear'); selected = null; detail = null; mount(detailEl); load(); } catch (e) { snackbar(e.message, { error: true }); }
  }

  // ---- queue, best, conversation cache, totals (from the live snapshot)
  let side = null;                              // the cards are built once; a snapshot only changes their figures
  const figures = (box, pairs) => remount(box, pairs, () => pairs.map(([k, v]) => kpi(k, v)));
  function buildSide() {
    const box = () => h('div', { class: 'rq-kpis' });
    const s = { queue: box(), totals: box(), cache: box(), best: box() };
    mount(sideEl, h('div', { class: 'rq-cards' },
      card('Queue', { icon: 'queue', cls: 'rq-card' }, s.queue),
      card('Totals (Basalt)', { icon: 'functions', cls: 'rq-card', actions: [button({ label: 'Statistics page', variant: 'text', size: 's', onClick: () => go('stats') })] }, s.totals),
      card('Conversation cache', { icon: 'cached', cls: 'rq-card' }, s.cache),
      card('Best record', { icon: 'military_tech', cls: 'rq-card' }, s.best)));
    return s;
  }
  function renderSide() {
    const s = store.live?.state;
    if (!s) { side = null; mount(sideEl); return; }
    const live = s.live || {}, conv = s.conversation || {}, tot = s.totals || {}, best = s.best || {};
    const queue = live.queue || [];
    const cur = store.settings?.prices?.currency || '$';
    side ||= buildSide();
    figures(side.queue, [['In flight', `${live.slots?.active ?? '—'} / ${live.slots?.total ?? '—'} lanes`], ['Queued', exact(live.queued ?? queue.length)],
      ['Status', live.phase ? (PHASE[live.phase] || live.phase) : (live.state === 'idle' ? 'Free' : live.state || '—')]]);
    figures(side.totals, [['Requests', exact(tot.requests)], ['Input', compact(tot.prompt)], ['of which reused', compact(tot.reused)],
      ['Output', compact(tot.written)], ['Equivalent', tot.cost_usd != null ? money(tot.cost_usd, cur) : '—'],
      ['Since', tot.since ? new Date(tot.since * 1000).toLocaleDateString(dateLocale()) : '—']]);
    figures(side.cache, [['Parked', exact(conv.parked)], ['Used', conv.bytes != null ? fmt.size(conv.bytes) : '—'], ['Evicted', exact(conv.evictions)],
      ['Deny', exact(conv.refused)], ['Restored', exact(conv.restored)], ['Restore time', conv.restored_ms != null ? `${Math.round(conv.restored_ms)} ms` : '—']]);
    figures(side.best, [['Fastest decode', bestRate(best.decode)], ['Fastest prefill', bestRate(best.prefill)]]);
  }
  const bestRate = b => {
    if (!b) return '—';
    const v = b.tok_s ?? b.rate ?? b.decode_tok_s ?? b.prefill_tok_s;
    return typeof v === 'number' ? `${v.toFixed(1)} tok/s` : '—';
  };

  load();
  renderSide();
  let lastReq = null;
  const offs = [on('live', l => {
    renderSide();
    const top = (l.state?.requests || [])[0]?.id;
    const busy = l.state?.live?.state && l.state.live.state !== 'idle';
    if (top !== lastReq || busy) { lastReq = top; load(); }
  })];
  return () => offs.forEach(f => f());
}

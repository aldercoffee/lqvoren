// Logs: the live console of Basalt (server lines, engine log lines and the launcher's own), with error highlighting.
import { h, mount, icon, button, buttonGroup, textField, switchEl, snackbar, copyText, iconButton } from '../ui.js';
import { api, stream } from '../api.js';
import { current } from '../router.js';
import { store } from '../store.js';
import { compact, exact } from '../lib/numfmt.js';
import { dateLocale, tr } from '../i18n.js';

const MAX = 6000;

// the engine's long conversation cache lines, shortened as Basalt's own page shows them (click shows the raw line)
export function shortLog(msg) {
  const k = n => (n >= 1000 ? `${Math.round(n / 1000)}k` : String(n)), g = b => `${(b / 1024 ** 3).toFixed(1)} GiB`;
  let m = /conversation cache: parked (\d+) tokens in [\d.]+ ms; parked=(\d+) bytes=(\d+)/.exec(msg);
  if (m) return `cache: parked ${k(+m[1])} tokens · ${m[2]} cached · ${g(+m[3])}`;
  m = /conversation cache: restored (\d+) tokens \(\w+\) in ([\d.]+) ms/.exec(msg);
  return m ? `cache: restored ${k(+m[1])} tokens in ${Math.round(+m[2])} ms` : msg;
}

export function logsPage(root) {
  const params = current().params;
  let filter = params.errors ? 'problems' : 'all';
  let src = 'all', query = '', follow = true;
  let lines = [];
  const view = h('div', { class: 'log-view mono', role: 'log', 'aria-live': 'off', tabindex: '0' });
  const counts = h('span', { class: 'log-counts' });
  const errNav = h('div', { class: 'err-nav' });
  const connBanner = h('div', { class: 'pending-banner', hidden: true }, icon('cloud_off'), h('span', {}, 'Log connection lost, reconnecting; it resumes from the break point after reconnecting.'));
  const footer = h('div', { class: 'log-footer mono' });

  mount(root, h('div', { class: 'page page-logs' },
    h('div', { class: 'page-title-row' }, h('h1', { class: 'display' }, 'Logs'),
      h('div', { class: 'title-actions' },
        button({ label: 'Copy visible content', icon: 'content_copy', variant: 'text', onClick: () => copyText(visible().map(l => l.text).join('\n'), 'Logs') }),
        button({ label: 'Open the engine logs folder', icon: 'folder_open', variant: 'text', onClick: () => api.post('/api/open', { what: 'engine-log' }).catch(e => snackbar(e.message, { error: true })) }),
        button({ label: 'Clear', icon: 'delete_sweep', variant: 'text', onClick: async () => { await api.post('/api/logs/clear'); lines = []; render(); } }))),
    h('div', { class: 'log-toolbar' },
      buttonGroup({ options: [{ value: 'all', label: 'All' }, { value: 'problems', label: 'Warnings and errors' }], value: filter, label: 'Level', onChange: v => { filter = v; render(); } }),
      buttonGroup({ options: [{ value: 'all', label: 'All sources' }, { value: 'server', label: 'Server' }, { value: 'engine', label: 'Engine' }, { value: 'launcher', label: 'lqvoren' }], value: src, label: 'Source', onChange: v => { src = v; render(); } }),
      textField({ label: 'Search', value: '', onInput: v => { query = v.toLowerCase(); render(); } }),
      switchEl({ checked: follow, label: 'Auto-scroll', onChange: c => { follow = c; if (c) view.scrollTop = view.scrollHeight; } }),
      counts),
    connBanner, errNav, view, footer));

  const visible = () => lines.filter(l => (filter === 'all' || l.level !== 'info') && (src === 'all' || l.src === src)
    && (!query || l.text.toLowerCase().includes(query)));

  function lineEl(l) {
    const t = new Date(l.t * 1000).toLocaleTimeString(dateLocale(), { hour12: false });
    const short = shortLog(l.text);
    // an engine's own output stays as it was written
    const text = h('span', { class: `log-text${short !== l.text ? ' log-short' : ''}`, translate: l.src === 'launcher' ? undefined : 'no',
      title: short !== l.text ? tr('Click once to see the original') : undefined }, short);
    if (short !== l.text) text.addEventListener('click', () => { text.textContent = text.textContent === short ? l.text : short; });
    return h('div', { class: `log-line lv-${l.level} src-${l.src}`, id: `l${l.seq}` },
      h('span', { class: 'log-time' }, t), h('span', { class: 'log-src' }, SRC[l.src] || l.src),
      l.level === 'error' ? icon('error', 'log-ic') : l.level === 'warn' ? icon('warning', 'log-ic') : null, text);
  }
  const SRC = { server: 'Service', engine: 'Engine', launcher: 'lqvoren' };

  function render() {
    const vis = visible();
    mount(view, vis.slice(-3000).map(lineEl));
    if (!vis.length) view.append(h('div', { class: 'log-empty' }, lines.length ? 'No rows match the filter' : 'No logs yet. Engine output shows here live after the engine starts.'));
    renderCounts();
    if (follow) view.scrollTop = view.scrollHeight;
  }

  function renderCounts() {
    const errs = lines.filter(l => l.level === 'error');
    const warns = lines.filter(l => l.level === 'warn').length;
    mount(counts, `${lines.length} lines · `, h('span', { class: errs.length ? 'error-text' : '' }, `${errs.length} errors`), ` · ${warns} warnings`);
    if (errs.length) {
      let i = errs.length - 1;
      const jump = () => {
        const el = document.getElementById('l' + errs[i].seq);
        if (!el) { filter = 'all'; src = 'all'; render(); }
        const target = document.getElementById('l' + errs[i].seq);
        if (target) { follow = false; target.scrollIntoView({ block: 'center' }); target.classList.add('flash'); setTimeout(() => target.classList.remove('flash'), 1600); }
      };
      mount(errNav, icon('error'), h('span', {}, `Latest error: `), h('code', { class: 'mono' }, errs[errs.length - 1].text.slice(0, 200)),
        iconButton({ icon: 'arrow_upward', label: 'Previous error', onClick: () => { i = Math.max(0, i - 1); jump(); } }),
        iconButton({ icon: 'arrow_downward', label: 'Next error', onClick: () => { i = Math.min(errs.length - 1, i + 1); jump(); } }),
        button({ label: 'Locate', variant: 'text', size: 's', onClick: jump }));
      errNav.hidden = false;
    } else errNav.hidden = true;
  }

  let pending = [];
  let raf = 0;
  const s = stream(() => `/api/logs/stream?after=${lines.length ? lines[lines.length - 1].seq : 0}`, {
    hello: hi => {
      // lines that left the launcher's buffer while this page was not connected
      const last = lines.length ? lines[lines.length - 1].seq : 0;
      if (last && hi.first > last + 1) {
        pending.push({ seq: hi.first - 0.5, t: Date.now() / 1000, src: 'launcher', level: 'warn', text: `${hi.first - last - 1} log lines were pushed out of the buffer while disconnected` });
        if (!raf) raf = requestAnimationFrame(flush);
      }
    },
    lines: items => {
      pending.push(...items);
      if (!raf) raf = requestAnimationFrame(flush);
    },
  }, { onState: ok => { connBanner.hidden = ok; } });
  function flush() {
    raf = 0;
    const fresh = pending; pending = [];
    const lastSeq = lines.length ? lines[lines.length - 1].seq : 0;
    const add = fresh.filter(l => l.seq > lastSeq || !Number.isInteger(l.seq));
    if (add.length && lines.length && add[0].seq < lastSeq) lines = [];   // the buffer was cleared or restarted
    lines.push(...add);
    if (lines.length > MAX) lines = lines.slice(-MAX);
    const vis = add.filter(l => (filter === 'all' || l.level !== 'info') && (src === 'all' || l.src === src) && (!query || l.text.toLowerCase().includes(query)));
    view.querySelector('.log-empty')?.remove();
    for (const l of vis) view.appendChild(lineEl(l));
    while (view.childElementCount > 3000) view.firstElementChild.remove();
    renderCounts();
    renderFooter();
    if (follow) view.scrollTop = view.scrollHeight;
  }
  function renderFooter() {
    const l = lines[lines.length - 1];
    const tot = store.live?.state?.totals;
    mount(footer, l ? h('span', { class: `log-foot-line lv-${l.level}`, translate: l.src === 'launcher' ? undefined : 'no' }, shortLog(l.text)) : h('span', { class: 'muted' }, '—'),
      tot ? h('span', { class: 'log-foot-tot tnum' }, `${exact(tot.requests)} requests · in ${compact(tot.prompt)} · out ${compact(tot.written)}`) : null);
  }
  view.addEventListener('scroll', () => {
    const atBottom = view.scrollHeight - view.scrollTop - view.clientHeight < 40;
    if (!atBottom && follow) { follow = false; root.querySelector('.log-toolbar input[role=switch]').checked = false; }
  });
  render();
  if (params.errors) setTimeout(() => errNav.querySelector('button:last-child')?.click(), 400);
  return () => { s.close(); cancelAnimationFrame(raf); };
}

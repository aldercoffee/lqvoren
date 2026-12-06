// Monitor: live decode / prefill speed, where experts live, the request lanes and the hardware — Basalt's own status page,
// redone in the launcher's design. Every field is optional (other Basalt versions): a missing one shows "—".
import { h, mount, remount, setChildren, icon, card, chip, fmt, helpTip, textField, button, snackbar } from '../ui.js';
import { api } from '../api.js';
import { store, on } from '../store.js';
import { sparkline, rollingNumber } from '../charts.js';
import { SHAPES } from '../shapes.js';
import { compact, exact, pct } from '../lib/numfmt.js';

const TIERS = [
  { label: 'VRAM', color: 'var(--md-sys-color-primary)' },
  { label: 'Second card', color: 'var(--md-sys-color-secondary)' },
  { label: 'RAM (CPU)', color: 'var(--md-sys-color-tertiary)' },
  { label: 'SSD', color: 'var(--md-sys-color-error)' },
];
const n = v => (typeof v === 'number' && isFinite(v) ? v : null);
const dash = (v, f = x => x) => (n(v) == null ? '—' : f(v));

export function monitorPage(root) {
  // ---- speed cards
  const speed = (title, ic, digits = 1) => {
    const num = rollingNumber(v => (v == null ? '—' : v.toFixed(digits)), 'speed-num');
    const sub = h('div', { class: 'speed-sub muted small' });
    const spark = sparkline({ width: 320, height: 64, label: title + ' 60-second curve' });
    const tip = helpTip('');
    const el = h('section', { class: 'card speed-card' },
      h('div', { class: 'speed-head' }, icon(ic, 'card-icon'), h('h3', { class: 'card-title' }, title), tip),
      h('div', { class: 'speed-row' }, num, h('span', { class: 'speed-unit' }, 'tok/s')), sub, spark);
    return { el, num, sub, spark, tip };
  };
  const dec = speed('Decode speed', 'speed');
  const pre = speed('Prefill speed', 'input', 0);

  // ---- experts map: 640 sampled experts as small rounded squares
  const N = 640;
  const map = h('div', { class: 'xmap', role: 'img', 'aria-label': 'Expert map' });
  const cells = Array.from({ length: N }, () => { const c = h('i', {}); map.append(c); return c; });
  const xlegend = h('div', { class: 'xlegend' });
  const xtitle = h('h3', { class: 'card-title' }, 'Expert map');
  const xsub = h('div', { class: 'card-sub' });
  const xcard = h('section', { class: 'card xcard' },
    h('header', { class: 'card-head' }, icon('grid_view', 'card-icon'), h('div', { class: 'card-titles' }, xtitle, xsub),
      helpTip('Each square is a sampled expert (640 sampled uniformly per layer). Color = where it currently lives; brighter = used more often in recent decoding; outer glow = called outside the GPU in the last second.')),
    map, xlegend);

  const slotsEl = h('div', { class: 'slots' });
  const hwEl = h('div', { class: 'hw' });
  const empty = h('div', { class: 'empty mon-empty' }, h('div', { class: 'empty-shape loader-like', style: { clipPath: SHAPES.flower8 } }),
    h('h3', {}, 'The engine is not running'), h('p', { class: 'muted' }, 'After starting on the Run page, speed, experts, requests and hardware show here live.'));
  const body = h('div', { class: 'mon-body' },
    h('div', { class: 'mon-speeds' }, dec.el, pre.el), xcard,
    card('Request lanes', { icon: 'view_column', cls: 'span-all',
      subtitle: 'Requests the engine can work on at the same time. These are not graphics cards: those are under Hardware below.' }, slotsEl),
    card('Hardware', { icon: 'developer_board', cls: 'span-all' }, hwEl));
  const banner = h('div', { class: 'pending-banner', hidden: true });
  mount(root, h('div', { class: 'page page-monitor' }, h('div', { class: 'page-title-row' }, h('h1', { class: 'display' }, 'Monitor')),
    banner, empty, body));

  function render() {
    const L = store.live || {};
    const s = L.state;
    const running = ['running', 'busy', 'unloaded', 'loading', 'starting'].includes(store.status?.state) || store.status?.state === 'external';
    banner.hidden = !(running && !L.connected && L.error);
    if (!banner.hidden) mount(banner, icon('cloud_off'), h('span', {}, h('span', {}, L.error), ' ', h('span', {}, '(reconnecting)')));  // translated apart
    empty.hidden = !!s;
    body.hidden = !s;
    if (!s) return;
    if (document.hidden) return;                       // paused while the tab is hidden
    const live = s.live || {}, hist = s.history || {}, best = s.best || {}, reqs = s.requests || [];
    const last = reqs[0] || {};
    // decode
    const busy = live.state && live.state !== 'idle';
    dec.num.set(busy ? n(live.tok_s) : n(last.decode_tok_s));
    mount(dec.sub, busy ? `Generating · ${live.phase ? PHASE[live.phase] || live.phase : ''}` : (last.decode_tok_s ? `Last request · ${fmt.time(last.time)}` : 'No requests yet'));
    dec.spark.update(hist.tok_s);
    dec.tip.querySelector('.tip').textContent = best.decode ? `Fastest decode: ${dash(best.decode.tok_s ?? best.decode.rate, v => v.toFixed(1))} tok/s\nConversation cache: ${convText(s.conversation)}` : `Conversation cache: ${convText(s.conversation)}`;
    // prefill: the last read of at least 512 new tokens when idle
    const lastRead = reqs.find(r => (r.prompt_tokens || 0) - (r.reused || 0) >= 512 && r.prompt_ms);
    const preRate = lastRead ? ((lastRead.prompt_tokens - (lastRead.reused || 0)) / (lastRead.prompt_ms / 1000)) : null;
    pre.num.set(busy && n(live.prefill_tok_s_mean) ? live.prefill_tok_s_mean : preRate);
    mount(pre.sub, lastRead ? `Last long prompt · ${compact(lastRead.prompt_tokens)} tokens, cache hit ${pct(lastRead.reused || 0, lastRead.prompt_tokens, 0)}` : 'No prompts with more than 512 new tokens yet');
    pre.spark.update(hist.prefill_tok_s_mean);
    pre.tip.querySelector('.tip').textContent = best.prefill ? `Fastest prefill: ${dash(best.prefill.tok_s ?? best.prefill.rate, v => Math.round(v))} tok/s` : 'Fastest prefill: —';
    renderExperts(s);
    renderSlots(s.slots || []);
    renderHardware(s);
  }

  function convText(c) {
    if (!c || !Object.keys(c).length) return '—';
    return `Parked ${dash(c.parked)} segments · ${c.bytes ? fmt.size(c.bytes) : '—'} · restored ${dash(c.restored)} times`;
  }

  function renderExperts(s) {
    const m = s.experts_map;
    if (!m || !Array.isArray(m.tier)) { mount(xsub, 'This model has no expert data (dense model or old version)'); return; }
    const counts = [0, 0, 0, 0];
    const maxRecent = Math.max(1e-6, ...(m.recent || []).filter(v => typeof v === 'number'));
    for (let i = 0; i < N; i++) {
      const t = m.tier[i];
      const c = cells[i];
      if (t == null) { c.style.opacity = '0.08'; continue; }
      counts[t] = (counts[t] || 0) + 1;
      const recent = (m.recent || [])[i] || 0;
      const routed = (m.routed || [])[i] || 0;
      c.style.background = TIERS[t]?.color || 'var(--md-sys-color-outline)';
      c.style.opacity = String(0.22 + 0.78 * Math.sqrt(recent / maxRecent));
      c.classList.toggle('ember', routed > 0 && t >= 1);
    }
    const ssd = counts[3] > 0;
    xtitle.classList.toggle('warn-text', ssd);
    const hit = mergedHit(s.slots || []);
    mount(xsub, `${exact(m.total)} experts total, showing 640 sampled` + (ssd ? ' · Experts are on the SSD, which is much slower' : ''));
    mount(xlegend, TIERS.map((t, i) => counts[i] ? h('span', {}, h('i', { style: { background: t.color } }), t.label, h('b', { class: 'tnum' }, ` ${Math.round(counts[i] / N * 100)}%`)) : null),
      hit ? h('span', { class: 'muted' }, `Last call: VRAM ${pct(hit.vram, 1, 0)} · second GPU ${pct(hit.peer, 1, 0)} · CPU ${pct(hit.cpu, 1, 0)}`) : null);
  }

  function mergedHit(slots) {
    const s = slots.find(x => x.hit && typeof x.hit.vram === 'number');
    return s ? s.hit : null;
  }

  function renderSlots(slots) {
    remount(slotsEl, slots, () => slotList(slots));       // idle slots stay put, so their tooltips do too
  }

  function slotList(slots) {
    if (!slots.length) return h('p', { class: 'muted' }, 'No request lane data');
    const compactRows = slots.length > 4;
    return h('div', { class: compactRows ? 'slot-rows' : 'slot-cards' }, slots.map(sl => {
      const used = n(sl.ctx_used), ctx = n(sl.n_ctx);
      const acc = sl.drafts_offered ? sl.drafts_accepted / sl.drafts_offered : null;
      const busy = sl.is_processing;
      const head = h('div', { class: 'slot-head' }, h('b', {}, `Lane ${Number.isInteger(sl.id) ? sl.id + 1 : sl.id}`),
        chip(busy ? (STATE[sl.state] || sl.state || 'Running') : 'Free', { tone: busy ? 'primary' : 'neutral', icon: busy ? 'bolt' : 'bedtime' }),
        sl.api || sl.path ? h('span', { class: 'muted small mono' }, sl.path || sl.api) : null);
      const ctxBar = h('div', { class: 'meter' }, h('span', { class: 'meter-label' }, 'Context'),
        h('div', { class: 'meter-bar' }, h('div', { class: 'meter-fill', style: { width: (used && ctx ? Math.min(100, used / ctx * 100) : 0) + '%' } })),
        h('span', { class: 'meter-text tnum' }, `${dash(used, compact)} / ${dash(ctx, compact)}`));
      if (compactRows) {
        return h('div', { class: `slot-row${busy ? ' busy' : ''}` }, head, ctxBar,
          h('span', { class: 'tnum small' }, busy ? `${dash(sl.tok_s, v => v.toFixed(1))} tok/s` : ''), h('span', { class: 'tnum small' }, acc != null ? `Draft ${pct(acc, 1, 0)}` : ''));
      }
      const posBars = Array.isArray(sl.accept_pos) && sl.accept_pos.length
        ? h('div', { class: 'acc-pos', title: 'Acceptance by draft position' }, sl.accept_pos.map((v, i) => h('i', { style: { height: Math.max(4, (v || 0) * 100) + '%' }, title: `Draft ${i + 1}: ${pct(v || 0, 1, 0)}` })))
        : null;
      const histSpark = sparkline({ width: 200, height: 36, color: 'var(--md-sys-color-tertiary)', label: 'Tokens per window' });
      histSpark.update(sl.accept_hist || []);
      return h('div', { class: `slot-card${busy ? ' busy' : ''}` }, head,
        h('div', { class: 'slot-stats' },
          stat('Generation', busy ? `${dash(sl.generated, exact)}${sl.max_tokens ? ' / ' + exact(sl.max_tokens) : ''}` : dash(sl.generated, exact)),
          stat('Speed', busy ? `${dash(sl.tok_s, v => v.toFixed(1))} tok/s` : '—'),
          stat('First token', dash(sl.ttft_s, v => v.toFixed(2) + ' s')),
          stat('Draft accepted', acc != null ? pct(acc, 1, 0) : '—')),
        ctxBar, posBars ? h('div', { class: 'slot-viz' }, h('span', { class: 'muted small' }, 'Acceptance rate by position'), posBars) : null,
        h('div', { class: 'slot-viz' }, h('span', { class: 'muted small' }, 'Tokens per window (60 s)'), histSpark),
        sl.hit && typeof sl.hit.vram === 'number' ? h('div', { class: 'muted small' }, `Expert hits: VRAM ${pct(sl.hit.vram, 1, 0)} · CPU ${pct(sl.hit.cpu, 1, 0)}`) : null);
    }));
  }
  const stat = (k, v) => h('div', { class: 'kstat' }, h('span', { class: 'muted small' }, k), h('b', { class: 'tnum' }, v));

  const gpuSparks = new Map();
  const hwGrid = h('div', { class: 'hw-grid' });
  function renderHardware(s) {
    const hw = s.hardware || {}, st = s.hardware_static || {}, eng = s.engine || {};
    const statics = st.gpus || [];
    const histG = (s.history || {}).gpus || [];
    const gpus = (hw.gpus || []).map((g, i) => {
      const name = (statics.find(x => x.index === g.index) || statics[i] || {}).name || `GPU ${dash(g.index)}`;
      const memFrac = g.mem_used && g.mem_total ? g.mem_used / g.mem_total : 0;
      let sp = gpuSparks.get(i);
      if (!sp) { sp = sparkline({ width: 260, height: 40, label: 'Load, 60 s' }); gpuSparks.set(i, sp); }
      const hg = histG[i] || {};
      sp.update(Array.isArray(hg.util) ? hg.util : [], { max: 100 });
      return h('div', { class: 'gpu-card' },
        h('b', {}, name), h('div', { class: 'muted small' }, `PCIe Gen${dash(g.pcie_gen)}${g.pcie_gen_max ? '/' + g.pcie_gen_max : ''} x${dash(g.pcie_width)} · Core ${dash(g.sm_clock)} MHz · VRAM ${dash(g.mem_clock)} MHz`),
        g.throttle ? h('div', { class: 'warn-text small' }, icon('speed'), 'Throttle reason: ' + g.throttle) : null,
        meter('Utilization', (g.util || 0) / 100, `${dash(g.util)}%`),
        meter('VRAM', memFrac, g.mem_total ? `${fmt.size(g.mem_used)} / ${fmt.size(g.mem_total)}` : '—'),
        meter('Power draw', g.power_limit ? (g.power || 0) / g.power_limit : 0, `${dash(g.power, v => v.toFixed(0))} / ${dash(g.power_limit, v => v.toFixed(0))} W`),
        h('div', { class: 'gpu-row' }, h('span', { class: 'gpu-temp tnum' }, icon('device_thermostat'), `${dash(g.temp)} °C`),
          h('span', { class: 'small muted tnum' }, `PCIe ↓${dash(g.pcie_rx_mb, v => v.toFixed(0))} ↑${dash(g.pcie_tx_mb, v => v.toFixed(0))} MB/s`),
          g.expert_slots != null ? h('span', { class: 'small muted tnum' }, `Experts ${exact(g.expert_slots)}`) : null),
        sp);
    });
    const diskSp = sparkline({ width: 260, height: 40, color: 'var(--md-sys-color-tertiary)', label: 'Disk reads, 60 s' });
    diskSp.update(hw.disk_hist || []);
    const ramFrac = hw.ram_total ? hw.ram_used / hw.ram_total : 0;
    setChildren(hwEl, [vramLend(), hwGrid]);      // the lending field and buttons stay in place, with what was typed
    mount(hwGrid, ...gpus,
      h('div', { class: 'gpu-card' }, h('b', {}, st.cpu_name || 'CPU'), h('div', { class: 'muted small' }, `${dash(st.cores)} cores ${dash(st.threads)} threads`),
        meter('CPU', (hw.cpu || 0) / 100, `${dash(hw.cpu, v => v.toFixed(0))}%`),
        meter('RAM', ramFrac, hw.ram_total ? `${fmt.size(hw.ram_used)} / ${fmt.size(hw.ram_total)}` : '—'),
        h('div', { class: 'gpu-row' }, h('span', { class: 'small muted tnum' }, `Disk read ${dash(hw.disk_read_mb, v => v.toFixed(0))} MB/s`)), diskSp),
      h('div', { class: 'gpu-card' }, h('b', {}, 'Engine'),
        h('dl', { class: 'facts' },
          h('dt', {}, 'Experts in VRAM'), h('dd', { class: 'tnum' }, `${dash(eng.expert_slots, exact)} / ${dash(eng.expert_total, exact)}`),
          h('dt', {}, 'Experts in RAM'), h('dd', { class: 'tnum' }, eng.ram_experts_mib ? fmt.size(eng.ram_experts_mib * 2 ** 20) : '—'),
          h('dt', {}, 'KV'), h('dd', {}, eng.kv || '—'), h('dt', {}, 'Quantization'), h('dd', {}, eng.quant || '—'),
          h('dt', {}, 'Version'), h('dd', { class: 'mono small' }, `${eng.version || '—'}${eng.commit ? ' · ' + eng.commit : ''}`),
          h('dt', {}, 'Driver / CUDA'), h('dd', {}, `${st.driver || '—'} / ${st.cuda || '—'}`),
          h('dt', {}, 'Uptime'), h('dd', {}, fmt.dur(store.status?.uptime_s)))));
  }
  // VRAM lending: only a Flash-Next server started with vram-elastic resizes its expert cache on request
  let lendEl = null;
  function vramLend() {
    const v = store.status?.vram;
    if (!v?.elastic) return null;
    if (lendEl) return lendEl;
    const field = textField({ label: 'VRAM left for other programs (MiB)', type: 'number', min: 0, step: 256, value: v.applied ?? '' });
    lendEl = h('div', { class: 'pending-banner lend' }, icon('swap_horiz'),
      h('span', {}, 'Sharing VRAM: shrinks the expert cache so programs like ComfyUI get VRAM back; when a request is running it applies after it becomes idle.'), field,
      button({ label: 'Apply', variant: 'tonal', onClick: async () => {
        const n = field.input.value === '' ? null : Number(field.input.value);
        try { const r = await api.post('/api/vram', { reserve_mib: n }); snackbar(r.status === 'pending' ? 'Queued: applies when the current requests finish' : 'Applied'); }
        catch (e) { snackbar(e.message, { error: true }); }
      } }),
      button({ label: 'Restore the value from start', variant: 'text', onClick: async () => { try { await api.post('/api/vram', { reserve_mib: null }); snackbar('Restored'); } catch (e) { snackbar(e.message, { error: true }); } } }));
    return lendEl;
  }

  const meter = (label, frac, text) => h('div', { class: 'meter' }, h('span', { class: 'meter-label' }, label),
    h('div', { class: 'meter-bar' }, h('div', { class: 'meter-fill', style: { width: Math.max(0, Math.min(1, frac || 0)) * 100 + '%' } })),
    h('span', { class: 'meter-text tnum' }, text));

  render();
  const offs = [on('live', render), on('status', render)];
  const vis = () => { if (!document.hidden) render(); };
  document.addEventListener('visibilitychange', vis);
  return () => { offs.forEach(f => f()); document.removeEventListener('visibilitychange', vis); };
}

export const PHASE = { thinking: 'Thinking…', answering: 'Answering', 'tool call': 'Calling a tool', prompt: 'Reading the prompt' };
const STATE = { prompt: 'Reading the prompt', thinking: 'Thinking…', answering: 'Answering', generating: 'Generating', queued: 'Queued' };

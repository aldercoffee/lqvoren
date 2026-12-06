// Statistics: the launcher's own token history (data/stats/usage.sqlite) — overview, a year of use, tokens over time, shares,
// speed and quality, per-API breakdown and the latest requests. Every card follows the filter bar.
import { h, mount, remount, setChildren, icon, button, card, chip, snackbar, confirmDialog, dialog, textField, buttonGroup, switchEl, iconButton,
  selectField, fmt } from '../ui.js';
import { api } from '../api.js';
import { store, on } from '../store.js';
import { sparkline, rollingNumber, stackedBars, donut, heatmap, shareBar, seriesColor } from '../charts.js';
import { compact, exact, money, pct, duration } from '../lib/numfmt.js';
import { SHAPES } from '../shapes.js';
import { go } from '../router.js';
import { dateLocale } from '../i18n.js';

const RANGES = [{ value: 'today', label: 'Today' }, { value: '7d', label: '7 days' }, { value: '30d', label: '30 days' }, { value: '90d', label: '90 days' }, { value: '365d', label: 'One year' }];
const PRESETS = [
  { label: 'No conversion (0)', p: { input: 0, output: 0, cache_write: null, cache_hit: null } },
  { label: 'Economy tier 0.10 / 0.40', p: { input: 0.10, output: 0.40, cache_write: null, cache_hit: 0.025 } },
  { label: 'Mid tier 1.00 / 4.00', p: { input: 1.00, output: 4.00, cache_write: null, cache_hit: 0.25 } },
  { label: 'High tier 3.00 / 15.00', p: { input: 3.00, output: 15.00, cache_write: 3.75, cache_hit: 0.30 } },
];

export function statsPage(root) {
  const f = { range: '30d', apis: [], cache: true, day: null, group: 'api', heatMode: 'day' };
  let data = null, heat = null, seq = 0;
  const filterEl = h('div', { class: 'st-filter' });
  const overviewEl = h('div', { class: 'st-overview' });
  const heatCard = h('section', { class: 'card st-heat' });
  const barsCard = h('section', { class: 'card st-bars' });
  const donutCard = h('section', { class: 'card st-donut' });
  const speedCard = h('section', { class: 'card st-speed' });
  const detailEl = h('div', { class: 'st-detail' });
  const recentCard = h('section', { class: 'card st-recent' });
  const empty = h('div', { class: 'empty', hidden: true }, h('div', { class: 'empty-shape', style: { clipPath: SHAPES.sunny } }),
    h('h3', {}, 'No statistics yet'), h('p', { class: 'muted' }, 'After the engine starts and gets requests, they are recorded here.'));
  const body = h('div', { class: 'st-body' }, overviewEl, heatCard, barsCard, h('div', { class: 'st-two' }, donutCard, speedCard), detailEl, recentCard);
  mount(root, h('div', { class: 'page page-stats' },
    h('div', { class: 'page-title-row' }, h('h1', { class: 'display' }, 'Statistics'),
      h('div', { class: 'title-actions' },
        button({ label: 'Export CSV', icon: 'download', variant: 'text', onClick: () => { location.href = '/api/stats/export.csv'; } }),
        button({ label: 'Prices & electricity', icon: 'payments', variant: 'tonal', onClick: openSettings }))),
    filterEl, empty, body));

  // ------------------------------------------------------------ overview cards (built once, values roll)
  const ov = {};
  const mk = (key, label, ic, color, format = v => (v == null ? '—' : compact(v))) => {
    const num = rollingNumber(format, 'st-num');
    const sub = h('div', { class: 'st-sub muted small' });
    const spark = sparkline({ width: 240, height: 44, color, label });
    ov[key] = { num, sub, spark };
    return h('section', { class: 'card st-card' }, h('div', { class: 'st-label' }, icon(ic), label), num, sub, spark);
  };
  mount(overviewEl, mk('tokens', 'Token', 'token', seriesColor(0)),
    mk('cost', 'At API prices', 'payments', seriesColor(1), v => money(v, data?.currency || '$')),
    mk('power', 'Electricity & savings', 'bolt', seriesColor(2), v => money(v, data?.power_currency || '€')),
    mk('requests', 'Request count', 'forum', seriesColor(0)),
    mk('cache', 'Cache reuse rate', 'cached', seriesColor(1), v => (v == null ? '—' : pct(v, 1, 1))));

  // ------------------------------------------------------------ charts (built once, updated in place)
  const hm = heatmap({ onDay: d => { f.day = d; f.range = 'today'; refresh(); } });
  const heatStats = h('div', { class: 'st-heat-stats' });
  const heatNote = h('div', { class: 'muted small' });
  const heatToggle = buttonGroup({ options: [{ value: 'day', label: 'By day' }, { value: 'hour', label: 'By hour' }], value: f.heatMode, label: 'Heatmap mode',
    size: 's', onChange: v => { f.heatMode = v; renderHeat(); } });
  mount(heatCard, h('header', { class: 'card-head' }, icon('calendar_month', 'card-icon'), h('div', { class: 'card-titles' },
    h('h3', { class: 'card-title' }, 'Usage rhythm'), h('div', { class: 'card-sub' }, 'One cell per day; click a cell to see only that day')), heatToggle), hm, heatStats, heatNote);

  const bars = stackedBars({ height: 220 });
  const barsTotal = h('div', { class: 'st-bars-total' });
  const groupToggle = buttonGroup({ options: [{ value: 'api', label: 'By API' }, { value: 'model', label: 'By model' }], value: f.group, label: 'Group by', size: 's',
    onChange: v => { f.group = v; refresh(); } });
  const barsLegend = h('div', { class: 'share-legend' });
  mount(barsCard, h('header', { class: 'card-head' }, icon('stacked_bar_chart', 'card-icon'), h('div', { class: 'card-titles' },
    h('h3', { class: 'card-title' }, 'Token usage'), barsTotal), groupToggle), bars, barsLegend);

  const dn = donut({ onPick: key => { if (f.group === 'api') { f.apis = [key]; refresh(); } } });
  const donutLegend = h('div', { class: 'donut-legend' });
  mount(donutCard, h('header', { class: 'card-head' }, icon('donut_large', 'card-icon'), h('div', { class: 'card-titles' },
    h('h3', { class: 'card-title' }, 'Share'), h('div', { class: 'card-sub' }, 'Click an item to show only it'))), h('div', { class: 'st-donut-row' }, dn, donutLegend));

  // ------------------------------------------------------------ data
  async function refresh() {
    const my = ++seq;
    const q = new URLSearchParams({ range: f.range, cache: f.cache ? '1' : '0', group: f.group });
    if (f.apis.length) q.set('apis', f.apis.join(','));
    if (f.day) q.set('day', f.day);
    const qh = new URLSearchParams({ cache: f.cache ? '1' : '0' });
    if (f.apis.length) qh.set('apis', f.apis.join(','));
    try {
      const [d, hmap, recent] = await Promise.all([api.get('/api/stats?' + q), api.get('/api/stats/heatmap?' + qh),
        api.get('/api/stats/recent?limit=40' + (f.apis.length ? '&apis=' + f.apis.join(',') : ''))]);
      if (my !== seq) return;
      data = d; heat = hmap;
      const none = !d.first;
      empty.hidden = !none; body.hidden = none;
      renderFilter();
      if (none) return;
      renderOverview(); renderHeat(); renderBars(); renderDonut(); renderSpeed(); renderDetail(); renderRecent(recent.rows);
    } catch (e) { snackbar('Could not read statistics: ' + e.message, { error: true }); }
  }

  // The bar's parts are kept: a rebuilt time-range group or switch would cut its own slide short
  const chipsEl = h('div', { class: 'st-chips', role: 'group', 'aria-label': 'Filter by API' });
  const dayEl = h('span', { class: 'st-day' });
  const spacer = h('span', { class: 'param-spacer' });
  const rangeGroup = buttonGroup({ options: RANGES, value: f.day ? null : f.range, label: 'Time range', size: 's', onChange: v => { f.range = v; f.day = null; refresh(); } });
  const cacheSwitch = switchEl({ checked: f.cache, label: 'With cache reuse', onChange: c => { f.cache = c; refresh(); } });
  function renderFilter() {
    const seen = data?.apis_seen || [];
    const chips = [{ key: '__all', label: 'All' }, ...seen];
    remount(chipsEl, [seen, f.apis], () => chips.map(c => {
      const on_ = c.key === '__all' ? !f.apis.length : f.apis.includes(c.key);
      return h('button', { class: `fchip${on_ ? ' on' : ''}`, type: 'button', 'aria-pressed': String(on_),
        onclick: () => {
          if (c.key === '__all') f.apis = [];
          else f.apis = on_ ? f.apis.filter(x => x !== c.key) : [...f.apis, c.key];
          refresh();
        } }, on_ ? icon('check') : null, c.label);
    }));
    remount(dayEl, f.day, () => f.day && [chip(`Only ${f.day}`, { icon: 'event', tone: 'tertiary' }),
      iconButton({ icon: 'close', label: 'Clear the day filter', onClick: () => { f.day = null; f.range = '30d'; refresh(); } })]);
    rangeGroup.setValue(f.day ? null : f.range);
    setChildren(filterEl, [chipsEl, f.day ? dayEl : null, spacer, rangeGroup, cacheSwitch]);
  }

  function renderOverview() {
    const o = data.overview, cur = data.currency, pc = data.power_currency;
    const span = data.day ? 'This day' : RANGES.find(r => r.value === data.range)?.label;
    ov.tokens.num.set(o.tokens, exact(o.tokens));
    mount(ov.tokens.sub, `Daily average ${compact(o.tokens_per_day)} · ${span}`);
    ov.tokens.spark.update(o.series.tokens);
    ov.cost.num.set(o.cost, o.cost.toFixed(6));
    mount(ov.cost.sub, data.overview.cost ? 'Running locally costs nothing; this is the same usage at the reference prices' : 'Fill in reference prices under "Prices & electricity"');
    ov.cost.spark.update(o.series.cost);
    ov.power.num.set(o.power_cost, `${o.kwh.toFixed(4)} kWh`);
    const energy = o.kwh < 1 ? `${(o.kwh * 1000).toFixed(1)} Wh` : `${o.kwh.toFixed(2)} kWh`;
    mount(ov.power.sub, `${energy} × ${pc}${data.kwh_price}/kWh` + (o.cost ? ` · saved ${money(o.saved, cur === pc ? cur : '')}${cur !== pc ? ` (${cur}/${pc} mixed, for reference only)` : ''}` : ''));
    ov.power.spark.update(o.series.wh);
    ov.requests.num.set(o.requests, exact(o.requests));
    mount(ov.requests.sub, `Daily average ${(o.requests_per_day).toFixed(o.requests_per_day < 10 ? 1 : 0)}`);
    ov.requests.spark.update(o.series.requests);
    ov.cache.num.set(o.cache_rate);
    mount(ov.cache.sub, 'Reused input tokens ÷ all input tokens');
    ov.cache.spark.update(o.series_cache, { max: 1 });
  }

  function renderHeat() {
    if (!heat) return;
    if (f.heatMode === 'hour') {
      hm.updateHours(heat.hours);
      mount(heatStats, h('span', { class: 'muted small' }, 'Distribution of 7 days × 24 hours (last year)'));
    } else {
      const s = hm.updateDays(heat.days, heat.today);
      mount(heatStats, stat('Active days', exact(s.activeDays)), stat('Average per active day', compact(s.avgPerActiveDay) + ' tokens'),
        stat('Busiest day', s.maxDay ? `${s.maxDay.key} · ${compact(s.maxDay.value)}` : '—'),
        stat('Streak', `${s.current} days (longest ${s.longest} days)`));
    }
    mount(heatNote, heat.first ? `Records since ${new Date(heat.first * 1000).toLocaleDateString(dateLocale())}` : '');
  }
  const stat = (k, v) => h('div', { class: 'kstat' }, h('span', { class: 'muted small' }, k), h('b', { class: 'tnum' }, v));

  function renderBars() {
    const b = data.bars;
    const lab = ts => {
      const d = new Date(ts * 1000);
      return b.unit === 'hour' ? `${d.getHours()}:00` : `${d.getMonth() + 1}/${d.getDate()}`;
    };
    bars.update({ values: b.values, groups: b.groups, labels: b.labels, xLabels: b.starts.map(lab),
      titleOf: i => { const d = new Date(b.starts[i] * 1000); return b.unit === 'hour' ? `${d.toLocaleDateString(dateLocale())} ${d.getHours()}:00` : (b.unit === 'week' ? `week of ${d.toLocaleDateString(dateLocale())}` : d.toLocaleDateString(dateLocale())); } });
    mount(barsTotal, h('span', { class: 'tnum' }, `${exact(data.overview.tokens)} tokens`), h('span', { class: 'muted' }, ` · ${money(data.overview.cost, data.currency)} equivalent`));
    mount(barsLegend, b.groups.map((g, i) => h('span', {}, h('i', { style: { background: seriesColor(i) } }), b.labels[g])));
  }

  function renderDonut() {
    const items = data.detail.map(d => ({ key: d.key, label: d.label, value: d.tokens }));
    dn.update(items, [h('b', { class: 'tnum st-donut-num' }, compact(data.overview.tokens)), h('span', { class: 'muted small' }, money(data.overview.cost, data.currency))]);
    const legend = data.detail.map(d => [d.key, d.label, pct(d.tokens, data.overview.tokens || 1, 1)]);
    remount(donutLegend, legend, () => legend.map(([key, label, share], i) => h('button', { class: 'donut-item', type: 'button',
      onclick: () => { if (f.group === 'api') { f.apis = [key]; refresh(); } } },
    h('i', { style: { background: seriesColor(i) } }), h('span', {}, label), h('b', { class: 'tnum' }, share))));
  }

  function renderSpeed() {
    const sp = data.speed;
    const dist = (x, unit, f_ = v => v.toFixed(1)) => (x ? `${f_(x.p50)} / ${f_(x.p90)} ${unit}` : '—');
    const decSpark = sparkline({ width: 300, height: 48, label: 'Daily decode speed median' });
    decSpark.update(sp.series.map(s => s.decode?.p50 ?? null));
    const ttftSpark = sparkline({ width: 300, height: 48, color: seriesColor(1), label: 'Daily first-token time median' });
    ttftSpark.update(sp.series.map(s => s.ttft?.p50 ?? null));
    mount(speedCard, h('header', { class: 'card-head' }, icon('speed', 'card-icon'), h('div', { class: 'card-titles' },
      h('h3', { class: 'card-title' }, 'Speed & quality'), h('div', { class: 'card-sub' }, 'Median / P90; prefill only counts requests with 512+ newly read tokens'))),
    h('div', { class: 'rq-kpis' }, stat('Decode', dist(sp.decode, 'tok/s')), stat('Prefill', dist(sp.prefill, 'tok/s', v => Math.round(v))),
      stat('First token', dist(sp.ttft, 's', v => v.toFixed(2))), stat('Draft acceptance rate', sp.draft_accept == null ? '—' : pct(sp.draft_accept, 1, 0))),
    h('div', { class: 'st-two-sparks' }, h('div', {}, h('span', { class: 'muted small' }, 'Decode speed (daily median)'), decSpark),
      h('div', {}, h('span', { class: 'muted small' }, 'First-token time (daily median)'), ttftSpark)),
    sp.by_profile.length ? h('table', { class: 'table' }, h('thead', {}, h('tr', {}, ['Profile', 'Requests', 'Decode', 'Prefill', 'First token'].map(x => h('th', {}, x)))),
      h('tbody', {}, sp.by_profile.map(p => h('tr', {}, h('td', {}, p.profile), h('td', { class: 'tnum' }, exact(p.requests)),
        h('td', { class: 'tnum' }, dist(p.decode, 'tok/s')), h('td', { class: 'tnum' }, dist(p.prefill, 'tok/s', v => Math.round(v))),
        h('td', { class: 'tnum' }, dist(p.ttft, 's', v => v.toFixed(2))))))) : null);
  }

  function renderDetail() {
    mount(detailEl, data.detail.map((d, i) => {
      const models = Object.entries(d.models).sort((a, b) => b[1] - a[1]);
      const top = models.slice(0, 7).map(([k, v]) => ({ label: k, value: v }));
      if (models.length > 7) top.push({ label: 'Other', value: models.slice(7).reduce((a, b) => a + b[1], 0) });
      return h('section', { class: 'card st-dcard' },
        h('header', { class: 'card-head' }, h('span', { class: 'st-badge', style: { background: seriesColor(i) } }, pct(d.share, 1, 0)),
          h('div', { class: 'card-titles' }, h('h3', { class: 'card-title' }, d.label), h('div', { class: 'card-sub tnum' }, `${exact(d.tokens)} tokens · ${exact(d.requests)} requests`))),
        h('div', { class: 'rq-kpis' }, stat('Input', compact(d.input)), stat('Output', compact(d.output)), stat('Thinking', d.reasoning ? compact(d.reasoning) : '—'),
          stat('Cache reuse', compact(d.reused)), stat('Average speed', d.decode_avg ? `${d.decode_avg.toFixed(1)} tok/s` : '—'), stat('Equivalent', money(d.cost, data.currency))),
        shareBar(top));
    }));
  }

  function renderRecent(rows) {
    const APIL = { '/v1/chat/completions': 'OpenAI Chat', '/v1/messages': 'Anthropic', '/v1/responses': 'Responses' };
    const show = rows.slice(0, 12);
    const table = rs => h('table', { class: 'table' }, h('thead', {}, h('tr', {}, ['Time', 'Model', 'Endpoint', 'Input', 'Output', 'Speed', 'Duration', 'End'].map(x => h('th', {}, x)))),
      h('tbody', {}, rs.map(r => h('tr', { class: r.kind === 'request' ? 'clickable' : 'muted', tabindex: r.kind === 'request' ? '0' : undefined,
        onclick: () => r.kind === 'request' && go('requests', { id: r.id }) },
      h('td', { class: 'tnum' }, new Date(r.ts * 1000).toLocaleString(dateLocale(), { hour12: false })), h('td', {}, r.model || '—'),
      h('td', {}, r.kind === 'unattributed' ? 'Uncategorized' : (APIL[r.api] || r.api || '—')),
      h('td', { class: 'tnum' }, compact(r.input)), h('td', { class: 'tnum' }, compact(r.output)),
      h('td', { class: 'tnum' }, r.decode_tps ? `${r.decode_tps.toFixed(1)} tok/s` : '—'), h('td', { class: 'tnum' }, r.wall_s != null ? duration(r.wall_s * 1000) : '—'),
      h('td', {}, r.error ? chip('Error', { tone: 'error' }) : (r.finish || '—'))))));
    const open = recentCard.querySelector('details')?.open || undefined;          // "Show more" stays as it was
    const more = rows.length > show.length ? h('details', { class: 'rq-sec', open }, h('summary', {}, icon('expand_more', 'adv-chev'), `Show more (${rows.length} total)`), table(rows.slice(12))) : null;
    remount(recentCard, rows, () => [h('header', { class: 'card-head' }, icon('history', 'card-icon'), h('div', { class: 'card-titles' },
      h('h3', { class: 'card-title' }, 'Recent requests'), h('div', { class: 'card-sub' }, "Click a row to view its content on the Requests page (if still in the engine's memory)"))), table(show), more]);
  }

  // ------------------------------------------------------------ pricing, electricity, reset
  async function openSettings() {
    const s = store.settings;
    const p = { ...s.prices };
    const fIn = textField({ label: 'Input (per million tokens)', type: 'number', value: p.input ?? 0, step: 0.01, min: 0 });
    const fOut = textField({ label: 'Output (per million tokens)', type: 'number', value: p.output ?? 0, step: 0.01, min: 0 });
    const fW = textField({ label: 'Cache write (empty = same as input)', type: 'number', value: p.cache_write ?? '', step: 0.01, min: 0 });
    const fH = textField({ label: 'Cache hit (empty = same as input)', type: 'number', value: p.cache_hit ?? '', step: 0.01, min: 0 });
    const fCur = selectField({ label: 'Price currency', value: p.currency || '$', options: ['$', '€', '¥', '£'].map(c => ({ value: c, label: c })) });
    const fK = textField({ label: 'Electricity price (per kWh)', type: 'number', value: s.kwh_price, step: 0.01, min: 0 });
    const fPC = selectField({ label: 'Electricity currency', value: s.power_currency || '€', options: ['€', '$', '¥', '£'].map(c => ({ value: c, label: c })) });
    const presets = h('div', { class: 'chips' }, PRESETS.map(pr => button({ label: pr.label, variant: 'outlined', size: 's', onClick: () => {
      fIn.input.value = pr.p.input; fOut.input.value = pr.p.output; fW.input.value = pr.p.cache_write ?? ''; fH.input.value = pr.p.cache_hit ?? '';
    } })));
    const ok = await dialog({ title: 'Prices & electricity', icon: 'payments', wide: true, body: h('div', { class: 'st-settings' },
      h('p', {}, 'Local runs have no real cost. "Equivalent" is what the same usage would cost on the API, for reference only; the prices are also written into Basalt\'s own totals.'),
      h('div', { class: 'st-settings-grid' }, fIn, fOut, fW, fH, fCur), h('div', {}, h('span', { class: 'muted small' }, 'Presets (reference values):'), presets),
      h('h4', {}, 'Electricity'), h('p', { class: 'muted small' }, "Built up from the GPU power draw while handling requests (the engine's live reading) in kWh; requests running at the same time are split evenly."),
      h('div', { class: 'st-settings-grid' }, fK, fPC),
      h('h4', {}, 'Zero out & clear'),
      h('div', { class: 'row-actions' },
        button({ label: 'Zero Basalt totals', icon: 'restart_alt', variant: 'outlined', onClick: resetTotals }),
        button({ label: 'Clear lqvoren statistics', icon: 'delete_forever', variant: 'outlined', onClick: clearStats }))),
    actions: [{ label: 'Cancel', value: false }, { label: 'Save', value: true, variant: 'filled' }] });
    if (!ok) return;
    const num = v => (v === '' ? null : Number(v));
    try {
      const r = await api.post('/api/pricing', { prices: { input: num(fIn.input.value) ?? 0, output: num(fOut.input.value) ?? 0,
        cache_write: num(fW.input.value), cache_hit: num(fH.input.value), currency: fCur.input.value },
      kwh_price: num(fK.input.value) ?? 0, power_currency: fPC.input.value });
      store.settings = r.settings;
      snackbar(r.basalt?.error ? 'Saved (failed to write to Basalt: ' + r.basalt.error + ')' : 'Saved');
      refresh();
    } catch (e) { snackbar(e.message, { error: true }); }
  }

  async function resetTotals() {
    if (!(await confirmDialog('Zero Basalt totals?', "Basalt's own counters (requests, tokens, equivalent amount) are zeroed; the old file is renamed to .prev.json and kept. lqvoren's own statistics are not affected.", 'Zero out', true))) return;
    try { await api.post('/api/totals-reset'); snackbar('Basalt totals zeroed'); } catch (e) { snackbar(e.message, { error: true }); }
  }

  async function clearStats() {
    if (!(await confirmDialog('Clear lqvoren statistics?', 'Deletes every record in data\\stats\\usage.sqlite; this cannot be undone. Export a CSV first if you want to keep a copy.', 'Delete all', true))) return;
    try { const r = await api.post('/api/stats/clear'); snackbar(`Deleted ${r.deleted} records`); refresh(); } catch (e) { snackbar(e.message, { error: true }); }
  }

  refresh();
  let last = null;
  const off = on('live', l => {                        // a new finished request: refresh (at most every 5 s)
    const top = (l.state?.requests || [])[0]?.id;
    if (top && top !== last) { last = top; clearTimeout(t); t = setTimeout(refresh, 2500); }
  });
  let t = 0;
  return () => { off(); clearTimeout(t); };
}

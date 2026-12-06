// The settings of an engine that is not Basalt, laid out like Basalt's own: a card of the everyday settings (the model or
// the address, and the port), then one card per group the engine's plugin describes, and a card for the side column
// (memory estimate, or a connection check). No engine is known here by name: everything comes from its capabilities.
// `current()` gives the profile object being edited right now: a page replaces its object after saving, and a control
// built earlier must write into the new one.
import { h, icon, card, chip, button, textField, selectField, buttonGroup, helpTip, loadingIndicator, mount, fmt } from './ui.js';
import { api } from './api.js';
import { go } from './router.js';
import { paramControl } from './params-ui.js';
import { pickReset } from './profile-edit.js';
import { rollingNumber } from './charts.js';
import { shortName } from './service-ui.js';

const find = (backends, id) => backends.find(b => b.id === id);
const isSet = v => v !== undefined && v !== null && v !== '';
const engineCfg = (prof, id) => ((prof.engines ||= {})[id] ||= {});
const serviceCfg = prof => (prof.external ||= { url: '', key: '', model: '' });

// The port the clients connect to, with whether it is free (the same field on every engine).
export function portParam(current, onChange) {
  const note = h('div', { class: 'port-note' });
  async function check() {
    const p = current().server?.port;
    if (!p) return mount(note);
    try {
      const r = await api.get(`/api/ports/check?port=${p}`);
      // whole sentences: each is one entry of the translation (pieces joined together cannot be translated well)
      const busy = r.name && r.suggest ? `In use by ${r.name}; ${r.suggest} is free`
        : r.name ? `In use by ${r.name}` : r.suggest ? `In use; ${r.suggest} is free` : 'In use';
      mount(note, r.free ? chip(r.own ? 'Used by this server' : 'Port free', { icon: 'check', tone: 'primary' })
        : chip(busy, { icon: 'warning', tone: 'error' }));
    } catch { mount(note); }
  }
  const field = textField({ label: 'Port', type: 'number', value: current().server?.port ?? '', min: 1024, max: 65535, width: 'min(100%, 220px)',
    onChange: v => { current().server = { ...current().server, port: Number(v) || undefined }; onChange(); check(); } });
  check();
  return h('div', { class: 'param' }, field, note);
}

// one labelled setting with its help tip, like a Basalt parameter
const row = (label, help, set, control, wide) => h('div', { class: `param${wide ? ' param-wide' : ''}${set ? ' is-set' : ''}` },
  h('div', { class: 'param-head' }, h('span', { class: 'param-label' }, label), help ? helpTip(help) : null), control);

const basicsCard = (actions, ...children) => card('Common parameters of this profile',
  { icon: 'tune', cls: 'card-group', subtitle: 'Changes are saved to this profile automatically', actions }, ...children);

function groupCard(g, rows) {
  const grid = h('div', { class: 'param-grid' }, rows);
  if (!g.collapsed) return card(g.label, { icon: g.icon, cls: 'card-group' }, grid);
  return h('section', { class: 'card card-group' }, h('details', { class: 'group-collapse' },
    h('summary', { class: 'card-head' }, icon(g.icon, 'card-icon'),
      h('div', { class: 'card-titles' }, h('h3', { class: 'card-title' }, g.label), h('div', { class: 'card-sub' }, 'Folded by default; rarely needs changing')),
      icon('expand_more', 'adv-chev')), grid));
}

// ---------------------------------------------------------------- an engine the launcher starts itself
const modelCache = {};          // model files by engine id, so a rebuilt panel is complete at once

function numberControl(f, value, save) {
  const make = shown => textField({ label: f.label, type: 'number', value: shown ?? '', min: f.min, max: f.max, step: f.step, width: 'min(100%, 220px)',
    placeholder: f.default !== undefined ? `Default ${f.default}` : 'Default', onChange: v => save(v === '' ? undefined : Number(v)) });
  if (!f.presets) return make(value);
  const key = v => (v === null || v === undefined ? '__unset' : String(v));
  const known = f.presets.some(p => key(p.value) === key(value));
  const custom = make(known ? '' : value);
  custom.hidden = known;
  const group = buttonGroup({ label: f.label, value: known ? key(value) : '__custom',
    options: [...f.presets.map(p => ({ value: key(p.value), label: p.label })), { value: '__custom', label: 'Custom' }],
    onChange: v => {
      custom.hidden = v !== '__custom';
      if (v === '__custom') { custom.input.focus(); return; }
      save(v === '__unset' ? undefined : Number(v));
    } });
  return h('div', { class: 'param-combo' }, group, custom);
}

function launchedSections(prof, backend, { current, onChange, port, onReset }) {
  const id = backend.id;
  const caps = backend.capabilities || {};
  const fields = caps.fields || [];
  const cfg = engineCfg(prof, id);
  const set = (key, v, opts) => {
    const c = engineCfg(current(), id);
    if (isSet(v)) c[key] = v; else delete c[key];
    onChange(opts);
  };

  // the context slider reaches as far as the chosen model does
  const ctxFields = [];
  const modelKey = fields.find(f => f.type === 'model')?.key;
  const maxContext = () => (modelCache[id] || []).find(m => m.path === engineCfg(current(), id)[modelKey])?.context_length || 1048576;
  const paintCtx = () => ctxFields.forEach(({ f, holder }) => {
    const max = maxContext();
    if (holder._max === max) return;
    holder._max = max;
    mount(holder, paramControl({ ...f, type: 'ctx' }, engineCfg(current(), id)[f.key], {
      arch: { ctx_min: 1024, ctx_max: max }, onChange: (v, opts) => set(f.key, v, opts) }));
  });

  function modelParams(f) {
    const holder = h('div', { class: 'param param-wide' }, h('div', { class: 'center-pad' }, loadingIndicator(32)));
    const path = textField({ label: 'Or type the full path of a model file', value: cfg[f.key] || '', mono: true,
      onChange: v => { set(f.key, v.trim().replace(/^"|"$/g, '')); paintCtx(); } });
    const select = models => {
      const chosen = engineCfg(current(), id)[f.key] || '';
      const opts = [{ value: '', label: models.length ? '(choose a model)' : '(not found in the models folder; fill in the path below)' },
        ...models.map(m => ({ value: m.path, label: `${m.name} · ${m.file} · ${fmt.size(m.size)}` }))];
      if (chosen && !models.some(m => m.path === chosen)) opts.push({ value: chosen, label: chosen });
      mount(holder, selectField({ label: f.label, options: opts, value: chosen, onChange: v => {
        set(f.key, v);
        const input = path.querySelector('input');
        if (input) input.value = v;
        paintCtx();
      } }));
    };
    if (modelCache[id]) select(modelCache[id]);
    api.get(`/api/engines/${id}/models`).then(r => { modelCache[id] = r.models; select(r.models); paintCtx(); })
      .catch(e => mount(holder, h('span', { class: 'error-text small' }, e.message)));
    return [holder, h('div', { class: 'param param-wide' }, path)];
  }

  function fieldRow(f) {
    const value = cfg[f.key];
    const help = f.help || '';
    if (f.type === 'ctx') {
      const holder = h('div', {});
      ctxFields.push({ f, holder });
      return row(f.label, help, isSet(value), holder, true);
    }
    if (f.type === 'number') return row(f.label, help, isSet(value), numberControl(f, value, v => set(f.key, v)), !!f.presets);
    return row(f.label, help, isSet(value), textField({ label: f.label, value: value ?? '', mono: f.mono, placeholder: 'Default',
      onChange: v => set(f.key, v.trim()) }), f.wide);
  }

  const reset = button({ label: 'Restore defaults', icon: 'restart_alt', variant: 'text', onClick: async () => {
    const c = engineCfg(current(), id);
    const text = (f, v) => (!isSet(v) ? 'Default' : f.presets?.find(p => p.value === v)?.label || (v === 0 && f.zero) || String(v));
    const items = fields.filter(f => f.type !== 'model' && isSet(c[f.key]) && c[f.key] !== f.default).map(f => ({
      key: f.key, label: f.label, group: (caps.groups || []).find(g => g.id === f.group)?.label || '',
      now: text(f, c[f.key]), to: text(f, f.default) }));
    const chosen = await pickReset(items, { note: 'Changes are saved to this profile automatically.' });
    if (!chosen.length) return;
    chosen.forEach(it => delete c[it.key]);
    onReset();
  } });

  const basics = basicsCard([reset],
    backend.installed ? null : h('div', { class: 'engine-missing' }, h('span', { class: 'warn-text' }, icon('download'), ` The ${shortName(backend)} engine hasn't been downloaded yet.`),
      button({ label: 'Download it', icon: 'download', variant: 'tonal', onClick: () => go('settings') })),
    h('div', { class: 'param-grid' }, fields.filter(f => f.type === 'model').flatMap(modelParams), port),
    // two sentences, two text nodes: each is translated whole (a sentence built around the note could not be)
    caps.note ? h('p', { class: 'muted small' }, icon('info'), h('span', {}, ` ${caps.note}`),
      h('span', {}, " Clients still connect to this profile's port.")) : null);

  const rest = fields.filter(f => f.type !== 'model');
  const groups = [...(caps.groups || [])];
  if (rest.some(f => !groups.some(g => g.id === f.group))) groups.push({ id: undefined, label: 'Other', icon: 'more_horiz' });
  const cards = groups.map(g => {
    const mine = rest.filter(f => (g.id === undefined ? !(caps.groups || []).some(x => x.id === f.group) : f.group === g.id));
    return mine.length ? groupCard(g, mine.map(fieldRow)) : null;
  }).filter(Boolean);
  paintCtx();
  return [basics, ...cards];
}

// ---------------------------------------------------------------- a service somewhere else
function serviceSections(prof, { current, onChange, port }) {
  const ext = serviceCfg(prof);
  const set = (key, v) => { serviceCfg(current())[key] = v; onChange(); };
  const input = (key, extra) => textField({ label: key, value: ext[key] || '', onChange: v => set(key, v.trim()), ...extra });
  return [
    basicsCard(null,
      h('div', { class: 'param-grid' },
        row('Service address', 'Address of an OpenAI-compatible service that is already running, usually ending in /v1.', !!ext.url,
          input('url', { placeholder: 'http://127.0.0.1:1234/v1', mono: true }), true),
        port),
      h('p', { class: 'muted small' }, icon('info'), " No engine is started: the gateway forwards requests to the address above and clients still connect to this profile's port.")),
    card('Access & model', { icon: 'key', cls: 'card-group' }, h('div', { class: 'param-grid' },
      row('Key', 'Fill this in if that service asks for a key; otherwise leave it empty.', !!ext.key, input('key', { type: 'password', mono: true, placeholder: 'optional' })),
      row('Default model name', 'The model used when a client says model: "default". Clicking a model under Connection check fills it in too.', !!ext.model,
        input('model', { placeholder: 'optional' })))),
  ];
}

// The cards of the engine the profile uses (not Basalt). `onChange(opts)` after every edit (opts.live: a drag still going
// on), `port` is the port parameter, `onReset()` after values were put back to their defaults.
export function engineSections(prof, backends, handlers) {
  const b = find(backends, prof.backend);
  if (!backends.length) return [basicsCard(null, h('div', { class: 'center-pad' }, loadingIndicator(40)))];
  if (!b || !b.enabled) {
    const why = b?.needs_consent ? ` ${shortName(b)} was updated and asks for new permissions: allow them on the Plugins page.`
      : ` ${b ? shortName(b) : prof.backend} is not enabled: turn it on under "Settings → Inference engines".`;
    return [basicsCard(null, h('p', { class: 'warn-text' }, icon(b?.needs_consent ? 'shield' : 'toggle_off'), why),
      b?.needs_consent ? h('div', { class: 'row-actions' }, h('button', { type: 'button', class: 'link-btn', onclick: () => go('plugins') }, 'Open the Plugins page')) : null,
    h('div', { class: 'param-grid' }, handlers.port))];
  }
  return b.launch ? launchedSections(prof, b, handlers) : serviceSections(prof, handlers);
}

// ---------------------------------------------------------------- the side column
const THROTTLE = 200;
// the newest edit is always the last one asked for; at most one request at a time
function updater(el, run) {
  let want = null, inflight = false, again = false, timer = 0;
  const go_ = async () => {
    if (inflight) { again = true; return; }
    inflight = true; again = false;
    el.classList.add('busy');
    try { await run(want); } finally {
      inflight = false;
      if (again) go_(); else el.classList.remove('busy');
    }
  };
  el.update = (prof, { immediate = false } = {}) => {
    want = prof;
    clearTimeout(timer);
    if (immediate) { go_(); return; }
    timer = setTimeout(go_, THROTTLE);
  };
  return el;
}

const TONES = [['other', 's-other'], ['weights', 's-experts'], ['kv', 's-kv'], ['free', 's-free']];

// Memory figures of a launched engine (what its plugin estimates from the model file).
export function engineEstimateView() {
  const msg = h('p', { class: 'muted est-msg' }, 'Computing …');
  const figs = [0, 1].map(() => {
    const num = rollingNumber(m => (m == null ? '—' : fmt.mib(m)), 'est-num');
    const text = h('span', { class: 'est-num tnum' });
    const cap = h('span', { class: 'est-cap' });
    return { box: h('div', { class: 'est-big' }, num, text, cap), num, text, cap };
  });
  const head = h('div', { class: 'est-head' }, figs.map(f => f.box), h('span', { class: 'est-chip' }, chip('Estimate', { icon: 'info' })));
  const bar = h('div', { class: 'est-bar', role: 'img' });
  const legend = h('div', { class: 'est-legend' });
  const seg = {}, leg = {};
  for (const [tone, cls] of TONES) {
    seg[tone] = h('div', { class: `est-seg ${cls}` });
    const val = rollingNumber(m => fmt.mib(m ?? 0), 'est-legval');
    const name = h('span', {});
    leg[tone] = { box: h('span', { class: 'est-leg' }, h('i', { class: cls }), name, val), name, val };
    bar.append(seg[tone]);
    legend.append(leg[tone].box);
  }
  const ram = h('p', { class: 'est-htext' });
  const warn = h('p', { class: 'est-hwarn bad', hidden: true }, icon('warning'), h('span', {}));
  const notes = h('ul', { class: 'est-notes' });
  const body = h('div', { class: 'est-body', hidden: true }, head, bar, legend, ram, warn, notes);
  const el = h('div', { class: 'estimate' }, msg, body);

  const render = r => {
    const e = r.engine;
    msg.hidden = !!e;
    body.hidden = !e;
    if (!e) { msg.textContent = 'This engine has no VRAM estimate.'; return; }
    figs.forEach((f, i) => {
      const fig = e.figures?.[i];
      f.box.hidden = !fig;
      if (!fig) return;
      const isText = fig.text !== undefined;
      f.num.hidden = isText;
      f.text.hidden = !isText;
      if (isText) f.text.textContent = fig.text; else f.num.set(fig.mib);
      f.cap.textContent = fig.label;
      f.box.classList.toggle('warn', !!fig.warn);
    });
    head.hidden = !e.figures?.length;
    const v = e.vram;
    bar.hidden = legend.hidden = !v;
    if (v) {
      bar.setAttribute('aria-label', `VRAM: ${fmt.mib(v.total)} total`);
      for (const [tone] of TONES) {
        const s = v.segments.find(x => x.tone === tone);
        const mib = Math.max(0, s?.mib || 0);
        seg[tone].style.flexGrow = String(mib);
        seg[tone].style.minWidth = mib > 0 ? '3px' : '0';
        seg[tone].style.marginRight = mib > 0 ? '2px' : '0';
        seg[tone].title = `${s?.label || ''}: ${fmt.mib(mib)}`;
        leg[tone].box.hidden = !(mib > 0);
        leg[tone].name.textContent = s?.label || '';
        leg[tone].val.set(mib);
      }
    }
    ram.hidden = !e.ram;
    ram.textContent = e.ram || '';
    warn.hidden = !e.warning;
    warn.lastChild.textContent = e.warning || '';
    mount(notes, (e.notes || []).map(n => h('li', {}, n)));
  };

  return updater(el, async prof => {
    try { render(await api.post('/api/estimate', { profile: prof })); msg.classList.remove('error-text'); }
    catch (e) { msg.hidden = false; msg.classList.add('error-text'); msg.textContent = e.message; }
  });
}

// Whether the service at the profile's address answers, how fast, and which models it lists. Asked again only when the
// address or the key changed (or on the button). `onPick(model)` sets the default model.
export function serviceCheckView(onPick) {
  const state = h('div', { class: 'check-state' });
  const models = h('div', { class: 'chips' });
  let asked = null, latest = null, listed = [];
  const paintModels = chosen => mount(models, listed.map(m => h('button', {
    class: `chip chip-pick chip-${m === chosen ? 'primary' : 'neutral'}`, type: 'button', 'aria-pressed': String(m === chosen),
    onclick: () => { onPick(m); paintModels(m); } }, icon(m === chosen ? 'check' : 'deployed_code'), m)));
  const el = h('div', { class: 'estimate' }, state, models,
    h('div', { class: 'row-actions' }, button({ label: 'Check again', icon: 'refresh', variant: 'tonal', onClick: () => { asked = null; el.update(latest, { immediate: true }); } })),
    h('p', { class: 'muted small' }, 'The check asks this address for its model list once; the time includes lqvoren relaying it. Click a model to make it the default model name.'));

  updater(el, async prof => {
    const ext = prof?.external || {};
    const key = JSON.stringify([ext.url || '', ext.key || '']);
    if (key === asked) { paintModels(ext.model); return; }
    asked = key;
    listed = [];
    paintModels();
    if (!ext.url) { mount(state, h('p', { class: 'muted' }, icon('link_off'), ' No service address yet.')); return; }
    mount(state, h('div', { class: 'center-pad' }, loadingIndicator(40, 'Connecting')));
    const started = performance.now();
    try {
      const r = await api.post('/api/backends/models', { profile: prof });
      listed = r.models;
      mount(state, chip('Connected', { icon: 'check_circle', tone: 'primary' }),
        h('span', { class: 'muted small tnum' }, ` ${Math.round(performance.now() - started)} ms · ${listed.length ? `${listed.length} models` : 'No models listed'}`));
      paintModels(ext.model);
    } catch (e) {
      mount(state, chip('No connection', { icon: 'cancel', tone: 'error' }), h('p', { class: 'error-text small' }, e.message));
    }
  });
  const update = el.update;
  el.update = (prof, opts) => { latest = prof; update(prof, opts); };
  return el;
}

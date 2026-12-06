// Reading and writing one parameter of a profile, and rendering parameter groups for a profile.
import { h, card, icon, mount, remount, fmt, chip, dialog } from './ui.js';
import { store, modelByPath, modelArch } from './store.js';
import { paramRow, applies, valueText, defaultValueText } from './params-ui.js';
import { api } from './api.js';
import { rollingNumber } from './charts.js';
import { t } from './strings.js';

export function getValue(prof, def, mi = 0) {
  if (def.where === 'server') return (prof.server || {})[def.key];
  if (def.per_model) return ((prof.models[mi] || {}).params || {})[def.key];
  return (prof.params || {})[def.key];
}

export function setValue(prof, def, value, mi = 0) {
  const tgt = def.where === 'server' ? (prof.server ||= {})
    : def.per_model ? ((prof.models[mi] ||= { path: '', params: {} }).params ||= {})
      : (prof.params ||= {});
  if (value === undefined) delete tgt[def.key]; else tgt[def.key] = value;
}

export function profileArchs(prof) {
  return [...new Set((prof.models || []).map(m => modelByPath(m.path)?.arch).filter(Boolean))];
}

// a parameter the chosen engine version does not know is left out, unless the profile already sets it (to unset it)
const offered = (def, prof) => !store.missingParams.includes(def.key) || ![undefined, null, ''].includes(getValue(prof, def));

// The groups of parameter cards for a profile. `keys` limits to some keys (the home page's common ones). `current()` gives
// the profile object being edited right now: a page replaces its object after saving, and a control built earlier
// must write into the new one, not into the one it was built for (it did not, and later edits never arrived).
export function paramGroups(prof, { onChange, keys = null, groups = null, advancedOpen = false, current = null } = {}) {
  const cur = () => (current ? current() : prof);
  const main = modelByPath(prof.models[0]?.path);
  const arch = modelArch(main);
  const archIds = profileArchs(prof);
  const out = [];
  for (const g of store.schema.groups) {
    if (groups && !groups.includes(g.id)) continue;
    const defs = store.schema.params.filter(d => d.group === g.id && (!keys || keys.includes(d.key))
      && d.key !== 'port' && d.control !== 'part'           // a part is edited by another parameter's control
      && applies(d, archIds.length ? archIds : (arch ? [arch.id] : [])) && offered(d, prof));
    if (!defs.length) continue;
    // the main model's merged settings, for controls whose advice depends on other keys (images on, ...)
    const entry = () => ({ ...(cur().params || {}), ...((cur().models[0] || {}).params || {}) });
    const byKey = key => store.schema.params.find(x => x.key === key);
    const row = d => paramRow(d, getValue(prof, d), {
      arch, model: main, entry: entry(),
      gpu: d.control === 'gpus' ? { mode: getValue(prof, byKey('gpu-mode')), share: getValue(prof, byKey('gpu-share')) } : null,
      onChange: (v, opts) => {
        if (d.control === 'gpus') for (const [key, value] of Object.entries(v)) setValue(cur(), byKey(key), value);
        else setValue(cur(), d, v);
        document.dispatchEvent(new CustomEvent('lv-param', { detail: { key: d.key, entry: entry() } }));
        onChange && onChange(d, v, opts);
      },
    });
    const common = defs.filter(d => d.level === 'common');
    const adv = defs.filter(d => d.level !== 'common');
    const body = h('div', { class: 'param-grid' }, common.map(row));
    let advEl = null;
    if (adv.length) {
      const det = h('details', { class: 'adv', open: advancedOpen || g.id === 'advanced' ? undefined : undefined },
        h('summary', {}, icon('expand_more', 'adv-chev'), `More ${g.id === 'advanced' ? '' : g.label} parameters (${adv.length})`),
        h('div', { class: 'param-grid' }, adv.map(row)));
      if (advancedOpen) det.open = true;
      advEl = det;
    }
    if (g.id === 'advanced') {
      // the whole group is collapsed by default
      const det = h('details', { class: 'group-collapse' }, h('summary', { class: 'card-head' }, icon(g.icon, 'card-icon'),
        h('div', { class: 'card-titles' }, h('h3', { class: 'card-title' }, g.label), h('div', { class: 'card-sub' }, 'Folded by default; rarely needs changing')),
        icon('expand_more', 'adv-chev')), h('div', { class: 'param-grid' }, defs.map(row)));
      out.push(h('section', { class: 'card card-group' }, det));
      continue;
    }
    out.push(card(g.label, { icon: g.icon, cls: 'card-group' }, body, advEl));
  }
  return out;
}

// ---------------------------------------------------------------- restore defaults
// "Default" of a profile = its own baseline (`prof.baseline`, which the default profile has) and, for what the baseline does not mention, the plain Basalt default. A value counts as different when it
// would make Basalt behave differently from the baseline's, so an unset value and the same value written out are equal.
const isSet = v => v !== undefined && v !== null && v !== '';
function effective(def, v, arch) {
  if (isSet(v)) return v;
  if (def.key === 'kv') return arch?.kv_default ?? null;
  if (def.key === 'spec') return arch?.spec_default ?? null;
  return def.default ?? (def.type === 'bool' ? false : null);
}
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// Everything in the parameters shown (`keys` / `groups` as in paramGroups) that differs from the profile's defaults,
// with what it would become. `target` is undefined when the default is "leave it unset".
export function changedParams(prof, { keys = null, groups = null } = {}) {
  const main = modelByPath(prof.models[0]?.path);
  const arch = modelArch(main);
  const archIds = profileArchs(prof);
  const ctx = { arch, model: main };
  const base = prof.baseline || {};
  const gl = Object.fromEntries(store.schema.groups.map(g => [g.id, g.label]));
  const out = [];
  for (const d of store.schema.params) {
    if ((groups && !groups.includes(d.group)) || (keys && !keys.includes(d.key)) || d.key === 'port') continue;
    if (!applies(d, archIds.length ? archIds : (arch ? [arch.id] : [])) || !offered(d, prof)) continue;
    const cur = getValue(prof, d);
    let target = isSet(base[d.key]) ? base[d.key] : undefined;
    if (d.key === 'kv' && arch && target && !arch.kv.includes(target)) target = undefined;    // another model since
    if (same(effective(d, cur, arch), effective(d, target, arch))) continue;
    out.push({ def: d, group: gl[d.group] || '', target,
      now: valueText(d, cur, ctx) === '(default)' ? `Default ${defaultValueText(d, ctx)}` : valueText(d, cur, ctx),
      to: target === undefined ? defaultValueText(d, ctx) : valueText(d, target, ctx) });
  }
  return out;
}

// One button's worth of "restore defaults": a list of what will change (like the BIOS "save changes" page), each
// item can be left out, and nothing happens until it is confirmed. Resolves to the number of values restored.
export async function restoreDefaults(prof, { note, ...opts } = {}) {
  const items = changedParams(prof, opts);
  const own = prof.baseline && Object.keys(prof.baseline).length > 0;
  const chosen = await pickReset(items.map(it => ({ ...it, label: it.def.label })), { note, own: own ? prof.name : null });
  chosen.forEach(it => setValue(prof, it.def, it.target));
  return chosen.length;
}

// The list itself: `items` are {label, group, now, to}; resolves to the ones left ticked (none when cancelled or when
// there is nothing to restore). `own` is the profile's name when its defaults are its own.
export async function pickReset(items, { note = 'Only edits the draft in this profile; press "Save" again to write it.', own = null } = {}) {
  if (!items.length) {
    await dialog({ title: 'Restore defaults', icon: 'restart_alt', body: h('p', {}, `Nothing to restore: all parameters here are already at the ${own ? `"${own}" ` : ''}defaults.`),
      actions: [{ label: 'Got it', value: true }] });
    return [];
  }
  const boxes = items.map(() => h('input', { type: 'checkbox', checked: true, class: 'reset-check' }));
  const count = h('span', { class: 'muted small' });
  const sync = () => { count.textContent = `${boxes.filter(b => b.checked).length} / ${items.length} selected`; };
  boxes.forEach(b => b.addEventListener('change', sync));
  sync();
  const all = h('input', { type: 'checkbox', checked: true, 'aria-label': 'Select all' });
  all.addEventListener('change', () => { boxes.forEach(b => { b.checked = all.checked; }); sync(); });
  const table = h('table', { class: 'table reset-table' },
    h('thead', {}, h('tr', {}, h('th', {}, all), h('th', {}, 'Parameters'), h('th', {}, 'Now'), h('th', {}, ''), h('th', {}, 'After restore'))),
    h('tbody', {}, items.map((it, i) => h('tr', {},
      h('td', {}, boxes[i]),
      h('td', {}, h('label', {}, it.label), h('div', { class: 'muted small' }, it.group)),
      h('td', { class: 'reset-now tnum' }, it.now), h('td', { class: 'reset-arrow' }, icon('arrow_forward')),
      h('td', { class: 'reset-to tnum' }, it.to)))));
  const ok = await dialog({ title: 'Restore default settings', icon: 'restart_alt', wide: true,
    body: h('div', { class: 'reset-body' },
      h('p', {}, `The ${items.length} parameters below will be reset to the ${own ? `"${own}" profile's ` : ''}defaults; other settings are unaffected.`),
      own ? h('p', { class: 'muted small' }, 'This profile keeps its own defaults; parameters they do not mention use the Basalt default.') : null,
      h('div', { class: 'reset-scroll' }, table), h('div', { class: 'reset-foot' }, count),
      h('p', { class: 'muted small' }, note)),
    actions: [{ label: 'Cancel', value: false }, { label: 'Restore selection', value: true, variant: 'filled' }] });
  return ok ? items.filter((it, i) => boxes[i].checked) : [];
}

// ---------------------------------------------------------------- VRAM estimate bar
// The estimate follows the controls while they are used: a request goes out at once and then at most every THROTTLE ms
// (also during a drag), the newest edit is always the last one asked for, and the figures and bar segments move to
// their new values (the page is built once; only values change, so the CSS transitions and number rolls can run).
const THROTTLE = 140;
const SEGS = [['s-other', 'other'], ['s-base', 'base'], ['s-experts', 'experts'], ['s-kv', 'kv'], ['s-spare', 'spare'],
  ['s-reserve', 'reserve'], ['s-free', 'free']];

export function estimateView() {
  const el = h('div', { class: 'estimate' });
  const kvNum = rollingNumber(m => (m == null ? '—' : fmt.mib(m)), 'est-num');
  const kvCap = h('span', { class: 'est-cap' });
  const ramA = rollingNumber(n => (n == null ? '—' : `≈ ${fmt.int(Math.round(n))}`), 'est-num');
  const ramB = rollingNumber(n => `→ ${fmt.int(Math.round(n ?? 0))}`, 'est-num');
  const ramCap = h('span', { class: 'est-cap' });
  const kvBox = h('div', { class: 'est-big' }, kvNum, kvCap);
  const ramBox = h('div', { class: 'est-big' }, h('span', { class: 'est-nums' }, ramA, ramB), ramCap);
  const chipHost = h('span', { class: 'est-chip' });
  const bar = h('div', { class: 'est-bar', role: 'img' });
  const legend = h('div', { class: 'est-legend' });
  const seg = {}, leg = {};
  for (const [cls, key] of SEGS) {
    seg[key] = h('div', { class: `est-seg ${cls}` });
    const val = rollingNumber(m => fmt.mib(m ?? 0), 'est-legval');
    leg[key] = { box: h('span', { class: 'est-leg' }, h('i', { class: cls }), t.est[key], val), val };
    bar.append(seg[key]);
    legend.append(leg[key].box);
  }
  const actual = h('p', { class: 'est-actual' }, icon('fact_check'), h('span', {}));
  const notes = h('ul', { class: 'est-notes' });
  const msg = h('p', { class: 'muted est-msg' }, 'Computing …');
  const cardList = h('ul', { class: 'est-cards', hidden: true });    // only for a run on several cards
  // memory and disk beyond the card: experts that stay in RAM, what does not fit (page file on the disk), the model file
  const hseg = cls => h('div', { class: `hseg ${cls}` });
  const hs = { others: hseg('h-others'), experts: hseg('h-exp'), spill: hseg('h-spill'), free: hseg('h-free') };
  const ramBar = h('div', { class: 'hbar', role: 'img' }, ...Object.values(hs));
  const expA = rollingNumber(m => (m == null ? '—' : fmt.mib(m)), 'est-legval');
  const expB = rollingNumber(m => (m == null ? '—' : fmt.mib(m)), 'est-legval');
  const expArrow = h('span', {}, ' → ');
  const ramRest = h('span', { class: 'hrest' });
  const ramText = h('div', { class: 'est-htext' }, 'Experts in RAM ', expA, expArrow, expB, ramRest);
  const ramWarn = h('p', { class: 'est-hwarn', hidden: true }, icon('warning'), h('span', {}));
  const diskText = h('div', { class: 'est-htext' });
  const host = h('div', { class: 'est-host', hidden: true },
    h('div', { class: 'est-hrow' }, h('div', { class: 'est-hlabel' }, icon('memory_alt'), 'RAM'), ramBar, ramText),
    ramWarn,
    h('div', { class: 'est-hrow' }, h('div', { class: 'est-hlabel' }, icon('hard_drive'), 'Disk'), diskText));
  const body = h('div', { class: 'est-body', hidden: true }, h('div', { class: 'est-head' }, kvBox, ramBox, chipHost), cardList, bar,
    legend, host, actual, notes);
  el.append(msg, body);

  const render = r => {
    const e = r.estimates[0];
    msg.hidden = !!e || false;
    body.hidden = !e;
    if (!e) { msg.hidden = false; msg.textContent = t.est.none; return; }
    const b = e.bar;
    kvNum.set(e.kv_mib);
    const many = e.parallel > 1 ? ` · ${e.parallel} requests at once` : '';
    kvCap.textContent = e.kv ? `KV cache (${e.kv} · ${fmt.ctx(e.max_context)}${many})`
      : `KV cache (context ${fmt.ctx(e.max_context)}${many})`;     // the format of an unknown architecture is not known
    const ramStart = e.ram_experts_start, ramFull = e.ram_experts_full;
    ramBox.hidden = !e.expert_total;
    ramBox.classList.toggle('warn', ramFull > 0);
    const range = !(ramStart === ramFull || ramFull == null);
    ramA.set(ramStart ?? null);
    ramB.set(range ? ramFull : null);
    ramB.hidden = !range;
    ramCap.textContent = ` experts in RAM (${fmt.int(e.expert_total)} total)${range ? ', startup → context full' : ''}`;
    mount(chipHost, chip(t.est.source[e.source] || e.source, { icon: e.source === 'measured' ? 'verified' : 'info', tone: e.source === 'measured' ? 'primary' : 'neutral' }));
    const several = (e.cards || []).length > 1;
    cardList.hidden = !several;
    if (several) remount(cardList, [e.mode, e.bar_card, e.cards], () => e.cards.map(c => h('li', {},
      h('b', {}, `GPU ${c.index}`), h('span', {}, ` · ${c.name || ''}`),
      h('span', { class: 'muted tnum' }, c.free_mib != null ? ` · ${fmt.mib(c.free_mib)} free / ${fmt.mib(c.total_mib)} total` : ''),
      e.mode !== 'pool' && c.main ? h('span', { class: 'chip chip-primary' }, 'Main') : null,
      e.mode === 'pool' && c.ram_experts_full != null ? h('span', { class: 'muted tnum' }, ` · ${fmt.int(c.ram_experts_full)} experts in RAM`) : null,
      e.mode === 'pool' && b && c.index === e.bar_card ? h('span', { class: 'chip' }, 'Shown below') : null)));
    bar.hidden = legend.hidden = !b;
    if (b) {
      const used = b.other + b.base + b.experts + b.kv + b.reserve + b.spare;
      const vals = { other: b.other, base: b.base, experts: b.experts, kv: b.kv, spare: b.spare, reserve: b.reserve, free: Math.max(0, b.total - used) };
      bar.setAttribute('aria-label', `VRAM: ${fmt.mib(b.total)} total`);
      for (const [, key] of SEGS) {
        const v = vals[key];
        seg[key].style.flexGrow = String(Math.max(0, v));       // always there, so a segment can grow from and shrink to nothing
        seg[key].style.minWidth = v > 0 ? '3px' : '0';
        seg[key].style.marginRight = v > 0 ? '2px' : '0';
        seg[key].title = `${t.est[key]}: ${fmt.mib(v)}`;
        leg[key].box.hidden = !(v > 0);
        leg[key].val.set(v);
      }
    }
    const hh = e.host;
    host.hidden = !hh;
    if (hh) {
      const full = hh.experts_full_mib, start = hh.experts_start_mib;
      const avail = hh.ram_avail_mib, total = hh.ram_total_mib;
      const known = total != null && full != null;
      ramBar.hidden = !known;
      if (known) {
        const inRam = Math.min(full, avail), spill = Math.max(0, full - avail);
        const vals = { others: Math.max(0, total - avail), experts: inRam, spill, free: Math.max(0, avail - full) };
        for (const k of Object.keys(hs)) {
          hs[k].style.flexGrow = String(vals[k]);
          hs[k].style.marginRight = vals[k] > 0 ? '2px' : '0';
          hs[k].title = `${{ others: 'Used by other programs', experts: 'Experts (in RAM)', spill: 'Does not fit (spills to disk)', free: 'Free' }[k]}: ${fmt.mib(vals[k])}`;
        }
        ramBar.setAttribute('aria-label', `RAM: ${fmt.mib(total)} total, ${fmt.mib(avail)} free`);
      }
      const range = full != null && start != null && Math.round(start) !== Math.round(full);
      expA.set(range || full == null ? start : full);
      expB.set(range ? full : null);
      expB.hidden = expArrow.hidden = !range;
      ramRest.textContent = (total != null ? ` · ${fmt.mib(avail)} free / ${fmt.mib(total)} total` + (hh.at_start ? ' (before the engine started)' : '') : '')
        + (e.expert_total ? '' : ' (no experts kept in RAM)');
      const spill = hh.spill_full_mib || 0;
      ramBox.classList.toggle('warn', ramBox.classList.contains('warn') || spill > 0);
      ramWarn.hidden = !(spill > 0);
      if (spill > 0) {
        const over = full > (hh.commit_avail_mib ?? 0);
        ramWarn.classList.toggle('bad', over);
        ramWarn.lastChild.textContent = over
          ? `About ${fmt.mib(spill)} won't fit in free RAM, and the system can only allocate ${fmt.mib(hh.commit_avail_mib ?? 0)} more in all: startup may fail`
          : `About ${fmt.mib(spill)} won't fit in free RAM and will use virtual memory on disk, which is noticeably slower`;
      }
      const parts = [];
      if (hh.model_file_mib) parts.push(`Model files ${fmt.mib(hh.model_file_mib)}${hh.table_on_disk
        ? ' (mostly n-gram tables, read from disk on demand at runtime; an SSD is best)' : ' (read from disk once at startup)'}`);
      if (hh.disk_free_mib != null) parts.push(`${fmt.mib(hh.disk_free_mib)} free on the drive (${hh.disk_where})`);
      parts.push(spill > 0 ? `Expected virtual memory use: ${fmt.mib(spill)}` : 'Virtual memory will not be used');
      diskText.textContent = parts.join(' · ');
    }
    const a = r.actual;
    actual.hidden = !(a && a.ram_experts != null);
    if (!actual.hidden) {
      actual.lastChild.textContent = `Actual (engine log): ${fmt.int(a.ram_experts)} experts planned for RAM` + (a.copied_back ? `, of which ${fmt.int(a.copied_back)} have been copied back to the GPU` : '')
        + (a.copies_now != null ? `; ${fmt.int(a.copies_now)} copies in VRAM now` : '')
        + (a.kv_pool_mib ? `; KV pool ${fmt.mib(a.kv_pool_mib)} (${fmt.int(a.kv_positions)} positions)` : '')
        + (a.free_after_load_mib != null ? `; ${fmt.mib(a.free_after_load_mib)} free after loading` : '');
    }
    notes.hidden = !e.notes.length;
    mount(notes, e.notes.map(n => h('li', {}, n)));
  };

  let want = null, inflight = false, again = false, timer = 0, lastAt = 0;
  const run = async () => {
    if (inflight) { again = true; return; }
    inflight = true; again = false; lastAt = Date.now();
    el.classList.add('busy');
    try { render(await api.post('/api/estimate', { profile: want })); msg.classList.remove('error-text'); if (!body.hidden) msg.hidden = true; }
    catch (e) { msg.hidden = false; msg.classList.add('error-text'); msg.textContent = e.message; }
    finally {
      inflight = false;
      if (again) run(); else el.classList.remove('busy');
    }
  };
  el.update = (prof, { immediate = false } = {}) => {
    want = prof;
    if (immediate) { clearTimeout(timer); timer = 0; run(); return; }
    if (timer) return;
    timer = setTimeout(() => { timer = 0; run(); }, Math.max(0, THROTTLE - (Date.now() - lastAt)));
  };
  return el;
}

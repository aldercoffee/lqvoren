// Renders parameter controls from the backend's schema. A control edits one value; `onChange(value)` with
// `undefined` means "unset" (Basalt's default applies).
import { h, mount, buttonGroup, selectField, slider, switchEl, textField, helpTip, iconButton, icon, fmt } from './ui.js';
import { store } from './store.js';
import { cpuControl } from './cpu-ui.js';
import { gpuControl } from './gpu-ui.js';

// The slider's stops: every power of two and the halfway point between two of them (1K, 1.5K, 2K, 3K, 4K, 6K ...);
// anything else is typed into the field next to it.
export function ctxStops(min, max) {
  const out = [];
  for (let v = 1024; v <= max; v *= 2) {
    if (v >= min) out.push(v);
    const mid = v * 1.5;
    if (mid >= min && mid <= max) out.push(mid);
  }
  return out;
}

// "131072", "128k", "1.5M" -> tokens (NaN when it is none of those)
export function parseCtx(text) {
  const m = /^(\d+(?:\.\d+)?)([km])?$/.exec(String(text).trim().toLowerCase().replace(/[,\s_]/g, ''));
  if (!m) return NaN;
  return Math.round(parseFloat(m[1]) * (m[2] === 'k' ? 1024 : m[2] === 'm' ? 1048576 : 1));
}

// the options an enum offers for one model
export function enumOptions(def, arch, model) {
  if (def.options_from === 'kv') return (arch?.kv || []).map(v => ({ value: v, label: v }));
  if (def.options_from === 'efforts') return (arch?.efforts || []).map(v => ({ value: v, label: EFFORT[v] || v }));
  if (def.options_from === 'vision') {
    // only "off" and "dynamic" (encoded inside the engine, borrowing the expert cache): the other ways Basalt can place the
    // image encoder are not offered
    let modes = (arch?.vision || ['off']).filter(m => m === 'off' || m === 'dynamic');
    if (model && !model.has_vision) modes = ['off'];
    return modes.map(m => ({ value: m, label: VISION[m] || m }));
  }
  if (def.options_from === 'drafters') {       // only the qwen4exp loader lets one choose; any model can go without
    const own = model?.arch === 'qwen4exp' ? model.drafters || [] : [];
    return [...own, 'off'].map(v => ({ value: v, label: DRAFTER[v] || v }));
  }
  return (def.options || []).map(v => ({ value: v, label: v }));
}
const DRAFTER = { mtp: 'MTP', dflash2: 'DFlash 2', off: 'Off' };
const EFFORT = { none: 'No thinking', minimal: 'Rare', low: 'Low', medium: 'Medium', high: 'High', xhigh: 'Very high', max: 'Maximum' };
const VISION = { off: 'Off', dynamic: 'dynamic' };

// Is a parameter shown for these architectures (hidden when no model of the profile takes it)?
export function applies(def, archIds) {
  if (def.platform === 'linux' && store.schema.platform === 'win32') return false;
  if (!def.archs) return true;
  if (!archIds.length) return false;
  return archIds.some(a => def.archs.includes(a));
}

function defaultText(def, arch, model) {
  if (def.key === 'kv') return arch?.kv_default ? `Default ${arch.kv_default}` : 'Default';
  if (def.key === 'spec') return arch?.spec_default != null ? `Default ${arch.spec_default}` : 'Default';
  if (def.key === 'vram-reserve-mib') return arch?.reserve_default_mib ? `Default ${arch.reserve_default_mib}` : 'Default 700';
  if (model?.sampling && def.where === 'entry') {
    const s = model.sampling[def.key];
    if (s !== undefined) return `Model default ${s}`;
  }
  if (def.default === null || def.default === undefined) return 'Default';
  if (typeof def.default === 'boolean') return def.default ? 'Default on' : 'Default off';
  return `Default ${def.default}`;
}

export function paramRow(def, value, { arch, model, onChange, compact = false, disabled = false, entry, gpu }) {
  const isSet = value !== undefined && value !== null && value !== '';
  const control = paramControl(def, value, { arch, model, onChange, disabled, entry, gpu });
  const head = h('div', { class: 'param-head' },
    h('span', { class: 'param-label' }, def.label),
    def.lossy ? h('span', { class: 'param-lossy', title: 'Changes model output' }, icon('warning'), 'Change output') : null,
    helpTip(def.help + (def.where === 'engine' ? `\n\nEngine parameter --${def.key}` : `\n\nSetting ${def.key}`), def.lossy),
  );
  return h('div', { class: `param${def.lossy ? ' param-lossy-row' : ''}${isSet ? ' is-set' : ''}`, dataset: { key: def.key } }, head, control);
}

function num(v) { if (v === '' || v === null || v === undefined) return undefined; const n = Number(v); return Number.isFinite(n) ? n : v; }

// Presets (e.g. the VRAM left free after loading): a connected button group, "custom" opens a number field, and a
// line below says what the choice means for this model. The preset equal to `def.default` is what an unset value
// means, so choosing it stores nothing; a value of 0 means "leave it to Basalt's own default".
function presetControl(def, value, { arch, model, entry: entry0 = {}, onChange }) {
  let entry = entry0;
  const extra = arch?.reserve_extra_mib || 0, dflt = arch?.reserve_default_mib || 700;      // Basalt's own default
  const blob = model?.expert_blob_bytes ? model.expert_blob_bytes / 2 ** 20 : 5;
  const eff = value ?? def.default ?? null;
  const known = eff == null || def.presets.some(p => p.value === eff);
  let mode = known ? String(eff) : '__custom';
  const box = h('div', { class: 'param-combo' });
  const note = h('div', { class: 'preset-note small' });
  const free = v => (!v ? dflt : v + extra);
  const store_ = n => onChange(n === def.default ? undefined : n);
  let describe = v => {
    const f = free(v);
    const more = Math.round((dflt - f) / blob);
    const parts = [!v ? `Basalt's own default: leaves about ${fmt.mib(f)} free after loading`
      : `About ${fmt.mib(f)} free after loading${extra ? `(${v} + ${extra} for later loads)` : ''}`];
    if (more > 0) parts.push(`About ${more} more experts in VRAM than the Basalt default`);
    else if (more < 0) parts.push(`About ${-more} fewer experts than the Basalt default`);
    const visionOn = entry.vision && entry.vision !== 'off';
    const warn = visionOn && v && f < 512 + extra
      ? 'Image input is on: the image encoder takes some extra VRAM on its first run (how much varies by model); “Balanced” or higher is advised' : (v && f < 768 ? 'Other programs (browser, ComfyUI) may not fit on the GPU, so Windows swaps VRAM to RAM and it slows down' : '');
    mount(note, h('span', {}, parts.join('; ')), warn ? h('span', { class: 'warn-text' }, icon('warning'), warn) : null);
  };
  const custom = textField({ label: def.label, type: 'number', value: known ? '' : value, min: def.min, max: def.max, step: def.step,
    suffix: def.unit, placeholder: 'e.g. 384', onChange: v => { const n = num(v); if (n !== undefined) { describe(n); store_(n); } } });
  const group = buttonGroup({
    options: [...def.presets.map(p => ({ value: String(p.value), label: p.label,
      title: p.value === 0 ? `Basalt's own default: about ${fmt.mib(dflt)} free after loading` : `About ${p.value}${extra ? ' + ' + extra : ''} MiB free after loading${p.value === def.default ? ' (default)' : ''}` })),
    { value: '__custom', label: 'Custom' }],
    value: mode, label: def.label,
    onChange: v => {
      mode = v;
      custom.hidden = v !== '__custom';
      if (v === '__custom') { custom.input.focus(); return; }
      const n = Number(v);
      describe(n);
      store_(n);
    } });
  custom.hidden = mode !== '__custom';
  box.append(group, custom, note);
  let shown = eff;
  const origDescribe = describe;
  describe = v => { shown = v; origDescribe(v); };
  describe(eff);
  // another parameter changed (images on or off): the advice here depends on it, so say it again without rebuilding the page
  const onParam = ev => {
    if (!box.isConnected) { document.removeEventListener('lv-param', onParam); return; }
    if (ev.detail?.entry) { entry = ev.detail.entry; origDescribe(shown); }
  };
  document.addEventListener('lv-param', onParam);
  return box;
}

// ---------------------------------------------------------------- reading a value, for the "restore defaults" list
const isSetValue = v => v !== undefined && v !== null && v !== '';

export function valueText(def, v, { arch, model } = {}) {
  if (!isSetValue(v)) return '(default)';
  if (def.presets) {
    const p = def.presets.find(x => x.value === v);
    return p ? `${p.label} (${v === 0 ? 'Basalt default' : v + ' MiB'})` : `${v} MiB`;
  }
  switch (def.type) {
    case 'ctx': return `${fmt.ctx(v)} (${fmt.int(v)})`;
    case 'bool': return v ? 'On' : 'Off';
    case 'enum': return enumOptions(def, arch, model).find(o => String(o.value) === String(v))?.label || String(v);
    case 'list': return Array.isArray(v) ? v.join(', ') : String(v);
    case 'gpus': return Array.isArray(v) ? v.map(n => `GPU ${n}`).join(', ') : String(v);
    case 'num_or_true': return v === true ? 'On (default)' : String(v);
    default: return String(v) + (def.unit ? ` ${def.unit}` : '');
  }
}

export function defaultValueText(def, { arch, model } = {}) {
  if (def.presets) { const p = def.presets.find(x => x.value === def.default); return p ? `${p.label} (${p.value} MiB)` : 'Default'; }
  if (def.type === 'ctx') return valueText(def, def.default ?? 8192);
  const t = defaultText(def, arch, model).replace(/^(模型)?默认\s*/, '');
  return t || 'Basalt default';
}

export function paramControl(def, value, { arch, model, onChange, disabled, entry, gpu }) {
  if (def.presets) return presetControl(def, value, { arch, model, entry, onChange });
  if (def.control === 'cpu') return cpuControl(def, value, { cpu: store.schema.cpu, onChange });
  // edits "gpu", "gpu-mode" and "gpu-share" together: onChange gets all three
  if (def.control === 'gpus') return gpuControl(def, value, { cards: store.schema.gpus || [], modes: store.gpuModes,
    maxGpus: model?.options?.max_gpus ?? undefined, mode: gpu?.mode, share: gpu?.share, disabled, onChange });
  const dflt = defaultText(def, arch, model);
  switch (def.type) {
    case 'ctx': {
      const min = arch?.ctx_min || 1024, max = arch?.ctx_max || 1048576;
      const v = value ?? def.default ?? 8192;
      const msg = h('div', { class: 'tf-support' });
      const field = textField({ label: 'Custom length', value: String(v), suffix: 'token', width: '190px',
        onChange: txt => {
          const n = parseCtx(txt);
          if (!Number.isFinite(n)) { msg.textContent = 'Unclear: can be written as 131072, 128K or 1.5M'; field.input.value = String(cur); return; }
          if (!(n === 0 && def.zero) && (n < min || n > max)) { msg.textContent = `This model supports ${fmt.ctx(min)} (${fmt.int(min)}) to ${fmt.ctx(max)} (${fmt.int(max)})`; field.input.value = String(cur); return; }
          msg.textContent = '';
          cur = n; field.input.value = String(n); sl.setValue(n); onChange(n);
        } });
      let cur = v;
      const sl = slider({
        stops: ctxStops(min, max), value: v, label: def.label, disabled, format: n => (n === 0 && def.zero) || `${fmt.ctx(n)} · ${fmt.int(n)}`,
        onInput: n => { cur = n; field.input.value = String(n); msg.textContent = ''; onChange(n, { live: true }); },
        onChange: n => { cur = n; onChange(n); },
      });
      if (disabled) field.input.disabled = true;
      return h('div', { class: 'ctx-control' }, sl, h('div', { class: 'ctx-custom' }, field,
        h('span', { class: 'muted small' }, 'The slider moves in steps; for another length type it here (131072, 128K, 1.5M all work)'),
        def.zero ? h('span', { class: 'muted small' }, `Enter 0 = ${def.zero}`) : null, msg));
    }
    case 'enum': {
      const opts = enumOptions(def, arch, model);
      if (def.options_from === 'vision') {         // two plain choices: off (the default) or dynamic, no extra "default" button
        return buttonGroup({ options: opts, value: value ?? def.default ?? 'off', label: def.label, disabled,
          onChange: v => onChange(v === (def.default ?? 'off') ? undefined : v) });
      }
      if (opts.length && opts.length <= 7) {
        const all = [{ value: '__unset', label: 'Default', title: dflt }, ...opts];
        return buttonGroup({ options: all, value: value ?? '__unset', label: def.label, disabled,
          onChange: v => onChange(v === '__unset' ? undefined : v) });
      }
      return selectField({ label: def.label, value: value ?? '', disabled,
        options: [{ value: '', label: dflt }, ...opts], onChange: v => onChange(v || undefined) });
    }
    case 'bool': {
      const eff = value ?? def.default ?? false;
      return switchEl({ checked: eff, label: eff ? 'On' : 'Off', description: value === undefined ? dflt : 'Set by hand', disabled,
        onChange: c => onChange(c === (def.default ?? false) ? undefined : c) });
    }
    case 'int': case 'float': {
      return textField({ label: def.label, type: 'number', value: value ?? '', placeholder: dflt, suffix: def.unit,
        min: def.min, max: def.key === 'parallel' ? Math.min(def.max || 64, arch?.parallel_max || 64) : def.max,
        step: def.step || (def.type === 'int' ? 1 : 'any'), onChange: v => onChange(num(v)), width: 'min(100%, 220px)' });
    }
    case 'auto_int':
      return textField({ label: def.label, value: value ?? '', placeholder: dflt, onChange: v => onChange(v === '' ? undefined : (v === 'auto' ? 'auto' : num(v))) });
    case 'num_or_true': {
      const mode = value === undefined ? 'off' : (value === true ? 'on' : 'value');
      const box = h('div', { class: 'param-combo' });
      const grp = buttonGroup({ options: [{ value: 'off', label: 'Off' }, { value: 'on', label: 'On (default)' }, { value: 'value', label: 'Set' }],
        value: mode, label: def.label, onChange: m => {
          if (m === 'off') onChange(undefined); else if (m === 'on') onChange(true); else onChange(def.min ?? 0.5);
        } });
      box.append(grp);
      if (mode === 'value') box.append(textField({ label: 'Value', type: 'number', value, min: def.min, max: def.max, step: def.step, onChange: v => onChange(num(v)) }));
      return box;
    }
    case 'list':
      return textField({ label: def.label, value: Array.isArray(value) ? value.join(', ') : (value ?? ''), placeholder: 'Separate with commas',
        onChange: v => { const l = v.split(',').map(s => s.trim()).filter(Boolean); onChange(l.length ? l : undefined); } });
    default:
      return textField({ label: def.label, value: value ?? '', placeholder: dflt, onChange: v => onChange(v.trim() || undefined) });
  }
}

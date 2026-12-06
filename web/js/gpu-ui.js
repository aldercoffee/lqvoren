// Drafted by the local Qwen4-35B-A3B, reviewed and tested by Claude.
// gpu-ui.js — which graphics cards the engine uses (one, several or any mix), the main one, how they work together
import { h, mount, buttonGroup, textField, icon, fmt } from './ui.js';

const MODE_LABEL = { peer: 'Peer', split: 'Split', pool: 'Pool' };
const MODE_NOTE = {
  peer: 'The main card does the work; the others hold part of the model or read long prompts',
  split: "The model's layers are divided between the cards, for a model or context that does not fit on one",
  pool: 'Each card runs its own copy and requests are shared out between them; every card needs room for the whole model, and one reply is no faster',
};
const shortName = (card) => String(card.name || '').replace(/^NVIDIA\s+/, '').replace(/^GeForce\s+/, '');

function normalise(value, list) {
  const all = list.map((c) => c.index);
  let raw;
  if (value === undefined || value === null || value === '') raw = all.slice(0, 1);
  else if (typeof value === 'string') raw = value.trim().toLowerCase() === 'all' ? all.slice() : value.split(',');
  else if (Array.isArray(value)) raw = value;
  else raw = [value];
  const out = { known: [], gone: [] };
  for (const part of raw) {
    const n = typeof part === 'number' ? part : Number(String(part).trim());
    if (!Number.isFinite(n) || out.known.includes(n) || out.gone.includes(n)) continue;
    (all.includes(n) ? out.known : out.gone).push(n);
  }
  return out;
}

export function gpuControl(def, value, { cards, modes, maxGpus, mode, share, disabled, onChange }) {
  const list = Array.isArray(cards) ? cards : [];
  const here = new Set(list.map((c) => c.index));
  const first = list.length ? list[0].index : undefined;
  const modeList = Array.isArray(modes) ? modes.slice() : [];
  const start = normalise(value, list);
  const chips = {};
  let sel = start.known, missing = start.gone, curMode = mode;
  let curShare = Array.isArray(share) ? share.slice() : undefined;
  let shareWarn = '', shareNote = null, showNote = null;
  const root = h('div', { class: 'param-combo gpu-pick' });

  const limitTitle = (m, n) => {
    if (!MODE_LABEL[m] || m === 'pool' || typeof maxGpus !== 'number' || n <= maxGpus) return undefined;
    return maxGpus === 1 ? 'This model runs on one card; only pool can use several' : `This model uses at most ${maxGpus} cards this way`;
  };
  const allowed = () => ['peer', 'split', 'pool'].filter((m) => modeList.includes(m) && !limitTitle(m, sel.length));
  const patch = () => ({
    gpu: sel.length > 1 || (sel.length === 1 && sel[0] !== first) ? sel.slice() : undefined,
    'gpu-mode': sel.length > 1 ? curMode : undefined,
    'gpu-share': sel.length > 1 && (curMode === 'peer' || curMode === 'split') ? curShare : undefined,
  });

  function forget() {
    if (!missing.length) return;
    missing = [];
    const kept = sel.filter((n) => here.has(n));
    sel = kept.length ? kept : first === undefined ? [] : [first];
  }
  function report(pickMode) {
    curShare = undefined;
    if (sel.length > 1) { if (pickMode) { const ok = allowed(); curMode = ok.includes(curMode) ? curMode : ok[0]; } }
    else curMode = undefined;
    draw();
    onChange(patch());
  }
  function toggle(i) {
    if (disabled) return;
    const had = missing.length > 0;
    forget();
    if (sel.length === 1 && sel[0] === i) { if (!had) return; }
    else sel = sel.includes(i) ? sel.filter((x) => x !== i) : sel.concat(i);
    report(true);
    if (chips[i]) chips[i].focus();
  }
  function setMain(v) {
    if (disabled) return;
    const n = Number(v);
    if (!sel.includes(n)) return;
    forget();
    if (!sel.includes(n) || n === sel[0]) return;
    sel = [n].concat(sel.filter((x) => x !== n));
    report(false);
  }
  function setMode(v) {
    if (disabled || v === curMode) return;
    forget();
    curMode = v;
    draw();
    onChange(patch());
  }
  function repair() {
    if (disabled) return;
    forget();
    report(true);
  }
  function commitShare(text) {
    if (disabled) return;
    const had = missing.length > 0;
    if (had) { forget(); draw(); }
    const t = String(text).trim();
    const parts = t === '' ? [] : t.split(',').map((s) => Number(s.trim()));
    if (t !== '' && (parts.length !== sel.length || !parts.every((n) => Number.isFinite(n) && n > 0))) {
      shareWarn = 'Give one positive number for each card';
      showNote();
      if (had) onChange(patch());
      return;
    }
    shareWarn = '';
    curShare = t === '' ? undefined : parts;
    onChange(patch());
  }
  function shareRow() {
    shareNote = h('div', { class: 'preset-note small' });
    showNote = () => mount(shareNote,
      `Relative share of each card in this order: ${sel.map((i) => 'GPU ' + i).join(', ')} (for example 3,1)`,
      shareWarn ? h('span', { class: 'warn-text' }, icon('warning'), shareWarn) : null);
    showNote();
    const field = textField({ label: 'Card shares', value: curShare ? curShare.join(',') : '', placeholder: 'Automatic', width: 'min(100%, 260px)', disabled, onChange: commitShare });
    return h('div', { class: 'gpu-share' }, h('div', { class: 'gpu-sub' }, 'Card shares'), field, shareNote);
  }
  function draw() {
    if (!list.length) { mount(root, h('div', { class: 'preset-note small' }, 'No NVIDIA graphics card was found on this computer')); return; }
    shareWarn = '';
    const many = sel.length > 1;
    const alone = list.length === 1;          // nothing to choose: everything is shown, greyed out
    const body = [];
    for (const c of list) {
      const on = sel.includes(c.index);
      chips[c.index] = h('button', {
        type: 'button', class: 'chip chip-pick ' + (on ? 'chip-primary' : 'chip-neutral'), 'aria-pressed': String(on), disabled: disabled || alone,
        title: c.support === 'fail' ? "This engine can't run on this card" : undefined, onclick: () => toggle(c.index),
      }, c.support === 'fail' ? icon('warning') : on ? icon('check') : null,
        `GPU ${c.index} · ${shortName(c)} · ${fmt.mib(c.mem_total_mib)}`,
        on && many && c.index === sel[0] ? h('b', {}, ' · Main') : null);
    }
    body.push(h('div', { class: 'gpu-chips', role: 'group', 'aria-label': def.label }, list.map((c) => chips[c.index])));
    if (missing.length) {
      body.push(h('div', { class: 'gpu-missing' },
        h('span', { class: 'warn-text' }, icon('warning'), `This computer has no GPU ${missing.join(', ')}, which this profile names`),
        h('button', { type: 'button', class: 'chip chip-pick chip-neutral', disabled, onclick: repair }, 'Use only the cards that are here')));
    }
    if (alone) {
      if (modeList.length) {
        body.push(h('div', { class: 'gpu-sub' }, 'How the cards work together'));
        body.push(buttonGroup({ options: modeList.map((m) => ({ value: m, label: MODE_LABEL[m] })), value: undefined,
          label: 'How the cards work together', disabled: true }));
      }
      body.push(h('div', { class: 'preset-note small' }, 'This computer has one graphics card, so there is nothing to choose'));
    }
    if (many) {
      body.push(h('div', { class: 'gpu-sub' }, 'Main card'));
      body.push(buttonGroup({ options: sel.map((i) => ({ value: String(i), label: `GPU ${i}` })), value: String(sel[0]), label: 'Main card', disabled, onChange: setMain }));
      body.push(h('div', { class: 'gpu-sub' }, 'How the cards work together'));
      const opts = modeList.map((m) => ({ value: m, label: MODE_LABEL[m], title: limitTitle(m, sel.length), disabled: !!limitTitle(m, sel.length) }));
      body.push(buttonGroup({ options: opts, value: curMode, label: 'How the cards work together', disabled, onChange: setMode }));
      body.push(h('div', { class: 'preset-note small' }, curMode ? MODE_NOTE[curMode] : 'Choose how the cards work together',
        limitTitle(curMode, sel.length) ? h('span', { class: 'warn-text' }, icon('warning'), limitTitle(curMode, sel.length)) : null));
      if ((curMode === 'peer' || curMode === 'split') && !limitTitle(curMode, sel.length)) body.push(shareRow());
    }
    mount(root, ...body);
  }
  draw();
  return root;
}

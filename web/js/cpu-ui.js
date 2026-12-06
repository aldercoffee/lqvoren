// Drafted by the local Qwen4-35B-A3B, reviewed and tested by Claude.
// cpu-ui.js — thread-count control: auto / performance cores / all cores / custom
import { h, mount, buttonGroup, textField } from './ui.js';

export function cpuOptions(cpu) {
  const opts = [{ value: 'auto', label: 'Automatic', threads: cpu ? cpu.auto_workers : null }];
  if (cpu && cpu.efficiency > 0) opts.push({ value: String(cpu.performance), label: 'P-cores', threads: cpu.performance });
  if (cpu) opts.push({ value: String(cpu.physical), label: 'All cores', threads: cpu.physical });
  opts.push({ value: 'custom', label: 'Custom', threads: null });
  const seen = new Set();
  return opts.filter(o => !seen.has(o.value) && seen.add(o.value));
}

export function cpuControl(def, value, { cpu, onChange }) {
  const options = cpuOptions(cpu);
  const presets = options.filter(o => o.value !== 'auto' && o.value !== 'custom');
  let current = typeof value === 'number' ? value : undefined;
  const matched = current === undefined ? null : presets.find(o => Number(o.value) === current);
  let selected = current === undefined ? 'auto' : matched ? matched.value : 'custom';

  const note = h('div', { class: 'preset-note small' });
  const render = () => {
    if (!cpu) {
      note.textContent = "Could not read this computer's CPU core count";
      return;
    }
    let s = `This machine: ${cpu.physical} cores, ${cpu.logical} threads`;
    if (cpu.efficiency > 0) s += ` (${cpu.performance} performance cores + ${cpu.efficiency} efficiency cores)`;
    s += current === undefined ? `; auto = ${cpu.auto_workers} threads` : `; currently using ${current} threads`;
    note.textContent = s;
  };

  const field = textField({
    label: def.label,
    type: 'number',
    value: selected === 'custom' ? String(current) : undefined,
    min: def.min,
    max: def.max,
    step: 1,
    placeholder: 'e.g. 8',
    onChange: text => {
      const n = Number(text);
      if (!Number.isInteger(n) || n < def.min || n > def.max) {
        note.textContent = `Enter an integer from ${def.min} to ${def.max}`;
        return;
      }
      current = n;
      onChange(n);
      render();
    },
  });
  field.hidden = selected !== 'custom';

  const group = buttonGroup({
    options: options.map(o => ({ value: o.value, label: o.label, title: o.threads != null ? `${o.threads} threads` : undefined })),
    value: selected,
    label: def.label,
    onChange: v => {
      selected = v;
      if (v === 'custom') {
        field.hidden = false;
        field.input.focus();
        return;
      }
      field.hidden = true;
      const opt = options.find(o => o.value === v);
      current = v === 'auto' ? undefined : Number(opt.threads);
      onChange(current);
      render();
    },
  });

  render();
  return h('div', { class: 'param-combo' }, group, field, note);
}

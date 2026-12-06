// When a start with Basalt was refused because Basalt can't run on the chosen card: what Basalt needs, and the way on
// inside lqvoren (another engine). Basalt is one engine among others, so nothing here is about lqvoren's hardware, plans
// or other programs.
import { h, dialog } from './ui.js';

function body(r) {
  return h('div', { class: 'gpu-explain' }, h('p', {}, r.why), r.other ? h('p', {}, r.other) : null,
    r.hint ? h('p', { class: 'muted' }, r.hint) : null);
}

// Resolves true when the person chooses to try anyway.
export async function askGpuUnsupported(r) {
  const v = await dialog({ title: r.title, icon: 'memory', body: body(r),
    actions: [{ label: 'Got it', value: false }, { label: 'Try to start anyway', value: true, variant: 'text' }] });
  return v === true;
}

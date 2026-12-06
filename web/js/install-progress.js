// Progress of a staged background job (the Basalt install): a step list, one overall bar with a percentage, and the
// figures of the step that is running (bytes, speed, time left; or what pip or the profile check is doing).
import { h, mount, icon, wavyProgress, fmt } from './ui.js';

const nf = n => (n == null ? '—' : fmt.size(n));

// What the running step says, from the job's `info` (the backend fills it; every field is optional).
export function detailText(info = {}) {
  switch (info.phase) {
    case 'starting': return info.message || 'Starting …';
    case 'downloading':
      return `Downloaded ${nf(info.done)} / ${nf(info.total)}` + (info.total ? ` (${(info.done / info.total * 100).toFixed(1)}%)` : '')
        + (info.speed ? ` · ${fmt.speed(info.speed)}` : '') + (info.eta != null ? ` · ${fmt.eta(info.eta)} left` : '');
    case 'checking': return `Checking existing package ${nf(info.done)} / ${nf(info.total)}`;
    case 'retry': return `Network interrupted, retrying in ${info.retry_in} seconds (${info.error || ''})`;
    case 'extracting': return info.total ? `Extracted ${nf(info.done)} / ${nf(info.total)}` : (info.message || 'Unpacking …');
    default: return info.message || '';
  }
}

// compact: no step list, for the card on the settings page
export function installProgress({ compact = false } = {}) {
  const wave = wavyProgress(0, 'Install progress');
  const pct = h('span', { class: 'ip-pct tnum' }, '0%');
  const stage = h('span', { class: 'ip-stage' });
  const detail = h('div', { class: 'ip-detail tnum', 'aria-live': 'polite' });
  const elapsed = h('span', { class: 'ip-elapsed muted small tnum' });
  const steps = h('ol', { class: 'ip-steps' });
  const el = h('div', { class: `ip${compact ? ' ip-compact' : ''}` },
    h('div', { class: 'ip-head' }, stage, h('span', { class: 'param-spacer' }), elapsed, pct), wave, detail, compact ? null : steps);

  function update(job) {
    const info = job.info || {};
    const failed = job.state === 'failed' || job.state === 'cancelled';
    const done = job.state === 'done';
    const p = done ? 1 : (typeof job.progress === 'number' ? job.progress : null);
    wave.set(p);
    pct.textContent = p == null ? '' : `${Math.floor(p * 100)}%`;
    const label = done ? 'Done' : (info.stage_label || 'Preparing');
    stage.textContent = info.stage_count && !done ? `Step ${info.stage_index}/${info.stage_count}: ${label}` : label;
    detail.textContent = done ? '' : (failed ? (job.state === 'cancelled' ? 'Cancelled' : `Failed: ${job.error || ''}`) : (detailText(info) || 'Starting …'));
    detail.className = `ip-detail tnum${failed && job.state === 'failed' ? ' error-text' : ''}`;
    const end = job.ended || Date.now() / 1000;
    elapsed.textContent = job.started ? `Elapsed ${fmt.dur(Math.max(0, Math.round(end - job.started)))}` : '';
    if (!compact && info.stages) {
      const cur = done ? info.stages.length : (info.stage_index || 1) - 1;
      mount(steps, info.stages.map((s, i) => {
        const state = i < cur ? 'done' : (i === cur ? (failed ? 'bad' : 'now') : 'todo');
        const ic = { done: 'check_circle', now: 'progress_activity', bad: 'error', todo: 'radio_button_unchecked' }[state];
        return h('li', { class: `ip-step ${state}`, 'aria-current': state === 'now' ? 'step' : undefined },
          icon(ic, state === 'now' ? 'spin' : ''), h('span', {}, s.label), h('span', { class: 'sr-only' }, { done: '(done)', now: '(in progress)', bad: '(failed)', todo: '(not started)' }[state]));
      }));
    }
  }
  return { el, update };
}

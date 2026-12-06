// A dialog that follows a background job (probe, bench, env repair, Basalt install) and shows its live output.
// With `panel` (see install-progress.js) the job's figures are drawn by it instead of a plain wavy bar. If the live
// stream goes quiet for a few seconds the job is polled instead, so the dialog never just sits there; a lost connection
// is said out loud.
import { h, dialog, wavyProgress, button, icon } from './ui.js';
import { api, stream } from './api.js';

export function followJob(job, { title, onDone, panel, dialogIcon = 'science' } = {}) {
  const out = h('pre', { class: 'job-log mono' });
  const wave = panel ? null : wavyProgress(null, 'In flight');
  const stateEl = h('div', { class: 'job-state' }, icon('hourglass_top'), 'Running…');
  const note = h('div', { class: 'job-note small warn-text', hidden: true });
  const extra = h('div', { class: 'job-extra' });
  let finished = false, lastEvent = Date.now(), poller = 0;
  const cancelBtn = button({ label: 'Cancel task', icon: 'cancel', variant: 'text', onClick: async () => {
    try { await api.post(`/api/jobs/${job.id}/cancel`); } catch (e) { note.hidden = false; note.textContent = e.message; }
  } });
  const logWrap = panel ? h('details', { class: 'job-details' }, h('summary', {}, icon('expand_more', 'adv-chev'), 'Verbose output'), out) : out;
  const body = h('div', { class: 'job-body' }, h('div', { class: 'job-top' }, stateEl, cancelBtn), note, panel ? panel.el : wave, logWrap, extra);
  if (panel) panel.update(job);

  const show = j => {
    if (panel) panel.update(j);
    else if (j.progress != null) wave.set(j.progress);
  };

  const finish = j => {
    if (finished) return;
    finished = true;
    s.close();
    clearInterval(poller);
    note.hidden = true;
    if (wave) wave.remove();
    cancelBtn.remove();
    show(j);
    const ok = j.state === 'done';
    stateEl.replaceChildren(icon(ok ? 'check_circle' : 'error'), ok ? 'Done' : (j.state === 'cancelled' ? 'Cancelled' : `Failed: ${j.error || ''}`));
    stateEl.className = `job-state ${ok ? 'ok' : 'bad'}`;
    onDone && onDone(j, extra);
  };

  const s = stream(`/api/jobs/${job.id}/stream`, {
    job: j => {
      lastEvent = Date.now();
      note.hidden = true;
      for (const ln of j.lines || []) out.append(h('div', { class: `log-line lv-${ln.level}` }, ln.text));
      if (j.lines?.length) out.scrollTop = out.scrollHeight;
      if (j.state !== 'running') return;          // the "end" event carries the final state
      show(j);
    },
    end: j => finish(j),
  }, { onState: ok => {
    if (!ok && !finished) { note.hidden = false; note.textContent = 'Connection to lqvoren lost, retrying (install continues in the background, nothing is interrupted)…'; }
  } });

  // poll when the stream is quiet: the job state arrives either way
  poller = setInterval(async () => {
    if (finished || Date.now() - lastEvent < 4000) return;
    try {
      const j = await api.get(`/api/jobs/${job.id}?log=0`);
      note.hidden = true;
      if (j.state !== 'running') finish(j); else show(j);
    } catch { /* the stream's own note says the connection is lost */ }
  }, 2000);

  const p = dialog({ title, icon: dialogIcon, wide: true, body, actions: [{ label: 'Close', value: true }] });
  p.then(() => { if (!finished) { s.close(); clearInterval(poller); } });
  return p;
}

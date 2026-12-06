// Copy diagnostics: shows what would be shared (so the person can read it first), then copies it. Nothing leaves the machine.
import { h, icon, dialog, copyText, loadingIndicator, snackbar } from './ui.js';
import { api } from './api.js';

export async function showDiagnostics() {
  const area = h('textarea', { class: 'diag-text mono', readonly: true, rows: 16, spellcheck: 'false', 'aria-label': 'Diagnostics' });
  const holder = h('div', { class: 'diag-body' }, h('div', { class: 'center-pad' }, loadingIndicator(40, 'Collecting')));
  let text = '';
  api.get('/api/diagnostics').then(r => {
    text = r.text;                  // an issue report is read by others: the backend writes it in English
    area.value = text;
    holder.replaceChildren(
      h('p', { class: 'muted small' }, icon('shield'), 'User name, home folder, API key, tokens and LAN addresses are removed. Nothing is sent automatically: read it first, then paste it into an issue.'),
      area);
  }).catch(e => holder.replaceChildren(h('p', { class: 'error-text' }, icon('error'), e.message)));
  const copyBtn = { label: 'Copy', value: 'copy', variant: 'filled' };
  // keep the dialog open after copying: the dialog resolves on any button, so loop until it is closed
  for (;;) {
    const v = await dialog({ title: 'Diagnostics', icon: 'bug_report', wide: true, body: holder,
      actions: [{ label: 'Close', value: false }, copyBtn] });
    if (v !== 'copy') return;
    if (!text) { snackbar('Not collected yet', { error: true }); continue; }
    await copyText(text, 'Diagnostics');
    return;
  }
}

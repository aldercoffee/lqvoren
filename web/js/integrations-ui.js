// Plugins for other apps: what a plugin says it will do (used where one is turned on), and a card on the API page for
// each plugin that is on. The switches are on the Plugins page (pages/plugins.js).
// The program knows no plugin by name: everything here is driven by what /api/plugins returns. A plugin may bring its own
// card (plugins/<kind>-<id>/card.js); a client plugin without one gets the default card: status, preview and Sync / Undo.
import { h, mount, icon, button, card, chip, snackbar, dialog, confirmDialog, copyText, iconButton } from './ui.js';
import { api } from './api.js';
import { dateLocale } from './i18n.js';

const STATE = {
  synced: ['Up to date', 'primary', 'check_circle'], needs_sync: ['Needs sync', 'tertiary', 'sync_problem'],
  conflict: ['Conflict', 'error', 'error'], not_installed: ['Not detected', 'neutral', 'help'], info: ['', 'neutral', 'info'],
};
const show = v => (v === null || v === undefined ? '—' : typeof v === 'boolean' ? (v ? 'Yes' : 'No') : typeof v === 'object' ? JSON.stringify(v) : String(v));

export const KIND = { backend: 'Inference engine', client: 'Client', access: 'Remote access', ui: 'Interface', tool: 'Tool' };

// what a plugin says it will do, one line each (shown before it is turned on)
export function permissionLines(p) {
  const pm = p.permissions || {};
  const out = [];
  if (pm.write?.length) out.push(['edit_document', 'Will write these files: ', pm.write]);
  if (pm.run?.length) out.push(['terminal', 'Will run these programs: ', pm.run]);
  if (pm.network?.length) out.push(['public', 'Will visit these sites: ', pm.network]);
  if (pm.listen) out.push(['lan', 'Will listen on a port', []]);
  return out;
}

export const permissionList = lines => h('div', { class: 'plugin-will' }, lines.map(([ic, text, items]) =>
  h('div', { class: 'small' }, icon(ic), h('span', {}, text, items.map(w => h('code', { class: 'mono' }, w + ' '))))));

// An update asks for more than the user agreed to (`added` = needs_consent from the program): show what is new, and
// only on "Allow" turn it on again. Resolves true when it is on.
export async function allowAgain({ id, name }, added) {
  const ok = await dialog({ title: `Allow what "${name}" newly asks for?`, icon: 'shield',
    body: [h('p', {}, 'An update of this plugin asks for more than you agreed to:'), permissionList(permissionLines({ permissions: added })),
      h('p', {}, 'Plugins are ordinary program code; only enable plugins you trust.')],
    actions: [{ label: 'Cancel', value: false }, { label: 'Allow', value: true, variant: 'filled' }] });
  if (!ok) return false;
  try { await api.post(`/api/plugins/${id}/enable`, { enabled: true }); } catch (e) { snackbar(e.message, { error: true }); return false; }
  window.dispatchEvent(new Event('plugins-changed'));
  return true;
}

// ---------------------------------------------------------------- API page
export function pluginCards() {
  const host = h('div', { class: 'plugin-cards' });
  const ui = { h, card, icon, iconButton, copyText, button, chip };
  const modules = new Map();

  host.refresh = async () => {
    let r;
    try { r = await api.get('/api/plugins'); } catch { return; }
    const on = r.plugins.filter(p => p.enabled && (p.kind === 'client' || p.has_card));
    const cards = [];
    for (const p of on) cards.push(await cardFor(p, r.server));
    mount(host, cards.filter(Boolean));
  };

  async function cardFor(p, server) {
    if (p.error || p.needs_update || p.too_new) return card(p.name, { icon: 'extension' }, h('p', { class: 'error-text' }, icon('error'), p.error || 'Update needed'));
    if (p.has_card) {
      try {
        if (!modules.has(p.id)) modules.set(p.id, (await import(`/plugins/${p.id}/card.js`)).default);
        return modules.get(p.id)({ ui, server, info: p, copyKey: async () => copyText((await api.post('/api/key/reveal')).key, 'Key') });
      } catch (e) { return card(p.name, { icon: 'extension' }, h('p', { class: 'error-text' }, 'The plugin card failed: ' + e.message)); }
    }
    return p.kind === 'client' ? defaultCard(p, server) : null;
  }

  async function defaultCard(p, server) {
    const st = p.status || { state: 'info' };
    const [label, tone, ic] = STATE[st.state] || STATE.info;
    const kids = [];
    kids.push(h('p', {}, st.message || ''));
    for (const w of st.warnings || []) kids.push(h('p', { class: 'warn-text' }, icon('warning'), w));
    if (p.detect && !p.detect.installed) kids.push(h('p', { class: 'muted' }, icon('help'), p.detect.reason || 'App not detected'));
    let plan = null;
    if (server && ['needs_sync', 'synced'].includes(st.state)) {
      try { plan = await api.get(`/api/plugins/${p.id}/plan`); } catch (e) { kids.push(h('p', { class: 'error-text' }, e.message)); }
    }
    if (plan && (plan.changes.length || plan.renamed_from)) {
      kids.push(h('table', { class: 'table' }, h('thead', {}, h('tr', {}, ['Item', 'Now', 'After sync'].map(x => h('th', {}, x)))),
        h('tbody', {}, plan.changes.map(c => h('tr', {}, h('td', {}, c.key), h('td', { class: 'mono small' }, show(c.old)), h('td', { class: 'mono small' }, show(c.new)))))));
      if (plan.renamed_from) kids.push(h('p', { class: 'muted small' }, `The entry will be renamed from "${plan.renamed_from}" to "${plan.entry}"`));
    }
    for (const w of (plan?.warnings || []).filter(x => !(st.warnings || []).includes(x))) kids.push(h('p', { class: 'warn-text' }, icon('warning'), w));
    const canSync = plan && (plan.changes.length || plan.renamed_from);
    kids.push(h('div', { class: 'row-actions' },
      button({ label: 'Sync', icon: 'sync', variant: 'filled', disabled: !canSync, onClick: async () => {
        try { const res = await api.post(`/api/plugins/${p.id}/apply`, { plan_id: plan.plan_id }); snackbar(res.message || 'Synced'); }
        catch (e) { snackbar(e.message, { error: true }); }
        host.refresh();
      } }),
      button({ label: 'Undo', icon: 'undo', variant: 'text', onClick: async () => {
        if (!(await confirmDialog(`Undo "${p.name}"?`, 'Deletes only the line this plugin added; other content is untouched. Backed up before writing.', 'Undo', true))) return;
        try { const res = await api.post(`/api/plugins/${p.id}/remove`); snackbar(res.message || 'Undone'); }
        catch (e) { snackbar(e.message, { error: true }); }
        host.refresh();
      } }),
      h('span', { class: 'muted small' }, `Backs up to data\\backups\\${p.id} before writing; only this entry is changed, nothing else.`)));
    if (p.last_auto) kids.push(h('p', { class: `small ${p.last_auto.ok ? 'muted' : 'error-text'}` }, icon('autorenew'),
      `Auto sync (${new Date(p.last_auto.at * 1000).toLocaleString(dateLocale(), { hour12: false })}): ${p.last_auto.message}`));
    return card(p.name, { icon: 'extension', subtitle: p.description, actions: label ? [chip(label, { tone, icon: ic })] : [] }, ...kids);
  }

  host.refresh();
  return host;
}

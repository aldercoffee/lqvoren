// Plugins: one card for each, with its switch and what it says it will do. The page
// knows no plugin by name: everything here comes from /api/plugins. Inference engines are managed in Settings; one
// shows up here only while an update of it waits for the user's OK.
import { h, mount, remount, icon, button, card, chip, snackbar, confirmDialog, switchEl, loadingIndicator } from '../ui.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { go } from '../router.js';
import { permissionLines, permissionList, allowAgain, KIND } from '../integrations-ui.js';

const PLUGINS_URL = 'https://github.com/aldercoffee/lqvoren/releases/latest';   // each plugin is a zip of its own there

export function pluginsPage(root) {
  const have = h('div', {}, h('div', { class: 'center-pad' }, loadingIndicator(40)));
  const dir = h('code', { class: 'mono' }, '…');

  const help = h('details', { class: 'card group-collapse' },
    h('summary', {}, icon('help'), h('b', {}, 'How to install and remove plugins'), icon('expand_more', 'adv-chev')),
    h('div', { class: 'pad' }, h('ul', { class: 'plugin-help' },
      h('li', {}, 'Plugins go in ', dir),
      h('li', {}, h('b', {}, 'Get one: '), "download its zip from lqvoren's releases (or from whoever publishes the plugin), unzip it in there so that its folder with manifest.json inside is there, click \"Rescan\", then turn it on. ",
        h('a', { href: PLUGINS_URL, target: '_blank', rel: 'noopener noreferrer' }, "lqvoren's plugins")),
      h('li', {}, h('b', {}, 'Remove: '), 'turn it off, then click its "Delete". A plugin\'s settings are kept in data\\plugin-data\\<plugin id>.'),
      h('li', {}, 'Only install plugins you trust: a plugin is ordinary program code and lqvoren cannot truly isolate it.'))));

  mount(root, h('div', { class: 'page page-plugins' },
    h('div', { class: 'page-title-row' }, h('h1', { class: 'display' }, 'Plugins'),
      h('div', { class: 'title-actions' },
        button({ label: 'Open the plugins folder', icon: 'folder_open', variant: 'text', onClick: () => api.post('/api/open', { what: 'plugins' }).catch(e => snackbar(e.message, { error: true })) }),
        button({ label: 'Rescan', icon: 'refresh', variant: 'tonal', onClick: rescan }))),
    h('p', { class: 'page-lead' }, 'Connect the service to other apps and add tools. All off by default; you are told what a plugin will do before you turn it on.'),
    h('p', { class: 'muted small' }, icon('info'), 'Inference engines are managed in Settings. ',
      h('button', { type: 'button', class: 'link-btn', onclick: () => go('settings') }, 'Open Settings')),
    have, help));

  async function load() {
    let r;
    try { r = await api.get('/api/plugins'); } catch (e) { mount(have, h('p', { class: 'error-text' }, e.message)); return; }
    const shown = r.plugins.filter(p => p.kind !== 'backend' || p.needs_consent)
      .sort((a, b) => !!b.needs_consent - !!a.needs_consent);       // what waits for the user comes first
    dir.textContent = r.dir;
    delete have._shows;                                  // a switch that failed must go back to what is true
    remount(have, shown, () => shown.length ? h('div', { class: 'settings-grid' }, shown.map(pluginCard))
      : h('p', { class: 'muted' }, 'No plugins installed: see "How to install and remove plugins" below.'));
  }

  function pluginCard(p) {
    const blocked = p.error || (p.needs_update ? 'Update needed: it uses a plugin interface version this lqvoren does not know'
      : p.too_new ? `lqvoren needs an update: it requires core ${p.core}`
      : !p.kernel_ready ? `The interface for ${KIND[p.kind] || p.kind} plugins isn't ready yet, so it can't be enabled` : null);
    const perms = permissionLines(p);
    const waiting = !blocked && p.needs_consent;
    return card(p.name, { icon: 'extension', cls: 'plugin-card', subtitle: p.description,
      actions: [chip(KIND[p.kind] || p.kind, { tone: 'neutral' }),
        blocked ? chip(p.error ? 'Disabled' : 'Unavailable', { tone: 'error', icon: 'block' }) : null] },
    perms.length ? permissionList(perms)
      : h('div', { class: 'plugin-will' }, h('div', { class: 'small muted' }, icon('lock'), h('span', {}, 'Writes no files, runs no programs, uses no network'))),
    waiting ? h('div', { class: 'plugin-new' },
      h('div', { class: 'small warn-text' }, icon('shield'), h('span', {}, 'Off since an update. It now also asks for:')),
      permissionList(permissionLines({ permissions: p.needs_consent })),
      h('div', { class: 'row-actions' },
        button({ label: 'Review and turn on', icon: 'check', variant: 'filled', size: 's', onClick: async () => {
          if (await allowAgain(p, p.needs_consent)) snackbar(`Enabled "${p.name}"`);
          load();
        } }),
        button({ label: 'Keep it off', variant: 'text', size: 's', onClick: () => toggle(p, false) }))) : null,
    blocked ? h('div', { class: 'small error-text' }, blocked) : null,
    p.enabled && p.detect && !p.detect.installed ? h('div', { class: 'small warn-text' }, icon('help'), p.detect.reason || 'App not detected') : null,
    waiting ? null : switchEl({ checked: p.enabled, label: 'Turn on', disabled: !!blocked && !p.enabled, onChange: c => toggle(p, c) }),
    p.writes.length && !waiting ? switchEl({ checked: p.auto_sync, label: 'Auto-sync', description: 'Sync automatically when port, model or context change (only without conflicts)', disabled: !p.enabled,
      onChange: async c => { try { await api.post(`/api/plugins/${p.id}/enable`, { auto_sync: c }); } catch (e) { snackbar(e.message, { error: true }); } load(); } }) : null,
    h('div', { class: 'row-actions plugin-foot' },
      p.enabled && p.kind === 'access' ? button({ label: 'Open remote access page', icon: 'public', variant: 'tonal', size: 's', onClick: () => go('remote') }) : null,
      p.enabled && (p.kind === 'client' || p.has_card) ? button({ label: 'Its card is on the API page', icon: 'api', variant: 'tonal', size: 's', onClick: () => go('api') }) : null,
      p.version ? h('span', { class: 'muted small' }, 'v' + p.version) : null,
      p.source !== 'user' || p.kind === 'backend' ? null   // what came with lqvoren stays; engines are in Settings
        : button({ label: 'Delete', icon: 'delete', variant: 'text', size: 's', disabled: p.enabled, title: p.enabled ? 'Turn it off first' : undefined, onClick: () => drop(p) })));
  }

  async function rescan() {
    try {
      const r = await api.post('/api/plugins/rescan');
      snackbar(r.added.length || r.removed.length ? `Added ${r.added.length}, removed ${r.removed.length}` : 'No change');
    } catch (e) { snackbar(e.message, { error: true }); }
    load();
  }

  async function drop(p) {
    if (!(await confirmDialog(`Delete the "${p.name}" plugin?`, 'Delete its files in the plugins folder. Settings it wrote to other apps are not undone automatically (revoke them on the API page first if needed).', 'Delete', true))) return;
    try { await api.del(`/api/plugins/${p.id}`); snackbar(`Deleted "${p.name}"`); } catch (e) { snackbar(e.message, { error: true }); }
    window.dispatchEvent(new Event('plugins-changed'));
    load();
  }

  async function toggle(p, on) {
    const perms = permissionLines(p);
    if (on && perms.length) {
      const what = perms.map(([, text, items]) => text + items.join('; ')).join('. ');
      const extra = p.writes.length ? `It backs up to data\\backups\\${p.id} before writing, and only changes the entry it added; you can preview, sync, and undo it on the API page at any time.` : '';
      const ok = await confirmDialog(`Enable the "${p.name}" plugin?`, `It declares: ${what}. ${extra}Plugins are ordinary program code; only enable plugins you trust.`, 'Turn on');
      if (!ok) { load(); return; }
    }
    try { await api.post(`/api/plugins/${p.id}/enable`, { enabled: on }); snackbar(on ? `Enabled "${p.name}"` : `Disabled "${p.name}"`); }
    catch (e) { snackbar(e.message, { error: true }); }
    window.dispatchEvent(new Event('plugins-changed'));
    load();
  }

  load();
}

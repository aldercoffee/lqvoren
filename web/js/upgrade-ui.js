// The Basalt tab of the engine card (Settings): new releases on GitHub, install into a new folder, what
// changed, which installed version every profile starts (going back is choosing the old one again), and per version its
// changelog, health check and deletion.
import { h, mount, icon, button, chip, snackbar, confirmDialog, dialog, fmt, loadingIndicator, markdownLite, selectField } from './ui.js';
import { installProgress } from './install-progress.js';
import { api } from './api.js';
import { reloadSettings, store, currentVersion } from './store.js';
import { followJob } from './jobs-ui.js';
import { dateLocale } from './i18n.js';

// `holder` is the tab's panel. `alive()`: is the tab still showing (a slow query must not paint over another engine).
// `onUpdate(bool)`: whether there is a newer release, for the tab's mark. `onCheckEnv(id)`: the health check card.
export function basaltEngine(holder, { description, alive, onUpdate, onCheckEnv }) {
  const body = h('div', { class: 'upg' });
  let pollTimer = 0;

  async function load(refresh = false) {
    clearInterval(pollTimer);
    if (!body.isConnected) mount(holder, h('div', { class: 'center-pad' }, loadingIndicator(40, 'Check GitHub')));
    let r = null, err = null;
    try { r = await api.get('/api/upgrade' + (refresh ? '?refresh=1' : '')); }
    catch (e) { err = e.message; }
    let running = null;
    try { running = (await api.get('/api/engines')).engines.find(x => x.id === 'basalt')?.installed || []; }
    catch { running = []; }
    await reloadSettings().catch(() => {});
    if (!alive()) return;
    const inUse = new Set(running.filter(v => v.running).map(v => v.folder));
    if (r) onUpdate(!!r.update);
    mount(holder, h('p', { class: 'muted small' }, description), body);
    if (!r) {
      mount(body, h('p', { class: 'error-text' }, icon('cloud_off'), ` Couldn't check for updates (${err}). Installed versions can still be managed.`), installedList(null, inUse));
      return;
    }
    const job = (r.jobs || []).find(j => j.state === 'running');
    const u = r.update;
    const newestLabel = store.versions[0]?.label || 'None';
    const head = job ? progressHero(job) : u
      ? h('div', { class: 'upg-hero' },
        h('div', { class: 'upg-hero-text' },
          h('div', { class: 'upg-kicker' }, icon('new_releases'), 'New version'),
          h('div', { class: 'upg-ver' }, `Basalt ${u.tag}`),
          h('div', { class: 'muted small' }, `Up to date: ${newestLabel} · Released ${fmtDate(u.published)} · Windows package ${fmt.size(u.asset.size)}`
            + (u.asset.sha256 ? ' · with SHA-256' : ''))),
        h('div', { class: 'upg-actions' },
          button({ label: 'Download & install', icon: 'download', variant: 'filled', size: 'l', onClick: () => install(u) }),
          button({ label: 'Release page', icon: 'open_in_new', variant: 'text', onClick: () => window.open(u.url, '_blank', 'noopener') })))
      : h('div', { class: 'upg-hero ok' }, icon('verified'), h('div', {}, h('b', {}, `Up to date: ${newestLabel}`),
        h('div', { class: 'muted small' }, `The latest stable release on GitHub is ${r.releases.find(x => !x.prerelease)?.tag || '—'}`)));
    const notes = u ? h('div', { class: 'upg-notes' },
      u.upgrading ? h('div', { class: 'upg-block warn' }, h('h4', {}, icon('rule'), 'Upgrade notes (config changes)'), markdownLite(u.upgrading)) : null,
      u.highlights ? h('details', { class: 'upg-block' }, h('summary', {}, icon('expand_more', 'adv-chev'), 'Highlights'), markdownLite(u.highlights)) : null,
      u.known_issues ? h('details', { class: 'upg-block' }, h('summary', {}, icon('expand_more', 'adv-chev'), 'Known issues'), markdownLite(u.known_issues)) : null,
      button({ label: 'Full changelog', icon: 'article', variant: 'text', onClick: () => dialog({ title: `${u.tag} changelog`, icon: 'article', wide: true,
        body: h('div', { class: 'changelog' }, markdownLite(u.body)) }) })) : null;
    const table = h('table', { class: 'table' }, h('thead', {}, h('tr', {}, ['Version', 'Released', 'Status', ''].map(x => h('th', {}, x)))),
      h('tbody', {}, r.releases.slice(0, 8).map(x => h('tr', {},
        h('td', {}, h('b', {}, x.tag), x.prerelease ? chip('Pre-release', { tone: 'tertiary' }) : null),
        h('td', { class: 'tnum' }, fmtDate(x.published)),
        h('td', {}, x.installed ? chip('Installed', { icon: 'check', tone: 'primary' }) : (x.asset ? h('span', { class: 'muted small' }, fmt.size(x.asset.size)) : h('span', { class: 'muted small' }, 'No Windows package'))),
        h('td', { class: 'upg-row-actions' },
          x.installed ? null : x.asset && !job ? button({ label: 'Install', icon: 'download', variant: 'text', size: 's', onClick: () => install(x) }) : null)))));
    mount(body, head, notes, installedList(r, inUse), h('h4', { class: 'dl-h' }, 'Recent versions'), table,
      h('p', { class: 'muted small' }, `Source: github.com/${r.repo}/releases. Installing downloads the Windows package → extracts it to a new folder → deletes the package → creates a .venv and installs dependencies → checks your profiles; existing versions and profiles are left untouched. If "Version in use" is set to "Latest", the new version is used on the next launch.`));
  }

  function installedList(r, inUse) {
    const chosen = store.settings.basalt_version || '';
    const used = currentVersion();
    const options = [{ value: '', label: `Latest (${store.versions[0]?.label || 'None'})` },
      ...store.versions.map(v => ({ value: v.id, label: v.label }))];
    if (chosen && !used) options.push({ value: chosen, label: `${chosen} (missing)` });
    const items = store.versions.map((v, i) => {
      const rel = r?.releases.find(x => x.folder === v.id && x.installed);
      return h('li', {},
        h('div', { class: 'vl-main' }, h('b', {}, v.label), i === 0 ? chip('Newest', { tone: 'primary' }) : null,
          v.id === used?.id ? chip('Current version', { icon: 'check', tone: 'primary' }) : null,
          inUse.has(v.id) ? chip('Running', { tone: 'primary' }) : null,
          !v.has_venv ? chip('No .venv', { tone: 'error' }) : null, !v.has_engine ? chip('No basalt.exe', { tone: 'error' }) : null),
        h('div', { class: 'muted small mono' }, v.path),
        h('div', { class: 'row-actions' },
          v.changelog ? button({ label: 'Changelog', icon: 'article', variant: 'text', size: 's', onClick: () => changelog(v) }) : null,
          rel ? button({ label: 'Upgrade report', icon: 'fact_check', variant: 'text', size: 's', onClick: () => showReport(rel.tag) }) : null,
          button({ label: 'Check this version', icon: 'health_and_safety', variant: 'text', size: 's', onClick: () => onCheckEnv(v.id) }),
          button({ label: 'Delete', icon: 'delete', variant: 'tonal', size: 's', disabled: inUse.has(v.id),
            title: inUse.has(v.id) ? 'Stop the engine first' : undefined, onClick: () => remove(v) })));
    });
    return h('div', { class: 'eng-installed' }, h('h4', { class: 'dl-h' }, 'Installed versions'),
      store.versions.length || chosen ? selectField({ label: 'Version in use', value: chosen, options, onChange: useVersion }) : null,
      chosen && !used ? h('p', { class: 'error-text' }, icon('error'), ` The version selected in settings, ${chosen}, is missing. Pick another one here.`) : null,
      store.versions.length ? h('p', { class: 'muted small' }, 'Every profile starts with the version chosen here.') : null,
      items.length ? h('ul', { class: 'version-list' }, items) : h('p', { class: 'muted small' }, 'None yet.'),
      h('p', { class: 'muted small' }, icon('info'), ' One basalt-v* folder per version. You can also unpack basalt-vX.Y.Z-windows-x64 into engines\\basalt\\ yourself, then run "Check this version" (builds .venv and installs dependencies).'));
  }

  async function remove(v) {
    if (!(await confirmDialog(`Delete Basalt ${v.label}?`, `This permanently deletes the entire folder ${v.path} (including its .venv) without going to the Recycle Bin. Model packs and profiles are unaffected; you'll have to download and install it again to use it.`, 'Delete', true))) return;
    try {
      const r = await api.del(`/api/versions/${encodeURIComponent(v.id)}`);
      snackbar(`Deleted Basalt ${v.label}` + (r.was_selected ? '; it was the selected version, so you now follow the latest release' : ''));
    } catch (e) { return snackbar(e.message, { error: true }); }
    load();
  }

  // '' follows the newest installed version
  async function useVersion(id) {
    try {
      const r = await api.post('/api/versions/use', { version: id || null });
      await reloadSettings();
      snackbar((id ? `Switched to Basalt ${r.label}` : 'Now following the newest version') + (r.restart_needed ? '; takes effect after you restart the engine' : ''));
    } catch (e) { snackbar(e.message, { error: true }); }
    load();
  }

  async function changelog(v) {
    let r;
    try { r = await api.get(`/api/versions/${encodeURIComponent(v.id)}/changelog`); } catch (e) { return snackbar(e.message, { error: true }); }
    const lines = (r.text || '').split('\n');
    const text = h('div', { class: 'changelog' }, lines.map(l => {
      if (l.startsWith('### ')) return h('h4', {}, l.slice(4));
      if (l.startsWith('## ')) return h('h3', {}, l.slice(3));
      if (l.startsWith('# ')) return h('h3', {}, l.slice(2));
      if (/^\s*[-*] /.test(l)) return h('p', { class: 'cl-li' }, '• ' + l.replace(/^\s*[-*] /, ''));
      return l.trim() ? h('p', {}, l) : null;
    }));
    dialog({ title: `${v.label} changelog`, body: text, wide: true, icon: 'article' });
  }

  // While an install runs, the card shows its progress (also after the dialog was closed) and keeps itself up to date
  function progressHero(job) {
    const panel = installProgress({ compact: true });
    panel.update(job);
    pollTimer = setInterval(async () => {
      if (!body.isConnected) { clearInterval(pollTimer); return; }
      try {
        const j = await api.get(`/api/jobs/${job.id}?log=0`);
        panel.update(j);
        if (j.state !== 'running') { clearInterval(pollTimer); load(); }
      } catch { /* the launcher is restarting or busy: try again next tick */ }
    }, 1000);
    return h('div', { class: 'upg-hero installing' },
      h('div', { class: 'upg-hero-text' },
        h('div', { class: 'upg-kicker' }, icon('downloading'), 'Installing'),
        h('div', { class: 'upg-ver' }, `Basalt ${job.meta?.tag || ''}`), panel.el),
      h('div', { class: 'upg-actions' }, button({ label: 'Details', icon: 'open_in_full', variant: 'tonal', onClick: () => follow(job) })));
  }

  async function install(rel) {
    const ok = await confirmDialog(`Install Basalt ${rel.tag}?`,
      `Download ${rel.asset.name} (${fmt.size(rel.asset.size)}) and verify its SHA-256, extract it to engines\\basalt\\${rel.folder} in the main directory, then create a .venv and install dependencies (needs network access, a few minutes). Existing versions and profiles are left untouched.`, 'Install');
    if (!ok) return;
    snackbar('Starting the install …', { timeout: 2500 });
    let job;
    try { job = await api.post('/api/upgrade/install', { tag: rel.tag }); }
    catch (e) {                                        // said in a dialog: a small notice that fades is too easy to miss
      await dialog({ title: 'Could not start the install', icon: 'error', body: h('p', {}, e.message), actions: [{ label: 'Got it', value: true }] });
      return;
    }
    try {
      load();                                          // the card switches to its progress view at once
      follow(job);
    } catch (e) {
      await dialog({ title: 'The install started, but the progress display has a problem', icon: 'error', actions: [{ label: 'Got it', value: true }],
        body: h('p', {}, `${e.message}. The install is still running in the background; you can close this window and check under Basalt in the "Engine" card.`) });
    }
  }

  async function follow(job) {
    await followJob(job, { title: job.title, panel: installProgress(), dialogIcon: 'system_update_alt', onDone: (j, extra) => {
      // the new version is in the list only after a reload
      if (j.state === 'done') reloadSettings().catch(() => {}).then(() => extra.append(reportView(j.result)));
    } });
    load();
  }

  async function showReport(tag) {
    let r;
    try { r = await api.post('/api/upgrade/report', { tag }); } catch (e) { return snackbar(e.message, { error: true }); }
    dialog({ title: `Checks for upgrading to ${tag}`, icon: 'fact_check', wide: true, body: reportView(r) });
  }

  function reportView(r) {
    const allOk = r.profiles.every(p => p.ok);
    const vid = r.version_id || r.folder || store.versions.find(v => v.label === 'v' + r.tag.replace(/^v/, ''))?.id;
    return h('div', { class: 'upg-report' },
      r.venv_ok === false ? h('p', { class: 'error-text' }, icon('error'), r.venv_message) : r.venv_ok ? h('p', { class: 'ok-text' }, icon('check_circle'), r.venv_message) : null,
      r.format_changed
        ? h('div', { class: 'upg-block bad' }, h('h4', {}, icon('warning'), `Model file format changed: v${r.format_old} → v${r.format_new}`),
          h('p', {}, 'Existing .basalt model packs may need to be converted (tools/migrations) or downloaded again. See docs/basalt-file-changelog.md in the new version.'))
        : h('p', { class: 'ok-text' }, icon('check_circle'), `Model file format unchanged (v${r.format_new ?? '?'}); existing model packs work as-is`),
      h('h4', {}, `Checks for your profiles under ${r.tag} (using the new version's own config parser)`),
      h('ul', { class: 'env-items' }, r.profiles.map(p => h('li', { class: `env-item st-${p.ok ? 'ok' : 'fail'}` },
        h('span', { class: 'env-ic' }, icon(p.ok ? 'check_circle' : 'cancel')),
        h('div', { class: 'env-text' }, h('b', {}, p.name), h('div', { class: 'small' }, p.ok ? (p.note || 'Configuration passes') : p.errors.join('; ')))))),
      ...r.notes.filter(n => n.upgrading).map(n => h('details', { class: 'upg-block', open: r.notes.length === 1 },
        h('summary', {}, icon('expand_more', 'adv-chev'), `${n.tag} upgrade notes`), markdownLite(n.upgrading))),
      vid ? h('div', { class: 'row-actions' },
        currentVersion()?.id === vid ? h('span', {}, icon('check_circle'), ' This version is the one in use')
          : button({ label: allOk ? 'Use this version' : 'Use this version anyway', icon: 'swap_horiz', variant: allOk ? 'filled' : 'tonal',
            onClick: () => useVersion(vid) }),
        h('span', { class: 'muted small' }, 'To switch versions, change "Version in use" under Basalt on the Inference engines card.')) : null);
  }

  return { load, stop: () => clearInterval(pollTimer) };
}

const fmtDate = s => (s ? new Date(s).toLocaleDateString(dateLocale()) : '—');

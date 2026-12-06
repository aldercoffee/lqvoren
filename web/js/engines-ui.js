// Inference engines (Settings): every engine in one card. Basalt (releases, installed versions: upgrade-ui.js) and the
// engines that come from a plugin (llama.cpp ...): look up their releases, pick the build that fits this machine,
// download, remove. A tab is marked when its engine has a newer version than the installed ones.
// Nothing here knows a plugin engine by name: it is all driven by /api/engines and /api/engines/<id>/releases.
import { h, mount, icon, button, card, chip, snackbar, confirmDialog, dialog, fmt, loadingIndicator, iconButton, buttonGroup,
  markdownLite } from './ui.js';
import { installProgress } from './install-progress.js';
import { api } from './api.js';
import { followJob } from './jobs-ui.js';
import { loadBackends } from './service-ui.js';
import { basaltEngine } from './upgrade-ui.js';
import { dateLocale } from './i18n.js';
import { permissionLines, permissionList, allowAgain } from './integrations-ui.js';

const fmtDate = s => (s ? new Date(s).toLocaleDateString(dateLocale()) : '—');

export function enginesCard({ onCheckEnv }) {
  const body = h('div', { class: 'eng' }, h('div', { class: 'center-pad' }, loadingIndicator(40)));
  const root = card('Inference engine', { icon: 'memory', cls: 'span2',
    subtitle: 'Every inference engine is here: turn on or off, download, update and delete. Engines with a newer version are marked',
    actions: [iconButton({ icon: 'refresh', label: 'Check again', onClick: () => { cache = {}; show(current, true); checkUpdates(true); } })] }, body);

  let list = [];               // /api/engines
  let current = 'basalt';
  let cache = {};              // releases by engine id
  let pollTimer = 0;
  const tabs = h('div', { class: 'eng-tabs' });
  const panel = h('div', { class: 'eng-panel' });
  const updates = new Set();   // ids of engines with a newer version than the installed ones
  let tabGroup = null;
  let basalt = null;           // the Basalt tab's controller

  async function init() {
    try { list = (await api.get('/api/engines')).engines; }
    catch (e) { mount(body, h('p', { class: 'error-text' }, e.message)); return; }
    mount(body, tabs, panel);
    renderTabs();
    show(current);
    checkUpdates();
  }

  function renderTabs() {
    tabGroup = buttonGroup({ label: 'Inference engine', value: current,
      options: list.map(e => ({ value: e.id, label: e.name.replace(/\s*OpenAI-compatible service/, ' service'), icon: e.id === 'basalt' ? 'deployed_code' : e.download ? 'memory' : 'hub' })),
      onChange: v => { current = v; show(v); } });
    mount(tabs, tabGroup);
    list.forEach(e => paintMark(e.id));
  }

  // The mark on a tab: added to the existing button, so the group (and its thumb) is not rebuilt when an answer arrives.
  function paintMark(id) {
    const b = tabGroup?.querySelectorAll('.btn-group-item')[list.findIndex(e => e.id === id)];
    if (!b) return;
    const has = updates.has(id);
    if (has === !!b.querySelector('.bgi-update')) return;
    if (has) {
      b.append(h('span', { class: 'bgi-update', title: 'New version' }, icon('arrow_upward'), h('span', { class: 'sr-only' }, 'New version')));
    } else b.querySelector('.bgi-update').remove();
  }
  function setUpdate(id, has) {
    if (has) updates.add(id); else updates.delete(id);
    paintMark(id);
  }

  // Asked once when the card opens: Basalt and every enabled engine that already has something installed (an engine that
  // was never downloaded has nothing to "update"; a plugin that is off is not allowed to go online).
  async function checkUpdates(refresh = false) {
    const q = refresh ? '?refresh=1' : '';
    await Promise.all(list.map(async e => {
      try {
        if (e.own_assistant) { if (current !== e.id) setUpdate(e.id, !!(await api.get('/api/upgrade' + q)).update); return; }
        if (!e.download || !e.enabled || !(e.installed || []).length) { setUpdate(e.id, false); return; }
        if (current === e.id) return;                          // the open tab asks itself
        const r = cache[e.id] = await api.get(`/api/engines/${e.id}/releases${q}`);
        setUpdate(e.id, r.up_to_date === false);
      } catch { /* offline: no mark */ }
    }));
  }

  async function reloadList() {
    try { list = (await api.get('/api/engines')).engines; } catch { /* keep the old list */ }
  }

  async function show(id, refresh = false) {
    clearInterval(pollTimer);
    basalt?.stop();
    basalt = null;
    const e = list.find(x => x.id === id);
    if (!e) return;
    if (e.own_assistant) {
      basalt = basaltEngine(panel, { description: e.description, alive: () => current === e.id,
        onUpdate: has => setUpdate(e.id, has), onCheckEnv });
      mount(panel, h('div', { class: 'center-pad' }, loadingIndicator(40, 'Check GitHub')));
      return basalt.load(refresh);
    }
    if (!e.enabled) return disabledPanel(e);
    if (!e.download) return servicePanel(e);
    mount(panel, h('div', { class: 'center-pad' }, loadingIndicator(40, 'Check GitHub')));
    let r = cache[id];
    if (!r || refresh) {
      try { r = cache[id] = await api.get(`/api/engines/${id}/releases${refresh ? '?refresh=1' : ''}`); }
      catch (err) {
        mount(panel, h('p', { class: 'error-text' }, icon('cloud_off'), err.message), installedList(e, []));
        return;
      }
    } else {
      r = cache[id] = await api.get(`/api/engines/${id}/releases`).catch(() => r);
    }
    if (current !== id) return;
    renderEngine(e, r);
  }

  // ---------------------------------------------------------------- an engine that comes from a plugin
  function disabledPanel(e) {
    if (e.needs_consent) return waitingPanel(e);
    mount(panel,
      h('p', {}, e.description),
      e.network?.length ? h('p', { class: 'muted small' }, icon('public'), ` When enabled, it will access: ${e.network.join(', ')} (version checks, downloads).`) : null,
      h('div', { class: 'row-actions' },
        button({ label: e.download ? `Open ${e.name} and check the version` : `Open ${e.name}`, icon: 'toggle_on', onClick: async () => {
          if (!(await confirmDialog(`Enable ${e.name}?`, `${e.network?.length ? `It declares it will access: ${e.network.join(', ')}.` : ''}${e.download ? `Downloaded files go only in ${e.folder}.` : ''}It is provided by a plugin. Plugins are ordinary program code; only enable plugins you trust.`, 'Open'))) return;
          try { await api.post(`/api/plugins/${e.id}/enable`, { enabled: true }); } catch (err) { return snackbar(err.message, { error: true }); }
          await reloadList();
          loadBackends(true);
          show(e.id, true);
        } }),
        e.homepage ? button({ label: 'Project page', icon: 'open_in_new', variant: 'text', onClick: () => window.open(e.homepage, '_blank', 'noopener') }) : null),
      e.download ? installedList(e, e.installed || []) : null);
  }

  // an update of the engine's plugin asks for more: off until the user agrees
  function waitingPanel(e) {
    mount(panel,
      h('p', {}, e.description),
      h('p', { class: 'warn-text' }, icon('shield'), h('span', {}, 'Off since an update. It now also asks for:')),
      permissionList(permissionLines({ permissions: e.needs_consent })),
      h('div', { class: 'row-actions' },
        button({ label: 'Review and turn on', icon: 'check', onClick: async () => {
          if (!(await allowAgain(e, e.needs_consent))) return;
          await reloadList();
          loadBackends(true);
          show(e.id, true);
        } }),
        offButton(e, 'Keep it off')),
      e.download ? installedList(e, e.installed || []) : null);
  }

  // an engine with nothing to download (a service somewhere else): only on and off
  function servicePanel(e) {
    mount(panel, h('p', {}, e.description),
      h('p', { class: 'muted small' }, icon('check_circle'), e.builtin ? ' Pick it on the engine switch bar of the Run page.' : ' Turned on. Pick it on the engine switch bar of the Run page.'),
      h('div', { class: 'row-actions' }, offButton(e)));
  }

  // the engines that are part of lqvoren are always on: no switch for them
  const offButton = (e, label = 'Turn off') => e.builtin ? null : button({ label, icon: 'toggle_off', variant: 'text', onClick: async () => {
    try { await api.post(`/api/plugins/${e.id}/enable`, { enabled: false }); } catch (err) { return snackbar(err.message, { error: true }); }
    snackbar(`Disabled ${e.name}`);
    window.dispatchEvent(new Event('plugins-changed'));
    setUpdate(e.id, false);
    await reloadList();
    show(e.id);
  } });

  function renderEngine(e, r) {
    const running = (r.jobs || []).find(j => j.state === 'running');
    setUpdate(e.id, r.up_to_date === false && (r.installed || []).length > 0);
    const rels = r.releases || [];
    const newest = rels.find(x => !x.prerelease) || rels[0];
    const note = r.note || '';
    let head;
    if (running) head = progressHero(e, running);
    else if (!newest) head = h('p', { class: 'muted' }, 'No Windows build found on GitHub.');
    else if (newest.installed) head = h('div', { class: 'upg-hero ok' }, icon('verified'), h('div', {}, h('b', {}, `Up to date: ${newest.version}`),
      h('div', { class: 'muted small' }, `Published ${fmtDate(newest.published)}`)));
    else {
      const ids = defaultIds(newest);
      const have = (r.installed || []).length;
      head = h('div', { class: 'upg-hero' },
        h('div', { class: 'upg-hero-text' },
          h('div', { class: 'upg-kicker' }, icon(have ? 'new_releases' : 'download'), have ? 'New version' : 'Not installed yet'),
          h('div', { class: 'upg-ver' }, `${e.name} ${newest.version}`),
          h('div', { class: 'muted small' }, `Published ${fmtDate(newest.published)} · ` + (ids.length ? `Recommended: ${describe(newest, ids)}` : 'Choose a build first'))),
        h('div', { class: 'upg-actions' },
          ids.length ? button({ label: 'Download & install the recommended build', icon: 'download', size: 'l', onClick: () => install(e, newest, ids) }) : null,
          button({ label: 'Choose a build…', icon: 'tune', variant: ids.length ? 'tonal' : 'filled', size: ids.length ? 'm' : 'l', onClick: () => pick(e, newest) }),
          button({ label: 'Release page', icon: 'open_in_new', variant: 'text', onClick: () => window.open(newest.url, '_blank', 'noopener') })));
    }
    const table = h('table', { class: 'table' }, h('thead', {}, h('tr', {}, ['Version', 'Released', 'Status', ''].map(x => h('th', {}, x)))),
      h('tbody', {}, rels.slice(0, 8).map(x => h('tr', {},
        h('td', {}, h('b', {}, x.version), x.prerelease ? chip('Pre-release', { tone: 'tertiary' }) : null),
        h('td', { class: 'tnum' }, fmtDate(x.published)),
        h('td', {}, x.installed ? chip('Installed', { icon: 'check', tone: 'primary' }) : h('span', { class: 'muted small' }, 'Not installed')),
        h('td', { class: 'upg-row-actions' }, !x.installed && !running ? button({ label: 'Install…', icon: 'download', variant: 'text', size: 's', onClick: () => pick(e, x) }) : null)))));
    mount(panel, h('p', { class: 'muted small' }, e.description), head,
      installedList(e, r.installed || []),
      h('h4', { class: 'dl-h' }, 'Recent versions'), table,
      h('p', { class: 'muted small' }, `Source: github.com/${r.repo}/releases. ${note}`),
      h('div', { class: 'row-actions' }, offButton(e)));
  }

  function installedList(e, items) {
    return h('div', { class: 'eng-installed' },
      h('h4', { class: 'dl-h' }, 'Installed versions'),
      items.length ? h('ul', { class: 'version-list' }, items.map(v => h('li', {},
        h('div', { class: 'vl-main' }, h('b', {}, v.version), ...(v.components || []).map(c => chip(c.label || c.component, { tone: 'neutral' })), h('span', { class: 'muted small' }, fmt.size(v.size))),
        h('div', { class: 'muted small mono' }, v.path),
        h('div', { class: 'row-actions' }, button({ label: 'Delete', icon: 'delete', variant: 'tonal', size: 's', onClick: () => remove(e, v) })))))
        : h('p', { class: 'muted small' }, 'None yet.'),
      h('p', { class: 'muted small' }, icon('info'), ` Installed files are in ${e.folder || "lqvoren's engines folder"}. ` + (e.launch ? 'After installing, pick it on the engine switch bar of the Run page.' : 'This engine can only be downloaded and updated right now; lqvoren cannot start it yet.')));
  }

  async function remove(e, v) {
    if (!(await confirmDialog(`Delete ${e.name} ${v.version}?`, `This permanently deletes the folder ${v.path} (${fmt.size(v.size)}); it does not go to the Recycle Bin. You have to download it again to use it.`, 'Delete', true))) return;
    try { await api.del(`/api/engines/${e.id}/${encodeURIComponent(v.folder)}`); snackbar(`Deleted ${e.name} ${v.version}`); }
    catch (err) { return snackbar(err.message, { error: true }); }
    await reloadList();
    if (!(list.find(x => x.id === e.id)?.installed || []).length) setUpdate(e.id, false);
    show(e.id);
  }

  // ---------------------------------------------------------------- choosing what to install
  function defaultIds(rel) {
    const ids = [];
    for (const g of rel.groups || []) {
      const opts = rel.assets.filter(a => a.group === g.id && !a.hidden);
      const rec = opts.find(a => a.id === g.default) || opts.find(a => a.recommended);
      if (g.required && rec) ids.push(rec.id);
    }
    return ids;
  }

  function closure(rel, ids) {
    const by = Object.fromEntries(rel.assets.map(a => [a.id, a]));
    const all = [];
    for (const i of ids) for (const n of [...(by[i]?.requires || []), i]) if (by[n] && !all.includes(n)) all.push(n);
    return all.map(i => by[i]);
  }
  const totalSize = (rel, ids) => closure(rel, ids).reduce((s, a) => s + (a.size || 0), 0);
  const describe = (rel, ids) => closure(rel, ids).filter(a => !a.hidden).map(a => a.label).join(' + ');

  async function pick(e, rel) {
    const groups = (rel.groups || []).filter(g => rel.assets.some(a => a.group === g.id && !a.hidden));
    const sel = {};
    const defaults = defaultIds(rel);
    for (const g of groups) {
      const opts = rel.assets.filter(a => a.group === g.id && !a.hidden);
      sel[g.id] = defaults.find(i => opts.some(a => a.id === i)) || (g.required ? opts[0]?.id : '');
    }
    const total = h('div', { class: 'eng-total tnum' });
    const refresh = () => {
      const ids = Object.values(sel).filter(Boolean);
      total.textContent = ids.length ? `${describe(rel, ids)} · Download about ${fmt.size(totalSize(rel, ids))}` : 'Nothing chosen';
    };
    const radios = groups.map(g => {
      const opts = rel.assets.filter(a => a.group === g.id && !a.hidden);
      const name = `eng-${rel.tag}-${g.id}`;
      const row = (value, label, note, extra) => {
        const input = h('input', { type: 'radio', name, value, checked: sel[g.id] === value });
        input.addEventListener('change', () => { sel[g.id] = value; refresh(); });
        return h('label', { class: 'eng-opt' }, input, h('span', { class: 'eng-opt-text' }, h('b', {}, label), extra ? chip(extra, { tone: 'primary' }) : null,
          note ? h('span', { class: 'muted small' }, note) : null));
      };
      return h('fieldset', { class: 'eng-group' },
        h('legend', {}, g.label, g.required ? '' : '(optional)'), g.note ? h('div', { class: 'muted small' }, g.note) : null,
        ...(g.required ? [] : [row('', 'Skip', '')]),
        ...opts.map(a => row(a.id, a.label, [a.note, fmt.size(a.size)].filter(Boolean).join(' · '), a.recommended ? 'Recommended' : null)));
    });
    refresh();
    const ok = await dialog({ title: `Install ${e.name} ${rel.version}`, icon: 'download', wide: true,
      body: h('div', { class: 'eng-choose' }, ...radios, total, rel.notes ? h('details', { class: 'upg-block' }, h('summary', {}, icon('expand_more', 'adv-chev'), 'Release notes'), markdownLite(rel.notes)) : null),
      actions: [{ label: 'Cancel', value: false }, { label: 'Download & install', value: true, variant: 'filled' }] });
    if (!ok) return;
    const ids = Object.values(sel).filter(Boolean);
    if (!ids.length) return snackbar('Choose what to install first', { error: true });
    install(e, rel, ids, true);
  }

  async function install(e, rel, ids, confirmed = false) {
    const size = totalSize(rel, ids);
    if (!confirmed && !(await confirmDialog(`Install ${e.name} ${rel.version}?`,
      `Download ${describe(rel, ids)} (about ${fmt.size(size)}) and verify the SHA-256, then extract to ${e.folder}\\${rel.version}. Existing versions are not changed.`, 'Install'))) return;
    let job;
    try { job = await api.post(`/api/engines/${e.id}/install`, { tag: rel.tag, assets: ids }); }
    catch (err) { await dialog({ title: 'Could not start the install', icon: 'error', body: h('p', {}, err.message), actions: [{ label: 'Got it', value: true }] }); return; }
    show(e.id);
    follow(e, job);
  }

  async function follow(e, job) {
    await followJob(job, { title: job.title, panel: installProgress(), dialogIcon: 'download' });
    await reloadList();
    show(e.id);
  }

  function progressHero(e, job) {
    const p = installProgress({ compact: true });
    p.update(job);
    pollTimer = setInterval(async () => {
      try {
        const j = await api.get(`/api/jobs/${job.id}?log=0`);
        p.update(j);
        if (j.state !== 'running') { clearInterval(pollTimer); await reloadList(); show(e.id); }
      } catch { /* busy or restarting: next tick */ }
    }, 1000);
    return h('div', { class: 'upg-hero installing' },
      h('div', { class: 'upg-hero-text' }, h('div', { class: 'upg-kicker' }, icon('downloading'), 'Installing'),
        h('div', { class: 'upg-ver' }, `${e.name} ${job.meta?.version || job.meta?.tag || ''}`), p.el),
      h('div', { class: 'upg-actions' }, button({ label: 'Details', icon: 'open_in_full', variant: 'tonal', onClick: () => follow(e, job) })));
  }

  init();
  return root;
}

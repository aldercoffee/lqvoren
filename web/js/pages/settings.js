// Settings: appearance, folders, updates, the inference engines and their versions, the environment check and saved
// probe / bench runs. Remote access and plugins have pages of their own; card readings are on Monitor.
import { h, mount, remount, icon, button, card, snackbar, buttonGroup, switchEl, loadingIndicator, fmt,
  confirmDialog, slideMarker } from '../ui.js';
import { api } from '../api.js';
import { showDiagnostics } from '../diagnostics-ui.js';
import { store, on, reloadSettings, activeProfile } from '../store.js';
import { applyTheme } from '../theme.js';
import { followJob } from '../jobs-ui.js';
import { enginesCard } from '../engines-ui.js';
import { selfUpdateCard, restartProgram } from '../self-update-ui.js';
import { preference, setPreference } from '../i18n.js';
import { modelDirsEditor } from '../model-dirs-ui.js';
import { go, current } from '../router.js';

const SEEDS = ['#5B5BD6', '#3E63DD', '#0D74CE', '#12A594', '#30A46C', '#E5484D', '#D6409F', '#8E4EC6', '#F76B15', '#6E6E7A'];

export function settingsPage(root) {
  const env = h('div', { class: 'env-list' }, loadingIndicator(40));
  const whichHost = h('div', { class: 'env-which-host' });       // the engine buttons: built once, kept across reloads
  const runsEl = h('div', {});
  const look = h('div', {});
  const envCard = card('Environment check', { icon: 'health_and_safety', cls: 'span2',
    actions: [button({ label: 'Check again', icon: 'refresh', variant: 'tonal', onClick: () => loadEnv() })] }, whichHost, env);
  const folders = h('div', {});
  mount(root, h('div', { class: 'page page-settings' },
    h('div', { class: 'page-title-row' }, h('h1', { class: 'display' }, 'Settings'),
      h('div', { class: 'title-actions' },
        button({ label: 'Restart lqvoren', icon: 'restart_alt', variant: 'tonal', onClick: () => restartProgram() }),
        button({ label: 'About lqvoren', icon: 'info', variant: 'text', onClick: () => go('about') }))),
    h('div', { class: 'settings-grid' },
      card('Appearance', { icon: 'palette' }, look),
      card('Folders & startup', { icon: 'folder' }, folders),
      selfUpdateCard(),
      enginesCard({ onCheckEnv: vid => { loadEnv(vid, 'basalt'); envCard.scrollIntoView({ behavior: 'smooth', block: 'start' }); } }),
      envCard,
      card('Tuning & test records', { icon: 'history', cls: 'span2' }, runsEl))));

  // Built once: saving a choice only changes what is marked as chosen. Building the card again cut the sliding block's
  // travel short and replayed the check marks of the other groups.
  function renderLook() {
    const chosen = c => c.toUpperCase() === store.settings.seed_color.toUpperCase();
    const save = async ch => {
      try { store.settings = await api.put('/api/settings', ch); applyTheme({ seed: store.settings.seed_color, variant: store.settings.scheme_variant, theme: store.settings.theme }); }
      catch (e) { snackbar(e.message, { error: true }); }
      show();                                                   // after a failure: back to what is saved
    };
    const theme = buttonGroup({ options: [{ value: 'system', label: 'Follow system', icon: 'brightness_auto' }, { value: 'light', label: 'Light', icon: 'light_mode' }, { value: 'dark', label: 'Dark', icon: 'dark_mode' }],
      value: store.settings.theme, label: 'Light / dark', onChange: v => save({ theme: v }) });
    const language = buttonGroup({ options: [{ value: 'auto', label: 'Auto' }, { value: 'zh', label: '中文' }, { value: 'en', label: 'English' }],
      value: preference(), label: 'Language', onChange: v => { if (v !== preference()) setPreference(v).catch(e => snackbar(e.message, { error: true })); } });
    const variant = buttonGroup({ options: [{ value: 'expressive', label: 'Expressive' }, { value: 'vibrant', label: 'Vibrant' }], value: store.settings.scheme_variant, label: 'Color scheme', onChange: v => save({ scheme_variant: v }) });
    const color = h('input', { type: 'color', class: 'color-input', value: store.settings.seed_color, 'aria-label': 'Custom seed color' });
    color.addEventListener('change', () => save({ seed_color: color.value }));
    const swatches = SEEDS.map(c => [c, h('button', { class: 'swatch', type: 'button', role: 'radio', 'aria-label': c, style: { '--c': c }, onclick: () => save({ seed_color: c }) })]);
    const swatchBox = h('div', { class: 'swatches', role: 'radiogroup', 'aria-label': 'Seed color' }, swatches.map(([, el]) => el), color);
    const row = (caption, control) => h('div', { class: 'field-row' }, h('span', { class: 'field-cap' }, caption), control);
    let marker = null;
    function show() {
      const s = store.settings;
      theme.setValue(s.theme);
      variant.setValue(s.scheme_variant);
      color.value = s.seed_color;
      for (const [c, el] of swatches) {
        el.classList.toggle('selected', chosen(c));
        el.setAttribute('aria-checked', String(chosen(c)));
        remount(el, chosen(c), () => chosen(c) && icon('check'));
      }
      marker?.place();
    }
    show();
    mount(look, row('Light / dark', theme), row('Language / 语言', language), row('Color scheme', variant), row('Seed color', swatchBox));
    marker = slideMarker({ host: swatchBox, key: 'swatches', target: () => swatchBox.querySelector('.swatch.selected'), cls: 'swatch-mark' });
  }

  function renderFolders() {
    const s = store.settings;
    mount(folders, modelDirsEditor(),
      switchEl({ checked: !!s.direct_mode, label: 'Direct mode (no gateway)', description: 'Default: the gateway holds the external port, the engine stays on an internal random port, so it has key management, per-client statistics and request records. Opening it lets the engine hold the external port directly, about the same speed, but none of these are available there (remote access still goes through the gateway). Effective on the next start',
        onChange: async c => { store.settings = await api.put('/api/settings', { direct_mode: c }); } }),
      switchEl({ checked: s.auto_port, label: 'Find a free port automatically', description: 'When the profile port is taken, this start automatically picks a free one (a notice is shown)',
        onChange: async c => { store.settings = await api.put('/api/settings', { auto_port: c }); } }),
      h('dl', { class: 'facts' },
        h('dt', {}, 'Home folder'), h('dd', { class: 'mono small' }, store.launcher?.home || ''),
        h('dt', {}, 'lqvoren data'), h('dd', { class: 'mono small' }, store.launcher?.data || ''),
        h('dt', {}, 'lqvoren web port'), h('dd', { class: 'mono small' }, String(s.launcher_port))),
      h('div', { class: 'row-actions' },
        button({ label: 'Open the lqvoren data folder', icon: 'folder_open', variant: 'text', onClick: () => api.post('/api/open', { what: 'data' }) }),
        button({ label: 'Open the home folder', icon: 'folder_open', variant: 'text', onClick: () => api.post('/api/open', { what: 'home' }) }),
        button({ label: 'Copy diagnostics', icon: 'bug_report', variant: 'tonal', onClick: () => showDiagnostics() })),
      h('details', { class: 'dl-token-box' }, h('summary', {}, icon('bug_report'), 'Debug'),
        h('p', { class: 'muted small' }, "Not needed day to day: Monitor, Requests and Statistics are all in lqvoren. Only use this when troubleshooting and comparing against lqvoren's display."),
        button({ label: 'Open the original Basalt page', icon: 'open_in_new', variant: 'text', onClick: () => {
          // the engine's own port: behind the gateway the public port forwards /v1 only, not the engine's page
          const port = store.status?.info?.engine_port || store.status?.info?.port || store.status?.external?.port;
          if (!port) return snackbar('The engine is not running', { error: true });
          window.open(`http://127.0.0.1:${port}/`, '_blank', 'noopener');
        } })));
  }

  // What is checked: one engine at a time. By default the engine the active profile uses, so switching engines on the Run
  // page switches the check; the buttons above the list look at another one.
  let envVersion = null, envBackend = null, envShown = null, envSeq = 0;
  async function loadEnv(vid, backend) {
    const seq = ++envSeq;                     // clicked again before the answer came: only the newest one is shown
    if (vid) envVersion = vid;
    if (backend !== undefined) envBackend = backend;
    // a check already shown stays (dimmed) until the new one is there: no collapse to a spinner and back
    if (env.querySelector('.env-items')) { env.classList.add('env-loading'); env.setAttribute('aria-busy', 'true'); }
    else mount(env, h('div', { class: 'center-pad' }, loadingIndicator(40, 'Checking')));
    let r;
    const qs = new URLSearchParams();
    if (envVersion) qs.set('version', envVersion);
    if (envBackend) qs.set('backend', envBackend);
    try { r = await api.get('/api/env' + (qs.toString() ? '?' + qs : '')); }
    catch (e) { if (seq === envSeq) mount(env, h('p', { class: 'error-text' }, e.message)); return; }
    finally { if (seq === envSeq) { env.classList.remove('env-loading'); env.removeAttribute('aria-busy'); } }
    if (seq !== envSeq) return;
    envShown = r.backend?.id;
    renderWhich(r);
    const ICON = { ok: 'check_circle', warn: 'warning', fail: 'cancel', info: 'info' };
    const LABEL = { ok: 'Normal', warn: 'Notice', fail: 'Problem', info: 'Hint' };
    const blocking = r.items.filter(it => it.status === 'fail');
    // the engine can't start: say so first, with one button that does every step in order
    const repair = r.repair?.length ? h('div', { class: 'env-repair', role: 'alert' },
      icon('build_circle'),
      h('div', { class: 'env-text' },
        h('b', {}, `${r.version?.label || 'The engine'} can't start until its environment is repaired`),
        // one text node per step: each is translated on its own
        h('ol', { class: 'env-steps small' }, r.repair.map(x => h('li', {}, x.label)))),
      button({ label: 'Repair', icon: 'build', variant: 'filled', onClick: () => fix('repair', r.version?.id) })) : null;
    mount(env, repair, r.version ? h('p', { class: 'muted small' }, `Version checked: ${r.version.label}`) : null,
      h('ul', { class: 'env-items' }, r.items.map(it => h('li', { class: `env-item st-${it.status}` },
        h('span', { class: 'env-ic', title: LABEL[it.status] }, icon(ICON[it.status] || 'info'), h('span', { class: 'sr-only' }, LABEL[it.status])),
        h('div', { class: 'env-text' }, h('b', {}, it.label), h('div', { class: 'small' }, it.detail), it.hint ? h('div', { class: 'muted small' }, it.hint) : null),
        it.fix && !(repair && it.fix === 'repair') ? button({ label: it.fix_label, icon: 'build', variant: 'tonal', onClick: () => fix(it.fix, r.version?.id, it.backend) }) : null))));
    return { blocking, repair: !!repair };
  }

  // Which engine is checked. The group is built once and only told the new choice, so its block slides once instead of
  // vanishing with the old list and reappearing; it is built again only when the engines themselves change.
  let whichKey = null, whichGroup = null;
  function renderWhich(r) {
    const key = (r.engines || []).map(e => e.id + ':' + e.name).join('|');
    if (key !== whichKey) {
      whichKey = key;
      whichGroup = r.engines?.length > 1 ? buttonGroup({ options: r.engines.map(e => ({ value: e.id, label: e.name })), value: r.backend.id,
        label: 'Engine checked', onChange: v => loadEnv(null, v) }) : null;
      mount(whichHost, whichGroup ? h('div', { class: 'field-row env-which' }, h('span', { class: 'field-cap' }, 'Engine checked'), whichGroup) : null);
    } else whichGroup?.setValue(r.backend.id);
  }

  async function fix(id, vid, backend) {
    if (id === 'venv-rebuild' && !(await confirmDialog('Rebuild .venv?', 'The old .venv is renamed and kept (.venv.old-date), then a new environment is created and the requirements.txt dependencies installed. Needs to download dependencies, a few minutes.', 'Rebuild'))) return;
    if (id === 'repair' && !(await confirmDialog('Repair the environment?', 'lqvoren installs what this engine needs: if no new enough Python is on this computer, Python for this user (with winget); then a new .venv (the old one is renamed and kept) and the packages from requirements.txt. Needs to download, a few minutes.', 'Repair'))) return;
    try {
      const job = await api.post('/api/env/fix', { fix: id, version: vid, backend });
      await followJob(job, { title: job.title });
      await reloadSettings();
      const after = await loadEnv();
      if (id === 'repair' && after && !after.blocking.length) snackbar('Repaired: the engine can start now', { action: 'Go to Run', onAction: () => go('run') });
    } catch (e) { snackbar(e.message, { error: true }); }
  }

  async function loadRuns() {
    const r = await api.get('/api/runs');
    if (!r.runs.length) { mount(runsEl, h('p', { class: 'muted' }, 'No records yet. Run auto-tuning or a benchmark on the Profiles page.')); return; }
    mount(runsEl, h('table', { class: 'table' }, h('thead', {}, h('tr', {}, ['Time', 'Type', 'Profile', 'Parameters', 'Result'].map(x => h('th', {}, x)))),
      h('tbody', {}, r.runs.map(run => h('tr', {},
        h('td', { class: 'tnum' }, fmt.time(run.at)), h('td', {}, run.kind === 'probe' ? 'Auto-tune' : 'Benchmark'),
        h('td', {}, run.meta?.profile || ''), h('td', { class: 'mono small' }, (run.meta?.args || []).join(' ')),
        h('td', { class: 'small' }, run.kind === 'probe'
          ? (Object.entries(run.result?.suggestions || {}).map(([k, v]) => `--${k} ${v}`).join(', ') || 'No suggestions')
          : (Object.entries(run.result?.rates || {}).map(([k, v]) => `${k} ${v} tok/s`).join(', ') || `Exit code ${run.result?.exit_code}`)))))));
  }

  renderLook(); renderFolders(); loadRuns();
  // arrived here from a start that the environment stopped: show that check, in view
  const want = current().params;
  if ('env' in want || want.engine) {
    loadEnv(want.env || null, want.engine || null).then(() => {
      envCard.classList.add('card-attention');
      envCard.scrollIntoView({ behavior: 'smooth', block: 'start' });
      // the cards above still fill in (engine versions, release notes) and would push it out of view: follow it until
      // the page settles, or the person scrolls on their own
      const grid = envCard.parentElement;
      const ro = new ResizeObserver(() => envCard.scrollIntoView({ block: 'start' }));
      const stop = () => { ro.disconnect(); for (const ev of ['wheel', 'touchstart', 'keydown']) removeEventListener(ev, stop); };
      for (const ev of ['wheel', 'touchstart', 'keydown']) addEventListener(ev, stop, { passive: true });
      ro.observe(grid);
      setTimeout(stop, 4000);
      (envCard.querySelector('.env-repair .btn') || envCard.querySelector('.env-item.st-fail .btn'))?.focus({ preventScroll: true });
    });
  } else loadEnv();
  const off = on('settings', () => { renderFolders(); });
  // another profile (or engine) became active while this page is open: check that one, unless one was picked here
  const activeBackend = () => activeProfile()?.backend || 'basalt';
  const offProfiles = on('profiles', () => { if (!envBackend && envShown && activeBackend() !== envShown) loadEnv(); });
  return () => { off(); offProfiles(); };
}

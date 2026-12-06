// App shell: navigation (rail on wide windows, bottom bar on narrow ones), routing and the connection banner.
import { h, mount, icon, snackbar, menu, dialog, textField, fmt, slideMarker } from './ui.js';
import { api } from './api.js';
import { store, loadAll, startStatusStream, startLiveStream, on } from './store.js';
import { applyTheme, applyMotion } from './theme.js';
import { injectLoaderKeyframes } from './shapes.js';
import { current, onRoute, go } from './router.js';
import { initPressEffects } from './fx.js';
import { t } from './strings.js';
import { initI18n } from './i18n.js';
import { runPage } from './pages/run.js';
import { monitorPage } from './pages/monitor.js';
import { requestsPage } from './pages/requests.js';
import { statsPage } from './pages/stats.js';
import { modelsPage } from './pages/models.js';
import { profilesPage } from './pages/profiles.js';
import { apiPage } from './pages/apiinfo.js';
import { logsPage } from './pages/logs.js';
import { settingsPage } from './pages/settings.js';
import { connectPage } from './pages/connect.js';
import { pluginsPage } from './pages/plugins.js';
import { aboutPage } from './pages/about.js';
import { mark } from './brand.js';

// An error nobody caught must still be seen: say it out loud instead of leaving a click that silently does nothing
const showError = e => {
  const msg = (e && e.message) || String(e || '');
  if (!msg || /ResizeObserver/.test(msg)) return;
  console.error(e);
  snackbar(`Page error: ${msg}`, { error: true, timeout: 12000 });
};
// a request has waited 10 s: if the backend still answers a tiny request it is just a slow one (GitHub, a download), else say why
let slowShown = 0;
api.onSlow = async () => {
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), 3000);
  try { await fetch('/api/settings', { signal: ac.signal, headers: { 'X-Launcher': '1' } }); return; }
  catch { /* no answer */ } finally { clearTimeout(timer); }
  if (Date.now() - slowShown < 20000) return;
  slowShown = Date.now();
  snackbar('lqvoren is not responding. If its window is still open, the browser has probably opened too many lqvoren tabs (a browser allows at most 6 simultaneous connections to one address): close the extra tabs and try again; if the window is closed, restart lqvoren.',
    { error: true, timeout: 20000 });
};
addEventListener('unhandledrejection', ev => showError(ev.reason));
addEventListener('error', ev => showError(ev.error || ev.message));

const PAGES = [
  { id: 'run', icon: 'play_circle', render: runPage },
  { id: 'monitor', icon: 'monitor_heart', render: monitorPage },
  { id: 'requests', icon: 'forum', render: requestsPage },
  { id: 'stats', icon: 'insights', render: statsPage },
  { id: 'models', icon: 'deployed_code', render: modelsPage },
  { id: 'profiles', icon: 'tune', render: profilesPage },
  { id: 'api', icon: 'api', render: apiPage },
  { id: 'remote', icon: 'public', render: connectPage },
  { id: 'plugins', icon: 'extension', render: pluginsPage },
  { id: 'logs', icon: 'terminal', render: logsPage },
  { id: 'settings', icon: 'settings', render: settingsPage },
];

// not in the rail: the mark at its top leads there (and a button on the settings page)
const ABOUT = { id: 'about', icon: 'info', render: aboutPage };

const main = h('main', { id: 'main', class: 'main', tabindex: '-1' });
// the mark is built once; its core lights up once the model is loaded and breathes while busy
const brandMark = mark();
const brandGlow = h('span', { class: 'lv-ring', 'aria-hidden': 'true' });
const brandLink = h('a', { class: 'nav-brand', href: '#about', title: `About ${t.app.title}`, 'aria-label': `About ${t.app.title}` }, brandGlow, brandMark);
brandGlow.addEventListener('animationend', () => brandLink.classList.remove('lv-ignite-once'));
const nav = h('nav', { class: 'nav', 'aria-label': 'Main navigation' });
const offline = h('div', { class: 'offline-banner', role: 'alert', hidden: true }, icon('cloud_off'), 'Lost the connection to the lqvoren backend, reconnecting…');
let dispose = null, active = null;
const navLinks = new Map();
let moreBtn = null, navMarker = null, navBuilt = false, wasLit = false;
let pluginsWaiting = false;             // an updated plugin is off until the user agrees to what it newly asks for

async function checkPlugins() {
  try { pluginsWaiting = (await api.get('/api/plugins')).plugins.some(p => p.needs_consent); } catch { return; }
  renderNav();
}

function buildNav() {
  if (navBuilt) return;
  navBuilt = true;
  const items = PAGES.map(p => {
    const ic = icon(p.icon);
    const ind = h('span', { class: 'nav-ind' }, ic);
    const badge = p.id === 'run' || p.id === 'plugins' ? h('span', { class: 'nav-badge', hidden: true }) : null;
    if (badge) ind.append(badge);
    const el = h('a', { class: 'nav-item', href: '#' + p.id }, ind, h('span', { class: 'nav-label' }, t.nav[p.id]));
    navLinks.set(p.id, { el, ind, ic, badge });
    return el;
  });
  moreBtn = h('button', { class: 'nav-item nav-more', type: 'button', 'aria-haspopup': 'menu',
    onclick: e => menu(e.currentTarget, PAGES.slice(4).map(p => ({ label: t.nav[p.id], icon: p.icon,
      hint: p.id === 'plugins' && pluginsWaiting ? 'Needs your OK' : undefined, onClick: () => go(p.id) }))) },
  h('span', { class: 'nav-ind' }, icon('more_horiz')), h('span', { class: 'nav-label' }, 'More'));
  mount(nav, brandLink, ...items, moreBtn);
  navMarker = slideMarker({ host: nav, key: 'nav', cls: 'nav-mark', target: () => {
    for (const it of nav.querySelectorAll('.nav-item.active')) if (it.offsetWidth) return it.querySelector('.nav-ind');
    return null;
  } });
}

function popNavIcon(id) {
  const entry = navLinks.get(id);
  if (!entry) return;
  entry.ic.classList.remove('nav-pop');
  void entry.ic.offsetWidth;
  entry.ic.classList.add('nav-pop');
  entry.ic.addEventListener('animationend', () => entry.ic.classList.remove('nav-pop'), { once: true });
}

function renderNav({ pop = false } = {}) {
  buildNav();
  const st = store.status?.state || 'stopped';
  // Only light up the logo after the model finishes loading (running / busy), never during starting / loading
  const lit = ['running', 'busy'].includes(st);
  const loading = ['starting', 'loading'].includes(st);
  const busy = st === 'busy';
  const err = st === 'error';

  brandMark.classList.toggle('lv-lit', lit);
  brandMark.classList.toggle('lv-loading', loading);
  brandMark.classList.toggle('lv-busy', busy);
  brandLink.classList.toggle('lv-lit', lit);
  brandLink.classList.toggle('lv-loading', loading);
  brandLink.classList.toggle('lv-busy', busy);
  brandLink.classList.toggle('lv-error', err);
  if (lit && !wasLit) {
    brandLink.classList.remove('lv-ignite-once');
    void brandLink.offsetWidth;
    brandLink.classList.add('lv-ignite-once');
  } else if (!lit) {
    brandLink.classList.remove('lv-ignite-once');
  }
  wasLit = lit;

  for (const p of PAGES) {
    const { el, ic, badge } = navLinks.get(p.id);
    const isAct = active === p.id;
    el.classList.toggle('active', isAct);
    if (isAct) el.setAttribute('aria-current', 'page');
    else el.removeAttribute('aria-current');
    ic.classList.toggle('fill', isAct);
    if (badge && p.id === 'plugins') {
      badge.hidden = !pluginsWaiting;
      badge.className = 'nav-badge st-loading';
      badge.title = pluginsWaiting ? 'Needs your OK' : '';
    } else if (badge) {
      badge.hidden = st === 'stopped';
      badge.className = st === 'stopped' ? 'nav-badge' : `nav-badge st-${st}`;
      badge.title = t.state[st] || '';
    }
  }
  if (moreBtn) moreBtn.classList.toggle('active', PAGES.slice(4).some(p => p.id === active));
  navMarker?.place();
  if (pop && active) popNavIcon(active);
}

async function show(route) {
  const page = route.page === ABOUT.id ? ABOUT : PAGES.find(p => p.id === route.page) || PAGES[0];
  if (dispose?.canLeave && active !== page.id && !(await dispose.canLeave())) {
    history.replaceState(null, '', '#' + active);
    return;
  }
  const changed = active !== null && active !== page.id;
  if (dispose) dispose();
  active = page.id;
  renderNav({ pop: changed });
  main.classList.remove('page-enter');
  void main.offsetWidth;
  main.classList.add('page-enter');
  dispose = page.render(main) || null;
  document.title = `${t.nav[page.id]} · ${t.app.title}`;
  main.focus({ preventScroll: true });
  window.scrollTo(0, 0);
}

// First run: models are big (about 20 GB each), so the person chooses the folder instead of living with a default
async function firstRunModelsDir() {
  let text = store.settings.models_dirs[0];
  for (;;) {
    const field = textField({ label: 'Models folder', value: text, mono: true });
    const info = h('div', { class: 'small muted', 'aria-live': 'polite' });
    let seq = 0, timer = 0;
    const check = async () => {
      const my = ++seq;
      let r;
      try { r = await api.get('/api/setup/models-dir?path=' + encodeURIComponent(field.input.value)); } catch { return; }
      if (my !== seq) return;
      mount(info, r.ok ? [icon('check_circle'), ` ${r.path} · ${r.exists ? 'Folder exists' : 'This folder will be created'}`,
        r.free != null ? ` · ${fmt.size(r.free)} free on this drive` : '', r.packs ? ` · ${r.packs} model packs inside` : '']
        : [icon('error'), ' ' + r.message]);
      info.className = 'small ' + (r.ok ? 'muted' : 'error-text');
    };
    field.input.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(check, 300); });
    check();                                           // the default path is judged as soon as the dialog opens
    await dialog({ title: 'Where do the models go?', icon: 'folder', wide: true, body: h('div', { class: 'first-run' },
      h('p', {}, 'Downloaded .basalt model packs go in one folder, and so do the ones you already have. A model is about 20 GB: pick a disk with enough room.'),
      field, info, h('p', { class: 'muted small' }, 'You can change this later in Settings, and use several folders.')),
      actions: [{ label: 'Use this folder', value: true, variant: 'filled' }] });
    text = field.input.value;
    try {
      const r = await api.post('/api/setup/models-dir', { path: text });
      store.settings = r.settings;
      text = r.check.path;
      snackbar('Models folder: ' + r.check.path);
      const { reloadModels } = await import('./store.js');
      reloadModels(true);
      return;
    } catch (e) { snackbar(e.message, { error: true }); }
  }
}

async function boot() {
  await initI18n();
  applyMotion();
  injectLoaderKeyframes();
  applyTheme();
  document.body.append(h('a', { class: 'skip', href: '#main' }, 'Skip to main content'), offline, h('div', { class: 'shell' }, nav, main));
  try {
    await loadAll();
  } catch (e) {
    mount(main, h('div', { class: 'empty' }, h('h2', {}, 'The lqvoren backend is not responding'), h('p', {}, e.message)));
    return;
  }
  applyTheme({ seed: store.settings.seed_color, variant: store.settings.scheme_variant, theme: store.settings.theme });
  if (!store.settings.models_dirs_confirmed) firstRunModelsDir();
  initPressEffects();
  startStatusStream();
  startLiveStream();
  let lastState = store.status?.state;
  on('status', s => {
    if (s.state !== lastState) {
      const prev = lastState;
      lastState = s.state;
      renderNav();
      if (s.state === 'running' && (prev === 'loading' || prev === 'starting')) snackbar('The model is loaded and ready');
      if (s.state === 'error' && active !== 'run') snackbar('The engine exited with an error: ' + (s.error?.message || ''), { error: true, action: 'View', onAction: () => go('run') });
    }
  });
  on('connection', ok => { offline.hidden = ok; });
  onRoute(show);
  show(current());
  addEventListener('plugins-changed', checkPlugins);
  checkPlugins();
  document.addEventListener('keydown', e => {
    if (e.altKey && /^[1-9]$/.test(e.key)) { e.preventDefault(); go(PAGES[Number(e.key) - 1].id); }
  });
}

boot();

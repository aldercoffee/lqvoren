// Remote access, for someone who does not know what an address or a key is: set up, then connect one device at a time
// (docs/network.md, "The Remote page"). Everything is driven by /api/plugins, /api/remote and /api/devices; the page
// knows no networking tool by name: what it calls it comes from the access plugin.
import { h, mount, remount, setChildren, icon, card, chip, button, iconButton, switchEl, confirmDialog, snackbar, copyText,
  loadingIndicator } from '../ui.js';
import { api } from '../api.js';
import { store, on } from '../store.js';
import { go } from '../router.js';
import { permissionLines, allowAgain } from '../integrations-ui.js';
import { setupSteps, connectWizard } from '../connect-ui.js';
import { deviceList, accessList, newKeyDialog, pairDialog } from '../devices-ui.js';

const copyRow = (label, url, extra) => h('div', { class: 'kv-row' }, label ? h('span', { class: 'kv-k' }, label) : null,
  h('code', { class: 'kv-v mono' }, url), iconButton({ icon: 'content_copy', label: 'Copy address', onClick: () => copyText(url, url) }), extra);

export function connectPage(root) {
  let remote = null, devices = null, info = null, candidate = null, busy = false, gone = false, timer = 0, run = 0;

  const stateChip = h('span', {});
  const alerts = h('div', { class: 'connect-alerts' });
  const main = h('div', { class: 'connect-main' }, h('div', { class: 'center-pad' }, loadingIndicator(40)));

  // ---- not set up yet
  const intro = h('div', {});
  // ---- the checklist
  const steps = h('div', {});
  const stepsCard = card('Set up remote access', { icon: 'public', subtitle: 'Done once. This page checks by itself as you go' }, steps);
  // ---- connected devices, one at a time
  const banner = h('div', {});
  const wizard = connectWizard({ info: wizardInfo, onChange: () => load() });
  const wizardCard = card('Connect a device', { icon: 'add_link', subtitle: 'Your phone, another computer or a script' }, banner, wizard.el);

  // ---- the devices that have a key
  const list = deviceList({ onChange: load });
  const listCard = card('Devices', { icon: 'devices' }, list);
  // ---- advanced: built once, filled on each refresh
  const rights = accessList({ onChange: load });
  const rightsBox = h('div', {}, h('h4', { class: 'dl-h' }, 'What each device may do'), rights);
  const addressBox = h('div', {}), httpsBox = h('div', {}), manageBox = h('div', {}), closeBox = h('div', { class: 'row-actions' });
  const advanced = h('details', { class: 'card group-collapse connect-advanced' },
    h('summary', {}, icon('tune'), h('b', {}, 'Advanced'), h('span', { class: 'muted small' }, 'Permissions, pairing code, all addresses'), icon('expand_more', 'adv-chev')),
    h('div', { class: 'pad connect-adv-body' },
      rightsBox,
      h('div', { class: 'row-actions' },
        button({ label: 'New key with options', icon: 'key', variant: 'tonal', onClick: async () => { await newKeyDialog(); load(); } }),
        button({ label: 'Pairing code', icon: 'qr_code_2', variant: 'text', onClick: () => pairDialog({ onChange: load }) })),
      addressBox, httpsBox, manageBox, closeBox));

  mount(root, h('div', { class: 'page page-connect' },
    h('div', { class: 'page-title-row' }, h('h1', { class: 'display' }, 'Remote access'), stateChip),
    h('p', { class: 'page-lead' }, "Use this computer's AI from your phone and other computers, over your own private network. Nothing is opened to the internet."),
    alerts, main, listCard, advanced));
  listCard.hidden = true;

  function wizardInfo() {
    const far = remote?.endpoints?.[0]?.url || null;
    return { address: far ? far + '/v1' : null, testUrl: far ? far + '/gateway/test' : null,
      models: (info?.models || []).map(m => m.id).filter(Boolean),
      appName: remote?.access?.app_name || null, downloadUrl: remote?.access?.download_url || null };
  }

  // ------------------------------------------------------------ reading
  async function load() {
    clearTimeout(timer);
    const mine = ++run;
    try {
      const [r, d] = await Promise.all([api.get('/api/remote'), api.get('/api/devices')]);
      const extra = r.open ? await api.get('/api/api-info').catch(() => null) : null;
      let found = null;
      if (!r.plugin) {
        const p = await api.get('/api/plugins');
        found = p.plugins.find(x => x.kind === 'access') || null;
      }
      if (gone || mine !== run) return;
      remote = r; devices = d; info = extra; candidate = found;
      show();
    } catch (e) {
      if (gone || mine !== run) return;
      if (!remote) mount(main, h('p', { class: 'error-text' }, e.message));
    }
    // quicker while someone is working through the steps
    if (!gone && mine === run) timer = setTimeout(load, remote?.open ? 10000 : 4000);
  }

  // ------------------------------------------------------------ showing
  function show() {
    const a = remote.access || {};
    remount(stateChip, remote.open, () => remote.open ? chip('On', { icon: 'check_circle', tone: 'primary' }) : chip('Off', { icon: 'lock' }));
    const problems = [a.exposed ? ['error', 'This channel was found exposed to the internet (Funnel). It is being closed at once: turn Funnel off in Tailscale first.'] : null,
      remote.error ? ['error', remote.error] : null,
      a.error ? ['warning', a.error] : null,
      ...(devices.notices || []).map(n => ['info', n.text])].filter(Boolean);
    remount(alerts, problems, () => problems.map(([kind, text]) =>
      h('p', { class: kind === 'error' ? 'error-text' : kind === 'warning' ? 'warn-text' : 'muted small' }, icon(kind), h('span', {}, text))));

    if (!remote.plugin) { showIntro(); setChildren(main, [intro]); }
    else if (!remote.open) { showSteps(); setChildren(main, [stepsCard]); }
    else { setChildren(main, [wizardCard]); showBanner(); wizard.update(); }

    listCard.hidden = !devices.devices.length;
    list.load(devices.devices);
    rights.load(devices.devices);
    rightsBox.hidden = !devices.devices.length;
    showAdvanced();
  }

  function showIntro() {
    remount(intro, [candidate?.id, !!candidate?.needs_consent, busy], () => candidate
      ? card('Let your phone and other computers use this AI', { icon: 'public', subtitle: 'Only through your own private network, never open to the internet' },
        h('p', {}, `It works through the plugin "${candidate.name}". The same program goes on this computer and on each device, signed in with the same account.`),
        candidate.needs_consent ? h('p', { class: 'warn-text' }, icon('shield'),
          h('span', {}, 'An update of the plugin asks for more than before. Remote access stays off until you allow it.')) : null,
        h('div', { class: 'row-actions' }, button({ label: candidate.needs_consent ? 'Review and turn on' : 'Set up', icon: 'arrow_forward',
          variant: 'filled', disabled: busy, onClick: setUp })))
      : card('Remote access is not available', { icon: 'public' },
        h('p', { class: 'muted' }, 'There is no remote access plugin here. See the Plugins page.'),
        h('div', { class: 'row-actions' }, button({ label: 'Open the Plugins page', icon: 'extension', variant: 'tonal', onClick: () => go('plugins') }))));
  }

  // turn the access plugin on: said once what it will run, nothing of it runs before that
  async function setUp() {
    busy = true; showIntro();
    try {
      const p = candidate;
      if (p.needs_consent) await allowAgain(p, p.needs_consent);
      else {
        const will = permissionLines(p).map(([, text, items]) => text + items.join('; ')).join('. ');
        const ok = await confirmDialog(`Turn on "${p.name}"?`,
          `${will ? `It declares: ${will}. ` : ''}Plugins are ordinary program code; only enable plugins you trust.`, 'Turn on');
        if (ok) await api.post(`/api/plugins/${p.id}/enable`, { enabled: true });
      }
    } catch (e) { snackbar(e.message, { error: true }); }
    busy = false;
    delete intro._shows;
    load();
  }

  function showSteps() {
    const a = remote.access || {};
    remount(steps, [a.installed, a.running, a.app_name, a.has_app, a.download_url, busy], () =>
      setupSteps({ access: a, busy, onOpenApp: openApp, onOpenRemote: openRemote }));
  }

  async function openApp() {
    try {
      const r = await api.post('/api/remote/app');
      if (!r.opened) snackbar(r.reason || 'Open it from the Start menu');
    } catch (e) { snackbar(e.message, { error: true }); }
  }

  async function openRemote() {
    busy = true; showSteps();
    try { await api.post('/api/remote/open'); snackbar('Remote access is open'); }
    catch (e) { snackbar(e.message, { error: true, timeout: 12000 }); }
    busy = false;
    delete steps._shows;
    load();
  }

  // a device only gets "engine is not running" while nothing runs: say so here, with the button that fixes it
  function showBanner() {
    const st = store.status?.state || 'stopped';
    const kind = ['stopped', 'error'].includes(st) ? 'off' : ['starting', 'loading'].includes(st) ? 'loading' : st === 'external' ? 'external' : null;
    remount(banner, kind, () => {
      if (kind === 'off') return h('div', { class: 'connect-banner' }, icon('warning'),
        h('span', {}, 'The AI on this computer is not running, so devices get no answers.'),
        button({ label: 'Start it', icon: 'play_arrow', variant: 'filled', onClick: startEngine }));
      if (kind === 'loading') return h('div', { class: 'connect-banner calm' }, loadingIndicator(24, 'Loading'),
        h('span', {}, 'The model is loading. Devices can use it when it is ready.'));
      if (kind === 'external') return h('div', { class: 'connect-banner' }, icon('warning'),
        h('span', {}, 'An engine not started by lqvoren is using the port, so devices get no answers.'),
        button({ label: 'Open the run page', icon: 'play_circle', variant: 'tonal', onClick: () => go('run') }));
      return null;
    });
  }

  async function startEngine() {
    try { await api.post('/api/start', { profile_id: store.activeId }); snackbar('Starting'); }
    catch (e) { snackbar(e.message, { error: true, timeout: 12000, action: 'View', onAction: () => go('run') }); }
    load();
  }

  function showAdvanced() {
    const a = remote.access || {};
    const eps = remote.endpoints || [];
    const lan = info?.lan_urls || [];
    remount(addressBox, [eps, lan], () => eps.length || lan.length ? [h('h4', { class: 'dl-h' }, 'All addresses'),
      eps.map(e => copyRow('Remote', e.url, [h('a', { href: e.url + '/gateway/test', target: '_blank', rel: 'noopener', class: 'link' }, 'Test connection'),
        h('span', { class: 'muted small' }, e.note || '')])),
      lan.map(u => copyRow('LAN', u, h('span', { class: 'muted small' }, 'Same Wi-Fi / LAN')))] : null);

    const https = a.running && !a.https ? (remote.setup_steps || []).find(s => s.id === 'https') : null;
    remount(httpsBox, https, () => https ? h('div', {}, h('div', {}, https.text,
      https.url ? h('a', { href: https.url, target: '_blank', rel: 'noopener', class: 'link' }, ' Open page') : null),
    https.note ? h('div', { class: 'muted small' }, https.note) : null) : null);

    remount(manageBox, [!!remote.plugin, !!remote.manage], () => remote.plugin
      ? switchEl({ checked: !!remote.manage, label: 'Let outside devices start / stop the service',
        description: 'Off by default. When on, keys with "Everything" access can start, stop and load models remotely too',
        onChange: async c => {
          try { await api.put('/api/settings', { remote_manage: c }); }
          catch (e) { snackbar(e.message, { error: true }); delete manageBox._shows; }         // put the switch back
          load();
        } }) : null);

    remount(closeBox, remote.open, () => remote.open
      ? button({ label: 'Close remote access', icon: 'lock', variant: 'tonal', onClick: closeRemote }) : null);
  }

  async function closeRemote() {
    if (!(await confirmDialog('Close remote access?', 'Devices away from home stop being able to connect. Their keys are kept.', 'Close remote access'))) return;
    try { await api.post('/api/remote/close'); snackbar('Remote access is closed'); } catch (e) { snackbar(e.message, { error: true }); }
    load();
  }

  const off = on('status', () => { if (remote?.open) showBanner(); });
  load();

  const dispose = () => { gone = true; clearTimeout(timer); off(); };
  dispose.canLeave = async () => !wizard.unsaved() || !!(await confirmDialog('Leave this key?',
    'The key will not be shown again. The device stays in the list, and you can remove it there.', 'Leave'));
  return dispose;
}

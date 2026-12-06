// API: base URL, model names, key, LAN access and client examples.
import { h, mount, remount, icon, button, card, chip, snackbar, confirmDialog, copyText, switchEl, buttonGroup, iconButton, loadingIndicator } from '../ui.js';
import { api } from '../api.js';
import { pluginCards } from '../integrations-ui.js';
import { store, on, activeProfile, saveProfile } from '../store.js';

export function apiPage(root) {
  const body = h('div', { class: 'api-body' }, h('div', { class: 'center-pad' }, loadingIndicator()));
  mount(root, h('div', { class: 'page page-api' }, h('div', { class: 'page-title-row' }, h('h1', { class: 'display' }, 'API')),
    h('p', { class: 'page-lead' }, 'The engine exposes OpenAI (/v1/chat/completions, /v1/responses) and Anthropic (/v1/messages) compatible endpoints.'), body));
  let shown = null, exampleId = 'openai-py';

  async function load() {
    let info;
    try { info = await api.get('/api/api-info'); } catch (e) { mount(body, h('p', { class: 'error-text' }, e.message)); return; }
    const prof = activeProfile();
    const urlRow = (label, url, note) => h('div', { class: 'kv-row' }, h('span', { class: 'kv-k' }, label),
      h('code', { class: 'kv-v mono' }, url), iconButton({ icon: 'content_copy', label: 'Copy ' + label, onClick: () => copyText(url, url) }), note || null);
    // without a key this is a sentence of ours, not a code element (those are never translated)
    const keyVal = info.key_set ? h('code', { class: 'kv-v mono' }, shown || info.key_masked)
      : h('span', { class: 'kv-v muted' }, 'LAN access is off; no key is needed on this computer');
    const keyRow = h('div', { class: 'kv-row' }, h('span', { class: 'kv-k' }, 'API key'), keyVal,
      info.key_set ? iconButton({ icon: shown ? 'visibility_off' : 'visibility', label: shown ? 'Hide' : 'Show', onClick: async () => {
        shown = shown ? null : (await api.post('/api/key/reveal')).key; load(); } }) : null,
      info.key_set ? iconButton({ icon: 'content_copy', label: 'Copy key', onClick: async () => copyText((await api.post('/api/key/reveal')).key, 'Key') }) : null,
      info.key_set ? iconButton({ icon: 'autorenew', label: 'Regenerate key', onClick: regen }) : null);
    const status = h('span', { class: 'chips' },
      info.running ? chip('Running', { icon: 'check_circle', tone: 'primary' }) : chip("Not running: showing the current profile's settings", { icon: 'info' }),
      info.gateway ? chip('Via gateway: the address does not change with the engine', { icon: 'hub' }) : chip('Direct mode', { icon: 'cable' }));
    const models = h('div', { class: 'chips' }, info.models.map(m => h('span', { class: 'model-pill' },
      h('code', { class: 'mono' }, m.id), m.status ? h('small', {}, m.status) : null,
      iconButton({ icon: 'content_copy', label: 'Copy model name', onClick: () => copyText(m.id, m.id) }),
      info.running && info.models.length > 1 ? button({ label: 'Preload', icon: 'download', variant: 'text', size: 's',
        onClick: () => preload(m.id) }) : null)));

    const lanSwitch = switchEl({ checked: !!prof?.lan, label: 'LAN access', description: prof?.lan
      ? 'On: listens on 0.0.0.0, requests must carry the key' : 'Off: only this computer can connect (127.0.0.1)', onChange: async c => {
        if (c && !(await confirmDialog('Turn on LAN access?', 'Devices on the same network can call this model with the key. lqvoren generates the key and passes it to the engine with --api-key-file (never written to a config file). An engine restart is needed to apply.', 'Open'))) { delete body._shows; load(); return; }
        const p = structuredClone(prof); p.lan = c; await saveProfile(p);
        snackbar(c ? 'LAN access turned on (restart the engine to apply)' : 'LAN access turned off (restart the engine to apply)');
        load();
      } });
    let fw = null;
    if (prof?.lan) {
      const r = await api.get(`/api/firewall?port=${info.port}`);
      fw = h('div', { class: 'fw' }, h('p', { class: 'muted small' }, icon('shield'), 'Windows Firewall may block other devices. ' + r.note),
        h('div', { class: 'kv-row' }, h('code', { class: 'kv-v mono wrap' }, r.command), iconButton({ icon: 'content_copy', label: 'Copy command', onClick: () => copyText(r.command, 'Firewall command') })));
    }
    const example = () => info.examples.find(e => e.id === exampleId) || info.examples[0];
    const exTitle = h('span', {}), exBox = h('pre', { class: 'code mono' });
    const showExample = () => { exTitle.textContent = example().title; exBox.textContent = example().code; };
    showExample();
    // running and busy alternate with every request and change nothing shown here: `state` is left out of the key
    remount(body, [{ ...info, state: undefined }, prof, shown, fw?.textContent], () => [
      card('Connection info', { icon: 'api', actions: [status] },
        urlRow('Base URL', info.base_url),
        urlRow('Anthropic', info.local),
        ...info.lan_urls.map(u => urlRow('LAN', u + '/v1')),
        h('div', { class: 'kv-row' }, h('span', { class: 'kv-k' }, 'Model name'), models),
        keyRow,
        urlRow('Prometheus', info.local + '/metrics?format=prometheus', h('span', { class: 'kv-note muted small' }, 'For Grafana and other monitoring systems to scrape'))),
      card('LAN', { icon: 'lan' }, lanSwitch,
        prof?.lan && !info.lan_urls.length ? h('p', { class: 'muted small' }, 'LAN address not detected.') : null,
        prof?.lan && info.lan_urls.length ? h('p', { class: 'small' }, 'Used by other devices:', info.lan_urls.map(u => h('code', { class: 'mono' }, u + '/v1 '))) : null, fw),
      card('Connection example', { icon: 'code' },
        buttonGroup({ options: info.examples.map(e => ({ value: e.id, label: e.title })), value: example().id, label: 'Example', onChange: id => { exampleId = id; showExample(); } }),
        h('div', { class: 'pv-block' }, h('div', { class: 'pv-label' }, exTitle, iconButton({ icon: 'content_copy', label: 'Copy example', onClick: () => copyText(example().code, example().title) })), exBox),
        info.key_set ? h('p', { class: 'muted small' }, 'In the example, replace <your API key> with the key above.') : null),
      pluginCards()]);
  }

  async function regen() {
    if (!(await confirmDialog('Regenerate the key?', 'The old key stops working immediately (after an engine restart); every client must switch to the new one.', 'Regenerate', true))) return;
    const r = await api.post('/api/key/regenerate');
    shown = null;
    snackbar(r.restart_needed ? 'New key generated; takes effect after an engine restart' : 'New key generated');
    load();
  }

  async function preload(model) {
    try { await api.post('/api/basalt/load', { model }); snackbar(`Switching to ${model}`); } catch (e) { snackbar(e.message, { error: true }); }
  }

  load();
  const offs = [on('status', s => { if (s.state !== lastState) { lastState = s.state; load(); } }), on('profiles', () => load())];
  let lastState = store.status?.state;
  return () => offs.forEach(f => f());
}

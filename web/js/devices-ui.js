// The devices that may use this computer's API: the plain list (name, last used, remove), the permissions of each, and
// the two older ways in (a key with options, a pairing code). The page that shows them reads /api/devices and hands the
// answer to load().
import { h, mount, remount, setChildren, icon, chip, button, iconButton, textField, selectField, buttonGroup,
  dialog, confirmDialog, snackbar, copyText } from './ui.js';
import { api } from './api.js';
import { dateLocale } from './i18n.js';

const SCOPE_TEXT = { chat: 'Chat', monitor: 'View status', manage: 'Manage' };
const VIA_TEXT = { local: 'This computer', lan: 'LAN', remote: 'Remote', pair: 'Paired' };
const ago = ts => {
  if (!ts) return 'Never used';
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return 'Just now';
  if (s < 3600) return `${Math.floor(s / 60)} minutes ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} hours ago`;
  return `${Math.floor(s / 86400)} days ago`;
};
const scopeOptions = [{ value: 'chat', label: 'Chat only', icon: 'chat' }, { value: 'monitor', label: 'Chat + status', icon: 'monitoring' },
  { value: 'manage', label: 'Everything (incl. start / stop)', icon: 'admin_panel_settings' }];
const topScope = d => d.scopes[d.scopes.length - 1];

// the address a device away from home can use: the private network's, never a home network one when there is a choice
const farAddress = endpoints => (endpoints || []).find(e => e.kind !== 'lan')?.url;

// One list, rows kept between refreshes (rebuilding one under the pointer loses focus and replays its motion)
function keyedList(build) {
  const el = h('ul', { class: 'device-list' });
  const rows = new Map();
  el.load = devices => {
    for (const id of rows.keys()) if (!devices.some(d => d.id === id)) rows.delete(id);
    setChildren(el, devices.map(d => {
      let r = rows.get(d.id);
      if (!r) rows.set(d.id, r = build());
      r.show(d);
      return r.el;
    }));
  };
  el.forget = id => rows.delete(id);
  return el;
}

function row() {
  const title = h('div', { class: 'plugin-title' }), meta = h('div', { class: 'muted small' }), actions = h('div', { class: 'device-actions' });
  return { el: h('li', { class: 'device-row' }, h('div', { class: 'device-main' }, title, meta), actions), title, meta, actions };
}

// ---------------------------------------------------------------- the devices: who, when, remove
export function deviceList({ onChange }) {
  return keyedList(() => {
    const r = row();
    r.show = d => {
      const expired = !!(d.expires && d.expires * 1000 < Date.now());
      remount(r.title, [d.name, d.last_via, expired], () => [h('b', {}, d.name),
        d.last_via ? chip(VIA_TEXT[d.last_via] || d.last_via, { icon: d.last_via === 'remote' ? 'public' : 'lan' }) : null,
        expired ? chip('Expired', { tone: 'error', icon: 'schedule' }) : null]);
      const meta = [`Last used: ${ago(d.last_used)}`,
        d.session_requests ? ` · ${d.session_requests} requests this run` : '',
        d.expires ? ` · ${expired ? 'Expired on ' : 'Expires: '}${new Date(d.expires * 1000).toLocaleDateString(dateLocale())}` : ''];
      remount(r.meta, meta, () => meta);
      remount(r.actions, [d.name], () => button({ label: 'Remove', icon: 'delete', variant: 'text', onClick: async () => {
        if (!(await confirmDialog(`Remove "${d.name}"?`, 'Its key stops working at once; to use this computer again it needs a new one.', 'Remove', true))) return;
        try { await api.del(`/api/devices/${d.id}`); snackbar('Removed'); } catch (e) { snackbar(e.message, { error: true }); }
        onChange();
      } }));
    };
    return r;
  });
}

// ---------------------------------------------------------------- what each device may do
export function accessList({ onChange }) {
  const list = keyedList(() => {
    const r = row();
    r.show = d => {
      remount(r.title, [d.name], () => h('b', {}, d.name));
      const meta = [SCOPE_TEXT[topScope(d)] || 'Chat', d.last_ip && d.last_via !== 'local' ? ` · ${d.last_ip}` : ''];
      remount(r.meta, meta, () => meta);
      remount(r.actions, [d.name, topScope(d)], () => selectField({ label: 'Access', value: topScope(d),
        options: scopeOptions.map(o => ({ value: o.value, label: o.label })),
        onChange: async v => {
          try { await api.put(`/api/devices/${d.id}`, { scopes: [v] }); snackbar('Access changed'); }
          catch (e) { snackbar(e.message, { error: true }); list.forget(d.id); }       // put the old choice back
          onChange();
        } }));
    };
    return r;
  });
  return list;
}

// ---------------------------------------------------------------- a key with options (name, access, expiry)
export async function newKeyDialog() {
  const st = { name: '', scope: 'chat', days: '' };
  const choice = await dialog({ title: 'New key', icon: 'key', body: h('div', { class: 'dialog-form' },
    textField({ label: 'Name (e.g. "laptop script")', value: '', onInput: v => { st.name = v; } }),
    buttonGroup({ label: 'Access', value: 'chat', options: scopeOptions, onChange: v => { st.scope = v; } }),
    selectField({ label: 'Valid for', value: '', options: [{ value: '', label: 'Never expires' }, { value: '30', label: '30 days' }, { value: '90', label: '90 days' }, { value: '365', label: 'One year' }],
      onChange: v => { st.days = v; } }),
    h('p', { class: 'muted small' }, icon('info'), 'A key is shown once; lqvoren keeps only its hash.')),
  actions: [{ label: 'Cancel', value: false }, { label: 'Create', value: true, variant: 'filled' }] });
  if (!choice) return;
  let r;
  try { r = await api.post('/api/devices', { name: st.name, scopes: [st.scope], expires_days: st.days ? Number(st.days) : null }); }
  catch (e) { snackbar(e.message, { error: true }); return; }
  const far = farAddress(r.endpoints);
  const base = far ? far + '/v1' : r.base_url;
  const env = Object.entries({ OPENAI_BASE_URL: base, OPENAI_API_KEY: r.token, ANTHROPIC_BASE_URL: base.replace(/\/v1$/, ''), ANTHROPIC_API_KEY: r.token })
    .map(([k, v]) => `${k}=${v}`).join('\n');
  const others = r.endpoints.map(e => e.url).filter(u => u + '/v1' !== base);
  await dialog({ title: `Key: ${r.device.name}`, icon: 'key', wide: true, body: h('div', { class: 'dialog-form' },
    h('p', { class: 'warn-text' }, icon('warning'), 'Copy it now: it cannot be shown again after this window closes.'),
    h('div', { class: 'kv-row' }, h('span', { class: 'kv-k' }, 'Key'), h('code', { class: 'kv-v mono' }, r.token),
      iconButton({ icon: 'content_copy', label: 'Copy key', onClick: () => copyText(r.token, 'Key') })),
    h('div', { class: 'kv-row' }, h('span', { class: 'kv-k' }, 'Address'), h('code', { class: 'kv-v mono' }, base),
      iconButton({ icon: 'content_copy', label: 'Copy address', onClick: () => copyText(base, 'Address') })),
    h('pre', { class: 'code mono' }, env),
    button({ label: 'Copy environment variables', icon: 'content_copy', variant: 'tonal', onClick: () => copyText(env, 'Environment variables') }),
    others.length ? h('p', { class: 'muted small' }, `Other available addresses: ${others.join(', ')}`) : null),
  actions: [{ label: 'I have copied it', value: true, variant: 'filled' }] });
}

// ---------------------------------------------------------------- pairing by code
export async function pairDialog({ onChange }) {
  let r;
  try { r = await api.post('/api/pairing/open'); } catch (e) { snackbar(e.message, { error: true }); return; }
  const pending = h('div', { class: 'pair-pending' });
  const left = h('span', { class: 'tnum' });
  const scopeSel = { v: 'chat' };
  const tick = async () => {
    const mins = Math.max(0, Math.round((r.until - Date.now() / 1000) / 60));
    left.textContent = mins > 0 ? `Valid for ${mins} minutes, single use only` : 'Expired, close and reopen';
    try {
      const s = (await api.get('/api/devices')).pairing;
      remount(pending, s.pending.map(p => [p.id, p.name, p.ip, p.via]), () => s.pending.map(p => h('div', { class: 'pair-ask' },
        h('div', {}, h('b', {}, p.name), h('div', { class: 'muted small' }, `${p.ip} · ${p.via === 'remote' ? 'Remote' : 'LAN'}`)),
        buttonGroup({ label: 'Access', value: scopeSel.v, options: scopeOptions.slice(0, 2), onChange: v => { scopeSel.v = v; } }),
        button({ label: 'Allow', icon: 'check', variant: 'filled', onClick: async () => {
          await api.post(`/api/pairing/${p.id}/decide`, { allow: true, scopes: [scopeSel.v] }); snackbar(`Allowed "${p.name}"`); tick(); onChange(); } }),
        button({ label: 'Deny', variant: 'text', onClick: async () => { await api.post(`/api/pairing/${p.id}/decide`, { allow: false }); tick(); } }))));
    } catch { /* the dialog may be closing */ }
  };
  const id = setInterval(tick, 1500);
  tick();
  await dialog({ title: 'Pairing code', icon: 'qr_code_2', wide: true, body: h('div', { class: 'dialog-form' },
    h('p', {}, 'Open pairing on the phone or laptop and enter the address and code below; a request appears here, and only "Allow" counts.'),
    h('div', { class: 'pair-code mono' }, r.code.replace(/(\d{4})(\d{4})/, '$1 $2')),
    left,
    h('div', { class: 'kv-row' }, h('span', { class: 'kv-k' }, 'This computer'), h('code', { class: 'kv-v mono' }, `${r.instance.name} (${r.instance.id.slice(0, 8)})`)),
    ...(r.endpoints.length ? r.endpoints.map(e => h('div', { class: 'kv-row' }, h('span', { class: 'kv-k' }, e.kind === 'lan' ? 'LAN' : 'Remote'),
      h('code', { class: 'kv-v mono' }, e.url), iconButton({ icon: 'content_copy', label: 'Copy address', onClick: () => copyText(e.url, e.url) }),
      e.note ? h('span', { class: 'muted small' }, e.note) : null))
      : [h('p', { class: 'warn-text' }, icon('warning'), 'No address is available: turn on "LAN access" in the profile and start, or open remote access.')]),
    pending,
    h('p', { class: 'muted small' }, icon('info'), 'Pairing by QR code is not built yet; enter the address and code by hand.')),
  actions: [{ label: 'Close', value: true, variant: 'filled' }] });
  clearInterval(id);
  api.post('/api/pairing/close').catch(() => {});
  onChange();
}

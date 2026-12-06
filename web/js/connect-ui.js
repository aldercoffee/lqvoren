// Drafted by the local Qwen4-35B-A3B, reviewed and tested by Claude.
// connect-ui.js — the friendly part of the Remote page: the setup checklist, and connecting one device at a time
import { h, mount, icon, button, iconButton, buttonGroup, textField, confirmDialog, snackbar, copyText, loadingIndicator } from './ui.js';
import { api } from './api.js';
import { tr } from './i18n.js';

const SUGGEST = { phone: 'My phone', computer: 'My computer', script: 'My script' };

export function setupSteps({ access, busy, onOpenApp, onOpenRemote }) {
  const app = access.app_name || 'the private network app';
  const done1 = !!access.installed;
  const done2 = !!(access.installed && access.running);
  const steps = [
    {
      done: done1,
      title: done1 ? `${app} is installed on this computer` : `Install ${app} on this computer`,
      note: 'Install it with the normal settings. This page notices by itself when it is there.',
      actions: access.download_url
        ? [h('a', { class: 'btn btn-filled btn-m', href: access.download_url, target: '_blank', rel: 'noopener' }, 'Open the download page')]
        : [],
    },
    {
      done: done2,
      title: done2 ? `${app} is signed in and connected` : `Sign in to ${app}`,
      note: access.has_app
        ? 'Sign in in its own window. If no window appears, click its icon near the clock. lqvoren never sees your account.'
        : 'Open it from the Start menu or its icon near the clock and sign in there. lqvoren never sees your account.',
      actions: access.has_app ? [button({ label: `Open ${app}`, variant: 'filled', icon: 'open_in_new', onClick: onOpenApp })] : [],
    },
    {
      done: false,
      title: 'Open remote access',
      note: 'Only your own private network can use it. Nothing is opened to the internet.',
      actions: [
        button({ label: 'Open remote access', variant: 'filled', icon: 'public', disabled: !!busy, onClick: onOpenRemote }),
        busy ? h('span', { class: 'muted small' }, 'Opening, this takes a few seconds…') : null,
      ],
    },
  ];
  const now = steps.findIndex(s => !s.done);
  return h('ol', { class: 'connect-steps' }, steps.map((s, i) => {
    const current = i === now;
    const cls = s.done ? 'step-done' : current ? 'step-current' : 'step-todo';
    const ic = s.done ? 'check_circle' : current ? 'radio_button_checked' : 'radio_button_unchecked';
    const sr = s.done ? 'Done' : current ? 'To do now' : 'Later';
    return h('li', { class: cls },
      icon(ic),
      h('span', { class: 'sr-only' }, sr),
      h('div', { class: 'step-body' },
        h('div', { class: 'step-title' }, s.title),
        current ? h('div', { class: 'step-note' }, s.note) : null,
        current && s.actions.length ? h('div', { class: 'step-actions' }, s.actions) : null));
  }));
}

export function connectWizard({ info, onChange = () => {} }) {
  const el = h('div', { class: 'wizard' });
  let view = 'A';          // 'A' = choosing, 'B' = the key exists
  let kind = 'phone';
  let creating = false;
  let timer = null;
  let made = null;         // the new key: memory only, never logged, never stored
  let live = null;         // the state A parts that update() touches

  const stopTimer = () => { if (timer) { clearInterval(timer); timer = null; } };

  function startTimer() {
    if (timer || view !== 'B' || !made || made.connected || made.removed || !el.isConnected) return;
    timer = setInterval(poll, 3000);
  }

  async function poll() {
    if (view !== 'B' || !made || made.connected || made.removed || !el.isConnected) return stopTimer();
    let list;
    try { list = await api.get('/api/devices'); } catch { return; }   // a failed check waits for the next one
    if (view !== 'B' || !made || made.connected || made.removed || !el.isConnected) return stopTimer();
    const mine = (list.devices || []).find(d => d.id === made.id);
    if (!mine) { made.removed = true; stopTimer(); fillThird(); return; }
    if (mine.last_used) { made.connected = true; stopTimer(); fillThird(); onChange(); }
  }

  // --- state A ---------------------------------------------------------
  function updateA() {
    if (view !== 'A' || !live) return;
    const noAddr = info().address == null;
    live.go.disabled = noAddr || creating;
    // only the warning and the button state change here: the field and the buttons are left alone
    if (noAddr && live.warn.parentNode !== el) el.insertBefore(live.warn, live.go);
    else if (!noAddr && live.warn.parentNode === el) live.warn.remove();
  }

  function renderA() {
    stopTimer();
    view = 'A';
    let nameTouched = false;
    const field = textField({ label: 'Name it, so you can recognise it later', value: tr(SUGGEST[kind]), onInput: () => { nameTouched = true; } });
    const group = buttonGroup({
      label: 'What do you want to connect?',
      value: kind,
      options: [
        { value: 'phone', label: 'Phone', icon: 'smartphone' },
        { value: 'computer', label: 'Another computer', icon: 'computer' },
        { value: 'script', label: 'Script or program', icon: 'terminal' },
      ],
      onChange: v => { kind = v; if (!nameTouched) field.input.value = tr(SUGGEST[v]); },
    });
    live = {
      go: button({ label: 'Create its key', variant: 'filled', icon: 'key', onClick: () => create(field) }),
      warn: h('p', { class: 'warn-text' }, icon('warning'), 'There is no private network address yet'),
    };
    mount(el,
      h('h3', { class: 'wizard-q' }, 'What do you want to connect?'),
      group, field, live.go,
      h('p', { class: 'muted small' }, 'Each device gets its own key, so you can remove one later without touching the others.'));
    updateA();
  }

  async function create(field) {
    if (creating || view !== 'A') return;
    creating = true;
    updateA();
    try {
      const list = await api.get('/api/devices');
      const used = new Set((list.devices || []).map(d => d.name));
      const base = (field.input.value || '').trim() || tr(SUGGEST[kind]);
      let name = base, n = 2;
      while (used.has(name)) name = `${base} ${n++}`;
      const res = await api.post('/api/devices', { name, scopes: ['chat'] });
      const snap = info();
      made = {
        kind, id: res.device.id, name: res.device.name || name, token: res.token,
        address: snap.address, models: snap.models || [], app: snap.appName || 'the private network app',
        testUrl: snap.testUrl, downloadUrl: snap.downloadUrl, connected: false, removed: false, li3: null,
      };
      renderB();
      onChange();                                            // the new device shows up in the list at once
    } catch (e) {
      snackbar(e.message, { error: true });
    } finally {
      creating = false;
      update();
    }
  }

  // --- state B ---------------------------------------------------------
  function kvRow(label, value, copyLabel, onCopy) {
    return h('div', { class: 'kv-row' },
      h('span', { class: 'kv-k' }, label),
      h('code', { class: 'kv-v mono' }, value),
      onCopy ? iconButton({ icon: 'content_copy', label: copyLabel, onClick: onCopy }) : null);
  }

  function stepOne(m) {
    return h('li', {}, h('div', { class: 'step-body' },
      h('div', { class: 'step-title' },
        m.kind === 'phone' ? `Install ${m.app} on the phone and sign in with the same account`
          : m.kind === 'computer' ? `Install ${m.app} on that computer and sign in with the same account`
            : `The computer running the script needs ${m.app}, signed in with the same account`),
      m.downloadUrl ? h('a', { class: 'link', href: m.downloadUrl, target: '_blank', rel: 'noopener' }, `Download ${m.app}`) : null,
      m.testUrl ? h('div', { class: 'step-note' }, 'To check the connection, open this in the browser over there. It should say "Connection successful":') : null,
      m.testUrl ? h('div', { class: 'kv-row' },
        h('code', { class: 'kv-v mono' }, m.testUrl),
        iconButton({ icon: 'content_copy', label: 'Copy test address', onClick: () => copyText(m.testUrl, 'Test address') })) : null));
  }

  function stepTwo(m) {
    const model = m.models[0];
    const envBase = String(m.address || '').replace(/\/v1\/?$/, '');
    const env = `OPENAI_BASE_URL=${m.address}\nOPENAI_API_KEY=${m.token}\nANTHROPIC_BASE_URL=${envBase}\nANTHROPIC_API_KEY=${m.token}`;
    return h('li', {}, h('div', { class: 'step-body' },
      h('div', { class: 'step-title' }, m.kind === 'script' ? 'Give these to your script' : 'Type these three into the AI program over there'),
      m.kind === 'phone' ? h('div', { class: 'step-note' }, 'lqvoren has no phone app of its own: use any app that works with the OpenAI API and lets you enter an address and a key.') : null,
      kvRow('Address', m.address, 'Copy address', () => copyText(m.address, 'Address')),
      kvRow('Key', m.token, 'Copy key', () => copyText(m.token, 'Key')),
      kvRow('Model name', model || '—', 'Copy model name', model ? () => copyText(model, 'Model name') : null),
      m.models.length > 1 ? h('div', { class: 'step-note' }, `Other models here: ${m.models.slice(1).join(', ')}`) : null,
      button({
        label: 'Copy all', variant: 'tonal', icon: 'content_copy',
        onClick: () => copyText(`${tr('Address')}: ${m.address}\n${tr('Key')}: ${m.token}\n${tr('Model')}: ${model || '—'}`),
      }),
      m.kind === 'script' ? h('pre', { class: 'code mono' }, env) : null,
      m.kind === 'script' ? button({ label: 'Copy environment variables', variant: 'text', onClick: () => copyText(env, 'Environment variables') }) : null,
      h('p', { class: 'warn-text' }, icon('warning'), 'The key is shown only once. Copy it before you leave this page.')));
  }

  function fillThird() {
    const m = made, li = m.li3;
    let body;
    if (m.connected) {
      li.className = 'step-done';
      body = [
        h('div', { class: 'step-title' }, icon('check_circle'), 'Connected'),
        h('div', { class: 'step-note' }, `${m.name} has used this computer's AI.`),
      ];
    } else if (m.removed) {
      li.className = '';
      body = [h('div', { class: 'step-title' }, 'This key was removed')];
    } else {
      li.className = '';
      body = [
        h('div', { class: 'step-title' }, 'Waiting for it to connect…'),
        loadingIndicator(24, 'Waiting'),
        h('div', { class: 'step-note' }, 'Send one message from the program over there. This line changes by itself.'),
      ];
    }
    mount(li, h('div', { class: 'step-body' }, body));
  }

  function renderB() {
    stopTimer();
    view = 'B';
    made.li3 = h('li', {});
    fillThird();
    mount(el,
      h('ol', { class: 'connect-guide' }, stepOne(made), stepTwo(made), made.li3),
      button({
        label: 'Connect another device', variant: 'tonal', icon: 'add',
        onClick: async () => {
          if (!made.connected) {
            const ok = await confirmDialog('Leave this key?', 'The key will not be shown again. The device stays in the list below, and you can remove it there.', 'Leave');
            if (!ok) return;
          }
          renderA();
        },
      }));
    startTimer();
  }

  function update() {
    if (view === 'A') return updateA();
    if (!made || made.connected || made.removed) return stopTimer();
    startTimer();
  }

  renderA();

  return { el, update, unsaved: () => view === 'B' && !!made && !made.connected && !made.removed };
}

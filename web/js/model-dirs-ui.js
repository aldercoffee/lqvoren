// Editor for the list of folders where model files are looked for (the first one receives downloads).
// Drafted by the local Qwen4-35B-A3B, reviewed and tested by Claude.
import { h, mount, icon, button, iconButton, chip, textField, snackbar, confirmDialog, fmt } from './ui.js';
import { api } from './api.js';
import { store, reloadModels } from './store.js';

export function modelDirsEditor() {
  const listBox = h('div', { class: 'model-dirs-list' });
  const hint = h('div', { class: 'model-dirs-hint small', 'aria-live': 'polite' });

  const addBtn = button({
    label: 'Add',
    icon: 'add',
    variant: 'filled',
    onClick: () => add(),
    disabled: true,
  });
  const addField = textField({
    label: 'Add a folder',
    placeholder: 'D:\\Models',
    mono: true,
    onInput: (value) => onInput(value),
  });
  addField.input.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') {
      ev.preventDefault();
      add();
    }
  });

  const root = h('div', { class: 'model-dirs' },
    h('b', {}, 'Models folders'),
    h('div', { class: 'muted small' }, 'lqvoren looks for models in all of these folders and their sub-folders.'),
    listBox,
    h('div', { class: 'model-dirs-add' }, addField, addBtn),
    hint);

  // The list is drawn on its own, so what is typed in the field is never lost.
  function drawList() {
    const dirs = store.settings.models_dirs;
    mount(listBox, ...dirs.map((path, i) => row(path, i, dirs.length)));
  }

  function row(path, i, total) {
    const first = i === 0;
    return h('div', { class: 'model-dir' },
      h('div', { class: 'model-dir-text' }, h('span', { class: 'mono small' }, path),
        first ? chip('Downloads go here', { tone: 'neutral', icon: 'download' }) : null),
      iconButton({ icon: 'folder_open', label: 'Open folder', onClick: () => open(i) }),
      first ? null : iconButton({
        icon: 'download',
        label: 'Download new models here',
        onClick: () => act('first', path),
      }),
      iconButton({
        icon: 'close',
        label: 'Remove from the list',
        disabled: total < 2,
        onClick: () => askRemove(path),
      }));
  }

  function open(i) {
    api.post('/api/open', { what: 'models:' + i }).catch((e) => snackbar(e.message, { error: true }));
  }

  async function askRemove(path) {
    const ok = await confirmDialog('Remove this folder from the list?',
      'lqvoren stops looking there. The folder and the files in it are not deleted.', 'Remove');
    if (ok) act('remove', path);
  }

  async function act(action, path) {
    try {
      const r = await api.post('/api/models-dirs', { action, path });
      store.settings = r.settings;
      drawList();
      reloadModels(true);
    } catch (e) {
      snackbar(e.message, { error: true });
    }
  }

  // --- Adding a folder -------------------------------------------------
  let timer = 0;
  let seq = 0; // a slower earlier check must not overwrite a newer one
  let busy = false;

  function onInput(value) {
    const text = value.trim();
    addBtn.disabled = text === '' || busy;
    clearTimeout(timer);
    if (text === '') {
      seq++; // drop a pending answer
      mount(hint);
      return;
    }
    timer = setTimeout(() => check(text), 300);
  }

  async function check(text) {
    const my = ++seq;
    let r;
    try {
      r = await api.get('/api/setup/models-dir?path=' + encodeURIComponent(text));
    } catch (e) {
      if (my === seq) mount(hint, line('error', e.message, 'small error-text'));
      return;
    }
    if (my !== seq) return;
    if (!r.ok) {
      mount(hint, line('error', r.message, 'small error-text'));
    } else if (!r.exists) {
      mount(hint, line('check_circle', 'This folder will be created', 'small'));
    } else {
      const parts = ['Folder exists'];
      if (r.free !== null) parts.push(`${fmt.size(r.free)} free on this drive`);
      if (r.packs > 0) parts.push(`${r.packs} model packs inside`);
      mount(hint, line('check_circle', parts.join(' · '), 'small'));
    }
  }

  function line(iconName, text, cls) {
    return h('span', { class: cls }, icon(iconName), text);
  }

  async function add() {
    const text = addField.input.value.trim();
    if (!text || busy) return;
    busy = true;
    addBtn.disabled = true;
    try {
      const r = await api.post('/api/models-dirs', { action: 'add', path: text });
      store.settings = r.settings;
      drawList();
      reloadModels(true);
      addField.input.value = '';
      clearTimeout(timer);
      seq++;
      mount(hint);
      snackbar('Folder added');
    } catch (e) {
      snackbar(e.message, { error: true });
    } finally {
      busy = false;
      addBtn.disabled = addField.input.value.trim() === '';
    }
  }

  drawList();
  return root;
}

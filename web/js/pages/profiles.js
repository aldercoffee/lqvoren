// Profiles: list of profiles and the full editor, with the live config preview (JSON and command line).
import { h, mount, icon, button, card, chip, snackbar, confirmDialog, textField, selectField, switchEl, copyText, fmt,
  iconButton, dialog, slideMarker } from '../ui.js';
import { api } from '../api.js';
import { store, on, reloadProfiles, saveProfile, activate, modelByPath, modelArch, paramDef } from '../store.js';
import { paramGroups, estimateView, getValue, setValue, restoreDefaults } from '../profile-edit.js';
import { paramRow } from '../params-ui.js';
import { followJob } from '../jobs-ui.js';
import { current, go } from '../router.js';
import { engineBar, isService, loadBackends, chooseEngine } from '../service-ui.js';
import { engineSections } from '../engine-params-ui.js';
import { tr } from '../i18n.js';

export function profilesPage(root) {
  let selId = current().params.id || store.activeId || store.profiles[0]?.id;
  let work = null;           // the working copy being edited
  let backends = [];         // the engines the user can choose (Basalt and the backend plugins that are on)
  loadBackends(true).then(b => { backends = b; if (work) renderEditor(); });
  let saved = '';            // JSON of the last saved state
  const listEl = h('nav', { class: 'profile-list', 'aria-label': 'Profile list' });
  const editor = h('div', { class: 'profile-editor' });
  const preview = h('aside', { class: 'preview-pane', 'aria-label': 'Config preview' });
  const est = estimateView();
  mount(root, h('div', { class: 'page page-profiles' },
    h('div', { class: 'page-title-row' }, h('h1', { class: 'display' }, 'Profiles'),
      h('div', { class: 'title-actions' },
        button({ label: 'New profile', icon: 'add', variant: 'filled', onClick: createNew }),
        button({ label: 'Import', icon: 'upload', variant: 'tonal', onClick: importProfiles }),
        button({ label: 'Export all', icon: 'download', variant: 'text', onClick: () => exportProfiles() }))),
    h('div', { class: 'profiles-layout' }, listEl, h('div', { class: 'editor-wrap' }, editor, preview))));

  const isDirty = () => work && JSON.stringify(work) !== saved;

  function renderList() {
    mount(listEl, store.profiles.map(p => {
      const m = modelByPath(p.models[0]?.path);
      return h('button', {
        class: `profile-item${p.id === selId ? ' selected' : ''}`, type: 'button', 'aria-current': p.id === selId ? 'true' : undefined,
        onclick: () => select(p.id),
      }, h('span', { class: 'pi-name' }, p.name, p.id === store.activeId ? chip('Current', { tone: 'primary' }) : null),
      h('span', { class: 'pi-sub' }, m ? m.name : 'No model', p.models.length > 1 ? ` +${p.models.length - 1}` : '',
        ' · ', fmt.ctx((p.models[0]?.params || {})['max-context'] || 8192), p.lan ? ' · LAN' : ''));
    }));
    slideMarker({ host: listEl, key: 'profile-list', target: () => listEl.querySelector('.profile-item.selected'), cls: 'profile-mark' });
  }

  async function select(id) {
    if (isDirty() && !(await confirmDialog('Discard unsaved changes?', `"${work.name}" has unsaved changes.`, 'Discard changes', true))) return;
    selId = id;
    load();
    renderList();
  }

  function load() {
    const p = store.profiles.find(x => x.id === selId) || store.profiles[0];
    if (!p) { mount(editor, h('p', {}, 'No profiles')); return; }
    selId = p.id;
    work = structuredClone(p);
    saved = JSON.stringify(work);
    renderEditor();
  }

  function touched({ rerender = false } = {}) {
    updateSaveState();
    schedulePreview();
    est.update(work);
    if (rerender) renderEditor();
  }

  // ------------------------------------------------------------ editor
  let saveBtn;
  function updateSaveState() {
    if (!saveBtn) return;
    const d = isDirty();
    saveBtn.disabled = !d;
    editor.querySelector('.dirty-dot')?.toggleAttribute('hidden', !d);
  }

  function renderEditor() {
    saveBtn = button({ label: 'Save', icon: 'save', variant: 'filled', onClick: save });
    const head = card(null, { cls: 'editor-head' },
      h('div', { class: 'editor-head-row' },
        // the built-in profile keeps its name (the one the interface translates); a field's value is not translated by itself
        textField({ label: 'Profile name', value: work.builtin ? tr(work.name) : work.name, readonly: !!work.builtin, onInput: v => { work.name = v; updateSaveState(); } }),
        h('span', { class: 'dirty-dot', hidden: true, title: 'Unsaved changes' }, icon('edit'), 'Unsaved'),
        h('div', { class: 'editor-actions' }, saveBtn,
          button({ label: work.id === store.activeId ? 'Current profile' : 'Make current', icon: 'radio_button_checked', variant: 'tonal', disabled: work.id === store.activeId,
            onClick: async () => { await save(); await activate(work.id); renderList(); renderEditor(); } }),
          button({ label: 'Restore defaults', icon: 'restart_alt', variant: 'text', onClick: async () => { if (await restoreDefaults(work)) touched({ rerender: true }); } }),
          iconButton({ icon: 'content_copy', label: 'Duplicate profile', onClick: duplicate }),
          iconButton({ icon: 'download', label: 'Export this profile', onClick: () => exportProfiles([work.id]) }),
          iconButton({ icon: 'delete', label: work.builtin ? 'The Default profile cannot be deleted' : 'Delete profile', disabled: !!work.builtin, onClick: remove }))),
      textField({ label: 'Description', value: work.builtin ? tr(work.description) : work.description, onInput: v => { work.description = v; updateSaveState(); } }));
    const bar = engineBar(async id => { if (await chooseEngine(work, id, backends)) touched({ rerender: true }); });
    bar.sync(work, backends);
    mount(editor, head, bar, ...(isService(work) ? [...engineSections(work, backends, {
      current: () => work, port: null, onChange: o => { if (!o?.live) touched(); }, onReset: () => touched({ rerender: true }),
    }), networkCard()]
      : [modelsCard(), networkCard(), ...paramGroups(work, { current: () => work, onChange: (d, v, o) => touched() }).filter(Boolean),
        extraCard(), card('VRAM estimate', { icon: 'memory' }, est), toolsCard()]));
    updateSaveState();
    schedulePreview(true);
    est.update(work, { immediate: true });
  }

  function modelsCard() {
    const rows = work.models.map((m, i) => {
      const info = modelByPath(m.path);
      const a = modelArch(info);
      const perModel = ['alias', 'max-context', 'kv', 'vision'].map(paramDef);
      return h('div', { class: `route-row${i === 0 ? ' main' : ''}` },
        h('div', { class: 'route-title' }, icon(i === 0 ? 'star' : 'route'),
          h('div', {}, h('div', { class: 'route-name' }, info ? info.name : m.path), h('div', { class: 'muted small' }, info ? `${info.arch_label} · ${fmt.gib(info.size)}` : 'File not found')),
          h('span', { class: 'param-spacer' }),
          i > 0 ? button({ label: 'Make main model', variant: 'text', icon: 'star', onClick: () => { work.models.unshift(...work.models.splice(i, 1)); touched({ rerender: true }); } }) : null,
          iconButton({ icon: 'close', label: 'Remove from profile', onClick: () => { work.models.splice(i, 1); touched({ rerender: true }); } })),
        i > 0 ? h('div', { class: 'param-grid compact' }, perModel.map(d => paramRow(d, getValue(work, d, i), {
          arch: a, model: info, compact: true, onChange: v => { setValue(work, d, v, i); touched(); },
        }))) : h('p', { class: 'muted small' }, 'The main model parameters are edited in the groups below.'));
    });
    const add = h('div', { class: 'route-add' }, selectField({
      label: work.models.length ? 'Add another model (multi-model routing)' : 'Choose a model', value: '',
      options: [{ value: '', label: '(choose)' }, ...store.models.filter(m => !work.models.some(x => x.path.toLowerCase() === m.path.toLowerCase()))
        .map(m => ({ value: m.path, label: `${m.name} · ${m.arch_label}` }))],
      onChange: p => { if (!p) return; const info = modelByPath(p); work.models.push({ path: p, params: work.models.length ? { alias: info.name.replace(/\s+/g, '-') } : {} }); touched({ rerender: true }); },
    }));
    return card('Models', { icon: 'deployed_code', subtitle: work.models.length > 1 ? 'Multi-model routing: one port, the request model field picks the model, only one loaded at a time' : 'The first one is the main model' },
      rows, add,
      work.models.length > 1 ? h('p', { class: 'muted small' }, icon('info'), 'Keeping the unloaded model in RAM (model-cache-mib) is supported only on Linux; on Windows every switch reloads from disk. Use the API page "Preload" to switch ahead of time.') : null);
  }

  function networkCard() {
    const port = textField({ label: 'Port', type: 'number', value: work.server?.port ?? '', min: 1024, max: 65535,
      onChange: v => { work.server = { ...work.server, port: Number(v) || undefined }; touched(); } });
    const lan = switchEl({ checked: work.lan, label: 'LAN access', description: 'Listen on 0.0.0.0 to let devices on the same network in; a key is generated automatically and passed with --api-key-file',
      onChange: c => { work.lan = c; touched(); } });
    return card('Port & access', { icon: 'settings_ethernet' }, h('div', { class: 'param-grid' }, h('div', { class: 'param' }, port), h('div', { class: 'param param-wide' }, lan)));
  }

  function extraCard() {
    const ta = h('textarea', { class: 'code-input mono', rows: 4, spellcheck: 'false', 'aria-label': 'Extra engine parameters (JSON)' });
    ta.value = Object.keys(work.extra || {}).length ? JSON.stringify(work.extra, null, 2) : '';
    const err = h('div', { class: 'tf-support' });
    ta.addEventListener('input', () => {
      const txt = ta.value.trim();
      if (!txt) { work.extra = {}; err.textContent = ''; touched(); return; }
      try {
        const v = JSON.parse(txt);
        if (typeof v !== 'object' || Array.isArray(v)) throw new Error('Must be a JSON object');
        work.extra = v; err.textContent = ''; touched();
      } catch (e) { err.textContent = 'Invalid JSON: ' + e.message; }
    });
    return h('details', { class: 'card group-collapse' }, h('summary', { class: 'card-head' }, icon('data_object', 'card-icon'),
      h('div', { class: 'card-titles' }, h('h3', { class: 'card-title' }, 'Extra engine parameters'), h('div', { class: 'card-sub' }, 'Engine parameters not on the panel, written as in the config file: {"adapt-every": 1}')),
      icon('expand_more', 'adv-chev')), h('div', { class: 'pad' }, ta, err));
  }

  function toolsCard() {
    return card('Tuning & tests', { icon: 'science', subtitle: 'Stop the engine first (it needs the VRAM to itself)' },
      h('div', { class: 'tool-row' },
        h('div', {}, h('b', {}, 'Auto-tune'), h('p', { class: 'muted small' }, "Run basalt-probe: measures this machine's rate and cold-start speed and suggests values (CPU expert threads, adaptive parameters, etc.), one click to apply to this profile. Takes a few minutes.")),
        button({ label: 'Start tuning', icon: 'auto_fix_high', variant: 'tonal', onClick: runProbe })),
      h('div', { class: 'tool-row' },
        h('div', {}, h('b', {}, 'Benchmark'), h('p', { class: 'muted small' }, "Run basalt-bench's conv / struct / prose decode tests; results are saved so you can compare parameters.")),
        button({ label: 'Start test', icon: 'speed', variant: 'tonal', onClick: runBench })));
  }

  async function runProbe() {
    if (isDirty()) await save();
    let job;
    try { job = await api.post('/api/probe', { profile_id: work.id }); } catch (e) { return snackbar(e.message, { error: true }); }
    followJob(job, { title: 'Auto-tuning (basalt-probe)', onDone: (j, extra) => {
      const sugg = j.result?.suggestions || {};
      const keys = Object.keys(sugg);
      if (!keys.length) { extra.append(h('p', {}, j.state === 'done' ? 'The probe gave no better suggestion than the defaults: the default settings are already right.' : '')); return; }
      extra.append(h('h4', {}, 'Suggested value'), h('dl', { class: 'facts' }, keys.map(k => [h('dt', { class: 'mono' }, '--' + k), h('dd', { class: 'mono' }, sugg[k])])),
        button({ label: 'Apply to this profile', icon: 'done_all', variant: 'filled', onClick: async () => {
          const r = await api.post('/api/probe/apply', { profile_id: work.id, suggestions: sugg });
          await reloadProfiles(); load(); renderList();
          snackbar(`Applied ${keys.length} suggestions to "${r.profile.name}"`);
        } }));
    } });
  }

  async function runBench() {
    if (isDirty()) await save();
    let job;
    try { job = await api.post('/api/bench', { profile_id: work.id }); } catch (e) { return snackbar(e.message, { error: true }); }
    followJob(job, { title: 'Benchmark (basalt-bench)', onDone: (j, extra) => {
      const r = j.result?.rates || {};
      if (Object.keys(r).length) extra.append(h('dl', { class: 'facts' }, Object.entries(r).map(([k, v]) => [h('dt', {}, k), h('dd', { class: 'tnum' }, `${v} tok/s`)])));
      if (j.result?.file) extra.append(h('p', { class: 'muted small' }, `Result saved: data/runs/${j.result.file} (Settings → Test records)`));
    } });
  }

  // ------------------------------------------------------------ preview
  let pvTimer = 0, pvSeq = 0;
  function schedulePreview(now = false) {
    clearTimeout(pvTimer);
    pvTimer = setTimeout(() => renderPreview(false), now ? 0 : 250);
  }

  async function renderPreview(deep) {
    const my = ++pvSeq;
    let r;
    try { r = await api.post('/api/preview', { profile: work, deep }); } catch (e) { mount(preview, h('p', { class: 'error-text' }, e.message)); return; }
    if (my !== pvSeq) return;
    markFields(r.errors);
    mount(preview,
      h('div', { class: 'pv-head' }, h('h3', {}, 'Config preview'),
        r.ok ? chip('Ready to start', { icon: 'check_circle', tone: 'primary' }) : chip(`${r.errors.length} errors`, { icon: 'error', tone: 'error' }),
        r.port_free === false ? chip(`Port ${r.port} is in use`, { icon: 'warning', tone: 'error' }) : null),
      r.errors.length ? h('ul', { class: 'issues errors' }, r.errors.map(e => h('li', {}, icon('error'), h('span', {}, e.message), h('code', {}, e.field)))) : null,
      r.warnings.length ? h('ul', { class: 'issues warnings' }, r.warnings.map(e => h('li', {}, icon('warning'), h('span', {}, e.message)))) : null,
      r.basalt_check ? h('p', { class: r.basalt_check.ok ? 'ok-text' : 'error-text' }, icon(r.basalt_check.ok ? 'verified' : 'error'),
        r.basalt_check.skipped || (r.basalt_check.ok ? "Basalt's own config check passed" : r.basalt_check.error)) : null,
      isService(work) ? h('pre', { class: 'code mono wrap' }, r.config_text) : null,
      isService(work) ? null : h('div', { class: 'pv-block' }, h('div', { class: 'pv-label' }, 'basalt_config.json', iconButton({ icon: 'content_copy', label: 'Copy JSON', onClick: () => copyText(r.config_text, 'JSON') })),
        h('pre', { class: 'code mono' }, r.config_text)),
      isService(work) ? null : h('div', { class: 'pv-block' }, h('div', { class: 'pv-label' }, 'Command line', iconButton({ icon: 'content_copy', label: 'Copy command line', onClick: () => copyText(r.cmdline, 'Command line') })),
        h('pre', { class: 'code mono wrap' }, r.cmdline)),
      isService(work) ? null : h('p', { class: 'muted small' }, 'api-key is passed only through the command line (--api-key-file), never written into the config file. Model paths are always absolute.'),
      isService(work) ? null : button({ label: 'Check with Basalt itself', icon: 'fact_check', variant: 'tonal', onClick: () => renderPreview(true) }));
  }

  function markFields(errors) {
    editor.querySelectorAll('.param.has-error').forEach(el => el.classList.remove('has-error'));
    for (const e of errors) {
      const key = e.field.split('.').pop();
      editor.querySelectorAll(`.param[data-key="${CSS.escape(key)}"]`).forEach(el => el.classList.add('has-error'));
    }
  }

  // ------------------------------------------------------------ actions
  async function save() {
    try {
      const s = await saveProfile(work);
      work = structuredClone(s);
      saved = JSON.stringify(work);
      updateSaveState();
      renderList();
      snackbar('Saved');
    } catch (e) { snackbar('Save failed: ' + e.message, { error: true }); }
  }

  async function createNew() {
    if (isDirty() && !(await confirmDialog('Discard unsaved changes?', `"${work.name}" has unsaved changes.`, 'Discard changes', true))) return;
    const base = store.models[0];
    const p = await api.post('/api/profiles', { name: 'New profile', profile: { models: base ? [{ path: base.path, params: {} }] : [], server: { port: store.schema.default_port } } });
    await reloadProfiles();
    selId = p.id; load(); renderList();
  }

  async function duplicate() {
    if (isDirty()) await save();
    const p = await api.post(`/api/profiles/${work.id}/duplicate`);
    await reloadProfiles();
    selId = p.id; load(); renderList();
    snackbar('Copied');
  }

  async function remove() {
    if (!(await confirmDialog('Delete this profile?', `Delete "${work.name}". This action can't be undone.`, 'Delete', true))) return;
    try {
      await api.del(`/api/profiles/${work.id}`);
      await reloadProfiles();
      selId = store.activeId; work = null; load(); renderList();
    } catch (e) { snackbar(e.message, { error: true }); }
  }

  async function exportProfiles(ids) {
    const data = await api.get('/api/profiles-export' + (ids ? `?ids=${ids.join(',')}` : ''));
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    const a = h('a', { href: URL.createObjectURL(blob), download: ids && ids.length === 1 ? `lqvoren-profile-${work.name}.json` : 'lqvoren-profiles.json' });
    document.body.appendChild(a); a.click(); a.remove();
  }

  async function importProfiles() {
    const inp = h('input', { type: 'file', accept: '.json,application/json', style: { display: 'none' } });
    inp.addEventListener('change', async () => {
      const f = inp.files[0];
      if (!f) return;
      try {
        const r = await api.post('/api/profiles-import', JSON.parse(await f.text()));
        await reloadProfiles();
        selId = r.imported[0].id; load(); renderList();
        snackbar(`Imported ${r.imported.length} profiles`);
      } catch (e) { snackbar('Import failed: ' + e.message, { error: true }); }
    });
    document.body.appendChild(inp); inp.click(); inp.remove();
  }

  const onKey = e => { if ((e.ctrlKey || e.metaKey) && e.key === 's') { e.preventDefault(); if (isDirty()) save(); } };
  document.addEventListener('keydown', onKey);
  const beforeUnload = e => { if (isDirty()) { e.preventDefault(); e.returnValue = ''; } };
  window.addEventListener('beforeunload', beforeUnload);

  renderList();
  load();
  const offs = [on('profiles', () => { renderList(); }), on('models', () => { if (!isDirty()) load(); })];
  const dispose = () => { offs.forEach(f => f()); document.removeEventListener('keydown', onKey); window.removeEventListener('beforeunload', beforeUnload); };
  dispose.canLeave = async () => !isDirty() || await confirmDialog('Leave this page?', `"${work.name}" has unsaved changes; leaving will discard them.`, 'Leave', true);
  return dispose;
}

// Models: the .basalt files found in the model folders, what each supports, and using one in a profile.
import { h, mount, icon, button, card, chip, snackbar, fmt, loadingIndicator, dialog, textField, wavyProgress } from '../ui.js';
import { api, stream } from '../api.js';
import { store, on, reloadModels, activeProfile, saveProfile, modelArch, activate } from '../store.js';
import { SHAPES } from '../shapes.js';
import { go } from '../router.js';
import { withMainModel } from '../lib/mainmodel.js';
import { downloadsSection } from '../downloads-ui.js';

const KV_SOURCE = { engine: 'Asked the engine', docs: 'Engine docs', builtin: 'Built-in list' };

export function modelsPage(root) {
  const list = h('div', { class: 'model-list' });
  const page = h('div', { class: 'page page-models' },
    h('div', { class: 'page-title-row' }, h('h1', { class: 'display' }, 'Models'),
      h('div', { class: 'title-actions' },
        button({ label: 'Rescan', icon: 'refresh', variant: 'tonal', onClick: async () => { mount(list, h('div', { class: 'center-pad' }, loadingIndicator())); await reloadModels(true); } }),
        button({ label: 'Open models folder', icon: 'folder_open', variant: 'text', onClick: () => api.post('/api/open', { what: 'models:0' }).catch(e => snackbar(e.message, { error: true })) }))),
    h('p', { class: 'page-lead' }, 'Scans the model folders from Settings (one level of subfolders included). Listed here are Basalt model packs (.basalt), with only the options the engine and the model support; other engines choose their model files on the Run page.'),
    list, downloadsSection());
  mount(root, page);

  function render() {
    const prof = activeProfile();
    const inProfile = new Set((prof?.models || []).map(m => m.path.toLowerCase()));
    const items = store.models.map(m => modelCard(m, prof, inProfile.has(m.path.toLowerCase())));
    const empty = !store.models.length ? h('div', { class: 'empty' }, h('div', { class: 'empty-shape', style: { clipPath: SHAPES.clover4 } }),
      h('h3', {}, 'No .basalt model packs found'), h('p', {}, `Model directories: ${store.settings.models_dirs.join(', ')}`),
      button({ label: 'Change models folder', icon: 'settings', variant: 'tonal', onClick: () => go('settings') })) : null;
    const others = store.otherFiles.length ? card('Other model files', { icon: 'draft', subtitle: 'Not Basalt packs: an engine that reads them (chosen for a profile on the Run page) can use them, or convert them to .basalt for Basalt' },
      h('ul', { class: 'plain-list' }, store.otherFiles.map(f => h('li', {}, icon('draft'), f.file, h('span', { class: 'muted' }, ` · ${fmt.gib(f.size)}`))))) : null;
    const missing = store.missingDirs.length ? h('p', { class: 'warn-text' }, icon('warning'), 'Directories not found: ' + store.missingDirs.join(', ')) : null;
    mount(list, missing, empty, ...items, others);
  }

  function modelCard(m, prof, used) {
    const a = modelArch(m);
    const isMain = prof?.models?.[0]?.path?.toLowerCase() === m.path.toLowerCase();
    const unread = !!m.error && !m.arch;                          // nothing of the file's contents is known
    const facts = [
      ['Architecture', `${m.arch_label}${m.arch ? ` (${m.arch})` : ''}`],
      ['Size', fmt.gib(m.size)],
      m.expert_total ? ['Experts', `${m.layers} layers · ${m.experts_per_layer} per layer (${m.experts_used} used each time) · ${fmt.int(m.expert_total)} total`] : ['Type', unread ? '—' : 'Dense model'],
      m.experts_bytes ? ['Expert weights', fmt.gib(m.experts_bytes)] : null,
      ['Max context', a ? fmt.int(a.ctx_max) : (m.context_length ? fmt.int(m.context_length) : '—')],
      ['KV precision', a?.kv?.length ? a.kv.join(' / ') + (a.kv_default ? ` (default ${a.kv_default})` : '') : '—'],
      a?.kv?.length ? ['Where the KV list is from', KV_SOURCE[m.options?.kv_source] || KV_SOURCE.builtin] : null,
      ['Image input', m.has_vision ? (a?.vision || []).filter(v => v !== 'off').join(' / ') || 'Vision projection' : (unread ? '—' : 'None')],
      ['Concurrency limit', a ? String(a.parallel_max) : '—'],
      m.sampling && Object.keys(m.sampling).length ? ['Default sampling', Object.entries(m.sampling).map(([k, v]) => `${k}=${v}`).join(', ')] : null,
      m.calibration ? ['Measured', `VRAM estimate calibrated from a run at ${fmt.time(m.calibration.at)}`] : null,
      ['File', m.path],
    ].filter(Boolean);
    return card(m.name, {
      icon: 'deployed_code', cls: `model-card${m.error ? ' has-error' : ''}`,
      subtitle: h('span', { class: 'chips' }, chip(m.arch_label, { tone: m.arch_known ? 'primary' : 'neutral' }),
        m.has_vision ? chip('Vision', { icon: 'image' }) : null, isMain ? chip('Main model of the current profile', { icon: 'star', tone: 'tertiary' }) : (used ? chip('In the current profile', { icon: 'route' }) : null)),
      actions: [
        isMain ? null : button({ label: 'Used by the current profile', icon: 'check', variant: 'filled', disabled: !!m.error, onClick: () => useModel(m) }),
        !used && prof?.models?.length ? button({ label: 'Add to routing', icon: 'add_link', variant: 'tonal', disabled: !!m.error, onClick: () => addRoute(m) }) : null,
        button({ label: 'Check', icon: 'verified_user', variant: 'text', onClick: () => verify(m) }),
      ],
    },
    m.error ? h('p', { class: 'error-text' }, icon('error'), m.error) : null,
    h('dl', { class: 'facts' }, facts.map(([k, v]) => [h('dt', {}, k), h('dd', { class: k === 'File' ? 'mono small' : '' }, v)])));
  }

  async function useModel(m) {
    const prof = structuredClone(activeProfile());
    prof.models = withMainModel(prof.models, m, modelArch(m));
    await saveProfile(prof);
    snackbar(`Profile "${prof.name}" now uses ${m.name}`);
    render();
  }

  async function addRoute(m) {
    const prof = structuredClone(activeProfile());
    prof.models.push({ path: m.path, params: { alias: m.name.replace(/\s+/g, '-') } });
    await saveProfile(prof);
    snackbar(`Added ${m.name} to the multi-model routing for "${prof.name}"; the same port switches by the model field in the request`, { action: 'View', onAction: () => go('profiles', { id: prof.id }) });
    render();
  }

  async function verify(m) {
    const field = textField({ label: 'Expected SHA-256 (optional)', mono: true, placeholder: "Paste the hash from the model's release page" });
    const ok = await dialog({ title: `Verify ${m.file}`, icon: 'verified_user',
      body: h('div', {}, h('p', {}, `Computing the SHA-256 of the whole file (${fmt.gib(m.size)}) takes about a minute or two.`), field),
      actions: [{ label: 'Cancel', value: false }, { label: 'Start checking', value: true, variant: 'filled' }] });
    if (!ok) return;
    let job;
    try { job = await api.post('/api/models/verify', { path: m.path, sha256: field.input.value.trim() }); } catch (e) { return snackbar(e.message, { error: true }); }
    const wave = wavyProgress(0, 'Check progress');
    const text = h('p', { class: 'mono small' }, 'Computing…');
    const dlg = dialog({ title: `Verify ${m.file}`, icon: 'verified_user', body: h('div', {}, wave, text),
      actions: [{ label: 'Close', value: true }] });
    const s = stream(`/api/jobs/${job.id}/stream`, {
      job: j => { wave.set(j.progress ?? null); },
      end: j => {
        s.close();
        wave.set(1);
        if (j.state !== 'done') { text.textContent = j.error || j.state; return; }
        const r = j.result;
        text.textContent = `SHA-256 ${r.sha256}` + (r.expected ? (r.match ? '\n✓ Matches expected' : '\n✗ Does not match expected: the file may be corrupt or a different version') : '');
        text.className = 'mono small ' + (r.match === false ? 'error-text' : '');
      },
    });
    await dlg;
    s.close();
  }

  render();
  const off = on('models', render);
  const off2 = on('profiles', render);
  return () => { off(); off2(); };
}

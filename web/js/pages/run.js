// Run (home): the status card, the common parameters of the current profile, the VRAM estimate and the floating
// toolbar of quick actions.
import { h, mount, remount, icon, button, splitButton, buttonGroup, selectField, snackbar, confirmDialog, copyText, card, chip,
  wavyProgress, fmt, iconButton } from '../ui.js';
import { api } from '../api.js';
import { tr, locale } from '../i18n.js';
import { store, on, activeProfile, activate, saveProfile, modelByPath, modelArch, reloadProfiles, currentVersion } from '../store.js';
import { paramGroups, estimateView, restoreDefaults } from '../profile-edit.js';
import { flyButton, ignite, fizzle } from '../fx.js';
import { machinePanel } from '../machine-ui.js';
import { statePill } from '../state-pill.js';
import { showDiagnostics } from '../diagnostics-ui.js';
import { engineBar, isService, loadBackends, chooseEngine, engineReady, engineName, isLaunched } from '../service-ui.js';
import { engineSections, portParam, engineEstimateView, serviceCheckView } from '../engine-params-ui.js';
import { SHAPES, STATE_SHAPE } from '../shapes.js';
import { wordmark } from '../brand.js';
import { t } from '../strings.js';
import { go } from '../router.js';
import { withMainModel } from '../lib/mainmodel.js';
import { askGpuUnsupported } from '../gpu-support-ui.js';
import { PHASE } from './monitor.js';
import { menu } from '../ui.js';

const COMMON = ['max-context', 'kv', 'parallel', 'vision', 'reasoning-effort', 'gpu', 'gpu-mode', 'gpu-share', 'vram-reserve-mib',
  'pool-workers', 'drafter'];
const LIVE = ['starting', 'loading', 'running', 'busy', 'unloaded'];

export function runPage(root) {
  let prof = structuredClone(activeProfile());
  let backends = [];
  loadBackends(true).then(b => { backends = b; renderParams(); renderStatus(); updateSide({ immediate: true }); });
  let dirty = false, saveTimer = 0;
  const est = estimateView();
  const statusCard = h('section', { class: 'status-card', 'aria-live': 'polite' });
  const paramsHost = h('div', { class: 'run-params' });
  const switcher = h('div', { class: 'profile-switch' });
  const engines = engineBar(id => switchEngine(id));
  const pending = h('div', { class: 'pending-banner', hidden: true });
  const toolbar = h('div', { class: 'fab-toolbar', role: 'toolbar', 'aria-label': 'Quick actions' });
  let wave = null;
  let guardState = (store.status || {}).state, guardUntil = 0;
  let pendingStart = false, pendingTimer = 0, flying = false;   // Start was clicked, the backend has not caught up / the button is still in the air

  // persistent parts of the status card: each is rebuilt only when what it shows changes, so a button is never
  // replaced under the pointer and keyboard focus stays put
  const machine = machinePanel();
  const pill = statePill();
  const chipsHost = h('span', { class: 'status-chips' });
  const slots = {};
  for (const k of ['top', 'model', 'sub', 'progress', 'metrics', 'note', 'actions']) slots[k] = h('div', { class: 'slot' });
  slots.top.append(h('div', { class: 'status-top' }, pill, chipsHost));
  statusCard.append(
    h('div', { class: 'status-glow', 'aria-hidden': 'true' }),
    h('div', { class: 'status-surface', 'aria-hidden': 'true' }, h('div', { class: 'status-shape' })),
    h('div', { class: 'status-content' }, ...Object.values(slots), machine));
  let pctEl = null;
  // The progress bar lives in a box that grows open and shuts again, so it never pops in or out of the card
  const progInner = h('div', { class: 'prog-inner' });
  const progBox = h('div', { class: 'prog-box', 'aria-hidden': 'true' }, progInner);
  slots.progress.append(progBox);
  let progOn = false, progTimer = 0;
  const setProgress = on => {
    if (on === progOn) return;
    progOn = on;
    clearTimeout(progTimer);
    if (on) {
      wave = wavyProgress(null, 'Model loading progress');
      pctEl = h('span', { class: 'status-pct tnum' });
      mount(progInner, h('div', { class: 'status-progress' }, wave, pctEl));
      progBox.removeAttribute('aria-hidden');
      void progBox.offsetWidth;                                  // the closed state must have been drawn once, or there is nothing to grow from
      progBox.classList.add('open');
    } else {
      progBox.classList.remove('open');
      progBox.setAttribute('aria-hidden', 'true');
      progTimer = setTimeout(() => { if (!progOn) { wave = null; mount(progInner, null); } }, 700);
    }
  };
  const patch = (name, key, build) => {
    const k = JSON.stringify(key);
    if (slots[name]._k === k) return;
    slots[name]._k = k;
    mount(slots[name], build());
  };

  // The side column: Basalt's memory estimate, a launched engine's estimate, or a service's connection check
  const side = h('div', { class: 'run-side' });
  const estCard = card(t.est.title, { icon: 'memory', cls: 'card-estimate', subtitle: 'Estimated live as you drag the context slider; corrected from the engine log after start' }, est);
  let sideKind = '', sideView = est;
  function renderSide() {
    const b = backends.find(x => x.id === prof?.backend);
    const kind = !prof || !isService(prof) ? 'basalt' : !b?.enabled ? 'none' : b.launch ? 'engine' : 'service';
    const key = kind === 'basalt' ? kind : `${kind}:${prof.backend}`;
    if (key === sideKind) return;
    sideKind = key;
    if (kind === 'basalt') { sideView = est; mount(side, estCard); return; }
    if (kind === 'none') { sideView = null; mount(side); return; }
    if (kind === 'engine') {
      sideView = engineEstimateView();
      mount(side, card(t.est.title, { icon: 'memory', cls: 'card-estimate', subtitle: 'Estimated from the model file; after starting, trust the engine log' }, sideView));
      return;
    }
    sideView = serviceCheckView(model => {
      (prof.external ||= {}).model = model;
      changed();
      renderParams();
    });
    mount(side, card('Connection check', { icon: 'hub', cls: 'card-estimate', subtitle: 'Does this address work right now' }, sideView));
  }
  const updateSide = opts => sideView?.update(prof, opts);
  const page = h('div', { class: 'page page-run' },
    h('div', { class: 'page-title-row' }, h('h1', { class: 'display' }, t.nav.run),
      h('a', { class: 'title-brand', href: '#about', 'aria-label': `About ${t.app.title}` }, wordmark(40, { halo: true }))),
    statusCard, switcher, engines, pending,
    h('div', { class: 'run-grid' }, paramsHost, side),
    toolbar);
  mount(root, page);

  // ------------------------------------------------------------ status card
  function renderStatus() {
    const s = store.status || { state: 'stopped' };
    // Right after a click the card already shows "starting" (and its progress bar) while the backend is still saving the
    // profile and spawning Basalt, so there is no dead stretch between the click and the first real news.
    let st = s.state;
    if (pendingStart) { if (st !== 'stopped' && st !== 'error') pendingStart = false; else st = 'starting'; }
    const liveState = store.live?.state;
    const realRunning = LIVE.includes(s.state) || s.state === 'stopping';
    const running = LIVE.includes(st) || st === 'stopping';
    const info = realRunning || s.state === 'error' ? (s.info || {}) : {};
    const main = isService(prof) ? (engineReady(prof, backends) ? { service: true } : null) : modelByPath(prof?.models?.[0]?.path);
    const launched = isLaunched(prof, backends);
    const cfgModel = launched ? prof.engines?.[prof.backend]?.model : null;
    const modelName = running && info.model_names?.length ? info.model_names.join(' · ')
      : (launched ? (prof.engines?.[prof.backend]?.alias || (cfgModel ? cfgModel.split(/[\\/]/).pop().replace(/\.gguf$/i, '') : t.run.noModel))
        : isService(prof) ? (prof.external?.model || 'External service') : main ? ((prof.models[0].params || {}).alias || main.name) : t.run.noModel);
    const ver = realRunning ? info.version_label : currentVersion()?.label;
    const port = realRunning ? info.port : prof?.server?.port;
    const lan = realRunning ? info.lan : prof?.lan;
    statusCard.className = `status-card state-${st}${flying ? ' fx-holding' : ''}`;
    statusCard.style.setProperty('--shape', SHAPES[STATE_SHAPE[st] || 'circle']);

    // the stop button appears where start was: ignore it for a moment so a double click does not stop at once
    // (running, busy and unloaded alternate on their own and show the same buttons: for the buttons that is one state)
    const actionState = st === 'busy' || st === 'unloaded' ? 'running' : st;
    if (actionState !== guardState) { guardState = actionState; guardUntil = Date.now() + 1500; setTimeout(renderStatus, 1600); }
    const guarded = Date.now() < guardUntil && st !== 'error' && st !== 'stopped';

    pill.set({ key: st, text: t.state[st] || st, icon: t.stateIcon[st] || 'help', shape: STATE_SHAPE[st] || 'circle' });
    // a running server is named after what was started, not after the engine being looked at in the profile
    const engineLabel = realRunning ? (s.info?.foreign || s.info?.virtual ? s.info.version_label : null)
      : isService(prof) ? engineName(prof, backends) : null;
    const chipKey = JSON.stringify([ver, port, lan, engineLabel]);
    if (chipsHost._k !== chipKey) {
      chipsHost._k = chipKey;
      mount(chipsHost,
        engineLabel ? chip(engineLabel, { icon: 'memory' }) : ver ? chip(`Basalt ${ver}`, { icon: 'deployed_code' }) : null,
        port ? chip(`${t.run.port} ${port}`, { icon: 'settings_ethernet' }) : null,
        chip(lan ? t.run.lan : t.run.local, { icon: lan ? 'lan' : 'lock', tone: lan ? 'tertiary' : 'neutral' }));
    }
    const models = (liveState?.models || []).map(m => ({ id: m.id, status: typeof m.status === 'object' ? m.status?.value : m.status }));
    const canManage = ['running', 'busy', 'unloaded', 'external'].includes(st) && models.length;
    engines.sync(prof, backends, st === 'external' || st === 'stopping');
    patch('model', [modelName, canManage, JSON.stringify(models)], () => h('div', { class: 'status-model-row' },
      h('h2', { class: 'status-model', 'data-text': modelName }, modelName),
      canManage ? iconButton({ icon: 'expand_circle_down', label: 'Model menu: load, unload, switch', onClick: e => modelMenu(e.currentTarget, models) }) : null));
    const phase = st === 'busy' ? liveState?.live?.phase : null;
    const detailText = phase ? (PHASE[phase] || phase) + (liveState.live.tok_s ? ` · ${liveState.live.tok_s.toFixed(1)} tok/s` : '') : (pendingStart ? 'Preparing to start …' : s.detail);
    const subText = (realRunning ? `Profile "${info.profile_name || ''}"` : (prof ? `Profile "${prof.name}"` : ''))
      + (detailText && st !== 'error' ? ' · ' + detailText : '');
    patch('sub', [subText], () => h('div', { class: 'status-sub' }, subText));

    const wantWave = st === 'loading' || st === 'starting';
    setProgress(wantWave);
    if (wave && progOn) {
      wave.set(st === 'loading' && s.percent != null ? s.percent / 100 : null);
      pctEl.textContent = st === 'loading' && s.percent != null ? `${Math.round(s.percent)}%` : '';
    }

    const lt = s.last_timings || {}, m = s.machine?.gpu;
    const showMetrics = ['running', 'busy', 'unloaded'].includes(st);
    const mkey = showMetrics ? [lt.predicted_per_second, lt.prompt_per_second, s.activity?.requests, s.activity?.in_flight,
      m?.used_mib, m?.total_mib, m?.cards, fmt.dur(s.uptime_s)] : null;
    patch('metrics', mkey, () => !showMetrics ? null : h('div', { class: 'status-metrics' },
      metric('speed', t.run.decode, lt.predicted_per_second != null ? `${lt.predicted_per_second}` : '—', 'tok/s'),
      metric('input', t.run.prefill, lt.prompt_per_second != null ? `${Math.round(lt.prompt_per_second)}` : '—', 'tok/s'),
      metric('forum', t.run.requests, fmt.int(s.activity?.requests ?? 0), s.activity?.in_flight ? `${s.activity.in_flight} in progress` : ''),
      m ? metric('memory', 'VRAM', `${(m.used_mib / 1024).toFixed(1)}`,
        m.cards > 1 ? `/ ${(m.total_mib / 1024).toFixed(1)} GiB · ${m.cards} cards` : `/ ${(m.total_mib / 1024).toFixed(1)} GiB`) : null,
      metric('schedule', t.run.uptime, fmt.dur(s.uptime_s), '')));

    patch('note', [st, s.error, s.exit_code, s.external?.pid, s.external?.leftover, !!main, running, launched, prof?.backend], () => [
      st === 'error' ? errorBox(s) : null,
      st === 'external' ? h('p', { class: 'status-note' }, icon('info'), s.external?.leftover ? t.run.leftoverHint : t.run.externalHint,
        s.external?.name ? ` Process: ${s.external.name} (PID ${s.external.pid})` : '') : null,
      !main && !running ? h('p', { class: 'status-note' }, icon('info'), launched ? 'Below: download the engine and pick a .gguf model.'
        : isService(prof) ? "Fill in the external service's address below (e.g. http://127.0.0.1:1234/v1)." : t.run.noModelHint) : null,
      // a first run has no model yet: the way to one is a button, not only a sentence
      !main && !running && !launched && !isService(prof) ? h('div', { class: 'row-actions' },
        button({ label: t.run.toModels, icon: 'deployed_code', variant: 'tonal', onClick: () => go('models') })) : null]);

    patch('actions', [actionState, !!main, prof?.id, store.profiles.length], () => {
      const afterFly = flying;                  // the new buttons wait until the old one has flown away
      const actions = [];
      if (st === 'external') {
        actions.push(button({ label: t.run.stopExternal, icon: 'cancel', variant: 'filled-error', size: 'l', onClick: stopExternal }));
      } else if (running) {
        actions.push(button({ label: t.run.stop, icon: 'stop_circle', variant: 'filled-error', size: 'l', onClick: stop, cls: 'guarded' }));
        actions.push(button({ label: t.run.restart, icon: 'restart_alt', variant: 'tonal', size: 'l', onClick: e => restart(false, e.currentTarget), cls: 'guarded' }));
      } else {
        actions.push(splitButton({
          label: t.run.start, icon: 'play_arrow', size: 'l', menuLabel: t.run.startWith, onClick: e => start(prof.id, false, e.currentTarget),
          disabled: !main,
          items: () => store.profiles.filter(p => p.id !== prof.id).map(p => ({ label: `Start with "${p.name}"`, icon: 'play_circle', onClick: () => start(p.id) })),
        }));
      }
      const hadFocus = slots.actions.contains(document.activeElement);
      queueMicrotask(() => { if (hadFocus) slots.actions.querySelector('button:not([disabled])')?.focus(); });
      return h('div', { class: `status-actions${afterFly ? ' after-fly' : ''}` }, actions);
    });
    // enabled in place: building the buttons again when the guard ends would make them spring in a second time
    for (const b of slots.actions.querySelectorAll('.btn.guarded')) b.disabled = st === 'stopping' || guarded;
    renderToolbar(st, info);
    renderPending();
  }

  // Put another model into the profile's first slot
  function applyModel(path) {
    const model = modelByPath(path) || { path };
    prof.models = withMainModel(prof.models, model, modelArch(model));
    changed(); renderParams();
  }

  // Switching engine only changes the profile. The server that is running stays as it is: the banner offers a restart
  // while the profile differs from it, and goes away when the running engine is picked again.
  async function switchEngine(id) {
    if (!(await chooseEngine(prof, id, backends))) return;
    changed(); renderParams(); updateSide({ immediate: true });
    snackbar(`Switched to ${engineName(prof, backends)}` + (engineReady(prof, backends) ? '' : '; fill in what it needs below'));
  }

  function modelMenu(anchor, models) {
    const MS = { loaded: 'Loaded', loading: 'Loading', unloaded: 'Not loaded', failed: 'Load failed', parked: 'Parked' };
    const items = [];
    for (const m of models) {
      items.push({ label: m.id, icon: m.status === 'loaded' ? 'check_circle' : 'radio_button_unchecked', hint: MS[m.status] || m.status || '', disabled: true });
      if (m.status === 'loaded') items.push({ label: 'Unload (free VRAM; reload on the next request)', icon: 'eject', onClick: () => modelAction('unload', m.id) });
      else items.push({ label: models.length > 1 ? 'Switch to this model' : 'Load', icon: 'download', onClick: () => modelAction('load', m.id) });
      items.push({ divider: true });
    }
    items.pop();
    menu(anchor, items);
  }

  async function modelAction(action, model) {
    if (action === 'unload' && !(await confirmDialog('Unload the model?', `Unload ${model} to free VRAM. The server keeps running and reloads it automatically on the next request.`, 'Unload'))) return;
    snackbar(action === 'unload' ? 'Unloading…' : 'Loading…');
    try { await api.post(`/api/basalt/${action}`, { model }); snackbar(action === 'unload' ? 'Unloaded' : 'Loaded'); }
    catch (e) { snackbar(e.message, { error: true }); }
  }

  function metric(ic, label, value, unit) {
    return h('div', { class: 'metric' }, h('span', { class: 'metric-label' }, icon(ic), label),
      h('span', { class: 'metric-value tnum' }, value, unit ? h('small', {}, ' ' + unit) : null));
  }

  function errorBox(s) {
    const err = s.error || {};
    return h('div', { class: 'error-box', role: 'alert' },
      h('div', { class: 'error-title' }, icon('report'), t.run.errorTitle, s.exit_code != null ? h('small', {}, `(exit code ${s.exit_code})`) : null),
      h('code', { class: 'error-line' }, err.message || s.detail || ''),
      h('div', { class: 'row-actions' },
        button({ label: t.run.showErrors, icon: 'manage_search', variant: 'text', onClick: () => go('logs', { errors: '1' }) }),
        button({ label: 'Copy diagnostics', icon: 'bug_report', variant: 'text', onClick: () => showDiagnostics() })));
  }

  function renderToolbar(st, info) {
    const live = ['running', 'busy', 'unloaded', 'loading'].includes(st);
    toolbar.classList.toggle('shown', live);
    const base = live ? `http://127.0.0.1:${info.port}` : null;
    remount(toolbar, base, () => base && [
      button({ label: t.run.openMonitor, icon: 'monitor_heart', variant: 'filled', onClick: () => go('monitor') }),
      button({ label: t.run.copyApi, icon: 'content_copy', variant: 'tonal', onClick: () => copyText(base + '/v1', base + '/v1') }),
      button({ label: t.run.viewLogs, icon: 'terminal', variant: 'text', onClick: () => go('logs') })]);
  }

  // ------------------------------------------------------------ profile switch + params
  // Rebuilt only when the list of profiles or the chosen one changed: every saved parameter also announces the profiles,
  // and building the switch again each time would set its thumb down anew (a visible twitch while a slider is dragged).
  function renderSwitcher() {
    const opts = store.profiles.map(p => ({ value: p.id, label: p.name }));
    remount(switcher, [opts, store.activeId], () => {
      const sw = opts.length <= 4
        ? buttonGroup({ options: opts, value: store.activeId, label: 'Switch profile', onChange: id => switchTo(id) })
        : selectField({ label: 'Profile', options: opts, value: store.activeId, onChange: id => switchTo(id) });
      return [h('span', { class: 'switch-cap' }, icon('tune'), 'Profile'), sw,
        button({ label: 'Edit all parameters', icon: 'edit', variant: 'text', onClick: () => go('profiles', { id: prof.id }) })];
    });
  }

  // Switching profiles must not stutter: the switch's thumb slides first, and the (large) parameter panel is rebuilt once,
  // afterwards, behind a short fade. The store's own 'profiles' event is ignored meanwhile, or everything would be built twice.
  let switching = 0;
  async function switchTo(id) {
    await flush();
    const next = store.profiles.find(p => p.id === id);
    if (!next || next.id === prof?.id) return;
    const mine = ++switching;
    prof = structuredClone(next);
    paramsHost.classList.add('swapping');
    renderStatus();
    const saved = activate(id).catch(e => snackbar(e.message, { error: true }));
    await new Promise(r => setTimeout(r, 220));          // let the thumb's spring run on an idle main thread
    if (mine !== switching) return;                      // another profile was picked meanwhile
    renderParams();
    paramsHost.classList.remove('swapping');
    updateSide({ immediate: true });
    renderPending();
    await saved;
    if (mine === switching) switching = 0;
  }

  function renderParams() {
    if (!prof) { mount(paramsHost, card('No profiles', {}, h('p', {}, 'Create one on the Profiles page.'))); return; }
    renderSide();
    const port = portParam(() => prof, () => changed());
    if (isService(prof)) {
      mount(paramsHost, engineSections(prof, backends, {
        current: () => prof, port,
        onChange: o => { if (o?.live) updateSide(); else changed(); },
        onReset: () => { changed(); renderParams(); },
      }));
      return;
    }
    const main = modelByPath(prof.models[0]?.path);
    const modelSel = selectField({
      label: 'Model', value: main?.path || '',
      options: [{ value: '', label: store.models.length ? '(choose a model)' : '(no .basalt in the models folder)' },
        ...store.models.map(m => ({ value: m.path, label: `${m.name}${m.arch_label !== m.name ? ' · ' + m.arch_label : ''} · ${m.file} · ${fmt.gib(m.size)}${m.error ? ' (unavailable)' : ''}` }))],
      onChange: path => { if (path) applyModel(path); },
    });
    const basics = card('Common parameters of this profile', { icon: 'tune', cls: 'card-group', subtitle: 'Changes are saved to this profile automatically',
      actions: [button({ label: 'Restore defaults', icon: 'restart_alt', variant: 'text', onClick: async () => {
        if (await restoreDefaults(prof, { keys: COMMON, groups: ['basic', 'thinking', 'memory'], note: 'Changes are saved to this profile automatically.' })) { changed(); renderParams(); }
      } })] },
      // no Basalt version yet: said here, the way the other engines say it (engine-params-ui.js)
      store.versions.length ? null : h('div', { class: 'engine-missing' },
        h('span', { class: 'warn-text' }, icon('download'), " The Basalt engine hasn't been downloaded yet."),
        button({ label: 'Download it', icon: 'download', variant: 'tonal', onClick: () => go('settings') })),
      h('div', { class: 'param-grid' }, h('div', { class: 'param param-wide' }, modelSel), port));
    const groups = paramGroups(prof, { keys: COMMON, groups: ['basic', 'thinking', 'memory'], current: () => prof, onChange: (d, v, o) => {
      if (!o?.live) changed(); else updateSide();
    } });
    mount(paramsHost, basics, ...groups);
  }

  function changed() {
    dirty = true;
    updateSide();
    clearTimeout(saveTimer);
    saveTimer = setTimeout(flush, 500);
    renderPending();
    renderStatus();
  }

  async function flush() {
    clearTimeout(saveTimer);
    if (!dirty || !prof) return;
    dirty = false;
    try {
      prof = structuredClone(await saveProfile(prof));
    } catch (e) { snackbar('Save failed: ' + e.message, { error: true }); }
  }

  function renderPending() {
    const s = store.status || {};
    // the backend says whether the running server still matches its (saved) profile
    const why = LIVE.includes(s.state) && s.info?.profile_id === prof?.id ? s.restart_pending : null;
    pending.hidden = !why;
    if (!why) return;
    const ready = engineReady(prof, backends);        // a restart into an engine with nothing filled in cannot work
    remount(pending, [why, ready], () => [icon('info'),
      h('span', {}, !ready ? t.run.pendingNotReady : why === 'engine' ? t.run.pendingEngine : t.run.pending),
      ready ? button({ label: t.run.applyRestart, icon: 'restart_alt', variant: 'tonal', onClick: e => restart(false, e.currentTarget) }) : null]);
  }
  let liveSeen = false;

  // ------------------------------------------------------------ actions
  // Start was refused because the card cannot run Basalt (only then: lqvoren is not about one kind of card): say so, and
  // try again only if the person insists
  async function gpuRefused(e, retry) {
    const rep = (e.details || []).find(d => d.field === 'gpu')?.report;
    if (!rep) return false;
    if (await askGpuUnsupported(rep)) await retry();
    return true;
  }

  // A click on Start / Restart: the whole button lifts off, flies to the model's name and melts into it, which lights up.
  // The card shows "starting" from take-off on. Resolves with {restore} once it is over (a failed start brings the button back
  // and makes the name shiver, after it was lit, not before).
  const nameEl = () => statusCard.querySelector('.status-model');
  const actionBtn = pick => slots.actions.querySelector(pick);
  function launchFx(from) {
    const base = from && from.isConnected ? from : actionBtn('.split-main') || actionBtn('.btn');
    const src = base ? (base.closest('.split-btn') || base) : null;
    flying = true;
    return flyButton(src, nameEl(), {
      onTakeoff: () => {
        pendingStart = true;
        clearTimeout(pendingTimer);
        pendingTimer = setTimeout(() => { if (pendingStart) { pendingStart = false; renderStatus(); } }, 20000);
        renderStatus();
      },
      onLand: () => { flying = false; statusCard.classList.remove('fx-holding'); ignite(nameEl()); },
    });
  }
  function startFailed(fx) {
    pendingStart = false;
    renderStatus();
    fx.then(r => { r.restore(); fizzle(nameEl()); });
  }

  async function start(id, ignoreGpu = false, from = null) {
    const fx = launchFx(from);
    await flush();
    try {
      const r = await api.post('/api/start', { profile_id: id, ignore_gpu_support: ignoreGpu || undefined });
      if (id !== store.activeId) { await reloadProfiles(); prof = structuredClone(activeProfile()); renderAll(); }
      (r.notes || []).forEach(n => snackbar(n));
      (r.warnings || []).slice(0, 1).forEach(w => snackbar(w.message));
    } catch (e) {
      startFailed(fx);
      if (!(await gpuRefused(e, () => start(id, true)))) showStartError(e);
    }
  }

  async function restart(ignoreGpu = false, from = null) {
    const fx = launchFx(from);
    await flush();
    try {
      const r = await api.post('/api/restart', { profile_id: prof.id, ignore_gpu_support: ignoreGpu || undefined });
      (r.notes || []).forEach(n => snackbar(n));
    } catch (e) {
      startFailed(fx);
      if (!(await gpuRefused(e, () => restart(true)))) showStartError(e);
    }
  }

  async function stop() {
    try { await api.post('/api/stop'); } catch (e) { snackbar(e.message, { error: true }); }
  }

  async function stopExternal() {
    const ext = store.status?.external || {};
    const ok = await confirmDialog('End the external engine?', `This will force-kill ${ext.name || 'Process'} (PID ${ext.pid}) and its child processes. Unsaved conversation cache will be lost.`, 'End process', true);
    if (!ok) return;
    try { await api.post('/api/external/stop'); snackbar('Ended'); } catch (e) { snackbar(e.message, { error: true }); }
  }

  function showStartError(e) {
    // the engine's environment is broken (wrong Python, missing packages, engine files): starting can't work, so go
    // straight to the environment check, where one click repairs it
    const env = (e.details || []).find(d => d.env);
    if (e.status === 412 && env) {
      // the reason is translated by itself (a template around it would leave it in English)
      snackbar(tr("The engine can't start on this computer yet") + (locale() === 'zh' ? '：' : ': ') + tr(env.message), { error: true, timeout: 8000 });
      go('settings', { env: env.version || '', engine: env.backend || '', repair: env.repair ? '1' : '' });
      return;
    }
    const lines = (e.details || []).map(d => d.message);
    // each message is translated by itself: joined first, no dictionary entry would match the whole
    const reason = lines.length && !e.message.includes(lines[0]) ? (locale() === 'zh' ? '：' : ': ') + tr(lines[0]) : '';
    snackbar(tr(e.message) + reason, { error: true, timeout: 8000,
      action: lines.length > 1 ? 'View all' : undefined, onAction: () => go('profiles', { id: prof.id }) });
  }

  function renderAll() {
    renderSwitcher();
    renderParams();
    renderStatus();
    updateSide({ immediate: true });
  }

  renderAll();
  const offs = [
    on('status', () => { renderStatus(); }),
    on('live', () => { if (store.status?.state === 'busy' || !liveSeen) { liveSeen = true; renderStatus(); } }),
    on('profiles', saved => {
      if (switching && !saved) return;
      if (saved && saved.id === prof?.id && !dirty) prof = structuredClone(saved);
      if (!saved) { prof = structuredClone(activeProfile()); renderAll(); } else renderSwitcher();
    }),
    on('models', () => renderParams()),
  ];
  // refresh the estimate now and then while running (the engine log fills in the actual figures)
  const iv = setInterval(() => { if (['running', 'busy'].includes(store.status?.state) && !isService(prof)) updateSide(); }, 15000);
  machine.start();
  return () => { flush(); offs.forEach(f => f()); clearInterval(iv); machine.stop(); };
}

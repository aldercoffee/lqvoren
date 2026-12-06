// Choosing the inference engine of a profile: Basalt, a service somewhere else (an address), or an engine the launcher
// starts itself. The page keeps the profile object; this only reads and writes `prof.backend`, `prof.external` and
// `prof.engines[<id>]`. The settings of the chosen engine are in engine-params-ui.js. No engine is known here by name.
import { h, icon, buttonGroup, snackbar, confirmDialog, dialog } from './ui.js';
import { api } from './api.js';
import { allowAgain } from './integrations-ui.js';

export const isService = prof => (prof?.backend || 'basalt') !== 'basalt';     // "not Basalt"

let cache = null;
export async function loadBackends(force = false) {
  if (!cache || force) {
    try { cache = (await api.get('/api/backends')).backends; } catch { cache = []; }
  }
  return cache;
}

const find = (backends, id) => backends.find(b => b.id === id);
export const shortName = b => (b?.name || '').replace(/\s*OpenAI-compatible service/, ' service');
export const engineName = (prof, backends) => (isService(prof) ? shortName(find(backends, prof.backend)) || prof.backend : 'Basalt');
const cannotStart = b => b.download && !b.launch;
export const isLaunched = (prof, backends) => !!find(backends, prof?.backend)?.launch;

// Is there enough in the profile to start its engine?
export function engineReady(prof, backends) {
  if (!isService(prof)) return !!prof?.models?.[0]?.path;
  const b = find(backends, prof.backend);
  if (b?.launch) return !!prof.engines?.[prof.backend]?.model && b.installed > 0;
  return !!prof.external?.url;
}

// what a menu or button group offers: Basalt and every installed engine plugin
export function engineChoices(backends) {
  return [{ id: 'basalt', label: 'Basalt', icon: 'memory', hint: '' },
    ...backends.filter(b => b.id !== 'basalt' && !b.error).map(b => ({ id: b.id, label: shortName(b), icon: cannotStart(b) ? 'block' : b.launch ? 'memory' : 'hub',
      hint: cannotStart(b) ? 'Cannot start yet' : b.needs_consent ? 'Needs your OK' : !b.enabled ? 'Open it when selected' : b.launch && !b.installed ? 'Not downloaded' : '' }))];
}

// Change the profile's engine. Resolves true when it changed; false when it did not (not possible yet, or the person said no).
export async function chooseEngine(prof, id, backends) {
  if (id === (prof.backend || 'basalt')) return false;
  if (id !== 'basalt') {
    let b = find(backends, id);
    if (!b) return false;
    if (cannotStart(b)) {
      await dialog({ title: `${shortName(b)} can't be launched from lqvoren yet`, icon: 'info', actions: [{ label: 'Got it', value: true }],
        body: h('p', {}, 'lqvoren can download and update it, but does not know how to start its engine yet. If you already started the service with its own program, select "External service" here, fill in its address (e.g. http://127.0.0.1:8080/v1), and clients will still connect to lqvoren.') });
      return false;
    }
    if (!b.enabled) {
      if (b.needs_consent) {
        if (!(await allowAgain(b, b.needs_consent))) return false;
      } else {
        if (!(await confirmDialog(`Enable ${shortName(b)}?`, `It is provided by a plugin: ${b.description} Plugins are ordinary program code; only enable plugins you trust.`, 'Open'))) return false;
        try { await api.post(`/api/plugins/${id}/enable`, { enabled: true }); } catch (e) { snackbar(e.message, { error: true }); return false; }
      }
      const fresh = await loadBackends(true);
      backends.splice(0, backends.length, ...fresh);
      b = find(backends, id);
    }
    if (b?.launch) { prof.engines ||= {}; prof.engines[id] ||= {}; }
    else prof.external ||= { url: '', key: '', model: '' };
  }
  prof.backend = id;
  return true;
}

// The engine switch bar (the same on the run page and the profile editor). `sync(prof, backends, disabled)` keeps it up to
// date without rebuilding it; `onPick(id)` does the switch (and may end up not switching: the thumb then goes back).
export function engineBar(onPick) {
  const holder = h('div', {});
  const el = h('div', { class: 'profile-switch engine-switch' }, h('span', { class: 'switch-cap' }, icon('memory'), 'Engine'), holder);
  let group = null, key = '', shown = '', picking = false;
  el.sync = (prof, backends, disabled = false) => {
    const choices = engineChoices(backends);
    const cur = prof?.backend || 'basalt';
    const k = JSON.stringify([choices, disabled]);
    el.hidden = !prof || choices.length < 2;
    if (k !== key) {
      key = k;
      shown = cur;
      group = buttonGroup({ label: 'Inference engine', value: cur, disabled,
        options: choices.map(c => ({ value: c.id, label: c.label, icon: c.icon, title: c.hint })),
        onChange: async id => { shown = id; picking = true; try { await onPick(id); } finally { picking = false; el.again(); } } });
      holder.replaceChildren(group);
    } else if (shown !== cur && !picking) { shown = cur; group.setValue(cur); }      // while asking, leave the thumb where it was put
    el.again = () => el.sync(prof, backends, disabled);
  };
  return el;
}

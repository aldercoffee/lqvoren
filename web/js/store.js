// Shared client state, loaded from the API; pages subscribe to changes. No business rules here: the backend
// decides validity, the store only caches what it said.
import { api } from './api.js';
import { sharedStream } from './shared-stream.js';

const listeners = new Map();
export const store = {
  schema: null, settings: null, versions: [], models: [], otherFiles: [], missingDirs: [], profiles: [],
  missingParams: [], gpuModes: [], activeId: null, status: null, connected: true,
};

export function on(ev, fn) {
  if (!listeners.has(ev)) listeners.set(ev, new Set());
  listeners.get(ev).add(fn);
  return () => listeners.get(ev).delete(fn);
}
export function emit(ev, data) { (listeners.get(ev) || []).forEach(fn => { try { fn(data); } catch (e) { console.error(e); } }); }

export async function loadAll() {
  const [schema, ov, models, profs] = await Promise.all([
    api.get('/api/schema'), api.get('/api/overview'), api.get('/api/models'), api.get('/api/profiles'),
  ]);
  store.schema = schema;
  store.settings = ov.settings;
  store.versions = ov.versions;
  store.status = ov.status;
  store.launcher = ov.launcher;
  setModels(models);
  store.profiles = profs.profiles;
  store.activeId = profs.active;
}

function setModels(m) {
  store.models = m.models;
  store.otherFiles = m.other;
  store.missingDirs = m.missing_dirs;
  store.missingParams = m.missing_params || [];
  store.gpuModes = m.gpu_modes || [];
}

export async function reloadModels(refresh = false) {
  setModels(await api.get('/api/models' + (refresh ? '?refresh=1' : '')));
  emit('models');
}

export async function reloadProfiles() {
  const p = await api.get('/api/profiles');
  store.profiles = p.profiles;
  store.activeId = p.active;
  emit('profiles');
}

export async function reloadSettings() {
  const was = currentVersion()?.id;
  store.settings = await api.get('/api/settings');
  store.versions = (await api.get('/api/versions')).versions;
  emit('settings');
  if (currentVersion()?.id !== was) await reloadModels();      // what a model supports depends on the engine
}

export const activeProfile = () => store.profiles.find(p => p.id === store.activeId) || store.profiles[0] || null;
export const profileById = id => store.profiles.find(p => p.id === id);
// the Basalt version every profile starts: the one chosen in the settings, else the newest installed
export const currentVersion = () => {
  const id = store.settings?.basalt_version;
  return id ? store.versions.find(v => v.id === id) : store.versions[0];
};
export const modelByPath = path => store.models.find(m => m.path.toLowerCase() === String(path || '').replace(/\\/g, '/').toLowerCase());
export const paramDef = key => store.schema.params.find(p => p.key === key);
export const archInfo = key => store.schema.archs[key] || null;   // a model's arch_key (a variant of its arch, or the arch)
// what one scanned model accepts: its architecture's built-in table, overridden by what the engine said about the file
export function modelArch(model) {
  if (!model) return null;
  const base = archInfo(model.arch_key || model.arch);
  if (base) return { ...base, ...(model.options || {}) };
  return model.options?.kv?.length ? { ...model.options, id: model.arch } : null;
}

export async function saveProfile(prof) {
  const saved = await api.put(`/api/profiles/${prof.id}`, prof);
  const i = store.profiles.findIndex(p => p.id === saved.id);
  if (i >= 0) store.profiles[i] = saved; else store.profiles.push(saved);
  emit('profiles', saved);
  return saved;
}

export async function activate(id) {
  await api.post(`/api/profiles/${id}/activate`);
  store.activeId = id;
  emit('profiles');
}

export function startStatusStream() {
  return sharedStream('status', '/api/status/stream', {
    status: s => { store.status = s; emit('status', s); },
  }, { onState: ok => { if (store.connected !== ok) { store.connected = ok; emit('connection', ok); } } });
}

// the settings a profile gives its first (main) model: shared params, then the model's own
export function mainEntry(prof) {
  if (!prof || !prof.models.length) return { ...(prof?.params || {}) };
  return { ...(prof.params || {}), ...(prof.models[0].params || {}) };
}

// Basalt's live snapshot, relayed by the launcher's backend (one subscription to Basalt for every page)
store.live = null;
export function startLiveStream() {
  return sharedStream('live', '/api/live/stream', { live: l => { store.live = l; emit('live', l); } });
}

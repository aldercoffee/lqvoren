// mainmodel.js - which models a profile has after another one is made its main model

/**
 * The new models list: `model` first. It takes the old main model's settings that it also accepts (not its alias: that
 * names the model in the API). When the profile
 * already routes to it, that entry moves up and its own settings (alias included) win: the engine refuses the same
 * model file twice. `arch` is the new model's architecture table entry.
 */
export function withMainModel(models, model, arch) {
  const keep = {};
  const same = m => (m?.path || '').toLowerCase() === model.path.toLowerCase();
  for (const [k, v] of Object.entries(models[0]?.params || {})) {
    if (k === 'alias' && !same(models[0])) continue;
    if (k === 'kv' && arch && !arch.kv.includes(v)) continue;
    if (k === 'vision' && v !== 'off' && !model.has_vision) continue;
    if (k === 'parallel' && arch && v > arch.parallel_max) continue;
    // only the qwen4exp loader lets one pick a drafter, and only one its pack carries; "off" goes anywhere
    if (k === 'drafter' && v !== 'off' && !(model.arch === 'qwen4exp' && model.drafters?.includes(v))) continue;
    keep[k] = v;
  }
  const routed = models.slice(1).find(same);
  return [{ path: model.path, params: { ...keep, ...routed?.params } }, ...models.slice(1).filter(m => !same(m))];
}

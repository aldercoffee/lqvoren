// Model downloads (a section of the Models page): search Hugging Face for models the engines that are on can read, what
// is trending and new, a repository's model files, resumable downloads checked by SHA-256, and unfinished downloads left
// by a pause or a restart.
import { h, mount, remount, setChildren, icon, button, card, chip, snackbar, confirmDialog, textField, buttonGroup,
  wavyProgress, fmt, iconButton, loadingIndicator } from './ui.js';
import { api } from './api.js';
import { reloadModels } from './store.js';
import { compact } from './lib/numfmt.js';
import { dateLocale } from './i18n.js';

const REPO = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;

export function downloadsSection() {
  let state = null;
  let filesFor = null;
  const filesEl = h('div', { class: 'dl-files' });
  const jobsEl = h('div', { class: 'dl-jobs' });
  const tokenEl = h('div', { class: 'dl-token' });
  const pickEl = h('div', { class: 'dl-pick' });
  const resultsEl = h('div', { class: 'dl-results' });
  const recEl = h('div', { class: 'dl-rec' });
  const finished = new Set();
  let query = '', sort = 'downloads', format = '', searchSeq = 0, timer = 0;

  const root = card('Download a model from Hugging Face', { icon: 'cloud_download', cls: 'span-all',
    subtitle: "Search the models your engines can read. Resumable; checked against the publisher's SHA-256 after download and only then given its final name; disk space is checked first" },
  pickEl, filesEl, resultsEl, recEl, jobsEl, tokenEl);

  async function refresh() {
    try { state = await api.get('/api/hub'); } catch (e) { mount(jobsEl, h('p', { class: 'error-text' }, e.message)); return; }
    if (!pickEl.childElementCount) renderPick();
    renderJobs();
    renderToken();
    for (const j of state.jobs) {
      if (j.state === 'done' && !finished.has(j.id)) {
        finished.add(j.id);
        if (Date.now() / 1000 - (j.ended || 0) < 30) { snackbar(`Download complete: ${j.meta.file} (SHA-256 matches)`); reloadModels(); if (filesFor) listFiles(filesFor, false); }
      }
    }
  }

  // ------------------------------------------------------------ search and recommendations
  function renderPick() {
    const field = textField({ label: 'Search Hugging Face', value: '', placeholder: 'A model name, or owner/name',
      onInput: v => { query = v.trim(); clearTimeout(timer); timer = setTimeout(update, 450); } });
    field.input.addEventListener('keydown', e => { if (e.key === 'Enter') { clearTimeout(timer); update(); } });
    const sortGroup = buttonGroup({ label: 'Sort', value: sort, onChange: v => { sort = v; if (query) update(); },
      options: [{ value: 'downloads', label: 'Most downloaded' }, { value: 'trending', label: 'Trending' },
        { value: 'likes', label: 'Most liked' }, { value: 'new', label: 'Newest' }] });
    const formats = state.formats || [];
    const formatGroup = formats.length > 1 ? buttonGroup({ label: 'Format', value: '', onChange: v => { format = v; update(); },
      options: [{ value: '', label: 'All formats' }, ...formats.map(f => ({ value: f.tag, label: `${f.ext} · ${f.engines.join(', ')}` }))] }) : null;
    mount(pickEl, h('div', { class: 'dl-pick-row' }, field), h('div', { class: 'dl-filters' }, sortGroup, formatGroup));
    update();
  }

  // a query: its results (recommendations hidden); no query: what is trending and new
  function update() {
    const seq = ++searchSeq;
    if (!query) { mount(resultsEl); loadRecommended(seq); return; }
    mount(recEl);
    mount(resultsEl, h('div', { class: 'center-pad' }, loadingIndicator(36, 'Searching')));
    const qs = new URLSearchParams({ q: query, sort });
    if (format) qs.set('format', format);
    api.get('/api/hub/search?' + qs).then(r => {
      if (seq !== searchSeq) return;
      const direct = REPO.test(query) && !r.models.some(m => m.repo.toLowerCase() === query.toLowerCase())
        ? button({ label: `Open ${query}`, icon: 'open_in_browser', variant: 'tonal', onClick: () => open(query) }) : null;
      mount(resultsEl, direct, r.models.length ? h('div', { class: 'dl-grid' }, r.models.map(modelRow))
        : h('p', { class: 'muted' }, 'No models found in the formats your engines read.'));
    }).catch(e => { if (seq === searchSeq) mount(resultsEl, h('p', { class: 'error-text' }, icon('error'), e.message)); });
  }

  function loadRecommended(seq) {
    mount(recEl, h('div', { class: 'center-pad' }, loadingIndicator(36, 'Reading what is popular')));
    api.get('/api/hub/recommended' + (format ? `?format=${encodeURIComponent(format)}` : '')).then(r => {
      if (seq !== searchSeq) return;
      const section = (title, ic, list) => list.length ? h('section', { class: 'dl-rec-part' },
        h('h4', { class: 'dl-h' }, icon(ic), title), h('div', { class: 'dl-grid' }, list.map(modelRow))) : null;
      mount(recEl, section('Trending now', 'trending_up', r.trending), section('New and popular', 'new_releases', r.new));
    }).catch(e => { if (seq === searchSeq) mount(recEl, h('p', { class: 'muted' }, icon('cloud_off'), e.message)); });
  }

  // one model: name, how popular, when it was made, its license and formats; a click lists its files
  function modelRow(m) {
    const made = m.created ? new Date(m.created).toLocaleDateString(dateLocale()) : null;
    return h('button', { class: 'dl-model', type: 'button', onclick: () => open(m.repo), title: m.repo },
      icon('deployed_code'),
      h('div', { class: 'dl-main' }, h('b', { class: 'dl-repo', translate: 'no' }, m.repo),
        h('div', { class: 'muted small dl-meta' },
          h('span', { title: fmt.int(m.downloads) }, icon('download'), compact(m.downloads)),
          h('span', { title: fmt.int(m.likes) }, icon('favorite'), compact(m.likes)),
          made ? h('span', {}, icon('event'), made) : null,
          m.license ? h('span', { translate: 'no' }, icon('gavel'), m.license) : null)),
      h('div', { class: 'dl-formats' }, (m.formats || []).map(f => chip('.' + f))));
  }

  function open(repo) {
    listFiles(repo).then(() => filesEl.scrollIntoView({ behavior: 'smooth', block: 'start' }));
  }

  async function listFiles(r, spinner = true) {
    filesFor = r;
    if (spinner) mount(filesEl, h('div', { class: 'center-pad' }, loadingIndicator(40, 'Reading the file list')));
    let res;
    try { res = await api.get(`/api/hub/files?repo=${encodeURIComponent(r)}`); }
    catch (e) { mount(filesEl, h('p', { class: 'error-text' }, icon('error'), e.message)); return; }
    const head = h('div', { class: 'dl-files-head' }, icon('folder_open'),
      h('a', { href: `https://huggingface.co/${r}`, target: '_blank', rel: 'noopener noreferrer', translate: 'no' }, r),
      iconButton({ icon: 'close', label: 'Close the file list', onClick: () => { filesFor = null; mount(filesEl); } }));
    if (!res.files.length) { mount(filesEl, head, h('p', { class: 'muted' }, "This repository has no model files your engines can read.")); return; }
    const running = new Set((state?.jobs || []).filter(j => j.state === 'running').map(j => j.meta.file));
    mount(filesEl, head, licenseBox(res.info),
      h('p', { class: 'muted small' }, `Save to ${res.target} (${fmt.size(res.free)} free)`),
      h('ul', { class: 'dl-list' }, res.files.map(f => h('li', { class: 'dl-item' },
        icon('deployed_code'),
        h('div', { class: 'dl-main' }, h('b', {}, f.name),
          h('div', { class: 'muted small mono' }, `${fmt.size(f.size)} · SHA-256 ${f.sha256 ? f.sha256.slice(0, 16) + '…' : 'Not provided'}`),
          f.engines?.length ? h('div', { class: 'small' }, chip(f.engines.join(', '), { icon: 'memory' })) : null),
        f.exists ? chip('Already in the models folder', { icon: 'check', tone: 'primary' })
          : running.has(f.name) ? chip('Downloading', { icon: 'downloading', tone: 'tertiary' })
            : !f.fits ? chip('Not enough disk space', { icon: 'warning', tone: 'error' })
              : button({ label: f.partial ? `Resume (${fmt.size(f.partial)} downloaded)` : 'Download', icon: 'download', variant: f.partial ? 'tonal' : 'filled',
                onClick: () => start(r, f) })))));
  }

  // the model's license, in a line, with a link to read it in full (a custom license is flagged: read it before using)
  function licenseBox(info) {
    if (!info) return null;
    return h('div', { class: `dl-license${info.custom ? ' custom' : ''}` }, icon(info.custom ? 'gavel' : 'verified_user'),
      h('div', {}, h('b', {}, info.label ? `License: ${info.label}` : 'No license declared'),
        h('div', { class: 'muted small' }, info.summary),
        h('a', { href: info.url, target: '_blank', rel: 'noopener noreferrer', class: 'small' }, info.custom ? 'Read the full license' : 'View on Hugging Face'),
        info.gated ? h('div', { class: 'small' }, icon('lock'), 'This repository requires accepting its terms on the web first (a token is needed).') : null));
  }

  async function start(r, f) {
    try { await api.post('/api/hub/download', { repo: r, path: f.path }); snackbar(`Starting download of ${f.name}`); }
    catch (e) { snackbar(e.message, { error: true }); }
    await refresh();
    if (filesFor) listFiles(filesFor, false);
  }

  // The list is read again every 1.2 s: rows (and their buttons) are kept, only what they show is rewritten
  const rows = new Map();
  const heading = h('h4', { class: 'dl-h' }, 'Downloads');
  function renderJobs() {
    const seen = new Set();
    const keep = (id, build) => { seen.add(id); let r = rows.get(id); if (!r) rows.set(id, r = build()); return r; };
    const active = state.jobs.filter(j => j.state === 'running');
    const failed = state.jobs.filter(j => j.state === 'failed' && Date.now() / 1000 - (j.ended || 0) < 600);
    const items = [
      ...active.map(j => { const r = keep('run:' + j.id, () => jobRow(j)); r.update(j); return r.el; }),
      ...failed.map(j => remount(keep('failed:' + j.id, () => h('div', { class: 'dl-job failed' })), [j.meta.file || j.title, j.error], () => [
        icon('error'), h('div', { class: 'dl-main' }, h('b', {}, j.meta.file || j.title), h('div', { class: 'small error-text' }, j.error))])),
      ...state.pending.map(p => remount(keep('pending:' + p.dest, () => h('div', { class: 'dl-job' })), p, () => pendingRow(p))),
    ];
    for (const id of rows.keys()) if (!seen.has(id)) rows.delete(id);
    setChildren(jobsEl, items.length ? [heading, ...items] : []);
  }

  const pendingRow = p => [icon('pause_circle'),
    h('div', { class: 'dl-main' }, h('b', {}, p.file), h('div', { class: 'muted small' },
      `Paused: ${fmt.size(p.done)} / ${fmt.size(p.size)} (${p.size ? (p.done / p.size * 100).toFixed(1) : '—'}%) · ${p.repo || ''}`)),
    p.repo ? button({ label: 'Continue', icon: 'play_arrow', variant: 'tonal', onClick: () => start(p.repo, { path: p.path, name: p.file }) }) : null,
    iconButton({ icon: 'delete', label: 'Delete the unfinished file', onClick: async () => {
      if (!(await confirmDialog('Delete the unfinished download?', `Delete ${p.file}.part (${fmt.size(p.done)}); you'll have to download it from the start.`, 'Delete', true))) return;
      try { await api.post('/api/hub/discard', { dest: p.dest }); refresh(); } catch (e) { snackbar(e.message, { error: true }); }
    } })];

  function jobRow(job) {
    const wave = wavyProgress(null, `${job.meta.file} download progress`);
    const pct = h('span', { class: 'tnum dl-pct' }), line = h('div', { class: 'muted small tnum' });
    const el = h('div', { class: 'dl-job' }, icon('downloading'),
      h('div', { class: 'dl-main' }, h('div', { class: 'dl-title' }, h('b', {}, job.meta.file), pct), wave, line),
      button({ label: 'Pause', icon: 'pause', variant: 'text', onClick: async () => { await api.post(`/api/jobs/${job.id}/cancel`); setTimeout(refresh, 500); } }));
    const update = j => {
      const i = j.info || {};
      wave.set(i.phase === 'downloading' && i.total ? i.done / i.total : null);
      pct.textContent = i.total && i.done != null ? `${(i.done / i.total * 100).toFixed(1)}%` : '';
      line.textContent = i.phase === 'checking' ? `Verifying downloaded data ${fmt.size(i.done)} / ${fmt.size(i.total)}`
        : i.phase === 'retry' ? `Network interrupted, retrying in ${i.retry_in} seconds (${i.error || ''})`
          : i.phase === 'downloading' ? `${fmt.size(i.done)} / ${fmt.size(i.total)} · ${fmt.speed(i.speed)} · ${fmt.eta(i.eta)} left`
            : 'Preparing…';
    };
    return { el, update };
  }

  // built again only when a token appears or goes away, so a half-typed token (and the opened box) is left alone
  function renderToken() {
    remount(tokenEl, !!state.token_set, () => {
      const field = textField({ label: 'Hugging Face token (only when a repository needs sign-in)', type: 'password', value: '', placeholder: state.token_set ? 'Saved (type a new one to replace)' : 'hf_…' });
      return h('details', { class: 'dl-token-box', open: tokenEl.querySelector('details')?.open || undefined },
        h('summary', {}, icon('key'), state.token_set ? 'Token: saved' : 'Token: not set (public repositories need none)'),
        h('div', { class: 'dl-pick-row' }, field,
          button({ label: 'Save', variant: 'tonal', onClick: async () => {
            try { await api.post('/api/hub/token', { token: field.input.value }); field.input.value = ''; snackbar("The token is saved in lqvoren's data\\secrets"); refresh(); } catch (e) { snackbar(e.message, { error: true }); }
          } }),
          state.token_set ? button({ label: 'Clear', variant: 'text', onClick: async () => { await api.post('/api/hub/token', { token: '' }); refresh(); } }) : null));
    });
  }

  refresh();
  const iv = setInterval(() => { if (root.isConnected) refresh(); else clearInterval(iv); }, 1200);
  return root;
}

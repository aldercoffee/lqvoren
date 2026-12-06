// lqvoren self-update card (used in Settings and in About lqvoren): check origin for new commits,
// pull + sync submodules in a background job, and restart lqvoren cleanly in place.
import { h, mount, icon, button, card, chip, snackbar, confirmDialog, dialog, loadingIndicator } from './ui.js';
import { api } from './api.js';
import { followJob } from './jobs-ui.js';
import { dateLocale } from './i18n.js';
import { store } from './store.js';

// Wait for a new lqvoren (another start time than `before`) to answer, then reload the page. The old one can still
// answer for a moment after it was asked to restart, so "it answers" alone is not enough.
export function restartAndReload(before = null) {
  const box = h('div', { class: 'center-pad' }, loadingIndicator(36, 'Restarting lqvoren…'),
    h('p', { class: 'muted small' }, 'The page will refresh automatically once the service is restarted.'));
  dialog({ title: 'Restarting lqvoren', icon: 'restart_alt', body: box, actions: [] });
  const deadline = Date.now() + 30000;
  const poll = async () => {
    if (Date.now() > deadline) {
      mount(box, h('p', { class: 'error-text' }, 'Restart timed out; please refresh the page manually or reopen lqvoren.'),
        button({ label: 'Refresh page', icon: 'refresh', onClick: () => location.reload() }));
      return;
    }
    try {
      const r = await api.get('/api/lqvoren/instance');
      if (before != null && r.started === before) { setTimeout(poll, 500); return; }
      location.reload();
    } catch {
      setTimeout(poll, 500);
    }
  };
  setTimeout(poll, 700);
}

// Only in a development checkout (the file DEVELOPMENT): the public version is updated by downloading a new release.
export function selfUpdateCard() {
  if (!store.launcher?.development) return null;
  const body = h('div', {}, h('div', { class: 'center-pad' }, loadingIndicator(32, 'Reading version information…')));
  let busy = false;           // one request at a time
  let checking = false;       // asking GitHub: shown on the card (reading the local state is not "checking")
  let last = null;

  async function load(refresh = false) {
    if (busy) return;
    busy = true;
    checking = refresh;
    if (refresh && last) render(last);
    try {
      last = await api.get('/api/self-update' + (refresh ? '?refresh=1' : ''));
      checking = false;
      render(last);
    } catch (e) {
      mount(body, h('p', { class: 'error-text' }, e.message),
        h('div', { class: 'row-actions' }, button({ label: 'Retry', icon: 'refresh', variant: 'tonal', onClick: () => load(refresh) })));
    } finally {
      busy = false;
      checking = false;
    }
  }

  async function applyUpdate() {
    if (!last) return;
    if (last.engine_running) {
      const ok = await confirmDialog(
        'Update lqvoren?',
        'After the update lqvoren must be restarted to take effect, and restarting stops the currently running engine. Fetch the update code now?',
        'Start update',
      );
      if (!ok) return;
    }
    let job;
    try {
      job = await api.post('/api/self-update/apply');
    } catch (e) {
      return snackbar(e.message, { error: true });
    }
    await followJob(job, {
      title: 'Update lqvoren',
      dialogIcon: 'system_update_alt',
      onDone: (j, extra) => {
        if (j.state !== 'done') return;
        load(false);
        if (!j.result?.restart_required) {
          mount(extra, h('p', { class: 'muted small' }, 'Already the newest version; no restart needed.'));
          return;
        }
        const warn = last?.engine_running
          ? h('p', { class: 'warn-text small' }, 'Note: restarting lqvoren stops the engine that is currently running.')
          : null;
        mount(extra,
          h('p', { class: 'small' }, `Updated to ${j.result.after}. Restart lqvoren for this to take effect.`),
          warn,
          last?.can_restart
            ? h('div', { class: 'row-actions' }, button({
                label: 'Restart lqvoren now',
                icon: 'restart_alt',
                onClick: async () => {
                  try {
                    const r = await api.post('/api/self-update/restart');
                    restartAndReload(r.started);
                  } catch (e) {
                    snackbar(e.message, { error: true });
                  }
                },
              }))
            : h('p', { class: 'muted small' }, 'Please close and reopen lqvoren manually to apply the update.'));
      },
    });
  }

  function render(d) {
    if (!d.supported) {
      mount(body,
        h('dl', { class: 'facts' },
          h('dt', {}, 'Current version'), h('dd', { class: 'mono small' }, `v${d.version || '—'}`)),
        h('p', { class: 'muted small' }, d.reason || 'Online updates are not supported in this environment.'));
      return;
    }

    let badge;
    if (checking) badge = chip('Checking for updates…', { icon: 'sync', tone: 'neutral' });
    else if (d.has_update) badge = chip(`${d.behind} new commits`, { icon: 'arrow_upward', tone: 'warn' });
    else if (d.checked_at && !d.error) badge = chip('Up to date', { icon: 'check_circle', tone: 'ok' });
    else badge = chip('Remote not checked', { icon: 'cloud_queue', tone: 'neutral' });

    const dirtyNote = d.dirty
      ? h('p', { class: 'warn-text small' }, 'Uncommitted local changes found; automatic update is disabled, please handle them first.')
      : (d.ahead > 0 ? h('p', { class: 'warn-text small' }, `There are ${d.ahead} local commits that haven't been pushed; merge or push them manually first.`) : null);

    const incoming = (d.incoming || []).length
      ? h('details', { class: 'dl-token-box', open: d.incoming.length <= 5 },
          h('summary', {}, icon('history'), `Pending updates (${d.incoming.length} commits)`),
          h('ul', { class: 'small' }, d.incoming.map(c =>
            h('li', {}, h('code', { class: 'mono' }, c.hash), ' ', c.subject, c.date ? h('span', { class: 'muted' }, ` · ${c.date}`) : null))))
      : null;

    const blocked = d.dirty || d.ahead > 0;

    mount(body,
      h('div', { class: 'row-actions' }, badge,
        d.checked_at ? h('span', { class: 'muted small' }, `Last checked: ${new Date(d.checked_at * 1000).toLocaleTimeString(dateLocale())}`) : null),
      h('dl', { class: 'facts' },
        h('dt', {}, 'Program version'), h('dd', { class: 'mono small' }, `v${d.version || '—'}`),
        h('dt', {}, 'Git branch / commit'), h('dd', { class: 'mono small' }, `${d.branch || '—'} · ${d.commit || '—'}`),
        d.commit_subject ? h('dt', {}, 'Current commit message') : null,
        d.commit_subject ? h('dd', { class: 'small' }, `${d.commit_subject}${d.commit_date ? ` (${d.commit_date})` : ''}`) : null),
      d.error ? h('p', { class: 'error-text small' }, d.error) : null,
      dirtyNote,
      incoming,
      h('div', { class: 'row-actions' },
        button({ label: checking ? 'Checking…' : 'Check for updates', icon: 'refresh', variant: 'tonal', disabled: checking, onClick: () => load(true) }),
        d.has_update
          ? button({ label: 'Update now', icon: 'system_update_alt', disabled: checking || blocked, onClick: applyUpdate })
          : null));
  }

  // Local git state only: GitHub is contacted when the user presses "Check for updates", never just by opening the page
  load(false);

  return card('lqvoren updates', {
    icon: 'system_update_alt',
    subtitle: 'Fetch lqvoren updates from its GitHub repository',
  }, body);
}

// "Restart lqvoren": one click (and a confirmation that says what it does to a running engine)
export async function restartProgram() {
  const running = ['starting', 'loading', 'running', 'busy', 'unloaded'].includes(store.status?.state);
  const ok = await confirmDialog('Restart lqvoren?', running
    ? 'lqvoren closes and starts again; this page reloads by itself. The running engine is stopped and then started again with the same profile, so clients are cut off for as long as the model takes to load.'
    : 'lqvoren closes and starts again; this page reloads by itself. Downloads and other jobs that are running now are stopped.',
  'Restart');
  if (!ok) return;
  try {
    const r = await api.post('/api/lqvoren/restart');
    restartAndReload(r.started);
  } catch (e) { snackbar(e.message, { error: true }); }
}

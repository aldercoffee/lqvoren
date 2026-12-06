// About: the name, the mark, what it is. Reached from the mark in the navigation rail and from Settings.
import { h, mount, button, card } from '../ui.js';
import { lockup } from '../brand.js';
import { store } from '../store.js';
import { showDiagnostics } from '../diagnostics-ui.js';
import { selfUpdateCard } from '../self-update-ui.js';
import { t } from '../strings.js';
import { locale } from '../i18n.js';

export function aboutPage(root) {
  mount(root, h('div', { class: 'page page-about' },
    h('div', { class: 'page-title-row' }, h('h1', { class: 'display' }, t.nav.about)),
    h('section', { class: 'card about-hero' },
      lockup(64),
      h('p', { class: 'about-slogan' }, "AI shouldn't belong to the few. Everyone should be able to run their own AI server."),
      // the Chinese interface shows the English line under it too; in English the line above is already that
      locale() === 'zh' ? h('p', { class: 'muted', lang: 'en', translate: 'no' }, 'AI shouldn’t belong to the few. Everyone should be able to run their own AI server.') : null,
      h('p', { class: 'muted small' }, `Version ${store.launcher?.version || '—'}`)),
    card('What this is', { icon: 'info' },
      h('p', {}, 'The base of a private AI server: a small core opens one stable, secure AI endpoint; inference engines, app connections and remote access are plugins.'),
      h('p', {}, 'Your data stays on this computer, there is no telemetry, and no port is opened to the internet.'),
      h('div', { class: 'row-actions' }, button({ label: 'Copy diagnostics', icon: 'bug_report', variant: 'tonal', onClick: () => showDiagnostics() }))),
    selfUpdateCard(),
    card('Open source material used', { icon: 'copyright' },
      h('ul', {},
        h('li', {}, 'Roboto Flex, Geist Mono (SIL Open Font License)'),
        h('li', {}, 'Material Symbols, Material Color Utilities (Apache-2.0)')))));
  return null;
}

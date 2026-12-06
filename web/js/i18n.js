// Interface language. The program is written in English; for Chinese a dictionary (i18n-zh.js: English -> Chinese) is
// applied to the page as it is built and as it changes: text nodes and the title / aria-label / placeholder / alt
// attributes. A string without an entry stays English (never an error), and `window.__untranslated()` lists them, so the
// dictionary can be completed page by page. Text that is not ours (logs, code, what a model wrote, file contents) sits in
// <pre>, <code>, <textarea> or an element with translate="no" and is left alone.
const KEY = 'lqvoren.lang';
const LATIN = /[A-Za-z]/;
const ATTRS = ['title', 'aria-label', 'placeholder', 'alt'];
const SKIP = new Set(['SCRIPT', 'STYLE', 'PRE', 'CODE', 'TEXTAREA', 'NOSCRIPT']);

// The choice is kept in data\settings.json with every other setting; until it is read, "auto" (the browser's language).
let chosen = 'auto';
export const preference = () => chosen;

// Read the saved choice. A choice made when the browser kept it is moved into the settings once.
export async function loadPreference(fetcher = fetch) {
  try {
    const saved = (await (await fetcher('/api/settings')).json()).language || 'auto';
    const old = localStorage.getItem(KEY);
    chosen = saved;
    if (!old) return;
    if (saved === 'auto' && (old === 'zh' || old === 'en')) {
      await save(old, fetcher);
      chosen = old;
    }
    localStorage.removeItem(KEY);
  } catch { /* the backend does not answer: stay with the browser's language */ }
}

async function save(language, fetcher = fetch) {
  const r = await fetcher('/api/settings', { method: 'PUT', headers: { 'Content-Type': 'application/json', 'X-Launcher': '1' },
    body: JSON.stringify({ language }) });
  if (!r.ok) throw new Error('The language could not be saved');
}

export function locale() {
  const p = preference();
  if (p === 'zh' || p === 'en') return p;
  return String(navigator.language || 'en').toLowerCase().startsWith('zh') ? 'zh' : 'en';
}
export const dateLocale = () => (locale() === 'zh' ? 'zh-CN' : 'en-US');   // for toLocaleString and friends
export async function setPreference(p) { await save(p); location.reload(); }

// A dictionary entry is "English": "中文"; {0}, {1}... in both stand for what is filled in at run time.
export function compile(entries) {
  const exact = new Map(), templates = [];
  for (const [en, zh] of Object.entries(entries)) {
    if (!/\{\d+\}/.test(en)) { exact.set(en, zh); continue; }
    const parts = en.split(/\{(\d+)\}/);
    const words = parts.filter((_, i) => i % 2 === 0).join('');
    if (!/[A-Za-z]{2}/.test(words)) continue;          // "{0} · {1}" would match anything
    const holes = parts.filter((_, i) => i % 2 === 1);
    const source = parts.map((p, i) => (i % 2 ? '([\\s\\S]*?)' : p.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'))).join('');
    templates.push({ re: new RegExp(`^${source}$`), holes, zh, weight: words.length,
      // a short template ("About {0}") may only fill in a name or a number, unless it is a label ("Failed: {0}")
      short: words.length < 9 && !/:\s*\{\d+\}$/.test(en) });
  }
  templates.sort((a, b) => b.weight - a.weight);       // the most specific first
  return { exact, templates, cache: new Map() };
}

// separators of text glued together from several messages, and what joins the Chinese pieces again
const SPLITS = [[/\n/, '\n'], [/ · /, ' · '], [/; /, '；'], [/(?<=[.!?]) (?=[A-Z(])/, ''], [/ (?=\()/, ''], [/(?<!^): /, '：']];
const BOUNDARY = /\n| · |; |[.!?] [A-Z]/;              // a filled-in value does not run across one of these
const balanced = p => p.split('(').length === p.split(')').length;
const fits = (value, short) => balanced(value) && !BOUNDARY.test(value) && !(short && value.trim().split(/\s+/).length > 3);

function look(dict, core, depth) {
  const hit = dict.exact.get(core);
  if (hit !== undefined) return hit;
  const fill = (strict) => {
    for (const { re, holes, zh, short } of dict.templates) {
      const m = re.exec(core);
      if (!m || (strict && !m.slice(1).every(v => fits(v, short))) || (!strict && short)) continue;
      const values = {};
      holes.forEach((hole, i) => { values[hole] = depth < 3 ? translate(dict, m[i + 1], depth + 1) : m[i + 1]; });
      return zh.replace(/\{(\d+)\}/g, (all, hole) => values[hole] ?? all);
    }
    return undefined;
  };
  const filled = fill(true);
  if (filled !== undefined) return filled;
  for (const [separator, joint] of SPLITS) {
    const pieces = core.split(separator);
    if (pieces.length < 2 || !pieces.every(balanced)) continue;   // not inside brackets
    const out = pieces.map(p => translate(dict, p, depth + 1));
    if (out.some((p, i) => p !== pieces[i])) return out.join(joint);
  }
  return fill(false);                 // a long message whose value is itself a sentence (an error from elsewhere)
}

// one string -> Chinese (or itself when there is no entry); pure, so it can be tested without a page
export function translate(dict, text, depth = 0) {
  if (typeof text !== 'string' || !LATIN.test(text) || depth > 4) return text;
  const [, before, core, after] = /^(\s*)([\s\S]*?)(\s*)$/.exec(text);
  let out = dict.cache.get(core);
  if (out === undefined) {
    out = look(dict, core, depth) ?? core;
    if (dict.cache.size > 4000) dict.cache.clear();
    dict.cache.set(core, out);
  }
  return out === core ? text : before + out + after;
}

let dict = null;
const missing = new Set();

export function tr(text) {
  if (!dict) return text;
  const out = translate(dict, text);
  if (out === text && typeof text === 'string' && /[A-Za-z]{3,} [A-Za-z]{2,}/.test(text) && !/[一-鿿]/.test(text)) missing.add(text.trim());
  return out;
}

const skipped = el => !el || SKIP.has(el.tagName) || el.closest('[translate="no"]') !== null;

function fixAttributes(el) {
  for (const a of ATTRS) {
    const v = el.getAttribute(a);
    if (v) { const o = tr(v); if (o !== v) el.setAttribute(a, o); }
  }
}

function fixNode(n) {
  if (n.nodeType === Node.TEXT_NODE) {
    if (n.parentElement && skipped(n.parentElement)) return;
    const v = n.nodeValue, o = tr(v);
    if (o !== v) n.nodeValue = o;
  } else if (n.nodeType === Node.ELEMENT_NODE) {
    if (n.tagName === 'SCRIPT' || n.tagName === 'STYLE' || n.closest('[translate="no"]')) return;
    fixAttributes(n);                    // a code box still has a label to translate
    if (SKIP.has(n.tagName)) return;
    for (const c of n.childNodes) fixNode(c);
    if (n.shadowRoot) for (const c of n.shadowRoot.childNodes) fixNode(c);
  }
}

export async function initI18n() {
  await loadPreference();
  const loc = locale();
  document.documentElement.lang = loc === 'zh' ? 'zh-CN' : 'en';
  window.__untranslated = () => [...missing];
  if (loc !== 'zh') return;
  dict = compile((await import('./i18n-zh.js')).zh);
  document.title = tr(document.title);
  const titleEl = document.querySelector('title');
  if (titleEl) new MutationObserver(() => { const v = tr(document.title); if (v !== document.title) document.title = v; }).observe(titleEl, { childList: true });
  const run = () => {
    fixNode(document.body);
    new MutationObserver(muts => {
      for (const m of muts) {
        if (m.type === 'childList') m.addedNodes.forEach(fixNode);
        else if (m.type === 'characterData') fixNode(m.target);
        else if (!m.target.closest('[translate="no"]')) fixAttributes(m.target);
      }
    }).observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTRS });
  };
  if (document.body) run(); else document.addEventListener('DOMContentLoaded', run);
}

// The machine panel on the home page's status card: how full the card's memory, the RAM and the models' drive are right
// now. Built once; a reading every few seconds only moves the bars and the numbers.
import { h, icon, fmt } from './ui.js';
import { api } from './api.js';

export function machinePanel() {
  const rows = {};
  const row = (key, ic, label) => {
    const fill = h('div', { class: 'machine-fill' });
    const text = h('span', { class: 'machine-text tnum' }, '—');
    const sub = h('span', { class: 'machine-sub' });
    const name = h('span', {}, label);
    rows[key] = { fill, text, sub, name, box: h('div', { class: 'machine-row', hidden: true },
      h('div', { class: 'machine-label' }, icon(ic), name, sub), h('div', { class: 'machine-bar' }, fill), text) };
    return rows[key].box;
  };
  const cardRows = h('div', { class: 'machine-cards' });      // one row per graphics card
  const el = h('div', { class: 'machine', 'aria-label': 'This machine' },
    h('div', { class: 'machine-title' }, icon('monitor_heart'), 'This machine'),
    cardRows, row('ram', 'memory_alt', 'RAM'), row('disk', 'hard_drive', 'Disk'));
  let shownCards = '';
  const set = (key, used, total, sub) => {
    const r = rows[key];
    r.box.hidden = !(total > 0);
    if (!(total > 0)) return;
    const f = Math.max(0, Math.min(1, used / total));
    r.fill.style.width = (f * 100) + '%';
    r.box.classList.toggle('hot', f > .9);
    r.text.textContent = `${fmt.mib(used)} / ${fmt.mib(total)}`;
    r.sub.textContent = sub || '';
  };
  let timer = 0, busy = false;
  const read = async () => {
    if (busy || document.hidden) return;
    busy = true;
    try {
      const r = await api.get('/api/sysinfo');
      const gpus = r.gpus || (r.gpu ? [r.gpu] : []);
      const key = gpus.map(c => c.index).join(',');
      if (key !== shownCards) {
        shownCards = key;
        cardRows.replaceChildren(...gpus.map(c => row(`gpu${c.index}`, 'developer_board', gpus.length > 1 ? `GPU ${c.index}` : 'VRAM')));
      }
      for (const c of gpus) {
        // with several cards, say which ones the profile leaves alone
        const unused = gpus.length > 1 && r.selected && !r.selected.includes(c.index);
        set(`gpu${c.index}`, c.mem_used_mib, c.mem_total_mib, unused ? ' (not used)' : '');
        rows[`gpu${c.index}`].box.classList.toggle('unused', unused);
      }
      set('ram', r.ram ? r.ram.total_mib - r.ram.avail_mib : 0, r.ram?.total_mib);
      set('disk', r.disk ? r.disk.total_mib - r.disk.free_mib : 0, r.disk?.total_mib, r.disk?.where ? ` (${r.disk.where})` : '');
      el.hidden = Object.values(rows).every(x => x.box.hidden);
    } catch { /* the panel is a nicety: it just keeps its last reading */ }
    busy = false;
  };
  el.start = () => { read(); timer = setInterval(read, 4000); };
  el.stop = () => clearInterval(timer);
  return el;
}

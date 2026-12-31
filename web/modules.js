/* The tool modules of the review screen: the project pickers, the PDF controls, the filters, the sheet controls,
   the comment and pin controls, the markup tools, the measuring tools and the page thumbnails. Each one is docked along an edge of the
   workspace or floats over the sheet, and can be collapsed, hidden or locked in place.

   The arrangement is saved with the workspace. This page keeps a copy so the screen is right from the first
   moment, asks the service to save each change, and follows the saved arrangement when another window or an agent
   changes it. On a phone the modules stack in one fixed order; they can still be collapsed and hidden there. */
import {COMPACT_QUERY} from './touch.js';
import {showMenu} from './markup-menu.js';

// The same modules, in the same order, as layout.py. kind says how one lies when it has the room: a bar of controls or a panel.
export const MODULES = [
  {id: 'project', title: 'Project / Review', kind: 'panel'},
  {id: 'pdf', title: 'PDF', kind: 'bar', sheet: true},
  {id: 'filters', title: 'Filters', kind: 'panel'},
  {id: 'sheet', title: 'Sheet', kind: 'bar', sheet: true},
  {id: 'comments', title: 'Comments & pins', kind: 'bar', sheet: true},
  {id: 'markup', title: 'Markup', kind: 'bar', sheet: true},
  {id: 'measure', title: 'Measure', kind: 'bar', sheet: true},
  {id: 'pages', title: 'Pages', kind: 'panel', sheet: true},
];
const IDS = MODULES.map(m => m.id), BY_ID = Object.fromEntries(MODULES.map(m => [m.id, m]));
const ROWS = ['top', 'bottom'], SIDES = ['left', 'right'];
const DEFAULT = {
  areas: {top: [['markup', 'measure', 'pdf']], bottom: [['sheet', 'comments']], left: ['project', 'filters', 'pages'], right: []},
  floating: {}, hidden: [], collapsed: ['project', 'filters', 'comments', 'measure'], locked: [], sizes: {left: 180, right: 300},
};
const PHONE = {top: [['pdf', 'sheet'], ['comments'], ['markup'], ['measure']], bottom: [], left: ['project', 'filters', 'pages'], right: []};
const MIN_SIDE = 180, MAX_SIDE = 560, SNAP = 10, GAP = 6, START = 6;
const WORDS = {top: 'Dock at the top', bottom: 'Dock at the bottom', left: 'Dock on the left', right: 'Dock on the right'};
const GRIP = '<svg viewBox="0 0 10 16" width="10" height="16" aria-hidden="true"><g fill="currentColor"><circle cx="3" cy="3" r="1.3"/><circle cx="7" cy="3" r="1.3"/><circle cx="3" cy="8" r="1.3"/><circle cx="7" cy="8" r="1.3"/><circle cx="3" cy="13" r="1.3"/><circle cx="7" cy="13" r="1.3"/></g></svg>';
const LOCK = '<svg viewBox="0 0 12 16" width="10" height="14" aria-hidden="true"><path d="M3.2 7V4.9a2.8 2.8 0 0 1 5.6 0V7" fill="none" stroke="currentColor" stroke-width="1.5"/><rect x="1.6" y="7" width="8.8" height="7" rx="1.6" fill="currentColor"/></svg>';
const CHEVRON = '<svg class="module-chevron" viewBox="0 0 10 10" width="9" height="9" aria-hidden="true"><path d="M2 3.5 5 6.5 8 3.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';

const copy = value => JSON.parse(JSON.stringify(value));
const clamp = (value, low, high) => Math.max(low, Math.min(high, value));
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

function tidy(raw) {
  /* A layout in its one standard form: every module placed exactly once and nothing unknown. The service does the
     same on saving; this keeps an older or damaged copy kept by the browser from breaking the screen. */
  const placed = new Set(), out = {areas: {}, floating: {}};
  const fresh = ids => (Array.isArray(ids) ? ids : []).filter(id => IDS.includes(id) && !placed.has(id) && placed.add(id));
  const areas = raw?.areas || {};
  for (const area of ROWS) out.areas[area] = (Array.isArray(areas[area]) ? areas[area] : []).map(fresh).filter(row => row.length);
  for (const area of SIDES) out.areas[area] = fresh(areas[area]);
  for (const [id, spot] of Object.entries(raw?.floating || {})) {
    if (!IDS.includes(id) || placed.has(id)) continue;
    placed.add(id);
    out.floating[id] = {x: clamp(Number(spot?.x) || 0, 0, 1), y: clamp(Number(spot?.y) || 0, 0, 1)};
  }
  for (const id of IDS) {
    if (placed.has(id)) continue;
    for (const area of ROWS) if (DEFAULT.areas[area].some(row => row.includes(id))) out.areas[area].push([id]);
    for (const area of SIDES) if (DEFAULT.areas[area].includes(id)) out.areas[area].push(id);
  }
  for (const key of ['hidden', 'collapsed', 'locked']) out[key] = IDS.filter(id => Array.isArray(raw?.[key]) && raw[key].includes(id));
  out.sizes = {};
  for (const side of SIDES) out.sizes[side] = clamp(Math.round(Number(raw?.sizes?.[side]) || DEFAULT.sizes[side]), MIN_SIDE, MAX_SIDE);
  return out;
}

export function moduleDock({api, pref, flash}) {
  const app = document.getElementById('workspace'), parts = document.getElementById('module-parts'), floats = document.getElementById('float-layer');
  const docks = Object.fromEntries([...ROWS, ...SIDES].map(area => [area, app.querySelector('.dock[data-area="' + area + '"]')]));
  const phone = matchMedia(COMPACT_QUERY);
  const frames = new Map(), rowNodes = {top: [], bottom: []}, listeners = [];
  let layout = tidy(DEFAULT), revision = null, sheet = false, waiting = 0, chain = Promise.resolve(), move = null, quiet = false, carried = {id: '', at: 0};
  try { const kept = JSON.parse(pref('layout') || 'null'); if (kept) layout = tidy(kept); } catch { /* an unreadable copy: the default stands until the service answers */ }

  for (const def of MODULES) {
    const el = document.createElement('section');
    el.className = 'module'; el.dataset.module = def.id; el.dataset.kind = def.kind;
    el.setAttribute('aria-label', def.title);
    el.innerHTML = '<div class="module-head"><button type="button" class="module-grip" aria-haspopup="menu"></button>' +
      '<button type="button" class="module-title" aria-expanded="true"><span></span>' + CHEVRON + '</button></div><div class="module-body"></div>';
    const grip = el.querySelector('.module-grip'), title = el.querySelector('.module-title'), body = el.querySelector('.module-body');
    title.querySelector('span').textContent = def.title;
    body.id = 'module-' + def.id; title.setAttribute('aria-controls', body.id);
    const part = parts.querySelector('[data-part="' + def.id + '"]');
    if (part) { body.append(...part.childNodes); part.remove(); }
    title.addEventListener('click', () => toggle('collapsed', def.id));
    grip.addEventListener('pointerdown', e => press(e, def.id));
    grip.addEventListener('pointermove', drag);
    grip.addEventListener('pointerup', release);
    grip.addEventListener('pointercancel', () => cancel());
    grip.addEventListener('click', () => { if (carried.id === def.id && Date.now() - carried.at < 350) return; moduleMenu(def.id); });      // letting go after a carry is not a click
    grip.addEventListener('keydown', e => nudge(e, def.id));
    frames.set(def.id, {el, grip, title, body});
    parts.append(el);
  }

  // --- where everything is ---------------------------------------------------------------------------------------
  let lens=null;
  const visible = id => (lens ? lens.includes(id) : !layout.hidden.includes(id)) && (sheet || !BY_ID[id].sheet);
  const used = () => lens ? {...layout,areas:{top:[lens.filter(v=>['markup','measure','comments'].includes(v))],bottom:[],left:lens.filter(v=>['filters','project','pages','pdf'].includes(v)),right:[]},floating:{}} : phone.matches ? {...layout, areas: PHONE, floating: {}} : layout;      // the arrangement on screen
  function where(id, from = layout) {
    for (const area of ROWS) for (const [row, ids] of from.areas[area].entries()) if (ids.includes(id)) return {area, row, index: ids.indexOf(id)};
    for (const area of SIDES) if (from.areas[area].includes(id)) return {area, index: from.areas[area].indexOf(id)};
    return {area: 'float'};
  }
  function fill(parent, children) {
    // Touch the page only where the arrangement differs from what is drawn, so focus and scrolling survive a change elsewhere.
    const now = [...parent.children];
    if (now.length !== children.length || now.some((node, i) => node !== children[i])) parent.replaceChildren(...children);
  }
  function arrange() {
    const use = used(), placed = new Set();
    const nodes = ids => ids.filter(visible).map(id => { placed.add(id); return frames.get(id).el; });
    for (const area of ROWS) {
      const rows = use.areas[area].map(nodes).filter(row => row.length);
      while (rowNodes[area].length < rows.length) { const row = document.createElement('div'); row.className = 'dock-row'; rowNodes[area].push(row); }
      rows.forEach((row, i) => fill(rowNodes[area][i], row));
      fill(docks[area], rowNodes[area].slice(0, rows.length));
    }
    for (const area of SIDES) fill(docks[area], nodes(use.areas[area]));
    fill(floats, nodes(Object.keys(use.floating)));
    for (const [id, frame] of frames) {
      const {el, grip, title} = frame, spot = where(id, use), shut = !lens && layout.collapsed.includes(id), locked = !!lens || layout.locked.includes(id);
      if (!placed.has(id) && el.parentElement !== parts) parts.append(el);          // out of sight, still in the page for the scripts that fill it
      el.dataset.area = placed.has(id) ? spot.area : 'none';
      el.classList.toggle('collapsed', shut); el.classList.toggle('locked', locked);
      title.setAttribute('aria-expanded', String(!shut));
      title.title = shut ? 'Show the ' + BY_ID[id].title + ' tools' : 'Collapse to its name';
      grip.innerHTML = locked ? LOCK : GRIP;
      grip.setAttribute('aria-label', BY_ID[id].title + ' module: ' + (locked ? 'locked in place. Options' : 'move or options'));
      grip.title = locked ? 'Locked in place. Click for options.' : 'Drag to move. Click for options.';
    }
    for (const area of [...ROWS, ...SIDES]) { docks[area].classList.toggle('vacant', !docks[area].children.length); app.classList.toggle('has-' + area, !!docks[area].children.length); }
    app.classList.toggle('sheet-mode', sheet);
    for (const side of SIDES) app.style.setProperty('--dock-' + side, layout.sizes[side] + 'px');
    const button = document.getElementById('layout-button');
    if (button) { const n = layout.hidden.length; button.dataset.hidden = n || ''; button.title = 'Show, hide, lock or reset the tool modules' + (n ? '. ' + n + (n === 1 ? ' module is hidden.' : ' modules are hidden.') : ''); }
    settleFloats();
    if (!quiet) for (const heard of listeners) heard();
  }
  function settleFloats() {
    // A floating module keeps its place as a share of the workspace and always stays wholly in view.
    const w = app.clientWidth, h = app.clientHeight;
    for (const el of floats.children) {
      if (move?.started && move.id === el.dataset.module) continue;
      const spot = layout.floating[el.dataset.module]; if (!spot) continue;
      el.style.left = clamp(spot.x * w, 4, Math.max(4, w - el.offsetWidth - 4)) + 'px';
      el.style.top = clamp(spot.y * h, 4, Math.max(4, h - el.offsetHeight - 4)) + 'px';
    }
  }
  new ResizeObserver(settleFloats).observe(app);
  phone.addEventListener('change', arrange);

  // --- saving -----------------------------------------------------------------------------------------------------
  function adopt(saved) {
    revision = saved.revision ?? revision;
    const next = tidy(saved);
    pref('layout', JSON.stringify(next));
    if (same(next, layout)) return;
    layout = next; arrange();
  }
  function change(patch) {
    /* Apply a change here at once and ask the service to save it. patch holds whole parts of the layout: areas and
       floating together, or one of the lists, or sizes. */
    const next = tidy({...layout, ...patch});
    if (same(next, layout)) return;
    layout = next; pref('layout', JSON.stringify(layout)); arrange();
    waiting++;
    const sent = Object.fromEntries(Object.keys(patch).map(key => [key, layout[key]]));
    chain = chain.then(() => api('layout_set', sent)).then(saved => { waiting--; if (waiting) revision = saved.revision; else adopt(saved); },
      error => { waiting--; flash('The layout change was not saved. ' + error.message); if (!waiting) return load().catch(() => {}); });
    return chain;
  }
  async function load() { const saved = await api('layout_get'); if (!waiting && !move?.started) adopt(saved); }
  function reset() {
    waiting++;
    chain = chain.then(() => api('layout_reset')).then(saved => { waiting--; adopt(saved); flash('The layout is back to its default.'); },
      error => { waiting--; flash('The layout was not reset. ' + error.message); });
    return chain;
  }
  function toggle(key, id, on) {
    const has = layout[key].includes(id), next = on ?? !has;
    if (next !== has) change({[key]: next ? [...layout[key], id] : layout[key].filter(other => other !== id)});
  }
  function without(id) {
    // The arrangement with one module taken out, rows kept as they are so places in them still mean what the screen shows.
    const next = {areas: copy(layout.areas), floating: copy(layout.floating)};
    for (const area of ROWS) next.areas[area] = next.areas[area].map(row => row.filter(other => other !== id));
    for (const area of SIDES) next.areas[area] = next.areas[area].filter(other => other !== id);
    delete next.floating[id];
    return next;
  }
  function settle(id, target) {
    /* Put a module where a drop or a menu choice says. target names a dock and a neighbour: {area, before} or
       {area, after} place it beside a module, {area, fresh, before} starts a row above that module's row, a target
       with only an area goes last, and {area: 'float', x, y} lets it float. */
    const next = without(id), spot = target.before || target.after ? where(target.before || target.after, next) : null;
    if (target.area === 'float') next.floating[id] = {x: clamp(target.x, 0, 1), y: clamp(target.y, 0, 1)};
    else if (SIDES.includes(target.area)) {
      const list = next.areas[target.area];
      list.splice(spot?.area === target.area ? spot.index + (target.after ? 1 : 0) : list.length, 0, id);
    } else {
      const rows = next.areas[target.area], here = spot?.area === target.area;
      if (target.fresh || !here) rows.splice(here ? spot.row : rows.length, 0, [id]);
      else rows[spot.row].splice(spot.index + (target.after ? 1 : 0), 0, id);
    }
    return change(next);
  }

  // --- moving a module with the pointer -----------------------------------------------------------------------------
  const box = node => node.getBoundingClientRect();
  const within = (r, x, y, reach = 0) => x >= r.left - reach && x <= r.right + reach && y >= r.top - reach && y <= r.bottom + reach;
  function press(e, id) {
    if (e.button !== 0 || phone.matches) return;
    move = {id, pointer: e.pointerId, x: e.clientX, y: e.clientY, started: false, grip: e.currentTarget};
    e.currentTarget.setPointerCapture(e.pointerId);
  }
  function drag(e) {
    if (!move || e.pointerId !== move.pointer || move.refused) return;
    if (!move.started) {
      if (Math.hypot(e.clientX - move.x, e.clientY - move.y) < START) return;
      if (layout.locked.includes(move.id)) { move.refused = true; flash(BY_ID[move.id].title + ' is locked in place. Click its handle to unlock it.'); return; }
      begin();
    }
    track(e.clientX, e.clientY);
  }
  function begin() {
    const {el} = frames.get(move.id), r = box(el);
    move.started = true;
    move.floating = el.parentElement === floats;
    move.grab = move.floating ? [move.x - r.left, move.y - r.top] : [14, 14];
    move.size = [r.width, r.height];
    el.classList.add('moving'); app.classList.add('arranging');
    move.mark = document.createElement('div'); move.mark.className = 'drop-mark'; move.mark.hidden = true; document.body.append(move.mark);
    if (!move.floating) {
      move.ghost = document.createElement('div'); move.ghost.className = 'module-ghost'; move.ghost.textContent = BY_ID[move.id].title;
      document.body.append(move.ghost);
    }
    document.addEventListener('keydown', escape, true);
  }
  function others(parent) { return [...parent.children].filter(node => node.classList.contains('module') && node.dataset.module !== move.id); }
  function target(x, y) {
    /* What lies under the pointer: a place in a dock, or open workspace where the module would float. */
    for (const area of SIDES) {
      const dock = docks[area], r = box(dock);
      if (!within(r, x, y, 8)) continue;
      const list = others(dock), next = list.find(node => y < box(node).top + box(node).height / 2), last = list.at(-1);
      const line = next ? box(next).top : last ? Math.min(box(last).bottom, r.bottom - 4) : r.top + 3;          // the last module may fill the dock to its foot
      return {area, ...(next ? {before: next.dataset.module} : {}), mark: [r.left + 3, line - 1.5, r.width - 6, 3]};
    }
    for (const area of ROWS) {
      const dock = docks[area], r = box(dock);
      if (!within(r, x, y, 8)) continue;
      const rows = [...dock.children].map(node => ({node, r: box(node), list: others(node)}));
      const across = line => [r.left + 3, line - 1.5, r.width - 6, 3];
      if (!rows.length) return {area, fresh: true, mark: across(r.top + r.height / 2)};
      for (const [i, row] of rows.entries()) {
        const first = row.list[0] || rows.slice(i + 1).flatMap(other => other.list)[0];          // the module a new row would go above
        if (y < row.r.top + 6) return {area, fresh: true, ...(first ? {before: first.dataset.module} : {}), mark: across(row.r.top)};
        if (y > row.r.bottom - 6 && i < rows.length - 1) continue;
        if (y > row.r.bottom - 6) break;
        if (!row.list.length) return null;                                                          // its own row, with nothing else in it
        // A row that has wrapped is read line by line: past the end of a line means after its last module.
        const at = row.list.findIndex(node => { const b = box(node); return y < b.top || y <= b.bottom && x < b.left + b.width / 2; });
        const after = at < 0 || at > 0 && y < box(row.list[at]).top, beside = row.list[at < 0 ? row.list.length - 1 : after ? at - 1 : at], b = box(beside);
        return {area, [after ? 'after' : 'before']: beside.dataset.module, mark: [(after ? b.right : b.left) - 1.5, b.top + 3, 3, b.height - 6]};
      }
      return {area, fresh: true, mark: across(rows.at(-1).r.bottom)};
    }
    const a = box(app), [w, h] = move.floating ? move.size : [0, 0];
    let left = x - move.grab[0] - a.left, top = y - move.grab[1] - a.top;
    if (move.floating) [left, top] = snap(left, top, w, h, a);
    return {area: 'float', left, top, x: left / a.width, y: top / a.height};
  }
  function snap(left, top, w, h, a) {
    /* A floating module comes to rest against the edges of the sheet area and of the other floating modules. */
    const stage = box(app.querySelector('.center > main'));
    const xs = [stage.left - a.left + GAP, stage.right - a.left - w - GAP], ys = [stage.top - a.top + GAP, stage.bottom - a.top - h - GAP];
    for (const other of floats.children) {
      if (other.dataset.module === move.id) continue;
      const o = box(other), l = o.left - a.left, t = o.top - a.top;
      if (top < t + o.height + 40 && top + h > t - 40) xs.push(l, l + o.width - w, l + o.width + GAP, l - w - GAP);
      if (left < l + o.width + 40 && left + w > l - 40) ys.push(t, t + o.height - h, t + o.height + GAP, t - h - GAP);
    }
    const near = (value, list) => list.reduce((best, v) => Math.abs(v - value) < Math.abs(best - value) ? v : best, Infinity);
    const nx = near(left, xs), ny = near(top, ys);
    return [Math.abs(nx - left) <= SNAP ? nx : left, Math.abs(ny - top) <= SNAP ? ny : top];
  }
  function track(x, y) {
    const t = move.target = target(x, y), {el} = frames.get(move.id);
    for (const area of [...ROWS, ...SIDES]) docks[area].classList.toggle('target', t?.area === area);
    move.mark.hidden = !t?.mark;
    if (t?.mark) Object.assign(move.mark.style, {left: t.mark[0] + 'px', top: t.mark[1] + 'px', width: t.mark[2] + 'px', height: t.mark[3] + 'px'});
    if (move.ghost) { move.ghost.style.left = x + 12 + 'px'; move.ghost.style.top = y + 14 + 'px'; move.ghost.classList.toggle('afloat', t?.area === 'float'); }
    else {
      // A module that already floats is moved itself, so its edges can be lined up by eye.
      const a = box(app), free = t?.area === 'float';
      el.style.left = (free ? t.left : x - move.grab[0] - a.left) + 'px'; el.style.top = (free ? t.top : y - move.grab[1] - a.top) + 'px';
    }
  }
  function finish() {
    const done = move; move = null;
    if (!done) return null;
    if (done.grip.hasPointerCapture?.(done.pointer)) done.grip.releasePointerCapture(done.pointer);
    if (done.started || done.refused) carried = {id: done.id, at: Date.now()};
    if (!done.started) return done;
    frames.get(done.id).el.classList.remove('moving'); app.classList.remove('arranging');
    for (const area of [...ROWS, ...SIDES]) docks[area].classList.remove('target');
    done.mark?.remove(); done.ghost?.remove();
    document.removeEventListener('keydown', escape, true);
    return done;
  }
  function release(e) {
    if (!move || e.pointerId !== move.pointer) return;
    const done = finish();
    if (!done.started) return;
    if (done.target) settle(done.id, done.target);
    settleFloats();
  }
  function cancel() { if (finish()?.started) settleFloats(); }
  function escape(e) { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); cancel(); } }

  // --- the same choices without dragging -----------------------------------------------------------------------------
  function step(id, by) {
    /* Move a module one place earlier or later among the modules on show beside it. */
    const spot = where(id); if (spot.area === 'float') return;
    const list = (ROWS.includes(spot.area) ? layout.areas[spot.area][spot.row] : layout.areas[spot.area]).filter(other => other === id || visible(other));
    const other = list[list.indexOf(id) + by];
    if (other) settle(id, {area: spot.area, [by < 0 ? 'before' : 'after']: other});
  }
  function neighbours(id) {
    const spot = where(id); if (spot.area === 'float') return [false, false];
    const list = (ROWS.includes(spot.area) ? layout.areas[spot.area][spot.row] : layout.areas[spot.area]).filter(other => other === id || visible(other)), at = list.indexOf(id);
    return [at > 0, at < list.length - 1];
  }
  function nudge(e, id) {
    // With the handle in focus, Alt and an arrow key moves the module among its neighbours.
    if (!e.altKey || phone.matches || layout.locked.includes(id)) return;
    const spot = where(id), along = ROWS.includes(spot.area) ? ['ArrowLeft', 'ArrowRight'] : ['ArrowUp', 'ArrowDown'], by = along.indexOf(e.key);
    if (by < 0) return;
    e.preventDefault(); step(id, by ? 1 : -1); frames.get(id).grip.focus();
  }
  function moduleMenu(id) {
    const {grip} = frames.get(id), r = box(grip), def = BY_ID[id], spot = where(id), locked = layout.locked.includes(id), [earlier, later] = neighbours(id);
    const entries = [
      {label: layout.collapsed.includes(id) ? 'Expand' : 'Collapse', run: () => toggle('collapsed', id)},
      {label: 'Hide', run: () => toggle('hidden', id, true)},
    ];
    if (!phone.matches) entries.push(
      {label: locked ? 'Unlock' : 'Lock in place', run: () => toggle('locked', id)}, null,
      {label: 'Move earlier', keys: 'Alt+←', disabled: locked || !earlier, run: () => step(id, -1)},
      {label: 'Move later', keys: 'Alt+→', disabled: locked || !later, run: () => step(id, 1)}, null,
      ...Object.entries(WORDS).map(([area, label]) => ({label, disabled: locked || spot.area === area && (SIDES.includes(area) || layout.areas[area][spot.row].length === 1), run: () => settle(id, {area, fresh: true})})),
      {label: 'Float over the sheet', disabled: locked || spot.area === 'float', run: () => settle(id, {area: 'float', x: .3, y: .22})});
    showMenu(r.left, r.bottom + 4, entries, () => { if (grip.isConnected && !grip.closest('[hidden]')) grip.focus({preventScroll: true}); }, def.title + ' module');
  }
  function layoutMenu(anchor) {
    const r = box(anchor), all = layout.locked.length === IDS.length;
    const entries = MODULES.map(def => ({label: (layout.hidden.includes(def.id) ? 'Show ' : 'Hide ') + def.title, keys: layout.hidden.includes(def.id) ? 'hidden' : '', run: () => toggle('hidden', def.id)}));
    if (!phone.matches) entries.push(null, {label: all ? 'Unlock every module' : 'Lock every module', run: () => change({locked: all ? [] : IDS})});
    entries.push(null, {label: 'Reset to the default layout', run: reset});
    showMenu(r.left, r.bottom + 6, entries, () => anchor.focus({preventScroll: true}), 'Layout');
  }

  // --- the width of a side dock --------------------------------------------------------------------------------------
  for (const sizer of app.querySelectorAll('.dock-sizer')) {
    const side = sizer.dataset.size;
    const width = x => { const a = box(app); return clamp(Math.round(side === 'left' ? x - a.left : a.right - x), MIN_SIDE, Math.max(MIN_SIDE, Math.min(MAX_SIDE, a.width - 420))); };
    let held = null;
    sizer.addEventListener('pointerdown', e => { if (e.button !== 0) return; held = e.pointerId; sizer.setPointerCapture(held); app.classList.add('sizing'); e.preventDefault(); });
    sizer.addEventListener('pointermove', e => { if (e.pointerId === held) app.style.setProperty('--dock-' + side, width(e.clientX) + 'px'); });
    const done = e => { if (e.pointerId !== held) return; held = null; app.classList.remove('sizing'); change({sizes: {...layout.sizes, [side]: width(e.clientX)}}); arrange(); };
    sizer.addEventListener('pointerup', done); sizer.addEventListener('pointercancel', done);
    sizer.addEventListener('keydown', e => {
      const by = {ArrowLeft: -16, ArrowRight: 16}[e.key]; if (!by) return;
      e.preventDefault(); change({sizes: {...layout.sizes, [side]: clamp(layout.sizes[side] + (side === 'left' ? by : -by), MIN_SIDE, MAX_SIDE)}});
    });
  }

  quiet = true; arrange(); quiet = false;
  return {
    body: id => frames.get(id).body,
    // A simplified view never rewrites the user's saved expert arrangement.
    present(ids){ if(JSON.stringify(lens)!==JSON.stringify(ids)){lens=ids;arrange();} },
    layout: () => copy(layout),
    onChange(heard) { listeners.push(heard); },
    sheetMode(on) { if (sheet !== !!on) { sheet = !!on; arrange(); } },
    shown: id => !layout.hidden.includes(id),                                          // not hidden, whether or not it is collapsed
    open: id => visible(id) && (!!lens || !layout.collapsed.includes(id)),                         // its tools are on screen
    show(id, on = true) { if (on && layout.collapsed.includes(id)) change({hidden: layout.hidden.filter(other => other !== id), collapsed: layout.collapsed.filter(other => other !== id)}); else toggle('hidden', id, !on); },
    sync(next) { if (next !== undefined && next !== revision && !waiting && !move?.started) load().catch(() => {}); },
    load, reset, menu: layoutMenu,
  };
}

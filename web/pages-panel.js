/* The Pages module: a thumbnail of every page of the open PDF, as the page thumbnails of a PDF editor show them.

   A click opens a page; Ctrl+click and Shift+click choose several. Dragging puts pages in a new order, and a drag
   with Ctrl held copies them. Pages copied here, in this PDF or another one, and a PDF file copied in Windows are
   pasted in with Ctrl+V. A right-click opens the page actions: copy, paste, insert, extract and delete.
   Every change is a pages_ operation of the service, which an agent can make too, and Undo takes it back. What is
   drawn and pinned on a page moves with it. */
import {TOUCH_QUERY} from './touch.js';
import {AnnotationMode} from './vendor/pdf.min.mjs';
import {showMenu} from './markup-menu.js';
import {ask, canChooseFiles, chooseFile, download, fetchPdf, writeFile} from './save-pdf.js';

export const PAGES_MIME = 'application/x-markzeropdf-pages';
const SIZES = [90, 130, 190];                     // thumbnail widths, in screen pixels
const MAC = /Mac|iPhone|iPad/.test(navigator.platform || '');
const MOD = MAC ? '⌘' : 'Ctrl+';
const isPdf = file => /\.pdf$/i.test(file.name) || file.type === 'application/pdf';
const icon = body => '<svg viewBox="0 0 20 20" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + body + '</svg>';
const ICONS = {
  insert: icon('<path d="M5 2.5h6.5L15 6v11.5H5z"/><path d="M11.5 2.5V6H15M10 8.5v6M7 11.5h6"/>'),
  extract: icon('<path d="M11 17.5H4.5v-15H11l3.5 3.5V9"/><path d="M11 2.5V6h3.5M12 14h6M15.5 11.5L18 14l-2.5 2.5"/>'),
  trash: icon('<path d="M4 6h12M8 6V4h4v2M6 6l.7 10.5h6.6L14 6"/>'),
};

/** Page numbers as a reader writes them: 3, 5-7 and 9. */
export function pageWords(list) {
  const runs = [];
  for (const n of [...list].sort((a, b) => a - b)) { const last = runs.at(-1); if (last && n === last[1] + 1) last[1] = n; else runs.push([n, n]); }
  const parts = runs.map(([a, b]) => a === b ? String(a) : a + '-' + b);
  return parts.length > 1 ? parts.slice(0, -1).join(', ') + ' and ' + parts.at(-1) : parts[0] || '';
}
const named = list => (list.length === 1 ? 'page ' : 'pages ') + pageWords(list);
const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many);
/** Page numbers typed as 1, 3-5. Returns the numbers in the order written, or an error message. */
export function readPages(text, count) {
  const out = [];
  for (const part of String(text).split(/[,;\s]+/).filter(Boolean)) {
    const m = /^(\d+)(?:-(\d+))?$/.exec(part);
    if (!m) return 'Write the pages as numbers and ranges, such as 1, 3-5.';
    const a = Number(m[1]), b = Number(m[2] || m[1]);
    if (a < 1 || b < a || b > count) return 'Pages ' + part + ' are not all in this PDF, which has ' + plural(count, 'page', 'pages') + '.';
    for (let n = a; n <= b; n++) if (!out.includes(n)) out.push(n);
  }
  return out.length ? out : 'Name the pages, such as 1, 3-5.';
}
const stem = name => String(name || 'PDF').replace(/\.pdf$/i, '') || 'PDF';
export const extractName = (name, list) => stem(name) + ' - ' + (list.length <= 12 ? named(list) : plural(list.length, 'page', 'pages')) + '.pdf';

function readClip(text) {
  try {
    const clip = JSON.parse(text || 'null');
    return clip && typeof clip.review === 'string' && typeof clip.doc === 'string' && Array.isArray(clip.pages) && clip.pages.length && clip.pages.every(Number.isInteger) ? clip : null;
  } catch { return null; }
}

export function pagesPanel(host) {
  /* host: {api, flash, modal, closeModal, esc, pdf(review, doc), marks(), go(page), changed(result), historyChanged(),
     undoRedo(redo), open() (whether the module is on screen), fileLimit(), toBase64(file)} */
  const root = document.createElement('div');
  root.className = 'pages-panel';
  root.innerHTML = '<div class="pages-bar" role="toolbar" aria-label="Page tools"><span class="pages-count" aria-live="polite"></span>' +
    '<button type="button" data-pages="insert" title="Insert pages from a PDF file after the selected page" aria-label="Insert pages from a PDF file">' + ICONS.insert + '</button>' +
    '<button type="button" data-pages="extract" title="Extract the selected pages as a new PDF" aria-label="Extract the selected pages">' + ICONS.extract + '</button>' +
    '<button type="button" data-pages="delete" title="Delete the selected pages (Delete)" aria-label="Delete the selected pages">' + ICONS.trash + '</button>' +
    '<span class="pages-size"><button type="button" data-pages="smaller" title="Smaller thumbnails" aria-label="Smaller thumbnails">−</button>' +
    '<button type="button" data-pages="larger" title="Larger thumbnails" aria-label="Larger thumbnails">+</button></span></div>' +
    '<div class="pages-grid" role="listbox" aria-label="Pages. Drag to put them in a new order. Right-click for more." aria-multiselectable="true" tabindex="0"></div>' +
    '<input type="file" accept="application/pdf,.pdf" data-pages-file hidden aria-label="PDF to insert pages from">';
  const grid = root.querySelector('.pages-grid'), counter = root.querySelector('.pages-count'), picker = root.querySelector('[data-pages-file]');
  const marker = document.createElement('div');
  marker.className = 'pages-drop'; marker.hidden = true;
  const pref = (k, v) => { try { return v === undefined ? localStorage.getItem('markzeropdf.pages.' + k) : localStorage.setItem('markzeropdf.pages.' + k, v); } catch { return null; } };

  let where = null;            // the PDF on screen: {review, doc, sha, name, label, pages, page}
  let info = null;             // pages_list: what is recorded on each page, and the page change undo and redo would take back
  let selected = new Set(), anchor = 0, focus = 0, busy = 0, built = '', seq = 0, shownPage = 0, insertAt = 0;
  let size = Math.max(0, Math.min(SIZES.length - 1, Number(pref('size') ?? 1)));
  let carried = null;          // thumbnails already drawn, carried to the pages' new places after a change made here
  let drag = null, listing = 0, listTimer = 0;
  const items = new Map();     // page number -> its thumbnail
  const queue = new Set(), near = new Set(), rendered = new Map();
  // Only a small working set owns pixels. Keep the light page placeholders
  // for native scrolling, focus, selection and drag/drop across long ranges.
  const pixels = 12_000_000;
  let used = 0;
  function evict(){
    for(const [n,area] of rendered){
      if(used<=pixels&&rendered.size<=32)break;
      if(near.has(n))continue;
      const el=items.get(n);
      if(el){el.firstChild.replaceChildren();delete el.dataset.drawn}
      rendered.delete(n);used-=area;
    }
  }
  function touch(n){
    const canvas=items.get(n)?.firstChild.querySelector('canvas');
    if(!canvas)return;
    used-=rendered.get(n)||0;rendered.delete(n);
    const area=canvas.width*canvas.height;
    rendered.set(n,area);used+=area;evict();
  }
  function resetViews(){
    seq++;queue.clear();near.clear();used=0;rendered.clear();
  }
  let drawing = 0;
  // Thumbnails are drawn as they come into view, and a little ahead of it, so a long PDF opens at once.
  const observer = new IntersectionObserver(entries => {
    for(const entry of entries){
      const n=Number(entry.target.dataset.page);
      if(items.get(n)!==entry.target)continue;
      if(entry.isIntersecting){near.add(n);touch(n);want(n)}
      else {near.delete(n);queue.delete(n)}
    }
    evict();
  }, {root: grid, rootMargin: '400px'});

  // --- what is on screen ---------------------------------------------------------------------------------------
  const sorted = () => [...selected].sort((a, b) => a - b);
  const count = () => where?.pages.length || 0;
  function show(next) {
    // Called whenever the review screen is drawn. The thumbnails are made again only when the PDF itself changed.
    if (!next) { resetViews();where = null; info = null; built = ''; for (const el of items.values()) observer.unobserve(el); items.clear(); grid.replaceChildren(); counter.textContent = ''; return; }
    const key = [next.review, next.doc, next.sha, host.marks()].join('/'), newDoc = !where || where.review !== next.review || where.doc !== next.doc;
    where = next;
    if (newDoc) { selected = new Set([next.page]); anchor = focus = next.page; info = null; }
    if (key !== built) { built = key; build(); list(); }
    current();
  }
  function build() {
    resetViews();
    for (const el of items.values()) observer.unobserve(el);
    items.clear();
    const keep = carried?.sha === where.sha ? carried : null;
    carried = null;
    for (const n of [...selected]) if (n > count()) selected.delete(n);
    if (!selected.size) selected.add(Math.min(where.page, count()));
    focus = Math.min(focus || 1, count()); anchor = Math.min(anchor || 1, count());
    grid.style.setProperty('--thumb', SIZES[size] + 'px');
    const nodes = where.pages.map((g, i) => {
      const n = i + 1, el = document.createElement('div');
      el.className = 'page-thumb'; el.id = 'page-thumb-' + n; el.dataset.page = n;
      el.setAttribute('role', 'option'); el.draggable = true;
      el.innerHTML = '<div class="thumb-paper"></div><div class="thumb-label"><span class="thumb-number">' + n + '</span><span class="thumb-badges"></span></div>';
      const paper = el.firstChild;
      paper.style.aspectRatio = (g.w || 612) + ' / ' + (g.h || 792);
      const old = keep?.canvases.get(n);
      if (old) { paper.append(old); el.dataset.drawn = keep.size; }
      items.set(n, el); if(el.dataset.drawn)touch(n);observer.observe(el);
      return el;
    });
    grid.replaceChildren(...nodes, marker);
    paintSelection(); badges(); tools();
  }
  function current() {
    // The page on the sheet is marked, and kept in view when it changes.
    const page = where?.page;
    for (const [n, el] of items) { el.classList.toggle('current', n === page); if (n === page) el.setAttribute('aria-current', 'page'); else el.removeAttribute('aria-current'); }
    if (page && page !== shownPage && host.open()) items.get(page)?.scrollIntoView({block: 'nearest'});
    shownPage = page || 0;
  }
  function paintSelection() {
    for (const [n, el] of items) { const on = selected.has(n); el.classList.toggle('selected', on); el.setAttribute('aria-selected', String(on)); el.classList.toggle('focused', n === focus); }
    if (focus && items.has(focus)) grid.setAttribute('aria-activedescendant', 'page-thumb-' + focus); else grid.removeAttribute('aria-activedescendant');
    tools();
  }
  function tools() {
    const n = count(), chosen = selected.size;
    counter.textContent = n ? plural(n, 'page', 'pages') + (chosen > 1 ? ' · ' + chosen + ' selected' : '') : '';
    root.querySelector('[data-pages=delete]').disabled = !n || !chosen || chosen >= n || !!busy;
    root.querySelector('[data-pages=extract]').disabled = !n || !chosen;
    root.querySelector('[data-pages=insert]').disabled = !n || !!busy;
    root.querySelector('[data-pages=smaller]').disabled = size === 0;
    root.querySelector('[data-pages=larger]').disabled = size === SIZES.length - 1;
    root.classList.toggle('busy', !!busy);
  }
  function badges() {
    // What is recorded on each page: markups and measurements, comment pins and a sheet scale.
    for (const [n, el] of items) {
      const p = info?.pages?.[n - 1], box = el.querySelector('.thumb-badges'), bits = [];
      if (p?.markups) bits.push('<span class="thumb-badge" data-badge="markups" title="' + plural(p.markups, 'markup or measurement', 'markups and measurements') + '">' + p.markups + '</span>');
      if (p?.pins) bits.push('<span class="thumb-badge" data-badge="pins" title="' + plural(p.pins, 'comment pin', 'comment pins') + '">' + p.pins + '</span>');
      const html = bits.join('');
      if (box.innerHTML !== html) box.innerHTML = html;
      el.setAttribute('aria-label', 'Page ' + n + (p?.markups ? ', ' + plural(p.markups, 'markup', 'markups') : '') + (p?.pins ? ', ' + plural(p.pins, 'comment', 'comments') : ''));
    }
  }
  async function list() {
    // Read what is recorded on the pages. Called again after changes; the last answer wins.
    if (!where) return;
    const mine = ++listing, at = where;
    try {
      const got = await host.api('pages_list', {review: at.review, id: at.doc});
      if (mine !== listing || where?.review !== at.review || where?.doc !== at.doc) return;
      info = got; badges(); host.historyChanged();
    } catch { /* the PDF may have just been removed; the screen is drawn again then */ }
  }
  function refresh() { clearTimeout(listTimer); listTimer = setTimeout(list, 250); }

  // --- thumbnails ----------------------------------------------------------------------------------------------
  function want(n) {
    const el = items.get(n);
    if (!el || Number(el.dataset.drawn) === SIZES[size] || el.dataset.queued) return;
    queue.add(n);pump();
  }
  function pump() {
    while (drawing < 2 && queue.size) {
      const n=queue.values().next().value,el=items.get(n);
      queue.delete(n);
      if(!el||!near.has(n)||el.dataset.queued)continue;
      const mine=seq,requested=SIZES[size];
      el.dataset.queued='1';drawing++;
      draw(n,el,mine).finally(()=>{
        delete el.dataset.queued;drawing--;
        if(items.get(n)===el){
          if(mine===seq&&Number(el.dataset.drawn)===requested)touch(n);
          if(near.has(n)&&(mine!==seq||requested!==SIZES[size]))want(n);
        }
        pump();
      });
    }
  }
  async function draw(n, el, mine) {
    const at = where, width = SIZES[size];
    try {
      if(host.marks()){
        const {image}=await host.api('pdf_thumbnail',{review:at.review,id:at.doc,page:n});
        if(mine!==seq)return;
        const img=new Image();img.src=image;await img.decode();
        if(mine!==seq)return;
        const canvas=document.createElement('canvas');canvas.width=img.width;canvas.height=img.height;
        canvas.getContext('2d').drawImage(img,0,0);
        el.firstChild.replaceChildren(canvas);el.dataset.drawn=width;el.classList.remove('failed');return;
      }
      const pdf = await host.pdf(at.review, at.doc), page = await pdf.getPage(n);
      if (mine !== seq) return;
      const unit = page.getViewport({scale: 1}), ratio = Math.min(devicePixelRatio || 1, 2);
      const viewport = page.getViewport({scale: width * ratio / unit.width});
      const canvas = document.createElement('canvas');
      canvas.width = Math.ceil(viewport.width); canvas.height = Math.ceil(viewport.height);
      await page.render({canvasContext: canvas.getContext('2d'), viewport, annotationMode: host.marks() ? AnnotationMode.ENABLE : AnnotationMode.DISABLE}).promise;
      if (mine !== seq) return;
      el.firstChild.replaceChildren(canvas); el.dataset.drawn = width; el.classList.remove('failed');
    } catch { if (mine === seq) el.classList.add('failed'); }
  }
  function resize(by) {
    const next = Math.max(0, Math.min(SIZES.length - 1, size + by));
    if (next === size) return;
    size = next; pref('size', size);
    grid.style.setProperty('--thumb', SIZES[size] + 'px');
    for (const el of items.values()) { observer.unobserve(el); observer.observe(el); }      // drawn again at the new size as they come into view
    tools();
  }

  // --- choosing pages ------------------------------------------------------------------------------------------
  function range(a, b, add) {
    const [lo, hi] = a < b ? [a, b] : [b, a];
    if (!add) selected = new Set();
    for (let n = lo; n <= hi; n++) selected.add(n);
  }
  function pick(n, e) {
    if (e.shiftKey) range(anchor || n, n, e.ctrlKey || e.metaKey);
    else if (e.ctrlKey || e.metaKey) { if (selected.has(n) && selected.size > 1) selected.delete(n); else selected.add(n); anchor = n; }
    else { selected = new Set([n]); anchor = n; }
    focus = n; paintSelection();
  }
  const selectAll = () => { if (!where) return; range(1, count(), false); paintSelection(); };
  const after = () => selected.size ? sorted().at(-1) + 1 : (where?.page || count()) + 1;
  function columns() {
    const list = [...items.values()];
    if (list.length < 2) return 1;
    const top = list[0].offsetTop;
    const n = list.findIndex(el => el.offsetTop !== top);
    return n < 0 ? list.length : n;
  }
  grid.addEventListener('click', e => {
    const el = e.target.closest('.page-thumb');
    if (!el || !where) return;
    const n = Number(el.dataset.page);
    pick(n, e);
    if (!e.shiftKey && !e.ctrlKey && !e.metaKey) host.go(n);
    grid.focus({preventScroll: true});
  });
  grid.addEventListener('keydown', e => {
    if (!where || e.target !== grid) return;
    const mod = e.ctrlKey || e.metaKey, k = e.key.toLowerCase();
    if (mod && (k === 'z' || k === 'y')) { e.preventDefault(); host.undoRedo(k === 'y' || e.shiftKey); return; }
    if (mod && k === 'a') { e.preventDefault(); selectAll(); return; }
    if (e.key === 'Delete' || e.key === 'Backspace') { e.preventDefault(); remove(sorted()); return; }
    if (e.key === 'Enter') { e.preventDefault(); if (focus) host.go(focus); return; }
    if (e.key === ' ') { e.preventDefault(); if (focus) pick(focus, {ctrlKey: true}); return; }
    if (e.key === 'Escape' && selected.size > 1) { e.preventDefault(); selected = new Set([focus || where.page]); paintSelection(); return; }
    const cols = columns(), step = {ArrowLeft: -1, ArrowRight: 1, ArrowUp: -cols, ArrowDown: cols, Home: -Infinity, End: Infinity}[e.key];
    if (step === undefined) return;
    e.preventDefault();
    if (e.altKey && e.key.startsWith('Arrow')) { shift(step < 0 ? -1 : 1); return; }      // Alt+arrow moves the selected pages
    const next = Math.max(1, Math.min(count(), (focus || 1) + step));
    if (e.shiftKey) range(anchor || next, next, mod);
    else if (!mod) { selected = new Set([next]); anchor = next; }
    focus = next; paintSelection();
    items.get(next)?.scrollIntoView({block: 'nearest'});
  });
  grid.addEventListener('dblclick', e => { const el = e.target.closest('.page-thumb'); if (el) host.go(Number(el.dataset.page)); });

  // --- the page actions ----------------------------------------------------------------------------------------
  root.querySelector('.pages-bar').addEventListener('click', e => {
    const b = e.target.closest('button[data-pages]');
    if (!b || b.disabled) return;
    const act = b.dataset.pages;
    if (act === 'insert') pickFile(after());
    else if (act === 'extract') extract(sorted());
    else if (act === 'delete') remove(sorted());
    else if (act === 'smaller') resize(-1);
    else if (act === 'larger') resize(1);
  });
  grid.addEventListener('contextmenu', e => {
    if (!where) return;
    e.preventDefault();
    const keyed = !e.clientX && !e.clientY;           // the menu key of the keyboard: the menu is for the page in focus
    const el = e.target.closest('.page-thumb') || (keyed && items.get(focus)) || null, n = el ? Number(el.dataset.page) : 0;
    if (n && !selected.has(n)) { selected = new Set([n]); anchor = n; }
    if (n) focus = n;
    paintSelection();
    const chosen = sorted(), many = chosen.length > 1, clip = held(), first = chosen[0] || 1, last = chosen.at(-1) || count();
    const box = el?.getBoundingClientRect();
    const x = keyed && box ? box.left + box.width / 2 : e.clientX, y = keyed && box ? box.top + box.height / 2 : e.clientY;
    const entries = [];
    if (n) entries.push({label: 'Go to page ' + n, run: () => host.go(n)}, null);
    // A finger cannot drag a page as a mouse does: on a touch screen the menu moves the chosen pages instead.
    if (chosen.length && matchMedia(TOUCH_QUERY).matches) entries.push(
      {label: many ? 'Move ' + chosen.length + ' pages earlier' : 'Move page earlier', run: () => shift(-1), disabled: first <= 1 && chosen.every((p, i) => p === i + 1)},
      {label: many ? 'Move ' + chosen.length + ' pages later' : 'Move page later', run: () => shift(1), disabled: last >= count() && chosen.every((p, i) => p === count() - chosen.length + 1 + i)}, null);
    entries.push({label: many ? 'Copy ' + chosen.length + ' pages' : 'Copy page', keys: MOD + 'C', run: () => copy(chosen), disabled: !chosen.length},
      {label: 'Paste before', run: () => paste(clip, first), disabled: !clip},
      {label: 'Paste after', keys: MOD + 'V', run: () => paste(clip, last + 1), disabled: !clip},
      {label: 'Insert pages from a file…', run: () => pickFile(last + 1)}, null,
      {label: many ? 'Extract ' + chosen.length + ' pages…' : 'Extract page…', run: () => extract(chosen), disabled: !chosen.length},
      {label: many ? 'Delete ' + chosen.length + ' pages' : 'Delete page', keys: 'Delete', run: () => remove(chosen), disabled: !chosen.length || chosen.length >= count()}, null,
      {label: 'Select all pages', keys: MOD + 'A', run: selectAll});
    showMenu(x, y, entries, () => grid.focus({preventScroll: true}), 'Page actions');
  });

  async function change(op, params, choose) {
    // Make one page change. The screen then shows the PDF as it is now; choose says which pages to select in it.
    if (!where) return null;
    const at = where;
    busy++; tools();
    try {
      const result = await host.api(op, {review: at.review, id: at.doc, ...params});
      if (result.changed === false) return result;
      if (where?.review === at.review && where?.doc === at.doc) {
        const map = new Map(result.map || []);
        // The thumbnails already drawn move with their pages, so the panel does not go blank while it draws the rest.
        const canvases = new Map();
        for (const [old, now] of map) { const c = items.get(old)?.querySelector('canvas'); if (c && Number(items.get(old).dataset.drawn) === SIZES[size]) canvases.set(now, c); }
        carried = {sha: result.sha256, canvases, size: SIZES[size]};
        const next = choose ? choose(map, result) : [...selected].map(n => map.get(n)).filter(Boolean);
        selected = new Set(next.filter(n => n >= 1 && n <= result.count));
        if (!selected.size) selected.add(Math.min(sorted()[0] || 1, result.count));
        focus = anchor = sorted()[0];
        info = {...(info || {}), undo: result.undo, redo: result.redo};
      }
      await host.changed(result);
      host.flash(result.text);
      list();
      return result;
    } catch (e) { host.flash(e.message); return null; }
    finally { busy--; tools(); host.historyChanged(); }
  }
  function moveTo(pages, at) {
    // Put the pages before page at, in their order, and the rest around them as they were.
    const moving = new Set(pages), rest = [];
    for (let n = 1; n <= count(); n++) if (!moving.has(n)) rest.push(n);
    const before = rest.filter(n => n < at).length;
    const order = [...rest.slice(0, before), ...pages, ...rest.slice(before)];
    if (order.every((n, i) => n === i + 1)) return null;
    return change('pages_order', {order}, map => pages.map(p => map.get(p)));
  }
  function shift(by) {
    // Move the selected pages one place earlier or later.
    const order = Array.from({length: count()}, (_, i) => i + 1);
    if (by < 0) { for (let i = 1; i < order.length; i++) if (selected.has(order[i]) && !selected.has(order[i - 1])) [order[i - 1], order[i]] = [order[i], order[i - 1]]; }
    else for (let i = order.length - 2; i >= 0; i--) if (selected.has(order[i]) && !selected.has(order[i + 1])) [order[i + 1], order[i]] = [order[i], order[i + 1]];
    if (order.every((n, i) => n === i + 1)) return null;
    const pages = sorted();
    return change('pages_order', {order}, map => pages.map(p => map.get(p)));
  }
  async function remove(chosen) {
    if (!where || !chosen.length || busy) return;
    if (chosen.length >= count()) { host.flash('A PDF keeps at least one page. To take the whole PDF away, delete it or remove it from the review.'); return; }
    let marks = 0, pins = 0;
    for (const n of chosen) { marks += info?.pages?.[n - 1]?.markups || 0; pins += info?.pages?.[n - 1]?.pins || 0; }
    const one = chosen.length === 1, lines = [];
    if (marks) lines.push(plural(marks, 'markup or measurement', 'markups and measurements') + ' on ' + (one ? 'it' : 'them') + ' will be deleted with ' + (one ? 'it.' : 'them.'));
    if (pins) lines.push(plural(pins, 'comment pin', 'comment pins') + ' will leave the sheet. The comments stay in the review, off the sheet.');
    lines.push('Undo (' + MOD + 'Z) puts ' + (marks || pins ? 'everything' : one ? 'it' : 'them') + ' back.');
    const choice = await ask(host, 'Delete ' + named(chosen) + ' of ' + where.label + '?', lines, [['delete', one ? 'Delete page' : 'Delete ' + chosen.length + ' pages', true], ['', 'Cancel']]);
    grid.focus({preventScroll: true});
    if (choice !== 'delete') return;
    await change('pages_delete', {pages: chosen, markups: true, unpin: true}, () => [Math.min(chosen[0], count() - chosen.length)]);
  }

  // --- copying, pasting and inserting --------------------------------------------------------------------------
  let clip = null;
  function held() { return readClip(pref('clip.data')) || clip; }
  function copy(chosen, data) {
    if (!where || !chosen.length) return;
    clip = {review: where.review, doc: where.doc, sha: where.sha, pages: chosen, name: where.label};
    pref('clip.data', JSON.stringify(clip));          // other windows of MarkZeroPDF can paste them too
    if (data) { data.setData(PAGES_MIME, JSON.stringify(clip)); data.setData('text/plain', (chosen.length === 1 ? 'Page ' : 'Pages ') + pageWords(chosen) + ' of ' + where.label); }
    host.flash((chosen.length === 1 ? 'Page ' : 'Pages ') + pageWords(chosen) + ' copied. Paste with ' + MOD + 'V, in this PDF or another one.');
  }
  async function paste(from, at) {
    // Insert copied pages, with their markups, before page at. They are taken from that PDF as it is now.
    if (!where || !from || busy) return null;
    const now = await host.api('source_get', {review: from.review, id: from.doc}).catch(() => null);
    if (!now) { host.flash('The PDF those pages were copied from is no longer in MarkZeroPDF.'); return null; }
    if (now.sha256 !== from.sha) { host.flash('The pages of ' + from.name + ' changed after they were copied. Copy them again.'); return null; }
    const params = {at, from_id: from.doc, pages: from.pages};
    if (from.review !== where.review) params.from_review = from.review;
    return change('pages_insert', params, (map, result) => Array.from({length: from.pages.length}, (_, i) => at + i).filter(n => n <= result.count));
  }
  async function insertFiles(files, at) {
    // Insert the pages of PDF files before page at, one file after the other.
    const pdfs = [...files].filter(isPdf), limit = host.fileLimit();
    if (!pdfs.length) { host.flash('Only the pages of a PDF can be inserted.'); return; }
    for (const file of pdfs) {
      if (!where) return;
      if (limit && file.size > limit) { host.flash(file.name + ' is larger than the ' + Math.floor(limit / 1048576) + ' MB MarkZeroPDF takes.'); return; }
      const before = count();
      const result = await change('pages_insert', {at, content: await host.toBase64(file), name: file.name}, (map, made) => Array.from({length: made.count - before}, (_, i) => at + i));
      if (!result) return;
      at += result.count - before;
    }
  }
  function pickFile(at) { if (!where || busy) return; insertAt = at; picker.click(); }
  picker.addEventListener('change', () => { const files = [...picker.files]; picker.value = ''; if (files.length) insertFiles(files, insertAt || after()); });
  // The clipboard of the page list is its own: what is copied or pasted here is pages, never markups of the sheet.
  grid.addEventListener('copy', e => { if (!where || !selected.size) return; e.preventDefault(); e.stopPropagation(); copy(sorted(), e.clipboardData); });
  grid.addEventListener('paste', e => {
    if (!where) return;
    e.preventDefault(); e.stopPropagation();
    pasteData(e.clipboardData, after());
  });
  function pasteData(data, at) {
    // A PDF file copied in Windows, or pages copied in MarkZeroPDF.
    const files = [...(data?.files || [])].filter(isPdf), own = readClip(data?.getData(PAGES_MIME));
    if (files.length) return insertFiles(files, at);
    if (own) return paste(own, at);
    const kept = held();
    if (kept) return paste(kept, at);
    host.flash('Copy pages here, or a PDF file in Windows, then paste them.');
    return null;
  }

  // --- dragging pages ------------------------------------------------------------------------------------------
  const carries = e => { const types = [...(e.dataTransfer?.types || [])]; return types.includes(PAGES_MIME) || types.includes('Files'); };
  function dropAt(x, y) {
    // The page the dragged pages would go before. One more than the page count puts them at the end.
    for (const el of items.values()) {
      const r = el.getBoundingClientRect();
      if (y < r.top || y <= r.bottom && x < r.left + r.width / 2) return Number(el.dataset.page);
    }
    return count() + 1;
  }
  function mark(at) {
    const list = [...items.values()];
    if (!list.length) return;
    const one = columns() === 1, box = grid.getBoundingClientRect(), target = items.get(at), r = (target || list.at(-1)).getBoundingClientRect();
    const left = r.left - box.left + grid.scrollLeft, top = r.top - box.top + grid.scrollTop;
    marker.hidden = false;
    marker.classList.toggle('across', one);
    if (one) Object.assign(marker.style, {left: left + 'px', top: (target ? top - 4 : top + r.height + 2) + 'px', width: r.width + 'px', height: '3px'});
    else Object.assign(marker.style, {left: (target ? left - 5 : left + r.width + 2) + 'px', top: top + 'px', width: '3px', height: r.height + 'px'});
  }
  grid.addEventListener('dragstart', e => {
    const el = e.target.closest('.page-thumb');
    if (!el || !where || busy) { e.preventDefault(); return; }
    const n = Number(el.dataset.page);
    if (!selected.has(n)) { selected = new Set([n]); anchor = focus = n; paintSelection(); }
    const chosen = sorted();
    drag = {review: where.review, doc: where.doc, sha: where.sha, pages: chosen, name: where.label};
    e.dataTransfer.effectAllowed = 'copyMove';
    e.dataTransfer.setData(PAGES_MIME, JSON.stringify(drag));
    e.dataTransfer.setData('text/plain', (chosen.length === 1 ? 'Page ' : 'Pages ') + pageWords(chosen) + ' of ' + where.label);
    for (const p of chosen) items.get(p)?.classList.add('dragging');
  });
  grid.addEventListener('dragend', () => { drag = null; marker.hidden = true; for (const el of grid.querySelectorAll('.dragging')) el.classList.remove('dragging'); });
  grid.addEventListener('dragover', e => {
    if (!where || busy || !carries(e)) return;
    e.preventDefault();
    const own = drag && drag.review === where.review && drag.doc === where.doc;
    e.dataTransfer.dropEffect = own && !e.ctrlKey ? 'move' : 'copy';
    mark(dropAt(e.clientX, e.clientY));
    const r = grid.getBoundingClientRect();      // near an edge, the list scrolls on
    if (e.clientY < r.top + 28) grid.scrollTop -= 14; else if (e.clientY > r.bottom - 28) grid.scrollTop += 14;
  });
  grid.addEventListener('dragleave', e => { if (!grid.contains(e.relatedTarget)) marker.hidden = true; });
  grid.addEventListener('drop', e => {
    if (!where || !carries(e)) return;
    e.preventDefault(); marker.hidden = true;
    const at = dropAt(e.clientX, e.clientY), files = [...e.dataTransfer.files].filter(isPdf);
    if (files.length) { insertFiles(files, at); return; }
    const from = readClip(e.dataTransfer.getData(PAGES_MIME));
    if (!from) { host.flash('Only PDF files and pages can be dropped here.'); return; }
    if (from.review === where.review && from.doc === where.doc && from.sha === where.sha && !e.ctrlKey) moveTo(from.pages, at);
    else paste(from, at);      // from another PDF, or with Ctrl held: a copy
  });

  // --- extracting pages ----------------------------------------------------------------------------------------
  const pagesUrl = (at, list, marks) => '/pages-pdf/' + encodeURIComponent(at.review) + '/' + encodeURIComponent(at.doc) + '?pages=' + list.join(',') + '&mode=' + encodeURIComponent(marks);
  async function saveOne(at, list, marks) {
    // Like Save As: the reviewer chooses where the new PDF goes.
    const name = extractName(at.name, list);
    if (!canChooseFiles()) { download(await fetchPdf(pagesUrl(at, list, marks)), name); host.flash(name + ' was saved to the download folder.'); return; }
    const handle = await chooseFile(name, 'markzeropdf-extract');
    if (!handle) return;
    await writeFile(handle, await fetchPdf(pagesUrl(at, list, marks)));
    host.flash('Saved ' + handle.name);
  }
  async function saveEach(at, list, marks) {
    // A PDF of its own for every page, in a folder the reviewer chooses. A name already there gets a number.
    if (typeof window.showDirectoryPicker !== 'function') {
      for (const n of list) { download(await fetchPdf(pagesUrl(at, [n], marks)), extractName(at.name, [n])); await new Promise(r => setTimeout(r, 350)); }
      host.flash(plural(list.length, 'PDF was', 'PDFs were') + ' saved to the download folder.');
      return;
    }
    let folder;
    try { folder = await window.showDirectoryPicker({id: 'markzeropdf-extract', mode: 'readwrite'}); }
    catch (e) { if (e.name === 'AbortError') return; throw e; }
    for (const n of list) {
      const name = extractName(at.name, [n]), base = name.replace(/\.pdf$/i, '');
      let free = name;
      for (let i = 2; ; i++) {
        try { await folder.getFileHandle(free); free = base + ' (' + i + ').pdf'; }
        catch (e) { if (e.name === 'NotFoundError') break; throw e; }
      }
      await writeFile(await folder.getFileHandle(free, {create: true}), await fetchPdf(pagesUrl(at, [n], marks)));
    }
    host.flash(plural(list.length, 'PDF', 'PDFs') + ' saved in ' + folder.name + '.');
  }
  function extract(chosen) {
    if (!where || !chosen.length) return;
    const at = where, run = task => task.catch(e => { if (e.name !== 'AbortError') host.flash(e.message); });
    host.modal('Extract pages', '<form class="pages-extract"><p>Makes a new PDF of pages of ' + host.esc(at.label) + '. The pages stay in this PDF as they are.</p>' +
      '<label class="field">Pages<input name="pages" autocomplete="off" value="' + host.esc(pageWords(chosen).replace(' and ', ', ')) + '"></label>' +
      '<fieldset class="pages-split"><legend>Make</legend><label><input type="radio" name="split" value="one" checked> One PDF of these pages</label>' +
      '<label><input type="radio" name="split" value="each"> A PDF of its own for each page</label></fieldset>' +
      '<label class="field">Content<select name="mode"><option value="current">Current review · edited markups</option><option value="clean">Page content only · no annotations</option><option value="source">Source annotations · includes deleted items</option></select></label>' +
      '<p class="hint">Page content keeps form fields and anything printed or flattened onto the page. It is not redaction.</p>' +
      '<p class="form-error" role="alert" hidden></p><div class="actions"><button type="submit" class="primary">Extract…</button></div></form>');
    const form = document.querySelector('.pages-extract'), error = form.querySelector('.form-error');
    form.onsubmit = e => {
      e.preventDefault();
      const list = readPages(form.elements.pages.value, at.pages.length);
      if (typeof list === 'string') { error.textContent = list; error.hidden = false; return; }
      const marks = form.elements.mode.value, each = form.elements.split.value === 'each';
      host.closeModal();
      run(each ? saveEach(at, list, marks) : saveOne(at, list, marks));
    };
  }

  return {
    element: root, show, refresh, insertFiles, pasteData,
    invalidate(){
      resetViews();
      for (const el of items.values()) {
        delete el.dataset.drawn;el.firstChild.replaceChildren();observer.unobserve(el);observer.observe(el);
      }
    },
    history: () => info ? {undo: info.undo || null, redo: info.redo || null} : {undo: null, redo: null},
    step: (redo, edit) => change(redo ? 'pages_redo' : 'pages_undo', edit ? {edit} : {}),
    busy: () => !!busy,
  };
}

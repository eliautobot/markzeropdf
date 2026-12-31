/* The Print dialog: how each sheet comes out of the printer, the printer and its paper, and how the pages are laid out
   on it. The service prints (print_start), so a job goes on when the dialog is closed; agents use the same operations. */
import {readPages} from './pages-panel.js';

const KEPT = 'markzeropdf.print';
const DEFAULTS = {printer: '', papers: {}, auto: false, orientation: 'auto', content: 'document_markups', collate: true, reverse: false,
  rotation: 0, scaling: 'fit', scale: 100, center: true, offset_x: 0, offset_y: 0, dim: false, pins: false};
const RUNNING = new Set(['preparing', 'printing']);
const inches = v => (Math.round(v * 100) / 100).toFixed(2);
const plural = (n, one, many) => n + ' ' + (n === 1 ? one : many);
const pause = ms => new Promise(done => setTimeout(done, ms));

export function printDialog(host) {
  /* host: {api, esc, flash, current() (the PDF on screen or null), view() (the part of the page the screen shows, as
     [left, top, right, bottom] fractions of it, or null)} */
  let dialog = null, form = null, at = null, view = null, printers = [], job = null;
  let sheet = 1, sheets = 1, shown = 0, timer = 0, chosen = 0;
  const papers = new Map();
  const $ = selector => dialog.querySelector(selector);

  function kept() {
    try { return {...DEFAULTS, ...JSON.parse(localStorage.getItem(KEPT) || '{}')}; } catch { return {...DEFAULTS}; }
  }
  function keep(values) { try { localStorage.setItem(KEPT, JSON.stringify(values)); } catch { /* private window */ } }

  function build() {
    dialog = document.createElement('dialog');
    dialog.id = 'print-dialog';
    dialog.className = 'print-dialog';
    dialog.setAttribute('aria-labelledby', 'print-title');
    const choice = (name, options) => '<select name="' + name + '">' + options.map(([v, t]) => '<option value="' + v + '">' + t + '</option>').join('') + '</select>';
    dialog.innerHTML = '<div class="modalhead"><h2 id="print-title">Print</h2><button type="button" class="print-close" aria-label="Close dialog">×</button></div>' +
      '<form class="print-form" novalidate><div class="print-body">' +
      '<section class="print-look" aria-label="Preview"><p class="print-name"></p>' +
      '<div class="print-sheet"><div class="print-frame"><img alt="" hidden><div class="print-area" hidden></div></div><p class="print-wait">Preparing the preview…</p></div>' +
      '<p class="print-paper"></p>' +
      '<div class="print-nav"><button type="button" data-step="-1" aria-label="Previous sheet">‹</button><span class="print-at" aria-live="polite"></span>' +
      '<button type="button" data-step="1" aria-label="Next sheet">›</button></div></section>' +
      '<div class="print-settings">' +
      '<fieldset><legend>Printer</legend><label class="field">Name<select name="printer"></select></label><p class="print-status" aria-live="polite"></p></fieldset>' +
      '<fieldset class="print-pages"><legend>Pages</legend>' +
      '<label><input type="radio" name="pages" value="all" checked> All pages <span class="muted" data-all></span></label>' +
      '<label><input type="radio" name="pages" value="current"> Current page <span class="muted" data-current></span></label>' +
      '<label title="Only the part of the current page that the screen shows"><input type="radio" name="pages" value="view"> Current view</label>' +
      '<label class="print-range"><input type="radio" name="pages" value="range"> Pages <input name="range" aria-label="Pages to print" placeholder="1-3, 5" autocomplete="off"></label></fieldset>' +
      '<fieldset><legend>Paper</legend>' +
      '<div class="print-row"><label class="field grow">Size<select name="paper"></select></label>' +
      '<label class="ai" title="For each page, the smallest paper it fits on at its own size"><input type="checkbox" name="auto"> Auto</label></div>' +
      '<label class="field">Orientation' + choice('orientation', [['auto', 'Auto, as each page is'], ['portrait', 'Portrait'], ['landscape', 'Landscape']]) + '</label></fieldset>' +
      '<fieldset><legend>Options</legend>' +
      '<label class="field">Print' + choice('content', [['document_markups', 'Current review'], ['document', 'Page content only'], ['markups', 'Markups only'], ['source', 'Source · includes deleted annotations']]) + '</label>' +
      '<div class="print-row"><label class="field print-small">Copies<input name="copies" type="number" min="1" max="999" step="1" value="1"></label>' +
      '<label class="ai"><input type="checkbox" name="collate" checked> Collate</label><label class="ai" title="The last page first"><input type="checkbox" name="reverse"> Reverse</label></div>' +
      '<label class="field">Rotation' + choice('rotation', [['0', 'None'], ['90', '90° clockwise'], ['180', '180°'], ['270', '90° counterclockwise']]) + '</label>' +
      '<label class="field">Page scaling' + choice('scaling', [['fit', 'Fit to paper'], ['actual', 'Actual size'], ['shrink', 'Shrink large pages'], ['custom', 'Custom scale']]) + '</label>' +
      '<label class="field print-small">Scale<span class="print-unit"><input name="scale" type="number" min="1" max="1000" step="1" value="100"> %</span></label>' +
      '<div class="print-row"><span class="print-label">Placement</span><label class="ai"><input type="checkbox" name="center" checked> Center on the paper</label></div>' +
      '<div class="print-row"><span class="print-label">Offset</span><label class="field print-xy">X<span class="print-unit"><input name="offset_x" type="number" step="0.05" value="0" aria-label="Distance from the left of the printable area"> in</span></label>' +
      '<label class="field print-xy">Y<span class="print-unit"><input name="offset_y" type="number" step="0.05" value="0" aria-label="Distance from the top of the printable area"> in</span></label></div>' +
      '<label class="ai"><input type="checkbox" name="dim"> Dim page content</label>' +
      '<label class="ai"><input type="checkbox" name="pins"> Print comment pins</label></fieldset></div></div>' +
      '<p class="form-error" role="alert" hidden></p>' +
      '<div class="print-progress" hidden><progress max="1" value="0"></progress><span aria-live="polite"></span></div>' +
      '<div class="actions print-actions"><button type="button" data-act="defaults">Restore defaults</button><span class="spacer"></span>' +
      '<button type="button" data-act="cancel">Cancel</button><button type="submit" class="primary" data-act="print">Print</button></div></form>';
    document.body.append(dialog);
    form = $('form');
    $('.print-close').onclick = () => dialog.close();
    dialog.addEventListener('close', () => { clearTimeout(timer); shown++; });
    form.addEventListener('input', changed);
    form.addEventListener('change', changed);
    form.onsubmit = e => { e.preventDefault(); start(); };
    $('[data-act=cancel]').onclick = () => job && RUNNING.has(job.state) ? stop() : dialog.close();
    $('[data-act=defaults]').onclick = defaults;
    dialog.querySelectorAll('[data-step]').forEach(b => { b.onclick = () => { sheet = Math.min(sheets, Math.max(1, sheet + Number(b.dataset.step))); preview(); }; });
  }

  function fill(values) {
    const f = form.elements;
    for (const name of ['orientation', 'content', 'scaling']) f[name].value = values[name];
    f.rotation.value = String(values.rotation);
    for (const name of ['auto', 'collate', 'reverse', 'center', 'dim', 'pins']) f[name].checked = !!values[name];
    f.scale.value = values.scale; f.offset_x.value = values.offset_x; f.offset_y.value = values.offset_y;
    f.copies.value = 1; f.pages.value = 'all'; f.range.value = '';
  }

  function sync() {
    const f = form.elements, working = !!job && RUNNING.has(job.state);
    for (const field of form.querySelectorAll('input,select')) field.disabled = working;
    if (working) return;
    f.paper.disabled = f.auto.checked || !printers.length;
    f.printer.disabled = !printers.length;
    f.scale.disabled = f.scaling.value !== 'custom';
    f.offset_x.disabled = f.offset_y.disabled = f.center.checked;
    f.collate.disabled = !(Number(f.copies.value) > 1);
    form.querySelector('input[value=view]').disabled = !view;
    $('[data-act=print]').disabled = !printers.length || !!chosenPrinter()?.to_file;
  }

  function chosenPrinter() { return printers.find(p => p.name === form.elements.printer.value); }

  function usual(name) {
    // The printer to start with: the one named, else the default, else the first; one that saves a file only when no other prints.
    const prints = p => p && !p.to_file;
    return [printers.find(p => p.name === name), printers.find(p => p.default), printers.find(p => !p.to_file)].find(prints) || printers[0];
  }

  function changed(e) {
    const name = e.target.name;
    if (!name || job && RUNNING.has(job.state)) return;
    if (name === 'printer') { if (e.type === 'change') choosePrinter(e.target.value); return; }
    if (name === 'range') form.elements.pages.value = 'range';      // typing pages chooses them
    if (name === 'pages' || name === 'range') sheet = 1;
    sync();
    clearTimeout(timer);
    timer = setTimeout(preview, e.type === 'input' && e.target.matches('input[type=number],input[name=range]') ? 400 : 120);
  }

  function settings() {
    // What the form says, as print_start takes it, or what is wrong with it.
    const f = form.elements, number = (field, fallback) => field.value.trim() === '' ? fallback : Number(field.value);
    const paper = f.paper.value;
    const s = {content: f.content.value, copies: number(f.copies, 1), collate: f.collate.checked, reverse: f.reverse.checked,
      rotation: Number(f.rotation.value), scaling: f.scaling.value, scale: number(f.scale, 100), center: f.center.checked,
      offset_x: number(f.offset_x, 0), offset_y: number(f.offset_y, 0), dim: f.dim.checked, pins: f.pins.checked,
      orientation: f.orientation.value, paper: f.auto.checked ? 'auto' : paper === '' ? 'default' : /^\d+$/.test(paper) ? Number(paper) : paper};
    if (!Number.isInteger(s.copies) || s.copies < 1 || s.copies > 999) return {error: 'Copies must be a whole number from 1 to 999.'};
    if (s.scaling === 'custom' && !(s.scale >= 1 && s.scale <= 1000)) return {error: 'The scale must be from 1 to 1000 %.'};
    if (!s.center && !(Math.abs(s.offset_x) <= 100 && Math.abs(s.offset_y) <= 100)) return {error: 'The offsets must be numbers of inches.'};
    const which = f.pages.value;
    if (which === 'current') Object.assign(s, {pages: 'current', page: at.page});
    else if (which === 'view') Object.assign(s, {pages: 'view', page: at.page, view});
    else if (which === 'range') {
      const list = readPages(f.range.value, at.pages.length);
      if (typeof list === 'string') return {error: list};
      s.pages = list;
    } else s.pages = 'all';
    return {settings: s};
  }

  function problem(text) {
    const box = $('.form-error');
    box.textContent = text || '';
    box.hidden = !text;
  }

  async function preview() {
    clearTimeout(timer);
    const mine = ++shown, made = settings(), img = $('.print-frame img'), wait = $('.print-wait');
    if (made.error) { problem(made.error); return; }
    problem('');
    wait.textContent = 'Preparing the preview…';
    wait.hidden = false;
    const name = form.elements.printer.value;
    try {
      const look = await host.api('print_preview', {review: at.review, id: at.doc, ...(name ? {printer: name} : {}), settings: made.settings, page: Math.min(sheet, sheets)});
      if (mine !== shown) return;
      sheet = look.page; sheets = look.pages;
      img.src = 'data:image/png;base64,' + look.image;
      wait.hidden = true;
      img.alt = 'Sheet ' + look.page + ' of ' + look.pages + ' as it prints';
      img.hidden = false;
      const paper = look.paper, [x, y, w, h] = look.area, outline = $('.print-area');
      Object.assign(outline.style, {left: x / paper.w * 100 + '%', top: y / paper.h * 100 + '%', width: w / paper.w * 100 + '%', height: h / paper.h * 100 + '%'});
      outline.hidden = false;
      $('.print-paper').textContent = paper.name + ' · ' + inches(paper.w) + ' × ' + inches(paper.h) + ' in · printed at ' + Math.round(look.scale * 1000) / 10 + ' %';
      $('.print-at').textContent = look.page + ' (of ' + look.pages + ')' + (at.pages.length > 1 ? ' · page ' + look.source_page + ' of the PDF' : '') +
        (look.sheets > look.pages ? ' · ' + plural(look.sheets, 'sheet', 'sheets') + ' in all' : '');
      dialog.querySelector('[data-step="-1"]').disabled = look.page <= 1;
      dialog.querySelector('[data-step="1"]').disabled = look.page >= look.pages;
    } catch (e) {
      if (mine !== shown) return;
      problem(e.message);
      img.hidden = true; $('.print-area').hidden = true;
      wait.textContent = 'No preview.';
      wait.hidden = false;
    }
  }

  function describe(printer) {
    const status = $('.print-status');
    status.textContent = !printer ? 'This computer has no printers.' :
      printer.to_file ? 'Saves a file instead of printing. To make a PDF, use Save as or Download a copy in the Save menu.' :
      'Status: ' + printer.status + (printer.location ? ' · ' + printer.location : '');
    status.classList.toggle('print-warn', !printer || !printer.ready || !!printer.to_file);
  }

  async function choosePrinter(name) {
    const mine = ++chosen, f = form.elements, printer = printers.find(p => p.name === name);
    describe(printer);
    f.paper.innerHTML = '';
    sync();                                            // Print follows the printer at once, before its papers arrive
    if (printer) {
      try {
        if (!papers.has(name)) papers.set(name, await host.api('printers_list', {printer: name}));
      } catch (e) { if (mine === chosen) problem(e.message); }
      if (mine !== chosen) return;
      const info = papers.get(name), wanted = kept().papers[name] ?? info?.paper;
      f.paper.innerHTML = (info?.papers || []).map(p => '<option value="' + host.esc(p.id) + '">' + host.esc(p.name) + ' (' + inches(p.w) + ' × ' + inches(p.h) + ' in)</option>').join('');
      if (info?.papers.some(p => String(p.id) === String(wanted))) f.paper.value = String(wanted);
    }
    sheet = 1;
    sync();
    preview();
  }

  function remember() {
    const f = form.elements, values = kept(), name = f.printer.value;
    Object.assign(values, {printer: name, auto: f.auto.checked, orientation: f.orientation.value, content: f.content.value, collate: f.collate.checked,
      reverse: f.reverse.checked, rotation: Number(f.rotation.value), scaling: f.scaling.value, scale: Number(f.scale.value) || 100,
      center: f.center.checked, offset_x: Number(f.offset_x.value) || 0, offset_y: Number(f.offset_y.value) || 0, dim: f.dim.checked, pins: f.pins.checked});
    if (name && f.paper.value) values.papers = {...values.papers, [name]: /^\d+$/.test(f.paper.value) ? Number(f.paper.value) : f.paper.value};
    keep(values);
  }

  function defaults() {
    keep({});
    fill(DEFAULTS);
    problem('');
    const f = form.elements, standard = usual('');
    if (standard) f.printer.value = standard.name;
    choosePrinter(f.printer.value);
  }

  function working(on) {
    $('.print-progress').hidden = !on;
    $('[data-act=print]').hidden = on;
    $('[data-act=defaults]').disabled = on;
    $('[data-act=cancel]').textContent = on ? 'Stop printing' : 'Cancel';
    sync();
  }

  function progress() {
    const bar = $('.print-progress progress'), words = $('.print-progress span');
    bar.max = Math.max(1, job.sheets); bar.value = job.sent;
    words.textContent = job.state === 'preparing' ? 'Preparing ' + plural(job.sheets, 'sheet', 'sheets') + '…' :
      'Sending sheet ' + Math.min(job.sent + 1, job.sheets) + ' of ' + job.sheets + ' to ' + job.printer + '…';
  }

  async function start() {
    if (job && RUNNING.has(job.state)) return;
    const made = settings(), name = form.elements.printer.value;
    if (made.error) { problem(made.error); return; }
    if (!name) { problem('Choose a printer.'); return; }
    if (chosenPrinter()?.to_file) return;              // the status line says what to do instead
    problem('');
    remember();
    try {
      job = await host.api('print_start', {review: at.review, id: at.doc, printer: name, settings: made.settings});
    } catch (e) { problem(e.message); return; }
    working(true);
    while (RUNNING.has(job.state)) {
      progress();
      await pause(400);
      try { job = await host.api('print_status', {job: job.job}); } catch (e) { job = {...job, state: 'failed', error: e.message}; }
    }
    working(false);
    if (job.state === 'done') {
      host.flash('Sent ' + plural(job.sent, 'sheet', 'sheets') + ' to ' + job.printer + '.');
      dialog.close();
    } else if (job.state === 'cancelled') {
      host.flash(job.sent ? 'Printing stopped after ' + plural(job.sent, 'sheet', 'sheets') + '.' : 'Printing stopped. Nothing was printed.');
      dialog.close();
    } else problem(job.error || 'The print job stopped.');
  }

  async function stop() {
    try { job = {...job, ...await host.api('print_cancel', {job: job.job})}; } catch (e) { problem(e.message); }
  }

  async function open() {
    if (dialog?.open) return;
    if (!dialog) build();
    if (job && RUNNING.has(job.state)) { dialog.showModal(); return; }        // the job still printing: show how it goes
    at = host.current();
    if (!at) { host.flash('Open a PDF to print it.'); return; }
    view = host.view();
    const values = kept(), f = form.elements;
    fill(values);
    problem('');
    sheet = 1; sheets = at.pages.length;
    $('.print-name').textContent = at.label;
    dialog.querySelector('[data-all]').textContent = '(1 - ' + at.pages.length + ')';
    dialog.querySelector('[data-current]').textContent = '(' + at.page + ')';
    // The picture of the last time the dialog was open is not this preview: take it away and say one is coming.
    const img = $('.print-frame img'), wait = $('.print-wait');
    img.hidden = true; img.removeAttribute('src'); $('.print-area').hidden = true;
    wait.textContent = 'Preparing the preview…'; wait.hidden = false;
    $('.print-paper').textContent = ''; $('.print-at').textContent = '';
    working(false);
    f.printer.innerHTML = '<option value="">Looking for printers…</option>';
    dialog.showModal();
    try {
      const listed = await host.api('printers_list', {});
      printers = listed.printers;
    } catch (e) { printers = []; problem(e.message); }
    if (!dialog.open) return;
    f.printer.innerHTML = printers.length ? printers.map(p => '<option value="' + host.esc(p.name) + '">' + host.esc(p.name) + (p.default ? ' (default)' : '') + '</option>').join('') :
      '<option value="">No printers</option>';
    const remembered = usual(values.printer);
    if (remembered) f.printer.value = remembered.name;
    await choosePrinter(f.printer.value);
    if (dialog.open && document.activeElement === $('.print-close') && printers.length) $('[data-act=print]').focus();
  }

  return {open, isOpen: () => !!dialog?.open};
}

/* The sheet scale, calibrating it from two picked points, and the table of measurements. The server works out
   every saved value; this file asks for what the reviewer wants and shows what comes back. */
import {arcThrough} from './markup-geometry.js';
import {copyText} from './markup-clipboard.js';

const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const recall = (k, v) => { try { return v === undefined ? localStorage.getItem('markzeropdf.markup.' + k) : localStorage.setItem('markzeropdf.markup.' + k, v); } catch { return null; } };
const grouped = n => n.toLocaleString('en-US');                 // 1,000, as the saved scale's own label reads
const stated = (real, paper = 1, words = '1 in') => ({label: words + ' = ' + grouped(real) + ' ft', scale: {paper, paper_unit: 'in', real, unit: 'ft'}});
const STANDARD = [
  ['Engineering', [10, 20, 30, 40, 50, 60, 80, 100, 200, 300, 400, 500, 1000, 2000].map(feet => stated(feet))],
  ['Architectural', [['3 in', 3], ['1 1/2 in', 1.5], ['1 in', 1], ['3/4 in', .75], ['1/2 in', .5], ['3/8 in', .375], ['1/4 in', .25], ['3/16 in', .1875], ['1/8 in', .125], ['3/32 in', .09375], ['1/16 in', .0625]]
    .map(([words, paper]) => stated(1, paper, words))],
  ['Metric', [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000].map(n => ({label: '1:' + grouped(n), scale: {ratio: n, unit: n < 20 ? 'mm' : 'm'}}))],
];
const PRESETS = STANDARD.flatMap(group => group[1]);
export const KINDS = {dimension: 'Length', polylength: 'Path length', area: 'Area', angle: 'Angle', radius: 'Radius', count: 'Count'};
const TOTALS = {length: 'Length', area: 'Area', count: 'Count'};

export function reading(type, points, info) {
  /* What a measurement being drawn reads so far, from its points in page points. It follows the server's rules
     in the sheet's own unit, so the number beside the pointer is the one that will be saved. */
  const sheet = info?.scale, per = sheet ? sheet.per_point : 1 / 72, stretch = sheet?.exaggeration || 1, unit = sheet ? sheet.unit : 'in';
  const words = info?.units?.labels || {}, real = points.map(([x, y]) => [x * per, y * per / stretch]);
  const show = value => value.toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2});
  if (type === 'count') return String(points.length);
  if (real.length < 2) return '';
  if (type === 'angle') {
    if (real.length < 3) return '';
    const [a, corner, b] = real, ax = a[0] - corner[0], ay = a[1] - corner[1], bx = b[0] - corner[0], by = b[1] - corner[1];
    const sides = Math.hypot(ax, ay) * Math.hypot(bx, by);
    return sides ? show(Math.acos(Math.max(-1, Math.min(1, (ax * bx + ay * by) / sides))) * 180 / Math.PI) + '°' : '';
  }
  if (type === 'radius') {
    const arc = real.length === 3 && arcThrough(...real);
    return arc ? 'R = ' + show(arc.r) + ' ' + (words[unit] || unit) : '';
  }
  if (type === 'area' && real.length > 2) {
    const twice = real.reduce((sum, p, i) => { const q = real[(i + 1) % real.length]; return sum + p[0] * q[1] - q[0] * p[1]; }, 0);
    const square = info?.units?.square?.[unit];
    return show(Math.abs(twice) / 2) + ' ' + (words[square] || 'sq ' + unit);
  }
  const length = real.reduce((sum, p, i) => i ? sum + Math.hypot(p[0] - real[i - 1][0], p[1] - real[i - 1][1]) : 0, 0);
  return show(length) + ' ' + (words[unit] || unit);
}

// --- pieces shared by the two scale dialogs -------------------------------------------------------------------
function stretchFields(now) {
  const on = !!now && now.exaggeration !== 1;
  return '<label class="ai"><input type="checkbox" name="stretched"' + (on ? ' checked' : '') + '> This is a profile or cross section with its own vertical scale</label>' +
    '<label class="field stretch"' + (on ? '' : ' hidden') + '>Vertical exaggeration<input name="exaggeration" type="number" min="0.001" max="1000" step="any" value="' + (on ? now.exaggeration : 10) + '">' +
    '<small>The horizontal scale divided by the vertical scale. For 1 in = 40 ft across and 1 in = 4 ft up, enter 10.</small></label>';
}
function targetFields(sheet) {
  if (sheet.pages < 2) return '';
  return '<fieldset><legend>Apply to</legend><label class="way"><input type="radio" name="apply" value="one" checked> This sheet (page ' + sheet.page + ')</label>' +
    '<label class="way"><input type="radio" name="apply" value="all"> All ' + sheet.pages + ' sheets of this PDF</label>' +
    '<label class="way"><input type="radio" name="apply" value="some"> These pages <input name="pages" placeholder="Such as 3-12, 15" autocomplete="off" aria-label="Page numbers"></label></fieldset>';
}
function wire(form) {
  // Typing in a row chooses that row, and the vertical scale box follows its checkbox.
  for (const row of form.querySelectorAll('.way')) row.addEventListener('focusin', () => { const choice = row.querySelector('input[type=radio]'); if (choice) choice.checked = true; });
  const stretched = form.elements.stretched, box = form.querySelector('.stretch');
  stretched.addEventListener('change', () => { box.hidden = !stretched.checked; if (stretched.checked) form.elements.exaggeration.select(); });
}
function positive(field, message) {
  const value = Number(field.value);
  if (!field.value.trim() || !Number.isFinite(value) || value <= 0) { field.focus(); throw Error(message); }
  return value;
}
function stretchOf(form) {
  return form.elements.stretched.checked ? {exaggeration: positive(form.elements.exaggeration, 'Enter the vertical exaggeration, such as 10.')} : {};
}
export function pageList(text, total) {
  // "3-12, 15" as page numbers of a PDF with total pages.
  const pages = new Set();
  for (const part of text.replace(/\s*[-–]\s*/g, '-').split(/[\s,;]+/).filter(Boolean)) {
    const found = /^(\d+)(?:-(\d+))?$/.exec(part), first = Number(found?.[1]), last = Number(found?.[2] ?? found?.[1]);
    if (!found || first < 1 || last > total || first > last) throw Error('List page numbers from 1 to ' + total + ', such as 3-12, 15.');
    for (let n = first; n <= last; n++) pages.add(n);
  }
  if (!pages.size) throw Error('Enter the pages to give this scale, such as 3-12, 15.');
  return [...pages].sort((a, b) => a - b);
}
function targetsOf(form, sheet) {
  const which = form.elements.apply?.value;
  return which === 'all' ? {all_pages: true} : which === 'some' ? {pages: pageList(form.elements.pages.value, sheet.pages)} : {};
}
function specOf(record) {
  // The request that sets a stored scale again, so it can be given to other sheets.
  return record.method === 'ratio' ? {ratio: record.ratio, unit: record.unit}
    : record.method === 'paper' ? {paper: record.paper, paper_unit: record.paper_unit, real: record.real, unit: record.unit}
    : record.points ? {points: record.points, distance: record.distance, unit: record.unit}
    : {paper: 1, paper_unit: 'in', real: record.per_point * 72, unit: record.unit};
}
async function send(host, sheet, form, scale, done) {
  const saved = await host.api('scale_set', {review: sheet.review, doc: sheet.doc, page: sheet.page, scale, ...targetsOf(form, sheet)});
  const sheets = saved.pages.length > 1 ? ' on ' + saved.pages.length + ' sheets' : '';
  host.closeModal();
  host.flash(saved.scale ? 'Scale set to ' + saved.scale.label + sheets + '.' : 'Scale removed' + sheets + '.');
  done();
}

// --- the scale of a sheet -------------------------------------------------------------------------------------
export function scaleDialog(host, sheet, done) {
  /* sheet is {review, doc, page, pages, w, h, info, pick}. info is what scale_get returned for the sheet and pick
     starts choosing two points on it. done runs after the scale changed. */
  const now = sheet.info.scale, units = sheet.info.units, word = unit => units.labels[unit] || unit;
  const options = (list, chosen) => list.map(unit => '<option value="' + unit + '"' + (unit === chosen ? ' selected' : '') + '>' + esc(word(unit)) + '</option>').join('');
  const same = (a, b) => a.method === 'ratio' ? b.ratio === a.ratio && b.unit === a.unit : a.method === 'paper' && b.paper === a.paper && b.paper_unit === a.paper_unit && b.real === a.real && b.unit === a.unit;
  const preset = now ? PRESETS.findIndex(p => same(now, p.scale)) : -1;
  const way = !now || preset >= 0 ? 'standard' : now.method === 'ratio' ? 'ratio' : now.method === 'paper' ? 'custom' : 'keep';
  const choice = (value, body) => '<label class="way"><input type="radio" name="way" value="' + value + '"' + (value === way ? ' checked' : '') + '> ' + body + '</label>';
  let index = 0;
  host.modal('Sheet scale', '<form class="scale-form" novalidate>' +
    '<p class="scale-now">' + (now ? 'This sheet: <b>' + esc(now.label) + '</b>' : 'This sheet has no scale yet, so its measurements read inches on the paper.') + '</p>' +
    '<fieldset><legend>How is this sheet drawn?</legend>' +
    (way === 'keep' ? choice('keep', 'Keep the scale it has') : '') +
    choice('standard', 'A standard scale <select name="preset" aria-label="Standard scale"><option value=""' + (preset < 0 ? ' selected' : '') + '>Choose…</option>' +
      STANDARD.map(([name, list]) => '<optgroup label="' + name + '">' + list.map(p => '<option value="' + index + '"' + (index++ === preset ? ' selected' : '') + '>' + esc(p.label) + '</option>').join('') + '</optgroup>').join('') + '</select>') +
    choice('custom', 'A custom scale <span class="pair"><input name="paper" type="number" min="0" step="any" value="' + (now?.method === 'paper' ? now.paper : 1) + '" aria-label="Length on the sheet"> <select name="paper_unit" aria-label="Unit on the sheet">' + options(units.paper, now?.paper_unit || 'in') + '</select> on the sheet = ' +
      '<input name="real" type="number" min="0" step="any" value="' + (now?.method === 'paper' ? now.real : '') + '" aria-label="Real distance"> <select name="unit" aria-label="Real unit">' + options(units.scale, now?.unit || 'ft') + '</select></span>') +
    choice('ratio', 'A ratio <span class="pair">1 : <input name="ratio" type="number" min="0" step="any" value="' + (now?.method === 'ratio' ? now.ratio : '') + '" aria-label="Ratio"> measured in <select name="ratio_unit" aria-label="Unit for a ratio scale">' + options(units.scale, now?.method === 'ratio' ? now.unit : 'm') + '</select></span>') +
    '</fieldset><p class="scale-pick"><button type="button" data-pick>Pick two points on the sheet…</button><span>For a sheet with no printed scale, or one printed to fit the paper. Click the two ends of a distance you know.</span></p>' +
    stretchFields(now) + targetFields(sheet) +
    '<p class="err" role="alert"></p><div class="actions"><button class="primary">Set scale</button>' + (now ? '<button type="button" data-remove>Remove scale</button>' : '') + '</div></form>');
  const form = document.querySelector('.scale-form'), error = form.querySelector('.err'), fields = form.elements;
  wire(form);
  const requested = () => {
    const chosen = fields.way.value;
    if (chosen === 'keep') return specOf(now);
    if (chosen === 'standard') {
      if (fields.preset.value === '') { fields.preset.focus(); throw Error('Choose a scale from the list, or enter a custom one.'); }
      return {...PRESETS[Number(fields.preset.value)].scale};
    }
    if (chosen === 'ratio') return {ratio: positive(fields.ratio, 'Enter the ratio, such as 100 for 1:100.'), unit: fields.ratio_unit.value};
    return {paper: positive(fields.paper, 'Enter the length on the sheet, such as 1.'), paper_unit: fields.paper_unit.value, real: positive(fields.real, 'Enter the real distance that length stands for, such as 20.'), unit: fields.unit.value};
  };
  const attempt = async build => {
    error.textContent = '';
    try { await send(host, sheet, form, build(), done); } catch (problem) { error.textContent = problem.message; }
  };
  form.onsubmit = e => { e.preventDefault(); attempt(() => ({...requested(), ...stretchOf(form)})); };
  form.querySelector('[data-remove]')?.addEventListener('click', () => attempt(() => null));
  form.querySelector('[data-pick]').addEventListener('click', () => { host.closeModal(); sheet.pick(); });
}

export function calibrateDialog(host, sheet, points, done) {
  // Ask how far apart two picked points really are, and set the scale from the answer.
  const now = sheet.info.scale, units = sheet.info.units;
  const inches = Math.hypot((points[1][0] - points[0][0]) * sheet.w, (points[1][1] - points[0][1]) * sheet.h) / 72;
  const unit = units.scale.includes(recall('calibrate-unit')) ? recall('calibrate-unit') : now?.unit || 'ft';
  host.modal('Calibrate the scale', '<form class="scale-form" novalidate>' +
    '<p class="scale-now">The two points you picked are <b>' + inches.toFixed(2) + ' in</b> apart on the paper.</p>' +
    '<div class="field">How far apart are they really?<span class="pair"><input name="distance" type="number" min="0" step="any" aria-label="Real distance between the points"> ' +
    '<select name="unit" aria-label="Unit">' + units.scale.map(u => '<option value="' + u + '"' + (u === unit ? ' selected' : '') + '>' + esc(units.labels[u] || u) + '</option>').join('') + '</select></span></div>' +
    stretchFields(now) + targetFields(sheet) +
    '<p class="err" role="alert"></p><div class="actions"><button class="primary">Set scale</button><button type="button" data-pick>Pick again</button></div></form>');
  const form = document.querySelector('.scale-form'), error = form.querySelector('.err');
  wire(form);
  form.elements.distance.focus();
  form.onsubmit = async e => {
    e.preventDefault();
    error.textContent = '';
    try {
      const scale = {points, distance: positive(form.elements.distance, 'Enter the real distance between the two points.'), unit: form.elements.unit.value, ...stretchOf(form)};
      recall('calibrate-unit', scale.unit);
      await send(host, sheet, form, scale, done);
    } catch (problem) { error.textContent = problem.message; }
  };
  form.querySelector('[data-pick]').addEventListener('click', () => { host.closeModal(); sheet.pick(); });
}

// --- the table of measurements --------------------------------------------------------------------------------
function cells(data, sheet) {
  // The measurements and their totals as rows of plain values, for a spreadsheet.
  const word = unit => sheet.info.units.labels[unit] || unit;
  const rows = [['Sheet', 'Page', 'Type', 'Label', 'Value', 'Unit', 'Reads']];
  for (const r of data.rows) rows.push([sheet.label(r.doc), r.page, KINDS[r.type], r.label, r.value ?? '', word(r.unit), r.text]);
  if (data.totals.length) {
    rows.push([], ['Totals'], ['Label', 'Measure', 'Items', 'Total', 'Unit', 'Reads']);
    for (const t of data.totals) rows.push([t.label, TOTALS[t.kind], t.count, t.value, word(t.unit), t.text]);
  }
  return rows;
}
const guarded = value => typeof value === 'string' && /^[=+\-@]/.test(value) ? "'" + value : value;      // a label is never run as a spreadsheet formula
const asTabs = rows => rows.map(row => row.map(v => String(guarded(v)).replace(/[\t\r\n]+/g, ' ')).join('\t')).join('\r\n');
const asCsv = rows => rows.map(row => row.map(v => { const text = String(guarded(v)); return /[",\r\n]/.test(text) ? '"' + text.replace(/"/g, '""') + '"' : text; }).join(',')).join('\r\n');

export function measurementsDialog(host, sheet) {
  /* sheet is {review, doc, page, info, label(doc), go(doc, page, id)}. Lists what the measuring markups read on
     this sheet, in this PDF or in the whole review, with totals by label. */
  let data = null, request = 0;
  host.modal('Measurements', '<div class="measure-table"><div class="actions"><label>Show <select name="scope" aria-label="Which measurements to show">' +
    '<option value="page">This sheet</option><option value="doc">This PDF</option><option value="review">The whole review</option></select></label><span class="spacer"></span>' +
    '<button type="button" data-copy disabled title="Copy the table, ready to paste into a spreadsheet">Copy table</button><button type="button" data-csv disabled>Download CSV</button></div>' +
    '<div class="measure-body" aria-live="polite"></div></div>');
  const box = document.querySelector('.measure-table'), body = box.querySelector('.measure-body'), scope = box.querySelector('[name=scope]');
  const note = r => [r.perimeter_text && 'Perimeter ' + r.perimeter_text, r.arc_text && 'Arc length ' + r.arc_text, r.scaled === false && 'No sheet scale: inches on the paper'].filter(Boolean).join(' · ');
  async function show() {
    const mine = ++request, filter = scope.value === 'page' ? {doc: sheet.doc, page: sheet.page} : scope.value === 'doc' ? {doc: sheet.doc} : {};
    body.innerHTML = '<p class="muted">Loading…</p>';
    for (const b of box.querySelectorAll('[data-copy],[data-csv]')) b.disabled = true;
    let found;
    try { found = await host.api('measurements_list', {review: sheet.review, ...filter}); }
    catch (problem) { if (mine === request) body.innerHTML = '<p class="err">' + esc(problem.message) + '</p>'; return; }
    if (mine !== request || !box.isConnected) return;
    data = found;
    if (!data.rows.length) { body.innerHTML = '<p class="muted">No measurements here yet. Open Measure in the markup toolbar to add lengths, areas, angles, radii and counts.</p>'; return; }
    for (const b of box.querySelectorAll('[data-copy],[data-csv]')) b.disabled = false;
    body.innerHTML = '<table><thead><tr><th>Sheet</th><th>Type</th><th>Label</th><th class="num">Reads</th><th>Notes</th></tr></thead><tbody>' +
      data.rows.map((r, i) => '<tr><td><button type="button" class="jump" data-row="' + i + '" title="Show this measurement on its sheet">' + esc(sheet.label(r.doc)) + ' · p. ' + r.page + '</button></td><td>' + KINDS[r.type] + '</td><td>' + esc(r.label) + '</td><td class="num">' + esc(r.text) + '</td><td class="muted">' + esc(note(r)) + '</td></tr>').join('') + '</tbody></table>' +
      (data.totals.length ? '<h3>Totals</h3><table><thead><tr><th>Label</th><th>Measure</th><th class="num">Items</th><th class="num">Total</th></tr></thead><tbody>' +
        data.totals.map(t => '<tr><td>' + (t.label ? esc(t.label) : '<span class="muted">No label</span>') + '</td><td>' + TOTALS[t.kind] + '</td><td class="num">' + t.count + '</td><td class="num">' + esc(t.text) + '</td></tr>').join('') + '</tbody></table>' +
        '<p class="muted">Lengths, areas and counts that share a label and a unit are added together. Give measurements the same label to total them.</p>' : '');
  }
  scope.onchange = show;
  box.onclick = async e => {
    const b = e.target.closest('button'); if (!b || !data) return;
    if (b.dataset.row !== undefined) { const r = data.rows[Number(b.dataset.row)]; host.closeModal(); sheet.go(r.doc, r.page, r.id); }
    else if ('copy' in b.dataset) host.flash(await copyText(asTabs(cells(data, sheet))) ? 'Table copied. Paste it into a spreadsheet.' : 'The table could not be copied here. Use Download CSV instead.');
    else if ('csv' in b.dataset) {
      const link = document.createElement('a'), url = URL.createObjectURL(new Blob(['\uFEFF' + asCsv(cells(data, sheet))], {type: 'text/csv;charset=utf-8'}));
      link.href = url; link.download = sheet.review + '-measurements.csv';
      document.body.append(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }
  };
  show();
}

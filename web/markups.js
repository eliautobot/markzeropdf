/* Sheet markup tools. Drawings are saved through the same operations agents use; the server returns the exact
   shapes to show, so the sheet, the pages an agent reads and the exported PDF always match. */
import {TOUCH_QUERY} from './touch.js';
import {clamp, round, copy, geometryOf, eachPoint, boxOf, unionBox, simplify, snapAngle, arcThrough, arcPoints, leader, arrowHead, caught} from './markup-geometry.js';
import {MIME, fieldsOf, sameText, packClip, readClip, placeClip, copyText, pictureIn, pictureForUpload} from './markup-clipboard.js';
import {showMenu, closeMenu, menuOpen} from './markup-menu.js';
import {reading, scaleDialog, calibrateDialog, measurementsDialog} from './markup-measure.js';

import {toolShelf} from './tool-shelf.js';

const NS = 'http://www.w3.org/2000/svg';
const icon = body => '<svg viewBox="0 0 20 20" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + body + '</svg>';
const TOOLS = [
  ['select', 'Select, move and edit. Right-drag across the sheet to select several', 'V', icon('<path d="M5 3l10 6.5-4.4 1.1 2.6 5-1.9 1-2.6-5L5 15z"/>')],
  ['highlight', 'Highlighter', 'H', icon('<path d="M12.5 2.5l5 5-6.5 6.5-5-5z"/><path d="M7 10l-3.2 4.2 2 2L10 13"/><path d="M3 18.2h14"/>')],
  ['pen', 'Pen: draw freehand', 'P', icon('<path d="M10 4.2l5.8 5.8 2.5-2.5-5.8-5.8z"/><path d="M15 9.2l-1.25 6.25L1.7 18.3 4.6 6.2 10.8 5z"/><path d="M1.7 18.3l6.3-6.3"/><circle cx="9.2" cy="10.8" r="1.6"/>')],
  ['text', 'Text box', 'T', icon('<rect x="2.5" y="3.5" width="15" height="13" rx="1.5"/><path d="M7 7.5h6M10 7.5v6"/>')],
  ['callout', 'Callout: text with an arrow', 'Q', icon('<rect x="7.5" y="2.5" width="10" height="7" rx="1.2"/><path d="M7.5 7.5L3 16.5"/><path d="M3 16.5l.6-3.3M3 16.5l3-1.6"/>')],
  ['arrow', 'Arrow', 'A', icon('<path d="M3.5 16.5L16 4"/><path d="M9.5 4H16v6.5"/>')],
  ['line', 'Line', 'L', icon('<path d="M3.5 16.5L16.5 3.5"/>')],
  ['rectangle', 'Rectangle', 'R', icon('<rect x="3" y="4.5" width="14" height="11" rx="1"/>')],
  ['ellipse', 'Ellipse', 'E', icon('<ellipse cx="10" cy="10" rx="7.5" ry="5.5"/>')],
  ['cloud', 'Revision cloud', 'C', icon('<path d="M6 15.5a3.2 3.2 0 01-.6-6.3 4.3 4.3 0 018.3-1.4 3.9 3.9 0 01.8 7.7z"/>')],
  ['polyline', 'Polyline: click each point, double-click to finish', 'Y', icon('<path d="M3 15.5l4.5-9 4.5 6 5-8.5"/>')],
  ['polygon', 'Polygon: click each corner, double-click to finish', 'G', icon('<path d="M10 3l7 5-2.7 8.5H5.7L3 8z"/>')],
  ['stamp', 'Stamp', 'S', icon('<path d="M7.5 3.5h5v3.2l1.8 3.8H5.7l1.8-3.8z"/><path d="M4 13h12v2.5H4zM5 17.5h10"/>')],
  ['image', 'Picture: place an image file. A copied screenshot can also be pasted with Ctrl+V', 'I', icon('<rect x="2.5" y="3.5" width="15" height="13" rx="1.5"/><circle cx="7" cy="8" r="1.4"/><path d="M3 14.5l4.2-4 3 2.8 2.6-2.4 4.2 4"/>')],
];
const MEASURES = [
  ['dimension', 'Length between two points', 'D', icon('<path d="M3 5.5v9M17 5.5v9M3.5 10h13"/><path d="M6 7.5L3.5 10 6 12.5M14 7.5l2.5 2.5-2.5 2.5"/>')],
  ['polylength', 'Length along a path of several points', 'N', icon('<path d="M3 15l4.5-8.5 4.5 5.5L17 4.5"/><path d="M1.8 13.2l2.4 3.6M15.8 2.7l2.4 3.6"/>')],
  ['area', 'Area and perimeter', 'M', icon('<path d="M3.5 4.5h13V12l-5 4.5h-8z"/><path d="M3.5 10L9 4.5M3.5 15.5l11-11M8.5 16.5l8-8" stroke-width="1"/>')],
  ['angle', 'Angle between two lines', 'J', icon('<path d="M16.5 16h-13L13 3.5"/><path d="M9.8 16a6.3 6.3 0 00-2.3-4.8"/>')],
  ['radius', 'Radius of a curve from three points on it', 'O', icon('<path d="M3 13.5A10.5 10.5 0 0116.5 4"/><path d="M15.5 16.5L8.7 7.2"/><circle cx="15.5" cy="16.5" r="1.1" fill="currentColor"/>')],
  ['count', 'Count items', 'K', icon('<circle cx="5.5" cy="6" r="2.3"/><circle cx="14" cy="5.5" r="2.3"/><circle cx="6.5" cy="14" r="2.3"/><path d="M11.8 14.2l1.8 1.8 3.4-4"/>')],
];
const ICONS = {
  table: icon('<rect x="3" y="4" width="14" height="12" rx="1.2"/><path d="M3 8h14M3 12h14M8 8v8"/>'),
  box: icon('<rect x="3.5" y="3.5" width="13" height="13" rx="1" stroke-dasharray="2.6 2"/><path d="M11 11l5.5 5.5"/>'),
};
// A touch screen is the main pointer: bigger handles, and a finger needs more room to hit a thin line.
const COARSE = matchMedia(TOUCH_QUERY);
const MEASURE_TYPES = MEASURES.map(t => t[0]);
const BOXED = ['text', 'callout'];                               // one kind of box: it is a callout while it has arrows
const PLACED = ['stamp', 'image'];                               // chosen first, then placed with a click
const POINTED = ['line', 'arrow', 'polyline', 'polygon', ...MEASURE_TYPES];
const REPEAT = ['pen', 'highlight'];                             // stay ready for the next stroke
// Tools drawn one click at a time, with the fewest and the most points each takes.
const CLICKS = {polyline: [2, 500], polygon: [3, 500], dimension: [2, 2], polylength: [2, 500], area: [3, 500], angle: [3, 3], radius: [3, 3], count: [1, 500], calibrate: [2, 2]};
const STRAIGHT = ['polyline', 'polygon', 'dimension', 'polylength', 'area', 'angle', 'calibrate'];     // Shift holds these level, upright or at 45°
const NEED = {polyline: 'A polyline needs at least two points.', polygon: 'A polygon needs at least three corners.', dimension: 'A length needs two points.',
  polylength: 'A path needs at least two points.', area: 'An area needs at least three corners.', angle: 'An angle needs three points: one side, the corner, the other side.',
  radius: 'A radius needs three points along the curve.', calibrate: 'Pick two points a known distance apart.'};
const BASE = {color: '#e02424', fill: '', width: 2, opacity: 1, size: 12, dashed: false};
const READ = {color: '#1d4ed8', width: 1.5, size: 10, unit: '', precision: 2};
const TOOL_STYLE = {highlight: {color: '#ffe600', opacity: .4, width: 0}, marker: {color: '#ffe600', opacity: .4, width: 12}, text: {fill: '#ffffff', width: 1}, callout: {fill: '#ffffff', width: 1},
  dimension: READ, polylength: READ, radius: READ, angle: READ, count: READ, area: {...READ, fill: '#cfe2ff'}, calibrate: {color: '#1a73e8', width: 1.5}};
const LINE = ['color', 'width', 'dashed', 'opacity'], SHAPE = ['color', 'fill', 'width', 'dashed', 'opacity'], BOX = ['color', 'fill', 'width', 'size', 'opacity'];
const LENGTH = ['color', 'width', 'size', 'unit', 'precision', 'opacity', 'label'];
// What can be set for each kind of markup. marker is a highlight drawn by hand.
const PROPS = {
  highlight: ['color', 'opacity'], marker: ['color', 'width', 'opacity'], pen: ['color', 'width', 'opacity'], text: BOX, callout: BOX,
  arrow: LINE, line: LINE, polyline: LINE, rectangle: SHAPE, ellipse: SHAPE, polygon: SHAPE, cloud: ['color', 'fill', 'width', 'opacity'],
  stamp: ['color', 'fill', 'opacity'], image: ['opacity'], dimension: LENGTH, polylength: LENGTH, radius: LENGTH,
  area: ['color', 'fill', 'width', 'size', 'unit', 'precision', 'opacity', 'label'], angle: ['color', 'width', 'size', 'precision', 'opacity', 'label'], count: ['color', 'size', 'opacity', 'label'],
};
const WIDTHS = {line: [.5, 1, 1.5, 2, 3, 4, 6, 8], box: [0, .5, 1, 1.5, 2, 3, 4, 6], pen: [.5, 1, 1.5, 2, 3, 4, 6, 8, 12, 16], marker: [4, 6, 8, 12, 16, 20, 24, 32, 40]};
const SWATCHES = [['#e02424', 'Red'], ['#f97316', 'Orange'], ['#ffe600', 'Yellow'], ['#15803d', 'Green'], ['#1d4ed8', 'Blue'], ['#7e22ce', 'Purple'], ['#000000', 'Black']];
const FILLS = [['', 'No fill'], ['#ffffff', 'White'], ['#fff3a3', 'Light yellow'], ['#ffd6d6', 'Light red'], ['#d9f7d9', 'Light green'], ['#cfe2ff', 'Light blue']];
const UNSET = {text: '', subtext: '', comment: '', pdf_note: '', unit: '', tips: [], fit: true, precision: 2};     // what a field holds when the record leaves it out
const MAX_TIPS = 20, MAX_TEXT = 4000;
const TAB = [48, 23];                                            // room a comment tab needs beside a text box, in screen pixels
const MAC = /Mac|iPhone|iPad/.test(navigator.platform || '');
const MOD = MAC ? '⌘' : 'Ctrl+';
// Which markup lies on top of which. On a Mac the bracket keys with ⌘ turn the browser's pages, so the menu is the way there.
const ORDER = [['front', 'Bring to front', 'Ctrl+Shift+]'], ['forward', 'Bring forward', 'Ctrl+]'], ['backward', 'Send backward', 'Ctrl+['], ['back', 'Send to back', 'Ctrl+Shift+[']];
const NO_MOVE = {front: 'Already in front of everything on this sheet.', back: 'Already behind everything on this sheet.', forward: 'Nothing lies over it, so it is already in front there.', backward: 'Nothing lies under it, so it is already at the back there.'};
const el = (name, attrs = {}) => { const node = document.createElementNS(NS, name); for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v); return node; };
const keyOf = m => m.type === 'highlight' && m.paths ? 'marker' : m.type;
const propsOf = m => m.stamp ? ['opacity'] : PROPS[keyOf(m)] || [];

export function markupTools(host) {
  const pref = (k, v) => { try { return v === undefined ? localStorage.getItem('markzeropdf.markup.' + k) : localStorage.setItem('markzeropdf.markup.' + k, v); } catch { return null; } };
  let items = new Map();
  const styles = {}, labels = {};
  let view = null, paper = null, over = null, tabs = null, draftLayer = null, pickLayer = null, editor = null;
  let tool = 'select', sticky = false, selection = new Set(), visible = pref('visible') !== '0';
  /* A callout is a text box and its arrows, and each can be selected apart from the others: dragging moves what is
     selected, and an arrow that is not keeps pointing where it did. arrows holds the selected arrows of each
     selected callout, by number. boxless names the callouts whose arrows alone are selected, not their text box. */
  let arrows = new Map(), boxless = new Set();
  let marker = pref('highlight') !== 'area';         // the highlighter draws by hand unless the reviewer chose areas
  let sheet = null;                                 // what scale_get says about this sheet: its scale, its paper and the units on offer
  let revision = null, loadSeq = 0, drag = null, draft = null, press = null, band = null, placing = null, tipFor = '', saving = 0, nudgeTimer = 0, nudgeBase = null;
  let history = {undo: [], redo: []}, reloadLater = false, pointer = null, tap = null, wanted = null, rightDown = false, inPlace = false, pastes = 0;
  // Touch screens: a finger on a markup that is not selected moves the sheet, and a tap selects it (touchTap). The
  // "Select area" switch makes the next drag on bare sheet a selection box, as a right-drag does with a mouse (boxing).
  let touchTap = null, boxing = false;
  let clip = readClip(pref('clip'));

  // --- toolbar -------------------------------------------------------------------------------------------------
  const bar = document.createElement('div');
  bar.className = 'markup-bar';
  bar.setAttribute('role', 'toolbar');
  bar.setAttribute('aria-label', 'Markup tools');
  const toolButton = ([id, label, key, svg]) => '<button type="button" data-tool="' + id + '" title="' + label + ' (' + key + ')' + (id === 'select' || PLACED.includes(id) ? '' : '. Double-click to keep the tool on.') + '" aria-label="' + label + '" aria-pressed="false">' + svg + '</button>';
  /* The markup tools with the active tool's guidance and settings under them. The measuring tools are a bar of their own.
     Undo, redo, delete, showing the markups and saving serve the whole document: they are in the bar along the top of the
     screen, which works them through the functions this returns. */
  bar.innerHTML = '<div class="markup-row"><span class="kicker">Markup</span><div class="markup-tools">' + TOOLS.map(toolButton).join('') + '</div>' +
    '<button type="button" data-act="box" class="touch-only" aria-pressed="false" title="Drag on the sheet to select the markups in an area (a right-drag with a mouse)">' + ICONS.box + '<span>Select area</span></button>' +
    '<span class="spacer"></span><span class="markup-count"></span></div>' +
    '<div class="markup-row markup-second"><span class="markup-hint" role="status" aria-live="polite"><span></span></span>' +
    '<span class="touch-finish" hidden><button type="button" data-act="finish" class="primary">Finish</button><button type="button" data-act="drop">Cancel</button></span><div class="markup-props"></div></div>' +
    '<input type="file" accept="image/*" data-picture hidden aria-label="Picture to place on the sheet">';
  const measureBar = document.createElement('div');
  measureBar.className = 'markup-bar measure-bar';
  measureBar.setAttribute('role', 'toolbar');
  measureBar.setAttribute('aria-label', 'Measuring tools');
  measureBar.innerHTML = '<div class="markup-row markup-measure" id="markup-measure"><span class="kicker">Measure</span><div class="markup-tools">' + MEASURES.map(toolButton).join('') + '</div>' +
    '<button type="button" data-act="scale" class="scale-chip"></button>' +
    '<button type="button" data-act="table" title="Every measurement with totals, ready to copy into a spreadsheet">' + ICONS.table + '<span>Measurements</span></button></div>';
  for(const button of [...bar.querySelectorAll('[data-tool]'),...measureBar.querySelectorAll('[data-tool]')]){
    const name=button.getAttribute('aria-label')||button.title.split(' (')[0];
    const caption=document.createElement('span');caption.className='studio-tool-label';
    caption.textContent=({select:'Select',text:'Text',pen:'Pen',highlight:'Highlight',callout:'Callout',rectangle:'Box',ellipse:'Ellipse',image:'Image',polyline:'Polyline',polygon:'Polygon',cloud:'Cloud',polylength:'Path',dimension:'Length',calibrate:'Set scale',area:'Area',angle:'Angle',radius:'Radius',count:'Count'})[button.dataset.tool]||name.split(':')[0];
    const short=caption.textContent;
    button.setAttribute('aria-label',short.toLowerCase()===name.toLowerCase()?name:short+' · '+name);
    button.append(caption);
  }
  const bars = [bar, measureBar], inBars = node => bars.some(b => b.contains(node));
  const propsBox = bar.querySelector('.markup-props'), hintBox = bar.querySelector('.markup-hint'), settings = bar.querySelector('.markup-second'), pictureInput = bar.querySelector('[data-picture]');
  const act = name => bar.querySelector('[data-act=' + name + ']') || measureBar.querySelector('[data-act=' + name + ']');
  const IDLE = 'Pick a tool to draw on the sheet, or click a markup to change it. Right-drag across the sheet to select several.';
  const ENDS = ' Double-click, right-click or press Enter to finish.';
  const HINTS = {
    highlight: () => marker ? 'Draw over what you want to highlight. Hold Shift for a straight stroke.' : 'Drag across the area to highlight.',
    pen: 'Draw with the pointer held down. Hold Shift for a straight stroke.', text: 'Click or drag where the text goes.',
    callout: 'Press where the arrow should point, then drag to where the text goes.', arrow: 'Drag from the tail to the point. Hold Shift to keep it level, upright or at 45°.',
    line: 'Drag to draw a line. Hold Shift to keep it level, upright or at 45°.', rectangle: 'Drag to draw a rectangle. Hold Shift for a square.',
    ellipse: 'Drag to draw an ellipse. Hold Shift for a circle.', cloud: 'Drag around the area to cloud.', polyline: 'Click each point.' + ENDS, polygon: 'Click each corner.' + ENDS,
    stamp: () => placing ? 'Click the sheet to place the stamp.' : '', image: () => placing ? 'Click the sheet to place the picture.' : '',
    dimension: 'Click one end, then the other, or drag from end to end.', polylength: 'Click each point along the path.' + ENDS, area: 'Click each corner of the area.' + ENDS,
    angle: 'Click a point on one side, then the corner, then a point on the other side.', radius: 'Click three points along the curve.', count: 'Click each item to count it.' + ENDS,
    tip: 'Click where the new arrow should point. Hold Shift to add several.', calibrate: 'Click one end of a distance you know, then the other. Hold Shift to keep the line level or upright.',
  };
  let toolHint = '', shownProps = '';
  const hint = text => { toolHint = text || ''; showHint(); };
  const unitWord = unit => {
    // A unit as a pick list shows it: feet (ft).
    const name = sheet?.units.names[unit], short = sheet?.units.labels[unit];
    return !name ? short || unit : short && short !== unit || unit.length < 3 ? name + ' (' + (short || unit) + ')' : name;
  };
  function readingOf(m) {
    // What a selected measurement reads, in words.
    const r = m.measure, name = {dimension: 'Length', polylength: 'Path length', area: 'Area', angle: 'Angle', radius: 'Radius', count: 'Count'}[m.type];
    return [name + ' ' + r.text.replace(/^R = /, ''), r.perimeter_text && 'perimeter ' + r.perimeter_text, r.arc_text && 'arc length ' + r.arc_text,
      r.scaled === false && 'this sheet has no scale, so it reads inches on the paper'].filter(Boolean).join(' · ');
  }
  function showHint() {
    const rows = chosenRows(), one = rows.length === 1 ? rows[0] : null;
    let words = typeof toolHint === 'function' ? toolHint() : toolHint;
    if (words && ['dimension', 'polylength', 'area', 'radius'].includes(tool) && sheet && !sheet.scale) words += ' This sheet has no scale yet, so it reads inches on the paper.';
    const text = words || (rows.length > 1 ? rows.length + ' markups selected. Drag one to move them all, or right-click for more.'
      : one?.measure ? 'Drag a point to change what is measured. Right-click for more.' : one && BOXED.includes(one.type) ? boxHint(one)
      : one ? 'Drag to move it, or drag a ' + (POINTED.includes(one.type) ? 'point to reshape it' : 'handle to resize it') + '. Right-click for more.'
      : !visible ? 'Markups are hidden. Use the eye button to show them.' : IDLE);
    hintBox.firstChild.textContent = text;
    hintBox.title = text;                            // the line is cut short when the settings leave it little room
  }

  function boxHint(m) {
    // What a drag does to a text box's arrows depends on which of them are selected with it.
    if (!m.tips?.length) return 'Double-click to change the words. Right-click to add an arrow.';
    const picked = arrows.get(m.id)?.size || 0, many = m.tips.length > 1;
    if (boxless.has(m.id)) return 'Drag the arrow to point it somewhere else. Shift+click the text box to move both together.';
    if (picked) return 'The box and ' + (picked < m.tips.length ? 'the selected arrows' : many ? 'its arrows' : 'its arrow') + ' move together. Double-click to change the words.';
    return 'Drag the box: ' + (many ? 'its arrows stay where they point' : 'its arrow stays where it points') + '. Shift+click an arrow to move it too. Double-click to change the words.';
  }

  function styleFor(key) {
    if (!styles[key]) {
      let saved = {};
      try { saved = JSON.parse(pref('style.' + key) || '{}'); } catch { saved = {}; }
      styles[key] = {...BASE, ...(TOOL_STYLE[key] || {}), ...saved};
    }
    return styles[key];
  }
  const toolKey = () => tool === 'highlight' && marker ? 'marker' : tool;
  const byPlace = (a, b) => (a.z ?? 0) - (b.z ?? 0);          // the bottom of the sheet's stack first. Markups at the same place keep the order they were made in.
  const chosenRows = () => selection.size ? [...items.values()].filter(m => selection.has(m.id)).sort(byPlace) : [];
  const single = () => { const rows = chosenRows(); return rows.length === 1 ? rows[0] : null; };
  const scale = () => view && paper ? paper.clientWidth / view.w : 1;              // screen pixels per page point
  const engaged = () => !!(drag || draft || press || band || editor || nudgeBase);  // an edit is under the reviewer's hand

  function refreshBar() {
    // The guidance and settings show under the markup tools, or with the measuring tools while those are the only ones on show.
    const home = !host.toolsOpen('markup') && host.toolsOpen('measure') ? measureBar : bar;
    if (settings.parentElement !== home) home.append(settings);
    for (const b of bars.flatMap(one => [...one.querySelectorAll('[data-tool]')])) {
      const on = b.dataset.tool === tool;
      b.setAttribute('aria-pressed', String(on));
      b.classList.toggle('locked', on && sticky);
      b.disabled = !view || !visible && b.dataset.tool !== 'select';
    }
    const rows = chosenRows(), one = rows.length === 1 ? rows[0] : null;
    host.toolsChanged?.();                           // the undo, delete and show buttons along the top follow this sheet
    for (const one of bars) one.classList.toggle('drawing', tool !== 'select');      // while a tool is in hand, its guidance is never cut short
    const chip = act('scale');
    chip.disabled = !view || !sheet;
    chip.textContent = !sheet ? 'Sheet scale' : sheet.scale ? 'Scale: ' + sheet.scale.label : 'Set scale';
    chip.classList.toggle('unset', !!sheet && !sheet.scale);
    chip.title = sheet?.scale ? 'How distances on this sheet relate to real distances. Click to change it.' : 'This sheet has no scale yet, so measurements read inches on the paper. Click to set it.';
    act('table').disabled = !view || !sheet;
    bar.querySelector('.markup-count').textContent = view ? items.size + (items.size === 1 ? ' markup' : ' markups') + (rows.length > 1 ? ' · ' + rows.length + ' selected' : '') : '';
    showHint();
    const key = one ? keyOf(one) : rows.length ? '' : tool !== 'select' ? toolKey() : '';
    const shown = one ? propsOf(one) : rows.length ? rows.map(propsOf).reduce((a, b) => a.filter(k => b.includes(k))).filter(k => !['label', 'unit'].includes(k)) : PROPS[key];
    const context=JSON.stringify([view?.review,view?.doc,view?.page,tool,rows.map(m=>m.id)]);
    if (!shown) { if (shownProps) { shownProps = ''; propsBox.replaceChildren(); } shelf(context);return; }
    const values = one || rows[0] || {...styleFor(key), text: labels[key] || ''};
    const swatch = (field, value, label, on) => '<button type="button" class="swatch' + (value ? '' : ' none') + '" data-set="' + field + '" data-value="' + value + '" title="' + label + '" aria-label="' + label + '" aria-pressed="' + on + '" style="--swatch:' + (value || 'transparent') + '"></button>';
    const options = (list, value, words) => list.map(v => '<option value="' + v + '"' + (Number(value) === v ? ' selected' : '') + '>' + words(v) + '</option>').join('');
    let html = one?.measure ? '<output class="prop reading" title="What this measurement reads">' + host.esc(readingOf(one)) + '</output>' : '';
    if (!rows.length && tool === 'highlight') html += '<span class="prop" role="group" aria-label="How the highlighter marks the sheet">' +
      '<button type="button" class="prop-toggle" data-highlighter="draw" aria-pressed="' + marker + '" title="Draw highlights by hand, like a marker">Draw</button>' +
      '<button type="button" class="prop-toggle" data-highlighter="area" aria-pressed="' + !marker + '" title="Drag a box to highlight an area">Area</button></span>';
    if (shown.includes('color')) html += '<span class="prop" title="Line and text color"><span class="prop-name">Color</span>' + SWATCHES.map(([v, n]) => swatch('color', v, n, values.color === v)).join('') + '<input type="color" data-set="color" value="' + values.color + '" aria-label="Custom color"></span>';
    if (shown.includes('fill')) html += '<span class="prop" title="Fill color"><span class="prop-name">Fill</span>' + FILLS.map(([v, n]) => swatch('fill', v, n, values.fill === v)).join('') + '<input type="color" data-set="fill" value="' + (values.fill || '#ffffff') + '" aria-label="Custom fill color"></span>';
    if (shown.includes('width')) {
      const widths = [...new Set([...(WIDTHS[BOXED.includes(key) ? 'box' : key] || WIDTHS.line), Number(values.width)])].sort((a, b) => a - b);
      html += '<label class="prop"><span class="prop-name">Line</span><select data-set="width">' + options(widths, values.width, v => v ? v + ' pt' : 'None') + '</select></label>';
    }
    if (shown.includes('size')) {
      const sizes = [...new Set([8, 9, 10, 11, 12, 14, 16, 18, 20, 24, 28, 36, 48, Number(values.size)])].sort((a, b) => a - b);
      html += '<label class="prop"><span class="prop-name">Text</span><select data-set="size">' + options(sizes, values.size, v => v + ' pt') + '</select></label>';
    }
    if (shown.includes('unit') && sheet) {
      const base = sheet.scale?.unit || 'in', follows = key === 'area' ? sheet.units.square[base] : base, chosen = values.unit || '';
      html += '<label class="prop" title="The unit this measurement is reported in"><span class="prop-name">Unit</span><select data-set="unit"><option value="">Sheet scale (' + host.esc(sheet.units.labels[follows] || follows) + ')</option>' +
        sheet.units[key === 'area' ? 'area' : 'length'].map(u => '<option value="' + u + '"' + (u === chosen ? ' selected' : '') + '>' + host.esc(unitWord(u)) + '</option>').join('') + '</select></label>';
    }
    if (shown.includes('precision')) {
      const words = values.unit === 'ft-in' ? ['1 in', '1/2 in', '1/4 in', '1/8 in', '1/16 in'] : ['0', '0.0', '0.00', '0.000', '0.0000'];
      html += '<label class="prop" title="How finely the value is written"><span class="prop-name">Round to</span><select data-set="precision">' + options([0, 1, 2, 3, 4], values.precision ?? 2, v => words[v]) + '</select></label>';
    }
    if (shown.includes('opacity')) {
      const levels = [...new Set([1, .75, .5, .4, .25, Number(values.opacity)])].sort((a, b) => b - a);
      html += '<label class="prop"><span class="prop-name">Opacity</span><select data-set="opacity">' + options(levels, values.opacity, v => Math.round(v * 100) + '%') + '</select></label>';
    }
    if (shown.includes('dashed')) html += '<button type="button" class="prop-toggle" data-set="dashed" aria-pressed="' + !!values.dashed + '" title="Dashed line">Dashed</button>';
    if (shown.includes('label')) html += '<label class="prop" title="A name for what is measured. Measurements with the same label are added up in the Measurements table."><span class="prop-name">Label</span>' +
      '<input type="text" data-set="text" maxlength="120" placeholder="Such as Sidewalk" autocomplete="off" value="' + host.esc(values.text || '') + '"></label>';
    if (one && (BOXED.includes(one.type) || one.comment)) {
      // Text boxes and callouts can carry a comment's numbered tab. Other markups only show a link they already have.
      const list = host.comments(), known = list.some(r => r.id === one.comment), words = r => host.esc(r.id + ' · ' + String(r.title || r.text || '').replace(/\s+/g, ' ').slice(0, 44));
      html += '<label class="prop" title="Link this text box to a comment on this sheet. It then carries the comment’s numbered tab."><span class="prop-name">Comment</span><select data-set="comment"><option value="">Not linked</option>' +
        (one.comment && !known ? '<option value="' + host.esc(one.comment) + '" selected>' + host.esc(one.comment) + '</option>' : '') +
        list.map(r => '<option value="' + host.esc(r.id) + '"' + (r.id === one.comment ? ' selected' : '') + '>' + words(r) + '</option>').join('') + '</select></label>';
    }
    if (one && BOXED.includes(one.type)) html += '<button type="button" data-act="edit-text" title="Change the wording (or double-click the box)">Edit text</button>' +
      '<button type="button" data-act="add-arrow" title="Add an arrow from this box (or right-click it)">Add arrow</button>';
    else if (one && one.type === 'stamp' && !one.stamp) html += '<button type="button" data-act="edit-text" title="Change the wording (or double-click the stamp)">Edit text</button>';
    if (one?.calibration) {
      const label=host.esc(one.measure.drawing_scale);
      html='<span class="prop reading" title="This measurement uses its own calibration">Drawing: '+label+'</span>'+
        (sheet.scale?'<button type="button" data-act="sheet-scale" title="Replace this drawing’s calibration with '+host.esc(sheet.scale.label)+'">Use sheet scale</button>':'')+html;
    }
    if (one && !BOXED.includes(one.type) && !one.measure)
      html = '<button type="button" data-act="edit-note" title="Public note included in the PDF">'+(one.pdf_note ? 'Edit PDF note' : 'Add PDF note')+'</button>'+html;
    if (html === shownProps) { shelf(context);return; }
    const newTextAction = html.includes('data-act="edit-text"') && !shownProps?.includes('data-act="edit-text"');
    const held = propsBox.contains(document.activeElement) ? document.activeElement : null;
    const again = held && (held.dataset.set ? '[data-set="' + held.dataset.set + '"]' : '') + (held.dataset.value !== undefined ? '[data-value="' + held.dataset.value + '"]' : '') + (held.dataset.act ? '[data-act="' + held.dataset.act + '"]' : '') + (held.dataset.highlighter ? '[data-highlighter="' + held.dataset.highlighter + '"]' : '');
    shownProps = html;
    propsBox.innerHTML = html;
    shelf(context,true);
    if(newTextAction)settings.scrollLeft=0;
    if (again) propsBox.querySelector(again)?.focus({preventScroll: true});
  }

  function setTool(next, keep = false) {
    if (next !== 'select' && (!view || !visible)) return;
    finishDraft(false);
    closeEditor(true);
    closeMenu();
    if (!PLACED.includes(next)) placing = null;
    if (next !== 'tip') tipFor = '';
    tool = next; sticky = keep;
    document.dispatchEvent(new CustomEvent('markzero-tool',{detail:{tool:next}}));
    if (boxing && next !== 'select') setBoxing(false);
    if (next !== 'select') host.cancelPin();
    if (!['select', 'tip'].includes(next)) setSelection([]);
    if (MEASURE_TYPES.includes(next) && !host.toolsOpen('measure')) host.showMeasure(true);
    if (over) { over.classList.toggle('drawing', next !== 'select'); over.dataset.tool = next; }
    hint(HINTS[next]);
    refreshBar();
  }

  // --- drawing the saved markups -----------------------------------------------------------------------------
  function shapeNodes(shapes) {
    const nodes = [];
    for (const s of shapes) {
      let node;
      if (s.k === 'path') {
        node = el('path', {d: s.d, fill: s.f || 'none', stroke: s.s || 'none', opacity: s.o});
        if (s.s) { node.setAttribute('stroke-width', s.w); node.setAttribute('stroke-linejoin', s.r ? 'round' : 'miter'); node.setAttribute('stroke-linecap', s.r && !s.dash ? 'round' : 'butt'); node.setAttribute('stroke-miterlimit', '10'); }
        if (s.dash) node.setAttribute('stroke-dasharray', s.dash.join(' '));
      } else if (s.k === 'text') {
        node = el('text', {x: s.x, y: s.y, 'font-size': s.z, fill: s.c, opacity: s.o, 'font-weight': s.b ? 700 : 400});
        if (s.a) node.setAttribute('transform', 'rotate(' + s.a + ' ' + s.x + ' ' + s.y + ')');
        node.textContent = s.t;
      } else {
        const cx=s.x+s.w/2,cy=s.y+s.h/2,w=s.a%180?s.h:s.w,h=s.a%180?s.w:s.h;
        node = el('image', {x: cx-w/2, y: cy-h/2, width:w, height:h, opacity: s.o, preserveAspectRatio: 'none', href: '/stamp/' + encodeURIComponent(s.stamp)});
        if(s.a)node.setAttribute('transform','rotate('+s.a+' '+cx+' '+cy+')');
      }
      nodes.push([node, s]);
    }
    return nodes;
  }
  const groupOf = id => over?.querySelector(':scope > g.markup[data-id="' + CSS.escape(id) + '"]') || null;
  function above(m) {
    // The drawing that belongs right above this markup: the lowest one with a higher place in the sheet's stack.
    let made = null;
    for (const node of over.querySelectorAll(':scope > g.markup')) {
      const other = items.get(node.dataset.id);
      if (!other || other.id === m.id) continue;
      const higher = byPlace(other, m);
      if (higher > 0) return node;
      if (!higher) { made ??= [...items.keys()]; if (made.indexOf(other.id) > made.indexOf(m.id)) return node; }
    }
    return draftLayer;
  }
  function draw(m, onTop = false) {
    // Put a markup on the sheet at its place in the stack. onTop skips the search when the caller draws from the bottom up.
    const oldGroup=groupOf(m.id), focused=oldGroup&&document.activeElement===oldGroup;
    oldGroup?.remove();
    const shapes = m.shapes || [], tint = shapes.length > 0 && shapes.every(s => s.blend);
    const group = el('g', {'data-id': m.id, class: 'markup' + (selection.has(m.id) ? ' selected' : '') + (m.comment && m.comment === host.currentComment() ? ' linked' : '')});
    const name=({Text:'Sticky note',StrikeOut:'Strike through',Squiggly:'Wavy underline'})[m.variant]||m.variant||m.type;
    const description=[name,m.text||m.label||m.author||m.id,m.measure?readingOf(m):'',m.comment?'Comment '+m.comment:''].filter(Boolean).join(' · ');
    group.setAttribute('role','button');
    group.setAttribute('aria-label',description);
    group.setAttribute('aria-pressed',String(selection.has(m.id)));
    group.setAttribute('tabindex',oldGroup?.getAttribute('tabindex')??(over.querySelector('g.markup[tabindex="0"]')?'-1':'0'));
    group.addEventListener('keydown',e=>{
      if(tool!=='select'||e.ctrlKey||e.metaKey||e.altKey||e.isComposing)return;
      const sel=selection.has(m.id);
      if(e.key===' '||e.key==='Enter'&&!sel){
        e.preventDefault();e.stopPropagation();
        if(e.shiftKey)togglePart(m.id);else if(sel)setSelection([]);else justThis(m.id);
        if(group.isConnected)group.focus({preventScroll:true});
      }else if(!selection.size&&['ArrowRight','ArrowDown','ArrowLeft','ArrowUp'].includes(e.key)){
        const all=[...over.querySelectorAll('g.markup')];
        const step=e.key==='ArrowLeft'||e.key==='ArrowUp'?-1:1;
        const next=all[(all.indexOf(group)+step+all.length)%all.length];
        e.preventDefault();e.stopPropagation();
        group.setAttribute('tabindex','-1');next.setAttribute('tabindex','0');next.focus();
      }
    });
    // A highlight tints whatever lies under it, the sheet and other markups alike, as it does in the exported PDF.
    // The setting sits on the markup's own group: inside a group that glows or fades it would reach no further than that group.
    if (tint) group.style.mixBlendMode = 'multiply';
    const reach = Math.max((COARSE.matches ? 22 : 10) / scale(), 3), hits = [];
    // A text box, stamp or picture is picked anywhere inside its box. Its arrows and outline lie on top of that.
    if (m.rect && (BOXED.includes(m.type) || PLACED.includes(m.type))) hits.push(el('rect', {x: m.rect[0] * view.w, y: m.rect[1] * view.h, width: (m.rect[2] - m.rect[0]) * view.w, height: (m.rect[3] - m.rect[1]) * view.h, class: 'hit', fill: 'transparent', 'pointer-events': 'all'}));
    // An underline, strikeout or squiggle belongs to the entire word, not
    // only a one-point stroke. Keep each line's rotated hit area separate.
    if(m.variant&&m.quads)for(const q of m.quads){
      const points=[0,2,4,6].map(i=>q[i]*view.w+','+q[i+1]*view.h).join(' ');
      hits.push(el('polygon',{class:'hit',points,fill:'transparent','pointer-events':'all'}));
    }
    for (const [node, s] of shapeNodes(shapes)) {
      if (s.blend && !tint) node.style.mixBlendMode = 'multiply';
      if (s.p) node.dataset.part = s.p;             // one arrow of a callout, so it can be hidden while it is drawn afresh
      group.append(node);
      if (s.k !== 'path') continue;
      const hit = el('path', {d: s.d, class: 'hit', 'data-w': s.w || 0, fill: s.f ? 'transparent' : 'none', stroke: 'transparent', 'stroke-width': Math.max(s.w || 0, reach), 'pointer-events': s.f ? 'all' : 'stroke'});
      if (s.p) hit.dataset.part = s.p;
      hits.push(hit);
    }
    group.append(...hits);
    over.insertBefore(group, onTop ? draftLayer : above(m));
    if(focused)group.focus({preventScroll:true});
    drawTab(m);
  }
  function drawTab(m) {
    // A text box linked to a comment carries that comment's pin as a tab, in the comment's current colour.
    tabs.querySelector('[data-markup="' + CSS.escape(m.id) + '"]')?.remove();
    const row = m.comment && BOXED.includes(m.type) ? host.comment(m.comment) : null;
    if (!row) return;
    const [x0, y0, x1, y1] = m.rect, wide = paper.clientWidth, tall = paper.clientHeight;
    // It sits on top of the box at its left corner. Near an edge of the sheet it moves to a side that has room.
    const side = y0 * tall >= TAB[1] ? 'above' : x0 * wide >= TAB[0] ? 'left' : (1 - y1) * tall >= TAB[1] ? 'below' : 'right';
    const spot = {above: [x0, y0], left: [x0, y0], below: [x0, y1], right: [x1, y0]}[side];
    tabs.insertAdjacentHTML('beforeend', host.pinButton(row, 'left:' + spot[0] * 100 + '%;top:' + spot[1] * 100 + '%', 'tab ' + side));
    tabs.lastElementChild.dataset.markup = m.id;
  }
  function erase(id) {
    const removed=groupOf(id),first=removed?.getAttribute('tabindex')==='0';
    removed?.remove();
    if(first)over?.querySelector('g.markup')?.setAttribute('tabindex','0');
    tabs?.querySelector('[data-markup="' + CSS.escape(id) + '"]')?.remove();
    arrows.delete(id); boxless.delete(id);
    if (selection.delete(id)) host.changed();
  }
  function redrawAll() {
    if (!view || !over) return;
    for (const g of [...over.querySelectorAll(':scope > g.markup')]) g.remove();
    tabs.replaceChildren();
    for (const m of [...items.values()].sort(byPlace)) draw(m, true);
    drawSelection();
    refreshBar();
  }

  // --- selection ---------------------------------------------------------------------------------------------
  function handlesFor(m) {
    if (POINTED.includes(m.type)) {
      // The handle of a counted item rings its numbered dot, so the number can still be read.
      const ring = m.type === 'count' ? Math.max(5, (Number(m.size) || 0) * .62) : 0;
      return m.points.map((p, i) => ({key: 'p' + i, x: p[0], y: p[1], round: true, ring}));
    }
    const [x0, y0, x1, y1] = boxOf(geometryOf(m), true), mx = (x0 + x1) / 2, my = (y0 + y1) / 2;
    const all = {nw: [x0, y0], n: [mx, y0], ne: [x1, y0], e: [x1, my], se: [x1, y1], s: [mx, y1], sw: [x0, y1], w: [x0, my]};
    // A picture keeps its proportions, so it is sized from its corners.
    const list = (m.stamp || m.type === 'image' ? ['nw', 'ne', 'se', 'sw'] : Object.keys(all)).map(k => ({key: k, x: all[k][0], y: all[k][1]}));
    (m.tips || []).forEach((tip, i) => list.push({key: 'tip' + i, x: tip[0], y: tip[1], round: true}));
    return list;
  }
  function drawSelection(preview) {
    // preview maps a markup's id to the geometry it has while it is being dragged.
    if (!pickLayer) return;
    pickLayer.replaceChildren();
    const rows = visible ? chosenRows() : [];
    const s = scale(), size = (COARSE.matches ? 11 : 8) / s, pad = 3 / s;
    for (const m of rows) {
      const g = preview?.get(m.id) || geometryOf(m), bare = boxless.has(m.id), picked = arrows.get(m.id);
      // A callout whose arrows alone are selected shows no frame around its text box.
      if (!bare && (rows.length > 1 || !['line', 'arrow', 'dimension'].includes(m.type))) {
        const [x0, y0, x1, y1] = boxOf(g, true);
        pickLayer.append(el('rect', {class: 'pick-box', x: x0 * view.w - pad, y: y0 * view.h - pad, width: (x1 - x0) * view.w + 2 * pad, height: (y1 - y0) * view.h + 2 * pad, 'stroke-width': 1 / s, 'stroke-dasharray': 4 / s + ' ' + 3 / s}));
      }
      if (rows.length > 1) {
        // A group is moved as one; handles belong to a single markup. Its selected arrows are marked where they point.
        for (const i of picked || []) if (g.tips?.[i]) pickLayer.append(el('circle', {class: 'pick-handle on still', cx: g.tips[i][0] * view.w, cy: g.tips[i][1] * view.h, r: size / 2, 'stroke-width': 1.2 / s}));
        continue;
      }
      const [l,t,r,b]=boxOf(g,true);
      const width=(r-l)*view.w*s, height=(b-t)*view.h*s;
      const room=COARSE.matches?58:29;
      for (const h of handlesFor({...m, ...g})) {
        // Omit only the redundant edge handles when they would obscure the selection.
        if((width<room&&(h.key==='n'||h.key==='s')) || (height<room&&(h.key==='w'||h.key==='e')))continue;
        const tip = h.key.startsWith('tip') ? Number(h.key.slice(3)) : -1;
        if (bare && tip < 0) continue;
        const node = h.round ? el('circle', {cx: h.x * view.w, cy: h.y * view.h, r: h.ring ? h.ring + 2 / s : size / 2}) : el('rect', {x: h.x * view.w - size / 2, y: h.y * view.h - size / 2, width: size, height: size});
        if(!h.round)node.setAttribute('rx',2.5/s);
        node.setAttribute('class', 'pick-handle' + (h.ring ? ' ring' : '') + (picked?.has(tip) ? ' on' : '')); node.setAttribute('stroke-width', (h.ring ? 1.6 : 1.2) / s); node.dataset.handle = h.key;
        node.style.cursor = {n: 'ns-resize', s: 'ns-resize', e: 'ew-resize', w: 'ew-resize', nw: 'nwse-resize', se: 'nwse-resize', ne: 'nesw-resize', sw: 'nesw-resize'}[h.key] || 'move';
        if(COARSE.matches){
          // A larger invisible target preserves finger precision without covering the ink.
          // At small scales leave the middle of the box free for dragging.
          const rx=(h.round?14:Math.min(14,Math.max(7,width*.31)))/s;
          const ry=(h.round?14:Math.min(14,Math.max(7,height*.31)))/s;
          const hit=el('ellipse',{class:'pick-handle pick-hit',cx:h.x*view.w,cy:h.y*view.h,rx,ry});
          hit.dataset.handle=h.key;hit.style.cursor=node.style.cursor;
          pickLayer.append(hit);
        }
        pickLayer.append(node);
      }
    }
  }
  const tipCount = m => m && BOXED.includes(m.type) ? m.tips?.length || 0 : 0;
  const allArrows = ids => new Map([...ids].map(id => [id, Array.from({length: tipCount(items.get(id))}, (_, i) => i)]));
  const picks = () => ({tips: new Map([...arrows].map(([id, set]) => [id, new Set(set)])), bare: new Set(boxless)});      // a copy to change and hand back
  const pickKey = () => JSON.stringify([[...selection].sort(), [...arrows].map(([id, set]) => [id, [...set].sort()]).sort(), [...boxless].sort()]);
  function updateSelectionTools(changed) {
    // The inspector and tool rows resize the scrollport. Keep the selected
    // drawing stationary where possible, and in view when the page fits.
    // Only move the page's scrollport, never the app or its side panels.
    const area = paper?.closest('#scroll');
    const target = changed && selection.size === 1 && area ? groupOf(selection.values().next().value) : null;
    const start = target?.getBoundingClientRect();
    refreshBar();
    if (changed) host.changed();
    if (!start || !target.isConnected || !area.isConnected) return;
    const box = area.getBoundingClientRect(), end = target.getBoundingClientRect();
    const shift = (left, right, origin, min, max) => {
      const delta = left - origin;
      if (right - left > max - min - 32) return delta;
      return Math.max(right - max + 16, Math.min(delta, left - min - 16));
    };
    area.scrollLeft += shift(end.left, end.right, start.left, box.left, box.right);
    area.scrollTop += shift(end.top, end.bottom, start.top, box.top, box.bottom);
  }
  function setSelection(ids, {tips = null, bare = null, holdTools = false} = {}) {
    /* Select these markups. tips maps a callout's id to the numbers of its arrows that are selected with it, and
       bare names the callouts whose arrows alone are selected. Left out, a callout is selected by its text box:
       dragging it then leaves its arrows pointing where they did. */
    const next = new Set([...ids].filter(id => items.has(id))), nextArrows = new Map(), nextBare = new Set();
    for (const id of [...next]) {
      const count = tipCount(items.get(id)), got = new Set([...(tips?.get(id) || [])].filter(i => Number.isInteger(i) && i >= 0 && i < count));
      if (got.size) nextArrows.set(id, got);
      if (bare?.has(id)) { if (got.size) nextBare.add(id); else next.delete(id); }       // with nothing of it selected, it is not selected
    }
    const same = next.size === selection.size && [...next].every(id => selection.has(id)), before = pickKey();
    selection = next; arrows = nextArrows; boxless = nextBare;
    if (nudgeBase && before !== pickKey()) flushNudge();
    if (!over) return;
    const entry=selection.values().next().value;
    for (const g of over.querySelectorAll(':scope > g.markup')){
      const on=selection.has(g.dataset.id);
      g.classList.toggle('selected',on);g.setAttribute('aria-pressed',String(on));
      if(entry)g.setAttribute('tabindex',entry===g.dataset.id?'0':'-1');
    }
    drawSelection();
    if (!holdTools) updateSelectionTools(!same);
  }
  const justThis = (id, tip = -1, holdTools = false) =>
    setSelection([id], tip < 0 ? {holdTools} : {holdTools, tips: new Map([[id, [tip]]]), bare: new Set([id])});
  function togglePart(id, tip = -1) {
    // Add one markup, or one arrow of a callout, to the selection, or take it out again.
    const held = picks(), ids = new Set(selection);
    if (tip < 0) {
      if (ids.has(id) && !held.bare.has(id)) held.bare.add(id);      // the text box leaves the selection; arrows selected with it stay
      else { ids.add(id); held.bare.delete(id); }
    } else {
      const set = held.tips.get(id) || new Set();
      if (ids.has(id) && set.has(tip)) set.delete(tip);
      else { if (!ids.has(id)) held.bare.add(id); ids.add(id); set.add(tip); }
      held.tips.set(id, set);
    }
    setSelection(ids, held);
  }
  const partAt = (node, m) => { const found = /^tip:(\d+)$/.exec(node?.dataset?.part || ''); return found && Number(found[1]) < tipCount(m) ? Number(found[1]) : -1; };
  const heldCount = () => [...selection].reduce((n, id) => n + (boxless.has(id) ? 0 : 1) + (arrows.get(id)?.size || 0), 0);
  function trimPicks(counts) {
    // Keep the arrow selection true to the markups as they are now. counts holds how many arrows each callout had.
    for (const [id, set] of [...arrows]) {
      const count = selection.has(id) ? tipCount(items.get(id)) : 0;
      if (!count || counts && counts.get(id) !== count) { arrows.delete(id); continue; }
      for (const i of [...set]) if (i >= count) set.delete(i);
      if (!set.size) arrows.delete(id);
    }
    for (const id of [...boxless]) if (!arrows.has(id)) boxless.delete(id);
  }

  // --- saving ------------------------------------------------------------------------------------------------
  // Each sheet keeps its own markups and undo history. A save still waiting when the reviewer turns the page
  // finishes against the sheet it was made on and never lands on the next one.
  const here = () => view ? {where: view, map: items, history} : null;
  const onScreen = page => page.map === items && !!over;
  async function call(op, params, review) {
    saving++; refreshBar();
    try { return await host.api(op, {review, render: true, ...params}); }
    finally { saving--; refreshBar(); }
  }
  const bodyOf = m => ({id: m.id, doc: m.doc, page: m.page, z: m.z, ...fieldsOf(m)});      // a markup put back by undo returns to its place in the stack
  function remember(entry, page) { const h = page.history; h.undo.push(entry); if (h.undo.length > 100) h.undo.shift(); h.redo.length = 0; }
  // Saves run one at a time, in the order the reviewer made them. Each one reads the version the last one left,
  // so two quick changes to the same markup can never collide.
  let chain = Promise.resolve();
  function inTurn(task) { const next = chain.then(task, task); chain = next.catch(() => {}); return next; }
  async function send(page, actions) {
    // One change uses its own operation, so the activity log reads naturally. Several are saved together or not at all.
    const review = page.where.review;
    if (actions.length > 1) return (await call('markup_batch', {actions}, review)).results;
    const [[verb, detail]] = Object.entries(actions[0]);
    if (verb === 'create') return [await call('markup_create', {markup: detail}, review)];
    if (verb === 'update') return [await call('markup_update', detail, review)];
    return [await call('markup_delete', {...detail, render: undefined}, review)];
  }
  function settleRows(page, results) {
    // Put what the server saved on the sheet.
    for (const row of results) {
      if (row.deleted) { page.map.delete(row.id); if (onScreen(page)) erase(row.id); continue; }
      const was = page.map.get(row.id);
      page.map.set(row.id, row);
      if (!onScreen(page)) continue;
      if (tipCount(was) !== tipCount(row)) { arrows.delete(row.id); boxless.delete(row.id); }      // its arrows are no longer the ones that were selected
      draw(row);
    }
  }
  function commit(steps, options = {}) {
    /* Save changes as one step the reviewer can undo. Each step is {kind: 'create', body}, {kind: 'update', id,
       changes} or {kind: 'delete', id}. changes may be a function of the markup as it is when its turn comes. */
    const page = here();
    return inTurn(() => page && steps.length ? save(page, steps, options) : null);
  }
  async function save(page, steps, {record = true, choose = false}) {
    const live = steps.filter(s => s.kind === 'create' || page.map.has(s.id));
    if (!live.length) return null;
    try {
      const before = live.map(s => page.map.get(s.id));
      const asked = live.map((s, i) => s.kind === 'update' ? (typeof s.changes === 'function' ? s.changes(before[i]) : s.changes) : null);
      const results = await send(page, live.map((s, i) => s.kind === 'create' ? {create: {doc: page.where.doc, page: page.where.page, ...s.body}}
        : s.kind === 'update' ? {update: {id: s.id, version: before[i].version, changes: asked[i]}} : {delete: {id: s.id, version: before[i].version}}));
      const done = [];
      live.forEach((s, i) => {
        const was = before[i], row = results[i];
        if (s.kind === 'create') done.push({kind: 'create', id: row.id, body: bodyOf(row)});
        else if (s.kind === 'delete') done.push({kind: 'delete', id: s.id, body: bodyOf(was)});
        else if (row.version !== was.version) {
          const keys = new Set(Object.keys(asked[i]));
          if (was.rect && JSON.stringify(row.rect) !== JSON.stringify(was.rect)) keys.add('rect');       // a text box may come back taller
          const pick = from => Object.fromEntries([...keys].map(k => [k, from[k] === undefined ? copy(UNSET[k] ?? null) : copy(from[k])]));
          done.push({kind: 'update', id: s.id, before: pick(was), after: pick(row)});
        }
      });
      settleRows(page, results);
      if (record && done.length) remember({steps: done}, page);
      // New copies come selected whole, arrows and all, so they can be dragged to where they belong.
      if (onScreen(page)) { if (choose) { const made = results.filter(r => !r.deleted).map(r => r.id); setSelection(made, {tips: allArrows(made)}); } else { drawSelection(); refreshBar(); } }
      return results;
    } catch (e) {
      host.flash(e.message);
      if (onScreen(page)) { if (e.status === 409 || e.status === 404) await load(true); else redrawAll(); }
      return null;
    }
  }
  async function create(fields, choose = false) { return (await commit([{kind: 'create', body: fields}], {choose}))?.[0] || null; }
  async function replay(page, entry, forward) {
    // Undo and redo run the opposite saved operations, so the activity log shows what actually happened.
    try {
      const actions = (forward ? entry.steps : [...entry.steps].reverse()).map(step => {
        const makes = step.kind === 'create' ? forward : step.kind === 'delete' ? !forward : null;
        if (makes === true) return {create: step.body};
        const m = page.map.get(step.id);
        if (!m) throw Error('That markup is no longer on this sheet.');
        return makes === false ? {delete: {id: step.id, version: m.version}} : {update: {id: step.id, version: m.version, changes: forward ? step.after : step.before}};
      });
      const results = await send(page, actions);
      settleRows(page, results);
      if (onScreen(page)) setSelection(results.filter(r => !r.deleted).map(r => r.id), picks());
      return true;
    } catch (e) { host.flash((forward ? 'Redo' : 'Undo') + ' was not possible. ' + e.message); if (onScreen(page)) await load(true); return false; }
  }
  function undo() { const page = here(); return inTurn(async () => { const entry = page?.history.undo.pop(); if (!entry) return; if (await replay(page, entry, false)) page.history.redo.push(entry); refreshBar(); }); }
  function redo() { const page = here(); return inTurn(async () => { const entry = page?.history.redo.pop(); if (!entry) return; if (await replay(page, entry, true)) page.history.undo.push(entry); refreshBar(); }); }
  function removeChosen(whole = false) {
    // Delete what is selected. Of a callout whose arrows alone are selected, only those arrows go, unless whole asks for the markup.
    return commit(chosenRows().map(m => {
      if (whole || !boxless.has(m.id)) return {kind: 'delete', id: m.id};
      const gone = new Set(arrows.get(m.id));
      return {kind: 'update', id: m.id, changes: now => ({tips: (now.tips || []).filter((_, i) => !gone.has(i))})};
    }));
  }
  function reorder(to) {
    // Bring the selected markups forward or send them back. The server works out the places, and undo puts each one back.
    const page = here(), ids = chosenRows().map(m => m.id);
    if (!page || !ids.length) return null;
    return inTurn(async () => {
      const live = ids.filter(id => page.map.has(id));
      if (!live.length) return null;
      try {
        const places = new Map(live.map(id => [id, page.map.get(id).z]));
        const results = (await call('markup_order', {ids: live, to}, page.where.review)).results;
        for (const row of results) if (!places.has(row.id)) places.set(row.id, page.map.get(row.id)?.z);      // the server may have had to make room
        const done = results.map(row => ({kind: 'update', id: row.id, before: {z: places.get(row.id)}, after: {z: row.z}}));
        settleRows(page, results);
        if (done.length) remember({steps: done}, page); else host.flash(NO_MOVE[to]);
        if (onScreen(page)) { drawSelection(); refreshBar(); }
        return results;
      } catch (e) {
        host.flash(e.message);
        if (onScreen(page)) { if (e.status === 409 || e.status === 404) await load(true); else redrawAll(); }
        return null;
      }
    });
  }

  async function load(force = false) {
    if (!view) return;
    const seq = ++loadSeq, key = view.key, where = {review: view.review, doc: view.doc, page: view.page};
    let rows, info;
    try { [rows, info] = await Promise.all([host.api('markups_list', {...where, render: true}), host.api('scale_get', where)]); }
    catch (e) { if (seq === loadSeq && view?.key === key) host.flash('Markups could not be loaded. ' + e.message); return; }
    if (seq !== loadSeq || view?.key !== key) return;
    sheet = info;
    if (!force && engaged()) { reloadLater = true; refreshBar(); return; }      // never redraw under an edit in progress
    reloadLater = false;
    const counts = new Map([...arrows.keys()].map(id => [id, tipCount(items.get(id))]));
    items.clear();
    for (const row of rows) items.set(row.id, row);
    const reveal = wanted?.key === key && items.has(wanted.id) ? wanted.id : '';
    if (wanted?.key === key) wanted = null;
    const kept = reveal ? [reveal] : [...selection].filter(id => items.has(id));
    const changed = kept.length !== selection.size || kept.some(id => !selection.has(id));
    selection = new Set(kept);
    if (reveal) { arrows = new Map(); boxless = new Set(); } else trimPicks(counts);
    redrawAll();
    if (changed) host.changed();
    if (reveal) groupOf(reveal)?.scrollIntoView({block: 'center', inline: 'center'});
  }
  function settle() {
    // Pick up changes from other people or agents that arrived while this reviewer was mid-edit.
    if (reloadLater && !engaged()) load();
  }

  // --- pointer work ------------------------------------------------------------------------------------------
  function at(e) {
    const r = over.getBoundingClientRect();
    return [clamp((e.clientX - r.left) / r.width), clamp((e.clientY - r.top) / r.height)];
  }
  const px = p => [p[0] * view.w, p[1] * view.h];
  const far = (a, b, pixels = 4) => Math.hypot((a[0] - b[0]) * view.w, (a[1] - b[1]) * view.h) * scale() > pixels;      // more than a click
  const gesture = () => tool === 'highlight' ? (marker ? 'free' : 'drag') : tool === 'pen' ? 'free' : CLICKS[tool] ? 'clicks' : 'drag';
  function aimed(p, e) {
    // With Shift held, the next point of a straight-sided drawing stays level with, upright from or at 45° to the last.
    const last = draft?.points?.at(-1);
    return e.shiftKey && last && STRAIGHT.includes(draft.type) ? snapAngle(last, p, view.w, view.h) : p;
  }
  function squared(a, p) {
    // The corner that makes a square of a box dragged from a toward p.
    const dx = (p[0] - a[0]) * view.w, dy = (p[1] - a[1]) * view.h, side = Math.max(Math.abs(dx), Math.abs(dy));
    return [clamp(a[0] + (dx < 0 ? -side : side) / view.w), clamp(a[1] + (dy < 0 ? -side : side) / view.h)];
  }
  function showDraft() {
    const finish = bar.querySelector('.touch-finish');
    if (finish) finish.hidden = draft?.kind !== 'clicks';
    if (!draftLayer) return;
    draftLayer.replaceChildren();
    const s = scale(), w = view.w, h = view.h;
    if (band) {
      // Left to right takes what is wholly inside the box; right to left takes whatever it touches.
      const crossing = band.b[0] < band.a[0];
      draftLayer.append(el('rect', {class: 'band ' + (crossing ? 'crossing' : 'window'), x: Math.min(band.a[0], band.b[0]) * w, y: Math.min(band.a[1], band.b[1]) * h,
        width: Math.abs(band.b[0] - band.a[0]) * w, height: Math.abs(band.b[1] - band.a[1]) * h, 'stroke-width': 1.2 / s, 'stroke-dasharray': crossing ? 5 / s + ' ' + 4 / s : 'none'}));
    }
    if (!draft) return;
    const style = draft.type === 'tip' ? {...BASE, color: items.get(tipFor)?.color || BASE.color} : styleFor(draft.style);
    const stroke = {fill: 'none', stroke: style.color, 'stroke-width': Math.max(style.width, 1 / s), 'stroke-linejoin': 'round', 'stroke-linecap': 'round', opacity: style.opacity};
    const dashed = {fill: 'none', stroke: style.color, 'stroke-width': 1.2 / s, 'stroke-dasharray': 5 / s + ' ' + 4 / s};
    const run = points => points.map(p => p[0] * w + ',' + p[1] * h).join(' ');
    const dot = (p, look) => el('circle', {cx: p[0] * w, cy: p[1] * h, r: 3 / s, ...look});
    if (draft.kind === 'aim') {
      const m = items.get(tipFor);
      if (m) draftLayer.append(el('polyline', {points: run([[Math.min(m.rect[2], Math.max(m.rect[0], draft.hover[0])), Math.min(m.rect[3], Math.max(m.rect[1], draft.hover[1]))], draft.hover]), ...dashed}), dot(draft.hover, {fill: style.color}));
      return;
    }
    if (draft.kind === 'free') { draftLayer.append(el('polyline', {points: run(draft.points), ...stroke})); return; }
    if (draft.kind === 'drag') {
      const a = draft.a, b = draft.b;
      const box = {x: Math.min(a[0], b[0]) * w, y: Math.min(a[1], b[1]) * h, width: Math.abs(b[0] - a[0]) * w, height: Math.abs(b[1] - a[1]) * h};
      if (draft.type === 'highlight') draftLayer.append(el('rect', {...box, fill: style.color, opacity: style.opacity}));
      else if (draft.type === 'rectangle') draftLayer.append(el('rect', {...box, ...stroke, 'stroke-linejoin': 'miter', fill: style.fill || 'none'}));
      else if (draft.type === 'ellipse') draftLayer.append(el('ellipse', {cx: box.x + box.width / 2, cy: box.y + box.height / 2, rx: box.width / 2, ry: box.height / 2, ...stroke, fill: style.fill || 'none'}));
      else if (['cloud', 'text'].includes(draft.type)) draftLayer.append(el('rect', {...box, ...dashed}));
      else if (draft.type === 'callout') draftLayer.append(el('polyline', {points: run([a, b]), ...dashed}), dot(a, {fill: style.color}));
      else draftLayer.append(el('polyline', {points: run([a, b]), ...stroke}));
      return;
    }
    // Drawn one click at a time: the points so far, then a line to the pointer.
    const points = draft.hover && draft.points.length < draft.most ? [...draft.points, draft.hover] : draft.points;
    const closed = ['polygon', 'area'].includes(draft.type) && points.length > 2, arc = draft.type === 'radius' && points.length === 3 && arcThrough(...points.map(px));
    if (draft.type === 'count') {
      draft.points.forEach((p, i) => {
        const number = el('text', {x: p[0] * w, y: p[1] * h + style.size * .36, 'font-size': style.size, 'font-weight': 700, 'text-anchor': 'middle', fill: '#fff'});
        number.textContent = i + 1;
        draftLayer.append(el('circle', {cx: p[0] * w, cy: p[1] * h, r: style.size * .62 * (i > 8 ? 1.24 : 1), fill: style.color, stroke: '#fff', 'stroke-width': 1, opacity: style.opacity}), number);
      });
    } else {
      if (arc) draftLayer.append(el('polyline', {points: arcPoints(arc, 48).map(p => p.join(',')).join(' '), ...stroke}));
      else draftLayer.append(el(closed ? 'polygon' : 'polyline', {points: run(points), ...stroke, fill: closed && style.fill ? style.fill : 'none', 'fill-opacity': draft.type === 'area' ? .35 : 1}));
      for (const p of draft.points) draftLayer.append(dot(p, {fill: '#fff', stroke: style.color, 'stroke-width': 1.2 / s}));
    }
    const measured = draft.type === 'count' ? draft.points : points;      // a count reads the items clicked so far, a length reads on to the pointer
    const words = MEASURE_TYPES.includes(draft.type) ? reading(draft.type, measured.map(px), sheet) : draft.type === 'calibrate' && points.length > 1 ? reading('dimension', points.map(px), null) + ' on the paper' : '';
    const spot = draft.hover || draft.points.at(-1);
    if (words && spot && (points.length > 1 || draft.type === 'count')) {
      // The reading follows the pointer and stays on the sheet near its edges.
      const right = spot[0] > .82, top = spot[1] * h * s < 30;
      const label = el('text', {class: 'readout', x: spot[0] * w + (right ? -12 : 12) / s, y: spot[1] * h + (top ? 24 : -10) / s, 'font-size': 13 / s, 'stroke-width': 3.5 / s, 'text-anchor': right ? 'end' : 'start'});
      label.textContent = words;
      draftLayer.append(label);
    }
  }
  function styleFields(key) {
    // The saved look of a tool, as the fields of the markup it draws.
    const style = styleFor(key), out = {};
    for (const k of PROPS[key]) {
      if (k === 'label') { if (labels[key]) out.text = labels[key]; }
      else if (k === 'unit') { if (style.unit && sheet?.units[key === 'area' ? 'area' : 'length'].includes(style.unit)) out.unit = style.unit; }
      else out[k] = style[k];
    }
    return out;
  }
  function afterCreate(row) {
    if (!row) return;
    if (tool !== row.type) { refreshBar(); return; }      // another tool was chosen while this one was being saved
    if (!sticky && !REPEAT.includes(tool)) setTool('select');
    if (tool === 'select') setSelection([row.id]);
  }
  async function finishDraft(save = true) {
    const d = draft;
    draft = null;
    showDraft();
    if (!d || d.kind !== 'clicks' || !save) { settle(); return; }
    const points = d.points.map(p => p.map(round));
    if (points.length < d.least) host.flash(NEED[d.type]);
    else if (d.type === 'calibrate') { setTool('select'); calibrateDialog(host, sheetContext(), points, () => load()); }
    else afterCreate(await create({type: d.type, points, ...styleFields(d.style)}));
    settle();
  }
  function showReshape(m, g) {
    // While a point, an arrow or a corner is dragged, trace where the outline will go.
    const s = scale(), look = {fill: 'none', stroke: m.color, 'stroke-width': 1.4 / s, 'stroke-dasharray': 5 / s + ' ' + 4 / s};
    const run = points => points.map(p => p[0] * view.w + ',' + p[1] * view.h).join(' ');
    if (g.points) draftLayer.append(el(['polygon', 'area'].includes(m.type) ? 'polygon' : 'polyline', {points: run(g.points), ...look}));
    else if (m.type === 'ellipse' && g.rect) draftLayer.append(el('ellipse', {cx: (g.rect[0] + g.rect[2]) / 2 * view.w, cy: (g.rect[1] + g.rect[3]) / 2 * view.h, rx: (g.rect[2] - g.rect[0]) / 2 * view.w, ry: (g.rect[3] - g.rect[1]) / 2 * view.h, ...look}));
    if (g.rect && g.tips) { groupOf(m.id)?.classList.add('rerouting'); liveArrows(m, g); }
  }
  function liveArrows(m, g) {
    // The arrows of a callout as they will be drawn for the geometry g, while its box or one of its arrows is under the pointer.
    const rect = [g.rect[0] * view.w, g.rect[1] * view.h, g.rect[2] * view.w, g.rect[3] * view.h], width = Number(m.width) || 0;
    const run = points => points.map(p => p[0] + ',' + p[1]).join(' ');
    for (const tip of g.tips || []) {
      const route = leader(rect, px(tip));
      if (!route.length) continue;                  // the box lies over the place this arrow points to
      const {head, end} = arrowHead(route[1], route[0], Math.max(width, 1));
      draftLayer.append(el('polyline', {points: run([end, ...route.slice(1)]), fill: 'none', stroke: m.color, 'stroke-width': Math.max(width, .75), 'stroke-linejoin': 'round', 'stroke-linecap': 'round', opacity: m.opacity}));
      if (head) draftLayer.append(el('polygon', {points: run(head), fill: m.color, opacity: m.opacity}));
    }
  }
  function defaultTextWidth() { return Math.min(.34, 190 / view.w); }

  // Selecting a markup shows its settings, which can make the toolbar taller and so move the sheet under a pointer that
  // has not moved. A press therefore remembers the markup it took hold of, and where on the screen that was.
  let pressed = null;
  const pressedAgain = e => pressed && items.has(pressed.id) && e.timeStamp - pressed.time < 800 && Math.hypot(e.clientX - pressed.x, e.clientY - pressed.y) < 6 ? pressed.id : '';
  function onDown(e) {
    if (!view || editor && e.target === editor) return;
    if (e.button === 2) {
      rightDown = true;
      if (tool === 'select') return;                 // the sheet watches this press: a drag selects, a click opens the menu
      // While drawing, a right-click finishes the shape or puts the tool away. It never opens a menu.
      e.preventDefault(); e.stopPropagation();
      if (draft?.kind === 'clicks') finishDraft(true); else if (!draft || draft.kind === 'aim') setTool('select');
      return;
    }
    if (e.button !== 0) return;
    rightDown = false;
    const handle = e.target.closest?.('[data-handle]'), group = e.target.closest?.('g.markup');
    const p = at(e);
    over.focus({preventScroll: true});              // keyboard shortcuts now act on the sheet
    if (tool === 'select') {
      if (!handle && !group) return;
      if (e.pointerType === 'touch' && !handle && !selection.has(group.dataset.id)) {
        touchTap = {id: group.dataset.id, part: e.target.dataset?.part, x: e.clientX, y: e.clientY};
        return;                                       // the sheet moves under this finger; a tap selects (see the click below)
      }
      e.preventDefault(); e.stopPropagation();
      closeEditor(true);
      const id = handle ? [...selection][0] : group.dataset.id, grip = handle?.dataset.handle || '';
      // Which arrow of a callout the press is on, or -1 for the markup itself.
      const tip = handle ? (grip.startsWith('tip') ? Number(grip.slice(3)) : -1) : partAt(e.target, items.get(id));
      if ((!handle || tip >= 0) && (e.shiftKey || (MAC ? e.metaKey : e.ctrlKey))) {      // add to the selection, or take out of it
        pressed = null;
        togglePart(id, tip);
        return;
      }
      // The second press of a double-click still means the markup the first press took, whatever lies under it now.
      const first = pressedAgain(e);
      if (first && first !== id) return;
      if (!first) pressed = handle ? null : {id, x: e.clientX, y: e.clientY, time: e.timeStamp};
      // A press on something already selected drags the whole selection. Otherwise it takes just that markup, or just that arrow.
      const has = selection.has(id) && (tip < 0 ? !boxless.has(id) : !!arrows.get(id)?.has(tip)), among = has && heldCount() > 1;
      // Never resize the page under an active drag. A toolbar appearing
      // between pointerdown and pointerup changes both hit tests and deltas.
      const heldTools = !handle && !has;
      if (heldTools) justThis(id, tip, true);
      const ids = handle ? [id] : [...selection];
      drag = {ids, heldTools, handle: grip || 'move', start: p, from: new Map(ids.map(each => [each, geometryOf(items.get(each))])), now: null, moved: false, only: among && !handle ? {id, tip} : null};
      over.setPointerCapture(e.pointerId);
      return;
    }
    e.preventDefault(); e.stopPropagation();
    const committing = !!editor;
    closeEditor(true);
    if (committing) return;                         // this click placed the text that was being typed
    if (PLACED.includes(tool)) { place(p); return; }
    if (tool === 'tip') { addTip(p, e.shiftKey); return; }
    const kind = gesture();
    if (kind === 'clicks') {
      if (!draft) draft = {type: tool, kind, style: toolKey(), points: [], hover: p, least: CLICKS[tool][0], most: CLICKS[tool][1]};
      const q = aimed(p, e), last = draft.points.at(-1);
      if (!last || far(last, q)) draft.points.push(q);
      draft.hover = q;
      if (draft.points.length >= draft.most) finishDraft(true);
      else { over.setPointerCapture(e.pointerId); showDraft(); }
      return;
    }
    draft = kind === 'free' ? {type: tool, kind, style: toolKey(), points: [p]} : {type: tool, kind, style: toolKey(), a: p, b: p};
    over.setPointerCapture(e.pointerId);
    showDraft();
  }
  function reshaped(m, g, handle, p, d, straight) {
    // Geometry of one markup while a handle is dragged to p.
    if (handle.startsWith('tip')) { const next = copy(g); next.tips[Number(handle.slice(3))] = [round(p[0]), round(p[1])]; return next; }
    if (handle[0] === 'p') {
      const next = copy(g), index = Number(handle.slice(1));
      const q = straight && next.points.length === 2 ? snapAngle(next.points[1 - index], p, view.w, view.h) : p;
      next.points[index] = [round(q[0]), round(q[1])];
      return next;
    }
    const [x0, y0, x1, y1] = boxOf(g, true);
    let nx0 = x0, ny0 = y0, nx1 = x1, ny1 = y1;
    const least = 4 / view.w, leastY = 4 / view.h;
    if (handle.includes('w')) nx0 = Math.min(clamp(x0 + d[0]), x1 - least);
    if (handle.includes('e')) nx1 = Math.max(clamp(x1 + d[0]), x0 + least);
    if (handle.includes('n')) ny0 = Math.min(clamp(y0 + d[1]), y1 - leastY);
    if (handle.includes('s')) ny1 = Math.max(clamp(y1 + d[1]), y0 + leastY);
    if (m.stamp || m.type === 'image') {
      // Keep the picture's proportions: size follows the wider of the two drags, anchored at the opposite corner.
      const ratio = ((y1 - y0) * view.h) / ((x1 - x0) * view.w);
      let wide = (nx1 - nx0) * view.w, tall = (ny1 - ny0) * view.h;
      if (tall / wide > ratio) wide = tall / ratio; else tall = wide * ratio;
      const fit = Math.min(1, (handle.includes('w') ? x1 : 1 - x0) * view.w / wide, (handle.includes('n') ? y1 : 1 - y0) * view.h / tall);
      wide *= fit; tall *= fit;
      if (handle.includes('w')) nx0 = x1 - wide / view.w; else nx1 = x0 + wide / view.w;
      if (handle.includes('n')) ny0 = y1 - tall / view.h; else ny1 = y0 + tall / view.h;
    }
    const fx = (x1 - x0) || 1, fy = (y1 - y0) || 1;
    const sized = eachPoint(g.rect ? {rect: g.rect} : g, (x, y) => [round(nx0 + (x - x0) / fx * (nx1 - nx0)), round(ny0 + (y - y0) / fy * (ny1 - ny0))]);
    return g.tips ? {...sized, tips: g.tips} : sized;
  }
  function moved(d, p, e) {
    // Geometry of everything being dragged, for the pointer now at p.
    const dx = p[0] - d.start[0], dy = p[1] - d.start[1];
    if (d.handle !== 'move') return new Map([[d.ids[0], reshaped(items.get(d.ids[0]), d.from.get(d.ids[0]), d.handle, p, [dx, dy], e.shiftKey)]]);
    const [x0, y0, x1, y1] = unionBox([...d.from].map(([id, g]) => boxOf(carried(id, g))));
    const sx = Math.min(1 - x1, Math.max(-x0, dx)), sy = Math.min(1 - y1, Math.max(-y0, dy));       // what moves stays on the sheet
    return new Map([...d.from].map(([id, g]) => [id, shifted(id, g, sx, sy)]));
  }
  function carried(id, g) {
    // The parts of a selected markup that a move takes along. Of a callout these are its text box and its arrows, each only if selected.
    if (!g.rect || !g.tips) return g;
    const picked = arrows.get(id), out = boxless.has(id) ? {} : {rect: g.rect}, tips = g.tips.filter((_, i) => picked?.has(i));
    return tips.length ? {...out, tips} : out;
  }
  function shifted(id, g, sx, sy) {
    // The geometry of a selected markup moved by sx, sy. Arrows of a callout that are not selected keep pointing where they did.
    const move = (x, y) => [round(x + sx), round(y + sy)];
    if (!g.rect || !g.tips) return eachPoint(g, move);
    const picked = arrows.get(id);
    return {...g, rect: boxless.has(id) ? g.rect : eachPoint({rect: g.rect}, move).rect, tips: g.tips.map((tip, i) => picked?.has(i) ? move(tip[0], tip[1]) : tip)};
  }
  function shiftGroups(from, now) {
    /* Show markups at their new place without redrawing them: each drawing slides with its body. A callout whose
       arrows did not all travel with its text box has them drawn afresh, from the box as it is now to where each points. */
    const near = (a, b) => Math.abs(a - b) < 2e-5;
    for (const [id, g] of now) {
      const was = from.get(id), group = groupOf(id);
      if (!group) continue;
      const a = boxOf(was, true), b = boxOf(g, true), dx = b[0] - a[0], dy = b[1] - a[1];
      group.setAttribute('transform', 'translate(' + dx * view.w + ' ' + dy * view.h + ')');
      const together = !g.rect || !g.tips || g.tips.every((tip, i) => near(tip[0] - was.tips[i][0], dx) && near(tip[1] - was.tips[i][1], dy));
      group.classList.toggle('rerouting', !together);
      if (!together) liveArrows(items.get(id), g);
    }
    tabs.classList.add('moving');
  }
  function onMove(e) {
    if (!view) return;
    const p = at(e);
    if (drag) {
      if (!drag.moved && !far(drag.start, p)) return;
      drag.moved = true;
      drag.now = moved(drag, p, e);
      draftLayer.replaceChildren();
      // Moving shows the real drawings. Reshaping shows an outline until the server redraws the markup.
      if (drag.handle === 'move') shiftGroups(drag.from, drag.now);
      else {
        // An arrow pulled by its handle is drawn as it will be. Any other handle changes the box, which the server draws again.
        const id = drag.ids[0];
        if (!drag.handle.startsWith('tip')) groupOf(id)?.classList.add('reshaping');
        tabs.classList.add('moving'); showReshape(items.get(id), drag.now.get(id));
      }
      drawSelection(drag.now);
      return;
    }
    if (tool === 'tip') { draft = {type: 'tip', kind: 'aim', hover: p}; showDraft(); return; }
    if (!draft) return;
    if (draft.kind === 'free') {
      if (e.shiftKey) draft.points = [draft.points[0], snapAngle(draft.points[0], p, view.w, view.h)];
      else if (draft.points.length === 1 || far(draft.points.at(-1), p)) draft.points.push(p);
    } else if (draft.kind === 'clicks') draft.hover = aimed(p, e);
    else draft.b = !e.shiftKey ? p : ['line', 'arrow'].includes(draft.type) ? snapAngle(draft.a, p, view.w, view.h) : ['rectangle', 'ellipse'].includes(draft.type) ? squared(draft.a, p) : p;
    showDraft();
  }
  async function onUp(e) {
    if (over?.hasPointerCapture?.(e.pointerId)) over.releasePointerCapture(e.pointerId);
    if (drag) {
      const d = drag; drag = null;
      if (d.heldTools) updateSelectionTools(true);
      // What the drag showed stays until the saved drawing takes its place, so nothing jumps back for a moment.
      const tidy = () => { for (const id of d.ids) groupOf(id)?.classList.remove('reshaping', 'rerouting'); tabs?.classList.remove('moving'); if (over && !drag) showDraft(); };
      if (!d.moved || !d.now) {
        // A press that moved nothing leaves the drawing exactly as it is. Redrawing it would take away what the browser
        // saw pressed, and with it the click and the double-click that opens a text box.
        tidy();
        if (d.only) justThis(d.only.id, d.only.tip);      // a plain click on one of several keeps just that one
        settle();
        return;
      }
      const steps = [];
      for (const [id, g] of d.now) {
        const from = d.from.get(id), changes = {};
        for (const k of Object.keys(g)) if (JSON.stringify(g[k]) !== JSON.stringify(from[k])) changes[k] = g[k];
        if (!Object.keys(changes).length) continue;
        // A text box sized from a corner, its top or its bottom keeps that height. Its sides only set where the words wrap.
        if (BOXED.includes(items.get(id)?.type) && /^[ns]/.test(d.handle)) changes.fit = false;
        steps.push({kind: 'update', id, changes});
      }
      const saved = steps.length ? await commit(steps) : null;
      tidy();
      if (!saved && over) { for (const id of d.ids) { const m = items.get(id); if (m) draw(m); } drawSelection(); }
      settle();
      return;
    }
    if (!draft || draft.kind === 'aim') return;
    if (draft.kind === 'clicks') {
      // A length can also be dragged out in one stroke.
      const q = aimed(at(e), e);
      if (draft.most === 2 && draft.points.length === 1 && far(draft.points[0], q, 12)) { draft.points.push(q); finishDraft(true); }
      return;
    }
    const d = draft, type = d.type;
    draft = null; showDraft();
    if (d.kind === 'free') {
      if (d.points.length > 1) {
        const slim = simplify(d.points.map(px), .6 / scale()).map(p => [round(p[0] / view.w), round(p[1] / view.h)]);
        const points = slim.length > 1 ? slim : d.points.map(p => p.map(round));
        afterCreate(await create(type === 'highlight' ? {type, paths: [points], ...styleFields('marker')} : {type, points, ...styleFields(type)}));
      }
      settle();
      return;
    }
    const dragged = far(d.a, d.b), rect = [Math.min(d.a[0], d.b[0]), Math.min(d.a[1], d.b[1]), Math.max(d.a[0], d.b[0]), Math.max(d.a[1], d.b[1])].map(round);
    if (type === 'text') {
      const width = dragged && rect[2] - rect[0] > 30 / view.w ? rect[2] - rect[0] : defaultTextWidth();
      const x = Math.min(dragged ? rect[0] : d.a[0], 1 - width), y = dragged ? rect[1] : d.a[1];
      openEditor({type, rect: [round(x), round(y), round(x + width), round(y)], ...styleFields(type)});
    } else if (type === 'callout') {
      const width = defaultTextWidth();
      let bx = dragged ? d.b[0] : d.a[0] + 70 / view.w, by = dragged ? d.b[1] : d.a[1] - 50 / view.h;
      if (bx < d.a[0]) bx -= width;                      // text sits on the far side of the arrow
      bx = clamp(Math.min(bx, 1 - width)); by = clamp(Math.min(by, 1 - 24 / view.h));
      openEditor({type, tips: [d.a.map(round)], rect: [round(bx), round(by), round(bx + width), round(by)], ...styleFields(type)});
    } else if (['line', 'arrow'].includes(type)) {
      if (dragged) afterCreate(await create({type, points: [d.a.map(round), d.b.map(round)], ...styleFields(type)}));
    } else if (dragged && (rect[2] - rect[0]) * view.w >= 2 && (rect[3] - rect[1]) * view.h >= 2) {
      afterCreate(await create({type, rect, ...styleFields(type)}));
    }
    settle();
  }
  function onDouble(e) {
    if (draft?.kind === 'clicks') { e.preventDefault(); finishDraft(true); return; }
    if (tool !== 'select' || host.pinning() || !visible || e.target.closest?.('.pin,.markup-editor,#live-marker')) return;
    // The press captured the pointer, so the event does not name the markup. It is the one the first press took, or else the one under the pointer.
    const id = pressedAgain(e) || document.elementFromPoint(e.clientX, e.clientY)?.closest?.('g.markup')?.dataset.id;
    pressed = null;
    if (id && items.has(id)) { setSelection([id]); editText(); }
  }

  // --- selecting several, and the right-click menu -------------------------------------------------------------
  function onSheetDown(e) {
    if(e.target.closest?.(".textLayer,.studio-fields,.redaction-preview,.signature-placing"))return;
    tap = null;
    if (e.button === 0) rightDown = false;
    if (host.pinning() || !visible || e.target.closest('.pin,.markup-editor,#live-marker')) return;
    const group = e.target.closest?.('g.markup'), handle = e.target.closest?.('[data-handle]'), bare = !e.target.closest('.markup-layer');
    if (e.button === 2 && tool === 'select') {
      // A right press is watched: dragged, it draws a selection box; let go where it began, it opens the menu.
      rightDown = true;
      e.preventDefault();
      closeEditor(true);
      const tip = handle?.dataset.handle.startsWith('tip') ? 'tip:' + handle.dataset.handle.slice(3) : '';
      press = {pointer: e.pointerId, menu: true, start: at(e), x: e.clientX, y: e.clientY, id: handle ? [...selection][0] : group?.dataset.id || '', part: tip || e.target.dataset?.part || '', add: e.shiftKey || e.ctrlKey || e.metaKey};
    } else if (e.button === 0 && tool === 'select' && bare && (e.shiftKey || boxing)) {
      // Shift and a drag on bare sheet draws the same box, for a touchpad or a pen; on a touch screen after Select area.
      e.preventDefault(); e.stopPropagation();
      press = {pointer: e.pointerId, menu: false, start: at(e), x: e.clientX, y: e.clientY, id: '', part: '', add: true};
    } else {
      if (e.button === 0) { over.focus({preventScroll: true}); if (bare) tap = [e.clientX, e.clientY]; }
      return;
    }
    paper.setPointerCapture(e.pointerId);
    over.focus({preventScroll: true});
  }
  function onSheetMove(e) {
    pointer = [e.clientX, e.clientY];
    if (!press || e.pointerId !== press.pointer) return;
    if (!band && Math.hypot(e.clientX - press.x, e.clientY - press.y) > 4) band = {a: press.start, b: press.start};
    if (band) { band.b = at(e); showDraft(); }
  }
  function onSheetUp(e) {
    if (!press || e.pointerId !== press.pointer) return;
    const was = press, box = band;
    press = band = null;
    if (paper?.hasPointerCapture?.(e.pointerId)) paper.releasePointerCapture(e.pointerId);
    if (box) {
      showDraft();
      const area = [Math.min(box.a[0], box.b[0]) * view.w, Math.min(box.a[1], box.b[1]) * view.h, Math.max(box.a[0], box.b[0]) * view.w, Math.max(box.a[1], box.b[1]) * view.h];
      // Left to right takes what is wholly inside the box; right to left takes whatever it touches. A callout's text box and each of its arrows are taken on their own.
      const crossing = box.b[0] < box.a[0], ids = new Set(was.add ? selection : []), held = was.add ? picks() : {tips: new Map(), bare: new Set()};
      for (const m of items.values()) {
        const got = caught(m, view.w, view.h, area, crossing);
        if (!got.body && !got.tips.length) continue;
        if (got.body) held.bare.delete(m.id); else if (!ids.has(m.id)) held.bare.add(m.id);
        ids.add(m.id);
        if (got.tips.length) held.tips.set(m.id, new Set([...(held.tips.get(m.id) || []), ...got.tips]));
      }
      setSelection(ids, held);
      if (boxing) setBoxing(false);                   // one box per tap on Select area
    } else if (was.menu && e.type === 'pointerup') openMenu(was, e.clientX, e.clientY);
    settle();
  }
  function openMenu(target, x, y) {
    // target: the markup under the pointer, the part of it, and the place on the sheet.
    const hit = items.get(target.id);
    if (hit && !selection.has(hit.id)) { const tip = partAt({dataset: {part: target.part}}, hit); if (target.add) togglePart(hit.id, tip); else justThis(hit.id, tip); }
    const rows = hit ? chosenRows() : [], one = rows.length === 1 ? rows[0] : null, entries = [];
    const loose = rows.length > 0 && rows.every(m => boxless.has(m.id)), picked = rows.reduce((n, m) => n + (arrows.get(m.id)?.size || 0), 0);
    if (one && BOXED.includes(one.type)) {
      const arrow = /^tip:(\d+)$/.exec(target.part), count = one.tips?.length || 0;
      entries.push({label: 'Edit text', run: editText}, {label: 'Add arrow', run: () => startTip(one.id), disabled: count >= MAX_TIPS});
      if (arrow) entries.push({label: 'Delete this arrow', run: () => dropTips(one.id, Number(arrow[1]))});
      else if (count === 1) entries.push({label: 'Delete the arrow', run: () => dropTips(one.id, 0)});
      if (count > 1) entries.push({label: 'Delete all ' + count + ' arrows', run: () => dropTips(one.id)});
      if (one.fit === false) entries.push({label: 'Fit the box to its text', run: () => commit([{kind: 'update', id: one.id, changes: {fit: true}}])});
      entries.push(null);
    } else if (one && one.type === 'stamp' && !one.stamp) entries.push({label: 'Edit text', run: editText}, null);
    else if (one?.measure) entries.push({label: 'Edit label', run: editText}, null);
    if (rows.length) entries.push({label: 'Copy', keys: MOD + 'C', run: () => copyChosen()}, {label: 'Cut', keys: MOD + 'X', run: () => { if (copyChosen()) removeChosen(true); }},
      {label: 'Duplicate', keys: MOD + 'D', run: duplicate}, {label: !loose ? 'Delete' : picked > 1 ? 'Delete the selected arrows' : 'Delete the selected arrow', keys: 'Del', run: () => removeChosen()}, null,
      ...ORDER.map(([to, label, keys]) => ({label, keys: MAC ? '' : keys, run: () => reorder(to)})), null);
    entries.push({label: 'Paste', keys: MOD + 'V', run: () => pasteFromMenu(target.start)}, {label: 'Select all', keys: MOD + 'A', run: selectAll, disabled: !items.size});
    showMenu(x, y, entries, () => over?.focus({preventScroll: true}));
  }
  function selectAll() { if (tool !== 'select') setTool('select'); setSelection(items.keys(), {tips: allArrows(items.keys())}); }
  function startTip(id) { setSelection([id]); tipFor = id; setTool('tip'); tipFor = id; }
  function addTip(p, more) {
    const m = items.get(tipFor), tip = p.map(round);
    if (!m) { setTool('select'); return; }
    // The arrows are read when the save's turn comes, so several added quickly all stay.
    commit([{kind: 'update', id: m.id, changes: now => ({tips: [...(now.tips || []), tip].slice(0, MAX_TIPS)})}]);
    if (!more) setTool('select');
  }
  function dropTips(id, index) {
    commit([{kind: 'update', id, changes: now => ({tips: index === undefined ? [] : (now.tips || []).filter((_, i) => i !== index)})}]);
  }

  // --- text entry --------------------------------------------------------------------------------------------
  function openEditor(fields, existing) {
    closeEditor(true);
    const s = scale(), r = fields.rect, area = document.createElement('textarea');
    area.className = 'markup-editor'; area.maxLength = MAX_TEXT; area.spellcheck = true;
    area.setAttribute('aria-label', existing ? 'Edit markup text' : 'Markup text');
    area.placeholder = 'Type, then click away to place it';
    area.value = existing ? existing.text : '';
    Object.assign(area.style, {left: r[0] * 100 + '%', top: r[1] * 100 + '%', width: (r[2] - r[0]) * 100 + '%', fontSize: fields.size * s + 'px', padding: 3 * s + 'px', color: fields.color, background: fields.fill || '#ffffff'});
    const magnified=COARSE.matches||existing?.variant==='Text'||fields.size*s<12;
    if(magnified){
      const width=Math.min(Math.max(242,(r[2]-r[0])*paper.clientWidth),paper.clientWidth,Math.max(120,innerWidth-36));
      Object.assign(area.style, {width: width + 'px', left: Math.max(0,Math.min(paper.clientWidth - width - 6, r[0] * paper.clientWidth)) + 'px',
        fontSize: '16px', padding: '10px 12px', maxHeight: 'min(210px,30dvh)',overflow:'auto',background:'var(--surface)',color:'var(--ink)'});
      area.classList.add('legible');
    }
    const floor = !magnified&&existing?.fit === false ? (r[3] - r[1]) * paper.clientHeight : 0;      // a box sized by hand keeps its height
    const grow = () => { area.style.height = 'auto'; area.style.height = Math.max(area.scrollHeight, magnified?40:fields.size * 1.2 * s + 6 * s, floor) + 2 + 'px'; };
    editor = area; editor.fields = fields; editor.existing = existing || null;
    paper.append(area);
    grow(); area.addEventListener('input', grow);
    area.addEventListener('keydown', ev => {
      ev.stopPropagation();
      if (ev.key === 'Escape') { ev.preventDefault(); closeEditor(false); }
      else if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); closeEditor(true); }
    });
    area.addEventListener('pointerdown', ev => ev.stopPropagation());
    if(COARSE.matches){
      const actions=document.createElement('div');actions.className='edit-markup-actions';
      actions.innerHTML='<strong>Markup text</strong><button type="button">Cancel</button><button type="button" class="primary">Done</button>';
      actions.onpointerdown=e=>e.preventDefault();
      actions.onclick=e=>{const button=e.target.closest('button');if(button)closeEditor(button.classList.contains('primary'))};
      actions.addEventListener('focusout',e=>{if(editor===area&&e.relatedTarget!==area&&!actions.contains(e.relatedTarget))closeEditor(true)});
      area.actions=actions;settings.append(actions);
    }
    area.addEventListener('blur', e=> { if (editor === area&&!area.actions?.contains(e.relatedTarget)) closeEditor(true); });
    if (existing) groupOf(existing.id)?.classList.add('editing');
    requestAnimationFrame(()=>{
      if(editor!==area)return;
      area.focus();area.select();
      if(magnified)area.scrollIntoView({block:'nearest',inline:'nearest'});
    });
  }
  function closeEditor(save) {
    const area = editor;
    if (!area) return;
    editor = null;
    const {fields, existing} = area, text = area.value.trim();
    area.actions?.remove();area.remove();
    if (existing) groupOf(existing.id)?.classList.remove('editing');
    if (!save || !text) { settle(); return; }
    if (existing) { if (text !== existing.text) commit([{kind: 'update', id: existing.id, changes: {text}}]).then(settle); else settle(); }
    else create({...fields, text}).then(row => { afterCreate(row); settle(); });
  }
  function editNote() {
    const m=single();
    if(!m || m.measure || BOXED.includes(m.type))return;
    const page=here();
    host.modal('PDF note','<form class="annotation-note"><label class="field">Note on this drawing'+
      '<textarea name="note" rows="5" maxlength="8000" placeholder="What should the next reviewer know?"></textarea></label>'+
      '<p class="hint">Anyone who receives the annotated PDF can read this note. It is separate from your workspace comments.</p>'+
      '<p role="alert" hidden></p><div class="actions"><button type="button">Cancel</button><button class="primary" type="submit">Save note</button></div></form>');
    const form=document.querySelector('.annotation-note'), note=form.elements.note;
    note.value=m.pdf_note||'';note.focus();
    form.querySelector('button').onclick=()=>host.closeModal();
    form.onsubmit=async e=>{
      e.preventDefault();
      const value=note.value.trim(), error=form.querySelector('[role=alert]');
      if (value===(m.pdf_note||'')){host.closeModal();return}
      const button=form.querySelector('[type=submit]');
      button.disabled=true;
      const result=onScreen(page)&&await commit([{kind:'update',id:m.id,changes:now=>{
        if (now.version!==m.version)throw Error('Drawing changed. Check the latest note first.');
        return {pdf_note:value};
      }}]);
      if(!form.isConnected)return;
      if(result?.length){host.closeModal();return}
      button.disabled=false;
      error.hidden=false;
      error.textContent='Not saved. Copy this draft before you reopen the drawing to check for changes.';
    };
  }
  function editText() {
    const m = single();
    if (!m) return;
    if (BOXED.includes(m.type)) openEditor({rect: m.rect, size: m.size, color: m.color, fill: m.fill}, m);
    else if (m.measure) propsBox.querySelector('[data-set="text"]')?.focus();
    else if (m.type === 'stamp' && !m.stamp) {
      const esc = host.esc;
      host.modal('Stamp wording', '<form class="stamp-words"><label class="field">Wording<input name="text" maxlength="60" required value="' + esc(m.text) + '" autocomplete="off"></label>' +
        '<label class="field">Second line, such as a name and date<input name="subtext" maxlength="120" value="' + esc(m.subtext || '') + '" autocomplete="off"></label>' +
        '<div class="actions"><button class="primary">Save</button></div></form>');
      const form = document.querySelector('.stamp-words');
      form.elements.text.focus(); form.elements.text.select();
      form.onsubmit = e => {
        e.preventDefault();
        const changes = {}, text = form.elements.text.value.trim(), subtext = form.elements.subtext.value.trim();
        if (text && text !== m.text) changes.text = text;
        if (subtext !== (m.subtext || '')) changes.subtext = subtext;
        host.closeModal();
        if (Object.keys(changes).length) commit([{kind: 'update', id: m.id, changes}]);
      };
    }
  }

  // --- stamps and pictures -----------------------------------------------------------------------------------
  async function chooseStamp() {
    let library;
    try { library = await host.api('stamps_list', {}); } catch (e) { host.flash(e.message); return; }
    const esc = host.esc;
    host.modal('Choose a stamp', '<div class="stamp-picker"><h3>Text stamps</h3><div class="stamp-grid">' +
      library.text.map(s => '<button type="button" class="stamp-chip" data-preset="' + esc(s.id) + '" style="--stamp:' + esc(s.color) + '">' + esc(s.text) + '</button>').join('') + '</div>' +
      '<form class="stamp-custom"><label class="field">Your own wording<input name="text" maxlength="60" placeholder="For example: SEE REVISED SHEET" autocomplete="off"></label><button>Use this text</button></form>' +
      '<label class="ai"><input type="checkbox" name="signed"' + (pref('stamp.signed') === '1' ? ' checked' : '') + '> Add my name and today’s date under the text</label>' +
      '<h3>Image stamps</h3><div class="stamp-grid images">' + library.images.map(s => '<span class="stamp-image"><button type="button" data-image="' + esc(s.id) + '" title="' + esc(s.name) + '"><img alt="' + esc(s.name) + '" src="' + esc(s.url) + '"><small>' + esc(s.name) + '</small></button><button type="button" class="stamp-remove" data-remove="' + esc(s.id) + '" aria-label="Remove ' + esc(s.name) + ' from the library" title="Remove from the library">×</button></span>').join('') +
      (!library.images.length ? '<p class="muted">Add a PNG or JPEG, such as a seal, signature or company stamp. A PNG with a clear background works best.</p>' : '') + '</div>' +
      '<label class="pick-file">Upload an image…<input type="file" accept="image/png,image/jpeg" data-upload-stamp></label><p class="err" role="status"></p></div>');
    const box = document.querySelector('.stamp-picker'), error = box.querySelector('.err');
    const signed = () => { const on = box.querySelector('[name=signed]').checked; pref('stamp.signed', on ? '1' : '0'); return on ? host.actor() + ' · ' + new Date().toLocaleDateString() : ''; };
    const pick = stamp => { placing = {type: 'stamp', ...stamp}; host.closeModal(); setTool('stamp'); };
    box.onclick = async e => {
      const b = e.target.closest('button'); if (!b) return;
      if (b.dataset.preset) pick({stamp: b.dataset.preset, subtext: signed()});
      else if (b.dataset.image) pick({stamp: b.dataset.image});
      else if (b.dataset.remove) {
        b.disabled = true;
        try { await host.api('stamp_delete', {id: b.dataset.remove}); await chooseStamp(); } catch (err) { error.textContent = err.message; b.disabled = false; }
      }
    };
    box.querySelector('.stamp-custom').onsubmit = e => {
      e.preventDefault();
      const text = e.currentTarget.elements.text.value.trim();
      if (text) pick({text: text.toUpperCase(), subtext: signed(), color: styleFor('stamp').color});
    };
    box.querySelector('[data-upload-stamp]').onchange = async e => {
      const file = e.target.files[0]; if (!file) return;
      error.textContent = '';
      try { await host.api('stamp_add', await pictureForUpload(file, file.name)); await chooseStamp(); }
      catch (err) { error.textContent = err.message; }
    };
  }
  async function place(p) {
    // Put the chosen stamp or picture where the reviewer clicked.
    if (!placing) { if (tool === 'stamp') chooseStamp(); else choosePicture(); return; }
    const fields = {...placing, at: p.map(round), opacity: styleFor(placing.type).opacity};
    if (!fields.subtext) delete fields.subtext;
    afterCreate(await create(fields));
  }
  function choosePicture() { if (!view || !visible) return; pictureInput.value = ''; pictureInput.click(); }
  async function storePicture(blob, name) { return host.api('image_add', await pictureForUpload(blob, name)); }
  async function pictureChosen(file) {
    if (!file || !view) return;
    try { const stored = await storePicture(file, file.name); placing = {type: 'image', image: stored.id}; setTool('image'); }
    catch (e) { host.flash(e.message); }
  }
  async function dropPicture(blob, name, where) {
    // A pasted or dropped picture goes straight onto the sheet it was meant for.
    const key = view.key;
    try {
      const stored = await storePicture(blob, name);
      if (view?.key !== key || !over) { host.flash('The picture was not placed because the sheet changed. Paste it again.'); return; }
      if (tool !== 'select') setTool('select');
      await create({type: 'image', image: stored.id, at: where.map(round)}, true);
    } catch (e) { host.flash(e.message); }
  }

  // --- copy and paste ----------------------------------------------------------------------------------------
  function pointerSpot() {
    // Where the pointer is on the sheet as a page fraction, or null when it is somewhere else.
    if (!pointer || !over) return null;
    const r = over.getBoundingClientRect(), x = (pointer[0] - r.left) / r.width, y = (pointer[1] - r.top) / r.height;
    return x >= 0 && x <= 1 && y >= 0 && y <= 1 ? [x, y] : null;
  }
  function viewCentre() {
    // The middle of the part of the sheet that is on screen.
    const r = over.getBoundingClientRect(), frame = (paper.closest('.scroll') || document.documentElement).getBoundingClientRect();
    const x = (Math.max(r.left, frame.left) + Math.min(r.right, frame.right)) / 2, y = (Math.max(r.top, frame.top) + Math.min(r.bottom, frame.bottom)) / 2;
    return [clamp((x - r.left) / r.width), clamp((y - r.top) / r.height)];
  }
  function copyChosen(data) {
    // data is the clipboard of a copy keystroke. Without it, the menu puts the words on the clipboard itself.
    const rows = chosenRows();
    if (!rows.length) return false;
    clip = packClip(rows, view.w, view.h); pastes = 0;
    pref('clip', JSON.stringify(clip));              // other tabs of this workspace can paste it too
    if (data) { data.setData('text/plain', clip.text); data.setData(MIME, JSON.stringify(clip)); }
    else copyText(clip.text);
    return true;
  }
  function pasteMarkups(packed, where, same) {
    /* New markups from copied ones, each its own. They land around the pointer; with same, or when the pointer is
       off the sheet, they keep the place they were copied from, stepped aside so nothing hides its original. */
    if (tool !== 'select') setTool('select');
    const spot = same ? {shift: 0} : where ? {at: where} : {shift: 12 * ++pastes};
    return commit(placeClip(packed, view.w, view.h, spot).map(body => ({kind: 'create', body})), {choose: true});
  }
  function duplicate() {
    const rows = chosenRows();
    if (rows.length) commit(placeClip(packClip(rows, view.w, view.h), view.w, view.h, {shift: 12}).map(body => ({kind: 'create', body})), {choose: true});
  }
  function pasteText(text, where, same) {
    const held = readClip(pref('clip')) || clip;
    if (held && sameText(text, held.text)) return pasteMarkups(held, where, same);
    const words = text.replace(/\r\n?/g, '\n').trim();
    if (!words) { host.flash('There is nothing to paste yet. Copy a markup, a picture or some text first.'); return null; }
    if (words.length > MAX_TEXT) { host.flash('That is too much text for one text box. Paste up to 4,000 characters at a time.'); return null; }
    if (tool !== 'select') setTool('select');
    return create({type: 'text', at: (where || viewCentre()).map(round), text: words, ...styleFields('text')}, true);
  }
  function pasteData(data, same) {
    // Copied markups come back as markups, a copied picture becomes a picture, and anything else becomes a text box.
    const where = pointerSpot(), own = readClip(data.getData(MIME)), picture = own ? null : pictureIn(data);
    if (own) return pasteMarkups(own, where, same);
    if (picture) return dropPicture(picture, picture.name && !/^image\.\w+$/i.test(picture.name) ? picture.name : 'Pasted picture', where || viewCentre());
    return pasteText(data.getData('text/plain'), where, same);
  }
  async function pasteFromMenu(where) {
    // The menu has no keystroke to carry the clipboard, so ask the browser for it. It may ask the reviewer first.
    try {
      const entries = await navigator.clipboard.read();
      for (const entry of entries) { const kind = entry.types.find(t => t.startsWith('image/')); if (kind) return dropPicture(await entry.getType(kind), 'Pasted picture', where); }
      for (const entry of entries) if (entry.types.includes('text/plain')) return pasteText(await (await entry.getType('text/plain')).text(), where, false);
    } catch { /* not allowed, or not a secure page: fall back to what was copied in this workspace */ }
    const held = readClip(pref('clip')) || clip;
    if (held) return pasteMarkups(held, where, false);
    host.flash('Press ' + MOD + 'V to paste here.');
  }
  function sheetHasKeys(combo = false) {
    /* Shortcuts and the clipboard belong to the sheet and its toolbars. They stay out of the way while the reviewer
       types or works in a card. combo says the keys are a Ctrl shortcut or the clipboard, not a plain key. */
    if (!view || !paper?.isConnected || menuOpen() || document.querySelector('dialog[open]')) return false;
    const field = document.activeElement;
    if (!field || field === document.body || over?.contains(field)) return true;
    // A pick list or color box in the markup toolbar chooses with plain keys and has no use for the rest, so undo still works after picking a line width.
    if (inBars(field) && field.matches('select,input[type=color]')) return combo;
    return !field.matches('input,select,textarea') && (inBars(field) || !!field.closest('.module[data-kind=bar]'));      // the sheet's own tool modules, wherever they are docked
  }
  const textChosen = () => !!String(document.getSelection?.() || '').trim();      // the reviewer is copying words from the page
  document.addEventListener('copy', e => { if (sheetHasKeys(true) && visible && !textChosen() && copyChosen(e.clipboardData)) e.preventDefault(); });
  document.addEventListener('cut', e => { if (sheetHasKeys(true) && visible && !textChosen() && copyChosen(e.clipboardData)) { e.preventDefault(); removeChosen(true); } });
  document.addEventListener('paste', e => {
    const same = inPlace; inPlace = false;
    if (e.defaultPrevented || !sheetHasKeys(true) || host.pinning() || !e.clipboardData) return;
    // A PDF file copied in Windows, or pages copied in MarkZeroPDF, become pages of this PDF after this sheet.
    if (host.pastePages?.(e.clipboardData)) { e.preventDefault(); return; }
    if (!visible) return;
    e.preventDefault();
    pasteData(e.clipboardData, same);
  });

  // --- scale and measurements --------------------------------------------------------------------------------
  function sheetContext() {
    return {review: view.review, doc: view.doc, page: view.page, pages: view.pages || 1, w: view.w, h: view.h, info: sheet, label: host.docLabel, go: host.open, pick: () => setTool('calibrate')};
  }

  // --- toolbar actions ---------------------------------------------------------------------------------------
  function setProp(field, raw) {
    const value = field === 'dashed' ? raw : ['width', 'size', 'opacity', 'precision'].includes(field) ? Number(raw) : field === 'text' ? raw.trim() : raw;
    const rows = chosenRows(), key = rows.length === 1 ? keyOf(rows[0]) : rows.length ? '' : toolKey();
    if (field === 'text') { if (!rows.length) labels[key] = value; }      // a label is kept for the next measurements of this visit only
    else if (field !== 'comment' && PROPS[key]?.includes(field)) { styleFor(key)[field] = value; pref('style.' + key, JSON.stringify(styleFor(key))); }
    const takes = m => field === 'comment' || propsOf(m).includes(field === 'text' ? 'label' : field);
    if (rows.length) commit(rows.filter(takes).map(m => ({kind: 'update', id: m.id, changes: {[field]: value}})));
    else refreshBar();
  }
  function exportDialog() {
    if (!view) return;
    const base = '/markup-pdf/' + encodeURIComponent(view.review) + '/' + encodeURIComponent(view.doc);
    host.modal('Download a copy', '<form class="markup-export"><p>Downloads a copy of this PDF with every markup written into it, to the browser’s download folder. The markups open in Bluebeam, Acrobat or a browser, and measurements keep their values. The PDF open here is not changed.</p>' +
      '<label class="ai"><input type="checkbox" name="pins"> Include comment pins as sticky notes, and the numbered tabs of linked text boxes</label>' +
      '<label class="ai"><input type="checkbox" name="flatten"> Flatten: make the marks a permanent part of each page</label>' +
      '<div class="actions"><a class="button primary" download href="' + base + '">Download PDF</a></div></form>');
    const form = document.querySelector('.markup-export'), link = form.querySelector('a');
    form.onchange = () => { const q = ['pins', 'flatten'].filter(k => form.elements[k].checked).map(k => k + '=1'); link.href = base + (q.length ? '?' + q.join('&') : ''); };
    link.onclick = () => setTimeout(() => host.closeModal(), 200);
  }
  function choose(id,toggle=false){
    if(!view||(!visible&&id!=='select')||![...TOOLS,...MEASURES].some(t=>t[0]===id))return;
    if(id==='stamp')return chooseStamp();
    if(id==='image')return choosePicture();
    setTool(toggle&&id===tool&&id!=='select'&&!sticky?'select':id,false);
  }
  const onBarClick = e => {
    const b = e.target.closest('button'); if (!b || b.disabled) return;
    const d = b.dataset;
    if(d.tool)choose(d.tool,true);
    else if (d.highlighter) { marker = d.highlighter === 'draw'; pref('highlight', d.highlighter); setTool('highlight', sticky); }
    else if (d.set === 'dashed') setProp('dashed', b.getAttribute('aria-pressed') !== 'true');
    else if (d.set) setProp(d.set, d.value);
    else if (d.act === 'edit-text') editText();
    else if (d.act === 'edit-note') editNote();
    else if (d.act === 'sheet-scale') {
      const one=single();
      if(one?.calibration&&sheet?.scale)commit([{kind:'update',id:one.id,changes:{calibration:null}}]);
    }
    else if (d.act === 'add-arrow') { const m = single(); if (m) startTip(m.id); }
    else if (d.act === 'scale') { if (view && sheet) scaleDialog(host, sheetContext(), () => load()); }
    else if (d.act === 'table') { if (view && sheet) measurementsDialog(host, sheetContext()); }
    else if (d.act === 'box') { if (tool !== 'select') setTool('select'); setBoxing(!boxing); }
    else if (d.act === 'finish') { if (draft?.kind === 'clicks') finishDraft(true); }
    else if (d.act === 'drop') { finishDraft(false); setTool('select'); }
  };
  function setBoxing(on) {
    boxing = !!on && !!view;
    act('box')?.setAttribute('aria-pressed', String(boxing));
    over?.classList.toggle('boxing', boxing);
    hint(boxing ? 'Drag across the markups to select them.' : HINTS[tool]);
  }
  for (const one of bars) {
    one.addEventListener('click', onBarClick);
    one.addEventListener('dblclick', e => { const b = e.target.closest('[data-tool]'); if (b && b.dataset.tool !== 'select' && !PLACED.includes(b.dataset.tool) && !b.disabled) setTool(b.dataset.tool, true); });
    one.addEventListener('change', e => {
      if (e.target === pictureInput) pictureChosen(pictureInput.files[0]);
      else if (e.target.dataset.set) setProp(e.target.dataset.set, e.target.value);
    });
    one.addEventListener('keydown', e => { if (e.key === 'Enter' && e.target.matches('input[data-set]')) { e.preventDefault(); e.target.blur(); over?.focus({preventScroll: true}); } });
  }
  const shelf=toolShelf({host,bars,properties:propsBox,apply:onBarClick,change:setProp});
  function applyVisible() {
    for (const layer of [over, tabs]) if (layer) layer.style.display = visible ? '' : 'none';
    if (!visible && selection.size) { selection = new Set(); arrows = new Map(); boxless = new Set(); host.changed(); }
    if (pickLayer) drawSelection();
    refreshBar();
  }

  function nudge(dx, dy) {
    // Arrow keys move the selection a point at a time. The moves are saved together once the keys rest.
    const rows = chosenRows();
    if (!rows.length) return;
    if (!nudgeBase) nudgeBase = {map: items, from: new Map(rows.map(m => [m.id, geometryOf(m)]))};
    const [x0, y0, x1, y1] = unionBox(rows.map(m => boxOf(carried(m.id, geometryOf(m)))));
    const sx = Math.min(1 - x1, Math.max(-x0, dx / view.w)), sy = Math.min(1 - y1, Math.max(-y0, dy / view.h));
    for (const m of rows) Object.assign(m, shifted(m.id, geometryOf(m), sx, sy));
    draftLayer.replaceChildren();
    shiftGroups(nudgeBase.from, new Map(rows.map(m => [m.id, geometryOf(m)])));
    drawSelection();
    clearTimeout(nudgeTimer);
    nudgeTimer = setTimeout(flushNudge, 450);
  }
  async function flushNudge() {
    clearTimeout(nudgeTimer);
    const pending = nudgeBase; nudgeBase = null;
    if (!pending) return;
    const tidy = () => { if (shown && over && !drag) showDraft(); };      // the arrows drawn while the keys were moving it
    const steps = [], shown = pending.map === items && !!over;
    for (const [id, base] of pending.from) {
      const m = pending.map.get(id);
      if (!m) continue;
      const target = geometryOf(m), changes = {};
      Object.assign(m, base);                          // back to the saved geometry, so the move is saved as one change
      for (const k of Object.keys(target)) if (JSON.stringify(target[k]) !== JSON.stringify(base[k])) changes[k] = target[k];
      if (Object.keys(changes).length) steps.push({kind: 'update', id, changes});
    }
    if (shown) tabs.classList.remove('moving');
    if (steps.length) await commit(steps); else if (shown) redrawAll();
    tidy();
    settle();
  }
  function key(e) {
    if (e.defaultPrevented || e.altKey || !sheetHasKeys(e.ctrlKey || e.metaKey)) return false;
    const mod = e.ctrlKey || e.metaKey, k = e.key.toLowerCase();
    // Undo takes back the latest change of this sheet's markups, and after those the latest change to the pages.
    if (mod && k === 'z') { host.undoRedo(e.shiftKey); return true; }
    if (mod && k === 'y') { host.undoRedo(true); return true; }
    if(mod&&k==='a'&&document.body.dataset.surface==='read'){
      const text=paper?.querySelector('.textLayer:not(.without-text)');
      if(!text)return false;
      getSelection().selectAllChildren(text);return true;
    }
    if (mod && k === 'a' && visible) { selectAll(); return true; }
    if (mod && k === 'd' && visible && selection.size) { duplicate(); return true; }
    if (mod && k === 'v') inPlace = e.shiftKey;      // with Shift, the paste that follows keeps the copied place
    if (mod && !MAC && visible && selection.size && (e.code === 'BracketRight' || e.code === 'BracketLeft')) {
      reorder(e.code === 'BracketRight' ? (e.shiftKey ? 'front' : 'forward') : e.shiftKey ? 'back' : 'backward');
      return true;
    }
    if (mod) return false;
    if (e.key === 'Escape') {
      // A text box opened for typing takes the focus a frame later. Esc pressed before then still closes it unsaved.
      if (editor) { closeEditor(false); return true; }
      if (press) { press = band = null; showDraft(); }
      else if (tool === 'tip') setTool('select');
      else if (draft) finishDraft(false);
      else if (tool !== 'select') setTool('select');
      else if (selection.size) setSelection([]);
      else return false;
      return true;
    }
    if (e.key === 'Enter') {
      if (draft?.kind === 'clicks') { finishDraft(true); return true; }
      if (document.activeElement?.tagName === 'BUTTON') return false;      // Enter presses the button that has the focus
      const m = tool === 'select' ? single() : null;
      if (m && (BOXED.includes(m.type) || m.measure || m.type === 'stamp' && !m.stamp)) { editText(); return true; }
      return false;
    }
    if (e.key === 'Backspace' && draft?.kind === 'clicks') {       // take back the last point
      draft.points.pop();
      if (draft.points.length) showDraft(); else finishDraft(false);
      return true;
    }
    if ((e.key === 'Delete' || e.key === 'Backspace') && selection.size) { removeChosen(); return true; }      // of a callout's arrows selected alone, just those arrows
    if (selection.size && e.key.startsWith('Arrow')) { const step = e.shiftKey ? 10 : 1; nudge({ArrowLeft: -step, ArrowRight: step}[e.key] || 0, {ArrowUp: -step, ArrowDown: step}[e.key] || 0); return true; }
    if (k.length === 1 && !e.shiftKey && visible) {
      const found = [...TOOLS, ...MEASURES].find(t => t[2].toLowerCase() === k);
      if (found) { if (found[0] === 'stamp') chooseStamp(); else if (found[0] === 'image') choosePicture(); else setTool(found[0]); return true; }
    }
    return false;
  }
  document.addEventListener('keydown', e => { if (key(e)) e.preventDefault(); });

  // --- lifecycle ---------------------------------------------------------------------------------------------
  function mount(sheetNode, target) {
    const key = JSON.stringify([target.review, target.doc, target.page]), same = view?.key === key;
    if (!same) { items = new Map(); history = {undo: [], redo: []}; selection = new Set(); arrows = new Map(); boxless = new Set(); sheet = null; tool = 'select'; sticky = false; placing = null; tipFor = ''; hint(''); }
    if (wanted && wanted.key !== key) wanted = null;      // a markup asked for on some other sheet is no longer wanted
    view = {...target, key}; paper = sheetNode;
    // One layer holds every markup, from the bottom of the sheet's stack to the top, then what is being drawn and the selection.
    over = el('svg', {class: 'markup-layer markup-over', viewBox: '0 0 ' + target.w + ' ' + target.h, preserveAspectRatio: 'none', role: 'group', 'aria-label': 'Markups on this sheet', tabindex: '-1'});
    tabs = document.createElement('div'); tabs.className = 'markup-tabs';
    draftLayer = el('g', {class: 'markup-draft'}); pickLayer = el('g', {class: 'markup-pick'});
    over.append(draftLayer, pickLayer);
    over.classList.toggle('drawing', tool !== 'select'); over.dataset.tool = tool;
    const pins = paper.querySelector('.pins');
    paper.insertBefore(over, pins); paper.insertBefore(tabs, pins);
    over.addEventListener('pointerdown', onDown);
    over.addEventListener('pointermove', onMove);
    over.addEventListener('pointerup', onUp);
    over.addEventListener('pointercancel', () => {
      const heldTools = drag?.heldTools; drag = null;
      if (draft && draft.kind !== 'clicks') draft = null;
      redrawAll(); showDraft();
      if (heldTools) updateSelectionTools(true);
      settle();
    });
    paper.addEventListener('dblclick', onDouble);
    paper.addEventListener('pointerdown', onSheetDown);
    paper.addEventListener('pointermove', onSheetMove);
    paper.addEventListener('pointerup', onSheetUp);
    paper.addEventListener('pointercancel', onSheetUp);
    paper.addEventListener('pointerleave', () => { pointer = null; });
    paper.addEventListener('click', e => {
      if (touchTap) {
        const hit = touchTap; touchTap = null;
        if (Math.hypot(e.clientX - hit.x, e.clientY - hit.y) < 12 && items.has(hit.id) && tool === 'select') {
          justThis(hit.id, partAt({dataset: {part: hit.part}}, items.get(hit.id))); settle(); return;
        }
      }
      // A click on bare sheet clears the selection. Dragging the sheet to move around keeps it.
      const still = tap && Math.hypot(e.clientX - tap[0], e.clientY - tap[1]) < 5;
      tap = null;
      if (still && tool === 'select' && selection.size && !e.shiftKey && !e.ctrlKey && !e.metaKey && !host.pinning() && !pressedAgain(e)) setSelection([]);
    });
    paper.addEventListener('contextmenu', e => {
      if (host.pinning() || !visible || e.target.closest('.pin,.markup-editor')) return;
      e.preventDefault();
      const byMouse = rightDown; rightDown = false;
      if (byMouse || tool !== 'select') return;      // the press that led here was already answered
      // The menu key, or a long press on a touch screen.
      const group = e.target.closest?.('g.markup'), r = over.getBoundingClientRect(), keyed = !e.clientX && !e.clientY;
      const x = keyed ? r.left + Math.min(r.width, innerWidth - r.left) / 2 : e.clientX, y = keyed ? Math.max(r.top, 0) + 60 : e.clientY;
      openMenu({id: group?.dataset.id || [...selection][0] || '', part: e.target.dataset?.part || '', add: false, start: [clamp((x - r.left) / r.width), clamp((y - r.top) / r.height)]}, x, y);
    });
    paper.addEventListener('dragover', e => { if (visible && !host.pinning() && [...e.dataTransfer.types].includes('Files')) { e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; } });
    paper.addEventListener('drop', e => {
      if (!visible || host.pinning() || ![...e.dataTransfer.types].includes('Files')) return;
      e.preventDefault();
      const pictures = [...e.dataTransfer.files].filter(f => f.type.startsWith('image/')), p = at(e);
      if (!pictures.length) host.flash('Only pictures can be dropped on a sheet. Add other files in Workspace.');
      pictures.forEach((file, i) => dropPicture(file, file.name, [clamp(p[0] + i * 14 / view.w), clamp(p[1] + i * 14 / view.h)]));
    });
    applyVisible();
    if (same) redrawAll();
    load();
  }
  function detach() {
    ++loadSeq;                                       // a list still on its way belongs to the sheet being left
    closeEditor(true);
    closeMenu();
    clearTimeout(nudgeTimer); if (nudgeBase) flushNudge();
    drag = draft = press = band = pointer = tap = pressed = null;
    paper = over = tabs = draftLayer = pickLayer = null;
  }

  return {
    bar, measureBar, mount, detach, setTool, refresh: refreshBar, exportDialog, create,
    choose,commands:()=>[...TOOLS,...MEASURES].map(([id,name,key])=>({id,name:name.split(':')[0],key,measure:MEASURE_TYPES.includes(id)})),
    currentTool:()=>tool,deselect:()=>setSelection([]),
    // The general tools along the top of the screen work the markups of the open sheet through these.
    undo, redo,
    canUndo: () => !!view && !!history.undo.length && !saving,
    canRedo: () => !!view && !!history.redo.length && !saving,
    removeSelected: () => removeChosen(),
    canDelete: () => !!view && visible && selection.size > 0,
    pending: () => !!saving,
    shown: () => visible,
    show(on) { visible = !!on; pref('visible', visible ? '1' : '0'); if (!visible) setTool('select'); applyVisible(); },
    reset() {
      // The pages of the PDF changed: page numbers may name other pages now. The next mount starts the sheet afresh,
      // with its markups read again and no undo history that could act on the wrong page.
      if (view) view = {...view, key: ''};
      history = {undo: [], redo: []};
      host.toolsChanged?.();
    },
    rescale() {
      // Zoom changes only how wide a pointer target is, how big the handles are and where a comment tab has room. The drawings scale by themselves.
      if (!view || !over?.isConnected) return;
      const reach = Math.max((COARSE.matches ? 22 : 10) / scale(), 3);
      for (const hit of over.querySelectorAll('path.hit')) hit.setAttribute('stroke-width', Math.max(Number(hit.dataset.w) || 0, reach));
      for (const m of items.values()) if (m.comment) drawTab(m);
      drawSelection(drag?.now || undefined);
      if (draft || band) showDraft();
    },
    sync(next) { const changed = revision !== null && next !== revision; revision = next; if (changed && view && over?.isConnected) load(); },
    busy: () => !!(engaged() || saving || tool !== 'select' || menuOpen()),
    finishEditor: () => {if(!editor)return false;closeEditor(true);return true},
    unsaved: () => !!(editor && editor.value.trim()),
    selectedId: () => selection.size === 1 ? [...selection][0] : '',
    selectedIds: () => [...selection],
    select(id, doc, page) {
      // Show one markup as selected. One on another sheet, or not here yet, is chosen as soon as that sheet has loaded.
      if (!view) return;
      const key = JSON.stringify([view.review, doc ?? view.doc, page ?? view.page]), shown = view.key === key && !!over?.isConnected;
      if (shown && items.has(id)) { setTool('select'); setSelection([id]); groupOf(id)?.scrollIntoView({block: 'center', inline: 'center'}); return; }
      wanted = {id, key};
      if (shown) { setTool('select'); load(); }
    },
    refreshLinks() {
      // Comments changed: show which markups belong to the open one, and redraw the tabs in their current colours.
      if (!view || !over?.isConnected) return;
      const chosen = host.currentComment();
      for (const g of over.querySelectorAll(':scope > g.markup')) { const m = items.get(g.dataset.id); g.classList.toggle('linked', !!m?.comment && m.comment === chosen); }
      for (const m of items.values()) if (m.comment) drawTab(m);
    },
    active: () => tool !== 'select',
    boxing: () => boxing,
    // The tool in hand by its short name ('' for Select), for the phone's Tools button.
    toolName: () => tool === 'select' ? '' : ([...TOOLS, ...MEASURES].find(t => t[0] === tool)?.[1] || tool).split(/[:(]/)[0].trim(),
    // A second finger arrived: drop the stroke the first one began (a pinch follows).
    cancelStroke: () => { if (!over) return; drag = null; if (draft && draft.kind !== 'clicks') draft = null; band = null; press = null; redrawAll(); showDraft(); settle(); },
  };
}

/* The general tools of the open PDF, in the bar along the top of the screen: undo, redo, delete, showing or hiding
   the markups, saving and printing. They serve the whole document, wherever the tool modules are docked.

   Undo takes back the latest change of the open sheet's markups, and once those are all taken back, the latest change
   to the pages: a new order, a deletion or an insertion. A page change starts the sheet's markup history afresh, so
   the two never cross. */
import {showMenu} from './markup-menu.js';

const MAC = /Mac|iPhone|iPad/.test(navigator.platform || '');
const MOD = MAC ? '⌘' : 'Ctrl+';
const icon = body => '<svg viewBox="0 0 20 20" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' + body + '</svg>';
const ICONS = {
  undo: icon('<path d="M7 5L3.5 8.5 7 12"/><path d="M3.5 8.5h8a4.5 4.5 0 010 9H9"/>'),
  redo: icon('<path d="M13 5l3.5 3.5L13 12"/><path d="M16.5 8.5h-8a4.5 4.5 0 000 9H11"/>'),
  trash: icon('<path d="M4 6h12M8 6V4h4v2M6 6l.7 10.5h6.6L14 6"/>'),
  eye: icon('<path d="M2 10s3-5.5 8-5.5S18 10 18 10s-3 5.5-8 5.5S2 10 2 10z"/><circle cx="10" cy="10" r="2.3"/>'),
  save: icon('<path d="M4 3h9.5L17 6.5V17H4z"/><path d="M7 3v4h6V3M7 17v-5h7v5"/>'),
  print: icon('<path d="M6 7V3h8v4"/><rect x="3" y="7" width="14" height="7" rx="1.5"/><path d="M6 12h8v5H6z"/><path d="M14 9.5h.5"/>'),
  caret: '<svg viewBox="0 0 12 12" width="10" height="10" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 4.5L6 7.5 9 4.5"/></svg>',
};

export function docTools(host) {
  /* host: {markups, pages, saver, print(), current() (the PDF on screen or null), flash, modalOpen()}
     markups and pages are the sheet's markup tools and the Pages module, which keep the two histories. */
  const box = document.getElementById('general-tools');
  box.setAttribute('role', 'toolbar');
  box.setAttribute('aria-label', 'Document tools');
  box.innerHTML = '<button type="button" data-general="undo" aria-label="Undo">' + ICONS.undo + '</button>' +
    '<button type="button" data-general="redo" aria-label="Redo">' + ICONS.redo + '</button>' +
    '<button type="button" data-general="delete" title="Delete the selected markups (Delete)" aria-label="Delete the selected markups">' + ICONS.trash + '</button>' +
    '<button type="button" data-general="visible" title="Show or hide the markups" aria-label="Show markups" aria-pressed="true">' + ICONS.eye + '</button>' +
    '<span class="general-divider" aria-hidden="true"></span>' +
    '<span class="general-split"><button type="button" data-general="save" title="Save the PDF with its markups (' + MOD + 'S)">' + ICONS.save + '<span>Save</span></button>' +
    '<button type="button" data-general="save-menu" aria-haspopup="menu" aria-expanded="false" title="Save as, or download a copy" aria-label="More ways to save">' + ICONS.caret + '</button></span>' +
    '<button type="button" data-general="print" title="Print (' + MOD + 'P)">' + ICONS.print + '<span>Print</span></button>';
  const button = name => box.querySelector('[data-general="' + name + '"]');
  let stepping = false, saving = false;

  // A second, compact view over the same history. Keep the queue and its
  // disabled state here rather than reconstructing it in a responsive view.
  const quickHistory=document.createElement('div');
  quickHistory.className='quick-history';
  quickHistory.setAttribute('role','region');
  quickHistory.setAttribute('aria-label','Edit history');
  for(const key of ['undo','redo']){
    const b=document.createElement('button');
    b.type='button';b.dataset.step=key;b.innerHTML=ICONS[key];
    b.setAttribute('aria-label',key==='undo'?'Undo':'Redo');
    b.disabled=true;
    b.onclick=()=>step(key==='redo');
    quickHistory.append(b);
  }
  function refresh() {
    const where = host.current();
    box.hidden = !where;
    if (!where) { waiting.length = 0; return; }
    if (waiting.length && ready()) queueMicrotask(next);
    const m = host.markups, pages = host.pages.history(), busy = stepping || host.pages.busy() || m.pending();
    const undo = m.canUndo() ? 'the last markup change' : pages.undo ? pages.undo.text : '';
    const redo = m.canRedo() ? 'the markup change undone last' : pages.redo ? pages.redo.text : '';
    button('undo').disabled = !undo || busy;
    button('undo').title = (undo ? 'Undo ' + (m.canUndo() ? undo : '“' + undo + '”') : 'Nothing to undo') + ' (' + MOD + 'Z)';
    button('redo').disabled = !redo || busy;
    button('redo').title = (redo ? 'Redo ' + (m.canRedo() ? redo : '“' + redo + '”') : 'Nothing to redo') + ' (' + MOD + 'Y)';
    for(const b of quickHistory.children){
      const primary=button(b.dataset.step);
      const command=document.querySelector('#header-actions [data-studio="'+b.dataset.step+'"]');
      for(const control of [b,command]){
        if(!control)continue;
        if(control.disabled!==primary.disabled)control.disabled=primary.disabled;
        if(control.title!==primary.title)control.title=primary.title;
      }
    }
    button('delete').disabled = !m.canDelete();
    const shown = m.shown(), eye = button('visible');
    eye.setAttribute('aria-pressed', String(shown)); eye.classList.toggle('off', !shown);
    eye.setAttribute('aria-label', shown ? 'Hide the markups' : 'Show the markups');
    eye.title = shown ? 'Hide the markups' : 'The markups are hidden. Click to show them.';
    const visibility=document.querySelector('#header-actions [data-studio=toggle-marks] span');
    const caption=shown?'Hide markups':'Show markups';
    if(visibility&&visibility.textContent!==caption)visibility.textContent=caption;
    button('save').disabled = saving;
    button('save').querySelector('span').textContent = saving ? 'Saving…' : 'Save';
    button('save-menu').disabled = saving;
  }

  const waiting = [];          // undo and redo pressed while the one before is still being made: they follow in turn
  const ready = () => !stepping && !host.pages.busy() && !host.markups.pending();
  async function step(redo) {
    // One undo or redo: the sheet's markups first, then the pages.
    if (!host.current()) return;
    if (!ready()) { if (waiting.length < 20) waiting.push(!!redo); return; }
    const m = host.markups;
    stepping = true; refresh();
    try {
      if (redo ? m.canRedo() : m.canUndo()) await (redo ? m.redo() : m.undo());
      else {
        const entry = host.pages.history()[redo ? 'redo' : 'undo'];
        if (!entry) { waiting.length = 0; host.flash(redo ? 'Nothing to redo.' : 'Nothing to undo.'); return; }
        await host.pages.step(redo, entry.edit);
      }
    } finally { stepping = false; refresh(); }
  }
  function next() { if (waiting.length && ready()) step(waiting.shift()); }

  function saveMenu() {
    const b = button('save-menu'), r = b.getBoundingClientRect();
    b.setAttribute('aria-expanded', 'true');
    showMenu(r.left, r.bottom + 4, [
      {label: 'Save', keys: MOD + 'S', run: () => host.saver.save()},
      {label: 'Save as…', keys: MOD + 'Shift+S', run: () => host.saver.saveAs()},
      null,
      {label: 'Download a copy…', run: () => host.markups.exportDialog()},
    ], () => { b.setAttribute('aria-expanded', 'false'); }, 'Save');
  }

  box.addEventListener('click', e => {
    const b = e.target.closest('button[data-general]');
    if (!b || b.disabled) return;
    const act = b.dataset.general;
    if (act === 'undo') step(false);
    else if (act === 'redo') step(true);
    else if (act === 'delete') host.markups.removeSelected();
    else if (act === 'visible') { host.markups.show(!host.markups.shown()); refresh(); }
    else if (act === 'save') host.saver.save();
    else if (act === 'save-menu') saveMenu();
    else if (act === 'print') host.print();
  });
  // After a click on Undo the focus is on the button: the keys go on working there.
  box.addEventListener('keydown', e => {
    const k = e.key.toLowerCase();
    if ((e.ctrlKey || e.metaKey) && !e.altKey && (k === 'z' || k === 'y')) { e.preventDefault(); step(k === 'y' || e.shiftKey); }
  });
  // Save and print work wherever the focus is, as in any program. The browser's own Save page and Print page have no use here.
  window.addEventListener('keydown', e => {
    if (e.altKey || !(e.ctrlKey || e.metaKey)) return;
    const k = e.key.toLowerCase();
    if (k !== 's' && k !== 'p') return;
    e.preventDefault();
    if (host.modalOpen()) return;
    if (!host.current()) { host.flash(k === 's' ? 'Open a PDF to save it.' : 'Open a PDF to print it.'); return; }
    if (k === 'p') host.print();
    else if (e.shiftKey) host.saver.saveAs();
    else host.saver.save();
  }, true);

  return {
    quickHistory,
    refresh, step,
    busy(on) { saving = !!on; refresh(); },
  };
}

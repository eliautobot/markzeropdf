/* Saving the open PDF, with its markups, to a file on this computer: Save, Save As and Download a copy.

   A PDF opened from a file in this window keeps a handle to that file, so Save writes the markups back into it, as
   a PDF editor does. The browser asks the reviewer once whether MarkZeroPDF may change the file. A PDF that
   MarkZeroPDF was given by its place, as "Open with" in Windows does, is saved there by the service (pdf_save).
   Anything else is saved where the reviewer chooses, and later saves go there. */

const DB = 'markzeropdf-files', STORE = 'handles';
const PDF_TYPES = [{description: 'PDF document', accept: {'application/pdf': ['.pdf']}}];
let opened = null;

function database() {
  if (!('indexedDB' in window)) return Promise.resolve(null);
  opened ??= new Promise(resolve => {
    const request = indexedDB.open(DB, 1);
    request.onupgradeneeded = () => request.result.createObjectStore(STORE);
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => { opened = null; resolve(null); };
  });
  return opened;
}
async function stored(mode, run) {
  const db = await database();
  if (!db) return null;
  return new Promise(resolve => {
    try {
      const request = run(db.transaction(STORE, mode).objectStore(STORE));
      request.onsuccess = () => resolve(request.result ?? null);
      request.onerror = () => resolve(null);
    } catch { resolve(null); }
  });
}
const fileKey = (review, doc) => review + '/' + doc;
/** Keep the file a PDF was opened from or saved to, so that Save can write to it. */
export const rememberFile = (review, doc, handle) => handle ? stored('readwrite', s => s.put(handle, fileKey(review, doc))) : null;
export const recallFile = (review, doc) => stored('readonly', s => s.get(fileKey(review, doc)));
export const forgetFile = (review, doc) => stored('readwrite', s => s.delete(fileKey(review, doc)));
/** Whether this browser lets a page write files the reviewer chose. Chrome and Edge do. */
export const canChooseFiles = () => typeof window.showSaveFilePicker === 'function';

export async function digest(bytes) {
  const hash = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
  return [...hash].map(b => b.toString(16).padStart(2, '0')).join('');
}
/** The bytes of a PDF the service makes, such as the open PDF with its markups. */
export async function fetchPdf(url) {
  const response = await fetch(url);
  if (!response.ok) {
    let words = response.statusText;
    try { words = (await response.json()).error || words; } catch { /* not a JSON answer */ }
    throw new Error('The PDF could not be made. ' + words);
  }
  const bytes=new Uint8Array(await response.arrayBuffer());
  bytes.revision=response.headers.get('X-MarkZero-Revision');
  return bytes;
}
/** Write bytes into a file the reviewer chose. */
export async function writeFile(handle, bytes) {
  const out = await handle.createWritable();
  try { await out.write(bytes); await out.close(); }
  catch (e) { await out.abort?.().catch(() => {}); throw e; }
}
/** Ask where to save a new PDF. Returns null when the reviewer cancels. */
export async function chooseFile(suggestedName, id) {
  try { return await window.showSaveFilePicker({suggestedName, types: PDF_TYPES, id}); }
  catch (e) { if (e.name === 'AbortError') return null; throw e; }
}
/** Hand bytes to the browser's download folder, where a browser without a file chooser for pages saves them.
    In the Android app the app asks where (Android's Save screen, or the share sheet); it resolves with how that ended. */
export function download(bytes, name) {
  if (window.markzeroHost) return window.markzeroHost.save(new Blob([bytes], {type: 'application/pdf'}), name);
  const url = URL.createObjectURL(new Blob([bytes], {type: 'application/pdf'}));
  const link = Object.assign(document.createElement('a'), {href: url, download: name});
  document.body.append(link); link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}
/** Ask a question in the dialog. Resolves with the value of the button chosen, or null when it was closed. */
export function ask(host, title, lines, choices) {
  return new Promise(resolve => {
    const dialog = document.getElementById('modal');
    host.modal(title, lines.map(line => '<p>' + host.esc(line) + '</p>').join('') + '<div class="actions ask-actions">' +
      choices.map(([value, label, primary]) => '<button type="button" data-choice="' + host.esc(value) + '"' + (primary ? ' class="primary"' : '') + '>' + host.esc(label) + '</button>').join('') + '</div>');
    const closed = () => { dialog.removeEventListener('close', closed); resolve(null); };
    dialog.addEventListener('close', closed);
    for (const button of dialog.querySelectorAll('[data-choice]')) button.onclick = () => {
      dialog.removeEventListener('close', closed); host.closeModal(); resolve(button.dataset.choice);
    };
    dialog.querySelector('[data-choice].primary')?.focus();
  });
}

export function pdfSaver(host) {
  /* host: {api, flash, modal, closeModal, esc, current() -> {review, doc, name, label, path} or null, saved(result, asNew), busy(on)}
     current() names the PDF on screen. saved() is told what was saved, so the screen can show a new name. */
  let working = false;
  const url = where => '/markup-pdf/' + encodeURIComponent(where.review) + '/' + encodeURIComponent(where.doc);
  const changedWords = name => [name + ' was changed by another program after MarkZeroPDF opened or saved it.', 'Saving now replaces those changes.'];

  async function run(task) {
    const where = host.current();
    if (!where || working) return;
    working = true; host.busy(true);
    try {
      if(where.signed){
        const choice=await ask(host,'Signed original',[
          'This PDF contains a signature. Its validity has not been verified.',
          'The signed original will not be overwritten here. An edited review copy is not a certified document.'
        ],[['copy','Save review copy',true],['','Cancel']]);
        if(choice!=='copy')return;
        return await saveAs({...where,name:where.name.replace(/\.pdf$/i,'')+' - review.pdf'});
      }
      await task(where);
    }
    catch (e) { if (e.name !== 'AbortError') host.flash(e.message); }
    finally { working = false; host.busy(false); }
  }

  async function intoHandle(where, handle, asNew) {
    // Write the PDF with its markups into a file the reviewer chose, and tell the service which bytes went there.
    if(where.signed){
      const chosen=await handle.getFile();
      if(chosen.size)throw Error('Choose a new, empty file for the review copy. The existing file was not changed.');
    }
    const bytes = await fetchPdf(url(where));
    await writeFile(handle, bytes);
    if (asNew) await rememberFile(where.review, where.doc, handle);
    const result = await host.api('pdf_saved', {review: where.review, id: where.doc, sha256: await digest(bytes), expected:bytes.revision||undefined, name: handle.name, ...(asNew ? {save_as: true} : {})});
    host.flash((asNew ? 'Saved as ' : 'Saved ') + handle.name);
    await host.saved(result, asNew);
  }

  async function saveAs(where) {
    if (!canChooseFiles()) {
      // No file chooser for pages in this browser: the copy goes to the download folder.
      const bytes = await fetchPdf(url(where));
      const outcome = await download(bytes, where.name);
      if (outcome && outcome !== 'saved') {
        // The Android app: shared, opened elsewhere, or not saved at all. Only a saved file counts as saved.
        host.flash(outcome === 'cancelled' ? where.name + ' was not saved.' : outcome === 'failed' ? where.name + ' could not be saved.' : where.name + ' was handed to another app.');
        return;
      }
      if(outcome==='saved'){
        const receipt=await host.api('pdf_saved',{review:where.review,id:where.doc,sha256:await digest(bytes),name:where.name,expected:bytes.revision||undefined});
        await host.saved(receipt,false);host.flash('Saved '+where.name);
      }else host.flash('Download requested · Check your browser’s downloads.');
      return;
    }
    const handle = await chooseFile(where.name, 'markzeropdf-save');
    if (handle) await intoHandle(where, handle, true);
  }

  async function save(where) {
    const handle = await recallFile(where.review, where.doc);
    if (handle && canChooseFiles()) {
      // A browser that does not ask about file permissions lets the page write the files it was given.
      let allowed = handle.queryPermission ? await handle.queryPermission({mode: 'readwrite'}).catch(() => 'denied') : 'granted';
      if (allowed !== 'granted' && handle.requestPermission) allowed = await handle.requestPermission({mode: 'readwrite'}).catch(() => 'denied');
      if (allowed === 'granted') {
        // A file another program changed since it was opened or saved here is not replaced without asking.
        const file = await handle.getFile().catch(() => null);
        if (file) {
          const [source, now] = await Promise.all([host.api('source_get', {review: where.review, id: where.doc}), file.arrayBuffer().then(digest)]);
          if (now !== source.sha256 && !(source.known || []).includes(now)) {
            const choice = await ask(host, 'Save', changedWords(handle.name), [['replace', 'Replace it'], ['as', 'Save as…', true], ['', 'Cancel']]);
            if (choice === 'as') return saveAs(where);
            if (choice !== 'replace') return;
          }
        }
        return intoHandle(where, handle, false);
      }
      host.flash('MarkZeroPDF was not allowed to change ' + handle.name + '. Choose where to save the PDF.');
      return saveAs(where);
    }
    if (where.path) {
      // MarkZeroPDF was given this file by its place, so the service saves it there.
      let result;
      try { result = await host.api('pdf_save', {review: where.review, id: where.doc}); }
      catch (e) {
        if (e.status !== 409) throw e;
        const changed = /changed by another program/.test(e.message);
        const choice = await ask(host, 'Save', changed ? changedWords(where.name) : [e.message], changed ? [['replace', 'Replace it'], ['as', 'Save as…', true], ['', 'Cancel']] : [['as', 'Save as…', true], ['', 'Cancel']]);
        if (choice === 'as') return saveAs(where);
        if (choice !== 'replace') return;
        result = await host.api('pdf_save', {review: where.review, id: where.doc, replace: true});
      }
      host.flash('Saved ' + result.name);
      return host.saved(result, false);
    }
    return saveAs(where);
  }

  return {
    save: () => run(save),
    saveAs: () => run(saveAs),
    working: () => working,
  };
}

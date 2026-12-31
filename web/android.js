/* The Android app's side of the page. Does nothing in a browser: it starts only when the app's WebView provides
   window.MarkZeroAndroid (android/app/src/main/java/com/markzeropdf/app/Bridge.java).

   A WebView has no download folder and no tabs, so:
   - files the page makes (Save PDF, the Excel register, measurements as CSV, extracted pages) and download links of the
     service go to the app, which offers Android's "Save to" screen, the share sheet or another app;
   - Back closes the dialog or the drawer on top before it leaves the screen (window.markzeroBack, called by the app).
   window.markzeroHost.save(blob, name, purpose) resolves with how it ended: saved, shared, opened, cancelled or failed. */
const bridge = window.MarkZeroAndroid;

if (bridge) {
  const waiting = new Map();
  const CHUNK = 3 * 512 * 1024;           // a multiple of 3, so each piece is whole base64
  addEventListener('markzero-android-file', e => {
    const done = waiting.get(e.detail?.id);
    if (done) { waiting.delete(e.detail.id); done(e.detail.outcome); }
  });
  const base64 = blob => new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).slice(String(reader.result).indexOf(',') + 1));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });

  async function save(blob, name, purpose = 'ask') {
    const id = bridge.fileStart(String(name || 'MarkZeroPDF'), blob.type || '');
    if (!id) throw new Error('The file could not be prepared.');
    try {
      for (let at = 0; at < blob.size; at += CHUNK) {
        if (!bridge.fileChunk(id, await base64(blob.slice(at, at + CHUNK)))) throw new Error('The file could not be prepared.');
      }
    } catch (e) { bridge.fileCancel(id); throw e; }
    const outcome = new Promise(resolve => waiting.set(id, resolve));
    bridge.fileEnd(id, purpose);
    return outcome;
  }
  window.markzeroHost = {platform: 'android', save, info: () => { try { return JSON.parse(bridge.info()); } catch { return {}; } }};
  document.documentElement.classList.add('android-app');

  // Newer Android WebViews (seen on 158) offer the browser's file pickers, showSaveFilePicker and the like, but in an
  // app they do not work: Save as waits for a window that never opens, and a second save into a picked file fails.
  // In the app every file goes through the app instead: the file input opens Android's picker, and saving goes
  // through markzeroHost.save, as on WebViews without them.
  for (const name of ['showOpenFilePicker', 'showSaveFilePicker', 'showDirectoryPicker']) {
    try { Object.defineProperty(window, name, {value: undefined, configurable: true, writable: true}); } catch {}
  }

  // Downloads: a link with a download name, a Blob, or a file of the service.
  const DOWNLOADS = /^\/(export|markup-pdf|pages-pdf|program-copy|delivery|takeoff)(\/|$)/;
  function taken(a) {
    if (!(a instanceof HTMLAnchorElement) || !a.href) return false;
    const url = new URL(a.href, location.href);
    if (url.protocol === 'blob:') {
      fetch(a.href).then(r => r.blob()).then(b => save(b, a.download || 'MarkZeroPDF')).catch(e => console.warn('save failed', e));
      return true;
    }
    if (url.origin !== location.origin) return false;
    if (a.hasAttribute('download') || DOWNLOADS.test(url.pathname) || url.search === '?download') {
      bridge.download(url.href, a.getAttribute('download') || '', 'ask');
      return true;
    }
    return false;
  }
  // A link clicked by a person, and one the page clicks itself (which is often never put into the document).
  document.addEventListener('click', e => {
    const a = e.target.closest?.('a');
    if (a && !e.defaultPrevented && taken(a)) { e.preventDefault(); e.stopPropagation(); }
  }, true);
  const click = HTMLAnchorElement.prototype.click;
  HTMLAnchorElement.prototype.click = function () {
    if (!this.isConnected && taken(this)) return;
    return click.call(this);
  };

  // Back: the dialog on top, then an open drawer or menu, then nothing (the app goes back or leaves).
  window.markzeroBack = () => {
    const menu = document.querySelector('.markup-menu:not([hidden]), [role=menu]:not([hidden])');
    if (menu && menu.offsetParent) { menu.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true})); menu.hidden = true; return true; }
    const dialogs = [...document.querySelectorAll('dialog[open]')];
    if (dialogs.length) { dialogs[dialogs.length - 1].close(); return true; }
    if (['menu-open', 'tools-open', 'header-open'].some(c => document.body.classList.contains(c))) {
      document.dispatchEvent(new CustomEvent('markzero-drawer-closed')); return true;
    }
    const panel = document.getElementById('assistant-panel');
    if (panel && !panel.hidden) { document.getElementById('assistant-close')?.click(); return true; }
    return !document.dispatchEvent(new Event('markzero-back', {cancelable: true}));
  };
}

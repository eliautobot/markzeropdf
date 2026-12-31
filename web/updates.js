/* New versions (updates.py): a notice when one is out, Update now, and Workspace > Updates.

   After the dashboard has loaded, and every 12 hours while it stays open, it asks the service (update_status), which asks
   GitHub at most twice a day. A newer version shows a small notice: "MarkZeroPDF x.y.z is available" with Update now
   (the Windows app installed with Setup, or a copy run from source) or What's new (the portable zip, a Git checkout).
   Hiding the notice hides that version for a day in this browser. Update now downloads the file, checks it, installs it
   and waits for the new version to answer, then reloads. After an update, this browser says once "Updated to x.y.z". */
const DISMISS = 'markzeropdf.update.dismissed', SEEN = 'markzeropdf.seen-version';
const DAY = 864e5, POLL = 12 * 3600e3;

const read = key => { try { return localStorage.getItem(key); } catch { return null; } };
const write = (key, value) => { try { localStorage.setItem(key, value); } catch { /* private mode */ } };
const parse = v => /^(\d+)\.(\d+)\.(\d+)$/.exec(String(v || '').trim())?.slice(1).map(Number);
export function newer(a, b) {
  const x = parse(a), y = parse(b);
  if (!x || !y) return false;
  for (let i = 0; i < 3; i++) if (x[i] !== y[i]) return x[i] > y[i];
  return false;
}
const megabytes = n => (n / 1048576).toFixed(n < 10485760 ? 1 : 0) + ' MB';
const sleep = ms => new Promise(r => setTimeout(r, ms));

export function updatesUI({api, esc, modal, flash}) {
  let last = null, banner = null, box = null, busy = false, updatedTo = '';

  function safeUrl(url) { return /^https:\/\/github\.com\//.test(String(url || '')) ? url : ''; }
  function dismissed(version) {
    try { const d = JSON.parse(read(DISMISS) || 'null'); return !!(d && d.version === version && Date.now() - d.at < DAY); } catch { return false; }
  }

  async function check(refresh) {
    try { last = await api('update_status', refresh ? {refresh: true} : {}); }
    catch (e) { last = {error: e.message, failed: true}; }
    render();
    return last;
  }

  // ---- the notice ---------------------------------------------------------------------------------------------------
  function render() { renderBanner(); renderSettings(); }
  // A release notice belongs to the library, not over a document. When
  // reading, expose the very same actions beside Workspace settings.
  function placeNotice() {
    if (!banner) return;
    const library = document.querySelector('body.home-open #portfolio .project-detail');
    const panel = document.getElementById('header-actions');
    const menu = document.querySelector('header .header-menu');
    const slot = library || panel;
    if (slot && banner.parentNode !== slot) {
      if (library) library.prepend(banner);
      else panel.insertBefore(banner, panel.querySelector(':scope > #setup'));
    }
    if (menu) {
      const unread = !library && !banner.hidden;
      menu.classList.toggle('release-notice', unread);
      if (unread) menu.setAttribute('aria-describedby', 'release-message');
      else if (menu.getAttribute('aria-describedby') === 'release-message') menu.removeAttribute('aria-describedby');
    }
  }
  function renderBanner() {
    const offer = last && last.enabled && last.newer && !dismissed(last.latest) && last.job?.state !== 'restarting';
    // A newer version waiting matters more than the news of the last update, which then is not shown.
    const show = offer || (updatedTo && !last?.newer && !dismissed('updated-' + updatedTo));
    if (!show) { if (banner) banner.hidden = true; placeNotice(); return; }
    if (!banner) {
      banner = document.createElement('div');
      banner.id = 'update-banner'; banner.className = 'update-banner'; banner.setAttribute('role', 'status');
    }
    if (offer) {
      banner.innerHTML = '<span class="update-dot" aria-hidden="true"></span><span>MarkZeroPDF <b>' + esc(last.latest) + '</b> is available.</span>' +
        '<button type="button" class="update-go" data-update-open>' + (last.canUpdate ? 'Update now' : 'See what’s new') + '</button>' +
        '<button type="button" class="update-hide" data-update-hide aria-label="Hide for a day" title="Hide for a day">×</button>';
      banner.querySelector('[data-update-open]').onclick = open;
      banner.querySelector('[data-update-hide]').onclick = () => { write(DISMISS, JSON.stringify({version: last.latest, at: Date.now()})); renderBanner(); };
    } else {
      const url = safeUrl(last?.releases) ? last.releases + '/tag/v' + encodeURIComponent(updatedTo) : '';
      banner.innerHTML = '<span class="update-dot done" aria-hidden="true"></span><span>Updated to MarkZeroPDF <b>' + esc(updatedTo) + '</b>.</span>' +
        (url ? '<a class="update-go" target="_blank" rel="noopener" href="' + esc(url) + '">What’s new</a>' : '') +
        '<button type="button" class="update-hide" data-update-hide aria-label="Close" title="Close">×</button>';
      banner.querySelector('[data-update-hide]').onclick = () => { write(DISMISS, JSON.stringify({version: 'updated-' + updatedTo, at: Date.now()})); renderBanner(); };
    }
    banner.querySelector('span:not(.update-dot)').id = 'release-message';
    banner.hidden = false;
    placeNotice();
  }

  // ---- release notes, written as Markdown on GitHub: headings, bullets and paragraphs are enough here ------------------
  function notes(text) {
    const inline = s => esc(s).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/`([^`]+)`/g, '<code>$1</code>');
    let html = '', list = false;
    for (const raw of String(text || '').split(/\r?\n/)) {
      const line = raw.trim();
      const item = /^[-*]\s+(.*)$/.exec(line), head = /^#{1,6}\s+(.*)$/.exec(line);
      if (!item && list) { html += '</ul>'; list = false; }
      if (item) { if (!list) { html += '<ul>'; list = true; } html += '<li>' + inline(item[1]) + '</li>'; }
      else if (head) html += '<h4>' + inline(head[1]) + '</h4>';
      else if (line) html += '<p>' + inline(line) + '</p>';
    }
    return (html + (list ? '</ul>' : '')) || '<p class="muted">This release has no notes.</p>';
  }

  // ---- the update dialog -------------------------------------------------------------------------------------------
  function open() {
    const d = last;
    if (!d || !d.newer) return;
    const url = safeUrl(d.url) || safeUrl(d.releases);
    modal('MarkZeroPDF ' + d.latest,
      '<p class="muted">You have version ' + esc(d.current) + '. ' + (d.file ? 'The update is ' + megabytes(d.file.size) + '. ' : '') +
      'Your projects, documents and settings stay as they are.</p>' +
      '<div class="update-notes">' + notes(d.notes) + '</div>' +
      (d.canUpdate ? '' : '<p class="update-manual">' + esc(d.manual || '') + '</p>') +
      (d.canUpdate && d.kind === 'android' ? '<p class="update-manual">' + (d.installAllowed === false
        ? 'Android asks once whether MarkZeroPDF may install its updates: turn on <b>Allow from this source</b>, then come back. '
        : '') + 'Android then asks you to confirm the update. When it is installed, tap <b>Open</b> to start the new version.</p>' : '') +
      '<div class="update-progress" hidden><div class="update-bar"><span></span></div><p class="update-step" role="status"></p></div>' +
      '<p class="err" id="update-error" role="alert"></p>' +
      '<div class="actions">' + (d.canUpdate ? '<button class="primary" id="update-start">Download and install</button>' : '') +
      (url ? '<a class="button' + (d.canUpdate ? '' : ' primary') + '" target="_blank" rel="noopener" href="' + esc(url) + '">Release page</a>' : '') +
      '<button id="update-later">Later</button></div>');
    document.getElementById('update-later').onclick = () => document.getElementById('modal').close();
    const go = document.getElementById('update-start');
    if (go) go.onclick = () => run(go);
    if (['downloading', 'verifying', 'ready', 'installing'].includes(d.job?.state) && !d.job?.returned) run(go);
  }

  async function run(button) {
    if (busy) return;
    busy = true;
    const dialog = document.getElementById('mb'), progress = dialog.querySelector('.update-progress'), bar = dialog.querySelector('.update-bar span');
    const step = dialog.querySelector('.update-step'), error = dialog.querySelector('#update-error');
    const say = text => { step.textContent = text; };
    if (button) button.disabled = true;
    progress.hidden = false; error.textContent = '';
    try {
      let job = last?.job?.state && last.job.state !== 'idle' && last.job.state !== 'error' ? last.job : await api('update_download');
      if (job.state === 'ready' && job.returned) job = await api('update_install');
      for (;;) {
        if (job.state === 'downloading') {
          const share = job.total ? job.received / job.total : 0;
          bar.style.width = Math.round(share * 100) + '%';
          say('Downloading… ' + megabytes(job.received || 0) + ' of ' + megabytes(job.total || 0));
        } else if (job.state === 'verifying') { bar.style.width = '100%'; say('Checking the download…'); }
        else if (job.state === 'ready' && job.returned) {
          // The Android app: Android's installer was closed without updating. The download is kept for the next try.
          bar.style.width = '100%'; say(''); error.textContent = job.note || 'The update was not installed.';
          if (button) { button.disabled = false; button.textContent = 'Install'; }
          return;
        }
        else if (job.state === 'ready') { bar.style.width = '100%'; say('Installing…'); job = await api('update_install'); continue; }
        else if (job.state === 'restarting' && job.kind === 'android') {
          say('Android is showing the update. Tap Update there (if Google Play Protect asks, choose Scan app); when it is installed, tap Open to start version ' + job.version + '.');
          await sleep(1500);
          job = (await api('update_status')).job;
          continue;
        }
        else if (job.state === 'restarting') {
          say(job.kind === 'setup' ? 'Installing version ' + job.version + '. MarkZeroPDF closes and opens again by itself in a few seconds.'
                                   : 'Version ' + job.version + ' is in place. Restarting MarkZeroPDF…');
          await waitFor(job.version, say);
          return;
        } else if (job.state === 'restart_needed') { say(''); error.textContent = job.error; return; }
        else if (job.state === 'error') throw new Error(job.error || 'The update did not finish.');
        await sleep(600);
        job = (await api('update_status')).job;
      }
    } catch (e) {
      error.textContent = e.message + ' You can also download the new version from the release page.';
      if (button) button.disabled = false;
    } finally { busy = false; }
  }

  async function waitFor(version, say) {
    const until = Date.now() + 240000;
    while (Date.now() < until) {
      await sleep(1500);
      try {
        const health = await (await fetch('/health', {cache: 'no-store'})).json();
        if (health.version === version) { say('Done. Opening version ' + version + '…'); await sleep(600); location.reload(); return; }
      } catch { /* the service is restarting */ }
    }
    say('Version ' + version + ' should be running now. Reload this page, or start MarkZeroPDF again.');
  }

  // ---- Workspace > Updates -------------------------------------------------------------------------------------------
  function settings(container) { box = container; renderSettings(); }
  function statusText(d) {
    if (!d || d.failed) return 'Could not reach MarkZeroPDF’s service.';
    if (!d.enabled) return d.disabledBy === 'env' ? 'Checking for new versions is turned off on this computer (MARKZERO_UPDATE_CHECK).' : 'Checking for new versions is off.';
    if (d.error) return 'Could not check: ' + d.error + '.';
    if (d.newer) return 'Version ' + d.latest + ' is available.';
    return d.checked ? 'You have the latest version.' : 'Not checked yet.';
  }
  function renderSettings() {
    if (!box || !box.isConnected) return;
    const d = last || {};
    box.innerHTML = '<h3>Updates</h3><p>MarkZeroPDF <b>' + esc(d.current || '') + '</b> · <span id="update-status" role="status">' + esc(statusText(last)) + '</span></p>' +
      '<label class="update-switch"><input type="checkbox" id="update-check"' + (d.enabled !== false || d.disabledBy !== 'setting' ? ' checked' : '') +
      (d.disabledBy === 'env' ? ' disabled' : '') + '> Tell me when a new version is out</label>' +
      '<div class="actions"><button id="update-recheck"' + (d.enabled === false ? ' disabled' : '') + '>Check now</button>' +
      (d.newer ? '<button class="primary" id="update-show">' + (d.canUpdate ? 'Update to ' : 'About ') + esc(d.latest) + '</button>' : '') +
      (safeUrl(d.releases) ? '<a href="' + esc(d.releases) + '" target="_blank" rel="noopener">All releases</a>' : '') + '</div>';
    box.querySelector('#update-check').onchange = async e => {
      try { last = await api('update_settings', {check: e.target.checked}); } catch (err) { flash(err.message); }
      if (e.target.checked) await check(false); else render();
    };
    box.querySelector('#update-recheck').onclick = async e => { e.target.disabled = true; e.target.textContent = 'Checking…'; await check(true); };
    const show = box.querySelector('#update-show');
    if (show) show.onclick = open;
  }

  function start() {
    const first = async () => {
      await check(false);
      const current = last?.current, seen = read(SEEN);
      if (current) {
        if (seen && newer(current, seen)) { updatedTo = current; renderBanner(); }
        write(SEEN, current);
      }
    };
    if ('requestIdleCallback' in window) requestIdleCallback(first, {timeout: 4000}); else setTimeout(first, 1500);
    setInterval(() => check(false), POLL);
  }

  return {start, settings, open, check, placeNotice};
}

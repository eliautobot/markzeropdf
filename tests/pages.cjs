// The general tools along the top and the Pages module: go to pages, drag them into a new order, undo and redo,
// copy, paste and insert pages, delete and extract them, save the PDF and save it as a new file.
// Files are written into the browser's private storage, never to this computer's folders, and the clipboard is
// handed over in synthetic events, so the test never touches what the person at this computer has copied.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {spawn, execFileSync} = require('node:child_process');
const {once} = require('node:events');
const {createInterface} = require('node:readline');
const {chromium} = require('playwright-core');

const python = process.env.PYTHON || 'python';
const pageCount = bytes => (bytes.toString('latin1').match(/\/Type\s*\/Page(?![s\w])/g) || []).length;

(async () => {
  const errors = [];
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'markzeropdf-pages-'));
  execFileSync(python, ['-B', '-c', `
import sys, pymupdf as fitz
for name, pages, label in (("Bridge plans.pdf", 5, "SHEET"), ("Details.pdf", 2, "DETAIL")):
    with fitz.open() as pdf:
        for n in range(1, pages + 1):
            page = pdf.new_page(width=792, height=612)
            page.insert_text((72, 90), f"{label} {n}", fontsize=28)
            page.draw_rect(fitz.Rect(100, 200, 500, 400), width=1)
        pdf.save(sys.argv[1] + "/" + name)
`, folder], {windowsHide: true});
  const bytes = name => fs.readFileSync(path.join(folder, name));

  const service = spawn(python, ['-B', path.join(__dirname, 'provider_fixture.py')], {stdio: ['pipe', 'pipe', 'inherit'], windowsHide: true});
  const stopped = once(service, 'exit');
  let browser;
  try {
    const [base] = await Promise.race([once(createInterface({input: service.stdout}), 'line'), stopped.then(() => { throw Error('Service exited before start'); })]);
    const api = async (op, params = {}, expected = 200) => {
      const response = await fetch(base + '/api/' + op, {method: 'POST', headers: {'Content-Type': 'application/json', 'Origin': base, 'X-Client': 'dashboard', 'X-Actor': 'Browser%20test'}, body: JSON.stringify(params)});
      const result = await response.json();
      assert.equal(response.status, expected, op + ' ' + JSON.stringify(result).slice(0, 300));
      return result;
    };
    let ui;
    const until = async (check, what) => {
      for (let i = 0; i < 150; i++) { if (await check()) return; await new Promise(done => setTimeout(done, 100)); }
      // What the screen showed, to tell why it did not come.
      const seen = await ui?.evaluate(() => ({focus: document.activeElement?.className || document.activeElement?.tagName, toast: document.getElementById('toast')?.innerText,
        undo: document.querySelector('[data-general=undo]')?.title, redo: document.querySelector('[data-general=redo]')?.title, dialog: document.querySelector('#modal[open]')?.innerText})).catch(() => null);
      assert.fail('Timed out waiting for ' + what + (seen ? '\n' + JSON.stringify(seen, null, 1) : ''));
    };
    const opened = await api('pdf_open', {name: 'Bridge plans.pdf', content: bytes('Bridge plans.pdf').toString('base64')});
    const review = opened.review, doc = opened.source;
    const drawn = await api('markup_create', {review, markup: {doc, page: 2, type: 'cloud', rect: [.2, .3, .5, .6]}});
    await api('comment_create', {review, comment: {text: 'Check the ramp', doc, page: 3, x: .5, y: .5}});
    const pagesNow = async () => (await api('pages_list', {review, id: doc})).pages.map(p => [p.page, p.markups, p.pins]);

    browser = await chromium.launch({channel: process.env.BROWSER_CHANNEL || (process.platform === 'win32' ? 'msedge' : undefined), headless: true});
    const context = await browser.newContext({viewport: {width: 1500, height: 950}});
    // Save and Extract write into the browser's private file storage, which stands in for the folders a person picks.
    await context.addInitScript(() => {
      localStorage.setItem('review.live.follow', 'off');
      window.chosenNames = [];
      window.showSaveFilePicker = async ({suggestedName}) => { window.chosenNames.push(suggestedName); return (await navigator.storage.getDirectory()).getFileHandle(window.saveAs || suggestedName, {create: true}); };
      window.showDirectoryPicker = async () => (await navigator.storage.getDirectory()).getDirectoryHandle('Extracted', {create: true});
    });
    ui = await context.newPage();
    ui.on('pageerror', err => errors.push(err.message));
    const stored = name => ui.evaluate(async name => {
      const at = name.split('/'), file = at.pop();
      let dir = await navigator.storage.getDirectory();
      for (const part of at) dir = await dir.getDirectoryHandle(part);
      return [...new Uint8Array(await (await (await dir.getFileHandle(file)).getFile()).arrayBuffer())];
    }, name).then(list => Buffer.from(list));
    const listed = folderName => ui.evaluate(async name => { const out = []; for await (const key of (await (await navigator.storage.getDirectory()).getDirectoryHandle(name)).keys()) out.push(key); return out.sort(); }, folderName);

    // --- The general tools are along the top, and the markup bar holds the drawing tools only ------------------------
    await ui.goto(base + '/?pdf=' + encodeURIComponent(review));
    await ui.locator('#paper canvas').first().waitFor();
    const top = ui.locator('#general-tools');
    assert.ok(await top.isVisible(), 'the general tools show with a PDF open');
    assert.deepEqual(await top.locator('button').evaluateAll(list => list.map(b => b.dataset.general)), ['undo', 'redo', 'delete', 'visible', 'save', 'save-menu', 'print']);
    assert.equal(await ui.locator('.markup-bar [data-act=undo], .markup-bar [data-act=redo], .markup-bar [data-act=delete], .markup-bar [data-act=visible], .markup-bar [data-act=export], .markup-bar [data-act=measure]').count(), 0,
      'undo, redo, delete, show, download and the measuring switch left the markup bar');
    assert.equal(await ui.locator('.markup-bar .markup-count').count(), 1, 'the markup bar still counts the markups');
    assert.equal(await top.locator('[data-general=undo]').isDisabled(), true, 'nothing to undo yet');

    // --- The Pages module shows every page, the current one marked, with what is recorded on each --------------------
    const thumbs = ui.locator('#review-sidebar .module[data-module=pages] .page-thumb');
    await until(async () => await thumbs.count() === 5, 'five thumbnails');
    assert.equal(await ui.locator('#review-sidebar .module[data-module=pages]').getAttribute('class'), 'module', 'the Pages module is open in the left dock');
    await until(async () => await thumbs.nth(0).locator('canvas').count() === 1, 'the first thumbnail drawn');
    assert.equal(await thumbs.nth(0).getAttribute('aria-current'), 'page');
    await until(async () => await thumbs.nth(1).locator('[data-badge=markups]').count() === 1 && await thumbs.nth(2).locator('[data-badge=pins]').count() === 1, 'the badges');
    // The badges sit beside the page number, not over the list.
    const pinBadge = await thumbs.nth(2).locator('[data-badge=pins]').boundingBox();
    assert.ok(pinBadge.width < 40 && pinBadge.height < 24, 'a badge is small: ' + JSON.stringify(pinBadge));
    assert.equal(await thumbs.nth(1).getAttribute('aria-label'), 'Page 2, 1 markup');
    await thumbs.nth(3).click();
    await until(async () => await ui.locator('#pagepick').inputValue() === '4', 'page 4 on the sheet');
    assert.equal(await thumbs.nth(3).getAttribute('aria-current'), 'page');

    // --- Dragging page 2 to the front moves it, with its markup; Undo and Redo take it back and forth ---------------
    await thumbs.nth(1).dragTo(thumbs.nth(0), {targetPosition: {x: 6, y: 20}});
    await until(async () => JSON.stringify(await pagesNow()) === JSON.stringify([[1, 1, 0], [2, 0, 0], [3, 0, 1], [4, 0, 0], [5, 0, 0]]), 'page 2 moved to the front');
    await until(async () => (await top.locator('[data-general=undo]').getAttribute('title')).includes('Moved page 2 to page 1'), 'Undo to name the move');
    assert.equal(await ui.locator('#pagepick').inputValue(), '4', 'the sheet on screen stays the same sheet');
    await top.locator('[data-general=undo]').click();
    await until(async () => JSON.stringify(await pagesNow()) === JSON.stringify([[1, 0, 0], [2, 1, 0], [3, 0, 1], [4, 0, 0], [5, 0, 0]]), 'the move undone');
    assert.equal((await api('markup_get', {review, id: drawn.id})).page, 2, 'the same markup is back on page 2');
    await ui.locator('.pages-grid').focus();
    await ui.keyboard.press('Control+Y');
    await until(async () => (await pagesNow())[0][1] === 1, 'the move made again with Ctrl+Y');
    await ui.keyboard.press('Control+Z');
    await until(async () => (await pagesNow())[1][1] === 1, 'undone again with Ctrl+Z');

    // --- Delete asks first, says what goes with the page, and Undo brings it all back ------------------------------
    await thumbs.nth(1).click({button: 'right'});
    await ui.locator('.markup-menu').getByRole('menuitem', {name: 'Delete page'}).click();
    await ui.locator('#modal[open]').waitFor();
    assert.equal(await ui.locator('#mt').innerText(), 'Delete page 2 of Bridge plans.pdf?');
    assert.match(await ui.locator('#mb').innerText(), /1 markup or measurement on it will be deleted with it\./);
    await ui.locator('#mb [data-choice=delete]').click();
    await until(async () => (await pagesNow()).length === 4, 'page 2 deleted');
    assert.deepEqual(await pagesNow(), [[1, 0, 0], [2, 0, 1], [3, 0, 0], [4, 0, 0]]);
    await until(async () => await thumbs.count() === 4, 'four thumbnails');
    await top.locator('[data-general=undo]').click();
    await until(async () => (await pagesNow()).length === 5 && (await pagesNow())[1][1] === 1, 'the deletion undone');

    // --- Pages are copied and pasted, with their markups, and a copied PDF file pastes its pages in ---------------
    await thumbs.nth(1).click({button: 'right'});
    await ui.locator('.markup-menu').getByRole('menuitem', {name: 'Copy page'}).click();
    await thumbs.nth(4).click({button: 'right'});
    await ui.locator('.markup-menu').getByRole('menuitem', {name: 'Paste after'}).click();
    await until(async () => (await pagesNow()).length === 6, 'the copied page pasted at the end');
    assert.equal((await pagesNow())[5][1], 1, 'the copy carries its own copy of the markup');
    await until(async () => await thumbs.count() === 6, 'six thumbnails');
    assert.equal(await thumbs.nth(5).getAttribute('aria-selected'), 'true', 'what was pasted is selected');
    await ui.evaluate(([b64]) => {
      const data = new DataTransfer(), raw = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
      data.items.add(new File([raw], 'Details.pdf', {type: 'application/pdf'}));
      document.querySelector('.pages-grid').dispatchEvent(new ClipboardEvent('paste', {clipboardData: data, bubbles: true, cancelable: true}));
    }, [bytes('Details.pdf').toString('base64')]);
    await until(async () => (await pagesNow()).length === 8, 'the two pages of the pasted PDF');
    assert.match(await ui.locator('#toast').innerText(), /Inserted 2 pages from Details\.pdf at the end/);

    // --- One page goes straight to Save As; several make one PDF, or a PDF each, in a folder ----------------------
    await thumbs.nth(2).click({button: 'right'});
    await ui.locator('.markup-menu').getByRole('menuitem', {name: 'Extract page…'}).click();
    await until(async () => (await ui.evaluate(() => window.chosenNames)).includes('Bridge plans - page 3.pdf'), 'the name offered for page 3');
    await until(async () => { try { return pageCount(await stored('Bridge plans - page 3.pdf')) === 1; } catch { return false; } }, 'page 3 saved as a PDF of its own');
    await thumbs.nth(0).click(); await thumbs.nth(2).click({modifiers: ['Shift']});
    assert.equal(await ui.locator('.pages-count').innerText(), '8 pages · 3 selected');
    await ui.locator('.pages-bar [data-pages=extract]').click();
    await ui.locator('.pages-extract').waitFor();
    assert.equal(await ui.locator('.pages-extract [name=pages]').inputValue(), '1-3');
    await ui.locator('.pages-extract [value=each]').check();
    await ui.locator('.pages-extract [type=submit]').click();
    await until(async () => { try { return (await listed('Extracted')).length === 3; } catch { return false; } }, 'three PDFs in the chosen folder');
    assert.deepEqual(await listed('Extracted'), ['Bridge plans - page 1.pdf', 'Bridge plans - page 2.pdf', 'Bridge plans - page 3.pdf']);
    assert.equal(pageCount(await stored('Extracted/Bridge plans - page 2.pdf')), 1);
    assert.match((await stored('Extracted/Bridge plans - page 2.pdf')).toString('latin1'), /\/Annots/, 'the markup is in the extracted page');
    assert.doesNotMatch((await stored('Extracted/Bridge plans - page 1.pdf')).toString('latin1'), /\/Annots/, 'a page without markups has none');

    // --- Save As writes the PDF with its markups to a new file, and Save then writes there -------------------------
    await ui.evaluate(() => { window.saveAs = 'Bridge plans - reviewed.pdf'; });
    await top.locator('[data-general=save-menu]').click();
    await ui.locator('.markup-menu').getByRole('menuitem', {name: /^Save as…/}).click();
    await until(async () => { try { return pageCount(await stored('Bridge plans - reviewed.pdf')) === 8; } catch { return false; } }, 'the PDF saved as a new file');
    await until(async () => (await ui.title()) === 'Bridge plans - reviewed.pdf - MarkZeroPDF', 'the PDF called by its new name');
    const source = await api('source_get', {review, id: doc});
    assert.equal(source.name, 'Bridge plans - reviewed.pdf');
    const first = await stored('Bridge plans - reviewed.pdf'), asked = (await ui.evaluate(() => window.chosenNames)).length;
    await api('markup_create', {review, markup: {doc, page: 8, type: 'rectangle', rect: [.1, .1, .2, .2]}});
    await ui.keyboard.press('Control+S');
    await until(async () => !(await stored('Bridge plans - reviewed.pdf')).equals(first), 'Save wrote into the same file');
    assert.equal((await ui.evaluate(() => window.chosenNames)).length, asked, 'Save asked for no place: it knew the file');
    // Another program changes the file: Save asks before it replaces those changes.
    await ui.evaluate(async () => { const h = await (await navigator.storage.getDirectory()).getFileHandle('Bridge plans - reviewed.pdf'); const w = await h.createWritable(); await w.write(new TextEncoder().encode('%PDF-1.7 changed elsewhere')); await w.close(); });
    await ui.keyboard.press('Control+S');
    await ui.locator('#modal[open]').waitFor();
    assert.match(await ui.locator('#mb').innerText(), /was changed by another program/);
    await ui.locator('#mb [data-choice=replace]').click();
    await until(async () => pageCount(await stored('Bridge plans - reviewed.pdf')) === 8, 'the file replaced after the question');

    // --- The eye hides the markups, and Delete and Undo along the top work on the selected markup ------------------
    await thumbs.nth(1).click();
    await until(async () => await ui.locator('#pagepick').inputValue() === '2', 'page 2 on the sheet');
    await ui.locator('.markup-over g.markup').first().waitFor();
    await top.locator('[data-general=visible]').click();
    assert.equal(await ui.locator('.markup-over').evaluate(n => getComputedStyle(n).display), 'none');
    assert.equal(await top.locator('[data-general=visible]').getAttribute('aria-pressed'), 'false');
    await top.locator('[data-general=visible]').click();
    assert.equal(await ui.locator('.markup-over').evaluate(n => getComputedStyle(n).display), 'block');
    await ui.locator('.markup-over').focus(); await ui.keyboard.press('Control+a');
    await ui.locator('.markup-over g.markup.selected').waitFor();
    await until(async () => !(await top.locator('[data-general=delete]').isDisabled()), 'Delete to be ready for the selected markup');
    await top.locator('[data-general=delete]').click();
    await until(async () => (await pagesNow())[1][1] === 0, 'the markup deleted');
    assert.match(await top.locator('[data-general=undo]').getAttribute('title'), /^Undo the last markup change/);
    await top.locator('[data-general=undo]').click();
    await until(async () => (await pagesNow())[1][1] === 1, 'the markup back');

    // --- Leaving the sheet hides the general tools -------------------------------------------------------------------
    await ui.locator('#tabs [data-mode=register]').click();
    assert.equal(await top.isVisible(), false);
    assert.deepEqual(errors, []);
    console.log('PASS pages: thumbnails, reorder, undo and redo, delete, copy and paste, insert, extract, save and save as, general tools');
  } finally {
    await browser?.close();
    service.stdin.end();
    await stopped;
    fs.rmSync(folder, {recursive: true, force: true});
  }
})().catch(e => { console.error(e); process.exit(1); });

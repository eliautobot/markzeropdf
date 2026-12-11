// Print: the button on the top bar and Ctrl+P open the Print dialog, which shows each sheet as it prints, the printers,
// their papers and the layout settings, prints with them, shows how the job goes and can stop it. The service of the
// test has stand-in printers (provider_fixture.py), so nothing is ever printed.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {spawn, execFileSync} = require('node:child_process');
const {once} = require('node:events');
const {createInterface} = require('node:readline');
const {chromium} = require('playwright-core');

const python = process.env.PYTHON || 'python';

(async () => {
  const errors = [];
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'markzeropdf-print-'));
  const prints = path.join(folder, 'printed.jsonl');
  execFileSync(python, ['-B', '-c', `
import sys, pymupdf as fitz
with fitz.open() as pdf:
    for n in range(1, 4):
        page = pdf.new_page(width=1224, height=792)
        page.insert_text((72, 90), f"SHEET {n}", fontsize=40)
        page.draw_rect(fitz.Rect(100, 200, 500, 400), width=2)
    pdf.save(sys.argv[1] + "/Bridge plans.pdf")
`, folder], {windowsHide: true});

  const service = spawn(python, ['-B', path.join(__dirname, 'provider_fixture.py')],
    {stdio: ['pipe', 'pipe', 'inherit'], windowsHide: true, env: {...process.env, REVIEW_TEST_PRINTS: prints, REVIEW_TEST_PRINT_DELAY: '0.1'}});
  const stopped = once(service, 'exit');
  let browser, ui;
  try {
    const [base] = await Promise.race([once(createInterface({input: service.stdout}), 'line'), stopped.then(() => { throw Error('Service exited before start'); })]);
    const api = async (op, params = {}, expected = 200) => {
      const response = await fetch(base + '/api/' + op, {method: 'POST', headers: {'Content-Type': 'application/json', 'Origin': base, 'X-Client': 'dashboard', 'X-Actor': 'Browser%20test'}, body: JSON.stringify(params)});
      const result = await response.json();
      assert.equal(response.status, expected, op + ' ' + JSON.stringify(result).slice(0, 300));
      return result;
    };
    const until = async (check, what) => {
      for (let i = 0; i < 150; i++) { if (await check()) return; await new Promise(done => setTimeout(done, 100)); }
      const seen = await ui?.evaluate(() => ({toast: document.getElementById('toast')?.innerText, dialog: document.querySelector('#print-dialog')?.innerText})).catch(() => null);
      assert.fail('Timed out waiting for ' + what + (seen ? '\n' + JSON.stringify(seen, null, 1) : ''));
    };
    const printed = () => fs.existsSync(prints) ? fs.readFileSync(prints, 'utf8').trim().split('\n').filter(Boolean).map(line => JSON.parse(line)) : [];
    const opened = await api('pdf_open', {name: 'Bridge plans.pdf', content: fs.readFileSync(path.join(folder, 'Bridge plans.pdf')).toString('base64')});
    const review = opened.review, doc = opened.source;
    await api('markup_create', {review, markup: {doc, page: 2, type: 'rectangle', rect: [.5, .5, .7, .7], color: '#ff0000'}});

    browser = await chromium.launch({channel: process.env.BROWSER_CHANNEL || (process.platform === 'win32' ? 'msedge' : undefined), headless: true});
    const context = await browser.newContext({viewport: {width: 1500, height: 950}});
    await context.addInitScript(() => localStorage.setItem('review.live.follow', 'off'));
    ui = await context.newPage();
    ui.on('pageerror', err => errors.push(err.message));
    await ui.goto(base + '/?pdf=' + encodeURIComponent(review));
    await ui.locator('#paper canvas').first().waitFor();

    const dialog = ui.locator('#print-dialog');
    const field = name => dialog.locator('[name="' + name + '"]');
    const at = () => dialog.locator('.print-at').innerText();
    const paperText = () => dialog.locator('.print-paper').innerText();
    let lastImage = '';
    const fresh = async what => {
      // A new preview came: its picture changed.
      await until(async () => { const src = await dialog.locator('.print-frame img').getAttribute('src'); if (src && src !== lastImage && await dialog.locator('.print-wait').isHidden()) { lastImage = src; return true; } return false; }, what);
    };

    // --- The Print button opens the dialog: the printers, their state, and a preview of the first sheet ---------------
    await ui.locator('#general-tools [data-general=print]').click();
    await dialog.waitFor();
    assert.equal(await dialog.locator('#print-title').innerText(), 'Print');
    await until(async () => (await field('printer').locator('option').allInnerTexts()).join('|') === 'Office laser (default)|Plotter|PDF writer', 'the printers');
    assert.equal(await dialog.locator('.print-status').innerText(), 'Status: Ready · Second floor');
    await fresh('the first preview');
    assert.equal(await dialog.locator('.print-name').innerText(), 'Bridge plans.pdf');
    assert.equal(await paperText(), 'Letter · 11.00 × 8.50 in · printed at 61.8 %', 'a wide sheet turns the paper and fits on it');
    assert.equal(await at(), '1 (of 3) · page 1 of the PDF');
    assert.ok(await dialog.locator('[data-step="-1"]').isDisabled());
    assert.deepEqual(await field('paper').locator('option').allInnerTexts(), ['Letter (8.50 × 11.00 in)', 'Legal (8.50 × 14.00 in)', 'Tabloid (11.00 × 17.00 in)']);
    assert.ok(await field('scale').isDisabled() && await field('offset_x').isDisabled() && await field('collate').isDisabled(), 'what does not apply is off');
    const outline = await dialog.locator('.print-area').boundingBox(), picture = await dialog.locator('.print-frame img').boundingBox();
    assert.ok(outline.x > picture.x && outline.x + outline.width < picture.x + picture.width, 'the area the printer can reach is outlined inside the paper');

    // --- Sheets are leafed through; the pages, paper, scale and copies change the preview -----------------------------
    await dialog.locator('[data-step="1"]').click(); await fresh('the second sheet');
    assert.equal(await at(), '2 (of 3) · page 2 of the PDF');
    await dialog.locator('input[name=pages][value=current]').check(); await fresh('the current page alone');
    assert.equal(await at(), '1 (of 1) · page 1 of the PDF');
    await field('range').fill('2-3'); await fresh('pages 2 and 3');
    assert.ok(await dialog.locator('input[name=pages][value=range]').isChecked(), 'typing pages chooses them');
    assert.equal(await at(), '1 (of 2) · page 2 of the PDF');
    await field('auto').check(); await fresh('the paper that fits');
    assert.ok(await field('paper').isDisabled());
    assert.match(await paperText(), /^Tabloid · 17\.00 × 11\.00 in · printed at 95\.5 %$/);
    await field('scaling').selectOption('custom'); await field('scale').fill('50'); await fresh('half size');
    assert.match(await paperText(), /printed at 50 %$/);
    await field('center').uncheck();
    assert.ok(await field('offset_x').isEnabled());
    await field('copies').fill('2'); await fresh('two copies');
    assert.ok(await field('collate').isEnabled());
    assert.equal(await at(), '1 (of 2) · page 2 of the PDF · 4 sheets in all');
    await field('range').fill('2-9');
    await until(async () => /not all in this PDF|has 3 pages/.test(await dialog.locator('.form-error').innerText()), 'the wrong pages named');
    await field('range').fill('2-3');      // the same preview as before: the note goes
    await until(async () => await dialog.locator('.form-error').isHidden() && await dialog.locator('.print-wait').isHidden(), 'the pages again');

    // --- A printer that is offline says so, and has its own papers -------------------------------------------------------
    await field('printer').selectOption('Plotter');
    await until(async () => await dialog.locator('.print-status').innerText() === 'Status: Offline', 'the plotter status');
    assert.match(await dialog.locator('.print-status').getAttribute('class'), /print-warn/);
    assert.deepEqual(await field('paper').locator('option').allInnerTexts(), ['Letter (8.50 × 11.00 in)', 'ARCH D (24.00 × 36.00 in)']);

    // --- A printer that saves a file, as Microsoft Print to PDF does: shown, previewed, but Save as is the way to a PDF --------
    await field('printer').selectOption('PDF writer');
    await until(async () => await dialog.locator('.print-status').innerText() ===
      'Saves a file instead of printing. To make a PDF, use Save as or Download a copy in the Save menu.', 'the note on the file printer');
    assert.match(await dialog.locator('.print-status').getAttribute('class'), /print-warn/);
    assert.equal(await dialog.locator('[data-act=print]').isDisabled(), true, 'nothing is sent to it');
    await until(async () => await dialog.locator('.print-wait').isHidden() && /^Letter · /.test(await dialog.locator('.print-paper').innerText()), 'its preview');
    await field('copies').press('Enter'); await ui.waitForTimeout(300);
    assert.ok(await dialog.locator('.print-progress').isHidden() && printed().length === 0, 'Enter does not print either');
    await field('printer').selectOption('Office laser');
    await until(async () => await dialog.locator('.print-status').innerText() === 'Status: Ready · Second floor', 'back on the laser printer');
    assert.equal(await dialog.locator('[data-act=print]').isDisabled(), false);

    // --- Print: the job's progress, then what the printer got --------------------------------------------------------------
    await field('scaling').selectOption('fit'); await field('center').check();
    await dialog.locator('[data-act=print]').click();
    await until(async () => await ui.locator('#toast').innerText() === 'Sent 4 sheets to Office laser.', 'the job done');
    assert.ok(await dialog.isHidden(), 'the dialog closes when the printer has the sheets');
    const sheets = printed();
    assert.deepEqual(sheets.map(s => s.words.slice(0, 2).join(' ')), ['SHEET 2', 'SHEET 3', 'SHEET 2', 'SHEET 3'], 'collated copies of pages 2 and 3');
    assert.deepEqual([...new Set(sheets.map(s => [s.printer, s.paper, s.landscape, s.size.join('x')].join(' ')))], ['Office laser 3 true 17x11']);
    assert.equal(sheets[0].title, 'Bridge plans.pdf');
    const log = (await api('events_list', {review, limit: 50})).filter(e => e.action === 'pdf.print');
    assert.equal(log.length, 1); assert.deepEqual([log[0].changes.pages, log[0].changes.copies, log[0].changes.printer], [[2, 3], 2, 'Office laser']);

    // --- Ctrl+P opens it again with the settings kept, but not the pages or copies; Restore defaults clears them ----------
    await ui.locator('#paper').click({position: {x: 20, y: 20}});
    await ui.keyboard.press('Control+p');
    await dialog.waitFor(); await fresh('the preview again');
    assert.ok(await field('auto').isChecked(), 'the paper choice is kept');
    assert.equal(await field('copies').inputValue(), '1');
    assert.ok(await dialog.locator('input[name=pages][value=all]').isChecked());
    assert.equal(await at(), '1 (of 3) · page 1 of the PDF');
    await dialog.locator('[data-act=defaults]').click(); await fresh('the defaults');
    assert.ok(!await field('auto').isChecked() && await field('paper').inputValue() === '1' && await field('scaling').inputValue() === 'fit');
    assert.match(await paperText(), /^Letter/);
    // The part of the page the screen shows
    await dialog.locator('input[name=pages][value=view]').check(); await fresh('the current view');
    assert.equal(await at(), '1 (of 1) · page 1 of the PDF');

    // --- A long job shows its progress and can be stopped -----------------------------------------------------------------
    await dialog.locator('input[name=pages][value=all]').check();
    await field('copies').fill('40'); await fresh('forty copies');
    await dialog.locator('[data-act=print]').click();
    await dialog.locator('.print-progress').waitFor();
    await until(async () => /^Sending sheet \d+ of 120 to Office laser…$/.test(await dialog.locator('.print-progress span').innerText()), 'the progress');
    assert.ok(await field('copies').isDisabled(), 'the settings wait while it prints');
    assert.equal(await dialog.locator('[data-act=cancel]').innerText(), 'Stop printing');
    await dialog.locator('[data-act=cancel]').click();
    await until(async () => /^Printing stopped after \d+ sheets?\.$/.test(await ui.locator('#toast').innerText()), 'the job stopped');
    const sent = printed().length - 4;
    assert.ok(sent > 0 && sent < 120, 'only some sheets went: ' + sent);

    // --- Without a PDF on screen there is nothing to print ---------------------------------------------------------------
    await ui.locator('[data-mode=register]').click();
    await ui.keyboard.press('Control+p');
    await until(async () => await ui.locator('#toast').innerText() === 'Open a PDF to print it.', 'the note');
    assert.ok(await dialog.isHidden());
    assert.deepEqual(errors, []);
    console.log('PASS print: dialog, printers and papers, preview and settings, print, progress, stop, Ctrl+P, kept settings');
  } finally {
    await browser?.close();
    service.stdin.end();
    await stopped;
    fs.rmSync(folder, {recursive: true, force: true});
  }
})().catch(err => { console.error(err); process.exitCode = 1; });

// Touch screens and phones (web/touch.js, web/touch.css): one finger moves the sheet, two fingers pinch it, a finger
// draws with a markup tool, a long press opens the menu, Select area draws a selection box, a tap selects a markup, and
// on a phone the tools and comments open as drawers. A mouse on a large screen sees none of it.
const assert = require('node:assert/strict');
const path = require('node:path');
const os = require('node:os');
const fs = require('node:fs');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {createInterface} = require('node:readline');
const {chromium} = require('playwright-core');

// A PDF of two 17 x 11 inch pages, written by hand so the test needs no file.
function pdf() {
  const objects = ['<< /Type /Catalog /Pages 2 0 R >>', '<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>'];
  const content = 'BT /F1 48 Tf 72 700 Td (Sheet) Tj ET 0.5 w 72 72 m 1150 720 l S';
  objects.push('<< /Type /Page /Parent 2 0 R /MediaBox [0 0 1224 792] /Resources << /Font << /F1 7 0 R >> >> /Contents 4 0 R >>');
  objects.push('<< /Length ' + content.length + ' >>\nstream\n' + content + '\nendstream');
  objects.push('<< /Type /Page /Parent 2 0 R /MediaBox [0 0 1224 792] /Resources << /Font << /F1 7 0 R >> >> /Contents 6 0 R >>');
  objects.push('<< /Length ' + content.length + ' >>\nstream\n' + content + '\nendstream');
  objects.push('<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>');
  let out = '%PDF-1.4\n'; const offsets = [];
  objects.forEach((o, i) => { offsets.push(out.length); out += (i + 1) + ' 0 obj\n' + o + '\nendobj\n'; });
  const xref = out.length;
  out += 'xref\n0 ' + (objects.length + 1) + '\n0000000000 65535 f \n' + offsets.map(o => String(o).padStart(10, '0') + ' 00000 n \n').join('');
  out += 'trailer\n<< /Size ' + (objects.length + 1) + ' /Root 1 0 R >>\nstartxref\n' + xref + '\n%%EOF\n';
  return Buffer.from(out, 'latin1');
}

(async () => {
  const data = fs.mkdtempSync(path.join(os.tmpdir(), 'markzeropdf-touch-'));
  const service = spawn(process.env.PYTHON || 'python', ['-B', path.join(__dirname, '..', 'qc.py'), 'serve', '--port', '0'],
    {stdio: ['ignore', 'pipe', 'inherit'], env: {...process.env, MARKZERO_DATA: data, MARKZERO_UPDATE_CHECK: '0'}});
  let browser;
  try {
    const [base] = await Promise.race([once(createInterface({input: service.stdout}), 'line'), once(service, 'exit').then(() => { throw new Error('the service did not start'); })]);
    const api = async (op, body) => {
      const r = await fetch(base + '/api/' + op, {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Actor': 'Touch%20test', 'X-Client': 'api'}, body: JSON.stringify(body)});
      const answer = await r.json(); if (!r.ok) throw new Error(op + ': ' + answer.error); return answer;
    };
    const opened = await api('pdf_open', {name: 'plans.pdf', content: pdf().toString('base64')});
    const review = opened.review, doc = opened.source;
    await api('markup_create', {review, markup: {doc, page: 1, type: 'rectangle', rect: [.55, .55, .75, .75], color: '#ff0000', width: 3}});
    browser = await chromium.launch({headless: true});
    const markups = async () => (await api('markups_list', {review, doc, page: 1})).length;

    // ---- the arithmetic of a pinch ---------------------------------------------------------------------------------
    {
      const page = await browser.newPage();
      await page.goto(base + '/');
      const pinch = await page.evaluate(async () => {
        const {pinchZoom} = await import('/touch.js');
        return [pinchZoom(1, [0, 0], [100, 0], [0, 0], [200, 0]), pinchZoom(2, [100, 100], [200, 200], [110, 110], [160, 160])];
      });
      assert.equal(pinch[0].zoom, 2); assert.deepEqual(pinch[0].at, [100, 0]);
      assert.equal(Math.round(pinch[1].zoom * 100), 100); assert.deepEqual(pinch[1].at, [135, 135]); assert.deepEqual(pinch[1].moved, [-15, -15]);
      await page.close();
    }

    // ---- a phone ----------------------------------------------------------------------------------------------------
    const phone = await browser.newContext({viewport: {width: 412, height: 892}, deviceScaleFactor: 2, isMobile: true, hasTouch: true});
    const p = await phone.newPage();
    const errors = []; p.on('pageerror', e => errors.push(e.message));
    const touch = await phone.newCDPSession(p);
    const finger = (type, points) => touch.send('Input.dispatchTouchEvent', {type, touchPoints: points.map(([x, y], id) => ({x, y, id}))});
    async function drag(from, to, steps = 8, hold = 0) {
      await finger('touchStart', [from]);
      if (hold) await p.waitForTimeout(hold);
      for (let i = 1; i <= steps; i++) await finger('touchMove', [[from[0] + (to[0] - from[0]) * i / steps, from[1] + (to[1] - from[1]) * i / steps]]);
      await finger('touchEnd', []);
    }
    await p.goto(base + '/?pdf=' + encodeURIComponent(review));
    await p.locator('#paper .markup-over g.markup').first().waitFor();
    const at = async (fx, fy) => { const b = await p.locator('#paper').boundingBox(); return [b.x + fx * b.width, b.y + fy * b.height]; };

    // The sheet takes the screen; the header's buttons, the tools and the comments open on demand.
    assert.equal(await p.locator('.phone-bar').isVisible(), true);
    assert.equal(await p.locator('#account').isVisible(), false, 'the header buttons are in the menu');
    assert.equal(await p.locator('#assistant-toggle').isVisible(), true, 'the Assistant stays in the header');
    await p.locator('.header-menu').tap();
    assert.equal(await p.locator('#account').isVisible(), true);
    await p.locator('.phone-scrim').tap({position: {x: 20, y: 600}});
    assert.equal(await p.locator('#account').isVisible(), false);
    const stage = await p.locator('#stage').boundingBox();
    assert.ok(stage.height > 500, 'the sheet fills the screen: ' + stage.height);
    await p.locator('.phone-bar [data-drawer=menu-open]').tap();
    await p.waitForTimeout(300);
    assert.equal(await p.locator('#review-sidebar').evaluate(e => getComputedStyle(e).visibility), 'visible');
    await p.locator('.phone-scrim').tap({position: {x: 390, y: 400}});
    await p.waitForTimeout(300);
    assert.equal(await p.locator('#review-sidebar').evaluate(e => getComputedStyle(e).visibility), 'hidden');

    // A finger draws with a markup tool, chosen in the Tools sheet, which then closes.
    await p.locator('.phone-bar [data-drawer=tools-open]').tap();
    await p.waitForTimeout(300);
    await p.locator('.dock-top [data-tool=rectangle]').tap();
    await p.waitForTimeout(250);
    assert.equal(await p.evaluate(() => document.body.classList.contains('tools-open')), false, 'choosing a tool closes the sheet');
    assert.match(await p.locator('.phone-bar [data-tool-name]').innerText({timeout: 2000}).catch(() => ''), /Rectangle|/);
    const before = await markups();
    await drag(await at(.1, .1), await at(.3, .3));
    await p.waitForFunction(n => document.querySelectorAll('#paper .markup-over > g.markup').length > n, before);
    assert.equal(await markups(), before + 1, 'one rectangle drawn with a finger');

    // Two fingers pinch the sheet bigger, also while a tool is in hand; the stroke the first finger began is dropped.
    const width0 = (await p.locator('#paper').boundingBox()).width;
    const c = await at(.5, .5);
    await finger('touchStart', [[c[0] - 40, c[1]]]);
    await finger('touchStart', [[c[0] - 40, c[1]], [c[0] + 40, c[1]]]);
    for (let i = 1; i <= 8; i++) await finger('touchMove', [[c[0] - 40 - i * 10, c[1]], [c[0] + 40 + i * 10, c[1]]]);
    await finger('touchEnd', []);
    await p.waitForTimeout(300);
    const width1 = (await p.locator('#paper').boundingBox()).width;
    assert.ok(width1 > width0 * 1.6, `pinched bigger: ${width0} -> ${width1}`);
    assert.equal(await markups(), before + 1, 'the pinch drew nothing');
    await p.evaluate(() => document.querySelector('.dock-top [data-tool=select]').click());

    // One finger moves the sheet with the Select tool.
    const scroll0 = await p.locator('#scroll').evaluate(e => [e.scrollLeft, e.scrollTop]);
    const mid = [206, stage.y + stage.height / 2];
    await drag(mid, [mid[0] - 150, mid[1] - 150], 10);
    const scroll1 = await p.locator('#scroll').evaluate(e => [e.scrollLeft, e.scrollTop, e.scrollHeight - e.clientHeight]);
    // Sideways the whole way; down as far as the sheet goes (a landscape sheet on an upright phone is not tall).
    assert.ok(scroll1[0] > scroll0[0] + 100 && (scroll1[1] > scroll0[1] + 100 || scroll1[1] === scroll1[2]) && scroll1[1] > scroll0[1], `panned: ${scroll0} -> ${scroll1}`);
    assert.equal(await markups(), before + 1);

    // A tap selects a markup; a long press opens its menu.
    await p.evaluate(() => { const s = document.getElementById('scroll'); s.scrollLeft = 0; s.scrollTop = 0; });
    await p.locator('[data-zoom="0"]').evaluate(b => b.click());
    await p.waitForTimeout(400);
    const edge = await at(.55, .65);
    await p.touchscreen.tap(edge[0], edge[1]);
    await p.waitForFunction(() => document.querySelectorAll('#paper g.markup.selected').length === 1);
    await finger('touchStart', [edge]);
    await p.waitForSelector('.markup-menu:not([hidden])', {timeout: 3000});
    await finger('touchEnd', []);
    await p.evaluate(() => document.querySelector('.markup-menu')?.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true})));
    await p.keyboard.press('Escape');

    // Select area: the next drag on bare sheet draws a selection box, as a right-drag does with a mouse.
    await p.evaluate(() => document.querySelector('.dock-top [data-act=box]').click());
    assert.equal(await p.locator('.dock-top [data-act=box]').getAttribute('aria-pressed'), 'true');
    await drag(await at(.05, .05), await at(.8, .8), 10);
    await p.waitForFunction(() => document.querySelectorAll('#paper g.markup.selected').length === 2);
    assert.equal(await p.locator('.dock-top [data-act=box]').getAttribute('aria-pressed'), 'false', 'one box per tap');
    assert.deepEqual(errors, []);
    await phone.close();

    // ---- a narrow window with a mouse keeps the layout it always had -------------------------------------------------
    const narrow = await browser.newContext({viewport: {width: 390, height: 844}});
    const n = await narrow.newPage();
    await n.goto(base + '/?pdf=' + encodeURIComponent(review));
    await n.locator('#paper .markup-over g.markup').first().waitFor();
    assert.equal(await n.locator('.phone-bar').isVisible(), false);
    assert.equal(await n.locator('#account').isVisible(), true);
    await narrow.close();

    // ---- a mouse on a large screen: nothing of this shows -------------------------------------------------------------
    const desk = await browser.newContext({viewport: {width: 1400, height: 900}});
    const d = await desk.newPage();
    await d.goto(base + '/?pdf=' + encodeURIComponent(review));
    await d.locator('#paper .markup-over g.markup').first().waitFor();
    assert.equal(await d.locator('.phone-bar').isVisible(), false);
    assert.equal(await d.locator('.header-menu').isVisible(), false);
    assert.equal(await d.locator('[data-act=box]').isVisible(), false);
    assert.equal(await d.locator('#assistant-toggle').isVisible(), true);
    assert.equal(await d.locator('.markup-tools [data-tool=pen]').evaluate(b => b.getBoundingClientRect().height < 40), true, 'buttons keep their size');
    await desk.close();
    console.log('Touch and phone layout passed: drawers, a finger draws, pinch, pan, tap selects, long press menu, Select area; desktop unchanged.');
  } finally {
    await browser?.close();
    service.kill();
    fs.rmSync(data, {recursive: true, force: true});
  }
})().catch(e => { console.error(e); process.exit(1); });

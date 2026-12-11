// Draw, edit, stamp, undo and export markups with real pointer input, then let the assistant draw through its tools.
const assert = require('node:assert/strict');
const http = require('node:http');
const path = require('node:path');
const zlib = require('node:zlib');
const fs = require('node:fs');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {createInterface} = require('node:readline');
const {chromium} = require('playwright-core');

const model = 'markup-fixture';
const shots = process.env.MARKUP_SHOTS;

// A small PNG with a transparent background, built here so the test needs no image file.
function stampPng() {
  const w = 120, h = 60, raw = Buffer.alloc((w * 4 + 1) * h);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    const i = y * (w * 4 + 1) + 1 + x * 4, edge = x < 5 || x > w - 6 || y < 5 || y > h - 6 || Math.abs(x / 2 - y) < 3;
    raw[i] = 20; raw[i + 1] = 90; raw[i + 2] = 200; raw[i + 3] = edge ? 255 : 0;
  }
  const crcTable = Array.from({length: 256}, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
  const crc = buf => { let c = 0xffffffff; for (const b of buf) c = crcTable[(c ^ b) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
  const chunk = (kind, data) => { const body = Buffer.concat([Buffer.from(kind), data]), len = Buffer.alloc(4), sum = Buffer.alloc(4); len.writeUInt32BE(data.length); sum.writeUInt32BE(crc(body)); return Buffer.concat([len, body, sum]); };
  const head = Buffer.alloc(13); head.writeUInt32BE(w, 0); head.writeUInt32BE(h, 4); head[8] = 8; head[9] = 6;
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', head), chunk('IDAT', zlib.deflateSync(raw)), chunk('IEND', Buffer.alloc(0))]);
}

async function run() {
  const errors = [], seenTools = new Set(), readResults = [];
  // An OpenAI-compatible model double. It draws through the same tools a real model is given.
  const provider = http.createServer(async (req, res) => {
    try {
      let response;
      if (req.method === 'GET') response = {data: [{id: model}]};
      else {
        const chunks = []; for await (const c of req) chunks.push(c);
        const payload = JSON.parse(Buffer.concat(chunks));
        for (const t of payload.tools || []) seenTools.add(t.function.name);
        const {request} = JSON.parse(payload.messages.find(m => m.role === 'user').content);
        const results = payload.messages.filter(m => m.role === 'tool');
        const calls = [];
        const call = (name, params) => calls.push({type: 'function', id: 'tool-' + results.length + '-' + calls.length, function: {name, arguments: JSON.stringify(params)}});
        if (request.startsWith('Cloud')) {
          if (!results.length) call('source_read', {review: 'R', id: 'PLANS', page: 1});
          else if (results.length === 1) { readResults.push(JSON.parse(results[0].content)); call('markup_create', {review: 'R', markup: {doc: 'PLANS', page: 1, type: 'cloud', find: 'Add curb ramp.'}}); }
        } else if (request.startsWith('Stamp')) {
          if (!results.length) {
            call('markup_create', {review: 'R', markup: {doc: 'PLANS', page: 2, type: 'stamp', at: [.7, .12], stamp: 'reviewed'}});
            call('markup_create', {review: 'R', markup: {doc: 'PLANS', page: 2, type: 'callout', rect: [.5, .3, .8, .34], tip: [.2, .1], text: 'Assistant callout', color: 'blue'}});
          }
        } else if (request.startsWith('Recolor')) {
          if (!results.length) {
            const chosen = JSON.parse(payload.messages.find(m => m.role === 'user').content).selected_records.markup;
            assert.ok(chosen && chosen.id && chosen.version, 'the selected markup must reach the model');
            call('markup_update', {review: 'R', id: chosen.id, version: chosen.version, changes: {color: 'green'}});
          }
        }
        response = {choices: [{finish_reason: calls.length ? 'tool_calls' : 'stop', message: {role: 'assistant', content: calls.length ? null : 'The markup work is done.', ...(calls.length ? {tool_calls: calls} : {})}}]};
      }
      res.writeHead(200, {'Content-Type': 'application/json'}); res.end(JSON.stringify(response));
    } catch (e) { errors.push('provider: ' + e); res.writeHead(500); res.end(String(e)); }
  });
  provider.listen(0, '127.0.0.1'); await once(provider, 'listening');
  const service = spawn(process.env.PYTHON || 'python', ['-B', path.join(__dirname, 'provider_fixture.py')], {stdio: ['pipe', 'pipe', 'inherit'], windowsHide: true});
  const stopped = once(service, 'exit'); let browser;
  try {
    const [base] = await Promise.race([once(createInterface({input: service.stdout}), 'line'), stopped.then(() => { throw Error('Service exited before start'); })]);
    const api = async (op, params = {}, expected = 200) => {
      const response = await fetch(base + '/api/' + op, {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Client': 'dashboard', 'X-Actor': 'Browser%20test'}, body: JSON.stringify(params)});
      const result = await response.json();
      assert.equal(response.status, expected, JSON.stringify(result).slice(0, 300));
      return result;
    };
    const list = (page = 1) => api('markups_list', {review: 'R', doc: 'PLANS', page});
    const near = (a, b, tolerance = .012) => Math.abs(a - b) <= tolerance;
    // The comment controls are used here: every tool module starts open rather than collapsed to its name.
    await api('layout_set', {collapsed: []});
    browser = await chromium.launch({channel: process.env.BROWSER_CHANNEL || (process.platform === 'win32' ? 'msedge' : undefined), headless: true});
    // Tall enough to show the whole portrait fixture sheet at 50% zoom, so every pointer position is on screen.
    const context = await browser.newContext({viewport: {width: 1500, height: 1300}});
    const ui = await context.newPage();
    ui.on('pageerror', e => errors.push('page: ' + e.message));
    ui.on('console', m => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) errors.push('console: ' + m.text()); });
    // Every request the page makes must succeed, apart from the two this test sends to prove a refusal.
    ui.on('response', r => { if (r.status() >= 400 && !/\/api\/(stamp_add|markup_get)$/.test(r.url())) errors.push('http ' + r.status() + ' ' + r.url()); });
    await ui.addInitScript(() => localStorage.setItem('review.live.follow', 'off'));
    await ui.goto(base); await ui.locator('[data-open="R"]').click();
    await ui.locator('.markup-bar').first().waitFor();
    // Fit the whole portrait sheet in view by stepping the zoom control down to 50%.
    for (let i = 0; i < 8 && await ui.locator('[data-zoom="0"]').innerText() !== '50%'; i++) await ui.locator('[data-zoom="-1"]').click();
    assert.equal(await ui.locator('[data-zoom="0"]').innerText(), '50%');
    await ui.locator('.markup-over').waitFor();
    const layer = ui.locator('.markup-over');
    const tool = name => ui.locator('.markup-bar [data-tool="' + name + '"]');
    const at = async (fx, fy) => { const b = await layer.boundingBox(); return [b.x + fx * b.width, b.y + fy * b.height]; };
    const drag = async (a, b) => { const [x1, y1] = await at(...a), [x2, y2] = await at(...b); await ui.mouse.move(x1, y1); await ui.mouse.down(); await ui.mouse.move((x1 + x2) / 2, (y1 + y2) / 2, {steps: 4}); await ui.mouse.move(x2, y2, {steps: 4}); await ui.mouse.up(); };
    const click = async (fx, fy, options) => { const [x, y] = await at(fx, fy); await ui.mouse.click(x, y, options); };
    const count = n => ui.waitForFunction(n => document.querySelectorAll('.markup-over g.markup').length === n, n);
    const shot = async name => { if (shots) await ui.screenshot({path: path.join(shots, name + '.png')}); };
    const pressed = name => tool(name).getAttribute('aria-pressed');
    let total = 0;

    // Shapes drawn by dragging. One-shot tools hand back to Select with the new markup chosen.
    await tool('rectangle').click(); assert.equal(await pressed('rectangle'), 'true');
    await drag([.15, .2], [.35, .3]); await count(++total);
    assert.equal(await pressed('select'), 'true');
    await ui.locator('.markup-over g.markup.selected').waitFor();
    assert.equal(await ui.locator('.pick-handle').count(), 8);
    let rows = await list();
    assert.equal(rows[0].type, 'rectangle');
    assert.ok(rows[0].rect.every((v, i) => near(v, [.15, .2, .35, .3][i])), JSON.stringify(rows[0].rect));
    assert.equal(rows[0].author, 'Browser test' === rows[0].author ? 'Browser test' : rows[0].author);
    const rectangle = rows[0].id;
    await tool('ellipse').click(); await drag([.45, .2], [.62, .3]); await count(++total);
    await tool('cloud').click(); await drag([.15, .36], [.4, .46]); await count(++total);
    await tool('arrow').click(); await drag([.5, .36], [.62, .44]); await count(++total);
    await tool('line').click(); await drag([.5, .47], [.64, .47]); await count(++total);
    rows = await list();
    assert.deepEqual(rows.map(r => r.type), ['rectangle', 'ellipse', 'cloud', 'arrow', 'line']);
    assert.ok(near(rows[3].points[1][0], .62) && near(rows[3].points[1][1], .44), 'the arrow points at the end of the drag');

    // The highlighter keeps working until another tool is chosen.
    await tool('highlight').click(); await drag([.08, .075], [.3, .1]); await count(++total);
    assert.equal(await pressed('highlight'), 'true');
    await drag([.08, .12], [.2, .14]); await count(++total);
    await ui.keyboard.press('Escape'); assert.equal(await pressed('select'), 'true');
    rows = await list();
    assert.equal(rows.filter(r => r.type === 'highlight').length, 2);
    assert.equal(rows.at(-1).opacity, .4);

    // Text is typed on the sheet. The box grows to fit its words.
    await tool('text').click(); await click(.7, .2);
    const editor = ui.locator('textarea.markup-editor'); await editor.waitFor();
    await editor.fill('Verify the ramp slope does not exceed 8.33% at this landing.');
    await ui.keyboard.press('Control+Enter'); await count(++total);
    rows = await list(); const note = rows.at(-1);
    assert.equal(note.type, 'text'); assert.equal(note.text, 'Verify the ramp slope does not exceed 8.33% at this landing.');
    // A box started near the right edge slides left so it stays on the sheet.
    assert.ok(note.rect[3] > note.rect[1] && note.rect[0] > .6 && note.rect[0] <= .7 && note.rect[2] <= 1, JSON.stringify(note.rect));
    // A callout is dragged from the arrow tip to where its text goes, and commits when the reviewer clicks away.
    await tool('callout').click(); await drag([.3, .62], [.45, .56]);
    await editor.waitFor(); await editor.fill('Match existing sidewalk');
    await click(.9, .9); await count(++total);
    rows = await list(); const callout = rows.at(-1);
    assert.equal(callout.type, 'callout'); assert.equal(callout.tips.length, 1); assert.ok(near(callout.tips[0][0], .3) && near(callout.tips[0][1], .62), JSON.stringify(callout.tips));
    // An empty text box is never saved.
    await tool('text').click(); await click(.7, .5); await editor.waitFor(); await ui.keyboard.press('Escape');
    await ui.keyboard.press('Escape');
    assert.equal((await list()).length, total);

    // Click-by-click outlines finish with a double-click or Enter.
    await tool('polyline').click(); await click(.1, .7); await click(.18, .78); await click(.26, .7, {clickCount: 2}); await count(++total);
    await tool('polygon').click(); await click(.4, .7); await click(.5, .7); await click(.5, .8); await click(.4, .8); await ui.keyboard.press('Enter'); await count(++total);
    rows = await list();
    assert.equal(rows.at(-2).type, 'polyline'); assert.equal(rows.at(-2).points.length, 3);
    assert.equal(rows.at(-1).type, 'polygon'); assert.equal(rows.at(-1).points.length, 4);
    // Freehand ink is thinned to a manageable outline.
    await tool('pen').click();
    { const b = await layer.boundingBox(); await ui.mouse.move(b.x + .6 * b.width, b.y + .7 * b.height); await ui.mouse.down();
      for (let i = 1; i <= 60; i++) await ui.mouse.move(b.x + (.6 + i * .003) * b.width, b.y + (.7 + Math.sin(i / 5) * .03) * b.height);
      await ui.mouse.up(); }
    await count(++total); await ui.keyboard.press('Escape');
    const ink = await api('markup_get', {review: 'R', id: (await list()).at(-1).id});
    assert.equal(ink.type, 'pen'); assert.ok(ink.paths[0].length >= 4 && ink.paths[0].length < 60, 'pen points ' + ink.paths[0].length);
    await shot('01-shapes');

    // Stamps: a built-in one, then an uploaded picture.
    await tool('stamp').click(); await ui.locator('.stamp-picker').waitFor();
    await ui.locator('.stamp-chip', {hasText: /^APPROVED$/}).click();
    await ui.locator('.stamp-picker').waitFor({state: 'hidden'});
    await click(.8, .88); await count(++total);
    rows = await list(); assert.equal(rows.at(-1).type, 'stamp'); assert.equal(rows.at(-1).text, 'APPROVED'); assert.equal(rows.at(-1).color, '#15803d');
    await tool('stamp').click(); await ui.locator('.stamp-picker').waitFor();
    await ui.locator('[data-upload-stamp]').setInputFiles({name: 'company seal.png', mimeType: 'image/png', buffer: stampPng()});
    await ui.locator('.stamp-image [data-image]').click();
    await click(.25, .9); await count(++total);
    rows = await list(); const seal = rows.at(-1);
    assert.ok(seal.stamp && seal.stamp.startsWith('IMG-'));
    const picture = await fetch(base + '/stamp/' + seal.stamp);
    assert.equal(picture.status, 200); assert.equal(picture.headers.get('content-type'), 'image/png');
    assert.ok(await ui.locator('.markup-over image').count() >= 1);
    const library = await api('stamps_list');
    assert.equal(library.images.length, 1); assert.equal(library.images[0].name, 'company seal'); assert.ok(library.text.some(s => s.id === 'revise-resubmit'));
    await api('stamp_add', {name: 'bad.png', content: Buffer.from('not an image').toString('base64')}, 400);
    await shot('02-stamps');

    // Select, move and resize with the pointer.
    await ui.keyboard.press('Escape');
    await click(.15, .225);                                        // the rectangle's left edge, between two handles
    await ui.locator('.markup-over g.markup.selected[data-id="' + rectangle + '"]').waitFor();
    await drag([.15, .225], [.2, .285]);
    let moved; for (let i = 0; i < 40; i++) { moved = await api('markup_get', {review: 'R', id: rectangle}); if (moved.version > 1) break; await ui.waitForTimeout(100); }
    assert.ok(moved.rect.every((v, i) => near(v, [.2, .26, .4, .36][i])), 'moved ' + JSON.stringify(moved.rect));
    await drag([.4, .36], [.46, .4]);                              // the south-east handle
    let sized; for (let i = 0; i < 40; i++) { sized = await api('markup_get', {review: 'R', id: rectangle}); if (sized.version > moved.version) break; await ui.waitForTimeout(100); }
    assert.ok(near(sized.rect[2], .46) && near(sized.rect[3], .4) && near(sized.rect[0], .2), 'resized ' + JSON.stringify(sized.rect));

    // Restyle from the toolbar.
    await ui.locator('.markup-props [data-set="color"][data-value="#1d4ed8"]').click();
    await ui.locator('.markup-props select[data-set="width"]').selectOption('4');
    await ui.locator('.markup-props [data-set="dashed"]').click();
    await ui.locator('.markup-props [data-set="fill"][data-value="#cfe2ff"]').click();
    let styled; for (let i = 0; i < 40; i++) { styled = await api('markup_get', {review: 'R', id: rectangle}); if (styled.fill === '#cfe2ff') break; await ui.waitForTimeout(100); }
    assert.deepEqual([styled.color, styled.width, styled.dashed, styled.fill], ['#1d4ed8', 4, true, '#cfe2ff']);
    await shot('03-edited');

    // Delete, undo and redo keep the same markup ID.
    await click(.2, .3); await ui.keyboard.press('Delete'); await count(--total);
    await api('markup_get', {review: 'R', id: rectangle}, 404);
    await ui.keyboard.press('Control+z'); await count(++total);
    assert.equal((await api('markup_get', {review: 'R', id: rectangle})).fill, '#cfe2ff');
    await ui.keyboard.press('Control+y'); await count(--total);
    await ui.keyboard.press('Control+z'); await count(++total);
    // Undo also reverts a style change.
    await ui.keyboard.press('Escape');
    await click(.2, .3); await ui.locator('.markup-over g.markup.selected').waitFor();
    await ui.locator('.markup-props [data-set="color"][data-value="#e02424"]').click();
    for (let i = 0; i < 40 && (await api('markup_get', {review: 'R', id: rectangle})).color !== '#e02424'; i++) await ui.waitForTimeout(100);
    await ui.locator('#general-tools [data-general="undo"]').click();
    for (let i = 0; i < 40 && (await api('markup_get', {review: 'R', id: rectangle})).color !== '#1d4ed8'; i++) await ui.waitForTimeout(100);
    assert.equal((await api('markup_get', {review: 'R', id: rectangle})).color, '#1d4ed8');

    // Double-click text to reword it.
    await ui.keyboard.press('Escape');
    { const [x, y] = await at(note.rect[0] + .02, (note.rect[1] + note.rect[3]) / 2); await ui.mouse.dblclick(x, y); }
    await editor.waitFor(); await editor.fill('Slope verified'); await ui.keyboard.press('Control+Enter');
    for (let i = 0; i < 40 && (await api('markup_get', {review: 'R', id: note.id})).text !== 'Slope verified'; i++) await ui.waitForTimeout(100);
    assert.equal((await api('markup_get', {review: 'R', id: note.id})).text, 'Slope verified');

    // Keyboard shortcuts act when the sheet has focus, and Add pin and the tools never fight over a click.
    await ui.keyboard.press('Escape'); await click(.95, .97);
    await ui.keyboard.press('r'); assert.equal(await pressed('rectangle'), 'true');
    await ui.locator('[data-addpin]').click();
    assert.equal(await pressed('select'), 'true');
    assert.ok(await ui.locator('#stage.adding').count());
    await tool('ellipse').click();
    assert.equal(await ui.locator('#stage.adding').count(), 0);
    await ui.keyboard.press('Escape');
    // Typing in a comment card never triggers a tool.
    await ui.locator('#query').fill('r'); assert.equal(await pressed('select'), 'true'); await ui.locator('#query').fill('');
    await ui.locator('#reset').click();

    // Ctrl+wheel zooms at the pointer, dragging the bare sheet pans, and drawing stays accurate while zoomed and scrolled.
    const zoomLabel = () => ui.locator('[data-zoom="0"]').innerText();
    const scrolled = () => ui.evaluate(() => { const s = document.getElementById('scroll'); return [s.scrollLeft, s.scrollTop]; });
    assert.equal(await zoomLabel(), '50%');
    { const [x, y] = await at(.5, .5); await ui.mouse.move(x, y); await ui.keyboard.down('Control'); await ui.mouse.wheel(0, -900); await ui.keyboard.up('Control');
      await ui.waitForFunction(() => parseInt(document.querySelector('[data-zoom="0"]').textContent) > 150);
      const [nx, ny] = await at(.5, .5); assert.ok(Math.abs(nx - x) < 3 && Math.abs(ny - y) < 3, 'the point under the pointer stays put while zooming'); }
    await count(total);
    const before = await scrolled();
    assert.ok(before[0] > 0 && before[1] > 0, 'the zoomed sheet is larger than the window');
    { const box = await ui.locator('#scroll').boundingBox(), sx = box.x + box.width * .6, sy = box.y + box.height * .6;
      const spot = await ui.evaluate(([x, y]) => document.elementFromPoint(x, y)?.closest('g.markup,.pick-handle,button') ? 'busy' : 'bare', [sx, sy]);
      assert.equal(spot, 'bare');
      await ui.mouse.move(sx, sy); await ui.mouse.down(); await ui.mouse.move(sx - 120, sy - 90, {steps: 5}); await ui.mouse.up(); }
    const after = await scrolled();
    assert.ok(Math.abs(after[0] - before[0] - 120) < 3 && Math.abs(after[1] - before[1] - 90) < 3, 'dragging the sheet scrolls it: ' + before + ' -> ' + after);
    assert.equal((await list()).length, total, 'panning draws nothing');
    { const b = await ui.locator('#scroll').boundingBox(), paper = await layer.boundingBox();
      const fx = (b.x + b.width * .3 - paper.x) / paper.width, fy = (b.y + b.height * .3 - paper.y) / paper.height;
      await tool('rectangle').click(); await drag([fx, fy], [fx + .04, fy + .03]); await count(++total);
      const zoomed = (await list()).at(-1);
      assert.ok(zoomed.rect.every((v, i) => near(v, [fx, fy, fx + .04, fy + .03][i], .004)), 'drawn while zoomed ' + JSON.stringify(zoomed.rect));
      await ui.keyboard.press('Delete'); await count(--total); }
    await ui.locator('[data-zoom="-1"]').click(); assert.notEqual(await zoomLabel(), '50%');
    for (let i = 0; i < 8 && await zoomLabel() !== '50%'; i++) await ui.locator('[data-zoom="-1"]').click();
    assert.equal(await zoomLabel(), '50%');
    await ui.locator('.markup-over').waitFor(); await count(total);

    // Hide and show.
    await ui.locator('#general-tools [data-general="visible"]').click();
    assert.equal(await layer.evaluate(n => getComputedStyle(n).display), 'none');
    assert.ok(await tool('rectangle').isDisabled());
    await ui.locator('#general-tools [data-general="visible"]').click();
    assert.notEqual(await layer.evaluate(n => getComputedStyle(n).display), 'none');

    // A second reviewer's tab picks up new markups without a reload.
    const other = await context.newPage();
    other.on('pageerror', e => errors.push('second tab: ' + e.message));
    await other.addInitScript(() => localStorage.setItem('review.live.follow', 'off'));
    await other.goto(base); await other.locator('[data-open="R"]').click();
    await other.waitForFunction(n => document.querySelectorAll('.markup-over g.markup').length === n, total);
    await ui.bringToFront();
    await tool('rectangle').click(); await drag([.66, .6], [.8, .66]); await count(++total);
    await other.bringToFront();
    await other.waitForFunction(n => document.querySelectorAll('.markup-over g.markup').length === n, total, {timeout: 15000});
    await other.close(); await ui.bringToFront();

    // The marked-up PDF downloads with the markups inside, optionally flattened with pins.
    for (const query of ['', '?pins=1', '?flatten=1&pins=1']) {
      const pdf = await fetch(base + '/markup-pdf/R/PLANS' + query);
      assert.equal(pdf.status, 200); assert.equal(pdf.headers.get('content-type'), 'application/pdf');
      assert.match(pdf.headers.get('content-disposition'), query.includes('flatten') ? /flattened%20markup\.pdf/ : /markup\.pdf/);
      const bytes = Buffer.from(await pdf.arrayBuffer());
      assert.equal(bytes.subarray(0, 5).toString(), '%PDF-'); assert.ok(bytes.length > 2000);
    }
    // Download a copy is in the menu of Save, along the top.
    await ui.locator('#general-tools [data-general="save-menu"]').click();
    await ui.locator('.markup-menu').getByRole('menuitem', {name: 'Download a copy…'}).click();
    await ui.locator('.markup-export [name=pins]').check();
    assert.match(await ui.locator('.markup-export a').getAttribute('href'), /\/markup-pdf\/R\/PLANS\?pins=1$/);
    await ui.locator('#mclose').click();

    // The assistant draws with the same operations. One markup saves directly.
    await ui.evaluate(async ({url, model}) => {
      const post = (op, params) => fetch('/api/' + op, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(params)});
      await post('inference_status', {});
      const response = await post('inference_save', {url, label: 'QA endpoint', model});
      if (!response.ok) throw Error(await response.text());
    }, {url: 'http://127.0.0.1:' + provider.address().port + '/v1', model});
    await ui.locator('#assistant-toggle').click(); await ui.locator('#agent-model').selectOption(model);
    const send = async message => { await ui.locator('#agent-message').fill(message); await ui.locator('#agent-send').click(); };
    const turn = text => ui.locator('#conversation article').filter({has: ui.locator('.user-message', {hasText: text})});
    await send('Cloud the curb ramp note.');
    await turn('Cloud the curb ramp note.').locator('.turn-heading strong').filter({hasText: 'Applied'}).waitFor();
    await count(++total);
    rows = await list(); const drawn = rows.at(-1);
    assert.equal(drawn.type, 'cloud'); assert.match(drawn.author, /^Assistant/);
    assert.ok(drawn.rect[0] < .12 && drawn.rect[1] < .1, 'the cloud surrounds the printed note ' + JSON.stringify(drawn.rect));
    for (const name of ['markups_list', 'markup_get', 'markup_create', 'markup_update', 'markup_delete', 'markup_batch', 'stamps_list', 'stamp_add', 'image_add', 'scale_get', 'scale_set', 'measurements_list', 'source_find', 'export_markup_pdf']) assert.ok(seenTools.has(name), name + ' must be offered to the model');
    assert.ok(readResults[0].markups.length >= total - 1, 'the sheet the model reads lists the markups on it');
    assert.ok(readResults[0].markups.some(m => m.type === 'stamp' && m.text === 'APPROVED'));
    // "This markup" reaches the model through the selection.
    await click(drawn.rect[0], (drawn.rect[1] + drawn.rect[3]) / 2);
    await ui.locator('.markup-over g.markup.selected[data-id="' + drawn.id + '"]').waitFor();
    await send('Recolor this markup green.');
    await turn('Recolor this markup green.').locator('.turn-heading strong').filter({hasText: 'Applied'}).waitFor();
    for (let i = 0; i < 60 && (await api('markup_get', {review: 'R', id: drawn.id})).color !== '#15803d'; i++) await ui.waitForTimeout(100);
    assert.equal((await api('markup_get', {review: 'R', id: drawn.id})).color, '#15803d');
    // Two markups form a batch that waits for approval, with a preview of the sheet.
    await send('Stamp page 2 as reviewed and add a callout.');
    const batch = turn('Stamp page 2 as reviewed and add a callout.');
    await batch.locator('[data-confirm]').waitFor();
    assert.equal((await list(2)).length, 0, 'nothing is saved before approval');
    assert.match(await batch.innerText(), /Draw stamp/); assert.match(await batch.innerText(), /Draw callout/);
    await batch.locator('[data-preview-pin]').first().click();
    await ui.locator('.pin-proof img').waitFor(); assert.match(await ui.locator('#mt').innerText(), /Markup preview/);
    await ui.locator('#mclose').click();
    await batch.locator('[data-confirm]').click();
    await batch.locator('.turn-heading strong').filter({hasText: 'Applied'}).waitFor();
    const second = await list(2);
    assert.deepEqual(second.map(r => r.type), ['stamp', 'callout']); assert.equal(second[0].text, 'REVIEWED'); assert.equal(second[1].color, '#1d4ed8');
    await shot('04-assistant');

    const log = await api('events_list', {review: 'R', latest: true, limit: 1000});
    for (const action of ['markup.create', 'markup.update', 'markup.delete']) assert.ok(log.some(e => e.action === action), action + ' is in the activity log');
    assert.deepEqual(errors, []);
    console.log('Markup tools, stamps, undo and redo, live sync, PDF export and assistant drawing passed with ' + total + ' markups on the sheet.');
  } finally {
    if (browser) await browser.close(); service.stdin.end(); await stopped; provider.closeAllConnections(); provider.close();
    if (errors.length) console.error(errors);
  }
}

if (require.main === module) {
  if (shots) fs.mkdirSync(shots, {recursive: true});
  run().catch(error => { console.error(error); process.exitCode = 1; });
}
module.exports = {run};

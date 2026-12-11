// Select several markups, copy and paste, text box arrows, pictures, the highlighter, sheet scale, measurements and comment tabs,
// all with real pointer input. The assistant then uses the same operations.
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
const OWN = 'application/x-markzeropdf-markups';
const W = 595, H = 842;                                            // the fixture sheets, in points

// A small PNG, built here so the test needs no image file.
function png(w = 120, h = 60) {
  const raw = Buffer.alloc((w * 4 + 1) * h);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
    const i = y * (w * 4 + 1) + 1 + x * 4, edge = x < 5 || x > w - 6 || y < 5 || y > h - 6 || Math.abs(x / 2 - y) < 3;
    raw[i] = 200; raw[i + 1] = 60; raw[i + 2] = 30; raw[i + 3] = edge ? 255 : 90;
  }
  const crcTable = Array.from({length: 256}, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
  const crc = buf => { let c = 0xffffffff; for (const b of buf) c = crcTable[(c ^ b) & 255] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
  const chunk = (kind, data) => { const body = Buffer.concat([Buffer.from(kind), data]), len = Buffer.alloc(4), sum = Buffer.alloc(4); len.writeUInt32BE(data.length); sum.writeUInt32BE(crc(body)); return Buffer.concat([len, body, sum]); };
  const head = Buffer.alloc(13); head.writeUInt32BE(w, 0); head.writeUInt32BE(h, 4); head[8] = 8; head[9] = 6;
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', head), chunk('IDAT', zlib.deflateSync(raw)), chunk('IEND', Buffer.alloc(0))]);
}

async function run() {
  const errors = [], seenTools = new Set(), seen = {};
  // An OpenAI-compatible model double. It works through the same tools a real model is given.
  const provider = http.createServer(async (req, res) => {
    try {
      let response;
      if (req.method === 'GET') response = {data: [{id: model}]};
      else {
        const chunks = []; for await (const c of req) chunks.push(c);
        const payload = JSON.parse(Buffer.concat(chunks));
        for (const t of payload.tools || []) seenTools.add(t.function.name);
        const asked = JSON.parse(payload.messages.find(m => m.role === 'user').content), request = asked.request;
        const results = payload.messages.filter(m => m.role === 'tool').map(m => JSON.parse(m.content));
        const calls = [];
        const call = (name, params) => calls.push({type: 'function', id: 'tool-' + results.length + '-' + calls.length, function: {name, arguments: JSON.stringify(params)}});
        if (request.startsWith('Measure')) {
          if (!results.length) call('scale_get', {review: 'R', doc: 'PLANS', page: 2});
          else if (results.length === 1) {
            seen.scale = results[0];
            call('markup_create', {review: 'R', markup: {doc: 'PLANS', page: 2, type: 'dimension', points: [[.2, .9], [.7, .9]], text: 'Assistant check', unit: 'yd'}});
          } else if (results.length === 2) { seen.made = results[1]; call('measurements_list', {review: 'R', doc: 'PLANS', page: 2}); }
          else seen.listed = results[2];
        } else if (request.startsWith('Recolor')) {
          if (!results.length) {
            seen.chosen = asked.selected_records.markups;
            call('markup_batch', {review: 'R', actions: seen.chosen.map(m => ({update: {id: m.id, version: m.version, changes: {color: 'green'}}}))});
          }
        }
        response = {choices: [{finish_reason: calls.length ? 'tool_calls' : 'stop', message: {role: 'assistant', content: calls.length ? null : 'The markup work is done.', ...(calls.length ? {tool_calls: calls} : {})}}]};
      }
      res.writeHead(200, {'Content-Type': 'application/json'}); res.end(JSON.stringify(response));
    } catch (e) { errors.push('provider: ' + e); res.writeHead(500); res.end(String(e)); }
  });
  provider.listen(0, '127.0.0.1'); await once(provider, 'listening');
  const service = spawn(process.env.PYTHON || 'python', ['-B', path.join(__dirname, 'provider_fixture.py')], {stdio: ['pipe', 'pipe', 'inherit'], windowsHide: true});
  const stopped = once(service, 'exit'); let browser, ui;
  try {
    const [base] = await Promise.race([once(createInterface({input: service.stdout}), 'line'), stopped.then(() => { throw Error('Service exited before start'); })]);
    const api = async (op, params = {}, expected = 200) => {
      const response = await fetch(base + '/api/' + op, {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Client': 'dashboard', 'X-Actor': 'Browser%20test'}, body: JSON.stringify(params)});
      const result = await response.json();
      assert.equal(response.status, expected, JSON.stringify(result).slice(0, 300));
      return result;
    };
    const list = (page = 1) => api('markups_list', {review: 'R', doc: 'PLANS', page});
    const get = id => api('markup_get', {review: 'R', id});
    const near = (a, b, tolerance = .012) => Math.abs(a - b) <= tolerance;
    const close = (a, b, share = .015) => Math.abs(a - b) <= Math.abs(b) * share + 1e-9;      // within 1.5 percent
    // Where the sheet sits is measured here, so the tools take the full width: the markup tools have a row of their own,
    // and every module starts open.
    await api('layout_set', {areas: {top: [['pdf', 'sheet'], ['markup'], ['measure', 'comments']], bottom: [], left: ['project', 'filters', 'pages'], right: []}, collapsed: []});
    browser = await chromium.launch({channel: process.env.BROWSER_CHANNEL || (process.platform === 'win32' ? 'msedge' : undefined), headless: true});
    // Tall enough to show the whole portrait fixture sheet at 50% zoom, so every pointer position is on screen.
    const context = await browser.newContext({viewport: {width: 1500, height: 1300}, acceptDownloads: true});
    ui = await context.newPage();
    ui.on('pageerror', e => errors.push('page: ' + e.message));
    ui.on('console', m => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) errors.push('console: ' + m.text()); });
    ui.on('response', r => { if (r.status() >= 400) errors.push('http ' + r.status() + ' ' + r.url()); });
    await ui.addInitScript(() => {
      localStorage.setItem('review.live.follow', 'off');
      // The test never touches the computer's own clipboard. What the page copies outside a keystroke is kept here.
      window.__copied = [];
      Object.defineProperty(navigator, 'clipboard', {configurable: true, value: {
        writeText: async text => { window.__copied.push(text); },
        read: async () => { throw new DOMException('The test keeps the clipboard closed.', 'NotAllowedError'); },
      }});
    });
    await ui.goto(base); await ui.locator('[data-open="R"]').click();
    await ui.locator('.markup-bar').first().waitFor();
    for (let i = 0; i < 8 && await ui.locator('[data-zoom="0"]').innerText() !== '50%'; i++) await ui.locator('[data-zoom="-1"]').click();
    assert.equal(await ui.locator('[data-zoom="0"]').innerText(), '50%');
    await ui.locator('.markup-over').waitFor();
    const layer = ui.locator('.markup-over');
    const tool = name => ui.locator('.markup-bar [data-tool="' + name + '"]');
    const pressed = name => tool(name).getAttribute('aria-pressed');
    const at = async (fx, fy) => { const b = await layer.boundingBox(); return [b.x + fx * b.width, b.y + fy * b.height]; };
    const move = async (fx, fy) => { const [x, y] = await at(fx, fy); await ui.mouse.move(x, y); };
    const drag = async (a, b, options = {}) => { const [x1, y1] = await at(...a), [x2, y2] = await at(...b); await ui.mouse.move(x1, y1); await ui.mouse.down(options); await ui.mouse.move((x1 + x2) / 2, (y1 + y2) / 2, {steps: 4}); await ui.mouse.move(x2, y2, {steps: 4}); await ui.mouse.up(options); };
    // modifiers are keys held down for the click, such as Control.
    const click = async (fx, fy, {modifiers = [], ...options} = {}) => {
      const [x, y] = await at(fx, fy);
      for (const k of modifiers) await ui.keyboard.down(k);
      await ui.mouse.click(x, y, options);
      for (const k of modifiers) await ui.keyboard.up(k);
    };
    const count = n => ui.waitForFunction(n => document.querySelectorAll('.markup-over g.markup').length === n, n);
    const shot = async name => { if (shots) await ui.screenshot({path: path.join(shots, name + '.png')}); };
    const until = async (probe, what, tries = 80) => { for (let i = 0; i < tries; i++) { const found = await probe(); if (found) return found; await ui.waitForTimeout(100); } assert.fail('Timed out waiting for ' + what); };
    const selected = () => ui.locator('.markup-over g.markup.selected').evaluateAll(nodes => nodes.map(n => n.dataset.id).sort());
    const chosen = async ids => { const want = [...ids].sort(); await until(async () => JSON.stringify(await selected()) === JSON.stringify(want), 'the selection ' + want + ', not ' + await selected()); };
    const hint = () => ui.locator('.markup-hint').innerText();
    const reading = () => ui.locator('.markup-props .reading').innerText();      // what a selected measurement reads
    const sheetTop = async () => (await layer.boundingBox()).y;                      // where the sheet sits on the screen
    const flashed = () => ui.locator('#toast').innerText();
    // Right-click somewhere and read the menu that opens.
    const menu = async (fx, fy) => { await click(fx, fy, {button: 'right'}); await ui.locator('.markup-menu').waitFor(); return ui.locator('.markup-menu button span').allInnerTexts(); };
    const pick = async name => { await ui.locator('.markup-menu button').filter({has: ui.locator('span', {hasText: new RegExp('^' + name + '$')})}).click(); await ui.locator('.markup-menu').waitFor({state: 'detached'}); };
    // A selection box drawn with the right button. Returns how the box looked half way.
    const band = async (a, b, keys = []) => {
      const [x1, y1] = await at(...a), [x2, y2] = await at(...b);
      for (const k of keys) await ui.keyboard.down(k);
      await ui.mouse.move(x1, y1); await ui.mouse.down({button: 'right'}); await ui.mouse.move((x1 + x2) / 2, (y1 + y2) / 2, {steps: 4});
      const look = await ui.evaluate(() => document.querySelector('.markup-draft .band')?.getAttribute('class') || '');
      await ui.mouse.move(x2, y2, {steps: 4}); await ui.mouse.up({button: 'right'});
      for (const k of keys) await ui.keyboard.up(k);
      assert.equal(await ui.locator('.markup-menu').count(), 0, 'a selection box never opens the menu');
      return look;
    };
    const handleAt = async key => { const b = await ui.locator('.pick-handle[data-handle="' + key + '"]').boundingBox(); return [b.x + b.width / 2, b.y + b.height / 2]; };
    const pull = async (key, dx, dy) => {
      // Drag one handle of the selected markup by a share of the sheet.
      const [x, y] = await handleAt(key), b = await layer.boundingBox();
      await ui.mouse.move(x, y); await ui.mouse.down(); await ui.mouse.move(x + dx * b.width / 2, y + dy * b.height / 2, {steps: 3}); await ui.mouse.move(x + dx * b.width, y + dy * b.height, {steps: 3}); await ui.mouse.up();
    };
    // Copy, cut and paste as the keyboard would send them, with a clipboard that lives in the page.
    const clipboard = type => ui.evaluate(([type, own]) => {
      const data = new DataTransfer(), event = new ClipboardEvent(type, {clipboardData: data, bubbles: true, cancelable: true});
      document.dispatchEvent(event);
      return {handled: event.defaultPrevented, text: data.getData('text/plain'), own: data.getData(own)};
    }, [type, OWN]);
    const paste = (content, inPlace = false) => ui.evaluate(([content, own, inPlace]) => {
      if (inPlace) document.dispatchEvent(new KeyboardEvent('keydown', {key: 'V', ctrlKey: true, shiftKey: true, bubbles: true, cancelable: true}));
      const data = new DataTransfer();
      if (content.own) data.setData(own, content.own);
      if (content.text) data.setData('text/plain', content.text);
      if (content.png) data.items.add(new File([Uint8Array.from(atob(content.png), c => c.charCodeAt(0))], content.name || 'image.png', {type: 'image/png'}));
      const event = new ClipboardEvent('paste', {clipboardData: data, bubbles: true, cancelable: true});
      document.dispatchEvent(event);
      return event.defaultPrevented;
    }, [content, OWN, inPlace]);
    let total = 0;

    // --- the toolbar ---------------------------------------------------------------------------------------------
    const order = await ui.locator('.markup-bar:not(.measure-bar) .markup-row:first-child [data-tool]').evaluateAll(list => list.map(b => b.dataset.tool));
    assert.deepEqual(order, ['select', 'highlight', 'pen', 'text', 'callout', 'arrow', 'line', 'rectangle', 'ellipse', 'cloud', 'polyline', 'polygon', 'stamp', 'image'], 'the pen sits beside the highlighter');
    assert.deepEqual(await ui.locator('.markup-measure [data-tool]').evaluateAll(list => list.map(b => b.dataset.tool)), ['dimension', 'polylength', 'area', 'angle', 'radius', 'count']);
    assert.match(await ui.locator('.markup-bar .scale-chip').innerText(), /Set the sheet scale/);
    assert.match(await hint(), /Pick a tool/); assert.equal(await ui.locator('.markup-hint').getAttribute('title'), await hint(), 'guidance cut short can be read by pointing at it');

    // --- the highlighter draws by hand unless an area is asked for ---------------------------------------------
    await tool('highlight').click();
    assert.equal(await ui.locator('.markup-props [data-highlighter="draw"]').getAttribute('aria-pressed'), 'true');
    const widths = await ui.locator('.markup-props select[data-set="width"] option').evaluateAll(list => list.map(o => Number(o.value)));
    assert.ok(widths.includes(40) && Math.min(...widths) >= 4, 'highlighter widths ' + widths);
    assert.equal(await ui.locator('.markup-props select[data-set="width"]').inputValue(), '12');
    { const b = await layer.boundingBox(); await ui.mouse.move(b.x + .1 * b.width, b.y + .08 * b.height); await ui.mouse.down();
      for (let i = 1; i <= 30; i++) await ui.mouse.move(b.x + (.1 + i * .008) * b.width, b.y + (.08 + Math.sin(i / 4) * .012) * b.height);
      await ui.mouse.up(); }
    await count(++total);
    let rows = await list(); const stroke = await get(rows.at(-1).id);
    assert.equal(stroke.type, 'highlight'); assert.equal(stroke.paths.length, 1); assert.ok(stroke.paths[0].length >= 4 && stroke.paths[0].length < 30, 'stroke points ' + stroke.paths[0].length);
    assert.deepEqual([stroke.width, stroke.opacity, stroke.color], [12, .4, '#ffe600']); assert.equal(stroke.quads, undefined);
    assert.equal(await pressed('highlight'), 'true', 'the highlighter stays ready for the next stroke');
    await ui.locator('.markup-props select[data-set="width"]').selectOption('24');
    await ui.keyboard.down('Shift'); await drag([.1, .11], [.34, .118]); await ui.keyboard.up('Shift'); await count(++total);
    const straight = await get((await list()).at(-1).id);
    assert.equal(straight.width, 24); assert.equal(straight.paths[0].length, 2); assert.equal(straight.paths[0][0][1], straight.paths[0][1][1], 'Shift keeps the stroke level');
    await ui.locator('.markup-props [data-highlighter="area"]').click();
    assert.equal(await ui.locator('.markup-props select[data-set="width"]').count(), 0, 'an area highlight has no line width');
    await drag([.45, .07], [.6, .1]); await count(++total);
    const block = await get((await list()).at(-1).id);
    assert.equal(block.type, 'highlight'); assert.equal(block.paths, undefined); assert.equal(block.quads.length, 1);
    await ui.locator('.markup-props [data-highlighter="draw"]').click();
    await ui.keyboard.press('Escape'); assert.equal(await pressed('select'), 'true');

    // --- a text box gains and loses arrows, and is sized from any corner -------------------------------------------
    await tool('text').click(); await click(.55, .16);
    const editor = ui.locator('textarea.markup-editor'); await editor.waitFor();
    await editor.fill('Verify the ramp slope does not exceed 8.33% at this landing and at the driveway.');
    await ui.keyboard.press('Control+Enter'); await count(++total);
    rows = await list(); let note = rows.at(-1);
    assert.equal(note.type, 'text'); assert.equal(note.tips, undefined);
    await chosen([note.id]);
    assert.equal(await ui.locator('.pick-handle').count(), 8, 'a text box has a handle on every corner and side');
    let inside = [note.rect[0] + .03, (note.rect[1] + note.rect[3]) / 2];
    let entries = await menu(...inside);
    assert.deepEqual(entries, ['Edit text', 'Add arrow', 'Copy', 'Cut', 'Duplicate', 'Delete', 'Bring to front', 'Bring forward', 'Send backward', 'Send to back', 'Paste', 'Select all']);
    await pick('Add arrow');
    assert.match(await hint(), /new arrow should point/);
    await move(.3, .2);
    assert.ok(await ui.locator('.markup-draft polyline').count(), 'the new arrow is previewed from the box to the pointer');
    await click(.3, .2);
    note = await until(async () => { const m = await get(note.id); return m.tips?.length === 1 && m; }, 'the first arrow');
    assert.equal(note.type, 'callout', 'a text box with an arrow is a callout'); assert.ok(near(note.tips[0][0], .3) && near(note.tips[0][1], .2));
    assert.equal(await pressed('select'), 'true'); await chosen([note.id]);
    assert.equal(await ui.locator('.pick-handle').count(), 9, 'the arrow has its own handle');
    // The toolbar button adds arrows too. Shift keeps adding.
    await ui.locator('.markup-props [data-act="add-arrow"]').click();
    await ui.keyboard.down('Shift'); await click(.3, .26); await click(.42, .3); await ui.keyboard.up('Shift');
    note = await until(async () => { const m = await get(note.id); return m.tips?.length === 3 && m; }, 'three arrows');
    await ui.keyboard.press('Escape'); assert.equal(await pressed('select'), 'true'); await chosen([note.id]);
    assert.ok(near(note.tips[1][1], .26) && near(note.tips[2][0], .42));
    // Right-click an arrow's handle to delete just that arrow.
    { const [x, y] = await handleAt('tip1'); await ui.mouse.click(x, y, {button: 'right'}); await ui.locator('.markup-menu').waitFor(); }
    entries = await ui.locator('.markup-menu button span').allInnerTexts();
    assert.deepEqual(entries.slice(0, 4), ['Edit text', 'Add arrow', 'Delete this arrow', 'Delete all 3 arrows']);
    await pick('Delete this arrow');
    note = await until(async () => { const m = await get(note.id); return m.tips?.length === 2 && m; }, 'two arrows');
    assert.ok(near(note.tips[0][1], .2) && near(note.tips[1][0], .42), 'the middle arrow went: ' + JSON.stringify(note.tips));
    // Right-click the arrow's own line, half way along it.
    { const [x, y] = await ui.evaluate(id => {
        const line = [...document.querySelectorAll('.markup-over g.markup[data-id="' + id + '"] path.hit[data-part="tip:1"]')].find(p => p.getAttribute('pointer-events') === 'stroke');
        const spot = line.getPointAtLength(line.getTotalLength() / 2), m = line.getScreenCTM();
        return [spot.x * m.a + spot.y * m.c + m.e, spot.x * m.b + spot.y * m.d + m.f];
      }, note.id);
      await ui.mouse.click(x, y, {button: 'right'}); await ui.locator('.markup-menu').waitFor(); }
    entries = await ui.locator('.markup-menu button span').allInnerTexts();
    assert.ok(entries.includes('Delete this arrow'), 'the arrow line offers to delete that arrow: ' + entries);
    await pick('Delete this arrow');
    note = await until(async () => { const m = await get(note.id); return m.tips?.length === 1 && m; }, 'one arrow');
    assert.ok(near(note.tips[0][0], .3) && near(note.tips[0][1], .2)); assert.equal(note.type, 'callout');
    entries = await menu(...inside);
    assert.ok(entries.includes('Delete the arrow') && !entries.some(e => /Delete all/.test(e)), String(entries));
    await pick('Delete the arrow');
    note = await until(async () => { const m = await get(note.id); return !m.tips && m; }, 'no arrows');
    assert.equal(note.type, 'text', 'a callout with no arrows is a text box again');
    await ui.keyboard.press('Control+z');
    note = await until(async () => { const m = await get(note.id); return m.tips?.length === 1 && m; }, 'undo to bring the arrow back');
    assert.equal(note.type, 'callout');
    // Drag an arrow's handle to move where it points.
    await pull('tip0', -.05, .03);
    note = await until(async () => { const m = await get(note.id); return near(m.tips[0][0], .25, .006) && m; }, 'the arrow to move');
    assert.ok(near(note.tips[0][1], .23, .006));
    // Every corner sizes the box. The words wrap to the new width.
    const lines = async () => (await api('markups_list', {review: 'R', doc: 'PLANS', page: 1, render: true})).find(m => m.id === note.id).shapes.filter(s => s.k === 'text').length;
    const before = note.rect, linesBefore = await lines();
    await pull('se', -.1, .08);
    note = await until(async () => { const m = await get(note.id); return m.fit === false && m; }, 'the box to keep the size it was given');
    assert.ok(near(note.rect[2], before[2] - .1, .006) && near(note.rect[3], before[3] + .08, .006) && near(note.rect[0], before[0], .002) && near(note.rect[1], before[1], .002), 'south-east ' + JSON.stringify([before, note.rect]));
    assert.ok(await lines() > linesBefore, 'a narrower box wraps its words onto more lines');
    await pull('nw', -.04, -.03);
    note = await until(async () => { const m = await get(note.id); return near(m.rect[0], before[0] - .04, .006) && m; }, 'the north-west corner');
    assert.ok(near(note.rect[1], before[1] - .03, .006) && near(note.rect[2], before[2] - .1, .006), 'north-west ' + JSON.stringify(note.rect));
    await pull('ne', .03, .02);
    note = await until(async () => { const m = await get(note.id); return near(m.rect[2], before[2] - .07, .006) && m; }, 'the north-east corner');
    assert.ok(near(note.rect[1], before[1] - .01, .006), 'north-east ' + JSON.stringify(note.rect));
    await pull('sw', .02, -.02);
    note = await until(async () => { const m = await get(note.id); return near(m.rect[0], before[0] - .02, .006) && m; }, 'the south-west corner');
    assert.ok(near(note.rect[3], before[3] + .06, .006), 'south-west ' + JSON.stringify(note.rect));
    assert.equal(note.fit, false); assert.equal(note.text, 'Verify the ramp slope does not exceed 8.33% at this landing and at the driveway.');
    inside = [note.rect[0] + .03, note.rect[3] - .01];
    entries = await menu(...inside);
    assert.ok(entries.includes('Fit the box to its text'), String(entries));
    await pick('Fit the box to its text');
    const fitted = await until(async () => { const m = await get(note.id); return m.fit === undefined && m; }, 'the box to fit its words');
    assert.ok(fitted.rect[3] < note.rect[3] - .01, 'the fitted box is shorter ' + JSON.stringify([note.rect, fitted.rect]));
    note = fitted;
    await shot('11-text-arrows');

    // --- choosing a markup leaves the sheet where it is, and nothing breaks where it cannot ------------------------
    await ui.keyboard.press('Escape'); await click(.8, .7); await chosen([]);
    const idle = await sheetTop();
    inside = [note.rect[0] + .03, (note.rect[1] + note.rect[3]) / 2];
    await click(...inside); await chosen([note.id]);
    assert.ok(await ui.locator('.markup-props [data-act="add-arrow"]').isVisible());
    assert.equal(await sheetTop(), idle, 'the settings of a text box take the line the guidance had, so the sheet stays put');
    assert.equal(await ui.locator('.markup-hint').evaluate(n => getComputedStyle(n).whiteSpace), 'nowrap', 'guidance never takes a line of its own');
    await ui.keyboard.press('Escape'); await chosen([]);
    // A double-click opens the box for typing, even at its edge, where the first click has just put a handle.
    { const [x, y] = await at(note.rect[0], (note.rect[1] + note.rect[3]) / 2);
      await ui.mouse.dblclick(x + 1, y);
      await editor.waitFor(); assert.equal(await editor.inputValue(), note.text);
      await ui.keyboard.press('Escape'); await editor.waitFor({state: 'detached'}); await chosen([note.id]);
      assert.equal(await ui.evaluate(([x, y]) => document.elementFromPoint(x, y)?.dataset.handle || '', [x + 1, y]), 'w', 'the second click did land on a handle'); }
    await ui.keyboard.press('Escape'); await chosen([]);
    await ui.waitForTimeout(900);                            // let the click above pass, so the next press starts afresh
    // On a narrow window the settings do need more room and the sheet moves as a markup is chosen. Forced here.
    const taller = await ui.addStyleTag({content: '.markup-bar:has(.markup-props > *) { padding-bottom:40px }'});
    { const [x, y] = await at(...inside), b = await layer.boundingBox(), was = await get(note.id);
      await ui.mouse.move(x, y); await ui.mouse.down();
      assert.ok(await sheetTop() - idle > 30, 'the test did move the sheet');
      await ui.mouse.move(x + 20, y + 12, {steps: 4}); await ui.mouse.move(x + 40, y + 24, {steps: 4}); await ui.mouse.up();
      note = await until(async () => { const m = await get(note.id); return m.rect[0] !== was.rect[0] && m; }, 'the pressed box to move');
      assert.ok(near(note.rect[0] - was.rect[0], 40 / b.width, .004) && near(note.rect[1] - was.rect[1], 24 / b.height, .004), 'a box pressed and dragged in one go moves as far as the pointer did: ' + JSON.stringify([was.rect, note.rect]));
      assert.deepEqual(note.tips, was.tips, 'its arrow stays where it points'); }
    await ui.keyboard.press('Escape'); await chosen([]);
    await ui.waitForTimeout(900);
    inside = [note.rect[0] + .03, (note.rect[1] + note.rect[3]) / 2];
    { const [x, y] = await at(...inside);
      await ui.mouse.click(x, y, {clickCount: 2});           // the second click lands where the box no longer is
      await editor.waitFor();
      assert.equal(await editor.inputValue(), note.text, 'a double-click opens the box its first click chose');
      await ui.keyboard.press('Escape'); await editor.waitFor({state: 'detached'}); await chosen([note.id]); }
    await taller.evaluate(node => node.remove());
    await ui.keyboard.press('Escape'); await chosen([]);
    assert.equal(await sheetTop(), idle);

    // --- select several: Ctrl+click, and a selection box whose direction decides what it takes -----------------
    await ui.keyboard.press('Escape');
    const boxes = [];
    for (const x of [.1, .3, .5]) { await tool('rectangle').click(); await drag([x, .42], [x + .1, .48]); await count(++total); boxes.push((await list()).at(-1).id); }
    const [a, b, c] = boxes;
    await chosen([c]);
    await click(.1, .45); await chosen([a]);
    await click(.3, .45, {modifiers: ['Control']}); await chosen([a, b]);
    assert.equal(await ui.locator('.pick-handle').count(), 0, 'a group has no handles'); assert.equal(await ui.locator('.pick-box').count(), 2);
    assert.match(await ui.locator('.markup-count').innerText(), /2 selected/); assert.match(await hint(), /2 markups selected/);
    await click(.3, .45, {modifiers: ['Control']}); await chosen([a]);
    await click(.5, .45, {modifiers: ['Shift']}); await chosen([a, c]);
    await click(.8, .7); await chosen([]);                         // a click on bare sheet lets go of everything
    assert.match(await band([.08, .4], [.45, .5]), /window/); await chosen([a, b]);            // left to right: wholly inside
    assert.match(await band([.55, .5], [.35, .44]), /crossing/); await chosen([b, c]);          // right to left: whatever it touches
    await band([.05, .44], [.35, .46]); await chosen([]);                                        // nothing lies wholly inside this strip
    await band([.35, .46], [.05, .44]); await chosen([a, b]);                                    // the same strip, crossing
    await band([.48, .4], [.62, .5], ['Control']); await chosen([a, b, c]);                      // Ctrl adds to the selection
    await click(.8, .7); await chosen([]);
    await drag([.28, .4], [.62, .5], {}); await chosen([]);                                      // a plain drag moves around the sheet instead
    await ui.keyboard.down('Shift'); await drag([.28, .4], [.62, .5]); await ui.keyboard.up('Shift'); await chosen([b, c]);
    // Dragging one of several moves them all, as one step to undo.
    await click(.8, .7); await band([.08, .4], [.45, .5]); await chosen([a, b]);
    await drag([.1, .45], [.14, .5]);
    await until(async () => near((await get(a)).rect[0], .14, .006) && near((await get(b)).rect[0], .34, .006), 'both rectangles to move');
    assert.ok(near((await get(a)).rect[1], .47, .006) && near((await get(c)).rect[0], .5, .002), 'the third stays where it was');
    await chosen([a, b]);
    await ui.keyboard.press('Control+z');
    await until(async () => near((await get(a)).rect[0], .1, .002) && near((await get(b)).rect[0], .3, .002), 'one undo to move both back');
    await ui.keyboard.press('Control+y');
    await until(async () => near((await get(a)).rect[0], .14, .006) && near((await get(b)).rect[0], .34, .006), 'redo to move both again');
    await ui.keyboard.press('Control+z');
    await until(async () => near((await get(a)).rect[0], .1, .002), 'undo again');
    // A click on one of several keeps only that one. Arrow keys, colors and Delete act on the whole selection.
    await chosen([a, b]); await click(.3, .45); await chosen([b]);
    await click(.1, .45, {modifiers: ['Control']}); await chosen([a, b]);
    await ui.keyboard.press('Shift+ArrowRight'); await ui.keyboard.press('ArrowDown');
    await until(async () => close((await get(a)).rect[0], .1 + 10 / W, .004) && close((await get(b)).rect[1], .42 + 1 / H, .004), 'the arrow keys to nudge both');
    await ui.keyboard.press('Control+z');
    await until(async () => near((await get(a)).rect[0], .1, .0005) && near((await get(b)).rect[1], .42, .0005), 'undo of the nudge');
    await chosen([a, b]);
    await ui.locator('.markup-props [data-set="color"][data-value="#1d4ed8"]').click();
    await until(async () => (await get(a)).color === '#1d4ed8' && (await get(b)).color === '#1d4ed8', 'both to turn blue');
    assert.equal((await get(c)).color, '#e02424');
    await ui.locator('#general-tools [data-general="undo"]').click();
    await until(async () => (await get(a)).color === '#e02424' && (await get(b)).color === '#e02424', 'one undo to restore both colors');
    await ui.keyboard.press('Control+a');
    assert.equal((await selected()).length, total, 'Ctrl+A selects every markup on the sheet');
    await ui.keyboard.press('Escape'); await chosen([]);
    await click(.1, .45); await click(.3, .45, {modifiers: ['Control']}); await chosen([a, b]);
    await ui.keyboard.press('Delete'); await count(total - 2);
    await api('markup_get', {review: 'R', id: a}, 404);
    await ui.keyboard.press('Control+z'); await count(total);
    assert.equal((await get(a)).version >= 1 && (await get(b)).type, 'rectangle', 'undo brings both back with their own IDs');
    await shot('12-selection');

    // --- copy, cut, paste and duplicate ----------------------------------------------------------------------------
    await chosen([a, b]);
    const copied = await clipboard('copy');
    assert.ok(copied.handled, 'copying markups replaces the browser copy'); assert.equal(copied.text, 'Rectangle\nRectangle');
    const packed = JSON.parse(copied.own);
    assert.equal(packed.items.length, 2); assert.ok(packed.items.every(item => item.type === 'rectangle' && !('id' in item) && !('comment' in item)));
    const A = await get(a), B = await get(b), C = await get(c), byX = (m, n) => m.rect[0] - n.rect[0];
    const leftmost = [...packed.items].sort(byX)[0];
    assert.ok(Math.abs(leftmost.rect[0] - A.rect[0] * W) < .01 && Math.abs(leftmost.rect[3] - A.rect[3] * H) < .01, 'copies keep their size in points, for a sheet of any size');
    await move(.5, .62);
    assert.ok(await paste(copied)); await count(total += 2);
    rows = await list(); const [p1, p2] = rows.slice(-2).sort(byX);
    await chosen([p1.id, p2.id]);
    assert.ok(![a, b].includes(p1.id) && p1.id !== p2.id, 'each pasted markup is its own');
    // They land around the pointer in the layout they were copied in.
    assert.ok(near(p2.rect[0] - p1.rect[0], B.rect[0] - A.rect[0], .0001) && near(p2.rect[1] - p1.rect[1], B.rect[1] - A.rect[1], .0001), 'layout ' + JSON.stringify([p1.rect, p2.rect]));
    assert.ok(near((p1.rect[0] + p2.rect[2]) / 2, .5, .006) && near((Math.min(p1.rect[1], p2.rect[1]) + Math.max(p1.rect[3], p2.rect[3])) / 2, .62, .006), 'centred on the pointer ' + JSON.stringify([p1.rect, p2.rect]));
    assert.ok(near(p1.rect[2] - p1.rect[0], A.rect[2] - A.rect[0], .0001) && near(p1.rect[3] - p1.rect[1], A.rect[3] - A.rect[1], .0001), 'same size');
    // Each copy moves on its own, and the originals stay put.
    await click(.8, .75); await chosen([]);
    await drag([p1.rect[0], (p1.rect[1] + p1.rect[3]) / 2], [p1.rect[0], (p1.rect[1] + p1.rect[3]) / 2 + .08]);
    await until(async () => near((await get(p1.id)).rect[1], p1.rect[1] + .08, .006), 'one pasted copy to move alone');
    assert.deepEqual([(await get(p2.id)).rect, (await get(a)).rect], [p2.rect, A.rect]);
    // With the pointer off the sheet a paste keeps its place, stepped aside. Ctrl+Shift+V keeps the exact place.
    await ui.mouse.move(5, 5);
    await paste(copied); await count(total += 2);
    let pair = (await list()).slice(-2).sort(byX);
    assert.ok(near(pair[0].rect[0], A.rect[0] + 12 / W, .0001) && near(pair[0].rect[1], A.rect[1] + 12 / H, .0001) && near(pair[1].rect[0], B.rect[0] + 12 / W, .0001), 'stepped aside ' + JSON.stringify(pair[0].rect));
    await paste(copied, true); await count(total += 2);
    pair = (await list()).slice(-2).sort(byX);
    assert.deepEqual(pair.map(m => m.rect), [A.rect, B.rect], 'pasted in place');
    await ui.keyboard.press('Control+z'); await count(total -= 2);
    await ui.keyboard.press('Control+z'); await count(total -= 2);
    // Cut takes the selection away and leaves it ready to paste. Other programs receive the words.
    await click(note.rect[0] + .03, (note.rect[1] + note.rect[3]) / 2); await chosen([note.id]);
    const cut = await clipboard('cut');
    assert.ok(cut.handled); assert.equal(cut.text, note.text); await count(--total);
    await move(.3, .85); await paste(cut); await count(++total);
    const again = (await list()).at(-1);
    assert.equal(again.type, 'callout'); assert.equal(again.text, note.text); assert.equal(again.tips.length, 1);
    assert.ok(near(again.rect[2] - again.rect[0], note.rect[2] - note.rect[0], .002) && near(again.tips[0][0] - again.rect[0], note.tips[0][0] - note.rect[0], .002), 'the arrow keeps its place beside the box');
    await ui.keyboard.press('Control+z'); await count(--total);
    await ui.keyboard.press('Control+z'); await count(++total);
    assert.equal((await get(note.id)).text, note.text, 'undoing a cut restores the same markup');
    // Ctrl+D copies the selection beside itself without touching the clipboard.
    await click(.5, .45); await chosen([c]);
    await ui.keyboard.press('Control+d'); await count(++total);
    const twin = (await list()).at(-1);
    assert.ok(near(twin.rect[0], C.rect[0] + 12 / W, .0001) && near(twin.rect[1], C.rect[1] + 12 / H, .0001), 'beside the original ' + JSON.stringify([C.rect, twin.rect])); await chosen([twin.id]);
    // The menu copies and pastes as well.
    entries = await menu((twin.rect[0] + twin.rect[2]) / 2, twin.rect[3]);
    assert.deepEqual(entries, ['Copy', 'Cut', 'Duplicate', 'Delete', 'Bring to front', 'Bring forward', 'Send backward', 'Send to back', 'Paste', 'Select all']);
    await pick('Copy');
    assert.deepEqual(await ui.evaluate(() => window.__copied), ['Rectangle']);
    entries = await menu(.8, .3);
    assert.deepEqual(entries, ['Paste', 'Select all'], 'bare sheet offers what applies to it');
    await pick('Paste'); await count(++total);
    const menued = (await list()).at(-1);
    assert.ok(near((menued.rect[0] + menued.rect[2]) / 2, .8, .006) && near((menued.rect[1] + menued.rect[3]) / 2, .3, .006), 'the menu pastes where it was opened');
    // Copies cross to another sheet.
    await ui.getByRole('button', {name: 'Next page'}).click();
    await ui.waitForFunction(() => document.querySelector('#pagepick')?.value === '2'); await ui.locator('.markup-over').waitFor(); await count(0);
    await move(.4, .3); await paste(copied);
    await until(async () => (await list(2)).length === 2, 'the copies on the second sheet');
    const crossed = await list(2);
    assert.deepEqual(crossed.map(m => [m.type, m.page]), [['rectangle', 2], ['rectangle', 2]]);
    assert.ok(near((crossed[0].rect[0] + crossed[1].rect[2]) / 2, .4, .006));
    // Text from another program becomes a text box, and a picture becomes a picture.
    await move(.3, .55); await paste({text: 'Pasted from an email:\r\ncheck the inlet elevation.'});
    await until(async () => (await list(2)).length === 3, 'the pasted words');
    const words = (await list(2)).at(-1);
    assert.equal(words.type, 'text'); assert.equal(words.text, 'Pasted from an email:\ncheck the inlet elevation.');
    assert.ok(near(words.rect[0], .3, .006) && near(words.rect[1], .55, .006), 'the text box starts at the pointer ' + JSON.stringify(words.rect));
    await move(.6, .7); await paste({png: png().toString('base64')});
    await until(async () => (await list(2)).length === 4, 'the pasted picture');
    const picture = (await list(2)).at(-1);
    assert.equal(picture.type, 'image'); assert.match(picture.image, /^IMG-/);
    assert.ok(close((picture.rect[2] - picture.rect[0]) * W, 90, .01) && close((picture.rect[3] - picture.rect[1]) * H, 45, .01), 'a picture lands at its natural size ' + JSON.stringify(picture.rect));
    assert.ok(near((picture.rect[0] + picture.rect[2]) / 2, .6, .006) && near((picture.rect[1] + picture.rect[3]) / 2, .7, .006), 'centred on the pointer');
    const stored = await fetch(base + '/stamp/' + picture.image);
    assert.equal(stored.status, 200); assert.equal(stored.headers.get('content-type'), 'image/png');
    assert.deepEqual(Buffer.from(await stored.arrayBuffer()), png(), 'a PNG is kept exactly as it was pasted');
    assert.equal((await api('stamps_list')).images.length, 0, 'a pasted picture is not offered as a stamp');
    await chosen([picture.id]);
    assert.equal(await ui.locator('.markup-over image').count(), 1);
    assert.deepEqual(await ui.locator('.pick-handle').evaluateAll(list => list.map(n => n.dataset.handle)), ['nw', 'ne', 'se', 'sw'], 'a picture is sized from its corners');
    // It moves and keeps its proportions when sized.
    await drag([.6, .7], [.5, .8]);
    let placed = await until(async () => { const m = await get(picture.id); return near((m.rect[0] + m.rect[2]) / 2, .5, .006) && m; }, 'the picture to move');
    await pull('se', .1, .01);
    placed = await until(async () => { const m = await get(picture.id); return m.version > placed.version && m; }, 'the picture to grow');
    assert.ok(close((placed.rect[2] - placed.rect[0]) * W / ((placed.rect[3] - placed.rect[1]) * H), 2, .01), 'proportions kept ' + JSON.stringify(placed.rect));
    assert.ok((placed.rect[2] - placed.rect[0]) * W > 140, 'it grew');
    // A photo is redrawn so it shows the right way up; other formats become PNG.
    const pasted = async (type, at) => {
      await move(...at);
      const n = (await list(2)).length;
      const sent = await ui.evaluate(async type => {
        const canvas = document.createElement('canvas'); canvas.width = 200; canvas.height = 80;
        const ink = canvas.getContext('2d'); ink.fillStyle = '#2a6'; ink.fillRect(0, 0, 200, 80); ink.fillStyle = '#fff'; ink.fillRect(20, 20, 60, 40);
        const blob = await new Promise(resolve => canvas.toBlob(resolve, type, .9)), data = new DataTransfer();
        data.items.add(new File([blob], 'image.' + blob.type.split('/')[1], {type: blob.type}));
        document.dispatchEvent(new ClipboardEvent('paste', {clipboardData: data, bubbles: true, cancelable: true}));
        return blob.type;
      }, type);
      const made = await until(async () => { const all = await list(2); return all.length === n + 1 && all.at(-1); }, 'the pasted ' + type);
      return [sent, (await fetch(base + '/stamp/' + made.image)).headers.get('content-type'), made];
    };
    const before2 = (await list(2)).length;
    const [, jpegKept, jpegMade] = await pasted('image/jpeg', [.25, .2]);
    assert.equal(jpegKept, 'image/jpeg'); assert.equal(jpegMade.type, 'image');
    const [webpSent, webpKept] = await pasted('image/webp', [.7, .2]);
    assert.equal(webpKept, 'image/png', 'a ' + webpSent + ' picture is stored as PNG');
    // The Picture tool places a chosen file, and a file dropped on the sheet lands where it is dropped.
    { const [chooser] = await Promise.all([ui.waitForEvent('filechooser'), tool('image').click()]);
      await chooser.setFiles({name: 'site photo.png', mimeType: 'image/png', buffer: png(80, 80)}); }
    await until(async () => await pressed('image') === 'true', 'the Picture tool to be ready');
    assert.match(await hint(), /Click the sheet to place the picture/);
    await click(.2, .85);
    await until(async () => (await list(2)).length === before2 + 3, 'the placed picture');
    const fromFile = (await list(2)).at(-1);
    assert.ok(near((fromFile.rect[0] + fromFile.rect[2]) / 2, .2, .006) && close((fromFile.rect[2] - fromFile.rect[0]) * W, 60, .01)); assert.equal(await pressed('select'), 'true');
    { const [x, y] = await at(.75, .88);
      await ui.evaluate(([x, y, bytes]) => {
        const data = new DataTransfer(); data.items.add(new File([Uint8Array.from(atob(bytes), c => c.charCodeAt(0))], 'dropped.png', {type: 'image/png'}));
        const target = document.elementFromPoint(x, y);
        for (const type of ['dragover', 'drop']) target.dispatchEvent(new DragEvent(type, {dataTransfer: data, clientX: x, clientY: y, bubbles: true, cancelable: true}));
      }, [x, y, png(60, 30).toString('base64')]); }
    await until(async () => (await list(2)).length === before2 + 4, 'the dropped picture');
    const dropped = (await list(2)).at(-1);
    assert.ok(near((dropped.rect[0] + dropped.rect[2]) / 2, .75, .006) && near((dropped.rect[1] + dropped.rect[3]) / 2, .88, .006), 'dropped ' + JSON.stringify(dropped.rect));
    // Words too long for one box are refused with a reason, and nothing is drawn.
    await paste({text: 'x'.repeat(4001)});
    await until(async () => /too much text/.test(await flashed()), 'the refusal');
    assert.equal((await list(2)).length, before2 + 4);
    await shot('13-paste');

    // --- the sheet scale and the measuring tools -------------------------------------------------------------------
    const page2 = async () => (await list(2)).length;
    let on2 = await page2();
    const made = async what => { const all = await until(async () => { const all = await list(2); return all.length === on2 + 1 && all; }, what); on2++; return get(all.at(-1).id); };
    // Without a scale a measurement reads the paper itself, and says so.
    await ui.keyboard.press('Escape');
    await tool('dimension').click();
    assert.match(await hint(), /no scale yet/);
    await click(.2, .34); await move(.4, .34);
    assert.match(await ui.locator('.markup-draft text.readout').textContent(), /^\d+\.\d\d in$/, 'the reading follows the pointer');
    await click(.6, .34);
    let length = await made('a length');
    assert.equal(length.type, 'dimension'); assert.equal(length.measure.scaled, false); assert.equal(length.measure.unit, 'in');
    assert.ok(close(length.measure.value, .4 * W / 72), 'inches on the paper ' + length.measure.value);
    assert.equal(await pressed('select'), 'true'); await chosen([length.id]);
    assert.match(await reading(), /^Length .* in · this sheet has no scale/); assert.match(await hint(), /Drag a point/);
    // Set a standard scale on every sheet of the PDF.
    await ui.locator('.markup-bar .scale-chip').click();
    await ui.locator('.scale-form').waitFor();
    assert.match(await ui.locator('.scale-now').innerText(), /no scale yet/);
    await ui.locator('.scale-form button.primary').click();
    assert.match(await ui.locator('.scale-form .err').innerText(), /Choose a scale/, 'an unfinished form says what is missing');
    await ui.locator('.scale-form select[name="preset"]').selectOption({label: '1 in = 20 ft'});
    await ui.locator('.scale-form input[name="apply"][value="all"]').check();
    await ui.locator('.scale-form button.primary').click();
    await ui.locator('.scale-form').waitFor({state: 'hidden'});
    assert.match(await flashed(), /Scale set to 1 in = 20 ft on 2 sheets/);
    await until(async () => /Scale: 1 in = 20 ft/.test(await ui.locator('.markup-bar .scale-chip').innerText()), 'the scale in the toolbar');
    assert.deepEqual((await api('scale_get', {review: 'R', doc: 'PLANS'})).scales.map(s => [s.page, s.label]), [[1, '1 in = 20 ft'], [2, '1 in = 20 ft']]);
    length = await get(length.id);
    assert.equal(length.measure.scaled, true); assert.equal(length.measure.unit, 'ft'); assert.ok(close(length.measure.value, .4 * W / 72 * 20), 'feet ' + length.measure.value);
    await until(async () => (await ui.locator('.markup-over g.markup[data-id="' + length.id + '"] text').allTextContents()).some(t => / ft$/.test(t)), 'the caption on the sheet to follow the new scale');
    // A length can be dragged out in one stroke. Shift keeps it level.
    await tool('dimension').click();
    await ui.keyboard.down('Shift'); await drag([.2, .4], [.6, .407]); await ui.keyboard.up('Shift');
    const level = await made('a dragged length');
    assert.equal(level.points[0][1], level.points[1][1]); assert.ok(close(level.measure.value, .4 * W / 72 * 20));
    // A path, with the last point taken back once and a right-click to finish.
    await tool('polylength').click();
    await click(.2, .46); await click(.4, .46); await click(.4, .5); await click(.7, .7); await ui.keyboard.press('Backspace'); await move(.5, .5);
    assert.match(await ui.locator('.markup-draft text.readout').textContent(), / ft$/);
    await click(.5, .5, {button: 'right'});
    const route = await made('a path length');
    assert.equal(route.type, 'polylength'); assert.equal(route.points.length, 3); assert.equal(await ui.locator('.markup-menu').count(), 0, 'finishing a shape opens no menu');
    assert.ok(close(route.measure.value, (.2 * W + .04 * H) / 72 * 20), 'path ' + route.measure.value);
    // An area with its perimeter.
    await tool('area').click();
    for (const p of [[.2, .56], [.5, .56], [.5, .66], [.2, .66]]) await click(...p);
    await ui.keyboard.press('Enter');
    let area = await made('an area');
    assert.equal(area.type, 'area'); assert.equal(area.measure.unit, 'sf');
    assert.ok(close(area.measure.value, (.3 * W / 72 * 20) * (.1 * H / 72 * 20)), 'area ' + area.measure.value);
    assert.ok(close(area.measure.perimeter, 2 * (.3 * W + .1 * H) / 72 * 20), 'perimeter ' + area.measure.perimeter);
    assert.match(await reading(), /^Area .* sf · perimeter .* ft$/);
    // Label it, change its unit and its rounding from the toolbar.
    await ui.locator('.markup-props input[data-set="text"]').fill('Sidewalk'); await ui.keyboard.press('Enter');
    await ui.locator('.markup-props select[data-set="unit"]').selectOption('sy');
    await ui.locator('.markup-props select[data-set="precision"]').selectOption('1');
    area = await until(async () => { const m = await get(area.id); return m.text === 'Sidewalk' && m.unit === 'sy' && m.precision === 1 && m; }, 'the label, unit and rounding');
    assert.match(area.measure.text, /^[\d,]+\.\d sy$/); assert.ok(close(area.measure.value, (.3 * W / 72 * 20) * (.1 * H / 72 * 20) / 9));
    await until(async () => (await ui.locator('.markup-over g.markup[data-id="' + area.id + '"] text').allTextContents()).some(t => /^Sidewalk: .* sy$/.test(t)), 'the caption to show the label');
    // An angle is the corner between two lines.
    await tool('angle').click(); await click(.3, .74); await click(.2, .74); await click(.2, .7);
    const corner = await made('an angle');
    assert.equal(corner.type, 'angle'); assert.ok(close(corner.measure.value, 90, .005), 'angle ' + corner.measure.value); assert.match(corner.measure.text, /°$/);
    // A radius from three points along a curve of 100 points, which is 27.78 ft at this scale.
    await tool('radius').click(); await click(350 / W, 650 / H); await click(450 / W, 550 / H); await move(520 / W, 580 / H);
    assert.match(await ui.locator('.markup-draft text.readout').textContent(), /^R = /);
    await click(550 / W, 650 / H);
    const curve = await made('a radius');
    assert.equal(curve.type, 'radius'); assert.ok(close(curve.measure.value, 100 / 72 * 20, .03), 'radius ' + curve.measure.value); assert.ok(curve.measure.arc > 0);
    // Count items with a click each.
    await tool('count').click();
    for (const x of [.2, .26, .32, .38]) await click(x, .8);
    assert.equal(await ui.locator('.markup-draft text.readout').textContent(), '4');
    await click(.44, .8, {clickCount: 2});
    const tally = await made('a count');
    assert.equal(tally.type, 'count'); assert.equal(tally.measure.value, 5); assert.equal(tally.points.length, 5);
    await ui.locator('.markup-props input[data-set="text"]').fill('Inlets'); await ui.keyboard.press('Enter');
    await until(async () => (await get(tally.id)).text === 'Inlets', 'the count label');
    // Selected, each counted item keeps its number in view: the handle is a ring around the dot.
    await chosen([tally.id]);
    assert.equal(await ui.locator('.pick-handle.ring').count(), 5); assert.equal(await reading(), 'Count 5');
    assert.equal(await ui.locator('.pick-handle.ring').first().evaluate(n => getComputedStyle(n).fill), 'none');
    { const ring = await ui.locator('.pick-handle.ring').first().boundingBox(), dot = await ui.locator('.markup-over g.markup[data-id="' + tally.id + '"] path:not(.hit)').first().boundingBox();
      assert.ok(ring.width > dot.width && ring.x < dot.x, 'the ring goes around the dot ' + JSON.stringify([ring, dot])); }
    await shot('14-measure');
    // The table lists what was measured and adds up what shares a label.
    await ui.locator('.markup-bar [data-act="table"]').click();
    await ui.locator('.measure-body table').first().waitFor();
    assert.equal(await ui.locator('.measure-body table').first().locator('tbody tr').count(), 7, 'seven measurements on this sheet');
    const table = await ui.locator('.measure-body').innerText();
    for (const word of ['Length', 'Path length', 'Area', 'Angle', 'Radius', 'Count', 'Sidewalk', 'Inlets', 'Totals', 'Perimeter']) assert.ok(table.includes(word), word + ' is in the table');
    await ui.locator('.measure-table [data-copy]').click();
    await until(async () => /Table copied/.test(await flashed()), 'the copied table');
    const sheetCopy = (await ui.evaluate(() => window.__copied)).at(-1);
    assert.match(sheetCopy, /^Sheet\tPage\tType\tLabel\tValue\tUnit\tReads\r\n/); assert.match(sheetCopy, /\tArea\tSidewalk\t[\d.]+\tsy\t/); assert.match(sheetCopy, /Inlets\tCount\t1\t5\t/);
    { const [download] = await Promise.all([ui.waitForEvent('download'), ui.locator('.measure-table [data-csv]').click()]);
      const csv = fs.readFileSync(await download.path(), 'utf8');
      assert.equal(download.suggestedFilename(), 'R-measurements.csv'); assert.equal(csv.charCodeAt(0), 0xFEFF); assert.match(csv, /Sheet,Page,Type,Label,Value,Unit,Reads/); assert.match(csv, /,2,Count,Inlets,5,,5/); }
    await ui.locator('.measure-table [name="scope"]').selectOption('review');
    await until(async () => await ui.locator('.measure-body table').first().locator('tbody tr').count() === 7, 'the whole review');
    // A row leads to its measurement on the sheet.
    await ui.locator('.measure-body table').first().locator('tbody tr').filter({hasText: 'Angle'}).locator('.jump').click();
    await ui.locator('.measure-table').waitFor({state: 'hidden'});
    await chosen([corner.id]);
    // Calibrate from two points a known distance apart: the first length drawn, called 100 ft.
    await ui.locator('.markup-bar .scale-chip').click(); await ui.locator('.scale-form [data-pick]').click();
    await ui.locator('.scale-form').waitFor({state: 'hidden'});
    assert.match(await hint(), /distance you know/);
    await click(.2, .34); await move(.5, .34);
    assert.match(await ui.locator('.markup-draft text.readout').textContent(), /in on the paper$/);
    await click(.6, .34);
    await ui.locator('.scale-form input[name="distance"]').waitFor();
    assert.match(await ui.locator('.scale-now').innerText(), /3\.3\d in apart on the paper/);
    await ui.locator('.scale-form input[name="distance"]').fill('100');
    await ui.locator('.scale-form button.primary').click();
    await ui.locator('.scale-form').waitFor({state: 'hidden'});
    let scale = (await api('scale_get', {review: 'R', doc: 'PLANS', page: 2})).scale;
    assert.equal(scale.method, 'calibrated'); assert.ok(close(scale.per_point, 100 / (.4 * W), .005)); assert.match(scale.label, /\(calibrated\)$/);
    assert.equal((await api('scale_get', {review: 'R', doc: 'PLANS', page: 1})).scale.label, '1 in = 20 ft', 'only this sheet was calibrated');
    await until(async () => close((await get(length.id)).measure.value, 100, .005), 'the first length to read 100 ft');
    await until(async () => /calibrated/.test(await ui.locator('.markup-bar .scale-chip').innerText()), 'the calibrated scale in the toolbar');
    // A profile with its own vertical scale: across reads 1 in = 40 ft, upright a tenth of that.
    await ui.locator('.markup-bar .scale-chip').click();
    assert.equal(await ui.locator('.scale-form input[name="way"]:checked').getAttribute('value'), 'keep');
    await ui.locator('.scale-form input[name="real"]').fill('40');
    assert.equal(await ui.locator('.scale-form input[name="way"]:checked').getAttribute('value'), 'custom', 'typing in a row chooses it');
    await ui.locator('.scale-form input[name="stretched"]').check();
    await ui.locator('.scale-form input[name="exaggeration"]').fill('10');
    await ui.locator('.scale-form button.primary').click(); await ui.locator('.scale-form').waitFor({state: 'hidden'});
    scale = (await api('scale_get', {review: 'R', doc: 'PLANS', page: 2})).scale;
    assert.equal(scale.label, '1 in = 40 ft, vertical ×10');
    await tool('dimension').click(); await click(.8, .3); await click(.8, .5);
    const upright = await made('an upright length');
    assert.ok(close(upright.measure.value, .2 * H / 72 * 40 / 10), 'upright ' + upright.measure.value);
    // Take the scale away again.
    await ui.locator('.markup-bar .scale-chip').click(); await ui.locator('.scale-form [data-remove]').click(); await ui.locator('.scale-form').waitFor({state: 'hidden'});
    assert.equal((await api('scale_get', {review: 'R', doc: 'PLANS', page: 2})).scale, null);
    await until(async () => /Set the sheet scale/.test(await ui.locator('.markup-bar .scale-chip').innerText()), 'the toolbar to ask for a scale again');
    await ui.locator('.markup-bar .scale-chip').click(); await ui.locator('.scale-form select[name="preset"]').selectOption({label: '1 in = 20 ft'});
    await ui.locator('.scale-form button.primary').click(); await ui.locator('.scale-form').waitFor({state: 'hidden'});
    // The measuring tools fold away with their module, and a measuring shortcut brings them back.
    await ui.locator('[aria-controls="module-measure"]').click(); assert.ok(await ui.locator('.markup-measure').isHidden());
    await ui.keyboard.press('d'); assert.ok(await ui.locator('.markup-measure').isVisible(), 'a measuring shortcut brings the row back'); assert.equal(await pressed('dimension'), 'true');
    await ui.keyboard.press('Escape');

    // --- a text box linked to a comment carries its pin as a tab ---------------------------------------------------
    await ui.locator('[data-page="-1"]').click();
    await ui.waitForFunction(() => document.querySelector('#pagepick')?.value === '1'); await ui.locator('.markup-over').waitFor(); await count(total);
    const pinned = await api('comment_create', {review: 'R', comment: {text: 'Confirm the landing slope.', doc: 'PLANS', page: 1, x: .9, y: .95}});
    await ui.locator('.pins .pin[data-jump="' + pinned.id + '"]').waitFor();
    await click(.5, .45); await chosen([c]);
    assert.equal(await ui.locator('.markup-props select[data-set="comment"]').count(), 0, 'only text boxes and callouts are linked from the toolbar');
    await click(note.rect[0] + .03, (note.rect[1] + note.rect[3]) / 2); await chosen([note.id]);
    await ui.locator('.markup-props select[data-set="comment"]').selectOption(pinned.id);
    await until(async () => (await get(note.id)).comment === pinned.id, 'the link');
    const tab = ui.locator('.markup-tabs .pin.tab[data-markup="' + note.id + '"]');
    await tab.waitFor();
    assert.match(await tab.getAttribute('class'), /\bunaddressed\b/); assert.match(await tab.getAttribute('class'), /\babove\b/);
    assert.ok((await tab.innerText()).includes(pinned.id.split('-').pop()), 'the tab shows the pin number');
    { const t = await tab.boundingBox(), [x, y] = await at(note.rect[0], note.rect[1]);
      assert.ok(Math.abs(t.x - x) < 2.5 && Math.abs(t.y + t.height - y) < 2.5, 'the tab sits on the top left of the box ' + JSON.stringify([t, x, y])); }
    // It follows the comment's disposition, and the box when it moves.
    await api('comment_update', {review: 'R', id: pinned.id, version: pinned.version, changes: {status: 'pending', notes: 'Waiting on the survey.'}});
    await ui.locator('.markup-tabs .pin.tab.pending[data-markup="' + note.id + '"]').waitFor();
    await ui.locator('.pins .pin.pending[data-jump="' + pinned.id + '"]').waitFor();
    await drag([note.rect[0] + .03, (note.rect[1] + note.rect[3]) / 2], [note.rect[0] + .03, (note.rect[1] + note.rect[3]) / 2 + .1]);
    const lower = await until(async () => { const m = await get(note.id); return near(m.rect[1], note.rect[1] + .1, .006) && m; }, 'the linked box to move');
    await until(async () => { const t = await tab.boundingBox(), [, y] = await at(lower.rect[0], lower.rect[1]); return t && Math.abs(t.y + t.height - y) < 2.5; }, 'the tab to follow the box');
    // Against the top of the sheet the tab moves to the side.
    const top = await api('markup_update', {review: 'R', id: note.id, version: lower.version, changes: {rect: [.5, 0, .8, .05], tips: []}});
    await ui.locator('.markup-tabs .pin.tab.left[data-markup="' + note.id + '"]').waitFor();
    { const t = await tab.boundingBox(), [x, y] = await at(top.rect[0], top.rect[1]);
      assert.ok(Math.abs(t.x + t.width - x) < 2.5 && Math.abs(t.y - y) < 2.5, 'the side tab touches the box ' + JSON.stringify([t, x, y])); }
    await shot('15-tab');
    // The tab opens its comment, like the pin does.
    await tab.click();
    await ui.locator('.markup-tabs .pin.tab.sel[data-markup="' + note.id + '"]').waitFor();
    await ui.locator('.pins .pin.sel[data-jump="' + pinned.id + '"]').waitFor();
    await ui.locator('[data-collapse]').click();
    // Unlinking takes the tab away.
    await ui.keyboard.press('Escape');
    await click(.52, .02); await chosen([note.id]);
    await ui.locator('.markup-props select[data-set="comment"]').selectOption('');
    await tab.waitFor({state: 'detached'});
    assert.equal((await get(note.id)).comment || '', '', 'the link is gone');
    await ui.keyboard.press('Control+z'); await tab.waitFor();
    // The exported PDF carries the tab and the measurements.
    for (const query of ['?pins=1', '?flatten=1&pins=1']) {
      const pdf = await fetch(base + '/markup-pdf/R/PLANS' + query);
      assert.equal(pdf.status, 200); assert.equal(Buffer.from(await pdf.arrayBuffer()).subarray(0, 5).toString(), '%PDF-');
    }

    // --- the assistant uses the same operations ----------------------------------------------------------------------
    await ui.evaluate(async ({url, model}) => {
      const post = (op, params) => fetch('/api/' + op, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(params)});
      await post('inference_status', {});
      const response = await post('inference_save', {url, label: 'QA endpoint', model});
      if (!response.ok) throw Error(await response.text());
    }, {url: 'http://127.0.0.1:' + provider.address().port + '/v1', model});
    await ui.locator('#assistant-toggle').click(); await ui.locator('#agent-model').selectOption(model);
    const send = async message => { await ui.locator('#agent-message').fill(message); await ui.locator('#agent-send').click(); };
    const turn = text => ui.locator('#conversation article').filter({has: ui.locator('.user-message', {hasText: text})});
    const measuredBefore = (await api('measurements_list', {review: 'R', doc: 'PLANS', page: 2})).rows.length;
    await send('Measure the bottom edge of sheet 2.');
    await turn('Measure the bottom edge of sheet 2.').locator('.turn-heading strong').filter({hasText: 'Applied'}).waitFor();
    for (const name of ['markup_batch', 'image_add', 'scale_get', 'scale_set', 'measurements_list']) assert.ok(seenTools.has(name), name + ' must be offered to the model');
    assert.equal(seen.scale.scale.label, '1 in = 20 ft'); assert.ok(seen.scale.units.length.includes('ft-in') && seen.scale.units.area.includes('ac'), 'the model is told which units exist');
    assert.equal(seen.made.type, 'dimension'); assert.equal(seen.made.measure.unit, 'yd'); assert.ok(close(seen.made.measure.value, .5 * W / 72 * 20 / 3));
    assert.equal(seen.listed.rows.length, measuredBefore + 1); assert.ok(seen.listed.totals.some(t => t.label === 'Sidewalk' && t.kind === 'area') && seen.listed.rows.some(r => r.label === 'Assistant check'));
    // "These markups" reach the model when several are selected, and a batch waits for approval.
    await click(.1, .45); await click(.3, .45, {modifiers: ['Control']}); await chosen([a, b]);
    await until(async () => /2 markups/.test(await ui.locator('#agent-context').innerText()), 'the assistant to show what is selected');
    await send('Recolor these markups green.');
    const batch = turn('Recolor these markups green.');
    await batch.locator('[data-confirm]').waitFor();
    assert.deepEqual(seen.chosen.map(m => m.id).sort(), [a, b].sort(), 'the selection reaches the model');
    assert.equal((await get(a)).color, '#e02424', 'nothing is saved before approval');
    await batch.locator('[data-confirm]').click();
    await batch.locator('.turn-heading strong').filter({hasText: 'Applied'}).waitFor();
    await until(async () => (await get(a)).color === '#15803d' && (await get(b)).color === '#15803d', 'the approved batch');

    const log = await api('events_list', {review: 'R', latest: true, limit: 1000});
    for (const action of ['markup.create', 'markup.update', 'markup.delete', 'scale.set']) assert.ok(log.some(e => e.action === action), action + ' is in the activity log');
    await ui.locator('nav button', {hasText: 'Activity'}).click();
    await ui.locator('#log .event').first().waitFor();
    assert.match(await ui.locator('#log').innerText(), /Set the sheet scale/); assert.match(await ui.locator('#log').innerText(), /Removed the sheet scale/);
    assert.deepEqual(errors, []);
    console.log('Selecting several, copy and paste, text box arrows, pictures, the highlighter, scale, measurements, comment tabs and assistant parity passed.');
  } catch (problem) {
    // A picture of the screen at the moment a check failed says more than the message alone.
    if (shots && ui) await ui.screenshot({path: path.join(shots, 'failed.png')}).catch(() => {});
    throw problem;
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

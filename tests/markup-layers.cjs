// Callout arrows that stay where they point while their text box is moved, markups stacked in an order the reviewer
// controls, and highlights that tint what lies under them. Everything is done with real pointer and keyboard input.
const assert = require('node:assert/strict');
const path = require('node:path');
const zlib = require('node:zlib');
const fs = require('node:fs');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {createInterface} = require('node:readline');
const {chromium} = require('playwright-core');

const shots = process.env.MARKUP_SHOTS;
const W = 595, H = 842;                                            // the fixture sheets, in points

function pixels(buffer) {
  // Read a screenshot (PNG, 8 bits a channel, not interlaced). Returns a function giving [red, green, blue] at x, y.
  let at = 8, width = 0, height = 0, channels = 0;
  const data = [];
  while (at < buffer.length) {
    const size = buffer.readUInt32BE(at), kind = buffer.toString('latin1', at + 4, at + 8), body = buffer.subarray(at + 8, at + 8 + size);
    if (kind === 'IHDR') { width = body.readUInt32BE(0); height = body.readUInt32BE(4); channels = {2: 3, 6: 4}[body[9]]; assert.ok(body[8] === 8 && channels && !body[12], 'a plain colour screenshot'); }
    else if (kind === 'IDAT') data.push(body);
    at += 12 + size;
  }
  const raw = zlib.inflateSync(Buffer.concat(data)), stride = width * channels, out = Buffer.alloc(height * stride);
  for (let y = 0; y < height; y++) {
    const filter = raw[y * (stride + 1)];
    for (let x = 0; x < stride; x++) {
      const left = x >= channels ? out[y * stride + x - channels] : 0, up = y ? out[(y - 1) * stride + x] : 0, corner = x >= channels && y ? out[(y - 1) * stride + x - channels] : 0;
      const p = left + up - corner, pl = Math.abs(p - left), pu = Math.abs(p - up), pc = Math.abs(p - corner);
      const guess = [0, left, up, (left + up) >> 1, pl <= pu && pl <= pc ? left : pu <= pc ? up : corner][filter];
      out[y * stride + x] = (raw[y * (stride + 1) + 1 + x] + guess) & 255;
    }
  }
  return (x, y) => [...out.subarray(y * stride + x * channels, y * stride + x * channels + 3)];
}

async function run() {
  const errors = [];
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
    const list = () => api('markups_list', {review: 'R', doc: 'PLANS', page: 1});
    const drawn = async id => (await api('markups_list', {review: 'R', doc: 'PLANS', page: 1, render: true})).find(m => m.id === id);
    const get = id => api('markup_get', {review: 'R', id});
    const make = fields => api('markup_create', {review: 'R', markup: {doc: 'PLANS', page: 1, ...fields}});
    const near = (a, b, tolerance = .006) => Math.abs(a - b) <= tolerance;
    const numbers = text => text.match(/-?\d+(\.\d+)?/g).map(Number);
    browser = await chromium.launch({channel: process.env.BROWSER_CHANNEL || (process.platform === 'win32' ? 'msedge' : undefined), headless: true});
    // Tall enough to show the whole portrait fixture sheet at 50% zoom, so every pointer position is on screen.
    const context = await browser.newContext({viewport: {width: 1500, height: 1300}});
    ui = await context.newPage();
    ui.on('pageerror', e => errors.push('page: ' + e.message));
    ui.on('console', m => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) errors.push('console: ' + m.text()); });
    ui.on('response', r => { if (r.status() >= 400) errors.push('http ' + r.status() + ' ' + r.url()); });
    await ui.addInitScript(() => {
      localStorage.setItem('review.live.follow', 'off');
      // The test never touches the computer's own clipboard.
      Object.defineProperty(navigator, 'clipboard', {configurable: true, value: {writeText: async () => {}, read: async () => { throw new DOMException('The test keeps the clipboard closed.', 'NotAllowedError'); }}});
    });
    await ui.goto(base); await ui.locator('[data-open="R"]').click();
    await ui.locator('.markup-bar').first().waitFor();
    for (let i = 0; i < 8 && await ui.locator('[data-zoom="0"]').innerText() !== '50%'; i++) await ui.locator('[data-zoom="-1"]').click();
    assert.equal(await ui.locator('[data-zoom="0"]').innerText(), '50%');
    await ui.locator('.markup-over').waitFor();
    const layer = ui.locator('.markup-over');
    const tool = name => ui.locator('.markup-bar [data-tool="' + name + '"]');
    const at = async (fx, fy) => { const b = await layer.boundingBox(); return [b.x + fx * b.width, b.y + fy * b.height]; };
    const spot = async (x, y) => { const b = await layer.boundingBox(); return [(x - b.x) / b.width, (y - b.y) / b.height]; };      // a screen point as a share of the sheet
    const hold = async (fx, fy) => { const [x, y] = await at(fx, fy); await ui.mouse.move(x, y); await ui.mouse.down(); };
    const slide = async (from, to) => { const [x1, y1] = await at(...from), [x2, y2] = await at(...to); await ui.mouse.move((x1 + x2) / 2, (y1 + y2) / 2, {steps: 4}); await ui.mouse.move(x2, y2, {steps: 4}); };
    const drag = async (a, b) => { await hold(...a); await slide(a, b); await ui.mouse.up(); };
    const click = async (fx, fy, {modifiers = [], ...options} = {}) => {
      const [x, y] = await at(fx, fy);
      for (const k of modifiers) await ui.keyboard.down(k);
      await ui.mouse.click(x, y, options);
      for (const k of modifiers) await ui.keyboard.up(k);
    };
    const shot = async name => { if (shots) await ui.screenshot({path: path.join(shots, name + '.png')}); };
    const until = async (probe, what, tries = 80) => { for (let i = 0; i < tries; i++) { const found = await probe(); if (found) return found; await ui.waitForTimeout(100); } assert.fail('Timed out waiting for ' + what); };
    const selected = () => ui.locator('.markup-over g.markup.selected').evaluateAll(nodes => nodes.map(n => n.dataset.id).sort());
    const chosen = async ids => { const want = [...ids].sort(); await until(async () => JSON.stringify(await selected()) === JSON.stringify(want), 'the selection ' + want + ', not ' + await selected()); };
    const onScreen = id => ui.locator('.markup-over g.markup[data-id="' + id + '"]').waitFor({state: 'attached'});
    const hint = () => ui.locator('.markup-hint').innerText();
    const handles = () => ui.locator('.pick-handle').evaluateAll(nodes => nodes.map(n => (n.dataset.handle || 'mark') + (n.classList.contains('on') ? '*' : '')));      // * marks a selected arrow
    const stack = () => ui.locator('.markup-over > g.markup').evaluateAll(nodes => nodes.map(n => n.dataset.id));      // as drawn, bottom first
    const flashed = () => ui.locator('#toast').innerText();
    const menu = async (fx, fy) => { await click(fx, fy, {button: 'right'}); await ui.locator('.markup-menu').waitFor(); return ui.locator('.markup-menu button span').allInnerTexts(); };
    const pick = async name => { await ui.locator('.markup-menu button').filter({has: ui.locator('span', {hasText: new RegExp('^' + name + '$')})}).click(); await ui.locator('.markup-menu').waitFor({state: 'detached'}); };
    const band = async (a, b) => {
      // A selection box drawn with the right button: left to right takes what is inside it, right to left what it touches.
      const [x1, y1] = await at(...a), [x2, y2] = await at(...b);
      await ui.mouse.move(x1, y1); await ui.mouse.down({button: 'right'}); await ui.mouse.move((x1 + x2) / 2, (y1 + y2) / 2, {steps: 4}); await ui.mouse.move(x2, y2, {steps: 4}); await ui.mouse.up({button: 'right'});
      assert.equal(await ui.locator('.markup-menu').count(), 0, 'a selection box never opens the menu');
    };
    const arrowMiddle = async (id, n = 0) => spot(...await ui.evaluate(([id, n]) => {
      // The middle of an arrow's own line, where a reviewer would take hold of it.
      const line = [...document.querySelectorAll('.markup-over g.markup[data-id="' + id + '"] path.hit[data-part="tip:' + n + '"]')].find(p => p.getAttribute('pointer-events') === 'stroke');
      const point = line.getPointAtLength(line.getTotalLength() / 2), m = line.getScreenCTM();
      return [point.x * m.a + point.y * m.c + m.e, point.x * m.b + point.y * m.d + m.f];
    }, [id, n]));
    const colour = async (fx, fy) => {
      // What the reviewer sees at a point of the sheet, with nothing selected in the way.
      const [x, y] = await at(fx, fy);
      return pixels(await ui.screenshot({clip: {x: Math.round(x) - 1, y: Math.round(y) - 1, width: 3, height: 3}}))(1, 1);
    };
    const white = c => c.every(v => v > 246), tinted = c => c[0] > 235 && c[1] > 220 && c[2] < 200;      // yellow highlighter over white

    // --- a callout's text box moves on its own, and its arrow keeps pointing where it did --------------------------
    let note = await make({type: 'callout', rect: [.5, .3, .76, .33], tips: [[.25, .45]], text: 'Check the inlet grate', fill: '#ffffff'});
    await onScreen(note.id);
    let inside = [note.rect[0] + .03, (note.rect[1] + note.rect[3]) / 2];
    await click(...inside); await chosen([note.id]);
    assert.deepEqual((await handles()).sort(), ['e', 'n', 'ne', 'nw', 's', 'se', 'sw', 'tip0', 'w'], 'the box is selected, its arrow is not');
    assert.match(await hint(), /its arrow stays where it points/); assert.equal(await ui.locator('.pick-box').count(), 1);
    {
      // The arrow leaves the left side of the box, which faces the place it points at.
      const d = numbers((await drawn(note.id)).shapes.find(s => s.p === 'tip:0').d);
      assert.ok(near(d.at(-2), note.rect[0] * W, .1) && near(d.at(-1), (note.rect[1] + note.rect[3]) / 2 * H, .1), 'the arrow meets the middle of the left side: ' + d);
    }
    await hold(...inside); await slide(inside, [inside[0] + .05, inside[1] + .04]);
    // While the box is dragged its arrow is drawn afresh: from the box where it is now to the place it still points at.
    const live = await ui.evaluate(id => {
      const g = document.querySelector('.markup-over g.markup[data-id="' + id + '"]'), line = document.querySelector('.markup-draft polyline');
      return {rerouting: g.classList.contains('rerouting'), hidden: [...g.querySelectorAll('[data-part="tip:0"]')].every(n => getComputedStyle(n).display === 'none'), points: line?.getAttribute('points') || '', heads: document.querySelectorAll('.markup-draft polygon').length};
    }, note.id);
    assert.ok(live.rerouting && live.hidden && live.points && live.heads === 1, JSON.stringify(live));
    await ui.mouse.up();
    let moved = await until(async () => { const m = await get(note.id); return m.version > note.version && m; }, 'the box to move');
    assert.deepEqual(moved.tips, note.tips, 'the arrow still points where it did');
    assert.ok(near(moved.rect[0], note.rect[0] + .05) && near(moved.rect[1], note.rect[1] + .04), JSON.stringify(moved.rect));
    {
      const saved = numbers((await drawn(note.id)).shapes.find(s => s.p === 'tip:0').d), shown = numbers(live.points);
      assert.ok(shown.length === saved.length && shown.every((v, i) => Math.abs(v - saved[i]) < .8), 'the arrow shown under the pointer is the arrow that was saved: ' + JSON.stringify([shown, saved]));
      await until(async () => !(await ui.locator('.markup-draft polyline').count()), 'the preview to give way to the saved drawing');
      assert.equal(await ui.locator('.markup-over g.markup.rerouting').count(), 0);
    }
    await chosen([note.id]);
    // Below the place it points at, the arrow leaves the top edge of the box instead and runs straight up.
    inside = [moved.rect[0] + .03, (moved.rect[1] + moved.rect[3]) / 2];
    await drag(inside, [inside[0] - .4, inside[1] + .26]);
    moved = await until(async () => { const m = await get(note.id); return m.version > moved.version && m; }, 'the box to move under its arrow');
    assert.deepEqual(moved.tips, note.tips);
    {
      const d = numbers((await drawn(note.id)).shapes.find(s => s.p === 'tip:0').d);
      assert.equal(d.length, 4, 'a straight arrow: ' + d);
      assert.ok(near(d[2], .25 * W, .1) && near(d[3], moved.rect[1] * H, .1), 'it meets the top edge right under its point: ' + JSON.stringify([d, moved.rect]));
    }
    await shot('20-arrow-from-the-top');
    await ui.keyboard.press('Control+z'); await ui.keyboard.press('Control+z');
    note = await until(async () => { const m = await get(note.id); return near(m.rect[0], .5, .001) && m; }, 'two undos to put the box back');
    assert.deepEqual(note.tips, [[.25, .45]]);

    // --- Shift+click adds the arrow, and then both move together ---------------------------------------------------
    await chosen([note.id]);
    inside = [note.rect[0] + .03, (note.rect[1] + note.rect[3]) / 2];
    let grip = await arrowMiddle(note.id);
    await click(...grip, {modifiers: ['Shift']});
    assert.ok((await handles()).includes('tip0*'), 'the arrow joined the selection: ' + await handles());
    assert.match(await hint(), /move together/);
    await hold(...inside); await slide(inside, [inside[0] + .05, inside[1] + .05]);
    assert.equal(await ui.locator('.markup-over g.markup.rerouting').count(), 0, 'a callout moved whole needs no new arrow');
    await ui.mouse.up();
    moved = await until(async () => { const m = await get(note.id); return m.version > note.version && m; }, 'the whole callout to move');
    assert.ok(near(moved.rect[0], note.rect[0] + .05) && near(moved.tips[0][0], .3) && near(moved.tips[0][1], .5), JSON.stringify(moved));
    await ui.keyboard.press('Control+z');
    note = await until(async () => { const m = await get(note.id); return near(m.tips[0][0], .25, .001) && near(m.rect[0], .5, .001) && m; }, 'one undo to put both back');
    await chosen([note.id]);
    assert.ok((await handles()).includes('tip0*'), 'undo keeps what was selected');
    // The arrow keys move what is selected, too.
    await ui.keyboard.press('Shift+ArrowRight');
    moved = await until(async () => { const m = await get(note.id); return m.version > note.version && m; }, 'the nudge to be saved');
    assert.ok(near(moved.rect[0] - note.rect[0], 10 / W, .0005) && near(moved.tips[0][0] - note.tips[0][0], 10 / W, .0005), 'ten points to the right, box and arrow: ' + JSON.stringify(moved));
    await ui.keyboard.press('Control+z');
    note = await until(async () => { const m = await get(note.id); return near(m.rect[0], .5, .001) && m; }, 'undo of the nudge');
    grip = await arrowMiddle(note.id);
    await click(...grip, {modifiers: ['Shift']});
    assert.ok((await handles()).includes('tip0') && (await handles()).length === 9, 'Shift+click again lets go of the arrow: ' + await handles());
    await ui.keyboard.press('ArrowDown');
    moved = await until(async () => { const m = await get(note.id); return m.version > note.version && m; }, 'the box to be nudged');
    assert.ok(near(moved.rect[1] - note.rect[1], 1 / H, .0005)); assert.deepEqual(moved.tips, note.tips, 'the arrow keys leave an arrow that is not selected');
    await ui.keyboard.press('Control+z');
    note = await until(async () => { const m = await get(note.id); return near(m.rect[1], .3, .0005) && m; }, 'undo of the second nudge');

    // --- an arrow can be selected and moved by itself ---------------------------------------------------------------
    await ui.keyboard.press('Escape'); await chosen([]);
    grip = await arrowMiddle(note.id);
    await click(...grip); await chosen([note.id]);
    assert.deepEqual(await handles(), ['tip0*'], 'only the arrow is selected'); assert.equal(await ui.locator('.pick-box').count(), 0);
    assert.match(await hint(), /point it somewhere else/);
    await drag(grip, [grip[0] - .05, grip[1] + .1]);
    moved = await until(async () => { const m = await get(note.id); return m.version > note.version && m; }, 'the arrow to move');
    assert.ok(near(moved.tips[0][0], .2) && near(moved.tips[0][1], .55), JSON.stringify(moved.tips)); assert.deepEqual(moved.rect, note.rect, 'the box stays');
    assert.deepEqual(await handles(), ['tip0*']);
    grip = await arrowMiddle(note.id);
    assert.ok((await menu(...grip)).includes('Delete the selected arrow'), 'the menu says what Delete would take');
    await ui.keyboard.press('Escape'); await ui.locator('.markup-menu').waitFor({state: 'detached'});
    await ui.keyboard.press('Delete');
    let plain = await until(async () => { const m = await get(note.id); return !m.tips && m; }, 'Delete to take the selected arrow');
    assert.equal(plain.type, 'text'); assert.deepEqual(plain.rect, note.rect);
    await chosen([note.id]); await until(async () => (await handles()).length === 8, 'the text box to stay selected, with its own handles');
    await ui.keyboard.press('Control+z'); await ui.keyboard.press('Control+z');
    note = await until(async () => { const m = await get(note.id); return m.tips && near(m.tips[0][0], .25, .001) && m; }, 'two undos to bring the arrow back where it was');

    // --- a selection box takes the text box and each arrow on their own ---------------------------------------------
    await click(.9, .9); await chosen([]);
    await band([.2, .25], [.8, .5]);                 // left to right around everything
    await chosen([note.id]); assert.ok((await handles()).includes('tip0*') && (await handles()).length === 9, 'box and arrow: ' + await handles());
    await click(.9, .9); await chosen([]);
    await band([.45, .25], [.8, .4]);                // around the text box only
    await chosen([note.id]); assert.deepEqual((await handles()).filter(h => h.startsWith('tip')), ['tip0'], 'the arrow reaches outside the box and is not taken');
    await click(.9, .9); await chosen([]);
    grip = await arrowMiddle(note.id);
    await band([grip[0] + .02, grip[1] + .02], [grip[0] - .02, grip[1] - .02]);      // right to left across the arrow
    await chosen([note.id]); assert.deepEqual(await handles(), ['tip0*'], 'only the arrow was touched');
    await ui.keyboard.press('Control+a');
    assert.ok((await handles()).includes('tip0*') && (await handles()).length === 9, 'Select all takes box and arrows');
    await ui.keyboard.press('Escape'); await chosen([]);

    // --- a highlight tints what lies under it, a text box included ---------------------------------------------------
    assert.equal(await ui.locator('.markup-under').count(), 0, 'every markup is drawn in one layer');
    const box = await make({type: 'text', rect: [.1, .6, .4, .66], text: 'Sidewalk', fill: '#ffffff', fit: false});
    await onScreen(box.id);
    assert.ok(white(await colour(.28, .65)), 'the text box is white before it is highlighted: ' + await colour(.28, .65));
    await tool('highlight').click(); await ui.locator('.markup-props [data-highlighter="area"]').click();
    await drag([.05, .6], [.3, .66]);
    const glow = await until(async () => (await list()).find(m => m.type === 'highlight'), 'the highlight');
    await ui.keyboard.press('Escape'); await onScreen(glow.id); await chosen([]);
    assert.ok(glow.z > box.z, 'a new markup goes on top: ' + JSON.stringify([box.z, glow.z]));
    assert.deepEqual((await list()).map(m => m.id), [note.id, box.id, glow.id], 'markups are listed from the bottom of the stack');
    assert.deepEqual(await stack(), [note.id, box.id, glow.id], 'and drawn in that order');
    assert.equal(await ui.locator('.markup-over g.markup[data-id="' + glow.id + '"]').evaluate(g => getComputedStyle(g).mixBlendMode), 'multiply');
    assert.ok(tinted(await colour(.28, .65)), 'the highlight shows on the text box: ' + await colour(.28, .65));
    assert.ok(tinted(await colour(.07, .65)), 'and on the sheet beside it: ' + await colour(.07, .65));
    assert.ok(white(await colour(.37, .65)), 'the rest of the box is as it was');
    await shot('21-highlight-over-text');

    // --- the right-click menu brings a markup forward or sends it back -------------------------------------------------
    let entries = await menu(.37, .63);              // on the text box, clear of the highlight
    await chosen([box.id]);
    assert.deepEqual(entries.slice(entries.indexOf('Delete') + 1, entries.indexOf('Paste')), ['Bring to front', 'Bring forward', 'Send backward', 'Send to back']);
    await pick('Bring to front');
    await until(async () => JSON.stringify(await stack()) === JSON.stringify([note.id, glow.id, box.id]), 'the text box to come to the front');
    assert.deepEqual((await list()).map(m => m.id), [note.id, glow.id, box.id]);
    await ui.keyboard.press('Escape'); await chosen([]);
    assert.ok(white(await colour(.28, .65)), 'the text box now covers the highlight: ' + await colour(.28, .65));
    await ui.keyboard.press('Control+z');
    await until(async () => JSON.stringify(await stack()) === JSON.stringify([note.id, box.id, glow.id]), 'undo to put it back under the highlight');
    await ui.keyboard.press('Escape'); await chosen([]);
    assert.ok(tinted(await colour(.28, .65)));
    await ui.keyboard.press('Control+y');
    await until(async () => JSON.stringify(await stack()) === JSON.stringify([note.id, glow.id, box.id]), 'redo');
    // The keyboard does the same, one overlapping markup at a time.
    await click(.37, .63); await chosen([box.id]);
    await ui.keyboard.press('Control+BracketLeft');
    await until(async () => JSON.stringify(await stack()) === JSON.stringify([note.id, box.id, glow.id]), 'Ctrl+[ to send it backward');
    await ui.keyboard.press('Control+BracketLeft');
    await until(async () => /Nothing lies under it/.test(await flashed()), 'word that nothing else lies under it');
    assert.deepEqual(await stack(), [note.id, box.id, glow.id], 'the callout is elsewhere on the sheet, so there is nothing to step behind');
    await ui.keyboard.press('Control+Shift+BracketLeft');
    await until(async () => JSON.stringify(await stack()) === JSON.stringify([box.id, note.id, glow.id]), 'Ctrl+Shift+[ to send it to the back');
    await ui.keyboard.press('Control+Shift+BracketRight');
    await until(async () => JSON.stringify(await stack()) === JSON.stringify([note.id, glow.id, box.id]), 'Ctrl+Shift+] to bring it to the front');
    await ui.keyboard.press('Control+Shift+BracketRight');
    await until(async () => /Already in front/.test(await flashed()), 'word that it is already in front');
    await ui.keyboard.press('Control+BracketLeft');
    await until(async () => JSON.stringify(await stack()) === JSON.stringify([note.id, box.id, glow.id]), 'back under the highlight');
    // A markup deleted and brought back returns to its place in the stack.
    const place = (await get(box.id)).z;
    await ui.keyboard.press('Delete');
    await until(async () => (await list()).length === 2, 'the text box to be deleted');
    await ui.keyboard.press('Control+z');
    await until(async () => JSON.stringify(await stack()) === JSON.stringify([note.id, box.id, glow.id]), 'undo to put it back under the highlight');
    assert.equal((await get(box.id)).z, place);
    // An agent reorders with the same operation, and the sheet follows.
    const sent = await api('markup_order', {review: 'R', ids: [glow.id], to: 'back'});
    assert.deepEqual(sent.results.map(m => m.id), [glow.id]);
    await until(async () => JSON.stringify(await stack()) === JSON.stringify([glow.id, note.id, box.id]), 'the sheet to follow an agent', 150);
    await ui.keyboard.press('Escape'); await chosen([]);
    assert.ok(white(await colour(.28, .65)), 'the highlight is now under the text box');
    assert.ok(tinted(await colour(.07, .65)), 'and still tints the sheet');

    assert.deepEqual(errors, []);
    console.log('Callout arrows, the stacking order and highlights over other markups passed.');
  } catch (problem) {
    // A picture of the screen at the moment a check failed says more than the message alone.
    if (shots && ui) await ui.screenshot({path: path.join(shots, 'failed.png')}).catch(() => {});
    throw problem;
  } finally {
    if (browser) await browser.close(); service.stdin.end(); await stopped;
    if (errors.length) console.error(errors);
  }
}

if (require.main === module) {
  if (shots) fs.mkdirSync(shots, {recursive: true});
  run().catch(error => { console.error(error); process.exitCode = 1; });
}
module.exports = {run};

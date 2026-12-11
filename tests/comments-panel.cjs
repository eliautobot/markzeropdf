// The Comments & Pins panel: Previous and Next comment, Expand all unfolding every card to its details,
// and deleting from an open card (the pin only, or the comment with its pin).
const assert = require('node:assert/strict');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {createInterface} = require('node:readline');
const {chromium} = require('playwright-core');

async function run() {
  const errors = [];
  const service = spawn(process.env.PYTHON || 'python', ['-B', path.join(__dirname, 'provider_fixture.py')], {stdio: ['pipe', 'pipe', 'inherit'], windowsHide: true});
  const stopped = once(service, 'exit'); let browser;
  try {
    const [base] = await Promise.race([once(createInterface({input: service.stdout}), 'line'), stopped.then(() => { throw Error('Service exited before start'); })]);
    const call = async (op, params = {}) => {
      const response = await fetch(base + '/api/' + op, {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Client': 'dashboard', 'X-Actor': 'Browser%20test'}, body: JSON.stringify(params)});
      return {status: response.status, body: await response.json()};
    };
    const api = async (op, params) => { const {status, body} = await call(op, params); assert.equal(status, 200, JSON.stringify(body).slice(0, 300)); return body; };
    await api('layout_set', {areas: {top: [['pdf', 'sheet'], ['comments']], bottom: [], left: ['project', 'filters', 'pages'], right: []}, collapsed: []});
    // Two pins on the first sheet and one on the second.
    const made = [];
    for (const [text, page, x, y] of [['Label the inlet.', 1, .25, .3], ['Check the curb return.', 1, .6, .55], ['Add the north arrow.', 2, .4, .4]])
      made.push(await api('comment_create', {review: 'R', comment: {text, doc: 'PLANS', page, x, y}}));
    const [first, second, third] = made.map(c => c.id);

    browser = await chromium.launch({channel: process.env.BROWSER_CHANNEL || (process.platform === 'win32' ? 'msedge' : undefined), headless: true});
    const ui = await (await browser.newContext({viewport: {width: 1500, height: 1000}})).newPage();
    ui.on('pageerror', e => errors.push('page: ' + e.message));
    ui.on('console', m => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) errors.push('console: ' + m.text()); });
    await ui.addInitScript(() => localStorage.setItem('review.live.follow', 'off'));
    await ui.goto(base); await ui.locator('[data-open="R"]').click();
    await ui.locator('#docpick').waitFor();
    if (await ui.locator('#docpick').inputValue() !== 'PLANS') await ui.locator('#docpick').selectOption('PLANS');
    const pin = id => ui.locator('.pins .pin[data-jump="' + id + '"]');
    const card = id => ui.locator('.card[data-comment="' + id + '"]');
    const selected = async () => { await ui.locator('.pins .pin.sel').waitFor(); return ui.locator('.pins .pin.sel').getAttribute('data-jump'); };
    await pin(first).waitFor();

    // Previous and Next walk the same order in opposite directions, across sheets, and wrap around.
    await pin(first).click(); assert.equal(await selected(), first);
    const order = [first];
    for (let i = 0; i < 3; i++) { await ui.locator('[data-next]').click(); await ui.waitForTimeout(150); order.push(await selected()); }
    assert.equal(order[3], first, 'three steps of Next come back to the start: ' + order);
    assert.deepEqual(new Set(order.slice(0, 3)), new Set([first, second, third]), 'Next visits every sheet comment');
    for (let i = 2; i >= 0; i--) { await ui.locator('[data-prev]').click(); await ui.waitForTimeout(150); assert.equal(await selected(), order[i], 'Previous retraces Next'); }

    // Expand all opens every matching comment on the sheet with its details, unfolding a card that was folded.
    if (await ui.locator('#pagepick').inputValue() !== '1') { await ui.locator('#pagepick').selectOption('1'); }
    await pin(first).waitFor();
    await ui.locator('[data-collapse]').click(); await ui.locator('.card').first().waitFor({state: 'detached'});
    await pin(first).click(); await card(first).waitFor();
    if (!/\bcompact\b/.test(await card(first).getAttribute('class'))) await card(first).locator('[data-fold]').click();
    await ui.locator('.card.compact[data-comment="' + first + '"]').waitFor();
    await ui.locator('[data-expand]').click();
    await card(second).waitFor();
    for (const id of [first, second]) {
      assert.doesNotMatch(await card(id).getAttribute('class'), /\bcompact\b/, id + ' shows its details');
      await card(id).locator('.cardnav').waitFor();
      assert.equal(await card(id).locator('[data-fold]').getAttribute('aria-expanded'), 'true');
    }
    await ui.locator('[data-collapse]').click(); await ui.locator('.card').first().waitFor({state: 'detached'});

    // Delete on an open pin: Remove pin only keeps the comment, off the sheet.
    await pin(first).click(); await card(first).waitFor();
    await card(first).locator('[data-deletecomment]').click();
    await ui.locator('#unpin-only').click();
    await pin(first).waitFor({state: 'detached'});
    const kept = await api('comment_get', {review: 'R', id: first});
    assert.equal(kept.x, null); assert.equal(kept.y, null); assert.equal(kept.text, 'Label the inlet.');

    // Cancel changes nothing, and Delete comment removes the comment with its pin.
    await pin(second).click(); await card(second).waitFor();
    await card(second).locator('[data-deletecomment]').click();
    await ui.locator('#delete-cancel').click();
    assert.equal((await call('comment_get', {review: 'R', id: second})).status, 200);
    await card(second).locator('[data-deletecomment]').click();
    await ui.locator('#delete-comment').click();
    await pin(second).waitFor({state: 'detached'});
    assert.notEqual((await call('comment_get', {review: 'R', id: second})).status, 200, 'the comment is gone');

    // A comment without a pin offers only Delete comment. The unpinned one is opened from the Register.
    await ui.locator('[data-mode="register"]').click();
    await ui.locator('.list [data-jump="' + first + '"]').first().click();
    await card(first).locator('[data-deletecomment]').click();
    await ui.locator('#delete-comment').waitFor();
    assert.equal(await ui.locator('#unpin-only').count(), 0);
    await ui.locator('#delete-cancel').click();
    assert.deepEqual(errors, []);
    console.log('comments panel: previous/next, expand all, delete pin and comment OK');
  } finally {
    await browser?.close();
    service.stdin.end(); service.kill(); await stopped.catch(() => {});
  }
}
run().catch(e => { console.error(e); process.exit(1); });

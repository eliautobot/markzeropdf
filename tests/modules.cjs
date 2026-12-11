// The tool modules of the review screen: carried between the docks with the pointer, floated over the sheet and
// snapped into line, collapsed, hidden, locked and reset; saved with the workspace and followed live when an agent
// rearranges them; and PDFs added to and removed from a review from the PDF module. Real pointer and keyboard input.
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {createInterface} = require('node:readline');
const {chromium} = require('playwright-core');

const shots = process.env.MODULE_SHOTS;
// The default: the markup, measuring and PDF tools along the top, the sheet and comment controls along the bottom, and
// the project, the filters and the page thumbnails on the left, with what is used less collapsed to its name.
const DEFAULT = {top: [['markup', 'measure', 'pdf']], bottom: [['sheet', 'comments']], left: ['project', 'filters', 'pages'], right: []};
const DEFAULT_COLLAPSED = ['project', 'filters', 'comments', 'measure'];
// Most of the test works from this arrangement, with every module open, to carry modules around it.
const ARRANGED = {top: [['pdf', 'sheet'], ['markup'], ['measure', 'comments']], bottom: [], left: ['project', 'filters', 'pages'], right: []};
const IDS = ['project', 'pdf', 'filters', 'sheet', 'comments', 'markup', 'measure', 'pages'];

async function run() {
  let removing = false;      // set when the test starts removing PDFs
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
    browser = await chromium.launch({channel: process.env.BROWSER_CHANNEL || (process.platform === 'win32' ? 'msedge' : undefined), headless: true});
    const watch = page => {
      page.on('pageerror', e => errors.push('page: ' + e.message));
      page.on('console', m => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) errors.push('console: ' + m.text()); });
      // Once a PDF is removed, the Pages module's delayed refresh may still ask about it. The app ignores that answer
      // on purpose (pages-panel.js list()), so that one 404 is no error.
      page.on('response', r => { if (r.status() >= 400 && !(removing && r.status() === 404 && r.url().endsWith('/api/pages_list'))) errors.push('http ' + r.status() + ' ' + r.url()); });
    };
    const context = await browser.newContext({viewport: {width: 1500, height: 1000}});
    ui = await context.newPage(); watch(ui);
    await ui.addInitScript(() => localStorage.setItem('review.live.follow', 'off'));
    const open = async page => { await page.locator('[data-open="R"]').click(); await page.locator('.markup-over').waitFor(); };
    await ui.goto(base); await open(ui);

    const frame = id => ui.locator('.module[data-module="' + id + '"]');
    const grip = id => frame(id).locator('.module-grip');
    const title = id => frame(id).locator('.module-title');
    const tool = name => ui.locator('.markup-bar [data-tool="' + name + '"]');
    const rows = area => ui.evaluate(a => [...document.querySelectorAll('.dock[data-area="' + a + '"] > .dock-row')].map(row => [...row.children].map(m => m.dataset.module)), area);
    const side = area => ui.evaluate(a => [...document.querySelectorAll('.dock[data-area="' + a + '"] > .module')].map(m => m.dataset.module), area);
    const floating = () => ui.evaluate(() => [...document.querySelectorAll('#float-layer > .module')].map(m => m.dataset.module));
    const saved = () => api('layout_get');
    const box = async locator => { const b = await locator.boundingBox(); assert.ok(b, 'on screen'); return b; };
    const centre = async locator => { const b = await box(locator); return [b.x + b.width / 2, b.y + b.height / 2]; };
    const until = async (probe, what, tries = 80) => { for (let i = 0; i < tries; i++) { const found = await probe(); if (found) return found; await ui.waitForTimeout(100); } assert.fail('Timed out waiting for ' + what); };
    const settled = (probe, what) => until(async () => probe(await saved()), what);
    const item = name => ui.locator('.markup-menu [role=menuitem]').filter({has: ui.locator('span', {hasText: new RegExp('^' + name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + '$')})});
    const flashed = () => ui.locator('#toast').innerText();
    const near = (a, b, tolerance = 1) => Math.abs(a - b) <= tolerance;
    const shot = async name => { if (shots) await ui.screenshot({path: path.join(shots, name + '.png')}); };
    const carry = async (id, x, y, {drop = true, from} = {}) => {
      // Take a module by its handle and carry it to a point of the window.
      const [gx, gy] = from || await centre(grip(id));
      await ui.mouse.move(gx, gy); await ui.mouse.down();
      await ui.mouse.move(gx + 12, gy + 12, {steps: 3}); await ui.mouse.move(x, y, {steps: 8});
      if (drop) await ui.mouse.up();
    };

    // --- The default arrangement -------------------------------------------------------------------------------------
    const first = await saved();
    assert.deepEqual(first.areas, DEFAULT); assert.deepEqual(first.floating, {});
    assert.deepEqual([first.hidden, first.collapsed, first.locked, first.sizes], [[], DEFAULT_COLLAPSED, [], {left: 180, right: 300}]);
    assert.deepEqual(first.modules.map(m => m.id), IDS, 'the answer names the modules for an agent');
    assert.deepEqual(await rows('top'), DEFAULT.top); assert.deepEqual(await side('left'), DEFAULT.left);
    assert.deepEqual(await rows('bottom'), DEFAULT.bottom); assert.deepEqual(await side('right'), []); assert.deepEqual(await floating(), []);
    for (const id of IDS) assert.ok(await frame(id).isVisible(), id + ' is on show');
    for (const id of DEFAULT_COLLAPSED) assert.equal(await title(id).getAttribute('aria-expanded'), 'false', id + ' is collapsed to its name');
    assert.ok(await ui.locator('.page-thumb').first().isVisible(), 'the page thumbnails are open');
    assert.equal(await frame('comments').getAttribute('aria-label'), 'Comments & pins');
    const stageBox = () => box(ui.locator('#stage'));
    { const top = await box(ui.locator('.dock-top')), bottom = await box(ui.locator('.dock-bottom')), stage = await stageBox();
      assert.ok(near(stage.y, top.y + top.height), 'the sheet begins where the top dock ends');
      assert.ok(near(stage.y + stage.height, bottom.y), 'and ends where the bottom dock begins'); }
    const startingStage = (await stageBox()).y;
    assert.ok(await ui.locator('#title').count(), 'the page heading stays in the page for screen readers');
    await shot('01-default');

    // The rest begins from an arrangement with every module open, the way an agent can set it.
    await api('layout_set', {areas: ARRANGED, collapsed: []});
    await ui.reload(); await open(ui);
    assert.deepEqual(await rows('top'), ARRANGED.top); assert.deepEqual(await side('left'), ARRANGED.left); assert.deepEqual(await rows('bottom'), []);

    // --- Collapsed to its name, and opened again ------------------------------------------------------------------------
    const idle = (await stageBox()).y;
    await title('markup').click();
    await settled(l => l.collapsed.includes('markup'), 'the collapse to be saved');
    assert.ok(await ui.locator('.markup-bar:not(.measure-bar)').isHidden());
    assert.equal(await title('markup').getAttribute('aria-expanded'), 'false');
    // The guidance and the settings of the tool in hand stay with the drawing tools that are still on show.
    assert.ok(await ui.locator('.measure-bar .markup-hint').isVisible());
    await ui.locator('[data-zoom="0"]').focus(); await ui.keyboard.press('d');
    assert.equal(await tool('dimension').getAttribute('aria-pressed'), 'true');
    assert.match(await ui.locator('.measure-bar .markup-hint').innerText(), /\S/);
    await ui.keyboard.press('Escape');
    await title('measure').click();
    await settled(l => l.collapsed.length === 2, 'both collapses to be saved');
    assert.ok(await ui.locator('.markup-hint').isHidden() && await tool('dimension').isHidden());
    assert.ok((await stageBox()).y < idle - 30, 'the sheet gains the room');
    await title('measure').click(); await title('markup').click();
    await settled(l => !l.collapsed.length, 'the opening to be saved');
    assert.ok(await ui.locator('.markup-bar:not(.measure-bar) .markup-hint').isVisible());
    assert.equal(await ui.locator('.measure-bar .markup-hint').count(), 0);
    assert.equal((await stageBox()).y, idle);

    // --- Hidden from its handle, shown again from the Layout menu ---------------------------------------------------------
    await grip('comments').click();
    assert.equal(await ui.locator('.markup-menu').getAttribute('aria-label'), 'Comments & pins module');
    await item('Hide').click();
    await settled(l => l.hidden.includes('comments'), 'the hiding to be saved');
    assert.ok(await frame('comments').isHidden());
    assert.equal(await ui.locator('#layout-button').getAttribute('data-hidden'), '1');
    assert.deepEqual(await rows('top'), [['pdf', 'sheet'], ['markup'], ['measure']]);
    assert.equal(await ui.locator('[data-addpin]').count(), 1, 'its controls stay in the page for the scripts that use them');
    await ui.locator('#layout-button').click();
    assert.equal(await ui.locator('.markup-menu').getAttribute('aria-label'), 'Layout');
    await item('Show Comments & pins').click();
    await settled(l => !l.hidden.length, 'the module to be shown again');
    assert.deepEqual(await rows('top'), ARRANGED.top);
    assert.equal(await ui.locator('#layout-button').getAttribute('data-hidden'), '');
    // The measuring tools have no switch of their own on the markup bar: their module is hidden and shown like any
    // other, and a measuring shortcut brings it back.
    assert.equal(await ui.locator('.markup-bar [data-act="measure"]').count(), 0);
    await grip('measure').click(); await item('Hide').click();
    await settled(l => l.hidden.includes('measure'), 'the measuring tools to be hidden');
    assert.ok(await frame('measure').isHidden());
    await ui.locator('[data-zoom="0"]').focus(); await ui.keyboard.press('d');
    await settled(l => !l.hidden.length, 'the measuring tools to be shown');
    assert.ok(await frame('measure').isVisible());
    assert.equal(await tool('dimension').getAttribute('aria-pressed'), 'true');
    await ui.keyboard.press('Escape');

    // --- Carried to another dock with the pointer -------------------------------------------------------------------------
    const leftDock = await box(ui.locator('.dock-left'));
    await carry('measure', leftDock.x + leftDock.width / 2, leftDock.y + leftDock.height - 30, {drop: false});
    assert.ok(await ui.locator('#workspace').evaluate(n => n.classList.contains('arranging')));
    assert.ok(await ui.locator('.dock-left').evaluate(n => n.classList.contains('target')), 'the dock under the pointer is marked');
    assert.equal(await ui.locator('.module-ghost').innerText(), 'Measure');
    { const mark = await box(ui.locator('.drop-mark')); assert.ok(mark.width > 100 && mark.height >= 2, 'a line shows where it will go'); }
    await shot('02-carrying');
    await ui.mouse.up();
    await settled(l => l.areas.left.at(-1) === 'measure', 'the measuring tools to be docked on the left');
    assert.deepEqual(await side('left'), ['project', 'filters', 'pages', 'measure']);
    assert.deepEqual(await rows('top'), [['pdf', 'sheet'], ['markup'], ['comments']]);
    assert.equal(await frame('measure').getAttribute('data-area'), 'left');
    assert.equal(await ui.locator('.module-ghost, .drop-mark').count(), 0);
    assert.ok(!await ui.locator('#workspace').evaluate(n => n.classList.contains('arranging')));
    assert.ok((await box(frame('measure'))).width <= leftDock.width, 'it takes the shape of a side panel');
    assert.ok(await tool('dimension').isVisible());
    await shot('03-measure-on-the-left');
    // The click that ends a carry does not open the handle's menu, and Escape calls a carry off.
    assert.equal(await ui.locator('.markup-menu').count(), 0);
    await carry('comments', leftDock.x + 80, leftDock.y + 200, {drop: false});
    await ui.keyboard.press('Escape');
    assert.ok(!await ui.locator('#workspace').evaluate(n => n.classList.contains('arranging')));
    await ui.mouse.up();
    assert.deepEqual(await rows('top'), [['pdf', 'sheet'], ['markup'], ['comments']]);
    assert.deepEqual((await saved()).areas.left, ['project', 'filters', 'pages', 'measure']);

    // The arrangement is saved with the workspace: it is there again when the page is opened afresh.
    await ui.reload(); await open(ui);
    assert.deepEqual(await side('left'), ['project', 'filters', 'pages', 'measure']);
    assert.deepEqual(await rows('top'), [['pdf', 'sheet'], ['markup'], ['comments']]);

    // --- Moved among its neighbours from the keyboard -----------------------------------------------------------------------
    await grip('measure').focus(); await ui.keyboard.press('Alt+ArrowUp');
    await settled(l => l.areas.left.join() === 'project,filters,measure,pages', 'the module to move up one place');
    assert.deepEqual(await side('left'), ['project', 'filters', 'measure', 'pages']);
    assert.ok(await grip('measure').evaluate(n => n === document.activeElement), 'its handle keeps the focus');
    await grip('sheet').focus(); await ui.keyboard.press('Alt+ArrowLeft');
    await settled(l => l.areas.top[0].join() === 'sheet,pdf', 'the module to move one place earlier in its row');
    await ui.keyboard.press('Alt+ArrowRight');
    await settled(l => l.areas.top[0].join() === 'pdf,sheet', 'the module to move back');

    // --- Placed within a row, and in a row of its own -------------------------------------------------------------------------
    { const b = await box(frame('pdf')); await carry('sheet', b.x + 20, b.y + b.height / 2); }
    await settled(l => l.areas.top[0].join() === 'sheet,pdf', 'the sheet controls to come before the PDF controls');
    assert.deepEqual(await rows('top'), [['sheet', 'pdf'], ['markup'], ['comments']]);
    { const top = await box(ui.locator('.dock-top')); await carry('measure', top.x + 300, top.y + top.height - 2); }
    await settled(l => l.areas.top.length === 4, 'a new row at the foot of the top dock');
    assert.deepEqual(await rows('top'), [['sheet', 'pdf'], ['markup'], ['comments'], ['measure']]);
    assert.deepEqual(await side('left'), ['project', 'filters', 'pages']);
    // An empty dock shows itself as a strip along its edge while something is carried.
    { const middle = await box(ui.locator('.center')); await carry('comments', middle.x + middle.width / 2, middle.y + middle.height - 12, {drop: false}); }
    assert.ok(await ui.locator('.dock-bottom').evaluate(n => n.classList.contains('target')));
    await ui.mouse.up();
    await settled(l => l.areas.bottom.length === 1, 'the comment controls to be docked at the bottom');
    assert.deepEqual(await rows('bottom'), [['comments']]);
    { const stage = await stageBox(), bottom = await box(ui.locator('.dock-bottom')); assert.ok(near(stage.y + stage.height, bottom.y), 'the sheet ends where the bottom dock begins'); }
    await shot('04-bottom-dock');

    // --- Floating over the sheet, and snapping into line ------------------------------------------------------------------------
    let stage = await stageBox();
    await carry('sheet', stage.x + 420, stage.y + 260);
    await settled(l => 'sheet' in l.floating, 'the sheet controls to float');
    assert.deepEqual(await floating(), ['sheet']);
    assert.equal(await frame('sheet').getAttribute('data-area'), 'float');
    { const b = await box(frame('sheet')); assert.ok(near(b.x, stage.x + 406, 1.5) && near(b.y, stage.y + 246, 1.5), 'it comes to rest where it was let go: ' + JSON.stringify(b)); }
    await carry('pdf', stage.x + 700, stage.y + 420);
    await settled(l => 'pdf' in l.floating && l.areas.top.length === 2, 'the PDF controls to float');
    assert.deepEqual(await rows('top'), [['markup'], ['measure']]);
    assert.ok(await ui.locator('#pagepick').isVisible() && await ui.locator('#docpick').isVisible(), 'floating controls keep working');
    // Brought near the foot of another floating module, it lines up under it.
    { const s = await box(frame('sheet')), p = await box(frame('pdf')), [gx, gy] = await centre(grip('pdf'));
      await carry('pdf', gx + (s.x + 2 - p.x), gy + (s.y + s.height + 10 - p.y));
      await settled(l => near(l.floating.pdf.x * 1500, s.x, 1.5), 'the PDF controls to line up with the sheet controls');
      const after = await box(frame('pdf'));
      assert.ok(near(after.x, s.x) && near(after.y, s.y + s.height + 6), 'under it, a small gap apart: ' + JSON.stringify([s, after])); }
    // Brought near the edge of the sheet area, it comes to rest against it.
    { const area = await box(ui.locator('.center > main')), s = await box(frame('sheet')), [gx, gy] = await centre(grip('sheet'));
      await carry('sheet', gx + (area.x + 13 - s.x), gy + (area.y + 1 - s.y));
      await settled(l => near(l.floating.sheet.x * 1500, area.x + 6, 1.5), 'the sheet controls to rest against the edge of the sheet area');
      const after = await box(frame('sheet'));
      assert.ok(near(after.x, area.x + 6) && near(after.y, area.y + 6), 'in the corner of the sheet area: ' + JSON.stringify([area, after])); }
    await shot('05-floating');
    // A smaller window keeps every floating module wholly in view.
    await ui.setViewportSize({width: 1000, height: 640});
    await until(async () => { const a = await box(ui.locator('#workspace')), p = await box(frame('pdf')); return p.x + p.width <= a.x + a.width + .5 && p.y + p.height <= a.y + a.height + .5; }, 'the floating module to stay in view');
    await ui.setViewportSize({width: 1500, height: 1000});
    // From its handle's menu a floating module goes back into a dock.
    await grip('pdf').click(); await item('Dock at the top').click();
    await settled(l => !('pdf' in l.floating), 'the PDF controls to dock again');
    assert.deepEqual(await rows('top'), [['markup'], ['measure'], ['pdf']]);

    // --- Locked in place -------------------------------------------------------------------------------------------------------
    await grip('markup').click(); await item('Lock in place').click();
    await settled(l => l.locked.includes('markup'), 'the lock to be saved');
    assert.match(await grip('markup').getAttribute('aria-label'), /locked in place/);
    await carry('markup', leftDock.x + 100, leftDock.y + 300);
    assert.match(await flashed(), /Markup is locked in place/);
    assert.deepEqual(await rows('top'), [['markup'], ['measure'], ['pdf']]);
    assert.match((await api('layout_set', {module: 'markup', to: 'bottom'}, 409)).error, /locked in place/);
    assert.equal(await ui.locator('.markup-menu').count(), 0, 'a carry that was refused opens no menu');
    await ui.waitForTimeout(400);                         // past the moment in which a click on the handle counts as the end of a carry
    await grip('markup').click();
    assert.ok(await item('Dock at the bottom').isDisabled() && await item('Float over the sheet').isDisabled(), 'a locked module offers no move');
    await item('Unlock').click();
    await settled(l => !l.locked.length, 'the unlocking to be saved');
    await ui.locator('#layout-button').click(); await item('Lock every module').click();
    await settled(l => l.locked.length === IDS.length, 'every module to be locked');
    await ui.locator('#layout-button').click(); await item('Unlock every module').click();
    await settled(l => !l.locked.length, 'every module to be unlocked');

    // --- The width of a side dock ------------------------------------------------------------------------------------------------
    { const [x, y] = await centre(ui.locator('.dock-sizer[data-size="left"]'));
      await ui.mouse.move(x, y); await ui.mouse.down(); await ui.mouse.move(280, y, {steps: 4}); await ui.mouse.move(300, y, {steps: 4}); await ui.mouse.up(); }
    await settled(l => l.sizes.left === 300, 'the wider left dock to be saved');
    assert.ok(near((await box(ui.locator('.dock-left'))).width, 300));
    await ui.locator('.dock-sizer[data-size="left"]').focus(); await ui.keyboard.press('ArrowLeft');
    await settled(l => l.sizes.left === 284, 'the arrow key to narrow the dock');

    // --- An agent rearranges the screen, and the screen follows -------------------------------------------------------------------
    await api('layout_set', {module: 'filters', to: 'right'});
    await until(async () => (await side('right')).join() === 'filters', 'the screen to follow the agent', 120);
    assert.deepEqual(await side('left'), ['project', 'pages']);
    await api('layout_set', {collapsed: ['project'], hidden: ['measure']});
    await until(async () => await frame('measure').isHidden() && await title('project').getAttribute('aria-expanded') === 'false', 'the screen to follow the agent again', 120);
    await shot('06-agent');

    // --- Back to the default -------------------------------------------------------------------------------------------------------
    await ui.locator('#layout-button').click(); await item('Reset to the default layout').click();
    await settled(l => JSON.stringify(l.areas) === JSON.stringify(DEFAULT), 'the default arrangement to be saved');
    // The server has the default before the page hears back and says so: wait for the message itself.
    await until(async () => /back to its default/.test(await flashed()), 'the reset to be announced');
    { const l = await saved(); assert.deepEqual([l.floating, l.hidden, l.collapsed, l.locked, l.sizes], [{}, [], DEFAULT_COLLAPSED, [], {left: 180, right: 300}]); }
    assert.deepEqual(await rows('top'), DEFAULT.top); assert.deepEqual(await side('left'), DEFAULT.left);
    assert.deepEqual([await rows('bottom'), await side('right'), await floating()], [DEFAULT.bottom, [], []]);
    assert.equal((await stageBox()).y, startingStage);

    // --- Keys go to the sheet from the sheet's own modules, never from a text field -----------------------------------------------
    await ui.locator('[data-zoom="0"]').focus(); await ui.keyboard.press('r');
    assert.equal(await tool('rectangle').getAttribute('aria-pressed'), 'true');
    await ui.keyboard.press('Escape');
    assert.equal(await tool('select').getAttribute('aria-pressed'), 'true');
    await title('filters').click(); await settled(l => !l.collapsed.includes('filters'), 'the filters to open');      // the search box is in them
    await ui.locator('#query').focus(); await ui.keyboard.type('r');
    assert.equal(await tool('select').getAttribute('aria-pressed'), 'true', 'typing in the search box is typing');
    assert.equal(await ui.locator('#query').inputValue(), 'r');
    await ui.locator('#query').fill(''); await ui.locator('#query').dispatchEvent('input');
    await title('filters').click(); await settled(l => l.collapsed.includes('filters'), 'the filters to fold away again');

    // --- The other views keep only the modules that serve them ------------------------------------------------------------------------
    await ui.locator('[data-mode="register"]').click();
    for (const id of ['pdf', 'sheet', 'comments', 'markup', 'measure', 'pages']) assert.ok(await frame(id).isHidden(), id + ' belongs to an open sheet');
    assert.ok(await frame('project').isVisible() && await frame('filters').isVisible());
    assert.ok(!await ui.locator('#workspace').evaluate(n => n.classList.contains('has-top')));
    assert.equal(await ui.locator('#title').innerText(), 'Register');
    await ui.locator('[data-mode="sheet"]').click(); await ui.locator('.markup-over').waitFor();
    assert.deepEqual(await rows('top'), DEFAULT.top);
    assert.equal(await ui.locator('.markup-bar:not(.measure-bar) .markup-row:first-child [data-tool]').count(), 14);

    // --- A PDF is added to the review and removed from it -------------------------------------------------------------------------------
    const plans = Buffer.from(await (await fetch(base + '/file/R/PLANS')).arrayBuffer());
    await ui.locator('[data-addpdf]').click();
    assert.equal(await ui.locator('#mt').innerText(), 'Add a PDF');
    await ui.locator('#sendfile').click();
    assert.equal(await ui.locator('#setmsg').innerText(), 'Choose a file first.');
    await ui.locator('#upload').setInputFiles({name: 'second set.pdf', mimeType: 'application/pdf', buffer: Buffer.concat([plans, Buffer.from('\n% another copy\n')])});
    await ui.locator('#sendfile').click();
    await ui.locator('#viewsource').click();
    await until(async () => await ui.locator('#docpick option').count() === 2, 'the new PDF in the list');
    const added = (await api('sources_list', {review: 'R'})).find(s => s.name === 'second set.pdf');
    assert.ok(added && added.pages.length === 2);
    assert.equal(await ui.locator('#docpick').inputValue(), added.id, 'the new PDF opens at once');
    await ui.locator('.markup-over').waitFor();
    // Comments are review records: while one is pinned on the PDF, it stays.
    const pinned = await api('comment_create', {review: 'R', comment: {text: 'Check this sheet.', doc: added.id, page: 1, x: .5, y: .5}});
    await api('markup_create', {review: 'R', markup: {doc: added.id, page: 1, type: 'rectangle', rect: [.2, .2, .4, .3]}});
    await ui.locator('#queue [data-jump="' + pinned.id + '"]').waitFor({state: 'attached'});      // in the Filters module, collapsed by default
    await ui.locator('[data-removepdf]').click();
    assert.match(await ui.locator('#mb').innerText(), /cannot be removed yet: 1 comment is pinned on it/);
    await ui.locator('#keep-pdf').click();
    assert.match((await api('source_remove', {review: 'R', id: added.id}, 409)).error, /1 comment is on this source/);
    await api('comment_delete', {review: 'R', id: pinned.id, version: pinned.version});
    await ui.locator('#queue [data-jump="' + pinned.id + '"]').waitFor({state: 'detached'});
    await ui.locator('[data-removepdf]').click();
    await until(async () => /1 markup or measurement is drawn on it/.test(await ui.locator('#pdf-uses').innerText()), 'the count of what is drawn on the PDF');
    await ui.locator('#keep-pdf').click();
    assert.equal(await ui.locator('#docpick option').count(), 2, 'keeping it changes nothing');
    removing = true;
    await ui.locator('[data-removepdf]').click(); await ui.locator('#drop-pdf').click();
    await until(async () => await ui.locator('#docpick option').count() === 1, 'the PDF to leave the list');
    assert.match(await flashed(), /second set\.pdf was removed from this review/);
    assert.equal(await ui.locator('#docpick').inputValue(), 'PLANS');
    assert.ok(!(await api('sources_list', {review: 'R'})).some(s => s.id === added.id));
    assert.equal((await fetch(base + '/file/R/PLANS')).status, 200, 'the other PDF is untouched');
    await ui.locator('.markup-over').waitFor();
    // Another reviewer removing the PDF that is open turns this screen to what is left.
    await api('source_remove', {review: 'R', id: 'PLANS'});
    await until(async () => /This review has no PDF yet/.test(await ui.locator('#body').innerText()), 'the screen to follow the removal', 120);
    for (const id of ['pdf', 'sheet', 'comments', 'markup', 'measure', 'pages']) assert.ok(await frame(id).isHidden());
    await ui.locator('#body [data-addpdf]').click();
    await ui.locator('#upload').setInputFiles({name: 'plans again.pdf', mimeType: 'application/pdf', buffer: plans});
    await ui.locator('#sendfile').click(); await ui.locator('#viewsource').click();
    await ui.locator('.markup-over').waitFor();
    assert.deepEqual(await rows('top'), DEFAULT.top);
    await shot('07-pdf-added-again');
    assert.deepEqual(errors, []);

    // --- On a phone the modules stack in one order; they are collapsed and hidden, not moved -------------------------------------------------
    const phone = await browser.newContext({viewport: {width: 390, height: 844}});
    const small = await phone.newPage(); watch(small);
    await small.addInitScript(() => localStorage.setItem('review.live.follow', 'off'));
    await small.goto(base); await open(small);
    const tops = await small.evaluate(() => Object.fromEntries([...document.querySelectorAll('.center .module')].map(m => [m.dataset.module, Math.round(m.getBoundingClientRect().top)])));
    assert.deepEqual(Object.keys(tops).sort((a, b) => tops[a] - tops[b]), ['pdf', 'sheet', 'comments', 'markup', 'measure']);
    assert.equal(await small.locator('.module-grip:visible').count(), 0, 'no handles on a phone');
    assert.ok(await small.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'nothing runs off the side');
    await small.locator('.module[data-module="markup"] .module-title').click();
    await settled(l => l.collapsed.includes('markup'), 'the collapse on the phone to be saved');
    assert.ok(await small.locator('.markup-bar:not(.measure-bar)').isHidden());
    await small.locator('.module[data-module="markup"] .module-title').click();
    await settled(l => l.collapsed.join() === DEFAULT_COLLAPSED.join(), 'the opening on the phone to be saved');
    await small.locator('#layout-button').click();
    assert.equal(await small.locator('.markup-menu [role=menuitem]', {hasText: 'Lock every module'}).count(), 0);
    await small.locator('.markup-menu [role=menuitem]', {hasText: 'Hide Measure'}).click();
    await settled(l => l.hidden.join() === 'measure', 'the hiding on the phone to be saved');
    assert.ok(await small.locator('.module[data-module="measure"]').isHidden());
    await small.locator('#layout-button').click();
    await small.locator('.markup-menu [role=menuitem]', {hasText: 'Show Measure'}).click();
    await settled(l => !l.hidden.length, 'the showing on the phone to be saved');
    assert.ok(await small.locator('.module[data-module="filters"]').isHidden(), 'the filters wait behind their button');
    await small.locator('.mobile-menu').click();
    assert.ok(await small.locator('.module[data-module="filters"]').isVisible() && await small.locator('.module[data-module="project"] .module-title').isVisible());
    if (shots) await small.screenshot({path: path.join(shots, '08-phone.png'), fullPage: true});
    assert.deepEqual((await saved()).areas, DEFAULT, 'the phone leaves the saved arrangement alone');
    assert.deepEqual(errors, []);
    console.log('Module docks, carrying, floating and snapping, collapse, hide, lock, dock width, agent changes, reset, keys, other views, PDF add and remove, and the phone layout passed.');
  } catch (problem) {
    if (shots && ui) await ui.screenshot({path: path.join(shots, 'failure.png')}).catch(() => {});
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

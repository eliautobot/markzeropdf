// Open a PDF made outside MarkZeroPDF. Use real input, not the API, to change the imported annotations.
const assert = require('node:assert/strict');
const {execFileSync, spawn} = require('node:child_process');
const {once} = require('node:events');
const path = require('node:path');
const {createInterface} = require('node:readline');
const {chromium} = require('playwright-core');
const python = process.env.PYTHON || 'python';

const buffer = execFileSync(python, ['-B', '-c', `
import pymupdf as pdf, sys
with pdf.open() as doc:
    p = doc.new_page(width=800, height=400)
    p.draw_rect((20, 10, 60, 30), color=None, fill=(0,0,0))
    p.add_freetext_annot((320, 80, 600, 160), "Check inlet", fontsize=18)
    a = p.add_rect_annot((80, 80, 240, 160))
    a.set_colors(stroke=(1,0,0), fill=(1,0,0))
    a.update()
    locked = p.add_circle_annot((640, 200, 720, 280))
    locked.set_colors(stroke=(0,0,1), fill=(0,0,1))
    locked.set_flags(pdf.PDF_ANNOT_IS_LOCKED | pdf.PDF_ANNOT_IS_PRINT)
    locked.update()
    sys.stdout.buffer.write(doc.tobytes())
`], {windowsHide: true});

(async () => {
  const service = spawn(python, ['-B', path.join(__dirname, 'provider_fixture.py')],
    {stdio: ['pipe', 'pipe', 'inherit'], windowsHide: true});
  const stopped = once(service, 'exit');
  let browser;
  try {
    const [base] = await Promise.race([once(createInterface({input: service.stdout}), 'line'),
      stopped.then(() => { throw Error('Service exited before start'); })]);
    browser = await chromium.launch({channel: process.env.BROWSER_CHANNEL || (process.platform === 'win32' ? 'msedge' : undefined)});
    const ui = await browser.newPage({viewport: {width: 1500, height: 1100}});
    const errors = [];
    ui.on('pageerror', e => errors.push(e.message));
    await ui.addInitScript(() => localStorage.setItem('review.live.follow', 'off'));
    await ui.goto(base);
    await ui.locator('#open-pdf-file').setInputFiles({name: 'Outside review.pdf', mimeType: 'application/pdf', buffer});
    const canvas = ui.locator('#paper canvas').first(), layer = ui.locator('.markup-over');
    await canvas.waitFor();
    const review = await ui.locator('#review').inputValue();
    const list = async () => {
      const r = await fetch(base + '/api/markups_list', {method: 'POST', headers: {'Content-Type': 'application/json',
        'X-Client': 'dashboard', 'Origin': base}, body: JSON.stringify({review, page: 1})});
      assert.equal(r.status, 200);
      return r.json();
    };
    const until = async (condition, what) => {
      for (let n = 0; n < 80; n++) {
        if (condition(await list())) return;
        await ui.waitForTimeout(100);
      }
      assert.fail('Timed out waiting for ' + what);
    };
    const rows = await list();
    assert.deepEqual(rows.map(m => m.type).sort(), ['rectangle', 'text'], 'only the unlocked annotations are editable');
    const box = rows.find(m => m.type === 'rectangle'), note = rows.find(m => m.type === 'text');
    const group = id => layer.locator('g.markup[data-id="' + id + '"]');
    const point = async (x, y) => {
      const b = await layer.boundingBox();
      return [b.x + x * b.width, b.y + y * b.height];
    };
    // The base canvas must still show page content and the locked circle, but *not* either editable appearance.
    const checkBase = async () => {
      const samples = await canvas.evaluate(c => {
        const ctx = c.getContext('2d');
        const rgb = (x, y) => Array.from(ctx.getImageData(c.width * x, c.height * y, 1, 1).data).slice(0, 3);
        const area = ctx.getImageData(c.width * .39, c.height * .19, c.width * .37, c.height * .22).data;
        return [rgb(.05, .05), rgb(.85, .60), rgb(.2, .3), area.every(byte => byte === 255)];
      });
      assert.deepEqual(samples, [[0,0,0], [0,0,255], [255,255,255], true], 'no ghost text or rectangle in the base PDF');
    };
    await group(box.id).waitFor({state: 'attached'});
    await group(note.id).waitFor({state: 'attached'});
    await checkBase();
    await ui.locator('.markup-bar [data-tool="select"]').click();
    await ui.mouse.click(...await point(.2, .3));
    await layer.locator('g.markup.selected[data-id="' + box.id + '"]').waitFor({state: 'attached'});
    await ui.mouse.move(...await point(.2, .3));
    await ui.mouse.down();
    await ui.mouse.move(...await point(.2, .65), {steps: 8});
    await ui.mouse.up();
    const moved = m => m.id === box.id && Math.abs(m.rect[1] - .55) < .02;
    await until(ms => ms.some(moved), 'the box to move');
    await ui.keyboard.press('Delete');
    await group(box.id).waitFor({state: 'detached'});
    await until(ms => ms.length === 1 && ms[0].id === note.id, 'deletion');
    await checkBase();
    await ui.keyboard.press('Control+z');
    await until(ms => ms.length === 2 && ms.some(moved), 'undo to restore the moved box');
    await ui.mouse.dblclick(...await point(.45, .25));
    const editor = ui.locator('textarea.markup-editor');
    await editor.waitFor();
    assert.equal(await editor.inputValue(), 'Check inlet');
    await editor.fill('Inlet verified');
    await ui.keyboard.press('Control+Enter');
    await until(ms => ms.some(m => m.id === note.id && m.text === 'Inlet verified'), 'the text edit');
    await checkBase();
    assert.deepEqual(errors, []);
    console.log('Outside PDF: selection, drag, delete, undo, text editing and no duplicate appearances passed.');
  } finally {
    if (browser) await browser.close();
    service.stdin.end();
    await stopped;
  }
})().catch(error => { console.error(error); process.exitCode = 1; });

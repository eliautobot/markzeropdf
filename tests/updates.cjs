// New versions in the dashboard: the notice, Update now with its progress, hiding the notice, Workspace > Updates and the
// one-time "Updated to" notice. A local server stands in for GitHub; the fixture records the install instead of doing it.
const {chromium} = require('playwright-core');
const {spawn} = require('node:child_process'), {once} = require('node:events'), {createInterface} = require('node:readline');
const http = require('node:http'), path = require('node:path'), crypto = require('node:crypto');
const assert = require('node:assert/strict');

async function main() {
  const file = Buffer.from('a program zip'.repeat(40000));
  let asked = 0, latest = '0.0.1';
  const github = http.createServer((req, res) => {
    if (req.url === '/repos/eliautobot/markzeropdf/releases/latest') {
      asked++;
      const base = 'http://127.0.0.1:' + github.address().port;
      res.writeHead(200, {'Content-Type': 'application/json'});
      res.end(JSON.stringify({tag_name: 'v' + latest, name: 'MarkZeroPDF ' + latest, draft: false, prerelease: false,
        html_url: 'https://github.com/eliautobot/markzeropdf/releases/tag/v' + latest, body: '## New\n- **Updates** from inside the app\n- Faster pages',
        assets: [{name: 'MarkZeroPDF-' + latest + '-source.zip', size: file.length, browser_download_url: base + '/files/source.zip',
                  digest: 'sha256:' + crypto.createHash('sha256').update(file).digest('hex')}]}));
    } else if (req.url === '/files/source.zip') {
      // Sent in pieces, so that the progress can be seen.
      res.writeHead(200, {'Content-Type': 'application/octet-stream', 'Content-Length': file.length});
      let at = 0; const step = () => { if (at >= file.length) return res.end(); res.write(file.subarray(at, at += 65536)); setTimeout(step, 40); }; step();
    } else { res.writeHead(404); res.end(); }
  });
  github.listen(0, '127.0.0.1'); await once(github, 'listening');
  const fixture = spawn(process.env.PYTHON || 'python', ['-B', path.join(__dirname, 'provider_fixture.py')],
    {stdio: ['pipe', 'pipe', 'inherit'], windowsHide: true, env: {...process.env, REVIEW_TEST_UPDATES: 'http://127.0.0.1:' + github.address().port}});
  const exited = once(fixture, 'exit'); let browser;
  try {
    const [base] = await Promise.race([once(createInterface({input: fixture.stdout}), 'line'), exited.then(() => { throw Error('Fixture exited'); })]);
    browser = await chromium.launch({channel: process.env.BROWSER_CHANNEL || (process.platform === 'win32' ? 'msedge' : undefined), headless: true});
    const page = await browser.newPage(); const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.addInitScript(() => { if (!sessionStorage.getItem('seeded')) { localStorage.setItem('markzeropdf.seen-version', '0.0.0'); sessionStorage.setItem('seeded', '1'); } });
    await page.goto(base);
    const banner = page.locator('#update-banner');
    // This browser last saw 0.0.0, and 0.0.1 is the latest: it says once that MarkZeroPDF was updated.
    await banner.filter({hasText: 'Updated to MarkZeroPDF 0.0.1.'}).waitFor();
    assert.equal(await banner.getByRole('link', {name: 'What’s new'}).getAttribute('href'), 'https://github.com/eliautobot/markzeropdf/releases/tag/v0.0.1');
    assert.equal(await page.evaluate(() => localStorage.getItem('markzeropdf.seen-version')), '0.0.1');
    await banner.locator('[data-update-hide]').click(); await banner.waitFor({state: 'hidden'});
    await page.reload(); await page.waitForTimeout(2500); assert.equal(await banner.isVisible(), false);
    // A new release: Check now in Workspace > Updates finds it, and the notice appears.
    latest = '0.0.2';
    await page.locator('#setup').click();
    const box = page.locator('#updates-settings');
    await box.locator('#update-status').filter({hasText: 'You have the latest version.'}).waitFor();
    await box.locator('#update-recheck').click();
    await box.locator('#update-status').filter({hasText: 'Version 0.0.2 is available.'}).waitFor();
    await banner.filter({hasText: 'MarkZeroPDF 0.0.2 is available.'}).waitFor();
    assert.equal(asked, 2);
    await page.keyboard.press('Escape');
    // Hiding it keeps it away for a day in this browser, also after a reload.
    await banner.locator('[data-update-hide]').click(); await banner.waitFor({state: 'hidden'});
    await page.reload(); await page.waitForTimeout(2500); assert.equal(await banner.isVisible(), false);
    await page.evaluate(() => localStorage.removeItem('markzeropdf.update.dismissed')); await page.reload();
    await banner.filter({hasText: '0.0.2'}).waitFor();
    // Update now: the notes, then the download with its progress, the check, and the restart.
    await banner.getByRole('button', {name: 'Update now'}).click();
    const dialog = page.locator('#modal');
    await dialog.getByText('Updates from inside the app').waitFor();
    assert.match(await dialog.innerText(), /You have version 0\.0\.1\. The update is [\d.]+ MB\. Your projects, documents and settings stay as they are\./);
    await dialog.getByRole('button', {name: 'Download and install'}).click();
    await dialog.locator('.update-step').filter({hasText: /Downloading… [\d.]+ MB of [\d.]+ MB/}).waitFor();
    await dialog.locator('.update-step').filter({hasText: 'Version 0.0.2 is in place. Restarting MarkZeroPDF…'}).waitFor({timeout: 20000});
    assert.equal(await dialog.locator('.update-bar span').evaluate(n => n.style.width), '100%');
    await page.keyboard.press('Escape');
    // Workspace > Updates: the version, Check now, and the switch.
    await page.locator('#setup').click();
    await box.getByText('MarkZeroPDF 0.0.1').waitFor();
    await box.locator('#update-status').filter({hasText: 'Version 0.0.2 is available.'}).waitFor();
    await box.locator('#update-check').uncheck();
    await box.locator('#update-status').filter({hasText: 'Checking for new versions is off.'}).waitFor();
    assert.equal(await box.locator('#update-recheck').isDisabled(), true);
    await box.locator('#update-check').check();
    await box.locator('#update-status').filter({hasText: 'Version 0.0.2 is available.'}).waitFor();
    await box.locator('#update-recheck').click();
    await box.locator('#update-status').filter({hasText: 'Version 0.0.2 is available.'}).waitFor();
    assert.deepEqual(errors, []);
    console.log('Update notice, hide for a day, Update now with progress and restart, Workspace > Updates and the updated notice passed.');
  } finally { if (browser) await browser.close(); fixture.stdin.end(); await exited; github.close(); }
}
main().catch(e => { console.error(e); process.exitCode = 1; });

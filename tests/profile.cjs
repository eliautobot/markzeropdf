// A delayed first response used to split chats and connection settings across browser profiles.
const assert=require('node:assert/strict');
const {spawn}=require('node:child_process');
const {once}=require('node:events');
const path=require('node:path');
const {createInterface}=require('node:readline');
const {chromium}=require('playwright-core');

async function main(){
  const fixture=spawn(process.env.PYTHON||'python',['-B',path.join(__dirname,'provider_fixture.py')],{stdio:['pipe','pipe','inherit'],windowsHide:true});
  const finished=once(fixture,'exit');let browser,releaseFirst;
  try{
    const [base]=await Promise.race([once(createInterface({input:fixture.stdout}),'line'),finished.then(()=>{throw Error('Fixture exited')})]);
    browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL||(process.platform==='win32'?'msedge':undefined),headless:true});
    const ctx=await browser.newContext();
    const chat=await ctx.newPage(),settings=await ctx.newPage();
    const held=new Promise(resolve=>{releaseFirst=resolve});
    let firstRequest;
    const firstSeen=new Promise(resolve=>{firstRequest=resolve});
    let statusRequests=0;
    const early=[];
    await ctx.route('**/api/*',async route=>{
      const op=new URL(route.request().url()).pathname.split('/').pop();
      if(op==='inference_status'&&++statusRequests===1){firstRequest();await held}
      else if(/^(assistant|inference|chatgpt|voice)_/.test(op)&&!(await route.request().headerValue('cookie')))early.push(op);
      await route.continue()
    });
    await Promise.all([chat.goto(base),settings.goto(base)]);
    await chat.locator('#assistant-toggle').click();
    await firstSeen;
    await settings.locator('#account').click();
    await settings.locator('#mb').waitFor();
    // Let both browser event loops run while the first response (and its cookie) is withheld.
    await settings.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
    assert.deepEqual(early,[],'A parallel private operation started before the profile cookie was available');
    releaseFirst();
    await settings.locator('[data-providers]').waitFor();
    await chat.waitForFunction(()=>!!localStorage.getItem('review.chat'));
    const existing=await chat.evaluate(()=>localStorage.getItem('review.chat'));
    const read=async page=>page.evaluate(async id=>{
      const response=await fetch('/api/assistant_get',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session:id})});
      return response.status
    },existing);
    assert.equal(await read(settings),200);
    const cookies=(await ctx.cookies()).filter(c=>c.name.startsWith('markzeropdf_session_'));
    assert.equal(cookies.length,1);assert.equal(cookies[0].httpOnly,true);
    assert.deepEqual(early,[]);

    // A transient bootstrap failure can be retried through the connection dialog.
    const other=await browser.newContext(),retry=await other.newPage();await retry.goto(base);
    await retry.route('**/api/inference_status',r=>r.fulfill({status:503,contentType:'application/json',body:'{"error":"Temporary outage"}'}),{times:1});
    await retry.locator('#account').click();await retry.getByText('Temporary outage',{exact:false}).first().waitFor();
    await retry.locator('#mclose').click();await retry.locator('#account').click();await retry.locator('[data-providers]').waitFor();
    assert.equal(await read(retry),404);
    console.log('New browser, concurrent assistant and connection tabs, retained private chat, and failed bootstrap retry passed.');
  }finally{if(releaseFirst)releaseFirst();if(browser)await browser.close();fixture.stdin.end();await finished}
}
main().catch(e=>{console.error(e);process.exitCode=1});


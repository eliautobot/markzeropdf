// Exercise an existing comment thread, delivery races, and cross-client changes in a disposable review.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const path = require('node:path');
const {createInterface} = require('node:readline');
const {chromium} = require('playwright-core');

async function main() {
  const service = spawn(process.env.PYTHON || 'python', ['-B',path.join(__dirname,'provider_fixture.py')], {
    stdio:['pipe','pipe','inherit'],windowsHide:true
  });
  const stopped = once(service,'exit');
  let browser;
  try {
    const [base] = await Promise.race([once(createInterface({input:service.stdout}),'line'),
      stopped.then(()=>{throw Error('Fixture exited before startup')})]);
    const scope = {review:'R',id:'C'};
    async function api(op,args={},client='dashboard',actor='Reviewer') {
      const response = await fetch(base+'/api/'+op,{method:'POST',headers:{
        'Content-Type':'application/json','Origin':base,'X-Client':client,'X-Actor':encodeURIComponent(actor)
      },body:JSON.stringify({...scope,...args})});
      const data = await response.json();
      assert.equal(response.status,200,JSON.stringify(data).slice(0,300));
      return data;
    }
    const incorrect = await api('chat_post',{message:'Use the incorrect sheet reference.'},'workspace-assistant','Workspace assistant');
    const removedElsewhere = await api('chat_post',{message:'Remove from another client.'});
    // Keep the first two messages on an earlier page of the thread.
    for (let n=0;n<249;n++) await api('chat_post',{message:'Earlier note '+n});
    const worker = (op,args) => api(op,args,'api','Assigned worker');
    const {token} = await worker('work_claim',{kind:'agent'});

    browser = await chromium.launch({headless:true,channel:process.env.BROWSER_CHANNEL || (process.platform==='win32'?'msedge':undefined)});
    const ui = await browser.newPage({viewport:{width:1440,height:900}});
    const errors = [];
    ui.on('pageerror',e=>errors.push(e.message));
    await ui.addInitScript(()=>localStorage.setItem('review.live.follow','off'));
    await ui.goto(base);
    await ui.locator('[data-open="R"]').click();
    await ui.locator('[data-mode="misc"]').click();
    // The comment list is in the Filters panel, folded in the default layout.
    await ui.locator('[aria-controls="module-filters"][aria-expanded="false"]').click();
    await ui.locator('#queue [data-jump="C"]').click();
    await ui.locator('.card[data-comment="C"] [data-tab="chat"]').click();
    const chat = ui.locator('.card[data-comment="C"] [data-chat]');
    const message = seq=>chat.locator('[data-message-seq="'+seq+'"]');
    const note = chat.locator('[data-chat-text]');
    await chat.getByText('Messages for the hand-off agent assigned to this comment.').waitFor();
    await message(incorrect.seq).locator('[data-chat-delete]').waitFor();
    assert.match(await message(incorrect.seq).innerText(),/Workspace assistant/);
    await note.fill('Unsaved reviewer draft');
    await message(incorrect.seq).getByRole('button',{name:/Delete pending message/}).click();
    await message(incorrect.seq).waitFor({state:'detached'});
    assert.equal(await note.inputValue(),'Unsaved reviewer draft');
    assert.ok(!(await api('chat_list')).some(m=>m.seq===incorrect.seq));

    await api('chat_delete',{seq:removedElsewhere.seq});
    await message(removedElsewhere.seq).waitFor({state:'detached',timeout:16000});
    assert.equal(await note.inputValue(),'Unsaved reviewer draft');

    await note.fill('Check the latest reference.');
    await chat.locator('[data-send]').click();
    const late = chat.locator('article').filter({hasText:'Check the latest reference.'});
    await late.locator('[data-chat-delete]').waitFor();
    const lateSeq = Number(await late.getAttribute('data-message-seq'));
    await ui.setViewportSize({width:390,height:844});
    const button = late.getByRole('button',{name:/Delete pending message/});
    await button.scrollIntoViewIfNeeded();
    const box = await button.boundingBox();
    assert.ok(box && box.x>=0 && box.x+box.width<=391,'Delete control fits mobile viewport');
    assert.match(await late.innerText(),/Pending delivery/);
    await note.fill('Keep this second draft');
    // The worker receives the message after the reviewer sees Delete and before the delete reaches the server.
    await ui.route('**/api/chat_delete',async route=>{
      assert.equal(route.request().postDataJSON().seq,lateSeq);
      const received = await worker('chat_list',{after:lateSeq-1,token});
      assert.equal(received[0].delivery,'received');
      await route.continue();
    },{times:1});
    await button.click();
    await late.getByText('Received by hand-off agent').waitFor();
    assert.equal(await button.count(),0);
    assert.ok((await chat.locator('[data-chat-error]').innerText()).trim());
    assert.equal(await note.inputValue(),'Keep this second draft');

    const {seq:replySeq} = await worker('chat_post',{message:'The assigned worker reviewed the reference.',token});
    await message(replySeq).waitFor({timeout:16000});
    assert.match(await message(replySeq).innerText(),/Hand-off agent/);
    assert.equal(await message(replySeq).locator('button').count(),0);
    const earlier = chat.locator('article').filter({has:ui.getByText('Earlier note 0',{exact:true})});
    await earlier.getByText('Received by hand-off agent').waitFor();
    assert.equal(await earlier.locator('[data-chat-delete]').count(),0);
    assert.equal(await note.inputValue(),'Keep this second draft');

    await worker('work_release',{token});
    const namedActor='Browser hand-off worker';
    await api('work_claim',{kind:'agent'},'Browser agent',namedActor);
    const {seq:browserNote} = await api('chat_post',{message:'Instructions for the named browser agent.'});
    await message(browserNote).getByText('Pending delivery').waitFor({timeout:16000});
    const named = await browser.newPage({viewport:{width:1280,height:900}});
    named.on('pageerror',e=>errors.push(e.message));
    await named.goto(base+'/?agent='+encodeURIComponent(namedActor));
    await named.locator('[data-open="R"]').click();
    await named.locator('[data-mode="misc"]').click();
    await named.locator('#queue [data-jump="C"]').click();
    assert.equal((await api('chat_list',{after:browserNote-1}))[0].delivery,'pending');
    const cursor=await (await fetch(base+'/live-activity')).json();
    await named.locator('.card[data-comment="C"] [data-tab="chat"]').click();
    await named.locator('[data-message-seq="'+browserNote+'"]').getByText('Received by hand-off agent').waitFor();
    await message(browserNote).getByText('Received by hand-off agent').waitFor({timeout:16000});
    const delta=await (await fetch(base+'/live-activity?instance='+cursor.instance+'&after='+cursor.cursor)).json();
    assert.ok(!delta.events.some(e=>e.op==='chat_list'),'Reading and refreshing the named browser thread must not move another dashboard');
    assert.deepEqual(errors,[]);
    console.log('Pending delete, paginated cross-client updates, mobile action, worker receipt race, protected reply, matching browser-worker delivery and preserved drafts passed.');
  } finally {
    if(browser) await browser.close();
    service.stdin.end();
    await stopped;
  }
}
main().catch(err=>{console.error(err);process.exitCode=1});

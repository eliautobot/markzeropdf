// The composer settles the displayed proposal and shares its saved policy across tabs.
const assert=require('node:assert/strict');
const http=require('node:http'),path=require('node:path');
const {spawn}=require('node:child_process'),{once}=require('node:events'),{createInterface}=require('node:readline');
const {chromium}=require('playwright-core');

async function main(){
  const errors=[];
  const provider=http.createServer(async(req,res)=>{
    try{
      const model='approval-fixture';
      if(req.url==='/v1/models'){res.writeHead(200,{'Content-Type':'application/json'});return res.end(JSON.stringify({data:[{id:model}]}))}
      assert.equal(req.url,'/v1/chat/completions');
      const chunks=[];for await(const c of req)chunks.push(c);
      const body=JSON.parse(Buffer.concat(chunks)),messages=body.messages;
      const {request}=JSON.parse(messages.find(m=>m.role==='user').content);
      const [kind,batch]=request.split(' '),calls=[];
      if(!messages.some(m=>m.role==='tool')){
        function call(name,args){calls.push({id:'f'+calls.length,type:'function',function:{name,arguments:JSON.stringify(args)}})}
        for(const i of [1,2])call('comment_create',{review:'R',comment:{id:batch+'-'+i,text:'Review item '+i}});
        if(kind==='preview')call('request_approval',{})
      }
      const reply={role:'assistant',content:calls.length?null:'Two review items are ready. Would you prefer I not apply these?',tool_calls:calls};
      res.writeHead(200,{'Content-Type':'application/json'});
      res.end(JSON.stringify({choices:[{message:reply,finish_reason:calls.length?'tool_calls':'stop'}]}))
    }catch(e){errors.push(String(e));res.writeHead(500);res.end()}
  });
  provider.listen(0,'127.0.0.1');await once(provider,'listening');
  const fixture=spawn(process.env.PYTHON||'python',['-B',path.join(__dirname,'provider_fixture.py')],{stdio:['pipe','pipe','inherit'],windowsHide:true});
  const ended=once(fixture,'exit');let browser;
  try{
    const [base]=await Promise.race([once(createInterface({input:fixture.stdout}),'line'),ended.then(()=>{throw Error('Fixture exited')})]);
    browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL||(process.platform==='win32'?'msedge':undefined),headless:true});
    const ctx=await browser.newContext({viewport:{width:390,height:844}}),p=await ctx.newPage();
    p.on('pageerror',e=>errors.push(e.message));await p.goto(base);
    const api=(op,args={})=>p.evaluate(async([op,args])=>{
      const r=await fetch('/api/'+op,{method:'POST',headers:{'Content-Type':'application/json','X-Client':'dashboard'},body:JSON.stringify(args)});
      const body=await r.json();if(!r.ok)throw Error(body.error);return body
    },[op,args]);
    await api('inference_status');await api('inference_save',{url:'http://127.0.0.1:'+provider.address().port+'/v1',label:'Test endpoint',model:'approval-fixture'});
    await p.locator('[data-open="R"]').click();await p.locator('#assistant-toggle').click();
    await p.locator('#agent-model option[value="approval-fixture"]').waitFor({state:'attached'});
    const mode=p.locator('#agent-approval'),text=p.locator('#agent-message'),last=p.locator('#conversation article').last();
    await p.waitForFunction(()=>!!localStorage.getItem('review.chat')&&!document.querySelector('#agent-approval').disabled);
    const session=await p.evaluate(()=>localStorage.getItem('review.chat'));
    const snapshot=()=>api('assistant_get',{session});
    const send=async words=>{await text.fill(words);await p.getByRole('button',{name:'Send message',exact:true}).click()};
    const records=async prefix=>(await api('comments_list',{review:'R'})).filter(r=>r.id.startsWith(prefix+'-')).length;
    const proposal=async words=>{await send(words);await last.locator('[data-confirm]').waitFor();return (await snapshot()).turns.at(-1).id};
    assert.equal(await mode.inputValue(),'manual');await proposal('batch FIRST');
    assert.match(await last.locator('.turn-approval').innerText(),/apply/i);
    for(const ambiguous of ["don't apply yet","yes, but leave the first one open","apply only the first","what would change?"]){
      await send(ambiguous);await p.locator('#agent-status').filter({hasText:'proposal is still open'}).waitFor();
      assert.equal((await snapshot()).turns.at(-1).status,'pending')
    }
    assert.equal(await records('FIRST'),0);
    await mode.selectOption('auto');await p.locator('#agent-status').filter({hasText:'still needs your decision'}).waitFor();
    assert.equal((await snapshot()).approval_mode,'auto');assert.equal(await records('FIRST'),0);
    await send('Yes, please apply all of the proposed changes.');await last.getByText('Applied',{exact:true}).waitFor();
    assert.equal((await snapshot()).turns.at(-1).approved_via,'chat');assert.equal(await records('FIRST'),2);
    await send('batch SECOND');await last.getByText(/Auto-applied/).waitFor();assert.equal(await records('SECOND'),2);
    await proposal('preview THIRD');await text.fill('yes');
    const peer=await ctx.newPage();await peer.goto(base);await peer.locator('#assistant-toggle').click();
    await peer.locator('[data-cancel]').click();await peer.locator('#conversation strong').getByText('Canceled',{exact:true}).waitFor();
    await p.waitForFunction(()=>document.querySelector('#conversation article:last-of-type strong')?.textContent==='Canceled');
    await peer.locator('#agent-message').fill('preview FOURTH');await peer.locator('#agent-send').click();await peer.locator('[data-confirm]').waitFor();
    // Notify the first tab through the normal preference control; it should now show the replacement proposal.
    await peer.locator('#agent-approval').selectOption('manual');await p.locator('#conversation article').filter({hasText:'preview FOURTH'}).locator('[data-confirm]').waitFor();
    await p.locator('#agent-send').click();await p.locator('#agent-status').filter({hasText:'proposal changed'}).waitFor();
    assert.equal((await snapshot()).turns.at(-1).status,'pending');assert.equal(await records('FOURTH'),0);
    await peer.close();
    await p.route('**/api/inference_models',r=>r.fulfill({status:503,contentType:'application/json',body:'{"error":"Test provider unavailable"}'}));
    await p.reload();await p.locator('#assistant-toggle').click();await last.locator('[data-confirm]').waitFor();
    await send('No, cancel those changes.');await last.getByText('Canceled',{exact:true}).waitFor();
    assert.equal((await snapshot()).turns.at(-1).canceled_via,'chat');assert.equal(await records('FOURTH'),0);
    await mode.selectOption('auto');await p.locator('#agent-status').filter({hasText:'Auto-apply is on'}).waitFor();
    await p.reload();await p.locator('#assistant-toggle').click();await p.waitForFunction(()=>document.querySelector('#agent-approval').value==='auto'&&!document.querySelector('#agent-approval').disabled);
    await p.locator('#new-chat').click();await p.waitForFunction(()=>document.querySelector('#agent-approval').value==='manual'&&!document.querySelector('#agent-approval').disabled);
    assert.ok(await p.locator('#assistant-panel').evaluate(el=>el.scrollWidth<=el.clientWidth+1));assert.deepEqual(errors,[]);
    console.log('Typed approval and cancellation, guarded ambiguous replies, auto batches, explicit previews, stale draft replacement, offline decisions and per-chat preferences passed.')
  }finally{if(browser)await browser.close();fixture.stdin.end();await ended;provider.closeAllConnections();provider.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1});


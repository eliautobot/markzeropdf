const {chromium}=require('playwright-core');
const {once}=require('node:events'),{createInterface}=require('node:readline');
const {spawn}=require('node:child_process'),http=require('node:http'),path=require('node:path');
const assert=require('node:assert/strict');

async function main(){
  const checks=[],errors=[],releasePage=[];
  const pageGates=Array.from({length:2},(_,i)=>new Promise(resolve=>{releasePage[i]=resolve}));
  const call=(name,args,id=name)=>({id,type:'function',function:{name,arguments:JSON.stringify(args)}});
  const provider=http.createServer(async(req,res)=>{
    try{
      assert.equal(req.headers.authorization,'Bearer fixture-key');
      let data={data:[{id:'review-model'}]};
      if(req.method==='POST'){
        assert.equal(req.url,'/v1/chat/completions');
        const chunks=[];for await(const chunk of req)chunks.push(chunk);
        const p=JSON.parse(Buffer.concat(chunks)),tools=p.tools.map(t=>t.function.name);
        let calls=[],content=null;
        if(tools.includes('connection_check')){calls=[call('connection_check',{})];checks.push('probe')}
        else if(tools.includes('submit_proposal')){
          if(!p.messages.some(m=>m.role==='tool'))calls=[call('read_source',{id:'N'})];
          else {calls=[call('submit_proposal',{action:'Use note N.',response:'Reviewed the note.',references:[{id:'N',page:1}]})];checks.push('handoff')}
        }else if(tools.includes('page_findings')){
          assert.ok(p.messages.some(m=>Array.isArray(m.content)&&m.content.some(x=>x.type==='image_url')));
          const index=checks.filter(c=>c==='scan').length;checks.push('scan');await pageGates[index];
          calls=[call('page_findings',{items:[{text:'Clarify slope.',x:.3,y:.7,origin:'reviewer_markup'}]})]
        }else{
          assert.ok(['scan_pdf','project_create','comment_update','open_view','review_create'].every(t=>tools.includes(t)));
          if(p.messages.some(m=>m.role==='tool'))content='The two pins are ready for review.';
          else calls=[call('scan_pdf',{review:'R',id:'PLANS',mode:'markup'})];
        }
        data={choices:[{finish_reason:calls.length?'tool_calls':'stop',message:{role:'assistant',content,tool_calls:calls}}]};
      }else assert.equal(req.url,'/v1/models');
      res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify(data));
    }catch(e){errors.push(e.message);res.writeHead(500);res.end()}
  });
  provider.listen(0,'127.0.0.1');await once(provider,'listening');
  const fixture=spawn(process.env.PYTHON||'python',['-B',path.join(__dirname,'provider_fixture.py')],{stdio:['pipe','pipe','inherit'],windowsHide:true});
  const finished=once(fixture,'exit');let browser;
  try{
    const [base]=await Promise.race([once(createInterface({input:fixture.stdout}),'line'),finished.then(()=>{throw Error('Fixture exited')})]);
    const feedId=(await(await fetch(base+'/live-activity')).json()).instance;
    browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL||(process.platform==='win32'?'msedge':undefined),headless:true});
    const viewer=await browser.newPage();await viewer.goto(base);await viewer.locator('#live-toggle[data-ready=true]').waitFor();
    await viewer.locator('#assistant-toggle').click();
    const p=await browser.newPage();p.on('pageerror',e=>errors.push(e.message));
    const modal=p.locator('#mb');
    await p.goto(base);await p.locator('#assistant-toggle').click();await p.locator('#agent-connect').click();
    await modal.getByRole('button',{name:'Add connection'}).click();
    await modal.locator('[name=preset]').selectOption('LM Studio');assert.match(await modal.locator('[name=url]').inputValue(),/:1234\/v1$/);
    await modal.locator('[name=preset]').selectOption('Custom endpoint');
    await modal.locator('[name=label]').fill('Test inference');
    await modal.locator('[name=url]').fill('http://127.0.0.1:'+provider.address().port+'/v1');
    await modal.locator('[name=secret]').fill('fixture-key');await modal.getByText('Save and use').click();
    await modal.getByText('Test connection',{exact:true}).click();await modal.getByText('Tool calling verified with review-model.').waitFor();
    await p.locator('#mclose').click();await p.locator('#agent-model option[value="review-model"]').waitFor({state:'attached'});
    await p.locator('#agent-message').fill('Scan the two sheets for reviewer markups.');await p.locator('#agent-send').click();
    for(let n=1;n<=2;n++){
      await viewer.waitForFunction(n=>document.querySelector('#pagepick.live-target')?.value===String(n)&&document.querySelector('#live-phase').textContent==='Analyzing'&&document.querySelector('#live-action').textContent.includes('Inspect sheet'),n,{timeout:12000});
      releasePage[n-1]()
    }
    await viewer.locator('#live-phase').filter({hasText:'Awaiting approval'}).waitFor();
    try{await p.getByRole('button',{name:'Apply changes'}).click({timeout:15000})}catch(error){throw Error((await p.locator('#assistant-panel').innerText())+' '+errors.join(', ')+' '+error.message)};await p.locator('#conversation strong').filter({hasText:/^Applied$/}).waitFor();
    const post=(op,args)=>p.evaluate(async([op,args])=>await(await fetch('/api/'+op,{method:'POST',headers:{'Content-Type':'application/json','X-Client':'dashboard'},body:JSON.stringify(args)})).json(),[op,args]);
    const rows=await post('comments_list',{review:'R'});assert.equal(rows.filter(r=>r.text==='Clarify slope.').length,2);
    // The screen follows the assistant: each saved pin is shown as its step arrives. Let the last one be shown before going elsewhere.
    const feed=async()=>(await(await fetch(base+'/live-activity?after=0&instance='+feedId)).json()).events;
    let shown=[];for(let tries=0;shown.length<2&&tries<100;tries++){shown=(await feed()).filter(e=>e.op==='comment.import'&&e.phase==='saved');if(shown.length<2)await new Promise(r=>setTimeout(r,100))}
    assert.equal(shown.length,2);await p.locator('.card.live-target[data-comment="'+shown.at(-1).target.comment+'"]').waitFor();
    await p.locator('#assistant-close').click();await p.locator('[data-mode=sheet].on').waitFor();await p.locator('[data-mode=inbox]').click();
    await p.locator('[data-run=C]').click();await modal.getByText('Run with Test inference').click();await p.locator('.card').getByText(/Reviewed the note/).waitFor();
    assert.equal((await post('comment_get',{review:'R',id:'C'})).status,'needs_input');
    await p.reload();await p.locator('#account').click();
    try{await modal.getByText('Edit connection').click({timeout:15000})}catch(error){throw Error('After a reload the connections dialog '+(await p.evaluate(()=>document.getElementById('modal').open)?'showed: ':'was closed, holding: ')+(await modal.innerText())+' '+errors.join(', ')+' '+error.message)}
    assert.equal(await modal.locator('[name=secret]').inputValue(),'');await modal.getByText('Back',{exact:true}).click();
    await modal.getByText('Remove',{exact:true}).click();await modal.getByText('Remove connection',{exact:true}).click();await modal.getByText('Continue with ChatGPT').waitFor();
    const activity=await feed();
    assert.deepEqual(activity.filter(e=>e.origin==='Assistant'&&e.op==='scan_pdf'&&e.phase==='draft').map(e=>e.target.page),[1,2]);
    assert.ok(activity.some(e=>e.origin==='Assistant'&&e.phase==='pending'));
    assert.equal(activity.filter(e=>e.origin==='Assistant'&&e.op==='comment.import'&&e.phase==='saved').length,2);
    assert.ok(activity.some(e=>e.origin==='Hand-off'&&e.op==='work_ask'&&e.phase==='saved'));
    assert.deepEqual(checks.sort(),['handoff','probe','scan','scan']);assert.deepEqual(errors,[]);
    console.log('Connection presets, authenticated custom endpoint, persisted settings, model discovery, two visual pins, batch approval, cited hand-off and connection removal passed.');
  }finally{releasePage.forEach(resolve=>resolve());if(browser)await browser.close();fixture.stdin.end();await finished;provider.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1});


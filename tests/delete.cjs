// Exercise assistant deletion, proposal cancellation and marker-only removal through the browser.
const assert = require('node:assert/strict');
const http = require('node:http');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {createInterface} = require('node:readline');
const {chromium} = require('playwright-core');

const testModel = 'comment-deletion-fixture';

async function run(config) {
  const {review,doc,page,kept,duplicates,fixture,args=[]} = config;
  const errors = [], running = new Map();
  const provider = http.createServer(async (req,res)=>{
    try {
      let response;
      if (req.method === 'GET') {
        assert.equal(req.url,'/v1/models');
        response = {data:[{id:testModel}]};
      } else {
        assert.equal(req.url,'/v1/chat/completions');
        const chunks = [];
        for await (const chunk of req) chunks.push(chunk);
        const payload = JSON.parse(Buffer.concat(chunks));
        const tools = payload.tools.map(t=>t.function);
        const remove = tools.find(t=>t.name==='comment_delete');
        assert.ok(remove,'comment_delete must be exposed to inference');
        for (const field of ['review','id','version']) assert.ok(remove.parameters.required.includes(field));
        const {request} = JSON.parse(payload.messages.find(m=>m.role==='user').content);
        const results = payload.messages.filter(m=>m.role==='tool');
        const unpin = request.startsWith('Unpin ');
        const ids = unpin ? [kept] : duplicates;
        const calls = [];
        function call(name,params) {
          calls.push({type:'function',id:'tool-'+results.length+'-'+calls.length,function:{name,arguments:JSON.stringify(params)}});
        }
        if (!results.length) {
          for (const id of ids) call('comment_get',{review,id});
        } else if (results.length===ids.length) {
          for (const result of results) {
            const row = JSON.parse(result.content);
            assert.ok(ids.includes(row.id));
            const params = {review,id:row.id,version:row.version};
            if (unpin) call('comment_update',{...params,changes:{x:null,y:null}});
            else call('comment_delete',params);
          }
        } else {
          const changes = results.slice(ids.length).map(result=>JSON.parse(result.content));
          assert.deepEqual(changes.map(c=>c.id),ids);
          for (const c of changes) {
            if (unpin) assert.ok(c.x===null&&c.y===null);
            else assert.equal(c.deleted,true);
          }
          running.set(request,(running.get(request)||0)+1);
        }
        response = {choices:[{finish_reason:calls.length?'tool_calls':'stop',message:{
          role:'assistant',content:calls.length?null:(unpin?'The marker has been removed.':'The requested deletions are ready.'),
          ...(calls.length?{tool_calls:calls}:{})
        }}]};
      }
      res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify(response));
    } catch(e) {errors.push(String(e));res.writeHead(500);res.end(String(e))}
  });
  provider.listen(0,'127.0.0.1');await once(provider,'listening');
  const service=spawn(process.env.PYTHON||'python',['-B',fixture,...args],{stdio:['pipe','pipe','inherit'],windowsHide:true});
  const stopped=once(service,'exit');let browser;
  try {
    const [base]=await Promise.race([once(createInterface({input:service.stdout}),'line'),stopped.then(()=>{throw Error('Service exited before start')})]);
    const api=async(op,params={},expected=200)=>{
      const response=await fetch(base+'/api/'+op,{method:'POST',headers:{'Content-Type':'application/json','X-Client':'dashboard','X-Actor':'Browser%20test'},body:JSON.stringify(params)});
      const result=await response.json();
      assert.equal(response.status,expected,JSON.stringify(result).slice(0,250));
      return result;
    };
    if (config.setup) await config.setup(api);
    const before=await api('comments_list',{review});
    const survivor=before.find(r=>r.id===kept);
    assert.ok(survivor&&survivor.x!==null&&survivor.y!==null);
    const pinned=duplicates.filter(id=>before.some(r=>r.id===id&&r.x!==null));
    await api('layout_set',{collapsed:[]});      // the lists and pickers this checks are in panels folded by default
    browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL||(process.platform==='win32'?'msedge':undefined),headless:true});
    const ui=await browser.newPage({viewport:{width:1580,height:920}});
    const register=await browser.newPage({viewport:{width:1300,height:850}});
    for(const tab of [ui,register]){
      tab.on('pageerror',err=>errors.push(err.message));
      await tab.addInitScript(()=>localStorage.setItem('review.live.follow','off'));
      await tab.goto(base);await tab.locator('[data-open="'+review+'"]').click();
    }
    await register.locator('[data-mode=register]').click();
    const regRow=id=>register.locator('.list [data-jump="'+id+'"]');
    const pin=id=>ui.locator('#pins [data-jump="'+id+'"]');
    const card=id=>ui.locator('.card[data-comment="'+id+'"]');
    await ui.locator('#docpick').selectOption(doc);await ui.locator('#pagepick').selectOption(String(page));
    await ui.locator('#pinmode').selectOption('all');
    const selected = pinned[0]||duplicates[0];
    await ui.locator('#queue [data-jump="'+selected+'"]').click();await card(selected).waitFor();
    if (pinned.length) await pin(pinned[0]).waitFor();
    await pin(kept).waitFor();
    const draft='Unsubmitted reviewer note for the selected comment.';
    await card(selected).locator('[data-field=notes]').fill(draft);
    await ui.evaluate(async({url,model})=>{
      const post=(op,params)=>fetch('/api/'+op,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(params)});
      await post('inference_status',{});
      const response=await post('inference_save',{url,label:'QA endpoint',model});
      if(!response.ok)throw Error(await response.text());
    },{url:'http://127.0.0.1:'+provider.address().port+'/v1',model:testModel});
    await ui.locator('#assistant-toggle').click();await ui.locator('#agent-model').selectOption(testModel);
    const current=ui.locator('#conversation article').last();
    const send=async message=>{await ui.locator('#agent-message').fill(message);await ui.locator('#agent-send').click()};
    const request='Delete the duplicate comments '+duplicates.join(', ')+'. Keep '+kept+'.';
    async function propose() {
      await send(request);await current.locator('[data-confirm]').waitFor();
      for (const id of duplicates) {
        await regRow(id).waitFor();
        assert.equal((await api('comment_get',{review,id})).version,before.find(r=>r.id===id).version);
        assert.ok((await current.innerText()).includes(id));
      }
      await card(selected).waitFor();
      for(const id of pinned)await pin(id).waitFor();
    }
    await propose();await current.locator('[data-cancel]').click();
    await current.locator('.turn-heading strong').filter({hasText:'Canceled'}).waitFor();
    assert.equal((await api('comments_list',{review})).length,before.length);
    await propose();await current.locator('[data-confirm]').click();
    await current.locator('.turn-heading strong').filter({hasText:'Applied'}).waitFor();
    const audit=await api('events_list',{review,latest:true,limit:1000});
    await ui.locator('#deleted-drafts summary').click();
    assert.ok((await ui.locator('#deleted-draft-content textarea').inputValue()).includes(draft));
    const completed=await ui.evaluate(async()=>{
      const response=await fetch('/api/assistant_get',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session:localStorage.getItem('review.chat')})});
      return (await response.json()).turns.at(-1);
    });
    for(const id of duplicates){
      await regRow(id).waitFor({state:'detached'});await pin(id).waitFor({state:'detached'});await card(id).waitFor({state:'detached'});
      await api('comment_get',{review,id},404);
      assert.ok(audit.some(e=>e.action==='comment.delete'&&e.entity===id));
      const saved=completed.steps.find(s=>s.op==='comment.delete'&&s.phase==='saved'&&s.target.comment===id);
      assert.ok(saved&&saved.target.x===undefined&&saved.target.y===undefined,'A deleted pin cannot glow at its old coordinates');
      if(pinned.includes(id)){
        const preview=completed.steps.find(s=>s.op==='comment_delete'&&s.phase==='preview'&&s.target.comment===id);
        assert.equal(preview?.target.x,before.find(row=>row.id===id).x);
      }
    }
    const active=await api('comments_list',{review});
    assert.deepEqual(active,before.filter(r=>!duplicates.includes(r.id)));
    const exported=await(await fetch(base+'/export/'+review+'/json')).json();
    for(const id of duplicates)assert.ok(!exported.some(r=>r.id===id));
    await regRow(kept).waitFor();await pin(kept).waitFor();
    assert.equal(await ui.locator('#docpick').inputValue(),doc);
    assert.equal(await ui.locator('#pagepick').inputValue(),String(page));
    const unpin='Unpin '+kept+' and keep its comment on this sheet.';
    await send(unpin);
    await ui.locator('#conversation article').filter({has:ui.locator('.user-message',{hasText:unpin})}).locator('.turn-heading strong').filter({hasText:'Applied'}).waitFor();
    await pin(kept).waitFor({state:'detached'});await regRow(kept).waitFor();
    const unpinned=await api('comment_get',{review,id:kept});
    assert.deepEqual(unpinned,{...survivor,x:null,y:null,version:survivor.version+1});
    assert.equal(running.get(request),2);assert.equal(running.get(unpin),1);
    assert.deepEqual(errors,[]);
    console.log('Preview, cancel, confirmed delete, vanished pin/card/register/export, unchanged survivor, audit and separate unpin passed for '+duplicates.join(', ')+'.');
  }finally{
    if(browser)await browser.close();service.stdin.end();await stopped;provider.closeAllConnections();provider.close();
    if(errors.length)console.error(errors);
  }
}

if(require.main===module)run({
  fixture:path.join(__dirname,'provider_fixture.py'),review:'R',doc:'PLANS',page:2,
  kept:'RETAIN',duplicates:['DUP-A','DUP-B'],
  setup:async api=>{
    const records=[
      {id:'RETAIN',text:'Keep this comment and pin.',x:.3,y:.15},
      {id:'DUP-A',text:'Duplicate with a pin.',x:.6,y:.55},
      {id:'DUP-B',text:'Duplicate without a pin.'}
    ];
    for(const row of records)await api('comment_create',{review:'R',comment:{...row,doc:'PLANS',page:2}});
  }
}).catch(error=>{console.error(error);process.exitCode=1});
module.exports={run};


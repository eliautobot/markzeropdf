// Delete projects and reviews from the Projects screen and through the assistant, with a second window watching.
const assert = require('node:assert/strict');
const http = require('node:http');
const path = require('node:path');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const {createInterface} = require('node:readline');
const {chromium} = require('playwright-core');

const testModel = 'project-deletion-fixture';

(async()=>{
  const errors = [], asked = [];
  // The stand-in model asks to delete the Culvert project, is told what would be lost, and then says so.
  const provider = http.createServer(async (req,res)=>{
    try {
      let response;
      if (req.method === 'GET') response = {data:[{id:testModel}]};
      else {
        const chunks = [];
        for await (const chunk of req) chunks.push(chunk);
        const payload = JSON.parse(Buffer.concat(chunks));
        const tool = payload.tools.map(t=>t.function).find(t=>t.name==='project_delete');
        assert.ok(tool,'project_delete must be offered to the assistant');
        assert.deepEqual(tool.parameters.required,['id']);
        assert.equal(tool.parameters.properties.contents.type,'boolean');
        assert.ok(payload.tools.some(t=>t.function.name==='review_delete'));
        const results = payload.messages.filter(m=>m.role==='tool').map(m=>JSON.parse(m.content));
        const call = params=>({finish_reason:'tool_calls',message:{role:'assistant',content:null,
          tool_calls:[{type:'function',id:'tool-'+results.length,function:{name:'project_delete',arguments:JSON.stringify(params)}}]}});
        let choice;
        if (!results.length) choice = call({id:'Q'});
        else if (results.length===1) {
          asked.push(results[0].error);
          choice = call({id:'Q',contents:true});
        } else {
          asked.push(results[1]);
          choice = {finish_reason:'stop',message:{role:'assistant',content:'The Culvert project is ready to delete.'}};
        }
        response = {choices:[choice]};
      }
      res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify(response));
    } catch(e) {errors.push(String(e));res.writeHead(500);res.end(String(e))}
  });
  provider.listen(0,'127.0.0.1');await once(provider,'listening');
  const service=spawn(process.env.PYTHON||'python',['-B',path.join(__dirname,'provider_fixture.py')],{stdio:['pipe','pipe','inherit'],windowsHide:true});
  const stopped=once(service,'exit');let browser;
  try {
    const [base]=await Promise.race([once(createInterface({input:service.stdout}),'line'),stopped.then(()=>{throw Error('Service exited before start')})]);
    const send=async(op,params,client,actor)=>{
      const response=await fetch(base+'/api/'+op,{method:'POST',headers:{'Content-Type':'application/json','X-Client':client,'X-Actor':encodeURIComponent(actor)},body:JSON.stringify(params)});
      return [response.status,await response.json()];
    };
    const api=async(op,params={},expected=200)=>{
      const [status,result]=await send(op,params,'dashboard','Browser test');
      assert.equal(status,expected,op+' '+JSON.stringify(result).slice(0,250));
      return result;
    };
    // Project P and review R come with the fixture: a note, a two-sheet PDF and one hand-off comment.
    await api('comment_create',{review:'R',comment:{id:'PIN',text:'Check the ramp',doc:'PLANS',page:1,x:.4,y:.4}});
    await api('markup_create',{review:'R',markup:{doc:'PLANS',page:1,type:'rectangle',rect:[.1,.1,.3,.3]}});
    await api('review_create',{id:'R2',project:'P',name:'Second review'});
    await api('comment_create',{review:'R2',comment:{id:'ONLY',text:'The only record here'}});
    await api('project_create',{id:'Q',name:'Culvert'});
    await api('review_create',{id:'Q1',project:'Q',name:'Final'});
    await api('comment_create',{review:'Q1',comment:{id:'QC',text:'Headwall detail'}});
    await api('project_create',{id:'K',name:'Keep me'});
    await api('review_create',{id:'K1',project:'K',name:'Kept review'});
    const kept=await api('comment_create',{review:'K1',comment:{id:'KC',text:'This one stays'}});
    await api('project_create',{id:'E',name:'Empty project'});
    const plansFile=base+'/file/R/PLANS';
    assert.equal((await fetch(plansFile)).status,200);

    browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL||(process.platform==='win32'?'msedge':undefined),headless:true});
    const ui=await browser.newPage({viewport:{width:1500,height:900}});
    const other=await browser.newPage({viewport:{width:1300,height:850}});
    for(const tab of [ui,other]){
      tab.on('pageerror',err=>errors.push(err.message));
      await tab.addInitScript(()=>localStorage.setItem('review.live.follow','off'));
      await tab.goto(base);await tab.locator('[data-project-key="P"]').waitFor();
    }
    // The second window stays on a sheet of review R, as a colleague's would.
    await other.locator('[data-open="R"]').click();await other.locator('#docpick').selectOption('PLANS');
    await other.locator('#pins [data-jump="PIN"]').waitFor();
    const shown=tab=>tab.evaluate(()=>({project:document.getElementById('project').value,review:document.getElementById('review').value,
      context:document.getElementById('context').textContent,offline:!document.getElementById('connection-status').hidden}));
    const dialog=ui.locator('#delete-form'),go=dialog.locator('[name=go]'),sure=dialog.locator('[name=sure]');
    const projectRow=id=>ui.locator('[data-project-key="'+id+'"]');

    // An empty project: one question, no extra step, and the safe answer has the keyboard.
    await projectRow('E').click();await ui.locator('.project-heading h1').filter({hasText:'Empty project'}).waitFor();
    await ui.locator('[data-delete-project]').click();await dialog.waitFor();
    assert.equal(await ui.locator('#mt').innerText(),'Delete this project');
    assert.match(await dialog.innerText(),/Delete Empty project for good\?\s+It has no reviews\. This cannot be undone\./);
    assert.equal(await sure.count(),0);assert.equal(await go.isDisabled(),false);
    assert.equal(await ui.evaluate(()=>document.activeElement.name),'keep');
    await ui.keyboard.press('Enter');await dialog.waitFor({state:'hidden'});
    assert.ok((await api('catalog')).projects.some(p=>p.id==='E'),'Enter on the safe answer deletes nothing');
    await ui.locator('[data-delete-project]').click();await go.click();
    await projectRow('E').waitFor({state:'detached'});
    await ui.locator('#toast').filter({hasText:'Deleted Empty project'}).waitFor();
    assert.ok(!(await api('catalog')).projects.some(p=>p.id==='E'));

    // A review that holds a record: the count is stated, and the button waits for the tick.
    await projectRow('P').click();await ui.locator('[data-delete-review="R2"]').click();await dialog.waitFor();
    assert.equal(await ui.locator('#mt').innerText(),'Delete this review');
    assert.match(await dialog.innerText(),/Delete Second review for good\?\s+It holds 1 comment\. Everything in it is deleted with the review, including hand-off chats and history\. This cannot be undone\./);
    assert.equal(await go.isDisabled(),true);
    await sure.check();assert.equal(await go.isDisabled(),false);
    await sure.uncheck();assert.equal(await go.isDisabled(),true);
    await sure.check();await go.click();
    await ui.locator('[data-delete-review="R2"]').waitFor({state:'detached'});
    await api('review_sync',{review:'R2'},404);
    assert.deepEqual((await api('catalog')).reviews.filter(r=>r.project==='P').map(r=>r.id),['R']);
    await ui.locator('[data-delete-review="R"]').waitFor();

    // A hand-off someone is working on keeps the project. The reason is shown and nothing is lost.
    const [claimed,claim]=await send('work_claim',{review:'R',id:'C'},'mcp','Agent');assert.equal(claimed,200);
    await ui.locator('[data-delete-project]').click();await dialog.waitFor();
    assert.match(await dialog.innerText(),/It holds 1 review with 2 documents, 2 comments and 1 markup or measurement\./);
    await sure.check();await go.click();
    await dialog.locator('.err').filter({hasText:'Agent is working on the hand-off for comment C in Fixture review right now.'}).waitFor();
    assert.equal((await api('comments_list',{review:'R'})).length,2);
    assert.equal(await shown(other).then(s=>s.review),'R');
    assert.equal((await send('work_release',{review:'R',id:'C',token:claim.token},'mcp','Agent'))[0],200);

    // With the hand-off released the same button deletes the project, its review, its records and its files.
    assert.equal(await go.isDisabled(),false);await go.click();
    await projectRow('P').waitFor({state:'detached'});
    await ui.locator('#toast').filter({hasText:'Deleted Browser fixture'}).waitFor();
    assert.deepEqual((await api('catalog')).projects.map(p=>p.id),['Q','K']);
    for(const op of ['review_sync','comments_list','markups_list','sources_list'])await api(op,{review:'R'},404);
    assert.equal((await fetch(plansFile)).status,404);
    // This window had review R loaded behind the Projects screen. It turned to the next project without a word.
    await ui.waitForFunction(()=>document.getElementById('review').value==='Q1');
    assert.deepEqual(await shown(ui),{project:'Q',review:'Q1',context:'Final',offline:false});
    // The colleague's window was looking at a sheet of the deleted review. It says so and shows what is left.
    await other.locator('#toast').filter({hasText:'“Fixture review” was deleted.'}).waitFor();
    await other.waitForFunction(()=>document.getElementById('review').value==='Q1');
    assert.deepEqual(await shown(other),{project:'Q',review:'Q1',context:'Final',offline:false});
    assert.equal(await other.locator('#pins [data-jump="PIN"]').count(),0);

    // The assistant deletes a project only after the reviewer's yes, though one change is otherwise saved directly.
    await ui.evaluate(async({url,model})=>{
      const post=(op,params)=>fetch('/api/'+op,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(params)});
      await post('inference_status',{});
      const response=await post('inference_save',{url,label:'QA endpoint',model});
      if(!response.ok)throw Error(await response.text());
    },{url:'http://127.0.0.1:'+provider.address().port+'/v1',model:testModel});
    await ui.locator('#assistant-toggle').click();await ui.locator('#agent-model').selectOption(testModel);
    await ui.locator('#agent-message').fill('Delete the Culvert project');await ui.locator('#agent-send').click();
    const turn=ui.locator('#conversation article').last();
    await turn.locator('[data-confirm]').waitFor();
    await turn.locator('.turn-heading strong').filter({hasText:'Awaiting approval'}).waitFor();
    assert.match(asked[0],/This project holds 1 review and 1 comment\. Pass contents=true/);
    assert.equal(asked[1].deleted,true);
    const proposal=await turn.locator('.turn-effects').innerText();
    assert.match(proposal,/1 action/);assert.match(proposal,/Delete project/);
    assert.match(proposal,/Culvert · 1 review · 1 comment · cannot be undone/);
    assert.deepEqual((await api('catalog')).projects.map(p=>p.id),['Q','K'],'a proposal deletes nothing');
    assert.equal((await api('comments_list',{review:'Q1'})).length,1);
    await turn.locator('[data-confirm]').click();
    await turn.locator('.turn-heading strong').filter({hasText:'Applied'}).waitFor();
    await projectRow('Q').waitFor({state:'detached'});
    assert.deepEqual(await api('catalog'),{projects:[{id:'K',name:'Keep me'}],reviews:[{id:'K1',project:'K',name:'Kept review'}]});
    await ui.waitForFunction(()=>document.getElementById('review').value==='K1');
    await other.locator('#toast').filter({hasText:'“Final” was deleted.'}).waitFor();
    assert.deepEqual(await shown(other),{project:'K',review:'K1',context:'Kept review',offline:false});
    // What was not deleted is exactly as it was.
    assert.deepEqual(await api('comment_get',{review:'K1',id:'KC'}),kept);
    assert.deepEqual((await api('events_list',{review:'K1'})).map(e=>e.action),['review.create','comment.create']);
    await ui.locator('#assistant-close').click();

    // The last project: both windows end on an empty workspace, not on an error.
    await ui.locator('.project-heading h1').filter({hasText:'Keep me'}).waitFor();
    await ui.locator('[data-delete-project]').click();await dialog.waitFor();
    assert.match(await dialog.innerText(),/It holds 1 review with 1 comment\./);
    await sure.check();await go.click();
    await ui.getByRole('heading',{name:'Welcome to MarkZeroPDF'}).waitFor();
    assert.equal(await ui.locator('[data-project-key]').count(),0);
    assert.deepEqual(await api('catalog'),{projects:[],reviews:[]});
    await other.locator('#toast').filter({hasText:'“Kept review” was deleted.'}).waitFor();
    assert.deepEqual(await shown(other),{project:'',review:'',context:'Workspace',offline:false});
    // Several refreshes later neither window has fallen back to "Offline".
    await ui.waitForTimeout(9000);
    for(const tab of [ui,other])assert.equal((await shown(tab)).offline,false);
    // A new project starts from nothing: the screen is usable again after everything was deleted.
    await ui.locator('.home-empty [data-new-project]').click();await ui.locator('#details-form [name=name]').fill('Fresh start');
    await ui.locator('#details-form button').click();await ui.locator('.project-heading h1').filter({hasText:'Fresh start'}).waitFor();
    assert.deepEqual(errors,[]);
    console.log('Empty and full deletions with their confirmation, a hand-off that blocks, files removed, a second window that recovers, the assistant held for approval and an empty workspace passed.');
  }finally{
    if(browser)await browser.close();service.stdin.end();await stopped;provider.closeAllConnections();provider.close();
    if(errors.length)console.error(errors);
  }
})().catch(error=>{console.error(error);process.exitCode=1});

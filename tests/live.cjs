// Drive the real HTTP and stdio MCP interfaces while two independent browsers follow.
const {chromium}=require('playwright-core');
const assert=require('node:assert/strict');
const {spawn}=require('node:child_process');
const {once}=require('node:events');
const {createInterface}=require('node:readline');
const path=require('node:path');
const {setTimeout:sleep}=require('node:timers/promises');
const python=process.env.PYTHON||'python';

async function main(){
  const fixture=spawn(python,['-B',path.join(__dirname,'provider_fixture.py')],{stdio:['pipe','pipe','inherit'],windowsHide:true});
  const finished=once(fixture,'exit');
  let browser;
  try{
    const [base]=await Promise.race([once(createInterface({input:fixture.stdout}),'line'),finished.then(()=>{throw Error('Fixture exited')})]);
    const feed=async(after=0,instance='')=>(await fetch(base+'/live-activity?'+new URLSearchParams({after,instance}))).json();
    async function api(op,args,actor='Plan checker',session='primary',status=200){
      const response=await fetch(base+'/api/'+op,{method:'POST',headers:{'Content-Type':'application/json','X-Client':'REST','X-Actor':actor,'X-Agent-Session':session},body:JSON.stringify({review:'R',...args})});
      const value=await response.json();assert.equal(response.status,status,JSON.stringify(value).slice(0,200));return value
    }
    browser=await chromium.launch({headless:true,channel:process.env.BROWSER_CHANNEL||(process.platform==='win32'?'msedge':undefined)});
    const errors=[],p=await browser.newPage({viewport:{width:1360,height:850}}),q=await browser.newPage({viewport:{width:390,height:844}});
    for(const page of [p,q]){
      page.on('pageerror',e=>errors.push(e.message));
      await page.goto(base);await page.locator('#live-toggle[data-ready=true]').waitFor()
    }
    assert.ok(await q.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    const waitSheet=(page,n)=>page.waitForFunction(n=>!document.body.classList.contains('home-open')&&document.querySelector('#pagepick.live-target')?.value===String(n)&&!!document.querySelector('#paper canvas'),n);
    await api('source_read',{id:'PLANS',page:2});await Promise.all([waitSheet(p,2),waitSheet(q,2)]);
    // Activity updates the closed-chat indicator and follows the PDF without covering either sidebar.
    for(const page of [p,q]){
      assert.ok(!await page.locator('#assistant-panel').isVisible());
      assert.ok(!await page.locator('#live-panel').isVisible());
      await page.locator('#live-toggle.live-recent').waitFor()
    }
    await p.locator('#assistant-toggle').click();await q.locator('#live-toggle').click();
    for(const page of [p,q]){
      await page.locator('#live-panel').waitFor();
      const fits=await page.locator('#live-panel').evaluate(el=>{
        const chat=el.parentElement,box=el.getBoundingClientRect(),composer=chat.querySelector('.composer').getBoundingClientRect();
        return chat.id==='assistant-chat'&&el.nextElementSibling.matches('.composer')&&getComputedStyle(el).position==='static'&&
          Math.abs(box.x-composer.x)<2&&box.bottom<=composer.top&&box.width<=chat.clientWidth&&composer.bottom<=innerHeight
      });
      assert.ok(fits,'The activity card must fit immediately above the visible composer');
    }
    await p.locator('#live-disclosure').click();
    const pending={action:'draft',doc:'PLANS',page:2,x:.32,y:.61,id:'QC-LIVE',field:'text',text:'Check ramp.'};
    await api('agent_focus',pending);await p.locator('#live-marker[data-phase=draft]').waitFor();
    assert.equal(await p.locator('#live-disclosure').getAttribute('aria-expanded'),'false');
    await p.locator('#live-disclosure').click();
    await p.locator('#live-description').filter({hasText:'Check ramp.'}).waitFor();
    await p.locator('#live-marker[data-phase=draft]').waitFor();
    assert.equal(await p.locator('#live-marker').evaluate(el=>el.style.left),'32%');
    await api('agent_focus',{...pending,text:'Check the landing width.'});
    await p.locator('.live-pin-note').filter({hasText:'Check the landing width.'}).waitFor();
    await q.locator('#live-description').filter({hasText:'Check the landing width.'}).waitFor();
    assert.ok(await q.locator('#live-details summary').evaluate(el=>
      el.getBoundingClientRect().bottom<=document.getElementById('live-panel').getBoundingClientRect().bottom
    ),'Recent steps should fit in the mobile card for a short activity');
    if(process.env.REVIEW_LIVE_SCREENSHOT)await p.screenshot({path:process.env.REVIEW_LIVE_SCREENSHOT});
    const row={id:pending.id,text:'Check the landing width.',doc:'PLANS',page:2,x:.32,y:.61};
    // Read without changing viewer focus, using the same dashboard route as the register.
    const inspect=(op,args)=>p.evaluate(async([op,args])=>(await fetch('/api/'+op,{method:'POST',headers:{'Content-Type':'application/json','X-Client':'dashboard'},body:JSON.stringify(args)})).json(),[op,args]);
    assert.ok(!(await inspect('comments_list',{review:'R'})).some(r=>r.id===row.id));
    // Start a background refresh while the live reveal's committed snapshot is in flight.
    // Keep that later response pending: the first valid snapshot must open the new card.
    await p.waitForResponse(r=>r.url().endsWith('/api/review_sync'));
    let started=0,seeOverlap,releaseRefresh;
    const overlap=new Promise(resolve=>seeOverlap=resolve),hold=new Promise(resolve=>releaseRefresh=resolve);
    const snapshotRoute=async route=>{
      const ordinal=++started;
      if(ordinal===1){
        const first=await route.fetch();
        await p.evaluate(()=>window.dispatchEvent(new Event('focus')));
        await overlap;await route.fulfill({response:first})
      }else{
        seeOverlap();await hold;await route.continue()
      }
    };
    await p.route('**/api/review_sync',snapshotRoute);
    try{
      await api('comment_create',{comment:row});
      await p.locator('.card[data-comment="QC-LIVE"] .commenttext.live-target').waitFor({timeout:9000});
      assert.ok(started>=2)
    }finally{seeOverlap();releaseRefresh();await p.unrouteAll({behavior:'wait'})}
    assert.match(await p.locator('.card[data-comment="QC-LIVE"] .commenttext').innerText(),/landing width/);
    const paper=await p.locator('#paper').elementHandle();
    const assertSameSheet=async()=>{
      assert.equal(await paper.evaluate(node=>node===document.querySelector('#paper')&&!document.body.classList.contains('home-open')),true);
      assert.equal(await p.locator('#pagepick').inputValue(),'2')
    };
    for(const [op,args,label] of [['workspace_overview',{review:undefined},'workspace overview'],['sources_list',{},'sources list'],['comments_list',{},'comments list']]){
      await api(op,args);await p.locator('#live-action').filter({hasText:label}).waitFor();await assertSameSheet()
    }
    await api('comment_update',{id:row.id,version:1,changes:{owner:'Roadway'}});
    await p.waitForFunction(()=>document.querySelector('.card[data-comment="QC-LIVE"] [data-field=owner].live-target')?.value==='Roadway');
    await assertSameSheet();await paper.dispose();
    await api('comment_update',{id:row.id,version:2,changes:{page:1,x:.71,y:.24,status:'closed',response:'Confirm dimensions.'}});
    await waitSheet(p,1);await p.locator('.card[data-comment="QC-LIVE"] [data-field=response].live-target').waitFor();
    assert.equal(await p.locator('#live-marker').evaluate(el=>el.style.left),'71%');
    await api('comment_update',{id:row.id,version:1,changes:{response:'Outdated'}},undefined,undefined,409);
    await p.locator('#live-phase').filter({hasText:'Failed'}).waitFor();
    assert.equal((await inspect('comment_get',{review:'R',id:row.id})).response,'Confirm dimensions.');
    await p.locator('#live-pause').click();await api('source_read',{id:'PLANS',page:2});
    await waitSheet(q,2);assert.equal(await p.locator('#pagepick').inputValue(),'1');
    await p.locator('#pagepick').selectOption('2');await p.locator('#pagepick').selectOption('1');
    assert.equal(await p.locator('#live-pause').innerText(),'Resume follow');
    await p.locator('#live-pause').click();await waitSheet(p,2);
    const primary=await p.locator('#live-agent option').filter({hasText:'Plan checker'}).getAttribute('value');
    await p.locator('#live-agent').selectOption(primary);
    await api('agent_focus',{action:'view',doc:'PLANS',page:1},'Second checker','second');
    await waitSheet(q,1);assert.equal(await p.locator('#pagepick').inputValue(),'2');
    await api('agent_focus',{action:'finish'},'Second checker','second');
    await p.locator('#live-agent').selectOption('');
    await p.locator('[aria-controls="module-filters"][aria-expanded="false"]').click();     // folded in the default layout
    const input=p.locator('#query');await input.fill('unsent search');
    await api('agent_focus',{action:'view',doc:'PLANS',page:2});
    await p.locator('#live-status').filter({hasText:'held'}).waitFor();
    assert.equal(await input.inputValue(),'unsent search');
    await input.fill('');await input.blur();await waitSheet(p,2);
    await api('agent_focus',{action:'finish'});
    const mcp=spawn(python,['-B',path.join(__dirname,'..','qc.py'),'mcp','--url',base,'--actor','MCP inspector'],{stdio:['pipe','pipe','inherit'],windowsHide:true});
    const response=once(createInterface({input:mcp.stdout}),'line'),mcpExit=once(mcp,'exit');
    mcp.stdin.end(JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/call',params:{name:'agent_focus',arguments:{review:'R',action:'draft',doc:'PLANS',page:1,x:.77,y:.2,field:'text',text:'MCP pin draft'}}})+'\n');
    assert.ok(!JSON.parse((await response)[0]).result.isError);await mcpExit;
    await waitSheet(p,1);await p.locator('#live-who').filter({hasText:'MCP inspector'}).waitFor();
    await p.locator('.live-pin-note').filter({hasText:'MCP pin draft'}).waitFor();
    await p.locator('#live-details summary').click();await p.locator('#live-history button').filter({hasText:'PLANS / p. 2'}).first().click();
    assert.equal(await p.locator('#live-pause').innerText(),'Resume follow');await waitSheet(p,2);
    await p.reload();await p.locator('#live-toggle[data-ready=true]').waitFor();await p.locator('#live-toggle').click();
    assert.equal(await p.locator('#live-pause').innerText(),'Resume follow');

    await api('agent_focus',{action:'finish'});await p.locator('#live-agent').selectOption(primary);
    await p.locator('#live-phase').filter({hasText:'Finished'}).waitFor();
    await p.locator('#agent-message').fill('Keep this draft');
    await p.locator('#live-panel').waitFor({state:'hidden',timeout:18000});
    assert.equal(await p.locator('#agent-message').inputValue(),'Keep this draft');
    assert.ok(await p.locator('#agent-message').evaluate(el=>el===document.activeElement));
    // Live can reopen the card and history after it automatically disappears.
    await p.locator('#live-toggle').click();await p.locator('#live-details summary').click();
    // The list is filled by the details element's toggle event, which the browser sends a moment after the click.
    await p.locator('#live-history button').first().waitFor({timeout:5000});
    assert.ok(await p.locator('#live-history button').count()>0);
    await p.locator('#live-disclosure').click();await p.locator('#live-panel').waitFor({state:'hidden'});
    await p.locator('#assistant-close').click();
    const initial=await feed(),clients=8,changes=65,total=clients*changes;
    let complete=false;
    async function watch(){
      let cursor=initial.cursor;const seen=[];
      for(let i=0;i<1500;i++){
        // The server samples latest when it builds the response. A final write can
        // finish while an earlier response is in flight, requiring one more read.
        const writersFinishedBeforeRead=complete;
        const batch=await feed(cursor,initial.instance);
        assert.equal(batch.reset,false);
        for(const e of batch.events){assert.equal(e.seq,++cursor);seen.push(e)}
        if(writersFinishedBeforeRead&&cursor===batch.latest)break;
        await sleep(10)
      }
      assert.equal(seen.length,total);
      for(let i=0;i<clients;i++){
        const positions=seen.filter(e=>e.label==='Load '+i).map(e=>e.target.text);
        assert.deepEqual(positions,Array.from({length:changes},(_,n)=>String(n)))
      }
    }
    const start=Date.now();
    const writers=Promise.all(Array.from({length:clients},async(_,i)=>{
      for(let n=0;n<changes;n++)await api('agent_focus',{action:'draft',doc:'PLANS',page:1+n%2,x:i/10,y:n/100,field:'text',text:String(n)},'Load '+i,'load-'+i)
    })).finally(()=>{complete=true});
    await Promise.all([writers,watch(),watch(),watch(),watch()]);
    const elapsed=(Date.now()-start)/1000;
    assert.equal((await inspect('comments_list',{review:'R'})).length,2);
    const control=await browser.newPage({viewport:{width:1320,height:850}});
    control.on('pageerror',e=>errors.push(e.message));
    await control.goto(base+'/?agent=Browser%20inspector');await control.getByRole('button',{name:'Broadcasting'}).waitFor();
    await control.locator('[data-open=R]').click();await control.locator('#pagepick').selectOption('2');
    const option=q.locator('#live-agent option').filter({hasText:'Browser inspector'});await option.waitFor({state:'attached'});
    await q.locator('#live-agent').selectOption(await option.getAttribute('value'));await waitSheet(q,2);
    await control.locator('[aria-controls="module-comments"][aria-expanded="false"]').click();     // folded in the default layout
    await control.locator('[data-addpin]').click();await control.locator('#paper').click({position:{x:175,y:120}});
    await control.locator('#newtext').fill('Browser draft from the plan.');
    await q.locator('.live-pin-note').filter({hasText:'Browser draft from the plan.'}).waitFor();
    await control.locator('#mclose').click();await q.locator('#live-phase').filter({hasText:'Canceled'}).waitFor();
    assert.equal(await q.locator('#live-marker').count(),0);
    await control.locator('[data-addpin]').evaluate(b=>{if(b.textContent.includes('Cancel'))b.click()});
    await control.locator('[data-addpin]').click();await control.locator('#paper').click({position:{x:175,y:120}});
    await control.locator('#newtext').fill('Review the curb transition.');
    await control.locator('#newform button').click();
    await q.locator('.card .commenttext').filter({hasText:'Review the curb transition.'}).waitFor();
    const added=(await inspect('comments_list',{review:'R'})).find(r=>r.text==='Review the curb transition.');
    assert.equal(added.page,2);assert.equal(added.reviewer,'Browser inspector');
    await control.close();
    await api('source_read',{id:'N'},'Plan checker','primary');await q.locator('#live-agent').selectOption(primary);
    await q.locator('.document-row[data-source-id=N].live-target').waitFor();
    const fixtureApi=async(op,args)=>q.evaluate(async([op,args])=>{
      const r=await fetch('/api/'+op,{method:'POST',headers:{'Content-Type':'application/json','X-Client':'dashboard','X-Actor':'Fixture'},body:JSON.stringify(args)});
      if(!r.ok)throw Error(await r.text());return r.json()
    },[op,args]);
    await fixtureApi('review_create',{project:'P',id:'R60',name:'60 percent'});
    await fixtureApi('comment_create',{review:'R60',comment:{id:'OFF',text:'Confirm the supporting correspondence.'}});
    await q.route('**/live-activity?**',r=>r.abort());
    await q.locator('#live-phase').filter({hasText:'Reconnecting'}).waitFor();
    await api('comment_get',{review:'R60',id:'OFF'});
    await q.unroute('**/live-activity?**');await q.locator('.card[data-comment=OFF].live-target').waitFor();
    assert.equal(await q.locator('#review').inputValue(),'R60');
    // Reopening a saved comment link should still work after an external agent renumbers its pin.
    const reviewer=await browser.newPage();
    reviewer.on('pageerror',e=>errors.push(e.message));
    await reviewer.addInitScript(id=>{
      sessionStorage.setItem('markzeropdf.return',JSON.stringify({review:'R',id}));
      localStorage.setItem('review.live.follow','off');
    },added.id);
    await reviewer.goto(base);
    const draft=reviewer.locator('.card[data-comment="'+added.id+'"] [data-chat-text]');
    await draft.fill('Keep this draft');
    const sheet=await reviewer.locator('#paper').elementHandle();
    const renamed=await api('comment_renumber',{id:added.id,version:added.version,new_id:'R-123'});
    const updated=reviewer.locator('.card[data-comment="'+renamed.id+'"] [data-chat-text]');
    await updated.waitFor();
    assert.equal(await updated.inputValue(),'Keep this draft');
    assert.ok(await updated.evaluate(el=>el===document.activeElement));
    assert.ok(await sheet.evaluate(el=>el===document.getElementById('paper')));
    assert.match(await reviewer.locator('#pins [data-jump="R-123"]').innerText(),/123/);
    await updated.fill('');
    await reviewer.reload();
    await updated.waitFor();
    assert.equal(await reviewer.locator('#pagepick').inputValue(),'2');
    await updated.fill('Unsent field observation');
    await api('comment_delete',{id:renamed.id,version:renamed.version});
    const recovered=reviewer.locator('#deleted-drafts');
    await recovered.waitFor();
    await recovered.locator('summary').click();
    assert.match(await recovered.locator('textarea').inputValue(),/R-123[\s\S]*Unsent field observation/);
    assert.equal(await reviewer.locator('.card[data-comment="R-123"], #pins [data-jump="R-123"]').count(),0);
    assert.equal(await reviewer.locator('#pagepick').inputValue(),'2');
    await recovered.getByRole('button',{name:'Dismiss local copy'}).click();
    assert.ok(!await recovered.isVisible());
    await reviewer.close();
    assert.deepEqual(errors,[]);
    console.log('Desktop and mobile follow, named browser control, REST, stdio MCP, live drafts, committed edits, cancellation, version conflicts, replay, reconnect, cross-review navigation and editing holds passed.');
    console.log(total+' HTTP draft changes from '+clients+' agents reached each of 4 cursor observers in order in '+elapsed.toFixed(2)+'s.');
  }finally{if(browser)await browser.close();fixture.stdin.end();await finished}
}
main().catch(e=>{console.error(e);process.exitCode=1});


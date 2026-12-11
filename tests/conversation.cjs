// Exercise incremental provider output, a rejected disposition, and a follow-up in the same chat.
const assert=require('node:assert/strict');
const {once}=require('node:events');
const {spawn}=require('node:child_process');
const http=require('node:http');
const path=require('node:path');
const {createInterface}=require('node:readline');
const {chromium}=require('playwright-core');

function latch(){let release;return {wait:new Promise(resolve=>{release=resolve}),release}}
async function main(){
  const prefix='I have opened sheet two.',suffix=' The legend uses the same pattern for both surfaces.';
  const wording='We will shade the 4-inch concrete sidewalk gray.';
  const report='Review the legend on sheet two.';
  const propose='We agree about the legend. We will shade the 4-inch concrete sidewalk gray. Add that as our response.';
  const followup='Save that wording in Notes and keep the current disposition.';
  const custom='Ask which sheet to use when a reference is ambiguous.';
  const remainder=latch(),ack=latch(),releaseUpdate=latch(),seen=new Set(),errors=[];
  const fixture=spawn(process.env.PYTHON||'python',['-B',path.join(__dirname,'provider_fixture.py')],{windowsHide:true,stdio:['pipe','pipe','inherit']});
  const exited=once(fixture,'exit');
  const upstream=http.createServer(async(req,res)=>{
    try{
      if(req.url==='/v1/models'){res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify({data:[{id:'review-stream'}]}));return}
      assert.equal(req.url,'/v1/chat/completions');
      const bytes=[];for await(const b of req)bytes.push(b);
      const body=JSON.parse(Buffer.concat(bytes)),messages=body.messages;
      assert.equal(body.stream,true);assert.match(messages[0].content,/which sheet to use/);
      const first=messages.find(m=>m.role==='user');
      const request=JSON.parse(typeof first.content==='string'?first.content:first.content[0].text);
      const replies=messages.filter(m=>m.role==='tool');
      const send=(delta,finish_reason=null)=>res.write('data: '+JSON.stringify({choices:[{index:0,delta,finish_reason}]})+'\n\n');
      const text=answer=>{send({content:answer});send({},'stop')};
      function call(name,args){
        const encoded=JSON.stringify(args),half=Math.floor(encoded.length/2);
        send({role:'assistant',tool_calls:[{index:0,id:'call-'+name,type:'function',function:{name,arguments:encoded.slice(0,half)}}]});
        send({tool_calls:[{index:0,function:{arguments:encoded.slice(half)}}]});
        send({},'tool_calls')
      }
      res.writeHead(200,{'Content-Type':'text/event-stream','Cache-Control':'no-cache'});res.flushHeaders();
      if(request.request===report){
        if(!replies.length)call('source_read',{review:'R',id:'PLANS',page:2});
        else{send({content:prefix});await remainder.wait;send({content:suffix});send({},'stop')}
      }else if(request.request===propose){
        if(!replies.length){await releaseUpdate.wait;call('comment_update',{review:'R',id:'LEGEND',version:1,changes:{response:wording}})}
        else{seen.add('validation-returned');text('Should I save the sidewalk shading as draft Notes while the legend is being revised?')}
      }else if(request.request===followup){
        assert.ok(JSON.stringify(request).includes(propose));assert.ok(JSON.stringify(request).includes('Notes'));
        if(!replies.length)call('comment_update',{review:'R',id:'LEGEND',version:1,changes:{notes:wording}});
        else{text('I saved the wording in Notes and kept the disposition open.');seen.add('continued')}
      }else throw Error('Unexpected fixture turn');
      res.end('data: [DONE]\n\n')
    }catch(error){errors.push(error.message);if(!res.headersSent)res.writeHead(500);res.end()}
  });
  let browser;
  try{
    upstream.listen(0,'127.0.0.1');await once(upstream,'listening');
    const [base]=await Promise.race([once(createInterface({input:fixture.stdout}),'line'),exited.then(()=>{throw Error('Fixture exited early')})]);
    browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL||(process.platform==='win32'?'msedge':undefined),headless:true});
    const p=await browser.newPage({viewport:{width:1370,height:860}});p.on('pageerror',e=>errors.push(e.message));await p.goto(base);
    const api=(op,args={})=>p.evaluate(async([op,args])=>{
      const res=await fetch('/api/'+op,{method:'POST',headers:{'Content-Type':'application/json','X-Client':'dashboard','X-Actor':'QA reviewer'},body:JSON.stringify(args)});
      if(!res.ok)throw Error(await res.text());return res.json()
    },[op,args]);
    await api('inference_status');
    const {active}=await api('inference_save',{url:'http://127.0.0.1:'+upstream.address().port+'/v1',label:'Engineering QA',model:'review-stream'});
    await api('comment_create',{review:'R',comment:{id:'LEGEND',doc:'PLANS',page:2,x:.4,y:.6,text:'Please shade one legend symbol or use different patterns.'}});
    await p.locator('[data-open=R]').click();await p.locator('#assistant-toggle').click();
    await p.locator('#agent-model option[value="review-stream"]').waitFor({state:'attached'});
    const advanced=p.locator('#assistant-settings'),back=p.locator('#assistant-back');
    await advanced.click();const prompt=p.locator('#assistant-advanced textarea').first();
    await prompt.waitFor();await p.waitForFunction(()=>document.querySelector('#system-prompt').value.length>100);
    await prompt.fill(custom);await p.locator('#save-prompt').click();
    await p.waitForFunction(async provider=>{
      const r=await fetch('/api/assistant_settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({provider})});return (await r.json()).custom
    },active);
    await back.click();
    const composer=p.locator('#agent-message'),send=p.locator('#agent-send'),panel=p.locator('#assistant-panel');
    const width=await panel.evaluate(n=>n.getBoundingClientRect().width);
    await p.locator('#assistant-resize').focus();await p.keyboard.press('ArrowLeft');
    assert.ok(await panel.evaluate((n,before)=>n.getBoundingClientRect().width>before,width));
    const initial=await composer.evaluate(n=>n.clientHeight);
    await composer.fill(Array(5).fill('Review the sidewalk legend.').join('\n'));
    assert.ok(await composer.evaluate((n,before)=>n.clientHeight>before&&n.scrollHeight<=n.clientHeight+2,initial));
    const viewer=await browser.newPage();await viewer.goto(base);await viewer.locator('#live-toggle[data-ready=true]').waitFor();
    await p.route('**/api/assistant_send',async route=>{await ack.wait;await route.continue()},{times:1});
    await composer.fill(report);await send.click();
    await p.locator('#conversation').getByText(report,{exact:true}).waitFor({timeout:2500});
    await p.locator('#conversation .turn-progress').last().waitFor();ack.release();
    await p.locator('.agent-answer').filter({hasText:prefix}).waitFor();
    assert.ok(!(await p.locator('#conversation').innerText()).includes(suffix.trim()));assert.ok(await send.isDisabled());
    await viewer.waitForFunction(()=>document.querySelector('#pagepick.live-target')?.value==='2');
    await p.waitForFunction(()=>Array.from(document.querySelectorAll('#conversation .turn-tools')).some(el=>/read|sheet|source/i.test(el.textContent)));
    remainder.release();await p.locator('.agent-answer').filter({hasText:suffix.trim()}).waitFor();
    await composer.fill(propose);await send.click();releaseUpdate.release();
    await p.waitForFunction(()=>{const last=document.querySelector('#conversation article:last-of-type');return last?.querySelector('.agent-answer')?.textContent.includes('?')&&last.querySelector('.turn-progress').hidden});
    const pre=await api('comment_get',{review:'R',id:'LEGEND'});assert.equal(pre.version,1);assert.equal(pre.response,'');
    await composer.fill(followup);await send.click();
    await p.locator('.agent-answer').filter({hasText:'I saved the wording'}).waitFor();
    await p.waitForFunction(()=>document.querySelector('#conversation article:last-of-type .turn-progress').hidden);
    const post=await api('comment_get',{review:'R',id:'LEGEND'});assert.equal(post.notes,wording);assert.equal(post.status,'unaddressed');assert.equal(post.response,'');assert.equal(post.version,2);
    const sessions=await api('assistant_list');assert.equal(sessions.length,1);
    await p.locator('#new-chat').click();await p.waitForFunction(()=>!document.querySelector('#agent-message').value&&!document.querySelector('#agent-message').disabled&&document.querySelector('#conversation article')===null);
    await p.locator('#assistant-menu').click();await p.locator('[data-session-id="'+sessions[0].id+'"]').click();
    await p.locator('.agent-answer').filter({hasText:'I saved the wording'}).waitFor();
    await p.setViewportSize({width:390,height:844});if(await p.locator('#session-rail').isVisible())await p.locator('#assistant-menu').click();
    assert.ok(await panel.evaluate(n=>n.scrollWidth<=n.clientWidth+1));assert.ok(await send.isVisible());assert.ok(await composer.isVisible());
    await advanced.click();assert.ok(await p.locator('#assistant-advanced').evaluate(n=>n.scrollWidth<=n.clientWidth+1));
    assert.equal(await prompt.inputValue(),custom);assert.ok(seen.has('continued'));assert.deepEqual(errors,[]);
    console.log('Immediate submission feedback, progressive provider deltas, PDF follow, validation recovery, preserved disposition, session drawer, panel resize, growing composer, mobile layout and provider-scoped prompt passed.')
  }finally{ack.release();remainder.release();releaseUpdate.release();if(browser)await browser.close();fixture.stdin.end();await exited;upstream.closeAllConnections();upstream.close()}
}
main().catch(e=>{console.error(e);process.exitCode=1});


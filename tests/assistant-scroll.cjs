// Verify scroll following using streamed inference and real input in an isolated browser profile.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const http = require('node:http');
const path = require('node:path');
const {createInterface} = require('node:readline');
const {setTimeout: delay} = require('node:timers/promises');
const {chromium} = require('playwright-core');

const model = 'scroll-fixture';
const responses = new Map();
const errors = [];
const provider = http.createServer(async (req,res)=>{
  try {
    if(req.url==='/v1/models'){
      res.writeHead(200,{'Content-Type':'application/json'});
      res.end(JSON.stringify({data:[{id:model}]}));
      return;
    }
    assert.equal(req.url,'/v1/chat/completions');
    const chunks=[];
    for await (const chunk of req) chunks.push(chunk);
    const payload=JSON.parse(Buffer.concat(chunks));
    assert.equal(payload.stream,true);
    const {request}=JSON.parse(payload.messages.find(m=>m.role==='user').content);
    res.writeHead(200,{'Content-Type':'text/event-stream'});
    res.flushHeaders();
    const delta=(content,finish_reason=null)=>res.write('data: '+JSON.stringify({choices:[{index:0,delta:{content},finish_reason}]})+'\n\n');
    responses.get(request).resolve({
      text:delta,
      end(){delta('','stop');res.end('data: [DONE]\n\n')}
    });
  }catch(e){errors.push(e.message);if(!res.headersSent)res.writeHead(500);res.end()}
});

function api(page,op,args={}) {
  return page.evaluate(async([op,args])=>{
    const r=await fetch('/api/'+op,{method:'POST',headers:{'Content-Type':'application/json','X-Client':'dashboard','X-Actor':'QA'},body:JSON.stringify(args)});
    if(!r.ok)throw Error(await r.text());
    return r.json();
  },[op,args]);
}
async function startReply(page,request){
  let resolve;
  const ready=new Promise(r=>{resolve=r});
  responses.set(request,{resolve});
  await page.locator('#agent-message').fill(request);
  await page.locator('#agent-send').click();
  const timer=new AbortController();
  try{
    return await Promise.race([ready,delay(15000,null,{signal:timer.signal}).then(()=>{throw Error('No provider request: '+request)})]);
  }finally{timer.abort();responses.delete(request)}
}

async function append(page,reply,marker,count=16,leading=''){
  const lines=Array.from({length:count},(_,i)=>'Review item '+(i+1)+'. Check the submitted plan and the supporting engineering notes.');
  // Each controlled provider burst must span the server's progress checkpoint interval.
  await delay(220);
  reply.text((reply.started?'\n':leading)+lines.join('\n')+'\n'+marker);
  reply.started=true;
  await page.waitForFunction(marker=>document.querySelector('#conversation .assistant-turn:last-child .agent-answer')?.textContent.includes(marker),marker);
}
const gap=log=>log.scrollHeight-log.clientHeight-log.scrollTop;
async function following(page){
  await page.waitForFunction(()=>{
    const log=document.getElementById('conversation');
    const arrow=document.getElementById('agent-jump-latest');
    return log.scrollHeight-log.clientHeight-log.scrollTop<=2 && arrow && !arrow.getClientRects().length;
  },null,{timeout:6000});
}
async function waitForScrollToSettle(page){
  return page.locator('#conversation').evaluate(log=>new Promise(resolve=>{
    let last=log.scrollTop,stable=0;
    function read(){
      const pos=log.scrollTop;
      stable=pos===last?stable+1:0;last=pos;
      if(stable===8)resolve(pos);else requestAnimationFrame(read);
    }
    requestAnimationFrame(read);
  }));
}

// Hiding the progress row can change scrollTop while the browser keeps the text in place.
// Track the actual character at the reader's location across that layout change.
async function readingPosition(page){
  return page.locator('#conversation').evaluate(log=>{
    const box=log.getBoundingClientRect();
    const range=document.caretRangeFromPoint(box.x+box.width/3,box.y+box.height/2);
    const node=range.startContainer;
    const article=node.parentElement.closest('.agent-answer')?.closest('article');
    if(!article||node.nodeType!==Node.TEXT_NODE)throw Error('Expected streamed text at the reading position');
    const offset=Math.min(range.startOffset,node.length-1);
    range.setStart(node,offset);range.setEnd(node,offset+1);
    const leading=node.data.length-node.data.trimStart().length;
    return {id:article.dataset.turn,offset:offset-leading,sample:node.data.slice(offset,offset+8),y:range.getBoundingClientRect().y-box.y};
  });
}
async function checkReadingPosition(page,anchor,label){
  const y=await page.locator('#conversation').evaluate((log,{id,offset,sample})=>{
    const node=log.querySelector('[data-turn="'+id+'"] .agent-answer').firstChild;
    offset+=node.data.length-node.data.trimStart().length;
    if(node.data.slice(offset,offset+8)!==sample)throw Error('The reference words changed at the reading position');
    const range=document.createRange();range.setStart(node,offset);range.setEnd(node,offset+1);
    return range.getBoundingClientRect().y-log.getBoundingClientRect().y;
  },anchor);
  assert.ok(Math.abs(y-anchor.y)<=2,label+' (text moved '+(y-anchor.y)+'px)');
}
async function scrollToHistory(page,mobile,desktopDistance=130){
  const rect=await page.locator('#conversation').boundingBox();
  const x=rect.x+rect.width*.4,y=rect.y+rect.height*.33;
  if(mobile){
    const cdp=await page.context().newCDPSession(page);
    try{
      await cdp.send('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[{x,y}]});
      for(let step=1;step<=8;step++){
        await cdp.send('Input.dispatchTouchEvent',{type:'touchMove',touchPoints:[{x,y:y+step*(rect.height*.45/8)}]});
        await page.waitForTimeout(25);
      }
      await page.waitForTimeout(160);
      await cdp.send('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
    }finally{await cdp.detach()}
  }else{
    await page.mouse.move(x,y);await page.mouse.wheel(0,-desktopDistance);
  }
  const arrow=page.locator('#agent-jump-latest');
  await arrow.waitFor({state:'visible',timeout:6000});
  assert.ok(await arrow.evaluate(el=>{
    const b=el.getBoundingClientRect();return el.contains(document.elementFromPoint(b.x+b.width/2,b.y+b.height/2));
  }),'Jump button must be visible and reachable');
  return waitForScrollToSettle(page);
}

async function run(browser,base,mobile){
  const size=mobile?{width:390,height:844}:{width:1360,height:800};
  const context=await browser.newContext({viewport:size,isMobile:mobile,hasTouch:mobile});
  const prefix=mobile?'mobile':'desktop';
  const page=await context.newPage();page.setDefaultTimeout(12000);
  page.on('pageerror',e=>errors.push(e.message));
  const log=page.locator('#conversation'),jump=page.locator('#agent-jump-latest');
  try{
    await page.goto(base);
    await api(page,'inference_status');
    await api(page,'inference_save',{url:'http://127.0.0.1:'+provider.address().port+'/v1',label:'Scroll test',model});
    await page.locator('#assistant-toggle').click();
    await page.locator('#agent-model option[value="'+model+'"]').waitFor({state:'attached'});
    const stream=await startReply(page,prefix+' inspect plans');
    await append(page,stream,prefix+' initial marker',50);await following(page);
    assert.ok(await log.evaluate(log=>log.scrollHeight>log.clientHeight*3));
    await append(page,stream,prefix+' second marker');await following(page);
    const historyTop=await scrollToHistory(page,mobile);
    assert.ok(await log.evaluate(gap)>15);
    await append(page,stream,prefix+' reading marker',25);
    assert.ok(Math.abs(await log.evaluate(n=>n.scrollTop)-historyTop)<=2,'New text moved a detached reader');
    assert.ok(await jump.isVisible());
    await page.locator('#assistant-settings').click();
    await append(page,stream,prefix+' advanced marker',4);
    await page.locator('#assistant-back').click();
    assert.ok(await jump.isVisible());
    assert.ok(Math.abs(await log.evaluate(n=>n.scrollTop)-historyTop)<=2,'Opening Advanced moved a detached reader');
    await page.locator('#agent-message').focus();
    await jump.click();await following(page);
    assert.equal(await page.evaluate(()=>document.activeElement.id),'agent-message');
    await append(page,stream,prefix+' resumed marker');await following(page);
    await page.setViewportSize({width:size.width,height:size.height-90});await following(page);
    await append(page,stream,prefix+' resized marker');await following(page);

    await scrollToHistory(page,mobile,18);
    if(mobile){
      // Native keyboard navigation can resume following at the bottom, too.
      await log.focus();await page.keyboard.press('End');
    }else{
      await page.mouse.wheel(0,16000);
    }
    await following(page);
    await append(page,stream,prefix+' manual return');await following(page);
    await scrollToHistory(page,mobile);
    const anchor=await readingPosition(page);
    stream.end();
    await page.waitForFunction(()=>document.querySelector('#conversation article:last-child .turn-progress')?.hidden);
    await checkReadingPosition(page,anchor,'Finishing a turn moved a detached reader');
    assert.ok(await jump.isVisible());
    const followup=await startReply(page,prefix+' followup');
    await append(page,followup,prefix+' followup marker',20);
    await checkReadingPosition(page,anchor,'Sending a message moved a detached reader');
    await jump.focus();await page.keyboard.press('Enter');await following(page);
    assert.equal(await page.evaluate(()=>document.activeElement.id),'conversation');
    followup.end();
    await page.waitForFunction(()=>document.querySelector('#conversation article:last-child .turn-progress')?.hidden);
    await scrollToHistory(page,mobile);
    await page.locator('#new-chat').click();
    await page.waitForFunction(()=>!document.querySelector('#conversation article')&&!document.querySelector('#agent-message').disabled);
    await following(page);
    const next=await startReply(page,prefix+' second conversation');
    await append(page,next,prefix+' new session marker',36,'\n');await following(page);
    await scrollToHistory(page,mobile);
    const trimmedAnchor=await readingPosition(page);
    next.end();
    await page.waitForFunction(()=>document.querySelector('#conversation article:last-child .turn-progress')?.hidden);
    await checkReadingPosition(page,trimmedAnchor,'Normalizing final whitespace moved the same words');
    await jump.click();await following(page);
    console.log(prefix+': streaming, detached reading, jump, viewport resize, manual return and new session passed');
  }catch(error){
    const state=await log.evaluate(el=>({
      top:el.scrollTop,height:el.clientHeight,content:el.scrollHeight,
      jumpVisible:!!document.querySelector('#agent-jump-latest')?.getClientRects().length,
      focus:document.activeElement.id,turns:el.querySelectorAll('article').length,
      lastAnswerLength:el.querySelector('article:last-child .agent-answer')?.textContent.length
    })).catch(()=>null);
    throw new Error(prefix+' scroll state '+JSON.stringify(state),{cause:error});
  }finally{await context.close()}
}

async function main(){
  const fixture=spawn(process.env.PYTHON||'python',['-B',path.join(__dirname,'provider_fixture.py')],{windowsHide:true,stdio:['pipe','pipe','inherit']});
  const exit=once(fixture,'exit');
  let browser;
  try{
    provider.listen(0,'127.0.0.1');await once(provider,'listening');
    const [base]=await Promise.race([once(createInterface({input:fixture.stdout}),'line'),exit.then(()=>{throw Error('Fixture exited before startup')})]);
    browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL||(process.platform==='win32'?'msedge':undefined),headless:true});
    await run(browser,base,false);await run(browser,base,true);assert.deepEqual(errors,[]);
  }finally{
    if(browser)await browser.close();
    provider.closeAllConnections();provider.close();fixture.stdin.end();await exit;
  }
}
main().catch(e=>{console.error(e);process.exitCode=1});


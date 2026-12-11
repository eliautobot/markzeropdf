// HTTP-compatible speech services and a real browser microphone pipeline using synthetic sound.
const assert=require('node:assert/strict');
const {spawn}=require('node:child_process');
const {once}=require('node:events');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),http=require('node:http');
const {createInterface}=require('node:readline');
const {chromium}=require('playwright-core');

function sound(seconds,quiet){
  const frames=Math.floor(seconds*16000),b=Buffer.alloc(44+frames*2);
  b.write('RIFF');b.writeUInt32LE(b.length-8,4);b.write('WAVEfmt ',8);b.writeUInt32LE(16,16);
  b.writeUInt16LE(1,20);b.writeUInt16LE(1,22);b.writeUInt32LE(16000,24);b.writeUInt32LE(32000,28);b.writeUInt16LE(2,32);b.writeUInt16LE(16,34);
  b.write('data',36);b.writeUInt32LE(frames*2,40);
  for(let i=0;i<frames;i++){const t=i/16000;if(!quiet&&t%6.8>0.45&&t%6.8<4.4)b.writeInt16LE(Math.round(3400*Math.sin(t*2*Math.PI*185)*(1+.35*Math.cos(t*11))),44+i*2)}
  return b
}
async function main(){
  const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'review-voice-'));const wav=path.join(tmp,'microphone.wav');fs.writeFileSync(wav,sound(13.6,false));
  const checks=[],errors=[],partial='Review the',words='Review the sidewalk legend.',reply='Should I save the wording in Notes while the legend is being revised?';
  const fixture=spawn(process.env.PYTHON||'python',['-B',path.join(__dirname,'provider_fixture.py')],{windowsHide:true,stdio:['pipe','pipe','inherit']});
  const exited=once(fixture,'exit');let browser,page,utterance=words,transcripts=0,batch=0;
  const provider=http.createServer(async(req,res)=>{
    try{
      if(req.url==='/v1/models'){res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify({data:[{id:'plan-assistant'}]}));return}
      const parts=[];for await(const chunk of req)parts.push(chunk);const bytes=Buffer.concat(parts);
      if(req.url==='/v1/audio/transcriptions'){
        assert.match(req.headers['content-type'],/multipart\/form-data/);assert.ok(bytes.includes(Buffer.from('stt-test')));assert.ok(bytes.includes(Buffer.from('RIFF')));
        assert.equal(req.headers.authorization,'Bearer fixture-stt');checks.push('stt');
        res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify({text:transcripts++===0?partial:utterance}));return
      }
      const data=JSON.parse(bytes);
      if(req.url==='/v1/audio/speech'){
        assert.equal(data.model,'tts-test');assert.equal(data.voice,'fixture-voice');assert.equal(req.headers.authorization,'Bearer fixture-tts');
        assert.ok(data.input.trim());checks.push('tts');
        if(data.input.includes(reply))utterance='Create two draft comments.';
        if(data.input.includes('Would you like me to apply these changes?')){
          checks.push('proposal');utterance=batch===1?'Only the first change.':'No, cancel changes.'
        }
        if(data.input.includes('Please say apply changes or cancel changes.')){checks.push('clarify');utterance='Apply changes.'}
        if(data.input==='Changes applied.')utterance='Propose another pair.';
        if(data.input==='Changes canceled.')utterance='End live conversation.';
        res.writeHead(200,{'Content-Type':'audio/wav'});res.end(sound(.3,true));return
      }
      assert.equal(req.url,'/v1/chat/completions');const first=data.messages.find(m=>m.role==='user');
      const msg=JSON.parse(typeof first.content==='string'?first.content:first.content[0].text).request;
      res.writeHead(200,{'Content-Type':'text/event-stream'});
      const send=(delta,finish_reason)=>res.write('data: '+JSON.stringify({choices:[{index:0,delta,finish_reason}]})+'\n\n');
      if(msg.startsWith('End')&&!data.messages.some(m=>m.role==='tool')){
        assert.ok(data.tools.find(t=>t.function.name==='open_view').function.parameters.properties.conversation.enum.includes('end_voice'));
        send({tool_calls:[{index:0,id:'stop',type:'function',function:{name:'open_view',arguments:JSON.stringify({conversation:'end_voice'})}}]},null);send({},'tool_calls');checks.push('end')
      }else if((msg==='Create two draft comments.'||msg==='Propose another pair.')&&!data.messages.some(m=>m.role==='tool')){
        batch++;
        const tool_calls=[1,2].map((i,index)=>({index,id:'c'+i,type:'function',function:{name:'comment_create',arguments:JSON.stringify({review:'R',comment:{id:'spoken-'+batch+'-'+i,text:'Check the ramp on sheet '+i+'.'}})}}));
        send({tool_calls},null);send({},'tool_calls')
      }else{send({content:msg.startsWith('End')?'Live conversation ended.':msg===words?reply:'Prepared two comments for review.'},null);send({},'stop');checks.push('answer')}
      res.end('data: [DONE]\n\n')
    }catch(e){errors.push(e.message);if(!res.headersSent)res.writeHead(500);res.end()}
  });
  try{
    provider.listen(0,'127.0.0.1');await once(provider,'listening');const url='http://127.0.0.1:'+provider.address().port+'/v1';
    const [base]=await Promise.race([once(createInterface({input:fixture.stdout}),'line'),exited.then(()=>{throw Error('Fixture exited early')})]);
    browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL||(process.platform==='win32'?'msedge':undefined),headless:true,args:['--autoplay-policy=no-user-gesture-required','--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream','--use-file-for-fake-audio-capture='+wav]});
    const context=await browser.newContext({permissions:['microphone']});const p=await context.newPage();page=p;p.on('pageerror',e=>errors.push(e.message));
    await p.goto(base);await p.evaluate(async url=>{
      const api=async(op,args={})=>{const r=await fetch('/api/'+op,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(args)});if(!r.ok)throw Error(await r.text());return r.json()};
      await api('inference_status');const {active}=await api('inference_save',{label:'Voice QA',model:'plan-assistant',url});
      if(!active)throw Error('Missing test connection');
      window.recordings=[];const get=navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
      navigator.mediaDevices.getUserMedia=async opts=>{const s=await get(opts);window.recordings.push(...s.getTracks());return s};
    },url);
    const requests=[],decisions=[];p.on('request',r=>{
      if(r.url().endsWith('/api/voice_transcribe'))requests.push(r.postDataJSON().partial===true?'partial':'final');
      if(/\/api\/assistant_(confirm|cancel)$/.test(r.url()))decisions.push({op:r.url().split('_').pop(),...r.postDataJSON()})
    });
    await p.locator('#assistant-toggle').click();await p.locator('#agent-model option[value=plan-assistant]').waitFor({state:'attached'});
    await p.locator('#assistant-settings').click();
    // The test microphone loops with a 2.85-second gap between turns.
    await p.locator('#voice-settings summary').click();
    await p.locator('#voice-pause-delay').selectOption('2000');
    for(const direction of ['stt','tts']){
      const box=p.locator('#voice-connections [data-side="'+direction+'"]');
      await box.locator('[name=kind]').selectOption('compatible');await box.locator('[name=url]').fill(url);
      await box.locator('[name=model]').fill(direction+'-test');await box.locator('[name=key]').fill('fixture-'+direction);
      if(direction==='tts')await box.locator('[name=voice]').fill('fixture-voice')
    }
    const saved=p.waitForResponse(r=>r.url().endsWith('/api/voice_settings_save'));
    await p.getByRole('button',{name:'Save speech settings'}).click();
    const result=await saved;assert.equal(result.status(),200);
    const publicSettings=await result.text();assert.ok(!publicSettings.includes('fixture-stt')&&!publicSettings.includes('fixture-tts'));
    await p.getByText('Speech settings saved.',{exact:true}).waitFor();
    await p.locator('#assistant-back').click();
    const live=p.locator('#voice-mode');assert.equal(await live.evaluate(b=>b.tagName),'BUTTON');await live.click();
    await p.waitForFunction(()=>document.getElementById('agent-message').value.includes('Review the')&&window.recordings[0]?.readyState==='live',null,{timeout:20000});
    assert.ok(requests.includes('partial'));assert.ok(!requests.includes('final'));
    await p.locator('.agent-answer').filter({hasText:reply}).waitFor({timeout:45000});
    await p.waitForFunction(()=>window.recordings.length>=2&&window.recordings[0].readyState==='ended',null,{timeout:20000});
    assert.equal(await live.getAttribute('aria-pressed'),'true');
    await p.waitForFunction(()=>document.getElementById('voice-mode').getAttribute('aria-pressed')==='false',null,{timeout:95000});
    assert.ok(await p.evaluate(()=>window.recordings.every(r=>r.readyState==='ended')));
    assert.ok(requests.filter(k=>k==='final').length>=6);assert.ok(checks.includes('end'));assert.ok(checks.includes('tts'));assert.deepEqual(errors,[]);
    assert.equal(checks.filter(k=>k==='proposal').length,2);assert.ok(checks.includes('clarify'));
    assert.deepEqual(decisions.map(d=>[d.op,d.via]),[['confirm','voice'],['cancel','voice']]);
    assert.notEqual(decisions[0].id,decisions[1].id);assert.equal(decisions[0].session,decisions[1].session);
    const rows=await p.evaluate(async()=>await(await fetch('/api/comments_list',{method:'POST',headers:{'Content-Type':'application/json','X-Client':'dashboard'},body:JSON.stringify({review:'R'})})).json());
    assert.deepEqual(rows.filter(r=>r.id.startsWith('spoken-')).map(r=>r.id).sort(),['spoken-1-1','spoken-1-2']);
    console.log('Browser voice capture streamed a transcript, spoke the approval question, clarified a partial decision, applied the first batch, canceled the second and continued hands-free until spoken stop.')
  }catch(error){if(page)console.error({status:await page.locator('#voice-status').textContent(),chat:await page.locator('#conversation').innerText(),checks,errors,tracks:await page.evaluate(()=>window.recordings?.map(r=>r.readyState))});throw error}finally{if(browser)await browser.close();fixture.stdin.end();await exited;provider.closeAllConnections();provider.close();fs.unlinkSync(wav);fs.rmdirSync(tmp)}
}
main().catch(e=>{console.error(e);process.exitCode=1});


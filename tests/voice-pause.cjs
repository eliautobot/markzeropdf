// Verify microphone segmentation and delivery against a disposable MarkZeroPDF server.
const assert = require('node:assert/strict');
const {spawn} = require('node:child_process');
const {once} = require('node:events');
const fs = require('node:fs');
const http = require('node:http');
const path = require('node:path');
const {createInterface} = require('node:readline');
const {chromium} = require('playwright-core');

function gate() {
  let open;
  const wait = new Promise(resolve => { open = resolve });
  return {open,wait};
}

async function within(promise,ms,message) {
  let timer;
  try{return await Promise.race([promise,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error(message)),ms)})])}
  finally{clearTimeout(timer)}
}

function tone(hz) {
  const frames = 12800, wav = Buffer.alloc(44+frames*2);
  wav.write('RIFF'); wav.writeUInt32LE(wav.length-8,4); wav.write('WAVEfmt ',8); wav.writeUInt32LE(16,16);
  wav.writeUInt16LE(1,20); wav.writeUInt16LE(1,22); wav.writeUInt32LE(16000,24); wav.writeUInt32LE(32000,28);
  wav.writeUInt16LE(2,32); wav.writeUInt16LE(16,34); wav.write('data',36); wav.writeUInt32LE(frames*2,40);
  for (let i=0;i<frames;i++) wav.writeInt16LE(Math.round(4100*Math.sin(i*2*Math.PI*hz/16000)),44+i*2);
  return wav;
}

function acousticGap(base64) {
  const wav = Buffer.from(base64,'base64'), frame = 320;
  assert.equal(wav.toString('ascii',0,4),'RIFF');
  assert.equal(wav.readUInt32LE(24),16000);
  let gap=0,largestGap=0,heard=false;
  for (let offset=44;offset+frame*2<=wav.length;offset+=frame*2) {
    let sum=0;
    for (let i=0;i<frame;i++) sum+=wav.readInt16LE(offset+i*2)**2;
    if (sum/frame>200**2) {
      if (heard) largestGap=Math.max(largestGap,gap);
      heard=true;gap=0;
    } else if (heard) gap+=.02;
  }
  return largestGap;
}

// The two generated tones have different frequencies. Report only markers present in this preview.
function toneTranscript(base64) {
  const wav=Buffer.from(base64,'base64'),labels=new Set();
  for(let offset=44;offset+1280<=wav.length;offset+=1280){
    let power=0,crossings=0,last=0;
    for(let i=0;i<640;i++){
      const value=wav.readInt16LE(offset+2*i);
      if(i&&(value>=0)!==(last>=0))crossings++;
      power+=value*value;last=value;
    }
    if(power/640<200**2)continue;
    if(Math.abs(crossings-17)<=2)labels.add('Check the sidewalk.');
    if(Math.abs(crossings-37)<=2)labels.add('Review the drainage.');
  }
  return [...labels].join(' ');
}

async function main() {
  const fixture=spawn(process.env.PYTHON||'python',['-B',path.join(__dirname,'provider_fixture.py')],
    {windowsHide:true,stdio:['pipe','pipe','inherit']});
  const exited=once(fixture,'exit');
  const firstFinal=gate(),finalTranscript=gate(),firstSend=gate(),accept=gate(),answer=gate(),manualFinish=gate();
  const errors=[],sends=[],audio=[],previewDurations=[],expected='Check the sidewalk. Review the drainage.';
  const clips=process.env.REVIEW_TEST_PAUSE_CLIPS?JSON.parse(process.env.REVIEW_TEST_PAUSE_CLIPS).map(name=>fs.readFileSync(name)):[tone(210),tone(460)];
  const atLimit=process.argv.includes('--five-minutes'),longMessage=process.argv.includes('--long-message');
  const closingPreview=gate(),closingTexts=[];
  let awaitingClosingPreview=false;
  let browser,page,failSend=false,loseAcknowledgment=false;
  const model=http.createServer(async(req,res)=>{
    if (req.url==='/v1/models') {
      res.setHeader('content-type','application/json');res.end(JSON.stringify({data:[{id:'pause-test'}]}));return;
    }
    for await(const _chunk of req) {}
    await answer.wait;
    res.setHeader('content-type','application/json');res.end(JSON.stringify({choices:[{message:{role:'assistant',content:'I received the review request.'},finish_reason:'stop'}]}));
  });
  try {
    model.listen(0,'127.0.0.1');await once(model,'listening');
    const [base]=await Promise.race([once(createInterface({input:fixture.stdout}),'line'),exited.then(()=>{throw Error('Fixture exited')})]);
    browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL||(process.platform==='win32'?'msedge':undefined),headless:true,args:['--autoplay-policy=no-user-gesture-required']});
    page=await browser.newPage({viewport:{width:390,height:844},reducedMotion:'reduce'});
    page.on('pageerror',e=>errors.push(e.message));
    await page.addInitScript(()=>{
      window.sources=[];
      navigator.mediaDevices.getUserMedia=async()=>{
        const ctx=new AudioContext(),sink=ctx.createMediaStreamDestination();
        await ctx.resume();
        const track=sink.stream.getAudioTracks()[0],stop=track.stop.bind(track);
        const input={ctx,sink,track,opened:performance.now()};
        track.stop=()=>{input.closed=performance.now();stop();void ctx.close().catch(()=>{})};
        window.sources.push(input);return sink.stream;
      };
      window.playClip=async (b64,at)=>{
        const {ctx,sink}=window.sources.at(-1);
        const samples=Uint8Array.from(atob(b64),c=>c.charCodeAt(0));
        const source=ctx.createBufferSource();source.buffer=await ctx.decodeAudioData(samples.buffer);
        source.connect(sink);source.start(at||0);
      };
    });
    if((atLimit||longMessage)&&process.env.REVIEW_TEST_PAUSE_CLIPS){
      page.on('response',async result=>{
        if(!result.url().endsWith('/api/voice_transcribe')||!result.request().postDataJSON().partial)return;
        try{
          const reply=await result.json();
          if(awaitingClosingPreview&&reply.text?.trim()){closingTexts.push(reply.text.trim());closingPreview.open()}
          console.log('Live transcription',result.status(),reply);
        }catch{}
      });
    }
    if(!process.env.REVIEW_TEST_PAUSE_CLIPS){
      // Transcription is answered by this test below, so the computer needs no speech engine of its own: report it as ready.
      await page.route('**/api/voice_settings',async route=>{
        const real=await route.fetch(),body=await real.json();
        if(body?.selection)body.selection.local_ready=true;
        await route.fulfill({response:real,json:body});
      });
    }
    await page.goto(base);
    await page.evaluate(async url=>{
      const api=async(op,body)=>{const r=await fetch('/api/'+op,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(body)});if(!r.ok)throw Error(await r.text());return r.json()};
      await api('inference_status',{});await api('inference_save',{label:'Pause QA',model:'pause-test',url});
    },'http://127.0.0.1:'+model.address().port+'/v1');
    await page.route('**/api/voice_transcribe',async route=>{
      const payload=route.request().postDataJSON();
      if(payload.partial){
        if(atLimit||longMessage)previewDurations.push(Buffer.from(payload.audio.slice(0,60),'base64').readUInt32LE(40)/32000);
        if(process.env.REVIEW_TEST_PAUSE_CLIPS){await route.continue();return}
        await route.fulfill({json:{text:atLimit||longMessage?toneTranscript(payload.audio):'Check the sidewalk.'}});return;
      }
      audio.push(payload.audio);firstFinal.open();await finalTranscript.wait;
      if(failSend)await manualFinish.wait;
      if(process.env.REVIEW_TEST_PAUSE_CLIPS){await route.continue();return}
      await route.fulfill({json:{text:atLimit||longMessage?toneTranscript(payload.audio):expected}});
    });
    await page.route('**/api/assistant_send',async route=>{
      sends.push(route.request().postDataJSON());firstSend.open();await accept.wait;
      if(failSend){await route.abort();return}
      if(loseAcknowledgment){
        const committed=await route.fetch();
        assert.equal(committed.status(),200);await committed.dispose();
        await route.abort('connectionreset');return;
      }
      await route.continue();
    });
    const phase=value=>page.locator('#voice-activity[data-phase="'+value+'"]').waitFor({state:'attached',timeout:20000});
    const clip=(index,at)=>page.evaluate(([wav,time])=>window.playClip(wav,time),[clips[index].toString('base64'),at]);
    const live=page.locator('#voice-mode'),pref=page.locator('#voice-pause-delay');
    async function preferences(value) {
      await page.locator('#assistant-settings').click();
      const section=pref.locator('xpath=ancestor::details[1]');
      if(await section.count() && !await section.evaluate(el=>el.open)) await section.locator('summary').click();
      if(value!==undefined)await pref.selectOption(value);
    }
    async function openChat() {
      await page.locator('#assistant-toggle').click();await page.locator('#agent-model option[value="pause-test"]').waitFor({state:'attached'});
    }
    await openChat();await preferences();assert.equal(await pref.inputValue(),'4000');
    assert.deepEqual(await pref.locator('option').evaluateAll(items=>items.map(i=>i.value)),['2000','4000','6000','10000','manual']);
    await pref.selectOption('manual');await page.reload();await openChat();await preferences();
    assert.equal(await pref.inputValue(),'manual');await page.locator('#assistant-back').click();
    await live.click();await phase('listening');await clip(0);await phase('recording');
    // Optional wall-clock test. Schedule the second phrase on the original WebAudio stream.
    if(atLimit||longMessage){
      const sourceCount=await page.evaluate(()=>window.sources.length);
      const secondPhraseAt=atLimit?294:48;
      await clip(1,secondPhraseAt);
      console.log('Recording with a second phrase scheduled at '+secondPhraseAt+' seconds on the same stream.');
      await page.waitForFunction(()=>window.sources.at(-1).ctx.currentTime>=47,null,{timeout:60000});
      assert.equal(await page.evaluate(()=>window.sources.at(-1).track.readyState),'live');
      assert.equal(audio.length,0);assert.equal(sends.length,0);
      if(!atLimit){
        const earlyPreview=await page.locator('#agent-message').inputValue();
        assert.ok(earlyPreview.trim(),'First phrase never reached the composer');
        awaitingClosingPreview=true;
        await page.waitForFunction(()=>window.sources.at(-1).ctx.currentTime>=53,null,{timeout:12000});
        if(process.env.REVIEW_TEST_PAUSE_CLIPS){
          // The installed faster preview model can choose different words than the final transcription.
          await within(closingPreview.wait,30000,'No live transcript returned after the pause');
          await page.waitForFunction(early=>{const draft=document.getElementById('agent-message').value;return draft.startsWith(early)&&draft.slice(early.length).trim().length>0},earlyPreview,{timeout:5000});
          const visible=await page.locator('#agent-message').inputValue();
          assert.ok(closingTexts.some(text=>visible.endsWith(text)),'Closing preview did not reach the composer: '+visible);
        }else{
          await page.waitForFunction(()=>/sidewalk[\s\S]*drainage/i.test(document.getElementById('agent-message').value));
        }
        await page.locator('#dictate').click();
      }
      await within(firstFinal.wait,atLimit?265000:10000,'Long recording failed to finalize');
      await phase('transcribing');
      assert.equal(await page.evaluate(()=>window.sources.length),sourceCount);
      assert.equal(await page.evaluate(()=>window.sources.at(-1).track.readyState),'ended');
      const wav=Buffer.from(audio[0],'base64'),frames=wav.readUInt32LE(40)/2;
      assert.equal(wav.readUInt32LE(24),16000);
      assert.equal(wav.length,44+2*frames);
      const duration=frames/16000;
      const wallSeconds=await page.evaluate(()=>{const input=window.sources.at(-1);return (input.closed-input.opened)/1000});
      if(atLimit)assert.ok(wallSeconds>=297&&wallSeconds<=305,'Microphone wall-clock time: '+wallSeconds);
      // Under CPU contention, an input may deliver fewer audio quanta than the wall clock advances.
      assert.ok(duration>=(atLimit?294:52)&&duration<=(atLimit?300:85),'Captured seconds: '+duration);
      assert.ok(acousticGap(audio[0])>secondPhraseAt-6,'Missing early or late audio on the recorded waveform');
      assert.ok(previewDurations.length>0);
      assert.ok(Math.max(...previewDurations)<=14,'A live preview exceeded the 14-second window');
      finalTranscript.open();
      if(atLimit){
        await page.locator('#voice-activity[data-phase="review"]').waitFor({timeout:300000});
        assert.ok((await page.locator('#voice-status').innerText()).includes('recording limit'));
        const draft=await page.locator('#agent-message').inputValue();
        assert.match(draft,/sidewalk/i);assert.match(draft,/drainage/i);
        assert.equal(sends.length,0);
        await live.click();await page.locator('#agent-send').click();
      }else await within(firstSend.wait,120000,'Long message did not submit after finishing');
      assert.equal(audio.length,1);accept.open();answer.open();
      await page.locator('.agent-answer').filter({hasText:'I received'}).waitFor();
      assert.equal(sends.length,1);assert.match(sends[0].message,/sidewalk/i);assert.match(sends[0].message,/drainage/i);
      assert.deepEqual(errors,[]);
      console.log('Long capture passed:',frames+' samples,',duration.toFixed(3)+' audio seconds,',wallSeconds.toFixed(3)+' wall seconds.',atLimit?'Held a draft then sent once:':'Finished early and sent once:',sends[0].message);
      return;
    }
    await page.waitForTimeout(5100);
    assert.equal(await live.getAttribute('aria-pressed'),'true');assert.equal(audio.length,0);
    await live.click();assert.equal(sends.length,0);

    // Returning speech after the old 1.25-second cutoff must keep the original track and utterance.
    await preferences('4000');await page.locator('#assistant-back').click();await live.click();await phase('listening');
    await clip(0);await phase('recording');await phase('countdown');
    assert.ok((await page.locator('#voice-remaining').innerText()).match(/\d/));
    const countdown=page.locator('#voice-countdown-fill');
    const remaining=()=>countdown.evaluate(el=>new DOMMatrix(getComputedStyle(el).transform).a);
    const initial=await remaining();assert.ok(initial>0 && initial<=1);
    const stage=await page.locator('#voice-activity').boundingBox();assert.ok(stage.width>120 && stage.x>=0 && stage.x+stage.width<=391);
    await page.waitForTimeout(1400);
    await phase('countdown');const during=await remaining();
    assert.ok(during<initial);assert.equal(await page.locator('#dictate').getAttribute('aria-pressed'),'true');
    assert.equal(audio.length,0);assert.equal(sends.length,0);
    const original=await page.evaluate(()=>window.sources.length);
    await clip(1);await phase('recording');await phase('countdown');
    assert.ok(await remaining()>during);
    assert.equal(await page.evaluate(()=>window.sources.length),original);
    await within(firstFinal.wait,8000,'No final transcription arrived after the full pause');
    await phase('transcribing');
    assert.equal(await page.evaluate(()=>window.sources.at(-1).track.readyState),'ended');
    assert.ok(acousticGap(audio[0])>1.3,'Both parts of the recording should surround a genuine pause');
    assert.equal(sends.length,0);
    finalTranscript.open();await within(firstSend.wait,40000,'Final recognition did not reach send');await phase('sending');
    const sent=page.locator('.assistant-turn[data-turn="'+sends[0].id+'"] .voice-delivery');
    await page.locator('.assistant-turn[data-turn="'+sends[0].id+'"] .user-message').waitFor();
    assert.ok(!await sent.isVisible());assert.equal(sends.length,1);
    assert.match(sends[0].message,/sidewalk/i);assert.match(sends[0].message,/drainage/i);
    accept.open();await sent.waitFor();assert.equal((await sent.innerText()).trim(),'Sent');
    assert.equal(audio.length,1);assert.deepEqual(errors,[]);
    if(await live.getAttribute('aria-pressed')==='true')await live.click();
    answer.open();await page.locator('.agent-answer').filter({hasText:'I received'}).waitFor();
    // Cancel an armed send. Silence after the mic closes must never make the canceled recording deliver.
    await preferences('2000');await page.locator('#assistant-back').click();
    await live.click();await phase('listening');await clip(0);await phase('countdown');await live.click();
    await page.waitForTimeout(2200);assert.equal(sends.length,1);assert.equal(audio.length,1);
    if(!process.env.REVIEW_TEST_PAUSE_CLIPS){
      // Send pressed during an interim transcript must submit the final words once, even if Enter follows.
      failSend=true;await page.locator('#dictate').click();await phase('listening');await clip(0);await phase('recording');
      await page.waitForFunction(()=>document.getElementById('agent-message').value==='Check the sidewalk.');
      await page.locator('#agent-send').click();await phase('transcribing');await page.locator('#agent-message').press('Enter');
      assert.equal(sends.length,1);manualFinish.open();
      await page.getByText('Message unsent',{exact:true}).waitFor();await phase('error');
      assert.equal(sends[1].message,expected);
      assert.equal(sends.length,2);assert.ok(!await page.locator('.assistant-turn[data-turn="'+sends[1].id+'"] .voice-delivery').isVisible());
      // The retry commits, then loses the HTTP reply. Reconciliation must acknowledge the same stored turn.
      failSend=false;loseAcknowledgment=true;
      await page.getByRole('button',{name:'Retry message'}).click();
      await page.locator('.assistant-turn[data-turn="'+sends[1].id+'"] .voice-delivery').waitFor();
      assert.equal(sends.length,3);assert.equal(sends[1].id,sends[2].id);
      const ids=await page.evaluate(async session=>{
        const r=await fetch('/api/assistant_get',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({session})});
        if(!r.ok)throw Error(await r.text());return (await r.json()).turns.map(t=>t.id);
      },sends[0].session);
      assert.deepEqual(ids,[sends[0].id,sends[1].id]);
    }
    console.log('Live recording, a '+acousticGap(audio[0]).toFixed(2)+'s mid-sentence pause, resumed speech on the same track, a single server-confirmed send, cancel, manual timing and mobile layout passed. Transcript:',sends[0].message);
  }catch(e){
    if(page) console.error({phases:await page.locator('#voice-activity').getAttribute('data-phase').catch(()=>null),status:await page.locator('#voice-status').textContent().catch(()=>null),draft:await page.locator('#agent-message').inputValue().catch(()=>null),sends:sends.map(s=>s.message),finalAudio:audio.length,errors});
    throw e;
  }finally{
    finalTranscript.open();accept.open();answer.open();manualFinish.open();
    if(browser)await browser.close();fixture.stdin.end();await exited;model.closeAllConnections();model.close();
  }
}
main().catch(e=>{console.error(e);process.exitCode=1});

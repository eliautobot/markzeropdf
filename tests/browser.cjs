const {chromium}=require('playwright-core'),assert=require('node:assert/strict');
(async()=>{
const {spawn}=require('node:child_process'), {once}=require('node:events'), {createInterface}=require('node:readline'), path=require('node:path');
const fs=require('node:fs'),os=require('node:os');
const audioDir=process.env.REVIEW_TEST_AUDIO?fs.mkdtempSync(path.join(os.tmpdir(),'markzeropdf-voice-')):null;
const audio=audioDir?path.join(audioDir,'capture.wav'):null;
const fixture=spawn(process.env.PYTHON || 'python',['-B',path.join(__dirname,'provider_fixture.py')],{stdio:['pipe','pipe','inherit'],windowsHide:true,env:{...process.env,REVIEW_TEST_CAPTURE_PATH:audio||''}});
const finished=once(fixture,'exit');
let b;
try {
 const lines=createInterface({input:fixture.stdout});
 const [base]=await Promise.race([once(lines,'line'),finished.then(()=>{throw new Error('Fixture exited before startup')})]);

 const feedId=(await (await fetch(base+'/live-activity')).json()).instance;
 b=await chromium.launch({channel:process.env.BROWSER_CHANNEL || (process.platform==='win32'?'msedge':undefined),headless:true,
   args:audio?['--use-fake-device-for-media-stream','--use-fake-ui-for-media-stream','--use-file-for-fake-audio-capture='+audio]:[]});
try{
 const a=await b.newContext(), p=await a.newPage(), other=await b.newContext(), q=await other.newPage();
 const errors=[];p.on('pageerror',e=>errors.push(e.message));
 await p.goto(base);await p.locator('#account').click();await p.getByText('Continue with ChatGPT',{exact:true}).waitFor();
 await q.goto(base);await q.locator('#account').click();await q.getByText('Continue with ChatGPT',{exact:true}).waitFor();
 let authorize;
 await p.route('https://auth.openai.com/api/accounts/authorize?**',async route=>{
   authorize=new URL(route.request().url());await route.fulfill({contentType:'text/html',body:'Fixture authorization'});
 });
 await p.getByText('Continue with ChatGPT',{exact:true}).click();await p.waitForURL('https://auth.openai.com/**');
 assert.equal(authorize.searchParams.get('code_challenge_method'),'S256');
 const callback=new URL(authorize.searchParams.get('redirect_uri')); callback.search=new URLSearchParams({code:'synthetic-code',client_id:'fixture-client',state:authorize.searchParams.get('state')});
 await q.goto(callback.toString());assert.match(await q.locator('body').innerText(),/expired|replaced/);
 await p.goto(callback.toString());await p.getByText('Your ChatGPT account is connected.').waitFor();
 await p.getByText('Return to MarkZeroPDF').click();await p.locator('[data-open="R"]').click();await p.locator('[data-mode=inbox]').waitFor();

 await p.locator('#account').click();await p.getByText('Test connection',{exact:true}).click();await p.getByText('Plan access verified with model-fixture.').waitFor();
 await p.locator('#mclose').click();await p.locator('[data-mode=inbox]').click();
 await p.locator('[data-run="C"]').click();await p.locator('#mb').getByLabel('Model',{exact:true}).waitFor();
 await p.locator('#mb').getByText('Run with ChatGPT',{exact:true}).click();
 await p.locator('.card').getByText(/Proposed fixture response/).waitFor();
 const record=await p.evaluate(async()=>await (await fetch('/api/comment_get',{method:'POST',headers:{'Content-Type':'application/json','X-Client':'dashboard'},body:JSON.stringify({review:'R',id:'C'})})).json());
 assert.equal(record.status,'needs_input');assert.equal(record.response,'');
 await p.locator('#assistant-toggle').click();await p.locator('#agent-model').selectOption('model-fixture');await p.locator('#agent-effort').selectOption('high');
 if(audio){
   await a.grantPermissions(['microphone'],{origin:base});
   await p.evaluate(()=>{
     window.voiceEvents=[];window.voiceTracks=[];
     const get=navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
     navigator.mediaDevices.getUserMedia=async opts=>{
       const stream=await get(opts);window.voiceTracks.push(...stream.getTracks());window.voiceEvents.push('mic');return stream
     };
     const speak=speechSynthesis.speak.bind(speechSynthesis);
     speechSynthesis.speak=u=>{
       u.addEventListener('start',()=>window.voiceEvents.push(window.voiceTracks.every(t=>t.readyState==='ended')?'speaking':'echo'));
       u.addEventListener('end',()=>window.voiceEvents.push('spoken'));speak(u)
     };
   });
   await p.locator('#assistant-settings').click();await p.locator('#voice-settings summary').click();
   await p.getByRole('button',{name:'Identify microphones'}).click();
   await p.getByText('Choose the microphone you want to record.').waitFor();
   const selected=await p.locator('#voice-input option').evaluateAll(opts=>opts.find(o=>o.value&&o.value!=='communications')?.value);
   assert.ok(selected);await p.locator('#voice-input').selectOption(selected);
   await p.locator('#assistant-back').click();
   await p.getByRole('button',{name:'Start microphone'}).click();
   await p.getByRole('img',{name:'Live microphone waveform'}).waitFor();
   await p.waitForFunction(()=>{
     const el=document.getElementById('voice-wave'),g=el.getContext('2d');
     const pixels=g.getImageData(0,0,el.width,el.height).data;let top=el.height,bottom=0;
     for(let i=3;i<pixels.length;i+=4)if(pixels[i]){const y=Math.floor((i/4)/el.width);top=Math.min(top,y);bottom=Math.max(bottom,y)}
     return bottom-top>=6
   });
   const inputRequest=p.waitForRequest(r=>r.url().endsWith('/api/voice_transcribe')&&!r.postDataJSON().partial);
   await p.waitForTimeout(3200);await p.getByRole('button',{name:'Finish recording'}).click();
   await p.getByText('Transcript ready. Edit or send your message.').waitFor();
   const transcript=await p.locator('#agent-message').inputValue();
   if(process.env.REVIEW_TEST_EXPECTED){const norm=s=>s.toLowerCase().replace(/[^a-z0-9 ]/g,'').trim();assert.equal(norm(transcript),norm(process.env.REVIEW_TEST_EXPECTED))}
   else assert.match(transcript,/review|project|creat/i);
   const recorded=(await inputRequest).postDataJSON();
   assert.equal(recorded.route,'local');
   assert.ok(await p.locator('#voice-preview').evaluate(async(a,base64)=>{
     const bytes=new Uint8Array(await (await fetch(a.src)).arrayBuffer()),sent=atob(base64);
     return bytes.length===sent.length&&bytes.every((b,i)=>b===sent.charCodeAt(i))
   },recorded.audio));
   assert.equal(await p.evaluate(()=>window.voiceTracks.at(-1).getConstraints().deviceId.exact),selected);
   await p.locator('#agent-message').fill('');
   await p.locator('#voice-mode').click();
   await p.getByText('Ready for the next sheet.',{exact:true}).waitFor({timeout:60000});
   await p.waitForFunction(()=>window.voiceEvents.join(',').includes('speaking,spoken,mic'),{},{timeout:15000});
   await p.locator('#voice-mode').click();
   assert.ok(await p.evaluate(()=>window.voiceTracks.every(t=>t.readyState==='ended')&&!window.voiceEvents.includes('echo')));
   await p.getByRole('button',{name:'Read aloud'}).last().click();
   await p.getByRole('button',{name:'Stop audio'}).click();await p.getByText('Playback stopped.').waitFor();
   // Use a deterministic command for the approval branch after exercising the native recognizer above.
   await p.route('**/api/voice_transcribe',route=>route.fulfill({json:{text:'Create a project and two reviews'}}));
   await p.locator('#voice-mode').click();
   await p.getByRole('button',{name:'Apply changes'}).waitFor();
   await p.locator('#voice-status').filter({hasText:'Listening for your decision'}).waitFor();
   assert.equal(await p.locator('#voice-mode').getAttribute('aria-pressed'),'true');await p.locator('#voice-mode').click();
   assert.ok(await p.evaluate(()=>window.voiceTracks.every(t=>t.readyState==='ended')));
   await p.unroute('**/api/voice_transcribe');
   console.log('Live waveform, transcription, spoken turn-taking, replay, stop and listening for proposal decisions passed.');
 }else{
   await p.locator('#agent-message').fill('Create a project and two reviews');await p.locator('#agent-send').click();
 }
 await p.getByRole('button',{name:'Apply changes'}).click();await p.locator('.project-heading h1').filter({hasText:'North Parkway'}).waitFor();
 await p.locator('[data-open="W60"]').waitFor();await p.locator('#new-chat').click();
 await p.locator('#agent-message').fill('Scan both plan pages');await p.locator('#agent-send').click();
 try{await p.getByRole('button',{name:'Preview pin'}).first().click({timeout:12000})}catch(e){throw Error((await p.locator('#assistant-panel').innerText())+' '+e.message)}
 await p.locator('.pin-proof img').waitFor();assert.match(await p.locator('.pin-proof img').getAttribute('src'),/^data:image/);
 await p.locator('#mclose').click();await p.getByRole('button',{name:'Apply changes'}).click();
 await p.locator('#conversation strong').filter({hasText:'Applied'}).waitFor();
 assert.equal(await p.locator('[data-session-id]').count(),2);await p.locator('#assistant-close').click();
 await p.waitForFunction(()=>document.getElementById('live-phase').textContent==='Finished');
 await p.locator('#home').click();await p.locator('[data-project-key="W"]').click();await p.locator('[data-new-review]').click();await p.locator('#details-form [name=name]').fill('90% inspection');await p.locator('#details-form button').click();
 await p.getByRole('button',{name:'90% inspection',exact:true}).waitFor();await p.locator('[data-carry]').click();await p.locator('#carry-form button').click();await p.getByText('No new open comments to carry forward.').waitFor();await p.locator('#mclose').click();
 // Sharing the program is a link in the Workspace dialog: the folder needs no second command file.
 {await p.locator('#setup').click();const link=p.locator('#mb a[href="/program-copy"]');await link.waitFor();
  const [copy]=await Promise.all([p.waitForEvent('download'),link.click()]);
  assert.match(copy.suggestedFilename(),/^MarkZeroPDF \d+\.\d+\.\d+\.zip$/);assert.equal(await copy.failure(),null);
  const saved=await copy.path();assert.ok(fs.statSync(saved).size>500000);assert.equal(fs.readFileSync(saved).subarray(0,2).toString(),'PK');
  await p.locator('#mclose').click()}
 if(audio){
   await p.locator('#account').click();await p.locator('#mb summary').filter({hasText:'OpenAI voice'}).click();
   await p.getByLabel('OpenAI audio API key').fill('fixture-audio-key');await p.getByRole('button',{name:'Save audio key'}).click();
   await p.getByText('Audio key saved.').waitFor();await p.locator('#mclose').click();await p.locator('#assistant-toggle').click();
   await p.waitForFunction(()=>document.getElementById('voice-engine').textContent.includes('Playback · OpenAI'));
   await p.locator('#dictate').click();await p.getByRole('button',{name:'Finish recording'}).waitFor();await p.waitForTimeout(3500);await p.locator('#dictate').click();
   await p.waitForFunction(()=>document.getElementById('agent-message').value==='Provider audio was received.');
   await p.evaluate(()=>document.addEventListener('playing',e=>{if(e.target instanceof HTMLAudioElement)window.cloudPlayed=true},true));
   const audioResult=p.waitForResponse(r=>r.url().endsWith('/api/voice_speak'));await p.locator('[data-read]').last().click();
   assert.equal((await audioResult).status(),200);await p.waitForFunction(()=>window.cloudPlayed||document.querySelector('#voice-status').textContent==='');await p.locator('#assistant-close').click()
 }
 await q.goto(base);await q.locator('#account').click();await q.getByText('Continue with ChatGPT',{exact:true}).waitFor();
 await p.locator('#account').click();await p.getByText('Sign out',{exact:true}).click();await p.getByText('Signed out of ChatGPT.').waitFor();
 const activity=(await(await fetch(base+'/live-activity?after=0&instance='+feedId)).json()).events;
 assert.deepEqual(activity.filter(e=>e.origin==='Assistant'&&e.op==='scan_pdf'&&e.phase==='draft').map(e=>e.target.page),[1,2]);
 assert.ok(activity.some(e=>e.origin==='Hand-off'&&e.target.doc==='N'&&e.phase==='viewed'));
 assert.ok(activity.some(e=>e.origin==='Hand-off'&&e.target.field==='chat'&&e.phase==='saved'));
 assert.deepEqual(errors,[]);console.log('Two isolated browser profiles, signed callback and plan consent, model catalog, connection test, queued claim, evidence call, proposal, human disposition, logout passed.');
}finally{await b.close()}
}finally{fixture.stdin.end();await finished;if(audioDir){fs.rmSync(audio,{force:true});fs.rmdirSync(audioDir)}}
})().catch(e=>{console.error(e);process.exitCode=1});


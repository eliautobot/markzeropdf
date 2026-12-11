// Exercise live conversation transitions against browser audio tracks with deterministic speech output.
const {chromium}=require('playwright-core');
const assert=require('node:assert/strict');
const http=require('node:http');
const fs=require('node:fs/promises');
const path=require('node:path');
const {once}=require('node:events');

(async()=>{
  const server=http.createServer(async(req,res)=>{
    if(['/voice.js','/recorder.js'].includes(req.url)){
      res.setHeader('Content-Type','text/javascript');res.end(await fs.readFile(path.join(__dirname,'..','web',req.url.slice(1))));return
    }
    res.setHeader('Content-Type','text/html');res.end('<button id="mode">Live conversation</button><button id="mic"></button><button id="stop"></button><canvas id="wave"></canvas><textarea id="draft"></textarea><p id="status"></p><details id="settings"><select id="devices"></select><button id="identify"></button><label><span></span><audio id="preview"></audio></label></details>')
  });
  server.listen(0,'127.0.0.1');await once(server,'listening');
  const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL||(process.platform==='win32'?'msedge':undefined),headless:true,args:['--autoplay-policy=no-user-gesture-required']});
  try{
    const p=await browser.newPage();await p.goto('http://127.0.0.1:'+server.address().port);
    await p.evaluate(async()=>{
      const {voiceControl}=await import('/voice.js');const id=n=>document.getElementById(n);
      const tracks=window.testTracks=[],spoken=window.testSpoken=[];
      navigator.mediaDevices.getUserMedia=async()=>{
        const ac=new AudioContext(),sink=ac.createMediaStreamDestination(),track=sink.stream.getAudioTracks()[0];
        if(window.testSound){const tone=ac.createOscillator();tone.connect(sink);tone.start();await ac.resume()}
        const end=track.stop.bind(track);track.stop=()=>{end();ac.close().catch(()=>{})};tracks.push(track);return sink.stream
      };
      Object.defineProperty(window,'speechSynthesis',{value:{
        getVoices:()=>[{voiceURI:'test',localService:true,lang:'en-US',default:true}],
        speak(u){
          if(tracks.some(t=>t.readyState==='live'))throw Error('Mic is still open during playback');
          spoken.push(u.text);u.onstart?.();setTimeout(()=>u.onend?.(),12)
        },cancel(){}
      }});
      Object.defineProperty(window,'SpeechSynthesisUtterance',{value:class {constructor(text){this.text=text}}});
      window.voice=voiceControl({button:id('mic'),canvas:id('wave'),mode:id('mode'),stopPlayback:id('stop'),compose:id('draft'),
        status:id('status'),devices:id('devices'),identify:id('identify'),settings:id('settings'),preview:id('preview'),
        canSend:()=>true,pendingProposal:()=>window.proposal||'',submit:id=>{window.submissions.push(id)},
        api:async(op,args)=>{
          if(args.partial)return {text:'Apply'};
          if(window.holdTranscript)await new Promise(resolve=>window.releaseTranscript=resolve);
          return {text:'Apply changes.',review:window.uncertain}
        },route:()=>({stt:'local',tts:'local'})});
      window.submissions=[]
    });
    const listening=()=>p.waitForFunction(()=>document.querySelector('#mic').getAttribute('aria-pressed')==='true');
    async function send(id){await p.evaluate(id=>{window.voice.beforeSend();window.voice.expect(id)},id)}
    const result=(id,status,answer,view={})=>p.evaluate(t=>{window.proposal=t.status==='pending'?t.id:'';window.voice.result(t)},{id,status,answer,view});
    await p.locator('#mode').click();await listening();
    await send('T1');await result('T1','needs_input','Which disposition should I use?');
    await listening();assert.equal(await p.evaluate(()=>window.testTracks.length),2);
    await send('T2');await result('T2','pending','There are two updates.');
    await p.waitForFunction(()=>testSpoken.includes('Would you like me to apply these changes?'));
    await listening();assert.match(await p.locator('#status').textContent(),/Listening for your decision/);
    // Resume an existing proposal when live conversation starts midway through a manual review.
    await p.locator('#mode').click();await p.locator('#mode').click();await listening();
    assert.equal(await p.evaluate(()=>testSpoken.filter(t=>t.includes('apply these changes?')).length),2);
    await p.evaluate(()=>voice.pause());await result('T2','pending','There are two updates.');
    await p.evaluate(()=>voice.resume());await listening();
    await result('T2','needs_input','That comment changed. Which revision should I review?');
    await listening();
    assert.match(await p.evaluate(()=>testSpoken.join(' ')),/Which revision/);
    await p.evaluate(()=>{voice.pause();document.querySelector('#settings').open=true});
    assert.equal(await p.locator('#mode').getAttribute('aria-pressed'),'true');
    assert.ok(await p.evaluate(()=>testTracks.every(t=>t.readyState==='ended')));
    await p.evaluate(()=>voice.resume());await listening();
    await send('T3');await result('T3','applied','Goodbye.',{conversation:'end_voice'});
    await p.waitForFunction(()=>testSpoken.includes('Goodbye.'));
    assert.equal(await p.locator('#mode').getAttribute('aria-pressed'),'false');
    assert.ok(await p.evaluate(()=>testTracks.every(t=>t.readyState==='ended')));
    await p.evaluate(()=>{window.testSound=true;window.uncertain=true});
    await result('T4','pending','Two changes.');
    await p.locator('#mic').click();await p.waitForFunction(()=>voice.decisionDraft()?.final===false);
    await p.locator('#mic').click();await p.waitForFunction(()=>voice.decisionDraft()?.final===true);
    assert.deepEqual(await p.evaluate(()=>voice.decisionDraft()),{id:'T4',final:true,uncertain:true});
    assert.equal(await p.locator('#draft').inputValue(),'Apply changes.');
    await p.locator('#draft').fill('');assert.equal(await p.evaluate(()=>voice.decisionDraft()),null);
    // A final transcript arriving after another proposal opens cannot authorize that proposal.
    await p.evaluate(()=>{window.uncertain=false;window.holdTranscript=true});
    await p.locator('#mic').click();await p.waitForFunction(()=>voice.decisionDraft()?.final===false);
    await p.locator('#mic').click();await p.waitForFunction(()=>typeof releaseTranscript==='function');
    await result('T5','pending','A different proposal.');
    await p.evaluate(()=>{releaseTranscript();window.holdTranscript=false});
    await p.getByText('The proposal changed during recording.',{exact:false}).waitFor();
    assert.equal(await p.locator('#draft').inputValue(),'');
    // An uncertain "apply" in a live conversation asks again and never reaches submit().
    await p.evaluate(()=>window.uncertain=true);await p.locator('#mode').click();await listening();
    await p.waitForFunction(()=>voice.decisionDraft()?.final===false);await p.locator('#mic').click();
    await p.waitForFunction(()=>testSpoken.some(text=>text.includes('did not catch your decision')));
    await listening();await p.locator('#mode').click();assert.deepEqual(await p.evaluate(()=>submissions),[]);
    // Passing the former 45-second deadline must not cut a turn short. At five minutes hold a draft.
    await p.evaluate(()=>{voice.reset();proposal='';window.uncertain=false;document.querySelector('#draft').value=''});
    await p.clock.install();await p.locator('#mode').click();await listening();
    await p.waitForFunction(()=>voice.decisionDraft()?.final===false);
    await p.clock.fastForward(46000);
    assert.equal(await p.evaluate(()=>testTracks.at(-1).readyState),'live');
    assert.deepEqual(await p.evaluate(()=>submissions),[]);
    await p.clock.fastForward(249000);
    assert.equal(await p.evaluate(()=>testTracks.at(-1).readyState),'live');
    await p.clock.fastForward(6000);
    await p.waitForFunction(()=>voice.decisionDraft()?.final===true);
    assert.equal(await p.locator('#draft').inputValue(),'Apply changes.');
    assert.ok(await p.evaluate(()=>testTracks.every(t=>t.readyState==='ended')));
    assert.deepEqual(await p.evaluate(()=>submissions),[]);
    // A silent live turn must release its one input without rerouting or replacing a typed draft.
    const beforeSilent=await p.evaluate(()=>{
      voice.reset();window.testSound=false;
      const draft=document.getElementById('draft');draft.value='Existing typed draft';
      window.draftWrites=0;draft.addEventListener('input',()=>window.draftWrites++);
      return testTracks.length;
    });
    await p.locator('#mode').click();await listening();await p.clock.fastForward(300000);
    await p.getByText('No speech detected.',{exact:false}).waitFor();await p.clock.fastForward(1000);
    assert.equal(await p.evaluate(()=>testTracks.length),beforeSilent+1);
    assert.ok(await p.evaluate(()=>testTracks.every(t=>t.readyState==='ended')));
    assert.equal(await p.locator('#draft').inputValue(),'Existing typed draft');
    assert.equal(await p.evaluate(()=>draftWrites),0);assert.deepEqual(await p.evaluate(()=>submissions),[]);
    console.log('Spoken approval questions, pending-chat reentry, stale and uncertain transcripts, mic-only drafts, advanced pause/resume, echo protection and spoken stop passed.')
  }finally{await browser.close();server.close()}
})().catch(e=>{console.error(e);process.exitCode=1})


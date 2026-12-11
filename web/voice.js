// Turn-based speech keeps assistant audio out of the microphone stream.
const rateOut = 16000;
const limitSeconds = 5 * 60;
const previewWindowSeconds = 14;
const previewPaddingSeconds = .35;
const defaultPauseMs = 4000;
const showPauseAfterMs = 450;

// Store quarter-second PCM blocks so a long recording does not retain every worklet message.
class Recording {
  constructor(rate) {
    this.rate=rate;this.blockSize=Math.ceil(rate/4);this.frames=0;this.blocks=[];
  }
  append(input) {
    const count=Math.min(input.length,this.rate*limitSeconds-this.frames);
    let consumed=0;
    while(consumed<count){
      const offset=this.frames%this.blockSize;
      if(!offset)this.blocks.push(new Int16Array(this.blockSize));
      const block=this.blocks[this.blocks.length-1],length=Math.min(count-consumed,this.blockSize-offset);
      for(let i=0;i<length;i++)block[offset+i]=Math.round(Math.max(-1,Math.min(1,input[consumed+i]))*32767);
      this.frames+=length;consumed+=length;
    }
    return count
  }
  *range(start,end) {
    while(start<end){
      const offset=start%this.blockSize,length=Math.min(end-start,this.blockSize-offset);
      yield this.blocks[Math.floor(start/this.blockSize)].subarray(offset,offset+length);
      start+=length;
    }
  }
}

async function writeResampledPcm(recording,start,end,view,count){
  // Bound the offline renderer's memory. Whole-second padding lets its resampling filter
  // span each join and keeps adjacent sections on the same output sample grid.
  const rate=recording.rate,sectionSeconds=20;
  for(let seconds=0;seconds*rateOut<count;seconds+=sectionSeconds){
    const first=start+Math.max(0,seconds-1)*rate;
    const last=Math.min(end,start+(seconds+sectionSeconds+1)*rate);
    const offline=new OfflineAudioContext(1,Math.floor((last-first)*rateOut/rate),rateOut);
    const input=offline.createBuffer(1,last-first,rate),channel=input.getChannelData(0);
    let pos=0;
    for(const block of recording.range(first,last))for(const sample of block)channel[pos++]=sample/32767;
    const source=offline.createBufferSource();source.buffer=input;source.connect(offline.destination);source.start();
    const mono=(await offline.startRendering()).getChannelData(0);
    const out=seconds*rateOut,n=Math.min(count-out,sectionSeconds*rateOut),skip=seconds?rateOut:0;
    for(let i=0;i<n;i++)view.setInt16(44+(out+i)*2,Math.max(-1,Math.min(1,mono[skip+i]))*32767,true)
  }
}

async function encodeWav(recording, start=0, end=recording.frames) {
  const rate=recording.rate,length=end-start,count=Math.floor(length*rateOut/rate);
  if (!count) throw Error('No audio was captured. Try the microphone again.');
  const buffer = new ArrayBuffer(44 + count * 2), view = new DataView(buffer);
  function label(offset, text) {
    for (let i = 0; i < text.length; i++) view.setUint8(offset + i, text.charCodeAt(i))
  }
  label(0,'RIFF'); view.setUint32(4,36+count*2,true); label(8,'WAVE'); label(12,'fmt ');
  view.setUint32(16,16,true); view.setUint16(20,1,true); view.setUint16(22,1,true);
  view.setUint32(24,rateOut,true); view.setUint32(28,rateOut*2,true);
  view.setUint16(32,2,true); view.setUint16(34,16,true); label(36,'data'); view.setUint32(40,count*2,true);
  if(rate===rateOut){
    let pos=44;
    for(const block of recording.range(start,end))for(const sample of block){view.setInt16(pos,sample,true);pos+=2}
  }else await writeResampledPcm(recording,start,end,view,count);
  const blob=new Blob([buffer],{type:'audio/wav'});
  const base64=await new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve(reader.result.slice(reader.result.indexOf(',')+1));
    reader.onerror=()=>reject(reader.error);
    reader.readAsDataURL(blob)
  });
  return {base64,blob}
}

function waveform(canvas) {
  const levels=new Float32Array(42), g=canvas.getContext('2d');
  return {
    reset(){levels.fill(0)},
    draw(rms){
      levels.copyWithin(0,1);
      levels[levels.length-1]=Math.min(1,Math.sqrt(Math.max(0,rms-.0015))*2.8);
      const width=canvas.clientWidth, height=canvas.clientHeight;
      if(!width || !height)return;
      const scale=window.devicePixelRatio||1;
      if(canvas.width!==Math.round(width*scale)||canvas.height!==Math.round(height*scale)){
        canvas.width=Math.round(width*scale);canvas.height=Math.round(height*scale)
      }
      g.setTransform(scale,0,0,scale,0,0);g.clearRect(0,0,width,height);
      g.fillStyle=getComputedStyle(canvas).color;
      const step=width/levels.length;
      for(let i=0;i<levels.length;i++){
        const h=1+levels[i]*(height-3);
        g.fillRect(i*step,(height-h)/2,Math.max(1,step*.56),h)
      }
    }
  }
}

async function localVoice(synth,preferred) {
  let voices=synth.getVoices();
  if(!voices.length){
    await new Promise(resolve=>{
      const done=()=>{clearTimeout(timer);synth.removeEventListener('voiceschanged',done);resolve()};
      const timer=setTimeout(done,1800);synth.addEventListener('voiceschanged',done)
    });
    voices=synth.getVoices()
  }
  const local=voices.filter(v=>v.localService);
  const language=(navigator.language||'en').toLowerCase().split('-')[0];
  return local.find(v=>preferred&&v.voiceURI===preferred)||local.find(v=>v.default&&v.lang.toLowerCase().startsWith(language))||
    local.find(v=>v.lang.toLowerCase().split('-')[0]===language)||local[0]
}

function speechChunks(text) {
  const plain=text.replace(/\[([^\]]+)\]\((?:https?:\/\/|\/)[^)]+\)/g,'$1').replace(/\*\*|\x60/g,'').trim();
  const chunks=[];
  let chunk='';
  for(const word of plain.split(/\s+/)){
    if(chunk && chunk.length+word.length>190){chunks.push(chunk);chunk=''}
    chunk+=(chunk?' ':'')+word;
    if(/[.!?]$/.test(word)){chunks.push(chunk);chunk=''}
  }
  if(chunk)chunks.push(chunk);
  return chunks
}

export function voiceControl({button,canvas,mode,sendAfter,stopPlayback,compose,status,api,submit,canSend,pendingProposal=()=>'',devices,identify,settings,preview,route,indicator=()=>{},getPauseMs=()=>defaultPauseMs}) {
  let epoch=0,capture=null,state='idle',live=false,paused=false,heldByUI=false,awaited='',approval='',deferred=null,writing=false;
  let pendingTurn=null,voiceDraft=null,finalizing=null,delivery='',displayPhase='';
  let previewUrl='',player=null,utterance=null,deviceId=localStorage.getItem('review.microphone')||'',deviceSeq=0;
  const synth=window.speechSynthesis,wave=waveform(canvas);
  const deviceStatus=document.createElement('small');deviceStatus.setAttribute('role','status');identify.after(deviceStatus);
  const say=text=>{if(status.textContent!==text)status.textContent=text};
  const pathFor=(selection,side)=>({provider:selection.provider,route:selection[side]||selection.route||'local',stamp:selection.stamp});
  function showPhase(phase,timing){
    displayPhase=phase;indicator({phase,live,...timing})
  }
  function transition(next,phase=next){
    state=next;
    const listening=state==='listening',speaking=state==='speaking';
    const label=listening?'Finish recording':speaking?'Interrupt and record':'Start microphone';
    button.setAttribute('aria-label',label);button.title=label;button.setAttribute('aria-pressed',String(listening));
    button.disabled=paused||['starting','waiting','sending','transcribing'].includes(state);
    mode.setAttribute('aria-pressed',String(live));mode.title=live?'End live conversation':'Start live conversation';
    canvas.hidden=!listening;stopPlayback.hidden=!speaking;if(sendAfter)sendAfter.disabled=live;
    showPhase(phase)
  }
  function updateComposer(text,draft=null){
    voiceDraft=draft&&{...draft,text};
    writing=true;
    try{compose.value=text;compose.dispatchEvent(new Event('input',{bubbles:true}))}finally{writing=false}
  }
  function clearPreview(){
    preview.pause();preview.removeAttribute('src');preview.load();preview.parentElement.hidden=true;
    if(previewUrl)URL.revokeObjectURL(previewUrl);previewUrl=''
  }
  async function listDevices(){
    if(!navigator.mediaDevices?.enumerateDevices)return;
    const n=++deviceSeq,all=await navigator.mediaDevices.enumerateDevices();if(n!==deviceSeq)return;
    const inputs=all.filter(d=>d.kind==='audioinput'&&d.deviceId&&d.deviceId!=='default');
    const def=all.find(d=>d.kind==='audioinput'&&d.deviceId==='default');
    devices.replaceChildren(new Option(def?.label||'System default',''));
    for(const [i,d] of inputs.entries())devices.add(new Option(d.label||'Microphone '+(i+1),d.deviceId));
    if(deviceId&&!inputs.some(d=>d.deviceId===deviceId))devices.add(new Option('Saved input · allow access to identify',deviceId));
    devices.value=deviceId
  }
  settings.ontoggle=()=>{if(settings.open)listDevices().catch(()=>say('Could not list microphones.'))};
  navigator.mediaDevices?.addEventListener('devicechange',()=>{if(settings.open)listDevices().catch(()=>{})});
  devices.onchange=()=>{stopIO();deviceId=devices.value;localStorage.setItem('review.microphone',deviceId);transition('idle')};
  identify.onclick=async()=>{
    const n=epoch;identify.disabled=true;let stream;
    try{
      stream=await navigator.mediaDevices.getUserMedia({audio:true});await listDevices();
      if(n===epoch)deviceStatus.textContent='Choose the microphone you want to record.'
    }catch{if(n===epoch)deviceStatus.textContent='Allow microphone access to identify your input devices.'}
    finally{stream?.getTracks().forEach(t=>t.stop());identify.disabled=false}
  };
  function release(r){
    if(!r)return;
    clearTimeout(r.timer);if(r.node){r.node.port.onmessage=null;r.node.port.close();r.node.disconnect()}
    r.source?.disconnect();r.stream?.getTracks().forEach(t=>{t.onended=null;t.stop()});
    if(r.audio&&r.audio.state!=='closed')r.audio.close().catch(()=>{})
  }
  function stopIO(){
    epoch++;release(capture);capture=null;finalizing=null;
    if(player){player.onended=null;player.onerror=null;player.pause();player.removeAttribute('src');player.load();player=null}
    if(utterance){utterance.onend=null;utterance.onerror=null;utterance=null;synth?.cancel()}
  }
  function discardPartial(){
    if(voiceDraft&&!voiceDraft.final&&compose.value===voiceDraft.text)updateComposer(voiceDraft.base);
  }
  function cancel(message=''){
    discardPartial();
    live=false;paused=false;heldByUI=false;awaited='';delivery='';approval='';deferred=null;stopIO();preview.pause();transition('idle');say(message)
  }
  function reset(){cancel();pendingTurn=null;voiceDraft=null;clearPreview();settings.open=false}
  function pause(ui=true){
    if(ui)heldByUI=true;
    if(!live){
      // Covering the window or opening a dialog must not throw a dictation away. Release the microphone and keep the words.
      if(state==='listening')void finish('hidden');
      else if(state!=='transcribing'&&state!=='sending')cancel();
      return
    }
    discardPartial();stopIO();
    paused=true;transition('paused');say('Live conversation paused.')
  }
  function resume(ui=true){
    if(ui)heldByUI=false;
    if(heldByUI||document.hidden||!paused)return;paused=false;
    transition(awaited?(delivery?'sending':'waiting'):'idle',awaited&&!delivery?'sent':undefined);
    if(deferred){
      const turn=deferred;deferred=null;
      if(turn.status!=='pending'||turn.id!==approval){result(turn);return}
    }
    if(live&&approval&&approval===pendingProposal()){askApproval();return}
    if(live&&!awaited&&!compose.value.trim()&&canSend())void listen();
    else if(live)say(awaited?(delivery?'Sending your message…':'Waiting for the assistant…'):'Live conversation is on.')
  }
  function review(message,phase='review'){
    stopIO();transition('idle',phase);say(message+(live?' Live conversation is on.':''))
  }
  compose.addEventListener('input',()=>{
    if(writing)return;
    voiceDraft=null;
    if(state==='transcribing'||state==='listening')review('Recording stopped so you can edit and send your message.')
  });
  preview.onplay=()=>{if(state!=='idle'&&!paused)pause()};
  function beginNext(){
    if(live&&!paused&&!document.hidden&&!awaited&&canSend()&&!compose.value.trim())void listen()
  }
  function askApproval(clarification=''){
    if(!live||paused||!approval||pendingProposal()!==approval)return;
    const count=pendingTurn?.summary?.length;
    const scope=count?(count===1?'One change is ready. ':count+' changes are ready. '):'';
    const question=pendingTurn?.approval_question||'Would you like me to apply these changes?';
    void speak(clarification||scope+question,beginNext)
  }
  function textWith(base,text){return base+(base&&!/\s$/.test(base)&&text?' ':'')+text}
  function trackPreviewSilence(r){
    const frame=r.recording.frames,padding=Math.ceil(r.rate*previewPaddingSeconds);
    if(!r.heard){r.windowStart=Math.max(0,frame-padding);return}
    if(r.quiet<1.5){r.currentGap=null;return}
    if(r.candidate)return;
    // Record silence boundaries even while a slow transcription request is in flight.
    // Retain padding on both sides so each preview includes the end and onset of speech.
    if(!r.currentGap){
      const speechEnd=frame-Math.round(r.quiet*r.rate);
      r.currentGap={speechEnd,start:speechEnd+padding,end:frame-padding};
      r.gaps.push(r.currentGap)
    }else r.currentGap.end=frame-padding
  }
  async function interim(r){
    if(r.silentPartial)return;
    trackPreviewSilence(r);
    if(r.previewBusy||!r.heard)return;
    let gap=r.gaps[0];
    while(gap&&r.windowStart>=gap.speechEnd){
      r.windowStart=Math.max(r.windowStart,gap.end);
      if(gap===r.currentGap)return;
      r.gaps.shift();gap=r.gaps[0]
    }
    if(r.seconds-r.lastPreview<(r.lastPreview ? 1.4 : .72))return;
    const start=r.windowStart,available=gap?.start??r.recording.frames;
    const end=Math.min(available,start+previewWindowSeconds*r.rate),base=r.stable;
    // Drain complete windows and phrase endings even when speech stopped during a slow request.
    const complete=end===gap?.start||end-start===previewWindowSeconds*r.rate;
    if(!complete&&r.voiced-r.lastPreviewVoice<(r.lastPreview ? .7 : .36))return;
    const seal=complete||((end-start)/r.rate>=4&&r.quiet>.13);
    const advance=()=>{r.windowStart=end;r.stable=r.latestPreview||base;r.latestPreview=''};
    r.previewBusy=true;r.lastPreview=r.seconds;r.lastPreviewVoice=r.voiced;
    try{
      const audio=await encodeWav(r.recording,start,end);if(capture!==r)return;
      const response=await api('voice_transcribe',{...r.path,partial:true,audio:audio.base64});
      const visible=capture===r&&state==='listening'||r.finishing&&epoch===r.epoch&&state==='transcribing';
      if(!visible)return;
      if(!response.text){if(seal)advance();return}
      const transcript=textWith(base,response.text.trim());
      r.latestPreview=transcript;
      updateComposer(textWith(r.base,transcript),{id:r.proposal,base:r.base,final:false});
      if(seal)advance()
    }catch(e){
      if(capture!==r)return;
      if(e.status===424){review(e.message,'error');return}
      // Short/silent windows can legitimately have no result. Final recognition remains available.
      if(e.status===422&&seal)advance();
      if(e.status!==422&&e.status!==429){r.silentPartial=true;say('Listening · live preview unavailable. Finishing will transcribe your recording.')}
    }finally{r.previewBusy=false}
  }
  async function finish(reason='tap'){
    const r=capture,n=epoch;if(!r||state!=='listening')return;
    capture=null;r.finishing=true;r.explicitSend=reason==='send';finalizing=r;release(r);
    const atLimit=reason==='limit';
    // A recording cut short by the window or the device is transcribed for review. It is never sent on its own.
    const cutShort={hidden:'Recording stopped when this window was covered.',lost:'The microphone was disconnected.'}[reason];
    if(!r.heard){
      finalizing=null;
      if(atLimit){review('5-minute recording limit reached. No speech detected. Use the mic to try again.');return}
      if(reason==='lost'){review('Microphone disconnected. Choose another input in Advanced.','error');return}
      transition('idle');say('No speech detected.');beginNext();return
    }
    transition('transcribing');say('Finishing transcript…');
    try{
      const audio=await encodeWav(r.recording);r.recording=null;if(n!==epoch)return;
      clearPreview();previewUrl=URL.createObjectURL(audio.blob);preview.src=previewUrl;
      preview.previousElementSibling.textContent='Last recording · '+r.inputName;preview.parentElement.hidden=false;
      const {text,review:uncertain}=await api('voice_transcribe',{...r.path,audio:audio.base64,partial:false});if(n!==epoch)return;
      finalizing=null;
      if(!text?.trim()){review('No speech was recognized. Try the microphone again.');return}
      if(pendingProposal()!==r.proposal){
        updateComposer(r.base);
        const notice='The proposal changed during recording.';
        if(live){
          approval=pendingProposal();
          if(approval)askApproval(notice+' Would you like me to apply the current proposal?');
          else void speak(notice+' I did not send that recording.',beginNext)
        }else review(notice+' Check the current proposal.');
        return
      }
      const finalText=textWith(r.base,text.trim());
      updateComposer(finalText,{id:r.proposal,base:r.base,final:true,uncertain:!!uncertain});
      if(atLimit){
        review('5-minute recording limit reached. Check the draft, then send it or use the mic to add more.');return
      }
      if(cutShort){review(cutShort+' Check the draft, then send it or use the mic to add more.');return}
      if(uncertain&&live&&r.proposal&&!r.base.trim()){
        updateComposer('');askApproval('I did not catch your decision. Please say apply changes or cancel changes.');return
      }
      if(uncertain){review('Check the transcript, then send it or record a correction.');return}
      if(live&&r.proposal&&!r.base.trim()&&/^(?:please )?(?:(?:stop|end) (?:the |this )?(?:live |voice )?conversation|stop listening|turn off (?:live conversation|voice mode))[.!?]?$/i.test(text.trim())){
        updateComposer('');cancel('Live conversation ended. Your changes are still proposed.');return
      }
      if((live||r.explicitSend||sendAfter?.checked)&&canSend()&&!(r.proposal&&r.base.trim())){
        transition('sending');say(r.proposal?'Submitting your decision…':'Sending your message…');
        const outcome=await submit(r.proposal);if(n!==epoch)return;
        if(outcome?.approval==='pending'&&pendingProposal()===r.proposal){
          transition('idle');
          const retry=outcome.reason==='unavailable'?'I could not verify your decision. '+(outcome.message||'')+' Please say apply changes or cancel changes to retry.':'Please say apply changes or cancel changes.';
          if(live&&!paused){
            if(compose.value===finalText)updateComposer('');
            askApproval(retry)
          }else say(retry)
        }else if(r.proposal&&state==='sending'&&!awaited){
          const confirmed=['applied','canceled'].includes(outcome?.approval);
          transition('idle',confirmed?'sent':'review');say(confirmed?'Decision saved.':outcome?.message||'Review the current proposal.');beginNext()
        }
      }else{transition('idle','review');compose.focus();say('Transcript ready. Edit or send your message.')}
    }catch(e){if(n===epoch)review(e.message+' You can retry the microphone or type a reply.','error')}
  }
  function finishForSend(){
    if(state==='listening'&&!capture.heard&&capture.base.trim()&&compose.value===capture.base){
      stopIO();transition('idle');return false
    }
    if(state==='listening'){void finish('send');return true}
    if(state==='transcribing'&&finalizing){finalizing.explicitSend=true;return true}
    return state==='sending'
  }
  function trackSpeech(r,rms,seconds){
    const continuing=r.heard&&r.quiet<.24;
    const threshold=continuing?Math.max(.004,r.noise*1.8):Math.max(.006,r.noise*2.8);
    if(rms>threshold){
      r.candidate+=seconds;
      if(continuing||r.candidate>=(r.heard ? .075 : .15)){
        r.heard=true;r.voiced+=r.candidate;r.candidate=0;r.quiet=0;
        return
      }
    }else{
      r.candidate=0;r.noise=r.noise*.96+Math.min(.018,rms)*.04
    }
    r.quiet+=seconds
  }
  function monitor(r){
    if(!r.heard)return;
    const elapsed=r.quiet*1000;
    if(live&&Number.isFinite(r.pauseMs)&&elapsed>=showPauseAfterMs){
      if(elapsed>=r.pauseMs&&!r.candidate){void finish('silence');return}
      // Only the countdown clock changes between frames. The spoken status stays stable.
      if(displayPhase!=='countdown')say(r.proposal?'Keep speaking to continue.':'Keep speaking to continue, or pause to send after transcription.');
      showPhase('countdown',{totalMs:r.pauseMs,remainingMs:Math.max(0,r.pauseMs-elapsed)})
    }else if(displayPhase!=='recording'){
      say(r.proposal?'Listening for your decision · apply changes or cancel changes':
        live&&r.pauseMs===Infinity?'Tap the microphone to finish.':r.inputName);
      showPhase('recording')
    }
  }
  async function listen(){
    if(paused||document.hidden)return;
    const n=++epoch;
    const delay=getPauseMs();
    const r={epoch:n,proposal:pendingProposal(),base:compose.value,stable:'',latestPreview:'',gaps:[],currentGap:null,windowStart:0,lastPreviewVoice:0,lastPreview:0,
      pauseMs:delay===Infinity||Number.isFinite(delay)&&delay>=showPauseAfterMs?delay:defaultPauseMs,
      seconds:0,voiced:0,quiet:0,candidate:0,heard:false,noise:.003,windowCount:0,energy:0};
    capture=r;wave.reset();transition('starting');say('Opening microphone…');
    try{
      if(!navigator.mediaDevices?.getUserMedia||!window.AudioWorkletNode)throw Error('Microphone capture is unavailable in this browser.');
      const selection=route();r.path=pathFor(selection,'stt');preview.pause();
      if(r.path.route==='local'&&selection.local_ready===false)throw Error(selection.local_note||'Speech recognition is not set up on this computer. Open Connections, then Voice, to install it or to choose another speech service.');
      r.audio=new AudioContext();r.rate=r.audio.sampleRate;r.recording=new Recording(r.rate);
      await Promise.all([r.audio.resume(),r.audio.audioWorklet.addModule('/recorder.js')]);if(n!==epoch)return;
      const input={channelCount:{ideal:1},echoCancellation:true,noiseSuppression:true};
      if(deviceId)input.deviceId={exact:deviceId};
      const stream=await navigator.mediaDevices.getUserMedia({audio:input});
      if(n!==epoch){stream.getTracks().forEach(t=>t.stop());return}
      r.stream=stream;r.inputName=stream.getAudioTracks()[0]?.label||'Microphone';listDevices().catch(()=>{});
      r.source=r.audio.createMediaStreamSource(stream);
      r.node=new AudioWorkletNode(r.audio,'review-recorder',{numberOfOutputs:0,channelCount:1,channelCountMode:'explicit',channelInterpretation:'speakers'});
      r.node.port.onmessage=({data})=>{
        if(capture!==r||state!=='listening')return;
        const frames=r.recording.append(data);
        for(let i=0;i<frames;i++)r.energy+=data[i]*data[i];
        const atLimit=r.recording.frames>=r.rate*limitSeconds;
        r.windowCount+=frames;if(r.windowCount<r.rate*.035&&!atLimit)return;
        const rms=Math.sqrt(r.energy/r.windowCount),seconds=r.windowCount/r.rate;
        r.windowCount=0;r.energy=0;r.seconds+=seconds;wave.draw(rms);
        trackSpeech(r,rms,seconds);
        if(atLimit){void finish('limit');return}
        monitor(r);
        if(capture===r)void interim(r)
      };
      r.source.connect(r.node);if(n!==epoch)return;
      for(const track of stream.getAudioTracks())track.onended=()=>{
        if(capture===r&&state==='listening')void finish('lost');
        else review('Microphone disconnected. Choose another input in Advanced.','error')
      };
      transition('listening');wave.draw(0);say(r.proposal?'Listening for your decision · apply changes or cancel changes':r.inputName);
      r.timer=setTimeout(()=>{if(capture===r)void finish('limit')},limitSeconds*1000)
    }catch(e){
      if(n===epoch)review(e.name==='NotAllowedError'?'Allow microphone access to record.':e.name==='OverconstrainedError'?'The microphone is unavailable. Choose another input in Advanced.':
        e.name==='NotFoundError'?'No microphone was found. Connect one and try again.':
        e instanceof DOMException?'Could not open the microphone. Check the selected input and browser permissions.':e.message,'error')
    }
  }
  async function speak(text,after){
    stopIO();const n=epoch;transition('speaking');say('Preparing speech…');
    function done(){if(n!==epoch)return;utterance=null;player=null;transition('idle');say('');after?.()}
    function fail(err){
      if(n!==epoch)return;stopIO();transition('idle');say(err.message||'Playback failed. The reply is available in the chat.');after?.()
    }
    try{
      const selection=route(),path=pathFor(selection,'tts'),parts=speechChunks(text);
      if(path.route!=='local'){
        const groups=[];
        for(const sentence of parts){
          for(let i=0;i<sentence.length;i+=850){
            const part=sentence.slice(i,i+850),j=groups.length-1;
            if(j>=0&&groups[j].length+part.length+1<=850)groups[j]+=' '+part;else groups.push(part)
          }
        }
        let i=0;
        async function next(){
          if(n!==epoch)return;if(i===groups.length){done();return}
          try{
            const result=await api('voice_speak',{...path,text:groups[i++]});if(n!==epoch)return;
            player=new Audio('data:'+(result.mime||'audio/wav')+';base64,'+result.audio);
            player.onended=next;player.onerror=()=>fail(Error('Could not play the generated speech.'));await player.play();
            if(n===epoch)say('Speaking…')
          }catch(err){fail(err)}
        }
        await next();return
      }
      if(!synth||!window.SpeechSynthesisUtterance)throw Error('Speech playback is unavailable in this browser.');
      const voice=await localVoice(synth,selection.system_voice);if(n!==epoch)return;
      if(!voice)throw Error('Choose a speech endpoint in Advanced or install a device voice.');
      let i=0;
      function next(){
        if(n!==epoch)return;if(i===parts.length){done();return}
        utterance=new SpeechSynthesisUtterance(parts[i++]);utterance.voice=voice;utterance.lang=voice.lang;
        utterance.onstart=()=>{if(n===epoch)say('Speaking…')};
        utterance.onend=next;utterance.onerror=()=>fail(Error('Playback stopped. The reply is available in chat.'));synth.speak(utterance)
      }
      next()
    }catch(err){fail(err)}
  }
  function result(turn){
    pendingTurn=turn?.status==='pending'?turn:null;
    if(!live||!turn||turn.status==='running')return;
    const offered=!!pendingTurn&&turn.id===pendingProposal();
    if(turn.id!==awaited&&turn.id!==approval&&!offered)return;
    if(turn.id===delivery)delivery='';
    if(paused){deferred=turn;return}
    if(offered){
      if(turn.id===approval)return;
      discardPartial();approval=turn.id;awaited='';askApproval();return
    }
    if(turn.id===approval){
      if(turn.status==='pending')return;
      if(voiceDraft?.id===approval&&compose.value===voiceDraft.text)updateComposer(voiceDraft.base);
      approval='';awaited='';
      const receipt=turn.status==='applied'?'Changes applied.':turn.status==='canceled'?'Changes canceled.':turn.answer;
      if(receipt){void speak(receipt,beginNext);return}
      stopIO();transition('idle');beginNext();return
    }
    awaited='';
    if(turn.view?.conversation==='end_voice'){cancel();if(turn.answer)void speak(turn.answer);return}
    const reply=turn.answer||(turn.status==='canceled'?'That turn was canceled. What would you like to do next?':'What would you like to try next?');
    void speak(reply,beginNext)
  }
  button.onclick=()=>{
    if(state==='listening'){void finish();return}
    if(state==='speaking'){stopIO();transition('idle')}
    if(state==='idle')void listen()
  };
  mode.onclick=()=>{
    if(live){cancel('Live conversation ended.');return}
    if(!canSend()){say('Select a model and finish the current turn to start a live conversation.');return}
    stopIO();live=true;paused=false;transition('idle');approval=pendingProposal();
    if(approval)askApproval();else void listen()
  };
  stopPlayback.onclick=()=>{stopIO();transition('idle');say('Playback stopped.');beginNext()};
  window.addEventListener('pagehide',()=>cancel());
  document.addEventListener('visibilitychange',()=>{if(document.hidden)pause(false);else resume(false)});
  transition('idle');
  return {
    cancel,reset,pause,resume,result,finishForSend,
    read(text){stopIO();if(text)void speak(text,beginNext)},
    decisionDraft(){
      if(voiceDraft?.text!==compose.value){voiceDraft=null;return null}
      const {id,final,uncertain=false}=voiceDraft;return {id,final,uncertain}
    },
    beforeSend(){stopIO();voiceDraft=null;transition('idle')},
    expect(turn,spoken=false){
      if(!live&&!spoken)return;
      if(live)awaited=turn;
      delivery=turn;
      transition('sending');say('Sending your message…')
    },
    sent(turn){
      if(!turn||delivery!==turn)return;
      delivery='';
      if(state!=='sending')return;
      transition(live?'waiting':'idle','sent');say(live?'Waiting for the assistant…':'Your message is in the chat.')
    },
    onSendError(message){
      if(!delivery&&!live)return;
      delivery='';awaited='';review(message+' You can edit and resend your message.','error')
    }
  }
}


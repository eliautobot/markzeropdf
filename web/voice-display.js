const phases={
  starting:'Opening microphone',listening:'Listening for speech',recording:'Recording',countdown:'Recording ends in',
  transcribing:'Recording ended',sending:'Sending message',sent:'Message sent',waiting:'Waiting for reply',
  speaking:'Assistant audio',paused:'Live conversation paused',review:'Review transcript',error:'Voice update'
};

export function voiceDisplay(){
  const activity=document.getElementById('voice-activity'),label=document.getElementById('voice-stage-label');
  const time=document.getElementById('voice-remaining'),track=document.getElementById('voice-countdown-track');
  const fill=document.getElementById('voice-countdown-fill'),announcement=document.getElementById('voice-announcement');
  const modeLabel=document.getElementById('voice-mode-label');
  const delay=document.getElementById('voice-pause-delay'),help=document.getElementById('voice-pause-help');
  const preference='review.voice.pause',defaultDelay='4000';
  const options=new Set(Array.from(delay.options,option=>option.value));
  function setDelay(value){
    delay.value=options.has(value)?value:defaultDelay;
    help.textContent=delay.value==='manual'?'Tap the microphone to finish. At five minutes, the recording ends and the transcript stays here as a draft.':
      'Speak during the countdown to continue the same recording, up to five minutes.'
  }
  setDelay(localStorage.getItem(preference));
  delay.addEventListener('change',()=>{setDelay(delay.value);localStorage.setItem(preference,delay.value)});
  window.addEventListener('storage',event=>{
    if(event.storageArea===localStorage&&(event.key===preference||event.key===null))setDelay(event.newValue)
  });
  return {
    getPauseMs:()=>delay.value==='manual'?Infinity:Number(delay.value),
    indicator({phase,remainingMs=0,totalMs=0,live=false}){
      const counting=phase==='countdown';
      const modeText=live?'Live is on':'Live conversation';
      if(modeLabel.textContent!==modeText)modeLabel.textContent=modeText;
      if(activity.dataset.phase!==phase){
        activity.dataset.phase=phase;activity.hidden=!phases[phase];label.textContent=phases[phase]||'';
        track.hidden=time.hidden=!counting;
        // The live region announces transitions only. A screen reader can still visit the visible timer.
        announcement.textContent=counting?'Pause detected. Recording will finish in '+Math.ceil(remainingMs/1000)+' seconds. Continue speaking to keep recording.':
          phase==='recording'?'Recording.':'';
      }
      if(counting){
        const remaining=Math.max(0,remainingMs);
        const seconds=(Math.ceil(remaining/100)/10).toFixed(1)+' s';
        if(time.textContent!==seconds)time.textContent=seconds;
        fill.style.transform='scaleX('+Math.min(1,totalMs>0?remaining/totalMs:0)+')';
      }
    }
  }
}

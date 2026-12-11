const services=[['default','Automatic'],['local','On this device'],['openai','OpenAI API'],['elevenlabs','ElevenLabs'],['compatible','OpenAI-compatible endpoint']];
// Services reached over the network. Only a compatible endpoint has an address to type; the others have a fixed one.
const remoteKinds=['openai','elevenlabs','compatible'];
const notes={
  stt:{openai:'Audio is transcribed through your OpenAI API account. API billing applies.',
    elevenlabs:'Microphone audio is transcribed by ElevenLabs and billed to your ElevenLabs account.',
    compatible:'Microphone audio is sent to /audio/transcriptions on this endpoint.'},
  tts:{openai:'AI-generated speech. Realtime models use OpenAI Realtime with the selected voice. Other speech models use /audio/speech. OpenAI API billing applies.',
    elevenlabs:'AI-generated speech by ElevenLabs. Reply text is sent to ElevenLabs and billed to your ElevenLabs account.',
    compatible:'AI-generated speech. The selected endpoint receives reply text at /audio/speech.'}};

export function voiceSettings(host,api,onChange){
  let revision=0,selected=null;
  host.innerHTML='<form class="audio-profile"><h3>Speech services</h3><p data-default></p><div class="speech-install" data-install hidden><button type="button">Install speech recognition on this computer</button><small role="status"></small></div><div data-sides></div><label class="field" data-system>Device playback voice<select name="system_voice"></select></label><div class="actions"><button type="submit">Save speech settings</button></div><small role="status" data-message></small></form>';
  const loading=document.createElement('small');loading.setAttribute('role','status');host.append(loading);
  const form=host.querySelector('form'),system=form.elements.system_voice,message=form.querySelector('[data-message]');
  function systemVoices(uri){
    const available=(window.speechSynthesis?.getVoices()||[]).filter(v=>v.localService);
    system.replaceChildren(new Option('System default',''),...available.map(v=>new Option(v.name+' · '+v.lang,v.voiceURI)));
    if(uri&&!available.some(v=>v.voiceURI===uri))system.add(new Option('Saved device voice',uri));
    system.value=uri||''
  }
  window.speechSynthesis?.addEventListener('voiceschanged',()=>systemVoices(system.value));
  // Speech recognition on this computer is a separate download, started here and followed until it ends.
  const installer=form.querySelector('[data-install]'),installNote=installer.querySelector('small'),installButton=installer.querySelector('button');
  let installing=false;
  function readiness(){
    // The Android app cannot recognise speech on the device: the service says so, and only the services are offered.
    const unsupported=selected.local_supported===false;
    const missing=!unsupported&&selected.selection.stt==='local'&&selected.selection.local_ready===false;
    form.querySelector('[data-default]').textContent=unsupported?(selected.has_openai_key?'Automatic uses OpenAI audio, through the audio key saved with your ChatGPT sign-in. ':'')+(selected.local_note||''):
      (selected.has_openai_key?'Automatic uses OpenAI audio, through the audio key saved with your ChatGPT sign-in.':'Automatic uses this computer: Whisper for listening and a device voice for reading aloud.')+
      (missing?' Speech recognition is not installed on this computer yet. Install it with the button below, or choose another speech-to-text service.':'');
    installer.hidden=!missing;
    if(!installing)installNote.textContent=missing?'A one-time download of about 250 MB from GitHub and Hugging Face. Your speech then stays on this computer.':''
  }
  // Follows an installation to its end, whether this click started it or it was already running when the form opened.
  async function follow(job){
    installing=true;installButton.disabled=true;
    try{
      while(job.state==='running'&&host.isConnected){
        installNote.textContent=job.message;
        await new Promise(resolve=>setTimeout(resolve,1500));
        job=await api('voice_install_status')
      }
      installing=false;
      if(!host.isConnected||!selected)return;
      if(job.state!=='done'){installNote.textContent=job.message;return}
      const fresh=await api('voice_settings',{provider:selected.selection.provider});
      // Only the readiness changed, so what the reviewer has typed in the form stays. Settings saved elsewhere meanwhile redraw it.
      if(fresh.selection.stamp===selected.selection.stamp){selected.selection=fresh.selection;readiness()}else draw(fresh);
      onChange?.(fresh.selection);message.textContent=job.message
    }catch(err){installNote.textContent=err.message}
    finally{installing=false;installButton.disabled=false}
  }
  installButton.onclick=async()=>{
    installButton.disabled=true;let job;
    try{job=await api('voice_install')}catch(err){installNote.textContent=err.message;installButton.disabled=false;return}
    await follow(job)
  };
  function draw(data){
    selected=data;readiness();
    const container=form.querySelector('[data-sides]');container.replaceChildren();
    for(const side of ['stt','tts']){
      const box=document.createElement('fieldset'),label=side==='stt'?'Speech to text':'Text to speech';
      box.dataset.side=side;box.innerHTML='<legend></legend><label class="field">Service<select name="kind"></select></label><div data-remote><p class="field-note" data-service-note></p><label class="field" data-url>API base URL<input name="url" type="url" placeholder="https://host.example/v1"></label><label class="field">Model ID<input name="model" maxlength="200"></label>'+(side==='tts'?'<label class="field">Voice ID<input name="voice" maxlength="200"></label><div class="voice-catalog" data-catalog hidden><button type="button" data-voices>Show my voices</button><select name="voicePick" aria-label="My ElevenLabs voices" hidden></select><small role="status" data-catalog-note></small></div>':'')+'<label class="field">API key<input name="key" type="password" autocomplete="new-password"></label><small data-key-note></small><label data-clear-key hidden><input name="clearKey" type="checkbox"> Remove saved key</label></div>';
      box.querySelector('legend').textContent=label;container.append(box);
      const el=name=>box.querySelector('[name="'+name+'"]'),saved=data.config[side],kind=el('kind');
      kind.replaceChildren(...services.filter(([v])=>!(side==='stt'&&v==='local'&&data.local_supported===false&&saved.kind!=='local')).map(([v,t])=>new Option(t,v)));kind.value=saved.kind;
      function change(){
        const same=kind.value===saved.kind,remote=remoteKinds.includes(kind.value),isOpenAI=kind.value==='openai',isEleven=kind.value==='elevenlabs',typed=kind.value==='compatible';
        // The service's usual model and voice come from the server, so this form and the server never disagree.
        const usual=data.defaults?.[kind.value]||{};
        const fields=box.querySelector('[data-remote]');fields.hidden=!remote;
        box.querySelector('[data-service-note]').textContent=notes[side][kind.value]||'';
        box.querySelector('[data-url]').hidden=!typed;el('url').required=typed;
        el('model').required=remote;el('url').value=(same&&typed?saved.url:'')||'';
        el('model').value=(same?saved.model:'')||usual[side]||'';el('key').value='';
        if(side==='tts'){
          el('voice').value=(same?saved.voice:'')||usual.voice||'';el('voice').required=remote;
          box.querySelector('[data-catalog]').hidden=!isEleven;el('voicePick').hidden=true;box.querySelector('[data-catalog-note]').textContent=''
        }
        const retained=same&&saved.has_key;
        box.querySelector('[data-clear-key]').hidden=!retained;el('clearKey').checked=false;
        box.querySelector('[data-key-note]').textContent=retained?'A key is saved. Leave blank to keep it for this address.':isOpenAI&&data.has_openai_key?'Leave blank to use this account’s OpenAI audio key.':isOpenAI?'Uses separate OpenAI API billing.':isEleven?'Required. Create a key in your ElevenLabs account under API keys. The same key serves both speech to text and text to speech.':'Optional for a local service. Audio or reply text is sent to this address.';
        if(side==='tts')form.querySelector('[data-system]').hidden=kind.value!=='local'&&(kind.value!=='default'||data.has_openai_key);
      }
      kind.onchange=change;change();
      if(side==='tts'){
        // ElevenLabs names voices by an ID nobody can guess, so the reviewer picks from their own account's list.
        const pick=el('voicePick'),note=box.querySelector('[data-catalog-note]'),show=box.querySelector('[data-voices]');
        pick.onchange=()=>{if(pick.value)el('voice').value=pick.value};
        show.onclick=async()=>{
          show.disabled=true;note.textContent='Loading your voices…';
          try{
            const typedKey=el('key').value.trim(),{voices}=await api('voice_voices',typedKey?{key:typedKey}:{});
            pick.replaceChildren(new Option('Choose a voice',''),...voices.map(voice=>new Option(voice.label,voice.id)));
            if(voices.some(voice=>voice.id===el('voice').value))pick.value=el('voice').value;
            pick.hidden=false;note.textContent=voices.length?'':'This ElevenLabs account has no voices yet.'
          }catch(err){note.textContent=err.message}
          finally{show.disabled=false}
        }
      }
    }
    systemVoices(data.selection.system_voice)
  }
  form.onsubmit=async e=>{
    e.preventDefault();if(!selected)return;
    const button=form.querySelector('[type=submit]'),n=revision;
    const args={provider:selected.selection.provider,stamp:selected.selection.stamp,system_voice:system.value};
    for(const box of form.querySelectorAll('[data-side]')){
      const read=name=>box.querySelector('[name="'+name+'"]')?.value.trim()||'';
      const item={kind:read('kind')};
      if(remoteKinds.includes(item.kind)){
        Object.assign(item,{model:read('model'),url:read('url'),voice:read('voice')});if(box.querySelector('[name=clearKey]').checked)item.key='';else if(read('key'))item.key=read('key')
      }
      args[box.dataset.side]=item
    }
    button.disabled=true;message.textContent='Saving speech settings…';
    try{
      const data=await api('voice_settings_save',args);
      if(n!==revision)return;draw(data);onChange?.(data.selection);message.textContent='Speech settings saved.'
    }catch(err){if(n===revision)message.textContent=err.message}
    finally{button.disabled=false}
  };
  return {async load(provider){
    const n=++revision;selected=null;form.hidden=true;loading.textContent='Loading speech settings…';
    form.querySelectorAll('input[type=password]').forEach(input=>{input.value=''});
    try{
      const data=await api('voice_settings',{provider});
      if(n===revision){
        draw(data);message.textContent='';form.hidden=false;loading.textContent='';
        // An installation started earlier, perhaps before this dialog was closed and reopened, is picked up again.
        if(!installer.hidden&&!installing)api('voice_install_status').then(job=>{if(job.state==='running'&&n===revision&&!installing)follow(job)}).catch(()=>{})
      }
      return data.selection
    }catch(err){if(n===revision)loading.textContent='Speech settings could not load. Close this and open it again to retry.';throw err}
  }}
}


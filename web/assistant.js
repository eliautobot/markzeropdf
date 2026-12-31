import {voiceControl} from './voice.js';
import {voiceDisplay} from './voice-display.js';
import {voiceSettings} from './voice-settings.js';
import {fileBase64} from './portfolio.js';
import {assistantLayout} from './assistant-layout.js';
import {conversationView} from './assistant-turns.js';

import {sharingPanel,showProof} from './assistant-sharing.js';
import {icon} from './icons.js';
const $=id=>document.getElementById(id);

// Only complete replies to the displayed yes/no question can settle its transaction.
function proposalDecision(message){
  if(message.includes('?'))return '';
  const normalized=message.toLowerCase().replace(/['’]/g,'').replace(/[.,!]/g,' ').replace(/\s+/g,' ').trim();
  if(/^(?:yes )?please do$/.test(normalized))return 'apply';
  const reply=normalized.replace(/^please /,'').replace(/ (please|thanks|thank you)$/,'');
  const yes=/^(yes|yep|yeah|sure|okay|ok|absolutely|go ahead|do it|lets do it|i approve|i confirm)$/;
  const no=/^(no|nope)$/;
  if(yes.test(reply))return 'apply';
  if(no.test(reply))return 'cancel';
  const object='(?:it|this|that|them|all|all of them|(?:all )?(?:of )?(?:(?:these|those|the|this|that) )?(?:proposed )?(?:changes?|edits?|updates?)|(?:the |this |that )?(?:batch|proposal))';
  const approve=new RegExp('^(?:(?:yes|yeah|sure|ok|okay) )?(?:please )?(?:go ahead|do it|(?:go ahead and )?(?:apply|approve|confirm)(?: '+object+')?)$');
  const cancel=new RegExp('^(?:no )?(?:please )?(?:cancel|discard|reject|dont apply|do not apply)(?: '+object+')?$');
  if(approve.test(reply))return 'apply';
  return cancel.test(reply)?'cancel':''
}

export function assistantUI({api,esc,context,changed,navigate,connect,modal,docName}){
  const panel=$('assistant-panel'),layout=assistantLayout(panel),input=$('agent-message');
  const lastSpoken=new Map();
  const conversation=conversationView($('conversation'),esc,turn=>lastSpoken.get(session)?.id===turn.id&&lastSpoken.get(session).sent,docName);
  const drafts=new Map(),outbox=new Map(),processed=new Set(),promptDrafts=new Map();
  const approvalSelect=$('agent-approval'),draftTargets=new Map(),settling=new Set(),modeSaves=new Set();
  let approvalMode='manual',loadedPolicySession='';
  const modeVersions=new Map();
  let provider='',connectionName='',audioSelection=null,models=[],catalogVersion=0;
  let session='',sessionVersion=0,sessionRows=[],listVersion=0,turns=[],timer=0,watchVersion=0;
  let open=false,advanced=false,switching=false,fixed=null,modalPaused=false,changingConnection=false;
  let promptVersion=0,savedPrompt=null;
  const status=t=>{$('agent-status').textContent=t};
  const selection=()=>fixed||context();
  let destination='';
  const sharing=sharingPanel({api,esc,modal,selection,session:()=>session,provider:()=>({id:provider,label:connectionName,model:$('agent-model').value,address:destination})});
  function labelContext(){sharing.refresh()}
  function last(){return turns.at(-1)}
  function pendingProposal(){return last()?.status==='pending'?last().id:''}
  function canSend(){return !!(open&&!advanced&&!switching&&session&&loadedPolicySession===session&&!settling.has(session)&&!modeSaves.has(session)&&last()?.status!=='running'&&outbox.get(session)?.status!=='queued'&&(models.length||pendingProposal()))}
  function controls(){
    $('agent-send').disabled=!canSend()||!input.value.trim();
    approvalSelect.disabled=!session||loadedPolicySession!==session||switching||modeSaves.has(session);
    input.placeholder=pendingProposal()?'Reply “apply changes” or “cancel changes”…':'Ask about this review…';
    $('new-chat').disabled=switching;$('sessions').inert=switching;input.disabled=switching;
    $('agent-model').disabled=!models.length||switching;
    $('agent-effort').disabled=!models.length||switching
  }
  function setValue(text){
    input.value=text||'';layout.resizeComposer();controls()
  }
  function setEfforts(){
    const m=models.find(m=>m.id===$('agent-model').value);
    const levels=m?.efforts?.length?m.efforts:(provider==='chatgpt'||provider==='claude'?['low','medium','high']:['none','low','medium','high']);
    const prior=localStorage.getItem('review.effort.'+provider+'.'+(m?.id||''));
    $('agent-effort').replaceChildren(new Option('Default effort','default'),...levels.map(v=>new Option(v[0].toUpperCase()+v.slice(1)+' effort',v)));
    if(levels.includes(prior))$('agent-effort').value=prior;controls()
  }
  function chooseAudio(value){
    if(!value||value.provider!==provider)return;
    audioSelection=value;
    const name={local:'Device',openai:'OpenAI',elevenlabs:'ElevenLabs',compatible:'Custom endpoint'};
    $('voice-engine').textContent='Transcription · '+(name[value.stt]||value.stt)+'   Playback · '+(name[value.tts]||value.tts)
  }
  const audioSettings=voiceSettings($('voice-connections'),api,chooseAudio);
  async function loadModels(){
    const epoch=++catalogVersion;
    provider='';models=[];audioSelection=null;
    $('agent-model').replaceChildren(new Option('Loading…',''));setEfforts();
    const state=await api('inference_status');if(epoch!==catalogVersion||!open)return;
    const active=state.connections.find(c=>c.id===state.active);
    if(!active){status('Choose a connection to start a chat.');return}
    provider=active.id;connectionName=active.label;destination=active.url||(active.kind==='claude'?'Anthropic':'ChatGPT');labelContext();
    $('agent-connect').textContent=active.label+' ▾';$('settings-connection').textContent=active.label;
    const audioLoad=audioSettings.load(active.id).then(value=>{if(epoch===catalogVersion)chooseAudio(value)}).catch(e=>{
      if(epoch===catalogVersion)$('voice-engine').textContent=e.message
    });
    try{
      const result=active.ready?await api('inference_models',{provider}):[];
      if(epoch!==catalogVersion||!open)return;
      models=result;
      $('agent-model').replaceChildren(...(models.length?models.map(m=>new Option(m.label,m.id)):[new Option(active.ready?'No models found':'Choose a connection','')]));
      const previous=localStorage.getItem('review.model.'+provider);
      if(models.some(m=>m.id===previous))$('agent-model').value=previous;
      setEfforts();
      status(active.ready?(models.length?'':'Load a model or enter a preferred model ID in Connections.'):'Choose a connection to start using the assistant.')
    }catch(e){if(epoch===catalogVersion){$('agent-model').replaceChildren(new Option('Unavailable',''));status(e.message)}}
    await audioLoad;
    if(open&&epoch===catalogVersion&&advanced)await loadPrompt()
  }
  function railList(){
    const list=document.createDocumentFragment();
    for(const row of sessionRows){
      const b=document.createElement('button');b.type='button';b.dataset.sessionId=row.id;b.textContent=row.title;b.title=row.title;
      if(row.id===session)b.setAttribute('aria-current','true');
      const line=document.createElement('div');line.className='chat-line';
      const remove=document.createElement('button');remove.type='button';remove.setAttribute('aria-label','Delete conversation: '+row.title);remove.innerHTML=icon('trash',16);
      remove.onclick=()=>act(async()=>{
        if(!confirm('Delete this local conversation and all of its attachments? Applied edits stay in the review. This does not remove any provider history.'))return;
        await api('assistant_delete',{session:row.id,confirm:true});
        drafts.delete(row.id);outbox.delete(row.id);draftTargets.delete(row.id);
        if(row.id===session){session='';turns=[];conversation.clear();await choose(false)}else await refreshSessions();
      });
      line.append(b,remove);list.append(line)
    }
    $('sessions').replaceChildren(list)
  }
  async function refreshSessions(){
    const n=++listVersion,rows=await api('assistant_list');if(n!==listVersion)return;
    sessionRows=rows;railList()
  }
  async function loadSession(id,makeNew=false){
    if(open&&!advanced)voice.reset();
    if(session)drafts.set(session,input.value);
    switching=true;
    const epoch=++sessionVersion;++watchVersion;clearTimeout(timer);controls();
    try{
      const rows=await api('assistant_list');if(epoch!==sessionVersion||!open)return;
      const known=rows.some(r=>r.id===id)?id:rows[0]?.id;
      const next=makeNew||!known?(await api('assistant_new')).id:known;
      if(epoch!==sessionVersion||!open)return;
      if(session!==next){turns=[];conversation.clear()}
      session=next;localStorage.setItem('review.chat',session);$('agent-files').textContent='';
      loadedPolicySession='';approvalMode='manual';approvalSelect.value=approvalMode;
      sessionRows=rows.some(r=>r.id===next)?rows:[{id:next,title:'New chat'},...rows];++listVersion;railList();
      setValue(drafts.get(next)||'');
      await refresh(true)
    }finally{if(epoch===sessionVersion){switching=false;controls()}}
  }
  function displayAll(){
    const queued=outbox.get(session);
    const rows=queued&&!turns.some(t=>t.id===queued.id)?[...turns,queued]:turns;
    conversation.list(rows);controls()
  }
  function acknowledgeDelivery(id,entry){
    if(entry.accepted)return;
    entry.accepted=true;
    const spoken=lastSpoken.get(id);
    if(spoken?.id===entry.id)spoken.sent=true;
    if(session===id&&open)voice.sent(entry.id)
  }
  function schedule(sessionId,turnId,delay=220){
    clearTimeout(timer);
    const version=++watchVersion;
    timer=setTimeout(async()=>{
      if(!open||session!==sessionId||watchVersion!==version)return;
      try{
        const turn=await api('assistant_turn',{session:sessionId,id:turnId});
        if(!open||session!==sessionId||watchVersion!==version)return;
        if(turn.status!=='running'){await refresh();return}
        const index=turns.findIndex(t=>t.id===turn.id);if(index<0)turns.push(turn);else turns[index]=turn;
        conversation.upsert(turn);voice.result(turn);schedule(sessionId,turnId)
      }catch(e){
        if(open&&session===sessionId&&watchVersion===version){status('Reconnecting to the conversation…');schedule(sessionId,turnId,1000)}
      }
    },delay)
  }
  async function refresh(initial=false){
    const version=++watchVersion,id=session,modeAtRequest=modeVersions.get(id);
    clearTimeout(timer);if(!open||!id)return;
    let snapshot;
    try{snapshot=await api('assistant_get',{session:id})}
    catch(e){
      if(open&&session===id&&watchVersion===version){
        status('Reconnecting to the conversation…');
        timer=setTimeout(()=>{if(open&&session===id)void refresh(initial)},1000)
      }
      return
    }
    if(!open||session!==id||watchVersion!==version)return;
    turns=snapshot.turns;
    if(!modeSaves.has(id)&&modeAtRequest===modeVersions.get(id)){
      loadedPolicySession=id;approvalMode=['readonly','auto'].includes(snapshot.approval_mode)?snapshot.approval_mode:'manual';approvalSelect.value=approvalMode
    }
    const outgoing=outbox.get(id);
    if(outgoing&&turns.some(t=>t.id===outgoing.id)){
      acknowledgeDelivery(id,outgoing);outbox.delete(id)
    }
    const files=$('agent-files');files.replaceChildren();
    for(const f of snapshot.files){
      const b=document.createElement('button');b.type='button';b.className='chat-file';b.title='Remove '+f.name;b.setAttribute('aria-label',b.title);
      b.innerHTML=icon('document',15)+'<span>'+esc(f.name)+'</span>'+icon('close',14);
      b.onclick=()=>act(async()=>{
        if(!confirm('Remove this attachment from the local chat? Earlier messages and any PDF added to a review will remain.'))return;
        await api('assistant_detach',{session:id,id:f.id});await refresh();
      });files.append(b);
    }
    labelContext();
    if($('agent-status').textContent==='Reconnecting to the conversation…')status('');
    displayAll();
    if(initial)for(const turn of turns)if(turn.status==='applied')processed.add(turn.id);
    const latest=last();
    if(latest?.status==='running')schedule(id,latest.id);
    if(open&&session===id)voice.result(latest);
    if(latest?.status==='applied'&&!processed.has(latest.id)){
      processed.add(latest.id);
      try{
        if(latest.summary?.length)await changed();
        if(!open||session!==id||watchVersion!==version)return;
        if(Object.keys(latest.view||{}).length&&latest.view.conversation!=='end_voice'){fixed=null;await navigate(latest.view,latest.live_agent);labelContext()}
      }catch(e){if(open&&session===id)status('The reply is ready. '+e.message)}
    }
  }
  const voice=voiceControl({
    ...voiceDisplay(),
    button:$('dictate'),canvas:$('voice-wave'),mode:$('voice-mode'),sendAfter:$('voice-send'),stopPlayback:$('stop-playback'),
    compose:input,status:$('voice-status'),devices:$('voice-input'),identify:$('voice-devices'),settings:$('voice-settings'),preview:$('voice-preview'),
    route:()=>{if(!audioSelection)throw Error('The voice settings are still loading.');return {...audioSelection}},
    api,submit:proposalId=>submitMessage(true,null,proposalId),pendingProposal,canSend
  });
  async function choose(makeNew,id){
    if(switching)return;
    advanced=false;layout.advanced(false);fixed=null;labelContext();status('');
    const opener=document.activeElement;
    await loadSession(id,makeNew);
    if(!open)return;
    if(panel.clientWidth<640)layout.rail(false);
    if(document.activeElement===opener)input.focus({preventScroll:true})
  }
  async function show(prompt='',target=null,focusInput=true){
    // Loading a conversation must not steal focus back from another command.
    const opener=document.activeElement;
    const wasOpen=open;
    if(wasOpen&&(prompt||target))voice.cancel();
    open=true;fixed=target;advanced=false;
    document.body.classList.add('assistant-open');panel.hidden=false;layout.open();labelContext();status('');
    try{
      if(!wasOpen)await Promise.all([loadSession(session||localStorage.getItem('review.chat')),loadModels()]);
      else if(!models.length)await loadModels();
      if(!open)return;
      if(prompt){setValue(prompt);drafts.set(session,prompt)}if(focusInput&&document.activeElement===opener)input.focus({preventScroll:true})
    }catch(e){status(e.message)}
  }
  async function loadPrompt(){
    const seq=++promptVersion,id=provider;
    savedPrompt=null;
    const field=$('system-prompt');field.disabled=true;
    $('save-prompt').disabled=true;$('reset-prompt').disabled=true;$('prompt-status').textContent='Loading instructions…';
    if(!id)return;
    try{
      const data=await api('assistant_settings',{provider:id});
      if(seq!==promptVersion||provider!==id||!advanced||!open)return;
      savedPrompt=data;field.value=promptDrafts.get(id)??data.prompt;field.disabled=false;
      $('save-prompt').disabled=field.value===data.prompt;$('reset-prompt').disabled=!data.custom&&field.value===data.prompt;
      $('prompt-status').textContent=field.value===data.prompt?'':'Unsaved instructions'
    }catch(e){if(seq===promptVersion)$('prompt-status').textContent=e.message}
  }
  async function savePrompt(reset){
    if(!savedPrompt||!provider)return;
    const id=provider,seq=++promptVersion,field=$('system-prompt');
    $('reset-prompt').disabled=true;$('save-prompt').disabled=true;field.disabled=true;$('prompt-status').textContent='Saving instructions…';
    try{
      const data=await api('assistant_settings_save',{provider:id,prompt:reset?'':field.value});
      if(seq!==promptVersion||provider!==id||!advanced||!open)return;
      savedPrompt=data;promptDrafts.delete(id);field.value=data.prompt;$('prompt-status').textContent=reset?'Default instructions restored.':'Instructions saved for '+connectionName+'.'
    }catch(e){if(seq===promptVersion)$('prompt-status').textContent=e.message}
    finally{if(seq===promptVersion){field.disabled=false;$('save-prompt').disabled=savedPrompt?.prompt===field.value;$('reset-prompt').disabled=!savedPrompt?.custom}}
  }
  $('system-prompt').oninput=()=>{
    if(!savedPrompt)return;
    const value=$('system-prompt').value,dirty=value!==savedPrompt.prompt;
    if(dirty)promptDrafts.set(provider,value);else promptDrafts.delete(provider);
    $('save-prompt').disabled=!dirty;$('reset-prompt').disabled=!dirty&&!savedPrompt.custom;
    $('prompt-status').textContent=dirty?'Unsaved instructions':''
  };
  $('reset-prompt').onclick=()=>void savePrompt(true);$('save-prompt').onclick=()=>void savePrompt(false);
  $('assistant-settings').onclick=()=>{
    advanced=true;voice.pause();layout.advanced(true);controls();void loadPrompt();
    // Speech settings that failed to load earlier are fetched again here, as their message promises.
    if(!audioSelection&&provider){const id=provider;audioSettings.load(id).then(value=>{if(provider===id)chooseAudio(value)}).catch(e=>{if(provider===id)$('voice-engine').textContent=e.message})}
  };
  $('assistant-back').onclick=()=>{advanced=false;++promptVersion;layout.advanced(false);controls();voice.resume();input.focus()};
  $('assistant-close').onclick=()=>{
    voice.reset();drafts.set(session,input.value);open=false;advanced=false;switching=false;
    clearTimeout(timer);++watchVersion;++sessionVersion;++catalogVersion;++promptVersion;
    panel.hidden=true;document.body.classList.remove('assistant-open');$('assistant-toggle').focus()
  };
  $('new-chat').onclick=()=>act(()=>choose(true));
  $('sessions').onclick=e=>{const b=e.target.closest('[data-session-id]');if(b)act(()=>choose(false,b.dataset.sessionId))};
  $('agent-connect').onclick=async()=>{
    changingConnection=true;voice.pause();
    try{await connect()}catch(e){changingConnection=false;status(e.message);if(!advanced)voice.resume()}
  };
  new MutationObserver(()=>{
    if(open&&$('modal').open&&!modalPaused){modalPaused=true;voice.pause()}
  }).observe($('modal'),{attributes:true,attributeFilter:['open']});
  $('modal').addEventListener('close',()=>act(async()=>{
    const reload=changingConnection||$('mt').textContent==='Connections';
    changingConnection=false;modalPaused=false;
    if(!open)return;
    if(reload)await loadModels();
    if(open&&!advanced&&!$('modal').open)voice.resume()
  }));
  $('agent-model').onchange=()=>{localStorage.setItem('review.model.'+provider,$('agent-model').value);setEfforts()};
  $('agent-effort').onchange=()=>localStorage.setItem('review.effort.'+provider+'.'+$('agent-model').value,$('agent-effort').value);
  function notifySession(id){
    try{localStorage.setItem('review.approval.update',JSON.stringify([id,crypto.randomUUID()]))}catch{}
  }
  window.addEventListener('storage',e=>{
    if(e.key!=='review.approval.update'||!open||!session||switching)return;
    try{if(JSON.parse(e.newValue)?.[0]===session)void refresh()}catch{}
  });
  approvalSelect.onchange=async()=>{
    const id=session,mode=approvalSelect.value;
    if(!id||modeSaves.has(id))return;
    const revision=(modeVersions.get(id)||0)+1;
    modeSaves.add(id);modeVersions.set(id,revision);controls();
    try{
      const result=await api('assistant_approval_set',{session:id,approval_mode:mode});
      notifySession(id);
      if(session===id&&open){
        approvalMode=result.approval_mode;approvalSelect.value=approvalMode;
        status(({auto:'Only new comments and markups can be added automatically. Other changes need approval.',manual:'You’ll be asked before any change.',readonly:'Read only. This chat cannot change documents.'})[approvalMode])
      }
    }catch(e){
      if(session===id&&open){approvalSelect.value=approvalMode;status(e.message)}
    }finally{
      modeSaves.delete(id);modeVersions.set(id,revision+1);controls();
      if(session===id&&open)void refresh()
    }
  };
  input.addEventListener('input',()=>{
    if(session){
      if(input.value.trim()){
        const speech=voice.decisionDraft(),old=draftTargets.get(session);
        const id=speech?.id??old?.id??pendingProposal();
        draftTargets.set(session,{id,speech})
      }else draftTargets.delete(session);
      drafts.set(session,input.value)
    }
    controls()
  });
  $('agent-file').onchange=e=>act(async()=>{
    const field=e.target,file=field.files[0],id=session;if(!file)return;field.value='';
    if(file.size>32*1024*1024)throw Error('Chat attachments support up to 32 MiB. Use the review document upload for larger files.');
    await api('assistant_attach',{session:id,name:file.name,content:await fileBase64(file)});
    if(open&&id===session){await refresh();status(sharing.options().attachments?'File available to this chat.':'Attached locally. Enable files in Sharing to use it.');if(!sharing.options().attachments)await sharing.open()}
  });
  function included(id){
    const item=[...$('conversation').querySelectorAll('button[data-confirm]')].find(b=>b.dataset.confirm===id)?.closest('article');
    const all=item?[...item.querySelectorAll('[data-pick]')]:[];
    return all.length?all.filter(b=>b.checked).map(b=>Number(b.dataset.pick)):undefined;
  }
  $('conversation').addEventListener('change',e=>{
    const row=e.target;if(!row.matches('[data-pick]'))return;
    const card=row.closest('article'),confirm=card.querySelector('[data-confirm]');
    for(const b of card.querySelectorAll('[data-pick]'))if(b.dataset.group===row.dataset.group)b.checked=row.checked;
    const chosen=included(confirm.dataset.confirm)||[],n=chosen.length;
    for(const preview of card.querySelectorAll('[data-preview-pin]')){
      preview.disabled=!chosen.includes(Number(preview.dataset.index));
      preview.title=preview.disabled?'Include this change to preview it.':'Preview selected changes';
    }
    confirm.disabled=!n;confirm.textContent=n?'Apply '+n+' selected':'Choose changes';
  });
  async function settle(id,turnId,decision,via){
    if(!turnId||session!==id||settling.has(id))return {approval:'stale'};
    settling.add(id);controls();
    let result;
    try{
      result=await api(decision==='apply'?'assistant_confirm':'assistant_cancel',{session:id,id:turnId,via,selected:decision==='apply'?included(turnId):undefined});
    }catch(e){
      // A dropped response can follow a committed decision. Re-read the same proposal before offering a retry.
      const saved=await api('assistant_turn',{session:id,id:turnId}).catch(()=>null);
      if(!saved||['running','pending'].includes(saved.status)){
        if(session===id&&open)status(e.message);
        return {approval:'pending',reason:'unavailable',message:e.message}
      }
      result=saved
    }finally{settling.delete(id);controls()}
    notifySession(id);
    if(session===id&&open){await refresh();void refreshSessions().catch(()=>{})}
    return {approval:result.status}
  }
  async function submitMessage(fromVoice=false,retry=null,spokenTarget){
    if(!canSend())return;
    if(!fromVoice&&!retry&&voice.finishForSend())return;
    const message=retry?retry.message:input.value.trim();if(!message)return;
    const sessionId=session;
    const pending=pendingProposal(),draft=draftTargets.get(sessionId);
    const dictated=voice.decisionDraft()||draft?.speech;
    const target=fromVoice?spokenTarget:dictated?.id??draft?.id;
    if(pending||target){
      if(dictated&&!dictated.final){
        status('Finish recording before sending a decision.');return {approval:'pending'}
      }
      if(!pending||target!==pending){
        const notice='The proposal changed. Review the current chat and reply again.';
        status(notice);setValue('');drafts.delete(sessionId);draftTargets.delete(sessionId);
        return {approval:'stale',message:notice}
      }
      const decision=proposalDecision(message);
      if(!decision){
        const notice='The proposal is still open. Say or type “apply changes” or “cancel changes.”';
        status(notice);
        if(fromVoice){setValue('');drafts.delete(sessionId);draftTargets.delete(sessionId)}
        return {approval:'pending',message:notice}
      }
      if(!fromVoice)voice.beforeSend();
      setValue('');drafts.delete(sessionId);draftTargets.delete(sessionId);status('');
      return settle(sessionId,pending,decision,fromVoice||dictated?'voice':'chat')
    }
    if(!fromVoice)voice.beforeSend();
    const payload=retry?.payload||{session:sessionId,id:crypto.randomUUID(),message,provider,model:$('agent-model').value,effort:$('agent-effort').value,context:selection(),sharing:sharing.options()};
    if(!retry)sharing.sent();
    // A document action supplies the target of its first request. Later turns follow the visible workspace.
    if(fixed&&!retry){fixed=null;labelContext()}
    const spoken=retry?retry.spoken:fromVoice||!!dictated;
    const sending={id:payload.id,message,model:payload.model,connection:connectionName,status:'queued',payload,spoken};
    if(spoken)lastSpoken.set(sessionId,{id:payload.id,sent:false});else lastSpoken.delete(sessionId);
    outbox.set(sessionId,sending);voice.expect(sending.id,spoken);
    if(!retry){setValue('');drafts.delete(sessionId);draftTargets.delete(sessionId)}
    displayAll();status('');
    try{
      await api('assistant_send',payload);
    }catch(e){
      // A lost HTTP response can follow a successful insert. Reconcile the original ID before offering retry.
      let stored=null;
      try{stored=await api('assistant_turn',{session:sessionId,id:payload.id})}catch{}
      if(!stored&&!sending.accepted){
        const failure={...sending,status:'unsent',deliveryError:e.message};outbox.set(sessionId,failure);
        if(session===sessionId&&open){displayAll();voice.onSendError(e.message)}
        return
      }
    }
    acknowledgeDelivery(sessionId,sending);
    if(session!==sessionId||!open)return;
    displayAll();
    await refresh();void refreshSessions().catch(()=>{})
  }
  $('agent-send').onclick=()=>act(()=>submitMessage());
  input.onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();if(canSend())act(()=>submitMessage())}};
  $('conversation').onclick=e=>act(async()=>{
    const b=e.target.closest('button');if(!b)return;
    if(b.dataset.prompt){setValue(b.dataset.prompt);input.focus();controls();return}
    if(b.dataset.team!==undefined){await sharing.open();return}
    if(b.dataset.undoTurn){
      const chat=session,id=b.dataset.undoTurn,turn=turns.find(t=>t.id===id);
      if(!turn?.can_undo)return;
      const count=turn.summary?.length||0;
      modal('Undo assistant changes?', '<form class="undo-review"><p>Reverse '+count+' applied '+(count===1?'change':'changes')+
        ' from this request:</p><blockquote>'+esc(turn.message.slice(0,240))+'</blockquote>'+
        '<p class="hint">Later review edits or sign-off will stop the undo. Files you already exported will not change.</p>'+
        '<p role="alert" hidden></p><div class="actions"><button type="button">Keep changes</button>'+
        '<button type="submit" class="primary">Undo changes</button></div></form>');
      const form=document.querySelector('#mb .undo-review'),dialog=form.closest('dialog');
      form.querySelector('button').onclick=()=>dialog.close();
      form.onsubmit=async event=>{
        event.preventDefault();
        const apply=form.querySelector('[type=submit]'),error=form.querySelector('[role=alert]');
        if(apply.disabled||session!==chat)return;
        apply.disabled=true;error.hidden=true;
        try{
          const result=await api('assistant_undo',{session:chat,id}).catch(async problem=>{
            const saved=await api('assistant_turn',{session:chat,id}).catch(()=>null);
            if(!saved?.undone_at)throw problem;
            return saved;
          });
          if(result.undone_at){
            if(form.isConnected)dialog.close();
            notifySession(chat);
            await changed();
            if(session===chat&&open)await refresh();
          }
        }catch(problem){
          if(form.isConnected&&dialog.open){error.textContent=problem.message;error.hidden=false;apply.disabled=false}
          else status(problem.message);
        }
      };
      return;
    }
    if(b.dataset.proof){
      const item=turns.find(t=>t.id===b.dataset.proof)?.proofs?.[Number(b.dataset.idx)];
      if(item)await showProof({api,esc,modal,navigate},item);return;
    }
    if(b.dataset.retry){const queued=outbox.get(session);if(queued?.id===b.dataset.retry)await submitMessage(false,queued);return}
    if(b.hasAttribute('data-read')){
      const article=b.closest('article'),question=article.querySelector('.turn-approval');
      voice.read([article.querySelector('.agent-answer').textContent,question.hidden?'':question.textContent].filter(Boolean).join(' '));return
    }
    b.disabled=true;const id=session;
    try{
      if(b.dataset.previewPin){
        const f=await api('assistant_preview',{session:id,id:b.dataset.previewPin,index:Number(b.dataset.index),selected:included(b.dataset.previewPin)});
        if(!open||session!==id)return;
        const drawing=b.hasAttribute('data-markup-preview'),original=b.hasAttribute('data-original-location');
        const image=(label,url,show,x,y)=>'<figure><figcaption>'+label+'</figcaption><div class="pin-proof">'+
          (url?'<img alt="'+label+' page" src="'+esc(url)+'">':'<div class="studio-empty">Page not present</div>')+
          (url&&show&&x!=null&&y!=null?'<span aria-label="Pin location" style="left:'+x*100+'%;top:'+y*100+'%"></span>':'')+'</div></figure>';
        modal('Evidence · '+(f.name||docName(f.source,f.review))+' · p. '+f.page,'<div class="proposal-images">'+
          (f.before?image('Before',f.before,!drawing&&original,f.before_x,f.before_y):'')+
          image(f.before?(f.selected>1?'Proposed · '+f.selected+' selected':'Proposed'):'Current page',f.after,!drawing&&!original,f.x,f.y)+'</div><p>'+esc(f.text)+'</p>');return
      }
      await settle(id,b.dataset.confirm||b.dataset.cancel,b.dataset.confirm?'apply':'cancel','button')
    }finally{b.disabled=false}
  });
  async function act(operation){try{await operation()}catch(e){status(e.message)}}
  function showActivity(){
    if(!open)void show('',null,false);
    else if(advanced)$('assistant-back').click();
    if(panel.clientWidth<640)layout.rail(false,false)
  }
  return {show,showActivity,update:()=>{if(open)labelContext()},newChat:()=>choose(true)}
}

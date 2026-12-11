import {voiceControl} from './voice.js';
import {voiceDisplay} from './voice-display.js';
import {voiceSettings} from './voice-settings.js';
import {fileBase64} from './portfolio.js';
import {assistantLayout} from './assistant-layout.js';
import {conversationView} from './assistant-turns.js';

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

export function assistantUI({api,esc,context,changed,navigate,connect,modal}){
  const panel=$('assistant-panel'),layout=assistantLayout(panel),input=$('agent-message');
  const lastSpoken=new Map();
  const conversation=conversationView($('conversation'),esc,turn=>lastSpoken.get(session)?.id===turn.id&&lastSpoken.get(session).sent);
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
  function labelContext(){
    const c=selection(),label=[c.projectName||c.project,c.reviewName||c.review,c.doc,c.page?'p. '+c.page:'',c.comment,c.markup?'markup '+c.markup:c.markups?c.markups.length+' markups':''].filter(Boolean).join(' / ')||'All projects';
    $('agent-context').textContent=label;$('agent-context').title=label
  }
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
    provider=active.id;connectionName=active.label;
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
      if(row.id===session)b.setAttribute('aria-current','true');list.append(b)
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
      loadedPolicySession=id;approvalMode=snapshot.approval_mode==='auto'?'auto':'manual';approvalSelect.value=approvalMode
    }
    const outgoing=outbox.get(id);
    if(outgoing&&turns.some(t=>t.id===outgoing.id)){
      acknowledgeDelivery(id,outgoing);outbox.delete(id)
    }
    $('agent-files').textContent=snapshot.files.map(f=>f.name).join(' · ');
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
    await loadSession(id,makeNew);
    if(!open)return;
    if(panel.clientWidth<640)layout.rail(false);
    input.focus()
  }
  async function show(prompt='',target=null,focusInput=true){
    const wasOpen=open;
    if(wasOpen&&(prompt||target))voice.cancel();
    open=true;fixed=target;advanced=false;
    document.body.classList.add('assistant-open');panel.hidden=false;layout.open();labelContext();status('');
    try{
      if(!wasOpen)await Promise.all([loadSession(session||localStorage.getItem('review.chat')),loadModels()]);
      else if(!models.length)await loadModels();
      if(!open)return;
      if(prompt){setValue(prompt);drafts.set(session,prompt)}if(focusInput)input.focus()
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
        status(approvalMode==='auto'?(pendingProposal()?'Auto-apply is on for future requests. This proposal still needs your decision.':'Auto-apply is on for future requests in this chat.'):'Manual approvals are on for this chat.')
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
    if(open&&id===session){await refresh();status('File attached to this chat.')}
  });
  async function settle(id,turnId,decision,via){
    if(!turnId||session!==id||settling.has(id))return {approval:'stale'};
    settling.add(id);controls();
    let result;
    try{
      result=await api(decision==='apply'?'assistant_confirm':'assistant_cancel',{session:id,id:turnId,via});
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
    const payload=retry?.payload||{session:sessionId,id:crypto.randomUUID(),message,provider,model:$('agent-model').value,effort:$('agent-effort').value,context:selection()};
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
    if(b.dataset.retry){const queued=outbox.get(session);if(queued?.id===b.dataset.retry)await submitMessage(false,queued);return}
    if(b.hasAttribute('data-read')){
      const article=b.closest('article'),question=article.querySelector('.turn-approval');
      voice.read([article.querySelector('.agent-answer').textContent,question.hidden?'':question.textContent].filter(Boolean).join(' '));return
    }
    b.disabled=true;const id=session;
    try{
      if(b.dataset.previewPin){
        const f=await api('assistant_preview',{session:id,id:b.dataset.previewPin,index:Number(b.dataset.index)});
        if(!open||session!==id)return;
        const original=b.hasAttribute('data-original-location'),markup=b.hasAttribute('data-markup-preview');
        modal((markup?(original?'Where the markup was':'Markup preview'):original?'Original pin location':'Pin preview')+' · '+f.source+' · p. '+f.page,'<div class="pin-proof"><img alt="Marked document page"><span aria-label="'+(original?'Original pin location':'Proposed location')+'"></span></div><p>'+esc(f.text)+'</p>');
        const proof=document.querySelector('.pin-proof');proof.querySelector('img').src=f.image;proof.querySelector('span').style.cssText='left:'+f.x*100+'%;top:'+f.y*100+'%';return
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

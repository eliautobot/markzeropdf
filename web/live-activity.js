import {icon} from './icons.js';
const $=id=>document.getElementById(id);
const labels={
  source_read:'Read sheet or source',source_get:'Inspect document',source_native:'Inspect PDF annotations',scan_pdf:'Scan PDF',
  inspect_page:'Inspect sheet',comment_create:'Create comment',comment_update:'Edit comment',comment_get:'Read comment',
  'comment.create':'Create comment','comment.update':'Edit comment','comment.import':'Import comment',
  comment_renumber:'Renumber pin','comment.renumber':'Renumber pin',
  comment_delete:'Delete comment','comment.delete':'Delete comment',
  work_claim:'Claim hand-off',work_ask:'Ask reviewer',work_release:'Release hand-off',handoff_context:'Read hand-off',
  chat_list:'Read comment chat',chat_post:'Post to comment chat','chat.message':'Post to comment chat',
  chat_delete:'Delete chat message','chat.delete':'Delete chat message',
  agent_focus:'Agent focus',assistant_turn:'Assistant turn',review_evidence:'Review evidence',file_open:'Open source',
  pdf_import:'Import annotations',comments_import:'Import comments',open_view:'Open view',
  markups_list:'Read markups',markup_get:'Read markup',markup_create:'Draw markup','markup.create':'Draw markup',
  markup_update:'Edit markup','markup.update':'Edit markup',markup_delete:'Erase markup','markup.delete':'Erase markup',
  stamps_list:'Read stamp library',stamp_add:'Add stamp','stamp.add':'Add stamp',stamp_delete:'Remove stamp','stamp.delete':'Remove stamp',
  source_find:'Find text on sheet',markup_export:'Download marked-up PDF',export_markup_pdf:'Offer marked-up PDF',
  markup_batch:'Change markups',markup_order:'Reorder markups',image_add:'Add picture','image.add':'Add picture',scale_get:'Read sheet scale',
  scale_set:'Set sheet scale','scale.set':'Set sheet scale',measurements_list:'Read measurements',
  source_remove:'Remove source','source.remove':'Remove source',pdf_open:'Open PDF','pdf.open':'Open PDF',layout_get:'Read screen layout',layout_set:'Arrange screen',layout_reset:'Reset screen layout',decide:'Ask the decision model',
  pages_list:'Read pages',pages_order:'Move pages',pages_delete:'Delete pages',pages_insert:'Insert pages',pages_undo:'Undo a page change',pages_redo:'Redo a page change',
  'source.pages':'Change pages',pages_extract:'Extract pages',pdf_save:'Save PDF',pdf_saved:'Save PDF','pdf.save':'Save PDF',
  printers_list:'Read printers',print_preview:'Preview printing',print_start:'Print','pdf.print':'Print',print_status:'Read print job',print_cancel:'Cancel printing'
};
const phases={working:'Working',thinking:'Analyzing',viewed:'Viewed',preview:'Proposed',draft:'Draft',saved:'Saved',pending:'Awaiting approval',needs_input:'Needs your input',canceled:'Canceled',failed:'Failed',finished:'Finished'};
const title=e=>labels[e.op]||e.op.replace(/[._]/g,' ');
const active=e=>e&&['working','thinking','draft','preview'].includes(e.phase)&&Date.now()-e.at<120000;
const visible=e=>e&&(active(e)||Date.now()-e.at<12000);
const defaultPlace=t=>[t.review,t.doc,t.page?'p. '+t.page:'',t.comment].filter(Boolean).join(' / ')||t.project||'Workspace';

// Keep live work visible in an open chat. Only a deliberate click opens a closed chat.
export function activityCard(openChat){
  const panel=$('live-panel'),toggle=$('live-toggle'),summary=$('live-disclosure'),body=$('live-body'),details=$('live-details');
  let recent=false,manual=false,collapsed=false;
  const assistant=$('assistant-panel'),rail=$('session-rail');
  function expanded(){
    return !panel.hidden&&!body.hidden&&!!panel.getClientRects().length&&(rail.hidden||assistant.clientWidth>=640)
  }
  function syncToggle(){toggle.setAttribute('aria-expanded',String(expanded()))}
  function render(){
    // Keep the history and follow controls available while the reviewer is interacting with them.
    const inspecting=!collapsed&&(details.open||body.contains(document.activeElement));
    panel.hidden=!(recent||manual||inspecting);
    body.hidden=collapsed;summary.setAttribute('aria-expanded',String(!collapsed));
    if(panel.hidden)collapsed=false;
    syncToggle()
  }
  function contract(){
    manual=false;collapsed=true;details.open=false;render();
    (panel.hidden?toggle:summary).focus({preventScroll:true})
  }
  summary.onclick=()=>{
    if(!body.hidden){contract();return}
    collapsed=false;manual=true;render()
  };
  toggle.onclick=()=>{
    if(expanded()){contract();return}
    openChat();collapsed=false;manual=true;render();summary.focus({preventScroll:true})
  };
  // The assistant can be opened, closed, or switched to Advanced without using Live.
  const observer=new MutationObserver(syncToggle);
  for(const element of [assistant,$('assistant-chat'),rail])observer.observe(element,{attributes:true,attributeFilter:['hidden']});
  return {
    recent(value){
      if(!recent&&value&&!manual){
        // On compact screens never cover the answer or its approval buttons
        // with an expanded activity card unless the user opened it.
        collapsed=assistant.clientWidth<520;
      }
      recent=!!value;render()
    }
  }
}

export function liveActivity({reveal,decorate,blocked,openChat,place=defaultPlace}){
  const toggle=$('live-toggle'),panel=$('live-panel'),picker=$('live-agent'),log=$('live-history');
  let instance='',cursor=0,following=localStorage.getItem('review.live.follow')!=='off',chosen='',locked='',current=null;
  const card=activityCard(openChat);
  let online=true,started=false,running=false,requested=0,done=0,forced=false,retryTimer=0,clock=0,history=[],latest=new Map();
  const status=(v)=>{$('live-status').textContent=v};
  function tick(){
    const pulsing=online&&active(current);
    if(!online||(!visible(current)&&!forced))decorate(null);
    toggle.classList.toggle('live-busy',!!pulsing);panel.classList.toggle('live-busy',!!pulsing);
    $('live-phase').textContent=!online?'Reconnecting':current?(pulsing||!['working','thinking','draft','preview'].includes(current.phase)?phases[current.phase]:'Last observed'):'Idle';
    $('live-pause').textContent=following?'Pause follow':'Resume follow';
    card.recent(visible(current));
    const transport=$('agent-transport');
    if(transport){
      const pause=$('agent-follow'),inspect=$('agent-activity');
      transport.hidden=!visible(current)&&following;
      if(!transport.hidden){
        if(transport.dataset.follow!==String(following)){
          transport.dataset.follow=String(following);
          pause.setAttribute('aria-label',following?'Pause follow':'Resume follow');
          pause.title=following?'Pause agent navigation':'Resume agent navigation';
          pause.innerHTML=icon(following?'pause':'play')+'<span>'+(following?'Pause':'Resume')+'</span>';
        }
        const name=following?(current?.label||'Agent'):'Follow paused';
        if(inspect.lastChild.textContent!==name)inspect.lastChild.textContent=name;
        inspect.title=following?'Following '+name+' · Show activity':'Open agent activity';
      }
    }
    toggle.classList.toggle('live-recent',!!visible(current));
    toggle.title=visible(current)?current.label+' · '+title(current)+' · '+$('live-phase').textContent:'Open agent activity in the assistant';
    if(!panel.hidden&&current)$('live-when').textContent=new Date(current.at).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit',second:'2-digit'});
  }
  function fillLog(){
    const list=document.createDocumentFragment();
    for(const e of history.slice(-100).reverse()){
      const b=document.createElement('button');b.type='button';b.dataset.seq=e.seq;
      const label=document.createElement('b'),detail=document.createElement('span');
      label.textContent=e.label+' · '+phases[e.phase];detail.textContent=title(e)+' · '+place(e.target);
      b.append(label,detail);list.append(b)
    }
    log.replaceChildren(list)
  }
  function setFollow(v){
    following=v;localStorage.setItem('review.live.follow',v?'on':'off');forced=false;requested++;
    if(!v){decorate(null);status('Following paused. Activity continues below.')}
    else {status('');void pump()}
    tick()
  }
  function show(e,manual=false){
    current=e;requested++;forced=manual;
    $('live-who').textContent=e.label;$('live-action').textContent=title(e)+' · '+place(e.target);
    $('live-description').textContent=e.target.text||'';
    status(following||manual?'':'Following paused.');tick();
    if(following||manual)void pump()
  }
  async function pump(){
    if(running||done===requested||!current||(!following&&!forced)||!online||document.hidden)return;
    if(blocked()){status('View held while you edit.');return}
    running=true;
    try{
      while(current&&done!==requested&&(following||forced)&&!blocked()&&online){
        const n=requested,e=current;
        const valid=()=>n===requested&&(following||forced)&&!blocked()&&!document.hidden;
        const found=await reveal(e,valid);
        if(n===requested&&valid()){
          decorate(e);done=n;forced=false;
          status(found===false?'Target is not available in the saved workspace.':following?'':'Showing a recorded step.')
        }else if(n===requested)break;
      }
    }catch{status('Could not open the target. Retrying…');clearTimeout(retryTimer);retryTimer=setTimeout(pump,1300)}
    finally{running=false}
  }
  function consume(batch){
    if(batch.reset){
      if(instance!==batch.instance){locked='';chosen=''}
      history=[];latest.clear();current=null;locked='';forced=false;done=++requested;decorate(null);
      $('live-who').textContent='';$('live-description').textContent='';$('live-when').textContent='';$('live-action').textContent='Waiting for an agent.';status('');
    }
    instance=batch.instance;cursor=batch.cursor;
    for(const e of batch.events){
      if(!e.passive||!latest.has(e.agent))latest.set(e.agent,e);
      history.push(e);
    }
    history=history.slice(-160);
    if(batch.events.length||batch.reset){
      const cutoff=Date.now()-240000;
      for(const [k,e] of latest)if(e.at<cutoff&&k!==chosen)latest.delete(k);
      picker.replaceChildren(new Option('Automatic',''),...Array.from(latest.values()).sort((a,b)=>b.at-a.at).map(e=>new Option(e.label+' · '+e.origin+(Array.from(latest.values()).some(o=>o.agent!==e.agent&&o.label===e.label)?' · '+e.agent.slice(-4):''),e.agent)));
      if(chosen&&!latest.has(chosen)&&batch.reset){picker.append(new Option('Selected agent · waiting',chosen))}
      picker.value=chosen;
      if($('live-details').open)fillLog()
    }
    // A first poll, a restarted service or an expired cursor returns a snapshot,
    // not new navigation requests. Keep these in History for deliberate replay.
    if(batch.reset)return;
    const moves=batch.events.filter(e=>!e.passive);
    if(!moves.length)return;
    const prev=latest.get(locked);
    const next=chosen?moves.slice().reverse().find(e=>e.agent===chosen):active(prev)&&!prev.passive?prev:moves.at(-1);
    if(next&&next.seq!==current?.seq){locked=next.agent;show(next)}
  }
  async function poll(){
    clearTimeout(clock);
    if(document.hidden){clock=setTimeout(poll,1600);return}
    let delay=500;
    try{
      const response=await fetch('/live-activity?after='+cursor+'&instance='+encodeURIComponent(instance),{cache:'no-store',signal:AbortSignal.timeout(5000)});
      if(!response.ok)throw Error('offline');
      const batch=await response.json();const reconnect=!online;online=true;consume(batch);toggle.dataset.ready='true';
      if(reconnect&&current&&following&&visible(current)&&!batch.events.length&&done!==requested){requested++;void pump()}
      if(cursor<batch.latest)delay=0;
      if(!running&&done!==requested)void pump()
    }catch{online=false;decorate(null);delay=1600}
    tick();clock=setTimeout(poll,delay)
  }

  $('live-pause').onclick=()=>setFollow(!following);
  // Studio can mount after the legacy activity panel initializes.
  document.addEventListener('click',e=>{
    if(e.target.closest('#agent-follow'))setFollow(!following);
    if(e.target.closest('#agent-activity')){if(!toggle.getAttribute('aria-expanded')||toggle.getAttribute('aria-expanded')==='false')toggle.click();else openChat()}
  });
  picker.onchange=()=>{chosen=picker.value;const e=chosen?latest.get(chosen):history.at(-1);if(e){locked=e.agent;show(e,true)}};
  $('live-details').ontoggle=()=>{if($('live-details').open)fillLog()};
  log.onclick=event=>{const seq=Number(event.target.closest('button')?.dataset.seq),e=history.find(x=>x.seq===seq);if(e){setFollow(false);show(e,true)}};
  tick();
  return {
    start(){if(!started){started=true;void poll()}},
    allowsNavigation(agent){return following&&(!chosen||chosen===agent)&&(!active(current)||current.agent===agent)&&!blocked()},
    repaint(){if(online&&visible(current)&&done===requested&&(following||forced))decorate(current)},
  }
}


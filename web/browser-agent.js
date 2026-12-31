// A named control tab broadcasts explicit workspace interactions to ordinary reviewer tabs.
import {activityCard} from './live-activity.js';
export function browserAgent(){
  const name=new URLSearchParams(location.search).get('agent')?.trim().slice(0,120);
  if(!name)return null;
  const headers={'Content-Type':'application/json','X-Client':'Browser agent','X-Actor':encodeURIComponent(name),'X-Agent-Session':crypto.randomUUID()};
  const writes=new Set(['review_assign','review_submit','review_decide','toolset_save','toolset_remove','toolset_apply','markup_create','markup_update','markup_delete','markup_batch','markup_order','pages_order','pages_delete','pages_insert','pages_undo','pages_redo','pdf_rotate','pdf_bookmark','pdf_ocr','pdf_compress','pdf_form_fill','pdf_redact','pdf_save','pdf_saved','stamp_add','stamp_delete','image_add','scale_set','source_remove','project_create','project_update','project_delete','review_create','review_update','review_delete','pdf_open','source_add','comment_create','comment_update','comment_renumber','comment_delete','chat_post','chat_delete','work_ask','work_claim','work_release','pdf_import','comments_import','carry_forward']);
  let pending=null,timer=0,chain=Promise.resolve(),last=null,card=null,hideTimer=0;
  function send(value){
    if(!value)return;
    last=value;
    if(card){
      const target=[value.review,value.doc,value.page?'p. '+value.page:'',value.id].filter(Boolean).join(' / ');
      document.getElementById('live-action').textContent=[value.action,target].filter(Boolean).join(' · ');
      document.getElementById('live-description').textContent=value.text||'';
      card.recent(true);clearTimeout(hideTimer);hideTimer=setTimeout(()=>card.recent(false),12000)
    }
    chain=chain.then(async()=>{
      const r=await fetch('/api/agent_focus',{method:'POST',headers,body:JSON.stringify(value)});
      if(!r.ok)throw Error('Live update failed');
      document.getElementById('live-status').textContent='This tab shares review actions.'
    }).catch(()=>{document.getElementById('live-status').textContent='Could not share the last live update.'})
  }
  function flush(){clearTimeout(timer);if(pending){send(pending);pending=null}return chain}
  function report(value,typing=false){
    if(!typing){flush();send(value);return}
    pending=value;clearTimeout(timer);timer=setTimeout(flush,120)
  }
  function start(openChat){
    card=activityCard(openChat);
    const toggle=document.getElementById('live-toggle'),panel=document.getElementById('live-panel');
    toggle.textContent='Broadcasting';toggle.title='This tab shares review actions as '+name;
    document.getElementById('live-who').textContent=name;document.getElementById('live-action').textContent='Browser agent';
    document.getElementById('live-phase').textContent='Broadcasting';panel.querySelector('.live-controls').hidden=true;
    document.getElementById('live-details').hidden=true;

    window.addEventListener('pagehide',()=>{
      if(last)fetch('/api/agent_focus',{method:'POST',headers,keepalive:true,body:JSON.stringify({action:'finish',review:last.review})}).catch(()=>{})
    })
  }
  return {name,start,report,writes,headers,flush}
}


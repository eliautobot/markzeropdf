/** Human review of external suggestions. This view never receives a key. */
import {icon} from './icons.js';

import {describeAction,difference} from './action-copy.js';
const decision={pending:'Needs review',applied:'Applied',rejected:'Declined',revoked:'Access revoked',expired:'Expired',undone:'Undone'};
const date=value=>new Date(value).toLocaleString(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'});
const pieces=(n,word)=>n+' '+word+(n===1?'':'s');

export function inboxUI({api,esc,modal,changed,state}){
  const find=(root,key)=>root.querySelector('[data-'+key+']');
  const count=(review,n)=>{
    if(state.review!==review)return;
    state.requestCount=n;
    const label=pieces(n,'agent request');
    const button=document.querySelector('.work-modes [data-studio=review]');
    if(button){
      button.classList.toggle('has-requests',n>0);
      button.setAttribute('aria-label',n?'Review · '+label:'Review');
      button.title=n?'Review · '+label:'Review';
    }
    for(const el of document.querySelectorAll('[data-inbox=review]')){
      el.hidden=!n;
      el.querySelector('span').textContent=label;
    }
  };
  document.addEventListener('click',event=>{
    const button=event.target.closest('[data-inbox]');
    if(button)open(button.dataset.inbox==='review'?state.review:null);
  });
  function open(review){
    modal('Agent requests','<section class="approval-inbox"><div class="inbox-head"></div>'+
          '<div class="inbox-body"></div><p role="alert" hidden></p><footer></footer></section>');
    const root=document.querySelector('#mb .approval-inbox');
    const header=root.querySelector('.inbox-head'),body=root.querySelector('.inbox-body');
    const footer=root.querySelector('footer'),error=root.querySelector('[role=alert]');
    const alive=()=>root.isConnected&&root.closest('dialog')?.open;
    const selected=()=>Array.from(body.querySelectorAll('[data-include]:checked'),el=>Number(el.dataset.include));
    let detail=null,working=false,seq=0;
    function message(value){
      error.hidden=!value;error.textContent=value;
      if(value)error.scrollIntoView({block:'nearest'});
    }
    async function task(fn){
      if(working||!alive())return;
      working=true;root.setAttribute('aria-busy','true');message('');
      try{await fn()}catch(e){if(alive())message(e.message)}
      finally{working=false;root.removeAttribute('aria-busy')}
    }
    function refreshChoice(){
      const chosen=selected();
      const apply=find(footer,'approve');
      if(!apply)return;
      apply.disabled=!chosen.length;
      apply.textContent=chosen.length?'Apply '+chosen.length+' selected':'Select changes';
      for(const b of body.querySelectorAll('[data-see]'))b.disabled=!chosen.includes(Number(b.dataset.see));
    }
    async function list(note=''){
      ++seq;
      const response=await api('connections_inbox',review?{review}:{});
      if(!alive())return;
      detail=null;
      const active=response.items.filter(r=>r.state==='pending');
      count(review||state.review,active.filter(r=>r.review===state.review).length);
      const past=response.items.filter(r=>r.state!=='pending');
      header.innerHTML='<div><b>'+pieces(active.length,'request')+' to review</b>'+
        '<small>'+(review?'For this review':'Across your workspace')+'</small></div><button data-reload>Refresh</button>';
      const row=item=>{
        const pending=item.state==='pending';
        return '<article><div class="request-symbol">'+icon(pending?'star':item.state==='applied'?'good':'document',19)+'</div>'+
          '<div class="request-info"><b>'+esc(item.agent)+'</b><span>'+esc(item.name)+'</span>'+
          '<small>'+esc(pending?pieces(item.changes,'change')+' · Expires '+date(item.expires*1000):
          (decision[item.state]||item.state)+(item.applied?' · '+item.applied+' of '+item.changes:'')+' · '+date(item.created))+'</small></div>'+
          (pending?'<div class="request-actions"><button class="primary" data-inspect="'+esc(item.id)+'">Review</button>'+
          '<button data-decline="'+esc(item.id)+'">Decline</button></div>':
          item.can_undo?'<button data-revert="'+esc(item.id)+'">Undo</button>':'')+'</article>';
      };
      body.innerHTML=(note?'<p role="status" class="inbox-receipt">'+esc(note)+'</p>':'')+
        (active.length?active.map(row).join(''):'<div class="studio-empty">'+icon('good',24)+'<b>All caught up</b><p>Suggestions from connected agents appear here before they change your files.</p></div>')+
        (past.length?'<h3>Recent decisions</h3>'+past.map(row).join(''):'');
      footer.innerHTML='<span>No requests apply automatically.</span><button data-close>Done</button>';
      body.scrollTop=0;
      (body.querySelector('button')||find(footer,'close')).focus({preventScroll:true});
    }
    async function inspect(id){
      const value=await api('connections_inspect',{id});
      if(!alive())return;
      ++seq;detail=value;
      header.innerHTML='<button data-back>'+icon('left',15)+' Inbox</button><div><b>'+esc(value.agent)+'</b><small>'+esc(value.name)+'</small></div>';
      const entry=(item,i)=>{
        const a=item.args,loc=item.comparison.location;
        const data=a.markup||a.comment||a.changes||{};
        const docName=(id,review)=>(state.review===review?state.docs?.find(d=>d.id===id)?.name:'')||id;
        const copy=describeAction(item.event,item.comparison,docName);
        const summary=data.pdf_note||copy.text||data.text;
        const before=item.comparison.previous;
        return '<article class="request-item"><label><input type="checkbox" checked data-include="'+i+'"><span><b>'+
          esc(copy.label)+'</b><small>'+esc(copy.context||'Review')+'</small>'+(summary?'<span class="request-text">'+esc(String(summary).slice(0,440))+'</span>':'')+
          '</span></label>'+difference(item.comparison,item.event.fields,esc)+'<div class="request-details"><details><summary>Exact changes</summary>'+
          (Object.keys(before).length?'<small>Before</small><pre tabindex="0" role="region" aria-label="Previous values">'+esc(JSON.stringify(before,null,2))+'</pre>':'')+
          '<small>Request</small><pre tabindex="0" role="region" aria-label="Requested values">'+esc(JSON.stringify(a,null,2))+'</pre></details>'+
          (loc?'<button data-see="'+i+'">Preview</button>':'')+'</div></article>';
      };
      body.innerHTML='<p class="hint">Choose what to apply. Deselecting a change removes it from the preview.</p>'+
        value.items.map(entry).join('')+'<div data-visual hidden></div>';
      footer.innerHTML='<button data-decline="'+esc(id)+'">Decline all</button><button class="primary" data-approve>Apply selected</button>';
      refreshChoice();body.scrollTop=0;find(body,'include')?.focus({preventScroll:true});
    }
    async function preview(index){
      const nonce=++seq,view=find(body,'visual');
      view.hidden=false;view.innerHTML='<p role="status">Building preview…</p>';
      view.scrollIntoView({block:'nearest'});
      const item=await api('connections_preview',{id:detail.id,index,expected:detail.expected,selected:selected()});
      if(!alive()||nonce!==seq)return;
      view.innerHTML='<b>'+esc(item.name||item.source)+' · Page '+item.page+'</b><div class="proposal-images"></div>';
      const group=view.querySelector('.proposal-images');
      for(const [data,caption] of [[item.before,'Current review'],[item.after,'With selected changes']]){
        if(!data)continue;
        const fig=document.createElement('figure'),img=document.createElement('img'),title=document.createElement('figcaption');
        img.alt=caption;img.src=data;title.textContent=caption;fig.append(title,img);group.append(fig);
      }
      await Promise.allSettled(Array.from(group.querySelectorAll('img'),img=>img.decode()));
      if(alive()&&nonce===seq)view.scrollIntoView({block:'nearest'});
    }
    body.onchange=e=>{
      if(!e.target.hasAttribute('data-include'))return;
      ++seq;const view=find(body,'visual');view.hidden=true;view.replaceChildren();message('');refreshChoice();
    };
    root.onclick=e=>{
      const b=e.target.closest('button');if(!b||b.disabled)return;
      const d=b.dataset;
      if(Object.hasOwn(d,'close')){root.closest('dialog').close();return}
      task(async()=>{
        if(Object.hasOwn(d,'back')||Object.hasOwn(d,'reload'))return list();
        if(d.inspect)return inspect(d.inspect);
        if(d.see!==undefined)return preview(Number(d.see));
        if(d.decline||d.revert){
          if(!b.hasAttribute('data-confirmed')){
            b.setAttribute('data-confirmed','');b.textContent=d.revert?'Confirm undo':'Confirm decline';return;
          }
          const outcome=d.decline?await api('connections_decide',{id:d.decline,decision:'reject'}):
            await api('connections_undo',{id:d.revert});
          await changed();
          if(alive())await list((decision[outcome.state]||'Decision recorded')+'.');
          return;
        }
        if(Object.hasOwn(d,'approve')){
          const result=await api('connections_decide',{id:detail.id,expected:detail.expected,selected:selected(),decision:'approve'});
          await changed();
          if(alive())await list(result.state==='applied'?'Applied '+result.applied+' of '+result.changes+' changes.':
            (decision[result.state]||'Request closed')+'.');
        }
      });
    };
    task(()=>list());
  }
  return {count};
}

import {icon} from './icons.js';
const $=id=>document.getElementById(id);
const labels={message:'Message only',page:'This page',document:'This PDF',review:'This review',workspace:'Workspace'};
const info={
 message:'Only your message and assistant instructions. No document, chat history or editing tools.',
 page:'Selected page, visible annotations, form fields and comments on that page. Page editing is limited to review items.',
 document:'The selected PDF, its pages, form fields, annotations and comments. No other documents.',
 review:'All documents, review records and assignments in this review. Includes source text and images when requested.',
 workspace:'All projects and reviews, including shared tools. Use this for cross-project operations only.'
};
const teams={coordination:'Coordination',quantities:'Quantities',quality:'Quality'};
const rateKey=(provider,model)=>'markzero.usage.'+JSON.stringify([provider,model]);
const rates=(provider,model)=>{try{return JSON.parse(localStorage.getItem(rateKey(provider,model))||'{}')}catch{return {}}};
const cost=n=>new Intl.NumberFormat(undefined,{style:'currency',currency:'USD',maximumFractionDigits:6}).format(n);
export function sharingPanel({api,esc,modal,selection,session,provider}){
  const preferences=new Map(),bar=$('agent-context');
  const key=()=>JSON.stringify([session(),provider().id,selection().review,selection().doc]);
  function options(){
    const c=selection(),saved=preferences.get(key());
    if(saved)return {...saved};
    return {scope:c.doc?'document':c.review?'review':'message',notes:false,history:false,attachments:false,decision:false,specialists:[]};
  }
  function refresh(){
    const ctx=selection(),settings=options();
    const place=[ctx.reviewName===ctx.docName?null:ctx.reviewName,ctx.docName||ctx.doc,ctx.page?'p. '+ctx.page:'',ctx.comment].filter(Boolean).join(' · ');
    const label=labels[settings.scope]+(settings.specialists.length?' + team':'');
    bar.classList.add('share-context');
    bar.innerHTML='<button type="button" data-sharing>'+icon('shield',15)+'<span>'+esc(label)+'</span>'+icon('down',14)+'</button>'+
      '<span title="'+esc(place)+'">'+esc(place||'No document')+'</span>';
    bar.querySelector('button').onclick=()=>open().catch(e=>modal('Sharing','<p>'+esc(e.message)+'</p>'));
  }
  async function open(){
    const at=selection(),id=session(),dest=provider(),prior=options(),origin=key();
    if(!id)throw Error('Open a chat first.');
    const validScopes=['message',...(at.doc&&at.page?['page','document']:[]),...(at.review?['review']:[]),'workspace'];
    const toggle=(name,label,value)=>'<label class="share-option"><input type="checkbox" name="'+name+'" '+(value?'checked':'')+'><span>'+esc(label)+'</span></label>';
    const price=rates(dest.id,dest.model);
    modal('What the assistant can see','<form class="sharing-sheet">'+
      '<div class="share-target">'+icon('shield',23)+'<div><b>'+esc(dest.label||'No connection')+'</b><small>'+esc([dest.model,dest.address].filter(Boolean).join(' · '))+'</small></div></div>'+
      '<div class="sharing-columns"><section><label class="field">Share<select name="scope">'+validScopes.map(s=>'<option value="'+s+'" '+(s===prior.scope?'selected':'')+'>'+labels[s]+'</option>').join('')+'</select></label>'+
      '<p data-summary></p>'+
      toggle('notes','Private notes and project instructions',prior.notes)+toggle('history','Recent chat context',prior.history)+
      toggle('attachments','Files attached to this chat',prior.attachments)+toggle('decision','Allow forwarding to the decision model',prior.decision)+
      '<p class="hint">Attachments must be enabled to open them. A shared page may include names, comments and personal data printed in the PDF.</p></section>'+
      '<section><h3>Team review</h3><p>Ask specialists to inspect the selected page on the next message. A separate pass checks their findings.</p>'+
      Object.entries(teams).map(([k,label])=>toggle(k,label,prior.specialists.includes(k))).join('')+
      '<p class="hint" data-team></p><div class="share-counts" data-counts role="status"></div></section></div>'+
      '<details><summary>Inspect initial context and tools</summary><pre data-data></pre></details>'+
      '<details><summary>Optional cost estimate</summary><p>Enter your USD rate per million tokens for this model. Stored in this browser. Estimates exclude voice, cache discounts, separate decision services and other fees.</p>'+
      '<div class="inline-row"><label class="field">Input<input type="number" min="0" max="100000" step="any" name="in_rate" value="'+esc(price.input??'')+'"></label>'+
      '<label class="field">Output<input type="number" min="0" max="100000" step="any" name="out_rate" value="'+esc(price.output??'')+'"></label></div></details>'+
      '<p class="hint">Your message and assistant instructions go to the selected provider. This preview is local. Later tool reads stay within the chosen scope. Voice uses its own provider settings.</p>'+
      '<div class="inline-row"><button type="button" data-close>Cancel</button><button type="submit" class="primary">Use these settings</button></div></form>');
    const form=document.querySelector('.sharing-sheet'),field=n=>form.elements.namedItem(n);
    const chosen=name=>!field(name).disabled&&field(name).checked;
    const read=()=>({scope:field('scope').value,history:chosen('history'),notes:chosen('notes'),attachments:chosen('attachments'),
      decision:chosen('decision'),specialists:Object.keys(teams).filter(chosen)});
    let seq=0;
    async function update(){
      const n=++seq,scope=field('scope').value;
      for(const name of ['history','notes','attachments','decision',...Object.keys(teams)]){
        const enabled=scope!=='message'&&(name!=='attachments'||['review','workspace'].includes(scope))&&(!(name in teams)||!!(at.doc&&at.page));
        field(name).disabled=!enabled;
      }
      form.querySelector('[data-summary]').textContent=info[scope];
      const sharing=read(),total=sharing.specialists.length;
      form.querySelector('[data-team]').textContent=total?(total+1)+' extra model requests using the same connection and page '+at.page+'.':'Optional · Each specialty uses this same model in an independent call.';
      const out=form.querySelector('[data-counts]'),submit=form.querySelector('button[type=submit]');
      submit.disabled=true;out.textContent='Checking access…';
      try{
        const p=await api('assistant_sharing',{session:id,context:at,sharing});
        if(n!==seq||!form.isConnected)return;
        out.textContent=p.operations.length+' tools · '+p.history.length+' prior turns · '+p.files.length+' files';
        form.querySelector('[data-data]').textContent=JSON.stringify({selection:p.context,records:p.initial,attachments:p.files,prior_chat:p.history,tools:p.operations},null,2);
        submit.disabled=false;
      }catch(e){if(n===seq)out.textContent=e.message}
    }
    form.onchange=update;
    form.querySelector('[data-close]').onclick=()=>$('modal').close();
    form.onsubmit=e=>{
      e.preventDefault();if(key()!==origin){form.querySelector('[data-counts]').textContent='Selection changed. Reopen sharing settings.';return}
      const values=[field('in_rate').value,field('out_rate').value];
      if(values.some(Boolean)&&!values.every(Boolean)){form.querySelector('[data-counts]').textContent='Enter both rates or clear both.';return}
      if(dest.id&&dest.model){
        if(values.every(Boolean))localStorage.setItem(rateKey(dest.id,dest.model),JSON.stringify({input:Number(values[0]),output:Number(values[1])}));
        else localStorage.removeItem(rateKey(dest.id,dest.model));
      }
      preferences.set(origin,read());$('modal').close();refresh();
    };
    await update();
  }
  return {options,refresh,open,sent(){const current=options();if(current.specialists.length){current.specialists=[];preferences.set(key(),current);refresh()}}};
}

export function receipt(turn,esc){
  const use=turn.usage,proofs=turn.proofs||[],roles=turn.roles||[];
  const buttons=proofs.map((p,i)=>'<button type="button" data-proof="'+esc(turn.id)+'" data-idx="'+i+'" title="'+esc(p.finding||p.name)+'">'+
    icon(p.point?'pin':'document',13)+esc(p.id)+' · '+(p.point?'Pin · p.':'p.')+' '+p.page+'</button>');
  const links=buttons.slice(0,6).join('')+(buttons.length>6?'<details><summary>'+(buttons.length-6)+' more sources</summary>'+
    '<div class="proof-chips">'+buttons.slice(6).join('')+'</div></details>':'');
  const team=roles.map(r=>'<span>'+esc(r.role)+' · '+r.findings+'</span>').join('');
  let line='';
  if(use){
    const count=Math.max(use.requests,use.measurements);
    const tokens=use.token_reports?(use.input_tokens+use.output_tokens).toLocaleString()+' tokens'+(use.token_reports<count?' (partial)':''):'Tokens not reported';
    const price=rates(turn.provider,turn.model);
    const estimate=typeof price.input==='number'&&typeof price.output==='number'&&use.token_reports>=count&&count>0;
    const bill=use.cost_reports?cost(use.cost_usd)+' reported'+(use.cost_reports<count?' (partial)':''):
      estimate?cost((price.input*use.input_tokens+price.output*use.output_tokens)/1e6)+' estimated':'Cost not reported';
    line='<details class="usage-ledger"><summary>'+esc(tokens)+' · '+esc(bill)+'</summary>'+
      '<small>'+esc([turn.connection,turn.model,labels[turn.sharing?.scope]].filter(Boolean).join(' · '))+'</small>'+
      '<p>'+count+' model calls · '+use.images+' page images · '+Math.ceil(use.request_bytes/1024)+' KB of request content · '+(use.duration_ms/1000).toFixed(1)+'s</p>'+
      (use.token_reports?'<p>'+use.input_tokens.toLocaleString()+' input / '+use.output_tokens.toLocaleString()+' output tokens</p>':'')+
      (use.decision_calls?'<p>'+use.decision_calls+' decision model calls · cost not included</p>':'')+
      '<p>Requests include repeated context. Provider billing may differ. Excludes voice.</p></details>';
  }
  return (team?'<div class="role-receipt">'+team+'</div>':'')+(links?'<div class="proof-chips">'+links+'</div>':'')+line;
}
export async function showProof({api,esc,modal,navigate},proof){
  const p=proof;
  const view=await api('source_read',{review:p.review,id:p.doc,page:p.page,markups:p.edition!=='source',...(p.crop?{crop:p.crop}:{})});
  const stale=p.revision!==view.revision;
  let marker='';
  if(p.point){
    const [x,y]=p.point;
    marker='<i class="evidence-pin" style="left:'+100*x+'%;top:'+100*y+'%"></i>';
  }
  if(p.rect){const [x,y,r,b]=p.rect;marker='<i style="left:'+100*x+'%;top:'+100*y+'%;width:'+100*(r-x)+'%;height:'+100*(b-y)+'%"></i>'}
  modal('Evidence '+p.id+' · '+p.name+' · p. '+p.page,'<div class="assistant-proof"><p class="'+(stale?'studio-error':'hint')+'">'+
    (stale?'This source changed. You are viewing the latest page, not the cited revision.':esc(p.edition==='source'?'Source annotations':'Current markups')+' · Revision '+esc(p.revision.slice(0,10)))+'</p>'+
    (p.finding?'<p class="finding-text"><b>Proposed finding</b> · '+esc(p.finding)+'</p>':'')+
    '<figure><img alt="Cited evidence" src="'+esc(view.image)+'">'+(stale?'':marker)+'</figure><button class="primary">Open page</button></div>');
  document.querySelector('.assistant-proof button').onclick=async()=>{$('modal').close();if(innerWidth<800)$('assistant-close').click();await navigate({review:p.review,doc:p.doc,page:p.page,mode:'sheet'})};
}

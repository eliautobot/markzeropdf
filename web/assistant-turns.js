import {conversationScroll} from './conversation-scroll.js';

import {receipt as usageReceipt} from './assistant-sharing.js';
import {icon} from './icons.js';
import {describeAction,difference} from './action-copy.js';
const $=id=>document.getElementById(id);
const phrase=value=>String(value||'').replaceAll('_',' ').replaceAll('.',' ');
const stepPhase={working:'Started',thinking:'In progress',viewed:'Viewed',draft:'Draft',preview:'Proposed',saved:'Saved',pending:'Awaiting approval',canceled:'Canceled',failed:'Failed',finished:'Finished',needs_input:'Needs your input'};

// Only references issued by our document engine become navigation buttons.
// The model supplies plain text, never a URL or a document identifier.
function cite(container,text,turn){
  const refs=new Map((turn.proofs||[]).map((item,i)=>[item.id,{item,i}]));
  const part=document.createDocumentFragment();
  let end=0;
  for(const m of text.matchAll(/\[(E[1-9]\d{0,5})\]/g)){
    const ref=refs.get(m[1]);
    part.append(text.slice(end,m.index));
    if(ref){
      const b=document.createElement('button');
      b.type='button';b.className='cite-ref';b.dataset.proof=turn.id;b.dataset.idx=String(ref.i);
      b.textContent=m[0];b.title=ref.item.name+' · Page '+ref.item.page;
      b.setAttribute('aria-label','Evidence '+m[1]+': '+b.title);
      part.append(b);
    }else{
      const label=document.createElement('span');label.className='cite-missing';
      label.textContent=m[0]+' (source not available)';part.append(label);
    }
    end=m.index+m[0].length;
  }
  part.append(text.slice(end));container.replaceChildren(part);
}

export function conversationView(log,esc,spokenWasSent=()=>false,docName=id=>id){
  const nodes=new Map();
  const content=$('conversation-content');
  const scroll=conversationScroll(log,content,$('agent-jump-latest'));
  function clear(){nodes.clear();content.replaceChildren();scroll.latest()}
  function materialize(turn){
    const element=document.createElement('article');
    element.className='assistant-turn';element.dataset.turn=turn.id;
    element.innerHTML=`<p class="user-message"></p>
      <small class="voice-delivery" hidden>Sent</small>
      <div class="turn-heading"><strong></strong><small class="turn-origin"></small></div>
      <p class="turn-progress" role="status" hidden></p>
      <details class="turn-tools" hidden><summary></summary><ol></ol></details>
      <p class="agent-answer" hidden></p>
      <div class="failed-delivery" role="status"></div>
      <details class="turn-proposal" hidden><summary>Original proposal</summary><p></p></details>
      <div class="turn-receipt"></div><div class="turn-effects"></div><p class="turn-approval" hidden></p><div class="turn-actions"></div><div class="turn-links"></div>`;
    content.querySelector('.empty-chat')?.remove();content.append(element);
    const parts={};
    for(const cls of ['user-message','voice-delivery','turn-origin','turn-progress','turn-tools','agent-answer','failed-delivery','turn-proposal','turn-receipt','turn-effects','turn-approval','turn-actions','turn-links'])parts[cls]=element.querySelector('.'+cls);
    const entry={element,parts,heading:element.querySelector('strong')};nodes.set(turn.id,entry);return entry
  }
  function update(t){
    const entry=nodes.get(t.id)||materialize(t),p=entry.parts;
    const pending=t.status==='pending',running=['queued','running'].includes(t.status),summary=t.summary||[];
    p['user-message'].textContent=t.message;
    p['voice-delivery'].hidden=!spokenWasSent(t);
    const caption={queued:t.accepted?'Working':'Sending',running:'Working',applied:t.undone_at?'Changes undone':summary.length?'Applied':'Assistant',needs_input:'Question for you',pending:'Awaiting approval',error:'Follow up',unsent:'Message unsent',canceled:'Canceled'}[t.status]||'Assistant';
    const receipt={auto:'Auto-applied',voice:'Voice decision',chat:'Chat decision'}[t.approved_via||t.canceled_via];
    entry.heading.textContent=caption;p['turn-origin'].textContent=[t.connection,receipt].filter(Boolean).join(' · ');
    p['turn-origin'].title=[t.connection,t.model].filter(Boolean).join(' · ');
    const progress=t.progress||(t.status==='queued'&&!t.accepted?'Sending your message…':t.answer?'Writing reply…':'Processing your request…');
    p['turn-progress'].hidden=!running;
    if(p['turn-progress'].textContent!==progress)p['turn-progress'].textContent=progress;
    const tools=p['turn-tools'],steps=t.steps||[];
    tools.hidden=!steps.length;
    if(steps.length){
      tools.querySelector('summary').textContent='Activity · '+steps.length+(steps.length===1?' step':' steps');
      const signature=JSON.stringify(steps);
      if(signature!==entry.steps){
        entry.steps=signature;const list=document.createDocumentFragment();
        for(const step of steps){
          const item=document.createElement('li'),target=step.target||{};
          const place=[docName(target.doc,target.review),target.page?'p. '+target.page:'',target.comment].filter(Boolean).join(' / ');
          const label=step.label||[phrase(step.op),place].filter(Boolean).join(' · ');
          item.textContent=[label,stepPhase[step.phase]||phrase(step.phase)].filter(Boolean).join(' · ');list.append(item)
        }
        tools.querySelector('ol').replaceChildren(list)
      }
    }
    const answer=p['agent-answer'],rawAnswer=t.answer||'';
    // Final replies are trimmed by the server. Render the first streaming line at the same position.
    const renderedAnswer=running?rawAnswer.trimStart():rawAnswer,previous=answer.firstChild;
    answer.hidden=!renderedAnswer;
    if(!running){
      if(entry.finalText!==renderedAnswer){
        cite(answer,renderedAnswer,t);
        entry.finalText=renderedAnswer;
      }
    }else if(previous?.nodeType===Node.TEXT_NODE&&renderedAnswer.startsWith(previous.data)){
      // Keep the browser's scroll anchor and any user selection until the
      // server finishes the turn and the reference registry is complete.
      if(previous.length<renderedAnswer.length)previous.appendData(renderedAnswer.slice(previous.length));
    }else if(renderedAnswer||previous)answer.textContent=renderedAnswer;
    const info=running?'':usageReceipt(t,esc);
    if(entry.receipt!==info){p['turn-receipt'].innerHTML=info;entry.receipt=info}
    const original=p['turn-proposal'];original.hidden=!t.proposal_answer||t.proposal_answer===t.answer;
    const proposal=original.hidden?'':t.proposal_answer;
    if(entry.proposal!==proposal){
      cite(original.querySelector('p'),proposal,t);entry.proposal=proposal;
    }
    const approval=p['turn-approval'],question=t.approval_question||'Would you like me to apply the proposed changes?';
    const normalizeQuestion=text=>text.normalize('NFKC').replace(/[*_]/g,'').replace(/\s+/g,' ').trim().toLowerCase();
    const lastSentence=(t.answer||'').trim().split(/\n+|(?<=[.!?])\s+/).at(-1);
    const alreadyAsks=normalizeQuestion(lastSentence)===normalizeQuestion(question);
    approval.hidden=!pending||alreadyAsks;approval.textContent=approval.hidden?'':question;
    const legacy=t.status==='error'&&!String(t.answer||'').includes('?');
    p['failed-delivery'].textContent=t.deliveryError||(!legacy?'':/disposition|draft.{0,6}notes/i.test(t.answer||'')?'Would you like to keep this as a draft note, or choose a disposition for the official response?':'What would you like me to try next? You can continue in this chat.');
    const effectKey=JSON.stringify([summary,pending,t.groups,t.comparisons,t.undone_at]);
    if(effectKey!==entry.effects){
      const wasOpen=p['turn-effects'].querySelector('details')?.open;entry.effects=effectKey;
      const items=summary.map((v,i)=>{
        const fields=v.fields||{},compare=t.comparisons?.[i];
        const deleted=v.action==='comment.delete',erased=v.action==='markup.delete',markup=v.action.startsWith('markup.');
        const {label,text,context,destructive}=describeAction(v,compare,docName);
        const original=deleted||erased,previewLabel=erased?'View where it was':markup?'Preview on sheet':deleted?'View original pin location':'Preview pin';
        const group=t.groups?.findIndex(part=>part.includes(i))??-1;
        const pick=pending&&t.groups?.length>1&&group>=0;
        const title='<b>'+esc(label)+'</b>';
        const head=pick?'<label class="proposal-check"><input type="checkbox" checked data-pick="'+i+'" data-group="'+group+
          '" aria-label="'+esc('Include action '+(i+1)+': '+label+(context?' · '+context:''))+'">'+title+
          (t.groups[group].length>1?'<small>Linked</small>':'')+'</label>':title;
        const changes=difference(compare,fields,esc);
        const details='<details class="action-data"><summary>Details</summary><pre tabindex="0" role="region" aria-label="Action details">'+esc(JSON.stringify({...v,proposed:compare?.proposed},null,2))+'</pre></details>';
        const preview=!t.undone_at&&(compare?.location||fields.page&&fields.x!=null)&&(pending||t.status==='applied')?'<button data-preview-pin="'+esc(t.id)+'" data-index="'+i+'" '+(original?'data-original-location':'')+(markup?' data-markup-preview':'')+'>'+(pending?'Before &amp; after':previewLabel)+'</button>':'';
        const ref=t.proofs?.findIndex(r=>r.finding_id===v.id&&r.review===v.review)??-1;
        const proof=ref<0?'':'<button type="button" data-proof="'+esc(t.id)+'" data-idx="'+ref+'">Source · '+esc(t.proofs[ref].id)+'</button>';
        return '<li class="action-summary'+(destructive?' action-removal':'')+'">'+head+
          (context?'<small class="action-meta">'+esc(context)+'</small>':'')+(text?'<div class="action-words">'+esc(text)+'</div>':'')+
          changes+'<div class="action-links">'+proof+preview+details+'</div></li>'
      });
      p['turn-effects'].innerHTML=items.length?'<details '+(pending||wasOpen?'open':'')+'><summary>'+items.length+(items.length===1?' action':' actions')+'</summary><ul>'+items.join('')+'</ul></details>':''
    }
    const actions=[t.answer&&!running&&t.status!=='canceled'?'<button type="button" class="read-aloud" data-read>Read aloud</button>':'',
      t.can_undo?'<button type="button" data-undo-turn="'+esc(t.id)+'">Undo changes</button>':'',
      pending?'<button type="button" class="primary" data-confirm="'+esc(t.id)+'">Apply changes</button>':'',
      pending||t.status==='running'?'<button type="button" data-cancel="'+esc(t.id)+'">Cancel</button>':'',
      t.status==='unsent'?'<button type="button" data-retry="'+esc(t.id)+'">Retry message</button>':''].join('');
    if(actions!==entry.actions){entry.actions=actions;p['turn-actions'].innerHTML=actions}
    const links=t.status==='applied'?t.links||[]:[];
    const linksKey=JSON.stringify(links);
    if(linksKey!==entry.links){
      entry.links=linksKey;p['turn-links'].innerHTML=links.length?'<details><summary>Evidence and downloads ('+links.length+')</summary>'+links.filter(l=>typeof l.url==='string'&&/^\/(file|export|markup-pdf|takeoff|delivery)\//.test(l.url)).map(l=>'<a href="'+esc(l.url)+'" '+(l.kind==='source'?'target="_blank" rel="noopener"':'download')+'>'+esc(l.label)+'</a>').join('')+'</details>':''
    }
  }
  return {
    clear,
    upsert:update,
    list(turns){
      const ids=new Set(turns.map(t=>t.id));
      for(const [id,n] of nodes)if(!ids.has(id)){n.element.remove();nodes.delete(id)}
      for(const t of turns)update(t);
      if(!turns.length&&!content.querySelector('.empty-chat')){const empty=document.createElement('div');empty.className='empty-chat';
        empty.innerHTML='<div class="empty-orb">'+icon('star',24)+'</div><b>What can I help with?</b><p>Check the sharing scope above before you send.</p>'+
          '<button data-prompt="Summarize this page and cite the evidence.">'+icon('read',17)+'Summarize this page</button>'+
          '<button data-prompt="Find unresolved review items on this sheet and show their locations.">'+icon('review',17)+'Find open items</button>'+
          '<button data-team>'+icon('layers',17)+'Set up a team review</button>';
        content.append(empty)}
    }
  }
}


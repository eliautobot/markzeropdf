import {conversationScroll} from './conversation-scroll.js';

const $=id=>document.getElementById(id);
const phrase=value=>String(value||'').replaceAll('_',' ').replaceAll('.',' ');
const stepPhase={working:'Started',thinking:'In progress',viewed:'Viewed',draft:'Draft',preview:'Proposed',saved:'Saved',pending:'Awaiting approval',canceled:'Canceled',failed:'Failed',finished:'Finished',needs_input:'Needs your input'};

export function conversationView(log,esc,spokenWasSent=()=>false){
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
      <div class="turn-effects"></div><p class="turn-approval" hidden></p><div class="turn-actions"></div><div class="turn-links"></div>`;
    content.querySelector('.empty-chat')?.remove();content.append(element);
    const parts={};
    for(const cls of ['user-message','voice-delivery','turn-origin','turn-progress','turn-tools','agent-answer','failed-delivery','turn-proposal','turn-effects','turn-approval','turn-actions','turn-links'])parts[cls]=element.querySelector('.'+cls);
    const entry={element,parts,heading:element.querySelector('strong')};nodes.set(turn.id,entry);return entry
  }
  function update(t){
    const entry=nodes.get(t.id)||materialize(t),p=entry.parts;
    const pending=t.status==='pending',running=['queued','running'].includes(t.status),summary=t.summary||[];
    p['user-message'].textContent=t.message;
    p['voice-delivery'].hidden=!spokenWasSent(t);
    const caption={queued:t.accepted?'Working':'Sending',running:'Working',applied:summary.length?'Applied':'Assistant',needs_input:'Question for you',pending:'Awaiting approval',error:'Follow up',unsent:'Message unsent',canceled:'Canceled'}[t.status]||'Assistant';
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
          const place=[target.doc,target.page?'p. '+target.page:'',target.comment].filter(Boolean).join(' / ');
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
    if(previous && renderedAnswer.startsWith(previous.data)){
      // Preserve the text node that the browser anchors to while more words arrive.
      if(previous.length<renderedAnswer.length)previous.appendData(renderedAnswer.slice(previous.length))
    }else if(renderedAnswer||previous)answer.textContent=renderedAnswer;
    const original=p['turn-proposal'];original.hidden=!t.proposal_answer||t.proposal_answer===t.answer;
    original.querySelector('p').textContent=original.hidden?'':t.proposal_answer;
    const approval=p['turn-approval'],question=t.approval_question||'Would you like me to apply the proposed changes?';
    const normalizeQuestion=text=>text.normalize('NFKC').replace(/[*_]/g,'').replace(/\s+/g,' ').trim().toLowerCase();
    const lastSentence=(t.answer||'').trim().split(/\n+|(?<=[.!?])\s+/).at(-1);
    const alreadyAsks=normalizeQuestion(lastSentence)===normalizeQuestion(question);
    approval.hidden=!pending||alreadyAsks;approval.textContent=approval.hidden?'':question;
    const legacy=t.status==='error'&&!String(t.answer||'').includes('?');
    p['failed-delivery'].textContent=t.deliveryError||(!legacy?'':/disposition|draft.{0,6}notes/i.test(t.answer||'')?'Would you like to keep this as a draft note, or choose a disposition for the official response?':'What would you like me to try next? You can continue in this chat.');
    const effectKey=JSON.stringify([summary,pending]);
    if(effectKey!==entry.effects){
      const wasOpen=p['turn-effects'].querySelector('details')?.open;entry.effects=effectKey;
      const items=summary.map((v,i)=>{
        const fields=v.fields||{},rename=v.action==='comment.renumber',deleted=v.action==='comment.delete';
        const markup=v.action.startsWith('markup.'),erased=v.action==='markup.delete';
        const label=markup?({'markup.create':'Draw ','markup.update':'Edit ','markup.delete':'Erase '}[v.action]||'Change ')+(fields.type||'markup'):
          v.action==='stamp.add'?'Add stamp to the library':v.action==='stamp.delete'?'Remove stamp from the library':v.action==='image.add'?'Add picture':
          v.action==='scale.set'?(fields.scale==='removed'?'Remove the sheet scale':'Set the sheet scale'):
          v.action==='project.delete'?'Delete project':v.action==='review.delete'?(fields.project===null?'Delete PDF':'Delete review'):
          v.action==='pdf.open'?(fields.new?'Open PDF':'Open PDF again'):
          v.action==='chat.delete'?v.id+' · Delete hand-off message':deleted?v.id+(fields.x!=null?' · Delete comment and pin':' · Delete comment'):rename?'Renumber pin':v.id+' · '+phrase(v.action);
        const detail=markup?[fields.doc,fields.page?'p. '+fields.page:'',fields.text,fields.changed?.length?'changed: '+fields.changed.join(', '):''].filter(Boolean).join(' · '):
          v.action==='scale.set'?[fields.doc,fields.pages?.length>1?fields.pages.length+' sheets':fields.page?'p. '+fields.page:'',fields.scale==='removed'?'':fields.scale].filter(Boolean).join(' · '):
          v.action==='image.add'||v.action.startsWith('stamp.')?[fields.name,fields.width&&fields.height?fields.width+' × '+fields.height+' px':''].filter(Boolean).join(' · '):
          deleted?[fields.doc||'Off-sheet',fields.page?'p. '+fields.page:'',fields.text].filter(Boolean).join(' · '):
          rename?[fields.old_id+' → '+fields.new_id,fields.doc,fields.page?'p. '+fields.page:''].filter(Boolean).join(' · '):
          v.action==='chat.delete'?fields.text:
          v.action==='pdf.open'?[fields.name,fields.pages?fields.pages+(fields.pages===1?' page':' pages'):'','without a project'].filter(Boolean).join(' · '):
          v.action==='project.delete'||v.action==='review.delete'?[fields.name,...[['reviews','review'],['sources','document'],['comments','comment'],['markups','markup']]
            .filter(([k])=>fields[k]&&!(k==='sources'&&fields.project===null)).map(([k,word])=>fields[k]+' '+word+(fields[k]===1?'':'s')),'cannot be undone'].join(' · '):
          Object.entries(fields).map(([k,x])=>phrase(k)+' '+(typeof x==='object'?JSON.stringify(x):String(x))).join(' · ');
        const original=deleted||erased,previewLabel=erased?'View where it was':markup?'Preview on sheet':deleted?'View original pin location':'Preview pin';
        const preview=fields.page&&fields.x!=null&&(pending||t.status==='applied')?'<button data-preview-pin="'+esc(t.id)+'" data-index="'+i+'" '+(original?'data-original-location':'')+(markup?' data-markup-preview':'')+'>'+previewLabel+'</button>':'';
        return '<li><b>'+esc(label)+'</b><div>'+esc(detail)+'</div>'+preview+'</li>'
      });
      p['turn-effects'].innerHTML=items.length?'<details '+(pending||wasOpen?'open':'')+'><summary>'+items.length+(items.length===1?' action':' actions')+'</summary><ul>'+items.join('')+'</ul></details>':''
    }
    const actions=[t.answer&&!running&&t.status!=='canceled'?'<button type="button" class="read-aloud" data-read>Read aloud</button>':'',
      pending?'<button type="button" class="primary" data-confirm="'+esc(t.id)+'">Apply changes</button>':'',
      pending||t.status==='running'?'<button type="button" data-cancel="'+esc(t.id)+'">Cancel</button>':'',
      t.status==='unsent'?'<button type="button" data-retry="'+esc(t.id)+'">Retry message</button>':''].join('');
    if(actions!==entry.actions){entry.actions=actions;p['turn-actions'].innerHTML=actions}
    const links=t.status==='applied'?t.links||[]:[];
    const linksKey=JSON.stringify(links);
    if(linksKey!==entry.links){
      entry.links=linksKey;p['turn-links'].innerHTML=links.length?'<details><summary>Evidence and downloads ('+links.length+')</summary>'+links.filter(l=>typeof l.url==='string'&&/^\/(file|export|markup-pdf)\//.test(l.url)).map(l=>'<a href="'+esc(l.url)+'" '+(l.kind==='source'?'target="_blank" rel="noopener"':'download')+'>'+esc(l.label)+'</a>').join('')+'</details>':''
    }
  }
  return {
    clear,
    upsert:update,
    list(turns){
      const ids=new Set(turns.map(t=>t.id));
      for(const [id,n] of nodes)if(!ids.has(id)){n.element.remove();nodes.delete(id)}
      for(const t of turns)update(t);
      if(!turns.length&&!content.querySelector('.empty-chat')){const empty=document.createElement('p');empty.className='empty-chat';empty.textContent='What would you like to review?';content.append(empty)}
    }
  }
}


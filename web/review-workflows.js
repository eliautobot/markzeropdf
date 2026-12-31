const states={draft:'Draft',pending:'In review',changes:'Changes requested',approved:'Approved',stale:'Updated since review'};
const readable=d=>d?new Date(d+'T00:00:00').toLocaleDateString(undefined,{month:'short',day:'numeric',year:'numeric'}):'';
export function dateKey(){
  const d=new Date();return [d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-');
}
export function isOpen(c){return c.kind==='comment'&&!['closed','disagreed'].includes(c.status)}
export function overdue(c){return !!c.due&&isOpen(c)&&c.due<dateKey()}
export function dueLabel(c){return (overdue(c)?'Overdue · ':'Due ')+readable(c.due)}
export function workflowPanels(host){
  const {esc,api,icon,selected,marks,flash,running,current,openPanel,closePanel}=host;
  const signoff={info:['shield','Sign-off'],async render({root,valid}){
    const {review}=selected();
    const info=await api('review_status',{review});
    if(!valid())return;
    const {history,counts,state}=info,last=history[0],pending=state==='pending';
    const summary='<div class="signoff-card '+state+'"><span>'+icon(state==='approved'?'shield':'review',18)+esc(states[state])+'</span>'+
      '<h3>'+esc(info.name)+'</h3><p>'+info.documents.length+' PDFs · '+counts.markups+' markups · '+counts.open+' open</p>'+
      '<small>Revision '+esc(info.revision.slice(0,10))+'</small></div>';
    const reviewForm='<label>Reviewer<input name="reviewer" list="review-owners" maxlength="200" placeholder="Reviewer or team" value="'+esc(last?.reviewer||'')+'"></label>'+
      '<label>Decision due<input name="due" type="date"></label>';
    const resolveForm='<div class="review-person"><strong>'+esc(last?.reviewer||'')+'</strong>'+(!last?.due?'':'<p class="'+(last.due<dateKey()?'studio-error':'')+'">Due '+esc(readable(last.due))+'</p>')+
      (last?.message?'<p>'+esc(last.message)+'</p>':'')+'</div>';
    root.innerHTML=summary+(state==='stale'?'<p class="studio-error">This version has changed. Submit it again before final delivery.</p>':'')+
      (state==='approved'&&current()?'<button class="primary" data-package>'+icon('send',16)+'Prepare final package</button>':'')+
      (pending?resolveForm:reviewForm)+
      '<label>'+(pending?'Decision note':'Review instructions')+'<textarea rows="3" name="message" maxlength="2000" placeholder="'+(pending?'What should change?':'What needs a closer look?')+'"></textarea></label>'+
      (pending&&counts.open?'<label class="check-row"><input type="checkbox" name="ack">I accept the '+counts.open+' unresolved comments if I approve.</label>':'')+
      '<p class="hint">A local decision, not a verified identity or digital signature. No notification is sent.</p>'+
      (pending?'<div class="inline-row"><button data-decide="changes">Request changes</button><button class="primary" data-decide="approve">'+icon('good',16)+'Approve</button></div>':
      '<button class="'+(state==='approved'?'ghost':'primary')+'" data-submit-review>'+icon('review',16)+(state==='approved'?'Resubmit for review':'Submit for review')+'</button>')+
      '<div role="alert" class="studio-error"></div>'+
      (history.length?'<h3>Decision history</h3><ol class="review-log">'+history.map(row=>'<li><b>'+esc(states[row.state])+'</b><p>'+esc(row.reviewer)+' · '+esc(new Date(row.at).toLocaleString())+'</p>'+
        (row.message?'<p>'+esc(row.message)+'</p>':'')+'<small>'+esc(row.actor)+' · '+esc(row.revision.slice(0,10))+'</small></li>').join('')+'</ol>':'');
    const field=k=>root.querySelector('[name='+k+']');
    const ready=root.querySelector('[data-package]');
    if(ready)ready.onclick=()=>openPanel('output',{package:true});
    let working=false;
    for(const b of root.querySelectorAll('[data-decide],[data-submit-review]')){
      b.onclick=async()=>{
        if(working)return;
        const message=field('message').value.trim();
        const args={review,expected:info.token,message};
        if(pending)Object.assign(args,{decision:b.dataset.decide,ack_open:!!field('ack')?.checked});
        else Object.assign(args,{reviewer:field('reviewer').value,due:field('due').value});
        if(pending&&args.decision==='approve'&&!confirm('Record approval for this revision under '+host.actor()+'?'))return;
        if(state==='approved'&&!confirm('Replace this approval with a new pending review?'))return;
        working=b.disabled=true;
        try{
          const r=await api(pending?'review_decide':'review_submit',args);
          flash(states[r.state]);await host.sync();
          if(valid())openPanel('signoff',{refresh:true});
        }catch(e){
          const alert=root.querySelector('[role=alert]');alert.textContent=e.message;
          if(e.status===409){const reload=document.createElement('button');reload.textContent='Reload review';reload.onclick=()=>openPanel('signoff',{refresh:true});alert.append(reload)}
        }finally{working=b.disabled=false}
      };
    }
  }};
  function placeTool(item){
    const pdf=current();
    closePanel();host.setMode('markup');marks.setTool('select');
    const paper=document.getElementById('paper');
    const layer=document.createElement('div');layer.className='tool-placement';layer.tabIndex=0;
    layer.setAttribute('aria-label','Place '+item.name+'. Use arrow keys and Enter, or tap the page.');
    const ghost=document.createElement('span');ghost.textContent=item.name;
    const cancel=document.createElement('button');cancel.textContent='Cancel';
    layer.append(ghost,cancel);paper.append(layer);layer.focus({preventScroll:true});
    let point=[.5,.5],saving=false;
    function move(x,y){
      point=[x,y].map(n=>Math.max(0,Math.min(1,n)));
      ghost.style.left=point[0]*100+'%';ghost.style.top=point[1]*100+'%';
    }
    function matches(){const at=current();return layer.isConnected&&pdf.review===at?.review&&pdf.doc===at?.doc&&pdf.page===at?.page}
    function remove(){layer.remove();document.removeEventListener('studio-page',check);document.removeEventListener('keydown',keys,true);window.removeEventListener('blur',check)}
    function check(){if(!matches())remove()}
    const put=running(async()=>{
      if(saving||!matches())return;
      saving=true;
      try{
        const spec=await api('toolset_prepare',{review:pdf.review,doc:pdf.doc,page:pdf.page,point,tool:item.id});
        if(!matches())return;
        if(await marks.create(spec.markup,true)){remove();flash('Placed '+item.name+' · Drag to adjust')}
      }finally{saving=false}
    });
    function keys(e){
      if(e.key==='Escape'){e.preventDefault();remove();return}
      if(e.target!==layer||!['ArrowLeft','ArrowRight','ArrowUp','ArrowDown','Enter'].includes(e.key))return;
      e.preventDefault();e.stopPropagation();
      if(e.key==='Enter'){put();return}
      move(point[0]+(e.key==='ArrowLeft'?-.01:e.key==='ArrowRight'?.01:0),point[1]+(e.key==='ArrowUp'?-.01:e.key==='ArrowDown'?.01:0));
    }
    function hover(e){const b=paper.getBoundingClientRect();move((e.clientX-b.left)/b.width,(e.clientY-b.top)/b.height)}
    move(...point);cancel.onclick=remove;
    layer.onpointerdown=e=>e.stopPropagation();
    layer.onpointermove=hover;layer.onclick=e=>{e.stopPropagation();if(e.target!==cancel){hover(e);put()}};
    document.addEventListener('studio-page',check);document.addEventListener('keydown',keys,true);window.addEventListener('blur',check);
    flash('Tap the page to place · Esc to cancel');
  }
  const styles={async render({root,valid,onClose}){
    const {review}=selected(),items=(await api('toolset_list',{review})).items;
    if(!valid())return;
    const groups=[...new Set(items.map(i=>i.group_name))];
    root.innerHTML='<p>Save a drawing once and reuse it across your local workspace.</p>'+
      '<div class="toolset-add"></div><input type="search" aria-label="Search tool sets" placeholder="Search tool sets…">'+
      '<div class="toolset-list"></div>';
    const file=root.querySelector('.toolset-add'),list=root.querySelector('.toolset-list'),input=root.querySelector('input[type=search]');
    let active='',seq=0;
    const selection=running(async()=>{
      const id=marks.selectedIds().length===1?marks.selectedIds()[0]:'';
      if(active===id&&file.childNodes.length)return;
      active=id;const n=++seq;
      if(!id){file.innerHTML='<button data-select-mark>'+icon('markup',16)+'Select a markup to save</button>';file.firstChild.onclick=()=>{closePanel();host.setMode('markup');marks.setTool('select')};return}
      const m=await api('markup_get',{review,id});
      if(!valid()||n!==seq)return;
      file.innerHTML='<h3>Save selected '+esc(m.type)+'</h3><label>Name<input name="name" maxlength="80" placeholder="Tool name"></label>'+
        '<label>Tool set<input name="group" list="studio-groups" value="'+esc(groups[0]||'My tools')+'" maxlength="80"></label>'+
        '<datalist id="studio-groups">'+groups.map(g=>'<option value="'+esc(g)+'"></option>').join('')+'</datalist>'+
        (m.text||m.subtext?'<label class="check-row"><input type="checkbox" name="text">Include label text in this tool</label>':'')+
        '<button data-save-tool class="primary">'+icon('plus',16)+'Save tool</button>';
      file.querySelector('button').onclick=running(async()=>{
        const read=name=>file.querySelector('[name='+name+']');
        await api('toolset_save',{review,id,version:m.version,name:read('name').value,group_name:read('group').value,include_text:!!read('text')?.checked});
        if(valid()){flash('Saved to tool sets');openPanel('styles',{refresh:true})}
      });
    });
    function show(){
      const q=input.value.toLowerCase().trim();
      list.innerHTML=groups.map(group=>{
        const rows=items.map((i,k)=>({i,k})).filter(({i})=>i.group_name===group&&[group,i.name,i.type].join(' ').toLowerCase().includes(q));
        return !rows.length?'':'<h3>'+esc(group)+'</h3>'+rows.map(({i,k})=>'<div class="inline-row"><button class="ghost" data-place="'+k+'">'+
            '<i style="background:'+(/^#[\da-f]{6}$/i.test(i.color)?i.color:'var(--accent)')+'"></i><span>'+esc(i.name)+'<small>'+esc(i.type)+'</small></span></button>'+
          '<button class="ghost" data-remove="'+k+'" aria-label="Remove '+esc(i.name)+'">'+icon('trash',16)+'</button></div>').join('');
      }).join('')||'<div class="studio-empty">'+icon('layers',24)+'<h3>'+(q?'No matching tools':'No saved tools yet')+'</h3></div>';
    }
    list.onclick=running(async e=>{
      const target=e.target.closest('button');if(!target)return;
      if(target.dataset.place!==undefined){placeTool(items[Number(target.dataset.place)]);return}
      const item=items[Number(target.dataset.remove)];
      if(item&&confirm('Remove “'+item.name+'” from the shared library? Placed drawings will not change.')){
        await api('toolset_remove',{review,tool:item.id});if(valid())openPanel('styles',{refresh:true});
      }
    });
    document.addEventListener('studio-selection',selection);onClose(()=>document.removeEventListener('studio-selection',selection));
    input.oninput=show;show();await selection();
  }};
  return {signoff,styles};
}

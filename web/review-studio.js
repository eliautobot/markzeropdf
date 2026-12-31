/* A single inspector across editable drawings, retained PDF annotations, pins
   and quantities. IDs are used for navigation, not as titles. */
import {workflowPanels,isOpen,overdue,dueLabel} from './review-workflows.js';
const plural=(n,s)=>n+' '+s+(n===1?'':'s');
const cap=s=>s.slice(0,1).toUpperCase()+s.slice(1);
export function reviewTools(host){
  const {api,esc,flash,icon,state:s,current,selected,marks,disposition,showMarkup,running}=host;
  let update=null,defer=0;
  const register={async render({root,valid,onClose}){
    const review=s.review,doc=s.doc;
    root.innerHTML='<div class="inline-row"><button class="primary grow" data-addpin>'+icon('pin',17)+'Pin a comment</button><button data-newmisc aria-label="New comment without a pin" title="New comment without a pin">'+icon('plus',17)+'</button></div>'+
      '<button class="review-alert" data-inbox="review" '+(!s.requestCount?'hidden':'')+'>'+icon('star',16)+'<span>'+(s.requestCount||0)+' agent request'+(s.requestCount===1?'':'s')+'</span></button>'+
      '<div class="review-context"><button data-studio="signoff">'+icon('shield',15)+'Sign-off</button><button data-bulk>'+icon('forms',15)+'Assign</button></div>'+
      '<details class="review-options"><summary>Comment display</summary><div class="inline-row"><button data-expand>Expand</button><button data-collapse>Collapse</button><button data-arrange>Dock</button></div><button data-free>Free float</button> <button data-prev>Previous</button> <button data-next>Next</button></details>'+
      '<input type="search" aria-label="Search all review items" placeholder="Search items, authors, owners…">'+
      '<div class="inline-row"><select aria-label="Review item type" data-type><option value="">All items</option><option value="item">Markups</option><option value="measure">Measurements</option><option value="comment">Comments</option><option value="active">Open comments</option><option value="overdue">Overdue</option><option value="unassigned">Unassigned</option><option value="ai">AI findings</option><option value="retained">Other PDF marks</option></select>'+
      '<select data-range aria-label="Review range"><option value="doc">This PDF</option><option value="page">This page</option><option value="">All documents</option></select></div>'+
      '<div class="bulk-editor" hidden><label>Assign to<input name="owner" list="review-owners" maxlength="250" placeholder="Leave unchanged"></label><label>Due date<input name="due" type="date"></label><label class="check-row"><input type="checkbox" name="all"> All matching comments</label><button class="primary" data-apply>Update selected</button></div><div class="review-sum" role="status">Loading review…</div><div class="review-entries"></div>';
    const list=root.querySelector('.review-entries'),input=root.querySelector('input'),kind=root.querySelector('[data-type]'),scope=root.querySelector('[data-range]');
    if(!doc){scope.value='';root.querySelector('[data-addpin]').disabled=true}
    root.querySelector('[data-addpin]').addEventListener('click',()=>{if(s.mode!=='sheet')host.view('sheet');host.closePanel()});
    let entries=[],stamp=0,view=[],batch=false,version,offset=0,lastView='',filterKey='';
    const limit=90;
    const pages=document.createElement('div');pages.className='review-pagination';pages.hidden=true;
    pages.innerHTML='<button type="button" aria-label="Previous review items">'+icon('left',17)+'</button><output></output><button type="button" aria-label="Next review items">'+icon('right',17)+'</button>';
    list.before(pages);
    pages.onclick=e=>{
      const b=e.target.closest('button');if(!b||b.disabled)return;
      offset=Math.max(0,offset+(b===pages.firstElementChild?-limit:limit));
      display();
      pages.scrollIntoView({block:'nearest'});(b.disabled?(offset?pages.firstElementChild:pages.lastElementChild):b).focus({preventScroll:true});
    };
    const editor=root.querySelector('.bulk-editor'),chosen=new Map(),bulk=root.querySelector('[data-bulk]');
    const all=editor.querySelector('[name=all]'),apply=editor.querySelector('[data-apply]');
    const updateCount=()=>{
      apply.disabled=!chosen.size;
      apply.textContent=chosen.size?'Update '+plural(chosen.size,'comment'):'Select comments';
      all.checked=view.length>0&&view.every(c=>chosen.has(c.id));all.indeterminate=!all.checked&&view.some(c=>chosen.has(c.id));
    };
    bulk.onclick=()=>{
      batch=!batch;chosen.clear();bulk.setAttribute('aria-pressed',String(batch));editor.hidden=!batch;
      if(batch){kind.value='comment';scope.value=''}
      display();
    };
    all.onchange=()=>{for(const m of view)if(all.checked)chosen.set(m.id,m.version);else chosen.delete(m.id);display()};
    apply.onclick=running(async()=>{
      const args={review,items:Array.from(chosen,([id,version])=>({id,version}))};
      for(const key of ['owner','due']){
        const val=editor.querySelector('[name='+key+']').value.trim();
        if(val)args[key]=val;
      }
      if(!args.owner&&!args.due)throw Error('Enter an owner or due date.');
      apply.disabled=true;
      try{
        const result=await api('review_assign',args);
        if(!valid())return;
        flash('Updated '+plural(result.items.length,'comment'));
        bulk.click();await host.sync();if(valid())await load();
      }finally{updateCount()}
    });
    function display(){
      const term=input.value.toLowerCase().trim();
      const currentKey=JSON.stringify([term,kind.value,scope.value,s.doc,scope.value==='page'?s.page:null,batch]);
      if(currentKey!==filterKey){offset=0;filterKey=currentKey}
      lastView=JSON.stringify([s.id,s.page,s.doc,marks.selectedIds()]);
      const rows=entries.filter(m=>(!batch||m.kind==='comment')&&
        (!kind.value||m.kind===kind.value||kind.value==='ai'&&m.ai||kind.value==='active'&&isOpen(m)||kind.value==='overdue'&&overdue(m)||kind.value==='unassigned'&&isOpen(m)&&!m.owner)&&
        (!scope.value||m.doc===s.doc&&(scope.value!=='page'||m.page===s.page))&&
        (!term||[m.id,m.title,m.author,m.subtitle,m.notes,m.owner,m.due,m.type,m.layer,m.reason,...(m.replies||[]).map(r=>[r.text,r.author].join(" "))].join(' ').toLowerCase().includes(term)));
      root.querySelector('.review-sum').textContent=plural(rows.length,'item')+' · '+plural(rows.filter(r=>r.kind==='comment').length,'comment');
      view=rows;updateCount();
      if(offset>=rows.length)offset=Math.max(0,Math.floor((rows.length-1)/limit)*limit);
      pages.hidden=rows.length<=limit;
      pages.firstElementChild.disabled=offset===0;pages.lastElementChild.disabled=offset+limit>=rows.length;
      pages.querySelector('output').textContent=(offset+1)+'–'+Math.min(offset+limit,rows.length)+' of '+rows.length;
      list.replaceChildren();
      if(!rows.length){list.innerHTML='<div class="studio-empty">'+icon('review',24)+'<h3>'+(entries.length?'No matches':'Ready for review')+'</h3><p>'+(entries.length?'Try another filter or range.':'Select a drawing or pin your first comment on the document.')+'</p></div>';return}
      const selectedIds=new Set(marks.selectedIds());
      const fragment=document.createDocumentFragment();
      for(const m of rows.slice(offset,offset+limit)){
        const button=document.createElement('button');button.className='review-entry';
        if(batch)button.setAttribute('aria-pressed',String(chosen.has(m.id)));
        else button.setAttribute('aria-current',String(m.kind==='comment'?m.id===s.id:selectedIds.has(m.id)));
        const location=(scope.value?'':(host.doc(m.doc)?.label||'')+' · ')+(m.page?'Page '+m.page:'Off page');
        const color=/^#[a-f0-9]{6}$/i.test(m.color||'')?m.color:'';
        button.innerHTML='<span class="review-entry-top">'+(color?'<i style="background:'+color+'"></i>':icon(m.ai?'star':m.kind==='comment'?'pin':'document',15))+
          '<span>'+esc(m.subtitle)+'</span><small>'+esc(location)+'</small></span>'+(m.title!==m.subtitle?'<strong>'+esc(m.title)+'</strong>':'')+
          (m.kind==='comment'?'<small>'+esc(m.id)+' · '+esc(m.owner||'Unassigned')+'</small>':m.author?'<small>'+esc(m.author)+'</small>':'')+
          (m.layer?'<small>Layer · '+esc(m.layer)+'</small>':'')+(m.reason?'<small>'+esc(m.reason)+'</small>':'')+
          (m.due&&isOpen(m)?'<small class="'+(overdue(m)?'studio-error':'')+'">'+esc(dueLabel(m))+'</small>':'')+(m.evidence?'<span class="proof-label">'+icon('search',14)+'View evidence</span>':'');
        button.onclick=running(async()=>{
          if(batch){
            if(chosen.has(m.id))chosen.delete(m.id);else chosen.set(m.id,m.version);
            button.setAttribute('aria-pressed',String(chosen.has(m.id)));updateCount();return;
          }
          if(innerWidth<=900)host.closePanel();
          if(m.kind==='comment'){
            host.jump(m.id,true);
            if(m.evidence)await showEvidence(m);
          }else if(m.kind==='retained'){
            await host.navigate({review,doc:m.doc,page:m.page,mode:'sheet'});
            flash((m.reason||'Read-only annotation')+'. Preserved in the PDF.');
          }else{
            showMarkup(m.doc,m.page,m.id);
            host.setMode('markup',{group:m.kind==='measure'?'measure':'markup',quiet:true});
          }
        });
        if(m.replies?.length&&!batch){
          const group=document.createElement('div'),thread=document.createElement('details');
          group.className='review-thread';
          thread.innerHTML='<summary>'+m.replies.length+(m.replies.length===1?' reply':' replies')+' in the PDF</summary>';
          for(const r of m.replies){
            const row=document.createElement('div');
            row.style.marginInlineStart=Math.min(3,Math.max(0,r.depth-1))*10+'px';
            const sender=document.createElement('strong'),reply=document.createElement('p');
            sender.textContent=r.author||'Reviewer';reply.textContent=r.text;
            row.append(sender,reply);thread.append(row);
          }
          if(term&&m.replies.some(r=>[r.text,r.author].join(' ').toLowerCase().includes(term)))thread.open=true;
          group.append(button,thread);fragment.append(group);
        }else fragment.append(button);
      }
      list.append(fragment);
    }
    async function load(){
      const here=++stamp,seq=s.revision;
      const rows=await api('review_items',{review});
      if(!valid()||here!==stamp)return;
      version=seq;entries=rows.items;
      display();
    }
    update=()=>{
      if(version!==s.revision)return load().catch(e=>{if(valid())flash(e.message)});
      if(lastView!==JSON.stringify([s.id,s.page,s.doc,marks.selectedIds()]))display();
    };
    input.oninput=kind.onchange=scope.onchange=display;
    onClose(()=>{update=null;clearTimeout(defer)});
    await load();
  }};
  async function showEvidence(m){
    const at={review:s.review,id:m.doc,page:m.page};
    const x=m.x??.5,y=m.y??.5;
    const crop=[Math.max(0,x-.22),Math.max(0,y-.2),Math.min(1,x+.22),Math.min(1,y+.2)];
    const proof=await api('source_read',{...at,crop,markups:m.evidence.edition!=='source'});
    const stale=!!m.evidence.revision&&proof.revision!==m.evidence.revision;
    const point='left:'+((x-crop[0])/(crop[2]-crop[0])*100)+'%;top:'+((y-crop[1])/(crop[3]-crop[1])*100)+'%';
    host.modal('Finding evidence','<div class="proof-card"><b>'+esc(proof.name)+' · Page '+m.page+'</b>'+
      '<p class="'+(stale?'studio-error':'hint')+'">'+(stale?'This drawing has changed. Check the current location before accepting.':(proof.edition==='source'?'Original source annotations':'Current review'))+'</p>'+
      '<div class="pin-proof"><img src="'+esc(proof.image)+'" alt="Location on source PDF">'+(stale?'':'<span style="'+point+'"></span>')+'</div>'+
      '<p>'+esc(m.title)+'</p></div>');
  }
  const takeoff={async render({root,valid}){
    const a=selected();
    const data=await api('takeoff_summary',{review:a.review,doc:a.id});
    if(!valid())return;
    const scaleMissing=data.rows.filter(row=>row.scaled===false);
    root.innerHTML='<p>Quantities from saved measurements. Totals combine calibrated quantities by label and unit. Counts need no scale.</p>'+
      '<button class="primary" data-studio="measure">'+icon('measure')+'Measure on sheet</button>'+
      (scaleMissing.length?'<p class="studio-error">Check the sheet scale for '+plural(scaleMissing.length,'item')+'.</p>':'')+
      (data.totals.length?'<h3>Totals</h3>'+data.totals.map(t=>'<div class="quantity"><span>'+esc(t.label||cap(t.kind||t.type||'Total'))+'</span><b>'+esc(t.display||t.text||[t.value,t.unit].join(' '))+'</b></div>').join(''):'')+
      (data.rows.length?'<h3>Measurements</h3>'+data.rows.map((r,i)=>'<button class="quantity ghost" data-row="'+i+'"><span>p. '+r.page+' · '+esc(r.label||cap(r.type))+'</span><b>'+esc(r.display||r.text||[r.value,r.unit].join(' '))+'</b></button>').join('')+
      '<button data-takeoff-export>'+icon('download')+'Export Excel workbook</button>':'<p>No measurements yet. Set a scale, then measure a length, area or count.</p>');
    root.onclick=e=>{
      const b=e.target.closest('button');if(!b)return;
      if(b.dataset.row!==undefined){const r=data.rows[Number(b.dataset.row)];host.closePanel();showMarkup(r.doc,r.page,r.id);host.setMode('markup',{group:'measure'})}
      if(b.hasAttribute('data-takeoff-export'))host.fetchDownload(data.download,'Quantity takeoff.xlsx');
    };
  }};
  return {panels:{register,takeoff,...workflowPanels(host)},refresh(){if(update){clearTimeout(defer);defer=setTimeout(update,130)}}};
}

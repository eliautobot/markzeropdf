import {rememberFile,recallFile} from './save-pdf.js';
import {icon} from './icons.js';
import {libraryStart,dueDate,personalPins} from './library.js';
const HOME='*home';
const $=id=>document.getElementById(id);
// What is chosen on the left when it is not a project: the PDFs that were opened on their own. No project ID can look like this.
export const PDFS='*pdfs';
const isPdf=file=>/\.pdf$/i.test(file.name)||file.type==='application/pdf';
export function portfolioUI({api,esc,modal,notify,openReview,assist,selectProject,changed,fileLimit,setMode,placeNotice}){
  const host=$('portfolio'),pins=personalPins(esc,notify);let intent='';
  let data={projects:[],reviews:[]},project='',documents='',files=[],search='',epoch=0,fingerprint='',opening='';
  const selected=()=>data.projects.find(x=>x.id===project);
  const reviews=()=>data.reviews.filter(x=>x.project===project);
  const alone=()=>data.reviews.filter(x=>!x.project).sort((a,b)=>b.opened.localeCompare(a.opened));     // the one opened last comes first
  const count=(n,one,many)=>n?n+' '+(n===1?one:many):'';
  const atHome=()=>document.body.classList.contains('home-open');
  // The file chooser lives outside the list, which is drawn again whenever something changes.
  const picker=Object.assign(document.createElement('input'),{type:'file',accept:'application/pdf,.pdf',id:'open-pdf-file',hidden:true});
  picker.setAttribute('aria-label','PDF to open');document.body.append(picker);
  picker.onchange=()=>{const file=picker.files[0];picker.value='';if(file)openPdf(file)};
  // Open a PDF on its own, without a project: hand it to the service and show it with the tools. handle is the file
  // itself where the browser gives it, which Save then writes the markups back into.
  // A file picker can return before the previous dialog's close event fires.
  // Serialize whole requests, preserving each requested mode and file handle.
  let intake=Promise.resolve();
  function openPdf(file,handle){
    const mode=intent;intent='';
    const request=intake.then(()=>openOne(file,handle,mode));
    intake=request.catch(()=>{});
    return request;
  }
  async function openOne(file,handle,mode){
    try{
      if(!isPdf(file))throw new Error(file.name+' is not a PDF.');
      const limit=fileLimit();
      if(limit&&file.size>limit)throw new Error(file.name+' is '+Math.round(file.size/1048576)+' MB. MarkZeroPDF opens PDFs of up to '+Math.floor(limit/1048576)+' MB.');
      opening=file.name;render();
      // Do not equate matching filenames or bytes with the same file. Only the
      // platform can confirm identity; without it the user gets an explicit choice.
      const content=await fileBase64(file);
      let resume='';
      if(globalThis.crypto?.subtle){
        const hash=await crypto.subtle.digest('SHA-256',await file.arrayBuffer());
        const sha256=Array.from(new Uint8Array(hash),v=>v.toString(16).padStart(2,'0')).join('');
        const matches=await api('pdf_matches',{sha256});
        for(const match of matches){
          const old=handle?.isSameEntry && await recallFile(match.review,match.source);
          if(old && await handle.isSameEntry(old).catch(()=>false)){resume=match.review;break}
        }
        if(matches.length && !resume){
          const choice=await chooseCopy(file.name,matches);
          if(choice===null)return;
          if(choice){await openReview('',choice);if(mode)setMode(mode);return}
        }
      }
      const made=await api('pdf_open',{name:file.name,content,...(resume?{resume}:{})});
      if(handle)await rememberFile(made.review,made.source,handle);
      await openReview('',made.review);if(mode)setMode(mode)
    }catch(err){modal('Open PDF','<p>'+esc(err.message)+'</p>')}
    finally{opening='';render()}
  }
  function chooseCopy(name,matches){
    return new Promise(resolve=>{
      const dialog=document.createElement('dialog');
      dialog.className='studio-dialog copy-choice';
      dialog.setAttribute('aria-labelledby','copy-choice-title');
      dialog.innerHTML='<form method="dialog"><div class="eyebrow">Matching PDF</div><h2 id="copy-choice-title">Keep this copy separate?</h2>'+
        '<p><strong>'+esc(name)+'</strong> matches a file you’ve seen before. A new copy keeps client notes, history and save locations separate.</p>'+
        '<button value="new" class="primary" autofocus>Open a separate copy</button><h3>Or resume an existing review</h3>'+
        '<p>Resume keeps the original save location. Use Save as to change it.</p><div class="copy-options">'+
        matches.map((m,i)=>'<button value="resume-'+i+'"><strong>'+esc(m.name)+'</strong><small>'+[count(m.pages,'page','pages'),count(m.markups,'markup','markups'),count(m.comments,'comment','comments'),m.updated?esc(new Date(m.updated).toLocaleString()):''].filter(Boolean).join(' · ')+'</small></button>').join('')+
        '</div><button value="cancel">Cancel</button></form>';
      document.body.append(dialog);
      dialog.onclose=()=>{const v=dialog.returnValue;dialog.remove();resolve(v==='new'?'':v.startsWith('resume-')?matches[Number(v.slice(7))].review:null)};
      dialog.showModal();
    });
  }
  async function choosePdf(){
    // The browser's own file chooser keeps hold of the file, so Save can change it later. Without one, the plain chooser.
    if(typeof window.showOpenFilePicker!=='function'){picker.click();return}
    let handle;
    try{[handle]=await window.showOpenFilePicker({id:'markzeropdf-open',types:[{description:'PDF document',accept:{'application/pdf':['.pdf']}}]})}
    catch(e){if(e.name!=='AbortError')picker.click();return}
    openPdf(await handle.getFile(),handle)
  }
  function pdfSection(pdfs){
    return '<div class="crumb">Library</div><div class="project-heading"><h1>My PDFs</h1></div>'+
      '<p class="project-description pdf-note">Edits are kept locally. Save writes your current markups and page changes to a PDF. Use Save as for a separate file.</p>'+
      '<div class="section-title"><h2>Opened PDFs</h2><div><button class="primary" data-open-pdf'+(opening?' disabled':'')+'>＋ Open PDF</button></div></div>'+
      '<div class="review-list">'+(pdfs.map(r=>{
        const held=[count(r.markups,'markup','markups'),count(Object.values(r.states).reduce((a,b)=>a+b,0),'comment','comments')].filter(Boolean).join(' · ')||'Nothing drawn yet';
        const day=r.opened?new Date(r.opened).toLocaleDateString(undefined,{year:'numeric',month:'short',day:'numeric'}):'';
        return '<div class="review-row pdf-row"><div><button class="review-name" data-open-alone="'+esc(r.id)+'">'+esc(r.name)+'</button><small>'+count(r.pages,'page','pages')+(day?' · opened '+esc(day):'')+'</small></div><small class="pdf-held">'+held+'</small><div class="row-actions">'+pins.button('r:'+r.id,r.name)+'<button data-delete-review="'+esc(r.id)+'" aria-label="Delete '+esc(r.name)+'">Delete</button></div></div>'
      }).join('')||'<p class="home-empty">No PDFs here yet. Choose Open PDF, or drop a PDF on this page.</p>')+'</div>'
  }
  const stat=(v,t)=>'<div class="metric"><strong>'+v+'</strong><span>'+esc(t)+'</span></div>';
  function projectInformation(p){
    const fields=[['Project number','number'],['Client','client'],['Project lead','lead'],['Review instructions','instructions']].filter(([,k])=>p.details[k]);
    return fields.length?'<dl class="project-info">'+fields.map(([label,k])=>'<div><dt>'+label+'</dt><dd>'+esc(p.details[k])+'</dd></div>').join('')+'</dl>':'<button class="add-details" data-edit-project>Add project details</button>'
  }
  function render(){
    const p=selected(),rs=reviews(),pdfs=alone(),states=rs.reduce((a,r)=>{for(const [k,n] of Object.entries(r.states))a[k]=(a[k]||0)+n;return a},{});
    host.innerHTML='<aside class="project-list"><button class="home-rail" data-project-key="'+HOME+'" aria-current="'+(project===HOME)+'">'+icon('home',18)+'Home</button><button class="open-pdf" data-open-pdf'+(opening?' disabled':'')+' title="Open a PDF on its own, without a project">'+icon('plus',18)+(opening?'Opening '+esc(opening)+'…':'Open PDF')+'</button>'+
      (pdfs.length||project===PDFS?'<div class="project-links pdf-links"><button data-project-key="'+PDFS+'" aria-current="'+(project===PDFS)+'"><b>'+icon('document',18)+'My PDFs</b><small>'+pdfs.length+(pdfs.length===1?' PDF':' PDFs')+'</small></button></div>':'')+
      '<div class="rail-heading"><h2>Projects</h2><button data-new-project aria-label="New project" title="New project">＋</button></div><input id="project-search" aria-label="Search projects" type="search" placeholder="Find a project" value="'+esc(search)+'"><div class="project-links" data-projects></div></aside><section class="project-detail">'+
      (project===PDFS?pdfSection(pdfs):
       !p?libraryStart(data,esc,opening,pins):
      '<div class="crumb">Projects'+(p.details.number?' / '+esc(p.details.number):'')+'</div><div class="project-heading"><h1>'+esc(p.name)+'</h1><div class="heading-actions">'+pins.button('p:'+p.id,p.name)+'<button data-edit-project>Edit project</button><button data-delete-project>Delete project</button></div></div>'+
      (p.details.description?'<p class="project-description">'+esc(p.details.description)+'</p>':'')+
      '<div class="metrics">'+stat(rs.length,'Reviews')+stat(rs.reduce((a,r)=>a+r.documents,0),'Documents')+stat(Object.entries(states).reduce((a,[k,v])=>a+(k==='closed'||k==='disagreed'?0:v),0),'Open comments')+stat(states.needs_input||0,'Awaiting input')+'</div>'+
      '<div class="section-title"><h2>Submittal reviews</h2><div>'+(rs.length>1?'<button data-carry>Carry forward</button> ':'')+'<button class="primary" data-new-review>＋ New review</button></div></div>'+
      '<div class="review-list">'+(rs.map(r=>{
        const n=Object.values(r.states).reduce((a,b)=>a+b,0),done=(r.states.closed||0)+(r.states.disagreed||0);
        return '<div class="review-row"><div><button class="review-name" data-open="'+esc(r.id)+'">'+esc(r.name)+'</button><small>'+[esc(r.details.stage),dueDate(r.details.due,!!n&&done===n,esc),esc(r.details.lead)].filter(Boolean).join(' · ')+'</small></div><div class="progress-cell"><progress max="'+(n||1)+'" value="'+done+'"></progress><small>'+(n?done+' of '+n+' resolved':'No comments yet')+'</small></div><button data-docs="'+esc(r.id)+'" aria-expanded="'+(documents===r.id)+'">'+r.documents+' document'+(r.documents===1?'':'s')+'</button><div class="row-actions">'+pins.button('r:'+r.id,r.name)+'<button data-edit-review="'+esc(r.id)+'" aria-label="Edit '+esc(r.name)+'">Edit</button><button data-delete-review="'+esc(r.id)+'" aria-label="Delete '+esc(r.name)+'">Delete</button></div></div>'+
        (documents===r.id?'<div class="document-list"><div class="section-title"><h3>Documents</h3><label class="file-button">Upload file<input data-upload type="file"></label></div>'+files.map(f=>'<div class="document-row" data-source-id="'+esc(f.id)+'"><div><b>'+esc(f.label||f.name)+'</b><small>'+esc(f.name)+(f.pages.length?' · '+f.pages.length+' pages':'')+'</small></div>'+(f.pages.length?'<button data-sheet="'+esc(f.id)+'">Open</button><button data-scan="'+esc(f.id)+'">Scan with AI</button>':'<a target="_blank" rel="noopener" href="/file/'+encodeURIComponent(r.id)+'/'+encodeURIComponent(f.id)+'">Open</a>')+'</div>').join('')+(!files.length?'<p>No documents yet.</p>':'')+'</div>':'')
      }).join('')||'<p class="home-empty">Add the first review to begin collecting documents and comments.</p>')+'</div>'+
      '<div class="section-title details-title"><h2>Project information</h2></div>'+projectInformation(p))+'</section>';
    function filter(){
      const list=data.projects.filter(x=>(x.name+' '+(x.details.number||'')).toLowerCase().includes(search.toLowerCase()));
      host.querySelector('[data-projects]').innerHTML=list.map(x=>{const n=data.reviews.filter(r=>r.project===x.id).length;return '<button data-project-key="'+esc(x.id)+'" aria-current="'+(x.id===project)+'"><b>'+esc(x.name)+'</b><small>'+n+(n===1?' review':' reviews')+'</small></button>'}).join('')||'<p>'+(data.projects.length?'No matching projects.':'No projects yet.')+'</p>';
    }
    filter();$('project-search').oninput=e=>{search=e.target.value;filter()};
    placeNotice();
  }
  async function refresh(prefer){
    const n=++epoch;const next=await api('workspace_overview');if(n!==epoch)return;
    for(const r of next.reviews)r.project=r.project||'';       // a PDF opened on its own belongs to no project
    data=next;const want=prefer||project;
    project=want===HOME||!want?HOME:want===PDFS?PDFS:data.projects.find(p=>p.id===want)?.id||HOME;
    if(documents&&!reviews().some(r=>r.id===documents)){documents='';files=[]}
    if(documents){const rows=await api('sources_list',{review:documents});if(n!==epoch)return;files=rows}
    const nextKey=JSON.stringify([data,project,documents,files]);if(nextKey!==fingerprint){fingerprint=nextKey;render()}
    else placeNotice();
  }
  function form(kind,record){
    const fields=kind==='project'?[['number','Project number'],['client','Client'],['lead','Project lead'],['description','Description'],['instructions','Review instructions']]:
      [['stage','Submittal stage'],['due','Due date'],['lead','Review lead'],['description','Scope'],['instructions','Review instructions']];
    modal((record?'Edit ':'New ')+kind,'<form id="details-form"><label class="field">Name<input name="name" required maxlength="220" value="'+esc(record?.name||'')+'" autofocus></label>'+
      fields.map(([k,title])=>'<label class="field">'+title+(k==='description'||k==='instructions'?'<textarea name="'+k+'" maxlength="12000">'+esc(record?.details[k]||'')+'</textarea>':'<input name="'+k+'" type="'+(k==='due'?'date':'text')+'" maxlength="250" value="'+esc(record?.details[k]||'')+'">')+'</label>').join('')+
      '<p class="err" role="status"></p><button class="primary" type="submit">'+(record?'Save changes':'Create '+kind)+'</button></form>');
    $('details-form').onsubmit=async e=>{
      e.preventDefault();const form=e.currentTarget,btn=form.querySelector('button');btn.disabled=true;
      try{
        const input=Object.fromEntries(new FormData(form)),name=input.name;delete input.name;
        let id=record?.id;
        if(!record){const args={name,details:input};if(kind==='review')args.project=project;id=(await api(kind+'_create',args)).id}
        else await api(kind+'_update',{[kind==='review'?'review':'id']:id,version:record.version,name,details:input});
        $('modal').close();await refresh(kind==='project'?id:project);await changed();
      }catch(err){form.querySelector('.err').textContent=err.message}finally{btn.disabled=false}
    }
  }
  async function remove(kind,id){
    await refresh();                       // count what is there now, and learn of a deletion made somewhere else
    const record=(kind==='project'?data.projects:data.reviews).find(x=>x.id===id);
    if(!record)return;
    const pdf=kind==='review'&&!record.project,what=pdf?'PDF':kind;      // a PDF opened on its own is its one document
    const rs=kind==='project'?data.reviews.filter(r=>r.project===id):[record];
    const held=[pdf?'':count(rs.reduce((a,r)=>a+r.documents,0),'document','documents'),
      count(rs.reduce((a,r)=>a+Object.values(r.states).reduce((b,n)=>b+n,0),0),'comment','comments'),
      count(rs.reduce((a,r)=>a+r.markups,0),'markup or measurement','markups and measurements')].filter(Boolean);
    const list=held.length>1?held.slice(0,-1).join(', ')+' and '+held.at(-1):held[0]||'';
    const inside=kind==='review'?list:rs.length?count(rs.length,'review','reviews')+(list?' with '+list:''):'';
    // Nothing brings a deleted project or review back, so one that holds records asks for a second, deliberate step.
    modal('Delete this '+what,'<form id="delete-form" class="confirm-delete"><p>Delete <b>'+esc(record.name)+'</b>'+(pdf?' from MarkZeroPDF':'')+' for good?</p><p class="muted">'+
      (inside?'It holds '+inside+'. '+(pdf?'What was drawn and written on it here is deleted with it':'Everything in it is deleted with the '+kind)+', including hand-off chats and history. ':
        kind==='project'?'It has no reviews. ':pdf?'Nothing was drawn or written on it here. ':'It has no documents, comments or markups. ')+
      (pdf?'The PDF file on your computer is not touched. ':'')+'This cannot be undone.</p>'+
      (inside?'<label class="check-line"><input type="checkbox" name="sure"> I understand that this cannot be undone</label>':'')+
      '<div class="actions"><button name="go"'+(inside?' disabled':'')+'>Delete the '+what+'</button><button type="button" name="keep" class="primary" autofocus>Keep it</button></div><p class="err" role="status"></p></form>');
    const form=$('delete-form'),go=form.elements.go,sure=form.elements.sure;
    if(sure)sure.onchange=()=>{go.disabled=!sure.checked};
    form.elements.keep.onclick=()=>$('modal').close();
    form.onsubmit=async e=>{
      e.preventDefault();if(sure&&!sure.checked)return;go.disabled=true;
      try{
        await api(kind+'_delete',{[kind==='project'?'id':'review']:id,contents:true});
        $('modal').close();await refresh();await changed();notify('Deleted '+record.name)
      }catch(err){
        if(err.status===404){$('modal').close();await refresh();await changed();return}    // someone else deleted it first
        form.querySelector('.err').textContent=err.message;go.disabled=false
      }
    }
  }
  function carry(){
    const rs=reviews(),options=rs.map(r=>'<option value="'+esc(r.id)+'">'+esc(r.name)+'</option>').join('');
    modal('Carry forward open comments','<form id="carry-form"><label class="field">From review<select name="source">'+options+'</select></label><label class="field">Into review<select name="target">'+options+'</select></label><p>Pins carry over when the destination contains the identical source revision. Other items keep their original reference for placement on the revised sheet.</p><div data-preview></div><button class="primary">Preview comments</button></form>');
    const form=$('carry-form'),btn=form.querySelector('button'),preview=form.querySelector('[data-preview]');form.elements.target.selectedIndex=rs.length-1;let stamp='';
    form.onchange=()=>{stamp='';preview.replaceChildren();btn.textContent='Preview comments';btn.disabled=false};
    form.onsubmit=async e=>{e.preventDefault();btn.disabled=true;try{
      const p={review:form.elements.target.value,from_review:form.elements.source.value,dry_run:!stamp};
      if(stamp)p.expected=stamp;
      const result=await api('carry_forward',p);
      if(stamp){$('modal').close();await refresh();await changed();return}
      stamp=result.stamp;preview.innerHTML=result.items.map(i=>'<p><b>'+esc(i.original)+'</b> · '+esc(i.text)+(i.page?' · p. '+i.page:' · needs placement')+'</p>').join('')||'<p>No new open comments to carry forward.</p>';
      btn.textContent='Carry forward '+result.items.length+' comments';btn.disabled=!result.items.length;
    }catch(err){preview.textContent=err.message;stamp='';btn.textContent='Preview comments';btn.disabled=false}}
  }
  host.onclick=async e=>{
    const b=e.target.closest('button');if(!b)return;const a=b.dataset;
    try{
      if(a.pinEntry){
        const live=new Set([...data.projects.map(p=>'p:'+p.id),...data.reviews.map(r=>'r:'+r.id)]);
        if(!live.has(a.pinEntry))return;
        const area=host.querySelector('.project-detail'),offset=area?.scrollTop;
        pins.toggle(a.pinEntry,live);render();
        const next=host.querySelector('.project-detail');if(next)next.scrollTop=offset||0;
        const focus=[...host.querySelectorAll('[data-pin-entry]')].find(el=>el.dataset.pinEntry===a.pinEntry);
        focus?.focus({preventScroll:true});
      }
      else if('newProject'in a)form('project');
      else if('carry'in a)carry();
      else if('newReview'in a)form('review');
      else if('editProject'in a)form('project',selected());
      else if('deleteProject'in a)await remove('project',project);
      else if(a.deleteReview)await remove('review',a.deleteReview);
      else if(a.editReview)form('review',reviews().find(r=>r.id===a.editReview));
      else if('openPdf'in a){intent=a.intent||'';choosePdf()}
      else if(a.recent){const r=data.reviews.find(r=>r.id===a.recent);if(r)await openReview(r.project,r.id)}
      else if(a.openAlone)await openReview('',a.openAlone);
      else if(a.projectKey){documents='';files=[];if(![PDFS,HOME].includes(a.projectKey))selectProject(a.projectKey);await refresh(a.projectKey)}
      else if(a.open)await openReview(project,a.open);
      else if(a.docs){documents=a.docs===documents?'':a.docs;await refresh()}
      else if(a.sheet)await openReview(project,documents,a.sheet);
      else if(a.scan){await assist('Scan the PDF for reviewer markups and place a pin at each marked location.',{project,review:documents,doc:a.scan,page:1})}
    }catch(err){
      modal('Workspace', '<p>'+esc(err.message)+'</p>');
      if(err.status===404)refresh().catch(()=>{})     // what was clicked has been deleted somewhere else: show what is left
    }
  };
  host.onchange=async e=>{
    if(!e.target.matches('[data-upload]')||!e.target.files[0])return;
    const f=e.target.files[0],review=documents;e.target.disabled=true;
    try{await api('source_add',{review,name:f.name,content:await fileBase64(f)});await refresh();await changed()}
    catch(err){modal('Upload file','<p>'+esc(err.message)+'</p>')}
  };
  // A file dropped on a page is opened by the browser in place of the app, unless the page takes it. On this
  // screen a dropped PDF is opened on its own. Elsewhere a drop that nothing else took does nothing.
  const carriesFiles=e=>[...(e.dataTransfer?.types||[])].includes('Files')&&!e.target.matches?.('input[type=file]');
  window.addEventListener('dragover',e=>{
    if(e.defaultPrevented||!carriesFiles(e))return;
    e.preventDefault();e.dataTransfer.dropEffect=atHome()&&!$('modal').open&&!opening?'copy':'none'
  });
  window.addEventListener('drop',e=>{
    if(e.defaultPrevented||!carriesFiles(e))return;
    e.preventDefault();
    if(!atHome()||$('modal').open)return;
    // The file itself is asked for while the drop lasts; the browser gives it only then.
    const item=[...e.dataTransfer.items].find(i=>i.kind==='file'&&isPdf(i.getAsFile()||{name:''}));
    const handle=item?.getAsFileSystemHandle?.()?.catch(()=>null);
    const file=item?.getAsFile()||[...e.dataTransfer.files].find(isPdf);
    if(file)Promise.resolve(handle).then(h=>openPdf(file,h?.kind==='file'?h:null));else modal('Open PDF','<p>Drop a PDF file here to open it.</p>')
  });
  const update=()=>{if(atHome()&&!document.hidden&&!$('modal').open)refresh().catch(()=>{})};
  window.addEventListener('focus',update);setInterval(update,12000);
  return {refresh,openPdf,choosePdf,directory:()=>data,openReview,async showDocuments(p,r){document.body.classList.add('home-open');documents=r;await refresh(p)},context:()=>({project:[PDFS,HOME].includes(project)?'':project,review:documents||'',mode:'projects'}),async show(p){document.body.classList.add('home-open');await refresh(p)},hide(){document.body.classList.remove('home-open');placeNotice()}};
}
export async function fileBase64(file){
  return new Promise((resolve,reject)=>{const r=new FileReader();r.onload=()=>resolve(String(r.result).split(',')[1]);r.onerror=()=>reject(new Error('Could not read file.'));r.readAsDataURL(file)})
}


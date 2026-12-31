/* Local PDF actions. No UI-only edits: every committed change is a service
   operation, validated against the version used to build the form. */
const $=id=>document.getElementById(id);
function readPages(s,n){
  const pages=[];
  for(const item of s.split(',')){
    const part=item.trim().match(/^(\d+)(?:\s*[-–]\s*(\d+))?$/);
    if(!part)throw Error('Use page numbers or ranges, such as 1, 3–5.');
    const a=Number(part[1]),b=Number(part[2]||a);
    if(a<1||a>b||b>n)throw Error('Choose pages from 1 to '+n+'.');
    for(let j=a;j<=b;j++)if(!pages.includes(j))pages.push(j);
  }
  return pages;
}
const bytes=n=>new Intl.NumberFormat(undefined,{maximumFractionDigits:1}).format(n>1048576?n/1048576:n/1024)+(n>1048576?' MB':' KB');
export function pdfActions(host){
  const {api,current,state:s,icon,esc,flash,selected,changedPDF,closePanel,running,modal,closeModal}=host;
  const pageRange=(pdf,all=false)=>'<label>Pages<input name="pages" autocomplete="off" value="'+(all&&pdf.pages.length>1?'1–'+pdf.pages.length:pdf.page)+'"></label><p class="hint">Enter pages or ranges, for example 1, 3–5.</p>';
  async function guarded(root,task){
    if(root.hasAttribute('data-working'))return;
    const button=root.querySelector('button[type=submit],button.primary'),label=button?.innerHTML;
    root.setAttribute('data-working','');root.querySelector('.studio-error')?.remove();
    if(button){button.disabled=true;button.textContent='Working…'}
    try{await task()}
    catch(e){
      const status=document.createElement('p');status.className='studio-error';status.setAttribute('role','alert');status.textContent=e.message;
      if(root.isConnected)root.append(status);else flash(e.message);
    }finally{
      root.removeAttribute('data-working');
      if(button){button.disabled=false;button.innerHTML=label}
    }
  }
  function edit(info,description,op,fields,params){
    return {info,async render({root,valid}){
      const pdf=current(),at=selected();
      const {revision}=await api('document_state',at);if(!valid())return;
      root.innerHTML='<p>'+description+'</p><form class="tool-form">'+fields(pdf)+'<button type="submit" class="primary">'+icon(info[0],17)+info[1]+'</button></form>'+
        '<p>'+icon('shield',15)+' Updates the local workspace. Undo is available before and after saving.</p>';
      root.querySelector('form').onsubmit=e=>{
        e.preventDefault();const form=e.currentTarget;
        guarded(root,async()=>{
          const result=await api(op,{...at,expected:revision,...params(form,pdf)});
          if(!valid()||at.review!==s.review||at.id!==s.doc){flash('The change was saved to '+pdf.label+'.');return}
          if(result.changed){closePanel();await changedPDF(result)}
          flash(op==='pdf_compress'&&result.changed?'Compressed · '+bytes(result.previous_size)+' → '+bytes(result.size):result.text);
        });
      };
    }};
  }
  const rotate=edit(['rotate','Rotate pages'],'Turn pages and keep pins, measurements and editable markups in place.','pdf_rotate',
    pdf=>pageRange(pdf)+'<label>Direction<select name="angle"><option value="90">Clockwise 90°</option><option value="270">Counterclockwise 90°</option><option value="180">Half turn 180°</option></select></label>',
    (form,pdf)=>({degrees:Number(form.elements.angle.value),pages:readPages(form.elements.pages.value,pdf.pages.length)}));
  const compress=edit(['layers','Compress PDF'],'Remove unused objects and compress streams without reducing image quality. If the original is smaller, it stays unchanged.','pdf_compress',()=>'',()=>({}));
  const ocr=edit(['scan','Recognize text'],'Add a searchable English text layer to scanned pages. Runs on this device and skips pages that already have text. Check the results before relying on them.','pdf_ocr',pdf=>pageRange(pdf,true),
    (form,pdf)=>({pages:readPages(form.elements.pages.value,pdf.pages.length)}));
  const merge={info:['plus','Merge PDFs'],render({root}){
    const pdf=current();
    root.innerHTML='<p>Insert documents into '+esc(pdf.label)+' in the order shown. Each insertion can be undone.</p>'+
      '<form class="tool-form"><label>Insert before<select name="at">'+pdf.pages.map((_,i)=>'<option value="'+(i+1)+'">Page '+(i+1)+'</option>').join('')+
      '<option value="'+(pdf.pages.length+1)+'" selected>End of document</option></select></label>'+
      '<label>Choose PDFs<input type="file" name="files" multiple accept=".pdf,application/pdf" required></label>'+
      '<div class="merge-order"></div><button class="primary" type="submit">Merge PDFs</button></form>';
    const form=root.querySelector('form'),list=root.querySelector('.merge-order');
    let files=[];
    const render=()=>list.innerHTML=files.map((f,i)=>'<div class="inline-row"><span class="grow">'+esc(f.name)+'</span><button type="button" data-up="'+i+'" aria-label="Move '+esc(f.name)+' up" '+(!i?'disabled':'')+'>'+icon('up',16)+'</button></div>').join('');
    form.elements.files.onchange=e=>{files=[...e.target.files];render()};
    list.onclick=e=>{const b=e.target.closest('button');if(!b)return;const i=Number(b.dataset.up);[files[i-1],files[i]]=[files[i],files[i-1]];render()};
    form.onsubmit=e=>{e.preventDefault();guarded(root,async()=>{const at=Number(form.elements.at.value);closePanel();await host.chooseFiles(files,at)})};
  }};
  const forms={info:['forms','Fill form'],async render({root,valid,onClose}){
    const at=selected(),data=await api('pdf_form_fields',at);if(!valid())return;
    const saved=host.formDraft(at);
    if(saved&&saved.revision!==data.revision){
      root.innerHTML='<div class="studio-error" role="alert">The PDF changed. These draft values have not been applied. Copy any you need, then reopen the current fields.</div>'+
        '<dl class="old-form">'+[...saved.values].map(([i,row])=>'<dt>'+esc(saved.labels[i])+'</dt><dd>'+esc(String(row.value))+'</dd>').join('')+'</dl>'+
        '<button class="primary" data-discard>Discard draft &amp; reload fields</button>';
      root.querySelector('button').onclick=()=>{host.setFormDraft(at,null);host.openPanel('forms',{refresh:true})};
      return;
    }
    if(!data.fields.length){root.innerHTML='<p>This file has no interactive form fields. You can still place a text box or draw your signature.</p>'+host.button('markup','Mark up','markup')+host.button('signature','Sign by hand','sign');return}
    root.innerHTML='<p>'+data.fields.length+' form field'+(data.fields.length===1?'':'s')+(data.signed?' · Signed PDF. Editing is disabled.':'. Changes stay local until you save the PDF.')+'</p>'+
      '<form class="tool-form"><div class="form-fields"></div><div class="form-reminder" hidden><p role="status">Draft in this tab only. Apply to include these values in the PDF.</p><button type="button" class="ghost" data-discard>Discard draft</button></div><button class="primary" type="submit" disabled>Apply field changes</button></form>';
    const form=root.querySelector('form'),fields=root.querySelector('.form-fields'),pending=new Map(saved?.values||[]);
    const controls=[],labels=data.fields.map(f=>f.label||f.name);
    const refreshDraft=()=>{
      form.querySelector('.primary').disabled=!pending.size;
      form.querySelector('.form-reminder').hidden=!pending.size;
    };
    form.querySelector('[data-discard]').onclick=()=>{
      if(!confirm('Discard the unapplied values in this form?'))return;
      host.setFormDraft(at,null);host.openPanel('forms',{refresh:true});
    };
    refreshDraft();
    for(const [i,f] of data.fields.entries()){
      const field=document.createElement('div'),label=esc(f.label||f.name),binary=['checkbox','radio'].includes(f.type);
      const control=binary?'<input id="fill-'+i+'" type="'+f.type+'" name="group-'+esc(f.name)+'" '+(f.value?'checked':'')+'>':
        ['combo','list'].includes(f.type)?'<select id="fill-'+i+'"><option value="">Choose…</option>'+f.choices.map(c=>'<option '+(c===f.value?'selected':'')+'>'+esc(c)+'</option>').join('')+'</select>':
        '<input id="fill-'+i+'" type="text" value="'+esc(f.private?'Protected':f.type==='signature'?'Digital signature':f.value||'')+'" '+(f.max_length?'maxlength="'+f.max_length+'"':'')+'>';
      field.innerHTML='<div class="field-top"><label for="fill-'+i+'">'+label+(f.required?' *':'')+'</label><button class="ghost" type="button" title="Show on page '+f.page+'">p. '+f.page+' '+icon('right',13)+'</button></div>'+control;
      const input=field.querySelector('input,select');
      input.disabled=!f.editable;controls.push(input);
      if(pending.has(i)){
        if(binary)input.checked=pending.get(i).value;
        else input.value=pending.get(i).value;
      }
      input.oninput=()=>{
        if(f.type==='radio')for(const [j,r] of data.fields.entries())if(r.type==='radio'&&r.name===f.name)pending.delete(j);
        const value=binary?input.checked:input.value;
        if(value===f.value)pending.delete(i);else pending.set(i,{page:f.page,ref:f.ref,value});
        refreshDraft();
        host.setFormDraft(at,{values:pending,labels,revision:data.revision});
      };
      field.querySelector('button').onclick=()=>{host.page(at.id,f.page);requestAnimationFrame(()=>{drawFields();$('paper')?.querySelector('[data-widget="'+i+'"]')?.scrollIntoView({block:'center'})})};
      fields.append(field);
    }
    function drawFields(){
      const paper=$('paper');if(!paper||!valid())return;
      paper.querySelector('.studio-fields')?.remove();
      const layer=document.createElement('div');layer.className='studio-fields';
      data.fields.forEach((f,i)=>{
        if(f.page!==s.page||!f.editable)return;
        const b=document.createElement('button'),[x,y,r,t]=f.rect;
        b.dataset.widget=i;b.setAttribute('aria-label','Fill '+f.label);
        b.style.cssText='left:'+100*x+'%;top:'+100*y+'%;width:'+100*(r-x)+'%;height:'+100*(t-y)+'%';
        b.onclick=()=>{controls[i].focus();controls[i].scrollIntoView({block:'center'})};layer.append(b);
      });
      paper.append(layer);
    }
    drawFields();document.addEventListener('studio-page',drawFields);
    onClose(()=>{document.removeEventListener('studio-page',drawFields);$('paper')?.querySelector('.studio-fields')?.remove()});
    form.onsubmit=e=>{
      e.preventDefault();
      guarded(root,async()=>{
        const result=await api('pdf_form_fill',{...at,expected:data.revision,values:[...pending.values()]});
        host.setFormDraft(at,null);
        if(!valid())return;
        closePanel();await changedPDF(result);flash('Form updated · Save to write your PDF');
      });
    };
  }};
  const signature={info:['sign','Sign by hand'],render({root}){
    root.innerHTML='<p>Draw your own signature, then choose where to place it. This is a visible ink annotation, not a certificate or digital identity check.</p>'+
      '<canvas class="signature-pad" width="900" height="360" aria-label="Draw your signature here"></canvas>'+
      '<div class="inline-row"><button data-erase>Clear</button><button data-place-signature class="primary" disabled>Place signature</button></div><p>Ink stays in this document. No reusable signature is stored in the library.</p>';
    const canvas=root.querySelector('canvas'),pen=canvas.getContext('2d'),place=root.querySelector('[data-place-signature]');
    let paths=[],stroke=null;
    function point(e){const rect=canvas.getBoundingClientRect(),t=v=>Math.max(0,Math.min(1,v));return [t((e.clientX-rect.left)/rect.width),t((e.clientY-rect.top)/rect.height)]}
    pen.lineWidth=5;pen.lineCap='round';pen.lineJoin='round';pen.strokeStyle='#182c55';
    canvas.onpointerdown=e=>{
      if(stroke||!e.isPrimary)return;e.preventDefault();canvas.setPointerCapture(e.pointerId);
      stroke=[point(e)];pen.beginPath();pen.moveTo(stroke[0][0]*canvas.width,stroke[0][1]*canvas.height);
    };
    canvas.onpointermove=e=>{
      if(!stroke||!canvas.hasPointerCapture(e.pointerId))return;
      const [x,y]=point(e),tail=stroke.at(-1);
      if(Math.hypot(x-tail[0],y-tail[1])<.002)return;
      stroke.push([x,y]);pen.lineTo(x*canvas.width,y*canvas.height);pen.stroke();
    };
    canvas.onpointerup=canvas.onpointercancel=()=>{if(stroke?.length>1)paths.push(stroke);stroke=null;place.disabled=!paths.length};
    root.querySelector('[data-erase]').onclick=()=>{pen.clearRect(0,0,canvas.width,canvas.height);paths=[];stroke=null;place.disabled=true};
    place.onclick=()=>{
      const pdf=current(),page=pdf.pages[pdf.page-1];if(!paths.length)return;
      closePanel();host.setMode('read');
      const paper=$('paper'),layer=document.createElement('div');layer.className='signature-placing';layer.tabIndex=0;
      const ghost=document.createElement('img');ghost.src=canvas.toDataURL();ghost.alt='Signature position';
      const w=Math.min(.35,155/page.w),h=Math.min(.5,w*page.w/page.h*.4);
      ghost.style.width=w*100+'%';ghost.style.height=h*100+'%';
      let start=[.5-w/2,.5-h/2],saving=false;
      function show(x,y){start=[Math.max(0,Math.min(1-w,x-w/2)),Math.max(0,Math.min(1-h,y-h/2))];ghost.style.left=100*start[0]+'%';ghost.style.top=100*start[1]+'%'}
      show(.5,.5);layer.append(ghost);paper.append(layer);layer.focus({preventScroll:true});
      const remove=()=>{layer.remove();document.removeEventListener('keydown',keys,true);document.removeEventListener('studio-page',changed)};
      const changed=()=>{if(!layer.isConnected||pdf.review!==s.review||pdf.doc!==s.doc||pdf.page!==s.page||document.body.classList.contains("home-open"))remove()};
      document.addEventListener('studio-page',changed);
      const commit=running(async()=>{
        if(saving||!layer.isConnected)return;saving=true;
        const adjusted=paths.map(path=>path.map(([x,y])=>[start[0]+x*w,start[1]+y*h]));
        try{
          if(pdf.review!==s.review||pdf.doc!==s.doc||pdf.page!==s.page){remove();return}
          const row=await host.marks.create({type:'pen',paths:adjusted,width:1.55,color:'#182c55'},true);
          if(!row)return;
          remove();await host.sync();if(s.review===pdf.review&&s.doc===pdf.doc)host.setMode('markup');flash('Signature placed · Editable ink');
        }finally{saving=false}
      });
      function keys(e){if(e.key==='Escape'){e.preventDefault();remove()}else if(e.key==='Enter'&&e.target===layer){e.preventDefault();commit()}}
      document.addEventListener('keydown',keys,true);
      function move(e){const r=paper.getBoundingClientRect();show((e.clientX-r.left)/r.width,(e.clientY-r.top)/r.height)}
      layer.onpointermove=move;layer.onpointerdown=e=>{e.stopPropagation();move(e)};
      layer.onclick=e=>{e.stopPropagation();move(e);commit()};
      flash('Tap the page to sign · Esc to cancel');
    };
  }};
  return {rotate,merge,compress,ocr,forms,signature};
}

/* Mark and inspect every proposed redaction before creating a new sanitized file. */
export function redactionTool(host){
  const {current,api,selected,icon,esc,modal,closeModal,flash,running}=host;
  return {info:['redact','Redact a copy'],render({root}){
    root.innerHTML='<p>Draw boxes over sensitive content, review the result, then create a separate PDF.</p>'+
      '<p>Every page becomes a flat image. Text, form fields, links, comments, layers and attachments won’t be copied. Visible artwork outside the boxes stays.</p>'+
      '<p class="studio-error">The original and its history remain sensitive.</p>'+
      '<button class="primary">'+icon('redact')+'Select areas</button>';
    root.querySelector('button').onclick=running(async()=>{
      const at=selected(),pdf=current();
      const {revision}=await api('document_state',at);
      if(!root.isConnected||host.state.review!==at.review||host.state.doc!==at.id)return;
      host.closePanel();
      modal('Redact a copy','<section class="redaction-studio"><div class="mask-controls"><label>Page <select>'+pdf.pages.map((_,i)=>'<option '+(i+1===pdf.page?'selected':'')+'>'+(i+1)+'</option>').join('')+'</select></label>'+
        '<button data-back>Undo box</button><button data-clear>Clear page</button><button data-inspect>Review masks</button></div>'+
        '<p class="mask-help" role="status">Draw over sensitive content. Extend each box past the edges of the text.</p>'+
        '<div class="redact-scroll"><div class="mask-page"><img draggable="false" alt="Current page"></div></div>'+
        '<div class="manual-box"><details><summary>Enter an area in page percentages</summary><form>'+['Left','Top','Right','Bottom'].map(t=>'<label>'+t+'<input required type="number" min="0" max="100" step="0.01"></label>').join('')+'<button>Add area</button></form></details></div>'+
        '<div class="mask-footer"><span></span><button data-confirm class="primary" disabled>Create sanitized PDF</button></div></section>');
      const dialog=document.querySelector('dialog[open]'),ui=dialog.querySelector('.redaction-studio');
      const sheet=ui.querySelector('.mask-page'),select=ui.querySelector('select'),img=sheet.querySelector('img'),commit=ui.querySelector('[data-confirm]'),inspect=ui.querySelector('[data-inspect]'),help=ui.querySelector('.mask-help');
      let page=pdf.page,generation=0,reviewing=false,drag=null,ready=false,working=false;
      const areas=[],approved=new Set(),here=()=>areas.filter(a=>a.page===page);
      function draw(){
        sheet.querySelectorAll('i').forEach(e=>e.remove());
        if(!reviewing)for(const area of [...here(),...(drag?[drag]:[])]){
          const [l,t,r,b]=area.rect;const box=document.createElement('i');
          box.style.cssText='left:'+l*100+'%;top:'+t*100+'%;width:'+(r-l)*100+'%;height:'+(b-t)*100+'%';
          sheet.append(box);
        }
        const todo=[...new Set(areas.map(a=>a.page))].filter(n=>!approved.has(n));
        ui.querySelector('.mask-footer span').textContent=areas.length+' areas'+(todo.length?' · Review pages '+todo.join(', '):areas.length?' · All masks previewed':'');
        commit.disabled=working||!reviewing||!areas.length||!!todo.length||!ready;
        for(const el of ui.querySelectorAll('[data-back],[data-clear]'))el.disabled=reviewing||!here().length||working;
        inspect.disabled=working||!ready||(!reviewing&&!areas.length);
        inspect.textContent=reviewing?'Edit masks':'Review masks';
        ui.querySelector('.manual-box').hidden=reviewing;
        sheet.classList.toggle('inspecting',reviewing);
      }
      async function view(){
        const n=++generation;
        ready=false;drag=null;img.style.visibility='hidden';draw();
        try{
          const data=await api(reviewing?'redaction_preview':'source_read',{...at,page,...(reviewing?{areas,expected:revision}:{markups:true})});
          if(generation!==n||!ui.isConnected)return;
          if(data.revision&&data.revision!==revision)throw Error('The document changed. Reopen Redact to use the latest drawing.');
          img.src=data.image;await img.decode();if(generation!==n)return;
          img.style.visibility='';ready=true;
          if(reviewing&&here().length)approved.add(page);
          help.textContent=reviewing?'Inspect all masked pages. Output is image-only. The original remains sensitive.':'Drag to mask sensitive content. Cover the full text, including its edges.';
        }catch(e){help.textContent=e.message}
        draw();
      }
      function point(e){
        const r=sheet.getBoundingClientRect(),f=n=>Math.max(0,Math.min(1,n));
        return [f((e.clientX-r.left)/r.width),f((e.clientY-r.top)/r.height)];
      }
      const rect=([x,y],[a,b])=>[Math.min(x,a),Math.min(y,b),Math.max(x,a),Math.max(y,b)];
      function add(box){
        if(box[2]-box[0]<.001||box[3]-box[1]<.001){help.textContent='Drag a larger area.';draw();return}
        areas.push({page,rect:box});approved.delete(page);draw();
      }
      sheet.onpointerdown=e=>{
        if(!ready||reviewing||!e.isPrimary||e.button!==0||working)return;
        e.preventDefault();const a=point(e);sheet.setPointerCapture(e.pointerId);drag={a,rect:rect(a,a),pointer:e.pointerId};
      };
      sheet.onpointermove=e=>{if(drag?.pointer===e.pointerId){drag.rect=rect(drag.a,point(e));draw()}};
      sheet.onpointerup=e=>{if(drag?.pointer!==e.pointerId)return;const r=rect(drag.a,point(e));drag=null;add(r)};
      sheet.onpointercancel=()=>{drag=null;draw()};
      ui.querySelector('form').onsubmit=e=>{e.preventDefault();if(reviewing||!ready)return;const [x,y,a,b]=[...e.target.querySelectorAll('input')].map(el=>Number(el.value)/100);add(rect([x,y],[a,b]))};
      select.onchange=()=>{page=Number(select.value);view()};
      ui.querySelector('[data-back]').onclick=()=>{const i=areas.findLastIndex(a=>a.page===page);if(i!==-1)areas.splice(i,1);approved.delete(page);draw()};
      ui.querySelector('[data-clear]').onclick=()=>{for(let i=areas.length-1;i>=0;i--)if(areas[i].page===page)areas.splice(i,1);approved.delete(page);draw()};
      inspect.onclick=()=>{reviewing=!reviewing;if(reviewing&&!here().length){page=areas[0].page;select.value=page}view()};
      commit.onclick=async()=>{
        if(commit.disabled||working)return;
        working=true;select.disabled=true;commit.textContent='Creating…';draw();
        try{
          const name=pdf.name.replace(/\.pdf$/i,'')+' – sanitized.pdf';
          const made=await api('pdf_redact',{...at,areas,expected:revision,confirm:true,name});
          if(!ui.isConnected)return;
          closeModal();await host.navigate({review:made.review,doc:made.source,page:1,mode:'sheet'});
          host.setMode('read');flash('Separate copy created. Verify the saved file before sharing.');
        }catch(e){help.textContent=e.message}
        finally{working=false;select.disabled=false;commit.textContent='Create sanitized PDF';draw()}
      };
      await view();
    });
  }};
}

import {readingActions} from './reading-actions.js';
import {TextLayer} from './vendor/pdf.min.mjs';

const $=id=>document.getElementById(id);
export function readerTools(host){
  const {api,current,esc,icon,selected,state:s,flash}=host;
  const actions=readingActions(host);
  let task=null,serial=0,query='',matches=[],index=-1,look=0,searchBox,searchResult,pending=false;
  function cancel(){
    serial++;task?.cancel();task=null;actions.hide();
  }
  async function ensureText(){
    const paper=$('paper'),pdf=current();
    if(!paper||!pdf||host.active()!=='read'||paper.querySelector('.textLayer'))return;
    cancel();const n=serial;
    try{
      const doc=await host.pdf(pdf.review,pdf.doc);
      const page=await doc.getPage(pdf.page);
      if(n!==serial||paper!==$('paper'))return;
      const unit=page.getViewport({scale:1}),scale=paper.getBoundingClientRect().width/unit.width;
      if(!scale)return;
      const viewport=page.getViewport({scale}),layer=document.createElement('div');
      layer.className='textLayer';layer.setAttribute('dir','ltr');layer.setAttribute('role','document');
      layer.setAttribute('aria-label','PDF text · page '+pdf.page);
      layer.style.setProperty('--text-width',viewport.height+'px');
      layer.style.setProperty('--text-height',viewport.width+'px');
      layer.style.setProperty('--scale-factor',scale);
      layer.style.setProperty('--total-scale-factor',scale*(page.userUnit||1));
      paper.insertBefore(layer,paper.querySelector('.markup-layer,.pins'));
      paper.querySelector('.pdf-jumps')?.remove();
      actions.land(viewport);
      void actions.links(doc,page,paper,viewport,()=>n===serial&&paper===$('paper')).catch(error=>{
        if(n===serial)console.warn('PDF links:',error.message);
      });
      task=new TextLayer({textContentSource:page.streamTextContent({includeMarkedContent:true,disableNormalization:true}),viewport,container:layer});
      await task.render();
      if(n!==serial||paper!==$('paper')){layer.remove();return}
      // Don't steal pointer gestures on scanned or entirely outlined sheets.
      layer.classList.toggle('without-text',!layer.textContent.trim());
      task=null;
    }catch(error){
      if(error.name!=='AbortException'&&n===serial){paper.querySelector('.textLayer')?.remove();console.warn('Text layer:',error.message)}
    }
  }
  function repaint(){
    const paper=$('paper');if(!paper)return;
    paper.querySelector('.search-marks')?.remove();
    if(!matches.length)return;
    const layer=document.createElement('div');layer.className='search-marks';layer.setAttribute('aria-hidden','true');
    matches.forEach(({page,box},i)=>{
      if(page!==s.page)return;
      const mark=document.createElement('i'),[x,y,r,b]=box;
      mark.style.cssText='left:'+100*x+'%;top:'+100*y+'%;width:'+100*(r-x)+'%;height:'+100*(b-y)+'%';
      if(i===index)mark.className='current';layer.append(mark);
    });
    paper.append(layer);
    if(pending&&layer.querySelector('.current')){
      pending=false;
      const mark=layer.querySelector('.current');
      requestAnimationFrame(()=>{if(mark.isConnected)mark.scrollIntoView({block:'center',inline:'nearest'})});
    }
  }
  function clearFind(){
    query='';look++;matches=[];index=-1;pending=false;
    $('paper')?.querySelector('.search-marks')?.remove();
  }
  function jump(i){
    if(!matches.length)return;
    index=(i+matches.length)%matches.length;
    const m=matches[index];pending=true;
    if(m.page!==s.page)host.page(s.doc,m.page);else repaint();
    const result=searchResult?.querySelector('.find-status');
    if(result)result.textContent=(index+1)+' of '+matches.length+' matches';
    for(const el of searchResult?.querySelectorAll('[data-find]')||[]){
      el.setAttribute('aria-current',String(Number(el.dataset.find)===index));
    }
    searchResult?.querySelector('[aria-current=true]')?.scrollIntoView({block:'nearest'});
  }
  const search={render({root,valid,onClose,args}){
    if(args?.find)query=args.find;
    let timer;
    root.innerHTML='<form class="find-form"><label>Search in this document<input type="search" autocomplete="off" placeholder="Find words or phrases" value="'+esc(query)+'"></label><div class="inline-row"><button type="button" data-back aria-label="Previous match">'+icon('up',17)+'</button><button type="submit" class="primary">Find next '+icon('down',17)+'</button></div></form><div class="find-results"></div>';
    const input=root.querySelector('input');searchBox=input;
    const list=searchResult=root.querySelector('.find-results');
    async function search(){
      const q=input.value.trim(),n=++look;
      if(!q){clearFind();list.innerHTML='<p>Press Enter for the next match. Shift + Enter moves back.</p>';return}
      const where=selected();
      list.innerHTML='<p role="status">Searching…</p>';
      try{
        const data=await api('source_find',{...where,query:q});
        if(!valid()||n!==look||where.id!==s.doc||where.review!==s.review)return;
        query=q;matches=data.matches;index=-1;repaint();
        if(!matches.length){
          list.innerHTML='<p role="status">No matching text. If this is a scan, try text recognition.</p><button data-studio="ocr">'+icon('scan')+'Recognize text</button>';
          return;
        }
        list.innerHTML='<p class="find-status" role="status"></p>'+(data.truncated?'<p>'+esc(data.truncated)+'</p>':'')+
          matches.map((m,i)=>'<button data-find="'+i+'"><small>Page '+m.page+'</small><span>'+esc(m.excerpt||q)+'</span></button>').join('');
        jump(0);
      }catch(e){if(n===look&&valid())list.textContent=e.message}
    }
    const advance=d=>{clearTimeout(timer);if(input.value.trim()!==query||!matches.length)search();else jump(index+d)};
    root.querySelector('form').onsubmit=e=>{e.preventDefault();advance(1)};
    root.querySelector('[data-back]').onclick=()=>advance(-1);
    input.onkeydown=e=>{if(e.key==='Enter'&&e.shiftKey){e.preventDefault();advance(-1)}};
    input.oninput=()=>{look++;clearTimeout(timer);timer=setTimeout(search,200)};
    list.onclick=e=>{const btn=e.target.closest('[data-find]');if(btn)jump(Number(btn.dataset.find))};
    onClose(()=>{clearTimeout(timer);look++;searchBox=searchResult=null;});
    if(!args?.agent){input.focus();input.select()}search();
  }};
  const outline={async render({root,valid}){
    const at=selected(),result=await api('pdf_bookmarks',at);
    if(!valid())return;
    root.innerHTML='<form class="bookmark-form"><label>Bookmark page '+s.page+'<input required name="title" maxlength="250" placeholder="Name this bookmark"></label><button class="primary">'+icon('plus',17)+'Add bookmark</button></form>'+
      '<div class="toc">'+(result.items.map((r,i)=>'<div class="toc-item" style="--level:'+Math.min(r.level-1,5)+'"><button data-book="'+i+'" '+(r.page?'':'disabled')+'><span>'+esc(r.title)+'</span><small>'+(r.page||'Link')+'</small></button>'+
          (r.editable?'<button data-remove-book="'+i+'" aria-label="Remove bookmark">'+icon('close',16)+'</button>':'')+'</div>').join('')||'<p>No bookmarks yet. Add the page you’ll need next.</p>')+'</div>';
    const update=async changes=>{
      const changed=await api('pdf_bookmark',{...at,expected:result.revision,...changes});
      await host.changedPDF(changed);if(valid())host.openPanel('outline',{refresh:true});flash('Bookmarks updated · Save to write the PDF');
    };
    root.querySelector('form').onsubmit=host.running(async e=>{
      e.preventDefault();const title=e.target.elements.title.value.trim();
      if(title)await update({action:'add',title,page:s.page});
    });
    root.querySelector('.toc').onclick=host.running(async e=>{
      const b=e.target.closest('button');if(!b)return;
      if(b.dataset.book!=null){host.page(at.id,result.items[Number(b.dataset.book)].page);if(innerWidth<=900)host.closePanel()}
      if(b.dataset.removeBook!=null)await update({action:'remove',position:Number(b.dataset.removeBook)});
    });
  }};
  return {panels:{search,outline},ensureText,clearFind,repaint,track:actions.track,travel:actions.travel,reset(){cancel();clearFind()},
    afterPaint(){cancel();$('paper')?.querySelector('.textLayer')?.remove();ensureText();repaint()}};
}

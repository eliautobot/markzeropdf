/* Render the exported bytes, not a simulation over the live annotation canvas.
   Keep that exact buffer until released: the recipient receives what was seen. */
import {getDocument} from './vendor/pdf.min.mjs';
import {fetchPdf,download} from './save-pdf.js';
const bytes=n=>new Intl.NumberFormat(undefined,{maximumFractionDigits:1}).format(n>1048576?n/1048576:n/1024)+(n>1048576?' MB':' KB');

export async function fetchDownload(path,name){
  const url=new URL(path,location.href);
  if(url.origin!==location.origin||!/^\/(takeoff|delivery)\//.test(url.pathname))throw Error('Choose a local delivery file.');
  const resp=await fetch(url);
  if(!resp.ok)throw Error((await resp.json().catch(()=>null))?.error||'The file could not be prepared.');
  const blob=await resp.blob();
  if(window.markzeroHost)return window.markzeroHost.save(blob,name);
  const link=document.createElement('a');
  link.href=URL.createObjectURL(blob);link.download=name;
  document.body.appendChild(link);link.click();link.remove();
  setTimeout(()=>URL.revokeObjectURL(link.href),60000);
}

export function deliveryPanel(host){
  const {selected,current,icon,esc,running,api,flash}=host;
  return {async render({root,valid,args,onClose}){
    const pdf=current(),at=selected();
    const chosen=key=>root.querySelector('[data-'+key+']');
    const check=(key,title,on=false)=>'<label class="check-row"><input type="checkbox" data-'+key+(on?' checked':'')+'> '+title+'</label>';
    let session,rendering,delay,loadEpoch=0,drawEpoch=0,raw=null,index=pdf.page,total=pdf.pages.length;
    const release=()=>{
      ++loadEpoch;++drawEpoch;clearTimeout(delay);
      rendering?.cancel();rendering=null;
      session?.destroy().catch(()=>{});session=null;raw=null;
    };
    onClose(release);
    function header(pack){
      release();
      root.innerHTML='<div class="delivery-switch"><button aria-pressed="'+!pack+'" data-one>PDF copy</button><button aria-pressed="'+pack+'" data-pack>Client package</button></div>';
      if(pdf.signed)root.insertAdjacentHTML('beforeend','<p class="studio-error">The original contains a digital signature. Edited copies are not certified. Keep the original for verification.</p>');
      chosen('one').onclick=single;chosen('pack').onclick=running(bundle);
    }
    function single(){
      header(false);
      root.insertAdjacentHTML('beforeend',
        '<label>Include<select data-content><option value="current">Current review</option><option value="clean">Page content only</option><option value="source">Source marks on current pages</option><option value="original">Original file · all pages</option></select></label>'+
        check('pins','Comment pins and responses')+check('flatten','Flatten annotations')+
        '<p data-info class="hint"></p><button type="button" class="output-paper" aria-label="Enlarge output preview" data-zoom disabled><canvas aria-hidden="true"></canvas>'+icon('expand',17)+'</button>'+
        '<div class="inline-row output-controls"><button data-back aria-label="Previous preview page">'+icon('left',16)+'</button><span data-which></span><button data-forward aria-label="Next preview page">'+icon('right',16)+'</button></div>'+
        '<p class="output-description" role="status" data-detail></p><button class="primary" data-deliver disabled>'+icon('download')+'Download PDF</button>');
      const mode=chosen('content'),pins=chosen('pins'),flat=chosen('flatten'),detail=chosen('detail'),save=chosen('deliver'),canvas=chosen('zoom').querySelector('canvas');
      const show=(msg,err=false)=>{detail.classList.toggle('studio-error',err);detail.textContent=msg};
      function pageControls(){
        chosen('back').disabled=index<=1||!raw;
        chosen('forward').disabled=index>=total||!raw;
        chosen('which').textContent='Page '+index+' / '+total;
      }
      async function paint(target,large=false){
        if(!session)return;
        const draw=++drawEpoch;
        try{
          const doc=await session.promise;
          if(!valid()||draw!==drawEpoch)return;
          total=doc.numPages;index=Math.min(total,Math.max(1,index));
          const sheet=await doc.getPage(index);
          if(!valid()||draw!==drawEpoch||!target.isConnected)return;
          const v=sheet.getViewport({scale:1});
          const scale=Math.min((large?1880:650)/v.width,(large?1940:750)/v.height);
          const viewport=sheet.getViewport({scale});
          rendering?.cancel();target.width=Math.ceil(viewport.width);target.height=Math.ceil(viewport.height);
          rendering=sheet.render({canvasContext:target.getContext('2d'),viewport});
          await rendering.promise;
          if(!valid()||draw!==drawEpoch||large)return;
          chosen('zoom').disabled=save.disabled=false;
          show(bytes(raw.length)+' · '+(mode.value==='original'?'Unchanged file':flat.checked?'Flattened annotations':mode.value==='clean'?'No live review marks':'Live annotations'));
          pageControls();
        }catch(e){
          if(!valid()||draw!==drawEpoch||e.name==='RenderingCancelledException')return;
          show('Preview unavailable: '+e.message,true);
        }
      }
      async function generate(){
        const token=++loadEpoch;
        try{
          const data=await fetchPdf('/markup-pdf/'+encodeURIComponent(at.review)+'/'+encodeURIComponent(at.id)+'?'+
            new URLSearchParams({mode:mode.value,pins:pins.checked,flatten:flat.checked}));
          if(!valid()||token!==loadEpoch)return;
          raw=data;
          session=getDocument({data:data.slice(),cMapUrl:'/vendor/cmaps/',cMapPacked:true,standardFontDataUrl:'/vendor/standard_fonts/',wasmUrl:'/vendor/wasm/',iccUrl:'/vendor/iccs/',isEvalSupported:false});
          await paint(canvas);
        }catch(e){if(valid()&&token===loadEpoch)show(e.message,true)}
      }
      function refresh(){
        release();save.disabled=chosen('zoom').disabled=true;
        canvas.width=0;canvas.height=0;pageControls();
        pins.disabled=mode.value!=='current';if(pins.disabled)pins.checked=false;
        flat.disabled=mode.value==='clean'||mode.value==='original';if(flat.disabled)flat.checked=false;
        if(mode.value==='original')index=1;
        chosen('info').textContent=({current:flat.checked?'Review marks become page content and cannot be edited.':pins.checked?'Adds pinned comments with the public response. Private notes stay here.':'Keeps supported annotations editable. Comment pins stay in this workspace.',
          clean:'Removes annotations, not flattened content, forms or links. This is not redaction.',source:'Keeps the current page order and form entries but restores embedded annotations, including ones you deleted.',original:'Exact earliest retained file, including removed pages, original annotations, form values and attachments. Review before sharing.'})[mode.value];
        show('Preparing the recipient copy…');
        delay=setTimeout(generate,120);
      }
      mode.onchange=pins.onchange=flat.onchange=refresh;
      const turn=step=>{index+=step;pageControls();paint(canvas)};
      chosen('back').onclick=()=>turn(-1);chosen('forward').onclick=()=>turn(1);
      chosen('zoom').onclick=()=>{
        host.modal('Output preview · Page '+index,'<div class="large-output"><canvas aria-label="Exported PDF page"></canvas></div>');
        paint(document.querySelector('.large-output canvas'),true);
      };
      save.onclick=running(async()=>{
        if(!raw)return;
        const data=raw;
        const expected=(await api('document_state',at)).revision;
        if(!valid()||raw!==data)return;
        if(data.revision&&expected!==data.revision){refresh();flash('The drawing changed. Check the updated preview.');return}
        const outcome=await download(data,pdf.name.replace(/\.pdf$/i,'')+' - '+mode.value+'.pdf');
        if(outcome==='failed')throw Error('Could not save the copy.');
      });
      refresh();
    }
    async function bundle(){
      header(true);
      const gen=loadEpoch;
      const status=await api('review_status',{review:at.review});
      if(!valid()||gen!==loadEpoch)return;
      const docs=status.documents;
      root.insertAdjacentHTML('beforeend',
        '<div class="output-status"><strong>'+esc(status.name)+'</strong><p>'+esc(status.state==='approved'?'Approved revision':'Draft only · Sign-off required for final issue')+'</p>'+
          '<button class="ghost" data-studio="signoff">'+icon('shield',16)+'Review sign-off</button></div>'+
        '<h3>Current marked PDFs</h3>'+docs.map((doc,i)=>check('doc-'+i,esc(doc.name),doc.id===at.id)).join('')+
        '<h3>Include in the ZIP</h3>'+check('reg','Public register',true)+check('unplaced','Comments without a PDF')+
        check('qty','Quantity workbook, if measured',true)+check('pins','PDF comment pins and responses')+check('flatten','Flatten annotations')+
        (status.state==='approved'?check('final','Issue as final'):'')+
        '<div class="package-details" role="status" data-details></div>'+
        '<p class="hint">The register includes comment text, responses, names and due dates. It excludes private notes and chats. PDFs may still contain forms, metadata and attachments.</p>'+
        '<button class="primary" data-zip disabled>'+icon('download')+'Prepare ZIP</button>');
      const zip=chosen('zip'),info=chosen('details');
      let manifest,request=0;
      async function refresh(){
        zip.disabled=true;
        const n=++request;
        const yes=k=>!!chosen(k)?.checked;
        const ids=docs.filter((d,i)=>yes('doc-'+i)).map(d=>d.id);
        chosen('unplaced').disabled=!yes('reg');
        if(!ids.length){info.textContent='Select at least one PDF.';return}
        try{
          const data=await api('delivery_manifest',{review:at.review,ids,include_register:yes('reg'),include_unplaced:yes('reg')&&yes('unplaced'),
            include_quantities:yes('qty'),flatten:yes('flatten'),pins:yes('pins'),final:yes('final')});
          if(!valid()||n!==request||loadEpoch!==gen)return;
          manifest=data;
          info.innerHTML='<h3>'+esc(data.label)+' · '+data.files.length+' files</h3>'+
            data.files.map(f=>'<div>'+icon('document',14)+'<span>'+esc(f)+'</span></div>').join('')+
            '<p>'+data.comments+' comment'+(data.comments===1?'':'s')+' in register · '+data.pins+' pin'+(data.pins===1?'':'s')+'</p>'+data.warnings.map(x=>'<p class="package-warn">'+esc(x)+'</p>').join('');
          zip.innerHTML=icon('download',17)+'Download '+esc(data.label.toLowerCase())+' ZIP';
          zip.disabled=false;
        }catch(e){if(valid()&&n===request)info.textContent=e.message}
      }
      for(const el of root.querySelectorAll('input'))el.onchange=refresh;
      zip.onclick=running(async()=>{
        const current=manifest;zip.disabled=true;zip.textContent='Building package…';
        try{
          const name=current.name.replace(/[\\/:*?"<>|]/g,'_')+' - '+current.label+'.zip';
          const result=await fetchDownload(current.download,name);
          if(result==='failed')throw Error('Could not save the package.');
        }finally{if(valid()&&gen===loadEpoch)await refresh()}
      });
      await refresh();
    }
    if(args.package)await bundle();else single();
  }};
}

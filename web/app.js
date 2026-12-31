import {getDocument,GlobalWorkerOptions,AnnotationMode} from './vendor/pdf.min.mjs';
import {studioUI} from './studio.js';
import {portfolioUI,PDFS,fileBase64} from './portfolio.js';
import {browserAgent} from './browser-agent.js';
import {liveActivity} from './live-activity.js';
import {assistantUI} from './assistant.js';
import {accountDialog} from './connection.js';
import {SheetCards} from './sheet-cards.js';
import {markupTools} from './markups.js';
import {moduleDock} from './modules.js';
import {pagesPanel,PAGES_MIME} from './pages-panel.js';
import {inboxUI} from './agent-inbox.js';
import {docTools} from './doc-tools.js';
import {pdfSaver} from './save-pdf.js';
import {printDialog} from './print-dialog.js';
import {updatesUI} from './updates.js';
import './android.js';
import {sheetTouch,phoneChrome} from './touch.js';
GlobalWorkerOptions.workerSrc='/vendor/pdf.worker.min.mjs';
const $=id=>document.getElementById(id);
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const states={unaddressed:'Not addressed',pending:'Pending review',handoff:'Hand-Off',needs_input:'Human input needed',disagreed:'Disagreed',closed:'Addressed & closed'};
const glyph={unaddressed:'○',pending:'◷',handoff:'●',needs_input:'●',disagreed:'↩',closed:'✓'};
let liveUI=null;
const controller=browserAgent();
let work=new Map();
const chatDrafts=new Map(),humanClaims=new Map();
function phase(r){
 if(r.status==='needs_input')return 'needs_input';
 if(r.status!=='handoff')return '';
 const w=work.get(r.id);
 return w?.phase==='working'&&w.expires*1000>Date.now()?'working':'queued'
}
function disposition(r){
 const state=phase(r);
 if(state==='working')return 'Working · '+(work.get(r.id)?.worker||'claimed');
 if(state==='queued')return 'Hand-Off · queued';
 return states[r.status]
}
const modes={sheet:'Sheet review',misc:'Miscellaneous',register:'Register',inbox:'AI inbox',activity:'Activity'};
const st={get revision(){return eventsAfter},catalog:{projects:[],reviews:[]},project:'',review:'',docs:[],rows:[],mode:'sheet',doc:'',page:1,id:'',scope:'*',status:'*',ai:false,q:'',tab:'review',compact:false,dock:false,xy:null,zoom:1,marks:true,adding:false};
// A PDF opened on its own is a review that belongs to no project. This screen keeps "no project" as ''.
const readCatalog=async()=>{const c=await api('catalog');for(const r of c.reviews)r.project=r.project||'';return c};
// What the start screen shows for a project and a review: that project, or the PDFs that were opened on their own.
const homeKey=(project=st.project,review=st.review)=>project||(st.catalog.reviews.some(r=>r.id===review&&!r.project)?PDFS:'');
let fileLimit=0;        // the largest file the service takes, in bytes; it says so when the screen starts

const drafts=new Map(), pdfs=new Map();let renderSeq=0,loadSeq=0,historySeq=0,actor='',timer,eventsAfter=0;
const deletedDrafts=new Map();
const pref=(k,v)=>v===undefined?localStorage.getItem('markzeropdf.'+k):localStorage.setItem('markzeropdf.'+k,v);
const file=(id,rev=st.review)=>'/file/'+encodeURIComponent(rev)+'/'+encodeURIComponent(id);
const current=()=>st.rows.find(r=>r.id===st.id), doc=id=>st.docs.find(d=>d.id===id);
const sheetCards=new SheetCards({makeCard, select:focusSheetCard, repaint:()=>paint(++renderSeq), refit:()=>paint(renderSeq,false)});
function cancelPinMode(){
 // Choosing a markup tool ends pin placement so one click never does two things.
 if(!st.adding&&!st.placing)return;
 st.adding=false;st.placing=null;$('stage')?.classList.remove('adding');
 const add=document.querySelector('[data-addpin]');if(add)add.textContent='＋ Add pin'
}
// The tool modules: where each group of controls is docked or floats. Their contents are filled in by render().
const modules=moduleDock({api,pref,flash});
let studio=null;
let tools=null;         // the general tools along the top: undo, redo, delete, show markups, save and print
const markupLayer=markupTools({api,esc,flash,modal,closeModal:()=>$('modal').close(),actor:()=>controller?.name||actor,
 showMeasure:on=>studio?studio.measure(on):modules.show('measure',on),toolsOpen:id=>modules.open(id),
 comments:()=>st.rows.filter(r=>r.doc===st.doc&&r.page===st.page),currentComment:()=>st.id,cancelPin:cancelPinMode,
 pinning:()=>st.adding,changed:()=>{assistant?.update();studio?.selection()},comment:id=>st.rows.find(r=>r.id===id),
 pinButton:(r,style,cls)=>pinFace(r,style,cls+(st.id===r.id?' sel':'')),docLabel:id=>doc(id)?.label||id,open:showMarkup,
 toolsChanged:()=>{tools?.refresh();studio?.refreshStatus()},undoRedo:redo=>tools?.step(redo),pastePages});
// The Pages module: a thumbnail of every page of the open PDF, to go to, reorder, copy, insert, extract and delete pages.
const pagesUI=pagesPanel({api,esc,flash,modal,closeModal:()=>$('modal').close(),pdf:(rev,id)=>getPdf(rev,id),marks:()=>st.marks,
 go:p=>{if(st.mode!=='sheet'||p!==st.page)pageChange(st.doc,p)},changed:pagesChanged,historyChanged:()=>tools?.refresh(),
 undoRedo:redo=>tools?.step(redo),open:()=>modules.open('pages'),fileLimit:()=>fileLimit,toBase64:fileBase64});
modules.body('pages').append(pagesUI.element);
const saver=pdfSaver({api,esc,flash,modal,closeModal:()=>$('modal').close(),current:()=>studio&&!studio.requireApplied()?null:currentPdf(),saved:pdfSaved,busy:on=>tools?.busy(on)});
tools=docTools({markups:markupLayer,pages:pagesUI,saver,print:()=>printer.open(),current:currentPdf,flash,modalOpen:()=>!!document.querySelector('dialog[open]')});
// Print: the printers of this computer, a preview of each sheet and the layout on the paper. Ctrl+P opens it.
const printer=printDialog({api,esc,flash,current:()=>studio&&!studio.requireApplied()?null:currentPdf(),view:shownPart});
function currentPdf(){
 // The PDF on screen, for the general tools and the Pages module. None while the start screen or another view is up.
 if(document.body.classList.contains('home-open')||!st.review||st.mode!=='sheet')return null;
 const d=doc(st.doc);if(!d?.pages.length)return null;
 return {review:st.review,doc:d.id,name:d.name,label:d.label||d.name,path:d.path||'',sha:d.sha256,pages:d.pages,page:st.page,saved:!!d.saved,lastSave:d.lastSave,signed:!!d.signed}
}
function forgetPdf(rev,id){
 // The file of this PDF changed. The copy PDF.js holds is let go, and drawing still under way for it is dropped.
 const k=rev+'/'+id,held=pdfs.get(k);++renderSeq;pdfs.delete(k);held?.then(p=>p.destroy()).catch(()=>{})
}
async function pagesChanged(result){
 // A page change made here. The sheet that was on screen stays there, wherever its page went.
 const d=doc(result.id);if(!d)return;
 if(st.doc===d.id){const moved=new Map(result.map||[]).get(st.page);st.page=Math.max(1,Math.min(result.count,moved||st.page));pref('page.'+st.review+'.'+d.id,st.page)}
 d.sha256=result.sha256;d.pages=result.pages;
 forgetPdf(st.review,d.id);markupLayer.reset();
 await sync().catch(()=>{});            // the comment pins moved with their pages
 render();shareView()
}
async function pdfSaved(result,asNew){
 // After Save As, a PDF opened on its own is called by its new file name.
 const d=doc(result.id);
 if(d){if(result.name)d.name=result.name;if(result.label)d.label=result.label;if('path'in result)d.path=result.path||''}
 if(asNew){st.catalog=await readCatalog();render()}
 studio?.checkSaved()
}
function pastePages(data){
 // A PDF file copied in Windows, or pages copied in the Pages module, pasted on the sheet: they go in after this sheet.
 const files=[...(data.files||[])].some(f=>/\.pdf$/i.test(f.name)||f.type==='application/pdf'),pages=[...(data.types||[])].includes(PAGES_MIME);
 if(!files&&!pages||!currentPdf())return false;
 pagesUI.pasteData(data,st.page+1);return true
}
function shownPart(){
 // The part of the current page the screen shows, as [left, top, right, bottom] fractions of the page, for Print's Current view.
 const area=$('scroll'),paper=$('paper');if(!area||!paper||!currentPdf())return null;
 const p=paper.getBoundingClientRect(),a=area.getBoundingClientRect();if(!p.width||!p.height)return null;
 const box=[Math.max(p.left,a.left),Math.max(p.top,a.top),Math.min(p.right,a.right),Math.min(p.bottom,a.bottom)];
 if(box[2]-box[0]<2||box[3]-box[1]<2)return null;
 return [(box[0]-p.left)/p.width,(box[1]-p.top)/p.height,(box[2]-p.left)/p.width,(box[3]-p.top)/p.height].map(v=>Math.round(Math.min(1,Math.max(0,v))*1e4)/1e4)
}
let commentAliases=new Map();
let formerNumbers=new Map();
const canonicalComment=id=>commentAliases.get(id)||id;
function applyCommentAliases(review,aliases,rows){
 commentAliases=new Map(Object.entries(aliases||{}));
 formerNumbers=new Map();
 if(!commentAliases.size)return;
 sheetCards.renameComments(review,commentAliases);
 st.id=canonicalComment(st.id);
 if(st.placing?.review===review)st.placing.id=canonicalComment(st.placing.id);
 for(const [prior,id] of commentAliases){
  if(!formerNumbers.has(id))formerNumbers.set(id,[]);
  formerNumbers.get(id).push(prior);
  const from=review+'/'+prior,to=review+'/'+id;
  for(const cache of [drafts,chatDrafts,humanClaims]){
   if(!cache.has(from))continue;
   const item=cache.get(from);
   if(cache===humanClaims)item.id=id;
   if(cache===drafts){
    const row=rows.find(r=>r.id===id);
    if(row&&Object.entries(item.base).every(([field,value])=>row[field]===value))item.version=row.version;
   }
   cache.set(to,item);cache.delete(from);
  }
 }
}
function showDeletedDrafts(review){
 const panel=$('deleted-drafts'),entries=deletedDrafts.get(review);
 panel.hidden=!entries?.size;
 if(panel.hidden){panel.open=false;$('deleted-draft-content').replaceChildren();return}
 const text=[...entries].map(([id,lines])=>[id,...lines].join('\n')).join('\n\n');
 $('deleted-draft-content').innerHTML='<label class="field">Copy any edits you want to keep before closing this tab.<textarea rows="4" readonly></textarea></label><button type="button">Dismiss local copy</button>';
 $('deleted-draft-content').querySelector('textarea').value=text;
 $('deleted-draft-content').querySelector('button').onclick=()=>{deletedDrafts.delete(review);showDeletedDrafts(review)}
}
function reconcileCommentState(review,rows){
 const active=new Set(rows.map(row=>row.id)),prefix=review+'/';
 sheetCards.removeMissing(review,active);
 if(st.placing?.review===review&&!active.has(st.placing.id)){
  st.placing=null;st.adding=false;$('stage')?.classList.remove('adding');
  const add=document.querySelector('[data-addpin]');if(add)add.textContent='＋ Add pin'
 }
 let recovered=false;
 for(const cache of [drafts,chatDrafts,humanClaims]){
  for(const [key,item] of cache){
   if(!key.startsWith(prefix))continue;
   const id=key.slice(prefix.length);if(active.has(id))continue;
   const edits=[];
   if(cache===drafts&&item.dirty){
    for(const [field,value] of Object.entries(item.values))if(value!==item.base[field])edits.push(field+' · '+(value===''?'(cleared)':value))
   }else if(cache===chatDrafts&&item.text)edits.push('Chat · '+item.text);
   if(edits.length){
    let entries=deletedDrafts.get(review);if(!entries){entries=new Map();deletedDrafts.set(review,entries)}
    entries.set(id,[...(entries.get(id)||[]),...edits]);recovered=true
   }
   cache.delete(key)
  }
 }
 if(recovered)flash('A comment you were editing was deleted. Your unsaved edits are available above the review.');
 return recovered
}
function sheetPage(){
 const key=JSON.stringify([st.review,st.doc,st.page]);
 // A page change is not an issue selection. Restore only cards the reviewer
 // deliberately opened. The expert dock retains its first-item workflow.
 const initial=studio?.mode()==='expert'?inView()[0]?.id:null;
 return sheetCards.page(key,initial,pref('compact')==='1');
}
function focusSheetCard(id){
 const page=sheetPage();
 page.active=id;
 page.windows.get(id).z=++sheetCards.order;
 st.id=id;
 sidebar();pins();sheetCards.highlight();shareView();
}
const option=(v,t,sel)=>'<option value="'+esc(v)+'" '+(v===sel?'selected':'')+'>'+esc(t)+'</option>';
const stateTag=r=>'<span class="state '+r.status+' '+phase(r)+'" title="'+esc(disposition(r))+'"><b class="lamp">'+glyph[r.status]+'</b>'+esc(phase(r)==='working'?'Hand-Off · working':disposition(r))+'</span>';
const short=(t,n=100)=>t.length>n?t.slice(0,n-1)+'…':t;
function flash(t){$('toast').textContent=t;$('toast').hidden=false;clearTimeout(timer);timer=setTimeout(()=>$('toast').hidden=true,3500)}
let profileReady=false,profileRequest=null;
async function api(op,p={}){
 if(!profileReady&&/^(assistant|inference|chatgpt|claude|decision|voice)_/.test(op)){
  // A first visit gets its HttpOnly profile cookie from this response. Share it before opening chats or connections.
  if(!profileRequest){
   const initialize=()=>request('inference_status',{});
   profileRequest=(navigator.locks?navigator.locks.request('markzeropdf-browser-profile',initialize):initialize())
    .then(profile=>{profileReady=true;return profile}).finally(()=>{profileRequest=null})
  }
  const profile=await profileRequest;
  if(op==='inference_status')return profile
 }
 return request(op,p)
}
async function request(op,p,readHeaders){
 const attributed=controller?.writes.has(op);
 if(attributed)await controller.flush();
 const headers=readHeaders||(attributed?controller.headers:{'Content-Type':'application/json','X-Actor':encodeURIComponent(actor),'X-Client':'dashboard'});
 const r=await fetch('/api/'+op,{method:'POST',headers,body:JSON.stringify(p)});
 const val=await r.json().catch(()=>({error:r.statusText||'Unreadable service response'}));if(!r.ok){const e=new Error(val.error||r.statusText);e.status=r.status;throw e}return val
}
function safe(fn){return (...args)=>Promise.resolve().then(()=>fn(...args)).catch(e=>flash(e.message))}
const list=(items,fn)=>items.map(fn).join('');
function baseFilter(r){const q=st.q.toLowerCase();return (st.scope==='*'||st.scope===r.scope)&&(!st.ai||r.ai)&&(!q||[r.id,...(formerNumbers.get(r.id)||[]),r.text,r.title,r.owner,r.due,r.notes,r.response,r.location,r.reviewer,r.meta?.category].join(' ').toLowerCase().includes(q))}
function filtered(){return st.rows.filter(r=>baseFilter(r)&&(st.status==='*'||r.status===st.status))}
function inView(){return filtered().filter(r=>st.mode==='sheet'?r.doc===st.doc&&r.page===st.page:st.mode==='misc'?!r.page:true)}
function chooseInitial(){
 const rows=inView();
 if(st.mode==='sheet'){
  const page=sheetPage();
  if(!rows.some(r=>r.id===page.active&&page.windows.has(r.id)))page.active=rows.find(r=>page.windows.has(r.id))?.id||'';
  st.id=page.active;
 }else if(!rows.some(r=>r.id===st.id)){st.id=rows[0]?.id||'';st.tab='review'}
}
function setScopeList(){
 const scopes=[...new Set(st.rows.map(r=>r.scope))];$('scope').innerHTML=option('*','All scopes',st.scope)+scopes.map(x=>option(x,x,st.scope)).join('')
}
async function catalog(prefer){
 st.catalog=await readCatalog();const wanted=prefer||st.review||pref('review');
 const initial=st.catalog.reviews.find(r=>r.id===wanted)||st.catalog.reviews.find(r=>r.project)||st.catalog.reviews[0];
 st.project=initial?initial.project:st.catalog.projects[0]?.id||'';await loadReview(initial?.id||'')
}
async function loadReview(id){
 const seq=++loadSeq;++renderSeq;st.review=id;agentInbox.count(id,0);st.placing=null;pref('review',id);
 const snapshot=id?await api('review_sync',{review:id}):{docs:[],rows:[],work:[],seq:0};if(seq!==loadSeq)return;
 agentInbox.count(id,snapshot.requests||0);
 const {docs,rows,work:activity}=snapshot;eventsAfter=snapshot.seq;st.pinRefs=snapshot.pin_refs||{};
 applyCommentAliases(id,snapshot.aliases,rows);
 reconcileCommentState(id,rows);showDeletedDrafts(id);
 work=new Map(activity.map(w=>[w.id,w]));
 st.docs=docs;st.rows=rows;st.scope=rows.some(r=>r.scope===pref('scope.'+id))?pref('scope.'+id):'*';st.q='';st.ai=false;st.status='*';$('onlyai').checked=false;$('query').value='';st.id='';st.xy=null;const savedDoc=pref('doc.'+id);
 st.doc=(docs.find(d=>d.id===savedDoc&&d.pages.length)||docs.find(d=>d.pages.length))?.id||'';
 st.page=Math.min(doc(st.doc)?.pages.length||1,Math.max(1,Number(pref('page.'+id+'.'+st.doc))||1));st.zoom=1;st.adding=false;st.mode=st.doc?'sheet':'misc';
 $('project').innerHTML=(st.catalog.reviews.some(r=>!r.project)?option('','PDFs without a project',st.project):'')+st.catalog.projects.map(p=>option(p.id,p.name,st.project)).join('');$('review').innerHTML=st.catalog.reviews.filter(r=>r.project===st.project).map(r=>option(r.id,r.name,id)).join('');setScopeList();chooseInitial();render();
 markupLayer.sync(snapshot.markups??0);
}
function sidebar(){
 $('tabs').innerHTML=Object.entries(modes).map(([v,label])=>'<button data-mode="'+v+'" class="'+(st.mode===v?'on':'')+'">'+label+'</button>').join('');
 const base=st.rows.filter(baseFilter);$('states').innerHTML=Object.entries({'*':'All states',...states}).map(([k,label])=>'<button class="statflt '+(k===st.status?'on':'')+'" data-state="'+k+'" aria-pressed="'+(k===st.status)+'"><i class="signal '+(k==='*'?'all':k)+'"></i>'+label+'<span class="num">'+base.filter(r=>k==='*'||r.status===k).length+'</span></button>').join('');
 const rows=inView();$('queuehead').textContent=(st.mode==='sheet'?'On this page':st.mode==='misc'?'Off-sheet comments':'Matching comments')+' · '+rows.length;
 $('queue').innerHTML=rows.map(r=>'<button class="queueitem '+(r.id===st.id?'on':'')+'" data-jump="'+esc(r.id)+'" aria-label="'+esc(r.id+' · '+disposition(r)+' · '+r.text)+'"><i class="signal '+r.status+' '+phase(r)+' lamp"></i><span><span class="id">'+esc(r.id)+(r.ai?' · AI':'')+' · '+esc(disposition(r))+'</span><span class="cut">'+esc(r.title||r.text)+'</span></span></button>').join('')||'<div class="empty">No matches.</div>'
}
function getPdf(rev,id){
 const k=rev+'/'+id;
 // A tab remembers position, not an unlimited number of PDF.js workers.
 if(pdfs.has(k)){const page=pdfs.get(k);pdfs.delete(k);pdfs.set(k,page);return page}
 while(pdfs.size>=4){const evict=[...pdfs.keys()].find(key=>key!==st.review+'/'+st.doc);if(!evict)break;
   const old=pdfs.get(evict);pdfs.delete(evict);old?.then(pdf=>pdf.destroy()).catch(()=>{});
 }
 pdfs.set(k,getDocument({url:file(id,rev)+'?background',cMapUrl:'/vendor/cmaps/',cMapPacked:true,standardFontDataUrl:'/vendor/standard_fonts/',wasmUrl:'/vendor/wasm/',iccUrl:'/vendor/iccs/',isEvalSupported:false}).promise.catch(e=>{pdfs.delete(k);throw e}));return pdfs.get(k)
}
async function drawPdf(canvas,pdfId,num,width,marks=true,rev=st.review){
 const pdf=await getPdf(rev,pdfId),p=await pdf.getPage(num),unit=p.getViewport({scale:1}),height=width*unit.height/unit.width,ratio=Math.min(devicePixelRatio||1.25,2,(st.zoom>1.5?6500:4600)/Math.max(width,height));
 const vp=p.getViewport({scale:width/unit.width*ratio});canvas.width=Math.ceil(vp.width);canvas.height=Math.ceil(vp.height);
 await p.render({canvasContext:canvas.getContext('2d'),viewport:vp,annotationMode:marks?AnnotationMode.ENABLE:AnnotationMode.DISABLE}).promise;return height
}
async function paint(seq,rasterize=true){
 const area=$('scroll'),paper=$('paper');if(!paper||!doc(st.doc)?.pages[st.page-1])return;
 const sz=doc(st.doc).pages[st.page-1],width=Math.max(180,area.clientWidth-(innerWidth<760?12:40))*st.zoom;
 paper.style.width=width+'px';paper.style.height=(width*sz.h/sz.w)+'px';
 sheetCards.schedule();markupLayer.rescale();studio?.refreshStatus();
 if(!rasterize)return;
 const c=document.createElement('canvas');c.setAttribute('aria-label',doc(st.doc).label+' page '+st.page);const rev=st.review;
 try{await drawPdf(c,st.doc,st.page,width,st.marks,rev);if(seq!==renderSeq||paper!==$('paper'))return;paper.querySelector('canvas')?.remove();paper.prepend(c);sheetCards.schedule();studio?.afterPaint()}catch(e){if(seq===renderSeq)flash('PDF rendering failed. '+e.message)}
}
const ZOOM_MIN=.25,ZOOM_MAX=5,ZOOM_STEPS=[.25,.33,.5,.67,.75,.9,1,1.25,1.5,2,2.5,3,4,5];
let zoomTimer=0;
function setZoom(next,anchor){
 // Zoom in place: resize at once, keep the point under the pointer still, then redraw the sheet sharply.
 const area=$('scroll'),paper=$('paper');next=Math.max(ZOOM_MIN,Math.min(ZOOM_MAX,next));
 if(!area||!paper||Math.abs(next-st.zoom)<.001)return;
 const before=paper.getBoundingClientRect(),view=area.getBoundingClientRect();
 const ax=anchor?anchor[0]:view.left+view.width/2,ay=anchor?anchor[1]:view.top+view.height/2;
 const fx=(ax-before.left)/before.width,fy=(ay-before.top)/before.height;
 st.zoom=next;paint(renderSeq,false);
 const after=paper.getBoundingClientRect();
 area.scrollLeft+=after.left+fx*after.width-ax;area.scrollTop+=after.top+fy*after.height-ay;
 studio?.refreshStatus();const label=document.querySelector('[data-zoom="0"]');if(label)label.textContent=Math.round(st.zoom*100)+'%';
 clearTimeout(zoomTimer);zoomTimer=setTimeout(()=>paint(++renderSeq),140)
}
function stepZoom(direction){
 const next=direction>0?ZOOM_STEPS.find(z=>z>st.zoom+.001):[...ZOOM_STEPS].reverse().find(z=>z<st.zoom-.001);
 if(next)setZoom(next)
}
function sheetNavigation(area){
 // Ctrl+wheel or a touchpad pinch zooms at the pointer. A plain wheel still scrolls.
 area.addEventListener('wheel',e=>{
  if(!e.ctrlKey&&!e.metaKey)return;
  e.preventDefault();setZoom(st.zoom*Math.exp(-e.deltaY*(e.deltaMode?.05:.0016)),[e.clientX,e.clientY])
 },{passive:false});
 // Drag the sheet with the middle button, or with the left button when no drawing tool or pin is waiting for a click.
 let pan=null;
 area.addEventListener('pointerdown',e=>{
  const middle=e.button===1,free=e.button===0&&e.pointerType==='mouse'&&!st.adding&&!markupLayer.active()&&!e.target.closest('button,textarea,input,select,a,.textLayer,.studio-fields,.redaction-preview,.signature-placing');
  if(!middle&&!free)return;
  if(middle)e.preventDefault();
  pan={id:e.pointerId,x:e.clientX,y:e.clientY,left:area.scrollLeft,top:area.scrollTop,moved:false}
 });
 area.addEventListener('pointermove',e=>{
  if(!pan||pan.id!==e.pointerId)return;
  const dx=e.clientX-pan.x,dy=e.clientY-pan.y;
  if(!pan.moved){if(Math.hypot(dx,dy)<5)return;pan.moved=true;area.setPointerCapture(e.pointerId);area.classList.add('panning')}
  area.scrollLeft=pan.left-dx;area.scrollTop=pan.top-dy
 });
 const finish=e=>{
  if(!pan||pan.id!==e.pointerId)return;
  if(pan.moved){area.classList.remove('panning');if(area.hasPointerCapture(e.pointerId))area.releasePointerCapture(e.pointerId)}
  pan=null
 };
 area.addEventListener('pointerup',finish);area.addEventListener('pointercancel',finish);
 area.addEventListener('auxclick',e=>{if(e.button===1)e.preventDefault()});
 // A finger moves the sheet, two fingers pinch it, a long press opens the menu (touch.js). A mouse is not affected.
 sheetTouch(area,{zoom:()=>st.zoom,setZoom,drawing:()=>st.adding||markupLayer.active()||markupLayer.boxing(),
  takes:e=>!!e.target.closest?.('[data-handle],g.markup.selected'),cancelDrawing:()=>markupLayer.cancelStroke()})
}
function pinVisibility(){return pref('pins')||(inView().filter(r=>r.x!=null).length>12?'selected':'all')}
function pins(){
 queueMicrotask(()=>liveUI?.repaint());markupLayer.refreshLinks();
 const v=$('pins');if(!v)return;v.innerHTML=inView().filter(r=>r.x!=null&&(pinVisibility()==='all'||r.id===st.id)).map(r=>pinFace(r,'left:'+(r.x*100)+'%;top:'+(r.y*100)+'%',st.id===r.id?'sel':'')).join('')
}
// One face for a comment's pin on the sheet and for the tab of a text box linked to that comment.
function pinFace(r,style,cls=''){return '<button class="pin '+r.status+' '+cls+'" data-jump="'+esc(r.id)+'" style="'+style+'" title="'+esc(r.id+' · '+disposition(r)+' · '+r.text)+'" aria-label="'+esc(r.id+' '+disposition(r))+'"><span class="'+phase(r)+'"><b class="lamp">'+glyph[r.status]+'</b></span> '+esc(Object.hasOwn(st.pinRefs||{},r.id)?st.pinRefs[r.id]:r.id)+'</button>'}
function showMarkup(id,p,markup){
 // Open the sheet a markup is on and select it there.
 if(st.mode!=='sheet'||st.doc!==id||st.page!==p){st.mode='sheet';pageChange(id,p)}
 markupLayer.select(markup,id,p)
}
function locationName(r){return (doc(r.doc)?.label||'Miscellaneous')+(r.page?' · p. '+r.page:'')}
function orderKey(){return 'board.'+st.project+'.'+st.review}
function orderedBoard(rows){
 let ids=[];try{ids=JSON.parse(pref(orderKey())||'[]')}catch{}
 const order=new Map(ids.map((id,i)=>[canonicalComment(id),i]));return [...rows].sort((a,b)=>(order.get(a.id)??Infinity)-(order.get(b.id)??Infinity))
}
function arrangeBoard(){
 const tiles=document.querySelectorAll('.tile');for(const tile of tiles){
  tile.draggable=true;tile.title='Open comment or drag to change board order';
  tile.ondragstart=e=>e.dataTransfer.setData('text/plain',tile.dataset.jump);
  tile.ondragover=e=>e.preventDefault();
  tile.ondrop=e=>{e.preventDefault();const from=e.dataTransfer.getData('text/plain'),to=tile.dataset.jump;
   const ids=orderedBoard(st.rows.filter(r=>!r.page)).map(r=>r.id);
   if(from===to||!ids.includes(from))return;ids.splice(ids.indexOf(from),1);ids.splice(ids.indexOf(to),0,from);pref(orderKey(),JSON.stringify(ids));render()}
 }
}
async function compareSource(id,from){
 const a=from||current(),b=st.rows.find(x=>x.id===id);if(!a||!b)return;
 const pair=[a,b];modal('Compare linked comments','<div class="duo">'+pair.map((r,i)=>'<section><b>'+esc(r.id)+'</b><p class="muted">'+esc(locationName(r))+'</p><div class="excerpt" id="excerpt'+i+'"></div><p>'+esc(r.text)+'</p><p>'+stateTag(r)+'</p><button data-openlinked="'+esc(r.id)+'">Open comment</button></section>').join('')+'</div>');
 for(const btn of $('mb').querySelectorAll('[data-openlinked]'))btn.onclick=()=>{$('modal').close();jump(btn.dataset.openlinked,true)};
 await Promise.all(pair.map(async(r,i)=>{const target=$('excerpt'+i);if(!r.page)return;const orig=document.createElement('canvas');await drawPdf(orig,r.doc,r.page,1500);const view=document.createElement('canvas'),w=orig.width,h=orig.height,width=Math.min(w,Math.max(w*.48,650)),height=Math.min(h,width*.48),x=Math.max(0,Math.min(w-width,(r.x??.5)*w-width*.46)),y=Math.max(0,Math.min(h-height,(r.y??.5)*h-height*.55));view.width=width;view.height=height;view.getContext('2d').drawImage(orig,x,y,width,height,0,0,width,height);target.replaceChildren(view)}));
}
function ownerOptions(){
 $('review-owners').innerHTML=[...new Set(st.rows.map(r=>r.owner).filter(Boolean))].map(x=>'<option value="'+esc(x)+'">').join('')
}
function sheetTitle(d){return st.rows.find(r=>r.doc===st.doc&&r.page===st.page&&r.meta.sheet_title)?.meta.sheet_title||d.label}
function pageOptions(d){
 const counts=new Map();
 for(const r of filtered())if(r.doc===st.doc)counts.set(r.page,(counts.get(r.page)||0)+1);
 return d.pages.map((_,i)=>option(i+1,'Page '+(i+1)+' · '+(counts.get(i+1)||0)+' comments',st.page)).join('')
}
function render(){
 queueMicrotask(()=>{studio?.refresh();liveUI?.repaint()});
 sheetCards.detach();markupLayer.detach();
 ownerOptions();
 assistant?.update();const seq=++renderSeq;sidebar();const rev=st.catalog.reviews.find(r=>r.id===st.review);$('context').textContent=rev?.name||'Workspace';retitle();$('title').textContent=modes[st.mode];$('headtools').innerHTML='';
 // The PDF, Sheet, Comments, Markup and Measure modules belong to an open sheet. The others serve every view.
 const d=st.review&&st.mode==='sheet'?doc(st.doc):null,onSheet=!!d?.pages.length;
 modules.sheetMode(onSheet);
 pagesUI.show(onSheet?{review:st.review,doc:d.id,sha:d.sha256,name:d.name,label:d.label||d.name,pages:d.pages,page:st.page}:null);
 tools.refresh();
 if(!onSheet)for(const id of ['pdf','sheet','comments'])modules.body(id).replaceChildren();
 if(!st.review){$('body').innerHTML='<div class="empty">Create a review in Workspace to begin.</div>';return}
 if(st.mode==='sheet'){
  if(!onSheet){$('body').innerHTML='<div class="empty">This review has no PDF yet.<button data-addpdf class="primary">＋ Add a PDF</button></div>';return}
  const name=sheetTitle(d);$('title').textContent=name;
  modules.body('pdf').innerHTML='<div class="toolbar"><select id="docpick" aria-label="Source PDF" title="The PDFs of this review">'+st.docs.filter(s=>s.pages.length).map(s=>option(s.id,s.label,st.doc)).join('')+'</select><button data-marks class="'+(st.marks?'on':'')+'" aria-pressed="'+st.marks+'" title="Show or hide embedded PDF marks that are not editable here">PDF marks</button>'+(rev&&!rev.project?'':'<button data-addpdf title="Add another PDF to this review">＋ Add PDF</button><button data-removepdf title="Remove this PDF from the review">Remove</button>')+'</div>';
  modules.body('sheet').innerHTML='<div class="toolbar"><button data-page="-1" aria-label="Previous page">‹</button><select id="pagepick" aria-label="Choose page">'+pageOptions(d)+'</select><button data-page="1" aria-label="Next page">›</button><button data-zoom="-1" aria-label="Zoom out" title="Zoom out. Ctrl + mouse wheel zooms at the pointer.">−</button><button data-zoom="0" title="Fit page width">'+Math.round(st.zoom*100)+'%</button><button data-zoom="1" aria-label="Zoom in" title="Zoom in. Ctrl + mouse wheel zooms at the pointer. Drag the sheet to move around.">+</button><span class="sheet-name" title="'+esc(name)+'">'+(name===d.label?'':esc(name))+'</span></div>';
  const pinMode=pinVisibility();
  modules.body('comments').innerHTML='<div class="toolbar"><select id="pinmode" aria-label="Pin visibility">'+option('all','All pins',pinMode)+option('selected','Selected pin',pinMode)+'</select><button data-prev title="Previous matching comment across sheets">← Previous comment</button><button data-next title="Next matching comment across sheets">Next comment →</button><button class="primary" data-addpin>'+(st.adding?'Cancel pin':'＋ Add pin')+'</button></div>'+
   '<div class="cell-controls"><span class="kicker">Comment panels</span><button data-expand title="Open every matching comment on this page with its details">Expand all</button><button data-collapse title="Close every comment card on this page">Collapse all</button><span class="control-divider"></span><button data-arrange>Dock panels</button><button data-free>Free float</button><span class="cell-count" aria-live="polite"></span></div>';
  $('pinmode').onchange=e=>{pref('pins',e.target.value);pins()};
  $('body').innerHTML='<div class="sheet"><div class="stage '+(st.adding?'adding':'')+'" id="stage"><div class="scroll" id="scroll"><div class="sheetpaper" id="paper"><div class="pins" id="pins"></div></div></div><div id="slot"></div></div></div>';
  if(st.adding)markupLayer.setTool('select');
  if(markupLayer.bar.parentElement!==modules.body('markup'))modules.body('markup').append(markupLayer.bar);
  if(markupLayer.measureBar.parentElement!==modules.body('measure'))modules.body('measure').append(markupLayer.measureBar);
  pins();const page=sheetPage();sheetCards.mount($('stage'),page,inView());
  markupLayer.mount($('paper'),{review:st.review,doc:st.doc,page:st.page,pages:d.pages.length,w:d.pages[st.page-1].w,h:d.pages[st.page-1].h});paint(seq);
  $('scroll').scrollLeft=page.scrollX;$('scroll').scrollTop=page.scrollY;
  sheetNavigation($('scroll'));
  $('docpick').onchange=e=>pageChange(e.target.value,1);$('pagepick').onchange=e=>pageChange(st.doc,Number(e.target.value));
  $('paper').onclick=safe(async e=>{
   if(!st.adding||e.target.closest('button'))return;
   const b=$('paper').getBoundingClientRect(),point={doc:st.doc,page:st.page,x:(e.clientX-b.left)/b.width,y:(e.clientY-b.top)/b.height};
   if(!st.placing){createDialog(point);return}
   const move=st.placing;st.placing=null;st.adding=false;
   try{await api('comment_update',{...move,changes:point});await sync();jump(move.id,true);flash('Pin placed for '+move.id)}catch(err){render();throw err}
  });
 }else if(st.mode==='misc'){
  $('headtools').innerHTML='<button data-newmisc class="primary">＋ New comment</button>';
  const rows=orderedBoard(inView());$('body').innerHTML='<div class="matrixspace" id="stage"><div class="matrixscroll"><div class="gridwrap"><div class="matrix">'+rows.map(r=>'<button class="tile '+r.status+' '+(st.id===r.id?'sel':'')+'" data-jump="'+esc(r.id)+'"><span class="tilehead"><b class="id">'+esc(r.id)+'</b>'+stateTag(r)+'</span><p>'+esc(r.title||r.text)+'</p><small>'+esc(r.owner||'Unassigned')+(r.ai?' · AI Agent':'')+' · '+esc(doc(r.doc)?.label||'No source')+'</small></button>').join('')+'</div>'+(!rows.length?'<div class="empty">No off-sheet comments match these filters.</div>':'')+'</div></div><div id="slot"></div></div>';showCard();arrangeBoard();
 }else if(st.mode==='register'){
  $('headtools').innerHTML='<button data-newmisc>＋ New comment</button><button id="view-export">Export view</button><a href="/export/'+encodeURIComponent(st.review)+'/xlsx">Export full review</a>';const rows=filtered();
  $('view-export').textContent='Export view ('+rows.length+')';$('view-export').onclick=safe(()=>exportView(rows));
  $('body').innerHTML='<div class="list"><div class="summary">'+Object.entries(states).map(([k,t])=>'<div><small><i class="signal '+k+'"></i> '+t+'</small><strong>'+rows.filter(r=>r.status===k).length+'</strong></div>').join('')+'</div><table><thead><tr><th>ID</th><th>Comment</th><th>Source</th><th>Assigned to</th><th>Disposition</th></tr></thead><tbody>'+rows.map(r=>'<tr><td><button class="jump" data-jump="'+esc(r.id)+'">'+esc(r.id)+'</button></td><td>'+esc(short(r.title||r.text,150))+'</td><td>'+esc(locationName(r))+'</td><td>'+esc(r.owner||'—')+(r.ai?' · AI Agent':'')+'</td><td>'+stateTag(r)+'</td></tr>').join('')+'</tbody></table>'+(!rows.length?'<div class="empty">No matching comments.</div>':'')+'</div>';
 }else if(st.mode==='inbox'){
  const items=filtered().filter(r=>r.ai&&phase(r));
  $('body').innerHTML='<div class="list inbox">'+[['needs_input','Needs your review'],['queued','Ready for AI'],['working','In progress']].map(([key,label])=>{
   const group=items.filter(r=>phase(r)===key);
   return '<section><h2>'+label+' <small>'+group.length+'</small></h2>'+group.map(r=>'<div class="inbox-row"><button data-conversation="'+esc(r.id)+'"><b>'+esc(r.id)+'</b><span>'+esc(short(r.title||r.text,120))+'</span></button>'+(key==='queued'?'<button data-run="'+esc(r.id)+'">Run with assistant</button>':'')+'</div>').join('')+(!group.length?'<p>No matching hand-offs.</p>':'')+'</section>'
  }).join('')+'</div>';
 }else{
  $('headtools').innerHTML='<a href="/export/'+encodeURIComponent(st.review)+'/jsonl">Export activity</a>';
  $('body').innerHTML='<div class="list"><div class="toolbar"><label><input type="checkbox" id="imports"> Include project intake</label><button id="refreshlog">Refresh</button></div><div class="history" id="log"></div></div>';
  $('imports').onchange=safe(showActivity);$('refreshlog').onclick=safe(showActivity);safe(showActivity)()
 }
}
// The window is named after what it shows, so that several windows can be told apart on the taskbar.
function retitle(){
 const rev=document.body.classList.contains('home-open')?null:st.catalog.reviews.find(r=>r.id===st.review);
 const title=(rev?rev.name+' - ':'')+'MarkZeroPDF';
 if(document.title!==title)document.title=title
}
new MutationObserver(()=>{retitle();tools.refresh()}).observe(document.body,{attributes:true,attributeFilter:['class']});
function shareView(){
 if(!controller||!st.review)return;
 controller.report({action:'view',review:st.review,mode:st.mode,...(st.mode==='sheet'&&st.doc?{doc:st.doc,page:st.page}:{}),...(st.id?{id:st.id}:{})})
}
function pageChange(id,p){st.placing=null;pref('doc.'+st.review,id);pref('page.'+st.review+'.'+id,p);st.doc=id;st.page=Math.max(1,Math.min(doc(id).pages.length,p));st.adding=false;st.id='';st.xy=null;chooseInitial();render();shareView()}
function jump(id,reveal=false){
 id=canonicalComment(id);
 st.placing=null;
 const r=st.rows.find(x=>x.id===id);if(!r)return;
 if(reveal&&!filtered().some(x=>x.id===id)){st.q='';st.scope=r.scope;st.ai=false;st.status='*';$('onlyai').checked=false;$('query').value='';setScopeList()}
 const m=r.page?'sheet':'misc',same=st.mode===m&&st.doc===r.doc&&st.page===r.page;
 st.id=id;st.tab='review';st.mode=m;st.adding=false;if(r.page){st.doc=r.doc;st.page=r.page}
 if(m==='sheet'){const page=sheetPage();if(page.grid&&!page.compare)page.windows.clear();sheetCards.open(page,id,pref('compact')==='1');pref('doc.'+st.review,r.doc);pref('page.'+st.review+'.'+r.doc,r.page)}
 if(same&&m==='sheet'){
  const previous=$('stage').classList.contains('organized');
  sidebar();pins();sheetCards.sync(inView());sheetCards.highlight(true);
  if(previous!==$('stage').classList.contains('organized'))paint(++renderSeq)
 }else{render();if(m==='sheet')sheetCards.highlight(true)}
 shareView()
}
function draft(r,review=st.review){
 const k=review+'/'+r.id;
 if(!drafts.has(k)){
  const base={status:r.status,owner:r.owner,due:r.due||"",ai:r.ai,notes:r.notes,response:r.response};
  drafts.set(k,{version:r.version,base,values:{...base},dirty:false});
 }
 return drafts.get(k)
}
function displayEvent(e){
 const before=e.action==='comment.delete'&&e.changes.before;
 const changes=before?'<p><b>Deleted comment</b> '+esc(short(before.title||before.text||'',360))+'</p><p>'+esc(before.doc||'Off-sheet')+(before.page?' · p. '+esc(before.page):'')+'</p>':
  e.action==='comment.renumber'?'<p><b>Pin number</b> '+esc(e.changes.old_id)+' → '+esc(e.changes.new_id)+'</p>':
  e.action==='comment.update'?Object.entries(e.changes).map(([k,v])=>'<p><b>'+esc(k)+'</b> '+esc(typeof v.before==='object'?JSON.stringify(v.before):v.before===''?'(empty)':v.before)+' → '+esc(typeof v.after==='object'?JSON.stringify(v.after):v.after===''?'(empty)':v.after)+'</p>').join(''):'';
 let message='';
 if(e.action.startsWith('markup.')){
  // Show what was drawn in words. The outline itself stays in the exported activity log.
  const c=e.changes,verb={'markup.create':'Drew','markup.update':'Edited','markup.delete':'Erased'}[e.action]||'Changed';
  const words=(c.after?.text??c.before?.text)||'';
  message='<p><b>'+verb+' '+esc(c.type||'markup')+'</b> '+esc(doc(c.doc)?.label||c.doc||'')+(c.page?' · p. '+esc(c.page):'')+(e.action==='markup.update'?' · '+esc(Object.keys(c.after||{}).join(', ')):'')+(words?'<br>'+esc(short(words,300)):'')+'</p>'
 }
 if(e.action==='scale.set'){
  const c=e.changes,count=c.pages?.length||1;
  message='<p><b>'+(c.after?'Set the sheet scale':'Removed the sheet scale')+'</b> '+esc(doc(c.doc)?.label||c.doc||'')+' · '+(count>1?count+' sheets':'p. '+esc(c.page))+(c.after?'<br>'+esc(c.after.label):'')+'</p>'
 }
 if(e.action==='chat.message')message='<p>'+esc(e.changes.text)+'</p>';
 if(e.action==='chat.delete')message='<p>Deleted pending message #'+esc(e.changes.seq)+'</p>';
 if(e.action==='chat.received'){
  const count=e.changes.sequences.length;
  message='<p>Hand-off agent received '+count+(count===1?' message.':' messages.')+'</p>'
 }
 return '<div class="event"><b>'+esc(e.entity)+'</b> · '+esc(e.action)+'<br><small>'+esc(e.actor)+' · '+esc(e.client)+' · '+esc(new Date(e.at).toLocaleString())+' · #'+e.seq+'</small>'+changes+message+'</div>'
}
async function showActivity(){const n=++historySeq,rev=st.review,include=$('imports').checked;let all=[],after=0;do{const chunk=await api('events_list',{review:rev,after,limit:1000});all.push(...chunk);if(chunk.length<1000)break;after=chunk.at(-1).seq}while(true);
 if(n!==historySeq||!$('log')||rev!==st.review)return;const ids=new Set(filtered().map(r=>r.id));all=all.filter(e=>(ids.has(canonicalComment(e.entity))||!st.rows.some(r=>r.id===canonicalComment(e.entity)))&&(include||!['comment.import','source.add','project.create','review.create'].includes(e.action))).reverse();
 $('log').innerHTML=all.map(displayEvent).join('')||'<div class="empty">No review edits match yet. Enable project intake to see imported records.</div>'
}
function connect(comment){
 return accountDialog({api,modal,escape:esc,review:st.review,comment,onStarted:async()=>{await sync();openConversation(comment.id);flash('Assistant claimed '+comment.id)}})
}
function openConversation(id){
 id=canonicalComment(id);
 jump(id,true);
 if(st.id!==id)return;
 if(st.mode==='sheet'){
  const state=sheetPage().windows.get(id);state.compact=false;state.tab='chat';sheetCards.redrawCard(id)
 }else{st.compact=false;st.tab='chat';showCard()}
}
async function exportView(rows){
 const review=st.review;
 const response=await fetch('/api/export_view',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({review,ids:rows.map(r=>r.id)})});
 if(!response.ok)throw new Error((await response.json()).error);
 const url=URL.createObjectURL(await response.blob()),link=document.createElement('a');
 link.href=url;link.download=review+'-view.xlsx';link.click();setTimeout(()=>URL.revokeObjectURL(url),30000)
}
function sourceLinks(message,review){
 const matches=message.matchAll(/(?:https?:\/\/(?:127\.0\.0\.1|localhost)(?::\d+)?)?\/file\/([A-Za-z0-9_.-]+)\/([A-Za-z0-9_.-]+?)(?:#page=(\d+))?(?=[\s),;\]<>]|[.!?](?:\s|$)|$)/g);
 return [...matches].filter(m=>m[1]===review&&doc(m[2])).map(m=>({at:m.index,length:m[0].length,id:m[2],page:Number(m[3])||0,url:file(m[2],review)+(m[3]?'#page='+m[3]:'')}))
}
function linkedMessage(message,review){
 let end=0,out='';
 for(const hit of sourceLinks(message,review)){
  out+=esc(message.slice(end,hit.at))+'<a target="_blank" rel="noopener" href="'+esc(hit.url)+'">'+esc(hit.id+(hit.page?' · page '+hit.page:''))+'</a>';
  end=hit.at+hit.length
 }
 return out+esc(message.slice(end))
}
async function showCitations(node,r,review){
 const target=node.querySelector('[data-cited]');
 try{
  const packet=await api('handoff_context',{review,id:r.id});
  if(!node.isConnected||review!==st.review)return;
  const links=new Map();
  for(const m of packet.chat)for(const hit of sourceLinks(m.text,review)){
   if(hit.id!==r.doc||hit.page!==r.page)links.set(hit.url,hit)
  }
  for(const hit of links.values()){
   const a=document.createElement('a');a.className='evidence-link';a.target='_blank';a.rel='noopener';a.href=hit.url;
   a.textContent='Open cited source · '+(doc(hit.id)?.label||hit.id)+(hit.page?' · p. '+hit.page:'');target.append(a)
  }
 }catch(e){target.textContent='Could not load chat citations. '+e.message}
}
function pickPin(r){
 const docs=st.docs.filter(d=>d.pages.length);if(!r||!docs.length)return;
 modal('Place pin · '+r.id,'<form id="pin-target"><label class="field">PDF<select name="doc">'+docs.map(d=>option(d.id,d.label,r.doc||st.doc)).join('')+'</select></label><label class="field">Page<input name="page" type="number" min="1" required></label><button class="primary">Choose location on sheet</button></form>');
 const f=$('pin-target'),page=f.elements.page,source=f.elements.doc;
 function pages(){page.max=doc(source.value).pages.length;page.value=Math.min(Number(page.max),source.value===r.doc?r.page||1:1)}
 pages();source.onchange=pages;f.onsubmit=e=>{e.preventDefault();$('modal').close();st.mode='sheet';pageChange(source.value,Number(page.value));st.placing={review:st.review,id:r.id,version:r.version};st.adding=true;render();flash('Click the drawing to place '+r.id)}
}
function sourceTab(r){
 // The register and the marked drawing can be different source revisions.
 const meta=r.meta||{},src=doc(meta.provenance_doc||r.doc);const attrs=[['Comment origin',meta.origin==='ai_finding'?'AI-generated finding':meta.origin==='reviewer_markup'?'Original reviewer markup':''],['Location',r.location],['Scope',r.scope],['Reviewer',r.reviewer],['Source date',meta.source_date],['Source review status',meta.source_review_status],['Markup context',meta.context],['Discipline',meta.category],['Source reference',meta.source_id],['PDF annotation IDs',meta.xrefs?.join(', ')],['Pin · page fractions',r.x==null?'':r.x.toFixed(4)+', '+r.y.toFixed(4)],['Source SHA-256',src?.sha256]];
 const prior=meta.carried_from;
 const priorLink=prior?'<button data-original-review="'+esc(prior.review)+'" data-original-id="'+esc(prior.id)+'">Open original comment · '+esc(prior.id)+'</button>':'';
 return (st.docs.some(d=>d.pages.length)?'<button data-repin="'+esc(r.id)+'">'+(r.page?'Move pin':'Place on sheet')+'</button>':'')+priorLink+(r.page?'<a class="evidence-link" target="_blank" rel="noopener" href="'+file(r.doc)+'#page='+r.page+'">Open marked sheet · '+esc(r.doc)+' p. '+r.page+'</a>':'')+'<div data-cited></div><dl class="meta">'+(src?'<dt>Original file</dt><dd><a target="_blank" rel="noopener" href="'+file(src.id)+'">'+esc(src.name)+'</a></dd>':'')+attrs.filter(a=>a[1]).map(([k,v])=>'<dt>'+k+'</dt><dd>'+esc(v)+'</dd>').join('')+'</dl>'+ (meta.evidence_id&&doc(meta.evidence_id)?'<a target="_blank" href="'+file(meta.evidence_id)+'"><img class="evidencepic" src="'+file(meta.evidence_id)+'" alt="Register evidence '+esc(meta.evidence_id)+'"></a>':'')+
 (r.linked.length?'<div class="group"><small>Related comments</small><div class="actions">'+r.linked.filter(id=>st.rows.some(x=>x.id===id)).map(id=>'<button data-related="'+esc(id)+'">'+esc(id)+'</button>'+(r.page&&st.rows.find(x=>x.id===id)?.page?'<button data-compare="'+esc(id)+'">Compare '+esc(id)+'</button>':'')).join('')+'</div></div>':'');
}
function claimedChatView(review,id){
 const claim=work.get(id);
 return Boolean(controller&&st.review===review&&st.id===id&&!document.hidden&&!document.body.classList.contains('home-open')&&
  claim?.kind==='agent'&&claim.worker===controller.name&&claim.expires*1000>Date.now())
}
function mountChat(root,r,review){
 const key=review+'/'+r.id;
 const draft=chatDrafts.get(key)||{text:'',request:crypto.randomUUID(),sending:false};
 chatDrafts.set(key,draft);
 root.innerHTML='<p class="handoff-chat-intro">Messages for the hand-off agent assigned to this comment.</p><div class="chat-thread" role="log" aria-label="AI Agent Chat messages"><p data-chat-empty hidden>No messages yet.</p></div><label class="field">Your message<textarea data-chat-text maxlength="12000" placeholder="Send instructions or reply to the assigned agent"></textarea></label><p class="err" role="status" data-chat-error></p><div class="actions"><button class="primary" data-send>Send</button><button data-resume title="Copy instructions for a new agent session">Copy resume prompt</button></div>';
 const thread=root.querySelector('.chat-thread'),input=root.querySelector('textarea'),send=root.querySelector('[data-send]'),err=root.querySelector('[data-chat-error]');
 const messages=new Map(),deleting=new Set();
 const deliveryLabels={pending:'Pending delivery',received:'Received by hand-off agent',prior_work:'Prior hand-off activity'};
 let refreshPromise=null,refreshAgain=false;
 function renderMessages(rows){
  const follow=messages.size===0||thread.scrollHeight-thread.scrollTop-thread.clientHeight<24;
  const visible=new Set(rows.map(m=>m.seq));
  for(const [seq,article] of messages){
   if(!visible.has(seq)){article.remove();messages.delete(seq)}
  }
  for(const m of rows){
   let article=messages.get(m.seq);
   if(!article){
    article=document.createElement('article');
    article.className='chat-message'+(m.role==='agent'?' from-agent':'');
    article.dataset.messageSeq=m.seq;
    const sender=m.role==='agent'?(m.kind==='question'?'Hand-off agent · Question':'Hand-off agent'):m.client==='workspace-assistant'?'Workspace assistant':'Reviewer';
    article.innerHTML='<div class="chat-byline"><strong>'+esc(m.actor)+'</strong><small>'+sender+' · '+esc(new Date(m.at).toLocaleString())+'</small></div><p>'+linkedMessage(m.text,review)+'</p><div class="chat-delivery"></div>';
    messages.set(m.seq,article);thread.append(article);
   }
   if(article.dataset.delivery!==m.delivery){
    article.dataset.delivery=m.delivery;
    const footer=article.querySelector('.chat-delivery');
    footer.textContent=deliveryLabels[m.delivery]||'';
    footer.title=m.delivery==='prior_work'?'The agent worked on this comment before delivery receipts were available.':'';
    if(m.deletable){
     const button=document.createElement('button');button.type='button';button.dataset.chatDelete=m.seq;button.textContent='Delete';
     button.setAttribute('aria-label','Delete pending message: '+short(m.text,70));
     button.disabled=deleting.has(m.seq);footer.append(button)
    }
   }
  }
  thread.querySelector('[data-chat-empty]').hidden=rows.length>0;
  if(follow)thread.scrollTop=thread.scrollHeight
 }
 root.refreshChat=()=>{
  refreshAgain=true;
  if(!refreshPromise)refreshPromise=(async()=>{
   do{
    refreshAgain=false;
    const revision=work.get(r.id)?.chat_revision||0;
    const rows=[];let after=0,page,workerView;
    do{
     workerView=claimedChatView(review,r.id);
     const headers=workerView?{...controller.headers,'X-Chat-View':'sync'}:undefined;
     page=await request('chat_list',{review,id:r.id,after},headers);
     if(!root.isConnected)return;
     rows.push(...page);if(page.length)after=page.at(-1).seq;
    }while(page.length===250);
    renderMessages(rows);root.dataset.chatRevision=String(revision);root.dataset.workerView=String(workerView);
   }while(refreshAgain);
  })().catch(e=>{err.textContent=e.message}).finally(()=>{refreshPromise=null});
  return refreshPromise
 };
 thread.onclick=safe(async event=>{
  const button=event.target.closest('[data-chat-delete]');if(!button)return;
  const seq=Number(button.dataset.chatDelete);if(deleting.has(seq))return;
  deleting.add(seq);button.disabled=true;err.textContent='';
  try{
   await api('chat_delete',{review,id:r.id,seq});
   flash('Pending message deleted')
  }catch(e){err.textContent=e.message;flash(e.message)}
  finally{
   deleting.delete(seq);
   if(root.isConnected)await root.refreshChat();
   button.disabled=false;
   if(st.review===review)await sync()
  }
 });
 input.value=draft.text;
 const indicate=()=>{send.disabled=draft.sending||!input.value.trim();input.disabled=draft.sending};
 indicate();
 input.oninput=()=>{draft.text=input.value;draft.request=crypto.randomUUID();indicate()};
 send.onclick=safe(async()=>{
  if(draft.sending||!draft.text.trim())return;
  draft.sending=true;indicate();err.textContent='';
  try{
   await api('chat_post',{review,id:r.id,message:draft.text,request_id:draft.request});
   draft.text='';draft.request=crypto.randomUUID();input.value='';
   const currentRoot=Array.from(document.querySelectorAll('.card')).find(n=>n.dataset.comment===r.id)?.querySelector('[data-chat]');
   if(currentRoot&&currentRoot!==root&&st.review===review){
    const other=currentRoot.querySelector('textarea');other.value='';other.disabled=false;currentRoot.querySelector('[data-send]').disabled=true
   }
   await root.refreshChat();await sync();flash('Message saved to '+r.id)
  }catch(e){err.textContent=e.message;flash(e.message)}finally{draft.sending=false;indicate()}
 });
 root.querySelector('[data-resume]').onclick=safe(async()=>{
  const text='Use MarkZeroPDF at '+location.origin+' and its /guide. Resume review '+review+', comment '+r.id+'. Report your actual review target and draft changes with agent_focus as you work. Read comment_get. If queued and assigned to AI, claim using work_claim. Read the full AI Agent Chat with chat_list and your claim token to receive pending instructions, then continue from the latest feedback.';
  await navigator.clipboard.writeText(text);flash('Resume prompt copied')
 });
 root.refreshChat();
}
function makeCard(r,ui){
 const review=st.review,key=review+'/'+r.id,d=draft(r,review),v=d.values;
 const node=document.createElement('article'),onSheet=st.mode==='sheet';
 node.className='card '+r.status+(ui.compact?' compact':ui.dock?' dock':'');
 node.dataset.comment=r.id;
 node.setAttribute('aria-label','Comment '+r.id);
 const foldLabel=ui.compact?'Expand details':'Collapse card';
 const close=onSheet?'<button data-closecell title="Close card" aria-label="Close card">×</button>':'';
 const trash='<button data-deletecomment title="'+(r.x!=null?'Delete this pin or comment':'Delete this comment')+'" aria-label="Delete '+esc(r.id)+'"><svg viewBox="0 0 20 20" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 6h12M8 6V4h4v2M6 6l1 10h6l1-10M9 9v5M11 9v5"/></svg></button>';
 const choices=Object.entries(states).filter(([k])=>k!=='needs_input'||v.status===k).map(([k,t])=>option(k,glyph[k]+' '+t,v.status)).join('');
 const editor='<label class="field">Disposition<select data-field="status">'+choices+'</select></label>'+
  '<label class="field">Due date<input type="date" data-field="due" value="'+esc(v.due||'')+'"></label>'+
  '<label class="field">Assigned to<input data-field="owner" maxlength="250" list="review-owners" placeholder="Name or team" value="'+esc(v.owner)+'"></label>'+
  '<label class="ai"><input type="checkbox" data-field="ai" '+(v.ai?'checked':'')+'> Assign to AI Agent</label>'+
  '<label class="field">Notes<textarea data-field="notes" placeholder="What is pending or needs follow-up?">'+esc(v.notes)+'</textarea></label>'+
  '<label class="field">Response<textarea data-field="response" placeholder="Record the action taken or reason for disagreement">'+esc(v.response)+'</textarea></label>'+
  '<p class="err" role="status" data-editerror></p>';
 const tabs='<div class="cardnav">'+['review','chat','source','history'].map(k=>'<button data-tab="'+k+'" class="'+(ui.tab===k?'on':'')+'">'+(k==='chat'?'AI Agent Chat':k[0].toUpperCase()+k.slice(1))+'</button>').join('')+'</div>';
 const foot=!ui.compact&&ui.tab==='review'?'<div class="cardfoot"><small data-savehint></small><button class="primary" data-save>Save changes</button></div>':'';
 node.innerHTML='<div class="cardbar"><span class="grip">⠿</span><b class="id" title="'+esc(r.id)+'" aria-label="'+esc(r.id)+'">'+esc(r.id.length>12&&Object.hasOwn(st.pinRefs||{},r.id)?st.pinRefs[r.id]:r.id)+'</b>'+stateTag(r)+'<span class="grow"></span><button data-dock title="Dock or float" aria-label="Dock or float">◧</button><button data-fold title="'+foldLabel+'" aria-label="'+foldLabel+'" aria-expanded="'+!ui.compact+'">'+(ui.compact?'＋':'−')+'</button>'+trash+close+'</div>'+
  '<div class="cardbody"><p class="commenttext">'+esc(r.text)+'</p><div class="subtitle">'+esc(r.owner||'Unassigned')+(r.ai?' · AI Agent':'')+(r.reviewer?' · '+esc(r.reviewer):'')+'</div>'+
  (ui.compact?'':tabs+(ui.tab==='review'?editor:ui.tab==='source'?sourceTab(r):ui.tab==='chat'?'<div data-chat></div>':'<div class="history" data-history></div>'))+'</div>'+foot;
 if(ui.tab==='source'&&!ui.compact)showCitations(node,r,review);
 if(r.ai&&phase(r)==='queued'&&!ui.compact&&['review','chat'].includes(ui.tab)){
  const run=document.createElement('button');run.dataset.run=r.id;run.textContent='Run with assistant';node.querySelector('.cardnav').after(run);
 }
 if(ui.tab==='chat'&&!ui.compact)mountChat(node.querySelector('[data-chat]'),r,review);
 if(!ui.compact&&ui.tab==='review'&&r.status==='handoff'){
  const action=document.createElement('button');
  const held=humanClaims.has(key), active=phase(r)==='working';
  action.textContent=held?'Stop my work':active?disposition(r):'Start my work';
  action.disabled=active&&!held;
  action.onclick=safe(async()=>{
   if(held){await api('work_release',{review,id:r.id,token:humanClaims.get(key).token});humanClaims.delete(key)}
   else{const w=await api('work_claim',{review,id:r.id,kind:'human'});humanClaims.set(key,{...w,review})}
   await sync()
  });
  node.querySelector('.cardnav').after(action);
 }
 const save=node.querySelector('[data-save]');
 if(save){
  function indicate(){
   save.disabled=!d.dirty||d.saving;
   node.querySelector('[data-savehint]').textContent=d.saving?'Saving…':d.dirty?'Unsaved changes':'Revision '+r.version;
  }
  indicate();
  node.addEventListener('input',e=>{
   const field=e.target.dataset.field;if(!field)return;
   d.values[field]=field==='ai'?e.target.checked:e.target.value;
   controller?.report({action:'draft',review,id:r.id,field,text:String(d.values[field])},true);
   if(field==='status'&&d.values.status==='handoff'&&r.status!=='handoff'){
    d.values.ai=true;node.querySelector('[data-field=ai]').checked=true;
   }
   d.dirty=Object.keys(d.base).some(k=>d.values[k]!==d.base[k]);
   indicate();
  });
  save.onclick=safe(async()=>{
   if(d.saving)return;
   const submitted={...d.values};
   d.saving=true;indicate();
   try{
    const updated=await api('comment_update',{review,id:r.id,version:d.version,changes:submitted});
    const later=Object.entries(d.values).filter(([k,val])=>val!==submitted[k]);
    drafts.delete(key);
    if(later.length){const next=draft(updated,review);Object.assign(next.values,Object.fromEntries(later));next.dirty=true}
    if(st.review===review){st.rows[st.rows.findIndex(row=>row.id===r.id)]=updated;chooseInitial();render()}
    flash('Saved '+r.id);
   }catch(e){
    d.saving=false;indicate();
    if(st.review!==review)return;
    const live=Array.from(document.querySelectorAll('.card')).find(n=>n.dataset.comment===r.id);
    const error=live?.querySelector('[data-editerror]');if(error)error.textContent=e.message;else flash(e.message);
    if(e.status!==409)return;
    const fresh=await api('comment_get',{review,id:r.id});
    if(st.review!==review)return;
    const localChanges=Object.fromEntries(Object.entries(d.values).filter(([k,val])=>val!==d.base[k]));
    modal('Resolve concurrent edit · '+r.id,'<p>The saved record is now revision '+fresh.version+'. Compare your edited fields before applying them.</p>'+
     Object.entries(localChanges).map(([k,val])=>'<div class="block"><b>'+esc(k)+'</b><p>Saved · '+esc(fresh[k])+'</p><p>Your draft · '+esc(val)+'</p></div>').join('')+
     '<div class="actions"><button id="takefresh">Use saved record</button><button id="rebase">Keep my edited fields</button></div>');
    const finish=keep=>{
     drafts.delete(key);st.rows[st.rows.findIndex(row=>row.id===r.id)]=fresh;
     if(keep){const next=draft(fresh,review);Object.assign(next.values,localChanges);next.dirty=Object.keys(localChanges).some(k=>localChanges[k]!==fresh[k])}
     $('modal').close();chooseInitial();render()
    };
    $('rebase').onclick=()=>finish(true);$('takefresh').onclick=()=>finish(false)
   }
  })
 }
 if(ui.tab==='history'&&!ui.compact){
  const history=node.querySelector('[data-history]');
  api('events_list',{review,id:r.id,latest:true,limit:1000}).then(events=>{if(history.isConnected)history.innerHTML=events.map(displayEvent).join('')}).catch(e=>flash(e.message))
 }
 return node
}
function showCard(){
 const slot=$('slot'),r=current();if(!slot)return;
 if(!r){slot.replaceChildren();return}
 const node=makeCard(r,st);node.id='card';slot.replaceChildren(node);
 if(st.xy&&!st.dock)position(st.xy.x,st.xy.y);
 const grip=node.querySelector('.cardbar');
 grip.onpointerdown=e=>{
  if(e.target.closest('button')||st.dock&&!st.compact||innerWidth<=760)return;
  const b=node.getBoundingClientRect(),s=$('stage').getBoundingClientRect(),ox=e.clientX-b.left,oy=e.clientY-b.top;
  grip.setPointerCapture(e.pointerId);grip.onpointermove=m=>position(m.clientX-s.left-ox,m.clientY-s.top-oy);
  grip.onpointerup=grip.onpointercancel=()=>{grip.onpointermove=null}
 }
}
function position(x,y){const p=$('card'),s=$('stage');if(!p||!s||innerWidth<=760)return;st.xy={x:Math.max(0,Math.min(x,s.clientWidth-p.offsetWidth)),y:Math.max(0,Math.min(y,s.clientHeight-p.offsetHeight))};Object.assign(p.style,{left:st.xy.x+'px',top:st.xy.y+'px',right:'auto'})}
function modal(title,html){$('mt').textContent=title;$('mb').innerHTML=html;if(!$('modal').open)$('modal').showModal()}
// Delete from an open card. A pinned comment can lose only its pin and stay in the register, or go with its pin.
function confirmDelete(r){
 const review=st.review,pinned=r.x!=null;
 modal('Delete · '+r.id,'<p><b>'+esc(r.id)+'</b> · '+esc(short(String(r.title||r.text||''),160))+'</p>'+
  '<p class="muted">'+(pinned?'<b>Remove pin only</b> takes the pin off the sheet and keeps the comment in the Register. <b>Delete comment</b> removes the comment and its pin.':'<b>Delete comment</b> removes it from the review.')+' The activity log keeps a record.</p>'+
  '<div class="actions">'+(pinned?'<button id="unpin-only">Remove pin only</button>':'')+'<button id="delete-comment" class="danger">Delete comment</button><button id="delete-cancel">Cancel</button></div><p class="err" role="status" id="delete-error"></p>');
 const buttons=()=>$('mb').querySelectorAll('button');
 const run=fn=>async()=>{
  for(const b of buttons())b.disabled=true;
  try{await fn()}catch(e){$('delete-error').textContent=e.message;for(const b of buttons())b.disabled=false}
 };
 const done=async message=>{
  $('modal').close();
  if(st.mode==='sheet')sheetPage().windows.delete(r.id);
  await sync();render();flash(message);
 };
 if(pinned)$('unpin-only').onclick=run(async()=>{await api('comment_update',{review,id:r.id,version:r.version,changes:{x:null,y:null}});await done('Removed the pin from '+r.id)});
 $('delete-comment').onclick=run(async()=>{await api('comment_delete',{review,id:r.id,version:r.version});drafts.delete(review+'/'+r.id);await done('Deleted '+r.id)});
 $('delete-cancel').onclick=()=>$('modal').close();
}
function createDialog(anchor={}){
 if(!st.review)return flash('Create a review first');
 modal(anchor.page?'New sheet comment':'New miscellaneous comment','<form id="newform"><label class="field">Comment<textarea id="newtext" required autofocus></textarea></label><label class="field">Assigned to<input id="newowner"></label><label class="ai"><input type="checkbox" id="newai"> Assign to AI Agent</label><p class="err" id="newerror"></p><div class="actions"><button class="primary">Create comment</button></div></form>');
 let created=false;
 if(controller){
   const review=st.review,form=$('newform');
   controller.report({review,action:'draft',...anchor,field:'pin'});
   form.addEventListener('input',e=>{
     const field={newtext:'text',newowner:'owner',newai:'ai'}[e.target.id];
     if(field)controller.report({review,action:'draft',...anchor,field,text:field==='ai'?String(e.target.checked):e.target.value},true)
   });
   $('modal').addEventListener('close',()=>{if(!created)controller.report({review,action:'cancel',...anchor})},{once:true})
 }
 $('newform').onsubmit=async e=>{e.preventDefault();const submit=e.submitter;submit.disabled=true;try{const row=await api('comment_create',{review:st.review,comment:{...anchor,text:$('newtext').value,owner:$('newowner').value,ai:$('newai').checked,scope:st.scope==='*'?'Project review':st.scope,reviewer:controller?.name||actor}});created=true;st.rows.push(row);setScopeList();$('modal').close();st.adding=false;jump(row.id,true);flash('Created '+row.id)}catch(err){$('newerror').textContent=err.message}finally{submit.disabled=false}}
}
function openSetup(){
 const r=encodeURIComponent(st.review);
 modal('Workspace','<label class="field">Your activity log name<input id="who" value="'+esc(actor)+'"></label><button id="savewho">Save name</button><div class="block"><h3>Projects and reviews</h3><form id="make"><label class="field">Workspace item<select id="kind"><option value="project">New project</option>'+(st.project?'<option value="review">New review in selected project</option>':'')+'</select></label><label class="field">Name<input id="name" required></label><button>Create</button></form></div>'+(st.review?'<div class="block">'+(st.project?'<h3>Add a PDF or another source</h3><label class="field">File<input type="file" id="upload"></label><button id="sendfile">Upload file</button>':'<h3>Export</h3>')+'<div class="actions"><a href="/export/'+r+'/json">Comment JSON</a><a href="/export/'+r+'/jsonl">Activity JSONL</a><a href="/export/'+r+'/xlsx">Excel register</a></div></div>':'')+'<div class="block"><h3>Agent access</h3><div class="actions"><a href="/guide" target="_blank">Team and agent guide</a><a href="/openapi.json" target="_blank">API schema</a></div></div><div class="block"><h3>Share MarkZeroPDF</h3><p class="muted">A copy of the program to send to a teammate. It holds none of your projects, documents, chats or saved connections.</p><div class="actions"><a href="/program-copy" download>Shareable copy (.zip)</a></div></div><p id="setmsg" class="err" role="status"></p>');
 {const box=document.createElement('div');box.className='block';box.id='updates-settings';$('mb').appendChild(box);updates.settings(box);updates.check(false)}
 $('savewho').onclick=()=>{const name=$('who').value.trim();if(!name)return;actor=name;pref('actor',actor);flash('Activity name saved')};
 $('make').onsubmit=async e=>{e.preventDefault();try{const k=$('kind').value,name=$('name').value;const val=await api(k+'_create',k==='project'?{name}:{name,project:st.project});$('modal').close();if(k==='review')await catalog(val.id);else{st.catalog=await readCatalog();st.project=val.id;await loadReview('');openSetup();$('kind').value='review';$('name').focus()}}catch(err){$('setmsg').textContent=err.message}};
 if($('sendfile'))$('sendfile').onclick=sendSource;
}
async function sendSource(){
 // Add the file chosen in the open dialog to the review. A PDF opens at once, with an offer to bring in the marks saved inside it.
 const f=$('upload').files[0];if(!f){$('setmsg').textContent='Choose a file first.';return}const btn=$('sendfile');btn.disabled=true;try{const buf=new Uint8Array(await f.arrayBuffer());let bin='';for(let i=0;i<buf.length;i+=24576)bin+=String.fromCharCode(...buf.subarray(i,i+24576));const s=await api('source_add',{review:st.review,name:f.name,content:btoa(bin)});st.docs=await api('sources_list',{review:st.review});if(s.pages.length){st.doc=s.id;st.page=1;st.mode='sheet';st.id='';const preview=await api('pdf_import',{review:st.review,id:s.id,dry_run:true});modal('PDF source added','<p>'+s.pages.length+' pages · '+preview.added.length+' new native markup records available. Graphics-only marks are flagged for visual review.</p><div class="actions"><button id="loadmarks" class="primary">Import marks</button><button id="viewsource">Open PDF</button></div>');$('viewsource').onclick=()=>{$('modal').close();render()};$('loadmarks').onclick=safe(async()=>{await api('pdf_import',{review:st.review,id:s.id,dry_run:false});await loadReview(st.review);st.scope='*';setScopeList();st.mode='sheet';pageChange(s.id,1);$('modal').close()})}else{$('modal').close();flash('Source added');render()}}catch(err){$('setmsg').textContent=err.message}finally{btn.disabled=false}
}
function addPdfDialog(){
 modal('Add a PDF','<p class="muted">Add a plan set or another PDF to this review. It joins the list in the PDF module, and nothing already in the review changes.</p><label class="field">PDF file<input type="file" id="upload" accept="application/pdf,.pdf"></label><div class="actions"><button id="sendfile" class="primary">Add to this review</button></div><p id="setmsg" class="err" role="status"></p>');
 $('sendfile').onclick=sendSource
}
function removePdfDialog(){
 const d=doc(st.doc);if(!d)return;
 const pinned=st.rows.filter(r=>r.doc===d.id).length;
 if(pinned){
  // Comments are review records. The PDF stays until they are moved or deleted, so none is lost with it.
  modal('Remove this PDF','<p><b>'+esc(d.label)+'</b> cannot be removed yet: '+pinned+(pinned===1?' comment is':' comments are')+' pinned on it.</p><p class="muted">Move or delete '+(pinned===1?'that comment':'those comments')+' first. Then the PDF can be removed.</p><div class="actions"><button id="keep-pdf" class="primary">OK</button></div>');
  $('keep-pdf').onclick=()=>$('modal').close();return
 }
 modal('Remove this PDF','<p>Remove <b>'+esc(d.label)+'</b> from this review?</p><p id="pdf-uses" class="muted" role="status">Counting what is drawn on it…</p><p class="muted">Its markups, measurements and sheet scales are deleted with it. This cannot be undone.</p><div class="actions"><button id="drop-pdf">Remove the PDF</button><button id="keep-pdf" class="primary">Keep it</button></div><p id="setmsg" class="err" role="status"></p>');
 const rev=st.review;
 api('markups_list',{review:rev,doc:d.id}).then(list=>{const note=$('pdf-uses');if(note)note.textContent=list.length?list.length+(list.length===1?' markup or measurement is':' markups and measurements are')+' drawn on it.':'Nothing is drawn on it.'}).catch(()=>{const note=$('pdf-uses');if(note)note.textContent=''});
 $('keep-pdf').onclick=()=>$('modal').close();
 $('drop-pdf').onclick=async()=>{
  const btn=$('drop-pdf');btn.disabled=true;
  try{
   await api('source_remove',{review:rev,id:d.id,markups:true});pdfs.delete(rev+'/'+d.id);
   if(rev===st.review){st.docs=await api('sources_list',{review:rev});keepSheet();chooseInitial()}
   $('modal').close();render();flash(d.label+' was removed from this review')
  }catch(err){$('setmsg').textContent=err.message;btn.disabled=false}
 }
}
function keepSheet(){
 // The PDF on screen may have been removed, here or by someone else. Turn to another one, or to the off-sheet comments when none is left.
 // Pages may have been deleted from it: the sheet shown is then one that is still there.
 const shown=doc(st.doc);if(shown?.pages.length)st.page=Math.max(1,Math.min(st.page,shown.pages.length));
 if(st.mode!=='sheet'||shown?.pages.length)return;
 const next=st.docs.find(s=>s.pages.length);st.adding=false;st.placing=null;
 if(next){st.doc=next.id;st.page=Math.min(next.pages.length,Math.max(1,Number(pref('page.'+st.review+'.'+next.id))||1))}else st.doc=''
}
function filters(){chooseInitial();render()}
function manageSheetCells(action,button){
 const page=sheetPage(),rows=inView(),card=button?.closest('.card'),id=card?.dataset.comment,unfolded=[];
 if('arrange'in action||'free'in action){sheetCards.layout('arrange'in action);return}
 if('expand'in action){
  page.compare=true;
  // Every matching comment opens, and a card that is already open but folded unfolds to its details.
  for(const r of rows){
   if(!page.windows.has(r.id))sheetCards.open(page,r.id,false);
   const model=page.windows.get(r.id);if(model.compact){model.compact=false;unfolded.push(r.id)}
  }
  page.active=rows.some(r=>r.id===st.id)?st.id:rows[0]?.id||'';
 }else if('collapse'in action){page.windows.clear();page.active='';page.compare=false}
 else if('closecell'in action){page.windows.delete(id);if(page.active===id)page.active=''}
 else{
  const model=page.windows.get(id);if(!model)return;
  if(action.tab)model.tab=action.tab;
  if('fold'in action)model.compact=!model.compact;
  if('dock'in action){model.dock=!model.dock;model.compact=false}
  sheetCards.redrawCard(id);return
 }
 chooseInitial();sidebar();pins();
 const wasOrganized=$('stage').classList.contains('organized');
 sheetCards.sync(rows);
 // sync only builds cards that are not on screen yet; a card that was open and folded is redrawn with its details.
 for(const id of unfolded)sheetCards.redrawCard(id);
 if(wasOrganized!==$('stage').classList.contains('organized'))paint(++renderSeq)
}
document.addEventListener('click',safe(async e=>{
 const b=e.target.closest('button');if(!b)return;const d=b.dataset;
 if(st.mode==='sheet'&&['expand','collapse','arrange','free','closecell','tab','fold','dock'].some(k=>k in d)){manageSheetCells(d,b);return}
 if(d.mode){home.hide();st.placing=null;st.mode=d.mode;st.adding=false;st.xy=null;chooseInitial();render();shareView()}
 else if(d.run)connect(st.rows.find(r=>r.id===d.run));
 else if(d.conversation)openConversation(d.conversation);
 else if(d.state){st.status=d.state;filters()}
 else if(d.repin)pickPin(st.rows.find(r=>r.id===d.repin));
 else if(d.originalReview){await navigate({review:d.originalReview,comment:d.originalId});if(st.review!==d.originalReview)flash('The review this comment came from has been deleted.')}
 else if(d.jump)jump(d.jump);else if(d.related)jump(d.related,true);else if(d.compare)await compareSource(d.compare,st.rows.find(r=>r.id===b.closest('.card')?.dataset.comment));
 else if(d.tab){st.tab=d.tab;showCard()}
 else if('fold'in d){st.compact=!st.compact;pref('compact',st.compact?'1':'0');showCard()}
 else if('dock'in d){st.dock=!st.dock;st.compact=false;st.xy=null;showCard()}
 else if(d.page)pageChange(st.doc,st.page+Number(d.page));
 else if('zoom'in d){if(d.zoom==='0')setZoom(1);else stepZoom(Number(d.zoom))}
 else if('marks'in d){st.marks=!st.marks;render()}
 else if('newmisc'in d)createDialog();
 else if('addpin'in d){st.placing=null;st.adding=!st.adding;render();if(st.adding)flash('Click the drawing to place the pin')}
 else if('addpdf'in d)addPdfDialog();
 else if('removepdf'in d)removePdfDialog();
 else if('next'in d||'prev'in d){
  const rows=filtered().filter(r=>r.page);if(!rows.length){flash('No matching sheet comments');return}
  const at=rows.findIndex(r=>r.id===st.id),step='prev'in d?-1:1;
  // With no comment selected, Next starts at the first one and Previous at the last one.
  jump(rows[at<0?(step>0?0:rows.length-1):(at+step+rows.length)%rows.length].id);
 }
 else if('deletecomment'in d){const r=st.rows.find(x=>x.id===b.closest('.card')?.dataset.comment);if(r)confirmDelete(r)}
}));
$('project').onchange=safe(async e=>{st.project=e.target.value;await loadReview(st.catalog.reviews.find(r=>r.project===st.project)?.id||'')});
$('review').onchange=safe(e=>loadReview(e.target.value));$('scope').onchange=e=>{st.scope=e.target.value;pref('scope.'+st.review,st.scope);filters()};$('onlyai').onchange=e=>{st.ai=e.target.checked;filters()};$('query').oninput=e=>{st.q=e.target.value;const exact=st.rows.find(r=>r.id.toLowerCase()===st.q.trim().toLowerCase());if(exact)jump(exact.id,true);else filters()};
$('reset').onclick=()=>{st.scope='*';pref('scope.'+st.review,'*');st.status='*';st.ai=false;st.q='';$('query').value='';$('onlyai').checked=false;setScopeList();filters()};
$('mclose').onclick=()=>$('modal').close();$('setup').onclick=openSetup;
function theme(dark){document.documentElement.classList.toggle('dark',dark);$('theme').setAttribute('aria-pressed',String(dark))}
function changeTheme(){const dark=!document.documentElement.classList.contains('dark');theme(dark);pref('theme',dark?'dark':'light')}
$('theme').onclick=changeTheme;
theme(pref('theme')?pref('theme')==='dark':matchMedia('(prefers-color-scheme: dark)').matches);
st.compact=pref('compact')==='1';
window.addEventListener('beforeunload',e=>{if(studio?.hasDrafts()||deletedDrafts.size||markupLayer.unsaved()||[...drafts.values()].some(d=>d.dirty)||[...chatDrafts.values()].some(d=>d.text)){e.preventDefault();e.returnValue=''}});
let syncNumber=0,appliedSync=0;
function refreshOpenChats(){
 for(const root of document.querySelectorAll('[data-chat]')){
  const id=root.closest('.card').dataset.comment,revision=work.get(id)?.chat_revision||0;
  if(root.dataset.chatRevision!==String(revision)||root.dataset.workerView!==String(claimedChatView(st.review,id)))root.refreshChat()
 }
}
async function sync(){
 if(!st.review||document.hidden||$('modal').open)return;
 const rev=st.review,n=++syncNumber,loading=loadSeq;
 const snapshot=await api('review_sync',{review:rev,after:eventsAfter});
 // A newer request may still be in flight. Only a snapshot already applied can supersede this one.
 if(rev!==st.review||loading!==loadSeq||snapshot.seq<eventsAfter||snapshot.seq===eventsAfter&&n<appliedSync)return;
 appliedSync=n;
 agentInbox.count(rev,snapshot.requests||0);
 $('connection-status').hidden=true;
 modules.sync(snapshot.layout);
 if(!snapshot.rows){
  let expired=false;
  for(const w of work.values())if(w.phase==='working'){
   if(snapshot.leases[w.id])w.expires=snapshot.leases[w.id];
   else{w.phase='queued';humanClaims.delete(rev+'/'+w.id);expired=true}
  }
  if(expired)render();refreshOpenChats();return
 }
 const {rows,work:activity,docs}=snapshot;eventsAfter=snapshot.seq;st.pinRefs=snapshot.pin_refs||{};
 applyCommentAliases(rev,snapshot.aliases,rows);
 if(reconcileCommentState(rev,rows))showDeletedDrafts(rev);
 // A PDF whose pages someone changed has a new file: what is held of the old one is let go.
 const newFiles=docs.filter(s=>{const old=doc(s.id);return old&&old.sha256!==s.sha256});
 for(const s of newFiles){forgetPdf(rev,s.id);if(s.id===st.doc)markupLayer.reset()}
 const sourcesChanged=newFiles.length>0||docs.length!==st.docs.length||docs.some((s,i)=>s.id!==st.docs[i].id||s.label!==st.docs[i].label);st.docs=docs;keepSheet();studio?.checkSaved();pagesUI.invalidate();
 const next=new Map(activity.map(w=>[w.id,w])),old=new Map(st.rows.map(r=>[r.id,r.version]));
 const changedIds=new Set(),countChanged=rows.length!==st.rows.length;
 for(const r of rows){
  const prev=work.get(r.id),w=next.get(r.id);
  if(old.get(r.id)!==r.version||prev?.phase!==w?.phase||prev?.worker!==w?.worker)changedIds.add(r.id);
  const k=rev+'/'+r.id;if(old.get(r.id)!==r.version&&!drafts.get(k)?.dirty)drafts.delete(k);
  if(w?.phase!=='working')humanClaims.delete(k)
 }
 st.rows=rows;work=next;
 if(changedIds.size||sourcesChanged||countChanged){
  const focused=document.activeElement,container=focused.closest('.card'),id=canonicalComment(container?.dataset.comment);
  const selector=focused.matches('[data-chat-text]')?'[data-chat-text]':focused.dataset.field?'[data-field="'+focused.dataset.field+'"]':'';
  const start=focused.selectionStart,end=focused.selectionEnd;
  setScopeList();chooseInitial();
  if(!sourcesChanged&&st.mode==='sheet'&&$('paper')){
   ownerOptions();sidebar();pins();assistant?.update();
   const d=doc(st.doc);$('pagepick').innerHTML=pageOptions(d);$('title').textContent=sheetTitle(d);$('pinmode').value=pinVisibility();
   sheetCards.sync(inView());
   for(const id of changedIds)sheetCards.redrawCard(id)
  }else render();
  if(id&&selector){
   const control=Array.from(document.querySelectorAll('.card')).find(c=>c.dataset.comment===id)?.querySelector(selector);
   if(control){control.focus({preventScroll:true});if(typeof start==='number')control.setSelectionRange(start,end)}
  }
 }
 markupLayer.sync(snapshot.markups??0);
 pagesUI.refresh();                      // what is drawn and pinned on each page, and what Undo would take back
 refreshOpenChats()
}
let refreshing=false;
async function refreshWork(){
 if(refreshing)return;
 refreshing=true;
 try{await sync()}catch(e){
  // The service answers, and says this review is no longer there: someone deleted it.
  if(e.status===404&&await leaveDeleted().catch(()=>false))return;
  // An offline dashboard must stop showing a live worker when the last known lease expires.
  if(document.hidden||!st.review)return;
  $('connection-status').hidden=false;$('connection-status').textContent='Offline · Last saved review shown. Reconnecting…';
  let expired=false;
  for(const w of work.values()){
   if(w.phase==='working'&&w.expires*1000<=Date.now()){
    w.phase='queued';humanClaims.delete(st.review+'/'+w.id);expired=true
   }
  }
  if(expired){chooseInitial();render()}
 }finally{refreshing=false}
}
window.addEventListener('focus',refreshWork);setInterval(refreshWork,4000);
setInterval(async()=>{
 if(document.hidden)return;
 for(const [key,w] of humanClaims){
  if(w.review!==st.review)continue;
  try{await api('work_heartbeat',{review:w.review,id:w.id,token:w.token})}
  catch(e){if(e.status===409)humanClaims.delete(key)}
 }
},40000);
document.addEventListener('keydown',e=>{
 if(e.defaultPrevented||e.target.closest?.('#assistant-panel'))return;
 if((e.ctrlKey||e.metaKey)&&e.key==='Enter'&&!$('modal').open){
  const card=e.target.closest('.card')||Array.from(document.querySelectorAll('.card')).find(n=>n.dataset.comment===st.id);
  const save=card?.querySelector('[data-save]');if(save&&!save.disabled){e.preventDefault();save.click()}
 }
 if(e.key==='/'&&!e.ctrlKey&&!e.metaKey&&!['INPUT','TEXTAREA','SELECT'].includes(document.activeElement.tagName)&&!$('modal').open){e.preventDefault();$('query').focus()}
});
window.addEventListener('resize',()=>{if(st.xy)position(st.xy.x,st.xy.y)});
let assistant;
// The review on screen, or its whole project, may have been deleted, here or by someone else. Turn to what is left:
// another review of the project (or another PDF opened on its own), else another project, else an empty workspace.
async function leaveDeleted(){
 const gone=st.review,name=st.catalog.reviews.find(r=>r.id===gone)?.name;
 st.catalog=await readCatalog();
 const projectKept=!st.project||st.catalog.projects.some(p=>p.id===st.project);
 if(projectKept&&(!gone||st.catalog.reviews.some(r=>r.id===gone)))return false;
 if(gone)for(const k of [...pdfs.keys()])if(k.startsWith(gone+'/'))pdfs.delete(k);
 let next=projectKept?st.catalog.reviews.find(r=>r.project===st.project):null;
 if(!next&&!(projectKept&&st.project)){
  // Nothing is left where the person was: the project is gone, or that was the last PDF opened on its own.
  next=st.catalog.reviews.find(r=>r.project)||st.catalog.reviews[0];
  st.project=next?next.project:st.catalog.projects[0]?.id||''
 }
 await loadReview(next?.id||'');
 if(gone&&!document.body.classList.contains('home-open'))flash((name?'“'+name+'”':'This review')+' was deleted.');
 return true
}
const onChange=async()=>{
 const left=await leaveDeleted();
 if(document.body.classList.contains('home-open'))await home.refresh();
 else if(!left)await sync()
};
let navigationRequest=0;
const updates=updatesUI({api,esc,modal,flash});
const home=portfolioUI({api,esc,modal,placeNotice:updates.placeNotice,setMode:m=>studio?.setMode(m),notify:flash,changed:onChange,fileLimit:()=>fileLimit,selectProject:project=>controller?.report({action:'view',mode:'projects',project}),openReview:async(project,review,doc)=>{
  const request=++navigationRequest,catalog=await readCatalog();if(request!==navigationRequest)return;
  st.project=project;st.catalog=catalog;await loadReview(review);if(request!==navigationRequest)return;
  home.hide();if(doc&&st.docs.some(s=>s.id===doc))pageChange(doc,1);else{render();shareView()}assistant.update()
},assist:(msg,target)=>assistant.show(msg,target)});
async function navigate(view,agent){
 if(view.conversation==='new'){await assistant.newChat();return}
 if(view.conversation==='end_voice'&&Object.keys(view).length===1)return;
 if(view.theme==='light'||view.theme==='dark'){theme(view.theme==='dark');pref('theme',view.theme)}
 if(agent&&liveUI&&!liveUI.allowsNavigation(agent))return;
 if(view.mode==='projects'||view.project&&!view.review&&!view.doc&&!view.comment){
   if(view.review)await home.showDocuments(homeKey(view.project||st.catalog.reviews.find(r=>r.id===view.review)?.project,view.review),view.review);
   else await home.show(view.project);
   return
 }
 if(!['review','doc','page','comment','zoom','mode','scope','status','query','ai','panel','surface','find','markup_id'].some(k=>k in view))return;
 if(!view.review&&!st.review)return;
 if(view.review&&view.review!==st.review){st.catalog=await readCatalog();const r=st.catalog.reviews.find(x=>x.id===view.review);if(!r)return;st.project=r.project;await loadReview(r.id)}
 home.hide();
 const source=doc(view.doc||st.doc),hasPage=!!source?.pages.length&&(view.doc||view.page);
 const next={mode:view.mode in modes?view.mode:hasPage?'sheet':st.mode,scope:view.scope||st.scope,status:view.status||st.status,
   q:view.query??st.q,ai:typeof view.ai==='boolean'?view.ai:st.ai,zoom:view.zoom?Math.max(ZOOM_MIN,Math.min(ZOOM_MAX,Number(view.zoom)||1)):st.zoom};
 const changed=Object.keys(next).some(k=>st[k]!==next[k]);Object.assign(st,next);
 const page=hasPage?Math.max(1,Math.min(source.pages.length,Number(view.page)||(source.id===st.doc?st.page:1))):st.page;
 $('onlyai').checked=st.ai;$('query').value=st.q;
 if(hasPage&&(st.doc!==source.id||st.page!==page)){setScopeList();pageChange(source.id,page)}
 else if(changed){setScopeList();chooseInitial();render()}
 const selected=canonicalComment(view.comment);
 if(selected&&(st.id!==selected||!document.querySelector('.card[data-comment="'+CSS.escape(selected)+'"]')))jump(selected,true);
 if(!agent||!liveBlocked())studio?.present(view);
}
function docName(id,review){
 if(!id)return '';
 const current=!review||st.review===review?doc(id):null;
 const known=st.catalog.reviews.find(r=>r.id===review);
 return current?.label||current?.name||(!known?.project&&known?.name)||id;
}
assistant=assistantUI({api,esc,modal,docName,changed:onChange,navigate,connect:()=>connect(),context:()=>{
 const filters={};
 if(st.scope!=='*')filters.scope=st.scope;
 if(st.status!=='*')filters.status=st.status;
 if(st.ai)filters.ai=true;
 if(st.q)filters.query=st.q;
 if(st.mode==='sheet'){filters.doc=st.doc;filters.page=st.page}
 if(st.mode==='misc')filters.page=null;
 const c=document.body.classList.contains('home-open')?home.context():{project:st.project,review:st.review,comment:st.id,mode:st.mode,filters};
 if(c.mode==='sheet'){c.doc=st.doc;c.docName=doc(st.doc)?.label||doc(st.doc)?.name;c.page=st.page;const chosen=markupLayer.selectedIds();if(chosen.length===1)c.markup=chosen[0];else if(chosen.length>1)c.markups=chosen.slice(0,100)}
 return {...c,...(studio&&c.mode!=='projects'?studio.context():{}),projectName:st.catalog.projects.find(p=>p.id===c.project)?.name,reviewName:st.catalog.reviews.find(r=>r.id===c.review)?.name}
}});
function liveBlocked(){
 const field=document.activeElement;
 return $('modal').open||studio?.hasDraft()||st.placing||st.adding||markupLayer.busy()||$('dictate')?.getAttribute('aria-pressed')==='true'||
   (field?.matches('input:not([type=checkbox]),textarea,[contenteditable=true]')&&
     !field.closest('#live-panel')&&!(field.id==='agent-message'&&!field.value.trim()))||
   [...drafts.values()].some(d=>d.dirty)||[...chatDrafts.values()].some(d=>d.text)
}
let shownSeq=0;
async function revealLive(e,valid){
 const t=e.target;
 if(!t.mode&&!t.doc&&!t.page&&!t.comment&&!((t.review||t.project)&&['open_view','agent_focus'].includes(e.op)))return true;
 if(!t.project&&!t.review){if(t.mode==='projects'&&valid())await home.show(homeKey());return true}
 if(t.review&&!st.catalog.reviews.some(r=>r.id===t.review)||t.project&&!st.catalog.projects.some(p=>p.id===t.project)){
   const catalog=await readCatalog();if(!valid())return;st.catalog=catalog
 }
 const rev=st.catalog.reviews.find(r=>r.id===t.review),project=t.project||rev?.project;
 if(t.review&&!rev||project&&!st.catalog.projects.some(p=>p.id===project))return false;
 if(t.mode==='projects'||!t.review){
   if(!valid())return;
   if(t.review)await home.showDocuments(homeKey(project,t.review),t.review);else await home.show(project);
   return true
 }
 if(!valid())return;
 if(st.review!==t.review){st.project=rev.project;await loadReview(rev.id);if(!valid())return}
 const saved=['saved','finished'].includes(e.phase);
 if(saved&&e.seq!==shownSeq||t.doc&&!doc(t.doc)||t.comment&&!st.rows.some(r=>r.id===canonicalComment(t.comment))&&['working','viewed'].includes(e.phase)){
   await sync();if(!valid())return
 }
 shownSeq=e.seq;
 const row=t.comment&&st.rows.find(r=>r.id===canonicalComment(t.comment)),source=doc(t.doc||row?.doc),page=t.page||row?.page||(source?.id===st.doc?st.page:1);
 if(!row&&t.field==='delete'&&!t.page)return true;
 if(t.doc&&!source)return false;
 if(source&&!source.pages.length&&!row){
   await home.showDocuments(homeKey(project,rev.id),rev.id);if(valid())document.querySelector('.document-row[data-source-id="'+CSS.escape(source.id)+'"]')?.scrollIntoView({block:'nearest'});return true
 }
 home.hide();
 if(['register','inbox','activity'].includes(t.mode)){
   if(st.mode!==t.mode){st.mode=t.mode;chooseInitial();render()}return true
 }
 if(source?.pages.length&&(!row||row.page)){
   if(page>source.pages.length)return false;
   const zoom=typeof t.zoom==='number'?Math.max(ZOOM_MIN,Math.min(ZOOM_MAX,t.zoom)):st.zoom;
   if(st.mode!=='sheet'||st.doc!==source.id||st.page!==page){
     st.mode='sheet';st.zoom=zoom;pageChange(source.id,page)
   }else if(st.zoom!==zoom)setZoom(zoom);
   if(valid()&&['agent_focus','open_view'].includes(e.op)&&!['canceled','failed'].includes(e.phase))studio?.present(t);
 }
 if(row&&(!row.page||!source||row.doc===source.id&&row.page===page)){
   const card=document.querySelector('.card[data-comment="'+CSS.escape(row.id)+'"]');
   if(st.id!==row.id||!card||st.mode==='register')jump(row.id,true);
   if(t.field==='chat'){
     if(!document.querySelector('.card[data-comment="'+CSS.escape(row.id)+'"] [data-chat]'))openConversation(row.id)
   }else if(t.field&&!['pin','delete'].includes(t.field)&&st.mode==='sheet'){
     const ui=sheetPage().windows.get(row.id);
     if(ui&&(ui.compact||ui.tab!=='review')){ui.compact=false;ui.tab='review';sheetCards.redrawCard(row.id)}
   }
 }else if(!source){
   const mode=t.mode in modes?t.mode:t.comment?'misc':st.mode;
   if(st.mode!==mode){st.mode=mode;chooseInitial();render()}
 }
 return true
}
let lastMark='';
function decorateLive(e){
 const t=e?.target||{},nodes=new Set(),by=(attr,value,root=document)=>value&&root.querySelector('['+attr+'="'+CSS.escape(String(value))+'"]');
 let marker=$('live-marker'),paper=$('paper');
 const homeOpen=document.body.classList.contains('home-open'),sameReview=t.review===st.review;
 const inSheet=!homeOpen&&sameReview&&st.mode==='sheet'&&(!t.doc||st.doc===t.doc)&&(!t.page||st.page===t.page);
 if(homeOpen&&e){
   if(t.doc)nodes.add(by('data-source-id',t.doc));
   else if(t.review)nodes.add(by('data-open',t.review)?.closest('.review-row'));
   else if(t.project)nodes.add(by('data-project-key',t.project));else if(t.mode==='projects')nodes.add(document.querySelector('.project-list'))
 }else if(sameReview&&e){
   const id=canonicalComment(t.comment),card=by('data-comment',id),canShow=!t.doc||inSheet;
   if(canShow&&card){
     nodes.add(card);
     if(t.field==='chat')nodes.add(card.querySelector('[data-chat]'));
     else if(t.field==='text'||t.field==='title')nodes.add(card.querySelector('.commenttext'));
     else nodes.add(by('data-field',t.field,card))
   }
   if(inSheet){nodes.add($('scroll'));nodes.add($('pagepick'));nodes.add(by('data-jump',id,$('pins')||document))}
   else if(!t.doc&&!card){
     const item=by('data-jump',id,$('body'))||by('data-conversation',id,$('body'));
     nodes.add(item||document.querySelector('#body .list')||$('title'))
   }
 }
 for(const n of document.querySelectorAll('.live-target'))if(!nodes.has(n))n.classList.remove('live-target');
 for(const n of nodes)if(n)n.classList.add('live-target');
 const preview=inSheet&&t.x!=null&&t.y!=null&&paper&&e&&!['failed','canceled','needs_input'].includes(e.phase)&&!(t.field==='delete'&&['saved','finished'].includes(e.phase));
 if(preview){
   if(!marker){marker=document.createElement('span');marker.id='live-marker';marker.setAttribute('role','img');paper.append(marker)}
   marker.style.left=(100*t.x)+'%';marker.style.top=(100*t.y)+'%';marker.dataset.phase=e.phase;
   const draft=['draft','preview','pending'].includes(e.phase)||e.phase==='thinking'&&t.field==='text';
   let bubble=marker.querySelector('.live-pin-note');
   if(draft&&t.text){
     if(!bubble){bubble=document.createElement('span');bubble.className='live-pin-note';marker.append(bubble)}
     bubble.textContent=t.text;bubble.classList.toggle('flip-x',t.x>.55);bubble.classList.toggle('flip-y',t.y>.75)
   }else bubble?.remove();
   marker.setAttribute('aria-label',(t.field==='delete'?'Comment to delete':t.field==='markup'?'Agent markup':['preview','draft','pending','working'].includes(e.phase)?'Proposed pin':'Agent location')+(t.comment?' · '+t.comment:''));
   const mark=[e.agent,t.review,st.doc,st.page,t.x,t.y].join('/');
   if(mark!==lastMark){
     lastMark=mark;
     const area=$('scroll'),box=area.getBoundingClientRect(),pin=marker.getBoundingClientRect();
     if(pin.top<box.top+48||pin.bottom>box.bottom-48)area.scrollTop+=pin.top-box.top-box.height/2;
     if(pin.left<box.left+24||pin.right>box.right-24)area.scrollLeft+=pin.left-box.left-box.width/2
   }
 }else{marker?.remove();lastMark=''}
 document.body.classList.toggle('live-pulsing',!!e&&['working','thinking','preview','draft'].includes(e.phase)&&Date.now()-e.at<120000)
}
if(!controller)liveUI=liveActivity({reveal:revealLive,decorate:decorateLive,blocked:liveBlocked,openChat:assistant.showActivity,
  place:t=>[t.doc?docName(t.doc,t.review):st.catalog.reviews.find(r=>r.id===t.review)?.name||t.review,
   t.page?'p. '+t.page:'',t.comment].filter(Boolean).join(' · ')||st.catalog.projects.find(p=>p.id===t.project)?.name||'Workspace'});
// New versions: a notice when one is out, and Workspace > Updates. A tab that an agent drives does not show it.
if(!controller)updates.start();
$('account').onclick=()=>connect();
$('layout-button').onclick=()=>studio.layout(document.querySelector('.header-menu'));
// The guidance row of the markup tools follows whichever tools are open.
modules.onChange(()=>markupLayer.refresh());
$('assistant-toggle').onclick=()=>assistant.show();
$('home').onclick=$('projects-button').onclick=safe(async e=>{await home.show(e.target.closest('button')?.id==='projects-button'?homeKey():'*home');controller?.report({action:'view',mode:'projects',project:st.project||undefined});assistant.update()});
phoneChrome({markupTool:()=>markupLayer.toolName()});
const agentInbox=inboxUI({api,esc,modal,changed:onChange,state:st});
studio=studioUI({api,esc,flash,modal,quickHistory:tools.quickHistory,closeModal:()=>$('modal').close(),state:st,current:currentPdf,modules,marks:markupLayer,doc,home,pref,
 page:pageChange,zoom:setZoom,stepZoom,pdf:getPdf,view:mode=>{st.mode=mode;chooseInitial();render();shareView()},
 print:()=>printer.open(),undoRedo:r=>tools.step(r),views:modes,navigate,saver,changedPDF:pagesChanged,assistantUpdate:()=>assistant?.update(),
 collapseCards:()=>{if(st.mode==='sheet'&&$('stage')&&sheetPage().windows.size){manageSheetCells({collapse:true});shareView()}},
 createComment:createDialog,jump,sync,render,change:onChange,cancelPin:cancelPinMode,states,disposition,
 changeTheme,settings:openSetup,setup:connect,actor:()=>actor,showMarkup,addPdf:addPdfDialog,removePdf:removePdfDialog,assistant:()=>assistant,chooseFiles:(files,at)=>pagesUI.insertFiles(files,at)});
document.querySelector('.mobile-menu').onclick=e=>{const open=document.body.classList.toggle('menu-open');e.currentTarget.setAttribute('aria-expanded',String(open))};
$('queue').addEventListener('click',e=>{if(e.target.closest('button')&&innerWidth<=760){document.body.classList.remove('menu-open');document.querySelector('.mobile-menu').setAttribute('aria-expanded','false')}});
try{
 const who=await(await fetch('/identity')).json();actor=pref('actor')||who.name;fileLimit=who.file_limit||0;
 modules.load().catch(()=>{});          // the copy this browser kept shows meanwhile
 const saved=sessionStorage.getItem('markzeropdf.return');sessionStorage.removeItem('markzeropdf.return');
 // An address that names a PDF, as "Open with" in Windows gives it, shows that PDF at once. The name is taken
 // out of the address afterwards, so that a reload stays where the person is by then.
 const address=new URLSearchParams(location.search),asked=address.get('pdf');
 if(asked){address.delete('pdf');history.replaceState(null,'',location.pathname+(address.toString()?'?'+address:''))}
 const target=saved?JSON.parse(saved):null;await catalog(asked||target?.review);
 if(asked&&st.review===asked){home.hide();render();shareView();assistant.update()}
 else if(asked){await home.show(PDFS);flash('That PDF is no longer in MarkZeroPDF. Open it again to bring it back.')}
 else if(target&&target.review===st.review&&st.rows.some(r=>r.id===canonicalComment(target.id))){home.hide();openConversation(target.id)}else await home.show('*home')
}catch(e){$('body').textContent=e.message}
if(controller){
 controller.start(assistant.showActivity);
 document.addEventListener('input',e=>{
   const card=e.target.closest('.card');
   if(card&&e.target.matches('[data-chat-text]'))controller.report({action:'draft',review:st.review,id:card.dataset.comment,field:'chat',text:e.target.value},true)
 });
}else liveUI.start();


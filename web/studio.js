/* The document shell. The model, history, rendering and all mutations stay in
   the same services as the customizable workspace and agent-facing tools. */
import {COMPACT_QUERY} from './touch.js';
import {fetchDownload} from './delivery.js';
import {icon} from './icons.js';
import {readerTools} from './reader.js';
import {reviewTools} from './review-studio.js';
import {quickFind} from './quick-find.js';
import {documentTools} from './document-studio.js';

const $=id=>document.getElementById(id);
const modes={read:['read','Read'],markup:['markup','Mark up'],review:['review','Review']};
const panels={
 pages:['pages','Pages'], outline:['outline','Bookmarks'], search:['search','Find in PDF'],
 kit:['tools','PDF tools'],styles:['layers','Tool sets'], compare:['compare','Compare'],
 register:['review','Review list'], takeoff:['measure','Takeoff'], output:['send','Deliver']
};
export function studioUI(host) {
  const {state:s,esc,api,flash,modules,marks,pref,current,home}=host;
  const body=document.body,header=document.querySelector('header'),app=$('workspace'),center=app.querySelector('.center');
  const narrow=matchMedia(COMPACT_QUERY);
  let mode='read',panel='',toolGroup='markup',epoch=0,last='',cleanup=null,panelHost=null;
  const tabs=new Map(),tabKey=()=>JSON.stringify([s.review,s.doc]);
  const element=(name,cls,html='')=>{const el=document.createElement(name);el.className=cls;el.innerHTML=html;return el};
  const button=(cmd,label,i,title=label,extra='')=>'<button type="button" data-studio="'+cmd+'" title="'+esc(title)+'" aria-label="'+esc(title)+'" '+extra+'>'+icon(i)+'<span>'+esc(label)+'</span></button>';
  const strip=element('div','file-strip');
  const toolbar=element('nav','work-modes',Object.entries(modes).map(([cmd,[i,t]])=>button(cmd,t,i)).join(''));
  toolbar.setAttribute('aria-label','Document mode');
  const shellActions=element('div','shell-actions',button('search','Find','search','Find in PDF (Ctrl+F)'));
  const title=element('div','file-title');
  const tabsBar=element('div','file-tabs');tabsBar.setAttribute('role','group');tabsBar.setAttribute('aria-label','Open documents');
  const openButton=element('button','open-another',icon('plus',19));
  openButton.type='button';openButton.dataset.studio='open';openButton.title='Open another PDF (Ctrl+O)';openButton.setAttribute('aria-label','Open another PDF');
  strip.append(tabsBar,openButton,title);
  header.insertBefore(strip,$('tabs'));header.insertBefore(toolbar,$('tabs'));header.insertBefore(shellActions,$('general-tools'));
  const tray=element('nav','studio-rail');
  tray.setAttribute('aria-label','Document tools');
  const pane=element('section','studio-pane');
  pane.id='studio-pane';pane.hidden=true;pane.setAttribute('aria-label','Document panel');
  app.prepend(tray,pane);
  const shield=element('button','pane-scrim');shield.dataset.studio='dismiss';shield.setAttribute('aria-label','Close panel');app.append(shield);
  const toolbarGroup=element('div','studio-groups',button('draw','Drawing','markup')+button('measure','Measure','measure')+button('styles','Tool sets','layers'));
  const switchBar=element('div','switchbar');center.prepend(switchBar);
  const foot=element('nav','studio-foot');foot.setAttribute('aria-label','Document navigation and delivery');
  foot.innerHTML='<div class="save-state" role="status" aria-live="polite"></div><div class="nav-cluster">'+
    button('prev','','left','Previous page')+'<label class="folio"><input inputmode="numeric" aria-label="Go to page" autocomplete="off"><span></span></label>'+
    button('next','','right','Next page')+'<i></i>'+button('minus','','minus','Zoom out')+
    '<button class="zoom-value" data-studio="fit-width" title="Fit to width" aria-label="Fit to width"></button>'+
    button('plus','','plus','Zoom in')+'<i></i>'+button('fit-page','','expand','Fit whole page')+'</div>'+
    '<div class="foot-actions">'+button('output','Deliver','send','Preview and deliver')+'</div>';
  const transport=element('div','agent-transport');
  transport.id='agent-transport';transport.hidden=true;
  transport.innerHTML='<button id="agent-activity" title="Show agent activity">'+icon('live')+'<span></span></button>'+
    '<button id="agent-follow" aria-label="Pause follow">'+icon('pause')+'<span>Pause</span></button>';
  foot.insertBefore(transport,foot.querySelector('.nav-cluster'));center.append(foot);
  const input=foot.querySelector('input'),status=foot.querySelector('.save-state');
  input.addEventListener('focus',()=>input.select());
  input.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();input.blur()}if(e.key==='Escape'){input.value=s.page;input.blur()}};
  input.onchange=()=>{const n=Number(input.value),pdf=current();if(pdf&&Number.isInteger(n)&&n>=1&&n<=pdf.pages.length)host.page(s.doc,n);else {flash('Enter a page from 1 to '+(pdf?.pages.length||1));input.value=s.page}};
  const menu=$('header-actions');
  const pair=(name,first,last)=>'<div class="menu-pair" role="group" aria-label="'+name+'">'+button(...first)+button(...last)+'</div>';
  menu.insertAdjacentHTML('afterbegin',[
    button('open','Open another PDF','folder'),
    button('tabs','Open documents','layers'),
    button('file-status','File status','good'),
    pair('File output',['save-as','Save as…','save'],['print','Print…','print']),
    button('toggle-marks',marks.shown()?'Hide markups':'Show markups','layers'),
    pair('Edit history',['undo','Undo','undo'],['redo','Redo','redo']),
    pair('Reading history',['history-back','Back','left'],['history-forward','Forward','right']),
    button('expert','Expert layout','layout')
  ].join(''));
  for(const [id,i,label] of [['account','sliders','Connections'],['theme','theme','Switch theme'],['setup','tools','Workspace settings'],['layout-button','layout','Customize layout'],['projects-button','folder','Projects'],['live-toggle','live','Agent activity']]){
    const node=$(id);if(node)node.innerHTML=(id==='live-toggle'?'<i aria-hidden="true"></i>':'')+icon(i,18)+'<span>'+label+'</span>';
  }
  $('theme').setAttribute('aria-label','Switch theme');
  header.querySelector('.header-menu').innerHTML=icon('menu');
  $('assistant-toggle').innerHTML=icon('star',19)+'<span>Assistant</span>';
  $('assistant-toggle').setAttribute('aria-label','Assistant');
  const dockLabel=element('div','studio-dock-head');app.append(dockLabel);
  const selected=()=>({review:s.review,id:s.doc});
  const alive=v=>v===epoch;
  // Unapplied fields are private to this tab, never part of agent context.
  const formDrafts=new Map(),formKey=at=>JSON.stringify([at.review,at.id]);
  function setFormDraft(at,draft){
    if(draft?.values.size)formDrafts.set(formKey(at),draft);
    else formDrafts.delete(formKey(at));
    refreshStatus();renderTabs();
  }
  function requireApplied(){
    if(!formDrafts.has(tabKey()))return true;
    if(s.mode!=='sheet')host.view('sheet');
    if(panel!=='forms')openPanel('forms');
    flash('Apply or discard the form draft before saving or delivering.');
    return false;
  }
  const services={...host,icon,button,formDraft:at=>formDrafts.get(formKey(at)),setFormDraft,requireApplied,fetchDownload:(...args)=>fetchDownload(...args).catch(e=>flash(e.message)),openDocuments:()=>[...tabs.values()],selected,openPanel,closePanel,setMode,active:()=>mode,running:f=>async(...args)=>{try{await f(...args)}catch(e){if(e.name!=='AbortError')flash(e.message)}}};
  const reader=readerTools(services),review=reviewTools(services),documents=documentTools(services);
  const handlers={...reader.panels,...review.panels,...documents.panels};
  // Move one decorative selection surface, not the buttons or their focus.
  // The actual widths depend on language, type size and the responsive row.
  const glide=document.createElement('i');
  glide.className='mode-glide';glide.setAttribute('aria-hidden','true');
  const reduce=matchMedia('(prefers-reduced-motion: reduce)');
  function showMode(){
    const active=toolbar.querySelector('[aria-pressed=true]');
    if(!active){glide.remove();return}
    if(glide.parentElement===active)return;
    const from=glide.isConnected&&!reduce.matches?glide.getBoundingClientRect():null;
    glide.getAnimations?.().forEach(effect=>effect.cancel());
    active.prepend(glide);
    if(!from?.width||!glide.animate)return;
    const to=glide.getBoundingClientRect();
    if(!to.width||Math.abs(from.y-to.y)>to.height)return;
    const source='translateX('+(from.x-to.x)+'px) scaleX('+(from.width/to.width)+')';
    glide.animate([{transform:source},{transform:'none'}],
                  {duration:195,easing:'cubic-bezier(.22,.83,.25,1)'});
  }
  function applyLens(){
    const ids=[];
    if(panel==='pages')ids.push('pages');
    if(panel==='filters')ids.push('project','filters');
    if(s.mode==='sheet'&&mode==='markup')ids.push(toolGroup);

    modules.present(mode==='expert'?null:ids);
    body.dataset.surface=mode;body.dataset.pane=panel;
    const sheet=!!current();body.classList.toggle('has-document',sheet);
    app.dataset.panel=panel;
    for(const node of toolbar.children){
      node.setAttribute('aria-pressed',String(mode===node.dataset.studio));
      node.disabled=!s.doc&&node.dataset.studio!=='review';
    }
    showMode();
    menu.querySelector('[data-studio=expert] span').textContent=mode==='expert'?'Use simple layout':'Expert layout';
    menu.querySelector('[data-studio=expert]').setAttribute('aria-pressed',String(mode==='expert'));
    for(const el of tray.querySelectorAll('button'))el.setAttribute('aria-expanded',String(panel===el.dataset.studio));
    switchBar.replaceChildren();
    if(mode==='markup'&&sheet){
      for(const el of toolbarGroup.querySelectorAll('button'))el.setAttribute('aria-pressed',String(el.dataset.studio===(toolGroup==='markup'?'draw':'measure')));
      switchBar.append(toolbarGroup,host.quickHistory);
    }else if(mode==='review'||(s.mode!=='sheet'&&mode!=='expert')){
      switchBar.innerHTML='<div class="studio-groups review-views">'+Object.entries(host.views).map(([key,label])=>'<button data-mode="'+key+'" aria-pressed="'+(s.mode===key)+'">'+esc(({sheet:'Document',misc:'Off page',register:'Comments'})[key]||label)+'</button>').join('')+button('filters','Filter','sliders')+button('signoff','Sign-off','shield')+'</div>';
    }
  }
  function nav(){
    const ids=current()?['pages','outline','search','kit','compare','register','takeoff','output']:['register'];
    if(tray.dataset.items===ids.join())return;
    tray.dataset.items=ids.join();
    tray.innerHTML=ids.map(key=>button(key,({outline:'Bookmarks',search:'Find',kit:'Tools',register:'Review'})[key]||panels[key][1],panels[key][0],panels[key][1],'aria-controls="studio-pane"')).join('');
  }
  let focusOrigin=null;
  function closePanel(returnFocus=false){
    const old=panel;
    if(!old)return;
    epoch++;cleanup?.();cleanup=null;
    panel='';pane.hidden=true;pane.replaceChildren();panelHost=null;dockLabel.replaceChildren();
    if(old==='search')reader.clearFind();
    applyLens();
    if(returnFocus){
      const origin=[focusOrigin, tray.querySelector('[data-studio="'+old+'"]'),toolbar.querySelector('[aria-pressed=true]')].find(n=>n?.isConnected&&n.getClientRects().length);
      origin?.focus({preventScroll:true});
    }
    focusOrigin=null;
  }
  function openPanel(key,args={}){
    if(['signoff','output','ocr','rotate','merge','compress','redact'].includes(key)&&!requireApplied())return;
    if(mode==='expert')mode=s.mode==='sheet'?'read':'review';
    if(key==='register'&&mode!=='review'){if(marks.active())marks.setTool('select');mode='review'}
    if(panel===key&&!args.refresh){closePanel(true);return}
    if(panel&&panel!==key)closePanel();
    if(key==='output'&&!current()&&s.doc){host.view('sheet')}
    const info=panels[key]||handlers[key]?.info||['sliders','Filters'];
    const isDock=key==='pages'||key==='filters';
    if(!isDock&&!handlers[key]){flash('Open a PDF first.');return}
    if(!panel)focusOrigin=document.activeElement?.closest?.('button');
    panel=key;applyLens();cleanup?.();cleanup=null;
    const generation=++epoch;
    const head='<div class="pane-title">'+icon(info[0],20)+'<h2>'+esc(info[1])+'</h2>'+button('dismiss','','close','Close panel')+'</div>';
    const focusPanel=target=>{
      if(!args.refresh&&key!=='search'&&(narrow.matches||focusOrigin?.matches(':focus-visible')))
        target.querySelector('[data-studio=dismiss]')?.focus({preventScroll:true});
    };
    if(isDock){dockLabel.innerHTML=head;focusPanel(dockLabel);return}
    pane.hidden=false;pane.innerHTML=head;focusPanel(pane);
    const content=element('div','studio-pane-content');
    pane.append(content);panelHost=content;content.setAttribute('aria-busy','true');
    const ctx={root:content,valid:()=>alive(generation),args,onClose:fn=>{if(alive(generation))cleanup=fn;else fn()}};
    Promise.resolve().then(()=>handlers[key].render(ctx)).catch(e=>{
      if(ctx.valid())content.innerHTML='<p class="studio-error">'+esc(e.message)+'</p>';
    }).finally(()=>content.removeAttribute('aria-busy'));
  }
  function setMode(next,options={}){
    if(![...Object.keys(modes),'expert'].includes(next))return;
    if(mode!==next){closePanel();if(marks.active())marks.setTool('select');host.cancelPin()}
    mode=next;toolGroup=options.group||'markup';
    if(s.mode!=='sheet'&&next!=='review'&&s.doc)host.view('sheet');
    if(!s.doc&&mode==='read')mode='review';
    if(mode==='read'||mode==='markup')host.collapseCards();
    if(mode==='expert'&&!s.doc)mode='review';
    applyLens();
    if(next==='review'&&!options.quiet)openPanel('register',{refresh:true});
    if((next==='read'||next==='review')&&marks.selectedIds().length)marks.deselect();
    reader.ensureText();marks.refresh();refreshStatus();host.assistantUpdate();
  }
  function renderTabs() {
    if(body.classList.contains('home-open'))return;
    const key=tabKey(),pdf=current();
    if(pdf)tabs.set(key,{...selected(),name:pdf.label,page:s.page,zoom:s.zoom,mode});
    for(const [k,item] of tabs)if(!s.catalog.reviews.some(r=>r.id===item.review)||(item.review===s.review&&!s.docs.some(d=>d.id===item.id)))tabs.delete(k);
    for(const k of formDrafts.keys())if(!tabs.has(k))formDrafts.delete(k);
    const data=Array.from(tabs,([k,t])=>[k,t.name+(formDrafts.has(k)?' • Draft':''),k===key]);
    if(tabsBar.dataset.value!==JSON.stringify(data)){
      tabsBar.dataset.value=JSON.stringify(data);
      tabsBar.innerHTML=data.map(([k,name,on])=>'<div class="file-tab'+(on?' chosen':'')+'"><button data-tab-open="'+esc(k)+'" aria-current="'+on+'" title="'+esc(name)+'">'+icon('document',16)+'<span>'+esc(name)+'</span></button><button data-tab-close="'+esc(k)+'" aria-label="Close '+esc(name)+'">'+icon('close',15)+'</button></div>').join('');
      tabsBar.querySelector('.chosen')?.scrollIntoView({block:'nearest',inline:'nearest'});
    }
    const displayName=esc(pdf?.label||$('context').textContent);
    title.innerHTML='<button data-studio="tabs" aria-label="'+displayName+' · Choose document"><strong>'+displayName+'</strong>'+icon('down',14)+'</button>';
  }
  async function chooseTab(k){
    const t=tabs.get(k);if(!t)return;
    closePanel();
    if(t.review!==s.review||t.id!==s.doc)await host.navigate({review:t.review,doc:t.id,page:t.page,mode:'sheet',zoom:t.zoom});
    else if(s.mode!=='sheet')host.view('sheet');
    setMode(t.mode,{quiet:true});
    renderTabs();
  }
  async function closeTab(k){
    if(!tabs.has(k))return;
    if(formDrafts.has(k)){if(k!==tabKey())await chooseTab(k);requireApplied();return}
    if(k===tabKey()&&marks.unsaved()){flash('Finish editing the text box first.');return}
    const list=[...tabs.keys()],i=list.indexOf(k);
    tabs.delete(k);
    if(k===tabKey()){
      if(tabs.size)return chooseTab(list[i+1]||list[i-1]);
      closePanel();await home.show('*home');return;
    }
    renderTabs();
  }
  handlers.tabs={info:['layers','Open documents'],render({root}){
    const others=s.docs.filter(d=>d.pages?.length&&!tabs.has(JSON.stringify([s.review,d.id])));
    root.innerHTML=button('open','Open another PDF','plus')+[...tabs].map(([k,t])=>'<div class="tab-option"><button data-tab-open="'+esc(k)+'">'+icon('document',17)+'<span>'+esc(t.name)+'</span></button><button data-tab-close="'+esc(k)+'" aria-label="Close '+esc(t.name)+'">'+icon('close',17)+'</button></div>').join('')+
      (others.length?'<h3>Also in this review</h3>'+others.map(t=>'<button data-doc-open="'+esc(t.id)+'">'+icon('pages',17)+esc(t.label||t.name)+'</button>').join(''):'');
  }};
  let stamp=0;
  async function checkSaved(){
    const at=current(),n=++stamp;if(!at)return;
    const result=await api('document_state',{review:at.review,id:at.doc}).catch(()=>null);
    if(n!==stamp||!result||s.doc!==at.doc||s.review!==at.review)return;
    const doc=host.doc(at.doc);if(!doc)return;
    doc.saved=result.saved;doc.lastSave=result.last_save;refreshStatus();
    if(panel==='file-status'&&panelHost)paintFileStatus(panelHost,result);
  }
  function paintFileStatus(root,info){
    const pdf=current();if(!pdf)return;
    const receipt=info.last_save;
    const saved=info.saved&&!marks.pending()&&!marks.unsaved()&&!formDrafts.has(tabKey());
    const date=receipt?.at?new Date(receipt.at):null;
    const when=date&&Number.isFinite(date.getTime())?date.toLocaleString(undefined,{dateStyle:'medium',timeStyle:'short'}):'';
    root.innerHTML='<div class="file-health"><div class="health-caption">'+icon(saved?'good':'document',20)+'<strong>'+
      (saved?'PDF up to date':formDrafts.has(tabKey())?'Form draft not applied':receipt?'Changes since your save':'Local workspace')+'</strong></div>'+
      '<h3>'+esc(pdf.name)+'</h3><p>'+pdf.pages.length+' page'+(pdf.pages.length===1?'':'s')+'</p></div>'+
      (receipt?'<h3>Last confirmed save</h3><p class="receipt-name">'+esc(receipt.name)+'</p><p>'+esc(when)+(receipt.method==='device'?' · Saved through your device':'')+'</p>':
       '<p>No confirmed PDF save here yet. A browser download may already be in your Downloads folder.</p>')+
      (pdf.signed?'<p class="studio-error">This PDF has a signature. Keep the signed original. Edits belong in a separate copy.</p>':'')+
      '<h3>What travels with a PDF?</h3><p>Save includes page changes, applied form fields and PDF annotations, including public drawing notes.</p>'+
      '<p>Use Deliver for review pins, responses or a client package. Workspace chat and private notes stay here.</p>'+
      (formDrafts.has(tabKey())?button('forms','Review form draft','forms'):button('save-now','Save PDF','save','Save PDF','class="primary"')+button('save-as','Save as…','document'))+
      button('output','Preview and deliver','send');
  }
  handlers['file-status']={info:['good','File status'],async render({root,valid}){
    const at=current();if(!at)return;
    const info=await api('document_state',{review:at.review,id:at.doc});
    if(valid()&&at.review===s.review&&at.doc===s.doc)paintFileStatus(root,info);
  }};
  function refreshStatus(){
    const pdf=current();if(!pdf)return;
    const page=pdf.pages[s.page-1];if(!page)return;
    const width=$('paper')?.getBoundingClientRect().width||0;
    const value=Math.round(100*width/page.w);
    const zoom=foot.querySelector('.zoom-value');zoom.textContent=value?value+'%':'Fit';zoom.setAttribute('aria-label',zoom.textContent+' · Fit to width');zoom.title='Fit width · '+Math.round(s.zoom*100)+'% of available space';
    if(tabs.has(tabKey()))Object.assign(tabs.get(tabKey()),{zoom:s.zoom,mode,page:s.page});
    const pending=marks.pending()||marks.unsaved();
    const draft=formDrafts.has(tabKey());
    const text=draft?'Form draft':pending?'Editing…':pdf.saved?'PDF saved':pdf.lastSave?'PDF needs update':'Local workspace';
    const save=$('general-tools').querySelector('[data-general=save]');
    const badge=draft?'draft':pending?'working':pdf.saved?'saved':pdf.lastSave?'changed':'local';
    if(save&&save.dataset.writeState!==badge){
      save.dataset.writeState=badge;
      save.title='Save PDF · '+text;
      save.setAttribute('aria-label','Save PDF · '+text);
    }
    if(status.dataset.value!==text){
      status.dataset.value=text;status.innerHTML='<button data-studio="file-status" aria-label="'+esc(text)+' · File status" aria-controls="studio-pane">'+
        icon(draft?'forms':pending?'markup':pdf.saved?'good':'document',16)+'<span>'+text+'</span></button>';
      status.title=draft?'Unapplied fields are held in this tab. Return to Fill form to apply them.':pending?'An edit is still in progress.':pdf.saved?'Current drawing was saved to a PDF.':'Edits are stored here. Use Save for the PDF; Deliver to include comments.';
    }
  }
  function refresh(){
    if(body.classList.contains('home-open')){closePanel();return}
    const key=tabKey(),changed=last!==key;
    const menuAvailable=!!current();
    for(const pair of menu.querySelectorAll('.menu-pair'))pair.hidden=!menuAvailable;
    for(const k of ['toggle-marks','file-status','tabs'])menu.querySelector('[data-studio="'+k+'"]').hidden=!menuAvailable;
    if(changed){
      last=key;closePanel();reader.reset();
      if(mode!=='expert'){mode=tabs.get(key)?.mode||'read';toolGroup='markup'}
    }
    if(s.mode!=='sheet'&&mode!=='expert'){
      mode='review';if(panel&&!['filters','register','tabs','signoff'].includes(panel))closePanel();
    }
    renderTabs();nav();applyLens();reader.track();if(changed)checkSaved();
    const pdf=current();
    if(pdf){
      if(document.activeElement!==input)input.value=s.page;
      input.nextElementSibling.textContent=' / '+pdf.pages.length;
      foot.querySelector('[data-studio=prev]').disabled=s.page<=1;
      foot.querySelector('[data-studio=next]').disabled=s.page>=pdf.pages.length;
      refreshStatus();
      if(panel&&panelHost&&['outline','takeoff'].includes(panel)&&!panelHost.contains(document.activeElement))openPanel(panel,{refresh:true});
      document.dispatchEvent(new CustomEvent('studio-page',{detail:{review:s.review,doc:s.doc,page:s.page}}));
      reader.repaint();
    }
    review.refresh();
  }
  const actions={
    undo:()=>host.undoRedo(false),redo:()=>host.undoRedo(true),'toggle-marks':()=>marks.show(!marks.shown()),
    open:()=>home.choosePdf(),expert:()=>setMode(mode==='expert'?'read':'expert'),dismiss:()=>closePanel(true),
    'save-now':()=>host.saver.save(),'save-as':()=>host.saver.saveAs(),print:()=>host.print(),
    'history-back':()=>reader.travel(-1),'history-forward':()=>reader.travel(1),
    draw:()=>setMode('markup'),measure:()=>setMode('markup',{group:'measure'}),
    prev:()=>host.page(s.doc,s.page-1),next:()=>host.page(s.doc,s.page+1),
    minus:()=>host.stepZoom(-1),plus:()=>host.stepZoom(1),'fit-width':()=>host.zoom(1),'fit-page':()=>{
      const area=$('scroll'),p=current()?.pages[s.page-1];if(!area||!p)return;
      const pad=innerWidth<760?12:40;
      host.zoom(Math.min(1,(area.clientHeight-pad)*p.w/((area.clientWidth-pad)*p.h)));
      area.scrollTo(0,0);
    }
  };
  async function dispatch(cmd){
    if(Object.hasOwn(modes,cmd))setMode(cmd);
    else if(Object.hasOwn(actions,cmd))await actions[cmd]();
    else if(Object.hasOwn(handlers,cmd)||['pages','filters'].includes(cmd))openPanel(cmd);
  }
  quickFind(services,dispatch);
  document.addEventListener('click',services.running(async e=>{
    const b=e.target.closest('button');if(!b||b.disabled)return;
    const d=b.dataset;
    if(d.tabOpen)return chooseTab(d.tabOpen);
    if(d.tabClose){await closeTab(d.tabClose);if(panel==='tabs')openPanel('tabs',{refresh:true});return}
    if(d.docOpen){closePanel();host.page(d.docOpen,1);return}
    if(d.studio)await dispatch(d.studio);
  }));
  document.addEventListener('keydown',e=>{
    if(e.defaultPrevented||document.querySelector('dialog[open]')||e.target.closest?.('#assistant-panel'))return;
    const combo=e.ctrlKey||e.metaKey,key=e.key.toLowerCase();
    if(combo&&key==='o'){e.preventDefault();home.choosePdf();return}
    if(!current())return;
    if(e.altKey&&!combo&&['ArrowLeft','ArrowRight'].includes(e.key)&&!e.target.closest?.('input,select,textarea,[contenteditable=true]')){
      e.preventDefault();reader.travel(e.key==='ArrowLeft'?-1:1);return
    }
    if(combo&&key==='f'){e.preventDefault();if(panel==='search')pane.querySelector('input')?.select();else openPanel('search');return}
    if(combo&&key==='g'){e.preventDefault();input.focus();input.select();return}
    if(e.key==='Escape'&&panel){e.preventDefault();closePanel(true);return}
    if(combo||e.altKey||e.target.closest?.('input,select,textarea,button,[contenteditable=true]')||marks.active())return;
    if(['PageDown','PageUp','Home','End'].includes(e.key)){
      e.preventDefault();host.page(s.doc,({PageDown:s.page+1,PageUp:s.page-1,Home:1,End:current().pages.length})[e.key]);
    }
  },true);
  // Navigation is a declarative request from the same API used by the
  // built-in assistant and connected agents; it cannot submit a tool.
  function present(view){
    if(!current()||(view.doc&&view.doc!==s.doc)||(view.review&&view.review!==s.review))return;
    const next=view.markup_id?'markup':view.surface;
    if(next&&next!==mode)setMode(next,{quiet:true});
    if(view.markup_id)marks.select(view.markup_id,s.doc,view.page||s.page);
    const show=view.find?'search':view.panel;
    if(show==='none')closePanel();
    else if(show&&(panel!==show||view.find)&&(['pages','filters'].includes(show)||Object.hasOwn(handlers,show))){
      openPanel(show,{refresh:panel===show,agent:true,find:view.find});
    }
  }
  document.addEventListener('markzero-back',e=>{
    if(panel)closePanel(true);
    else if(marks.finishEditor()){e.preventDefault();return}
    else if(marks.active())marks.setTool('select');
    else if(marks.selectedIds().length)marks.deselect();
    else if(!body.classList.contains('home-open')&&mode!=='read'&&s.doc)setMode('read');
    else if(!body.classList.contains('home-open'))services.running(()=>home.show('*home'))();
    else return;
    e.preventDefault();
  });
  document.addEventListener('markzero-tool',e=>{
    if(mode!=='expert'&&mode!=='markup'&&e.detail.tool!=='select'&&current()){
      closePanel();mode='markup';applyLens();
    }
  });
  new MutationObserver(()=>{const on=body.classList.contains('home-open');if(on!==wasHome){wasHome=on;refresh()}}).observe(body,{attributes:true,attributeFilter:['class']});
  let wasHome=body.classList.contains('home-open');
  return {refresh,refreshStatus,checkSaved,present,requireApplied,hasDraft:()=>formDrafts.has(tabKey()),hasDrafts:()=>formDrafts.size>0,afterPaint:reader.afterPaint,openPanel,closePanel,setMode,mode:()=>mode,
    measure:on=>mode==='expert'?modules.show('measure',on):setMode('markup',{group:on?'measure':'markup'}),
    selection:()=>{document.dispatchEvent(new Event('studio-selection'));if(mode==='read'&&marks.selectedIds().length)setMode('markup');refreshStatus();review.refresh()},
    layout:anchor=>{setMode('expert');modules.menu(anchor)},
    context:()=>({surface:mode,panel,open_documents:[...tabs.values()].map(({review,id,page})=>({review,id,page}))})};
}

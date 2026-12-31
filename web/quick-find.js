/* One local, keyboard-accessible command surface. Its entries are taken from
   the current workspace and the same tool definitions that build the UI.
   Only stable identifiers for pinned tools are remembered, never search text. */
import {toolGroups} from './document-studio.js';

const keyName='markzero.studio.favoriteCommands';
const normalize=v=>String(v||'').normalize('NFKD').replace(/\p{M}/gu,'').toLocaleLowerCase().trim();

export function quickFind(host,dispatch){
  const {current,home,marks,state:s,icon,esc,flash}=host;
  const mac=/Mac|iPhone|iPad/.test(navigator.platform||''),mod=mac?'⌘':'Ctrl+';
  const shortcut=mod+'K';
  const box=document.createElement('dialog');
  box.className='command-picker';
  box.setAttribute('aria-label','Quick find');
  box.innerHTML='<div class="command-search">'+icon('search',22)+'<input role="combobox" type="text" spellcheck="false" autocomplete="off" aria-label="Search tools and files" aria-expanded="true" aria-controls="command-options" aria-autocomplete="list" placeholder="Tools, files or page…">'+
    '<button type="button" aria-label="Close quick find" data-dismiss>'+icon('close',18)+'</button></div>'+
    '<div class="command-summary"><span role="status"></span><button type="button" class="pin-favorite">'+icon('pin',15)+'<span>Pin tool</span></button></div>'+
    '<div id="command-options" role="listbox" aria-label="Matching commands"></div>'+
    '<div class="command-guide"><span><kbd>↑</kbd> <kbd>↓</kbd> Choose</span><span><kbd>Enter</kbd> Open</span><span><kbd>Esc</kbd> Close</span></div>';
  document.body.append(box);
  const input=box.querySelector('input'),list=box.querySelector('[role=listbox]'),status=box.querySelector('[role=status]'),pin=box.querySelector('.pin-favorite');
  const opener=document.createElement('button');
  opener.id='quick-find';opener.type='button';opener.title='Quick find ('+shortcut+')';
  opener.setAttribute('aria-haspopup','dialog');opener.setAttribute('aria-keyshortcuts','Control+K Meta+K');
  opener.innerHTML=icon('search',18)+'<span>Search tools & files</span> <kbd>'+shortcut+'</kbd>';
  const entry=document.createElement('button');entry.id='menu-quick-find';entry.type='button';entry.setAttribute('aria-haspopup','dialog');
  entry.innerHTML=icon('search',18)+'<span>Quick find</span><kbd aria-hidden="true">'+shortcut+'</kbd>';
  document.getElementById('header-actions').prepend(entry);
  document.getElementById('assistant-toggle').before(opener);
  let all=[],visible=[],chosen=0,origin=null,favs=new Set();
  try{const ids=JSON.parse(localStorage.getItem(keyName)||'[]');if(Array.isArray(ids))favs=new Set(ids.slice(0,32))}catch{}
  function sources(){
    const commands=[],p=current(),library=home.directory();
    const add=(id,label,i,section,hint='',keys='',run=()=>dispatch(id),fav=true)=>{
      if(label)commands.push({id,label,i,section,hint,keys,run,fav,pinned:fav&&favs.has(id),match:normalize([label,id,section,hint].join(' ')),title:normalize(label)});
    };
    add('open','Open PDF','folder','Workspace','new upload browse',mod+'O');
    if(p){
      add('search','Find in PDF','search','Read','text word phrase',mod+'F');
      add('file-status','File status','good','Document','last saved local changes download location');
      add('read','Read','read','Mode','copy text highlight selection');
      add('markup','Mark up','markup','Mode','draw annotate edit');
      add('review','Review','review','Mode','comments feedback issues');
      const aliases={pages:'extract delete insert reorder organize split',merge:'combine append insert',ocr:'OCR scan searchable',redact:'sanitize remove hide information',forms:'fields form',signature:'signature ink',register:'annotations issues comments pins author filter',compare:'overlay revisions differences',output:'delivery export clean original PDF recipient package client ZIP',compress:'size reduce optimize',signoff:'sign off submit approval quality',styles:'save preset symbol',takeoff:'quantity totals Excel spreadsheet'};
      for(const [section,items] of toolGroups)for(const [id,label,i] of items)add(id,label,i,section,aliases[id]||'',id==='print'?mod+'P':'');
      add('fit-page','Fit whole page','expand','View');add('fit-width','Fit to width','fit','View');
      add('toggle-marks',marks.shown()?'Hide markups':'Show markups','layers','View','visibility');
      add('tabs','Open documents','layers','View','tabs');
      for(const dir of ['back','forward']){
        const el=document.querySelector('[data-studio="history-'+dir+'"]');
        if(el&&!el.disabled)add('history-'+dir,el.title.split(' (')[0],dir==='back'?'left':'right','View','previous next location',dir==='back'?'Alt+←':'Alt+→');
      }
      if(marks.shown())for(const tool of marks.commands()){
        add('tool:'+tool.id,tool.name,tool.measure?'measure':'markup',tool.measure?'Measurement':'Drawing',tool.id,tool.key,()=>{
          host.setMode('markup',{group:tool.measure?'measure':'markup'});
          marks.choose(tool.id);
        });
      }
      for(const r of s.docs)if(r.id!==s.doc&&r.pages?.length)add('file:'+r.id,r.label||r.name,'document','This review','','',()=>host.page(r.id,1),false);
      for(const r of s.rows)if(r.doc===s.doc&&r.page)add('comment:'+r.id,r.id+' · '+(r.title||r.text||'Comment').slice(0,180),'pin','Page '+r.page,r.owner,'',()=>{host.closePanel();host.jump(r.id,true)},false);
    }
    add('assistant','Open assistant','star','Workspace','AI agent chat questions', '',()=>host.assistant().show());
    add('connections','Connections & agents','shield','Settings','models provider access permissions', '',host.setup);
    add('settings','Workspace settings','sliders','Settings','backup recovery updates identity', '',host.settings);
    add('theme','Switch theme','theme','Settings','light dark appearance','',host.changeTheme);
    if(!document.body.classList.contains('home-open'))add('home','Home','home','Workspace','recent library', '',()=>home.show('*home'));
    for(const r of library.reviews)add('review:'+r.id,r.name,r.project?'folder':'document',r.project?'Project review':'PDF',r.id,'',()=>home.openReview(r.project,r.id),false);
    for(const r of library.projects)add('project:'+r.id,r.name,'folder','Project',r.details?.number,'',()=>home.show(r.id),false);
    return commands;
  }
  function choose(position){
    chosen=visible.length?(position+visible.length)%visible.length:0;
    const item=visible[chosen];
    const prior=list.querySelector('[aria-selected=true]');
    if(prior)prior.setAttribute('aria-selected','false');
    const next=list.children[chosen];
    if(item&&next){
      next.setAttribute('aria-selected','true');input.setAttribute('aria-activedescendant',next.id);
      const r=next.getBoundingClientRect(),b=list.getBoundingClientRect();
      if(r.top<b.top||r.bottom>b.bottom)next.scrollIntoView({block:'nearest'});
    }else input.removeAttribute('aria-activedescendant');
    pin.hidden=!item?.fav;
    if(item?.fav){
      pin.setAttribute('aria-pressed',String(item.pinned));pin.lastElementChild.textContent=item.pinned?'Unpin tool':'Pin tool';
      pin.title=(item.pinned?'Unpin ':'Pin ')+item.label;
    }
  }
  function render(keep=''){
    const q=normalize(input.value),terms=q.split(/\s+/),p=current();
    const max=65;
    const matches=all.filter(r=>terms.every(t=>r.match.includes(t)));
    const score=r=>(q&&r.title===q?18:q&&r.title.startsWith(q)?14:q&&r.title.includes(q)?10:0)+(r.pinned?4:0)+(r.fav?1:0);
    matches.sort((a,b)=>score(b)-score(a));
    const page=q.match(/^(?:p(?:age)?\.?\s*)?(\d+)$/)?.[1];
    if(p&&page&&Number(page)>0&&Number(page)<=p.pages.length)matches.unshift({label:'Go to page '+Number(page),i:'pages',section:'This PDF',run:()=>host.page(p.doc,Number(page))});
    visible=matches.slice(0,max);
    status.textContent=q?(matches.length>max?'First '+max+' of '+matches.length:matches.length+(matches.length===1?' match':' matches')):matches.some(r=>r.pinned)?'Pinned first':'Tools and files';
    list.innerHTML=visible.map((r,i)=>'<div role="option" aria-selected="false" id="quick-option-'+i+'" data-idx="'+i+'"><i>'+icon(r.i,18)+'</i><span>'+esc(r.label)+'<small>'+esc(r.section)+'</small></span>'+(r.pinned?icon('pin',15):'')+(r.keys?'<kbd>'+esc(r.keys)+'</kbd>':'')+'</div>').join('')||'<p>No matches. Try a different word'+(p?' or a page number.':'. Open a PDF to see its tools.')+'</p>';
    list.scrollTop=0;choose(Math.max(0,visible.findIndex(x=>x.id===keep)));
  }
  function close(restore=true){
    box.close();if(restore&&origin?.isConnected)origin.focus({preventScroll:true});origin=null;
    input.value='';all=[];visible=[];list.replaceChildren();
  }
  function show(){
    if(document.querySelector('dialog[open]'))return;
    origin=document.activeElement===entry?document.querySelector('.header-menu'):document.activeElement;
    all=sources();input.value='';box.showModal();input.focus({preventScroll:true});render();
  }
  const invoke=host.running(async index=>{
    const action=visible[index];if(!action)return;
    close(false);await action.run();
  });
  pin.onclick=()=>{
    const item=visible[chosen];if(!item?.fav)return;
    if(!item.pinned&&favs.size>=32){status.textContent='Unpin another tool first.';return}
    if(item.pinned)favs.delete(item.id);else favs.add(item.id);
    try{localStorage.setItem(keyName,JSON.stringify([...favs]))}catch{flash('Pinned only for this window.')}
    item.pinned=!item.pinned;input.focus();render(item.id);
  };
  list.onclick=e=>{const b=e.target.closest('[data-idx]');if(b)void invoke(Number(b.dataset.idx))};
  input.oninput=()=>render();
  input.onkeydown=e=>{
    if(e.isComposing)return;
    if(e.key==='Enter'){e.preventDefault();void invoke(chosen)}
    else if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();choose(chosen+(e.key==='ArrowDown'?1:-1))}
  };
  box.querySelector('[data-dismiss]').onclick=()=>close();
  box.oncancel=e=>{e.preventDefault();close()};
  box.addEventListener('click',e=>{if(e.target===box){const r=box.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)close()}});
  box.addEventListener('close',()=>{if(!box.open){all=[];visible=[];input.value='';list.replaceChildren()}});
  entry.onclick=opener.onclick=show;
  document.addEventListener('keydown',e=>{
    if(e.defaultPrevented||e.altKey||e.isComposing||document.querySelector('dialog[open]'))return;
    const slash=e.key==='/'&&!e.target.closest('input,textarea,select,[contenteditable=true]')&&host.active()!=='expert';
    if(slash||((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k')){
      e.preventDefault();e.stopPropagation();show();
    }
  },true);
}

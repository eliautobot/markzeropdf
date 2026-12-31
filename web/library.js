import {icon} from './icons.js';

export function dueDate(due,done,esc) {
  if (!due) return '';
  const d = /^\d{4}-\d\d-\d\d$/.test(due) && new Date(due+'T00:00:00');
  if (!d || !Number.isFinite(d.getTime())) return 'Due '+esc(due);
  const today = new Date(); today.setHours(0,0,0,0);
  const late = !done && d < today;
  return '<time datetime="'+esc(due)+'" class="'+(late?'past-due':'')+'">'+
    (late?'Overdue · ':!done && d.getTime()===today.getTime()?'Due today · ':'Due ')+
    esc(d.toLocaleDateString(undefined,{month:'short',day:'numeric',year:'numeric'}))+'</time>';
}

// Pins belong to the local device, not an exported PDF or shared review.
// Store only stable IDs; never copy names, client details, or file locations.
export function personalPins(esc,notify) {
  const key='markzero:library-pins:v1';
  let picks=new Set();
  try{
    const saved=JSON.parse(localStorage.getItem(key)||'[]');
    if(Array.isArray(saved))picks=new Set(saved.filter(id=>typeof id==='string'&&id.length<=110).slice(0,32));
  }catch{}
  return {
    has:id=>picks.has(id),
    list:()=>Array.from(picks),
    button(key,name){
      const checked=picks.has(key);
      const action=checked?'Unpin from Home':'Pin to Home';
      return '<button type="button" class="library-pin" data-pin-entry="'+esc(key)+'" aria-pressed="'+checked+
        '" aria-label="'+action+' · '+esc(name)+'" title="'+action+'">'+icon('favorite',18)+'</button>';
    },
    toggle(id,live) {
      picks=new Set([...picks].filter(v=>live.has(v)));
      if(picks.has(id))picks.delete(id);
      else if(picks.size<32)picks.add(id);
      else {notify('Unpin an item first. Home can hold up to 32 pins.');return}
      try{localStorage.setItem(key,JSON.stringify([...picks]))}
      catch{notify('Pins will last only until this window closes.');return}
      notify(picks.has(id)?'Pinned to Home':'Unpinned');
    }
  };
}

export function libraryStart(data,esc,opening,pins) {
  const reviews=[...data.reviews].sort((a,b)=>(b.updated||'').localeCompare(a.updated||''));
  const names=new Map(data.projects.map(p=>[p.id,p.name]));
  const pinned=pins.list().map(key=>{
    const project=key.startsWith('p:'),id=key.slice(2);
    const item=(project?data.projects:reviews).find(r=>r.id===id);
    if(!item)return '';
    return '<div class="pin-tile"><button class="go-to-pin" '+(project?'data-project-key':'data-recent')+'="'+esc(id)+'">'+
      '<span class="tile-icon">'+icon(project?'folder':'document',19)+'</span><span class="lib-title"><b>'+esc(item.name)+'</b>'+
      '<small>'+esc(project?'Project':names.get(item.project)||'Personal PDF')+'</small></span></button>'+pins.button(key,item.name)+'</div>';
  }).join('');
  const recent=reviews.filter(r=>!pins.has('r:'+r.id)).slice(0,8).map(r=>{
    const label=names.get(r.project);
    const n=Object.values(r.states).reduce((a,b)=>a+b,0);
    const done=(r.states.closed||0)+(r.states.disagreed||0);
    const date=r.updated && new Date(r.updated).toLocaleDateString(undefined,{day:'numeric',month:'short'});
    return '<div class="library-row"><button class="library-entry" data-recent="'+esc(r.id)+'"><span class="tile-icon '+(label?'project-icon':'')+'">'+icon(label?'folder':'document',21)+'</span>'+
      '<span class="lib-title"><b>'+esc(r.name)+'</b><small>'+esc(label||'Personal PDF')+'</small></span><span class="lib-count">'+
      (label?r.documents+' document'+(r.documents===1?'':'s'):r.pages+' page'+(r.pages===1?'':'s'))+
      '</span><span class="lib-count">'+(n? (n-done)+' open':r.markups+' markup'+(r.markups===1?'':'s'))+
      '</span><span class="lib-date">'+(dueDate(r.details.due,!!n&&n===done,esc)||esc(date||''))+'</span>'+icon('right',16)+'</button>'+pins.button('r:'+r.id,r.name)+'</div>';
  }).join('');
  return '<div class="library"><div class="library-head"><h1>Home</h1><span>'+icon('shield',16)+' Local workspace</span></div>'+
    '<section class="library-hero"><div><span class="hero-label"><i></i> MARKZERO<span>PDF</span></span>'+
    '<h2>'+(reviews.length?'Pick up where you left off.':'Make your mark.')+'</h2>'+
    '<p>Open a PDF to read, annotate or review. Your original stays untouched until you save.</p><div class="hero-buttons">'+
    '<button class="primary" data-open-pdf'+(opening?' disabled':'')+'>'+icon('folder',19)+(opening?'Opening…':'Open PDF')+'</button>'+
    '<button data-new-project>'+icon('plus',18)+'New project</button></div></div><img src="/paper-stack.svg" alt="" width="512" height="320"></section>'+
    (pinned?'<div class="library-head"><h2>Pinned</h2></div><section class="pinned-shelf" aria-label="Pinned work">'+pinned+'</section>':'')+
    (recent?'<div class="library-head"><h2>Recent work</h2><button data-project-key="*pdfs">All PDFs '+icon('right',16)+'</button></div><section class="library-list">'+recent+'</section>':reviews.length?'':
    '<div class="library-head"><h2>Get started</h2></div><div class="intro-choices">'+
    [['read','Read & find','Select text, search pages and save bookmarks.'],['markup','Mark up','Edit annotations and measure drawings.'],['review','Review together','Track decisions with your team and AI.']].map(([i,t,s])=>
      '<button data-intent="'+i+'" '+(i==='review'?'data-new-project':'data-open-pdf')+'><span class="tile-icon">'+icon(i,22)+'</span><strong>'+t+'</strong><span>'+s+'</span>'+icon('next',18)+'</button>').join('')+'</div>')+
    '<div class="drop-tip">'+icon('download',17)+' Drop a PDF anywhere here to open it</div></div>';
}

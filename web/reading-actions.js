/* PDF.js exposes text runs and link destinations. Use the displayed page,
   including its rotation and crop, as the coordinate space shared with the
   markup layer. A selection is one native annotation with multiple quads. */
const $=id=>document.getElementById(id);
const clamp=n=>Math.max(0,Math.min(n,1));

function quadsFor(range,layer,paper){
  const box=paper.getBoundingClientRect(),rotation=Number(layer.dataset.mainRotation||0)*Math.PI/180;
  const regions=[],runs=document.createTreeWalker(layer,NodeFilter.SHOW_TEXT);
  const text=document.createRange();
  for(let node=runs.nextNode();node;node=runs.nextNode()){
    if(!range.intersectsNode(node)||!node.length)continue;
    text.selectNodeContents(node);
    if(node===range.startContainer)text.setStart(node,range.startOffset);
    if(node===range.endContainer)text.setEnd(node,range.endOffset);
    if(!text.toString().trim())continue;
    const style=getComputedStyle(node.parentElement);
    const transform=new DOMMatrixReadOnly(style.transform==='none'?undefined:style.transform);
    const angle=rotation+Math.atan2(transform.b,transform.a);
    const x=Math.cos(angle),y=Math.sin(angle),ax=Math.abs(x),ay=Math.abs(y);
    for(const rect of text.getClientRects()){
      if(rect.width<.25||rect.height<.25)continue;
      // Recover the text-aligned rectangle from the range's axis-aligned box.
      // At 45 degrees both projections are equal, so use the run's advance height.
      const det=ax*ax-ay*ay;
      const line=parseFloat(style.fontSize)*Math.hypot(transform.c,transform.d);
      let h=Math.abs(det)>.2?(ax*rect.height-ay*rect.width)/det:line;
      if(!(h>0))h=line;
      const w=ax>ay?(rect.width-h*ay)/ax:(rect.height-h*ax)/ay;
      if(!(w>0&&h>0))continue;
      const cx=(rect.left+rect.right)/2-box.left,cy=(rect.top+rect.bottom)/2-box.top;
      regions.push([[-1,-1],[1,-1],[1,1],[-1,1]].flatMap(([a,b])=>[
        clamp((cx+(a*w*x-b*h*y)/2)/box.width),clamp((cy+(a*w*y+b*h*x)/2)/box.height)
      ]));
      if(regions.length>500)throw Error('Select up to 500 text runs per markup.');
    }
  }
  return regions;
}

export function readingActions(host){
  const {current,state:s,flash,marks,icon}=host;
  const bar=document.createElement('div');
  bar.className='text-actions';bar.setAttribute('role','group');bar.setAttribute('aria-label','Selected PDF text');bar.hidden=true;
  bar.innerHTML=[['Highlight','Highlight','H'],['Underline','Underline','U'],['StrikeOut','Strike through','S'],['Squiggly','Wavy underline','W']].map(([type,label,glyph])=>
    '<button type="button" data-text-mark="'+type+'" aria-label="'+label+'" title="'+label+'"><b aria-hidden="true">'+glyph+'</b></button>').join('')+
    '<button type="button" aria-label="Dismiss selection" title="Dismiss selection" data-dismiss-text>'+icon('close',16)+'</button>';
  document.body.append(bar);
  let selection=null,frame=0,timer,creating=false;
  function hide(){bar.hidden=true;selection=null;clearTimeout(timer);cancelAnimationFrame(frame)}
  function place(){
    const p=current();
    if(!selection||!p||selection.paper!==$('paper')||host.active()!=='read'||document.querySelector('dialog[open]'))return hide();
    const r=selection.range.getBoundingClientRect(),a=$('scroll').getBoundingClientRect();
    if(r.bottom<a.top||r.top>a.bottom||r.right<a.left||r.left>a.right){bar.hidden=true;return}
    bar.hidden=false;
    const w=bar.offsetWidth,h=bar.offsetHeight;
    const left=Math.max(a.left+4,Math.min(a.right-w-4,(r.left+r.right-w)/2));
    const above=r.top-h-10;
    const top=above>a.top?above:Math.min(a.bottom-h-5,r.bottom+10);
    bar.style.left=Math.max(5,Math.min(innerWidth-w-5,left))+'px';
    bar.style.top=Math.max(5,Math.min(innerHeight-h-5,top))+'px';
  }
  function sync(){
    const sel=getSelection(),paper=$('paper'),layer=paper?.querySelector('.textLayer');
    if(!layer||host.active()!=='read'||!sel?.rangeCount||sel.isCollapsed||!layer.contains(sel.anchorNode)||!layer.contains(sel.focusNode)||!sel.toString().trim())return hide();
    selection={range:sel.getRangeAt(0).cloneRange(),paper,layer,at:current()};
    // Keyboard and accessibility selections can start below the fold on a
    // zoomed sheet. Reveal only a newly made selection, never fight scrolling.
    const scroll=$('scroll'),a=scroll.getBoundingClientRect(),r=selection.range.getBoundingClientRect();
    if(r.bottom<a.top||r.top>a.bottom||r.right<a.left||r.left>a.right){
      scroll.scrollBy({left:(r.left+r.right-a.left-a.right)/2,top:(r.top+r.bottom-a.top-a.bottom)/2});
    }
    place();
  }
  document.addEventListener('selectionchange',()=>{
    clearTimeout(timer);
    if(!getSelection()?.isCollapsed)timer=setTimeout(sync,125);
    else if(!bar.contains(document.activeElement))hide();
  });
  document.addEventListener('scroll',()=>{if(selection){cancelAnimationFrame(frame);frame=requestAnimationFrame(place)}},true);
  document.addEventListener('pointerdown',e=>{if(!bar.contains(e.target)&&selection)hide()},true);
  const dismiss=e=>{
    if(!bar.hidden&&!document.querySelector('dialog[open]')){
      e.preventDefault();e.stopImmediatePropagation();hide();getSelection()?.removeAllRanges();
    }
  };
  document.addEventListener('keydown',e=>{if(e.key==='Escape')dismiss(e)},true);
  document.addEventListener('markzero-back',dismiss,true);
  bar.onpointerdown=e=>e.preventDefault();
  bar.onclick=host.running(async e=>{
    const b=e.target.closest('button');if(!b||creating)return;
    const variant=b.dataset.textMark;
    if(!variant)return dismiss(e);
    const p=current(),saved=selection;
    if(!saved||!p||saved.paper!==$('paper')||!saved.layer.isConnected||saved.at?.sha!==p.sha||host.active()!=='read')return hide();
    const quads=quadsFor(saved.range,saved.layer,saved.paper);
    if(!quads.length)throw Error('Select the words on one page first.');
    const style=variant==='Highlight'?{color:'#ffe600',opacity:.42}:{variant,color:variant==='Underline'?'#1667d4':'#d13d38',opacity:1};
    creating=true;
    try{
      const row=await marks.create({type:'highlight',width:0,quads,...style},false);
      if(row){hide();getSelection()?.removeAllRanges();flash('Text marked · Undo with Ctrl+Z')}
    }finally{creating=false}
  });

  // History is local to this window and this version of each file. Never
  // carry a destination across an edit that changed the page sequence.
  const trail=new Map();
  let history=null,landing=null;
  function track(){
    const p=current();
    if(!p){hide();return}
    const key=JSON.stringify([p.review,p.doc]);
    history=trail.get(key);
    if(!history||history.sha!==p.sha){
      history={sha:p.sha,stack:[p.page],index:0};
      trail.set(key,history);
      if(trail.size>64)trail.delete(trail.keys().next().value);
    }else if(history.stack[history.index]!==p.page){
      history.stack.splice(history.index+1);
      history.stack.push(p.page);
      if(history.stack.length>80)history.stack.shift();
      history.index=history.stack.length-1;
    }
    for(const dir of [-1,1]){
      const el=document.querySelector('[data-studio="history-'+(dir<0?'back':'forward')+'"]');
      if(el){
        const n=history.stack[history.index+dir];
        el.disabled=!n;
        const label=(dir<0?'Back':'Forward')+(n?' to page '+n:'')+(dir<0?' (Alt+Left)':' (Alt+Right)');
        el.title=label;el.setAttribute('aria-label',label);
      }
    }
    if(selection?.paper!==$('paper'))hide();
  }
  function travel(dir){
    const p=current(),n=history?.stack[history.index+dir];
    if(!p||!n||p.sha!==history.sha)return false;
    history.index+=dir;landing=null;
    host.page(p.doc,n);return true;
  }
  async function links(doc,page,paper,viewport,valid){
    const annotations=await page.getAnnotations({intent:'display'});
    if(!valid()||!paper.isConnected)return;
    const area=document.createElement('div');area.className='pdf-jumps';
    for(const link of annotations){
      // Only same-document destinations. No PDF scripts, URI actions,
      // file launches or implicit external requests.
      if(link.subtype!=='Link'||!link.dest||!Array.isArray(link.rect)||link.url||link.unsafeUrl||link.noHTML)continue;
      const [x,y,r,b]=viewport.convertToViewportRectangle(link.rect);
      const left=clamp(Math.min(x,r)/viewport.width),top=clamp(Math.min(y,b)/viewport.height);
      const width=clamp(Math.max(x,r)/viewport.width)-left,height=clamp(Math.max(y,b)/viewport.height)-top;
      if(!(width>0&&height>0))continue;
      const a=document.createElement('button');a.type='button';
      const label=link.contentsObj?.str||link.titleObj?.str||'Go to linked page';
      a.title=label;a.setAttribute('aria-label',label);
      Object.assign(a.style,{left:100*left+'%',top:100*top+'%',width:100*width+'%',height:100*height+'%'});
      a.onclick=host.running(async()=>{
        const dest=typeof link.dest==='string'?await doc.getDestination(link.dest):link.dest;
        if(!Array.isArray(dest)||!dest.length)throw Error('This link has no page destination.');
        const index=Number.isInteger(dest[0])?dest[0]:await doc.getPageIndex(dest[0]);
        if(!valid()||paper!==$('paper'))return;
        if(index<0||index>=doc.numPages)throw Error('The linked page is no longer available.');
        const p=current();
        if(!p)return;
        landing={doc:p.doc,review:p.review,sha:p.sha,page:index+1,dest};
        if(p.page===index+1)land(viewport);else host.page(p.doc,index+1);
      });
      area.append(a);
    }
    if(area.childElementCount)paper.insertBefore(area,paper.querySelector('.markup-layer,.pins'));
  }
  function land(viewport){
    if(!landing)return;
    const t=landing,p=current();landing=null;
    if(!p||['review','doc','page','sha'].some(k=>p[k]!==t[k]))return;
    const [,type,x,y]=t.dest,scroll=$('scroll'),box=$('paper').getBoundingClientRect(),frame=scroll.getBoundingClientRect();
    const [left,top]=type?.name==='XYZ'&&Number.isFinite(x)&&Number.isFinite(y)?viewport.convertToViewportPoint(x,y):[0,0];
    scroll.scrollTo({left:scroll.scrollLeft+box.left-frame.left+left-24,top:scroll.scrollTop+box.top-frame.top+top-28});
  }
  return {hide,links,land,track,travel};
}

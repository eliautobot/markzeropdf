/** A compact surface for the normal drawing commands. Settings still go
 * through the same version checks, undo transaction and live toolbar.
 * Only tool IDs, never sheet data, are remembered on this device. */
import {icon} from './icons.js';

const shortcutKey='markzero.shelf.pins';
const pinLimit=5;
const read=()=>{
  try{
    const values=JSON.parse(localStorage.getItem(shortcutKey)||'[]');
    if(Array.isArray(values))return [...new Set(values.filter(v=>typeof v==='string'))].slice(0,pinLimit);
  }catch{}
  return [];
};

export function toolShelf({host,bars,properties,apply,change}){
  let favorites=read();
  const doc=document;
  const tools=bars.flatMap(bar=>Array.from(bar.querySelectorAll('[data-tool]')));
  const names=new Map(tools.map(el=>[el.dataset.tool,el.querySelector('.studio-tool-label').textContent]));
  const label=b=>names.get(b.dataset.tool);
  function order(){
    for(const bar of bars){
      const row=bar.querySelector('.markup-tools');
      const priority=b=>b.dataset.tool==='select'?-1:favorites.includes(b.dataset.tool)?favorites.indexOf(b.dataset.tool):pinLimit;
      const sorted=tools.filter(b=>row.contains(b)).sort((a,b)=>priority(a)-priority(b));
      // Reorder the DOM, not just the CSS, so Tab follows the visible strip.
      sorted.forEach((b,i)=>{if(row.children[i]!==b)row.insertBefore(b,row.children[i]||null)});
    }
  }
  function gallery(bar){
    const measure=bar===bars[1];
    const choices=tools.filter(b=>bar.contains(b));
    const extra=Array.from(bar.querySelectorAll('[data-act=scale],[data-act=table],[data-act=box]'));
    host.modal(measure?'Measuring tools':'Drawing tools',
      '<section class="tool-shelf"><p class="shelf-info">Star up to '+pinLimit+' favorites to move them up front.</p>'+
      '<div class="shelf-grid"></div><div class="shelf-extras"></div><span role="status" class="shelf-hint"></span></section>');
    const root=doc.querySelector('#mb .tool-shelf'),grid=root.querySelector('.shelf-grid');
    const status=root.querySelector('[role=status]');
    for(const source of choices){
      const name=label(source),id=source.dataset.tool;
      const tile=doc.createElement('div');
      tile.className='shelf-tile';
      const choose=doc.createElement('button');
      choose.type='button';choose.dataset.pick=id;
      choose.title=source.title;choose.disabled=source.disabled;
      choose.setAttribute('aria-pressed',source.getAttribute('aria-pressed'));
      choose.append(source.querySelector('svg').cloneNode(true),doc.createTextNode(name));
      choose.addEventListener('click',()=>{
        host.closeModal();
        if(source.getAttribute('aria-pressed')!=='true')source.click();
        if(!doc.querySelector('#modal[open]'))source.focus({preventScroll:true});
        reveal(source);
      });
      tile.append(choose);
      if(id!=='select'){
        const pin=doc.createElement('button');
        pin.type='button';pin.className='shelf-pin';pin.innerHTML=icon('favorite',17);
        const update=()=>{
          const on=favorites.includes(id);
          pin.setAttribute('aria-pressed',String(on));
          pin.title=(on?'Unstar ':'Star ')+name;pin.setAttribute('aria-label',pin.title);
        };
        pin.onclick=()=>{
          const add=!favorites.includes(id);
          if(add&&favorites.length>=pinLimit){
            status.textContent='Unstar one of your favorites first.';return;
          }
          favorites=add?[...favorites,id]:favorites.filter(k=>k!==id);
          update();order();status.textContent=(add?'Starred ':'Unstarred ')+name;
          try{localStorage.setItem(shortcutKey,JSON.stringify(favorites))}catch{status.textContent+=' for this session'}
        };
        update();tile.append(pin);
      }
      grid.append(tile);
    }
    const actions=root.querySelector('.shelf-extras');
    for(const source of extra){
      const button=doc.createElement('button');
      button.type='button';button.disabled=source.disabled;button.textContent=source.textContent.trim();
      if(source.hasAttribute('aria-pressed'))button.setAttribute('aria-pressed',source.getAttribute('aria-pressed'));
      button.onclick=()=>{host.closeModal();source.click()};
      actions.append(button);
    }
    (grid.querySelector('button[aria-pressed=true][data-pick]')||grid.querySelector('button:not(:disabled)'))?.focus({preventScroll:true});
  }
  function reveal(button){
    requestAnimationFrame(()=>{
      const strip=button?.parentElement;
      if(!strip?.clientWidth||strip.scrollWidth<=strip.clientWidth)return;
      const r=button.getBoundingClientRect(),edge=strip.getBoundingClientRect();
      if(r.left<edge.left||r.right>edge.right)strip.scrollLeft+=r.left-edge.left-(edge.width-r.width)/2;
    });
  }
  for(const bar of bars){
    const show=doc.createElement('button');
    show.type='button';show.className='shelf-open';show.title=bar===bars[0]?'All drawing tools':'All measuring tools';
    show.setAttribute('aria-label',show.title);show.setAttribute('aria-haspopup','dialog');
    show.innerHTML=icon('tools',17)+'<span>All</span>';show.onclick=()=>gallery(bar);
    bar.querySelector('.markup-tools').after(show);
  }
  order();
  doc.addEventListener('markzero-tool',e=>reveal(tools.find(b=>b.dataset.tool===e.detail.tool)));
  const style=doc.createElement('button');
  style.className='shelf-style';style.type='button';style.title='Drawing style and properties';
  style.setAttribute('aria-haspopup','dialog');
  style.innerHTML=icon('sliders',16)+'<span>Style</span>';
  properties.before(style);
  let inspector,selection;
  function sync(key,changed=true){
    if(!inspector)return;
    if(!inspector.isConnected||!inspector.closest('dialog[open]')){inspector=null;return}
    if(key!==selection||!properties.childElementCount){inspector=null;host.closeModal();return}
    if(!changed)return;
    const active=doc.activeElement,group=inspector.querySelector('.markup-props');
    const field=group.contains(active)?active.dataset.set:null;
    const value=active.dataset?.value;
    group.replaceChildren(...Array.from(properties.children,node=>node.cloneNode(true)));
    if(field){
      const match=Array.from(group.querySelectorAll('[data-set]')).find(b=>b.dataset.set===field&&b.dataset.value===value);
      match?.focus({preventScroll:true});
    }
  }
  let currentKey;
  style.onclick=()=>{
    if(!properties.childElementCount)return;
    selection=currentKey;
    host.modal('Style & properties','<section class="shelf-styles"><div class="markup-props"></div>'+
      '<footer><span class="hint">Changes apply as you go.</span><button type="button" class="primary" data-done>Done</button></footer></section>');
    inspector=doc.querySelector('#mb .shelf-styles');
    const group=inspector.querySelector('.markup-props');
    group.addEventListener('click',event=>{
      const b=event.target.closest('button');
      if(!b||b.disabled)return;
      if(b.dataset.act){inspector=null;host.closeModal()}
      apply(event);
    });
    group.addEventListener('change',event=>{
      if(event.target.dataset.set)change(event.target.dataset.set,event.target.value);
    });
    inspector.querySelector('[data-done]').onclick=()=>{inspector=null;host.closeModal()};
    sync(currentKey);
    inspector?.querySelector('button,select,input')?.focus({preventScroll:true});
  };
  return (key,changed=false)=>{currentKey=key;sync(key,changed)};
}

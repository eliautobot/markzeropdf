/* Window placement is local to a sheet. Comment records and drafts are owned by the editor. */
export class SheetCards {
  constructor({makeCard, select, repaint, refit}) {
    this.makeCard = makeCard;
    this.select = select;
    this.repaint = repaint;
    this.refit = refit;
    this.widthKey = 'markzeropdf.organizedWidth';
    this.trayPreference = Number(localStorage.getItem(this.widthKey)) || null;
    this.pages = new Map();
    this.observer = new ResizeObserver(entries => {
      if(!this.stage) return;
      if(entries.some(entry=>entry.target===this.stage)){
        this.sizeTray();
        const width=this.stage.clientWidth;
        if(width&&width!==this.stageWidth){
          this.stageWidth=width;
          this.refit();
          clearTimeout(this.resizeTimer);
          this.resizeTimer=setTimeout(()=>this.repaint(),140)
        }
      }
      this.applyLayout();
    });
    this.nodes = new Map();
    this.frame = 0;
    this.order = 0;
  }

  page(key, initial, compact) {
    if (!this.pages.has(key)) {
      const page = {windows: new Map(), grid: true, compare: false, active: '', gridScroll: 0, scrollX: 0, scrollY: 0};
      this.pages.set(key, page);
      if (initial) this.open(page, initial, compact);
    }
    return this.pages.get(key);
  }

  renameComments(review, aliases) {
    if (!aliases.size) return;
    for (const [key,page] of this.pages) {
      if (JSON.parse(key)[0] !== review) continue;
      for (const id of [...page.windows.keys()]) {
        if (!aliases.has(id)) continue;
        page.windows.set(aliases.get(id), page.windows.get(id));
        page.windows.delete(id);
      }
      page.active = aliases.get(page.active) || page.active;
    }
  }

  removeMissing(review, activeIds) {
    for (const [key,page] of this.pages) {
      if (JSON.parse(key)[0] !== review) continue;
      for (const id of page.windows.keys()) {
        if (!activeIds.has(id)) page.windows.delete(id);
      }
      if (!activeIds.has(page.active)) page.active = '';
    }
  }

  open(page, id, compact = false) {
    if (!page.windows.has(id)) {
      page.windows.set(id, {tab: 'review', compact, dock: false, position: null, z: 0});
    }
    page.windows.get(id).z = ++this.order;
    page.active = id;
    return page.windows.get(id);
  }

  detach() {
    if (this.stage?.isConnected) {
      this.pageState.scrollX = this.scroll.scrollLeft;
      this.pageState.scrollY = this.scroll.scrollTop;
      if (this.pageState.grid) this.pageState.gridScroll = this.tray.scrollTop;
    }
    clearTimeout(this.resizeTimer);
    this.observer.disconnect();
    cancelAnimationFrame(this.frame);
    this.frame = 0;
    this.stage = null;
    this.nodes.clear();
  }

  mount(stage, page, rows) {
    this.stage = stage;
    this.stageWidth = stage.clientWidth;
    this.pageState = page;
    this.scroll = stage.querySelector('#scroll');
    this.tray = stage.querySelector('#slot');
    this.tray.className = 'sheet-windows';
    this.tray.setAttribute('role', 'group');
    this.tray.setAttribute('aria-label', 'Open comment cards');
    this.svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    this.svg.classList.add('cords');
    this.svg.setAttribute('aria-hidden', 'true');
    stage.insertBefore(this.svg, this.tray);
    this.addDivider();
    this.scroll.addEventListener('scroll', () => this.schedule(), {passive:true});
    this.tray.addEventListener('scroll', () => this.schedule(), {passive:true});
    this.observer.observe(stage);
    this.observer.observe(stage.querySelector('#paper'));
    this.sync(rows);
    this.tray.scrollTop = page.gridScroll;
  }

  sizeTray(requested = this.trayPreference) {
    const width = this.stage.clientWidth;
    const max = Math.max(0, width - 232);
    const min = Math.min(272, max);
    const initial = Math.min(386, Math.max(286, width * .32));
    const size = Math.round(Math.max(min, Math.min(max, requested ?? initial)));
    this.stage.style.setProperty('--tray-width', size + 'px');
    this.divider.setAttribute('aria-valuemin', min);
    this.divider.setAttribute('aria-valuemax', max);
    this.divider.setAttribute('aria-valuenow', size);
    this.divider.setAttribute('aria-valuetext', size + ' pixels wide');
    return size;
  }

  addDivider() {
    const handle = document.createElement('div');
    this.divider = handle;
    handle.className = 'tray-divider';
    handle.tabIndex = 0;
    handle.setAttribute('role','separator');
    handle.setAttribute('aria-orientation','vertical');
    handle.setAttribute('aria-label','Organized comments panel width');
    handle.setAttribute('aria-controls',this.tray.id);
    handle.title = 'Drag to resize · Left/Right arrows to adjust · Double-click to reset';
    this.stage.append(handle);
    this.sizeTray();
    let drag = null;
    const storeWidth = () => {
      this.trayPreference = Number(handle.getAttribute('aria-valuenow'));
      localStorage.setItem(this.widthKey, String(this.trayPreference));
    };
    handle.onpointerdown = e => {
      if(e.button!==0 || drag) return;
      drag = {id:e.pointerId, x:e.clientX, width:this.tray.offsetWidth};
      handle.setPointerCapture(e.pointerId);
      handle.focus({preventScroll:true});
      this.stage.classList.add('sizing-tray');
      e.preventDefault();
    };
    handle.onpointermove = e => {
      if(!drag || drag.id!==e.pointerId) return;
      this.sizeTray(drag.width + drag.x - e.clientX);
      this.refit();
    };
    const finish = e => {
      if(!drag || drag.id!==e.pointerId) return;
      drag = null;
      if(!handle.isConnected || this.divider!==handle) return;
      this.stage.classList.remove('sizing-tray');
      if(e.type==='pointercancel') this.sizeTray();
      else storeWidth();
      this.repaint();
    };
    handle.onpointerup = handle.onpointercancel = handle.onlostpointercapture = finish;
    handle.onkeydown = e => {
      const current = this.tray.offsetWidth;
      const widths = {ArrowLeft:current+32, ArrowRight:current-32, Home:0, End:this.stage.clientWidth};
      if(!Object.hasOwn(widths,e.key)) return;
      e.preventDefault();
      this.sizeTray(widths[e.key]);
      storeWidth();
      this.repaint();
    };
    handle.ondblclick = () => {
      this.trayPreference = null;
      localStorage.removeItem(this.widthKey);
      this.sizeTray();
      this.repaint();
    };
  }

  sync(rows) {
    const page = this.pageState;
    this.rows = new Map(rows.map(r => [r.id,r]));
    const visible = [...page.windows.keys()].filter(id => this.rows.has(id));
    this.stage.classList.toggle('organized', page.grid && visible.length > 0);
    for (const [id,node] of this.nodes) {
      if (!page.windows.has(id) || !this.rows.has(id)) {
        this.observer.unobserve(node);
        node.remove();
        this.nodes.delete(id);
      }
    }
    for (const id of visible) {
      if (!this.nodes.has(id)) this.build(id);
    }
    this.applyLayout();
    const bar = document.querySelector('.cell-controls');          // in the Comments & pins module, wherever that is docked
    if (!bar) return this.highlight();
    bar.querySelector('[data-arrange]').setAttribute('aria-pressed', String(page.grid));
    bar.querySelector('[data-free]').setAttribute('aria-pressed', String(!page.grid));
    bar.querySelector('.cell-count').textContent = visible.length + ' open';
    this.highlight();
  }

  build(id) {
    const model = this.pageState.windows.get(id);
    const node = this.makeCard(this.rows.get(id), model);
    const old = this.nodes.get(id);
    if (old) {
      this.observer.unobserve(old);
      old.replaceWith(node);
    } else this.tray.append(node);
    this.nodes.set(id,node);
    this.observer.observe(node);
    const activate = () => {
      if (this.pageState.active !== id) this.select(id);
    };
    node.addEventListener('pointerdown', activate);
    node.addEventListener('focusin', activate);
    const grip = node.querySelector('.cardbar');
    grip.onpointerdown = e => {
      if (e.button !== 0 || e.target.closest('button') || this.pageState.grid || (model.dock && !model.compact)) return;
      activate();
      const rect = node.getBoundingClientRect();
      const origin = this.stage.getBoundingClientRect();
      const dx = e.clientX - rect.left, dy = e.clientY - rect.top;
      grip.setPointerCapture(e.pointerId);
      grip.onpointermove = move => {
        this.place(node,model,move.clientX-origin.left-dx,move.clientY-origin.top-dy);
        this.schedule();
      };
      grip.onpointerup = grip.onpointercancel = () => {grip.onpointermove = null};
    };
    return node;
  }

  redrawCard(id) {
    if (!this.nodes.has(id)) return;
    this.build(id);
    this.applyLayout();
    this.highlight();
  }

  place(node, model, x, y) {
    const maxX = Math.max(0,this.stage.clientWidth-node.offsetWidth);
    const maxY = Math.max(0,this.stage.clientHeight-node.offsetHeight);
    model.position = {x:Math.min(maxX,Math.max(0,x)), y:Math.min(maxY,Math.max(0,y))};
    node.style.left = model.position.x+'px';
    node.style.top = model.position.y+'px';
    node.style.right = 'auto';
    node.style.setProperty('--cell-x',model.position.x+'px');
    node.style.setProperty('--cell-y',model.position.y+'px');
  }

  applyLayout() {
    const page = this.pageState;
    let i=0;
    for (const [id,node] of this.nodes) {
      const model = page.windows.get(id);
      node.classList.toggle('dock', model.dock && !model.compact && !page.grid);
      node.querySelector('[data-dock]').disabled = page.grid;
      if (page.grid || model.dock && !model.compact) {
        node.style.removeProperty('left');
        node.style.removeProperty('right');
        node.style.removeProperty('top');
      } else {
        const room = Math.max(0,this.stage.clientWidth-node.offsetWidth-12);
        const step = Math.floor(i/2);
        const x = model.position?.x ?? (i%2 ? 12+(step*23)%Math.max(room/2,1) : room-(step*23)%Math.max(room/2,1));
        const y = model.position?.y ?? 14+(step*42)%Math.max(54,this.stage.clientHeight-node.offsetHeight-22);
        this.place(node,model,x,y);
      }
      i++;
    }
    this.schedule();
  }

  highlight(reveal=false) {
    for (const [id,node] of this.nodes) {
      const active = id === this.pageState.active;
      node.classList.toggle('active-cell',active);
      node.style.zIndex = String(8+this.pageState.windows.get(id).z);
      if (active && reveal && this.pageState.grid) {
        const r = node.getBoundingClientRect(), tray = this.tray.getBoundingClientRect();
        if (r.top < tray.top || r.bottom > tray.bottom) this.tray.scrollTop += r.top-tray.top-8;
      }
    }
    this.schedule();
  }

  layout(grid) {
    const page=this.pageState;
    if (!grid) for(const model of page.windows.values()) model.dock=false;
    if (page.grid===grid) {this.applyLayout();return}
    if (page.grid) page.gridScroll=this.tray.scrollTop;
    page.grid=grid;
    this.sync([...this.rows.values()]);
    this.tray.scrollTop=grid?page.gridScroll:0;
    this.repaint();
  }

  schedule() {
    if (!this.stage || this.frame) return;
    this.frame=requestAnimationFrame(()=>{
      this.frame=0;
      if (this.stage?.isConnected) this.drawCords();
    });
  }

  drawCords() {
    const origin=this.stage.getBoundingClientRect(), paper=this.stage.querySelector('#paper').getBoundingClientRect();
    const tray=this.tray.getBoundingClientRect(), active=this.pageState.active;
    const ns=this.svg.namespaceURI, frag=document.createDocumentFragment();
    const nodes=[...this.nodes].sort(([a],[b])=>Number(a===active)-Number(b===active));
    for (const [id,node] of nodes) {
      const r=this.rows.get(id), box=node.getBoundingClientRect();
      if (r.x==null || r.y==null || !paper.width || !box.width) continue;
      if (this.pageState.grid && (box.bottom<=tray.top || box.top>=tray.bottom)) continue;
      const pinX=paper.left-origin.left+r.x*paper.width, pinY=paper.top-origin.top+r.y*paper.height;
      const left=box.left-origin.left,right=box.right-origin.left;
      const side=pinX<(left+right)/2 ? -1:1;
      const endX=side<0?left:right;
      const endY=Math.max(this.pageState.grid?tray.top-origin.top+2:0,Math.min(this.pageState.grid?tray.bottom-origin.top-2:origin.height,box.top-origin.top+Math.min(23,box.height/2)));
      const bend=Math.max(28,Math.min(125,Math.abs(endX-pinX)*.48));
      const group=document.createElementNS(ns,'g');
      group.dataset.for=id;
      group.setAttribute('class',r.status+(id===active?' current':''));
      const curve='M '+pinX+' '+pinY+' C '+(pinX-side*bend)+' '+pinY+', '+(endX+side*bend)+' '+endY+', '+endX+' '+endY;
      for (const cls of ['cord-under','cord-line']) {
        const path=document.createElementNS(ns,'path');path.setAttribute('class',cls);path.setAttribute('d',curve);group.append(path);
      }
      const tip=document.createElementNS(ns,'circle');tip.setAttribute('cx',pinX);tip.setAttribute('cy',pinY);tip.setAttribute('r',id===active?'3.7':'2.7');group.append(tip);
      frag.append(group);
    }
    this.svg.replaceChildren(frag);
  }
}


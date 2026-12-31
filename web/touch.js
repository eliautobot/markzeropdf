/* Touch on the sheet: one finger moves it, two fingers pinch it bigger or smaller and move it, and a long press does
   what a right-click does. A mouse, a touchpad and a pen keep working as before: only pointers of type "touch" are
   handled here, and only on the sheet's scrolling area.

   sheetTouch(area, host)
     area   the element that scrolls the sheet (#scroll)
     host   {zoom() -> the zoom now, setZoom(next, [x, y]) -> zoom keeping that screen point still,
             drawing() -> whether a markup tool takes one finger (then one finger draws, two fingers still pinch),
             takes(event) -> whether what the finger landed on moves with it (a handle, a selected markup),
             cancelDrawing() -> drop a stroke the first finger began when a second finger arrives}
   pinchZoom(start, a0, b0, a1, b1) is the arithmetic of a pinch, exported for the tests. */
export const LONG_PRESS_MS = 550, SLOP = 8;
// No-hover WebViews may have a touch screen but report no primary pointer.
// Use input capabilities, not device names; keep the CSS conditions in sync.
export const TOUCH_QUERY = '(pointer:coarse), (hover:none)';
const compactHeight = '(max-height:500px) and (pointer:coarse), (max-height:500px) and (hover:none)';
export const PHONE_QUERY = '(max-width:760px) and (pointer:coarse), (max-width:760px) and (hover:none), ' + compactHeight;
export const COMPACT_QUERY = '(max-width:760px), ' + compactHeight;

const distance = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
const middle = (a, b) => [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];

/** The zoom after two fingers moved from a0, b0 to a1, b1, starting at zoom start; and the point to keep still. */
export function pinchZoom(start, a0, b0, a1, b1) {
  const before = Math.max(distance(a0, b0), 1);
  return {zoom: start * distance(a1, b1) / before, at: middle(a1, b1), moved: [middle(a1, b1)[0] - middle(a0, b0)[0], middle(a1, b1)[1] - middle(a0, b0)[1]]};
}

export function sheetTouch(area, host) {
  const fingers = new Map();             // pointerId -> [x, y] while the finger is on the sheet
  let pan = null, pinch = null, press = null, fling = 0;
  area.classList.add('touch-sheet');      // touch-action:none here (touch.css): every finger is ours to interpret

  const point = e => [e.clientX, e.clientY];
  const stopFling = () => { cancelAnimationFrame(fling); fling = 0; };

  function startPinch() {
    const [a, b] = [...fingers.values()];
    pinch = {a, b, zoom: host.zoom(), left: area.scrollLeft, top: area.scrollTop};
    pan = null;
    clearTimeout(press?.timer); press = null;
  }

  area.addEventListener('pointerdown', e => {
    if (e.pointerType !== 'touch') return;
    stopFling();
    fingers.set(e.pointerId, point(e));
    if (fingers.size === 2) {
      // A second finger: a pinch, whatever the first one began. A stroke it started is dropped.
      if (host.drawing()) host.cancelDrawing();
      e.preventDefault(); e.stopPropagation();
      startPinch();
      return;
    }
    if (fingers.size > 2) { e.preventDefault(); e.stopPropagation(); return; }
    if (host.drawing()) return;                      // a markup tool takes the finger
    // A handle or a selected markup moves with the finger; a control is pressed; anything else moves the sheet.
    const onControl = host.takes?.(e) || e.target.closest?.('button,textarea,input,select,a,.pin,.markup-editor,.textLayer,.studio-fields,.redaction-preview,.signature-placing');
    if (!onControl) pan = {id: e.pointerId, x: e.clientX, y: e.clientY, left: area.scrollLeft, top: area.scrollTop, moved: false, track: [[e.timeStamp, e.clientX, e.clientY]]};
    // A finger that stays still for a moment is a long press: what a right-click does there, unless the browser said so already.
    const target = e.target, at = point(e);
    press = {id: e.pointerId, at, fired: false, timer: setTimeout(() => {
      if (!press || press.id !== e.pointerId || pan?.moved) return;
      press.fired = true;
      const menu = new MouseEvent('contextmenu', {bubbles: true, cancelable: true, clientX: at[0], clientY: at[1], button: 2, buttons: 0});
      menu.markzeroLongPress = true;
      target.dispatchEvent(menu);
    }, LONG_PRESS_MS)};
  }, true);

  area.addEventListener('pointermove', e => {
    if (e.pointerType !== 'touch' || !fingers.has(e.pointerId)) return;
    fingers.set(e.pointerId, point(e));
    if (press && press.id === e.pointerId && distance(press.at, point(e)) > SLOP) { clearTimeout(press.timer); if (!press.fired) press = null; }
    if (pinch && fingers.size >= 2) {
      e.preventDefault(); e.stopPropagation();
      const [a, b] = [...fingers.values()];
      const next = pinchZoom(pinch.zoom, pinch.a, pinch.b, a, b);
      host.setZoom(next.zoom, next.at);
      // Two fingers that move together move the sheet too.
      const was = pinch.mid || middle(pinch.a, pinch.b), now = middle(a, b);
      area.scrollLeft -= now[0] - was[0]; area.scrollTop -= now[1] - was[1];
      pinch.mid = now;
      return;
    }
    if (!pan || pan.id !== e.pointerId) return;
    const dx = e.clientX - pan.x, dy = e.clientY - pan.y;
    if (!pan.moved) {
      if (Math.hypot(dx, dy) < SLOP) return;
      pan.moved = true; area.classList.add('panning');
      try { area.setPointerCapture(e.pointerId); } catch { /* the pointer has gone */ }
    }
    e.preventDefault();
    area.scrollLeft = pan.left - dx; area.scrollTop = pan.top - dy;
    pan.track.push([e.timeStamp, e.clientX, e.clientY]);
    if (pan.track.length > 6) pan.track.shift();
  }, true);

  function lift(e) {
    if (e.pointerType !== 'touch' || !fingers.has(e.pointerId)) return;
    fingers.delete(e.pointerId);
    if (press && press.id === e.pointerId) {
      clearTimeout(press.timer);
      // The long press opened a menu: the finger leaving is not also a tap.
      if (press.fired) { const swallow = c => { c.stopPropagation(); c.preventDefault(); }; area.addEventListener('click', swallow, {capture: true, once: true}); setTimeout(() => area.removeEventListener('click', swallow, true), 400); }
      press = null;
    }
    if (pinch) {
      e.stopPropagation();
      if (fingers.size < 2) pinch = null;
      return;
    }
    if (!pan || pan.id !== e.pointerId) return;
    const was = pan; pan = null;
    if (!was.moved) return;
    area.classList.remove('panning');
    if (area.hasPointerCapture?.(e.pointerId)) area.releasePointerCapture(e.pointerId);
    // Let the sheet glide on a little after a quick swipe, slowing down.
    const [t0, x0, y0] = was.track[0], [t1, x1, y1] = was.track[was.track.length - 1], dt = Math.max(t1 - t0, 1);
    let vx = (x1 - x0) / dt * 16, vy = (y1 - y0) / dt * 16;
    if (e.type === 'pointercancel' || Math.hypot(vx, vy) < 2 || e.timeStamp - t1 > 80) return;
    const glide = () => {
      area.scrollLeft -= vx; area.scrollTop -= vy; vx *= .93; vy *= .93;
      fling = Math.hypot(vx, vy) > .5 ? requestAnimationFrame(glide) : 0;
    };
    fling = requestAnimationFrame(glide);
  }
  area.addEventListener('pointerup', lift, true);
  area.addEventListener('pointercancel', lift, true);
  // The browser's own long-press menu, when it sends one, counts as that long press: never two menus for one press.
  area.addEventListener('contextmenu', e => {
    if (e.markzeroLongPress || !press) return;
    if (press.fired) { e.preventDefault(); e.stopPropagation(); return; }
    clearTimeout(press.timer); press.fired = true;
  }, true);
  return {fingers: () => fingers.size, pinching: () => !!pinch};
}

/* The phone layout (up to 760 px wide): the sheet takes the screen. What sits around it on a larger screen opens on
   demand instead: the tool modules in a sheet that slides up from the bottom (Tools), the review's project, filters,
   comments and pages in a drawer from the left (Comments), and the header's buttons in a menu (☰). A tap on a markup
   tool closes the Tools sheet, so the finger can draw at once; the tool in hand stays named on the Tools button.
   Larger screens are not touched. */
export function phoneChrome({markupTool} = {}) {
  const phone = matchMedia(PHONE_QUERY);
  const header = document.querySelector('header'), topright = header?.querySelector('.topright'), body = document.body;
  if (!header || !topright || document.querySelector('.phone-bar')) return;
  const menu = document.createElement('button');
  menu.type = 'button'; menu.className = 'phone-only header-menu'; menu.setAttribute('aria-label', 'Menu'); menu.setAttribute('aria-expanded', 'false');
  menu.setAttribute('aria-controls', 'header-actions'); menu.innerHTML = '<span aria-hidden="true">☰</span>';
  // On a phone the header keeps the Assistant and ☰; the other buttons move into the menu, and back on a larger screen.
  const panel = document.createElement('div');
  panel.id = 'header-actions'; panel.className = 'header-actions phone-only'; panel.setAttribute('role', 'group'); panel.setAttribute('aria-label','Workspace actions');
  header.append(panel);
  const own = [...topright.children];
  function place() {
    if (phone.matches || body.classList.contains('studio')) {
      for (const el of own) if (el.id !== 'assistant-toggle') panel.append(el);
      topright.append(menu);
    } else {
      topright.append(...own);
      menu.remove();
    }
  }
  const bar = document.createElement('div');
  bar.className = 'phone-bar phone-only'; bar.setAttribute('role', 'toolbar'); bar.setAttribute('aria-label', 'Sheet');
  bar.innerHTML = '<button type="button" data-drawer="menu-open" aria-expanded="false">Comments</button>' +
    '<button type="button" data-drawer="tools-open" aria-expanded="false"><span>Tools</span><small data-tool-name></small></button>';
  document.getElementById('workspace')?.after(bar);
  const scrim = document.createElement('div');
  scrim.className = 'phone-scrim phone-only';
  bar.after(scrim);

  const DRAWERS = ['menu-open', 'tools-open', 'header-open'];
  function set(name, on) {
    if (name==='tools-open' && !document.querySelector('#workspace.sheet-mode .dock-top:not(.vacant)')) return;
    for (const other of DRAWERS) body.classList.toggle(other, other === name && on);
    for (const b of bar.querySelectorAll('[data-drawer]')) b.setAttribute('aria-expanded', String(body.classList.contains(b.dataset.drawer)));
    menu.setAttribute('aria-expanded', String(body.classList.contains('header-open')));
    document.querySelector('.mobile-menu')?.setAttribute('aria-expanded', String(body.classList.contains('menu-open')));
  }
  bar.addEventListener('click', e => { const b = e.target.closest('[data-drawer]'); if (b) set(b.dataset.drawer, !body.classList.contains(b.dataset.drawer)); });
  function commands(){
    return [...panel.querySelectorAll('button:not(:disabled), a[href]')].filter(b=>b.getClientRects().length);
  }
  menu.addEventListener('click', e=>{
    const open=!body.classList.contains('header-open');
    set('header-open',open);
    if(open){
      panel.scrollTop=0;
      if(!e.detail)commands()[0]?.focus({preventScroll:true});
    }
  });
  panel.addEventListener('keydown',e=>{
    if(!['ArrowDown','ArrowUp','Home','End'].includes(e.key)||e.altKey||e.metaKey||e.ctrlKey)return;
    const nodes=commands(),n=nodes.length;
    if(!n)return;
    const current=nodes.indexOf(e.target.closest('button, a[href]'));
    const next=e.key==='Home'?0:e.key==='End'?n-1:(n+current+(e.key==='ArrowUp'?-1:1))%n;
    e.preventDefault();e.stopPropagation();
    nodes[next].focus();nodes[next].scrollIntoView({block:'nearest',inline:'nearest'});
  });
  header.addEventListener('focusout',e=>{
    if(!body.classList.contains('header-open')||!e.relatedTarget)return;
    if(e.relatedTarget!==menu&&!panel.contains(e.relatedTarget))set('',false);
  });
  document.addEventListener('pointerdown',e=>{if(body.classList.contains('header-open')&&!menu.contains(e.target)&&!panel.contains(e.target))set('',false)});
  document.addEventListener('keydown',e=>{
    if(e.key==='Escape' && DRAWERS.some(cls=>body.classList.contains(cls))){const was=body.classList.contains('header-open');set('',false);if(was)menu.focus();}
  });
  const workspace=document.getElementById('workspace');
  const updateTools=()=>{
    const available=workspace.classList.contains('sheet-mode')&&workspace.classList.contains('has-top');
    bar.querySelector('[data-drawer="tools-open"]').hidden=!available;
    if(!available&&body.classList.contains('tools-open'))set('',false);
  };
  new MutationObserver(updateTools).observe(workspace,{attributes:true,attributeFilter:['class']});
  updateTools();
  scrim.addEventListener('click', () => set('', false));
  // A choice in the header menu, a markup tool in the Tools sheet: the drawer has done its job.
  panel.addEventListener('click', e => {
    if (e.target.closest('button, a[href]')) set('', false);
    if (e.target.closest('[data-update-hide]')) menu.focus({preventScroll:true});
  });
  document.querySelector('.dock-top')?.addEventListener('click', e => {
    if (phone.matches && e.target.closest('[data-tool]:not([data-tool=stamp]):not([data-tool=image]), [data-act=box]')) setTimeout(() => set('', false), 60);
  });
  // The Back button of the Android app closes these first (web/android.js).
  document.addEventListener('markzero-drawer-closed', () => set('', false));
  phone.addEventListener('change', () => { set('', false); place(); });
  place();
  const name = bar.querySelector('[data-tool-name]');
  const showTool = () => { const t = markupTool?.() || ''; name.textContent = t ? t : ''; };
  document.addEventListener('markzero-tool',showTool);
  // The sheet fills what is left of the screen under the header and the tools above it.
  const fit = () => {
    const stage = document.getElementById('stage');
    if (!phone.matches || !stage) return;
    const top = Math.max(0, Math.round(stage.getBoundingClientRect().top + scrollY));
    document.documentElement.style.setProperty('--sheet-top', top + 'px');
  };
  new ResizeObserver(fit).observe(document.body);
  addEventListener('resize', fit);
  new MutationObserver(fit).observe(document.getElementById('body') || document.body, {childList: true});
  return {close: () => set('', false), open: name => set(name, true)};
}

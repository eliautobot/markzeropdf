/* The right-click menu of the markup tools. One is open at a time. It closes when an entry is chosen or the
   reviewer turns to something else. */
let shut = null;

export const menuOpen = () => !!shut;
export function closeMenu() { shut?.(); }

export function showMenu(x, y, entries, after, name = 'Markup actions') {
  /* Open a menu at a point of the window. entries are {label, keys, run, disabled}; a null entry draws a divider.
     after runs once the menu has closed, however it closed. name says what the menu is for. */
  closeMenu();
  const menu = document.createElement('div');
  menu.className = 'markup-menu';
  menu.setAttribute('role', 'menu');
  menu.setAttribute('aria-label', name);
  for (const entry of entries) {
    if (!entry) { if (menu.lastChild && menu.lastChild.tagName !== 'HR') menu.append(document.createElement('hr')); continue; }
    const item = document.createElement('button');
    item.type = 'button'; item.setAttribute('role', 'menuitem'); item.disabled = !!entry.disabled;
    const words = document.createElement('span'); words.textContent = entry.label; item.append(words);
    if (entry.keys) { const keys = document.createElement('kbd'); keys.textContent = entry.keys; item.append(keys); }
    item.addEventListener('click', () => { close(); entry.run(); });
    menu.append(item);
  }
  if (menu.lastChild?.tagName === 'HR') menu.lastChild.remove();
  document.body.append(menu);
  const size = menu.getBoundingClientRect();
  menu.style.left = Math.max(4, Math.min(x, innerWidth - size.width - 4)) + 'px';
  menu.style.top = Math.max(4, Math.min(y, innerHeight - size.height - 4)) + 'px';

  const choices = () => [...menu.querySelectorAll('button:not(:disabled)')];
  const outside = e => { if (!menu.contains(e.target)) close(); };
  const keys = e => {
    const list = choices(), at = list.indexOf(document.activeElement);
    e.stopPropagation();
    if (e.key === 'Escape' || e.key === 'Tab') { e.preventDefault(); close(); }
    else if (e.key === 'ArrowDown') { e.preventDefault(); list[(at + 1) % list.length]?.focus(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); list[(at - 1 + list.length) % list.length]?.focus(); }
    else if (e.key === 'Home') { e.preventDefault(); list[0]?.focus(); }
    else if (e.key === 'End') { e.preventDefault(); list.at(-1)?.focus(); }
  };
  function close() {
    if (shut !== close) return;
    shut = null;
    document.removeEventListener('pointerdown', outside, true);
    document.removeEventListener('scroll', close, true);
    document.removeEventListener('wheel', close, true);
    window.removeEventListener('blur', close);
    window.removeEventListener('resize', close);
    menu.remove();
    after?.();
  }
  shut = close;
  menu.addEventListener('keydown', keys);
  menu.addEventListener('contextmenu', e => e.preventDefault());
  document.addEventListener('pointerdown', outside, true);
  document.addEventListener('scroll', close, true);
  document.addEventListener('wheel', close, {capture: true, passive: true});
  window.addEventListener('blur', close);
  window.addEventListener('resize', close);
  choices()[0]?.focus({preventScroll: true});
}

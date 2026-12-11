// Keep a streaming conversation pinned until the reader moves back into its history.
export function conversationScroll(log, content, jump) {
  let following = true;
  let lastTop = 0;
  let lastEnd = 0;

  function sync() {
    if (!log.clientHeight) return; // The chat may be closed or showing Advanced settings.
    const end = Math.max(0, log.scrollHeight - log.clientHeight);
    const top = Math.max(0, Math.min(log.scrollTop, end));
    const atEnd = end - top <= 1; // scrollTop can be fractional at non-default zoom.

    if (!end || (atEnd && top > lastTop)) following = true;
    else if (!atEnd && top < lastTop && end === lastEnd) following = false;

    if (following && top !== end) log.scrollTop = end;
    jump.hidden = following;
    lastTop = Math.max(0, Math.min(log.scrollTop, end));
    lastEnd = end;
  }

  function pause(target) {
    if (!following || log.scrollTop <= 0) return;
    // The tool history has its own scrollable list. Let it consume its own gesture.
    if (target.closest?.('.turn-tools ol')?.scrollTop > 0) return;
    following = false;
    jump.hidden = false;
  }

  // Input can arrive in the frame when a longer response changes the scroll extent.
  log.addEventListener('wheel', event => {
    if (event.deltaY < 0 && !event.ctrlKey) pause(event.target);
  }, {passive: true});
  let touchY;
  log.addEventListener('touchstart', event => {
    touchY = event.touches.length === 1 ? event.touches[0].clientY : undefined;
  }, {passive: true});
  log.addEventListener('touchmove', event => {
    if (event.touches.length !== 1) { touchY = undefined; return; }
    const y = event.touches[0].clientY;
    if (y > touchY) pause(event.target);
    touchY = y;
  }, {passive: true});
  log.addEventListener('keydown', event => {
    if (event.target === log && (['ArrowUp', 'PageUp', 'Home'].includes(event.key) || (event.shiftKey && event.key === ' '))) pause(log);
  });
  log.addEventListener('scroll', sync, {passive: true});
  const resize = new ResizeObserver(sync);
  resize.observe(log);
  resize.observe(content);

  function latest() {
    following = true;
    lastTop = 0;
    jump.hidden = true;
    sync();
  }
  jump.addEventListener('mousedown', event => {
    if (event.button === 0) event.preventDefault(); // Keep a focused composer ready for typing.
  });
  jump.addEventListener('click', event => {
    if (!event.detail || document.activeElement === jump) log.focus({preventScroll: true});
    latest();
  });
  return {latest};
}

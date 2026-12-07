// The overview bar: the whole part at a glance, with the strip's window as a gold box.
// Click to go there, drag the box to scroll, wheel to zoom.

import { $ } from './dom.js';
import { seek, v } from './player.js';
import { LAYOUT, s, hasClip, isZoomed, on, savedClips, setView, span } from './state.js';

const ov = $('ov');

function marks() {
  const box = $('ovMarks'), dur = s.dur;
  box.innerHTML = '';
  if (!dur) return;
  for (const e of s.events) {
    const k = s.game.kinds.get(e.kind);
    if (!k.overview || e.t > dur) continue;
    const m = document.createElement('div');
    m.className = 'ovm'; m.dataset.kind = e.kind; m.style.cssText = `--c:${k.color};left:${e.t / dur * 100}%`;
    box.appendChild(m);
  }
  for (const c of savedClips()) {
    const m = document.createElement('div');
    m.className = 'ovdone'; m.style.left = Math.max(0, c.a) / dur * 100 + '%'; m.style.width = (Math.min(dur, c.b) - Math.max(0, c.a)) / dur * 100 + '%';
    box.appendChild(m);
  }
}

function draw() {
  const d = s.dur || 1, sel = s.sel, has = hasClip(), lone = sel.a != null && sel.b == null;
  ov.classList.toggle('full', !isZoomed());
  Object.assign($('ovWin').style, { left: s.view.a / d * 100 + '%', width: span() / d * 100 + '%' });
  $('ovHead').style.left = Math.min(100, (v.currentTime || 0) / d * 100) + '%';
  $('ovSel').hidden = !has;
  if (has) Object.assign($('ovSel').style, { left: sel.a / d * 100 + '%', width: Math.max(.2, (Math.min(sel.b, d) - sel.a) / d * 100) + '%' });
  $('ovStart').hidden = !lone;
  if (lone) $('ovStart').style.left = sel.a / d * 100 + '%';
}

on(LAYOUT + ' timeline clips', marks);
on('*', draw);

const timeAt = clientX => { const r = ov.getBoundingClientRect(); return Math.min(1, Math.max(0, (clientX - r.left) / r.width)) * s.dur; };
let drag = null;  // { grab: seconds between the pointer and the start of the window, x, moved }
ov.addEventListener('pointerdown', e => {
  if (!s.dur || e.button !== 0) return;
  ov.setPointerCapture(e.pointerId);
  const t = timeAt(e.clientX);
  if (isZoomed() && e.target !== $('ovWin')) setView(t - span() / 2, t + span() / 2);
  drag = { grab: t - s.view.a, x: e.clientX, moved: false };
});
ov.addEventListener('pointermove', e => {
  if (!drag) return;
  if (Math.abs(e.clientX - drag.x) > 3) drag.moved = true;
  if (drag.moved && isZoomed()) { const a = timeAt(e.clientX) - drag.grab; setView(a, a + span()); }
});
ov.addEventListener('pointerup', e => { if (drag && !drag.moved) seek(timeAt(e.clientX)); drag = null; });
ov.addEventListener('pointercancel', () => drag = null);
ov.addEventListener('wheel', e => {
  if (!s.dur) return;
  e.preventDefault();
  const t = timeAt(e.clientX), w = Math.min(s.dur, Math.max(5, span() * Math.exp(e.deltaY * (e.deltaMode ? 40 : 1) * 0.004)));
  setView(t - w / 2, t + w / 2);
}, { passive: false });

// The game's lanes under the strip, drawn by type from what its tables declare, then the moments row.
// A lane with nothing in it is not drawn.

import { gotoMoment, zoomToSpan } from './actions.js';
import { $ } from './dom.js';
import { evText, eventNear } from './events.js';
import { esc, num } from './format.js';
import { seek } from './player.js';
import { LAYOUT, s, on, span, toPct } from './state.js';
import { hidePeek, peekAt, timeAt, wheelZoom, width } from './strip.js';

const box = $('tl');

// key: the lane's index in s.tl.lanes, or 'moments'
function lane(key, label, cls = '') {
  const row = document.createElement('div'), l = document.createElement('div');
  row.className = 'lanerow'; row.innerHTML = `<span class="lanelabel">${esc(label)}</span>`;
  l.className = 'lane ' + cls; l.dataset.lane = key;
  row.appendChild(l); box.appendChild(row);
  return l;
}

// in the order the game gave them; a kind drawn over the others sits above them
function spans(l, decl, list) {
  for (const x of list) {
    if (x.b < s.view.a || x.a > s.view.b) continue;
    const k = decl.kinds[x.kind], a = Math.max(0, toPct(x.a)), b = Math.min(100, toPct(x.b)), d = document.createElement('div');
    d.className = k.over ? 'sp over' : 'sp';
    d.style.background = k.fill;
    if (k.ink) d.style.color = k.ink;
    d.style.left = a + '%'; d.style.width = Math.max(.15, b - a) + '%';
    if ((b - a) / 100 * width() > 36) d.textContent = x.label;
    l.appendChild(d);
  }
}

// up above the line, down below it, the loudest second per pixel, scaled by the lane's norm (load.js)
function heat(l, decl, data) {
  const c = document.createElement('canvas'), W = width(), H = 30, mid = 17;
  const dpr = window.devicePixelRatio || 1;
  c.width = W * dpr; c.height = H * dpr; l.prepend(c);
  const g = c.getContext('2d'); g.scale(dpr, dpr);
  g.fillStyle = '#2a2c31'; g.fillRect(0, mid, W, 1);
  const up = data.up, down = data.down, norm = data.norm, spp = span() / W, a = s.view.a;
  for (let x = 0; x < W; x++) {
    const i0 = Math.max(0, Math.floor(a + x * spp)), i1 = Math.min(up.length, Math.max(i0 + 1, Math.ceil(a + (x + 1) * spp)));
    let o = 0, n = 0;
    for (let i = i0; i < i1; i++) { if (up[i] > o) o = up[i]; if (down[i] > n) n = down[i]; }
    if (o) { const h = Math.max(1, Math.sqrt(Math.min(1, o / norm.up)) * (mid - 1)); g.fillStyle = decl.up.color; g.fillRect(x, mid - h, 1, h); }
    if (n) { const h = Math.max(1, Math.sqrt(Math.min(1, n / norm.down)) * (H - mid - 2)); g.fillStyle = decl.down.color; g.fillRect(x, mid + 1, 1, h); }
  }
}

function draw() {
  const tl = s.tl, g = s.game;
  box.innerHTML = '';
  if (!tl || !s.dur) return;
  tl.lanes.forEach((data, i) => {
    const decl = g.lanes.get(data.id);
    if (decl.type === 'spans' && data.spans.length) spans(lane(i, decl.label), decl, data.spans);
    if (decl.type === 'heat' && data.busy) heat(lane(i, decl.label, 'heat'), decl, data);
  });
  if (!s.events.some(e => g.kinds.get(e.kind).mark)) return;  // drawn when the part has a mark, in view or not
  const m = lane('moments', 'Moments');
  const here = s.events.filter(e => g.kinds.get(e.kind).mark && e.t >= s.view.a && e.t <= s.view.b)
    .sort((a, b) => g.rank.get(a.kind) - g.rank.get(b.kind));
  for (const e of here) {
    const k = g.kinds.get(e.kind), d = document.createElement('div');
    d.className = e.multi ? 'mo multi' : 'mo'; d.dataset.shape = k.mark.shape; d.dataset.kind = e.kind;
    d.style.cssText = `--c:${k.color};--w:${k.mark.w}px;--h:${k.mark.h}px;left:${toPct(e.t)}%`;
    m.appendChild(d);
  }
}
on(LAYOUT + ' timeline clips', draw);

const markNear = t => eventNear(s.events, t, width() / span(), true);

// the first span at t that is drawn over the others (over) or one of the others (!over)
const spanAt = (decl, list, t, over) => list.find(x => !!decl.kinds[x.kind].over === over && x.a <= t && t <= x.b);

// what the lane says at time t, for the hover preview
function tip(key, t) {
  if (key === 'moments') { const e = markNear(t); return e ? evText(e) : ''; }
  const data = s.tl.lanes[key], decl = s.game.lanes.get(data.id);
  if (decl.type === 'heat') {
    const i = Math.floor(t), avg = a => a.slice(Math.max(0, i - 2), i + 3).reduce((x, y) => x + y, 0) / 5;
    return `${decl.up.says} ${num(avg(data.up))}/s · ${decl.down.says} ${num(avg(data.down))}/s`;
  }
  const x = spanAt(decl, data.spans, t, true) || spanAt(decl, data.spans, t, false);
  return x ? x.tip : decl.gap;
}

box.addEventListener('pointermove', e => {
  const l = e.target.closest('.lane');
  if (l && s.tl && s.dur) peekAt(e.clientX, tip(l.dataset.lane, timeAt(e.clientX)));
});
box.addEventListener('pointerleave', hidePeek);
// a click on a span zooms to it, through one drawn over it; on a mark it plays that moment; elsewhere it seeks
box.addEventListener('click', e => {
  const l = e.target.closest('.lane');
  if (!l || !s.tl || !s.dur) return;
  const t = timeAt(e.clientX), key = l.dataset.lane;
  if (key === 'moments') { const ev = markNear(t); return ev ? gotoMoment(ev) : seek(t); }
  const data = s.tl.lanes[key], decl = s.game.lanes.get(data.id);
  const x = decl.type === 'spans' && spanAt(decl, data.spans, t, false);
  if (x) zoomToSpan(x); else seek(t);
});
box.addEventListener('wheel', wheelZoom, { passive: false });

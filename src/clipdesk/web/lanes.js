// The game's lanes under the strip: where you are, bosses, group, action and moments.

import { gotoMoment, zoomToSpan } from './actions.js';
import { $ } from './dom.js';
import { MOMENT_ORDER, evText, eventNear } from './events.js';
import { fmtLen, fmtShort, num } from './format.js';
import { seek } from './player.js';
import { LAYOUT, s, on, span, toPct } from './state.js';
import { hidePeek, peekAt, timeAt, wheelZoom, width } from './strip.js';

const box = $('tl');
const KIND = { world: 'open world', bg: 'battleground', arena: 'arena', instance: 'dungeon' };

function lane(key, label, cls = '') {
  const row = document.createElement('div'), l = document.createElement('div');
  row.className = 'lanerow'; row.innerHTML = `<span class="lanelabel">${label}</span>`;
  l.className = 'lane ' + cls; l.dataset.lane = key;
  row.appendChild(l); box.appendChild(row);
  return l;
}

function spans(l, list, cls, text) {
  for (const x of list) {
    if (x.b < s.view.a || x.a > s.view.b) continue;
    const a = Math.max(0, toPct(x.a)), b = Math.min(100, toPct(x.b)), d = document.createElement('div');
    d.className = 'sp ' + cls(x);
    d.style.left = a + '%'; d.style.width = Math.max(.15, b - a) + '%';
    if ((b - a) / 100 * width() > 36) d.textContent = text(x);
    l.appendChild(d);
  }
}

// your damage + healing above the line (gold), damage taken below (red), the loudest second per pixel
function action(l) {
  const c = document.createElement('canvas'), W = width(), H = 30, mid = 17;
  const dpr = window.devicePixelRatio || 1;
  c.width = W * dpr; c.height = H * dpr; l.prepend(c);
  const g = c.getContext('2d'); g.scale(dpr, dpr);
  g.fillStyle = '#2a2c31'; g.fillRect(0, mid, W, 1);
  const out = s.tl.heat.out, inc = s.tl.heat.in, norm = s.tl.norm, spp = span() / W, a = s.view.a;
  for (let x = 0; x < W; x++) {
    const i0 = Math.max(0, Math.floor(a + x * spp)), i1 = Math.min(out.length, Math.max(i0 + 1, Math.ceil(a + (x + 1) * spp)));
    let o = 0, n = 0;
    for (let i = i0; i < i1; i++) { if (out[i] > o) o = out[i]; if (inc[i] > n) n = inc[i]; }
    if (o) { const h = Math.max(1, Math.sqrt(Math.min(1, o / norm.out)) * (mid - 1)); g.fillStyle = '#e8b04a'; g.fillRect(x, mid - h, 1, h); }
    if (n) { const h = Math.max(1, Math.sqrt(Math.min(1, n / norm.in)) * (H - mid - 2)); g.fillStyle = '#e5484d'; g.fillRect(x, mid + 1, 1, h); }
  }
}

function draw() {
  const tl = s.tl;
  box.innerHTML = '';
  if (!tl || !s.dur) return;
  if (tl.location.length || tl.loading.length) {
    const l = lane('loc', 'Where');
    spans(l, tl.location, x => x.kind, x => x.name);
    spans(l, tl.loading, () => 'loading', () => '');
  }
  if (tl.fights.length) spans(lane('fights', 'Bosses'), tl.fights, x => 'boss' + (x.ok ? '' : ' wipe'), x => x.name);
  if (tl.group.length) spans(lane('group', 'Group'), tl.group, x => 'group' + (x.raid > 5 ? ' raid' : ''), x => x.label);
  action(lane('heat', 'Action', 'heat'));
  const m = lane('mom', 'Moments');
  const here = s.events.filter(e => MOMENT_ORDER.includes(e.kind) && e.t >= s.view.a && e.t <= s.view.b)
    .sort((a, b) => MOMENT_ORDER.indexOf(a.kind) - MOMENT_ORDER.indexOf(b.kind));
  for (const e of here) {
    const d = document.createElement('div');
    d.className = 'mo ' + e.kind + (e.multi ? ' multi' : ''); d.style.left = toPct(e.t) + '%';
    m.appendChild(d);
  }
}
on(LAYOUT + ' timeline clips', draw);

const markNear = t => eventNear(s.events, t, width() / span(), true);

// what the lane says at time t, for the hover preview
function tip(key, t) {
  const tl = s.tl, at = list => list.find(x => x.a <= t && t <= x.b);
  if (key === 'loc') {
    if (at(tl.loading)) return 'Loading screen';
    const x = at(tl.location);
    return x ? `${x.name} · ${KIND[x.kind]} · ${fmtLen(x.b - x.a)}` : 'Not in the world (logged out, character select)';
  }
  if (key === 'fights') { const x = at(tl.fights); return x ? `${x.name} · ${x.ok ? 'killed' : x.ok === false ? 'wipe' : 'pulled'} in ${fmtShort(x.b - x.a)}` : ''; }
  if (key === 'group') { const x = at(tl.group); return x ? x.label : 'Solo'; }
  if (key === 'heat') {
    const i = Math.floor(t), avg = a => a.slice(Math.max(0, i - 2), i + 3).reduce((x, y) => x + y, 0) / 5;
    return `Out ${num(avg(tl.heat.out))}/s · taken ${num(avg(tl.heat.in))}/s`;
  }
  const e = markNear(t);
  return e ? evText(e) : '';
}

box.addEventListener('pointermove', e => {
  const l = e.target.closest('.lane');
  if (l && s.tl && s.dur) peekAt(e.clientX, tip(l.dataset.lane, timeAt(e.clientX)));
});
box.addEventListener('pointerleave', hidePeek);
// a click on a zone, boss or group span zooms to it; on a mark it plays that moment; elsewhere it seeks
box.addEventListener('click', e => {
  const l = e.target.closest('.lane');
  if (!l || !s.tl || !s.dur) return;
  const t = timeAt(e.clientX), key = l.dataset.lane;
  const list = { loc: s.tl.location, fights: s.tl.fights, group: s.tl.group }[key];
  const x = list && list.find(x => x.a <= t && t <= x.b);
  if (x) return zoomToSpan(x);
  const ev = key === 'mom' && markNear(t);
  if (ev) gotoMoment(ev); else seek(t);
});
box.addEventListener('wheel', wheelZoom, { passive: false });

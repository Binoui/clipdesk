// The sidebar's second view: the moments of the open part, the chips that pick which kinds are listed,
// and the row the playhead is on.

import { gotoMoment, zoomToSpan } from './actions.js';
import { $ } from './dom.js';
import { KINDS, evText, leadOf } from './events.js';
import { esc, fmtLen, plural } from './format.js';
import { v } from './player.js';
import { s, clockAt, emit, on, pieceAt, savedClips, thumbUrl } from './state.js';

const BLANK = 'data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==';
const NAMES = { kill: ['kill', 'kills'], tag: ['tag', 'tags'], boss: ['boss', 'bosses'], death: ['death', 'deaths'],
  big: ['big hit', 'big hits'], interrupt: ['interrupt', 'interrupts'] };

try { const k = JSON.parse(localStorage.getItem('clipdesk.kinds')); if (Array.isArray(k)) s.kinds = k; } catch (e) {}

function chips() {
  const box = $('chips');
  box.innerHTML = '';
  for (const [k, label] of KINDS) {
    const n = s.events.filter(e => e.kind === k).length, b = document.createElement('button');
    b.className = 'chip'; b.type = 'button'; b.dataset.key = 'chip:' + k; b.disabled = !n;
    b.setAttribute('aria-pressed', s.kinds.includes(k));
    b.innerHTML = `<i class="dot ${k}"></i>${label}<span class="n">${n}</span>`;
    b.onclick = () => {
      s.kinds = s.kinds.includes(k) ? s.kinds.filter(x => x !== k) : [...s.kinds, k];
      try { localStorage.setItem('clipdesk.kinds', JSON.stringify(s.kinds)); } catch (e) {}
      emit('kinds');
    };
    box.appendChild(b);
  }
}

// thumbnails load as their rows scroll into sight
const thumbs = new IntersectionObserver(es => {
  for (const x of es) if (x.isIntersecting) { x.target.src = x.target.dataset.src; thumbs.unobserve(x.target); }
}, { root: $('moments'), rootMargin: '300px' });

function nothingListed() {
  const other = KINDS.filter(([k]) => !s.kinds.includes(k)).map(([k]) => [k, s.events.filter(e => e.kind === k).length]).filter(x => x[1]);
  const picked = KINDS.filter(([k]) => s.kinds.includes(k)).map(([k]) => NAMES[k][1]);
  return `<div class="empty">${picked.length ? `No ${esc(picked.join(', ').replace(/, ([^,]*)$/, ' or $1'))} in this recording.` : 'No kind is picked.'} ` +
    (other.length ? `It has ${other.map(([k, n]) => plural(n, ...NAMES[k])).join(', ')}: turn them on above.`
      : 'Scrub the strip to look around, and tag plays in game with Alt+F12 next time.') + '</div>';
}

let drawn = '', current = -2;
function list() {
  const box = $('moments'), saved = savedClips();
  const isSaved = e => saved.some(b => b.a - 1 <= e.t && e.t <= b.b + 1);
  s.shown = s.events.filter(e => s.kinds.includes(e.kind) && e.t <= s.dur + 1);
  const sig = JSON.stringify([s.cur, !!s.tl, s.shown.map(e => [e.t, e.kind, isSaved(e)])]);
  if (sig === drawn) return;
  drawn = sig;
  thumbs.disconnect();
  box.innerHTML = '';
  current = -2;
  if (!s.tl) { box.innerHTML = '<div class="empty">Reading the combat log…</div>'; return; }
  if (!s.shown.length) { box.innerHTML = nothingListed(); return; }
  let last;
  s.shown.forEach((e, i) => {
    const zone = s.tl.location.find(z => z.a <= e.t && e.t <= z.b) || null;
    if (zone !== last) {  // a heading for each stretch in one zone
      last = zone;
      const g = document.createElement('button');
      g.className = 'mgroup'; g.type = 'button'; g.dataset.key = 'g:' + (zone ? zone.a : 'none') + ':' + i;
      g.innerHTML = zone ? `<span class="t">${esc(zone.name)}</span><span class="m">${clockAt(zone.a, false)} · ${fmtLen(zone.b - zone.a)}</span>`
        : '<span class="t">Between zones</span>';
      if (zone) { g.title = 'Zoom the strip to this stretch'; g.onclick = () => zoomToSpan(zone); } else g.disabled = true;
      box.appendChild(g);
    }
    const r = document.createElement('button'), k = pieceAt(e.t);
    r.className = 'mrow'; r.type = 'button'; r.dataset.i = i; r.dataset.key = `m:${e.kind}:${e.t}`;
    r.innerHTML = `<img alt="" src="${BLANK}"><span>` +
      `<span class="mt">${clockAt(e.t)}</span><span class="mx"><i class="dot ${e.kind}${e.multi ? ' multi' : ''}"></i>${esc(evText(e, true))}</span>` +
      (isSaved(e) ? '<span class="ms">Already a clip</span>' : '') + '</span>';
    r.onclick = () => gotoMoment(e);
    if (k >= 0) { const im = r.firstChild; im.dataset.src = thumbUrl(k); thumbs.observe(im); }
    box.appendChild(r);
  });
  markCurrent();
}

// light up the row the playhead is on (from its lead-in to 10 s after it)
function markCurrent(scroll) {
  const now = v.currentTime || 0;
  let idx = -1;
  for (let i = 0; i < s.shown.length; i++) if (s.shown[i].t - leadOf(s.shown[i]) - 0.3 <= now && now <= s.shown[i].t + 10) idx = i;
  if (idx === current && !scroll) return;
  current = idx;
  const box = $('moments');
  for (const r of box.querySelectorAll('.mrow.now')) { r.classList.remove('now'); r.removeAttribute('aria-current'); }
  const row = idx >= 0 && box.querySelector(`.mrow[data-i="${idx}"]`);
  if (row) { row.classList.add('now'); row.setAttribute('aria-current', 'true'); if (scroll) row.scrollIntoView({ block: 'nearest' }); }
}

on('part timeline kinds', chips);
on('part timeline kinds clips', list);
on('*', () => markCurrent());
on('goto', () => markCurrent(true));

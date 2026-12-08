// The rows under the strip: time, buttons and the clip's range, then the keyboard, then the shortcuts panel.

import * as act from './actions.js';
import { $, toast } from './dom.js';
import { dot, tablesOf, titles } from './events.js';
import { esc, fmt, fmtClip, fmtSpan } from './format.js';
import { seek, togglePlay, v } from './player.js';
import { s, clockAt, hasClip, isZoomed, on, span } from './state.js';

function draw() {
  const ct = v.currentTime || 0, { dur, sel } = s, has = hasClip(), lone = sel.a != null && sel.b == null;
  $('timeNow').textContent = dur ? clockAt(ct) : '–';
  $('timeEl').textContent = dur ? `${fmt(ct, 2)} / ${fmt(dur)}` : '';
  const r = $('range');
  r.classList.toggle('has', has);
  if (!dur) r.textContent = '';
  else if (has) r.innerHTML = `Clip ${clockAt(sel.a)} → ${clockAt(sel.b)} · <b>${fmtClip(sel.b - sel.a)}</b>`;
  else r.textContent = lone ? `Start ${clockAt(sel.a)} · now set the end (O)` : 'No clip yet · press I at the start, O at the end';
  for (const id of ['play', 'setIn', 'setOut', 'last30', 'zoom']) $(id).disabled = !dur;
  $('playSel').disabled = !has;
  const busy = !!(s.exporting || s.keeping);
  $('export').disabled = !has || busy;
  $('exportLabel').textContent = s.exporting || 'Export clip';
  $('keep').disabled = !has || busy;
  $('keepLabel').textContent = s.keeping || 'Keep';
  $('clipTag').hidden = !s.events.some(e => e.kind === 'tag');
  $('playLabel').textContent = v.paused ? 'Play' : 'Pause';
  $('now').hidden = !(s.info && s.info.live);
  const zoomed = isZoomed();
  const whole = s.cur && (s.list.sessions.find(x => x.name === s.cur.name) || { parts: [] }).parts.length > 1 ? 'part' : 'session';
  $('zoomhint').textContent = !dur ? '' : zoomed ? `${fmtSpan(span())} shown` : `Whole ${whole} shown · wheel on the strip to zoom`;
  $('showAll').hidden = !zoomed;
}
on('*', draw);

$('play').onclick = togglePlay;
$('setIn').onclick = act.setIn; $('setOut').onclick = act.setOut; $('last30').onclick = act.last30;
$('playSel').onclick = act.playSel; $('clipTag').onclick = act.clipTag; $('keep').onclick = act.keepRange; $('export').onclick = act.exportClip;
$('unkeep').onclick = act.unkeepCur;
$('zoom').onclick = act.zoomIn; $('showAll').onclick = act.showAll; $('now').onclick = act.jumpNow;
$('split').onclick = act.splitNow; $('tagNow').onclick = act.tagNow;
// a control clicked with the mouse gives the keyboard back, so Space keeps meaning play
document.addEventListener('click', e => { const b = e.target.closest('button, a.item'); if (b && e.detail > 0) b.blur(); });

// what the panel says about the games: R's line, and the legend of the open part's game, else the newest
// session's, else the first one this version records
let legendOf = null;
function helpText() {
  $('nowHelp').textContent = `jump to now, while ${titles()} is recording`;
  const x = s.list.sessions[0], g = s.game || tablesOf(x ? x.game.id : Object.keys(s.games)[0]);
  if (g === legendOf) return;
  legendOf = g;
  const row = (d, label) => `<span>${d}${esc(label)}</span>`;
  const series = [...g.lanes.values()].filter(l => l.type === 'heat').flatMap(l => [l.up, l.down]);
  $('legend').innerHTML = g.legend.map(k => row(dot(k), k.legend) + (k.multi ? row(dot(k, true), k.multi) : '')).join('') +
    series.map(x => row(`<i class="dot series" style="--c:${esc(x.color)}"></i>`, x.legend)).join('') +
    row('<i class="dot saved"></i>', 'Already exported as a clip');
}
on('list part timeline', helpText);

function toggleHelp(open) {
  const h = $('help');
  open = open ?? h.hidden;
  h.hidden = !open; $('helpBtn').setAttribute('aria-expanded', open);
}
$('helpBtn').onclick = () => toggleHelp();
document.addEventListener('pointerdown', e => { if (!$('help').hidden && !e.target.closest('#help, #helpBtn')) toggleHelp(false); });

document.addEventListener('keydown', e => {
  const el = e.target, k = (e.key || '').toLowerCase();
  if (el.tagName === 'INPUT') {  // typing: Enter saves the clip, Esc gives the keys back
    if (e.key === 'Enter') { e.preventDefault(); act.exportClip(); }
    else if (e.key === 'Escape') el.blur();
    return;
  }
  if (e.ctrlKey || e.metaKey) {  // browser shortcuts stay the browser's, except undo for the clip
    if (k === 'z' && !e.altKey && s.dur) { e.preventDefault(); act.undo(e.shiftKey); }
    return;
  }
  if (e.altKey) return;
  // a button or link reached with Tab keeps Space and Enter for itself
  if ((e.key === ' ' || e.key === 'Enter') && el.closest && el.closest('button, a') && el.matches(':focus-visible')) return;
  if (e.key === '?') { e.preventDefault(); return toggleHelp(); }
  if (e.key === 'Escape') { if (!$('help').hidden) toggleHelp(false); else act.clearSel(); return; }
  if (!s.dur) return;
  const step = d => { e.preventDefault(); seek(v.currentTime + d); };
  if (e.key === ' ') { e.preventDefault(); togglePlay(); }
  else if (e.key === 'Enter') { e.preventDefault(); if (hasClip()) $('label').focus(); else toast('Set a start (I) and an end (O) first.', true); }
  else if (e.key === 'ArrowLeft') step(-1);
  else if (e.key === 'ArrowRight') step(1);
  else if (k === 'j') step(e.shiftKey ? -60 : -10);
  else if (k === 'l') step(e.shiftKey ? 60 : 10);
  else if (e.key === ',') { v.pause(); step(-1 / 60); }
  else if (e.key === '.' || e.key === ';') { v.pause(); step(1 / 60); }
  else if (k === 'i') act.setIn();
  else if (k === 'o') act.setOut();
  else if (k === 'b') act.last30();
  else if (k === 'p') act.playSel();
  else if (k === 'k') act.keepRange();
  else if (k === 'z') e.shiftKey ? act.showAll() : act.zoomIn();
  else if (k === 'r') act.jumpNow();
  else if (k === 't') act.clipTag();
  else if (k === 'n') { e.preventDefault(); act.jumpMoment(e.shiftKey ? -1 : 1); }
});

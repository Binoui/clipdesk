// Moments: what the game's log and your tags put on the timeline. { t, kind, who?, multi?, spell?, amount? }

import { num } from './format.js';

// the kinds the sidebar can list, with their chip labels
export const KINDS = [['kill', 'Kills'], ['tag', 'Tags'], ['boss', 'Bosses'], ['death', 'Deaths'], ['big', 'Big hits'], ['interrupt', 'Interrupts']];
// the kinds drawn in the moments lane; later ones draw on top
export const MOMENT_ORDER = ['mob', 'hk', 'interrupt', 'big', 'death', 'kill', 'tag'];

const LEAD = 6;      // a jump lands this many seconds before the moment, to see the build-up
const TAG_LEAD = 20; // a tag is pressed after the play, so land well before it
export const leadOf = e => e.kind === 'tag' ? TAG_LEAD : LEAD;

const MULTI = { 2: 'Double kill', 3: 'Triple kill', 4: 'Quadra kill', 5: 'Penta kill' };
export function evText(e, short) {
  if (e.kind === 'kill') return e.multi ? `${MULTI[e.multi] || e.multi + ' kills'}: ${e.who}` : `Killed ${e.who}`;
  if (e.kind === 'mob') return `Killed ${e.who}`;
  if (e.kind === 'death') return 'You died';
  if (e.kind === 'boss') return `Boss down: ${e.who}`;
  if (e.kind === 'hk') return `Honor kill: ${e.who}`;
  if (e.kind === 'interrupt') return `Interrupted ${e.who}'s ${e.spell}`;
  if (e.kind === 'big') return `Big hit: ${e.who} ${num(e.amount)}`;
  if (e.kind === 'tag') return short ? 'Your tag' : 'Your tag (the play is just before it)';
  return `Entered ${e.who}`;
}

// The mark under the mouse at time t, with pps pixels per second: the one drawn on top among those the
// pointer touches, else the nearest within 6 px.
const HALF = { kill: 5, death: 6, big: 4, interrupt: 3.5, tag: 3, hk: 1.5, mob: 1.5, boss: 3, zone: 3 };  // mark half-widths
const TOP = ['zone', 'boss', ...MOMENT_ORDER];
export function eventNear(events, t, pps, laneOnly) {
  let hit = null, hitRank = -Infinity, near = null, nearD = 6;
  for (const e of events) {
    if (laneOnly && !MOMENT_ORDER.includes(e.kind)) continue;
    const d = Math.abs(e.t - t) * pps;
    if (d > 6) continue;
    const rank = TOP.indexOf(e.kind) * 100 - d;
    if (d <= HALF[e.kind] + 1 && rank > hitRank) { hit = e; hitRank = rank; }
    if (d <= nearD) { near = e; nearD = d; }
  }
  return hit || near;
}

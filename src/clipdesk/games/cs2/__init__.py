"""Counter-Strike 2's recording settings, lanes, and moments.

The collector appends JSON objects to the session's events.jsonl in time order. Every line has
at (wall-clock seconds at receipt) and kind. The other fields depend on kind:

    map    name: map.name. Write a line for each new match, even on the same map.
    round  number: one-based round number, derived from map.round when the round opens.
           phase: round.phase (freezetime, live, or over).
           result: on over, won or lost by comparing the round winner with the player's team.
                   Omit it if the winner or team is unknown. Keep the same number through over.
    kill   weapon: the active weapon's GSI name, or null if unknown. This is the weapon at
                   receipt, which can differ from the weapon that made the kill.
           headshot: boolean inferred from the round headshot counter, or null if ambiguous.
    death  No extra fields.
    bomb   state: round.bomb when it changes to planted, defused, or exploded.

Identity. The player block describes whoever the client is watching, which is not the local
player while spectating or dead in some modes. Derive kills, deaths, headshots, and the round
result only while player.steamid equals provider.steamid. When they differ, write nothing from
player and take a fresh baseline when they match again.

Gaps and batches. GSI buffers changes and sends deltas (previously and added) against the last
HTTP 2XX response. After a timeout it sends a full payload with no delta block. Start a fresh
baseline, writing no kills or deaths, on a full payload without a delta, on a new map line, on
a match boundary, or when a counter drops. When a player.match_stats counter rises by N in one
payload, write N kill or death lines at that payload's at, in the round the payload reports.
Set headshot to null unless exactly one kill was added and the round headshot counter rose by
one or stayed unchanged. When one payload gives several lines, write map and round openings
first, then moments, then the round ending.

Matches. GSI has no match id. On the same map.name, tell a new match from a reconnect on a
best-effort basis, for example when map.round drops or map.phase passes through warmup.

Valve's Game State Integration reference is available in the Internet Archive.
https://web.archive.org/web/20261016142919/https://developer.valvesoftware.com/wiki/Counter-Strike:_Global_Offensive_Game_State_Integration
"""

from .. import TAG, Chip, EventTimeline, Game, Kind, Mark, Multi, Places, SpanKind, Spans
from .timeline import BOMB_TEXT, build


def kill(moment: dict) -> str:
    multi = moment.get("multi")
    text = "Ace" if multi == 5 else f"{multi} kills" if multi else "Kill"
    if weapon := moment["weapon"]:
        text += f" · {weapon.removeprefix('weapon_').replace('_', ' ').upper()}"
    if moment["headshot"]:
        text += " · Headshot"
    return text


LANES = (
    Spans("map", "Map", (SpanKind("map", lambda s: s["label"], "#2d4764"),),
          places=Places("Between maps")),
    Spans("rounds", "Rounds", (
        SpanKind("won", lambda s: f"Round {s['label']} · Won", "#24563e"),
        SpanKind("lost", lambda s: f"Round {s['label']} · Lost", "#783943"),
        SpanKind("over", lambda s: f"Round {s['label']}", "#5a5d68"),
        SpanKind("open", lambda s: f"Round {s['label']} · Open", "#454752"),
    )),
)

KINDS = (
    Kind("kill", kill, "#e5484d", hit=5, mark=Mark("circle", 10, 10), overview=True, legend="Kill",
         multi=Multi("Multi-kill", "multi-kill", "multi-kills"),
         chip=Chip("Kills", "kill", "kills", picked=True, counted=True)),
    TAG,
    Kind("death", lambda m: "You died", "#e8e6e1", hit=6, mark=Mark("diamond", 9, 9), overview=True,
         legend="You died", chip=Chip("Deaths", "death", "deaths")),
    Kind("bomb", lambda m: BOMB_TEXT[m["state"]], "#e8b04a", hit=4, mark=Mark("square", 8, 8),
         overview=True, legend="Bomb event", chip=Chip("Bomb", "bomb event", "bomb events")),
)

GAME = Game("cs2", "Counter-Strike 2", procs=lambda cfg: ("cs2",), audio=lambda cfg: "Counter-Strike 2",
            timeline=EventTimeline(build), lanes=LANES, kinds=KINDS)

"""Build CS2's spans and moments for a window of the recording."""

from dataclasses import dataclass
from math import inf

from ...clock import Clock

BOMB_TEXT = {"planted": "Bomb planted", "defused": "Bomb defused", "exploded": "Bomb exploded"}


@dataclass
class Span:
    start: float
    label: str
    kind: str
    end: float = inf

    @property
    def open(self) -> bool:
        return self.end == inf

    def close(self, at: float) -> None:
        if self.open:
            self.end = at

    def clip(self, clock: Clock, end: float) -> dict | None:
        a, b = max(self.start, clock.start), min(self.end, end)
        if a < b:
            return {"a": round(clock.of_wall(a), 3), "b": round(clock.of_wall(b), 3),
                    "kind": self.kind, "label": self.label}
        return None


@dataclass
class Round:
    number: int
    span: Span
    kills: int = 0

    def close(self, at: float, result: object = None) -> None:
        if self.span.open:
            self.span.end = at
            self.span.kind = result if result in ("won", "lost") else "over"


def build(events: list[dict], t0: float, dur: float) -> dict:
    clock = Clock(t0)
    end = clock.wall(dur)
    maps, rounds, moments = [], [], []
    current: Round | None = None
    for event in events:
        at = event["at"]
        moment = None
        match event:
            case {"kind": "map"} if (name := event.get("name")) is None or isinstance(name, str):
                if maps:
                    maps[-1].close(at)
                if current:
                    current.close(at)
                    current = None
                if name:
                    maps.append(Span(at, name, "map"))
            case {"kind": "round", "number": int(number), "phase": "freezetime" | "live"} if type(number) is int and number > 0:
                if current and current.number == number and current.span.open:
                    continue
                if current:
                    current.close(at)
                span = Span(at, str(number), "open")
                rounds.append(span)
                current = Round(number, span)
            case {"kind": "round", "number": int(number), "phase": "over"} if type(number) is int:
                if current and current.number == number:
                    current.close(at, event.get("result"))
            case {"kind": "kill"}:
                weapon, headshot = event.get("weapon"), event.get("headshot")
                moment = {"kind": "kill", "weapon": weapon if isinstance(weapon, str) else None,
                          "headshot": headshot if isinstance(headshot, bool) else None}
                if current:
                    current.kills += 1
                    if current.kills > 1:
                        moment["multi"] = current.kills
            case {"kind": "death"}:
                moment = {"kind": "death"}
            case {"kind": "bomb", "state": str(state)} if state in BOMB_TEXT:
                moment = {"kind": "bomb", "state": state}
        if moment and t0 <= at <= end:
            moments.append({**moment, "t": round(clock.of_wall(at), 3)})
    return {"lanes": {"map": [x for span in maps if (x := span.clip(clock, end)) is not None],
                      "rounds": [x for span in rounds if (x := span.clip(clock, end)) is not None]},
            "moments": moments}

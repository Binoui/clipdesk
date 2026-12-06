"""The game's log lined up with a recording."""

import time

from .games import Timeline
from .store import Part, Session

SUMMARY_TTL = 60.0  # a part's summary is rebuilt at most this often
LIVE_TTL = 15.0     # ...and this often while it is being recorded


class Timelines:
    def __init__(self, game: Timeline | None = None):
        self.game = game
        self._summaries: dict[tuple[str, int], tuple[float, int, dict]] = {}

    def _build(self, t0: float, dur: float) -> dict:
        if self.game is not None:
            return self.game.build(t0, dur)
        n = max(0, int(dur) + 1)
        return {"location": [], "loading": [], "fights": [], "group": [],
                "heat": {"out": [0] * n, "in": [0] * n}, "moments": []}

    def of_part(self, session: Session, part: Part) -> dict:
        """The lanes of one part and its tags, in part seconds."""
        clock = session.clock(part)
        tl = self._build(clock.wall(0), part.duration)
        end = float("inf") if part.live else part.duration
        tl["tags"] = [t for t in (round(clock.of_session(s), 3) for s in session.tags()) if 0 <= t <= end]
        return tl

    def events(self, session: Session, a: float, b: float) -> list[dict]:
        """The game's moments and your tags from session seconds a to b, with t in seconds from a."""
        evs = self._build(session.clock().wall(a), b - a)["moments"]
        evs += [{"t": round(t - a, 3), "kind": "tag"} for t in session.tags() if a <= t <= b]
        return sorted(evs, key=lambda e: e["t"])

    def summary(self, session: Session, part: Part) -> dict:
        """What a part holds, for the session list: the places you went, kills, deaths, bosses."""
        key, now = (session.name, part.index), time.time()
        hit = self._summaries.get(key)
        if hit and hit[1] == int(part.duration) and now - hit[0] < (LIVE_TTL if part.live else SUMMARY_TTL):
            return hit[2]
        try:
            tl = self._build(session.clock(part).wall(0), part.duration)
        except Exception:  # a combat log problem never costs the list
            return {}
        places: dict[str, dict] = {}
        for s in tl["location"]:
            if s["kind"] != "world":
                places.setdefault(s["name"], {"name": s["name"], "kind": s["kind"], "n": 0})["n"] += 1
        if not places:  # open world only: the two zones you spent the longest in
            spent: dict[str, float] = {}
            for s in tl["location"]:
                spent[s["name"]] = spent.get(s["name"], 0.0) + s["b"] - s["a"]
            places = {n: {"name": n, "kind": "world", "n": 1} for n in sorted(spent, key=lambda n: -spent[n])[:2]}
        kinds = [m["kind"] for m in tl["moments"]]
        out = {"places": list(places.values()), "kills": kinds.count("kill"),
               "multi": sum(m.get("multi") == 2 for m in tl["moments"]),
               "deaths": kinds.count("death"), "bosses": kinds.count("boss")}
        self._summaries[key] = (now, int(part.duration), out)
        return out

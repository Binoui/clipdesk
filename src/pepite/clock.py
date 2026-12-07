"""The clocks a recording is read on, all in seconds.

wall     this machine's clock, as epoch seconds: combat log lines, tags on disk, file times
session  from the first frame of a session
part     from the first frame of one part of a session; the page and its API only speak this one
clip     into an exported file (export.py)

A session's first frame has a wall-clock time and each part starts at an offset into its session, so those
two numbers are all it takes to move between the first three.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Clock:
    start: float         # wall-clock time of the session's first frame
    offset: float = 0.0  # session seconds at which the part starts; 0 is the whole session

    def wall(self, part_t: float) -> float:
        return self.start + self.offset + part_t

    def session(self, part_t: float) -> float:
        return self.offset + part_t

    def of_session(self, session_t: float) -> float:
        return session_t - self.offset

    def of_wall(self, wall: float) -> float:
        return wall - self.start - self.offset

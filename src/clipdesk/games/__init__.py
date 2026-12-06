"""The games clipdesk records and the timelines they provide."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Protocol

if TYPE_CHECKING:
    from ..config import Config


class Timeline(Protocol):
    def build(self, t0: float, dur: float) -> dict:
        """Return the lanes and moments in seconds from wall-clock t0 through t0 + dur."""
        ...


@dataclass(frozen=True)
class Game:
    id: str
    title: str
    procs: Callable[["Config"], tuple[str, ...]]  # process names, any of which running starts a recording
    audio: Callable[["Config"], str]              # the PipeWire application whose sound is recorded
    timeline: Callable[["Config"], Timeline]


from . import wow

GAMES = {wow.GAME.id: wow.GAME}

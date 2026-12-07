"""World of Warcraft's recording settings and combat log timeline."""

from dataclasses import replace
from typing import TYPE_CHECKING

from .. import Game
from .timeline import CombatLogs

if TYPE_CHECKING:
    from ...config import Config


GAME = Game("wow", "World of Warcraft", ("Wow.exe",), "World of Warcraft", lambda cfg: CombatLogs(cfg.wow))


def for_config(cfg: "Config") -> Game:
    return replace(GAME, procs=GAME.procs if cfg.proc is None else (cfg.proc,),
                   audio=GAME.audio if cfg.audio is None else cfg.audio)

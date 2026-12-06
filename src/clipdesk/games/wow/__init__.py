"""World of Warcraft's recording settings and combat log timeline."""

from .. import Game
from .timeline import CombatLogs

GAME = Game("wow", "World of Warcraft",
            procs=lambda cfg: ("Wow.exe",) if cfg.proc is None else (cfg.proc,),
            audio=lambda cfg: "World of Warcraft" if cfg.audio is None else cfg.audio,
            timeline=lambda cfg: CombatLogs(cfg.wow))

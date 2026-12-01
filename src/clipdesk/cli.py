"""The `clipdesk` command."""

import sys

from .config import Config
from .desk import Desk

USAGE = """usage: clipdesk <command>
  serve   run the clip desk's page on 127.0.0.1
  retag   add the game's moments to clips that were exported without them"""


def main() -> None:
    cfg = Config.from_env()
    match sys.argv[1:]:
        case ["serve"]:
            from .server import serve
            serve(Desk(cfg))
        case ["retag"]:
            Desk(cfg).retag()
        case _:
            sys.exit(USAGE)

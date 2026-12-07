"""Build playable demo sessions and an exported clip under a throwaway folder."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from conftest import SKEW, START, T0, CombatLog, Desk, foe, friend, make_hls, use_media


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    root = parser.parse_args().root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    desk = Desk(root)

    legacy_start = START + 3600
    raid_start = START + 7200
    with TemporaryDirectory(prefix="clipdesk-media-") as tmp:
        media = Path(tmp)
        make_hls(media / "hls", 60)
        wow = use_media(media, desk.root, game="wow")
        legacy = use_media(media, desk.root, start=legacy_start)
        raid = use_media(media, desk.root, start=raid_start, game="wow")

    log = CombatLog(desk.logs, T0 - 5)
    log.zone(T0 - 4, 1, "Feralas").zone(T0 + 8, 30, "Alterac Valley")
    log.seen(T0 + 12, friend("Dez")).hit(T0 + 17, 500).taken(T0 + 20, 150)
    log.kill(T0 + 24, foe("Foe")).kill(T0 + 29, foe("Rival"))
    log.boss(T0 + 36, T0 + 47, "Oggleflint").zone(T0 + 55, 1, "Tanaris").write()
    (wow / "tags").write_text(f"{T0 + 26:.3f}\n")

    t0 = legacy_start + SKEW
    CombatLog(desk.logs, t0 - 5).zone(t0 - 4, 1, "Feralas").kill(t0 + 18, foe("Foe")).hit(t0 + 42, 250).write()

    t0 = raid_start + SKEW
    log = CombatLog(desk.logs, t0 - 5)
    log.zone(t0 - 4, 409, "Molten Core")
    for i in range(8):
        log.seen(t0 + 5 + i, friend(f"Raider{i}", raid=True))
    log.boss(t0 + 16, t0 + 45, "Lucifron").write()

    try:
        response = desk.post("/api/export", {"name": wow.name, "start": 21, "end": 32, "label": "Demo double kill"})
        if response.status != 200:
            raise RuntimeError(response.body.decode())
    finally:
        desk.stop()

    print(f"Sessions: {desk.root}")
    print(f"Inbox: {desk.inbox}")
    print(f"WoW folder: {desk.wow}")
    print(f"WoW session: {wow.name}")
    print(f"Legacy session: {legacy.name}")
    print(f"Raid session: {raid.name}")


if __name__ == "__main__":
    main()

"""Keeping a range of a session: hardlinked pieces, inode-deduplicated sizes, pruning, and unkeeping."""

import json
import os

import pytest

from pepite.store import Store, room
from conftest import START, T0, Events, folder_size, make_session, session_name


def test_store_keep_creates_hardlinked_kept_session_and_aligns_clock(tmp_path):
    store = Store(tmp_path)
    lengths = (6.0, 7.0, 5.0, 6.0, 6.0, 4.0)  # pieces start at 0, 6, 13, 18, 24, 30
    src_dir = make_session(
        tmp_path, lengths, start=START,
        tags=(T0 + 2.0, T0 + 14.5, T0 + 22.0, T0 + 28.0),
        game="cs2",
    )
    Events(src_dir).add(T0 + 1.0, "map", name="de_mirage").add(
        T0 + 10.0, "round", number=1, phase="live"
    ).add(T0 + 19.0, "kill", weapon="weapon_ak47").add(
        T0 + 29.0, "kill", weapon="weapon_awp"
    ).write()

    src = store.get(src_dir.name)
    # Keep session seconds 14.0..23.0 -> overlaps pieces 2 (13..18) and 3 (18..24)
    kept = store.keep(src, 14.0, 23.0)

    assert kept.kept is True
    assert src.kept is False
    assert kept.game == "cs2"
    assert kept.name == session_name(round(T0 + 13.0))

    pieces, closed = kept.pieces()
    assert closed is True
    assert [(p.start, p.length, p.file) for p in pieces] == [
        (0.0, 5.0, "seg00000.m4s"),
        (5.0, 6.0, "seg00001.m4s"),
    ]
    assert (kept.path / "init.mp4").stat().st_ino == (src.path / "init.mp4").stat().st_ino
    assert (kept.path / "seg00000.m4s").stat().st_ino == (src.path / "seg00002.m4s").stat().st_ino
    assert (kept.path / "seg00001.m4s").stat().st_ino == (src.path / "seg00003.m4s").stat().st_ino

    # Clock lines up with source: tags at T0 + 14.5 and T0 + 22.0 land at 1.5 and 9.0 s
    assert abs(kept.start - (T0 + 13.0)) < 1e-3
    assert kept.tags() == [1.5, 9.0]

    # Events up to wall_end (T0 + 24.0) are included, including earlier map/round spans; later ones dropped
    assert [e["kind"] for e in kept.events()] == ["map", "round", "kill"]

    meta = json.loads((kept.path / "keep").read_text())
    assert meta["from"] == src.name
    assert (meta["part"], meta["start"], meta["end"]) == (0, 14.0, 23.0)
    assert "kept" in meta


def test_store_keep_bumps_name_on_collision(tmp_path):
    store = Store(tmp_path)
    src_dir = make_session(tmp_path, (6.0,) * 4, start=START)
    src = store.get(src_dir.name)

    k1 = store.keep(src, 0.0, 10.0)
    k2 = store.keep(src, 0.0, 10.0)
    assert k1.name == session_name(START + 1)
    assert k2.name == session_name(START + 2)
    assert abs(k1.start - T0) < 1e-3
    assert abs(k2.start - T0) < 1e-3


def test_store_keep_rejects_unrecorded_range_and_file_session(tmp_path):
    store = Store(tmp_path)
    src_dir = make_session(tmp_path, (6.0,) * 2, start=START)
    src = store.get(src_dir.name)
    with pytest.raises(RuntimeError, match="isn't recorded yet"):
        store.keep(src, 20.0, 25.0)
    with pytest.raises(RuntimeError, match="isn't recorded yet"):
        store.keep(src, 5.0, 5.0)

    old = tmp_path / "2026-11-19_18-00-00.mp4"
    old.write_bytes(b"x" * 1000)
    with pytest.raises(RuntimeError, match="single-file"):
        store.keep(store.get(old.name), 0.0, 5.0)


def test_sizes_deduplicates_hardlinks_and_prune_respects_kept_and_live(tmp_path):
    store = Store(tmp_path)
    src_dir = make_session(tmp_path, (6.0,) * 6, start=START)
    newer_dir = make_session(tmp_path, (6.0,) * 2, start=START + 3600)
    src = store.get(src_dir.name)

    kept = store.keep(src, 6.0, 18.0)  # 2 pieces + init.mp4 hardlinked
    sizes = store.sizes()

    # Kept session claims the shared inodes; source only gets its non-shared files
    assert sizes[kept.name] == folder_size(kept.path)
    shared = (
        (kept.path / "init.mp4").stat().st_size
        + (kept.path / "seg00000.m4s").stat().st_size
        + (kept.path / "seg00001.m4s").stat().st_size
    )
    assert sizes[src.name] == folder_size(src.path) - shared
    assert sizes[newer_dir.name] == folder_size(newer_dir)

    # room() omits kept and live sessions and predicts prune()
    (tmp_path / ".live").write_text(newer_dir.name + "\n")
    cap = sizes[kept.name] + sizes[newer_dir.name]
    r = room(sizes, newer_dir.name, cap, kept={kept.name})
    assert list(r) == [src.name]
    assert r[src.name] == 0

    assert store.prune(cap) == [src.name]
    assert not src_dir.exists()
    assert kept.path.is_dir() and newer_dir.is_dir()
    # Kept session pieces still exist after source deletion
    assert (kept.path / "seg00000.m4s").read_bytes() == b"B" * 1000
    assert (kept.path / "seg00001.m4s").read_bytes() == b"C" * 1000

    # Even with cap=0, kept and live survive
    assert store.prune(0) == []

    # Unkeeping makes it prunable without deleting it immediately
    kept.unkeep()
    assert kept.kept is False
    assert kept.path.is_dir()
    assert store.prune(0) == [kept.name]
    assert not kept.path.exists()

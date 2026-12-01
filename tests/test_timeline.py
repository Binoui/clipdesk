"""The combat log lined up with the recording: lanes, moments and the session list's summary."""

from conftest import T0, CombatLog, foe, friend, make_session, session_name, START, MOB

NAME = session_name(START)
TWO_MINUTES = (6.0,) * 20


def battle(desk) -> None:
    """A two-minute session: into Alterac Valley at 10 s, a double kill, a death, a boss, out at 100 s."""
    log = CombatLog(desk.logs, T0 - 30)
    log.zone(T0 - 28, 1, "Feralas")
    log.zone(T0 + 10, 30, "Alterac Valley")
    log.seen(T0 + 12, friend("Dez"))
    log.hit(T0 + 20, 500)
    log.heal(T0 + 20.5, 300, over=100)
    log.taken(T0 + 21, 150)
    log.kill(T0 + 30, foe("Foe")).died(T0 + 30.3, foe("Foe"))  # your own killing blow is not an honor kill too
    log.kill(T0 + 36, foe("Bar"))
    log.died(T0 + 50, foe("Baz"))
    log.kill(T0 + 55, MOB)
    log.interrupt(T0 + 60, foe("Pala"))
    log.died(T0 + 70, ("Player-1-0000000A", "Me-Realm-PvP-EU", 0x511))
    log.boss(T0 + 80, T0 + 95, "Oggleflint")
    log.zone(T0 + 100, 1, "Tanaris")
    log.seen(T0 + 110, friend("Dez"))
    log.write()
    (desk.logs / "Client.log").write_text(
        "11/20 20:00:09.400  Loading Screen Enable\n11/20 20:00:11.400  Loading Screen Disable\n")


def test_lanes_of_a_whole_session(desk):
    make_session(desk.root, TWO_MINUTES, tags=(T0 + 33,))
    battle(desk)
    tl = desk.get(f"/api/timeline?name={NAME}&part=0").json()
    assert tl["location"] == [
        {"a": 0.0, "b": 10.0, "name": "Feralas", "kind": "world"},
        {"a": 10.0, "b": 100.0, "name": "Alterac Valley", "kind": "bg"},
        {"a": 100.0, "b": 110.0, "name": "Tanaris", "kind": "world"}]
    assert tl["loading"] == [{"a": 9.0, "b": 11.0}]
    assert tl["fights"] == [{"a": 80.0, "b": 95.0, "name": "Oggleflint", "ok": True}]
    assert tl["group"] == [{"a": 0.0, "b": 120.0, "party": ["Dez"], "raid": 1, "label": "Party: Dez"}]
    assert tl["tags"] == [33.0]
    assert tl["moments"] == [
        {"t": 10.0, "kind": "zone", "who": "Alterac Valley"},
        {"t": 30.0, "kind": "kill", "who": "Foe"},
        {"t": 36.0, "kind": "kill", "who": "Bar", "multi": 2},
        {"t": 50.0, "kind": "hk", "who": "Baz"},
        {"t": 55.0, "kind": "mob", "who": "Zukk'ash Stinger"},
        {"t": 60.0, "kind": "interrupt", "who": "Pala", "spell": "Holy Light"},
        {"t": 70.0, "kind": "death"},
        {"t": 95.0, "kind": "boss", "who": "Oggleflint"}]
    out, taken = tl["heat"]["out"], tl["heat"]["in"]
    assert len(out) == len(taken) == 121
    # per wall-clock second, so a hit lands in the bucket of the second it was logged in
    assert {i: x for i, x in enumerate(out) if x} == {19: 700}  # 500 damage + 200 healing that wasn't overheal
    assert {i: x for i, x in enumerate(taken) if x} == {20: 150}


def test_a_part_gets_its_own_window(desk):
    make_session(desk.root, TWO_MINUTES, splits=(10,), tags=(T0 + 33, T0 + 75))
    battle(desk)
    tl = desk.get(f"/api/timeline?name={NAME}&part=1").json()  # from 60 s on
    assert tl["location"] == [
        {"a": 0.0, "b": 40.0, "name": "Alterac Valley", "kind": "bg"},
        {"a": 40.0, "b": 50.0, "name": "Tanaris", "kind": "world"}]
    assert tl["fights"] == [{"a": 20.0, "b": 35.0, "name": "Oggleflint", "ok": True}]
    assert tl["tags"] == [15.0]
    assert tl["moments"] == [
        {"t": 0.0, "kind": "interrupt", "who": "Pala", "spell": "Holy Light"},
        {"t": 10.0, "kind": "death"},
        {"t": 35.0, "kind": "boss", "who": "Oggleflint"}]
    assert len(tl["heat"]["out"]) == 61


def test_big_hits_are_the_top_crits(desk):
    make_session(desk.root, TWO_MINUTES)
    log = CombatLog(desk.logs, T0 - 5)
    for i in range(20):
        log.hit(T0 + 40 + i, 1000 + i, spell="Pyroblast", crit=True)
    log.hit(T0 + 90, 99999, spell="Fireball")  # not a crit
    log.write()
    moments = desk.get(f"/api/timeline?name={NAME}&part=0").json()["moments"]
    assert moments == [{"t": 59.0, "kind": "big", "who": "Pyroblast", "amount": 1019}]


def test_a_raid_is_one_span_with_its_largest_count(desk):
    make_session(desk.root, TWO_MINUTES)
    log = CombatLog(desk.logs, T0 - 5)
    for i in range(7):
        log.seen(T0 + 5 + i, friend(f"Raider{i}", raid=True))
    log.seen(T0 + 6, friend("Dez"))
    log.write()
    [g] = desk.get(f"/api/timeline?name={NAME}&part=0").json()["group"]
    assert g == {"a": 0.0, "b": 60.0, "party": ["Dez"], "raid": 8, "label": "Raid · up to 8 players"}


def test_no_combat_log_gives_empty_lanes(desk):
    make_session(desk.root, tags=(T0 + 3,))
    tl = desk.get(f"/api/timeline?name={NAME}&part=0").json()
    assert tl == {"location": [], "loading": [], "fights": [], "group": [], "moments": [], "tags": [3.0],
                  "heat": {"out": [0] * 37, "in": [0] * 37}}


def test_session_list_summary(desk):
    make_session(desk.root, TWO_MINUTES, splits=(10,))
    battle(desk)
    first, second = desk.get("/api/state").json()["sessions"][0]["parts"]
    assert first["summary"] == {"places": [{"name": "Alterac Valley", "kind": "bg", "n": 1}],
                                "kills": 2, "multi": 1, "deaths": 0, "bosses": 0}
    assert second["summary"] == {"places": [{"name": "Alterac Valley", "kind": "bg", "n": 1}],
                                 "kills": 0, "multi": 0, "deaths": 1, "bosses": 1}


def test_summary_of_open_world_play_names_the_zones(desk):
    make_session(desk.root, TWO_MINUTES)
    log = CombatLog(desk.logs, T0 - 5)
    log.zone(T0 - 4, 1, "Feralas").zone(T0 + 20, 1, "Tanaris").zone(T0 + 100, 0, "Stranglethorn Vale")
    log.seen(T0 + 119, friend("Dez"))
    log.write()
    summary = desk.get("/api/state").json()["sessions"][0]["parts"][0]["summary"]
    assert summary["places"] == [{"name": "Tanaris", "kind": "world", "n": 1},
                                 {"name": "Feralas", "kind": "world", "n": 1}]

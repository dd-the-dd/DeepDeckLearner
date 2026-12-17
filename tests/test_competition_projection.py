from __future__ import annotations

from collections import Counter
from typing import Any

from deepdeck_learner.competition_projection import clinched_entrants, projected_bracket
from deepdeck_learner.competitions import create_competition, record_result


def event(kind: str, n: int, **extra: Any) -> dict[str, Any]:
    return create_competition(
        {
            "type": kind,
            "seed": 0,
            "seeding": "registration",
            "entrants": [{"agent_id": f"agent-{i}", "name": f"Player {i}"} for i in range(n)],
            **extra,
        }
    )


def win(c: dict[str, Any], match: dict[str, Any], seat: int = 1) -> None:
    record_result(
        c,
        match["id"],
        {"winner": f"batch-seat-{seat}", "winsByPlayerId": {"batch-seat-1": 2, "batch-seat-2": 0}},
    )


def test_a_decided_feeder_locks_its_winner_into_the_next_match() -> None:
    c = event("single", 4)
    first, second = (m for m in c["matches"] if m["round"] == 1)
    win(c, first, seat=2)
    final = next(p for p in projected_bracket(c) if p["round"] == 2)
    assert final["players"][0] == first["winner"]
    # Nobody is named before winning: the undecided feeder's slot stays open.
    assert final["players"][1] is None
    assert final["slotStates"] == ["locked", "open"]
    assert second["status"] != "done"


def test_a_cut_season_projects_its_playoffs_from_the_current_standings() -> None:
    c = event("round_robin_cut", 4, cut=2)
    assert not any(m["stage"] in {"winners", "final"} for m in c["matches"])
    projection = projected_bracket(c)
    assert projection and all(p["stage"] == "winners" for p in projection)
    assert {s for p in projection for s in p["slotStates"]} == {"projected"}


def test_a_season_leader_clinches_once_nobody_can_catch_up() -> None:
    c = event("round_robin_cut", 4, cut=2)
    leader = c["entrants"][0]["id"]
    for m in [m for m in c["matches"] if leader in m["players"]]:
        win(c, m, seat=m["players"].index(leader) + 1)
    # 9 points; each other entrant has at most 2 matches left (6 points) beyond its current 0-3.
    assert leader in clinched_entrants(c)
    projection = projected_bracket(c)
    states = {p: s for m in projection for p, s in zip(m["players"], m["slotStates"], strict=True)}
    assert states.get(leader) in {None, "clinched"}


def test_nothing_is_projected_for_finished_or_unbracketed_events() -> None:
    assert projected_bracket(event("swiss", 6, rounds=3)) == []
    assert projected_bracket(event("round_robin", 4)) == []
    c = event("single", 2)
    win(c, c["matches"][0])
    assert c["status"] == "completed" and projected_bracket(c) == []


def test_a_reseeded_round_names_only_winners_and_flags_a_table_that_can_still_move() -> None:
    c = event("round_robin_cut", 8, cut=8, reseed=True)
    while not any(m["stage"] == "winners" for m in c["matches"]):
        win(c, next(m for m in c["matches"] if m["status"] == "ready"))
    seeds = c["playoffSeeds"]
    first = {frozenset(m["players"]): m for m in c["matches"] if m["stage"] == "winners"}
    top, third = seeds[0], seeds[2]
    by_player = {p: m for players, m in first.items() for p in players}
    win(c, by_player[top], seat=by_player[top]["players"].index(top) + 1)
    win(c, by_player[third], seat=by_player[third]["players"].index(third) + 1)

    slots = {
        p: s
        for m in projected_bracket(c)
        for p, s in zip(m["players"], m["slotStates"], strict=True)
        if p
    }
    # Only the two winners are named in round 2.
    assert set(slots) == {top, third}
    # Seed 1 stays first whatever happens; seed 3 drops to second if seed 2 loses.
    assert slots[top] == "qualified"
    assert slots[third] == "projected"


def test_a_reseeded_next_round_shows_every_box_even_before_anyone_wins() -> None:
    c = event("round_robin_cut", 8, cut=8, reseed=True)
    while not any(m["stage"] == "winners" for m in c["matches"]):
        win(c, next(m for m in c["matches"] if m["status"] == "ready"))
    rounds = Counter(m["round"] for m in projected_bracket(c))
    # Four quarter-finals are playing: two semi-final boxes and the final, all still empty.
    assert rounds == {2: 2, 3: 1}
    assert all(p is None for m in projected_bracket(c) for p in m["players"])


def test_swiss_playoffs_project_their_bracket_and_clinch_from_the_swiss_rounds() -> None:
    c = event("swiss_cut", 4, rounds=3, cut=2)
    projection = projected_bracket(c)
    assert projection and all(p["stage"] == "winners" for p in projection)
    assert clinched_entrants(c) == set()  # Three rounds to play: nobody is safe yet.
    while not c.get("playoffSeeds"):
        win(c, next(m for m in c["matches"] if m["status"] == "ready"))
    assert clinched_entrants(c) == set()  # Seeded: the qualification is over.
    assert {p for m in c["matches"] if m["stage"] == "winners" for p in m["players"]} == set(
        c["playoffSeeds"]
    )

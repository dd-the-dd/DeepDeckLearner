from __future__ import annotations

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
    assert final["slotStates"] == ["locked", "projected"]
    # The undecided feeder is projected to its better seed.
    seed = {p["id"]: p["seed"] for p in c["entrants"]}
    assert final["players"][1] == min(second["players"], key=seed.__getitem__)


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
    states = {p: s for m in projection for p, s in zip(m["players"], m["slotStates"])}
    assert states.get(leader) in {None, "qualified"}


def test_nothing_is_projected_for_finished_or_unbracketed_events() -> None:
    assert projected_bracket(event("swiss", 6, rounds=3)) == []
    assert projected_bracket(event("round_robin", 4)) == []
    c = event("single", 2)
    win(c, c["matches"][0])
    assert c["status"] == "completed" and projected_bracket(c) == []

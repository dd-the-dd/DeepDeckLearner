"""The competition page's parts: small answers, exact facts, and versions that tell what changed."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_competition_delete_and_size import SETUPS, event, play, service
from test_competition_forfeits import running

from deepdeck_learner import competition_projection
from deepdeck_learner.app import create_app
from deepdeck_learner.competition_views import card, overview, standings_view
from deepdeck_learner.competitions import record_result

WON = {"winner": "batch-seat-1", "winsByPlayerId": {"batch-seat-1": 2, "batch-seat-2": 1}}


@pytest.mark.parametrize("kind,n,extra", SETUPS)
def test_every_format_has_an_overview_at_every_step(
    kind: str, n: int, extra: dict[str, Any]
) -> None:
    c = event(kind, n, **extra)
    planned: dict[str, int] = {}
    while True:
        view = overview(c)
        assert sum(r["total"] for r in view["rounds"]) == sum(
            m["status"] not in {"bye", "skipped"} for m in c["matches"]
        )
        for r in view["rounds"]:
            assert r["done"] + r["playing"] + r["waiting"] + r["errors"] == r["total"]
        for stage, total in view["plannedRounds"].items():
            if total is not None and stage in {"swiss", "season", "winners"}:
                # Said from the first round on, and never changed by a result.
                assert planned.setdefault(stage, total) == total
        if c["status"] == "completed":
            break
        ready = next(m for m in c["matches"] if m["status"] == "ready")
        record_result(c, ready["id"], WON)
    for stage, total in planned.items():
        assert total == max(m["round"] for m in c["matches"] if m["stage"] == stage)
    assert view["encounters"] == sum(m["status"] == "done" for m in c["matches"])
    assert c["champion"] in {p["id"] for p in view["people"]}


def test_a_swiss_event_says_its_rounds_and_its_playoffs() -> None:
    c = event("swiss_cut", 10, rounds=4, cut=4, playoff_wins=2)
    view = overview(c)
    assert view["currentRound"] == {"stage": "swiss", "round": 1}
    assert view["plannedRounds"] == {"swiss": 4}
    assert view["playoffs"] == {
        "size": 4,
        "elimination": "single",
        "bestOf": 3,
        "started": False,
    }
    assert "matches" not in view and "entrants" not in view
    play(c)
    done = overview(c)
    assert done["playoffs"]["started"] and done["plannedRounds"]["winners"] == 2
    assert card(c)["winnerName"] == next(
        p["name"] for p in c["entrants"] if p["id"] == c["champion"]
    )


def test_thinking_time_is_read_from_the_entrants_playbooks() -> None:
    c = event("single", 4)
    assert overview(c)["thinkingSeconds"] == []
    c["entrants"][0]["playbook"] = "v5-known-10s"
    c["entrants"][1]["playbook"] = "v5-discover-0.4s"
    c["entrants"][2]["playbook"] = "v3.2"
    assert overview(c)["thinkingSeconds"] == [0.4, 10.0]


def test_versions_change_only_with_their_part(tmp_path: Path) -> None:
    store, manager = service(tmp_path)
    c = event("swiss_cut", 8, rounds=3, cut=4)
    store._save(c)
    before = store.overview(c["id"])
    m, _ = running(store, manager, c)
    started = store.overview(c["id"])
    # A match that starts moves its round, not the standings.
    assert started["rounds"][0]["version"] != before["rounds"][0]["version"]
    assert started["versions"] == before["versions"]
    assert [x["id"] for x in started["liveMatches"]] == [m["id"]]
    assert {p["id"] for p in started["people"]} == set(m["players"])
    record_result(c, m["id"], WON)
    store._save(c)
    after = store.overview(c["id"])
    assert after["versions"]["standings"] != before["versions"]["standings"]
    assert after["versions"]["entrants"] == before["versions"]["entrants"]


def test_the_parts_add_up_to_the_whole_competition(tmp_path: Path) -> None:
    store, _ = service(tmp_path)
    c = event("swiss_cut", 9, rounds=3, cut=4)
    for _ in range(14):
        ready = next(m for m in c["matches"] if m["status"] == "ready")
        record_result(c, ready["id"], WON)
    store._save(c)
    whole = store.get(c["id"])
    parts: list[dict[str, Any]] = []
    for r in store.overview(c["id"])["rounds"]:
        parts += store.matches(c["id"], r["stage"], r["round"])["matches"]
    assert parts == whole["matches"]
    assert store.standings(c["id"]) == standings_view(c)
    assert store.standings(c["id"])["standings"] == whole["standings"]
    assert store.entrants(c["id"])["entrants"] == whole["entrants"]
    bracket = store.bracket(c["id"])
    assert bracket["projection"] == whole["projection"]
    assert len(json.dumps(store.overview(c["id"]))) < len(json.dumps(whole)) / 2


def test_the_projection_is_computed_once_per_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store, manager = service(tmp_path)
    c = event("swiss_cut", 8, rounds=3, cut=4)
    store._save(c)
    calls: list[int] = []
    real = competition_projection.projected_bracket

    def counted(value: dict[str, Any]) -> list[dict[str, Any]]:
        calls.append(1)
        return real(value)

    monkeypatch.setattr(competition_projection, "projected_bracket", counted)
    first = store.get(c["id"])["projection"]
    copy_of_first = copy.deepcopy(first)
    first.clear()  # A caller's change never reaches the next one.
    assert store.get(c["id"])["projection"] == copy_of_first
    m, _ = running(store, manager, c)
    store.get(c["id"])
    assert len(calls) == 1
    record_result(c, m["id"], WON)
    store._save(c)
    assert store.get(c["id"])["projection"] == real(c)
    assert len(calls) == 2


def test_the_parts_are_served(tmp_path: Path) -> None:
    app = create_app(tmp_path)
    client = TestClient(app)
    store, _ = service(tmp_path)
    c = event("swiss_cut", 8, rounds=3, cut=4)
    store._save(c)
    base = "/api/v1/local-competitions"
    items = client.get(f"{base}?view=cards").json()["items"]
    assert items == [card(c)] and "matches" not in items[0]
    assert "matches" in client.get(base).json()["items"][0]
    assert client.get(f"{base}/{c['id']}/overview").json()["entrantCount"] == 8
    one = client.get(f"{base}/{c['id']}/matches?stage=swiss&round=1").json()["matches"]
    assert len(one) == 4
    for part in ("entrants", "standings", "bracket"):
        assert client.get(f"{base}/{c['id']}/{part}").status_code == 200
    assert client.get(f"{base}/unknown/overview").status_code == 404
    assert client.get(f"{base}/{c['id']}/nothing").status_code == 422

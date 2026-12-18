"""The playbook lab: its routes answer, inference follows the posterior, and each action's score
is exactly the sum of its contributions plus the graph's tie-break."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_playbook import KNOWN_DECK, MY_CARDS, compiled

from deepdeck_learner import playbook_lab
from deepdeck_learner.app import create_app
from deepdeck_learner.playbook_lab import ME, OPPONENT, edit_decision

OPPONENTS = {"opp-a": {"Combo Piece": 4, "Payoff": 4, "Vanilla": 4, "Swamp": 48},
             "opp-b": {"Bolt": 4, "Goblin": 4, "Mountain": 52}}


class FakeCompiler:
    """Writes the test playbooks instead of running the effect-graph analysis."""

    def __init__(self, decks: Any, names: Any = None) -> None:
        self.decks = decks

    def compile(self, deck_id: str, opponent: str | None, path: Path) -> Path:
        book = compiled(opponent, opponent_main=OPPONENTS.get(opponent or ""))
        path.write_text(json.dumps(book), "utf-8")
        return path


@pytest.fixture
def lab(tmp_path, monkeypatch):
    def compiled_deck(_manager, version: str, _format: str, _url: str):
        if version == "mine":
            return "Mine", MY_CARDS
        return version, [{"name": n, "typeLine": "Instant", "rules": [], "isSideboard": False, "quantity": q}
                         for n, q in OPPONENTS[version].items()]

    monkeypatch.setattr(playbook_lab, "_compiled_deck", compiled_deck)
    monkeypatch.setattr(playbook_lab, "PlaybookCompiler", FakeCompiler)
    client = TestClient(create_app(tmp_path))
    headers = {"X-DeepDeck-Token": client.get("/api/v1/session").json()["token"]}
    return client, headers


def _compile(client, headers) -> dict[str, Any]:
    response = client.post("/api/v1/playbook-lab/compile", headers=headers,
                           json={"deck": "mine", "opponents": ["opp-a", "opp-b"], "format": "legacy"})
    assert response.status_code == 200, response.text
    return response.json()


def test_compile_summarizes_the_playbooks_with_timings(lab) -> None:
    client, headers = lab
    assert client.post("/api/v1/playbook-lab/compile", json={"deck": "mine"}).status_code == 403

    result = _compile(client, headers)

    assert [o["id"] for o in result["opponents"]] == ["opp-a", "opp-b"]
    assert {t["step"] for t in result["timings"]} == {"engineRules", "compile", "load"}
    assert all(t["ms"] >= 0 for t in result["timings"])
    assert result["generic"]["lines"]["play"][0]["id"] == "line-1"
    assert [book["opponent"]["id"] for book in result["matchups"]] == ["opp-a", "opp-b"]
    assert result["matchups"][0]["targets"][0]["name"] == "Combo Piece"
    assert result["constants"]["switch"] == 0.8


def test_infer_moves_from_generic_to_matchup_and_flags_cards_outside_every_list(lab) -> None:
    client, headers = lab
    lab_id = _compile(client, headers)["labId"]
    assert client.post("/api/v1/playbook-lab/unknown/infer", json={"revealed": []}).status_code == 404

    result = client.post(f"/api/v1/playbook-lab/{lab_id}/infer",
                         json={"revealed": ["Black Lotus", "Combo Piece", "Payoff"]}).json()

    start, lotus, piece, payoff = result["steps"]
    assert start["view"]["mode"] == "generic" and start["probabilities"] == {"opp-a": 0.5, "opp-b": 0.5}
    assert lotus["outsideAllLists"] and lotus["copiesInList"] == {"opp-a": 0, "opp-b": 0}
    assert payoff["probabilities"]["opp-a"] > piece["probabilities"]["opp-a"] > 0.5
    # One revealed card in three is outside every list (> OUTSIDE_MAX): the opponent is unknown.
    assert payoff["outsideShare"] == pytest.approx(1 / 3, abs=1e-3) and payoff["view"]["mode"] == "generic"
    assert all(step["ms"] >= 0 for step in result["steps"])

    known = client.post(f"/api/v1/playbook-lab/{lab_id}/infer", json={"revealed": ["Combo Piece", "Payoff"]}).json()
    assert known["steps"][-1]["view"]["mode"] in {"blend", "matchup"}
    assert known["steps"][-1]["view"]["mix"][0]["deck"] == "opp-a"
    assert {f["id"] for f in result["families"]} == {"opp-a", "opp-b"}


def _card(instance: str, name: str, type_line: str, controller: str) -> dict[str, Any]:
    return {"instanceId": instance, "owner": controller, "controller": controller, "tapped": False, "counters": {},
            "definition": {"id": name.casefold(), "name": name, "typeLine": type_line, "manaCost": "{1}{G}",
                           "power": "2", "toughness": "2", "rules": []}}


def _captured() -> dict[str, Any]:
    zones = ("hand", "battlefield", "library", "graveyard", "exile", "sideboard", "commandZone", "manaPool")
    me = {"id": ME, "life": 20, **{z: [] for z in zones},
          "hand": [_card("g1", "Giant", "Creature", ME), _card("b1", "Bear", "Creature", ME)],
          "battlefield": [_card(f"f{i}", "Forest", "Basic Land — Forest", ME) for i in range(3)]}
    them = {"id": OPPONENT, "life": 20, **{z: [] for z in zones},
            "graveyard": [_card("c1", "Combo Piece", "Creature", OPPONENT)]}
    observation = {"turnNumber": 3, "activePlayer": 0, "startingPlayer": 0, "step": "precombatMain",
                   "players": [me, them], "stack": []}
    options = [{"id": "cast-giant", "kind": "castSpell", "label": "Cast Giant", "cardInstanceId": "g1"},
               {"id": "cast-bear", "kind": "castSpell", "label": "Cast Bear", "cardInstanceId": "b1"},
               {"id": "pass", "kind": "passPriority", "label": "Pass priority"}]
    return {"requestId": "priority:3:0", "playerId": ME, "observation": observation,
            "decision": {"kind": "priority", "options": options}}


def test_decide_scores_every_legal_action_and_the_parts_sum_to_the_total(lab) -> None:
    client, headers = lab
    lab_id = _compile(client, headers)["labId"]
    session = client.app.state.playbook_lab.session(lab_id)
    session.capture = {"opponent": "opp-a", "decisions": [_captured()], "knownDeck": KNOWN_DECK}

    response = client.post(f"/api/v1/playbook-lab/{lab_id}/decide", json={"index": 0, "revealed": ["Payoff"]})
    assert response.status_code == 200, response.text
    result = response.json()

    assert result["playbookFound"] is True
    assert {item["actionId"] for item in result["ranked"]} == {"cast-giant", "cast-bear", "pass"}
    assert sum(item["selected"] for item in result["ranked"]) == 1
    assert result["chosen"]["actionId"] == next(i["actionId"] for i in result["ranked"] if i["selected"])
    for item in result["ranked"]:
        parts = sum(part["score"] for part in item["contributions"])
        assert parts == pytest.approx(item["contributionSum"], abs=1e-5)
        assert item["contributionSum"] + item["tieBreak"] == pytest.approx(item["total"], abs=1e-5)
        assert 0 <= item["tieBreak"] <= 0.001 + 1e-6
        for part in item["contributions"]:
            assert part["raw"] * part["weight"] == pytest.approx(part["score"], abs=1e-4)
    giant = next(i for i in result["ranked"] if i["actionId"] == "cast-giant")
    assert any(p["source"] == "playbook" and p["table"].startswith("cards.lineValue") for p in giant["contributions"])
    assert result["state"]["revealed"]["Payoff"] == 1
    assert {t["step"] for t in result["timings"]} == {"gameStart", "observe", "decision"}
    assert result["decisionMs"] > 0

    edited = client.post(f"/api/v1/playbook-lab/{lab_id}/decide",
                         json={"index": 0, "edits": {"remove": ["g1"], "life": {ME: 3}}}).json()
    assert "cast-giant" not in {item["actionId"] for item in edited["ranked"]}
    assert edited["state"]["me"]["life"] == 3


def test_capture_and_decide_refuse_bad_requests(lab) -> None:
    client, headers = lab
    lab_id = _compile(client, headers)["labId"]
    url = f"/api/v1/playbook-lab/{lab_id}"
    assert client.post(url + "/game", json={"opponent": "opp-a"}).status_code == 403
    assert client.post(url + "/game", headers=headers, json={"opponent": "nobody"}).status_code == 422
    assert client.post(url + "/decide", json={"index": 0}).status_code == 422


def test_edit_removes_a_card_with_its_legal_actions() -> None:
    item = _captured()
    observation, raw = edit_decision(item["observation"], item["decision"], {"remove": ["b1"], "life": {OPPONENT: 7}})
    assert [c["instanceId"] for c in observation["players"][0]["hand"]] == ["g1"]
    assert observation["players"][1]["life"] == 7
    assert [o["id"] for o in raw["options"]] == ["cast-giant", "pass"]
    assert item["observation"]["players"][0]["hand"][1]["instanceId"] == "b1"  # the capture is unchanged

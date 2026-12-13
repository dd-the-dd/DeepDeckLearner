"""Agent Studio playbooks: config, files, overlays and the agent process loading them."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from test_agent_studio import _deck
from test_playbook import compiled

from deepdeck_examples.forge_reference import ForgeReferenceAgent
from deepdeck_examples.programmatic import load_programmatic_agent
from deepdeck_learner.agent_studio import create_agent, find_agent, update_agent
from deepdeck_learner.app import create_app
from deepdeck_learner.playbooks import agent_playbooks, save_playbook_overlay


def _agent(root, **graph):
    _deck(root)
    return create_agent(root, {"name": "Playbook Pilot", "format": "legacy", "deckVersionIds": ["deck-v1"],
                               **({"strategyGraph": graph} if graph else {})})


def _write(root, agent_id: str) -> None:
    directory, _ = find_agent(root, agent_id)
    folder = directory / "playbook"
    folder.mkdir()
    (folder / "mine__generic.json").write_text(json.dumps(compiled(None)), "utf-8")
    (folder / "mine__opp-a.json").write_text(json.dumps(compiled("opp-a")), "utf-8")


def test_v1_agents_have_no_playbook_section_until_enabled(tmp_path) -> None:
    policy = _agent(tmp_path)
    assert "playbook" not in policy["strategyGraph"]

    updated = update_agent(tmp_path, policy["id"], {"strategyGraph": {"playbook": {"enabled": True}}})

    assert updated["strategyGraph"]["playbook"]["enabled"] is True
    assert "mulligan" in updated["strategyGraph"]["playbook"]["levers"]
    with pytest.raises(ValueError):
        update_agent(tmp_path, policy["id"], {"strategyGraph": {"playbook": {"levers": ["teleport"]}}})


def test_the_agent_process_attaches_its_playbook_folder(tmp_path) -> None:
    policy = _agent(tmp_path, playbook={"enabled": True, "levers": ["targets", "choices"]})
    _write(tmp_path, policy["id"])
    directory, _ = find_agent(tmp_path, policy["id"])

    agent, _ = load_programmatic_agent(directory)

    assert isinstance(agent, ForgeReferenceAgent)
    assert agent._playbook is not None and set(agent._playbook.decks) == {"mine"}
    assert agent._playbook.levers == {"targets", "choices"}

    disabled = _agent(tmp_path)
    plain, _ = load_programmatic_agent(find_agent(tmp_path, disabled["id"])[0])
    assert isinstance(plain, ForgeReferenceAgent) and plain._playbook is None


def test_playbook_view_and_overlays(tmp_path) -> None:
    policy = _agent(tmp_path)
    _write(tmp_path, policy["id"])

    view = agent_playbooks(tmp_path, policy["id"])
    assert {item["opponent"]["id"] if item["opponent"] else None for item in view["items"]} == {None, "opp-a"}
    assert all(item["stale"] for item in view["items"])  # compiled with test code versions

    view = save_playbook_overlay(tmp_path, policy["id"], {"entry": "opp-a",
                                                          "overlay": {"targets": {"Payoff": {"threat": 0.5}}}})
    assert view["overlays"]["opp-a"]["targets"]["Payoff"]["threat"] == 0.5
    view = save_playbook_overlay(tmp_path, policy["id"], {"entry": "opp-a", "overlay": {}})
    assert view["overlays"] == {}
    with pytest.raises(ValueError):
        save_playbook_overlay(tmp_path, policy["id"], {"entry": "opp-a", "overlay": {"weights": {"x": 9}}})


def test_playbook_routes(tmp_path) -> None:
    policy = _agent(tmp_path)
    _write(tmp_path, policy["id"])
    client = TestClient(create_app(tmp_path))
    url = f"/api/v1/agent-studio/agents/{policy['id']}/playbook"
    headers = {"X-DeepDeck-Token": client.get("/api/v1/session").json()["token"]}

    assert len(client.get(url).json()["items"]) == 2
    assert client.get("/api/v1/agent-studio/agents/programmatic-000000000000/playbook").status_code == 404
    overlay = {"entry": "*", "overlay": {"levers": {"mulligan": False}}}
    assert client.put(url + "/overlays", json=overlay).status_code == 403
    saved = client.put(url + "/overlays", headers=headers, json=overlay)
    assert saved.status_code == 200 and saved.json()["overlays"]["*"]["levers"] == {"mulligan": False}
    bad = client.post(url + "/compile", headers=headers, json={"opponents": "x"})
    assert bad.status_code == 422

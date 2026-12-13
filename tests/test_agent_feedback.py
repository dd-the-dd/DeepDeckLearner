from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from deepdeck_learner import agent_feedback
from deepdeck_learner.agent_feedback import compile_oracle_text, explain_agent_decisions
from deepdeck_learner.agent_studio import SCHEMA_VERSION

AGENT = "programmatic-0123456789ab"


def _agent(root: Path) -> Path:
    directory = root / ".deepdeck" / "agents" / AGENT
    (directory / "replays").mkdir(parents=True)
    (directory / "agent.json").write_text(
        json.dumps({"id": AGENT, "schemaVersion": SCHEMA_VERSION}), encoding="utf-8"
    )
    return directory


def test_explains_recorded_card_choices_with_their_roles(tmp_path: Path) -> None:
    directory = _agent(tmp_path)
    frame = {
        "state": {
            "turnNumber": 3,
            "players": [{"id": "p1", "library": [{"instanceId": "c1", "name": "Griselbrand"}]}],
        },
        "decision": {
            "id": "resolution:stack:5:effect0:surveilGraveyardCards",
            "kind": "resolutionChoice",
            "playerId": "p1",
        },
        "selectedAction": {"cardInstanceIds": ["c1"]},
        "strategy": {
            "kind": "resolutionChoice",
            "valueModel": "equity/v1",
            "appliedCardRoles": ["reanimator-targets"],
        },
    }
    other = {
        **frame,
        "decision": {"id": "priority:1", "kind": "priority", "playerId": "p1"},
        "selectedAction": {"label": "Pass"},
    }
    (directory / "replays" / "batch-1.json").write_text(
        json.dumps({"frames": [other, frame]}), encoding="utf-8"
    )

    result = explain_agent_decisions(tmp_path, AGENT, contains="surveil")

    assert [item["chosenCards"] for item in result["decisions"]] == [["Griselbrand"]]
    assert result["decisions"][0]["explanation"]["appliedCardRoles"] == ["reanimator-targets"]
    assert (
        explain_agent_decisions(tmp_path, AGENT, decision_kinds=["priority"])["decisions"][0][
            "chose"
        ]
        == "Pass"
    )


def test_compiles_oracle_text_into_role_ready_pieces(monkeypatch: pytest.MonkeyPatch) -> None:
    condition = {
        "kind": "compare",
        "left": {
            "kind": "countDistinctCardTypes",
            "zone": {
                "kind": "graveyard",
                "player": {"kind": "controllerOf", "object": {"kind": "self"}},
            },
        },
        "operator": ">=",
        "right": {"kind": "integer", "value": 4},
    }
    unsupported = {
        "kind": "compare",
        "left": {"kind": "kickCount"},
        "operator": ">=",
        "right": {"kind": "integer", "value": 1},
    }
    payload = {
        "status": "supported",
        "rules": [{"kind": "staticAbility", "condition": condition}, {"condition": unsupported}],
    }
    seen: dict[str, object] = {}

    def fake_urlopen(request, timeout):  # type: ignore[no-untyped-def]
        seen["url"] = request.full_url
        seen["body"] = json.loads(request.data)
        return io.BytesIO(json.dumps(payload).encode())

    monkeypatch.setattr(agent_feedback.urllib.request, "urlopen", fake_urlopen)

    result = compile_oracle_text(
        "http://127.0.0.1:8787/",
        "As long as there are four or more card types among cards in your graveyard, this creature gets +1/+1.",
    )

    assert seen["url"] == "http://127.0.0.1:8787/oracle/rules"
    assert [item["usableAsWhen"] for item in result["conditions"]] == [True, False]
    with pytest.raises(ValueError):
        compile_oracle_text("http://127.0.0.1:8787", " ")


def test_names_hidden_library_choices_from_the_recorded_candidates(tmp_path: Path) -> None:
    directory = _agent(tmp_path)
    frame = {
        "state": {"turnNumber": 2, "players": [{"id": "p1", "library": []}]},
        "decision": {"id": "resolution:stack:3:searchedCards", "kind": "resolutionChoice"},
        "selectedAction": {"cardInstanceIds": ["hidden-7"]},
        "strategy": {
            "valueModel": "equity/v1",
            "candidates": [
                {"name": "Polluted Delta", "selected": False, "hand": 0.1},
                {"name": "Volcanic Island", "selected": True, "hand": 0.3},
            ],
        },
    }
    (directory / "replays" / "batch-2.json").write_text(
        json.dumps({"frames": [frame]}), encoding="utf-8"
    )

    result = explain_agent_decisions(tmp_path, AGENT, contains="volcanic")

    assert result["decisions"][0]["chosenCards"] == ["Volcanic Island"]
    assert result["decisions"][0]["explanation"]["candidates"][1]["hand"] == 0.3

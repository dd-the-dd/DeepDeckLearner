"""The targets of triggered abilities: real decisions from recorded games, read from the Engine IR."""

from __future__ import annotations

import asyncio
import copy
import json
from pathlib import Path
from typing import Any

import pytest
from deepdeck_agent import Decision, Game

from deepdeck_examples.forge_reference import ForgeReferenceAgent
from deepdeck_examples.net_adversary import AdversarialPlannerAgent, _names

RECORDED = json.loads(
    (Path(__file__).parent / "fixtures" / "trigger_target_decisions.json").read_text(encoding="utf8")
)


def _card(raw: dict[str, Any]) -> dict[str, Any]:
    definition = {"id": raw["card"], **RECORDED["cards"][raw["card"]]}
    return {**{k: v for k, v in raw.items() if k != "card"}, "definition": definition}


def _decision(name: str, *, rule_on_stack: bool = True, **changes: Any) -> Decision:
    """The recorded decision `name`; `changes` replaces its keys."""
    saved = {**copy.deepcopy(RECORDED["decisions"][name]), **changes}
    stack = {**saved["stack"], "card": _card(saved["stack"]["card"]), "abilityKind": "triggeredAbility"}
    if not rule_on_stack:
        del stack["abilityRule"]
    players = [
        {
            **player,
            "hand": [{"instanceId": f"{player['id']}:hand:{n}"} for n in range(player["hand"])],
            "battlefield": [_card(card) for card in player["battlefield"]],
            "graveyard": [_card(card) for card in player["graveyard"]],
        }
        for player in saved["players"]
    ]
    state = {
        "turnNumber": saved["turnNumber"],
        "activePlayer": saved["activePlayer"],
        "step": saved["step"],
        "players": players,
        "stack": [stack],
        "combat": {"attackers": [{"attackerId": i} for i in saved["attackers"]], "blockers": []},
    }
    request = f"triggerTargets:{stack['id']}"
    raw = {
        "id": request,
        "kind": "resolutionChoice",
        "playerId": saved["playerId"],
        "sourceCard": stack["card"],
        "options": [
            {"id": f"{request}:{n}", "kind": "chooseResolution", "cardInstanceId": stack["card"]["instanceId"],
             "label": f"Choose targets for {stack['card']['definition']['name']}", "decisions": decisions}
            for n, decisions in enumerate(saved["options"])
        ],
    }
    return Decision(request, saved["playerId"], raw, Game(state, saved["playerId"]))


def _chosen(decision: Decision, action_id: str | None) -> list[str]:
    """What the chosen option targets, by side and name."""
    action = decision.action(action_id) if hasattr(decision, "action") else None
    action = action or next(a for a in decision.actions if a.id == action_id)
    found = []
    for key, values in action.raw["decisions"].items():
        for value in values if ":division" not in key else []:
            if "player" in value:
                found.append("me" if value["player"]["playerId"] == decision.player_id else "opponent")
                continue
            card = decision.game.card(value["permanent"]["instanceId"])
            assert card is not None
            found.append(("my " if card.controller == decision.player_id else "their ") + card.name)
    return found


def _play(decision: Decision, agent: Any = None) -> list[str]:
    response = asyncio.run((agent or ForgeReferenceAgent()).make_decision(decision))
    return _chosen(decision, response.action_id)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        # exiled and returned without its warp: it stays, draws again, and Phelia grows
        ("phelia_warped", ["my Quantum Riddler"]),
        ("phelia_opposing_blocker", ["their Cecil, Dark Knight"]),
        ("solitude", ["their Ocelot Pride"]),
        ("fury", ["their Ignoble Hierarch"]),
        ("bowmasters_kill", ["their Goblin Welder"]),
        # no creature of theirs dies to 1 damage: their face, never ours
        ("bowmasters_face", ["opponent"]),
        # two +1/+1 counters, the opponent's creature listed first
        ("forge_counters", ["my Caves of Chaos Adventurer"]),
        ("bojuka_bog", ["opponent"]),
    ],
)
def test_a_recorded_trigger_aims_where_its_effect_is_worth_the_most(name: str, expected: list[str]) -> None:
    assert _play(_decision(name)) == expected


def test_no_target_is_chosen_when_every_target_is_worse_than_nothing() -> None:
    decision, agent = _decision("phelia_nothing_useful"), ForgeReferenceAgent()
    assert _play(decision, agent) == []
    # a reading of the ability, not the first option by default: the Regent would lose its counters
    explanation = agent.last_decision_explanation or {}
    assert explanation["lever"] == "triggerTargets"
    scores = explanation["scores"]
    assert isinstance(scores, dict) and scores[decision.actions[1].id] < 0


def test_the_rule_is_found_on_the_source_when_the_stack_does_not_show_it() -> None:
    assert _play(_decision("phelia_warped", rule_on_stack=False)) == ["my Quantum Riddler"]


def _with_their_creature(card: dict[str, Any]) -> list[str]:
    """Phelia attacks into one opposing creature, `card`, the only other permanent."""
    saved = copy.deepcopy(RECORDED["decisions"]["phelia_opposing_blocker"])
    target = saved["options"][1]["targetPermanent"][0]["permanent"]["instanceId"]
    decision = _decision("phelia_opposing_blocker")
    for player in decision.game.raw["players"]:
        for permanent in player["battlefield"]:
            if permanent["instanceId"] == target:
                permanent.pop("counters", None)
                permanent.update({k: v for k, v in card.items() if k != "definition"})
                permanent["definition"] = {**permanent["definition"], **card["definition"]}
    return _play(decision)


def test_a_flicker_does_not_trigger_an_opposing_enter_ability_again() -> None:
    draws = RECORDED["cards"]["Quantum Riddler"]
    assert _with_their_creature({"definition": draws}) == []
    # the same creature without its enter trigger only loses a block
    vanilla = {**draws, "rules": []}
    assert _with_their_creature({"definition": vanilla}) == ["their Quantum Riddler"]


def test_an_opposing_token_does_not_return() -> None:
    draws = {**RECORDED["cards"]["Quantum Riddler"], "isToken": True}
    assert _with_their_creature({"definition": draws, "tapped": True}) == ["their Quantum Riddler"]


def test_the_plan_of_the_net_still_aims_first() -> None:
    """Playbook v3 to v5 ask Playbook v2 only when their plan names no target."""
    agent = AdversarialPlannerAgent(ForgeReferenceAgent())
    assert _play(_decision("phelia_warped"), agent) == ["my Quantum Riddler"]
    agent = AdversarialPlannerAgent(ForgeReferenceAgent())
    agent._trigger_aims = [(_names("Phelia, Exuberant Shepherd"), "Broadside Bombardiers", True, None)]
    assert _play(_decision("phelia_warped"), agent) == ["their Broadside Bombardiers"]

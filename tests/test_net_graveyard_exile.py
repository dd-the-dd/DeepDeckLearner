"""A whole graveyard exiled: the cost used to be paid and the graveyard left as it was."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
MINE = {"kind": "controllerOf", "object": SELF}
BOG = {"name": "Bog", "typeLine": "Basic Land — Swamp", "manaCost": "", "rules": []}
BEAR = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2", "toughness": "2", "rules": []}


def _exiles(players: dict[str, Any], where: Any = None) -> dict[str, Any]:
    return {"kind": "moveCards", "cards": {"kind": "cardsInZone", "where": where,
                                           "zone": {"kind": "graveyard", "players": players}},
            "to": {"kind": "exile", "player": {"kind": "ownerOf", "object": {"kind": "candidate"}}}}


def _relic(effect: dict[str, Any], *decisions: dict[str, Any]) -> dict[str, Any]:
    return {"name": "Relic", "typeLine": "Artifact", "manaCost": "{1}", "rules": [
        {"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF},
                                                               {"kind": "sacrificePermanent", "permanent": SELF}],
         "declaration": {"kind": "castingDeclaration", "decisions": list(decisions)}, "effects": [effect]}]}


def _after(relic: dict[str, Any]) -> list[dict[str, float]]:
    """The markings after each way to use it, with two cards in each graveyard."""
    net = build_petri_net([relic] * 4 + [BEAR] * 4 + [BOG] * 12, [BEAR] * 8 + [BOG] * 12)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Relic": 1, "perms:me": 1, "artifacts:me": 1})
    for side in ("me", "opponent"):
        marking.update({f"gy:{side}": 2, f"gy:{side}:Bear": 1, f"gy:{side}:Bog": 1})
    uses = [t for t in net.transitions.values() if t.kind == "activate" and t.card == "Relic" and net.enabled(marking, t)]
    assert uses
    return [net.fire(marking, t) for t in uses]


def _left(marking: dict[str, float], side: str) -> tuple[float, float, float]:
    return marking.get(f"gy:{side}", 0), marking.get(f"gy:{side}:Bear", 0), marking.get(f"gy:{side}:Bog", 0)  # (an empty place is left out)


def test_my_opponent_s_graveyard_is_emptied_and_mine_is_not() -> None:
    for after in _after(_relic(_exiles({"kind": "opponentsOf", "player": MINE}))):
        assert _left(after, "opponent") == (0, 0, 0) and after["exile:opponent"] == 2
        assert _left(after, "me")[1:] == (1, 1) and after["gy:me"] == 3  # (the Relic sacrificed joins it)


def test_each_graveyard_is_emptied() -> None:
    for after in _after(_relic(_exiles({"kind": "eachPlayer"}))):
        assert _left(after, "opponent") == (0, 0, 0) and _left(after, "me")[1:] == (0, 0)


def test_a_chosen_player_s_graveyard_is_emptied() -> None:
    target = {"kind": "chooseTargets", "id": "targetPlayer", "minimum": 1, "maximum": 1, "candidates": {"kind": "players"}}
    emptied = [[side for side in ("me", "opponent") if not after.get(f"gy:{side}:Bear")]
               for after in _after(_relic(_exiles({"kind": "chosenTarget", "id": "targetPlayer"}), target))]
    assert ["opponent"] in emptied and all(len(sides) == 1 for sides in emptied)


@pytest.mark.parametrize("where", [{"kind": "cardTypeContains", "value": "Creature"}])
def test_a_filtered_exile_is_not_read_as_the_whole_graveyard(where: dict[str, Any]) -> None:
    assert all(after["gy:opponent:Bog"] == 1 for after in _after(_relic(_exiles({"kind": "eachPlayer"}, where))))

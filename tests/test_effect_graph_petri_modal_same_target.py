"""A choose-one spell whose two modes may target the same creature ("destroy target creature
with mana value 3 or less" / "return target creature to its owner's hand"): a move for each
mode, from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
SMALL = {"kind": "and", "operands": [CREATURE, {"kind": "compare", "operator": "<=", "right": {"kind": "integer", "value": 3},
                                                "left": {"kind": "manaValueOf", "object": {"kind": "candidate"}}}]}


def chosen(mode: str) -> dict[str, Any]:
    return {"kind": "selectionContains", "selection": {"kind": "decisionResult", "decisionId": "modes"}, "value": mode}


SCORN: dict[str, Any] = {"name": "Scorn", "typeLine": "Instant", "manaCost": "{1}", "rules": [{
    "kind": "spellAbility", "source": {"kind": "self"},
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseModes", "id": "modes", "minimum": 1, "maximum": {"kind": "integer", "value": 1},
         "options": ["mode1", "mode2"]},
        {"kind": "chooseTargets", "id": "mode1:target", "minimum": 1, "maximum": 1, "condition": chosen("mode1"),
         "candidates": {"kind": "permanents", "where": SMALL}},
        {"kind": "chooseTargets", "id": "mode2:target", "minimum": 1, "maximum": 1, "condition": chosen("mode2"),
         "candidates": {"kind": "permanents", "where": CREATURE}}]},
    "effects": [
        {"kind": "conditional", "condition": chosen("mode1"),
         "then": [{"kind": "destroyPermanent", "permanent": {"kind": "chosenTarget", "id": "mode1:target"}}]},
        {"kind": "conditional", "condition": chosen("mode2"),
         "then": [{"kind": "returnToOwnersHand", "object": {"kind": "chosenTarget", "id": "mode2:target"}}]}]}]}


def creature(name: str, cost: str) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Elf", "manaCost": cost, "power": "2", "toughness": "2", "rules": []}


def _cast(move: str) -> dict[str, float]:
    net = build_petri_net([SCORN] * 10, [creature("Elf", "{1}{G}")] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Scorn": 1, "mana:me": 1, "mana:me:C": 1,
                    "bf:opponent:Elf": 1, "creatures:opponent": 1, "perms:opponent": 1})
    return net.settle(net.fire(marking, move))


def test_each_mode_on_the_same_creature_is_a_move() -> None:
    destroyed, returned = _cast("cast:me:Scorn@Elf"), _cast("cast:me:Scorn@Elf#mode2")
    assert destroyed.get("gy:opponent:Elf") == 1 and not destroyed.get("hand:opponent:Elf")
    assert returned.get("hand:opponent:Elf") == 1 and not returned.get("gy:opponent:Elf")
    assert not destroyed.get("bf:opponent:Elf") and not returned.get("bf:opponent:Elf")


def test_a_creature_only_one_mode_accepts_has_one_move() -> None:
    net = build_petri_net([SCORN] * 10, [creature("Giant", "{4}{G}")] * 10)
    moves = sorted(tid for tid in net.transitions if tid.startswith("cast:me:Scorn@Giant") and ":" not in tid[13:])
    assert moves == ["cast:me:Scorn@Giant"]

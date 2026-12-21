"""'Up to N target creatures': single targets, pairs of the opponent's creatures, and no target."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}


def _bounce(name: str, minimum: int, maximum: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Instant", "manaCost": "{U}", "rules": [{
        "kind": "spellAbility", "source": SELF,
        "declaration": {"kind": "castingDeclaration", "decisions": [{
            "id": "targetPermanent", "kind": "chooseTargets", "minimum": minimum, "maximum": maximum,
            "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
        "effects": [{"kind": "returnToOwnersHand", "object": {"id": "targetPermanent", "kind": "chosenTargets"}}]}]}


def _creature(name: str) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Beast", "manaCost": "{2}", "power": "2", "toughness": "2",
            "rules": []}


WAVE = _bounce("Wave", 0, 2)
BEAR, ELK = _creature("Bear"), _creature("Elk")


def _cast(net: Any, move: str, theirs: dict[str, float]) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Wave": 1, "mana:me": 1, "mana:me:U": 1, **theirs,
                    "creatures:opponent": sum(theirs.values()), "perms:opponent": sum(theirs.values())})
    return net.settle(net.fire(net.settle(marking), move))


def test_up_to_two_targets_takes_two_creatures_at_once() -> None:
    net = build_petri_net([WAVE] * 20, [BEAR] * 10 + [ELK] * 10)
    after = _cast(net, "cast:me:Wave@Bear+Elk", {"bf:opponent:Bear": 1, "bf:opponent:Elk": 1})
    assert not after.get("bf:opponent:Bear") and not after.get("bf:opponent:Elk")
    assert after.get("hand:opponent") == 2 and not after.get("creatures:opponent")


def test_two_of_one_kind_need_two_of_them() -> None:
    net = build_petri_net([WAVE] * 20, [BEAR] * 20)
    pair = net.transitions["cast:me:Wave@Bear+Bear"]
    assert dict(pair.inputs)["bf:opponent:Bear"].constant() == 2
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Wave": 1, "mana:me": 1, "mana:me:U": 1, "bf:opponent:Bear": 1,
                    "creatures:opponent": 1, "perms:opponent": 1})
    assert "cast:me:Wave@Bear" in {t.id for t in net.enabled_transitions(net.settle(marking))}
    assert pair.id not in {t.id for t in net.enabled_transitions(net.settle(marking))}


def test_a_spell_that_may_target_nothing_keeps_its_untargeted_move() -> None:
    net = build_petri_net([WAVE] * 20, [BEAR] * 20)
    assert "cast:me:Wave" in net.transitions and "cast:me:Wave@Bear" in net.transitions


def test_one_target_only_makes_no_pairs() -> None:
    net = build_petri_net([_bounce("Wave", 1, 1)] * 20, [BEAR] * 10 + [ELK] * 10)
    assert not [t for t in net.transitions if "+" in t.split("@", 1)[-1] and t.startswith("cast:me:Wave@")]


def test_the_opponents_spell_of_more_than_two_targets_is_marked() -> None:
    net = build_petri_net([BEAR] * 20, [_bounce("Tide", 0, 3)] * 20)
    pairs = [t for tid, t in net.transitions.items() if tid.startswith("cast:opponent:Tide@") and "+" in tid]
    assert pairs and all(any(p == "approxTargets" for p, _ in t.outputs) for t in pairs)
    mine = build_petri_net([_bounce("Tide", 0, 3)] * 20, [BEAR] * 20)
    assert not any(p == "approxTargets" for t in mine.transitions.values() for p, _ in t.outputs)

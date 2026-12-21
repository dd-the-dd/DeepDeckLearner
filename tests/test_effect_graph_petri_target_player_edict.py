"""A spell's "target player sacrifices a creature" (CR 701.21a), aimed at either player, from
hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
AIMED = {"kind": "chosenTarget", "id": "targetPlayer"}


def edict(players: dict[str, Any]) -> dict[str, Any]:
    return {"name": "Edict", "typeLine": "Sorcery", "manaCost": "{1}{B}", "rules": [{
        "kind": "spellAbility", "source": {"kind": "self"},
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "targetPlayer", "minimum": 1, "maximum": 1, "candidates": players}]},
        "effects": [
            {"kind": "chooseCards", "id": "effect0:decision", "player": AIMED, "count": {"kind": "integer", "value": 1},
             "from": {"kind": "eachPermanent", "player": AIMED, "where": CREATURE}},
            {"kind": "sacrificePermanents", "player": AIMED,
             "objects": {"kind": "decisionResult", "decisionId": "effect0:decision"}}]}]}


def creature(name: str, power: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Beast", "manaCost": "{2}", "power": str(power),
            "toughness": str(power), "rules": []}


SWAMP = {"name": "Swamp", "typeLine": "Basic Land — Swamp", "manaCost": "", "rules": [
    {"kind": "activatedAbility", "source": {"kind": "self"}, "costs": [{"kind": "tapSelf"}],
     "effects": [{"kind": "addMana", "mana": {"kind": "fixed", "colors": ["B"], "amount": 1}}]}]}


def _ready(net: Any) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Edict": 1, "mana:me": 2, "mana:me:B": 2,
                    "bf:me:Wolf": 1, "creatures:me": 1, "perms:me": 1,
                    "bf:opponent:Bear": 1, "bf:opponent:Ox": 1, "creatures:opponent": 2, "perms:opponent": 2})
    return marking


def test_aimed_at_the_opponent_they_sacrifice_one_of_theirs() -> None:
    net = build_petri_net([edict({"kind": "players"}), creature("Wolf", 3), SWAMP], [creature("Bear", 2), creature("Ox", 4)])
    owed = net.settle(net.fire(_ready(net), "cast:me:Edict>opponent"))
    assert owed.get("edict:opponent") == 1 and owed.get("creatures:opponent") == 2  # theirs to choose
    after = net.settle(net.fire(owed, "edict:opponent:Ox"))
    assert after.get("creatures:opponent") == 1 and after.get("gy:opponent") == 1
    assert after.get("bf:opponent:Bear") == 1 and not after.get("bf:opponent:Ox")
    assert after.get("bf:me:Wolf") == 1 and not after.get("edict:opponent")


def test_aimed_at_its_controller_they_sacrifice_one_of_their_own() -> None:
    net = build_petri_net([edict({"kind": "players"}), creature("Wolf", 3), SWAMP], [creature("Bear", 2)])
    after = net.settle(net.fire(_ready(net), "cast:me:Edict>me~Wolf"))
    assert not after.get("bf:me:Wolf") and after.get("gy:me:Wolf") == 1 and not after.get("creatures:me")
    assert after.get("bf:opponent:Bear") == 1


def test_target_opponent_has_no_variant_on_its_controller() -> None:
    net = build_petri_net([edict({"kind": "players", "where": {"kind": "isOpponentOf"}}), creature("Wolf", 3), SWAMP],
                          [creature("Bear", 2)])
    assert "cast:me:Edict>opponent" in net.transitions
    assert not any(tid.startswith("cast:me:Edict>me") for tid in net.transitions)


WALL: dict[str, Any] = {"name": "Wall", "typeLine": "Creature — Wall", "manaCost": "{1}", "power": "0",
                        "toughness": "4", "rules": []}


def test_the_search_covers_every_creature_the_opponent_may_sacrifice() -> None:
    """At 3 life with an untapped Wall and a tapped Ogre, the opponent gives up the Ogre and blocks
    my Wolf with the Wall: an edict then an attack is no win (their weakest, the Wall, would be)."""
    from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Landmarks, Node

    net = build_petri_net([edict({"kind": "players"}), creature("Wolf", 3), SWAMP], [WALL, creature("Ogre", 3)])
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Edict": 1, "mana:me": 2, "mana:me:B": 2, "attacks:me": 1,
                    "bf:me:Wolf": 1, "creatures:me": 1, "perms:me": 1, "startLife:opponent": 3,
                    "bf:opponent:Wall": 1, "tapped:opponent:Ogre": 1, "creatures:opponent": 2, "perms:opponent": 2})
    search = AndOrSearch(net, "me")
    owed = net.settle(net.fire(net.settle(marking), "cast:me:Edict>opponent"))
    answers = search.their_children(Node(owed, mine=False), Landmarks(), frozenset())
    assert sorted(steps[0].transition for steps, _ in answers) == ["edict:opponent:Ogre@tapped", "edict:opponent:Wall"]
    assert search.prove(net.settle(marking), max_nodes=5000, max_seconds=20).status != "proven"
    marking.update({"tapped:opponent:Ogre": 0, "gy:opponent": 1, "creatures:opponent": 1, "perms:opponent": 1})
    assert search.prove(net.settle(marking), max_nodes=5000, max_seconds=20).status == "proven"  # the Wall alone


def test_any_choice_a_move_of_mine_leaves_the_opponent_is_theirs_an_and_node() -> None:
    """A pick the opponent owes (provenance `owes`: its place), not only an edict's sacrifice:
    every one they may make answers, and the search covers each."""
    from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Landmarks, Node
    from deepdeck_examples.effect_graph.petri import Transition, const

    net = build_petri_net([creature("Wolf", 3), SWAMP], [WALL, creature("Ogre", 3)])
    owed = "owed:opponent:pick"
    net.place(owed, "rule", "opponent")
    for kind in ("Wall", "Ogre"):
        net.add(Transition(f"pick:opponent:{kind}", "trigger", "opponent", kind, f"they give up {kind}",
                           inputs=[(owed, const(1)), (f"bf:opponent:{kind}", const(1)),
                                   ("creatures:opponent", const(1)), ("perms:opponent", const(1))],
                           outputs=[("gy:opponent", const(1))], provenance={"card": kind, "owes": owed}))
    marking = initial_marking(net, active="me", step="main1")
    marking.update({owed: 1, "bf:me:Wolf": 1, "creatures:me": 1, "perms:me": 1, "bf:opponent:Wall": 1,
                    "bf:opponent:Ogre": 1, "creatures:opponent": 2, "perms:opponent": 2})
    search = AndOrSearch(net, "me")
    answers = search.their_children(Node(net.settle(marking), mine=False), Landmarks(), frozenset())
    assert sorted(steps[0].transition for steps, _ in answers) == ["pick:opponent:Ogre", "pick:opponent:Wall"]

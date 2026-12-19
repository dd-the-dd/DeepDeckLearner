"""A permanent of mine chosen as an effect resolves and returned to hand, read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
MARSH: dict[str, Any] = {"name": "Marsh", "typeLine": "Basic Land — Swamp", "manaCost": "", "rules": [
    {"kind": "manaAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF}],
     "effects": [{"kind": "addMana", "mana": "{B}"}]}]}
HERON: dict[str, Any] = {  # when this enters, return a permanent you control to its owner's hand
    "name": "Heron", "typeLine": "Creature — Bird", "manaCost": "{W}", "power": "2", "toughness": "2",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "effects": [{"kind": "choosePermanents", "id": "chosen", "player": CONTROLLER,
                            "minimum": {"kind": "integer", "value": 1}, "maximum": {"kind": "integer", "value": 1},
                            "candidates": {"kind": "permanents", "controller": CONTROLLER, "where": None}},
                           {"kind": "returnToOwnersHand", "object": {"kind": "decisionResult", "decisionId": "chosen"}}]}],
}


def test_a_permanent_of_mine_chosen_as_it_resolves_may_be_a_land_returned_to_hand() -> None:
    net = build_petri_net([HERON] * 10 + [MARSH] * 5 + [BEAR] * 5, [BEAR] * 20)
    heron = [t for t in net.transitions.values() if t.id.startswith("cast:me:Heron")]
    assert not any(t.provenance.get("target") and "opponent" in str(t.inputs) for t in heron)
    assert any(t.provenance.get("target") == "Bear" for t in heron)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"tapped:me:Marsh": 1, "lands:me": 1, "perms:me": 1, "hand:me": 1, "hand:me:Heron": 1,
                    "mana:me": 1, "mana:me:W": 1})
    marking = net.settle(net.fire(marking, "cast:me:Heron@Marsh@tapped:mine"))
    assert marking["hand:me:Marsh"] == 1 and marking["hand:me"] == 1 and not marking.get("lands:me")
    assert marking["new:me:Heron"] == 1

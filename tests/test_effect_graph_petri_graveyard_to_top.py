""""When this creature dies, put target creature card from your graveyard on top of your
library", from hand-built Engine IR: each creature a cost sacrifices fires its own trigger, and
the card put on top is the next one drawn."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
THUG: dict[str, Any] = {
    "name": "Thug", "typeLine": "Creature — Human Warrior", "manaCost": "{1}{B}", "power": "1", "toughness": "1",
    "rules": [{
        "kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentDied", "object": SELF},
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "card", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "cards", "where": {"kind": "cardTypeContains", "value": "Creature"},
                            "zone": {"kind": "graveyard", "player": YOU}}}]},
        "effects": [{"kind": "moveCards", "cards": {"kind": "chosenTargets", "id": "card"},
                     "to": {"kind": "library", "player": YOU, "position": "top"}}]}]}
PRIEST: dict[str, Any] = {  # {T}, sacrifice two other creatures: draw a card
    "name": "Priest", "typeLine": "Creature — Human Cleric", "manaCost": "{B}", "power": "1", "toughness": "2",
    "rules": [{
        "kind": "activatedAbility", "source": SELF,
        "costs": [{"kind": "tap", "object": SELF},
                  {"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "costPermanent:0"}},
                  {"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "costPermanent:1"}}],
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseObjects", "id": "costPermanent", "quantity": {"kind": "exactly", "value": {"kind": "integer", "value": 2}},
             "candidates": {"kind": "permanents", "controller": YOU, "excludeSource": True,
                            "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
        "effects": [{"kind": "drawCards", "count": {"kind": "integer", "value": 1}, "player": YOU}]}]}
WOLF: dict[str, Any] = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{2}{G}", "power": "3",
                        "toughness": "3", "rules": []}


def _net() -> Any:
    return build_petri_net([PRIEST] * 4 + [THUG] * 16, [WOLF] * 20)


def test_each_creature_a_cost_sacrifices_fires_its_own_dies_trigger() -> None:
    net = _net()
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Priest": 1, "bf:me:Thug": 2, "creatures:me": 3, "perms:me": 3, "lib:me": 10,
                    "lib:me:Thug": 5, "lib:me:Priest": 2})
    move = next(t for t in net.transitions if t.startswith("act:me:Priest:0") and t.endswith("~Thug~Thug"))
    after = net.settle(net.fire(marking, move))
    assert after["trig:me:Thug:0"] == 2 and after["gy:me:Thug"] == 2


def test_the_card_put_on_top_is_drawn_next() -> None:
    net = _net()
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"trig:me:Thug:0": 1, "gy:me": 1, "gy:me:Thug": 1, "lib:me": 10, "lib:me:Priest": 3,
                    "lib:me:Thug": 7, "top:me:1:Priest": 1, "known:me": 1})
    topped = net.fire(marking, "trigger:me:Thug:0:Thug")
    assert topped["top:me:1:Thug"] == 1 and topped["top:me:2:Priest"] == 1 and topped["known:me"] == 2
    assert topped["lib:me"] == 11 and not topped.get("gy:me:Thug")
    drawn = net.fire({**topped, "drawReq:me": 1}, "draw:me:Thug@top")
    assert drawn["hand:me:Thug"] == 1 and drawn["top:me:1:Priest"] == 1 and drawn["known:me"] == 1

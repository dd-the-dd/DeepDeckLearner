"""Devotion (CR 700.5) from hand-built Engine IR: "add X mana of any one colour, where X is
your devotion to that colour", and "each opponent loses X life, where X is your devotion to
black; you gain life equal to the life lost", counting the creature as it enters."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
LOTUS: dict[str, Any] = {
    "name": "Lotus", "typeLine": "Legendary Artifact", "manaCost": "{4}", "rules": [
        {"kind": "manaAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF}], "effects": [
            {"kind": "addMana", "player": YOU,
             "mana": {"kind": "chooseColor", "amount": {"kind": "devotionToChosenColor", "player": YOU}}}]}]}
MERCHANT: dict[str, Any] = {
    "name": "Merchant", "typeLine": "Creature — Zombie", "manaCost": "{3}{B}{B}", "power": "2", "toughness": "4",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "effects": [
                   {"kind": "bind", "id": "whereX", "value": {"kind": "devotion", "colors": ["Black"], "player": YOU}},
                   {"kind": "loseLife", "bind": "lost", "amount": {"kind": "boundValue", "id": "whereX"},
                    "player": {"kind": "opponentsOf", "player": YOU}},
                   {"kind": "gainLife", "amount": {"kind": "boundValue", "id": "lost"}, "player": YOU}]}]}
SHADE: dict[str, Any] = {"name": "Shade", "typeLine": "Creature — Shade", "manaCost": "{B/G}{B}", "power": "1",
                         "toughness": "1", "rules": []}


def _net() -> Any:
    return build_petri_net([LOTUS] * 4 + [MERCHANT] * 8 + [SHADE] * 8, [SHADE] * 20)


def test_the_lotus_adds_the_devotion_to_the_colour_chosen() -> None:
    net = _net()
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Lotus": 1, "bf:me:Shade": 2, "tapped:me:Merchant": 1})  # 2 + 2 + 2
    added = net.fire(marking, "mana:me:Lotus:0:B")
    assert added["mana:me:B"] == 6 and added["mana:me"] == 6
    assert net.fire(marking, "mana:me:Lotus:0:G")["mana:me:G"] == 2  # the hybrid symbols only


def test_the_merchant_drains_its_devotion_with_itself_counted() -> None:
    net = _net()
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Shade": 1, "hand:me": 1, "hand:me:Merchant": 1, "mana:me": 5, "mana:me:B": 5})
    entered = net.fire(marking, "cast:me:Merchant")
    assert entered["lifeLost:opponent"] == 4 and entered["lifeGained:me"] == 4  # Shade 2, Merchant 2

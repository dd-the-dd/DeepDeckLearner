"""An Aura whose controller gains as much life as the creature it enchants deals, read from
hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.comparator import view
from deepdeck_examples.effect_graph.petri import build_petri_net, marking_from_decision

SELF = {"kind": "self"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
ENCHANTED = {"kind": "attachedPermanent", "attachment": SELF}
WOLF: dict[str, Any] = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{2}{G}", "power": "3",
                        "toughness": "3", "rules": []}
MANTLE: dict[str, Any] = {  # enchanted creature gets +1/+1; whenever it deals damage, you gain that much life
    "name": "Mantle", "typeLine": "Enchantment — Aura", "manaCost": "{G}{W}", "rules": [
        {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": CREATURE}},
        {"kind": "staticAbility", "source": SELF, "modifiers": [
            {"kind": "modifyPowerToughness", "objects": ENCHANTED,
             "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 1}}]},
        {"kind": "triggeredAbility", "source": SELF,
         "event": {"kind": "eventPattern", "lemma": "dealDamage", "source": ENCHANTED},
         "effects": [{"kind": "gainLife", "amount": {"kind": "decisionResult", "decisionId": "damageAmount"},
                      "player": {"kind": "controllerOf", "object": SELF}}]}]}


def test_the_enchanted_creature_gains_its_controller_the_damage_it_deals() -> None:
    net = build_petri_net([MANTLE] * 10 + [WOLF] * 10, [WOLF] * 20)
    info = net.kinds[("me", "Wolf+lifeOnDamage")]
    assert "lifeOnDamage" in info["keywords"]
    assert not any(p.startswith("trig:me:Mantle") for p in net.places)  # no trigger of its own
    # each combat damage step of the enchanted kind adds its damage to my life, as lifelink does
    strikes = [t for t in net.transitions.values() if t.side == "me" and "Wolf+lifeOnDamage" in t.id and
               any(p == "lifeLost:opponent" for p, _ in t.outputs)]
    assert strikes and all(any(p == "lifeGained:me" for p, _ in t.outputs) for t in strikes)
    assert "lifeOnDamage" not in net.kinds[("me", "Wolf")]["keywords"]  # not without the Aura


def test_the_reader_puts_the_enchanted_creature_in_that_kind_and_shows_no_keyword() -> None:
    net = build_petri_net([MANTLE] * 10 + [WOLF] * 10, [WOLF] * 20)
    wolf = {"instanceId": "w1", "controller": "p1", "owner": "p1", "definition": WOLF}
    mantle = {"instanceId": "a1", "controller": "p1", "owner": "p1", "attachedTo": "w1", "definition": MANTLE}
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": [wolf, mantle]},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": []}],
                   "activePlayerId": "p1", "step": "precombatMain"}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking["bf:me:Wolf+lifeOnDamage"] == 1
    assert not any("lifeOnDamage" in key for key in view(net, marking))


def test_on_the_other_sides_creature_it_is_a_line_of_its_own() -> None:
    # its controller gains what that creature deals (in a fight): not a move kept only to follow
    # the Engine, which a search for a line leaves out (`unlikely`)
    net = build_petri_net([MANTLE] * 10 + [WOLF] * 10, [WOLF] * 20)
    foreign = [t for t in net.transitions.values() if t.id.startswith("cast:me:Mantle")
               and any(p.startswith("enchants:me:Mantle:opponent:") for p, _ in t.outputs)]
    assert foreign and not any(t.provenance.get("unlikely") for t in foreign)

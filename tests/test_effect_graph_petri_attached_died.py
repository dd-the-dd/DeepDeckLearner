"""An Aura's "when enchanted creature dies, search your library for a card named ..." trigger,
read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
YOU = {"kind": "controllerOf", "object": SELF}
WOLF: dict[str, Any] = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{2}{G}", "power": "3",
                        "toughness": "3", "rules": []}
SEARCH = [{"kind": "chooseCards", "id": "found", "minimum": 0, "maximum": 1, "player": YOU,
           "candidates": {"kind": "cards", "where": {"kind": "nameEquals", "value": "Frenzy"},
                          "zone": {"kind": "library", "player": YOU}}},
          {"kind": "moveCards", "cards": {"kind": "decisionResult", "decisionId": "found"},
           "to": {"kind": "hand", "player": YOU}},
          {"kind": "shuffleZone", "zone": {"kind": "library", "player": YOU}}]
FRENZY: dict[str, Any] = {  # enchanted creature gets +2/+1; when it dies, you may search for a card named Frenzy
    "name": "Frenzy", "typeLine": "Enchantment — Aura", "manaCost": "{R}", "rules": [
        {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": CREATURE}},
        {"kind": "staticAbility", "source": SELF, "modifiers": [
            {"kind": "modifyPowerToughness", "objects": {"kind": "attachedPermanent", "attachment": SELF},
             "power": {"kind": "integer", "value": 2}, "toughness": {"kind": "integer", "value": 1}}]},
        {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "attachedPermanentDied"},
         "effects": [{"kind": "optionalEffects", "player": YOU, "effects": SEARCH}]}]}
SMITE: dict[str, Any] = {  # destroy target creature
    "name": "Smite", "typeLine": "Instant", "manaCost": "{B}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": CREATURE}}]},
               "effects": [{"kind": "destroyPermanent", "permanent": {"id": "target", "kind": "chosenTarget"}}]}]}


def test_the_creature_it_enchants_dying_lets_its_controller_search() -> None:
    net = build_petri_net([FRENZY] * 10 + [WOLF] * 10, [SMITE] * 20)
    marking = initial_marking(net, active="opponent", step="main1")
    marking.update({"bf:me:Wolf": 1, "bf:me:Frenzy": 1, "creatures:me": 1, "perms:me": 2,
                    "enchants:me:Frenzy:me:Wolf": 1, "lib:me": 1, "lib:me:Frenzy": 1, "libSeen:me": 1,
                    "hand:opponent": 1, "hand:opponent:Smite": 1, "mana:opponent": 1, "mana:opponent:B": 1,
                    "window:instant:opponent": 1})
    smite = next(t for t in net.transitions if t.startswith("cast:opponent:Smite@Wolf"))
    after = net.settle(net.fire(marking, smite))
    assert after["gy:me:Wolf"] == 1 and after["gy:me:Frenzy"] == 1 and after["trig:me:Frenzy:2"] == 1
    found = net.fire(after, "trigger:me:Frenzy:2:Frenzy")
    assert found["hand:me:Frenzy"] == 1 and not found.get("lib:me:Frenzy")
    # with no link to the kind (the Aura on another creature), its death fires nothing
    marking.update({"enchants:me:Frenzy:me:Wolf": 0})
    assert not net.settle(net.fire(marking, smite)).get("trig:me:Frenzy:2")

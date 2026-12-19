"""An Aura goes to the graveyard when the creature it enchants leaves, read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

SELF = {"kind": "self"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
WOLF: dict[str, Any] = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{2}{G}", "power": "3",
                        "toughness": "3", "rules": []}
WEIGHT: dict[str, Any] = {  # enchant creature; enchanted creature gets -1/-0
    "name": "Weight", "typeLine": "Enchantment — Aura", "manaCost": "{B}", "rules": [
        {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": CREATURE}},
        {"kind": "staticAbility", "source": SELF, "modifiers": [
            {"kind": "modifyPowerToughness", "objects": {"kind": "attachedPermanent", "attachment": SELF},
             "power": {"kind": "integer", "value": -1}, "toughness": {"kind": "integer", "value": 0}}]}]}
SMITE: dict[str, Any] = {  # destroy target creature an opponent controls
    "name": "Smite", "typeLine": "Instant", "manaCost": "{B}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1, "candidates": {
                       "kind": "permanents", "where": CREATURE,
                       "controller": {"kind": "playersExcept", "player": {"kind": "controllerOf", "object": SELF}}}}]},
               "effects": [{"kind": "destroyPermanent", "permanent": {"id": "target", "kind": "chosenTarget"}}]}]}


def _net() -> Any:
    return build_petri_net([WEIGHT] * 10 + [SMITE] * 10, [WOLF] * 20)


def _main(net: Any, **tokens: float) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Smite": 1, "mana:me": 1, "mana:me:B": 1, "bf:me:Weight": 1,
                    "perms:me": 1, "creatures:opponent": 2, "perms:opponent": 2, **tokens})
    return marking


def test_the_aura_goes_with_its_creature() -> None:
    net = _net()
    assert "enchants:me:Weight:opponent:Wolf" in net.places  # the cast on the opponent's creature
    marking = _main(net, **{"bf:opponent:Wolf": 1, "creatures:opponent": 1, "perms:opponent": 1,
                            "enchants:me:Weight:opponent:Wolf": 1})
    after = net.settle(net.fire(marking, "cast:me:Smite@Wolf"))
    assert not after.get("bf:me:Weight") and after["gy:me:Weight"] == 1 and not after.get("perms:me")
    assert not after.get("enchants:me:Weight:opponent:Wolf")


def test_with_a_creature_of_the_kind_left_the_aura_stays() -> None:
    net = _net()
    marking = _main(net, **{"bf:opponent:Wolf": 1, "tapped:opponent:Wolf": 1, "enchants:me:Weight:opponent:Wolf": 1})
    after = net.settle(net.fire(marking, "cast:me:Smite@Wolf"))
    assert after["bf:me:Weight"] == 1 and after["enchants:me:Weight:opponent:Wolf"] == 1


def test_the_reader_links_an_aura_to_its_creature() -> None:
    net = _net()
    wolf = {"instanceId": "w1", "controller": "p2", "owner": "p2", "definition": WOLF}
    weight = {"instanceId": "a1", "controller": "p1", "owner": "p1", "attachedTo": "w1", "definition": WEIGHT}
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": [weight]},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": [wolf]}],
                   "activePlayerId": "p1", "step": "precombatMain"}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking["enchants:me:Weight:opponent:Wolf"] == 1


def _keyword_aura(name: str, keyword: str) -> dict[str, Any]:  # enchant creature; enchanted creature has <keyword>
    return {"name": name, "typeLine": "Enchantment — Aura", "manaCost": "{R}", "rules": [
        {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": CREATURE}},
        {"kind": "staticAbility", "source": SELF, "modifiers": [
            {"kind": "grantKeyword", "keyword": keyword, "objects": {"kind": "attachedPermanent", "attachment": SELF}}]}]}


def test_an_aura_follows_its_creature_into_a_derived_kind() -> None:
    swift, wing = _keyword_aura("Swift", "trample"), _keyword_aura("Wing", "flying")
    net = build_petri_net([swift] * 7 + [wing] * 7 + [WOLF] * 6, [WOLF] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 2, "hand:me:Swift": 1, "hand:me:Wing": 1, "mana:me": 2, "mana:me:R": 2,
                    "bf:me:Wolf": 1, "creatures:me": 1, "perms:me": 1})
    marking = net.settle(net.fire(marking, "cast:me:Swift@Wolf"))
    assert marking["bf:me:Wolf+trample"] == 1 and marking["enchants:me:Swift:me:Wolf+trample"] == 1
    marking = net.settle(net.fire(marking, "cast:me:Wing@Wolf+trample"))
    assert marking["bf:me:Swift"] == 1 and marking["bf:me:Wing"] == 1  # neither falls
    assert marking["enchants:me:Swift:me:Wolf+trample+flying"] == 1


def test_the_reader_puts_an_enchanted_creature_in_the_aura_s_derived_kind() -> None:
    wing = _keyword_aura("Wing", "flying")
    net = build_petri_net([wing] * 10 + [WOLF] * 10, [WOLF] * 20)
    mine = {"instanceId": "w1", "controller": "p1", "owner": "p1", "definition": WOLF}
    plain = {"instanceId": "w2", "controller": "p1", "owner": "p1", "tapped": True, "definition": WOLF}
    aura = {"instanceId": "a1", "controller": "p1", "owner": "p1", "attachedTo": "w1", "definition": wing}
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": [mine, plain, aura]},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": []}],
                   "activePlayerId": "p1", "step": "precombatMain"}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking["bf:me:Wolf+flying"] == 1 and marking["enchants:me:Wing:me:Wolf+flying"] == 1
    assert not marking.get("bf:me:Wolf") and marking["tapped:me:Wolf"] == 1  # the other one stays plain


def test_an_aura_with_haste_makes_no_derived_kind() -> None:
    swift = _keyword_aura("Swift", "haste")  # on a ready creature, haste changes nothing
    net = build_petri_net([swift] * 10 + [WOLF] * 10, [WOLF] * 20)
    assert ("me", "Wolf+haste") not in net.kinds and "cast:me:Swift@Wolf" in net.transitions

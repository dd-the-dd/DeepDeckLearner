"""A creature of mine fights a creature of the opponent's, read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
WOLF: dict[str, Any] = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{2}{G}", "power": "3",
                        "toughness": "3", "rules": []}
BRAWL: dict[str, Any] = {  # target creature you control gets +1/+2 until end of turn; it fights target creature you don't control
    "name": "Brawl", "typeLine": "Sorcery", "manaCost": "{G}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "mine", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "controller": {"kind": "controllerOf", "object": SELF},
                                   "where": {"kind": "cardTypeContains", "value": "Creature"}}},
                   {"kind": "chooseTargets", "id": "theirs", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "controller": {"kind": "playersExcept", "player": {
                        "kind": "controllerOf", "object": SELF}}, "where": {"kind": "cardTypeContains",
                                                                          "value": "Creature"}}}]},
               "effects": [{"kind": "modifyPowerToughness", "object": {"kind": "chosenTarget", "id": "mine"},
                            "duration": {"kind": "untilEndOfCurrentTurn"},
                            "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 2}},
                           {"kind": "fightPermanents", "first": {"kind": "chosenTarget", "id": "mine"},
                            "second": {"kind": "chosenTarget", "id": "theirs"}}]}]}


def _ready(net: Any) -> Any:
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Bear": 1, "creatures:me": 1, "perms:me": 1, "hand:me": 1, "hand:me:Brawl": 1,
                    "mana:me": 1, "mana:me:G": 1, "bf:opponent:Wolf": 1, "creatures:opponent": 1,
                    "perms:opponent": 1})
    return marking


def test_the_pumped_creature_kills_the_other_and_survives_with_its_damage() -> None:
    net = build_petri_net([BRAWL] * 10 + [BEAR] * 10, [WOLF] * 20)
    fights = {t.id for t in net.transitions.values() if t.card == "Brawl" and t.kind == "cast"}
    assert fights == {"cast:me:Brawl@fight:Bear:Wolf"}  # one per pair; no cast without the two creatures
    marking = net.settle(net.fire(_ready(net), "cast:me:Brawl@fight:Bear:Wolf"))  # 3/4 against 3/3
    assert not marking.get("bf:opponent:Wolf") and marking["gy:opponent:Wolf"] == 1
    assert marking["bf:me:Bear"] == 1 and marking["dmg:me:Bear"] == 3
    assert marking["boostEot:me:Bear"] == 1 and marking["toughEot:me:Bear"] == 2
    assert not any(place.startswith("fought:") for place in marking)


def test_without_the_pump_both_die() -> None:
    net = build_petri_net([BRAWL] * 10 + [BEAR] * 10, [BEAR] * 20)
    marking = _ready(net)
    marking.update({"bf:opponent:Bear": 1, "bf:opponent:Wolf": 0, "dmg:me:Bear": 2, "tapped:me:Bear": 1,
                    "bf:me:Bear": 0})  # already hurt, tapped
    marking = net.settle(net.fire(marking, "cast:me:Brawl@fight:Bear:Bear"))
    assert not marking.get("tapped:me:Bear") and not marking.get("bf:opponent:Bear")
    assert marking["gy:me:Bear"] == 1 and marking["gy:opponent:Bear"] == 1


def test_no_fight_without_a_creature_of_each_kind() -> None:
    net = build_petri_net([BRAWL] * 10 + [BEAR] * 10, [WOLF] * 20)
    marking = _ready(net)
    marking["bf:opponent:Wolf"] = 0
    assert not net.enabled(marking, net.transitions["cast:me:Brawl@fight:Bear:Wolf"])


ENCHANTED = {"kind": "attachedPermanent", "attachment": SELF}
MANTLE: dict[str, Any] = {  # enchanted creature gets +1/+1; whenever it deals damage, you gain that much life
    "name": "Mantle", "typeLine": "Enchantment — Aura", "manaCost": "{G}{W}", "rules": [
        {"kind": "keywordAbility", "source": SELF,
         "ability": {"kind": "enchant", "where": {"kind": "cardTypeContains", "value": "Creature"}}},
        {"kind": "staticAbility", "source": SELF, "modifiers": [
            {"kind": "modifyPowerToughness", "objects": ENCHANTED,
             "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 1}}]},
        {"kind": "triggeredAbility", "source": SELF,
         "event": {"kind": "eventPattern", "lemma": "dealDamage", "source": ENCHANTED},
         "effects": [{"kind": "gainLife", "amount": {"kind": "decisionResult", "decisionId": "damageAmount"},
                      "player": {"kind": "controllerOf", "object": SELF}}]}]}
ADDER: dict[str, Any] = {"name": "Adder", "typeLine": "Creature — Snake", "manaCost": "{G}", "power": "1",
                         "toughness": "1", "rules": [{"kind": "keywordAbility", "ability": {"kind": "deathtouch"},
                                                      "source": SELF}]}


def test_a_deathtouch_fighter_kills_and_my_aura_on_theirs_gains_me_its_damage() -> None:
    net = build_petri_net([BRAWL] * 10 + [ADDER] * 5 + [MANTLE] * 5, [WOLF] * 20)
    marking = _ready(net)
    marking.update({"bf:me:Bear": 0, "creatures:me": 1, "bf:me:Adder": 1, "bf:me:Mantle": 1, "perms:me": 2,
                    "enchants:me:Mantle:opponent:Wolf": 1})
    plain = "cast:me:Brawl@fight:Adder:Wolf"
    assert not net.enabled(marking, net.transitions[plain])  # the only Wolf is the enchanted one
    after = net.settle(net.fire(marking, f"{plain}@Mantle"))  # 2/3 deathtouch against 3/3 enchanted
    assert after["lifeGained:me"] == 3 and after["gy:opponent:Wolf"] == 1 and after["gy:me:Adder"] == 1
    assert after["gy:me:Mantle"] == 1
    # another, plain Wolf: the fight on it gains nothing
    marking["bf:opponent:Wolf"] = 2
    after = net.settle(net.fire(marking, plain))
    assert not after.get("lifeGained:me") and after["gy:opponent:Wolf"] == 1


HERO: dict[str, Any] = {"name": "Hero", "typeLine": "Legendary Creature — Human", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
MINE = {"kind": "chosenTarget", "id": "mine"}
DUEL: dict[str, Any] = {  # if target creature you control is legendary, put a +1/+1 counter on it; it fights target creature you don't control
    "name": "Duel", "typeLine": "Instant", "manaCost": "{G}",
    "rules": [{**BRAWL["rules"][0], "effects": [
        {"kind": "conditional", "else": [],
         "condition": {"kind": "objectMatchesFilter", "object": MINE, "where": {"kind": "isLegendary"}},
         "then": [{"kind": "putCounters", "counter": "+1/+1", "count": {"kind": "integer", "value": 1}, "permanent": MINE}]},
        {"kind": "fightPermanents", "first": MINE, "second": {"kind": "chosenTarget", "id": "theirs"}}]}]}


def test_counters_on_the_fighters_target_go_on_the_fighter_when_it_meets_their_condition() -> None:
    net = build_petri_net([DUEL] * 10 + [HERO] * 5 + [BEAR] * 5, [WOLF] * 20)
    casts = {t.id: t for t in net.transitions.values() if t.card == "Duel" and t.kind == "cast"}
    for t in casts.values():
        fighter = t.provenance["fight"][0]
        on = t.provenance.get("counters")
        assert on in (None, fighter)  # counters only ever on the creature that fights
        assert (on is not None) == (fighter == "Hero")  # and only when it is legendary
    assert {t.provenance["fight"][0] for t in casts.values()} == {"Hero", "Bear"}
    marking = _ready(net)
    marking.update({"bf:me:Hero": 1, "creatures:me": 2, "perms:me": 2, "hand:me:Brawl": 0, "hand:me:Duel": 1})
    cast = net.fire(marking, "cast:me:Duel#me:Hero@fight:Hero:Wolf")
    assert cast["ctr:me:Hero"] == 1  # 3/3 with its counter
    after = net.settle(cast)
    assert after["gy:opponent:Wolf"] == 1 and after["gy:me:Hero"] == 1 and not after.get("ctr:me:Hero")

"""What stays with a creature as the same object, read from hand-built Engine IR: its marked
damage when it changes kind, the life a life cost needs, and its own conditional statics read for
whoever controls it."""

from __future__ import annotations

from typing import Any

from test_effect_graph_petri_leaves import CONTROLLER, CREATURE, TARGET, creature, spell

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    power_of,
    toughness_of,
)

SELF = {"kind": "self"}
OTHERS = {"kind": "playersExcept", "player": CONTROLLER}


def number(value: int) -> dict[str, Any]:
    return {"kind": "integer", "value": value}


def main_phase(net: Any, **tokens: float) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"window:instant:me": 1, "window:sorcery:me": 1, **tokens})
    return marking


AURA = {"name": "Spur", "typeLine": "Enchantment — Aura", "manaCost": "{G}", "rules": [
    {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": CREATURE}},
    {"kind": "staticAbility", "source": SELF, "modifiers": [
        {"kind": "grantKeyword", "objects": {"kind": "attachedPermanent", "attachment": SELF}, "keyword": "trample"}]}]}
FIGHT = {"name": "Brawl", "typeLine": "Sorcery", "manaCost": "{G}", "rules": [{
    "kind": "spellAbility", "source": SELF,
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "mine", "minimum": 1, "maximum": 1,
         "candidates": {"kind": "permanents", "controller": CONTROLLER, "where": CREATURE}},
        {"kind": "chooseTargets", "id": "theirs", "minimum": 1, "maximum": 1,
         "candidates": {"kind": "permanents", "controller": OTHERS, "where": CREATURE}}]},
    "effects": [{"kind": "fightPermanents", "first": {"kind": "chosenTarget", "id": "mine"},
                 "second": {"kind": "chosenTarget", "id": "theirs"}}]}]}


def test_marked_damage_stays_on_a_creature_an_aura_moves_to_a_derived_kind() -> None:
    net = build_petri_net([AURA, FIGHT, creature("Ox", 3, 4)], [creature("Wolf", 3, 3)])
    marking = main_phase(net, **{"bf:me:Ox": 1, "dmg:me:Ox": 1, "creatures:me": 1, "perms:me": 1,
                                 "hand:me:Spur": 1, "hand:me:Brawl": 1, "hand:me": 2, "mana:me:G": 2, "mana:me": 2,
                                 "bf:opponent:Wolf": 1, "creatures:opponent": 1, "perms:opponent": 1})
    enchanted = net.settle(net.fire(marking, "cast:me:Spur@Ox"))
    assert enchanted["bf:me:Ox+trample"] == 1 and enchanted["dmg:me:Ox+trample"] == 1
    assert not enchanted.get("dmg:me:Ox")
    # the fight's 3 damage on the 1 already marked: 4 on a toughness of 4
    fought = net.settle(net.fire(enchanted, "cast:me:Brawl@fight:Ox+trample:Wolf"))
    assert not fought.get("bf:me:Ox+trample") and fought["gy:me:Ox"] == 1
    assert fought["gy:opponent:Wolf"] == 1


def test_a_kind_move_carries_no_more_damage_than_the_moved_creature_survives() -> None:
    net = build_petri_net([AURA, creature("Ox", 3, 4)], [])
    move = net.transitions["cast:me:Spur@Ox"]
    # two creatures of the kind, 3 damage on each: the one enchanted takes 3, the other keeps 3
    marking = main_phase(net, **{"bf:me:Ox": 2, "dmg:me:Ox": 6, "creatures:me": 2, "perms:me": 2,
                                 "hand:me:Spur": 1, "hand:me": 1, "mana:me:G": 1, "mana:me": 1})
    after = net.fire(marking, move)
    assert after["dmg:me:Ox+trample"] == 3 and after["dmg:me:Ox"] == 3


SWEEP = {"name": "Sweep", "typeLine": "Sorcery", "manaCost": "{R}", "rules": [{  # 1 damage to each creature
    "kind": "spellAbility", "source": SELF, "effects": [
        {"kind": "dealDamage", "source": SELF, "amount": number(1),
         "recipient": {"kind": "eachPermanent", "where": CREATURE}}]}]}


def swept(net: Any, marking: dict[str, float]) -> dict[str, float]:
    return net.settle(net.fire(marking, "cast:me:Sweep"))


def test_damage_to_each_creature_goes_with_a_creature_an_aura_moves_to_a_derived_kind() -> None:
    net = build_petri_net([AURA, SWEEP, creature("Ox", 3, 3)], [])
    marking = main_phase(net, **{"bf:me:Ox": 1, "creatures:me": 1, "perms:me": 1, "hand:me:Spur": 1,
                                 "hand:me:Sweep": 3, "hand:me": 4, "mana:me:G": 1, "mana:me:R": 3, "mana:me": 4})
    once = swept(net, marking)
    assert once["bf:me:Ox"] == 1 and once["dmgEach:me:Ox"] == 1
    enchanted = net.settle(net.fire(once, "cast:me:Spur@Ox"))
    assert enchanted["bf:me:Ox+trample"] == 1 and enchanted["dmg:me:Ox+trample"] == 1
    assert not enchanted.get("dmgEach:me:Ox")
    twice = swept(net, enchanted)  # 2 on a toughness of 3: it survives
    assert twice["bf:me:Ox+trample"] == 1
    thrice = swept(net, twice)  # 3: lethal
    assert not thrice.get("bf:me:Ox+trample") and thrice["gy:me:Ox"] == 1


def test_the_other_creatures_of_the_kind_keep_their_damage_to_each() -> None:
    net = build_petri_net([AURA, SWEEP, creature("Ox", 3, 3)], [])
    marking = main_phase(net, **{"bf:me:Ox": 2, "creatures:me": 2, "perms:me": 2, "hand:me:Spur": 1,
                                 "hand:me:Sweep": 3, "hand:me": 4, "mana:me:G": 1, "mana:me:R": 3, "mana:me": 4})
    enchanted = net.settle(net.fire(swept(net, marking), "cast:me:Spur@Ox"))
    assert enchanted["bf:me:Ox"] == 1 and enchanted["dmgEach:me:Ox"] == 1  # the other one keeps its 1
    assert enchanted["bf:me:Ox+trample"] == 1 and enchanted["dmg:me:Ox+trample"] == 1
    assert not enchanted.get("dmgEach:me:Ox+trample")  # the Ox left behind's damage is not read on it
    twice = swept(net, enchanted)  # 2 on each: both survive
    assert twice["bf:me:Ox"] == 1 and twice["bf:me:Ox+trample"] == 1
    thrice = swept(net, twice)  # 3 on each: both die
    assert not thrice.get("bf:me:Ox") and not thrice.get("bf:me:Ox+trample") and thrice["gy:me:Ox"] == 2


def pay_life(amount: int) -> dict[str, Any]:
    return creature("Bleeder", 1, 1, {
        "kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payLife", "amount": number(amount)}],
        "effects": [{"kind": "drawCards", "count": number(1), "player": CONTROLLER}],
        "declaration": {"kind": "castingDeclaration", "decisions": []}})


def test_a_life_cost_needs_that_much_life() -> None:
    net = build_petri_net([pay_life(2)], [])
    ability = next(t for t in net.transitions.values() if t.id.startswith("act:me:Bleeder"))
    marking = main_phase(net, **{"bf:me:Bleeder": 1, "creatures:me": 1, "perms:me": 1, "lib:me": 10})
    marking["lifeLost:me"] = 19  # 1 life
    assert not net.enabled(marking, ability)
    marking["lifeLost:me"] = 18  # 2 life: paying it all is legal (CR 119.4)
    assert net.enabled(marking, ability)
    marking["lifeGained:me"] = 1
    marking["lifeLost:me"] = 19
    assert net.enabled(marking, ability)


FEW_CARDS = {"kind": "compare", "operator": "<=", "right": number(1),
             "left": {"kind": "countCards", "where": None, "zone": {"kind": "hand", "player": CONTROLLER}}}
HUNGRY = creature("Hungry", 2, 2, {
    "kind": "staticAbility", "source": SELF, "condition": FEW_CARDS,
    "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
    "modifiers": [{"kind": "modifyPowerToughness", "objects": SELF, "power": number(1), "toughness": number(2)}]})
STEAL = spell("Borrow", {"kind": "gainControlPermanent", "permanent": TARGET,
                         "duration": {"kind": "untilEndOfCurrentTurn"}})


def test_a_stolen_creatures_conditional_bonus_is_read_for_its_new_controller() -> None:
    net = build_petri_net([STEAL], [HUNGRY])
    # the opponent holds no card: the bonus is on, in the live value the kind carries
    marking = net.settle(main_phase(net, **{"bf:opponent:Hungry": 1, "creatures:opponent": 1, "perms:opponent": 1, "hand:opponent": 0,
                                            "hand:me:Borrow": 1, "hand:me": 5, "mana:me:R": 1, "mana:me": 1}))
    assert (marking["boost:opponent:Hungry"], marking["tough:opponent:Hungry"]) == (1, 2)
    enabled = [t for t in net.enabled_transitions(marking) if t.id.startswith("cast:me:Borrow@Hungry")]
    assert len(enabled) == 1
    after = net.fire(marking, enabled[0])  # I hold 4 cards once it is cast
    assert after["hand:me"] == 4 and after["bf:me:stolen:Hungry"] == 1
    info = net.kinds[("me", "stolen:Hungry")]
    assert power_of("me", "stolen:Hungry", info).value(after) == 2
    assert toughness_of("me", "stolen:Hungry", info).value(after) == 2
    # with one card left in my hand it keeps it
    few = {**marking, "hand:me": 2, "hand:me:Other": 1}
    kept = [t for t in net.enabled_transitions(few) if t.id.startswith("cast:me:Borrow@Hungry")]
    assert len(kept) == 1
    after = net.fire(few, kept[0])
    assert power_of("me", "stolen:Hungry", info).value(after) == 3
    assert toughness_of("me", "stolen:Hungry", info).value(after) == 4

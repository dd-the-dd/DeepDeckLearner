"""Four rule shapes read from hand-built Engine IR: an enter trigger that adds one mana of any colour,
a split card with fuse (CR 702.102), "target creature loses all abilities and becomes a <colour>
P/T until end of turn" (a derived kind, CR 613), and a creature's own "gains protection from the
colour of your choice" stacked on one copy (CR 702.16)."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.prune import prune

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
UNTIL_EOT = {"kind": "untilEndOfCurrentTurn"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}


def creature(name: str, power: int, cost: str, rules: list[Any] | None = None) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": cost, "power": str(power),
            "toughness": str(power), "rules": rules or []}


def gain(amount: int) -> dict[str, Any]:
    return {"kind": "gainLife", "amount": {"kind": "integer", "value": amount}, "player": YOU}


# -- an enter trigger that adds one mana of any colour

PRISM = {"name": "Prism Land", "typeLine": "Land", "manaCost": "", "rules": [{
    "kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
    "effects": [{"kind": "addMana", "mana": {"kind": "chooseColor"}, "player": YOU}]}]}
EMBER = {"name": "Ember", "typeLine": "Sorcery", "manaCost": "{R}",
         "rules": [{"kind": "spellAbility", "source": SELF, "effects": [gain(3)]}]}


def test_a_land_that_adds_any_colour_as_it_enters_makes_a_red_spell_castable_that_turn() -> None:
    net = build_petri_net([PRISM, EMBER], [creature("Bear", 2, "{1}{G}")])
    assert not net.unclassified.get("enters:addMana:choice")
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 2, "hand:me:Prism Land": 1, "hand:me:Ember": 1, "lib:me": 0, "lib:opponent": 0})
    # the pruner keeps the red spell: the land is the only red source
    assert "cast:me:Ember" in prune(net, [marking]).net.transitions
    marking = net.settle(net.fire(marking, "play:me:Prism Land"))
    assert marking["trig:me:Prism Land:enterMana0"] == 1
    for color in "WUBRG":
        assert net.enabled(marking, net.transitions[f"trigger:me:Prism Land:enterMana0:{color}"])
    marking = net.settle(net.fire(marking, "trigger:me:Prism Land:enterMana0:R"))
    assert marking["mana:me:R"] == 1 and marking["mana:me"] == 1
    marking = net.settle(net.fire(marking, "cast:me:Ember"))
    assert marking["lifeGained:me"] == 3


# -- fuse

THEIR_CREATURES = {"kind": "permanents", "where": CREATURE,
                   "controller": {"kind": "opponentsOf", "player": YOU}}
FUSE = {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "fuse"}}


def half(name: str, cost: str, effect: dict[str, Any]) -> dict[str, Any]:
    """A split card's half with fuse: "<effect> target creature an opponent controls"."""
    return {"name": name, "typeLine": "Instant", "manaCost": cost, "rules": [
        {"kind": "spellAbility", "source": SELF,
         "declaration": {"kind": "castingDeclaration", "decisions": [
             {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1, "candidates": THEIR_CREATURES}]},
         "effects": [{**effect, "permanent": {"id": "target", "kind": "chosenTarget"}}, gain(1)]}, FUSE]}


SPLIT_FUSE = {"name": "Bind // Break", "typeLine": "Instant // Instant", "manaCost": "{W} // {B}", "rules": [
    {"kind": "rulesMarker", "text": "Split card faces.", "splitFaces": [
        half("Bind", "{W}", {"kind": "tapPermanent"}), half("Break", "{B}", {"kind": "destroyPermanent"})]}]}


def test_a_split_card_with_fuse_has_one_cast_with_both_halves_costs_and_effects() -> None:
    net = build_petri_net([SPLIT_FUSE], [creature("Bear", 2, "{1}{G}"), creature("Wolf", 3, "{2}{G}")])
    fused = {tid: t for tid, t in net.transitions.items() if tid.startswith("cast:me:Bind // Break (fused)")}
    # each half has its own target: one cast per pair (a creature tapped, a creature destroyed)
    assert "cast:me:Bind // Break (fused)@Bear@Wolf" in fused and "cast:me:Bind // Break (fused)@Wolf@Bear" in fused
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Bind // Break": 1, "mana:me": 2, "mana:me:W": 1, "mana:me:B": 1,
                    "bf:opponent:Bear": 1, "bf:opponent:Wolf": 1, "creatures:opponent": 2, "perms:opponent": 2})
    t = fused["cast:me:Bind // Break (fused)@Bear@Wolf"]
    assert {("mana:me:W", 1.0), ("mana:me:B", 1.0)} <= {(p, w.value({})) for p, w in t.inputs}
    marking = net.settle(net.fire(marking, t))
    assert marking["tapped:opponent:Bear"] == 1 and marking.get("bf:opponent:Wolf", 0) == 0
    assert marking["lifeGained:me"] == 2  # both halves' life
    assert marking["gy:me:Bind // Break"] == 1 and marking.get("hand:me", 0) == 0  # one card, used once
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Bind // Break": 1, "mana:me": 1, "mana:me:W": 1,
                    "bf:opponent:Bear": 1, "creatures:opponent": 1, "perms:opponent": 1})
    assert not any(net.enabled(marking, t) for t in fused.values())  # one half's mana is not enough


# -- protection from a colour of my choice, stacked on one creature

COLOR = "resolutionColor"
WARD_KNIGHT = creature("Ward Knight", 2, "{1}{W}", [{
    "kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payMana", "manaCost": "{W}"}],
    "declaration": {"kind": "castingDeclaration", "decisions": []},
    "effects": [{"kind": "chooseColor", "id": COLOR, "player": YOU},
                {"kind": "grantAbility", "duration": UNTIL_EOT, "object": SELF,
                 "ability": {"kind": "keywordAbility", "source": SELF, "ability": {
                     "kind": "protection", "from": [{"kind": "chosenColor", "decisionId": COLOR}]}}}]}])
SPROUT, EMBERLING = creature("Sprout", 1, "{G}"), creature("Emberling", 1, "{R}")


def test_a_creature_gains_a_second_protection_colour_on_one_copy() -> None:
    net = build_petri_net([WARD_KNIGHT], [SPROUT, EMBERLING])
    assert net.kinds[("me", "Ward Knight+protection:R+protection:G")]["keywords"] == frozenset({"protection:RG"})
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Ward Knight": 1, "creatures:me": 1, "perms:me": 1, "mana:me": 2, "mana:me:W": 2,
                    "lib:me": 0, "lib:opponent": 0})
    first = net.settle(net.fire(marking, "act:me:Ward Knight:0+protection:G@Ward Knight"))
    assert first["bf:me:Ward Knight+protection:G"] == 1
    # the second activation reads the creature in its derived kind: another colour joins the first
    second = [t for t in net.enabled_transitions(first) if t.provenance.get("grant") == "protection:R"]
    assert [t.id for t in second] == ["act:me:Ward Knight:0+protection:R@Ward Knight+protection:G"]
    both = net.settle(net.fire(first, second[0]))
    assert both.get("bf:me:Ward Knight+protection:G", 0) == 0
    assert both["bf:me:Ward Knight+protection:R+protection:G"] == 1
    # neither a green nor a red creature blocks it; each blocks it with one colour of the two
    stacked = "Ward Knight+protection:R+protection:G"
    assert not {f"block:me:{stacked}:opponent:Sprout", f"block:me:{stacked}:opponent:Emberling"} & set(net.transitions)
    assert "block:me:Ward Knight+protection:G:opponent:Emberling" in net.transitions
    assert "block:me:Ward Knight+protection:R:opponent:Sprout" in net.transitions


# -- "target creature loses all abilities and becomes a red 0/1 until end of turn"

HEX_TARGET = {"kind": "chosenTarget", "id": "target"}
HEX = {"name": "Hex", "typeLine": "Instant", "manaCost": "{U}", "rules": [{
    "kind": "spellAbility", "source": SELF,
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
         "candidates": {"kind": "permanents", "where": CREATURE}}]},
    "effects": [{"kind": "installLoseAllAbilities", "object": HEX_TARGET, "duration": UNTIL_EOT},
                {"kind": "setColors", "object": HEX_TARGET, "colors": ["R"], "duration": UNTIL_EOT},
                {"kind": "setBasePowerToughness", "object": HEX_TARGET, "duration": UNTIL_EOT,
                 "power": {"kind": "integer", "value": 0}, "toughness": {"kind": "integer", "value": 1}}]}]}
RED_WARD = creature("Red Ward", 5, "{5}", [{"kind": "keywordAbility", "source": SELF,
                                          "ability": {"kind": "protection", "from": ["red"]}}])
REACHER = creature("Reacher", 1, "{G}", [{"kind": "keywordAbility", "source": SELF, "ability": {"kind": "reach"}}])


def test_a_creature_that_becomes_red_can_no_longer_block_a_creature_with_protection_from_red() -> None:
    net = build_petri_net([RED_WARD, HEX], [REACHER, EMBERLING])
    assert not net.unclassified.get("edge:targets:creatures")
    blank = "Reacher+blank:R:0/1"
    info = net.kinds[("opponent", blank)]
    assert (info["power"], info["toughness"], info["keywords"], info["colors"]) == (0.0, 1.0, frozenset(), frozenset("R"))
    assert info["base"] == "Reacher"  # its own kind again at end of turn
    assert "block:me:Red Ward:opponent:Reacher" in net.transitions
    assert "block:me:Red Ward:opponent:Emberling" not in net.transitions
    assert f"block:me:Red Ward:opponent:{blank}" not in net.transitions
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"bf:me:Red Ward": 1, "creatures:me": 1, "perms:me": 1, "hand:me": 1, "hand:me:Hex": 1,
                    "mana:me": 1, "mana:me:U": 1, "bf:opponent:Reacher": 1, "bf:opponent:Emberling": 1,
                    "creatures:opponent": 2, "perms:opponent": 2, "startLife:opponent": 5, "lib:me": 0, "lib:opponent": 0})
    hexed = net.settle(net.fire(marking, "cast:me:Hex@Reacher"))
    assert hexed.get("bf:opponent:Reacher", 0) == 0 and hexed[f"bf:opponent:{blank}"] == 1
    # its only non-red blocker can't block any more: the attack is lethal
    assert AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10).status == "proven"
    del marking["hand:me:Hex"]
    marking["hand:me"] = 0
    assert AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10).status == "disproven"

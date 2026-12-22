"""Combat reads from hand-built Engine IR: a keyword granted to my attacker once it is blocked, an
Aura that falls off a creature given protection from its colour, a death trigger reading the power
of the kind that died, and "whenever this blocks a creature with <filter>"."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    phase_place,
    power_of,
)

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
UNTIL_EOT = {"kind": "untilEndOfCurrentTurn"}
TARGET = {"kind": "chosenTarget", "id": "target"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}


def number(value: int) -> dict[str, Any]:
    return {"kind": "integer", "value": value}


def creature(name: str, power: int, toughness: int, cost: str, *rules: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": cost, "power": str(power),
            "toughness": str(toughness), "rules": list(rules)}


def shelter(color: str) -> dict[str, Any]:
    """An instant: target creature you control gains protection from <color> until end of turn."""
    return {"name": "Shelter", "typeLine": "Instant", "manaCost": "{W}", "rules": [{
        "kind": "spellAbility", "source": SELF,
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "permanents", "controller": YOU, "where": CREATURE}}]},
        "effects": [{"kind": "grantAbility", "duration": UNTIL_EOT, "object": TARGET,
                     "ability": {"kind": "keywordAbility", "source": SELF,
                                 "ability": {"kind": "protection", "from": [color]}}}]}]}


GIANT = creature("Giant", 5, 5, "{5}")
SPROUT = creature("Sprout", 1, 1, "{G}")


def main(net: Any, **tokens: float) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"window:instant:me": 1, "window:sorcery:me": 1, **tokens})
    return marking


def test_a_protection_instant_reaches_my_blocked_attacker_and_it_stays_blocked() -> None:
    net = build_petri_net([GIANT] * 10 + [shelter("blue")] * 10, [SPROUT] * 20)
    move = "cast:me:Shelter+protection:U@Giant@blocked@opponent@Sprout"
    assert move in net.transitions
    marking = main(net, **{"pair:me:Giant:opponent:Sprout": 1, "blockedKind:me:Giant": 1,
                           "owedA:me:Giant:opponent:Sprout": 1,
                           "owedB:me:Giant:opponent:Sprout:Sprout": 1, "blocking:opponent:Sprout": 1,
                           "creatures:me": 1, "perms:me": 1, "creatures:opponent": 1, "perms:opponent": 1,
                           "hand:me": 1, "hand:me:Shelter": 1, "mana:me": 1, "mana:me:W": 1})
    after = net.fire(marking, move)
    assert after["pair:me:Giant+protection:U:opponent:Sprout"] == 1 and not after.get("pair:me:Giant:opponent:Sprout")
    assert after["blockedKind:me:Giant+protection:U"] == 1 and not after.get("blockedKind:me:Giant")
    assert after["owedA:me:Giant+protection:U:opponent:Sprout"] == 1 and not after.get("owedA:me:Giant:opponent:Sprout")
    assert after["owedB:me:Giant+protection:U:opponent:Sprout:Sprout"] == 1
    assert after["blocking:opponent:Sprout"] == 1  # its blocker still blocks it


HEAT = {  # a red Aura: enchant creature; enchanted creature gets +2/+0
    "name": "Heat Aura", "typeLine": "Enchantment — Aura", "manaCost": "{R}", "rules": [
        {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": CREATURE}},
        {"kind": "staticAbility", "source": SELF, "modifiers": [
            {"kind": "modifyPowerToughness", "objects": {"kind": "attachedPermanent", "attachment": SELF},
             "power": number(2), "toughness": number(0)}]}]}


def test_an_aura_falls_off_a_creature_given_protection_from_its_colour_and_its_bonus_goes() -> None:
    net = build_petri_net([GIANT] * 10 + [shelter("red")] * 5 + [HEAT] * 5, [SPROUT] * 20)
    assert "falls:me:Heat Aura:me:Giant+protection:R:protection" in net.transitions
    assert "falls:me:Heat Aura:me:Giant:protection" not in net.transitions  # no protection, no fall
    marking = main(net, **{"bf:me:Giant": 1, "creatures:me": 1, "perms:me": 2, "bf:me:Heat Aura": 1,
                           "enchants:me:Heat Aura:me:Giant": 1, "boost:me:Giant": 2,
                           "hand:me": 1, "hand:me:Shelter": 1, "mana:me": 1, "mana:me:W": 1})
    assert power_of("me", "Giant", net.kinds[("me", "Giant")]).value(marking) == 7
    after = net.settle(net.fire(marking, "cast:me:Shelter+protection:R@Giant"))
    assert after["bf:me:Giant+protection:R"] == 1 and after["gy:me:Heat Aura"] == 1
    assert not after.get("bf:me:Heat Aura") and not after.get("enchants:me:Heat Aura:me:Giant+protection:R")
    assert power_of("me", "Giant+protection:R", net.kinds[("me", "Giant+protection:R")]).value(after) == 5


SPARKER = creature("Sparker", 1, 1, "{R}", {  # when this dies, it deals damage equal to its power to any target
    "kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentDied", "object": SELF},
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "targetDamageable", "minimum": 1, "maximum": 1,
         "candidates": {"kind": "anyTarget"}}]},
    "effects": [{"kind": "dealDamage", "source": SELF, "recipient": {"kind": "chosenTarget", "id": "targetDamageable"},
                 "amount": {"kind": "powerOf", "object": SELF}}]})
RALLY = {  # target creature gets +2/+0 and gains first strike until end of turn
    "name": "Rally", "typeLine": "Instant", "manaCost": "{R}", "rules": [{
        "kind": "spellAbility", "source": SELF,
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "permanents", "where": CREATURE}}]},
        "effects": [{"kind": "modifyPowerToughness", "object": TARGET, "duration": UNTIL_EOT,
                     "power": number(2), "toughness": number(0)},
                    {"kind": "grantKeyword", "keyword": "firstStrike", "object": TARGET, "duration": UNTIL_EOT}]}]}


def test_a_death_trigger_reads_the_power_of_the_kind_that_died() -> None:
    net = build_petri_net([SPARKER] * 10 + [RALLY] * 10, [SPROUT] * 20)
    pumped = "Sparker+firstStrike"
    assert ("me", pumped) in net.kinds
    split = f"trig:me:Sparker:0@{pumped}"
    dies = [t for t in net.transitions.values() if t.kind == "die" and any(p == f"dmg:me:{pumped}" for p, _ in t.inputs)]
    # a death that may not be one (damage added up over two of them) fires nothing that helps me
    assert dies and all(any(p == split for p, _ in t.outputs) != bool(t.provenance.get("unsure")) for t in dies)
    assert not any(p == "trig:me:Sparker:0" for t in net.transitions.values() for p, _ in t.outputs)
    marking = main(net, **{split: 1, f"boostEot:me:{pumped}": 2})
    after = net.fire(marking, f"trigger:me:Sparker:0@{pumped}")
    assert after["lifeLost:opponent"] == 3  # its body's 1 and the pump's 2
    after = net.fire(main(net, **{"trig:me:Sparker:0@Sparker": 1, f"boostEot:me:{pumped}": 2}),
                     "trigger:me:Sparker:0@Sparker")
    assert after["lifeLost:opponent"] == 1  # the bare kind: its own power


WEAVER = creature("Weaver", 1, 3, "{G}",  # reach; whenever this blocks a creature with flying, it gets +2/+0
                  {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "reach"}},
                  {"kind": "triggeredAbility", "source": SELF,
                   "event": {"kind": "eventPattern", "lemma": "block", "subject": {"role": "blocker", "object": SELF},
                             "counterpart": {"role": "attacker", "where": {"kind": "hasKeyword", "value": "flying"}}},
                   "effects": [{"kind": "modifyPowerToughness", "object": SELF, "duration": UNTIL_EOT,
                                "power": number(2), "toughness": number(0)}]})
FLYER = creature("Flyer", 2, 2, "{U}", {"kind": "keywordAbility", "source": SELF, "ability": {"kind": "flying"}})


def test_blocking_a_creature_the_filter_accepts_triggers_its_pump() -> None:
    net = build_petri_net([WEAVER] * 20, [FLYER] * 10 + [SPROUT] * 10)
    assert not any(key.startswith("trigger:") for key in net.unclassified)
    trig = "trig:me:Weaver:1"  # its second rule
    assert any(p == trig for p, _ in net.transitions["block:opponent:Flyer:me:Weaver"].outputs)
    assert not any(p == trig for p, _ in net.transitions["block:opponent:Sprout:me:Weaver"].outputs)
    marking = initial_marking(net, active="opponent", step="declareBlockers", life=20)
    marking.update({"atk:opponent:Flyer": 1, "bf:me:Weaver": 1, "creatures:me": 1, "perms:me": 1})
    assert marking[phase_place("opponent", "declareBlockers")] == 1
    after = net.fire(marking, "block:opponent:Flyer:me:Weaver")
    assert after[trig] == 1
    after = net.fire(after, "trigger:me:Weaver:1")
    assert after["boostEot:me:Weaver"] == 2

"""Block and attack restrictions read from hand-built Engine IR: an Aura "enchanted creature can't
attack or block" goes on the other side's creature and takes its attacks and blocks away; "creatures
with power less than this creature's power can't block it" guards each block on the blocker's power."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
    power_of,
)

SELF = {"kind": "self"}
ATTACHED = {"kind": "attachedPermanent", "attachment": SELF}
ON_FIELD = {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
PEACE: dict[str, Any] = {
    "name": "Peace", "typeLine": "Enchantment — Aura", "manaCost": "{1}{W}",
    "rules": [{"kind": "keywordAbility", "source": SELF, "ability": {"kind": "enchant", "where": CREATURE}},
              {"kind": "staticAbility", "source": SELF, "activeWhile": ON_FIELD, "modifiers": [
                  {"kind": "grantKeyword", "keyword": "cantAttack", "objects": ATTACHED},
                  {"kind": "grantKeyword", "keyword": "cantBlock", "objects": ATTACHED}]}],
}
BRUTE: dict[str, Any] = {  # creatures with power less than its power can't block it
    "name": "Brute", "typeLine": "Creature — Beast", "manaCost": "{2}{G}", "power": "2", "toughness": "2",
    "rules": [{"kind": "staticAbility", "source": SELF, "activeWhile": ON_FIELD, "modifiers": [
        {"kind": "blockRestriction", "attackers": SELF, "blockers": {"kind": "permanents", "where": {
            "kind": "and", "operands": [CREATURE, {
                "kind": "compare", "operator": "<", "left": {"kind": "powerOf", "object": {"kind": "candidate"}},
                "right": {"kind": "powerOf", "object": SELF}}]}}}]}],
}


def creature(name: str, power: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": str(power),
            "toughness": str(power), "rules": []}


BEAR, CUB = creature("Bear", 2), creature("Cub", 1)


def test_an_aura_that_forbids_attacks_and_blocks_takes_them_from_the_creature_it_enchants() -> None:
    net = build_petri_net([PEACE] * 10 + [BEAR] * 10, [BEAR] * 20)
    peaceful = "Bear+cantAttack+cantBlock"
    assert ("opponent", peaceful) in net.kinds and f"cast:me:Peace@{peaceful}" in net.transitions
    assert f"attack:opponent:{peaceful}" not in net.transitions and "attack:opponent:Bear" in net.transitions
    assert not [t for t in net.transitions if t.startswith("block:me:Bear:opponent:") and peaceful in t]


def test_a_creature_with_less_power_cannot_block_it() -> None:
    net = build_petri_net([BRUTE] * 20, [BEAR] * 10 + [CUB] * 10)
    marking = initial_marking(net, active="me", step="declareBlockers")
    marking.update({"bf:opponent:Cub": 1, "bf:opponent:Bear": 1})
    small, big = net.transitions["block:me:Brute:opponent:Cub"], net.transitions["block:me:Brute:opponent:Bear"]
    guard = next(g for g in small.guards if g.place == "boostEot:opponent:Cub")
    assert not guard.holds(marking)
    assert all(g.holds(marking) for g in big.guards if g.place == "boostEot:opponent:Bear")
    marking["boostEot:opponent:Cub"] = 1  # pumped to 2: it may block
    assert guard.holds(marking)


def test_a_creature_counting_auras_keeps_its_power_once_a_keyword_aura_holds_it() -> None:
    """A creature with "+1/+1 for each Aura" in an Aura's derived kind: read from the Engine, its
    count bonus sits on its own kind (the derived kind reads it through its lineage), not twice."""
    each_aura = {"allPlayers": True, "kind": "countPermanents", "where": {"kind": "subtypeContains", "value": "Aura"}}
    counter = {"name": "Counter", "typeLine": "Creature — Beast", "manaCost": "{1}{G}", "power": "2", "toughness": "2",
               "rules": [{"kind": "staticAbility", "source": SELF, "modifiers": [
                   {"kind": "modifyPowerToughness", "objects": SELF, "power": each_aura, "toughness": each_aura}]}]}
    net = build_petri_net([PEACE] * 10 + [BRUTE] * 10, [counter] * 20)
    beast = {"instanceId": "c1", "controller": "p2", "owner": "p2", "definition": counter}
    aura = {"instanceId": "a1", "controller": "p1", "owner": "p1", "attachedTo": "c1", "definition": PEACE}
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": [aura]},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": [beast]}],
                   "activePlayerId": "p1", "step": "precombatMain",
                   "calculatedStats": {"c1": {"currentPower": 3, "currentToughness": 3}}}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    kind = "Counter+cantAttack+cantBlock"
    assert marking[f"bf:opponent:{kind}"] == 1
    assert power_of("opponent", kind, net.kinds[("opponent", kind)]).value(marking) == 3

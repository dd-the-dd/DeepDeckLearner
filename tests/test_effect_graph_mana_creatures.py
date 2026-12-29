"""Creatures that make mana: a land turned into a creature read from the Engine's position, a permanent returned to
the hand as a cost, and the mana made before what untaps or takes its source."""

from __future__ import annotations

from collections import Counter
from typing import Any

from deepdeck_examples.effect_graph.mover import Mover
from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent

SELF = {"kind": "self"}
ME = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}


def _n(value: int) -> dict[str, Any]:
    return {"kind": "integer", "value": value}


def _card(name: str, kind: str, cost: str = "", *rules: Any, **more: Any) -> dict[str, Any]:
    return {"name": name, "typeLine": kind, "manaCost": cost, "rules": list(rules), **more}


def _enters(*effects: Any, **more: Any) -> dict[str, Any]:
    return {"kind": "triggeredAbility", "source": SELF, "effects": list(effects),
            "event": {"kind": "permanentEntersBattlefield", "permanent": SELF}, **more}


GREEN = {"kind": "manaAbility", "source": SELF, "costs": [{"kind": "tap", "object": SELF}],
         "effects": [{"kind": "addMana", "mana": "{G}", "player": ME}]}
FOREST = _card("Forest", "Basic Land — Forest", "", GREEN)
SPROUT = _card("Sprout", "Creature — Elf", "{G}", GREEN, power="1", toughness="1")
LAND = {"kind": "chosenTarget", "id": "earthbendLand"}
CUB = _card("Cub", "Creature — Badger", "{G}", _enters(
    {"kind": "becomeCreature", "object": LAND, "addTypes": ["Creature"], "basePower": _n(0), "baseToughness": _n(0)},
    {"kind": "grantKeyword", "keyword": "haste", "object": LAND},
    {"kind": "putCounters", "counter": "+1/+1", "count": _n(1), "permanent": LAND},
    {"kind": "emitAbilitySignal", "abilityId": "earthbend", "player": ME},
    declaration={"kind": "castingDeclaration", "decisions": [{
        "kind": "chooseTargets", "id": "earthbendLand", "minimum": 1, "maximum": 1,
        "candidates": {"kind": "permanents", "controller": ME, "where": {"kind": "cardTypeContains", "value": "Land"}}}]}), {
    "kind": "triggeredAbility", "source": SELF, "effects": [{"kind": "addMana", "mana": "{G}", "player": ME}],
    "event": {"kind": "controlledPermanentManaAbilityActivated", "player": ME, "where": CREATURE}}, power="2", toughness="2")
SCOUT = _card("Scout", "Creature — Elf", "{G}", {
    "kind": "activatedAbility", "source": SELF, "activationLimit": {"kind": "oncePerTurn"},
    "costs": [{"kind": "returnPermanentToOwnersHand", "permanent": {"kind": "chosenObject", "id": "paid"}}],
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseObjects", "id": "paid", "quantity": {"kind": "exactly", "value": _n(1)},
         "candidates": {"kind": "permanents", "controller": ME, "where": {"kind": "subtypeContains", "value": "Forest"}}},
        {"kind": "chooseTargets", "id": "it", "minimum": 1, "maximum": 1,
         "candidates": {"kind": "permanents", "where": CREATURE}}]},
    "effects": [{"kind": "untapPermanent", "permanent": {"kind": "chosenTarget", "id": "it"}}]}, power="1", toughness="1")
GIANT = _card("Giant", "Creature — Giant", "{5}{G}", power="6", toughness="6")
ALTAR = _card("Altar", "Sorcery", "{1}{G}", {
    "kind": "spellAbility", "source": SELF, "effects": [{"kind": "drawCards", "count": _n(3), "player": ME}],
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseObjects", "id": "paid", "quantity": {"kind": "exactly", "value": _n(1)},
         "candidates": {"kind": "permanents", "controller": ME, "where": CREATURE}}],
        "additionalCosts": [{"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "paid"}}]}})


def _with(net: Any, zones: dict[str, list[str]], **places: float) -> dict[str, float]:
    marking = {p: n for p, n in initial_marking(net, active="me", step="main1", life=20).items()
               if not p.startswith(("hand:", "lib:", "libSeen:"))}
    marking.update({p.replace("__", ":"): float(n) for p, n in places.items()})
    for zone, cards in zones.items():
        if zone == "hand":
            marking["hand:me"] = float(len(cards))
        marking.update({f"{zone}:me:{c}": float(n) for c, n in Counter(cards).items()})
    return marking


def _moves(net: Any, marking: dict[str, float]) -> list[tuple[list[str], dict[str, float]]]:
    mover = Mover(net, "me", relevant=None, own_turn_moves=True)
    return [([s.transition for s in steps], after) for steps, after in mover.moves(marking)]


def test_a_land_the_engine_shows_as_a_creature_is_still_that_land() -> None:
    net = build_petri_net([CUB, FOREST, SPROUT], [FOREST])
    shown = {**FOREST, "typeLine": "Basic Land — Forest Creature"}
    marking = marking_from_decision(net, {"playerId": "a", "observation": {
        "turnNumber": 3, "activePlayer": 0, "step": "precombatMain", "stack": [],
        "calculatedStats": {"a:1": {"currentPower": 1, "currentToughness": 1, "keywords": ["haste"]},
                            "a:2": {"currentPower": 2, "currentToughness": 2, "keywords": []}},
        "players": [{"id": "a", "life": 20, "hand": [], "library": [], "battlefield": [
            {**shown, "instanceId": "a:1", "definition": shown, "counters": {"+1/+1": 1}},
            {**CUB, "instanceId": "a:2", "definition": CUB}]},
            {"id": "b", "life": 20, "hand": [], "battlefield": [], "library": []}]}})
    assert (marking["bf:me:Forest+earth"], marking["creatures:me"], marking["lands:me"]) == (1, 2, 1)
    assert not any("unlisted" in p for p, n in marking.items() if n)
    made = net.fire(marking, "mana:me:Forest:0^Forest+earth")
    assert made["mana:me"] == 2  # its own, and the one Cub adds for a creature tapped for mana


def test_a_permanent_returned_as_a_cost_leaves_play_for_the_hand() -> None:
    net = build_petri_net([SCOUT, SPROUT, FOREST], [FOREST])
    alone = _with(net, {"bf": ["Scout"], "tapped": ["Sprout"]}, creatures__me=2, perms__me=2, once__me__Scout=1)
    assert not any("act:me:Scout" in steps[-1] for steps, _ in _moves(net, alone))  # no Forest to return
    ready = {**alone, "bf:me:Forest": 1.0, "lands:me": 1.0, "perms:me": 3.0}
    after = next(after for steps, after in _moves(net, ready) if steps[-1].startswith("act:me:Scout") and len(steps) == 1)
    assert (after.get("bf:me:Forest", 0), after.get("lands:me", 0), after["perms:me"]) == (0, 0, 2)
    assert (after["hand:me"], after["hand:me:Forest"], after["bf:me:Sprout"]) == (1, 1, 1)


def test_mana_floats_from_a_creature_that_untaps_and_from_the_land_returned_for_it() -> None:
    """Forest, Sprout and a bonus of one for a creature: four mana, then two more from the same Sprout."""
    net = build_petri_net([SCOUT, SPROUT, FOREST, CUB, GIANT], [FOREST])
    start = _with(net, {"bf": ["Scout", "Sprout", "Forest", "Cub"], "hand": ["Giant"]}, creatures__me=3, perms__me=4, lands__me=1,
                  once__me__Scout=1)
    assert not any(steps[-1].startswith("cast:me:Giant") for steps, _ in _moves(net, start))
    found = [(steps, after) for steps, after in _moves(net, start)
             if steps[-1].startswith("act:me:Scout") and sum(s.startswith("mana:") for s in steps) == 2]
    steps, after = max(found, key=lambda each: each[1]["mana:me"])
    assert (after["mana:me"], after["bf:me:Sprout"], after["hand:me:Forest"]) == (3, 1, 1)
    # the Engine is asked for that mana first: it pays no cost of the ability
    first = AdversarialPlannerAgent._action_step(net, [Step(s) for s in steps])
    assert first is not None and net.transitions[first.transition].kind == "mana"
    again = {**after, "bf:me:Forest": 1.0, "lands:me": 1.0}  # the land drop
    assert any(steps[-1].startswith("cast:me:Giant") for steps, _ in _moves(net, again))


def test_a_creature_makes_its_mana_before_it_is_sacrificed() -> None:
    net = build_petri_net([ALTAR, SPROUT, FOREST], [FOREST])
    start = _with(net, {"bf": ["Sprout", "Forest"], "hand": ["Altar"]}, creatures__me=1, perms__me=2, lands__me=1)
    assert [sorted(s.split(":")[2] for s in steps) for steps, _ in _moves(net, start) if steps[-1].startswith("cast:me:Altar")] == \
        [["Altar~Sprout@tapped", "Forest", "Sprout"]]


def test_a_creature_that_sizes_the_team_as_it_enters_counts_itself_and_sizes_each_creature() -> None:
    team = {"kind": "eachPermanent", "player": ME, "where": CREATURE}
    turn = {"kind": "untilEndOfCurrentTurn"}
    x = {"kind": "boundValue", "id": "whereX"}
    herd = _card("Herd", "Creature — Beast", "{G}", {"kind": "keywordAbility", "ability": {"kind": "haste"}, "source": SELF}, {
        "kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF}, "effects": [
            {"kind": "bind", "id": "whereX", "value": {"kind": "countPermanents", "player": ME, "where": CREATURE}},
            {"kind": "modifyPowerToughness", "object": team, "power": x, "toughness": x, "duration": turn},
            {"kind": "grantKeyword", "keyword": "trample", "object": team, "duration": turn}]}, power="5", toughness="5")
    net = build_petri_net([herd, SPROUT, CUB, FOREST], [FOREST])
    start = _with(net, {"bf": ["Sprout", "Cub"], "hand": ["Herd"]}, creatures__me=2, perms__me=2, mana__me=1, mana__me__G=1)
    marking = net.settle(net.fire(start, "cast:me:Herd"))
    assert [marking[f"boostEot:me:{kind}+trample"] for kind in ("Herd", "Sprout", "Cub")] == [3, 3, 3]
    for move in ("pass:me:main1", "pass:me:beginCombat", "attack:me:Herd+trample", "attack:me:Sprout+trample",
                 "attack:me:Cub+trample", "pass:me:declareAttackers", "pass:me:declareBlockers"):
        assert net.enabled(marking, net.transitions[move]), move
        marking = net.settle(net.fire(marking, move))
    assert marking["lifeLost:opponent"] == (5 + 3) + (1 + 3) + (2 + 3)

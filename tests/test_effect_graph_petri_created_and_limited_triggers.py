"""Triggers read from hand-built Engine IR: "whenever you cast a creature spell this turn" made by a
spell, "whenever a player discards one or more cards", "triggers only once each turn" with a filter on
the power of what enters, and an end-step trigger of a tapped creature."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CONTROLLER = {"kind": "controllerOf", "object": SELF}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
ONE = {"kind": "integer", "value": 1}
DRAW = {"kind": "drawCards", "count": ONE, "player": CONTROLLER}


def _creature(name: str, power: str, rules: list[Any] | None = None) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Elf", "manaCost": "{G}", "power": power, "toughness": "1",
            "rules": rules or []}


def _hand(net: Any, places: dict[str, float]) -> dict[str, float]:
    return {**initial_marking(net, active="me", step="main1"), "mana:me": 5, "mana:me:G": 5, "lib:me": 20,
            "lib:opponent": 20, **places}


def _drawn(marking: dict[str, float]) -> float:
    """The cards drawn, and those the triggers resolved so far ask for."""
    return 20 - marking.get("lib:me", 0) + marking.get("drawReq:me", 0)


def _resolved(net: Any, marking: dict[str, float]) -> dict[str, float]:
    marking = net.settle(marking)
    while (t := next((t for t in net.enabled_transitions(marking) if t.kind == "trigger"), None)) is not None:
        marking = net.settle(net.fire(marking, t))
    return marking


def test_each_creature_spell_cast_after_it_draws_a_card_this_turn() -> None:
    glimpse = {"name": "Vision", "typeLine": "Sorcery", "manaCost": "{G}", "rules": [
        {"kind": "spellAbility", "source": SELF, "effects": [
            {"kind": "installCreatedTrigger", "controller": CONTROLLER, "oneShot": False, "effects": [DRAW],
             "duration": {"kind": "untilEndOfCurrentTurn"},
             "event": {"kind": "spellCast", "player": CONTROLLER, "where": CREATURE}}]}]}
    shock = {"name": "Shock", "typeLine": "Instant", "manaCost": "{G}", "rules": [
        {"kind": "spellAbility", "source": SELF, "effects": [{"kind": "gainLife", "player": CONTROLLER, "amount": ONE}]}]}
    net = build_petri_net([glimpse] * 5 + [_creature("Elf", "1")] * 10 + [shock] * 5, [])
    assert not any(k.startswith(("installCreatedTrigger", "delayed")) for k in net.unclassified)

    marking = _hand(net, {"hand:me": 5, "hand:me:Vision": 2, "hand:me:Elf": 2, "hand:me:Shock": 1})
    marking = _resolved(net, net.fire(marking, "cast:me:Vision"))
    assert _drawn(marking) == 0
    marking = _resolved(net, net.fire(marking, "cast:me:Shock"))
    assert _drawn(marking) == 0  # no creature spell
    marking = _resolved(net, net.fire(marking, "cast:me:Elf"))
    assert _drawn(marking) == 1
    marking = _resolved(net, net.fire(marking, "cast:me:Vision"))
    marking = _resolved(net, net.fire(marking, "cast:me:Elf"))
    assert _drawn(marking) == 3  # two of them now
    marking["drawReq:me"] = 0  # drawn
    while marking.get("phase:me:cleanup", 0) < 1:
        marking = net.settle(net.fire(marking, next(t for t in net.enabled_transitions(marking) if t.kind == "pass")))
    marking = net.settle(net.fire(marking, "pass:me:cleanup"))  # the turn ends: nothing listens any more
    assert not any(p.startswith("installed:") and n for p, n in marking.items())


def test_a_discard_of_any_player_pings_the_opponent() -> None:
    rogue = _creature("Rogue", "2", [{"kind": "triggeredAbility", "source": SELF,
                                      "event": {"kind": "cardsDiscarded", "player": {"kind": "eachPlayer"}},
                                      "effects": [{"kind": "dealDamage", "amount": ONE, "source": SELF,
                                                   "recipient": {"kind": "opponentsOf", "player": CONTROLLER}}]}])
    rot = {"name": "Rot", "typeLine": "Sorcery", "manaCost": "{G}", "rules": [
        {"kind": "spellAbility", "source": SELF, "effects": [
            {"kind": "discardCards", "count": ONE, "player": {"kind": "opponentsOf", "player": CONTROLLER}}]}]}
    net = build_petri_net([rogue] * 10 + [rot] * 10, [_creature("Bear", "2")] * 20)
    assert "trigger:cardsDiscarded" not in net.unclassified
    marking = _hand(net, {"bf:me:Rogue": 1, "creatures:me": 1, "perms:me": 1, "hand:me": 1, "hand:me:Rot": 1,
                          "hand:opponent": 3})
    after = _resolved(net, net.fire(marking, "cast:me:Rot"))
    assert after.get("hand:opponent") == 2 and after.get("lifeLost:opponent") == 1


def test_a_once_each_turn_trigger_on_small_creatures() -> None:
    small = {"kind": "and", "operands": [CREATURE, {"kind": "compare", "operator": "<=", "right": {"kind": "integer", "value": 2},
                                                    "left": {"kind": "powerOf", "object": {"kind": "candidate"}}}]}
    sheep = _creature("Sheep", "2", [{"kind": "triggeredAbility", "source": SELF, "effects": [DRAW],
                                      "event": {"kind": "permanentEntered", "player": CONTROLLER, "excludeSource": True,
                                                "aggregation": "oneOrMore", "where": small},
                                      "triggerLimit": {"kind": "onceEachTurn", "id": "onceEachTurn:0"}}])
    net = build_petri_net([sheep] * 5 + [_creature("Elf", "1")] * 5 + [_creature("Giant", "5")] * 5, [])

    def cast(marking: dict[str, float], name: str) -> dict[str, float]:
        return _resolved(net, net.fire(marking, f"cast:me:{name}"))

    marking = _hand(net, {"bf:me:Sheep": 1, "creatures:me": 1, "perms:me": 1, "hand:me": 3, "hand:me:Elf": 2,
                          "hand:me:Giant": 1})
    marking = cast(marking, "Giant")
    assert _drawn(marking) == 0  # too big
    marking = cast(marking, "Elf")
    assert _drawn(marking) == 1
    marking = cast(marking, "Elf")
    assert _drawn(marking) == 1  # once each turn
    assert not any(p.startswith("trig:") and n for p, n in marking.items())


def test_a_tapped_creature_still_has_its_end_step_trigger() -> None:
    priest = _creature("Priest", "1", [{"kind": "triggeredAbility", "source": SELF,
                                        "event": {"kind": "stepBegan", "step": "endStep", "player": CONTROLLER},
                                        "effects": [{"kind": "gainLife", "player": CONTROLLER, "amount": ONE}]}])
    net = build_petri_net([priest] * 20, [])
    marking = {**initial_marking(net, active="me", step="main2"), "tapped:me:Priest": 1, "creatures:me": 1, "perms:me": 1}
    assert _resolved(net, net.fire(marking, "pass:me:main2")).get("lifeGained:me") == 1

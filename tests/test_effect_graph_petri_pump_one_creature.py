""""Target creature gets +2/+0 until end of turn" on one of two creatures of a kind, read from
hand-built Engine IR: the pump is on that creature alone (CR 613.1), so only it deals the extra
damage, and it ends in the cleanup step."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking, power_of

SELF = {"kind": "self"}
TARGET = {"kind": "chosenTarget", "id": "target"}
PUMP: dict[str, Any] = {
    "name": "Pump", "typeLine": "Instant", "manaCost": "{R}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
               "effects": [{"kind": "modifyPowerToughness", "object": TARGET,
                            "duration": {"kind": "untilEndOfCurrentTurn"},
                            "power": {"kind": "integer", "value": 2}, "toughness": {"kind": "integer", "value": 0}}]}],
}


def creature(name: str, power: int, toughness: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": str(power),
            "toughness": str(toughness), "rules": []}


BEAR, WALL = creature("Bear", 2, 2), creature("Wall", 0, 1)


def to_step(net: Any, marking: dict[str, float], step: str, player: str = "me") -> dict[str, float]:
    for _ in range(200):
        marking = net.settle(marking)
        if marking.get(f"phase:{player}:{step}"):
            return marking
        marking = net.fire(marking, next(t for t in net.enabled_transitions(marking) if t.kind == "pass"))
    raise AssertionError(step)


def test_a_pump_on_one_of_two_creatures_of_a_kind_is_on_that_one_until_end_of_turn() -> None:
    net = build_petri_net([PUMP] * 4 + [BEAR] * 4, [WALL] * 4)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Bear": 2, "creatures:me": 2, "perms:me": 2,
                    "hand:me": 1, "hand:me:Pump": 1, "mana:me": 1, "mana:me:R": 1})
    cast = net.transitions["cast:me:Pump@Bear:mine"]
    pumped = cast.provenance["pumpedKind"]
    marking = net.settle(net.fire(marking, cast))
    assert marking["bf:me:Bear"] == 1 and marking[f"bf:me:{pumped}"] == 1
    assert not marking.get("boostEot:me:Bear") and not marking.get("powerEot:me")
    assert power_of("me", "Bear", net.kinds[("me", "Bear")]).value(marking) == 2  # the other one
    assert power_of("me", pumped, net.kinds[("me", pumped)]).value(marking) == 4  # the pumped one
    # both attack unblocked: 2 + 4, not 4 + 4
    marking = to_step(net, marking, "declareAttackers")
    for kind in ("Bear", pumped):
        marking = net.fire(marking, f"attack:me:{kind}")
    marking = to_step(net, marking, "declareBlockers")
    # no first striker: no first-strike damage step (CR 510.4), straight to combat damage
    marking = net.settle(to_step(net, marking, "combatDamage"))
    assert marking["lifeLost:opponent"] == 6
    # the pump ends in the cleanup step: both are Bears again
    marking = to_step(net, marking, "untap", "opponent")
    assert marking["tapped:me:Bear"] == 2 and not marking.get(f"tapped:me:{pumped}")
    assert power_of("me", "Bear", net.kinds[("me", "Bear")]).value(marking) == 2


def test_a_pump_on_the_only_creature_of_its_kind_is_the_kind_s_bonus() -> None:
    net = build_petri_net([PUMP] * 4 + [BEAR] + [WALL] * 3, [WALL] * 4)
    cast = net.transitions["cast:me:Pump@Bear:mine"]
    outputs = {p: w.value({}) for p, w in cast.outputs}
    assert outputs["boostEot:me:Bear"] == 2 and "pumpedKind" not in cast.provenance


def test_a_pumped_attacker_that_was_blocked_stays_blocked() -> None:
    # two Bears blocked by a Wall each, one pumped: it moves to its pumped kind in its block, not
    # among the unblocked attackers (the player takes no damage), and each Bear strikes its Wall
    net = build_petri_net([PUMP] * 4 + [BEAR] * 4, [WALL] * 4)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Bear": 2, "creatures:me": 2, "perms:me": 2, "bf:opponent:Wall": 2,
                    "creatures:opponent": 2, "perms:opponent": 2,
                    "hand:me": 1, "hand:me:Pump": 1})
    marking = to_step(net, marking, "declareAttackers")
    for _ in range(2):
        marking = net.fire(marking, "attack:me:Bear")
    marking = to_step(net, marking, "declareBlockers")
    for _ in range(2):
        marking = net.fire(marking, "block:me:Bear:opponent:Wall")
    marking.update({"mana:me": 1, "mana:me:R": 1})
    cast = next(t for t in net.enabled_transitions(marking) if t.id == "cast:me:Pump@Bear@atk:mine#blocked:opponent:Wall")
    pumped = cast.provenance["pumpedKind"]
    marking = net.settle(net.fire(marking, cast))
    assert not marking.get(f"atk:me:{pumped}") and not marking.get("atk:me:Bear")
    assert marking[f"pair:me:{pumped}:opponent:Wall"] == 1 and marking["pair:me:Bear:opponent:Wall"] == 1
    assert marking[f"blockedKind:me:{pumped}"] == 1 and marking["blockedKind:me:Bear"] == 1
    marking = net.settle(to_step(net, marking, "combatDamage"))
    assert not marking.get("lifeLost:opponent") and marking["creaturesDied:opponent"] == 2

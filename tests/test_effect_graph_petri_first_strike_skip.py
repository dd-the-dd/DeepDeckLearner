"""The first-strike combat damage step happens only when a first or double striker is in combat
(CR 510.4). Without one, the pass in declare blockers goes straight to the combat damage step: no
player gets priority in between, so no instant comes before the regular combat damage. With one,
the first-strike step and its window are there."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import FIRST_STRIKE_PASS, build_petri_net, initial_marking

SELF = {"kind": "self"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
TARGET = {"kind": "chosenTarget", "id": "target"}
PUMP: dict[str, Any] = {  # target creature gets +1/+1 until end of turn
    "name": "Pump", "typeLine": "Instant", "manaCost": "{R}", "rules": [{
        "kind": "spellAbility", "source": SELF,
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "permanents", "where": CREATURE}}]},
        "effects": [{"kind": "modifyPowerToughness", "object": TARGET, "duration": {"kind": "untilEndOfCurrentTurn"},
                     "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 1}}]}]}


def creature(name: str, power: int, toughness: int, *keywords: str) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": str(power),
            "toughness": str(toughness),
            "rules": [{"kind": "keywordAbility", "ability": {"kind": k}, "source": SELF} for k in keywords]}


BEAR, DUELIST = creature("Bear", 2, 2), creature("Duelist", 1, 1, "firstStrike")
WALL, GUARD = creature("Wall", 0, 4), creature("Guard", 0, 4, "firstStrike")
DIRECT, INTO_FIRST = "pass:me:declareBlockers", f"pass:me:declareBlockers{FIRST_STRIKE_PASS}"


def _net() -> Any:
    return build_petri_net([PUMP] * 10 + [BEAR] * 10 + [DUELIST] * 10, [WALL] * 10 + [GUARD] * 10)


def _blocks(net: Any, attackers: dict[str, int], block: str, blocker: str = "Wall") -> dict[str, float]:
    """My `attackers` in declare blockers, the opponent's `blocker` blocking one `block`; Pump in
    hand, and a Bear of mine that stayed home (a target for it whatever the combat did)."""
    marking = initial_marking(net, active="me", step="declareBlockers")
    marking.update({f"atk:me:{k}": n for k, n in attackers.items()})
    mine = sum(attackers.values()) + 1
    marking.update({"bf:me:Bear": 1, "creatures:me": mine, "perms:me": mine,
                    f"bf:opponent:{blocker}": 1, "creatures:opponent": 1, "perms:opponent": 1,
                    "hand:me": 1, "hand:me:Pump": 1})
    return net.settle(net.fire(marking, f"block:me:{block}:opponent:{blocker}"))


def _casts(net: Any, marking: dict[str, float]) -> list[str]:
    """My Pump casts enabled once I have its mana (the pool empties at each pass)."""
    paid = {**marking, "mana:me": 1, "mana:me:R": 1}
    return [t.id for t in net.enabled_transitions(paid) if t.card == "Pump" and t.kind != "mana"]


def test_with_no_first_striker_in_combat_no_cast_comes_before_regular_combat_damage() -> None:
    net = _net()
    marking = _blocks(net, {"Bear": 2}, "Bear")
    assert _casts(net, marking)  # the instant is castable in declare blockers
    assert net.enabled(marking, net.transitions[DIRECT]) and not net.enabled(marking, net.transitions[INTO_FIRST])
    after = net.settle(net.fire(marking, DIRECT))
    assert not after.get("phase:me:firstStrikeDamage") and after["phase:me:combatDamage"] == 1
    # the regular combat damage is dealt as the step begins, before anyone gets priority: the
    # first window after the pass in declare blockers is after it
    assert after["lifeLost:opponent"] == 2 and after["dmg:opponent:Wall"] == 2
    assert _casts(net, after)


def test_an_attacking_first_striker_opens_the_first_strike_step() -> None:
    net = _net()
    marking = _blocks(net, {"Bear": 1, "Duelist": 1}, "Bear")
    assert net.enabled(marking, net.transitions[INTO_FIRST]) and not net.enabled(marking, net.transitions[DIRECT])
    first = net.settle(net.fire(marking, INTO_FIRST))
    assert first["phase:me:firstStrikeDamage"] == 1
    assert first["lifeLost:opponent"] == 1 and not first.get("dmg:opponent:Wall")  # only the first strike
    assert _casts(net, first)  # a window between the two damage steps
    regular = net.settle(net.fire(first, "pass:me:firstStrikeDamage"))
    assert regular["phase:me:combatDamage"] == 1 and regular["dmg:opponent:Wall"] == 2


def test_a_blocked_or_blocking_first_striker_opens_the_first_strike_step() -> None:
    net = _net()
    blocked = _blocks(net, {"Duelist": 1}, "Duelist")
    assert net.enabled(blocked, net.transitions[INTO_FIRST]) and not net.enabled(blocked, net.transitions[DIRECT])
    blocking = _blocks(net, {"Bear": 1}, "Bear", blocker="Guard")
    assert net.enabled(blocking, net.transitions[INTO_FIRST]) and not net.enabled(blocking, net.transitions[DIRECT])

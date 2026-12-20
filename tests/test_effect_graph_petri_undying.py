"""Undying, read from hand-built Engine IR: a creature that dies without +1/+1 counters returns
with one, as a kind of its own; dying again with its counter, it stays in the graveyard."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

WOLF: dict[str, Any] = {
    "name": "Young Wolf", "typeLine": "Creature — Wolf", "manaCost": "{G}", "power": "1", "toughness": "1",
    "rules": [{"kind": "keywordAbility", "ability": {"kind": "undying"}, "source": {"kind": "self"}}],
}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
FOREST = {"name": "Forest", "typeLine": "Basic Land — Forest", "rules": []}


def test_a_creature_with_undying_returns_with_a_counter_once() -> None:
    net = build_petri_net([BEAR] * 4 + [FOREST] * 4, [WOLF] * 4 + [FOREST] * 4)
    assert (net.kinds[("opponent", "Young Wolf [1]")]["power"], net.kinds[("opponent", "Young Wolf [1]")]["toughness"]) == (2, 2)
    marking = initial_marking(net, active="me", step="combatDamage")
    marking.update({"blocking:opponent:Young Wolf": 1, "dmg:opponent:Young Wolf": 1, "creatures:opponent": 1,
                    "perms:opponent": 1})
    died = net.fire(marking, "die:opponent:Young Wolf:blocking")
    assert died["trig:opponent:Young Wolf:undying"] == 1
    assert net.transitions["trigger:opponent:Young Wolf:undying"].urgent
    back = net.fire(died, "trigger:opponent:Young Wolf:undying")
    assert back["new:opponent:Young Wolf [1]"] == 1 and back.get("gy:opponent:Young Wolf", 0) == 0
    assert back["creatures:opponent"] == 1
    # with its counter it dies for good
    marking.update({"blocking:opponent:Young Wolf": 0, "dmg:opponent:Young Wolf": 0,
                    "blocking:opponent:Young Wolf [1]": 1, "dmg:opponent:Young Wolf [1]": 2})
    again = net.fire(marking, "die:opponent:Young Wolf [1]:blocking")
    assert again.get("trig:opponent:Young Wolf:undying", 0) == 0

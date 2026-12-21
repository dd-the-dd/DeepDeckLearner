""""Landfall: this creature gets +2/+2 until end of turn", read from hand-built Engine IR: with two
creatures of the kind, each one's trigger pumps itself, not both (the kind's bonus is per creature)."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.comparator import view
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
BRUTE: dict[str, Any] = {
    "name": "Brute", "typeLine": "Creature — Beast", "manaCost": "{2}{G}{G}", "power": "4", "toughness": "3",
    "rules": [{"kind": "triggeredAbility", "source": SELF,
               "event": {"kind": "permanentEntered", "player": {"kind": "controllerOf", "object": SELF},
                         "where": {"kind": "cardTypeContains", "value": "Land"}},
               "effects": [{"kind": "modifyPowerToughness", "object": SELF, "duration": {"kind": "untilEndOfCurrentTurn"},
                            "power": {"kind": "integer", "value": 2}, "toughness": {"kind": "integer", "value": 2}}]}],
}
FOREST: dict[str, Any] = {"name": "Forest", "typeLine": "Basic Land — Forest", "rules": []}


def test_each_creature_of_a_kind_pumps_only_itself() -> None:
    net = build_petri_net([BRUTE] * 10 + [FOREST] * 10)
    trigger = next(t for t in net.transitions if t.startswith("trigger:me:Brute"))
    assert f"{trigger}@copies2" in net.transitions
    for copies in (1, 2):
        marking = initial_marking(net, active="me", step="main1")
        marking.update({f"trig:me:Brute:{trigger.split(':')[3]}": copies, "bf:me:Brute": copies,
                        "creatures:me": copies, "perms:me": copies})
        before = view(net, marking)["power:me"]
        after = net.settle(marking)
        assert view(net, after)["power:me"] - before == 2 * copies  # +2 on each creature, once

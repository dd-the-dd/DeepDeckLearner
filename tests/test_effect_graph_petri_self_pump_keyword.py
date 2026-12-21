""""{G}: this creature gets +1/+0 and gains menace until end of turn", read from hand-built Engine
IR: the pumped creature moves to the kind with menace, whose bonus is per creature. Joining a
creature already pumped there, the kind's bonus is their average, not the sum; pumping one of two
already there adds half on each."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.comparator import view
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
EOT = {"kind": "untilEndOfCurrentTurn"}
GHOUL: dict[str, Any] = {
    "name": "Ghoul", "typeLine": "Creature — Zombie", "manaCost": "{1}{B}", "power": "3", "toughness": "2",
    "rules": [{"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payMana", "manaCost": "{G}"}],
               "declaration": {"kind": "castingDeclaration", "decisions": []},
               "effects": [{"kind": "modifyPowerToughness", "object": SELF, "duration": EOT,
                            "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 0}},
                           {"kind": "grantKeyword", "object": SELF, "duration": EOT, "keyword": "menace"}]}],
}


def test_a_pumped_creature_joining_its_kind_with_the_keyword_adds_only_its_own_pump() -> None:
    net = build_petri_net([GHOUL] * 20)
    pump = next(t for t in net.transitions if t.startswith("act:me:Ghoul:0") and t.endswith("@Ghoul"))
    marking = initial_marking(net, active="me", step="main1")
    # one Ghoul already pumped (+1/+0, menace), one plain
    marking.update({"bf:me:Ghoul": 1, "bf:me:Ghoul+menace": 1, "boostEot:me:Ghoul+menace": 1,
                    "creatures:me": 2, "perms:me": 2, "mana:me": 2, "mana:me:G": 2})
    before = view(net, marking)["power:me"]
    assert before == 7
    after = net.settle(net.fire(marking, f"{pump}@joins1"))
    assert view(net, after)["power:me"] == 8 and after["bf:me:Ghoul+menace"] == 2  # 4 and 4
    # one of the two pumped again: 4 and 5
    again = next(t for t in net.transitions if t.startswith("act:me:Ghoul:0") and "@Ghoul+menace" in t
                 and net.enabled(after, net.transitions[t]))
    assert view(net, net.settle(net.fire(after, again)))["power:me"] == 9

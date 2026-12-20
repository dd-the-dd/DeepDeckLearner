"""A spell that gives a creature of mine a keyword and a pump reaches it wherever it is out of the
blocks: tapped, just arrived or attacking. Read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from test_effect_graph_petri_fidelity import MOUNTAIN, main_phase
from test_effect_graph_petri_leaves import BEAR, CREATURE, creature

from deepdeck_examples.effect_graph.petri import build_petri_net

SELF = {"kind": "self"}
UNTIL_EOT = {"kind": "untilEndOfCurrentTurn"}
TARGET = {"kind": "chosenTarget", "id": "target"}
RALLY: dict[str, Any] = {  # target creature gets +1/+1 and gains first strike until end of turn
    "name": "Rally", "typeLine": "Instant", "manaCost": "{R}", "rules": [{
        "kind": "spellAbility", "source": SELF,
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "permanents", "where": CREATURE}}]},
        "effects": [{"kind": "modifyPowerToughness", "object": TARGET, "duration": UNTIL_EOT,
                     "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 1}},
                    {"kind": "grantKeyword", "keyword": "firstStrike", "object": TARGET, "duration": UNTIL_EOT}]}]}
KNIGHT = creature("Knight", 2, 2)


def test_an_attacking_creature_of_mine_gets_the_keyword_and_keeps_attacking() -> None:
    net = build_petri_net([RALLY] * 10 + [KNIGHT] * 10 + [MOUNTAIN] * 10, [BEAR] * 20)
    variants = {t.id for t in net.transitions.values() if t.card == "Rally" and "Knight" in t.id}
    assert {"cast:me:Rally+firstStrike@Knight", "cast:me:Rally+firstStrike@Knight@tapped",
            "cast:me:Rally+firstStrike@Knight@new", "cast:me:Rally+firstStrike@Knight@atk"} <= variants
    assert not any(v.endswith("@blocking") for v in variants)
    marking = main_phase(net, **{"atk:me:Knight": 1, "creatures:me": 1, "perms:me": 1, "hand:me": 1,
                                 "hand:me:Rally": 1, "mana:me": 1, "mana:me:R": 1})
    after = net.fire(marking, "cast:me:Rally+firstStrike@Knight@atk")
    assert after["atk:me:Knight+firstStrike"] == 1 and not after.get("atk:me:Knight")
    assert after["boostEot:me:Knight+firstStrike"] == 1 and after["toughEot:me:Knight+firstStrike"] == 1

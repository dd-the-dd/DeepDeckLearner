""""Target creature you control gets +2/+2 and gains hexproof until end of turn", read from
hand-built Engine IR: the pump lands on the chosen creature, toughness included, not on the side's
power alone; with two creatures of its kind, on one of them (its pumped kind)."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.comparator import view
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
CHOSEN = {"id": "targetPermanent", "kind": "chosenTarget"}
EOT = {"kind": "untilEndOfCurrentTurn"}
SHIELD: dict[str, Any] = {
    "name": "Shield", "typeLine": "Instant", "manaCost": "{G}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "controller": {"kind": "controllerOf", "object": SELF},
                                   "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
               "effects": [{"kind": "modifyPowerToughness", "object": CHOSEN, "duration": EOT,
                            "power": {"kind": "integer", "value": 2}, "toughness": {"kind": "integer", "value": 2}},
                           {"kind": "grantKeyword", "object": CHOSEN, "duration": EOT, "keyword": "hexproof"}]}],
}
WOLF: dict[str, Any] = {"name": "Wolf", "typeLine": "Creature — Wolf", "manaCost": "{2}{G}", "power": "3",
                        "toughness": "3", "rules": []}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


def test_the_pump_lands_on_the_chosen_creature_toughness_included() -> None:
    net = build_petri_net([SHIELD] * 6 + [WOLF] * 7 + [BEAR] * 7)
    assert "cast:me:Shield" not in net.transitions
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Shield": 1, "mana:me": 1, "mana:me:G": 1,
                    "bf:me:Wolf": 1, "bf:me:Bear": 2, "creatures:me": 3, "perms:me": 3})
    before = view(net, marking)
    cast = net.transitions["cast:me:Shield@pump:Bear"]
    fired = net.settle(net.fire(marking, cast))
    after = view(net, fired)
    assert after["power:me"] - before["power:me"] == 2 and after["toughness:me"] - before["toughness:me"] == 2
    # one Bear moves to its pumped kind; the other stays as it was
    pumped = cast.provenance["pumpedKind"]
    assert fired["bf:me:Bear"] == 1 and fired[f"bf:me:{pumped}"] == 1 and not fired.get("boostEot:me:Bear")
    assert not any(net.enabled(marking, net.transitions[t]) for t in net.transitions
                   if t.startswith("cast:me:Shield@pump:Bear") and t != cast.id)

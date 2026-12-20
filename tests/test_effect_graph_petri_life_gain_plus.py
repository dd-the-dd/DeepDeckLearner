""""If you would gain life, you gain that much plus 1 instead", read from hand-built Engine IR: each
life gain of its controller grows by one per copy on the battlefield; the opponent's doesn't."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
HOPE: dict[str, Any] = {
    "name": "Hope", "typeLine": "Enchantment", "manaCost": "{2}{W}{W}",
    "rules": [{"kind": "staticAbility", "source": SELF,
               "activeWhile": {"kind": "inZone", "object": SELF, "zone": {"kind": "battlefield"}},
               "modifiers": [{"kind": "replaceLifeGain", "event": {"player": YOU},
                              "quantity": {"kind": "add", "left": {"kind": "eventQuantity"},
                                           "right": {"kind": "integer", "value": 1}}}]}],
}
SALVE: dict[str, Any] = {  # you gain 3 life
    "name": "Salve", "typeLine": "Instant", "manaCost": "{W}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 3}, "player": YOU}]}],
}


def test_a_life_gain_grows_by_one_per_copy() -> None:
    net = build_petri_net([HOPE] * 10 + [SALVE] * 10, [SALVE] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Salve": 1, "mana:me": 1, "mana:me:W": 1, "perms:me": 2,
                    "bf:me:Hope": 1, "tapped:me:Hope": 1})
    cast = next(t for t in net.transitions if t.startswith("cast:me:Salve"))
    assert net.fire(marking, cast)["lifeGained:me"] == 5
    without = {**marking, "bf:me:Hope": 0, "tapped:me:Hope": 0, "perms:me": 0}
    assert net.fire(without, cast)["lifeGained:me"] == 3
    theirs = initial_marking(net, active="opponent", step="main1")
    theirs.update({"hand:opponent": 1, "hand:opponent:Salve": 1, "mana:opponent": 1, "mana:opponent:W": 1,
                   "bf:me:Hope": 1, "perms:me": 1})
    their_cast = next(t for t in net.transitions if t.startswith("cast:opponent:Salve"))
    assert net.fire(theirs, their_cast)["lifeGained:opponent"] == 3

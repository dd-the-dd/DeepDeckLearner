""""Exile this permanent" as a cost: it goes to exile, not to the graveyard, and does not die
(CR 700.4). Read from hand-built Engine IR with invented cards."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
ONE = {"kind": "integer", "value": 1}


def relic(cost: dict[str, Any], type_line: str = "Creature — Beast") -> dict[str, Any]:
    """`cost`: you gain 1 life. When it dies, each opponent loses 1 life."""
    return {"name": "Relic", "typeLine": type_line, "manaCost": "{1}", "power": "1", "toughness": "1", "rules": [
        {"kind": "activatedAbility", "source": SELF, "costs": [cost],
         "effects": [{"kind": "gainLife", "amount": ONE, "player": YOU}]},
        {"kind": "triggeredAbility", "source": SELF, "event": {"kind": "permanentDied", "object": SELF},
         "effects": [{"kind": "loseLife", "amount": ONE, "player": {"kind": "opponentsOf", "player": YOU}}]}]}


def _activated(card: dict[str, Any]) -> dict[str, float]:
    creature = "Creature" in card["typeLine"]
    net = build_petri_net([card] * 20, [relic({"kind": "tap", "permanent": SELF})] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Relic": 1, "perms:me": 1, "creatures:me": int(creature)})
    move = next(t for t in net.transitions.values() if t.kind == "activate" and t.side == "me" and net.enabled(marking, t))
    return net.settle(net.resolve_held(net.fire(marking, move)))


@pytest.mark.parametrize("type_line", ["Creature — Beast", "Enchantment"])
def test_an_exiled_source_goes_to_exile_and_does_not_die(type_line: str) -> None:
    after = _activated(relic({"kind": "exileSource", "object": SELF}, type_line))
    assert after["lifeGained:me"] == 1 and not after.get("lifeLost:opponent")
    assert after["exile:me"] == 1 and not after.get("gy:me") and not after.get("gy:me:Relic")
    assert not after.get("perms:me") and not after.get("creatures:me") and not after.get("bf:me:Relic")


def test_a_sacrificed_source_still_dies() -> None:
    after = _activated(relic({"kind": "sacrificePermanent", "permanent": SELF}))
    assert after["gy:me:Relic"] == 1 and not after.get("exile:me")
    assert after["lifeLost:opponent"] == 1 and not after.get("creatures:me")

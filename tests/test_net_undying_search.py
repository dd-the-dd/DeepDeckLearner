"""A defender's undying blocker, against a search for lethal: an ability that deals X damage to each
creature and each player kills it, it returns with a +1/+1 counter and blocks; a second activation
kills it for good (CR 702.93a). The search proves the line that kills it twice, and no line that
kills it once."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
X = {"kind": "decisionResult", "decisionId": "xValue"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
FURNACE: dict[str, Any] = {  # {X}: X damage to each creature and each player, as often as it is paid for
    "name": "Furnace", "typeLine": "Artifact", "manaCost": "{3}",
    "rules": [{"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payMana", "manaCost": "{X}"}],
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseNumber", "id": "xValue", "minimum": 0}]},
               "effects": [{"kind": "dealDamage", "amount": X, "source": SELF,
                            "recipient": {"kind": "eachPermanent", "where": CREATURE}},
                           {"kind": "dealDamage", "amount": X, "source": SELF,
                            "recipient": {"kind": "eachPlayer"}}]}],
}
GIANT: dict[str, Any] = {"name": "Giant", "typeLine": "Creature — Giant", "manaCost": "{4}", "power": "5",
                         "toughness": "6", "rules": []}
PUP: dict[str, Any] = {
    "name": "Pup", "typeLine": "Creature — Dog", "manaCost": "{1}", "power": "1", "toughness": "1",
    "rules": [{"kind": "keywordAbility", "ability": {"kind": "undying"}, "source": SELF}],
}
MOUNTAIN = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}


def _position() -> tuple[Any, dict[str, float]]:
    """Giant (5/6) and Furnace with three lands against Pup (1/1 undying) at 8 life: the Giant's 5
    and 3 from the Furnace, once the Pup is gone for good."""
    net = build_petri_net([FURNACE, GIANT, MOUNTAIN], [PUP])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"bf:me:Giant": 1, "bf:me:Furnace": 1, "creatures:me": 1, "perms:me": 5,
                    "bf:me:Mountain": 3, "lands:me": 3, "bf:opponent:Pup": 1, "creatures:opponent": 1,
                    "perms:opponent": 1, "startLife:opponent": 8})
    return net, marking


def test_the_proof_kills_the_undying_blocker_twice() -> None:
    net, marking = _position()
    result = AndOrSearch(net, "me").prove(marking, max_nodes=20000, max_seconds=30)
    assert result.status == "proven"
    mine = [s.transition for steps, side in result.line if side == "me" for s in steps]
    assert [t for t in mine if t.startswith("act:me:Furnace")] == ["act:me:Furnace:0:n1", "act:me:Furnace:0:n2"]
    assert "attack:me:Giant" in mine


def test_one_activation_leaves_a_returned_blocker_and_proves_nothing() -> None:
    net, marking = _position()
    for x in (1, 2, 3):
        # all the mana goes into one activation: the Pup returns with its counter and blocks
        paid = {**marking, "bf:me:Mountain": 0, "tapped:me:Mountain": 3, "mana:me": x, "mana:me:R": x}
        once = net.settle(net.fire(paid, f"act:me:Furnace:0:n{x}"))
        assert once.get("gy:opponent:Pup", 0) == 0 and once["new:opponent:Pup [1]"] == 1
        result = AndOrSearch(net, "me").prove(once, max_nodes=20000, max_seconds=30)
        assert result.status == "disproven", x

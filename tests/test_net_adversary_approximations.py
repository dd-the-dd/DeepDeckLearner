"""A proof through a move that approximates the rules (`approx…` places) is flagged; one without
is not."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking, mark_approximate
from deepdeck_examples.net_adversary import proof_approximations

BOLT: dict[str, Any] = {"name": "Bolt", "typeLine": "Instant", "manaCost": "{R}", "rules": [{
    "kind": "spellAbility", "source": {"kind": "self"},
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "target", "candidates": {"kind": "anyTarget"}, "minimum": 1, "maximum": 1}]},
    "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 3},
                 "recipient": {"kind": "chosenTarget", "id": "target"}, "source": {"kind": "self"}}]}]}
MOUNTAIN = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}
BEAR = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}", "power": "2", "toughness": "2", "rules": []}


def _proof(approximate: bool) -> list[str]:
    net = build_petri_net([BOLT, MOUNTAIN], [BEAR])
    if approximate:
        net.add(mark_approximate(net, net.transitions.pop("cast:me:Bolt"), "Test", "read loosely"))
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"hand:me:Bolt": 1, "hand:me": 1, "bf:me:Mountain": 1, "lands:me": 1,
                    "startLife:opponent": 3, "bf:opponent:Bear": 1, "creatures:opponent": 1, "perms:opponent": 1})
    search = AndOrSearch(net, "me")
    result = search.prove(marking, max_nodes=2000, max_seconds=10)
    assert result.status == "proven"
    assert any(s.transition == "cast:me:Bolt" for steps, side in result.line for s in steps)
    return proof_approximations(search.proof_nodes(result.root))


def test_a_proof_through_an_approximate_move_is_flagged() -> None:
    assert _proof(approximate=True) == ["approxTest"]


def test_a_proof_without_one_is_not() -> None:
    assert _proof(approximate=False) == []

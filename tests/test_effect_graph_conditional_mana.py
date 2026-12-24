"""An ability that adds more mana under a condition: the amount follows the permanents there."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking


def part(name: str, others: tuple[str, str], much: str) -> dict[str, Any]:
    def there(kind: str) -> dict[str, Any]:
        return {"kind": "compare", "operator": ">=", "right": {"kind": "integer", "value": 1},
                "left": {"kind": "countPermanents", "player": {"kind": "controllerOf", "object": {"kind": "self"}},
                         "where": {"kind": "and", "operands": [{"kind": "subtypeContains", "value": "Works"},
                                                               {"kind": "subtypeContains", "value": kind}]}}}
    return {"id": name.lower(), "name": name, "typeLine": f"Land — Works {name}", "manaCost": "", "rules": [{
        "kind": "manaAbility", "source": {"kind": "self"}, "costs": [{"kind": "tap", "object": {"kind": "self"}}],
        "effects": [{"kind": "addMana", "player": {"kind": "controllerOf", "object": {"kind": "self"}},
                     "mana": {"kind": "conditionalMana", "then": much, "else": "{C}",
                              "condition": {"kind": "and", "operands": [there(o) for o in others]}}}]}]}


PIT, MILL, SPIRE = part("Pit", ("Mill", "Spire"), "{C}{C}"), part("Mill", ("Pit", "Spire"), "{C}{C}"), \
    part("Spire", ("Pit", "Mill"), "{C}{C}{C}")


@pytest.mark.parametrize("side", ["me", "opponent"])
@pytest.mark.parametrize(("there", "tapped", "gives"), [
    ({"Pit": 1, "Mill": 1, "Spire": 1}, {}, {"Pit": 2, "Mill": 2, "Spire": 3}),
    ({"Spire": 1}, {"Pit": 1, "Mill": 1}, {"Spire": 3}),  # a tapped one is still there
    ({"Pit": 1, "Spire": 2}, {}, {"Pit": 1, "Spire": 1}),
    ({"Spire": 1}, {}, {"Spire": 1}),
])
def test_the_lands_together_add_more(side: str, there: dict[str, int], tapped: dict[str, int], gives: dict[str, int]) -> None:
    lands = [PIT, MILL, SPIRE]
    net = build_petri_net(lands if side == "me" else [], lands if side == "opponent" else [])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({f"bf:{side}:{n}": k for n, k in there.items()} | {f"tapped:{side}:{n}": k for n, k in tapped.items()})
    amounts: dict[str, set[float]] = {}
    for t in net.transitions.values():
        if t.kind == "mana" and t.side == side and net.enabled(marking, t):
            amounts.setdefault(str(t.card), set()).add(net.fire(marking, t).get(f"mana:{side}", 0.0))
    assert amounts == {n: {float(k)} for n, k in gives.items()}


def test_a_condition_the_net_cannot_read_is_the_worst_for_me() -> None:
    odd = part("Pit", ("Mill", "Spire"), "{C}{C}")
    odd["rules"][0]["effects"][0]["mana"]["condition"] = {"kind": "somethingNew"}
    net = build_petri_net([odd], [odd])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"bf:me:Pit": 1, "bf:opponent:Pit": 1})
    most = {side: max(net.fire(marking, t).get(f"mana:{side}", 0.0) for t in net.transitions.values()
                      if t.kind == "mana" and t.side == side and net.enabled(marking, t)) for side in ("me", "opponent")}
    assert most == {"me": 1.0, "opponent": 2.0}

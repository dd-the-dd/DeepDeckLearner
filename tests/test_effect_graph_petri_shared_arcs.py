"""A finished net holds each of its different arcs once, and a net built again starts from the kinds alone."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph import petri_builder
from deepdeck_examples.effect_graph.petri import build_petri_net

ME: dict[str, Any] = {"kind": "controllerOf", "object": {"kind": "self"}}
MILL = {"name": "Mill", "typeLine": "Sorcery", "manaCost": "{U}", "rules": [
    {"kind": "spellAbility", "effects": [{"kind": "mill", "player": ME, "count": {"kind": "integer", "value": 3}}]}]}
BEAR = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{G}", "power": "2", "toughness": "2", "rules": []}
WINGS = {"name": "Wings", "typeLine": "Enchantment — Aura", "manaCost": "{U}", "rules": [
    {"kind": "keywordAbility", "source": {"kind": "self"},
     "ability": {"kind": "enchant", "where": {"kind": "cardTypeContains", "value": "Creature"}}},
    {"kind": "staticAbility", "modifiers": [
        {"kind": "grantKeyword", "keyword": "flying", "objects": {"kind": "attachedPermanent", "object": {"kind": "self"}}}]}]}
LAND = {"name": "Island", "typeLine": "Basic Land — Island", "rules": []}
DECK = [MILL, BEAR, LAND] * 4


def test_equal_arcs_are_one_object() -> None:
    net = build_petri_net(DECK, DECK)
    arcs = [a for t in net.transitions.values() for a in (*t.inputs, *t.reads, *t.outputs)]
    assert len({id(a) for a in arcs}) == len(set(arcs)) < len(arcs)
    amounts = [g.rhs for t in net.transitions.values() for g in t.guards]
    assert len({id(w) for w in amounts}) == len(set(amounts)) < len(amounts)


@pytest.mark.parametrize("side", ["me", "opponent"])
def test_a_mill_still_takes_the_known_top_cards(side: str) -> None:
    net = build_petri_net(DECK, DECK)
    mill = net.transitions[f"cast:{side}:Mill"]
    marking = {f"lib:{side}": 5.0, f"lib:{side}:Bear": 2.0, f"lib:{side}:Island": 3.0, f"known:{side}": 2.0,
               f"top:{side}:1:Bear": 1.0, f"top:{side}:2:Island": 1.0}
    taken = {p: w.value(marking) for p, w in mill.inputs if p.startswith("lib:") and w.value(marking)}
    assert taken[f"lib:{side}"] == 3
    given = [(p, w.value(marking)) for p, w in mill.outputs if p.startswith(f"gy:{side}:") and w.value(marking)
             and not p.endswith(":Mill")]  # (the spell itself goes there too)
    assert sorted(given) == [(f"gy:{side}:Bear", 1.0), (f"gy:{side}:Island", 1.0)]


def test_the_first_net_is_gone_before_the_second_is_built(monkeypatch: pytest.MonkeyPatch) -> None:
    made: list[Any] = []
    before: list[int] = []
    build = petri_builder.NetBuilder.build

    def counted(self: Any) -> Any:
        before.append(sum(len(net.transitions) for net in made))
        made.append(build(self))
        return made[-1]

    monkeypatch.setattr(petri_builder.NetBuilder, "build", counted)
    net = build_petri_net([*DECK, WINGS], DECK)
    assert len(made) > 1 and before == [0] * len(made) and net is made[-1] and net.transitions

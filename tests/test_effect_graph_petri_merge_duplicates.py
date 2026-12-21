"""Moves built twice under two ids become one: the first id stays, records the others, and the
moves waiting on the stack point to it; a limited move is kept as it is."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    PetriNet,
    Transition,
    _transition_key,
    build_petri_net,
    const,
    merge_duplicates,
)


def _strike(tid: str, **more: Any) -> Transition:
    return Transition(tid, "strike", "me", "Bear", tid, inputs=[("bf:me:Bear", const(1)), ("x", const(2))],
                      outputs=[("lifeLost:opponent", const(2))], **more)


def test_the_same_move_under_two_ids_is_kept_once() -> None:
    net = PetriNet(["me", "opponent"])
    first, twin, other = _strike("strike:a"), _strike("strike:a#2"), _strike("strike:b")
    twin.inputs.reverse()  # the same arcs in another order
    other.outputs = [("lifeLost:opponent", const(3))]
    limited = [_strike("once:a", max_fires=1), _strike("once:b", max_fires=1)]
    for t in (first, twin, other, *limited):
        net.add(t)
    net.resolvers = {"held:x": [twin, other]}
    merge_duplicates(net)
    assert sorted(net.transitions) == ["once:a", "once:b", "strike:a", "strike:b"]
    assert net.transitions["strike:a"].provenance["merged"] == ["strike:a#2"]
    assert [t.id for t in net.resolvers["held:x"]] == ["strike:a", "strike:b"]


def test_a_built_net_holds_no_two_identical_moves() -> None:
    # a menace attacker blocked by two creatures of one kind: each blocker strikes alike
    brute = {"name": "Brute", "typeLine": "Creature — Ogre", "manaCost": "{2}{R}", "power": "3", "toughness": "3",
             "rules": [{"kind": "keywordAbility", "source": {"kind": "self"}, "ability": {"kind": "menace"}}]}
    bear = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2", "toughness": "2",
            "rules": []}
    net = build_petri_net([brute] * 20, [bear] * 20)
    keys = [_transition_key(t) for t in net.transitions.values() if t.max_fires is None]
    assert len(keys) == len(set(keys))
    assert any(t.provenance.get("merged") for t in net.transitions.values())

"""The generic part of a cost paid from a pool of several colours, read from hand-built Engine IR:
the move pays it greedily, and a variant per colour pays it with that colour, so the mana a later
cost needs can be kept."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

GLYPH: dict[str, Any] = {"name": "Glyph", "typeLine": "Sorcery", "manaCost": "{1}{G}{W}",
                         "rules": [{"kind": "spellAbility", "source": {"kind": "self"}, "effects": []}]}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}


def test_the_generic_part_may_be_paid_with_the_colour_a_later_cost_needs() -> None:
    net = build_petri_net([GLYPH] * 10 + [BEAR] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Glyph": 1, "mana:me": 4, "mana:me:G": 2, "mana:me:W": 1, "mana:me:B": 1})
    greedy = net.fire(marking, "cast:me:Glyph")
    green = net.fire(marking, "cast:me:Glyph@gen:G")
    assert {c: greedy.get(f"mana:me:{c}", 0) for c in "GB"} == {"G": 1, "B": 0}
    assert {c: green.get(f"mana:me:{c}", 0) for c in "GB"} == {"G": 0, "B": 1} and green["mana:me"] == 1
    assert not net.enabled(marking, net.transitions["cast:me:Glyph@gen:W"])  # its W pays the pip
    assert "cast:me:Glyph@gen:C" not in net.transitions
    # the net lists the cast once; a payment is made when it is asked for, and stays the same one
    assert not any("@gen:" in t for t in net.transitions)
    assert net.transitions["cast:me:Glyph@gen:G"] is net.transitions.get("cast:me:Glyph@gen:G")
    assert net.transitions.get("cast:me:Glyph@gen:Q") is None and "nothing@gen:G" not in net.transitions

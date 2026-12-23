"""The generic part of a cost paid from a pool of several colours, read from hand-built Engine IR:
the move pays it greedily, and a variant per colour pays it with that colour, so the mana a later
cost needs can be kept."""

from __future__ import annotations

import pickle
from typing import Any

import pytest

from deepdeck_examples.effect_graph.mover import Mover
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.prune import prune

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
    assert net.move("cast:me:Glyph@gen:C") is None


def test_only_the_colours_the_player_s_moves_make_pay_the_generic_part_first() -> None:
    # a list making G and W: no variant paying with a colour its pool never holds
    grove = {"name": "Grove", "typeLine": "Basic Land — Forest", "manaCost": "", "rules": []}
    plain = {"name": "Plain", "typeLine": "Basic Land — Plains", "manaCost": "", "rules": []}
    net = build_petri_net([GLYPH] * 4 + [grove] * 4 + [plain] * 4)
    assert {t.id.split("@gen:")[1] for t in net.moves() if t.id.startswith("cast:me:Glyph@gen:")} == {"G", "W"}


def test_a_payment_is_found_by_its_id_and_is_no_entry_of_the_net() -> None:
    net = build_petri_net([GLYPH] * 4 + [BEAR] * 4)
    split = net.transitions["cast:me:Glyph@gen:G"]
    assert split is net.transitions["cast:me:Glyph@gen:G"] is net.move("cast:me:Glyph@gen:G")
    assert split.provenance["genericFirst"] == "G" and split.generic is None
    assert not [t for t in net.transitions if "@gen:" in t] and len(net.moves()) > len(net.transitions)
    assert net.move("cast:me:Glyph@gen:X") is None and net.move("cast:me:Nothing@gen:G") is None
    with pytest.raises(KeyError):
        net.transitions["cast:me:Nothing"]


def test_a_pruned_net_pays_first_with_the_colours_its_pool_may_hold() -> None:
    grove = {"name": "Grove", "typeLine": "Basic Land — Forest", "manaCost": "", "rules": []}
    plain = {"name": "Plain", "typeLine": "Basic Land — Plains", "manaCost": "", "rules": []}
    net = build_petri_net([GLYPH] * 4 + [BEAR] * 4 + [grove] * 4 + [plain] * 4)
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"hand:me": 1, "hand:me:Bear": 1, "bf:me:Grove": 2})  # no Plain can come
    small = prune(net, [marking]).net
    assert small.move("cast:me:Bear@gen:G") is not None and small.move("cast:me:Bear@gen:W") is None
    again = pickle.loads(pickle.dumps(small.transitions))
    assert again["cast:me:Bear@gen:G"].id == "cast:me:Bear@gen:G" and list(again) == list(small.transitions)


def test_a_limited_move_and_its_payments_share_one_limit() -> None:
    net = build_petri_net([GLYPH] * 4)
    glyph = net.transitions["cast:me:Glyph"]
    glyph.max_fires = 1
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 2, "hand:me:Glyph": 2, "mana:me": 6, "mana:me:G": 4, "mana:me:W": 2})
    paid = net.fire(marking, "cast:me:Glyph@gen:G")
    assert paid["fired:cast:me:Glyph"] == 1 and not net.enabled(paid, glyph)
    assert not net.enabled(net.fire(marking, glyph), net.transitions["cast:me:Glyph@gen:G"])


def test_the_mover_chooses_among_a_move_and_its_payments() -> None:
    net = build_petri_net([GLYPH] * 4 + [BEAR] * 4)
    ids = {t.id for t in Mover(net, "me", relevant={"cast:me:Glyph"}, own_turn_moves=False).choices if t.kind == "cast"}
    assert ids == {t.id for t in net.moves() if t.id.startswith("cast:me:Glyph")} and len(ids) == 6

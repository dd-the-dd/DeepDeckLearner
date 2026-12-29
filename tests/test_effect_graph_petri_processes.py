"""A process that starts over when the cards it milled ask for it (rules as compiled)."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.petri_net import PetriNet
from deepdeck_examples.effect_graph.proof_search import AndOrSearch
from deepdeck_examples.effect_graph.repeated_process import again_odds, passes_again
from deepdeck_examples.effect_graph.turn_tree import TurnTree
from deepdeck_examples.effect_graph.win_share import WinShare

CARDS: dict[str, dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "repeated_process_ir.json").read_text(encoding="utf-8"))["cards"]


def plain(name: str, line: str, cost: str = "") -> dict[str, Any]:
    return {"name": name, "typeLine": line, "manaCost": cost, "rules": []}


ISLAND = plain("Island", "Basic Land — Island")
RED, BLUE, GOLD = plain("Ember", "Instant", "{R}"), plain("Mist", "Instant", "{U}"), plain("Prism", "Instant", "{U}{R}")
BUG = plain("Bug", "Creature — Insect", "{G}")
MILL = "act:me:Grindstone:0"
AGAIN = "again:me:Grindstone:0:opponent"


def position(*mine: str, library: dict[str, int], me: tuple[str, ...]) -> tuple[PetriNet, dict[str, float]]:
    """My permanents `me` in play, and the opponent's library left."""
    theirs = [RED] * 4 + [BLUE] * 4 + [GOLD] * 4 + [ISLAND] * 8
    net = build_petri_net([CARDS[n] for n in mine for _ in range(4)] + [ISLAND] * 12, theirs)
    marking = initial_marking(net, active="me", step="main1", life=20)
    for place in [p for p in marking if p.startswith("lib:opponent")]:
        del marking[place]
    marking |= {"lib:opponent": sum(library.values()), **{f"lib:opponent:{c}": n for c, n in library.items()}}
    marking |= {"perms:me": len(me), "artifacts:me": len(me), "mana:me": 5, "mana:me:U": 5, **{f"bf:me:{c}": 1 for c in me}}
    return net, marking


def test_with_a_colour_on_every_card_it_mills_the_whole_library() -> None:
    held = {"Ember": 3, "Mist": 2, "Island": 6}
    net, marking = position("Grindstone", "Painter's Servant", library=held, me=("Grindstone", "Painter's Servant"))
    after = net.settle(net.fire(marking, MILL))
    assert after["gy:opponent"] == 11 and not after.get("lib:opponent")
    assert {c: after[f"gy:opponent:{c}"] for c in held} == held and not after.get("againReq:me:Grindstone:0:opponent")
    assert "repeatProcess" not in net.unclassified


def test_without_it_the_cards_milled_decide_and_nobody_acts_before() -> None:
    net, marking = position("Grindstone", "Painter's Servant", library={"Ember": 2, "Mist": 2}, me=("Grindstone",))
    after = net.settle(net.fire(marking, MILL))
    assert after["gy:opponent"] == 2
    assert {t.id for t in net.enabled_transitions(after)} == {f"{AGAIN}:yes", f"{AGAIN}:no"}
    yes, no = net.transitions[f"{AGAIN}:yes"], net.transitions[f"{AGAIN}:no"]
    # two cards of {R, R, U, U}: they share a colour in 2 of the 6 pairs
    assert again_odds(marking, yes) == pytest.approx(1 / 3) and again_odds(marking, no) == pytest.approx(2 / 3)
    assert net.settle(net.fire(after, yes))["gy:opponent"] == 4
    assert any(t.kind == "pass" for t in net.enabled_transitions(net.settle(net.fire(after, no))))


def test_what_the_cards_share() -> None:
    net, _ = position("Grindstone", library={}, me=("Grindstone",))
    again = net.transitions[f"{AGAIN}:yes"].provenance["again"]
    assert passes_again(["Prism", "Mist"], again) and passes_again(["Prism", "Prism"], again)
    assert not passes_again(["Ember", "Mist"], again) and not passes_again(["Island", "Island"], again)
    assert not passes_again(["Ember"], again)  # the last card, alone


def test_a_card_the_test_leaves_out_may_stop_it() -> None:
    """"If two nonland cards that share a color were milled": the lands of the library stop it, coloured or not."""
    net, _ = position("Sphinx's Tutelage", "Painter's Servant", library={}, me=())
    base = "again:me:Sphinx's Tutelage:0:opponent"
    assert f"{base}:yes" in net.transitions and not [i for i in net.transitions if i.startswith(f"{base}:all")]
    assert "Island" not in net.transitions[f"{base}:yes"].provenance["again"]["traits"]


def test_each_pass_does_all_of_the_process() -> None:
    grist = "Grist, the Hunger Tide"
    net = build_petri_net([CARDS[grist], BUG, ISLAND] * 5, [ISLAND] * 20)
    yes = net.transitions[f"again:me:{grist}:0:me:yes"]
    given = {p: w.constant() for p, w in yes.outputs}
    assert given["new:me:Insect"] == 1 and given[f"loyalty:me:{grist}"] == 1  # another Insect, and one more loyalty
    assert passes_again(["Bug"], yes.provenance["again"]) and not passes_again(["Island"], yes.provenance["again"])
    assert "repeatProcess" not in net.unclassified


def test_a_process_that_reads_something_else_is_reported() -> None:
    net = build_petri_net([CARDS["Countryside Crusher"], ISLAND] * 8, [ISLAND] * 20)
    assert net.unclassified["repeatProcess"] >= 1


def test_a_game_played_out_reads_the_cards_its_order_mills() -> None:
    """The order of the library decides: red, red, then red and blue."""
    held = {"Ember": 3, "Mist": 3, "Island": 2}
    net, marking = position("Grindstone", library=held, me=("Grindstone",))
    marking["libSize:opponent"] = 8
    tree = TurnTree(WinShare(AndOrSearch(net, "me")), Counter(), [CARDS["Grindstone"], ISLAND], [RED, BLUE, GOLD, ISLAND])
    tree.root, tree.base = marking, tree.anonymes(marking)
    order = {"me": [], "opponent": ["Ember", "Ember", "Ember", "Mist", "Mist", "Mist", "Island", "Island"]}
    after = tree.pioche(net.settle(net.fire(marking, MILL)), order)
    assert after["gy:opponent"] == 4 and (after["gy:opponent:Ember"], after["gy:opponent:Mist"]) == (3, 1)
    assert after["lib:opponent"] == 4 and not after.get("againReq:me:Grindstone:0:opponent")
    assert tree.c["procedes recommences"] == 1

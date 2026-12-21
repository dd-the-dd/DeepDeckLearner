"""Dead transitions pruned at a search root: same proofs and disproofs, hidden cards kept."""

from __future__ import annotations

from typing import Any

import pytest

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.prune import closure, prune


def creature(name: str, power: int, toughness: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": str(power),
            "toughness": str(toughness), "rules": []}


MOUNTAIN = {"name": "Mountain", "typeLine": "Basic Land — Mountain", "manaCost": "", "rules": []}
WURM, OX, BEAR, ELK = creature("Wurm", 5, 5), creature("Ox", 5, 5), creature("Bear", 2, 2), creature("Elk", 3, 3)
ZAP = {"name": "Zap", "typeLine": "Instant", "manaCost": "{R}", "rules": [{
    "kind": "spellAbility", "source": {"kind": "self"},
    "declaration": {"kind": "castingDeclaration", "decisions": [
        {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
         "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
    "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 2},
                 "recipient": {"kind": "chosenTarget", "id": "target"}, "source": {"kind": "self"}}]}]}


def position(mine: list[str], *, hand: tuple[str, ...] = (), lands: int = 0,
             library: dict[str, int] | None = None) -> tuple[Any, dict[str, float]]:
    # my list holds cards this position never sees (Elk, and Ox or Zap when not in play)
    net = build_petri_net([WURM, OX, ZAP, ELK, MOUNTAIN], [BEAR, ELK])
    marking = initial_marking(net, active="me", step="main1", life=20)
    for name in mine:
        marking[f"bf:me:{name}"] = marking.get(f"bf:me:{name}", 0) + 1
    marking.update({"creatures:me": len(mine), "bf:opponent:Bear": 1, "creatures:opponent": 1,
                    "perms:opponent": 1, "startLife:opponent": 5})
    for name in hand:
        marking[f"hand:me:{name}"] = marking.get(f"hand:me:{name}", 0) + 1
        marking["hand:me"] = marking.get("hand:me", 0) + 1
    if lands:
        marking.update({"bf:me:Mountain": lands, "lands:me": lands})
    marking.update({"lib:me": 0, "lib:opponent": 0})  # a puzzle: no library unless given
    for name, n in (library or {}).items():
        marking[f"lib:me:{name}"] = n
        marking["lib:me"] = marking.get("lib:me", 0) + n
    return net, marking


@pytest.mark.parametrize(("mine", "hand", "lands", "status"), [
    (["Wurm", "Ox"], (), 0, "proven"),
    (["Wurm"], (), 0, "disproven"),
    (["Wurm"], ("Zap",), 1, "proven"),
])
def test_the_pruned_net_proves_and_disproves_what_the_full_net_does(
        mine: list[str], hand: tuple[str, ...], lands: int, status: str) -> None:
    net, marking = position(mine, hand=hand, lands=lands)
    cut = prune(net, [marking])
    assert cut.dropped > 0 and len(cut.net.transitions) + cut.dropped == len(net.transitions)
    full = AndOrSearch(net, "me").prove(marking, max_nodes=2000, max_seconds=10)
    small = AndOrSearch(cut.net, "me").prove(marking, max_nodes=2000, max_seconds=10)
    assert full.status == small.status == status
    assert [[s.transition for s in steps] for steps, _ in full.line] == \
        [[s.transition for s in steps] for steps, _ in small.line]


def test_what_the_position_can_never_reach_is_dropped() -> None:
    net, marking = position(["Wurm"])
    cut = prune(net, [marking])
    assert "attack:me:Wurm" in cut.net.transitions
    gone = {t.kind for t in net.transitions.values() if t.card == "Elk" and t.side == "me"} - \
        {t.kind for t in cut.net.transitions.values() if t.card == "Elk" and t.side == "me"}
    assert {"cast", "attack", "strike", "block"} <= gone
    assert not any(t.card == "Zap" for t in cut.net.transitions.values())


def test_a_card_my_library_may_hold_stays_though_no_card_of_it_is_named() -> None:
    net, marking = position(["Wurm"], library={"Wurm": 1})  # one card left: any card of my list
    cut = prune(net, [marking])
    assert any(t.card == "Zap" and t.kind == "cast" for t in cut.net.transitions.values())
    assert any(t.card == "Elk" and t.kind == "cast" and t.side == "me" for t in cut.net.transitions.values())


def test_the_opponents_hidden_hand_keeps_its_cards() -> None:
    net, marking = position(["Wurm"])
    marking["hand:opponent"] = 1  # one card, not named
    cut = prune(net, [marking])
    assert any(t.card == "Elk" and t.side == "opponent" and t.kind == "cast" for t in cut.net.transitions.values())


def test_a_later_position_is_covered_until_it_marks_a_place_outside_the_closure() -> None:
    net, marking = position(["Wurm"])
    cut = prune(net, [marking])
    later = AndOrSearch(cut.net, "me").my_moves.moves(marking)[0][1]
    assert cut.covers(later)
    assert not cut.covers({**marking, "hand:me:Elk": 1, "hand:me": 1})
    live, reached = closure(net, [p for p, v in marking.items() if v > 0])
    assert set(cut.net.transitions) == live and cut.reached == reached

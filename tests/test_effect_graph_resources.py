"""What a side's cards, mana and development are worth, read from the net (`resources.py`), from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.resources import Resources

ME = {"kind": "controllerOf", "object": {"kind": "self"}}
TAP = {"kind": "tap", "object": {"kind": "self"}}


def _makes(mana: Any) -> dict[str, Any]:
    return {"kind": "manaAbility", "source": {"kind": "self"}, "costs": [TAP],
            "effects": [{"kind": "addMana", "mana": mana, "player": ME}]}


def _card(name: str, kind: str, cost: str = "", *rules: Any) -> dict[str, Any]:
    return {"name": name, "typeLine": kind, "manaCost": cost, "rules": list(rules)}


def _controls(subtype: str) -> dict[str, Any]:
    return {"kind": "compare", "operator": ">=", "right": {"kind": "integer", "value": 1}, "left": {
        "kind": "countPermanents", "player": ME, "where": {"kind": "subtypeContains", "value": subtype}}}


WASTES = _card("Wastes", "Land", "", _makes("{C}"))
MINE = _card("Mine", "Land — Urza's Mine", "", _makes("{C}"))
TOWER = _card("Tower", "Land — Urza's Tower", "", _makes(
    {"kind": "conditionalMana", "condition": _controls("Mine"), "then": "{C}{C}{C}", "else": "{C}"}))
MONOLITH = _card("Monolith", "Artifact", "{2}", _makes("{C}{C}{C}"), {
    "kind": "staticAbility", "source": {"kind": "self"}, "modifiers": [{"kind": "doesNotUntap", "objects": {"kind": "self"}}]})
WALKER = _card("Walker", "Artifact", "{4}")
NET = build_petri_net([WASTES, MINE, TOWER, MONOLITH, WALKER], [WASTES, WALKER])


def _at(step: str = "end", **places: float) -> dict[str, float]:
    marking = {p: n for p, n in initial_marking(NET, active="me", step=step, life=20).items() if not p.startswith("hand:")}
    marking.update({p.replace("__", ":"): n for p, n in places.items()})
    return marking


def _worth(marking: dict[str, float]) -> float:
    return Resources(NET).cards(marking, "me")


def test_mana_that_floats_is_worth_what_it_pays_for_now_and_nothing_once_the_phase_is_over() -> None:
    hand = {"hand__me": 1, "hand__me__Walker": 1, "landDrops__me": 0}
    assert _worth(_at("main2", mana__me=4, **hand)) > _worth(_at("main2", **hand)) + 0.5
    assert _worth(_at("end", mana__me=4, **hand)) == _worth(_at("end", **hand))


def test_a_card_played_is_worth_more_than_the_same_card_kept() -> None:
    kept = _at("main1", hand__me=1, hand__me__Walker=1, mana__me=4, landDrops__me=0)
    assert _worth(_at("main1", bf__me__Walker=1, landDrops__me=0)) > _worth(kept)


def test_a_land_is_worth_the_cards_it_will_pay_for() -> None:
    hand = {"hand__me": 2, "hand__me__Walker": 2}
    values = [_worth(_at(bf__me__Wastes=n, **hand)) for n in range(4)]
    assert values == sorted(values) and values[0] < values[1] < values[3]


def test_a_land_that_makes_more_beside_another_does_so_in_the_net_and_in_its_worth() -> None:
    alone, paired = _at("main1", bf__me__Tower=1), _at("main1", bf__me__Tower=1, bf__me__Mine=1)
    more = "mana:me:Tower:0:while"
    assert not NET.enabled(alone, NET.transitions[more])
    assert NET.fire(paired, more)["mana:me"] == 3 and NET.fire(alone, "mana:me:Tower:0")["mana:me"] == 1
    hand = {"hand__me": 1, "hand__me__Walker": 1}
    assert _worth(_at(bf__me__Tower=1, bf__me__Mine=1, **hand)) > _worth(_at(bf__me__Mine=2, **hand))


def test_an_artifact_that_does_not_untap_stays_tapped() -> None:
    untap = next(t for t in NET.transitions.values() if t.kind == "pass" and any(p == "phase:me:untap" for p, _ in t.outputs))
    moved = {a for a, _ in untap.transfers}
    assert "tapped:me:Wastes" in moved and "tapped:me:Monolith" not in moved


def test_the_two_sides_are_read_the_same_way() -> None:
    mine = _at(bf__me__Wastes=2, hand__me=2)
    theirs = {**{p: n for p, n in _at().items()}, "bf:opponent:Wastes": 2.0, "hand:opponent": 2.0}
    assert Resources(NET).cards(mine, "me") > 0 and Resources(NET).cards(theirs, "opponent") > 0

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


def _instead(*costs: Any, **more: Any) -> dict[str, Any]:
    return {"kind": "keywordAbility", "source": {"kind": "self"}, "ability": {"kind": "alternativeCost", "costs": list(costs), **more}}


ISLAND = _card("Island", "Basic Land — Island", "", _makes("{U}"))
THINKER = _card("Thinker", "Artifact Creature — Wizard", "{2}{U}")
PITCHER = _card("Pitcher", "Artifact", "{3}{U}{U}", _instead(
    {"kind": "exileCard", "where": {"kind": "colorContains", "value": "Blue"}, "zone": {"kind": "hand", "player": ME}}))
LENDER = _card("Lender", "Artifact", "{4}{U}", _instead(
    {"kind": "returnPermanentToOwnersHand", "where": {"kind": "subtypeContains", "value": "Island"}}))
FREE = build_petri_net([ISLAND, WASTES, THINKER, PITCHER, LENDER], [WASTES, WALKER])


def _cost(card: str, *hand: str, **places: float) -> tuple[float, int]:
    marking = {p.replace("__", ":"): n for p, n in places.items()}
    held = {c: float((card, *hand).count(c)) for c in (card, *hand)}
    return Resources(FREE).cost("me", card, marking, held)


def test_a_card_exiled_from_the_hand_is_part_of_the_price() -> None:
    assert _cost("Pitcher") == _cost("Pitcher", "Walker") == (5.0, 0)  # (nothing blue beside it)
    assert _cost("Pitcher", "Thinker") == _cost("Pitcher", "Pitcher") == (0.0, 1)


def test_the_exiled_card_is_not_played_too() -> None:
    def worth(*hand: str) -> float:
        start = {p: n for p, n in initial_marking(FREE, active="me", step="end", life=20).items() if not p.startswith("hand:")}
        held = {f"hand:me:{c}": float(hand.count(c)) for c in hand}
        return Resources(FREE).cards({**start, **held, "hand:me": float(len(hand)), "bf:me:Island": 4.0}, "me")

    assert worth("Pitcher", "Thinker") < worth("Pitcher") + worth("Thinker") - 0.3


def test_a_land_returned_must_be_there_and_goes_back_to_the_hand() -> None:
    assert _cost("Lender") == _cost("Lender", bf__me__Wastes=1) == (5.0, 0)
    assert _cost("Lender", bf__me__Island=1) == (0.0, 0)
    way = "cast:me:Lender@alt0~returning:Island"
    start = {p: n for p, n in initial_marking(FREE, active="me", step="main1", life=20).items() if not p.startswith("hand:")}
    held = {**start, "hand:me": 1.0, "hand:me:Lender": 1.0}
    assert not FREE.enabled({**held, "bf:me:Wastes": 1.0, "lands:me": 1.0, "perms:me": 1.0}, FREE.transitions[way])
    after = FREE.fire({**held, "bf:me:Island": 1.0, "lands:me": 1.0, "perms:me": 1.0}, way)
    assert (after.get("bf:me:Island", 0), after.get("lands:me", 0), after["hand:me:Island"], after["hand:me"]) == (0, 0, 1, 1)


def test_the_cards_to_come_are_the_librarys_own() -> None:
    def worth(**library: float) -> float:
        return _worth(_at(hand__me=2, hand__me__Walker=2, **{f"lib__me__{c}": n for c, n in library.items()}))

    assert worth(Wastes=20, Walker=20) > worth(Wastes=2, Walker=38)


RITUAL = {"name": "Ritual", "typeLine": "Instant", "manaCost": "{C}", "rules": [{"kind": "spellAbility", "source": {
    "kind": "self"}, "effects": [{"kind": "addMana", "mana": "{C}{C}{C}", "player": ME}]}]}
PETAL = _card("Petal", "Artifact", "{0}", {**_makes("{C}"), "costs": [TAP, {"kind": "sacrificePermanent", "permanent": {"kind": "self"}}]})
BRIEF = build_petri_net([WASTES, RITUAL, PETAL, WALKER], [WASTES, WALKER])


def _brief(*hand: str, step: str = "end", **places: float) -> float:
    marking = {p: n for p, n in initial_marking(BRIEF, active="me", step=step, life=20).items() if not p.startswith("hand:")}
    marking.update({"hand:me": float(len(hand)), **{f"hand:me:{c}": float(hand.count(c)) for c in hand}})
    marking.update({"landDrops:me": 0.0, **{p.replace("__", ":"): n for p, n in places.items()}})
    return Resources(BRIEF).cards(marking, "me")


def test_a_spell_that_only_makes_mana_is_worth_what_it_pays_for() -> None:
    # with a Walker (4) in hand and two lands it brings it a turn or two sooner; a second one, spent for it, costs nothing
    assert _brief("Ritual", "Walker", bf__me__Wastes=2) > _brief("Walker", bf__me__Wastes=2)
    assert _brief("Ritual", "Ritual", "Ritual", "Walker", bf__me__Wastes=9) == _brief("Walker", bf__me__Wastes=9)
    # its mana is there in its phase only
    now = {"step": "main1", "bf__me__Wastes": 0}
    assert _brief("Walker", mana__me=4, **now) > _brief("Walker", mana__me=0, **now)
    assert _brief("Walker", mana__me=4) == _brief("Walker")


def test_a_permanent_used_up_for_its_mana_is_no_card_played() -> None:
    assert _brief("Walker", bf__me__Wastes=2, bf__me__Petal=1) > _brief("Walker", bf__me__Wastes=2)
    assert _brief(bf__me__Wastes=9, bf__me__Petal=1) == _brief(bf__me__Wastes=9)


def test_a_card_to_play_from_exile_counts_until_its_last_turn() -> None:
    net = build_petri_net([WASTES, WALKER], [WASTES])

    def worth(step: str, **places: float) -> float:
        start = {p: n for p, n in initial_marking(net, active="me", step=step, life=20).items() if not p.startswith("hand:")}
        return Resources(net).cards({**start, "hand:me": 0.0, "landDrops:me": 0.0, "bf:me:Wastes": 4.0, "exile:me": 1.0,
                                     **{p.replace("__", ":"): n for p, n in places.items()}}, "me")

    this, longer = {"playable__me__Walker": 1.0}, {"playable__me__Walker": 1.0, "playableNext__me__Walker": 1.0}
    assert worth("main1", **this) > worth("end", **this) == worth("end")
    assert worth("end", **longer) > worth("end")
    # not drawn yet, it is the library's average
    assert worth("main1", exileReq__me__top__now=1.0) > worth("end", exileReq__me__top__now=1.0) == worth("end")

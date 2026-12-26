"""A spell that adds mana as it resolves (Dark Ritual), and what a storm turn makes of it, from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.proof_search import AndOrSearch

ME = {"kind": "controllerOf", "object": {"kind": "self"}}
BLANK = {"name": "Blank", "typeLine": "Instant", "manaCost": "{9}", "rules": []}


def _spell(name: str, cost: str, *effects: Any, more: Any = ()) -> dict[str, Any]:
    return {"name": name, "typeLine": "Instant", "manaCost": cost, "rules": [
        {"kind": "spellAbility", "source": {"kind": "self"}, "effects": list(effects)}, *more]}


def _add(mana: Any) -> dict[str, Any]:
    return {"kind": "addMana", "mana": mana, "player": ME}


RITUAL = _spell("Ritual", "{B}", _add("{B}{B}{B}"))
STORM = _spell("Storm", "{2}{B}{B}", {"kind": "loseLife", "amount": {"kind": "integer", "value": 2}, "player": {
    "kind": "opponentsOf", "player": ME}}, more=[{"kind": "keywordAbility", "ability": {"kind": "storm"}, "source": {"kind": "self"}}])


def _hand(net: Any, life: int = 20, **cards: int) -> dict[str, float]:
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({f"hand:me:{name}": count for name, count in cards.items()})
    marking.update({"hand:me": sum(cards.values()), "mana:me": 1, "mana:me:B": 1, "startLife:opponent": life})
    return marking


def test_a_ritual_gives_its_mana() -> None:
    net = build_petri_net([RITUAL] * 4, [BLANK] * 10)
    after = net.fire(_hand(net, Ritual=1), "cast:me:Ritual")
    assert after["mana:me:B"] == after["mana:me"] == 3 and after["storm:me"] == 1


def test_an_unread_condition_counts_for_its_smaller_side() -> None:
    cabal = _spell("Cabal", "{B}", {"kind": "conditional", "condition": {"kind": "unknown"},
                                    "then": [_add("{B}{B}{B}{B}{B}")], "else": [_add("{B}{B}{B}")]})
    net = build_petri_net([cabal] * 4, [BLANK] * 10)
    assert net.fire(_hand(net, Cabal=1), "cast:me:Cabal")["mana:me:B"] == 3


def test_more_mana_for_each_of_its_own_name_in_the_graveyard() -> None:
    rite = _spell("Rite", "{B}", _add("{R}{R}"), _add({"kind": "fixedMana", "symbol": "R", "amount": {
        "kind": "countCards", "where": {"kind": "nameEquals", "value": "Rite"}, "zone": {"kind": "graveyard", "player": ME}}}))
    net = build_petri_net([rite] * 4, [BLANK] * 10)
    marking = {**_hand(net, Rite=1), "gy:me": 2, "gy:me:Rite": 2}
    assert net.fire(marking, "cast:me:Rite")["mana:me:R"] == 4


def test_mana_of_an_unread_kind_is_reported_not_guessed() -> None:
    net = build_petri_net([_spell("Odd", "{B}", _add({"kind": "chooseColors", "amount": 2}))] * 4, [BLANK] * 10)
    assert not net.fire(_hand(net, Odd=1), "cast:me:Odd").get("mana:me")
    assert net.unclassified["spellMana:unread"]


def test_rituals_into_a_storm_spell_is_a_proven_win() -> None:
    # One mana, two rituals, then the storm spell: three times two life.
    net = build_petri_net([RITUAL] * 4 + [STORM] * 4, [BLANK] * 10)
    assert AndOrSearch(net, "me").prove(_hand(net, 6, Ritual=2, Storm=1), max_seconds=10).status == "proven"
    assert AndOrSearch(net, "me").prove(_hand(net, 7, Ritual=2, Storm=1), max_seconds=10).status != "proven"


def test_hexproof_from_two_colours_does_not_stop_the_net() -> None:
    veil = _spell("Veil", "{G}", {"kind": "grantPlayerKeyword", "keyword": "hexproofFrom", "from": ["blue", "black"], "player": ME})
    assert build_petri_net([veil] * 4, [BLANK] * 10).transitions

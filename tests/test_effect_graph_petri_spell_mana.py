"""A spell that adds mana as it resolves (Dark Ritual), and what a storm turn makes of it, from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.proof_search import AndOrSearch
from deepdeck_examples.effect_graph.relaxed import Relaxation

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
    net = build_petri_net([_spell("Odd", "{B}", _add({"kind": "chosenColor", "amount": 2}))] * 4, [BLANK] * 10)
    assert not net.fire(_hand(net, Odd=1), "cast:me:Odd").get("mana:me")
    assert net.unclassified["spellMana:unread"]


def test_rituals_into_a_storm_spell_is_a_proven_win() -> None:
    # One mana, two rituals, then the storm spell: three times two life.
    net = build_petri_net([RITUAL] * 4 + [STORM] * 4, [BLANK] * 10)
    assert AndOrSearch(net, "me").prove(_hand(net, 6, Ritual=2, Storm=1), max_seconds=10).status == "proven"
    assert AndOrSearch(net, "me").prove(_hand(net, 7, Ritual=2, Storm=1), max_seconds=10).status != "proven"


def test_a_storm_spell_the_relaxed_graph_could_cast_early_counts_its_later_storm() -> None:
    # The mana is there from the start: cast at once the storm spell takes two life, after both rituals
    # six. The relaxation, which spends each card once, must not hold its first worth against it.
    net = build_petri_net([RITUAL] * 4 + [STORM] * 4, [BLANK] * 10)
    marking = {**_hand(net, 6, Ritual=2, Storm=1), "mana:me": 4, "mana:me:B": 4}
    found = Relaxation(net, "me").evaluate(marking)
    assert found.h == 4 and {"cast:me:Ritual", "cast:me:Storm", "claim:me"} <= set(found.plan)
    assert Relaxation(net, "me").evaluate({**marking, "startLife:opponent": 7}).h == float("inf")


def test_hexproof_from_two_colours_does_not_stop_the_net() -> None:
    veil = _spell("Veil", "{G}", {"kind": "grantPlayerKeyword", "keyword": "hexproofFrom", "from": ["blue", "black"], "player": ME})
    assert build_petri_net([veil] * 4, [BLANK] * 10).transitions


def _named(net: Any, prefix: str) -> set[str]:
    return {t.removeprefix(prefix) for t in net.transitions if t.startswith(prefix) and "@" not in t}


def test_mana_in_any_combination_is_one_cast_per_choice_of_the_colours_the_deck_asks_for() -> None:
    morph = _spell("Morph", "{1}{B}", _add({"kind": "chooseColors", "amount": 2}))
    red = _spell("Bolt", "{R}")
    net = build_petri_net([morph] * 4 + [red] * 4, [BLANK] * 10)
    assert _named(net, "cast:me:Morph") == {":BB", ":BR", ":RR"}
    after = net.fire({**_hand(net, Morph=1), "mana:me": 2, "mana:me:B": 2}, "cast:me:Morph:BR")
    assert (after["mana:me"], after["mana:me:B"], after["mana:me:R"]) == (2, 1, 1)


def test_a_mode_that_counts_the_opponents_hand_gives_that_much_mana() -> None:
    def mode(value: str, *then: Any) -> dict[str, Any]:
        return {"kind": "conditional", "then": list(then), "condition": {
            "kind": "selectionContains", "value": value, "selection": {"kind": "decisionResult", "decisionId": "modes"}}}

    will = _spell("Will", "{B}", mode("one", _add({"kind": "fixedMana", "symbol": "R", "amount": {
        "kind": "countCards", "where": None, "zone": {"kind": "hand", "player": {"kind": "chosenTarget", "id": "one:player"}}}})),
        mode("two", {"kind": "drawCards", "count": {"kind": "integer", "value": 3}, "player": ME}))
    will["rules"][0]["declaration"] = {"kind": "castingDeclaration", "decisions": [{
        "kind": "chooseModes", "id": "modes", "options": ["one", "two"], "minimum": 1, "maximum": {
            "kind": "conditionalValue", "condition": {"kind": "unknown"},
            "ifTrue": {"kind": "integer", "value": 2}, "ifFalse": {"kind": "integer", "value": 1}}}]}
    net = build_petri_net([will] * 4, [BLANK] * 10)
    assert _named(net, "cast:me:Will") == {"#one", "#two"}
    marking = {**_hand(net, Will=1), "hand:opponent": 6}
    assert net.fire(marking, "cast:me:Will#one")["mana:me:R"] == 6
    assert not net.fire(marking, "cast:me:Will#two").get("mana:me:R")


DIAMOND = {"name": "Diamond", "typeLine": "Artifact", "manaCost": "{0}", "rules": [{
    "kind": "manaAbility", "source": {"kind": "self"}, "effects": [_add({"kind": "chooseColor", "amount": 3})],
    "costs": [{"kind": "discardHand", "player": ME}, {"kind": "sacrificePermanent", "permanent": {"kind": "self"}}]}]}


def test_three_mana_of_one_colour_for_the_whole_hand() -> None:
    net = build_petri_net([DIAMOND] * 4 + [RITUAL] * 4 + [STORM] * 4, [BLANK] * 10)
    assert _named(net, "mana:me:Diamond:0") == {f":{c}" for c in "WUBRG"}
    marking = net.fire(_hand(net, Diamond=1, Ritual=2, Storm=1), "cast:me:Diamond")
    after = net.fire(marking, "mana:me:Diamond:0:B")
    assert after["mana:me:B"] == 4 and not after.get("hand:me") and not after.get("hand:me:Ritual")
    assert after["gy:me:Ritual"] == 2 and after["gy:me:Storm"] == 1 and after["gy:me"] == 4
    empty = net.fire(_hand(net, Diamond=1), "cast:me:Diamond")
    assert net.enabled(empty, net.transitions["mana:me:Diamond:0:B"])  # an empty hand pays too


def test_a_permanent_that_lets_me_cast_for_no_mana() -> None:
    def knows(name: str, players: Any, where: Any = None) -> dict[str, Any]:
        return {"name": name, "typeLine": "Enchantment", "manaCost": "{7}{U}{U}{U}", "rules": [{
            "kind": "staticAbility", "source": {"kind": "self"}, "modifiers": [{
                "kind": "castingPermission", "players": players, "sourceZone": "hand", "where": where,
                "asThoughFlash": False, "withoutPayingManaCost": True}]}]}

    net = build_petri_net([knows("Omni", ME)] * 4 + [STORM] * 4 + [_spell("Fire", "{X}{R}")] * 4, [BLANK] * 10)
    free = "cast:me:Storm@free:Omni"
    marking = {**_hand(net, Storm=1), "mana:me": 0, "mana:me:B": 0}
    assert not net.enabled(marking, net.transitions[free])
    assert net.enabled({**marking, "bf:me:Omni": 1, "perms:me": 1}, net.transitions[free])
    assert not any("@free" in t for t in net.transitions if "Fire" in t or ":opponent:" in t)
    both = build_petri_net([knows("Omni", {"kind": "eachPlayer"}, {"kind": "cardTypeContains", "value": "Creature"})] * 4
                           + [STORM] * 4, [{**BLANK, "name": "Bear", "typeLine": "Creature", "power": 2, "toughness": 2}] * 10)
    assert "cast:opponent:Bear@free:Omni (me)" in both.transitions and free not in both.transitions

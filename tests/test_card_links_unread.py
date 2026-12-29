"""Every effect of a card is in a row, or neutral, or said unread: the second reading of its Rule IR."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Any

from deepdeck_examples.deck_insights.card_links import card_links, unread_parts

ME = {"kind": "controllerOf", "object": {"kind": "self"}}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}
GRAVEYARD = {"kind": "graveyard", "player": ME}
PLAY = {"kind": "battlefield", "player": ME, "tapped": False}


def _card(*rules: dict[str, Any], text: str = "", line: str = "Sorcery") -> dict[str, Any]:
    return {"name": "Test Card", "typeLine": line, "manaCost": "{1}{B}", "oracleText": text, "rules": list(rules)}


def _spell(*effects: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {"kind": "spellAbility", "source": {"kind": "self"}, "effects": list(effects), **more}


def _moves(card: dict[str, Any]) -> set[tuple[str, str]]:
    return {(r["other"], r["hub"]) for r in card_links(card) if r["arc"] == "put" and r["other"] and r["rule"] >= 0}


def test_a_card_is_followed_through_a_binding() -> None:
    top = {"kind": "bind", "id": "top", "value": {"kind": "graveyardEndCards", "where": CREATURE, "zone": GRAVEYARD}}
    card = _card(_spell(top, {"kind": "moveCards", "cards": {"kind": "boundObjects", "binding": "top"}, "to": PLAY}))
    row = next(r for r in card_links(card) if r["hub"] == "me:graveyard" and r["arc"] == "take")
    assert (row["other"], row["filter"]) == ("me:battlefield", CREATURE)
    assert unread_parts(card) == []


def test_a_card_that_may_return_itself_says_so() -> None:
    move = {"kind": "moveCards", "cards": {"kind": "self"}, "from": GRAVEYARD, "to": PLAY}
    rule = {"kind": "triggeredAbility", "triggerZone": "graveyard", "event": {"kind": "stepBegan", "step": "upkeep"},
            "effects": [{"kind": "optionalEffects", "effects": [move]}]}
    own = [r for r in card_links(_card(rule, line="Creature — Spirit")) if r["rule"] == 0 and r["other"] == "me:battlefield"]
    assert own and all(r["object"]["name"] == "Test Card" for r in own)


def test_when_you_do_is_read() -> None:
    choice = {"kind": "chooseTargets", "id": "t", "candidates": {"kind": "cards", "where": CREATURE, "zone": GRAVEYARD}}
    then = {"kind": "createReflexiveTrigger", "ability": {"kind": "triggeredAbility", "declaration": {"decisions": [choice]}, "effects": [
        {"kind": "moveCards", "cards": {"kind": "chosenTargets", "id": "t"}, "to": PLAY}]}}
    card = _card(_spell({"kind": "optionalAction", "action": {"kind": "drawCards", "count": {"kind": "integer", "value": 1}, "player": ME},
                         "onPerformed": [then]}))
    assert ("me:graveyard", "me:battlefield") in _moves(card)


def test_all_graveyards_are_everyones() -> None:
    zone = {"kind": "graveyard", "players": {"kind": "eachPlayer"}}
    card = _card(_spell({"kind": "moveCards", "cards": {"kind": "cardsInZone", "zone": zone}, "to": {"kind": "exile"}}))
    assert {r["hub"] for r in card_links(card) if r["arc"] == "take" and r["rule"] == 0} == {"me:graveyard", "opponent:graveyard"}


def test_both_halves_of_a_card_are_read() -> None:
    draw = {"kind": "drawCards", "count": {"kind": "integer", "value": 1}, "player": ME}
    halves = [{"name": "One", "rules": [_spell({"kind": "mill", "count": {"kind": "integer", "value": 2}, "player": ME})]},
              {"name": "Two", "rules": [_spell(draw)]}]
    assert {("me:library", "me:graveyard"), ("me:library", "me:hand")} <= _moves(_card({"kind": "rulesMarker", "splitFaces": halves}))


def test_the_colours_of_mana_are_kept() -> None:
    def colours(mana: Any) -> str | None:
        rule = {"kind": "manaAbility", "costs": [], "effects": [{"kind": "addMana", "mana": mana, "player": ME}]}
        return next(r["mana"] for r in card_links(_card(rule, line="Artifact")) if r["hub"] == "me:mana" and r["arc"] == "put")

    assert colours("{R}{R}") == "R"
    assert colours({"kind": "chooseOne", "options": ["{G}", "{U}"]}) == "UG"
    assert colours({"kind": "chooseColor", "amount": 1}) == "WUBRG"
    assert colours({"kind": "chooseCommanderColor", "amount": 1}) is None
    basic = {"name": "Test Land", "typeLine": "Basic Land — Island", "oracleText": "", "rules": []}
    assert [r["mana"] for r in card_links(basic) if r["hub"] == "me:mana"] == ["U"]


def test_a_cost_keeps_the_filter_of_its_choice() -> None:
    choice = {"kind": "chooseObjects", "id": "c", "candidates": {"kind": "permanents", "where": {"kind": "subtypeContains", "value": "Forest"}}}
    rule = {"kind": "activatedAbility", "declaration": {"decisions": [choice]}, "effects": [{"kind": "addMana", "mana": "{G}", "player": ME}],
            "costs": [{"kind": "returnPermanentToOwnersHand", "permanent": {"kind": "chosenObject", "id": "c"}}]}
    row = next(r for r in card_links(_card(rule, line="Creature — Elf")) if r["how"] == "returnPermanentToOwnersHand")
    assert row["filter"] == {"kind": "subtypeContains", "value": "Forest"}


def test_nothing_unread_is_silent() -> None:
    assert unread_parts(_card(_spell({"kind": "somethingNew"}))) == ["somethingNew"]
    assert unread_parts(_card(_spell())) == ["rules[0]"]
    assert unread_parts(_card(text="First paragraph.\nSecond paragraph.")) == ["text"]
    strange = {"kind": "triggeredAbility", "event": {"kind": "unheardOf"}, "effects": [{"kind": "addMana", "mana": "{G}", "player": ME}]}
    assert unread_parts(_card(strange, line="Creature — Elf")) == ["event:unheardOf"]


def test_what_happens_if_you_decline_and_who_pays() -> None:
    land = {"kind": "moveCards", "cards": {"kind": "cardsInZone", "zone": {"kind": "hand", "player": ME}}, "to": PLAY}
    declined = _spell({"kind": "optionalAction", "action": {"kind": "gainLife", "amount": {"kind": "integer", "value": 1}, "player": ME},
                       "onDeclined": [land]})
    assert ("me:hand", "me:battlefield") in _moves(_card(declined))
    theirs = {"kind": "tryPayCost", "cost": {"kind": "payMana", "manaCost": "{3}"}, "player": {"kind": "opponentsOf", "player": ME}}
    assert not [r for r in card_links(_card(_spell(theirs))) if r["hub"] == "me:mana"]


def test_lifelink_gains_life_and_an_answer_says_where_the_card_goes() -> None:
    keywords = {"kind": "keywordAbilityGroup", "abilities": [{"kind": "lifelink"}, {"kind": "somethingNew"}]}
    card = _card(keywords, line="Creature — Cat")
    assert [r["how"] for r in card_links(card) if r["hub"] == "me:life" and r["arc"] == "put"] == ["lifelink"]
    assert unread_parts(card) == ["keyword:somethingNew"]
    asks = {"kind": "conditional", "condition": {"kind": "hasKeyword", "value": "lifelink"}, "then": []}
    assert not [r for r in card_links(_card(_spell(asks))) if r["how"] == "lifelink"]
    target = {"kind": "chooseTargets", "id": "t", "candidates": {"kind": "permanents", "where": CREATURE}}
    bounce = _spell({"kind": "returnToOwnersHand", "permanent": {"kind": "chosenTarget", "id": "t"}}, declaration={"decisions": [target]})
    assert [r["other"] for r in card_links(_card(bounce)) if r["direction"] == "answers"] == ["opponent:hand"]


def test_counters_it_arrives_with_and_life_paid_beside_a_card() -> None:
    arrives = {**PLAY, "enterWithCounters": [{"counter": "+1/+1", "count": {"kind": "integer", "value": 1}}]}
    top = {"kind": "bind", "id": "top", "value": {"kind": "graveyardEndCards", "where": CREATURE, "zone": GRAVEYARD}}
    back = _card(_spell(top, {"kind": "moveCards", "cards": {"kind": "boundObjects", "binding": "top"}, "to": arrives}))
    assert [(r["how"], r["amount"]) for r in card_links(back) if r["hub"] == "me:counters:+1/+1"] == [("putEnteringCounters", 1)]
    assert ("me:graveyard", "me:battlefield") in _moves(back)
    costs = [{"kind": "payLife", "amount": {"kind": "integer", "value": 1}, "player": ME},
             {"kind": "exileCard", "where": {"kind": "colorContains", "value": "Blue"}, "zone": {"kind": "hand", "player": ME}}]
    free = _card({"kind": "keywordAbility", "ability": {"kind": "alternativeCost", "costs": costs}}, line="Instant")
    assert {r["hub"] for r in card_links(free) if r["arc"] == "take" and r["rule"] == 0} == {"me:life", "me:hand"}


def _reordered(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _reordered(value[key]) for key in reversed(value)}
    return [_reordered(one) for one in value] if isinstance(value, list) else value


def test_the_order_of_the_keys_changes_nothing() -> None:
    lands = {"kind": "countPermanents", "player": ME, "where": {"kind": "cardTypeContains", "value": "Land"}}
    artifacts = {"kind": "compare", "left": {**lands, "where": {"kind": "cardTypeContains", "value": "Artifact"}}, "operator": ">=",
                 "right": {"kind": "integer", "value": 3}}
    tap = {"kind": "manaAbility", "activationCondition": artifacts, "costs": [], "effects": [
        {"kind": "addMana", "amount": lands, "mana": "{C}", "player": ME}]}
    chosen = {"kind": "activatedAbility", "effects": [{"kind": "drawCards", "count": {"kind": "integer", "value": 1}, "player": ME}], "costs": [
        {"kind": "removeCounters", "permanent": {"kind": "self"}, "counter": {"kind": "decisionResult", "decisionId": "c"},
         "count": {"kind": "integer", "value": 1}}]}
    card = _card(tap, chosen, line="Land")
    assert card_links(_reordered(card)) == card_links(card)
    assert unread_parts(_reordered(card)) == unread_parts(card)
    assert not [r["hub"] for r in card_links(card) if "{" in r["hub"]]


def test_reading_a_card_loads_no_pilot_nor_client() -> None:
    code = ("import sys, deepdeck_examples.deck_insights.card_links\n"
            "print([m for m in sys.modules if m.startswith(('deepdeck_agent', 'deepdeck_examples.strategic', 'deepdeck_examples.alexios'))])")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True, env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
    assert done.stdout.strip() == "[]"


def test_a_move_written_where_no_one_looks_is_said_unread() -> None:
    draw = {"kind": "drawCards", "count": {"kind": "integer", "value": 1}, "player": ME}
    assert unread_parts(_card(_spell({"kind": "conditional", "somewhereNew": [draw]}))) == ["drawCards"]
    theirs = {"kind": "tryPayCost", "cost": {"kind": "payMana", "manaCost": "{3}"}, "player": {"kind": "opponentsOf", "player": ME}}
    assert unread_parts(_card(_spell(theirs))) == []
    given_away = {"kind": "gainControlPermanent", "permanent": {"kind": "self"}, "player": {"kind": "opponentsOf", "player": ME}}
    assert unread_parts(_card(_spell(given_away))) == ["gainControlPermanent"]

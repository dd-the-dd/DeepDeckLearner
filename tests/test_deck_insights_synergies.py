"""Card links as rows, and the synergies read from them."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from deepdeck_examples.deck_insights.card_links import FIELDS, card_links, incidence, network
from deepdeck_examples.deck_insights.synergies import _counted, synergies

CARDS = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf8"))["cards"]
BLANK = {"name": "Blank", "typeLine": "Enchantment", "manaCost": "{1}{G}",
         "rules": [{"kind": "keywordAbility", "ability": {"kind": "flash"}, "source": {"kind": "self"}}]}
REANIMATOR = {"Animate Dead": 4, "Entomb": 4, "Griselbrand": 4, "Force of Will": 4}


def _deck(quantities: dict[str, int]) -> list[dict]:
    return [*(dict(CARDS[name], quantity=n) for name, n in quantities.items()), dict(CARDS["Bayou"], quantity=24), dict(BLANK, quantity=20)]


def test_rows_are_flat_stable_and_survive_a_table() -> None:
    for name, card in CARDS.items():
        rows = card_links(card)
        assert rows == card_links(card)
        assert all(set(row) == set(FIELDS) and row["card"] == name for row in rows)
        assert len({row["n"] for row in rows}) == len(rows)
        assert json.loads(json.dumps(rows)) == rows


def test_a_network_is_the_rows_of_its_cards() -> None:
    hubs = network([row for name in REANIMATOR for row in card_links(CARDS[name])])
    assert "Animate Dead" in {row["card"] for row in hubs["me:graveyard"]["consumes"]}
    assert "Entomb" in {row["card"] for row in hubs["me:graveyard"]["produces"]}


def test_incidence_has_both_ends_of_a_move() -> None:
    signs = {(e["place"], e["weight"]) for e in incidence(card_links(CARDS["Entomb"])) if e["arc"] in {"take", "put"}}
    assert ("me:library", -1) in signs and ("me:graveyard", 1) in signs


def test_reanimation_is_the_first_synergy() -> None:
    found = synergies(_deck(REANIMATOR))
    assert (found["kind"], found["version"]) == ("synergies", 1)
    json.dumps(found)
    first = next(i for i in found["items"] if i["type"] in {"pair", "package"})
    assert {"Animate Dead", "Griselbrand"} <= set(first["cards"])
    assert all(0.0 <= i["score"] <= 1.0 for i in found["items"])


def test_an_answer_is_not_useless() -> None:
    kinds = {i["type"] for i in synergies(_deck(REANIMATOR))["items"] if "Force of Will" in i["cards"]}
    assert "answers" in kinds and "does little here" not in kinds


def test_a_card_nothing_feeds_is_told() -> None:
    items = synergies(_deck({"Animate Dead": 4}))["items"]
    assert any(i["type"] == "does little here" and i["cards"] == ["Animate Dead"] for i in items)


@pytest.mark.parametrize("quantities", [REANIMATOR, {"Emry, Lurker of the Loch": 4, "Goblin Engineer": 4}])
def test_stored_rows_give_the_same_result(quantities: dict[str, int]) -> None:
    deck = _deck(quantities)
    stored = json.loads(json.dumps({card["name"]: card_links(card) for card in deck}))
    assert synergies(deck, links=stored)["items"] == synergies(deck)["items"]


def test_a_card_without_rules_is_unread() -> None:
    found = synergies([*_deck(REANIMATOR), {"name": "Unknown", "typeLine": "Artifact", "manaCost": "{1}", "quantity": 1}])
    assert found["unread"] == ["Unknown"]
    assert not any(i["type"] == "does little here" and "Unknown" in i["cards"] for i in found["items"])


SELF = {"kind": "self"}
CREATURE = {"kind": "cardTypeContains", "value": "Creature"}


def _card(name: str, line: str, cost: str, rules: list[dict], quantity: int = 4, **more: object) -> dict:
    return {"name": name, "typeLine": line, "manaCost": cost, "rules": [{"source": SELF, **r} for r in rules], "quantity": quantity, **more}


MILLER = _card("Miller", "Creature — Octopus", "{1}{U}", [{
    "kind": "triggeredAbility", "event": {"kind": "becameTarget", "object": SELF, "targetingStackObject": {"kind": "stackItems"}},
    "effects": [{"kind": "mill", "count": {"kind": "integer", "value": 3}, "player": {"kind": "controllerOf", "object": SELF}}]}],
    power="1", toughness="1")
BLADE = {cost: _card(f"Blade {cost}", "Artifact — Equipment", "{1}", [{
    "kind": "keywordAbility", "ability": {"kind": "equip", "costs": [{"kind": "payMana", "manaCost": cost}]}}]) for cost in ("{0}", "{2}")}
LAND = dict(CARDS["Bayou"], quantity=20)


def _titles(found: dict, *kinds: str) -> list[str]:
    return [i["title"] for i in found["items"] if i["type"] in kinds]


def test_one_entry_per_copy_is_not_counted_twice() -> None:
    whole = _deck(REANIMATOR)
    each = [card for card in whole for _ in range(card["quantity"])]  # the Engine's compiled list
    assert synergies(each)["items"] == synergies(whole)["items"]
    for item in synergies(each)["items"]:
        assert sum(item["evidence"].get("suppliers", {}).values()) <= 60


def test_two_printings_of_a_card_add_up() -> None:
    per_copy = [{"name": "A", "quantity": 3, "entryId": "a"}] * 3 + [{"name": "A", "quantity": 1, "entryId": "b"}]
    assert _counted(per_copy) == {"A": 4}
    assert _counted([{"name": "A", "quantity": 3}, {"name": "B"}]) == {"A": 3, "B": 1}


def test_a_trigger_targeted_for_free_is_an_engine() -> None:
    free = synergies([MILLER, BLADE["{0}"], dict(CARDS["Animate Dead"], quantity=4), LAND])
    assert any("for free" in t and "Miller" in t and "Blade {0}" in t for t in _titles(free, "pair", "package"))
    paid = synergies([MILLER, BLADE["{2}"], dict(CARDS["Animate Dead"], quantity=4), LAND])
    assert not any("for free" in t for t in _titles(paid, "pair", "package"))


def test_rituals_pay_for_a_storm_turn_and_lands_do_not() -> None:
    grape = dict(CARDS["Grapeshot"], quantity=4)
    ritual = _card("Ritual", "Instant", "{R}", [{"kind": "spellAbility", "effects": [
        {"kind": "addMana", "mana": "{R}{R}{R}", "player": {"kind": "controllerOf", "object": SELF}}]}], 8)
    assert any("Ritual pay" in t and "Grapeshot" in t for t in _titles(synergies([grape, ritual, LAND]), "package", "pair"))
    assert not any("storm" in t for t in _titles(synergies([grape, dict(BLANK, quantity=8), LAND]), "package", "pair"))


def test_nobody_carries_a_plan_that_was_not_understood() -> None:
    found = synergies([dict(BLANK, quantity=40), LAND])
    assert found["plan"]["understood"] is False and found["plan"]["reason"]
    assert not _titles(found, "carries the plan")
    assert synergies([card for card in _deck(REANIMATOR) if card["name"] != "Blank"])["plan"] == {"understood": True, "reason": ""}


def test_no_card_is_said_to_be_in_no_way_to_win() -> None:
    found = synergies(_deck(REANIMATOR))
    assert not any("in 0 of" in t for t in _titles(found, "carries the plan"))
    entomb = [i for i in found["items"] if i["type"] == "carries the plan" and i["cards"] == ["Entomb"]]
    assert all(i["evidence"]["ways"] or i["evidence"]["findsFor"] for i in entomb)

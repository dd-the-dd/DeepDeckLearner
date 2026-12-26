"""Card links as rows, and the synergies read from them."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from deepdeck_examples.deck_insights.card_links import FIELDS, card_links, incidence, network
from deepdeck_examples.deck_insights.synergies import synergies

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

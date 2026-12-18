from __future__ import annotations

from deepdeck_agent import Card

from deepdeck_examples.strategic_graph import card_tags


def _card(name: str, type_line: str, rules: list, power: int = 0) -> dict:
    return {"instanceId": name, "definition": {"name": name, "typeLine": type_line, "rules": rules,
                                               "power": power, "manaValue": 2}}


def test_a_card_keeps_its_tags_when_asked_again_and_another_card_gets_its_own():
    removal = _card("a", "Instant", [{"kind": "destroyPermanent"}])
    draw = _card("b", "Sorcery", [{"kind": "drawCard"}])
    first = card_tags(removal)
    assert "removal" in first and "spell" in first
    assert card_tags(removal) == first
    assert card_tags(Card(removal)) == first
    assert "card_draw" in card_tags(draw) and "removal" not in card_tags(draw)
    # A new object with other content is read afresh, never served another card's tags.
    assert "removal" not in card_tags(_card("a", "Instant", [{"kind": "drawCard"}]))


def test_an_infect_body_gets_poison_only_while_its_power_is_positive():
    raw = _card("c", "Creature", [{"kind": "infect"}], power=2)
    assert "poison" in card_tags(Card(raw))
    raw["powerModifier"] = -2
    assert "poison" not in card_tags(Card(raw))

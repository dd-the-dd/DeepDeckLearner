"""A spell that sends itself somewhere as it resolves is never in the graveyard: in the rows and in the net."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from deepdeck_examples.deck_insights.card_links import card_links
from deepdeck_examples.effect_graph.petri_builder import build_petri_net

CARDS = json.loads((Path(__file__).parent / "fixtures" / "card_ir.json").read_text(encoding="utf8"))["cards"]
SELF: dict[str, Any] = {"kind": "self"}
MINE = {"kind": "controllerOf", "object": SELF}
OWNED = {"kind": "ownerOf", "object": SELF}
DRAW = {"kind": "drawCards", "count": {"kind": "integer", "value": 1}, "player": MINE}


def spell(*effects: dict[str, Any], **more: Any) -> dict[str, Any]:
    return {"name": "A Spell", "typeLine": "Sorcery", "manaCost": "{U}", "quantity": 4,
            "rules": [{"kind": "spellAbility", "effects": [DRAW, *effects], "source": SELF}, *more.get("rules", [])]}


def itself_to(zone: str) -> dict[str, Any]:
    return {"kind": "moveCards", "cards": SELF, "to": {"kind": zone, "player": OWNED}}


def goes(card: dict[str, Any]) -> list[tuple[str, bool]]:
    """Where it goes from the stack, and whether only sometimes."""
    return [(r["hub"], r["condition"] is not None) for r in card_links(card) if r["how"] == "resolves"]


def put(card: dict[str, Any]) -> set[str]:
    """The zones its cast puts a card of its name in."""
    net = build_petri_net([card], [])
    casts = [t for t in net.transitions.values() if t.id.startswith(f"cast:me:{card['name']}")]
    assert casts
    assert not any(place.startswith("gy:") for t in casts for place, _ in t.inputs)
    return {place.split(":")[0] for t in casts for place, _ in t.outputs if place.endswith(f":{card['name']}")}


def test_a_spell_that_sends_itself_away_is_never_in_the_graveyard() -> None:
    for zone in ("exile", "library", "hand"):
        card = spell(itself_to(zone))
        assert goes(card) == [(f"me:{zone}", False)]
        assert not any(r["hub"] == "me:graveyard" for r in card_links(card))
    assert goes(CARDS["Burning Wish"]) == [("me:exile", False)]
    assert goes(spell()) == [("me:graveyard", False)]
    assert goes(spell(rules=[{"kind": "keywordAbility", "ability": {"kind": "rebound"}}])) == [("me:exile", False)]


def test_the_net_puts_it_where_it_goes() -> None:
    assert put(spell()) == {"gy"}
    assert put(spell(itself_to("library"))) == {"lib"}
    assert put(spell(itself_to("hand"))) == {"hand"}
    assert put(spell(itself_to("exile"))) == set()  # (exile counts its cards, without their names)


def test_a_return_on_a_condition_leaves_both_ways() -> None:
    more = {"kind": "compare", "left": {"kind": "integer", "value": 1}, "operator": ">", "right": {"kind": "integer", "value": 0}}
    card = spell({"kind": "conditional", "condition": more, "then": [{"kind": "returnToOwnersHand", "object": SELF}]})
    assert goes(card) == [("me:graveyard", False), ("me:hand", True)]


def test_a_creature_with_an_adventure_enters_the_battlefield() -> None:
    card = {"name": "Knight // Quest", "typeLine": "Creature — Human // Instant — Adventure", "manaCost": "{1}{U}", "rules": []}
    assert goes(card) == [("me:battlefield", False)]


def test_a_card_that_moves_itself_says_so() -> None:
    back = {"kind": "moveCards", "to": {"kind": "hand", "player": OWNED}}
    rules = [{"kind": "triggeredAbility", "event": {"kind": "permanentDied", "object": SELF}, "source": SELF,
              "effects": [{**back, "cards": {"kind": "triggeringCard"}}]},
             {"kind": "triggeredAbility", "event": {"kind": "enterBattlefield", "object": SELF}, "source": SELF,
              "effects": [{"kind": "returnToOwnersHand", "object": SELF}]}]
    rows = card_links({"name": "Revenant", "typeLine": "Creature — Spirit", "manaCost": "{1}{B}", "rules": rules})
    own = {(r["hub"], r["arc"], r["rule"]) for r in rows if r["rule"] >= 0 and r["object"]}
    assert own == {("me:graveyard", "take", 0), ("me:hand", "put", 0), ("me:battlefield", "take", 1), ("me:hand", "put", 1)}

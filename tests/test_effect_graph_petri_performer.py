"""Effects another player performs (`performer`): the rules may leave the effect's own `player` as the
source's controller, and the card is still drawn, or the life lost, by the performer. Hand-built IR."""

from __future__ import annotations

import copy
from typing import Any

from deepdeck_examples.effect_graph.performers import with_performers
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
AIMED = {"kind": "chosenTarget", "id": "targetPlayer"}
NAMED = {"kind": "chosenCardName", "decisionId": "cardName"}
TARGET_OPPONENT = {"kind": "castingDeclaration", "decisions": [
    {"kind": "chooseTargets", "id": "targetPlayer", "minimum": 1, "maximum": 1, "candidates": {
        "kind": "players", "where": {"kind": "isOpponentOf", "player": YOU}}}]}
OX = {"name": "Ox", "typeLine": "Creature — Ox", "manaCost": "{2}", "power": "2", "toughness": "2", "rules": []}


def _spell(name: str, *effects: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Sorcery", "manaCost": "{1}", "rules": [
        {"kind": "spellAbility", "source": SELF, "declaration": TARGET_OPPONENT, "effects": list(effects)}]}


ERASE = _spell(
    "Erase",
    {"kind": "chooseCardName", "id": "cardName", "player": YOU},
    {"kind": "chooseCards", "id": "searched", "minimum": 0, "maximum": 4, "player": YOU,
     "from": {"kind": "union", "sets": [{"kind": "cardsInZone", "where": NAMED, "zone": {"kind": zone, "player": AIMED}}
                                        for zone in ("graveyard", "hand", "library")]}},
    {"kind": "moveCards", "bind": "exiled", "cards": {"kind": "decisionResult", "decisionId": "searched"},
     "to": {"kind": "exile", "player": AIMED}},
    {"kind": "shuffleZone", "performer": AIMED, "zone": {"kind": "library", "player": YOU}},
    {"kind": "drawCards", "performer": AIMED, "player": YOU,
     "count": {"kind": "countObjects", "objects": {"kind": "boundObjects", "binding": "exiled#from:hand"}}})
GIFT = _spell("Gift", {"kind": "drawCards", "performer": AIMED, "player": YOU, "count": {"kind": "integer", "value": 2}})
BLESSING = _spell("Blessing", {"kind": "gainLife", "performer": AIMED, "player": YOU,
                               "amount": {"kind": "integer", "value": 3}})


def test_a_draw_the_target_performs_after_a_named_search_is_theirs() -> None:
    net = build_petri_net([ERASE] * 10, [OX] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Erase": 1, "mana:me": 1, "mana:me:C": 1,
                    "hand:opponent": 3, "hand:opponent:Ox": 2})
    after = net.fire(marking, "cast:me:Erase#named:Ox@hand")
    assert after.get("drawReq:opponent") == 2 and not after.get("drawReq:me")
    assert after.get("exile:opponent:Ox") == 2 and after.get("hand:opponent") == 1


def test_a_plain_draw_the_target_performs_is_theirs() -> None:
    net = build_petri_net([GIFT] * 10, [OX] * 10)
    draws = {p for p, _ in net.transitions["cast:me:Gift"].outputs if p.startswith("drawReq:")}
    assert draws == {"drawReq:opponent"}


def test_life_the_target_gains_is_theirs() -> None:
    net = build_petri_net([BLESSING] * 10, [OX] * 10)
    gained = {p for p, _ in net.transitions["cast:me:Blessing"].outputs if p.startswith("lifeGained:")}
    assert gained == {"lifeGained:opponent"}


def test_only_effects_with_another_performer_are_rewritten() -> None:
    assert with_performers(OX) is OX
    each = {"kind": "loseLife", "performer": {"kind": "boundValue", "id": "each"}, "player": YOU}
    choice = {"kind": "chooseCards", "performer": AIMED, "player": YOU}
    assert with_performers(each) is each and with_performers(choice) is choice
    before = copy.deepcopy(GIFT)
    draw = with_performers(GIFT)["rules"][0]["effects"][0]
    assert draw["player"] == AIMED and before == GIFT
    bare = with_performers({"kind": "mill", "performer": AIMED, "count": {"kind": "integer", "value": 1}})
    assert bare["player"] == AIMED

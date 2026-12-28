"""Prowess, a transformed card's back face, and abilities of a source in combat, read from hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

SELF = {"kind": "self"}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
SPARK: dict[str, Any] = {  # a noncreature spell: you gain 1 life
    "name": "Spark", "typeLine": "Instant", "manaCost": "{R}",
    "rules": [{"kind": "spellAbility", "source": SELF, "effects": [
        {"kind": "gainLife", "amount": {"kind": "integer", "value": 1},
         "player": {"kind": "controllerOf", "object": SELF}}]}]}
MONK: dict[str, Any] = {"name": "Monk", "typeLine": "Creature — Monk", "manaCost": "{R}", "power": "1",
                        "toughness": "1", "rules": [{"kind": "keywordAbility", "source": SELF,
                                                     "ability": {"kind": "prowess"}}]}
SEEKER: dict[str, Any] = {  # front 2/1; back 3/2 with prowess, which the front does not have
    "name": "Seeker // Sage", "typeLine": "Creature — Human", "manaCost": "{1}{U}", "power": "2", "toughness": "1",
    "rules": [{"kind": "keywordAbility", "source": SELF, "ability": {"kind": "prowess"}, "activeFaceIndex": 1},
              {"kind": "rulesMarker", "text": "Transformable card faces.", "transformFaces": [
                  {"name": "Seeker", "typeLine": "Creature — Human Rogue", "manaCost": "{1}{U}", "power": "2",
                   "toughness": "1"},
                  {"name": "Sage", "typeLine": "Creature — Human Wizard", "manaCost": "", "power": "3",
                   "toughness": "2"}]}]}
BRUTE: dict[str, Any] = {  # {R}: this creature gets +1/+0 until end of turn (no {T})
    "name": "Brute", "typeLine": "Creature — Ogre", "manaCost": "{2}{R}", "power": "3", "toughness": "3",
    "rules": [{"kind": "activatedAbility", "source": SELF, "costs": [{"kind": "payMana", "manaCost": "{R}"}],
               "effects": [{"kind": "modifyPowerToughness", "object": SELF, "duration": {"kind": "untilEndOfCurrentTurn"},
                            "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 0}}]}]}


def _ready(marking: Any, **places: float) -> Any:
    marking.update({"mana:me": 1, "mana:me:R": 1, **places})
    return marking


def test_prowess_pumps_on_a_noncreature_spell_only() -> None:
    net = build_petri_net([SPARK] * 10 + [MONK] * 5 + [BEAR] * 5, [BEAR] * 20)
    spark = net.transitions["cast:me:Spark"]
    assert {"boostEot:me:Monk", "toughEot:me:Monk"} <= {p for p, _ in spark.outputs}
    assert not any(p.startswith("boostEot:me:Monk") for p, _ in net.transitions["cast:me:Bear"].outputs)
    marking = _ready(initial_marking(net, active="me", step="main1"),
                     **{"bf:me:Monk": 2, "creatures:me": 2, "perms:me": 2, "hand:me": 1, "hand:me:Spark": 1})
    marking = net.settle(net.fire(marking, "cast:me:Spark"))
    assert marking["boostEot:me:Monk"] == 1 and marking["toughEot:me:Monk"] == 1  # each Monk gets +1/+1
    marking = _ready(initial_marking(net, active="me", step="main1"), **{"hand:me": 1, "hand:me:Spark": 1})
    assert not net.settle(net.fire(marking, "cast:me:Spark")).get("boostEot:me:Monk")


def test_a_transformed_card_is_read_as_its_back_face_and_dies_as_its_card() -> None:
    net = build_petri_net([SEEKER] * 4 + [SPARK] * 10 + [BEAR] * 6, [BEAR] * 20)
    assert net.kinds[("me", "Sage")]["power"] == 3 and net.kinds[("me", "Sage")]["card"] == "Seeker // Sage"
    assert not any(t.id.startswith("cast:me:Sage") for t in net.transitions.values())
    assert any(p == "boostEot:me:Sage" for p, _ in net.transitions["cast:me:Spark"].outputs)
    assert not any(p == "boostEot:me:Seeker // Sage" for p, _ in net.transitions["cast:me:Spark"].outputs)
    card = {"instanceId": "s1", "controller": "p1", "owner": "p1", "flags": {"transformed": True},
            "definition": {**SEEKER, "name": "Sage", "power": "3", "toughness": "2", "manaCost": ""}}
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": [card]},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": []}],
                   "activePlayerId": "p1", "step": "precombatMain"}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking.get("bf:me:Sage") == 1 and not marking.get("bf:me:Seeker // Sage")


def test_an_ability_with_no_tap_cost_is_activated_while_its_source_attacks() -> None:
    net = build_petri_net([BRUTE] * 20, [BEAR] * 20)
    attacking = net.transitions["act:me:Brute:0@source:atk"]
    assert ("atk:me:Brute", 1.0) in [(p, w.const) for p, w in attacking.reads]
    assert "act:me:Brute:0@source:tapped" in net.transitions


YOU: dict[str, Any] = {"kind": "controllerOf", "object": SELF}
STUDENT: dict[str, Any] = {  # 0/3; at your third draw of a turn, exile it and return it as a planeswalker (loyalty 2, +2)
    "name": "Student // Scholar", "typeLine": "Legendary Creature — Wizard // Legendary Planeswalker — Scholar", "manaCost": "{U}",
    "power": "0", "toughness": "3", "rules": [
        {"kind": "triggeredAbility", "source": SELF, "activeFaceIndex": 0, "event": {"kind": "cardDrawn", "drawOrdinal": 3, "player": YOU},
         "effects": [{"kind": "moveCards", "bind": "gone", "cards": SELF, "to": {"kind": "exile", "player": YOU}},
                     {"kind": "moveCards", "cards": {"kind": "boundObjects", "binding": "gone"},
                      "to": {"kind": "battlefield", "player": YOU, "faceChange": {"kind": "transformFace"}}}]},
        {"kind": "activatedAbility", "source": SELF, "activeFaceIndex": 1, "activationCondition": {"kind": "sorceryTiming"},
         "costs": [{"kind": "payLoyalty", "amount": {"kind": "integer", "value": 2}, "object": SELF}],
         "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 1}, "player": YOU}]},
        {"kind": "rulesMarker", "transformFaces": [
            {"name": "Student", "typeLine": "Legendary Creature — Wizard", "manaCost": "{U}", "power": "0", "toughness": "3"},
            {"name": "Scholar", "typeLine": "Legendary Planeswalker — Scholar", "manaCost": "", "loyalty": "2"}]}]}


def test_the_third_card_drawn_turns_a_creature_into_a_planeswalker() -> None:
    net = build_petri_net([STUDENT] * 4 + [SPARK] * 16, [BEAR] * 20)
    assert not any(t.kind == "activate" and t.card == "Student // Scholar" for t in net.transitions.values())
    marking = {**initial_marking(net, active="me", step="main1"), "bf:me:Student // Scholar": 1.0, "creatures:me": 1.0,
               "perms:me": 1.0, "lib:me": 10.0, "lib:me:Spark": 10.0, "once:me:Scholar": 1.0}
    draw = next(t for t in net.transitions.values() if t.kind == "draw" and t.side == "me" and t.provenance.get("card") == "Spark"
                or t.kind == "draw" and t.side == "me" and t.id.endswith(":Spark"))
    for drawn in range(1, 5):
        marking["drawReq:me"] = 1.0
        assert net.enabled(marking, draw), draw.id
        marking = net.settle(net.fire(marking, draw.id))
        assert marking["drawnThisTurn:me"] == drawn
        turned = [t for t in net.transitions.values() if t.kind == "trigger" and net.enabled(marking, t)]
        if turned:
            marking = net.settle(net.fire(marking, turned[0].id))
        assert bool(marking.get("bf:me:Scholar")) == (drawn >= 3)
    assert (marking["bf:me:Scholar"], marking["loyalty:me:Scholar"], marking["perms:me"]) == (1, 2, 1)
    assert not marking.get("creatures:me") and not marking.get("bf:me:Student // Scholar")
    act = net.transitions["act:me:Scholar:1"]
    assert net.settle(net.fire(marking, act.id))["loyalty:me:Scholar"] == 4

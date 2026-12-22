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
    spark = net.transitions["cast:me:Spark~resolve"]  # it waits on the stack: prowess comes first
    assert {"boostEot:me:Monk", "toughEot:me:Monk"} <= {p for p, _ in spark.outputs}
    assert not any(p.startswith("boostEot:me:Monk") for p, _ in net.transitions["cast:me:Bear"].outputs)
    marking = _ready(initial_marking(net, active="me", step="main1"),
                     **{"bf:me:Monk": 2, "creatures:me": 2, "perms:me": 2, "hand:me": 1, "hand:me:Spark": 1})
    marking = net.resolve_held(net.fire(marking, "cast:me:Spark~cast"))
    assert marking["boostEot:me:Monk"] == 1 and marking["toughEot:me:Monk"] == 1  # each Monk gets +1/+1
    marking = _ready(initial_marking(net, active="me", step="main1"), **{"hand:me": 1, "hand:me:Spark": 1})
    assert not net.resolve_held(net.fire(marking, "cast:me:Spark~cast")).get("boostEot:me:Monk")


def test_a_transformed_card_is_read_as_its_back_face_and_dies_as_its_card() -> None:
    net = build_petri_net([SEEKER] * 4 + [SPARK] * 10 + [BEAR] * 6, [BEAR] * 20)
    assert net.kinds[("me", "Sage")]["power"] == 3 and net.kinds[("me", "Sage")]["card"] == "Seeker // Sage"
    assert not any(t.id.startswith("cast:me:Sage") for t in net.transitions.values())
    assert any(p == "boostEot:me:Sage" for p, _ in net.transitions["cast:me:Spark~resolve"].outputs)
    assert not any(p == "boostEot:me:Seeker // Sage" for p, _ in net.transitions["cast:me:Spark~resolve"].outputs)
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

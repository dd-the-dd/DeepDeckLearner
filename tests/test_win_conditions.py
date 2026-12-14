"""Ways to win besides 20 damage: poison (infect, toxic, poison spells), mill, Commander's 40 life and
21 commander damage; and a threat's absolute impact (its share of one win axis, never relative to the
deck's biggest threat). IR shapes are the Engine's (`POST /oracle/rules`)."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph import build_effect_graph
from deepdeck_examples.effect_graph.cast_report import card_effect
from deepdeck_examples.effect_graph.lethal import Body, Threat
from deepdeck_examples.effect_graph.win import (
    COMMANDER_LIFE,
    Push,
    WinTargets,
    combat_push,
    impact,
    toxic_of,
)
from deepdeck_examples.strategic_graph import alternate_clock

INFECT = [{"ability": {"kind": "infect"}, "kind": "keywordAbility", "source": {"kind": "self"}}]
TOXIC = [{"ability": {"count": {"kind": "integer", "value": 2}, "kind": "toxic"}, "kind": "keywordAbility",
          "source": {"kind": "self"}}]
TARGET_PLAYER = {"decisions": [{"candidates": {"kind": "players"}, "id": "targetPlayer", "kind": "chooseTargets",
                                "maximum": 1, "minimum": 1}], "kind": "castingDeclaration"}
GLIMPSE = [{"declaration": TARGET_PLAYER, "kind": "spellAbility", "source": {"kind": "self"},
            "effects": [{"count": {"kind": "integer", "value": 10}, "kind": "mill",
                         "player": {"id": "targetPlayer", "kind": "chosenTarget"}}]}]
POISON_SPELL = [{"kind": "spellAbility", "source": {"kind": "self"},
                 "effects": [{"count": {"kind": "integer", "value": 2}, "counter": "poison", "kind": "addPlayerCounters",
                              "player": {"kind": "opponentsOf", "player": {"kind": "controllerOf",
                                                                           "object": {"kind": "self"}}}}]}]


def card(name: str, type_line: str, rules: list[Any], power: str = "", toughness: str = "") -> dict[str, Any]:
    return {"name": name, "typeLine": type_line, "manaCost": "{1}{B}", "power": power, "toughness": toughness,
            "rules": rules}


def test_impact_is_absolute_share_of_one_axis() -> None:
    duel = WinTargets()
    assert impact(Push(), Push(life=1), duel) == 0.15  # a 1/1 over three attacks
    assert impact(Push(), Push(life=20), duel) == 1.0  # Marit Lage
    assert impact(Push(), Push(poison=1), duel) == 0.3  # a 1/1 infect
    assert round(impact(Push(mill=10), Push(), duel), 3) == round(10 / 53, 3)
    assert impact(Push(), Push(), duel) == 0.0  # moves no axis: not a threat
    # Axes do not add: 3 damage and 1 poison is the larger share, not their sum.
    assert impact(Push(life=3, poison=1), Push(), duel) == max(3 / 20, 1 / 10)


def test_commander_doubles_life_and_counts_commander_damage() -> None:
    commander = WinTargets.for_deck(100, ["Sefris"])
    assert commander.life == COMMANDER_LIFE and commander.commander_damage == 21
    assert commander.library == 93 and "Sefris" in commander.commanders
    assert WinTargets.for_deck(60).commander_damage is None


def test_infect_and_toxic_hits() -> None:
    assert combat_push(3, frozenset({"infect"})) == Push(poison=3)
    assert combat_push(2, frozenset(), toxic=1) == Push(life=2, poison=1)
    assert toxic_of(TOXIC) == 2


def test_infect_threat_kills_by_poison_before_damage_would() -> None:
    elf = Threat(0, "Glistener Elf", "hardCast", (Body("Glistener Elf", 1, 1, frozenset({"infect"})),))
    assert elf.offset() is None  # 1 poison a turn: ten hits, past the horizon
    crusader = Threat(0, "Phyrexian Crusader", "hardCast",
                      (Body("Phyrexian Crusader", 2, 2, frozenset({"infect", "first strike"})),))
    # Summoning sick, then 2 poison a turn: 10 after five hits (as 2 damage would take ten).
    assert crusader.offset() == 5
    assert crusader.kind == "clock" and "poison/turn" in crusader.text()


def test_mill_spell_and_repeating_mill_reach_the_library_axis() -> None:
    glimpse = Threat(0, "Glimpse the Unthinkable", "hardCast", mill=10.0, hit=0)
    assert glimpse.kind != "advantage"
    assert glimpse.offset(targets=WinTargets(library=10)) == 0
    crab = Threat(0, "Hedron Crab", "hardCast", (Body("Hedron Crab", 0, 2),), tick=Push(mill=3.0))
    assert crab.offset(targets=WinTargets(library=12)) == 4  # three cards a turn from the next turn


def test_graph_sends_poison_to_the_opponent_and_reads_mill() -> None:
    deck = [card("Vraska's Fall", "Instant", POISON_SPELL), card("Glimpse the Unthinkable", "Sorcery", GLIMPSE)]
    graph = build_effect_graph(deck)
    nodes = {n["id"]: n for n in graph["nodes"]}
    assert card_effect(graph, nodes, "me:Vraska's Fall")["poison"] == 2
    assert card_effect(graph, nodes, "me:Glimpse the Unthinkable")["mill"] == 10


def test_strategic_graph_reads_alternate_clocks_from_ir() -> None:
    assert alternate_clock({"rules": GLIMPSE}) == (10.0, 0.0)
    assert alternate_clock({"rules": POISON_SPELL}) == (0.0, 2.0)
    assert alternate_clock({"rules": TOXIC}) == (0.0, 2.0)
    # Text alone never makes a mill card.
    assert alternate_clock({"oracleText": "Target player mills ten cards.", "rules": []}) == (0.0, 0.0)

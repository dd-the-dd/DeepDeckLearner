"""Revolt: an enter trigger "if a permanent you controlled left the battlefield this turn" reads a
this-turn counter every move that takes one of the player's permanents away adds to; read from
hand-built Engine IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.petri import (
    build_petri_net,
    initial_marking,
    marking_from_decision,
)

SELF = {"kind": "self"}
YOU = {"kind": "controllerOf", "object": SELF}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
KILL: dict[str, Any] = {  # destroy target creature
    "name": "Kill", "typeLine": "Instant", "manaCost": "{B}",
    "rules": [{"kind": "spellAbility", "source": SELF,
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "t", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
               "effects": [{"kind": "destroyPermanent", "permanent": {"kind": "chosenTarget", "id": "t"}}]}],
}
HERBAL: dict[str, Any] = {  # revolt: when it enters, if a permanent you controlled left this turn, add {G}{G}
    "name": "Herbal", "typeLine": "Creature — Elf", "manaCost": "{1}{G}", "power": "2", "toughness": "1",
    "rules": [{"kind": "triggeredAbility", "source": SELF, "event": {"kind": "enterBattlefield", "object": SELF},
               "condition": {"kind": "compare", "operator": ">=", "right": {"kind": "integer", "value": 1},
                             "left": {"kind": "countEventsThisTurn", "event": "permanentLeftBattlefield",
                                      "player": YOU, "where": None}},
               "effects": [{"kind": "addMana", "mana": "{G}{G}", "player": YOU}]}],
}


def test_revolt_reads_a_permanent_of_mine_that_left_this_turn() -> None:
    net = build_petri_net([KILL] * 7 + [HERBAL] * 7 + [BEAR] * 6, [BEAR] * 20)
    kill = net.transitions["cast:me:Kill@Bear:mine"]
    assert ("leftThisTurn:me", 1.0) in [(p, w.value({"perms:me": 1})) for p, w in kill.outputs]
    assert "leftThisTurn:me" not in {p for p, _ in net.transitions["cast:me:Kill@Bear"].outputs}
    met = net.transitions["cast:me:Herbal+if"]
    assert any(g.place == "leftThisTurn:me" and g.op == ">=" for g in met.guards)
    # the mana it adds then (G G)
    added = {p: w.value({}) for p, w in met.outputs}
    assert added["mana:me:G"] == 2 and added["mana:me"] == 2
    plain = net.transitions["cast:me:Herbal"]
    assert "mana:me" not in {p for p, _ in plain.outputs}
    assert any(g.place == "leftThisTurn:me" and g.op == "<=" for g in plain.guards)
    # the counter starts again with each turn
    assert any("leftThisTurn:me" in t.resets for t in net.transitions.values())
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"leftThisTurn:me": 1})
    assert net.enabled(marking, met) is not None


def test_the_reader_counts_the_permanents_that_left_this_turn() -> None:
    net = build_petri_net([HERBAL] * 10 + [BEAR] * 10, [BEAR] * 20)
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": []},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": []}],
                   "activePlayerId": "p1", "step": "precombatMain", "turnNumber": 3, "events": [
                       {"kind": "permanentLeftBattlefield", "playerId": "p1", "turnNumber": 3},
                       {"kind": "permanentLeftBattlefield", "playerId": "p2", "turnNumber": 2}]}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking["leftThisTurn:me"] == 1 and not marking.get("leftThisTurn:opponent")

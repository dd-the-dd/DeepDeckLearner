"""The v2 effect graph: an executable Petri net read from the IR, and its relaxed heuristic."""

from __future__ import annotations

import math
from typing import Any

from deepdeck_examples.effect_graph.petri import (
    Transition,
    add_control_net,
    build_petri_net,
    const,
    initial_marking,
    marking_from_decision,
    rules_net,
)
from deepdeck_examples.effect_graph.relaxed import Relaxation, heuristic

SELF_BATTLEFIELD = {"kind": "inZone", "object": {"kind": "self"}, "zone": {"kind": "battlefield"}}
CONTROLLER = {"kind": "controllerOf", "object": {"kind": "self"}}
FOREST: dict[str, Any] = {"name": "Forest", "typeLine": "Basic Land — Forest", "rules": []}
EXPLORATION: dict[str, Any] = {
    "name": "Exploration", "typeLine": "Enchantment", "manaCost": "{G}",
    "rules": [{"kind": "staticAbility", "activeWhile": SELF_BATTLEFIELD, "source": {"kind": "self"},
               "modifiers": [{"kind": "additionalLandPlay", "count": {"kind": "integer", "value": 1},
                              "player": CONTROLLER}]}],
}
RELIQUARY_TOWER: dict[str, Any] = {
    "name": "Reliquary Tower", "typeLine": "Land",
    "rules": [
        {"kind": "staticAbility", "activeWhile": SELF_BATTLEFIELD, "source": {"kind": "self"},
         "modifiers": [{"kind": "noMaximumHandSize", "player": CONTROLLER}]},
        {"kind": "manaAbility", "source": {"kind": "self"}, "costs": [{"kind": "tap", "object": {"kind": "self"}}],
         "effects": [{"kind": "addMana", "mana": "{C}", "player": CONTROLLER}]},
    ],
}


def fire_passes_until(net, marking, player: str, step: str) -> dict[str, float]:
    for _ in range(200):
        if marking.get(f"phase:{player}:{step}"):
            return marking
        passing = next(t for t in net.enabled_transitions(marking) if t.kind == "pass")
        marking = net.fire(marking, passing)
    raise AssertionError("the phase token never got there")


def test_land_drop_and_exploration() -> None:
    net = build_petri_net([FOREST] * 20 + [EXPLORATION] * 4)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 3, "hand:me:Forest": 2, "hand:me:Exploration": 1})
    marking = net.fire(marking, "play:me:Forest")
    assert not net.enabled(marking, net.transitions["play:me:Forest"])  # one land a turn
    marking = net.fire(marking, "mana:me:Forest:type:G")
    marking = net.fire(marking, "cast:me:Exploration")
    assert marking["landDrops:me"] == 1 and marking["extraLand:me"] == 1
    marking = net.fire(marking, "play:me:Forest")  # Exploration's extra drop, this turn
    marking = fire_passes_until(net, marking, "me", "upkeep")
    assert marking["landDrops:me"] == 2  # turn start: 1 + one per extra-land permission
    assert marking["bf:me:Forest"] == 2  # untapped


def test_mana_empties_between_steps() -> None:
    net = build_petri_net([FOREST] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking["bf:me:Forest"] = 1
    marking = net.fire(marking, "mana:me:Forest:type:G")
    assert marking["mana:me:G"] == 1 and marking["mana:me"] == 1
    marking = net.fire(marking, "pass:me:main1")
    assert marking.get("mana:me:G", 0) == 0 and marking.get("mana:me", 0) == 0


def _observation(battlefield: list[str], hand: int) -> dict[str, Any]:
    card = {"Reliquary Tower": RELIQUARY_TOWER, "Forest": FOREST}
    me = {"id": "p1", "life": 20, "library": [{}] * 30, "hand": [{"definition": FOREST}] * hand,
          "battlefield": [{"definition": card[name], "tapped": False} for name in battlefield],
          "graveyard": [], "exile": []}
    them = {"id": "p2", "life": 20, "library": [{}] * 40, "hand": [{}] * 7, "battlefield": [], "graveyard": []}
    return {"playerId": "p1", "observation": {"players": [me, them], "activePlayer": 0, "step": "cleanup",
                                               "turnNumber": 3}}


def test_hand_limit_with_and_without_reliquary_tower() -> None:
    net = build_petri_net([FOREST] * 20 + [RELIQUARY_TOWER] * 2)
    for battlefield, kept in (([], 7), (["Reliquary Tower"], 9)):
        marking = marking_from_decision(net, _observation(battlefield, 9))
        assert marking["hand:me"] == 9 and marking["phase:me:cleanup"] == 1
        marking = net.fire(marking, "pass:me:cleanup")
        assert marking["hand:me"] == kept
        assert marking.get("gy:me", 0) == 9 - kept


def test_marking_from_a_decision_sets_thresholds_from_now() -> None:
    net = build_petri_net([FOREST] * 20)
    marking = marking_from_decision(net, _observation(["Forest"], 2), decks={"me": [FOREST] * 20})
    assert marking["startLife:opponent"] == 20 and marking["libSize:opponent"] == 40
    assert marking["hand:opponent"] == 7 and marking["bf:me:Forest"] == 1
    assert marking["lib:me:Forest"] == 17  # 20 less the 2 in hand and the 1 in play
    assert marking["Alive:me"] == 1 and marking["Alive:opponent"] == 1


def _burn_net(players: tuple[str, ...]) -> Any:
    """A hand-built net: player 1 has a free burn spell for 3 at each opponent."""
    net = rules_net(players)
    for target in players[1:]:
        net.add(Transition(f"burn:{target}", "cast", players[0], card="Burn",
                           outputs=[(f"lifeLost:{target}", const(3))]))
    add_control_net(net)
    return net


def test_two_player_death_cascade() -> None:
    net = _burn_net(("p1", "p2"))
    marking = initial_marking(net)
    marking["lifeLost:p2"] = 20
    marking = net.settle(marking)
    assert marking["Lost:p2"] == 1 and marking.get("Alive:p2", 0) == 0 and marking["Alive:p1"] == 2
    marking = net.fire(marking, "claim:p1")
    assert marking["Victory:p1"] == 1
    fresh = heuristic(net, initial_marking(net), "p1", budgets=False)
    assert fresh.h == 7 + 1 + 1  # seven burns, the loss, the claim
    assert fresh.relevant_cards == ["Burn"]


def test_four_player_death_cascade() -> None:
    players = ("p1", "p2", "p3", "p4")
    net = _burn_net(players)
    marking = initial_marking(net)
    marking["lifeLost:p2"] = 20
    marking = net.settle(marking)
    assert [marking.get(f"Alive:{p}", 0) for p in players] == [2, 0, 2, 2]
    assert not net.enabled(marking, net.transitions["claim:p1"])  # one opponent is not all of them
    marking["lifeLost:p3"] = marking["lifeLost:p4"] = 20
    marking = net.settle(marking)
    assert marking["Alive:p1"] == 4
    assert net.fire(marking, "claim:p1")["Victory:p1"] == 1
    assert heuristic(net, initial_marking(net), "p1", budgets=False).h == 3 * 7 + 3 + 1


def test_simultaneous_loss_is_a_draw() -> None:
    net = _burn_net(("p1", "p2"))
    marking = initial_marking(net)
    marking["lifeLost:p1"] = marking["lifeLost:p2"] = 20
    marking = net.settle(marking)
    assert marking["Lost:p1"] == marking["Lost:p2"] == 1
    assert not marking.get("Alive:p1") and not marking.get("Alive:p2")
    assert not any(t.kind == "claim" for t in net.enabled_transitions(marking))
    for player in ("p1", "p2"):
        assert math.isinf(heuristic(net, marking, player).h)


def _mill_net(zero_test: bool) -> Any:
    """Player 1 mills 5 once a turn (a once-per-turn place the turn start refills)."""
    net = rules_net(("p1", "p2"), zero_test_library=zero_test)
    net.place("once:p1:Mill", "rule", "p1")
    net.add(Transition("mill", "activate", "p1", card="Mill", reads=[("phase:p1:main1", const(1))],
                       inputs=[("lib:p2", const(5)), ("once:p1:Mill", const(1))],
                       outputs=[("libOut:p2", const(5)), ("gy:p2", const(5))]))
    add_control_net(net)
    return net


def _mill_marking(net: Any) -> dict[str, float]:
    return {**initial_marking(net, library=20), "once:p1:Mill": 1}


def test_mill_wins_only_through_the_growing_counter() -> None:
    for budgets in (True, False):
        counted = heuristic(_mill_net(False), _mill_marking(_mill_net(False)), "p1", budgets=budgets)
        assert math.isfinite(counted.h) and "Mill" in counted.relevant_cards
        zero = heuristic(_mill_net(True), _mill_marking(_mill_net(True)), "p1", budgets=budgets)
        assert math.isinf(zero.h)  # a library that must reach 0 never empties without deletes


def test_budgets_make_turns_cost_passes() -> None:
    net = _mill_net(False)
    marking = _mill_marking(net)
    plain = Relaxation(net, "p1", budgets=False).evaluate(marking)
    budgeted = Relaxation(net, "p1", budgets=True).evaluate(marking)
    # once a turn: the mills take several of p1's turns with budgets (p2's own draws empty the
    # library too, so three mills and five draws), a few layers without
    assert budgeted.plan["mill"] == 3 and budgeted.plan["draw:p2"] == 5
    assert budgeted.passes > plain.passes and budgeted.hmax > plain.hmax
    assert plain.plan["mill"] == 4


def test_a_spell_that_exiles_the_top_of_its_library_counts_the_cards_removed() -> None:
    library = {"kind": "library", "player": {"kind": "controllerOf", "object": {"kind": "self"}}}
    peek: dict[str, Any] = {
        "name": "Peek", "typeLine": "Sorcery", "manaCost": "{1}",
        "rules": [{"kind": "spellAbility", "source": {"kind": "self"}, "effects": [
            {"id": "topCards", "kind": "bind",
             "value": {"kind": "libraryTopCards", "count": {"kind": "integer", "value": 1}, "zone": library}},
            {"kind": "moveCards", "cards": {"kind": "boundObjects", "binding": "topCards"},
             "to": {"kind": "exile", "faceDown": False, "player": {"kind": "ownerOf", "object": {"kind": "candidate"}}}},
        ]}],
    }
    outputs = {place for place, _ in build_petri_net([peek]).transitions["cast:me:Peek"].outputs}
    assert {"exile:me", "libOut:me"} <= outputs

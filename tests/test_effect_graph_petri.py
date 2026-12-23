"""The v2 effect graph: an executable Petri net read from the IR, and its relaxed heuristic."""

from __future__ import annotations

import math
from typing import Any

from deepdeck_examples.effect_graph import comparator as C
from deepdeck_examples.effect_graph.adversarial import Mover
from deepdeck_examples.effect_graph.petri import (
    PetriNet,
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


def fire_passes_until(net, marking, player: str, step: str, settle: bool = False) -> dict[str, float]:
    for _ in range(200):
        if marking.get(f"phase:{player}:{step}"):
            return marking
        enabled = net.enabled_transitions(marking)
        # a draw waiting is made before the step ends
        passing = next((t for t in enabled if t.kind == "draw"), None) or next(t for t in enabled if t.kind == "pass")
        marking = net.fire(marking, passing)
        if settle:
            marking = net.settle(marking)  # the strikes and deaths, urgent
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


BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2",
                        "toughness": "2", "rules": []}
WALL: dict[str, Any] = {"name": "Wall", "typeLine": "Creature — Wall", "manaCost": "{1}{W}", "power": "0",
                        "toughness": "4", "rules": []}


def _combat_observation(step: str, blocked: bool) -> dict[str, Any]:
    """My two Bears attack, the second one blocked by the opponent's Wall or not."""
    me = {"id": "p1", "life": 20, "library": [{}] * 30, "hand": [], "graveyard": [], "exile": [],
          "battlefield": [{"definition": BEAR, "instanceId": f"bear{i}", "tapped": True} for i in (1, 2)]}
    them = {"id": "p2", "life": 20, "library": [{}] * 40, "hand": [], "graveyard": [],
            "battlefield": [{"definition": WALL, "instanceId": "wall", "tapped": False}]}
    combat = {"attackers": [{"attackerId": "bear1"}, {"attackerId": "bear2"}],
              "blockers": [{"attackerId": "bear2", "blockerId": "wall"}] if blocked else []}
    return {"playerId": "p1", "observation": {"players": [me, them], "activePlayer": 0, "step": step,
                                               "turnNumber": 3, "combat": combat}}


def test_a_blocked_attacker_is_read_in_its_pair() -> None:
    net = build_petri_net([BEAR] * 20, [WALL] * 20)
    marking = net.settle(marking_from_decision(net, _combat_observation("declareBlockers", blocked=True)))
    assert marking["atk:me:Bear"] == 1 and marking["pair:me:Bear:opponent:Wall"] == 1
    assert marking["blocking:opponent:Wall"] == 1
    marking = fire_passes_until(net, marking, "me", "endCombat", settle=True)
    assert marking["lifeLost:opponent"] == 2  # only the unblocked Bear hits the player
    assert marking["dmg:opponent:Wall"] == 2


def test_damage_dealt_in_the_current_step_is_not_dealt_again() -> None:
    net = build_petri_net([BEAR] * 20, [WALL] * 20)
    for blocked in (False, True):
        marking = net.settle(marking_from_decision(net, _combat_observation("combatDamage", blocked)))
        assert marking.get("atk:me:Bear", 0) == 0
        marking = fire_passes_until(net, marking, "me", "main2", settle=True)
        assert marking.get("lifeLost:opponent", 0) == 0 and marking.get("dmg:opponent:Wall", 0) == 0


OGRE: dict[str, Any] = {"name": "Ogre", "typeLine": "Creature — Ogre", "manaCost": "{4}{R}", "power": "5",
                        "toughness": "5", "rules": []}


def _ogre_attacks(blockers: list[str]) -> dict[str, Any]:
    """My Ogre attacks; the opponent's Bear and Wall, blocking it or not yet."""
    me = {"id": "p1", "life": 20, "library": [{}] * 30, "hand": [], "graveyard": [], "exile": [],
          "battlefield": [{"definition": OGRE, "instanceId": "ogre", "tapped": True}]}
    them = {"id": "p2", "life": 20, "library": [{}] * 40, "hand": [], "graveyard": [],
            "battlefield": [{"definition": BEAR, "instanceId": "bear", "tapped": False},
                            {"definition": WALL, "instanceId": "wall", "tapped": False}]}
    combat = {"attackers": [{"attackerId": "ogre"}],
              "blockers": [{"attackerId": "ogre", "blockerId": b} for b in blockers]}
    return {"playerId": "p1", "observation": {"players": [me, them], "activePlayer": 0, "step": "declareBlockers",
                                               "turnNumber": 3, "combat": combat}}


def test_two_creatures_block_one_attacker_and_share_its_damage() -> None:
    net = build_petri_net([OGRE] * 20, [BEAR] * 10 + [WALL] * 10)
    marking = net.settle(marking_from_decision(net, _ogre_attacks([])))
    assert not net.enabled(marking, net.transitions["block:me:Ogre:opponent:Wall#help"])  # no block to join yet
    marking = net.fire(marking, "block:me:Ogre:opponent:Bear")
    marking = net.fire(marking, "block:me:Ogre:opponent:Wall#help")
    marking = net.fire(marking, "assign:me:Ogre:opponent:Bear:lethal")
    assert not net.enabled(marking, net.transitions["assign:me:Ogre:opponent:Bear:rest"])  # one share each
    marking = net.fire(marking, "assign:me:Ogre:opponent:Wall:rest")
    marking = fire_passes_until(net, marking, "me", "endCombat", settle=True)
    assert marking["dmg:opponent:Wall"] == 3  # lethal damage to the Bear, the rest to the Wall
    assert marking["gy:opponent"] == 1 and marking.get("lifeLost:opponent", 0) == 0
    assert marking["dmg:me:Ogre"] == 2  # the Bear's strike, the Wall has no power


def test_an_observed_double_block_is_read_as_a_pair_and_a_helper() -> None:
    net = build_petri_net([OGRE] * 20, [BEAR] * 10 + [WALL] * 10)
    marking = net.settle(marking_from_decision(net, _ogre_attacks(["bear", "wall"])))
    assert marking["pair:me:Ogre:opponent:Bear"] == 1 and marking["help:me:Ogre:opponent:Wall"] == 1
    assert marking["blocking:opponent:Bear"] == 1 and marking["blocking:opponent:Wall"] == 1
    marking = net.fire(marking, "assign:me:Ogre:opponent:Wall:rest")  # all of it to the Wall
    marking = fire_passes_until(net, marking, "me", "endCombat", settle=True)
    assert marking.get("lifeLost:opponent", 0) == 0 and marking.get("dmg:opponent:Bear", 0) == 0
    assert marking["gy:opponent"] == 1 and marking["blocking:opponent:Bear"] == 1  # the Wall died, not the Bear
    assert marking["dmg:me:Ogre"] == 2


def test_the_comparator_reaches_a_double_block() -> None:
    net = build_petri_net([OGRE] * 20, [BEAR] * 10 + [WALL] * 10)
    start = net.settle(marking_from_decision(net, _ogre_attacks([])))
    end = start
    for t in ("block:me:Ogre:opponent:Bear", "block:me:Ogre:opponent:Wall#help", "assign:me:Ogre:opponent:Wall:rest",
              "pass:me:declareBlockers"):
        end = net.settle(net.fire(end, t))
    assert end["gy:opponent"] == 1 and end["blocking:opponent:Bear"] == 1 and end["dmg:me:Ogre"] == 2
    found = C.reach(net, start, C.view(net, end))  # the blocks in their one canonical order
    assert found.found and any(t.endswith("#help") for t in found.path)


def test_a_step_whose_phase_is_out_of_reach_is_decided_at_once() -> None:
    net = build_petri_net([FOREST] * 20)
    start = initial_marking(net, active="me", step="main1")
    start["bf:me:Forest"] = 1
    target = {k: v for k, v in C.view(net, start).items() if not k.startswith("phase:")}
    target["phase:opponent:main2"] = 1  # 19 passes away
    found = C.reach(net, start, target, max_depth=10)
    assert not found.found and not found.cut and found.nodes < 5  # every pass leads further away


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
    # once a turn: the mills take several of p1's turns with budgets (four mills of 5 empty the
    # library of 20; each move's budget is its own, so p2's draws do not spend the mills'), a few
    # layers without
    assert budgeted.plan["mill"] == 4 and "draw:p2" not in budgeted.plan
    assert budgeted.passes > plain.passes and budgeted.hmax > plain.hmax
    assert plain.plan["mill"] == 4


def test_a_need_met_layers_later_is_tested_again_when_its_place_grows() -> None:
    """`evaluate` tests a transition only when a place that blocked it grows: here `build` needs
    2 tokens of `a` (its anchor, empty at first) that `tick` adds one a layer, and `win` spends
    what `build` makes. The relaxed planning graph is the one that tests everything every layer."""
    net = PetriNet(("p1", "p2"))
    net.add(Transition("tick", "activate", "p1", outputs=[("a", const(1))]))
    net.add(Transition("build", "activate", "p1", reads=[("a", const(2))], outputs=[("b", const(1))]))
    net.add(Transition("win", "activate", "p1", inputs=[("b", const(1))], outputs=[("Victory:p1", const(1))]))
    net.add(Transition("idle", "activate", "p1", reads=[("c", const(1))], outputs=[("b", const(1))]))
    for budgets in (True, False):
        result = Relaxation(net, "p1", budgets=budgets).evaluate({})
        assert (result.h, result.hmax) == (4, 4)
        assert result.plan == {"win": 1, "build": 1, "tick": 2}  # `idle` never fires: `c` stays empty
        assert Relaxation(net, "p1", budgets=budgets).evaluate({"a": 2.0}).h == 2


GIANT: dict[str, Any] = {"name": "Giant", "typeLine": "Creature — Giant", "manaCost": "{4}{R}", "power": "4",
                         "toughness": "3", "rules": [{"kind": "keywordAbility", "ability": {"kind": "haste"},
                                                      "source": {"kind": "self"}}]}
SQUIRE: dict[str, Any] = {"name": "Squire", "typeLine": "Creature — Human", "manaCost": "{1}{W}", "power": "1",
                          "toughness": "2", "rules": []}
PLAINS: dict[str, Any] = {"name": "Plains", "typeLine": "Basic Land — Plains", "rules": []}
FILTER_LAND: dict[str, Any] = {
    "name": "Filter Land", "typeLine": "Land",
    "rules": [
        {"kind": "manaAbility", "source": {"kind": "self"}, "costs": [{"kind": "tap", "object": {"kind": "self"}}],
         "effects": [{"kind": "addMana", "mana": "{C}", "player": CONTROLLER}]},
        {"kind": "manaAbility", "source": {"kind": "self"},
         "costs": [{"kind": "payMana", "manaCost": "{1}"}, {"kind": "tap", "object": {"kind": "self"}}],
         "effects": [{"kind": "addMana", "mana": {"amount": 1, "kind": "chooseColor"}, "player": CONTROLLER}]},
    ],
}
DRAKE: dict[str, Any] = {"name": "Drake", "typeLine": "Creature — Drake", "manaCost": "{1}{U}", "power": "2",
                         "toughness": "2", "rules": []}


def test_summoning_sickness_holds_back_creatures_without_haste_only() -> None:
    net = build_petri_net([FOREST] * 10 + [GIANT] * 5 + [SQUIRE] * 5)
    me = {"id": "p1", "life": 20, "library": [{}] * 20, "hand": [], "graveyard": [], "exile": [],
          "battlefield": [{"definition": d, "tapped": False, "summoningSick": True} for d in (FOREST, GIANT, SQUIRE)]}
    them = {"id": "p2", "life": 20, "library": [{}] * 40, "hand": [], "battlefield": [], "graveyard": []}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": {
        "players": [me, them], "activePlayer": 0, "step": "precombatMain", "turnNumber": 3}})
    assert marking["bf:me:Forest"] == 1  # a land taps the turn it enters (CR 302.6)
    assert marking["bf:me:Giant"] == 1  # haste (CR 702.10)
    assert marking["new:me:Squire"] == 1
    # a creature no list names, taken this turn with haste granted: the haste the Engine shows on it
    hasty = {"name": "Taken", "typeLine": "Token Creature — Dragon", "power": "5", "toughness": "5",
             "rules": [{"kind": "keywordAbility", "ability": {"kind": "haste"}, "source": {"kind": "self"},
                        "temporaryUntilTurn": 3}]}
    me["battlefield"] = [{"definition": hasty, "tapped": False, "summoningSick": True},
                         {"definition": {**hasty, "rules": []}, "tapped": False, "summoningSick": True}]
    marking = marking_from_decision(net, {"playerId": "p1", "observation": {
        "players": [me, them], "activePlayer": 0, "step": "precombatMain", "turnNumber": 3}})
    assert marking["bf:me:unlistedToken"] == 1 and marking["new:me:unlistedToken"] == 1
    # an Aura's haste is on no list of the creature's own: only the Engine's live keywords show it
    me["battlefield"] = [{"definition": SQUIRE, "instanceId": f"s{k}", "tapped": False, "summoningSick": True} for k in (1, 2)]
    marking = marking_from_decision(net, {"playerId": "p1", "observation": {
        "players": [me, them], "activePlayer": 0, "step": "declareAttackers", "turnNumber": 3,
        "calculatedStats": {"s1": {"currentPower": 1, "currentToughness": 1, "keywords": ["haste"]}, "s2": {}}}})
    assert marking["bf:me:Squire"] == 1 and marking["new:me:Squire"] == 1


def test_mana_for_a_colour_keeps_the_land_that_can_make_it() -> None:
    net = build_petri_net([FOREST] * 5 + [PLAINS] * 5 + [FILTER_LAND] * 5 + [DRAKE] * 5)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Forest": 1, "bf:me:Plains": 1, "bf:me:Filter Land": 1, "hand:me": 1, "hand:me:Drake": 1})
    steps = Mover(net, "me", relevant=None, own_turn_moves=True).with_mana(marking, net.transitions["cast:me:Drake"])
    # the filter land makes the blue, paid by another land, rather than its colourless
    assert steps is not None and "mana:me:Filter Land:1:U" in [s.transition for s in steps]


MONUMENT: dict[str, Any] = {
    "name": "Monument", "typeLine": "Artifact", "manaCost": "{3}",
    "rules": [{"kind": "manaAbility", "source": {"kind": "self"}, "costs": [{"kind": "tap", "object": {"kind": "self"}}],
               "effects": [{"kind": "addMana", "mana": {"kind": "chooseOne", "options": ["{G}", "{W}"]},
                            "player": CONTROLLER}]}],
}


def test_a_choice_of_colours_is_one_mana_ability_per_colour_and_paid_last() -> None:
    net = build_petri_net([FOREST] * 5 + [MONUMENT] * 5 + [SQUIRE] * 5)
    assert {"mana:me:Monument:0:G", "mana:me:Monument:0:W"} <= set(net.transitions)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Forest": 2, "bf:me:Monument": 1, "hand:me": 1, "hand:me:Squire": 1})
    steps = Mover(net, "me", relevant=None, own_turn_moves=True).with_mana(marking, net.transitions["cast:me:Squire"])
    # {1}{W}: the white from the Monument, the generic from a Forest
    assert steps is not None and sorted(s.transition for s in steps) == ["mana:me:Forest:type:G", "mana:me:Monument:0:W"]


STUDY: dict[str, Any] = {
    "name": "Study", "typeLine": "Instant", "manaCost": "{G}",
    "rules": [{"kind": "spellAbility", "source": {"kind": "self"},
               "effects": [{"kind": "createTokens", "controller": CONTROLLER, "quantity": {"kind": "integer", "value": 1},
                            "token": {"kind": "namedToken", "name": "Clue"}}]}],
}


def test_a_predefined_token_is_made_with_the_engines_rules_and_used() -> None:
    net = build_petri_net([FOREST] * 10 + [STUDY] * 10)
    assert "act:me:Clue:0" in net.transitions and "cast:me:Clue" not in net.transitions
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Forest": 3, "hand:me": 1, "hand:me:Study": 1, "lib:me": 10, "lib:me:Forest": 5,
                    "lib:me:Study": 5})
    marking = net.settle(net.fire(net.fire(marking, "mana:me:Forest:type:G"), "cast:me:Study"))
    assert marking["bf:me:Clue"] == 1 and marking["artifacts:me"] == 1
    for t in ("mana:me:Forest:type:G", "mana:me:Forest:type:G", "act:me:Clue:0"):  # {2}, sacrifice it: draw
        marking = net.settle(net.fire(marking, t))
    assert marking.get("bf:me:Clue", 0) == 0 and marking.get("artifacts:me", 0) == 0
    assert marking.get("gy:me:Clue", 0) == 0  # a token goes to no graveyard
    assert marking["drawReq:me"] == 1
    marking = net.fire(marking, "draw:me:Forest")
    assert marking["hand:me"] == 1  # Study left the hand, the Clue drew a card


def test_a_finished_game_shows_no_combat_to_compare() -> None:
    observation = _ogre_attacks(["bear"])["observation"]
    assert not {"attacking:", "blocking:"} & C.hidden_keys(observation, "p1")
    over = {**observation, "combat": {}, "outcome": {"winner": "p1", "losers": ["p2"], "reason": "lifeTotal"}}
    assert {"attacking:", "blocking:"} <= C.hidden_keys(over, "p1")
    assert {"power:", "toughness:"} <= C.hidden_keys(over, "p1")  # no live stats in a final state
    assert not {"power:", "toughness:"} & C.hidden_keys({**observation, "calculatedStats": {"ogre": {}}}, "p1")

LORD: dict[str, Any] = {"name": "Lord", "typeLine": "Enchantment", "manaCost": "{2}{G}", "rules": [
    {"kind": "staticAbility", "source": {"kind": "self"},
     "modifiers": [{"kind": "modifyPowerToughness", "objects": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}},
                    "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 1}}]}]}


def test_a_creature_strikes_with_the_live_power_the_engine_shows() -> None:
    net = build_petri_net([BEAR] * 20, [WALL] * 20)
    observation = _combat_observation("declareBlockers", blocked=False)
    # an Aura or an effect the net cannot see on the cards: the Engine's live stats show it
    observation["observation"]["calculatedStats"] = {"bear1": {"currentPower": 3, "currentToughness": 3},
                                                     "bear2": {"currentPower": 3, "currentToughness": 3}}
    marking = net.settle(marking_from_decision(net, observation))
    assert marking["boost:me:Bear"] == 1 and marking["tough:me:Bear"] == 1
    marking = fire_passes_until(net, marking, "me", "endCombat", settle=True)
    assert marking["lifeLost:opponent"] == 6


def test_a_live_power_does_not_count_the_anthem_the_net_adds_itself() -> None:
    net = build_petri_net([BEAR] * 10 + [LORD] * 10, [WALL] * 20)
    assert net.transitions  # the anthem is read: `anthem:me` comes with the Lord on the battlefield
    observation = _combat_observation("declareBlockers", blocked=False)
    me = observation["observation"]["players"][0]
    me["battlefield"].append({"definition": LORD, "instanceId": "lord", "tapped": False})
    observation["observation"]["calculatedStats"] = {"bear1": {"currentPower": 3, "currentToughness": 3},
                                                     "bear2": {"currentPower": 3, "currentToughness": 3}}
    marking = net.settle(marking_from_decision(net, observation))
    assert marking["anthem:me"] == 1 and marking.get("boost:me:Bear", 0) == 0
    assert marking["tough:me:Bear"] == 1  # the net's anthem gives power only: the toughness is read
    marking = fire_passes_until(net, marking, "me", "endCombat", settle=True)
    assert marking["lifeLost:opponent"] == 6


TRAMPLER: dict[str, Any] = {**OGRE, "name": "Trampler", "power": "7",
                            "rules": [{"kind": "keywordAbility", "ability": {"kind": "trample"}, "source": {"kind": "self"}}]}


def test_a_trampler_blocked_by_two_creatures_tramples_over_both() -> None:
    net = build_petri_net([TRAMPLER] * 20, [BEAR] * 10 + [WALL] * 10)
    observation = _ogre_attacks(["bear", "wall"])
    observation["observation"]["players"][0]["battlefield"] = [{"definition": TRAMPLER, "instanceId": "ogre",
                                                                "tapped": True}]
    marking = net.settle(marking_from_decision(net, observation))
    marking = net.fire(net.fire(marking, "assign:me:Trampler:opponent:Bear:lethal"),
                       "assign:me:Trampler:opponent:Wall:lethal")
    marking = fire_passes_until(net, marking, "me", "endCombat", settle=True)
    # lethal damage to each blocker (2 to the Bear, 4 to the Wall), the excess to the player
    assert marking["lifeLost:opponent"] == 1 and marking["gy:opponent"] == 2
    # without trample, the excess assigned beyond lethal is lost
    net = build_petri_net([{**TRAMPLER, "rules": []}] * 20, [BEAR] * 10 + [WALL] * 10)
    marking = net.settle(marking_from_decision(net, observation))
    marking = net.fire(net.fire(marking, "assign:me:Trampler:opponent:Bear:lethal"),
                       "assign:me:Trampler:opponent:Wall:lethal")
    marking = fire_passes_until(net, marking, "me", "endCombat", settle=True)
    assert marking.get("lifeLost:opponent", 0) == 0 and marking["gy:opponent"] == 2


def test_two_blockers_of_one_kind_take_a_share_each() -> None:
    net = build_petri_net([TRAMPLER] * 20, [BEAR] * 20)
    observation = _ogre_attacks(["bear", "bear2"])
    them = observation["observation"]["players"][1]
    them["battlefield"] = [{"definition": BEAR, "instanceId": "bear", "tapped": False},
                           {"definition": BEAR, "instanceId": "bear2", "tapped": False}]
    observation["observation"]["players"][0]["battlefield"] = [{"definition": TRAMPLER, "instanceId": "ogre",
                                                                "tapped": True}]
    marking = net.settle(marking_from_decision(net, observation))
    assert marking["blocking:opponent:Bear"] == 2
    marking = net.fire(marking, "assign:me:Trampler:opponent:Bear:lethal")
    marking = net.fire(marking, "assign:me:Trampler:opponent:Bear:lethal")  # a second share, for the second Bear
    assert not net.enabled(marking, net.transitions["assign:me:Trampler:opponent:Bear:lethal"])  # no third
    marking = fire_passes_until(net, marking, "me", "endCombat", settle=True)
    assert marking["gy:opponent"] == 2 and marking["lifeLost:opponent"] == 3  # 2 + 2 lethal, 3 trample over


def test_damage_beyond_lethal_leaves_with_the_creature() -> None:
    net = build_petri_net([BEAR] * 20, [OGRE] * 20)
    # one Bear blocks the Ogre and takes 5: it dies, and no damage stays on the other Bear
    marking = initial_marking(net, active="opponent", step="combatDamage")
    marking.update({"bf:me:Bear": 1, "blocking:me:Bear": 1, "dmg:me:Bear": 5, "creatures:me": 2, "perms:me": 2})
    marking = net.settle(marking)
    assert marking["gy:me"] == 1 and marking.get("dmg:me:Bear", 0) == 0 and marking["bf:me:Bear"] == 1
    # enough marked to kill two of the kind: both die, each with its toughness
    marking = initial_marking(net, active="opponent", step="combatDamage")
    marking.update({"blocking:me:Bear": 2, "dmg:me:Bear": 5, "creatures:me": 2, "perms:me": 2})
    marking = net.settle(marking)
    assert marking["gy:me"] == 2 and marking.get("dmg:me:Bear", 0) == 0


LEECH: dict[str, Any] = {
    "name": "Leech", "typeLine": "Creature — Zombie", "manaCost": "{B}{B}", "power": "2", "toughness": "2",
    "rules": [{"kind": "activatedAbility", "source": {"kind": "self"},
               "activationLimit": {"id": "once", "kind": "oncePerTurn"},
               "costs": [{"kind": "payLife", "amount": {"kind": "integer", "value": 2},
                          "player": {"kind": "controllerOf", "object": {"kind": "self"}}}],
               "effects": [{"kind": "modifyPowerToughness", "object": {"kind": "self"},
                            "duration": {"kind": "untilEndOfCurrentTurn"},
                            "power": {"kind": "integer", "value": 2}, "toughness": {"kind": "integer", "value": 2}}]}],
}


def test_a_life_cost_is_paid_once_with_its_amount() -> None:
    net = build_petri_net([LEECH] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Leech": 1, "startLife:me": 3, "once:me:Leech": 1})
    marking = net.settle(net.fire(marking, "act:me:Leech:0"))
    assert marking["lifeLost:me"] == 2 and marking.get("Alive:me", 0) == 1
    assert marking["boostEot:me:Leech"] == 2


_MY_CREATURE = {"controller": {"kind": "controllerOf", "object": {"kind": "self"}}, "kind": "permanents",
                "where": {"kind": "cardTypeContains", "value": "Creature"}}
OFFERING: dict[str, Any] = {  # additional cost: sacrifice a creature; damage equal to its power, gain that much
    "name": "Offering", "typeLine": "Sorcery", "manaCost": "{B}",
    "rules": [{"kind": "spellAbility", "source": {"kind": "self"}, "effects": [],
               "declaration": {"kind": "castingDeclaration",
                               "additionalCosts": [{"kind": "sacrificePermanent", "bindPowerAs": "sacrificedPower",
                                                    "permanent": {"kind": "chosenObject", "id": "cost"}}],
                               "decisions": [{"kind": "chooseObjects", "id": "cost", "candidates": _MY_CREATURE,
                                              "quantity": {"kind": "exactly", "value": {"kind": "integer", "value": 1}}}]}},
              {"kind": "spellAbility", "source": {"kind": "self"},
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "players"}}]},
               "effects": [{"kind": "dealDamage", "amount": {"kind": "decisionResult", "decisionId": "sacrificedPower"},
                            "bindDealtAs": "dealt", "recipient": {"kind": "chosenTarget", "id": "target"},
                            "source": {"kind": "self"}},
                           {"kind": "gainLife", "amount": {"kind": "boundValue", "id": "dealt"},
                            "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}],
}
BLAST: dict[str, Any] = {  # effect: sacrifice a creature, damage equal to its power to each player
    "name": "Blast", "typeLine": "Sorcery", "manaCost": "{R}",
    "rules": [{"kind": "spellAbility", "source": {"kind": "self"}, "effects": [
        {"kind": "sacrificePermanents", "bind": "sacrificed", "count": {"kind": "integer", "value": 1},
         "player": {"kind": "controllerOf", "object": {"kind": "self"}},
         "where": {"kind": "cardTypeContains", "value": "Creature"}},
        {"kind": "dealDamage", "recipient": {"kind": "eachPlayer"}, "source": {"kind": "self"},
         "amount": {"kind": "powerOf", "object": {"kind": "singleBoundObject", "binding": "sacrificed"}}}]}],
}


def test_a_spell_reads_the_power_of_the_creature_it_sacrifices() -> None:
    net = build_petri_net([OFFERING] * 5 + [OGRE] * 5 + [BEAR] * 5, [BEAR] * 20)
    assert "cast:me:Offering" not in net.transitions  # no cast without a creature to sacrifice
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Ogre": 1, "bf:me:Bear": 1, "creatures:me": 2, "perms:me": 2, "hand:me": 1,
                    "hand:me:Offering": 1, "mana:me": 1, "mana:me:B": 1})
    marking = net.settle(net.fire(marking, "cast:me:Offering~Ogre"))
    assert marking.get("bf:me:Ogre", 0) == 0 and marking["gy:me:Ogre"] == 1 and marking["creatures:me"] == 1
    assert marking["lifeLost:opponent"] == 5 and marking["lifeGained:me"] == 5  # its power, and that much life


def test_an_effect_that_sacrifices_reads_the_sacrificed_power() -> None:
    net = build_petri_net([BLAST] * 5 + [OGRE] * 5, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Ogre": 1, "creatures:me": 1, "perms:me": 1, "hand:me": 1, "hand:me:Blast": 1,
                    "mana:me": 1, "mana:me:R": 1})
    marking = net.settle(net.fire(marking, "cast:me:Blast~Ogre"))
    assert marking["gy:me:Ogre"] == 1 and marking["lifeLost:opponent"] == 5 and marking["lifeLost:me"] == 5


HULK: dict[str, Any] = {  # enters: gain life equal to its own toughness
    "name": "Hulk", "typeLine": "Artifact Creature — Construct", "manaCost": "{B}", "power": "5", "toughness": "4",
    "rules": [{"kind": "triggeredAbility", "source": {"kind": "self"},
               "event": {"kind": "enterBattlefield", "object": {"kind": "self"}},
               "effects": [{"kind": "gainLife", "amount": {"kind": "toughnessOf", "object": {"kind": "self"}},
                            "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}],
}


def test_a_quantity_read_on_the_source_is_its_own_toughness() -> None:
    net = build_petri_net([HULK] * 5, [BEAR] * 20)
    gain = [w for place, w in net.transitions["cast:me:Hulk"].outputs if place == "lifeGained:me"]  # enters with it
    assert gain and gain[0].value({}) == 4
    assert gain[0].value({"toughEot:me:Hulk": 2}) == 6  # its live toughness


DRAINER: dict[str, Any] = {  # when it dies: target player loses 1 life, you gain 1
    "name": "Drainer", "typeLine": "Creature — Vampire", "manaCost": "{B}", "power": "2", "toughness": "2",
    "rules": [{"kind": "triggeredAbility", "source": {"kind": "self"},
               "event": {"kind": "permanentDied", "object": {"kind": "self"}},
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "targetPlayer", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "players"}}]},
               "effects": [{"kind": "loseLife", "amount": {"kind": "integer", "value": 1},
                            "player": {"kind": "chosenTarget", "id": "targetPlayer"}},
                           {"kind": "gainLife", "amount": {"kind": "integer", "value": 1},
                            "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}],
}
JOLT: dict[str, Any] = {  # 3 damage to any target
    "name": "Jolt", "typeLine": "Instant", "manaCost": "{R}",
    "rules": [{"kind": "spellAbility", "source": {"kind": "self"},
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "anyTarget"}}]},
               "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 3},
                            "recipient": {"kind": "chosenTarget", "id": "target"}, "source": {"kind": "self"}}]}],
}


def _life_arcs(t: Any) -> dict[str, float]:
    return {place: weight.value({}) for place, weight in t.outputs if place.startswith("lifeLost:")}


def test_a_target_player_effect_hits_the_one_player_chosen() -> None:
    net = build_petri_net([DRAINER] * 5, [BEAR] * 20)
    drains = [t for t in net.transitions.values() if t.kind == "trigger" and t.card == "Drainer"]
    assert sorted((t.provenance["targetPlayer"], tuple(_life_arcs(t).items())) for t in drains) == [
        ("me", (("lifeLost:me", 1.0),)), ("opponent", (("lifeLost:opponent", 1.0),))]


def test_damage_to_any_target_may_be_aimed_at_its_controller() -> None:
    net = build_petri_net([JOLT] * 5, [BEAR] * 20)
    assert _life_arcs(net.transitions["cast:me:Jolt"]) == {"lifeLost:opponent": 3.0}
    assert _life_arcs(net.transitions["cast:me:Jolt^self"]) == {"lifeLost:me": 3.0}
    assert _life_arcs(net.transitions["cast:me:Jolt@Bear"]) == {}  # a creature target: no player hit
    only_opponents = {**JOLT, "name": "Bolt", "rules": [{**JOLT["rules"][0], "declaration": {
        "kind": "castingDeclaration", "decisions": [{**JOLT["rules"][0]["declaration"]["decisions"][0],
                                                     "candidates": {"kind": "opponents"}}]}}]}
    assert "cast:me:Bolt^self" not in build_petri_net([only_opponents] * 5, [BEAR] * 20).transitions


def _removal(name: str, effect: str, candidates: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Instant", "manaCost": "{B}",
            "rules": [{"kind": "spellAbility", "source": {"kind": "self"},
                       "declaration": {"kind": "castingDeclaration", "decisions": [
                           {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                            "candidates": candidates}]},
                       "effects": [{"kind": effect, "permanent": {"id": "target", "kind": "chosenTarget"}}]}]}


_CREATURES = {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}


def test_a_removal_may_target_its_controllers_own_creature() -> None:
    net = build_petri_net([_removal("Doom", "destroyPermanent", _CREATURES)] * 5 + [OGRE] * 5, [BEAR] * 20)
    assert {"cast:me:Doom@Bear", "cast:me:Doom@Ogre:mine", "cast:me:Doom@Ogre@tapped:mine"} <= set(net.transitions)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"tapped:me:Ogre": 1, "creatures:me": 1, "perms:me": 1, "hand:me": 1, "hand:me:Doom": 1,
                    "mana:me": 1, "mana:me:B": 1})
    marking = net.settle(net.fire(marking, "cast:me:Doom@Ogre@tapped:mine"))
    assert marking.get("tapped:me:Ogre", 0) == 0 and marking["gy:me"] == 2 and marking.get("creatures:me", 0) == 0


def test_a_target_creature_you_control_is_never_the_opponents() -> None:
    yours = {**_CREATURES, "controller": {"kind": "controllerOf", "object": {"kind": "self"}}}
    net = build_petri_net([_removal("Recall", "returnToOwnersHand", yours)] * 5 + [OGRE] * 5, [BEAR] * 20)
    recalls = {t for t in net.transitions if t.startswith("cast:me:Recall@")}
    assert "cast:me:Recall@Ogre:mine" in recalls and not any("Bear" in t for t in recalls)
    theirs = {**_CREATURES, "controller": {"kind": "opponentsOf", "player": {"kind": "controllerOf", "object": {"kind": "self"}}}}
    net = build_petri_net([_removal("Smite", "destroyPermanent", theirs)] * 5 + [OGRE] * 5, [BEAR] * 20)
    assert "cast:me:Smite@Bear" in net.transitions and not any(t.endswith(":mine") for t in net.transitions)


def test_a_trigger_returning_a_creature_you_control_takes_one_of_mine() -> None:
    yours = {**_CREATURES, "controller": {"kind": "controllerOf", "object": {"kind": "self"}}, "excludeSource": True}
    wall: dict[str, Any] = {
        "name": "Gatekeeper", "typeLine": "Creature — Wall", "manaCost": "{W}", "power": "0", "toughness": "3",
        "rules": [{"kind": "triggeredAbility", "source": {"kind": "self"},
                   "event": {"kind": "enterBattlefield", "object": {"kind": "self"}},
                   "declaration": {"kind": "castingDeclaration", "decisions": [
                       {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1, "candidates": yours}]},
                   "effects": [{"kind": "returnToOwnersHand", "object": {"id": "target", "kind": "chosenTarget"}}]}]}
    net = build_petri_net([wall] * 5 + [OGRE] * 5, [BEAR] * 20)
    assert "cast:me:Gatekeeper@Ogre:mine" in net.transitions
    assert "cast:me:Gatekeeper@Gatekeeper:mine" not in net.transitions  # another target creature
    assert not any("Bear" in t for t in net.transitions if t.startswith("cast:me:Gatekeeper"))
    assert net.unclassified.get("edge:targets:creatures", 0) == 0


def _listener(name: str, event: dict[str, Any]) -> dict[str, Any]:
    return {"name": name, "typeLine": "Enchantment", "manaCost": "{B}",
            "rules": [{"kind": "triggeredAbility", "source": {"kind": "self"}, "event": event,
                       "effects": [{"kind": "loseLife", "amount": {"kind": "integer", "value": 1},
                                    "player": {"kind": "opponentsOf", "player": {"kind": "controllerOf",
                                                                                 "object": {"kind": "self"}}}}]}]}


def test_an_opponents_draw_fires_a_trigger_per_card_drawn() -> None:
    dreams = _listener("Dreams", {"kind": "cardDrawn", "opponentOfSourceController": True})
    net = build_petri_net([dreams] * 5, [BEAR] * 20)
    marking = initial_marking(net, active="opponent", step="main1")
    marking.update({"bf:me:Dreams": 2, "drawReq:opponent": 1, "lib:opponent": 1, "lib:opponent:Bear": 1})
    drawn = net.fire(marking, "draw:opponent:Bear")
    assert drawn["trig:me:Dreams:0"] == 2  # one per copy on the battlefield
    marking.update({"drawReq:me": 1, "drawReq:opponent": 0, "lib:me": 1, "lib:me:Dreams": 1})
    mine = net.fire(marking, "draw:me:Dreams")
    assert mine.get("trig:me:Dreams:0", 0) == 0  # its controller's draw: no trigger


def test_gaining_life_fires_the_controllers_life_gain_trigger() -> None:
    chalice = _listener("Chalice", {"kind": "lifeGained", "player": {"kind": "controllerOf", "object": {"kind": "self"}}})
    net = build_petri_net([chalice] * 5 + [OFFERING] * 5 + [OGRE] * 5, [BEAR] * 20)
    cast = net.transitions["cast:me:Offering~Ogre"]
    assert [w.value({"bf:me:Chalice": 1}) for p, w in cast.outputs if p == "trig:me:Chalice:0"] == [1]
    assert not any(p == "trig:me:Chalice:0" for t in net.transitions.values() if t.side == "opponent"
                   for p, _ in t.outputs)


SPORES: dict[str, Any] = {  # makes a 1/1 Saproling; sacrifice a Saproling: you gain 1 life
    "name": "Spores", "typeLine": "Creature — Fungus", "manaCost": "{G}", "power": "1", "toughness": "1",
    "rules": [{"kind": "triggeredAbility", "source": {"kind": "self"},
               "event": {"kind": "stepBegan", "step": "upkeep", "player": {"kind": "controllerOf", "object": {"kind": "self"}}},
               "effects": [{"kind": "createTokens", "quantity": {"kind": "integer", "value": 1},
                            "controller": {"kind": "controllerOf", "object": {"kind": "self"}},
                            "token": {"types": ["Creature"], "subtypes": ["Saproling"], "colors": ["Green"],
                                      "power": {"kind": "integer", "value": 1},
                                      "toughness": {"kind": "integer", "value": 1}, "abilities": []}}]},
              {"kind": "activatedAbility", "source": {"kind": "self"},
               "costs": [{"kind": "sacrificePermanent", "permanent": {"id": "cost", "kind": "chosenObject"}}],
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseObjects", "id": "cost", "quantity": {"kind": "exactly", "value": {"kind": "integer", "value": 1}},
                    "candidates": {"kind": "permanents", "where": {"kind": "subtypeContains", "value": "Saproling"},
                                   "controller": {"kind": "controllerOf", "object": {"kind": "self"}}}}]},
               "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 1},
                            "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}],
}


def test_a_token_the_ir_describes_is_a_kind_named_as_the_engine_names_it() -> None:
    net = build_petri_net([SPORES] * 5, [BEAR] * 20)
    assert net.kinds[("me", "Saproling")]["power"] == 1 and not net.kinds[("me", "Saproling")]["cardCopy"]
    assert ("new:me:Saproling", 1.0) in [(p, w.value({})) for p, w in net.transitions["trigger:me:Spores:0"].outputs]
    assert not any(t.startswith("cast:me:Saproling") for t in net.transitions)  # a token is never cast
    # a Saproling sacrificed by its subtype, never the Fungus
    assert "act:me:Spores:1~Saproling" in net.transitions and "act:me:Spores:1~Spores" not in net.transitions
    assert net.unclassified.get("cost:sacrificeAnother:notCreature", 0) == 0
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Spores": 1, "bf:me:Saproling": 1, "creatures:me": 2, "perms:me": 2})
    marking = net.settle(net.fire(marking, "act:me:Spores:1~Saproling"))
    assert marking.get("bf:me:Saproling", 0) == 0 and marking["lifeGained:me"] == 1
    assert marking.get("gy:me:Saproling", 0) == 0 and marking.get("gy:me", 0) == 0  # it ceases to exist


def test_the_reader_names_a_token_as_its_kind() -> None:
    net = build_petri_net([SPORES] * 5, [BEAR] * 20)
    token = {"instanceId": "t1", "controller": "p1", "owner": "p1",
             "definition": {"name": "Saproling Token", "typeLine": "Creature - Saproling", "isToken": True,
                            "power": "1", "toughness": "1", "rules": []}}
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": [token]},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": []}],
                   "activePlayerId": "p1", "step": "precombatMain"}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking.get("bf:me:Saproling") == 1 and not marking.get("bf:me:unlisted")


WITHER: dict[str, Any] = {  # target creature gets -1/-1 until end of turn
    "name": "Wither", "typeLine": "Instant", "manaCost": "{B}",
    "rules": [{"kind": "spellAbility", "source": {"kind": "self"},
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1, "candidates": _CREATURES}]},
               "effects": [{"kind": "modifyPowerToughness", "duration": {"kind": "untilEndOfCurrentTurn"},
                            "object": {"kind": "chosenTarget", "id": "target"},
                            "power": {"kind": "integer", "value": -1}, "toughness": {"kind": "integer", "value": -1}}]}],
}


def test_a_minus_one_on_a_target_kills_a_one_toughness_creature() -> None:
    elf = {**BEAR, "name": "Elf", "power": "1", "toughness": "1"}
    net = build_petri_net([WITHER] * 5 + [elf] * 5, [BEAR] * 10 + [elf] * 10)
    wither = {t for t in net.transitions if t.startswith("cast:me:Wither")}
    assert "cast:me:Wither@Elf" in wither and "cast:me:Wither@Elf:mine" in wither  # either side's X/1
    # a 2/2 survives -1/-1, smaller until end of turn: that creature, not its kind (the opponent
    # has several), read as damage marked on it
    shrunk = net.transitions["cast:me:Wither@Bear:marked"]
    assert ("bf:opponent:Bear", 1.0) in [(p, w.value({})) for p, w in shrunk.reads]
    assert {p: w.value({}) for p, w in shrunk.outputs if "Eot:" in p or p.startswith("dmg:")} == {"dmg:opponent:Bear": 1.0}
    assert "cast:me:Wither" not in net.transitions  # it must have a target: no move without one
    assert not any(p.startswith("powerEot:") for p, _ in shrunk.outputs)  # no pump
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:opponent:Elf": 1, "creatures:opponent": 1, "perms:opponent": 1, "hand:me": 1,
                    "hand:me:Wither": 1, "mana:me": 1, "mana:me:B": 1})
    marking = net.settle(net.fire(marking, "cast:me:Wither@Elf"))
    assert marking.get("bf:opponent:Elf", 0) == 0 and marking["gy:opponent"] == 1


SCOUT: dict[str, Any] = {  # a 1/1 flyer with an Adventure: target creature gets +2/+1 until end of turn
    "name": "Scout // Boon", "typeLine": "Creature — Scout // Sorcery — Adventure", "manaCost": "{W} // {1}{W}",
    "power": "1", "toughness": "1",
    "rules": [{"kind": "keywordAbility", "ability": {"kind": "flying"}, "source": {"kind": "self"}},
              {"kind": "adventureSpell", "spell": {
                  "name": "Boon", "manaCost": "{1}{W}", "typeLine": "Sorcery — Adventure",
                  "rules": [{"kind": "spellAbility", "source": {"kind": "self"},
                             "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 2},
                                          "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}]}}],
}


def test_an_adventure_is_cast_from_the_hand_then_its_creature_from_exile() -> None:
    net = build_petri_net([SCOUT] * 5, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Scout // Boon": 1, "mana:me": 3, "mana:me:W": 3})
    marking = net.settle(net.fire(marking, "cast:me:Boon"))
    assert marking["lifeGained:me"] == 2 and marking["exile:me"] == 1 and marking["adventure:me:Scout // Boon"] == 1
    assert marking.get("hand:me:Scout // Boon", 0) == 0 and marking.get("gy:me", 0) == 0
    marking = net.settle(net.fire(marking, "cast:me:Scout // Boon@adventure"))
    assert marking.get("exile:me", 0) == 0 and marking["creatures:me"] == 1 and marking.get("mana:me", 0) == 0
    cast = net.transitions["cast:me:Scout // Boon"]  # from the hand: the creature, for its own cost
    assert not any(p.startswith("gy:") for p, _ in cast.outputs) and ("mana:me:W", 1.0) in \
        [(p, w.value({})) for p, w in cast.inputs]



def test_only_an_exiled_adventurer_the_engine_lets_cast_is_read_as_on_an_adventure() -> None:
    net = build_petri_net([SCOUT] * 5, [BEAR] * 20)
    exiled = [{"instanceId": f"s{i}", "controller": "p1", "owner": "p1", "definition": SCOUT} for i in (1, 2)]
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": [],
                                "exile": exiled},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": []}],
                   "activePlayerId": "p1", "step": "precombatMain",
                   "permissions": [{"kind": "adventureCastPermission", "action": "play", "cardInstanceId": "s1",
                                    "playerId": "p1", "whileInZone": "exile"}]}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking["exile:me"] == 2  # s2 was exiled some other way: not castable from there
    assert marking["adventure:me:Scout // Boon"] == 1 and marking["adventure:me"] == 1
    del observation["permissions"]  # the Engine omits an empty list: nothing is on an adventure
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking.get("adventure:me:Scout // Boon", 0) == 0 and marking.get("adventure:me", 0) == 0


BEAST_FACES: dict[str, Any] = {  # a modal double-faced card: a 3/3 for {1}{G}{G}, or a land that enters tapped
    "name": "Beast // Grove", "typeLine": "Creature — Beast // Land", "manaCost": "{1}{G}{G}",
    "power": "3", "toughness": "3",
    "rules": [{"kind": "rulesMarker", "text": "Modal double-faced card faces.", "splitFaces": [
        {"name": "Beast", "typeLine": "Creature — Beast", "manaCost": "{1}{G}{G}", "power": "3",
         "toughness": "3", "rules": []},
        {"name": "Grove", "typeLine": "Land", "manaCost": "", "power": None, "toughness": None,
         "rules": [{"kind": "replacementEffect", "event": {"kind": "wouldEnterBattlefield", "object": {"kind": "self"}},
                    "replacement": [{"kind": "setEnteringState", "object": {"kind": "self"}, "tapped": True}],
                    "source": {"kind": "self"}},
                   {"kind": "manaAbility", "source": {"kind": "self"}, "costs": [{"kind": "tap", "object": {"kind": "self"}}],
                    "effects": [{"kind": "addMana", "mana": "{G}",
                                 "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}]}]}],
}
SPLIT: dict[str, Any] = {  # a split card: gain 2 life for {W}, or draw a card for {U}
    "name": "Gain // Draw", "typeLine": "Instant // Instant", "manaCost": "{W} // {U}",
    "rules": [{"kind": "rulesMarker", "text": "Split card faces.", "splitFaces": [
        {"name": "Gain", "typeLine": "Instant", "manaCost": "{W}", "rules": [
            {"kind": "spellAbility", "source": {"kind": "self"}, "effects": [
                {"kind": "gainLife", "amount": {"kind": "integer", "value": 2},
                 "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}]},
        {"name": "Draw", "typeLine": "Instant", "manaCost": "{U}", "rules": [
            {"kind": "spellAbility", "source": {"kind": "self"}, "effects": [
                {"kind": "drawCards", "count": {"kind": "integer", "value": 1},
                 "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}]}]}],
}


def test_a_modal_double_faced_card_is_played_as_its_land_or_cast_as_its_creature() -> None:
    net = build_petri_net([BEAST_FACES] * 5, [BEAR] * 20)
    assert "play:me:Beast // Grove" not in net.transitions and "cast:me:Beast // Grove" not in net.transitions
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 2, "hand:me:Beast // Grove": 2, "mana:me": 3, "mana:me:G": 3})
    played = net.settle(net.fire(marking, "play:me:Grove"))
    assert played.get("creatures:me", 0) == 0 and played.get("mana:me", 0) == 3  # it enters tapped
    assert played.get("tapped:me:Grove") == 1 and ("me", "Beast // Grove") not in net.kinds
    assert played["hand:me:Beast // Grove"] == 1
    cast = net.settle(net.fire(marking, "cast:me:Beast"))
    assert cast["creatures:me"] == 1 and cast.get("bf:me:Grove", 0) == 0 and cast["hand:me:Beast // Grove"] == 1
    assert net.kinds[("me", "Beast")]["card"] == "Beast // Grove"  # it dies as its card


def test_each_half_of_a_split_card_is_cast_from_the_card_in_hand() -> None:
    net = build_petri_net([SPLIT] * 5, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Gain // Draw": 1, "mana:me": 1, "mana:me:W": 1})
    marking = net.settle(net.fire(marking, "cast:me:Gain"))
    assert marking["lifeGained:me"] == 2 and marking["gy:me:Gain // Draw"] == 1 and marking.get("hand:me", 0) == 0
    assert any((p, w.value({})) == ("hand:me:Gain // Draw", 1.0) for p, w in net.transitions["cast:me:Draw"].inputs)


def test_a_modal_double_faced_land_is_read_as_its_card() -> None:
    split_land = {"name": "Ward // Field", "typeLine": "Instant // Land", "manaCost": "{1}{W}", "rules": []}
    net = build_petri_net([split_land] * 5, [BEAR] * 20)
    land = {"instanceId": "l1", "controller": "p1", "owner": "p1",
            "definition": {"name": "Field", "typeLine": "Land", "rules": []}}
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": [land]},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": []}],
                   "activePlayerId": "p1", "step": "precombatMain"}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking.get("bf:me:Ward // Field") == 1


BOOST: dict[str, Any] = {  # target creature gets +2/+1 until end of turn; any creature may be the target
    "name": "Boost", "typeLine": "Instant", "manaCost": "{W}",
    "rules": [{"kind": "spellAbility", "source": {"kind": "self"},
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"id": "targetPermanent", "kind": "chooseTargets", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
               "effects": [{"kind": "modifyPowerToughness", "duration": {"kind": "untilEndOfCurrentTurn"},
                            "object": {"kind": "chosenTarget", "id": "targetPermanent"},
                            "power": {"kind": "integer", "value": 2}, "toughness": {"kind": "integer", "value": 1}}]}],
}


def test_a_pump_on_any_target_creature_may_go_on_an_opponents_creature() -> None:
    net = build_petri_net([BOOST] * 10 + [BEAR] * 10, [BEAR] * 20)
    assert "cast:me:Boost" not in net.transitions  # it must have a target: no untargeted move
    # several Bears on each side: the pumped one moves to its pumped kind, +2/+1 in its body
    cast = net.transitions["cast:me:Boost@Bear:mine"]
    mine = {p: w.value({}) for p, w in cast.outputs}
    pumped = cast.provenance["pumpedKind"]
    assert mine[f"bf:me:{pumped}"] == 1 and "boostEot:me:Bear" not in mine and "powerEot:me" not in mine
    assert ("bf:me:Bear", 1.0) in [(p, w.value({})) for p, w in cast.inputs]
    assert (net.kinds[("me", pumped)]["power"], net.kinds[("me", pumped)]["toughness"]) == (4.0, 3.0)
    theirs = net.transitions["cast:me:Boost@Bear"]
    outputs = {p: w.value({}) for p, w in theirs.outputs}
    assert outputs[f"bf:opponent:{theirs.provenance['pumpedKind']}"] == 1 and "boostEot:opponent:Bear" not in outputs
    assert "powerEot:me" not in outputs and ("bf:opponent:Bear", 1.0) in [(p, w.value({})) for p, w in theirs.inputs]


LANDFALL_MANA: dict[str, Any] = {  # landfall: add one mana of any colour
    "name": "Snake", "typeLine": "Creature — Snake", "manaCost": "{1}{G}", "power": "2", "toughness": "1",
    "rules": [{"kind": "triggeredAbility", "source": {"kind": "self"},
               "event": {"kind": "permanentEntered", "player": {"kind": "controllerOf", "object": {"kind": "self"}},
                         "where": {"kind": "cardTypeContains", "value": "Land"}},
               "effects": [{"kind": "addMana", "mana": {"amount": 1, "kind": "chooseColor"},
                            "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}],
}
LANDFALL_PUMP: dict[str, Any] = {  # landfall: this creature gets +2/+2 until end of turn
    "name": "Behemoth", "typeLine": "Creature — Beast", "manaCost": "{2}{G}{G}", "power": "4", "toughness": "4",
    "rules": [{"kind": "triggeredAbility", "source": {"kind": "self"},
               "event": {"kind": "permanentEntered", "player": {"kind": "controllerOf", "object": {"kind": "self"}},
                         "where": {"kind": "cardTypeContains", "value": "Land"}},
               "effects": [{"kind": "modifyPowerToughness", "duration": {"kind": "untilEndOfCurrentTurn"},
                            "object": {"kind": "self"}, "power": {"kind": "integer", "value": 2},
                            "toughness": {"kind": "integer", "value": 2}}]}],
}


def test_a_landfall_trigger_adds_mana_and_pumps_its_own_creature() -> None:
    net = build_petri_net([LANDFALL_MANA] * 5 + [LANDFALL_PUMP] * 5 + [FOREST] * 10, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Forest": 1, "bf:me:Snake": 1, "bf:me:Behemoth": 1, "creatures:me": 2})
    marking = net.settle(net.fire(marking, "play:me:Forest"))
    assert marking["trig:me:Snake:0"] == 1  # a colour to choose: it waits for its controller
    # nothing to choose, but set off with the other one: which goes first is my choice
    assert marking["trig:me:Behemoth:0"] == 1 and "trigger:me:Behemoth:0~ordered" in net.transitions
    marking = net.settle(net.fire(marking, "trigger:me:Snake:0:G"))
    assert marking["mana:me:G"] == 1 and marking["mana:me"] == 1
    assert marking["boostEot:me:Behemoth"] == 2 and marking["toughEot:me:Behemoth"] == 2
    assert marking.get("powerEot:me", 0) == 0


def test_a_trigger_that_puts_a_counter_on_itself_grows_its_kind() -> None:
    hatchling = {**LANDFALL_PUMP, "name": "Hatchling", "rules": [{
        **LANDFALL_PUMP["rules"][0],
        "effects": [{"kind": "putCounters", "counter": "+1/+1", "count": {"kind": "integer", "value": 1},
                     "permanent": {"kind": "self"}}]}]}
    net = build_petri_net([hatchling] * 5 + [FOREST] * 10, [BEAR] * 20)
    outputs = {p: w.value({}) for p, w in net.transitions["trigger:me:Hatchling:0"].outputs}
    assert outputs == {"boost:me:Hatchling": 1, "tough:me:Hatchling": 1, "ctr:me:Hatchling": 1}


RETAINER: dict[str, Any] = {  # sacrifice it: return target legendary creature card from your graveyard to the battlefield
    "name": "Retainer", "typeLine": "Creature — Human", "manaCost": "{2}{W}", "power": "1", "toughness": "1",
    "rules": [{"kind": "activatedAbility", "source": {"kind": "self"},
               "costs": [{"kind": "sacrificePermanent", "permanent": {"kind": "self"}}],
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"id": "target", "kind": "chooseTargets", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "cards", "where": {"kind": "and", "operands": [
                        {"kind": "isLegendary"}, {"kind": "cardTypeContains", "value": "Creature"}]},
                        "zone": {"kind": "graveyard", "player": {"kind": "controllerOf", "object": {"kind": "self"}}}}}]},
               "effects": [{"kind": "moveCards", "cards": {"kind": "chosenTargets", "id": "target"},
                            "to": {"kind": "battlefield", "player": {"kind": "controllerOf", "object": {"kind": "self"}},
                                   "tapped": False}}]}],
}
HEIR: dict[str, Any] = {"name": "Heir", "typeLine": "Legendary Creature — Human", "manaCost": "{3}{B}",
                        "power": "3", "toughness": "3", "rules": []}


def test_a_creature_sacrificed_for_its_own_cost_may_have_just_arrived() -> None:
    net = build_petri_net([RETAINER] * 5 + [HEIR] * 5, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"new:me:Retainer": 1, "creatures:me": 1, "perms:me": 1, "gy:me": 1, "gy:me:Heir": 1})
    marking = net.settle(net.fire(marking, "act:me:Retainer:0:Heir@new"))
    assert marking["creatures:me"] == 1 and marking["gy:me:Retainer"] == 1 and marking.get("gy:me:Heir", 0) == 0
    assert marking.get("new:me:Retainer", 0) == 0 and marking["new:me:Heir"] == 1


OUTLET: dict[str, Any] = {  # sacrifice another creature: this gains indestructible until end of turn
    "name": "Outlet", "typeLine": "Creature — Vampire", "manaCost": "{2}{B}", "power": "2", "toughness": "2",
    "rules": [{"kind": "activatedAbility", "source": {"kind": "self"},
               "costs": [{"kind": "sacrificePermanent", "permanent": {"kind": "chosenObject", "id": "sacrificed"}}],
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"id": "sacrificed", "kind": "chooseObjects", "quantity": {"kind": "exactly", "value": {"kind": "integer", "value": 1}},
                    "candidates": {"kind": "permanents", "excludeSource": True,
                                   "controller": {"kind": "controllerOf", "object": {"kind": "self"}},
                                   "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
               "effects": [{"kind": "grantKeyword", "keyword": "indestructible", "object": {"kind": "self"},
                            "duration": {"kind": "untilEndOfCurrentTurn"}}]}],
}


def test_an_attacking_creature_may_be_sacrificed_before_it_deals_damage() -> None:
    net = build_petri_net([OUTLET] * 10 + [BEAR] * 10, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Outlet": 1, "atk:me:Bear": 1, "creatures:me": 2, "perms:me": 2})
    marking = net.fire(marking, "act:me:Outlet:0+indestructible@Outlet~Bear@atk")
    assert marking.get("atk:me:Bear", 0) == 0 and marking["creatures:me"] == 1 and marking["gy:me:Bear"] == 1


TOOLS: dict[str, Any] = {  # equipped creature gets +2/+2; equip: sacrifice a creature
    "name": "Tools", "typeLine": "Artifact — Equipment", "manaCost": "{3}",
    "rules": [{"kind": "staticAbility", "source": {"kind": "self"}, "modifiers": [
                  {"kind": "modifyPowerToughness", "objects": {"kind": "attachedPermanent", "attachment": {"kind": "self"}},
                   "power": {"kind": "integer", "value": 2}, "toughness": {"kind": "integer", "value": 2}}]},
              {"kind": "keywordAbility", "source": {"kind": "self"}, "ability": {"kind": "equip", "costs": [
                  {"kind": "sacrificePermanent", "where": {"kind": "cardTypeContains", "value": "Creature"}}]}}],
}
VOID: dict[str, Any] = {  # a card that would go to an opponent's graveyard is exiled instead
    "name": "Void", "typeLine": "Enchantment", "manaCost": "{2}{B}{B}",
    "rules": [{"kind": "staticAbility", "source": {"kind": "self"}, "modifiers": [
        {"kind": "replaceGraveyardDestination", "from": {"kind": "anyZone"}, "to": {"kind": "exile"},
         "graveyardOwners": {"kind": "opponentsOf", "player": {"kind": "controllerOf", "object": {"kind": "self"}}},
         "where": {"kind": "not", "operand": {"kind": "isToken"}}}]}],
}


def test_equip_pays_its_costs_at_sorcery_speed() -> None:
    net = build_petri_net([TOOLS] * 5 + [BEAR] * 15, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Tools": 1, "bf:me:Bear": 2, "creatures:me": 2, "perms:me": 3})
    marking = net.settle(net.fire(marking, "equip:me:Tools~Bear"))
    assert marking["bf:me:Bear"] == 1 and marking["creatures:me"] == 1 and marking["gy:me:Bear"] == 1
    assert marking["bf:me:Tools"] == 1


def test_a_card_bound_for_a_replaced_graveyard_is_exiled_instead() -> None:
    net = build_petri_net([BEAR] * 20, [VOID] * 5 + [BEAR] * 15)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:opponent:Void": 1, "gyExile:me": 1, "bf:me:Bear": 1, "creatures:me": 1, "perms:me": 1})
    marking.update({"gy:me:Bear": 1, "gy:me": 1})  # a Bear just died
    marking = net.settle(marking)
    assert marking.get("gy:me:Bear", 0) == 0 and marking.get("gy:me", 0) == 0 and marking["exile:me"] == 1
    assert "exileInstead:opponent:Bear" not in net.transitions  # only the opponents' graveyards


RIG: dict[str, Any] = {  # equipped creature gets +1/+1; whenever a creature you control enters, you may attach this to it
    "name": "Rig", "typeLine": "Artifact — Equipment", "manaCost": "{1}",
    "rules": [{"kind": "staticAbility", "source": {"kind": "self"}, "modifiers": [
                  {"kind": "modifyPowerToughness", "objects": {"kind": "attachedPermanent", "attachment": {"kind": "self"}},
                   "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 1}}]},
              {"kind": "triggeredAbility", "source": {"kind": "self"},
               "event": {"kind": "permanentEntered", "player": {"kind": "controllerOf", "object": {"kind": "self"}},
                         "where": {"kind": "cardTypeContains", "value": "Creature"}},
               "effects": [{"kind": "optionalEffects", "player": {"kind": "controllerOf", "object": {"kind": "self"}},
                            "effects": [{"kind": "attachPermanent", "attachment": {"kind": "self"},
                                         "to": {"kind": "observedEventObject", "event": "permanentEntered"}}]}]},
              {"kind": "keywordAbility", "source": {"kind": "self"},
               "ability": {"kind": "equip", "costs": [{"kind": "payMana", "manaCost": "{2}"}]}}],
}
GOAT: dict[str, Any] = {"name": "Goat", "typeLine": "Creature — Goat", "manaCost": "{W}", "power": "0",
                        "toughness": "1", "rules": []}


def test_an_equipment_moves_its_bonus_from_the_creature_it_was_on() -> None:
    net = build_petri_net([RIG] * 5 + [BEAR] * 10 + [GOAT] * 5, [BEAR] * 20)
    assert "cast:me:Rig@Bear" not in net.transitions  # it enters attached to nothing
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Rig": 1, "carry:me:Rig:Bear": 1, "boost:me:Bear": 1, "tough:me:Bear": 1,
                    "bf:me:Bear": 1, "creatures:me": 1, "perms:me": 2, "hand:me": 1, "hand:me:Goat": 1,
                    "mana:me": 1, "mana:me:W": 1})
    marking = net.settle(net.fire(marking, "cast:me:Goat"))  # its enter trigger resolves on its own
    assert marking["equipReq:me:Rig>Goat"] == 1  # to the creature that entered
    marking = net.fire(marking, "attach:me:Rig:Bear>Goat@new:entered")
    assert marking.get("boost:me:Bear", 0) == 0 and marking.get("tough:me:Bear", 0) == 0
    assert marking["boost:me:Goat"] == 1 and marking["tough:me:Goat"] == 1 and marking["carry:me:Rig:Goat"] == 1
    assert "attach:me:Rig:stays" in net.transitions and "equip:me:Rig" in net.transitions


BLADE: dict[str, Any] = {  # equipped creature gets +3/+0; equip {1}
    "name": "Blade", "typeLine": "Artifact — Equipment", "manaCost": "{1}",
    "rules": [{"kind": "staticAbility", "source": {"kind": "self"}, "modifiers": [
                  {"kind": "modifyPowerToughness", "objects": {"kind": "attachedPermanent", "attachment": {"kind": "self"}},
                   "power": {"kind": "integer", "value": 3}, "toughness": {"kind": "integer", "value": 0}}]},
              {"kind": "keywordAbility", "source": {"kind": "self"},
               "ability": {"kind": "equip", "costs": [{"kind": "payMana", "manaCost": "{1}"}]}}],
}


def test_an_open_equip_request_is_no_dead_end_for_the_relaxation_or_the_proof() -> None:
    from deepdeck_examples.effect_graph.adversarial import AndOrSearch

    ox = {"name": "Ox", "typeLine": "Creature — Ox", "manaCost": "{1}", "power": "1", "toughness": "1", "rules": []}
    elk = {"name": "Elk", "typeLine": "Creature — Elk", "manaCost": "{1}", "power": "1", "toughness": "1", "rules": []}
    net = build_petri_net([BLADE] * 4 + [ox] * 8 + [elk] * 8, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    # the Blade is on a summoning-sick Ox; moved to the Elk, the Elk's attack deals the 4 left
    marking.update({"bf:me:Blade": 1, "carry:me:Blade:Ox": 1, "boost:me:Ox": 3, "new:me:Ox": 1, "bf:me:Elk": 1,
                    "creatures:me": 2, "perms:me": 3, "mana:me": 1, "mana:me:C": 1, "startLife:opponent": 4,
                    "attacks:me": 1})
    marking = net.settle(marking)
    asked = net.settle(net.fire(marking, "equip:me:Blade"))
    assert asked["equipReq:me:Blade"] == 1
    assert Relaxation(net, "me").evaluate(asked).h < math.inf  # the request is answered, not a wall
    result = AndOrSearch(net, "me").prove(marking, max_nodes=3000, max_seconds=10)
    assert result.status == "proven"
    assert "attach:me:Blade:Ox>Elk" in [s.transition for steps, _ in result.line for s in steps]


def test_the_reader_places_an_equipment_on_the_creature_it_is_attached_to() -> None:
    net = build_petri_net([RIG] * 5 + [BEAR] * 15, [BEAR] * 20)
    bear = {"instanceId": "b1", "controller": "p1", "owner": "p1", "definition": BEAR}
    rig = {"instanceId": "r1", "controller": "p1", "owner": "p1", "attachedTo": "b1", "definition": RIG}
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": [bear, rig]},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": []}],
                   "activePlayerId": "p1", "step": "precombatMain"}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking.get("carry:me:Rig:Bear") == 1 and not marking.get("loose:me:Rig")


def test_the_reader_keeps_the_colour_of_floating_mana() -> None:
    net = build_petri_net([BEAR] * 20, [BEAR] * 20)
    observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": [],
                                "manaPool": [{"symbol": "W"}, {"symbol": "W"}, {"symbol": "G"}]},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": []}],
                   "activePlayerId": "p1", "step": "precombatMain"}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking["mana:me:W"] == 2 and marking["mana:me:G"] == 1 and not marking.get("mana:me:C")


PINGER: dict[str, Any] = {  # {T}: this deals 1 damage to target creature
    "name": "Pinger", "typeLine": "Creature — Wizard", "manaCost": "{1}{R}", "power": "1", "toughness": "1",
    "rules": [{"kind": "activatedAbility", "source": {"kind": "self"}, "costs": [{"kind": "tap", "object": {"kind": "self"}}],
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"id": "targetPermanent", "kind": "chooseTargets", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
               "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 1},
                            "recipient": {"kind": "chosenTarget", "id": "targetPermanent"}, "source": {"kind": "self"}}]}],
}


def test_damage_a_creature_survives_is_marked_and_a_second_hit_kills_it() -> None:
    net = build_petri_net([PINGER] * 20, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Pinger": 2, "creatures:me": 2, "bf:opponent:Bear": 1, "creatures:opponent": 1,
                    "perms:opponent": 1})
    marking = net.settle(net.fire(marking, "act:me:Pinger:0@Bear:marked"))
    assert marking["dmg:opponent:Bear"] == 1 and marking["bf:opponent:Bear"] == 1
    marking = net.settle(net.fire(marking, "act:me:Pinger:0@Bear"))
    assert marking.get("bf:opponent:Bear", 0) == 0 and marking["gy:opponent:Bear"] == 1
    assert marking.get("dmg:opponent:Bear", 0) == 0


def test_damage_to_each_permanent_of_a_filter_is_not_damage_to_a_player() -> None:
    spreader = {**PINGER, "name": "Spreader", "rules": [{**PINGER["rules"][0], "effects": [
        *PINGER["rules"][0]["effects"],
        {"kind": "dealDamage", "amount": {"kind": "integer", "value": 1}, "source": {"kind": "self"},
         "recipient": {"kind": "eachPermanent", "where": {"kind": "and", "operands": [
             {"kind": "cardTypeContains", "value": "Creature"},
             {"kind": "sharesCharacteristic", "characteristic": "name",
              "object": {"kind": "chosenTarget", "id": "targetPermanent"}}]}}}]}]}
    net = build_petri_net([spreader] * 20, [BEAR] * 20)
    abilities = [t for t in net.transitions.values() if t.id.startswith("act:me:Spreader")]
    assert abilities and not any(place.startswith("lifeLost:") for t in abilities for place, _ in t.outputs)


BOLSTER: dict[str, Any] = {  # bolster 3: three +1/+1 counters on a creature of yours with the least toughness
    "name": "Rally", "typeLine": "Instant", "manaCost": "{G}",
    "rules": [{"kind": "spellAbility", "source": {"kind": "self"}, "effects": [
        {"kind": "conditional", "condition": {"kind": "controlsPermanent", "where": {"kind": "cardTypeContains", "value": "Creature"}},
         "else": [], "then": [
             {"kind": "choosePermanents", "id": "bolstered", "minimum": {"kind": "integer", "value": 1},
              "maximum": {"kind": "integer", "value": 1}, "player": {"kind": "controllerOf", "object": {"kind": "self"}},
              "candidates": {"kind": "permanents", "controller": {"kind": "controllerOf", "object": {"kind": "self"}},
                             "where": {"kind": "cardTypeContains", "value": "Creature"},
                             "extremum": {"direction": "least", "property": "toughness"}}},
             {"kind": "putCounters", "counter": "+1/+1", "count": {"kind": "integer", "value": 3},
              "permanent": {"kind": "decisionResult", "decisionId": "bolstered"}}]}]}],
}


def test_bolster_puts_its_counters_on_the_creature_with_the_least_toughness() -> None:
    net = build_petri_net([BOLSTER] * 10 + [BEAR] * 5 + [WALL] * 5, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Bear": 1, "tapped:me:Wall": 1, "creatures:me": 2, "perms:me": 2, "hand:me": 1,
                    "hand:me:Rally": 1, "mana:me": 1, "mana:me:G": 1})
    on_wall = net.transitions["cast:me:Rally#me:Wall@tapped"]
    assert not net.enabled(marking, on_wall)  # the Bear has less toughness
    marking = net.settle(net.fire(marking, "cast:me:Rally#me:Bear"))
    assert marking["boost:me:Bear"] == 3 and marking["tough:me:Bear"] == 3 and not marking.get("counters:me")
    # once the Bear is bigger (5 toughness), the Wall (4) is the least
    marking.update({"hand:me": 1, "hand:me:Rally": 1, "mana:me": 1, "mana:me:G": 1})
    assert net.enabled(marking, on_wall) and not net.enabled(marking, net.transitions["cast:me:Rally#me:Bear"])


def test_damage_marked_on_a_creature_leaves_with_the_last_of_its_kind() -> None:
    theirs = {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"},
              "controller": {"kind": "playersExcept", "player": {"kind": "controllerOf", "object": {"kind": "self"}}}}
    net = build_petri_net([_removal("Recall", "returnToOwnersHand", theirs)] * 5 + [OGRE] * 5, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Recall": 1, "mana:me": 1, "mana:me:B": 1, "bf:opponent:Bear": 2,
                    "creatures:opponent": 2, "perms:opponent": 2, "dmg:opponent:Bear": 1})
    marking = net.settle(net.fire(marking, "cast:me:Recall@Bear"))
    assert marking["dmg:opponent:Bear"] == 1  # one Bear is left: the kind keeps its damage
    marking.update({"hand:me": 1, "hand:me:Recall": 1, "mana:me": 1, "mana:me:B": 1})
    marking = net.settle(net.fire(marking, "cast:me:Recall@Bear"))
    assert not marking.get("bf:opponent:Bear") and not marking.get("dmg:opponent:Bear")


def test_a_target_opponent_discards_what_their_hand_holds() -> None:
    spite = {"name": "Spite", "typeLine": "Creature — Spirit", "manaCost": "{1}{B}", "power": "2", "toughness": "1",
             "rules": [{"kind": "triggeredAbility", "source": {"kind": "self"},  # dies: target opponent discards a card
                        "event": {"kind": "permanentDied", "object": {"kind": "self"}},
                        "declaration": {"kind": "castingDeclaration", "decisions": [
                            {"kind": "chooseTargets", "id": "targetPlayer", "minimum": 1, "maximum": 1,
                             "candidates": {"kind": "players", "where": {"kind": "isOpponentOf", "player": {
                                 "kind": "controllerOf", "object": {"kind": "self"}}}}}]},
                        "effects": [{"kind": "discardCards", "count": {"kind": "integer", "value": 1},
                                     "player": {"kind": "chosenTarget", "id": "targetPlayer"}}]}]}
    net = build_petri_net([BEAR] * 20, [spite] * 20)
    trigger = net.transitions["trigger:opponent:Spite:0"]
    # a request on my hand, not its controller's: the discard resolves after (`discard_requests`)
    assert [p for p, _ in trigger.outputs if p.startswith("discardReq:")] == ["discardReq:me"]
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"trig:opponent:Spite:0": 1, "hand:opponent": 3})
    assert not net.settle(marking).get("trig:opponent:Spite:0")  # my empty hand: it resolves, discarding nothing
    marking.update({"hand:me": 2})
    after = net.settle(marking)
    assert after["hand:me"] == 1 and after["gy:me"] == 1 and after["hand:opponent"] == 3
    # a hand of named cards: the card discarded goes to the graveyard by name, never the count alone
    marking.update({"hand:me": 1, "hand:me:Bear": 1})
    after = net.settle(marking)
    assert not after.get("hand:me") and not after.get("hand:me:Bear") and after["gy:me:Bear"] == 1
    assert net.transitions["trigger:opponent:Spite:0~discard:Bear"].provenance["discards"] == "Bear"


def test_an_ability_granting_a_keyword_the_creature_has_may_be_activated_again() -> None:
    leaper = {"name": "Leaper", "typeLine": "Creature — Cat", "manaCost": "{1}{R}", "power": "2", "toughness": "2",
              "rules": [{"kind": "activatedAbility", "source": {"kind": "self"},  # it gains flying this turn
                         "effects": [{"kind": "grantKeyword", "keyword": "flying", "object": {"kind": "self"},
                                      "duration": {"kind": "untilEndOfCurrentTurn"}}]}]}
    net = build_petri_net([leaper] * 20, [BEAR] * 20)
    first, again = "act:me:Leaper:0+flying@Leaper", "act:me:Leaper:0+flying@Leaper+flying"
    assert first in net.transitions and again in net.transitions
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Leaper": 1, "creatures:me": 1, "perms:me": 1})
    marking = net.settle(net.fire(net.settle(net.fire(marking, first)), again))  # activated twice
    assert marking["bf:me:Leaper+flying"] == 1 and not marking.get("bf:me:Leaper")  # one creature, flying


def test_a_mana_ability_that_also_deals_damage_to_its_controller_costs_life() -> None:
    def adds(mana: object) -> dict:
        return {"kind": "addMana", "mana": mana, "player": {"kind": "controllerOf", "object": {"kind": "self"}}}
    tap = [{"kind": "tap", "object": {"kind": "self"}}]
    land = {"name": "Gloomland", "typeLine": "Land", "rules": [
        {"kind": "manaAbility", "source": {"kind": "self"}, "costs": tap, "effects": [adds("{C}")]},
        {"kind": "manaAbility", "source": {"kind": "self"}, "costs": tap, "effects": [  # {B}, and 1 damage to you
            adds({"kind": "chooseOne", "options": ["{W}", "{B}"]}),
            {"kind": "dealDamage", "amount": {"kind": "integer", "value": 1},
             "recipient": {"kind": "controllerOf", "object": {"kind": "self"}}, "source": {"kind": "self"}}]}]}
    net = build_petri_net([land] * 20, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Gloomland": 2, "lands:me": 2, "perms:me": 2})
    marking = net.settle(net.fire(net.settle(net.fire(marking, "mana:me:Gloomland:0")), "mana:me:Gloomland:1:B"))
    assert marking["lifeLost:me"] == 1 and marking["mana:me:B"] == 1  # the colourless one cost nothing


def test_a_modal_spell_has_the_targets_of_each_mode() -> None:
    def mode(name: str, where: dict) -> tuple[dict, dict]:
        chosen = {"kind": "selectionContains", "selection": {"decisionId": "chosenModes", "kind": "decisionResult"},
                  "value": name}
        target = {"id": f"{name}:targetPermanent", "kind": "chooseTargets", "minimum": 1, "maximum": 1,
                  "candidates": {"kind": "permanents", "where": where}, "condition": chosen}
        return target, {"kind": "conditional", "condition": chosen, "then": [
            {"kind": "destroyPermanent", "permanent": {"id": f"{name}:targetPermanent", "kind": "chosenTarget"}}]}
    beasts, beast = mode("mode1", {"kind": "subtypeContains", "value": "Bear"})
    charms, charm = mode("mode2", {"kind": "cardTypeContains", "value": "Enchantment"})
    verdict = {"name": "Twin Verdict", "typeLine": "Sorcery", "manaCost": "{W}", "rules": [{  # choose one
        "kind": "spellAbility", "source": {"kind": "self"}, "effects": [beast, charm],
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"id": "chosenModes", "kind": "chooseModes", "minimum": 1, "maximum": {"kind": "integer", "value": 1},
             "options": ["mode1", "mode2"], "allowRepeated": False}, beasts, charms]}}]}
    sigil = {"name": "Pale Sigil", "typeLine": "Enchantment", "manaCost": "{1}{W}", "rules": []}
    net = build_petri_net([verdict] * 20, [BEAR] * 10 + [sigil] * 10)
    assert "cast:me:Twin Verdict@Bear" in net.transitions  # the first mode
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me:Twin Verdict": 1, "hand:me": 1, "mana:me": 1, "mana:me:W": 1,
                    "bf:opponent:Pale Sigil": 1, "perms:opponent": 1})
    marking = net.settle(net.fire(marking, "cast:me:Twin Verdict@Pale Sigil"))  # the second
    assert marking["gy:opponent:Pale Sigil"] == 1 and not marking.get("bf:opponent:Pale Sigil")


def test_a_creature_entering_with_x_counters_pays_x_and_dies_with_none() -> None:
    golem = {"name": "Coil Golem", "typeLine": "Artifact Creature — Golem", "manaCost": "{X}{X}",
             "power": "0", "toughness": "0", "rules": [{  # enters with X +1/+1 counters
                 "kind": "replacementEffect", "source": {"kind": "self"},
                 "event": {"kind": "wouldEnterBattlefield", "object": {"kind": "self"}},
                 "replacement": [{"kind": "putEnteringCounters", "counter": "+1/+1",
                                  "count": {"kind": "decisionResult", "decisionId": "xValue"}}]}]}
    net = build_petri_net([golem] * 20, [BEAR] * 20)
    assert net.kinds[("me", "Coil Golem")]["power"] == 0  # not its best X
    assert "cast:me:Coil Golem" not in net.transitions
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me:Coil Golem": 2, "hand:me": 2, "mana:me": 4, "mana:me:C": 4})
    assert net.transitions["cast:me:Coil Golem:x2"].generic[1].value(marking) == 4  # X=2, paid twice
    dead = net.settle(net.fire(marking, "cast:me:Coil Golem:x0"))  # 0/0: put into the graveyard
    assert dead["gy:me:Coil Golem"] == 1 and not dead.get("new:me:Coil Golem") and not dead.get("creatures:me")
    big = net.settle(net.fire(marking, "cast:me:Coil Golem:x2"))
    assert big["new:me:Coil Golem"] == 1 and big["boost:me:Coil Golem"] == 2
    assert net.kinds[("me", "Coil Golem")]["toughness"] + big["tough:me:Coil Golem"] == 2  # a 2/2


def test_an_artifact_creature_that_leaves_leaves_the_artifact_count() -> None:
    gearling = {"name": "Gearling", "typeLine": "Artifact Creature — Construct", "manaCost": "{2}",
                "power": "2", "toughness": "2", "rules": []}
    net = build_petri_net([_removal("Doom", "destroyPermanent", _CREATURES)] * 20, [gearling] * 10 + [BEAR] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:opponent:Gearling": 1, "bf:opponent:Bear": 1, "creatures:opponent": 2, "perms:opponent": 2,
                    "artifacts:opponent": 1, "hand:me": 2, "hand:me:Doom": 2, "mana:me": 2, "mana:me:B": 2})
    bear_gone = net.settle(net.fire(marking, "cast:me:Doom@Bear"))
    assert bear_gone["artifacts:opponent"] == 1  # a creature that is no artifact: the count stays
    gone = net.settle(net.fire(marking, "cast:me:Doom@Gearling"))
    assert not gone.get("artifacts:opponent") and gone["gy:opponent:Gearling"] == 1


def test_looking_at_the_top_cards_and_ordering_them_marks_them_seen() -> None:
    def glimpse(name: str, ordered: bool) -> dict:
        mine = {"kind": "controllerOf", "object": {"kind": "self"}}
        look = [{"kind": "lookAtTopCards", "bind": "looked", "count": {"kind": "integer", "value": 3},
                 "zone": {"kind": "library", "player": mine}}]
        order = [{"kind": "chooseOrder", "id": "order", "player": mine,
                  "objects": {"kind": "boundObjects", "binding": "looked"}}] if ordered else []
        return {"name": name, "typeLine": "Sorcery", "manaCost": "{U}", "rules": [  # then draw a card
            {"kind": "spellAbility", "source": {"kind": "self"}, "effects": [*look, *order]},
            {"kind": "spellAbility", "source": {"kind": "self"}, "effects": [
                {"kind": "drawCards", "count": {"kind": "integer", "value": 1}, "player": mine}]}]}
    net = build_petri_net([glimpse("Glimpse", True)] * 10 + [glimpse("Peek", False)] * 10, [BEAR] * 20)
    for library, seen in ((5, 3), (2, 2)):  # no more than the library holds
        marking = initial_marking(net, active="me", step="main1")
        marking.update({"hand:me": 2, "hand:me:Glimpse": 1, "hand:me:Peek": 1, "mana:me": 1, "mana:me:U": 1,
                        "lib:me": library, "lib:me:Glimpse": library})
        looked = net.settle(net.fire(marking, "cast:me:Glimpse"))
        assert looked["libSeen:me"] == seen
        drawn = net.settle(net.fire(looked, "draw:me:Glimpse"))
        assert drawn["libSeen:me"] == seen - 1 and drawn["lib:me"] == library - 1  # the top card left
    peeked = net.settle(net.fire(marking, "cast:me:Peek"))  # looked at, not ordered: nothing seen
    assert not peeked.get("libSeen:me")


def test_an_anthem_for_other_creatures_of_a_type_leaves_the_others_out() -> None:
    from deepdeck_examples.effect_graph.petri import power_of, toughness_of

    def creature(name: str, subtype: str, rules: list) -> dict:
        return {"name": name, "typeLine": f"Creature — {subtype}", "manaCost": "{1}{B}", "power": "2",
                "toughness": "2", "rules": rules}
    lord = creature("Vemlord", "Vampire", [{  # other Vampires you control get +1/+1
        "kind": "staticAbility", "source": {"kind": "self"},
        "activeWhile": {"kind": "inZone", "object": {"kind": "self"}, "zone": {"kind": "battlefield"}},
        "modifiers": [{"kind": "modifyPowerToughness", "power": {"kind": "integer", "value": 1},
                       "toughness": {"kind": "integer", "value": 1},
                       "objects": {"kind": "permanents", "excludeSource": True,
                                   "controller": {"kind": "controllerOf", "object": {"kind": "self"}},
                                   "where": {"kind": "subtypeContains", "value": "Vampire"}}}]}])
    kin, other = creature("Vemkin", "Vampire", []), creature("Hedgeling", "Human", [])
    net = build_petri_net([lord] * 7 + [kin] * 7 + [other] * 6, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me:Vemlord": 1, "hand:me": 1, "mana:me": 2, "mana:me:B": 2})
    marking = net.settle(net.fire(marking, "cast:me:Vemlord"))
    stats = {name: (power_of("me", name, net.kinds[("me", name)]).value(marking),
                    toughness_of("me", name, net.kinds[("me", name)]).value(marking))
             for name in ("Vemlord", "Vemkin", "Hedgeling")}
    assert stats == {"Vemlord": (2, 2), "Vemkin": (3, 3), "Hedgeling": (2, 2)}
    # the reader takes the live power: an anthem the Engine does not apply now adds nothing
    for modifier in (0, 1):
        cards = [{"instanceId": f"c{i}", "controller": "p1", "owner": "p1", "definition": definition,
                  "powerModifier": modifier if definition is kin else 0, "toughnessModifier": 0}
                 for i, definition in enumerate((lord, kin))]
        observation = {"players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": cards},
                                   {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": []}],
                       "activePlayerId": "p1", "step": "precombatMain"}
        read = marking_from_decision(net, {"playerId": "p1", "observation": observation})
        assert power_of("me", "Vemkin", net.kinds[("me", "Vemkin")]).value(read) == 2 + modifier


def test_a_keyword_the_engine_shows_puts_the_creature_in_its_derived_kind() -> None:
    leaper = {"name": "Leaper", "typeLine": "Creature — Cat", "manaCost": "{1}{R}", "power": "2", "toughness": "2",
              "rules": [{"kind": "activatedAbility", "source": {"kind": "self"},  # it gains flying this turn
                         "effects": [{"kind": "grantKeyword", "keyword": "flying", "object": {"kind": "self"},
                                      "duration": {"kind": "untilEndOfCurrentTurn"}}]}]}
    net = build_petri_net([leaper] * 20, [BEAR] * 20)

    def read(keywords: list[str]) -> dict[str, float]:
        me = {"id": "p1", "life": 20, "library": [{}] * 30, "hand": [], "graveyard": [], "exile": [],
              "battlefield": [{"definition": leaper, "instanceId": "leaper", "tapped": False}]}
        them = {"id": "p2", "life": 20, "library": [{}] * 30, "hand": [{}] * 7, "battlefield": [], "graveyard": []}
        observation = {"players": [me, them], "activePlayer": 0, "step": "precombatMain", "turnNumber": 3,
                       "calculatedStats": {"leaper": {"currentPower": 3, "currentToughness": 2, "keywords": keywords}}}
        marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
        assert C.observed_view(net, observation, "p1", marking=marking)["bf:me:Leaper"] == 1
        return marking

    flying, grounded = read(["flying", "haste"]), read([])  # haste makes no kind of its own
    assert flying["bf:me:Leaper+flying"] == 1 and not flying.get("bf:me:Leaper")
    assert grounded["bf:me:Leaper"] == 1 and not grounded.get("bf:me:Leaper+flying")
    assert C.view(net, flying)["keyword:me:Leaper:flying"] == 1
    assert not C.view(net, grounded).get("keyword:me:Leaper:flying")  # the two views differ
    assert C.view(net, flying)["power:me"] == C.view(net, grounded)["power:me"] == 3  # the live power, once


def test_the_cards_shown_on_top_of_a_library_are_seen() -> None:
    net = build_petri_net([FOREST] * 10 + [BEAR] * 10, [BEAR] * 20)
    hidden = {"instanceId": "hidden:library:p1:0", "definition": {"name": "Hidden card", "rules": []}}
    forest, bear = {"instanceId": "f1", "definition": FOREST}, {"instanceId": "b1", "definition": BEAR}
    for library, seen in (([hidden, forest, bear], 2), ([forest, bear], 2), ([forest, hidden], 0), ([], 0)):
        observation = _observation([], 0)
        observation["observation"]["players"][0]["library"] = library  # its top last
        marking = marking_from_decision(net, observation)
        assert marking.get("lib:me", 0) == len(library) and marking.get("libSeen:me", 0) == seen


def test_an_equipment_that_attaches_to_the_creature_that_entered_offers_only_that_one() -> None:
    net = build_petri_net([RIG] * 5 + [BEAR] * 10 + [GOAT] * 5, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Rig": 1, "carry:me:Rig:Bear": 1, "boost:me:Bear": 1, "tough:me:Bear": 1,
                    "bf:me:Bear": 1, "creatures:me": 1, "perms:me": 2, "hand:me": 1, "hand:me:Goat": 1,
                    "mana:me": 1, "mana:me:W": 1})
    marking = net.fire(marking, "cast:me:Goat")
    assert marking.get("trig:me:Rig:1@Goat") == 1 and not marking.get("trig:me:Rig:1")
    moves = [t for t in net.enabled_transitions(net.fire(marking, "trigger:me:Rig:1@Goat"))
             if t.kind == "attach"]
    assert sorted(t.id for t in moves) == ["attach:me:Rig:Bear>Goat@new:entered", "attach:me:Rig:stays>Goat"]
    declined = net.settle(net.fire(net.fire(marking, "trigger:me:Rig:1@Goat"), "attach:me:Rig:stays>Goat"))
    assert declined["carry:me:Rig:Bear"] == 1 and not declined.get("equipReq:me:Rig>Goat")
    moved = net.settle(net.fire(net.fire(marking, "trigger:me:Rig:1@Goat"), "attach:me:Rig:Bear>Goat@new:entered"))
    assert moved["carry:me:Rig:Goat"] == 1 and moved["boost:me:Goat"] == 1 and not moved.get("boost:me:Bear")


def test_a_keyword_shown_on_an_enchanted_creature_finds_its_kind_through_the_aura() -> None:
    leaper = {"name": "Leaper", "typeLine": "Creature — Cat", "manaCost": "{1}{R}", "power": "2", "toughness": "2",
              "rules": [{"kind": "activatedAbility", "source": {"kind": "self"},  # it gains flying this turn
                         "effects": [{"kind": "grantKeyword", "keyword": "flying", "object": {"kind": "self"},
                                      "duration": {"kind": "untilEndOfCurrentTurn"}}]}]}
    mark = {"name": "Ember Mark", "typeLine": "Enchantment — Aura", "manaCost": "{R}", "rules": [  # +1/+0, trample
        {"kind": "keywordAbility", "source": {"kind": "self"},
         "ability": {"kind": "enchant", "where": {"kind": "cardTypeContains", "value": "Creature"}}},
        {"kind": "staticAbility", "source": {"kind": "self"}, "modifiers": [
            {"kind": "modifyPowerToughness", "objects": {"kind": "attachedPermanent", "attachment": {"kind": "self"}},
             "power": {"kind": "integer", "value": 1}, "toughness": {"kind": "integer", "value": 0}},
            {"kind": "grantKeyword", "keyword": "trample",
             "objects": {"kind": "attachedPermanent", "attachment": {"kind": "self"}}}]}]}
    net = build_petri_net([leaper] * 10 + [mark] * 10, [BEAR] * 20)
    me = {"id": "p1", "life": 20, "library": [{}] * 30, "hand": [], "graveyard": [], "exile": [], "battlefield": [
        {"definition": leaper, "instanceId": "leaper", "tapped": False},
        {"definition": mark, "instanceId": "mark", "attachedTo": "leaper", "tapped": False}]}
    them = {"id": "p2", "life": 20, "library": [{}] * 30, "hand": [{}] * 7, "battlefield": [], "graveyard": []}
    observation = {"players": [me, them], "activePlayer": 0, "step": "precombatMain", "turnNumber": 3,
                   "calculatedStats": {"leaper": {"currentPower": 3, "currentToughness": 2,
                                                  "keywords": ["flying", "trample"]}}}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    seen = C.view(net, marking)
    assert seen["keyword:me:Leaper:flying"] == 1 and seen["keyword:me:Leaper:trample"] == 1
    assert seen["power:me"] == 3  # the live power, once


def test_an_ability_that_must_target_a_creature_has_no_move_without_one() -> None:
    pinger = {"name": "Gearling", "typeLine": "Creature — Construct", "manaCost": "{1}{R}", "power": "1",
              "toughness": "3", "rules": [{"kind": "activatedAbility", "source": {"kind": "self"},  # {T}: 1 damage
        "costs": [{"kind": "tap", "object": {"kind": "self"}}],
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
        "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 1}, "source": {"kind": "self"},
                     "recipient": {"id": "targetPermanent", "kind": "chosenTarget"}}]}]}
    net = build_petri_net([pinger] * 10 + [BEAR] * 10, [BEAR] * 20)
    pings = {t for t in net.transitions if t.startswith("act:me:Gearling:0")}
    assert "act:me:Gearling:0" not in pings  # it must have a target
    assert "act:me:Gearling:0@Bear:marked" in pings and "act:me:Gearling:0@Bear:marked:mine" in pings  # either side's
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Gearling": 1, "bf:me:Bear": 1, "creatures:me": 2, "perms:me": 2})
    marking = net.fire(marking, "act:me:Gearling:0@Bear:marked:mine")
    assert marking["dmg:me:Bear"] == 1 and marking["tapped:me:Gearling"] == 1  # the damage is on my Bear
    # a target whose effect holds on a condition (its mana value): the spell may do nothing to it
    target = {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
              "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}
    snuff = {"name": "Snuff", "typeLine": "Instant", "manaCost": "{B}", "rules": [
        {"kind": "spellAbility", "source": {"kind": "self"},
         "declaration": {"kind": "castingDeclaration", "decisions": [target]},
         "effects": [{"kind": "conditionalEffect", "else": [], "condition": {
             "kind": "objectMatchesFilter", "object": {"id": "targetPermanent", "kind": "chosenTarget"},
             "where": {"kind": "compare", "left": {"kind": "manaValueOf", "object": {"kind": "candidate"}},
                       "operator": "<=", "right": {"kind": "integer", "value": 2}}},
             "then": [{"kind": "destroyPermanent", "permanent": {"id": "targetPermanent", "kind": "chosenTarget"}}]}]}]}
    net = build_petri_net([snuff] * 10 + [BEAR] * 10, [BEAR] * 20)
    assert "cast:me:Snuff" in net.transitions and "cast:me:Snuff@Bear" in net.transitions


def test_a_spell_on_the_stack_is_out_of_the_library() -> None:
    bolt = {"name": "Twin Verdict", "typeLine": "Instant", "manaCost": "{R}", "rules": []}
    net = build_petri_net([bolt] * 2 + [FOREST] * 18, [BEAR] * 20)
    observation = _observation([], 0)
    observation["observation"]["stack"] = [{"card": {"definition": bolt, "instanceId": "v1", "owner": "p1"}}]
    marking = marking_from_decision(net, observation, decks={"me": [bolt] * 2 + [FOREST] * 18})
    assert marking["lib:me:Twin Verdict"] == 1  # one cast, one left


def test_my_equipment_moves_once_a_turn_unless_a_move_pays() -> None:
    def ready(net: Any) -> dict[str, float]:
        marking = initial_marking(net, active="me", step="main1")
        marking.update({"bf:me:Rig": 1, "loose:me:Rig": 1, "bf:me:Bear": 1, "bf:me:Goat": 1, "creatures:me": 2,
                        "perms:me": 3, "mana:me": 4, "mana:me:C": 4})
        marking = net.settle(net.fire(marking, "equip:me:Rig"))
        return net.settle(net.fire(marking, "attach:me:Rig:loose>Bear"))
    net = build_petri_net([RIG] * 5 + [BEAR] * 10 + [GOAT] * 5, [BEAR] * 20)
    moved = ready(net)
    assert moved["carry:me:Rig:Bear"] == 1 and moved["equipped:me:Rig"] == 1
    assert not net.enabled(moved, net.transitions["equip:me:Rig"])  # a second move this turn: only its bonus moves
    theirs = build_petri_net([BEAR] * 20, [RIG] * 5 + [BEAR] * 15)
    assert not [g for g in theirs.transitions["equip:opponent:Rig"].guards if g.place.startswith("equipped:")]  # never theirs
    turn = fire_passes_until(net, moved, "me", "end", settle=True)
    assert not fire_passes_until(net, turn, "opponent", "upkeep", settle=True).get("equipped:me:Rig")  # a new turn
    # a creature of mine that rewards being targeted: moving it again may pay
    wary = {**GOAT, "name": "Hedgeling", "rules": [{"kind": "triggeredAbility", "source": {"kind": "self"},
            "event": {"kind": "becameTarget", "object": {"kind": "self"}},
            "effects": [{"kind": "drawCards", "count": {"kind": "integer", "value": 1},
                         "player": {"kind": "controllerOf", "object": {"kind": "self"}}}]}]}
    net = build_petri_net([RIG] * 5 + [BEAR] * 10 + [GOAT] * 4 + [wary], [BEAR] * 20)
    assert not [g for g in net.transitions["equip:me:Rig"].guards if g.place.startswith("equipped:")] and \
        net.enabled(ready(net), net.transitions["equip:me:Rig"])


SURGE: dict[str, Any] = {  # you get 3 energy, then pay any amount of energy: that much damage to a creature
    "name": "Surge", "typeLine": "Instant", "manaCost": "{R}",
    "rules": [{"kind": "spellAbility", "source": {"kind": "self"},
               "declaration": {"kind": "castingDeclaration", "decisions": [
                   {"kind": "chooseTargets", "id": "target", "minimum": 1, "maximum": 1,
                    "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
               "effects": [
                   {"kind": "addPlayerCounters", "counter": "energy", "count": {"kind": "integer", "value": 3},
                    "player": CONTROLLER},
                   {"kind": "chooseNumber", "id": "n", "bind": "n:paid", "player": CONTROLLER,
                    "minimum": {"kind": "integer", "value": 0},
                    "maximum": {"kind": "countPlayerCounters", "counter": "energy", "player": CONTROLLER}},
                   {"kind": "payCost", "player": CONTROLLER, "cost": {
                       "kind": "payPlayerCounters", "counter": "energy", "count": {"kind": "boundValue", "id": "n:paid"}}},
                   {"kind": "dealDamage", "amount": {"kind": "boundValue", "id": "n:paid"}, "source": {"kind": "self"},
                    "recipient": {"kind": "chosenTarget", "id": "target"}}]}],
}


def test_a_number_chosen_at_resolution_is_one_variant_per_number() -> None:
    net = build_petri_net([SURGE] * 5, [BEAR] * 20)
    assert not net.unclassified
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:opponent:Bear": 1, "creatures:opponent": 1, "perms:opponent": 1,
                    "hand:me": 1, "hand:me:Surge": 1, "mana:me": 1, "mana:me:R": 1})
    kept = net.settle(net.fire(dict(marking), "cast:me:Surge:n0@Bear:marked"))  # no energy needed first
    assert kept["counters:me"] == 3 and kept["bf:opponent:Bear"] == 1  # chooses 0: banks the energy
    spent = net.settle(net.fire(dict(marking), "cast:me:Surge:n2@Bear"))
    assert spent["counters:me"] == 1 and spent.get("bf:opponent:Bear", 0) == 0  # pays 2: kills the bear
    assert not net.enabled(marking, net.transitions["cast:me:Surge:n4@Bear"])  # more than it has
    assert net.enabled({**marking, "counters:me": 1}, net.transitions["cast:me:Surge:n4@Bear"])


def test_a_search_of_an_unknown_or_empty_library_still_pays_its_costs() -> None:
    seeker = {"name": "Grave Seeker", "typeLine": "Creature — Demon", "manaCost": "{3}{B}", "power": "3",
              "toughness": "3", "rules": [{
                  "kind": "activatedAbility", "source": {"kind": "self"},
                  "costs": [{"kind": "payLife", "amount": {"kind": "integer", "value": 2},
                             "player": {"kind": "controllerOf", "object": {"kind": "self"}}}],
                  "effects": [{"kind": "chooseCards", "id": "searchedCards", "minimum": 1, "maximum": 1,
                               "player": {"kind": "controllerOf", "object": {"kind": "self"}},
                               "candidates": {"kind": "cards", "where": None, "zone": {
                                   "kind": "library", "player": {"kind": "controllerOf", "object": {"kind": "self"}}}}},
                              {"kind": "moveCards", "cards": {"kind": "decisionResult", "decisionId": "searchedCards"},
                               "to": {"kind": "hand", "player": {"kind": "controllerOf", "object": {"kind": "self"}}}}]}]}
    net = build_petri_net([BEAR] * 20, [seeker] * 10 + [BEAR] * 10)
    marking = initial_marking(net, active="opponent", step="main1")
    marking.update({"bf:opponent:Grave Seeker": 1, "creatures:opponent": 1, "perms:opponent": 1})
    for place in [p for p in marking if p.startswith("lib:opponent")]:
        marking[place] = 0
    empty = [t for t in net.transitions.values() if t.card == "Grave Seeker" and t.kind == "activate"
             and net.enabled(marking, t)]
    assert [t.id for t in empty] == ["act:opponent:Grave Seeker:0:nothing"]
    assert net.fire(marking, empty[0])["lifeLost:opponent"] == 2  # its cost paid, no card found
    marking["lib:opponent"] = 5  # five cards, none known by name
    found = [t.id for t in net.transitions.values() if t.card == "Grave Seeker" and net.enabled(marking, t)]
    assert found == ["act:opponent:Grave Seeker:0:unknown"]
    assert net.fire(marking, found[0])["hand:opponent"] == marking.get("hand:opponent", 0) + 1


def _count(where: dict[str, Any], **player: Any) -> dict[str, Any]:
    return {"kind": "countPermanents", "where": where, **player}


AURA_TYPE = {"kind": "subtypeContains", "value": "Aura"}
ENCHANTMENT_TYPE = {"kind": "cardTypeContains", "value": "Enchantment"}
VEIL = {"name": "Veil Ward", "typeLine": "Enchantment — Aura", "manaCost": "{W}", "rules": [  # enchant creature
    {"kind": "keywordAbility", "source": {"kind": "self"},
     "ability": {"kind": "enchant", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]}


def test_a_creature_grows_with_each_aura_on_the_battlefield() -> None:
    horn = {"name": "Glimmerhorn", "typeLine": "Creature — Beast", "manaCost": "{G}", "power": "2", "toughness": "2",
            "rules": [{"kind": "staticAbility", "source": {"kind": "self"}, "modifiers": [
                {"kind": "modifyPowerToughness", "objects": {"kind": "self"},
                 "power": _count(AURA_TYPE, allPlayers=True), "toughness": _count(AURA_TYPE, allPlayers=True)}]}]}
    net = build_petri_net([horn] * 10 + [VEIL] * 10, [VEIL] * 10 + [BEAR] * 10)
    assert net.families["count:self"]
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Veil Ward": 1, "mana:me": 1, "mana:me:W": 1, "bf:me:Glimmerhorn": 1,
                    "creatures:me": 1, "perms:me": 1, "bf:opponent:Veil Ward": 1, "perms:opponent": 1})
    marking = net.settle(marking)  # the opponent's Aura counts too
    assert marking["boost:me:Glimmerhorn"] == 1 and marking["tough:me:Glimmerhorn"] == 1
    cast = next(t for t in net.transitions if t.startswith("cast:me:Veil Ward"))
    marking = net.settle(net.fire(marking, cast))
    assert marking["boost:me:Glimmerhorn"] == 2
    marking["bf:opponent:Veil Ward"] = 0  # an Aura leaves: one less
    assert net.settle(marking)["boost:me:Glimmerhorn"] == 1


def test_an_aura_gives_its_creature_a_bonus_for_each_enchantment_its_controller_has() -> None:
    crest = {"name": "Hollow Crest", "typeLine": "Enchantment — Aura", "manaCost": "{W}", "rules": [
        {"kind": "keywordAbility", "source": {"kind": "self"},
         "ability": {"kind": "enchant", "where": {"kind": "cardTypeContains", "value": "Creature"}}},
        {"kind": "staticAbility", "source": {"kind": "self"}, "modifiers": [
            {"kind": "modifyPowerToughness", "objects": {"kind": "attachedPermanent", "attachment": {"kind": "self"}},
             "power": {"kind": "multiply", "left": {"kind": "integer", "value": 2},
                       "right": _count(ENCHANTMENT_TYPE, player={"kind": "controllerOf", "object": {"kind": "self"}})},
             "toughness": {"kind": "multiply", "left": {"kind": "integer", "value": 2},
                           "right": _count(ENCHANTMENT_TYPE, player={"kind": "controllerOf", "object": {"kind": "self"}})}}]}]}
    net = build_petri_net([crest] * 5 + [VEIL] * 5 + [BEAR] * 10, [VEIL] * 10 + [BEAR] * 10)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 2, "hand:me:Hollow Crest": 1, "hand:me:Veil Ward": 1, "mana:me": 2, "mana:me:W": 2,
                    "bf:me:Bear": 1, "creatures:me": 1, "perms:me": 1, "bf:opponent:Veil Ward": 1})
    marking = net.settle(net.fire(marking, "cast:me:Hollow Crest@Bear"))
    assert marking["boost:me:Bear"] == 2 and marking["tough:me:Bear"] == 2  # itself; not the opponent's
    cast = next(t for t in net.transitions if t.startswith("cast:me:Veil Ward"))
    assert net.settle(net.fire(marking, cast))["boost:me:Bear"] == 4
    # an Equipment with the same bonus enters attached to nothing
    band = {**crest, "name": "Lattice Band", "typeLine": "Artifact — Equipment", "rules": [
        crest["rules"][1], {"kind": "keywordAbility", "source": {"kind": "self"},
                            "ability": {"kind": "equip", "costs": [{"kind": "payMana", "manaCost": "{1}"}]}}]}
    net = build_petri_net([band] * 5 + [VEIL] * 5 + [BEAR] * 10, [BEAR] * 20)
    assert [t for t in net.transitions if t.startswith("cast:me:Lattice Band")] == ["cast:me:Lattice Band"]


def test_the_reader_gives_a_count_bonus_to_a_creature_not_out_yet() -> None:
    horn = {"name": "Glimmerhorn", "typeLine": "Creature — Beast", "manaCost": "{G}", "power": "2", "toughness": "2",
            "rules": [{"kind": "staticAbility", "source": {"kind": "self"}, "modifiers": [
                {"kind": "modifyPowerToughness", "objects": {"kind": "self"},
                 "power": _count(AURA_TYPE, allPlayers=True), "toughness": _count(AURA_TYPE, allPlayers=True)}]}]}
    net = build_petri_net([horn] * 10 + [VEIL] * 10, [BEAR] * 20)
    me = {"id": "p1", "life": 20, "library": [{}] * 30, "hand": [{"definition": horn, "instanceId": "h"}],
          "graveyard": [], "exile": [], "battlefield": [{"definition": VEIL, "instanceId": "v", "tapped": False}]}
    them = {"id": "p2", "life": 20, "library": [{}] * 30, "hand": [{}] * 7, "battlefield": [], "graveyard": []}
    observation = {"players": [me, them], "activePlayer": 0, "step": "precombatMain", "turnNumber": 3}
    marking = marking_from_decision(net, {"playerId": "p1", "observation": observation})
    assert marking["boost:me:Glimmerhorn"] == 1 and net.settle(marking) == marking  # in step: nothing moves


def test_a_creature_that_may_enter_as_a_copy_enters_as_one_of_mine_or_dies() -> None:
    twin = {"name": "Glass Twin", "typeLine": "Creature — Shapeshifter", "manaCost": "{2}{U}", "power": "0",
             "toughness": "0", "rules": [{
                 "kind": "replacementEffect", "source": {"kind": "self"},
                 "event": {"kind": "wouldEnterBattlefield", "object": {"kind": "self"}},
                 "decisions": [{"id": "entryCopy", "kind": "chooseBattlefieldPermanent", "optional": True,
                                "controlledByEnteringController": True,
                                "where": {"kind": "cardTypeContains", "value": "Creature"}}],
                 "replacement": [{"kind": "copyEnteringPermanent", "decisionId": "entryCopy", "tapped": False}]}]}
    net = build_petri_net([twin] * 10 + [BEAR] * 10, [BEAR] * 20)
    copy = net.transitions["cast:me:Glass Twin~copy:Bear"]
    assert {p for p, _ in copy.outputs} >= {"new:me:Bear", "creatures:me"} and "new:me:Glass Twin" not in \
        {p for p, _ in copy.outputs}
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"hand:me": 1, "hand:me:Glass Twin": 1, "mana:me": 3, "mana:me:U": 3})
    assert not net.enabled(marking, copy)  # no creature of mine to copy
    marking.update({"bf:me:Bear": 1, "creatures:me": 1, "perms:me": 1})
    assert net.settle(net.fire(marking, copy))["new:me:Bear"] == 1
    nothing = net.settle(net.fire(marking, "cast:me:Glass Twin"))  # a 0/0 that copies nothing dies
    assert nothing["gy:me:Glass Twin"] == 1 and nothing["creatures:me"] == 1 and not nothing.get("new:me:Glass Twin")
    boosted = net.settle(net.fire({**marking, "tough:me:Glass Twin": 1}, "cast:me:Glass Twin"))
    assert boosted["new:me:Glass Twin"] == 1  # with toughness, it stays


def test_that_creature_s_controller_is_whose_creature_the_event_names() -> None:
    self_ = {"kind": "self"}
    wyrm = {"name": "Dirge Wyrm", "typeLine": "Creature — Wurm", "manaCost": "{6}", "power": "6", "toughness": "5",
            "rules": [{"kind": "triggeredAbility", "source": self_,  # an opponent's creature dies: its controller loses 2
                       "event": {"kind": "permanentDied", "where": {"kind": "cardTypeContains", "value": "Creature"},
                                 "player": {"kind": "opponentsOf", "player": {"kind": "controllerOf", "object": self_}}},
                       "effects": [{"kind": "loseLife", "amount": {"kind": "integer", "value": 2},
                                    "player": {"kind": "controllerOf", "object": {"kind": "triggeringPermanent"}}}]}]}
    net = build_petri_net([BEAR] * 20, [wyrm] * 10 + [BEAR] * 10)
    assert [p for p, _ in net.transitions["trigger:opponent:Dirge Wyrm:0"].outputs] == ["lifeLost:me"]


def test_an_equipment_s_carrier_is_chosen_as_the_equip_resolves() -> None:
    net = build_petri_net([RIG] * 5 + [BEAR] * 10 + [GOAT] * 5, [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"bf:me:Rig": 1, "loose:me:Rig": 1, "bf:me:Bear": 1, "bf:me:Goat": 1, "creatures:me": 2,
                    "perms:me": 3, "mana:me": 4, "mana:me:C": 4})
    assert net.enabled(marking, net.transitions["pass:me:main1"])
    asked = net.settle(net.fire(marking, "equip:me:Rig"))
    moves = {t.id for t in net.enabled_transitions(asked)}
    assert "pass:me:main1" not in moves and "attach:me:Rig:loose>Bear" in moves  # the carrier first
    assert net.enabled(net.settle(net.fire(asked, "attach:me:Rig:loose>Bear")), net.transitions["pass:me:main1"])


def test_a_pump_with_a_keyword_on_my_creature_gives_it_both_toughness_included() -> None:
    target = {"kind": "chosenTarget", "id": "targetPermanent"}
    lift = {"name": "Fae Lift", "typeLine": "Instant", "manaCost": "{1}{G}", "rules": [{  # +2/+1 and flying
        "kind": "spellAbility", "source": {"kind": "self"},
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "targetPermanent", "minimum": 1, "maximum": 1,
             "candidates": {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
        "effects": [{"kind": "modifyPowerToughness", "object": target, "duration": {"kind": "untilEndOfCurrentTurn"},
                     "power": {"kind": "integer", "value": 2}, "toughness": {"kind": "integer", "value": 1}},
                    {"kind": "grantKeyword", "keyword": "flying", "object": target,
                     "duration": {"kind": "untilEndOfCurrentTurn"}}]}]}
    net = build_petri_net([lift] * 10 + [BEAR] * 10, [BEAR] * 20)
    mine = net.transitions["cast:me:Fae Lift+flying@Bear"]
    outputs = {p: w.value({}) for p, w in mine.outputs}
    # several Bears: that one moves to the pumped kind of its flying kind, +2/+1 in its body
    pumped = next(p.split(":", 2)[2] for p in outputs if p.startswith("bf:me:Bear+flying"))
    info = net.kinds[("me", pumped)]
    assert "flying" in info["keywords"] and (info["power"], info["toughness"]) == (4.0, 3.0)
    assert "boostEot:me:Bear+flying" not in outputs
    assert "powerEot:me" not in outputs  # on that creature, not on all of mine
    # the pump on the opponent's creature: the keyword goes with it, not to one of mine
    theirs = [t for t in net.transitions.values() if t.id.startswith("cast:me:Fae Lift@Bear") and "+flying" in t.id]
    assert theirs and not [p for t in theirs for p, _ in t.outputs if p.startswith("bf:me:")]


def test_no_step_ends_while_a_draw_waits() -> None:
    net = build_petri_net([FOREST] * 20)
    marking = initial_marking(net, active="me", step="main1")
    marking.update({"drawReq:me": 1, "lib:me": 19, "lib:me:Forest": 19})
    assert not any(t.kind == "pass" for t in net.enabled_transitions(marking))
    drawn = net.fire(marking, next(t for t in net.enabled_transitions(marking) if t.kind == "draw"))
    assert drawn["hand:me"] == marking.get("hand:me", 0) + 1
    assert any(t.kind == "pass" for t in net.enabled_transitions(drawn))

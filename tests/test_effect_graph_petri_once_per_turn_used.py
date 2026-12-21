"""An ability limited to once per turn that was activated this turn: the Engine flags the
permanent `activationRestriction:turn:<turn>`, and the reader leaves its `once:` place empty, so
the net does not offer it again. From hand-built IR."""

from __future__ import annotations

from typing import Any

from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import build_petri_net, marking_from_decision

SELF = {"kind": "self"}
PUMPER: dict[str, Any] = {
    "name": "Pumper", "typeLine": "Creature — Beast", "manaCost": "{1}", "power": "2", "toughness": "2",
    "rules": [{"kind": "activatedAbility", "source": SELF,
               "activationLimit": {"id": "activationRestriction", "kind": "oncePerTurn"},
               "costs": [{"kind": "payLife", "amount": {"kind": "integer", "value": 1},
                          "player": {"kind": "controllerOf", "object": SELF}}],
               "effects": [{"kind": "modifyPowerToughness", "object": SELF,
                            "duration": {"kind": "untilEndOfCurrentTurn"},
                            "power": {"kind": "integer", "value": 2}, "toughness": {"kind": "integer", "value": 2}}]}]}
BEAR: dict[str, Any] = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}", "power": "2",
                        "toughness": "2", "rules": []}


def _marking(net: Any, flags: dict[str, bool]) -> dict[str, float]:
    pumper = {"instanceId": "c1", "controller": "p1", "owner": "p1", "flags": flags, "definition": PUMPER}
    observation = {"turnNumber": 4, "activePlayerId": "p1", "step": "precombatMain",
                   "players": [{"id": "p1", "life": 20, "hand": [], "graveyard": [], "battlefield": [pumper]},
                               {"id": "p2", "life": 20, "hand": [], "graveyard": [], "battlefield": []}]}
    return marking_from_decision(net, {"playerId": "p1", "observation": observation})


def _activations(net: Any, marking: dict[str, float]) -> list[str]:
    moves = AndOrSearch(net, "me").my_moves
    return [s.transition for steps, _ in moves.moves(moves.settle(marking)) for s in steps
            if s.transition.startswith("act:me:Pumper")]


def test_an_ability_used_this_turn_is_not_offered_again() -> None:
    net = build_petri_net([PUMPER] * 20, [BEAR] * 20)
    used = _marking(net, {"activationRestriction:turn:4": True})
    assert "once:me:Pumper" in net.places and not used.get("once:me:Pumper")
    assert not _activations(net, used)


def test_an_ability_used_on_an_earlier_turn_is_offered() -> None:
    net = build_petri_net([PUMPER] * 20, [BEAR] * 20)
    fresh = _marking(net, {"activationRestriction:turn:3": True})
    assert fresh["once:me:Pumper"] == 1
    assert _activations(net, fresh)

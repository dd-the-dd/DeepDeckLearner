"""The follower on a line that activates the same ability three times, then casts a spell above them:
each step is made, whatever mana the Engine still shows."""

from __future__ import annotations

from typing import Any

import pytest
from deepdeck_agent import Agent, Decision, Game
from test_net_undying_search import GIANT, MOUNTAIN, PUP, SPARK

from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Node
from deepdeck_examples.effect_graph.comparator import view
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent, _flat_plan

YOU = {"kind": "controllerOf", "object": {"kind": "self"}}
SIP: dict[str, Any] = {"name": "Sip", "typeLine": "Instant", "manaCost": "{R}", "rules": [
    {"kind": "spellAbility", "source": {"kind": "self"},
     "effects": [{"kind": "gainLife", "amount": {"kind": "integer", "value": 1}, "player": YOU}]}]}
HOLD, CAST, RESOLVE = "act:me:Spark:0:n1~hold", "cast:me:Sip", "act:me:Spark:0:n1~resolve"
MOVES = [HOLD, HOLD, HOLD, CAST, RESOLVE, RESOLVE, RESOLVE]


def _line() -> tuple[Any, list[Node]]:
    """A line of `MOVES`, each answered by the opponent's pass: my node before each, and the last."""
    net = build_petri_net([SPARK, GIANT, MOUNTAIN, SIP], [PUP])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"bf:me:Giant": 1, "bf:me:Spark": 1, "creatures:me": 2, "perms:me": 2, "hand:me": 1, "hand:me:Sip": 1,
                    "mana:me": 4, "mana:me:R": 4, "bf:opponent:Pup": 1, "creatures:opponent": 1, "perms:opponent": 1})
    nodes = [Node(net.settle(marking), mine=True, pn=0.0, evaluated=True)]
    for move in MOVES:
        assert net.enabled(nodes[-1].marking, net.transitions[move]), move
        after = net.settle(net.fire(nodes[-1].marking, move))
        child = Node(after, mine=True, pn=0.0, evaluated=True, children=[])
        answer = Node(dict(after), mine=False, pn=0.0, evaluated=True, children=[((), child)])
        nodes[-1].children = [((Step(move),), answer)]
        nodes.append(child)
    return net, nodes


def _ability(x: int = 1) -> dict[str, Any]:
    return {"controller": "p1", "abilityKind": "activatedAbility", "card": {"definition": SPARK}, "decisions": {"xValue": x}}


class _Follower:
    def __init__(self) -> None:
        self.net, self.nodes = _line()
        self.andor = AndOrSearch(self.net, "me")
        self.agent = AdversarialPlannerAgent(Agent())
        start = view(self.net, self.nodes[0].marking)
        self.agent._line = {"net": self.net, "andor": self.andor, "root": self.nodes[0], "node": self.nodes[0],
                            "baseline": (start, start)}

    def at(self, marking: dict[str, float], stack: list[dict[str, Any]]) -> int | None:
        """The index of the node followed when the Engine shows `marking` with `stack`."""
        self.agent._observed = lambda *_: view(self.net, marking)  # type: ignore[method-assign]
        ask = Decision("d", "p1", {"id": "d", "kind": "priority", "options": [], "playerId": "p1"},
                       Game({"players": [], "stack": stack}, "p1"))
        assert self.agent._line is not None
        node, _ = self.agent._follow(self.andor, self.agent._line, ask, marking)
        if node is None:
            return None
        self.agent._reach(self.agent._line, node)
        return next(i for i, n in enumerate(self.nodes) if n is node)

    def send(self) -> str:
        """The next move of the line, sent to the Engine."""
        assert self.agent._line is not None
        plan = _flat_plan(self.andor, self.andor.proof_line(self.agent._line["node"])[0])
        step = self.agent._first_action(self.net, plan)
        assert step is not None
        return step.transition


def test_an_ability_activated_three_times_is_activated_three_times() -> None:
    follower, played = _Follower(), []
    stacks = [0, 1, 2, 3, 3, 2, 1, 0]
    for i, waiting in enumerate(stacks):
        # the Engine is where the line says: no later node, which only shows less mana, is followed
        assert follower.at(follower.nodes[i].marking, [_ability()] * waiting) == i
        if i < len(MOVES):
            played.append(follower.send())
    assert played == MOVES


def test_a_node_agrees_only_with_the_same_abilities_on_the_stack() -> None:
    follower = _Follower()
    one = follower.nodes[1].marking
    follower.send()
    assert follower.at(one, []) is None  # it is on no stack: not the position after the activation
    assert follower.at(one, [_ability(x=2)]) is None
    assert follower.at(one, [_ability(), _ability()]) is None
    assert follower.at(one, [_ability()]) == 1


@pytest.mark.parametrize("sent", [True, False])
def test_mana_kept_because_a_move_was_not_made_is_not_favourable(sent: bool) -> None:
    follower = _Follower()
    follower.send()
    assert follower.at(follower.nodes[1].marking, [_ability()]) == 1
    if sent:
        follower.send()
    # the Engine shows two abilities and one mana more than the line
    richer = {**follower.nodes[2].marking, "mana:me": 3.0, "mana:me:R": 3.0}
    assert follower.at(richer, [_ability(), _ability()]) == (2 if sent else None)

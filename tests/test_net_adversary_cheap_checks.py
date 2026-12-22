"""The cheap move checks give what the full move lists gave: `Mover.payable` is the transitions
`moves` makes moves of, `Mover.lone_pass` is False only where `moves` is not one pass (so the
forced-pass chain stops where it stopped), and the root's Engine check bans the same moves."""

from __future__ import annotations

from typing import Any

import pytest
from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph import adversarial
from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Mover
from deepdeck_examples.effect_graph.petri import build_petri_net, initial_marking
from deepdeck_examples.effect_graph.search import Step
from deepdeck_examples.net_adversary import AdversarialPlannerAgent

ME, THEM = "seat-1", "seat-2"


def _spell(name: str, cost: str, amount: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Instant", "manaCost": cost, "rules": [{
        "kind": "spellAbility", "source": {"kind": "self"},
        "declaration": {"kind": "castingDeclaration", "decisions": [
            {"kind": "chooseTargets", "id": "target", "candidates": {"kind": "anyTarget"}, "minimum": 1, "maximum": 1}]},
        "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": amount},
                     "recipient": {"kind": "chosenTarget", "id": "target"}, "source": {"kind": "self"}}]}]}


def _land(name: str, subtype: str) -> dict[str, Any]:
    return {"name": name, "typeLine": f"Basic Land — {subtype}", "manaCost": "", "rules": []}


def _creature(name: str, power: int) -> dict[str, Any]:
    return {"name": name, "typeLine": "Creature — Test", "manaCost": "{1}", "power": str(power),
            "toughness": str(power), "rules": []}


SPARK, RIPPLE = _spell("Spark A", "{1}{R}", 3), _spell("Ripple B", "{U}", 1)
RED, BLUE, BLUE2 = _land("Land R", "Mountain"), _land("Land U", "Island"), _land("Land V", "Island")
BEAST, GUARD = _creature("Beast A", 4), _creature("Guard B", 2)


def _position(their_life: int) -> tuple[Any, dict[str, float]]:
    """Two spells in hand, three blue and red lands (many payments), a creature each."""
    net = build_petri_net([SPARK, RIPPLE, RED, BLUE, BLUE2, BEAST], [GUARD])
    marking = initial_marking(net, active="me", step="main1", life=20)
    marking.update({"bf:me:Land R": 2, "bf:me:Land U": 1, "bf:me:Land V": 1, "lands:me": 4,
                    "hand:me:Spark A": 1, "hand:me:Ripple B": 1, "hand:me": 2,
                    "bf:me:Beast A": 1, "creatures:me": 1,
                    "bf:opponent:Guard B": 1, "creatures:opponent": 1, "perms:opponent": 1,
                    "startLife:opponent": their_life})
    return net, marking


def _transitions(mover: Mover, marking: dict[str, float], *, forced: bool = True) -> list[str]:
    seen: list[str] = []
    for steps, _ in mover.moves(marking, forced=forced):
        if steps[-1].transition not in seen:
            seen.append(steps[-1].transition)
    return seen


def _searched(their_life: int) -> tuple[AndOrSearch, list[dict[str, float]]]:
    net, marking = _position(their_life)
    search = AndOrSearch(net, "me")
    search.prove(marking, max_nodes=400, max_seconds=20)
    return search, [node.marking for node in search._table.values()]


def test_payable_is_the_transitions_moves_makes_moves_of() -> None:
    search, markings = _searched(7)
    assert len(markings) > 20
    for mover in (search.my_moves, search.all_my_moves):
        for marking in markings:
            for forced in (True, False):
                payable = [t.id for t in mover.payable(marking, forced=forced)]
                made = _transitions(mover, marking, forced=forced)
                # a colour split has no move of its own when its base move makes them all
                left = [t for t in payable if t not in made]
                assert [t for t in payable if t in made] == made
                assert all("@gen:" in t and t.split("@gen:")[0] in made for t in left)


def test_lone_pass_is_false_only_where_the_moves_are_not_one_pass() -> None:
    search, markings = _searched(7)
    mover, net = search.my_moves, search.net
    lone = 0
    for marking in markings:
        moves = mover.moves(marking)
        one_pass = len(moves) == 1 and net.transitions[moves[0][0][-1].transition].kind == "pass"
        if not mover.lone_pass(marking):
            assert not one_pass
        else:
            lone += 1
            assert [net.transitions[t].kind for t in _transitions(mover, marking)] == ["pass"]
    assert lone  # the chain of forced passes is followed somewhere


@pytest.mark.skipif(not adversarial.__file__.endswith(".py"), reason="compiled: methods are not patched")
@pytest.mark.parametrize("their_life", [5, 7, 9])
def test_the_search_is_the_same_as_with_every_move_listed(their_life: int) -> None:
    def run(full: bool) -> tuple[str, int, list[Any]]:
        net, marking = _position(their_life)
        search = AndOrSearch(net, "me")
        if full:  # the check before: every move listed with every payment after each pass
            search.my_moves.lone_pass = lambda marking: True  # type: ignore[method-assign]
        result = search.prove(marking, max_nodes=600, max_seconds=60)
        return result.status, result.nodes, [(tuple(steps), side) for steps, side in result.line]

    assert run(full=False) == run(full=True)


# -- the root's Engine check ------------------------------------------------------------------------


class _Stub(Agent):
    async def choose_priority(self, decision: Decision) -> Any:
        return decision.actions[0]


def _decision() -> Decision:
    def card(instance: str, definition: dict[str, Any]) -> dict[str, Any]:
        return {"instanceId": instance, "controller": ME, "owner": ME, "tapped": False, "summoningSick": False,
                "definition": definition}

    lands = [("r1", RED, "R"), ("r2", RED, "R"), ("u1", BLUE, "U"), ("v1", BLUE2, "U")]
    raw = {"turnNumber": 3, "step": "precombatMain", "activePlayer": 0,
           "players": [{"id": ME, "life": 20, "library": [],
                        "hand": [card("s1", SPARK), card("p1", RIPPLE)],
                        "battlefield": [card(i, d) for i, d, _ in lands] + [card("c1", BEAST)],
                        "graveyard": [], "landPlaysRemaining": 0},
                       {"id": THEM, "life": 7, "libraryCount": 40, "handCount": 0, "battlefield": [],
                        "graveyard": []}]}
    options = [{"id": f"mana-{i}", "kind": "activateAbility", "cardInstanceId": i, "label": "Tap",
                "decisions": {"manaAbility": True, "manaProduced": [c]}} for i, _, c in lands]
    # the Engine offers the first spell only: the second is refused
    options += [{"id": "cast-s1", "kind": "castSpell", "cardInstanceId": "s1", "label": "Cast", "decisions": {}},
                {"id": "pass", "kind": "passPriority", "label": "Pass"}]
    return Decision("d", ME, {"id": "d", "kind": "priority", "options": options, "playerId": ME}, Game(raw, ME))


def test_the_root_check_bans_what_matching_every_move_banned() -> None:
    net, marking = _position(7)
    decision_ = _decision()
    agent = AdversarialPlannerAgent(_Stub())
    andor = AndOrSearch(net, "me")
    # before: each move (one per payment) matched on its own
    before: set[str] = set()
    for steps, _ in andor.all_my_moves.moves(marking, forced=False):
        step = agent._action_step(net, steps)
        if step is not None and net.transitions[step.transition].kind in {"cast", "land", "activate"} \
                and not agent._matching(decision_, net, step):
            before.add(step.transition)
    assert before and any(t.startswith("cast:me:Ripple B") for t in before)
    agent._ban_refused(decision_, net, andor, marking)
    assert agent._banned == before and andor.all_my_moves.banned == before
    assert agent._lookups is None  # the lookups live for the check only


def test_matching_with_the_lookups_kept_gives_the_same_actions() -> None:
    net, _ = _position(7)
    decision_ = _decision()
    agent = AdversarialPlannerAgent(_Stub())
    steps = [Step(t.id) for t in net.transitions.values() if t.side == "me" and t.kind in {"cast", "mana"}]
    assert steps
    alone = [[a.id for a in agent._matching(decision_, net, s)] for s in steps]
    agent._lookups = {}
    kept = [[a.id for a in agent._matching(decision_, net, s)] for s in steps]
    assert kept == alone and any(alone) and agent._lookups

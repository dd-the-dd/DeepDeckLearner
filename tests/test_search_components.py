"""The search stack's parts (`effect_graph/components.py`): today's classes satisfy the
Protocols, the registries' defaults build today's wiring, and the relaxed h is the same through
the Python code and the compiled kernel."""

from __future__ import annotations

import inspect
import random
from typing import Any

import pytest

from deepdeck_examples.effect_graph import components, netkernel
from deepdeck_examples.effect_graph.adversarial import AndOrSearch, Expectimax
from deepdeck_examples.effect_graph.components import (
    ARBITERS,
    DEFAULT_MARGIN,
    DEFAULTS,
    EVALUATORS,
    HEURISTICS,
    POLICIES,
    SEARCHES,
    Arbiter,
    Evaluator,
    Heuristic,
    MovePolicy,
    Relaxed,
    RelaxedHeuristic,
    Search,
    VetoMarginArbiter,
)
from deepdeck_examples.effect_graph.petri import PetriNet, build_petri_net, initial_marking
from deepdeck_examples.effect_graph.relaxed import Relaxation
from deepdeck_examples.forge_reference import ForgeReferenceAgent
from deepdeck_examples.net_adversary import AdversarialPlannerAgent

FOREST: dict[str, Any] = {"name": "Forest", "typeLine": "Basic Land — Forest", "rules": []}
BEAR: dict[str, Any] = {"name": "Grizzly Bears", "typeLine": "Creature — Bear", "manaCost": "{1}{G}",
                        "power": "2", "toughness": "2", "rules": []}


def bears() -> tuple[PetriNet, dict[str, float]]:
    """Forests and Bears on both sides (`test_effect_graph_netkernel`), the opponent at 6 life."""
    net = build_petri_net([FOREST] * 20 + [BEAR] * 20, [FOREST] * 20 + [BEAR] * 20)
    marking = initial_marking(net, active="me", step="main1", life=6)
    marking.update({"hand:me": 4, "hand:me:Forest": 2, "hand:me:Grizzly Bears": 2,
                    "hand:opponent": 2, "hand:opponent:Grizzly Bears": 2})
    return net, marking


def walk(net: PetriNet, marking: dict[str, float], steps: int, seed: int) -> list[dict[str, float]]:
    rng = random.Random(seed)
    seen = [marking]
    for _ in range(steps):
        ready = net.enabled_transitions(marking)
        if not ready:
            break
        marking = net.settle(net.fire(marking, rng.choice(ready)))
        seen.append(marking)
    return seen


def test_every_default_is_registered() -> None:
    assert DEFAULTS == {"heuristic": "relaxed", "search": "pn-andor", "evaluator": "race-v1",
                        "policy": "playbook-v2", "arbiter": "veto-margin"}
    for part, registry in (("heuristic", HEURISTICS), ("search", SEARCHES), ("evaluator", EVALUATORS),
                           ("policy", POLICIES), ("arbiter", ARBITERS)):
        assert DEFAULTS[part] in registry


def test_todays_classes_satisfy_the_parts() -> None:
    net, _ = bears()
    relaxation = HEURISTICS["relaxed"](net, "me")
    search = SEARCHES["pn-andor"](net, "me")
    assert isinstance(relaxation, Relaxation) and isinstance(relaxation, Relaxed)
    assert isinstance(search, AndOrSearch) and isinstance(search, Search) and isinstance(search, Heuristic)
    assert isinstance(components.heuristic(net, "me"), Heuristic)
    evaluator = EVALUATORS["race-v1"](search)
    assert isinstance(evaluator, Expectimax) and isinstance(evaluator, Evaluator)
    policy = POLICIES["playbook-v2"]()
    assert isinstance(policy, ForgeReferenceAgent) and isinstance(policy, MovePolicy)
    assert policy._cast_equity  # Playbook v2: casts scored in equity (`CastScorer`)
    assert isinstance(ARBITERS["veto-margin"](), Arbiter)


def test_the_policy_factory_turns_a_decks_agent_into_playbook_v2() -> None:
    agent = ForgeReferenceAgent()
    assert not agent._cast_equity
    assert POLICIES["playbook-v2"](agent) is agent and agent._cast_equity


def test_the_default_search_is_the_agents() -> None:
    net, marking = bears()
    default = SEARCHES["pn-andor"](net, "me")
    assert default.player == "me" and default.opponent == "opponent"
    assert default.me.budgets and default.them.budgets and default.them.player == "opponent"
    named = SEARCHES["pn-andor"](net, "me", heuristic="relaxed")
    root = net.settle(marking)
    for theirs in (False, True):
        assert named.h(root, theirs=theirs).h == default.h(root, theirs=theirs).h


def test_the_adapter_reads_what_the_search_reads() -> None:
    net, marking = bears()
    search = AndOrSearch(net, "me")
    adapter = RelaxedHeuristic(search.me, search.them)
    for m in walk(net, marking, 30, seed=5)[::3]:
        for theirs in (False, True):
            mine, its = adapter.h(m, theirs=theirs), search.h(m, theirs=theirs)
            assert (mine.h, mine.plan) == (its.h, its.plan)
        assert adapter.landmarks_at(m) == search.landmarks_at(m)


def test_the_python_heuristic_ignores_the_kernel_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    net, _ = bears()
    monkeypatch.setattr(netkernel, "ENABLED", True)
    assert HEURISTICS["py-relaxed"](net, "me").kernel is None


@pytest.mark.skipif(not netkernel.available(), reason="the net kernel is not built")
def test_the_kernel_heuristic_gives_the_python_h() -> None:
    net, marking = bears()
    for player in net.players:
        python = HEURISTICS["py-relaxed"](net, player)
        compiled = HEURISTICS["kernel-relaxed"](net, player)
        assert python.kernel is None and compiled.kernel is not None
        for m in walk(net, marking, 80, seed=3)[::8]:
            a, b = python.evaluate(m), compiled.evaluate(m)
            assert (a.h, a.hmax, list(a.plan.items()), a.capped_by) == (b.h, b.hmax, list(b.plan.items()), b.capped_by)


@pytest.mark.parametrize(("best", "policy", "overrides"), [
    (0.70, 0.60, True), (0.65, 0.60, True), (0.64, 0.60, False), (0.60, 0.70, False),
    (1.0, 0.99, True), (1.0, 1.0, False),
])
def test_the_arbiter_vetoes_by_margin(best: float, policy: float, overrides: bool) -> None:
    assert VetoMarginArbiter().overrides(best, policy) is overrides


def test_a_hidden_hand_proof_is_followed_within_the_margin() -> None:
    arbiter = VetoMarginArbiter(0.1)
    assert arbiter.follows_hidden_proof(None, 0.9) and arbiter.follows_hidden_proof(0.5, None)
    assert arbiter.follows_hidden_proof(0.8, 0.9) and not arbiter.follows_hidden_proof(0.7, 0.9)


def test_the_arbiters_margin_is_the_agents() -> None:
    margin = inspect.signature(AdversarialPlannerAgent.__init__).parameters["margin"].default
    assert margin == DEFAULT_MARGIN == VetoMarginArbiter().margin

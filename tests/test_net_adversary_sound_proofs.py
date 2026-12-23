"""A proof that answers only some of the opponent's blocks is played only once it is verified.

The attackers face more untapped blockers than there are attackers. The search here takes no
natural block set (a pruning that misses them), so it "proves" the attack; one blocker on each
attacker is the answer that beats it. Such a proof is unsound over the blocks (`AndOrSearch.sound`)
and, while it is not verified against every reply the net allows, the agent must not follow it.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from deepdeck_agent import Decision, Game
from test_net_adversary import BEAR, FINISH, ME, THEM, WURM, Stub, attack, card

from deepdeck_examples.effect_graph.adversarial import VERIFY_PASSES, AdversarialResult, AndOrSearch
from deepdeck_examples.net_adversary import AdversarialPlannerAgent


def _attackers(wurms: int, bears: int, life: int) -> Decision:
    """My `wurms` (5/5) may attack; the opponent has `life` and `bears` untapped 2/2 blockers."""
    mine = [card(f"w{i}", WURM, ME) for i in range(wurms)]
    raw = {"turnNumber": 3, "step": "declareAttackers", "activePlayer": 0, "combat": {"attackers": []},
           "players": [{"id": ME, "life": 20, "library": [], "hand": [], "battlefield": mine,
                        "graveyard": [], "landPlaysRemaining": 0},
                       {"id": THEM, "life": life, "libraryCount": 40, "handCount": 0,
                        "battlefield": [card(f"b{i}", BEAR, THEM) for i in range(bears)], "graveyard": []}]}
    options = [*(attack(f"w{i}", "Wurm") for i in range(wurms)), FINISH]
    return Decision("d", ME, {"id": "d", "kind": "attackers", "options": options, "playerId": ME}, Game(raw, ME))


def _agent(passes: list[int]) -> tuple[AdversarialPlannerAgent, Stub, list[AndOrSearch]]:
    """The agent, its fallback, and the searches it built: each search takes only the pass as
    the opponent's block answer, and its n-th `prove` gets `passes[n]` verification passes (the
    last one after that): a verification the budget cut short, then one with room."""
    stub = Stub()
    agent = AdversarialPlannerAgent(stub, first_pns_ms=10000, pns_ms=10000, expectimax_ms=500)
    agent.use_deck([{**WURM, "quantity": 4}])
    searches: list[AndOrSearch] = []
    searcher = agent._searcher

    def rigged(decision: Decision) -> Any:
        net, andor = searcher(decision)
        if andor not in searches:
            searches.append(andor)
            andor.max_block_sets = 1  # past it: the natural block sets ...
            andor._natural_block_sets = lambda *_: []  # type: ignore[method-assign]  # ... which miss here
            prove = andor.prove
            calls: list[int] = []

            def counted(*args: Any, **kwargs: Any) -> AdversarialResult:
                andor.verify_passes = passes[min(len(calls), len(passes) - 1)]
                calls.append(1)
                return prove(*args, **kwargs)

            andor.prove = counted  # type: ignore[method-assign]
        return net, andor

    agent._searcher = rigged  # type: ignore[method-assign]
    return agent, stub, searches


def test_an_unsound_proof_never_verified_is_not_played() -> None:
    # one blocker on each of my two attackers keeps them alive; the search saw no block and no
    # verification pass ran: the "proof" is refused, the decision falls back as on a budget
    agent, _, _ = _agent([0])
    response = asyncio.run(agent.make_decision(_attackers(wurms=2, bears=3, life=5)))
    assert agent.counters["pns.proven"] == 1 and agent.counters["proof.unsoundRefused"] == 1
    assert agent.counters["fallback.budget"] == 1 and response.action_id == "finish"  # the fallback's choice
    explanation = agent.last_decision_explanation or {}
    plan = explanation["netPlan"]
    assert plan.get("proof") != "proven" and plan["fallback"] == "budget"  # type: ignore[union-attr]
    assert explanation["proofVerified"] is None  # no proof used
    assert agent._line is None


def test_an_unsound_proof_is_verified_on_while_the_budget_lasts() -> None:
    # three attackers, two blockers: one attacker always gets through. The first search's
    # verification is cut short (no pass), so its proof is unsound and unchecked; the agent goes
    # on from the same tree with the budget left, and plays the proof once it answers every block
    agent, stub, searches = _agent([0, VERIFY_PASSES])
    response = asyncio.run(agent.make_decision(_attackers(wurms=3, bears=2, life=5)))
    assert agent.counters["verify.goneOn"] >= 1 and agent.counters["proof.unsoundRefused"] == 0
    assert stub.calls == 0 and response.action_id.startswith("attack:")
    andor = searches[0]
    line = agent._line
    assert line is not None and andor.sound(line["root"]) and line["result"].verified is True
    explanation = agent.last_decision_explanation or {}
    assert explanation["netPlan"]["proof"] == "proven"  # type: ignore[index]
    assert explanation["proofVerified"] is True



@pytest.mark.parametrize(("wurms", "bears", "played"), [(3, 2, True), (2, 3, False)])
def test_with_the_gate_a_refused_proof_still_offers_its_move(wurms: int, bears: int, played: bool) -> None:
    # refused for want of a check: with the gate on, its first move is played as the one closest to a
    # proof, never as a proof, and only if the strongest blocks do not beat it
    agent, _, _ = _agent([0])
    agent.proof_gate, agent.carry_tree, agent.play_most_proving = 3, True, True
    response = asyncio.run(agent.make_decision(_attackers(wurms=wurms, bears=bears, life=5)))
    assert agent.counters["pns.verified"] == 0 and agent._line is None
    explanation = agent.last_decision_explanation or {}
    assert explanation["proofVerified"] is None
    if played:
        assert agent.counters["proof.unsoundRefused"] == 1 and response.action_id.startswith("attack:")
        assert explanation["netPlan"]["proof"] == "mostProving"  # type: ignore[index]
    else:
        assert not agent.counters["pns.proven"] or agent.counters["gate.rejected"] >= 1

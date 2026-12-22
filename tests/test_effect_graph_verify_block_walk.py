"""The verification of a proof over more block declarations than it enumerates at once.

The search here takes no natural block set (a pruning that misses them), so it "proves" an attack
against the pass alone. Past `verify_block_sets` declarations the verification no longer gives
up: it tries each attacker's gang block first, then walks the declarations in chunks across
passes, each settled through combat damage, and adds the first one the opponent survives.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from deepdeck_agent import Decision, Game
from test_net_adversary import BEAR, FINISH, ME, THEM, Stub, attack, card, creature

from deepdeck_examples.effect_graph.adversarial import VERIFY_PASSES, AdversarialResult, AndOrSearch
from deepdeck_examples.net_adversary import AdversarialPlannerAgent


def _keyword(name: str) -> dict[str, Any]:
    return {"kind": "keywordAbility", "ability": {"kind": name}, "source": {"kind": "self"}}


TRAMPLER: dict[str, Any] = {**creature("Trampler", 5, 5), "rules": [_keyword("trample")]}
SQUIRE, PAGE = creature("Squire", 1, 1), creature("Page", 1, 1)
WURM, OX = creature("Wurm", 5, 5), creature("Ox", 5, 5)
GUARDS = [{**creature(f"Guard{i}", 2, 2), "rules": [_keyword("firstStrike")]} for i in range(6)]
"""Six 2/2 first strikers, each a kind of its own."""


def _attack(attackers: list[tuple[str, dict[str, Any]]], bears: int, life: int,
            blockers: list[dict[str, Any]] | None = None) -> Decision:
    """My `attackers` may attack; the opponent has `life` and `bears` untapped 2/2 blockers (or
    one of each of `blockers`)."""
    mine = [card(instance, definition, ME) for instance, definition in attackers]
    theirs = [card(f"b{i}", BEAR, THEM) for i in range(bears)] if blockers is None else \
        [card(f"b{i}", definition, THEM) for i, definition in enumerate(blockers)]
    raw = {"turnNumber": 3, "step": "declareAttackers", "activePlayer": 0, "combat": {"attackers": []},
           "players": [{"id": ME, "life": 20, "library": [], "hand": [], "battlefield": mine,
                        "graveyard": [], "landPlaysRemaining": 0},
                       {"id": THEM, "life": life, "libraryCount": 40, "handCount": 0,
                        "battlefield": theirs, "graveyard": []}]}
    options = [*(attack(instance, str(definition["name"])) for instance, definition in attackers), FINISH]
    return Decision("d", ME, {"id": "d", "kind": "attackers", "options": options, "playerId": ME}, Game(raw, ME))


def _rig(andor: AndOrSearch, cap: int, *, cheap: bool = True) -> None:
    """The search takes only the pass as the opponent's block answer, the verification
    enumerates `cap` declarations at once; without `cheap`, it tries no gang or stopping block.
    The walk itself is under test: the switches that answer before it are off whatever the
    environment says (`test_effect_graph_combat_bound.py` has them on)."""
    andor.block_order, andor.reply_order, andor.proof_gate = "declared", "walk", 0
    andor.max_block_sets = 1  # past it: the natural block sets ...
    andor._natural_block_sets = lambda *_: []  # type: ignore[method-assign]  # ... which miss here
    andor.verify_block_sets = cap
    if not cheap:
        andor._gang_blocks = lambda *_: []  # type: ignore[method-assign]
        andor._stopping_blocks = lambda *_: None  # type: ignore[method-assign]


def _search(decision: Decision, deck: list[dict[str, Any]]) -> tuple[AndOrSearch, dict[str, float]]:
    agent = AdversarialPlannerAgent(Stub(), first_pns_ms=10000, pns_ms=10000, expectimax_ms=500)
    agent.use_deck([{**d, "quantity": 4} for d in deck])
    net, andor = agent._searcher(decision)
    return andor, agent._marking(net, decision)


TRAMPLE_ATTACK = [("t", TRAMPLER), ("s", SQUIRE), ("p", PAGE)]
"""A 5/5 trampler and two 1/1s against six 2/2 first strikers (`GUARDS`) and 3 life: the trampler
alone is lethal unless the blockers gang up on it (three or more kill it in the first-strike step);
one blocker on it, the greedy block, still lets its damage through. The six blockers make 4^6
declarations, past the verification's cap."""


def _gang(steps: tuple[Any, ...]) -> bool:
    return len(steps) == 6 and all(s.transition.startswith("block:") and ":Trampler:" in s.transition for s in steps)


def test_past_the_cap_the_gang_block_is_added_and_breaks_the_proof() -> None:
    andor, marking = _search(_attack(TRAMPLE_ATTACK, bears=0, life=3, blockers=GUARDS), [TRAMPLER, SQUIRE, PAGE])
    _rig(andor, cap=64)
    andor.verify_passes = 0
    first = andor.prove(marking, max_nodes=4000, max_seconds=60)
    assert first.status == "proven" and not andor.sound(first.root)  # type: ignore[arg-type]
    andor.verify_passes = VERIFY_PASSES
    again = andor.prove(marking, max_nodes=300, max_seconds=60, resume=True)
    assert again.verify["added"] >= 1 and again.status != "proven"
    assert any(_gang(steps) for node in andor._table.values() if not node.mine and node.blocks_ok
               for steps, _ in node.children or [])


def test_the_agent_does_not_play_the_proof_and_reports_progress() -> None:
    stub = Stub()
    agent = AdversarialPlannerAgent(stub, first_pns_ms=10000, pns_ms=10000, expectimax_ms=500)
    agent.use_deck([{**d, "quantity": 4} for d in (TRAMPLER, SQUIRE, PAGE)])
    agent.max_nodes = 300
    searcher = agent._searcher
    searches: list[AndOrSearch] = []

    def rigged(decision: Decision) -> Any:
        net, andor = searcher(decision)
        if andor not in searches:
            searches.append(andor)
            _rig(andor, cap=64)
            prove = andor.prove
            calls: list[int] = []

            def counted(*args: Any, **kwargs: Any) -> AdversarialResult:
                andor.verify_passes = 0 if not calls else VERIFY_PASSES  # the first check cut short
                calls.append(1)
                return prove(*args, **kwargs)

            andor.prove = counted  # type: ignore[method-assign]
        return net, andor

    agent._searcher = rigged  # type: ignore[method-assign]
    asyncio.run(agent.make_decision(_attack(TRAMPLE_ATTACK, bears=0, life=3, blockers=GUARDS)))
    assert agent.counters["pns.proven"] == 1 and agent.counters["verify.goneOn"] >= 1
    assert agent.counters["verify.added"] >= 1  # the gang block: progress, the search went on
    assert agent._line is None  # the proof that missed it is not played


def test_the_walk_finds_the_declaration_they_survive_chunk_by_chunk() -> None:
    # two 5/5s, two 2/2s, 5 life: they live only with a blocker on each attacker. No cheap block
    # is tried: the walk settles one declaration per pass until it meets that one
    andor, marking = _search(_attack([("w", WURM), ("o", OX)], bears=2, life=5), [WURM, OX])
    _rig(andor, cap=1, cheap=False)
    result = andor.prove(marking, max_nodes=4000, max_seconds=60)
    assert result.status != "proven" and result.verify["added"] >= 1 and result.verify["walked"] >= 2
    assert result.verify["passes"] >= 2


def test_a_walk_where_they_survive_nothing_makes_the_proof_sound() -> None:
    # three 5/5s against two 2/2s and 5 life: one attacker always gets through. Every
    # declaration is walked, one chunk per pass; none keeps them alive, so the proof is sound
    attackers = [("w", WURM), ("o", OX), ("x", {**creature("Elk", 5, 5)})]
    andor, marking = _search(_attack(attackers, bears=2, life=5), [WURM, OX, creature("Elk", 5, 5)])
    _rig(andor, cap=2, cheap=False)
    result = andor.prove(marking, max_nodes=4000, max_seconds=60)
    assert result.status == "proven" and result.verified is True
    assert andor.sound(result.root)  # type: ignore[arg-type]
    assert result.verify["walked"] > 2 and result.verify["passes"] > 2


def test_the_walk_stops_at_its_time_budget_and_the_proof_stays_unverified() -> None:
    # four 5/5s against three 2/2 first strikers and 5 life: one attacker always gets through, so
    # the walk would make the proof sound, but each declaration is slow to settle here (125 of
    # them). The walk gets half a second of the search's minute: it stops there, the proof is
    # reported unverified (not walked on until the budget is gone); with more time it goes on
    attackers = [("w", WURM), ("o", OX), ("x", creature("Elk", 5, 5)), ("y", creature("Yak", 5, 5))]
    andor, marking = _search(_attack(attackers, bears=0, life=5, blockers=GUARDS[:3]),
                             [WURM, OX, creature("Elk", 5, 5), creature("Yak", 5, 5)])
    _rig(andor, cap=8, cheap=False)
    survives = andor._survives_combat

    def slow(marking: Any) -> bool:
        time.sleep(0.02)
        return survives(marking)

    andor._survives_combat = slow  # type: ignore[method-assign]
    andor.verify_walk_share = 0.5 / 60
    result = andor.prove(marking, max_nodes=4000, max_seconds=60)
    assert result.status == "proven" and result.verified is False
    assert result.verify["walkCapped"] == 1 and 0 < result.verify["walked"] < 125
    assert result.verify["seconds"] < 2.0
    andor.verify_walk_share = 1.0
    again = andor.prove(marking, max_nodes=4000, max_seconds=60, resume=True)
    assert again.status == "proven" and again.verified is True and again.verify["walkCapped"] == 0

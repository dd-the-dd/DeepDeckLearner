"""The agent's attack plan (`combat_plan`): the whole attack decided once per combat."""

from __future__ import annotations

import time

import pytest
from test_forge_reference import card, decision, game

from deepdeck_examples import ForgeReferenceAgent, ForgeReferenceProfile
from deepdeck_examples.combat_game import Body, plan_attack, plan_blocks


def attack_options(*attackers: str) -> list[dict]:
    return [*({"id": f"attack-{a}", "kind": "declareAttacker", "attackerId": a,
               "targets": {"defender": {"kind": "player", "playerId": "p2"}}} for a in attackers),
            {"id": "finish", "kind": "finishAttackers"}]


async def declare_all(agent: ForgeReferenceAgent, mine: list[dict], theirs: list[dict], *,
                      life: int = 20, opponent_life: int = 20) -> list[str]:
    """Answer attacker decisions as the Engine asks them: one at a time, the declared one gone."""
    left = [c["instanceId"] for c in mine]
    declared: list[str] = []
    while True:
        board = game(battlefield=mine, opponent_battlefield=theirs, life=life, opponent_life=opponent_life)
        chosen = (await agent.make_decision(decision("attackers", attack_options(*left), board))).action_id
        if chosen == "finish":
            return declared
        attacker = chosen.removeprefix("attack-")
        declared.append(attacker)
        left.remove(attacker)


def bear(i: str, controller: str = "p1", power: int = 2, toughness: int = 2, tapped: bool = False) -> dict:
    return card(i, f"Bear {i}", "Creature", controller=controller, power=power, toughness=toughness, tapped=tapped)


@pytest.mark.asyncio
async def test_attacks_together_for_lethal_when_one_blocker_cannot_stop_both() -> None:
    mine = [bear("a", power=3, toughness=3), bear("b", power=3, toughness=3)]
    theirs = [bear("w", controller="p2", power=4, toughness=4)]
    # Alone, each 3/3 dies to the 4/4; together one gets through for the last 3 life.
    assert sorted(await declare_all(ForgeReferenceAgent(), mine, theirs, opponent_life=3)) == ["a", "b"]


@pytest.mark.asyncio
async def test_keeps_a_blocker_home_when_attacking_with_everything_loses_to_the_counterattack() -> None:
    mine = [bear("a", power=2, toughness=2), bear("b", power=2, toughness=2)]
    theirs = [bear("x", controller="p2", power=3, toughness=1, tapped=True),
              bear("y", controller="p2", power=3, toughness=1, tapped=True)]
    declared = await declare_all(ForgeReferenceAgent(), mine, theirs, life=6, opponent_life=20)
    # Both attacking: 4 through, then 6 back on our 6 life. One home blocks one raider: 3 back.
    assert len(declared) == 1


def test_a_cautious_plan_refuses_an_even_trade_a_beatdown_plan_takes_it() -> None:
    able = [Body("Attacker", 3, 2)]
    blockers = [Body("Blocker", 2, 3)]
    assert plan_attack(able, [], blockers, blockers, 20, 20, trades=False).combat.attackers == ()
    assert plan_attack(able, [], blockers, blockers, 20, 20, trades=True).combat.attackers == tuple(able)


@pytest.mark.asyncio
async def test_the_explanation_names_the_plan() -> None:
    agent = ForgeReferenceAgent()
    board = game(battlefield=[bear("a", power=3, toughness=3)], opponent_battlefield=[])
    await agent.make_decision(decision("attackers", attack_options("a"), board))
    reasons = [c["reason"] for c in agent.last_decision_explanation["selected"]["contributions"]
               if c["node"] == "combat_plan"]
    assert reasons and reasons[0].startswith("Plan: Bear a attack")


def block_options(pairs: list[tuple[str, str]]) -> list[dict]:
    return [*({"id": f"block-{b}-{a}", "kind": "declareBlocker", "attackerId": a, "blockerId": b} for a, b in pairs),
            {"id": "finish", "kind": "finishBlockers"}]


async def block_all(agent: ForgeReferenceAgent, mine: list[dict], theirs: list[dict], *, life: int = 20) -> list[str]:
    """Answer block decisions one at a time; a blocker that blocked is gone from the options."""
    free = [c["instanceId"] for c in mine]
    attackers = [c["instanceId"] for c in theirs]
    declared: list[str] = []
    while True:
        board = game(battlefield=mine, opponent_battlefield=theirs, life=life)
        options = block_options([(a, b) for a in attackers for b in free])
        chosen = (await agent.make_decision(decision("blockers", options, board))).action_id
        if chosen == "finish":
            return declared
        declared.append(chosen)
        free.remove(chosen.split("-")[1])


@pytest.mark.asyncio
async def test_blocks_the_attacker_each_blocker_beats_not_the_first_one_offered() -> None:
    mine = [bear("wall", power=1, toughness=5), bear("killer", power=4, toughness=4)]
    theirs = [bear("big", controller="p2", power=4, toughness=3), bear("small", controller="p2", power=2, toughness=2)]
    # The 1/5 absorbs the 4/3; the 4/4 kills the 2/2 and survives: no damage, a free kill.
    assert sorted(await block_all(ForgeReferenceAgent(), mine, theirs)) == ["block-killer-small", "block-wall-big"]


@pytest.mark.asyncio
async def test_chumps_only_the_attacker_that_would_be_lethal() -> None:
    mine = [bear("chump", power=1, toughness=1)]
    theirs = [bear("big", controller="p2", power=5, toughness=5)]
    assert await block_all(ForgeReferenceAgent(), mine, theirs, life=5) == ["block-chump-big"]
    assert await block_all(ForgeReferenceAgent(), mine, theirs, life=20) == []


def test_a_chump_block_that_buys_a_turn_in_a_lost_race_is_made() -> None:
    trampler = Body("Trampler", 4, 3, frozenset({"trample"}))
    flier = Body("Flier", 3, 3, frozenset({"flying"}))
    walls = [Body("Wall", 0, 3), Body("Wall", 0, 3)]
    # Unblocked, 4 damage leaves 3 life: the flier and the trampler kill next turn. The 0/3 dies to
    # the trampler but takes 3 off: 6 life, they need one more turn.
    combat, race = plan_blocks([trampler], walls, walls, [trampler, flier], 7, 9)
    assert len(combat.blocks) == 1 and combat.through == 1
    assert race.winner == "them" and race.turns == 2


@pytest.mark.asyncio
async def test_a_cautious_agent_ahead_in_the_race_takes_the_even_trade() -> None:
    mine = [bear("a", power=3, toughness=2), card("f", "Flier", "Creature", power=4, toughness=4,
                                                    rules=[{"kind": "keywordAbility", "ability": {"kind": "flying"}}])]
    theirs = [bear("w", controller="p2", power=2, toughness=3)]
    cautious = ForgeReferenceAgent(ForgeReferenceProfile.CAUTIOUS)
    assert sorted(await declare_all(cautious, mine, theirs, opponent_life=6)) == ["a", "f"]


def swarm() -> list[dict]:
    """A lands deck's token army: 25 1/1s and 25 2/2s."""
    return [bear(f"t{i}", power=1 + i % 2, toughness=1 + i % 2) for i in range(50)]


@pytest.mark.asyncio
async def test_fifty_tokens_attack_past_a_single_1_3_blocker() -> None:
    # One 1/3 stops one token; the other 49 deal 74 damage. Each token alone would just die to it.
    theirs = [bear("wall", controller="p2", power=1, toughness=3)]
    declared = await declare_all(ForgeReferenceAgent(), swarm(), theirs, opponent_life=20)
    assert len(declared) >= 49


def test_fifty_attackers_plan_quickly() -> None:
    bodies = [Body(f"t{i}", 1 + i % 2, 1 + i % 2) for i in range(50)]
    started = time.perf_counter()
    choice = plan_attack(bodies, [], [Body("wall", 1, 3)], [Body("wall", 1, 3)], 20, 20)
    assert choice.lethal and len(choice.combat.attackers) >= 49
    assert time.perf_counter() - started < 1.0

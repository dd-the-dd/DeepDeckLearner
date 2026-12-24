"""Which attacker each block of a plan goes to: two attackers of one name are two attackers."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph.search import SearchResult
from deepdeck_examples.net_planner import NetPlannerAgent

ATTACKERS = ["z1", "z2"]
BLOCKERS = {"small": "Pinnacle Emissary", "big": "Kappa Cannoneer"}


def asked(free: set[str]) -> Decision:
    options = [{"id": f"{b}>{a}", "kind": "declareBlocker", "label": f"Block Zombie Token with {BLOCKERS[b]}",
                "cardInstanceId": b, "blockerId": b, "attackerId": a} for b in sorted(free) for a in ATTACKERS]
    options.append({"id": "finish", "kind": "finishBlockers", "label": "Finish"})

    def card(at: str, name: str, owner: str) -> dict[str, Any]:
        return {"instanceId": at, "owner": owner, "controller": owner, "definition": {"name": name, "typeLine": "Creature"}}

    raw = {"turnNumber": 13, "activePlayer": 1, "step": "declareBlockers", "players": [
        {"id": "me", "battlefield": [card(b, n, "me") for b, n in BLOCKERS.items()]},
        {"id": "you", "battlefield": [card(a, "Zombie Token", "you") for a in ATTACKERS]}]}
    return Decision("d", "me", {"id": "d", "kind": "blockers", "options": options, "playerId": "me"}, Game(raw, "me"))


class Quiet(Agent):
    async def make_decision(self, decision: Decision) -> Any:
        raise AssertionError("not asked")


def declared(todo: list[tuple[Any, ...]], monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    agent = NetPlannerAgent(Quiet())
    monkeypatch.setattr(agent, "_explain", lambda *a, **k: None)
    agent._combat = {"key": "blockers:13", "todo": todo, "listed": set(BLOCKERS.values()), "net": None,
                     "result": SearchResult("found", [])}
    free, blocks = set(BLOCKERS), {}
    for _ in range(3):
        answer = asyncio.run(agent._combat_step(asked(free))).action_id
        if answer == "finish":
            break
        blocker, attacker = str(answer).split(">")
        free.discard(blocker)
        blocks[blocker] = attacker
    return blocks


def test_two_blocks_of_the_same_name_take_two_attackers(monkeypatch: pytest.MonkeyPatch) -> None:
    blocks = declared([(None, "Pinnacle Emissary", 0), (None, "Kappa Cannoneer", 1)], monkeypatch)
    assert len(blocks) == 2 and set(blocks.values()) == set(ATTACKERS)


def test_a_double_block_stays_on_one_attacker(monkeypatch: pytest.MonkeyPatch) -> None:
    blocks = declared([(None, "Pinnacle Emissary", 0), (None, "Kappa Cannoneer", 0)], monkeypatch)
    assert len(blocks) == 2 and len(set(blocks.values())) == 1


def test_the_strongest_of_the_attackers_the_net_cannot_name_is_blocked() -> None:
    def card(at: str, name: str, owner: str, power: str, plus: int = 0) -> dict[str, Any]:
        return {"instanceId": at, "owner": owner, "controller": owner, "counters": {"+1/+1": plus} if plus else {},
                "definition": {"name": name, "typeLine": "Creature", "power": power, "toughness": "1"}}

    options = [{"id": f"y>{a}", "kind": "declareBlocker", "label": "Block", "cardInstanceId": "y", "blockerId": "y",
                "attackerId": a} for a in ("raptor", "cat")]
    raw = {"turnNumber": 15, "activePlayer": 1, "step": "declareBlockers", "players": [
        {"id": "me", "battlefield": [card("y", "Yorion", "me", "4")]},
        {"id": "you", "battlefield": [card("raptor", "Raptor", "you", "2"), card("cat", "Cat Token", "you", "2", 1)]}]}
    decision = Decision("d", "me", {"id": "d", "kind": "blockers", "options": options, "playerId": "me"}, Game(raw, "me"))
    chosen = NetPlannerAgent._declare(decision, None, "Yorion", {"Yorion"})
    assert chosen is not None and chosen.id == "y>cat"

"""A loop is counted from what its cycles bring, and its casts resolve before the next one.

Synthetic positions: a permanent that comes back to the hand each time it is cast for free.
"""

from __future__ import annotations

from typing import Any

import pytest
from deepdeck_agent import Decision, Game

from deepdeck_examples import ForgeReferenceAgent
from deepdeck_examples.loop_shortcut import LoopMeter, loop_shortcut_response
from deepdeck_examples.net_tree import TurnTreeAgent
from deepdeck_examples.repeat_guard import RepeatGuard

BODY = "Cast Returning Creature"
OFFER = "loop-shortcut:propose:4:p1:1"


def _game(life: int, library: int, opponent: int, stack: list[dict[str, Any]] | None = None) -> Game:
    def player(name: str, life: int, library: int) -> dict[str, Any]:
        zones = ("hand", "battlefield", "graveyard", "exile", "sideboard", "commandZone", "manaPool")
        return {"id": name, "life": life, "library": [{}] * library, **{z: [] for z in zones}}

    me = player("p1", life, library)
    me["hand"] = [
        {"instanceId": f"p1:returning:{n}", "cardId": "returning", "name": "Returning Creature",
         "typeLine": "Creature", "manaCost": "{2}{B}", "power": 5, "toughness": 5,
         "controller": "p1", "owner": "p1"}
        for n in range(2)
    ]
    return Game(
        {
            "sessionId": "game:loop", "turnNumber": 4, "activePlayer": 0, "step": "precombatMain",
            "players": [me, player("p2", opponent, 40)],
            "stack": stack or [], "events": [],
        },
        "p1",
    )


def _priority(game: Game, *, offered: bool = False, period: int = 1, copies: int = 1) -> Decision:
    options: list[dict[str, Any]] = [
        {"id": "pass", "kind": "passPriority", "playerId": "p1", "label": "Pass priority"}
    ] + [
        {"id": f"cast-{n}", "kind": "castSpell", "playerId": "p1",
         "cardInstanceId": f"p1:returning:{n}", "label": BODY}
        for n in range(copies)
    ]
    if offered:
        options.append(
            {"id": OFFER, "kind": "proposeLoopShortcut", "playerId": "p1", "label": "Shortcut the loop",
             "decisions": {"loopBody": [BODY] * period, "loopPeriod": period, "loopKind": "emptyStack",
                           "loopMakesProgress": True, "maximumIterations": 1000}})
    return Decision("priority-1", "p1", {"id": "priority-1", "kind": "priority", "playerId": "p1",
                                         "options": options}, game)


def _number(game: Game) -> Decision:
    choice = {"kind": "numberSelection", "decisionId": "loopShortcutIterations", "minimum": 1, "maximum": 1000}
    return Decision("n-1", "p1", {
        "id": "n-1", "kind": "resolutionChoice", "playerId": "p1", "choice": choice,
        "options": [{"id": "choose-number", "kind": "chooseResolution", "playerId": "p1", "label": "Number"}],
    }, game)


def _asked(positions: list[tuple[int, int, int]], period: int = 1) -> tuple[bool, int | None]:
    """Whether the loop is proposed after these (life, library, opponent's life), and the count."""
    meter = LoopMeter()
    for position in positions[:-1]:
        meter.observe(_priority(_game(*position)))
    last = _priority(_game(*positions[-1]), offered=True, period=period)
    meter.observe(last)
    if loop_shortcut_response(last, meter) is None:
        return False, None
    answer = loop_shortcut_response(_number(_game(*positions[-1])), meter)
    assert answer is not None
    return True, answer.number_value


def test_the_count_is_the_one_that_wins() -> None:
    # One card drawn and one life drained per cycle: 17 more cycles win, well before the library ends.
    assert _asked([(20, 50, 19), (21, 49, 18), (22, 48, 17)]) == (True, 17)


def test_a_cycle_of_several_iterations_is_measured_whole() -> None:
    # Each cycle is two casts, one that drains 2 and one that draws.
    positions = [(20, 50, 20), (20, 50, 18), (20, 49, 18), (20, 49, 16), (20, 48, 16)]
    assert _asked(positions, period=2) == (True, 8)


def test_a_loop_that_cannot_win_stops_before_it_loses() -> None:
    # The library ends before the opponent's life: draw what is safe, and keep one card.
    assert _asked([(20, 12, 60), (20, 11, 59), (20, 10, 58)]) == (True, 9)
    # A loop paid with life leaves me alive.
    assert _asked([(9, 40, 20), (7, 40, 20), (5, 40, 20)]) == (True, 2)
    # One more cycle would empty the library: neither proposed nor played by hand.
    assert _asked([(20, 3, 60), (20, 2, 59), (20, 1, 58)]) == (False, None)


def test_a_loop_whose_gain_is_not_life_or_cards_keeps_the_largest_count() -> None:
    assert _asked([(20, 40, 20), (20, 40, 20), (20, 40, 20)]) == (True, 1000)


@pytest.mark.asyncio
async def test_the_agent_passes_rather_than_empty_its_library() -> None:
    agent = ForgeReferenceAgent()
    for library in (3, 2):
        await agent.make_decision(_priority(_game(20, library, 60)))
    last = await agent.make_decision(_priority(_game(20, 1, 58), offered=True))
    assert last.action_id == "pass"


def _waiting(name: str, controller: str = "p1") -> dict[str, Any]:
    return {"id": name, "controller": controller, "abilityKind": "triggeredAbility",
            "card": {"instanceId": f"{controller}:other:1"}}


def test_a_card_cast_again_waits_for_what_its_last_cast_put_on_the_stack() -> None:
    guard = RepeatGuard()

    def allowed(stack: list[dict[str, Any]], library: int = 40) -> tuple[Decision, list[str]]:
        choice = _priority(_game(20, library, 20, stack), copies=2)
        return choice, [action.id for action in guard.allowed(choice, choice.actions, one_at_a_time=True)]

    below = [_waiting("stack:1")]
    choice, ids = allowed(below)
    assert ids == ["pass", "cast-0", "cast-1"]
    guard.record(choice, choice.actions[1])
    # Back in hand, its trigger still waits: no copy of the card is cast above it.
    assert allowed([*below, _waiting("stack:2")])[1] == ["pass"]
    # The opponent answered: the choice stays the scorer's.
    assert len(allowed([*below, _waiting("stack:2"), _waiting("stack:3", "p2")])[1]) == 3
    # It resolved and drew a card: the loop goes on, above what was there before it.
    assert len(allowed(below, 39)[1]) == 3


@pytest.mark.asyncio
async def test_the_net_agent_takes_the_loop_that_wins_and_only_that_one() -> None:
    agent = TurnTreeAgent(ForgeReferenceAgent(), seconds=1)
    for position in ((20, 50, 19), (21, 49, 18)):
        agent._meter.observe(_priority(_game(*position)))
    last = _priority(_game(22, 48, 17), offered=True)
    agent._meter.observe(last)
    assert (await agent._priority(last)).action_id == OFFER
    assert (await agent._answer(_number(_game(22, 48, 17)))).number_value == 17
    # The library would run out first: no certain win, so the net weighs the move as any other.
    assert agent._meter.lethal(_priority(_game(22, 5, 17))) is None


def test_a_pile_is_not_measured_before_it_resolves() -> None:
    meter = LoopMeter()
    for position in ((20, 50, 19), (21, 49, 18), (22, 48, 17)):
        meter.observe(_priority(_game(*position), offered=position[2] == 17))
    pile = _priority(_game(22, 48, 17, [_waiting("stack:1")]), offered=True)
    pile.raw["options"][-1]["decisions"]["loopKind"] = "piling"
    meter.observe(pile)
    assert meter.count(pile) is None


def _piling(game: Game) -> Decision:
    offer = _priority(game, offered=True, period=2)
    offer.raw["options"][-1]["decisions"]["loopKind"] = "piling"
    return offer


async def _pile_up(agent: ForgeReferenceAgent, position: tuple[int, int, int], first: int) -> int | None:
    """Two cycles of two casts, one above the other, then the Engine's offer; the count asked."""
    pile: list[dict[str, Any]] = []
    for n in range(4):
        answer = await agent.make_decision(_priority(_game(*position, pile)))
        assert answer.action_id == "cast-0"
        pile = [*pile, _waiting(f"stack:{first + n}")]
    assert (await agent.make_decision(_piling(_game(*position, pile)))).action_id == OFFER
    asked = (await agent.make_decision(_number(_game(*position, pile)))).number_value
    done = _game(*position, pile)
    done.raw["events"] = [{"sequence": 100 * first, "turnNumber": 4, "kind": "loopShortcutCompleted", "detail": {
        "loopingPlayerId": "p1", "performedIterations": asked, "stopReason": "completed"}}]
    # Enough waits there: nothing more is cast above it, while it resolves either.
    assert (await agent.make_decision(_piling(done))).action_id == "pass"
    assert (await agent.make_decision(_priority(_game(*position, pile[:1])))).action_id == "pass"
    return asked


@pytest.mark.asyncio
async def test_a_small_pile_shows_what_a_cycle_brings_then_the_next_one_wins() -> None:
    agent = ForgeReferenceAgent()
    assert await _pile_up(agent, (20, 40, 20), 1) == 1
    # Three cycles took three of its life and three cards: 17 more win, two of them cast by hand.
    assert await _pile_up(agent, (23, 37, 17), 2) == 15


@pytest.mark.asyncio
async def test_a_pile_never_draws_the_whole_library() -> None:
    agent = ForgeReferenceAgent()
    assert await _pile_up(agent, (20, 15, 60), 1) == 1
    assert await _pile_up(agent, (20, 12, 57), 2) == 9
    # A single card is left for the next draw: the loop stops there.
    answer = await agent.make_decision(_priority(_game(20, 1, 46)))
    assert answer.action_id == "pass"

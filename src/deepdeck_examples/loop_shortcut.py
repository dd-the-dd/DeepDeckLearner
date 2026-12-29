"""Answers to the Engine's loop-shortcut decisions for every example agent.

The Engine detects the loop, negotiates it and replays it (see
``external/deepdeck-engine/docs/loop-shortcut-protocol.md``). Agents stay
simple: the looping player proposes the shortcut with the maximum count
(unless its shortcut already ran to completion this turn without winning);
a defender accepts the full count and keeps every breakpoint.

``LoopMeter`` counts what one cycle of such a loop brings, from the positions the
player saw at each of its cycles: life of both sides, cards of its library. The
count proposed is then the one that wins, and never one that empties the player's
own library or life first.

``CastPile`` counts the loops of casts piled up on the stack, for which the Engine offers a
shortcut although an answer inside them differs each time (a scry sees another card): the
answers come only as the pile resolves. A first small pile is left to resolve and shows what
a cycle brings; the next one is as high as the win needs, and nothing is cast above it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from deepdeck_agent import Action, Decision, DecisionResponse

from oracle_ai.decision_choices import (
    LOOP_SHORTCUT_ITERATIONS,
    PROPOSE_LOOP_SHORTCUT,
    RESOLVING_LOOP,
    loop_shortcut_policy_action,
)

from .pending_stack import until_resolved

# The `loopKind` of a loop that starts and ends with an empty stack: its results are on the table.
_EMPTY_STACK = "emptyStack"
ENGINE_LOOP_PERIOD = 4
"""The longest cycle the Engine detects (`MAX_LOOP_PERIOD`): offered once it was played twice."""


@dataclass(frozen=True)
class _Seen:
    """What a loop can win or lose the game with, at one priority with an empty stack."""

    life: int
    library: int
    opponents: tuple[int, ...]


@dataclass
class _Loop:
    window: tuple[Any, ...]
    seen: list[_Seen] = field(default_factory=list)
    # The offered loop: its actions, and what one cycle takes from me and from each opponent.
    body: frozenset[str] = frozenset()
    cost: _Seen | None = None


def _look(decision: Decision) -> _Seen | None:
    players = [p for p in decision.game.raw.get("players") or [] if isinstance(p, dict)]
    mine = next((p for p in players if str(p.get("id")) == decision.player_id), None)
    if mine is None:
        return None
    library = mine.get("library")
    try:
        return _Seen(
            int(mine.get("life", 0)),
            len(library) if isinstance(library, list) else int(library or 0),
            tuple(
                int(p.get("life", 0)) for p in players if p is not mine and not p.get("hasLost")
            ),
        )
    except (TypeError, ValueError):
        return None


def _taken(before: _Seen, after: _Seen) -> _Seen | None:
    """What went from one position to the other, for me and for each opponent."""
    if len(before.opponents) != len(after.opponents):
        return None
    return _Seen(
        before.life - after.life,
        before.library - after.library,
        tuple(b - a for b, a in zip(before.opponents, after.opponents, strict=True)),
    )


def _to_win(now: _Seen, cost: _Seen | None) -> int | None:
    """The cycles that take every opponent's life before mine or my library runs out."""
    if cost is None or not now.opponents or len(cost.opponents) != len(now.opponents):
        return None
    if min(cost.opponents) <= 0:
        return None
    cycles = max(-(-left // per) for left, per in zip(now.opponents, cost.opponents, strict=True))
    if cycles * cost.life >= now.life > 0 or cycles * cost.library > now.library:
        return None
    return cycles


def _affordable(now: _Seen, cost: _Seen) -> int | None:
    """The cycles that leave me alive with a card to draw; ``None``: they cost me nothing."""
    limits = []
    if cost.life > 0:
        limits.append((now.life - 1) // cost.life)
    if cost.library > 0:
        limits.append((now.library - 1) // cost.library)
    return max(0, min(limits)) if limits else None


def _per_cycle(total: _Seen | None, cycles: float) -> _Seen | None:
    """The part of one cycle: never less than what it costs me, nor more than what it wins."""
    if total is None:
        return None
    return _Seen(
        math.ceil(total.life / cycles),
        math.ceil(total.library / cycles),
        tuple(math.floor(taken / cycles) for taken in total.opponents),
    )


class LoopMeter:
    """What one cycle of the loop each player is repeating brings, and how many it takes to win."""

    def __init__(self) -> None:
        self._loops: dict[str, _Loop] = {}

    def observe(self, decision: Decision) -> None:
        """Read a priority decision: the position, and the loop the Engine offers to shortcut."""
        raw = decision.game.raw
        if decision.kind != "priority":
            return
        offer = decision.first(PROPOSE_LOOP_SHORTCUT)
        details = offer.raw.get("decisions") if offer is not None else None
        details = details if isinstance(details, dict) else None
        if details is not None and details.get("loopKind", _EMPTY_STACK) != _EMPTY_STACK:
            self._loops.pop(decision.player_id, None)  # (what it brings still waits on the stack)
            return
        if raw.get("stack"):
            return
        seen = _look(decision)
        if seen is None:
            return
        window = (raw.get("turnNumber"), raw.get("step"), raw.get("activePlayer"))
        loop = self._loops.get(decision.player_id)
        if loop is None or loop.window != window:
            loop = self._loops[decision.player_id] = _Loop(window)
        loop.seen.append(seen)
        if details is None:
            return
        body = frozenset(str(label) for label in details.get("loopBody") or [])
        if body != loop.body:
            loop.body, loop.cost = body, None
        period = int(details.get("loopPeriod") or 1)
        if len(loop.seen) > period:
            loop.cost = _taken(loop.seen[-1 - period], seen)

    def count(self, decision: Decision) -> int | None:
        """The cycles that win, else those my life and library allow; ``None``: no limit known."""
        loop, now = self._loops.get(decision.player_id), _look(decision)
        if loop is None or loop.cost is None or now is None:
            return None
        to_win = self.lethal(decision)
        return to_win if to_win is not None else _affordable(now, loop.cost)

    def lethal(self, decision: Decision) -> int | None:
        """The cycles that take every opponent's life before mine or my library runs out."""
        loop, now = self._loops.get(decision.player_id), _look(decision)
        return _to_win(now, loop.cost) if loop is not None and now is not None else None

    def too_long(self, decision: Decision) -> frozenset[str]:
        """The actions of the loop when one more cycle would lose me the game."""
        if decision.game.raw.get("stack") or self.count(decision) != 0:
            return frozenset()
        return self._loops[decision.player_id].body

    def replayed(self, decision: Decision) -> None:
        """The Engine replays cycles I do not see one by one: measure again from there."""
        if (loop := self._loops.get(decision.player_id)) is not None:
            loop.seen.clear()


@dataclass
class _Pile:
    window: tuple[Any, ...]
    card: str = ""
    # My position when the stack was last empty, and my casts of the card since.
    start: _Seen | None = None
    made: int = 0
    # The casts of one cycle (the Engine says it), and what a cycle takes from each of us.
    body: int = 0
    cost: _Seen | None = None
    # The cycles just asked for; the Engine's last event read.
    asked: int = 0
    sequence: int = -1
    # High enough: only let it resolve. Never offered: one cast at a time from now on.
    full: bool = False
    single: bool = False


class CastPile:
    """The casts of a loop piled up on the stack: how many are worth making (module's text)."""

    def __init__(self) -> None:
        self._piles: dict[str, _Pile] = {}

    def observe(self, decision: Decision) -> None:
        """Follow the pile at each priority: what was replayed, and what it brought once empty."""
        if decision.kind != "priority":
            return
        raw = decision.game.raw
        window = (raw.get("turnNumber"), raw.get("step"), raw.get("activePlayer"))
        pile = self._piles.get(decision.player_id)
        if pile is None or pile.window != window:
            pile = self._piles[decision.player_id] = _Pile(window)
        for event in raw.get("events") or []:
            sequence = int(event.get("sequence") or 0) if isinstance(event, dict) else -1
            if sequence <= pile.sequence:
                continue
            pile.sequence = sequence
            detail = event.get("detail")
            if event.get("kind") != "loopShortcutCompleted" or not isinstance(detail, dict):
                continue
            if detail.get("loopingPlayerId") == decision.player_id and pile.asked:
                pile.made += pile.body * int(detail.get("performedIterations") or 0)
                pile.asked = 0
        if raw.get("stack"):
            return
        now = _look(decision)
        if pile.body and pile.made >= pile.body and pile.start is not None and now is not None:
            pile.cost = _per_cycle(_taken(pile.start, now), pile.made / pile.body)
        pile.start, pile.made, pile.full = now, 0, False

    def record(self, decision: Decision, action: Action) -> None:
        """``action`` was played: a cast of the loop, or another move, which starts afresh."""
        pile = self._piles.get(decision.player_id)
        if pile is None or action.kind == "passPriority":
            return
        card = card_of(action) if action.kind == "castSpell" else ""
        if card != pile.card:
            pile.card, pile.made, pile.body, pile.cost, pile.single = card, 0, 0, None, False
            pile.start = None if decision.game.raw.get("stack") else _look(decision)
        pile.made += 1

    def _casts_wanted(self, decision: Decision, pile: _Pile) -> int | None:
        """The casts from an empty stack that win, else that I can afford; ``None``: no limit."""
        if pile.cost is None or pile.start is None:
            return None
        cycles = _to_win(pile.start, pile.cost)
        if cycles is None:
            cycles = _affordable(pile.start, pile.cost)
        return None if cycles is None else cycles * pile.body

    def proposal(self, decision: Decision) -> Action | None:
        """The Engine's offer to pile the loop up, when there is more of it to make."""
        pile, offer = self._piles.get(decision.player_id), decision.first(PROPOSE_LOOP_SHORTCUT)
        details = offer.raw.get("decisions") if offer is not None else None
        if offer is None or not isinstance(details, dict) or details.get("loopKind") != "piling":
            return None
        if pile is None or not pile.card or pile.full:
            return None
        pile.body = len(details.get("loopBody") or []) or 1
        wanted = self._casts_wanted(decision, pile)
        if pile.cost is None:
            pile.asked = 1  # (what a cycle brings is not known yet)
        elif wanted is None:
            pile.asked = int(details.get("maximumIterations") or 1)
        else:
            pile.asked = max(0, -(-(wanted - pile.made) // pile.body))
        pile.full = True
        return offer if pile.asked else None

    def asked(self, decision: Decision) -> int:
        pile = self._piles.get(decision.player_id)
        return pile.asked if pile is not None else 0

    def one_at_a_time(self, decision: Decision) -> bool:
        """Whether each cast of the loop waits for the last one's effects."""
        pile = self._piles.get(decision.player_id)
        return pile is not None and pile.single

    def choices(self, decision: Decision) -> list[Action] | None:
        """The only moves to weigh while the pile rises to the win or resolves, or ``None``."""
        pile = self._piles.get(decision.player_id)
        if pile is None or not pile.card:
            return None
        stack = decision.game.raw.get("stack") or []
        wanted = self._casts_wanted(decision, pile)
        casts = [a for a in decision.actions if a.kind == "castSpell" and card_of(a) == pile.card]
        if not stack:
            if wanted == 0:  # one more cycle would lose me the game
                return [a for a in decision.actions if a not in casts and a.kind != PROPOSE_LOOP_SHORTCUT] or None
            return None
        if str(stack[-1].get("controller")) != decision.player_id:
            return None  # (the opponent answered: what to do about it is weighed as usual)
        if pile.made >= 2 * ENGINE_LOOP_PERIOD and not pile.body:
            pile.full = pile.single = True  # it repeats no cycle the Engine can count
        if wanted is not None and pile.made >= wanted:
            pile.full = True
        if pile.full:
            passing = until_resolved(decision)
            return [passing] if passing is not None else None
        return casts or None if wanted is not None else None


def card_of(action: Action) -> str:
    """The card an action's instance is a copy of (``player:definition:number``)."""
    source = str(action.raw.get("cardInstanceId") or "")
    return source.rpartition(":")[0] or source


def loop_shortcut_response(
    decision: Decision, meter: LoopMeter | None = None, pile: CastPile | None = None
) -> DecisionResponse | None:
    """Return the fixed loop-shortcut answer for ``decision``, or ``None``.

    With a ``meter``, the count asked for is the one the loop needs or can afford; with a
    ``pile``, so is that of the casts piled up on the stack.
    """
    counting = (decision.choice or {}).get("decisionId") == LOOP_SHORTCUT_ITERATIONS
    if pile is not None and decision.kind == "priority":
        offer = pile.proposal(decision)
        if offer is not None:
            return DecisionResponse(action_id=offer.id)
        if pile.choices(decision) is not None and not _resolves(decision):
            return None
    action = loop_shortcut_policy_action(decision.raw, decision.game.raw)
    if action is None:
        return None
    number_value = action.get("_numberValue")
    if counting and number_value is not None:
        low = int((decision.choice or {}).get("minimum", 1))
        cycles = pile.asked(decision) if pile is not None else 0
        if not cycles and meter is not None:
            cycles = meter.count(decision) or 0
        if cycles:
            number_value = max(low, min(int(number_value), cycles))
        if meter is not None:
            meter.replayed(decision)
    elif action.get("kind") == PROPOSE_LOOP_SHORTCUT and meter and meter.too_long(decision):
        return None
    return DecisionResponse(
        action_id=str(action.get("_engineActionId", action.get("id", ""))),
        number_value=int(number_value) if number_value is not None else None,
    )


def _resolves(decision: Decision) -> bool:
    """Whether the Engine offers to let the pile on the stack resolve in one go."""
    offer = decision.first(PROPOSE_LOOP_SHORTCUT)
    details = offer.raw.get("decisions") if offer is not None else None
    return isinstance(details, dict) and details.get("loopKind") == RESOLVING_LOOP

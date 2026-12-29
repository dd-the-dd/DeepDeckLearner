"""Loop steps: how a proof names a loop, and what the Engine lets the follower play of one.

Owns the vocabulary of loop acceleration that needs no search: the id of a loop step
(`loop_id`, `loop_body`: `Step(loop_id(body), K)` stands for a body of my moves played K times),
the Engine's limits on loops (its priority window, its repeat allowance, its loop shortcut) and
`LoopBudget`, which turns those limits into a cap on each loop step. The search that learns the
loops and plays them is `loop_acceleration.py`.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from .search import Step

LOOP = "loop:"
"""The id prefix of a loop step (`AndOrSearch.accelerate`): `Step(loop_id(body), K)` stands for the
body's moves played K times in a row, the opponent passing at each of its windows. It is no
transition of the net."""
LOOP_MOVES = " || "
LOOP_STEPS = " ++ "
LOOP_TIMES = "*"
"""How a loop step's id spells its body (`loop_id`, `loop_body`): moves, then each move's steps,
then a step fired more than once."""
LOOP_K_MAX = 1024
"""The most iterations one loop step may stand for (`AndOrSearch.loop_k_max`), whatever the
Engine allows. The follower plays each iteration through the Engine, so what it can play is
lower: `LoopBudget` (set by the follower) caps each loop step by its body's cost."""
ENGINE_WINDOW_ACTIONS = 512
"""The Engine's priority actions in one priority window (its `MAX_PRIORITY_ACTIONS`: every player's
priority decision, passes and mana abilities included). Past it the Engine ends the window and
the turn, so all the loops of one step share it."""
ENGINE_LOOP_REPEATS = 100
"""The most extra repeats of one action the Engine grants in a priority window (its
`MAX_OPTIONAL_LOOP_ITERATIONS`): an action chosen again from a position with at least the same
resources makes it ask a `loopIterations` number (0 to this), and once that allowance is used
the action is refused (another one is played in its place)."""
LOOP_WINDOW_RESERVE = 32
"""Priority actions of a window kept for the moves around the loops (`LoopBudget.window`)."""
ENGINE_SHORTCUT_CYCLES = 1000
"""The most cycles one Engine loop shortcut replays (its `MAX_LOOP_SHORTCUT_ITERATIONS`, CR 732.2a):
the looping player proposes a count, the opponent accepts or shortens it, and the Engine replays
the recorded cycle in process. Replayed iterations are not priority actions the window counts (nor
repeats of the `loopIterations` allowance), and the Engine still executes every step."""
ENGINE_LOOP_PERIOD = 4
"""The longest cycle the Engine detects for its shortcut (its `MAX_LOOP_PERIOD`), in the looping
player's priority decisions with an empty stack (`AndOrSearch.loop_period`)."""
SHORTCUT_SHOWN = 2
"""Iterations played one by one before the Engine offers its shortcut: it offers a cycle once the
last one repeated the one before (the same decisions, the same change to the game)."""
LOOP_REPLAY_WEIGHT = 0.05
"""A replayed priority action's game time, in Engine decisions answered over the wire
(`LoopBudget.decisions`): the replay runs in the Engine's process, without a round trip."""
NOT_PROMPTS = frozenset({"trigger", "draw", "discard", "delve", "hit", "strike", "die", "lose", "claim", "attach",
                         "pass", "resolve", "putBack", "look", "offer"})
"""Step kinds that are no priority action of mine with an empty stack (`AndOrSearch.loop_period`):
what the Engine does by itself, and passes."""


@dataclass(frozen=True)
class LoopBudget:
    """What the follower can play of a proof's loops through the Engine (`AndOrSearch.loop_budget`),
    each iteration costing `AndOrSearch.loop_cost` Engine priority actions:

    - `window`: priority actions the loops of one step may take (`ENGINE_WINDOW_ACTIONS` less
      `LOOP_WINDOW_RESERVE`);
    - `repeats`: the extra repeats of one action the Engine grants in a window
      (`ENGINE_LOOP_REPEATS`): the first play is free, so one action is played at most
      `repeats + 1` times;
    - `decisions`: the Engine decisions the follower's time budget allows (None: no limit);
    - `shortcut`: the most cycles one Engine loop shortcut replays (`ENGINE_SHORTCUT_CYCLES`), 0
      without it (the follower sets it from its first search unless the shortcut is off): a
      loop whose cycle the Engine detects (`period` up to `ENGINE_LOOP_PERIOD`) is then played
      `SHORTCUT_SHOWN` iterations
      by hand and the rest in one shortcut, whose replayed actions the window and the repeat
      allowance do not count, the time only at `replay_weight` a decision each;
    - `unoffered`: loop step ids whose cycle the Engine did not offer to shortcut (played by hand)."""

    window: int = ENGINE_WINDOW_ACTIONS - LOOP_WINDOW_RESERVE
    repeats: int = ENGINE_LOOP_REPEATS
    decisions: int | None = None
    shortcut: int = 0
    replay_weight: float = LOOP_REPLAY_WEIGHT
    unoffered: frozenset[str] = frozenset()

    def __reduce__(self) -> tuple[Any, ...]:
        """Pickled through the constructor: a compiled frozen dataclass refuses the attribute writes
        of the default unpickling, which crashed every portfolio worker handed a budget."""
        return (LoopBudget, (self.window, self.repeats, self.decisions, self.shortcut,
                             self.replay_weight, self.unoffered))

    def manual(self, cost: int, repeated: int = 1) -> int:
        """The most iterations of a body costing `cost` priority actions, each of its actions played
        at most `repeated` times an iteration, played one by one."""
        cost, repeated = max(1, cost), max(1, repeated)
        k = min((self.repeats + 1) // repeated, self.window // cost)
        if self.decisions is not None:
            k = min(k, self.decisions // cost)
        return max(0, k)

    def shortcuts(self, period: int) -> bool:
        """Whether a body of `period` priority decisions of mine an iteration (0: not one the Engine
        detects) is played through the Engine's shortcut."""
        return self.shortcut > 0 and 0 < period <= ENGINE_LOOP_PERIOD

    def cap(self, cost: int, repeated: int = 1, period: int = 0) -> int:
        """The most iterations of such a body: `manual`, or with the shortcut (`shortcuts`), the
        iterations shown by hand and up to `shortcut` replayed, within the time left."""
        manual = self.manual(cost, repeated)
        if not self.shortcuts(period) or manual < SHORTCUT_SHOWN:
            return manual
        cost = max(1, cost)
        replayed = self.shortcut
        if self.decisions is not None:
            left = self.decisions - SHORTCUT_SHOWN * cost
            replayed = min(replayed, int(left / (cost * max(self.replay_weight, 1e-9))))
        return max(manual, SHORTCUT_SHOWN + max(0, replayed))

    def charge(self, cost: int, repeated: int, times: int, period: int = 0) -> tuple[int, int, float]:
        """What `times` iterations of such a body take: the window's priority actions, the repeats
        of one action, and the Engine decisions (a replayed one at `replay_weight`)."""
        cost, repeated = max(1, cost), max(1, repeated)
        by_hand = min(times, SHORTCUT_SHOWN) if self.shortcuts(period) and times > self.manual(cost, repeated) \
            else times
        return cost * by_hand, repeated * by_hand, cost * by_hand + cost * (times - by_hand) * self.replay_weight


def loop_id(body: Sequence[Sequence[Step]]) -> str:
    """The id of a loop step over `body` (my moves, each its steps: mana first, the action, the
    forced passes)."""
    return LOOP + LOOP_MOVES.join(
        LOOP_STEPS.join(s.transition if s.times == 1 else f"{s.transition}{LOOP_TIMES}{s.times}" for s in move)
        for move in body)


def loop_body(step_id: str) -> tuple[tuple[Step, ...], ...]:
    """The body a loop step's id spells (`loop_id`)."""
    moves: list[tuple[Step, ...]] = []
    for move in step_id[len(LOOP):].split(LOOP_MOVES):
        steps: list[Step] = []
        for part in move.split(LOOP_STEPS):
            head, sep, tail = part.rpartition(LOOP_TIMES)
            steps.append(Step(head, int(tail)) if sep and tail.isdigit() else Step(part))
        moves.append(tuple(steps))
    return tuple(moves)

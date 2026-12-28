"""Loop acceleration: a pumping cycle of my moves played K times as one step of the tree.

Owns `LoopAcceleration`, the layer of `AndOrSearch` behind `accelerate`: finding a pump on the
descent path (`_learn`, Karp and Miller 1969's covering test in `_pump_delta`), teaching it to
the relaxed h (`_teach`), the loop child of a node (`_macro`: the body fired K times for real,
the pass being the opponent's only reply at each window), the choice of K (`_choose_k`,
`_ray_cap`), a longer loop after a disproof (`_escalate`), and what the follower can play of a
proof's loops through the Engine (`loop_limit`, `loops_fit`, with `loop_steps.LoopBudget`).
Its limits taint a disproof (`LOOP_CUT`, `_loop_cut`): never a proof.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from .children import ChildGenerator
from .loop_steps import LOOP, NOT_PROMPTS, loop_body, loop_id
from .petri import Transition, Unless, phase_place
from .petri_net import GENERIC_FIRST
from .proof_tree import LOOP_CUT, Node
from .relaxed import CHOICES
from .search import Step, marking_key

LOOP_LOOKBACK = 32
"""Earlier nodes of mine on the descent path a node is compared with to find a pumping cycle."""
LOOP_PUMPS = 64
"""Pumping cycles one search keeps (`AndOrSearch._pumps`)."""
CONTROL_PLACES = ("phase:", "window:", "held:", "stack:", "trig:")
"""Places a pumping cycle must leave as they were: the step, the windows, nothing waiting on the
stack, no trigger waiting to go there."""


def _read_places(weight: Any) -> set[str]:
    """Every place `weight` reads, its tax terms and an `Unless` place included."""
    out = {place for _, place, _ in getattr(weight, "terms", ())}
    if isinstance(weight, Unless):
        out.add(weight.place)
    for part in ("inner", "a", "b"):
        inner = getattr(weight, part, None)
        if inner is not None:
            out |= _read_places(inner)
    return out


class LoopAcceleration(ChildGenerator):
    """The pumps one search learned, and the loop steps it makes of them."""

    # -- learning a pump

    def _loop_children(self, node: Node, path: Sequence[Node], horizon: bool) -> list[tuple[tuple[Step, ...], Node]]:
        """At one of my nodes: learn a pumping cycle from the descent path (`_learn`), then one
        loop child per pump learned that runs here (`_macro`)."""
        if node.outcomes is not None or not node.mine:
            return []
        if path and path[-1] is node:
            self._learn(node, path)
        out: list[tuple[tuple[Step, ...], Node]] = []
        for step_id, body in list(self._pumps.items()):
            made = self._macro(node.marking, step_id, body, horizon)
            if made is not None:
                out.append(made)
        return out

    def _learn(self, node: Node, path: Sequence[Node]) -> None:
        """Compare `node` with the earlier nodes of mine on `path` (the newest first, up to
        `LOOP_LOOKBACK`): the first whose position it covers (`_pump_delta`) along a body of my
        moves and the opponent's passes (`_body`) is a pump, kept in `_pumps`."""
        seen = 0
        for j in range(len(path) - 2, -1, -1):
            earlier = path[j]
            if not earlier.mine or earlier.outcomes is not None:
                continue
            seen += 1
            if seen > LOOP_LOOKBACK:
                return
            delta = self._pump_delta(earlier.marking, node.marking)
            if delta is None:
                continue
            body = self._body(path, j)
            if body is None:
                continue
            step_id = loop_id(body)
            if step_id not in self._pumps and len(self._pumps) < LOOP_PUMPS:
                self._pumps[step_id] = body
                self._growth[step_id] = tuple(sorted(delta))
                self._teach()
                if self._disproved:
                    # a node disproven before may lack this pump's loop child: a disproof from now
                    # on may rest on that: unproven, never published (a proof still is)
                    self._loop_cut = True
                    self.disproofs[LOOP_CUT] += 1
            return

    def _teach(self) -> None:
        """Give my relaxation the pumps learned (`Relaxation.set_pumps`): from a node where one's
        body is reachable, the places it grows are unbounded and it costs one action. My cached
        h values are dropped (the opponent's do not change)."""
        self.me.set_pumps((step_id, [s.transition for move in body for s in move], self._growth.get(step_id, ()))
                          for step_id, body in self._pumps.items())
        self._h = {key: value for key, value in self._h.items() if key[0] != "me"}

    def _body(self, path: Sequence[Node], start: int) -> tuple[tuple[Step, ...], ...] | None:
        """My moves along `path` from its node `start` to its last one, the opponent passing at
        each of its windows: None when the way holds anything else (an answer of theirs, a block
        window, a draw I do not choose, a loop step)."""
        moves: list[tuple[Step, ...]] = []
        for i in range(start, len(path) - 1):
            here, there = path[i], path[i + 1]
            steps = next((s for s, c in here.children or [] if c is there), None)
            if steps is None:
                return None
            if not here.mine:
                if steps or not there.mine or here.outcomes is not None or here.blocks_ok:
                    return None
                continue
            if not steps or there.outcomes is not None or (not there.mine and there.blocks_ok):
                return None
            for s in steps:
                t = self.net.transitions.get(s.transition)
                if t is None or t.kind == "draw":
                    return None
            moves.append(tuple(steps))
        return tuple(moves) if moves else None

    def _pump_delta(self, before: Mapping[str, float], after: Mapping[str, float]) -> dict[str, float] | None:
        """`after - before` on the live places (`_dead` left out) when it is a pump's: no place
        lower, some place higher, the control places (`CONTROL_PLACES`) as they were, the
        opponent's places too but for counters none of their moves reads (`_their_count`: the
        life they lost, their poison), nothing waiting on the stack. None otherwise."""
        if self.net.waiting(before) or self.net.waiting(after):
            return None
        dead = self._dead()
        delta: dict[str, float] = {}
        for place in set(before) | set(after):
            if place in dead:
                continue
            d = after.get(place, 0.0) - before.get(place, 0.0)
            if -1e-9 <= d <= 1e-9:
                continue
            if d < 0 or place.startswith(CONTROL_PLACES) or (self._their_place(place)
                                                              and not self._their_count(place)):
                return None
            delta[place] = d
        return delta or None

    def _their_place(self, place: str) -> bool:
        known = self._their_place_known.get(place)
        if known is None:
            known = self._their_place_known[place] = self.opponent in place.split(":")[1:]
        return known

    def _their_count(self, place: str) -> bool:
        """An opponent's place a pump may grow: a counter (not spent) that no move of theirs reads
        (input, read, guard, weight), such as the life they lost or their poison. Their options
        are then the same at every iteration, and the unroll still checks their replies at each
        window (`_only_pass`) and stops before the game ends (`terminal`)."""
        if self._their_reads is None:
            read: set[str] = set()
            for t in self.net.transitions.values():
                if t.side != self.opponent or t.kind not in CHOICES:
                    continue
                for p, w in [*t.inputs, *t.reads]:
                    read.add(p)
                    read |= _read_places(w)
                for g in t.guards:
                    read.add(g.place)
                    read |= _read_places(g.rhs)
                for _, w in t.outputs:
                    read |= _read_places(w)
                if t.generic is not None:
                    read |= _read_places(t.generic[1])
                read |= {a for a, _ in t.transfers}
            self._their_reads = frozenset(read)
        info = self.net.places.get(place)
        return info is not None and info.kind == "counter" and not info.conserved and place not in self._their_reads

    # -- a loop child: the body played K times for real

    def _macro(self, marking: Mapping[str, float], step_id: str, body: tuple[tuple[Step, ...], ...],
               horizon: bool, k: int | None = None) -> tuple[tuple[Step, ...], Node] | None:
        """A loop child at a node of mine: the position after `body` played K times for real
        from `marking` (`_unroll`), K chosen by `_choose_k` (or `k`), capped by what the guards
        allow (`_ray_cap`) and by `loop_k_max`. None when the body does not pump at least twice
        from here (or K would be below 2)."""
        once, done, flags = self._unroll(marking, body, 1, horizon)
        if done < 1:
            return None
        delta = self._pump_delta(marking, once)
        if delta is None:
            return None
        limit = self.loop_limit(body)
        kmax = min(limit, self._ray_cap(marking, once, body))
        if kmax < 2:
            return None
        if k is None:
            k = self._choose_k(marking, delta, kmax, limit)
            if k < 2:
                return None
        k = min(k, kmax)
        end, more, rest = self._unroll(once, body, k - 1, horizon)
        if 1 + more < 2:
            return None
        child = Node(end, mine=True)
        child.via_flags = flags | rest
        return (Step(step_id, 1 + more),), child

    def _choose_k(self, marking: Mapping[str, float], delta: Mapping[str, float], kmax: int,
                  limit: int) -> int:
        """The smallest K at which the relaxed h of the predicted position `marking + K * delta`
        stops improving: doubled from 1 while h improves (up to `kmax`), then a binary search
        below the last K that improved. 0 when one iteration does not improve h. Still improving
        at `limit` (the loop's cap, `loop_limit`): a disproof may rest on it (`_loop_cut`)."""
        def value(times: int) -> float:
            predicted = dict(marking)
            for place, d in delta.items():
                predicted[place] = predicted.get(place, 0.0) + times * d
            return self.h(predicted, plain=True).h  # with the pumps, every K would look the same

        low, k, best = 0, 0, value(0)
        while True:
            nxt = max(1, min(2 * k, kmax))
            if nxt <= k:
                if k >= limit:
                    self._loop_cut = True  # still improving at the cap: a disproof may rest on it
                    self.disproofs[LOOP_CUT] += 1
                break
            got = value(nxt)
            if got >= best:
                break
            low, k, best = k, nxt, got
        while k - low > 1:
            mid = (low + k) // 2
            if value(mid) <= best:
                k = mid
            else:
                low = mid
        return k

    def _ray_cap(self, marking: Mapping[str, float], once: Mapping[str, float],
                 body: tuple[tuple[Step, ...], ...]) -> int:
        """How many iterations the guards, weights and once-only limits (`max_fires`) of the
        body's moves allow along the ray `marking + k * (once - marking)`: each test whose slack
        shrinks each iteration (an upper bound on a growing place, a weight that grows) caps K at
        its slack over its rate. A prediction: the unroll is the proof (`_unroll`)."""
        cap = self.loop_k_max
        seen: set[str] = set()
        for move in body:
            for step in move:
                t = self.net.transitions.get(step.transition)
                if t is None or t.id in seen:
                    continue
                seen.add(t.id)
                if t.max_fires is not None:
                    place = f"fired:{t.id}"
                    rate = once.get(place, 0.0) - marking.get(place, 0.0)
                    if rate > 1e-9:
                        left = t.max_fires - marking.get(place, 0.0)
                        cap = min(cap, int(math.floor(left / rate + 1e-9)))
                for before, after in self._slacks(t, marking, once):
                    if after < before - 1e-9:
                        cap = min(cap, int(math.floor(max(0.0, before) / (before - after) + 1e-9)) + 1)
        return max(0, cap)

    @staticmethod
    def _slacks(t: Transition, marking: Mapping[str, float],
                once: Mapping[str, float]) -> list[tuple[float, float]]:
        """Each test of `t` (guard, input, read) as its slack at `marking` and at `once`."""
        out: list[tuple[float, float]] = []
        for g in t.guards:
            if g.op == ">=":
                out.append((marking.get(g.place, 0.0) - g.rhs.value(marking),
                            once.get(g.place, 0.0) - g.rhs.value(once)))
            else:
                out.append((g.rhs.value(marking) - marking.get(g.place, 0.0),
                            g.rhs.value(once) - once.get(g.place, 0.0)))
        for place, w in [*t.inputs, *t.reads]:
            if w.constant() is None:
                out.append((marking.get(place, 0.0) - w.value(marking), once.get(place, 0.0) - w.value(once)))
        return out

    def _unroll(self, marking: Mapping[str, float], body: tuple[tuple[Step, ...], ...], k: int,
                horizon: bool) -> tuple[dict[str, float], int, int]:
        """`body` played up to `k` times for real from `marking` (`_iterate`), stopping at the
        first iteration that fails or is no pump's (`_pump_delta` against the iteration before):
        the position reached, the iterations played, the approximation flags of the positions
        gone through."""
        current = dict(marking)
        done = flags = 0
        for _ in range(max(0, k)):
            step = self._iterate(current, body, horizon)
            if step is None:
                break
            after, more = step
            if self._pump_delta(current, after) is None:
                break
            current = after
            flags |= more
            done += 1
        return current, done, flags

    def _iterate(self, marking: Mapping[str, float], body: tuple[tuple[Step, ...], ...],
                 horizon: bool) -> tuple[dict[str, float], int] | None:
        """One iteration of `body` (`_replay`), or None when a move of it fails."""
        current = dict(marking)
        flags = 0
        for move in body:
            step = self._replay(current, move, horizon)
            if step is None:
                return None
            current, more = step
            flags |= more
        return current, flags

    def _replay(self, marking: Mapping[str, float], steps: tuple[Step, ...],
                horizon: bool) -> tuple[dict[str, float], int] | None:
        """My move `steps` from `marking` as the tree's edge plays it (`my_children`): a legal
        move of the search's (not banned, not held out, a waiting trigger of mine first), each
        step enabled, mana first, the action, the settle, then the forced passes (`_follow`, which
        must take the same ones). Unless it is a land or an attack, the opponent then answers at
        the verification's standard: the pass must be their only reply (no choice they owe, no
        block window, no response that changes the position: `_only_pass`); a move waiting on
        the stack then resolves. None when anything fails, or a game end comes on the way.
        Returns the position reached (mine to move) and the approximation flags gone through."""
        net = self.net
        at = next((i for i, s in enumerate(steps)
                   if s.transition not in net.transitions or net.transitions[s.transition].kind != "mana"), None)
        if at is None:
            return None
        action = steps[at]
        t = net.transitions.get(action.transition)
        if t is None or t.kind == "draw":
            return None
        if self._my_ids is None:
            self._my_ids = frozenset(x.id for x in [*self.my_moves.choices, *self.my_moves.forced])
        mover = self.my_moves
        move = t.id.partition(GENERIC_FIRST)[0]  # another payment is the same move
        if move not in self._my_ids or move in mover.banned or move in mover.held_out:
            return None
        triggers = mover.triggers_first(marking, {p for p, v in marking.items() if v > 0})
        if triggers and all(x.id != move for x in triggers):
            return None
        current = dict(marking)
        for s in steps[:at]:
            m = net.transitions[s.transition]
            if not net.enabled(current, m):
                return None
            current = net.fire(current, m)
        for _ in range(action.times):
            if not net.enabled(current, t):
                return None
            current = net.fire(current, t)
        child = net.settle(current)
        if marking_key(child) == marking_key(marking):
            return None  # the tree has no such move (`my_children`)
        flags = self._marking_flags(child)
        if t.kind in {"attack", "land"}:
            if at + 1 != len(steps) or self.terminal(child, horizon=horizon) is not None:
                return None
            return child, flags
        chain, child = self._follow(steps[:at + 1], child)
        if chain != tuple(steps) or self.terminal(child, horizon=horizon) is not None:
            return None
        if net.transitions[chain[-1].transition].kind == "pass" and \
                child.get(phase_place(self.player, "declareBlockers"), 0.0) >= 1:
            return None  # a block window
        if not self._only_pass(child):
            return None
        passed = net.resolve_held(child) if net.waiting(child) else dict(child)
        if self.terminal(passed, horizon=horizon) is not None:
            return None
        return passed, flags | self._marking_flags(child) | self._marking_flags(passed)

    def _escalate(self, node: Node) -> None:
        """At one of my nodes: each loop whose longest child here is disproven gets one with
        twice the iterations (`_macro`), up to its cap (`loop_limit`; past it `_loop_cut`: a
        disproof may rest on the cap)."""
        longest: dict[str, tuple[int, Node]] = {}
        for steps, child in node.children or []:
            if len(steps) == 1 and steps[0].transition.startswith(LOOP):
                known = longest.get(steps[0].transition)
                if known is None or steps[0].times > known[0]:
                    longest[steps[0].transition] = (steps[0].times, child)
        for step_id, (k, child) in longest.items():
            if not child.disproven:
                continue
            key = (self._key(node), step_id, k)
            if key in self._escalated:
                continue
            self._escalated.add(key)
            body = self._pumps.get(step_id) or loop_body(step_id)
            limit = self.loop_limit(body)
            if k >= limit:
                self._loop_cut = True
                self.disproofs[LOOP_CUT] += 1
                continue
            made = self._macro(node.marking, step_id, body, self._horizon, min(2 * k, limit))
            if made is not None and made[0][0].times > k:
                self._attach(node, made[0], made[1], self._horizon)

    # -- what the follower can play of a loop through the Engine (`loop_budget`)

    def loop_cost(self, body: Sequence[Sequence[Step]]) -> int:
        """The Engine priority actions one iteration of `body` takes, both players' (`LoopBudget`):
        a mana ability, a land or a pass is one; a spell or an ability is one and the two passes
        that resolve it; a trigger, the two passes that resolve it."""
        cost = 0
        for move in body:
            for s in move:
                t = self.net.transitions.get(s.transition)
                kind = t.kind if t is not None else ""
                cost += s.times * (3 if kind in {"cast", "activate"} else 2 if kind == "trigger" else 1)
        return max(1, cost)

    @staticmethod
    def loop_repeated(body: Sequence[Sequence[Step]]) -> int:
        """The most times one of `body`'s transitions is played in an iteration."""
        seen: Counter[str] = Counter()
        for move in body:
            for s in move:
                seen[s.transition] += s.times
        return max(seen.values(), default=1)

    def loop_period(self, body: Sequence[Sequence[Step]]) -> int:
        """The priority decisions of mine with an empty stack one iteration of `body` takes, at most
        (each action and each mana ability; the follower may tap mana as its own decision): the
        Engine's shortcut detects cycles of up to `ENGINE_LOOP_PERIOD` of them. 0 when the
        Engine did not offer the shortcut for this body (`LoopBudget.unoffered`)."""
        if self.loop_budget is not None and loop_id(body) in self.loop_budget.unoffered:
            return 0
        period = 0
        for move in body:
            for s in move:
                t = self.net.transitions.get(s.transition)
                if t is not None and t.kind not in NOT_PROMPTS:
                    period += s.times
        return max(1, period)

    def loop_limit(self, body: Sequence[Sequence[Step]]) -> int:
        """The most iterations a loop step over `body` may stand for: `loop_k_max`, and what
        `loop_budget` lets the follower play of it."""
        if self.loop_budget is None:
            return self.loop_k_max
        return min(self.loop_k_max, self.loop_budget.cap(self.loop_cost(body), self.loop_repeated(body),
                                                         self.loop_period(body)))

    def loops_fit(self, root: Node) -> bool:
        """Whether the follower can play the proof from `root`'s loops (`loop_budget`): every loop
        step of the proof tree within its cap (`loop_limit`), and along the line where the
        opponent passes, the loops of one step within the window's priority actions, the repeats
        of one body within the Engine's allowance, and all of them within the decisions left."""
        budget = self.loop_budget
        if budget is None:
            return True
        for node in self.proof_nodes(root, mine=True):
            pick = self.proven_move(node) if node.children and node.terminal is None else None
            if pick is not None:
                for s in pick[0]:
                    if s.transition.startswith(LOOP) and \
                            s.times > self.loop_limit(self._pumps.get(s.transition) or loop_body(s.transition)):
                        return False
        used: Counter[str] = Counter()
        repeats: Counter[tuple[str, str]] = Counter()
        decisions = 0.0
        node = root
        for _ in range(200):
            if node.children is None or node.terminal is not None:
                break
            if not node.mine:
                node = node.children[0][1]  # the pass (or a card the draw may give)
                continue
            pick = self.proven_move(node)
            if pick is None:
                break
            window = next((p for p, v in node.marking.items() if p.startswith("phase:") and v >= 1), "")
            for s in pick[0]:
                if not s.transition.startswith(LOOP):
                    continue
                body = self._pumps.get(s.transition) or loop_body(s.transition)
                # the iterations shown by hand and those the Engine's shortcut replays (`charge`)
                actions, repeated, spent = budget.charge(self.loop_cost(body), self.loop_repeated(body), s.times,
                                                         self.loop_period(body))
                used[window] += actions
                repeats[(window, s.transition)] += repeated
                decisions += spent
                if used[window] > budget.window or repeats[(window, s.transition)] > budget.repeats + 1 or \
                        budget.decisions is not None and decisions > budget.decisions:
                    return False
            node = pick[1]
        return True

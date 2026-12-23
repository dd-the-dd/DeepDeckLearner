"""The children of a position: my moves, the opponent's answers, and the replies a proof must cover.

Owns `ChildGenerator`, the layer of `AndOrSearch` that turns a node into its children: my moves
with their forced passes (`my_children`), a draw I do not choose as a chance node (`_chance`),
the opponent's answers cut with landmarks (`responses`, `their_children`), every reply the net
allows for the verification of a proof (`missing_replies`), whether a node with no
move had one filtered out (`_filtered_out`), and the partial-order reduction of my moves
(`_asleep`).
"""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from typing import Any

from .damage_through import DamageThrough
from .landmarks import Landmarks, expr_places, plan_landmarks
from .loop_steps import LOOP
from .mover import Mover
from .petri import Transition, phase_place
from .petri_ward import BURNT
from .proof_tree import Node
from .relaxed import INF
from .search import MAX_CHAIN, Step, marking_key
from .search_state import BEST_FIRST, STRONGEST


class ChildGenerator(DamageThrough):
    """Both sides' moves at a node, as the tree's children."""

    # -- my moves

    def my_children(self, node: Node, *, every: bool = False,
                    greedy_only: bool = False) -> list[tuple[tuple[Step, ...], Node]]:
        out: list[tuple[tuple[Step, ...], Node]] = []
        if self.asked(node.marking):
            answers = self.all_my_moves.moves(node.marking, choices=self._offers, forced=False, greedy_only=greedy_only)
            self.held_back = self.all_my_moves.held_back
            return [(steps, Node(child, mine=False)) for steps, child in answers]
        mover = self.all_my_moves if every else self.my_moves
        moves = mover.moves(node.marking, greedy_only=greedy_only)
        self.held_back = mover.held_back  # before `_follow` asks for moves again
        here = marking_key(node.marking)
        reached: set[tuple[Any, str]] = set()
        for steps, child in moves:
            key = marking_key(child)
            if key == here:
                # a move that changes nothing (an X ability paid with X = 0) proves nothing; with
                # the opponent's pass back to this node it would be a cycle whose numbers grow
                continue
            action = self.net.transitions[steps[-1].transition].kind  # mana first, then the action
            # two moves that reach one settled position (cast variants: a mode, a target or a
            # payment with the same effect) are one child, the first in the moves' order: the
            # child is the same node whichever is taken (the table would merge them), so the other
            # is never followed, keyed nor evaluated. The node's kind follows the action (a
            # declaration or a land is answered by none; a pass is followed), so it is in the key.
            # Draws are left as they are: they are the outcomes of a chance node (`_chance`)
            if action != "draw":
                shape = action if action in {"attack", "land", "pass"} else ""
                if (key, shape) in reached:
                    continue
                reached.add((key, shape))
            if action not in {"attack", "land"}:
                steps, child = self._follow(steps, child)
            out.append((steps, self._made(node.marking, steps, child)))
        return out

    def _made(self, before: Mapping[str, float], steps: tuple[Step, ...], child: dict[str, float]) -> Node:
        """The node my move `steps` leads to from `before`, `child` its settled marking: who moves
        there, and whether the opponent declares blocks."""
        kind = self.net.transitions[steps[-1].transition].kind
        child = self._answerable(before, child)
        if kind in {"attack", "land"}:
            # declarations are one batch; a land uses no stack: no answer to either
            return Node(child, mine=True)
        into_blocks = kind == "pass" and child.get(phase_place(self.player, "declareBlockers"), 0.0) >= 1
        return Node(child, mine=False, blocks_ok=into_blocks)

    def _answerable(self, before: Mapping[str, float], child: dict[str, float]) -> dict[str, float]:
        """`child`, reached in one step from `before`; when I win there, with the token of an answer of
        theirs the net leaves unread and that they could make at `before`, while they still had what it
        needs: a ward against the damage outside combat (`BURNT`) that this very step deals. What they
        can still do at `child` is read there (`ProofTable._init`)."""
        if not self._unsure_answers or self.terminal(child, horizon=False) != "win":
            return child
        burnt = max(child.get(BURNT, 0.0), before.get(BURNT, 0.0))
        return {**child, **self.unsure_answer({**before, BURNT: burnt})}

    def planned_child(self, node: Node, steps: tuple[Step, ...]) -> Node | None:
        """The node a move from outside this search (a planner's) leads to from `node`, None when the
        rules this search makes its own children by do not allow it there. They may leave it out for
        its relevance or its payment; never for the order of the game (`Mover.legal`), a choice the
        opponent owes, or a refusal of the Engine. The opponent gets the same answers to it
        (`_made`). A draw and a division of damage are never planned: the search makes them itself, as a
        chance and as one whole move. Nor is a move whose effect the net only averages: an average
        proves nothing."""
        if node.outcomes is not None or not node.mine or not steps or not self.my_turn(node.marking) or \
                self.asked(node.marking) or any(node.marking.get(p, 0.0) >= 1 for p in self._owed_places):
            return None
        mover = self._unfiltered()
        last = steps[-1]
        t = self.net.transitions[last.transition]
        if mover.is_draw(t) or t.kind == "assign" or t.provenance.get("averaged") or t.side not in (None, self.player) or \
                last.times > 1 and not t.batch or not any(u.id == t.id for u in mover.legal(node.marking)):
            return None
        sources = {m.id for m in mover.sources(t)}
        if any(s.transition not in sources for s in steps[:-1]):
            return None
        current = dict(node.marking)
        for step in steps:
            for _ in range(step.times):
                if not self.net.enabled(current, self.net.transitions[step.transition]):
                    return None
                current = self.net.fire(current, step.transition)
        return self._made(node.marking, steps, self.my_moves.settle(current))

    def _follow(self, steps: tuple[Step, ...], child: dict[str, float]) -> tuple[tuple[Step, ...], dict[str, float]]:
        """Forced passes: while my only move is a pass and the turn goes on, take it."""
        chain = list(steps)
        for _ in range(MAX_CHAIN):
            if child.get(self.goal, 0.0) >= 1 or not self.my_turn(child):
                break
            if self.net.transitions[chain[-1].transition].kind != "pass":
                break
            if not self.my_moves.lone_pass(child):
                # another transition (or none) has a move: `moves(child)` is not one pass, so the
                # chain stops here without listing every payment of every move
                break
            after = self.my_moves.moves(child)
            if len(after) != 1 or self.net.transitions[after[0][0][-1].transition].kind != "pass":
                break
            if child.get(phase_place(self.player, "declareBlockers"), 0.0) >= 1:
                break  # the opponent blocks here
            chain += after[0][0]
            child = after[0][1]
        return tuple(chain), child

    def chosen_draw(self, marking: Mapping[str, float]) -> bool:
        """Is my next draw mine to choose? Only when I have seen and ordered the whole library
        left (the net's `libSeen:{player}` at least `lib:{player}`). It says nothing of the
        opponent's draws, which are never mine to choose (`_chance`)."""
        left = marking.get(f"lib:{self.player}", 0.0)
        return left > 0 and marking.get(f"libSeen:{self.player}", 0.0) >= left

    def _chance(self, node: Node,
                children: list[tuple[tuple[Step, ...], Node]]) -> list[tuple[tuple[Step, ...], Node]]:
        """The draws waiting that are not mine to choose, when they may go several ways: one
        chance node in their place, its outcomes the draws (each the node it would have been).
        A Step of the first draw leads to it: a draw is no Engine action (the plan skips it).

        The opponent's draws come first, mine once theirs are made. They are never mine to choose,
        whatever I know of my own library, and neither is a dredge of theirs in place of a draw
        (CR 702.52a: its owner's choice). Mine are, only when `chosen_draw` says so.

        A draw that waits is made before any other move of mine (damage divided, a spell): it is
        part of what is resolving, and what it brings is known by then. The few moves that may
        come before it stay beside it (`Mover.beside_a_draw`)."""
        theirs: list[tuple[tuple[Step, ...], Node]] = []
        mine: list[tuple[tuple[Step, ...], Node]] = []
        rest: list[tuple[tuple[Step, ...], Node]] = []
        for steps, child in children:
            t = self.net.transitions[steps[-1].transition]
            if t.side == self.opponent and t.kind in {"draw", "dredge"}:
                theirs.append((steps, child))
            elif t.kind == "draw":
                mine.append((steps, child))
            else:
                rest.append((steps, child))
        draws = theirs or mine
        if draws:
            rest = [(steps, child) for steps, child in rest
                    if self.my_moves.beside_a_draw(self.net.transitions[steps[-1].transition])]
            children = [*rest, *draws]
        ways = {(t.kind, t.card) for t in (self.net.transitions[steps[-1].transition] for steps, _ in draws)}
        if len(ways) < 2 or not theirs and self.chosen_draw(node.marking):
            return [*rest, *draws] if theirs and mine else children
        return [*rest, (draws[0][0], Node(dict(node.marking), mine=False, outcomes=draws))]

    def _unfiltered(self) -> Mover:
        """My moves with nothing left out but what the Engine refused."""
        if self._every_move is None:
            self._every_move = Mover(self.net, self.player, relevant=None, own_turn_moves=True)
            self._every_move.all_payments = False  # (one payment is enough to know a move is legal)
        self._every_move.banned = self.my_moves.banned
        return self._every_move

    def _filtered_out(self, node: Node) -> bool:
        """Whether a node of mine left with no move had a legal move that the search left out:
        a move the relevance filter, `likely_only` or the held-out survival moves dropped, or one
        the partial-order reduction put to sleep. Only the Engine's refused moves (`banned`) and
        moves that change nothing count as no move at all. A root share's moves left to the other
        shares are not left out: the shares' verdicts are put together (`ParallelProver.verdict`)."""
        if node.outcomes is not None or (node is self._root and self.root_part is not None):
            return False
        mover = self._unfiltered()
        here = marking_key(node.marking)
        return any(marking_key(child) != here for _, child in mover.moves(node.marking))

    # -- the opponent's answers

    def responses(self, node: Node, landmarks: Landmarks, their_plan: frozenset[str]) -> list[Transition]:
        """The opponent's responses worth searching at an AND node (the landmark cut, `landmarks.py`)."""
        # the responses that take a landmark or grow a harmful place, or are steps of its plan:
        # read from the indexes of what each response takes and grows, in the choices' order
        touched: set[int] = set()
        for place in landmarks.places:
            touched.update(self._taking.get(place, ()))
        for place in landmarks.harmful:
            touched.update(self._growing.get(place, ()))
        touched.update(self._their_order[tid] for tid in their_plan if tid in self._their_order)
        touched.update(self._their_instant)
        touched.update(self._their_unsure)
        touched.update(self._their_wards)
        if self._against_held and self.net.waiting(node.marking):
            touched.update(self._against_held)
        choices = self.their_moves.choices
        out = []
        for i in sorted(touched):
            t = choices[i]
            if t.kind == "block" and not node.blocks_ok:
                continue
            if t.kind == "attack":
                continue
            out.append(t)
        return out

    def _answered(self, before: Mapping[str, float], child: dict[str, float], after: str) -> Node:
        """The node after an answer of theirs: they may go on, unless it asks me something."""
        child = self._answerable(before, child)
        return Node(child, mine=True) if self.asked(child) else Node(child, mine=False, after=after)

    def their_children(self, node: Node, landmarks: Landmarks, their_plan: frozenset[str], *,
                       group: bool = False) -> list[tuple[tuple[Step, ...], Node]]:
        """The opponent's answers at `node`. `group` (the proof search under `BEST_FIRST`): the
        block declarations best defence first, one position to solve per outcome
        (`grouped_block_sets`); it makes nodes of the proof tree, so the expectimax leaves it off."""
        if any(node.marking.get(p, 0.0) >= 1 for p in self._owed_places):
            # they owe a choice (a sacrifice): every one they may make is an answer, before any other
            # (two that leave the same position are one)
            owed: list[tuple[tuple[Step, ...], Node]] = []
            seen: set[Any] = set()
            for t in self._owed:
                if self.net.enabled(node.marking, t):
                    child = self._answerable(node.marking, self.their_moves.settle(self.net.fire(node.marking, t)))
                    if (key := marking_key(child)) not in seen:
                        seen.add(key)
                        owed.append(((Step(t.id),), Node(child, mine=False, blocks_ok=node.blocks_ok)))
            if owed:
                return owed
        waiting = bool(self.net.waiting(node.marking))
        # they pass: a move of mine waiting on the stack resolves (or fizzles), then it is my turn
        passed = self._answerable(node.marking, self.net.resolve_held(node.marking)) if waiting else dict(node.marking)
        out: list[tuple[tuple[Step, ...], Node]] = [((), Node(passed, mine=True))]
        relevant = [t for t in self.responses(node, landmarks, their_plan) if t.kind != "block"]
        if node.blocks_ok and not waiting:  # no blocks while a move waits on the stack
            seen = {marking_key(node.marking)}
            sets = self.block_sets(node.marking, landmarks)
            node.some_blocks = not self.blocks_complete
            if group:
                out += self.grouped_block_sets(node, sets, seen)
                sets = []
            for steps, child in sets:
                key = marking_key(child)
                if key not in seen:
                    seen.add(key)
                    out.append((steps, Node(child, mine=False)))  # then their other answers, if any
        # two answers that leave the same position (one ability from two sources): one child, the
        # one whose id sorts first (it allows the most answers after it)
        reached: dict[Any, int] = {marking_key(node.marking): -1}
        for steps, child in self.their_moves.moves(node.marking, choices=relevant, forced=False, after=node.after):
            key = marking_key(child)
            at = reached.get(key)
            if at is None:
                reached[key] = len(out)
                out.append((steps, self._answered(node.marking, child, steps[-1].transition)))
            elif at >= 0 and steps[-1].transition < out[at][0][-1].transition:
                out[at] = (steps, self._answered(node.marking, child, steps[-1].transition))
        if node.blocks_ok and self._must_block:
            # every answer here ends the declaration of blockers (no block comes after another
            # answer): one that leaves a block requirement unmet is not a legal declaration
            # (CR 509.1c); if none is left, all are kept (the defender keeps more options)
            legal = [(steps, child) for steps, child in out
                     if all(g.holds(child.marking) for g in self._must_block)]
            out = legal or out
        return out

    def landmarks_at(self, marking: Mapping[str, float]) -> Landmarks:
        result = self.h(marking)
        if result.h == INF:
            return Landmarks()
        return plan_landmarks(self.me, result)

    # -- every reply the net allows (the verification of a proof)

    def missing_replies(self, node: Node) -> tuple[list[tuple[tuple[Step, ...], Node]], str]:
        """The replies the net allows at an opponent's node that are none of its children: every
        enabled response of theirs (no landmark filter, the moves `likely_only` leaves out
        included), in the search's canonical order (`after`: a set of responses in one window is
        fired in id order; two that leave the same position are one, the one whose id sorts
        first), and at the declare-blockers step every block declaration where the search took
        the natural ones only.

        There the cheap blocks come first: each attacker's gang block (every able blocker on it,
        `_gang_blocks`), then the block that stops the most damage (`_stopping_blocks`). Those
        that are no child yet are the pass's only block answers ("partial": the declarations are
        enumerated on the next pass, if the proof still stands). Then every declaration, when
        there are at most `verify_block_sets`; past that they are walked in chunks of that many,
        one chunk per pass (`BlockWalk`), each settled through combat damage
        (`_survives_combat`): the first the opponent survives is the pass's answer ("partial"),
        a chunk with none is "walking" (the next pass walks on). Once every declaration is
        walked and the opponent survives none, every block is answered ("all") when they have no
        reply but blocks here (the walk follows their passes only), else "capped". The state is
        "all" when every reply was generated.

        Under `BEST_FIRST` (`block_order`) the cheap blocks and that walk give way to
        `_best_answers`: the declarations best defence first, one position to solve per outcome.

        Under `STRONGEST` (`reply_order`) the declarations that let the least damage through come
        before either (`_strongest_answers`): those that are no child yet are the pass's only
        block answers ("partial"); the cheap blocks and the walk follow on the next pass."""
        marking = node.marking
        have = {self._key(child) for _, child in node.children or []}
        out: list[tuple[tuple[Step, ...], Node]] = []

        def offer(steps: tuple[Step, ...], child: Node) -> None:
            key = self._key(child)
            if key not in have:
                have.add(key)
                out.append((steps, child))

        mover = self._reply_mover()
        choices = [t for t in mover.choices if t.kind not in {"block", "attack"}]
        reached: dict[Any, tuple[tuple[Step, ...], dict[str, float]]] = {}
        for steps, child in mover.moves(marking, choices=choices, forced=False, after=node.after):
            key = marking_key(child)
            known = reached.get(key)
            if known is None or steps[-1].transition < known[0][-1].transition:
                reached[key] = (steps, child)
        here = marking_key(marking)
        reached.pop(here, None)
        state = "all"
        walk_blocks = node.blocks_ok and node.some_blocks and not self.net.waiting(marking)
        if walk_blocks and self.reply_order == STRONGEST:
            for blocks, reply in self._strongest_answers(node, here, self.strongest_replies)[0]:
                offer(blocks, reply)
        if out:
            state = "partial"
        elif walk_blocks and self.block_order == BEST_FIRST:
            # best defence first, one position to solve per outcome (`block_order.py`)
            self._walk_began = time.perf_counter()
            state = self._best_answers(node, here, offer)
            self.walk_spent += time.perf_counter() - self._walk_began
        elif walk_blocks:
            cheap = self._gang_blocks(marking)
            stopping = self._stopping_blocks(marking)
            if stopping is not None:
                cheap.append(stopping)
            for steps, child in cheap:
                if marking_key(child) != here:
                    offer(steps, Node(child, mine=False))
            if out:
                state = "partial"
            else:
                self._walk_began = time.perf_counter()
                state = self._block_answers(node, here, have, offer, bool(reached))
                self.walk_spent += time.perf_counter() - self._walk_began
        for steps, child in reached.values():
            offer(steps, self._answered(node.marking, child, steps[-1].transition))
        return out, state

    # -- partial-order reduction of my moves (`reduce`)

    def _action(self, steps: Sequence[Step]) -> str | None:
        """A move's action: its first step that is no mana ability (a draw has none; a loop step
        is its own)."""
        return next((s.transition for s in steps if s.transition.startswith(LOOP)
                     or self.net.transitions[s.transition].kind != "mana"), None)

    def _arcs(self, steps: Sequence[Step]) -> tuple[frozenset[str], frozenset[str]]:
        """The places a move changes and the places it reads (guards and weights too), over its
        steps (mana included: a generic cost changes every mana place of its side)."""
        changed: set[str] = set()
        read: set[str] = set()
        for step in steps:
            done = self._step_arcs.get(step.transition)
            if done is None:
                t = self.net.transitions[step.transition]
                # every instant-speed move ends the attacks left (`attacks_declared_first`): a place
                # only the declare-attackers step fills, so the moves stay independent of each other
                # here; `_commute` plays both orders, which catches an attack after such a move
                resets = {p for p in t.resets if t.kind == "pass" or not p.startswith("attacks:")}
                w = {p for p, _ in [*t.inputs, *t.outputs]} | resets | {p for pair in t.transfers for p in pair}
                r = {p for p, _ in t.reads} | {g.place for g in t.guards}
                for _, weight in [*t.inputs, *t.reads, *t.outputs]:
                    r |= expr_places(weight)
                for g in t.guards:
                    r |= expr_places(g.rhs)
                if t.generic is not None:
                    side = t.generic[0]
                    w |= {p for p in self.net.places if p == f"mana:{side}" or p.startswith(f"mana:{side}:")}
                    r |= expr_places(t.generic[1])
                done = self._step_arcs[step.transition] = (frozenset(w), frozenset(r))
            changed |= done[0]
            read |= done[1]
        return frozenset(changed), frozenset(read)

    def _independent(self, a: Sequence[Step], b: Sequence[Step]) -> bool:
        wa, ra = self._arcs(a)
        wb, rb = self._arcs(b)
        return not (wa & (wb | rb)) and not (wb & ra)

    def _commute(self, marking: Mapping[str, float], a: Sequence[Step], b: Sequence[Step]) -> bool:
        """Independent, and either order is legal here and reaches the same settled position."""
        if not self._independent(a, b):
            return False

        def play(start: Mapping[str, float], *moves: Sequence[Step]) -> dict[str, float] | None:
            current = dict(start)
            for move in moves:
                for step in move:
                    for _ in range(step.times):
                        t = self.net.transitions[step.transition]
                        if not self.net.enabled(current, t):
                            return None
                        current = self.net.fire(current, t)
                current = self.my_moves.settle(current)
            return current

        ab, ba = play(marking, a, b), play(marking, b, a)
        return ab is not None and ba is not None and marking_key(ab) == marking_key(ba)

    def _asleep(self, node: Node,
                children: list[tuple[tuple[Step, ...], Node]]) -> list[tuple[tuple[Step, ...], Node]]:
        """My moves at `node` without its sleeping ones; each kept move's child sleeps on the
        moves tried before it here, and the ones sleeping here, that commute with it."""
        moves = {self._action(steps): steps for steps, _ in children}
        kept = [(steps, child) for steps, child in children if self._action(steps) not in node.sleep]
        self.slept += len(children) - len(kept)
        earlier: list[tuple[str, tuple[Step, ...]]] = [(a, moves[a]) for a in sorted(node.sleep) if a in moves]
        for steps, child in kept:
            action = self._action(steps)
            if action is None or child.outcomes is not None:
                continue
            child.sleep = frozenset(a for a, other in earlier if self._commute(node.marking, other, steps))
            earlier.append((action, steps))
        return kept

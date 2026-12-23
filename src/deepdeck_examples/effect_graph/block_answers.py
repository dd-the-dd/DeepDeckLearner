"""The defender's block declarations: the ones the search answers, and the ones a proof is checked against.

Owns `BlockAnswers`, the layer of `AndOrSearch` for the declare-blockers step: every set of
blocks the net allows while there are few (`block_sets`, counted on the blocks' own places
before any is settled), the natural ones past the cap, and for the verification of a proof the
cheap blocks (`_gang_blocks`, `_stopping_blocks`) and the walk through every declaration in
chunks (`_block_answers`, `BlockWalk`). `block_parts` reads a block transition's attacker and
blockers from its arcs.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from .landmarks import Landmarks, expr_places
from .petri import Transition, phase_place
from .proof_table import ProofTable
from .proof_tree import BestWalk, BlockWalk, Node
from .search import Step, marking_key

BLOCK_CACHE = 50000
"""Block declarations kept per search, on the blocks' own places (`AndOrSearch._block_declarations`;
a full cache is cleared)."""
WALK_CHECK = 16
"""Block declarations walked between two looks at the walk's clock."""
COMBAT_PASSES = 16
"""Passes a block declaration is followed through to the end of combat (`AndOrSearch._survives_combat`)."""


def block_parts(t: Transition) -> tuple[str, str, str, tuple[str, ...]]:
    """(attacker's side, attacker kind, blockers' side, blocker kinds, one per creature) of a
    block transition, read from its arcs: the attacker it takes (`atk:`, or the block a helper
    joins, `blockedKind:`), the blockers it takes from the battlefield. A kind's name may hold a
    colon (`stolen:<card>`) or a `+` (a derived kind), so the id is not parsed."""
    attacker = next((place for place, _ in t.inputs if place.startswith("atk:")), None) or \
        next((place for place, _ in t.reads if place.startswith("blockedKind:")), "")
    _, p, a = (attacker.split(":", 2) + ["", ""])[:3]
    q, names = "", []
    for place, weight in t.inputs:
        if place.startswith("bf:"):
            _, q, b = place.split(":", 2)
            names += [b] * int(weight.constant() or 1)
    return p, a, q, tuple(names)


class BlockAnswers(ProofTable):
    """The block declarations at an opponent's node, for the search and for the verification."""

    # -- the declarations the search answers

    def block_sets(self, marking: Mapping[str, float],
                   landmarks: Landmarks) -> list[tuple[tuple[Step, ...], dict[str, float]]]:
        """The defender's block declarations, each one response (a set of blocks is one choice):
        every assignment of the net's blocks (`_every_block_set`), unless there are more than
        `max_block_sets`; then the natural answers to a lethal attack (`_natural_block_sets`), and
        `blocks_complete` is False: a proof through this node does not cover every block."""
        blocks = self._blocks
        self.blocks_complete = True
        if not blocks:
            return []
        every = self._every_block_set(marking, blocks)
        if every is not None:
            return every
        self.blocks_complete = False
        return self._natural_block_sets(marking, landmarks, [t for t in blocks if "#help" not in t.id])

    def _every_block_set(self, marking: Mapping[str, float], blocks: Sequence[Transition], *,
                         limit: int | None = None) -> list[tuple[tuple[Step, ...], dict[str, float]]] | None:
        """Every set of blocks the net allows, each set once: blocks commute, so a set is the
        multiset of its block transitions, fired in the transitions' order (a helper joining a
        block after the blocks). Blockers of one kind are one place: two of them blocking one
        attacker kind are one transition fired twice, never two orders of two creatures
        (symmetry). Sets that leave the same position are one answer. None past `limit`
        positions (`max_block_sets` by default).

        Counted before built: the declarations are enumerated first on the places the blocks
        read and write alone (`_block_declarations`, small markings, nothing settled, cached per
        such part), and past `limit` distinct ones the answer is None before any is settled.
        Only under the cap is each declaration put back into the whole marking and settled, in
        the same order, so the list is the one the whole-marking enumeration gave. The count is
        of positions before settling: where settling makes two of them one position, the cap may
        trip a little earlier than on settled positions, never later (past the cap on settled
        positions is past it here)."""
        cap = self.max_block_sets if limit is None else limit
        places = self._block_places_of(blocks)
        part: dict[str, float] = {}
        for p in places:
            v = marking.get(p, 0.0)
            if v != 0.0:
                part[p] = v
        declared = self._block_declarations(part, blocks, cap)
        if declared is None:
            return None
        rest = {p: v for p, v in marking.items() if v != 0.0 and p not in places}
        out: list[tuple[tuple[Step, ...], dict[str, float]]] = []
        seen: set[Any] = set()
        for chosen, after in declared:
            whole = dict(rest)
            whole.update(after)
            settled = self.their_moves.settle(whole)
            key = marking_key(settled)
            if key not in seen:
                seen.add(key)
                out.append((chosen, settled))
        return out

    def _block_places_of(self, blocks: Sequence[Transition]) -> frozenset[str]:
        """Every place a block reads or writes: its arcs, guards, weights, resets, transfers, its
        firing count and, for a cost's generic part, its side's mana. `enabled` and `fire` of a
        block look at these alone, so a declaration enumerated on them is the one enumerated on
        the whole marking (computed once)."""
        done = self._block_places
        if done is not None:
            return done
        places: set[str] = set()
        for t in blocks:
            for p, w in (*t.inputs, *t.reads, *t.outputs):
                places.add(p)
                places |= expr_places(w)
            for g in t.guards:
                places.add(g.place)
                places |= expr_places(g.rhs)
            places.update(t.resets)
            for a, b in t.transfers:
                places.add(a)
                places.add(b)
            if t.max_fires is not None:
                places.add(f"fired:{t.id}")
            if t.generic is not None:
                side = t.generic[0]
                places |= {p for p in self.net.places if p == f"mana:{side}" or p.startswith(f"mana:{side}:")}
                places |= expr_places(t.generic[1])
        done = self._block_places = frozenset(places)
        return done

    def _block_declarations(self, part: dict[str, float], blocks: Sequence[Transition],
                            cap: int) -> list[tuple[tuple[Step, ...], dict[str, float]]] | None:
        """The distinct block declarations from `part` (the marking on `_block_places_of`), each
        with its part after the blocks, in the enumeration's order (depth first, blocks in the
        transitions' order, a helper after the blocks); None as soon as there are more than `cap`
        of them. Cached per part and cap (`BLOCK_CACHE` declarations kept)."""
        cache_key = (marking_key(part), cap)
        if cache_key in self._declared:
            self.block_declarations = 0
            return self._declared[cache_key]
        order = self._able_blocks(blocks, part)
        out: list[tuple[tuple[Step, ...], dict[str, float]]] = []
        seen: set[Any] = set()
        over = False
        stack: list[tuple[dict[str, float], int, tuple[Step, ...]]] = [(dict(part), 0, ())]
        while stack and not over:
            current, first, steps = stack.pop()
            for j in range(first, len(order)):
                t = order[j]
                if not self.net.enabled(current, t):
                    continue
                child = self.net.fire(current, t)
                chosen = (*steps, Step(t.id))
                key = marking_key(child)
                if key not in seen:
                    seen.add(key)
                    out.append((chosen, child))
                    if len(out) > cap:
                        over = True
                        break
                stack.append((child, j, chosen))
        self.block_declarations = len(out)
        result = None if over else out
        if self._declared_size + len(out) > BLOCK_CACHE:
            self._declared.clear()
            self._declared_size = 0
        self._declared[cache_key] = result
        self._declared_size += 1 if result is None else len(out)
        return result

    def _able_blocks(self, blocks: Sequence[Transition], marking: Mapping[str, float]) -> list[Transition]:
        """The blocks of `blocks` that `marking` may enable, in the enumeration's order (by id, a
        helper joining a block after the blocks): those whose needed places hold tokens. A block
        takes or reads places the position holds, or that another block writes (the attacker a
        helper joins); blocks only use up the rest, so no other block becomes enabled. Each
        block's needed places that no block writes are computed once (`_block_needs`)."""
        needs = self._block_needs
        if needs is None:
            made = {p for t in blocks for p, _ in t.outputs}
            needs = self._block_needs = {
                t.id: frozenset(p for p, w in (*t.inputs, *t.reads) if (w.constant() or 0.0) > 0 and p not in made)
                for t in blocks}
        held = {p for p, v in marking.items() if v > 0}
        return sorted((t for t in blocks if needs[t.id] <= held), key=lambda t: ("#help" in t.id, t.id))

    def _natural_block_sets(self, marking: Mapping[str, float], landmarks: Landmarks,
                            blocks: Sequence[Transition]) -> list[tuple[tuple[Step, ...], dict[str, float]]]:
        """Every blocker on the biggest attacker it can stop (greedy, chump blocks included); the
        same without chump blocks (a blocker that neither survives nor kills stays home); and for
        each attacking kind my plan uses (a landmark), that kind blocked by its best blocker alone."""
        out: list[tuple[tuple[Step, ...], dict[str, float]]] = []
        for chump in (True, False):
            current = dict(marking)
            steps: list[Step] = []
            for _ in range(64):
                options = [t for t in blocks if self.net.enabled(current, t)
                           and (chump or self._block_trade(t) > 0)]
                if not options:
                    break
                t = max(options, key=lambda t: (self._attacker_power(current, t), self._block_trade(t), t.id))
                current = self.net.fire(current, t)
                steps.append(Step(t.id))
            if steps:
                out.append((tuple(steps), self.their_moves.settle(current)))
        attackers = sorted({a for p, a, _, _ in map(block_parts, blocks) if f"atk:{p}:{a}" in landmarks.places})
        for a in attackers:
            options = [t for t in blocks if block_parts(t)[1] == a and self.net.enabled(marking, t)]
            if options:
                t = max(options, key=lambda t: (self._block_trade(t), t.id))
                out.append(((Step(t.id),), self.their_moves.settle(self.net.fire(marking, t))))
        return out

    def _attacker_power(self, marking: Mapping[str, float], t: Transition) -> float:
        kind = block_parts(t)[1]
        info = self.net.kinds.get((self.player, kind), {})
        return float(info.get("power", 0.0)) + marking.get(f"anthem:{self.player}", 0.0) \
            + marking.get(f"boost:{self.player}:{kind}", 0.0) + marking.get(f"boostEot:{self.player}:{kind}", 0.0)

    def _block_trade(self, t: Transition) -> int:
        """2 when the blockers kill the attacker and one survives, 1 when either, 0 for a chump."""
        p, a, q, names = block_parts(t)
        attacker = self.net.kinds.get((p, a), {})
        blockers = [self.net.kinds.get((q, b), {}) for b in names]
        power = sum(float(b.get("power", 0.0)) for b in blockers)
        kills = power >= float(attacker.get("toughness", 1.0)) or any("deathtouch" in b.get("keywords", ()) for b in blockers)
        survives = any(float(b.get("toughness", 1.0)) > float(attacker.get("power", 0.0)) for b in blockers) \
            and "deathtouch" not in attacker.get("keywords", ())
        return int(kills) + int(survives)

    # -- the declarations a proof is checked against (`missing_replies`)

    def _walk_over(self) -> bool:
        """Whether the block walk is past its time budget (`walk_budget`, `verify_walk_share`)."""
        return self.walk_spent + (time.perf_counter() - self._walk_began) >= self._walk_limit

    def _block_answers(self, node: Node, here: Any, have: set[Any],
                       offer: Callable[[tuple[Step, ...], Node], None]) -> str:
        """`missing_replies` at a node where no cheap block is new: every block declaration
        when there are at most `verify_block_sets`, else the next chunk of the walk
        (`_walk_blocks`). Returns the state."""
        walk = self._walks.get(id(node))
        if walk is None or walk.node is not node:
            # the first pass: every declaration when there are at most the cap
            walk = self._walks[id(node)] = self._block_walk(node)
            first: list[tuple[tuple[Step, ...], dict[str, float]]] = []
            while len(first) <= self.verify_block_sets:  # (bounded: no clock here)
                found = self._next_block_set(walk)
                if found is None:
                    walk.finished = True
                    break
                first.append(found)
            if walk.finished:
                for steps, child in first:
                    if marking_key(child) != here:
                        offer(steps, Node(child, mine=False))
            else:
                walk.ready.extendleft(reversed(first))
        if not walk.finished or walk.walked:
            return self._walk_blocks(walk, here, have, offer)
        return "all"

    def _walk_blocks(self, walk: BlockWalk, here: Any, have: set[Any],
                     offer: Callable[[tuple[Step, ...], Node], None]) -> str:
        """One chunk (`verify_block_sets`) of `walk` through its node's block declarations
        (`missing_replies`): each declaration that is no child is settled through combat damage;
        the first the opponent survives is offered and ends the chunk ("partial"). "walking"
        when the chunk found none and more are left; once all are walked, "all" (every block
        loses them), after those that only lose if they pass (`_unsure_replies`). Past the walk's
        time budget (`verify_walk_share`, `walk_budget`) the walk stops: "capped" (`walk_capped`),
        the proof stays unverified; the walk is kept, a later `prove` with more time goes on."""
        if walk.finished:
            return self._unsure_replies(walk, have, offer)
        for i in range(max(1, self.verify_block_sets)):
            if i % WALK_CHECK == 0 and self._walk_over():
                self.walk_capped = True
                return "capped"
            found = self._next_block_set(walk)
            if found is None:
                walk.finished = True
                return self._unsure_replies(walk, have, offer)
            steps, child = found
            walk.walked += 1
            self.walked += 1
            key = marking_key(child)
            if key == here:
                continue
            candidate = Node(child, mine=False)
            if self._key(candidate) in have:
                continue  # a child already: the search answers it
            if self._survives_combat(child):
                offer(steps, candidate)
                return "partial"
            if not self._combat_outcome(child)[2]:
                walk.unsure.append(steps)
        return "walking"

    def _combat_outcome(self, marking: Mapping[str, float]) -> tuple[dict[str, float], tuple[Step, ...], bool]:
        """A declaration played out while both sides pass (`BlockOrder._combat_outcome`)."""
        raise NotImplementedError

    def _unsure_replies(self, walk: BlockWalk | BestWalk, have: set[Any],
                        offer: Callable[[tuple[Step, ...], Node], None]) -> str:
        """The walk's end: the declarations I win if they only pass, while they have another reply on the
        way (`walk.unsure`), become ordinary replies the search must answer. They come last, a few at a
        time and twice as many each time, so that a proof one of the first beats is not charged for all
        of them. "partial" while some were given, "all" once none is left."""
        given = 0
        while walk.unsure and given < walk.batch:
            steps = walk.unsure.popleft()
            current = dict(walk.node.marking)
            for step in steps:
                for _ in range(step.times):
                    current = self.net.fire(current, step.transition)
            reply = Node(self.net.settle(current), mine=False)
            if self._key(reply) not in have:
                offer(steps, reply)
                given += 1
        self.block_unsure += given
        walk.batch *= 2
        return "partial" if given else "all"

    def _block_walk(self, node: Node) -> BlockWalk:
        """A walk through the block declarations at `node`, in `_every_block_set`'s order."""
        return BlockWalk(node, self._able_blocks(self._blocks, node.marking))

    def _next_block_set(self, walk: BlockWalk) -> tuple[tuple[Step, ...], dict[str, float]] | None:
        """The walk's next block declaration (settled, as `_every_block_set` gives it), None once
        every one was given."""
        while not walk.ready and walk.stack:
            current, first, steps = walk.stack.pop()
            for j in range(first, len(walk.order)):
                t = walk.order[j]
                if not self.net.enabled(current, t):
                    continue
                child = self.net.fire(current, t)
                chosen = (*steps, Step(t.id))
                settled = self.net.settle(child)
                key = marking_key(settled)
                if key not in walk.seen:
                    walk.seen.add(key)
                    walk.ready.append((chosen, settled))
                walk.stack.append((child, j, chosen))
        if not walk.ready:
            return None
        return walk.ready.popleft()

    def _survives_combat(self, marking: Mapping[str, float]) -> bool:
        """Whether the opponent is still in the game at the end of combat when, from a block
        declaration, both sides only pass (a draw waiting is made first): combat damage, deaths
        and losses settle on the way. A step with no pass (a choice of mine left to make) counts
        as survived, and so does a draw that may give different cards: the search answers each."""
        current: Mapping[str, float] = marking
        end = phase_place(self.player, "endCombat")
        for _ in range(COMBAT_PASSES):
            if self.terminal(current, horizon=False) == "win":
                return self.unsure_of(current) is not None or bool(self.unsure_answer(marking) or self.unsure_answer(current))
            if current.get(end, 0.0) >= 1 or not self.my_turn(current):
                return True
            ready = self.net.enabled_transitions(current)
            draws = [t for t in ready if t.kind == "draw"]
            if len({(t.side, t.card) for t in draws}) > 1:
                return True
            step = next(iter(draws), None) or next((t for t in ready if t.kind == "pass"), None)
            if step is None:
                return True
            current = self.net.settle(self.net.fire(current, step))
        return self.terminal(current, horizon=False) != "win" or \
            self.unsure_of(current) is not None or bool(self.unsure_answer(marking) or self.unsure_answer(current))

    def _gang_blocks(self, marking: Mapping[str, float]) -> list[tuple[tuple[Step, ...], dict[str, float]]]:
        """For each attacking kind, every able blocker on it: its blocks fired while one is
        enabled (a helper joining after the blocks), settled. A lone attacker that only many
        blockers stop (a trampler, a big creature) is answered this way."""
        if not self._attacked:
            self._attacked = {t.id: block_parts(t)[1] for t in self._blocks}
        order = sorted(self._blocks, key=lambda t: ("#help" in t.id, t.id))
        out: list[tuple[tuple[Step, ...], dict[str, float]]] = []
        for kind in sorted({self._attacked[t.id] for t in order}):
            mine = [t for t in order if self._attacked[t.id] == kind]
            current = dict(marking)
            steps: list[Step] = []
            for _ in range(64):
                t = next((t for t in mine if self.net.enabled(current, t)), None)
                if t is None:
                    break
                current = self.net.fire(current, t)
                steps.append(Step(t.id))
            if steps:
                out.append((tuple(steps), self.their_moves.settle(current)))
        return out

    def _stopping_blocks(self, marking: Mapping[str, float]) -> tuple[tuple[Step, ...], dict[str, float]] | None:
        """A block declaration that stops much of the damage to the defender, read from the net:
        each block is worth the damage its attacker deals the defender unblocked (its `hit`
        transitions) minus what still goes through blocked (its pair's strikes: trample), at the
        current marking; the best block is declared while one stops something (greedy, so the
        most damage is not guaranteed). Evasion and menace are the net's: a block a flier's
        blockers cannot make has no transition, a menace attacker's blocks take two blockers.
        None when no block stops damage."""
        current = dict(marking)
        steps: list[Step] = []
        for _ in range(64):
            best: tuple[tuple[float, int, str], Transition] | None = None
            for t in self._blocks:
                if "#help" in t.id or not self.net.enabled(current, t):
                    continue
                stopped = self._stopped(current, t)
                if stopped <= 0:
                    continue
                rank = (stopped, -len(block_parts(t)[3]), t.id)
                if best is None or rank > best[0]:
                    best = (rank, t)
            if best is None:
                break
            current = self.net.fire(current, best[1])
            steps.append(Step(best[1].id))
        if not steps:
            return None
        return tuple(steps), self.their_moves.settle(current)

    def _stopped(self, marking: Mapping[str, float], t: Transition) -> float:
        """The damage to the defender block `t` stops at `marking` (`_stopping_blocks`)."""
        hits, strikes = self._stop_arcs(t)
        hurt = {f"lifeLost:{t.side}", f"poison:{t.side}"}
        unblocked = sum(w.value(marking) for h in hits for place, w in h.outputs if place in hurt)
        through = sum(w.value(marking) for s in strikes for place, w in s.outputs if place in hurt)
        return unblocked - through

    def _stop_arcs(self, t: Transition) -> tuple[list[Transition], list[Transition]]:
        """Block `t`'s attacker's hits (the transitions taking its `atk:` or `struck:` token) and
        the strikes of the pair `t` makes (they read its `pair:` place)."""
        done = self._stops.get(t.id)
        if done is not None:
            return done
        attacker = next((place for place, _ in t.inputs if place.startswith("atk:")), None)
        pairs = {place for place, _ in t.outputs if place.startswith("pair:")}
        hits: list[Transition] = []
        strikes: list[Transition] = []
        if attacker is not None:
            struck = "struck:" + attacker[4:]
            for other in self.net.transitions.values():
                if other.kind == "hit" and any(place in {attacker, struck} for place, _ in other.inputs):
                    hits.append(other)
                elif other.kind == "strike" and any(place in pairs for place, _ in other.reads):
                    strikes.append(other)
        done = self._stops[t.id] = (hits, strikes)
        return done

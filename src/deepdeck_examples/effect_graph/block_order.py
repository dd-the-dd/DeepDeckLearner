"""The defender's block declarations best defence first, one reply per outcome (`BEST_FIRST`).

Owns `BlockOrder`, the layer of `AndOrSearch` between the block declarations (`block_answers.py`)
and the children of a position (`children.py`). It is used only when `SearchState.block_order`
is `BEST_FIRST`; under `DECLARED` (the default) nothing here runs but `_only_pass` and `_combat_outcome`.

**What a block is worth.** Nothing here knows a combat rule. A declaration is played out on the
net: from the position it leaves, I pass until combat ends (`_combat_outcome`: the net deals the
damage, kills and settles), and the defender's value of the declaration is read from the marking
that is left (`block_value`): alive or not first, then the evaluator's P(win) when one is given
(`block_evaluator`, the race between the two clocks), then the creatures I lost less the ones
they lost, then the damage they took. That a flier must be chumped to survive, that an attacker
too many gets through, that nobody puts every blocker on a 1/1 all come out of that order.

**Best first.** Where the declarations are few (the search's `max_block_sets`, the
verification's `verify_block_sets`) each is played out and they are sorted by that value. Where
they are many, playing each out before the first is looked at is the cost this module exists to
avoid, so they are generated lazily, in decreasing order of a cheap score that adds up over the
blocks of a declaration (`_block_gain`: the damage a block stops, read from its attacker's `hit`
and `strike` arcs, and whether the blockers kill or survive, read from the kinds): a best-first
branch and bound over the enumeration's own tree (`_next_best_block_set`), whose bound is the
best gains the blockers left could still add (`_gain_bound`). The score only orders: every
declaration the net allows is given once, sooner or later, exactly those of `_every_block_set`.

**One reply per outcome.** Two declarations that leave exactly the same marking as combat ends
are one position from there on. A declaration D is answered without a search of its own in two
cases, both checked on the net, never assumed:

- *I win by passing*: from D, I pass and the game is won before combat ends, the pass being the
  opponent's only reply at each of its windows on the way (`_only_pass`, the verification's own
  reply generator, at D and after each of my passes). That is a winning strategy against every
  reply after D: D needs no node.
- *Same outcome*: from D, I pass to the end of combat, again with the pass as the opponent's only
  reply at each window, and reach the marking E. D's reply is then a node of mine at D's own
  position with one move, those passes, to the node of E (`_through`). The node of E is shared by
  every declaration that reaches E (the transposition table): the search solves E once. If E is
  proven, each of them is: I pass, they can only pass, E is won. If E is disproven nothing
  follows for D (I may have a better move than passing), so that node is marked `held`: the
  search then expands it again with every move of mine (`AndOrSearch._update`), as it does for a
  node whose greedy payments lost. A disproof never comes from the grouping.

Combat damage is not the declaration's immediate successor (my priority, the first-strike step,
each side's windows come between), and the combat's own places (`pair:`, `owedA:`, `firstB:` ...)
differ between two declarations until the pass out of the end-of-combat step resets them and
sends the blockers home (`combat_pass_arcs`). So the grouping point is the marking right after
that pass: the earliest one where two declarations can be equal, reached only through positions
where neither side had a choice the argument above leaves out. The key is the exact marking (`marking_key`), nothing coarser: a declaration is never
dropped or merged because it looks worse. Whenever a condition fails (the opponent has a reply
on the way, a draw comes, I have no pass, combat does not end within `COMBAT_PASSES`), the
declaration is an ordinary reply of the tree, as under `DECLARED`.

**Guaranteed damage.** `guaranteed_damage` is the least damage the defender takes over every
declaration, each played out the same way (`all_out_attack` first declares every attacker): what
an attack deals whatever they block. Extra attackers, an evasion surplus, menace and trample
over the blockers' toughness are the net's arithmetic, not this module's.
"""

from __future__ import annotations

import heapq
import math
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from .block_answers import COMBAT_PASSES, WALK_CHECK, BlockAnswers
from .petri import Transition, phase_place
from .proof_tree import COVERED_SHOWN, BestWalk, Node
from .search import MAX_BATCH, Step, marking_key

WON = 0
"""A declaration's outcome (`BlockOrder._block_outcome`): I win by passing, the pass being the
opponent's only reply on the way."""
WON_UNSURE = 1
"""I win by passing if the opponent only passes, but it has another reply on the way."""
GROUPED = 2
"""Passing leads to the end of combat with no other reply of theirs on the way: its marking there
is the declaration's class."""
PLAIN = 3
"""No outcome can be read: an ordinary reply."""
HELPER_COST = 0.01
"""What a creature joining a block already made costs in `BlockOrder._block_gain`'s score: less
than any damage stopped, so a gang block comes after the same blocks without it."""

BlockValue = tuple[float, float, float, float]
"""A declaration's value to the defender (`BlockOrder.block_value`), compared in this order: alive
as combat ends (1 or 0), one minus my P(win) (0 with no evaluator), my creatures lost less
theirs, minus the damage they took (life gained taken off)."""


class BlockOrder(BlockAnswers):
    """The block declarations at an opponent's node best defence first, grouped by outcome."""

    # -- a declaration played out to the end of combat

    def _only_pass(self, marking: Mapping[str, float]) -> bool:
        """At an opponent's window after a move of mine: is the pass their only reply? No choice
        they owe, and no response (`missing_replies`' generator, nothing left out) that changes
        the position."""
        if any(marking.get(p, 0.0) >= 1 for p in self._owed_places):
            return False
        mover = self._reply_mover()
        if self._reply_choices is None:
            self._reply_choices = [t for t in mover.choices if t.kind not in {"block", "attack"}]
        # the moves whose anchor holds tokens: every other one lacks a token it needs
        ready = {t.id for t in mover.candidates(marking, forced=False)}
        choices = [t for t in self._reply_choices if t.id in ready]
        if not choices:
            return True
        here = marking_key(marking)
        return all(marking_key(child) == here
                   for _, child in mover.moves(marking, choices=choices, forced=False))

    def _combat_outcome(self, marking: Mapping[str, float]) -> tuple[dict[str, float], tuple[Step, ...], bool]:
        """From a block declaration, both sides only pass until combat is over or the game is (a
        draw waiting is made first), as `_survives_combat` plays it and one pass further, out
        of the end-of-combat step (that pass drops the combat's own places): (the marking
        reached, the steps taken, quiet). Quiet: every step was a pass of mine, nothing waited
        on the stack, and before each of them the pass was the opponent's only reply
        (`_only_pass`); and the walk ended by itself (the game over, or combat), not for want of
        a pass or of passes (`COMBAT_PASSES`). Only a quiet outcome answers a declaration without
        a search (the module's docstring)."""
        current = dict(marking)
        passes: list[Step] = []
        quiet = True
        done = False
        end = phase_place(self.player, "endCombat")
        for _ in range(COMBAT_PASSES):
            if self.terminal(current, horizon=False) is not None:
                done = True
                break
            if not self.my_turn(current):
                done = True
                break
            ending = current.get(end, 0.0) >= 1
            ready = self.net.enabled_transitions(current)
            step = next((t for t in ready if t.kind == "draw"), None) or \
                next((t for t in ready if t.kind == "pass"), None)
            if step is None:
                break
            if quiet and (step.kind != "pass" or step.side != self.player or bool(self.net.waiting(current))
                          or not self._only_pass(current)):
                quiet = False
            current = self.net.settle(self.net.fire(current, step))
            passes.append(Step(step.id))
            if ending:
                done = True  # the pass out of the end-of-combat step: combat is over
                break
        if not done:
            quiet = False  # out of passes, or no pass to make: the last marking, never as quiet
        return current, tuple(passes), quiet

    def _block_outcome(self, marking: Mapping[str, float]) -> tuple[int, dict[str, float], tuple[Step, ...]]:
        """(`WON`, `WON_UNSURE`, `GROUPED` or `PLAIN`; the marking once combat is over; my passes to
        it) for the declaration that left `marking`."""
        end, passes, quiet = self._combat_outcome(marking)
        over = self.terminal(end, horizon=False)
        if over == "win" and self.unsure_of(end) is None and not self.unsure_answer(end) and \
                (quiet or not self.unsure_answer(marking)):
            return (WON if quiet else WON_UNSURE), end, passes
        if quiet and over is None and passes and self.my_turn(end):
            return GROUPED, end, passes
        return PLAIN, end, passes

    def _hurt(self, marking: Mapping[str, float]) -> float:
        """The damage the opponent has taken: the life it lost and its poison counters."""
        return marking.get(f"lifeLost:{self.opponent}", 0.0) + marking.get(f"poison:{self.opponent}", 0.0)

    def block_value(self, before: Mapping[str, float], after: Mapping[str, float]) -> BlockValue:
        """What a declaration is worth to the defender (`BlockValue`): `before` the position the
        blocks are declared in, `after` the marking once combat is over (`_combat_outcome`). Read from
        the two markings alone; `block_evaluator`, when set, gives my P(win) after it."""
        if self.terminal(after, horizon=False) == "win":
            return (0.0, 0.0, 0.0, 0.0)
        me, them = self.player, self.opponent
        gained = after.get(f"lifeGained:{them}", 0.0) - before.get(f"lifeGained:{them}", 0.0)
        hurt = self._hurt(after) - self._hurt(before) - gained
        killed = before.get(f"creatures:{me}", 0.0) - after.get(f"creatures:{me}", 0.0)
        lost = before.get(f"creatures:{them}", 0.0) - after.get(f"creatures:{them}", 0.0)
        evaluator = self.block_evaluator
        theirs = 0.0 if evaluator is None else 1.0 - evaluator(after, before)
        return (1.0, theirs, killed - lost, -hurt)

    # -- one reply per outcome

    def _through(self, marking: Mapping[str, float], passes: tuple[Step, ...],
                 end: dict[str, float]) -> Node | None:
        """The reply for a declaration whose outcome is `GROUPED`: my node at the declaration's
        own position (the pass is the opponent's only reply there), with one move, my `passes`,
        to the node of `end` (the table's, shared by every declaration that reaches it). It is
        `held`: should `end` be disproven, the search expands it again with every move of mine.
        A position the tree already holds is returned as it is. None when there is no such
        node to make (`end` already disproven, or its hash is another position's): the caller
        makes an ordinary reply."""
        node = Node(dict(marking), mine=True)
        known = self._table.get(self._key(node))
        if known is not None:
            return known if self._same(known, node) else None
        node.children = []
        self._attach(node, passes, Node(end, mine=False), self._horizon)
        child = node.children[0][1]
        if child.disproven:
            child.parents.remove(node)
            return None
        node.evaluated = True
        node.held = True
        node.pn, node.dn = child.pn, child.dn  # an OR node with one child
        return node

    def _block_reply(self, marking: Mapping[str, float], kind: int, end: dict[str, float],
                     passes: tuple[Step, ...], classes: set[Any]) -> tuple[Node, bool]:
        """The tree's reply for a declaration I do not win by passing, and whether it brings the
        search a new position to solve: the first declaration of an outcome does (`classes`: the
        outcomes already brought at this node), the others share its position; a declaration
        with no outcome is an ordinary reply."""
        if kind == GROUPED:
            node = self._through(marking, passes, end)
            if node is not None:
                key = marking_key(end)
                new = key not in classes
                classes.add(key)
                if new:
                    self.block_classes += 1
                else:
                    self.block_covered += 1
                return node, new
        self.block_classes += 1
        return Node(dict(marking), mine=False), True

    def _credit(self, node: Node, steps: tuple[Step, ...], passes: tuple[Step, ...]) -> None:
        """Count a declaration at `node` that I win by passing: answered without a child, and
        kept on the node (the first `COVERED_SHOWN`, each once) for the proof's listed responses."""
        self.block_covered += 1
        if node.covered is None:
            node.covered = []
        entry = (steps, passes)
        if len(node.covered) < COVERED_SHOWN and entry in node.covered:
            return  # the search left it out, the verification's walk meets it again
        node.covered_count += 1
        if len(node.covered) < COVERED_SHOWN:
            node.covered.append(entry)

    def grouped_block_sets(self, node: Node,
                           sets: Sequence[tuple[tuple[Step, ...], dict[str, float]]],
                           seen: set[Any]) -> list[tuple[tuple[Step, ...], Node]]:
        """The search's block answers under `BEST_FIRST`: the declarations `sets` (those
        `block_sets` gave, each once by its position, `seen`) played out, best defence first
        (`block_value`; among equals the fewest blocks, then `sets`' order), one position to
        solve per outcome (`_block_reply`). A declaration I win by passing is left out: it
        cannot disprove the node, and a proof needs nothing more for it. Not where a block is
        required (`_must_block`): there the legal declarations are told from the others by their
        own nodes, so each keeps one. The declarations left out are kept on `node`
        (`Node.covered`): the proof lists them among the responses it answers."""
        marking = node.marking
        node.covered, node.covered_count = None, 0
        ranked: list[tuple[tuple[float, float, float, float, int, int], int, tuple[Step, ...],
                           dict[str, float], dict[str, float], tuple[Step, ...]]] = []
        for index, (steps, child) in enumerate(sets):
            key = marking_key(child)
            if key in seen:
                continue
            seen.add(key)
            kind, end, passes = self._block_outcome(child)
            value = self.block_value(marking, end)
            ranked.append(((-value[0], -value[1], -value[2], -value[3], len(steps), index),
                           kind, steps, child, end, passes))
        ranked.sort(key=_rank)
        keep_won = bool(self._must_block)
        classes: set[Any] = set()
        out: list[tuple[tuple[Step, ...], Node]] = []
        for _, kind, steps, child, end, passes in ranked:
            if kind == WON and not keep_won:
                self._credit(node, steps, passes)
                continue
            out.append((steps, self._block_reply(child, kind, end, passes, classes)[0]))
        return out

    # -- the verification's walk, best defence first

    def _best_answers(self, node: Node, here: Any, have: set[Any],
                      offer: Callable[[tuple[Step, ...], Node], None]) -> str:
        """`missing_replies` at a node whose blocks the search took only some of, under
        `BEST_FIRST`: the declarations best defence first (`_next_best_block_set`), each played
        out (`_block_outcome`). One I win by passing is answered; the others are offered, one
        position to solve per outcome (`_block_reply`). At most `verify_block_sets` of them all
        at once; past that, one chunk of that many per pass, a chunk ending at the first new
        position to solve ("partial": the search proves it first) or with more left ("walking").
        Once every declaration was given, those won by passing while the opponent had another reply on
        the way (`WON_UNSURE`) become replies too (`_unsure_replies`), then "all". Past
        the walk's time budget: "capped" (`walk_capped`), the walk kept for a later `prove`."""
        walk = self._best_walks.get(id(node))
        if walk is None or walk.node is not node:
            walk = self._best_walks[id(node)] = self._best_walk(node)
        if walk.finished:
            return self._unsure_replies(walk, have, offer)
        lazy = walk.ready is None
        known = {marking_key(child.marking) for _, child in node.children or [] if child.after is None}
        limit = max(1, self.verify_block_sets) if walk.ready is None else len(walk.ready) + 1
        grouped = False  # replies given on this pass: the search answers them before the unsure ones
        for i in range(limit):
            if lazy and i % WALK_CHECK == 0 and self._walk_over():
                self.walk_capped = True
                return "capped"
            found = self._next_best_block_set(walk)
            if found is None:
                break
            steps, child = found
            walk.walked += 1
            self.walked += 1
            key = marking_key(child)
            if key == here or key in known:
                continue  # the pass, or a child already: the search answers it
            outcome = walk.outcomes.pop(key, None)
            if outcome is None:
                outcome = self._block_outcome(child)
            kind, end, passes = outcome
            if kind == WON:
                self._credit(node, steps, passes)
                continue
            if kind == WON_UNSURE:
                walk.unsure.append(steps)
                continue
            reply, new = self._block_reply(child, kind, end, passes, walk.classes)
            offer(steps, reply)
            grouped = True
            if new and lazy:
                return "partial"
        if not walk.finished:
            return "walking"
        return "partial" if grouped else self._unsure_replies(walk, have, offer)

    def _best_walk(self, node: Node) -> BestWalk:
        """A best-first walk through the block declarations at `node`: all of them sorted by
        their value when there are at most `verify_block_sets` (each played out once, its outcome
        kept for `_best_answers`), else the lazy enumeration by score."""
        marking = node.marking
        order = self._able_blocks(self._blocks, marking)
        takes: list[tuple[tuple[str, float], ...]] = []
        blockers: set[str] = set()
        limited = True
        for t in order:
            taken: list[tuple[str, float]] = []
            takes_blocker = False
            for place, weight in t.inputs:
                amount = weight.constant()
                if amount is not None and amount > 0:
                    taken.append((place, amount))
                    if place.startswith("bf:") and amount >= 1:
                        blockers.add(place)
                        takes_blocker = True
            limited = limited and takes_blocker
            takes.append(tuple(taken))
        walk = BestWalk(node, order, [self._block_gain(marking, t) for t in order], takes,
                        tuple(sorted(blockers)) if limited else None)
        every = self._every_block_set(marking, self._blocks, limit=self.verify_block_sets)
        if every is None:
            return walk
        ranked: list[tuple[tuple[float, float, float, float, int, int], tuple[Step, ...], dict[str, float]]] = []
        for index, (steps, child) in enumerate(every):
            outcome = self._block_outcome(child)
            walk.outcomes[marking_key(child)] = outcome
            value = self.block_value(marking, outcome[1])
            ranked.append(((-value[0], -value[1], -value[2], -value[3], len(steps), index), steps, child))
        ranked.sort(key=_rank)
        walk.ready = deque((steps, child) for _, steps, child in ranked)
        return walk

    def _block_gain(self, marking: Mapping[str, float], t: Transition) -> float:
        """Block `t`'s part of a declaration's score (the lazy order's, `_next_best_block_set`):
        the damage to the defender it stops (`_stopped`), half a point up when its blockers kill
        the attacker and survive, half a point down for a chump (`_block_trade`). A creature
        joining a block already made stops nothing more that an arc shows: it costs
        `HELPER_COST`, and half a point when it would neither kill nor survive."""
        trade = 0.5 * (float(self._block_trade(t)) - 1.0)
        if "#help" in t.id:
            return min(0.0, trade) - HELPER_COST
        return self._stopped(marking, t) + trade

    def _gain_bound(self, walk: BestWalk, current: Mapping[str, float], first: int) -> float | None:
        """An upper bound on what the blocks `first` and after may still add to a declaration's
        score from `current`: each one's gain, when positive, times the firings its taken places
        allow (blocks only take those tokens away), the best gains first, as many firings in all
        as blockers are left (`BestWalk.blockers`). None when none of them can fire."""
        left = math.inf
        if walk.blockers is not None:
            left = 0.0
            for place in walk.blockers:
                left += current.get(place, 0.0)
        options: list[tuple[float, float]] = []
        room = False
        for j in range(first, len(walk.order)):
            fires = math.inf
            for place, amount in walk.takes[j]:
                fires = min(fires, float(math.floor(current.get(place, 0.0) / amount + 1e-9)))
            if fires <= 0:
                continue
            room = True
            if walk.gains[j] > 0:
                options.append((walk.gains[j], fires))
        if not room:
            return None
        options.sort(reverse=True)
        bound = 0.0
        for gain, fires in options:
            times = min(fires, left)
            if times <= 0:
                break
            if times == math.inf:
                return math.inf
            bound += gain * times
            left -= times
        return bound

    def _push_group(self, walk: BestWalk, current: Mapping[str, float], first: int, score: float,
                    steps: tuple[Step, ...]) -> None:
        """Queue the declarations that extend `steps` with the blocks `first` and after."""
        bound = self._gain_bound(walk, current, first)
        if bound is None:
            return
        walk.serial += 1
        heapq.heappush(walk.heap, (-(score + bound), walk.serial, False, first, score, steps))

    def _fire_blocks(self, marking: Mapping[str, float], steps: Sequence[Step]) -> dict[str, float]:
        current = dict(marking)
        for step in steps:
            for _ in range(step.times):
                current = self.net.fire(current, step.transition)
        return current

    def _next_best_block_set(self, walk: BestWalk) -> tuple[tuple[Step, ...], dict[str, float]] | None:
        """The walk's next block declaration (settled, as `_next_block_set` gives it), None once
        every one was given (`walk.finished`).

        Lazy (no `walk.ready`): the tree is `_every_block_set`'s (a declaration is its blocks in
        the transitions' order, so each is reached once), searched best first. A queue entry is
        a declaration to give (its priority: its score) or a group to open (a declaration's
        extensions; its priority: the score plus `_gain_bound`, at least the score of any of
        them). The entry on top is therefore the best declaration not given yet whenever it is
        one to give: the declarations come out in decreasing score, and opening a group queues
        each of its children both ways. An entry holds the blocks, not the marking: it is fired
        again from the node's marking when taken."""
        ready = walk.ready
        if ready is not None:
            if ready:
                return ready.popleft()
            walk.finished = True
            return None
        marking = walk.node.marking
        if walk.serial == 0:
            self._push_group(walk, marking, 0, 0.0, ())
            walk.serial += 1
        while walk.heap:
            entry = heapq.heappop(walk.heap)
            give, first, score, steps = entry[2], entry[3], entry[4], entry[5]
            current = self._fire_blocks(marking, steps)
            if give:
                settled = self.net.settle(current)
                key = marking_key(settled)
                if key in walk.seen:
                    continue
                walk.seen.add(key)
                return steps, settled
            for j in range(first, len(walk.order)):
                t = walk.order[j]
                if not self.net.enabled(current, t):
                    continue
                child = self.net.fire(current, t)
                chosen = (*steps, Step(t.id))
                total = score + walk.gains[j]
                walk.serial += 1
                heapq.heappush(walk.heap, (-total, walk.serial, True, j, total, chosen))
                self._push_group(walk, child, j, total, chosen)
        walk.finished = True
        return None

    def best_block_sets(self, marking: Mapping[str, float],
                        limit: int | None = None) -> list[tuple[tuple[Step, ...], dict[str, float]]]:
        """The block declarations at `marking` (a position where blocks may be declared) in the
        order `BEST_FIRST` walks them, at most `limit` of them: for reading and for tests."""
        walk = self._best_walk(Node(dict(marking), mine=False, blocks_ok=True))
        out: list[tuple[tuple[Step, ...], dict[str, float]]] = []
        while limit is None or len(out) < limit:
            found = self._next_best_block_set(walk)
            if found is None:
                break
            out.append(found)
        return out

    # -- the attacker's side: the damage an attack deals whatever they block

    def guaranteed_damage(self, marking: Mapping[str, float], *, limit: int | None = None) -> float | None:
        """At a position where the opponent declares blocks: the least damage it takes in this
        combat (life lost and poison) over every block declaration the net allows, no block
        included, each played out with both sides passing (`_combat_outcome`). What the attack
        deals if they block to take the least; a declaration the block requirements forbid only
        lowers it. None past `limit` declarations (`verify_block_sets` by default)."""
        sets = self._every_block_set(marking, self._blocks, limit=self.verify_block_sets if limit is None else limit)
        if sets is None:
            return None
        base = self._hurt(marking)
        least = self._hurt(self._combat_outcome(marking)[0]) - base
        for _, child in sets:
            least = min(least, self._hurt(self._combat_outcome(child)[0]) - base)
        return least

    def all_out_attack(self, marking: Mapping[str, float], order: Sequence[str] = ()) -> tuple[tuple[Step, ...], dict[str, float]] | None:
        """From my declare-attackers step: every attack the net allows declared, then the pass
        into the declare-blockers step: (the steps, the position the opponent blocks in). An attack
        that costs mana (a tax) is paid from my sources while they last, the attacks named in
        `order` first. None when no attack can be declared, or the pass does not lead there."""
        current = self.net.settle(marking)
        attacks = sorted((t for t in self.net.transitions.values() if t.kind == "attack" and t.side == self.player),
                         key=lambda t: (order.index(t.id) if t.id in order else len(order), t.id))
        steps: list[Step] = []
        for t in attacks:
            for _ in range(MAX_BATCH):
                paying = self.my_moves.with_mana(current, t) if t.generic is not None else \
                    [] if self.net.enabled(current, t) else None
                if paying is None:
                    break
                for step in paying:
                    current = self.net.fire(current, step.transition)
                steps += paying
                current = self.net.fire(current, t)
                steps.append(Step(t.id))
        if not steps:
            return None
        passing = self.net.transitions.get(f"pass:{self.player}:declareAttackers")
        if passing is None or not self.net.enabled(current, passing):
            return None
        current = self.net.settle(self.net.fire(current, passing))
        if current.get(phase_place(self.player, "declareBlockers"), 0.0) < 1:
            return None
        return (*steps, Step(passing.id)), current


def _rank(entry: tuple[Any, ...]) -> Any:
    return entry[0]


def _by_id(t: Transition) -> str:
    return t.id

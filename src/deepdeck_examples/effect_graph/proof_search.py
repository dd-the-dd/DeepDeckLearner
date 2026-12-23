"""The proof-number search (Allis 1994) over the AND-OR tree, and the verification of its proofs.

Owns `AndOrSearch`, the top layer: `prove` (is there a move of mine such that for every
response I win before the turn ends?), the proof-number loop (`_run`: descend to the most
proving node, `_expand` it, `_propagate` its numbers through every parent), the cycle cut on
the descent path, how a node's numbers and its `cut` flag follow its children's (`_update`),
and the check of a proof against every reply the net allows (`_refine`, `verify`). The layers
below it give the children (`children.py`, `block_answers.py`, `loop_acceleration.py`), the
table (`proof_table.py`) and the state (`search_state.py`).
"""

from __future__ import annotations

import math
import random
import time
from collections import Counter, deque
from collections.abc import Mapping, Sequence
from typing import Any

from .loop_acceleration import LoopAcceleration
from .loop_steps import LOOP
from .proof_tree import BUDGET, CUT, FILTERED, REAL, UNSERVED, AdversarialResult, Node
from .relaxed import INF
from .search import Step, marking_key
from .search_state import BEST_FIRST, default_memory_mb

TREE_CAP = 200000
"""Nodes a kept proof tree may hold before a search starts a new one."""
PROPAGATE_CAP = 5000
"""Node updates one expansion may pass up through the parents of shared positions."""
STOP_EVERY = 32
"""Nodes between two asks of `AndOrSearch.stop`."""
MEMORY_EVERY = 256
"""Nodes between two reads of the process's memory (`AndOrSearch.memory_mb`)."""


class AndOrSearch(LoopAcceleration):
    """The adversarial search over one net, for one player against one opponent; reuse it across
    decisions. `prove` is the proof-number search; `Expectimax` runs on the same children and
    relaxed h."""

    # -- proof-number search

    def prove(self, marking: Mapping[str, float], *, max_nodes: int = 300, max_seconds: float = 0.5,
              horizon: bool = True, resume: bool = False) -> AdversarialResult:
        """Is there a move such that for every response considered I win before the turn ends?

        `resume`: when the last search's tree holds this position (one of my nodes, same marking,
        same banned moves, horizon and holdings), the search goes on from that node with its subtree and
        the whole table (its numbers stand: the same net and position give the same tree), so
        the budgets of successive decisions on a line add up. Otherwise it starts a new tree."""
        started = time.perf_counter()
        self.evaluations = 0
        self.slept = 0
        self.propagated = 0
        self.h_me_ms, self.h_opp_ms = [], []
        root_marking = self.net.settle(marking)
        their_plan = frozenset(self.h(root_marking, theirs=True).plan)
        self.my_moves.held_out = set() if self.threatened(root_marking) else set(self.survival_only)
        fresh = Node(root_marking, mine=True)
        tree = (frozenset(self.my_moves.banned | self.my_moves.held_out), horizon, self.holdings)
        self._dead()  # first: dead places that changed (transitions added) drop the kept tree
        root: Node | None = None
        if resume and self._tree == tree and len(self._table) < TREE_CAP:
            root = self._table.get(self._key(fresh))
            if root is not None and not self._same(root, fresh):
                root = None  # another position with the same hash
            elif root is not None and root.disproven and (root.cut or self._loop_cut):
                # a disproof that rests on a cut (`Node.cut`: a cycle cut, say, was made on the old
                # root's paths, and the new root's differ) or on loop acceleration's limits
                # (`_loop_cut`) is not a loss: search it afresh (as a budget's tree goes on searching)
                root = None
        self.resumed = root is not None
        if root is None:
            root = fresh
            self._table = {self._key(root): root}
            self._walks = {}
            self._best_walks = {}
            self._strongest_given = {}
        if self._gate_root is not root:
            self._gate_root, self._gate_refused = root, {}
        self.gate_checked = self.gate_rejected = 0
        self.gate_ranks = Counter()
        self.bound_abstained = Counter()
        self._tree = tree
        self._root = root
        self.cuts = 0
        self._horizon = horizon
        self._disproved = self.resumed  # the kept tree may hold disproofs
        if not self.resumed:
            self._escalated = set()
            self._loop_cut = False
        self.disproofs = Counter()
        nodes = 0
        self.memory_stopped = False
        self.collisions = 0
        memory: dict[str, Any] = {"budget": self.memory_mb or default_memory_mb(), "cleared": False,
                                  "next": MEMORY_EVERY}
        self.expanded = 0
        deadline = started + max_seconds
        walk_budget = self.walk_budget
        if walk_budget is None:
            self.walk_spent = 0.0
            self._walk_limit = self.verify_walk_share * max_seconds
        else:
            self._walk_limit = walk_budget
        self.walk_capped = False
        verified: bool | None = None
        counts: dict[str, Any] = {}
        try:
            if not root.evaluated:
                self._init(root, horizon)
            nodes = self._run(root, their_plan, horizon, 0, max_nodes, deadline, memory)
            nodes = self._gated(root, their_plan, horizon, nodes, max_nodes, deadline, memory)
            if root.proven and self.verify_proofs and not self.memory_stopped:
                verified, nodes, counts = self._refine(root, their_plan, horizon, nodes, max_nodes, deadline, memory)
        except MemoryError:
            # a last resort (the budget is checked every MEMORY_EVERY nodes): an expansion may have
            # stopped half way, so the tree is dropped (never resumed, never published from)
            self.memory_stopped = True
            self._table = {}
            self._tree = None
            self.clear_caches()
            nodes = self.expanded
        if root.proven and self.verify_proofs and verified is None:
            verified = False  # the memory budget stopped the search before the check
            counts["refused"] = "memory"
        counts.update(self.gate_counts())
        status = self.verdict(root)
        if self.memory_stopped and not root.proven:
            status = BUDGET
        result = AdversarialResult("pns", status, root=root, nodes=nodes, evaluations=self.evaluations,
                                   seconds=time.perf_counter() - started, h_me_ms=list(self.h_me_ms),
                                   h_opp_ms=list(self.h_opp_ms), verified=verified if root.proven else None,
                                   verify=counts, disproofs=dict(self.disproofs))
        if root.proven:
            result.line, result.responses = self.proof_line(root)
            result.landmarks = sorted(self.landmarks_at(root_marking).places)
        return result

    def take_tree(self, root: Node, horizon: bool = True) -> bool:
        """Hold the proof below `root`, made in another process (`parallel.py`), as this search's own tree:
        `prove` with `resume` goes on from it. A node of mine holds its proven move alone, so it is
        marked `held`: should that move fall, it is expanded again with every move. False, and nothing
        taken, for a proof through a loop step (what the loop went through is not in the copy)."""
        nodes, seen = [root], {id(root)}
        for node in nodes:
            for steps, child in node.children or []:
                if any(s.transition.startswith(LOOP) for s in steps):
                    return False
                if id(child) not in seen:
                    seen.add(id(child))
                    nodes.append(child)
        self.my_moves.held_out = set() if self.threatened(root.marking) else set(self.survival_only)
        self._dead()
        self._table, self._walks, self._best_walks, self._strongest_given = {}, {}, {}, {}
        self._escalated, self._loop_cut = set(), False
        for node in nodes:
            self._table.setdefault(self._key(node), node)
            node.held = node.mine and node.children is not None
            for _, child in node.children or []:
                child.parents.append(node)
        self._tree = (frozenset(self.my_moves.banned | self.my_moves.held_out), horizon, self.holdings)
        self._root, self._horizon = root, horizon
        return True

    def _run(self, root: Node, their_plan: frozenset[str], horizon: bool, nodes: int, max_nodes: int,
             deadline: float, memory: dict[str, Any]) -> int:
        """The proof-number loop of `prove`: descend to the most proving node, expand it, pass its
        numbers up, until `root` is proven or disproven or a budget (`max_nodes` expansions in all,
        the deadline, memory) is spent: the expansions made so far."""
        while not root.proven and not root.disproven:
            if nodes >= max_nodes or time.perf_counter() >= deadline:
                break
            if self.stop is not None and nodes % STOP_EVERY == 0 and self.stop():
                break
            if nodes >= memory["next"]:
                memory["next"] = nodes + MEMORY_EVERY
                if self._over_memory(memory):
                    self.memory_stopped = True
                    break
            path = [root]
            on_path = {id(root)}
            current = root
            while current.children is not None and current.evaluated:
                pick = self._most_proving(current, on_path)
                if pick is None:
                    # only cycles left (children back on the path): no progress here. They count
                    # as losses from now on, flagged as cuts (`Node.loops`, `Node.cut`): a
                    # disproof resting on them is no proof. (No child on the path: the numbers
                    # were stale, `_propagate` below brings them up to date.)
                    back = frozenset(id(c) for _, c in current.children or [] if id(c) in on_path)
                    if back:
                        current.loops = back if current.loops is None else current.loops | back
                        self.cuts += 1
                        self.disproofs[CUT] += 1
                    break
                current = pick
                path.append(current)
                on_path.add(id(current))
            if not current.evaluated:
                self._init(current, horizon)
            elif current.children is None and current.imported < 0 \
                    and not (self.shared is not None and self._import(current)):
                # (a node another worker solved, imported now or before, is not expanded here)
                nodes += 1
                self.expanded = nodes
                self._expand(current, their_plan, horizon, path)
            self._propagate(current)
        return nodes

    # -- expanding a node, and passing its numbers up

    def _expand(self, node: Node, their_plan: frozenset[str], horizon: bool,
                path: Sequence[Node] = ()) -> None:
        """Make `node`'s children. `path`: the descent from the root to it (itself last), where
        loop acceleration looks for a pumping cycle (`_learn`)."""
        if node.outcomes is not None:
            children = node.outcomes
        elif node.mine:
            # a node held back before is expanded again (its disproven children are in the table)
            first = self.defer_payments and not node.held
            children = self._chance(node, self.my_children(node, greedy_only=first))
            node.held = first and self.held_back
            if self.reduce:
                children = self._asleep(node, children)
            if self.accelerate:
                # first: with the pumps in h (`_teach`) a loop child and the move that starts the
                # loop may look as close to the goal, and a tie goes to the first child
                children = [*self._loop_children(node, path, horizon), *children]
        else:
            children = self.their_children(node, self.landmarks_at(node.marking), their_plan,
                                           group=self.block_order == BEST_FIRST)
            if node.sleep and children and not children[0][0]:
                children[0][1].sleep = node.sleep  # the pass: my moves before it still commute
        if node is self._root and self.root_part is not None:
            k, n = self.root_part
            children = children[k::n]
        if self.shuffle is not None and node.outcomes is None:
            children = list(children)
            random.Random(self.shuffle * 1_000_003 + len(self._table)).shuffle(children)
        node.children = []
        node.loops = None  # (a node expanded again: its cycle cuts are found again)
        for steps, child in children:
            self._attach(node, steps, child, horizon)
        if not node.children:
            node.pn, node.dn = (INF, 0.0) if node.mine else (0.0, INF)
            if node.mine:
                # no move left: a proof of the loss only when no legal move was left out, and no
                # request that nobody can serve holds the turn
                filtered = self._filtered_out(node)
                node.cut = filtered or self.unserved(node.marking)
                self.disproofs[FILTERED if filtered else UNSERVED if node.cut else REAL] += 1

    @staticmethod
    def _most_proving(node: Node, on_path: set[int]) -> Node | None:
        loops = node.loops
        children = [c for _, c in node.children or []
                    if id(c) not in on_path and (loops is None or id(c) not in loops or c.proven)]
        if not children:
            return None
        if node.mine:
            open_ = [c for c in children if not c.disproven]
            return min(open_, key=lambda c: c.pn) if open_ else None
        open_ = [c for c in children if not c.proven]
        return min(open_, key=lambda c: c.dn) if open_ else None

    def _propagate(self, start: Node) -> None:
        """Pass a node's new numbers up to every ancestor whose numbers they change, through
        every parent, not only along the path the search came down: a position reached by
        several move orders is one node, and an ancestor left with its old numbers would steer
        the next descent by numbers that no longer hold. A cycle could make numbers grow
        without end, so the updates are capped (`PROPAGATE_CAP`); a parent the cap leaves out is
        brought up to date the next time the search comes down through it."""
        queue = deque([start])
        queued = {id(start)}
        updates = 0
        while queue and updates < PROPAGATE_CAP:
            node = queue.popleft()
            queued.discard(id(node))
            before = (node.pn, node.dn)
            if self._pumps and node.mine and node.children:
                self._escalate(node)  # a disproven loop child: one with more iterations
            self._update(node)
            if node.dn == 0 and node.children is not None:
                self._disproved = True
            updates += 1
            if self.shared is not None and node.flags < 0 and (node.pn == 0 or node.dn == 0):
                self._publish(node)
            if node is not start and (node.pn, node.dn) == before:
                continue
            for parent in node.parents:
                if id(parent) not in queued:
                    queued.add(id(parent))
                    queue.append(parent)
        self.propagated += updates

    @staticmethod
    def _update(node: Node) -> None:
        if not node.children or node.terminal is not None:
            return
        loops = node.loops
        pns: list[float] = []
        dns: list[float] = []
        cut_any = False  # a disproven child's disproof rests on a cut
        sure_any = False  # a disproven child's disproof is a proof
        for _, c in node.children:
            if loops is not None and id(c) in loops and c.pn != 0:
                # back to a node of the path: a cut loss (a proof through it stands, it is one)
                pns.append(INF)
                dns.append(0.0)
                cut_any = True
                continue
            pns.append(c.pn)
            dns.append(c.dn)
            if c.dn == 0:
                if c.cut:
                    cut_any = True
                else:
                    sure_any = True
        if node.mine:
            node.pn = min(pns)
            node.dn = INF if any(d == INF for d in dns) else sum(dns)
            # an OR node is disproven only when every child is: no proof if any of them is a cut
            node.cut = node.dn == 0 and cut_any
            if node.pn == INF and node.held:
                # the greedy payments lose: expand again with every payment
                node.children = None
                node.loops = None
                node.cut = False
                node.pn, node.dn = max(1.0, node.h_me or 1.0), 1.0
        else:
            node.pn = INF if any(p == INF for p in pns) else sum(pns)
            node.dn = min(dns)
            # an AND node is disproven by one disproven child: a proof if one of them is one
            node.cut = node.dn == 0 and not sure_any

    # -- verification of a proof against every reply the net allows (counterexample-guided refinement)

    def _refine(self, root: Node, their_plan: frozenset[str], horizon: bool, nodes: int, max_nodes: int,
                deadline: float, memory: dict[str, Any]) -> tuple[bool, int, dict[str, Any]]:
        """Check the proof from `root` (`verify`); while a pass adds replies the pruned search had
        left out, search on with them (the same tree and table), then check again. Verified once a
        pass over a proof adds nothing and every reply could be generated; not verified when the
        root is still proven but a cap (`verify_passes`, `verify_replies`), the deadline or a node
        whose block declarations are past `verify_block_sets` stopped the check, or the walk through
        them ran out of its time (`verify_walk_share`: `walkCapped` in the counts). A position another
        worker proved (an imported leaf, the shared table) is opened and checked below like the
        rest (`verify`): its expansions count in `max_nodes`.

        A pass is clean when it adds no reply and the proof it walked is still the root's: an
        opened leaf that fell while the root stood moved the proof onto a branch this pass may not
        have walked (`verify`), so another pass checks it. Verified only after a clean pass over
        a proof that is sound (`sound`) and holds no imported leaf (`imported_leaves`). Returns
        (verified, expansions so far, counts). `refused` in the counts, when the root is still proven
        and not verified, says why: `walkCap` (the walk's time budget), `workerLeaf` (another worker's
        proof left closed), `someBlocks` (a node still answers some blocks only), `memory`, `passes`,
        `replies` or `time`. An approximation is no reason here: it leaves its node unproven, and
        is counted with the disproofs (`disproofs`)."""
        started = time.perf_counter()
        passes = added = resumed = opened = moved = 0
        walked_before = self.walked
        classes_before, covered_before = self.block_classes, self.block_covered
        unsure_before = self.block_unsure
        verified = False
        refused = "time"
        while root.proven:
            if passes >= self.verify_passes or added >= self.verify_replies or time.perf_counter() >= deadline:
                refused = "passes" if passes >= self.verify_passes else \
                    "replies" if added >= self.verify_replies else "time"
                break
            passes += 1
            walking = self.walked
            found = self.verify(root, horizon, deadline, their_plan=their_plan, room=max_nodes - nodes,
                                memory=memory)
            if found is None:
                break  # the deadline, in the middle of a pass
            new, whole, opens, shifted = found
            added += new
            opened += opens
            moved += int(shifted)
            nodes += opens
            self.expanded = nodes
            if self.memory_stopped:
                break
            if not root.proven:
                resumed += 1
                nodes = self._run(root, their_plan, horizon, nodes, max_nodes, deadline, memory)
                nodes = self._gated(root, their_plan, horizon, nodes, max_nodes, deadline, memory)
                if self.memory_stopped:
                    break
            elif new == 0 and not shifted:
                if self.walked > walking and not self.walk_capped:
                    continue  # a chunk of block declarations settled, none beat the proof: the next one
                verified = whole and self.sound(root) and not self.imported_leaves(root)
                refused = "walkCap" if self.walk_capped else \
                    "workerLeaf" if self.imported_leaves(root) else "someBlocks"
                break
        counts: dict[str, Any] = {
            "passes": passes, "added": added, "resumed": resumed, "opened": opened, "moved": moved,
            "walked": self.walked - walked_before, "walkCapped": int(self.walk_capped),
            "classes": self.block_classes - classes_before, "covered": self.block_covered - covered_before,
            "unsure": self.block_unsure - unsure_before, "seconds": round(time.perf_counter() - started, 3)}
        if root.proven and not verified:
            counts["refused"] = "memory" if self.memory_stopped else refused
        return verified, nodes, counts

    def verify(self, root: Node, horizon: bool = True, deadline: float = math.inf, *,
               their_plan: frozenset[str] | None = None, room: int = 0,
               memory: dict[str, Any] | None = None) -> tuple[int, bool, int, bool] | None:
        """One verification pass over the proof from `root`: my proven move at my nodes, every
        child at the opponent's. At each opponent's node not checked yet, every reply the net
        allows that is no child (`missing_replies`) becomes one (a position already in the table
        is that node), and the node's numbers are passed up.

        A leaf another worker proved (`Node.imported`: the shared table holds its result, not its
        proof) is opened (`_open`, with `their_plan`, up to `room` expansions): expanded here, its
        children taken from the shared table where it holds them, and checked below like the
        rest. A child the table does not hold leaves it unproven: the search goes on first.

        The pass stops once the root is no longer proven (the search goes on first), and once an
        opened leaf is no longer proven while the root is: the root's proof then goes through
        another move of mine above it, which this pass may not have walked (moved). Returns
        (replies added, whether every reply could be generated, leaves opened, moved): not every
        reply when a node's block declarations are past `verify_block_sets` or an imported leaf
        could not be opened (no `their_plan`, no `room` left, the memory budget). None at the
        deadline."""
        added = opened = 0
        whole = True
        stack, seen = [root], set()
        while stack:
            node = stack.pop()
            if id(node) in seen or node.terminal is not None:
                continue
            if node.imported >= 0 and node.children is None:
                if their_plan is None or opened >= room or self.memory_stopped:
                    whole = False  # another worker's proof, not checked here
                    continue
                if time.perf_counter() >= deadline:
                    return None
                if memory is not None and opened and opened % MEMORY_EVERY == 0 and self._over_memory(memory):
                    self.memory_stopped = True
                    whole = False
                    continue
                opened += 1
                self._open(node, their_plan, horizon)
                if not root.proven:
                    return added, whole, opened, False
                if not node.proven:
                    # another move of mine still proves the root, through a branch this pass may
                    # not have walked (an imported leaf there left closed): check it in a new pass
                    return added, whole, opened, True
            if node.children is None:
                continue
            seen.add(id(node))
            if node.mine:
                pick = self.proven_move(node)
                if pick is not None:
                    stack.append(pick[1])
                continue
            if node.outcomes is None and not node.replies_checked:
                if time.perf_counter() >= deadline:
                    return None
                replies, state = self.missing_replies(node)
                self._add_replies(node, replies, horizon)
                added += len(replies)
                if state == "all":
                    node.replies_checked = True
                    node.some_blocks = False
                elif state in {"capped", "walking"}:
                    whole = False
                if replies:
                    self._propagate(node)
                    if not root.proven:
                        return added, whole, opened, False
            stack += [child for _, child in node.children]
        return added, whole, opened, False

    def _add_replies(self, node: Node, replies: Sequence[tuple[tuple[Step, ...], Node]], horizon: bool) -> None:
        """Make `replies` children of the opponent's node `node` (a position already in the table
        is that node; a finished game gets its numbers now). The caller passes the numbers up."""
        assert node.children is not None
        for steps, child in replies:
            known = self._table.setdefault(self._key(child), child)
            if known is not child:
                if self._same(known, child):
                    child = known
                else:
                    self.collisions += 1  # another position with the same hash: kept apart
            child.parents.append(node)
            if not child.evaluated and self.terminal(child.marking, horizon=horizon) is not None:
                self._init(child, horizon)
            node.children.append((steps, child))

    # -- the gate: a proof against the strongest block declarations, before it is reported or played

    def gate(self, top: Node, horizon: bool = True, *, line: bool = False) -> int | None:
        """Ask the proof below `top` the `proof_gate` block declarations that let the least
        damage through (`_strongest_answers`) at each of its combat nodes that searched only some
        blocks: those the net does not show lost for the opponent become replies of the tree.
        Returns the rank (1: the strongest) of the first one that leaves its node unproven, and
        stops there: the proof is rejected, the search has those replies to answer. None when the
        proof stands. A node is asked once; where the bound abstains nothing is asked.

        `line` (below a move not proven yet, `gated_most_proving_move`): the walk follows my
        proven move where there is one, else my move closest to a proof, and asks only the combat
        nodes that are proven: the sub-proofs its numbers rest on."""
        limit = self.proof_gate
        stack, seen = [top], set()
        while stack and limit > 0:
            node = stack.pop()
            if id(node) in seen or node.terminal is not None or node.children is None:
                continue
            seen.add(id(node))
            if node.mine:
                pick = self.proven_move(node) or (self.most_proving_move(node) if line else None)
                if pick is not None:
                    stack.append(pick[1])
                continue
            if node.outcomes is None and node.blocks_ok and node.some_blocks and (node.proven or not line) \
                    and not self.net.waiting(node.marking):
                given = self._strongest_given.get(id(node))
                if given is None or given[0] is not node or given[1] < limit:
                    self.gate_checked += 1
                replies, rank = self._strongest_answers(node, marking_key(node.marking), limit)
                if replies:
                    self._add_replies(node, replies, horizon)
                    self._propagate(node)
                    if not node.proven and rank is not None:
                        return rank
            stack += [child for _, child in node.children]
        return None

    def _gated(self, root: Node, their_plan: frozenset[str], horizon: bool, nodes: int, max_nodes: int,
               deadline: float, memory: dict[str, Any]) -> int:
        """While `root` is proven and the gate rejects its proof (`gate`): count the rejection,
        keep the root's move the proof went through (`_gate_refused`), and search on (`_run`).
        Returns the expansions so far. The gate itself is not on the clock: a proof found at the
        deadline is still asked, and is unproven again if it fails."""
        while self.proof_gate > 0 and root.proven and not self.memory_stopped:
            move = self.proven_move(root)
            rank = self.gate(root, horizon)
            if rank is None:
                break
            self._reject(rank, move)
            nodes = self._run(root, their_plan, horizon, nodes, max_nodes, deadline, memory)
        return nodes

    def _reject(self, rank: int, move: tuple[tuple[Step, ...], Node] | None) -> None:
        self.gate_rejected += 1
        self.gate_ranks[rank] += 1
        if move is not None:
            self._gate_refused[id(move[1])] = move[1]

    def gated_most_proving_move(self, root: Node, horizon: bool = True) -> tuple[tuple[Step, ...], Node] | None:
        """`most_proving_move` at `root` for a caller about to play it, under the gate: a move
        whose proof the gate rejected in this tree is not offered (unless it is proven since),
        and the sub-proofs the chosen move's numbers rest on are asked the strongest block
        declarations first (`gate`, `line`); one that fails is counted and the next move is
        tried. None when no move is left. With the gate off: `most_proving_move`."""
        if self.proof_gate <= 0 or not root.mine or not root.children:
            return self.most_proving_move(root)
        if self._gate_root is not root:
            self._gate_root, self._gate_refused = root, {}
        for _ in range(len(root.children) + 1):
            open_ = [(s, c) for s, c in root.children
                     if not c.disproven and (c.proven or id(c) not in self._gate_refused)]
            move = min(open_, key=lambda sc: (sc[1].pn, INF if sc[1].h_me is None else sc[1].h_me), default=None)
            if move is None:
                return None
            rank = self.gate(move[1], horizon, line=True)
            if rank is None:
                return move
            self._reject(rank, move)
        return None

    def gate_counts(self) -> dict[str, Any]:
        """The gate's and the bound's counts since the last `prove` began, for
        `AdversarialResult.verify`: nothing when none of them counted (every switch off)."""
        out: dict[str, Any] = {}
        if self.gate_checked or self.gate_rejected:
            out.update({"gateChecked": self.gate_checked, "gateRejected": self.gate_rejected,
                        "gateRanks": dict(sorted(self.gate_ranks.items()))})
        if self.bound_abstained:
            out["boundAbstained"] = dict(sorted(self.bound_abstained.items()))
        return out

    def _open(self, node: Node, their_plan: frozenset[str], horizon: bool) -> None:
        """Expand here a leaf another worker proved (`verify`): its children, each taken from the
        shared table when it holds it (the other worker's proof published them), the others left
        for the search; then its numbers are passed up. It is no longer an imported leaf: its
        proof is this tree's, its flags are computed again."""
        node.imported = -1
        node.flags = -1
        self._expand(node, their_plan, horizon)
        if self.shared is not None:
            for _, child in node.children or []:
                if not child.evaluated:
                    self._import(child)
        self._propagate(node)

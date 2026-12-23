"""The proof tree's bookkeeping: one node per position, its proof flags, and reading a proof.

Owns `ProofTable`, the layer of `AndOrSearch` that knows a node's first numbers (`_init`: a
finished game, an unreachable goal and the disproof source it counts), the transposition table
(`_attach`), the table shared by parallel workers (`_import`, `_publish`), the approximation
flags of a proof (`proof_flags`, `approximations`), the verdict at a root (`verdict`) and the
walks over a finished proof (`proof_line`, `proof_nodes`, `proven_move`, `sound`,
`imported_leaves`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .loop_steps import LOOP, loop_body
from .petri import Lin, Transition
from .proof_tree import (
    APPROX_BITS,
    APPROX_OTHER,
    BUDGET,
    CAPPED,
    DISPROVEN,
    EXTRAPOLATION,
    HORIZON,
    PROVEN,
    REAL,
    SOME_BLOCKS,
    UNPROVEN,
    UNSERVED,
    UNSURE,
    Node,
)
from .relaxed import CAPPED_EXTRAPOLATION, INF
from .search import Step
from .search_state import SearchState

SHARED_PROVEN = 1
SHARED_DISPROVEN = 2
"""A solved position's status in a table shared by parallel workers (`AndOrSearch.shared`)."""


class ProofTable(SearchState):
    """The nodes of one search's tree: made once per position, solved, shared and read."""

    # -- a node's first numbers, and its place in the table

    def _init(self, node: Node, horizon: bool) -> None:
        node.evaluated = True
        node.terminal = self.terminal(node.marking, horizon=horizon)
        unsure = self.unsure_of(node.marking) if node.terminal != "loss" else None
        if unsure is None and node.terminal == "win" and self._unsure_answers:
            # however this position was reached: an answer left unread that they could still make
            unsure = next(iter(self.unsure_answer(node.marking)), None)
        if unsure is not None:
            # reached through an approximation that may favour me: not a win, nor a proof of the loss
            node.terminal = UNSURE
            node.pn, node.dn, node.cut = INF, 0.0, True
            self.disproofs[unsure] += 1
            return
        if node.terminal == "win":
            node.pn, node.dn = 0.0, INF
            return
        if node.terminal is not None:
            node.pn, node.dn = INF, 0.0
            if node.terminal == "horizon":
                # the turn ended without a win: a loss on the search's terms only, unless not even
                # the relaxed world wins from here (a sound inf h)
                result = self.h(node.marking)
                node.h_me = result.h
                node.cut = result.h != INF or result.capped
                self.disproofs[HORIZON if node.cut else REAL] += 1
            else:
                self.disproofs[REAL] += 1  # a lost game
            return
        if self.shared is not None and self._import(node):
            return
        result = self.h(node.marking)
        h = result.h
        node.h_me = h
        if h == INF:
            node.pn, node.dn = INF, 0.0  # not even the relaxed world wins: a safe cut
            # ... unless the relaxation stopped before it knew (`HResult.capped`: out of layers,
            # or an unsure extrapolation): no proof
            # nor when a request nobody can serve holds the turn, where the rules would go on
            unserved = not result.capped and self.unserved(node.marking)
            node.cut = result.capped or unserved
            self.disproofs[(EXTRAPOLATION if result.capped_by == CAPPED_EXTRAPOLATION else CAPPED)
                           if result.capped else UNSERVED if unserved else REAL] += 1
            return
        # both sides start at h: an AND node's pass child holds the same marking, so h is as good
        # an estimate of its proof as of an OR node's (it was computed for it anyway)
        node.pn, node.dn = max(1.0, h), 1.0

    def unserved(self, marking: Mapping[str, float]) -> bool:
        """Whether a request waits (cards to draw, to discard, a choice owed) and nothing can serve
        any that waits. A request is a place that a pass waits to see empty (`place <= 0`) and that
        another transition takes from. The rules always serve one (a player with no card to draw
        loses, one with none to discard is done), so this is a gap of the net, which stops the turn:
        a loss that follows from it is not proven."""
        if self._requests is None:
            waits = {g.place for t in self.net.transitions.values() if t.kind == "pass" for g in t.guards
                     if g.op == "<=" and isinstance(g.rhs, Lin) and not g.rhs.terms and g.rhs.const <= 0}
            requests: dict[str, list[Transition]] = {}
            for t in self.net.transitions.values():
                if t.kind != "pass":
                    for place, _ in t.inputs:
                        if place in waits:
                            requests.setdefault(place, []).append(t)
            self._requests = requests
        waiting = [servers for place, servers in self._requests.items() if marking.get(place, 0.0) >= 1]
        return bool(waiting) and not any(self.net.enabled(marking, t) for servers in waiting for t in servers)

    def _attach(self, node: Node, steps: tuple[Step, ...], child: Node, horizon: bool) -> None:
        """Add `child` to `node`'s children: the table's node when it holds that position."""
        # transpositions: one node per position (moves in another order reach the same one)
        key = self._key(child)
        known = self._table.get(key)
        if known is None:
            self._table[key] = child
        elif known is not child:
            if self._same(known, child):
                if known.children is None:
                    known.sleep &= child.sleep  # reached again: only what sleeps on both ways
                if child.via_flags:
                    # reached through a loop step: its positions' approximations count too
                    known.via_flags |= child.via_flags
                    if known.flags >= 0:
                        known.flags |= child.via_flags
                child = known
            else:
                self.collisions += 1  # another position with the same hash: kept apart
        child.parents.append(node)
        if not child.evaluated and self.terminal(child.marking, horizon=horizon) is not None:
            self._init(child, horizon)  # a finished game needs no h: its numbers are known now
        assert node.children is not None
        node.children.append((steps, child))

    # -- the table shared by parallel workers

    def _import(self, node: Node) -> bool:
        """Take `node` as solved when the shared table holds it (another worker solved it)."""
        if node is self._root and self.root_part is not None:
            return False  # a split's root: another share's disproof is not this one's
        hit = self.shared.lookup(self.shared_key(node))
        if hit is None:
            return False
        status, flags, worker = hit
        node.evaluated = True
        node.pn, node.dn = (0.0, INF) if status == SHARED_PROVEN else (INF, 0.0)
        node.flags = node.imported = flags if status == SHARED_PROVEN else 0
        node.source = worker
        return True

    def _publish(self, node: Node) -> None:
        """Write a node just solved to the shared table: a proof with its flags; a disproof only
        when it is a proof of the loss: no cut below it (`Node.cut`), every payment tried (not
        `held`), no partial-order reduction, not a root share's. A disproof that is no proof is
        left unpublished with its flags unset, so a later change of its numbers is looked at again."""
        if node.pn == 0:
            self.shared.publish(self.shared_key(node), SHARED_PROVEN, self._proof_flags(node))
            return
        if node.cut or self._loop_cut or node.held or self.reduce or \
                (node is self._root and self.root_part is not None):
            return
        node.flags = 0
        self.shared.publish(self.shared_key(node), SHARED_DISPROVEN, 0)

    # -- the approximation flags of a proof

    def _proof_flags(self, node: Node) -> int:
        """The approximation flags of the proof below a proven node (itself included): my proven
        move at my nodes, every answer at the opponent's, an imported node's own flags."""
        if node.flags >= 0:
            return node.flags
        flags = self._own_flags(node)
        node.flags = flags  # set before the children: a cycle ends here
        if node.children and node.terminal is None:
            if node.mine:
                pick = self.proven_move(node)
                if pick is not None:
                    flags |= self._proof_flags(pick[1])
            else:
                for _, child in node.children:
                    flags |= self._proof_flags(child)
        node.flags = flags
        return flags

    def _own_flags(self, node: Node) -> int:
        flags = SOME_BLOCKS if not node.mine and node.some_blocks else 0
        return flags | node.via_flags | self._marking_flags(node.marking)

    def _marking_flags(self, marking: Mapping[str, float]) -> int:
        """The bits of the approximation places `marking` holds tokens in."""
        flags = 0
        for place, bit in self._approx_bits:
            if marking.get(place, 0.0) > 0:
                flags |= bit
        return flags

    def approximations(self, root: Node) -> list[str]:
        """The approximation places the proof from `root` rests on, each once: those its
        positions hold, and those an imported node's proof held (another worker's)."""
        flags = self.proof_flags(root)
        names = [p for i, p in enumerate(self.approx_places) if i < APPROX_BITS - 1 and flags & 2 << i]
        if flags & 2 << (APPROX_BITS - 1):
            last = self.approx_places[APPROX_BITS - 1:]
            names += last if len(last) == 1 else [APPROX_OTHER]
        return names

    def proof_flags(self, root: Node) -> int:
        """The flags of the proof from `root` as this tree holds it (`Node.flags`), every node
        walked once, an imported node's flags included."""
        flags = 0
        stack, seen = [root], set()
        while stack:
            node = stack.pop()
            if id(node) in seen:
                continue
            seen.add(id(node))
            flags |= self._own_flags(node)
            if node.imported >= 0:
                flags |= node.imported
            if node.children is None or node.terminal is not None:
                continue
            if node.mine:
                pick = self.proven_move(node)
                if pick is not None:
                    stack.append(pick[1])
            else:
                stack += [child for _, child in node.children]
        return flags

    # -- reading the tree

    def verdict(self, root: Node) -> str:
        """The search's status at `root`: `PROVEN`; `DISPROVEN` when every line was refuted;
        `UNPROVEN` when the disproof rests on a cut (`Node.cut`, `DISPROOF_SOURCES`) or on loop
        acceleration's limits (`_loop_cut`); else `BUDGET` (also a disproof under the partial-order
        reduction, which may leave out an answer's window)."""
        if root.proven:
            return PROVEN
        if root.disproven and not self.reduce:
            return UNPROVEN if root.cut or self._loop_cut else DISPROVEN
        return BUDGET

    def imported_leaves(self, root: Node) -> list[Node]:
        """The leaves of the proof from `root` (my proven move at my nodes, every answer at the
        opponent's) that another worker proved and no one opened here (`Node.imported`): the
        proof below them is that worker's, not checked by this tree."""
        out: list[Node] = []
        stack, seen = [root], set()
        while stack:
            node = stack.pop()
            if id(node) in seen:
                continue
            seen.add(id(node))
            if node.children is None:
                if node.imported >= 0 and node.terminal is None:
                    out.append(node)
                continue
            if node.terminal is not None:
                continue
            if node.mine:
                move = self.proven_move(node)
                if move is not None:
                    stack.append(move[1])
                continue
            stack += [child for _, child in node.children]
        return out

    def proof_line(self, root: Node) -> tuple[list[tuple[tuple[Step, ...], str]], list[dict[str, Any]]]:
        """The proven line where the opponent passes, and every response the proof answers (an AND
        node's other children), each with my proven answer to it."""
        line: list[tuple[tuple[Step, ...], str]] = []
        node = root
        for _ in range(200):
            if node.children is None or node.terminal is not None:
                break
            if node.mine:
                pick = self.proven_move(node)
                if pick is None:
                    break
                line.append((pick[0], "me"))
                node = pick[1]
            elif node.outcomes is not None:
                steps, node = (node.children or [])[0]  # one card the draw may give (each is proven)
                line.append((steps, "chance"))
            else:
                steps, node = (node.children or [])[0]  # the pass
                line.append((steps, "them"))
        responses: list[dict[str, Any]] = []
        for and_node in self.proof_nodes(root, mine=False):
            if and_node.outcomes is not None:
                continue  # a draw's outcomes are not the opponent's responses
            for steps, child in (and_node.children or [])[1:]:
                answer = self._next_answer(child)
                responses.append({"response": self._label(steps), "answer": answer or "the line goes on"})
            for steps, passes in and_node.covered or []:
                # a block declaration I win by passing (`BlockOrder`): answered without a child
                responses.append({"response": self._label(steps), "answer": self._label(passes) or "pass"})
        return line, responses

    def _next_answer(self, node: Node) -> str | None:
        for _ in range(20):
            if node.children is None:
                return None
            if node.mine:
                pick = self.proven_move(node)
                return self._label(pick[0]) if pick else None
            node = node.children[0][1]
        return None

    @staticmethod
    def most_proving_move(node: Node) -> tuple[tuple[Step, ...], Node] | None:
        """At one of my nodes the search has not settled: my move whose subtree is closest to a
        proof (the smallest proof number; among equals, the smallest relaxed distance to the win,
        a child never evaluated last), None when every move is disproven or the node was never
        expanded."""
        if not node.mine or not node.children:
            return None
        open_ = [(s, c) for s, c in node.children if not c.disproven]
        return min(open_, key=lambda sc: (sc[1].pn, INF if sc[1].h_me is None else sc[1].h_me), default=None)

    @staticmethod
    def proven_move(node: Node) -> tuple[tuple[Step, ...], Node] | None:
        """My proven move at a proven OR node: the shortest proof first (fewest steps)."""
        proven = [(s, c) for s, c in node.children or [] if c.proven]
        return min(proven, key=lambda sc: sum(st.times for st in sc[0])) if proven else None

    def sound(self, root: Node) -> bool:
        """The proof from `root` answers every block the net allows: no opponent's node of the
        proof tree (my proven move at mine, every answer at theirs) searched only some blocks."""
        stack, seen = [root], set()
        while stack:
            node = stack.pop()
            if node.imported > 0 and node.imported & SOME_BLOCKS:
                return False  # another worker's proof, over some blocks only
            if id(node) in seen or node.children is None or node.terminal is not None:
                continue
            seen.add(id(node))
            if node.mine:
                move = self.proven_move(node)
                if move is not None:
                    stack.append(move[1])
                continue
            if node.some_blocks:
                return False
            stack += [child for _, child in node.children]
        return True

    def proof_nodes(self, root: Node, *, mine: bool | None = None, limit: int = 400) -> list[Node]:
        """The proof tree's nodes, breadth first: my proven move at OR nodes, every child at AND."""
        out: list[Node] = []
        queue = [root]
        while queue and len(out) < limit:
            node = queue.pop(0)
            if mine is None or node.mine == mine:
                out.append(node)
            if node.children is None or node.terminal is not None:
                continue
            if node.mine:
                pick = self.proven_move(node)
                if pick is not None:
                    queue.append(pick[1])
            else:
                queue += [c for _, c in node.children]
        return out

    def _label(self, steps: Sequence[Step]) -> str:
        shown: list[str] = []
        for s in steps:
            if s.transition.startswith(LOOP):
                body = self._pumps.get(s.transition) or loop_body(s.transition)
                shown.append(f"repeat x{s.times}: " + " then ".join(self._label(move) for move in body))
            elif self.net.transitions[s.transition].kind != "mana":
                shown.append(self.net.transitions[s.transition].label + (f" x{s.times}" if s.times > 1 else ""))
        return "; ".join(shown)

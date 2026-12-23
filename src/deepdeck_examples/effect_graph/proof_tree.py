"""The AND-OR tree's data: its nodes, a search's result, and the words for its verdicts.

Owns `Node` (a position: an OR node of mine, an AND node of the opponent's, or a chance node),
`BlockWalk` (a walk through one node's block declarations, resumed across verification passes),
`BestWalk` (the same walk, best defence first),
`AdversarialResult`, the verdicts (`PROVEN`, `DISPROVEN`, `UNPROVEN`, `BUDGET`), the sources of a
disproof (`DISPROOF_SOURCES`: every cut that makes a disproof no proof) and the proof flags
(`SOME_BLOCKS`, the approximation places' bits). No search logic lives here.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

from .petri import Transition
from .search import Step

PROVEN = "proven"
DISPROVEN = "disproven"
"""A disproof with proof: every line of mine was refuted (no cut below it, `Node.cut`)."""
UNPROVEN = "unproven"
"""A disproof without proof: the root's dn = 0 rests on a cut (`Node.cut`), a loss that holds on
the search's terms only. Not a certain loss: a loop the net cannot represent (a pump) may still
win. The cuts (`DISPROOF_SOURCES`): a line that came back to an earlier position (a cycle cut); a
relaxation whose inf h proves nothing (`HResult.capped`: out of layers, or an unsure
extrapolation); a node of mine whose moves were all filtered out (relevance, `likely_only`, the
survival moves held out) while a legal move was left; the turn's end (`horizon`) reached in a
position whose relaxation still wins later."""
BUDGET = "budget"
CUT = "cut"
CAPPED = "capped"
EXTRAPOLATION = "extrapolation"
FILTERED = "filtered"
HORIZON = "horizon"
REAL = "real"
LOOP_CUT = "loop"
UNSERVED = "unserved"
DISPROOF_SOURCES = (CUT, CAPPED, EXTRAPOLATION, FILTERED, HORIZON, LOOP_CUT, REAL, UNSERVED)
"""Where a disproven leaf's dn = 0 came from (`AndOrSearch.disproofs`): `CUT` a cycle cut (`_run`),
`CAPPED` a relaxation out of layers, `EXTRAPOLATION` a relaxation's unsure extrapolation,
`FILTERED` my moves filtered down to none, `UNSERVED` a request every pass waits for and that
nothing in the net can serve (`AndOrSearch.unserved`: a gap of the net, not of the game), `HORIZON` the turn's end with a later win still possible
in the relaxation; `REAL` a proof of the loss (a lost game, a sound inf h, no legal move, the
turn's end with no win left in the relaxation). A position cut for an approximation that may favour
me counts under that approximation's place (`UNSURE`). Every source but `REAL` sets `Node.cut`, except
`LOOP_CUT`: loop acceleration's limits (a pump learned after a disproof, a loop at its cap), counted
once each time one taints the search, which sets `AndOrSearch._loop_cut` for the whole search."""
APPROX = "approx"
"""The prefix of the net's approximation places (`approxCounters`, ...): a position holding a
token there was reached through a move that approximates the rules."""
SOME_BLOCKS = 1
"""Proof flag (bit 0): an opponent's node of the proof searched only some blocks (`Node.some_blocks`).
Bit 1 + i: the proof holds the search's i-th approximation place (`AndOrSearch.approx_places`)."""
APPROX_BITS = 62
"""Approximation places with a bit of their own; the others share the last bit (`APPROX_OTHER`)."""
UNSURE_BATCH = 8
"""Declarations the opponent only loses by passing given to the search at once, the first time
(`BlockAnswers._unsure_replies`); twice as many each time after."""
APPROX_OTHER = "approxOther"
UNSURE = "unsure"
"""A node's end (`Node.terminal`): its position rests on an approximation that may favour me
(`petri_net.unsure_places`), so it is cut. The search counts it in `AndOrSearch.disproofs` under
the approximation's place."""
COVERED_SHOWN = 32
"""Block declarations answered without a child that a node keeps to show (`Node.covered`)."""


@dataclass
class Node:
    """A position of the tree with its proof numbers (`pn`, `dn`), once per position
    (`ProofTable._attach`)."""

    marking: dict[str, float]
    mine: bool
    """An OR node (I move) or an AND node (the opponent answers)."""
    blocks_ok: bool = False
    """AND node right after the pass into the declare-blockers step: blocks may be declared."""
    after: str | None = None
    """AND node: the last response fired in this window (the next ones sort after it)."""
    pn: float = 1.0
    dn: float = 1.0
    evaluated: bool = False
    children: list[tuple[tuple[Step, ...], Node]] | None = None
    h_me: float | None = None
    terminal: str | None = None
    """"win", "loss", "horizon" (the turn ended without a win) or `UNSURE`."""
    outcomes: list[tuple[tuple[Step, ...], Node]] | None = None
    """A chance node (a draw I do not choose): its children, one per card that may be drawn; an
    AND node over them (`mine` is False), set when it is made."""
    sleep: frozenset[str] = frozenset()
    """Partial-order reduction (`AndOrSearch.reduce`): my moves (their action's transition) not
    played here because they commute with the moves that led here and were tried before them.
    An opponent's node passes it to its pass child."""
    held: bool = False
    """My node expanded with each move's greedy payment only, other payments held back: once every
    child is disproven it is expanded again with all of them (`AndOrSearch.defer_payments`)."""
    some_blocks: bool = False
    """An opponent's node whose block answers are the natural ones only, not every block the net
    allows (`AndOrSearch.block_sets`): a proof through it does not cover every block."""
    flags: int = -1
    """Once solved and passed to the shared table: the flags of its proof (`SOME_BLOCKS` and one
    bit per approximation place, `AndOrSearch.proof_flags`; 0 for a disproof); -1 before."""
    imported: int = -1
    """A result read from the shared table (another worker solved this position): the flags of
    that worker's proof; -1 when not imported. Such a node has no children here: the proof
    below it is the other worker's (`parallel.py` grafts it), its flags are kept here."""
    source: int = -1
    """An imported node's worker (the one that solved it)."""
    via_flags: int = 0
    """The approximation flags of the positions a loop step went through to reach this node
    (`AndOrSearch.accelerate`): they are no nodes of the tree, so their flags are kept here."""
    hkey: int = field(default=-1, repr=False, compare=False)
    """Its position's 128-bit hash (`position_hash`), the key of the transposition table and of
    the shared one; -1 before it is computed."""
    replies_checked: bool = False
    """An opponent's node whose children hold every reply the net allows (`AndOrSearch.verify`):
    every enabled response in the canonical order and, at the declare-blockers step, every block
    declaration. A later verification pass does not generate them again."""
    covered: list[tuple[tuple[Step, ...], tuple[Step, ...]]] | None = None
    """An opponent's node under `BEST_FIRST`: block declarations answered here without a child
    (`BlockOrder`): (the blocks, my passes that win after them), the first `COVERED_SHOWN` of
    them. They are replies the proof answers: `ProofTable.proof_line` lists them."""
    covered_count: int = 0
    """How many block declarations were answered here without a child (all of them, shown or not)."""
    parents: list[Node] = field(default_factory=list, repr=False, compare=False)
    """The nodes that have this one as a child: one position reached by several move orders is
    one node with several parents, and a change of its numbers is passed to each of them."""
    cut: bool = False
    """Its disproof (dn = 0) rests on a cut somewhere below it (`DISPROOF_SOURCES` other than
    `REAL`: a cycle cut, a relaxation whose inf proves nothing, my moves filtered down to none,
    the turn's end with a later win left): not a proof of the loss (`UNPROVEN`). An OR node is
    cut when any child's disproof is; an AND node takes the flag of its disproven children (cut
    only when every disproven child is). Kept on the node, so the transposition table never
    hands it out as a proven disproof, and it is never published."""
    loops: frozenset[int] | None = None
    """The children (their `id`) that led back to a node on the search's path when the search
    came down through here with nothing else open (`AndOrSearch._run`): counted as cut losses
    (`cut`) unless proven. None: no such child."""

    @property
    def proven(self) -> bool:
        return self.pn == 0

    @property
    def disproven(self) -> bool:
        return self.dn == 0


class BlockWalk:
    """The block declarations at one opponent's node, enumerated a few at a time across
    verification passes (`AndOrSearch._next_block_set`): the depth-first walk of
    `AndOrSearch._every_block_set`, in its order, stopped and resumed. `walked` counts the sets
    settled so far; `finished` once each was taken."""

    def __init__(self, node: Node, order: list[Transition]) -> None:
        self.node = node
        self.order = order
        self.stack: list[tuple[dict[str, float], int, tuple[Step, ...]]] = [(dict(node.marking), 0, ())]
        self.ready: deque[tuple[tuple[Step, ...], dict[str, float]]] = deque()
        self.seen: set[Any] = set()
        self.walked = 0
        self.finished = False
        self.unsure: deque[tuple[Step, ...]] = deque()
        """The declarations I win if they only pass, while they have another reply on the way: given to the
        search once the others are answered (`BlockAnswers._unsure_replies`), `batch` at a time."""
        self.batch = UNSURE_BATCH


class BestWalk:
    """The block declarations at one opponent's node, best defence first
    (`BlockOrder._next_best_block_set`), resumed across verification passes.

    Past the verification's cap they are enumerated lazily: `heap` holds, by decreasing
    priority, the declarations found (an entry to give: its priority is its own score, the sum
    of its blocks' `gains`) and the groups of declarations not opened yet (every declaration
    that extends one: its priority is a bound on their scores), each as the blocks fired from
    the node's marking, never a marking. Under the cap `ready` holds them all, sorted by the
    defender's value of the position after combat. `classes` are the outcomes (the marking as
    combat ends) already answered here; `unsure` and `batch` are `BlockWalk`'s."""

    def __init__(self, node: Node, order: list[Transition], gains: list[float],
                 takes: list[tuple[tuple[str, float], ...]], blockers: tuple[str, ...] | None) -> None:
        self.node = node
        self.order = order
        self.gains = gains
        self.takes = takes
        """Per block of `order`: the places it takes a constant number of tokens from."""
        self.blockers = blockers
        """The battlefield places the blocks take their blockers from, when every block takes
        one (then no more blocks are declared than they hold tokens); None otherwise."""
        self.heap: list[tuple[float, int, bool, int, float, tuple[Step, ...]]] = []
        """(-priority, serial, to give, first block of `order` that may follow, score, blocks)."""
        self.serial = 0
        self.ready: deque[tuple[tuple[Step, ...], dict[str, float]]] | None = None
        self.outcomes: dict[Any, tuple[int, dict[str, float], tuple[Step, ...]]] = {}
        """Under the cap: each declaration's outcome (`BlockOrder._block_outcome`), by its
        position, until it is taken."""
        self.seen: set[Any] = set()
        self.classes: set[Any] = set()
        self.walked = 0
        self.finished = False
        self.unsure: deque[tuple[Step, ...]] = deque()
        self.batch = UNSURE_BATCH


@dataclass
class AdversarialResult:
    """What one search returns: the proof search's verdict and line, or the expectimax's values."""

    mode: str
    """"pns" or "expectimax"."""
    status: str
    """pns: "proven", "disproven" (with proof), "unproven" (a disproof that rests on a cut: no
    proof of the loss, `UNPROVEN`), "budget"; expectimax: "done" or "budget" (best line so far)."""
    line: list[tuple[tuple[Step, ...], str]] = field(default_factory=list)
    """The principal line: (steps, "me" or "them"), the opponent's moves being the responses the
    line was checked against (a pass when it passes)."""
    responses: list[dict[str, Any]] = field(default_factory=list)
    """At the first AND node of the line: every response considered, with its value or status."""
    root: Node | None = None
    value: float | None = None
    moves: list[dict[str, Any]] = field(default_factory=list)
    """expectimax: each root move with its expected P(win) and the answer it fears most."""
    nodes: int = 0
    evaluations: int = 0
    seconds: float = 0.0
    h_me_ms: list[float] = field(default_factory=list)
    h_opp_ms: list[float] = field(default_factory=list)
    landmarks: list[str] = field(default_factory=list)
    verified: bool | None = None
    """pns, "proven": True when the proof was checked against every reply the net allows (a
    verification pass added none), False when a cap or the budget stopped the check first (the
    proof covers the replies the pruned search considered). None: not checked (off, or no proof)."""
    verify: dict[str, Any] = field(default_factory=dict)
    """The verification's counts: passes, replies added, proofs that fell (a pass left the root
    unproven), the seconds spent from the first proof on."""
    disproofs: dict[str, int] = field(default_factory=dict)
    """pns: the disproven leaves of the search by source (`DISPROOF_SOURCES`, `AndOrSearch.disproofs`)."""

    def to_dict(self) -> dict[str, Any]:
        return {"mode": self.mode, "status": self.status, "nodes": self.nodes, "evaluations": self.evaluations,
                "ms": round(1000 * self.seconds, 2), "value": self.value, "verified": self.verified,
                "verify": self.verify, "disproofs": self.disproofs,
                "line": [[side, [f"{s.transition}x{s.times}" if s.times > 1 else s.transition for s in steps]]
                         for steps, side in self.line],
                "responses": self.responses,
                "moves": [{k: v for k, v in m.items() if not k.startswith("_")} for m in self.moves[:12]],
                "landmarks": self.landmarks[:20]}

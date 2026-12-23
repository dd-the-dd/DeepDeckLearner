"""The adversarial search's state: what one search holds about a net, and how it reads a position.

Owns `SearchState`, the base of `AndOrSearch`: its construction from a net (both sides' move
generators, the relevance filters, the indexes of the opponent's responses, every setting and
counter of the layers above), the cached relaxed h, the game's end (`terminal`), a position's
key in the transposition table (`position_hash`, without the net's dead places) and the memory
budget (`default_memory_mb`). The layers above add behaviour, never state.
"""

from __future__ import annotations

import math
import os
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from .holdings import Holdings
from .landmarks import arcs_of
from .loop_steps import LOOP_K_MAX, LoopBudget
from .mover import Mover, base_id, unlockers
from .petri import (
    STEPS,
    Lin,
    PetriNet,
    Transition,
    block_requirements,
    dead_places,
    instant_window,
    phase_place,
    unsure_places,
)
from .proof_tree import APPROX, APPROX_BITS, BestWalk, BlockWalk, Node
from .relaxed import CHOICES, HResult, Relaxation
from .search import Step, marking_key

KEY_SEEDS = ("phase:", "held:", "stack:", "lib:", "libSeen:", "hand:")
"""Places the search reads by name, never left out of the table's key (`AndOrSearch._dead`)."""
CARD_VALUE = 0.05
"""Equity of a card in hand when the agent gives none (the order of `ZoneValuer.mean_draw`)."""
H_CACHE = 20000
"""Relaxed evaluations kept per search (a full cache is cleared)."""
MEMORY_FRACTION = 0.7
"""A search's default memory budget: this share of the machine's physical memory, over the
processes searching at once (`AndOrSearch.memory_mb`, `DEEPDECK_PROOF_MEMORY_MB` overrides)."""
MEMORY_SOFT = 0.85
"""Past this share of its budget a search clears its caches (relaxed evaluations, settled
markings) once; at the budget it stops with the status "budget"."""
_M64 = (1 << 64) - 1
"""The low 64 bits of a hash (`position_hash`)."""
VERIFY_PASSES = 64
"""Verification passes over one proof (`AndOrSearch.prove`, `verify_proofs`) before the proof is
reported unverified."""
VERIFY_REPLIES = 20000
"""Replies the verification may add to one search's tree before the proof is reported unverified."""
VERIFY_BLOCK_SETS = 4096
"""Block declarations the verification enumerates at one node (where the search took the natural
ones only) at once; past it, it walks them in chunks of this many, one chunk per pass, each set
settled through combat damage (`AndOrSearch.missing_replies`)."""
VERIFY_WALK_SHARE = 0.25
"""The share of a `prove` call's `max_seconds` the walk through block declarations may take
(`AndOrSearch.verify_walk_share`): past it the walk stops and the proof is reported unverified."""
MAX_BLOCK_SETS = 256
"""Past this many distinct block declarations at one AND node, only the natural ones are searched
(`AndOrSearch._natural_block_sets`), and a proof through it is marked (`AndOrSearch.sound`)."""
DECLARED = "declared"
"""`SearchState.block_order`: the block declarations in the enumeration's order, each one a reply."""
BEST_FIRST = "best-first"
"""`SearchState.block_order`: the block declarations best defence first, one reply per outcome
(`block_order.py`)."""
BLOCK_ORDER_NAMES = (DECLARED, BEST_FIRST)
MATERIAL = "material"
"""`SearchState.block_value_name`: a block's value read from the marking after combat alone."""
RELAXED = "relaxed"
"""`SearchState.attack_order`: a node's first proof number is its relaxed h, as it is."""
GUARANTEED_DAMAGE = "guaranteed-damage"
"""`SearchState.attack_order`: the relaxed h discounted by the share of the defender's life an
all-out attack from the node takes against its best block (`damage_through.py`)."""
ATTACK_ORDER_NAMES = (RELAXED, GUARANTEED_DAMAGE)
WALK = "walk"
"""`SearchState.reply_order`: a proof is checked against the block declarations in the walk's order."""
STRONGEST = "strongest"
"""`SearchState.reply_order`: the declarations that let the least damage through first."""
REPLY_ORDER_NAMES = (WALK, STRONGEST)
STRONGEST_REPLIES = 8
"""Block declarations the verification tries first at a node under `STRONGEST`."""
PROOF_GATE = 3
"""The strongest block declarations a proof must survive at each of its combat nodes when the
gate is on with no count given (`DEEPDECK_PROOF_GATE=on`)."""


def default_block_order() -> str:
    """`DEEPDECK_BLOCK_ORDER` when it names an order (`BLOCK_ORDER_NAMES`), else `DECLARED`."""
    told = os.environ.get("DEEPDECK_BLOCK_ORDER", "")
    return told if told in BLOCK_ORDER_NAMES else DECLARED


def default_attack_order() -> str:
    """`DEEPDECK_ATTACK_ORDER` when it names an order (`ATTACK_ORDER_NAMES`), else `RELAXED`."""
    told = os.environ.get("DEEPDECK_ATTACK_ORDER", "")
    return told if told in ATTACK_ORDER_NAMES else RELAXED


def default_reply_order() -> str:
    """`DEEPDECK_REPLY_ORDER` when it names an order (`REPLY_ORDER_NAMES`), else `WALK`."""
    told = os.environ.get("DEEPDECK_REPLY_ORDER", "")
    return told if told in REPLY_ORDER_NAMES else WALK


def default_proof_gate() -> int:
    """`DEEPDECK_PROOF_GATE`: a count of replies (0: off), or "on" for `PROOF_GATE`; else 0."""
    told = os.environ.get("DEEPDECK_PROOF_GATE", "").strip().lower()
    if told in {"on", "true"}:
        return PROOF_GATE
    return int(told) if told.isdigit() else 0


def position_hash(key: tuple[tuple[str, float], ...], mine: bool, blocks_ok: bool, after: str | None,
                  chance: bool) -> int:
    """A position (a marking's `marking_key` and the node's side, window and kind) as a 128-bit
    integer: two 64-bit hashes over the fields in two orders (the key's pairs reversed in the
    second), so a collision of one is not one of the other. Strings hash with the process's
    salt: processes that share `PYTHONHASHSEED` hash alike (`parallel.py`)."""
    first = hash((key, mine, blocks_ok, after or "", chance))
    second = hash((chance, after or "", blocks_ok, mine, key[::-1]))
    return (first & _M64) << 64 | (second & _M64)


def default_memory_mb(processes: int = 1) -> float:
    """A memory budget per process (MiB): `DEEPDECK_PROOF_MEMORY_MB` when set, else
    `MEMORY_FRACTION` of the machine's physical memory over the `processes` searching at once."""
    told = os.environ.get("DEEPDECK_PROOF_MEMORY_MB")
    if told:
        return float(told)
    import psutil

    return MEMORY_FRACTION * psutil.virtual_memory().total / 2**20 / max(1, processes)


class SearchState:
    """One search's state over one net, for one player against one opponent, and the reading of
    a position that every layer of `AndOrSearch` shares."""

    def __init__(self, net: PetriNet, player: str = "me", *, relaxation: Relaxation | None = None,
                 opponent_relaxation: Relaxation | None = None) -> None:
        self.net = net
        self.player = player
        self.opponent = next(p for p in net.players if p != player)
        self.goal = f"Victory:{player}"
        self.their_goal = f"Victory:{self.opponent}"
        self.me = relaxation or Relaxation(net, player, budgets=True)
        self.them = opponent_relaxation or Relaxation(net, self.opponent, budgets=True)
        # my relevant choices (toward my goal) and my interaction: what takes the opponent's
        # tokens (a removal, a tap): the relaxation ignores blocks, so it never needs a removal
        owed_places = {f"edict:{self.opponent}"} | {str(t.provenance["owes"]) for t in net.transitions.values()
                                                     if t.provenance.get("owes") and t.side == self.opponent}
        every = net.moves()  # a move's payments too (`petri_net.Moves`): these sets hold ids
        self.interaction = {t.id for t in every
                            if t.kind in CHOICES and t.side == player
                            and (any(p.split(":")[1:2] == [self.opponent] and p.startswith(("bf:", "new:"))
                                     for p, _ in t.inputs)
                                 or any(p in owed_places for p, _ in t.outputs))}
        # and what keeps me alive: the relaxation never removes a token, so I never lose there and
        # a move that only puts my loss further away (life gained before I pay life) is not on its
        # route; my choices that grow a place my loss thresholds count against the loss stay,
        # offered only while my loss is near (`threatened`)
        safe = {place for t in net.transitions.values() if t.kind == "lose" and t.side == player
                for g in t.guards if g.op == ">=" and isinstance(g.rhs, Lin)
                for c, place, _ in g.rhs.terms if c > 0}
        self.survival = {t.id for t in every
                         if t.kind in CHOICES and t.side == player and any(p in safe for p, _ in t.outputs)}
        self.survival_only = {t.id for t in every if t.id in self.survival and t.id not in self.interaction
                              and base_id(t) not in self.me.compiled}
        """The survival moves no other reason keeps: held out while nothing threatens me."""
        self.unlockers = unlockers(net, player)
        """My moves that take one of my own permanents away to open something (`unlockers`): the
        relaxation never takes a token away, so it never needs them."""
        self.my_moves = Mover(net, player, relevant=set(self.me.compiled) | self.interaction | self.survival
                              | self.unlockers, own_turn_moves=True, likely_only=True)
        self.all_my_moves = Mover(net, player, relevant=None, own_turn_moves=True, likely_only=True)
        """Every choice of mine, relevant to my goal or not: the expectimax's root (so a move of
        Playbook v2's that does not lead to my goal is valued too)."""
        self.their_moves = Mover(net, self.opponent, relevant=None, own_turn_moves=False, likely_only=True)
        self._owed = [t for t in net.transitions.values()
                      if (t.provenance.get("edict") or t.provenance.get("owes")) and not t.urgent
                      and t.side == self.opponent]
        """The opponent's choices they owe: the sacrifice an edict makes them choose (`edicts`), and
        any other pick of theirs a move of mine leaves them (provenance `owes`: its place, as the
        creature an Aura of theirs I return enchants): theirs to make, an AND node."""
        self._owed_places = sorted(owed_places)
        self.their_arcs = {t.id: arcs_of(t) for t in self.their_moves.choices}
        """Each response's taken and grown places, for `Landmarks.touches` at every AND node."""
        self._taking: dict[str, list[int]] = defaultdict(list)
        self._growing: dict[str, list[int]] = defaultdict(list)
        self._their_order = {t.id: i for i, t in enumerate(self.their_moves.choices)}
        window = instant_window(self.opponent)
        self._their_instant = [i for i, t in enumerate(self.their_moves.choices)
                               if t.kind == "activate" and any(p == window for p, _ in t.reads)]
        """The opponent's activated abilities at instant speed (CR 602.2: whenever they have
        priority): answers at every AND node, whatever places they touch."""
        for i, t in enumerate(self.their_moves.choices):
            taken, grown = self.their_arcs[t.id]
            for place in taken:
                self._taking[place].append(i)
            for place in grown:
                self._growing[place].append(i)
        held_targets = {place for steps in net.resolvers.values() for t in steps if t.kind == "resolve"
                        for place, _ in (*t.inputs, *t.reads) if not place.startswith(("held:", "stack:"))}
        self._against_held: list[int] = sorted({i for place in held_targets for i in self._taking.get(place, ())})
        """The opponent's moves that take a place a move waiting on the stack resolves on (its
        target): answers at an AND node while one waits, whatever my plan needs."""
        self._h: dict[tuple[str, tuple[tuple[str, float], ...]], HResult] = {}
        self.h_me_ms: list[float] = []
        self.h_opp_ms: list[float] = []
        self.evaluations = 0
        self.holdings: Holdings | None = None
        """The opponent's hidden cards (None: full information, its hand is in the marking)."""
        self.card_value = CARD_VALUE
        """Equity of one card in hand (the mean value of a draw, `ZoneValuer.mean_draw`)."""
        self.pass_turn = float(2 * len(STEPS))
        """The passes in one round: h counts them, so h / pass_turn is a number of turns."""
        self.root_part: tuple[int, int] | None = None
        """(k, n): the root keeps only its children k, k + n, k + 2n, ... (a worker's share of a
        root split, `parallel.py`). A proof is still a full proof; a disproof is of the share."""
        self.shuffle: int | None = None
        """A seed: each expanded node's children in a shuffled order (a portfolio worker's
        search, `parallel.py`). Equal numbers then pick another child first."""
        self.held_back = False
        """Whether the last `my_children(greedy_only=True)` left out a payment."""
        self.blocks_complete = True
        """Whether the last `block_sets` gave every block the net allows."""
        self.max_block_sets = MAX_BLOCK_SETS
        """Past this many distinct block declarations at one node, only the natural ones."""
        self._blocks: list[Transition] = [t for t in self.their_moves.choices if t.kind == "block"]
        """The defender's block transitions."""
        self._block_needs: dict[str, frozenset[str]] | None = None
        """Each block's places that it needs a token from and that no block writes (computed once)."""
        self._block_places: frozenset[str] | None = None
        """Every place a block reads or writes (`_block_places_of`, computed once)."""
        self._declared: dict[tuple[Any, int], list[tuple[tuple[Step, ...], dict[str, float]]] | None] = {}
        """`_block_declarations` by the marking on the blocks' places and the cap."""
        self._declared_size = 0
        """Declarations held in `_declared` (a None counts one)."""
        self.block_declarations = 0
        """Distinct block declarations the last `_block_declarations` built: at most its cap + 1
        (it stops there), 0 when its answer came from the cache."""
        passing = net.transitions.get(f"pass:{player}:declareBlockers")
        required = block_requirements(net, player) if passing else []
        self._must_block = [g for g in (passing.guards if passing else []) if g in required]
        """The block requirements (`petri.block_requirements`: an attacker that must be blocked
        is, every creature able to block one that all must block does): the defender's
        declaration ends only once they hold."""
        self.defer_payments = True
        """A node of mine is expanded first with each move's greedy payment; the others are added
        only if every child is disproven (a proof stands as it is; a disproof has tried every
        payment). The other payments include a move paying its generic with one colour first
        (`@gen:`, `generic_splits`). Off: every payment at once."""
        self.stop: Callable[[], bool] | None = None
        """Asked every `STOP_EVERY` nodes: True ends the search (another worker proved it)."""
        self._root: Node | None = None
        self.reduce = False
        """Partial-order reduction of my moves (off by default): two moves of mine that are
        independent (neither changes a place the other reads or changes, mana and step places
        included) and reach the same position in either order are searched in one order only (a
        sleep set, kept through the opponent's pass). Only my moves are left out, so a proof is a
        proof; a disproof may not be (the opponent may answer between the two moves, in a window
        only the other order has), and is reported as "budget"."""
        self.slept = 0
        """Moves of mine left out by the reduction in the last `prove`."""
        self._step_arcs: dict[str, tuple[frozenset[str], frozenset[str]]] = {}
        """Each transition's changed and read places, for the reduction (`_arcs`, computed once)."""
        self.shared: Any = None
        """A table of solved positions shared with other workers (`shared_table.SharedTable`,
        set by `parallel.py`): each position this search solves is published there, and a
        position found there is taken as solved, its flags kept (`Node.imported`)."""
        self.approx_places = sorted(p for p in net.places if p.startswith(APPROX))
        """The net's approximation places, in a fixed order: place i is flag bit 1 + i."""
        self._approx_bits = [(p, 2 << min(i, APPROX_BITS - 1)) for i, p in enumerate(self.approx_places)]
        self.unsure = unsure_places(net)
        """Those that may favour me: a position holding one is never won (`ProofTable._init`)."""
        unsure = set(self.unsure)
        self._their_unsure = [i for i, t in enumerate(self.their_moves.choices)
                              if any(p in unsure for p, _ in t.outputs)]
        """The opponent's moves that fill one: answers at every AND node, whatever they touch."""
        self._their_wards = [i for i, t in enumerate(self.their_moves.choices) if t.provenance.get("ward")]
        """The opponent's moves that prevent my damage (`petri_ward`): always answers too."""
        self._asks = sorted(p for p in net.places if p.startswith("ask:me:"))
        self._offers = [t for t in net.transitions.values() if t.provenance.get("offer")]
        """The places where a price is asked of me as an effect of theirs resolves, and my answers."""
        self._unsure_answers = [self.their_moves.choices[i] for i in self._their_unsure]
        self.memory_mb: float | None = None
        """The process's memory budget in MiB (None: `default_memory_mb()`): near it the search
        clears its caches, at it the search stops with the status "budget" (never a MemoryError)."""
        self.memory_stopped = False
        """Whether the last `prove` stopped on its memory budget (or on a MemoryError)."""
        self.collisions = 0
        """Positions whose hash was another position's in the table (kept apart, never merged)."""
        self.cuts = 0
        """Cycle cuts in the last `prove` (a node with only cycles left, `_run`). Each is kept
        on its node (`Node.loops`) and passed up (`Node.cut`): a disproof that rests on one is
        `UNPROVEN` and never published (proofs still are: a cut only ever withholds a proof)."""
        self.disproofs: Counter[str] = Counter()
        """The disproven leaves of the last `prove` by source (`DISPROOF_SOURCES`): every source
        but `REAL` is a cut (`Node.cut`)."""
        self._requests: dict[str, list[Transition]] | None = None
        """Each request's place and the transitions that serve it (`unserved`, computed once)."""
        self._every_move: Mover | None = None
        """My moves with nothing filtered out (only the Engine's refused ones, `banned`): whether
        a node of mine left with no move had a legal one (`_filtered_out`)."""
        self.dead_keys = True
        """The table's key leaves out the net's dead places (`_key`); off: the whole marking."""
        self._dead_set: frozenset[str] = frozenset()
        self._dead_for: tuple[int, bool] = (-1, False)
        self.verify_proofs = True
        """Check each proof against every reply the net allows (`verify`) and, when a reply the
        pruned search left out breaks it, search on with that reply added, until a pass adds
        nothing (`AdversarialResult.verified`). Off: the proof covers the replies considered."""
        self.verify_passes = VERIFY_PASSES
        self.verify_replies = VERIFY_REPLIES
        self.verify_block_sets = VERIFY_BLOCK_SETS
        self._every_reply: Mover | None = None
        """The opponent's moves with nothing left out (`likely_only` off): the verification's."""
        self._stops: dict[str, tuple[list[Transition], list[Transition]]] = {}
        self._walks: dict[int, BlockWalk] = {}
        """Each capped opponent's node's walk through its block declarations (`missing_replies`),
        by the node's id (the walk keeps the node: an id reused by another node starts over)."""
        self.walked = 0
        """Block declarations the verification settled through combat damage (`missing_replies`)."""
        self.verify_walk_share = VERIFY_WALK_SHARE
        """The share of `prove`'s `max_seconds` the block walk may take (when `walk_budget` is None)."""
        self.walk_budget: float | None = None
        """When set, the seconds the block walk may take in all, `walk_spent` included: a caller
        that resumes `prove` several times for one decision sets it (and `walk_spent` to 0) once,
        so the rounds share one walk budget. None: each `prove` walks for its own share."""
        self.walk_spent = 0.0
        """Seconds the block walk took so far (since the last `prove` when `walk_budget` is None)."""
        self._walk_limit = math.inf
        self._walk_began = 0.0
        self.walk_capped = False
        """Whether the last `prove`'s block walk stopped at its time budget (`missing_replies`)."""
        self._attacked: dict[str, str] = {}
        """Each block transition's attacker kind (`block_parts`)."""
        self.block_order = default_block_order()
        """How the opponent's block declarations are answered (`block_order.py`): `DECLARED`
        (the default: the enumeration's order, each declaration a reply of its own) or
        `BEST_FIRST` (the defender's best blocks first, the declarations that leave the same
        position as combat ends answered by one reply). `DEEPDECK_BLOCK_ORDER` sets the default."""
        self.block_value_name = MATERIAL
        """What a block is worth to the defender past its survival (`BlockOrder.block_value`):
        `MATERIAL`, or the name of the evaluator `block_evaluator` was taken from."""
        self.block_evaluator: Callable[[Mapping[str, float], Mapping[str, float]], float] | None = None
        """My P(win) at a position, given the position before the blocks (an `Evaluator`'s
        `win_probability`): when set, a block's value to the defender is one minus it
        (`components.best_first_blocks` sets it). None: the marking's own counts."""
        self.attack_order = default_attack_order()
        """A node's first proof number (`damage_through.py`): `RELAXED` (the default: its relaxed
        h) or `GUARANTEED_DAMAGE` (h discounted by the share of the defender's life an all-out
        attack from the node takes whatever they block, so my lines that get more damage through
        are tried first). `DEEPDECK_ATTACK_ORDER` sets the default."""
        self.reply_order = default_reply_order()
        """The order a proof is checked against block declarations in: `WALK` (the default) or
        `STRONGEST` (the `strongest_replies` declarations that let the least damage through come
        first, then the walk: an order, no declaration is left out). `DEEPDECK_REPLY_ORDER`."""
        self.strongest_replies = STRONGEST_REPLIES
        self.proof_gate = default_proof_gate()
        """0 (the default): off. k: a proof must survive the k block declarations that let the
        least damage through at each of its combat nodes that searched only some blocks, before
        `prove` reports it and before the verification's walk (`AndOrSearch.gate`); one that does
        not is unproven again and the search goes on. `DEEPDECK_PROOF_GATE` sets the default."""
        self._combat: Any = None
        """My combat as the bound reads it (`combat_bound.CombatModel`), built on first use."""
        self._attack_values: dict[tuple[tuple[str, float], ...], float | None] = {}
        """`attack_value` by marking (a full cache is cleared, as `_h`)."""
        self._strongest_given: dict[int, tuple[Node, int]] = {}
        """Each opponent's node whose strongest block declarations were given, with how many, by
        the node's id (as `_walks`)."""
        self.gate_checked = 0
        """Combat nodes the gate checked in the last `prove` (and the commit after it)."""
        self.gate_rejected = 0
        """Proofs the gate sent back to the search."""
        self.gate_ranks: Counter[int] = Counter()
        """The rank (1: the strongest) of the first reply that beat each rejected proof."""
        self.bound_abstained: Counter[str] = Counter()
        """Combat positions where the bound gave no answer, by the primitive it did not
        understand (`combat_bound.CombatModel.abstains`): there the search did as without it."""
        self._gate_refused: dict[int, Node] = {}
        """The root's moves a proof the gate rejected went through (by the child's id): not
        played as the move closest to a proof (`gated_most_proving_move`)."""
        self._gate_root: Node | None = None
        self._best_walks: dict[int, BestWalk] = {}
        """Each capped opponent's node's best-first walk through its block declarations
        (`BlockOrder._best_answers`), by the node's id (as `_walks`)."""
        self.block_classes = 0
        """Block declarations that became a reply of the tree under `BEST_FIRST`: one per
        outcome (the marking as combat ends), and each one no outcome could be read for."""
        self.block_covered = 0
        """Block declarations answered under `BEST_FIRST` with no position of their own to
        solve: those I win by passing (the opponent's only reply at each window being the pass),
        and those that leave an outcome another declaration already brought."""
        self.accelerate = os.environ.get("DEEPDECK_LOOP_ACCELERATION", "") == "1"
        """Loop acceleration (off by default, `DEEPDECK_LOOP_ACCELERATION=1` turns it on): a cycle
        of my moves that leaves every place it changes higher (a pump, `_pump_delta`) is learned
        from the descent path (`_learn`), and every node of mine where it can run gets one more
        child: the position after the cycle played K times for real (`_macro`), the opponent's
        only reply at each of its windows being the pass. K is the smallest count past which the
        relaxed h (without the pumps) of the predicted position stops improving (`_choose_k`); a
        disproven loop child brings one with 2K (`_escalate`), up to `loop_k_max`. A loop child only
        adds a move, so a proof through it is a proof (its positions are real) and it never makes a
        disproof. The net adversary agent turns it on (its follower plays a loop step one iteration
        at a time, `AdversarialPlannerAgent.loop_acceleration`)."""
        self.loop_k_max = LOOP_K_MAX
        self.loop_budget: LoopBudget | None = None
        """What the Engine lets the follower play (`LoopBudget`): each loop step is capped by its
        body's cost (`loop_limit`), and a proof whose loops do not fit is not played
        (`loops_fit`). None: `loop_k_max` only."""
        self._pumps: dict[str, tuple[tuple[Step, ...], ...]] = {}
        """The pumping cycles learned (`_learn`), by loop step id: offered at every node of mine,
        and run by my relaxed h (`Relaxation.set_pumps`)."""
        self._growth: dict[str, tuple[str, ...]] = {}
        """The places each pump grows (`_pump_delta` where it was learned)."""
        self._their_reads: frozenset[str] | None = None
        """The places a move of the opponent's reads (`_their_count`)."""
        self._escalated: set[tuple[int, str, int]] = set()
        """(node, loop, K) whose disproof already brought a loop child with more iterations."""
        self._disproved = False
        """Whether a node expanded in this search is disproven: a pump learned after it may be a
        child that node lacks (`_loop_cut`)."""
        self._loop_cut = False
        """A disproof in the kept tree may rest on loop acceleration's limits: a pump learned
        after a node was disproven (`_learn`), or a disproven loop child already at `loop_k_max`
        (`_escalate`). Like a cut below the root (`Node.cut`), it makes a disproof `UNPROVEN`
        (`verdict`) and keeps it unpublished (`_publish`); proofs still stand."""
        self._horizon = True
        self._my_ids: frozenset[str] | None = None
        self._reply_choices: list[Transition] | None = None
        self._their_place_known: dict[str, bool] = {}
        """Whether a place is the opponent's (`_their_place`), by place."""
        self._table: dict[Any, Node] = {}
        """The transposition table of the kept tree: each position's node by its key (`_key`)."""
        self._tree: tuple[frozenset[str], bool, Holdings | None] | None = None
        """What the kept tree was searched under (my moves left out, the horizon, the holdings):
        `prove(resume=True)` goes on from it only under the same. None: no tree to resume."""
        self.propagated = 0
        """Node updates passed up after the expansions of the last `prove`."""
        self.resumed = False
        """Whether the last `prove` went on from the kept tree."""
        self.expanded = 0
        """Nodes expanded by the last `prove` (also when it stopped on a MemoryError)."""

    # -- evaluations, cached per marking

    def h(self, marking: Mapping[str, float], *, theirs: bool = False, plain: bool = False) -> HResult:
        """The relaxed h (`Relaxation.evaluate`), mine or `theirs`; `plain`: mine without the
        pumps learned (`_teach`)."""
        plain = plain and not theirs and bool(self.me.pumps)
        key = ("them" if theirs else "plain" if plain else "me", marking_key(marking))
        cached = self._h.get(key)
        if cached is not None:
            return cached
        started = time.perf_counter()
        result = self.them.evaluate(marking) if theirs else self.me.evaluate(marking, not plain)
        (self.h_opp_ms if theirs else self.h_me_ms).append(1000 * (time.perf_counter() - started))
        self.evaluations += 1
        if len(self._h) >= H_CACHE:
            self._h.clear()  # a full cache starts over (the entry just computed is kept below)
        self._h[key] = result
        return result

    def my_turn(self, marking: Mapping[str, float]) -> bool:
        return any(marking.get(phase_place(self.player, s), 0.0) >= 1 for s in STEPS)

    def terminal(self, marking: Mapping[str, float], *, horizon: bool) -> str | None:
        """"win" once my `Victory` token is there, or once every opponent has lost while I have
        not: the game is over (CR 104.2a), and `claim` only moves the token, so a line need not
        spend a move on it."""
        if marking.get(self.goal, 0.0) >= 1:
            return "win"
        if marking.get(self.their_goal, 0.0) >= 1 or marking.get(f"Lost:{self.player}", 0.0) >= 1:
            return "loss"
        if all(marking.get(f"Lost:{q}", 0.0) >= 1 for q in self.net.players if q != self.player):
            return "win"
        if horizon and not self.my_turn(marking):
            return "horizon"
        return None

    def unsure_of(self, marking: Mapping[str, float]) -> str | None:
        """The first approximation that may favour me and that the way to `marking` rests on, or
        None. Its token never leaves, so the end of a line shows it."""
        return next((p for p in self.unsure if marking.get(p, 0.0) > 0), None)

    def asked(self, marking: Mapping[str, float]) -> bool:
        """Is a price asked of me (`petri_ward`)? I answer before anything else happens."""
        return any(marking.get(p, 0.0) > 0 for p in self._asks)

    def unsure_answer(self, marking: Mapping[str, float]) -> dict[str, float]:
        """The approximation a move of the opponent's possible at `marking` rests on, as the token
        it fills: for a win of mine the net reaches in one step (a spell with no answer it knows of
        does not wait on the stack), while they had priority before it. Empty when they have none."""
        if not self._unsure_answers:
            return {}
        for _, child in self.their_moves.moves(marking, choices=self._unsure_answers, forced=False):
            if (place := self.unsure_of(child)) is not None:
                return {place: 1.0}
        return {}

    # -- my moves a search leaves out, and the opponent's it never does

    def threatened(self, marking: Mapping[str, float]) -> bool:
        """Is my loss near, so a move that only keeps me alive is worth a try (`survival`)? Either
        my own relevant moves can cost me the life I have left (each card's dearest move, added
        up: an ability that makes me pay life, a sweep that hits me too), or the opponent's relaxed
        plan wins within one round."""
        me = self.player
        left = marking.get(f"startLife:{me}", 0.0) + marking.get(f"lifeGained:{me}", 0.0) - \
            marking.get(f"lifeLost:{me}", 0.0)
        dearest: dict[str, float] = {}
        for t in self.my_moves.choices:
            cost = sum(w.constant() or 0.0 for p, w in t.outputs if p == f"lifeLost:{me}")
            key = str(t.card or t.id)
            dearest[key] = max(dearest.get(key, 0.0), cost)
        if sum(dearest.values()) >= left:
            return True
        return self.h(marking, theirs=True).h <= self.pass_turn

    def ban(self, transitions: Iterable[str]) -> None:
        self.my_moves.banned = set(transitions)
        self.all_my_moves.banned = set(transitions)

    def _reply_mover(self) -> Mover:
        """The opponent's moves with nothing left out: the verification's reply generator."""
        if self._every_reply is None:
            self._every_reply = Mover(self.net, self.opponent, relevant=None, own_turn_moves=False)
        return self._every_reply

    # -- a position's key in the transposition table

    def _key(self, node: Node) -> int:
        """The node's position as a 128-bit hash (`position_hash`), computed once: its marking
        without the net's dead places (`_live_key`), side, window and kind. The table keys nodes by
        it (a hash is 16 bytes where the marking's key tuple is kilobytes); a hit is checked
        against the same reduced position (`_same`), so two positions that differ on a live place
        are never merged, and two that differ only on dead places are one node."""
        if node.hkey < 0:
            node.hkey = position_hash(self._live_key(node), node.mine, node.blocks_ok, node.after,
                                      node.outcomes is not None)
        return node.hkey

    def shared_key(self, node: Node) -> int:
        """The key of the table shared by parallel workers: `_key` (the workers share one string
        hash salt and one net, so a position hashes alike in each)."""
        return self._key(node)

    def _same(self, a: Node, b: Node) -> bool:
        """The same position as `_key` reads it: live marking, side, window and kind."""
        return (a.mine == b.mine and a.blocks_ok == b.blocks_ok and a.after == b.after
                and (a.outcomes is None) == (b.outcomes is None) and self._live_key(a) == self._live_key(b))

    def _live_key(self, node: Node) -> tuple[tuple[str, float], ...]:
        """The node's `marking_key` without its dead places (`dead_places`: no transition that
        can change the outcome reads them), so positions that differ only there are one node."""
        dead = self._dead()
        key = marking_key(node.marking)
        if dead:
            key = tuple(item for item in key if item[0] not in dead)
        return key

    def _dead(self) -> frozenset[str]:
        """`dead_places` of the net, computed again when transitions are added. Seeds: the places
        the search reads by name (steps, moves waiting on the stack, libraries and hands for the
        chance nodes and holdings), and the approximation places (`approx…`) a proof's flags are
        read from (`_own_flags`), so a proof never stands for a position whose approximations differ."""
        size = (len(self.net.transitions), self.dead_keys)
        if self._dead_for != size:
            dead = dead_places(self.net, (*KEY_SEEDS, APPROX)) if self.dead_keys else frozenset()
            if dead != self._dead_set and self._tree is not None:
                self._tree = None  # the kept tree's keys read other places: it is not resumed
            self._dead_set = dead
            self._dead_for = size
        return self._dead_set

    # -- memory

    def _memory(self) -> float:
        """The process's memory in MiB: its private (committed) bytes where the system reports
        them (what runs out first on Windows), else its resident set."""
        import psutil

        info = psutil.Process().memory_info()
        return float(getattr(info, "private", info.rss)) / 2**20

    def clear_caches(self) -> None:
        """Drop the caches (relaxed evaluations, settled markings, block declarations): they fill
        again on demand."""
        self._h.clear()
        self._attack_values.clear()
        self._declared.clear()
        self._declared_size = 0
        for mover in (self.my_moves, self.all_my_moves, self.their_moves):
            mover._settled.clear()

    def _over_memory(self, state: dict[str, Any]) -> bool:
        """Whether the search must stop on its memory budget (clearing the caches first, once)."""
        budget = float(state["budget"])
        used = self._memory()
        if used >= MEMORY_SOFT * budget and not state["cleared"]:
            state["cleared"] = True
            self.clear_caches()
            return False
        return used >= budget

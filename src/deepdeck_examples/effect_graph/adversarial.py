"""AND-OR search over the v2 Petri net: my moves (OR nodes) against the opponent's responses (AND).

Playbook v3's A* (`search.py`) assumes a passive opponent: it never blocks or activates. This
module adds the opponent's side, on the same net, in two modes on one move generator:

- **Proof-number search** (Allis 1994), binary: is there a move of mine such that for every
  response I win before the turn ends? A proof is a tree (one move per OR node, every response at
  each AND node); a disproof says no line wins against every response considered.
- **Expectimax** (*-minimax, Ballard 1983), for real games (`Expectimax`): my moves take the max,
  a draw is a chance node (each card by its copies left in the library: the hypergeometric law of
  one draw, probability 1 when one card is left), and the opponent takes its strongest answer
  among those it may hold, each hidden answer weighted by P(it holds the card) (hypergeometric
  over its unseen cards, `Holdings`), an answer it cannot pay for having probability 0. A leaf is
  an estimated P(win): the race between the two clocks (`equity.race_equity`, the board's damage
  against the life left) plus the cards in hand and in play at `ZoneValuer.mean_draw`. The relaxed
  h (`relaxed.py`, each side's own) is no score: it prunes the branches where I can no longer win,
  ranks the opponent's answers by the damage they do, and bounds a clock from below (h in rounds).

The opponent's branching is cut with landmarks (Hoffmann, Porteous and Sebastia 2004): the places
my relaxed plan uses at that node (`plan_landmarks`). A response is searched only if it consumes
or destroys one of them (takes its tokens: a block takes an attacker, a removal takes a creature),
or grows a place that hurts one of the plan's transitions (a life gain raises the loss threshold),
or is a step of the opponent's own relaxed plan (its route to steal the `Victory` token); "pass"
is always a response. A landmark in the strict sense (`verified_landmarks`) is a place whose
tokens no other route replaces: emptied, the relaxed goal is unreachable.

Moves: one of my actions (a batch counted once per number of repeats), with the mana it needs
made in the same move (`mana_macro`: the mana abilities that pay for it, greedily), so mana never
branches on its own. The opponent answers after each move of mine except an attack declaration
(declarations are one batch, answered after the pass); it may answer with several responses in a
row (in one canonical order, so a set of blocks is one branch), then passes. Blocks are answered
only right after the pass into the declare-blockers step. In the proof search a draw is mine to
choose (the best draw) only when there is no choice to make (one card name left to draw) or when
the net says I have seen and ordered the whole library left (`libSeen:{player}` at least
`lib:{player}`): otherwise the draw is a chance node, proven only when every card I may draw wins
(an AND node over the outcomes). The opponent's hand is what the net knows of it: puzzles are full
information, where everything is 0 or 1. Next: determinization (sample whole hidden hands and
vote) instead of independent per-card probabilities.

Loop acceleration (`AndOrSearch.accelerate`; off in a bare search, on in the net adversary agent,
whose follower plays a loop step iteration by iteration): a cycle of my moves after which
every live place is at least where it was and one is higher (Karp and Miller 1969's covering
test), the step and the windows unchanged, and of the opponent's places only counters none of
their moves reads grown (the life they lost, their poison: a drain loop), is a pump. Played one move at
a time, a pump run hundreds of times is a line no proof-number budget reaches. Once a pump is
seen on the descent path, each node of mine where it runs gets a loop child: the position after
it ran K times, fired for real (no symbolic marking enters the tree), the pass being the
opponent's only reply at each of its windows (checked with the verification's reply generator).
The tree records it as one step, `Step(loop_id(body), K)`, at most `LOOP_K_MAX` iterations.
A learned pump also enters the relaxed h (`Relaxation.set_pumps`): once its body is reachable, the
places it grows are unbounded and the pump costs one action, so a node from which a long loop wins
is no longer ranked as hundreds of moves away.
"""

from __future__ import annotations

import math
import os
import random
import time
from collections import Counter, defaultdict, deque
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..equity import NO_CLOCK, race_equity
from .petri import (
    BATTLEFIELD_ZONES,
    STEPS,
    Expr,
    Least,
    Lin,
    PetriNet,
    Transition,
    Unless,
    block_requirements,
    dead_places,
    instant_window,
    phase_place,
)
from .relaxed import CAPPED_EXTRAPOLATION, CHOICES, INF, HResult, Relaxation
from .search import MAX_BATCH, MAX_CHAIN, PLENTY, Step, marking_key

GENERIC_FIRST = "@gen:"
"""The id tag of a move paying its generic with one colour first (`generic_splits`): its base
move's id, then the tag and the colour."""

KEY_SEEDS = ("phase:", "held:", "stack:", "lib:", "libSeen:", "hand:")
"""Places the search reads by name, never left out of the table's key (`AndOrSearch._dead`)."""

H_CAP = 999.0
"""An unreachable goal (h = inf) ranks as this many actions (h counts the passes too: a round of
two players is 26)."""
CARD_VALUE = 0.05
"""Equity of a card in hand when the agent gives none (the order of `ZoneValuer.mean_draw`)."""
HYPOTHESES = 3
"""Hidden answers searched per opponent window: the most damaging ones it may hold."""
"""The side that moves next at a leaf is half an action closer."""
LOSS_PLACES = ("lifeLost", "poison", "libOut")
H_CACHE = 20000
"""Relaxed evaluations kept per search (a full cache is cleared)."""
SETTLE_CACHE = 50000
"""Settled markings kept per move generator (a full cache is cleared)."""
BLOCK_CACHE = 50000
"""Block declarations kept per search, on the blocks' own places (`AndOrSearch._block_declarations`;
a full cache is cleared)."""
TREE_CAP = 200000
"""Nodes a kept proof tree may hold before a search starts a new one."""
PROPAGATE_CAP = 5000
"""Node updates one expansion may pass up through the parents of shared positions."""
STOP_EVERY = 32
"""Nodes between two asks of `AndOrSearch.stop`."""
MEMORY_EVERY = 256
"""Nodes between two reads of the process's memory (`AndOrSearch.memory_mb`)."""
MEMORY_FRACTION = 0.7
"""A search's default memory budget: this share of the machine's physical memory, over the
processes searching at once (`AndOrSearch.memory_mb`, `DEEPDECK_PROOF_MEMORY_MB` overrides)."""
MEMORY_SOFT = 0.85
"""Past this share of its budget a search clears its caches (relaxed evaluations, settled
markings) once; at the budget it stops with the status "budget"."""
_M64 = (1 << 64) - 1
SHARED_PROVEN = 1
SHARED_DISPROVEN = 2
"""A solved position's status in a table shared by parallel workers (`AndOrSearch.shared`)."""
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
DISPROOF_SOURCES = (CUT, CAPPED, EXTRAPOLATION, FILTERED, HORIZON, LOOP_CUT, REAL)
"""Where a disproven leaf's dn = 0 came from (`AndOrSearch.disproofs`): `CUT` a cycle cut (`_run`),
`CAPPED` a relaxation out of layers, `EXTRAPOLATION` a relaxation's unsure extrapolation,
`FILTERED` my moves filtered down to none, `HORIZON` the turn's end with a later win still possible
in the relaxation; `REAL` a proof of the loss (a lost game, a sound inf h, no legal move, the
turn's end with no win left in the relaxation). Every source but `REAL` sets `Node.cut`, except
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
APPROX_OTHER = "approxOther"
PAYMENTS = 16
"""Distinct payments tried per move (the greedy one first)."""
PAYMENT_SLACK = 2
"""Taps a payment may have beyond the greedy one's (a filter, a source making more than one)."""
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
WALK_CHECK = 16
"""Block declarations walked between two looks at the walk's clock."""
COMBAT_PASSES = 16
"""Passes a block declaration is followed through to the end of combat (`AndOrSearch._survives_combat`)."""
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
                         "pass", "resolve"})
"""Step kinds that are no priority action of mine with an empty stack (`AndOrSearch.loop_period`):
what the Engine does by itself, and passes."""
LOOP_LOOKBACK = 32
"""Earlier nodes of mine on the descent path a node is compared with to find a pumping cycle."""
LOOP_PUMPS = 64
"""Pumping cycles one search keeps (`AndOrSearch._pumps`)."""
CONTROL_PLACES = ("phase:", "window:", "held:", "stack:", "trig:")
"""Places a pumping cycle must leave as they were: the step, the windows, nothing waiting on the
stack, no trigger waiting to go there."""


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


# -- landmarks ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Landmarks:
    """What an opponent response must touch to matter to my plan."""

    places: frozenset[str] = frozenset()
    """Places my relaxed plan uses: consumed, read or guarded by its transitions (plan landmarks)."""
    harmful: frozenset[str] = frozenset()
    """Places whose growth hurts a transition of the plan: a guard's threshold that rises with
    them (life gained against a loss), a tax term, a prohibition's inhibitor."""
    plan: frozenset[str] = frozenset()
    """The relaxed plan's transitions."""

    def touched_by(self, t: Transition) -> bool:
        return self.touches(*arcs_of(t))

    def touches(self, taken: frozenset[str], grown: frozenset[str]) -> bool:
        """`touched_by` from a transition's `arcs_of` (computed once per search)."""
        return not taken.isdisjoint(self.places) or not grown.isdisjoint(self.harmful)


def expr_places(e: Expr) -> set[str]:
    """Every place a weight reads. `Expr.places` gives the places whose growth moves it; an
    `Unless` also reads its own place (the weight drops to 0 once it holds a token)."""
    if isinstance(e, Unless):
        return {e.place} | expr_places(e.inner)
    if isinstance(e, Least):
        return expr_places(e.a) | expr_places(e.b)
    return e.places()


def arcs_of(t: Transition) -> tuple[frozenset[str], frozenset[str]]:
    """The places `t` takes tokens from (inputs, resets, transfers out) and the places it grows."""
    taken = frozenset({p for p, w in t.inputs if (w.constant() or 1.0) > 0} | set(t.resets)
                      | {a for a, _ in t.transfers})
    return taken, frozenset(p for p, _ in t.outputs)


def plan_landmarks(relaxation: Relaxation, result: HResult) -> Landmarks:
    """The places of `result`'s relaxed plan (`relaxation.evaluate`)."""
    net = relaxation.net
    places: set[str] = {relaxation.goal}
    harmful: set[str] = set()
    plan: list[str] = []
    for tid in result.plan:
        plan += relaxation.pump_bodies.get(tid, (tid,))  # a pump (`set_pumps`): its body's moves
    for tid in plan:
        t = net.transitions[tid]
        for p, w in [*t.inputs, *t.reads]:
            places.add(p)
            harmful |= _harmful_terms(w)
        if t.generic is not None:
            places.add(f"mana:{t.generic[0]}")
        for g in t.guards:
            if g.op == ">=":
                places.add(g.place)
                harmful |= g.rhs.helpful(True)
            else:
                harmful.add(g.place)
                harmful |= g.rhs.helpful(False)
            if g.family != "structural":
                harmful.add(g.place)
        for _, w in t.outputs:
            harmful |= _inhibitors(w)
    return Landmarks(frozenset(places), frozenset(harmful - places), frozenset(plan))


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


def _harmful_terms(weight: Any) -> set[str]:
    out = {place for coef, place, harmful in getattr(weight, "terms", ()) if harmful or coef > 0}
    for part in ("inner", "a", "b"):
        if hasattr(weight, part):
            out |= _harmful_terms(getattr(weight, part))
    if hasattr(weight, "place") and hasattr(weight, "inner"):
        out.add(weight.place)  # an inhibitor
    return out


def _inhibitors(weight: Any) -> set[str]:
    out: set[str] = set()
    if hasattr(weight, "place") and hasattr(weight, "inner"):
        out.add(weight.place)
    for part in ("inner", "a", "b"):
        if hasattr(weight, part):
            out |= _inhibitors(getattr(weight, part))
    return out


def verified_landmarks(relaxation: Relaxation, marking: Mapping[str, float],
                       candidates: Iterable[str], *, limit: int = 40) -> list[str]:
    """The candidates that are landmarks in the strict sense: with the place emptied the relaxed
    goal is unreachable (Hoffmann et al.'s verification test, on the tokens held now). Only places
    holding tokens are tried (the ones a response can destroy), at most `limit` of them."""
    if relaxation.evaluate(marking).h == INF:
        return []
    out: list[str] = []
    for place in sorted(p for p in candidates if marking.get(p, 0.0) > 0)[:limit]:
        if place == relaxation.goal or place.startswith(("phase:", "window:", "Alive:")):
            continue
        emptied = {k: v for k, v in marking.items() if k != place}
        if relaxation.evaluate(emptied).h == INF:
            out.append(place)
    return out


# -- moves of one side ----------------------------------------------------------------------------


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


class Mover:
    """The moves of one player in the net: its choices (`allowed` filters them) and, for the side
    that runs the search, the transitions that are nobody's choice (passes, draws)."""

    def __init__(self, net: PetriNet, player: str, *, relevant: set[str] | None, own_turn_moves: bool,
                 likely_only: bool = False) -> None:
        self.net = net
        self.player = player
        self.choices = [t for t in net.transitions.values()
                        if not t.urgent and t.side == player and (
                            (t.kind in CHOICES and t.kind != "mana"
                             and (relevant is None or t.id in relevant or t.kind == "block")
                             and not (likely_only and t.provenance.get("unlikely")))
                            or _held_resolution(t))]
        """`likely_only` leaves out the moves the net keeps only to follow the Engine (an Aura's
        bonus on the other side's creature): a search for a line does without them."""
        self.forced = [t for t in net.transitions.values()
                       if not t.urgent and t.kind not in CHOICES and t.kind != "resolve"
                       and not t.provenance.get("edict") and not t.provenance.get("owes")] \
            if own_turn_moves else []
        """The moves no player chooses that a turn makes (passes, draws). Not a resolution of a move
        waiting on the stack (kind `resolve`): it resolves once the opponent passes (`resolve_held`)."""
        self.mana = sorted((t for t in net.transitions.values()
                            if not t.urgent and t.kind == "mana" and t.side == player), key=lambda t: t.id)
        self.pending: dict[str, list[Transition]] = defaultdict(list)
        """Each place of a trigger of this player's that waits to go on the stack (`trig:`), and
        the trigger moves that take it. CR 603.3: they go on the stack before the player gets
        priority, so while one can, the player's only moves are those (their order a choice)."""
        for t in net.transitions.values():
            if not t.urgent and t.kind == "trigger" and t.side == player:
                for place, _ in t.inputs:
                    if place.startswith(f"trig:{player}:"):
                        self.pending[place].append(t)
        self.flexibility = Counter(p for m in self.mana for p, _ in m.inputs if not p.startswith("mana:"))
        """How many mana abilities each permanent has (a land making one colour, or one of several)."""
        self.mana_places = [p for p in net.places if p == f"mana:{player}"
                            or p.startswith(f"mana:{player}:") and len(p.split(":")) == 3]
        self.mana_group, self.groups = mana_classes(net, self.mana)
        """Each mana ability's class of interchangeable abilities (`mana_classes`), and each class's
        abilities in order: a payment taps one ability per class and count, not per source."""
        self.truncated = 0
        """Moves whose payments were cut at `PAYMENTS`."""
        self.all_payments = True
        """One move per distinct payment (`payments`); off: the greedy payment only."""
        self.held_back = False
        """Whether the last `moves(greedy_only=True)` left out a payment."""
        self.pips: dict[str, dict[str, float]] = {}
        """Each card's coloured mana per colour place (the most any of its casts needs)."""
        for t in net.transitions.values():
            if t.side == player and t.kind == "cast" and t.card:
                need = self.pips.setdefault(str(t.card), {})
                for p, w in t.inputs:
                    if p.startswith(f"mana:{player}:"):
                        need[p] = max(need.get(p, 0.0), w.constant() or 0.0)
        self.makes = {m.id: [p for p, _ in m.outputs if p.startswith(f"mana:{player}:")] for m in self.mana}
        """Each mana ability's colour places."""
        self.banned: set[str] = set()
        self.held_out: set[str] = set()
        """Moves left out of this search like banned ones (`AndOrSearch.survival` while nothing
        threatens me), set per `prove`."""
        """Transitions the Engine refused (no legal action for them where the net had them
        enabled): left out of the search."""
        self.needs = {t.id: frozenset(p for p, w in [*t.inputs, *t.reads]
                                      if (w.constant() or 0.0) > 0 and not p.startswith("mana:"))
                      for t in [*self.choices, *self.forced]}
        """Places (other than mana) each move needs a token from: a quick test before its arcs."""
        # each move under one place it needs (the one fewest moves need): a marking only looks at
        # the moves whose anchor holds tokens, in the pool's order (choices, then forced moves)
        pool = [*self.choices, *self.forced]
        sharing = Counter(p for t in pool for p in self.needs[t.id])
        self._anchors: dict[str, list[tuple[int, Transition]]] = defaultdict(list)
        self._free: list[tuple[int, Transition]] = []
        """Moves that need no token (other than mana): looked at in every marking."""
        for order, t in enumerate(pool):
            needs = self.needs[t.id]
            if needs:
                self._anchors[min(needs, key=lambda p: (sharing[p], p))].append((order, t))
            else:
                self._free.append((order, t))
        self._first_forced = len(self.choices)
        self._settled: dict[Any, dict[str, float]] = {}
        """`net.settle` by marking: the same marking settles the same way, and moves in another
        order (or another move with the same effect) reach it again."""

    def settle(self, marking: Mapping[str, float]) -> dict[str, float]:
        """`net.settle(marking)`, cached (a copy: callers may change it)."""
        key = marking_key(marking)
        done = self._settled.get(key)
        if done is None:
            if len(self._settled) >= SETTLE_CACHE:
                self._settled.clear()
            done = self._settled[key] = self.net.settle(marking)
        return dict(done)

    def candidates(self, marking: Mapping[str, float], *, forced: bool = True) -> list[Transition]:
        """The pool's moves whose anchor holds tokens (every other move lacks a token it needs),
        in the pool's order."""
        found = [*self._free]
        for place, amount in marking.items():
            if amount > 0:
                found += self._anchors.get(place, ())
        found.sort(key=lambda item: item[0])
        return [t for order, t in found if forced or order < self._first_forced]

    def triggers_first(self, marking: Mapping[str, float], held: set[str]) -> list[Transition]:
        """The player's triggers waiting to go on the stack that can (CR 603.3), in id order;
        [] when none waits, or none of those waiting can (no legal target, say)."""
        if not self.pending:
            return []
        out = {t.id: t for place in held if place in self.pending for t in self.pending[place]
               if t.id not in self.banned and t.id not in self.held_out and self.with_mana(marking, t) is not None}
        return [out[k] for k in sorted(out)]

    def with_mana(self, marking: Mapping[str, float], t: Transition) -> list[Step] | None:
        """`t` with the mana it needs made first: [] when enabled as is, None when no mana makes
        it enabled. Mana abilities that make a colour `t` takes go first, then the others."""
        if self.net.enabled(marking, t):
            return []
        if not self.mana or t.generic is None and not any(p.startswith("mana:") for p, _ in t.inputs):
            return None  # any move with a mana cost: a spell, an ability, an attack paying a tax
        rich = dict(marking)
        for place in self.mana_places:
            rich[place] = PLENTY
        if not self.net.enabled(rich, t):
            return None
        current = dict(marking)
        steps: list[Step] = []
        colours = [(p, w) for p, w in t.inputs if p.startswith(f"mana:{self.player}:")]
        sources = self.sources(t)
        while len(steps) < 40:
            # first the abilities making a colour `t` still lacks (not the mana count every
            # ability adds to; a creature tapped for convoke pays a colour too), those paid by no
            # mana before the filters; the other abilities of a permanent that could make it last
            # (a land making {C}, or any colour for {1}, is kept for the colour); a creature
            # tapped for convoke after the mana abilities, for {1} unless it pays a colour still
            # lacking; the sources with the fewest choices first; then by id
            missing = {p for p, w in colours if current.get(p, 0.0) < w.value(current)}
            makers = [m for m in sources if any(p in missing or p.replace("cvk:", "mana:", 1) in missing
                                                for p, _ in m.outputs)]
            kept = {p for m in makers for p, _ in m.inputs if not p.startswith("mana:")}
            ready = [m for m in sources if self.net.enabled(current, m)]
            if not ready:
                return None
            m = min(ready, key=lambda m: (m not in makers, bool(m.provenance.get("convoke")),
                                          m.provenance.get("pays") not in (None, "generic"),
                                          any(p.startswith("mana:") for p, _ in m.inputs),
                                          any(p in kept for p, _ in m.inputs),
                                          max((self.flexibility[p] for p, _ in m.inputs), default=0),
                                          len(m.inputs), m.id))
            current = self.net.fire(current, m)
            steps.append(Step(m.id))
            if self.net.enabled(current, t):
                return steps
        return None

    def sources(self, t: Transition) -> list[Transition]:
        """The mana abilities that may pay for `t`: a creature tapped for convoke
        (`convoke_taps`) pays for a convoke spell only."""
        if t.provenance.get("convoke"):
            return self.mana
        return [m for m in self.mana if not m.provenance.get("convoke")]

    def payments(self, marking: Mapping[str, float], t: Transition) -> list[list[Step]]:
        """Every distinct way to make the mana `t` needs, the greedy one (`with_mana`) first: []
        when none does, [[]] when `t` is enabled as is. A payment is a multiset of taps, one per
        class of interchangeable abilities (`mana_classes`) and count, and minimal (no tap can be
        left out). At most `PAYMENTS`."""
        greedy = self.with_mana(marking, t)
        if greedy is None:
            return []
        if not greedy:
            return [[]]
        out = [greedy]
        seen = {self._payment_key(greedy)}
        limit = len(greedy) + PAYMENT_SLACK

        convoke = bool(t.provenance.get("convoke"))

        def tap(current: Mapping[str, float], group: int) -> Transition | None:
            return next((m for m in self.groups[group] if (convoke or not m.provenance.get("convoke"))
                         and self.net.enabled(current, m)), None)

        def walk(current: dict[str, float], first: int, taps: list[Transition]) -> None:
            for group in range(first, len(self.groups)):
                if len(out) >= PAYMENTS:
                    self.truncated += 1
                    return
                m = tap(current, group)
                if m is None:
                    continue
                after = self.net.fire(current, m)
                chosen = [*taps, m]
                if self.net.enabled(after, t):
                    steps = [Step(x.id) for x in chosen]
                    key = self._payment_key(steps)
                    if key not in seen and self._minimal(marking, t, chosen):
                        seen.add(key)
                        out.append(steps)
                elif len(chosen) < limit:
                    walk(after, group, chosen)

        walk(dict(marking), 0, [])
        return out

    def scarce_first(self, marking: Mapping[str, float], payments: list[list[Step]], t: Transition) -> list[Step]:
        """The payment searched first: the one that leaves the most of the scarcest colour, as
        untapped sources making it less the pips the cards in my hand and those known in my
        library need of it, the card `t` casts left out (the greedy one, first, on a tie)."""
        p = self.player
        demand: dict[str, float] = defaultdict(float)
        for card, need in self.pips.items():
            copies = marking.get(f"hand:{p}:{card}", 0.0) + marking.get(f"lib:{p}:{card}", 0.0)
            if t.kind == "cast" and card == t.card:
                copies = max(0.0, copies - 1.0)
            for colour, n in need.items():
                demand[colour] += copies * n
        if not demand:
            return payments[0]

        def slack(steps: list[Step]) -> tuple[float, ...]:
            current: Mapping[str, float] = marking
            for step in steps:
                current = self.net.fire(current, step.transition)
            supply: dict[str, float] = defaultdict(float)
            for m in self.mana:
                if self.makes[m.id] and self.net.enabled(current, m):
                    source = m.inputs[0][0] if m.inputs else None
                    count = current.get(source, 1.0) if source else 1.0
                    for colour in self.makes[m.id]:
                        supply[colour] += count
            return tuple(sorted(supply[c] - n for c, n in demand.items()))

        return max(payments, key=slack)  # max keeps the first of equal ones

    def _payment_key(self, steps: Sequence[Step]) -> tuple[int, ...]:
        return tuple(sorted(self.mana_group[s.transition] for s in steps))

    def _minimal(self, marking: Mapping[str, float], t: Transition, taps: Sequence[Transition]) -> bool:
        """No tap of `taps` can be left out: without any one of them, `t` is not enabled."""
        for skip in range(len(taps)):
            current: Mapping[str, float] = marking
            for i, m in enumerate(taps):
                if i != skip and self.net.enabled(current, m):
                    current = self.net.fire(current, m)
            if self.net.enabled(current, t):
                return False
        return True

    def _pool(self, marking: Mapping[str, float], choices: Sequence[Transition] | None,
              forced: bool) -> tuple[list[Transition], set[str]]:
        """The moves `moves` looks at (the triggers waiting first, when any can go on the stack),
        and the places holding tokens."""
        pool = self.candidates(marking, forced=forced) if choices is None \
            else list(choices) + (self.forced if forced else [])
        held = {p for p, v in marking.items() if v > 0}
        triggers = self.triggers_first(marking, held) if choices is None else []
        return (triggers or pool), held

    def _open(self, t: Transition, after: str | None) -> bool:
        """Neither banned nor held out, and after `after` (a choice)."""
        if t.id in self.banned or t.id in self.held_out:
            return False
        return after is None or t.kind not in CHOICES or t.id > after

    def payable(self, marking: Mapping[str, float], *, forced: bool = True) -> list[Transition]:
        """The transitions `moves(marking, forced=forced)` makes at least one move of, in its
        order, each once: those some mana makes enabled (`with_mana`), whatever the payments.
        A move's payments are [] exactly when its greedy payment is None (`payments`)."""
        pool, held = self._pool(marking, None, forced)
        return [t for t in pool if self.needs.get(t.id, frozenset()) <= held and self._open(t, None)
                and self.with_mana(marking, t) is not None]

    def lone_pass(self, marking: Mapping[str, float]) -> bool:
        """Whether a pass is the one transition `moves(marking)` makes moves of: False as soon as
        another one (or a move other than a pass) is payable, before any payment is listed."""
        pool, held = self._pool(marking, None, True)
        found = False
        for t in pool:
            if not self.needs.get(t.id, frozenset()) <= held or not self._open(t, None):
                continue
            if self.with_mana(marking, t) is None:
                continue
            if found or t.kind != "pass":
                return False
            found = True
        return found

    def moves(self, marking: Mapping[str, float], *, choices: Sequence[Transition] | None = None,
              forced: bool = True, after: str | None = None,
              greedy_only: bool = False) -> list[tuple[tuple[Step, ...], dict[str, float]]]:
        """Each enabled move: its steps (mana first) and the settled marking after it. A batch
        transition gives one move per number of repeats. `after`: only choices whose id sorts
        after it (a canonical order for several responses in a row). `greedy_only`: each move's
        greedy payment alone (`held_back` says whether there were others)."""
        out: list[tuple[tuple[Step, ...], dict[str, float]]] = []
        self.held_back = False
        pool, held = self._pool(marking, choices, forced)
        ids = {t.id for t in pool} if greedy_only else set()
        assigns: list[Transition] = []
        for t in pool:
            if not self.needs.get(t.id, frozenset()) <= held:
                continue
            if greedy_only and t.provenance.get("genericFirst") and \
                    str(t.id).rsplit(GENERIC_FIRST, 1)[0] in ids:
                # a move paying its generic with one colour first is another payment of its base
                # move (`generic_splits`): held back like the other payments, the base paying greedily
                self.held_back = True
                continue
            if not self._open(t, after):
                continue
            if t.kind == "assign":
                assigns.append(t)  # all of a combat's assignments are one move (`assignments`)
                continue
            if self.all_payments:
                payments = self.payments(marking, t)
                if greedy_only and len(payments) > 1:
                    payments = [self.scarce_first(marking, payments, t)]
                    self.held_back = True
            else:
                greedy = self.with_mana(marking, t)
                payments = [] if greedy is None else [greedy]
            reached: set[Any] = set()
            for mana in payments:
                current = dict(marking)
                for s in mana:
                    current = self.net.fire(current, s.transition)
                current = self.net.fire(current, t)
                child = self.settle(current)
                key = marking_key(child)
                if key not in reached:  # two payments that leave the same position: one move
                    reached.add(key)
                    out.append(((*mana, Step(t.id)), child))
            if payments == [[]] and t.batch:
                for times in range(2, MAX_BATCH + 1):
                    if not self.net.enabled(current, t):
                        break
                    current = self.net.fire(current, t)
                    out.append(((Step(t.id, times),), self.settle(current)))
        if assigns:
            out += self.assignments(marking, assigns)
        return out

    def assignments(self, marking: Mapping[str, float],
                    assigns: Sequence[Transition]) -> list[tuple[tuple[Step, ...], dict[str, float]]]:
        """The division of the attackers' damage among their blockers (CR 510.1c: one turn-based
        action of the damage step, no player gets priority within it) as moves: each move is a set
        of assignments, every attacker kind at once, fired in one canonical order (by transition
        id, a share given twice is the same transition fired twice), so a set is one move, never
        several orders of it with the opponent answering in between. Sets that leave the same
        position are one move. Only while no assignment of the attacker kind was made
        (`split:{p}:{a}`, which every assignment grows): its whole division is that one move."""
        order = sorted((t for t in assigns if not marking.get(str(t.provenance.get("split", "")), 0.0) > 0),
                       key=lambda t: t.id)
        out: list[tuple[tuple[Step, ...], dict[str, float]]] = []
        seen: set[Any] = set()
        stack: list[tuple[dict[str, float], int, tuple[Step, ...]]] = [(dict(marking), 0, ())]
        while stack:
            current, first, steps = stack.pop()
            for j in range(first, len(order)):
                t = order[j]
                if not self.net.enabled(current, t):
                    continue
                fired = self.net.fire(current, t)
                chosen = (*steps, Step(t.id))
                child = self.settle(fired)
                key = marking_key(child)
                if key not in seen:
                    seen.add(key)
                    out.append((chosen, child))
                stack.append((fired, j, chosen))
        out.sort(key=lambda move: [s.transition for s in move[0]])
        return out


def _swap(place: str, a: str, b: str) -> str:
    parts = place.split(":")
    if a not in parts and b not in parts:
        return place
    return ":".join(b if x == a else a if x == b else x for x in parts)


def _form(t: Transition, a: str = "", b: str = "") -> tuple[Any, ...]:
    """`t` without its id, every place of card `a` renamed to card `b`'s and back."""
    def weight(w: Any) -> str:
        text = repr(w)
        moved = [(q, _swap(q, a, b)) for q in sorted(w.places()) if _swap(q, a, b) != q]
        for i, (q, _) in enumerate(moved):
            text = text.replace(repr(q), f"<{i}>")
        for i, (_, r) in enumerate(moved):
            text = text.replace(f"<{i}>", repr(r))
        return text

    arcs = [*(("in", p, weight(w)) for p, w in t.inputs), *(("read", p, weight(w)) for p, w in t.reads),
            *(("out", p, weight(w)) for p, w in t.outputs),
            *(("guard", g.place, g.op, weight(g.rhs), g.family) for g in t.guards),
            *(("reset", p) for p in t.resets), *(("move", x, y) for x, y in t.transfers)]
    swapped = [tuple(_swap(x, a, b) if i == 1 or (arc[0] == "move" and i == 2) else x for i, x in enumerate(arc))
               for arc in arcs]
    generic = (t.generic[0], weight(t.generic[1])) if t.generic is not None else None
    return (t.kind, t.side, t.urgent, t.priority, t.batch, t.max_fires, generic, tuple(sorted(map(repr, swapped))))


def mana_classes(net: PetriNet, mana: Sequence[Transition]) -> tuple[dict[str, int], list[list[Transition]]]:
    """Mana abilities that are interchangeable, read from the net. Two sources (cards whose
    permanents a mana ability taps) are interchangeable when swapping their names in every place
    leaves the net as it is: each transition that touches one maps to a transition the net has.
    So their abilities make the same colours for the same costs, and what else touches them
    touches both alike (the untap step, a land drop). A transition for one of them only (an untap
    effect, a sacrifice, a cost that taps an untapped permanent, another ability) keeps it a class
    of its own. Returns each ability's class index and each class's abilities (by id)."""
    abilities: dict[str, list[Transition]] = defaultdict(list)
    for m in mana:
        abilities[str(m.card or m.id)].append(m)
    touching: dict[str, set[str]] = defaultdict(set)
    for t in net.transitions.values():
        places = {p for p, _ in [*t.inputs, *t.reads, *t.outputs]} | {g.place for g in t.guards} | set(t.resets) \
            | {p for pair in t.transfers for p in pair}
        for _, w in [*t.inputs, *t.reads, *t.outputs]:
            places |= expr_places(w)
        for p in places:
            for part in p.split(":"):
                if part in abilities:
                    touching[part].add(t.id)
    known = {_form(t) for t in net.transitions.values()}

    def same(a: str, b: str) -> bool:
        return all(_form(net.transitions[i], a, b) in known for i in touching[a] | touching[b])

    group: dict[str, int] = {}
    groups: list[list[Transition]] = []
    representatives: list[str] = []
    for card in sorted(abilities, key=lambda c: min(m.id for m in abilities[c])):
        twin = next((r for r in representatives if same(r, card)), None)
        if twin is None:
            representatives.append(card)
            for m in sorted(abilities[card], key=lambda m: m.id):
                group[m.id] = len(groups)
                groups.append([m])
            continue
        for m in sorted(abilities[card], key=lambda m: m.id):
            # the twin's ability that this one maps to under the swap
            image = _form(m, card, twin)
            match = next((x for x in abilities[twin] if _form(x) == image), None)
            if match is None:  # no ability of the twin is its image: a class of its own
                group[m.id] = len(groups)
                groups.append([m])
                continue
            group[m.id] = group[match.id]
            groups[group[m.id]].append(m)
    return group, groups


# -- the AND-OR tree ------------------------------------------------------------------------------


def at_least_one(unseen: float, copies: float, drawn: float) -> float:
    """Hypergeometric P(at least one of `copies` cards among `drawn` cards taken from `unseen`)."""
    u, k, h = int(unseen), int(copies), int(drawn)
    if k <= 0 or h <= 0 or u <= 0:
        return 0.0
    if h >= u or k >= u:
        return 1.0
    none = 1.0
    for i in range(h):  # P(no copy) = C(U-k, h) / C(U, h), as a product
        none *= max(0.0, (u - k - i) / (u - i))
    return 1.0 - none


@dataclass
class Holdings:
    """What the opponent may hold: the unseen copies of each card of its deck (its list minus
    the cards seen), the unseen cards in all (library and hidden hand) and the hidden hand's size."""

    copies: dict[str, float] = field(default_factory=dict)
    unseen: float = 0.0
    hand: float = 0.0

    def p_holds(self, card: str) -> float:
        return at_least_one(self.unseen, self.copies.get(card, 0.0), self.hand)


@dataclass
class Node:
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
    """"win", "loss" or "horizon" (the turn ended without a win)."""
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
    parents: list[Node] = field(default_factory=list, repr=False, compare=False)
    """The nodes that have this one as a child: one position reached by several move orders is
    one node with several parents, and a change of its numbers is passed to each of them."""
    cut: bool = False
    """Its disproof (dn = 0) rests on a cut somewhere below it (`DISPROOF_SOURCES` other than
    `REAL`: a cycle cut, a relaxation whose inf proves nothing, my moves filtered down to none,
    the turn's end with a later win left): not a proof of the loss (`UNPROVEN`). An OR node is
    cut when any child's disproof is; an AND node takes the flag of its disproven children (cut only when every disproven child is). Kept on the node, so the
    transposition table never hands it out as a proven disproof, and it is never published."""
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


@dataclass
class AdversarialResult:
    mode: str
    """"pns" or "expectimax"."""
    status: str
    """pns: "proven", "disproven" (with proof), "unproven" (disproven through a cycle cut only:
    no proof of the loss, `UNPROVEN`), "budget"; expectimax: "done" or "budget" (best line so far)."""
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
                "moves": [{k: v for k, v in m.items() if not k.startswith("_")} for m in self.moves[:12]], "landmarks": self.landmarks[:20]}


class AndOrSearch:
    """Both modes over one net, for one player against one opponent; reuse it across decisions."""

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
        self.interaction = {t.id for t in net.transitions.values()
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
        self.survival = {t.id for t in net.transitions.values()
                         if t.kind in CHOICES and t.side == player and any(p in safe for p, _ in t.outputs)}
        self.survival_only = self.survival - set(self.me.compiled) - self.interaction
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
        self._places: dict[str, tuple[frozenset[str], frozenset[str]]] = {}
        self.shared: Any = None
        """A table of solved positions shared with other workers (`shared_table.SharedTable`,
        set by `parallel.py`): each position this search solves is published there, and a
        position found there is taken as solved, its flags kept (`Node.imported`)."""
        self.approx_places = sorted(p for p in net.places if p.startswith(APPROX))
        """The net's approximation places, in a fixed order: place i is flag bit 1 + i."""
        self._approx_bits = [(p, 2 << min(i, APPROX_BITS - 1)) for i, p in enumerate(self.approx_places)]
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
        self._theirs: dict[str, bool] = {}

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

    # -- children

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

    def my_children(self, node: Node, *, every: bool = False,
                    greedy_only: bool = False) -> list[tuple[tuple[Step, ...], Node]]:
        out: list[tuple[tuple[Step, ...], Node]] = []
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
            if action in {"attack", "land"}:
                # declarations are one batch; a land uses no stack: no answer to either
                out.append((steps, Node(child, mine=True)))
                continue
            steps, child = self._follow(steps, child)
            last_kind = self.net.transitions[steps[-1].transition].kind
            into_blocks = last_kind == "pass" and child.get(phase_place(self.player, "declareBlockers"), 0.0) >= 1
            out.append((steps, Node(child, mine=False, blocks_ok=into_blocks)))
        return out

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

    def responses(self, node: Node, landmarks: Landmarks, their_plan: frozenset[str]) -> list[Transition]:
        """The opponent's responses worth searching at an AND node (see the module docstring)."""
        # the responses that take a landmark or grow a harmful place, or are steps of its plan:
        # read from the indexes of what each response takes and grows, in the choices' order
        touched: set[int] = set()
        for place in landmarks.places:
            touched.update(self._taking.get(place, ()))
        for place in landmarks.harmful:
            touched.update(self._growing.get(place, ()))
        touched.update(self._their_order[tid] for tid in their_plan if tid in self._their_order)
        touched.update(self._their_instant)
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

    def their_children(self, node: Node, landmarks: Landmarks,
                       their_plan: frozenset[str]) -> list[tuple[tuple[Step, ...], Node]]:
        if any(node.marking.get(p, 0.0) >= 1 for p in self._owed_places):
            # they owe a choice (a sacrifice): every one they may make is an answer, before any other
            # (two that leave the same position are one)
            owed: list[tuple[tuple[Step, ...], Node]] = []
            seen: set[Any] = set()
            for t in self._owed:
                if self.net.enabled(node.marking, t):
                    child = self.their_moves.settle(self.net.fire(node.marking, t))
                    if (key := marking_key(child)) not in seen:
                        seen.add(key)
                        owed.append(((Step(t.id),), Node(child, mine=False, blocks_ok=node.blocks_ok)))
            if owed:
                return owed
        waiting = bool(self.net.waiting(node.marking))
        # they pass: a move of mine waiting on the stack resolves (or fizzles), then it is my turn
        passed = self.net.resolve_held(node.marking) if waiting else dict(node.marking)
        out: list[tuple[tuple[Step, ...], Node]] = [((), Node(passed, mine=True))]
        relevant = [t for t in self.responses(node, landmarks, their_plan) if t.kind != "block"]
        if node.blocks_ok and not waiting:  # no blocks while a move waits on the stack
            seen = {marking_key(node.marking)}
            sets = self.block_sets(node.marking, landmarks)
            node.some_blocks = not self.blocks_complete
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
                out.append((steps, Node(child, mine=False, after=steps[-1].transition)))
            elif at >= 0 and steps[-1].transition < out[at][0][-1].transition:
                out[at] = (steps, Node(child, mine=False, after=steps[-1].transition))
        if node.blocks_ok and self._must_block:
            # every answer here ends the declaration of blockers (no block comes after another
            # answer): one that leaves a block requirement unmet is not a legal declaration
            # (CR 509.1c); if none is left, all are kept (the defender keeps more options)
            legal = [(steps, child) for steps, child in out
                     if all(g.holds(child.marking) for g in self._must_block)]
            out = legal or out
        return out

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
        # a block takes or reads places the position holds, or that another block writes (the
        # attacker a helper joins); blocks only use up the rest, so no other block becomes enabled
        needs = self._block_needs
        if needs is None:
            made = {p for t in blocks for p, _ in t.outputs}
            needs = self._block_needs = {
                t.id: frozenset(p for p, w in (*t.inputs, *t.reads) if (w.constant() or 0.0) > 0 and p not in made)
                for t in blocks}
        held = {p for p, v in part.items() if v > 0}
        order = sorted((t for t in blocks if needs[t.id] <= held), key=lambda t: ("#help" in t.id, t.id))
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

    def landmarks_at(self, marking: Mapping[str, float]) -> Landmarks:
        result = self.h(marking)
        if result.h == INF:
            return Landmarks()
        return plan_landmarks(self.me, result)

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
        """Node updates passed up after the expansions of the last `prove`."""
        self.h_me_ms, self.h_opp_ms = [], []
        root_marking = self.net.settle(marking)
        their_plan = frozenset(self.h(root_marking, theirs=True).plan)
        self.my_moves.held_out = set() if self.threatened(root_marking) else set(self.survival_only)
        fresh = Node(root_marking, mine=True)
        tree = (frozenset(self.my_moves.banned | self.my_moves.held_out), horizon, self.holdings)
        self._dead()  # first: dead places that changed (transitions added) drop the kept tree
        root: Node | None = None
        if resume and getattr(self, "_tree", None) == tree and len(self._table) < TREE_CAP:
            root = self._table.get(self._key(fresh))
            if root is not None and not self._same(root, fresh):
                root = None  # another position with the same hash
            elif root is not None and root.disproven and (root.cut or self._loop_cut):
                # disproven through cycle cuts made on the old root's paths: not a loss, and the
                # new root's paths differ; search it afresh (as a budget's tree goes on searching)
                # (a disproof resting on loop acceleration's limits too, `_loop_cut`)
                root = None
        self.resumed = root is not None
        """Whether the last `prove` went on from the kept tree."""
        if root is None:
            root = fresh
            self._table: dict[Any, Node] = {self._key(root): root}
            self._walks = {}
        self._tree: tuple[frozenset[str], bool, Holdings | None] | None = tree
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
        """Nodes expanded by the last `prove` (also when it stopped on a MemoryError)."""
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
        (verified, expansions so far, counts)."""
        started = time.perf_counter()
        passes = added = resumed = opened = moved = 0
        walked_before = self.walked
        verified = False
        while root.proven:
            if passes >= self.verify_passes or added >= self.verify_replies or time.perf_counter() >= deadline:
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
                if self.memory_stopped:
                    break
            elif new == 0 and not shifted:
                if self.walked > walking and not self.walk_capped:
                    continue  # a chunk of block declarations settled, none beat the proof: the next one
                verified = whole and self.sound(root) and not self.imported_leaves(root)
                break
        counts = {"passes": passes, "added": added, "resumed": resumed, "opened": opened, "moved": moved,
                  "walked": self.walked - walked_before, "walkCapped": int(self.walk_capped),
                  "seconds": round(time.perf_counter() - started, 3)}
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
        "all" when every reply was generated."""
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
        if node.blocks_ok and node.some_blocks and not self.net.waiting(marking):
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
            offer(steps, Node(child, mine=False, after=steps[-1].transition))
        return out, state

    def _reply_mover(self) -> Mover:
        """The opponent's moves with nothing left out: the verification's reply generator."""
        if self._every_reply is None:
            self._every_reply = Mover(self.net, self.opponent, relevant=None, own_turn_moves=False)
        return self._every_reply

    def _walk_over(self) -> bool:
        """Whether the block walk is past its time budget (`walk_budget`, `verify_walk_share`)."""
        return self.walk_spent + (time.perf_counter() - self._walk_began) >= self._walk_limit

    def _block_answers(self, node: Node, here: Any, have: set[Any],
                       offer: Callable[[tuple[Step, ...], Node], None], answers: bool) -> str:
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
            return self._walk_blocks(walk, here, have, offer, answers)
        return "all"

    def _walk_blocks(self, walk: BlockWalk, here: Any, have: set[Any],
                     offer: Callable[[tuple[Step, ...], Node], None], answers: bool) -> str:
        """One chunk (`verify_block_sets`) of `walk` through its node's block declarations
        (`missing_replies`): each declaration that is no child is settled through combat damage;
        the first the opponent survives is offered and ends the chunk ("partial"). "walking"
        when the chunk found none and more are left; once all are walked, "all" (every block
        loses them) unless they have `answers` but blocks here, then "capped". Past the walk's
        time budget (`verify_walk_share`, `walk_budget`) the walk stops: "capped" (`walk_capped`),
        the proof stays unverified; the walk is kept, a later `prove` with more time goes on."""
        for i in range(max(1, self.verify_block_sets)):
            if i % WALK_CHECK == 0 and self._walk_over():
                self.walk_capped = True
                return "capped"
            found = self._next_block_set(walk)
            if found is None:
                walk.finished = True
                return "capped" if answers else "all"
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
        return "walking"

    def _block_walk(self, node: Node) -> BlockWalk:
        """A walk through the block declarations at `node`, in `_every_block_set`'s order."""
        needs = self._block_needs
        if needs is None:
            made = {p for t in self._blocks for p, _ in t.outputs}
            needs = self._block_needs = {
                t.id: frozenset(p for p, w in (*t.inputs, *t.reads) if (w.constant() or 0.0) > 0 and p not in made)
                for t in self._blocks}
        held = {p for p, v in node.marking.items() if v > 0}
        order = sorted((t for t in self._blocks if needs[t.id] <= held), key=lambda t: ("#help" in t.id, t.id))
        return BlockWalk(node, order)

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
        as survived."""
        current: Mapping[str, float] = marking
        end = phase_place(self.player, "endCombat")
        for _ in range(COMBAT_PASSES):
            if self.terminal(current, horizon=False) == "win":
                return False
            if current.get(end, 0.0) >= 1 or not self.my_turn(current):
                return True
            ready = self.net.enabled_transitions(current)
            step = next((t for t in ready if t.kind == "draw"), None) or next((t for t in ready if t.kind == "pass"), None)
            if step is None:
                return True
            current = self.net.settle(self.net.fire(current, step))
        return self.terminal(current, horizon=False) != "win"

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

    def _init(self, node: Node, horizon: bool) -> None:
        node.evaluated = True
        node.terminal = self.terminal(node.marking, horizon=horizon)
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
            node.cut = result.capped
            self.disproofs[(EXTRAPOLATION if result.capped_by == CAPPED_EXTRAPOLATION else CAPPED)
                           if result.capped else REAL] += 1
            return
        # both sides start at h: an AND node's pass child holds the same marking, so h is as good
        # an estimate of its proof as of an OR node's (it was computed for it anyway)
        node.pn, node.dn = max(1.0, h), 1.0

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
            if dead != self._dead_set and getattr(self, "_tree", None) is not None:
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

    def chosen_draw(self, marking: Mapping[str, float]) -> bool:
        """Is my next draw mine to choose? Only when I have seen and ordered the whole library
        left (the net's `libSeen:{player}` at least `lib:{player}`)."""
        left = marking.get(f"lib:{self.player}", 0.0)
        return left > 0 and marking.get(f"libSeen:{self.player}", 0.0) >= left

    def _chance(self, node: Node,
                children: list[tuple[tuple[Step, ...], Node]]) -> list[tuple[tuple[Step, ...], Node]]:
        """My draws, when they may give different cards and the draw is not mine to choose: one
        chance node in their place, its outcomes the draws (each the node it would have been).
        A Step of the first draw leads to it: a draw is no Engine action (the plan skips it)."""
        draws = [(steps, child) for steps, child in children
                 if self.net.transitions[steps[-1].transition].kind == "draw"]
        names = {self.net.transitions[steps[-1].transition].card for steps, _ in draws}
        if len(names) < 2 or self.chosen_draw(node.marking):
            return children
        chance = Node(dict(node.marking), mine=False, outcomes=draws)
        rest = [(steps, child) for steps, child in children
                if self.net.transitions[steps[-1].transition].kind != "draw"]
        return [*rest, (draws[0][0], chance)]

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
            children = self.their_children(node, self.landmarks_at(node.marking), their_plan)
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
                # no move left: a proof of the loss only when no legal move was left out
                node.cut = self._filtered_out(node)
                self.disproofs[FILTERED if node.cut else REAL] += 1

    def _filtered_out(self, node: Node) -> bool:
        """Whether a node of mine left with no move had a legal move that the search left out:
        a move the relevance filter, `likely_only` or the held-out survival moves dropped, or one
        the partial-order reduction put to sleep. Only the Engine's refused moves (`banned`) and
        moves that change nothing count as no move at all. A root share's moves left to the other
        shares are not left out: the shares' verdicts are put together (`ParallelProver.verdict`)."""
        if node.outcomes is not None or (node is self._root and self.root_part is not None):
            return False
        if self._every_move is None:
            self._every_move = Mover(self.net, self.player, relevant=None, own_turn_moves=True)
            self._every_move.all_payments = False  # (one payment is enough to know a move is legal)
        mover = self._every_move
        mover.banned = self.my_moves.banned
        here = marking_key(node.marking)
        return any(marking_key(child) != here for _, child in mover.moves(node.marking))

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

    # -- loop acceleration (`accelerate`)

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
        known = self._theirs.get(place)
        if known is None:
            known = self._theirs[place] = self.opponent in place.split(":")[1:]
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
                  limit: int | None = None) -> int:
        """The smallest K at which the relaxed h of the predicted position `marking + K * delta`
        stops improving: doubled from 1 while h improves (up to `kmax`), then a binary search
        below the last K that improved. 0 when one iteration does not improve h. Still improving
        at `limit` (the loop's cap, `loop_limit`): a disproof may rest on it (`_loop_cut`)."""
        limit = self.loop_k_max if limit is None else limit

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
        if t.id not in self._my_ids or t.id in mover.banned or t.id in mover.held_out:
            return None
        triggers = mover.triggers_first(marking, {p for p, v in marking.items() if v > 0})
        if triggers and all(x.id != t.id for x in triggers):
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
            done = self._places.get(step.transition)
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
                done = self._places[step.transition] = (frozenset(w), frozenset(r))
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
        if node.children is None or node.terminal is not None:
            return
        if not node.children:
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


# -- expectimax: P(win), chance nodes for draws, the opponent's answers weighted by P(it holds them)


class Expectimax:
    """*-minimax (Ballard 1983) over the AND-OR tree: my nodes take the max, a draw is a chance
    node (each card weighted by its copies left in the library), and the opponent picks its
    strongest answer among those it may hold. A leaf is an estimated P(win), not a distance; h
    only prunes (a branch where I can no longer win), ranks the opponent's answers, and bounds a
    clock from below."""

    def __init__(self, search: AndOrSearch) -> None:
        self.s = search

    # -- leaf: P(win) from the race between the two clocks, plus the cards in hand

    def _life(self, marking: Mapping[str, float], side: str) -> float:
        return marking.get(f"startLife:{side}", 20.0) + marking.get(f"lifeGained:{side}", 0.0) \
            - marking.get(f"lifeLost:{side}", 0.0)

    def _damage(self, marking: Mapping[str, float], side: str) -> float:
        net = self.s.net
        total = 0.0
        for (q, kind), info in net.kinds.items():
            if q != side:
                continue
            count = sum(marking.get(f"{zone}:{q}:{kind}", 0.0) for zone in ("bf", "tapped", "new", "atk", "blocking"))
            if count > 0:
                power = float(info.get("power", 0.0)) + marking.get(f"anthem:{q}", 0.0) \
                    + marking.get(f"boost:{q}:{kind}", 0.0) + marking.get(f"boostEot:{q}:{kind}", 0.0)
                total += count * max(0.0, power) * (2 if "doubleStrike" in info.get("keywords", ()) else 1)
        return total

    def _turns(self, marking: Mapping[str, float], side: str, other: str, h: float) -> float:
        """Turns to win: the board's clock (life over damage, NO_CLOCK with no damage), never
        fewer than the relaxed h in rounds (h is a lower bound: it never makes a clock faster
        than the board shows, only slower)."""
        damage = self._damage(marking, side)
        board = max(1.0, math.ceil(max(1.0, self._life(marking, other)) / damage)) if damage > 0 else NO_CLOCK
        return max(board, math.ceil(h / self.s.pass_turn)) if h != INF else NO_CLOCK

    def win_probability(self, marking: Mapping[str, float], root: Mapping[str, float]) -> float:
        end = self.s.terminal(marking, horizon=False)
        if end is not None:
            return 1.0 if end == "win" else 0.0
        me, them = self.s.player, self.s.opponent
        h_me = self.s.h(marking).h
        h_opp = self.s.h(marking, theirs=True).h
        if h_me == INF and h_opp == INF:
            return 0.5
        ours = NO_CLOCK if h_me == INF else self._turns(marking, me, them, h_me)
        theirs = NO_CLOCK if h_opp == INF else self._turns(marking, them, me, h_opp)
        equity = race_equity(ours, theirs, our_turn=self.s.my_turn(marking))
        def cards(m: Mapping[str, float], side: str) -> float:
            # in hand or in play: a land played or a creature cast moves a card, it does not spend it
            return m.get(f"hand:{side}", 0.0) + m.get(f"perms:{side}", 0.0)

        cards_up = (cards(marking, me) - cards(root, me)) - (cards(marking, them) - cards(root, them))
        equity = max(-1.0, min(1.0, equity + self.s.card_value * cards_up))
        return (1.0 + equity) / 2.0

    # -- the search

    def run(self, marking: Mapping[str, float], *, depth: int = 2, max_seconds: float = 0.3,
            max_nodes: int = 400) -> AdversarialResult:
        s = self.s
        started = time.perf_counter()
        s.evaluations = 0
        s.h_me_ms, s.h_opp_ms = [], []
        root_marking = s.net.settle(marking)
        self.root_marking = root_marking
        their_plan = frozenset(s.h(root_marking, theirs=True).plan)
        root = Node(root_marking, mine=True)
        state: dict[str, Any] = {"nodes": 1, "deadline": started + max_seconds, "max_nodes": max_nodes, "cut": False}
        children = s.my_children(root, every=True)
        # a move after which I can still win first; h orders, it does not value
        children.sort(key=lambda sc: s.h(sc[1].marking).h)
        moves: list[dict[str, Any]] = []
        for steps, child in children:
            if state["cut"] and moves:
                break
            value, feared = self._value(child, depth if child.mine else depth - 1, their_plan, state)
            moves.append({"steps": steps, "value": value, "feared": feared})
        result = AdversarialResult("expectimax", "budget" if state["cut"] else "done", root=root,
                                   nodes=int(state["nodes"]), evaluations=s.evaluations,
                                   seconds=time.perf_counter() - started,
                                   h_me_ms=list(s.h_me_ms), h_opp_ms=list(s.h_opp_ms))
        moves.sort(key=lambda m: -m["value"])
        result.moves = [{"move": s._label(m["steps"]) or "pass", "value": round(m["value"], 3),
                         "feared": m["feared"], "_steps": m["steps"]} for m in moves]
        if moves:
            result.value = round(moves[0]["value"], 3)
            result.line = [(moves[0]["steps"], "me")]
        return result

    def _leaf(self, node: Node, depth: int, state: dict[str, Any]) -> float | None:
        end = self.s.terminal(node.marking, horizon=False)
        if end is not None:
            return 1.0 if end == "win" else 0.0
        if depth <= 0 or time.perf_counter() >= state["deadline"] or state["nodes"] >= state["max_nodes"]:
            if depth > 0:
                state["cut"] = True
            return self.win_probability(node.marking, self.root_marking)
        return None

    def _value(self, node: Node, depth: int, their_plan: frozenset[str],
               state: dict[str, Any]) -> tuple[float, dict[str, Any] | None]:
        leaf = self._leaf(node, depth, state)
        if leaf is not None:
            return leaf, None
        state["nodes"] += 1
        s = self.s
        if node.mine:
            children = s.my_children(node)
            if not children:
                return self.win_probability(node.marking, self.root_marking), None
            draws = [(steps, child) for steps, child in children
                     if s.net.transitions[steps[0].transition].kind == "draw"]
            if draws:
                return self._chance(draws, depth, their_plan, state), None
            # prune: a move after which my relaxed h is infinite cannot win; keep it only if all are
            alive = [(st, c) for st, c in children if s.h(c.marking).h != INF] or children
            best = 0.0
            for _, child in alive:
                # a move the opponent cannot answer (a land, an attack declaration) is no ply
                value, _ = self._value(child, depth if child.mine else depth - 1, their_plan, state)
                best = max(best, value)
                if best >= 1.0:
                    break  # a sure win: nothing beats it
            return best, None
        return self._answer(node, depth, their_plan, state)

    def _chance(self, draws: list[tuple[tuple[Step, ...], Node]], depth: int, their_plan: frozenset[str],
                state: dict[str, Any]) -> float:
        """Each draw weighted by its card's copies left in the library before it (the child has
        one less): the hypergeometric law of one draw. An unnamed draw has weight 1."""
        weighted = []
        for steps, child in draws:
            t = self.s.net.transitions[steps[0].transition]
            weighted.append((1.0 if t.card is None else child.marking.get(f"lib:{t.side}:{t.card}", 0.0) + 1.0, child))
        total = sum(w for w, _ in weighted)
        value = 0.0
        for w, child in weighted:
            v, _ = self._value(child, depth, their_plan, state)  # a draw is no ply
            value += w / total * v
        return value

    def _answer(self, node: Node, depth: int, their_plan: frozenset[str],
                state: dict[str, Any]) -> tuple[float, dict[str, Any] | None]:
        """The opponent's strongest answer it may hold: answers sorted worst-for-me first, each
        weighted by P(it holds it and none of the worse ones); what it surely has (a pass, a
        block, a card seen in hand) has probability 1 and ends the sum."""
        s = self.s
        landmarks = s.landmarks_at(node.marking)
        entries: list[tuple[float, float, str]] = []
        for steps, child in s.their_children(node, landmarks, their_plan):
            v, _ = self._value(child, depth if steps else depth - 1, their_plan, state)
            entries.append((v, 1.0, s._label(steps) or "pass"))
        if s.holdings is not None and node.after is None:
            for p, steps, child in self.hypotheses(node, landmarks, their_plan):
                v, _ = self._value(child, depth, their_plan, state)
                entries.append((v, p, s._label(steps)))
        entries.sort(key=lambda e: e[0])
        value, left = 0.0, 1.0
        feared: dict[str, Any] | None = None
        for v, p, label in entries:
            weight = left * p
            if weight > 0 and feared is None:
                feared = {"answer": label, "probability": round(weight, 3), "value": round(v, 3)}
            value += weight * v
            left *= 1.0 - p
            if left <= 0:
                break
        return value, feared

    def hypotheses(self, node: Node, landmarks: Landmarks,
                   their_plan: frozenset[str]) -> list[tuple[float, tuple[Step, ...], Node]]:
        """Answers from the opponent's hidden hand: a card of its deck it may hold (P > 0, the
        hypergeometric `Holdings.p_holds`), cast from hand where the marking can pay for it
        (mana and colours from the net, else P = 0), and touching my landmarks or on its own
        route. Ranked by the damage they do (my h after them), the HYPOTHESES worst kept."""
        s = self.s
        holdings = s.holdings
        if holdings is None or holdings.hand <= 0:
            return []
        out: list[tuple[float, float, tuple[Step, ...], Node]] = []
        for t in s.their_moves.choices:
            if t.kind in {"block", "attack"} or not t.card:
                continue
            place = f"hand:{s.opponent}:{t.card}"
            if not any(p == place for p, _ in t.inputs):
                continue
            p_holds = holdings.p_holds(t.card)
            if p_holds <= 0 or not (t.id in their_plan or landmarks.touches(*s.their_arcs[t.id])):
                continue
            marking = dict(node.marking)
            marking[place] = marking.get(place, 0.0) + 1  # one of its hidden cards
            for steps, child in s.their_moves.moves(marking, choices=[t], forced=False):
                h = s.h(child).h
                out.append((-(H_CAP if h == INF else h), p_holds, steps, Node(child, mine=False, after=t.id)))
        out.sort(key=lambda e: e[0])
        return [(p, steps, child) for _, p, steps, child in out[:HYPOTHESES]]


def _held_resolution(t: Transition) -> bool:
    """The resolution of an activation I left waiting on the stack (`held_activations`): mine
    to choose, which one next, since nothing ends the step while it waits."""
    return t.kind == "resolve" and bool(t.provenance.get("pending"))


MAX_BLOCK_SETS = 256
"""Past this many distinct block declarations at one AND node, only the natural ones are searched
(`AndOrSearch._natural_block_sets`), and a proof through it is marked (`AndOrSearch.sound`)."""


def unlockers(net: PetriNet, player: str) -> set[str]:
    """`player`'s choices that open something by taking one of their own permanents away, or
    that end a prohibition. The relaxation never takes a token away, so its plan never needs
    them: a move that takes away my permanent that a `<=` guard reads (a source whose leaving
    returns what it exiled "until it leaves", a source-gone branch, a suppressor whose presence
    closes a move), or the source of a card it holds in exile (`held:`), or a move that resets a
    `prohibit:` place."""
    mine: set[str] = set()

    def own(place: str) -> None:
        parts = place.split(":", 2)
        if len(parts) == 3 and parts[0] in BATTLEFIELD_ZONES and parts[1] == player:
            mine.add(place)

    for t in net.transitions.values():
        if not t.outputs and not t.transfers:
            continue  # bookkeeping (marked damage cleared as a creature leaves) opens nothing
        for g in t.guards:
            # an absence test (`place <= 0`, or at most what the other zones lack): not a cap
            if g.op != "<=" or not isinstance(g.rhs, Lin) or g.rhs.const > 0:
                continue
            own(g.place)
            for _, place, _ in g.rhs.terms:
                own(place)
    for place in net.places:
        if place.startswith(f"held:{player}:"):
            card = place.split(":", 3)[2]
            for zone in BATTLEFIELD_ZONES:
                own(f"{zone}:{player}:{card}")

    def takes_away(t: Transition) -> bool:
        # a permanent it takes that stays on the battlefield in no zone (not an attack, a tap)
        kept = {place.split(":", 1)[1] for place, _ in t.outputs if place.split(":", 1)[0] in BATTLEFIELD_ZONES}
        return any(place in mine and place.split(":", 1)[1] not in kept for place, _ in t.inputs)

    return {t.id for t in net.transitions.values()
            if t.kind in CHOICES and t.side == player and not t.urgent
            and (takes_away(t) or any(q.startswith("prohibit:") for q in t.resets))}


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

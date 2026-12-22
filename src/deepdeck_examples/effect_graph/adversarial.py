"""AND-OR search over the v2 Petri net: my moves (OR nodes) against the opponent's responses (AND).

Playbook v3's A* (`search.py`) assumes a passive opponent: it never blocks or activates. This
stack adds the opponent's side, on the same net, in two modes on one move generator:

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
made in the same move (`Mover.with_mana`: the mana abilities that pay for it, greedily;
`Mover.payments`: every other distinct payment is another move), so mana never
branches on its own. The opponent answers after each move of mine except an attack declaration
(declarations are one batch, answered after the pass); it may answer with several responses in a
row (in one canonical order, so a set of blocks is one branch), then passes. Blocks are answered
only right after the pass into the declare-blockers step. In the proof search a draw is mine to
choose (the best draw) only among the cards I looked at and put back on top in the order I like
(`ordered:me`), and certain only when the top card is known or one card name is left: otherwise the
draw is a chance node, proven only when every card I may draw wins (an AND node over the outcomes).
Having seen every card of a library says which are left, not their order. A draw of the opponent's
is never mine to choose. The opponent's hand is what the net knows of it: puzzles are full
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

This module holds no code: it is the stack's front door, and every name it ever exposed is still
imported from here. The code, bottom up (each module imports only from those above it in this
list):

- `loop_steps.py`: a loop step's id, the Engine's limits on loops, `LoopBudget`;
- `landmarks.py`: `Landmarks`, `plan_landmarks`, `verified_landmarks`;
- `mover.py`: `Mover` (one side's moves and their payments), `mana_classes`, `unlockers`;
- `holdings.py`: `Holdings` (the opponent's hidden hand);
- `proof_tree.py`: `Node`, `AdversarialResult`, the verdicts and `DISPROOF_SOURCES`;
- `search_state.py`: `SearchState` (construction, cached h, `terminal`, table keys, memory);
- `proof_table.py`: `ProofTable` (a node's first numbers, transpositions, the shared table, proof
  flags, reading a proof);
- `block_answers.py`: `BlockAnswers` (block declarations, for the search and the verification);
- `block_order.py`: `BlockOrder` (the declarations best defence first, one reply per outcome);
- `damage_through.py`: `DamageThrough` (the combat bound of `combat_bound.py`: my lines by the
  damage they get through, the strongest block declarations first);
- `children.py`: `ChildGenerator` (my moves, the opponent's answers, every reply, the reduction);
- `loop_acceleration.py`: `LoopAcceleration` (pumps, loop children, the follower's loop budget);
- `proof_search.py`: `AndOrSearch` (`prove`, the proof-number loop, the cuts, `verify`);
- `expectimax.py`: `Expectimax`.

`AndOrSearch` is one class built in layers (`SearchState` → `ProofTable` → `BlockAnswers` →
`BlockOrder` → `DamageThrough` → `ChildGenerator` → `LoopAcceleration` → `AndOrSearch`): each layer calls only the
layers below it, and all of a search's state is set in `SearchState.__init__`. A test that
replaces a module constant or function must patch the module that reads it
(`search_state.H_CACHE`, `search_state.position_hash`, `proof_search.MEMORY_EVERY`), not this one.
"""

from __future__ import annotations

# Names the old single module imported for its own use: still importable from here.
from ..equity import NO_CLOCK, race_equity
from .block_answers import BLOCK_CACHE, COMBAT_PASSES, WALK_CHECK, BlockAnswers, block_parts
from .block_order import BlockOrder
from .children import ChildGenerator
from .expectimax import H_CAP, HYPOTHESES, Expectimax
from .holdings import Holdings, at_least_one
from .landmarks import Landmarks, arcs_of, expr_places, plan_landmarks, verified_landmarks
from .loop_acceleration import CONTROL_PLACES, LOOP_LOOKBACK, LOOP_PUMPS, LoopAcceleration
from .loop_steps import (
    ENGINE_LOOP_PERIOD,
    ENGINE_LOOP_REPEATS,
    ENGINE_SHORTCUT_CYCLES,
    ENGINE_WINDOW_ACTIONS,
    LOOP,
    LOOP_K_MAX,
    LOOP_MOVES,
    LOOP_REPLAY_WEIGHT,
    LOOP_STEPS,
    LOOP_TIMES,
    LOOP_WINDOW_RESERVE,
    NOT_PROMPTS,
    SHORTCUT_SHOWN,
    LoopBudget,
    loop_body,
    loop_id,
)
from .mover import (
    GENERIC_FIRST,
    PAYMENT_SLACK,
    PAYMENTS,
    SETTLE_CACHE,
    Mover,
    mana_classes,
    unlockers,
)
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
from .proof_search import MEMORY_EVERY, PROPAGATE_CAP, STOP_EVERY, TREE_CAP, AndOrSearch
from .proof_table import SHARED_DISPROVEN, SHARED_PROVEN, ProofTable
from .proof_tree import (
    APPROX,
    APPROX_BITS,
    APPROX_OTHER,
    BUDGET,
    CAPPED,
    CUT,
    DISPROOF_SOURCES,
    DISPROVEN,
    EXTRAPOLATION,
    FILTERED,
    HORIZON,
    LOOP_CUT,
    PROVEN,
    REAL,
    SOME_BLOCKS,
    UNPROVEN,
    AdversarialResult,
    BestWalk,
    BlockWalk,
    Node,
)
from .relaxed import CAPPED_EXTRAPOLATION, CHOICES, INF, HResult, Relaxation
from .search import MAX_BATCH, MAX_CHAIN, PLENTY, Step, marking_key
from .search_state import (
    BEST_FIRST,
    BLOCK_ORDER_NAMES,
    CARD_VALUE,
    DECLARED,
    H_CACHE,
    KEY_SEEDS,
    MAX_BLOCK_SETS,
    MEMORY_FRACTION,
    MEMORY_SOFT,
    VERIFY_BLOCK_SETS,
    VERIFY_PASSES,
    VERIFY_REPLIES,
    VERIFY_WALK_SHARE,
    SearchState,
    default_memory_mb,
    position_hash,
)

__all__ = [
    # the stack's own names
    "APPROX", "APPROX_BITS", "APPROX_OTHER", "BEST_FIRST", "BLOCK_CACHE", "BLOCK_ORDER_NAMES", "BUDGET", "CAPPED",
    "CARD_VALUE", "COMBAT_PASSES", "CONTROL_PLACES", "CUT", "DECLARED", "DISPROOF_SOURCES", "DISPROVEN",
    "ENGINE_LOOP_PERIOD", "ENGINE_LOOP_REPEATS",
    "ENGINE_SHORTCUT_CYCLES", "ENGINE_WINDOW_ACTIONS", "EXTRAPOLATION", "FILTERED", "GENERIC_FIRST", "HORIZON",
    "HYPOTHESES", "H_CACHE", "H_CAP", "KEY_SEEDS", "LOOP", "LOOP_CUT", "LOOP_K_MAX", "LOOP_LOOKBACK", "LOOP_MOVES",
    "LOOP_PUMPS", "LOOP_REPLAY_WEIGHT", "LOOP_STEPS", "LOOP_TIMES", "LOOP_WINDOW_RESERVE", "MAX_BLOCK_SETS",
    "MEMORY_EVERY", "MEMORY_FRACTION", "MEMORY_SOFT", "NOT_PROMPTS", "PAYMENTS", "PAYMENT_SLACK", "PROPAGATE_CAP",
    "PROVEN", "REAL", "SETTLE_CACHE", "SHARED_DISPROVEN", "SHARED_PROVEN", "SHORTCUT_SHOWN", "SOME_BLOCKS",
    "STOP_EVERY", "TREE_CAP", "UNPROVEN", "VERIFY_BLOCK_SETS", "VERIFY_PASSES", "VERIFY_REPLIES",
    "VERIFY_WALK_SHARE", "WALK_CHECK",
    "AdversarialResult", "AndOrSearch", "BestWalk", "BlockAnswers", "BlockOrder", "BlockWalk", "ChildGenerator",
    "Expectimax", "Holdings", "Landmarks", "LoopAcceleration", "LoopBudget", "Mover", "Node", "ProofTable",
    "SearchState",
    "arcs_of", "at_least_one", "block_parts", "default_memory_mb", "expr_places", "loop_body", "loop_id",
    "mana_classes", "plan_landmarks", "position_hash", "unlockers", "verified_landmarks",
    # names the old single module imported for its own use
    "BATTLEFIELD_ZONES", "CAPPED_EXTRAPOLATION", "CHOICES", "INF", "MAX_BATCH", "MAX_CHAIN", "NO_CLOCK", "PLENTY",
    "STEPS", "Expr", "HResult", "Least", "Lin", "PetriNet", "Relaxation", "Step", "Transition", "Unless",
    "block_requirements", "dead_places", "instant_window", "marking_key", "phase_place", "race_equity",
]

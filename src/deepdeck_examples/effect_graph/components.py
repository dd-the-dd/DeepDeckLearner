"""The search stack's moving parts as named, swappable components (Playbook v3.1).

Each part is a `typing.Protocol` below. The classes that do the work today satisfy them as they
are (structurally, nothing subclasses anything), and a registry maps a name to a factory for
each part. The defaults (`DEFAULTS`) build exactly what the net adversary agent
(`net_adversary.AdversarialPlannerAgent`) builds today: nothing here changes a verdict, a node
count or a move.

| Part | What it computes | Default | Today's class |
|---|---|---|---|
| `Heuristic` | the relaxed h of one side, its relaxed plan, the plan's landmarks | `relaxed` | `relaxed.Relaxation` (one per side), read through `AndOrSearch.h` / `landmarks_at` |
| `Search` | a verdict for a position and a budget, with its proof tree | `pn-andor` | `adversarial.AndOrSearch.prove` |
| `Evaluator` | the leaf value of the expectimax, P(win) | `race-v1` | `adversarial.Expectimax.win_probability` |
| `MovePolicy` | the move when nothing is proven | `playbook-v2` | `forge_reference.ForgeReferenceAgent` with `CastScorer` (cast equity on) |
| `Arbiter` | proof, policy or expectimax: whose move is played | `veto-margin` | `net_adversary.AdversarialPlannerAgent._overrides` / `_hidden_risk` |

One switch of the `Search` has a registry of its own, `BLOCK_ORDERS`: how the opponent's block
declarations are answered. `declared` (the default) is today's behaviour; `best-first` orders
them by the defender's value and answers the ones that leave the same position as combat ends
with one reply (`block_order.py`).

Three more switches of the `Search` read the combat bound (`combat_bound.py`: the damage that
gets through the defender's best block, a sum over the net's block primitives; no bound where
it meets one it does not read), each off by default: `ATTACK_ORDERS` (`guaranteed-damage`: my
lines that get more damage through are tried first), `REPLY_ORDERS` (`strongest`: a proof is
checked against the blocks that let the least through first) and `PROOF_GATES` (`top-k`: a
proof must survive those blocks before it is reported or played).

One part runs before the `Search`, off by default: `SUBGOAL_PLANNERS` (`combat-bound`: search my
own moves toward what the combat bound says is missing, the `Search` judging each position
reached, `subgoal.py`).

Which heuristic each part uses today:

- `Search` (`pn-andor`): the relaxed h of both sides (`Relaxation`, `budgets=True`), each cached
  per marking by `AndOrSearch.h`. Mine orders and initialises the proof numbers and gives the
  landmarks (`plan_landmarks`) that filter the opponent's replies; theirs gives their plan (the
  replies on their own route) and `threatened`. Loop acceleration reads mine without the learned
  pumps (`plain=True`) to choose K.
- `Evaluator` (`race-v1`): the same two relaxed h (through the search's cache) turned into turns
  (h / passes per round, never faster than the board's damage clock), then
  `equity.race_equity` of the two clocks, plus `card_value` x cards up, mapped to [0, 1].
- The expectimax that the evaluator serves orders my moves by my h, prunes the ones after which
  my h is infinite, and ranks the opponent's hidden-hand answers by my h after them.
- `MovePolicy` (`playbook-v2`): no net h at all. `CastScorer` values a cast with
  `equity.race_equity` too, on `equity.ZoneValuer`'s own clocks (from the Engine's view of the
  board, not from the net).
- `Arbiter` (`veto-margin`): no heuristic of its own; it compares the evaluator's P(win) values.

The relaxed h has two implementations with the same results: Python (`Relaxation.evaluate`) and
the compiled kernel (`netkernel.RelaxationKernel`, `_netkernel.pyx`). Today the flag
`DEEPDECK_NET_KERNEL` picks one when the relaxation is built (`relaxed`); `py-relaxed` and
`kernel-relaxed` pin one whatever the flag says.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from . import netkernel
from .adversarial import AdversarialResult, AndOrSearch, Expectimax, Landmarks, plan_landmarks
from .petri import PetriNet
from .relaxed import INF, HResult, Relaxation
from .search_state import (
    BEST_FIRST,
    DECLARED,
    GUARANTEED_DAMAGE,
    MATERIAL,
    PROOF_GATE,
    RELAXED,
    STRONGEST,
    WALK,
)
from .subgoal import COMBAT_BOUND, NONE, SubgoalPlanner, combat_bound_planner

if TYPE_CHECKING:
    from deepdeck_agent import Agent, Decision, DecisionResponse

# -- the parts ------------------------------------------------------------------------------------


@runtime_checkable
class Relaxed(Protocol):
    """One side's relaxed h (`relaxed.py`): what a `Heuristic` is made of, one per player.

    `evaluate(marking).h` is a number of actions (every move, the control net's passes
    included) to the side's `Victory` place in the delete relaxation with firing budgets, `inf`
    when out of reach; `.plan` is the relaxed plan (transition id -> firings). `omega`: with the
    learned pumps (`set_pumps`)."""

    net: PetriNet
    player: str
    goal: str
    pump_bodies: dict[str, tuple[str, ...]]

    def evaluate(self, marking: Mapping[str, float], omega: bool = True) -> HResult: ...

    def set_pumps(self, pumps: Iterable[tuple[str, Iterable[str], Iterable[str]]]) -> None: ...


@runtime_checkable
class Heuristic(Protocol):
    """The relaxed h of both sides of a position, as the search reads it.

    `h(marking)` is mine, `h(marking, theirs=True)` the opponent's: an `HResult` whose `.h` is a
    number of actions (passes included: divide by the passes in one round, 2 x the steps, for
    turns), `inf` when the goal is out of reach, and whose `.plan` is the relaxed plan.
    `landmarks_at(marking)` is the places my relaxed plan uses or that hurt it when they grow
    (`plan_landmarks`): an opponent's reply matters only if it touches one."""

    def h(self, marking: Mapping[str, float], *, theirs: bool = False) -> HResult: ...

    def landmarks_at(self, marking: Mapping[str, float]) -> Landmarks: ...


@runtime_checkable
class Search(Protocol):
    """Is there a move such that for every reply considered I win before the turn ends?

    `prove` spends at most `max_nodes` expansions and `max_seconds` of wall time and returns an
    `AdversarialResult`: `.status` is `PROVEN`, `DISPROVEN`, `UNPROVEN` (a disproof resting on a
    cut, no proof of the loss) or `BUDGET`; `.root` the tree, `.line` the principal line, `.nodes`
    the expansions made. `horizon`: the search ends at the end of the turn. `resume`: go on from
    the last search's tree when it holds this position."""

    def prove(self, marking: Mapping[str, float], *, max_nodes: int = ..., max_seconds: float = ...,
              horizon: bool = ..., resume: bool = ...) -> AdversarialResult: ...


@runtime_checkable
class Evaluator(Protocol):
    """The value of a leaf of the expectimax: an estimated P(win) in [0, 1] (1: I win, 0: I
    lose, 0.5: neither side can win). `root` is the position the expectimax started from (cards
    up are counted against it)."""

    def win_probability(self, marking: Mapping[str, float], root: Mapping[str, float]) -> float: ...


@runtime_checkable
class MovePolicy(Protocol):
    """The move played when nothing is proven: an Engine action for a decision (an `Agent`).
    Its value is the Engine's action itself, not a number; the arbiter may veto it."""

    async def make_decision(self, decision: Decision) -> DecisionResponse: ...


@runtime_checkable
class Arbiter(Protocol):
    """The follower's decision rule, on P(win) values (the evaluator's, in [0, 1]).

    A proof is followed when there is one. `follows_hidden_proof`: with the opponent's hand
    hidden, whether the proof's move (expected value `proof`) is still followed against the best
    expected move (`best`; None: not valued). `overrides`: whether the expectimax's best move
    (`best`) replaces the policy's move (`policy`)."""

    def overrides(self, best: float, policy: float) -> bool: ...

    def follows_hidden_proof(self, proof: float | None, best: float | None) -> bool: ...


# -- adapters -------------------------------------------------------------------------------------


class RelaxedHeuristic:
    """`Heuristic` from two relaxations (mine and the opponent's), with no cache: what
    `AndOrSearch.h(plain=False)` and `AndOrSearch.landmarks_at` compute. The search keeps its own
    cached copy; this adapter is for reading or swapping the heuristic on its own."""

    def __init__(self, me: Relaxation, them: Relaxation) -> None:
        self.me = me
        self.them = them

    def h(self, marking: Mapping[str, float], *, theirs: bool = False) -> HResult:
        return self.them.evaluate(marking) if theirs else self.me.evaluate(marking, True)

    def landmarks_at(self, marking: Mapping[str, float]) -> Landmarks:
        result = self.h(marking)
        if result.h == INF:
            return Landmarks()
        return plan_landmarks(self.me, result)


RelaxedFactory = Callable[[PetriNet, str], Relaxation]
"""(net, player) -> that player's relaxation (`budgets=True`, as the search builds it)."""


def relaxed(net: PetriNet, player: str) -> Relaxation:
    """Today's relaxation: Python, or the kernel when `DEEPDECK_NET_KERNEL` is on and built."""
    return Relaxation(net, player, budgets=True)


def py_relaxed(net: PetriNet, player: str) -> Relaxation:
    """The relaxation's Python evaluation, whatever the kernel flag says."""
    relaxation = Relaxation(net, player, budgets=True)
    relaxation.kernel = None
    return relaxation


def kernel_relaxed(net: PetriNet, player: str) -> Relaxation:
    """The relaxation through the compiled kernel, whatever the flag says (raises `RuntimeError`
    when the kernel is not built, `netkernel.Unsupported` when it cannot express the net). The
    net's own moves (`net.kernel`) are left as they are."""
    if not netkernel.available():
        raise RuntimeError("the net kernel is not built (python scripts/build_netkernel.py)")
    relaxation = Relaxation(net, player, budgets=True)
    if relaxation.kernel is None:
        net_kernel = netkernel.build_net_kernel(net)
        relaxation.kernel = netkernel.RelaxationKernel(
            relaxation, netkernel.build_relaxation_kernel(relaxation, net_kernel), net_kernel)
    return relaxation


def _opponent(net: PetriNet, player: str) -> str:
    return next(p for p in net.players if p != player)


def heuristic(net: PetriNet, player: str = "me", name: str = "relaxed") -> RelaxedHeuristic:
    """The `Heuristic` named `name` (`HEURISTICS`) for `player` against its opponent."""
    make = HEURISTICS[name]
    return RelaxedHeuristic(make(net, player), make(net, _opponent(net, player)))


def pn_andor(net: PetriNet, player: str = "me", *, heuristic: str | None = None,
             block_order: str | None = None) -> AndOrSearch:
    """The AND/OR proof-number search (`AndOrSearch`). `heuristic` None: its own relaxations,
    exactly as the agent builds it (`AndOrSearch(net, "me")`); else the named one (`HEURISTICS`)
    for both sides. `block_order` None: the search's own (`DECLARED`, or what
    `DEEPDECK_BLOCK_ORDER` says); else the named one (`BLOCK_ORDERS`)."""
    if heuristic is None:
        search = AndOrSearch(net, player)
    else:
        make = HEURISTICS[heuristic]
        search = AndOrSearch(net, player, relaxation=make(net, player),
                             opponent_relaxation=make(net, _opponent(net, player)))
    return search if block_order is None else BLOCK_ORDERS[block_order](search)


def declared_blocks(search: AndOrSearch) -> AndOrSearch:
    """Today's block answers: the declarations in the enumeration's order, each a reply of its
    own (the natural ones past `max_block_sets`, the walk in chunks for the verification)."""
    search.block_order = DECLARED
    search.block_value_name = MATERIAL
    search.block_evaluator = None
    return search


def best_first_blocks(search: AndOrSearch, *, evaluator: str | None = None) -> AndOrSearch:
    """The block declarations best defence first, one position to solve per outcome
    (`block_order.py`). `evaluator` None: a block's value is read from the marking after combat
    (alive, creatures traded, damage taken); else the named one (`EVALUATORS`) gives my P(win)
    there, ahead of the trade (two relaxed evaluations per declaration: for the search's few
    declarations, slow for a long walk)."""
    search.block_order = BEST_FIRST
    search.block_value_name = MATERIAL if evaluator is None else evaluator
    search.block_evaluator = None if evaluator is None else EVALUATORS[evaluator](search).win_probability
    return search


def relaxed_attacks(search: AndOrSearch) -> AndOrSearch:
    """Today's first proof numbers: a node's relaxed h."""
    search.attack_order = RELAXED
    return search


def guaranteed_damage_attacks(search: AndOrSearch) -> AndOrSearch:
    """A node's first proof number is its relaxed h discounted by the share of the defender's
    life an all-out attack from it takes against the best block (`damage_through.py`)."""
    search.attack_order = GUARANTEED_DAMAGE
    return search


def walk_replies(search: AndOrSearch) -> AndOrSearch:
    """Today's verification: the block declarations in the walk's order."""
    search.reply_order = WALK
    return search


def strongest_replies(search: AndOrSearch, *, count: int | None = None) -> AndOrSearch:
    """The verification tries first the `count` block declarations that let the least damage
    through (`AndOrSearch.strongest_replies` when None), then walks the others."""
    search.reply_order = STRONGEST
    if count is not None:
        search.strongest_replies = count
    return search


def no_gate(search: AndOrSearch) -> AndOrSearch:
    """Today's behaviour: a proof is reported as the search found it."""
    search.proof_gate = 0
    return search


def top_k_gate(search: AndOrSearch, *, k: int = PROOF_GATE) -> AndOrSearch:
    """A proof must survive the `k` block declarations that let the least damage through at
    each of its combat nodes before it is reported or played (`AndOrSearch.gate`)."""
    search.proof_gate = k
    return search


def no_planner(judge: AndOrSearch) -> None:
    """Today's behaviour: the proof search alone."""
    return None


def race_v1(search: AndOrSearch) -> Expectimax:
    """The expectimax whose leaf is today's `win_probability`: the race between the two relaxed
    clocks (`equity.race_equity`) plus `search.card_value` x cards up."""
    return Expectimax(search)


def playbook_v2(agent: Agent | None = None) -> Agent:
    """Playbook v2: the Forge reference agent with priority casts scored in equity
    (`CastScorer`). `agent`: a deck's own agent (`programmatic.load_programmatic_agent`) turned
    into its Playbook v2 variant, as `enable_cast_equity` does; None: the balanced profile."""
    if agent is None:
        from ..forge_reference import ForgeReferenceAgent

        return ForgeReferenceAgent(cast_equity=True)
    from ..programmatic import enable_cast_equity

    return enable_cast_equity(agent, True)


DEFAULT_MARGIN = 0.05
"""`AdversarialPlannerAgent`'s default `margin`, in P(win)."""


@dataclass(frozen=True)
class VetoMarginArbiter:
    """Today's rule (`AdversarialPlannerAgent._overrides`, `_hidden_risk`): the expectimax
    vetoes the policy's move when its best move is better by `margin` in P(win), or wins surely
    where the policy's does not; a proof under a hidden hand is followed while its move is within
    `margin` of the best expected move (or was not valued)."""

    margin: float = DEFAULT_MARGIN

    def overrides(self, best: float, policy: float) -> bool:
        if best >= 1.0 > policy:
            return True  # another move wins whatever the opponent holds
        return best - policy >= self.margin

    def follows_hidden_proof(self, proof: float | None, best: float | None) -> bool:
        return proof is None or best is None or best - proof <= self.margin


# -- registries -----------------------------------------------------------------------------------

HEURISTICS: dict[str, RelaxedFactory] = {
    "relaxed": relaxed,
    "py-relaxed": py_relaxed,
    "kernel-relaxed": kernel_relaxed,
}
"""One side's relaxation by name; `heuristic(net, player, name)` pairs two into a `Heuristic`."""

SEARCHES: dict[str, Callable[..., Search]] = {"pn-andor": pn_andor}
"""(net, player) -> a `Search`."""

EVALUATORS: dict[str, Callable[[AndOrSearch], Evaluator]] = {"race-v1": race_v1}
"""(search) -> an `Evaluator` (today the `Expectimax`, whose `run` is the veto's search)."""

BLOCK_ORDERS: dict[str, Callable[..., AndOrSearch]] = {DECLARED: declared_blocks, BEST_FIRST: best_first_blocks}
"""(search) -> the same search, its block answers set: `declared` (today's, the default) or
`best-first` (best defence first, grouped by outcome; `evaluator=` names the value of a block).
`AndOrSearch.block_order` and `DEEPDECK_BLOCK_ORDER` set the same switch without the registry."""

ATTACK_ORDERS: dict[str, Callable[..., AndOrSearch]] = {RELAXED: relaxed_attacks,
                                                         GUARANTEED_DAMAGE: guaranteed_damage_attacks}
"""(search) -> the same search, its first proof numbers set: `relaxed` (today's, the default) or
`guaranteed-damage`. `AndOrSearch.attack_order` and `DEEPDECK_ATTACK_ORDER` set the same switch."""

REPLY_ORDERS: dict[str, Callable[..., AndOrSearch]] = {WALK: walk_replies, STRONGEST: strongest_replies}
"""(search) -> the same search, the order its proofs are checked against block declarations in:
`walk` (today's, the default) or `strongest`. `AndOrSearch.reply_order`, `DEEPDECK_REPLY_ORDER`."""

PROOF_GATES: dict[str, Callable[..., AndOrSearch]] = {"none": no_gate, "top-k": top_k_gate}
"""(search) -> the same search, its gate set: `none` (today's, the default) or `top-k` (`k=`).
`AndOrSearch.proof_gate` and `DEEPDECK_PROOF_GATE` set the same switch."""

SUBGOAL_PLANNERS: dict[str, Callable[[AndOrSearch], SubgoalPlanner | None]] = {
    NONE: no_planner, COMBAT_BOUND: combat_bound_planner}
"""(a proof search of the planner's own) -> the planner run before the `Search` at my main phase:
`none` (the default) or `combat-bound`. `AdversarialPlannerAgent.subgoal_planner` and
`DEEPDECK_SUBGOAL_PLANNER` pick one."""

POLICIES: dict[str, Callable[..., Agent]] = {"playbook-v2": playbook_v2}
"""(agent or nothing) -> a `MovePolicy`."""

ARBITERS: dict[str, Callable[..., Arbiter]] = {"veto-margin": VetoMarginArbiter}
"""(margin) -> an `Arbiter`."""

DEFAULTS = {"heuristic": "relaxed", "search": "pn-andor", "evaluator": "race-v1",
            "policy": "playbook-v2", "arbiter": "veto-margin"}
"""Today's wiring, one name per part."""


if TYPE_CHECKING:
    # mypy checks that today's classes satisfy the parts as they are
    def _conforms(relaxation: Relaxation, search: AndOrSearch, expectimax: Expectimax, agent: Agent) -> None:
        _relaxed: Relaxed = relaxation
        _heuristic: Heuristic = search
        _adapter: Heuristic = RelaxedHeuristic(relaxation, relaxation)
        _search: Search = search
        _evaluator: Evaluator = expectimax
        _policy: MovePolicy = agent
        _arbiter: Arbiter = VetoMarginArbiter()

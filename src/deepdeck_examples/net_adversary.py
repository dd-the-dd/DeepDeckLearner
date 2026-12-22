"""Playbook v3.1: Playbook v3 against an opponent who answers (AND-OR search in the effect net).

Playbook v3 (`net_planner.py`) plans as if the opponent never acts. Here each priority, attack or
block decision of my turn first runs a proof-number search (`effect_graph/adversarial.py`): is
there a line that wins this turn against every response the opponent has (blocks, abilities, its
own route to victory, cut to the responses that touch my plan's landmarks)?

- **Proven:** the line is kept and followed. At each later decision the Engine's position is
  checked against the proof tree (life, poison, the end-of-game places, creatures and cards in
  hand per side, the step): a position the proof foresaw gives the next move without a new
  search; a position it did not foresee is a mismatch, the line is dropped and Playbook v2 plays
  that decision (the net was wrong somewhere). A proof that answers only some of the
  opponent's blocks (`AndOrSearch.sound`) is followed only once it is verified against every
  reply the net allows: until then the search goes on while the budget lasts, and a proof
  still unchecked when it runs out counts as no proof (the budget).
- **Not proven:** Playbook v2 picks the action, then an expectimax (*-minimax: my moves take the
  max, draws are chance nodes, the opponent's answers are weighted by the probability that it
  holds them) values each of my moves as an estimated P(win). v2's choice stands unless another
  move is better by `margin` (in probability), or wins surely where v2's does not: the search
  vetoes, it does not replace the playbook. h only prunes and ranks the opponent's answers.
- **Hidden hand:** a proof covers the answers the opponent surely has (the board, a hand it has
  shown). When its hand is hidden, the proof's move must also be within `margin` of the best
  expected move, or Playbook v2 and the expectimax decide.
- **Loops:** the search may prove a line through a loop step (`AndOrSearch.accelerate`: a pumping
  cycle of my moves played K times, one step of the proof). The follower plays it through a loop
  cursor: one body move per decision, each position checked against the one the body's next
  move reaches (no search inside the loop), never more than the proof's K iterations, an early
  stop only where the Engine already shows the position after the loop (or a node below it). A
  reply of the opponent inside the loop drops the line, and the search starts again from the
  Engine's position. A proof whose loops the Engine cannot take (its priority actions per
  window, its repeat allowance, the time left: `LoopBudget`) is not played. With the Engine's
  loop shortcut (CR 732.2a, on by default), the cap on a loop step is the shortcut's 1000 cycles
  from the first search, and the cursor proposes the loop's remaining cycles in one go at the
  offer (after two iterations by hand: the Engine offers a cycle that repeated the one before),
  the Engine replays them (`_loop_shortcut`). An opponent who shortens the count leaves the rest
  to the cursor; one who refuses it, or an Engine that never offers it, sends a loop the hand
  cannot finish back to the search, which plays it by hand (`LoopBudget.unoffered`).
  The opponent's own shortcut is accepted with every breakpoint kept.

Every decision says which responses were considered, the answer feared with its probability,
and the expected value of each candidate move.
"""

from __future__ import annotations

import os
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from deepdeck_agent import Agent, Decision, DecisionResponse
from deepdeck_agent.decisions import Action

from oracle_ai.decision_choices import (
    LOOP_SHORTCUT_ACCEPTED_ITERATIONS,
    LOOP_SHORTCUT_BREAKPOINTS,
    LOOP_SHORTCUT_ITERATIONS,
    PROPOSE_LOOP_SHORTCUT,
)

from .effect_graph.adversarial import (
    BUDGET,
    CARD_VALUE,
    DISPROVEN,
    ENGINE_LOOP_PERIOD,
    ENGINE_SHORTCUT_CYCLES,
    LOOP,
    PROVEN,
    UNPROVEN,
    VERIFY_WALK_SHARE,
    AdversarialResult,
    AndOrSearch,
    Expectimax,
    Holdings,
    LoopBudget,
    Node,
    loop_body,
)
from .effect_graph.comparator import (
    Divergence,
    _keys_of_place,
    blame,
    compare,
    favourable,
    hidden_keys,
    observed_view,
    view,
)
from .effect_graph.components import SUBGOAL_PLANNERS, VetoMarginArbiter
from .effect_graph.petri import APPROX_PREFIX, PetriNet, Transition, marking_from_decision
from .effect_graph.petri_zones import COLORS
from .effect_graph.prune import Pruned, prune
from .effect_graph.search import SearchResult, Step
from .effect_graph.subgoal import SubgoalPlanner, default_subgoal_planner
from .forge_reference import _option_label
from .forge_reference import target_players as _target_players
from .loop_shortcut import loop_shortcut_response
from .net_planner import (
    NOT_ACTIONS,
    PASSES,
    NetPlannerAgent,
    _acting_card,
    _fold,
    _names,
    _permanent_state,
    _same_card,
    _same_face,
)

MODEL = "net-andor/v2"
PLAYSET = 4
"""Copies assumed of an opponent card seen but not in my list (a constructed playset)."""
HARMFUL_COUNTERS = frozenset({"-1/-1", "stun", "poison"})
"""Counters on a permanent of mine that one more of hurts (proliferate leaves it out)."""
MAX_DIVERGENCES = 200
"""Divergences kept for the summary (the most recent)."""
LOOP_DECISION_MS = 100.0
"""The game time one Engine decision takes while a loop is played (the round trip and both
agents' answers; the follower's own answer is well under a millisecond): it turns the time a
proof's loops may take into Engine decisions (`LoopBudget.decisions`)."""
LOOP_SECONDS = 600.0
"""The game time a proof's loops may take (`AdversarialPlannerAgent.loop_seconds`): a third of a
bench match's default 1800 s timeout. The Engine's decision clock (`remainingMs`), when it runs,
caps it too."""
KEEP_ORDER = "keep the current order"
"""The Engine's option that declines an optional shuffle of a library (as `_option_label` reads it)."""
LOOP_STALLS = 2
"""Decisions the loop cursor may see the Engine still before a body move it sent (the move did
not happen) before it drops the line."""
LOOP_SHORTCUT_EVENT = "loopShortcutCompleted"
"""The Engine's event when a loop shortcut ends (its cycles requested and performed, why it
stopped)."""


class AdversarialPlannerAgent(NetPlannerAgent):
    """Playbook v3.1 around a fallback agent (Playbook v2)."""

    def __init__(self, fallback: Agent, *, pns_nodes: int = 3000, pns_ms: float = 400.0,
                 first_pns_ms: float = 1500.0, expectimax_ms: float = 300.0, depth: int = 2,
                 margin: float = 0.05, carry_tree: bool = False, play_most_proving: bool = False,
                 pay_as_planned: bool = True, workers: int = 1, parallel: str = "split",
                 prune_dead: bool = True, loop_acceleration: bool | None = None,
                 loop_seconds: float = LOOP_SECONDS, loop_shortcut: bool | None = None,
                 block_order: str | None = None, attack_order: str | None = None,
                 reply_order: str | None = None, proof_gate: int | None = None,
                 subgoal_planner: str | None = None, subgoal_share: float = 0.25,
                 subgoal_nodes: int = 4000) -> None:
        super().__init__(fallback, max_nodes=pns_nodes, max_ms=pns_ms)
        self.subgoal_planner = default_subgoal_planner() if subgoal_planner is None else subgoal_planner
        """The planner run before the proof search at my first main phase
        (`components.SUBGOAL_PLANNERS`): "none" (the default) or "combat-bound"
        (`effect_graph/subgoal.py`). None: what `DEEPDECK_SUBGOAL_PLANNER` says."""
        self.subgoal_share = subgoal_share
        """The share of a decision's proof budget the planner may take; the search has the rest."""
        self.subgoal_nodes = subgoal_nodes
        """Positions the planner may expand toward its subgoals in one decision."""
        self._planners: dict[int, tuple[PetriNet, SubgoalPlanner | None]] = {}
        self.attack_order = attack_order
        """The proof search's first proof numbers (`AndOrSearch.attack_order`,
        `components.ATTACK_ORDERS`): "relaxed" or "guaranteed-damage". None: the search's own
        default ("relaxed", or what `DEEPDECK_ATTACK_ORDER` says)."""
        self.reply_order = reply_order
        """The order a proof is checked against block declarations in (`AndOrSearch.reply_order`,
        `components.REPLY_ORDERS`): "walk" or "strongest". None: the search's own default
        ("walk", or what `DEEPDECK_REPLY_ORDER` says)."""
        self.proof_gate = proof_gate
        """The gate (`AndOrSearch.proof_gate`, `components.PROOF_GATES`): the strongest block
        declarations a proof must survive at each combat node before it is reported, and before
        the move closest to a proof is played (`play_most_proving`): a move whose proof the gate
        rejected is not played. 0: off. None: the search's own default (0, or what
        `DEEPDECK_PROOF_GATE` says)."""
        self.block_order = block_order
        """How the proof search answers the opponent's block declarations
        (`AndOrSearch.block_order`, `components.BLOCK_ORDERS`): "declared" or "best-first".
        None: the search's own default ("declared", or what `DEEPDECK_BLOCK_ORDER` says)."""
        if loop_acceleration is None:
            loop_acceleration = os.environ.get("DEEPDECK_LOOP_ACCELERATION", "") != "0"
        self.loop_acceleration = loop_acceleration
        """On by default (`DEEPDECK_LOOP_ACCELERATION=0` or `loop_acceleration=False` turns it off):
        the proof search plays pumping cycles as loop steps (`AndOrSearch.accelerate`), each capped
        by what the Engine lets the follower play (`_loop_budget`), and the follower plays them
        with its loop cursor (`_follow_loop`)."""
        self.loop_seconds = loop_seconds
        """The game time a proof's loops may take (`LOOP_SECONDS`)."""
        if loop_shortcut is None:
            loop_shortcut = os.environ.get("DEEPDECK_LOOP_SHORTCUT", "") != "0"
        self.loop_shortcut = loop_shortcut
        """On by default (`DEEPDECK_LOOP_SHORTCUT=0` or `loop_shortcut=False` turns it off): from the
        first search, a loop step is capped by what the Engine's shortcut replays
        (`LoopBudget.shortcut`), and the loop cursor proposes the loop's remaining cycles in one go
        when the Engine offers it (`_loop_shortcut`). A loop the Engine does not offer to shortcut
        (or the opponent refuses) is searched again by hand (`_unoffered`)."""
        self._shortcut_offered = False
        """Whether the Engine has shown its loop-shortcut protocol (a proposal option, one of its
        decisions or its `loopShortcutCompleted` event): an Engine capability, kept across games
        (counted in `loop.shortcutSeen`; the cap does not wait for it)."""
        self._unoffered: set[str] = set()
        """Loop step ids the Engine did not shortcut this game (no offer after the cycles that
        should show it, or the opponent refused it): played by hand (`LoopBudget.unoffered`)."""
        self.workers = workers
        """Processes for the proof search: 1 (default) searches here; more run a
        `ParallelProver` (`effect_graph/parallel.py`), whose first proof wins. Its tree stays in
        the workers, so `carry_tree` does not resume with it."""
        self.parallel = parallel
        """With `workers` > 1: "split" (each worker a share of my first moves) or "portfolio"
        (each worker the whole tree in its own order)."""
        self._prover: Any = None
        self.pay_as_planned = pay_as_planned
        """A planned move with mana steps taps those sources in the Engine first, one mana ability
        per decision, then casts with that mana: the Engine's own payment would pick its sources."""
        self._paying: dict[str, Any] | None = None
        """The move being paid for: its turn, net and the steps left (mana, then the action)."""
        self.first_pns_ms = first_pns_ms
        self.carry_tree = carry_tree
        """Off by default. Keep the proof tree from one decision to the next: when the new
        position is a node of it (whoever chose the move that reached it), the search goes on
        from that node, so the budgets along a line add up (`AndOrSearch.prove(resume=True)`)."""
        self.play_most_proving = play_most_proving
        """Off by default (with `carry_tree`). When a proof search runs out of budget with the
        opponent's hand known (full information, as in a puzzle), play my move closest to a proof
        (the most-proving child) instead of Playbook v2's. A short search can rank a move first
        on numbers no evaluation backs yet (a child never evaluated counts 1)."""
        """The first proof search of each of my turns gets this budget; the others `pns_ms`."""
        self._proved_turn: Any = None
        self.divergences: list[dict[str, Any]] = []
        """The view quantities on which the Engine left the proven lines, blamed on a transition
        and its IR primitive (the most recent `MAX_DIVERGENCES`)."""
        self._distrust: dict[str, Any] | None = None
        self._misplay: str | None = None
        """Why the follower's last move could not be played as the line's step said (no Engine
        option matched it): the next mismatch is then the follower's, not a gap of the net."""
        self._aimed: tuple[frozenset[str], str, bool] | None = None
        """The last planned step's (source cards, target card, the target is the opponent's): a
        target its trigger chooses as it resolves (a `resolutionChoice`) is that one."""
        self._colours: list[tuple[str, str]] = []
        """The colours the plan's mana triggers add after its next move (card, colour), in order:
        the "add one mana of any colour" choice each asks as it resolves."""
        self._dredge: str | None = None
        """The card the plan dredges in place of the draw its next move makes (`_dredge_after`)."""
        self._draws = False
        """Whether the draw the plan's next move makes is a plain one (`_draws_after`): not a dredge."""
        self._riots: list[tuple[str, int, bool]] = []
        """The riot choices of the creatures of mine the plan's next move puts onto the battlefield
        (`_riots_after`), in order: (the card, the +1/+1 counters left to take, then haste)."""
        self._trigger_aims: list[tuple[frozenset[str], str, bool, int | None]] = []
        """The targets the plan's triggers pick after its next move (`trigger:...@<kind>`), in
        order: (their card, the target's card, it is the opponent's, its +1/+1 counters when the
        kind is counted). An enter trigger's target is asked as it goes on the stack (a
        `resolutionChoice`): the option naming that card."""
        self._trigger_players: list[tuple[frozenset[str], bool]] = []
        self._payments: list[tuple[frozenset[str], bool, str | None, int | None]] = []
        """The optional payments the plan's triggers make or decline after its next move
        (`_trigger_payments`), in order."""
        """The players the plan's triggers target after its next move (`trigger:...`, provenance
        `targetPlayer`), one per firing, in order: (their card, it is the opponent). The variant
        `...^self` aims at its controller, the other at the opponent."""
        self._picks: tuple[frozenset[str], Counter[str], str] | None = None
        """The last planned step's (acting cards, cards it picks by name with their counts, its label): the
        targets its card chooses as it is cast or activated (a `resolutionChoice`, `castingTargets`
        or `activationTargets`) are those cards, e.g. X cards returned from a graveyard."""
        self._picks_miss: str | None = None
        """Why `_planned_picks` could not map the plan's cards to an option (logged in the
        explanation of Playbook v2's answer)."""
        self._copy: tuple[frozenset[str], str] | None = None
        self._equip: tuple[str, str] | None = None
        """The planned equip activation and where its `attach` step puts the Equipment (a
        creature kind, or `stays`): the Engine's option whose `equipTarget` is that creature."""
        self._returns: tuple[str, str, bool] | None = None
        """The last planned land play's (card, land it returns to hand, a tapped one): the land
        its enter trigger's choice (a `resolutionChoice` card selection) returns."""
        """The last planned step's (entering card, card it copies): the permanent its "enter as a
        copy" replacement (a `replacementChoice`, `entryCopy`) copies."""
        self._convoke: tuple[Step, list[tuple[str, str]], list[tuple[str, str]]] | None = None
        """The plan's next move and how it pays a convoke cast (`_convoke_payment`): the creatures
        it taps for convoke (card, zone), and the mana it taps for the rest (card, colour). Read
        only when that very move is matched: another move matched against the Engine (a refused
        move check, a held line) has no planned payment."""
        """Set when a proven line did not match the Engine: the turn it happened and what was
        expected. The net was wrong somewhere, so no proof is searched (nor followed) again that
        turn: Playbook v2 decides, under the expectimax's veto."""
        self._discards: list[tuple[str | None, str, bool]] = []
        """The discards the plan makes as its next move resolves (`_plan_discards`): (the card
        whose effect asks them, None for any; the card discarded; discarded instead of the whole
        count, "unless you discard ..."), in order."""
        self._held_node: Node | None = None
        """The line's node `_held_line` found, for the decision being answered."""
        self._later: list[Step] = []
        """The plan's steps after the move being paid for (`_pay`): its rest, once it is made."""
        self._rest: tuple[PetriNet, list[Step]] | None = None
        """The plan's steps after its last move played (`_first_action`), in its net: what the
        choices made as the move resolves follow (the order of its triggers, a copy's target)."""
        self._trigger_taps: tuple[PetriNet, frozenset[str], list[Step]] | None = None
        """The mana the plan makes for its next trigger to pay with as it resolves (`_trigger_taps`):
        (the net, the trigger's card, the taps left), made while that trigger is on top of the stack."""
        self._delves: tuple[Counter[str], int, frozenset[str]] | None = None
        """The plan's delve exiles after its last move (`_plan_delves`): (the cards it exiles by
        name, how many with no use there, the graveyard cards its later steps use)."""
        self._copy_aims: list[tuple[str | None, str, bool, str | None]] = []
        """The targets the plan's copies of a spell take (`_copy_aims`): (the copied spell, the
        target's card, it is the opponent's, the zone it is read in), in order."""
        self._looks: list[tuple[frozenset[str], list[str]]] = []
        """The plan's looks at the top of my library that the Engine has not resolved, each with the
        order the plan puts the cards back in (`_planned_looks`)."""
        self._look: tuple[str, list[str]] | None = None
        """The look being answered: its object on the stack, the plan's order for its cards."""
        self.expectimax_ms = expectimax_ms
        self.depth = depth
        self.margin = margin
        self._andor: dict[int, tuple[PetriNet, AndOrSearch]] = {}
        self.prune_dead = prune_dead
        """On by default: each search root searches the net without the transitions it can never
        fire (`effect_graph.prune`: a guard-free place closure, hidden cards counted as present)."""
        self._pruned: dict[int, Pruned] = {}
        self._line: dict[str, Any] | None = None
        self._banned: set[str] = set()
        self._banned_turn: Any = None
        self.h_me_ms: list[float] = []
        self.h_opp_ms: list[float] = []
        self.pns_ms: list[float] = []
        self.expectimax_ms_list: list[float] = []
        self._card_value: tuple[Any, float] | None = None

    # -- the search: follow a proven line, else prove one

    def _searcher(self, decision: Decision) -> tuple[PetriNet, AndOrSearch]:
        net, _ = self._net(decision)
        if self.prune_dead:
            net = self._pruned_net(net, decision)
        cached = self._andor.get(id(net))
        if cached is None or cached[0] is not net:
            if len(self._andor) > 16:
                self._andor.clear()
            with self.clock.phase("searchObject"):
                cached = self._andor[id(net)] = (net, AndOrSearch(net, "me"))
            self.clock.note("searchObject", "built")
            if self.workers > 1:
                # the workers load the new net now, beside this process's work before the
                # search, not on the search's clock (`ParallelProver.load`)
                with self.clock.phase("workerLoad"):
                    self._parallel_prover().load(net, "me")
        elif "searchObject" not in self.clock.notes:
            self.clock.note("searchObject", "hit")
        return net, cached[1]

    def _pruned_net(self, net: PetriNet, decision: Decision) -> PetriNet:
        """`net` without the transitions this position can never fire (`effect_graph.prune`):
        the pruned net of an earlier root while it covers this one (so the search and its tree
        carry on), else pruned again from here."""
        with self.clock.phase("marking"):
            marking = marking_from_decision(net, {"playerId": decision.player_id, "observation": decision.game.raw},
                                            decks={"me": self._deck})
        with self.clock.phase("prune"):
            known = self._pruned.get(id(net))
            if known is not None and known.base is net and known.covers(marking):
                self.counters["prune.reused"] += 1
                if "prune" not in self.clock.notes:
                    self.clock.note("prune", "hit")
                return known.net
            if len(self._pruned) > 16:
                self._pruned.clear()
            known = self._pruned[id(net)] = prune(net, [marking])
        self.clock.note("prune", "built")
        self.counters["prune.built"] += 1
        self.counters["prune.dropped"] += known.dropped
        return known.net

    def _marking(self, net: PetriNet, decision: Decision) -> dict[str, float]:
        with self.clock.phase("marking"):
            marking = marking_from_decision(net, {"playerId": decision.player_id, "observation": decision.game.raw},
                                            decks={"me": self._deck})
            return net.settle(marking)

    def _holdings(self, decision: Decision, net: PetriNet, marking: Mapping[str, float]) -> Holdings | None:
        """The opponent's hidden cards: None when its hand is shown (full information). Each card
        of its the net knows: the copies in my list when I play it (else a playset), less the ones
        seen; unseen = its library and hidden hand."""
        opponent = next((p for p in decision.game.raw.get("players") or []
                         if isinstance(p, Mapping) and str(p.get("id")) != decision.player_id), None)
        if opponent is None:
            return None
        hand = opponent.get("hand")
        if isinstance(hand, list):
            hidden = float(sum(1 for c in hand if isinstance(c, Mapping) and _hidden(c)))
        else:
            hidden = _number(opponent.get("handCount") or opponent.get("handSize"))
        if hidden <= 0:
            return None  # its hand is shown (or empty): full information
        mine = Counter(str(_definition(c).get("name", "")) for c in self._deck or [])
        seen: Counter[str] = Counter()
        for zone in ("battlefield", "graveyard", "exile"):
            for card in opponent.get(zone) or []:
                if isinstance(card, Mapping):
                    seen[str(_definition(card).get("name") or card.get("name") or "")] += 1
        copies = {}
        for key in net.cards:
            side, _, name = key.partition(":")
            if side == "opponent":
                copies[name] = float(max(0, (mine.get(name) or PLAYSET) - seen.get(name, 0)))
        return Holdings(copies, unseen=marking.get("lib:opponent", 0.0) + hidden, hand=hidden)

    def _prepare(self, decision: Decision, net: PetriNet, andor: AndOrSearch, marking: Mapping[str, float]) -> None:
        with self.clock.phase("prepare"):
            andor.holdings = self._holdings(decision, net, marking)
            andor.card_value = self._mean_draw(decision)

    def _mean_draw(self, decision: Decision) -> float:
        """A card's equity in hand: `ZoneValuer.mean_draw` of my library, once a turn."""
        turn = decision.game.turn
        if self._card_value is None or self._card_value[0] != turn:
            value = CARD_VALUE
            try:
                from .equity import DeckPlan, ZoneValuer

                value = ZoneValuer(decision.game, DeckPlan.from_known_deck(self._deck or [])).mean_draw()
            except Exception:  # noqa: BLE001 - an estimate only
                pass
            self._card_value = (turn, max(0.0, min(0.5, float(value))))
        return self._card_value[1]

    def _search(self, decision: Decision) -> tuple[PetriNet, SearchResult]:
        """A move being paid for goes on (its next tap, or its action once the mana is made);
        otherwise the line or the search's plan, whose first move's taps are then played first."""
        paying, self._paying = self._paying, None
        self._later = []
        if paying is not None and paying["turn"] == decision.game.turn and \
                (not decision.game.raw.get("stack") or self._line is not None):
            # (with a stack only while the line holds activations on it or keeps my spell on it: `_priority`)
            started = time.perf_counter()
            net, steps = paying["net"], list(paying["steps"])
            self.counters["pay.step"] += 1
            self._later = list(paying.get("later") or [])
            self._pay(decision, net, steps, self._later)
            return net, SearchResult("found", steps, seconds=time.perf_counter() - started)
        net, result = self._search_plan(decision)
        if result.status == "found":
            if self.pay_as_planned and _leading_taps(net, result.plan) > 1:
                result.plan = _floating_taps_last(net, self._marking(net, decision), result.plan)
            self._pay(decision, net, result.plan)
        return net, result

    def _pay(self, decision: Decision, net: PetriNet, plan: Sequence[Step], later: Sequence[Step] = ()) -> None:
        """When the plan's first move starts with taps the Engine offers as mana abilities: tap
        the first now (`_first_action`) and keep the rest of the move for the next decisions."""
        if not self.pay_as_planned or not plan or net.transitions[plan[0].transition].kind != "mana":
            return
        end = next((i for i, s in enumerate(plan) if net.transitions[s.transition].kind not in NOT_ACTIONS), None)
        if end is None or any(net.transitions[s.transition].kind != "mana" for s in plan[:end]):
            return
        if any(net.transitions[s.transition].provenance.get("convoke") for s in plan[:end]):
            # creatures tapped for convoke: the cast's own payment (its `convokeCount`), the Engine pays
            self.counters["pay.convoke"] += 1
            return
        if not self._matching(decision, net, plan[0]):
            self.counters["pay.engine"] += 1  # the Engine shows no such mana ability: it pays
            return
        # with the steps the Engine makes as the move resolves (its triggers, colours, discards,
        # the dredge in place of its draw), up to the next move or tap: what its choices as it
        # resolves follow
        tail = next((i for i, s in enumerate(plan[end + 1:], end + 1)
                     if net.transitions[s.transition].kind not in NOT_ACTIONS - {"mana"} | {"dredge"}), len(plan))
        self._paying = {"turn": decision.game.turn, "net": net, "steps": list(plan[1:tail]),
                        "later": [*plan[tail:], *later]}

    def _first_action(self, net: PetriNet, plan: Sequence[Step]) -> Step | None:  # type: ignore[override]
        if self._paying is not None and plan and net.transitions[plan[0].transition].kind == "mana":
            return plan[0]  # a tap of the move being paid for
        step = NetPlannerAgent._first_action(net, plan)
        self._convoke = _convoke_payment(net, plan, step)
        # a move paid for tap by tap was cut at the plan's next tap, which may pay for a trigger that
        # resolves before my next move: its choices are in the rest (each reader stops at that move)
        plan = [*plan, *self._later]
        self._colours = _trigger_colours(net, plan, step)
        self._equip = _equip_aim(net, plan, step)
        self._trigger_aims = _trigger_aims(net, plan, step)
        self._trigger_players = _trigger_players(net, plan, step)
        self._payments = _trigger_payments(net, plan, step)
        self._dredge = _dredge_after(net, plan, step)
        self._draws = _draws_after(net, plan, step)
        self._riots = _riots_after(net, plan, step)
        self._discards = _plan_discards(net, plan, step)
        start = next((i for i, s in enumerate(plan) if s is step), None)
        rest = plan[start + 1:] if start is not None else []
        self._trigger_taps = _trigger_taps(net, rest) if self.pay_as_planned else None
        self._later = []
        self._rest = (net, rest) if rest else None
        self._delves = _plan_delves(net, rest)
        self._copy_aims = _copy_aims(net, rest)
        # those of an earlier move still on the stack stay, after the new ones (`_search_plan`)
        self._looks, self._look = [*_planned_looks(net, plan[start:] if start is not None else []), *self._looks], None
        if step is not None and self._line is not None:
            # the moves the follower played: what they change, the Engine has done
            self._line.setdefault("played", set()).add(step.transition)
            if net.transitions[step.transition].kind in FOLLOWED:
                self._line["sent"] = [step.transition]  # one at most between two nodes of the line
        return step

    def _search_plan(self, decision: Decision) -> tuple[PetriNet, SearchResult]:
        started = time.perf_counter()
        if not decision.game.raw.get("stack"):
            self._looks, self._look = [], None  # every look of my earlier moves has resolved
        net, andor = self._searcher(decision)
        marking = self._marking(net, decision)
        self._prepare(decision, net, andor, marking)
        held, self._held_node = self._held_node, None
        if held is not None and self._line is not None and decision.game.raw.get("stack"):
            # my own activations wait on the stack (the line holds another or resolves one), or
            # my spell kept there (`kept_spells`) and the line goes on above it
            self.counters["line.followed"] += 1
            self.counters["line.heldStack"] += 1
            self._reach(self._line, held)
            followed = self._as_search(self._line["andor"], held, "followed", started)
            self._proof["verified"] = self._line.get("verified") is True  # `_as_search` resets the proof
            return self._line["net"], followed
        if decision.game.raw.get("stack"):
            # the net has no stack: something waits to resolve (a trigger of the line's own
            # move, too). `_priority` passes before this; here only when the Engine offers no
            # pass. A line in progress is kept
            self.counters["search.stack"] += 1
            return net, SearchResult("stack", seconds=time.perf_counter() - started)
        if self._line is not None:
            # the line is followed in the net it was proven in, even when the cards seen since
            # would build another one (a stolen creature leaves the opponent's zones)
            # (a loop's cursor: `_follow_loop`; its shortcut, after the follow: `_loop_shortcut`)
            line_net, line_andor = self._line["net"], self._line["andor"]
            seen = marking if line_net is net else self._marking(line_net, decision)
            with self.clock.phase("follow"):
                if self._line.get("loop") is not None:
                    node, divergences = self._follow_loop(line_andor, self._line, decision, seen)
                else:
                    node, divergences = self._follow(line_andor, self._line, decision, seen)
            misplay, self._misplay = self._misplay, None
            if node is not None and node.proven:
                self.counters["line.followed"] += 1
                self._reach(self._line, node)
                followed = self._as_search(line_andor, node, "followed", started)
                self._proof["verified"] = self._line.get("verified") is True
                return line_net, followed
            self.counters["line.mismatch"] += 1
            if misplay:
                self.counters["line.followerMismatch"] += 1
            for d in divergences:
                # a misplay of the follower is not the net misreading the Engine
                self.counters[f"{'follower' if misplay else 'divergence'}.{d.primitive or 'line'}"] += 1
            self.divergences = [*self.divergences, *({"turn": decision.game.turn, **d.to_dict(),
                                                      **({"follower": misplay} if misplay else {})}
                                                     for d in divergences)][-MAX_DIVERGENCES:]
            self._line = None
            # the Engine is not where the line said: prove again from where it is (the divergence
            # may not matter, or another line may win); the net is distrusted only if that fails
            found = self._prove_here(decision, net, andor, marking, started)
            if found[1].status == "found" and (self._proof or {}).get("how") == "proven":
                self.counters["line.reproved"] += 1
                return found
            self.counters["line.reproveFailed"] += 1
            self._distrust = {"turn": decision.game.turn, "step": decision.game.raw.get("step"),
                              "divergences": [d.to_dict() for d in divergences[:12]],
                              **({"follower": misplay} if misplay else {})}
            return net, SearchResult("mismatch", seconds=time.perf_counter() - started)
        self._line = None
        if self._distrust is not None and self._distrust["turn"] == decision.game.turn:
            # the net was wrong this turn: no proof (and no "disproven" give-up) until the next
            self.counters["search.distrust"] += 1
            return net, SearchResult("distrust", seconds=time.perf_counter() - started)
        return self._prove_here(decision, net, andor, marking, started)

    def _prove_here(self, decision: Decision, net: PetriNet, andor: AndOrSearch, marking: Mapping[str, float],
                    started: float) -> tuple[PetriNet, SearchResult]:
        """The proof search from the Engine's position (no line followed)."""
        self._ban_refused(decision, net, andor, marking)
        if not andor.my_turn(marking):
            self.counters["search.notMyTurn"] += 1
            return net, SearchResult("notMyTurn", seconds=time.perf_counter() - started)
        budget = self.max_ms if self._proved_turn == decision.game.turn else self.first_pns_ms
        self._proved_turn = decision.game.turn
        left = _time_left_ms(decision)
        if left is not None:
            # the answer must reach the Engine before its deadline, or it plays its default: the
            # search stops a margin before it, leaving the expectimax's veto its time
            cap = max(1.0, left - max(DEADLINE_MARGIN_MS, DEADLINE_MARGIN * left) - self.expectimax_ms)
            if cap < budget:
                budget = cap
                self.counters["pns.deadlineCapped"] += 1
        deadline = time.perf_counter() + budget / 1000
        self._configure(andor, decision)
        planned = self._plan_subgoals(decision, net, andor, marking, budget)
        if planned is not None:
            return self._adopt(decision, net, planned[0], marking, planned[1], started)
        if self.subgoal_planner != "none":
            budget = max(1.0, 1000 * (deadline - time.perf_counter()))  # what the planner left
        # the walk through block declarations gets one share of this decision's budget, across
        # the search and every round of `_verify_on`: past it the proof stays unverified
        andor.walk_budget, andor.walk_spent = VERIFY_WALK_SHARE * budget / 1000, 0.0
        try:
            if self.workers > 1:
                prover = self._parallel_prover()
                andor.resumed = False
                with self.clock.phase("pns"):
                    result = prover.prove(andor, marking, max_nodes=self.max_nodes, max_seconds=budget / 1000)
                self._record_workers(prover)
            else:
                with self.clock.phase("pns"):
                    result = andor.prove(marking, max_nodes=self.max_nodes, max_seconds=budget / 1000,
                                         resume=self.carry_tree)
            self._split_verification(result)
            self._record(result)
            self.pns_ms.append(1000 * result.seconds)
            self.counters[f"pns.{result.status}"] += 1
            for source, n in result.disproofs.items():
                # where the search's disproven leaves came from (`DISPROOF_SOURCES`): all but
                # "real" are cuts, a disproof resting on one is unproven
                self.counters[f"disproof.source.{source}"] += n
            if self.carry_tree and andor.resumed:
                self.counters["pns.resumed"] += 1
            for key in VERIFY_COUNTS:
                self.counters[f"verify.{key}"] += int(result.verify.get(key, 0))
            self._count_gate(result.verify)
            result = self._verify_on(andor, marking, result, deadline)
        finally:
            andor.walk_budget = None
        if result.status == "proven" and not self._adoptable(andor, result):
            # a proof over some of their blocks only, not checked against the others: their
            # natural blocks may still beat it, so it is not played (as when the budget runs out)
            self.counters["proof.unsoundRefused"] += 1
            return net, SearchResult("budget", nodes=result.nodes, seconds=result.seconds)
        if result.status == PROVEN and result.root is not None and not andor.loops_fit(result.root):
            # its loops need more of the Engine than it allows (`LoopBudget`): not playable
            self.counters["loop.overCap"] += 1
            return net, SearchResult("budget", nodes=result.nodes, seconds=result.seconds)
        if result.status == UNPROVEN:
            # disproven only through cuts (`DISPROOF_SOURCES`; a loop the net cannot represent may still win):
            # not a certain loss, so handled as a budget (best play), never as a dead position
            self.counters["root.unprovenDisproof"] += 1
        if result.status in (BUDGET, UNPROVEN) and self.carry_tree and self.play_most_proving \
                and andor.holdings is None and result.root is not None:
            if andor.proof_gate > 0:
                # the gate at the commit: no move whose proof it rejected, and the sub-proofs the
                # chosen move rests on are asked the strongest blocks first
                before = andor.gate_counts()
                move = andor.gated_most_proving_move(result.root)
                self._count_gate(andor.gate_counts(), before)
                if move is None:
                    self.counters["gate.noMove"] += 1
            else:
                move = andor.most_proving_move(result.root)
            if move is not None:
                steps, child = move
                if steps and steps[0].transition.startswith(LOOP):
                    # a loop step closest to a proof: its first move (the next search goes on)
                    steps = (andor._pumps.get(steps[0].transition) or loop_body(steps[0].transition))[0]
                self.counters["pns.carried"] += 1
                self._proof = {"how": "mostProving", "responses": [], "line": [(steps, "me")],
                               "pn": child.pn, "h": child.h_me, "nodes": result.nodes}
                return net, SearchResult("found", list(steps), nodes=result.nodes, seconds=result.seconds)
        if result.status != PROVEN or result.root is None:
            # only a disproof with proof is a dead position; an unproven one falls back as a budget
            status = "dead" if result.status == DISPROVEN else "budget"
            return net, SearchResult(status, nodes=result.nodes, seconds=result.seconds)
        return self._adopt(decision, net, andor, marking, result, started)

    def _configure(self, andor: AndOrSearch, decision: Decision) -> None:
        """The agent's switches on a proof search, before it runs for `decision`."""
        andor.accelerate = self.loop_acceleration
        andor.loop_budget = self._loop_budget(decision)
        if self.block_order is not None:
            andor.block_order = self.block_order
        if self.attack_order is not None:
            andor.attack_order = self.attack_order
        if self.reply_order is not None:
            andor.reply_order = self.reply_order
        if self.proof_gate is not None:
            andor.proof_gate = self.proof_gate

    def _plan_subgoals(self, decision: Decision, net: PetriNet, andor: AndOrSearch, marking: Mapping[str, float],
                       budget: float) -> tuple[AndOrSearch, AdversarialResult] | None:
        """The subgoal planner (`subgoal_planner`) on its share of `budget` (ms): the proof search
        that holds its line's tree, and that proof, verified; None when it is off or found none.
        Its counts go to the counters as `subgoal.<name>` (`SubgoalPlanner.counts`)."""
        if self.subgoal_planner == "none":
            return None
        cached = self._planners.get(id(net))
        with self.clock.phase("subgoal"):
            if cached is None or cached[0] is not net:
                if len(self._planners) > 16:
                    self._planners.clear()
                cached = self._planners[id(net)] = (net, SUBGOAL_PLANNERS[self.subgoal_planner](AndOrSearch(net, "me")))
            planner = cached[1]
            if planner is None:
                return None
            self._configure(planner.judge, decision)
            planner.judge.holdings, planner.judge.card_value = andor.holdings, andor.card_value
            planner.ban(self._banned)
            result = planner.plan(marking, max_nodes=self.subgoal_nodes,
                                  max_seconds=self.subgoal_share * budget / 1000)
        for name, n in planner.counts.items():
            self.counters[f"subgoal.{name}"] += n
        if result is None or result.root is None:
            return None
        if not planner.judge.loops_fit(result.root):
            self.counters["loop.overCap"] += 1  # not playable: the search looks for another line
            return None
        self._record(result)
        self.counters[f"pns.{result.status}"] += 1
        return planner.judge, result

    def _adopt(self, decision: Decision, net: PetriNet, andor: AndOrSearch, marking: Mapping[str, float],
               result: AdversarialResult, started: float) -> tuple[PetriNet, SearchResult]:
        """Take a proof as the line to follow, unless the opponent's hidden hand makes it a risk."""
        assert result.root is not None
        with self.clock.phase("hiddenRisk"):
            risk = self._hidden_risk(andor, result, marking)
        if risk is not None:
            self.counters["pns.hiddenRisk"] += 1
            return net, SearchResult("hidden", nodes=result.nodes, seconds=result.seconds)
        self._misplay = None
        with self.clock.phase("baseline"):
            baseline = (view(net, marking), self._observed(net, decision, marking))
        # a proof checked against every reply the net allows (and so over every block), or one
        # that covers only the replies the pruned search considered (`AndOrSearch.verify_proofs`)
        verified = result.verified is True and andor.sound(result.root)
        self._line = {"net": net, "andor": andor, "node": result.root, "result": result, "root": result.root,
                      "verified": verified, "baseline": baseline}
        found = self._as_search(andor, result.root, "proven", started)
        self._proof["verified"] = verified
        self.counters[f"pns.{'verified' if verified else 'unverified'}"] += 1
        self.plan_lengths.append(len(found.plan))
        return net, found

    def _count_gate(self, counts: Mapping[str, Any], before: Mapping[str, Any] | None = None) -> None:
        """The gate's and the bound's counts of one search (`AndOrSearch.gate_counts`) into the
        counters, less `before` (the same search's counts already added): `gate.checked` (combat
        nodes asked), `gate.rejected` (proofs sent back), `gate.rank.<n>` (the rank of the reply
        that beat each, 1 the strongest), `bound.abstained.<primitive>` (positions with no bound)."""
        before = before or {}
        for name, key in (("gate.checked", "gateChecked"), ("gate.rejected", "gateRejected")):
            if n := int(counts.get(key, 0)) - int(before.get(key, 0)):
                self.counters[name] += n
        for name, key in (("gate.rank", "gateRanks"), ("bound.abstained", "boundAbstained")):
            earlier = before.get(key) or {}
            for item, count in (counts.get(key) or {}).items():
                if n := int(count) - int(earlier.get(item, 0)):
                    self.counters[f"{name}.{item}"] += n

    def _loop_budget(self, decision: Decision) -> LoopBudget:
        """What the Engine lets the follower play of a proof's loops (`LoopBudget`): the priority
        actions of a window and the repeats of one action (the Engine's own caps), and the
        decisions `loop_seconds` allows at `LOOP_DECISION_MS` each, less when the Engine's decision
        clock has less time left (`clock.remainingMs`). With `loop_shortcut` on, also the cycles
        one Engine shortcut replays (`ENGINE_SHORTCUT_CYCLES`) from the first search, for the
        loops the Engine did not leave unoffered or the opponent refuse this game (`_unoffered`)."""
        self._note_shortcut(decision)
        seconds = self.loop_seconds
        clock = decision.raw.get("clock") or decision.game.raw.get("clock")
        remaining = clock.get("remainingMs") if isinstance(clock, Mapping) else None
        if isinstance(remaining, int | float) and not isinstance(remaining, bool):
            seconds = min(seconds, float(remaining) / 1000)
        shortcut = ENGINE_SHORTCUT_CYCLES if self.loop_shortcut else 0
        return LoopBudget(decisions=max(0, int(1000 * seconds / LOOP_DECISION_MS)), shortcut=shortcut,
                          unoffered=frozenset(self._unoffered))

    def _note_shortcut(self, decision: Decision) -> None:
        """Whether `decision` shows the Engine's loop-shortcut protocol (`_shortcut_offered`): a
        proposal option, one of its number or breakpoint decisions, or its event (the recent ones)."""
        if self._shortcut_offered:
            return
        choice = decision.choice or {}
        events = decision.game.raw.get("events")
        recent = events[-64:] if isinstance(events, list) else []
        if any(isinstance(o, Mapping) and o.get("kind") == PROPOSE_LOOP_SHORTCUT
               for o in decision.raw.get("options") or []) or \
                choice.get("decisionId") in {LOOP_SHORTCUT_ITERATIONS, LOOP_SHORTCUT_ACCEPTED_ITERATIONS,
                                             LOOP_SHORTCUT_BREAKPOINTS} or \
                any(isinstance(e, Mapping) and e.get("kind") == LOOP_SHORTCUT_EVENT for e in recent):
            self._shortcut_offered = True
            self.counters["loop.shortcutSeen"] += 1

    def _parallel_prover(self) -> Any:
        """The `ParallelProver` of `workers` processes, made on first use (kept across searches)."""
        if self._prover is None:
            with self.clock.phase("workerStart"):
                from .effect_graph.parallel import ParallelProver

                self._prover = ParallelProver(self.workers, self.parallel)
        return self._prover

    def _record_workers(self, prover: Any) -> None:
        """Each worker's part of the last parallel search in the counters: its setup before the
        search (`parallel.setupMs`: the net load and the wait for it), its expansions
        (`parallel.nodes`), and the workers that answered after the deadline (`parallel.late`)."""
        for reply in prover.last:
            if reply.get("status") == "lost":
                self.counters["parallel.late"] += 1
                continue
            self.counters["parallel.setupMs"] += int(reply.get("setupMs", 0))
            self.counters["parallel.nodes"] += int(reply.get("nodes", 0))

    def _split_verification(self, result: AdversarialResult) -> None:
        """The proof's verification (and refine rounds) runs inside `prove`: when the result says
        how long it took (`verify["seconds"]`), that time is the `verify` phase, not `pns`."""
        verify = getattr(result, "verify", None)
        seconds = verify.get("seconds") if isinstance(verify, Mapping) else None
        if isinstance(seconds, int | float):
            self.clock.move("pns", "verify", 1000 * float(seconds))

    @staticmethod
    def _adoptable(andor: AndOrSearch, result: AdversarialResult) -> bool:
        """Whether a proven root may be played: verified against every reply the net allows, or
        sound over the blocks (every opponent's node of the proof answered every block the net
        allows, `AndOrSearch.sound`)."""
        root = result.root
        return root is not None and (result.verified is True or andor.sound(root))

    def _verify_on(self, andor: AndOrSearch, marking: Mapping[str, float], result: AdversarialResult,
                   deadline: float) -> AdversarialResult:
        """A proven root that may not be played yet (`_adoptable`): while the budget lasts, the
        search goes on from its tree (`AndOrSearch.prove` resumed: the verification goes on, and
        the search where a reply breaks the proof; after a parallel search, a search here). Each
        round must make progress (an expansion, a reply added, a leaf opened); the last result is
        returned, proven, disproven or out of budget. A round whose verification only walked
        block declarations (a chunk settled, none beating the proof, `AndOrSearch.missing_replies`)
        made progress too: the next round walks on, unless the walk ran out of its time
        (`walkCapped`: the decision's walk budget, `AndOrSearch.walk_budget`, is spent)."""
        while result.status == "proven" and andor.verify_proofs and not self._adoptable(andor, result):
            left = deadline - time.perf_counter()
            if left <= VERIFY_ON_MIN_S or int(result.verify.get("walkCapped", 0)):
                break
            self.counters["verify.goneOn"] += 1
            with self.clock.phase("pns"):
                again = andor.prove(marking, max_nodes=self.max_nodes, max_seconds=left, resume=True)
            self._split_verification(again)
            self._record(again)
            self.pns_ms.append(1000 * again.seconds)
            for key in VERIFY_COUNTS:
                self.counters[f"verify.{key}"] += int(again.verify.get(key, 0))
            self._count_gate(again.verify)
            progress = again.nodes > 0 or any(int(again.verify.get(key, 0))
                                              for key in ("added", "opened", "moved", "walked"))
            result = again
            if not progress:
                break
        return result

    def _ban_refused(self, decision: Decision, net: PetriNet, andor: AndOrSearch,
                     marking: Mapping[str, float]) -> None:
        """Verify the net's moves against the Engine at the root: a cast, land or activation the
        net has enabled with no legal Engine action for it (a rule the Engine does not support, a
        restriction the net misses) is left out of every search for the rest of the turn."""
        with self.clock.phase("banRefused"):
            self._ban_refused_moves(decision, net, andor, marking)

    def _ban_refused_moves(self, decision: Decision, net: PetriNet, andor: AndOrSearch,
                           marking: Mapping[str, float]) -> None:
        turn = decision.game.turn
        if self._banned_turn != turn:
            self._banned_turn, self._banned = turn, set()
        if decision.kind == "priority" and not decision.game.raw.get("stack"):
            # each transition once, not once per payment: its moves' action step is the
            # transition itself (the payment's taps are mana), and matching reads only that
            self._lookups = {}
            try:
                for t in andor.all_my_moves.payable(marking, forced=False):
                    if t.kind not in {"cast", "land", "activate"}:
                        continue
                    if not self._matching(decision, net, Step(t.id)):
                        if t.id not in self._banned:
                            self.counters["verify.refused"] += 1
                        self._banned.add(t.id)
            finally:
                self._lookups = None
        andor.ban(self._banned)

    def _hidden_risk(self, andor: AndOrSearch, proof: AdversarialResult,
                     marking: Mapping[str, float]) -> dict[str, Any] | None:
        """With the opponent's hand hidden, the proof's move is valued by the expectimax too: None
        when it is within `margin` of the best expected move (follow the proof), else the values."""
        if andor.holdings is None or andor.holdings.hand <= 0 or not proof.line:
            self._proof_ev = None
            return None
        result = Expectimax(andor).run(marking, depth=self.depth, max_seconds=self.expectimax_ms / 1000)
        self._record(result)
        self.expectimax_ms_list.append(1000 * result.seconds)
        first = proof.line[0][0]
        ev = next((m["value"] for m in result.moves if tuple(m["_steps"]) == tuple(first)), None)
        best = result.moves[0]["value"] if result.moves else None
        self._proof_ev = {"ev": ev, "best": best, "feared": next(
            (m["feared"] for m in result.moves if tuple(m["_steps"]) == tuple(first)), None)}
        if VetoMarginArbiter(self.margin).follows_hidden_proof(ev, best):
            return None
        return self._proof_ev

    def _record(self, result: AdversarialResult) -> None:
        self.h_me_ms += result.h_me_ms
        self.h_opp_ms += result.h_opp_ms
        self.nodes.append(result.nodes)

    def _as_search(self, andor: AndOrSearch, node: Node, how: str, started: float) -> SearchResult:
        """The proven line from `node` (the opponent passing) as a plan for Playbook v3's mapping."""
        with self.clock.phase("proofLine"):
            return self._line_plan(andor, node, how, started)

    def _line_plan(self, andor: AndOrSearch, node: Node, how: str, started: float) -> SearchResult:
        line, responses = andor.proof_line(node)
        cursor = self._line.get("loop") if self._line is not None else None
        if cursor is None and self._line is not None and line and line[0][1] == "me" and \
                any(s.transition.startswith(LOOP) for s in line[0][0]):
            # the line goes on with a loop step: its cursor, at its first move
            cursor = self._line["loop"] = self._loop_cursor(andor, node)
        plan = self._cursor_plan(andor, cursor) if cursor is not None else _flat_plan(andor, line)
        result = SearchResult("found", plan, nodes=0, seconds=time.perf_counter() - started)
        sound = andor.sound(node)
        if not sound:
            self.counters["proof.unsoundBlocks"] += 1
        approximations = andor.approximations(node)
        for place in approximations:
            # a node of the proof went through a move that approximates the rules (`approx…`: -1/-1
            # counters dropped on a kind of several, an opponent's targets capped at two, a search of
            # hidden zones, ...), here or in a proof another parallel worker found (an imported
            # node's flags)
            self.counters[f"proof.{place}"] += 1
        self._proof = {"how": how, "responses": responses, "line": line, "unsoundBlocks": not sound,
                       "approximations": approximations}
        return result

    def _observed(self, net: PetriNet, decision: Decision, marking: Mapping[str, float]) -> dict[str, float]:
        return observed_view(net, decision.game.raw, decision.player_id, marking=marking)

    @staticmethod
    def _reach(line: dict[str, Any], node: Node) -> None:
        """The Engine is at `node`: the move sent from the node before it is made."""
        if line.get("node") is not node:
            line["sent"] = []
        line["node"] = node

    def _follow(self, andor: AndOrSearch, line: Mapping[str, Any], decision: Decision,
                marking: Mapping[str, float]) -> tuple[Node | None, list[Divergence]]:
        """The proof tree's OR node the Engine's position is at: the deepest one, from the node
        the line was at, whose whole view (`comparator.view`) agrees with the Engine's position.
        None, with the divergences of the closest node blamed on the line's transitions, when no
        node agrees: the net predicted something the Engine did not do. A node whose only
        divergences favour me (`comparator.favourable`) agrees. A node with a draw pending (the
        net draws when the line says, the Engine as the effect resolves) is compared once it has
        drawn the cards the Engine shows in my hand that it lacks (`_drawn_as_shown`).
        The view tells no two copies of a move apart, so two more things must agree: the node assumes
        no move of mine that was not sent, each counted (`_unsent`), and what of mine waits on the
        stack is the same (`_stack_difference`)."""
        net = andor.net
        observed = self._observed(net, decision, marking)
        # a line may resolve its own triggers later in the step than the Engine does (their
        # effects still show on the other quantities): the waiting triggers are not compared
        skip = hidden_keys(decision.game.raw, decision.player_id) | {"triggers:"}
        step = _step(marking)
        found: Node | None = None
        closest: tuple[int, list[Divergence], list[str]] | None = None
        current = line.get("node")
        blocks = _observed_blocks(decision, net)
        paths = _proof_paths(andor, line["root"])
        made = next((_unplayed(net, chain, ()) for node, _, chain in paths if node is current), None)
        for candidate, path, chain in paths:
            if not candidate.mine:
                continue
            divergences = compare(view(net, candidate.marking), observed, baseline=line["baseline"], skip=skip)
            # the view counts attackers and blockers, not who blocks whom: a node of another
            # block's branch shows the same counts, and its answers are not this block's
            other_blocks = [] if _same_blocks(_blocks(net, candidate.marking), _joined_blocks(net, candidate.marking),
                                              blocks) else [Divergence("blocks", 0.0, 1.0)]
            divergences = [*other_blocks, *divergences]
            here = candidate.marking
            if divergences:
                drawn = _drawn_as_shown(net, andor.player, candidate.marking, observed)
                if drawn is not None:
                    early = [*other_blocks,
                             *compare(view(net, drawn), observed, baseline=line["baseline"], skip=skip)]
                    if len(early) < len(divergences):
                        if not early:
                            self.counters["line.drawnEarly"] += 1
                        divergences, here = early, drawn
            if _step(candidate.marking) != step:
                divergences = [Divergence("step", 0.0, 1.0), *divergences]
            waits = _stack_difference(net, andor.player, candidate.marking, decision)
            if waits is not None:
                divergences = [waits, *divergences]
            order = _order_difference(andor.player, here, marking, bool(decision.game.raw.get("stack")))
            if order is not None:
                divergences = [order, *divergences]
            unsent = _unsent(net, chain, made, line.get("sent", ()))
            if unsent:
                divergences = [Divergence("moveNotSent", float(len(unsent)), 0.0), *divergences]
            if divergences and all(favourable(d) for d in divergences) and \
                    not _unexplained(net, _unseen_changes(net, _after(chain, current)), line.get("played", ())):
                # the Engine is ahead of the proof (a creature stronger than the net reads): the
                # proof still holds; the divergence is kept for the audit. Not when the moves the
                # node assumes since the line's node changed what the view cannot tell apart (a
                # keyword gained, as a derived kind the view folds into its base kind): the node
                # may assume a move the Engine has not made, so only an exact match counts; unless
                # a move the follower played writes those places (the Engine made that move)
                self.counters["line.favourable"] += 1
                self.divergences = [*self.divergences, *({"turn": decision.game.turn, "favourable": True,
                                                          **d.to_dict()} for d in divergences)][-MAX_DIVERGENCES:]
                divergences = []
            if not divergences and candidate is not current and _blind(net, _after(chain, current)):
                # a move since the line's node changed a card's place but not the view: the
                # Engine's position cannot show it was made, so the node may assume a step the
                # follower has not played yet (the node before it still matches)
                self.counters["line.blindStep"] += 1
                continue
            if not divergences:
                found = candidate
            elif closest is None or len(divergences) < closest[0]:
                closest = (len(divergences), divergences, path)
        if found is not None or closest is None:
            return found, []
        return None, blame(net, closest[2], closest[1])

    # -- the loop cursor: a loop step of the line, played one body move at a time

    def _loop_cursor(self, andor: AndOrSearch, node: Node) -> dict[str, Any] | None:
        """A cursor over the loop step `node`'s proven move holds: at its first move."""
        pick = andor.proven_move(node)
        if pick is None or len(pick[0]) != 1 or not pick[0][0].transition.startswith(LOOP):
            return None
        step = pick[0][0]
        body = andor._pumps.get(step.transition) or loop_body(step.transition)
        self.counters["loop.started"] += 1
        return {"from": node, "to": pick[1], "id": step.transition, "k": step.times, "body": body,
                "done": 0, "marking": dict(node.marking), "sent": None, "stalls": 0}

    def _cursor_plan(self, andor: AndOrSearch, cursor: dict[str, Any]) -> list[Step]:
        """The plan while a loop is played: the body's next move, then the one after it (the next
        body move, or after the last iteration the line's moves after the loop), so the steps
        that follow a move (its triggers' targets) are read as on a line. Never the loop step."""
        body, done = cursor["body"], int(cursor["done"])
        total = int(cursor["k"]) * len(body)
        plan = list(body[done % len(body)])
        if done + 1 < total:
            plan += body[(done + 1) % len(body)]
        else:
            plan += _flat_plan(andor, andor.proof_line(cursor["to"])[0])
        cursor["sent"] = done
        return plan

    def _follow_loop(self, andor: AndOrSearch, line: dict[str, Any], decision: Decision,
                     marking: Mapping[str, float]) -> tuple[Node | None, list[Divergence]]:
        """Where the Engine is in the loop the line plays (`line["loop"]`): the position after the
        body move just sent (the cursor moves on), else the one before it; at an iteration's end,
        the node after the loop or one below it (`_follow` from there) when the Engine already
        shows it (an early stop, never past the proof's K iterations). Returns the loop's node
        while the loop goes on, the node reached once it is over, or None with the divergences
        (blamed on the body's moves) when the Engine is at none of them: an answer of the
        opponent, or a move the net reads otherwise."""
        cursor = line["loop"]
        if cursor.get("shortcut") is not None and not self._settle_shortcut(andor, cursor, decision):
            # where the Engine's shortcut left the loop is not known: the search starts again there
            return None, [Divergence("loop", float(cursor["done"]), 0.0)]
        net = andor.net
        body, k = cursor["body"], int(cursor["k"])
        n, done = len(body), int(cursor["done"])
        total = k * n
        observed = self._observed(net, decision, marking)
        skip = hidden_keys(decision.game.raw, decision.player_id) | {"triggers:"}
        step = _step(marking)
        tried: list[tuple[int, dict[str, float]]] = []
        if cursor.get("sent") == done and done < total:
            replayed = andor._replay(cursor["marking"], tuple(body[done % n]), andor._horizon)
            if replayed is not None:
                tried.append((done + 1, replayed[0]))
        tried.append((done, cursor["marking"]))
        closest: list[Divergence] | None = None
        for at, expected in tried:
            if at > 0 and at % n == 0:
                after = {**line, "root": cursor["to"], "node": cursor["to"]}
                node, _ = self._follow(andor, after, decision, marking)
                if node is not None and node.proven:
                    line.pop("loop", None)
                    self.counters["loop.played" if at == total else "loop.earlyStop"] += 1
                    self.counters["loop.iterations"] += at // n
                    return node, []
                if at == total:
                    continue  # every iteration played, and the Engine is not after the loop
            divergences = compare(view(net, expected), observed, baseline=line["baseline"], skip=skip)
            if _step(expected) != step:
                divergences = [Divergence("step", 0.0, 1.0), *divergences]
            if divergences and all(favourable(d) for d in divergences):
                divergences = []
            if divergences:
                if closest is None or len(divergences) < len(closest):
                    closest = divergences
                continue
            if at == done and cursor.get("sent") == done:
                cursor["stalls"] = int(cursor.get("stalls", 0)) + 1
                if cursor["stalls"] > LOOP_STALLS:
                    self.counters["loop.stalled"] += 1
                    return None, [Divergence("loop", float(done + 1), float(done))]
            elif at != done:
                cursor["stalls"] = 0
            cursor["done"], cursor["marking"] = at, dict(expected)
            if at != done:
                self.counters["loop.moves"] += 1
                cursor["hand"] = int(cursor.get("hand", 0)) + 1
            return cursor["from"], []
        self.counters["loop.mismatch"] += 1
        path = [s.transition for move in body for s in move]
        return None, blame(net, path, closest or [Divergence("loop", 0.0, 1.0)])

    # -- the Engine's loop shortcut (CR 732.2a): the loop's remaining cycles in one proposal

    def _loop_shortcut(self, decision: Decision, mid_move: bool = False) -> DecisionResponse | None:
        """At a priority decision of mine with an empty stack while a loop is played, after the
        cursor followed the Engine there: one of the Engine's loop checkpoints (it records every
        such decision, `cursor["log"]` the moves done at each). When the Engine offers its shortcut
        and the cycle it detected is the body's (`_shortcut_cycle`), propose it: the iteration
        count asked next is the whole cycles the loop has left (`_planned_loop_count`), the moves
        past them played by the cursor after the replay (`_settle_shortcut`). With no offer where
        the Engine should have made one, a loop the hand cannot finish is dropped and searched
        again without the shortcut (`_unoffered`). `mid_move`: the decision taps mana for a move
        begun earlier (no proposal there: the Engine offers again at the next checkpoint)."""
        cursor = (self._line or {}).get("loop")
        if cursor is None or decision.game.raw.get("stack") or cursor.get("shortcut") is not None:
            return None
        log: list[int] = cursor.setdefault("log", [])
        log.append(int(cursor["done"]))
        body, total = cursor["body"], int(cursor["k"]) * len(cursor["body"])
        offer = decision.first(PROPOSE_LOOP_SHORTCUT)
        if offer is not None and self.loop_shortcut and not cursor.get("noShortcut") and not mid_move:
            decisions = offer.raw.get("decisions") or {}
            period = int(decisions.get("loopPeriod", 1) or 1)
            moves = self._shortcut_cycle(body, log, period)
            cycles = (total - int(cursor["done"])) // moves if moves else 0
            if cycles >= 1:
                maximum = int(decisions.get("maximumIterations", ENGINE_SHORTCUT_CYCLES) or ENGINE_SHORTCUT_CYCLES)
                cycles = min(cycles, maximum)
                events = decision.game.raw.get("events")
                cursor["shortcut"] = {"moves": moves, "cycles": cycles, "after": _last_sequence(events)}
                cursor["sent"] = None  # the cursor's next move is not sent: the replay plays it
                self._paying = None
                self.counters["loop.shortcutProposed"] += 1
                self._explanation = {
                    "kind": decision.kind, "choice": offer.label or offer.id,
                    "reason": (f"Shortcut the loop: {cycles} more cycles of {moves} moves (the proven line's loop "
                               f"has {total - int(cursor['done'])} moves left); the Engine replays them."),
                    "netPlan": {"model": MODEL, "proof": "followed"}}
                return decision.choose(offer)
        if offer is None and self.loop_shortcut and self._line is not None \
                and len(log) > 2 * ENGINE_LOOP_PERIOD and log[-1] - log[0] >= 2 * len(body) \
                and not self._hand_finishes(cursor):
            # the Engine had the cycles it needs to offer the shortcut and did not: this loop is
            # played by hand, which cannot finish it; the search starts again without its shortcut
            self.counters["loop.unoffered"] += 1
            self._unoffered.add(str(cursor["id"]))
            cursor["dropped"] = True
            self._line, self._paying = None, None
        return None

    @staticmethod
    def _shortcut_cycle(body: Sequence[Sequence[Step]], log: Sequence[int], period: int) -> int:
        """The body moves one cycle of the Engine's offer stands for, 0 when it is not the body's:
        the moves done between its checkpoints `period` apart, the same over its last two cycles
        (as the Engine compared them), and the body the same when shifted by that many moves (the
        replay goes on with the moves the proof plays next)."""
        if period < 1 or len(log) < 2 * period + 1:
            return 0
        moves = log[-1] - log[-1 - period]
        if moves < 1 or log[-1 - period] - log[-1 - 2 * period] != moves:
            return 0
        n = len(body)
        if any(tuple(body[i]) != tuple(body[(i + moves) % n]) for i in range(n)):
            return 0
        return moves

    def _hand_finishes(self, cursor: Mapping[str, Any]) -> bool:
        """Whether the cursor can play the loop's iterations left one by one: within the Engine's
        window and repeat allowance, less the iterations it already played by hand."""
        andor: AndOrSearch | None = (self._line or {}).get("andor")
        body = cursor["body"]
        if andor is None:
            return True
        manual = LoopBudget().manual(andor.loop_cost(body), andor.loop_repeated(body))
        n = len(body)
        left = -(-(int(cursor["k"]) * n - int(cursor["done"])) // n)
        return left <= manual - int(cursor.get("hand", 0)) // n

    def _settle_shortcut(self, andor: AndOrSearch, cursor: dict[str, Any], decision: Decision) -> bool:
        """After a shortcut the cursor proposed: the cycles the Engine replayed
        (`loopShortcutCompleted`, performed in whole cycles) move the cursor on, its marking played
        in the net. The opponent may have shortened the count (the cursor goes on, and proposes
        again when the Engine offers again), or refused it (0: no more proposals for this loop; when
        the hand cannot finish it, the line is dropped and the search runs without its shortcut).
        False when the event is not found or the net cannot play the replayed moves."""
        pending = cursor.pop("shortcut")
        cursor["log"], cursor["sent"], cursor["stalls"] = [], None, 0  # the Engine restarts its recording
        event = _shortcut_event(decision, pending.get("after"))
        if event is None:
            self.counters["loop.shortcutLost"] += 1
            return False
        detail: Mapping[str, Any] = event["detail"] if isinstance(event.get("detail"), Mapping) else {}
        performed = int(detail.get("performedIterations", 0) or 0)
        requested = int(detail.get("requestedIterations", 0) or 0)
        body, n = cursor["body"], len(cursor["body"])
        done, marking = int(cursor["done"]), dict(cursor["marking"])
        for i in range(done, done + performed * int(pending["moves"])):
            replayed = andor._replay(marking, tuple(body[i % n]), andor._horizon)
            if replayed is None:
                self.counters["loop.shortcutUnplayable"] += 1
                return False
            marking = replayed[0]
        cursor["done"], cursor["marking"] = done + performed * int(pending["moves"]), marking
        self.counters["loop.shortcutCycles"] += performed
        if requested < int(pending["cycles"]):
            self.counters["loop.shortcutShortened"] += 1
        if performed <= 0 and detail.get("stopReason") == "shortened":
            cursor["noShortcut"] = True
            self.counters["loop.shortcutRefused"] += 1
            if not self._hand_finishes(cursor):
                self._unoffered.add(str(cursor["id"]))
                return False
        return True

    def _planned_loop_count(self, decision: Decision) -> DecisionResponse | None:
        """While a loop is played: the Engine's `loopIterations` number (the extra repeats it grants
        an action chosen again from a position with at least the same resources) is the moves
        the loop has left, so the body's moves are never refused before the proof's K. The count
        of a shortcut the cursor proposed (`loopShortcutIterations`) is its whole cycles left. A
        shortcut the opponent proposes is answered as every agent does (`loop_shortcut_response`):
        the full count accepted, every breakpoint kept, so the Engine stops the replay and asks me
        whenever an action of mine appears, a card goes to my graveyard, I draw or my life changes."""
        cursor = (self._line or {}).get("loop")
        choice = decision.choice or {}
        if decision.kind != "resolutionChoice":
            return None
        decision_id = choice.get("decisionId")
        if decision_id == LOOP_SHORTCUT_ITERATIONS and cursor is not None and cursor.get("shortcut") is not None:
            cycles = int(cursor["shortcut"]["cycles"])
            low, high = int(choice.get("minimum", 1)), int(choice.get("maximum", cycles))
            value = max(low, min(high, cycles))
            cursor["shortcut"]["cycles"] = value
            self._explanation = {"kind": decision.kind, "choice": str(value),
                                 "reason": f"Shortcut {value} cycles: what the proven line's loop has left.",
                                 "netPlan": {"model": MODEL, "proof": "followed"}}
            return decision.choose_number(value)
        if decision_id in {LOOP_SHORTCUT_ACCEPTED_ITERATIONS, LOOP_SHORTCUT_BREAKPOINTS}:
            response = loop_shortcut_response(decision)
            if response is not None:
                self.counters["loop.shortcutAnswered"] += 1
                self._explanation = {"kind": decision.kind, "choice": str(response.number_value or response.action_id),
                                     "reason": "The opponent's loop shortcut: accept its count and keep every "
                                               "breakpoint (the Engine asks me again when one fires).",
                                     "netPlan": {"model": MODEL}}
                return response
        if cursor is None or choice.get("kind") != "numberSelection" or decision_id != "loopIterations":
            return None
        left = int(cursor["k"]) * len(cursor["body"]) - int(cursor["done"])
        low, high = int(choice.get("minimum", 0)), int(choice.get("maximum", left))
        value = max(low, min(high, left))
        self.counters["loop.repeatsGranted"] += 1
        self._explanation = {"kind": decision.kind, "choice": str(value),
                             "reason": f"Repeat {value} more times: the proven line's loop has {left} moves left.",
                             "netPlan": {"model": MODEL, "proof": "followed"}}
        return decision.choose_number(value)

    async def _priority(self, decision: Decision) -> DecisionResponse:
        stack = [o for o in decision.game.raw.get("stack") or [] if isinstance(o, Mapping)]
        if stack and self._line is not None and self._line.get("loop") is not None and \
                any(str(o.get("controller")) != decision.player_id for o in stack):
            # the opponent answered inside the loop (the proof had them pass): the line is dropped,
            # and once the stack resolves the search starts again from the Engine's position
            self.counters["loop.answered"] += 1
            self._line = None
        if stack and self._line is not None and (self._paying is not None or self._held_line(decision, stack)):
            # the line holds activations on the stack (`held_activations`) or keeps my spell on it
            # (`kept_spells`): it goes on (another move, its payment, or a pass that resolves the
            # top activation)
            return await super()._priority(decision)
        tap = self._tap_for_trigger(decision, stack)
        if tap is not None:
            return tap
        if stack and self._line is None and all(str(o.get("controller")) != decision.player_id for o in stack):
            answer = await self._answer_stack(decision)
            if answer is not None:
                return answer
        if stack:
            # the net has no stack: let what is on it resolve (a proven line goes on after), then
            # search the position it leaves. The opponent's objects too: Playbook v2 would act
            # here on a plan of its own (a sacrifice in answer, say) that no proof backs, unless
            # the expectimax values its answer above the pass (`_answer_stack`)
            action = decision.first("passPriority")
            if action is not None:
                waiting = self._line is not None
                mine = all(str(o.get("controller")) == decision.player_id for o in stack)
                self.counters["line.waitStack" if waiting else "stack.resolve" if mine else "stack.theirs"] += 1
                self._explanation = {"kind": decision.kind, "choice": action.label or action.id,
                                     "reason": "Pass priority: " + ("the proven line goes on once the stack resolves."
                                                                    if waiting else "the objects on the stack resolve "
                                                                    "first, then the net searches the position."),
                                     "netPlan": {"model": MODEL, "proof": "waiting" if waiting else None}}
                return decision.choose(action)
        cursor = (self._line or {}).get("loop")
        if not stack and cursor is not None and decision.kind == "priority":
            # a loop is played: follow it, then the Engine's shortcut may replay what it has left
            mid_move = self._paying is not None
            net, result = self._search(decision)
            proposal = self._loop_shortcut(decision, mid_move)
            if proposal is not None:
                return proposal
            if cursor.get("dropped"):
                return await super()._priority(decision)  # searched again, without its shortcut
            return await self._act(decision, net, result)
        return await super()._priority(decision)

    def _tap_for_trigger(self, decision: Decision, stack: Sequence[Mapping[str, Any]]) -> DecisionResponse | None:
        """The plan's next tap for a trigger of mine on top of the stack that pays as it resolves:
        the Engine takes that payment from my pool first, else from the lands it chooses, which may
        be those the plan keeps for a later spell. None: nothing to tap, or not that trigger yet."""
        if self._trigger_taps is None or self._line is None or not stack:
            return None
        net, sources, taps = self._trigger_taps
        top = stack[-1]
        name = ((top.get("card") or {}).get("definition") or {}).get("name")
        if top.get("abilityKind") != "triggeredAbility" or str(top.get("controller")) != decision.player_id or \
                not taps or not sources & _names(name):
            return None
        actions = self._matching(decision, net, taps[0])
        if not actions:
            self._trigger_taps = None
            self.counters["pay.engine"] += 1  # the Engine shows no such mana ability: it pays
            return None
        del taps[0]
        self.counters["pay.trigger"] += 1
        self._explanation = {"kind": decision.kind, "choice": actions[0].label or actions[0].id,
                             "reason": f"{actions[0].label or actions[0].id}: the plan pays for the waiting trigger "
                                       "with this mana.",
                             "netPlan": {"model": MODEL, "proof": "waiting"}}
        return decision.choose(actions[0])

    async def _answer_stack(self, decision: Decision) -> DecisionResponse | None:
        """Only the opponent's objects on the stack, no line held: Playbook v2's answer (an
        instant, an ability), played only when the expectimax values it, at the position the
        Engine shows (the stack left out), strictly above passing. Playbook v2 is asked only
        when some move beats the pass. None: pass."""
        if decision.first("passPriority") is None or len(decision.actions) < 2:
            return None
        try:
            net, andor = self._searcher(decision)
            marking = self._marking(net, decision)
            self._prepare(decision, net, andor, marking)
            result = Expectimax(andor).run(marking, depth=self.depth, max_seconds=self.expectimax_ms / 1000)
            self._record(result)
            self.expectimax_ms_list.append(1000 * result.seconds)
            passing = max((m["value"] for m in result.moves if self._passes(net, m["_steps"])), default=None)
            if passing is None or not any(m["value"] > passing for m in result.moves):
                return None
            response = await self.fallback.make_decision(decision)
            chosen = next((a for a in decision.actions if a.id == response.action_id), None)
            if chosen is None or chosen.kind == "passPriority":
                return None
            mine = [m for m in result.moves if self._same(net, m["_steps"], decision, chosen)]
            v2 = max(mine, key=lambda m: m["value"], default=None)
        except Exception as error:  # noqa: BLE001 - the planner never stops the game
            if len(self.errors) < 5:
                self.errors.append(f"{type(error).__name__}: {error} @ answerStack")
            return None
        if v2 is None or v2["value"] <= passing:
            self.counters["stack.answerRefused"] += 1
            return None
        self.counters["stack.answer"] += 1
        label = chosen.label or chosen.id
        self._explanation = {**(getattr(self.fallback, "last_decision_explanation", None) or {}),
                             "kind": decision.kind, "choice": label,
                             "reason": (f"{label}: an answer to the opponent's stack; expected P(win) "
                                        f"{_pct(v2['value'])}{_feared(v2['feared'])}, passing {_pct(passing)}."),
                             "netPlan": {"model": MODEL, "fallback": "stack", "expectimax": result.to_dict(),
                                         "v2Value": v2["value"], "passValue": passing}}
        return response

    def _passes(self, net: PetriNet, steps: Sequence[Step]) -> bool:
        step = self._action_step(net, steps)
        return step is not None and net.transitions[step.transition].kind == "pass"

    def _held_line(self, decision: Decision, stack: Sequence[Mapping[str, Any]]) -> bool:
        """With only my spells and abilities on the stack: is the Engine at a node of the line
        whose next move is made at once? The node is kept for `_search_plan`.
        - My spell kept there (`kept:{player}`, `kept_spells`), no trigger of mine: the next move
          is made now, above it (not a pass, nor the release that lets it resolve).
        - My activated abilities only: the next move holds another activation or resolves one
          (`held_activations`), or any move while the node holds my stack lock (`stack:me`): no
          pass fires in the net while an activation waits, so the line's next step (an instant
          between two holds) is one made at instant speed above it.
        - My triggered abilities too (a draw trigger): the reader does not see them, so only a
          node whose next step of mine is a move (not a pass, nor the draw or trigger the Engine
          is about to resolve) that the Engine offers now."""
        line = self._line
        if line is None or not all(str(o.get("controller")) == decision.player_id for o in stack):
            return False
        if line.get("loop") is not None:
            return False  # inside a loop: its moves resolve before the next one (`_follow_loop`)
        triggers = any(o.get("abilityKind") == "triggeredAbility" for o in stack)
        spells = any(o.get("abilityKind") is None for o in stack)
        if triggers and spells:
            return False
        andor: AndOrSearch = line["andor"]
        node, _ = self._follow(andor, line, decision, self._marking(line["net"], decision))
        if node is None or not node.proven:
            return False
        net = andor.net
        plan = _flat_plan(andor, andor.proof_line(node)[0])
        if not triggers and node.marking.get(f"kept:{andor.player}", 0) > 0:
            step = NetPlannerAgent._first_action(net, plan)
            if step is None:
                return False
            t = net.transitions[step.transition]
            if t.kind == "pass" or t.provenance.get("release"):
                return False
            self._held_node = node
            return True
        if spells:
            return False
        if triggers:
            step = next((s for s in plan if net.transitions[s.transition].kind != "mana"), None)
            if step is None or net.transitions[step.transition].kind in NOT_ACTIONS | PASSES or \
                    not self._matching(decision, net, step):
                return False
            self.counters["line.heldTrigger"] += 1
            self._held_node = node
            return True
        step = NetPlannerAgent._first_action(net, plan)
        if step is None:
            return False
        if not net.transitions[step.transition].provenance.get("pending") and \
                (node.marking.get(f"stack:{andor.player}", 0) <= 0 or net.transitions[step.transition].kind in PASSES):
            return False
        self._held_node = node
        return True

    # -- not proven: Playbook v2, with the expectimax's veto

    async def _fall_back(self, decision: Decision, reason: str | None,
                         search: SearchResult | None = None) -> DecisionResponse:
        response: DecisionResponse | None = None
        if reason is not None:
            self._looks, self._look = [], None  # the plan does not play this decision, nor what follows
        if reason == "unmapped" and self._line is not None:
            self._line["sent"] = []  # the line's move is not the one played
        if reason in {"dead", "budget", "notMyTurn", "hidden", "mismatch", "distrust"} and decision.kind == "priority":
            try:
                response = await self._vetoed(decision, reason, search)
            except Exception as error:  # noqa: BLE001 - the planner never stops the game
                if len(self.errors) < 5:
                    self.errors.append(f"{type(error).__name__}: {error} @ veto")
        if response is None:
            response = await self._plain_fallback(decision, reason, search)
        if reason in {"mismatch", "distrust"} and self._distrust is not None and isinstance(self._explanation, dict):
            plan = _mapping(self._explanation.get("netPlan"))
            self._explanation["netPlan"] = {
                **plan, "distrust": self._distrust,
                "distrustReason": (
                    (f"The follower could not play the proven line's move as planned ({self._distrust['follower']}), "
                     if self._distrust.get("follower") else
                     "A proven line did not match the Engine's position (the net misread something): ") +
                    "for the rest of this turn Playbook v2 decides, under the expectimax's veto, "
                    "and no proof search runs.")}
        return response

    async def _plain_fallback(self, decision: Decision, reason: str | None,
                              search: SearchResult | None) -> DecisionResponse:
        response = await super()._fall_back(decision, reason, search)
        if reason is not None and isinstance(self._explanation, dict):
            self._explanation["netPlan"] = {**_mapping(self._explanation.get("netPlan")), "model": MODEL}
        if self._picks_miss is not None:
            self._explanation = {**(self._explanation or {}), "netPlan": {
                **_mapping((self._explanation or {}).get("netPlan")), "model": MODEL,
                "unmapped": self._picks_miss}}
            self._picks_miss = None
        return response

    async def _vetoed(self, decision: Decision, reason: str, search: SearchResult | None) -> DecisionResponse:
        response = await self._ask_fallback(decision)
        base = getattr(self.fallback, "last_decision_explanation", None)
        chosen = next((a for a in decision.actions if a.id == response.action_id), None)
        net, andor = self._searcher(decision)
        marking = self._marking(net, decision)
        self._ban_refused(decision, net, andor, marking)
        self._prepare(decision, net, andor, marking)
        with self.clock.phase("expectimax"):
            result = Expectimax(andor).run(marking, depth=self.depth, max_seconds=self.expectimax_ms / 1000)
        self._record(result)
        self.expectimax_ms_list.append(1000 * result.seconds)
        self.counters["fallback"] += 1
        self.counters[f"fallback.{reason}"] += 1
        mine = [m for m in result.moves if chosen is not None and self._same(net, m["_steps"], decision, chosen)]
        v2 = max(mine, key=lambda m: m["value"], default=None)
        best = result.moves[0] if result.moves else None
        values = "; ".join(f"{m['move']}: {_pct(m['value'])}" for m in result.moves[:6])
        net_plan: dict[str, Any] = {"model": MODEL, "fallback": reason, "expectimax": result.to_dict(),
                                    "v2Value": v2["value"] if v2 else None}
        if best is not None and v2 is not None and self._overrides(best["value"], v2["value"]):
            action = self._action_for(decision, net, best["_steps"])
            if action is not None:
                self.counters["veto.override"] += 1
                narrowed = Decision(decision.request_id, decision.player_id,
                                    {**decision.raw, "options": [a.raw for a in action]}, decision.game)
                override = await self._ask_fallback(narrowed)
                label = next((a.label for a in action if a.id == override.action_id), None) or str(override.action_id)
                was = (chosen.label or chosen.id) if chosen is not None else "?"
                self._explanation = {**(getattr(self.fallback, "last_decision_explanation", None) or {}),
                                     "kind": decision.kind, "choice": label,
                                     "reason": (f"{label}: expected P(win) {_pct(best['value'])}"
                                                f"{_feared(best['feared'])}; Playbook v2's {was} would give "
                                                f"{_pct(v2['value'])}{_feared(v2['feared'])}. Moves: {values}."),
                                     "netPlan": {**net_plan, "override": True}}
                return override
        if v2 is None and chosen is not None and _spends(decision, chosen) and result.moves and \
                max(m["value"] for m in result.moves) - min(m["value"] for m in result.moves) <= 1e-9:
            # a move the net cannot map that spends mana (or life, a permanent) while no move
            # gains anything: nothing says it does something now; keep what it would spend
            spared = self._spared(decision, net, result.moves[0]["_steps"], chosen)
            if spared is not None:
                self.counters["veto.unmapped"] += 1
                self.counters["veto.wasteful"] += 1
                response = await self.fallback.make_decision(spared) if len(spared.actions) > 1 else \
                    spared.choose(spared.actions[0])
                label = next((a.label for a in spared.actions if a.id == response.action_id), None) or \
                    str(response.action_id)
                self._explanation = {"kind": decision.kind, "choice": label,
                                     "reason": (f"{label}: Playbook v2's {chosen.label or chosen.id} is a move the "
                                                f"net does not know that spends resources, and no move gains "
                                                f"anything (every move {_pct(result.moves[0]['value'])}). "
                                                f"Moves: {values}."),
                                     "netPlan": {**net_plan, "wasteful": True}}
                return response
        self.counters["veto.kept" if v2 is not None else "veto.unmapped"] += 1
        reason_text = (f"Playbook v2's choice stands: expected P(win) {_pct(v2['value'])}{_feared(v2['feared'])}; "
                       f"moves: {values}.") if v2 is not None else None
        self._explanation = {**(base or {}), "netPlan": {**net_plan, **({"reason": reason_text} if reason_text else {})}}
        return response

    def _spared(self, decision: Decision, net: PetriNet, top: Sequence[Step], chosen: Action) -> Decision | None:
        """Instead of an unmapped move that spends resources: the pass, else the expectimax's top
        move (its Engine options), as a decision of those options; None when neither is there."""
        action = decision.first("passPriority")
        options = [action] if action is not None else [a for a in self._action_for(decision, net, top) or []
                                                        if a.id != chosen.id]
        if not options:
            return None
        return Decision(decision.request_id, decision.player_id,
                        {**decision.raw, "options": [a.raw for a in options]}, decision.game)

    def _overrides(self, best: float, v2: float) -> bool:
        return VetoMarginArbiter(self.margin).overrides(best, v2)

    @staticmethod
    def _action_step(net: PetriNet, steps: Sequence[Step]) -> Step | None:
        for step in steps:
            if net.transitions[step.transition].kind not in NOT_ACTIONS:
                return step
        return None

    def _same(self, net: PetriNet, steps: Sequence[Step], decision: Decision, action: Action) -> bool:
        """Is this root move the Engine action Playbook v2 chose (same kind, same card)?"""
        step = self._action_step(net, steps)
        if step is None:
            return False
        t = net.transitions[step.transition]
        if action.kind == "passPriority":
            return t.kind in PASSES
        kind = {"castSpell": "cast", "playLand": "land", "activateAbility": "activate"}.get(action.kind)
        return kind == t.kind and t.side in (None, "me") and \
            _same_card(_acting_card(net, t), getattr(decision.card_for(action), "name", None)) and \
            _same_face(t, action)

    def _action_for(self, decision: Decision, net: PetriNet, steps: Sequence[Step]) -> list[Action] | None:
        step = self._action_step(net, steps)
        if step is None:
            return None
        if net.transitions[step.transition].kind in PASSES:
            action = decision.first("passPriority")
            return [action] if action is not None else None
        self._equip = _equip_aim(net, steps, step)
        self._riots = _riots_after(net, steps, step)
        self._convoke = _convoke_payment(net, steps, step)  # the expectimax move's own payment
        return self._matching(decision, net, step) or None

    def _match_actions(self, decision: Decision, net: PetriNet, step: Step) -> list[Action]:
        """Playbook v3's legal actions for the card, narrowed to the target the plan chose (the
        creature kind a removal, a keyword or an Aura goes to), when the Engine's options show it."""
        t = net.transitions[step.transition]
        if t.kind == "mana":
            return _mana_actions(decision, net, t, lambda a: self._option(decision, a)[1])
        actions = super()._match_actions(decision, net, step)
        self._aimed = None
        self._copy = None
        self._picks = None
        copies = t.provenance.get("copies")
        if isinstance(copies, str):
            copied = (net.kinds.get((t.side or "me", copies)) or {}).get("card") or copies
            self._copy = (frozenset(_names(str(_acting_card(net, t)))), str(copied))
        costs = {a.id: _sacrifice_keys(self._option(decision, a)[0]) for a in actions}
        if actions and isinstance(t.provenance.get("sacrifices"), str) and self._sacrifice:
            # the permanent the plan sacrifices: an option that pays with another one is not the plan
            actions = [a for a in actions if _sacrifices(decision, a, costs[a.id], self._sacrifice)]
            if not actions:
                self.counters["line.sacrificeMismatch"] += 1
                return []
            if self._sacrifice_state is not None:
                # of two copies of the card, the one in the state the plan sacrifices it in (ready,
                # summoning sick, tapped, attacking): another copy leaves a different position
                fitting = [a for a in actions if _sacrifices_in(decision, a, costs[a.id], self._sacrifice_state)]
                if not fitting:
                    self.counters["line.sacrificeState"] += 1
                actions = fitting or actions
        picked = t.provenance.get("picks")
        if isinstance(picked, str) and sum(_pick_names(picked).values()) == 1:
            # the card the move takes by name, when its trigger chooses it as it resolves (an enter
            # trigger returning a card from a graveyard): on the side whose zone the move takes it from
            zone_sides = {place.split(":", 2)[1] for place, _ in t.inputs
                          if place.count(":") >= 2 and place.split(":", 2)[2] == picked}
            self._aimed = (frozenset({_fold(str(_acting_card(net, t)))}), picked,
                           zone_sides == {next((q for q in net.players if q != (t.side or "me")), "opponent")})
        if isinstance(picked, str) and t.side in (None, "me"):
            # the cards the move takes by name (from a graveyard, a library; `A+2xB` for X of them):
            # the option naming them, or the targets the Engine asks for once the move is chosen
            picks = _pick_names(picked)
            self._picks = (frozenset({_fold(str(_acting_card(net, t)))}), picks, picked)
            named = [a for a in actions if _holds(decision, _card_ids(decision, a.raw.get("decisions")), picks)]
            if named:
                self._picks = None  # the options already name them: no target choice follows
            actions = named or actions
        elif actions and isinstance(picked, str):
            # the card the move takes by name (from a graveyard, a library): the option naming it
            named = [a for a in actions if any(_same_card(picked, _card_name(decision, i))
                                               for i in _target_ids(a.raw.get("decisions")))]
            actions = named or actions
        returned = t.provenance.get("returns")
        self._returns = (_fold(str(_acting_card(net, t))), str(returned), t.id.endswith("@tapped")) \
            if t.kind == "land" and isinstance(returned, str) else None
        if actions and any(p.startswith("equipReq:") for p, _ in t.outputs) and self._equip is not None and \
                self._equip[0] == step.transition:
            # an equip: the creature the plan's next `attach` step moves the Equipment to (or the
            # one it is on, when it stays), which the Engine's option targets
            actions = self._equip_options(decision, net, t, actions, self._equip[1])
            if not actions:
                self.counters["line.equipMismatch"] += 1
                return []
        if actions and t.kind == "activate" and t.provenance.get("grant") and isinstance(t.provenance.get("kind"), str):
            # an ability of the source on itself: the copy that is the move's kind now (one an
            # earlier activation gave the keyword to is another kind)
            info = net.kinds.get((t.side or "me", str(t.provenance["kind"])))
            if info is not None:
                wanted = {_keyword(k) for k in info.get("keywords") or ()}
                stats = decision.game.raw.get("calculatedStats") or {}
                same = [a for a in actions if {_keyword(k) for k in
                                               (stats.get(a.card_instance_id) or {}).get("keywords") or ()} == wanted]
                actions = same or actions
        if len({len(_modes(a)) for a in actions}) > 1:
            # a modal spell: the modes the move chooses (`modes`, several at once with their
            # escalate cost), else one mode at its base cost
            chosen = t.provenance.get("modes")
            count = len(chosen) if isinstance(chosen, list) else 1
            named = [a for a in actions if isinstance(chosen, list) and sorted(map(str, _modes(a))) == chosen]
            counted = [a for a in actions if len(_modes(a)) == count]
            fewest = min(len(_modes(a)) for a in actions)
            actions = named or counted or [a for a in actions if len(_modes(a)) == fewest]
        players = t.provenance.get("modePlayers")
        if actions and isinstance(players, Mapping):
            # the player each mode's effect is aimed at (`modePlayers`): the option's
            # `<mode>:...TargetPlayer` choice names that player
            aimed_modes = [a for a in actions if _mode_players_fit(decision, a, players)]
            actions = aimed_modes or actions
        if actions and t.kind == "cast" and any("delveCardsCount" in (a.raw.get("decisions") or {}) for a in actions):
            # the cards the plan exiles with delve (`+delve<k>`); none for the cast it pays in full
            delve = int(_number(t.provenance.get("delve")))
            delved = [a for a in actions if int(_number((a.raw.get("decisions") or {}).get("delveCardsCount"))) == delve]
            actions = delved or actions
        planned = self._convoke if self._convoke is not None and self._convoke[0] is step else None
        if actions and t.provenance.get("convoke") and planned is not None:
            # the plan's own payment of its convoke cast (`_convoke_payment`): the Engine's cast
            # with as many creatures (`convokeCount`, each paying one mana), those creatures its
            # `convokeSources` (summoning-sick ones where the plan taps sick ones), and the
            # mana the plan taps for the rest its `manaPayment`
            _, creatures, mana = planned
            counted = [a for a in actions if int(_number((a.raw.get("decisions") or {}).get("convokeCount"))) == len(creatures)]
            if not counted:
                self.counters["line.convokeMismatch"] += 1
            covering = [a for a in counted if _convokes(decision, a, creatures)]
            if counted and not covering:
                self.counters["line.convokeSources"] += 1  # the Engine taps other creatures than the plan
            same = [a for a in covering if _convokes(decision, a, creatures, sick=True)] or covering
            paying = [a for a in same if _pays_with(decision, a, mana)]
            actions = paying or same or counted or actions
        x = t.provenance.get("x")
        if actions and isinstance(x, int | float):
            # the X the plan pays
            paid = [a for a in actions if (a.raw.get("decisions") or {}).get("xValue") == x]
            actions = paid or actions
        others = _named(net, t)
        if actions and others:
            # the other cards the move names: the creatures that fight, the card discarded, the
            # permanents untapped, tapped for a cost or attached to
            covering = [a for a in actions if _covers(decision, others, _target_ids(a.raw.get("decisions")))]
            # copies of a card: the one with the counters of the counted kind the move names
            counted = [a for a in covering if _covers(decision, others, _target_ids(a.raw.get("decisions")), True)]
            actions = counted or covering or actions
        aimed = t.provenance.get("targetPlayer")
        if actions and aimed in {"me", "opponent"}:
            # the player the plan's effect is aimed at: its controller, or an opponent
            mine = aimed == "me"
            at_player = [a for a in actions
                         if any((player == decision.player_id) == mine for player in _target_players(a.raw.get("decisions")))]
            actions = at_player or actions
        if len(actions) > 1:
            # of copies of one name, the one in the state the move needs: a tapped permanent to
            # untap, an untapped one to attach to
            ready = [a for a in actions if _in_state(decision, net, t, _target_ids(a.raw.get("decisions")))]
            actions = ready or actions
        enchants = t.provenance.get("enchants") if t.kind == "cast" else None
        if actions and isinstance(enchants, str) and isinstance(t.provenance.get("target"), str):
            # an Aura whose enter trigger aims elsewhere ("enchant my A; when it enters, tap their
            # B"): the cast goes on the creature it enchants, the trigger's target is chosen later
            self._aim(net, t, str(t.provenance["target"]))
        kind = enchants if isinstance(enchants, str) else \
            t.provenance.get("target") or t.provenance.get("enchants") or t.provenance.get("kind") or \
            t.provenance.get("granted") or t.provenance.get("counters") or \
            t.provenance.get("shield")  # a creature granted an ability, given counters, a regeneration shield
        if not actions or not isinstance(kind, str):
            return actions
        aiming = kind != enchants and bool(t.provenance.get("target"))
        sides: tuple[str, ...] = ("opponent", "me") if aiming or \
            t.provenance.get("grant") == "cantBlock" else ("me", "opponent")
        # counters go on the kind of the side the variant names (`...#<side>:<kind>`)
        holder = _counters_side(t) if kind == t.provenance.get("counters") else None
        if kind == t.provenance.get("shield"):
            holder = _shield_side(t)  # `...#shield:<side>:<kind>`
        if aiming:
            holder = _target_side(net, t, kind)  # the side whose permanent the move reads or takes
        if kind == enchants:
            holder = _enchants_side(t)  # `enchants:<me>:<Aura>:<side>:<kind>`, the link it makes
        if holder is not None:
            sides = (holder,)
        found = next((side for side in sides if (side, kind) in net.kinds), None)
        info = net.kinds[(found, kind)] if found is not None else None
        card = info.get("card") if info else None
        if not card and (t.provenance.get("target") or kind == t.provenance.get("enchants")):
            # a target that is no creature (an Aura, an artifact, a land an Aura enchants): its
            # card, on the side whose battlefield holds it
            found = next((side for side in sides if f"bf:{side}:{kind}" in net.places), None)
            card = kind if found is not None else None
        if not card:
            return actions
        if aiming:
            self._aimed = (self._sources(net, t), str(card), found == "opponent")
        mine_only = bool(t.provenance.get("granted")) or holder == "me"  # a creature of mine, not the opponent's
        theirs_only = holder == "opponent"

        def aimed_at(i: str) -> bool:
            target = decision.game.card(i)
            controller = getattr(target, "controller", None)
            return _same_card(str(card), getattr(target, "name", None)) and \
                (not mine_only or controller == decision.player_id) and \
                (not theirs_only or controller not in {None, decision.player_id})

        narrowed = [a for a in actions if any(aimed_at(i) for i in _target_ids(_without(a, costs.get(a.id, set()))))]
        if len(narrowed) > 1:
            # copies of the card: the one dressed as the kind is (an Aura or Equipment on it, a keyword
            # it gained: a derived kind `card+keyword`), or bare (the card's own kind)
            own = {_keyword(k) for k in (net.kinds.get((found or "me", str(card))) or {}).get("keywords") or ()}
            derived = "+" in kind
            fit = [a for a in narrowed if any(aimed_at(i) and _dressed(decision, i, own) == derived
                                              for i in _target_ids(_without(a, costs.get(a.id, set()))))]
            narrowed = fit or narrowed
            counters = _counted(info or {})
            if counters is not None:
                # a counted kind (`X [n]`): the copy with its n +1/+1 counters
                fit = [a for a in narrowed if any(aimed_at(i) and _plus_counters(decision.game.card(i)) == counters
                                                  for i in _target_ids(_without(a, costs.get(a.id, set()))))]
                narrowed = fit or narrowed
        both = t.provenance.get("targets")
        if narrowed and isinstance(both, list) and len(both) > 1:
            # "up to N targets", two taken: the action that names a creature of each kind (two of
            # one kind when the pair is), not one of them alone
            pair_names = Counter(str((net.kinds.get(("opponent", k)) or {}).get("card") or k) for k in both)

            def names_all(a: Any) -> bool:
                named = [getattr(decision.game.card(i), "name", None)
                         for i in _target_ids(_without(a, costs.get(a.id, set())))]
                return all(sum(_same_card(wanted, name) for name in named) >= count
                           for wanted, count in pair_names.items())

            narrowed = [a for a in narrowed if names_all(a)] or narrowed
        if kind == enchants and holder is not None and not narrowed:
            # no option enchants the plan's creature on the plan's side: a cast now would put
            # the Aura elsewhere (the follower's miss, not the net's)
            self.counters["follower.enchantMismatch"] += 1
            self._misplay = f"no option enchants {card} on the {holder}'s side"
        slot = t.provenance.get("targetId")
        if narrowed and isinstance(slot, str):
            narrowed = self._exact_targets(decision, t, narrowed, slot, aimed_at, costs, others, both, net)
            if not narrowed:
                return []
        if len(narrowed) > 1 and kind == t.provenance.get("enchants"):
            # copies of the card, some tapped: the Aura goes on one in the state the plan's variant
            # names (`enchantsTapped`), else on an untapped one, whose abilities (a mana ability
            # the Aura grants it) and attack are still there to use this turn
            tapped = bool(t.provenance.get("enchantsTapped"))
            in_state = [a for a in narrowed if any(aimed_at(i) and _tapped(decision, i) == tapped
                                                   for i in _target_ids(_without(a, costs.get(a.id, set()))))]
            narrowed = in_state or narrowed
        if not narrowed and (kind == enchants or aiming) and \
                any(_aims_shown(decision, a, costs.get(a.id, set()), others) for a in actions):
            # the plan enchants or targets a card no option aims at, while the options do name
            # their aims: casting it anyway puts it elsewhere. The move is unmapped (a move the
            # Engine refuses), not played on another card
            if aiming:
                self.counters["follower.targetMismatch"] += 1
            return []
        return narrowed or actions

    def _exact_targets(self, decision: Decision, t: Transition, narrowed: list[Action], slot: str,
                       aimed_at: Any, costs: Mapping[str, set[str]], others: Sequence[tuple[str, str, int | None]],
                       both: Any, net: PetriNet) -> list[Action]:
        """The options with the aimed card in the move's own target slot (`targetId`), the
        fewest other targets the plan does not name first. A spell whose casting copies it for
        each other creature (`copiesForEach`: its trigger reads a spell that targets only that
        creature) takes no other target at all: no option fits otherwise."""
        named = {_fold(n) for n, *_ in others}
        if isinstance(both, list) and len(both) > 1:
            named |= {_fold(str((net.kinds.get(("opponent", k)) or {}).get("card") or k)) for k in both}

        def extras(a: Action) -> int:
            own = _slot_ids(a, slot)
            return sum(1 for i in _target_ids(_without(a, costs.get(a.id, set())))
                       if i not in own and not named & _names(_card_name(decision, i)))

        placed = [a for a in narrowed if any(aimed_at(i) for i in _slot_ids(a, slot))] \
            if any(_slot_ids(a, slot) for a in narrowed) else list(narrowed)
        if t.provenance.get("copiesForEach"):
            exact = [a for a in placed if extras(a) == 0]
            if not exact:
                self.counters["line.copiesForEachTargets"] += 1
            return exact
        if not placed:
            return narrowed
        fewest = min(extras(a) for a in placed)
        return [a for a in placed if extras(a) == fewest]

    def _equip_options(self, decision: Decision, net: PetriNet, t: Transition, actions: list[Action],
                       attach: str) -> list[Action]:
        """The equip options whose `equipTarget` is the creature the plan attaches to: one of the
        attach kind's card (not the one it is on already), or the one it is on when it stays."""
        def holders(action: Action) -> set[str]:
            source = decision.game.card(action.card_instance_id) if action.card_instance_id else None
            raw = getattr(source, "raw", None) or {}
            return {str(i) for i in (raw.get("attachedTo"), raw.get("attachedToId")) if i}

        def target(action: Action) -> set[str]:
            return _target_ids((action.raw.get("targets") or {}).get("equipTarget")) | \
                _target_ids((action.raw.get("decisions") or {}).get("equipTarget"))

        if attach == "stays":
            return [a for a in actions if target(a) and target(a) <= holders(a)]
        info = net.kinds.get((t.side or "me", attach)) or {}
        card = _fold(str(info.get("card") or attach))
        return [a for a in actions if target(a) and not target(a) & holders(a)
                and all(card in _names(_card_name(decision, i)) for i in target(a))]

    def _planned_return(self, decision: Decision) -> DecisionResponse | None:
        """The land the plan's land play returns to hand (`returns`: a bounce land's enter
        trigger): the card selection's candidate of that land, tapped when the plan's is."""
        choice = decision.choice or {}
        if self._returns is None or decision.kind != "resolutionChoice" or choice.get("kind") != "cardSelection":
            return None
        source, land, tapped = self._returns
        source_card = decision.raw.get("sourceCard") or {}
        if source not in _names(((source_card.get("definition") or {}).get("name")) or source_card.get("name")):
            return None
        source_id = source_card.get("instanceId")
        named = [str(i) for i in choice.get("candidateCardInstanceIds") or []
                 if _same_card(land, _card_name(decision, str(i)))]
        if _fold(land) != source:
            named = [i for i in named if i != source_id] or named  # another copy than the one entering
        else:
            named = [i for i in named if i == source_id] or named  # itself, as it enters
        if not named:
            return None
        state = [i for i in named if bool(getattr(decision.game.card(i), "tapped", False)) == tapped]
        chosen = (state or named)[0]
        self._returns = None
        self.counters["planned.return"] += 1
        self._explanation = {"kind": decision.kind, "choice": chosen,
                             "reason": f"Return {land}{' (tapped)' if tapped else ''}: the plan's land play returns it.",
                             "netPlan": {"model": MODEL}}
        return decision.choose_cards(chosen)

    @staticmethod
    def _sources(net: PetriNet, t: Transition) -> frozenset[str]:
        """The cards whose trigger may choose the move's target: the move's own, or that of the
        card it puts onto the battlefield (`entered`, `picks`)."""
        sources = {str(_acting_card(net, t)), *(str(t.provenance[k]) for k in ("entered", "picks")
                                                 if isinstance(t.provenance.get(k), str))}
        return frozenset(face for n in sources for face in _names(n))  # each face of a card with faces

    def _aim(self, net: PetriNet, t: Transition, kind: str) -> None:
        """The target the move's trigger chooses as it resolves (`_aimed`), when the cast itself
        is narrowed by something else (the creature an Aura enchants)."""
        holder = _target_side(net, t, kind)
        sides = (holder,) if holder is not None else ("opponent", "me")
        found = next((side for side in sides if (side, kind) in net.kinds), None)
        card = (net.kinds.get((found, kind)) or {}).get("card") if found is not None else None
        if card:
            self._aimed = (self._sources(net, t), str(card), found == "opponent")

    def _planned_sacrifice(self, decision: Decision) -> DecisionResponse | None:
        planned = self._planned_loop_count(decision) or self._planned_look(decision)
        if planned is None and _keeps_cards(decision):
            return None  # Playbook v2's, and no pick of the plan
        planned = planned or \
            super()._planned_sacrifice(decision) or self._planned_copy(decision) or \
            self._planned_colour(decision) or self._planned_trigger_target(decision) or \
            self._planned_trigger_player(decision) or self._planned_dredge(decision) or \
            self._planned_riot(decision) or \
            self._planned_return(decision) or self._planned_payment(decision) or \
            self._planned_discards(decision) or \
            self._planned_proliferate(decision) or self._planned_delve(decision) or \
            self._planned_trigger_order(decision) or self._planned_copy_target(decision)
        if planned is None and decision.kind == "resolutionChoice" and self._aimed is not None:
            planned = self._planned_aimed(decision)
            if planned is not None:
                self._picks = None  # the trigger's target answered the step's pick
        return planned or self._planned_picks(decision)

    def _planned_aimed(self, decision: Decision) -> DecisionResponse | None:
        """The target the planned card's trigger chooses as it resolves (`_aimed`)."""
        assert self._aimed is not None
        # a target the planned card's trigger chooses as it resolves (an enter trigger's exile):
        # the one the plan's step aimed at, on the side it aimed at
        sources, card, theirs = self._aimed
        on_side: list[Action] = []
        for action in decision.actions:
            if not sources & _names(getattr(decision.card_for(action), "name", None)):
                continue
            targets = [decision.game.card(i) for i in _chosen_ids(decision, action)]
            if not targets or not all(target is not None and (_holder(target) != decision.player_id) == theirs
                                      for target in targets):
                continue
            on_side.append(action)
            if all(target is not None and _same_card(card, target.name) for target in targets):
                return self._aimed_choice(decision, action, "planned.target",
                                          f"{action.label or action.id}: the plan's step aimed at {card}.")
        if on_side:
            # the planned target left before the trigger resolved (sacrificed in response): the
            # line no longer holds (the next decision re-proves), but the target stays on the side
            # the plan aimed at, never a permanent of the other side
            return self._aimed_choice(decision, on_side[0], "planned.targetGone",
                                      f"{on_side[0].label or on_side[0].id}: {card}, the plan's target, is gone; "
                                      f"a target on the same side instead.")
        return None

    def _planned_trigger_target(self, decision: Decision) -> DecisionResponse | None:
        """The target the plan's trigger picks (`_trigger_aims`): the option of that trigger's
        target choice naming the card on the side the plan aimed at (the one with the kind's
        counters first, when the kind is counted)."""
        if not self._trigger_aims or decision.kind != "resolutionChoice":
            return None
        source_card = decision.raw.get("sourceCard")
        source = _names(((source_card.get("definition") or {}).get("name") or source_card.get("name"))
                        if isinstance(source_card, Mapping) else None)
        for k, (sources, card, theirs, counted) in enumerate(self._trigger_aims):
            named: list[Action] = []
            for action in decision.actions:
                if not sources & (_names(getattr(decision.card_for(action), "name", None)) | source):
                    continue
                # a target, or the card of a card selection (the permanent a returned Aura enchants)
                targets = [decision.game.card(i) for i in _chosen_ids(decision, action)]
                if targets and all(target is not None and (_holder(target) != decision.player_id) == theirs
                                   and _same_card(card, target.name) for target in targets):
                    named.append(action)
            if not named:
                continue
            exact = [a for a in named if counted is None or all(
                _plus_counters(decision.game.card(i)) == counted for i in _chosen_ids(decision, a))]
            del self._trigger_aims[k]
            self._aimed = None
            chosen = (exact or named)[0]
            return self._aimed_choice(decision, chosen, "planned.triggerTarget",
                                      f"{chosen.label or chosen.id}: the plan's trigger targets {card}.")
        return None

    def _planned_trigger_player(self, decision: Decision) -> DecisionResponse | None:
        """The player the plan's trigger targets (`_trigger_players`): the option of that
        trigger's target choice naming the opponent, or me for the `^self` variant."""
        if not self._trigger_players or decision.kind != "resolutionChoice":
            return None
        source = _source_name(decision)
        for k, (sources, theirs) in enumerate(self._trigger_players):
            for action in decision.actions:
                if not sources & _names(getattr(decision.card_for(action), "name", None) or source):
                    continue
                players = _target_players(action.raw.get("decisions"))
                if not players or not all((player != decision.player_id) == theirs for player in players):
                    continue
                del self._trigger_players[k]
                return self._aimed_choice(decision, action, "planned.triggerPlayer",
                                          f"{action.label or action.id}: the plan's trigger targets "
                                          f"{'the opponent' if theirs else 'me'}.")
        return None

    def _planned_payment(self, decision: Decision) -> DecisionResponse | None:
        """The optional payment the plan's trigger makes or declines as it resolves
        (`_trigger_payments`): the Engine's `optionalPayment` choice, after the number it asks
        first when the amount is one (`numberSelection`)."""
        if not self._payments or decision.kind != "resolutionChoice":
            return None
        source = _source_name(decision)
        k = next((i for i, (sources, *_) in enumerate(self._payments) if sources & _names(source)), None)
        if k is None:
            return None
        _, declined, discards, number = self._payments[k]
        choice = decision.choice or {}
        if choice.get("kind") == "numberSelection":
            if number is None and not declined:
                return None
            value = max(int(_number(choice.get("minimum"))), number or 0)
            if value > int(_number(choice.get("maximum", value))):
                return None
            self.counters["planned.number"] += 1
            self._explanation = {"kind": decision.kind, "choice": str(value),
                                 "reason": f"The plan's trigger pays {value}.", "netPlan": {"model": MODEL}}
            return decision.choose_number(value)
        if not decision.request_id.startswith("optionalPayment:"):
            return None
        options = [a for a in decision.actions if _declines(a) == declined]
        if discards is not None:
            options = [a for a in options if any(_same_card(discards, _card_name(decision, i))
                                                 for i in _paid_cards(a))]
        if not options:
            return None
        del self._payments[k]
        return self._aimed_choice(decision, options[0], "planned.payment",
                                  f"{options[0].label or options[0].id}: the plan's trigger "
                                  f"{'does not pay' if declined else 'pays'}.")

    def _planned_dredge(self, decision: Decision) -> DecisionResponse | None:
        """The card the plan dredges instead of a draw (`_dredge_after`): the option of the draw's
        replacement choice whose `dredgeSource` is that card; its plain draw when the plan draws."""
        if decision.kind != "replacementChoice":
            return None
        if self._draws:
            plain = next((a for a in decision.actions if "dredgeSource" in (a.raw.get("decisions") or {})
                          and a.raw["decisions"]["dredgeSource"] is None), None)
            if plain is not None:
                self._draws = False
                return self._aimed_choice(decision, plain, "planned.draw", f"{plain.label or plain.id}: the plan draws.")
        if self._dredge is None:
            return None
        for action in decision.actions:
            source = (action.raw.get("decisions") or {}).get("dredgeSource")
            if isinstance(source, str) and _same_card(self._dredge, _card_name(decision, source)):
                card, self._dredge = self._dredge, None
                return self._aimed_choice(decision, action, "planned.dredge",
                                          f"{action.label or action.id}: the plan dredges {card}.")
        return None

    def _planned_riot(self, decision: Decision) -> DecisionResponse | None:
        """What the plan takes for the riot of the creature that enters (`_riots`): the option of
        the entry's replacement choice (one per riot ability) that gives the counter or haste."""
        if not self._riots or decision.kind != "replacementChoice":
            return None
        given = [(a, riot) for a in decision.actions if (riot := _riot_option(a)) is not None]
        source = _source_name(decision)
        for k, (card, plus, haste) in enumerate(self._riots):
            wanted = "+1/+1 counter" if plus else "haste"
            for action, riot in given:
                if riot != wanted or not _same_card(card, getattr(decision.card_for(action), "name", None) or source):
                    continue
                left = (card, plus - 1, haste) if plus else (card, 0, False)
                self._riots[k:k + 1] = [left] if left[1] or left[2] else []
                return self._aimed_choice(decision, action, "planned.riot",
                                          f"{action.label or action.id}: the plan's {card} enters with it.")
        return None

    async def _combat_plan(self, decision: Decision) -> dict[str, Any]:
        """With the looks the plan makes after its declarations (an attack trigger that scries)."""
        plan = await super()._combat_plan(decision)
        if not plan.get("fallback"):
            self._looks, self._look = _planned_looks(plan["net"], plan["result"].plan), None
        return plan

    def _look_order(self, decision: Decision) -> list[str] | None:
        """The order the plan puts back the cards of the look this choice is of (`_looks`), deepest
        first, the top one left out; None when the plan has no such look. The choices of one look (the
        cards for the bottom, the order, a shuffle) share its object on the stack."""
        parts = decision.request_id.split(":")
        resolving = ":".join(parts[:3] if parts[0] == "resolution" else parts)
        if self._look is None or self._look[0] != resolving:
            source = _names(_source_name(decision))
            k = next((i for i, (sources, _) in enumerate(self._looks) if sources & source), None)
            if k is None:
                return None
            self._look = (resolving, self._looks.pop(k)[1])
        return self._look[1]

    def _planned_look(self, decision: Decision) -> DecisionResponse | None:
        """What the plan does with the cards it looked at and ordered: none goes to the bottom or the
        graveyard (the net keeps them all on top: a scry, a surveil), and the library is not shuffled
        after. Their order is `_ordered_as_planned`'s."""
        choice = decision.choice or {}
        if decision.kind != "resolutionChoice":
            return None
        if choice.get("kind") == "optionSelection":
            keep = next((a for a in decision.actions if _option_label(a) == KEEP_ORDER), None)
            if keep is None or self._look_order(decision) is None:
                return None
            self.counters["planned.keepOrder"] += 1
            self._explanation = {"kind": decision.kind, "choice": keep.label or keep.id,
                                 "reason": "No shuffle: the plan keeps the cards it put on top.",
                                 "netPlan": {"model": MODEL}}
            return decision.choose(keep)
        looked = _library_cards(decision, "candidateCardInstanceIds")
        if choice.get("kind") != "cardSelection" or int(_number(choice.get("minimum"))) > 0 or not looked or \
                not _in_order(decision, looked, self._look_order(decision)):
            return None
        self.counters["planned.keepOnTop"] += 1
        self._explanation = {"kind": decision.kind, "choice": "none",
                             "reason": "The plan keeps the cards it looks at on top.", "netPlan": {"model": MODEL}}
        return decision.choose_cards()

    def _ordered_as_planned(self, decision: Decision, response: DecisionResponse) -> DecisionResponse:
        """The order of the cards I looked at (`cardOrder`, topmost first): the plan's, else `response`."""
        if decision.kind != "resolutionChoice" or (decision.choice or {}).get("kind") != "cardOrder":
            return response
        looked = _library_cards(decision, "cardInstanceIds")
        order = _in_order(decision, looked, self._look_order(decision)) if looked else []
        if not order:
            return response
        self.counters["planned.libraryOrder"] += 1
        shown = ", ".join(str(_card_name(decision, i)) for i in order)
        self._explanation = {**(self._explanation or {}), "kind": decision.kind, "selectedCardIds": order,
                             "reason": f"On top of the library, as the plan orders them: {shown}.",
                             "netPlan": {"model": MODEL}}
        return decision.choose_cards(*order)

    def _planned_picks(self, decision: Decision) -> DecisionResponse | None:
        """The targets the planned card chooses once it is cast or activated (`castingTargets`,
        `activationTargets`): the cards the plan's step picks by name, as a multiset. Any instance
        of a name will do (the net does not tell copies of a card apart). When no option holds
        them, the reason is logged and Playbook v2 chooses."""
        if self._picks is None or decision.kind != "resolutionChoice" or \
                (decision.choice or {}).get("kind") == "cardOrder":  # an order picks no card
            return None
        sources, wanted, shown = self._picks
        source_card = decision.raw.get("sourceCard") or {}
        source = (source_card.get("definition") or {}).get("name") if isinstance(source_card, Mapping) else None
        options = [a for a in decision.actions
                   if sources & (_names(getattr(decision.card_for(a), "name", None)) | _names(source))]
        if not options:
            return None  # another card's choice (a trigger of an earlier move): not this step's
        self._picks = None
        choice = decision.choice or {}
        slot = choice.get("decisionId")
        for action in options:
            decisions = action.raw.get("decisions") or {}
            ids = _card_ids(decision, decisions.get(slot) if isinstance(slot, str) and slot in decisions else decisions)
            if not ids or not _exactly(decision, ids, wanted):
                continue
            self.counters["planned.picks"] += 1
            self._explanation = {"kind": decision.kind, "choice": action.label or action.id,
                                 "reason": f"{action.label or action.id}: the plan's step picks {shown}.",
                                 "netPlan": {"model": MODEL}}
            if choice.get("kind") == "cardSelection":
                return decision.choose_cards(*ids)  # a card selection is answered with its cards
            return decision.choose(action)
        if choice.get("kind") == "cardSelection" and not options[0].raw.get("decisions"):
            # the candidates alone (no option per combination): the plan's cards among them
            candidates = [str(i) for i in choice.get("candidateCardInstanceIds") or []]
            chosen: list[str] = []
            for name, count in sorted(wanted.items()):
                chosen += [i for i in candidates if name in _names(_card_name(decision, i))][:count]
            if _exactly(decision, chosen, wanted) and \
                    int(choice.get("minimum", 0)) <= len(chosen) <= int(choice.get("maximum", len(chosen))):
                self.counters["planned.picks"] += 1
                self._explanation = {"kind": decision.kind, "choice": ", ".join(chosen),
                                     "reason": f"The plan's step picks {shown}.", "netPlan": {"model": MODEL}}
                return decision.choose_cards(*chosen)
        # the plan named the cards but no option holds them: say why, then Playbook v2 chooses
        self.counters["planned.picksUnmapped"] += 1
        self._picks_miss = (f"The plan's step picks {shown}, but no option of {decision.request_id} holds exactly "
                            f"those cards: Playbook v2 chooses.")
        return None

    def _planned_colour(self, decision: Decision) -> DecisionResponse | None:
        """The colour the plan's mana trigger adds (`_trigger_colours`): the option of the
        trigger's colour choice that adds it."""
        if not self._colours or decision.kind != "resolutionChoice":
            return None
        source = _source_name(decision)
        for k, (card, colour) in enumerate(self._colours):
            for action in decision.actions:
                entering = getattr(decision.card_for(action), "name", None) or source
                if not _same_card(card, entering) or not _adds(action, colour):
                    continue
                del self._colours[k]
                return self._aimed_choice(decision, action, "planned.colour",
                                          f"{action.label or action.id}: the plan's trigger adds {{{colour}}}.")
        return None

    def _planned_copy(self, decision: Decision) -> DecisionResponse | None:
        """The permanent the plan's "enter as a copy" move copies (`copies`): the `entryCopy`
        option of its replacement choice that names it."""
        if self._copy is None or decision.kind != "replacementChoice":
            return None
        sources, card = self._copy
        source = _source_name(decision)
        for action in decision.actions:
            chosen = (action.raw.get("decisions") or {}).get("entryCopy")
            entering = getattr(decision.card_for(action), "name", None) or source
            if not isinstance(chosen, list) or not sources & _names(entering):
                continue
            if any(_same_card(card, _card_name(decision, i)) for i in chosen):
                self._copy = None
                return self._aimed_choice(decision, action, "planned.copy",
                                          f"{action.label or action.id}: the plan's move copies {card}.")
        return None

    def _planned_discards(self, decision: Decision) -> DecisionResponse | None:
        """The discards the plan makes as its move resolves (`_discards`): the card selection, or
        the option, that holds exactly the plan's cards for that source; and its "unless you
        discard ..." offer (`tryPayCost`), paid only when the plan discards one card instead."""
        if not self._discards or decision.kind != "resolutionChoice":
            return None
        source = _source_name(decision)
        mine = [d for d in self._discards if d[0] is None or source is None or d[0] in _names(source)]
        if not mine:
            return None
        asked = _asked(decision)
        decline = next((a for a in decision.actions if _declines(a)), None)
        if "trypaycost" in asked or decline is not None and "discardcards" not in asked:
            instead = next((d for d in mine if d[2]), None)
            if instead is None:
                if decline is None:
                    return None
                return self._aimed_choice(decision, decline, "planned.declineInstead",
                                          f"{decline.label or decline.id}: the plan discards the whole count.")
            pays = [a for a in decision.actions if not _declines(a)]
            named = [a for a in pays if any(instead[1] in _names(_card_name(decision, i))
                                            for i in _named_ids(a.raw.get("decisions")))]
            if not (named or pays):
                return None
            action = (named or pays)[0]
            # paid: the whole count is gone; the card, when the option does not name it, is
            # chosen next (a selection of one)
            self._discards = [(d[0], d[1], False) if d is instead and not named else d
                              for d in self._discards if d is instead and not named or d[0] != instead[0]]
            return self._aimed_choice(decision, action, "planned.payInstead",
                                      f"{action.label or action.id}: the plan discards {instead[1]} instead.")
        if "discard" not in asked:
            return None
        wanted = Counter(card for _, card, instead in mine if not instead)
        if not wanted:
            return None

        def names(ids: Iterable[str]) -> Counter[str]:
            return Counter(_fold(_card_name(decision, i)) for i in ids)

        choice = decision.choice or {}
        if choice.get("kind") == "cardSelection":
            left, picked = Counter(wanted), []
            for i in (str(c) for c in choice.get("candidateCardInstanceIds") or []):
                name = _fold(_card_name(decision, i))
                if left[name] > 0:
                    left[name] -= 1
                    picked.append(i)
            if +left:
                return None
            self._discards = [d for d in self._discards if d not in mine or d[2]]
            self.counters["planned.discard"] += 1
            self._explanation = {"kind": decision.kind, "choice": ", ".join(sorted(wanted.elements())),
                                 "reason": "The plan's discards.", "netPlan": {"model": MODEL}}
            return decision.choose_cards(*picked)
        for action in decision.actions:
            if names(_named_ids(action.raw.get("decisions"))) == wanted:
                self._discards = [d for d in self._discards if d not in mine or d[2]]
                return self._aimed_choice(decision, action, "planned.discard",
                                          f"{action.label or action.id}: the plan's discards.")
        return None

    def _planned_proliferate(self, decision: Decision) -> DecisionResponse | None:
        """A proliferate choice (of permanents, of players) as the net proliferates
        (`PetriNet.proliferates`): each opponent with poison counters, my permanents with counters
        I want (none with -1/-1), the opponent's with -1/-1 counters; never my own with -1/-1, nor
        a counter that hurts me."""
        if decision.kind != "resolutionChoice" or "proliferat" not in _asked(decision):
            return None
        wanted, unwanted = _proliferated(decision)
        choice = decision.choice or {}
        if choice.get("kind") == "cardSelection":
            candidates = [str(c) for c in choice.get("candidateCardInstanceIds") or []]
            picked = [i for i in candidates if i in wanted]
            if not int(choice.get("minimum", 0)) <= len(picked) <= int(choice.get("maximum", len(candidates))):
                return None
            self.counters["planned.proliferate"] += 1
            self._explanation = {"kind": decision.kind, "choice": ", ".join(picked) or "none",
                                 "reason": "Proliferate what helps me, as the net does.", "netPlan": {"model": MODEL}}
            return decision.choose_cards(*picked)
        best: tuple[int, int, Action] | None = None
        for action in decision.actions:
            ids = _named_ids(action.raw.get("decisions"), players=True)
            if ids & unwanted:
                continue
            score = (len(ids & wanted), -len(ids - wanted))
            if best is None or score > best[:2]:
                best = (*score, action)
        if best is None:
            return None
        return self._aimed_choice(decision, best[2], "planned.proliferate",
                                  f"{best[2].label or best[2].id}: proliferate what helps me, as the net does.")

    def _planned_delve(self, decision: Decision) -> DecisionResponse | None:
        """The cards a delve cast exiles (`_delves`): the ones the plan exiles by name, then, for
        each unnamed exile (`delve:me:spare?`), a card none of the plan's later steps uses."""
        if self._delves is None or decision.kind != "resolutionChoice" or "delve" not in _asked(decision):
            return None
        named, spare, used = self._delves
        choice = decision.choice or {}
        if choice.get("kind") == "cardSelection":
            candidates = [str(c) for c in choice.get("candidateCardInstanceIds") or []]
        else:
            candidates = sorted({i for a in decision.actions for i in _named_ids(a.raw.get("decisions"))})
        left, picked = Counter(named), []
        for i in candidates:
            name = _fold(_card_name(decision, i))
            if left[name] > 0:
                left[name] -= 1
                picked.append(i)
        free = [i for i in candidates if i not in picked and _fold(_card_name(decision, i)) not in used]
        if +left or len(free) < spare:
            return None
        picked += free[:spare]
        reason = "The plan's delve exiles: " + (", ".join(sorted(named.elements())) or "none by name") + \
            (f", and {spare} card(s) no later step uses." if spare else ".")
        if choice.get("kind") == "cardSelection":
            if not int(choice.get("minimum", 0)) <= len(picked) <= int(choice.get("maximum", len(candidates))):
                return None
            self._delves = None
            self.counters["planned.delve"] += 1
            self._explanation = {"kind": decision.kind, "choice": ", ".join(picked), "reason": reason,
                                 "netPlan": {"model": MODEL}}
            return decision.choose_cards(*picked)
        for action in decision.actions:
            if _named_ids(action.raw.get("decisions")) == set(picked):
                self._delves = None
                return self._aimed_choice(decision, action, "planned.delve", reason)
        return None

    def _planned_trigger_order(self, decision: Decision) -> DecisionResponse | None:
        """The order of my triggers put on the stack at once (`triggerOrder`): the one whose step
        comes first in the rest of the plan (`_rest`) resolves first."""
        if self._rest is None or decision.kind != "resolutionChoice" or "triggerorder" not in _asked(decision):
            return None
        net, rest = self._rest
        source = _source_name(decision)
        ranked: list[tuple[int, Action]] = []
        for action in decision.actions:
            label = str(action.label or "")
            label = label.split(":", 1)[1] if label.casefold().startswith("resolve first") else label
            card, _, effect = label.strip().rpartition(":")
            names = _names(card.strip() or getattr(decision.card_for(action), "name", None) or source)
            index = next((k for k, s in enumerate(rest) if _resolves(net, net.transitions[s.transition],
                                                                     names, effect.strip())), None)
            if index is not None:
                ranked.append((index, action))
        ranked.sort(key=lambda r: r[0])
        if not ranked or len(ranked) > 1 and ranked[0][0] == ranked[1][0]:
            return None
        action = ranked[0][1]
        return self._aimed_choice(decision, action, "planned.triggerOrder",
                                  f"{action.label or action.id}: the plan resolves this trigger first.")

    def _planned_copy_target(self, decision: Decision) -> DecisionResponse | None:
        """The new target of a copy of my spell (`_copy_aims`): the option naming the permanent
        the plan's copy aims at, on that side, in the state the plan reads it in."""
        if not self._copy_aims or decision.kind != "resolutionChoice":
            return None
        source = _source_name(decision)
        copied = str(decision.raw.get("sourceCardInstanceId") or "").startswith("copy:") or \
            any(str(a.card_instance_id or "").startswith("copy:") for a in decision.actions)
        if not copied:
            return None
        for k, (spell, card, theirs, zone) in enumerate(self._copy_aims):
            if spell is not None and spell not in _names(source):
                continue
            named: list[Action] = []
            for action in decision.actions:
                targets = [decision.game.card(i) for i in _option_ids(action)]
                if targets and all(target is not None and _fold(card) in _names(target.name) and
                                   ((target.controller or target.owner) != decision.player_id) == theirs
                                   for target in targets):
                    named.append(action)
            if not named:
                continue
            tapped = None if zone is None else zone in {"tapped", "atk", "struck", "done"}
            fit = [a for a in named if tapped is None or all(
                _tapped(decision, i) == tapped for i in _option_ids(a))]
            del self._copy_aims[k]
            chosen = (fit or named)[0]
            return self._aimed_choice(decision, chosen, "planned.copyTarget",
                                      f"{chosen.label or chosen.id}: the plan's copy aims at {card}.")
        return None

    def _aimed_choice(self, decision: Decision, action: Action, counter: str, reason: str) -> DecisionResponse:
        self._aimed = None
        self.counters[counter] += 1
        self._explanation = {"kind": decision.kind, "choice": action.label or action.id, "reason": reason,
                             "netPlan": {"model": MODEL}}
        if (decision.choice or {}).get("kind") == "cardSelection":
            return decision.choose_cards(*sorted(_chosen_ids(decision, action)))  # answered with its cards
        return decision.choose(action)

    # -- explanations

    def _reason(self, net: PetriNet, chosen: str, result: SearchResult) -> str:
        proof = getattr(self, "_proof", None) or {}
        shown = [net.transitions[s.transition].label + (f" x{s.times}" if s.times > 1 else "")
                 for s in result.plan if net.transitions[s.transition].kind not in {"pass", *NOT_ACTIONS - {"draw"}}]
        if proof.get("how") == "mostProving":
            return (f"{chosen}: no proof yet, so the move closest to one (proof number {proof.get('pn')}, relaxed "
                    f"distance {proof.get('h')}) after {proof.get('nodes')} nodes; the next decision's search goes on "
                    f"from the position it reaches: {'; '.join(shown[:10]) or 'pass'}.")
        responses = proof.get("responses") or []
        answered = "; ".join(f"if {_them(r['response'])}, {r['answer']}" for r in responses[:4]) or \
            "they have no response that touches the plan"
        how = "line followed (the Engine is where the proof said)" if proof.get("how") == "followed" else "proved"
        hidden = getattr(self, "_proof_ev", None) if proof.get("how") == "proven" else None
        if hidden and hidden.get("ev") is not None:
            answered += f"; with their hand hidden, expected P(win) {_pct(hidden['ev'])}{_feared(hidden.get('feared'))}"
        return (f"{chosen}, because this line wins this turn against every response considered ({how}): "
                f"{'; '.join(shown[:10]) or 'pass'}{'; ...' if len(shown) > 10 else ''}. "
                f"Responses checked: {len(responses)}; {answered}{'; ...' if len(responses) > 4 else ''}.")

    def _explain(self, decision: Decision, choice: str, net: PetriNet, result: SearchResult,
                 base: Mapping[str, object] | None = None) -> None:
        super()._explain(decision, choice, net, result, base)
        proof = getattr(self, "_proof", None) or {}
        if isinstance(self._explanation, dict):
            self._explanation["netPlan"] = {**_mapping(self._explanation.get("netPlan")), "model": MODEL,
                                            "proof": proof.get("how"), "responses": proof.get("responses", [])[:10],
                                            **({"unsoundBlocks": True} if proof.get("unsoundBlocks") else {}),
                                            **({"verified": proof["verified"]} if "verified" in proof else {})}

    async def make_decision(self, decision: Decision) -> DecisionResponse:
        self._note_shortcut(decision)
        response = self._ordered_as_planned(decision, await super().make_decision(decision))
        if isinstance(self._explanation, dict):
            # at the top and in `netPlan` (a bench trace keeps only `netPlan`)
            verified = self._proof_verified()
            self._explanation["proofVerified"] = verified
            self._explanation["netPlan"] = {**_mapping(self._explanation.get("netPlan")), "proofVerified": verified}
        return response

    def _proof_verified(self) -> bool | None:
        """Whether the decision just made came from a proof checked against every reply the net
        allows (`AdversarialResult.verified`): True or False when it came from a proof (proved
        here, a line followed, or a step of a line in progress: a target, a payment, a wait for
        the stack), None when no proof was used (Playbook v2, the expectimax, the move closest to
        a proof). A proof never checked counts as not verified."""
        plan = _mapping(self._explanation.get("netPlan")) if isinstance(self._explanation, dict) else {}
        how = plan.get("proof")
        if how in {"proven", "followed"}:
            return (getattr(self, "_proof", None) or {}).get("verified") is True
        if how is None and "fallback" not in plan and self._line is not None:
            return self._line.get("verified") is True
        if how == "waiting" and self._line is not None:
            return self._line.get("verified") is True
        return None

    async def on_game_start(self, game: Any, known_deck: list[dict[str, object]]) -> None:
        self._line = None
        self._distrust = None
        self._misplay = None
        self._paying = None
        self._looks, self._look = [], None
        self._unoffered = set()
        await super().on_game_start(game, known_deck)

    # -- report

    def summary(self) -> dict[str, Any]:
        out = super().summary()

        def stats(values: Sequence[float]) -> dict[str, Any]:
            ordered = sorted(values)
            if not ordered:
                return {"n": 0}
            return {"median": round(ordered[len(ordered) // 2], 3),
                    "p95": round(ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))], 3), "n": len(ordered)}

        out.update({"model": MODEL, "divergences": list(self.divergences),
                    "hMeMs": stats(self.h_me_ms), "hOppMs": stats(self.h_opp_ms),
                    "pnsMs": stats(self.pns_ms), "expectimaxMs": stats(self.expectimax_ms_list),
                    "margin": self.margin, "depth": self.depth})
        return out


def proof_approximations(nodes: Iterable[Node]) -> list[str]:
    """The approximation places (`approx…`, `petri.APPROX_PREFIX`) some position of a proof
    holds: the approximations the proof rests on, each once."""
    return sorted({place for n in nodes for place, value in n.marking.items()
                   if place.startswith(APPROX_PREFIX) and value > 0})


def _pct(value: float | None) -> str:
    return "?" if value is None else f"{100 * value:.0f}%"


def _feared(feared: Mapping[str, Any] | None) -> str:
    if not feared or feared.get("answer") == "pass":
        return ""
    return f" (feared: {_them(str(feared['answer']))}, P = {_pct(feared.get('probability'))}, then {_pct(feared.get('value'))})"


def _hidden(card: Mapping[str, Any]) -> bool:
    """A card the observation hides (its instance id says so, and its definition is a blank)."""
    return str(card.get("instanceId", "")).startswith("hidden:") or _definition(card).get("name") == "Hidden card"


def _number(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _definition(card: Mapping[str, Any]) -> Mapping[str, Any]:
    definition = card.get("definition")
    return definition if isinstance(definition, Mapping) else card


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _leading_taps(net: PetriNet, plan: Sequence[Step]) -> int:
    """How many taps for mana the plan starts with, before the move they pay for (0 when it holds
    no move after them)."""
    return next((i for i, s in enumerate(plan) if s.transition not in net.transitions
                 or net.transitions[s.transition].kind != "mana"), 0)


def _floating_taps_last(net: PetriNet, marking: Mapping[str, float], plan: Sequence[Step]) -> list[Step]:
    """The plan with the taps that pay for its first move ordered so that the mana it keeps
    floating is made last. The Engine pays a generic cost with the pool's mana in the order it was
    made: a colour the plan needs for a later card, made first, would be spent there. The colours
    kept are those left in the net's pool once the move is made. The order is as it was when
    nothing is kept, or when a tap itself costs mana (it needs the others' first)."""
    count = _leading_taps(net, plan)
    taps = [net.transitions[s.transition] for s in plan[:count]]
    if count < 2 or any(t.generic is not None or any(p.startswith("mana:") for p, _ in t.inputs) for t in taps):
        return list(plan)
    current: Mapping[str, float] = marking
    for step in plan[:count + 1]:
        for _ in range(step.times):
            if step.transition not in net.transitions or not net.enabled(current, net.transitions[step.transition]):
                return list(plan)
            current = net.fire(current, step.transition)
    side = taps[0].side
    kept = {f"mana:{side}:{c}" for c in COLORS if current.get(f"mana:{side}:{c}", 0.0) > 0}
    # stable: the taps that make no kept colour first, each group in the plan's order
    order = sorted(range(count), key=lambda i: any(p in kept for p, _ in taps[i].outputs))
    return [*(plan[i] for i in order), *plan[count:]]


def _mana_actions(decision: Decision, net: PetriNet, t: Transition,
                  names: Callable[[Action], set[str]] | None = None) -> list[Action]:
    """The Engine's mana abilities that are the net's tap `t`: of a permanent of its card, making
    each colour it makes. `names`: an option's card names (default: looked up)."""
    source = t.card or next((p.split(":", 2)[-1] for p, _ in t.inputs if not p.startswith("mana:")), None)
    colours = {p.rsplit(":", 1)[-1] for p, _ in t.outputs if p.startswith(f"mana:{t.side}:")}
    out = []
    for action in decision.actions_of("activateAbility"):
        chosen = action.raw.get("decisions") or {}
        if not chosen.get("manaAbility"):
            continue
        made = {str(c) for c in chosen.get("manaProduced") or []}
        named = names(action) if names is not None else _names(getattr(decision.card_for(action), "name", None))
        if colours <= made and _names(source) & named:
            out.append(action)
    return out


def _sacrifice_keys(card: Any) -> set[str]:
    """The decision ids under which a card's cast names the permanents it sacrifices as a cost:
    the chosen object of each `sacrificePermanent` additional cost in its IR."""
    definition = getattr(card, "definition", None)
    keys: set[str] = set()
    for rule in (definition.get("rules") or []) if isinstance(definition, Mapping) else []:
        declaration = rule.get("declaration") if isinstance(rule, Mapping) else None
        for cost in (declaration.get("additionalCosts") or []) if isinstance(declaration, Mapping) else []:
            if not isinstance(cost, Mapping) or cost.get("kind") != "sacrificePermanent":
                continue
            chosen = cost.get("permanent")
            if isinstance(chosen, Mapping) and chosen.get("kind") == "chosenObject" and chosen.get("id"):
                keys.add(str(chosen["id"]))
    return keys


def _without(action: Action, keys: set[str]) -> Any:
    """An action's decisions without the ones its costs choose (what is left names its targets)."""
    decisions = action.raw.get("decisions")
    if not keys or not isinstance(decisions, Mapping):
        return decisions
    return {k: v for k, v in decisions.items() if k not in keys}


def _aims_shown(decision: Decision, action: Action, keys: set[str],
                others: Sequence[tuple[Any, ...]]) -> bool:
    """Does the option name its aim: a permanent among its decisions that no cost chooses (not a
    sacrifice, a convoke tap, or another card the move names)? An option that names none chooses
    its target later, once it is played."""
    named = {_fold(str(other[0])) for other in others}
    decisions = _without(action, keys | {"convokeSources"})
    for i in _target_ids(decisions):
        permanent = decision.game.permanent(i)
        if permanent is not None and not (_names(getattr(permanent, "name", None)) & named):
            return True
    return False


def _sacrifices(decision: Decision, action: Action, keys: set[str], card: str) -> bool:
    """Does the option sacrifice `card` (one of mine)? An option whose decisions do not name the
    sacrificed permanent (chosen later, on resolution) cannot be told apart: it stays."""
    decisions = action.raw.get("decisions")
    chosen = _target_ids([decisions.get(k) for k in keys]) if isinstance(decisions, Mapping) else set()
    if not chosen:
        return True
    for i in chosen:
        permanent = decision.game.card(i)
        if not _same_card(card, getattr(permanent, "name", None)) or \
                getattr(permanent, "controller", None) != decision.player_id:
            return False
    return True


def _sacrifices_in(decision: Decision, action: Action, keys: set[str], state: str) -> bool:
    """Does the option sacrifice permanents in `state` as the Engine shows them
    (`_permanent_state`)? An option whose decisions do not name the sacrificed permanent cannot
    be told apart: it stays."""
    decisions = action.raw.get("decisions")
    chosen = _target_ids([decisions.get(k) for k in keys]) if isinstance(decisions, Mapping) else set()
    return all(_permanent_state(decision.game, i) == state for i in chosen)


def _convoke_payment(net: PetriNet, plan: Sequence[Step], step: Step | None
                     ) -> tuple[Step, list[tuple[str, str]], list[tuple[str, str]]] | None:
    """How the plan pays `step`, a convoke cast (`convoke_taps`), with the taps before it: the
    creatures it taps for convoke, (card, zone: `bf`, or `new` for a summoning-sick one), and the
    mana it taps for the rest of the cost, (card, colour) once per mana. None for another move."""
    if step is None or not net.transitions[step.transition].provenance.get("convoke"):
        return None
    creatures: list[tuple[str, str]] = []
    paid: list[tuple[str, str]] = []
    for s in plan:
        if s is step:
            break
        t = net.transitions[s.transition]
        if t.kind != "mana" or t.side not in (None, "me"):
            continue
        times = max(1, int(s.times))
        if t.provenance.get("convoke"):
            zone = t.inputs[0][0].split(":", 1)[0] if t.inputs else "bf"
            creatures += [(str(t.card), zone)] * times
            continue
        card = t.card or next((p.split(":", 2)[-1] for p, _ in t.inputs if not p.startswith("mana:")), None)
        for place, weight in t.outputs:
            parts = place.split(":")
            if len(parts) == 3 and parts[0] == "mana" and parts[1] == (t.side or "me"):
                paid += [(str(card), parts[2])] * (max(1, int(weight.constant() or 1)) * times)
    return step, creatures, paid


def _convokes(decision: Decision, action: Action, creatures: Sequence[tuple[str, str]], sick: bool = False) -> bool:
    """Does the option tap for convoke (`convokeSources`) the plan's creatures: each a distinct
    one of its sources, by card; with `sick`, summoning-sick exactly where the plan taps one
    from `new`?"""
    ids = {str(i) for i in (action.raw.get("decisions") or {}).get("convokeSources") or [] if isinstance(i, str)}
    if not sick:
        return _covers(decision, [(card, "me", None) for card, _ in creatures], ids)
    left = set(ids)
    for card, zone in creatures:
        hit = next((i for i in sorted(left) if (c := decision.game.card(i)) is not None
                    and _fold(card) in _names(c.name)
                    and bool((getattr(c, "raw", None) or {}).get("summoningSick")) == (zone == "new")), None)
        if hit is None:
            return False
        left.discard(hit)
    return True


def _pays_with(decision: Decision, action: Action, paid: Sequence[tuple[str, str]]) -> bool:
    """Does the option's own payment (`manaPayment`) make the mana the plan taps for the rest of
    the cost: each (card, colour) of `paid` from a distinct source of that card, nothing more?"""
    made: list[tuple[set[str], str]] = []
    for entry in (action.raw.get("decisions") or {}).get("manaPayment") or []:
        if not isinstance(entry, Mapping):
            continue
        names = _names(getattr(decision.game.card(str(entry.get("sourceId"))), "name", None))
        made += [(names, str(colour)) for colour in entry.get("mana") or []]
    for card, colour in paid:
        hit = next((k for k, (names, c) in enumerate(made) if c == colour and _fold(card) in names), None)
        if hit is None:
            return False
        made.pop(hit)
    return not made


def _trigger_colours(net: PetriNet, plan: Sequence[Step], step: Step | None) -> list[tuple[str, str]]:
    """The mana triggers right after `step` in `plan` (before its next move) that add one colour
    of a choice (`trigger:...:<colour>`): (their card, the colour), in order."""
    out: list[tuple[str, str]] = []
    start = next((i for i, s in enumerate(plan) if s is step), None)
    if start is None:
        return out
    for s in plan[start + 1:]:
        t = net.transitions[s.transition]
        if t.kind not in NOT_ACTIONS:
            break
        colours = [p.rsplit(":", 1)[1] for p, _ in t.outputs if p.startswith(f"mana:{t.side}:")]
        if t.kind == "trigger" and len(colours) == 1 and t.id.endswith(":" + colours[0]):
            out.append((_fold(str(_acting_card(net, t))), colours[0]))
    return out


def _equip_aim(net: PetriNet, plan: Sequence[Step], step: Step | None) -> tuple[str, str] | None:
    """For an equip activation (it writes an `equipReq:` place), the `attach` step of the same
    card after it in `plan`, before the next move: (the activation, the creature kind the
    Equipment moves to, or `stays`)."""
    if step is None:
        return None
    t = net.transitions[step.transition]
    if t.kind != "activate" or not any(p.startswith("equipReq:") for p, _ in t.outputs):
        return None
    start = next((i for i, s in enumerate(plan) if s is step), None)
    if start is None:
        return None
    for s in plan[start + 1:]:
        u = net.transitions[s.transition]
        if u.kind == "attach" and u.card == t.card and isinstance(u.provenance.get("attach"), str):
            return step.transition, str(u.provenance["attach"])
        if u.kind not in NOT_ACTIONS:
            break
    return None


def _dredge_after(net: PetriNet, plan: Sequence[Step], step: Step | None) -> str | None:
    """The card the plan dredges (`dredge:<side>:<card>`) in place of the draw `step` makes: the
    first draw or dredge after it, before its next move."""
    start = next((i for i, s in enumerate(plan) if s is step), None)
    for s in plan[start + 1:] if start is not None else ():
        t = net.transitions[s.transition]
        if t.kind == "dredge":
            return str(t.provenance.get("card") or t.card)
        if t.kind == "draw" or t.kind not in NOT_ACTIONS:
            return None
    return None


def _draws_after(net: PetriNet, plan: Sequence[Step], step: Step | None) -> bool:
    """Whether the first card drawn after `step`, before the plan's next move, is drawn and not
    replaced by a dredge."""
    start = next((i for i, s in enumerate(plan) if s is step), None)
    for s in plan[start + 1:] if start is not None else ():
        kind = net.transitions[s.transition].kind
        if kind == "draw":
            return True
        if kind not in NOT_ACTIONS:  # a dredge, or my next move
            return False
    return False


def _riots_after(net: PetriNet, plan: Sequence[Step], step: Step | None) -> list[tuple[str, int, bool]]:
    """The riot choices of my creatures that `step`, or a step after it before the plan's next
    move, puts onto the battlefield (provenance `riot`): (card, +1/+1 counters, haste), in order."""
    out: list[tuple[str, int, bool]] = []
    start = next((i for i, s in enumerate(plan) if s is step), None)
    for i, s in enumerate(plan[start:] if start is not None else ()):
        t = net.transitions[s.transition]
        if i and t.kind not in NOT_ACTIONS:
            break
        out += [(str(r["card"]), int(r["plus"]), bool(r["haste"])) for r in t.provenance.get("riot") or []
                if r["side"] == "me"] * max(1, s.times)
    return out


def _riot_option(action: Action) -> str | None:
    """What an option of a riot choice gives (the Engine's label): the choice printed on the card
    is `riotChoice`, one a permanent grants `grantedRiotChoice:<permanent>:<n>`."""
    for key, value in (action.raw.get("decisions") or {}).items():
        if isinstance(value, str) and (key == "riotChoice" or str(key).startswith("grantedRiotChoice:")):
            return value
    return None


def _trigger_aims(net: PetriNet, plan: Sequence[Step], step: Step | None) -> list[tuple[frozenset[str], str, bool, int | None]]:
    """The targets the triggers right after `step` in `plan` (before its next move) pick
    (`trigger:...@<kind>`, provenance `target`), and the permanent an Aura a trigger returns to
    the battlefield enchants (provenance `returns` + `enchants`, the Engine's card selection as
    the trigger resolves): (their card, the target kind's card, it is the other side's, the
    kind's counters when counted), in order."""
    out: list[tuple[frozenset[str], str, bool, int | None]] = []
    start = next((i for i, s in enumerate(plan) if s is step), None)
    if start is None:
        return out
    for s in plan[start + 1:]:
        t = net.transitions[s.transition]
        if t.kind not in NOT_ACTIONS:
            break
        returned, enchants = t.provenance.get("returns"), t.provenance.get("enchants")
        attaches = isinstance(returned, str) and isinstance(enchants, str)
        kind = enchants if attaches else t.provenance.get("target")
        picks = t.provenance.get("picks")
        if t.kind == "trigger" and isinstance(picks, str) and \
                ("chosen" in t.provenance or "toTop" in t.provenance or any(p == f"lib:me:{picks}" for p, _ in t.inputs)):
            # the card of my graveyard a trigger that paid a chosen number returns, or one puts on
            # top of my library; the card of my library a trigger finds, or takes among the top ones
            out.append((frozenset({_fold(str(_acting_card(net, t)))}), str(t.provenance["picks"]),
                        t.side not in (None, "me"), None))
            continue
        if t.kind != "trigger" or not isinstance(kind, str):
            continue
        side = _target_side(net, t, kind)
        info = net.kinds.get((side, kind)) if side is not None else None
        if info is None:
            continue
        sources = {_fold(str(_acting_card(net, t))), *([_fold(str(returned))] if attaches else [])}
        out.append((frozenset(sources), str(info.get("card") or kind), side != (t.side or "me"), _counted(info)))
    return out


def _trigger_players(net: PetriNet, plan: Sequence[Step], step: Step | None) -> list[tuple[frozenset[str], bool]]:
    """The players the triggers of mine right after `step` in `plan` (before its next move)
    target (provenance `targetPlayer`): (their card, it is the opponent), once per firing, in order."""
    out: list[tuple[frozenset[str], bool]] = []
    start = next((i for i, s in enumerate(plan) if s is step), None)
    if start is None:
        return out
    for s in plan[start + 1:]:
        t = net.transitions[s.transition]
        if t.kind not in NOT_ACTIONS:
            break
        aimed = t.provenance.get("targetPlayer")
        if t.kind != "trigger" or t.side not in (None, "me") or aimed not in {"me", "opponent"}:
            continue
        out += [(frozenset({_fold(str(_acting_card(net, t)))}), aimed == "opponent")] * max(1, s.times)
    return out


def _trigger_payments(net: PetriNet, plan: Sequence[Step],
                      step: Step | None) -> list[tuple[frozenset[str], bool, str | None, int | None]]:
    """The "you may pay ..." triggers of mine right after `step` in `plan` (before its next move):
    (their card, the plan declines, the card it discards to pay, the number it pays), once per
    firing, in order."""
    out: list[tuple[frozenset[str], bool, str | None, int | None]] = []
    start = next((i for i, s in enumerate(plan) if s is step), None)
    if start is None:
        return out
    for s in plan[start + 1:]:
        t = net.transitions[s.transition]
        if t.kind not in NOT_ACTIONS:
            break
        declined = t.provenance.get("declined") is True
        if t.kind != "trigger" or t.side not in (None, "me") or not (declined or t.provenance.get("optional")):
            continue
        discards, number = t.provenance.get("discards"), t.provenance.get("chosen")
        out += [(frozenset(_names(_acting_card(net, t))), declined, discards if isinstance(discards, str) else None,
                 number if isinstance(number, int) else None)] * max(1, s.times)
    return out


def _trigger_taps(net: PetriNet, rest: Sequence[Step]) -> tuple[PetriNet, frozenset[str], list[Step]] | None:
    """The taps that come next in `rest`, when what follows them is a trigger of mine that pays as it
    resolves (provenance `optional`): (the net, the trigger's card, one step per tap). None else."""
    taps: list[Step] = []
    for s in rest:
        t = net.transitions[s.transition]
        if t.kind == "mana" and not t.provenance.get("convoke"):
            taps += [Step(s.transition)] * max(1, s.times)
            continue
        if not taps and t.kind == "trigger":
            continue  # one that resolves before, without paying
        if not taps or t.kind != "trigger" or t.side not in (None, "me") or not t.provenance.get("optional"):
            return None
        return net, frozenset(_names(_acting_card(net, t))), taps
    return None


def _paid_cards(action: Action) -> set[str]:
    """The cards an option pays with: named as objects, or by a bare id (`costDiscardCard`)."""
    decisions = action.raw.get("decisions") or {}
    return _named_ids(decisions) | {v for k, v in decisions.items() if k.startswith("cost") and isinstance(v, str)}


def _counted(info: Mapping[str, Any]) -> int | None:
    """The +1/+1 counters a counted kind (`X [n]`, `petri.counted_kind`) entered with; None for
    any other kind."""
    counted = info.get("counted")
    return int(counted) if isinstance(counted, int | float) and not isinstance(counted, bool) else None


def _plus_counters(card: Any) -> float:
    """The +1/+1 counters on a permanent as the Engine shows it (0 when it shows none)."""
    raw = getattr(card, "raw", None) or {}
    counters = raw.get("counters") if isinstance(raw, Mapping) else None
    value = counters.get("+1/+1") if isinstance(counters, Mapping) else None
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else 0.0


def _holder(card: Any) -> str:
    """Who holds a card: its controller, else its owner (a card in a graveyard)."""
    return str(getattr(card, "controller", "") or getattr(card, "owner", "") or "")


def _plan_discards(net: PetriNet, plan: Sequence[Step], step: Step | None) -> list[tuple[str | None, str, bool]]:
    """My discards right after `step` in `plan` (before my next move): the ones its effect asks
    as it resolves (`discard_requests`), each as (the card whose effect asks it, None for any;
    the card; discarded instead of the whole count)."""
    out: list[tuple[str | None, str, bool]] = []
    start = next((i for i, s in enumerate(plan) if s is step), None)
    if start is None:
        return out
    for s in plan[start + 1:]:
        t = net.transitions[s.transition]
        if t.kind not in NOT_ACTIONS:
            break
        card = t.provenance.get("discards")
        if t.kind != "discard" or t.side != "me" or not isinstance(card, str):
            continue
        request = str(t.provenance.get("request") or "")
        source = _fold(request.split(":", 1)[1].split("@", 1)[0]) if request.startswith("discardUnless:") else None
        out += [(source, _fold(card), bool(t.provenance.get("instead")))] * max(1, s.times)
    return out


def _plan_delves(net: PetriNet, rest: Sequence[Step]) -> tuple[Counter[str], int, frozenset[str]] | None:
    """My delve exiles at the head of `rest` (before my next move): (the cards exiled by name,
    how many exiled with no use there: `delve:me:spare?`, `delve:me:spare`; the graveyard cards
    the plan's later steps use: the ones they read or take by name). None with no delve."""
    named: Counter[str] = Counter()
    spare = 0
    for s in rest:
        t = net.transitions[s.transition]
        if t.kind not in NOT_ACTIONS:
            break
        if t.kind != "delve" or t.side not in (None, "me"):
            continue
        card = t.provenance.get("delves")
        if isinstance(card, str):
            named[_fold(card)] += max(1, s.times)
        else:
            spare += max(1, s.times)
    if not named and not spare:
        return None
    used = {_fold(place.split(":", 2)[2]) for s in rest if net.transitions[s.transition].kind != "delve"
            for t in [net.transitions[s.transition]]
            for place in [*(p for p, _ in [*t.inputs, *t.reads]), *(g.place for g in t.guards)]
            if place.startswith("gy:me:")}
    return named, spare, frozenset(used)


def _keeps_cards(decision: Decision) -> bool:
    """A choice about the cards on top of my library that picks none for the plan: what a scry or a
    surveil puts away, an optional shuffle."""
    asked = decision.request_id.casefold()
    return "scrybottomcards" in asked or "surveilgraveyardcards" in asked or \
        any(_option_label(a) == KEEP_ORDER for a in decision.actions)


def _planned_looks(net: PetriNet, plan: Sequence[Step]) -> list[tuple[frozenset[str], list[str]]]:
    """My looks at the top cards of my library that `plan` puts back in an order of its own
    (`_order_looked_at`), as it makes them: (their cards, the order of the cards looked at, deepest
    first, the last one on top left out: the net puts it there by itself)."""
    looks: list[tuple[frozenset[str], list[str]]] = []
    for s in plan:
        t = net.transitions[s.transition]
        if t.kind == "order" and looks:
            looks[-1][1].append(str(t.provenance["orders"]))
        elif any(p == "ordered:me" for p, _ in t.outputs):
            looks.append((AdversarialPlannerAgent._sources(net, t), []))
    return looks


def _library_cards(decision: Decision, asked: str) -> list[str]:
    """The cards a choice asks about (its list `asked`), when all are in my library, else none."""
    ids = [str(i) for i in (decision.choice or {}).get(asked) or []]
    library = {card.id for card in decision.game.me.zone("library")}
    return ids if library.issuperset(ids) else []


def _in_order(decision: Decision, cards: Sequence[str], deepest: Sequence[str] | None) -> list[str]:
    """`cards` (instances), topmost first, as `_planned_looks` orders them; [] when they are others."""
    if deepest is None or len(cards) != len(deepest) + 1:
        return []
    left, out = list(cards), []
    for name in deepest:
        card = next((i for i in left if _same_card(name, _card_name(decision, i))), None)
        if card is None:
            return []
        left.remove(card)
        out.append(card)
    return [*left, *reversed(out)]


def _order_difference(player: str, marking: Mapping[str, float], shown: Mapping[str, float],
                      stacked: bool) -> Divergence | None:
    """How the cards known on top of my library differ between a node and the Engine's position
    (`shown`), as deep as both know them: the view does not show them, and the node's next draws are
    those. A node whose cards still wait for their order is before the look resolves (`stacked`)."""
    if marking.get(f"ordered:{player}", 0.0) > 0 and not stacked:
        return Divergence("libraryOrder", 1.0, 0.0)
    depth = min(marking.get(f"known:{player}", 0.0), shown.get(f"known:{player}", 0.0))
    for place in {*marking, *shown}:
        if place.startswith(f"top:{player}:") and int(place.split(":", 3)[2]) <= depth and \
                marking.get(place, 0.0) != shown.get(place, 0.0):
            return Divergence("libraryOrder", marking.get(place, 0.0), shown.get(place, 0.0))
    return None


def _copy_aims(net: PetriNet, rest: Sequence[Step]) -> list[tuple[str | None, str, bool, str | None]]:
    """The targets the plan's copies of a spell of mine take (`copy_stack_items`: a trigger
    `...:copy~<the spell's variant>~<its kept mark>` with a `target`): (the copied spell's card,
    the target kind's card, it is the opponent's, the zone the copy reads it in), in order."""
    out: list[tuple[str | None, str, bool, str | None]] = []
    for s in rest:
        t = net.transitions[s.transition]
        kind = t.provenance.get("target")
        if t.kind != "trigger" or t.provenance.get("path") != "copyStackItem" or not isinstance(kind, str):
            continue
        variant = net.transitions.get(t.id.split("~")[1]) if t.id.count("~") >= 2 else None
        spell = _fold(str(_acting_card(net, variant))) if variant is not None else None
        side = _target_side(net, t, kind)
        if side is None:
            continue
        zone = next((p.split(":", 1)[0] for p, _ in (*t.inputs, *t.reads) if p.count(":") >= 2 and
                     p.split(":", 2)[2] == kind and p.split(":", 1)[0] in BATTLEFIELD_PLACES), None)
        card = str((net.kinds.get((side, kind)) or {}).get("card") or kind)
        out.append((spell, card, side != (t.side or "me"), zone))
    return out


def _resolves(net: PetriNet, t: Transition, names: set[str], effect: str) -> bool:
    """Is `t` the step of the plan that the trigger (of a card of `names`, with that effect)
    resolves as? A draw is its own step (`draw:...`); a sacrifice is the trigger that sacrifices;
    another trigger of the card is its effect's."""
    wanted = effect.casefold()
    if t.side not in (None, "me"):
        return False
    if t.kind == "draw":
        return "draw" in wanted
    if t.kind not in NOT_ACTIONS or not names & {_fold(str(_acting_card(net, t)))}:
        return False
    if t.provenance.get("sacrifices"):
        return "sacrific" in wanted
    kind = t.provenance.get("effect")
    if isinstance(kind, str):
        return kind.casefold() == wanted
    return "draw" not in wanted and "sacrific" not in wanted


def _option_ids(action: Action) -> set[str]:
    """The instance ids an option chooses, its `permanent:` prefixed ones too (a choice of one
    object as an effect resolves)."""
    return {i.split(":", 1)[1] if i.startswith("permanent:") else i
            for i in _named_ids(action.raw.get("decisions"))}


def _slot_ids(action: Action, slot: str) -> set[str]:
    """The instance ids an option names in one target slot (its decision id)."""
    decisions = action.raw.get("decisions") or {}
    if not isinstance(decisions, Mapping):
        return set()
    shown = decisions.get("__deepdeckTargetBattlefieldIdentitiesV1")
    return _target_ids(decisions.get(slot)) | _target_ids(shown.get(slot) if isinstance(shown, Mapping) else None)


def _mode_players_fit(decision: Decision, action: Action, players: Mapping[str, Any]) -> bool:
    """Does each mode's target player the option names (`<mode>:...TargetPlayer`) match the
    player the plan aims that mode at (`modePlayers`: me or the opponent)?"""
    for key, value in (action.raw.get("decisions") or {}).items():
        mode, _, slot = str(key).partition(":")
        if not slot.endswith("TargetPlayer") or players.get(mode) not in {"me", "opponent"}:
            continue
        chosen = _target_players(value)
        if not chosen or any((p == decision.player_id) != (players[mode] == "me") for p in chosen):
            return False
    return True


def _tapped(decision: Decision, instance_id: str) -> bool:
    card = decision.game.card(instance_id)
    return bool(card is not None and card.tapped)


def _spends(decision: Decision, action: Action) -> bool:
    """Does the option spend something (mana, life, a sacrifice), beyond tapping its source?
    A mana ability does not."""
    decisions = action.raw.get("decisions") or {}
    if action.kind not in {"castSpell", "activateAbility"} or not isinstance(decisions, Mapping) or \
            decisions.get("manaAbility"):
        return False
    if decisions.get("manaPayment") or decisions.get("manaPoolPayment"):
        return True
    if any(_number(decisions.get(k)) > 0 for k in ("lifePaid", "activatedLifePayment")):
        return True
    if any(decisions.get(k) for k in _sacrifice_keys(decision.card_for(action))):
        return True
    granted = decisions.get("grantedAbilityRule")
    costs = granted.get("costs") if isinstance(granted, Mapping) else None
    return any(isinstance(c, Mapping) and (c.get("kind") != "payMana" or c.get("manaCost"))
               and c.get("kind") not in {"tapSource", "tap"} for c in costs or [])


def _asked(decision: Decision) -> str:
    """What a choice asks, folded: its request's id, its choice's id and its options' decision keys."""
    keys = [str(k) for a in decision.actions for k in (a.raw.get("decisions") or {})]
    return " ".join([decision.request_id, str((decision.choice or {}).get("id") or ""), *keys]).casefold()


def _declines(action: Action) -> bool:
    return action.kind == "declinePayment" or (action.label or "").casefold().startswith(("decline", "don't", "do not"))


def _named_ids(value: Any, *, players: bool = False) -> set[str]:
    """The instance ids (and player ids, with `players`) an option's decisions name, as objects
    (`instanceId`, `playerId`) or as bare ids in a list."""
    out: set[str] = set()
    if isinstance(value, Mapping):
        for key, item in value.items():
            if key in ("instanceId", "playerId" if players else "instanceId") and isinstance(item, str):
                out.add(item)
            elif key != "manaPayment":
                out |= _named_ids(item, players=players)
    elif isinstance(value, list):
        for item in value:
            out |= {item} if isinstance(item, str) else _named_ids(item, players=players)
    return out


def _proliferated(decision: Decision) -> tuple[set[str], set[str]]:
    """(what to proliferate, what never to): the opponents with poison counters (never me with
    poison); my permanents with counters other than -1/-1, the opponent's with -1/-1 counters
    (never my permanents with -1/-1, nor theirs with +1/+1 and no -1/-1)."""
    wanted: set[str] = set()
    unwanted: set[str] = set()
    for player in decision.game.raw.get("players") or []:
        if not isinstance(player, Mapping):
            continue
        pid = str(player.get("id"))
        counters = _mapping(player.get("counters"))
        mine = pid == decision.player_id
        if mine and _number(counters.get("poison")) > 0 or not mine and _number(counters.get("poison")) <= 0:
            unwanted.add(pid)
        elif not mine or any(_number(v) > 0 for v in counters.values()):
            wanted.add(pid)
        else:
            unwanted.add(pid)
        for card in player.get("battlefield") or []:
            if not isinstance(card, Mapping) or not isinstance(card.get("instanceId"), str):
                continue
            ctrs = {str(k): _number(v) for k, v in _mapping(card.get("counters")).items() if _number(v) > 0}
            controller = str(card.get("controller") or pid)
            if not ctrs:
                continue
            if controller == decision.player_id:
                (unwanted if "-1/-1" in ctrs or set(ctrs) & HARMFUL_COUNTERS else wanted).add(card["instanceId"])
            else:
                (wanted if "-1/-1" in ctrs else unwanted).add(card["instanceId"])
    return wanted, unwanted


def _adds(action: Action, colour: str) -> bool:
    """Whether an option of a colour choice adds `colour` ("Add {B}", or the colour as its decision)."""
    if f"{{{colour}}}" in (action.label or ""):
        return True
    return any(value == colour or value == [colour] for value in (action.raw.get("decisions") or {}).values())


def _blocks(net: PetriNet, marking: Mapping[str, float]) -> Counter[tuple[str, tuple[str, ...]]]:
    """The blocks a node assumes (its BlockedBy pair places): (attacker's card, its blockers'
    cards), folded, each as many times as the pair holds. Without the creatures that joined a
    block already made (`_joined_blocks`)."""
    out: Counter[tuple[str, tuple[str, ...]]] = Counter()
    for place, value in marking.items():
        pair = net.pairs.get(place) if value > 0 else None
        if pair is None:
            continue
        side, kind = pair
        q, _, label = place[len(f"pair:{side}:{kind}:"):].partition(":")
        cards = {str(info.get("card") or k.split("+", 1)[0]) for (s, k), info in net.kinds.items() if s == q}
        blockers = tuple(sorted(_fold(part) for part in label.split("+") if part in cards))
        attacker = str((net.kinds.get(pair) or {}).get("card") or kind.split("+", 1)[0])
        out[(_fold(attacker), blockers)] += int(round(value))
    return out


def _joined_blocks(net: PetriNet, marking: Mapping[str, float]) -> dict[str, Counter[str]]:
    """The creatures that joined a block already made (the net's `help:` places), by attacker's
    card: how many of each blocker's card, folded. The net counts them per attacker kind, not per
    attacker."""
    out: dict[str, Counter[str]] = {}
    for place, value in marking.items():
        if value <= 0 or not place.startswith("help:"):
            continue
        for (side, kind), info in net.kinds.items():
            if not place.startswith(f"help:{side}:{kind}:"):
                continue
            q, _, joined = place[len(f"help:{side}:{kind}:"):].partition(":")
            blocker = net.kinds.get((q, joined))
            if blocker is None:
                continue  # (a kind whose name begins another's)
            attacker = _fold(str(info.get("card") or kind.split("+", 1)[0]))
            card = _fold(str(blocker.get("card") or joined.split("+", 1)[0]))
            out.setdefault(attacker, Counter())[card] += int(round(value))
            break
    return out


def _same_blocks(assumed: Counter[tuple[str, tuple[str, ...]]], joined: Mapping[str, Counter[str]],
                 observed: Counter[tuple[str, tuple[str, ...]]]) -> bool:
    """Whether the blocks a node assumes (`_blocks`, and the creatures that joined them) can be
    those the Engine shows; true when either has none. Per attacker's card: every blocker shown is
    one the node has there, and with all of them shown, each of the node's pairs is part of a
    different block shown, the creatures that joined making up the rest. A blocker the node has
    and the Engine does not show has left combat (it died or was removed, the pair stays): the
    view compares how many creatures still block."""
    if not assumed or not observed:
        return True
    none: Counter[str] = Counter()
    for attacker in {card for card, _ in (*assumed, *observed)}:
        pairs = [Counter(blockers) for (card, blockers), n in assumed.items() if card == attacker for _ in range(n)]
        shown = [Counter(blockers) for (card, blockers), n in observed.items() if card == attacker for _ in range(n)]
        held = sum(pairs, none) + (joined.get(attacker, none) if pairs else none)
        seen = sum(shown, none)
        if seen - held or len(shown) > len(pairs):
            return False
        if held == seen and not (len(shown) == len(pairs) and _each_in_one(pairs, shown)):
            return False
    return True


def _each_in_one(parts: Sequence[Counter[str]], wholes: Sequence[Counter[str]]) -> bool:
    """Whether each of `parts` is contained in a different one of `wholes`."""
    if not parts:
        return True
    return any(not parts[0] - whole and _each_in_one(parts[1:], [*wholes[:i], *wholes[i + 1:]])
               for i, whole in enumerate(wholes))


def _observed_blocks(decision: Decision, net: PetriNet | None = None) -> Counter[tuple[str, tuple[str, ...]]]:
    """The blocks the Engine shows (`combat.blockers`, attacker id -> blocker id): (attacker's
    card, its blockers' cards), folded, as `_blocks` reads a node's: a card the Engine calls by
    one face is read under the net's full name."""
    combat = decision.game.raw.get("combat")
    by: dict[str, list[str]] = {}
    for block in (combat.get("blockers") or []) if isinstance(combat, Mapping) else []:
        if isinstance(block, Mapping):
            by.setdefault(str(block.get("attackerId")), []).append(str(block.get("blockerId")))

    cards = sorted({str(info["card"]) for info in net.kinds.values() if info.get("card")}) if net is not None else []

    def name(instance: str) -> str:
        shown = str(getattr(decision.game.card(instance), "name", None) or "")
        return _fold(next((card for card in cards if _same_card(card, shown)), shown))

    return Counter((name(attacker), tuple(sorted(name(b) for b in blockers))) for attacker, blockers in by.items())


def _shield_side(t: Transition) -> str | None:
    """The side whose creature a regeneration-shield variant (`<move>#shield:<side>:<kind>`) shields."""
    marker = t.id.rsplit("#shield:", 1)[1] if "#shield:" in t.id else ""
    side = marker.split(":", 1)[0]
    return side if side in {"me", "opponent"} else None


def _counters_side(t: Transition) -> str | None:
    """The side whose creature a counters variant (`<move>#<side>:<kind>`) puts counters on."""
    marker = t.id.rsplit("#", 1)[1] if "#" in t.id else ""
    side = marker.split(":", 1)[0]
    return side if side in {"me", "opponent"} else None


def _enchants_side(t: Transition) -> str | None:
    """The side whose permanent an Aura's cast enchants: the one its link place
    (`enchants:<side>:<Aura>:<side>:<kind>`) names; None when it makes none, or two."""
    sides = {place.rsplit(":", 2)[1] for place, _ in t.outputs
             if place.startswith("enchants:") and place.count(":") >= 4}
    return next(iter(sides)) if len(sides) == 1 and sides <= {"me", "opponent"} else None


def _target_side(net: PetriNet, t: Transition, kind: str) -> str | None:
    """The side of the move's target: the one side whose battlefield place of the target kind
    (`<zone>:<side>:<kind>`) the move reads or takes; None when it names none, or both."""
    sides = {place.split(":", 2)[1] for place, _ in (*t.inputs, *t.reads)
             if place.count(":") >= 2 and place.split(":", 2)[2] == kind
             and place.split(":", 1)[0] in BATTLEFIELD_PLACES}
    return next(iter(sides)) if len(sides) == 1 and sides <= set(net.players) else None


def _named(net: PetriNet, t: Transition) -> list[tuple[str, str, int | None]]:
    """(card, side, +1/+1 counters of a counted kind) of each card the move names besides its
    target: the two creatures that fight (mine, then the opponent's), the card it discards, the
    permanent it untaps or attaches to, the permanents it taps for its cost."""
    side = t.side or "me"
    foe = next((q for q in net.players if q != side), "opponent")

    def card(q: str, kind: object) -> tuple[str, str, int | None]:
        info = net.kinds.get((q, str(kind))) or {}
        return str(info.get("card") or kind), q, _counted(info)

    p = t.provenance
    out: list[tuple[str, str, int | None]] = []
    fight = p.get("fight")
    if isinstance(fight, list | tuple) and len(fight) == 2:
        out += [card(side, fight[0]), card(foe, fight[1])]
    out += [card(side, p[key]) for key in ("untaps", "attachTo") if isinstance(p.get(key), str)]
    if isinstance(p.get("discards"), str):
        out.append((str(p["discards"]), side, None))
    tapped = p.get("tapped")
    if isinstance(tapped, list | tuple):
        out += [card(side, k) for k in tapped]
    sacrificed = p.get("sacrificed")
    if t.kind == "activate" and isinstance(sacrificed, list | tuple):
        out += [card(side, k) for k in sacrificed]  # each permanent the cost sacrifices
    return out


def _covers(decision: Decision, named: Sequence[tuple[str, str, int | None]], ids: set[str],
            counted: bool = False) -> bool:
    """Each named card is a distinct one of these instances, on its side (a card whose controller
    and owner are unknown fits either); with `counted`, one with the +1/+1 counters of its counted
    kind (`X [n]`, a creature that entered with n counters)."""
    left = set(ids)
    for name, q, counters in named:
        hit = None
        for i in sorted(left):
            target = decision.game.card(i)
            if target is None or not _same_card(name, target.name):
                continue
            if counted and counters is not None and _plus_counters(target) != counters:
                continue
            holder = target.controller or target.owner
            if not holder or (holder == decision.player_id) == (q == "me"):
                hit = i
                break
        if hit is None:
            return False
        left.discard(hit)
    return True


VERIFY_COUNTS = ("added", "resumed", "walked", "walkCapped", "classes", "covered")
"""The verification's counts (`AdversarialResult.verify`) summed in the counters as `verify.<key>`."""
VERIFY_ON_MIN_S = 0.01
"""Seconds of budget a proof not yet playable needs left for the search to go on (`_verify_on`)."""
DEADLINE_MARGIN_MS = 2000.0
DEADLINE_MARGIN = 0.05
"""The search stops this long before the Engine's deadline: the larger of 2 s and 5% of the time left."""


def _time_left_ms(decision: Decision) -> float | None:
    """The milliseconds until the Engine stops waiting for this answer (`deadlineUnixMs`, which
    the agent SDK passes on); None when the decision has none."""
    deadline = decision.raw.get("deadlineUnixMs")
    if isinstance(deadline, bool) or not isinstance(deadline, int | float):
        return None
    return float(deadline) - 1000 * time.time()


def _dressed(decision: Decision, instance_id: str, own: set[str]) -> bool:
    """A permanent something is attached to (an Aura, an Equipment), or that has a keyword its
    card does not (`own`), as the Engine shows it."""
    for player in decision.game.raw.get("players") or []:
        for card in (player.get("battlefield") or []) if isinstance(player, Mapping) else []:
            if isinstance(card, Mapping) and instance_id in {card.get("attachedTo"), card.get("attachedToId")}:
                return True
    stats = (decision.game.raw.get("calculatedStats") or {}).get(instance_id) or {}
    return bool({_keyword(k) for k in stats.get("keywords") or ()} - own)


def _in_state(decision: Decision, net: PetriNet, t: Transition, ids: set[str]) -> bool:
    """The permanents the move names whose tapped state matters are among these instances in that
    state, one apiece: the one it untaps tapped, the one it attaches to untapped."""
    side = t.side or "me"
    left = set(ids)
    for key, tapped in (("untaps", True), ("attachTo", False)):
        kind = t.provenance.get(key)
        if not isinstance(kind, str):
            continue
        name = _fold(str((net.kinds.get((side, kind)) or {}).get("card") or kind))
        hit = next((i for i in sorted(left) if name in _names(_card_name(decision, i))
                    and _tapped(decision, i) == tapped), None)
        if hit is None:
            return False
        left.discard(hit)
    return True


def _card_name(decision: Decision, instance_id: str) -> str | None:
    card = decision.game.card(instance_id)
    return card.name if card is not None else None


def _source_name(decision: Decision) -> str | None:
    """The name of the card whose effect asks: the one the request shows, else the card its id is of
    (a number to choose comes with the id alone), wherever that card is now."""
    shown = ((decision.raw.get("sourceCard") or {}).get("definition") or {}).get("name")
    return shown or _card_name(decision, str(decision.raw.get("sourceCardInstanceId") or ""))


def _keyword(name: object) -> str:
    """A keyword compared across the net and the Engine ("double strike", "doubleStrike")."""
    return "".join(ch for ch in str(name).casefold() if ch.isalpha())


def _modes(action: Action) -> list[Any]:
    modes = (action.raw.get("decisions") or {}).get("chosenModes")
    return list(modes) if isinstance(modes, list) else []


def _chosen_ids(decision: Decision, action: Action) -> set[str]:
    """The instance ids an option chooses: its targets, and the cards of a card selection (named
    as bare ids under the choice's own decision id: "choose a permanent you control")."""
    decisions = action.raw.get("decisions") or {}
    chosen = _target_ids(decisions)
    selected = decisions.get((decision.choice or {}).get("decisionId")) if isinstance(decisions, Mapping) else None
    if (decision.choice or {}).get("kind") == "cardSelection" and isinstance(selected, list):
        chosen |= {i for i in selected if isinstance(i, str)}
    return chosen


def _target_ids(value: Any) -> set[str]:
    """The instance ids an action's decisions name (its chosen targets); mana payments name
    their sources under another key."""
    out: set[str] = set()
    if isinstance(value, Mapping):
        for key, item in value.items():
            if key == "instanceId" and isinstance(item, str):
                out.add(item)
            elif key != "manaPayment":
                out |= _target_ids(item)
    elif isinstance(value, list):
        for item in value:
            out |= _target_ids(item)
    return out


def _pick_names(label: str) -> Counter[str]:
    """The cards a move picks by name (its `picks` provenance: `Name`, or `A+2xB` for X cards),
    folded, with their counts."""
    out: Counter[str] = Counter()
    for part in label.split("+"):
        count, _, name = part.partition("x")
        if name and count.isdigit():
            out[_fold(name)] += int(count)
        else:
            out[_fold(part)] += 1
    return out


def _card_ids(decision: Decision, value: Any) -> list[str]:
    """The cards an option's decisions name, in order, once each: an `instanceId` or a bare id
    in a list (a card selection's targets); mana payments name their sources under another key."""
    out: list[str] = []

    def walk(item: Any, listed: bool) -> None:
        if isinstance(item, Mapping):
            for key, sub in item.items():
                if key == "instanceId" and isinstance(sub, str):
                    walk(sub, True)
                elif key != "manaPayment":
                    walk(sub, False)
        elif isinstance(item, list):
            for sub in item:
                walk(sub, True)
        elif listed and isinstance(item, str) and item not in out and decision.game.card(item) is not None:
            out.append(item)

    walk(value, False)
    return out


def _exactly(decision: Decision, ids: Sequence[str], wanted: Counter[str]) -> bool:
    """The cards `ids` are the cards of `wanted`, no more, no fewer."""
    return len(ids) == sum(wanted.values()) and _holds(decision, ids, wanted)


def _holds(decision: Decision, ids: Sequence[str], wanted: Counter[str]) -> bool:
    """The cards `ids` include every card of `wanted` (a face's name counts for its card)."""
    got: Counter[str] = Counter()
    for i in ids:
        for name in _names(_card_name(decision, i)):
            got[name] += 1
    return all(got[name] >= count for name, count in wanted.items())


def _them(label: str) -> str:
    return label.replace("opponent ", "they ", 1) if label.startswith("opponent ") else f"they answer {label}"


def _step(marking: Mapping[str, float]) -> str | None:
    for place, value in marking.items():
        if place.startswith("phase:") and value >= 1:
            return place
    return None


def _drawn_as_shown(net: PetriNet, player: str, marking: Mapping[str, float],
                    observed: Mapping[str, float]) -> dict[str, float] | None:
    """`marking` once it has drawn, while a draw is pending, the cards the Engine shows in my hand
    and the marking lacks (only those: one named draw per card missing); None when it draws none."""
    request = f"drawReq:{player}"
    current = dict(marking)
    seen = view(net, current)
    drew = False
    for place, shown in sorted(observed.items()):
        zone, _, rest = place.partition(":")
        side, _, name = rest.partition(":")
        if zone != "hand" or side != player or not name:
            continue
        # the known top card, or any card
        ways = [t for way in ("@top", "") if (t := net.transitions.get(f"draw:{player}:{name}{way}"))]
        for _ in range(int(shown - seen.get(place, 0.0))):
            t = next((t for t in ways if net.enabled(current, t)), None)
            if t is None or current.get(request, 0.0) < 1:
                break
            current = net.fire(current, t)
            drew = True
    return net.settle(current) if drew else None


def _after(chain: Sequence[Node], node: Node | None) -> list[Node]:
    """The part of `chain` from `node` on (the whole chain when `node` is not on it)."""
    for i, n in enumerate(chain):
        if n is node:
            return list(chain[i:])
    return list(chain)


def _unseen(net: PetriNet, place: str) -> bool:
    """A place of a derived kind (`kind+keyword`: a keyword gained, an Aura's bonus) the
    comparator's view cannot tell apart: no view quantity reads it, or the view counts it under
    its base kind. Other places the view leaves out are the turn's bookkeeping (windows, combat
    scratch), which the view's own quantities follow."""
    name = place.rsplit(":", 1)[-1]
    if "+" not in name:
        return False
    return not any(k.endswith(":" + name) for k in _keys_of_place(net, place))


def _unseen_changes(net: PetriNet, chain: Sequence[Node]) -> list[str]:
    """The places that change between consecutive nodes of `chain` that the view cannot see."""
    out: set[str] = set()
    for before, after in zip(chain, chain[1:], strict=False):
        for place in set(before.marking) | set(after.marking):
            if before.marking.get(place, 0.0) != after.marking.get(place, 0.0) and _unseen(net, place):
                out.add(place)
    return sorted(out)


BATTLEFIELD_PLACES = frozenset({"bf", "tapped", "new", "atk", "struck", "done", "blocking"})
"""The zones of a permanent's place on the battlefield (`<zone>:<side>:<kind>`)."""

CARD_ZONES = BATTLEFIELD_PLACES | {"hand", "gy"}
"""The zones of a card's place (`<zone>:<side>:<kind>`) a move that moves a card writes."""


def _blind(net: PetriNet, chain: Sequence[Node]) -> bool:
    """A move between consecutive nodes of `chain` moved a card (a card's place changed) and the
    view stayed the same: the comparator cannot tell the two nodes apart."""
    for before, after in zip(chain, chain[1:], strict=False):
        moved = any(before.marking.get(place, 0.0) != after.marking.get(place, 0.0)
                    and place.split(":", 1)[0] in CARD_ZONES and place.count(":") >= 2
                    for place in set(before.marking) | set(after.marking))
        if moved and view(net, before.marking) == view(net, after.marking):
            return True
    return False


FOLLOWED = frozenset({"cast", "land", "activate"})
"""The kinds of my moves the follower sends as an Engine action (`_first_action`), which it
records as played."""


def _unplayed(net: PetriNet, chain: Sequence[Node], played: Iterable[str]) -> list[str]:
    """My moves between consecutive nodes of `chain` (at my nodes) that the follower sends as
    an Engine action and has not played."""
    done = set(played)
    out: list[str] = []
    for before, after in zip(chain, chain[1:], strict=False):
        if not before.mine:
            continue
        steps = next((st for st, child in before.children or [] if child is after), ())
        out += [s.transition for s in steps if s.transition not in done and s.transition in net.transitions
                and net.transitions[s.transition].kind in FOLLOWED and net.transitions[s.transition].side in (None, "me")]
    return out


def _unsent(net: PetriNet, chain: Sequence[Node], made: Sequence[str] | None, sent: Iterable[str]) -> list[str]:
    """My moves on the way to a node (`chain`, from the line's root) that were not made: neither on
    the way to the node the Engine was at (`made`; None when it is not in the tree, nothing is known
    then) nor `sent` since. Counted: the same ability activated three times is three moves. The
    Engine, which kept the mana of a move not sent, would else read as ahead of the node."""
    if made is None:
        return []
    left = Counter(_unplayed(net, chain, ()))
    left.subtract(Counter([*made, *sent]))
    return sorted(left.elements())


def _stack_difference(net: PetriNet, player: str, marking: Mapping[str, float], decision: Decision) -> Divergence | None:
    """How the activated abilities of mine on the Engine's stack differ from those a node keeps there
    (`pending:`, `held_activations`): their number, their cards and their X; or a spell of mine the
    node keeps on the stack (`kept_spells`) that is not there. None: the same. What the net resolves at
    once is on no node's stack: while the Engine has it there, no node agrees and the follower passes."""
    places = {p: v for p, v in marking.items() if v > 0 and p.startswith(f"pending:{player}:")}
    waiting: list[tuple[str, Any]] = []
    if places:
        what = {str(t.provenance["pending"]): (str(t.card), t.provenance.get("chosen"))
                for t in net.transitions.values() if t.provenance.get("pending") in places}
        waiting = [what.get(p, ("", None)) for p, v in places.items() for _ in range(int(v))]
    mine = [o for o in decision.game.raw.get("stack") or []
            if isinstance(o, Mapping) and str(o.get("controller")) == decision.player_id]
    shown = [o for o in mine if o.get("abilityKind") == "activatedAbility"]
    expected, left = len(waiting), list(waiting)
    if len(shown) != expected:
        return Divergence("stack:activatedAbility", float(expected), float(len(shown)))
    for o in shown:
        name = _mapping(_mapping(o.get("card")).get("definition")).get("name")
        x = _mapping(o.get("decisions")).get("xValue")
        hit = next((w for w in left if (name is None or not w[0] or _same_card(w[0], name)) and
                    (w[1] is None or x is None or w[1] == x)), None)
        if hit is None:
            return Divergence("stack:activatedAbility", float(expected), float(expected - len(left)))
        left.remove(hit)
    if marking.get(f"kept:{player}", 0.0) > 0 and not any(o.get("abilityKind") is None for o in mine):
        return Divergence("stack:spell", 1.0, 0.0)
    return None


def _unexplained(net: PetriNet, places: Sequence[str], played: Iterable[str]) -> list[str]:
    """The places none of the moves the follower played writes."""
    written = {place for t_id in played if t_id in net.transitions
               for place, _ in (*net.transitions[t_id].inputs, *net.transitions[t_id].outputs)}
    return [p for p in places if p not in written]


def _proof_paths(andor: AndOrSearch, root: Node,
                 limit: int = 400) -> list[tuple[Node, list[str], list[Node]]]:
    """The proof tree's nodes with the transitions from the root to each and the nodes on the
    way (the root first, the node last), breadth first (my proven move at OR nodes, every answer
    at AND nodes)."""
    out: list[tuple[Node, list[str], list[Node]]] = []
    queue: list[tuple[Node, list[str], list[Node]]] = [(root, [], [root])]
    while queue and len(out) < limit:
        node, path, chain = queue.pop(0)
        out.append((node, path, chain))
        if node.children is None or node.terminal is not None:
            continue
        picks = [andor.proven_move(node)] if node.mine else list(node.children)
        for pick in picks:
            if pick is not None:
                steps, child = pick
                queue.append((child, [*path, *_transitions(andor, steps)], [*chain, child]))
    return out


def _transitions(andor: AndOrSearch, steps: Sequence[Step]) -> list[str]:
    """The transitions `steps` fire, each as many times as it fires; a loop step's body once (it
    stays one compact entry, never unrolled)."""
    out: list[str] = []
    for s in steps:
        if s.transition.startswith(LOOP):
            out += [x.transition for move in (andor._pumps.get(s.transition) or loop_body(s.transition)) for x in move]
        else:
            out += [s.transition] * s.times
    return out


def _flat_plan(andor: AndOrSearch, line: Sequence[tuple[tuple[Step, ...], str]]) -> list[Step]:
    """My steps along `line` as a plan, up to its first loop step, which gives its body's first move
    (the loop cursor plays the rest, `AdversarialPlannerAgent._follow_loop`): a plan never holds a
    loop step, which is no transition of the net."""
    plan: list[Step] = []
    for steps, side in line:
        if side != "me":
            continue
        for s in steps:
            if s.transition.startswith(LOOP):
                plan += (andor._pumps.get(s.transition) or loop_body(s.transition))[0]
                return plan
            plan.append(s)
    return plan


def _last_sequence(events: Any) -> int:
    """The highest event sequence in `events` (their count when they carry none)."""
    if not isinstance(events, list):
        return 0
    numbers: list[int] = [e["sequence"] for e in events
                          if isinstance(e, Mapping) and isinstance(e.get("sequence"), int)]
    return max(numbers) if numbers else len(events)


def _shortcut_event(decision: Decision, after: Any) -> Mapping[str, Any] | None:
    """The Engine's `loopShortcutCompleted` event of my loop shortcut: the latest one of mine past
    the event sequence `after` (recorded when the cursor proposed it)."""
    events = decision.game.raw.get("events")
    if not isinstance(events, list):
        return None
    for i in range(len(events) - 1, -1, -1):
        e = events[i]
        if not isinstance(e, Mapping) or e.get("kind") != LOOP_SHORTCUT_EVENT:
            continue
        detail: Mapping[str, Any] = e["detail"] if isinstance(e.get("detail"), Mapping) else {}
        if str(detail.get("loopingPlayerId", e.get("playerId"))) != decision.player_id:
            continue
        sequence = e.get("sequence")
        if isinstance(after, int) and (sequence if isinstance(sequence, int) else i + 1) <= after:
            return None  # older than the proposal: the replay has not ended yet
        return e
    return None

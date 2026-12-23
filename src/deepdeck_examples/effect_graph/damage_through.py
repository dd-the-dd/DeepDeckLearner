"""The combat bound in the proof search: my lines by the damage they get through, the strongest blocks first.

Owns `DamageThrough`, the layer of `AndOrSearch` between the block declarations
(`block_order.py`) and the children of a position (`children.py`). It reads the bound of
`combat_bound.py` (the damage that gets through a block declaration, a sum over the net's block
primitives) and uses it three ways, each behind its own switch, all off by default:

- **My lines** (`attack_order`, `GUARANTEED_DAMAGE`). A node's first proof number is its relaxed
  h times one minus `attack_value`: the share of the defender's life an all-out attack from the
  node takes against the block that lets the least through, at most 1. The value is read at the
  position itself: what waits on the stack resolves, I pass to my declare-attackers step, every
  attack is declared, and the bound is taken where they block. Nothing is assumed about the
  moves I have not made, so two casts are never taken to commute.
- **The replies a proof is checked against** (`reply_order`, `STRONGEST`). At a node whose
  blocks the search took only some of, the verification first gets the declarations that let
  the least damage through (`_strongest_answers`), then walks the others as before.
- **The gate** (`proof_gate`, `AndOrSearch.gate`): the same declarations, asked of a proof
  before it is reported or played.

The bound only orders. A declaration becomes a reply only after the net played it
(`_survives_combat`, or `_block_outcome` under `BEST_FIRST`), and none is dropped: the walk
still meets every one. Where the bound abstains (`CombatModel.abstains`: a block primitive it
does not read), each of the three does what the search did without it, and the primitive is
counted (`bound_abstained`).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from .block_order import WON, WON_UNSURE, BlockOrder
from .combat_bound import MUST_BLOCK, CombatModel
from .petri import Transition, phase_place
from .proof_tree import Node
from .relaxed import INF
from .search import MAX_BATCH, Step, marking_key
from .search_state import BEST_FIRST, GUARANTEED_DAMAGE, H_CACHE

BEFORE_ATTACKS = ("main1", "beginCombat")
"""My steps `attack_value` passes through to reach the declare-attackers step."""


TAXED_ATTACKS = 8
"""The attacks compared when a tax lets only some of my creatures attack."""


class DamageThrough(BlockOrder):
    """The damage my attack gets through, for the order of my lines and of the replies to a proof."""

    def _combat_model(self) -> CombatModel:
        """My combat as the bound reads it, built again when transitions were added to the net."""
        size = len(self.net.transitions)
        held = self._combat
        if held is None or held[0] != size:
            held = self._combat = (size, CombatModel(self.net, self.player, required=self._must_block))
        model: CombatModel = held[1]
        return model

    def least_through(self, marking: Mapping[str, float]) -> float | None:
        """At a position where the opponent declares blocks: the damage this combat deals it
        against the declaration that lets the least through (`CombatModel.strongest`, no block
        included), in life (`CombatModel.damage_through`: poison scaled to it). None where the bound abstains (counted in `bound_abstained`)."""
        model = self._combat_model()
        reason = model.abstains(marking)
        if reason is not None:
            self.bound_abstained[reason] += 1
            return None
        least = model.least(marking)
        if least is None:
            self.bound_abstained[MUST_BLOCK] += 1
            return None
        return least[0]

    def strongest_block_sets(self, marking: Mapping[str, float],
                             limit: int) -> list[tuple[tuple[Step, ...], dict[str, float]]] | None:
        """The `limit` block declarations at `marking` that let the least damage through, the
        least first, each settled as `_every_block_set` gives it. None where the bound abstains."""
        model = self._combat_model()
        reason = model.abstains(marking)
        if reason is not None:
            self.bound_abstained[reason] += 1
            return None
        out: list[tuple[tuple[Step, ...], dict[str, float]]] = []
        ranked = model.strongest(marking, limit)
        if not ranked and model.unmet(marking):
            self.bound_abstained[MUST_BLOCK] += 1
            return None
        for _, ids in ranked:
            current = dict(marking)
            for tid in ids:
                current = self.net.fire(current, tid)
            out.append((tuple(Step(tid) for tid in ids), self.their_moves.settle(current)))
        return out

    # -- my lines: the value of attacking from a position

    def _blocks_position(self, marking: Mapping[str, float]) -> dict[str, float] | None:
        """The position the opponent would block in if I attacked with everything from `marking`:
        what waits on the stack resolves, I pass up to my declare-attackers step, declare every
        attack (`all_out_attack`; the best one I can pay for under a tax, `_attack`). `marking`
        itself once the attackers are declared. None when the game ends on the way, combat is
        behind, or a pass is not there to make."""
        current = self.attack_step(marking)
        if current is None or current.get(phase_place(self.player, "declareBlockers"), 0.0) >= 1:
            return current
        return self._attack(current)

    def _attack(self, marking: Mapping[str, float]) -> dict[str, float] | None:
        """`all_out_attack`'s position from my declare-attackers step. When a tax keeps some
        creatures home (`unpaid`), the strongest are paid for first, and an attack that starts with
        each kind in turn is tried too (`TAXED_ATTACKS`): the one that gets the most through. Not
        every choice of attackers is tried, so that number may be under the best attack's."""
        found = self.all_out_attack(marking)
        if found is None or not self.unpaid(found[1]):
            return None if found is None else found[1]
        model = self._combat_model()
        power = {place.replace("atk:", "attack:", 1): sum(w.value(marking) for w in arcs.hits)
                 for place, arcs in model.attackers.items() if marking.get("bf" + place[3:], 0.0) > 0}
        strongest = sorted(power, key=lambda a: (-power[a], a))
        best, most = found[1], -INF
        for first in [None, *strongest[1:]][:TAXED_ATTACKS]:
            tried = self.all_out_attack(marking, [*([first] if first else []), *(a for a in strongest if a != first)])
            if tried is None:
                continue
            least = model.least(tried[1])
            through = model.damage_through(tried[1]) if least is None else least[0]
            if through > most:
                best, most = tried[1], through
        return best

    def attack_moves(self) -> list[Transition]:
        """My attack transitions, in id order (`CombatModel.attacks`: one list per net)."""
        return self._combat_model().attacks

    def unpaid(self, position: Mapping[str, float]) -> bool:
        """Whether a creature of mine stays home at `position` (attackers declared) for want of the
        mana its attack costs."""
        return any(t.generic is not None and t.generic[1].value(position) > 0
                   and all(position.get(p, 0.0) >= 1 for p, _ in t.inputs if p.startswith("bf:"))
                   and all(g.holds(position) for g in t.guards) for t in self.attack_moves())

    def attack_regardless(self, marking: Mapping[str, float], opened: Collection[str] = ()) -> dict[str, float] | None:
        """The position the opponent would block in if attacking cost nothing and no prohibition
        closed the attacks `opened` (transition ids): no position I can reach, the question of
        what the attack lacks. None when nothing attacks."""
        current = self.attack_step(marking)
        passing = self.net.transitions.get(f"pass:{self.player}:declareAttackers")
        if current is None or passing is None or current.get(phase_place(self.player, "declareAttackers"), 0.0) < 1:
            return None
        declared = False
        for t in self.attack_moves():
            for _ in range(MAX_BATCH):
                if any(current.get(p, 0.0) < w.value(current) for p, w in t.inputs) or \
                        not all(g.holds(current) or t.id in opened and g.family == "prohibition" for g in t.guards):
                    break
                made = [(p, w.value(current)) for p, w in t.outputs]
                for p, w in t.inputs:
                    current[p] = current.get(p, 0.0) - w.value(current)
                for p, amount in made:
                    current[p] = current.get(p, 0.0) + amount
                declared = True
        if not declared or not self.net.enabled(current, passing):
            return None
        current = self.net.settle(self.net.fire(current, passing))
        return current if current.get(phase_place(self.player, "declareBlockers"), 0.0) >= 1 else None

    def attack_step(self, marking: Mapping[str, float]) -> dict[str, float] | None:
        """My declare-attackers step as I get there from `marking` by passing, or `marking` itself
        once the attackers are declared (`_blocks_position`)."""
        current = self.net.resolve_held(marking) if self.net.waiting(marking) else dict(marking)
        blocks = phase_place(self.player, "declareBlockers")
        attacks = phase_place(self.player, "declareAttackers")
        for _ in range(len(BEFORE_ATTACKS) + 2):
            if self.terminal(current, horizon=False) is not None:
                return None
            if current.get(blocks, 0.0) >= 1 or current.get(attacks, 0.0) >= 1:
                return current
            step = next((s for s in BEFORE_ATTACKS if current.get(phase_place(self.player, s), 0.0) >= 1), None)
            passing = None if step is None else self.net.transitions.get(f"pass:{self.player}:{step}")
            if passing is None or not self.net.enabled(current, passing):
                return None
            current = self.net.resolve_held(self.net.fire(current, passing))
        return None

    def attack_value(self, marking: Mapping[str, float]) -> float | None:
        """The share of the defender's life, or of the poison counters it can still take, whichever is
        the larger (0 to 1), an all-out attack from `marking` takes
        whatever they block (`_blocks_position`, `least_through`). None when there is no such
        attack to read or the bound abstains. Cached per marking."""
        key = marking_key(marking)
        if key in self._attack_values:
            return self._attack_values[key]
        value: float | None = None
        position = self._blocks_position(marking)
        if position is not None:
            least = self.least_through(position)
            if least is not None:
                life = self._combat_model().left(position).life  # (poison is scaled to it)
                value = 1.0 if life <= 0 else min(1.0, max(0.0, least) / life)
        if len(self._attack_values) >= H_CACHE:
            self._attack_values.clear()
        self._attack_values[key] = value
        return value

    def _init(self, node: Node, horizon: bool) -> None:
        """A node's first numbers (`ProofTable._init`); under `GUARANTEED_DAMAGE` its proof
        number, when it is the relaxed h, is discounted by `attack_value` (never under 1)."""
        super()._init(node, horizon)
        if self.attack_order != GUARANTEED_DAMAGE or node.terminal is not None or node.imported >= 0 \
                or node.pn == 0 or node.pn == INF:
            return
        value = self.attack_value(node.marking)
        if value:
            node.pn = max(1.0, node.pn * (1.0 - value))

    # -- the replies to a proof: the strongest block declarations first

    def _strongest_answers(self, node: Node, here: Any,
                           limit: int) -> tuple[list[tuple[tuple[Step, ...], Node]], int | None]:
        """The `limit` block declarations that let the least damage through at `node` (an
        opponent's node at the declare-blockers step) that are no child of it and that the net
        does not show lost for the opponent when I only pass: (the replies to add, the rank of
        the first of them, 1 being the strongest). Each is played out on the net before it is
        offered (`_survives_combat`; under `BEST_FIRST` `_block_outcome`, and the reply is the
        one `_block_reply` makes). Asked once per node and count; nothing where the bound abstains."""
        given = self._strongest_given.get(id(node))
        if given is not None and given[0] is node and given[1] >= limit:
            return [], None
        self._strongest_given[id(node)] = (node, limit)
        sets = self.strongest_block_sets(node.marking, limit)
        if sets is None:
            return [], None
        known = {marking_key(child.marking) for _, child in node.children or [] if child.after is None}
        walk = self._best_walks.get(id(node))
        classes: set[Any] = walk.classes if walk is not None and walk.node is node else set()
        out: list[tuple[tuple[Step, ...], Node]] = []
        first: int | None = None
        for rank, (steps, child) in enumerate(sets, 1):
            key = marking_key(child)
            if key == here or key in known:
                continue  # the pass, or a child already: the proof answers it
            known.add(key)
            if self.block_order == BEST_FIRST:
                kind, end, passes = self._block_outcome(child)
                if kind in (WON, WON_UNSURE):
                    continue  # the walk credits it, or keeps the proof unverified
                reply = self._block_reply(child, kind, end, passes, classes)[0]
            else:
                if not self._survives_combat(child):
                    continue
                reply = Node(child, mine=False)
            out.append((steps, reply))
            if first is None:
                first = rank
        return out, first

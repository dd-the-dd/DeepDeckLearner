"""The agent's combat plans: who attacks and who blocks, decided once for the whole board.

The Engine asks for attackers one at a time (`declareAttacker` actions and `finishAttackers`). Scored
one creature at a time, three attackers that get through together look blocked one by one, and an
all-out attack that lets the counterattack kill us looks like three good attacks. `AttackPlanner`
plans the combat once with the combat game (`combat_game.plan_attack`: the defender's best blocks,
then the counterattack on the opponent's next turn against the creatures left home), then steers
each attacker decision of that combat to the planned set: a planned attacker first, then finish.

Blocks the same way (`BlockPlanner`): the defender's best blocks against the declared attackers,
planned at the first block decision, then each `declareBlocker` decision steered to the planned pairs.

The plan is a strong score contribution (`combat_plan`), so the existing graph still picks the
target among the planned attacker's actions (a player or a planeswalker) and explains the rest.

Not modelled here (see `combat_game`): pump spells and removal at instant speed, double blocks,
abilities other than combat keywords; several opponents (the plan is skipped there).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

from deepdeck_agent import Decision

from .combat_game import AttackChoice, Body, best_blocks, bodies, exchange, plan_attack
from .engine_targets import compatible_action
from .strategic_graph import ActionScore, ScoreContribution, StrategyPolicy

PLAN_POINTS = 2000.0
"""Above every combat heuristic of the graph, below its forced lethal (10 000)."""


@dataclass
class AttackPlan:
    key: tuple[str, int]
    """(player, turn) of the combat it was made for."""
    choice: AttackChoice
    left: Counter[Body] = field(default_factory=Counter)
    """Planned attackers not declared yet (bodies: two identical creatures are interchangeable)."""

    def reason(self) -> str:
        combat = self.choice.combat
        if not combat.attackers:
            if self.choice.riposte_lethal:
                return "Plan: stay home; no attack wins now and the counterattack would be lethal otherwise."
            return "Plan: no attack gets damage through or wins a trade against their best blocks."
        names = ", ".join(sorted(b.name for b in combat.attackers))
        if self.choice.lethal:
            return f"Plan: {names} attack for lethal ({combat.through} through their best blocks)."
        text = f"Plan: {names} attack; {combat.through} damage gets through their best blocks"
        if combat.blockers_dead or combat.attackers_dead:
            text += f", trades {combat.net:+d} in material"
        home = "the counterattack is not lethal" if not self.choice.riposte_lethal else "no safer attack exists"
        return f"{text}; {home}."


class AttackPlanner:
    """One plan per combat, kept across the attacker decisions of that combat."""

    def __init__(self) -> None:
        self.plans: dict[str, AttackPlan] = {}

    def plan(self, decision: Decision, trades: bool) -> AttackPlan | None:
        game = decision.game
        if len(game.opponents) != 1:
            return None
        key = (decision.player_id, game.turn)
        current = self.plans.get(decision.player_id)
        if current is not None and current.key == key:
            return current
        legal = {compatible_action(a).attacker_id for a in decision.actions
                 if a.kind != "finishAttackers"} - {None}
        if not legal:
            return None
        mine = [c for c in game.me.battlefield if c.is_type("Creature")]
        opponent = game.opponents[0]
        theirs = [c for c in opponent.battlefield if c.is_type("Creature")]
        choice = plan_attack(bodies(c for c in mine if c.id in legal),
                             bodies(c for c in mine if c.id not in legal and not c.tapped),
                             bodies(c for c in theirs if not c.tapped), bodies(theirs),
                             game.me.life, opponent.life, trades)
        plan = AttackPlan(key, choice, Counter(choice.combat.attackers))
        self.plans[decision.player_id] = plan
        return plan

    @staticmethod
    def steer(decision: Decision, scores: Sequence[ActionScore], plan: AttackPlan) -> list[ActionScore]:
        """Planned attackers still to declare first, finish once none is left."""
        game = decision.game

        def body(action_id: str) -> Body | None:
            action = next((a for a in decision.actions if a.id == action_id), None)
            if action is None or action.kind == "finishAttackers":
                return None
            card = game.permanent(compatible_action(action).attacker_id)
            return Body.of(card) if card is not None else None

        bodies_of = {s.action_id: body(s.action_id) for s in scores}
        pending = any(b is not None and plan.left[b] > 0 for b in bodies_of.values())
        out = []
        for score in scores:
            b = bodies_of[score.action_id]
            planned = (not pending) if b is None else plan.left[b] > 0
            raw = PLAN_POINTS if planned else -PLAN_POINTS
            addition = ScoreContribution("combat_plan", raw, 1.0, plan.reason())
            out.append(ActionScore(score.action_id, score.total + raw, (*score.contributions, addition), score.tags))
        return out

    @staticmethod
    def declared(decision: Decision, action_id: str, plan: AttackPlan) -> None:
        action = next((a for a in decision.actions if a.id == action_id), None)
        if action is None or action.kind == "finishAttackers":
            return
        card = decision.game.permanent(compatible_action(action).attacker_id)
        if card is not None and plan.left[Body.of(card)] > 0:
            plan.left[Body.of(card)] -= 1


def welcomes_trades(policy: StrategyPolicy) -> bool:
    """A policy that weighs pressure at least as much as survival takes even trades."""
    return policy.weight("combat_pressure") >= policy.weight("combat_survival")


# -- blocks -------------------------------------------------------------------------------------------


Pair = tuple[Body, Body]
"""(attacker, blocker)."""


@dataclass
class BlockPlan:
    key: tuple[str, int]
    blocks: tuple[Pair, ...]
    taken: int
    """Damage that still gets through."""
    left: Counter[Pair] = field(default_factory=Counter)

    def reason(self) -> str:
        if not self.blocks:
            return f"Plan: no block; no blocker survives or kills, and {self.taken} damage is not lethal."
        parts = []
        for attacker, blocker in self.blocks:
            attacker_dies, blocker_dies = exchange(attacker, blocker)
            outcome = ("trade" if blocker_dies else "kill it") if attacker_dies else (
                "chump to stay alive" if blocker_dies else "absorb it")
            parts.append(f"{blocker.name} blocks {attacker.name} ({outcome})")
        return f"Plan: {'; '.join(parts)}; {self.taken} damage gets through."


class BlockPlanner:
    """The defender's best blocks (`combat_game.best_blocks`), planned once per combat: blocks that
    cost nothing first (the blocker survives or kills the attacker), the most damage off, then the
    best trades; chump blocks only when the damage would be lethal."""

    def __init__(self) -> None:
        self.plans: dict[str, BlockPlan] = {}

    def plan(self, decision: Decision) -> BlockPlan | None:
        game = decision.game
        if len(game.opponents) != 1:
            return None
        key = (decision.player_id, game.turn)
        current = self.plans.get(decision.player_id)
        if current is not None and current.key == key:
            return current
        pairs = [compatible_action(a) for a in decision.actions if a.kind != "finishBlockers"]
        attackers = [c for i in dict.fromkeys(a.attacker_id for a in pairs if a.attacker_id)
                     if (c := game.permanent(i)) is not None]
        blockers = [c for i in dict.fromkeys(a.blocker_id for a in pairs if a.blocker_id)
                    if (c := game.permanent(i)) is not None]
        if not attackers or not blockers:
            return None
        combat = best_blocks([Body.of(c) for c in attackers], [Body.of(c) for c in blockers], game.me.life)
        plan = BlockPlan(key, combat.blocks, combat.through, Counter(combat.blocks))
        self.plans[decision.player_id] = plan
        return plan

    @staticmethod
    def _pair(decision: Decision, action_id: str) -> Pair | None:
        action = next((a for a in decision.actions if a.id == action_id), None)
        if action is None or action.kind == "finishBlockers":
            return None
        action = compatible_action(action)
        attacker, blocker = decision.game.permanent(action.attacker_id), decision.game.permanent(action.blocker_id)
        if attacker is None or blocker is None:
            return None
        return Body.of(attacker), Body.of(blocker)

    def steer(self, decision: Decision, scores: Sequence[ActionScore], plan: BlockPlan) -> list[ActionScore]:
        pairs = {s.action_id: self._pair(decision, s.action_id) for s in scores}
        pending = any(p is not None and plan.left[p] > 0 for p in pairs.values())
        out = []
        for score in scores:
            pair = pairs[score.action_id]
            planned = (not pending) if pair is None else plan.left[pair] > 0
            raw = PLAN_POINTS if planned else -PLAN_POINTS
            addition = ScoreContribution("combat_plan", raw, 1.0, plan.reason())
            out.append(ActionScore(score.action_id, score.total + raw, (*score.contributions, addition), score.tags))
        return out

    def declared(self, decision: Decision, action_id: str, plan: BlockPlan) -> None:
        pair = self._pair(decision, action_id)
        if pair is not None and plan.left[pair] > 0:
            plan.left[pair] -= 1

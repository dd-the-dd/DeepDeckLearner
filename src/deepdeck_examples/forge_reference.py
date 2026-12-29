from __future__ import annotations

import itertools
import json
import re
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any

from deepdeck_agent import Action, Agent, Card, Decision, DecisionResponse, DecisionResult, Game

from oracle_ai.decision_choices import PROPOSE_LOOP_SHORTCUT

from .card_sets import constraints_of, legal_set
from .cast_scorer import CAST_EQUITY_SCALE, CastScore, CastScorer
from .combat_plan import AttackPlanner, BlockPlanner, welcomes_trades
from .engine_targets import EngineDecision, compatible_decision
from .equity import (
    CAST_REDUNDANT_ROLES,
    DRAW_DISCOUNT,
    REDUNDANT_ROLES,
    DeckPlan,
    ZoneValuer,
)
from .loop_shortcut import CastPile, LoopMeter, loop_shortcut_response
from .pending_stack import until_resolved, wins_by_itself
from .repeat_guard import RepeatGuard
from .rule_language import normalize_card_roles
from .strategic_graph import (
    STRATEGY_GRAPH_IMPLEMENTATION,
    ActionScore,
    ScoreContribution,
    StrategyPolicy,
    WeightedDecisionGraph,
    analyze_deck,
    available_colors,
    block_cannot_complete,
    card_tags,
    card_type_line,
    mulligan_bottom_value,
    opening_hand_score,
    permanent_value,
    produced_colors,
    required_colors,
)

if TYPE_CHECKING:
    from .playbook.runtime import PlaybookAdvisor, PlaybookLibrary, PlaybookState, PlaybookStats


class ForgeReferenceProfile(str, Enum):
    """Clean-room policy profiles for the Forge-inspired reference agent."""

    CAUTIOUS = "cautious"
    BALANCED = "balanced"
    AGGRESSIVE = "aggressive"


@dataclass(frozen=True)
class _Profile:
    attack_margin: int
    trade_bonus: int
    instant_threshold: int


_PROFILES = {
    ForgeReferenceProfile.CAUTIOUS: _Profile(
        attack_margin=2,
        trade_bonus=-15,
        instant_threshold=145,
    ),
    ForgeReferenceProfile.BALANCED: _Profile(
        attack_margin=0,
        trade_bonus=10,
        instant_threshold=115,
    ),
    ForgeReferenceProfile.AGGRESSIVE: _Profile(
        attack_margin=-2,
        trade_bonus=35,
        instant_threshold=90,
    ),
}

_PERMANENT_TYPES = ("Artifact", "Battle", "Creature", "Enchantment", "Planeswalker")
_REMOVAL_EFFECTS = (
    "destroyPermanent",
    "exilePermanent",
    "moveToGraveyard",
    "moveToExile",
    "returnToHand",
    "dealDamage",
)
_VALUE_EFFECTS = (
    "addCounter",
    "createToken",
    "drawCards",
    "gainLife",
    "searchLibrary",
)


def _mana_value(card: Card | None) -> int:
    if card is None:
        return 0
    result = 0
    for symbol in re.findall(r"\{([^}]+)\}", card.mana_cost):
        if symbol.isdigit():
            result += int(symbol)
        elif symbol.upper() not in {"X", "Y", "Z"}:
            result += 1
    return result


def _is_permanent(card: Card | None) -> bool:
    return card is not None and any(card.is_type(card_type) for card_type in _PERMANENT_TYPES)


def _card_value(card: Card | None) -> int:
    if card is None:
        return 0
    value = 35 + 8 * _mana_value(card)
    if card.is_type("Land"):
        value = 55
    if card.is_type("Creature"):
        value += 10 * max(card.power, 0) + 6 * max(card.toughness, 0)
    if card.is_type("Planeswalker"):
        value += 35
    if card.rules_contain(*_VALUE_EFFECTS):
        value += 25
    if card.rules_contain(*_REMOVAL_EFFECTS):
        value += 30
    return value


_HELPS_PLAYER = frozenset({"gainLife", "drawCards", "drawCard", "createTokens", "investigate"})
_HURTS_PLAYER = frozenset({
    "loseLife", "dealDamage", "discard", "discardCard", "discardCards", "discardHand", "mill",
    "sacrifice", "sacrificePermanents",
})


def target_players(value: object) -> set[str]:
    """The player ids an action's decisions target (`{"player": {"playerId": ...}}`)."""
    out: set[str] = set()
    if isinstance(value, Mapping):
        for key, item in value.items():
            if key == "player" and isinstance(item, Mapping) and isinstance(item.get("playerId"), str):
                out.add(str(item["playerId"]))
            elif key != "manaPayment":
                out |= target_players(item)
    elif isinstance(value, list):
        for item in value:
            out |= target_players(item)
    return out


def _effect_helps(rules: object, targets: set[str]) -> bool | None:
    """Whether the effects on the chosen targets `targets` (their declaration ids) help the
    player chosen (True), hurt it (False), or neither or both (None): the IR effects whose
    fields name `{"kind": "chosenTarget", "id": <one of them>}`."""
    kinds: set[str] = set()

    def names_target(value: object) -> bool:
        if isinstance(value, Mapping):
            if value.get("kind") == "chosenTarget" and value.get("id") in targets:
                return True
            return any(names_target(item) for item in value.values())
        return isinstance(value, list) and any(names_target(item) for item in value)

    def walk(value: object) -> None:
        if isinstance(value, Mapping):
            kind = value.get("kind")
            if isinstance(kind, str) and (kind in _HELPS_PLAYER or kind in _HURTS_PLAYER) and \
                    any(names_target(item) for key, item in value.items() if key != "kind"):
                kinds.add(kind)
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(rules)
    helps, hurts = bool(kinds & _HELPS_PLAYER), bool(kinds & _HURTS_PLAYER)
    return None if helps == hurts else helps


def _opponent_target_value(decision: Decision, action: Action) -> int:
    opponents = {player.id for player in decision.game.opponents}
    return sum(
        _card_value(permanent)
        for permanent in decision.target_permanents(action)
        if permanent.controller in opponents
    )


def _friendly_target_value(decision: Decision, action: Action) -> int:
    return sum(
        _card_value(permanent)
        for permanent in decision.target_permanents(action)
        if permanent.controller == decision.player_id
    )


def _cost_choice_shape(value: object) -> object:
    """Keep the shape of additional-cost choices, not which cards fill them.

    Card-id lists (cards exiled for escape or delve, for example) become their
    length; mana payment details are already summarized by the payment count.
    """
    if not isinstance(value, dict):
        return value
    shape: dict[str, object] = {}
    for key, item in value.items():
        if key == "manaPayment":
            continue
        if isinstance(item, list) and all(isinstance(entry, str) for entry in item):
            shape[key] = len(item)
        else:
            shape[key] = item
    return shape


EQUITY_POINTS = 3000.0
"""Score points per unit of equity when a discard cost is priced (0.1 equity = 300 points)."""
DISCARD_FLOOR = 300.0
"""Minimum penalty for discarding a card worth more in hand: the ability alone never pays for it."""
DISCARD_GAIN_CAP = 600.0


def _chosen_instance_ids(value: object) -> list[str]:
    """Instance ids in a chosen-object value: "id", {"instanceId"}, or that under "card" or
    "permanent"."""
    items = value if isinstance(value, list) else [value]
    found: list[str] = []
    for item in items:
        if isinstance(item, str):
            found.append(item)
        elif isinstance(item, Mapping):
            inner = item.get("card", item.get("permanent", item))
            if isinstance(inner, Mapping) and isinstance(inner.get("instanceId"), str):
                found.append(str(inner["instanceId"]))
    return found


def activation_discards(decision: Decision, action: Action) -> list[Card]:
    """Cards an activated ability discards as its cost, read from the source's IR.

    A `discardCard` cost naming a chosen object (`activationCostCard0`) is
    paid with the cards the action's decisions bind to that id.
    """
    return _cost_cards(decision, action, "discardCard", "card")


def sacrificed_as_cost(decision: Decision, action: Action) -> list[Card]:
    """Permanents an activation or a cast sacrifices as its cost, read from the source's IR (a
    `sacrificePermanent` cost naming a chosen object; a source that sacrifices itself names none)."""
    return _cost_cards(decision, action, "sacrificePermanent", "permanent")


def _cost_cards(decision: Decision, action: Action, kind: str, paid: str) -> list[Card]:
    """The cards the action's decisions bind to its source's costs of `kind` (its `paid` object)."""
    source = decision.card_for(action)
    choices = action.raw.get("decisions")
    if source is None or not isinstance(choices, dict):
        return []
    rules = [rule for rule in source.rules if isinstance(rule, Mapping)]
    index = choices.get("abilityRuleIndex")
    if isinstance(index, int) and 0 <= index < len(source.rules):
        rule = source.rules[index]
        rules = [rule] if isinstance(rule, Mapping) else []
    cards: list[Card] = []
    for rule in rules:
        declaration = rule.get("declaration")
        additional = declaration.get("additionalCosts") if isinstance(declaration, Mapping) else None
        for cost in [*(rule.get("costs") or []), *(additional or [])]:
            if not isinstance(cost, Mapping) or cost.get("kind") != kind:
                continue
            chosen = cost.get(paid)
            if not isinstance(chosen, Mapping) or chosen.get("kind") != "chosenObject":
                continue
            for instance_id in _chosen_instance_ids(choices.get(str(chosen.get("id")))):
                card = decision.game.card(instance_id)
                if card is not None:
                    cards.append(card)
    return cards


def _action_by_id(decision: Decision, action_id: str) -> Action | None:
    if isinstance(decision, EngineDecision):
        return decision.action(action_id)
    return next((item for item in decision.actions if item.id == action_id), None)


class ForgeReferenceAgent(Agent):
    """A transparent, clean-room heuristic agent inspired by Forge's AI shape.

    No Forge source code is copied. DeepDeck's engine remains responsible for
    rules and legality; this agent only ranks the exact legal actions it receives.
    """

    def __init__(
        self,
        profile: ForgeReferenceProfile | str = ForgeReferenceProfile.BALANCED,
        *,
        weights: Mapping[str, float] | None = None,
        prefer_cards: Sequence[str] = (),
        avoid_cards: Sequence[str] = (),
        hold_for_interaction: Sequence[str] = (),
        strategy_graph: Mapping[str, object] | None = None,
        playbook: PlaybookLibrary | None = None,
        playbook_diagnostics: bool = False,
        cast_equity: bool = False,
        soft_counters: bool = False,
        put_back_equity: bool = False,
        combat_plan: bool = True,
        combat_race: bool = True,
    ):
        self.profile = ForgeReferenceProfile(profile)
        self._legacy_weights = dict(weights or {})
        self._strategy_graph_config = dict(strategy_graph or {})
        self._card_roles = normalize_card_roles(self._strategy_graph_config.get("cardRoles"))
        self._base_policy = StrategyPolicy.from_mapping(
            self._strategy_graph_config,
            profile=self.profile.value,
            legacy_weights=self._legacy_weights,
        )
        self._policies_by_player_id: dict[str, StrategyPolicy] = {}
        self._creature_types_by_player_id: dict[str, Counter[str]] = {}
        self._plans_by_player_id: dict[str, DeckPlan] = {}
        self._prefer_cards = {name.casefold() for name in prefer_cards}
        self._avoid_cards = {name.casefold() for name in avoid_cards}
        self._hold_for_interaction = {name.casefold() for name in hold_for_interaction}
        self.last_decision_explanation: dict[str, object] | None = None
        # Drops actions that only bring the game back to a state already met.
        self._repeat_guard = RepeatGuard()
        # What one cycle of a loop brings: how many cycles win, or are affordable.
        self._loop_meter = LoopMeter()
        self._cast_pile = CastPile()
        # The matchup playbook (`deepdeck_examples.playbook`): None plays the reference alone.
        self._playbook: PlaybookLibrary | None = None
        self._playbook_states: dict[str, PlaybookState] = {}
        self._playbook_diagnostics = playbook_diagnostics
        self._diagnostic_seconds = 0.0
        # Playbook v2: score priority casts in equity (`cast_scorer.py`); off by default.
        self._cast_equity = cast_equity
        # Science journal E1 (`docs/science-journal.md`): hold a soft counter the opponent can pay.
        self._soft_counters = soft_counters
        # Science journal E2: Brainstorm-like "put cards from hand on top" ranked in equity.
        self._put_back_equity = put_back_equity
        # Attack plan from the combat game (`combat_plan.py`): who attacks, decided once per combat.
        self._attack_planner = AttackPlanner(combat_race) if combat_plan else None
        self._block_planner = BlockPlanner(combat_race) if combat_plan else None
        self.playbook_stats: PlaybookStats | None = None
        if playbook is not None:
            self.attach_playbook(playbook)

    def enable_cast_equity(self) -> None:
        """Score priority casts in equity (`cast_scorer.py`): the "Playbook v2" variant."""
        self._cast_equity = True

    def attach_playbook(self, library: PlaybookLibrary) -> None:
        """Steer this agent with compiled matchup playbooks (see `deepdeck_examples.playbook`)."""
        from .playbook.runtime import PlaybookStats

        self._playbook = library
        self.playbook_stats = PlaybookStats()

    async def on_game_start(self, game: Game, known_deck: list[dict[str, object]]) -> None:
        policy = self._base_policy
        if known_deck:
            analysis = analyze_deck(known_deck, policy.patterns)
            policy = policy.with_detected_mix(analysis.archetype_mix)
        self._policies_by_player_id[game.player_id] = policy
        self._creature_types_by_player_id[game.player_id] = deck_creature_types(known_deck)
        self._plans_by_player_id[game.player_id] = DeckPlan.from_known_deck(
            known_deck, policy.patterns
        )
        if self._playbook is not None and self.playbook_stats is not None:
            state = self._playbook.start(known_deck)
            if state is not None:
                self._playbook_states[game.player_id] = state
                self.playbook_stats.counters["games.withPlaybook"] += 1
            else:
                self.playbook_stats.counters["games.withoutPlaybook"] += 1

    async def on_observation(self, game: Game) -> None:
        await super().on_observation(game)
        state = self._playbook_states.get(game.player_id)
        if state is not None:
            state.observe(game)

    def _base_policy_for(self, decision: Decision) -> StrategyPolicy:
        return self._policies_by_player_id.get(decision.player_id, self._base_policy)

    def _policy_for(self, decision: Decision) -> StrategyPolicy:
        base = self._base_policy_for(decision)
        state = self._playbook_states.get(decision.player_id)
        return base if state is None else state.policy(base)

    def _advisor(self, decision: Decision) -> PlaybookAdvisor | None:
        state = self._playbook_states.get(decision.player_id)
        if state is None:
            return None
        from .playbook.runtime import PlaybookAdvisor

        return PlaybookAdvisor(state, decision.game)

    def _note_override(self, lever: str, decision: Decision, advisor: PlaybookAdvisor | None,
                       detail: Mapping[str, Any]) -> None:
        if self.playbook_stats is None:
            return
        self.playbook_stats.counters[f"override.{lever}"] += 1
        state = self._playbook_states.get(decision.player_id)
        view = advisor.view if advisor is not None else None
        self.playbook_stats.record({
            "lever": lever, "kind": decision.kind, "turn": decision.game.turn, **detail,
            "stats": state.stats.snapshot(view) if state is not None else {},
        })

    def _valuer(self, decision: Decision) -> ZoneValuer:
        return ZoneValuer(
            decision.game,
            self._plans_by_player_id.get(decision.player_id),
            self._policy_for(decision).patterns,
            self._card_roles,
            CAST_REDUNDANT_ROLES if self._cast_equity else REDUNDANT_ROLES,
        )

    async def make_decision(self, decision: Decision) -> DecisionResponse:
        if self.playbook_stats is None:
            return await self._make_decision(decision)
        started = time.perf_counter()
        diagnostics = self._diagnostic_seconds
        try:
            return await self._make_decision(decision)
        finally:
            elapsed = time.perf_counter() - started - (self._diagnostic_seconds - diagnostics)
            self.playbook_stats.decisions += 1
            self.playbook_stats.decision_seconds += elapsed
            self.playbook_stats.diagnostic_seconds = self._diagnostic_seconds

    async def _make_decision(self, decision: Decision) -> DecisionResponse:
        # Every decision records its own explanation; never leave the previous one.
        self.last_decision_explanation = None
        self._loop_meter.observe(decision)
        self._cast_pile.observe(decision)
        loop_answer = loop_shortcut_response(decision, self._loop_meter, self._cast_pile)
        if loop_answer is not None:
            # The Engine found a repeating loop: shortcut it with the count that wins (the
            # maximum when unknown), or accept the opponent's count with every breakpoint.
            self.last_decision_explanation = {
                "kind": decision.kind,
                "choice": loop_answer.action_id,
                "reason": "Shortcut the loop the Engine detected.",
            }
            return loop_answer
        return await super().make_decision(compatible_decision(decision))

    @staticmethod
    def _mulligan_count(decision: Decision) -> int:
        try:
            return max(0, int(decision.request_id.rsplit(":", 1)[-1]))
        except ValueError:
            return 0

    async def choose_mulligan(self, decision: Decision) -> DecisionResult:
        mulligans_taken = self._mulligan_count(decision)
        state = self._playbook_states.get(decision.player_id)
        if state is not None and mulligans_taken == 0:
            state.new_game(decision.game)
        policy = self._policy_for(decision)
        advisor = self._advisor(decision)
        free_mulligans = (
            1
            if str(decision.game.raw.get("gameMode", "")).casefold()
            in {"commander", "duelcommander"}
            else 0
        )
        score, contributions = opening_hand_score(
            decision.game.me.hand,
            policy,
            advisor=advisor,
            mulligans_taken=mulligans_taken,
        )
        graph = WeightedDecisionGraph(policy)
        custom: list[ScoreContribution] = []
        for action in decision.actions:
            if action.kind in {"keepHand", "takeMulligan"}:
                direction = 1 if action.kind == "keepHand" else -1
                custom.extend(
                    ScoreContribution(c.node, direction * c.raw, c.weight, c.reason)
                    for c in graph.custom_contributions(decision, action, contributions)
                )
        score += sum(c.score for c in custom)
        contributions = (*contributions, *custom)
        paid_mulligans = max(0, mulligans_taken - free_mulligans)
        threshold = max(8.0, 45.0 - 18.0 * paid_mulligans)
        # A four-card hand can still execute a coherent plan. Going lower is
        # almost never worth another attempt and made linear decks over-mulligan.
        keep = paid_mulligans >= 3 or score >= threshold
        preferred = "keepHand" if keep else "takeMulligan"
        playbook_vote = sum(c.score for c in contributions if c.reason.startswith("Playbook:"))
        if playbook_vote and (paid_mulligans >= 3 or score - playbook_vote >= threshold) != keep:
            self._note_override("mulligan", decision, advisor, {
                "choice": preferred, "vote": round(playbook_vote, 2),
                "hand": [card.name for card in decision.game.me.hand]})
        self.last_decision_explanation = {
            "modelVersion": policy.version,
            "kind": "mulligan",
            "score": round(score, 3),
            "threshold": threshold,
            "choice": preferred,
            "contributions": [
                {
                    "node": item.node,
                    "score": round(item.score, 3),
                    "reason": item.reason,
                }
                for item in contributions
            ],
        }
        return decision.first(preferred) or self._safe_default(decision)

    async def choose_mulligan_bottom(self, decision: Decision) -> DecisionResult:
        policy = self._policy_for(decision)
        candidates = decision.actions_of("bottomCard")
        if not candidates:
            return self._safe_default(decision)
        graph = WeightedDecisionGraph(policy)
        advisor = self._advisor(decision)
        ranked = [
            (
                mulligan_bottom_value(card, decision.game.me.hand, policy, advisor)
                if (card := decision.card_for(action)) is not None
                else 0.0,
                action,
            )
            for action in candidates
        ]
        ranked = [
            (value - sum(c.score for c in graph.custom_contributions(decision, action)), action)
            for value, action in ranked
        ]
        value, selected = min(ranked, key=lambda item: (item[0], item[1].id))
        if advisor is not None and advisor.used and self._playbook_diagnostics:
            started = time.perf_counter()
            base = self._base_policy_for(decision)
            reference = min(
                (
                    (
                        mulligan_bottom_value(card, decision.game.me.hand, base)
                        if (card := decision.card_for(action)) is not None
                        else 0.0,
                        action.id,
                    )
                    for action in candidates
                ),
            )[1]
            self._diagnostic_seconds += time.perf_counter() - started
            if reference != selected.id:
                self._note_override("bottom", decision, advisor, {"choice": selected.id})
        self.last_decision_explanation = {
            "modelVersion": policy.version,
            "kind": "mulliganBottom",
            "choice": selected.id,
            "keepValue": round(value, 3),
            "contributions": [
                {"node": c.node, "score": round(c.score, 3), "reason": c.reason}
                for c in graph.custom_contributions(decision, selected)
            ],
        }
        return selected

    def _apply_preferences(self, decision: Decision, score: ActionScore) -> ActionScore:
        policy = self._policy_for(decision)
        action = _action_by_id(decision, score.action_id)
        source = decision.card_for(action) if action is not None else None
        if source is None:
            return score
        name = source.name.casefold()
        additions: list[ScoreContribution] = []
        if name in self._prefer_cards:
            additions.append(ScoreContribution("card_value", 90, 1.0, "User-preferred card."))
        if name in self._avoid_cards:
            additions.append(ScoreContribution("card_value", -130, 1.0, "User-avoided card."))
        if decision.game.is_my_turn and name in self._hold_for_interaction:
            additions.append(
                ScoreContribution(
                    "timing_patience",
                    -105,
                    policy.weight("timing_patience"),
                    "User asked to hold this card for interaction.",
                )
            )
        if not additions:
            return score
        return ActionScore(
            score.action_id,
            score.total + sum(item.score for item in additions),
            (*score.contributions, *additions),
            score.tags,
        )

    @staticmethod
    def _payment_cost(decision: Decision, action: Action) -> float:
        cost = 0.0
        for instance_id in set(action.payment_sources):
            source = decision.game.permanent(instance_id)
            if source is None:
                continue
            tags = card_tags(source)
            cost += permanent_value(source)
            cost += 4.0 * len(available_colors(source))
            if tags & {"interaction", "combo_enabler", "alternate_clock", "card_draw"}:
                cost += 24.0
        return cost

    @classmethod
    def _strategic_actions(cls, decision: Decision) -> list[Action]:
        actions = decision.actions
        if len(actions) <= 256:
            return actions
        # The Engine can expose thousands of payment-source permutations for one
        # spell/target/mode, and as many choices of cards to exile for escape or
        # delve costs. This model values neither individual mana sources nor
        # individual exiled cards yet, so score one stable representative per
        # semantic action, mana count and exiled-card count.
        representatives: dict[str, tuple[tuple[float, str], Action]] = {}
        payment_costs: dict[frozenset[str], float] = {}
        for action in actions:
            semantic = {
                key: value
                for key, value in action.raw.items()
                if key not in {"id", "label", "paymentSources", "decisions"}
            }
            semantic["paymentCount"] = len(set(action.payment_sources))
            semantic["costChoices"] = _cost_choice_shape(action.raw.get("decisions"))
            key = json.dumps(semantic, sort_keys=True, separators=(",", ":"))
            sources = frozenset(action.payment_sources)
            if sources not in payment_costs:
                payment_costs[sources] = cls._payment_cost(decision, action)
            rank = (payment_costs[sources], action.id)
            current = representatives.get(key)
            if current is None or rank < current[0]:
                representatives[key] = (rank, action)
        return [action for _, action in representatives.values()]

    def _choose_scored(
        self, decision: Decision, scores: Sequence[ActionScore], *, kind: str
    ) -> Action:
        policy = self._policy_for(decision)
        selected = WeightedDecisionGraph(policy).choose(decision, scores)
        ordered = sorted(scores, key=lambda value: (value.total, value.action_id), reverse=True)
        self.last_decision_explanation = {
            "modelVersion": policy.version,
            "kind": kind,
            "implementationRevision": STRATEGY_GRAPH_IMPLEMENTATION,
            "selected": selected.explanation(),
            "alternatives": [item.explanation() for item in ordered if item != selected][:3],
            "archetypeMix": dict(policy.archetype_mix),
            "temperature": policy.temperature,
        }
        action = _action_by_id(decision, selected.action_id)
        if action is None:
            raise LookupError(f"selected action {selected.action_id!r} is not legal")
        return action

    def _apply_paid_cards(
        self, decision: Decision, score: ActionScore, valuer: ZoneValuer | None
    ) -> ActionScore:
        """Price the cards an action pays as its cost: those it discards, those it sacrifices."""
        return self._apply_sacrifice_cost(
            decision, self._apply_discard_cost(decision, score, valuer), valuer
        )

    def _apply_sacrifice_cost(
        self, decision: Decision, score: ActionScore, valuer: ZoneValuer | None
    ) -> ActionScore:
        """Price the permanents an action sacrifices as its cost, as `_apply_discard_cost` does a
        discard: by what our plan loses without them (`ZoneValuer.sacrifice_cost`), so two offers
        that differ only in the sacrifice are told apart. A cast has no floor to pay: what it does
        is scored with it."""
        action = _action_by_id(decision, score.action_id)
        if valuer is None or action is None or action.kind not in {"activateAbility", "castSpell"}:
            return score
        paid = sacrificed_as_cost(decision, action)
        if not paid:
            return score
        cost = sum(valuer.sacrifice_cost(card) for card in paid)
        if cost > 0:
            floor = DISCARD_FLOOR if action.kind == "activateAbility" else 0.0
            raw = -(floor + EQUITY_POINTS * cost)
            reason = "The sacrifice costs what our plan loses without the permanent."
        else:
            raw = min(DISCARD_GAIN_CAP, EQUITY_POINTS * -cost)
            reason = "The sacrifice puts a card where it is worth more (graveyard)."
        addition = ScoreContribution("resource_preservation", raw, 1.0, reason)
        return ActionScore(
            score.action_id,
            score.total + addition.score,
            (*score.contributions, addition),
            score.tags,
        )

    def _apply_discard_cost(
        self, decision: Decision, score: ActionScore, valuer: ZoneValuer | None
    ) -> ActionScore:
        """Price the cards an activation discards as its cost, in equity.

        The graph scores an activation from its source card, so a discard
        outlet (Putrid Imp) looked as good with any card and repeated until
        the hand was empty. A cost card worth more in the graveyard (a
        reanimation target) is a gain; any other card must not be thrown
        away for the ability alone.
        """
        action = _action_by_id(decision, score.action_id)
        if valuer is None or action is None or action.kind != "activateAbility":
            return score
        discarded = activation_discards(decision, action)
        if not discarded:
            return score
        cost = sum(valuer.discard_cost(card) for card in discarded)
        if cost > 0:
            raw = -(DISCARD_FLOOR + EQUITY_POINTS * cost)
            reason = "The discard cost throws away cards worth more in hand than in the graveyard."
        else:
            raw = min(DISCARD_GAIN_CAP, EQUITY_POINTS * -cost)
            reason = "The discard cost puts a card where it is worth more (graveyard)."
        addition = ScoreContribution("resource_preservation", raw, 1.0, reason)
        return ActionScore(
            score.action_id,
            score.total + addition.score,
            (*score.contributions, addition),
            score.tags,
        )

    async def choose_priority(self, decision: Decision) -> DecisionResult:
        waits = wins_by_itself(decision.game.raw, decision.player_id)
        passing = until_resolved(decision) if waits is not None else None
        if passing is not None:
            # Passing is not doing nothing: what waits on the stack wins as it resolves.
            self.last_decision_explanation = {
                "kind": decision.kind,
                "choice": passing.label,
                "reason": f"The stack wins once {waits} of its objects resolve.",
            }
            return decision.choose(passing)
        advisor = self._advisor(decision)
        graph = WeightedDecisionGraph(
            self._policy_for(decision), advisor, soft_counters=self._soft_counters
        )
        # A shortcut `loop_shortcut_response` did not propose is no move to score.
        offered = [
            action
            for action in self._strategic_actions(decision)
            if action.kind != PROPOSE_LOOP_SHORTCUT
        ]
        if ruinous := self._loop_meter.too_long(decision):
            offered = [a for a in offered if a.label not in ruinous] or offered
        actions = self._cast_pile.choices(decision) or self._repeat_guard.allowed(
            decision, offered, one_at_a_time=self._cast_pile.one_at_a_time(decision)
        )
        valuer = (
            self._valuer(decision)
            if self._cast_equity or any(action.kind == "activateAbility" for action in actions)
            else None
        )
        # Opt-in (Playbook v2): every cast, the land drop and passing scored in equity.
        scorer = CastScorer(decision, valuer) if self._cast_equity and valuer else None
        cast_scores = [
            cast for cast in (scorer.score(action) for action in actions) if cast is not None
        ] if scorer is not None else []
        casts = {cast.action_id: cast for cast in cast_scores}

        def with_casts(score: ActionScore) -> ActionScore:
            cast = casts.get(score.action_id)
            return _with_cast_equity(score, cast) if cast is not None else score

        scores = [
            with_casts(
                self._apply_paid_cards(
                    decision,
                    self._apply_preferences(decision, graph.score_priority(decision, action)),
                    valuer,
                )
            )
            for action in actions
        ]
        if not scores:
            return self._safe_default(decision)
        selected = self._choose_scored(decision, scores, kind="priority")
        self._repeat_guard.record(decision, selected)
        self._cast_pile.record(decision, selected)
        if cast_scores and valuer is not None and self.last_decision_explanation is not None:
            # Same unit as surveil and blocks: each cast, the land drop and passing.
            self.last_decision_explanation["valueModel"] = "equity/v1"
            self.last_decision_explanation["appliedCardRoles"] = sorted(valuer.applied_roles)
            self.last_decision_explanation["castEquity"] = [
                {**cast.explanation(), "selected": cast.action_id == selected.id}
                for cast in sorted(cast_scores, key=lambda c: c.equity, reverse=True)[:8]
            ]
        if advisor is not None and self._playbook_diagnostics:
            # What the reference alone would play, timed apart from the decision.
            started = time.perf_counter()
            reference_graph = WeightedDecisionGraph(self._base_policy_for(decision))
            reference = reference_graph.choose(decision, [
                with_casts(
                    self._apply_paid_cards(
                        decision,
                        self._apply_preferences(
                            decision, reference_graph.score_priority(decision, action)
                        ),
                        valuer,
                    )
                )
                for action in actions
            ])
            self._diagnostic_seconds += time.perf_counter() - started
            if reference.action_id != selected.id:
                from .playbook.runtime import lever_of

                self._note_override(f"priority.{lever_of(advisor.used)}", decision, advisor, {
                    "choice": selected.label or selected.id, "reference": reference.action_id,
                    "levers": dict(advisor.used)})
        return selected

    async def choose_attackers(self, decision: Decision) -> DecisionResult:
        graph = WeightedDecisionGraph(self._policy_for(decision))
        scores = [graph.score_attack(decision, action) for action in decision.actions]
        if not scores:
            return self._safe_default(decision)
        planner = self._attack_planner
        plan = planner.plan(decision, welcomes_trades(graph.policy)) if planner is not None else None
        if planner is None or plan is None:
            return self._choose_scored(decision, scores, kind="attackers")
        selected = self._choose_scored(decision, planner.steer(decision, scores, plan), kind="attackers")
        planner.declared(decision, selected.id, plan)
        return selected

    async def choose_blockers(self, decision: Decision) -> DecisionResult:
        graph = WeightedDecisionGraph(self._policy_for(decision))
        # A block on a menace attacker that can never get its second blocker
        # leaves the declaration unable to end (CR 509.1b-c): never offer it.
        scores = [
            graph.score_block(decision, action)
            for action in decision.actions
            if not block_cannot_complete(decision, action)
        ]
        if not scores:
            return self._safe_default(decision)
        planner = self._block_planner
        plan = planner.plan(decision) if planner is not None else None
        if planner is None or plan is None:
            return self._choose_scored(decision, scores, kind="blockers")
        selected = self._choose_scored(decision, planner.steer(decision, scores, plan), kind="blockers")
        planner.declared(decision, selected.id, plan)
        return selected

    async def choose_replacement(self, decision: Decision) -> DecisionResult:
        return self._choose_option(decision) or self._safe_default(decision)

    async def choose_resolution(self, decision: Decision) -> DecisionResult:
        choice = decision.choice or {}
        choice_kind = choice.get("kind")
        if choice_kind == "optionSelection" and (advisor := self._advisor(decision)) is not None:
            settled = advisor.choose_option(decision)
            if settled is not None:
                action, values = settled
                self.last_decision_explanation = {
                    "kind": decision.kind, "choice": action.id, "lever": "playbook.choices",
                    "expectedCards": {k: round(v, 3) for k, v in values.items()},
                    "reason": "The option bringing the most cards from our library composition.",
                }
                reference = self._choose_option(decision) or self._safe_default(decision)
                reference_id = getattr(reference, "id", getattr(reference, "action_id", None))
                if reference_id != action.id:
                    self._note_override("choices", decision, advisor, {
                        "choice": action.label or action.id,
                        "expectedCards": {k: round(v, 3) for k, v in values.items()}})
                return action
        if choice_kind not in {"cardSelection", "cardOrder"}:
            option = self._choose_option(decision)
            if option is not None:
                return option
            return await super().choose_resolution(decision)
        raw_ids = choice.get(
            "candidateCardInstanceIds" if choice_kind == "cardSelection" else "cardInstanceIds",
            [],
        )
        candidate_ids = [str(value) for value in raw_ids] if isinstance(raw_ids, list) else []
        cards = [
            (instance_id, card)
            for instance_id in candidate_ids
            if (card := decision.game.card(instance_id)) is not None
        ]
        if len(cards) != len(candidate_ids):
            return self._choose_unseen_cards(decision, choice, candidate_ids)
        if choice_kind == "cardSelection" and str(choice.get("decisionId", "")).startswith(
            "castingTargets:"
        ):
            return self._choose_casting_targets(decision, choice, cards)
        policy = self._policy_for(decision)
        ranked = sorted(
            cards,
            key=lambda item: (
                mulligan_bottom_value(item[1], decision.game.me.hand, policy),
                item[0],
            ),
        )
        # (The stated constraints carry card names: they say nothing about where the cards go.)
        asked = {key: value for key, value in choice.items() if key != "setConstraints"}
        context = f"{decision.request_id} {asked}".casefold()
        preferred: list[str] = []  # every card, best first, when the best ones cannot go together
        valuer: ZoneValuer | None = None
        if choice_kind == "cardSelection" and (
            "delvecards" in context or "escapeexilecards" in context
        ):
            # Paying delve or escape exiles graveyard cards: hand value says
            # nothing here. Keep cards that still work from the graveyard and
            # exile instants and sorceries first (delve payoffs count them).
            count = max(0, int(choice.get("minimum", 0)))
            exiled = sorted(cards, key=lambda item: (graveyard_keep_value(item[1]), item[0]))
            selected = _with_types([i for i, _ in exiled], dict(cards), count, _exiled_types(decision))
        elif choice_kind == "cardOrder" and _all_on_top_of_our_library(decision, cards):
            # Reordering the top of our library (Ponder): the first card
            # chosen is drawn first, so order by the equity of drawing each.
            valuer = zones = self._valuer(decision)
            by_draw = sorted(cards, key=lambda item: (-zones.on_top(item[1]), item[0]))
            selected = [instance_id for instance_id, _ in by_draw]
        elif choice_kind == "cardOrder":
            selected = [instance_id for instance_id, _ in reversed(ranked)]
        elif (
            self._put_back_equity
            and choice_kind == "cardSelection"
            and _puts_hand_on_library_top(decision, choice)
        ):
            # Brainstorm: the cards chosen go from our hand back on top of our library, to be
            # drawn again unless a shuffle sends them away. Put back the cards worth least in
            # hand; a card that can shuffle our library (a fetchland, read from the IR) turns
            # what goes back into fresh draws, so it is worth keeping.
            count = max(0, int(choice.get("minimum", 0)))
            valuer = zones = self._valuer(decision)
            fresh = zones.mean_draw()

            def keep_value(card: Card) -> float:
                return zones.in_hand(card) + (fresh if _shuffles_our_library(card) else 0.0)

            cheapest = sorted(cards, key=lambda item: (keep_value(item[1]), item[0]))
            selected = [instance_id for instance_id, _ in cheapest[:count]]
        elif choice_kind == "cardSelection" and (
            "scrybottomcards" in context or "surveilgraveyardcards" in context
        ):
            # Scry and surveil compare zones in equity: keep a card on top when
            # it beats a random draw; surveil it away when its graveyard value
            # plus a fresh draw beats drawing it (Reanimator bins its targets,
            # Delver keeps the instant that transforms it).
            minimum = max(0, int(choice.get("minimum", 0)))
            maximum = max(minimum, int(choice.get("maximum", len(cards))))
            valuer = zones = self._valuer(decision)
            by_top = sorted(cards, key=lambda item: (zones.on_top(item[1]), item[0]))
            if "scrybottomcards" in context:
                unwanted = [item for item in by_top if not zones.keep_on_top(item[1])]
            else:
                unwanted = [item for item in by_top if zones.bin_with_surveil(item[1])]
            rest = [item for item in by_top if item not in unwanted]
            count = min(maximum, max(minimum, len(unwanted)))
            selected = [instance_id for instance_id, _ in [*unwanted, *rest][:count]]
        elif (
            choice_kind == "cardSelection"
            and (destination := _selection_destination(decision, choice)) is not None
            and destination[0] == "hand"
        ):
            # A selection into hand (Atraxa, one card per type), read from the
            # IR: take the cards whose hand value beats where the rest go (the
            # graveyard when the ability bins them), so a Sneak Attack deck
            # takes the fatty it can put in play while a Reanimator leaves its
            # target in the graveyard.
            minimum = max(0, int(choice.get("minimum", 0)))
            maximum = max(minimum, int(choice.get("maximum", len(cards))))
            valuer = zones = self._valuer(decision)
            rest_in_graveyard = destination[1]

            def gain(card: Card) -> float:
                return zones.in_hand(card) - (
                    zones.in_graveyard(card) if rest_in_graveyard else 0.0
                )

            best = sorted(cards, key=lambda item: (-gain(item[1]), item[0]))
            preferred = [i for i, _ in best]
            wanted = sum(gain(c) > 0 for _, c in best)
            selected = [i for i, _ in best[: min(maximum, max(minimum, wanted))]]
        elif choice_kind == "cardSelection" and _imprints_for_linked_colors(decision, cards):
            # Imprint for mana (Chrome Mox, read from the IR: the resolving
            # source adds `one mana of any of the exiled card's colors`). The
            # exiled card is a cost: give up the least valuable card, first
            # one whose color the rest of the hand needs and our permanents
            # cannot make yet.
            minimum = max(0, int(choice.get("minimum", 0)))
            maximum = max(minimum, int(choice.get("maximum", len(cards))))
            order = {instance_id: index for index, (instance_id, _) in enumerate(ranked)}
            cheapest = sorted(
                cards,
                key=lambda item: (
                    not (required_colors(item[1]) & _missing_colors(decision, item[0])),
                    order[item[0]],
                    item[0],
                ),
            )
            selected = [instance_id for instance_id, _ in cheapest[: min(maximum, max(minimum, 1))]]
        elif choice_kind == "cardSelection" and "searchedcards" in context:
            # A search takes the cards worth the most in hand right now.
            minimum = max(0, int(choice.get("minimum", 0)))
            maximum = max(minimum, int(choice.get("maximum", len(cards))))
            valuer = zones = self._valuer(decision)
            best = sorted(cards, key=lambda item: (-zones.in_hand(item[1]), item[0]))
            preferred = [i for i, _ in best]
            if maximum > 1 and not constraints_of(choice) and _names_must_differ(decision, choice, minimum):
                best = list({item[1].name: item for item in reversed(best)}.values())[::-1]
            selected = [instance_id for instance_id, _ in best[: min(maximum, len(best))]]
        else:
            minimum = max(0, int(choice.get("minimum", 0)))
            maximum = max(minimum, int(choice.get("maximum", len(ranked))))
            low_value_destination = any(marker in context for marker in LOSING_DESTINATIONS)
            if "surveilmove" in context and policy.archetype_mix.get("combo", 0.0) > 0.35:
                graveyard_plan = [
                    item
                    for item in reversed(ranked)
                    if "combo_payoff" in card_tags(item[1], policy.patterns)
                ]
                remainder = [item for item in ranked if item not in graveyard_plan]
                ordered = [*graveyard_plan, *remainder]
                count = min(maximum, max(minimum, len(graveyard_plan)))
            else:
                ordered = ranked if low_value_destination else list(reversed(ranked))
                count = minimum if low_value_destination else maximum
            selected = [instance_id for instance_id, _ in ordered[:count]]
            preferred = [instance_id for instance_id, _ in ordered]
        if choice_kind == "cardSelection":
            selected = legal_set(choice, selected, preferred or [i for i, _ in cards])
        self.last_decision_explanation = {
            "modelVersion": policy.version,
            "kind": "resolutionChoice",
            "choice": choice_kind,
            "selectedCardIds": selected,
            "selectionContext": decision.request_id,
        }
        if valuer is not None:
            self.last_decision_explanation["valueModel"] = "equity/v1"
            self.last_decision_explanation["appliedCardRoles"] = sorted(valuer.applied_roles)
            # Replays hide the library from spectators: keep the names and
            # zone values here so a later review can see why each card moved.
            self.last_decision_explanation["candidates"] = [
                {
                    "name": card.name,
                    "selected": instance_id in selected,
                    "hand": round(valuer.in_hand(card), 3),
                    "top": round(valuer.on_top(card), 3),
                    "graveyard": round(valuer.in_graveyard(card), 3),
                }
                for instance_id, card in cards[:12]
            ]
            self.last_decision_explanation["meanDraw"] = round(valuer.mean_draw(), 3)
        return decision.choose_cards(*selected)

    def _choose_unseen_cards(
        self, decision: Decision, choice: Mapping[str, Any], candidate_ids: list[str]
    ) -> DecisionResult:
        """Answer a selection whose candidates the observation does not show.

        The SDK default takes the minimum, which made every fetchland search
        and tutor find nothing when the Engine hid the library. Take as many
        as allowed unless the selection sends cards somewhere we lose them.
        """
        if choice.get("kind") == "cardOrder":
            return decision.choose_cards(*candidate_ids)
        minimum = max(0, int(choice.get("minimum", 0)))
        maximum = max(minimum, int(choice.get("maximum", len(candidate_ids))))
        context = f"{decision.request_id} {choice.get('decisionId', '')}".casefold()
        losing = any(marker in context for marker in LOSING_DESTINATIONS)
        count = minimum if losing else min(maximum, len(candidate_ids))
        selected = legal_set(choice, candidate_ids[:count], candidate_ids)
        self.last_decision_explanation = {
            "kind": "resolutionChoice",
            "choice": "unseenCardSelection",
            "selectedCardIds": selected,
            "selectionContext": decision.request_id,
        }
        return decision.choose_cards(*selected)

    def _choose_option(self, decision: Decision) -> Action | None:
        """Pick among named options: payments, "may" effects, shuffles, types."""
        actions = decision.actions
        if len(actions) < 2:
            return None
        typed = [
            action
            for action in actions
            if isinstance(action.raw.get("decisions"), dict)
            and "chosenCreatureType" in action.raw["decisions"]
        ]
        if typed:
            return self._choose_creature_type(decision, typed)
        decline = decision.first("declinePayment")
        payments = [
            action
            for action in actions
            if action.kind != "declinePayment" and action.label.casefold().startswith("pay ")
        ]
        if decline is not None and payments:
            payment = payments[0]
            if "life" in payment.label.casefold() and decision.game.me.life <= 5:
                return self._explain_option(decision, decline, "Too little life to pay.")
            return self._explain_option(
                decision, payment, "Pay the optional cost rather than lose the effect."
            )
        labels = {_option_label(action): action for action in actions}
        if "shuffle the library" in labels and "keep the current order" in labels:
            shuffle = self._should_shuffle_library(decision)
            return self._explain_option(
                decision,
                labels["shuffle the library" if shuffle else "keep the current order"],
                "The known top cards draw worse than random ones."
                if shuffle
                else "Keep the known top cards: they beat random draws.",
            )
        if "perform the optional effects" in labels and "decline" in labels:
            return self._explain_option(
                decision,
                labels["perform the optional effects"],
                "Optional effects of our own spells help us.",
            )
        room = self._choose_dungeon_room(decision, labels)
        if room is not None:
            return room
        return self._choose_target_player(decision)

    def _choose_dungeon_room(self, decision: Decision, labels: Mapping[str, Action]) -> Action | None:
        """The next room of a dungeon: the way whose rooms, down to the last, are worth the most
        to us (Dark Pool, which drains, over Storeroom's counter)."""
        rooms = {
            str(rule.get("room")).casefold(): rule
            for piece in decision.game.raw.get("gamePieces") or []
            if isinstance(piece, Mapping)
            for rule in piece.get("rules") or []
            if isinstance(rule, Mapping) and rule.get("kind") == "dungeonRoom"
        }
        if len(labels) < 2 or not all(label in rooms for label in labels):
            return None

        def way(name: str, before: frozenset[str] = frozenset()) -> tuple[float, list[str]]:
            rule = rooms.get(name)
            if rule is None or name in before:
                return 0.0, []
            onward = [way(str(n).casefold(), before | {name}) for n in rule.get("nextRooms") or []]
            value, path = max(onward, key=lambda w: w[0], default=(0.0, []))
            return _room_worth(rule) + value, [str(rule.get("room")), *path]

        best = max(labels, key=lambda name: way(name)[0])
        return self._explain_option(
            decision, labels[best], "The dungeon's best way: " + ", ".join(way(best)[1]) + "."
        )

    def _choose_target_player(self, decision: Decision) -> Action | None:
        """A target player chosen for our own effect (a trigger's "target player loses 1 life"):
        the opponent, unless every effect on that player helps it (gains life, draws), read
        from the source card's rules."""
        players = [(action, target_players(action.raw.get("decisions"))) for action in decision.actions]
        if not players or any(len(chosen) != 1 for _, chosen in players):
            return None
        keys = {
            key
            for action, _ in players
            for key, value in (action.raw.get("decisions") or {}).items()
            if key != "manaPayment" and target_players(value)
        }
        source = decision.raw.get("sourceCard") or {}
        rules = (source.get("definition") or source).get("rules") if isinstance(source, Mapping) else None
        helps = _effect_helps(rules, keys)
        if helps is None:
            return None
        mine = [action for action, chosen in players if decision.player_id in chosen]
        theirs = [action for action, chosen in players if decision.player_id not in chosen]
        chosen_side = mine if helps else theirs
        if not chosen_side or not (mine and theirs):
            return None
        return self._explain_option(
            decision,
            chosen_side[0],
            "The effect helps the player it targets: aim it at us."
            if helps
            else "The effect hurts the player it targets: aim it at the opponent.",
        )

    def _explain_option(self, decision: Decision, action: Action, reason: str) -> Action:
        self.last_decision_explanation = {
            "modelVersion": self._policy_for(decision).version,
            "kind": decision.kind,
            "choice": action.id,
            "reason": reason,
        }
        return action

    def _choose_creature_type(self, decision: Decision, typed: list[Action]) -> Action:
        counts = Counter(self._creature_types_by_player_id.get(decision.player_id, Counter()))
        me = decision.game.me
        for zone in ("hand", "battlefield", "graveyard", "exile"):
            for card in me.zone(zone):
                counts.update(creature_types(card.type_line))

        def score(action: Action) -> tuple[int, str]:
            chosen = str(action.raw["decisions"]["chosenCreatureType"])
            return (counts.get(chosen.casefold(), 0), action.id)

        selected = max(typed, key=score)
        return self._explain_option(
            decision, selected, "Name the creature type our deck plays most."
        )

    def _should_shuffle_library(self, decision: Decision) -> bool:
        """Shuffle when the known top cards are worse draws than random ones.

        Ponder leaves every card it put back known, top first. Each one is
        compared in equity with a random draw, as scry does; the card drawn
        first weighs the most, later draws are discounted, and a shuffle
        replaces all of them.
        """
        known = []
        for card in reversed(decision.game.me.zone("library")):
            if card.raw.get("flags", {}).get("knownToViewer") is not True:
                break
            known.append(card)
        if not known:
            return False
        zones = self._valuer(decision)
        random_draw = DRAW_DISCOUNT * zones.mean_draw()
        surplus = sum(
            DRAW_DISCOUNT**depth * (zones.on_top(card) - random_draw)
            for depth, card in enumerate(known)
        )
        return surplus < 0

    def _choose_casting_targets(
        self, decision: Decision, choice: dict[str, Any], cards: list[tuple[str, Card]]
    ) -> DecisionResult:
        """Pick a staged target slot (Engine "castingTargets:<card>:<slot>").

        A slot offering opposing cards is treated as harmful (exile, damage):
        take as many opposing targets as allowed, most valuable first, and
        touch our own cards only when the minimum forces it. A slot offering
        only our own cards is filled only for a spell that is clearly not
        harmful and never from our graveyard; otherwise it takes the minimum
        ("up to X" allows none).
        """
        me = decision.game.me.id
        minimum = max(0, int(choice.get("minimum", 0)))
        maximum = max(minimum, int(choice.get("maximum", len(cards))))

        def theirs(card: Card) -> bool:
            return (card.controller or card.owner) not in {"", me}

        opposing = sorted(
            (item for item in cards if theirs(item[1])),
            key=lambda item: (
                -graveyard_keep_value(item[1]),
                -_mana_value(item[1]),
                item[0],
            ),
        )
        advisor = self._advisor(decision)
        if advisor is not None and len(opposing) > 1:
            # The matchup's target values: feasible cuts of their line pieces first.
            parts = str(choice.get("decisionId", "")).split(":")
            source = decision.game.card(parts[1]) if len(parts) > 1 else None
            values = dict(zip((i for i, _ in opposing),
                              advisor.target_order([c for _, c in opposing], source), strict=True))
            reference_first = opposing[0][0]
            opposing = sorted(opposing, key=lambda item: (-values[item[0]], opposing.index(item)))
            if advisor.used and opposing[0][0] != reference_first and minimum <= 1:
                self._note_override("castingTargets", decision, advisor, {
                    "choice": opposing[0][1].name})
        own = sorted(
            (item for item in cards if not theirs(item[1])),
            key=lambda item: (graveyard_keep_value(item[1]), item[0]),
        )
        if opposing:
            count = min(maximum, max(minimum, len(opposing)))
            ordered = [*opposing, *own]
        else:
            source_id = str(choice.get("decisionId", "")).split(":")[1]
            source = decision.game.card(source_id)
            harmful = {"removal", "burn", "sweeper", "discard", "mill"}
            graveyard = {card.id for card in decision.game.me.zone("graveyard")}
            beneficial = (
                source is not None
                and not card_tags(source, self._policy_for(decision).patterns) & harmful
                and not any(instance_id in graveyard for instance_id, _ in own)
            )
            count = maximum if beneficial else minimum
            ordered = own
        selected = [instance_id for instance_id, _ in ordered[:count]]
        self.last_decision_explanation = {
            "kind": "resolutionChoice",
            "choice": "castingTargets",
            "selectedCardIds": selected,
            "selectionContext": choice.get("decisionId"),
        }
        return decision.choose_cards(*selected)

    async def choose_sideboarding(self, decision: Decision) -> DecisionResult:
        choice = decision.choice or {}
        if choice.get("kind") != "cardSelection":
            return await super().choose_sideboarding(decision)
        candidates = list(
            dict.fromkeys(str(value) for value in choice.get("candidateCardInstanceIds", []))
        )
        minimum = max(0, int(choice.get("minimum", 0)))
        maximum = min(len(candidates), int(choice.get("maximum", len(candidates))))
        selected: list[str] = []
        for action in decision.actions:
            hints = action.raw.get("decisions", {})
            initial = hints.get("initialMainDeckIds") if isinstance(hints, dict) else None
            if isinstance(initial, list):
                proposed = list(dict.fromkeys(str(value) for value in initial))
                if minimum <= len(proposed) <= maximum and all(
                    value in candidates for value in proposed
                ):
                    selected = proposed
                    break
        keeps_main = bool(selected) or minimum == 0
        if not keeps_main:
            # Older/custom engines may omit the current-main hint. Still send
            # a valid typed selection, never a bare confirm action that causes
            # Engine to silently substitute its own decision.
            selected = candidates[:minimum]
        self.last_decision_explanation = {
            "modelVersion": self._policy_for(decision).version,
            "handlerVersion": "sideboard-selection/v1",
            "kind": "sideboarding",
            "choice": "keep-current-main" if keeps_main else "limited-information-selection",
            "selectedCardIds": selected,
            "matchupAdaptation": False,
        }
        return decision.choose_cards(*selected)

    async def choose_discard(self, decision: Decision) -> DecisionResult:
        policy = self._policy_for(decision)
        discards = decision.actions_of("discard")
        if not discards:
            return self._safe_default(decision)
        # Discard the card whose loss costs the least equity; a card worth more
        # in the graveyard (a Reanimator target) costs less than nothing.
        valuer = self._valuer(decision)
        ranked = [
            (
                valuer.discard_cost(card)
                if (card := decision.card_for(action)) is not None
                else 0.0,
                action,
            )
            for action in discards
        ]
        value, selected = min(ranked, key=lambda item: (item[0], item[1].id))
        self.last_decision_explanation = {
            "modelVersion": policy.version,
            "kind": "discard",
            "choice": selected.id,
            "equityCost": round(value, 4),
        }
        return selected


def build_forge_reference_agent(
    profile: ForgeReferenceProfile | str = ForgeReferenceProfile.BALANCED,
    *,
    weights: Mapping[str, float] | None = None,
    prefer_cards: Sequence[str] = (),
    avoid_cards: Sequence[str] = (),
    hold_for_interaction: Sequence[str] = (),
    strategy_graph: Mapping[str, object] | None = None,
) -> ForgeReferenceAgent:
    return ForgeReferenceAgent(
        profile,
        weights=weights,
        prefer_cards=prefer_cards,
        avoid_cards=avoid_cards,
        hold_for_interaction=hold_for_interaction,
        strategy_graph=strategy_graph,
    )


LOSING_DESTINATIONS = (
    "discard",
    "cardsforlibrary",
    "bottom",
    "sacrifice",
    "surveilmove",
    "surveilgraveyard",
)


CARD_TYPES = ("Artifact", "Battle", "Creature", "Enchantment", "Instant", "Kindred", "Land", "Planeswalker", "Sorcery")


def _exiled_types(decision: Decision) -> int:
    """How many card types the cards exiled to escape must have among them (Nethergoyf), read from the IR of the
    card being cast; 0 when its cost asks for a number of cards only."""
    source = decision.game.card(decision.request_id.removeprefix("castingCost:").rpartition(":")[0])
    for node in _ir_dicts(source.rules if source is not None else []):
        asked = node.get("aggregateCondition")
        if node.get("kind") == "exileGraveyardCards" and isinstance(asked, Mapping) and asked.get("kind") == "distinctCardTypesAtLeast":
            count = asked.get("count")
            return int(count.get("value") or 0) if isinstance(count, Mapping) else 0
    return 0


def _with_types(ordered: Sequence[str], cards: Mapping[str, Card], count: int, types: int) -> list[str]:
    """The `count` first cards of `ordered`, or the fewest cards (the first ones among equals) with `types` card
    types among them; when none has them, all: the Engine offered a cost that can be paid."""
    if not types:
        return list(ordered[:count])
    of = {i: frozenset(t for t in CARD_TYPES if cards[i].is_type(t)) for i in ordered}
    first: dict[frozenset[str], str] = {}
    for i in ordered:
        first.setdefault(of[i], i)
    for size in range(1, types + 1):
        for group in itertools.combinations(first.values(), size):
            if len(frozenset().union(*(of[i] for i in group))) >= types:
                return [*group, *(i for i in ordered if i not in group)][:max(count, size)]
    return list(ordered)


def _names_must_differ(decision: Decision, choice: Mapping[str, Any], minimum: int) -> bool:
    """Whether the cards searched for must have different names , read from the IR of
    the card that asks, for an Engine that does not state the constraint in the decision. When it is nowhere to
    be seen (a spell that left the stack), they do as long as nothing forces a number: such a choice is always
    legal."""
    decision_id = str(choice.get("decisionId") or decision.request_id).rsplit(":", 1)[-1]
    me = decision.game.me
    asking = decision.raw.get("sourceCard")
    if isinstance(asking, dict):
        # The Engine names the card that asks: another one with the same decision id (every search shares it)
        # says nothing about this choice.
        sources = [Card(asking)]
    else:
        stack = [Card(item["card"]) for item in decision.game.stack if isinstance(item.get("card"), dict)]
        sources = [*stack, *me.battlefield, *me.zone("graveyard"), *me.zone("exile")]
    for source in sources:
        for node in _ir_dicts(source.rules):
            if node.get("kind") == "chooseCards" and node.get("id") == decision_id:
                return any(
                    isinstance(each, Mapping) and each.get("property") == "name"
                    for each in node.get("setConstraints") or []
                )
    return minimum == 0


def _selection_destination(
    decision: Decision, choice: Mapping[str, Any]
) -> tuple[str, bool] | None:
    """Where a resolving card selection sends the chosen cards, read from the IR.

    Returns (zone kind of the moveCards fed by this choice, whether the same
    ability also moves cards to a graveyard), or None when no visible card
    declares the choice.
    """
    decision_id = str(choice.get("decisionId") or decision.request_id).rsplit(":", 1)[-1]
    if not decision_id:
        return None
    me = decision.game.me
    sources = [
        Card(item["card"]) for item in decision.game.stack if isinstance(item.get("card"), dict)
    ]
    sources += [*me.battlefield, *me.zone("graveyard"), *me.zone("exile"), *me.hand]
    for source in sources:
        for rule in source.rules:
            nodes = list(_ir_dicts(rule))
            if not any(
                node.get("kind") == "chooseCards" and node.get("id") == decision_id
                for node in nodes
            ):
                continue
            moves = [node for node in nodes if node.get("kind") == "moveCards"]
            for move in moves:
                cards, to = move.get("cards"), move.get("to")
                if (
                    isinstance(cards, Mapping)
                    and cards.get("decisionId") == decision_id
                    and isinstance(to, Mapping)
                ):
                    rest = any(
                        isinstance(other.get("to"), Mapping)
                        and other["to"].get("kind") == "graveyard"
                        for other in moves
                    )
                    return str(to.get("kind", "")), rest
    return None


def _puts_hand_on_library_top(decision: Decision, choice: Mapping[str, Any]) -> bool:
    """True when the resolving selection takes cards from our hand and puts them on top of our
    library (Brainstorm), read from the IR: a `chooseCards` from our hand whose result, directly
    or through a `chooseOrder` of it, feeds a `moveCards` to the top of a library."""
    decision_id = str(choice.get("decisionId") or decision.request_id).rsplit(":", 1)[-1]
    if not decision_id:
        return False
    # The resolving spell has left the stack: the decision names it as its source card.
    resolving = decision.raw.get("sourceCard")
    sources = [Card(resolving)] if isinstance(resolving, dict) else []
    sources += [
        Card(item["card"]) for item in decision.game.stack if isinstance(item.get("card"), dict)
    ]
    sources += [*decision.game.me.battlefield, *decision.game.me.hand]
    for source in sources:
        for rule in source.rules:
            nodes = list(_ir_dicts(rule))
            chooser = next(
                (n for n in nodes if n.get("kind") == "chooseCards" and n.get("id") == decision_id),
                None,
            )
            if chooser is None:
                continue
            zone = (chooser.get("from") or {}).get("zone") or {}
            if zone.get("kind") != "hand":
                return False
            fed = {decision_id}
            fed.update(
                str(n.get("id"))
                for n in nodes
                if n.get("kind") == "chooseOrder"
                and (n.get("objects") or {}).get("decisionId") == decision_id
            )
            return any(
                n.get("kind") == "moveCards"
                and (n.get("cards") or {}).get("decisionId") in fed
                and (n.get("to") or {}).get("kind") == "library"
                and (n.get("to") or {}).get("position") == "top"
                for n in nodes
            )
    return False


def _shuffles_our_library(card: Card) -> bool:
    """A permanent ability of the card searches or shuffles our library (a fetchland)."""
    return any(
        isinstance(rule, Mapping)
        and rule.get("kind") in {"activatedAbility", "triggeredAbility"}
        and any(
            node.get("kind") == "shuffleLibrary"
            or node.get("kind") == "shuffleZone"
            and (node.get("zone") or {}).get("kind") == "library"
            for node in _ir_dicts(rule)
        )
        for rule in card.rules
    )


def _imprints_for_linked_colors(decision: Decision, cards: Sequence[tuple[str, Card]]) -> bool:
    """Whether this selection exiles hand cards for the resolving source's mana.

    The resolving ability is the top of the stack; its source reads the
    exiled card's colors for mana (`linkedExiledCardColors` in the IR).
    """
    hand_ids = {card.id for card in decision.game.me.hand}
    if not cards or any(instance_id not in hand_ids for instance_id, _ in cards):
        return False
    stack = decision.game.stack
    top = stack[-1] if stack else None
    source = top.get("card") if isinstance(top, Mapping) else None
    if not isinstance(source, dict):
        return False
    return any(
        node.get("kind") == "linkedExiledCardColors" for node in _ir_dicts(Card(source).rules)
    )


def _missing_colors(decision: Decision, without_id: str) -> frozenset[str]:
    """Colors the rest of the hand costs that our permanents cannot make."""
    me = decision.game.me
    wanted: set[str] = set()
    for card in me.hand:
        if card.id != without_id:
            wanted.update(required_colors(card))
    for permanent in me.battlefield:
        wanted -= available_colors(permanent) | produced_colors(permanent)
    return frozenset(wanted)


def _ir_dicts(value: object) -> list[Mapping[str, Any]]:
    found: list[Mapping[str, Any]] = []
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, Mapping):
            found.append(item)
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return found


def _with_cast_equity(score: ActionScore, cast: CastScore) -> ActionScore:
    """Add the cast's equity as a heavy term; the concerns remain as tie-breakers."""
    additions = [ScoreContribution("cast_equity", cast.equity, CAST_EQUITY_SCALE, cast.reason())]
    if cast.defer_land:
        # The land concern makes the drop mandatory; let the cantrip resolve first.
        additions.append(
            ScoreContribution(
                "timing_patience", -1_100, 1.0, "Cast the cantrip before choosing the land."
            )
        )
    return ActionScore(
        score.action_id,
        score.total + sum(item.score for item in additions),
        (*score.contributions, *additions),
        score.tags,
    )


def _all_on_top_of_our_library(decision: Decision, cards: Sequence[tuple[str, Card]]) -> bool:
    library = {card.id for card in decision.game.me.zone("library")}
    return bool(cards) and all(instance_id in library for instance_id, _ in cards)


def _option_label(action: Action) -> str:
    label = action.label.casefold().strip()
    return label.removeprefix("choose ").strip()


def _room_worth(rule: Mapping[str, Any]) -> float:
    """What a dungeon's room gives us: life the opponent alone loses counts most, for a dungeon
    gone through again and again wins with it."""
    worth = 0.0
    for effect in rule.get("effects") or []:
        amount = effect.get("amount") or effect.get("count") or effect.get("quantity") or {}
        amount = float(amount.get("value") or 1) if isinstance(amount, Mapping) else 1.0
        kind = effect.get("kind")
        if kind == "loseLife":
            worth += 5 * amount if (effect.get("player") or {}).get("kind") == "opponentsOf" else -0.5 * amount
        elif kind in {"sacrificePermanents", "discardCards"}:
            worth -= 2 * amount
        else:
            worth += {"drawCards": 3.0, "createTokens": 2.0, "castAnyNumber": 3.0, "putCounters": 1.0,
                      "gainLife": 0.5}.get(str(kind), 0.0) * amount
    return worth


def creature_types(type_line: str) -> list[str]:
    """Creature subtypes of a type line, lowercased ("Creature — Eldrazi Drone")."""
    if "creature" not in type_line.casefold() and "kindred" not in type_line.casefold():
        return []
    _, dash, subtypes = type_line.replace(" - ", " — ").partition("—")
    return [value.casefold() for value in subtypes.split()] if dash else []


def deck_creature_types(known_deck: Sequence[Mapping[str, Any]]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for card in known_deck:
        if str(card.get("section", "main")) == "sideboard":
            continue
        quantity = card.get("quantity", 1)
        copies = max(1, int(quantity)) if isinstance(quantity, (int, float)) else 1
        for value in creature_types(card_type_line(card)):
            counts[value] += copies
    return counts


GRAVEYARD_ABILITIES = (
    "flashback",
    "escape",
    "unearth",
    "embalm",
    "eternalize",
    "disturb",
    "jump-start",
    "retrace",
    "aftermath",
    "dredge",
    "from your graveyard",
)


def graveyard_keep_value(card: Card) -> int:
    """How much a graveyard card is worth keeping there (higher keeps it)."""
    text = json.dumps(card.rules).casefold()
    value = 2 if any(ability in text for ability in GRAVEYARD_ABILITIES) else 0
    if card.is_type("Instant") or card.is_type("Sorcery"):
        value -= 1
    return value

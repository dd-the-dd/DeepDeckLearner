"""Score a cast in equity: is casting this card now better than holding it?

The weighted strategy graph sums concerns measured in unrelated units, so it
cannot tell whether a hasty threat beats a removal spell, or whether a key
spell should wait one turn. This module scores every castable card, the land
drop and passing in the equity unit of `equity.py` (P(win) - P(lose)):

    equity(cast) = advance + slow + resilience + timing + role

- advance: how much the card speeds up our clock (a creature counted from
  the first combat it can join, so haste counts this turn), N x the mean draw
  for a draw spell, the target's battlefield value for a reanimation spell;
- slow: how much it pushes back theirs, read from the visible board
  (removal on their only clock is big, on one of three creatures small; a
  counterspell is worth what the countered object would add to them);
- resilience: minus the chance the opponent answers it (open blue mana, an
  Island for Daze), times what it would add; a counterspell we keep up after
  paying lowers that chance;
- timing: a one-step comparison with holding the card. Holding is worth the
  best of waiting one turn (our clock slips one turn, theirs advances, the
  counter risk may drop with a spare mana) and, for an instant or flash card,
  the option of casting it on their turn. When holding is worth more than
  casting now, the cast scores now - hold (below passing); casting also loses
  the option value of reactive instants it taps the mana of;
- role: user card roles (`cardRoles`) with a `cast` zone bonus, plus their
  battlefield bonus for a permanent minus their hand bonus.

Passing is the zero reference. Only the agent's own observation is read: the
opponent's battlefield, their hand size and our known decklist. A belief over
the opponent's deck plugs in through `OpponentModel`; without one a simple
prior on visible blue mana is used.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from deepdeck_agent import Action, Card, Decision, Game

from .equity import NO_CLOCK, REDUNDANCY, ZoneValuer, _cards_drawn, _text, race_equity
from .strategic_graph import (
    available_colors,
    burn_damage,
    card_tags,
    mana_value,
    required_colors,
    spell_tax,
    taxed_cards,
)

CAST_EQUITY_SCALE = 500.0
"""Strategy-graph points per equity unit: 0.1 equity outweighs most single concerns."""
TURN_DECAY = 0.85
"""What a non-creature effect keeps when it is delayed one turn."""
COUNTER_PER_BLUE_SOURCE = 0.12
COUNTER_FREE_SPELL = 0.10
"""Prior for a free counter (Daze) while they control an Island and we have no spare mana."""
COUNTER_CAP = 0.45
PROTECTED = 0.4
"""Counter risk left when we keep a counterspell up after paying."""
INSTANT_OPTION = 0.8
"""What an instant keeps by waiting for the opponent's turn (a better target, their end step)."""
REACTIVE_OPTION = 0.5
"""Share of a held reactive instant's hand value lost when we tap its mana on our turn."""
NEXT_THREAT_POWER = 3.0
"""Prior power of the next creature the opponent deploys: removal is a one-shot resource."""
TAX_RELIEF = 0.04
"""Equity of lifting a tax on our spells (Thalia), plus TAX_PER_SPELL per taxed card in hand."""
TAX_PER_SPELL = 0.05
INFO_BONUS = 1.05
"""A draw instant cast at their end step keeps the mana up first: slightly better than now."""


class OpponentModel(Protocol):
    """Hook for a belief over the opponent's deck (not implemented yet)."""

    def counter_chance(self, game: Game, *, spare_mana: int) -> float | None:
        """P(the opponent counters our next spell); None falls back to the visible prior."""

    def next_threat_power(self, game: Game) -> float | None:
        """Expected power of their next threat; None falls back to NEXT_THREAT_POWER."""


@dataclass
class CastScore:
    action_id: str
    kind: str
    card: str
    advance: float = 0.0
    slow: float = 0.0
    resilience: float = 0.0
    timing: float = 0.0
    role: float = 0.0
    notes: list[str] = field(default_factory=list)
    defer_land: bool = False

    @property
    def equity(self) -> float:
        return self.advance + self.slow + self.resilience + self.timing + self.role

    def reason(self) -> str:
        parts = ", ".join(
            f"{name} {value:+.3f}"
            for name, value in (
                ("advance", self.advance),
                ("slow", self.slow),
                ("resilience", self.resilience),
                ("timing", self.timing),
                ("role", self.role),
            )
            if abs(value) >= 0.0005
        )
        notes = "; ".join(self.notes)
        text = f"Equity {self.equity:+.3f}" + (f" ({parts})" if parts else "")
        return f"{text}. {notes}".strip() if notes else f"{text}."

    def explanation(self) -> dict[str, Any]:
        return {
            "actionId": self.action_id,
            "kind": self.kind,
            "card": self.card,
            "equity": round(self.equity, 3),
            "parts": {
                "advance": round(self.advance, 3),
                "slow": round(self.slow, 3),
                "resilience": round(self.resilience, 3),
                "timing": round(self.timing, 3),
                "role": round(self.role, 3),
            },
            "notes": list(self.notes),
        }


def _instant_speed(card: Card, tags: frozenset[str]) -> bool:
    return "instant" in tags or "flash" in _text(card)


def _target_ids(action: Action) -> set[str]:
    return {
        str(target.get("instanceId") or target.get("cardInstanceId"))
        for target in action.targets.values()
        if target.get("instanceId") or target.get("cardInstanceId")
    }


class CastScorer:
    """Scores the castSpell, playLand and passPriority actions of one decision.

    Build the valuer with `equity.CAST_REDUNDANT_ROLES`, as `ForgeReferenceAgent` does when the
    scorer is on (the "Playbook v2" variant)."""

    def __init__(
        self,
        decision: Decision,
        valuer: ZoneValuer,
        opponent_model: OpponentModel | None = None,
    ) -> None:
        self.decision = decision
        self.game = decision.game
        self.valuer = valuer
        self.patterns = valuer.patterns
        self.opponent_model = opponent_model
        me = self.game.me
        self.step = self.game.step.casefold()
        self.our_turn = self.game.is_my_turn
        self.before_combat = self.our_turn and (
            "precombat" in self.step or self.step in {"untap", "upkeep", "draw"}
        )
        self.end_step = "end" in self.step and "combat" not in self.step
        self.mana = me.available_mana_count
        self.lands_in_play = sum(c.is_type("Land") for c in me.battlefield)
        self.land_in_hand = any(c.is_type("Land") for c in me.hand)
        self.land_drop_open = any(a.kind == "playLand" for a in decision.actions)
        opponents = self.game.opponents
        self.opponent_hand = max((len(p.hand) for p in opponents), default=0)
        self.open_blue = sum(
            1
            for p in opponents
            for c in p.battlefield
            if c.is_type("Land") and not c.tapped and "U" in available_colors(c)
        )
        believed = (
            opponent_model.next_threat_power(self.game) if opponent_model is not None else None
        )
        self.next_threat = NEXT_THREAT_POWER if believed is None else max(0.0, believed)
        self.opponent_islands = any(
            "island" in c.type_line.casefold() for p in opponents for c in p.battlefield
        )

    # -- clocks -------------------------------------------------------------

    def _our_turns(self, damage: float, life: int, joins_after: int = 0, extra: float = 0) -> float:
        """Attacks to kill when `extra` power joins after `joins_after` of our attacks."""
        if damage + extra <= 0:
            return NO_CLOCK
        life_left = max(0.0, life - joins_after * damage)
        return joins_after + max(1, math.ceil(max(1.0, life_left) / (damage + extra)))

    def _race(self, our_turns: float, their_damage: float | None = None) -> float:
        valuer = self.valuer
        theirs = valuer.their_damage if their_damage is None else their_damage
        their_turns = (
            NO_CLOCK if theirs <= 0 else max(1.0, math.ceil(max(1, self.game.me.life) / theirs))
        )
        return race_equity(our_turns, their_turns, our_turn=self.our_turn)

    def _base(self) -> float:
        v = self.valuer
        return self._race(self._our_turns(v.our_damage, v.opponent_life))

    def creature_value(self, card: Card | Mapping[str, Any], *, wait: bool = False) -> float:
        """Equity of a creature joining our board now (or after waiting one turn)."""
        v = self.valuer
        tags = card_tags(card, self.patterns)
        haste = "haste" in tags
        power = max(0, int(card.power)) if isinstance(card, Card) else _power_of(card)
        if self.before_combat:
            joins = (0 if haste else 1) + (1 if wait else 0)
        else:
            joins = (0 if haste else 1) if wait else 0
        turns = self._our_turns(v.our_damage, v.opponent_life, joins, power)
        value = max(0.0, self._race(turns) - self._base())
        drawn = _cards_drawn(_text(card))
        if drawn:
            value += drawn * v.mean_draw() * 0.5
        return value

    def counter_chance(self, *, spare_mana: int, protected: bool) -> float:
        if self.opponent_model is not None:
            believed = self.opponent_model.counter_chance(self.game, spare_mana=spare_mana)
            if believed is not None:
                return max(0.0, min(1.0, believed)) * (PROTECTED if protected else 1.0)
        if self.opponent_hand <= 0 or not (self.open_blue or self.opponent_islands):
            return 0.0
        chance = COUNTER_PER_BLUE_SOURCE * min(3, self.open_blue)
        if self.opponent_islands and spare_mana < 1:
            chance += COUNTER_FREE_SPELL
        chance = min(COUNTER_CAP, chance)
        return chance * (PROTECTED if protected else 1.0)

    # -- effects ------------------------------------------------------------

    def _effect(
        self, card: Card, tags: frozenset[str], action: Action, *, wait: bool
    ) -> tuple[float, float, list[str]]:
        """(advance, slow, notes) of resolving the card now or after waiting a turn."""
        v = self.valuer
        text = _text(card)
        decay = TURN_DECAY if wait else 1.0
        notes: list[str] = []
        advance = 0.01 + 0.004 * mana_value(card)
        slow = 0.0
        if "creature" in tags:
            advance = max(advance, self.creature_value(card, wait=wait))
        if tags & {"card_draw", "card_selection"} and "creature" not in tags:
            drawn = min(3, _cards_drawn(text) or (1 if "card_draw" in tags else 0))
            draw = (drawn + (0.5 if "card_selection" in tags else 0.0)) * v.mean_draw()
            advance = max(advance, draw * decay)
        if "reanimate" in tags:
            ids = _target_ids(action)
            targets = [
                c
                for p in (self.game.me, *self.game.opponents)
                for c in p.zone("graveyard")
                if c.is_type("Creature") and (not ids or c.id in ids)
            ]
            if targets:
                best = max(targets, key=lambda c: self.creature_value(c, wait=wait))
                advance = max(advance, self.creature_value(best, wait=wait))
                notes.append(f"Reanimates {best.name}.")
        opponents = {p.id for p in self.game.opponents}
        if "burn" in tags and set(action.target_player_ids) & opponents:
            damage = burn_damage(card, action)
            life = max(1, v.opponent_life - damage)
            turns = self._our_turns(v.our_damage, life)
            race = (self._race(turns) - self._base()) * decay
            only_players = not action.target_permanent_ids and not action.target_stack_ids
            if only_players and not tags & {"creature", "card_draw", "card_selection", "reanimate"}:
                # Damage to a player is worth what it takes off the race, nothing for merely
                # casting a card: 1 or 3 damage into 20 life barely moves it.
                advance = race
                if race < 0.005:
                    notes.append(f"{damage} damage into {v.opponent_life} life barely moves the race.")
            else:
                advance = max(advance, race)
        targets = self.decision.target_permanents(action)
        theirs = [t for t in targets if t.controller in opponents]
        ours = [t for t in targets if t.controller == self.decision.player_id]
        if "burn" in tags and "removal" not in tags and theirs:
            # Burn only removes what it kills: Fireball for X = 1 does not answer a 2/2.
            damage = burn_damage(card, action)
            theirs = [t for t in theirs if not t.is_type("Creature") or damage >= t.toughness]
        if tags & {"removal", "burn"} and theirs:
            power = sum(max(0, t.power) for t in theirs if t.is_type("Creature"))
            slow = self._relief(power)
            slow += sum(0.02 + 0.01 * mana_value(t) for t in theirs if not t.is_type("Creature"))
            if any(
                card_tags(t, self.patterns) & {"combo_enabler", "combo_payoff", "alternate_clock"}
                for t in theirs
            ):
                slow += 0.15
                notes.append("Answers a combo piece.")
            taxes = [t for t in theirs if spell_tax(t)]
            if taxes:
                # Every taxed spell in hand costs a mana more while it stays: lifting it is worth
                # more than its body's damage.
                others = [c for c in self.game.me.hand if c.id != card.id]
                taxed = max(taxed_cards(spell_tax(t), others) for t in taxes)
                slow += TAX_RELIEF + TAX_PER_SPELL * min(4, taxed)
                notes.append(f"Lifts {taxes[0].name}'s tax ({taxed} other taxed cards in hand).")
            slow *= decay
            if wait:
                # Their creature attacks once more before we answer it.
                slow -= 0.02 * power
                if v.their_damage >= self.game.me.life:
                    slow = 0.0
        if tags & {"removal", "burn"} and ours:
            power = sum(max(0, t.power) for t in ours if t.is_type("Creature"))
            weaker = self._our_turns(v.our_damage - power, v.opponent_life)
            advance -= max(0.0, self._base() - self._race(weaker)) + 0.03 * len(ours)
            notes.append("Targets our own permanent.")
        if "sweeper" in tags:
            mine = sum(max(0, c.power) for c in self.game.me.battlefield if c.is_type("Creature"))
            turns = self._our_turns(v.our_damage - mine, v.opponent_life)
            slow = max(slow, self._race(turns, 0) - self._base())
        stack = {str(item.get("id", "")): item for item in self.game.stack}
        for key in action.target_stack_ids:
            item = stack.get(key)
            if not item or not isinstance(item.get("card"), dict):
                continue
            countered = Card(item["card"])
            if str(item.get("controller", "")) == self.decision.player_id:
                advance -= 0.05
                notes.append("Targets our own stack object.")
                continue
            slow = max(slow, self._countered_value(countered))
            notes.append(f"Counters {countered.name}.")
        if "discard" in tags and not targets and self.opponent_hand:
            slow = max(slow, (0.03 + 0.01 * min(3, self.opponent_hand)) * decay)
        if "tax" in tags:
            slow = max(slow, 0.03 * decay)
        copies = self._same_effect_in_play(card, tags)
        if copies:
            # Diminishing returns: another copy of a permanent already in play.
            advance *= REDUNDANCY**copies
            slow *= REDUNDANCY**copies
            notes.append(f"{copies} cop{'y' if copies == 1 else 'ies'} already in play.")
        return advance, slow, notes

    def _relief(self, power: float) -> float:
        """Equity of removing `power` from their clock, counting their next threat."""
        v = self.valuer
        ours = self._our_turns(v.our_damage, v.opponent_life)
        future = v.their_damage + self.next_threat
        return max(0.0, self._race(ours, future - power) - self._race(ours, future))

    def _countered_value(self, card: Card) -> float:
        v = self.valuer
        tags = card_tags(card, self.patterns)
        value = 0.04 + 0.02 * mana_value(card)
        if "creature" in tags:
            faster = self._race(
                self._our_turns(v.our_damage, v.opponent_life), v.their_damage + max(0, card.power)
            )
            value = max(value, self._base() - faster)
        if tags & {"reanimate", "combo_enabler", "combo_payoff", "alternate_clock"}:
            value = max(value, 0.3)
        return value

    def _same_effect_in_play(self, card: Card, tags: frozenset[str]) -> int:
        if "creature" in tags or "permanent" not in tags:
            return 0
        return sum(c.name == card.name for c in self.game.me.battlefield)

    def _hold(
        self, card: Card, tags: frozenset[str], action: Action, now: float, cost: int
    ) -> tuple[float, str]:
        """Best value of not casting now: waiting one turn, or keeping an instant up."""
        advance, slow, _ = self._effect(card, tags, action, wait=True)
        mana_next = self.lands_in_play + (1 if self.land_in_hand else 0)
        spare_next = mana_next - cost
        protected_next = self._protected(card, spare_next)
        wait = (advance + slow) * (
            1 - self.counter_chance(spare_mana=spare_next, protected=protected_next)
        )
        hold, why = wait, "waiting one turn"
        if action.target_stack_ids:
            # The spell resolves if we do not answer now: holding keeps the card only.
            hold, why = self.valuer.in_hand(card), "keeping the card for a later target"
        elif tags & {"removal", "burn"} and self._taxes_our_hand(card, action):
            # A tax on the spells we hold costs us every turn it stays: it is already the threat
            # worth the answer, so no bigger one is waited for: holding is only waiting a turn.
            pass
        elif tags & {"removal", "burn"} and self.decision.target_permanents(action):
            # Keep the answer for the bigger of this target and their next threat.
            power = sum(
                max(0, t.power)
                for t in self.decision.target_permanents(action)
                if t.is_type("Creature")
            )
            dead = self.valuer.their_damage >= self.game.me.life
            reserve = 0.0 if dead else TURN_DECAY * self._relief(max(power, self.next_threat))
            if self.valuer._redundant(card, tags):
                reserve *= REDUNDANCY
            if reserve > hold:
                hold, why = reserve, "keeping the answer for a bigger threat"
        elif _instant_speed(card, tags) and not self.end_step:
            if tags & {"card_draw", "card_selection"} and not tags & {"removal", "burn"}:
                needs_info = len(self.game.me.hand) <= 2 or (
                    self.land_drop_open and not self.land_in_hand
                )
                option = now * (0.8 if needs_info else INFO_BONUS)
            else:
                option = now * INSTANT_OPTION
            if self.valuer._redundant(card, tags):
                option *= REDUNDANCY
            if option > hold:
                hold, why = option, "keeping it up for the opponent's turn"
        return max(0.0, hold), why

    def _taxes_our_hand(self, card: Card, action: Action) -> bool:
        """The action answers an opposing permanent that taxes another card in our hand."""
        others = [c for c in self.game.me.hand if c.id != card.id]
        opponents = {p.id for p in self.game.opponents}
        return any(
            taxed_cards(spell_tax(t), others) > 0
            for t in self.decision.target_permanents(action)
            if t.controller in opponents
        )

    def _protected(self, card: Card, spare: int) -> bool:
        return spare >= 1 and any(
            "counterspell" in card_tags(c, self.patterns)
            and c.id != card.id
            and mana_value(c) <= spare
            for c in self.game.me.hand
        )

    def _lost_options(self, card: Card, mana_left: int) -> tuple[float, list[str]]:
        if not self.our_turn:
            return 0.0, []
        lost, names = 0.0, []
        for other in self.game.me.hand:
            if other.id == card.id:
                continue
            tags = card_tags(other, self.patterns)
            if not (tags & {"counterspell", "removal", "burn"} and _instant_speed(other, tags)):
                continue
            cost = mana_value(other)
            if mana_left < cost <= self.mana:
                # The tapped mana would have cast one of them: the best option is lost.
                lost = max(lost, REACTIVE_OPTION * self.valuer.in_hand(other))
                names.append(other.name)
        return lost, names

    def _role(self, card: Card, tags: frozenset[str]) -> float:
        role = self.valuer._role_bonus(card, "cast") - self.valuer._role_bonus(card, "hand")
        if "permanent" in tags:
            role += self.valuer._role_bonus(card, "battlefield")
        return role

    # -- actions ------------------------------------------------------------

    def score(self, action: Action) -> CastScore | None:
        if action.kind == "passPriority":
            return self._score_pass(action)
        if action.kind == "playLand":
            return self._score_land(action)
        if action.kind != "castSpell":
            return None
        card = self.decision.card_for(action)
        if card is None:
            return None
        tags = card_tags(card, self.patterns)
        result = CastScore(action.id, action.kind, card.name)
        advance, slow, notes = self._effect(card, tags, action, wait=False)
        cost = (
            len(set(action.payment_sources)) if "paymentSources" in action.raw else mana_value(card)
        )
        mana_left = max(0, self.mana - cost)
        protected = self._protected(card, mana_left)
        risk = self.counter_chance(spare_mana=mana_left, protected=protected)
        if action.target_stack_ids or (self.game.stack and _instant_speed(card, tags)):
            risk *= 0.5  # a response is harder to answer than a spell into open mana
        now = advance + slow
        result.advance, result.slow = advance, slow
        result.resilience = -risk * max(0.0, now)
        if risk:
            notes.append(f"{risk:.0%} chance it is countered.")
        now_res = now + result.resilience
        hold, why = self._hold(card, tags, action, now_res, cost)
        lost, held = self._lost_options(card, mana_left)
        if hold > now_res:
            result.timing = -hold
            notes.append(f"Holding wins: {why} is worth {hold:.3f}.")
        if lost:
            result.timing -= lost
            notes.append("Taps the mana for " + ", ".join(held) + ".")
        result.role = self._role(card, tags)
        result.notes = notes
        return result

    def _score_pass(self, action: Action) -> CastScore:
        result = CastScore(action.id, action.kind, "")
        held = [
            c.name
            for c in self.game.me.hand
            if _instant_speed(c, card_tags(c, self.patterns)) and mana_value(c) <= self.mana
        ]
        result.notes.append(
            "Reference: hold every card. "
            + (f"Keeps {', '.join(held)} up." if held else "No instant to keep up.")
        )
        return result

    def _score_land(self, action: Action) -> CastScore:
        land = self.decision.card_for(action)
        result = CastScore(action.id, action.kind, land.name if land is not None else "")
        result.advance = self.valuer._land_value()
        lands_in_hand = [c for c in self.game.me.hand if c.is_type("Land")]
        castable = {a.card_instance_id for a in self.decision.actions if a.kind == "castSpell"}
        cantrips = [
            c
            for c in self.game.me.hand
            if c.id in castable and "cantrip" in card_tags(c, self.patterns)
        ]
        if (
            cantrips
            and len(lands_in_hand) <= 1
            and land is not None
            and not self._missing_color(land)
        ):
            result.defer_land = True
            result.timing = -result.advance
            result.notes.append(f"Cast {cantrips[0].name} first: it may change which land to play.")
        else:
            result.notes.append("Play the land first: it costs nothing and adds mana.")
        return result

    def _missing_color(self, land: Card) -> bool:
        current: set[str] = set()
        for c in self.game.me.battlefield:
            if c.is_type("Land"):
                current |= available_colors(c)
        needed: set[str] = set()
        for c in self.game.me.hand:
            if not c.is_type("Land"):
                needed |= required_colors(c)
        return bool((needed - current) & available_colors(land))


def _power_of(card: Mapping[str, Any]) -> int:
    definition = card.get("definition", card)
    try:
        return max(0, int(str(definition.get("power") or 0)))
    except (ValueError, AttributeError):
        return 0

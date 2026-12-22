"""One unit for card decisions: equity, P(win) - P(lose).

The weighted strategy graph adds concerns measured in unrelated units, so it
cannot say whether a card is worth more on top of the library or in the
graveyard. This module values a card *by zone* in a single unit, estimated
from the race between the two clocks:

- equity of a race = tanh(margin / RACE_SCALE), where margin is how many turns
  sooner we win than they do (the player acting now breaks ties);
- a card's value in a zone = the equity it adds from there (a creature
  shortens our clock, removal lengthens theirs, a draw is worth the mean
  value of what is left in the library, a reanimation target is worth the
  creature it becomes);
- deck plans read from the known deck (reanimation, delve/delirium fuel,
  top-of-library reveals such as Delver of Secrets) change what a zone is
  worth.

All numbers are first estimates meant to be calibrated by benchmarks and,
later, replaced by a learned value function.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from deepdeck_agent import Card, Game

from .rule_language import zone_bonus
from .strategic_graph import (
    PolicyPattern,
    available_colors,
    card_mana_cost,
    card_tags,
    card_text,
    mana_value,
    produced_colors,
)

RACE_SCALE = 4.0
"""Turns of margin that make a race about 76% decided; boards are static here, so keep it wide."""
NO_CLOCK = 12
"""Turns used for 'no clock': far enough to lose every race, close enough to compare."""
DRAW_DISCOUNT = 0.9
"""A card on top is drawn next turn: slightly worse than the same card in hand."""
REDUNDANCY = 0.5
"""The marginal value of a second card that fills the same role (insurance only)."""
REDUNDANT_ROLES = ("reanimate", "removal", "counterspell", "discard")
CAST_REDUNDANT_ROLES = (*REDUNDANT_ROLES, "burn")
"""With the cast scorer (Playbook v2), a second burn spell in hand is insurance too."""
OPPONENT_REANIMATION = 0.5
"""Chance an opponent seen returning creatures from any graveyard takes one of ours."""
GRAVEYARD_PAYOFFS = ("delve", "escape", "card types among cards in your graveyard")
TOP_REVEAL = ("top card of your library", "transform")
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
)


def race_equity(our_turns: float, their_turns: float, *, our_turn: bool) -> float:
    """Equity of a race, from -1 (we surely lose) to +1 (we surely win)."""
    ours = min(float(our_turns), NO_CLOCK)
    theirs = min(float(their_turns), NO_CLOCK)
    margin = theirs - ours + (0.5 if our_turn else -0.5)
    return math.tanh(margin / RACE_SCALE)


def _text(value: Card | Mapping[str, Any]) -> str:
    """Name, type line, Oracle text and canonical rules, lowercased."""
    rules = value.rules if isinstance(value, Card) else _definition_of(value).get("rules", [])
    return f"{card_text(value)} {json.dumps(rules)}".casefold()


def _turns(life: int, damage: float) -> float:
    return NO_CLOCK if damage <= 0 else max(1.0, math.ceil(max(1, life) / damage))


@dataclass(frozen=True)
class DeckPlan:
    """What our deck does with its zones, read once from the known deck."""

    reanimation: bool = False
    graveyard_fuel: bool = False
    top_reveal: bool = False
    library: tuple[Mapping[str, Any], ...] = ()

    @classmethod
    def from_known_deck(
        cls, known_deck: Sequence[Mapping[str, Any]], patterns: Sequence[PolicyPattern] = ()
    ) -> DeckPlan:
        main = tuple(
            card
            for card in known_deck
            if str(card.get("section", "main")) != "sideboard" and not card.get("isSideboard")
        )
        texts = [_text(card) for card in main]
        return cls(
            reanimation=any("reanimate" in card_tags(card, patterns) for card in main),
            graveyard_fuel=any(any(p in text for p in GRAVEYARD_PAYOFFS) for text in texts),
            top_reveal=any(all(p in text for p in TOP_REVEAL) for text in texts),
            library=main,
        )


class ZoneValuer:
    """Values cards by zone for one decision, in equity units."""

    def __init__(
        self,
        game: Game,
        plan: DeckPlan | None = None,
        patterns: Sequence[PolicyPattern] = (),
        roles: Sequence[Mapping[str, Any]] = (),
        redundant_roles: Sequence[str] = REDUNDANT_ROLES,
    ) -> None:
        self.game = game
        self.roles = roles
        self.redundant_roles = frozenset(redundant_roles)
        self.applied_roles: set[str] = set()
        self.plan = plan or DeckPlan()
        self.patterns = patterns
        me, opponents = game.me, game.opponents
        self.opponent_life = min((p.life for p in opponents), default=20)
        self.our_damage = sum(max(0, c.power) for c in me.battlefield if c.is_type("Creature"))
        self.their_creatures = [
            c for p in opponents for c in p.battlefield if c.is_type("Creature")
        ]
        self.their_damage = sum(max(0, c.power) for c in self.their_creatures)
        self.lands = sum(c.is_type("Land") for c in (*me.battlefield, *me.hand))
        self.our_turn = game.is_my_turn
        self.base = self._equity(self.our_damage, self.their_damage, self.opponent_life)
        self._mean_draw: float | None = None
        # Turns until a creature in hand can be put onto the battlefield without
        # casting it (Sneak Attack, Show and Tell), read from the cards' IR.
        outlets = [0.0 for c in me.battlefield if puts_hand_creature_onto_battlefield(c)]
        outlets += [
            max(0.0, mana_value(c) - self.lands)
            for c in me.hand
            if puts_hand_creature_onto_battlefield(c)
        ]
        self.outlet_delay: float | None = min(outlets) if outlets else None
        # An opponent who returns creatures from any graveyard turns ours into their targets.
        self.opponent_reanimates = any(
            reanimates_from_any_graveyard(c)
            for p in opponents
            for zone in ("hand", "battlefield", "graveyard", "exile")
            for c in p.zone(zone)
        )

    # -- race ---------------------------------------------------------------

    def _equity(self, ours: float, theirs: float, opponent_life: int, delay: float = 0) -> float:
        return race_equity(
            _turns(opponent_life, ours) + delay,
            _turns(self.game.me.life, theirs),
            our_turn=self.our_turn,
        )

    def _cast_delay(self, card: Card | Mapping[str, Any]) -> float:
        cost = mana_value(card)
        text = _text(card)
        if "alternativecost" in text or "rather than pay" in text:
            cost = 0
        elif "delve" in text:
            cost = max(1, cost - len(self.game.me.zone("graveyard")))
        return max(0.0, cost - self.lands)

    def creature_on_battlefield(self, card: Card | Mapping[str, Any], *, delay: float = 0) -> float:
        """Equity a creature adds once it is on our battlefield after `delay` turns."""
        tags = card_tags(card, self.patterns)
        power = _power(card)
        ready = delay if "haste" in tags else delay + 1
        # Our clock runs from when the creature can first attack.
        faster = self._equity(self.our_damage + power, self.their_damage, self.opponent_life)
        delayed = faster - (faster - self.base) * min(1.0, ready / 4)
        value = max(0.0, delayed - self.base)
        text = _text(card)
        drawn = _cards_drawn(text)
        if drawn:
            value += drawn * self.mean_draw() * 0.5
        return value

    # -- zones --------------------------------------------------------------

    def _role_bonus(self, card: Card | Mapping[str, Any], zone: str) -> float:
        bonus, applied = zone_bonus(self.roles, self.game, card, zone)
        self.applied_roles.update(applied)
        return bonus

    def in_hand(self, card: Card | Mapping[str, Any]) -> float:
        return self._in_hand(card) + self._role_bonus(card, "hand")

    def _in_hand(self, card: Card | Mapping[str, Any]) -> float:
        tags = card_tags(card, self.patterns)
        if "land" in tags:
            return self._land_value()
        delay = self._cast_delay(card)
        value = 0.01 + 0.004 * mana_value(card)
        if "creature" in tags and self.outlet_delay is not None:
            delay = min(delay, self.outlet_delay)
        if "creature" in tags:
            value = max(value, self.creature_on_battlefield(card, delay=delay))
        if tags & {"removal", "burn"} and not self.their_creatures:
            # Option value: an answer for the next threat (a 2-power creature).
            threat = self._equity(self.our_damage, self.their_damage + 2, self.opponent_life)
            value = max(value, 0.5 * (self.base - threat))
        if tags & {"removal", "burn"} and self.their_creatures:
            best = max(self.their_creatures, key=_power)
            relief = self._equity(
                self.our_damage, self.their_damage - max(0, best.power), self.opponent_life
            )
            value = max(value, (relief - self.base) * (0.85**delay))
        if "burn" in tags:
            face = self._equity(self.our_damage, self.their_damage, max(1, self.opponent_life - 3))
            value = max(value, face - self.base)
        if tags & {"card_draw", "card_selection"}:
            value = max(value, (2 if "card_draw" in tags else 1) * self.mean_draw())
        if "reanimate" in tags:
            value = max(value, self._reanimation_value(delay))
        if "counterspell" in tags:
            value = max(value, 0.05 + 0.1 / max(1.0, _turns(self.game.me.life, self.their_damage)))
        if self._redundant(card, tags):
            value *= REDUNDANCY
        return value

    def on_top(self, card: Card | Mapping[str, Any]) -> float:
        value = DRAW_DISCOUNT * self.in_hand(card) + self._role_bonus(card, "top")
        if self._reveal_ready() and _is_any(card, ("Instant", "Sorcery")):
            # A revealing creature transforms (Delver: 1 power to 3 in the air).
            value += max(
                0.0,
                self._equity(self.our_damage + 2, self.their_damage, self.opponent_life)
                - self.base,
            )
        return value

    def in_graveyard(self, card: Card | Mapping[str, Any]) -> float:
        tags = card_tags(card, self.patterns)
        text = _text(card)
        value = self._role_bonus(card, "graveyard")
        if any(ability in text for ability in GRAVEYARD_ABILITIES):
            value += 0.6 * self.in_hand(card)
        if self.plan.reanimation and "creature" in tags:
            reanimate_in_hand = any(
                "reanimate" in card_tags(c, self.patterns) for c in self.game.me.hand
            )
            chance = 0.9 if reanimate_in_hand else 0.35
            target = chance * self.creature_on_battlefield(card, delay=1)
            if self._has_graveyard_target(card):
                # One target already waits in the graveyard: another is insurance only.
                target *= REDUNDANCY
            value = max(value, target)
        if "creature" in tags and self.opponent_reanimates:
            # Their reanimation can take it: value it as half a creature on their side.
            stolen = self._equity(
                self.our_damage, self.their_damage + _power(card), self.opponent_life
            )
            value -= OPPONENT_REANIMATION * max(0.0, self.base - stolen)
        if self.plan.graveyard_fuel:
            value += 0.01
            types = {t for c in self.game.me.zone("graveyard") for t in _card_types(c)}
            if set(_card_types(card)) - types:
                value += 0.02
        return value

    def mean_draw(self) -> float:
        """Mean value in hand of the cards still in our library (known deck minus seen)."""
        if self._mean_draw is not None:
            return self._mean_draw
        self._mean_draw = 0.0  # guards recursion through draw effects
        seen = Counter(
            c.name
            for zone in ("hand", "battlefield", "graveyard", "exile")
            for c in self.game.me.zone(zone)
        )
        remaining: list[Mapping[str, Any]] = []
        for card in self.plan.library:
            name = _name(card)
            if seen[name] > 0:
                seen[name] -= 1
            else:
                remaining.append(card)
        if remaining:
            values = [self.in_hand(card) for card in remaining]
            self._mean_draw = sum(values) / len(values)
        else:
            hand = [c for c in self.game.me.hand]
            self._mean_draw = sum(self.in_hand(c) for c in hand) / len(hand) if hand else 0.01
        return self._mean_draw

    # -- choices ------------------------------------------------------------

    def keep_on_top(self, card: Card) -> bool:
        """Scry: keep on top when the card beats a random draw."""
        return self.on_top(card) >= DRAW_DISCOUNT * self.mean_draw()

    def bin_with_surveil(self, card: Card) -> bool:
        """Surveil: graveyard when its graveyard value plus a fresh draw beats drawing it."""
        return self.in_graveyard(card) + DRAW_DISCOUNT * self.mean_draw() > self.on_top(card)

    def discard_cost(self, card: Card) -> float:
        """Equity lost by discarding (negative when the graveyard is the better zone)."""
        return self.in_hand(card) - self.in_graveyard(card)

    def sacrifice_cost(self, card: Card) -> float:
        """Equity lost by sacrificing a permanent of ours: what our plan loses without it, its
        attacks and its mana, less what the card is worth in the graveyard (a token goes nowhere)."""
        value = 0.0
        if card.is_type("Creature"):
            slower = self.our_damage - max(0, card.power)
            value += self.base - self._equity(slower, self.their_damage, self.opponent_life)
        if _makes_mana(card):
            value += self._mana_lost(card)
        if value <= 0:  # nothing the race sees: the least a card of its cost is worth
            value = 0.01 + 0.004 * mana_value(card)
        token = bool(card.raw.get("isToken")) or "token" in str(card.definition.get("typeLine", "")).casefold()
        return value - (0.0 if token else self.in_graveyard(card))

    def _mana_lost(self, card: Card) -> float:
        """What a mana source in play is worth: a source more to a board without it, or the cards in
        hand that need a color no other source of ours makes."""
        others = [c for c in self.game.me.battlefield if c.id != card.id and _makes_mana(c)]
        held = sum(c.is_type("Land") for c in self.game.me.hand)
        left = frozenset().union(*map(_colors_made, others)) if others else frozenset()
        gone = _colors_made(card) - left
        stranded = [
            c for c in self.game.me.hand
            if not c.is_type("Land") and gone & set(re.findall(r"[WUBRG]", card_mana_cost(c).upper()))
        ]
        return max(self._source_value(len(others) + held), sum(self._in_hand(c) for c in stranded))

    # -- helpers ------------------------------------------------------------

    def _land_value(self) -> float:
        return self._source_value(self.lands)

    def _source_value(self, sources: int) -> float:
        """What one more mana source is worth beside `sources` of them."""
        spells = [c for c in self.game.me.hand if not c.is_type("Land")]
        needed = max((min(4, mana_value(c)) for c in spells), default=3)
        short = needed - sources
        if short > 0:
            return 0.06 + 0.02 * short
        return 0.03 if sources < 5 else 0.005

    def _reanimation_value(self, delay: float) -> float:
        targets = [
            c
            for p in (self.game.me, *self.game.opponents)
            for c in p.zone("graveyard")
            if c.is_type("Creature")
        ]
        if targets:
            return max(self.creature_on_battlefield(c, delay=delay) for c in targets)
        # Potential: a target may still reach the graveyard (discard, surveil, self-mill).
        library_targets = [c for c in self.plan.library if "creature" in card_tags(c)]
        if not library_targets:
            return 0.0
        best = max(self.creature_on_battlefield(c, delay=delay + 1) for c in library_targets)
        return 0.3 * best

    def _has_graveyard_target(self, card: Card | Mapping[str, Any]) -> bool:
        own = card.id if isinstance(card, Card) else None
        return any(c.is_type("Creature") and c.id != own for c in self.game.me.zone("graveyard"))

    def _redundant(self, card: Card | Mapping[str, Any], tags: Iterable[str]) -> bool:
        roles = set(tags) & self.redundant_roles
        if not roles:
            return False
        others = [c for c in self.game.me.hand if not (isinstance(card, Card) and c.id == card.id)]
        return any(roles & card_tags(c, self.patterns) for c in others)

    def _reveal_ready(self) -> bool:
        return self.plan.top_reveal and any(
            all(p in _text(c) for p in TOP_REVEAL) for c in self.game.me.battlefield
        )


def _colors_made(card: Card) -> frozenset[str]:
    return available_colors(card) | produced_colors(card)


def _makes_mana(card: Card) -> bool:
    """A land, or a permanent whose rules add mana (colorless too)."""
    return card.is_type("Land") or bool(produced_colors(card)) or any(
        str(node.get("kind", "")).casefold() == "addmana" for node in _ir_nodes(card.rules)
    )


def _ir_nodes(value: Any) -> Iterable[Mapping[str, Any]]:
    if isinstance(value, Mapping):
        yield value
        for child in value.values():
            yield from _ir_nodes(child)
    elif isinstance(value, list):
        for child in value:
            yield from _ir_nodes(child)


def _rules(card: Card | Mapping[str, Any]) -> list[Any]:
    if isinstance(card, Card):
        return card.rules
    rules = _definition_of(card).get("rules", [])
    return rules if isinstance(rules, list) else []


def _moves_to_battlefield(nodes: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [
        node
        for node in nodes
        if node.get("kind") == "moveCards"
        and isinstance(node.get("to"), Mapping)
        and node["to"].get("kind") == "battlefield"
    ]


def puts_hand_creature_onto_battlefield(card: Card | Mapping[str, Any]) -> bool:
    """IR: a choice of creature cards from our hand that a moveCards puts onto the battlefield."""
    nodes = list(_ir_nodes(_rules(card)))
    chosen = set()
    for node in nodes:
        if node.get("kind") != "chooseCards":
            continue
        pool = node.get("candidates") or node.get("from")
        zone = pool.get("zone") if isinstance(pool, Mapping) else None
        if isinstance(zone, Mapping) and zone.get("kind") == "hand":
            chosen.add(node.get("id"))
    return any(
        isinstance(move.get("cards"), Mapping) and move["cards"].get("decisionId") in chosen
        for move in _moves_to_battlefield(nodes)
    )


def reanimates_from_any_graveyard(card: Card | Mapping[str, Any]) -> bool:
    """IR: the card picks cards in any graveyard and puts them onto the battlefield."""
    nodes = list(_ir_nodes(_rules(card)))
    return bool(_moves_to_battlefield(nodes)) and any(
        node.get("kind") == "anyGraveyard" for node in nodes
    )


def _definition_of(card: Mapping[str, Any]) -> Mapping[str, Any]:
    definition = card.get("definition", card)
    return definition if isinstance(definition, Mapping) else card


def _cards_drawn(text: str) -> int:
    match = re.search(r'"drawcards".{0,160}?"value":\s*(\d+)', text)
    if match:
        return int(match.group(1))
    return 7 if "draw seven" in text else 0


def _name(card: Card | Mapping[str, Any]) -> str:
    if isinstance(card, Card):
        return card.name
    definition = card.get("definition", card)
    return str(definition.get("name", "")) if isinstance(definition, Mapping) else ""


def _power(card: Card | Mapping[str, Any]) -> int:
    if isinstance(card, Card):
        return max(0, card.power)
    definition = card.get("definition", card)
    try:
        return max(0, int(str(definition.get("power") or 0)))
    except ValueError:
        return 0


def _type_line(card: Card | Mapping[str, Any]) -> str:
    if isinstance(card, Card):
        return card.type_line
    definition = card.get("definition", card)
    return str(definition.get("typeLine", "")) if isinstance(definition, Mapping) else ""


def _card_types(card: Card | Mapping[str, Any]) -> list[str]:
    line = _type_line(card).split("—")[0]
    known = ("Artifact", "Creature", "Enchantment", "Instant", "Land", "Planeswalker", "Sorcery")
    return [t for t in known if t in line] + (["Kindred"] if "Kindred" in line else [])


def _is_any(card: Card | Mapping[str, Any], types: Sequence[str]) -> bool:
    line = _type_line(card)
    return any(t in line for t in types)

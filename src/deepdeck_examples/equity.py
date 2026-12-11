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

from .rule_language import declared_converters, zone_bonus
from .strategic_graph import PolicyPattern, card_tags, card_text, mana_value

RACE_SCALE = 4.0
"""Turns of margin that make a race about 76% decided; boards are static here, so keep it wide."""
NO_CLOCK = 12
"""Turns used for 'no clock': far enough to lose every race, close enough to compare."""
DRAW_DISCOUNT = 0.9
"""A card on top is drawn next turn: slightly worse than the same card in hand."""
REDUNDANCY = 0.5
"""The marginal value of a second card that fills the same role (insurance only)."""
REDUNDANT_ROLES = ("reanimate", "removal", "burn", "counterspell", "discard")
MAX_HAND = 7
"""Cards above it are discarded at our end step unless something converts them."""
DRAW_HORIZON = 2
"""Draws over which a converter still in the library can arrive in time."""
REVEAL_UNTIL_NONLAND = re.compile(r"reveal cards .{0,40}until .{0,30}nonland card")
LANDS_TO_BATTLEFIELD = re.compile(r"put (?:all |any number of )?land cards? from (?:your hand|it)")
LANDFALL_TOKEN = re.compile(r"whenever [^.]{0,60}\bland\b[^.]{0,40}enters.{0,200}create")
DISTINCT_LANDS = re.compile(r"(\w+) or more lands with different names")
DISCARD_PAYOFF = ("madness", "whenever you discard", "dredge")
NUMBER_WORDS = {
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
}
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
    ) -> None:
        self.game = game
        self.roles = roles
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
        self._converters: dict[str, tuple[float, str]] | None = None
        self._converter_cards: dict[str, Card | Mapping[str, Any]] = {}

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
        if REVEAL_UNTIL_NONLAND.search(_text(card)):
            cards, lands = self.expected_cards(card)
            value = max(value, self.cards_value(cards, lands)[0])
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
            value = max(value, chance * self.creature_on_battlefield(card, delay=1))
        if self.plan.graveyard_fuel:
            value += 0.01
            types = {t for c in self.game.me.zone("graveyard") for t in _card_types(c)}
            if set(_card_types(card)) - types:
                value += 0.02
        return value

    def remaining_library(self) -> list[Mapping[str, Any]]:
        """Our known deck minus the cards we have seen (never the hidden order)."""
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
        return remaining

    def mean_draw(self) -> float:
        """Mean value in hand of the cards still in our library (known deck minus seen)."""
        if self._mean_draw is not None:
            return self._mean_draw
        self._mean_draw = 0.0  # guards recursion through draw effects
        remaining = self.remaining_library()
        if remaining:
            values = [self.in_hand(card) for card in remaining]
            self._mean_draw = sum(values) / len(values)
        else:
            hand = [c for c in self.game.me.hand]
            self._mean_draw = sum(self.in_hand(c) for c in hand) / len(hand) if hand else 0.01
        return self._mean_draw

    # -- resource conversion ------------------------------------------------

    def expected_cards(self, card: Card | Mapping[str, Any]) -> tuple[float, float]:
        """(cards, lands) a draw or reveal effect is expected to put in hand.

        Reveal-until-nonland (Treasure Hunt): with L lands and K nonland cards
        left, L / (K + 1) lands come before the first nonland card.
        """
        text = _text(card)
        if REVEAL_UNTIL_NONLAND.search(text):
            remaining = self.remaining_library()
            lands = sum("Land" in _type_line(c) for c in remaining)
            lands_first = lands / (len(remaining) - lands + 1) if remaining else 0.0
            return lands_first + 1, lands_first
        drawn = float(_cards_drawn(text))
        remaining = self.remaining_library()
        share = (
            sum("Land" in _type_line(c) for c in remaining) / len(remaining) if remaining else 0.4
        )
        return drawn, drawn * share

    def converters(self) -> dict[str, tuple[float, str]]:
        """Each conversion kind: (P(we have it in time), the card providing it).

        1 on our battlefield, 0.8 in hand and castable next turn (0.4 later),
        the chance to draw it within DRAW_HORIZON draws from the library.
        """
        if self._converters is not None:
            return self._converters
        found: dict[str, tuple[float, str]] = {}

        def offer(kind: str, chance: float, card: Card | Mapping[str, Any] | None) -> None:
            if chance > found.get(kind, (0.0, ""))[0]:
                name = _name(card) if card is not None else "graveyard plan"
                found[kind] = (chance, name)
                if card is not None:
                    self._converter_cards[name] = card

        me = self.game.me
        remaining = self.remaining_library()
        sources: list[tuple[Card | Mapping[str, Any], float]] = [(c, 1.0) for c in me.battlefield]
        sources += [(c, 0.8 if mana_value(c) <= self.lands + 1 else 0.4) for c in me.hand]
        counts = Counter(_name(c) for c in remaining)
        for name, count in counts.items():
            chance = 1 - (1 - count / len(remaining)) ** DRAW_HORIZON
            sample = next(c for c in remaining if _name(c) == name)
            sources.append((sample, chance))
        for card, chance in sources:
            for kind in self._converter_kinds(card):
                offer(kind, chance, card)
        if self.plan.reanimation or self.plan.graveyard_fuel:
            offer("discardPayoff", 1.0, None)
        self._converters = found
        return found

    def _converter_kinds(self, card: Card | Mapping[str, Any]) -> set[str]:
        text = _text(card)
        kinds = declared_converters(self.roles, self.game, card)
        if "no maximum hand size" in text:
            kinds.add("noMaxHandSize")
        if LANDS_TO_BATTLEFIELD.search(text) and "onto the battlefield" in text:
            kinds.add("landsToBattlefield")
        if LANDFALL_TOKEN.search(text):
            kinds.add("landfallTokens")
        if any(p in text for p in DISCARD_PAYOFF):
            kinds.add("discardPayoff")
        return kinds

    def _landfall_value(self, lands: float) -> tuple[float, str]:
        """Equity of `lands` new lands through a landfall token maker (Field of the Dead)."""
        chance, name = self.converters().get("landfallTokens", (0.0, ""))
        if not chance or lands <= 0:
            return 0.0, ""
        names = {c.name for c in self.game.me.battlefield if c.is_type("Land")}
        threshold = 0
        match = DISTINCT_LANDS.search(_text(self._converter_cards[name]))
        if match:
            word = match.group(1)
            threshold = int(word) if word.isdigit() else NUMBER_WORDS.get(word, 7)
        # New lands are assumed to carry new names: tokens start once the count is met.
        tokens = max(0.0, min(lands, len(names) + lands - threshold + 1)) if threshold else lands
        if tokens <= 0:
            return 0.0, f"{name}: {len(names)}/{threshold} distinct lands, no token yet"
        faster = self._equity(self.our_damage + 2 * tokens, self.their_damage, self.opponent_life)
        delayed = faster - (faster - self.base) * 0.25  # tokens attack next turn
        note = f"{name}: {len(names)}/{threshold} distinct lands, {tokens:.1f} zombies"
        return chance * max(0.0, delayed - self.base), note if threshold else name

    def cards_value(
        self, cards: float, lands: float, *, hand_after: int | None = None
    ) -> tuple[float, list[str]]:
        """Equity of `cards` new cards in hand (`lands` of them lands), by their best conversion.

        Cards beyond the maximum hand size are discarded at the end step: worth
        their graveyard use only, unless we have no maximum hand size or a
        converter puts the lands onto the battlefield first (then landfall).
        """
        if cards <= 0:
            return 0.0, []
        convert = self.converters()
        mean = self.mean_draw()
        hand = len(self.game.me.hand) - 1 if hand_after is None else hand_after
        room = max(0.0, MAX_HAND - hand)
        kept = min(cards, room)
        over = cards - kept
        no_max, no_max_name = convert.get("noMaxHandSize", (0.0, ""))
        payoff, _ = convert.get("discardPayoff", (0.0, ""))
        over_value = no_max * mean + (1 - no_max) * payoff * 0.3 * mean
        value = kept * mean + over * over_value
        notes = [f"expected {cards:.1f} cards ({lands:.1f} lands)"]
        if over > 0.05:
            notes.append(
                f"{over:.1f} above hand size" + (f", kept by {no_max_name}" if no_max else "")
            )
        dump, dump_name = convert.get("landsToBattlefield", (0.0, ""))
        if dump and lands > 0:
            landfall, why = self._landfall_value(lands)
            per_land = 0.02 + landfall / lands
            usual = kept * mean + over * over_value
            # With the converter, lands go to the battlefield and the rest is discarded.
            converted = lands * per_land + (cards - lands) * payoff * 0.3 * mean
            # The converter is optional: use it only when it beats keeping the cards.
            value = (1 - dump) * usual + dump * max(usual, converted)
            notes.append(f"lands to battlefield via {dump_name} (P {dump:.0%})")
            if why:
                notes.append(why)
        return value, notes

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

    # -- helpers ------------------------------------------------------------

    def _land_value(self) -> float:
        spells = [c for c in self.game.me.hand if not c.is_type("Land")]
        needed = max((min(4, mana_value(c)) for c in spells), default=3)
        short = needed - self.lands
        if short > 0:
            return 0.06 + 0.02 * short
        return 0.03 if self.lands < 5 else 0.005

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

    def _redundant(self, card: Card | Mapping[str, Any], tags: Iterable[str]) -> bool:
        roles = set(tags) & set(REDUNDANT_ROLES)
        if not roles:
            return False
        others = [c for c in self.game.me.hand if not (isinstance(card, Card) and c.id == card.id)]
        return any(roles & card_tags(c, self.patterns) for c in others)

    def _reveal_ready(self) -> bool:
        return self.plan.top_reveal and any(
            all(p in _text(c) for p in TOP_REVEAL) for c in self.game.me.battlefield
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

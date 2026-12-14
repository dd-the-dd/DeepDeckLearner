"""How a game is won, and how much of a win one threat is, in absolute terms.

A player loses at 0 life, at 10 poison counters (CR 704.5c), when they must draw from an empty library
(CR 704.5b), or, in Commander, after 21 combat damage from one commander (CR 903.10a). Each is an
*axis*: a threshold the opponent's resource must reach. A threat moves one or more axes, once (burn,
a mill spell, a poison spell) and per turn (an attacker, an infect or toxic body, a repeating mill
trigger).

`impact` measures a threat by itself, never against the deck's biggest one: the largest share of an
axis it delivers alone, unopposed, counting `CLOCK_HITS` turns of its per-turn effect. A 1/1 is
3/20 = 0.15, a 3/3 0.45, Marit Lage 1, a 1/1 infect 3/10 = 0.3, ten cards milled 10/53 of a 60-card
library. A card that moves no axis is not a threat.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

LIFE = 20
COMMANDER_LIFE = 40
POISON = 10
COMMANDER_DAMAGE = 21
OPENING_HAND = 7
CLOCK_HITS = 3
"""Per-turn effects counted in `impact`: the turns a threat installed now keeps hitting before the
game is usually decided (a creature cast on turn 3 attacks on turns 4, 5 and 6)."""


@dataclass(frozen=True)
class WinTargets:
    """The opponent's thresholds: their life, poison and library (cards they can still draw)."""

    life: float = LIFE
    poison: float = POISON
    library: float = 60 - OPENING_HAND
    commander_damage: float | None = None
    """21 in Commander (one commander's combat damage), None elsewhere."""
    commanders: frozenset[str] = field(default_factory=frozenset)

    @classmethod
    def for_deck(cls, deck_size: int, commanders: Sequence[str] = ()) -> WinTargets:
        """The opponent is assumed to play a deck of the same size and format as mine."""
        library = max(1, deck_size - OPENING_HAND)
        if commanders:
            return cls(COMMANDER_LIFE, POISON, library, COMMANDER_DAMAGE, frozenset(commanders))
        return cls(LIFE, POISON, library)


@dataclass(frozen=True)
class Push:
    """What a threat does to the opponent's axes: `once` on the turn it lands, `per_turn` each turn after."""

    life: float = 0.0
    poison: float = 0.0
    mill: float = 0.0

    def __add__(self, other: Push) -> Push:
        return Push(self.life + other.life, self.poison + other.poison, self.mill + other.mill)

    def scaled(self, k: float) -> Push:
        return Push(self.life * k, self.poison * k, self.mill * k)

    def any(self) -> bool:
        return self.life > 0 or self.poison > 0 or self.mill > 0


def share(push: Push, targets: WinTargets) -> float:
    """The largest fraction of one axis `push` delivers (axes do not add: each is its own way to win)."""
    return max(push.life / targets.life, push.poison / targets.poison, push.mill / targets.library)


def impact(once: Push, per_turn: Push, targets: WinTargets, hits: int = CLOCK_HITS) -> float:
    """The threat's absolute size: the share of a win it delivers alone in `hits` turns, at most 1."""
    return min(1.0, share(once + per_turn.scaled(hits), targets))


def combat_push(power: float, keywords: frozenset[str], toxic: float = 0.0) -> Push:
    """One unblocked hit: infect deals poison instead of damage (CR 702.90b), toxic adds poison (CR 702.164)."""
    if power <= 0:
        return Push()
    if "infect" in keywords:
        return Push(poison=power + toxic)
    return Push(life=power, poison=toxic)


def toxic_of(rules: Sequence[Any]) -> float:
    """Toxic N from the IR (`keywordAbility` toxic with its count)."""
    total = 0.0
    for rule in rules or []:
        if not isinstance(rule, Mapping):
            continue
        abilities = [rule.get("ability")] if rule.get("kind") == "keywordAbility" else \
            list(rule.get("abilities") or []) if rule.get("kind") == "keywordAbilityGroup" else []
        for ability in abilities:
            if isinstance(ability, Mapping) and ability.get("kind") == "toxic":
                count = ability.get("count")
                value = count.get("value") if isinstance(count, Mapping) else count
                try:
                    total += float(value or 1)
                except (TypeError, ValueError):
                    total += 1.0
    return total

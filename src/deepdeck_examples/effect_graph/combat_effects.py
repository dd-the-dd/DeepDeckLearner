"""What an effect tied to a block can do to the damage of the combat, read from the net.

The combat bound (`combat_bound.py`) is the damage that gets through a block declaration when both
players then only pass. Two shapes may change it beyond the block primitives: a trigger a block
feeds ("whenever this blocks", "becomes blocked"), and a move that reads an attacker as blocked.
Each function here says that such an effect is bounded (None), or why it is not (a short name,
the end of the abstention's reason):

| Shape | Why it is bounded | Function |
|---|---|---|
| a forced block trigger that changes power, adds toughness, puts counters, or moves the defender's life | the net resolves it before damage and the bound reads its places | `block_trigger` |
| a move of mine that I may make (a spell, an ability) | I may pass instead: what I am sure to deal stays | `own_option` |
| an ability that resolves from a trigger | only what feeds the trigger can fire it (`block_trigger` when a block does) | `waits_on` |
| a move that writes nothing the damage depends on (life gained, a card drawn) | no damage weight reads it, nor does anything it forces | `inert` |
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from .petri import Expr, Lin, PetriNet, Transition, expr_reads

COMBAT_PLACES = ("atk:", "struck:", "pair:", "owedA:", "owedB:", "owedH:", "blockedKind:", "blocking:", "firstB:",
                 "help:", "helped:", "helpTough:", "fallen:", "gone:", "marked:", "carried:", "pool:", "split:",
                 "dmg:", "dmgEach:", "doom:", "swept:", "phase:", "Alive:", "Lost:", "trig:", "held:")
"""Places that are the combat, the turn or a pending effect: a move that writes one is never `inert`."""
CONTROL_RESETS = ("drawing:", "drawWaits:")
"""The places the control net makes moves reset (a draw in progress, a draw that waits on the stack)."""
OPTIONS = frozenset({"cast", "activate", "mana"})
"""The moves a player makes only if it wants to."""
POWER = ("boost:", "boostEot:", "powerEot:", "ctr:", "mctr:")
"""Bonus places a block trigger may add to or take from: the damage weights read them."""
TOUGHNESS = ("tough:", "toughEot:")
"""Bonus places a block trigger may only add to: a creature it shrinks may die before damage."""


def writes(t: Transition) -> list[str]:
    """Every place `t` changes."""
    return [*(p for p, _ in t.inputs), *(p for p, _ in t.outputs), *t.resets, *(p for arc in t.transfers for p in arc)]


def touches(t: Transition) -> set[str]:
    """Every place that decides whether `t` fires, or how much it moves."""
    weights: list[Expr] = [*(w for _, w in (*t.inputs, *t.reads, *t.outputs)), *(g.rhs for g in t.guards)]
    places = {p for p, _ in (*t.inputs, *t.reads)} | {g.place for g in t.guards} | {p for p, _ in t.transfers}
    return places.union(*(expr_reads(w) for w in weights))


def own_option(t: Transition, player: str) -> bool:
    """A move `player`, the attacker, may leave out: what it is sure to deal by passing stays."""
    return t.side == player and t.kind in OPTIONS and not t.urgent


def waits_on(t: Transition) -> str | None:
    """The trigger place (`trig:`) an ability resolves from, None for any other move."""
    return next((p for p, _ in t.inputs if p.startswith("trig:")), None) if t.kind == "trigger" else None


class CombatEffects:
    """The effects tied to `player`'s combat. `read`: the places its damage weights read."""

    def __init__(self, net: PetriNet, player: str, read: Iterable[str]) -> None:
        self.net = net
        self.player = player
        self.defender = next(p for p in net.players if p != player)
        self.read = frozenset(read)
        self.fed: dict[str, dict[str, float]] = {}
        """The trigger places the blocks feed that are bounded (`block_trigger`), and the constant
        bonuses one token of each gives (place -> amount)."""
        self.poison = f"poison:{self.defender}"
        self._triggers: dict[str, str | None] = {}
        self._inert: dict[str, bool] = {}
        self._consumers: dict[str, list[Transition]] = defaultdict(list)
        self._forced: dict[str, list[Transition]] = defaultdict(list)
        for t in net.transitions.values():
            for place in dict.fromkeys(p for p, _ in t.inputs if p.startswith("trig:")):
                self._consumers[place].append(t)
            # what happens with no player's say; the defender losing the game is no less damage
            if (t.urgent or t.kind == "draw") and not (t.kind == "lose" and t.side == self.defender):
                for place in touches(t):
                    self._forced[place].append(t)

    def inert(self, place: str) -> bool:
        """The damage of this combat does not depend on `place`: no damage weight reads it, it is
        no place of the combat, and every forced move that looks at it (a state-based action, a
        draw) writes only inert places. The defender's poison counters are damage themselves."""
        known = self._inert.get(place)
        if known is not None:
            return known
        self._inert[place] = True  # met again on the way, it adds nothing
        if place != self.poison and place not in self.read and not place.startswith(COMBAT_PLACES) and place not in self.net.resolvers and \
                all(self.inert(p) for t in self._forced.get(place, ()) for p in writes(t)):
            return True
        # an answer that leaned on this place being inert may be wrong: it is asked again
        self._inert = {p: held for p, held in self._inert.items() if not held}
        self._inert[place] = False
        return False

    def turns_on(self, place: str) -> bool:
        """A forced move waits on a count of `place` (a guard, a token it takes or reads) and changes
        what the damage depends on: a keyword gained at so many poison counters. One that only
        reads the count for an amount (proliferate) fires for another reason."""
        return any((any(place == g.place or place in expr_reads(g.rhs) for g in t.guards)
                    or any(p == place for p, _ in (*t.inputs, *t.reads)))
                   and any(p != place and not self.inert(p) for p in writes(t)) for t in self._forced.get(place, ()))

    def forces(self, place: str) -> bool:
        """A trigger waiting on `place` resolves by itself."""
        return any(t.urgent for t in self._consumers.get(place, ()))

    def block_trigger(self, place: str) -> str | None:
        """Why the trigger a block feeds at `place` is not bounded, None when it is: the net
        resolves it with nobody's say (urgent), it costs nothing, and all it does is linear on
        the places the bound reads: power up or down, toughness up, counters, life a player gains
        (mine changes no damage), life the defender loses, poison counters it gets. Anything else it writes must be `inert`."""
        if place not in self._triggers:
            self._triggers[place] = self._block_trigger(place)
        return self._triggers[place]

    def _block_trigger(self, place: str) -> str | None:
        moves = self._consumers.get(place, [])
        if not any(t.outputs for t in moves):
            return "unread"  # an effect the net does not have
        for t in moves:
            if not t.urgent:
                return "choice"
            if t.generic is not None or t.transfers or any(p != place for p, _ in t.inputs) or \
                    any(not p.startswith(CONTROL_RESETS) for p in t.resets):
                return "cost"
            for target, weight in t.outputs:
                if target.startswith(TOUGHNESS):
                    amount = weight.constant()
                    if amount is None:
                        return "notLinear"
                    if amount < 0:
                        return "shrink"
                elif target.startswith((*POWER, "lifeGained:")) or target in (f"lifeLost:{self.defender}", self.poison):
                    if not isinstance(weight, Lin):
                        return "notLinear"
                elif not self.inert(target):
                    return target.split(":", 1)[0]
        # the first move: the one for a creature alone of its kind (`self_pumps_shared`)
        self.fed[place] = {p: w.constant() or 0.0 for p, w in moves[0].outputs if p.startswith((*POWER, *TOUGHNESS))}
        return None

    def blocked_effect(self, t: Transition) -> str | None:
        """Why move `t`, which reads an attacker of `player` as blocked, may change the damage;
        None when it cannot. (An ability that waits on a trigger: see `waits_on`.)"""
        if own_option(t, self.player):
            return None
        if not t.outputs:
            return "unread"  # an effect the net does not have (a prevention, say)
        for place in writes(t):
            if place.startswith(CONTROL_RESETS) or self.inert(place):
                continue
            if place.startswith(("pair:", "blockedKind:")):
                return "moved" if any(p.startswith("pair:") for p, _ in t.outputs) else "removed"
            return place.split(":", 1)[0]
        return None

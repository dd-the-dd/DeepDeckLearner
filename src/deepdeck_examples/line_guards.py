"""Play the lines the effect graph found: guards on pieces that lose themselves as they enter.

The graph marks a card whose own enter trigger loses it (`walker.rider`: Phyrexian Dreadnought is
sacrificed unless twelve power is sacrificed), and the line search pairs it with what saves it
(`LineSearch.rider_lines`):

- an **unlocker** in play first: a card that stops enter triggers (Torpor Orb, Karn) or turns
  the death into damage (a death-trigger converter);
- a **helper** cast in response, the trigger on the stack: a fling (Self-Destruct) or a card
  that draws off the sacrificed power.

`GuardedAgent` is the Forge reference agent with two changes read from these guards and nothing
else, so no card is named in the code:

1. it never casts a guarded card while no unlocker is in play and no helper can be cast after it
   with the mana left;
2. holding a guarded card (in hand) with no unlocker in play, it casts an unlocker the turn it can,
   unless the reference plays its land first.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from deepdeck_agent import Action, Decision, DecisionResult, Game

from .forge_reference import ForgeReferenceAgent

UNLOCK_FAMILIES = frozenset({"stopper", "deathTrigger"})
"""Rider-line families whose piece must be in play before the guarded card enters."""
HELP_FAMILIES = frozenset({"fling", "powerToCards"})
"""Rider-line families whose piece is cast in response to the guarded card's trigger."""


@dataclass(frozen=True)
class Guard:
    card: str
    unlockers: frozenset[str]
    helpers: tuple[tuple[str, int], ...]
    """(card, its mana total), cast in response."""
    cost: int
    """The guarded card's own mana total."""


def read_guards(cards: Sequence[Mapping[str, Any]]) -> dict[str, Guard]:
    """Guards of one deck, from its compiled cards (one entry per physical card, with `rules`)."""
    from .effect_graph import build_effect_graph
    from .effect_graph.line_odds import cost_total
    from .effect_graph.lines import LineSearch

    deck = [dict(c) for c in cards if c.get("rules")]
    if not deck:
        return {}
    search = LineSearch(build_effect_graph(deck), "me", definitions=deck)
    unlock: dict[str, set[str]] = {}
    helpers: dict[str, dict[str, int]] = {}
    for node in search.rider_lines():
        name = node.goal[0]
        for group in node.groups:
            if group.role in UNLOCK_FAMILIES:
                unlock.setdefault(name, set()).update(a.card for a in group.alternatives)
            elif group.role in HELP_FAMILIES:
                helpers.setdefault(name, {}).update({a.card: cost_total(a.cost) for a in group.alternatives})
    return {name: Guard(name, frozenset(unlock.get(name, ())), tuple(sorted(helpers.get(name, {}).items())),
                        cost_total(search.cost(name)))
            for name in set(unlock) | set(helpers)}


_CACHE: dict[tuple[str, ...], dict[str, Guard]] = {}


def guards_for(cards: Sequence[Mapping[str, Any]]) -> dict[str, Guard]:
    key = tuple(sorted(str(c.get("name")) for c in cards))
    if key not in _CACHE:
        _CACHE[key] = read_guards(cards)
    return _CACHE[key]


def ready(guard: Guard, in_play: Iterable[str], hand: Iterable[str], mana: int) -> bool:
    """The guarded card may be cast: an unlocker is in play, or a helper in hand can follow it."""
    if guard.unlockers & set(in_play):
        return True
    held = set(hand)
    return any(card in held and guard.cost + cost <= mana for card, cost in guard.helpers)


class GuardedAgent(ForgeReferenceAgent):
    """`ForgeReferenceAgent` that plays the guards of the graph's rider lines (module docstring)."""

    def __init__(self, *args: Any, cards: Sequence[Mapping[str, Any]] | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.guards: dict[str, Guard] = guards_for(cards) if cards else {}
        self.held = 0
        """Casts of a guarded card withheld."""
        self.unlocked = 0
        """Unlockers cast in place of the reference's choice."""

    def use_deck(self, cards: Sequence[Mapping[str, Any]]) -> None:
        self.guards = guards_for(cards)

    async def on_game_start(self, game: Game, known_deck: list[dict[str, object]]) -> None:
        await super().on_game_start(game, known_deck)
        if not self.guards and any(isinstance(c, Mapping) and c.get("rules") for c in known_deck):
            self.use_deck(known_deck)

    def _name(self, decision: Decision, action: Action) -> str | None:
        card = decision.card_for(action)
        return card.name if card is not None else None

    def _blocked(self, decision: Decision, action: Action) -> bool:
        if action.kind != "castSpell":
            return False
        guard = self.guards.get(self._name(decision, action) or "")
        if guard is None:
            return False
        me = decision.game.me
        return not ready(guard, (c.name for c in me.battlefield), (c.name for c in me.hand),
                         me.available_mana_count)

    def _strategic_actions(self, decision: Decision) -> list[Action]:  # type: ignore[override]
        actions = super()._strategic_actions(decision)
        if not self.guards:
            return actions
        kept = [a for a in actions if not self._blocked(decision, a)]
        if len(kept) < len(actions):
            self.held += 1
        return kept or actions

    async def choose_priority(self, decision: Decision) -> DecisionResult:
        selected = await super().choose_priority(decision)
        if not self.guards or not decision.game.is_my_turn:
            return selected
        me = decision.game.me
        in_play = {c.name for c in me.battlefield}
        hand = {c.name for c in me.hand}
        waiting = [g for g in self.guards.values() if g.card in hand and g.unlockers and not g.unlockers & in_play]
        if not waiting:
            return selected
        chosen = selected if isinstance(selected, Action) else None
        if chosen is not None and (chosen.kind == "playLand" or self._name(decision, chosen) in waiting[0].unlockers):
            return selected
        wanted = set().union(*(g.unlockers for g in waiting))
        unlock = next((a for a in decision.actions if a.kind == "castSpell" and self._name(decision, a) in wanted),
                      None)
        if unlock is None:
            return selected
        self.unlocked += 1
        return unlock

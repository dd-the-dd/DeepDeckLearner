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
   unless the reference plays its land first;
3. its land drop is the land model's pick (`pick_land`) when the deck has a names payoff, a rebuy
   land or a copy combo: fresh names for Field of the Dead, a rebuy land only once it enters
   untapped (Mystic Sanctuary's three other Islands), Thespian's Stage after Dark Depths;
4. a tutor that puts a guarded card onto the battlefield from the library (a card selection whose
   source is one of the guard's tutors) takes an unlocker, another card, or nothing instead while
   the guard is not ready;
5. a line timed "unblocked" (`Node.timing`: a creature that sacrifices itself on its own combat
   damage, pumped by a pitch spell, Cacophony Scamp and Blazing Shoal) is played in combat: the
   creature attacks while the pump and a pitch card are in hand, the pump waits for blockers and
   goes on the unblocked creature with the biggest pitch, and the sacrifice is taken once pumped.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from deepdeck_agent import Action, Decision, DecisionResult, Game

from .card_sets import admits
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
    tutors: frozenset[str] = frozenset()
    """Cards that put it onto the battlefield from the library (Urza's Saga): their choice is guarded."""


def read_guards(cards: Sequence[Mapping[str, Any]]) -> dict[str, Guard]:
    """Guards of one deck, from its compiled cards (one entry per physical card, with `rules`)."""
    from .effect_graph import build_effect_graph
    from .effect_graph.line_odds import cost_total
    from .effect_graph.lines import LineSearch

    deck = [dict(c) for c in cards if c.get("name")]
    if not any(c.get("rules") for c in deck):  # basic lands may carry no rules: keep them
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
                        cost_total(search.cost(name)), frozenset(search.tutors(name)))
            for name in set(unlock) | set(helpers)}


@dataclass(frozen=True)
class CombatLine:
    """A line whose pump waits for blockers (`Node.timing == "unblocked"`)."""

    attackers: frozenset[str]
    pump: str
    fodder: frozenset[str]
    """The pitch cards worth the pump (within half of the biggest)."""


def read_combat_lines(cards: Sequence[Mapping[str, Any]]) -> list[CombatLine]:
    from .effect_graph import build_effect_graph
    from .effect_graph.lines import LineSearch

    deck = [dict(c) for c in cards if c.get("name")]
    if not any(c.get("rules") for c in deck):
        return []
    lines = []
    for node in LineSearch(build_effect_graph(deck), "me", definitions=deck).pump_lines():
        if node.timing != "unblocked":
            continue
        roles = {g.role: g for g in node.groups}
        if "pump" in roles and "pitch" in roles:
            lines.append(CombatLine(frozenset(node.goal), roles["pump"].alternatives[0].card,
                                    frozenset(a.card for a in roles["pitch"].alternatives)))
    return lines


_COMBAT: dict[tuple[str, ...], list[CombatLine]] = {}


def combat_lines_for(cards: Sequence[Mapping[str, Any]]) -> list[CombatLine]:
    key = tuple(sorted(str(c.get("name")) for c in cards))
    if key not in _COMBAT:
        _COMBAT[key] = read_combat_lines(cards)
    return _COMBAT[key]


def unblocked_attackers(game: Game) -> set[str]:
    """Instance ids of my attacking creatures no blocker is declared on (after the blockers step began)."""
    combat = game.raw.get("combat") or {}
    blocked: set[str] = set()
    for block in combat.get("blockers") or []:
        for key in ("attackerId", "blockedAttackerId"):
            if block.get(key):
                blocked.add(str(block[key]))
        blocked.update(str(i) for i in block.get("attackerIds") or [])
    return {str(a.get("attackerId")) for a in combat.get("attackers") or [] if a.get("attackerId")} - blocked


def read_land_play(cards: Sequence[Mapping[str, Any]]) -> Any:
    """The deck's land play-out (`land_play.LandPlay`) when it has a land engine, a names payoff or a
    rebuy land: the agent then picks its land drop as the model plays it out."""
    from .effect_graph import build_effect_graph
    from .effect_graph.lines import LineSearch

    deck = [dict(c) for c in cards if c.get("name")]
    if not any(c.get("rules") for c in deck):  # basic lands may carry no rules: keep them
        return None
    play = LineSearch(build_effect_graph(deck), "me", definitions=deck).land_engine().play_out
    return play if (play.fields or play.rebuyers or play.gates) else None


_CACHE: dict[tuple[str, ...], dict[str, Guard]] = {}
_LANDS: dict[tuple[str, ...], Any] = {}


def land_play_for(cards: Sequence[Mapping[str, Any]]) -> Any:
    key = tuple(sorted(str(c.get("name")) for c in cards))
    if key not in _LANDS:
        _LANDS[key] = read_land_play(cards)
    return _LANDS[key]


def pick_land(play: Any, options: Sequence[str], in_play: Sequence[str], graveyard: Sequence[str]) -> str | None:
    """The land drop among `options` (names): a rebuy land that enters untapped with a target in the
    graveyard first; a rebuy land that would enter tapped (its trigger lost) last; else the model's
    own pick (`LandPlay._land`: the names payoff, fresh names, untapped lands)."""
    from collections import Counter

    held = [n for n in options if n in play.deck.lands]
    if not held:
        return None
    for name in held:
        rebuy = play.rebuyers.get(name)
        if rebuy and not play.enters_tapped(name, list(in_play)) \
                and any(g in play.spells and play._match(g, rebuy["filter"]) for g in graveyard):
            return name
    wasted = {n for n in held if n in play.rebuyers and play.rebuyers[n]["untapped"]
              and play.enters_tapped(n, list(in_play))}
    pool = [u for n in in_play for u in play.deck.lands.get(n, ())]
    choice: str | None = play._land(Counter(n for n in held if n not in wasted) or Counter(held), list(in_play),
                                    pool, False)
    return choice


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
        self.lands: Any = land_play_for(cards) if cards else None
        self.relanded = 0
        """Land drops changed to the model's pick."""
        self.combat: list[CombatLine] = combat_lines_for(cards) if cards else []
        self.pumped: set[str] = set()
        """Instance ids pumped this game by a combat line."""
        self.combat_moves = [0, 0, 0]
        """Combat line moves that differ from the reference: [attacks declared, pumps cast, sacrifices taken]."""
        self.held = 0
        """Casts of a guarded card withheld."""
        self.unlocked = 0
        """Unlockers cast in place of the reference's choice."""
        self.searched = 0
        """Tutor choices turned away from a guarded card."""

    def use_deck(self, cards: Sequence[Mapping[str, Any]]) -> None:
        self.guards = guards_for(cards)
        self.lands = land_play_for(cards)
        self.combat = combat_lines_for(cards)

    async def on_game_start(self, game: Game, known_deck: list[dict[str, object]]) -> None:
        await super().on_game_start(game, known_deck)
        self.pumped = set()
        if not self.guards and any(isinstance(c, Mapping) and c.get("rules") for c in known_deck):
            self.use_deck(known_deck)

    def _name(self, decision: Decision, action: Action) -> str | None:
        card = decision.card_for(action)
        return card.name if card is not None else None

    def _blocked(self, decision: Decision, action: Action) -> bool:
        if action.kind != "castSpell":
            return False
        name = self._name(decision, action) or ""
        if any(line.pump == name for line in self.combat):
            return self._pump_target(decision, action) is None
        guard = self.guards.get(name)
        if guard is None:
            return False
        me = decision.game.me
        return not ready(guard, (c.name for c in me.battlefield), (c.name for c in me.hand),
                         me.available_mana_count)

    def _strategic_actions(self, decision: Decision) -> list[Action]:  # type: ignore[override]
        actions = super()._strategic_actions(decision)
        if not self.guards and not self.combat:
            return actions
        kept = [a for a in actions if not self._blocked(decision, a)]
        if len(kept) < len(actions):
            self.held += 1
        return kept or actions

    # -- combat lines ---------------------------------------------------------------------

    def _pump_target(self, decision: Decision, action: Action) -> str | None:
        """The pump's target when it may be cast now: my blockers step, an unblocked attacker of the line."""
        game = decision.game
        if not game.is_my_turn or game.step != "declareBlockers":
            return None
        name = self._name(decision, action)
        free = unblocked_attackers(game)
        for ident in _target_ids(action.raw.get("targets")):
            card = game.card(ident)
            if ident in free and card is not None and any(
                    line.pump == name and card.name in line.attackers for line in self.combat):
                return ident
        return None

    def _armed(self, game: Game, attacker: str) -> bool:
        """The pump and a pitch card worth it are in hand for this attacker's line."""
        hand = [c.name for c in game.me.hand]
        return any(attacker in line.attackers and line.pump in hand
                   and any(n in line.fodder and (n != line.pump or hand.count(n) > 1) for n in hand)
                   for line in self.combat)

    def _combat_pump(self, decision: Decision) -> Action | None:
        options = [(a, t) for a in decision.actions if a.kind == "castSpell"
                   and (t := self._pump_target(decision, a)) is not None]
        if not options:
            return None
        best, target = max(options, key=lambda o: int(o[0].raw.get("decisions", {}).get("alternativeExiledManaValue")
                                                       or o[0].raw.get("decisions", {}).get("xValue") or 0))
        pitched = decision.game.card(str(best.raw.get("decisions", {}).get("alternativeExileCard") or ""))
        lines = [line for line in self.combat if line.pump == self._name(decision, best)]
        if pitched is not None and not any(pitched.name in line.fodder for line in lines):
            return None  # a small pitch: keep the pump for a card worth it
        self.pumped.add(target)
        self.combat_moves[1] += 1
        return best

    async def choose_attackers(self, decision: Decision) -> DecisionResult:
        selected = await super().choose_attackers(decision)
        if not self.combat:
            return selected
        for action in decision.actions:
            card = decision.game.card(action.attacker_id) if action.kind == "declareAttacker" else None
            if card is not None and self._armed(decision.game, card.name):
                if not (isinstance(selected, Action) and selected.id == action.id):
                    self.combat_moves[0] += 1
                return action
        return selected

    async def choose_priority(self, decision: Decision) -> DecisionResult:
        if self.combat:
            pump = self._combat_pump(decision)
            if pump is not None:
                return pump
        selected = await super().choose_priority(decision)
        chosen_action = selected if isinstance(selected, Action) else None
        if self.lands is not None and chosen_action is not None and chosen_action.kind == "playLand":
            selected = self._land_drop(decision, chosen_action)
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

    async def choose_resolution(self, decision: Decision) -> DecisionResult:
        selected = await super().choose_resolution(decision)
        if self.pumped and decision.raw.get("sourceCardInstanceId") in self.pumped:
            take = next((a for a in decision.actions
                         if (a.raw.get("decisions") or {}).get("performOptionalAction") is True), None)
            if take is not None:
                if not (isinstance(selected, Action) and selected.id == take.id):
                    self.combat_moves[2] += 1
                return take
        choice = decision.choice or {}
        ids = list(getattr(selected, "card_instance_ids", None) or [])
        source = _source_name(decision)
        if not self.guards or choice.get("kind") != "cardSelection" or not ids or not source:
            return selected
        me = decision.game.me
        in_play, hand = [c.name for c in me.battlefield], [c.name for c in me.hand]
        blocked = {g.card for g in self.guards.values() if source in g.tutors
                   and not ready(g, in_play, hand, me.available_mana_count)}
        names = {i: (card.name if (card := decision.game.card(i)) is not None else "") for i in
                 [str(v) for v in choice.get("candidateCardInstanceIds") or []]}
        if not blocked or not any(names.get(i) in blocked for i in ids):
            return selected
        wanted = set().union(*(g.unlockers for g in self.guards.values() if g.card in blocked))
        others = [i for i, n in names.items() if n and n not in blocked and i not in ids]
        others.sort(key=lambda i: names[i] not in wanted)
        kept = [i for i in ids if names.get(i) not in blocked]
        need = max(0, int(choice.get("minimum", 0)))
        while len(kept) < max(need, len(ids) if others else need) and others:
            kept.append(others.pop(0))
        if len(kept) < need or not admits(choice, kept):
            return selected
        self.searched += 1
        return decision.choose_cards(*kept)


    def _land_drop(self, decision: Decision, reference: Action) -> Action:
        """The reference plays a land: play the one the land model picks (names, rebuy condition)."""
        options = {self._name(decision, a): a for a in decision.actions if a.kind == "playLand"}
        me = decision.game.me
        pick = pick_land(self.lands, [n for n in options if n], [c.name for c in me.battlefield if c.is_type("Land")],
                         [c.name for c in me.zone("graveyard")])
        action = options.get(pick) if pick else None
        if action is None or self._name(decision, reference) == pick:
            return reference
        self.relanded += 1
        return action


def _source_name(decision: Decision) -> str:
    """The card whose ability asks: the decision's `sourceCard`, else its options' card."""
    raw = decision.raw.get("sourceCard")
    if isinstance(raw, Mapping):
        inner = raw.get("definition")
        definition: Mapping[str, Any] = inner if isinstance(inner, Mapping) else raw
        if definition.get("name"):
            return str(definition["name"])
    source = decision.raw.get("sourceCardInstanceId")
    card = decision.game.card(str(source)) if source else None
    if card is None and decision.actions:
        card = decision.card_for(decision.actions[0])
    return card.name if card is not None else ""


def _target_ids(value: Any) -> list[str]:
    """Every `instanceId` named in an action's targets, whatever its nesting."""
    if isinstance(value, Mapping):
        found = [str(value["instanceId"])] if value.get("instanceId") else []
        return found + [i for v in value.values() for i in _target_ids(v)]
    if isinstance(value, list):
        return [i for v in value for i in _target_ids(v)]
    return []

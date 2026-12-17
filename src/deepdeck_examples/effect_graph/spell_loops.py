"""Spell loops: an instant or sorcery cast again and again, its card coming back to hand each time.

Archaeomancer, Ghostly Flicker and Zaffai and the Tempests: Zaffai lets its controller cast an instant
or sorcery from hand without paying its mana cost once each turn. Ghostly Flicker, cast that way,
exiles Archaeomancer and Zaffai and returns them: both are new objects (CR 400.7), so the new Zaffai's
once-each-turn permission is unused, and the new Archaeomancer's enter trigger returns Ghostly Flicker,
now in the graveyard, to hand. The board is as before plus one spell cast: an unbounded storm count,
unbounded cast triggers and enter triggers. `loops.LoopFinder` searches the activated abilities of
permanents; this searches that other family.

Everything is read from the Rule IR (`rules`), never from card names (`read`):

- a spell: an instant or sorcery, its `spellAbility` effects and its mana value;
- a casting permission: a static `castingPermission` from hand without paying the mana cost, at most
  once each turn per object (`onceEachTurn`) or not;
- a flicker: `exilePermanent` binding the exiled objects, then `moveCards` of those `boundObjects` to
  the battlefield: each leaves and enters as a new object (untapped, permission unused);
- a regrowth: `moveCards` from my graveyard to my hand (Archaeomancer's enter trigger);
- the triggers of an object's own entering or leaving, and `spellCast` triggers of my permanents (a
  trigger with a condition is left out: "if it was bargained" does not hold for a flickered object);
- damage to each opponent (Guttersnipe's cast trigger);
- tap-for-mana abilities, and the loop effects `loops` reads (untap, damage, mana).

`SpellLoopFinder`: for each small set of candidate cards (spells start in hand, the others on the
battlefield, untapped), a breadth-first search over casts (paid with floating mana or under an unused
permission) and mana abilities; triggers resolve after the spell, which goes to the graveyard first
(CR 608.2n: a regrowth trigger can return the spell that caused it). A loop is a return to the start
(same zones, tapped and used flags, at least the mana it started with) having cast at least one spell.

The gain of such a loop is the number of spells cast. It wins with a finisher (`finishers`): a storm
spell or a permanent whose cast trigger deals damage, from anywhere in the deck.

Approximations: one object per card; spells cast from hand only; targets among my own objects; triggers
resolve in the order their events happened; mana is a count; the opponent does not respond.
"""

from __future__ import annotations

import itertools
from collections import deque
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from .cast_profile import matches, parse_cost
from .loops import (
    MAX_BRANCHES,
    MAX_CONFIGS,
    MAX_MANA,
    MAX_PIECES,
    Ability,
    Effect,
    Loop,
    Piece,
    _ability,
    _candidates,
    _decisions,
    _events,
    _integer,
    _options,
    _own,
)
from .win import Push

HAND = "hand"
BATTLEFIELD = "battlefield"
GRAVEYARD = "graveyard"
STACK = "stack"
MAX_ACTIONS = 6
"""Most casts and mana abilities in one iteration."""
MAX_EVENTS = 16
"""Most triggers resolved after one action (a trigger chain is cut there)."""


@dataclass(frozen=True)
class Move:
    """A zone change of my own objects: `blink` (exile and return to the battlefield) or `regrow`
    (graveyard to hand), on `least` to `most` objects matching `where`."""

    kind: str
    where: Any = field(default=None, compare=False)
    most: int = 1
    least: int = 1


Step = Effect | Move
Branch = tuple[Step, ...]


@dataclass(frozen=True)
class Permission:
    where: Any = field(compare=False)
    once: bool


@dataclass
class Reading:
    """What a card does in a spell loop, read from its IR."""

    card: str
    definition: Mapping[str, Any]
    spell: bool = False
    cost: int = 0
    casts: tuple[Branch, ...] = ()
    permissions: list[Permission] = field(default_factory=list)
    enters: list[tuple[Branch, ...]] = field(default_factory=list)
    leaves: list[tuple[Branch, ...]] = field(default_factory=list)
    on_cast: list[tuple[Any, tuple[Branch, ...]]] = field(default_factory=list)
    mana: list[Ability] = field(default_factory=list)
    storm: bool = False

    @property
    def creature(self) -> bool:
        return "Creature" in str(self.definition.get("typeLine") or "")

    def steps(self) -> Iterator[Step]:
        for branches in [self.casts, *self.enters, *self.leaves, *(b for _, b in self.on_cast)]:
            for branch in branches:
                yield from branch

    @property
    def regrows(self) -> bool:
        return any(isinstance(s, Move) and s.kind == "regrow" for s in self.steps())

    @property
    def relevant(self) -> bool:
        return (self.spell and any(self.casts)) or bool(self.permissions) or any(True for _ in self.steps())

    def damage_per_cast(self) -> float:
        return max((sum(s.amount for s in b if isinstance(s, Effect) and s.kind == "damage")
                    for _, branches in self.on_cast for b in branches), default=0.0)


# -- reading the IR ----------------------------------------------------------------------------------------


def _mine(player: Any) -> bool:
    return player is None or (isinstance(player, Mapping) and player.get("kind") == "controllerOf")


def _span(ref: Any, decisions: Mapping[str, Mapping[str, Any]]) -> tuple[int, int]:
    """(least, most) objects a chosen reference names."""
    decision = decisions.get(str((ref or {}).get("id"))) or {}
    most = int(_integer(decision.get("maximum"), 1.0))
    return int(_integer(decision.get("minimum"), float(most))), most


def _returns_bound(effect: Mapping[str, Any], binding: Any) -> bool:
    cards = effect.get("cards") or {}
    return effect.get("kind") == "moveCards" and cards.get("kind") == "boundObjects" \
        and cards.get("binding") == binding and (effect.get("to") or {}).get("kind") == BATTLEFIELD


def _steps(effects: Sequence[Any] | None, decisions: Mapping[str, Mapping[str, Any]]) -> tuple[Branch, ...]:
    """The ways a list of IR effects resolves: flickers and regrowths, then what `loops` reads."""
    items = [e for e in effects or [] if isinstance(e, Mapping)]
    out: list[Branch] = [()]
    consumed: set[int] = set()
    for i, effect in enumerate(items):
        if i in consumed:
            continue
        kind = effect.get("kind")
        options: list[Branch] | None = None
        if kind == "exilePermanent" and effect.get("bind"):
            back = next((j for j in range(i + 1, len(items)) if _returns_bound(items[j], effect["bind"])), None)
            candidates = _candidates(effect.get("permanent"), decisions)
            if back is not None and candidates and candidates.get("kind") == "permanents" and _own(candidates):
                least, most = _span(effect.get("permanent"), decisions)
                options = [(Move("blink", candidates.get("where"), most, least),)]
                consumed.add(back)
        elif kind == "moveCards" and (effect.get("to") or {}).get("kind") == HAND \
                and _mine((effect.get("to") or {}).get("player")):
            candidates = _candidates(effect.get("cards"), decisions)
            zone = (candidates or {}).get("zone") or {}
            if candidates and zone.get("kind") == GRAVEYARD and _mine(zone.get("player")):
                least, most = _span(effect.get("cards"), decisions)
                options = [(Move("regrow", candidates.get("where"), most, least),)]
        elif kind == "dealDamage" and (effect.get("recipient") or {}).get("kind") in {"opponentsOf", "eachOpponent"}:
            options = [(Effect("damage", None, _integer(effect.get("amount"), 0.0)),)]
        if options is None:
            options = list(_options(effect, decisions))
        out = list(dict.fromkeys(a + b for a in out for b in options))[:MAX_BRANCHES]
    return tuple(out)


def _cast_trigger(event: Any) -> tuple[bool, Any]:
    """(it triggers on my casting a spell from hand, the spell's filter)."""
    if not isinstance(event, Mapping) or event.get("kind") != "spellCast" or not _mine(event.get("player")):
        return False, None
    if event.get("fromZone") not in {None, HAND}:
        return False, None
    return True, event.get("where")


def read(definition: Mapping[str, Any]) -> Reading:
    name = str(definition.get("name") or "")
    type_line = str(definition.get("typeLine") or "")
    reading = Reading(name, definition)
    reading.spell = "Instant" in type_line or "Sorcery" in type_line
    if reading.spell:
        reading.cost = int(parse_cost(definition.get("manaCost"))["total"])
    casts: list[Branch] = []
    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping):
            continue
        kind = rule.get("kind")
        decisions = _decisions(rule)
        if kind == "spellAbility" and reading.spell:
            casts += [b for b in _steps(rule.get("effects"), decisions) if b]
        elif kind == "keywordAbility" and (rule.get("ability") or {}).get("kind") == "storm":
            reading.storm = True
        elif kind == "staticAbility":
            for modifier in rule.get("modifiers") or []:
                if isinstance(modifier, Mapping) and modifier.get("kind") == "castingPermission" \
                        and modifier.get("withoutPayingManaCost") and modifier.get("sourceZone") == HAND \
                        and _mine(modifier.get("players")):
                    reading.permissions.append(Permission(modifier.get("where"), bool(modifier.get("onceEachTurn"))))
        elif kind == "triggeredAbility" and not rule.get("condition"):
            # A condition (Tenacious Tomeseeker's "if it was bargained") may not hold for an object that was
            # flickered rather than cast: such a trigger is never counted as a free action.
            branches = tuple(b for b in _steps(rule.get("effects"), decisions) if b)
            if not branches:
                continue
            events = _events(rule.get("event"))
            if "enter" in events:
                reading.enters.append(branches)
            if "leave" in events:
                reading.leaves.append(branches)
            on_cast, where = _cast_trigger(rule.get("event"))
            if on_cast:
                reading.on_cast.append((where, branches))
        elif kind == "activatedAbility":
            ability = _ability(rule, name)
            if ability is not None and ability.sacrifice is None and all(
                    e.kind == "mana" for branch in ability.branches for e in branch):
                reading.mana.append(ability)
    reading.casts = tuple(dict.fromkeys(casts))
    return reading


# -- the search --------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class State:
    objects: tuple[tuple[str, bool, bool], ...]
    """Per object: (zone, tapped, its once-each-turn permission used)."""
    mana: int = 0
    fresh: frozenset[int] = frozenset()
    """Objects that entered during the loop: a creature among them cannot pay {T}."""
    gain: Push = Push()
    casts: int = 0


Event = tuple[str, int]
"""(`enter` or `leave`, object index)."""


class SpellLoopFinder:
    """Search the spell loops of one deck's cards (`definitions`: name -> compiled card)."""

    def __init__(self, definitions: Mapping[str, Mapping[str, Any]], copies: Mapping[str, int] | None = None) -> None:
        readings = {name: read(definitions[name]) for name in sorted(definitions)}
        self.deck = readings
        self.readings = {n: r for n, r in readings.items()
                         if r.relevant and "Land" not in str(r.definition.get("typeLine") or "")}
        self.copies = copies or {}
        self.configs = 0
        self.cards: tuple[str, ...] = ()

    def find(self, skip: Sequence[Sequence[str]] = ()) -> list[Loop]:
        """Minimal loops: card sets in increasing size, a superset of a set that loops (or of `skip`) is skipped."""
        names = sorted(self.readings)
        loops: list[Loop] = []
        looped = [frozenset(s) for s in skip]
        for size in range(1, MAX_PIECES + 1):
            for subset in itertools.combinations(names, size):
                if any(s <= set(subset) for s in looped) or not self._plausible(subset):
                    continue
                if self.configs >= MAX_CONFIGS:
                    return loops
                self.configs += 1
                loop = self.search(subset)
                if loop is not None:
                    loops.append(loop)
                    looped.append(frozenset(subset))
        return loops

    def _plausible(self, subset: Sequence[str]) -> bool:
        """A spell, and a way back to hand for it."""
        readings = [self.readings[n] for n in subset]
        return any(r.spell for r in readings) and any(r.regrows for r in readings)

    def search(self, subset: Sequence[str]) -> Loop | None:
        self.cards = tuple(subset)
        start = State(tuple((HAND if self.readings[c].spell else BATTLEFIELD, False, False) for c in self.cards))
        queue: deque[tuple[State, tuple[str, ...]]] = deque([(start, ())])
        seen = {self._key(start)}
        while queue:
            state, log = queue.popleft()
            if len(log) >= MAX_ACTIONS:
                continue
            for after, text in self._actions(state):
                if after.objects == start.objects and after.mana >= start.mana and after.casts > 0:
                    return self._loop(start, log + (text,), after)
                key = self._key(after)
                if key not in seen:
                    seen.add(key)
                    queue.append((after, log + (text,)))
        return None

    @staticmethod
    def _key(state: State) -> tuple[Any, ...]:
        return state.objects, state.mana, state.fresh, state.casts > 0

    def _loop(self, start: State, log: tuple[str, ...], end: State) -> Loop:
        pieces = tuple(Piece(card, zone) for card, (zone, _, _) in zip(self.cards, start.objects, strict=True))
        return Loop(pieces, log, end.gain, casts=float(end.casts), finishers=self.finishers())

    def finishers(self) -> tuple[tuple[str, bool], ...]:
        """The deck's cards that turn unbounded casts into a win: (card, castable free inside the loop)."""
        permissions = [p for c in self.cards for p in self.readings[c].permissions]
        out = []
        for name, reading in self.deck.items():
            if reading.storm or reading.damage_per_cast() > 0:
                free = reading.spell and any(matches(reading.definition, p.where) for p in permissions)
                out.append((name, free))
        return tuple(out)

    def _reading(self, index: int) -> Reading:
        return self.readings[self.cards[index]]

    def _actions(self, state: State) -> Iterator[tuple[State, str]]:
        for i, card in enumerate(self.cards):
            zone, tapped, _ = state.objects[i]
            reading = self.readings[card]
            if zone == HAND and reading.spell:
                if state.mana >= reading.cost:
                    yield from self._cast(state, i, None, reading.cost)
                for j, (where, _, used) in enumerate(state.objects):
                    if where != BATTLEFIELD:
                        continue
                    permit = next((p for p in self._reading(j).permissions
                                   if (not p.once or not used) and matches(reading.definition, p.where)), None)
                    if permit is not None:
                        yield from self._cast(state, i, (j, permit.once), 0)
            elif zone == BATTLEFIELD and not tapped:
                if reading.creature and i in state.fresh:
                    continue
                for ability in reading.mana:
                    if ability.mana > state.mana or not ability.taps:
                        continue
                    objects = list(state.objects)
                    objects[i] = (BATTLEFIELD, True, objects[i][2])
                    made = int(max(sum(e.amount for e in b) for b in ability.branches))
                    yield replace(state, objects=tuple(objects),
                                  mana=min(MAX_MANA, state.mana - ability.mana + made)), f"tap {card} for mana"

    def _cast(self, state: State, index: int, permit: tuple[int, bool] | None, cost: int) -> Iterator[tuple[State, str]]:
        """Cast from hand (CR 601.2), its cast triggers resolve, then it (CR 608.2n: to the graveyard), then
        the triggers of what it moved."""
        card = self.cards[index]
        objects = list(state.objects)
        objects[index] = (STACK, False, False)
        how = ""
        if permit is not None:
            j, once = permit
            zone, tapped, used = objects[j]
            objects[j] = (zone, tapped, used or once)
            how = f" free ({self.cards[j]})"
        elif cost:
            how = f" for {cost} mana"
        paid = replace(state, objects=tuple(objects), mana=state.mana - cost, casts=state.casts + 1)
        definition = self.readings[card].definition
        triggers = [branches for j, (zone, _, _) in enumerate(paid.objects) if zone == BATTLEFIELD
                    for where, branches in self._reading(j).on_cast if matches(definition, where)]
        for combo in itertools.product(*triggers):
            for triggered, events, log in self._run(paid, tuple(s for b in combo for s in b), index):
                for branch in self.readings[card].casts or ((),):
                    for resolved, moved, said in self._run(triggered, branch, index):
                        after = list(resolved.objects)
                        if after[index][0] == STACK:
                            after[index] = (GRAVEYARD, False, False)
                        landed = replace(resolved, objects=tuple(after))
                        for final, more in self._stack(landed, events + moved, 0):
                            yield final, f"cast {card}{how}" + (": " + ", ".join(log + said + more) if log + said + more else "")

    def _run(self, state: State, steps: Branch, source: int) -> Iterator[tuple[State, tuple[Event, ...], tuple[str, ...]]]:
        if not steps:
            yield state, (), ()
            return
        for after, events, log in self._step(state, steps[0], source):
            for final, more, rest in self._run(after, steps[1:], source):
                yield final, events + more, log + rest

    def _stack(self, state: State, events: tuple[Event, ...], depth: int) -> Iterator[tuple[State, tuple[str, ...]]]:
        if not events or depth >= MAX_EVENTS:
            yield state, ()
            return
        (event, index), rest = events[0], events[1:]
        reading = self._reading(index)
        triggers = reading.enters if event == "enter" else reading.leaves
        if not triggers:
            yield from self._stack(state, rest, depth + 1)
            return
        for combo in itertools.product(*triggers):
            for after, new, log in self._run(state, tuple(s for b in combo for s in b), index):
                for final, more in self._stack(after, rest + new, depth + 1):
                    yield final, log + more

    def _matching(self, state: State, zone: str, where: Any) -> list[int]:
        return [j for j, (z, _, _) in enumerate(state.objects)
                if z == zone and matches(self._reading(j).definition, where)]

    def _step(self, state: State, step: Step, source: int) -> Iterator[tuple[State, tuple[Event, ...], tuple[str, ...]]]:
        """(the state after, the events it causes, its log); with no legal object it does nothing."""
        if isinstance(step, Move):
            zone = BATTLEFIELD if step.kind == "blink" else GRAVEYARD
            candidates = self._matching(state, zone, step.where)
            sizes = [k for k in range(min(step.most, len(candidates)), max(step.least, 1) - 1, -1)]
            if not sizes:
                yield state, (), ()
                return
            for k in sizes:
                for chosen in itertools.combinations(candidates, k):
                    objects = list(state.objects)
                    names = " and ".join(self.cards[j] for j in chosen)
                    if step.kind == "blink":
                        for j in chosen:
                            objects[j] = (BATTLEFIELD, False, False)
                        events = tuple(("leave", j) for j in chosen) + tuple(("enter", j) for j in chosen)
                        yield replace(state, objects=tuple(objects), fresh=state.fresh | set(chosen)), events, \
                            (f"flicker {names}",)
                    else:
                        for j in chosen:
                            objects[j] = (HAND, False, False)
                        yield replace(state, objects=tuple(objects)), (), (f"return {names} to hand",)
            return
        if step.kind == "damage":
            yield replace(state, gain=state.gain + Push(life=step.amount)), (), (f"{step.amount:g} damage",)
        elif step.kind == "mana":
            yield replace(state, mana=min(MAX_MANA, state.mana + int(step.amount))), (), (f"add {step.amount:g} mana",)
        elif step.kind == "untap":
            yield state, (), ()
            for j, (zone, tapped, used) in enumerate(state.objects):
                if zone == BATTLEFIELD and tapped and matches(self._reading(j).definition, step.where):
                    objects = list(state.objects)
                    objects[j] = (zone, False, used)
                    yield replace(state, objects=tuple(objects)), (), (f"untap {self.cards[j]}",)
        else:
            yield state, (), ()


def find_spell_loops(definitions: Mapping[str, Mapping[str, Any]], copies: Mapping[str, int] | None = None,
                     skip: Sequence[Sequence[str]] = ()) -> list[Loop]:
    """The deck's minimal free spell loops (`SpellLoopFinder`)."""
    return SpellLoopFinder(definitions, copies).find(skip)

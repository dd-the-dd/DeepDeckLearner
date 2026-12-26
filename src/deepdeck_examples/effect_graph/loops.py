"""Infinite loops: a few permanents whose actions bring the board back to where it started, with a gain.

Splinter Twin on Pestermite: the enchanted creature taps for a hasty token copy of itself, the copy's
enter trigger untaps it, the board is as before plus one hasty attacker. Goblin Welder with
Sewer-veillance Cam and Legion Extruder: the Welder swaps the Cam and the Extruder, the Cam's enter or
leave trigger untaps the Welder, the Extruder's enter trigger deals 2. Each iteration costs nothing and
gains something: the loop is unbounded (CR 732.2: a loop repeated any number of times).

Everything is read from the Rule IR (`rules`), never from card names:

- `behavior_of`: a card's activated abilities (and the ones it grants to the permanent it enchants,
  Splinter Twin's `grantActivatedAbility`) with their costs (tap itself, mana, a sacrifice) and the
  triggers of its own entering and leaving (`enterBattlefield`, `permanentLeftBattlefield`, `oneOf`),
  reduced to the effects a loop moves: untap a permanent, create a token copy (haste), return a card
  from the graveyard to the battlefield, sacrifice a permanent, deal damage, add mana. Optional effects,
  `chooseOneEffect` and modal `conditional` effects are branches; any other effect is ignored and an
  unknown cost makes the ability unusable here (honest: never a free action it may not be).
- `LoopFinder`: an abstract state (a few objects: zone and tapped flag; floating mana; the gain so far)
  searched breadth first from each start configuration of a small set of candidate cards, every
  trigger resolved with each choice of target among my own objects. Visited states are memoized with
  "has it gained yet", so the search never loops without gain; at most `MAX_DEPTH` actions. A loop is a
  return to the start (same zones and tapped flags, at least the mana it started with: mana spent inside
  the loop must be made inside it) with a positive gain.

Approximations: only my own objects are targets (an untap can target nothing useful, damage goes to the
opponent's face); a token copy is not tracked as an object (its enter triggers resolve, its haste power
is the gain, it is exiled at end of turn); triggers of one event resolve together, newest event first;
mana is a count, colours are ignored; the opponent does not respond.
"""

from __future__ import annotations

import itertools
from collections import deque
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .cast_profile import matches, parse_cost
from .win import Push, combat_push, toxic_of

MAX_DEPTH = 8
"""Most actions (activations) in one iteration of a loop."""
MAX_PIECES = 3
"""Most different cards in a loop (Welder, Cam, Extruder)."""
MAX_INSTANCES = 4
"""Most objects in one start configuration."""
MAX_CONFIGS = 3000
"""Start configurations searched per deck at most (a count, so the result is deterministic)."""
MAX_BRANCHES = 16
MAX_MANA = 8
BATTLEFIELD = "battlefield"
GRAVEYARD = "graveyard"


@dataclass(frozen=True)
class Effect:
    """One loop-relevant effect: `untap`, `copy` (a token copy), `reanimate`, `sacrifice`, `damage`, `mana`."""

    kind: str
    where: Any = field(default=None, compare=False)
    """The IR filter of its target (None: any)."""
    amount: float = 1.0
    of_self: bool = False
    """A copy of the ability's own source (Splinter Twin's enchanted creature) rather than a target."""
    haste: bool = False


Branch = tuple[Effect, ...]


@dataclass(frozen=True)
class Ability:
    """An activated ability: tap itself, pay `mana`, sacrifice (`self`, or a `chosen` permanent of `where`)."""

    card: str
    taps: bool
    mana: int
    sacrifice: tuple[str, Any, bool] | None
    """(`self` or `chosen`, the filter, exclude the source)."""
    branches: tuple[Branch, ...] = field(compare=False)
    granted: bool = False


@dataclass
class Behavior:
    """What a card does in a loop, read from its IR."""

    card: str
    definition: Mapping[str, Any]
    abilities: list[Ability] = field(default_factory=list)
    grants: list[Ability] = field(default_factory=list)
    """Abilities it gives the permanent it is attached to (an Aura)."""
    enters: list[tuple[Branch, ...]] = field(default_factory=list)
    leaves: list[tuple[Branch, ...]] = field(default_factory=list)

    @property
    def type_line(self) -> str:
        return str(self.definition.get("typeLine") or "")

    @property
    def creature(self) -> bool:
        return "Creature" in self.type_line

    @property
    def aura(self) -> bool:
        return "Aura" in self.type_line

    @property
    def legendary(self) -> bool:
        return "Legendary" in self.type_line

    @property
    def haste(self) -> bool:
        from .lethal import keywords_of

        return "haste" in keywords_of(self.definition.get("rules") or [])

    def effects(self) -> Iterator[Effect]:
        for ability in self.abilities + self.grants:
            for branch in ability.branches:
                yield from branch
        for trigger in self.enters + self.leaves:
            for branch in trigger:
                yield from branch

    @property
    def relevant(self) -> bool:
        return any(True for _ in self.effects())

    @property
    def engine(self) -> bool:
        """It taps itself for an effect (or grants that to what it enchants)."""
        return any(a.taps for a in self.abilities + self.grants)

    @property
    def untaps(self) -> bool:
        return any(e.kind == "untap" for e in self.effects())


# -- reading the IR ----------------------------------------------------------------------------------------


def _decisions(node: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    declaration = node.get("declaration") or {}
    return {str(d.get("id")): d for d in declaration.get("decisions") or [] if isinstance(d, Mapping)}


def _own(candidates: Mapping[str, Any]) -> bool:
    controller = candidates.get("controller")
    return controller is None or (isinstance(controller, Mapping) and controller.get("kind") == "controllerOf")


def _candidates(ref: Any, decisions: Mapping[str, Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """The candidates of a chosen target or object (`chosenTarget`, `chosenTargets`, `chosenObject`)."""
    if not isinstance(ref, Mapping) or ref.get("kind") not in {"chosenTarget", "chosenTargets", "chosenObject"}:
        return None
    decision = decisions.get(str(ref.get("id")))
    candidates = (decision or {}).get("candidates")
    return candidates if isinstance(candidates, Mapping) else None


def _integer(value: Any, default: float = 1.0) -> float:
    if isinstance(value, Mapping):
        value = value.get("value") if value.get("kind") == "integer" else None
    try:
        return float(value) if value is not None else default
    except (TypeError, ValueError):
        return default


def _branches(effects: Sequence[Any] | None, decisions: Mapping[str, Mapping[str, Any]]) -> list[Branch]:
    out: list[Branch] = [()]
    for effect in effects or []:
        if not isinstance(effect, Mapping):
            continue
        options = _options(effect, decisions)
        out = list(dict.fromkeys(a + b for a in out for b in options))[:MAX_BRANCHES]
    return out


def _options(effect: Mapping[str, Any], decisions: Mapping[str, Mapping[str, Any]]) -> list[Branch]:
    """The ways one IR effect can resolve, as loop effects (an ignored effect: one empty branch)."""
    kind = effect.get("kind")
    if kind == "optionalEffects":
        return [(), *_branches(effect.get("effects"), decisions)]
    if kind == "chooseOneEffect":
        options = [b for o in effect.get("options") or [] if isinstance(o, Mapping)
                   for b in _branches(o.get("effects"), decisions)]
        return options or [()]
    if kind == "simultaneous":
        # Goblin Welder swaps: what is sacrificed was there before what enters, so it goes first.
        inner = sorted((e for e in effect.get("effects") or [] if isinstance(e, Mapping)),
                       key=lambda e: e.get("kind") != "sacrificePermanent")
        return _branches(inner, decisions)
    if kind == "conditional":
        # A modal mode (Deceiver Exarch's "untap target permanent you control"): chosen or not.
        return [(), *_branches(effect.get("then"), decisions)]
    if kind == "untapPermanent":
        candidates = _candidates(effect.get("permanent"), decisions)
        if candidates and candidates.get("kind") == "permanents" and _own(candidates):
            return [(Effect("untap", candidates.get("where")),)]
    elif kind == "createTokens":
        token = effect.get("token") or {}
        if token.get("kind") == "copyOf":
            haste = any(isinstance(x, Mapping) and x.get("kind") == "grantKeyword" and x.get("keyword") == "haste"
                        for x in token.get("except") or [])
            amount = _integer(effect.get("quantity"))
            source = token.get("object") or {}
            if source.get("kind") == "self":
                return [(Effect("copy", None, amount, of_self=True, haste=haste),)]
            candidates = _candidates(source, decisions)
            if candidates and candidates.get("kind") == "permanents" and _own(candidates):
                return [(Effect("copy", candidates.get("where"), amount, haste=haste),)]
    elif kind == "moveCards" and (effect.get("to") or {}).get("kind") == BATTLEFIELD:
        candidates = _candidates(effect.get("cards"), decisions)
        zone = (candidates or {}).get("zone") or {}
        player = zone.get("player")
        if candidates and zone.get("kind") == GRAVEYARD and (player is None or player.get("kind") == "controllerOf"):
            return [(Effect("reanimate", candidates.get("where")),)]
    elif kind == "sacrificePermanent":
        candidates = _candidates(effect.get("permanent"), decisions)
        if candidates and candidates.get("kind") == "permanents" and _own(candidates):
            return [(Effect("sacrifice", candidates.get("where")),)]
    elif kind == "dealDamage":
        candidates = _candidates(effect.get("recipient"), decisions)
        if candidates and candidates.get("kind") in {"anyTarget", "players", "opponents"}:
            return [(Effect("damage", None, _integer(effect.get("amount"), 0.0)),)]
    elif kind == "addMana":
        amount = str(effect.get("mana") or "").count("{")
        if amount:
            return [(Effect("mana", None, float(amount)),)]
    return [()]


def _ability(rule: Mapping[str, Any], card: str, granted: bool = False) -> Ability | None:
    """An activated ability, None when a cost is one this model cannot pay (discard, life, X)."""
    decisions = _decisions(rule)
    taps, mana, sacrifice = False, 0, None
    for cost in rule.get("costs") or []:
        kind = cost.get("kind") if isinstance(cost, Mapping) else None
        if kind == "tap" and (cost.get("object") or {}).get("kind") == "self":
            taps = True
        elif kind == "payMana":
            mana += int(parse_cost(cost.get("manaCost"))["total"])
        elif kind == "sacrificePermanent" and sacrifice is None:
            permanent = cost.get("permanent") or {}
            candidates = _candidates(permanent, decisions)
            if permanent.get("kind") == "self":
                sacrifice = ("self", None, False)
            elif candidates and _own(candidates):
                sacrifice = ("chosen", candidates.get("where"), bool(candidates.get("excludeSource")))
            else:
                return None
        else:
            return None
    branches = tuple(b for b in _branches(rule.get("effects"), decisions))
    if not any(branches):
        return None
    return Ability(card, taps, mana, sacrifice, branches, granted)


def _events(event: Any) -> set[str]:
    """`enter` / `leave` for a trigger on this object's own entering or leaving (`oneOf` included)."""
    if not isinstance(event, Mapping):
        return set()
    if event.get("kind") == "oneOf":
        return set().union(*(_events(e) for e in event.get("events") or []))
    if (event.get("object") or {}).get("kind") != "self":
        return set()
    if event.get("kind") == "enterBattlefield":
        return {"enter"}
    if event.get("kind") in {"permanentLeftBattlefield", "permanentDied"}:
        return {"leave"}
    return set()


def behavior_of(definition: Mapping[str, Any]) -> Behavior:
    name = str(definition.get("name") or "")
    behavior = Behavior(name, definition)
    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping):
            continue
        kind = rule.get("kind")
        if kind == "activatedAbility":
            ability = _ability(rule, name)
            if ability is not None:
                behavior.abilities.append(ability)
        elif kind == "staticAbility":
            for modifier in rule.get("modifiers") or []:
                if isinstance(modifier, Mapping) and modifier.get("kind") == "grantActivatedAbility" \
                        and (modifier.get("objects") or {}).get("kind") == "attachedPermanent" \
                        and isinstance(modifier.get("ability"), Mapping):
                    ability = _ability(modifier["ability"], name, granted=True)
                    if ability is not None:
                        behavior.grants.append(ability)
        elif kind == "triggeredAbility":
            events = _events(rule.get("event"))
            branches = tuple(_branches(rule.get("effects"), _decisions(rule)))
            if not events or not any(branches):
                continue
            if "enter" in events:
                behavior.enters.append(branches)
            if "leave" in events:
                behavior.leaves.append(branches)
    return behavior


# -- the loop ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Piece:
    card: str
    zone: str
    count: int = 1


@dataclass(frozen=True)
class Loop:
    """A free, repeatable sequence: the pieces at the start, the actions of one iteration, its gain."""

    pieces: tuple[Piece, ...]
    actions: tuple[str, ...]
    gain: Push
    """Per iteration: damage, poison, milled cards, and hasty token power (counted on its axis)."""
    attack: float = 0.0
    """Of `gain`, the power of hasty token copies (they attack this turn)."""
    sick: tuple[str, ...] = ()
    """Creatures without haste that tap in the loop: in play since the start of the turn (CR 302.6)."""
    hosts: tuple[tuple[str, str], ...] = ()
    """(Aura, the creature it enchants)."""
    casts: float = 0.0
    """Spells cast per iteration (`spell_loops`): an unbounded storm count, it wins with a finisher."""
    finishers: tuple[tuple[str, bool], ...] = ()
    """For a spell loop: the deck's storm spells and cast-trigger payoffs (card, cast free inside the loop)."""

    def cards(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(p.card for p in self.pieces))

    def notes(self) -> list[str]:
        auras = {aura for aura, _ in self.hosts}
        where = [f"{p.card}{f' x{p.count}' if p.count > 1 else ''} {'on' if p.zone == BATTLEFIELD else 'in'} {'your' if p.zone == 'hand' else 'the'} {p.zone}"
                 for p in self.pieces if p.card not in auras]
        hosts = [f"{aura} enchanting {host}" for aura, host in self.hosts]
        gain = ", ".join(f"{v:g} {what}" for v, what in ((self.gain.life, "damage"), (self.gain.poison, "poison"),
                                                          (self.gain.mill, "milled"), (self.casts, "spell cast")) if v)
        attack = f" ({self.attack:g} of it hasty attackers)" if self.attack else ""
        notes = [f"Loop: {'; '.join(where + hosts)}. Each iteration: {' → '.join(self.actions)}; "
                 f"+{gain}{attack}, free and repeatable: unbounded."]
        if self.casts and not self.gain.any():
            finish = ", ".join(f"{card}{' (cast free in the loop)' if free else ''}" for card, free in self.finishers)
            notes.append("Each iteration casts a spell: storm count, cast and enter triggers grow without bound. "
                         + (f"It wins with a finisher: {finish}." if finish else "No finisher in the deck: no kill alone."))
        if self.sick:
            notes.append(f"{', '.join(self.sick)} must have been in play since the start of the turn to tap"
                         " (summoning sickness): a setup piece, though the odds let setup and deploy share a turn.")
        return notes


@dataclass(frozen=True)
class World:
    objects: tuple[tuple[bool, bool], ...]
    """Per object: (on the battlefield, tapped)."""
    mana: int = 0
    fresh: frozenset[int] = frozenset()
    """Objects that entered during the loop: a creature among them cannot pay {T} without haste."""
    gain: Push = Push()
    attack: float = 0.0


@dataclass(frozen=True)
class Instance:
    card: str
    host: int | None = None
    """For an Aura: the object it enchants."""


Event = tuple[str, str, int]
"""(`enter` or `leave`, card, object index; -1 for a token copy)."""


class LoopFinder:
    """Search the loops of one deck's cards (`definitions`: name -> compiled card, `copies`: name -> count)."""

    def __init__(self, definitions: Mapping[str, Mapping[str, Any]], copies: Mapping[str, int]) -> None:
        self.behaviors = {name: behavior_of(definitions[name]) for name in sorted(definitions)}
        self.behaviors = {n: b for n, b in self.behaviors.items() if b.relevant}
        self.copies = copies
        self.configs = 0
        self.objects: tuple[Instance, ...] = ()

    # -- configurations -----------------------------------------------------------------------------------

    def find(self) -> list[Loop]:
        """Minimal loops: card sets in increasing size, a superset of a set that loops is skipped."""
        names = sorted(self.behaviors)
        loops: list[Loop] = []
        looped: list[frozenset[str]] = []
        for size in range(1, MAX_PIECES + 1):
            for subset in itertools.combinations(names, size):
                if any(s <= set(subset) for s in looped) or not self._plausible(subset):
                    continue
                for config in self._configs(subset):
                    if self.configs >= MAX_CONFIGS:
                        return loops
                    self.configs += 1
                    loop = self.search(config)
                    if loop is not None:
                        loops.append(loop)
                        looped.append(frozenset(subset))
                        break
        return loops

    def _plausible(self, subset: Sequence[str]) -> bool:
        """An engine (a tap ability, or an Aura granting one with a creature to enchant) and an untap."""
        behaviors = [self.behaviors[n] for n in subset]
        engine = any(b.engine and not b.aura for b in behaviors) or \
            any(b.aura and b.grants and any(c.creature for c in behaviors) for b in behaviors)
        return engine and any(b.untaps for b in behaviors)

    def _returns(self, subset: Sequence[str], card: str) -> bool:
        definition = self.behaviors[card].definition
        return any(e.kind == "reanimate" and matches(definition, e.where)
                   for n in subset for e in self.behaviors[n].effects())

    def _gains_on_entering(self, card: str) -> bool:
        return any(e.kind == "damage" for t in self.behaviors[card].enters for b in t for e in b)

    def _configs(self, subset: Sequence[str]) -> list[tuple[tuple[Instance, ...], tuple[bool, ...]]]:
        """Start configurations: per card 1 or 2 objects (copies allowing, one if legendary or an Aura), each on
        the battlefield or (if something in the set returns it) in the graveyard, each Aura on a creature;
        fewest objects first, then fewest in the graveyard, a piece that gains on entering in the graveyard first."""
        plain = [n for n in subset if not self.behaviors[n].aura]
        auras = [n for n in subset if self.behaviors[n].aura]
        per_card: list[list[tuple[bool, ...]]] = []
        for name in plain:
            most = 1 if self.behaviors[name].legendary else max(1, min(2, self.copies.get(name, 1)))
            zones = (True, False) if self._returns(subset, name) else (True,)
            options = [z for n in range(1, most + 1) for z in itertools.combinations_with_replacement(zones, n)]
            per_card.append(options)
        out = []
        for combo in itertools.product(*per_card):
            instances = [Instance(name) for name, zones in zip(plain, combo, strict=True) for _ in zones]
            on = [z for zones in combo for z in zones]
            if len(instances) + len(auras) > MAX_INSTANCES:
                continue
            creatures = [i for i, x in enumerate(instances) if on[i] and self.behaviors[x.card].creature]
            for hosts in itertools.product(creatures, repeat=len(auras)):
                objects = tuple(instances + [Instance(a, h) for a, h in zip(auras, hosts, strict=True)])
                placed = tuple(on + [True] * len(auras))
                buried = sum(1 for z in placed if not z)
                gaining = sum(1 for x, z in zip(objects, placed, strict=True) if not z and self._gains_on_entering(x.card))
                out.append(((len(objects), buried, -gaining, tuple(not z for z in placed), hosts), objects, placed))
        out.sort(key=lambda item: item[0])
        return [(objects, zones) for _key, objects, zones in out]

    # -- the search --------------------------------------------------------------------------------------

    def search(self, config: tuple[tuple[Instance, ...], tuple[bool, ...]]) -> Loop | None:
        """Breadth first from the configuration: the first return to it with a gain, at most `MAX_DEPTH` actions."""
        objects, zones = config
        self.objects = objects
        start = World(tuple((z, False) for z in zones))
        queue: deque[tuple[World, tuple[str, ...], frozenset[int]]] = deque([(start, (), frozenset())])
        seen = {self._key(start)}
        while queue:
            world, log, tappers = queue.popleft()
            if len(log) >= MAX_DEPTH:
                continue
            for index, ability in self._abilities(world):
                for after, text in self._activate(world, index, ability):
                    taps = tappers | ({index} if ability.taps else frozenset())
                    if after.objects == start.objects and after.mana >= start.mana and after.gain.any() \
                            and not any(i in after.fresh and not self._hasty(i) for i in taps):
                        return self._loop(start, log + (text,), after, taps)
                    key = self._key(after)
                    if key not in seen:
                        seen.add(key)
                        queue.append((after, log + (text,), taps))
        return None

    @staticmethod
    def _key(world: World) -> tuple[Any, ...]:
        return world.objects, world.mana, world.fresh, world.gain.any()

    def _loop(self, start: World, log: tuple[str, ...], end: World, tappers: frozenset[int]) -> Loop:
        counts: dict[tuple[str, str], int] = {}
        for instance, (on, _) in zip(self.objects, start.objects, strict=True):
            key = (instance.card, BATTLEFIELD if on else GRAVEYARD)
            counts[key] = counts.get(key, 0) + 1
        pieces = tuple(Piece(card, zone, n) for (card, zone), n in counts.items())
        sick = tuple(sorted({self.objects[i].card for i in tappers
                             if self.behaviors[self.objects[i].card].creature and not self._hasty(i)}))
        hosts = tuple((x.card, self.objects[x.host].card) for x in self.objects if x.host is not None)
        return Loop(pieces, log, end.gain, end.attack, sick, hosts)

    def _hasty(self, index: int) -> bool:
        return self.behaviors[self.objects[index].card].haste

    def _abilities(self, world: World) -> Iterator[tuple[int, Ability]]:
        """Each object's own abilities, and the ones an Aura on it grants (its `self` is the enchanted object)."""
        for i, instance in enumerate(self.objects):
            if not world.objects[i][0]:
                continue
            behavior = self.behaviors[instance.card]
            if not behavior.aura:
                for ability in behavior.abilities:
                    yield i, ability
            for j, other in enumerate(self.objects):
                if other.host == i and world.objects[j][0]:
                    for ability in self.behaviors[other.card].grants:
                        yield i, ability

    def _matches(self, index: int, where: Any) -> bool:
        return matches(self.behaviors[self.objects[index].card].definition, where)

    def _activate(self, world: World, index: int, ability: Ability) -> Iterator[tuple[World, str]]:
        """Pay the costs (CR 602.2: targets are chosen first, so a sacrificed object is not one), then
        resolve the effects, then the triggers."""
        objects = list(world.objects)
        if ability.taps:
            if objects[index][1] or (index in world.fresh and not self._hasty(index)
                                     and self.behaviors[self.objects[index].card].creature):
                return
            objects[index] = (True, True)
        if world.mana < ability.mana:
            return
        paid = World(tuple(objects), world.mana - ability.mana, world.fresh, world.gain, world.attack)
        label = self.objects[index].card + (f" ({ability.card})" if ability.granted else "")
        sacrificed: list[int | None] = [None]
        if ability.sacrifice is not None:
            how, where, exclude = ability.sacrifice
            sacrificed = [index] if how == "self" else [
                j for j, (on, _) in enumerate(paid.objects) if on and self._matches(j, where) and not (exclude and j == index)]
        for j in sacrificed:
            payer: World = paid
            events: tuple[Event, ...] = ()
            moved: tuple[int, ...] = ()
            text = label
            if j is not None:
                payer, events = self._leave(paid, j)
                moved = (j,)
                text += f", sacrificing {self.objects[j].card}"
            for branch in ability.branches:
                for after, log in self._run(payer, branch, index, events, (), moved):
                    yield after, text + (": " + ", ".join(log) if log else "")

    def _run(self, world: World, effects: Branch, source: int, events: tuple[Event, ...],
             stack: tuple[Event, ...], moved: tuple[int, ...]) -> Iterator[tuple[World, tuple[str, ...]]]:
        """One ability's effects in order; then its events trigger, on top of the pending ones (CR 603.3)."""
        if effects:
            for after, new, log, now in self._effect(world, effects[0], source, moved):
                for final, rest in self._run(after, effects[1:], source, events + new, stack, moved + now):
                    yield final, log + rest
            return
        yield from self._stack(world, events + stack)

    def _stack(self, world: World, stack: tuple[Event, ...]) -> Iterator[tuple[World, tuple[str, ...]]]:
        if not stack:
            yield world, ()
            return
        (event, card, index), rest = stack[0], stack[1:]
        behavior = self.behaviors.get(card)
        triggers = (behavior.enters if event == "enter" else behavior.leaves) if behavior else []
        if not triggers:
            yield from self._stack(world, rest)
            return
        for combo in itertools.product(*triggers):
            effects = tuple(e for branch in combo for e in branch)
            yield from self._run(world, effects, index, (), rest, ())

    def _leave(self, world: World, j: int) -> tuple[World, tuple[Event, ...]]:
        objects = list(world.objects)
        objects[j] = (False, False)
        return World(tuple(objects), world.mana, world.fresh - {j}, world.gain, world.attack), \
            (("leave", self.objects[j].card, j),)

    def _effect(self, world: World, effect: Effect, source: int, moved: tuple[int, ...]
                ) -> Iterator[tuple[World, tuple[Event, ...], tuple[str, ...], tuple[int, ...]]]:
        """(the world after, the events it causes, its log, the objects it moved); a target that is not
        there: the effect does nothing."""
        objects = list(world.objects)
        kind = effect.kind
        if kind == "untap":
            yield world, (), (), ()
            for j, (on, tapped) in enumerate(objects):
                if on and tapped and self._matches(j, effect.where):
                    objects[j] = (True, False)
                    yield World(tuple(objects), world.mana, world.fresh, world.gain, world.attack), (), \
                        (f"untap {self.objects[j].card}",), ()
                    objects[j] = (on, tapped)
        elif kind == "copy":
            targets = ([source] if source >= 0 else []) if effect.of_self else [
                j for j, (on, _) in enumerate(objects)
                if on and self.behaviors[self.objects[j].card].creature and self._matches(j, effect.where)]
            if not targets:
                yield world, (), (), ()
            for j in targets:
                card = self.objects[j].card
                definition = self.behaviors[card].definition
                gain, attack = world.gain, world.attack
                if effect.haste:
                    from .lethal import keywords_of

                    power = _integer(definition.get("power"), 0.0) * effect.amount
                    rules = definition.get("rules") or []
                    gain = gain + combat_push(power, keywords_of(rules) | {"haste"}, toxic_of(rules))
                    attack += power
                events = tuple(("enter", card, -1) for _ in range(int(effect.amount)))
                yield World(world.objects, world.mana, world.fresh, gain, attack), events, \
                    (f"a {'hasty ' if effect.haste else ''}token copy of {card}",), ()
        elif kind == "reanimate":
            targets = [j for j, (on, _) in enumerate(objects) if not on and j not in moved and self._matches(j, effect.where)]
            if not targets:
                yield world, (), (), ()
            for j in targets:
                objects[j] = (True, False)
                yield World(tuple(objects), world.mana, world.fresh | {j}, world.gain, world.attack), \
                    (("enter", self.objects[j].card, j),), (f"return {self.objects[j].card}",), (j,)
                objects[j] = (False, False)
        elif kind == "sacrifice":
            targets = [j for j, (on, _) in enumerate(objects) if on and self._matches(j, effect.where)]
            if not targets:
                yield world, (), (), ()
            for j in targets:
                after, events = self._leave(world, j)
                yield after, events, (f"sacrifice {self.objects[j].card}",), (j,)
        elif kind == "damage":
            yield World(world.objects, world.mana, world.fresh, world.gain + Push(life=effect.amount), world.attack), \
                (), (f"{effect.amount:g} damage",), ()
        elif kind == "mana":
            yield World(world.objects, min(MAX_MANA, world.mana + int(effect.amount)), world.fresh, world.gain,
                        world.attack), (), (f"add {effect.amount:g} mana",), ()
        else:
            yield world, (), (), ()


def find_loops(definitions: Mapping[str, Mapping[str, Any]], copies: Mapping[str, int]) -> list[Loop]:
    """The deck's minimal free loops with a gain: of permanents (`LoopFinder`), then of spells cast from hand
    (`spell_loops`), a superset of a loop already found skipped."""
    from .spell_loops import find_spell_loops

    loops = LoopFinder(definitions, copies).find()
    return loops + find_spell_loops(definitions, copies, skip=[loop.cards() for loop in loops])

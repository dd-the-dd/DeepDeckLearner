"""The proof half of the combo search: it fires the Rule IR of a few cards and looks for a pump.

`Machine(definitions).loop(names)` starts with the permanents of `names` in play (spells in hand), some
floating mana and an opponent who does nothing, then searches breadth first over mana abilities,
activated abilities, casts and the resolution of the stack. A loop is Karp and Miller's covering test
(`Machine.gain_since`, as `effect_graph.loop_acceleration._pump_delta` does on the play net): a position
at least as good as one the same line went through, with a strict gain. What comes before the first of
the two positions is the setup, what comes between them can be repeated without end (CR 732.2).

Covering proves repetition only for what is monotone: mana by colour, life, extra tokens. What is not
must be equal: zones, attachments, summoning sickness, the stack, once-per-turn uses, -1/-1 counters,
and +1/+1 counters when a step of the loop read a size or a number of counters (`reads`: undying, evolve).

The IR is executed, not summed up: an effect, cost, condition, filter or number this module does not
know stops the line it is in (`Unknown`), so a loop is only claimed on rules that were all understood.
`IGNORED` lists the effects that are skipped because they cannot stop a loop.

Approximations: the opponent does not respond, and has nothing in play; other cards in my hand, library
and graveyard are not tracked (drawing or milling them only counts); lands are not objects, "untap up to
five lands" is five mana of any colour (`LANDS`); a delayed "at the end step" clean-up comes after the
loop; at most `MAX_STATES` positions in all, so a loop can be missed.
"""

from __future__ import annotations

import itertools
import json
import re
from collections import deque
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, NamedTuple

from ..effect_graph.cast_profile import COLOR_NAMES, PIP, card_colors
from ..effect_graph.lethal import keywords_of

MAX_STATES = 2500
"""Positions visited per set of cards, all its starts together."""
MAX_LOG = 40
"""Steps (actions and resolutions) in one line: setup and one iteration."""
MAX_OBJECTS = 16
MAX_STACK = 9
MAX_CHOICES = 14
MAX_SPARE = 4
EVENT_KEYS = frozenset((
    "kind", "events", "object", "player", "where", "aggregation", "excludeSource", "anyController", "anyPlayer", "counter",
    "placedBy", "recipient", "source", "targetingStackObject", "destination", "fromZone", "lemma", "subject", "from", "to"))
"""What is read of an event a trigger waits for. One more word in it (`combatOnly`, `drawOrdinal`...) narrows it
in a way not read here: that trigger never fires."""
MOVE_KEYS = frozenset(("kind", "player", "position", "tapped", "faceDown", "attacking", "enterWithCounters", "zone"))
"""What is read of where a card goes; coming back transformed, for one, is not."""
GATES = ("activeFaceIndex", "bandGate", "minimumClassLevel", "roomDoorIndex")
"""Rules that are off until the card transforms, levels up, is charged or has its door opened: left out."""
STASH = 8
"""Mana of any colour floating at the start: an iteration must give back what it spends of it."""
MANA_CAP = 24

BATTLEFIELD, GRAVEYARD, HAND, EXILE, TOP, STACK, GONE = (
    "battlefield", "graveyard", "hand", "exile", "library", "stack", "gone")
OPPONENT, ME = "opponent", "me"
LANDS = -7
"""Stands for my lands among object ids (exiled and returned, or untapped: they give mana again)."""
SYMBOLS = "WUBRGC*r"
"""Mana pool: the colours, colourless, `*` any colour, `r` restricted (spent on `restriction` only)."""
ANY = SYMBOLS.index("*")
GAINS = ("damage", "life", "mill", "selfMill", "draws", "casts", "turns", "power", "ventures")
NOTHING = (0.0,) * len(GAINS)

IGNORED = frozenset({
    "lookAtTopCards", "chooseOrder", "shuffleZone", "recordLibrarySearch", "emitAbilitySignal",
    "preventDamage", "installDelayedStepTrigger", "revealCards", "revealHand", "lookAtHand",
    "grantPermission", "addSubtypeToPermanent", "gainControlPermanent", "addPlayerCounters",
    "removeAbility", "grantAbility", "addCardType", "ceaseToExist", "becomeMonarch", "takeInitiative",
    "goadPermanents", "installTemporaryStaticModifiers",
})
STATICS = frozenset({
    # Applied.
    "grantKeyword", "modifyPowerToughness", "reduceCastingCost", "preventCounters", "replaceEventQuantity",
    "castingPermission", "playCardsFromTopLibrary", "replaceGraveyardDestination", "removeCardTypeWhile",
    "replaceDraw", "prohibitPlayerAction", "drawLimitPerTurn", "prohibitCast", "castLimitPerTurn",
    # Left out: they can only help me, or speak of steps, combat, lands and opponents.
    "reduceOwnGenericCastingCost", "cantBeCountered", "blockRestriction", "grantWard", "attackTax",
    "noMaximumHandSize", "grantFlashCasting", "revealLibraryTop", "additionalLandPlay", "playLandsFromGraveyard",
    "lookAtTopLibrary", "doesNotUntap", "optionalUntap", "playerHexproof", "unpreventableDamage", "retainUnspentMana",
    "castAsThoughFlash", "modifyMaximumHandSize", "maximumHandSize", "cantAttackSourceController", "skipDrawStep",
    "attackEachCombatIfAble", "skipUntapStep", "revealHands", "untapLimitPerUntapStep", "addSubtype", "addCardType",
    "untapDuringOtherPlayersUntap", "playerShroud", "attackRestriction", "cantAttack", "cantBlock",
    "multiplyTriggeredAbility", "setColor", "setColors", "setAllColors", "addAllBasicLandTypes", "modifySubtypeSet",
})
"""The static abilities a loop may be claimed with. Another one could forbid it: its card is not played."""
NEVER = frozenset({"isAttacking", "wasKicked", "notYourTurn", "sourceNeedsEcho", "hasCityBlessing",
                   "wasCastWithAlternativeCost", "castChoiceMade", "completedDungeon"})
"""Conditions that do not hold in the lines played here: my main phase, no optional cost, no dungeon finished
whose name matters (I choose which one I enter)."""
OPERATORS: dict[str, Callable[[float, float], bool]] = {
    "<=": lambda a, b: a <= b, "<": lambda a, b: a < b, ">=": lambda a, b: a >= b,
    ">": lambda a, b: a > b, "==": lambda a, b: a == b, "!=": lambda a, b: a != b}

_TAP = {"kind": "tap", "object": {"kind": "self"}}
_ANY_MANA = {"kind": "addMana", "mana": {"kind": "chooseColor", "amount": 1}}
NAMED_TOKENS: dict[str, dict[str, Any]] = {
    "Treasure": {"typeLine": "Token Artifact — Treasure", "rules": [{
        "kind": "manaAbility", "effects": [_ANY_MANA],
        "costs": [_TAP, {"kind": "sacrificePermanent", "permanent": {"kind": "self"}}]}]},
    "Food": {"typeLine": "Token Artifact — Food", "rules": []},
    "Clue": {"typeLine": "Token Artifact — Clue", "rules": []},
    "Blood": {"typeLine": "Token Artifact — Blood", "rules": []},
}
"""Predefined tokens (CR 111.10); only Treasure's ability matters to a loop."""
BYSTANDER = "another creature"
BASIC_LAND = "a basic land"
EXTRAS: dict[str, dict[str, Any]] = {
    BYSTANDER: {"name": BYSTANDER, "typeLine": "Creature", "power": "1", "toughness": "9", "rules": []},
    BASIC_LAND: {"name": BASIC_LAND, "typeLine": "Basic Land", "rules": [
        {"kind": "manaAbility", "costs": [_TAP], "effects": [_ANY_MANA]}]},
}
"""Plain objects a loop may need beside its cards; it must give them back like any other."""


class Unknown(Exception):
    """A piece of IR this module cannot execute."""


class Obj(NamedTuple):
    id: int
    card: str
    zone: str
    tapped: bool = False
    sick: bool = False
    """Entered during the line: a creature without haste cannot pay {T} yet."""
    counters: tuple[tuple[str, int], ...] = ()
    host: int | None = None
    flags: frozenset[str] = frozenset()
    """Keywords and colours (`colour:U`) it was given."""
    used: frozenset[str] = frozenset()
    """Once-per-turn abilities already used."""
    damage: float = 0.0
    token: bool = False

    def held(self, kind: str) -> int:
        return dict(self.counters).get(kind, 0)


class Item(NamedTuple):
    """A spell, an ability or a copy of a spell on the stack; `program` indexes `Machine.programs`."""

    kind: str
    program: int
    source: int
    live: bool
    """Its source is still the object it was."""
    binds: tuple[tuple[str, Any], ...]
    targeted: bool


class World(NamedTuple):
    objects: tuple[Obj, ...]
    stack: tuple[Item, ...] = ()
    """The top is last."""
    mana: tuple[int, ...] = (0,) * len(SYMBOLS)
    life: float = 20.0
    gain: tuple[float, ...] = NOTHING
    events: tuple[tuple[Any, ...], ...] = ()
    links: tuple[tuple[int, tuple[int, ...]], ...] = ()
    """(object, the cards it exiled or returned)."""
    spare: int = 0
    """Cards I drew that are not tracked: they can be discarded."""


class Node(NamedTuple):
    """A position of the search, how it was reached, and whether that step read counters or sizes."""

    world: World
    parent: int
    log: tuple[str, ...]
    core: Any
    depth: int
    reads: bool


Context = dict[str, Any]
Log = tuple[str, ...]
Outcome = tuple[World, Context, Log]
Cost = tuple[int, tuple[tuple[str, ...], ...]]
"""(generic, the colours each pip accepts)."""


@dataclass
class Program:
    """A resolvable text: its choices, its effects, whose card it is."""

    card: str
    effects: Sequence[Mapping[str, Any]]
    decisions: Sequence[Mapping[str, Any]] = ()
    condition: Any = None
    event: Any = None
    zone: str = BATTLEFIELD
    limit: bool = False
    costs: Sequence[Mapping[str, Any]] = ()
    mana: bool = False
    active: Any = None
    """`activationCondition`."""
    once: str = ""
    extra: Sequence[Mapping[str, Any]] = ()
    """Additional costs to cast it."""

    def targets(self) -> set[str]:
        return {str(d.get("id")) for d in self.decisions if _kind(d) == "chooseTargets"}


@dataclass
class Info:
    """A card, sorted by what the machine asks of it."""

    name: str
    definition: Mapping[str, Any]
    type_line: str
    keywords: frozenset[str]
    colors: frozenset[str]
    cost: Cost | None
    mana_value: int
    abilities: list[int] = field(default_factory=list)
    triggers: list[int] = field(default_factory=list)
    spells: list[int] = field(default_factory=list)
    entering: list[Mapping[str, Any]] = field(default_factory=list)
    statics: list[tuple[Mapping[str, Any], Any, str]] = field(default_factory=list)
    """(modifier, condition, the zone it works from)."""
    grants: list[tuple[Any, int]] = field(default_factory=list)
    """(which permanents, the activated ability they have)."""
    enchant: Mapping[str, Any] | None = None
    loyalty: int = 0
    persists: int = -1
    undies: int = -1
    played: bool = True
    """All of its static abilities are in `STATICS`."""
    one_target: bool = False
    """It costs more for each target beyond the first: it is cast with one."""

    @property
    def spell(self) -> bool:
        return "Instant" in self.type_line or "Sorcery" in self.type_line


@dataclass(frozen=True)
class Loop:
    """A proof: the start, what to do once, what can be repeated and what one repetition gives."""

    cards: tuple[str, ...]
    copies: tuple[tuple[str, int], ...]
    start: Log
    setup: Log
    steps: Log
    gain: tuple[tuple[str, float], ...]
    mana_to_start: int
    """Mana spent before the loop pays for itself."""
    hasty: bool = False
    """The creature tokens it makes have haste."""
    uses: tuple[tuple[str, tuple[str, ...]], ...] = ()
    """(card, the kinds of its abilities the line activates: "ability", "mana")."""
    lands: int = 0
    """Lands the line takes to be in play, each making one mana."""
    adds: tuple[int, int] = (0, 0)
    """The creature tokens the payoff (`beside`) makes, copies of them included: how many, and how many with haste."""
    replay: Mapping[str, Any] = field(default_factory=dict)
    """What to ask of `Machine.loop` to have this very proof again: `names`, `beyond`, `stash`, and `objects` for `most_objects`."""


def _kind(node: Any) -> str:
    return str(node.get("kind") or "") if type(node) is dict or isinstance(node, Mapping) else ""


def _zone(value: Any) -> str:
    return str((value.get("kind") if isinstance(value, Mapping) else value) or BATTLEFIELD)


def _sentence(head: str, log: Sequence[str]) -> str:
    return f"{head}: {', '.join(log)}" if log else head


def walk(value: Any) -> Iterator[Mapping[str, Any]]:
    """Every mapping inside `value`, itself included."""
    stack = [value]
    while stack:
        node = stack.pop()
        kind = type(node)
        if kind is str or kind is int or node is None:
            continue
        if kind is dict or isinstance(node, Mapping):
            yield node
            stack.extend(node.values())
        elif isinstance(node, (list, tuple)):
            stack.extend(node)


def parse_mana(text: Any) -> Cost:
    """`{2}{G/W}{U}` -> (2, (("U",), ("G", "W"))). X is 0; a Phyrexian pip is paid with its colour."""
    generic, pips = 0, []
    for symbol in PIP.findall(str(text or "")):
        options = tuple(s for s in symbol.split("/") if s and s in "WUBRGC")
        if symbol.isdigit():
            generic += int(symbol)
        elif options:
            pips.append(options)
        elif symbol != "X":
            generic += 1
    return generic, tuple(sorted(pips, key=len))


def pay(pool: tuple[int, ...], cost: Cost, restricted: bool) -> tuple[int, ...] | None:
    """The pool after paying, the least useful mana first (restricted, colourless, colours, any)."""
    left = list(pool)
    generic, pips = cost
    for options in pips:
        index = next((i for i in map(SYMBOLS.index, options) if left[i]), ANY)
        if not left[index]:
            return None
        left[index] -= 1
    order = ([SYMBOLS.index("r")] if restricted else []) + [SYMBOLS.index("C")]
    for index in [*order, *sorted(range(5), key=lambda i: -left[i]), ANY]:
        spent = min(left[index], generic)
        left[index] -= spent
        generic -= spent
    return None if generic else tuple(left)


def _held(counters: Mapping[str, int]) -> tuple[tuple[str, int], ...]:
    return tuple(sorted((k, n) for k, n in counters.items() if n))


class Machine:
    """The rules of a few cards, executed. Names of `definitions` are cards; tokens are read as they are made."""

    def __init__(self, definitions: Mapping[str, Mapping[str, Any]]) -> None:
        self.definitions = definitions
        self.infos: dict[str, Info] = {}
        self.programs: list[Program] = []
        self.static_cards: set[str] = set()
        self.granting = False
        self.restriction: str | None = None
        self.states = 0
        self.responds = self.pays_life = self.harms = False
        self.commander = False
        """The deck has a commander: "a color in its identity" is any colour its cards ask for."""
        self.beyond: frozenset[str] = frozenset()
        self.beside = ""
        """A payoff of the last search: it stays in play and is no part of the loop."""
        self.cut = False
        """The last search met one of the `MAX_` limits: that it found no loop decides nothing."""
        self.weighing: dict[int, bool] = {}
        self.lands: dict[str, int] = {}
        """A step's words -> how many of my lands it untaps, each for one mana."""
        self.stash, self.most_objects = STASH, MAX_OBJECTS
        """The mana at the start and the objects in play a line may have: raised when a proved loop is made smaller."""
        self.says: dict[str, set[tuple[str, str]]] = {}
        """A step's words -> (card, kind) of the ability it activates."""
        self.reads = False
        """A size or a number of counters decided something since this was last cleared."""

    # -- reading the cards --------------------------------------------------------------------------------

    def info(self, name: str) -> Info:
        found = self.infos.get(name)
        if found is None:
            found = self._read(name, self.definitions[name] if name in self.definitions else EXTRAS[name])
        return found

    def _program(self, node: Mapping[str, Any], card: str, **more: Any) -> int:
        declaration = node.get("declaration") or {}
        self.programs.append(Program(card, node.get("effects") or [], declaration.get("decisions") or [],
                                     extra=declaration.get("additionalCosts") or [], **more))
        return len(self.programs) - 1

    def _ability(self, rule: Mapping[str, Any], name: str) -> int:
        limit = rule.get("activationLimit")
        return self._program(
            rule, name, costs=rule.get("costs") or [], mana=_kind(rule) == "manaAbility",
            active=rule.get("activationCondition"), zone=_zone(rule.get("activationZone")),
            once=str(limit.get("id") or len(self.programs)) if isinstance(limit, Mapping) else "")

    def _read(self, name: str, definition: Mapping[str, Any]) -> Info:
        rules = [r for r in definition.get("rules") or [] if isinstance(r, Mapping) and not any(r.get(g) for g in GATES)]
        type_line = str(definition.get("typeLine") or "").split(" // ")[0]
        cost = str(definition.get("manaCost") or "").split(" // ")[0]
        generic, pips = parse_mana(cost)
        keywords = frozenset(keywords_of(rules))
        colors = definition.get("tokenColors")
        if colors is None:
            colors = card_colors({"manaCost": cost}) | {c for pip in pips for c in pip if c != "C"}
        info = Info(name, definition, type_line, keywords, frozenset(() if "devoid" in keywords else colors),
                    (generic, pips) if cost else None, generic + len(pips))
        paragraphs: list[Mapping[str, Any]] = []
        for rule in rules:
            kind = _kind(rule)
            if kind in {"activatedAbility", "manaAbility"}:
                info.abilities.append(self._ability(rule, name))
            elif kind == "triggeredAbility":
                info.triggers.append(self._program(
                    rule, name, condition={"kind": "and", "operands": [
                        c for c in (rule.get("condition"), rule.get("eventCondition")) if c]}, event=rule.get("event"),
                    zone=_zone(rule.get("triggerZone")), limit=bool(rule.get("triggerLimit"))))
            elif kind == "spellAbility":
                paragraphs.append(rule)
            elif kind == "replacementEffect" and _kind(rule.get("event")) == "wouldEnterBattlefield":
                info.entering.append(rule)
            elif kind == "rulesMarker" and rule.get("startingLoyalty"):
                info.loyalty = int((rule["startingLoyalty"] or {}).get("value") or 0)
            elif kind == "staticAbility":
                self._read_static(rule, info)
            elif kind == "keywordAbility":
                self._read_keyword(rule.get("ability") or {}, info)
        if paragraphs:
            info.spells.append(self._spell(paragraphs, info))
        back = [self._program({"effects": [{
            "kind": "moveCards", "cards": {"kind": "self"},
            "to": {"kind": BATTLEFIELD, "enterWithCounters": [{"counter": counter, "count": 1}]}}]}, name)
            for counter in ("-1/-1", "+1/+1")]
        info.persists, info.undies = back
        self.infos[name] = info
        return info

    def _spell(self, paragraphs: Sequence[Mapping[str, Any]], info: Info) -> int:
        """The paragraphs of a spell are one spell: every cost is paid, every choice made, every effect happens."""
        said = [p.get("declaration") or {} for p in paragraphs]
        decisions = [d for one in said for d in one.get("decisions") or []]
        if len({str(d.get("id")) for d in decisions}) < len(decisions):
            info.played = False  # Two choices under one name: the second would answer for the first.
        return self._program({
            "declaration": {"decisions": decisions, "additionalCosts": [c for one in said for c in one.get("additionalCosts") or []]},
            "effects": [e for p in paragraphs for e in p.get("effects") or []]}, info.name)

    def _read_static(self, rule: Mapping[str, Any], info: Info) -> None:
        zone = _zone((rule.get("activeWhile") or {}).get("zone"))
        for modifier in rule.get("modifiers") or []:
            if _kind(modifier) == "grantActivatedAbility" and isinstance(modifier.get("ability"), Mapping):
                info.grants.append((modifier.get("objects"), self._ability(modifier["ability"], info.name)))
            elif _kind(modifier) == "increaseOwnCastingCost" and modifier.get("per") == "targetBeyondFirst":
                info.one_target = True
            else:
                info.played = info.played and _kind(modifier) in STATICS
                info.statics.append((modifier, rule.get("condition"), zone))

    def _read_keyword(self, ability: Mapping[str, Any], info: Info) -> None:
        kind = _kind(ability)
        if kind == "enchant":
            info.enchant = ability
        elif kind == "equip" and ability.get("costs"):
            creature = {"kind": "permanents", "where": {"kind": "cardTypeContains", "value": "Creature"}}
            node = {"declaration": {"decisions": [{"id": "equipped", "kind": "chooseTargets", "minimum": 1,
                                                    "maximum": 1, "candidates": creature}]},
                    "effects": [{"kind": "attachPermanent", "attachment": {"kind": "self"},
                                 "to": {"kind": "chosenTarget", "id": "equipped"}}]}
            info.abilities.append(self._program(node, info.name, costs=ability["costs"],
                                                active={"kind": "sorceryTiming"}))

    # -- questions about the position ----------------------------------------------------------------------------

    def statics(self, world: World, *kinds: str) -> Iterator[tuple[Mapping[str, Any], Obj]]:
        for source in world.objects if self.static_cards else ():
            if source.card in self.static_cards:
                for modifier, condition, zone in self.info(source.card).statics:
                    if modifier.get("kind") in kinds and zone == source.zone and (
                            condition is None or self.holds(world, condition, {"self": source.id, "live": True})):
                        yield modifier, source

    def _covers(self, world: World, selector: Any, source: Obj, target: Obj) -> bool:
        """`target` is among the permanents a static ability of `source` speaks of."""
        kind = _kind(selector)
        if kind == "self":
            return target.id == source.id
        if kind == "attachedPermanent":
            return source.host == target.id
        if kind not in {"permanents", "eachPermanent"} or target.zone != BATTLEFIELD:
            return False
        if self.side(selector.get("controller") or selector.get("player"), {}) == (OPPONENT,):
            return False
        if selector.get("excludeSource") and target.id == source.id:
            return False
        return self.fits(world, target, selector.get("where"), {"self": source.id, "live": True})

    def keywords(self, world: World, target: Obj) -> set[str]:
        out = set(self.info(target.card).keywords) | target.flags
        for modifier, source in self.statics(world, "grantKeyword"):
            if self._covers(world, modifier.get("objects"), source, target):
                out.add(str(modifier.get("keyword")))
        return out

    def stat(self, world: World, target: Obj, which: str) -> float:
        try:
            value = float(self.info(target.card).definition.get(which) or 0)
        except (TypeError, ValueError):
            value = 0.0
        value += target.held("+1/+1") - target.held("-1/-1")
        for modifier, source in self.statics(world, "modifyPowerToughness"):
            # A filter on size would ask for sizes again: such a bonus is left out.
            if not any(_kind(n) in {"powerOf", "toughnessOf"} for n in walk(modifier.get("objects"))) \
                    and self._covers(world, modifier.get("objects"), source, target):
                value += self.number(world, modifier.get(which), {"self": source.id, "live": True})
        return value

    def types(self, world: World, target: Obj) -> str:
        line = self.info(target.card).type_line
        if target.zone == BATTLEFIELD and target.card in self.static_cards:
            for modifier, _, _ in self.info(target.card).statics:
                if modifier.get("kind") == "removeCardTypeWhile" and self.holds(
                        world, modifier.get("condition"), {"self": target.id, "live": True}):
                    line = line.replace(str(modifier.get("cardType")), "")
        return line

    def creature(self, world: World, target: Obj) -> bool:
        return "Creature" in self.types(world, target)

    def colors(self, target: Obj) -> set[str]:
        return {f[7:] for f in target.flags if f.startswith("colour:")} or set(self.info(target.card).colors)

    def fits(self, world: World, target: Obj, where: Any, context: Context) -> bool:
        """The object passes an IR filter."""
        kind = _kind(where)
        if not kind or kind in {"any", "canBeCastAsSpell"}:
            return True
        if kind == "and":
            return all(self.fits(world, target, w, context) for w in where["operands"])
        if kind == "or":
            return any(self.fits(world, target, w, context) for w in where["operands"])
        if kind == "not":
            return not self.fits(world, target, where["operand"], context)
        info = self.info(target.card)
        if kind in {"cardTypeContains", "typeLineContains"}:
            return str(where["value"]).casefold() in self.types(world, target).casefold()
        if kind == "subtypeContains":
            return str(where["value"]).casefold() in info.type_line.partition("—")[2].casefold().split() \
                or "changeling" in info.keywords
        if kind == "colorContains":
            return COLOR_NAMES.get(str(where.get("value")), "") in self.colors(target)
        if kind == "isColorless":
            return not self.colors(target)
        if kind == "isToken":
            return target.token
        if kind == "isTapped":
            return target.tapped
        if kind == "isLegendary":
            return "Legendary" in info.type_line
        if kind == "isPermanentCard":
            return not info.spell
        if kind == "nameEquals":
            return info.name.casefold() == str(where["value"]).casefold()
        if kind == "hasKeyword":
            return str(where.get("keyword") or where.get("value")) in self.keywords(world, target)
        if kind == "manaCostEquals":
            return str(info.definition.get("manaCost") or "") == str(where.get("value") or "")
        if kind == "sharesCharacteristic" and where.get("characteristic") == "permanentType":
            others = [self.get(world, i) for i in self.refs(world, where.get("object"), context)]
            kinds = ("Artifact", "Creature", "Enchantment", "Land", "Planeswalker", "Battle")
            mine = self.types(world, target)
            return any(k in mine and k in self.types(world, o) for o in others if o is not None for k in kinds)
        if kind in {"isAttacking", "isBlocking", "isUnblockedAttacker"}:
            return False
        if kind == "compare":
            inner = {**context, "candidate": target}
            return OPERATORS[where["operator"]](self.number(world, where["left"], inner),
                                                self.number(world, where["right"], inner))
        raise Unknown(kind)

    @staticmethod
    def get(world: World, index: Any) -> Obj | None:
        for target in world.objects:
            if target.id == index:
                return target
        return None

    def side(self, player: Any, context: Context) -> tuple[str, ...]:
        """The players an expression names. Every object of the machine is mine."""
        kind = _kind(player)
        if not kind or kind in {"controllerOf", "ownerOf"}:
            return (ME,)
        if kind in {"opponentsOf", "eachOpponent", "playersExcept"}:
            return (OPPONENT,)
        if kind in {"eachPlayer", "players"}:
            return (ME, OPPONENT)
        if kind == "player":
            return self.side(player.get("player"), context)
        if kind in {"chosenTarget", "chosenTargets", "boundValue"} and str(player.get("id")) in context:
            return tuple(c for c in context[str(player["id"])] if c in {ME, OPPONENT})
        raise Unknown(kind)

    def refs(self, world: World, ref: Any, context: Context) -> tuple[Any, ...]:
        """The objects (ids) or players an expression names; cards the machine does not track are left out."""
        kind = _kind(ref)
        if kind == "self":
            return (context["self"],) if context.get("live") else ()
        for kinds, name in ((("chosenTarget", "chosenTargets", "chosenObject", "boundValue"), "id"),
                            (("decisionResult",), "decisionId"), (("boundObjects", "singleBoundObject"), "binding")):
            if kind in kinds:
                found = context.get(str(ref.get(name)))
                return found if isinstance(found, tuple) else ()
        if kind in {"triggeringCard", "triggeringPermanent", "observedEventObject"}:
            return tuple(context.get("event") or ())
        if kind in {"attachedPermanent", "attachedObject"}:
            source = self.get(world, context.get("self"))
            return (source.host,) if source is not None and source.host is not None else ()
        if kind in {"cardsExiledWithSource", "cardExiledWithSource", "linkedObject"}:
            return tuple(context.get("links") or dict(world.links).get(context.get("self", -1), ()))
        if kind == "setDifference":
            gone = set(self.refs(world, ref.get("right"), context))
            return tuple(i for i in self.refs(world, ref.get("left"), context) if i not in gone)
        if kind == "filterObjects":
            named = [self.get(world, i) for i in self.refs(world, ref.get("objects"), context)]
            return tuple(o.id for o in named if o is not None and self.fits(world, o, ref.get("where"), context))
        if kind == "libraryTopCards":
            return tuple(o.id for o in world.objects if o.zone == TOP)[:1]
        return self.candidates(world, ref, context)

    def candidates(self, world: World, source: Any, context: Context) -> tuple[Any, ...]:
        kind = _kind(source)
        where = source.get("where") if source else None
        if kind == "union":
            parts = [self.candidates(world, s, context) for s in source.get("operands") or source.get("options") or []]
            return tuple(dict.fromkeys(i for p in parts for i in p))
        if kind == "anyTarget":
            mine = [o.id for o in world.objects if o.zone == BATTLEFIELD and self.creature(world, o)] if self.harms else []
            return (OPPONENT, *mine)
        if kind == "opponentsOf":
            return (OPPONENT,)
        if kind == "players":
            return (OPPONENT,) if _kind(where) == "isOpponentOf" else (OPPONENT, ME)
        if kind in {"permanents", "eachPermanent"}:
            player, zone = source.get("controller") or source.get("player"), BATTLEFIELD
        elif kind in {"cards", "cardsInZone"}:
            holder = source.get("zone") or {}
            player, zone = holder.get("player") or holder.get("owner"), _zone(holder)
        else:
            raise Unknown(kind)
        if player is not None and ME not in self.side(player, context):
            return ()
        return tuple(o.id for o in world.objects if o.zone == zone
                     and not (source.get("excludeSource") and o.id == context.get("self"))
                     and self.fits(world, o, where, context))

    def number(self, world: World, value: Any, context: Context) -> float:
        if isinstance(value, (int, float)):
            return float(value)
        kind = _kind(value)
        if kind == "integer":
            return float(value["value"])
        if kind in {"powerOf", "toughnessOf", "manaValueOf", "colorCountOf", "countCounters"}:
            return self._measure(world, kind, value, context)
        if kind == "countPermanents":
            return float(len(self.candidates(world, {**value, "kind": "permanents"}, context)))
        if kind == "countObjects":
            return float(len(self.refs(world, value.get("objects"), context)))
        if kind == "devotion":
            wanted = {COLOR_NAMES.get(str(c), "") for c in value.get("colors") or []}
            costs = [self.info(o.card).cost for o in world.objects if o.zone == BATTLEFIELD]
            return float(sum(1 for cost in costs if cost is not None for pip in cost[1] if wanted & set(pip)))
        name = str(value.get("decisionId") or value.get("id") or "") if isinstance(value, Mapping) else ""
        if kind in {"decisionResult", "boundValue"} and isinstance(context.get(name), (int, float)):
            return float(context[name])
        if kind == "decisionResult" and name == "xValue":
            return 0.0
        if kind == "triggeringSpellManaValue" and "worth" in context:
            return float(context["worth"])
        if kind == "manaSpentToCast" and _kind(value.get("spell")) == "triggeringSpell" and "spent" in context:
            return float(context["spent"])
        if "amount" in context and (kind == "eventQuantity"
                                    or (kind == "decisionResult" and name.endswith(("Amount", "Count")))):
            return float(context["amount"])
        if kind in {"add", "subtract", "minimum", "maximum", "multiply"}:
            parts = [self.number(world, v, context)
                     for v in (value.get("operands") or [value.get("left"), value.get("right")])]
            if kind in {"add", "minimum", "maximum"}:
                return sum(parts) if kind == "add" else min(parts) if kind == "minimum" else max(parts)
            return parts[0] - parts[1] if kind == "subtract" else parts[0] * parts[1]
        raise Unknown(kind)

    def _measure(self, world: World, kind: str, value: Mapping[str, Any], context: Context) -> float:
        ref = value.get("object")
        target: Obj | None
        if _kind(ref) == "candidate":
            target = context.get("candidate")
        else:
            found = context.get("self") if _kind(ref) == "self" else next(iter(self.refs(world, ref, context)), None)
            target = self.get(world, found)
        if target is None:
            raise Unknown(kind)
        if kind == "manaValueOf":
            return float(self.info(target.card).mana_value)
        if kind == "colorCountOf":
            return float(len(self.colors(target)))
        self.reads = True
        if kind == "countCounters":
            return float(target.held(str(value.get("counter"))))
        return self.stat(world, target, "power" if kind == "powerOf" else "toughness")

    def holds(self, world: World, condition: Any, context: Context) -> bool:
        kind = _kind(condition)
        if not kind or kind == "always":
            return True
        if kind == "and":
            return all(self.holds(world, c, context) for c in condition["operands"])
        if kind == "or":
            return any(self.holds(world, c, context) for c in condition["operands"])
        if kind == "not":
            return not self.holds(world, condition["operand"], context)
        if kind == "compare":
            return OPERATORS[condition["operator"]](self.number(world, condition["left"], context),
                                                    self.number(world, condition["right"], context))
        if kind == "objectMatchesFilter":
            named = [self.get(world, i) for i in self.refs(world, condition.get("object"), context)]
            return any(o is not None and self.fits(world, o, condition.get("where"), context) for o in named)
        if kind == "targetLegal":
            return bool(context.get(str(condition.get("target"))))
        if kind == "selectionContains":
            name = str((condition.get("selection") or {}).get("decisionId"))
            return condition.get("value") in (context.get(name) or ())
        if kind in {"sourceOnBattlefield", "objectOnBattlefield"}:
            source = self.get(world, context.get("self"))
            return bool(context.get("live")) and source is not None and source.zone == BATTLEFIELD
        if kind == "sorceryTiming":
            return not world.stack
        if kind in NEVER:
            return False
        if kind == "wasCastFromZone" and "castFrom" in context:
            return bool(context["castFrom"] == _zone(condition.get("zone")))
        if kind == "controlsPermanent":
            return bool(self.candidates(world, {**condition, "kind": "permanents"}, context))
        raise Unknown(kind)

    # -- changing the position ---------------------------------------------------------------------------------

    @staticmethod
    def put(world: World, changed: Obj) -> World:
        return world._replace(objects=tuple(changed if o.id == changed.id else o for o in world.objects))

    @staticmethod
    def tell(world: World, *event: Any) -> World:
        return world._replace(events=(*world.events, event))

    @staticmethod
    def gains(world: World, name: str, amount: float) -> World:
        gain = list(world.gain)
        gain[GAINS.index(name)] += amount
        return world._replace(gain=tuple(gain))

    @staticmethod
    def add_mana(world: World, symbol: str, amount: int) -> World:
        pool = list(world.mana)
        pool[SYMBOLS.index(symbol)] = min(MANA_CAP, pool[SYMBOLS.index(symbol)] + amount)
        return world._replace(mana=tuple(pool))

    def lose_life(self, world: World, player: str, amount: float) -> World:
        if amount <= 0:
            return world
        world = world._replace(life=world.life - amount) if player == ME else self.gains(world, "damage", amount)
        return self.tell(world, "lost", player, amount)

    def gain_life(self, world: World, amount: float) -> World:
        return self.tell(world._replace(life=world.life + amount), "gained", amount) if amount > 0 else world

    def counters(self, world: World, target: Obj, kind: str, amount: int, paying: bool = False) -> World:
        """Put counters: prevention and replacement first; "can't have counters put on it" cannot pay a cost."""
        for modifier, source in self.statics(world, "preventCounters"):
            if modifier.get("counter") in {None, kind} and self._covers(world, modifier.get("objects"), source, target):
                if paying:
                    raise Unknown("counters")
                return world
        for modifier, _source in self.statics(world, "replaceEventQuantity"):
            event = modifier.get("event") or {}
            if _kind(event) == "counterPlacement" and event.get("counter") in {None, kind} \
                    and self.fits(world, target, event.get("where"), {}):
                amount = int(max(0, self.number(world, modifier.get("quantity"), {"amount": amount})))
        if amount <= 0:
            return world
        held = dict(target.counters)
        held[kind] = held.get(kind, 0) + amount
        cancelled = min(held.get("+1/+1", 0), held.get("-1/-1", 0))
        if cancelled:
            held["+1/+1"] -= cancelled
            held["-1/-1"] -= cancelled
        return self.tell(self.put(world, target._replace(counters=_held(held))), "counters", target.id, kind, amount)

    def leave(self, world: World, index: int, zone: str) -> World:
        """Move an object: what refers to it on the stack or on the battlefield loses it (CR 400.7)."""
        old = self.get(world, index)
        if old is None or old.zone == zone:
            return world
        if old.zone == BATTLEFIELD:
            kept = tuple(sorted(self.keywords(world, old) & {"persist", "undying"}))
            world = self.tell(world, "left", old, zone == GRAVEYARD, kept, dict(world.links).get(index, ()))
        new = Obj(old.id, old.card, zone, token=old.token)
        gone = old.token and zone not in {STACK, BATTLEFIELD}
        objects = tuple(new if o.id == index else (o._replace(host=None) if o.host == index else o)
                        for o in world.objects if not (gone and o.id == index))
        return world._replace(objects=objects, stack=tuple(self._forget(i, index) for i in world.stack),
                              links=tuple((s, k) for s, k in world.links if s != index))

    @staticmethod
    def _forget(item: Item, index: int) -> Item:
        binds = tuple((k, tuple(x for x in v if x != index) if isinstance(v, tuple) else v) for k, v in item.binds)
        return item._replace(live=item.live and item.source != index, binds=binds)

    def to_zone(self, world: World, index: int, zone: str) -> World:
        for modifier, _source in self.statics(world, "replaceGraveyardDestination"):
            if zone == GRAVEYARD:
                zone = _zone(modifier.get("to"))
        return self.leave(world, index, zone)

    def enter(self, world: World, index: int, tapped: bool = False,
              counters: Sequence[tuple[str, int]] = ()) -> Iterator[World]:
        """Put an object onto the battlefield, an Aura on each thing it can enchant."""
        old = self.get(world, index)
        if old is None or self.info(old.card).spell:
            return
        info = self.info(old.card)
        world = self.leave(world, index, STACK)
        held: dict[str, int] = {"loyalty": info.loyalty} if info.loyalty else {}
        for kind, n in counters:
            held[kind] = held.get(kind, 0) + n
        for rule in info.entering:
            context = {"self": index, "live": True}
            for change in rule.get("replacement") or []:
                if _kind(change) not in {"setEnteringState", "putEnteringCounters", "storeDecision"}:
                    raise Unknown("how it enters")  # Mox Diamond: a land discarded, or the graveyard.
                if _kind(change) == "storeDecision" or not self.holds(world, rule.get("condition"), context):
                    continue
                tapped = tapped or bool(change.get("tapped"))
                if _kind(change) == "putEnteringCounters":
                    kind = str(change.get("counter"))
                    held[kind] = held.get(kind, 0) + int(self.number(world, change.get("count"), context))
        hosts: tuple[int | None, ...] = (None,)
        if info.enchant is not None:
            zone = GRAVEYARD if "raveyard" in str(info.enchant.get("zone") or "") else BATTLEFIELD
            hosts = tuple(o.id for o in world.objects if o.zone == zone and o.id != index
                          and self.fits(world, o, info.enchant.get("where"), {}))
            if not hosts:
                yield self.leave(world, index, GRAVEYARD)
                return
        for host in hosts:
            new = Obj(index, old.card, BATTLEFIELD, tapped, self._taps(info), (), host, token=old.token)
            after = self.tell(self.put(world, new), "entered", index)
            events = after.events
            for kind, n in sorted(held.items()):
                after = self.counters(after, self.get(after, index) or new, kind, n)
            yield after._replace(events=events)

    def _taps(self, info: Info) -> bool:
        """Summoning sickness matters to it: a creature that pays {T} or {Q}, or may be given such a cost."""
        return "Creature" in info.type_line and (self.granting or any(
            _kind(c) in {"tap", "untap"} and _kind(c.get("object")) == "self"
            for a in info.abilities for c in self.programs[a].costs))

    def token_card(self, token: Mapping[str, Any]) -> str:
        """The definition of a token described by the IR, kept under a name of its own."""
        if _kind(token) == "namedToken":
            key = f"{token.get('name')} token"
            if str(token.get("name")) not in NAMED_TOKENS:
                raise Unknown(key)
            definition: dict[str, Any] = {**NAMED_TOKENS[str(token["name"])], "name": key, "tokenColors": ()}
        else:
            if not token.get("types"):
                raise Unknown("token")
            rules = [a if isinstance(a, Mapping) else {"kind": "keywordAbility", "ability": {"kind": a}}
                     for a in token.get("abilities") or []]
            subtypes = " ".join(map(str, token.get("subtypes") or []))
            types = " ".join(map(str, [*(token.get("supertypes") or []), *token["types"]]))
            power, toughness = (self.number(World(()), token.get(k) or 0, {}) for k in ("power", "toughness"))
            name = f"{power:g}/{toughness:g} {subtypes} token"
            key = name + json.dumps([rules, token.get("colors"), types], sort_keys=True)
            definition = {"name": name, "typeLine": f"{types} — {subtypes}",
                          "rules": rules, "power": str(power), "toughness": str(toughness),
                          "tokenColors": tuple(COLOR_NAMES.get(str(c), "") for c in token.get("colors") or [])}
        if key not in self.infos:
            self._read(key, definition)
        return key

    def title(self, card: str) -> str:
        """The name to print: a token is kept under a longer one."""
        return str(self.info(card).definition.get("name") or card)

    def name(self, world: World, index: Any) -> str:
        if index in {ME, OPPONENT}:
            return "you" if index == ME else "the opponent"
        target = self.get(world, index)
        if target is None:
            return "it"
        info = self.info(target.card)
        named = self.title(target.card)
        return f"{named} (token copy)" if target.token and "tokenColors" not in info.definition else named

    def names(self, world: World, ids: Sequence[Any]) -> str:
        return " and ".join(self.name(world, i) for i in ids)

    # -- effects -----------------------------------------------------------------------------------------------

    def run(self, world: World, effects: Sequence[Mapping[str, Any]], context: Context) -> Iterator[Outcome]:
        if not effects:
            yield world, context, ()
            return
        for after, bound, log in self.effect(world, effects[0], context):
            for final, last, more in self.run(after, effects[1:], bound):
                yield final, last, log + more

    def effect(self, world: World, effect: Mapping[str, Any], context: Context) -> Iterator[Outcome]:
        kind = _kind(effect)
        method = getattr(self, f"_do_{kind}", None)
        if method is not None:
            yield from method(world, effect, context)
        elif kind in IGNORED:
            yield world, context, ()
        else:
            raise Unknown(kind)

    def _mine(self, effect: Mapping[str, Any], context: Context) -> None:
        """The choice is mine and free: what an opponent or chance decides stops the line."""
        for who in (effect.get("performer"), effect.get("player")):
            if who is not None and self.side(who, context) != (ME,):
                raise Unknown("the choice of another player")
        if any(effect.get(k) for k in ("selection", "setConstraints", "sameLandType", "extremum", "oncePerTurn")):
            raise Unknown("how it is chosen")

    def _do_optionalEffects(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        self._mine(effect, context)
        yield from self.run(world, effect.get("effects") or [], context)
        yield world, context, ()

    def _do_simultaneous(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        yield from self.run(world, effect.get("effects") or [], context)

    def _do_chooseOneEffect(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        self._mine(effect, context)
        for option in effect.get("options") or []:
            yield from self.run(world, option.get("effects") or [], context)

    def _do_conditional(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        yes = self.holds(world, effect.get("condition"), context)
        yield from self.run(world, effect.get("then" if yes else "else") or [], context)

    _do_conditionalEffect = _do_conditional

    def _do_optionalPayCostPerformEffects(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        self._mine(effect, context)
        for paid, bound, log in self.pay_cost(world, effect.get("cost") or {}, context, None):
            text = f"pay {(effect.get('cost') or {}).get('manaCost')}" if not log else ""
            for after, last, more in self.run(paid, effect.get("effects") or [], bound):
                yield after, last, (*log, *([text] if text else []), *more)
        yield from self.run(world, effect.get("declineEffects") or [], context)

    def _do_bind(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        value: Any
        try:
            value = self.number(world, effect.get("value"), context)
        except Unknown:
            value = self.refs(world, effect.get("value"), context)
        yield world, {**context, str(effect.get("id")): value}, ()

    def _do_forEachObject(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        outcomes: list[Outcome] = [(world, context, ())]
        for index in self.refs(world, effect.get("objects"), context):
            outcomes = [(w2, c2, log + more) for w, c, log in outcomes for w2, c2, more in
                        self.run(w, effect.get("effects") or [], {**c, str(effect.get("bind")): (index,)})]
        yield from outcomes

    def _do_untapPermanent(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        log = []
        for index in self.refs(world, effect.get("permanent") or effect.get("objects"), context):
            if index == LANDS:
                amount = int(context.get("lands", 1))
                world = self.add_mana(world, "*", amount)
                log.append(f"untap {amount} lands, for {amount} mana")
                self.lands[log[-1]] = amount
            elif (target := self.get(world, index)) is not None and target.zone == BATTLEFIELD and target.tapped:
                world = self.tell(self.put(world, target._replace(tapped=False)), "untapped", index)
                log.append(f"untap {self.name(world, index)}")
        yield world, context, tuple(log)

    _do_untapPermanents = _do_untapPermanent

    def _do_tapPermanent(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        log = []
        for index in self.refs(world, effect.get("permanent") or effect.get("objects"), context):
            target = self.get(world, index)
            if target is not None and target.zone == BATTLEFIELD and not target.tapped:
                world = self.tell(self.put(world, target._replace(tapped=True)), "tapped", index)
                log.append(f"tap {self.name(world, index)}")
        yield world, context, tuple(log)

    def _do_createTokens(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        token = effect.get("token") or {}
        copies = _kind(token) == "copyOf"
        if self.side(effect.get("controller"), context) != (ME,):
            raise Unknown("tokens for others")
        tapped = bool(effect.get("tapped") or effect.get("attacking") or effect.get("blockingAttacker"))
        flags: set[str] = set()
        if copies:
            targets = [self.get(world, i) for i in self.refs(world, token.get("object"), context)]
            if not targets and _kind(token.get("object")) == "self":
                raise Unknown("copy of what is gone")
            cards = [t.card for t in targets if t is not None]
            for change in token.get("except") or []:
                if _kind(change) == "grantKeyword":
                    flags.add(str(change.get("keyword")))
                elif _kind(change) == "grantAbility":
                    if _kind((change.get("ability") or {}).get("event")) != "stepBegan":
                        raise Unknown("ability of a copy")
                elif _kind(change) not in {"addCardType", "addSubtype"}:
                    raise Unknown(_kind(change))
        else:
            cards = [self.token_card(token)]
        cards *= int(self.number(world, effect.get("quantity", 1), context))
        if len(world.objects) + len(cards) > self.most_objects:
            self.cut = True
            raise Unknown("too many tokens")
        worlds, made = [world], []
        for card in cards:
            index = max(o.id for o in worlds[0].objects) + 1
            made.append(index)
            grown = []
            for current in worlds:
                born = current._replace(objects=(*current.objects, Obj(index, card, STACK, token=True)))
                for after in self.enter(born, index, tapped):
                    here = self.get(after, index)
                    grown.append(self.put(after, here._replace(flags=frozenset(flags))) if here is not None else after)
            worlds = grown
        kinds = [f"{cards.count(c)} x {self.title(c)}" if cards.count(c) > 1 else f"a {self.title(c)}"
                 for c in dict.fromkeys(cards)]
        text = (f"create {'a token copy of ' + self.title(cards[0]) if copies else ' and '.join(kinds)}",) if cards else ()
        for after in worlds:
            yield after, {**context, str(effect.get("bind") or "createdTokens"): tuple(made)}, text

    def _names_lands(self, ref: Mapping[str, Any]) -> bool:
        """The permanents named would include my lands, which are not objects here."""
        try:
            return self.fits(World(()), Obj(0, BASIC_LAND, BATTLEFIELD), ref.get("where"), {})
        except Unknown:
            return False

    @staticmethod
    def _link(world: World, source: int, ids: tuple[int, ...]) -> World:
        return world._replace(links=(*((s, k) for s, k in world.links if s != source), (source, ids)))

    def _do_exilePermanent(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        ref = effect.get("permanent") or {}
        kept = []
        text = f"exile {self.names(world, self.refs(world, ref, context))}"
        for index in self.refs(world, ref, context):
            target = self.get(world, index)
            if target is not None and target.zone == BATTLEFIELD:
                world = self.leave(world, index, EXILE)
                kept += [] if target.token else [index]
        log = (text,) if kept else ()
        if _kind(ref) == "eachPermanent" and self._names_lands(ref):
            kept.append(LANDS)
        if effect.get("linkToSource") and context.get("live"):
            world = self._link(world, context["self"], tuple(kept))
        yield world, {**context, str(effect.get("bind") or "exiled"): tuple(kept)}, log

    def _do_moveCards(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        to = effect.get("to") or {}
        zone = _zone(to)
        if isinstance(to, Mapping) and (to.get("faceDown") or not MOVE_KEYS.issuperset(to)):
            raise Unknown("how it moves")
        if to.get("player") is not None and self.side(to["player"], context) != (ME,):
            raise Unknown("another player's zone")
        named = self.refs(world, effect.get("cards"), context)
        origin = _zone(effect["from"]) if effect.get("from") else None
        ids = tuple(o.id for i in named if (o := self.get(world, i)) is not None and origin in {None, o.zone})
        context = {**context, str(effect.get("bind") or "moved"): ids}
        verb = "exile" if zone == EXILE else "return"
        text: Log = (f"{verb} {self.names(world, ids)}" + ("" if zone == EXILE else f" to the {zone}" if zone != HAND
                                                            else " to hand"),) if ids else ()
        if zone != BATTLEFIELD:
            for index in ids:
                world = self.to_zone(world, index, GONE if zone == TOP and to.get("position") != "top" else zone)
            yield world, context, text
            return
        if LANDS in named:
            world = self.add_mana(world, "*", 1)
            text = (*text, "your lands come back untapped (one mana per land)")
            self.lands[text[-1]] = 1
        counters = [(str(c.get("counter")), int(self.number(world, c.get("count"), context)))
                    for c in to.get("enterWithCounters") or []]
        worlds = [world]
        for index in ids:
            worlds = [w2 for w in worlds for w2 in self.enter(w, index, bool(to.get("tapped")), counters)]
        for after in worlds:
            if effect.get("linkToSource") and context.get("live"):
                after = self._link(after, context["self"], ids)
            yield after, context, text

    def _do_returnToOwnersHand(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        ids = self.refs(world, effect.get("object") or effect.get("objects"), context)
        text = (f"return {self.names(world, ids)} to hand",) if ids else ()
        for index in ids:
            world = self.leave(world, index, HAND)
        yield world, context, text

    def _do_putPermanentOnOwnerLibrary(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        ids = self.refs(world, effect.get("permanent"), context)
        text = (f"put {self.names(world, ids)} on top of the library",) if ids else ()
        for index in ids:
            world = self.leave(world, index, TOP if effect.get("position") == "top" else GONE)
        yield world, context, text

    def _do_sacrificePermanent(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        ids = tuple(i for i in self.refs(world, effect.get("permanent") or effect.get("objects"), context)
                    if (o := self.get(world, i)) is not None and o.zone == BATTLEFIELD)
        text = (f"sacrifice {self.names(world, ids)}",) if ids else ()
        for index in ids:
            world = self.to_zone(world, index, GRAVEYARD)
        yield world, context, text

    def _do_sacrificePermanents(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        """All of some permanents, or a number of them each player chooses."""
        if effect.get("player") is not None and ME not in self.side(effect["player"], context):
            yield world, context, ()
            return
        if effect.get("objects"):
            yield from self._do_sacrificePermanent(world, {"objects": effect["objects"]}, context)
            return
        found = self.candidates(world, {**effect, "kind": "permanents", "player": None}, context)
        count = min(len(found), int(self.number(world, effect.get("count", 1), context)))
        for chosen in itertools.islice(itertools.combinations(found, count), MAX_CHOICES):
            yield from self._do_sacrificePermanent(
                world, {"objects": {"kind": "boundObjects", "binding": "sacrificed"}}, {**context, "sacrificed": chosen})

    def _do_forEachPlayer(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        outcomes: list[Outcome] = [(world, context, ())]
        for player in self.side(effect.get("players"), context):
            outcomes = [(w2, c2, log + more) for w, c, log in outcomes for w2, c2, more in
                        self.run(w, effect.get("effects") or [], {**c, str(effect.get("bind")): (player,)})]
        yield from outcomes

    def _do_ventureDungeon(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        """Only counted: which dungeon I am in, and what its rooms do, is not played."""
        yield self.gains(world, "ventures", 1), context, ("venture into the dungeon",)

    def _do_counterSpell(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        """A spell of mine (the opponent casts none): it goes to the graveyard, or to exile."""
        log = []
        for index in self.refs(world, effect.get("spell"), context):
            item = next((i for i in world.stack if i.source == index and i.kind in {"spell", "permanent"}), None)
            target = self.get(world, index)
            if item is None or target is None or target.zone != STACK \
                    or any(_kind(n) == "cantBeCountered" for n in walk(self.info(target.card).definition.get("rules"))):
                continue
            log.append(f"counter {self.name(world, index)}")
            world = world._replace(stack=tuple(i for i in world.stack if i is not item))
            world = self.to_zone(world, index, EXILE if effect.get("exileInstead") else GRAVEYARD)
        yield world, context, tuple(log)

    def _do_discardHand(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        if ME in self.side(effect.get("player"), context):
            for index in [o.id for o in world.objects if o.zone == HAND]:
                world = self.tell(self.to_zone(world, index, GRAVEYARD), "discarded")
        yield world, context, ()

    def _do_destroyPermanent(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        ids = tuple(i for i in self.refs(world, effect.get("permanent") or effect.get("objects"), context)
                    if (o := self.get(world, i)) is not None and "indestructible" not in self.keywords(world, o))
        text = (f"destroy {self.names(world, ids)}",) if ids else ()
        for index in ids:
            world = self.to_zone(world, index, GRAVEYARD)
        yield world, context, text

    def _do_dealDamage(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        amount = self.number(world, effect.get("amount"), context)
        ref = effect.get("recipient")
        recipients: tuple[Any, ...] = self.side(ref, context) if _kind(ref) in {
            "opponentsOf", "eachOpponent", "controllerOf", "eachPlayer", "ownerOf"} else self.refs(world, ref, context)
        source = self.get(world, context.get("self"))
        log, hurt = [], []
        for who in recipients:
            if who in {ME, OPPONENT}:
                world = self.lose_life(world, who, amount)
                if who == OPPONENT and source is not None:
                    world = self.tell(world, "struck", source.id, amount)
            elif (target := self.get(world, who)) is not None and target.zone == BATTLEFIELD:
                world = self.tell(self.put(world, target._replace(damage=target.damage + amount)), "hurt", who, amount)
                hurt.append(who)
            else:
                continue
            log.append(f"{amount:g} damage to {self.name(world, who)}")
        if log and source is not None and "lifelink" in self.keywords(world, source):
            world = self.gain_life(world, amount * len(log))
            log.append(f"gain {amount:g} life (lifelink)")
        yield world, {**context, str(effect.get("bind") or "damaged"): tuple(hurt)}, tuple(log)

    def _do_gainLife(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        amount = self.number(world, effect.get("amount"), context)
        if ME not in self.side(effect.get("player"), context):
            raise Unknown("life for others")
        yield self.gain_life(world, amount), context, (f"gain {amount:g} life",)

    def _do_loseLife(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        amount = self.number(world, effect.get("amount"), context)
        log = []
        for who in self.side(effect.get("player"), context):
            world = self.lose_life(world, who, amount)
            log.append(f"{'you lose' if who == ME else 'the opponent loses'} {amount:g} life")
        yield world, context, tuple(log)

    def _do_addMana(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        mana = effect.get("mana")
        kind = _kind(mana)
        if effect.get("player") is not None and self.side(effect["player"], context) != (ME,):
            raise Unknown("mana for others")
        made: list[tuple[str, int]]
        if isinstance(mana, str):
            generic, pips = parse_mana(mana)
            made = [("C", generic)] + [(p[0] if len(p) == 1 else "*", 1) for p in pips]
        elif kind == "chooseOne":
            for option in mana.get("options") or []:
                yield from self._do_addMana(world, {**effect, "mana": option}, context)
            return
        elif kind == "eachColorAmongPermanents":
            made = [(c, 1) for c in sorted({c for o in world.objects if o.zone == BATTLEFIELD for c in self.colors(o)})]
        elif kind in {"chooseColor", "fixedMana", "manaTypesProducedByEvent"} or (
                kind == "chooseCommanderColor" and self.commander):
            symbol = {"chooseColor": "*", "chooseCommanderColor": "*", "fixedMana": str(mana.get("symbol"))}.get(kind, context.get("symbol"))
            if not symbol or symbol not in SYMBOLS:
                raise Unknown(kind)
            made = [(symbol, int(self.number(world, mana.get("amount", 1), context)))]
        else:
            raise Unknown(kind or "mana")
        if limit := effect.get("spendRestriction"):
            text = json.dumps(limit, sort_keys=True)
            if _kind(limit) != "castSpellOrActivateAbility" or self.restriction not in {None, text}:
                raise Unknown("restricted mana")
            self.restriction = text
            made = [("r", n) for _, n in made]
        made = [(s, n) for s, n in made if n]
        for symbol, amount in made:
            world = self.add_mana(world, symbol, amount)
        shown = "".join({"*": "{any}", "r": "{C}"}.get(s, f"{{{s}}}") * n for s, n in made)
        yield world, {**context, "symbol": made[0][0] if made else None}, (f"add {shown}",) if made else ()

    def _do_mill(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        amount = self.number(world, effect.get("count"), context)
        log = []
        for who in self.side(effect.get("player"), context):
            if who == OPPONENT:
                world = self.gains(world, "mill", amount)
                log.append(f"the opponent mills {amount:g}")
                continue
            top = [o.id for o in world.objects if o.zone == TOP][:int(amount)]
            for index in top:
                world = self.to_zone(world, index, GRAVEYARD)
            world = self.gains(world, "selfMill", amount - len(top))
            log.append(f"you mill {amount:g}")
        yield world, {**context, str(effect.get("bind") or "milled"): ()}, tuple(log)

    def _do_drawCards(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        if any(True for _ in self.statics(world, "replaceDraw", "prohibitPlayerAction", "drawLimitPerTurn")):
            raise Unknown("replaced draw")
        amount = int(self.number(world, effect.get("count"), context))
        if ME in self.side(effect.get("player"), context):
            for _ in range(amount):
                top = next((o.id for o in world.objects if o.zone == TOP), None)
                world = self.leave(world, top, HAND) if top is not None else self.gains(world, "draws", 1)
                world = world if top is not None else world._replace(spare=min(world.spare + 1, MAX_SPARE))
                world = self.tell(world, "drew")
        yield world, context, (f"draw {amount}",) if amount else ()

    def _do_putCounters(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        amount, kind = int(self.number(world, effect.get("count"), context)), str(effect.get("counter"))
        log = []
        for index in self.refs(world, effect.get("permanent") or effect.get("object"), context):
            target = self.get(world, index)
            if target is not None and target.zone == BATTLEFIELD:
                world = self.counters(world, target, kind, amount)
                log.append(f"put {amount} {kind} counter{'s' if amount > 1 else ''} on {self.name(world, index)}")
        yield world, context, tuple(log)

    def _do_grantKeyword(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        keyword = str(effect.get("keyword"))
        log = []
        if keyword in {"haste", "lifelink", "persist", "undying", "indestructible"}:
            for index in self.refs(world, effect.get("object") or effect.get("objects"), context):
                target = self.get(world, index)
                if target is not None and target.zone == BATTLEFIELD and keyword not in target.flags:
                    world = self.put(world, target._replace(flags=target.flags | {keyword}))
                    log.append(f"{self.name(world, index)} gains {keyword}")
        yield world, context, tuple(log)

    def _do_setColors(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        colors = {f"colour:{c}" for c in effect.get("colors") or []}
        log = []
        for index in self.refs(world, effect.get("object"), context):
            target = self.get(world, index)
            if target is not None:
                kept = {f for f in target.flags if not f.startswith("colour:")}
                world = self.put(world, target._replace(flags=frozenset(kept | colors)))
                log.append(f"{self.name(world, index)} becomes {'/'.join(effect.get('colors') or [])}")
        yield world, context, tuple(log)

    def _do_modifyPowerToughness(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        """Until end of turn: only my gain is counted (the size itself stays, a smaller claim)."""
        if self.number(world, effect.get("toughness", 0), context) < 0:
            raise Unknown("shrinking")
        power, toughness = (int(self.number(world, effect.get(k, 0), context)) for k in ("power", "toughness"))
        log = []
        for index in self.refs(world, effect.get("object") or effect.get("objects"), context):
            if (target := self.get(world, index)) is not None and target.zone == BATTLEFIELD:
                world = self.tell(world, "boosted", index, power, toughness)
                log.append(f"{self.name(world, index)} gets {power:+d}/{toughness:+d}")
        yield self.gains(world, "power", self.number(world, effect.get("power", 0), context)), context, tuple(log)

    def _do_grantExtraTurn(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        if self.side(effect.get("player"), context) != (ME,):
            raise Unknown("turn for others")
        yield self.gains(world, "turns", 1), context, ("take an extra turn",)

    def _do_attachPermanent(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        for index in self.refs(world, effect.get("attachment"), context):
            for host in self.refs(world, effect.get("to"), context):
                attached, to = self.get(world, index), self.get(world, host)
                if attached is not None and to is not None and attached.zone == to.zone == BATTLEFIELD:
                    world = self.put(world, attached._replace(host=host))
        yield world, context, ()

    def _do_discardCards(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        """Cards I drew and do not track go first when there are enough, or else the tracked cards of my hand."""
        if ME in self.side(effect.get("player"), context):
            count = int(self.number(world, effect.get("count"), context))
            if world.spare >= count and not effect.get("cards"):
                for _ in range(count):
                    world = self.tell(world._replace(spare=world.spare - 1), "discarded")
                yield world, context, ()
                return
            held = [o.id for o in world.objects if o.zone == HAND]
            for index in held[:int(self.number(world, effect.get("count"), context))]:
                world = self.tell(self.to_zone(world, index, GRAVEYARD), "discarded")
        yield world, context, ()

    def _do_chooseCards(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        self._mine(effect, context)
        ref = effect.get("from") or effect.get("candidates")
        found = [o.id for i in self.refs(world, ref, context) if (o := self.get(world, i)) is not None
                 and self.fits(world, o, effect.get("where"), context)]
        exact = effect.get("count")
        most = int(self.number(world, exact if exact is not None else effect.get("maximum", 1), context))
        least = most if exact is not None else int(self.number(world, effect.get("minimum", 0), context))
        name = str(effect.get("id"))
        if _kind(effect) == "choosePermanents" and most > 0 and self._names_lands(ref):
            yield world, {**context, name: (LANDS,), "lands": most}, ()
        for size in range(min(most, len(found)), min(least, len(found)) - 1, -1):
            for chosen in itertools.islice(itertools.combinations(found, size), MAX_CHOICES):
                yield world, {**context, name: chosen}, ()

    _do_choosePermanents = _do_chooseCards

    def _do_copyStackItem(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        wanted = context.get(str((effect.get("object") or {}).get("id"))) or ()
        if effect.get("controller") is not None and self.side(effect["controller"], context) != (ME,):
            raise Unknown("copy for others")
        for item in world.stack:
            if item.kind == "spell" and item.source in wanted:
                yield from self._copy(world, item.program, context, dict(item.binds), bool(effect.get("mayChooseNewTargets")))
                return
        yield world, context, ()

    def _do_copyResolvingStackObject(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        if effect.get("controller") is not None and self.side(effect["controller"], context) != (ME,):
            raise Unknown("copy for others")
        yield from self._copy(world, context["program"], context, context, bool(effect.get("mayChooseNewTargets")))

    def _copy(self, world: World, program: int, context: Context, chosen: Context | None = None, change: bool = False) -> Iterator[Outcome]:
        """Put a copy of a spell on the stack. `chosen`: what was chosen for the spell copied, None when the copy is
        cast (for free, every choice made anew); `change`: it may have other targets."""
        cast = chosen is None
        if len(world.stack) >= MAX_STACK:
            self.cut = True
            raise Unknown("stack")
        card = self.programs[program].card
        if cast and self.programs[program].extra:
            raise Unknown("additional cost")
        fresh = {"self": context["self"], "live": False}
        for binds in self.declare(world, self.programs[program], fresh) if chosen is None \
                else self._retarget(world, self.programs[program], chosen, fresh, change):
            item = self._item("copy", program, context["self"], False, binds)
            after = self.tell(world._replace(stack=(*world.stack, item)), *(("cast", card, 0) if cast else ("copied", card)))
            if cast:
                after = self.gains(after, "casts", 1)
            yield self._target_events(after, item), context, (
                f"{'cast a copy of' if cast else 'copy'} {card}{self._aim(world, item)}",)

    def _do_optionalAction(self, world: World, effect: Any, context: Context) -> Iterator[Outcome]:
        """A copy of the card exiled with the source, cast for free (Isochron Scepter's shape)."""
        action = effect.get("action") or {}
        if _kind(action) != "createCardCopy" or not any(
                _kind(e) == "castAnyNumber" and e.get("withoutPayingManaCost") for e in effect.get("onPerformed") or []):
            raise Unknown(_kind(action))
        for index in self.refs(world, action.get("card"), context):
            target = self.get(world, index)
            for program in self.info(target.card).spells if target is not None else []:
                yield from self._copy(world, program, context)
        yield world, context, ()

    # -- choices, costs, stack ---------------------------------------------------------------------------------

    def declare(self, world: World, program: Program, context: Context) -> list[Context]:
        """Every way to make the choices of a declaration (targets, modes, objects of a cost)."""
        choices: list[Context] = [context]
        for decision in program.decisions:
            grown: list[Context] = []
            for chosen in choices:
                if decision.get("condition") is not None and not self.holds(world, decision["condition"], chosen):
                    grown.append(chosen)
                    continue
                grown += [{**chosen, str(decision.get("id")): pick} for pick in self._picks(world, decision, chosen)]
            choices = grown[:MAX_CHOICES * 3]
        return choices

    def _retarget(self, world: World, program: Program, chosen: Context, fresh: Context, change: bool) -> list[Context]:
        """The choices of a copy: those of the spell copied. Its targets may change, never how many there are, and
        modes and numbers stay (CR 707.10, 707.10c)."""
        ids = {str(d.get("id")) for d in program.decisions}
        choices = [{**fresh, **{k: v for k, v in chosen.items() if k in ids}}]
        for decision in program.decisions if change else ():
            name = str(decision.get("id"))
            if _kind(decision) != "chooseTargets" or not (old := chosen.get(name)):
                continue
            exact = {**decision, "minimum": len(old), "maximum": len(old), "quantity": None}
            choices = [{**c, name: pick} for c in choices for pick in dict.fromkeys((old, *self._picks(world, exact, c)))][:MAX_CHOICES * 3]
        return choices

    def _picks(self, world: World, decision: Mapping[str, Any], context: Context) -> Iterator[Any]:
        kind = _kind(decision)
        most = int(self.number(world, decision.get("maximum", 1), context))
        least = int(self.number(world, decision.get("minimum", 1), context))
        if kind == "chooseModes":
            for size in range(max(1, least), most + 1):
                yield from itertools.combinations(decision.get("options") or [], size)
            return
        if kind not in {"chooseTargets", "chooseObjects"}:
            raise Unknown(kind)
        source = decision.get("candidates") or {}
        found: tuple[Any, ...]
        if _kind(source) == "spells":
            theirs = _kind(source.get("controller")) in {"opponentsOf", "playersExcept"}
            found = () if theirs else tuple(i.source for i in world.stack if i.kind == "spell")
        else:
            found = self._distinct(world, self.candidates(world, source, context))
        if decision.get("quantity") is not None:
            least = most = int(self.number(world, (decision["quantity"] or {}).get("value"), context))
        sizes = [n for n in dict.fromkeys((min(most, len(found), 2), max(least, 1))) if least <= n <= min(most, len(found))]
        picks = [p for n in sizes if n for p in itertools.islice(itertools.combinations(found, n), MAX_CHOICES)]
        yield from picks or ([()] if least == 0 else [])

    def _distinct(self, world: World, ids: tuple[Any, ...]) -> tuple[Any, ...]:
        """At most three of the tokens that are the same: choosing the fourth is choosing the first."""
        seen: dict[Any, int] = {}
        out = []
        for index in ids:
            target = self.get(world, index)
            if target is not None and target.token:
                key = target._replace(id=0)
                seen[key] = seen.get(key, 0) + 1
                if seen[key] > 3:
                    continue
            out.append(index)
        return tuple(out)

    def _item(self, kind: str, program: int, source: int, live: bool, binds: Context) -> Item:
        kept = tuple(sorted((k, v) for k, v in binds.items() if k not in {"self", "live", "program"}))
        return Item(kind, program, source, live, kept, any(binds.get(n) for n in self.programs[program].targets()))

    def _aimed(self, item: Item) -> list[Any]:
        names = self.programs[item.program].targets()
        return [i for k, v in item.binds if k in names and isinstance(v, tuple) for i in v]

    def _target_events(self, world: World, item: Item) -> World:
        return world._replace(events=(*world.events, *(("targeted", i) for i in self._aimed(item) if isinstance(i, int))))

    def _aim(self, world: World, item: Item) -> str:
        hit = self._aimed(item)
        return f" targeting {self.names(world, hit)}" if hit else ""

    def pay_cost(self, world: World, cost: Mapping[str, Any], context: Context, spender: Obj | None) -> Iterator[Outcome]:
        """One cost of an ability; nothing is yielded when it cannot be paid."""
        kind = _kind(cost)
        source = self.get(world, context.get("self"))
        if kind == "payMana":
            left = pay(world.mana, parse_mana(cost.get("manaCost")), self._may_spend(world, spender))
            if left is not None:
                yield world._replace(mana=left), context, ()
        elif kind in {"tap", "untap"}:
            ids = self._cost_refs(world, cost.get("object"), context)
            own = _kind(cost.get("object")) == "self"
            for index in ids:
                target = self.get(world, index)
                if target is None or target.zone != BATTLEFIELD or target.tapped == (kind == "tap"):
                    return
                if own and target.sick and self.creature(world, target) and "haste" not in self.keywords(world, target):
                    return
                world = self.tell(self.put(world, target._replace(tapped=kind == "tap")), f"{kind}ped", index)
            if ids:
                yield world, context, () if own else (f"{kind} {self.names(world, ids)}",)
        elif kind == "sacrificePermanent":
            ids = self._cost_refs(world, cost.get("permanent"), context)
            targets = [t for i in ids if (t := self.get(world, i)) is not None and t.zone == BATTLEFIELD]
            if not ids or len(targets) != len(ids):
                return
            for name, which in (("bindPowerAs", "power"), ("bindToughnessAs", "toughness")):
                if cost.get(name):
                    context = {**context, str(cost[name]): self.stat(world, targets[0], which)}
            text = f"sacrifice {self.names(world, ids)}"
            for index in ids:
                world = self.to_zone(world, index, GRAVEYARD)
            yield world, context, (text,)
        elif kind == "payLife":
            amount = self.number(world, cost.get("amount"), context)
            if world.life > amount:
                yield self.lose_life(world, ME, amount), context, (f"pay {amount:g} life",)
        elif kind == "payLoyalty" and source is not None:
            loyalty = source.held("loyalty") + int(self.number(world, cost.get("amount"), context))
            if loyalty >= 0:
                held = {**dict(source.counters), "loyalty": loyalty}
                yield self.put(world, source._replace(counters=_held(held))), context, ()
        elif kind == "removeCounters":
            name, count = str(cost.get("counter")), int(self.number(world, cost.get("count"), context))
            for index in self._cost_refs(world, cost.get("permanent"), context):
                target = self.get(world, index)
                if target is not None and target.held(name) >= count:
                    held = {**dict(target.counters), name: target.held(name) - count}
                    yield self.put(world, target._replace(counters=_held(held))), context, (
                        f"remove {count} {name} counter{'s' if count > 1 else ''}",)
        elif kind == "putCountersOnSource" and source is not None:
            count = int(self.number(world, cost.get("count"), context))
            yield self.counters(world, source, str(cost.get("counter")), count, paying=True), context, ()
        elif kind == "exileSource" and source is not None:
            yield self.leave(world, source.id, EXILE), context, (f"exile {self.name(world, source.id)}",)
        elif kind == "conditional":  # An additional cost I may choose.
            outcomes: list[Outcome] = [(world, context, ())]
            for part in cost.get("then" if self.holds(world, cost.get("condition"), context) else "else") or []:
                outcomes = [(w2, c2, log + more) for w, c, log in outcomes for w2, c2, more in self.pay_cost(w, part, c, spender)]
            yield from outcomes
        elif kind == "discardHand":
            for index in [o.id for o in world.objects if o.zone == HAND]:
                world = self.tell(self.to_zone(world, index, GRAVEYARD), "discarded")
            yield world, context, ("discard your hand",)
        elif kind in {"discardCard", "returnPermanentToOwnersHand"}:
            discards = kind == "discardCard"
            ids = self._cost_refs(world, cost.get("card" if discards else "permanent"), context)
            text = f"discard {self.names(world, ids)}" if discards else f"return {self.names(world, ids)} to hand"
            for index in ids:
                world = self.to_zone(world, index, GRAVEYARD if discards else HAND)
                world = self.tell(world, "discarded") if discards else world
            if ids:
                yield world, context, (text,)
        else:
            raise Unknown(kind)

    def _cost_refs(self, world: World, ref: Any, context: Context) -> tuple[Any, ...]:
        """`activationCostPermanent0:2` is the third object of the choice `activationCostPermanent0`."""
        name = str((ref or {}).get("id") or "")
        if name and name not in context and (match := re.fullmatch(r"(.+):(\d+)", name)):
            return tuple(context.get(match[1]) or ())[int(match[2]):int(match[2]) + 1]
        return self.refs(world, ref, context)

    def _may_spend(self, world: World, spender: Obj | None) -> bool:
        return self.restriction is not None and spender is not None \
            and self.fits(world, spender, json.loads(self.restriction).get("where"), {})

    # -- triggers and state-based actions ------------------------------------------------------------------------

    def settle(self, world: World, log: Log) -> Iterator[tuple[World, Log]]:
        """State-based actions, then the triggers of what happened go on the stack (CR 704.3, 603.3b)."""
        while (after := self._state_based(world)) is not world:
            world = after
        if world.life <= 0:
            return
        fired = [f for event in world.events for f in self._fired(world, event)]
        world = world._replace(events=())
        if len(world.stack) + len(fired) > MAX_STACK:
            self.cut = True
            return
        orders = list(itertools.permutations(fired)) if len(fired) == 2 else [tuple(fired), tuple(reversed(fired))]
        for order in orders if len(fired) > 1 else orders[:1]:
            worlds = [world]
            for program, source, context, live in order:
                grown = []
                for current in worlds:
                    options = self.declare(current, self.programs[program], {**context, "self": source, "live": live})
                    if not options:
                        grown.append(current)  # No legal target: it leaves the stack (CR 603.3d).
                    for binds in options[:MAX_CHOICES]:
                        item = self._item("trigger", program, source, live, binds)
                        grown.append(self._target_events(current._replace(stack=(*current.stack, item)), item))
                worlds = grown[:MAX_CHOICES * 2]
            for after in worlds:
                if after.events:
                    yield from self.settle(after, log)
                else:
                    yield after, log

    def _state_based(self, world: World) -> World:
        for target in world.objects:
            if target.zone != BATTLEFIELD:
                continue
            info = self.info(target.card)
            if (info.loyalty and not target.held("loyalty")) or (info.enchant is not None and target.host is None):
                return self.to_zone(world, target.id, GRAVEYARD)
            if self.creature(world, target):
                size = self.stat(world, target, "toughness")
                if size <= 0 or (target.damage >= size and "indestructible" not in self.keywords(world, target)):
                    return self.to_zone(world, target.id, GRAVEYARD)
            if "Legendary" in info.type_line and any(
                    o.zone == BATTLEFIELD and o.card == target.card and o.id != target.id for o in world.objects):
                # Legend rule: keep the newest, the one that entered untapped.
                return self.to_zone(world, target.id, GRAVEYARD)
        return world

    def _fired(self, world: World, event: tuple[Any, ...]) -> list[tuple[int, int, Context, bool]]:
        """(program, its source, what the event binds, the source is still there) per trigger of an event."""
        out: list[tuple[int, int, Context, bool]] = []
        watchers = list(world.objects)
        if event[0] == "left":
            _, old, died, kept, links = event
            info = self.info(old.card)
            if died and not old.token:
                self.reads = self.reads or "undying" in kept
                if "persist" in kept and not old.held("-1/-1"):
                    out.append((info.persists, old.id, {}, True))
                if "undying" in kept and not old.held("+1/+1"):
                    out.append((info.undies, old.id, {}, True))
            watchers = [old, *(w for w in watchers if w.id != old.id)]
        for watcher in watchers:
            for program in self.info(watcher.card).triggers:
                text = self.programs[program]
                if text.zone != watcher.zone or (text.limit and f"t{program}" in watcher.used):
                    continue
                context = self._matches(world, text.event, event, watcher)
                if context is None:
                    continue
                if event[0] == "cast" and self._weighs(program):
                    context = {**context, "worth": self.info(event[1]).mana_value, "spent": event[2]}
                if event[0] == "left" and event[1].id == watcher.id and event[4]:
                    context["links"] = event[4]
                live = self.get(world, watcher.id) is not None
                read = self.reads
                if self.holds(world, text.condition, {**context, "self": watcher.id, "live": live}):
                    out.append((program, watcher.id, context, live))
                else:
                    self.reads = read  # Nothing came of it, and nothing will when it is bigger.
        return out

    def _weighs(self, program: int) -> bool:
        """The trigger asks what the spell is worth, or what was paid for it."""
        if program not in self.weighing:
            text = self.programs[program]
            self.weighing[program] = any(_kind(n) in {"triggeringSpellManaValue", "manaSpentToCast"}
                                         for part in (text.effects, text.condition, text.decisions) for n in walk(part))
        return self.weighing[program]

    def _about(self, world: World, pattern: Mapping[str, Any], target: Obj | None, watcher: Obj) -> bool:
        """The object of an event is one its pattern speaks of."""
        if target is None:
            return False
        ref = pattern.get("object")
        if _kind(ref) == "self":
            return target.id == watcher.id
        if _kind(ref) == "attachedPermanent":
            return watcher.host == target.id
        if pattern.get("excludeSource") and target.id == watcher.id:
            return False
        if not pattern.get("anyController") and pattern.get("player") is not None \
                and ME not in self.side(pattern["player"], {}):
            return False
        where = pattern.get("where") if ref is None else ref.get("where")
        return self.fits(world, target, where, {"self": watcher.id, "live": True})

    def _matches(self, world: World, pattern: Any, event: tuple[Any, ...], watcher: Obj) -> Context | None:
        """What the event binds when it is one the trigger waits for, else None."""
        kind, what = _kind(pattern), event[0]
        if kind == "oneOf":
            found = (self._matches(world, p, event, watcher) for p in pattern.get("events") or [])
            return next((c for c in found if c is not None), None)
        if not EVENT_KEYS.issuperset(pattern or ()):
            return None
        about = {"entered": ("enterBattlefield", "permanentEntered", "tokenCreated"), "counters": ("countersPlaced",),
                 "hurt": ("permanentDealtDamage",), "untapped": ("permanentUntapped",), "tapped": ("permanentTapped",),
                 "targeted": ("becameTarget",), "manaMade": ("controlledPermanentManaAbilityActivated",)}
        players = {"gained": ("lifeGained",), "drew": ("cardDrawn",), "discarded": ("playerDiscardedCard", "cardsDiscarded"),
                   "cast": ("spellCast",), "copied": ("spellCopied",)}
        if kind in about.get(what, ()):
            target = self.get(world, event[1])
            if pattern.get("fromZone") is not None:
                return None
            if (kind == "tokenCreated" and (target is None or not target.token)) \
                    or not self._about(world, pattern, target, watcher):
                return None
            if kind == "countersPlaced" and pattern.get("counter") not in {None, event[2]}:
                return None
            if kind == "becameTarget":
                by = pattern.get("targetingStackObject") or {}
                if by.get("controller") is not None and ME not in self.side(by["controller"], {}):
                    return None
                if by.get("where") is not None and "isActivatedAbility" not in {_kind(n) for n in walk(by["where"])}:
                    raise Unknown("target of a spell")
            bound: Context = {"event": (event[1],)}
            if what in {"hurt", "counters"}:
                bound["amount"] = event[-1]
            if what == "manaMade":
                bound["symbol"] = event[2]
            return bound
        if what == "left":
            old = event[1]
            if (kind == "permanentLeftBattlefield" and (event[2] or pattern.get("destination") is None)) or (kind == "permanentDied" and event[2]):
                return {"event": (old.id,)} if self._about(world, pattern, old, watcher) else None
            if kind == "eventPattern" and event[2] and (pattern.get("lemma"), pattern.get("from"), pattern.get("to")) \
                    == ("move", BATTLEFIELD, GRAVEYARD):
                subject = (pattern.get("subject") or {}).get("object") or {}
                same = {"object": subject} if _kind(subject) == "self" else subject
                return {"event": (old.id,)} if not old.token and self._about(world, same, old, watcher) else None
        elif kind in players.get(what, ()):
            if ME not in self.side(pattern.get("player"), {}):
                return None
            if what in {"cast", "copied"} and (pattern.get("fromZone") is not None or not self.fits(
                    world, Obj(-1, event[1], STACK), pattern.get("where"), {"self": watcher.id, "live": True})):
                return None
            return {"amount": event[1]} if what == "gained" else {}
        elif what == "lost" and kind == "lifeLost":
            return {"amount": event[2]} if event[1] in self.side(pattern.get("player"), {}) else None
        elif what == "struck" and kind == "damageDealtBySource" and _kind(pattern.get("recipient")) == "player" \
                and OPPONENT in self.side(pattern["recipient"], {}) \
                and event[1] in self.refs(world, pattern.get("source"), {"self": watcher.id, "live": True}):
            return {"amount": event[2]}
        return None

    # -- what can be done ------------------------------------------------------------------------------------------

    def moves(self, world: World) -> Iterator[tuple[World, Log]]:
        """Every firing from a position; a line that meets IR it does not know is dropped alone."""
        if world.stack:
            sources: list[Iterator[tuple[World, Log]]] = [self._resolve(world)]
            if self.responds and world.stack[-1].kind == "spell":
                sources += [self._casts(world, o, True) for o in world.objects]
        else:
            sources = [self._casts(world, o, False) for o in world.objects]
            sources += [self._activate(world, o, p) for o in world.objects for p in self._abilities(world, o)]
        for source in sources:
            try:
                yield from source
            except Unknown:
                continue

    def _abilities(self, world: World, source: Obj) -> list[int]:
        out = [p for p in self.info(source.card).abilities if self.programs[p].zone == source.zone]
        if source.zone == BATTLEFIELD and self.granting:
            out += [p for other in world.objects if other.zone == BATTLEFIELD
                    for objects, p in self.info(other.card).grants if self._covers(world, objects, other, source)]
        return out

    def _activate(self, world: World, source: Obj, index: int) -> Iterator[tuple[World, Log]]:
        program = self.programs[index]
        context: Context = {"self": source.id, "live": True}
        if (program.once and program.once in source.used) or not self.holds(world, program.active, context):
            return
        if program.once:
            world = self.put(world, source._replace(used=source.used | {program.once}))
        tapped = any(_kind(c) == "tap" and _kind(c.get("object")) == "self" for c in program.costs)
        verb = f"{'Tap' if tapped else 'Use'} {self.name(world, source.id)}"
        verb += f" (ability from {self.title(program.card)})" if program.card != source.card else ""
        for binds in self.declare(world, program, context):
            outcomes: list[Outcome] = [(world, binds, ())]
            for cost in program.costs:
                outcomes = [(w2, c2, log + more) for w, c, log in outcomes
                            for w2, c2, more in self.pay_cost(w, cost, c, source)]
            for paid, bound, log in outcomes:
                used = (self.title(source.card), "mana" if program.mana else "ability")
                here = self.get(paid, source.id)
                live = here is not None and here.zone == source.zone
                bound = {k: tuple(i for i in v if self._same(world, paid, i)) if isinstance(v, tuple) else v
                         for k, v in bound.items()}
                if program.mana:
                    for after, last, more in self.run(paid, program.effects, {**bound, "self": source.id, "live": live}):
                        text = _sentence(verb, log + more)
                        self.says.setdefault(text, set()).add(used)
                        yield from self.settle(self.tell(after, "manaMade", source.id, last.get("symbol")), (text,))
                    continue
                item = self._item("ability", index, source.id, live, bound)
                after = self._target_events(paid._replace(stack=(*paid.stack, item)), item)
                text = _sentence(verb + self._aim(world, item), log)
                self.says.setdefault(text, set()).add(used)
                yield from self.settle(after, (text,))

    def _same(self, before: World, after: World, index: Any) -> bool:
        """Paying the cost did not move it (a sacrificed target is no target any more)."""
        if not isinstance(index, int):
            return True
        old, new = self.get(before, index), self.get(after, index)
        return old is None or (new is not None and new.zone == old.zone)

    def _casts(self, world: World, source: Obj, instant: bool) -> Iterator[tuple[World, Log]]:
        info = self.info(source.card)
        if source.token or source.zone not in {HAND, GRAVEYARD, EXILE, TOP} or "Land" in info.type_line:
            return
        if instant and "Instant" not in info.type_line and "flash" not in info.keywords:
            return
        ways: list[tuple[bool, int | None]] = [(False, None)] if source.zone == HAND and info.cost is not None else []
        for modifier, giver in self.statics(world, "castingPermission", "playCardsFromTopLibrary"):
            top = modifier["kind"] == "playCardsFromTopLibrary"
            if source.zone != (TOP if top else _zone(modifier.get("sourceZone"))) \
                    or (_kind(modifier.get("object")) == "self" and giver.id != source.id) \
                    or not self.fits(world, source, modifier.get("where"), {}):
                continue
            once = bool(modifier.get("onceEachTurn"))
            free = bool(modifier.get("withoutPayingManaCost"))
            if (free or info.cost is not None) and not (once and "permission" in giver.used):
                ways.append((free, giver.id if once else None))
        for free, once_by in sorted(dict.fromkeys(ways), key=lambda way: not way[0]):
            yield from self._cast(world, source, free, once_by)

    def _cast(self, world: World, source: Obj, free: bool, once: int | None) -> Iterator[tuple[World, Log]]:
        info = self.info(source.card)
        if any(True for _ in self.statics(world, "prohibitCast", "castLimitPerTurn")):
            raise Unknown("cast limit")
        generic, pips = info.cost or (0, ())
        for modifier, _giver in self.statics(world, "reduceCastingCost"):
            if self.fits(world, source, modifier.get("where"), {}):
                generic = max(0, generic - int(self.number(world, modifier.get("amount"), {})))
        mana = world.mana if free else pay(world.mana, (generic, pips), self._may_spend(world, source))
        if mana is None or len(world.stack) >= MAX_STACK:
            return
        rest = self.leave(world, source.id, STACK)._replace(mana=mana)
        paid = self.tell(self.gains(rest, "casts", 1), "cast", source.card, 0 if free else generic + len(pips))
        if once is not None and (giver := self.get(paid, once)) is not None:
            paid = self.put(paid, giver._replace(used=giver.used | {"permission"}))
        where = "" if source.zone == HAND else f" from the {'top of the library' if source.zone == TOP else source.zone}"
        text = f"Cast {info.name}{where} {'for free' if free else f'for {generic + len(pips)} mana'}"
        if not info.spell:
            if any(self.programs[p].extra and not self._optional(self.programs[p].extra) for p in info.spells):
                raise Unknown("additional cost")
            item = Item("permanent", -1, source.id, True, (), False)
            yield from self.settle(paid._replace(stack=(*paid.stack, item)), (text,))
        for program in info.spells if info.spell else []:
            for binds in self.declare(paid, self.programs[program], {"self": source.id, "live": True}):
                if info.one_target and any(len(binds.get(t) or ()) > 1 for t in self.programs[program].targets()):
                    continue
                outcomes: list[Outcome] = [(paid, binds, ())]
                for cost in self.programs[program].extra:
                    outcomes = [(w2, c2, log + more) for w, c, log in outcomes for w2, c2, more in self.pay_cost(w, cost, c, source)]
                for after, bound, log in outcomes:
                    bound = {k: tuple(i for i in v if self._same(paid, after, i)) if isinstance(v, tuple) else v
                             for k, v in bound.items()}
                    item = self._item("spell", program, source.id, True, {**bound, "castFrom": source.zone})
                    after = self._target_events(after._replace(stack=(*after.stack, item)), item)
                    yield from self.settle(after, (_sentence(text + self._aim(paid, item), log),))

    @staticmethod
    def _optional(costs: Sequence[Mapping[str, Any]]) -> bool:
        """Each of these additional costs may be declined."""
        return all(_kind(c) == "conditional" and not c.get("else") for c in costs)

    def _resolve(self, world: World) -> Iterator[tuple[World, Log]]:
        item, rest = world.stack[-1], world._replace(stack=world.stack[:-1])
        if item.kind == "permanent":
            for after in self.enter(rest, item.source):
                yield from self.settle(after, (f"{self.name(world, item.source)} enters the battlefield",))
            return
        program = self.programs[item.program]
        context: Context = {**dict(item.binds), "self": item.source, "live": item.live, "program": item.program}
        fizzles = item.targeted and not self._aimed(item)
        for after, _bound, log in iter([(rest, context, ())]) if fizzles else self.run(rest, program.effects, context):
            source = self.get(after, item.source)
            if program.limit and source is not None:
                after = self.put(after, source._replace(used=source.used | {f"t{item.program}"}))
            if item.kind == "spell" and source is not None and source.zone == STACK:
                after = self.to_zone(after, item.source, GRAVEYARD)  # CR 608.2n
            yield from self.settle(after, (_sentence(self.title(program.card), log),) if log else ())

    # -- the covering test ------------------------------------------------------------------------------------------

    @staticmethod
    def _shape(target: Obj) -> tuple[Any, ...]:
        return target.card, target.zone, target.tapped, target.sick, target.counters, tuple(sorted(target.flags)), \
            tuple(sorted(target.used)), target.damage

    def _core(self, world: World) -> tuple[Any, ...]:
        """What must be equal: zones, hosts, sickness, the stack and the links. Tokens are named by what they
        are: a second identical token plays the part of the first."""
        kinds = {o.id: o.card for o in world.objects if o.token}

        def rename(value: Any) -> Any:
            return tuple(kinds.get(x, x) if isinstance(x, int) else x for x in value) if isinstance(value, tuple) else value

        cards = tuple((o.zone, rename((o.host,)), o.sick) for o in world.objects if not o.token)
        stack = tuple((i.kind, i.program, kinds.get(i.source, i.source), i.live, tuple((k, rename(v)) for k, v in i.binds))
                      for i in world.stack)
        return cards, stack, tuple(sorted(((str(kinds.get(s, s)), rename(k)) for s, k in world.links), key=repr))

    def _key(self, world: World, core: tuple[Any, ...]) -> tuple[Any, ...]:
        """The position, with "has it gained yet" instead of the amounts, so the search ends."""
        cards = tuple((o.tapped, o.counters, o.flags, o.used, o.damage) for o in world.objects if not o.token)
        tokens = tuple(sorted((self._shape(o) for o in world.objects if o.token), key=repr))
        return core, cards, tokens, world.mana, world.spare, world.life if self.pays_life else world.life > 20, \
            tuple(g > 0 for g in world.gain)

    def gain_since(self, old: World, new: World, counted: bool) -> dict[str, float] | None:
        """What `new` has more than `old`, None when it is lower anywhere or no higher (same `_core`).
        `counted`: a step between them read counters or sizes, so these must be equal."""
        if any(n < o for n, o in zip(new.mana, old.mana, strict=True)) or new.life < old.life or new.spare < old.spare:
            return None
        grown = 0
        for before, after in zip((o for o in old.objects if not o.token), (o for o in new.objects if not o.token), strict=True):
            if (after.tapped and not before.tapped) or not before.flags <= after.flags \
                    or not after.used <= before.used or after.damage > before.damage:
                return None
            if before.counters != after.counters:
                a, b = dict(before.counters), dict(after.counters)
                more = b.pop("+1/+1", 0) - a.pop("+1/+1", 0)
                if b.pop("loyalty", 0) < a.pop("loyalty", 0) or a != b or more < 0 or (more and counted):
                    return None
                grown += more
        have = [self._shape(o) for o in new.objects if o.token]
        for shape in (self._shape(o) for o in old.objects if o.token):
            if shape not in have:
                return None
            have.remove(shape)
        gain = {name: n - o for name, n, o in zip(GAINS, new.gain, old.gain, strict=True) if n > o}
        for name, amount in (("mana", float(sum(new.mana) - sum(old.mana))), ("life", new.life - old.life),
                             ("tokens", float(len(have))), ("counters", float(grown))):
            if amount > 0:
                gain[name] = amount
        return gain or None

    # -- start positions and the search -------------------------------------------------------------------------------

    def _starts(self, names: Sequence[str]) -> Iterator[World]:
        """Everything in play, then one card in the graveyard or in hand when the set can put it there, then what
        it may ask for (a card held to answer a spell, another creature to target)."""
        infos = [self.info(n) for n in names]
        extras = tuple(BASIC_LAND for i in infos if i.enchant and i.enchant.get("where") and self._names_lands(i.enchant))
        text = json.dumps([self.definitions[n].get("rules") for n in names])
        plans: list[tuple[int | None, str, tuple[str, ...]]] = [(None, "", ())]
        if '"graveyard"' in text or "Graveyard" in text:
            plans += [(i, GRAVEYARD, ()) for i, info in enumerate(infos) if not info.spell]
        if "returnToOwnersHand" in text or "returnPermanentToOwnersHand" in text:
            plans += [(i, HAND, ()) for i, info in enumerate(infos) if not info.spell and info.cost is not None]
        if self.responds:
            plans += [(i, HAND, more) for i, info in enumerate(infos) if "flash" in info.keywords
                      for more in ((), (BYSTANDER,))]
        mana = tuple(self.stash if i == ANY else 0 for i in range(len(SYMBOLS)))
        for moved, zone, more in plans:
            objects = []
            for i, (name, info) in enumerate(zip(names, infos, strict=True)):
                held = info.spell or bool(info.enchant and info.enchant.get("zone"))
                where = zone if i == moved else HAND if held else BATTLEFIELD
                objects.append(Obj(i, name, where, counters=self._starting_counters(info) if where == BATTLEFIELD else ()))
            objects += [Obj(len(names) + k, extra, BATTLEFIELD) for k, extra in enumerate((*extras, *more))]
            yield from self._pinned(self._hosted(World(tuple(objects), mana=mana)))

    def _starting_counters(self, info: Info) -> tuple[tuple[str, int], ...]:
        """Loyalty, and the counters it enters with (X = 2)."""
        held = {"loyalty": info.loyalty}
        for change in (c for r in info.entering for c in r.get("replacement") or [] if _kind(c) == "putEnteringCounters"):
            try:
                held[str(change.get("counter"))] = int(self.number(World(()), change.get("count"), {"xValue": 2.0}))
            except Unknown:
                continue
        return _held(held)

    def _hosted(self, world: World) -> list[World]:
        """Each Aura and Equipment in play on each object it can be on."""
        worlds = [world]
        for target in world.objects:
            info = self.info(target.card)
            if target.zone != BATTLEFIELD or (info.enchant is None and "Equipment" not in info.type_line):
                continue
            where = info.enchant.get("where") if info.enchant else {"kind": "cardTypeContains", "value": "Creature"}
            hosts = [o.id for o in world.objects if o.zone == BATTLEFIELD and o.id != target.id and self.fits(world, o, where, {})]
            if hosts or info.enchant:
                worlds = [self.put(w, target._replace(host=h)) for w in worlds for h in hosts]
        return worlds

    def _pinned(self, worlds: list[World]) -> Iterator[World]:
        """A card that exiles a card from hand as it enters (`linkToSource`) has it from the start."""
        for world in worlds:
            yield world
            for source in world.objects:
                links = [e for t in self.info(source.card).triggers for e in walk(self.programs[t].effects)
                         if _kind(e) == "moveCards" and e.get("linkToSource") and _zone(e.get("to")) == EXILE]
                if source.zone != BATTLEFIELD or not links:
                    continue
                choose = next((e for t in self.info(source.card).triggers for e in walk(self.programs[t].effects)
                               if _kind(e) == "chooseCards"), {})
                for card in world.objects:
                    if card.zone == HAND and self.fits(world, card, (choose.get("from") or {}).get("where"), {}):
                        yield self._link(self.put(world, card._replace(zone=EXILE)), source.id, (card.id,))

    def _openings(self, world: World) -> list[tuple[World, Log]]:
        """What starts a chain that has no action of its own: a permanent of the set just entering, or any
        life gained or lost."""
        out: list[tuple[World, Log]] = []
        starts: list[tuple[World, str]] = []
        for target in world.objects:
            if target.zone == BATTLEFIELD and target.card not in EXTRAS and self.info(target.card).enchant is None:
                fresh = self.put(world, target._replace(sick=self._taps(self.info(target.card))))
                starts.append((self.tell(fresh, "entered", target.id), f"{self.name(world, target.id)} enters the battlefield"))
        waits = {_kind(n) for o in world.objects for t in self.info(o.card).triggers for n in walk(self.programs[t].event)}
        if "cardDrawn" in waits:
            starts.append((self.tell(world, "drew"), "You draw a card in any way"))
        if "lifeGained" in waits:
            starts.append((self.tell(world, "gained", 1.0), "You gain 1 life in any way"))
        if "lifeLost" in waits:
            starts.append((self.tell(world, "lost", OPPONENT, 1.0), "The opponent loses 1 life in any way"))
        for start, text in starts:
            try:
                out += self.settle(start, (text,))
            except Unknown:
                continue
        return out

    def loop(self, names: Sequence[str], max_states: int = MAX_STATES, beyond: frozenset[str] = frozenset(),
             beside: str = "") -> Loop | None:
        """A loop of these objects (a name twice: two copies), None when none is found. `beyond`: gains that are
        not enough, the loop must have another. `beside`: the last of the names is a payoff, in play from the start."""
        self.beyond, self.beside = beyond, beside
        if not self._ready(names):
            return None
        end = self.states + max_states
        for start in self._starts(names):
            if beside and start.objects[len(names) - 1].zone != BATTLEFIELD:
                continue
            if self.states >= end:
                self.cut = True
                return None
            found = self._search(start, names, end - self.states)
            if found is not None:
                return found
        return None

    def _ready(self, names: Sequence[str]) -> bool:
        """Set what the machine asks of these cards; False when it does not play one of them."""
        infos = [self.info(n) for n in names]
        if not all(i.played for i in infos):
            return False
        rules = [self.definitions[n].get("rules") for n in names]
        kinds = {_kind(n) for n in walk(rules)}
        keywords = {str(n.get("keyword")) for n in walk(rules) if _kind(n) == "grantKeyword"}.union(*(i.keywords for i in infos))
        self.responds = bool({"copyStackItem", "counterSpell"} & kinds)
        self.pays_life = "payLife" in kinds
        self.harms = bool({"persist", "undying"} & keywords) or "permanentDealtDamage" in kinds
        self.static_cards = {i.name for i in infos if i.statics}
        self.granting = any(i.grants for i in infos)
        self.restriction = None
        self.cut = False
        self.says, self.lands = {}, {}
        return True

    def triggers_in(self, name: str, loop: Loop) -> bool:
        """A trigger of the card waits for a spell the loop casts each turn."""
        cast = [n for n in loop.cards if any(s.startswith(f"Cast {n} ") or s.endswith(f"cast a copy of {n}") for s in loop.steps)]
        here = Obj(0, name, BATTLEFIELD)
        try:
            return any(self._matches(World((here,)), self.programs[t].event, ("cast", n, 0), here) is not None
                       for t in self.info(name).triggers for n in cast)
        except Unknown:
            return False

    def _makes(self, name: str) -> set[str]:
        """The tokens the card says it makes, other than copies and those the machine does not know."""
        made = set()
        for node in walk(self.definitions[name].get("rules")):
            if _kind(node) == "createTokens" and _kind(node.get("token")) != "copyOf":
                with suppress(Unknown):
                    made.add(self.token_card(node.get("token") or {}))
        return made

    def storm(self, name: str) -> tuple[dict[str, float], bool] | None:
        """A storm spell cast after a loop, played with two spells before it, then with three: what each spell
        more gives, and whether the tokens it makes have haste. None when its text cannot be played to the end (it
        asks what the opponent holds, say)."""
        info = self.info(name)
        if not info.spell or info.cost is None or not self._ready((name,)):
            return None
        self.responds = False
        ends = [self._after_storm(name, spells) for spells in (2, 3)]
        if ends[0] is None or ends[1] is None:
            return None
        (few, _), (many, hasty) = ends[0], ends[1]
        gives = {k: many[k] - few.get(k, 0.0) for k in many if many[k] - few.get(k, 0.0) > 0}
        return (gives, hasty) if gives else None

    def _after_storm(self, name: str, spells: int) -> tuple[dict[str, float], bool] | None:
        start = World((Obj(0, name, HAND),), mana=tuple(self.stash if i == ANY else 0 for i in range(len(SYMBOLS))))
        best: tuple[dict[str, float], bool] | None = None
        for cast, _ in self.moves(start):
            if not cast.stack:
                continue
            original = cast.stack[-1]
            waiting = [cast._replace(stack=(*cast.stack, *(original._replace(kind="copy", live=False),) * spells))]
            for _ in range(MAX_LOG * (spells + 1)):
                if not waiting:
                    break
                world = waiting.pop()
                if world.stack:
                    waiting += [after for after, _ in self.moves(world)]
                    continue
                made = [o for o in world.objects if o.token and o.zone == BATTLEFIELD and self.creature(world, o)]
                gives = {k: v for k, v in zip(GAINS, world.gain, strict=True) if v and k in {"damage", "mill", "turns"}}
                if made:
                    gives["tokens"] = float(len(made))
                if gives and world.life > 0 and (best is None or sum(gives.values()) > sum(best[0].values())):
                    best = gives, bool(made) and all("haste" in self.keywords(world, o) for o in made)
        return best

    def _search(self, start: World, names: Sequence[str], max_states: int) -> Loop | None:
        """Breadth first from the start, and from it after each opening (a root of its own: an opening happens
        once, it is never part of what is repeated)."""
        nodes: list[Node] = [Node(start, -1, (), self._core(start), 0, False)]
        nodes += [Node(w, -1, log, self._core(w), 1, False) for w, log in self._openings(start)]
        queue = deque(range(len(nodes)))
        seen = {self._key(n.world, n.core) for n in nodes}
        while queue and len(nodes) < max_states:
            here = queue.popleft()
            if nodes[here].depth >= MAX_LOG:
                self.cut = True
                continue
            self.reads = False
            for after, log in self.moves(nodes[here].world):
                if after.life <= 0:
                    continue  # CR 704.5a: I have lost.
                core, reads, counted, parent = self._core(after), self.reads, self.reads, here
                while parent >= 0:
                    node = nodes[parent]
                    if node.core == core and (gain := self.gain_since(node.world, after, counted)) \
                            and not self.beyond.issuperset(gain):
                        self.states += len(nodes)
                        return self._proof(nodes, parent, here, after, log, gain, names)
                    counted, parent = counted or node.reads, node.parent
                key = self._key(after, core)
                if key not in seen:
                    seen.add(key)
                    nodes.append(Node(after, here, log, core, nodes[here].depth + 1, reads))
                    queue.append(len(nodes) - 1)
        self.states += len(nodes)
        self.cut = self.cut or bool(queue)
        return None

    def _hasty(self, world: World, target: Obj) -> bool:
        """Whether it can attack at once: only when its rules can be read."""
        with suppress(Unknown):
            return "haste" in self.keywords(world, target)
        return False

    def _proof(self, nodes: list[Node], first: int, last: int, end: World, log: Log,
               gain: dict[str, float], names: Sequence[str]) -> Loop:
        def path(index: int, stop: int) -> list[int]:
            out = []
            while index != stop and index >= 0:
                out.append(index)
                index = nodes[index].parent
            return out[::-1]

        between, before = path(last, first), path(first, -1)
        start = nodes[0].world
        lowest = min(nodes[i].world.mana[ANY] for i in [0, *before, *between])
        old_ids = {o.id for o in nodes[first].world.objects}
        bodies = [o for o in end.objects if o.token and o.id not in old_ids and self.creature(end, o)]
        adds = [o for o in bodies if o.card in self._makes(self.beside)] if self.beside else []
        placed = []
        for target in start.objects:
            where = {BATTLEFIELD: "on the battlefield", HAND: "in hand", GRAVEYARD: "in the graveyard", EXILE: "exiled"}
            host = f", attached to {self.name(start, target.host)}" if target.host is not None else ""
            placed.append(f"{self.name(start, target.id)} {where[target.zone]}{host}")
        steps = tuple(t for i in between for t in nodes[i].log) + log
        uses: dict[str, set[str]] = {}
        for text in (*(t for i in before for t in nodes[i].log), *steps):
            for card, how in self.says.get(text, ()):
                uses.setdefault(card, set()).add(how)
        lands = max((n for t in (*(t for i in before for t in nodes[i].log), *steps) for words, n in self.lands.items() if words in t), default=0)
        if lands:
            placed.append(f"{lands} lands on the battlefield, each taken to make one mana")
        order = ("mana", "damage", "turns", "mill", "tokens", "ventures", "life", "draws", "selfMill", "casts", "counters", "power")
        return Loop(tuple(dict.fromkeys(names)), tuple((n, list(names).count(n)) for n in dict.fromkeys(names)),
                    tuple(placed), tuple(t for i in before for t in nodes[i].log),
                    steps, tuple((k, gain[k]) for k in order if k in gain),
                    self.stash - lowest, bool(bodies) and all(self._hasty(end, o) for o in bodies),
                    tuple((card, tuple(sorted(how))) for card, how in sorted(uses.items())), lands,
                    (len(adds), sum(self._hasty(end, o) for o in adds)),
                    {"names": list(names), "beyond": sorted(self.beyond), "stash": self.stash, "objects": self.most_objects})

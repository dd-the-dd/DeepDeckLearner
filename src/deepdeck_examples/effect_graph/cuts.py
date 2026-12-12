"""Which answers can really cut an opponent's line, read from the compiled IR (never by card name).

An *answer* is one interacting effect of a card: damage, destroy, exile, -X/-X, bounce, counter, or a
static that stops enter triggers. A *target* is an object a line needs: a piece card in play, the spell
being cast, or a token the line makes (Marit Lage). `feasible` says whether the answer removes the
target, quantity-aware (damage vs toughness, destroy vs indestructible, hexproof, can't be countered...),
and why not. An answer that only fires on an event the opponent causes (Orcish Bowmasters: the
opponent draws an extra card) is weighted by how likely the opponent's deck makes that event happen.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from math import comb
from typing import Any

PERMANENT_TYPES = ("Creature", "Artifact", "Enchantment", "Land", "Planeswalker", "Battle")
TARGETED = {"damage", "destroy", "exile", "shrink", "bounce", "counter"}
DENY = {"hexproof", "shroud", "protection"}
GROWTH = 2.0
"""+1/+1 counters a creature enters with when their number depends on the game (Murktide Regent)."""


@dataclass(frozen=True)
class Answer:
    card: str
    effect: str
    """damage, destroy, exile, shrink, bounce, counter or stopper."""
    amount: float | None = None
    where: Any = None
    """The IR filter on what it can hit (None: anything of its kind)."""
    once: bool = True
    """It fires on its own (cast, activation, own enter trigger), not only on an opponent's event."""
    opponent_events: tuple[str, ...] = ()
    """Events of the opponent it also fires on ("cardDrawn")."""
    variable: bool = False
    """The amount is the power of one of the answerer's creatures (its best power is used)."""


@dataclass
class Target:
    card: str
    """The piece card the target comes from."""
    name: str
    types: frozenset[str]
    toughness: float | None
    keywords: frozenset[str]
    token: bool = False
    spell: bool = False
    """Cast as a spell (it can be countered on the stack)."""
    uncounterable: bool = False
    enter_triggers: bool = False
    """Its key trigger fires when a creature enters (an enter-trigger stopper turns it off)."""
    power: float | None = None
    grows: bool = False

    def describe(self) -> str:
        stats = f"{_num(self.power)}/{_num(self.toughness)}" if self.toughness is not None else ""
        tags = [stats] if stats else []
        tags += ["grows"] if self.grows else []
        tags += sorted(k for k in self.keywords if k in {"indestructible", "hexproof", "shroud", "protection"})
        return f"{self.name} ({', '.join(tags)})" if tags else self.name


def _num(value: float | None) -> str:
    return "?" if value is None else f"{value:g}"


def _int(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str) and value.lstrip("-").isdigit():
        return float(value)
    if isinstance(value, Mapping) and value.get("kind") == "integer":
        return _int(value.get("value"))
    return None


def _walk(node: Any) -> Iterable[Mapping[str, Any]]:
    if isinstance(node, Mapping):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def _types(type_line: str) -> frozenset[str]:
    head = type_line.split("—")[0]
    return frozenset(t for t in (*PERMANENT_TYPES, "Instant", "Sorcery") if t in head) | (
        frozenset({"Basic"}) if "Basic" in head else frozenset())


def matches(where: Any, target: Target) -> bool:
    """A conservative read of an IR filter: unknown predicates match."""
    if not isinstance(where, Mapping):
        return True
    kind = where.get("kind")
    if kind == "and":
        return all(matches(w, target) for w in where.get("operands") or [])
    if kind == "or":
        return any(matches(w, target) for w in where.get("operands") or [])
    if kind == "not":
        return not matches(where.get("operand"), target)
    if kind in {"cardTypeContains", "typeLineContains"}:
        return str(where.get("value")) in target.types
    if kind == "isToken":
        return target.token
    return True


def _keywords(rules: Sequence[Any]) -> tuple[frozenset[str], bool]:
    keywords: set[str] = set()
    uncounterable = False
    for rule in rules:
        if not isinstance(rule, Mapping):
            continue
        if rule.get("kind") == "keywordAbility":
            keywords.add(str((rule.get("ability") or {}).get("kind", "")))
        elif rule.get("kind") == "keywordAbilityGroup":  # Reality Smasher: trample and haste in one rule
            keywords |= {str(a.get("kind")) for a in rule.get("abilities") or [] if isinstance(a, Mapping)}
        for modifier in rule.get("modifiers") or []:
            if isinstance(modifier, Mapping) and modifier.get("kind") == "cantBeCountered":
                obj = modifier.get("object") or {}
                if obj.get("kind") == "self":
                    uncounterable = True
    keywords |= {"hexproof" for k in list(keywords) if k == "hexproofFrom"}
    return frozenset(keywords), uncounterable


def _enter_triggered(rules: Sequence[Any], is_creature: bool) -> bool:
    for rule in rules:
        if not isinstance(rule, Mapping) or rule.get("kind") != "triggeredAbility":
            continue
        event = rule.get("event") or {}
        for e in event.get("events") or [event]:
            if e.get("kind") == "enterBattlefield" and is_creature:
                return True
            if e.get("kind") == "permanentEntered" and "Creature" in json.dumps(e.get("where")):
                return True
    return False


def _entering(rules: Sequence[Any]) -> tuple[float, bool]:
    """(the toughness change of the counters the card enters with, whether it grows by a game count)."""
    change, grows = 0.0, False
    for node in _walk(rules):
        if node.get("kind") != "putEnteringCounters" or node.get("counter") not in {"+1/+1", "-1/-1"}:
            continue
        sign = 1.0 if node["counter"] == "+1/+1" else -1.0
        count = _int(node.get("count"))
        if count is None and sign > 0:
            change, grows = change + GROWTH, True
        elif count is not None:
            change += sign * count
    return change, grows


def targets_of(card: Mapping[str, Any]) -> list[Target]:
    """The card itself (in play as it enters, and on the stack when it is a spell) and the tokens it makes."""
    rules = card.get("rules") or []
    types = _types(str(card.get("typeLine") or ""))
    keywords, uncounterable = _keywords(rules)
    name = str(card["name"])
    toughness, power = _int(card.get("toughness")), _int(card.get("power"))
    change, grows = _entering(rules)
    if toughness is not None and change:
        toughness, power = max(0.0, toughness + change), None if power is None else max(0.0, power + change)
    out = [Target(name, name, types, toughness, keywords, spell="Land" not in types,
                  uncounterable=uncounterable, enter_triggers=_enter_triggered(rules, "Creature" in types),
                  power=power, grows=grows)]
    for node in _walk(rules):
        if node.get("kind") != "createTokens" or not isinstance(node.get("token"), Mapping):
            continue
        token = node["token"]
        abilities = frozenset(str(a.get("kind")) for a in token.get("abilities") or [] if isinstance(a, Mapping))
        token_types = frozenset(str(t) for t in token.get("types") or [] if str(t) in PERMANENT_TYPES)
        subtypes = " ".join(str(t) for t in token.get("subtypes") or [])
        out.append(Target(name, str(token.get("name") or f"{subtypes or name} token"), token_types, _int(token.get("toughness")),
                          abilities, token=True, power=_int(token.get("power"))))
    return out


def _decisions(rule: Mapping[str, Any]) -> dict[str, Any]:
    declaration = rule.get("declaration") or {}
    return {str(d.get("id")): d.get("candidates") for d in declaration.get("decisions") or [] if isinstance(d, Mapping)}


def _candidates_where(ref: Any, decisions: Mapping[str, Any]) -> tuple[bool, Any]:
    """(targeted, filter) of an effect's object reference."""
    if isinstance(ref, Mapping) and ref.get("kind") == "chosenTarget":
        candidates = decisions.get(str(ref.get("id"))) or {}
        return True, candidates.get("where") if isinstance(candidates, Mapping) else None
    return False, None


def _events(rule: Mapping[str, Any]) -> tuple[bool, tuple[str, ...]]:
    """(fires on its own, opponent events) of a rule."""
    if rule.get("kind") != "triggeredAbility":
        return True, ()
    event = rule.get("event") or {}
    own, theirs = False, []
    for e in event.get("events") or [event]:
        if e.get("opponentOfSourceController") or (e.get("player") or {}).get("kind") == "opponentsOf":
            theirs.append(str(e.get("kind")))
        else:
            own = True
    return own, tuple(theirs)


def answers_of(card: Mapping[str, Any]) -> list[Answer]:
    """Every interacting effect of a card (`card`: a compiled card with `rules`)."""
    name = str(card["name"])
    found: list[Answer] = []
    for rule in card.get("rules") or []:
        if not isinstance(rule, Mapping):
            continue
        for modifier in rule.get("modifiers") or []:
            if isinstance(modifier, Mapping) and modifier.get("kind") == "suppressTriggerCreation":
                found.append(Answer(name, "stopper", where=modifier.get("causedBy")))
        own, theirs = _events(rule)
        decisions = _decisions(rule)
        for effect in _walk(rule.get("effects") or []):
            kind = effect.get("kind")
            if kind == "dealDamage":
                targeted, where = _candidates_where(effect.get("recipient"), decisions)
                amount = effect.get("amount")
                variable = isinstance(amount, Mapping) and amount.get("kind") in {"boundValue", "powerOf"}
                if targeted:
                    found.append(Answer(name, "damage", _int(amount), where, own, theirs, variable))
            elif kind == "destroyPermanent":
                targeted, where = _candidates_where(effect.get("permanent"), decisions)
                if targeted:
                    found.append(Answer(name, "destroy", None, where, own, theirs))
            elif kind in {"exile", "exileCard", "exilePermanent"}:
                ref = effect.get("object") or effect.get("permanent") or effect.get("card")
                targeted, where = _candidates_where(ref, decisions)
                if targeted:
                    found.append(Answer(name, "exile", None, where, own, theirs))
            elif kind == "modifyPowerToughness":
                toughness = _int(effect.get("toughness"))
                targeted, where = _candidates_where(effect.get("object") or effect.get("permanent"), decisions)
                if targeted and toughness is not None and toughness < 0:
                    found.append(Answer(name, "shrink", -toughness, where, own, theirs))
            elif kind in {"returnPermanentToOwnersHand", "returnToOwnersHand"}:
                targeted, where = _candidates_where(effect.get("permanent") or effect.get("object"), decisions)
                if targeted:
                    found.append(Answer(name, "bounce", None, where, own, theirs))
            elif kind in {"counterSpell", "counterStackObject"}:
                targeted, where = _candidates_where(effect.get("spell") or effect.get("object"), decisions)
                if targeted:
                    found.append(Answer(name, "counter", None, where, own, theirs))
    return found


def feasible(answer: Answer, target: Target, *, best_power: float = 0.0, burst: float = 0.0) -> tuple[bool, str]:
    """Can `answer` remove `target`? (yes or no, and the reason when it can't).

    `best_power`: the answerer's best creature power (for "damage equal to its power").
    `burst`: extra copies of a triggered answer the opponent's own events can add at once (the largest
    extra draw of their deck), already gated by the caller on whether those events happen.
    """
    effect = answer.effect
    if effect == "stopper":
        return (True, "") if target.enter_triggers and not target.token else (False, "its key trigger is not an enter trigger")
    if effect == "counter":
        if not target.spell or target.token:
            return False, f"{target.name} is not cast as a spell"
        if target.uncounterable:
            return False, f"{target.name} can't be countered"
        return (True, "") if matches(answer.where, target) else (False, f"{target.name} is not a legal target")
    if effect in TARGETED and target.keywords & DENY:
        return False, f"{target.describe()} can't be targeted"
    if effect in {"damage", "shrink"} and "Creature" not in target.types:
        return False, f"{target.name} is not a creature"
    if effect in {"destroy", "exile", "bounce"} and not (target.types & set(PERMANENT_TYPES)):
        return False, f"{target.name} is not a permanent"
    if not matches(answer.where, target):
        return False, f"{target.name} is not a legal target"
    toughness = target.toughness if target.toughness is not None else 0.0
    if effect == "damage":
        amount = best_power if answer.variable else (answer.amount or 0.0)
        if "indestructible" in target.keywords:
            return False, f"{_num(amount)} damage can't kill {target.describe()}"
        if amount * (1 + burst) < toughness:
            return False, f"{_num(amount)} damage can't kill {target.describe()}"
        return True, ""
    if effect == "destroy" and "indestructible" in target.keywords:
        return False, f"destroy can't remove {target.describe()}"
    if effect == "shrink" and (answer.amount or 0.0) < toughness:
        return False, f"-{_num(answer.amount)}/-{_num(answer.amount)} can't kill {target.describe()}"
    return True, ""


@dataclass
class EventSources:
    """How the opponent's deck causes an event an answer listens to (extra card draws)."""

    cards: dict[str, int] = field(default_factory=dict)
    burst: float = 0.0

    def probability(self, deck_size: int, seen: int) -> float:
        """P(at least one source among `seen` cards of a `deck_size` deck)."""
        copies = sum(self.cards.values())
        if copies <= 0 or deck_size <= 0:
            return 0.0
        seen = min(seen, deck_size)
        return 1.0 - comb(deck_size - copies, seen) / comb(deck_size, seen)

    def text(self) -> str:
        if not self.cards:
            return "opponent has no extra draws"
        listed = ", ".join(f"{name} ×{n}" for name, n in sorted(self.cards.items(), key=lambda kv: (-kv[1], kv[0])))
        return f"opponent draws extra with {listed}"


def draw_sources(cards: Sequence[Mapping[str, Any]]) -> EventSources:
    """The cards of a deck that make their controller draw (the "extra draw" event)."""
    sources = EventSources()
    for card in cards:
        best = 0.0
        for node in _walk(card.get("rules") or []):
            if node.get("kind") != "drawCards":
                continue
            player = node.get("player") or {}
            if player.get("kind") not in {"controllerOf", None}:
                continue
            best = max(best, _int(node.get("count")) or 1.0)
        if best:
            sources.cards[str(card["name"])] = int(card.get("copies", 1) or 1)
            sources.burst = max(sources.burst, best)
    return sources

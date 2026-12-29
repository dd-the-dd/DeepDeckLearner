"""Readers of the Engine's rule IR shared by several rule families.

Pure functions of a card definition, a rule or an effect node: types, faces, printed stats,
keywords, targets, modes, X and kicker. A reader only one family uses lives in that family's
module. Nothing here names a card.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import Any, NamedTuple

from ..own_subtypes import with_own_subtypes
from .game_pieces import paid_as_it_resolves, separate_modes, with_chapter_abilities
from .petri_kinds import (
    BLOCKS_ONLY_FLYERS,
    COMBAT_KEYWORDS,
    DESTROYS_DAMAGED,
    GRANTED,
    _protection_choices,
)
from .petri_net import Guard, const

LEAVE_EVENTS = frozenset({"permanentDied", "permanentLeftBattlefield"})
"""Trigger events read from a permanent leaving the battlefield (`zone_change_signals`)."""


X_DECISION = "xValue"
"""The id of the decision that announces X as a spell is cast or an ability activated."""


def _creatures_may_match(where: Any) -> bool:
    """Whether a filter may take a creature whose definition is not known: it names no card type
    other than Creature (a subtype, a color or a name can't be checked, so they may match)."""
    if not isinstance(where, Mapping):
        return True
    if where.get("kind") == "cardTypeContains":
        return where.get("value") == "Creature"
    if where.get("kind") == "and":
        return all(_creatures_may_match(o) for o in where.get("operands") or [])
    if where.get("kind") == "or":
        return any(_creatures_may_match(o) for o in where.get("operands") or [])
    return True


WAS_CAST = "wasCast"
"""The condition of an enter trigger that works only for a permanent its controller cast (`etb_if`)."""

PROTECTED = "protected"
"""`prevent:side:source:protected`: the player has protection from everything (CR 702.16), damage from `source`
prevented. More than any damage dealt."""


def _definition(card: Mapping[str, Any]) -> Mapping[str, Any]:
    definition = card.get("definition", card)
    return definition if isinstance(definition, Mapping) else card


def _entry_copies(deck: Sequence[Mapping[str, Any]]) -> Callable[[Mapping[str, Any]], int]:
    """How many copies an entry of a list stands for. A decklist has one entry per card, with its `quantity`; the
    Engine deals one entry per copy, each with the whole quantity: there, a card with several copies is repeated."""
    def key(card: Mapping[str, Any]) -> tuple[str, str]:
        return str(_definition(card).get("name")), str(card.get("section", card.get("isSideboard")))

    entries = Counter(key(card) for card in deck)
    several = [card for card in deck if int(card.get("quantity") or 1) > 1]
    dealt = bool(several) and all(entries[key(card)] >= int(card.get("quantity") or 1) for card in several)
    return lambda card: 1 if dealt else max(1, int(card.get("quantity") or 1))


def _main_deck(deck: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    out, copies = [], _entry_copies(deck)
    for card in deck:
        if card.get("isSideboard") or str(card.get("section", "main")) in {"sideboard", "considering"}:
            continue
        definition = with_chapter_abilities(paid_as_it_resolves(separate_modes(with_own_subtypes(_definition(card)))))
        out += [definition] * copies(card)
    return out


def _wished(deck: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The cards of a list's sideboard its main deck can take ("a sorcery card you own from outside
    the game", Burning Wish), one entry per copy; those of a sideboard card one of them takes, too."""
    from .cast_profile import _walk, matches

    copies = _entry_copies(deck)
    side = [with_own_subtypes(_definition(c)) for c in deck if (c.get("isSideboard") or str(c.get("section", "main")) == "sideboard")
            and _definition(c).get("name") for _ in range(copies(c))]
    if not side:
        return []
    taken: list[Mapping[str, Any]] = []
    readers = _main_deck(deck)
    while readers:
        filters = [(node.get("candidates") or {}).get("where") for d in {str(r.get("name")): r for r in readers}.values()
                   for node in _walk(d.get("rules")) if node.get("kind") == "chooseCards" and _outside_game(node.get("candidates"))]
        readers = [d for d in side if any(not where or matches(d, where) for where in filters)]
        side = [d for d in side if not any(d is r for r in readers)]
        taken += readers
    return taken


def _outside_game(candidates: Any) -> bool:
    """Do these candidates hold the cards their chooser owns outside the game?"""
    if not isinstance(candidates, Mapping):
        return False
    zones = [candidates.get("zone"), *(part.get("zone") for part in candidates.get("sets") or candidates.get("operands") or []
                                       if isinstance(part, Mapping))]
    return any(isinstance(zone, Mapping) and zone.get("kind") == "outsideGame" for zone in zones)


def _sends_itself(rules: Iterable[Any]) -> str | None:
    """Where a spell sends itself as it resolves, whatever else it does ("Exile Burning Wish", "Shuffle Green
    Sun's Zenith into its owner's library"): exile, library or hand. It is never in the graveyard then."""
    for rule in rules:
        if not isinstance(rule, Mapping) or rule.get("kind") != "spellAbility":
            continue
        for e in rule.get("effects") or []:
            if not isinstance(e, Mapping):
                continue
            own = any(isinstance(e.get(key), Mapping) and e[key].get("kind") == "self" for key in ("cards", "object", "permanent"))
            zone = (e.get("to") or {}).get("kind") if e.get("kind") == "moveCards" else \
                {"returnToOwnersHand": "hand", "putPermanentOnOwnerLibrary": "library"}.get(str(e.get("kind")))
            if own and zone in {"exile", "library", "hand"}:
                return str(zone)
    return None


def _power(definition: Mapping[str, Any]) -> float:
    power = str(definition.get("power") or "")
    return float(power) if power.lstrip("-").isdigit() else 0.0


COLOR_LETTERS = {"White": "W", "Blue": "U", "Black": "B", "Red": "R", "Green": "G"}


def _mana_added(rule: Mapping[str, Any]) -> list[tuple[str | None, Counter[str]]]:
    """The mana an ability's effects add, one entry per colour choice of a single "any colour"
    unit (with that colour), fixed units added up; none when it adds no mana. "Three mana of any
    one colour" (Lion's Eye Diamond) is one choice too: all of it is of the colour chosen."""
    from .cast_profile import _mana_units, _walk

    added_nodes = [node for node in _walk(rule.get("effects")) if node.get("kind") == "addMana"]
    if len(added_nodes) == 1 and isinstance(only := added_nodes[0].get("mana"), Mapping) \
            and only.get("kind") == "chooseColor" and len(one := _mana_units(only)) > 1:
        return [(color, Counter({color: len(one)})) for color in "WUBRG"]
    units: list[str] = []
    for node in _walk(rule.get("effects")):
        if node.get("kind") == "addMana":
            mana = node.get("mana")
            picks = [_mana_units(o) for o in mana.get("options") or []] \
                if isinstance(mana, Mapping) and mana.get("kind") == "chooseOne" else []
            if picks and all(len(p) == 1 and len(p[0]) == 1 for p in picks):
                units.append("".join(dict.fromkeys(p[0] for p in picks)))  # one of these colours
            else:
                units += _mana_units(mana) or ["C"]
    if not units:
        return []
    options = ["WUBRG" if u == "*" else u for u in units]
    choices: list[str | None] = list(options[0]) if len(options) == 1 and len(options[0]) > 1 else [None]
    out = []
    for choice in choices:
        added: Counter[str] = Counter()
        for unit in options:
            added[choice if choice else (unit if len(unit) == 1 else unit[0])] += 1
        out.append((choice, added))
    return out


def _gives_free_casts(modifier: Mapping[str, Any]) -> bool:
    """A static that lets its controller, or each player, cast from their hand without paying mana, any number of times."""
    return modifier.get("kind") == "castingPermission" and bool(modifier.get("withoutPayingManaCost")) \
        and modifier.get("sourceZone") == "hand" and not modifier.get("onceEachTurn") and not modifier.get("additionalCost") \
        and ((modifier.get("players") or {}).get("kind") == "eachPlayer" or _controller_of_self(modifier.get("players")))


def _split_faces(definition: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The faces of a split card or a modal double-faced card, as the IR gives them (each with
    its name, type line, cost and rules); none for any other card."""
    for rule in definition.get("rules") or []:
        if isinstance(rule, Mapping) and rule.get("kind") == "rulesMarker":
            faces = rule.get("splitFaces")
            if isinstance(faces, list):
                return [f for f in faces if isinstance(f, Mapping) and f.get("name")]
    return []


def _is_type(definition: Mapping[str, Any], card_type: str) -> bool:
    return card_type in str(definition.get("typeLine", ""))


def _animation(definition: Mapping[str, Any]) -> tuple[int, float, float, frozenset[str]] | None:
    """A noncreature permanent's activated ability that makes it a creature until end of turn (an
    `addCardType` Creature on itself, its body from `setBasePowerToughness` on itself, the keywords
    it grants itself until end of turn): (the ability's rule index, power, toughness, keywords).
    None for a creature card, or a permanent with no such ability."""
    if _is_type(definition, "Creature"):
        return None
    for index, rule in enumerate(definition.get("rules") or []):
        if not isinstance(rule, Mapping) or rule.get("kind") != "activatedAbility":
            continue
        effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)
                   and isinstance(target := e.get("object"), Mapping) and target.get("kind") == "self"
                   and (e.get("duration") or {}).get("kind") == "untilEndOfCurrentTurn"]
        if not any(e.get("kind") == "addCardType" and e.get("cardType") == "Creature" for e in effects):
            continue
        body = next((e for e in effects if e.get("kind") == "setBasePowerToughness"), None)
        values = [(body or {}).get(key) or {} for key in ("power", "toughness")]
        if any(v.get("kind") != "integer" for v in values):
            continue
        keywords = frozenset(str(e["keyword"]) for e in effects if e.get("kind") == "grantKeyword" and e.get("keyword"))
        return index, _number(values[0].get("value")), _number(values[1].get("value")), keywords
    return None


PERMANENT_TYPES = ("Artifact", "Battle", "Creature", "Enchantment", "Land", "Planeswalker")


def _permanent_types(definition: Mapping[str, Any]) -> frozenset[str]:
    """The permanent card types its type line names (CR 110.4)."""
    return frozenset(t for t in PERMANENT_TYPES if _is_type(definition, t))


def _keyword_abilities(definition: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Keyword abilities of the front face (a single ability or a group)."""
    found: list[Mapping[str, Any]] = []
    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("activeFaceIndex", 0) not in (0, None):
            continue
        if rule.get("kind") == "keywordAbility" and isinstance(rule.get("ability"), Mapping):
            found.append(rule["ability"])
        elif rule.get("kind") == "keywordAbilityGroup":
            found += [a for a in rule.get("abilities") or [] if isinstance(a, Mapping)]
    return found


def _destroys_damaged(rule: Any) -> bool:
    """"Whenever this deals combat damage to a creature, destroy that creature": a trigger on
    its own combat damage to a creature whose only effect destroys the creature it hit."""
    if not isinstance(rule, Mapping) or rule.get("kind") != "triggeredAbility":
        return False
    event, effects = rule.get("event") or {}, rule.get("effects") or []
    return event.get("kind") == "damageDealtBySource" and (event.get("source") or {}).get("kind") == "self" \
        and bool(event.get("combatOnly")) and "Creature" in json.dumps((event.get("recipient") or {}).get("where")) \
        and bool(effects) and all(isinstance(e, Mapping) and e.get("kind") == "destroyPermanent"
                                  and (e.get("permanent") or {}).get("kind") == "triggeringPermanent" for e in effects)


def _keywords(definition: Mapping[str, Any]) -> set[str]:
    """Its keyword abilities, and the combat keywords a static of its own gives itself."""
    found = {str(a.get("kind")) for a in _keyword_abilities(definition)}
    # printed protection from fixed colours (CR 702.16)
    found |= {k for a in _keyword_abilities(definition) for k in _protection_choices(a) or []}
    if any(_destroys_damaged(rule) for rule in definition.get("rules") or []):
        found.add(DESTROYS_DAMAGED)
    for rule in definition.get("rules") or []:
        if isinstance(rule, Mapping) and rule.get("kind") == "staticAbility" and not rule.get("condition") and \
                rule.get("activeFaceIndex", 0) in (0, None) and \
                (rule.get("activeWhile") or {}).get("kind", "inZone") == "inZone" and \
                ((rule.get("activeWhile") or {}).get("zone") or {}).get("kind", "battlefield") == "battlefield":
            found |= {GRANTED.get(str(m.get("keyword")), str(m.get("keyword"))) for m in rule.get("modifiers") or []
                      if isinstance(m, Mapping) and m.get("kind") == "grantKeyword"
                      and (m.get("objects") or {}).get("kind") == "self"
                      and GRANTED.get(str(m.get("keyword")), str(m.get("keyword"))) in COMBAT_KEYWORDS}
        if isinstance(rule, Mapping) and rule.get("kind") == "staticAbility" and \
                rule.get("activeFaceIndex", 0) in (0, None) and not rule.get("condition") and \
                any(_blocks_only_flyers(m) and (m.get("blockers") or {}).get("kind") == "self"
                    for m in rule.get("modifiers") or [] if isinstance(m, Mapping)):
            found.add(BLOCKS_ONLY_FLYERS)
    return found


def _blocks_only_flyers(modifier: Mapping[str, Any]) -> bool:
    """A `blockRestriction` that forbids blocking creatures without flying."""
    from .cast_profile import _walk

    attackers = (modifier.get("attackers") or {}).get("where")
    return modifier.get("kind") == "blockRestriction" and any(
        node.get("kind") == "not" and (node.get("operand") or {}).get("kind") == "hasKeyword"
        and (node.get("operand") or {}).get("value") == "flying" for node in _walk(attackers))


def _toughness(definition: Mapping[str, Any]) -> float:
    toughness = str(definition.get("toughness") or "")
    return float(toughness) if toughness.lstrip("-").isdigit() else max(1.0, _power(definition))


def _entry_discard(definition: Mapping[str, Any]) -> Any:
    """The filter of the card a permanent asks its controller to discard as it would enter, or it is put into the graveyard
    instead ("you may discard a land card instead"); None for a card that asks none."""
    for rule in definition.get("rules") or []:
        if rule.get("kind") != "replacementEffect" or (rule.get("event") or {}).get("kind") != "wouldEnterBattlefield" or \
                ((rule.get("event") or {}).get("object") or {}).get("kind") != "self":
            continue
        asked = next((d for d in rule.get("decisions") or [] if d.get("kind") == "payEntryCost"), None)
        gone = any(e.get("kind") == "conditional" and (e.get("condition") or {}).get("value") is False and any(
            x.get("kind") == "replaceEntryDestination" and x.get("destination") == "graveyard" for x in e.get("then") or [])
            for e in rule.get("replacement") or [])
        if asked and gone and (asked.get("cost") or {}).get("kind") == "discardCard":
            return asked["cost"].get("where") or {"kind": "any"}
    return None


GRAVEYARD_CASTS = {"flashback": "exile", "escape": "exile", "jumpStart": "exile", "retrace": "graveyard",
                   "graveyardCastWithDiscard": "graveyard"}
"""Keywords that cast a card from its owner's graveyard, and where the spell goes after."""


def _flashback_grants(definition: Mapping[str, Any], index: int) -> list[tuple[str, Any, bool, str]]:
    """The effects of a rule that let its controller cast cards of their graveyard until end of turn, at the card's mana cost
    and timing: (the path, the filter, whether every such card there instead of a chosen one, the mark they get). `flash`,
    exiled as it leaves the stack: flashback given, or "you may cast target card ..., exile it instead"; `mayCast`: a
    permission alone."""
    found: list[tuple[str, Any, bool, str]] = []
    rules = definition.get("rules") or []
    rule = rules[index] if 0 <= index < len(rules) else None
    for path, effect in _effect_paths(rule.get("effects") if isinstance(rule, Mapping) else None, f"rules[{index}].effects"):
        ability = effect.get("ability") or {}
        action = effect.get("action") if effect.get("kind") == "grantPermission" else None
        if isinstance(action, Mapping) and isinstance(rule, Mapping):
            named = (action.get("card") or {}).get("binding")
            value = next((e.get("value") or {} for _, e in _effect_paths(rule.get("effects"), "") if e.get("kind") == "bind" and
                          named is not None and e.get("id") == named), {})
            aimed: Mapping[str, Any] = next((d.get("candidates") or {} for d in (rule.get("declaration") or {}).get("decisions") or []
                                             if isinstance(d, Mapping) and value.get("kind") == "chosenTargets"
                                             and d.get("id") == value.get("id") and not d.get("condition")
                                             and _number(d.get("maximum", 1)) == 1), {})
            zone = aimed.get("zone") or {}
            if action.get("kind") == "cast" and action.get("normalCostsApply") and action.get("normalTimingApplies") and \
                    not action.get("alternativeManaCost") and (effect.get("duration") or {}).get("kind") == "untilEndOfCurrentTurn" and \
                    _controller_of_self(effect.get("player")) and zone.get("kind") == "graveyard" and _controller_of_self(zone.get("player")):
                found.append((path, aimed.get("where"), False, "flash" if action.get("exileInsteadOfGraveyard") else "mayCast"))
            continue
        if effect.get("kind") != "grantAbility" or ability.get("kind") != "flashback" or \
                (ability.get("cost") or {}).get("kind") != "manaCostOf":
            continue
        cards = effect.get("object") or {}
        each = cards.get("kind") == "cardsInZone"
        if not each:
            cards = (_target_decision(definition, path, "object") or {}).get("candidates") or {}
        zone = cards.get("zone") or {}
        player = zone.get("player") if isinstance(zone, Mapping) else None
        if isinstance(zone, Mapping) and zone.get("kind") == "graveyard" and (_controller_of_self(player) or (player or {}).get("kind") == "you"):
            found.append((path, cards.get("where"), each, "flash"))
    return found


def _copies_for_each_target(rule: Mapping[str, Any]) -> list[Mapping[str, Any]] | None:
    """The `forEachOtherTarget` alternatives of a trigger's one `copyStackItem` (one copy per other
    object the spell could target), or None."""
    effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]
    if len(effects) != 1 or effects[0].get("kind") != "copyStackItem":
        return None
    each = effects[0].get("forEachOtherTarget")
    alternatives = [a for a in (each or {}).get("anyOf") or [] if isinstance(a, Mapping)] \
        if isinstance(each, Mapping) else []
    return alternatives if alternatives and all(a.get("kind") == "permanents" for a in alternatives) else None


def _damage_lifegain(rule: Any) -> bool:
    """"Whenever enchanted creature deals damage, you gain that much life": a trigger on the damage
    the creature an Aura enchants deals, whose only effect is its controller gaining that much."""
    if not isinstance(rule, Mapping) or rule.get("kind") != "triggeredAbility" or rule.get("condition"):
        return False
    event = rule.get("event") or {}
    source = event.get("source") or {}
    if event.get("kind") != "eventPattern" or event.get("lemma") != "dealDamage" or \
            source.get("kind") != "attachedPermanent" or (source.get("attachment") or {}).get("kind") != "self":
        return False
    effects = rule.get("effects") or []
    if len(effects) != 1 or not isinstance(effects[0], Mapping) or effects[0].get("kind") != "gainLife":
        return False
    amount, player = effects[0].get("amount") or {}, effects[0].get("player") or {}
    return amount.get("kind") == "decisionResult" and amount.get("decisionId") == "damageAmount" and \
        player.get("kind") == "controllerOf" and (player.get("object") or {}).get("kind") == "self"


def _spell_x(definition: Mapping[str, Any]) -> bool:
    """An instant or sorcery with X in its mana cost whose effects use the X paid, or a permanent that enters with
    X counters of its own (`_x_counters`)."""
    return _x_counters(definition) is not None or (_is_type(definition, "Instant") or _is_type(definition, "Sorcery")) and \
        "{X}" in str(definition.get("manaCost") or "") and \
        any(_mentions_x(r.get("effects")) for r in definition.get("rules") or []
            if isinstance(r, Mapping) and r.get("kind") == "spellAbility")


def _x_counters(definition: Mapping[str, Any]) -> str | None:
    """The counter a permanent enters with as many of as the X paid for it (Chalice of the Void's charges), one the
    net keeps on the permanent (`_own_counter`)."""
    if "{X}" not in str(definition.get("manaCost") or "") or _is_type(definition, "Creature"):
        return None
    for rule in definition.get("rules") or []:
        for effect in (rule.get("replacement") or []) if isinstance(rule, Mapping) and rule.get("kind") == "replacementEffect" else []:
            if isinstance(effect, Mapping) and effect.get("kind") == "putEnteringCounters" and _mentions_x(effect.get("count")) and \
                    effect.get("counter") not in OWN_COUNTERS_ELSEWHERE:
                return str(effect.get("counter"))
    return None


def _counter_lock(rule: Mapping[str, Any]) -> str | None:
    """"Whenever a player casts a spell with mana value equal to the number of charge counters on this, counter that
    spell": the counter it reads."""
    event, effects = rule.get("event") or {}, rule.get("effects") or []
    if rule.get("kind") != "triggeredAbility" or event.get("kind") != "spellCast" or not event.get("anyPlayer") or len(effects) != 1 or \
            not isinstance(effects[0], Mapping) or effects[0].get("kind") != "counterSpell" or \
            (effects[0].get("spell") or {}).get("kind") != "triggeringStackObject":
        return None
    where = event.get("where") or {}
    left, right = where.get("left") or {}, where.get("right") or {}
    if where.get("kind") != "compare" or where.get("operator") != "==" or left.get("kind") != "manaValueOf" or \
            right.get("kind") != "countCounters" or (right.get("object") or {}).get("kind") != "self":
        return None
    return str(right.get("counter"))


def _free_lock(rule: Mapping[str, Any]) -> str | None:
    """"Whenever a player casts a spell, if no mana was spent to cast it, counter that spell" (Lavinia, Vexing Bauble): `any`;
    "if no colored mana was spent" (Void Mirror): `colored`."""
    event, effects, condition = rule.get("event") or {}, rule.get("effects") or [], rule.get("condition") or {}
    if rule.get("kind") != "triggeredAbility" or event.get("kind") != "spellCast" or event.get("where") or len(effects) != 1 or \
            not isinstance(effects[0], Mapping) or effects[0].get("kind") != "counterSpell" or \
            (effects[0].get("spell") or {}).get("kind") != "triggeringStackObject" or \
            condition.get("kind") != "compare" or condition.get("operator") not in {"==", "<="} or \
            condition.get("right") != {"kind": "integer", "value": 0}:
        return None
    asked: list[Any] = []

    def spent(node: Any) -> bool:
        if not isinstance(node, Mapping):
            return False
        if node.get("kind") == "add":
            return spent(node.get("left")) and spent(node.get("right"))
        asked.append(node.get("symbol"))
        return node.get("kind") == "manaSpentToCast" and (node.get("spell") or {}).get("kind") == "triggeringSpell" and \
            not set(node) - {"kind", "spell", "symbol"}

    if not spent(condition.get("left")):
        return None
    return "any" if asked == [None] else "colored" if sorted(map(str, asked)) == sorted("WUBRG") else None


def _counted_value(where: Any) -> tuple[str, Any] | None:
    """"With mana value equal to the number of charge counters on this": the counter, and the rest of the filter."""
    parts = [w for w in where.get("operands") or [] if isinstance(w, Mapping)] if isinstance(where, Mapping) and \
        where.get("kind") == "and" else [where] if isinstance(where, Mapping) else []
    for i, part in enumerate(parts):
        left, right = part.get("left") or {}, part.get("right") or {}
        if part.get("kind") == "compare" and part.get("operator") == "==" and left.get("kind") == "manaValueOf" and \
                (left.get("object") or {}).get("kind") == "candidate" and right.get("kind") == "countCounters" and \
                (right.get("object") or {}).get("kind") == "self":
            return str(right.get("counter")), {"kind": "and", "operands": parts[:i] + parts[i + 1:]}
    return None


def _untaps_entered(rule: Any) -> bool:
    """"Whenever a permanent enters tapped and under your control, untap it" (Amulet of Vigor)."""
    event, effects = rule.get("event") or {}, rule.get("effects") or []
    return bool(rule.get("kind") == "triggeredAbility" and event.get("kind") == "permanentEntered" and not event.get("where")
                and (event.get("entryState") or {}).get("tapped") is True and len(effects) == 1
                and effects[0].get("kind") == "untapPermanent"
                and (effects[0].get("permanent") or {}).get("kind") == "observedEventObject")


class Take(NamedTuple):
    """Cards an ability takes among those it looked at (`Dig`): how many, how many more under a condition, whether
    it may take none, which ones, and where they go."""

    most: int
    more: tuple[int, Any] | None
    optional: bool
    where: Any
    to: str
    id: str


class Dig(NamedTuple):
    """"Look at the top N cards, put M of them into your hand and the rest on the bottom" (or in the graveyard); or
    "mill N cards, you may put one from among them into your hand" (`milled`). `look`: the quantity N."""

    look: Any
    takes: tuple[Take, ...]
    rest: str
    nodes: frozenset[int]
    milled: bool = False


def _dig(rule: Any) -> Dig | None:
    """The dig a rule makes in its controller's library, None when it makes none (or one the net does not read)."""
    if not isinstance(rule, Mapping):
        return None
    nodes = list(_walk_effects(rule.get("effects")))
    look = next(((str(e.get("bind")), e) for e in nodes if e.get("kind") == "lookAtTopCards"), None) or \
        next(((str(e.get("id")), e["value"]) for e in nodes if e.get("kind") == "bind" and isinstance(e.get("value"), Mapping)
              and e["value"].get("kind") == "libraryTopCards"), None)
    if look is None:
        return _mill_dig(nodes)
    if "dread" in look[0] or (look[1].get("count") or {}).get("kind") != "integer" or \
            not _controller_of_self((look[1].get("zone") or {}).get("player")):
        return None
    among = f"'binding': '{look[0]}'"
    moves = [e for e in nodes if e.get("kind") == "moveCards"]
    offered = {id(e) for o in nodes if o.get("kind") == "optionalEffects" for e in _walk_effects(o.get("effects"))}
    takes, used = [], set()
    for choice in nodes:
        if choice.get("kind") != "chooseCards" or among not in repr(choice.get("from")):
            continue
        move = next((m for m in moves if (m.get("cards") or {}).get("decisionId") == choice.get("id")), None)
        to = str((move.get("to") or {}).get("kind")) if move is not None else ""
        if move is not None and to == "exile" and move.get("linkToSource"):
            to = "held"  # exiled with its source, which may let it be cast later (hideaway)
        given = choice.get("count") if choice.get("count") is not None else choice.get("maximum")
        count, more = _dig_count(given)
        if move is None or to not in {"hand", "battlefield", "held"} or count is None:
            return None
        least = choice.get("minimum")
        least = least.get("value") if isinstance(least, Mapping) else least
        optional = id(choice) in offered or choice.get("count") is None and not _number(least)
        takes.append(Take(count, more, optional, choice.get("where"), to, str(choice.get("id"))))
        used |= {id(choice), id(move)}
    orders = {str(e.get("id")) for e in nodes if e.get("kind") == "chooseOrder" and among in repr(e.get("objects"))}
    rest = next((m for m in moves if id(m) not in used and
                 (among in repr(m.get("cards")) or str((m.get("cards") or {}).get("decisionId")) in orders)), None)
    if not takes and (turned := _turned_by(nodes, look[0])) is not None:
        return Dig(look[1]["count"], (Take(1, None, True, turned[0], "turns", ""),), "top", turned[1])
    if not takes or rest is None:
        return None
    away = rest.get("to") or {}
    where = "bottom" if away.get("kind") == "library" and away.get("position") == "bottom" else str(away.get("kind"))
    if where not in {"bottom", "graveyard"}:
        return None
    return Dig(look[1]["count"], tuple(takes), where, frozenset({*used, id(rest)}))


def _turned_by(nodes: Sequence[Mapping[str, Any]], looked: str) -> tuple[Any, frozenset[int]] | None:
    """"If an instant or sorcery card is revealed this way, transform this" (Delver): the filter of the card looked at
    that turns the ability's source over, and the effects this reads."""
    for node in nodes:
        test, then = node.get("condition") or {}, node.get("then") or []
        counted = ((test.get("left") or {}).get("objects") or {}) if test.get("kind") == "compare" else {}
        if node.get("kind") == "conditional" and not node.get("else") and test.get("operator") == ">=" and \
                (test.get("right") or {}).get("value") == 1 and counted.get("kind") == "filterObjects" and \
                (counted.get("objects") or {}).get("binding") == looked and len(then) == 1 and \
                then[0].get("kind") == "transformPermanent" and (then[0].get("object") or {}).get("kind") == "self":
            return counted.get("where"), frozenset({id(node), id(then[0])})
    return None


def _mill_dig(nodes: Sequence[Mapping[str, Any]]) -> Dig | None:
    """A mill with one pick among the cards milled (Barrowgoyf's), as a dig whose rest goes to the graveyard."""
    mill = next((e for e in nodes if e.get("kind") == "mill" and e.get("bind") and _controller_of_self(e.get("player"))), None)
    picks = [] if mill is None else [e for e in nodes if e.get("kind") == "chooseCards" and
                                     (e.get("from") or {}).get("binding") == mill["bind"]]
    if mill is None or len(picks) != 1:
        return None
    choice, (count, more) = picks[0], _dig_count(picks[0].get("count") or picks[0].get("maximum"))
    move = next((e for e in nodes if e.get("kind") == "moveCards" and (e.get("cards") or {}).get("decisionId") == choice.get("id")), None)
    to = str(((move or {}).get("to") or {}).get("kind"))
    if move is None or count is None or to not in {"hand", "battlefield"}:
        return None
    optional = _number((choice.get("minimum") or {}).get("value")) < 1
    return Dig(mill.get("count"), (Take(count, more, optional, choice.get("where"), to, str(choice.get("id"))),), "graveyard",
               frozenset({id(mill), id(choice), id(move)}), milled=True)


class Give(NamedTuple):
    """A card an ability lets its controller cast at once without paying its mana cost: where it comes from ("held": exiled
    with its source; "until": the first of the library a filter accepts; "random": one of the graveyard; "search": one
    its controller searches their library for, `found` the filter of the search and `where` that of the spell cast)."""

    source: str
    where: Any
    copy: bool = False
    rest: str = "exile"
    after: str = "graveyard"
    declined: str = "exile"
    cast: int = 0
    nodes: frozenset[int] = frozenset()
    found: Any = None

    @property
    def zone(self) -> str:
        """The places its card waits in, until it is cast or left."""
        return "copied" if self.copy else "givenAway" if self.after != "graveyard" else \
            "givenKept" if self.declined == "hand" else "given"


GIVEN = ("given:", "givenAway:", "givenKept:", "givenReady:", "copied:")
"""The places of the cards given to cast (`Give.zone`; `givenReady:`, a suspended creature: it comes with haste)."""


def _cascade(mana_value: float) -> Give:
    """Cascade (CR 702.85): the first nonland card of lesser mana value; the others go to the bottom."""
    lesser = {"kind": "compare", "left": {"kind": "manaValueOf", "object": {"kind": "candidate"}}, "operator": "<",
              "right": {"kind": "integer", "value": mana_value}}
    return Give("until", {"kind": "and", "operands": [{"kind": "not", "operand": {"kind": "cardTypeContains", "value": "Land"}},
                                                      lesser]}, rest="bottom", declined="bottom")


def _refers_to(node: Any, named: str) -> bool:
    """Whether a reference to cards names this decision or binding, directly or within a set operation."""
    if isinstance(node, Mapping):
        return named in {node.get("decisionId"), node.get("binding")} or any(_refers_to(v, named) for v in node.values())
    return isinstance(node, list) and any(_refers_to(v, named) for v in node)


def _gives(rule: Any) -> Give | None:
    """The card a rule gives its controller to cast for free (`Give`); None when it gives none, or one the net does not read."""
    if not isinstance(rule, Mapping):
        return None
    nodes = list(_walk_effects(rule.get("effects")))
    cast = next((e for e in nodes if e.get("kind") in {"castAnyNumber", "castOneCard"}), None)
    if cast is None or not (cast.get("withoutPayingManaCost") or cast.get("normalCostsApply") is False) or \
            not _controller_of_self(cast.get("player")):
        return None
    cards = cast.get("cards") or {}
    named = str(cards.get("binding") or cards.get("decisionId"))
    after = "exile" if cast.get("exileInsteadOfGraveyard") else "graveyard"
    done = {id(cast)}
    if cards.get("kind") == "cardsExiledWithSource":
        return Give("held", None, after=after, declined="held", cast=id(cast), nodes=frozenset(done))
    made = next((e for e in nodes if named in {e.get("bind"), e.get("stopCardBind")} and e is not cast), None)
    if made is not None and made.get("kind") == "createCardCopy" and (made.get("card") or {}).get("kind") == "cardExiledWithSource":
        done |= {id(made)} | {id(e) for e in nodes if e.get("kind") == "ceaseToExist"}
        return Give("held", None, copy=True, cast=id(cast), nodes=frozenset(done))
    if made is not None and made.get("kind") == "exileFromTopUntil" and named == made.get("stopCardBind") and \
            _controller_of_self((made.get("zone") or {}).get("player")) and \
            not any(e.get("kind") == "forEachPlayer" for e in nodes):
        moves = [e for e in nodes if e.get("kind") == "moveCards" and (e.get("cards") or {}).get("binding") in
                 {named, made.get("bind")}]
        to = {(e["cards"]["binding"] == named, str((e.get("to") or {}).get("kind"))) for e in moves}
        rest = "bottom" if (False, "library") in to else "exile"
        done |= {id(made), *map(id, moves)}
        return Give("until", made.get("stopWhere"), rest=rest, after=after, declined="hand" if (True, "hand") in to else rest,
                    cast=id(cast), nodes=frozenset(done))
    pick = next((e for e in nodes if e.get("kind") == "chooseCards" and e.get("id") == named), None)
    zone = ((pick or {}).get("candidates") or {}).get("zone") or {}
    if pick is not None and (pick.get("selection") or {}).get("kind") == "random" and zone.get("kind") == "graveyard" and \
            _controller_of_self(zone.get("player")):
        done |= {id(pick)} | {id(e) for e in nodes if e.get("kind") == "moveCards" and (e.get("cards") or {}).get("decisionId") == named}
        return Give("random", pick["candidates"].get("where"), after=after, cast=id(cast), nodes=frozenset(done))
    if pick is not None and zone.get("kind") == "library" and _controller_of_self(zone.get("player")) and \
            _number(pick.get("maximum") or 1) == 1:
        moves = [e for e in nodes if e.get("kind") == "moveCards" and _refers_to(e.get("cards"), named)]
        left = {str((e.get("to") or {}).get("kind")) for e in moves} - {"exile"}
        if len(left) <= 1:
            done |= {id(pick), *map(id, moves)}
            return Give("search", cast.get("spellWhere"), after=after, declined=next(iter(left), "exile"), cast=id(cast),
                        nodes=frozenset(done), found=pick["candidates"].get("where"))
    return None


class Exiled(NamedTuple):
    """Cards an ability exiles that its controller may play from there, at their cost and their timing, until the end of
    this turn or of their next one (`lasts`): the top `count` of the library, or the whole hand (`count` None)."""

    count: Any
    lasts: bool
    grant: int
    nodes: frozenset[int]


def _exiled_to_play(rule: Any) -> Exiled | None:
    """The cards a rule exiles for its controller to play (`Exiled`); None when it exiles none, or some the net does not read."""
    if not isinstance(rule, Mapping):
        return None
    nodes = list(_walk_effects(rule.get("effects")))
    for grant in nodes:
        action = grant["action"] if isinstance(grant.get("action"), Mapping) else {}
        lasts = {"untilEndOfCurrentTurn": False, "untilEndOfNextTurn": True}.get(str((grant.get("duration") or {}).get("kind")))
        named = (action.get("card") or {}).get("binding")
        if grant.get("kind") != "grantPermission" or action.get("kind") not in {"play", "cast"} or named is None or lasts is None or \
                action.get("withoutPayingManaCost") or action.get("normalCostsApply") is False or \
                action.get("alternativeManaCost") or not _controller_of_self(grant.get("player")):
            continue
        seen = next((e for e in nodes if e.get("kind") == "bind" and e.get("id") == named and
                     (e.get("value") or {}).get("kind") == "libraryTopCards"), None)
        away = next((e for e in nodes if e.get("kind") == "moveCards" and (e.get("to") or {}).get("kind") == "exile" and
                     ((e.get("cards") or {}).get("binding") == named if seen is not None else e.get("bind") == named)), None)
        if away is None:
            continue
        done = {id(grant), id(away)}
        if seen is not None and _controller_of_self((seen["value"].get("zone") or {}).get("player")):
            return Exiled(seen["value"].get("count"), lasts, id(grant), frozenset(done | {id(seen)}))
        cards = away.get("cards") or {}
        if cards.get("kind") == "cardsInZone" and not cards.get("where") and (cards.get("zone") or {}).get("kind") == "hand" and \
                _controller_of_self(cards["zone"].get("player")):
            again = {id(e) for e in nodes if e.get("kind") == "drawCards" and "countObjects" in repr(e.get("count")) and
                     f"'{named}'" in repr(e.get("count"))}
            return Exiled(None, lasts, id(grant), frozenset(done | again))
    return None


def _of_opponent(condition: Any) -> Any:
    """A condition some opponent meets, about `quantifiedPlayer`: the same about the opponent (there is one)."""
    if isinstance(condition, Mapping):
        if condition.get("kind") == "quantifiedPlayer":
            return {"kind": "opponentsOf", "player": {"kind": "controllerOf", "object": {"kind": "self"}}}
        return {key: _of_opponent(value) for key, value in condition.items()}
    return [_of_opponent(x) for x in condition] if isinstance(condition, list) else condition


def _dig_count(given: Any) -> tuple[int | None, tuple[int, Any] | None]:
    """How many cards a dig takes: (always, (how many more, under which condition))."""
    if isinstance(given, int):
        return given, None
    if not isinstance(given, Mapping):
        return None, None
    if given.get("kind") == "integer":
        return int(_number(given.get("value"))), None
    if given.get("kind") == "minimum":
        return next((int(_number(o.get("value"))) for o in given.get("operands") or [] if o.get("kind") == "integer"), None), None
    if given.get("kind") == "conditionalValue":
        less, more = _dig_count(given.get("ifFalse"))[0], _dig_count(given.get("ifTrue"))[0]
        if less is not None and more is not None and more >= less:
            return less, (more - less, given.get("condition"))
    return None, None


def _amassed(rule: Mapping[str, Any]) -> tuple[float, Any] | None:
    """Amass N (CR 701.47): (N, the Army token it creates when its player controls none)."""
    count, token = None, None
    for node in _walk_effects(rule.get("effects")):
        if node.get("kind") == "putCounters" and _army_counters(node) and (node.get("count") or {}).get("kind") == "integer":
            count = _number(node["count"].get("value"))
        elif node.get("kind") == "createTokens" and isinstance(node.get("token"), Mapping) and \
                "Army" in (node["token"].get("subtypes") or []):
            token = node["token"]
    return None if count is None or token is None else (count, token)


def _army_counters(node: Mapping[str, Any]) -> bool:
    return str((node.get("permanent") or {}).get("decisionId") or "").endswith("amassedArmy")


def _earthbent(rule: Mapping[str, Any]) -> Any:
    """Earthbend N: N as the rule writes it (a land its player controls becomes a 0/0 creature with haste that is
    still a land, with N +1/+1 counters; it comes back tapped when it dies or is exiled). None for another rule."""
    effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]
    if not any(e.get("kind") == "emitAbilitySignal" and e.get("abilityId") == "earthbend" for e in effects):
        return None
    count = next((e.get("count") for e in effects if _bends_earth(e) and e.get("kind") == "putCounters"), None)
    if isinstance(count, Mapping) and count.get("kind") == "boundValue":
        count = next((e.get("value") for e in effects if e.get("kind") == "bind" and e.get("id") == count.get("id")), None)
    return count


class Swap(NamedTuple):
    """A permanent sacrificed as a card of its controller's graveyard enters, both chosen as targets (Goblin Welder)."""

    leaves: Any
    """The filter of the permanent."""
    enters: Any
    """The filter of the card."""


def _swap(rule: Any) -> Swap | None:
    """The swap an ability does, and nothing else; None for another ability."""
    if not isinstance(rule, Mapping):
        return None
    done = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]
    while len(done) == 1 and done[0].get("kind") in {"conditional", "simultaneous"} and not done[0].get("else"):
        if done[0]["kind"] == "conditional" and "targetLegal" not in str(done[0].get("condition")):
            return None
        done = [e for e in done[0].get("then" if done[0]["kind"] == "conditional" else "effects") or [] if isinstance(e, Mapping)]
    moved = next((e for e in done if e.get("kind") == "moveCards"), None)
    gone = next((e for e in done if e.get("kind") == "sacrificePermanent"), None)
    if len(done) != 2 or moved is None or gone is None:
        return None
    chosen = {str(d.get("id")): d.get("candidates") or {} for d in (rule.get("declaration") or {}).get("decisions") or []
              if isinstance(d, Mapping) and d.get("kind") == "chooseTargets"}
    permanent = str((gone.get("permanent") or {}).get("id"))
    card = str((moved.get("cards") or {}).get("id"))
    owner = {"kind": "controllerOf", "object": {"kind": "chosenTarget", "id": permanent}}
    to = moved.get("to") or {}
    if {permanent, card} != set(chosen) or chosen[card].get("zone") != {"kind": "graveyard", "player": owner} or \
            to.get("kind") != "battlefield" or to.get("player") != owner or to.get("tapped") or \
            chosen[permanent].get("kind") != "permanents" or chosen[permanent].get("controller"):
        return None
    return Swap(chosen[permanent].get("where"), chosen[card].get("where"))


def _raises(definition: Mapping[str, Any]) -> bool:
    """An Aura cast on a creature card in a graveyard, which it puts onto the battlefield and stays on (Animate Dead)."""
    return any(isinstance(rule, Mapping) and (ability := rule.get("ability") or {}).get("kind") == "enchant" and
               (ability.get("zone") or {}).get("kind") in {"graveyard", "anyGraveyard"} and "Creature" in str(ability.get("where"))
               for rule in definition.get("rules") or [])


def _sacrifices_linked(definition: Mapping[str, Any]) -> bool:
    """"When this leaves the battlefield, that creature's controller sacrifices it": the one it is on."""
    return any(isinstance(rule, Mapping) and rule.get("kind") == "triggeredAbility" and
               (rule.get("event") or {}).get("kind") == "permanentLeftBattlefield" and
               any(isinstance(e, Mapping) and e.get("kind") == "sacrificePermanent" and
                   (e.get("permanent") or {}).get("kind") == "linkedObject" for e in rule.get("effects") or [])
               for rule in definition.get("rules") or [])


def _bends_earth(node: Any) -> bool:
    if not isinstance(node, Mapping):
        return False
    aimed = node.get("object") or node.get("permanent") or node.get("trackedObject") or {}
    return isinstance(aimed, Mapping) and str(aimed.get("id") or "").startswith("earthbendLand")


class AdditionalCost(NamedTuple):
    """An additional cost a spell's caster may pay or decline (bargain, "you may sacrifice an artifact"): where the costs
    are, the decision, the keyword that gives it, the costs, and the filters of the objects they choose."""

    path: str
    decision: str
    keyword: str | None
    costs: tuple[Mapping[str, Any], ...]
    chosen: Mapping[str, Any]


def _optional_cost(definition: Mapping[str, Any]) -> AdditionalCost | None:
    """The additional cost a spell's caster may pay or decline, a `chooseModes` of its declaration; None when it has none."""
    for r, rule in enumerate(definition.get("rules") or []):
        declaration = rule.get("declaration") or {} if isinstance(rule, Mapping) else {}
        decisions = [d for d in declaration.get("decisions") or [] if isinstance(d, Mapping)]
        asked = {str(d.get("id")) for d in decisions if d.get("kind") == "chooseModes" and set(d.get("options") or []) == {"decline", "pay"}}
        for c, cost in enumerate(declaration.get("additionalCosts") or []):
            if isinstance(cost, Mapping) and cost.get("kind") == "conditional" and (made := _pays(cost.get("condition"))) in asked:
                return AdditionalCost(f"rules[{r}].declaration.additionalCosts[{c}]", str(made),
                                (rule.get("keywordProvenance") or {}).get("keyword"),
                                tuple(e for e in cost.get("then") or [] if isinstance(e, Mapping)),
                                {str(d.get("id")): (d.get("candidates") or {}).get("where") for d in decisions})
    return None


def _pays(condition: Any) -> str | None:
    """The decision whose "pay" a condition asks for, or None."""
    if not isinstance(condition, Mapping) or condition.get("kind") != "selectionContains" or condition.get("value") != "pay":
        return None
    return str((condition.get("selection") or {}).get("decisionId"))


def _asks_kicked(definition: Mapping[str, Any], condition: Any) -> bool:
    """Whether a condition is "if this spell was kicked", or bargained, or "if its additional cost was paid"."""
    if not isinstance(condition, Mapping):
        return False
    if condition.get("kind") == "wasKicked":
        return True
    if condition.get("kind") not in {"castChoiceMade", "selectionContains"} or (option := _optional_cost(definition)) is None:
        return False
    if condition.get("kind") == "selectionContains":
        return _pays(condition) == option.decision
    return option.keyword is not None and condition.get("choice") == option.keyword and (condition.get("spell") or {}).get("kind") == "self"


def _land_color(rule: Mapping[str, Any], modifier: Mapping[str, Any]) -> str | None:
    """The colour of the basic land type a permanent gives to lands ("each land is a Swamp in addition"), always."""
    from .cast_profile import LAND_COLORS

    if modifier.get("kind") != "addSubtype" or (modifier.get("objects") or {}).get("kind") != "permanents" or rule.get("condition"):
        return None
    whose = (modifier["objects"].get("controller") or {}).get("kind")
    return LAND_COLORS.get(str(modifier.get("subtype"))) if whose in {None, "eachPlayer", "controllerOf", "opponentsOf"} else None


def _kicker_branch(definition: Mapping[str, Any], path: str) -> str | None:
    """The branch ("then" or "else") of an "if this spell was kicked" conditional (`_asks_kicked`) the effect at
    `path` is in, or None."""
    parts = path.split(".")
    for depth in range(1, len(parts)):
        node = _node_at(definition.get("rules"), ".".join(parts[:depth]))
        if isinstance(node, Mapping) and node.get("kind") in {"conditional", "conditionalEffect"} and \
                _asks_kicked(definition, node.get("condition")):
            for branch in ("then", "else"):
                if parts[depth].startswith(branch):
                    return branch
    return None


def _kicker(definition: Mapping[str, Any]) -> tuple[str, bool, Any] | None:
    """A kicker the net pays (CR 702.33a), or another additional cost its caster may decline (`_optional_cost`): (its
    mana, whether it sacrifices a permanent, that permanent's filter). None: no kicker, a multikicker, or a cost of
    another kind (a discard, two sacrifices)."""
    option = _optional_cost(definition)
    if option is not None:
        if [c.get("kind") for c in option.costs] == ["payMana"]:
            return str(option.costs[0].get("manaCost") or ""), False, None
        given = option.costs[0].get("permanent") or {} if len(option.costs) == 1 else {}
        if given.get("kind") == "chosenObject" and option.costs[0].get("kind") == "sacrificePermanent":
            return "", True, option.chosen.get(str(given.get("id")))
        return None
    for ability in _keyword_abilities(definition):
        if ability.get("kind") != "kicker" or ability.get("repeatable"):
            continue
        single = ability.get("cost")
        pending = [single] if isinstance(single, Mapping) else []
        pending += [c for c in ability.get("costs") or [] if isinstance(c, Mapping)]
        mana, sacrifices, where = "", 0, None
        while pending:
            cost = pending.pop(0)
            if isinstance(cost.get("costs"), list):  # a composite cost: its parts
                pending += [c for c in cost["costs"] if isinstance(c, Mapping)]
            elif cost.get("kind") == "payMana":
                mana += str(cost.get("manaCost") or "")
            elif cost.get("kind") == "sacrificePermanent" and _number(cost.get("count") or 1) == 1 and \
                    (cost.get("permanent") or {}).get("kind") != "self":
                sacrifices += 1
                where = cost.get("where")
            else:
                return None
        if sacrifices > 1 or not (mana or sacrifices):
            return None
        return mana, sacrifices == 1, where
    return None


OWN_COUNTERS_ELSEWHERE = frozenset({"+1/+1", "-1/-1", "loyalty", "lore", "poison"})
"""Counter kinds the net keeps elsewhere: in a creature kind's body and bonus (`ctr:`, `mctr:`),
a planeswalker's loyalty, a Saga's lore, a player's poison."""


KEYWORD_COUNTERS = {"flying": "flying", "first strike": "firstStrike", "double strike": "doubleStrike",
                    "deathtouch": "deathtouch", "haste": "haste", "hexproof": "hexproof", "indestructible": "indestructible",
                    "lifelink": "lifelink", "menace": "menace", "reach": "reach", "trample": "trample",
                    "vigilance": "vigilance"}
"""A keyword counter's name to the keyword it gives (CR 122.1b)."""
FLAG_KEYWORDS = frozenset({"flying", "lifelink", "deathtouch", "haste", "indestructible"})
"""Keywords the net reads as a flag on a creature (`read_flags`), with no kind of its own."""


RETURNED_AS = " (no creature)"
"""The name suffix of a card that came back with other types ("it's an enchantment")."""


def _returned_types(rule: Any) -> list[str] | None:
    """"When this dies, if it was a creature, return it to the battlefield under its owner's
    control. It's an enchantment. (It's not a creature.)": the types it has then, or None."""
    if not isinstance(rule, Mapping) or rule.get("kind") != "triggeredAbility":
        return None
    event, condition, effects = rule.get("event") or {}, rule.get("condition"), rule.get("effects") or []
    if event.get("kind") != "permanentDied" or (event.get("object") or {}).get("kind") != "self" or condition is not None and (
            condition.get("kind") != "objectMatchesFilter" or (condition.get("object") or {}).get("kind") != "self" or
            condition.get("where") != {"kind": "cardTypeContains", "value": "Creature"}):
        return None
    moved, types = None, None
    for effect in effects:
        kind = effect.get("kind") if isinstance(effect, Mapping) else None
        if kind == "moveCards" and (effect.get("cards") or {}).get("kind") == "triggeringCard" and \
                (effect.get("to") or {}).get("kind") == "battlefield":
            moved = effect.get("bind")
        elif kind == "setCardTypes" and moved and (effect.get("duration") or {}).get("kind") == "permanent":
            types = [str(t) for t in effect.get("cardTypes") or []]
        elif kind != "bind" or (effect.get("value") or {}).get("binding") != moved:
            return None
    return types if types and "Creature" not in types else None


def _castable_from_exile(definition: Mapping[str, Any], path: str) -> str | None:
    """The cost for which an exiled card's owner may cast it while it stays exiled, when the
    `exilePermanent` at `path` is followed by that permission ("its owner may cast it for {2}")."""
    exile = _node_at(definition.get("rules"), path)
    siblings = _node_at(definition.get("rules"), path.rsplit("[", 1)[0]) if "[" in path else None
    if not isinstance(exile, Mapping) or exile.get("kind") != "exilePermanent" or not exile.get("bind") or \
            not isinstance(siblings, list):
        return None
    for node in siblings:
        action = (node.get("action") or {}) if isinstance(node, Mapping) and node.get("kind") == "grantPermission" else {}
        if action.get("kind") == "cast" and (action.get("card") or {}).get("binding") == exile["bind"] and \
                action.get("alternativeManaCost") and (node.get("player") or {}).get("kind") == "ownerOf" and \
                (node.get("duration") or {}).get("kind") == "whileInExile":
            return str(action["alternativeManaCost"])
    return None


def _target_power_life(definition: Mapping[str, Any]) -> bool:
    """"Exile target creature. Its controller gains life equal to its power": the life is the
    target's controller's, its amount the target's power, both bound before it leaves."""
    from .cast_profile import _walk

    binds = {str(n.get("id")): n.get("value") or {} for n in _walk(definition.get("rules")) if n.get("kind") == "bind"}

    def read(node: Any, kind: str) -> bool:
        node = binds.get(str(node.get("id")), {}) if node.get("kind") == "boundValue" else node
        if node.get("kind") == "maximum":
            node = next((n for n in node.get("operands") or [] if n.get("kind") != "integer"), {})
        return node.get("kind") == kind and (node.get("object") or {}).get("kind") == "chosenTarget"

    gains = [n for n in _walk(definition.get("rules")) if n.get("kind") == "gainLife"]
    return len(gains) == 1 and read(gains[0].get("amount") or {}, "powerOf") and \
        read(gains[0].get("player") or {}, "controllerOf")


def _keyword_test(where: Any, negated: bool = False) -> str | None:
    """The keyword a filter `hasKeyword K` tests (`negated`: `not hasKeyword K`), else None."""
    if negated:
        where = where.get("operand") if isinstance(where, Mapping) and where.get("kind") == "not" else None
    return str(where.get("value")) if isinstance(where, Mapping) and where.get("kind") == "hasKeyword" else None


def _copied_keywords(rule: Mapping[str, Any]) -> tuple[str, dict[str, str]] | None:
    """"If that creature has flying and this doesn't, put a flying counter on this. Do the same
    for ...": the target decision and each keyword with the counter it gives, or None unless every
    effect of the rule reads so."""
    found: dict[str, str] = {}
    targets: set[str] = set()
    for effect in rule.get("effects") or []:
        tests = ((effect.get("condition") or {}).get("operands") or []) if isinstance(effect, Mapping) else []
        then = effect.get("then") or [] if isinstance(effect, Mapping) else []
        if len(tests) != 2 or len(then) != 1 or effect.get("else") or (effect.get("condition") or {}).get("kind") != "and" or \
                any(t.get("kind") != "objectMatchesFilter" for t in tests):
            return None
        aimed, own = tests[0].get("object") or {}, tests[1].get("object") or {}
        keyword, counter = _keyword_test(tests[0].get("where")), _own_counter(then[0])
        if aimed.get("kind") != "chosenTarget" or own.get("kind") != "self" or keyword is None or \
                _keyword_test(tests[1].get("where"), negated=True) != keyword or KEYWORD_COUNTERS.get(str(counter)) != keyword:
            return None
        targets.add(str(aimed.get("id")))
        found[keyword] = str(counter)
    return (targets.pop(), found) if found and len(targets) == 1 else None


def _graveyard_keyword(effect: Any) -> tuple[str, str] | None:
    """"Creatures you control gain K until end of turn if a creature card in your graveyard has L":
    (K, L), else None."""
    condition = (effect.get("condition") or {}) if isinstance(effect, Mapping) and effect.get("kind") == "conditional" else {}
    then = effect.get("then") or [] if condition else []
    left, right = condition.get("left") or {}, condition.get("right") or {}
    if len(then) != 1 or effect.get("else") or then[0].get("kind") != "grantKeyword" or left.get("kind") != "countCards" or \
            condition.get("operator") != ">=" or right.get("value") != 1:
        return None
    where, zone, target = left.get("where") or {}, left.get("zone") or {}, then[0].get("object") or {}
    tests = where.get("operands") or [] if where.get("kind") == "and" else []
    held = next((k for t in tests if (k := _keyword_test(t)) is not None), None)
    creature = {"kind": "cardTypeContains", "value": "Creature"}
    if held is None or len(tests) != 2 or creature not in tests or zone.get("kind") != "graveyard" or \
            (zone.get("player") or {}).get("kind") != "controllerOf" or target.get("kind") != "eachPermanent" or \
            (target.get("player") or {}).get("kind") != "controllerOf" or target.get("where") != creature or \
            (then[0].get("duration") or {}).get("kind") != "untilEndOfCurrentTurn":
        return None
    return str(then[0].get("keyword")), held


def _trigger_modes(rule: Mapping[str, Any]) -> tuple[str, list[str]] | None:
    """A triggered ability that chooses one of its modes (CR 700.2), each effect in the branch of
    one: the decision's id and its modes, else None."""
    for decision in (rule.get("declaration") or {}).get("decisions") or []:
        if isinstance(decision, Mapping) and decision.get("kind") == "chooseModes":
            options = [str(o) for o in decision.get("options") or []]
            if _number(decision.get("maximum", 1)) != 1 or _number(decision.get("minimum", 1)) != 1 or len(options) < 2 or \
                    any((mode := _selection_mode([{"effects": [e]}], "rules[0].effects[0]")) is None or
                        mode[0] != decision.get("id") for e in rule.get("effects") or []):
                return None
            return str(decision.get("id")), options
    return None


def _entry_discards(definition: Mapping[str, Any]) -> tuple[Any, dict[str, str]] | None:
    """"As this enters, discard any number of <filter> cards. It enters with a flying counter if a
    card discarded this way has flying ..." (`discardEntryChoices`): the filter, and each keyword
    with the counter it gives, or None."""
    for rule in definition.get("rules") or []:
        steps = [s for s in rule.get("replacement") or [] if isinstance(s, Mapping)] \
            if isinstance(rule, Mapping) and rule.get("kind") == "replacementEffect" else []
        discard = next((s for s in steps if s.get("kind") == "discardEntryChoices"), None)
        if discard is None:
            continue
        chosen: Mapping[str, Any] = next((d for d in rule.get("decisions") or [] if d.get("id") == discard.get("decisionId")), {})
        gives: dict[str, str] = {}
        for step in steps:
            left = (step.get("condition") or {}).get("left") or {}
            keyword = _keyword_test(left.get("where")) if left.get("kind") == "countDecisionCardsMatching" else None
            put: Mapping[str, Any] = next((e for e in step.get("then") or [] if e.get("kind") == "putEnteringCounters"), {})
            if keyword is not None and KEYWORD_COUNTERS.get(str(put.get("counter"))) == keyword:
                gives[keyword] = str(put["counter"])
        return (chosen.get("where"), gives) if gives else None
    return None


def _lifted_condition(rule: Mapping[str, Any]) -> tuple[Any, Mapping[str, Any]]:
    """A trigger's condition and the rule under it: "At the beginning of your end step, draw a card
    if ..." (its one effect a conditional with nothing else to do) reads as the condition it is."""
    effects = rule.get("effects") or []
    if rule.get("condition") is None and len(effects) == 1 and isinstance(effects[0], Mapping) and \
            effects[0].get("kind") == "conditional" and not effects[0].get("else") and \
            (effects[0].get("condition") or {}).get("kind") == "compare":
        return effects[0]["condition"], {**rule, "effects": effects[0].get("then") or []}
    return rule.get("condition"), rule


def _found_by(rules: Any, path: str) -> str | None:
    """Whose library a search looks through, when that is not its controller's for sure: "target" for the controller
    of the permanent it targets ("destroy target land; its controller may search their library"), by itself or bound."""
    at = re.match(r"rules\[(\d+)\]", path)
    index = int(at.group(1)) if at else -1
    if not isinstance(rules, list) or not 0 <= index < len(rules):
        return None
    node = _node_at(rules, path)
    player = ((node.get("to") or {}).get("player") or {}) if isinstance(node, Mapping) else {}
    if player.get("kind") == "boundValue":
        player = next((e.get("value") or {} for e in _walk_effects(rules[index].get("effects"))
                       if e.get("kind") == "bind" and e.get("id") == player.get("id")), {})
    return "target" if player.get("kind") in {"controllerOf", "ownerOf"} and \
        (player.get("object") or {}).get("kind") == "chosenTarget" else None


def _looked_cards(rules: Sequence[Any], path: str) -> bool:
    """The move at `path` is the one of a surveil or a scry (CR 701.25, 701.18): the cards its player chose among
    those looked at, put away or back on top."""
    node = _node_at(rules, path)
    cards = node.get("cards") if isinstance(node, Mapping) else None
    decision = str(cards.get("decisionId") or "") if isinstance(cards, Mapping) else ""
    return any(f"{which}{part}" in decision for which in ("surveil", "scry") for part in ("Graveyard", "Bottom", "Top"))


def _sacrifices_itself(node: Any) -> bool:
    return isinstance(node, Mapping) and node.get("kind") == "sacrificePermanent" and \
        (node.get("permanent") or {}).get("kind") == "self"


def _unless_escaped(rules: Sequence[Any], path: str) -> bool:
    """The effect at `path` is done "unless it escaped" (Uro, Kroxa, Phlage)."""
    found = re.match(r"(.*)\.then\[\d+\]$", path)
    condition = (_node_at(rules, found.group(1)) or {}).get("condition") if found else None
    operand = condition.get("operand") if isinstance(condition, Mapping) and condition.get("kind") == "not" else None
    return isinstance(operand, Mapping) and operand.get("kind") == "castChoiceMade" and operand.get("choice") == "escape"


def _unless_paid(rule: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The cost of "sacrifice this unless you pay ..." (echo, an upkeep): a payment tried, then the sacrifice
    if it was not made. None for any other rule."""
    effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]
    if len(effects) != 2 or effects[0].get("kind") != "tryPayCost" or effects[1].get("kind") != "conditional":
        return None
    condition, then = effects[1].get("condition") or {}, effects[1].get("then") or []
    if condition.get("kind") != "costWasPaid" or condition.get("value") is not False or effects[1].get("else") or \
            condition.get("decisionId") != effects[0].get("id") or len(then) != 1 or not _sacrifices_itself(then[0]):
        return None
    cost = effects[0].get("cost")
    return cost if isinstance(cost, Mapping) else None


SPELL, ACTIVATED, TRIGGERED = "isSpell", "isActivatedAbility", "isTriggeredAbility"


def _counter_unless(rule: Mapping[str, Any]) -> tuple[Mapping[str, Any], frozenset[str]] | None:
    """The cost of "becomes the target of a spell or ability an opponent controls, counter it unless its controller
    pays", and what it watches; None for any other rule."""
    event = rule.get("event") or {}
    effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]
    if event.get("kind") != "becameTarget" or (event.get("object") or {}).get("kind") != "self" or event.get("turnOrdinal") or \
            len(effects) != 2 or effects[0].get("kind") != "tryPayCost" or effects[1].get("kind") != "conditional":
        return None
    by = event.get("targetingStackObject") or {}
    condition, then = effects[1].get("condition") or {}, effects[1].get("then") or []
    if (by.get("controller") or {}).get("kind") != "opponentsOf" or condition.get("kind") != "costWasPaid" or \
            condition.get("value") is not False or condition.get("decisionId") != effects[0].get("id") or effects[1].get("else") or \
            len(then) != 1 or then[0].get("kind") not in {"counterSpell", "counterStackObject"} or \
            "'triggeringStackObject'" not in repr(then[0]):
        return None
    asked = frozenset(n for n in (SPELL, ACTIVATED, TRIGGERED) if f"'{n}'" in repr(by.get("where")))
    return effects[0].get("cost") or {}, asked or frozenset({SPELL, ACTIVATED, TRIGGERED})


def _counters_abilities(definition: Mapping[str, Any]) -> bool:
    """A spell that counters a triggered ability (Stifle, Consign to Memory)."""
    for rule in definition.get("rules") or []:
        if isinstance(rule, Mapping) and rule.get("kind") == "spellAbility" and \
                any(e.get("kind") == "counterStackObject" for e in _walk_effects(rule.get("effects"))) and \
                "isTriggeredAbility" in repr((rule.get("declaration") or {}).get("decisions")):
            return True
    return False


def _own_counter(node: Any) -> str | None:
    """The counter kind of a `putCounters` effect or a `removeCounters` cost on its own permanent
    (`self`), one the net does not keep elsewhere (`OWN_COUNTERS_ELSEWHERE`): a charge, a spore.
    Its counters are the permanent's own (`pctr:side:card:counter`)."""
    if not isinstance(node, Mapping) or node.get("kind") not in {"putCounters", "removeCounters"}:
        return None
    on = node.get("permanent") or node.get("object") or {}
    counter = str(node.get("counter") or "")
    if not isinstance(on, Mapping) or on.get("kind") != "self" or not counter or counter in OWN_COUNTERS_ELSEWHERE:
        return None
    return counter


def _counters_put_before(rules: Any, path: str) -> dict[str, float]:
    """The counters an ability has put on its own permanent when the effect at `path` happens (CR 608.2c, in the order
    written): "put a burden counter on it, then draw a card for each burden counter on it" counts the new one."""
    at = re.match(r"rules\[(\d+)\]\.effects\[(\d+)\]", path)
    if at is None or not isinstance(rules, Sequence) or int(at.group(1)) >= len(rules) or not isinstance(rules[int(at.group(1))], Mapping):
        return {}
    out: dict[str, float] = {}
    for effect in (rules[int(at.group(1))].get("effects") or [])[:int(at.group(2))]:
        counter = _own_counter(effect)
        if counter is not None and effect["kind"] == "putCounters" and (effect.get("count") or {}).get("kind") == "integer":
            out[counter] = out.get(counter, 0.0) + _number(effect["count"].get("value"))
    return out


def _mana_value(definition: Mapping[str, Any]) -> float:
    """A card's mana value off the stack (CR 202.3): X is 0, a hybrid or Phyrexian symbol counts in full."""
    given = definition.get("manaValue")
    if isinstance(given, int | float) and not isinstance(given, bool):
        return float(given)
    total = 0.0
    for symbol in re.findall(r"\{([^}]+)\}", str(definition.get("manaCost") or "").split("//")[0]):
        parts = symbol.split("/")
        total += max((float(p) for p in parts if p.isdigit()), default=0.0 if symbol in {"X", "Y", "Z"} else 1.0)
    return total


def _node_at(root: Any, path: str) -> Any:
    """The IR node at a provenance path (`rules[1].effects[0]`), or None."""
    node: Any = {"rules": root}
    for name, index in re.findall(r"([A-Za-z_]+)(?:\[(\d+)\])?", path):
        node = node.get(name) if isinstance(node, Mapping) else None
        if index:
            node = node[int(index)] if isinstance(node, list) and int(index) < len(node) else None
        if node is None:
            return None
    return node


EVENT_AMOUNTS = {"lifeGained": "lifeGainedAmount", "combatDamageToPlayer": "damageAmount"}
"""The value an event gives its triggers ("that much"), by the decision id they read it from."""

OWN_REMOVALS = frozenset({"destroyPermanent", "exilePermanent", "returnToOwnersHand", "modifyPowerToughness"})


def _target_decision(definition: Mapping[str, Any], path: str, *keys: str) -> Mapping[str, Any] | None:
    """The target decision of the effect at `path` (its `keys` name a chosen target), declared
    by the effect's rule or by another rule of the card."""
    effect = _node_at(definition.get("rules"), path)
    if not isinstance(effect, Mapping):
        return None
    aimed = next((effect.get(k) for k in keys if isinstance(effect.get(k), Mapping)), None) or {}
    rule = _node_at(definition.get("rules"), path.split(".", 1)[0])
    if aimed.get("kind") == "decisionResult" and isinstance(rule, Mapping):
        # chosen as the effect resolves: the `choosePermanents` it names
        from .cast_profile import _walk

        return next((e for e in _walk(rule.get("effects")) if e.get("kind") == "choosePermanents"
                     and e.get("id") == aimed.get("decisionId")), None)
    if aimed.get("kind") not in {"chosenTarget", "chosenTargets"}:
        return None
    for rules in ([rule], definition.get("rules") or []):
        for candidate_rule in rules:
            decisions = ((candidate_rule or {}).get("declaration") or {}).get("decisions") or [] \
                if isinstance(candidate_rule, Mapping) else []
            for decision in decisions:
                if isinstance(decision, Mapping) and decision.get("id") == aimed.get("id"):
                    return decision
    return None


def _shrink(definition: Mapping[str, Any], path: str) -> float | None:
    """X of a -X/-X (a fixed negative toughness change) on a chosen target creature at `path`."""
    effect = _node_at(definition.get("rules"), path)
    if not isinstance(effect, Mapping) or effect.get("kind") != "modifyPowerToughness" or \
            (effect.get("object") or {}).get("kind") != "chosenTarget":
        return None
    toughness = effect.get("toughness") or {}
    value = toughness.get("value") if isinstance(toughness, Mapping) and toughness.get("kind") == "integer" else None
    return float(-value) if isinstance(value, int) and value < 0 else None


def _kind_matches(definition: Mapping[str, Any], keywords: Iterable[str], where: Any,
                  matches: Callable[[Mapping[str, Any], Any], bool]) -> bool:
    """A filter on a creature kind: its `hasKeyword` tests read on the kind's keywords (granted
    ones included), the rest on its card."""
    if not isinstance(where, Mapping):
        return True
    if not _is_type(definition, "Creature"):
        # a land or an artifact that became a creature, still what it was
        definition = {**definition, "typeLine": f"Creature {definition.get('typeLine') or ''}"}
    kind = where.get("kind")
    if kind == "hasKeyword":
        return str(where.get("value")) in set(keywords)
    if kind == "not":
        return not _kind_matches(definition, keywords, where.get("operand"), matches)
    if kind in {"and", "or"}:
        tests = (_kind_matches(definition, keywords, operand, matches) for operand in where.get("operands") or [])
        return all(tests) if kind == "and" else any(tests)
    return matches(definition, where)


def _target_pump(definition: Mapping[str, Any], path: str) -> tuple[float, float] | None:
    """+X/+Y (fixed, toughness not lowered) on a chosen target creature at `path`."""
    effect = _node_at(definition.get("rules"), path)
    if not isinstance(effect, Mapping) or effect.get("kind") != "modifyPowerToughness" or \
            (effect.get("object") or {}).get("kind") != "chosenTarget":
        return None
    values = [effect.get(key) or {} for key in ("power", "toughness")]
    if any(not isinstance(v, Mapping) or v.get("kind") != "integer" or not isinstance(v.get("value"), int)
           for v in values):
        return None
    power, toughness = (float(v["value"]) for v in values)
    return (power, toughness) if toughness >= 0 else None


def _target_controllers(definition: Mapping[str, Any], path: str) -> set[str]:
    """Whose permanents the target of the effect at `path` may be: {"foe", "own"} unless its
    candidates name a controller; the opponent's when the target is not read."""
    decision = _target_decision(definition, path, "permanent", "object", "recipient")
    if decision is None:
        return {"foe"}
    controller = (decision.get("candidates") or {}).get("controller")
    if not isinstance(controller, Mapping):
        # "target creature you own": read as one its owner controls (one of mine another player
        # took control of is not a target of it here)
        return {"own"} if (decision.get("candidates") or {}).get("ownership") == "owned" else {"foe", "own"}
    if controller.get("kind") in {"opponentsOf", "opponent"}:
        return {"foe"}
    if controller.get("kind") in {"you", "controllerOf"} and \
            (controller.get("object") or {"kind": "self"}).get("kind") == "self":
        return {"own"}
    return {"foe", "own"}


class Flicker(NamedTuple):
    """What becomes of a target exiled by an effect that also returns it (`_flicker`)."""

    step: str | None
    """The Engine's name of the step it returns at ("at the beginning of the next end step"); None:
    it returns as the same effect goes on."""
    owner: bool
    """Whether it returns under its owner's control (else under the control of the effect's)."""
    counters: float
    """The +1/+1 counters it returns with."""
    source_counters: float
    """The +1/+1 counters the source gets if it returned under the source's controller's control."""
    read: tuple[int, ...]
    """The effects read here (`id` of each), for the graph's edges of them not to be read again."""


def _flicker(definition: Mapping[str, Any], path: str) -> Flicker | None:
    """The `exilePermanent` at `path` whose bound object a later effect beside it puts back onto
    the battlefield (a flicker): at once, or in a delayed trigger of the next step it names
    (`installDelayedStepTrigger`, CR 603.7), at any depth of the effects after it (an optional
    part, "if a permanent was exiled this way"). None for an exile nothing here returns."""
    from .cast_profile import _walk

    rules = definition.get("rules")
    exile = _node_at(rules, path)
    siblings = _node_at(rules, path.rsplit("[", 1)[0]) if "[" in path else None
    if not isinstance(exile, Mapping) or exile.get("kind") != "exilePermanent" or not exile.get("bind") or \
            not isinstance(siblings, list):
        return None

    def back(node: Any, step: str | None, beside: Any) -> Flicker | None:
        if not isinstance(node, Mapping):
            return None
        to, cards = node.get("to") or {}, node.get("cards") or {}
        if node.get("kind") == "moveCards" and to.get("kind") == "battlefield" and \
                cards.get("kind") == "boundObjects" and cards.get("binding") == exile.get("bind"):
            plus = sum(_number((c.get("count") or {}).get("value")) for c in to.get("enterWithCounters") or []
                       if isinstance(c, Mapping) and c.get("counter") == "+1/+1")
            read, mine = [id(node)], 0.0
            for later in beside if step is not None else []:
                # "if it entered under your control, put a +1/+1 counter on this"
                condition = later.get("condition") or {} if isinstance(later, Mapping) else {}
                sides = [condition.get("left") or {}, condition.get("right") or {}]
                if condition.get("kind") != "playersEqual" or not any(_controller_of_self(s) for s in sides) or \
                        not any((s.get("object") or {}).get("binding") == node.get("bind") for s in sides):
                    continue
                for put in _walk(later.get("then")):
                    if put.get("kind") == "putCounters" and put.get("counter") == "+1/+1" and \
                            (put.get("permanent") or {}).get("kind") == "self":
                        mine += _number((put.get("count") or {}).get("value"))
                        read.append(id(put))
            return Flicker(step, not _controller_of_self(to.get("player")), plus, mine, tuple(read))
        inner = str(node.get("step")) if node.get("kind") == "installDelayedStepTrigger" else step
        for key in ("then", "effects"):
            children = node.get(key)
            for child in children if isinstance(children, list) else []:
                if (found := back(child, inner, children)) is not None:
                    return found
        return None

    after = next(i for i, node in enumerate(siblings) if node is exile) + 1
    return next((found for node in siblings[after:] if (found := back(node, None, siblings)) is not None), None)


def _read_in_flicker(definition: Mapping[str, Any], path: str) -> bool:
    """Whether the effect at `path` is part of a flicker read on the exile it follows (`_flicker`)."""
    node = _node_at(definition.get("rules"), path)
    head = path.split(".", 1)[0]
    return isinstance(node, Mapping) and any(
        effect.get("kind") == "exilePermanent" and (found := _flicker(definition, at)) is not None and id(node) in found.read
        for at, effect in _effect_paths(_node_at(definition.get("rules"), head), head))


def _effect_paths(node: Any, path: str) -> Iterator[tuple[str, Mapping[str, Any]]]:
    """Every mapping with a `kind` in an IR node, with its provenance path (`rules[0].effects[1]`)."""
    if isinstance(node, Mapping):
        if node.get("kind"):
            yield path, node
        for key, value in node.items():
            yield from _effect_paths(value, f"{path}.{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _effect_paths(value, f"{path}[{i}]")


def _controller_of_self(player: Any) -> bool:
    """`player` is the controller of the ability's own source."""
    return isinstance(player, Mapping) and player.get("kind") == "controllerOf" and \
        (player.get("object") or {}).get("kind") == "self"


def _selection_mode(rules: Any, path: str) -> tuple[str, str] | None:
    """The (decision, mode) of the `selectionContains` conditional whose branch holds the effect
    at `path` (`rules[i].effects[j]...`), else None."""
    head = re.match(r"rules\[\d+\]\.effects\[\d+\]", path)
    node = _node_at(rules, head.group(0)) if head else None
    condition = (node.get("condition") or {}) if isinstance(node, Mapping) else {}
    if node is None or node.get("kind") != "conditional" or condition.get("kind") != "selectionContains" or \
            "value" not in condition:
        return None
    return str((condition.get("selection") or {}).get("decisionId")), str(condition["value"])


def _modal_effects(effects: Any) -> Iterator[tuple[Mapping[str, Any], tuple[str, str] | None]]:
    """A rule's top-level effects, and those in the `then` of a conditional on a chosen mode (a
    `selectionContains`), each with the (decision, mode) it needs (None at the top)."""
    for effect in effects or []:
        if not isinstance(effect, Mapping):
            continue
        condition = effect.get("condition") or {}
        if effect.get("kind") == "conditional" and condition.get("kind") == "selectionContains" and \
                "value" in condition:
            selection = (str((condition.get("selection") or {}).get("decisionId")), str(condition["value"]))
            yield from ((e, selection) for e in effect.get("then") or [] if isinstance(e, Mapping))
        else:
            yield effect, None


def _x_in_costs(rule: Mapping[str, Any]) -> int:
    """How many {X} an activated ability's mana costs hold."""
    return sum(str(c.get("manaCost") or "").count("{X}") for c in rule.get("costs") or []
               if isinstance(c, Mapping) and c.get("kind") == "payMana")


OPTIONAL_EFFECTS = frozenset({"optionalPayCostPerformEffects", "optionalAction"})


def _walk_effects(node: Any) -> Iterator[Mapping[str, Any]]:
    """Every mapping with a `kind` in a rule, at any depth (effects inside conditionals, choices)."""
    if isinstance(node, Mapping):
        if node.get("kind"):
            yield node
        for value in node.values():
            yield from _walk_effects(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk_effects(value)


def _threshold_guards(place: str, op: Any, n: float) -> tuple[list[Guard], list[Guard]] | None:
    """Guards for "the count in `place` `op` n" (`<=`, `<`, `>=`, `>` on whole numbers) holding
    and not holding; None for another operator."""
    bounds = {"<=": (("<=", n), (">=", n + 1)), "<": (("<=", n - 1), (">=", n)),
              ">=": ((">=", n), ("<=", n - 1)), ">": ((">=", n + 1), ("<=", n))}.get(str(op))
    if bounds is None:
        return None
    (hold_op, hold), (fail_op, fail) = bounds
    return [Guard(place, hold_op, const(hold))], [Guard(place, fail_op, const(fail))]


def _creature_count_guards(condition: Any, side: str) -> tuple[list[Guard], list[Guard]] | None:
    """Guards for a condition comparing the creatures a player controls with a number ("if
    your opponents control no creatures": `countPermanentsControlledByOpponents` of creatures)
    holding and not holding, on the player's `creatures` count; None for another condition."""
    from .graph import other

    if not isinstance(condition, Mapping) or condition.get("kind") != "compare":
        return None
    left, right, op = condition.get("left") or {}, condition.get("right") or {}, condition.get("operator")
    where = left.get("where") or {}
    player = (left.get("player") or {}).get("kind")
    if left.get("kind") != "countPermanentsControlledByOpponents" or player not in {"controllerOf", "you"} or \
            where != {"kind": "cardTypeContains", "value": "Creature"} or right.get("kind") != "integer":
        return None
    return _threshold_guards(f"creatures:{other(side)}", op, _number(right.get("value")))


def _turns_over(rule: Mapping[str, Any]) -> str | None:
    """How an ability turns its own permanent to its other face, whatever else holds: "returns" (exiled, then put back
    transformed: a new permanent) or "transforms" (the same permanent); None when it does not, or only under a condition."""
    effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]
    effects += [inner for e in effects if e.get("kind") == "optionalEffects" for inner in e.get("effects") or [] if isinstance(inner, Mapping)]
    exiled = {str(e.get("bind")) for e in effects if e.get("kind") == "moveCards" and (e.get("cards") or {}).get("kind") == "self"
              and (e.get("to") or {}).get("kind") == "exile"}
    for effect in effects:
        to, cards = effect.get("to") or {}, effect.get("cards") or {}
        if effect.get("kind") == "moveCards" and (to.get("faceChange") or {}).get("kind") == "transformFace" and \
                to.get("kind") == "battlefield" and cards.get("binding") in exiled:
            return "returns"
        if effect.get("kind") == "transformPermanent" and (effect.get("object") or {}).get("kind") == "self":
            return "transforms"
    return None


def _moves_itself(rule: Mapping[str, Any]) -> str | None:
    """Where a triggered ability of a card in a graveyard puts that card ("return this card from your graveyard to the
    battlefield", "exile this card"): "battlefield" or "exile"; None when it does not move it."""
    arrival = _arrival(rule.get("event"))
    if rule.get("triggerZone") != "graveyard" and not (arrival is not None and arrival["self"]):
        return None
    for effect in _walk_effects(rule.get("effects")):
        cards = effect.get("cards") or {}
        cards = cards.get("object") or {} if cards.get("kind") == "referencedObject" else cards
        to = (effect.get("to") or {}).get("kind")
        if effect.get("kind") == "moveCards" and cards.get("kind") == "self" and to in {"battlefield", "exile"}:
            return str(to)
    return None


def _arrival(event: Any) -> dict[str, Any] | None:
    """"Whenever one or more lands are put into your graveyard from anywhere", "when this is put into a graveyard from your
    library": {"self", "owner" (the player's kind), "where", "from", "once" (one or more at a time)}; None for another event."""
    if not isinstance(event, Mapping) or event.get("kind") != "eventPattern" or event.get("lemma") != "move" or \
            event.get("to") != "graveyard" or event.get("counterpart"):
        return None
    moved = (event.get("subject") or {}).get("object") or {}
    if moved.get("kind") not in {"self", "cards"}:
        return None
    return {"self": moved["kind"] == "self", "owner": (moved.get("owner") or {}).get("kind"), "where": moved.get("where"),
            "from": event.get("from"), "once": event.get("aggregation") == "oneOrMore"}


def _imprint(rule: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The filter of the card of my hand this permanent may exile with it as it enters ("imprint": Chrome Mox), {} for
    any card; None for another ability."""
    asked = (rule.get("effects") or [None])[0]
    if len(rule.get("effects") or []) != 1 or not isinstance(asked, Mapping) or asked.get("kind") != "optionalEffects":
        return None
    done = [e for e in asked.get("effects") or [] if isinstance(e, Mapping)]
    if [e.get("kind") for e in done] != ["chooseCards", "moveCards"] or not done[1].get("linkToSource") or \
            (done[1].get("to") or {}).get("kind") != "exile" or (done[1].get("cards") or {}).get("decisionId") != done[0].get("id"):
        return None
    source, count = done[0].get("from") or {}, done[0].get("count") or {}
    ones = [o for o in (count.get("operands") or [count]) if isinstance(o, Mapping) and o.get("kind") == "integer" and o.get("value") == 1]
    zone = source.get("zone") or {}
    if not ones or source.get("kind") != "cardsInZone" or zone.get("kind") != "hand" or not _controller_of_self(zone.get("player")):
        return None
    return source.get("where") or {}


def _own_entry(definition: Mapping[str, Any]) -> tuple[str, Any] | None:
    """What a permanent that may enter tapped asks: ("life", N), "you may pay N life; if you don't, it enters tapped";
    ("tapped if", condition), "it enters tapped unless ..."; None when it asks nothing, or always enters tapped."""
    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("kind") != "replacementEffect" or \
                (rule.get("event") or {}).get("kind") != "wouldEnterBattlefield" or \
                ((rule.get("event") or {}).get("object") or {}).get("kind") != "self":
            continue
        done = [e for e in rule.get("replacement") or [] if isinstance(e, Mapping)]
        if len(done) != 1:
            continue
        condition, state = rule.get("condition"), done[0]
        if state.get("kind") == "conditional" and len(state.get("then") or []) == 1 and not state.get("else") and condition is None:
            condition, state = state.get("condition"), state["then"][0]
        if state.get("kind") != "setEnteringState" or not state.get("tapped") or not isinstance(condition, Mapping):
            continue
        asked = next((d for d in rule.get("decisions") or [] if isinstance(d, Mapping) and d.get("kind") == "chooseWhetherToPay"), None)
        if asked is None:
            return "tapped if", condition
        cost, unpaid = asked.get("cost") or {}, condition.get("operand") or {}
        if condition.get("kind") == "not" and unpaid.get("kind") == "costWasPaid" and unpaid.get("decisionId") == asked.get("id") and \
                cost.get("kind") == "payLife" and (cost.get("amount") or {}).get("kind") == "integer":
            return "life", _number(cost["amount"].get("value"))
    return None


def _searches(rule: Mapping[str, Any], side: str, foe: str) -> list[str]:
    """The players whose search of a library (`recordLibrarySearch`) an ability of `side`'s makes: its
    controller, each player, or the controller of what it targets (read as the opponent: the choice
    to search is theirs, taken as made)."""
    found: set[str] = set()

    def visit(node: Any, bound: Mapping[str, Any]) -> None:
        if isinstance(node, list):
            for item in node:
                visit(item, bound)
        if not isinstance(node, Mapping):
            return
        if node.get("kind") == "forEachPlayer":
            bound = {**bound, str(node.get("bind")): node.get("players")}
        if node.get("kind") == "recordLibrarySearch":
            who = bound.get(str((node.get("performer") or {}).get("id"))) or node.get("player") or {}
            if who.get("kind") in {"eachPlayer", "chosenTargets"}:
                found.update((side, foe))
            elif who.get("kind") in {"opponentsOf", "boundValue", "chosenTarget"} or \
                    (who.get("object") or {"kind": "self"}).get("kind") != "self":
                found.add(foe)
            else:
                found.add(side)
        for value in node.values():
            visit(value, bound)

    visit(rule.get("effects"), {})
    return sorted(found)


def _event_cost(condition: Any, foe: str) -> tuple[str, float] | None:
    """What an alternative cost asks of this turn ("if an opponent searched their library this turn",
    "if an opponent cast three or more spells this turn"): the place that counts it and how many,
    None for a condition the net does not read."""
    if not isinstance(condition, Mapping) or condition.get("kind") != "compare" or condition.get("operator") != ">=":
        return None
    left, right = condition.get("left") or {}, condition.get("right") or {}
    place = {"librarySearched": "searched", "spellCast": "storm"}.get(str(left.get("event")))
    if left.get("kind") != "countEventsThisTurn" or place is None or left.get("where") or \
            (left.get("player") or {}).get("kind") != "opponentsOf" or right.get("kind") != "integer":
        return None
    return f"{place}:{foe}", float(right["value"])


def _distinct_lands(condition: Any) -> float | None:
    """"If you control seven or more lands with different names": how many, None for another condition."""
    if not isinstance(condition, Mapping) or condition.get("kind") != "compare" or condition.get("operator") != ">=":
        return None
    left, right = condition.get("left") or {}, condition.get("right") or {}
    if left.get("kind") != "countDistinctPermanentNames" or right.get("kind") != "integer" or \
            (left.get("player") or {}).get("kind") != "controllerOf" or \
            (left.get("where") or {}) != {"kind": "cardTypeContains", "value": "Land"}:
        return None
    return float(right["value"])


def _events_this_turn(condition: Mapping[str, Any], side: str) -> tuple[str, float] | None:
    """A condition `count of <event> this turn >= n` the net counts (attacks declared by the
    controller: `attacked:side`); None for any other."""
    if condition.get("kind") != "compare" or condition.get("operator") not in {">=", ">"}:
        return None
    left, right = condition.get("left") or {}, condition.get("right") or {}
    if left.get("kind") == "countDistinctPermanentNames" and (names := _distinct_lands(condition)) is not None:
        return f"landNames:{side}", names
    if left.get("kind") == "countEventsThisTurn" and left.get("event") == "cardEnteredExile" and \
            not left.get("where") and not left.get("player") and right.get("kind") == "integer":
        # cards put into exile this turn, whoever owns them (`exiles_counted`)
        return "exiledThisTurn", _number(right.get("value")) + (1 if condition.get("operator") == ">" else 0)
    if left.get("kind") != "countEventsThisTurn" or right.get("kind") != "integer":
        return None
    if left.get("where") or (left.get("player") or {}).get("kind") not in {"controllerOf", "you"}:
        return None
    least = _number(right.get("value")) + (1 if condition.get("operator") == ">" else 0)
    if left.get("event") in {"attackerDeclared", "attackDeclared"}:
        return f"attacked:{side}", least
    if left.get("event") == "permanentLeftBattlefield":
        # revolt: a permanent of the controller's left the battlefield this turn (`leftThisTurn`)
        return f"leftThisTurn:{side}", least
    return None


def _number(value: Any) -> float:
    """A count from an observation field: a number, a numeric string, or a mapping holding one
    (`count`, `amount`, `value`); anything else is 0."""
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return 0.0
    if isinstance(value, Mapping):
        for key in ("count", "amount", "value"):
            if key in value:
                return _number(value[key])
    return 0.0


def _mentions_x(value: Any) -> bool:
    """A quantity that is (or holds) the X chosen as the spell is cast: a `decisionResult` of
    the `xValue` decision."""
    if isinstance(value, Mapping):
        if value.get("kind") == "decisionResult" and value.get("decisionId") == "xValue":
            return True
        return any(_mentions_x(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_mentions_x(v) for v in value)
    return False


def _x_entering(definition: Mapping[str, Any], most: int = 10) -> list[dict[str, Any]]:
    """The entering options of a creature whose counters count the X paid (`entering_options`
    with more than one X, `most` at the highest), else none."""
    from .cast_profile import entering_options

    if not _is_type(definition, "Creature") or "{X}" not in str(definition.get("manaCost") or ""):
        return []
    options = entering_options(definition, most)
    return options if len({o["x"] for o in options}) > 1 else []


def _token_key(token: Any) -> str:
    import json

    return json.dumps(token, sort_keys=True, default=str)

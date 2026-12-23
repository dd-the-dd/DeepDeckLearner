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

from .performers import with_performers
from .petri_kinds import (
    BLOCKS_ONLY_FLYERS,
    COMBAT_KEYWORDS,
    DESTROYS_DAMAGED,
    GRANTED,
    _protection_choices,
)
from .petri_net import Expr, Guard, const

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


def _definition(card: Mapping[str, Any]) -> Mapping[str, Any]:
    definition = card.get("definition", card)
    return definition if isinstance(definition, Mapping) else card


def _main_deck(deck: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    out: list[Mapping[str, Any]] = []
    for card in deck:
        if card.get("isSideboard") or str(card.get("section", "main")) in {"sideboard", "considering"}:
            continue
        definition = with_performers(_definition(card))
        out += [definition] * max(1, int(card.get("quantity") or 1)) if "quantity" in card else [definition]
    return out


def _power(definition: Mapping[str, Any]) -> float:
    power = str(definition.get("power") or "")
    return float(power) if power.lstrip("-").isdigit() else 0.0


COLOR_LETTERS = {"White": "W", "Blue": "U", "Black": "B", "Red": "R", "Green": "G"}


def _mana_added(rule: Mapping[str, Any]) -> list[tuple[str | None, Counter[str]]]:
    """The mana an ability's effects add, one entry per colour choice of a single "any colour"
    unit (with that colour), fixed units added up; none when it adds no mana. Mana whose type is
    not read (a colour of my commander, a type my lands make) is `UNKNOWN_MANA`, not colourless."""
    from .cast_profile import UNKNOWN_MANA, _mana_units, _walk

    units: list[str] = []
    for node in _walk(rule.get("effects")):
        if node.get("kind") == "addMana":
            mana = node.get("mana")
            picks = [_mana_units(o) for o in mana.get("options") or []] \
                if isinstance(mana, Mapping) and mana.get("kind") == "chooseOne" else []
            if picks and all(len(p) == 1 and len(p[0]) == 1 for p in picks):
                units.append("".join(dict.fromkeys(p[0] for p in picks)))  # one of these colours
            else:
                units += _mana_units(mana) or [UNKNOWN_MANA]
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


def _pool_arcs(side: str, units: Mapping[str, int]) -> list[tuple[str, Expr]]:
    """The arcs that add `units` of mana (`_mana_added`) to a side's pool: each type's place and the
    pool's total. Mana of an unknown type adds to the total only: it pays generic costs."""
    from .cast_profile import UNKNOWN_MANA

    return [*((f"mana:{side}:{c}", const(n)) for c, n in units.items() if c != UNKNOWN_MANA),
            (f"mana:{side}", const(sum(units.values())))]


def exile_permission(rule: Any) -> bool | None:
    """Whether a rule exiles a permanent until its source leaves the battlefield and lets its
    controller cast that card while it stays in exile, at its normal timing and for its normal costs:
    True when mana of any type may be spent, False when not. None for any other rule."""
    effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)] if isinstance(rule, Mapping) else []
    exiled = {e.get("bind") for e in effects if e.get("kind") == "exilePermanent" and e.get("bind")
              and (e.get("until") or {}).get("kind") == "sourceLeavesBattlefield"}
    for effect in effects:
        action = effect.get("action") or {}
        card = action.get("card") or {}
        if effect.get("kind") == "grantPermission" and action.get("kind") == "cast" and \
                exiled & {v for v in card.values() if isinstance(v, str)} and \
                action.get("normalCostsApply") is True and action.get("normalTimingApplies") is True and \
                (effect.get("duration") or {}).get("kind") == "whileInExile" and \
                (effect.get("player") or {}).get("kind") == "controllerOf":
            return action.get("spendManaAsAnyType") is True
    return None


def _any_type(mana_cost: Any) -> str:
    """A mana cost paid with mana of any type: its coloured symbols as generic mana, its X kept."""
    from .cast_profile import parse_cost

    return "{X}" * str(mana_cost or "").count("{X}") + f"{{{parse_cost(mana_cost)['total']}}}"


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
                   and (e.get("object") or {}).get("kind") == "self"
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


GRAVEYARD_CASTS = {"flashback": "exile", "escape": "exile", "jumpStart": "exile", "retrace": "graveyard",
                   "graveyardCastWithDiscard": "graveyard"}
"""Keywords that cast a card from its owner's graveyard, and where the spell goes after."""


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
    """An instant or sorcery with X in its mana cost whose effects use the X paid."""
    return (_is_type(definition, "Instant") or _is_type(definition, "Sorcery")) and \
        "{X}" in str(definition.get("manaCost") or "") and \
        any(_mentions_x(r.get("effects")) for r in definition.get("rules") or []
            if isinstance(r, Mapping) and r.get("kind") == "spellAbility")


def _kicker_branch(definition: Mapping[str, Any], path: str) -> str | None:
    """The branch ("then" or "else") of an "if this spell was kicked" conditional the effect at
    `path` is in, or None."""
    parts = path.split(".")
    for depth in range(1, len(parts)):
        node = _node_at(definition.get("rules"), ".".join(parts[:depth]))
        if isinstance(node, Mapping) and node.get("kind") in {"conditional", "conditionalEffect"} and \
                (node.get("condition") or {}).get("kind") == "wasKicked":
            for branch in ("then", "else"):
                if parts[depth].startswith(branch):
                    return branch
    return None


def _kicker(definition: Mapping[str, Any]) -> tuple[str, bool, Any] | None:
    """A kicker the net pays (CR 702.33a): (its mana, whether it sacrifices a permanent, that
    permanent's filter). None: no kicker, a multikicker, or a cost of another kind (a discard, two
    sacrifices)."""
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


EVENT_AMOUNTS = {"lifeGained": "lifeGainedAmount"}
"""The value a player event gives its triggers ("that much"), by the decision id they read it from."""

OWN_REMOVALS = frozenset({"destroyPermanent", "exilePermanent", "returnToOwnersHand", "modifyPowerToughness"})


class GainedExtras(NamedTuple):
    """What a move that gains control of a target also does to that creature."""

    untaps: bool
    haste: bool
    counters: float
    """The +1/+1 counters it puts on it."""
    complete: bool
    """Every effect on that target is one of these: the whole effect on a creature its controller
    already has is known."""


def _gained_extras(definition: Mapping[str, Any], path: str) -> GainedExtras | None:
    """The other effects, on the same target, of the `gainControlPermanent` at `path`: untap it,
    haste, +1/+1 counters. A spell's rules that name the same target decision share its one
    target (the Engine asks for it once), so the counters of another paragraph of the spell go on
    it too. None when the effect's target is not one chosen as the move is made."""
    effect = _node_at(definition.get("rules"), path)
    rule = _node_at(definition.get("rules"), path.split(".", 1)[0])
    if not isinstance(effect, Mapping) or not isinstance(rule, Mapping):
        return None
    aimed = effect.get("permanent") or {}
    if effect.get("kind") != "gainControlPermanent" or aimed.get("kind") != "chosenTarget" or \
            effect not in (rule.get("effects") or []):
        return None
    from .cast_profile import _walk

    rules = [r for r in definition.get("rules") or [] if isinstance(r, Mapping) and r.get("kind") == "spellAbility"] \
        if rule.get("kind") == "spellAbility" else [rule]
    untaps = haste = False
    counters, complete = 0.0, True
    for one in (e for r in rules for e in r.get("effects") or [] if isinstance(e, Mapping)):
        target = one.get("permanent") or one.get("object") or {}
        count = one.get("count") or {}
        on_it = isinstance(target, Mapping) and target.get("id") == aimed.get("id") and \
            target.get("kind") in {"chosenTarget", "chosenTargets"}
        if one is effect:
            continue
        if on_it and one.get("kind") == "untapPermanent":
            untaps = True
        elif on_it and one.get("kind") == "grantKeyword" and one.get("keyword") == "haste":
            haste = True
        elif on_it and one.get("kind") == "putCounters" and one.get("counter") == "+1/+1" and \
                isinstance(count, Mapping) and count.get("kind") == "integer":
            counters += _number(count.get("value"))
        elif any(isinstance(node, Mapping) and node.get("id") == aimed.get("id")
                 and node.get("kind") in {"chosenTarget", "chosenTargets"} for node in _walk(one)):
            complete = False  # another effect on it (a sacrifice later, another keyword)
    return GainedExtras(untaps, haste, counters, complete)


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
    return _declared_target(definition, rule, aimed.get("id"))


def _declared_target(definition: Mapping[str, Any], rule: Any, target: Any) -> Mapping[str, Any] | None:
    """The target decision `target` (its id), declared by `rule` or by another rule of the card."""
    for rules in ([rule], definition.get("rules") or []):
        for candidate_rule in rules:
            decisions = ((candidate_rule or {}).get("declaration") or {}).get("decisions") or [] \
                if isinstance(candidate_rule, Mapping) else []
            for decision in decisions:
                if isinstance(decision, Mapping) and decision.get("id") == target:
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
    return {"foe"} if decision is None else _candidate_controllers(decision)


def _candidate_controllers(decision: Mapping[str, Any]) -> set[str]:
    """Whose permanents a target decision accepts, seen from its controller: {"foe", "own"}."""
    controller = (decision.get("candidates") or {}).get("controller")
    if not isinstance(controller, Mapping):
        return {"foe", "own"}
    if controller.get("kind") in {"opponentsOf", "opponent"}:
        return {"foe"}
    if controller.get("kind") in {"you", "controllerOf"} and \
            (controller.get("object") or {"kind": "self"}).get("kind") == "self":
        return {"own"}
    return {"foe", "own"}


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


def _events_this_turn(condition: Mapping[str, Any], side: str) -> tuple[str, float] | None:
    """A condition `count of <event> this turn >= n` the net counts (attacks declared by the
    controller: `attacked:side`); None for any other."""
    if condition.get("kind") != "compare" or condition.get("operator") not in {">=", ">"}:
        return None
    left, right = condition.get("left") or {}, condition.get("right") or {}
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


def _x_entering(definition: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The entering options of a creature whose counters count the X paid (`entering_options`
    with more than one X), else none."""
    from .cast_profile import entering_options

    if not _is_type(definition, "Creature") or "{X}" not in str(definition.get("manaCost") or ""):
        return []
    options = entering_options(definition)
    return options if len({o["x"] for o in options}) > 1 else []


def _token_key(token: Any) -> str:
    import json

    return json.dumps(token, sort_keys=True, default=str)

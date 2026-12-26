"""What one card can do to an opponent's plan, read from its Rule IR (never its name or its text).

`disruption(card)` gives a list of plain dicts, JSON-able and independent of any deck, so a database
can store them once per card. Each has a `kind`:

- `counter`, `discard`, `removal` (`how`: destroy, exile, bounce, damage, shrink, edict; `each` for a
  sweeper), `graveyard` (one exile of `count` cards or of the whole yard), `nameCard` (every copy of a
  card seen in a graveyard), `landDestruction`, `abilityCounter`: they act once;
- `yardLock` (cards no longer reach the graveyard), `yardEnter` / `yardCast` (cards can't come back from
  it), `uncast` (creatures must be cast), `activation`, `landType`, `spellLimit`, `castBan`, `tax`,
  `minimumCost`, `manaValueLock`, `enterTriggers`, `noUntap`, `untapLimit`, `cantAttack`, `hexproofPlayer`:
  they act for as long as the permanent stays.

`arc` says what it does to the net of the deck in front: `removes` tokens from a place (hand, graveyard,
battlefield, lands), `cancels` a transition on the stack, `disables` or `taxes` transitions while it stays.
`turn` is the first turn it can be used with one land a turn (0: from the opening hand, or free),
`cards` the extra cards it costs. `hits` reads a card filter against an object, and answers None for a
predicate it does not know: callers count that as "no", so an unknown filter never makes a threat.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

from ..deck_profile import cheapest_cost, is_land
from ..dependency import mana_value_lock
from ..effect_graph.cast_profile import (
    COLOR_NAMES,
    LAND_COLORS,
    card_colors,
    cast_profile,
    parse_cost,
)
from ..effect_graph.cuts import _decisions, _int, _keywords, _walk

CHOSEN_X = 2
"""The X an answer is cast with (a sweeper on X, Meltdown): enough for most pieces, two mana more."""
ONCE = ("counter", "discard", "removal", "graveyard", "nameCard", "landDestruction", "abilityCounter")
ARCS = {"counter": "cancels", "abilityCounter": "cancels", "tax": "taxes", "minimumCost": "taxes", "untapLimit": "taxes",
        "noUntap": "taxes", **{k: "removes" for k in ("discard", "removal", "graveyard", "nameCard", "landDestruction")}}
OPERATORS = {"<=": lambda a, b: a <= b, "<": lambda a, b: a < b, ">=": lambda a, b: a >= b,
             ">": lambda a, b: a > b, "==": lambda a, b: a == b}
REMOVES = {"destroyPermanent": "destroy", "exilePermanent": "exile", "dealDamage": "damage",
           "modifyPowerToughness": "shrink", "returnPermanentToOwnersHand": "bounce", "returnToOwnersHand": "bounce"}


# -- objects and filters ----------------------------------------------------------------------


def _object(name: str, type_line: str, colors: Iterable[str], power: Any, toughness: Any, value: float,
            keywords: Iterable[str], *, token: bool = False, uncounterable: bool = False) -> dict[str, Any]:
    head, _, tail = type_line.split("//")[0].partition("—")
    return {"name": name, "types": head.split(), "subtypes": tail.split(), "colors": sorted(set(colors)),
            "power": _int(power), "toughness": _int(toughness), "manaValue": value,
            "keywords": sorted(k for k in keywords if k), "token": token, "uncounterable": uncounterable}


def object_of(card: Mapping[str, Any]) -> dict[str, Any]:
    """The card as an object on the stack or in play."""
    rules = card.get("rules") or []
    keywords, uncounterable = _keywords(rules)
    cost = parse_cost(str(card.get("manaCost") or "").split("//")[0])
    out = _object(str(card.get("name")), str(card.get("typeLine") or ""), card_colors(card), card.get("power"),
                  card.get("toughness"), float(cost["total"]), keywords, uncounterable=uncounterable)
    for node in _walk(rules):  # it enters with its counters (a 0/0 with X counters, or a drawback)
        if node.get("kind") == "putEnteringCounters" and node.get("counter") in {"+1/+1", "-1/-1"}:
            sign = 1 if node["counter"] == "+1/+1" else -1
            for key in ("power", "toughness"):
                if out[key] is not None:
                    out[key] = max(0.0, out[key] + sign * (_int(node.get("count")) or 2.0))
    return out


def tokens_of(card: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The tokens a card makes, as objects in play."""
    out = []
    for node in _walk(card.get("rules") or []):
        token = node.get("token")
        if node.get("kind") != "createTokens" or not isinstance(token, Mapping):
            continue
        line = " ".join([*(token.get("supertypes") or []), *(token.get("types") or [])]) + " — " + " ".join(
            token.get("subtypes") or [])
        letters = [COLOR_NAMES.get(str(c), "") for c in token.get("colors") or []]
        out.append(_object(str(token.get("name") or "token"), line, [c for c in letters if c], token.get("power"),
                           token.get("toughness"), 0.0, [str(a.get("kind")) for a in token.get("abilities") or []
                                                         if isinstance(a, Mapping)], token=True))
    return out


def _number(value: Any, target: Mapping[str, Any], turn: int) -> float | None:
    if not isinstance(value, Mapping):
        return _int(value)
    kind = value.get("kind")
    known = {"manaValueOf": "manaValue", "powerOf": "power", "toughnessOf": "toughness"}
    if kind in known:
        found = target.get(known[kind])
        return None if found is None else float(found)
    if kind == "integer":
        return _int(value.get("value"))
    if kind in {"decisionResult", "colorsOfManaSpentToCastSource", "sourceCastXValue"}:
        return float(CHOSEN_X)
    if kind == "colorCountOf":
        return float(len(target["colors"]))
    if kind == "countPermanents" and (value.get("player") or {}).get("kind") == "castingPlayer":
        return float(turn)  # the lands its caster has
    if kind == "countCards" and (value.get("zone") or {}).get("kind") == "hand":
        return 1.0  # an emptied hand (Ensnaring Bridge)
    return None


def hits(where: Any, target: Mapping[str, Any], turn: int = 2) -> bool | None:
    """Does the filter accept this object? None when it holds a predicate this module does not read."""
    if not isinstance(where, Mapping) or not where:
        return True
    kind, value = where.get("kind"), str(where.get("value"))
    if kind in {"and", "or"}:
        found = [hits(w, target, turn) for w in where.get("operands") or []]
        stop = kind == "or"
        return stop if stop in found else None if None in found else not stop
    if kind == "not":
        inner = hits(where.get("operand"), target, turn)
        return None if inner is None else not inner
    if kind == "cardTypeContains":
        return value in target["types"]
    if kind == "typeLineContains":
        return value in target["types"] or value in target["subtypes"]
    if kind == "subtypeContains":
        return value in target["subtypes"]
    if kind == "colorContains":
        return COLOR_NAMES.get(value, value) in target["colors"]
    if kind in {"any", "isSpell", "isTapped", "isAttacking", "isBlocking"}:
        return True  # a creature that matters attacks sooner or later
    if kind == "isColorless":
        return not target["colors"]
    if kind == "isLegendary":
        return "Legendary" in target["types"]
    if kind == "isToken":
        return bool(target["token"])
    if kind in {"isActivatedAbility", "isTriggeredAbility"}:
        return False
    if kind == "compare" and str(where.get("operator")) in OPERATORS:
        left, right = _number(where.get("left"), target, turn), _number(where.get("right"), target, turn)
        return None if left is None or right is None else OPERATORS[str(where["operator"])](left, right)
    return None


def text_of(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str)


# -- when it can be used ----------------------------------------------------------------------


def _x_count(card: Mapping[str, Any]) -> int:
    return str(card.get("manaCost") or "").split("//")[0].count("{X}")


def cast_turns(card: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The ways to cast it: `turn` (its mana), `cards` spent besides it, and the `condition` of a free way."""
    if is_land(card):
        return [{"turn": 1, "cards": 0}]
    profile = cast_profile(card)
    alternatives = profile.get("alternativeCosts") or []
    delved = sum(profile["cost"]["pips"].values()) if profile.get("delve") else profile["cost"]["total"]
    extra = sum(1 for r in card.get("rules") or [] for c in (r.get("declaration") or {}).get("additionalCosts") or []
                if c.get("kind") in {"sacrificePermanent", "sacrificePermanents", "discardCard", "discardCards"})
    ways: list[dict[str, Any]] = [{"turn": max(1, delved + CHOSEN_X * _x_count(card)) if delved or _x_count(card) else 0,
                                   "cards": extra}]
    conditions = [(r.get("ability") or {}).get("condition") for r in card.get("rules") or []
                  if (r.get("ability") or {}).get("kind") == "alternativeCost"]
    for alternative, condition in zip(alternatives, conditions, strict=False):
        if alternative.get("unmapped"):
            continue
        ways.append({"turn": int(alternative["mana"]["total"]), "cards": extra + bool(alternative.get("exileFromHand")),
                     **({"condition": condition} if condition else {})})
    keywords, _ = _keywords(card.get("rules") or [])
    if "openingHandBattlefield" in keywords:
        ways.append({"turn": 0, "cards": 0, "openingHand": True})
    return ways


def _rule_ways(card: Mapping[str, Any], rule: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The ways and turns to use one rule: cast it, or play the card then pay the ability."""
    ways = cast_turns(card)
    kind = rule.get("kind")
    if kind == "activatedAbility":
        costs = [c for c in rule.get("costs") or [] if isinstance(c, Mapping)]
        mana = sum(int(parse_cost(c.get("manaCost"))["total"]) for c in costs if c.get("kind") == "payMana")
        if rule.get("activationZone") in {"hand", "graveyard"}:
            return [{"turn": mana, "cards": 0}]
        spent = sum(1 for c in costs if c.get("kind") in {"sacrificePermanent", "discardCard", "sacrificePermanents"}
                    and (c.get("permanent") or c.get("card") or {}).get("kind") != "self")
        if is_land(card):
            tapped = any(c.get("kind") == "tap" for c in costs)
            return [{"turn": max(1, mana + (1 if tapped and mana else 0)), "cards": spent}]
        sick = 1 if any(c.get("kind") == "tap" for c in costs) and "Creature" in str(card.get("typeLine")) else 0
        # Played one turn, used the next, or both the same turn when the mana is there.
        return [{**w, "turn": min(w["turn"] + mana, max(w["turn"] + 1, mana)) + sick if mana or sick else w["turn"],
                 "cards": w["cards"] + spent} for w in ways]
    if kind == "triggeredAbility":
        event = rule.get("event") or {}
        enters = any(e.get("kind") == "enterBattlefield" for e in event.get("events") or [event])
        if not enters and event.get("kind") not in {"spellCast"}:
            return [{**w, "turn": w["turn"] + 1} for w in ways]
    return ways


# -- reading a card ---------------------------------------------------------------------------


def _mine(player: Any) -> bool:
    return isinstance(player, Mapping) and player.get("kind") in {"controllerOf", "you"} and (
        (player.get("object") or {"kind": "self"}).get("kind") == "self")


def _against_others(objects: Any) -> bool:
    """A static on the opponents' objects or on everyone's, not only on its controller's."""
    if not isinstance(objects, Mapping):
        return True
    return objects.get("kind") != "self" and not _mine(objects.get("controller")) and not _mine(objects.get("player"))


def _guarded(node: Any, guards: tuple[tuple[str, Any], ...] = ()) -> Iterable[
        tuple[Mapping[str, Any], tuple[tuple[str, Any], ...]]]:
    """Every effect with the filters of the conditions it sits under: (chosen-target id, filter) pairs
    (Fatal Push: destroy it if its mana value is 2 or less; Hydroblast: counter it if it is red)."""
    if isinstance(node, list):
        for value in node:
            yield from _guarded(value, guards)
    if not isinstance(node, Mapping):
        return
    yield node, guards
    condition = node.get("condition") or {}
    subject = (condition.get("object") or {}) if condition.get("kind") == "objectMatchesFilter" else {}
    inner = (*guards, (str(subject.get("id")), condition.get("where"))) if subject.get("kind") == "chosenTarget" else guards
    for key, value in node.items():
        if key != "condition":
            yield from _guarded(value, inner if key == "then" else guards)


def _target_filter(ref: Any, decisions: Mapping[str, Any], guards: Iterable[tuple[str, Any]]) -> tuple[bool, Any]:
    """(a target the opponent can own, its filter with the conditions the effect sits under)."""
    if not isinstance(ref, Mapping) or ref.get("kind") not in {"chosenTarget", "chosenTargets"}:
        return False, None
    candidates = decisions.get(str(ref.get("id")))
    if (candidates or {}).get("kind") == "union":  # a player or a planeswalker: the permanent part
        candidates = next((c for c in candidates.get("sets") or [] if c.get("kind") == "permanents"), None)
    if candidates is None or _mine(candidates.get("controller")):
        return False, None
    parts = [w for w in [candidates.get("where"), *(w for key, w in guards if key == str(ref.get("id")))] if w]
    if candidates.get("kind") in {"players", "cards"}:
        return False, None
    return True, None if not parts else parts[0] if len(parts) == 1 else {"kind": "and", "operands": parts}


def _amount(effect: Mapping[str, Any], rule: Mapping[str, Any]) -> float | None:
    """The damage or the toughness taken; energy it makes itself counts, a creature's power does not."""
    value = effect.get("amount") if effect.get("kind") == "dealDamage" else effect.get("toughness")
    fixed = _int(value)
    if fixed is not None:
        return abs(fixed)
    if isinstance(value, Mapping) and "decisionResult" in text_of(value):
        return float(CHOSEN_X)
    energy = [_int(n.get("count")) for n in _walk(rule) if n.get("kind") == "addPlayerCounters"]
    if isinstance(value, Mapping) and value.get("kind") == "boundValue" and energy and energy[0]:
        return float(energy[0])
    return None


def _comes_back(rule: Mapping[str, Any]) -> bool:
    """The rule puts the exiled permanent back (a flicker), or puts a card in play: no removal."""
    return any(n.get("kind") == "moveCards" and (n.get("to") or {}).get("kind") == "battlefield"
               and (n.get("cards") or {}).get("kind") in {"boundObjects", "boundObject", "chosenTarget"}
               for n in _walk(rule.get("effects") or []))


def _yard_effects(rule: Mapping[str, Any], decisions: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Cards an effect takes out of an opponent's graveyard."""
    if rule.get("kind") not in {"spellAbility", "activatedAbility", "triggeredAbility"}:
        return []
    out: list[dict[str, Any]] = []
    targeted = {key: c for key, c in decisions.items() if isinstance(c, Mapping)
                and (c.get("zone") or {}).get("kind") in {"anyGraveyard", "graveyard"}
                and not _mine((c.get("zone") or {}).get("player"))}
    text = text_of(rule.get("effects"))
    theirs = any(n.get("kind") == "library" and n.get("player") and not _mine(n["player"]) for n in _walk(rule))
    if theirs and '"chooseCardName"' in text and '"library"' in text and '"hand"' in text and '"exile"' in text:
        where = next((n.get("where") for n in _walk(rule.get("effects")) if n.get("kind") == "chooseCardName"), None)
        return [{"kind": "nameCard", "where": where, "anywhere": True}]
    if targeted and "sharesCharacteristic" in text and '"library"' in text:
        where = next(iter(targeted.values())).get("where")
        return [{"kind": "nameCard", "where": where}]
    for node in _walk(rule.get("effects") or []):
        kind = node.get("kind")
        if kind not in {"moveCards", "exileTargetCards", "exileGraveyardCards"}:
            continue
        to = (node.get("to") or {}).get("kind", "exile")
        if to not in {"exile", "library"}:
            continue
        cards = node.get("cards") or {}
        zone = cards.get("zone") or {}
        if cards.get("kind") == "cardsInZone" and zone.get("kind") == "graveyard" and not zone.get("where"):
            others = not _mine(zone.get("player")) or (node.get("performer") or {}).get("kind") == "boundValue"
            if others:
                out.append({"kind": "graveyard", "count": None})
        elif cards.get("kind") in {"chosenTarget", "chosenTargets"} and str(cards.get("id")) in targeted:
            out.append({"kind": "graveyard", "count": 1, "where": targeted[str(cards["id"])].get("where")})
    return out


def _once(card: Mapping[str, Any], rule: Mapping[str, Any], shared: Mapping[str, Any]) -> list[dict[str, Any]]:
    decisions = {**shared, **_decisions(rule)}
    for node in _walk(rule.get("effects") or []):  # the targets of an ability it creates (Grist)
        for d in node.get("decisions") or []:
            if isinstance(d, Mapping) and d.get("candidates"):
                decisions.setdefault(str(d.get("id")), d["candidates"])
    out = _yard_effects(rule, decisions)
    returns = _comes_back(rule)
    storm = "storm" in _keywords(card.get("rules") or [])[0]
    drawn = out_of_hand = False
    for effect, guards in _guarded(rule.get("effects") or []):
        kind = effect.get("kind")
        if kind in {"counterSpell", "counterStackObject", "exileStackObjects"}:
            ref = effect.get("spell") or effect.get("object") or effect.get("objects")
            ok, where = _target_filter(ref, decisions, guards)
            if not ok:
                continue
            text = text_of(where)
            if "isActivatedAbility" in text or "isTriggeredAbility" in text:
                out.append({"kind": "abilityCounter", "activated": "isActivatedAbility" in text,
                            "triggered": "isTriggeredAbility" in text or "isActivatedAbility" not in text})
            candidates = decisions.get(str(ref.get("id"))) or {}
            if candidates.get("kind") == "spells" or "isSpell" in text:
                soft = (cast_profile(card).get("counterTax") if '"tryPayCost"' in text_of(rule) else None)
                # `many`: it answers a whole storm, not one of its copies.
                out.append({"kind": "counter", "where": where, **({"tax": soft} if soft else {}),
                            **({"many": True} if kind == "exileStackObjects" or storm else {})})
        elif kind in REMOVES and not returns:
            how = REMOVES[kind]
            ref = effect.get("permanent") or effect.get("object") or effect.get("recipient") or {}
            each = ref.get("kind") == "eachPermanent" and _against_others(ref)
            ok, where = (True, ref.get("where")) if each else _target_filter(ref, decisions, guards)
            amount = _amount(effect, rule) if how in {"damage", "shrink"} else None
            if not ok or how in {"damage", "shrink"} and not amount or how == "shrink" and "-" not in text_of(
                    effect.get("toughness")) and "subtract" not in text_of(effect.get("toughness")):
                continue
            found = {"kind": "removal", "how": how, "where": where, **({"amount": amount} if amount else {}),
                     **({"each": True} if each else {})}
            out.append(found)
            if how in {"destroy", "exile"} and not each and hits(where, {
                    "name": "", "types": ["Land"], "subtypes": [], "colors": [], "power": None, "toughness": None,
                    "manaValue": 0.0, "keywords": [], "token": False}):
                gives = any(n.get("kind") == "recordLibrarySearch" and not _mine(n.get("player")) for n in _walk(rule))
                out.append({"kind": "landDestruction", "where": where, **({"replaced": True} if gives else {})})
        elif kind == "sacrificePermanents" and not _mine(effect.get("player")):
            wheres = [(n.get("from") or n.get("candidates") or {}).get("where") for n in _walk(rule)
                      if n.get("kind") == "chooseCards" and '"eachPermanent"' in text_of(n.get("from"))]
            for where in wheres:
                if '"Creature"' in text_of(where):
                    out.append({"kind": "removal", "how": "edict", "where": where})
        elif kind == "revealHand" and not _mine(effect.get("player")):
            drawn = True
        elif kind in {"discardCards", "discardHand"} and not _mine(effect.get("player")) and not any(
                n.get("kind") in {"drawCards"} and not _mine(n.get("player")) for n in _walk(rule)):
            out_of_hand = True
    if out_of_hand or drawn and '"exile"' in text_of(rule.get("effects")):
        wheres = [n.get("where") or (n.get("candidates") or {}).get("where") for n in _walk(rule.get("effects") or [])
                  if n.get("kind") in {"chooseCards", "filterObjects"}]
        chosen = next((w for w in wheres if w), None)
        out.append({"kind": "discard", "where": chosen, "chosen": drawn})
    return out


def _static(card: Mapping[str, Any], rule: Mapping[str, Any]) -> list[dict[str, Any]]:
    if (rule.get("activeWhile") or {}).get("zone", {}).get("kind") not in {None, "battlefield"}:
        return []
    out: list[dict[str, Any]] = []
    for m in rule.get("modifiers") or []:
        kind, where, objects = m.get("kind"), m.get("where"), m.get("objects")
        if _mine(m.get("players")) or _mine(m.get("graveyardOwners")) or not _against_others(objects):
            continue
        zones = m.get("zones")
        yard = "graveyard" in zones if isinstance(zones, list) else (
            isinstance(zones, Mapping) and zones.get("kind") == "allZonesExcept" and "graveyard" not in zones.get("zones", []))
        if kind == "replaceGraveyardDestination" and m.get("graveyardOwners") and "self" not in {
                (m.get("object") or {}).get("kind"), (where or {}).get("kind")}:
            out.append({"kind": "yardLock"})
        elif kind == "prohibitEnterBattlefieldFromZones" and yard:
            out.append({"kind": "yardEnter", "where": where})
        elif kind == "prohibitCastFromZones" and yard:
            out.append({"kind": "yardCast", "where": where})
        elif kind == "prohibitUncastBattlefieldEntry":
            out.append({"kind": "uncast", "where": where})
        elif kind == "prohibitActivation":
            abilities = m.get("abilities") or {}
            source = abilities.get("sourceWhere")
            named = "storedDecision" in text_of(source)
            out.append({"kind": "activation", "where": None if named else source, "named": named,
                        "sparesMana": "isManaAbility" in text_of(abilities.get("where"))})
        elif kind == "setLandSubtype":
            out.append({"kind": "landType", "where": (objects or {}).get("where"),
                        "color": LAND_COLORS.get(str(m.get("subtype")), "")})
        elif kind == "castLimitPerTurn":
            out.append({"kind": "spellLimit", "where": where, "maximum": int(_int(m.get("maximum")) or 1)})
        elif kind == "prohibitCast" and not m.get("duringTurnOf"):
            out.append({"kind": "castBan", "where": None if "storedDecision" in text_of(where) else where,
                        "named": "storedDecision" in text_of(where)})
        elif kind == "additionalCastingCost" and (m.get("cost") or {}).get("kind") == "payMana" and (
                "decisionId" not in text_of(where)) and m.get("duringCasterTurn") is not False:
            out.append({"kind": "tax", "where": where, "amount": int(parse_cost(m["cost"].get("manaCost"))["total"])})
        elif kind == "minimumCastingMana":
            out.append({"kind": "minimumCost", "where": where, "amount": int(_int(m.get("amount")) or 0)})
        elif kind == "suppressTriggerCreation":
            out.append({"kind": "enterTriggers", "where": ((m.get("causedBy") or {}).get("object") or {}).get("where")})
        elif kind == "doesNotUntap" and (objects or {}).get("kind") == "permanents":
            out.append({"kind": "noUntap", "where": objects.get("where")})
        elif kind == "untapLimitPerUntapStep":
            out.append({"kind": "untapLimit", "where": (objects or {}).get("where"),
                        "maximum": int(_int(m.get("maximum")) or 1)})
        elif kind == "grantKeyword" and m.get("keyword") == "cantAttack" and (objects or {}).get("kind") == "permanents":
            out.append({"kind": "cantAttack", "where": objects.get("where")})
        elif kind == "playerHexproof":
            out.append({"kind": "hexproofPlayer"})
    return out


def _colors(card: Mapping[str, Any], rule: Mapping[str, Any]) -> list[str]:
    """The colours its user must make: to cast it, to pay its ability, and a pact's debt the next turn."""
    in_play = rule.get("activationZone") not in {"hand", "graveyard"}
    costs = [str(card.get("manaCost") or "").split("//")[0]] if in_play and not is_land(card) else []
    costs += [str(c.get("manaCost")) for c in rule.get("costs") or [] if isinstance(c, Mapping) and c.get("kind") == "payMana"]
    costs += [str((n.get("cost") or {}).get("manaCost") or "") for n in _walk(rule.get("effects") or [])
              if '"loseGame"' in text_of(n.get("declineEffects"))]
    return sorted({p for cost in costs for p in parse_cost(cost)["pips"] if p in "WUBRG"})


def _modes(rule: Mapping[str, Any]) -> list[tuple[int, Mapping[str, Any]]]:
    """(extra mana, the rule with that mode only) for a spell whose modes each cost mana (spree)."""
    def mode(node: Mapping[str, Any]) -> str:
        condition = node.get("condition") or {}
        return str(condition.get("value")) if condition.get("kind") == "selectionContains" else ""

    paid = {mode(c): sum(int(parse_cost(p.get("manaCost"))["total"]) for p in c.get("then") or [] if p.get("kind") == "payMana")
            for c in (rule.get("declaration") or {}).get("additionalCosts") or [] if c.get("kind") == "conditional" and mode(c)}
    found = [(paid[mode(e)], {**rule, "effects": e.get("then") or []}) for e in rule.get("effects") or []
             if isinstance(e, Mapping) and paid.get(mode(e))]
    return found or [(0, rule)]


def disruption(card: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every way this card can hurt an opponent's plan. Empty for a card that does not interact."""
    rules = [r for r in card.get("rules") or [] if isinstance(r, Mapping)]
    shared: dict[str, Any] = {}
    for rule in rules:
        for key, value in _decisions(rule).items():
            shared.setdefault(key, value)
    names = next((n.get("where") for r in rules for n in _walk(r.get("effects") or []) if n.get("kind") == "chooseCardName"), None)
    out: list[dict[str, Any]] = []
    for rule in rules:
        kind = rule.get("kind")
        if kind == "staticAbility":
            for e in _static(card, rule):
                ways = cast_turns(card)
                if e["kind"] == "cantAttack" and '"hand"' in text_of(e["where"]):
                    ways = [{**w, "turn": max(4, w["turn"])} for w in ways]  # its hand is empty by then
                out.append({**e, "ways": ways, "colors": _colors(card, rule), **({"where": names} if e.get("named") else {})})
        elif kind in {"spellAbility", "activatedAbility", "triggeredAbility"}:
            event = rule.get("event") or {}
            if kind == "triggeredAbility" and event.get("kind") in {"permanentDied", "permanentLeftBattlefield"}:
                continue  # it answers only once it is dead itself
            ways = _rule_ways(card, rule)
            debt = max((int(parse_cost((n.get("cost") or {}).get("manaCost"))["total"]) for n in _walk(rule.get("effects") or [])
                        if '"loseGame"' in text_of(n.get("declineEffects"))), default=0)
            if debt:  # a pact is paid the next turn, or its caster loses
                ways = [{**w, "turn": max(w["turn"], debt - 1)} for w in ways]
            stays = kind == "activatedAbility" and not any(
                c.get("kind") in {"sacrificePermanent", "exileSource", "discardCard"} for c in rule.get("costs") or [])
            hand = {"fromHand": True} if rule.get("activationZone") == "hand" else {}
            for extra, mode in _modes(rule):
                later = [{**w, "turn": w["turn"] + extra} for w in ways]
                out += [{**e, "ways": later, "colors": _colors(card, rule), **hand, **({"repeats": True} if stays else {})} for e in _once(card, mode, shared)]
    if mana_value_lock(card):
        base = cheapest_cost(card)
        out.append({"kind": "manaValueLock", "ways": [{"turn": base, "cards": 0}], "colors": _colors(card, {}), "perValue": max(1, _x_count(card))})
    unique: dict[str, dict[str, Any]] = {}
    for effect in out:
        unique.setdefault(text_of(effect), {"arc": ARCS.get(effect["kind"], "disables"), **effect})
    return list(unique.values())


def interacts(card: Mapping[str, Any]) -> bool | None:
    """True or False, or None when the card has text but no rules to read."""
    if not card.get("rules"):
        return None if str(card.get("oracleText") or "").strip() and not is_land(card) else False
    return bool(disruption(card))

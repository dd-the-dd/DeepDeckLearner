"""What one card needs to be cast and what mana it supplies, from card data and IR.

The mana cost comes from the card data (`manaCost`); alternative costs, delve,
flash, mana abilities, fetches and "counter unless you pay" taxes come from the
Engine's canonical IR. Nothing is read from card text.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from typing import Any

COLORS = "WUBRG"
COLOR_NAMES = {"White": "W", "Blue": "U", "Black": "B", "Red": "R", "Green": "G"}
LAND_COLORS = {"Plains": "W", "Island": "U", "Swamp": "B", "Mountain": "R", "Forest": "G"}
PIP = re.compile(r"\{([^}]+)\}")


def parse_cost(mana_cost: Any) -> dict[str, Any]:
    """`{4}{B}{B}` -> generic 4, pips {B: 2}. Phyrexian and X symbols cost no mana here."""
    generic = 0
    pips: dict[str, int] = {}
    for symbol in PIP.findall(str(mana_cost or "")):
        if symbol.isdigit():
            generic += int(symbol)
        elif symbol in COLORS:
            pips[symbol] = pips.get(symbol, 0) + 1
        elif symbol == "C":
            generic += 1
        elif "/" in symbol and not symbol.endswith("/P"):
            # Hybrid: either colour; count it as its first colour, or 2 generic.
            first = symbol.split("/")[0]
            if first in COLORS:
                pips[first] = pips.get(first, 0) + 1
            else:
                generic += 1
    return {"generic": generic, "pips": pips, "total": generic + sum(pips.values())}


def _walk(value: Any) -> Iterator[Mapping[str, Any]]:
    if isinstance(value, Mapping):
        yield value
        for item in value.values():
            yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)


def subtypes(type_line: str) -> list[str]:
    return type_line.partition("—")[2].split()


def _mana_units(mana: Any) -> list[str]:
    """A mana expression as units: a colour letter, "C" or "*" (any colour)."""
    if isinstance(mana, str):
        return [s if s in COLORS else "C" for s in PIP.findall(mana)]
    if isinstance(mana, Mapping) and mana.get("kind") == "chooseColor":
        return ["*"] * int(mana.get("amount", 1))
    return []


def _land_supply(definition: Mapping[str, Any], rules: list[Any]) -> dict[str, Any]:
    type_line = str(definition.get("typeLine", ""))
    options: list[list[str]] = []
    fetch: list[str] = []
    tapped = False
    for rule in rules:
        if not isinstance(rule, Mapping):
            continue
        if rule.get("kind") == "manaAbility":
            for node in _walk(rule.get("effects")):
                if node.get("kind") == "addMana":
                    options.append(_mana_units(node.get("mana")))
        if rule.get("kind") == "replacementEffect":
            tapped = tapped or any(n.get("kind") == "setEnteringState" and n.get("tapped") for n in _walk(rule))
        if rule.get("kind") == "activatedAbility":
            for node in _walk(rule.get("effects")):
                if node.get("kind") == "chooseCards" and ((node.get("candidates") or {}).get("zone") or {}).get("kind") == "library":
                    fetch += [str(n.get("value")) for n in _walk(node.get("candidates")) if n.get("kind") == "subtypeContains"]
    basic = [LAND_COLORS[t] for t in subtypes(type_line) if t in LAND_COLORS]
    if basic:
        options.append(["".join(basic)])
    if not options:
        units: list[str] = [] if fetch else []
    else:
        best = max(options, key=len)
        if len(best) == 1:
            # One mana: any of the options' colours.
            colors = "".join(sorted({c for o in options for u in o for c in ("WUBRG" if u == "*" else u)}))
            units = [colors or "C"]
        else:
            units = best
    return {"kind": "land", "units": units, "fetch": fetch, "tapped": tapped}


def cast_profile(definition: Mapping[str, Any]) -> dict[str, Any]:
    """JSON profile: cost, colours, timing, alternative costs, mana supplied."""
    rules = [r for r in definition.get("rules") or [] if isinstance(r, Mapping)]
    type_line = str(definition.get("typeLine", ""))
    cost = parse_cost(definition.get("manaCost"))
    keywords = {
        str((r.get("ability") or {}).get("kind")): r.get("ability")
        for r in rules if r.get("kind") == "keywordAbility"
    }
    profile: dict[str, Any] = {
        "cost": cost,
        "colors": sorted(cost["pips"]),
        "isLand": "Land" in type_line,
        "legendary": type_line.startswith("Legendary"),
        "timing": "instant" if "Instant" in type_line or "flash" in keywords else "sorcery",
        "permanent": any(t in type_line for t in ("Creature", "Artifact", "Enchantment", "Planeswalker", "Battle", "Land")),
        "alternativeCosts": [],
        "delve": "delve" in keywords,
    }
    for rule in rules:
        ability = rule.get("ability") or {}
        if rule.get("kind") == "keywordAbility" and ability.get("kind") == "alternativeCost":
            alt: dict[str, Any] = {"life": 0, "mana": parse_cost(None), "exileFromHand": None, "returnLand": None}
            for c in ability.get("costs") or []:
                if c.get("kind") == "payLife":
                    alt["life"] += int((c.get("amount") or {}).get("value", 0))
                elif c.get("kind") == "exileCard" and (c.get("zone") or {}).get("kind") == "hand":
                    alt["exileFromHand"] = c.get("where") or {"kind": "any"}
                    if c.get("declaresX"):
                        alt["pitchX"] = str(c["declaresX"])  # X is the exiled card's mana value (Blazing Shoal)
                elif c.get("kind") == "returnPermanentToOwnersHand":
                    alt["returnLand"] = c.get("where") or {"kind": "any"}
                elif c.get("kind") == "payMana":
                    alt["mana"] = parse_cost(c.get("manaCost"))
                else:
                    alt.setdefault("unmapped", []).append(c.get("kind"))
            if ability.get("condition"):
                alt["condition"] = ability["condition"].get("kind")
            profile["alternativeCosts"].append(alt)
    if profile["isLand"]:
        profile["mana"] = _land_supply(definition, rules)
    else:
        for rule in rules:
            effects = [n for n in _walk(rule.get("effects")) if n.get("kind") == "addMana"]
            if not effects:
                continue
            units = _mana_units(effects[0].get("mana"))
            costs = rule.get("costs") or []
            one_shot = any(
                c.get("kind") in {"sacrificePermanent", "exileSource"} and (c.get("permanent") or c.get("object") or {}).get("kind") == "self"
                for c in costs
            )
            if rule.get("kind") == "spellAbility":
                profile["mana"] = {"kind": "ritual", "units": units}
            elif one_shot and cost["total"] == 0 or rule.get("activationZone") == "hand":
                profile["mana"] = {"kind": "oneShot", "units": units}
    filters = [
        node["where"] for node in _walk(rules)
        if node.get("kind") == "objectMatchesFilter" and isinstance(node.get("where"), Mapping)
    ] + [
        (node.get("candidates") or {})["where"] for node in _walk(rules)
        if node.get("kind") == "chooseTargets" and isinstance((node.get("candidates") or {}).get("where"), Mapping)
        and (node.get("candidates") or {}).get("kind") in {"spells", "stackItems"}
    ]
    if filters:
        profile["counterFilter"] = filters[0] if len(filters) == 1 else {"kind": "and", "operands": filters}
    for node in _walk(rules):
        if node.get("kind") == "tryPayCost" and (node.get("cost") or {}).get("kind") == "payMana":
            profile["counterTax"] = parse_cost((node.get("cost") or {}).get("manaCost"))["total"]
        if node.get("kind") in {"counterStackObject", "counterSpell"}:
            profile.setdefault("counters", "spells")
        if node.get("kind") == "isActivatedAbility":
            profile["counters"] = "abilities"  # Stifle: fetchlands, not spells
        if node.get("kind") == "grantKeyword" and node.get("keyword") == "haste":
            profile["grantsHaste"] = True
    return profile


def card_colors(card: Mapping[str, Any]) -> set[str]:
    return set(parse_cost(card.get("manaCost"))["pips"])


def matches(card: Mapping[str, Any], where: Mapping[str, Any] | None) -> bool:
    """`matches_card` plus colour and mana-value tests the cast layer needs."""
    from ..rule_language import matches_card

    if not where:
        return True
    kind = where.get("kind")
    if kind == "any":
        return True
    if kind == "isPermanentCard":
        type_line = str(card.get("typeLine", ""))
        return "Instant" not in type_line and "Sorcery" not in type_line
    if kind == "colorContains":
        return COLOR_NAMES.get(str(where.get("value")), "") in card_colors(card)
    if kind == "and":
        return all(matches(card, w) for w in where.get("operands") or [])
    if kind == "or":
        return any(matches(card, w) for w in where.get("operands") or [])
    if kind == "not":
        return not matches(card, where.get("operand"))
    try:
        return matches_card(card, where)
    except (KeyError, TypeError, ValueError):
        return False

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
COLORLESS = "C"
UNKNOWN_MANA = "?"
"""A unit of mana whose type is not known: it pays generic costs only, neither a colour nor {C}."""


def parse_cost(mana_cost: Any) -> dict[str, Any]:
    """`{4}{B}{B}` -> generic 4, pips {B: 2}. `{C}` is a pip too (`COLORLESS`): only colourless mana
    pays it (CR 107.4c). Phyrexian and X symbols cost no mana here."""
    generic = 0
    pips: dict[str, int] = {}
    for symbol in PIP.findall(str(mana_cost or "")):
        if symbol.isdigit():
            generic += int(symbol)
        elif symbol in COLORS or symbol == COLORLESS:
            pips[symbol] = pips.get(symbol, 0) + 1
        elif symbol == "S":
            # snow (one mana from a snow source): one mana of any type here
            generic += 1
        elif "/" in symbol and not symbol.endswith("/P"):
            # Hybrid: either colour; count it as its first colour, or 2 generic. {C/W} (colourless
            # or white) counts as its colour, which always pays it.
            halves = symbol.split("/")
            first = halves[1] if halves[0] == COLORLESS else halves[0]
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
    """A mana expression as units: a colour letter, "C" (colourless), "*" (any colour, never
    colourless) or `UNKNOWN_MANA`; none for a kind not read here."""
    if isinstance(mana, str):
        return [s if s in COLORS else COLORLESS if s == COLORLESS or s.isdigit() else UNKNOWN_MANA
                for s in PIP.findall(mana)]
    if isinstance(mana, Mapping) and mana.get("kind") == "fixedMana":
        return _mana_units(f"{{{mana.get('symbol')}}}") * _fixed_amount(mana.get("amount", 1))
    if isinstance(mana, Mapping) and mana.get("kind") == "chooseColor":
        return ["*"] * _fixed_amount(mana.get("amount", 1))
    return []


def _fixed_amount(amount: Any) -> int:
    """A mana amount as a count: an integer, or one for a variable amount (Nykthos's devotion,
    a count of permanents), which the line search cannot know ahead."""
    if isinstance(amount, bool):
        return 1
    if isinstance(amount, int):
        return max(0, amount)
    if isinstance(amount, Mapping) and amount.get("kind") == "integer" and isinstance(amount.get("value"), int):
        return max(0, int(amount["value"]))
    return 1


def _land_supply(definition: Mapping[str, Any], rules: list[Any]) -> dict[str, Any]:
    type_line = str(definition.get("typeLine", ""))
    options: list[list[str]] = []
    fetch: list[str] = []
    tapped = False
    untapped_with: dict[str, Any] | None = None
    for rule in rules:
        if not isinstance(rule, Mapping):
            continue
        if rule.get("kind") == "manaAbility":
            for node in _walk(rule.get("effects")):
                if node.get("kind") == "addMana":
                    options.append(_mana_units(node.get("mana")))
        if rule.get("kind") == "replacementEffect":
            enters_tapped = any(n.get("kind") == "setEnteringState" and n.get("tapped") for n in _walk(rule))
            tapped = tapped or enters_tapped
            if enters_tapped:
                untapped_with = _untapped_with(rule.get("condition")) or untapped_with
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
    return {"kind": "land", "units": units, "fetch": fetch, "tapped": tapped,
            **({"untappedWith": untapped_with} if untapped_with else {})}


def _untapped_with(condition: Any) -> dict[str, Any] | None:
    """"Enters tapped unless you control N or more <filter>" (Mystic Sanctuary: three other Islands): the
    replacement's condition `not (countPermanents(where) >= N)`, as `{"where", "atLeast"}`."""
    if not isinstance(condition, Mapping) or condition.get("kind") != "not":
        return None
    inner = condition.get("operand") or {}
    left, right = inner.get("left") or {}, inner.get("right") or {}
    if inner.get("kind") != "compare" or inner.get("operator") != ">=" or left.get("kind") != "countPermanents"             or right.get("kind") != "integer":
        return None
    return {"where": left.get("where"), "atLeast": int(right.get("value", 0))}


MAX_X = 6
"""Highest X tried for a card whose entering counters depend on X (lines look six turns ahead)."""
X_DECISION = "xValue"
COMPARE = {
    "<=": lambda a, b: a <= b, "<": lambda a, b: a < b, ">=": lambda a, b: a >= b,
    ">": lambda a, b: a > b, "==": lambda a, b: a == b, "!=": lambda a, b: a != b,
}


def _uses_x(value: Any) -> bool:
    return any(n.get("kind") == "decisionResult" and n.get("decisionId") == X_DECISION for n in _walk(value))


def _amount(expression: Any, x: int) -> int | None:
    """An entering quantity with X bound: integers, X and their sums and differences."""
    if isinstance(expression, bool):
        return None
    if isinstance(expression, int):
        return expression
    if not isinstance(expression, Mapping):
        return None
    kind = expression.get("kind")
    if kind == "integer":
        return int(expression.get("value", 0))
    if kind == "decisionResult" and expression.get("decisionId") == X_DECISION:
        return x
    if kind in {"add", "subtract", "multiply"}:
        left, right = _amount(expression.get("left"), x), _amount(expression.get("right"), x)
        if left is None or right is None:
            return None
        return left + right if kind == "add" else left - right if kind == "subtract" else left * right
    return None


def _holds(condition: Any, x: int) -> bool | None:
    if not isinstance(condition, Mapping) or condition.get("kind") != "compare":
        return None
    left, right = _amount(condition.get("left"), x), _amount(condition.get("right"), x)
    test = COMPARE.get(str(condition.get("operator")))
    return None if left is None or right is None or test is None else test(left, right)


def _entering_state(effects: Any, x: int, state: dict[str, Any]) -> None:
    for effect in effects or []:
        if not isinstance(effect, Mapping):
            continue
        kind = effect.get("kind")
        if kind == "putEnteringCounters":
            count = _amount(effect.get("count"), x)
            if count is None:
                state["unknown"] = True
                continue
            counter = str(effect.get("counter"))
            state["counters"][counter] = state["counters"].get(counter, 0) + max(0, count)
        elif kind == "setEnteringState" and effect.get("tapped"):
            state["tapped"] = True
        elif kind in {"conditional", "conditionalEffect"}:
            holds = _holds(effect.get("condition"), x)
            if holds is None:
                state["unknown"] = True
            _entering_state(effect.get("then") if holds else effect.get("else"), x, state)


def entering_options(definition: Mapping[str, Any]) -> list[dict[str, Any]]:
    """How the permanent enters, from its own "enters with counters / tapped" replacement.

    One option per useful X (the cheapest X for each outcome): the X paid, the counters it enters with,
    whether it enters tapped, its power change (+1/+1 and -1/-1 counters) and its `delay`, the turns
    before it is a clock: each stun counter is removed instead of untapping, so a tapped creature with
    n stun counters attacks n turns later (an untapped one is counted the same: it stays tapped n
    turns after its first attack). Empty when the card has no such replacement. A permanent put onto
    the battlefield without being cast has X = 0, the first option.
    """
    rules = [r for r in definition.get("rules") or [] if isinstance(r, Mapping)]
    replacements = [
        r.get("replacement") for r in rules
        if r.get("kind") == "replacementEffect" and (r.get("event") or {}).get("kind") == "wouldEnterBattlefield"
        and ((r.get("event") or {}).get("object") or {}).get("kind") == "self"
    ]
    kinds = {n.get("kind") for n in _walk(replacements)}
    if not replacements or not kinds & {"putEnteringCounters", "setEnteringState"}:
        return []
    has_x = "{X}" in str(definition.get("manaCost") or "")
    xs = range(MAX_X + 1) if has_x and _uses_x(replacements) else range(1)
    options: list[dict[str, Any]] = []
    for x in xs:
        state: dict[str, Any] = {"counters": {}, "tapped": False}
        for replacement in replacements:
            _entering_state(replacement, x, state)
        counters = state["counters"]
        option = {
            "x": x, "counters": counters, "tapped": state["tapped"],
            "power": counters.get("+1/+1", 0) - counters.get("-1/-1", 0),
            "delay": counters.get("stun", 0),
            **({"unknown": True} if state.get("unknown") else {}),
        }
        # A higher X is only worth it if it enters bigger or sooner.
        if any(o["power"] >= option["power"] and o["delay"] <= option["delay"] for o in options):
            continue
        options.append(option)
    return options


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
        "colors": sorted(set(cost["pips"]) - {COLORLESS}),
        "isLand": "Land" in type_line,
        "legendary": type_line.startswith("Legendary"),
        "timing": "instant" if "Instant" in type_line or "flash" in keywords else "sorcery",
        "permanent": any(t in type_line for t in ("Creature", "Artifact", "Enchantment", "Planeswalker", "Battle", "Land")),
        "alternativeCosts": [],
        "delve": "delve" in keywords,
    }
    entering = entering_options(definition)
    if entering:
        profile["enters"] = entering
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
            if ability.get("mode"):
                alt["mode"] = str(ability["mode"])  # "evoke": sacrificed as it enters (CR 702.74a)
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
    """The colours of a card, as letters (CR 105.2): those its own rule sets (a token's, a colour
    indicator: `colorSetModification`), else every colour in its mana cost's symbols, both halves
    of a hybrid one ({B/G} is black and green). {C} is no colour (CR 105.2c)."""
    for rule in card.get("rules") or []:
        if isinstance(rule, Mapping) and rule.get("kind") == "colorSetModification" and isinstance(rule.get("colors"), list) \
                and (rule.get("object") or rule.get("source") or {"kind": "self"}).get("kind") == "self":
            return {COLOR_NAMES.get(str(c), str(c)) for c in rule["colors"]} & set("WUBRG")
    if card.get("isToken") and isinstance(card.get("colors"), list):  # a token an effect describes (`inline_token`)
        return {COLOR_NAMES.get(str(c), str(c)) for c in card["colors"]} & set("WUBRG")
    return {c for symbol in re.findall(r"\{([^}]*)\}", str(card.get("manaCost") or "")) for c in symbol.upper().split("/")} \
        & set("WUBRG")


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
    if kind == "manaCostEquals":
        # Urza's Saga: "an artifact card with mana cost {0} or {1}" (the printed cost, not the mana value).
        return str(card.get("manaCost") or "").replace(" ", "") == str(where.get("value") or "").replace(" ", "")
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

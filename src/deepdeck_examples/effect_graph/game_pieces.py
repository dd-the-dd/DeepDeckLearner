"""The Engine's predefined tokens (Clue, Treasure, Food, Blood, ...): a card's IR names them
(`createTokens` with a `namedToken`) without their rules, which the Engine keeps apart. A copy of
the Engine's compiled definitions (`game_pieces.json`, its source named inside), read by name."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from functools import cache
from pathlib import Path
from typing import Any


@cache
def _definitions() -> dict[str, dict[str, Any]]:
    data = json.loads((Path(__file__).with_name("game_pieces.json")).read_text("utf-8"))
    return {str(key).lower(): value for key, value in data["definitions"].items()}


def separate_modes(definition: Mapping[str, Any]) -> Mapping[str, Any]:
    """A card whose caster "may choose the same mode more than once" (CR 700.2d), each time a mode may be chosen
    made a mode of its own (`mode1`, `mode1*2`, `mode1*3`): its effects are then conditioned on one choice, as
    those of any modal card. Any other card is returned as it is."""
    def repeats(rule: Any) -> dict[str, int]:
        decisions = (rule.get("declaration") or {}).get("decisions") or [] if isinstance(rule, Mapping) else []
        return {str(d.get("id")): int(top.get("value", 0) if isinstance(top := d.get("maximum") or 0, Mapping) else top)
                for d in decisions if isinstance(d, Mapping) and d.get("kind") == "chooseModes" and d.get("allowRepeated")}

    def read(node: Any, most: Mapping[str, int]) -> Any:
        if isinstance(node, list):
            return [read(item, most) for item in node]
        if not isinstance(node, Mapping):
            return node
        if node.get("kind") == "selectionCountAtLeast" and (node.get("selection") or {}).get("decisionId") in most:
            nth = node.get("minimum")
            nth = int(nth.get("value", 1) if isinstance(nth, Mapping) else nth or 1)
            return {"kind": "selectionContains", "selection": node["selection"], "value": _nth_mode(node.get("value"), nth)}
        if node.get("kind") == "chooseModes" and str(node.get("id")) in most:
            return {**node, "options": [_nth_mode(o, n + 1) for o in node.get("options") or []
                                        for n in range(most[str(node["id"])])]}
        return {key: read(value, most) for key, value in node.items()}

    rules = definition.get("rules") or []
    if not any(repeats(rule) for rule in rules):
        return definition
    return {**definition, "rules": [read(rule, most) if (most := repeats(rule)) else rule for rule in rules]}


def paid_as_it_resolves(definition: Mapping[str, Any]) -> Mapping[str, Any]:
    """An activated ability whose effect is "(you may) sacrifice a creature; when you do, ..." is read as one that
    costs that sacrifice: what follows is its effect, with the target chosen then and the power of the creature
    given up (`sacrificed`). A process that may start over is read once, the whole one kept aside (`processes`). Any
    other card is returned as it is."""
    rules = definition.get("rules") or []
    read = [_sacrifice_first(rule) if isinstance(rule, Mapping) and rule.get("kind") == "activatedAbility" else rule
            for rule in rules]
    if all(new is old for new, old in zip(read, rules, strict=True)):
        return definition
    again = {i: rule["effects"][0] for i, (rule, new) in enumerate(zip(rules, read, strict=True))
             if new is not rule and rule["effects"][0].get("kind") == "repeatableProcess"}
    return {**definition, "rules": read, **({"processes": again} if again else {})}


def _sacrifice_first(rule: Mapping[str, Any]) -> Mapping[str, Any]:
    effects = rule.get("effects") or []
    first = effects[0] if len(effects) == 1 and isinstance(effects[0], Mapping) else {}
    if first.get("kind") == "repeatableProcess":
        once = [e for e in first.get("effects") or [] if "'repeatProcess'" not in repr(e)]
        return {**rule, "effects": once} if any(e.get("kind") == "createTokens" for e in once) else rule
    if first.get("kind") == "optionalPayCostPerformEffects" and not first.get("declineEffects"):
        given, then = first.get("cost") or {}, first.get("effects") or []
    elif first.get("kind") == "performAction":
        given, then = first.get("action") or {}, first.get("onPerformed") or []
    else:
        return rule
    count = given.get("count") or {"kind": "integer", "value": 1}
    if given.get("kind") not in {"sacrificePermanent", "sacrificePermanents"} or len(then) != 1 or \
            count != {"kind": "integer", "value": 1} or then[0].get("kind") != "createReflexiveTrigger":
        return rule
    follows = then[0].get("ability") or {}
    bound = str(given.get("bind") or "")
    chosen: dict[str, Any] = {}
    done = []
    for effect in follows.get("effects") or []:
        if effect.get("kind") == "bind":
            chosen[str(effect.get("id"))] = effect.get("value")
        else:
            done.append(effect)

    def given_up(node: Any, where: Any = None) -> Any:
        if isinstance(node, list):
            return [each for item in node for each in _flat(given_up(item, where))]
        if not isinstance(node, Mapping):
            return node
        if node.get("kind") == "boundValue" and str(node.get("id")) in chosen:
            return given_up(chosen[str(node["id"])], where)
        obj = node.get("object") or {}
        if node.get("kind") in {"powerOf", "toughnessOf"} and isinstance(obj, Mapping) and bound and \
                str(obj.get("binding")) == bound:
            return {"kind": node["kind"], "object": {"kind": "sacrificed"}, **({"where": where} if where else {})}
        test = node.get("condition") or {}
        if node.get("kind") == "conditional" and not node.get("else") and bound and where is None and \
                test.get("kind") == "objectMatchesFilter" and str((test.get("object") or {}).get("binding")) == bound:
            return given_up(node.get("then") or [], test.get("where"))  # "if it was a Hamster, draw X"
        return {key: given_up(value, where) for key, value in node.items()}

    declared = rule.get("declaration") or {"kind": "castingDeclaration"}
    choice = {"id": GIVEN_UP, "kind": "chooseObjects", "quantity": {"kind": "exactly", "value": count},
              "candidates": {"kind": "permanents", "where": given.get("where"),
                             "excludeSource": bool(given.get("excludeSource"))}}
    return {**rule, "effects": given_up(done),
            "costs": [*(rule.get("costs") or []), {"kind": "sacrificePermanent",
                                                   "permanent": {"kind": "chosenObject", "id": GIVEN_UP}}],
            "declaration": {**declared, "decisions": [
                *(declared.get("decisions") or []), choice, *((follows.get("declaration") or {}).get("decisions") or [])]}}


GIVEN_UP = "givenUpAsItResolves"
"""The choice of the permanent sacrificed as an ability resolves (`paid_as_it_resolves`)."""


def _flat(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value]


def _nth_mode(mode: Any, nth: int) -> str:
    return f"{mode}*{nth}" if nth > 1 else str(mode)


def in_order(modes: Iterable[str]) -> bool:
    """Whether a set of `separate_modes` names a choice once: the second time a mode is chosen comes with the first."""
    chosen = set(modes)
    return all(nth == "2" and mode in chosen or f"{mode}*{int(nth) - 1}" in chosen
               for mode, _, nth in (m.partition("*") for m in chosen) if nth)


def game_piece(name: str) -> dict[str, Any] | None:
    """The compiled definition of a predefined token, named as the card's IR names it."""
    piece = _definitions().get(name.lower())
    return None if piece is None else {**piece, "name": name}


def named_tokens(rules: Any) -> list[tuple[str, Any]]:
    """The predefined tokens some `createTokens` in `rules` makes: (name, its controller)."""
    out: list[tuple[str, Any]] = []
    stack = [rules]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            token = node.get("token")
            if node.get("kind") == "createTokens" and isinstance(token, dict) and token.get("kind") == "namedToken" \
                    and game_piece(str(token.get("name") or "")) is not None:
                out.append((str(token["name"]), node.get("controller")))
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return out


def with_chapter_abilities(definition: Mapping[str, Any]) -> Mapping[str, Any]:
    """A Saga whose chapters give it abilities for good ("this Saga gains "{T}: Add {C}""), as a card that has them: each
    is a rule of its own after the others, `fromChapter` saying the lore counters it asks for (the builder's `sagas`
    holds it to them). Read inside the chapter it would be done once, as the chapter resolves."""
    rules, gained = [], []
    for rule in definition.get("rules") or []:
        event = rule.get("event") if isinstance(rule, Mapping) else None
        if not isinstance(event, Mapping) or event.get("kind") != "sagaChapterReached":
            rules.append(rule)
            continue
        kept = []
        for effect in rule.get("effects") or []:
            ability = effect.get("ability") if isinstance(effect, Mapping) and effect.get("kind") == "grantAbility" and \
                (effect.get("object") or {}).get("kind") == "self" and \
                (effect.get("duration") or {}).get("kind") == "permanent" else None
            if isinstance(ability, Mapping) and ability.get("kind") in {"manaAbility", "activatedAbility"}:
                gained += [{**ability, "fromChapter": int(chapter["value"])} for chapter in event.get("chapters") or []]
            else:
                kept.append(effect)
        rules.append({**rule, "effects": kept})
    return {**definition, "rules": [*rules, *gained]} if gained else definition


RULE_KINDS = frozenset({"keywordAbility", "triggeredAbility", "activatedAbility", "staticAbility", "manaAbility"})


def token_name(token: Any) -> str | None:
    """The name of a token a `createTokens` describes inline: its own, else its subtypes (CR
    111.4: "Saproling", "Elf Warrior"); None for a copy or a token with no subtype."""
    if not isinstance(token, dict) or token.get("kind") == "namedToken" or "types" not in token:
        return None
    name = token.get("name") or " ".join(str(s) for s in token.get("subtypes") or [])
    return str(name) or None


def inline_token(token: Any) -> dict[str, Any] | None:
    """A token the IR describes inline (types, subtypes, power, toughness, abilities) as a card
    definition, with a fixed power and toughness; None otherwise."""
    name = token_name(token)
    if name is None:
        return None
    stats: list[str | None] = []
    for key in ("power", "toughness"):
        value = token.get(key)
        if value is None and "Creature" not in (token.get("types") or []):
            stats.append(None)
            continue
        if isinstance(value, int) and not isinstance(value, bool):
            stats.append(str(value))
            continue
        if not isinstance(value, dict) or value.get("kind") != "integer" or not isinstance(value.get("value"), int):
            return None  # an X/X token: its size is the effect's, not the token's
        stats.append(str(value["value"]))
    rules = [ability if ability.get("kind") in RULE_KINDS
             else {"kind": "keywordAbility", "ability": ability, "source": {"kind": "self"}}
             for ability in token.get("abilities") or [] if isinstance(ability, dict)]
    types = " ".join(["Token", *(str(t) for t in token.get("types") or [])])
    subtypes = " ".join(str(s) for s in token.get("subtypes") or [])
    definition: dict[str, Any] = {"name": name, "typeLine": f"{types} — {subtypes}" if subtypes else types,
                                  "manaCost": "", "rules": rules, "isToken": True}
    if stats[0] is not None:
        definition.update(power=stats[0], toughness=stats[1])
    return definition


def inline_tokens(rules: Any) -> list[tuple[dict[str, Any], Any, dict[str, Any]]]:
    """The tokens some `createTokens` in `rules` describes inline: (their definition, their
    controller, the IR token)."""
    out: list[tuple[dict[str, Any], Any, dict[str, Any]]] = []
    stack = [rules]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if node.get("kind") == "createTokens":
                definition = inline_token(node.get("token"))
                if definition is not None:
                    out.append((definition, node.get("controller"), node["token"]))
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return out

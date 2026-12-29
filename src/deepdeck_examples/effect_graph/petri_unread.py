"""What of a card the playable net does not do, and does not say.

Two readings. `text_gaps` is cheap and is on every net (`PetriNet.unread`): the card has more paragraphs than
compiled rules. `unread_effects` is exact and slow (a net per effect, seconds a card): it takes one effect, cost or
static change away from the card, builds the card's small net again, and finds the same moves. That effect is then
in no move, whichever reader should have made it. A list of kinds could not say it: the same kind is read on one
card and lost on another. The answer is about the card alone, so it is stored once per card and made again only
when its rules or the net's code change.

The small net has a board of its own: an effect whose targets are not on it would look lost, so the board has a
permanent of each colour and type, a spell of each speed and a graveyard filler (`BOARD`), a card for each subtype and
keyword the card asks for (`_asked`), and all of them in a sideboard too, for the cards a wish takes.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from .graph import build_effect_graph
from .petri_builder import build_petri_net
from .petri_net import PetriNet

HAPPENS = frozenset({"effects", "costs", "modifiers", "then", "else", "additionalCosts", "replacement", "abilities", "actions"})
"""The lists of an IR node whose items do something."""
CHOICES = frozenset({
    "bind", "chooseCardName", "chooseCards", "chooseColor", "chooseNumber", "chooseOneEffect", "chooseOption", "chooseOrder",
    "choosePermanents", "choosePlayers", "chooseTargets", "lookAtHand", "lookAtTopCards", "lookAtTopLibrary", "revealCard",
    "revealCards", "revealFromTopUntilCount", "revealHand", "revealLibraryTop", "storeDecision", "discardEntryChoices"})
"""What only picks or shows: the effect that uses the choice is the one to read."""
HOLDERS = CHOICES | {
    "conditional", "conditionalEffect", "optionalAction", "optionalEffects", "optionalPayCostPerformEffects", "forEachObject",
    "forEachPlayer", "performAction", "shuffleZone", "recordLibrarySearch", "keywordActionContribution", "emitAbilitySignal",
    "chooseOneOrMoreEffects", "payCost"}
"""What only holds other effects, or changes nothing the net has (a shuffle)."""
REPORTS = frozenset({"unclassified", "approximate", "unread", "cards", "families"})
"""The parts of a net that are not its moves (`cards` holds the rules themselves)."""

_BASICS = ("Plains", "Island", "Swamp", "Mountain", "Forest")
_SUBTYPES = {
    "Land": {"Desert", "Gate", "Locus", "Urza's", "Mine", "Power-Plant", "Tower", "Cave", "Town", "Lair", "Sphere"},
    "Artifact": {"Equipment", "Vehicle", "Clue", "Food", "Treasure", "Blood", "Map", "Powerstone", "Contraption", "Fortification", "Gold"},
    "Enchantment": {"Aura", "Saga", "Curse", "Shrine", "Room", "Class", "Case", "Cartouche", "Background", "Rune"},
    "Instant": {"Arcane", "Trap", "Adventure"}, "Sorcery": {"Lesson"}}
"""The subtypes of cards that are not creatures (CR 205.3); any other one is read as a creature's."""

_YOU = {"kind": "controllerOf", "object": {"kind": "self"}}


def _card(name: str, line: str, cost: str = "", rules: Sequence[Mapping[str, Any]] = (), size: str | None = None) -> dict[str, Any]:
    return {"name": name, "typeLine": line, "manaCost": cost, "power": size, "toughness": size, "rules": list(rules)}


def _spell(*effects: Mapping[str, Any]) -> dict[str, Any]:
    return {"kind": "spellAbility", "source": {"kind": "self"}, "effects": list(effects)}


BOARD: tuple[dict[str, Any], ...] = (
    *(_card(f"Audit {land}", f"Basic Land — {land}") for land in _BASICS),
    _card("Audit Soldier", "Creature — Human Soldier", "{W}", size="1"), _card("Audit Merfolk", "Creature — Merfolk Wizard", "{U}", size="2"),
    _card("Audit Zombie", "Creature — Zombie", "{B}", size="2"), _card("Audit Goblin", "Creature — Goblin Warrior", "{R}", size="1"),
    _card("Audit Elf", "Creature — Elf Druid", "{G}", size="1"), _card("Audit Beast", "Legendary Creature — Beast", "{5}{G}", size="6"),
    _card("Audit Golem", "Artifact Creature — Golem", "{2}", size="2"), _card("Audit Relic", "Artifact", "{1}"),
    _card("Audit Seal", "Enchantment", "{1}{W}"), _card("Audit Walker", "Legendary Planeswalker — Jace", "{2}{U}"),
    _card("Audit Insight", "Instant", "{U}", [_spell({"kind": "drawCards", "player": _YOU, "count": {"kind": "integer", "value": 1}})]),
    _card("Audit Dirge", "Sorcery", "{B}", [_spell({"kind": "mill", "player": _YOU, "count": {"kind": "integer", "value": 3}})]))


def _asked(card: Mapping[str, Any]) -> list[dict[str, Any]]:
    """A card for each subtype and each keyword the filters of `card` name."""
    from .cast_profile import _walk

    wanted = {(str(n["kind"]), str(n["value"])) for n in _walk(card.get("rules"))
              if n.get("kind") in {"subtypeContains", "hasKeyword"} and isinstance(n.get("value"), str)}
    out = []
    for kind, value in sorted(wanted):
        if kind == "hasKeyword":
            out.append(_card(f"Audit {value} one", "Creature — Audit", "{1}", [
                {"kind": "keywordAbility", "ability": {"kind": value}}], size="2"))
        elif value not in _BASICS:
            types = next((line for line, held in _SUBTYPES.items() if value in held), "Creature")
            out.append(_card(f"Audit {value} one", f"{types} — {value}", "" if types == "Land" else "{1}",
                             size="2" if types == "Creature" else None))
    return out


def text_gaps(cards: Sequence[Mapping[str, Any]]) -> dict[str, list[str]]:
    """`text` for each card with more paragraphs than compiled rules (its text must be on it; without one, nothing
    is known and nothing is said)."""
    from ..deck_insights.card_rest import (
        paragraphs,  # (outside: the links read the graph, not this module)
    )

    found: dict[str, list[str]] = {}
    for card in cards:
        definition = card.get("definition") or card
        texts, rules = paragraphs(definition)
        if texts > rules:
            found[str(definition.get("name"))] = ["text"]
    return found


def unmapped(graph: Mapping[str, Any]) -> dict[str, list[str]]:
    """Per card, each part the effect graph has no reading for, `kind@path`: the net is built from that graph."""
    found: dict[str, list[str]] = {}
    for part in graph["unmapped"]:
        said = f"{part['kind']}@{part.get('path') or ''}"
        if said not in found.setdefault(str(part.get("card")), []):
            found[str(part.get("card"))].append(said)
    return found


def _spots(node: Any, path: tuple[Any, ...] = ()) -> Iterator[tuple[tuple[Any, ...], Mapping[str, Any]]]:
    if isinstance(node, Mapping):
        for key, value in node.items():
            if key in HAPPENS and isinstance(value, list):
                yield from (((*path, key, i), item) for i, item in enumerate(value) if isinstance(item, Mapping) and item.get("kind"))
            yield from _spots(value, (*path, key))
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _spots(value, (*path, i))


def _moves(net: PetriNet) -> dict[str, str]:
    """All a net is, but its reports, in a form to compare."""
    out = {}
    for key, value in vars(net).items():
        if key in REPORTS:
            continue
        if key == "transitions":
            value = sorted(repr(sorted(vars(t).items())) for t in value.values())  # (`to_dict` leaves out the generic mana)
        elif key == "places":
            value = sorted(value)
        out[key] = re.sub(r" at 0x[0-9A-Fa-f]+", "", repr(value))  # (an address differs at each build)
    return out


def _built(card: Mapping[str, Any]) -> tuple[dict[str, str], Any]:
    """The card's small net, and what is said of it."""
    board = [c for c in (*BOARD, *_asked(card)) if c["name"] != card.get("name")]
    deck = [entry for entry in (card, *board, *({**c, "isSideboard": True} for c in board)) for _ in range(4)]
    foe = [entry for entry in board for _ in range(4)]
    net = build_petri_net(deck, foe)
    said = [u["kind"] for u in build_effect_graph(deck, foe)["unmapped"] if u["side"] == "me" and u.get("card") == card.get("name")]
    return _moves(net), (dict(net.unclassified), sorted(map(str, said)))


def _names(node: Any) -> set[str]:
    return set(re.findall(r'"(?:decisionId|binding|id|bind)": "([^"]+)"', json.dumps(node)))


def _read_by_its_choice(card: Mapping[str, Any], path: tuple[Any, ...], effect: Mapping[str, Any], moves: Mapping[str, str]) -> bool:
    """Whether the net does the effect from the choice it takes its object from ("choose a creature card there"):
    without that choice, the moves change."""
    changed = copy.deepcopy(dict(card))
    names, cut = _names(effect), False

    def keep(node: Any) -> Any:
        nonlocal cut
        if isinstance(node, Mapping):
            return {key: keep(value) for key, value in node.items()}
        if not isinstance(node, list):
            return node
        kept = [v for v in node if not (isinstance(v, Mapping) and v.get("kind") in CHOICES and {str(v.get("id")), str(v.get("bind"))} & names)]
        cut = cut or len(kept) != len(node)
        return [keep(v) for v in kept]

    for _ in range(3):  # (a choice among what another choice chose)
        for _, one in _spots(changed["rules"][path[0]]):
            if one["kind"] in CHOICES and {str(one.get("id")), str(one.get("bind"))} & names:
                names |= _names(one)
    changed["rules"][path[0]] = keep(changed["rules"][path[0]])
    return cut and _built(changed)[0] != moves


def unread_effects(card: Mapping[str, Any]) -> list[dict[str, str]]:
    """Each effect, cost or static change of a card that is in no move of its net and in no report: its kind and path."""
    moves, said = _built(card)
    lost = []
    for path, effect in _spots(card.get("rules") or []):
        if effect["kind"] in HOLDERS:
            continue
        without = copy.deepcopy(dict(card))
        node: Any = without["rules"]
        for step in path[:-1]:
            node = node[step]
        del node[path[-1]]
        if _built(without) == (moves, said) and not _read_by_its_choice(card, path, effect, moves):
            where = f"rules[{path[0]}]" + "".join(f"[{p}]" if isinstance(p, int) else f".{p}" for p in path[1:])
            lost.append({"kind": str(effect["kind"]), "path": where})
    return lost

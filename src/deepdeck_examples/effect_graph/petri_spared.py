"""What keeps a permanent from being destroyed (CR 701.7, 702.12) and the net does not read.

The net reads indestructible as a keyword of a creature's kind (`petri_kinds.COMBAT_KEYWORDS`):
printed, gained until end of turn, given by an Aura or an Equipment. Destruction and lethal damage
leave such a kind where it is; no toughness, a sacrifice and exile still take it. (The net does not read the legend rule.)
The rest is flagged (`approxIndestructible`, `approximation_arc`), so no proof rests on it:

| Unread | Flagged |
|---|---|
| a static that gives it to other permanents ("creatures you control have indestructible") | each destruction of one of them while its source is in play |
| umbra armor | each destruction of a creature while the Aura is in play |
| a grant of the opponent's to its creature in combat | the grant |
| any other grant, shield counter or regeneration of the opponent's | the move that makes it |
| the opponent takes the keyword off my creature | the move that does it |
| the Engine shows it, or a shield counter, on a creature whose kind has not got it | the position |
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from typing import Any

from .cast_profile import _walk
from .petri_kinds import in_play_places
from .petri_net import APPROX_PREFIX, Least, Lin, PetriNet, Transition, const
from .petri_unread import approximation_arc
from .petri_zones import IN_PLAY_ZONES

INDESTRUCTIBLE = "indestructible"
SPARED = f"{APPROX_PREFIX}Indestructible"
SPARING_COUNTERS = frozenset({"shield", INDESTRUCTIBLE})
"""Counters that keep a permanent from being destroyed (CR 122.1b, 122.1c)."""
_READ_TESTS = frozenset({"and", "or", "not", "any", "cardTypeContains", "colorContains", "isPermanentCard"})
"""Filter tests read on a card alone; a static with another one is taken to reach every permanent."""


def _objects(modifier: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    objects = modifier.get("objects") or {}
    found = objects.get("selectors") or [] if objects.get("kind") == "union" else [objects]
    return [o for o in found if isinstance(o, Mapping) and o.get("kind") == "permanents"]


def _sources(definitions: Mapping[str, Mapping[str, Mapping[str, Any]]]) -> Iterator[
        tuple[str, str, frozenset[str], Any]]:
    """(side, card, the sides it reaches, its filter) of each static that spares other permanents."""
    for side, cards in sorted(definitions.items()):
        foes = frozenset(definitions) - {side}
        for name, definition in sorted(cards.items()):
            for rule in definition.get("rules") or []:
                if not isinstance(rule, Mapping):
                    continue
                if (rule.get("ability") or {}).get("kind") == "umbraArmor":
                    yield side, name, frozenset(definitions), None
                if rule.get("kind") != "staticAbility":
                    continue
                for modifier in rule.get("modifiers") or []:
                    if not isinstance(modifier, Mapping) or modifier.get("kind") != "grantKeyword" or \
                            modifier.get("keyword") != INDESTRUCTIBLE:
                        continue
                    for objects in _objects(modifier):
                        controller = (objects.get("controller") or {}).get("kind")
                        yield side, name, frozenset({side}) if controller in {"controllerOf", "you"} else \
                            foes if controller in {"opponentsOf", "opponent"} else frozenset(definitions), \
                            objects.get("where")


def sparing_cards(definitions: Mapping[str, Mapping[str, Mapping[str, Any]]]) -> frozenset[tuple[str, str]]:
    """The (side, card) whose static spares other permanents: their destruction is flagged."""
    return frozenset((side, name) for side, name, _, _ in _sources(definitions))


def destroyed(t: Transition) -> list[tuple[str, str]]:
    """The (side, kind or card) of each permanent a move destroys: by an effect, with others
    (`taken:gy:`), or by the damage marked on it."""
    taken = [tuple(p.split(":", 3)[2:]) for p, _ in t.outputs if p.startswith("taken:gy:")]
    by_damage = t.kind == "die" and any(p.startswith("dmg:") for p, _ in t.inputs)
    if by_damage or t.provenance.get("doom") or t.provenance.get("effect") in {"destroyPermanent", "dealDamage"}:
        targets = {t.provenance.get("target"), *(t.provenance.get("targets") or ())}
        for place, _ in t.inputs:
            zone, *held = place.split(":")
            if zone == "pair" and by_damage | bool(t.provenance.get("doom")):
                taken.append((held[0], held[1]))
            elif zone in IN_PLAY_ZONES and len(held) > 1:
                name = place.split(":", 2)[2]
                if by_damage or t.provenance.get("doom") or name in targets:
                    taken.append((held[0], name))
    return [(q, name) for q, name in taken]


def _flag_statics(net: PetriNet, definitions: Mapping[str, Mapping[str, Mapping[str, Any]]],
                  accepts: Callable[[Mapping[str, Any], Mapping[str, Any], Any], bool]) -> None:
    sources = list(_sources(definitions))
    if not sources:
        return
    for t in net.transitions.values():
        there: set[str] = set()
        for q, name in destroyed(t):
            info = net.kinds.get((q, name)) or {"keywords": frozenset(), "card": name}
            definition = definitions.get(q, {}).get(str(info.get("card") or name))
            for side, card, sides, where in sources:
                read = {str(w["kind"]) for w in _walk(where) if w.get("kind")} <= _READ_TESTS
                if q not in sides or where and read and definition is not None and \
                        not accepts(definition, info, where):
                    continue
                kinds = [k for (s, k), i in net.kinds.items() if s == side and i.get("card") == card] or [card]
                there |= {p for k in kinds for p in in_play_places(net, side, k) if p in net.places}
        if there:
            flag, room = approximation_arc(net, "Indestructible")
            t.outputs.append((flag, Least(room, Lin(0.0, tuple((1.0, p, False) for p in sorted(there)), floor=0.0))))


def _combat_grants(net: PetriNet) -> None:
    """The opponent's grants of indestructible to its own creature in combat. A blocker and a
    blocked attacker are paired by kind, and keep theirs (`expand_grant`): the grant on them is a
    move of its own, flagged."""
    side = "opponent"
    for t in list(net.transitions.values()):
        if t.side != side or not t.provenance.get("grant"):
            continue
        moved = next(((src, dst) for src, dst in t.transfers if src.startswith(f"bf:{side}:")), None)
        if any(p.startswith(f"blocking:{side}:") for p, _ in t.outputs):
            t.outputs.append(approximation_arc(net, "Indestructible"))  # its block stays its old kind's
        elif t.provenance["grant"] != INDESTRUCTIBLE:
            continue
        elif moved is not None:
            kinds = [src.split(":", 2)[2] for src, _ in t.transfers if src.startswith(f"bf:{side}:")]
            fighting = tuple((1.0, p, False) for kind in kinds for p in in_play_places(net, side, kind)
                             if p in net.places and p.split(":")[0] not in {"bf", "tapped", "new"})
            if fighting:
                flag, room = approximation_arc(net, "Indestructible")
                t.outputs.append((flag, Least(room, Lin(0.0, fighting, floor=0.0))))
        else:
            kind = str(t.provenance.get("kind"))
            ready = f"bf:{side}:{kind}"
            ending = next((p for p, _ in t.outputs if p.startswith(f"bf:{side}:")), None)
            if ending is None or not any(p == ready for p, _ in t.inputs):
                continue
            fighting_as = f"blocking:{side}:{kind}"
            if t.provenance.get("granted") or fighting_as not in net.places:
                continue  # its source's own (`_sparing_source`)
            net.add(replace(
                t, id=f"{t.id}@blocking", label=f"{t.label} (blocking)", inputs=[arc for arc in t.inputs if arc[0] != ready],
                reads=[*t.reads, (fighting_as, const(1))], guards=list(t.guards),
                resets=list(t.resets), transfers=list(t.transfers),
                outputs=[*(arc for arc in t.outputs if arc[0] != ending), approximation_arc(net, "Indestructible")],
                provenance={**t.provenance, "approximate": "indestructible given in combat"}))


def _spares(rule: Mapping[str, Any]) -> tuple[bool, bool, bool]:
    """What a rule does: (gives indestructible, puts a counter that spares, takes the keyword off)."""
    nodes = [n for n in _walk(rule) if isinstance(n, Mapping)]
    grants = any(n.get("kind") == "grantKeyword" and n.get("keyword") == INDESTRUCTIBLE or
                 n.get("kind") == "grantAbility" and any(k.get("kind") == INDESTRUCTIBLE for k in _walk(n.get("ability")))
                 for n in nodes)
    counters = any(n.get("counter") in SPARING_COUNTERS for n in nodes)
    takes = any(n.get("kind") == "removeKeywordsFromPermanents" and INDESTRUCTIBLE in (n.get("keywords") or ())
                for n in nodes)
    return grants, counters, takes


def _flag_moves(net: PetriNet, definitions: Mapping[str, Mapping[str, Mapping[str, Any]]]) -> None:
    """The opponent's moves that spare a permanent, or take the keyword off mine, unread."""
    side = "opponent"
    mine = any(q == "me" and INDESTRUCTIBLE in info["keywords"] for (q, _), info in net.kinds.items())
    by_card: dict[str, list[Transition]] = {}
    for t in net.transitions.values():
        if t.side == side and t.card and t.kind in {"cast", "activate", "trigger"}:
            by_card.setdefault(str(t.card), []).append(t)
    for name, moves in sorted(by_card.items()):
        for index, rule in enumerate(definitions.get(side, {}).get(name, {}).get("rules") or []):
            if not isinstance(rule, Mapping):
                continue
            grants, counters, takes = _spares(rule)
            if rule.get("kind") == "staticAbility":
                grants = False  # `_flag_statics`, or its kind's keyword
            regenerates = any(n.get("kind") == "installRegenerationShield" for n in _walk(rule))
            if not (grants or counters or takes and mine or regenerates):
                continue
            variants = [t for t in moves if t.kind != "cast" and t.provenance.get("ability") == index]
            if not variants or rule.get("kind") not in {"activatedAbility", "triggeredAbility"}:
                variants = [t for t in moves if t.kind == "cast"]
            if not (counters or takes and mine or
                    grants and not any(t.provenance.get("grant") == INDESTRUCTIBLE for t in variants) or
                    regenerates and not any(t.provenance.get("shield") for t in variants)):
                continue
            for t in variants:
                if not any(p == SPARED for p, _ in t.outputs):
                    t.outputs = [*t.outputs, approximation_arc(net, "Indestructible")]


def mark_spared(net: PetriNet, definitions: Mapping[str, Mapping[str, Mapping[str, Any]]],
                accepts: Callable[[Mapping[str, Any], Mapping[str, Any], Any], bool]) -> None:
    """Flag what spares a permanent and the net does not read (the module's table). `accepts` tells
    whether a filter accepts a creature kind. Run once every move is built."""
    net.place(SPARED, "rule", None, conserved=False)  # a position may hold it from the start
    net.sparing = sparing_cards(definitions)
    _flag_statics(net, definitions, accepts)
    _combat_grants(net)
    _flag_moves(net, definitions)


def shown_unread(net: PetriNet, side: str, kind: str, shown: Mapping[str, Any], keywords: list[str],
                 sparing: bool) -> bool:
    """Whether the Engine shows a creature spared in a way its kind does not read: a shield counter,
    or the keyword with no source in play whose static is flagged (`sparing`)."""
    counters = shown.get("counters")
    held = isinstance(counters, Mapping) and bool(counters.get("shield"))
    has = INDESTRUCTIBLE in (net.kinds.get((side, kind)) or {}).get("keywords", ())
    return held or INDESTRUCTIBLE in keywords and not has and not sparing

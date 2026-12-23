"""The opponent's answers the net leaves unread: an ability it may activate, or a spell it may cast,
that the net fires for nothing but its costs, or one holding an effect no builder reads. A proof
that leaves the opponent such an answer is no proof: the answer may stop the line, and the net does
not see it. Each one fills a place named after the effect left unread (`approxUnread<Effect>`),
and the search wins no position that holds one (`petri_net.unsure_places`)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator, Mapping
from typing import Any

from .petri_net import APPROX_PREFIX, Lin, PetriNet, Transition
from .petri_zones import IN_PLAY_ZONES

UNREAD = f"{APPROX_PREFIX}Unread"
NEVER_READ = frozenset({"preventDamage"})
"""Effects no builder reads: a move holding one is flagged even when its other effects are read
(all but the wards of `petri_ward`)."""
HARMLESS = frozenset({
    "bind", "chooseCardName", "chooseCards", "chooseOrder", "emitAbilitySignal", "lookAtHand", "lookAtTopCards",
    "payCost", "recordLibrarySearch", "revealCards", "revealHand", "scry", "shuffleZone", "surveil"})
"""Effects that only look at cards, order them or choose among them: unread, they flag nothing."""
CONTAINERS = frozenset({
    "chooseOneEffect", "chooseOption", "conditional", "conditionalEffect", "forEachObject", "forEachPlayer",
    "offerAction", "optionalAction", "optionalEffects", "performAction", "tryPayCost"})
"""Effects that hold others: those they hold are looked at in their place."""
_HELD = frozenset({"effects", "then", "else", "otherwise", "options", "action", "actions"})
_COST_TAKES = (*IN_PLAY_ZONES, "hand", "mana", "gy", "perms", "creatures", "ctr")
_COST_MAKES = ("storm", "gy", "exile", "tapped", "discarded")
"""The places a cost, or the cast itself, takes from and fills on its player's own side."""


def _effects(node: Any) -> Iterator[Mapping[str, Any]]:
    """Every effect of an effect list, those a container holds in its place."""
    for item in node if isinstance(node, list) else [node]:
        if not isinstance(item, Mapping):
            continue
        if item.get("kind") and item["kind"] not in CONTAINERS:
            yield item
            continue
        for key, value in item.items():
            if key in _HELD or key.startswith("on"):  # `onDeclined`, `onPerformed`, ...
                yield from _effects(value)


def move_rules(definition: Mapping[str, Any], t: Transition) -> list[Mapping[str, Any]]:
    """The rules a move carries out: the ability activated, or what the spell says."""
    rules = [r for r in definition.get("rules") or [] if isinstance(r, Mapping)]
    if t.kind == "cast":
        return [r for r in rules if r.get("kind") == "spellAbility"]
    index = t.provenance.get("ability")
    if not isinstance(index, int) or index >= len(rules):
        return []
    held = rules[index].get("ability")  # a keyword's own ability (cycling)
    return [held if isinstance(held, Mapping) else rules[index]]


def _only_costs(t: Transition) -> bool:
    """Whether a move changes nothing but what its costs do. The triggers it sets off are moves
    of their own."""
    side = str(t.side)

    def own(place: str, prefixes: tuple[str, ...]) -> bool:
        parts = place.split("@", 1)[0].split(":")
        return parts[0] in prefixes and len(parts) > 1 and parts[1] == side

    life = ("life", f"lifeLost:{side}")
    return not t.transfers and \
        all(own(p, _COST_TAKES) or p in life for p, _ in t.inputs) and \
        all(own(p, _COST_MAKES) or p in life or p.startswith("trig:") for p, _ in t.outputs)


def unread_arc(net: PetriNet, effect: str, *, add: bool = True) -> tuple[str, Lin]:
    """The output arc that flags a move for `effect` left unread. One token at most: an ability
    that costs nothing makes no new position each time."""
    place = f"{UNREAD}{effect[:1].upper()}{effect[1:]}"
    if add:
        net.place(place, "rule", None, conserved=False)
    return place, Lin(1.0, ((-1.0, place, False),), floor=0.0)


def approximation_arc(net: PetriNet, reason: str) -> tuple[str, Lin]:
    """The output arc that flags a move for the approximation `reason`, one token at most."""
    place = net.place(f"{APPROX_PREFIX}{reason}", "rule", None, conserved=False)
    return place, Lin(1.0, ((-1.0, place, False),), floor=0.0)


def mark_unread_answers(net: PetriNet, definitions: Mapping[str, Mapping[str, Mapping[str, Any]]],
                        side: str = "opponent") -> None:
    """Flag each ability and spell of `side` the net leaves unread. A move with several variants
    (its targets, its number) is read as soon as one of them does something: the others are
    choices that do nothing. Each mode of a spell is a move of its own. Run once every move is
    built."""
    moves: dict[tuple[Any, ...], list[Transition]] = defaultdict(list)
    for t in net.transitions.values():
        if t.kind in {"activate", "cast"} and t.side == side:
            moves[(t.kind, t.card, t.provenance.get("ability"), t.provenance.get("mode"))].append(t)
    for variants in moves.values():
        first = variants[0]
        if any(t.provenance.get("ward") or t.provenance.get("stays") for t in variants):
            continue  # read, and flagged where it is not (`petri_ward`); or on an indestructible permanent
        definition = definitions.get(side, {}).get(str(first.card)) or {}
        kinds = [str(e["kind"]) for rule in move_rules(definition, first) for e in _effects(rule.get("effects") or [])
                 if e["kind"] not in HARMLESS]
        never = [k for k in kinds if k in NEVER_READ]
        if not kinds or not (never or all(_only_costs(t) for t in variants)):
            continue
        name = (never or kinds)[0]
        arc = unread_arc(net, name)
        net.unclassified[f"unreadAnswer:{name}"] += 1
        for t in variants:
            t.outputs = [*t.outputs, arc]
            t.provenance = {**t.provenance, "approximate": f"the net does not read {name}"}

"""Playbook v5 choosing a card name (Disruptor Flute, Pithing Needle, Cabal Therapy), or a creature type for
its opponent's creatures (Plague Engineer).

Each name offered is put into the net as the card has it: the sources with that name blocked or taxed, for both
players; the copies in a hand discarded; the copies in three zones exiled. The turns that follow are played out from
there, on the same deals of the hidden cards as with no name chosen, and a name is worth what it adds to the net's
score for the player of the card. A name that no card met in a deal bears changes nothing in it: it is not played.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .effect_graph.cast_profile import matches
from .effect_graph.petri_build_names import is_chosen_name, naming, nodes
from .effect_graph.petri_net import PetriNet
from .effect_graph.turn_tree import TurnTree

Json = Mapping[str, Any]
Deal = tuple[Mapping[str, float], Mapping[str, Sequence[str]]]

STATED = "cardName:"
"""What an answer starts with when it states a name the Engine did not offer (`statedCardNames`)."""
NONE = ""
"""No name: what the others are measured against."""
LOOKED = 12
"""The deals a name is looked for in: met in none of them, it is worth what no name is."""
SHOWN = ("bf", "tapped", "new", "atk", "blocking", "hand", "gy")


def what_it_does(definition: Json) -> str | None:
    """How a card uses the name it asks: "keeps" (statics on it), "discards", "exiles" (from three zones), "reveals"
    (the library down to it), "shrinks" (the opponent's creatures of a type); None when it is not read."""
    if naming(definition) is not None:
        return "keeps"
    for node in nodes(definition.get("rules") or []):
        kind = node.get("kind")
        if kind == "discardCards" and is_chosen_name((node.get("cards") or {}).get("where")):
            return "discards"
        if kind == "revealFromTopUntilCount" and is_chosen_name(node.get("where")):
            return "reveals"
        if kind == "chooseCards" and (node.get("from") or {}).get("kind") == "union" and \
                all(is_chosen_name(part.get("where")) for part in node["from"].get("sets") or [{}]):
            return "exiles"
        if kind == "modifyPowerToughness" and shrink(node) is not None:
            return "shrinks"
    return None


def nameable(definition: Json, cards: Mapping[str, Json]) -> list[str]:
    """Of these cards, those the card's choice may name ("choose a nonland card name")."""
    where = next((n.get("where") for n in nodes(definition.get("rules") or []) if n.get("kind") == "chooseCardName"), None)
    return [name for name, card in cards.items() if not where or matches(card, where)]


def shrink(modifier: Json) -> tuple[float, float] | None:
    """The power and toughness a static gives the opponents' creatures of the chosen type."""
    objects = modifier.get("objects") or {}
    if (objects.get("controller") or {}).get("kind") != "opponentsOf" or \
            not any(n.get("kind") == "chosenCreatureType" for n in nodes(objects.get("where"))):
        return None
    amounts = [modifier.get("power") or {}, modifier.get("toughness") or {}]
    if any(a.get("kind") != "integer" for a in amounts):
        return None
    return float(amounts[0].get("value") or 0), float(amounts[1].get("value") or 0)


def faces(name: str) -> set[str]:
    return {name, *name.split(" // ")}


def _of_name(marking: Mapping[str, float], zone: str, side: str, name: str) -> list[str]:
    """The places of a zone that hold copies of the card named so."""
    head = f"{zone}:{side}:"
    return [p for p, v in marking.items() if v > 0 and p.startswith(head) and faces(p[len(head):]) & faces(name)]


def among(name: str, cards: Iterable[Any]) -> bool:
    """Whether a card of this name is among those a turn played."""
    return any(c and faces(str(c)) & faces(name) for c in cards)


def with_name(net: PetriNet, card: str, name: str, marking: Mapping[str, float]) -> dict[str, float]:
    """The position with `name` as the name my `card` chose, if it is still in play."""
    m = dict(marking)
    if any(m.get(f"{zone}:me:{card}", 0) > 0 for zone in SHOWN[:5]):
        for place in (p for p in net.places if p.startswith(f"named:me:{card}:") and faces(p.split(":", 3)[3]) & faces(name)):
            m[place] = m.get(place, 0.0) + 1
    return m


def applied(tree: TurnTree, marking: dict[str, float], order: dict[str, list[str]], does: str, card: str, name: str,
            target: str, definition: Json) -> tuple[dict[str, float], dict[str, list[str]]]:
    """The position once `card` of mine has `name` as the name (or the type) it chose."""
    m, net = dict(marking), tree.net
    if name == NONE:
        return m, order
    if does == "keeps":
        m = with_name(net, card, name, m)
    elif does in {"discards", "exiles"}:
        to = "gy" if does == "discards" else "exile"
        for zone in ("hand",) if does == "discards" else ("gy", "hand", "lib"):
            for place in _of_name(m, zone, target, name):
                n = m.pop(place)
                m[f"{zone}:{target}"] = max(0.0, m.get(f"{zone}:{target}", 0.0) - n)
                for p in (f"{to}:{target}", f"{to}:{target}:{place.split(':', 2)[2]}"):
                    m[p] = m.get(p, 0.0) + n
                if does == "discards" and f"discarded:{target}" in net.places:
                    m[f"discarded:{target}"] = m.get(f"discarded:{target}", 0.0) + n
        if does == "exiles":
            order = {**order, target: [c for c in order[target] if not faces(c) & faces(name)]}
    elif does == "reveals":
        cards = list(order["me"])
        at = next((i for i, c in enumerate(cards) if faces(c) & faces(name)), len(cards))
        m["lifeLost:me"] = m.get("lifeLost:me", 0.0) + at
        for i, c in enumerate(cards[:at + 1]):
            for p, step in ((f"lib:me:{c}", -1.0), ("lib:me", -1.0), *(((f"hand:me:{c}", 1.0), ("hand:me", 1.0)) if i == at else
                                                                       ((f"exile:me:{c}", 1.0), ("exile:me", 1.0)))):
                m[p] = max(0.0, m.get(p, 0.0) + step)
        order = {**order, "me": cards[at + 1:]}
        m = {p: v for p, v in m.items() if p != "known:me" and not p.startswith("top:me:")}
    elif does == "shrinks":
        less = next(s for n in nodes(definition.get("rules") or []) if n.get("kind") == "modifyPowerToughness"
                    and (s := shrink(n)) is not None)
        for kind in _kinds_of(tree, name):
            for place, by in zip((f"boost:opponent:{kind}", f"tough:opponent:{kind}"), less, strict=True):
                m[place] = m.get(place, 0.0) + by
    return m, order


def _kinds_of(tree: TurnTree, creature_type: str) -> list[str]:
    """The opponent's creature kinds of a type, tokens included when their name tells it."""
    out = []
    for (side, kind), info in tree.net.kinds.items():
        card = str(info.get("card") or kind)
        line = str((tree.cartes["opponent"].get(card) or {}).get("typeLine") or (card if info.get("token") else ""))
        if side == "opponent" and creature_type.casefold() in line.replace("—", " ").casefold().split():
            out.append(kind)
    return out


def meets(tree: TurnTree, root: Mapping[str, float], does: str, card: str, name: str, target: str, deal: Deal, turns: int) -> bool:
    """Whether a card this name changes something for is there in this deal: in play, in a hand, a graveyard, or drawn
    soon. A name with nothing to block or tax (a land that only makes mana) is met nowhere."""
    if does == "reveals":
        return True
    if does == "keeps" and not any(p.startswith(f"named:me:{card}:") and faces(p.split(":", 3)[3]) & faces(name)
                                   for p in tree.net.places):
        return False
    cards, order = deal
    known = {**root, **cards}
    if does == "shrinks":
        kinds = _kinds_of(tree, name)
        return any(known.get(f"{zone}:opponent:{k}", 0) > 0 for zone in SHOWN for k in kinds) or \
            bool(set(kinds) & set(order["opponent"][:turns + 1]))
    if does == "discards":
        return bool(_of_name(known, "hand", target, name))
    sides = ("me", "opponent") if does == "keeps" else (target,)
    return any(_of_name(known, zone, side, name) for zone in SHOWN for side in sides) or \
        any(faces(c) & faces(name) for side in sides for c in order[side][:turns + 1])


def target_of(raw: Json, player_id: str, source_id: str) -> str:
    """The player a spell that asks a name aims at, as its cast said it: me, or the opponent."""
    said = [e for e in raw.get("events") or [] if isinstance(e, Mapping) and e.get("kind") == "spellCast"
            and e.get("cardInstanceId") == source_id]
    aimed = [str(n["playerId"]) for n in nodes((said[-1].get("detail") or {}).get("targets") if said else None) if "playerId" in n]
    return "me" if aimed and aimed[0] == player_id else "opponent"


def entering(net: PetriNet, card: str, marking: Mapping[str, float]) -> dict[str, float]:
    """The position with my card on the battlefield, asked for a name as it enters."""
    m = dict(marking)
    t = net.transitions.get(f"cast:me:{card}") or net.transitions.get(f"play:me:{card}")
    for place, weight in t.outputs if t is not None else ():
        if not place.startswith("storm:"):
            m[place] = m.get(place, 0.0) + weight.value(marking)
    return m


__all__ = ["LOOKED", "NONE", "STATED", "among", "applied", "entering", "faces", "meets", "nameable", "with_name", "shrink", "target_of", "what_it_does"]

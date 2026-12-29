"""One card's links to shared hubs, as rows a relational table can store once for every card.

`card_links(card)` is a pure function of one card's Rule IR: each row links the card to a **hub** (a
zone or a resource of one player), never to another card, so the table grows with the cards and not
with the pairs. A deck's network is the rows of its cards (`network`): nothing is stored per deck.

A row (every value is JSON-able; the primary key is `card`, `n`):

- `card`, `n`: the card and the row's number in it;
- `hub`: `<side>:<zone or resource>`, the same key for every card: `me:graveyard`, `me:battlefield`,
  `me:stack` (spells cast), `me:hand`, `opponent:life`, `me:counters:ice`...;
- `direction`: `produces`, `consumes`, `reads` (counts it, or acts on what is there), `triggers on`
  (something arrives there, or leaves) or `answers` (an opponent's hub);
- `how`: the IR node it comes from in one word (cast, sacrifice, addMana, createTokens, count...);
- `filter`: the IR filter on the objects that pass, None for any;
- `object`: what is produced when it is known: the card itself or a token (type line, colours, mana
  value, size, keywords), else None: any card that matches `filter`;
- `other`: the hub at the other end of a move (from where, or to where);
- `amount`: how many, None when it varies; `least`: how many a reader needs before it works;
- `arc`: what the row is in the Petri net: `take` (tokens leave the hub), `put` (they arrive), `test` (they
  are only read, `least` of them), `event` (a trigger on them) or `inhibit` (at most so many);
- `transition`: the rule, or its option, the arc belongs to: arcs of one transition fire together;
- `limit`: once per turn and the like; `zone`: where the card is when the rule works, if not in play;
- `total`: what the cards chosen together may not pass ("total mana value 4 or less"), as the IR says it;
- `mana`: the colours an `addMana` row may give ("UB", "WUBRG", "C"), None when the game decides;
- `condition`: the IR condition the rule or the branch is under;
  The hub `me:targeted` is an event too: a target chosen among my permanents. Its producers have no
  `amount` when the choice costs nothing and can be made again and again (equip {0});
- `ability`, `rule`, `path`: the provenance in `rules` (rule -1: the card itself).

`incidence` turns rows into signed entries, one transition a column.

Rows come from the effect graph's walker (costs, moves, effects) and from `factors` (counts, triggers,
conditions, with their filters), so both read the same IR one way. Derived data (cast routes, lines) is
not stored.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from typing import Any

from ..effect_graph.cast_profile import card_colors, parse_cost
from ..effect_graph.factors import card_factors, filter_label, graveyard_moves
from ..effect_graph.graph import GraphBuilder
from ..effect_graph.walker import walk_card
from .card_rest import _walk, mana_colors, paragraphs, rest

Row = dict[str, Any]

FIELDS = ("card", "n", "hub", "direction", "how", "arc", "transition", "filter", "object", "other", "amount", "least",
          "limit", "zone", "condition", "ability", "rule", "path", "mana", "total")
SENT = {"destroyPermanent": "graveyard", "sacrificePermanent": "graveyard", "sacrificePermanents": "graveyard", "discardCards": "graveyard",
        "discardCard": "graveyard", "discardHand": "graveyard", "exilePermanent": "exile", "returnToOwnersHand": "hand",
        "returnPermanentToOwnersHand": "hand", "putPermanentOnOwnerLibrary": "library"}
"""Where the opponent's card goes, by what is done to it."""
ARCS = {"produces": "put", "consumes": "take", "reads": "test", "triggers on": "event", "answers": "take"}
BOARD = {"creatures": "Creature", "lands": "Land", "artifacts": "Artifact", "permanents": None}
"""The walker's battlefield resources: one hub here, the type is the filter."""
BASIC = {"Plains": "W", "Island": "U", "Swamp": "B", "Mountain": "R", "Forest": "G"}
"""The mana each basic land type gives (CR 305.6)."""
OPERATORS = {"==": lambda a, b: a == b, ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b,
             ">": lambda a, b: a > b, "<": lambda a, b: a < b, "!=": lambda a, b: a != b}
PLAIN = frozenset({"flying", "trample", "haste", "vigilance", "firstStrike", "doubleStrike", "deathtouch", "lifelink", "flash",
                   "menace", "reach", "defender", "indestructible", "hexproof", "shroud", "splitSecond", "shadow", "fear",
                   "intimidate", "skulk", "horsemanship", "protection", "ward", "enchant", "partner", "commanderEligibility"})
"""Keywords that say how a card fights or is cast: no hub, and nothing left unread."""
SKIPPED = frozenset({"has", "signals", "triggersOn", "requires", "recurs", "enables"})
"""Edges without a row: structure, or read with their filter by `factors` or `static`."""


# -- objects and filters ------------------------------------------------------------------------


def _keywords(rules: Iterable[Any]) -> list[str]:
    return sorted({str((r.get("ability") or {}).get("kind")) for r in rules
                   if isinstance(r, Mapping) and r.get("kind") == "keywordAbility"})


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def card_object(card: Mapping[str, Any]) -> dict[str, Any]:
    """What a filter can ask of the card, wherever it is."""
    return {"name": str(card.get("name")), "typeLine": str(card.get("typeLine") or ""),
            "manaCost": str(card.get("manaCost") or ""), "manaValue": int(parse_cost(card.get("manaCost"))["total"]),
            "colors": sorted(card_colors(card)), "power": card.get("power"), "toughness": card.get("toughness"),
            "keywords": _keywords(card.get("rules") or [])}


def _token_object(token: Mapping[str, Any]) -> dict[str, Any]:
    def size(key: str) -> Any:
        value = token.get(key)
        return value.get("value") if isinstance(value, Mapping) else value

    types, subtypes = token.get("types") or [], token.get("subtypes") or []
    line = str(token.get("typeLine") or " ".join(map(str, types)) + (" — " + " ".join(map(str, subtypes)) if subtypes else ""))
    return {"name": str(token.get("name") or "token"), "typeLine": line, "manaCost": "", "manaValue": 0, "colors": None,
            "power": size("power"), "toughness": size("toughness"), "keywords": [], "token": True}


COLORS = {"White": "W", "Blue": "U", "Black": "B", "Red": "R", "Green": "G"}


def object_matches(thing: Mapping[str, Any], where: Any) -> bool | None:
    """Whether an object (`card_object`, a token) passes an IR filter; None when the filter asks
    something the object does not tell (a choice, a state of the game)."""
    if not where:
        return True
    kind, value = where.get("kind"), where.get("value")
    line = str(thing.get("typeLine") or "")
    if kind in {"any", "canBeCastAsSpell", "isSpell"}:
        return True
    if kind in {"and", "or"}:
        found = [object_matches(thing, w) for w in where.get("operands") or []]
        stop = kind == "or"
        return stop if stop in found else None if None in found else not stop
    if kind == "not":
        inner = object_matches(thing, where.get("operand"))
        return None if inner is None else not inner
    if kind in {"cardTypeContains", "typeLineContains"}:
        return str(value).casefold() in line.casefold()
    if kind == "subtypeContains":
        return str(value).casefold() in re.split(r"[\s/]+", line.partition("—")[2].casefold())
    if kind == "isPermanentCard":
        return not thing.get("token") and "Instant" not in line and "Sorcery" not in line
    if kind == "isLegendary":
        return "Legendary" in line
    if kind == "isToken":
        return bool(thing.get("token"))
    if kind == "nameEquals":
        return str(thing.get("name")).casefold() == str(value).casefold()
    if kind == "hasKeyword":
        return None if thing.get("token") else str(value) in (thing.get("keywords") or [])
    if kind == "manaCostEquals":
        return str(thing.get("manaCost") or "").replace(" ", "") == str(value or "").replace(" ", "")
    colors = thing.get("colors")
    if kind == "colorContains":
        return None if colors is None else COLORS.get(str(value), str(value)) in colors
    if kind == "isColorless":
        return None if colors is None else not colors
    if kind == "compare":
        left, right = (_read(thing, where.get(side) or {}) for side in ("left", "right"))
        test = OPERATORS.get(str(where.get("operator")))
        return None if left is None or right is None or test is None else bool(test(left, right))
    return None


def _read(thing: Mapping[str, Any], number: Mapping[str, Any]) -> float | None:
    kind = number.get("kind")
    if kind == "integer":
        return _number(number.get("value"))
    if kind == "colorCountOf":
        return None if thing.get("colors") is None else float(len(thing["colors"]))
    field = {"manaValueOf": "manaValue", "powerOf": "power", "toughnessOf": "toughness"}.get(str(kind))
    return _number(thing.get(field)) if field else None


# -- one card -----------------------------------------------------------------------------------


def _at(card: Mapping[str, Any], path: str) -> tuple[Mapping[str, Any], Any]:
    """The IR node at a walker's path, and the condition of the innermost branch it is in."""
    node: Any = card
    condition: Any = None
    for step in re.findall(r"[^.\[\]]+", path):
        if isinstance(node, Mapping) and step == "then" and isinstance(node.get("condition"), Mapping):
            condition = node["condition"]
        try:
            node = node[int(step)] if isinstance(node, list) else node[step]
        except (KeyError, IndexError, TypeError, ValueError):
            return {}, condition
    return (node if isinstance(node, Mapping) else {}), condition


def _side(node_id: str) -> str:
    return node_id.split(":")[1]


def _moves_itself(node: Mapping[str, Any]) -> str | None:
    """The zone an effect sends its own card to; None when it moves something else, or nothing."""
    if not any(isinstance(node.get(key), Mapping) and node[key].get("kind") == "self" for key in ("cards", "object", "permanent")):
        return None
    if node.get("kind") == "moveCards":
        zone = (node.get("to") or {}).get("kind")
        return str(zone) if zone in {"exile", "library", "hand", "battlefield", "graveyard"} else None
    return {"returnToOwnersHand": "hand", "putPermanentOnOwnerLibrary": "library"}.get(str(node.get("kind")))


def _own_trips(effects: Any, path: str, condition: Any = None) -> Iterator[tuple[str, Any, str]]:
    """(zone, condition, path) of each effect by which a resolving spell sends its own card somewhere. An effect
    it only may do has a condition too. What it grants or creates has a self of its own: not read."""
    for i, node in enumerate(effects if isinstance(effects, list) else []):
        if not isinstance(node, Mapping):
            continue
        at = f"{path}[{i}]"
        if zone := _moves_itself(node):
            yield zone, condition, at
        for key in ("effects", "then", "else"):
            may = condition or node.get("condition") or {"kind": str(node.get("kind"))}
            if key == "else" and may:
                may = {"kind": "not", "operand": may}
            yield from _own_trips(node.get(key), f"{at}.{key}", may)


def _free(costs: Any) -> bool:
    return bool(costs) and all(c.get("kind") == "payMana" and parse_cost(c.get("manaCost"))["total"] == 0 for c in costs)


def _ordered(value: Any) -> Any:
    """The same JSON, its keys sorted: a database gives them back in its own order, and the rows must not change."""
    if isinstance(value, Mapping):
        return {key: _ordered(value[key]) for key in sorted(value)}
    return [_ordered(one) for one in value] if isinstance(value, (list, tuple)) else value


def _performed(node: Any, performer: Any = None) -> Any:
    """The same IR, with the player who does it ("each player may put a card from their hand") written on each
    choice and move inside what that player does, where the Engine says it once for the whole."""
    if isinstance(node, list):
        return [_performed(one, performer) for one in node]
    if not isinstance(node, Mapping):
        return node
    inner = node.get("performer") or performer
    out = {key: _performed(value, inner) for key, value in node.items()}
    return {**out, "performer": inner} if inner and node.get("kind") in {"chooseCards", "moveCards"} else out


def _together(where: Any, limits: Iterable[Any]) -> Any:
    """A filter, and what a limit on the whole choice asks of each card: "total mana value 4 or less" takes no
    card of more than 4. The total itself is in the row's `total`."""
    each = [{"kind": "compare", "left": {"kind": "manaValueOf", "object": {"kind": "candidate"}}, "operator": "<=", "right": one["value"]}
            for one in limits if one.get("kind") == "totalAtMost" and one.get("property") == "manaValue"]
    parts = [*([where] if where else []), *each]
    return where if not each else parts[0] if len(parts) == 1 else {"kind": "and", "operands": parts}


class _Links:
    def __init__(self, card: Mapping[str, Any]) -> None:
        self.card = card = _performed(_ordered(card))
        self.name = str(card.get("name"))
        self.rules = [r if isinstance(r, Mapping) else {} for r in card.get("rules") or []]
        self.rows: list[Row] = []
        self.seen: set[str] = set()
        self.paths: set[str] = set()
        self.settled: set[str] = set()
        self.thing = card_object(card)
        self.token = _token_object
        self.unmapped: list[dict[str, Any]] = []
        self.unread: list[str] = []

    def add(self, hub: str, direction: str, how: str, rule: int, path: str, **extra: Any) -> None:
        row: Row = {field: None for field in FIELDS}
        row.update(card=self.name, hub=hub, direction=direction, how=how, rule=rule, path=path, **extra)
        body = self.rules[rule] if 0 <= rule < len(self.rules) else {}
        row["ability"] = body.get("kind") or "card"
        if row["condition"] is None:
            row["condition"] = body.get("activationCondition") or body.get("condition")
        if direction == "answers" and row["other"] is None and how in SENT:
            row["other"] = f"opponent:{SENT[how]}"
        option = re.search(r"options\[(\d+)\]", path)
        row["transition"] = (f"r{rule}" + (f".o{option[1]}" if option else "") + (".given" if self.given(path) else "")) if rule >= 0 else how
        if hub == "me:mana" and direction == "produces":
            node = _at(self.card, path)[0]
            row["mana"] = self.basic() if rule < 0 else BASIC.get(str(node.get("subtype"))) or mana_colors(node.get("mana"))
        if limits := self.limits(path):
            row["filter"], row["total"] = _together(row["filter"], limits), limits
        row["arc"] = "inhibit" if how == "atMost" else ARCS[direction]
        limit = body.get("activationLimit") or body.get("triggerLimit") or {}
        row["limit"] = limit.get("kind")
        row["zone"] = body.get("activationZone") or body.get("triggerZone")
        self.paths.add(path)
        key = json.dumps([row[f] for f in FIELDS if f not in {"n", "path"}], sort_keys=True)
        if key not in self.seen:
            self.seen.add(key)
            row["n"] = len(self.rows)
            self.rows.append(row)

    def limits(self, path: str) -> list[Any]:
        """What the choice behind a move asks of the chosen cards as a whole (a total mana value)."""
        node = _at(self.card, path)[0]
        named = {str(c.get(key)) for c in (node.get("cards"), node.get("object"), node.get("permanent"), node.get("objects"))
                 if isinstance(c, Mapping) for key in ("decisionId", "id", "binding")} - {"None"}
        found = re.match(r"rules\[(\d+)\]", path)
        if not named or not found:
            return []
        return next((one.get("setConstraints") or [one["selectionConstraint"]] for one in _walk(self.rules[int(found[1])])
                     if (one.get("setConstraints") or one.get("selectionConstraint")) and str(one.get("id")) in named), [])

    def has(self, path: str, rule: int, node: Mapping[str, Any]) -> bool:
        """Whether an effect of a rule is in a row already."""
        if any(p.startswith(path) for p in self.paths):
            return True
        kind, mine = node.get("kind"), [row for row in self.rows if row["rule"] == rule]
        if any(isinstance(node.get(key), Mapping) and node[key].get("kind") == "self" for key in ("permanent", "card")) and \
                kind in {"sacrificePermanent", "discardCard"}:
            found = any(row["how"] in {"sacrificeSelf", "discardSelf"} for row in mine)
        elif kind == "exileCard" and any(row["how"] == "pitch" for row in mine):
            found = True
        else:
            found = self.rules[rule].get("kind") == "spellAbility" and _moves_itself(node) is not None  # `resolved`
        if found:
            self.settled.add(path)
        return found

    def told(self, path: str) -> bool:
        """Whether a row says it, the row of what holds it, or the same cost beside it; or nothing passes."""
        if path in self.settled or any(p.startswith(path) for p in self.paths):
            return True
        if any(path.startswith((p + ".", p + "[")) for p in self.paths | self.settled if "." in p):
            return True
        kind, beside = _at(self.card, path)[0].get("kind"), path.rpartition("[")[0]
        return beside.endswith("osts") and any(p.startswith(beside + "[") and _at(self.card, p)[0].get("kind") == kind for p in self.paths)

    def given(self, path: str) -> bool:
        """Whether a path is inside an ability the card gives to something else, or that its token has."""
        return ".token.abilities[" in path or any(
            str(_at(self.card, path[:found.start()])[0].get("kind")).startswith("grant") for found in re.finditer(r"\.ability[.\[]", path))

    def basic(self) -> str | None:
        line = str(self.card.get("typeLine") or "")
        return "".join(color for name, color in BASIC.items() if name in line) or None

    # what the card is

    def itself(self) -> None:
        thing = card_object(self.card)
        front = thing["typeLine"].split(" // ")[0]  # (the other half may be an Adventure)
        spell = "Instant" in front or "Sorcery" in front
        faces = [face.split("—")[0] for face in thing["typeLine"].split(" // ")]
        land = "Land" in faces[0]
        halves = any(rule.get("splitFaces") for rule in self.rules) or self.card.get("faces")
        if not land and (thing["manaCost"] or halves or self.card.get("manaCost") is None):  # no mana cost: never from the hand (CR 118.6)
            self.add("me:stack", "produces", "cast", -1, "card", object=thing, amount=1, other="me:hand")
        if not land and any("Land" in face for face in faces[1:]) and "splitFaces" in str([list(r) for r in self.rules]):
            self.add("me:battlefield", "produces", "landDrop", -1, "card", object=thing, amount=1, other="me:hand")  # its other face
        if spell:
            self.resolved(thing)
        else:
            self.add("me:battlefield", "produces", "landDrop" if land else "resolves", -1, "card", object=thing, amount=1,
                     other="me:hand" if land else "me:stack")

    def resolved(self, thing: Mapping[str, Any]) -> None:
        """Where a spell goes from the stack as it resolves (CR 608.2n): the graveyard, unless it sends itself
        elsewhere, in which case it is never there. One that does so on a condition has both ways."""
        trips = [(i, *trip) for i, rule in enumerate(self.rules) if rule.get("kind") == "spellAbility"
                 for trip in _own_trips(rule.get("effects"), f"rules[{i}].effects")]
        always = next((zone for _, zone, condition, _ in trips if condition is None), None)
        if always is None and any((rule.get("ability") or {}).get("kind") == "rebound" for rule in self.rules):
            always = "exile"
        self.add(f"me:{always or 'graveyard'}", "produces", "resolves", -1, "card", object=thing, amount=1, other="me:stack")
        for i, zone, condition, path in trips if always is None else []:
            self.add(f"me:{zone}", "produces", "resolves", i, path, object=thing, amount=1, other="me:stack", condition=condition)

    # what its abilities do (the effect graph's edges)

    def edges(self) -> None:
        builder = GraphBuilder()
        walk_card(builder, "me", self.card)
        self.unmapped = builder.unmapped
        for edge in builder.edges:
            origin = edge["provenance"]
            rule, path = origin.get("ability"), str(origin.get("path"))
            if rule == -1:  # a basic land type's mana
                self.add("me:mana", "produces", "addMana", -1, path, amount=1)
            if not isinstance(rule, int) or rule < 0:
                continue
            node, branch = _at(self.card, path)
            if edge["type"] == "recurs" and edge.get("keyword"):  # dredge: this very card, from the graveyard
                self.add("me:graveyard", "consumes", str(edge["keyword"]), rule, path, object=card_object(self.card),
                         amount=1, other="me:hand")
            if edge["type"] == "enables" and (perm := builder.nodes.get(edge["to"], {})).get("casts"):
                own = (node.get("object") or {}).get("kind") == "self"  # cast itself from another zone (Hogaak)
                self.add(f"me:{node.get('sourceZone') or 'hand'}" if own else "me:hand", "consumes", "castFree" if perm.get("free") else "castPermission", rule, path,
                         filter=perm.get("filter"), other="me:stack", object=card_object(self.card) if own else None)
            if edge["type"] not in SKIPPED and not (_moves_itself(node) and self.rules[rule].get("kind") == "spellAbility"):
                self.edge(edge, rule, path, node, branch)  # (a spell that moves itself: `resolved`)

    def edge(self, edge: Mapping[str, Any], rule: int, path: str, node: Mapping[str, Any], branch: Any) -> None:
        kind = str(edge["type"])
        action = node.get("action")
        zone = (node.get("cards") or {}).get("zone") if isinstance(node.get("cards"), Mapping) else None
        if kind == "moves" and (node.get("performer") or isinstance(node.get("cards"), Mapping) and node["cards"].get("kind") == "triggeringCard" or isinstance(zone, Mapping) and zone.get("players")):
            return  # `rest`: another player's own cards, or everyone's
        if node.get("kind") == "exileTargetCards" or isinstance(action, Mapping) and action.get("kind") in {"play", "cast"}:
            return  # `rest`: from which zone to which
        if ".modifiers[" in path and node.get("kind") in {"modifyPowerToughness", "reduceCastingCost"}:
            return  # `static` reads whose permanents or spells
        how = str(edge.get("effect") or edge.get("keyword") or edge.get("protection") or node.get("kind") or kind)
        quantity = edge.get("quantity")
        if isinstance(quantity, Mapping):
            amount = quantity.get("value") if quantity.get("kind") == "integer" else None
        elif node.get("kind") == "payMana":
            amount = int(parse_cost(node.get("manaCost"))["total"])
        elif node.get("kind") in {"payLife", "loseLife"}:
            amount = (node.get("amount") or {}).get("value")
        else:
            amount = 1
        extra: dict[str, Any] = {"amount": amount, "condition": branch}

        def hub(node_id: str) -> tuple[str, Any]:
            resource = node_id.split(":")[2] if node_id.startswith("res:") else ""
            where = edge.get("filter")
            if resource == "stack":
                where = where or self.chosen(rule, node)
            if resource in BOARD:
                where = where or self.chosen(rule, node)
                if where is None and BOARD[resource]:
                    where = {"kind": "cardTypeContains", "value": BOARD[resource]}
                return f"{_side(node_id)}:battlefield", where
            if resource == "counters":
                named = edge.get("counter") or node.get("counter")  # (or a kind chosen in play)
                return f"{_side(node_id)}:counters:{named if named and isinstance(named, str) else 'any'}", where
            return (f"{_side(node_id)}:{resource}" if resource else ""), where

        if kind == "moves":
            if node.get("kind") == "discardCard" and (node.get("card") or {}).get("kind") == "self":
                return  # `binned`: the card itself
            (source, where), (target, there) = hub(edge["from"]), hub(edge["to"])
            if source and target:
                # flashback, cycling, "return this card from your graveyard": this very card
                died = (node.get("cards") or {}).get("kind") == "triggeringCard" and \
                    ((self.rules[rule].get("event") or {}).get("object") or {}).get("kind") == "self"  # "when this creature dies, return it"
                itself = edge.get("keyword") and not source.endswith(":library") or _moves_itself(node) is not None or died
                own = {"object": card_object(self.card)} if itself else {}
                self.add(source, "consumes", how, rule, path, filter=where, other=target, **own, **extra)
                self.add(target, "produces", how, rule, path, filter=where or there, other=source, **own, **extra)
            return
        place, where = hub(edge["to"] if kind not in {"consumes", "reads"} else edge["from"])
        if not place:
            return
        opponent = place.startswith("opponent:")
        if kind == "consumes":
            if node.get("kind") == "sacrificePermanent":
                where = self.sacrificed(rule, node) or where
                if (node.get("permanent") or {}).get("kind") == "self":
                    return
                self.add("me:graveyard", "produces", "sacrifice", rule, path, filter=where, other="me:battlefield", **extra)
            self.add(place, "consumes", how, rule, path, filter=where, **extra)
        elif kind == "produces" and how in {"untapPermanent", "untapPermanents"}:
            self.untap(rule, path, node, branch)
        elif kind == "produces":
            thing = _token_object(node.get("token") or {}) if edge.get("token") else None
            if place.endswith(":battlefield") and thing is None and how == "modifyPowerToughness":
                sizes = [node.get(key) or {} for key in ("power", "toughness")]
                shrinks = any((s.get("value") or 0) < 0 or s.get("kind") == "subtract" and not (s.get("left") or {}).get("value")
                              for s in sizes)  # -2, or 0 minus X
                self.add("opponent:battlefield" if shrinks else place, "answers" if shrinks else "reads",
                         "shrink" if shrinks else "pump", rule, path, filter=where, **extra)
                return
            if how in {"becomeCreature", "setBasePowerToughness", "setCardTypes"}:
                thing = {**card_object(self.card), "typeLine": "Creature", "name": self.name}
            elif edge.get("costReduction"):
                return  # `counted` (its own cost) or `static` (others')
            drawn = f"{place.split(':')[0]}:library" if node.get("kind") == "drawCards" else None
            self.add(place, "produces", how, rule, path, filter=where, object=thing, other=drawn, **extra)
        elif kind == "targets" and opponent:
            aimed = node.get("permanent") or node.get("object") or node.get("objects") or {}
            if isinstance(aimed, Mapping) and aimed.get("kind") in {"self", "singleBoundObject"}:
                return  # its own permanent (a reanimated creature exiled at the end step)
            taken = place == "opponent:life"
            if place == "opponent:hand" and node.get("kind") == "drawCards":
                self.add(place, "produces", "drawCards", rule, path, other="opponent:library", **extra)
            else:
                self.add(place, "consumes" if taken else "answers", how, rule, path, filter=where, **extra)
        elif kind in {"affects", "protects", "copies"} and not opponent:
            self.add(place, "reads", how if kind != "copies" else "copy", rule, path, filter=where, **extra)

    def untap(self, rule: int, path: str, node: Mapping[str, Any], branch: Any) -> None:
        """An untap puts back what a tap cost takes (`me:untapped`), for the permanents it may name."""
        aimed = node.get("permanent") or node.get("objects") or {}
        kind = aimed.get("kind")
        if kind == "self":
            self.add("me:untapped", "produces", "untap", rule, path, object=card_object(self.card), amount=1, condition=branch)
        elif kind in {"chosenTarget", "eachPermanent"}:
            where = self.sacrificed(rule, {"permanent": aimed}) or aimed.get("where")
            self.add("me:untapped", "produces", "untap", rule, path, filter=where, amount=1 if kind == "chosenTarget" else None,
                     condition=branch)

    def costs(self) -> None:
        """What a rule spends of the card itself: its tap, its place in a zone; and where it works from."""
        for i, rule in enumerate(self.rules):
            for c, cost in enumerate(rule.get("costs") or []):
                if cost.get("kind") == "tap" and (cost.get("object") or {}).get("kind") == "self":
                    self.add("me:untapped", "consumes", "tap", i, f"rules[{i}].costs[{c}]", object=card_object(self.card), amount=1)
                elif cost.get("kind") == "exileSource":
                    self.add(f"me:{rule.get('activationZone') or 'battlefield'}", "consumes", "exileSource", i,
                             f"rules[{i}].costs[{c}]", object=card_object(self.card), amount=1, other="me:exile")
            for zone, condition, path in _own_trips(rule.get("effects"), f"rules[{i}].effects") if rule.get("kind") != "spellAbility" else []:
                if zone == "hand" and _at(self.card, path)[0].get("kind") == "returnToOwnersHand":  # a permanent that bounces itself
                    self.add("me:battlefield", "consumes", "returnToOwnersHand", i, path, object=card_object(self.card), amount=1,
                             other="me:hand", condition=condition)
                    self.add("me:hand", "produces", "returnToOwnersHand", i, path, object=card_object(self.card), amount=1,
                             other="me:battlefield", condition=condition)
            if (rule.get("activationZone") or rule.get("triggerZone")) == "graveyard":
                self.add("me:graveyard", "reads", "worksFrom", i, f"rules[{i}]", object=card_object(self.card))

    def chosen(self, rule: int, node: Mapping[str, Any]) -> Any:
        """The filter of the permanent a cost or an effect names by its choice ("return a Forest you control")."""
        for key in ("permanent", "object", "objects", "spell"):
            if isinstance(node.get(key), Mapping) and (where := self.sacrificed(rule, {"permanent": node[key]})) is not None:
                return where
        return None

    def sacrificed(self, rule: int, cost: Mapping[str, Any]) -> Any:
        """The filter of a sacrifice cost, or of any chosen permanent: its own, or its choice's."""
        chosen = str((cost.get("permanent") or {}).get("id", ""))
        for decision in (self.rules[rule].get("declaration") or {}).get("decisions") or []:
            if str(decision.get("id")) == chosen:
                return (decision.get("candidates") or {}).get("where")
        return cost.get("where")

    # what it counts, waits for and is paid with (`factors`, one rule at a time for the provenance)

    def counted(self) -> None:
        delve = [r for r in self.rules if (r.get("ability") or {}).get("kind") == "delve"]
        known = {json.dumps(f.as_dict(), sort_keys=True) for f in card_factors({**self.card, "rules": delve})} if delve else set()
        for i, rule in enumerate(self.rules):
            own = [rule] if rule in delve else [*delve, rule]
            for factor in card_factors({**self.card, "rules": own}):
                if factor.stat is None or rule not in delve and json.dumps(factor.as_dict(), sort_keys=True) in known:
                    continue
                self.factor(factor, i, rule)

    def factor(self, factor: Any, i: int, rule: Mapping[str, Any]) -> None:
        stat, path = factor.stat, f"rules[{i}]"
        whose = str(stat.get("owner") or stat.get("player") or stat.get("controller") or "me")
        side = "opponent" if whose in {"opponent", "each"} else "me"  # "each": that player's own, a punisher
        where = stat.get("where")
        if stat.get("stat") == "event":
            if factor.family != "eventRate":
                return
            event = rule.get("event") or {}
            events = event.get("events") if event.get("kind") == "oneOf" else [event]
            if stat["event"] in {"cast", "draw"} and any(e.get("opponentOfSourceController") for e in events or []):
                side = "opponent"
            nth = max((int(e.get("spellCastOrdinal") or e.get("drawOrdinal") or 1) for e in events or []), default=1)
            place, how, other = {
                "cast": ("stack", "cast", None), "draw": ("hand", "draw", f"{side}:library"),
                "landPlay": ("battlefield", "landPlay", f"{side}:hand"),
            }.get(str(stat["event"]), (None, None, None))
            if stat["event"] == "landPlay":
                where = {"kind": "cardTypeContains", "value": "Land"}
            if place is None:
                source, target = stat.get("from"), stat.get("to")
                place = target or source
                how = "leaves" if not target else "dies" if source == "battlefield" and target == "graveyard" else "arrives"
                other = f"{side}:{source}" if source and target else None
            if any(e.get("sourceIsSelf") for e in events or []):
                return  # its own cast
            self.add(f"{side}:{place}", "triggers on", str(how), i, f"{path}.event", filter=where, other=other,
                     least=nth if nth > 1 else None, condition=rule.get("eventCondition"))
            return
        if factor.family == "targets":
            return  # the walker's moves and answers
        if factor.family == "alternativeCost":
            self.add("me:hand", "consumes", "pitch", i, path, filter=where, amount=1, other="me:exile")
            return
        of = stat.get("of")
        if of == "counters":
            place = f"counters:{stat.get('counter')}"
        elif of == "spellsCast":
            place = "stack"
        elif of == "distinctCardTypes":
            place = "graveyard"
        else:
            place = "battlefield" if of in {"permanents", "distinctNames"} else str(stat.get("zone") or "")
        place = "graveyard" if place == "anyGraveyard" else place
        if not place:
            return
        limit = factor.threshold or {}
        gate = rule.get("activationCondition") or {}  # "activate only if you control three artifacts"
        if not limit and (gate.get("left") or {}).get("where") == where and gate.get("kind") == "compare":
            limit = {"operator": gate.get("operator"), "value": (gate.get("right") or {}).get("value")}
        least = limit.get("value") if limit.get("operator") in {">=", ">", "=="} else None
        how = {"costReduction": "costsLess", "condition": "condition"}.get(factor.family, str(of or "count"))
        if limit.get("operator") in {"<=", "<"}:
            how = "atMost"
        self.add(f"{side}:{place}", "reads", how, i, path, filter=where, least=least)

    # what it does to a group of permanents or spells (static abilities)

    def static(self) -> None:
        for i, rule in enumerate(self.rules):
            for m, modifier in enumerate(rule.get("modifiers") or [] if rule.get("kind") == "staticAbility" else []):
                path, kind = f"rules[{i}].modifiers[{m}]", modifier.get("kind")
                objects = modifier.get("objects") or {}
                foe = (modifier.get("players") or {}).get("kind") in {"eachPlayer", "opponentsOf"}
                if kind == "prohibitActivation":
                    self.add("opponent:battlefield", "answers", str(kind), i, path,
                             filter=(modifier.get("abilities") or {}).get("sourceWhere"))
                elif kind in {"additionalCastingCost", "prohibitCastFromZones"} and foe:
                    self.add("opponent:stack", "answers", str(kind), i, path, filter=modifier.get("where"))
                if kind == "reduceCastingCost":
                    self.add("me:stack", "reads", "costsLess", i, path, filter=modifier.get("where"),
                             amount=(modifier.get("amount") or {}).get("value"))
                if objects.get("kind") != "permanents" or (objects.get("controller") or {}).get("kind") == "opponentsOf":
                    continue
                if kind == "modifyPowerToughness":
                    power = (modifier.get("power") or {}).get("value") or 0
                    toughness = (modifier.get("toughness") or {}).get("value") or 0
                    if power < 0 or toughness < 0:
                        self.add("opponent:battlefield", "answers", "shrink", i, path, filter=objects.get("where"), amount=power)
                    else:
                        self.add("me:battlefield", "reads", "boost", i, path, filter=objects.get("where"), amount=power)
                elif kind == "addSubtype" and modifier.get("subtype") in BASIC:  # each land it takes also taps for that colour
                    self.add("me:battlefield", "reads", str(kind), i, path, filter=objects.get("where"))
                    self.add("me:mana", "produces", "addMana", i, path, filter=objects.get("where"))
                elif kind == "grantKeyword":
                    self.add("me:battlefield", "reads", "boost", i, path, filter=objects.get("where"))

        front = str(self.card.get("typeLine") or "").split(" // ")[0]
        if "Land" in front and self.basic() and not any(row["rule"] < 0 and row["hub"] == "me:mana" for row in self.rows):
            self.add("me:mana", "produces", "addMana", -1, "typeLine", amount=1)  # its land types, whatever else it says (CR 305.6)

    # what it targets, and what waits to be a target

    def targeted(self) -> None:
        for i, rule in enumerate(self.rules):
            event = rule.get("event") or {}
            by = (event.get("targetingStackObject") or {}).get("controller") or {}
            if event.get("kind") == "becameTarget" and by.get("kind") != "opponentsOf":
                own = (event.get("object") or {}).get("kind") == "self"
                self.add("me:targeted", "triggers on", "targeted", i, f"rules[{i}].event", object=card_object(self.card) if own else None)
            if any(row["rule"] == i and row["direction"] == "answers" for row in self.rows):
                continue  # it would hurt mine
            keyword = rule.get("ability") or {}
            if keyword.get("kind") == "equip":
                self.add("me:targeted", "produces", "equip", i, f"rules[{i}]", filter={"kind": "cardTypeContains", "value": "Creature"},
                         amount=None if _free(keyword.get("costs")) else 1)
            for decision in (rule.get("declaration") or {}).get("decisions") or []:
                among = decision.get("candidates") or {}
                if decision.get("kind") != "chooseTargets" or among.get("kind") != "permanents" \
                        or (among.get("controller") or {}).get("kind") in {"opponentsOf", "playersExcept"}:
                    continue
                again = rule.get("kind") == "activatedAbility" and _free(rule.get("costs")) and not rule.get("activationLimit")
                self.add("me:targeted", "produces", "targets", i, f"rules[{i}]", filter=among.get("where"), amount=None if again else 1)

    # how it goes to the graveyard by itself

    def binned(self) -> None:
        for i, rule in enumerate(self.rules):
            for feed in graveyard_moves({**self.card, "rules": [rule]}):
                if feed.how == "sacrifice" and feed.ability == "keywordAbility":  # a flashback paid with a creature
                    for hub, direction, other in (("me:battlefield", "consumes", None), ("me:graveyard", "produces", "me:battlefield")):
                        self.add(hub, direction, "sacrificePermanent" if other is None else "sacrifice", i, f"rules[{i}].ability",
                                 filter=feed.filter, amount=1, other=other)
                if feed.how in {"sacrificeSelf", "discardSelf"}:
                    self.add("me:graveyard", "produces", feed.how, i, f"rules[{i}].costs", object=card_object(self.card),
                             amount=1, other="me:battlefield" if feed.how == "sacrificeSelf" else "me:hand")


def _halves(card: Mapping[str, Any]) -> Iterator[tuple[str, str, Mapping[str, Any]]]:
    """The other sets of rules a card holds, with a mark and their path: the halves of a split or two-faced card, an Adventure."""
    for i, rule in enumerate(card.get("rules") or []):
        if not isinstance(rule, Mapping):
            continue
        for f, face in enumerate(rule.get("splitFaces") or []):
            yield f"face{f}", f"rules[{i}].splitFaces[{f}]", face
        if rule.get("kind") in {"adventureSpell", "prepareSpell"} and isinstance(rule.get("spell"), Mapping):
            yield "adventure", f"rules[{i}].spell", rule["spell"]


def _links(card: Mapping[str, Any]) -> _Links:
    links = _Links(card)
    links.itself()
    links.edges()
    links.costs()
    links.counted()
    links.static()
    links.targeted()
    links.binned()
    links.unread = rest(links)
    for mark, path, half in _halves(links.card):
        part = _links({**half, "name": links.name})
        number = int(path[6:path.index("]")])
        for row in part.rows:
            if row["rule"] >= 0 or row["how"] == "addMana":
                links.rows.append({**row, "n": len(links.rows), "rule": number, "path": f"{path}.{row['path']}",
                                   "transition": f"r{number}.{mark}.{row['transition']}"})
        links.unread += _unread(part)
    return links


def card_links(card: Mapping[str, Any]) -> list[Row]:
    """The card's rows, in a stable order. A card without rules only says what it is."""
    return _links(card).rows


# -- a deck, from the rows of its cards -----------------------------------------------------------


def network(rows: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, list[Mapping[str, Any]]]]:
    """A deck's network from the rows of its cards alone: hub -> direction -> rows."""
    out: dict[str, dict[str, list[Mapping[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        out[str(row["hub"])][str(row["direction"])].append(row)
    return {hub: dict(sides) for hub, sides in out.items()}


def incidence(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The net's entries from stored rows: one per arc, `transition` (card and rule), `place`, `weight`
    (signed; None when the amount varies; 0 for an arc that only tests), `arc`, `filter`, `object`,
    `least`, `limit`. The other end of a move and the mana of a cast are written once in the rows
    (`other`, the object's mana value) and spelled out here."""
    kept = list(rows)
    taken = {(r["card"], r["transition"], r["path"], r["hub"]) for r in kept if r["arc"] == "take"}
    out: list[dict[str, Any]] = []

    def entry(row: Mapping[str, Any], place: str, arc: str, amount: Any) -> None:
        sign = {"put": 1, "take": -1}.get(arc, 0)
        out.append({"transition": f"{row['card']}#{row['transition']}", "place": place, "arc": arc,
                    "weight": 0 if not sign else None if amount is None else sign * amount,
                    **{key: row[key] for key in ("filter", "object", "least", "limit")}})

    for row in kept:
        entry(row, str(row["hub"]), str(row["arc"]), row["amount"])
        if row["arc"] == "put" and row.get("other") and (row["card"], row["transition"], row["path"], row["other"]) not in taken:
            entry(row, str(row["other"]), "take", row["amount"])
        if row["arc"] == "put" and row["how"] == "cast" and row["object"]["manaValue"]:
            entry({**row, "filter": None, "object": None}, "me:mana", "take", row["object"]["manaValue"])
    return out


def objects_of(rows: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """What each card is, from its own rows."""
    return {str(r["card"]): r["object"] for r in rows if r["rule"] == -1 and r.get("object")}


HELD = ("hand", "library")
"""Zones whose objects are the deck's cards as they are: a need there is met by the card itself."""


def supplies(need: Mapping[str, Any], rows: Sequence[Mapping[str, Any]], objects: Mapping[str, Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """The row by which one card (its `rows`) meets another's `need`, or None. `objects`: what the
    deck's cards are, for a producer that moves any card of a filter. A filter that asks more than a card
    tells ("mana value equal to its counters") is met by what may pass it."""
    side, _, place = str(need["hub"]).partition(":")
    where = need.get("filter")
    if need.get("object"):  # the need is for one very card: to be untapped, or to be in the graveyard
        objects = {str(need["card"]): need["object"]}
    else:
        objects = {name: thing for name, thing in objects.items() if name != need["card"]}
    if need["hub"] == "me:untapped":
        return next((r for r in rows if r["hub"] == "me:untapped" and r["direction"] == "produces" and (
            r["card"] == need["card"] if r.get("object") else object_matches(need["object"], r.get("filter")) is not False)), None)
    if place == "targeted":
        thing = need.get("object")
        found = [r for r in rows if r["hub"] == need["hub"] and r["direction"] == "produces" and r["card"] != need["card"]
                 and (thing is None or object_matches(thing, r.get("filter")) is not False)]
        return min(found, key=lambda r: r["amount"] is not None, default=None)  # again and again first
    held = side == "me" and (place in HELD and need["direction"] == "consumes"
                             or place == "library" and need["direction"] == "reads")  # (what the top card is)
    for row in rows:
        if held:
            if row["rule"] == -1 and row.get("object") and object_matches(row["object"], where) is not False:
                return row
            continue
        if row["hub"] != need["hub"] or row["direction"] != "produces":
            continue
        if need["direction"] == "triggers on" and need.get("other") and row.get("other") != need["other"]:
            continue
        if need["how"] == "draw" and (row.get("amount") or 1) + 1 < int(need.get("least") or 1):
            continue  # "your third card each turn": the turn's draw and a card that draws two
        if row.get("object"):
            fits = object_matches(row["object"], where)
            if row["how"] == "createTokens" and fits is None:
                continue  # (a token's colours are not in the rows)
            if fits is not False and (not need.get("object") or row["card"] == need["card"]):
                return row
        elif not row.get("other"):
            continue  # nothing says what it brings
        elif side == "opponent" or any(False not in (object_matches(o, where), object_matches(o, row.get("filter")))
                                       for o in objects.values()):
            return row
    return None


def _unread(links: _Links) -> list[str]:
    known = {row["rule"] for row in links.rows if row["how"] != "lifelink"}  # (its other keywords are still to say)
    unread = list(links.unread)
    for gap in links.unmapped:
        at = int(gap["ability"]) if isinstance(gap.get("ability"), int) else -1
        inside = 0 <= at < len(links.rules) and links.rules[at].get("kind") in {"keywordAbility", "keywordAbilityGroup"}
        if inside and not any(p.startswith(str(gap.get("path"))) for p in links.paths):
            unread.append(str(gap["kind"]))  # (`rest` went through every other rule)
    for i, rule in enumerate(links.rules):
        if i in known or rule.get("kind") not in {"keywordAbility", "keywordAbilityGroup"}:
            continue
        keywords = [rule.get("ability") or {}, *(rule.get("abilities") or [])]
        unread += sorted({f"keyword:{k.get('kind')}" for k in keywords if k} - {f"keyword:{k}" for k in PLAIN}
                         - {f"keyword:{k.get('kind')}" for k in keywords if str(k.get("kind")).endswith("walk")})
    return unread


def unread_parts(card: Mapping[str, Any]) -> list[str]:
    """What no row is made from: each effect, cost or keyword that is in no row and is not neutral, by its IR
    kind, and `text` when the card has more paragraphs than compiled rules. What is said of such a card may be
    incomplete; a card with nothing here was read whole."""
    unread = set(_unread(_links(card)))
    texts, rules = paragraphs(card)
    if texts > rules:
        unread.add("text")
    return sorted(unread)


# -- how common a need is --------------------------------------------------------------------------


def is_need(row: Mapping[str, Any]) -> bool:
    """Whether the row waits for something other cards may bring to its hub."""
    return row["direction"] in {"consumes", "reads", "triggers on"} and str(row["hub"]).partition(":")[2] not in {"mana", "life"}


def need_key(row: Mapping[str, Any]) -> str:
    """The need as a stable key: its hub, where the object comes from, and its filter."""
    held = str(row["hub"]).partition(":")[2] in HELD and row["direction"] == "consumes"
    origin = f" from {row['other']}" if row["direction"] == "triggers on" and row.get("other") else ""
    label = "itself" if row.get("object") else filter_label(row.get("filter"))
    return f"{row['hub']}{' holds' if held else origin} [{label}]"


def common_needs(rows: Iterable[Mapping[str, Any]], least: float = 0.1) -> dict[str, float]:
    """The share of all cards that meet each need, from every card's rows; the ones under `least` are
    left out. This is a count over the table, to run again as cards are added."""
    of: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        of[str(row["card"])].append(row)
    objects = objects_of(row for own in of.values() for row in own)
    out: dict[str, float] = {}
    for need in (row for own in of.values() for row in own if is_need(row)):
        key = need_key(need)
        if key not in out:
            out[key] = round(sum(supplies(need, own, objects) is not None for own in of.values()) / len(of), 3)
    return {key: share for key, share in sorted(out.items(), key=lambda kv: (-kv[1], kv[0])) if share >= least}

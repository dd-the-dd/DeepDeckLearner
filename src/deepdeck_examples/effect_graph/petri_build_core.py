"""Net builder, layer 1: the state every rule family shares.

Owns what the builder reads from the two decks (`__init__`), the IR quantities as arc weights,
the filters on cards and kinds, the enter and event signals, and what a permanent leaving the
battlefield takes with it.

`NetBuilder` is one class cut into layers, each in its own module and each a subclass of the
layer below, so a rule family calls only the families under it:
core, statics, effects, mana, counters, targets, zones, attachments, casts, abilities, combat,
stack, then `petri_builder.NetBuilder` (the build order).
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .petri_ir import (
    COLOR_LETTERS,
    EVENT_AMOUNTS,
    OWN_COUNTERS_ELSEWHERE,
    RETURNED_AS,
    X_DECISION,
    Dig,
    Give,
    _counters_abilities,
    _event_cost,
    _is_type,
    _keywords,
    _kind_matches,
    _main_deck,
    _number,
    _permanent_types,
    _power,
    _returned_types,
    _spell_x,
    _split_faces,
    _target_controllers,
    _target_power_life,
    _token_key,
    _toughness,
    _wished,
    _x_in_costs,
)
from .petri_kinds import (
    MADE_TOKEN,
    UNKNOWN_KINDS,
    derive_kind,
    in_play_places,
    lineage,
    owner_of,
    power_of,
    register_kind,
    same_kind,
    toughness_of,
)
from .petri_net import BIG_GUARD, Expr, Guard, Least, Lin, Transition, const, tokens
from .petri_turn import rules_net
from .petri_zones import BATTLEFIELD_ZONES, IN_PLAY_ZONES, KNOWN_DEPTH, KNOWN_DEPTH_CAP, _other

BOUND_COUNTS = frozenset({"countPermanents", "countCards", "countPlayerCounters", "countOpponentCounters",
                          "integer", "add", "multiply", "subtract", "devotion", "manaValueOf"})
"""The kinds of a `bind` value read as a number (`_bindings`), not as objects."""


def _pips(cost: str, colors: Sequence[str]) -> int:
    """The mana symbols of `cost` ("{1}{B}{B}", "{B/G}") that are of one of `colors` (letters)."""
    return sum(1 for symbol in re.findall(r"\{([^}]*)\}", cost) if any(c in symbol.split("/") for c in colors))


_ON_BATTLEFIELD = tuple(f"{zone}:" for zone in BATTLEFIELD_ZONES)
FUSED = " (fused)"
"""The suffix of a split card's fused spell: `<card> (fused)` (`_fused_definition`)."""


def _namespaced(node: Any, ids: Mapping[str, str]) -> Any:
    """`node` with every string equal to a decision id of `ids` renamed."""
    if isinstance(node, str):
        return ids.get(node, node)
    if isinstance(node, Mapping):
        return {key: _namespaced(value, ids) for key, value in node.items()}
    if isinstance(node, list):
        return [_namespaced(value, ids) for value in node]
    return node


def _fused_definition(definition: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """A split card whose halves all have fuse (CR 702.102), as the one spell its fused cast is:
    both halves' mana costs, and their rules in order, each half's decisions renamed
    `fuse<i>:<id>` so its targets stay its own (as the Engine does). A sorcery half makes it a
    sorcery (CR 702.102d). None for any other card."""
    faces = _split_faces(definition)
    if len(faces) < 2 or not all(any(
            isinstance(r, Mapping) and r.get("kind") == "keywordAbility"
            and (r.get("ability") or {}).get("kind") == "fuse" for r in face.get("rules") or []) for face in faces):
        return None
    rules: list[Any] = []
    for index, face in enumerate(faces):
        for rule in face.get("rules") or []:
            if not isinstance(rule, Mapping):
                continue
            ids = {str(d["id"]): f"fuse{index}:{d['id']}"
                   for d in (rule.get("declaration") or {}).get("decisions") or []
                   if isinstance(d, Mapping) and isinstance(d.get("id"), str)}
            rules.append(_namespaced(rule, ids))
    sorcery = any("Sorcery" in str(face.get("typeLine") or "") for face in faces)
    return {"name": f"{definition.get('name')}{FUSED}",
            "typeLine": "Sorcery" if sorcery else str(faces[0].get("typeLine") or "Instant"),
            "manaCost": "".join(str(face.get("manaCost") or "") for face in faces), "rules": rules,
            "fusedFrom": str(definition.get("name"))}


def _granted_abilities(definition: Mapping[str, Any]) -> list[tuple[Mapping[str, Any], set[str]]]:
    """The activated abilities a card's spell grants a chosen target creature until end of turn,
    each with whose creature the target may be ("own", "foe": its candidates' controller; its
    controller activates the ability, CR 113.6)."""
    from .cast_profile import _walk

    found: list[tuple[Mapping[str, Any], set[str]]] = []
    for index, rule in enumerate(definition.get("rules") or []):
        if not isinstance(rule, Mapping) or rule.get("kind") != "spellAbility":
            continue
        for position, effect in enumerate(rule.get("effects") or []):
            for node in _walk(effect):
                ability = node.get("ability") if node.get("kind") == "grantAbility" else None
                if isinstance(ability, Mapping) and ability.get("kind") == "activatedAbility" and \
                        (node.get("object") or {}).get("kind") == "chosenTarget" and node.get("duration"):
                    holders = _target_controllers(definition, f"rules[{index}].effects[{position}]") \
                        if node is effect else {"own"}
                    found.append((ability, holders))
    return found


def _face_rules(definition: Mapping[str, Any], face: int) -> list[Mapping[str, Any]]:
    """The rules of one face of a transforming card (CR 712.8), each at its place in the card's list: the other face's
    leave a marker there, so an ability keeps the number the Engine gives it."""
    return [{key: value for key, value in r.items() if key != "activeFaceIndex"} if (r.get("activeFaceIndex") == 1) == (face == 1)
            else {"kind": "rulesMarker", "marker": "otherFace"}
            for r in definition.get("rules") or [] if isinstance(r, Mapping)]


def _front_face(definition: Mapping[str, Any]) -> Mapping[str, Any]:
    """A transforming card as it enters: its front face's type line and rules only; any other card as it is."""
    back = _back_face(definition)
    if back is None:
        return definition
    return {**definition, "typeLine": str(definition.get("typeLine") or "").split(" // ")[0], "rules": _face_rules(definition, 0)}


def _back_face(definition: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The back face of a transforming card, as a definition: its name, type line and body from
    the `transformFaces` marker, its rules those the IR marks active on face 1."""
    for rule in definition.get("rules") or []:
        faces = rule.get("transformFaces") if isinstance(rule, Mapping) and rule.get("kind") == "rulesMarker" else None
        if not isinstance(faces, list) or len(faces) < 2 or not isinstance(faces[1], Mapping) or not faces[1].get("name"):
            continue
        rules = _face_rules(definition, 1)
        return {**{key: faces[1].get(key) for key in ("name", "typeLine", "power", "toughness", "loyalty")},
                "manaCost": "", "rules": rules, "transformedFrom": definition.get("name")}
    return None


def _aura_granted_abilities(definition: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The activated abilities an Aura's statics grant the permanent it enchants
    (`grantActivatedAbility` on `attachedPermanent`)."""
    out: list[Mapping[str, Any]] = []
    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("kind") != "staticAbility":
            continue
        for modifier in rule.get("modifiers") or []:
            if isinstance(modifier, Mapping) and modifier.get("kind") == "grantActivatedAbility" and \
                    (modifier.get("objects") or {}).get("kind") == "attachedPermanent" and \
                    isinstance(modifier.get("ability"), Mapping):
                out.append(modifier["ability"])
    return out


def _printed_tests(where: Any) -> bool:
    """A filter made only of tests a card's printed characteristics settle, with a number in it (its
    power, its toughness, its mana value compared with a constant)."""
    if not isinstance(where, Mapping):
        return False
    kind = where.get("kind")
    if kind in {"and", "or", "not"}:
        operands = [where.get("operand")] if kind == "not" else list(where.get("operands") or [])
        settled = [o for o in operands if isinstance(o, Mapping) and
                   (o.get("kind") in {"cardTypeContains", "subtypeContains"} or _printed_tests(o))]
        return len(settled) == len(operands) and any(_printed_tests(o) for o in operands)
    return kind == "compare" and (where.get("left") or {}).get("kind") in {"powerOf", "toughnessOf", "manaValueOf"} and \
        ((where.get("left") or {}).get("object") or {"kind": "candidate"}).get("kind") == "candidate" and \
        (where.get("right") or {}).get("kind") == "integer"


def _types_accept(types: frozenset[str], where: Any) -> bool | None:
    """Whether a permanent of card types `types` passes a filter's type tests: True or False
    when they settle it, None when other tests (a colour, a power, a name) decide."""
    from .walker import BASIC_TYPES

    if not isinstance(where, Mapping):
        return None
    kind = where.get("kind")
    if kind == "cardTypeContains":
        return str(where.get("value")) in types
    if kind == "subtypeContains" and where.get("value") in BASIC_TYPES:
        return None if "Land" in types else False  # a basic land type is a land's
    if kind == "not":
        inner = _types_accept(types, where.get("operand"))
        return None if inner is None else not inner
    if kind in {"and", "or"}:
        found = [_types_accept(types, w) for w in where.get("operands") or []]
        settled, unsettled = (False, True) if kind == "and" else (True, False)
        if settled in found:
            return settled
        return unsettled if found and all(r is unsettled for r in found) else None
    return None


def _starting_loyalty(definition: Mapping[str, Any]) -> int | None:
    """A planeswalker's printed loyalty, the loyalty it enters with (CR 306.5b): the Engine's
    `startingLoyalty` rules marker, else a numeric `loyalty` on the card; None when neither says
    (an older Engine, a printed X)."""
    for rule in definition.get("rules") or []:
        marker = rule.get("startingLoyalty") if isinstance(rule, Mapping) else None
        if isinstance(marker, Mapping) and marker.get("kind") == "integer":
            return int(_number(marker.get("value")))
    printed = definition.get("loyalty")
    return int(str(printed).strip()) if printed is not None and str(printed).strip().isdigit() else None


def _bindings(definition: Mapping[str, Any]) -> dict[str, Any]:
    """A card's bound values: `stats`, the decision ids an additional sacrifice binds to the
    sacrificed creature's power or toughness; `sacrificed`, the bindings of the objects its
    effects sacrifice; `dealt`, the bindings of the damage its effects deal, to their amount;
    `chosen`, the bindings of the numbers its effects choose as they resolve; `values`, the
    numbers a `bind` names ("where X is the number of ..."), to their quantity."""
    out: dict[str, Any] = {"stats": {}, "sacrificed": set(), "dealt": {}, "chosen": set(), "values": {}}
    stack: list[Any] = [definition.get("rules")]
    while stack:
        node = stack.pop()
        if isinstance(node, Mapping):
            if node.get("kind") == "sacrificePermanent":
                for key, stat in (("bindPowerAs", "power"), ("bindToughnessAs", "toughness")):
                    if node.get(key):
                        out["stats"][str(node[key])] = stat
            if node.get("kind") == "sacrificePermanents" and node.get("bind"):
                out["sacrificed"].add(str(node["bind"]))
            if node.get("kind") == "chooseNumber" and node.get("bind"):
                out["chosen"].add(str(node["bind"]))
            if node.get("kind") == "dealDamage" and node.get("bindDealtAs") and node.get("amount") is not None:
                out["dealt"][str(node["bindDealtAs"])] = node["amount"]
            if node.get("kind") == "loseLife" and node.get("bind") and node.get("amount") is not None:
                out["dealt"][str(node["bind"])] = node["amount"]  # "you gain life equal to the life lost"
            if node.get("kind") == "bind" and node.get("id") and isinstance(node.get("value"), Mapping) and \
                    str(node["value"].get("kind")) in BOUND_COUNTS:
                out["values"][str(node["id"])] = node["value"]
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return out


def _paid_x(definition: Mapping[str, Any]) -> bool:
    """A card with an activated ability that announces X and pays it in its costs."""
    return any(isinstance(rule, Mapping) and rule.get("kind") == "activatedAbility" and _x_in_costs(rule)
               for rule in definition.get("rules") or [])


CREATURES: Mapping[str, Any] = {"kind": "cardTypeContains", "value": "Creature"}
"""The filter "creature"."""
STATIC_FLAGS = ("entersTapped:", "staticKw:")
"""The places a static holds while its source is on the battlefield (`anthems_leave` takes them back)."""
TARGET_POWER = "bound:target:power"
TARGET_MANA = "bound:target:manaValue"
"""The amount of a life gain equal to the target's power, until `expand_targets` knows the target."""
TOKEN_TIMES = "tokenTimes:"


def _worked_out(kind: str, left: Expr, right: Expr) -> Expr | None:
    """The sum, difference or product of two weights as one weight (never under 0); None for a product of
    two counts and for a sum with a weight that is no plain count, which no weight says."""
    if kind == "multiply":
        by, counted = (left.constant(), right) if left.constant() is not None else (right.constant(), left)
        if by is None or by < 0:
            return None
        if isinstance(counted, Least):
            a, b = _worked_out(kind, const(by), counted.a), _worked_out(kind, const(by), counted.b)
            return Least(a, b) if a is not None and b is not None else None
        return Lin(by * counted.const, tuple((by * c, p, h) for c, p, h in counted.terms), floor=by * counted.floor) \
            if isinstance(counted, Lin) else None
    if not isinstance(left, Lin) or not isinstance(right, Lin):
        return None
    sign = -1.0 if kind == "subtract" else 1.0
    return Lin(left.const + sign * right.const, (*left.terms, *((sign * c, p, h) for c, p, h in right.terms)), floor=0.0)


def _token_extra(weight: Expr) -> bool:
    """The part of an arc that is there only with a token multiplier (`BuilderCore.times_tokens`)."""
    return isinstance(weight, Least) and isinstance(weight.b, Lin) and \
        any(place.startswith(TOKEN_TIMES) for _, place, _ in weight.b.terms)


def _counters_entered_with(definition: Mapping[str, Any], sizes: bool = False) -> list[tuple[str, float]]:
    """The counters a permanent enters with whatever happens (two depletion counters, three mining counters):
    (kind, number), but the kinds the net keeps elsewhere; `sizes`: the +1/+1 and -1/-1 ones only."""
    out = []
    for rule in definition.get("rules") or []:
        event = (rule.get("event") or {}) if isinstance(rule, Mapping) and rule.get("kind") == "replacementEffect" else {}
        if event.get("kind") != "wouldEnterBattlefield" or (event.get("object") or {}).get("kind") != "self" or \
                rule.get("condition"):
            continue
        for effect in rule.get("replacement") or []:
            if isinstance(effect, Mapping) and effect.get("kind") == "putEnteringCounters" and \
                    (effect.get("counter") in {"+1/+1", "-1/-1"} if sizes else effect.get("counter") not in OWN_COUNTERS_ELSEWHERE) and \
                    (effect.get("count") or {}).get("kind") == "integer":
                out.append((str(effect.get("counter")), _number(effect["count"].get("value"))))
    return out


class BuilderCore:
    """What the builder reads from the decks, and the helpers every rule family uses."""

    # set by `NetBuilder.build` (the top layer) before any pass of the layers below reads them
    etb: dict[str, list[Any]]
    etb_if: dict[str, list[Any]]
    untapped_lands: set[str]

    def __init__(self, deck_a: Sequence[Mapping[str, Any]], deck_b: Sequence[Mapping[str, Any]] = (),
                 *, zero_test_library: bool = False,
                 seed_kinds: Mapping[tuple[str, str], Mapping[str, Any]] | None = None,
                 known_depth: int = 0, graph: Mapping[str, Any] | None = None) -> None:
        self.seed_kinds = dict(seed_kinds or {})
        self.known_depth = min(KNOWN_DEPTH_CAP, max(KNOWN_DEPTH, known_depth))
        """How many cards on top of a library the net keeps known in order (`known_library_order`)."""
        self.target_bases: dict[str, Transition] = {}
        self.holdable: set[tuple[str, str, int]] = set()
        """Activated abilities paid with mana alone whose effects take nothing and pick nothing:
        the ones `held_activations` may leave waiting on the stack."""
        self.enter_targets: set[str] = set()
        """Creature kinds a previous build derived (`build_petri_net`): registered before any move
        is expanded, so a move that enumerates kinds sees every one, whatever order made them."""
        from .cast_profile import _walk
        from .game_pieces import game_piece, inline_tokens, named_tokens
        from .graph import build_effect_graph

        given = {"me": _main_deck(deck_a), "opponent": _main_deck(deck_b)}
        # a token given with the lists (one in play): a kind of its own, in no library
        tokens = {side: [d for d in deck if d.get("isToken")] for side, deck in given.items()}
        main = {side: [d for d in deck if not d.get("isToken")] for side, deck in given.items()}
        # the sideboard's cards a wish of the main deck can take: cards of the net like the others,
        # in no library (`side:` counts the copies left outside the game)
        wished = {"me": _wished(deck_a), "opponent": _wished(deck_b)}
        self.main = main
        self.wished = {side: Counter(str(d.get("name", "")) for d in cards) for side, cards in wished.items()}
        self.decks = {side: [*deck, *({str(d.get("name", "")): d for d in wished[side] if str(d.get("name", "")) not in
                                      {str(m.get("name", "")) for m in deck}}).values()] for side, deck in main.items()}
        # a transforming card (CR 712) is its front face; its back face is a kind of its own, made below
        self.backs = {side: {str(d.get("name", "")): back for d in deck if (back := _back_face(d)) is not None}
                      for side, deck in self.decks.items()}
        """Per side, the back face of each transforming card, by the card's name."""
        self.decks = {side: [_front_face(d) for d in deck] for side, deck in self.decks.items()}
        self.definitions: dict[str, dict[str, Mapping[str, Any]]] = {
            side: {str(d.get("name", "")): d for d in deck} for side, deck in self.decks.items()
        }
        # the predefined tokens the cards make (a Clue, a Treasure): their abilities are walked
        # like a card's; they are in no list, cast from no hand, and go to no graveyard
        self.pieces: dict[str, set[str]] = {side: set() for side in self.decks}
        for side, deck in self.decks.items():
            for definition in deck:
                for token, controller in named_tokens(definition.get("rules")):
                    mine = isinstance(controller, Mapping) and controller.get("kind") == "controllerOf" \
                        and (controller.get("object") or {}).get("kind") == "self"
                    for owner in [side] if mine else list(self.decks):
                        piece = game_piece(token)
                        if piece is not None and token not in self.definitions[owner]:
                            self.definitions[owner][token] = piece
                            self.pieces[owner].add(token)
        # the tokens a card describes inline (a 1/1 Saproling): a kind named as the Engine names
        # it, the same for every card that makes that token; a token of the same name and other
        # stats keeps a kind of its own maker's (`token:card:index`)
        self.token_kinds: dict[tuple[str, str], str] = {}
        """(owner, the IR token as JSON) to the name of its kind."""
        for side, deck in self.decks.items():
            for definition in deck:
                for token_definition, controller, spec in inline_tokens(definition.get("rules")):
                    mine = not isinstance(controller, Mapping) or controller.get("kind") == "controllerOf" \
                        and (controller.get("object") or {}).get("kind") == "self"
                    name = str(token_definition["name"])
                    for owner in [side] if mine else [s for s in self.decks if s != side]:
                        known = self.definitions[owner].get(name)
                        if known is None:
                            self.definitions[owner][name] = token_definition
                            self.pieces[owner].add(name)
                        elif known != token_definition:
                            continue
                        self.token_kinds[(owner, _token_key(spec))] = name
        # tokens given in play: a kind of their own, unless a card makes a token of that name (its
        # kind, which the reader reads them in)
        for side in self.decks:
            for in_play in tokens[side]:
                name = str(in_play.get("name", ""))
                if name and name not in self.definitions[side]:
                    self.definitions[side][name] = in_play
                    self.pieces[side].add(name)
        # an adventurer's Adventure (CR 715): a spell of its own, walked like a card, cast from
        # the hand with the card, which goes to exile "on an adventure" and may then be cast from there
        self.adventures: dict[str, dict[str, str]] = {side: {} for side in self.decks}
        """Per side, the Adventure's name to its card's name."""
        # a split card or a modal double-faced card (CR 709, 712): each face its own spell or land,
        # with its own rules, cast or played from the hand as the card
        self.faces: dict[str, dict[str, str]] = {side: {} for side in self.decks}
        """Per side, every face's name (an Adventure's included) to its card's name."""
        for side, deck in self.decks.items():
            for definition in deck:
                for face in _split_faces(definition):
                    face_name = str(face["name"])
                    if face_name not in self.definitions[side]:
                        self.definitions[side][face_name] = {
                            **{key: face.get(key) for key in ("name", "typeLine", "manaCost", "power", "toughness")},
                            "rules": list(face.get("rules") or [])}
                        self.faces[side][face_name] = str(definition.get("name"))
                fused = _fused_definition(definition)
                if fused is not None and str(fused["name"]) not in self.definitions[side]:
                    # fuse (CR 702.102): both halves cast from the hand as one spell, a face of
                    # its own cast as the card (`face_play`)
                    self.definitions[side][str(fused["name"])] = fused
                    self.faces[side][str(fused["name"])] = str(definition.get("name"))
                for rule in definition.get("rules") or []:
                    spell = rule.get("spell") if isinstance(rule, Mapping) and rule.get("kind") == "adventureSpell" else None
                    if not isinstance(spell, Mapping) or not spell.get("name"):
                        continue
                    adventure = str(spell["name"])
                    if adventure in self.definitions[side]:
                        continue
                    self.definitions[side][adventure] = {
                        "name": adventure, "typeLine": spell.get("typeLine") or "Sorcery — Adventure",
                        "manaCost": spell.get("manaCost") or "", "rules": list(spell.get("rules") or [])}
                    self.adventures[side][adventure] = self.faces[side][adventure] = str(definition.get("name"))
                    # the card itself is its front face (the creature): its type line and cost
                    self.definitions[side][str(definition.get("name"))] = {
                        **definition, "typeLine": str(definition.get("typeLine") or "").split(" // ")[0],
                        "manaCost": str(definition.get("manaCost") or "").split(" // ")[0]}
        # an activated ability a spell grants a creature until end of turn: walked as a piece of its
        # own (`Card:granted:n`), whose activation `granted_abilities` moves onto the creature
        self.sweep_filters: dict[str, Any] = {}
        self.swept_kinds: list[tuple[str, str]] = []  # the kinds a sweep reaches (`sweeps`, `sweep_fates`)
        self.smaller_cant_block: set[tuple[str, str]] = set()
        """(side, card): a creature that creatures with less power can't block."""
        self.shrunk: set[tuple[str, str]] = set()
        """Kinds an end-of-turn shrink on each creature of a filter reaches (`_team_pump`)."""
        self.own_shrinks: set[tuple[str, str]] = set()
        """(side, card): a creature whose own static takes toughness off it as the game goes ("gets
        -X/-X, where X is your life total", `_count_bonus`)."""
        self.zero_dies_done: set[tuple[str, str]] = set()
        self._only_mode: tuple[str, frozenset[str]] | None = None
        """While a spell of several modes is cast for some of its modes: its decision and the modes."""
        self._kicked = False
        """While the cast with its kicker paid is built: its effects are the kicked branch's."""
        self.cast_filters: dict[str, Any] = {}
        """Per spell-cast trigger place: the filter of the spells it watches (`cast_signal`)."""
        self.target_cast_triggers: list[tuple[str, str, list[str], Mapping[str, Any], Mapping[str, Any]]] = []
        """Spell-cast triggers on a spell that targets only their creature: (side, card, the casters'
        sides, the event, the rule) (`copies_for_each_target`)."""
        self.stack_copies: dict[str, tuple[str, str, Any, bool]] = {}
        """Per copy trigger place (`trig:{side}:{card}:copy{i}`): its side, its card, the filter of
        the spells it may copy, and whether the copy may choose new targets (`copy_stack_items`)."""
        self.dies_returns: dict[tuple[str, str], list[tuple[str, bool]]] = defaultdict(list)
        """Per creature kind: the flags of a dies-return trigger granted to it, and whether it
        returns tapped (`granted_returns`)."""
        self.each_destroys: dict[str, tuple[tuple[str, ...], Any, str | None, tuple[Any, bool, int] | None]] = {}
        self.ready_etb: dict[str, list[Any]] = defaultdict(list)
        """The enter triggers of a card that fire only when it enters untapped (`own_entries`)."""
        self.given_waits: list[Guard] = []
        self.flash_requests: dict[str, tuple[str, Any, bool, str]] = {}
        """What lets cards of the graveyard be cast (`flashReq:side:card:path`): whose, the cards it may name, all of them,
        the mark they get (`flashback_targets`)."""
        self.suspended: dict[tuple[str, str], int] = {}
        """The cards with suspend (side, card), and the time counters they are exiled with (`suspend`)."""
        self.offered: dict[str, tuple[str, str, Any, int]] = {}
        """The permanents a cast sacrifices one by one (`offered:side:card`): whose, the spell, which, how many."""
        """What must be empty before anyone does anything else: the cards given to cast (`given_first`)."""
        self.gives: dict[str, tuple[str, str, Give]] = {}
        """The requests of the cards given to cast for free (`giveReq:side:card:...`): whose, the source, which (`given_casts`)."""
        self.nth_draws: dict[str, tuple[str, int]] = {}
        self.nth_casts: dict[str, tuple[str, int]] = {}
        """Per trigger place on the Nth spell a player casts: (the place that counts those before it, N)."""
        """Triggers on a player's Nth card drawn in a turn: their place, (whose draws, N) (`draw_signals`)."""
        self.free_when: list[tuple[str, str, str, Mapping[str, Any]]] = []
        """Alternative costs with a condition (`free_cost_gates`): side, card, how their casts' names start, the condition."""
        self.cast_origins: dict[str, tuple[bool, str]] = {}
        """Triggers on casts from a zone, or from any other (`from_elsewhere`): their place, (from it, the zone)."""
        self.graveyard_etb: dict[str, list[tuple[int, Any, bool]]] = defaultdict(list)
        """Enter triggers of a permanent that entered from a graveyard only: (ability, its arcs, it may be declined)."""
        self.arrivals: list[dict[str, Any]] = []
        """The triggers that watch cards put into a graveyard (`_arrival`): their place, side and card (`graveyard_arrivals`)."""
        self.untapped_entries: list[tuple[str, str, int]] = []
        """The triggers that untap what enters tapped (`untaps_entered`): whose, the card, the rule."""
        self.counted_draws: set[str] = set()
        """The players whose cards drawn each turn a static counts ("can't draw more than one card each turn")."""
        self.more_drawn: list[tuple[str, str, float, float]] = []
        """"If you would draw one or more cards, draw that many plus one instead" (`draws_replaced`): whose, the
        card, how many more, and with how many cards in hand at most."""
        self.targeted: list[tuple[str, str, str, Mapping[str, Any]]] = []
        """The triggers of a permanent on becoming a target: their place, side, card and event (`targeted_signals`)."""
        self.finders: dict[str, str] = {}
        """The owed picks (`owed_picks`) only the controller of the permanent a move targets has: whose each is."""
        self.owed_picks: dict[str, tuple[Mapping[str, Any], str, str, str]] = {}
        """Each pick a move of mine leaves the other player to make among their own cards (its
        `owed:` place): (the `moves` edge, its source zone, its target, the card whose move it is)."""
        """Per pending `eachDestroy:` place: the sides, the filter, and the mode it belongs to."""
        self.untargetable: list[tuple[str, str, Any, str | None]] = []
        """(side, presence place, filter, source left out) of each "...you control have hexproof"."""
        """A pending damage to each creature place -> the IR filter of the creatures it hits."""
        self.lent: dict[str, dict[str, list[str]]] = {side: defaultdict(list) for side in self.decks}
        """Per side holding the creature, a card's name to its granted abilities' pieces."""
        self.lent_by: dict[tuple[str, str], str] = {}
        """(holding side, card) -> the side that casts the card."""
        for side, deck in self.decks.items():
            for definition in deck:
                for ability, holders in _granted_abilities(definition):
                    for holder in sorted(side if h == "own" else _other(side) for h in holders):
                        name = str(definition.get("name"))
                        lent = f"{name}:granted:{len(self.lent[holder][name])}"
                        self.lent[holder][name].append(lent)
                        self.lent_by[(holder, name)] = side
                        self.definitions[holder][lent] = {"name": lent, "typeLine": "Ability", "manaCost": "",
                                                          "rules": [ability]}
                        self.pieces[holder].add(lent)
        # an activated ability an Aura grants the creature it enchants (CR 613.1f): walked as a
        # piece of each side, whose creature it may enchant (its controller activates it)
        self.aura_lent: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
        self.enchanted_lands: dict[tuple[str, str], str] = {}
        """(side, `land+Aura`) -> the land's name: a land an Aura is on (`land_attach_variants`)."""
        """Per Aura (side, name), the pieces of the abilities it grants: (creature's side, piece)."""
        for side, deck in self.decks.items():
            for definition in deck:
                name = str(definition.get("name", ""))
                if (side, name) in self.aura_lent or "Aura" not in str(definition.get("typeLine") or ""):
                    continue
                for ability in _aura_granted_abilities(definition):
                    index = len(self.aura_lent[(side, name)]) // len(self.decks)
                    for q in self.decks:
                        lent_piece = f"{name}:aura:{index}"
                        self.definitions[q].setdefault(lent_piece, {"name": lent_piece, "typeLine": "Ability",
                                                                    "manaCost": "", "rules": [ability]})
                        self.pieces[q].add(lent_piece)
                        self.aura_lent[(side, name)].append((q, lent_piece))
        # the other side's creatures a side's cards can take control of: walked as that side's too
        # (pieces, with no kind of their own), so a stolen creature's triggers are its new
        # controller's (the stolen kind keeps the card's name)
        self.borrowed: dict[str, set[str]] = {side: set() for side in self.decks}
        for side, deck in self.decks.items():
            if not any(node.get("kind") == "gainControlPermanent" for d in deck for node in _walk(d.get("rules"))):
                continue
            for theirs in self.decks["opponent" if side == "me" else "me"]:
                name = str(theirs.get("name", ""))
                if _is_type(theirs, "Creature") and name and name not in self.definitions[side]:
                    self.definitions[side][name] = theirs
                    self.pieces[side].add(name)
                    self.borrowed[side].add(name)
        # a transforming card's back face (CR 712): a kind of its own with that face's rules, which a
        # transformed permanent is read in; in no list, cast from no hand
        for side in self.decks:
            for back in self.backs[side].values():
                if str(back["name"]) not in self.definitions[side]:
                    self.definitions[side][str(back["name"])] = back
                    self.pieces[side].add(str(back["name"]))
        # a card that comes back as no creature (`_returned_types`): a permanent of its own, in no
        # list, with the card's other rules
        self.returned_as: dict[str, dict[str, str]] = {side: {} for side in self.decks}
        """Per side, the returned permanent's name to its card's name."""
        for side, deck in self.decks.items():
            for definition in deck:
                name = str(definition.get("name", ""))
                types = next((t for r in definition.get("rules") or [] if (t := _returned_types(r)) is not None), None)
                if types is None or name + RETURNED_AS in self.definitions[side]:
                    continue
                self.definitions[side][name + RETURNED_AS] = {
                    **{key: value for key, value in definition.items() if key not in {"power", "toughness"}},
                    "name": name + RETURNED_AS, "typeLine": " ".join(types), "manaCost": "",
                    "rules": [r for r in definition.get("rules") or [] if _returned_types(r) is None
                              and r.get("kind") != "keywordAbility"]}
                self.returned_as[side][name + RETURNED_AS] = name
                self.pieces[side].add(name + RETURNED_AS)
        self.recasts: dict[str, tuple[str, str, str]] = {}
        """Per `recast:` place: the owner, the card and the cost it may be cast for from exile."""
        added = {side: self.decks[side][len(main[side]):] for side in main}
        self.graph = graph if graph is not None else build_effect_graph(  # (an earlier pass's: the same lists)
            [*deck_a, *({**d, "isSideboard": False, "section": "main"} for d in added["me"]), *(self.definitions["me"][t] for t in sorted({*self.pieces["me"], *self.faces["me"]}))],
            [*deck_b, *({**d, "isSideboard": False, "section": "main"} for d in added["opponent"]), *(self.definitions["opponent"][t]
                        for t in sorted({*self.pieces["opponent"], *self.faces["opponent"]}))])
        self.counts = {side: Counter(str(d.get("name", "")) for d in deck) for side, deck in main.items()}
        self._face: dict[tuple[str, str], tuple[str, Expr]] = {}
        self._fuse_choices: set[str] = set()
        """The places of the waiting target choices of fused spells' later halves (`_fused_half`)."""
        """Damage to a player per (ability, target path): the arc a creature-target variant drops."""
        self.net = rules_net(("me", "opponent"), libraries={s: c for s, c in self.counts.items()},
                             zero_test_library=zero_test_library)
        self.edges: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        for edge in self.graph["edges"]:
            for end in (edge.get("from"), edge.get("to"), edge.get("via")):
                if isinstance(end, str) and end.startswith("ability:"):
                    self.edges[end].append(edge)
                    break
        self.listeners: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
        self.enter_suppressions: list[tuple[str, str, str, str, Any]] = []
        self.given_up_if: dict[str, tuple[str, Any]] = {}
        """Per placeholder of a quantity read on a sacrificed creature that passes a filter: (stat, filter)."""
        self.abilities_lost: set[str] = set()
        """The places of the statics by which every creature loses its abilities (`_lose_abilities`)."""
        self._putting: dict[int, tuple[Mapping[str, Any], bool]] = {}
        """Whether each spell rule read so far puts counters or a shield, by its id (`_puts_on_creatures`)."""
        self._quiet = False
        self.digs: dict[str, Dig] = {}
        """The digs the cards make, by `side:card:rule index`."""
        self.hunts: dict[str, tuple[str, Any]] = {}
        """The digs under way (`hunt:side:card`): whose, and the filter of the card that stops them."""
        from .cast_profile import cast_profile

        self.searches_matter = any(_event_cost(alt.get("when"), "opponent") == ("searched:opponent", 1.0)
                                   for cards in self.definitions.values() for d in cards.values()
                                   for alt in cast_profile(d).get("alternativeCosts") or [])
        """A card of either list costs nothing once a player has searched a library this turn."""
        """A cast read while a suppression stops its enter triggers (`cast`): none folded in."""
        """(place, player whose triggers it stops, source side, source card, filter of the entering
        object) of each "permanents entering don't cause abilities to trigger" static
        (`suppressTriggerCreation` caused by `enterBattlefield`, `_quiet_places`)."""
        self.until_links: set[str] = set()
        """`held:` places of a card exiled "until the source leaves the battlefield" (an exile's
        `until`): it returns as soon as no copy of its source is left (`until_returns`)."""
        self._presence_guards: list[tuple[Guard, str, str, bool]] = []
        """(guard, side, card, present): a guard on a card being on the battlefield, its terms
        read once every kind of the card is registered (`until_returns`)."""
        self._count_guards: list[tuple[Guard, str, str, float]] = []
        self._tally_guards: list[tuple[Guard, str, str | None, Any, float]] = []
        """(guard, side, card left out, filter, count) of each guard on how many permanents of a side
        a filter accepts (`tally_guard`), read again once every kind is known."""
        """(guard, side, kind, n): a guard on how many creatures of a kind are in play (at most 1,
        or at least `n`), its terms read once combat has made the pair places (`_pump_variants`)."""
        self._departed_arcs: dict[str, list[tuple[str, Any, list[tuple[str, Expr]]]]] = defaultdict(list)
        """Per ability: (target id, filter, arcs) of an effect done only if the target it moved
        matched a filter as it last existed (`departedObjectMatches`): on the variants whose
        target kind's card matches (`expand_targets`)."""
        self._event_arcs: dict[str, list[tuple[str, tuple[str, Expr]]]] = defaultdict(list)
        """Per ability: (player side, arc) of an effect on "that creature's controller", the
        player who controls the permanent the event names (`trigger` splits it per side)."""
        self.damage_triggers: list[tuple[str, str, str, Mapping[str, Any]]] = []
        """"Whenever this creature is dealt damage": (trigger place, side, card, event) for
        `damage_signals`."""
        self.enter_listeners: dict[str, list[tuple[str, str, str, Any]]] = defaultdict(list)
        """Side whose permanents are watched to the "whenever a <filter> enters" triggers that
        listen: (trigger place, side, card, the event's filter), fed by `enters_signal`."""
        self.per_kind: set[str] = set()
        self.from_graveyard: set[str] = set()
        """Trigger places of a card's trigger that works from its owner's graveyard (`triggerZone`):
        an event fills them once per copy there, not on the battlefield (`signal`)."""
        self.filtered: set[str] = set()
        """Trigger places split per creature kind for a filter on the entering creature: a kind
        the filter refuses feeds none of them (`signal`)."""
        self.graveyard_entries: list[tuple[str, str, int, str, Any, bool]] = []
        """(side, card, ability, trigger place, filter, optional) of each "whenever a creature
        enters, return this from your graveyard" (`graveyard_enter_returns`)."""
        self.event_amounts: dict[str, str] = {}
        """Trigger place -> the place its event fills with its value (`_event_amount`)."""
        """Trigger places split per creature kind that enters (`trig:...@kind`): an Equipment's
        "whenever a creature enters, you may attach this to it" knows which creature."""
        self.not_built: set[tuple[str, str, str, str]] = set()
        """(trigger place, side, card, zone) `card_trigger` could not build: each counted once."""
        self.keyword_flags: list[tuple[str, str, str, Any, str | None, str | None]] = []
        """(place, keyword, player, filter, only this card, not this card): a keyword the player's
        creatures have while the place holds a token (`read_flags`)."""
        self.enter_tapped: list[tuple[str, str, Any]] = []
        """(place, player, filter) of each "permanents enter tapped" static (`enters_tapped`)."""
        self.token_times: dict[str, tuple[int, int]] = {}
        """Per player, a replacement that multiplies the tokens made for them: (the factor, the most
        copies of it the player may have in play), `times_tokens`; `tokenTimes:<player>` counts them."""
        self.watchers: list[dict[str, Any]] = []
        self.attached_deaths: list[tuple[str, str, str]] = []
        self.attached_zones: dict[str, set[str]] = {}
        """Attached-creature trigger place -> the zones its creature's leaving fires it for (`gy`:
        it dies; `exile`: it is put into exile), `attached_death_signals`."""
        self.card_triggers: dict[str, dict[str, Any]] = {}
        """Trigger place -> a trigger that acts on the card its event names (`_event_card_plan`):
        split per card that leaves (`card_trigger`), its side, card, ability and plan."""
        self.installed: dict[str, dict[str, Any]] = {}
        """Listener place -> a trigger an effect creates until end of turn
        (`installCreatedTrigger`, CR 603.7): its pending place, event and effect path."""
        self._only_path: str | None = None
        """While the arcs of a created trigger's effects are read: their path (`installed_triggers`)."""
        self.saga_chapters: defaultdict[tuple[str, str], list[tuple[int, str]]] = defaultdict(list)
        """(side, Saga) to its chapters and the trigger place each one fills."""
        self.delayed_exiles: set[tuple[str, str, str]] = set()
        self.delayed_returns: set[tuple[str, str, str]] = set()
        """(side, card, step): a card that died returns to its owner's hand at the beginning of the
        next such step (`delayed_return_moves`)."""
        self.delayed_flickers: dict[str, tuple[str, str, str, str | None, float]] = {}
        """Owed place -> (owner, card, step, the source a reward goes to or None, its +1/+1
        counters): a card exiled that returns at the beginning of the next such step."""
        self.graveyard_type_counts: set[str] = set()
        self.type_thresholds: set[tuple[str, int]] = set()
        """Whose graveyard, and how many card types there, a damage amount depends on (`types_from`)."""
        """The players whose graveyard's card types a static counts (`graveyard_types`)."""
        self._entering: tuple[str, str] | None = None
        """(side, card) whose enter trigger's arcs are being built (`trigger`)."""
        self._dying: tuple[str, str] | None = None
        self.leaving_triggers: list[tuple[str, str, str]] = []
        """(place, side, card) of the cards' own dies / leaves triggers (`leaving_kinds`)."""
        """(side, card) whose own dies / leaves trigger is being built (`trigger`): its power or
        toughness is the leaving creature's kind's (`_per_leaving_kind`)."""
        self.edict_filters: dict[str, Any] = {}
        """Side to the filter of the creature it may owe (`edicts`)."""
        self.discard_unless: dict[str, tuple[str, Expr, Any]] = {}
        self.later: dict[str, tuple[str, str, int, str, str, bool]] = {}
        """Each delayed trigger that stands on its own (`later_triggers`): its place, then (side, card, ability, the
        path of its effect, the step it waits for, in its controller's turn only)."""
        self.delayed_how: dict[tuple[str, str, str], str] = {}
        """How what a delayed trigger takes away leaves (`delayed_exiles`): "exile" or "sacrifice", for a card."""
        """A discard request with a way out ("discard two unless you discard a land"): its place
        to the discarding player, the count and the filter of the one card discarded instead."""
        self.combat_triggers: list[tuple[str, str, str, str]] = []
        self.block_triggers: list[tuple[str, str, str, tuple[str, Any, bool]]] = []
        """(trigger place, side, card, `_block_event`): the block triggers `block_signals` fills."""
        """A creature's own combat triggers: (trigger place, side, card, event)."""
        """Dies / leaves-the-battlefield triggers: the source's own, or a watcher of other
        permanents (its controller's, the opponents', anyone's; a filter; "another")."""
        """Event (`spellCast:me`, `landEnters:opponent`, ...) to (trigger place, side, card)."""
        self.statics: list[tuple[str, str, Mapping[str, Any]]] = []
        self._scope: tuple[str, str] | None = None
        self._put_before: dict[str, float] = {}
        """The counters the ability has put on its own permanent before the effect being read (`_counters_put_before`)."""
        self._locked: bool | None = None
        self._highest: int | None = None
        """The highest mana value, power or toughness of the cards of the two decks (`written`)."""
        self._chosen: dict[str, float] = {}
        self._grant_pump = False
        """The picks being expanded grant a keyword that carries a pump (`expand_picks`)."""
        self._bare_pumps: set[str] = set()
        """Untargeted bases of a mandatory pump, kept for the grant and dropped after it."""
        self.convoke_colors: dict[str, set[str]] = defaultdict(set)
        """Per side with a convoke spell: the colours of its convoke spells' pips (`convoke_taps`)."""
        self.spent_counters: set[str] = set()
        self.unless_escaped: set[tuple[str, str, int]] = set()
        self.ability_counters = {(side, name) for side in ("me", "opponent") for name, d in self.definitions[side].items()
                                 if _counters_abilities(d)}
        """The `pctr:` places (`_own_counter`) a cost of their permanent's controller removes
        counters from: the counters a proliferate adds to (`proliferates`)."""
        """The number each `chooseNumber` binding takes in the variant being built (`chosen_variants`)."""
        self._player_arcs: dict[str, dict[str, dict[str, list[tuple[str, Expr]]]]] = defaultdict(dict)
        self._copy_arcs: list[tuple[str, Expr]] = []  # what a storm spell's copies make (`_stormed`)
        """Per ability, per effect path: the life arc to each player an effect on a target player
        gives (one of them is chosen: `player_variants`)."""
        """The card whose ability `effect_arcs` reads: its bound values (`_bindings`)."""

    def card_places(self, side: str, name: str) -> None:
        for zone in ("hand", "lib", "bf", "tapped", "new", "gy"):
            self.net.place(f"{zone}:{side}:{name}", "card", side)
        if copies := self.wished[side].get(name):
            self.net.wished[self.net.place(f"side:{side}:{name}", "card", side, "outside the game")] = float(copies)

    def graveyard_cards_by_type(self, side: str) -> dict[str, list[str]]:
        """Per card type, the places of the cards of `side`'s deck that have it, in the graveyard."""
        from .petri_build_statics import _card_types

        found: dict[str, list[str]] = defaultdict(list)
        for name, definition in sorted(self.definitions[side].items()):
            if name not in self.pieces[side] and name not in self.faces[side] and not definition.get("isToken"):
                for card_type in sorted(_card_types(definition)):
                    found[card_type].append(self.net.place(f"gy:{side}:{name}", "card", side))
        return found

    def graveyard_types_of(self, quantity: Any, side: str) -> str | None:
        """The place that counts the card types a quantity names, in one player's graveyard or in all; None for another quantity."""
        from .graph import other

        zone = quantity.get("zone") or {} if isinstance(quantity, Mapping) else {}
        if not zone or quantity.get("kind") != "countDistinctCardTypes" or quantity.get("where"):
            return None
        player = (zone.get("player") or quantity.get("player") or {}).get("kind")
        q = "any" if zone.get("kind") == "anyGraveyard" else None if zone.get("kind") != "graveyard" else \
            side if player in {"controllerOf", "you"} else other(side) if player in {"opponentsOf", "opponent"} else None
        if q is None:
            return None
        self.graveyard_type_counts.add(q)
        return self.net.place(f"gyTypes:{q}", "rule", None if q == "any" else q, conserved=False)

    def quantity(self, quantity: Any, side: str) -> Expr:
        """An IR quantity as an arc weight: counts of what the net tracks read its places;
        otherwise the v1 expected value against the side's library; otherwise 1."""
        from .quantities import evaluate_quantity
        from .walker import battlefield_resource

        if isinstance(quantity, Mapping):
            kind = quantity.get("kind")
            if kind == "boundValue" and str(quantity.get("id")) in self._chosen:
                return const(self._chosen[str(quantity.get("id"))])
            if kind == "decisionResult" and str(quantity.get("decisionId")) in self._chosen:
                return const(self._chosen[str(quantity.get("decisionId"))])
            bound = self._bound_quantity(quantity, side)
            if bound is not None:
                return bound
            if kind == "integer":
                value = quantity.get("value")
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    return const(float(value))
                self.net.unclassified["quantity:integerNotANumber"] += 1  # read as 1, like any unknown
                return const(1)
            if (types := self.graveyard_types_of(quantity, side)) is not None:
                return tokens(types)
            if kind in {"countPermanents", "countObjects", "countCards"}:
                objects = quantity.get("objects") or quantity
                zone = (objects.get("zone") or quantity.get("zone") or {}).get("kind") \
                    if isinstance(objects.get("zone") or quantity.get("zone"), Mapping) else None
                where = objects.get("where") or quantity.get("where")
                if kind == "countPermanents" and "'powerOf'" in repr(where):
                    # "a creature with power 7 or more": the kinds that have it as printed
                    counted = self.permanent_terms(self._player_side(quantity.get("player"), side), where) or \
                        [(1.0, self.net.place(f"none:{side}", "rule", side, conserved=False), False)]
                    return Lin(0.0, tuple(counted), floor=0.0)
                if kind == "countPermanents" or zone == "battlefield":
                    attached = self._attached_count(where)
                    if attached is not None:
                        return attached
                    others = bool(quantity.get("excludeSource") or objects.get("excludeSource"))
                    named = self._named_count(where, quantity.get("player") or objects.get("controller"), side, others)
                    name = {"lands": "lands", "creatures": "creatures", "artifacts": "artifacts"}.get(
                        battlefield_resource(where), "perms")
                    if quantity.get("allPlayers"):  # "for each Locus on the battlefield": both sides'
                        theirs = self._named_count(where, {"kind": "opponentsOf"}, side)
                        mine = self._named_count(where, None, side, others)
                        return Lin(mine.const, (*mine.terms, *theirs.terms), floor=0.0) if mine is not None and theirs is not None \
                            else Lin(0.0, tuple((1.0, f"{name}:{q}", False) for q in self.net.players), floor=0.0)
                    return named if named is not None else tokens(f"{name}:{side}")
                if zone in {"hand", "graveyard", "library", "exile"}:
                    short = {"hand": "hand", "graveyard": "gy", "library": "lib", "exile": "exile"}[zone]
                    whose = self._player_side((objects.get("zone") or quantity.get("zone") or {}).get("player"), side)
                    if where and zone != "exile":  # those a filter accepts: by name
                        accepted = [card for card, d in sorted(self.definitions.get(whose, {}).items()) if self._matches(d, where)]
                        return Lin(0.0, tuple((1.0, self.net.place(f"{short}:{whose}:{card}", "card", whose), False)
                                              for card in accepted))
                    return tokens(f"{short}:{whose}")
            if kind in {"spellsCastThisTurn"}:
                return tokens(f"storm:{side}")
            if kind == "devotion":
                colors = [COLOR_LETTERS.get(str(c), str(c)) for c in quantity.get("colors") or []]
                return self.devotion(self._player_side(quantity.get("player"), side), colors)
            if kind in {"countOpponentCounters", "countPlayerCounters"} and quantity.get("counter") == "poison":
                # poison counters on a player (an opponent of `player`, or `player`)
                from .graph import other

                player = (quantity.get("player") or {}).get("kind")
                whose = side if player in {"controllerOf", "you"} else other(side)
                return tokens(f"poison:{other(whose) if kind == 'countOpponentCounters' else whose}")
            if kind == "countEventsThisTurn" and quantity.get("event") == "lifeLost" and \
                    quantity.get("measure") == "amount" and not quantity.get("where"):
                # the life a player lost this turn: what the net counts lost, less what it had lost
                # when the turn started (the reader sets that to minus the loss before the read)
                from .graph import other

                who = (quantity.get("player") or {}).get("kind")
                q = side if who in {"controllerOf", "you"} else other(side) if who in {"opponentsOf", "opponent"} \
                    else None
                if q is not None:
                    return Lin(0.0, ((1.0, f"lifeLost:{q}", False), (-1.0, f"lostAtTurn:{q}", False)), floor=0.0)
            if kind in {"lifeGainedThisTurn", "lifeLostThisTurn"} and (quantity.get("player") or {}).get("kind") in {
                    "controllerOf", "you", "opponentsOf", "opponent"}:
                # what a player gained, or lost, less what they had when the turn started
                q = self._player_side(quantity["player"], side)
                measure, before = ("lifeGained", "gainedAtTurn") if kind == "lifeGainedThisTurn" else ("lifeLost", "lostAtTurn")
                at_start = self.net.place(f"{before}:{q}", "rule", q, conserved=False)
                return Lin(0.0, ((1.0, f"{measure}:{q}", False), (-1.0, at_start, False)), floor=0.0)
            if kind == "countEventsThisTurn" and quantity.get("event") == "damageDealt" and quantity.get("measure") == "amount" \
                    and not quantity.get("where") and (quantity.get("player") or {}).get("kind") in {"controllerOf", "opponentsOf"}:
                # the damage dealt to a player this turn (`damage_dealt`), which is not all the life they lost
                q = self._player_side(quantity["player"], side)
                return tokens(self.net.place(f"damaged:{q}", "counter", q, conserved=False))
            if kind == "sumPowers" and (quantity.get("where") or CREATURES) == CREATURES:
                # the total power of a side's creatures: each kind's, by how many are in play, and their +1/+1 counters
                q = self._player_side(quantity.get("player"), side)
                terms = [(float(info["power"]), place, False) for (s, name), info in sorted(self.net.kinds.items())
                         if s == q and info["power"] for place in in_play_places(self.net, q, name)]
                terms += [(1.0, place, False) for place in sorted(self.net.places) if place.startswith(f"ctr:{q}:")]
                return Lin(0.0, tuple(terms), floor=0.0)
            if kind == "countEventsThisTurn" and quantity.get("event") == "permanentLeftBattlefield" and \
                    (quantity.get("where") or CREATURES) == CREATURES:
                # the permanents, or the creatures, that left under a player's control this turn (`left_this_turn`)
                q = self._player_side(quantity.get("player"), side)
                return tokens(self.net.place(f"creaturesLeft:{q}", "counter", q, conserved=False)
                              if quantity.get("where") else f"leftThisTurn:{q}")
            if kind == "countCounters" and (quantity.get("object") or {}).get("kind") == "self" and self._scope is not None:
                # the counters on the source: none yet as it enters, but those it enters with
                # (`entry_discards` adds what they give)
                owner, name = self._scope
                if self._entering == self._scope:
                    return const(0)
                counter = str(quantity.get("counter") or "")
                own = f"pctr:{owner}:{name}:"
                if counter and counter not in OWN_COUNTERS_ELSEWHERE:  # those of that kind, the ones just put included
                    return Lin(self._put_before.get(counter, 0.0), ((1.0, self.net.place(own + counter, "counter", owner), False),))
                return Lin(0.0, tuple((1.0, p, False) for p in sorted(self.net.places)
                                      if p == f"ctr:{owner}:{name}" or not counter and p.startswith(own)))
            if kind in {"add", "subtract", "multiply"} and isinstance(quantity.get("left"), Mapping):
                worked = _worked_out(str(kind), self.quantity(quantity["left"], side), self.quantity(quantity.get("right"), side))
                if worked is not None:
                    return worked
            value = evaluate_quantity(quantity, self.main.get(side, ()))
            if value is not None:
                return const(round(value, 3))
            self.net.unclassified[f"quantity:{kind}"] += 1
        return const(1)

    def _attached_count(self, where: Any) -> Expr | None:
        """The Auras and Equipment attached to the ability's own creature ("for each Aura and
        Equipment attached to it"): the links of each Aura (`enchants:`) and Equipment (`carry:`)
        to the creature's kinds. None for a filter without "attached to it"."""
        from .cast_profile import _walk

        if self._scope is None or not isinstance(where, Mapping) or not any(
                node.get("kind") == "attachedTo" and (node.get("object") or {}).get("kind") == "self"
                for node in _walk(where)):
            return None
        side, name = self._scope
        kinds = sorted(kind for (q, kind), info in self.net.kinds.items()
                       if q == side and (info.get("card") or kind) == name)
        text = json.dumps(where)
        terms = []
        for owner, definitions in sorted(self.definitions.items()):
            for card, definition in sorted(definitions.items()):
                aura = '"Aura"' in text and "Aura" in str(definition.get("typeLine") or "")
                equipment = '"Equipment"' in text and _is_type(definition, "Equipment") and owner == side
                for kind in kinds if aura or equipment else []:
                    place = f"enchants:{owner}:{card}:{side}:{kind}" if aura else f"carry:{owner}:{card}:{kind}"
                    terms.append((1.0, place, False))
        return Lin(0.0, tuple(terms), floor=0.0)

    def _player_side(self, player: Any, side: str) -> str:
        """The side a quantity's `player` names: the source's controller ("you", "controllerOf"
        the source) is the ability's own side, whoever the effect reaches; an opponent the other."""
        from .graph import other

        who = (player or {}).get("kind") if isinstance(player, Mapping) else None
        own = self._scope[0] if self._scope is not None else side
        if who in {"controllerOf", "you"}:
            return own
        if who in {"opponentsOf", "opponent"}:
            return other(own)
        return side

    def devotion(self, side: str, colors: Sequence[str]) -> Expr:
        """Devotion to colours (CR 700.5): the mana symbols of those colours among the mana
        costs of the side's permanents, each kind on the battlefield counted by its card's
        symbols (a hybrid symbol of two of them counts once)."""
        terms = []
        for card, definition in sorted(self.definitions.get(side, {}).items()):
            pips = _pips(str(definition.get("manaCost") or ""), colors)
            if not pips:
                continue
            kinds = {kind for (q, kind), info in self.net.kinds.items() if q == side and (info.get("card") or kind) == card}
            for kind in sorted(kinds | {card}):
                terms += [(float(pips), f"{zone}:{side}:{kind}", False) for zone in BATTLEFIELD_ZONES]
        entering = self._entering
        own = _pips(str((self.definitions.get(side, {}).get(entering[1]) or {}).get("manaCost") or ""), colors) \
            if entering is not None and entering[0] == side else 0
        return Lin(float(own), tuple(terms), floor=0.0)

    def _named_count(self, where: Any, player: Any, side: str, others: bool = False) -> Lin | None:
        """The permanents a filter finer than a card type accepts ("the number of Swamps you
        control"), counted on the battlefield places of the cards and creature kinds it accepts,
        of the player it names (its controller's unless an opponent's). None for a bare card type
        or no filter, which the side's counts read; a filter no card meets counts 0. A permanent whose
        enter trigger counts is there too, unless it counts `others` (as `devotion`)."""
        from .graph import other

        if not isinstance(where, Mapping) or where.get("kind") in {None, "cardTypeContains"}:
            return None
        who = (player or {}).get("kind") if isinstance(player, Mapping) else None
        q = other(side) if who in {"opponentsOf", "opponent"} else side
        terms = []
        for place in sorted(self.net.places):
            zone, _, rest = place.partition(":")
            owner, _, name = rest.partition(":")
            if zone not in BATTLEFIELD_ZONES or owner != q or not name:
                continue
            card = str((self.net.kinds.get((q, name)) or {}).get("card") or name)
            definition = self.definitions.get(q, {}).get(card)
            if definition is not None and self._matches(definition, where):
                terms.append((1.0, place, False))
        entering = self._entering
        there = entering is not None and not others and entering[0] == q and \
            self._matches(self.definitions.get(q, {}).get(entering[1]) or {}, where)
        return Lin(1.0 if there else 0.0, tuple(terms), floor=0.0)

    def _bound_quantity(self, quantity: Mapping[str, Any], side: str) -> Expr | None:
        """A quantity read on the creature the ability sacrifices (its power or toughness: an
        additional cost's bound value, the power of an effect's sacrificed object) is a
        placeholder, `bound:power` or `bound:toughness`, that the sacrifice variants replace
        with the power or toughness of the kind they sacrifice; the damage an effect dealt
        (`boundValue` of its `bindDealtAs`) is that effect's amount; the source's own power or
        toughness is its kind's."""
        if self._scope is None:
            return None
        bindings = _bindings(self.definitions.get(self._scope[0], {}).get(self._scope[1]) or {})
        kind = quantity.get("kind")
        named = quantity.get("object")
        obj: Mapping[str, Any] = named if isinstance(named, Mapping) else {}
        if kind in {"powerOf", "toughnessOf"} and obj.get("kind") == "sacrificed":
            stat = str(quantity.get("stat") or ("power" if kind == "powerOf" else "toughness"))
            if quantity.get("where"):
                # nothing unless the creature given up passes the filter ("if it was a Hamster, draw X")
                place = f"bound:{stat}:if:{repr(quantity['where'])}"
                self.given_up_if[place] = (stat, quantity["where"])
                return tokens(place)
            return tokens(f"bound:{stat}")
        scoped = self.definitions.get(self._scope[0], {}).get(self._scope[1]) or {}
        if kind == "decisionResult" and str(quantity.get("decisionId")) == X_DECISION and \
                (_paid_x(scoped) or _spell_x(scoped)):
            return tokens(f"bound:chosen:{X_DECISION}")  # one value per variant (`chosen_variants`)
        if kind == "decisionResult" and str(quantity.get("decisionId")) in EVENT_AMOUNTS.values():
            return tokens(f"bound:event:{quantity.get('decisionId')}")  # the trigger's event (`trigger`)
        if kind == "decisionResult" and str(quantity.get("decisionId")) in bindings["stats"]:
            return tokens(f"bound:{bindings['stats'][str(quantity.get('decisionId'))]}")
        if kind in {"powerOf", "toughnessOf"} and obj.get("kind") == "singleBoundObject" \
                and str(obj.get("binding")) in bindings["sacrificed"]:
            return tokens(f"bound:{'power' if kind == 'powerOf' else 'toughness'}")
        if kind == "boundValue" and str(quantity.get("id")) in bindings["chosen"]:
            return tokens(f"bound:chosen:{quantity.get('id')}")  # one value per variant (`chosen_variants`)
        if kind == "boundValue" and str(quantity.get("id")) in bindings["dealt"]:
            return self.quantity(bindings["dealt"][str(quantity.get("id"))], side)
        if kind == "boundValue" and str(quantity.get("id")) in bindings["values"]:
            # "where X is ...": X counted as the effect resolves (CR 107.3, 608.2h)
            return self.quantity(bindings["values"][str(quantity.get("id"))], side)
        if (kind == "boundValue" or kind == "powerOf" and obj.get("kind") == "chosenTarget") and _target_power_life(scoped):
            return tokens(TARGET_POWER)  # one value per target (`expand_targets`)
        if kind == "manaValueOf" and obj.get("kind") in {"chosenTarget", "singleBoundObject"}:
            return tokens(TARGET_MANA)  # one value per target (`target_mana_values`)
        if kind in {"powerOf", "toughnessOf"} and obj.get("kind") == "self":
            # the source's own power or toughness: its creature kind's when the net tracks one,
            # else the printed value
            owner, name = self._scope
            stat = "power" if kind == "powerOf" else "toughness"
            own = [(k, info) for (q, k), info in self.net.kinds.items() if q == owner and info.get("card") == name]
            if own and self._dying == self._scope:
                # its own leave trigger: the kind that left, one variant each once every kind is
                # known (`leaving_kinds`: a pump or a keyword makes more kinds later)
                return tokens(f"bound:self:{stat}")
            if len(own) == 1:
                return (power_of if stat == "power" else toughness_of)(owner, *own[0])
            printed = (self.definitions.get(owner, {}).get(name) or {}).get(stat)
            try:
                return const(float(str(printed)))
            except ValueError:  # none printed, or a star
                return None
        return None

    def _blank_kind(self, q: str, kind: str, info: Mapping[str, Any], colors: str | None, power: float | None,
                    toughness: float | None) -> str:
        """The kind a creature of `kind` is in once it lost all abilities until end of turn (CR
        613.1f) and became `colors` (mana letters; None: its own) with base `power`/`toughness`
        (None: its own): no keywords, its colours set (`colorsSet`, read by `kind_colors` for
        protection in blocks), its body the new one; its bonuses read on the kinds it came from
        (`lineage`, CR 613.4c), its base kind again in the cleanup step. Its abilities are not
        the source's own any more (`blank`).

        One such kind per kind the creature goes back to in cleanup (`base`), whatever it was
        before: a keyword it gained this turn is lost with the rest, so the same creature blanked
        from `kind+deathtouch` or blanked twice is in the same kind, the parents joined (as
        `derive_kind` joins them). `kind` itself when it is that kind already (nothing changes).
        A blank kind derives no other: a keyword granted to it later in the turn (which would
        apply, CR 613.7) is not read, so blanks stay one kind per creature and body. Bounded
        approximation: it narrows the lines of the player granting that keyword (the opponent's
        too: an answer the net may miss, which the Engine's check of a proof finds)."""
        root = str(info.get("base") or kind)
        p = float(info["power"] if power is None else power)
        t = float(info["toughness"] if toughness is None else toughness)
        if colors is None and info.get("colorsSet") is not None:
            colors = "".join(c for c in "WUBRG" if c in info["colorsSet"])
        name = f"{root}+blank:{'' if colors is None else colors or 'C'}:{p:g}/{t:g}"
        parents = lineage(kind, info)
        made = self.net.kinds.get((q, name))
        if made is None:
            register_kind(self.net, q, name, power=p, toughness=t, keywords=(), card=info.get("card"))
            self.net.kinds[(q, name)].update(
                cardCopy=info.get("cardCopy", False), token=info.get("token", False), parents=parents,
                base=root, blank=True, **({"colorsSet": frozenset(colors)} if colors is not None else {}))
        elif name != kind:
            known = tuple(made.get("parents") or ())
            joined = (*known[:-1], *(k for k in parents if k not in known and k != name))
            made["parents"] = (*joined, root) if joined[-1:] != (root,) else joined
        return name

    def _keyword_derived(self, q: str, kind: str, info: Mapping[str, Any], keyword: str) -> str:
        """The kind `kind+keyword`: the same body with the keyword (a node of the kind lattice,
        `derive_kind`), its base kind again in cleanup."""
        derived = derive_kind(self.net, q, kind, [keyword], power=info["power"], toughness=info["toughness"])
        self.net.kinds[(q, derived)].setdefault("base", info.get("base") or kind)
        return derived

    def _count_guard(self, side: str, kind: str, op: str, n: float) -> Guard:
        """A guard that `side` has at most one (`<=`, n 1) or at least `n` (`>=`) creatures of
        `kind` in play; its terms are read again once the pair places exist (`build`). An upper
        bound is one the relaxed h ignores (`prohibition`): a creature of the kind may leave later,
        and h stays a bound."""
        others = tuple((-1.0, f"{zone}:{side}:{kind}", False) for zone in IN_PLAY_ZONES if zone != "bf")
        guard = Guard(f"bf:{side}:{kind}", op, Lin(n, others, floor=-BIG_GUARD),
                      "prohibition" if op == "<=" else "structural")
        self._count_guards.append((guard, side, kind, n))
        return guard

    def _several(self, side: str, kind: str, info: Mapping[str, Any]) -> bool:
        """Whether `side` may have more than one creature of a kind: a token, or a card its list
        does not hold exactly once."""
        counts = self.counts.get(side)
        return bool(info.get("token")) or counts is None or counts[str(info.get("card") or kind)] != 1

    def _presence_guard(self, side: str, card: str, present: bool) -> Guard:
        """A guard that a copy of `card` of `side`'s is on the battlefield (`present`), or that
        none is: on any of its kinds, in any place, under either player's control. Its terms are
        read again once every kind is registered (`until_returns`)."""
        guard = Guard(f"bf:{side}:{card}", ">=" if present else "<=", self._presence_rhs(side, card, present))
        self._presence_guards.append((guard, side, card, present))
        return guard

    def _presence_rhs(self, side: str, card: str, present: bool) -> Lin:
        anchor = f"bf:{side}:{card}"
        # a copy attacking, blocked (its pair place) or done striking is still there
        places = in_play_places(self.net, side, card)
        for (s, kind), info in sorted(self.net.kinds.items()):
            if kind != card and str(info.get("card") or kind) == card and \
                    (s == side and not kind.startswith("stolen:") or s != side and kind.startswith("stolen:")):
                places += in_play_places(self.net, s, kind)
        terms = tuple((-1.0, p, False) for p in dict.fromkeys(places) if p != anchor and p in self.net.places)
        return Lin(1.0 if present else 0.0, terms, floor=-BIG_GUARD)

    def permanent_terms(self, side: str, where: Any, without: str | None = None) -> list[tuple[float, str, bool]]:
        """The permanents `side` controls that a filter accepts, as terms to add up: every place a
        creature of an accepted kind is in while in play (its card's tests, its kind's keywords),
        and an accepted noncreature card ready or tapped. A permanent no list names (an unlisted
        token) is not counted. `without`: a card left out ("another")."""
        places: list[str] = []
        for (q, kind), info in sorted(self.net.kinds.items()):
            card = str(info.get("card") or kind)
            definition = self.definitions.get(side, {}).get(card) or \
                (self.definitions.get(_other(side), {}).get(card) if kind.startswith("stolen:") else None)
            if q == side and definition is not None and card != without and (
                    where is None or self.kind_accepts(definition, info, where)):
                places += in_play_places(self.net, side, kind)
        for card, definition in sorted(self.definitions.get(side, {}).items()):
            if card != without and not _is_type(definition, "Creature") and self._matches(definition, where):
                places += [f"{zone}:{side}:{card}" for zone in ("bf", "tapped") if f"{zone}:{side}:{card}" in self.net.places]
        return [(1.0, place, False) for place in dict.fromkeys(places)]

    def tally_guard(self, side: str, where: Any, op: str, least: float, without: str | None = None) -> Guard:
        """A guard on how many permanents of `side` a filter accepts (`permanent_terms`), its terms
        read again once every kind is registered."""
        terms = self.permanent_terms(side, where, without)
        anchor = terms[0][1] if terms else self.net.place(f"none:{side}", "rule", side, conserved=False)
        guard = Guard(anchor, op, self._tally_rhs(anchor, side, without, where, least))
        self._tally_guards.append((guard, side, without, where, least))
        return guard

    def _tally_rhs(self, anchor: str, side: str, without: str | None, where: Any, least: float) -> Lin:
        return Lin(least, tuple((-c, place, h) for c, place, h in self.permanent_terms(side, where, without)
                                if place != anchor), floor=-BIG_GUARD)

    def stolen_kind(self, side: str, owner: str, kind: str) -> str:
        """The kind on `side` of a creature of `owner`'s `kind` that `side` gains control of: an
        equal stolen kind already made (the same card, keywords and body), else `stolen:{kind}`."""
        info = self.net.kinds[(owner, kind)]
        equal = same_kind(self.net, side, info.get("card"), token=bool(info.get("token")), stolen=True,
                          keywords=info["keywords"], power=info["power"], toughness=info["toughness"])
        if equal is not None:
            return equal
        # its lineage is its kind's, stolen: a stolen derived creature is read as derived from the
        # stolen card (`_keyword_kind`), its parents' lasting bonuses come along
        parents = tuple(self.stolen_kind(side, owner, parent) for parent in info.get("parents", ()))
        name = register_kind(self.net, side, f"stolen:{kind}", power=info["power"], toughness=info["toughness"],
                             keywords=info["keywords"], card=info.get("card"))
        self.net.kinds[(side, name)].update(token=bool(info.get("token")), cardCopy=info.get("cardCopy", False))
        if parents:
            self.net.kinds[(side, name)]["parents"] = parents
        if info.get("blank"):
            # a creature that lost its abilities until end of turn stays so under my control: a
            # blank kind, its base the stolen base (`_blank_kind` names a blanked stolen one alike)
            self.net.kinds[(side, name)].update(
                blank=True, base=self.stolen_kind(side, owner, str(info.get("base") or kind)),
                **{key: info[key] for key in ("colorsSet", "mayAttack", "turnOf") if key in info})
        return name

    def enter_arcs(self, side: str, name: str, definition: Mapping[str, Any], *, cast: bool = False) -> list[
            tuple[str, Expr]]:
        """A permanent enters: its card place (tapped, new or ready), its counts, its power, what
        its statics add while it stays (`presence`), the enter triggers it signals."""
        from .cast_profile import cast_profile

        arcs: list[tuple[str, Expr]] = [(f"perms:{side}", const(1))]
        creature = _is_type(definition, "Creature")
        haste = "haste" in _keywords(definition)
        tapped = bool((cast_profile(definition).get("mana") or {}).get("tapped")) if _is_type(definition, "Land") \
            else False
        if creature and not haste:
            arcs.append((f"new:{side}:{name}", const(1)))
        elif tapped:
            arcs.append((f"tapped:{side}:{name}", const(1)))
        else:
            arcs.append((f"bf:{side}:{name}", const(1)))
        for card_type, place in (("Land", "lands"), ("Creature", "creatures"), ("Artifact", "artifacts")):
            if _is_type(definition, card_type):
                arcs.append((f"{place}:{side}", const(1)))
        arcs += self.net.cards.get(f"{side}:{name}", {}).get("presence", [])
        arcs += [(self.net.place(f"pctr:{side}:{name}:{counter}", "counter", side), const(n))
                 for counter, n in _counters_entered_with(definition)]
        if creature:  # the +1/+1 or -1/-1 counters its kind's size already counts: they may be removed or doubled
            arcs += [(self.net.place(f"{'ctr' if counter == '+1/+1' else 'mctr'}:{side}:{name}", "rule", side), const(n))
                     for counter, n in _counters_entered_with(definition, sizes=True)]
        if any(isinstance(r, Mapping) and (r.get("condition") or {}).get("kind") == "sourceNeedsEcho"
               for r in definition.get("rules") or []):
            arcs.append((self.net.place(f"echo:{side}:{name}", "rule", side, conserved=False), const(1)))
        printed = _starting_loyalty(definition)
        if _is_type(definition, "Planeswalker") and printed is not None:
            arcs += [(self.net.place(f"loyalty:{side}:{name}", "counter", side), const(float(printed))),
                     (self.net.place(f"loyaltyKnown:{side}:{name}", "rule", side), const(1))]
        if (side, name) in self.net.equipment:
            arcs.append((self.net.place(f"loose:{side}:{name}", "rule", side, conserved=False), const(1)))
        arcs += self.enters_signal(side, _permanent_types(definition), name)
        return arcs

    def _tokens_enter(self, side: str, token: str, amount: Expr, types: Iterable[str]) -> list[tuple[str, Expr]]:
        """Tokens made by an effect enter the battlefield (CR 111.1): "whenever a <type> enters"
        triggers their types match fire once per token. A constant number of them is exact; a
        number read as the move fires (X) fires them that many times while a listener is there."""
        out: list[tuple[str, Expr]] = []
        count = amount.constant()
        for place, weight in self.enters_signal(side, types, token):
            if not isinstance(weight, Lin):
                continue
            if count is not None:
                if count > 0:
                    out.append((place, Lin(weight.const * count, tuple((c * count, p, h) for c, p, h in weight.terms))))
            else:
                out.append((place, Least(amount, Lin(weight.const * 1e6, tuple((c * 1e6, p, h) for c, p, h in weight.terms)))))
        return out

    def times_tokens(self, side: str, arcs: list[tuple[str, Expr]]) -> list[tuple[str, Expr]]:
        """The arcs of tokens an effect makes under `side`'s control (their places, counts and
        enter triggers), as many times as its token multipliers say ("twice that many of those
        tokens are created instead", CR 614.1a, `_token_multiplier`): with k copies in play, the
        amount times factor**k. The amount as printed, then for the j-th copy the
        (factor - 1) * factor**(j - 1) more it brings, each arc only while that copy is there."""
        if side not in self.token_times:
            return arcs
        factor, most = self.token_times[side]
        place = f"{TOKEN_TIMES}{side}"
        out = list(arcs)
        for copy in range(most):
            there = Lin(-BIG_GUARD * copy, ((BIG_GUARD, place, False),))  # 0 without this copy
            out += [(p, Least(w, there)) for p, w in arcs] * ((factor - 1) * factor ** copy)
        return out

    def signal(self, event: str, entering: str | None = None) -> list[tuple[str, Expr]]:
        """The trigger places an event feeds, one token per source on the battlefield (in the
        graveyard for a trigger that works from there, `from_graveyard`); a trigger split per kind
        (`per_kind`) is fed on the place of the kind that `entering` is, and not at all when its
        filter refuses that kind (`filtered`)."""
        return [arc for place, s, card in self.listeners.get(event, [])
                if (arc := self._fed(place, s, card, entering)) is not None]

    def enters_signal(self, side: str, types: Iterable[str], entering: str | None = None) -> list[tuple[str, Expr]]:
        """A permanent of card types `types` enters under `side`'s control (CR 603.6a): the
        "whenever a <filter> enters" triggers watching that side whose filter's type tests it
        passes (an artifact fires "whenever an artifact enters", not "whenever a creature enters";
        a test the types do not settle, a colour or a power, lets it through). While a static says
        that such permanents entering cause no abilities to trigger, it feeds no trigger of the
        players it names (`_quiet_places`)."""
        kinds = frozenset(types)
        out: list[tuple[str, Expr]] = []
        for place, s, card, where in self.enter_listeners.get(side, []):
            if _types_accept(kinds, where) is False or (arc := self._fed(place, s, card, entering)) is None:
                continue
            if entering is not None and _printed_tests(where):
                # a filter the card itself settles ("a creature with power 2 or less"), its printed
                # body read as it enters
                info = self.net.kinds.get((side, entering)) or {}
                body = self.definitions.get(side, {}).get(str(info.get("card") or entering)) or \
                    self.definitions.get(side, {}).get(entering)
                if body is not None and not self._matches(body, where):
                    continue
            quiet, always = self._quiet_places(side, entering, s, land="Land" in kinds and "Creature" not in kinds) \
                if entering is not None else ([], False)
            if always:
                continue
            # a creature without abilities notices nothing; what enters without its own still sets off the others'
            lost = sorted(self.abilities_lost) if self._is_creature(s, card) else []
            quiet = [*(q for q in quiet if q not in self.abilities_lost), *lost]
            weight = arc[1]
            if quiet and isinstance(weight, Lin):
                arc = (arc[0], Lin(weight.const, (*weight.terms, *((-BIG_GUARD, q, False) for q in quiet))))
            out.append(arc)
        return out

    def _is_creature(self, side: str, card: str) -> bool:
        if (side, card) in self.net.kinds:
            return True
        definition = self.definitions.get(side, {}).get(card)
        return definition is not None and _is_type(definition, "Creature")

    def _fed(self, place: str, side: str, card: str, entering: str | None) -> tuple[str, Expr] | None:
        """The arc a signal puts on trigger `place` of `side`'s `card` (`signal`): its per-kind
        split for `entering`, else the place itself unless it is `filtered`; None for none."""
        weight = Lin(0.0, ((1.0, f"gy:{side}:{card}", False),)) if place in self.from_graveyard \
            else self.on_battlefield(side, card)
        if place in self.per_kind and f"{place}@{entering}" in self.net.places:
            return f"{place}@{entering}", weight
        return None if place in self.filtered else (place, weight)

    def cast_signal(self, side: str, definition: Mapping[str, Any]) -> list[tuple[str, Expr]]:
        """The spell-cast triggers a cast of `definition` by `side` feeds: those whose spell filter
        ("an instant or sorcery spell", `cast_filters`) accepts it, and those an effect created
        this turn ("whenever you cast a creature spell this turn", `installed`), once per time it
        was created."""
        created = [(spec["pending"], tokens(listener)) for listener, spec in self.installed.items()
                   if spec["event"].get("kind") == "spellCast" and side in self.event_sides(spec["event"], spec["side"])
                   and self._matches(definition, spec["event"].get("where"))]
        return [*((place, Least(weight, self._nth(*self.nth_casts[place])) if place in self.nth_casts else weight)
                  for place, weight in self.signal(f"spellCast:{side}")
                  if place.split("@", 1)[0] not in self.cast_filters
                  or self._matches(definition, self.cast_filters[place.split("@", 1)[0]])), *created]

    @staticmethod
    def _nth(counted: str, n: int) -> Expr:
        """A gate that holds as the Nth thing `counted` counts happens: N - 1 did before it."""
        return Least(Lin(BIG_GUARD * (2 - n), ((BIG_GUARD, counted, False),), floor=0.0),
                     Lin(BIG_GUARD * n, ((-BIG_GUARD, counted, False),), floor=0.0))

    def count_casts(self, side: str, period: str, where: Any) -> str:
        """The place that counts the spells `side` cast this turn (or this game), those a filter accepts
        (`counted_casts`, `net.cast_counts`): the storm count without a filter."""
        if period != "game" and not where:
            return f"storm:{side}"
        key = "" if not where else ":" + repr(sorted(
            name for name, d in self.definitions.get(side, {}).items() if self._matches(d, where)))
        place = self.net.place(f"{'castThisGame' if period == 'game' else 'castOf'}:{side}{key}", "counter", side,
                               conserved=False)
        self.net.cast_counts[place] = (side, period == "game", None if not where else frozenset(
            name for name, d in self.definitions.get(side, {}).items() if self._matches(d, where)))
        return place

    @staticmethod
    def event_sides(event: Mapping[str, Any], side: str) -> list[str]:
        """The players an event of `side`'s trigger names: its controller, their opponent, or both."""
        from .graph import other

        player = (event.get("player") or {}).get("kind")
        return [other(side)] if player in {"opponent", "opponentsOf"} else \
            [side] if player in {"controllerOf", "you"} else [side, other(side)]

    def _quiet_places(self, side: str, entering: str, listener: str, *, land: bool = False) -> tuple[list[str], bool]:
        """The places of the statics that keep `entering` (a card, kind or token of `side`'s)
        from making `listener`'s abilities trigger as it enters ("creatures entering the
        battlefield don't cause abilities to trigger"), and whether one of them is its own: a
        static of the permanent entering applies to its own entry, read just after the event
        (CR 603.2, 603.6d), so with it nothing triggers."""
        if not self.enter_suppressions:
            return [], False
        info = self.net.kinds.get((side, entering)) or {}
        card = str(info.get("card") or entering).removeprefix("stolen:")
        definition = self.definitions.get(side, {}).get(card) or self.definitions.get(_other(side), {}).get(card) or \
            ({"name": entering, "typeLine": "Land", "types": ["Land"], "rules": []} if land else MADE_TOKEN)
        quiet, always = [], False
        for place, stopped, source_side, source, where in self.enter_suppressions:
            if stopped != listener or not self._matches(definition, where):
                continue
            quiet.append(place)
            always = always or (source_side, source) == (side, card)
        return quiet, always

    def _quiet_guards(self, quiet: list[str]) -> tuple[Guard, Guard]:
        """(none of the `quiet` places holds a token, one does): the enter triggers fire or not."""
        rest = tuple((-1.0, q, False) for q in quiet[1:])
        return (Guard(quiet[0], "<=", Lin(0.0, rest, floor=-BIG_GUARD), "prohibition"),
                Guard(quiet[0], ">=", Lin(1.0, rest, floor=-BIG_GUARD), "prohibition"))

    def on_battlefield(self, side: str, card: str) -> Lin:
        """The copies of `card` its side has on the battlefield, ready, tapped, just arrived or
        in combat: a permanent's triggers fire whatever its state (CR 603.2)."""
        zones = [z for z in IN_PLAY_ZONES if z == "bf" or f"{z}:{side}:{card}" in self.net.places]
        return Lin(0.0, tuple((1.0, f"{z}:{side}:{card}", False) for z in zones))

    def _matches(self, definition: Mapping[str, Any], where: Any) -> bool:
        from .cast_profile import matches

        if isinstance(where, Mapping) and where.get("kind") == "self":
            return str(definition.get("name", "")) == where.get("name")
        return matches(definition, where if isinstance(where, Mapping) else None)

    def _givable(self, side: str, where: Any) -> list[str]:
        """The cards of a side that may be given to cast: a nonland card without {X} (it would be 0), that a filter accepts."""
        return [c for c, d in sorted(self.definitions[side].items())
                if c not in self.pieces[side] and c not in self.faces[side] and c not in self.borrowed[side] and not _split_faces(d)
                and not _is_type(d, "Land") and "{X}" not in str(d.get("manaCost") or "") and (not where or self._matches(d, where))]

    def definition_of(self, side: str, kind: str, info: Mapping[str, Any]) -> Any:
        """The card a creature of `kind` on `side` is, a stolen one's read in its owner's list."""
        card = str(info.get("card") or kind)
        return self.definitions.get(side, {}).get(card) or self.definitions.get(owner_of(side, kind), {}).get(card)

    def kind_accepts(self, definition: Mapping[str, Any] | None, info: Mapping[str, Any], where: Any) -> bool:
        """A filter on a creature kind of the lattice: its card's tests read on the card, its
        keyword tests on the kind's own keywords (a derived kind has those it gained). Every kind
        that satisfies the filter is accepted, the base kind and each kind derived from it."""
        return definition is not None and _kind_matches({**definition, "isToken": bool(info.get("token"))}, info["keywords"], where,
                                                        self._matches)

    def kind_colors(self) -> None:
        """Each creature kind's colours (`colors`, mana letters), read from its card's mana cost
        (`card_colors`), for protection in blocks (`_can_block`). A token, or a kind whose card no
        list defines, reads as colourless: it may block (the net claims no win it can't see)."""
        from .cast_profile import card_colors

        for (q, kind), info in self.net.kinds.items():
            if info.get("colorsSet") is not None:
                info["colors"] = info["colorsSet"]  # an effect set its colours (`_blank_kind`)
                continue
            card = str(info.get("card") or kind)
            definition = None if info.get("token") or kind in UNKNOWN_KINDS else \
                self.definitions.get(q, {}).get(card) or \
                next((d.get(card) for d in self.definitions.values() if d.get(card)), None)
            info["colors"] = frozenset(card_colors(definition)) if definition else frozenset()

    def copy_kind(self, side: str, card: str, body: tuple[float, float] | None, *, legendary: bool = True) -> str:
        """The kind of a token copy of `card` (CR 707.2): its keywords, the body the copy's
        exception sets (`body`, else the card's), a token (it ceases to exist as it leaves). Not `legendary`:
        "except it isn't legendary"."""
        definition = self.definitions.get(side, {}).get(card) or {}
        power, toughness = body if body is not None else (_power(definition), _toughness(definition))
        kind = f"token:{card}:copy:{power:g}x{toughness:g}{'' if legendary else ':notLegendary'}"
        if (side, kind) not in self.net.kinds:
            register_kind(self.net, side, kind, power=power, toughness=toughness, keywords=_keywords(definition),
                          card=card)
            self.net.kinds[(side, kind)].update(copyOf=card, notLegendary=not legendary)
        return kind

    def _leaving(self, t: Transition) -> list[tuple[str, str, str]]:
        """(side, kind or card, destination zone) of each permanent `t` takes off the battlefield."""
        out: list[tuple[str, str, str]] = []
        held_in = [(p, w) for p, w in t.inputs if p.startswith(_ON_BATTLEFIELD)]
        if not held_in and not any([p.startswith("perms:") for p, _ in t.inputs]):
            return out  # (it takes no permanent: asked of every move by several passes)
        for side in self.net.players:
            perms = f"perms:{side}"
            taken = sum([w.constant() or 1.0 for p, w in t.inputs if p == perms])
            given = sum([w.constant() or 1.0 for p, w in t.outputs if p == perms and not _token_extra(w)])
            if taken <= given:
                # another permanent entering as one leaves (a creature whose cast returns one of
                # mine to hand): the one taken from the battlefield to a named zone has left
                for p, w in held_in:
                    zone, _, rest = p.partition(":")
                    owner, _, held = rest.partition(":")
                    if zone not in BATTLEFIELD_ZONES or owner != side or not held or (w.constant() or 0) <= 0:
                        continue
                    card = (self.net.kinds.get((side, held)) or {}).get("card") or held
                    whose = owner_of(side, held)
                    gone = next((z for z in ("hand", "gy", "lib") if any(o == f"{z}:{whose}:{card}" for o, _ in t.outputs)),
                                None)
                    if gone is not None:
                        out.append((side, held, gone))
                continue
            # every permanent it takes (a cost that sacrifices two, then a third): those of the
            # kinds it does not put back on the battlefield
            back = {p.split(":", 2)[2] for p, _ in t.outputs
                    if p.split(":", 1)[0] in BATTLEFIELD_ZONES and p.split(":")[1:2] == [side]}
            several = [p.split(":", 2)[2] for p, w in t.inputs
                       if p.split(":", 1)[0] in BATTLEFIELD_ZONES and p.split(":")[1:2] == [side]
                       and (w.constant() or 0) > 0 and p.split(":", 2)[2] not in back]
            if taken - given >= 2 and len(several) >= 2:
                out += [(side, k, self._left_to(t, side, k)) for k in several[:int(taken - given)] if not self._changes_control(t, side, k)]
                continue
            # the one that leaves: not a kind put back (a source tapped for the cost, untapped ->
            # tapped, while another permanent is sacrificed), unless every kind taken is put back
            # (an attacker past combat damage, `struck`/`done`, is still on the battlefield)
            taken_kinds = [p.split(":", 2)[2] for p, w in t.inputs
                           if p.split(":", 1)[0] in (*BATTLEFIELD_ZONES, "struck", "done") and p.split(":")[1:2] == [side]
                           and (w.constant() or 0) > 0]
            kind = next((k for k in taken_kinds if k not in back), taken_kinds[0] if taken_kinds else None)
            if kind is None:
                # a blocked attacker taken from its pair place, or one between or after its strikes
                kind = next((seat[1] for p, w in t.inputs if (seat := self._in_combat(p)) is not None
                             and seat[0] == side and (w.constant() or 0) > 0), None)
            if kind is None:
                kind = next((p.split(":", 2)[2] for p, _ in t.inputs if p.startswith(f"dmg:{side}:")), None)
            if kind is None and t.side == side and t.card:
                kind = t.card
            if kind is None:
                continue
            if self._changes_control(t, side, kind):
                continue
            out.append((side, kind, self._left_to(t, side, kind)))
        return out

    @staticmethod
    def _left_to(t: Transition, side: str, kind: str) -> str:
        """The zone `t` puts a permanent of `side` in: one of its owner's, the graveyard when no other is told."""
        owner = owner_of(side, kind)
        return next((z for z in ("exile", "hand", "lib") if any(p == f"{z}:{owner}" or p.startswith(f"{z}:{owner}:")
                                                                 for p, _ in t.outputs)), "gy")

    def _in_combat(self, place: str) -> tuple[str, str] | None:
        """(side, kind) of the attacker a place holds past its declaration: a blocked one's pair
        place (`net.pairs`), `struck` or `done`."""
        if place in self.net.pairs:
            return self.net.pairs[place]
        zone, _, rest = place.partition(":")
        side, _, kind = rest.partition(":")
        return (side, kind) if zone in {"struck", "done"} and side in self.net.players and kind else None

    def _changes_control(self, t: Transition, side: str, kind: str) -> bool:
        """Whether `t` puts the permanent of `kind` on another player's battlefield: a change of
        control, which is not leaving the battlefield (CR 603.6c, 603.10a)."""
        card = (self.net.kinds.get((side, kind)) or {}).get("card") or kind
        for place, _ in t.outputs:
            zone, _, rest = place.partition(":")
            other, _, arrived = rest.partition(":")
            if zone in BATTLEFIELD_ZONES and other in self.net.players and other != side and arrived:
                info = self.net.kinds.get((other, arrived)) or {}
                if (info.get("card") or arrived.removeprefix("stolen:")) == card:
                    return True
        return False

    def _watched(self, side: str, card: str, creature: bool, where: Any) -> bool:
        if not where:
            return True
        definition = self.definitions.get(side, {}).get(card)
        if definition is None:
            # a token or an unlisted creature: only its being a creature is known
            definition = {"name": card, "typeLine": "Creature" if creature else ""}
        return self._matches(definition, where)

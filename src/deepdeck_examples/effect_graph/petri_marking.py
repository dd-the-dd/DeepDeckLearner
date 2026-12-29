"""A marking of the net from a live Engine decision.

Owns `marking_from_decision` (where every card, creature, counter and combat step of an
observed game stands in the net's places) and `known_library_depth`.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from .petri_combat import _strike_steps
from .petri_ir import PROTECTED, RETURNED_AS, _definition, _keywords, _main_deck, _number
from .petri_kinds import (
    ANIMATED,
    EARTH,
    UNKNOWN_KIND,
    UNKNOWN_TOKEN,
    _keyword_kind,
    _land_aura_kind,
    lineage,
    same_kind,
    toughness_left,
)
from .petri_net import BIG_GUARD, PetriNet
from .petri_turn import _set_phase
from .petri_zones import (
    BATTLEFIELD_ZONES,
    COLORS,
    ENGINE_STEPS,
    KNOWN_DEPTH,
    KNOWN_DEPTH_CAP,
    STEPS,
)


def _aura_kinds(net: PetriNet) -> dict[tuple[str, str, str, str], str]:
    """(Aura's side, Aura, creature's side, kind) -> the derived kind the Aura's cast moves a
    creature of that kind to, read from the casts themselves (a creature leaves `bf:q:kind` for
    `bf:q:derived`, the Aura enchanting the derived kind)."""
    out: dict[tuple[str, str, str, str], str] = {}
    for t in net.transitions.values():
        if t.kind != "cast" or not t.card or t.side is None:
            continue
        left = [p.split(":", 2) for p, _ in t.inputs if p.startswith("bf:") and p.count(":") >= 2]
        entered = {p.split(":", 2)[2] for p, _ in t.outputs if p.startswith("bf:") and p.count(":") >= 2}
        for _, q, kind in left:
            for derived in entered:
                if derived != kind and f"enchants:{t.side}:{t.card}:{q}:{derived}" in net.places and \
                        kind in net.kinds.get((q, derived), {}).get("parents", ()):
                    out[(t.side, str(t.card), q, kind)] = derived
    return out


def _stolen_aura_kind(net: PetriNet, sides: Mapping[str, Mapping[str, Any]], side: str, owner: str, name: str,
                      worn_by: Sequence[tuple[str, str]],
                      derived_by: Mapping[tuple[str, str, str, str], str]) -> str | None:
    """The kind on `side` of a stolen creature that wears Auras: an Aura's cast derives its
    owner's kind (`_aura_kinds`), so the kind is read on the owner's side, then the equal stolen
    kind on `side` (the same card, keywords and body: `stolen_kind`). None when there is none."""
    owner_side = next((q for q in net.players if str(sides.get(q, {}).get("id")) == owner), None)
    if owner_side is None or (owner_side, name) not in net.kinds:
        return None
    kind = name
    for aura_side, aura in worn_by:
        kind = derived_by.get((aura_side, aura, owner_side, kind), kind)
    if kind == name:
        return None
    info = net.kinds[(owner_side, kind)]
    return same_kind(net, side, info.get("card"), token=bool(info.get("token")), stolen=True,
                     keywords=info["keywords"], power=info["power"], toughness=info["toughness"])


def _types_set(definition: Mapping[str, Any], without: str) -> bool:
    """Whether an effect set the permanent's card types, `without` not among them (the Engine's
    `cardTypeSetModification` in its rules, the latest one)."""
    sets = [r.get("cardTypes") or [] for r in definition.get("rules") or []
            if isinstance(r, Mapping) and r.get("kind") == "cardTypeSetModification"]
    return bool(sets) and without not in sets[-1]


def _chosen_name(card: Mapping[str, Any], definition: Mapping[str, Any], observation: Mapping[str, Any]) -> str:
    """The card name a permanent chose as it entered: the Engine keeps it with its rules, and tells it in
    its events; "" when it chose none."""
    for rule in definition.get("rules") or []:
        if isinstance(rule, Mapping) and rule.get("kind") == "storedDecisionValue" and rule.get("decisionId") == "chosenCardName":
            return str(rule.get("value") or "")
    for value in card.get("chosenValues") or []:
        if isinstance(value, Mapping) and value.get("decisionId") == "chosenCardName":
            return str(value.get("value") or "")
    told = [e for e in observation.get("events") or [] if isinstance(e, Mapping) and e.get("kind") == "cardNameChosen"
            and e.get("cardInstanceId") == card.get("instanceId")]
    return str((told[-1].get("detail") or {}).get("name") or "") if told else ""


def _same_card(listed: str, chosen: str) -> bool:
    """Whether a chosen name is the listed card's, or one of its faces' (CR 201.4a)."""
    return bool(chosen) and (listed == chosen or chosen in listed.split(" // ") or listed in chosen.split(" // "))


def marking_from_decision(net: PetriNet, decision: Mapping[str, Any], *,
                          decks: Mapping[str, Sequence[Mapping[str, Any]]] | None = None) -> dict[str, float]:
    """The marking of the visible state of one Engine decision, as an agent receives it:
    `{"playerId", "observation", ...}` (the observation is `Decision.game.raw`). My library is my
    list less what is visible; the opponent's hand and library are counts. Thresholds are set from
    now: life lost 0 against the current life, cards removed 0 against the current library.
    A pruned net (`prune.pruned`) is read through the net it was pruned from: the reader learns
    from moves the position can never make (an Aura's casts give the kind it holds its creature
    in), and the places are shared."""
    net = net.full or net
    observation = decision.get("observation") or (decision.get("game") or {})
    me_id = str(decision.get("playerId") or decision.get("player_id") or "")
    # a card on an adventure is one the Engine lets its player cast from exile as its creature
    # (CR 715.3d): an `adventureCastPermission` naming it. The Engine omits an empty list.
    on_adventure = {str(p.get("cardInstanceId")) for p in observation.get("permissions") or []
                    if isinstance(p, Mapping) and p.get("kind") == "adventureCastPermission"}
    castable_from_exile = {str(p.get("cardInstanceId")) for p in observation.get("permissions") or []
                           if isinstance(p, Mapping) and p.get("action") == "cast" and p.get("whileInZone") == "exile"}
    # the cards an effect gave flashback to (`granted_flashbacks`): a cast of their own cost, exiled as it leaves the stack
    flashing = {str(p.get("cardInstanceId")) for p in observation.get("permissions") or [] if isinstance(p, Mapping)
                and p.get("action") == "cast" and p.get("alternativeManaCost") and p.get("exileOnLeaveStack")}
    # those an effect lets be cast as they are, this turn: exiled after, or not
    permitted = {str(p.get("cardInstanceId")): "flash" if p.get("exileInsteadOfGraveyard") else "mayCast"
                 for p in observation.get("permissions") or [] if isinstance(p, Mapping) and p.get("action") == "cast"
                 and p.get("normalCostsApply") and p.get("normalTimingApplies") and not p.get("alternativeManaCost")
                 and p.get("expiresAfterTurn") == observation.get("turnNumber")}
    # the cards a spell exiled for its controller to play (`play_exiled`), and the last turn they may be played
    playable = {str(p.get("cardInstanceId")): int(_number(p.get("expiresAfterTurn")))
                for p in observation.get("permissions") or [] if isinstance(p, Mapping) and p.get("action") in {"play", "cast"}
                and p.get("expiresAfterTurn") is not None and p.get("normalCostsApply") is not False and not p.get("alternativeManaCost")}
    players = [p for p in observation.get("players") or [] if isinstance(p, Mapping)]
    sides: dict[str, Mapping[str, Any]] = {}
    for player in players:
        sides["me" if str(player.get("id")) == me_id else "opponent"] = player
    marking: dict[str, float] = defaultdict(float)
    lost = [s for s, p in sides.items() if p.get("hasLost")]
    turn_of = int(observation.get("activePlayer", 0) or 0)
    active_now = str(players[turn_of].get("id")) if 0 <= turn_of < len(players) else me_id
    blocks_now = ENGINE_STEPS.get(str(observation.get("step") or ""), "") == "declareBlockers"
    combat = observation.get("combat") or {}
    live_stats = observation.get("calculatedStats")
    stats: Mapping[str, Any] = live_stats if isinstance(live_stats, Mapping) else {}
    attacking = {str(a.get("attackerId")) for a in combat.get("attackers") or [] if isinstance(a, Mapping)}
    blocking = {str(b.get("blockerId")) for b in combat.get("blockers") or [] if isinstance(b, Mapping)}
    placed: dict[str, tuple[str, str]] = {}
    permanents: dict[str, tuple[str, str]] = {}  # every permanent's, a land an Aura is on too
    zones: dict[str, str] = {}
    attachments: list[tuple[str, str, str]] = []
    auras: list[tuple[str, str, str]] = []
    turn = observation.get("turnNumber")
    attackers_this_turn = Counter(str(e.get("playerId")) for e in observation.get("events") or []
                                  if isinstance(e, Mapping) and e.get("kind") == "attackerDeclared"
                                  and e.get("turnNumber") == turn)
    # the life each player lost this turn before this read: life paid or lost, and damage to the
    # player (not to a permanent; infect gives poison instead)
    lost_this_turn: dict[str, float] = defaultdict(float)
    for e in observation.get("events") or []:
        if not isinstance(e, Mapping) or e.get("turnNumber") != turn:
            continue
        detail = e.get("detail") or {}
        if e.get("kind") == "lifeLost" or e.get("kind") == "damageDealt" and not e.get("cardInstanceId") \
                and not detail.get("infect"):
            lost_this_turn[str(e.get("playerId"))] += _number(detail.get("amount", 0))
    # a card with two faces on the battlefield shows the face it was put there with; the net names
    # its card ("Front // Back") unless that face is a kind of its own
    faces = {face: name for name in (key.split(":", 1)[1] for key in net.cards) if " // " in name
             for face in name.split(" // ") if not any(f"bf:{s}:{face}" in net.places for s in net.players)}
    # a token the net itself calls "Orc Army Token" (`amass`): `_card_name` leaves the last word out
    faces |= {kind[: -len(" Token")]: kind for _, kind in net.kinds if kind.endswith(" Token")
              and not any((s, kind[: -len(" Token")]) in net.kinds for s in net.players)}
    # an Aura that gives keywords holds its creature in a derived kind (`attach_variants`): the
    # Auras on each creature, and the kind each Aura's cast moves a creature of a kind to
    auras_on: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for side in net.players:
        for card in sides.get(side, {}).get("battlefield") or []:
            if isinstance(card, Mapping) and card.get("attachedTo") and \
                    "Aura" in str(_definition(card).get("typeLine") or ""):
                auras_on[str(card["attachedTo"])].append((side, faces.get(_card_name(card), _card_name(card))))
    derived_by = _aura_kinds(net) if auras_on else {}
    # the keywords an Equipment gives move with it (`equipment_moves`): the creature it is on is
    # in its kind with them, whether the Engine shows them or not
    worn: dict[str, list[str]] = defaultdict(list)
    for side in net.players:
        for card in sides.get(side, {}).get("battlefield") or []:
            gives = (net.equipment.get((side, faces.get(_card_name(card), _card_name(card)))) or {}).get("keywords") \
                if isinstance(card, Mapping) and card.get("attachedTo") else None
            if gives:
                worn[str(card["attachedTo"])] += list(gives)
            # a keyword it has while an opponent is poisoned enough (the Engine may not show it)
            least, kept = net.poison_keywords.get((side, faces.get(_card_name(card), _card_name(card)))
                                                  if isinstance(card, Mapping) else ("", ""), (0.0, ()))
            if kept and any(_number(((sides.get(q, {}).get("counters") or {}) if isinstance(
                    sides.get(q, {}).get("counters"), Mapping) else {}).get("poison")) >= least
                    for q in net.players if q != side):
                worn[str(card.get("instanceId") or "")] += list(kept)
    named_by: dict[tuple[str, str], list[str]] = defaultdict(list)
    for p in net.places:
        if p.startswith("named:"):
            _, whose_name, chooser, _ = p.split(":", 3)
            named_by[whose_name, chooser].append(p)
    for side in net.players:  # every life first: a static's condition may read another player's
        player = sides.get(side, {})
        marking[f"startLife:{side}"] = _number(player.get("life", 20))
        if lost_this_turn.get(str(player.get("id"))):
            marking[f"lostAtTurn:{side}"] = -float(lost_this_turn[str(player.get("id"))])
        if f"startTotal:{side}" in net.places:
            marking[f"startTotal:{side}"] = _number(player.get("startingLife", player.get("startingLifeTotal", 20)))
    turn_events = [e for e in observation.get("events") or [] if isinstance(e, Mapping) and e.get("turnNumber") == turn]
    attacked_now = {str(e.get("cardInstanceId")) for e in turn_events if e.get("kind") == "attackerDeclared"}
    if "exiledThisTurn" in net.places:
        marking["exiledThisTurn"] = float(sum(e.get("kind") == "cardEnteredExile" for e in turn_events))
    for side in net.players:
        if f"damaged:{side}" in net.places:
            whose = str(sides.get(side, {}).get("id"))
            if any(e.get("kind") == "damageDealt" and str(e.get("playerId")) == whose for e in turn_events):
                # the events do not say how much: the life lost this turn, most of it from damage
                marking[f"damaged:{side}"] = float(lost_this_turn.get(whose) or 0)
        if f"drawnThisTurn:{side}" in net.places:
            marking[f"drawnThisTurn:{side}"] = float(sum(
                _number((e.get("detail") or {}).get("count", 1)) for e in turn_events
                if e.get("kind") == "cardDrawn" and str(e.get("playerId")) == str(sides.get(side, {}).get("id"))))
    named = {str(card.get("instanceId")): faces.get(_card_name(card), _card_name(card))
             for zone in ([item.get("card") for item in observation.get("stack") or [] if isinstance(item, Mapping)],
                         *(z for p in players for z in p.values())) if isinstance(zone, list)
             for card in zone if isinstance(card, Mapping) and card.get("instanceId") and not _hidden_card(card)} \
        if net.cast_counts or net.fired_once or any(p.startswith("installed:") for p in net.places) else {}
    for place, (side, name) in net.fired_once.items():
        marking[place] = float(sum(
            e.get("kind") == "triggeredAbilityResolved" and named.get(str(e.get("cardInstanceId"))) == name
            and str(e.get("playerId")) == str(sides.get(side, {}).get("id")) for e in turn_events))
    died_this_turn = Counter(str(e.get("playerId")) for e in observation.get("events") or []
                             if isinstance(e, Mapping) and e.get("kind") == "permanentDied"
                             and e.get("turnNumber") == turn and (e.get("detail") or {}).get("wasCreature"))
    for side in net.players:
        player = sides.get(side, {})
        cast = [e for e in observation.get("events") or [] if isinstance(e, Mapping) and e.get("kind") == "spellCast"
                and str(e.get("playerId")) == str(player.get("id"))]
        marking[f"storm:{side}"] = float(sum(e.get("turnNumber") == turn for e in cast))
        for place, (caster, game, names) in net.cast_counts.items():
            if caster == side:
                marking[place] = float(sum(
                    (game or e.get("turnNumber") == turn) and (names is None or named.get(str(e.get("cardInstanceId"))) in names)
                    for e in cast))
        # what an effect installed for the turn ("whenever you cast a creature spell this turn"): once per time it resolved
        for place in [p for p in net.places if p.startswith(f"installed:{side}:")]:
            marking[place] = float(sum(
                e.get("kind") in {"spellResolved", "activatedAbilityResolved"} and str(e.get("playerId")) == str(player.get("id"))
                and place.startswith(f"installed:{side}:{named.get(str(e.get('cardInstanceId')))}:") for e in turn_events))
        if (gone := sum(e.get("kind") == "permanentLeftBattlefield" and str(e.get("playerId")) == str(player.get("id"))
                        for e in turn_events)):
            marking[f"leftThisTurn:{side}"] = float(gone)
        if attackers_this_turn.get(str(player.get("id"))):
            marking[f"attacked:{side}"] = float(attackers_this_turn[str(player.get("id"))])
        if died_this_turn.get(str(player.get("id"))):
            marking[f"creaturesDied:{side}"] = float(died_this_turn[str(player.get("id"))])
        own_events = [e for e in turn_events if str(e.get("playerId")) == str(player.get("id"))]
        if f"gainedAtTurn:{side}" in net.places:  # life gained so far this turn (below the counter's 0)
            marking[f"gainedAtTurn:{side}"] = -sum(_number((e.get("detail") or {}).get("amount", 0))
                                                   for e in own_events if e.get("kind") == "lifeGained")
        if f"searched:{side}" in net.places:
            marking[f"searched:{side}"] = float(sum(e.get("kind") == "librarySearched" for e in own_events))
        if f"creaturesLeft:{side}" in net.places:
            marking[f"creaturesLeft:{side}"] = float(sum(
                e.get("kind") == "permanentLeftBattlefield" and bool((e.get("detail") or {}).get("wasCreature"))
                for e in own_events))
        if player.get("hasLost"):
            marking[f"Lost:{side}"] = 1
        else:
            marking[f"Alive:{side}"] = 1 + len(lost)
        library = player.get("library")
        size = float(len(library)) if isinstance(library, list) else \
            _number(player.get("libraryCount") or player.get("librarySize"))
        marking[f"libSize:{side}"] = size
        marking[f"lib:{side}"] = size
        if isinstance(library, list) and f"libSeen:{side}" in net.places:
            # the Engine lists a library in order, its top last, each card the player does not know
            # hidden in its place: the cards known from the top down are seen
            top = 0
            for card in reversed(library):
                if not isinstance(card, Mapping) or _hidden_card(card):
                    break
                top += 1
            if top:
                marking[f"libSeen:{side}"] = float(top)
            # the known cards in order, from the top down, as deep as the net keeps them
            depth = 0
            for card in reversed(library[len(library) - top:]):
                place = f"top:{side}:{depth + 1}:{_card_name(card)}"
                if depth >= KNOWN_DEPTH_CAP or place not in net.places:
                    break
                marking[place] = 1
                depth += 1
            if depth:
                marking[f"known:{side}"] = float(depth)
        if isinstance(library, list):
            # the cards of a library the reader is shown (the opponent's too, when it is known to
            # me): its copies by name, which a draw by name takes (the known top card's `@top`,
            # `known_library_order`); a library seen whole leaves no draw `@unseen`, so without
            # them its player could not draw. My list's count below replaces mine.
            in_library = Counter(faces.get(_card_name(c), _card_name(c)) for c in library
                                 if isinstance(c, Mapping) and not _hidden_card(c))
            for name, copies in in_library.items():
                if f"lib:{side}:{name}" in net.places:
                    marking[f"lib:{side}:{name}"] = float(copies)
        if any(p.startswith(f"side:{side}:") for p in net.wished):
            # the cards left outside the game: those shown (my own sideboard), else those of the list
            outside = player.get("sideboard")
            shown = Counter(faces.get(_card_name(c), _card_name(c)) for c in outside if isinstance(c, Mapping)
                            and not _hidden_card(c)) if isinstance(outside, list) else None
            for place, listed in net.wished.items():
                if place.startswith(f"side:{side}:"):
                    marking[place] = float(shown[place.split(":", 2)[2]]) if shown is not None else listed
        limit = player.get("maxHandSize", 7)
        if limit is None:
            marking[f"noMaxHand:{side}"] = max(marking[f"noMaxHand:{side}"], 1)
        marking[f"handLimit:{side}"] = _number(limit if limit is not None else 7)
        counters = player.get("counters") or {}
        if isinstance(counters, Mapping):
            marking[f"poison:{side}"] = _number(counters.get("poison"))
            # the player's other counters (energy, ...) pay `payPlayerCounters` costs from the
            # side's counter pool (a planeswalker's loyalty is its own, `loyalty:side:name`)
            marking[f"counters:{side}"] = sum(_number(v) for k, v in counters.items() if k != "poison")
        hand = player.get("hand")
        hand_cards = [c for c in hand if isinstance(c, Mapping)] if isinstance(hand, list) else []
        marking[f"hand:{side}"] = float(len(hand_cards)) if hand_cards or isinstance(hand, list) else \
            _number(player.get("handCount") or player.get("handSize"))
        seen: Counter[str] = Counter()
        for card in hand_cards:
            name = faces.get(_card_name(card), _card_name(card))
            if name and f"hand:{side}:{name}" in net.places:
                marking[f"hand:{side}:{name}"] += 1
            seen[name] += 1
        for item in observation.get("stack") or []:
            # a spell of the player's on the stack is a card out of its library too
            card = item.get("card") if isinstance(item, Mapping) else None
            if isinstance(card, Mapping) and str(card.get("owner") or card.get("controller")) == str(player.get("id")):
                seen[faces.get(_card_name(card), _card_name(card))] += 1
        for zone, short in (("graveyard", "gy"), ("exile", "exile")):
            cards = [c for c in player.get(zone) or [] if isinstance(c, Mapping)]
            marking[f"{short}:{side}"] = float(len(cards))
            for card in cards:
                name = faces.get(_card_name(card), _card_name(card))
                seen[name] += 1
                if short == "gy" and f"gy:{side}:{name}" in net.places:
                    marking[f"gy:{side}:{name}"] += 1
                if short == "gy" and str(card.get("instanceId")) in flashing and f"flash:{side}:{name}" in net.places:
                    marking[f"flash:{side}:{name}"] += 1
                if short == "gy" and (way := f"{permitted.get(str(card.get('instanceId')))}:{side}:{name}") in net.places:
                    marking[way] += 1
                last = playable.get(str(card.get("instanceId")), 0) if short == "exile" and f"playable:{side}:{name}" in net.places else 0
                if last >= _number(observation.get("turnNumber")) > 0:
                    marking[f"playable:{side}:{name}"] += 1
                    marking[f"playableNext:{side}:{name}"] += last > _number(observation.get("turnNumber"))
                timed = f"suspended:{side}:{name}:{_number((card.get('counters') or {}).get('time')):g}" if short == "exile" and \
                    (card.get("flags") or {}).get("suspended") and isinstance(card.get("counters"), Mapping) else ""
                if timed in net.places:
                    marking[timed] += 1
                if short == "exile" and f"recast:{side}:{name}" in net.places and \
                        str(card.get("instanceId")) in castable_from_exile:
                    marking[f"recast:{side}:{name}"] += 1  # its owner may cast it from there (`recast_casts`)
                if short == "exile" and f"adventure:{side}:{name}" in net.places \
                        and str(card.get("instanceId")) in on_adventure:
                    # an adventurer exiled on an adventure (castable from there), not one exiled otherwise
                    marking[f"adventure:{side}:{name}"] += 1
                    marking[f"adventure:{side}"] += 1
        _count_types(net, marking, side)  # before a static on the battlefield reads their count
        boosts: dict[str, list[float]] = defaultdict(list)
        toughs: dict[str, list[float]] = defaultdict(list)
        gated: list[Any] = []  # what the statics with a condition add while it holds
        live_kinds: set[str] = set()  # kinds read from the Engine's live stats, the anthem included
        damaged: dict[str, list[float]] = defaultdict(list)  # the damage marked on each creature of a kind
        for card in player.get("battlefield") or []:
            if not isinstance(card, Mapping):
                continue
            name = faces.get(_card_name(card), _card_name(card))
            seen[name] += 1
            if str(card.get("instanceId")) in attacked_now and f"attackedThisTurn:{side}:{name}" in net.places:
                marking[f"attackedThisTurn:{side}:{name}"] += 1  # it is still there (`own_attacks_counted`)
            definition = _definition(card)
            creature = "Creature" in str(definition.get("typeLine") or "")
            if creature and f"bf:{side}:{name}{RETURNED_AS}" in net.places and _types_set(definition, "Creature"):
                name, creature = name + RETURNED_AS, False  # returned as no creature (`returned_as`)
            # a land or an artifact turned into a creature: the Engine writes "Creature" in its type line, but no
            # kind has its bare name (`Forest+earth`, `animated_variants`); it is read below, not as an unknown one
            turned = creature and (side, name) not in net.kinds and any(
                (side, name + suffix) in net.kinds for suffix in (EARTH, ANIMATED))
            creature = creature and not turned
            owner = str(card.get("owner") or "")
            stolen = bool(owner) and owner != str(card.get("controller") or owner) and (side, f"stolen:{name}") in net.kinds
            kind = f"stolen:{name}" if stolen else \
                name if (side, name) in net.kinds or not creature else \
                UNKNOWN_TOKEN if card.get("isToken") or "Token" in str(definition.get("typeLine") or "").split() \
                else UNKNOWN_KIND
            worn_by = auras_on.get(str(card.get("instanceId") or ""), [])
            for aura_side, aura in worn_by:
                kind = derived_by.get((aura_side, aura, side, kind), kind)
            if stolen and worn_by and kind == f"stolen:{name}":
                kind = _stolen_aura_kind(net, sides, side, owner, name, worn_by, derived_by) or kind
            plus_on = _number((card.get("counters") or {}).get("+1/+1")) if isinstance(card.get("counters"), Mapping) else 0.0
            minus_on = _number((card.get("counters") or {}).get("-1/-1")) if isinstance(card.get("counters"), Mapping) else 0.0
            if creature and plus_on and (side, f"{kind} [{int(plus_on)}]") in net.kinds:
                kind = f"{kind} [{int(plus_on)}]"  # entered with its counters (`counted_kind`)
            elif creature and minus_on == 1 and not plus_on and (side, f"{kind} [-1]") in net.kinds:
                kind = f"{kind} [-1]"  # returned with its -1/-1 counter (persist)
            engine_stats = stats.get(str(card.get("instanceId") or ""))
            # a noncreature permanent the Engine shows with a power is a creature now (`_animation`)
            animated = not creature and (side, name + ANIMATED) in net.kinds and \
                (turned or isinstance(engine_stats, Mapping) and "currentPower" in engine_stats)
            earthbent = not creature and (side, name + EARTH) in net.kinds and bool(plus_on or turned and not animated)
            if earthbent:
                kind, creature = name + EARTH, True  # an earthbent land, whatever counters it has left
            elif animated:
                kind, creature = name + ANIMATED, True
            elif not creature and f"fresh:{side}:{name}" in net.places and \
                    (card.get("summoningSick") or card.get("summoningSickness")):
                marking[f"fresh:{side}:{name}"] += 1  # it entered this turn (`animated_variants`)
            keywords_on = [*((engine_stats.get("keywords") or ()) if isinstance(engine_stats, Mapping) else ()),
                           *worn.get(str(card.get("instanceId") or ""), ())]
            if creature and keywords_on and (side, kind) in net.kinds:
                # a keyword the Engine shows on it (granted this turn), or its Equipment gives:
                # the kind derived for it
                kind = _keyword_kind(net, side, kind, keywords_on)
            tapped = bool(card.get("tapped"))
            # summoning sickness holds back a creature only, and not one with haste (CR 302.6,
            # 702.10): a land or an artifact that entered this turn taps at once
            # the haste of its kind, or of the card as the Engine shows it (a haste granted this turn)
            # as blocks are declared, the defending player's creatures block, sick or not (CR 302.6)
            sick = bool(card.get("summoningSick") or card.get("summoningSickness")) and creature \
                and not (blocks_now and (side == "me") != (active_now == me_id)) \
                and "haste" not in (net.kinds.get((side, kind)) or {}).get("keywords", ()) \
                and "haste" not in _keywords(definition)
            zone = "tapped" if tapped else "new" if sick else "bf"
            instance = str(card.get("instanceId") or "")
            permanents[instance] = (side, kind)
            zones[instance] = zone
            if creature and instance in attacking:
                zone = "atk"
            elif creature and instance in blocking:
                zone = "blocking"
            if creature and (side, kind) in net.kinds:
                placed[instance] = (side, kind)
                plus = _number((card.get("counters") or {}).get("+1/+1")) if isinstance(card.get("counters"), Mapping) else 0.0
                if plus and f"ctr:{side}:{kind}" in net.places:
                    marking[f"ctr:{side}:{kind}"] += plus
                minus = _number((card.get("counters") or {}).get("-1/-1")) if isinstance(card.get("counters"), Mapping) else 0.0
                # the counters in a counted kind's body (`counted_kind`) are not counted again
                minus -= max(0.0, -float(net.kinds[(side, kind)].get("counted") or 0))
                if minus > 0 and f"mctr:{side}:{kind}" in net.places:
                    marking[f"mctr:{side}:{kind}"] += minus
            loyalty = _number((card.get("counters") or {}).get("loyalty")) if isinstance(card.get("counters"), Mapping) else 0.0
            if f"loyalty:{side}:{name}" in net.places and isinstance(card.get("counters"), Mapping) and \
                    "loyalty" in card["counters"]:
                marking[f"loyalty:{side}:{name}"] = marking.get(f"loyalty:{side}:{name}", 0.0) + loyalty
                marking[f"loyaltyKnown:{side}:{name}"] = 1.0  # `walkers_die`
            for counter, amount in (card.get("counters") or {}).items() if isinstance(card.get("counters"), Mapping) else ():
                if f"lock:{side}:{name}:{int(_number(amount))}" in net.places:
                    marking[f"lock:{side}:{name}:{int(_number(amount))}"] += 1  # the mana value it counters (`counter_locks`)
                if f"pctr:{side}:{name}:{counter}" in net.places:
                    marking[f"pctr:{side}:{name}:{counter}"] += _number(amount)  # its own (`_own_counter`)
            lore = _number((card.get("counters") or {}).get("lore")) if isinstance(card.get("counters"), Mapping) else 0.0
            if lore and f"lore:{side}:{name}:{int(lore)}" in net.places:
                marking[f"lore:{side}:{name}:{int(lore)}"] += 1  # a Saga's chapter (`sagas`)
            if (side, name) in net.equipment:
                attachments.append((side, name, str(card.get("attachedTo") or "")))
            elif "Aura" in str(definition.get("typeLine") or "") and card.get("attachedTo"):
                auras.append((side, name, str(card.get("attachedTo"))))
            if creature and f"dmgEach:{side}:{kind}" in net.places:
                damaged[kind].append(_number(card.get("damageMarked")))
            elif creature and _number(card.get("damageMarked")) > 0:
                marking[f"dmg:{side}:{kind}"] += _number(card.get("damageMarked"))
            if creature and (side, kind) in net.kinds:
                # the live power and toughness the Engine computes (an Aura on it, a static, a
                # pump) when it shows them; else the printed ones with modifiers and counters
                shown = stats.get(instance)
                live: Mapping[str, Any] = shown if isinstance(shown, Mapping) else {}
                if "currentPower" in live and "currentToughness" in live:
                    live_kinds.add(kind)
                    power, toughness = _number(live["currentPower"]), _number(live["currentToughness"])
                else:
                    power, toughness = _live_power(card, definition), _live_toughness(card, definition)
                boosts[kind].append(power - net.kinds[(side, kind)]["power"])
                toughs[kind].append(toughness - net.kinds[(side, kind)]["toughness"])
            marking[net.place(f"{zone}:{side}:{kind}", "card", side)] += 1
            marking[f"perms:{side}"] += 1
            for card_type, count in (("Land", "lands"), ("Creature", "creatures"), ("Artifact", "artifacts")):
                if card_type in str(definition.get("typeLine") or card.get("typeLine") or "") and \
                        not (card_type == "Creature" and name.endswith(RETURNED_AS)):
                    marking[f"{count}:{side}"] += 1
            if creature and (animated or earthbent) and not turned:
                marking[f"creatures:{side}"] += 1  # its type line does not say it
            if named_by[side, name]:
                chosen = _chosen_name(card, definition, observation)
                told = next((p for p in named_by[side, name] if _same_card(p.split(":", 3)[3], chosen)), None)
                if told is not None:
                    marking[told] += 1  # the card name it chose (`chosen_names`)
            for target, weight in net.cards.get(f"{side}:{name}", {}).get("presence", []):
                if target.startswith("landDrops:"):
                    continue  # the land drops left are read from the observation
                marking[target] += weight.value(marking)
            gated += net.cards.get(f"{side}:{name}", {}).get("gated", [])
        for on, holds, arcs in gated:
            # a static whose condition holds adds its arcs, read once the side's permanents are all there
            if holds.holds(marking):
                marking[on] += 1
                for target, weight in arcs:
                    marking[target] += weight.value(marking)
        for name in {str(key.split(":", 1)[1]) for key, card in net.cards.items() if key.startswith(f"{side}:") and card.get("ownSize")}:
            for on, holds, arcs in net.cards[f"{side}:{name}"]["ownSize"]:
                if holds.holds(marking):  # (on the kind, not once per copy)
                    marking[on] = 1
                    for target, weight in arcs:
                        marking[target] += weight.value(marking)
        for kind, values in boosts.items():
            # one kind, one power: the creatures' live power differs from the kind's by its average;
            # the side's anthem, which the net adds itself, is out of a live power
            bonus = sum(values) / len(values) - (marking.get(f"anthem:{side}", 0.0) if kind in live_kinds else 0.0)
            # the live value replaces what a static's presence put on the kind (an anthem whose
            # condition does not hold now adds nothing), a zero too
            if bonus or marking.get(f"boost:{side}:{kind}"):
                marking[f"boost:{side}:{kind}"] = bonus
        for kind, values in damaged.items():
            # the kind's damage is on one creature (`dmg`), on top of what each has (`dmgEach`):
            # what the least damaged one has is on each, the most damaged one carries the rest.
            # Bounded: a third creature's damage between the two is read as the least
            each = min(values) if len(values) > 1 else 0.0
            if each > 0:
                marking[f"dmgEach:{side}:{kind}"] += each
            if max(values) > each:
                marking[f"dmg:{side}:{kind}"] += max(values) - each
        for kind, values in toughs.items():
            if any(values) or marking.get(f"tough:{side}:{kind}"):
                marking[f"tough:{side}:{kind}"] = sum(values) / len(values)
        for kind in {*boosts, *toughs}:
            # a derived kind's power also reads its parents' lasting bonuses (`lineage`): its own
            # place holds what the live value adds to them
            for zone in ("boost", "tough"):
                place = f"{zone}:{side}:{kind}"
                parents = sum(marking.get(f"{zone}:{side}:{k}", 0.0) for k in lineage(kind, net.kinds[(side, kind)])[1:])
                if parents and place in marking:
                    marking[place] -= parents
        if side == "me" and decks and decks.get("me"):
            known = Counter(str(_definition(c).get("name", "")) for c in _main_deck(decks["me"]))
            for name, copies in known.items():
                left = copies - seen.get(name, 0)
                if left > 0 and f"lib:me:{name}" in net.places:
                    marking[f"lib:me:{name}"] = float(left)
        pool = player.get("manaPool") or []
        for unit in pool if isinstance(pool, list) else []:
            # a unit of the pool, as the Engine shows it: {"symbol": "W"} (or a bare symbol)
            symbol = (unit.get("symbol") or unit.get("color")) if isinstance(unit, Mapping) else unit
            color = str(symbol or "C").strip("{}")[:1].upper()
            color = color if color in COLORS else "C"
            marking[f"mana:{side}:{color}"] += 1
            marking[f"mana:{side}"] += 1
    active_index = int(observation.get("activePlayer", 0) or 0)
    active_id = str(players[active_index].get("id")) if 0 <= active_index < len(players) else me_id
    active = "me" if active_id == me_id else "opponent"
    step = ENGINE_STEPS.get(str(observation.get("step") or "main1"), "main1")
    if step == "combatDamage" and _first_strikes_only(net, observation, combat, placed):
        step = "firstStrikeDamage"
    _set_phase(marking, net.players, active, step)
    _combat_progress(net, marking, combat, placed, step)
    for modifier in observation.get("ruleModifiers") or []:
        # a player with protection from everything until their next turn (The One Ring)
        if isinstance(modifier, Mapping) and modifier.get("kind") == "protectionFromEverything":
            held = "me" if str(modifier.get("playerId")) == me_id else "opponent"
            marking.update({place: BIG_GUARD for source in net.players
                            if (place := f"prevent:{held}:{source}:{PROTECTED}") in net.places})
    # a regeneration shield on a creature (CR 701.15a): on its kind, when the net reads shields
    for modifier in observation.get("ruleModifiers") or []:
        if isinstance(modifier, Mapping) and modifier.get("kind") == "regenerationShield" and \
                str(modifier.get("cardInstanceId")) in placed:
            side, kind = placed[str(modifier.get("cardInstanceId"))]
            if f"shield:{side}:{kind}" in net.places:
                marking[f"shield:{side}:{kind}"] += 1
    for side, name, holder in attachments:
        # an Equipment is attached to a creature of a kind, or to nothing
        carrier = placed.get(holder)
        place = f"carry:{side}:{name}:{carrier[1]}" if carrier and carrier[0] == side else f"loose:{side}:{name}"
        if carrier and place not in net.places and (carrier[0], carrier[1]) in net.kinds:
            # on a creature in the kind its keywords made: carried by its own kind
            place = f"carry:{side}:{name}:{lineage(carrier[1], net.kinds[carrier])[-1]}"
        if place in net.places:
            marking[place] += 1
    for side, name, holder in auras:
        # an Aura on a creature of a kind (`auras_fall` sends it to the graveyard with it), or on
        # a land by name (`land_attach_variants`)
        carrier = placed.get(holder) or permanents.get(holder)
        if carrier and holder not in placed:
            # a land: it is the land `land+Aura`, in the zone it is in
            enchanted = _land_aura_kind(carrier[1], name)
            was, now = (f"{zones.get(holder, 'bf')}:{carrier[0]}:{k}" for k in (carrier[1], enchanted))
            if now in net.places and marking.get(was, 0.0) >= 1:
                marking[was] -= 1
                marking[now] += 1
                carrier = (carrier[0], enchanted)
        place = f"enchants:{side}:{name}:{carrier[0]}:{carrier[1]}" if carrier else ""
        if place in net.places:
            marking[place] += 1
    _mark_granted_abilities(net, marking, observation, placed)
    remaining = sides.get(active, {}).get("landPlaysRemaining")
    marking[f"landDrops:{active}"] = float(remaining) if isinstance(remaining, (int, float)) else \
        1 + marking[f"extraLand:{active}"]
    if step == "declareAttackers":
        # attackers are being declared: every creature not declared yet may still be (the pass
        # into the step fills this; the Engine may show the declarations one by one)
        declared = sum(1 for c in sides.get(active, {}).get("battlefield") or []
                       if isinstance(c, Mapping) and str(c.get("instanceId") or "") in attacking)
        marking[f"attacks:{active}"] = max(0.0, marking[f"creatures:{active}"] - declared)
        if any(isinstance(e, Mapping) and e.get("kind") == "attackDeclared" and e.get("turnNumber") == turn
               for e in observation.get("events") or []):
            # the declaration is done (`attacks_declared_first`): priority in the step, no attack left
            marking[f"attacks:{active}"] = 0.0
        else:
            # not finished yet: the attack triggers of the creatures declared so far are still to
            # come (the Engine puts them on the stack once the declaration is done, CR 508.3a)
            for instance in sorted(attacking):
                attacker = placed.get(instance)
                attack = net.transitions.get(f"attack:{attacker[0]}:{attacker[1]}") if attacker else None
                for place, weight in attack.outputs if attack is not None else []:
                    if place.startswith("trig:"):
                        marking[place] += weight.value(marking)
    used = _used_this_turn(sides.get(active, {}), turn)
    for place in net.places:
        if place.startswith(f"once:{active}:"):
            marking[place] = 0 if place.split(":", 2)[2] in used else 1
    _held_links(net, marking, sides)
    _count_types(net, marking, "any")
    for counted_place, counted_expr in net.counted.items():
        # the count bonuses are in the bonuses the Engine shows; a kind with none out keeps its own
        marking[counted_place] = counted_expr.value(marking)
        if counted_place in net.counted_per:
            marking[counted_place] = float(marking[counted_place] // net.counted_per[counted_place])
    for counted_place, holder, bonus_place, unit in net.count_unborn:
        if not any(marking.get(f"{zone}:{holder}") for zone in BATTLEFIELD_ZONES):
            added = unit * marking[counted_place]
            marking[bonus_place] += added
            # a creature of a kind derived from it (an Aura's keywords) reads this bonus through
            # its lineage: its own place, set from its live power, gives it back
            side, kind = holder.split(":", 1)
            stat = bonus_place.split(":", 1)[0]
            for (q, derived), info in net.kinds.items():
                if q == side and derived != kind and kind in lineage(derived, info)[1:] and \
                        any(marking.get(f"{zone}:{q}:{derived}") for zone in BATTLEFIELD_ZONES):
                    marking[f"{stat}:{q}:{derived}"] -= added
    for q in net.players:
        if f"landNames:{q}" in net.places:  # (`LinesBuilder.land_names` keeps it from here on)
            lands = {t.card for t in net.transitions.values() if t.kind == "land" and t.side == q}
            marking[f"landNames:{q}"] = float(sum(
                any(marking.get(f"{zone}:{q}:{name}", 0) >= 1 for zone in ("bf", "tapped")) for name in lands))
    for product, (casts, there) in net.per_cast.items():
        marking[product] = marking[casts] * sum(marking[p] for p in there)
    return {k: v for k, v in marking.items() if v}


def _count_types(net: PetriNet, marking: dict[str, float], whose: str) -> None:
    """The card types in a player's graveyard, or in every graveyard (`any`), as `graveyard_types` counts them."""
    if f"gyTypes:{whose}" not in net.places:
        return
    for start in (f"gyType:{whose}:", f"gyTypesFrom:{whose}:"):
        for t in net.transitions.values():
            if t.id.startswith(start) and t.id.endswith(":gains") and all(g.holds(marking) for g in t.guards):
                for place, weight in t.outputs:
                    marking[place] += weight.value(marking)


def _mark_granted_abilities(net: PetriNet, marking: dict[str, float], observation: Mapping[str, Any],
                            placed: Mapping[str, tuple[str, str]]) -> None:
    """An activated ability granted this turn (an `abilityGranted` event) to a creature on the
    battlefield: a `granted` token on its kind, for the piece whose rule is that ability; one the
    creature has activated since is used up (only for a creature with no activated ability of its
    own, whose activations can be told apart)."""
    turn = observation.get("turnNumber")
    events = [e for e in observation.get("events") or [] if isinstance(e, Mapping) and e.get("turnNumber") == turn]
    for event in events:
        ability = (event.get("detail") or {}).get("ability") if event.get("kind") == "abilityGranted" else None
        holder = placed.get(str(event.get("cardInstanceId") or ""))
        if not isinstance(ability, Mapping) or holder is None:
            continue
        side, kind = holder
        rule = {key: value for key, value in ability.items() if key != "temporaryUntilTurn"}
        piece = next((key.split(":", 1)[1] for key, card in net.cards.items() if key.startswith(f"{side}:")
                      and ":granted:" in key and (card.get("rules") or [None])[0] == rule), None)
        place = f"granted:{side}:{piece}:{kind}"
        if piece is None or place not in net.places:
            continue
        own = (net.cards.get(f"{side}:{kind}") or {}).get("rules") or []
        used = not any(r.get("kind") == "activatedAbility" for r in own) and any(
            e.get("kind") == "activatedAbilityPutOnStack" and e.get("cardInstanceId") == event.get("cardInstanceId")
            and _number(e.get("sequence")) > _number(event.get("sequence")) for e in events)
        if not used:
            marking[place] += 1


def _first_strikes_only(net: PetriNet, observation: Mapping[str, Any], combat: Mapping[str, Any],
                        placed: Mapping[str, tuple[str, str]]) -> bool:
    """Is a combat damage step the Engine names `combatDamage` the first-strike one (CR 510.4)?
    Since the attackers were declared (the events going back that far), a first or double
    striker among the combatants has dealt damage and no other combatant has."""
    events = [e for e in observation.get("events") or [] if isinstance(e, Mapping)]
    start = max((i for i, e in enumerate(events) if e.get("kind") in {"attackDeclared", "attackerDeclared"}),
                default=None)
    if start is None:
        return False
    dealt = {str((e.get("detail") or {}).get("source")) for e in events[start:] if e.get("kind") == "damageDealt"}
    combatants = {str(e.get(key)) for key, group in (("attackerId", "attackers"), ("blockerId", "blockers"))
                  for e in combat.get(group) or [] if isinstance(e, Mapping)}
    early = {c for c in combatants if c in placed and
             {"firstStrike", "doubleStrike"} & set(net.kinds[placed[c]]["keywords"])}
    return bool(early & dealt) and not (combatants - early) & dealt


def _combat_progress(net: PetriNet, marking: dict[str, float], combat: Mapping[str, Any],
                     placed: Mapping[str, tuple[str, str]], step: str) -> None:
    """Where an attacker stands in the combat. A blocked attacker stays blocked (CR 509.1h): it
    sits in its BlockedBy pair place, not in `atk`, where it would hit the player. Damage is dealt
    as its step begins (CR 510.2), so the strikes of the steps up to the current one are dealt: an
    unblocked attacker has moved on to `struck` or `done`, and a pair owes only the later ones."""
    if step not in STEPS:
        return
    now = STEPS.index(step)
    blockers_of: dict[str, list[str]] = defaultdict(list)
    for entry in combat.get("blockers") or []:
        if isinstance(entry, Mapping):
            blockers_of[str(entry.get("attackerId"))].append(str(entry.get("blockerId")))
    for entry in combat.get("attackers") or []:
        if not isinstance(entry, Mapping) or str(entry.get("attackerId")) not in placed:
            continue
        attacker = str(entry.get("attackerId"))
        p, a = placed[attacker]
        if marking.get(f"atk:{p}:{a}", 0.0) < 1:
            continue
        steps = _strike_steps(net.kinds[(p, a)]["keywords"])
        due = [s for s in steps if STEPS.index(s) > now]
        blockers = [placed[b] for b in blockers_of.get(attacker, []) if b in placed]
        if not blockers_of.get(attacker):
            if len(due) < len(steps):
                marking[f"atk:{p}:{a}"] -= 1
                marking[f"{'struck' if due else 'done'}:{p}:{a}"] += 1
            continue
        if len(blockers) != len(blockers_of[attacker]) or len({q for q, _ in blockers}) != 1:
            continue  # a blocker no kind names: the pair is not in the net
        q = blockers[0][0]
        names = [b for _, b in blockers]
        # the first blocker (two with menace) in the pair, the others helping; the division of
        # the damage is still to assign
        heads = [[x] for x in names] + [[x, y] for i, x in enumerate(names) for j, y in enumerate(names) if i != j]
        order = next((o for o in heads if f"pair:{p}:{a}:{q}:{'+'.join(o)}" in net.places), None)
        if order is None:
            continue
        helpers = list(names)
        for b in order:
            helpers.remove(b)
        if any(f"help:{p}:{a}:{q}:{b}" not in net.places for b in helpers):
            continue
        label = "+".join(order)
        marking[f"atk:{p}:{a}"] -= 1
        marking[f"pair:{p}:{a}:{q}:{label}"] += 1
        marking[f"blockedKind:{p}:{a}"] += 1
        marking[f"owedA:{p}:{a}:{q}:{label}"] += len(due)
        trample = "trample" in net.kinds[(p, a)]["keywords"]
        deathtouch = "deathtouch" in net.kinds[(p, a)]["keywords"]
        for b in order:
            owed = [s for s in _strike_steps(net.kinds[(q, b)]["keywords"]) if STEPS.index(s) > now]
            marking[f"owedB:{p}:{a}:{q}:{label}:{b}"] += len(owed)
            marking[f"firstB:{p}:{a}:{q}:{b}"] += 1
        for b in helpers:
            owed = [s for s in _strike_steps(net.kinds[(q, b)]["keywords"]) if STEPS.index(s) > now]
            marking[f"help:{p}:{a}:{q}:{b}"] += 1
            marking[f"helped:{p}:{a}"] += 1
            if trample:
                marking[f"helpTough:{p}:{a}"] += 1.0 if deathtouch else \
                    toughness_left(q, b, net.kinds[(q, b)]).value(marking)
            marking[f"owedH:{p}:{a}:{q}:{b}"] += len(owed)


def _live_stat(card: Mapping[str, Any], definition: Mapping[str, Any], stat: str) -> float:
    """A creature's live `stat` ("power" or "toughness"): the printed one, its modifier and +1/+1
    and -1/-1 counters, as the SDK's `Card.power`."""
    printed = str(definition.get(stat) or "0")
    base = float(printed) if printed.lstrip("-").isdigit() else 0.0
    counters = card.get("counters") or {}
    plus = _number(counters.get("+1/+1")) if isinstance(counters, Mapping) else 0.0
    minus = _number(counters.get("-1/-1")) if isinstance(counters, Mapping) else 0.0
    return base + _number(card.get(f"{stat}Modifier")) + plus - minus


def _live_power(card: Mapping[str, Any], definition: Mapping[str, Any]) -> float:
    return _live_stat(card, definition, "power")


def _live_toughness(card: Mapping[str, Any], definition: Mapping[str, Any]) -> float:
    return _live_stat(card, definition, "toughness")


def known_library_depth(observation: Mapping[str, Any]) -> int:
    """The depth of the known cards on top of a library a net needs for this observation (the
    `observation` of a decision): the most known top cards of a player (the reader's
    `libSeen`), and one more for a card put on top of them, so it does not push the last known one
    out; `KNOWN_DEPTH` at least, `KNOWN_DEPTH_CAP` at most."""
    known = 0
    for player in observation.get("players") or []:
        library = player.get("library") if isinstance(player, Mapping) else None
        if not isinstance(library, list):
            continue
        top = 0
        for card in reversed(library):  # the top last
            if not isinstance(card, Mapping) or _hidden_card(card):
                break
            top += 1
        known = max(known, top)
    return min(KNOWN_DEPTH_CAP, max(KNOWN_DEPTH, known + 1))


def _hidden_card(card: Mapping[str, Any]) -> bool:
    """A card the Engine shows face down to the viewer: hidden in its zone, or with no name."""
    return str(card.get("instanceId", "")).startswith("hidden:") or _card_name(card) in {"", "Hidden card"}


def _incarnation(card: Mapping[str, Any]) -> int | None:
    """The Engine's incarnation number of a card where it is (a new one each time it changes zone),
    from its `trackedZoneObject:object:incarnation:<n>:...` flag."""
    for flag in (card.get("flags") or {}):
        match = re.match(r"trackedZoneObject:object:incarnation:(\d+):", str(flag))
        if match:
            return int(match.group(1))
    return None


ONCE_PER_TURN_FLAGS = ("activationRestriction", "loyaltyAbility")
"""The ids of the Engine's once-per-turn activation limits (CR 602.5b, CR 606.3): a permanent
whose ability with such a limit was activated this turn carries the flag `<id>:turn:<turn>`."""


def _used_this_turn(player: Mapping[str, Any], turn: Any) -> set[str]:
    """The names of `player`'s permanents whose once-per-turn ability is used this turn (every
    copy of the name: one copy still free keeps the name's `once:` place)."""
    if turn is None:
        return set()
    marks = {f"{kind}:turn:{turn}" for kind in ONCE_PER_TURN_FLAGS}
    used: set[str] = set()
    free: set[str] = set()
    for card in player.get("battlefield") or []:
        if not isinstance(card, Mapping):
            continue
        flags = card.get("flags") or {}
        on = {str(f) for f, v in flags.items() if v} if isinstance(flags, Mapping) else {str(f) for f in flags}
        (used if on & marks else free).add(_card_name(card))
    return used - free


def _held_links(net: PetriNet, marking: dict[str, float], sides: Mapping[str, Mapping[str, Any]]) -> None:
    """A card held in exile by a permanent on the battlefield until it leaves (`held:`, read by
    its leave trigger): the Engine does not list the link, so each such source takes the exiled
    permanent card that changed zone first after it entered (the next incarnation number), one
    card per source."""
    sources: list[tuple[int, str, str]] = []
    exiled: list[tuple[int, str, str]] = []
    for side in net.players:
        for card in sides.get(side, {}).get("battlefield") or []:
            number = _incarnation(card) if isinstance(card, Mapping) else None
            name = _card_name(card) if isinstance(card, Mapping) else ""
            if number is not None and any(p.startswith(f"held:{side}:{name}:") for p in net.places):
                sources.append((number, side, name))
        for card in sides.get(side, {}).get("exile") or []:
            number = _incarnation(card) if isinstance(card, Mapping) else None
            if number is not None:  # in its owner's exile
                exiled.append((number, side, _card_name(card)))
    taken: set[int] = set()
    for number, side, name in sorted(sources):
        for later, owner, card in sorted(exiled):
            place = f"held:{side}:{name}:{owner}:{card}"
            if later > number and later not in taken and place in net.places:
                marking[place] += 1
                taken.add(later)
                break


def _card_name(card: Mapping[str, Any]) -> str:
    name = str(_definition(card).get("name") or card.get("name") or "")
    if _definition(card).get("isToken") and name.endswith(" Token"):
        name = name[: -len(" Token")]  # a token set up by a position: "Saproling Token"
    return name

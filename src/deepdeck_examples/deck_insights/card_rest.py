"""The second reading of a card's Rule IR: every effect the effect graph gave no row for.

`card_links` reads the effect graph first. The graph does not follow a card through every choice, nor into
what a card grants, creates or does "when you do". `rest(links)` goes through each effect of each rule that has
no row yet, finds which cards it is about through the rule's own choices and bindings, and adds the rows. What
it cannot read it returns, so that `unread_parts` says it: an effect is in a row, or neutral, or said unread.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from typing import Any

from ..effect_graph.cast_profile import parse_cost
from ..effect_graph.graph import GraphBuilder
from ..effect_graph.walker import CardWalker

LISTS = frozenset({"effects", "then", "else", "onPerformed", "replacement", "declineEffects", "action", "modifiers", "costs",
                   "additionalCosts", "actions", "onDeclined", "cost", "acquisitionCost"})
"""The keys under which an IR node is something that happens."""
ZONES = frozenset({"hand", "library", "graveyard", "exile", "battlefield", "anyGraveyard", "outsideGame", "stack"})
CONTAINERS = frozenset({"conditional", "conditionalEffect", "optionalEffects", "optionalAction", "forEachPlayer", "forEachObject",
                        "createReflexiveTrigger", "installDelayedStepTrigger", "installDelayedZoneChangeTrigger",
                        "installCreatedTrigger", "optionalPayCostPerformEffects", "tryPayCost", "chooseOneEffect", "performAction",
                        "installTemporaryStaticModifiers", "installOneShotModifier", "grantAbility", "grantActivatedAbility",
                        "grantTriggeredAbility", "payCost", "createEmblem", "castAnyNumber", "grantPermission"})
"""What only holds other effects: each of them is looked at by itself."""
NEUTRAL = frozenset({
    # choosing, looking, bookkeeping: the move that follows has the row
    "chooseCards", "chooseOrder", "chooseCardName", "chooseColor", "chooseOption", "chooseNumber", "choosePlayers",
    "choosePermanents", "chooseTargets", "bind", "revealCards", "revealCard", "revealHand", "revealFromTopUntilCount", "lookAtTopCards",
    "lookAtHand", "lookAtTopLibrary", "revealLibraryTop", "shuffleZone", "shuffleLibrariesHolding", "recordLibrarySearch",
    "storeDecision", "emitAbilitySignal", "keywordActionContribution", "setPrepared", "discardEntryChoices",
    # how a permanent enters or fights
    "setEnteringState", "grantKeyword", "loseKeywords", "removeKeywordsFromPermanents", "blockRestriction", "allowAttackWithDefender",
    "attackEachCombatIfAble", "defendingPlayerCombatRestriction", "switchPowerToughness", "attachPermanent", "unattachPermanent",
    "grantFlashCasting", "castAsThoughFlash", "castOnlyAtSorceryTiming", "unpreventableDamage", "noMaximumHandSize",
    "legendRuleDoesNotApply", "exert"})
"""Nothing passes between hubs: no row, and nothing left unread."""
MOVES = frozenset({
    "moveCards", "exilePermanent", "exileObject", "exileTargetCards", "exileCard", "exileGraveyardCards", "destroyPermanent",
    "sacrificePermanent", "sacrificePermanents", "returnToOwnersHand", "returnPermanentToOwnersHand", "putPermanentOnOwnerLibrary",
    "gainControlPermanent", "play", "cast", "castOneCard", "drawCards", "mill", "discardCards", "discardCard", "discardHand",
    "createTokens", "addMana", "payMana", "payLife", "gainLife", "loseLife", "dealDamage", "putCounters", "putEnteringCounters",
    "putCountersOnSource", "removeCounters", "removeAllCounters", "tap", "tapPermanent", "untap", "untapPermanent", "untapPermanents",
    "copyStackItem", "copyResolvingStackObject", "counterSpell", "counterStackObject", "grantExtraTurn", "winGame", "loseGame",
    "reduceOwnGenericCastingCost", "reduceCastingCost", "modifyPowerToughness", "setBasePowerToughness", "proliferate",
    "replaceDamage", "replaceEventQuantity", "payChosenObjects"})
"""What passes between hubs, or changes how much does: `audit` looks for it anywhere in a rule."""
WITH_HUB = frozenset({"persist", "undying", "infect", "wither", "myriad", "prowess", "exalted", "riot", "changeling", "umbraArmor"})
"""Keywords that do move cards, counters or tokens, and are in no row yet when a card gives them."""
BOARD = frozenset({"permanents", "eachPermanent", "attachedPermanent", "triggeringPermanent", "observedEventObject",
                   "triggeringObject", "combatCounterpart", "attachedObject", "anyTarget"})
EVENTS = {
    "attachedPermanentDied": ("graveyard", "dies", "battlefield"), "permanentSacrificed": ("graveyard", "sacrificed", "battlefield"),
    "playerDiscardedCard": ("graveyard", "discarded", "hand"), "cardsDiscarded": ("graveyard", "discarded", "hand"),
    "cardCycled": ("graveyard", "discarded", "hand"), "lifeGained": ("life", "gained", None), "lifeLost": ("life", "lost", None),
    "controlledPermanentLeftBattlefield": ("battlefield", "leaves", None), "permanentTapped": ("untapped", "tapped", None),
    "controlledPermanentManaAbilityActivated": ("mana", "madeMana", None), "countersPlaced": ("counters", "placed", None)}
"""The events the factors do not name: hub, how, and where the object comes from."""
FIGHTS = frozenset({"stepBegan", "stateConditionMet", "sagaChapterReached", "combatDamageToPlayer", "damageDealtBySource",
                    "controlledCreaturesAttacked", "attachedPermanentDeclaredAttacker", "attachedPermanentCombatDamageToPlayer",
                    "controlledCreaturesCombatDamageToPlayer", "attackersAttackedPlayer", "attachedCreatureBecameBlocked",
                    "controlledCreatureBecameBlocked", "attachedPermanentDeclaredBlocker", "becameTarget", "turnedFaceUp"})
"""Turns and combat: events no hub has."""
REFERENCES = ("id", "binding", "decisionId")


def effect_nodes(node: Any, path: str, listed: bool = False, event: Any = None) -> Iterator[tuple[str, Mapping[str, Any], Any]]:
    """Each thing that happens under an IR node, with its path and the event of the trigger it is in."""
    if not isinstance(node, Mapping):
        return
    if listed and node.get("kind"):
        yield path, node, event
    event = node.get("event") or event
    for key, value in node.items():
        if key == "cost" and _paid_by_another(node):
            continue
        if isinstance(value, list):
            for i, item in enumerate(value):
                yield from effect_nodes(item, f"{path}.{key}[{i}]", key in LISTS, event)
        elif isinstance(value, Mapping):
            yield from effect_nodes(value, f"{path}.{key}", key in LISTS, event)


def _paid_by_another(node: Mapping[str, Any]) -> bool:
    """"Unless its controller pays": the cost is not this card's controller's."""
    payer = node.get("player") or node.get("payer") or {}
    return bool(payer.get("kind")) and (payer["kind"] != "controllerOf" or (payer.get("object") or {}).get("kind") != "self")


def _walk(node: Any) -> Iterator[Mapping[str, Any]]:
    if isinstance(node, Mapping):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def mana_colors(mana: Any) -> str | None:
    """The colours (and C) an `addMana` may give, in WUBRGC order; None when the game decides."""
    found: set[str] = set()
    for text in [mana] if isinstance(mana, str) else [v for n in _walk(mana) for v in _strings(n)]:
        for symbol in re.findall(r"\{([^}]*)\}", text) or ([text] if text in "WUBRGC" else []):
            found |= {"C"} if symbol.isdigit() else set(symbol) & set("WUBRGC")
    if not found and isinstance(mana, Mapping) and mana.get("kind") in {"chooseColor", "chooseColors"}:
        found = set("WUBRG")
    return "".join(c for c in "WUBRGC" if c in found) or None


def _strings(node: Mapping[str, Any]) -> list[str]:
    out = [v for key, v in node.items() if isinstance(v, str) and key != "kind"]
    return out + [v for value in node.values() if isinstance(value, list) for v in value if isinstance(v, str) and v]


class _Where:
    """Which cards a reference is about: sides, zone, filter, and whether it is the card itself."""

    def __init__(self, card: Mapping[str, Any], rule: Mapping[str, Any]) -> None:
        self.walker = CardWalker(GraphBuilder(), "me", card)
        self.rule = rule
        self.event = rule.get("event") or {}
        self.walker.event = self.event
        self.bindings: dict[str, tuple[str, Mapping[str, Any]]] = {}
        self.moved: dict[str, Mapping[str, Any]] = {}
        for node in _walk(rule):
            if node.get("kind") == "forEachPlayer" and node.get("bind"):
                self.walker.players.setdefault(str(node["bind"]), node.get("players"))
            if node.get("bind") and node.get("kind"):
                self.bindings.setdefault(str(node["bind"]), ("done", node))
            if node.get("kind") == "moveCards" and isinstance(node.get("cards"), Mapping) and (named := self.name(node["cards"])):
                self.moved.setdefault(named, node)
            name = node.get("id")
            if isinstance(name, str) and any(node.get(key) for key in ("candidates", "from", "value", "cards", "objects")):
                self.bindings.setdefault(name, ("choice", node))
                if node.get("candidates"):
                    self.walker.bindings.setdefault(name, {"zone": node["candidates"].get("zone"), "where": node["candidates"].get("where"),
                                                           "targets": node["candidates"].get("kind")})

    @staticmethod
    def name(thing: Mapping[str, Any]) -> str:
        """What a reference names; the first of several chosen together is "cost:0"."""
        return next((re.sub(r":\d+$", "", str(thing[key])) for key in REFERENCES if thing.get(key)), "")

    def sides(self, player: Any) -> list[str]:
        return self.walker.sides(player)

    def zone(self, zone: Any) -> tuple[list[str], str] | None:
        if not isinstance(zone, Mapping) or zone.get("kind") not in ZONES:
            return None
        kind = str(zone["kind"])
        if zone.get("players"):  # "all graveyards"
            return self.sides(zone["players"]), kind
        if kind == "anyGraveyard":
            return ["me", "opponent"], "graveyard"
        return self.sides(zone.get("player")), "sideboard" if kind == "outsideGame" else kind

    def of(self, thing: Any, depth: int = 0) -> tuple[list[str], str, Any, bool] | None:
        if not isinstance(thing, Mapping) or depth > 25:
            return None
        kind = str(thing.get("kind"))
        if kind == "self":
            zone = self.rule.get("activationZone") or self.rule.get("triggerZone")
            return ["me"], str(zone or ("stack" if self.rule.get("kind") == "spellAbility" else "battlefield")), None, True
        if kind == "triggeringCard":
            events = self.event.get("events") or [] if self.event.get("kind") == "oneOf" else [self.event]
            for event in events:
                moved = (event.get("subject") or {}).get("object") or {}
                named = str(event.get("kind"))
                zone = "graveyard" if "Died" in named or "iscarded" in named or named == "permanentSacrificed" else \
                    event.get("to") or event.get("destination")
                if zone in ZONES:
                    own = (event.get("object") or moved).get("kind") == "self"
                    whose = event.get("player") or moved.get("owner")
                    return self.sides(whose) if whose else ["me"] if own else ["me", "opponent"], str(zone), event.get("where") or moved.get("where"), own
            return None
        where = thing.get("where")
        if kind in {"cardsExiledWithSource", "cardExiledWithSource"}:
            return ["me"], "exile", where, False
        for key in REFERENCES:
            called = str(thing.get(key))
            called = called if called in self.bindings else re.sub(r":\d+$", "", called)
            if kind != "bind" and called in self.bindings and not thing.get("candidates"):
                how, node = self.bindings[called]
                found = self.done(node, depth + 1) if how == "done" else \
                    self.of(node.get("candidates") or node.get("from") or node.get("value") or node.get("cards") or node.get("objects"), depth + 1)
                if found and node.get("performer"):  # "target player exiles a card from their graveyard"
                    found = (self.sides(node["performer"]), *found[1:])
                return found and (found[0], found[1], node.get("where") or where or found[2], found[3])
        if (place := self.zone(thing) or self.zone(thing.get("zone")) or self.zone(thing.get("from"))) is not None:
            return *place, where, False
        if kind in BOARD:
            whose = thing.get("controller")
            return self.sides(whose) if whose else ["me", "opponent"], "battlefield", where, False
        for key in ("objects", "cards", "object", "card", "from", "left", "sets", "selectors", "value", "permanent"):
            for inner in thing[key] if isinstance(thing.get(key), list) else [thing.get(key)]:
                if (found := self.of(inner, depth + 1)) is not None:
                    return found[0], found[1], where or found[2], found[3]
        return None

    def last(self, thing: Any, depth: int = 0) -> tuple[list[str], str, Any, bool] | None:
        """Where a card is after the last move of what it was chosen among ("exile two, choose one of them")."""
        name = self.name(thing) if isinstance(thing, Mapping) else ""
        if name in self.moved:
            return self.done(self.moved[name], 0)
        how, node = self.bindings.get(name, ("", {}))
        return self.last(node.get("from") or node.get("value"), depth + 1) if how == "choice" and depth < 9 else None

    def done(self, node: Mapping[str, Any], depth: int) -> tuple[list[str], str, Any, bool] | None:
        """Where the cards an effect bound are after it."""
        kind = str(node.get("kind"))
        about = self.of(node.get("cards") or node.get("permanent") or node.get("object") or node.get("zone"), depth)
        where, own = (about[2], about[3]) if about else (None, False)
        if kind in {"exilePermanent", "exileTargetCards", "exileFromTopUntil", "exileObject"}:
            return about[0] if about else ["me"], "exile", where, own
        if kind in {"mill", "discardCards", "discardHand"}:
            return self.sides(node.get("player")), "graveyard", where, False
        if kind == "createTokens":
            return self.sides(node.get("controller")), "battlefield", None, False
        if (place := self.zone(node.get("to"))) is not None:
            return *place, where, own
        return about


def _count(*nodes: Any) -> float | None:
    for node in nodes:
        value = node.get("value") if isinstance(node, Mapping) and node.get("kind") == "integer" else node
        if isinstance(value, (int, float)):
            return value
    return None


def rest(links: Any) -> list[str]:
    """Adds the rows the first reading left out; returns the kinds of what is still in no row."""
    unread: list[str] = []
    for i, rule in enumerate(links.rules):
        keyword = rule.get("kind") == "keywordAbility" and (rule.get("ability") or {}).get("kind") == "alternativeCost"
        if rule.get("kind") in {"keywordAbility", "keywordAbilityGroup", "rulesMarker", "adventureSpell", "prepareSpell"} and not keyword:
            continue
        nodes = list(effect_nodes(rule, f"rules[{i}]"))
        if not nodes:
            unread.append(f"rules[{i}]")
        where = _Where(links.card, rule)
        if rule.get("kind") == "triggeredAbility":
            unread += _events(links, where, i, rule.get("event") or {})
        nested: list[Any] = [rule.get("event")]
        for path, node, event in nodes:
            if event and event not in nested:  # an ability it installs or gives
                nested.append(event)
                unread += _events(links, where, i, event, path.rsplit(".effects", 1)[0] + ".event")
            where.event = where.walker.event = event or {}
            kind = str(node["kind"])
            if kind == "grantKeyword" and isinstance(node.get("keyword"), str) and node["keyword"] in WITH_HUB:
                unread.append(f"keyword:{node['keyword']}")
            if kind in CONTAINERS or kind in NEUTRAL or links.has(path, i, node):
                continue
            if not _effect(links, where, i, path, kind, node) or not links.told(path):
                unread.append(kind)
    unread += _audit(links, unread)
    for i, rule in enumerate(links.rules):  # last: their paths are inside the moves that bring them
        for path in _lifelink(rule, f"rules[{i}]"):
            links.add("me:life", "produces", "lifelink", i, path)
        for path, counter, count in _arriving_counters(rule, f"rules[{i}]"):
            links.add(f"me:counters:{counter}", "produces", "putEnteringCounters", i, path, amount=_count(count))
    return unread


def _audit(links: Any, unread: Iterable[str]) -> list[str]:
    """Every move of every rule, wherever it is written: the kinds of those in no row, not settled and not said unread."""
    said, silent = set(unread), []
    for i, rule in enumerate(links.rules):
        keyword = rule.get("kind") in {"keywordAbility", "keywordAbilityGroup"}
        if f"rules[{i}]" in said or keyword and not any(row["rule"] == i and row["how"] != "lifelink" for row in links.rows):
            continue  # said whole, or by its keyword
        for path, node in _moves(rule, f"rules[{i}]"):
            kind = str(node["kind"])
            if kind in said or links.told(path):
                continue
            if keyword and kind == "payMana":  # the price of a cycling, a flashback
                links.add("me:mana", "consumes", kind, i, path, amount=parse_cost(node.get("manaCost"))["total"])
                continue
            silent.append(kind)
    return silent


def _moves(node: Any, path: str) -> Iterator[tuple[str, Mapping[str, Any]]]:
    if isinstance(node, Mapping):
        if node.get("kind") in MOVES:
            yield path, node
        for key, value in node.items():
            if key not in {"splitFaces", "spell", "keywordProvenance"} and not (key == "cost" and _paid_by_another(node)):
                yield from _moves(value, f"{path}.{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _moves(value, f"{path}[{i}]")


def _named(node: Mapping[str, Any]) -> str:
    """The kind of counter; `any` when none is said or it is chosen in play."""
    counter = node.get("counter")
    return counter if counter and isinstance(counter, str) else "any"


def _lifelink(node: Any, path: str) -> Iterator[str]:
    """Where a rule has, gives or puts lifelink; not where it only asks for it."""
    if isinstance(node, Mapping):
        if node.get("kind") == "lifelink":
            yield path
        elif node.get("kind") != "hasKeyword":
            for key, value in node.items():
                yield from [path] if value == "lifelink" else _lifelink(value, f"{path}.{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from [f"{path}[{i}]"] if value == "lifelink" else _lifelink(value, f"{path}[{i}]")


def _arriving_counters(node: Any, path: str) -> Iterator[tuple[str, str, Any]]:
    """The counters a card or a token arrives with, said by the move and not by an effect of its own."""
    if isinstance(node, Mapping):
        listed = [*(node.get("enterWithCounters") or []), *((node.get("counters") or []) if node.get("kind") == "createTokens" else [])]
        for one in [*listed, *([node] if node.get("kind") == "entersWithCounters" else [])]:
            if isinstance(one, Mapping) and isinstance(one.get("counter"), str):
                yield path, one["counter"], one.get("count")
        for key, value in node.items():
            yield from _arriving_counters(value, f"{path}.{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _arriving_counters(value, f"{path}[{i}]")


def _events(links: Any, find: _Where, i: int, event: Mapping[str, Any], path: str = "") -> list[str]:
    """The trigger's own rows when it has none; what it waits for and no row says."""
    if not path and any(row["rule"] == i and row["direction"] == "triggers on" for row in links.rows):
        return []
    unread = []
    for one in event.get("events") or [] if event.get("kind") == "oneOf" else [event]:
        kind = str(one.get("kind"))
        moved = one.get("object") or (one.get("subject") or {}).get("object") or {}
        if moved.get("kind") == "self" or one.get("sourceIsSelf") or kind in FIGHTS or \
                one.get("lemma") in {"attack", "block", "dealDamage"}:
            continue
        if kind not in EVENTS:
            unread.append(f"event:{kind}")
            continue
        place, how, source = EVENTS[kind]
        place = f"counters:{_named(one)}" if place == "counters" else place
        for side in find.sides(one.get("player") or moved.get("controller")):
            links.add(f"{side}:{place}", "triggers on", how, i, path or f"rules[{i}].event", filter=one.get("where") or moved.get("where"),
                      other=source and f"{side}:{source}")
    return unread


def _effect(links: Any, find: _Where, i: int, path: str, kind: str, node: Mapping[str, Any]) -> bool:  # noqa: C901
    """One effect's rows; False when it is not read."""
    amount = _count(node.get("count"), node.get("quantity"), node.get("amount"), (node.get("quantity") or {}).get("count")
                    if isinstance(node.get("quantity"), Mapping) else None)

    def own(about: tuple[list[str], str, Any, bool]) -> dict[str, Any]:
        return {"filter": about[2], "object": links.thing if about[3] and not links.given(path) else None}

    def move(about: tuple[list[str], str, Any, bool] | None, target: str, sides: list[str] | None = None, how: str = kind) -> bool:
        if about is None:
            return False
        froms, zone, _, _ = about
        if zone == target:
            links.settled.add(path)  # its order or its owner: nothing passes
            return True
        many = amount if amount is not None else 1 if about[3] else None
        for side in froms:
            if (zone == "battlefield" or how == "exileTargetCards") and side == "opponent" and not (sides and "me" in sides):
                links.add(f"opponent:{zone}", "answers", how, i, path, amount=many, other=f"opponent:{target}", **own(about))
                continue
            to = side if sides is None or side in sides else sides[0]
            links.add(f"{side}:{zone}", "consumes", how, i, path, amount=many, other=f"{to}:{target}", **own(about))
            links.add(f"{to}:{target}", "produces", how, i, path, amount=many, other=f"{side}:{zone}", **own(about))
        return True

    about = find.of(node.get("cards") or node.get("permanent") or node.get("object") or node.get("card") or node.get("permanents")
                    or node.get("objects"))
    if kind == "moveCards":
        source, target = find.zone(node.get("from")), find.zone(node.get("to"))
        if about is None and source is None or target is None:
            return False
        if source is not None:
            about = (*source, about[2] if about else None, bool(about and about[3]))
        if node.get("performer") and about is not None:
            about = (find.sides(node["performer"]), *about[1:])  # its "you" is who does it
        player = (node.get("to") or {}).get("player") or {}
        stays = player.get("kind") == "ownerOf" and (player.get("object") or {}).get("kind") != "self"
        return move(about, target[1], None if stays or node.get("performer") else target[0])  # (each player's own cards)
    if kind in {"exilePermanent", "exileObject", "exileTargetCards"}:
        return move(about, "exile")
    if kind == "destroyPermanent":
        return move(about, "graveyard")
    if kind in {"sacrificePermanent", "sacrificePermanents"}:
        whose = find.sides(node["player"]) if node.get("player") else ["me"]
        return move((whose, "battlefield", about[2] if about else node.get("where"), bool(about and about[3])), "graveyard")
    if kind in {"returnToOwnersHand", "returnPermanentToOwnersHand"}:
        return move(about or (["me"], "battlefield", node["where"], False) if about or node.get("where") else None, "hand")
    if kind == "putPermanentOnOwnerLibrary":
        return move(about, "library")
    if kind == "moveAbilitySourceToBattlefield":
        return move((["me"], str(find.rule.get("triggerZone") or "graveyard"), None, True), "battlefield")
    if kind == "exileGraveyardCards":
        return move((find.sides(node.get("player")), "graveyard", node.get("where"), False), "exile")
    if kind == "exileCard":
        place = find.zone(node.get("zone"))
        return place is not None and move((*place, node.get("where"), False), "exile")
    if kind == "gainControlPermanent":
        for side in about[0] if about else []:
            if about is not None and side == "opponent":
                links.add("opponent:battlefield", "answers", kind, i, path, amount=1, other="me:battlefield", **own(about))
                links.add("me:battlefield", "produces", kind, i, path, amount=1, other="opponent:battlefield", **own(about))
        return about is not None
    if kind in {"play", "cast", "castOneCard"}:
        about = find.last(node.get("card") or node.get("cards")) or about  # the cards it has just exiled
        if about is None and node.get("sourceZone"):
            about = ["me"], str(node["sourceZone"]), None, False
        return about is not None and move((*about[:2], node.get("spellWhere") or about[2], about[3]), "stack")
    if kind in {"drawCards", "mill", "discardCards", "discardCard", "discardHand"}:
        whose = find.sides(node.get("player"))
        zone, to = ("library", "graveyard") if kind == "mill" else ("library", "hand")
        if kind.startswith("discard"):
            zone, to = "hand", "graveyard"
        itself = (node.get("card") or {}).get("kind") == "self"
        return move((whose, zone, node.get("where") if not itself else None, itself), to)
    if kind == "createTokens":
        for side in find.sides(node.get("controller")):
            links.add(f"{side}:battlefield", "produces", kind, i, path, amount=amount, object=links.token(node.get("token") or {}))
        return True
    if kind == "addMana":
        links.add("me:mana", "produces", kind, i, path, amount=None if node.get("mana") is None else 1)
        return True
    if kind in {"payMana", "payLife"}:
        paid = parse_cost(node.get("manaCost"))["total"] if kind == "payMana" else amount
        links.add("me:mana" if kind == "payMana" else "me:life", "consumes", kind, i, path, amount=paid)
        return True
    if kind in {"gainLife", "loseLife", "dealDamage"}:
        reached = node.get("recipient") or node.get("player") or {}
        hit = find.of(reached) if kind == "dealDamage" else None
        chosen = (find.bindings.get(str(reached.get("id"))) or ("", {}))[1].get("candidates") or {}
        if hit is not None and chosen.get("kind") not in {"players", "anyTarget"}:
            if "opponent" in hit[0]:
                links.add("opponent:battlefield", "answers", kind, i, path, amount=amount, filter=hit[2])
            return True
        for side in ["opponent"] if kind == "dealDamage" and chosen.get("kind") == "anyTarget" else find.sides(reached):
            links.add(f"{side}:life", "produces" if kind == "gainLife" else "consumes", kind, i, path, amount=amount)
        return True
    if kind in {"putCounters", "putEnteringCounters", "putCountersOnSource", "removeAllCounters"}:
        about = about or (["me"], "battlefield", None, True)
        links.add(f"me:counters:{_named(node)}", "consumes" if kind == "removeAllCounters" else "produces", kind, i, path,
                  amount=amount, **own(about))
        return True
    if kind in {"tap", "tapPermanent", "untap", "untapPermanent", "untapPermanents"}:
        if about is None and node.get("where"):
            about = ["me"], "battlefield", node["where"], False
        if about is None:
            return False
        for side in about[0]:
            if side == "me" and not (kind == "tapPermanent" and not about[3]):
                links.add("me:untapped", "produces" if kind.startswith("un") else "consumes", "untap" if kind.startswith("un") else "tap",
                          i, path, amount=amount or (1 if about[3] else None), **own(about))
            elif side == "opponent" and kind == "tapPermanent":
                links.add("opponent:battlefield", "answers", kind, i, path, filter=about[2])
        return True
    if kind == "modifyPowerToughness":
        sizes = [(node.get(key) or {}).get("value") for key in ("power", "toughness")]
        shrinks = any(isinstance(v, (int, float)) and v < 0 for v in sizes)
        if about is not None and about[3]:
            if all(isinstance(v, (int, float)) for v in sizes) or any(row["rule"] == i and row["direction"] == "reads" for row in links.rows):
                links.settled.add(path)  # its own size: how it fights, and what it counts has the row
            return True
        if about is None:
            return False
        if shrinks and any(row["hub"] == "me:battlefield" and row["arc"] == "put" and row["rule"] >= 0 for row in links.rows):
            links.settled.add(path)  # the creature it brought itself (Animate Dead's -1/-0), not an opponent's
            return True
        links.add("opponent:battlefield" if shrinks else "me:battlefield", "answers" if shrinks else "reads",
                  "shrink" if shrinks else "pump", i, path, filter=about[2])
        return True
    if kind in {"copyStackItem", "copyResolvingStackObject"}:
        links.add("me:stack", "produces", "copyStackItem", i, path, amount=amount, filter=about[2] if about else None)
        return True
    if kind == "reduceOwnGenericCastingCost" and any(row["rule"] == i and row["direction"] == "reads" for row in links.rows):
        links.settled.add(path)  # `counted`: what it counts has the row
        return True
    return False


def paragraphs(card: Mapping[str, Any]) -> tuple[int, int]:
    """How many paragraphs of rules the card has, and how many rules were compiled, with all its faces."""
    texts: Iterable[Any] = [card.get("oracleText")] if card.get("oracleText") else [f.get("oracleText") for f in card.get("faces") or []]
    lines = 0
    for text in texts:
        bare = re.sub(r"\([^()]*\)", "", str(text or ""))
        lines += sum(bool(line.strip()) and not line.lstrip().startswith(("•", "+ ")) for line in bare.split("\n"))

    def rules(body: Any) -> int:
        found = 0
        for rule in body or []:
            halves = rule.get("splitFaces") or ([rule["spell"]] if isinstance(rule.get("spell"), Mapping) and rule["spell"].get("rules") else [])
            found += sum(rules(half.get("rules")) for half in halves) if halves else rule.get("kind") != "rulesMarker"
        return found

    return lines, rules(card.get("rules"))

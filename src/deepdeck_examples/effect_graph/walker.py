"""Walk one card's canonical IR (`rules`) into effect-graph nodes and edges.

Cards move through bindings (`bind`, `chooseCards`, `chooseOrder`, the
casting declaration's `chooseTargets`, `revealFromTopUntilCount`), so the
walker carries those ids from a choice to the `moveCards` that uses it. Any IR
node it does not know is recorded as unmapped with its path.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from typing import Any

from .cast_profile import _walk, entering_options
from .game_pieces import game_piece
from .graph import GraphBuilder, other
from .quantities import LAND_FILTER

TRIGGERING_OBJECTS = frozenset({"triggeringPermanent", "triggeringObject", "observedEventObject"})
"""The IR's references to the object a trigger's event names ("that creature"); an enter
trigger may name it through the event it observes (`observedEventObject`)."""

STRUCTURAL = frozenset(
    {
        "chooseOrder", "chooseCardName", "chooseColor", "revealCards", "revealHand",
        "shuffleZone", "recordLibrarySearch", "storeDecision", "emitAbilitySignal",
        "tryPayCost", "setEnteringState", "putEnteringCounters", "grantKeyword",
        "addCardType", "attachPermanent", "bind", "chooseCards", "chooseOption",
        "replaceEntryDestination", "addSubtypeToPermanent", "modifySubtypeSet", "setColors",
        "setPrepared", "choosePlayers", "chooseNumber", "unattachPermanent",
    }
)
STATIC_NEUTRAL = frozenset(
    {
        "grantKeyword", "additionalCastingCost", "prohibitActivation",
        "attackEachCombatIfAble", "setBasePowerToughness", "addSubtype", "addCardType", "grantFlashCasting",
        "unpreventableDamage", "modifySubtypeSet", "loseKeywords", "optionalUntap", "setColor", "skipDrawStep",
        "maximumHandSize", "castAsThoughFlash", "activateAsThoughInstant", "legendRuleDoesNotApply",
        "increaseOwnCastingCost", "convertUnspentMana",
    }
)
SPELLS = {"kind": "or", "operands": [{"kind": "cardTypeContains", "value": "Instant"},
                                     {"kind": "cardTypeContains", "value": "Sorcery"}]}
REMOVAL = frozenset({"destroyPermanent", "exilePermanent", "returnToOwnersHand", "sacrificePermanents"})
COUNTERS = frozenset({"counterSpell", "counterStackObject", "counterStackObjectUnlessPays"})
COUNT_KINDS = {
    "countObjects", "countCards", "countPermanents", "countDistinctCardTypes",
    "countDistinctPermanentNames", "countCounters",
}
BASIC_TYPES = ("Plains", "Island", "Swamp", "Mountain", "Forest")
ZONES = {"hand", "library", "graveyard", "exile", "battlefield", "anyGraveyard", "outsideGame"}
KEYWORD_EDGES = frozenset({"cascade", "storm", "prowess", "flashback", "escape", "jumpStart", "retrace", "unearth",
                           "dredge", "cycling"})
"""Keywords whose rules move resources; the walker gives them an ability node and edges."""

TRIGGER_LABELS = {
    "spellAbility": "Spell",
    "activatedAbility": "Activated ability",
    "triggeredAbility": "Triggered ability",
    "staticAbility": "Static ability",
    "manaAbility": "Mana ability",
    "replacementEffect": "Replacement",
}


def _types_in(where: Any) -> set[str]:
    """Card types a filter asks for; a negated type ("nonland") is not one of them."""
    found: set[str] = set()

    def visit(value: Any) -> None:
        if isinstance(value, Mapping):
            if value.get("kind") == "not":
                return
            if value.get("kind") == "cardTypeContains":
                found.add(str(value.get("value")))
            elif value.get("kind") == "subtypeContains" and value.get("value") in BASIC_TYPES:
                found.add("Land")
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(where)
    return found


def mana_amount(effect: Mapping[str, Any]) -> dict[str, Any]:
    """How much mana an `addMana` adds: its symbols ("{R}{R}{R}" is 3, "{2}" is 2), a chosen-color
    amount, or a counted amount (Gaea's Cradle's creatures) kept as the IR's quantity."""
    mana = effect.get("mana")
    if isinstance(mana, str):
        total = 0
        for symbol in re.findall(r"\{([^}]*)\}", mana):
            total += int(symbol) if symbol.isdigit() else 1
        return {"kind": "integer", "value": max(total, 1)}
    if isinstance(mana, Mapping):
        amount = mana.get("amount")
        if isinstance(amount, int):
            return {"kind": "integer", "value": amount}
        if isinstance(amount, Mapping):
            return dict(amount)
    return {"kind": "integer", "value": 1}


def battlefield_resource(where: Any) -> str:
    types = _types_in(where)
    if types == {"Land"}:
        return "lands"
    if types == {"Creature"}:
        return "creatures"
    if types == {"Artifact"}:
        return "artifacts"
    return "permanents"


def _describe(condition: Mapping[str, Any]) -> str:
    left = condition.get("left") or {}
    right = condition.get("right") or {}
    where = left.get("where") or (left.get("zone") or {}).get("kind") or ""
    detail = ",".join(sorted(_types_in(where))) if isinstance(where, Mapping) else str(where)
    value = right.get("value", "?")
    return f"{left.get('kind', 'value')}({detail}) {condition.get('operator', '')} {value}"


class CardWalker:
    def __init__(self, builder: GraphBuilder, side: str, definition: Mapping[str, Any]) -> None:
        self.b = builder
        self.side = side
        self.definition = definition
        self.name = str(definition.get("name", ""))
        self.type_line = str(definition.get("typeLine", ""))
        self.zone = "battlefield"  # where the ability being read is activated from
        self.card = f"card:{side}:{self.name}"
        self.bindings: dict[str, dict[str, Any]] = {}
        self.options: dict[str, list[str]] = {}
        self.values: dict[str, Any] = {}
        # Values a cost binds for the whole card (a sacrificed creature's power), across its rules.
        self.card_values: dict[str, Any] = {}
        self.players: dict[str, Any] = {}
        self.event: Mapping[str, Any] = {}
        """The event of the trigger being walked: whose permanent it is, for "that creature's controller"."""
        self.either = False
        """The effect being walked is done to the player an event either may cause names (`event_controlled`)."""
        self.ability = ""
        self.index: int | None = None
        self.chooser: str | None = None
        """The player who picks the cards a `moveCards` moves, when it is not the card's
        controller (the opponent's own pick under "each player"): kept on its `moves` edges."""

    # -- helpers --------------------------------------------------------------

    def origin(self, path: str) -> dict[str, Any]:
        return {"card": self.name, "ability": self.index, "path": path}

    def sides(self, player: Any) -> list[str]:
        if not isinstance(player, Mapping):
            return [self.side]
        kind = player.get("kind")
        if kind == "boundValue" and str(player.get("id", "")) in self.players:
            return self.sides(self.players[str(player.get("id", ""))])
        if kind == "filterPlayers":
            return self.sides(player.get("players"))
        if kind in {"opponentsOf", "opponent"}:
            return [other(self.side)]
        if kind == "chosenTarget":
            # a target player: its candidates may say whose ("target opponent")
            chosen = self.bindings.get(str(player.get("id", ""))) or {}
            where = chosen.get("where") or {}
            if chosen.get("targets") == "players" and where.get("kind") == "isOpponentOf" and \
                    (where.get("player") or {}).get("kind") in {"controllerOf", "you"}:
                return [other(self.side)]
            return [self.side, other(self.side)]
        if kind == "eachPlayer":
            return [self.side, other(self.side)]
        if kind == "triggeringPlayer":
            return self.event_players()
        target = player.get("object") or {}
        if kind in {"ownerOf", "controllerOf"} and target.get("kind") in TRIGGERING_OBJECTS and \
                isinstance(self.event.get("player"), Mapping):
            # the controller of the permanent the event names ("whenever a creature an opponent
            # controls dies, that creature's controller loses 2 life"): whose the event says
            return self.sides(self.event["player"])
        if kind in {"ownerOf", "controllerOf"} and target.get("kind") == "combatCounterpart":
            # the other creature of a block ("that creature's controller"): an opponent's, when
            # the event's own combatant is this permanent (CR 509.1a: a player's creatures block
            # an opponent's attackers)
            events = (self.event.get("events") or []) if self.event.get("kind") == "oneOf" else [self.event]
            own = bool(events) and all(isinstance(e, Mapping) and e.get("lemma") == "block" and
                                       ((e.get("subject") or {}).get("object") or {}).get("kind") == "self"
                                       for e in events)
            return [other(self.side)] if own else [self.side, other(self.side)]
        if self.event_controlled(player):
            # a permanent entering under anyone's control ("whenever another creature enters,
            # ... that creature's controller"): either player, the net splits the trigger per side
            return [self.side, other(self.side)]
        if kind in {"ownerOf", "controllerOf"} and target.get("kind") in {"chosenTarget", "target"}:
            # The chosen card may belong to either player unless its candidates say otherwise.
            zone = (self.bindings.get(str(target.get("id", ""))) or {}).get("zone") or {}
            return self.sides(zone.get("player")) if zone.get("player") else [self.side, other(self.side)]
        return [self.side]

    def event_players(self) -> list[str]:
        """The player the trigger's event names ("that player"): the one who cast the spell, drew the
        card, was dealt the damage, or whose step began; both when it may be either."""
        events = (self.event.get("events") or []) if self.event.get("kind") == "oneOf" else [self.event]
        found: set[str] = set()
        for event in events:
            if not isinstance(event, Mapping):
                continue
            kind = event.get("kind")
            owner = ((event.get("subject") or {}).get("object") or {}).get("owner")
            if event.get("opponentOfSourceController"):
                found.add(other(self.side))
            elif event.get("anyPlayer"):
                found |= {self.side, other(self.side)}
            elif isinstance(event.get("player"), Mapping):
                found |= set(self.sides(event["player"]))
            elif kind in {"combatDamageToPlayer", "declaredAttacker", "permanentBecameBlocked"}:
                # the player its attack is aimed at: an opponent (CR 508.1, 509.1a)
                found.add(other(self.side))
            elif isinstance(owner, Mapping):
                found |= set(self.sides(owner))
            else:
                found.add(self.side)
        return sorted(found, key=lambda s: s != self.side) or [self.side]

    def event_controlled(self, player: Any) -> bool:
        """`player` is the controller (or owner) of the object an event under anyone's control
        names (`anyController`), or the player an event either may cause names ("whenever a player
        casts ..., that player"): either player, depending on whose event it is."""
        if isinstance(player, Mapping) and player.get("kind") == "triggeringPlayer":
            return len(self.event_players()) > 1
        return isinstance(player, Mapping) and player.get("kind") in {"ownerOf", "controllerOf"} and \
            (player.get("object") or {}).get("kind") in TRIGGERING_OBJECTS and \
            bool(self.event.get("anyController")) and not isinstance(self.event.get("player"), Mapping)

    def zone_resources(self, zone: Any, where: Any = None) -> list[str]:
        if not isinstance(zone, Mapping) or zone.get("kind") not in ZONES:
            return []
        kind = str(zone["kind"])
        if kind == "anyGraveyard":
            return [self.b.resource(s, "graveyard") for s in (self.side, other(self.side))]
        name = battlefield_resource(where) if kind == "battlefield" else "sideboard" if kind == "outsideGame" else kind
        return [self.b.resource(s, name) for s in self.sides(zone.get("player"))]

    def emit(self, kind: str, source: str, target: str, path: str, **extra: Any) -> None:
        if self.either:
            extra.setdefault("eventController", True)
        self.b.edge(kind, source, target, self.side, self.origin(path), **extra)

    def missing(self, kind: str, path: str) -> None:
        self.b.missing(self.side, self.origin(path), kind)

    def reads(self, expression: Any, path: str, target: str | None = None) -> None:
        """Count expressions read a resource: link it to the ability (or condition)."""
        if isinstance(expression, list):
            for i, item in enumerate(expression):
                self.reads(item, f"{path}[{i}]", target)
            return
        if not isinstance(expression, Mapping):
            return
        kind = expression.get("kind")
        objects = expression.get("objects") or expression
        if kind == "countCounters" and (expression.get("object") or {}).get("kind") == "self":
            # Counters on the card itself (Dark Depths' ice): the card's own counters resource.
            self.emit("reads", self.b.resource(self.side, "counters"), target or self.ability, path,
                      expression=kind, counter=expression.get("counter"))
            return
        if kind in COUNT_KINDS and objects.get("kind") in {"boundObjects", "decisionResult", "chosenTargets"}:
            return  # counts cards this ability already chose: no outside resource
        if kind in COUNT_KINDS:
            zone = objects.get("zone") or expression.get("zone")
            if kind in {"countPermanents", "countDistinctPermanentNames"} or zone is None:
                players = self.sides(expression.get("player"))
                name = battlefield_resource(expression.get("where"))
                resources = [self.b.resource(s, name) for s in players]
            else:
                resources = self.zone_resources(zone, objects.get("where"))
            for resource in resources:
                facet = "distinctNames" if kind == "countDistinctPermanentNames" else None
                self.emit("reads", resource, target or self.ability, path, facet=facet, expression=kind)
        for key, value in expression.items():
            if isinstance(value, (Mapping, list)) and key not in {"where"}:
                self.reads(value, f"{path}.{key}", target)

    # -- walk -----------------------------------------------------------------

    def run(self) -> None:
        rules = self.definition.get("rules") or []
        intrinsic = not rules and "Land" in self.type_line and any(t in self.type_line for t in BASIC_TYPES)
        self.b.node(
            self.card, "card", self.name, self.side,
            typeLine=self.type_line, noRules=not rules and not intrinsic,
        )
        if intrinsic:
            self.ability_node(-1, "manaAbility", "typeLine")
            self.emit("produces", self.ability, self.b.resource(self.side, "mana"), "typeLine (basic land type)")
        if "Creature" in self.type_line and "Token" not in self.type_line:
            power = self.definition.get("power")
            self.ability_node(-2, "resolve", "permanent")
            printed = int(str(power)) if str(power or "").isdigit() else None
            quantity = {"kind": "integer", "value": printed} if printed is not None else None
            entering = entering_options(self.definition)
            extra: dict[str, Any] = {}
            if entering and printed is not None:
                # It enters with counters (Moonshadow's six -1/-1, Slumbering Trudge's stun): the clock is
                # the creature as it enters, at its best X; the options stay on the card's profile.
                best = max(entering, key=lambda o: o["power"])
                extra = {"printedPower": quantity, "enters": {k: best[k] for k in ("counters", "tapped", "x")}}
                quantity = {"kind": "integer", "value": max(0, printed + int(best["power"]))}
            self.emit("produces", self.ability, self.b.resource(self.side, "creatures"), "typeLine (creature)",
                      power=quantity, **extra)
        for i, rule in enumerate(rules):
            if isinstance(rule, Mapping):
                self.rule(i, rule)

    def ability_node(self, index: int, kind: str, trigger: str, **extra: Any) -> None:
        self.index = index
        self.ability = f"ability:{self.side}:{self.name}:{index}"
        label = f"{self.name} · {TRIGGER_LABELS.get(kind, kind)}"
        self.b.node(self.ability, "ability", label, self.side, card=self.name, abilityType=kind, trigger=trigger, index=index,
                    **extra)
        self.b.edge("has", self.card, self.ability, self.side, self.origin(f"rules[{index}]"))

    def rule(self, i: int, rule: Mapping[str, Any]) -> None:
        kind = str(rule.get("kind", ""))
        path = f"rules[{i}]"
        if kind == "keywordAbility" and isinstance(rule.get("ability"), Mapping):
            self.keyword(i, rule["ability"], path)
            return
        if kind in {"keywordAbility", "keywordAbilityGroup", "rulesMarker"}:
            return
        if kind not in TRIGGER_LABELS:
            self.index = i
            self.missing(f"rule:{kind}", path)
            return
        self.bindings = {}
        self.zone = str(rule.get("activationZone") or "battlefield")
        self.event = (rule.get("event") or {}) if kind == "triggeredAbility" else {}
        # "When it enters untapped" (Mystic Sanctuary): the trigger needs the card to enter untapped.
        entry = ((rule.get("event") or {}).get("entryState") or {}) if kind == "triggeredAbility" else {}
        own_entry = self.event.get("kind") == "enterBattlefield" and (self.event.get("object") or {}).get("kind") == "self"
        self.ability_node(i, kind, kind, **({"entersUntapped": True} if entry.get("tapped") is False else {}),
                          **({"ownEntry": True} if own_entry else {}))
        if kind == "triggeredAbility":
            self.trigger(rule.get("event") or {}, f"{path}.event")
        condition = rule.get("condition")
        if isinstance(condition, Mapping):
            self.condition(condition, f"{path}.condition")
        for decision in (rule.get("declaration") or {}).get("decisions") or []:
            candidates = decision.get("candidates") or {}
            self.bindings[str(decision.get("id", ""))] = {
                "zone": candidates.get("zone"), "where": candidates.get("where"),
                "targets": candidates.get("kind"), "sets": candidates.get("sets"),
                "controller": candidates.get("controller"), "owner": candidates.get("owner"),
                "count": {"kind": "integer", "value": decision.get("maximum", 1)},
                "chosen": True,
            }
        for c, cost in enumerate(rule.get("costs") or []):
            self.cost(cost, f"{path}.costs[{c}]")
        for c, cost in enumerate((rule.get("declaration") or {}).get("additionalCosts") or []):
            self.additional_cost(cost, f"{path}.declaration.additionalCosts[{c}]")
        if kind == "staticAbility":
            for m, modifier in enumerate(rule.get("modifiers") or []):
                self.modifier(modifier, f"{path}.modifiers[{m}]")
            return
        key = "replacement" if kind == "replacementEffect" else "effects"
        self.effects(rule.get(key) or [], f"{path}.{key}")
        if kind == "triggeredAbility":
            self.rider(rule)

    def keyword(self, i: int, ability: Mapping[str, Any], path: str) -> None:
        """Keywords that move resources (CR 702): the keyword kind is the IR node, its rules give the
        edges. Evasion and combat keywords move nothing and stay with `cuts`/`lethal`."""
        kind = str(ability.get("kind", ""))
        res = self.b.resource
        me = self.side
        one = {"kind": "integer", "value": 1}
        path = f"{path}.ability"
        if kind not in KEYWORD_EDGES:
            return
        self.bindings = {}
        self.ability_node(i, "keywordAbility", kind, keyword=kind)
        if kind == "cascade":
            # CR 702.85: on cast, exile from the top until a cheaper nonland card, cast it free.
            self.emit("moves", res(me, "library"), res(me, "stack"), path, via=self.ability, quantity=one, free=True,
                      filter={"kind": "not", "operand": {"kind": "cardTypeContains", "value": "Land"}}, keyword=kind)
        elif kind == "storm":
            # CR 702.40: a copy for each spell cast before it this turn.
            self.emit("reads", res(me, "stack"), self.ability, path, expression="spellsCastThisTurn", keyword=kind)
            self.emit("produces", self.ability, res(me, "stack"), path, effect="copyStackItem", keyword=kind,
                      quantity={"kind": "spellsCastThisTurn"})
        elif kind == "prowess":
            # CR 702.108: +1/+1 until end of turn per noncreature spell its controller casts.
            self.emit("reads", res(me, "stack"), self.ability, path, expression="noncreatureSpellsCast", keyword=kind)
            self.emit("produces", self.ability, res(me, "creatures"), path, power=one, untilEndOfTurn=True, keyword=kind)
        elif kind in {"flashback", "escape", "jumpStart", "retrace"}:
            # Cast from the graveyard (CR 702.34 flashback, 702.138 escape).
            self.emit("moves", res(me, "graveyard"), res(me, "stack"), path, via=self.ability, quantity=one, keyword=kind)
        elif kind == "unearth":
            self.emit("moves", res(me, "graveyard"), res(me, "creatures"), path, via=self.ability, quantity=one,
                      keyword=kind)
        elif kind == "dredge":
            # CR 702.52: instead of a draw, mill N and return this card to hand.
            self.emit("moves", res(me, "library"), res(me, "graveyard"), path, via=self.ability,
                      quantity=ability.get("count") or one, keyword=kind)
            self.emit("recurs", self.ability, res(me, "graveyard"), path, to=res(me, "hand"), keyword=kind)
        elif kind == "cycling":
            # Discard it from hand, then its effects (a draw, a land search...).
            self.emit("moves", res(me, "hand"), res(me, "graveyard"), path, via=self.ability, quantity=one, keyword=kind)
            self.effects(ability.get("effects") or [], f"{path}.effects")

    def additional_cost(self, cost: Mapping[str, Any], path: str) -> None:
        """"As an additional cost, sacrifice a creature" (Life's Legacy): the creature's power is bound
        for the effects that scale on it (draw that many, deal that much)."""
        if cost.get("kind") != "sacrificePermanent":
            self.cost(cost, path)
            return
        for key in ("bindPowerAs", "bindToughnessAs"):
            if cost.get(key):
                self.card_values[str(cost[key])] = {"kind": "powerOf", "object": {"kind": "sacrificed"},
                                                    "stat": "power" if key == "bindPowerAs" else "toughness"}
        self.emit("consumes", self.b.resource(self.side, "creatures"), self.ability, path, additionalCost=True,
                  sacrifice=True)

    def scaled(self, quantity: Any) -> tuple[Any, str | None]:
        """A quantity read from a creature's power: (the quantity, which creature) or (it, None)."""
        if isinstance(quantity, Mapping) and quantity.get("kind") == "decisionResult"                 and str(quantity.get("decisionId", "")) in self.card_values:
            value = self.card_values[str(quantity.get("decisionId", ""))]
            return value, "sacrificed" if value.get("stat") == "power" else None
        return quantity, None

    def rider(self, rule: Mapping[str, Any]) -> None:
        """A drawback on the card itself: it is sacrificed or exiled when it enters or each upkeep,
        unless a cost is paid (Phyrexian Dreadnought). The card is no clock by itself then."""
        event = rule.get("event") or {}
        if event.get("kind") == "enterBattlefield" and (event.get("object") or {}).get("kind") == "self":
            when = "enters"
        elif event.get("kind") == "stepBegan" and event.get("step") == "upkeep":
            when = "upkeep"
        else:
            return
        unless: list[Any] = []

        def visit(effects: Any, paid_only: bool) -> bool:
            for effect in effects or []:
                if not isinstance(effect, Mapping):
                    continue
                kind = effect.get("kind")
                if kind == "tryPayCost":
                    unless.append(effect.get("cost"))
                if kind in {"sacrificePermanent", "exilePermanent"} and \
                        (effect.get("permanent") or {}).get("kind") == "self":
                    return True
                if kind in {"conditional", "conditionalEffect"}:
                    condition = effect.get("condition") or {}
                    unpaid = condition.get("kind") == "costWasPaid" and condition.get("value") is False
                    if visit(effect.get("then"), paid_only or unpaid):
                        return True
            return False

        if visit(rule.get("effects"), False):
            node = self.b.nodes[self.ability]
            node["rider"] = {"kind": "loseSelf", "when": when, "unless": unless[0] if unless else None}
            self.emit("consumes", self.b.resource(self.side, "creatures"), self.ability, "rider", rider=when,
                      selfLoss=True)

    def trigger(self, event: Mapping[str, Any], path: str) -> None:
        events = event.get("events") if event.get("kind") == "oneOf" else [event]
        for e, item in enumerate(events or []):
            kind = item.get("kind")
            sub = f"{path}.events[{e}]" if event.get("kind") == "oneOf" else path
            sides = self.sides(item.get("player"))
            shared = None
            if kind == "landPlayed" or (kind == "permanentEntered" and "Land" in _types_in(item.get("where"))):
                shared = ("landEnters", "A land enters")
            elif kind == "permanentEntered" and "Creature" in _types_in(item.get("where")):
                shared = ("creatureEnters", "A creature enters")
            elif kind == "spellCast":
                shared = ("spellCast", "A spell is cast")
            if kind == "eventPattern" and item.get("lemma") == "move" and item.get("to") == "graveyard":
                # "Whenever cards are put into your graveyard" (Moonshadow): the ability reads that graveyard.
                moved = (item.get("subject") or {}).get("object") or {}
                owner = moved.get("owner")
                for s in self.sides(owner) if owner else [self.side, other(self.side)]:
                    self.emit("reads", self.b.resource(s, "graveyard"), self.ability, sub, expression="cardsPutInto",
                              filter=moved.get("where"))
            if shared is not None:
                for s in sides:
                    node = self.b.node(f"event:{s}:{shared[0]}", "event", shared[1], s, event=shared[0])
                    # the event's own filter guards the trigger (Chalice: a spell whose mana value equals
                    # its counters)
                    guard = {"guard": item["where"]} if isinstance(item.get("where"), Mapping) else {}
                    self.emit("triggersOn", node, self.ability, sub, **guard)
            else:
                label = str(kind)
                if kind == "stateConditionMet" and isinstance(item.get("condition"), Mapping):
                    # A state trigger (Dark Depths with no ice counter): its condition gates the ability.
                    self.condition(item["condition"], f"{sub}.condition")
                if kind == "stepBegan":
                    label = f"step:{item.get('step', '')}"
                if kind == "enterBattlefield" and (item.get("object") or {}).get("kind") == "self":
                    label = "selfEnters"
                node = self.b.node(f"event:{self.side}:{label}:{self.name}" if label == "selfEnters" else f"event:{self.side}:{label}", "event", label, self.side, event=label)
                self.emit("triggersOn", node, self.ability, sub)

    def condition(self, condition: Mapping[str, Any], path: str) -> None:
        if condition.get("kind") != "compare":
            return
        node = self.b.node(
            f"cond:{self.side}:{self.name}:{self.index}", "condition", _describe(condition), self.side,
            card=self.name, expression=condition,
        )
        self.reads(condition, path, target=node)
        self.emit("requires", node, self.ability, path)

    def cost(self, cost: Mapping[str, Any], path: str) -> None:
        kind = cost.get("kind")
        resources = {"payLife": "life", "payMana": "mana", "sacrificePermanent": "permanents"}
        if kind == "sacrificePermanent" and (cost.get("permanent") or {}).get("kind") == "self":
            return  # the source pays for itself
        if kind in resources:
            self.emit(
                "consumes", self.b.resource(self.side, resources[str(kind)]), self.ability, path,
                manaCost=cost.get("manaCost"),
            )
        elif kind == "discardCard":
            self.emit("moves", self.b.resource(self.side, "hand"), self.b.resource(self.side, "graveyard"), path, via=self.ability)
        elif kind == "millCards":
            # Mill as a cost (CR 701.13): the top cards of your library go to your graveyard.
            self.emit("moves", self.b.resource(self.side, "library"), self.b.resource(self.side, "graveyard"), path,
                      via=self.ability, quantity=cost.get("count"))
        elif kind == "tapPermanentsWithTotalPower":
            self.emit("reads", self.b.resource(self.side, "creatures"), self.ability, path)
        elif kind == "payLoyalty":
            # A planeswalker ability: a minus spends loyalty, a plus adds it.
            amount = int((cost.get("amount") or {}).get("value", 0) or 0)
            edge, ends = (("produces", (self.ability, self.b.resource(self.side, "counters"))) if amount > 0
                          else ("consumes", (self.b.resource(self.side, "counters"), self.ability)))
            self.emit(edge, ends[0], ends[1], path, counter="loyalty", selfTarget=True,
                      quantity={"kind": "integer", "value": abs(amount)})
        elif kind == "conditional":
            # An optional extra cost (buyback, kicker paid as a mode): its costs, as an option.
            for c, inner in enumerate(cost.get("then") or []):
                if isinstance(inner, Mapping):
                    self.cost(inner, f"{path}.then[{c}]")
        elif kind == "returnPermanentToOwnersHand":
            # Bounce one of yours as a cost (Deprive, the karoo lands).
            chosen = self.bindings.get(str((cost.get("permanent") or {}).get("id", "")), {})
            origin = battlefield_resource(chosen.get("where"))
            self.emit("moves", self.b.resource(self.side, origin), self.b.resource(self.side, "hand"), path,
                      via=self.ability, quantity={"kind": "integer", "value": 1})
        elif kind == "exileObject":
            chosen = self.bindings.get(str((cost.get("object") or {}).get("id", "")).split(":")[0]) or \
                self.bindings.get(str((cost.get("object") or {}).get("id", "")), {})
            origins = self.zone_resources(chosen.get("zone")) if chosen.get("zone") else []
            if not origins:
                self.missing("cost:exileObject", path)
            for origin in origins:
                self.emit("moves", origin, self.b.resource(self.side, "exile"), path, via=self.ability,
                          quantity={"kind": "integer", "value": 1})
        elif kind in {"removeCounters", "payPlayerCounters"}:
            self.emit("consumes", self.b.resource(self.side, "counters"), self.ability, path,
                      quantity=cost.get("count"), counter=cost.get("counter"))
        elif kind == "exileCard":
            zone = cost.get("zone") or (cost.get("cards") or {}).get("zone") or {"kind": "hand"}
            for origin in self.zone_resources(zone if isinstance(zone, Mapping) else {"kind": str(zone)}):
                self.emit("moves", origin, self.b.resource(self.side, "exile"), path, via=self.ability,
                          quantity=cost.get("count"))
        elif kind == "chosenObjectsCost" and cost.get("action") == "tap":
            # Tap X untapped creatures (convoke-like): reads the board.
            self.emit("reads", self.b.resource(self.side, "creatures"), self.ability, path)
        elif kind == "discardHand":
            # Discard the whole hand as a cost (Lion's Eye Diamond).
            self.emit("moves", self.b.resource(self.side, "hand"), self.b.resource(self.side, "graveyard"), path,
                      via=self.ability, quantity={"kind": "all", "of": "hand"})
        elif kind not in {"tap", "exileSource", "revealCard"}:
            self.missing(f"cost:{kind}", path)

    def modifier(self, modifier: Mapping[str, Any], path: str) -> None:
        kind = str(modifier.get("kind", ""))
        if kind == "noMaximumHandSize":
            perm = self.b.node(f"perm:{self.side}:noMaximumHandSize", "permission", "No maximum hand size", self.side)
            self.emit("enables", self.ability, perm, path)
            self.emit("affects", perm, f"rule:{self.side}:handSizeCap", path)
        elif kind == "castingPermission":
            free = bool(modifier.get("withoutPayingManaCost"))
            key = "withoutPayingManaCost" if free else "castingPermission"
            label = "cast for free" if free else "casting permission"
            for s in self.sides(modifier.get("players")):
                # Only this permission is a cast route (`routes.cheat_routes`): `casts` marks it.
                perm = self.b.node(
                    f"perm:{s}:{key}:{self.name}", "permission", f"{self.name}: {label}", s,
                    filter=modifier.get("where"), casts=True, free=free,
                )
                self.emit("enables", self.ability, perm, path)
                self.emit("affects", perm, self.b.resource(s, "mana"), path)
        elif kind in {"reduceCastingCost", "reduceOwnGenericCastingCost"}:
            # Generic mana off each matching spell (Ruby Medallion): mana per spell, not a pool.
            self.emit("produces", self.ability, self.b.resource(self.side, "mana"), path, quantity=modifier.get("amount"),
                      costReduction=True, filter=modifier.get("where"), own=kind == "reduceOwnGenericCastingCost" or None)
        elif kind == "modifyPowerToughness":
            self.emit("produces", self.ability, self.b.resource(self.side, "creatures"), path, power=modifier.get("power"))
        elif kind == "additionalLandPlay":
            self.land_plays(modifier.get("count"), path, per_turn=True)
        elif kind == "playLandsFromGraveyard":
            # The land drop may come from the graveyard (Mole Man, Crucible of Worlds).
            perm = self.b.node(f"perm:{self.side}:playLandsFromGraveyard", "permission",
                               "Play lands from the graveyard", self.side)
            self.emit("enables", self.ability, perm, path)
            self.emit("moves", self.b.resource(self.side, "graveyard"), self.b.resource(self.side, "lands"), path,
                      via=self.ability, filter=LAND_FILTER, quantity={"kind": "integer", "value": 1}, landDrop=True)
        elif kind == "cantBeCountered":
            self.protection("cantBeCountered", modifier.get("where") or {"kind": "self"}, path)
        elif kind in {"prohibitEnterBattlefieldFromZones", "prohibitCastFromZones"}:
            # A hoser: nothing enters or is cast from these zones (Grafdigger's Cage).
            for zone in modifier.get("zones") or []:
                if zone in ZONES:
                    self.emit("targets", self.ability, self.b.resource(other(self.side), str(zone)), path,
                              effect=kind, filter=modifier.get("where"))
        elif kind == "suppressTriggerCreation" and (modifier.get("causedBy") or {}).get("kind") == "enterBattlefield":
            # "Creatures entering don't cause abilities to trigger" (Torpor Orb): it stops enter
            # triggers on both sides, a drawback rider of the side's own creatures included.
            where = ((modifier.get("causedBy") or {}).get("object") or {}).get("where")
            for s in (self.side, other(self.side)):
                perm = self.b.node(f"perm:{s}:stopsEnterTriggers", "permission",
                                   "Entering triggers nothing", s, stops="enterTriggers", filter=where)
                self.emit("enables", self.ability, perm, path, stops="enterTriggers")
            self.emit("targets", self.ability, self.b.resource(other(self.side), "permanents"), path, effect=kind)
        elif kind in {"suppressTriggerCreation", "prohibitCast", "castLimitPerTurn", "permanentsEnterTapped"}:
            # Hosers on the opponent: their triggers (Torpor Orb), their spells, their lands.
            resource = {"suppressTriggerCreation": "permanents", "permanentsEnterTapped": "lands"}.get(kind, "stack")
            self.emit("targets", self.ability, self.b.resource(other(self.side), resource), path, effect=kind)
        elif kind in {"grantTriggeredAbility", "grantActivatedAbility"}:
            objects = modifier.get("objects") or {}
            resource = battlefield_resource(objects.get("where"))
            for s in self.sides(objects.get("controller") or {"kind": "eachPlayer"}):
                self.emit("affects", self.ability, self.b.resource(s, resource), path, effect=kind)
        elif kind == "grantWard":
            self.protection("ward", (modifier.get("objects") or {}).get("where"), path, target="creatures")
        elif kind == "replaceGraveyardDestination":
            # Cards bound for these graveyards are exiled instead (Leyline of the Void, Rest in Peace):
            # a hoser on the opponent's graveyard, a drawback on one's own.
            for s in self.sides(modifier.get("graveyardOwners") or {"kind": "eachPlayer"}):
                edge = "targets" if s != self.side else "affects"
                self.emit(edge, self.ability, self.b.resource(s, "graveyard"), path, effect=kind,
                          filter=modifier.get("where"), destination=(modifier.get("to") or {}).get("kind"))
        elif kind == "setLandSubtype":
            # Lands become a basic type and lose their abilities (Blood Moon): the matching lands
            # of both sides now tap for one colour only.
            where = (modifier.get("objects") or {}).get("where")
            self.emit("targets", self.ability, self.b.resource(other(self.side), "lands"), path, effect=kind,
                      filter=where, subtype=modifier.get("subtype"))
            self.emit("affects", self.ability, self.b.resource(self.side, "lands"), path, effect=kind,
                      filter=where, subtype=modifier.get("subtype"))
        elif kind == "replaceLandManaType":
            # Lands tapped for mana make another one (Damping Sphere): whoever taps them.
            for s in (other(self.side), self.side):
                self.emit("targets" if s != self.side else "affects", self.ability, self.b.resource(s, "lands"), path, effect=kind,
                          filter=(modifier.get("objects") or {}).get("where"))
        elif kind in {"prohibitPlayerAction", "prohibitDraw"}:
            # A player may not do something (gain life, draw extra): a hoser on what it names.
            resource = {"gainLife": "life", "draw": "hand", "search": "library"}.get(
                str(modifier.get("action", "draw" if kind == "prohibitDraw" else "")), "permanents")
            for s in self.sides(modifier.get("players") or {"kind": "eachPlayer"}):
                self.emit("targets" if s != self.side else "affects", self.ability, self.b.resource(s, resource),
                          path, effect=kind, action=modifier.get("action"))
        elif kind == "doesNotUntap":
            # Matching permanents skip their untap (Choke on Islands).
            where = (modifier.get("objects") or {}).get("where")
            self.emit("targets", self.ability, self.b.resource(other(self.side), battlefield_resource(where)),
                      path, effect=kind, filter=where)
        elif kind == "replaceDraw":
            # An opponent's extra draws become something else (Hullbreacher): a hoser on their hand,
            # and the replacement's effects for its controller.
            for s in self.sides(modifier.get("player")):
                self.emit("targets", self.ability, self.b.resource(s, "hand"), path, effect=kind,
                          exceptFirstInDrawStep=modifier.get("exceptFirstInDrawStep"))
            self.effects(modifier.get("effects") or [], f"{path}.effects")
        elif kind == "minimumCastingMana":
            # A floor on what spells cost (Trinisphere): a tax on cheap spells, whoever casts them.
            for s in self.sides(modifier.get("players") or {"kind": "eachPlayer"}):
                edge = "targets" if s != self.side else "affects"
                self.emit(edge, self.ability, self.b.resource(s, "stack"), path, effect=kind,
                          amount=modifier.get("amount"), filter=modifier.get("where"))
        elif kind in {"loseAllAbilities", "setCardTypes"} and (modifier.get("objects") or {}).get("kind") != "self":
            # Every matching permanent is blanked (Dress Down) or turned into another type (Amphibian
            # Downpour): a hoser on the opponent's matching permanents, a cost on mine.
            where = (modifier.get("objects") or {}).get("where")
            self.emit("targets", self.ability, self.b.resource(other(self.side), battlefield_resource(where)), path,
                      effect=kind, filter=where)
            self.emit("affects", self.ability, self.b.resource(self.side, battlefield_resource(where)), path,
                      effect=kind, filter=where)
        elif kind == "setCardTypes":
            # The card itself becomes a creature (Kaito on my turn): a body of its printed power.
            if "Creature" in (modifier.get("cardTypes") or []):
                self.emit("produces", self.ability, self.b.resource(self.side, "creatures"), path, effect=kind,
                          power=self.definition.get("power"))
        elif kind in {"playerHexproof", "cardsCantBeTargeted"}:
            # Players (Leyline of Sanctity) or my graveyard cards (Dennick) can't be targeted.
            target = "life" if kind == "playerHexproof" else "graveyard"
            self.emit("protects", self.ability, self.b.resource(self.side, target), path, protection=kind)
        elif kind in {"attackTax", "cantAttackSourceController"}:
            # Creatures can't attack me, or only for a tax (Elephant Grass, Ghostly Prison).
            self.emit("protects", self.ability, self.b.resource(self.side, "life"), path, protection=kind)
        elif kind in {"lookAtTopLibrary", "revealLibraryTop"}:
            self.emit("reads", self.b.resource(self.side, "library"), self.ability, path, expression=kind)
        elif kind == "playCardsFromTopLibrary":
            # Play the top card (Mystic Forge, Future Sight): the library is a second hand.
            self.emit("moves", self.b.resource(self.side, "library"), self.b.resource(self.side, "stack"), path,
                      via=self.ability, filter=modifier.get("where"), quantity={"kind": "integer", "value": 1})
        elif kind in {"castOnlyAtSorceryTiming", "drawLimitPerTurn", "prohibitUncastBattlefieldEntry",
                      "modifyActivationCost"}:
            # A hoser on the opponent: no instant-speed spells (Teferi), one draw a turn (Narset), no
            # creatures put onto the battlefield without casting (Containment Priest), taxed abilities.
            resource = {"castOnlyAtSorceryTiming": "stack", "drawLimitPerTurn": "hand",
                        "prohibitUncastBattlefieldEntry": "creatures"}.get(kind, "permanents")
            self.emit("targets", self.ability, self.b.resource(other(self.side), resource), path,
                      effect=kind, filter=modifier.get("where"))
        elif kind == "increaseDrawReplacementCount":
            self.emit("produces", self.ability, self.b.resource(self.side, "hand"), path, effect=kind,
                      quantity={"kind": "integer", "value": int(modifier.get("amount") or 1)})
        elif kind == "untapLimitPerUntapStep":
            # Players untap only so many lands (Winter Moon): a hoser on the opponent's lands.
            self.emit("targets", self.ability, self.b.resource(other(self.side), "lands"), path, effect=kind)
        elif kind == "replaceEventQuantity" and (modifier.get("event") or {}).get("kind") == "tokenCreation":
            # More of the tokens made for a player (Anointed Procession): no resource of its own, a
            # change to what every token maker of theirs gives.
            for s in self.sides((modifier.get("event") or {}).get("player")):
                self.emit("affects", self.ability, self.b.resource(s, "creatures"), path, effect=kind,
                          quantity=modifier.get("quantity"))
        elif kind == "setPower":
            # A power counted from the board (Super-Adaptoid): the body it gives while it is there.
            self.emit("affects", self.ability, self.b.resource(self.side, "creatures"), path, effect=kind,
                      power=modifier.get("power"))
        elif kind not in STATIC_NEUTRAL:
            self.missing(f"modifier:{kind}", path)

    def land_plays(self, count: Any, path: str, *, per_turn: bool) -> None:
        """Extra land drops (Exploration each turn, Summer Bloom this turn): the landDrops resource."""
        quantity = count if isinstance(count, Mapping) else {"kind": "integer", "value": int(count or 1)}
        perm = self.b.node(f"perm:{self.side}:additionalLandPlay", "permission", "Extra land drops", self.side)
        self.emit("enables", self.ability, perm, path)
        self.emit("affects", perm, f"rule:{self.side}:landDrop", path)
        self.emit("produces", self.ability, self.b.resource(self.side, "landDrops"), path, quantity=quantity,
                  perTurn=per_turn)

    def protection(self, kind: str, where: Any, path: str, *, target: str = "stack") -> None:
        """A permission that keeps the side's spells or permanents from the opponent's answers."""
        labels = {"cantBeCountered": "Can't be countered", "ward": "Protection (ward)"}
        perm = self.b.node(f"perm:{self.side}:{kind}:{self.name}", "permission", f"{self.name}: {labels[kind]}",
                           self.side, protection=kind, filter=where)
        self.emit("enables", self.ability, perm, path)
        self.emit("protects", perm, self.b.resource(self.side, target), path, protection=kind, filter=where)

    def effects(self, effects: Iterable[Any], path: str, *, optional: bool = False) -> None:
        for e, effect in enumerate(effects):
            if isinstance(effect, Mapping):
                self.effect(effect, f"{path}[{e}]", optional)

    def performed(self, effect: Mapping[str, Any]) -> Mapping[str, Any]:
        """An effect another player performs ("any number of target players each discard a card",
        "each opponent mills two cards": the `performer` a `forEachPlayer` binds): its "you" is
        that player. Chosen target players are read as the opponents: a controller who would also
        aim at itself is left out (an under-approximation of its choices)."""
        performer = effect.get("performer") or {}
        each = self.players.get(str(performer.get("id", ""))) if performer.get("kind") == "boundValue" else None
        if each is None or effect.get("kind") not in {"discardCards", "mill", "loseLife", "drawCards"}:
            return effect
        if each.get("kind") == "chosenTargets":
            each = {"kind": "opponentsOf", "player": {"kind": "controllerOf", "object": {"kind": "self"}}}
            return {**{key: value for key, value in effect.items() if key != "performer"}, "player": each}
        return effect if effect.get("kind") == "loseLife" else {**effect, "player": performer}

    def effect(self, effect: Mapping[str, Any], path: str, optional: bool) -> None:
        outer = self.either
        self.either = any((effect.get(who) or {}).get("kind") == "triggeringPlayer" and self.event_controlled(effect[who])
                          for who in ("player", "recipient", "performer") if isinstance(effect.get(who), Mapping))
        try:
            self._effect(effect, path, optional)
        finally:
            self.either = outer

    def _effect(self, effect: Mapping[str, Any], path: str, optional: bool) -> None:  # noqa: C901
        effect = self.performed(effect)
        kind = str(effect.get("kind", ""))
        res = self.b.resource
        me = self.side
        opt = True if optional else None
        if kind in {"optionalAction", "optionalEffects"}:
            key = "actions" if "actions" in effect else "effects"
            self.effects(effect.get(key) or [], f"{path}.{key}", optional=True)
            if isinstance(effect.get("action"), Mapping):
                # One optional action ("you may mill X"): walked like the list form.
                self.effect(effect["action"], f"{path}.action", True)
            self.effects(effect.get("onPerformed") or [], f"{path}.onPerformed", optional=True)
        elif kind == "repeatableProcess":
            # done once at least; whether it is done again (`repeatProcess`) is not read
            self.effects(effect.get("effects") or [], f"{path}.effects", optional=optional)
        elif kind == "conditional":
            if isinstance(effect.get("condition"), Mapping):
                self.condition(effect["condition"], f"{path}.condition")
            self.effects(effect.get("then") or [], f"{path}.then", optional=optional)
            self.effects(effect.get("else") or [], f"{path}.else", optional=optional)
        elif kind == "simultaneous":
            self.effects(effect.get("effects") or [], f"{path}.effects", optional=optional)
        elif kind == "chooseOneEffect":
            # Modal: each option may be the one chosen (Pestermite: tap or untap).
            named: dict[str, list[dict[str, Any]]] = {}
            for o, option in enumerate(effect.get("options") or []):
                if isinstance(option, Mapping):
                    self.effects(option.get("effects") or [], f"{path}.options[{o}].effects", optional=True)
                    for inner in option.get("effects") or []:
                        bound = self.bindings.get(str(inner.get("id"))) if isinstance(inner, Mapping) and \
                            inner.get("kind") == "chooseCards" else None
                        if bound and bound.get("zone"):
                            named.setdefault(str(inner["id"]), []).append(bound)
            for name, ways in named.items():
                if len(ways) > 1:
                    # "from outside the game or in exile" (Karn): one choice, each option its own zone
                    wheres = [w["where"] for w in ways if w.get("where")]
                    self.bindings[name] = {
                        **ways[0], "zones": [{"zone": w["zone"], "where": w.get("where")} for w in ways],
                        "where": {"kind": "or", "operands": wheres} if len(wheres) == len(ways) else None}
        elif kind == "forEachPlayer":
            self.players[str(effect.get("bind", ""))] = effect.get("players")
            self.effects(effect.get("effects") or [], f"{path}.effects", optional=optional)
            self.each_player_picks(effect, path, optional)
        elif kind == "drawCards":
            count, power_of = self.scaled(effect.get("count"))
            for s in self.sides(effect.get("player")):
                kind_edge = "produces" if s == me else "targets"
                self.emit("consumes", res(s, "library"), self.ability, path, quantity=count)
                self.emit(kind_edge, self.ability, res(s, "hand"), path, quantity=count, optional=opt, powerOf=power_of)
        elif kind == "revealFromTopUntilCount":
            self.bindings[str(effect.get("bind", ""))] = {
                "reveal": {"kind": "revealUntil", "count": int((effect.get("count") or {}).get("value", 1)), "stop": effect.get("where")},
                "zone": effect.get("zone"),
            }
        elif kind == "bind":
            value = effect.get("value") or {}
            if value.get("kind") == "libraryTopCards":
                # Look at / reveal the top N (Mulch, Winding Way): what is taken depends on the library.
                self.bindings[str(effect.get("id", ""))] = {
                    "zone": value.get("zone"), "count": value.get("count"), "look": value.get("count"),
                }
                self.emit("reads", res(me, "library"), self.ability, path, expression="libraryTopCards",
                          quantity=value.get("count"))
            elif value.get("kind") == "powerOf":
                self.values[str(effect.get("id", ""))] = value
            elif value.get("kind") in {"controllerOf", "ownerOf"} and (value.get("object") or {}).get("kind") == "chosenTarget":
                self.players[str(effect.get("id", ""))] = value  # ("its controller", named before it leaves)
            else:
                bound = self.bound(value)
                if bound is not None:
                    self.bindings[str(effect.get("id", ""))] = bound
        elif kind == "chooseOption":
            self.options[str(effect.get("id", ""))] = [str(o) for o in effect.get("options") or []]
        elif kind == "choosePermanents":
            candidates = effect.get("candidates") or {}
            self.bindings[str(effect.get("id", ""))] = {
                "zone": {"kind": "battlefield", "player": candidates.get("controller")},
                "where": candidates.get("where"), "count": effect.get("maximum"), "chosen": True,
            }
        elif kind in {"conditionalEffect"}:
            self.effects(effect.get("then") or [], f"{path}.then", optional=optional)
            self.effects(effect.get("else") or [], f"{path}.else", optional=optional)
        elif kind in {"forEachObject", "installDelayedStepTrigger", "installDelayedZoneChangeTrigger"}:
            self.effects(effect.get("effects") or [], f"{path}.effects", optional=optional)
        elif kind == "installCreatedTrigger":
            # A triggered ability the effect creates for a while (CR 603.7): its effects are walked
            # under its own event, which names the card or permanent they act on.
            outer = self.event
            self.event = effect.get("event") or {}
            try:
                self.effects(effect.get("effects") or [], f"{path}.effects", optional=optional)
            finally:
                self.event = outer
        elif kind == "optionalPayCostPerformEffects":
            if isinstance(effect.get("cost"), Mapping):
                self.cost(effect["cost"], f"{path}.cost")
            self.effects(effect.get("effects") or [], f"{path}.effects", optional=True)
        elif kind == "performAction":
            # "Do X. If you do, Y" (Dark Depths: sacrifice it, then create Marit Lage).
            if isinstance(effect.get("action"), Mapping):
                self.effect(effect["action"], f"{path}.action", optional)
            self.effects(effect.get("onPerformed") or [], f"{path}.onPerformed", optional=optional)
        elif kind == "grantAdditionalLandPlays":
            self.land_plays(effect.get("count"), path, per_turn=False)
        elif kind == "addPlayerCounters":
            # A player's counters (poison: Vraska's Fall) go to that player, often the opponent.
            count = effect.get("count")
            for s in self.sides(effect.get("player")):
                self.emit("produces", self.ability, res(s, "counters"), path, counter=effect.get("counter"),
                          quantity=count if isinstance(count, Mapping) else {"kind": "integer", "value": int(count or 1)})
        elif kind in {"removeCounters", "proliferate"}:
            edge = "consumes" if kind == "removeCounters" else "produces"
            ends = (res(me, "counters"), self.ability) if edge == "consumes" else (self.ability, res(me, "counters"))
            count = effect.get("count")
            own = (effect.get("permanent") or {}).get("kind") == "self" or None
            self.emit(edge, ends[0], ends[1], path, counter=effect.get("counter"), selfTarget=own,
                      quantity=count if isinstance(count, Mapping) else {"kind": "integer", "value": int(count or 1)})
        elif kind in {"becomeCopyOfPermanent", "copyEnteringPermanent"}:
            # A permanent that becomes a copy does not enter: entering replacements (counters) skip it.
            entering = kind == "copyEnteringPermanent"
            where = None if entering else (self.bindings.get(str((effect.get("copy") or {}).get("id", ""))) or {}).get("where")
            for rule in self.definition.get("rules") or []:
                for decision in (rule.get("decisions") or []) if isinstance(rule, Mapping) else []:
                    if decision.get("id") == effect.get("decisionId"):
                        where = decision.get("where")
            self.emit("copies", self.ability, res(me, battlefield_resource(where)), path, entering=entering, filter=where)
        elif kind in {"untapPermanent", "untapPermanents"}:
            self.emit("produces", self.ability, res(me, "mana"), path, effect=kind)
        elif kind == "tapPermanent":
            self.emit("targets", self.ability, res(other(me), "permanents"), path, effect=kind)
        elif kind == "becomeCreature":
            self.emit("produces", self.ability, res(me, "creatures"), path, power=effect.get("basePower"))
        elif kind in {"copyStackItem", "copyResolvingStackObject"}:
            self.emit("produces", self.ability, res(me, "stack"), path, effect=kind)
        elif kind == "transformPermanent":
            # The permanent turns into its other face (Delver of Secrets): the back face's stats are
            # not in the IR, so only the change is recorded.
            own = (effect.get("object") or {}).get("kind") == "self" or None
            self.emit("affects", self.ability, res(me, battlefield_resource(None)), path, effect=kind, selfTarget=own)
        elif kind == "setBasePowerToughness":
            # A land or artifact that becomes a creature (Mutavault): a body of that power.
            self.emit("produces", self.ability, res(me, "creatures"), path, power=effect.get("power"),
                      untilEndOfTurn=bool(effect.get("duration")) or None, effect=kind)
        elif kind == "winGame":
            for s in self.sides(effect.get("player")):
                self.emit("produces", self.ability, res(s, "win"), path, effect=kind)
        elif kind == "grantExtraTurn":
            for s in self.sides(effect.get("player")):
                self.emit("produces", self.ability, res(s, "turns"), path, effect=kind)
        elif kind == "dealDividedDamage":
            # Damage split among targets (Fury): the targets' kinds from the declaration.
            target = self.bindings.get(str(effect.get("targetsDecisionId", "")), {})
            name = battlefield_resource(target.get("where")) if target.get("targets") == "permanents" else "creatures"
            self.emit("targets", self.ability, res(other(me), name), path, effect="dealDamage",
                      filter=target.get("where"), divided=True)
        elif kind in {"putPermanentOnOwnerLibrary", "installLoseAllAbilities"}:
            # Tuck (Vanish from Sight) or blank (Merfolk Trickster) a permanent.
            target = self.bindings.get(str((effect.get("permanent") or effect.get("object") or {}).get("id", "")), {})
            self.emit("targets", self.ability, res(other(me), battlefield_resource(target.get("where"))), path,
                      effect=kind, filter=target.get("where"), temporary=bool(effect.get("duration")) or None)
        elif kind == "gainControlPermanent":
            # Steal a permanent (Zealous Conscripts, Threaten): it leaves the opponent's board,
            # for this turn only when the effect has a duration.
            target = self.bindings.get(str((effect.get("permanent") or {}).get("id", "")), {})
            name = battlefield_resource(target.get("where"))
            self.emit("targets", self.ability, res(other(me), name), path, effect=kind,
                      filter=target.get("where"), temporary=bool(effect.get("duration")) or None)
        elif kind == "discardEntryChoices":
            # "As this enters, discard any number of <filter> cards" (Indominus Rex)
            self.emit("moves", res(me, "hand"), res(me, "graveyard"), path, via=self.ability,
                      quantity={"kind": "decisionResult", "decisionId": effect.get("decisionId")}, optional=True)
        elif kind == "grantPermission" and (effect.get("action") or {}).get("kind") == "cast":
            # Cast a chosen card from where it is (Emry: an artifact card from the graveyard).
            source = self.bound((effect.get("action") or {}).get("card") or {}) or {}
            origins = self.zone_resources(source.get("zone"), source.get("where")) if source.get("zone") else []
            if (source.get("zone") or {}).get("kind") == "exile" and \
                    (effect.get("player") or {}).get("kind") == "ownerOf":
                # The owner of the permanent just exiled may cast it again (Airbender Ascension).
                for s in (other(me), me):
                    self.emit("affects", self.ability, res(s, battlefield_resource(source.get("where"))), path,
                              effect="castFromExile", filter=source.get("where"))
                origins = []
            elif not origins:
                self.missing("grantPermission:cast", path)
            for origin in origins:
                self.emit("moves", origin, res(me, "stack"), path, via=self.ability,
                          quantity={"kind": "integer", "value": 1}, filter=source.get("where"), optional=opt)
        elif kind == "castAnyNumber":
            zone = {"kind": str(effect.get("sourceZone") or "hand"), "player": effect.get("player")}
            for origin in self.zone_resources(zone, effect.get("where")):
                self.emit("moves", origin, res(me, "stack"), path, via=self.ability, quantity=effect.get("maximum"), filter=effect.get("spellWhere"),
                          free=bool(effect.get("withoutPayingManaCost")) or None, optional=opt)
        elif kind == "installOneShotModifier":
            applied = effect.get("apply")
            applies = applied if isinstance(applied, list) else [applied]
            modifier = next((a.get("modifier") or {} for a in applies if isinstance(a, Mapping)), {})
            if modifier.get("kind") == "cantBeCountered":
                self.protection("cantBeCountered", (effect.get("match") or {}).get("where") or SPELLS, path)
            else:
                self.missing(f"installOneShotModifier:{modifier.get('kind')}", path)
        elif kind == "installTemporaryStaticModifiers":
            for m, modifier in enumerate(effect.get("modifiers") or []):
                self.modifier(modifier, f"{path}.modifiers[{m}]")
        elif kind == "preventDamage":
            self.emit("protects", self.ability, res(me, "life"), path, protection=kind)
        elif kind == "createReflexiveTrigger":
            ability = effect.get("ability") or {}
            self.effects(ability.get("effects") or [], f"{path}.ability.effects", optional=optional)
        elif kind == "moveTriggeringCard" and effect.get("to") == "battlefield":
            self.emit("produces", self.ability, res(me, "permanents"), path, effect=kind, optional=opt)
        elif kind == "grantPermission" and (effect.get("action") or {}).get("kind") == "play":
            # Play the cards looked at (impulse draw): the bound cards of the library become playable.
            looked = self.bound((effect.get("action") or {}).get("card") or {}) or {}
            count = looked.get("count")
            amount = count if isinstance(count, Mapping) and count.get("kind") == "integer" else {"kind": "integer", "value": 1}
            self.emit("consumes", res(me, "library"), self.ability, path, quantity=amount)
            self.emit("produces", self.ability, res(me, "hand"), path, quantity=amount, impulse=True, optional=opt)
        elif kind == "grantAbility":
            pass  # a granted keyword or ability changes no resource
        elif kind == "chooseCards":
            source = self.bound(effect.get("from") or effect.get("candidates") or {}) or {}
            count = effect.get("count") or effect.get("maximum") or source.get("count")
            if isinstance(count, int):
                count = {"kind": "integer", "value": count}
            raw = effect.get("from") or effect.get("candidates") or {}
            # Picking any matching card of a zone (a search, a hand choice) versus
            # picking among cards already looked at (surveil, Brainstorm).
            chosen = True if raw.get("kind") in {"cards", "cardsInZone"} else source.get("chosen")
            binding = {**source, "count": count, "chosen": chosen}
            if "look" in source:
                # Picking among the cards looked at (Malevolent Rumble: a permanent card).
                binding.update(take=effect.get("where") or {"kind": "any"}, takeCount=count)
            self.bindings[str(effect.get("id", ""))] = binding
        elif kind == "chooseOrder":
            bound = self.bound(effect.get("objects") or {})
            if bound is not None:
                self.bindings[str(effect.get("id", ""))] = bound
        elif kind == "lookAtTopCards":
            self.bindings[str(effect.get("bind", ""))] = {"zone": effect.get("zone"), "count": effect.get("count")}
            self.emit("reads", res(me, "library"), self.ability, path, expression="lookAtTopCards", quantity=effect.get("count"))
        elif kind == "moveCards":
            self.move(effect, path, opt)
        elif kind == "discardHand":
            for s in self.sides(effect.get("player")):
                self.emit("moves", res(s, "hand"), res(s, "graveyard"), path, via=self.ability, quantity={"kind": "all", "of": "hand"}, optional=opt)
        elif kind == "discardCards":
            for s in self.sides(effect.get("player")):
                edge = "moves" if s == me else "targets"
                if edge == "moves":
                    self.emit("moves", res(s, "hand"), res(s, "graveyard"), path, via=self.ability, quantity=effect.get("count"))
                else:
                    self.emit("targets", self.ability, res(s, "hand"), path, quantity=effect.get("count"),
                              effect="discardCards")
        elif kind == "createTokens":
            token = effect.get("token") or {}
            types = token.get("types") or []
            if token.get("kind") == "namedToken":
                # a predefined token (Clue, Treasure, ...): its types are the Engine's definition's
                piece = game_piece(str(token.get("name") or "")) or {}
                types = [t for t in ("Creature", "Artifact") if t in str(piece.get("typeLine") or "")]
            name = "creatures" if "Creature" in types else "artifacts" if "Artifact" in types else "permanents"
            for s in self.sides(effect.get("controller")):
                self.emit("produces", self.ability, res(s, name), path, quantity=effect.get("quantity"), power=token.get("power"), token=True, optional=opt,
                          tokenName=token.get("name"))
        elif kind == "addMana":
            self.emit("produces", self.ability, res(me, "mana"), path, quantity=mana_amount(effect))
            restriction = effect.get("spendRestriction") or {}
            if restriction.get("cantBeCountered"):
                # Mana that makes the spell it pays for uncounterable (Boseiju, Who Shelters All).
                self.protection("cantBeCountered", restriction.get("cantBeCounteredSpells"), path)
        elif kind == "dealDamage":
            self.damage(effect, path)
        elif kind == "sacrificePermanents" and (effect.get("player") or {}).get("kind") == "controllerOf" \
                and ((effect.get("player") or {}).get("object") or {}).get("kind") == "self":
            # Its controller sacrifices its own permanents (Voice of Victory's tokens at the end step).
            own = self.bound(effect.get("objects") or {}) or {}
            self.emit("consumes", res(me, battlefield_resource(own.get("where"))), self.ability, path, effect=kind,
                      temporary=True if (effect.get("objects") or {}).get("kind") == "boundObjects" else None)
        elif kind in REMOVAL:
            aimed = effect.get("permanent") or effect.get("object") or {}
            chosen_target = (self.bound(aimed) if aimed.get("kind") == "decisionResult" else None) or \
                self.bindings.get(str(aimed.get("id", "")), {})
            name = battlefield_resource(chosen_target.get("where"))
            if effect.get("bind") and kind == "exilePermanent":
                # The exiled permanent may come back (a blink: Eldrazi Confluence, Ephemerate).
                self.bindings[str(effect["bind"])] = {"zone": {"kind": "exile"}, "where": chosen_target.get("where"),
                                                      "count": {"kind": "integer", "value": 1}}
            owners = ((chosen_target.get("zone") or {}).get("player") if chosen_target.get("chosen") else None)
            for s in self.sides(owners) if owners else (other(me), me) if chosen_target else (other(me),):
                self.emit("targets", self.ability, res(s, name), path, effect=kind, filter=chosen_target.get("where"))
        elif kind in COUNTERS:
            self.emit("targets", self.ability, res(other(me), "stack"), path, effect=kind)
        elif kind == "exileTargetCards":
            for resource in self.zone_resources({"kind": "anyGraveyard"}):
                self.emit("targets", self.ability, resource, path, effect=kind)
        elif kind == "gainLife":
            self.emit("produces", self.ability, res(me, "life"), path, quantity=effect.get("amount"))
        elif kind == "loseLife":
            # "each opponent (who ...) loses": the player bound by `forEachPlayer`, its filter kept
            performer = effect.get("performer") or {}
            each = self.players.get(str(performer.get("id", ""))) if performer.get("kind") == "boundValue" else None
            loser = performer if each is not None else effect.get("player")
            where = each.get("where") if isinstance(each, Mapping) and each.get("kind") == "filterPlayers" else None
            extra: dict[str, Any] = {"playerWhere": where} if where else {}
            if self.event_controlled(loser):
                extra["eventController"] = True
            for s in self.sides(loser):
                if s == me:
                    self.emit("consumes", res(s, "life"), self.ability, path, quantity=effect.get("amount"), **extra)
                else:
                    self.emit("targets", self.ability, res(s, "life"), path, quantity=effect.get("amount"), **extra)
        elif kind == "mill":
            for s in self.sides(effect.get("player")):
                self.emit("moves", res(s, "library"), res(s, "graveyard"), path, via=self.ability, quantity=effect.get("count"))
                if effect.get("bind") and s == me:
                    # The milled cards, for a pick among them (Barrowgoyf, Leyline Dowser).
                    self.bindings[str(effect["bind"])] = {"zone": {"kind": "graveyard", "player": effect.get("player")},
                                                          "where": None, "count": effect.get("count")}
        elif kind == "exileFromTopUntil":
            # Exile from the top until a matching card (the Hidden lands, discover, cascade-likes): the
            # found card is bound for a cast or a move to hand.
            zone = effect.get("zone") or {}
            for s in self.sides(zone.get("player")):
                self.emit("moves", res(s, "library"), res(s, "exile"), path, via=self.ability,
                          quantity={"kind": "untilFound", "where": effect.get("stopWhere")}, optional=opt)
            found = {"zone": {"kind": "exile"}, "where": effect.get("stopWhere"), "count": {"kind": "integer", "value": 1}}
            if effect.get("stopCardBind"):
                self.bindings[str(effect["stopCardBind"])] = found
            if effect.get("bind"):
                self.bindings[str(effect["bind"])] = {**found, "where": None, "count": None}
        elif kind == "castOneCard":
            # Cast one of the bound cards (the found card), free unless normal costs apply.
            source = self.bound(effect.get("cards") or {}) or {"zone": {"kind": str(effect.get("sourceZone") or "exile")}}
            for origin in self.zone_resources(source.get("zone") or {"kind": "exile"}, source.get("where")) or [res(me, "exile")]:
                self.emit("moves", origin, res(me, "stack"), path, via=self.ability, quantity={"kind": "integer", "value": 1},
                          filter=effect.get("spellWhere") or source.get("where"),
                          free=(effect.get("normalCostsApply") is False) or None, optional=bool(effect.get("optional")) or opt)
        elif kind == "shuffleLibrariesHolding":
            # Shuffle the bound cards into their owners' libraries (Stream of Thought, Shape Anew).
            self.move({"cards": effect.get("cards") or {}, "to": {"kind": "library", "player": {"kind": "controllerOf",
                       "object": {"kind": "self"}}}}, path, opt)
        elif kind == "becomeMonarch":
            # The monarch draws a card each end step until a creature hits them.
            self.emit("produces", self.ability, res(me, "hand"), path, quantity={"kind": "integer", "value": 1},
                      perTurn=True, effect=kind)
        elif kind == "takeInitiative":
            # The initiative ventures into the Undercity each upkeep: value each turn while kept.
            self.emit("produces", self.ability, res(me, "permanents"), path, perTurn=True, effect=kind)
        elif kind == "createEmblem":
            # An emblem's abilities are permanent static rules for its owner.
            for a, ability in enumerate(effect.get("abilities") or []):
                if not isinstance(ability, Mapping):
                    continue
                for m, modifier in enumerate(ability.get("modifiers") or []):
                    self.modifier(modifier, f"{path}.abilities[{a}].modifiers[{m}]")
                self.effects(ability.get("effects") or [], f"{path}.abilities[{a}].effects")
        elif kind == "endTurn":
            # End the turn (Sundial, Time Stop): what is on the stack is exiled, triggers fizzle.
            self.emit("affects", self.ability, res(other(me), "stack"), path, effect=kind)
        elif kind in {"installUntapRestriction", "phaseOutPermanent"}:
            target = self.bindings.get(str((effect.get("permanent") or effect.get("object") or {}).get("id", "")), {})
            name = battlefield_resource(target.get("where"))
            if kind == "phaseOutPermanent":
                # Phase out a permanent (Talon Gates): out of reach of answers until my next turn.
                self.emit("protects", self.ability, res(me, name), path, protection=kind)
            else:
                # Keep a permanent tapped (Ice Floe): a lock on an opponent's attacker.
                self.emit("targets", self.ability, res(other(me), name), path, effect=kind, filter=target.get("where"))
        elif kind == "moveAbilitySourceToBattlefield":
            # Ninjutsu-likes: the card goes from where it is (hand) onto the battlefield.
            origin = str(effect.get("from") or "hand")
            self.emit("moves", res(me, origin if origin in ZONES else "hand"), res(me, "creatures"), path, via=self.ability,
                      quantity={"kind": "integer", "value": 1}, tapped=bool(effect.get("tapped")) or None)
        elif kind == "payCost" and isinstance(effect.get("cost"), Mapping):
            self.cost(effect["cost"], f"{path}.cost")
        elif kind == "restrictPlayerActions":
            # The target can't cast spells (Orim's Chant) or activate abilities this turn.
            resource = "stack" if effect.get("castSpells") else "permanents"
            self.emit("targets", self.ability, res(other(me), resource), path, effect=kind,
                      temporary=bool(effect.get("duration")) or None)
        elif kind == "removeAllCounters":
            # Remove every counter from a permanent (Vampire Hexmage): turns on a counter gate (Dark Depths)
            # or kills a planeswalker.
            self.emit("consumes", res(me, "counters"), self.ability, path, effect=kind, counter="any")
            self.emit("targets", self.ability, res(other(me), "permanents"), path, effect=kind)
        elif kind == "installGraveyardDestinationReplacement":
            self.modifier(effect.get("replacement") or {}, f"{path}.replacement")
        elif kind == "changeTargets":
            # Redirect a spell (Misdirection): an answer to an opponent's targeted spell.
            self.emit("targets", self.ability, res(other(me), "stack"), path, effect=kind)
        elif kind in {"fightPermanents", "switchPowerToughness", "removeKeywordsFromPermanents"}:
            # Fight (Polukranos), shrink by switching (Twisted Image), strip protection (Shadowspear).
            self.emit("targets", self.ability, res(other(me), "creatures"), path, effect=kind,
                      temporary=bool(effect.get("duration")) or None)
        elif kind == "lookAtHand":
            self.emit("reads", res(other(me), "hand"), self.ability, path, expression=kind)
        elif kind == "grantPlayerProtection":
            # Protection from everything (The One Ring): no damage, no targets until my next turn.
            self.emit("protects", self.ability, res(me, "life"), path, protection=kind,
                      everything=(effect.get("from") or []) == ["everything"] and
                      (effect.get("duration") or {}).get("kind") == "untilNextTurn" or None)
        elif kind == "grantPlayerKeyword":
            # Hexproof for a player (Veil of Summer).
            self.emit("protects", self.ability, res(me, "life"), path, protection=str(effect.get("keyword") or kind))
        elif kind == "putCounters":
            self.emit("produces", self.ability, res(me, "counters"), path, quantity=effect.get("count"))
        elif kind == "modifyPowerToughness":
            # a pump: more power on a creature (no new body), for the turn when it has a duration
            self.emit("produces", self.ability, res(me, "creatures"), path, quantity=effect.get("power"),
                      effect=kind, untilEndOfTurn=bool(effect.get("duration")) or None)
        elif kind == "sacrificePermanent":
            self.emit("consumes", res(me, "permanents"), self.ability, path)
        elif kind == "setCardTypes":
            # What an effect puts back is another kind of permanent (Enduring Innocence returns as an
            # enchantment, no creature): its cards keep their abilities, not their body.
            self.emit("affects", self.ability, res(me, "permanents"), path, effect=kind,
                      cardTypes=list(effect.get("cardTypes") or []))
        elif kind not in STRUCTURAL:
            self.missing(kind, path)
        for key in ("count", "amount", "quantity", "maximum"):
            if isinstance(effect.get(key), Mapping):
                self.reads(effect[key], f"{path}.{key}")

    def damage(self, effect: Mapping[str, Any], path: str) -> None:
        recipient = effect.get("recipient") or {}
        amount, power_of = self.scaled(effect.get("amount") or {})
        if amount.get("kind") == "boundValue" and str(amount.get("id", "")) in self.values:
            amount = self.values[str(amount.get("id", ""))]
        if amount.get("kind") == "powerOf":
            source = amount.get("object") or {}
            controller = (self.bindings.get(str(source.get("id", ""))) or {}).get("controller")
            if source.get("kind") == "triggeringPermanent":
                power_of = "triggering"  # a creature of yours that died (Stalking Vengeance)
            elif source.get("kind") == "self":
                power_of = "self"  # its own power as it dies (Heartfire Hero, Cacophony Scamp)
            elif controller and self.sides(controller) == [self.side]:
                power_of = "ownCreature"  # fling one of yours (Self-Destruct)
        quantity = amount or None
        aimed = (recipient.get("object") or {}) if recipient.get("kind") == "controllerOf" else {}
        measured = (effect.get("amount") or {}).get("object") or {}
        if aimed.get("kind") == "chosenTarget" and (effect.get("amount") or {}).get("kind") == "powerOf" \
                and measured.get("kind") == "chosenTarget" and measured.get("id") == aimed.get("id"):
            # a target creature deals damage equal to its power to its controller (`damageByPower`):
            # an edge to the creatures it may be, the net weighs it with the chosen kind's power
            controller = (self.bindings.get(str(aimed.get("id", ""))) or {}).get("controller")
            for s in self.sides(controller) if controller else [other(self.side), self.side]:
                self.emit("targets", self.ability, self.b.resource(s, "creatures"), path, effect="damageByPower")
            return
        if recipient.get("kind") in {"boundValue", "controllerOf", "opponentsOf", "eachPlayer", "triggeringPlayer"}:
            aimed = {"eventController": True} if self.event_controlled(recipient) else {}
            for s in self.sides(recipient):
                if s == self.side:
                    self.emit("consumes", self.b.resource(s, "life"), self.ability, path, quantity=quantity, **aimed)
                else:
                    self.emit("targets", self.ability, self.b.resource(s, "life"), path, quantity=quantity,
                              effect="dealDamage", powerOf=power_of, **aimed)
            return
        if recipient.get("kind") == "eachPermanent":
            # damage to each permanent of a filter (a sweep, "each other creature with that name"):
            # permanents, never a player's life. Each creature of a filter, with no controller
            # named: an edge to each side's creatures, with the filter (`dealDamageEach`)
            where = recipient.get("where")
            creatures = any(node.get("kind") == "cardTypeContains" and node.get("value") == "Creature"
                            for node in _walk(where))
            if not creatures or recipient.get("controller") or recipient.get("excludeSource"):
                self.missing("dealDamage:eachPermanent", path)
                return
            # a player named ("each creature target opponent controls"): that player's only
            player = recipient.get("player")
            for s in self.sides(player) if isinstance(player, Mapping) else (self.side, other(self.side)):
                self.emit("targets", self.ability, self.b.resource(s, "creatures"), path, quantity=quantity,
                          effect="dealDamageEach", filter=where)
            return
        target = self.bindings.get(str(recipient.get("id", "")), {})
        candidates = target.get("targets")
        foe = other(self.side)
        table = {
            "anyTarget": ["life", "creatures"], "players": ["life"], "opponents": ["life"],
            "creatures": ["creatures"], "permanents": ["creatures"],
        }

        def part_resources(kind: Any, where: Any) -> list[str]:
            # permanents a filter keeps to planeswalkers or battles ("target opponent or
            # planeswalker"): no creature among them, so no creature edge
            types = _types_in(where)
            if kind == "permanents" and types and types <= {"Planeswalker", "Battle"}:
                return []
            return table.get(str(kind), [])

        if candidates == "union":
            resources = sorted({r for part in target.get("sets") or [] if isinstance(part, Mapping)
                                for r in part_resources(part.get("kind"), part.get("where"))})
        else:
            resources = part_resources(candidates, target.get("where")) if candidates in table else \
                ["life"] if recipient.get("kind") != "chosenTarget" else []
        if not resources:
            self.missing(f"dealDamage:{candidates}", path)
        for name in resources:
            self.emit("targets", self.ability, self.b.resource(foe, name), path, quantity=quantity,
                      effect="dealDamage", powerOf=power_of)

    def bound(self, cards: Mapping[str, Any]) -> dict[str, Any] | None:
        kind = cards.get("kind")
        if kind in {"boundObjects", "boundObject"}:
            return self.bindings.get(str(cards.get("binding", "")))
        if kind == "decisionResult":
            return self.bindings.get(str(cards.get("decisionId", "")))
        if kind == "chosenTargets":
            return self.bindings.get(str(cards.get("id", "")))
        if kind == "cardsInZone":
            return {"zone": cards.get("zone"), "where": cards.get("where")}
        if kind == "graveyardEndCards":
            # "The top creature card of your graveyard" (Shallow Grave): one of those the filter keeps. The order
            # of a graveyard is not a resource: which one is said (`endOf`), not held.
            return {"zone": cards.get("zone"), "where": cards.get("where"), "count": cards.get("count"), "endOf": cards.get("end")}
        if kind == "triggeringCard":
            return self.event_card()
        if kind == "cardsExiledWithSource":
            # What this card exiled (Oblivion Ring): it comes back when the card leaves.
            return {"zone": {"kind": "exile"}, "where": None, "exiledWithSource": True}
        if kind == "self":
            # The card itself, from wherever it is (a spell going back to the library, a dredger).
            # An ability activated from the graveyard moves it from there (Blessed Ghoul).
            return {"zone": {"kind": "graveyard" if "Instant" in self.type_line or "Sorcery" in self.type_line
                             or self.zone == "graveyard" else "battlefield"}, "where": None, "count": {"kind": "integer", "value": 1}}
        if kind == "attachedObject" and (cards.get("attachment") or {}).get("kind") == "self":
            return self.enchanted_card()
        if kind == "setDifference":
            left = self.bound(cards.get("left") or {})
            return None if left is None else {k: v for k, v in left.items() if k != "count"}
        if kind == "union":
            parts = [self.bound(part) for part in cards.get("sets") or [] if isinstance(part, Mapping)]
            if not parts or any(part is None for part in parts):
                return None
            return {"zones": [part for part in parts if part], "where": None}
        if kind in {"filterObjects", "cards"}:
            inner = self.bound(cards.get("objects") or {}) if kind == "filterObjects" else {"zone": cards.get("zone")}
            return None if inner is None else {**inner, "where": cards.get("where") or inner.get("where")}
        return None

    def enchanted_card(self) -> dict[str, Any] | None:
        """The card this Aura is attached to when it enchants a card in a graveyard (Animate Dead): the
        zone and the filter are its enchant ability's (CR 303.4a), and it is chosen as the Aura is cast.
        None for an Aura on a permanent."""
        for rule in self.definition.get("rules") or []:
            ability = (rule.get("ability") or {}) if isinstance(rule, Mapping) else {}
            zone = ability.get("zone") if ability.get("kind") == "enchant" else None
            if isinstance(zone, Mapping) and zone.get("kind") in {"graveyard", "anyGraveyard"}:
                return {"zone": zone, "where": ability.get("where"), "count": {"kind": "integer", "value": 1},
                        "chosen": True}
        return None

    def event_card(self) -> dict[str, Any] | None:
        """The card the trigger's event names (`triggeringCard`): a permanent that died is in its
        owner's graveyard, one put into exile is in exile (CR 400.7: the new object the ability
        finds there). One binding per zone the event may put it in; None for another event."""
        event = self.event
        events = event.get("events") if event.get("kind") == "oneOf" else [event]
        zones: list[dict[str, Any]] = []
        for item in events or []:
            if not isinstance(item, Mapping):
                continue
            kind = item.get("kind")
            moved = ((item.get("subject") or {}).get("object") or {}) if kind == "eventPattern" else {}
            if kind in {"permanentDied", "attachedPermanentDied"}:
                to = "graveyard"
            elif kind == "eventPattern" and item.get("lemma") == "move" and item.get("to") in {"graveyard", "exile"}:
                to = str(item["to"])
            else:
                continue
            player = item.get("player") if kind == "permanentDied" else moved.get("owner")
            zone: dict[str, Any] = {"kind": to, **({"player": player} if isinstance(player, Mapping) else {})}
            zones.append({"zone": zone, "where": item.get("where") or moved.get("where")})
        if not zones:
            return None
        one = {"kind": "integer", "value": 1}
        if len(zones) == 1:
            return {**zones[0], "count": one, "eventCard": True}
        return {"zones": zones, "where": None, "count": one, "eventCard": True}

    def searched_to_top(self, origin: str, to: Mapping[str, Any], source: Mapping[str, Any]) -> bool:
        """A card its controller finds in their library and puts on top of it (Personal Tutor, Scheming
        Symmetry): the one move within a zone that changes something, the next draw."""
        index = str(self.ability).rsplit(":", 1)[-1]
        rules = self.definition.get("rules") or []
        return origin == self.b.resource(self.side, "library") and to.get("position") == "top" and \
            bool(source.get("chosen")) and index.isdigit() and int(index) < len(rules) and \
            "recordLibrarySearch" in json.dumps(rules[int(index)])

    def each_player_picks(self, effect: Mapping[str, Any], path: str, optional: bool) -> None:
        """"Each player returns a creature card from their graveyard": a `chooseCards` and a
        `moveCards` that the player bound by `forEachPlayer` performs (`performer`), whose
        "controllerOf self" is that player. Walked once as mine (`effects`), then once more as
        the opponent's: their zones, their pick (`chooser`)."""
        bind = str(effect.get("bind", ""))
        if other(self.side) not in self.sides(effect.get("players")) or \
                self.side not in self.sides(effect.get("players")):
            return
        theirs = {"kind": "opponentsOf", "player": {"kind": "controllerOf", "object": {"kind": "self"}}}
        for e, inner in enumerate(effect.get("effects") or []):
            performer = inner.get("performer") if isinstance(inner, Mapping) else None
            if not isinstance(performer, Mapping) or performer.get("kind") != "boundValue" or \
                    str(performer.get("id", "")) != bind or inner.get("kind") not in {"chooseCards", "moveCards"}:
                continue
            self.chooser = other(self.side)
            try:
                done = _as_player(inner, theirs)
                to = done.get("to") or {}
                if ((to.get("player") or {}).get("object") or {}).get("kind") == "candidate":
                    done = {**done, "to": {**to, "player": theirs}}  # (its owner's: that player's own cards)
                self.effect(done, f"{path}.effects[{e}]", optional)
            finally:
                self.chooser = None

    def move(self, effect: Mapping[str, Any], path: str, optional: bool | None) -> None:
        cards = effect.get("cards") or {}
        where = None
        if cards.get("kind") == "filterObjects":
            where = cards.get("where")
            cards = cards.get("objects") or {}
        source = self.bound(cards)
        to = effect.get("to") or {}
        if source is None or to.get("kind") not in ZONES:
            self.missing(f"moveCards:{cards.get('kind')}", path)
            return
        if effect.get("bind") and cards.get("kind") == "self":
            # The card moves itself and is named again (Ajani exiles itself, then returns transformed).
            self.bindings[str(effect["bind"])] = {"zone": to, "where": None, "count": {"kind": "integer", "value": 1},
                                                  "self": True}
        if source.get("self") and to.get("kind") == "battlefield" and (to.get("faceChange") or {}).get("kind") == "transformFace":
            # It comes back as its other face: a flip (a creature turning into a planeswalker).
            self.emit("produces", self.ability, self.b.resource(self.side, "permanents"), path, effect="transform",
                      selfTarget=True, flip=True, optional=optional)
            return
        if isinstance(where, Mapping) and where.get("kind") == "chosenCardType":
            # "Choose creature or land" (Winding Way): any of the offered types.
            options = self.options.get(str(where.get("decisionId", ""))) or []
            where = {"kind": "or", "operands": [{"kind": "cardTypeContains", "value": o} for o in options], "chosen": True}
        filter_ = where or source.get("where")
        if source.get("exiledWithSource"):
            # The exile was temporary: the opponent's permanent returns when this card leaves.
            self.emit("affects", self.ability, self.b.resource(other(self.side), "permanents"), path,
                      effect="returnExiledWithSource")
            return
        targets = self.zone_resources(to, filter_)
        if "look" in source:
            # Top N cards looked at: the matching ones are taken (Mulch), the rest go elsewhere.
            take = where or source.get("take")
            taken = cards.get("kind") != "setDifference" and take is not None
            for target in targets:
                if taken:
                    quantity = {"kind": "revealTake", "count": source["look"], "take": take,
                                **({"atMost": source["takeCount"]} if source.get("takeCount") else {})}
                    self.emit("consumes", self.b.resource(self.side, "library"), self.ability, path, quantity=quantity)
                    self.emit("produces", self.ability, target, path, quantity=quantity, filter=take, optional=optional)
                else:
                    self.emit("moves", self.b.resource(self.side, "library"), target, path, via=self.ability,
                              quantity={"kind": "revealRest", "count": source["look"]}, optional=optional)
            return
        if "reveal" in source:
            quantity = dict(source["reveal"])
            for target in targets:
                self.emit("consumes", self.b.resource(self.side, "library"), self.ability, path, quantity=quantity)
                self.emit("produces", self.ability, target, path, quantity=quantity, optional=optional)
                if target.endswith(":hand"):
                    lands = {**quantity, "track": LAND_FILTER}
                    self.emit("produces", self.ability, target, path, quantity=lands, filter=LAND_FILTER, optional=optional)
            return
        if "zones" in source:
            origins = [r for part in source["zones"] for r in self.zone_resources(part.get("zone"), part.get("where"))]
        else:
            origins = self.zone_resources(source.get("zone"), filter_)
            if source.get("owner") and (source.get("zone") or {}).get("kind") == "anyGraveyard":
                # cards an owner owns, in any graveyard: that owner's graveyard
                owners = set(self.sides(source["owner"]))
                origins = [o for o in origins if o.split(":")[1] in owners]
        if not origins:
            self.missing("moveCards:zone", path)
            return
        quantity = source.get("count") or {"kind": "all", "of": origins[0].split(":")[-1]}
        for origin in origins:
            for target in targets:
                if origin == target and not self.searched_to_top(origin, to, source):
                    continue
                self.emit(
                    "moves", origin, target, path, via=self.ability, quantity=quantity,
                    filter=filter_, optional=optional, chosen=source.get("chosen"),
                    endOf=source.get("endOf"), position=to.get("position"), eventCard=source.get("eventCard"),
                    **({"chooser": self.chooser} if self.chooser else {}),
                )
                own = origin == self.b.resource(self.side, "graveyard")
                if own and target.split(":")[-1] in {"library", "hand"}:
                    # Getting cards back from the graveyard: resilience against discard and counters
                    # (Mystic Sanctuary puts a spell on top, Life from the Loam returns lands).
                    self.emit("recurs", self.ability, origin, path, to=target, filter=filter_,
                              position=to.get("position"))


def _as_player(node: Any, player: Mapping[str, Any]) -> Any:
    """`node` with each "controllerOf self" read as `player` (an effect a bound player performs)."""
    if isinstance(node, Mapping):
        if node.get("kind") == "controllerOf" and (node.get("object") or {}).get("kind") == "self":
            return player
        return {key: _as_player(value, player) for key, value in node.items()}
    if isinstance(node, list):
        return [_as_player(value, player) for value in node]
    return node


def walk_card(builder: GraphBuilder, side: str, definition: Mapping[str, Any]) -> None:
    CardWalker(builder, side, definition).run()


def ir_excerpt(definition: Mapping[str, Any], index: int) -> str:
    """The IR of one ability, for provenance displays."""
    rules = definition.get("rules") or []
    return json.dumps(rules[index], sort_keys=True) if 0 <= index < len(rules) else ""

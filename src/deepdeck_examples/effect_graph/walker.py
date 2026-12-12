"""Walk one card's canonical IR (`rules`) into effect-graph nodes and edges.

Cards move through bindings (`bind`, `chooseCards`, `chooseOrder`, the
casting declaration's `chooseTargets`, `revealFromTopUntilCount`), so the
walker carries those ids from a choice to the `moveCards` that uses it. Any IR
node it does not know is recorded as unmapped with its path.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

from .graph import GraphBuilder, other
from .quantities import LAND_FILTER

STRUCTURAL = frozenset(
    {
        "chooseOrder", "chooseCardName", "chooseColor", "revealCards", "revealHand",
        "shuffleZone", "recordLibrarySearch", "storeDecision", "emitAbilitySignal",
        "tryPayCost", "setEnteringState", "putEnteringCounters", "grantKeyword",
        "addCardType", "attachPermanent", "bind", "chooseCards",
    }
)
STATIC_NEUTRAL = frozenset(
    {
        "grantKeyword", "cantBeCountered", "additionalCastingCost", "prohibitActivation",
        "attackEachCombatIfAble", "setBasePowerToughness",
    }
)
REMOVAL = frozenset({"destroyPermanent", "exilePermanent", "returnToOwnersHand", "sacrificePermanents"})
COUNTERS = frozenset({"counterSpell", "counterStackObject", "counterStackObjectUnlessPays"})
COUNT_KINDS = {
    "countObjects", "countCards", "countPermanents", "countDistinctCardTypes",
    "countDistinctPermanentNames", "countCounters",
}
BASIC_TYPES = ("Plains", "Island", "Swamp", "Mountain", "Forest")
ZONES = {"hand", "library", "graveyard", "exile", "battlefield", "anyGraveyard"}
TRIGGER_LABELS = {
    "spellAbility": "Sort",
    "activatedAbility": "Capacité activée",
    "triggeredAbility": "Capacité déclenchée",
    "staticAbility": "Capacité statique",
    "manaAbility": "Capacité de mana",
    "replacementEffect": "Remplacement",
}


def _types_in(where: Any) -> set[str]:
    found: set[str] = set()

    def visit(value: Any) -> None:
        if isinstance(value, Mapping):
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
        self.card = f"card:{side}:{self.name}"
        self.bindings: dict[str, dict[str, Any]] = {}
        self.players: dict[str, Any] = {}
        self.ability = ""
        self.index: int | None = None

    # -- helpers --------------------------------------------------------------

    def origin(self, path: str) -> dict[str, Any]:
        return {"card": self.name, "ability": self.index, "path": path}

    def sides(self, player: Any) -> list[str]:
        if not isinstance(player, Mapping):
            return [self.side]
        kind = player.get("kind")
        if kind == "boundValue" and str(player.get("id", "")) in self.players:
            return self.sides(self.players[str(player.get("id", ""))])
        if kind in {"opponentsOf", "opponent"}:
            return [other(self.side)]
        if kind == "eachPlayer" or kind == "chosenTarget":
            return [self.side, other(self.side)]
        target = player.get("object") or {}
        if kind in {"ownerOf", "controllerOf"} and target.get("kind") in {"chosenTarget", "target"}:
            # The chosen card may belong to either player unless its candidates say otherwise.
            zone = (self.bindings.get(str(target.get("id", ""))) or {}).get("zone") or {}
            return self.sides(zone.get("player")) if zone.get("player") else [self.side, other(self.side)]
        return [self.side]

    def zone_resources(self, zone: Any, where: Any = None) -> list[str]:
        if not isinstance(zone, Mapping) or zone.get("kind") not in ZONES:
            return []
        kind = str(zone["kind"])
        if kind == "anyGraveyard":
            return [self.b.resource(s, "graveyard") for s in (self.side, other(self.side))]
        name = battlefield_resource(where) if kind == "battlefield" else kind
        return [self.b.resource(s, name) for s in self.sides(zone.get("player"))]

    def emit(self, kind: str, source: str, target: str, path: str, **extra: Any) -> None:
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
            quantity = {"kind": "integer", "value": int(str(power))} if str(power or "").isdigit() else None
            self.emit("produces", self.ability, self.b.resource(self.side, "creatures"), "typeLine (creature)", power=quantity)
        for i, rule in enumerate(rules):
            if isinstance(rule, Mapping):
                self.rule(i, rule)

    def ability_node(self, index: int, kind: str, trigger: str) -> None:
        self.index = index
        self.ability = f"ability:{self.side}:{self.name}:{index}"
        label = f"{self.name} · {TRIGGER_LABELS.get(kind, kind)}"
        self.b.node(self.ability, "ability", label, self.side, card=self.name, abilityType=kind, trigger=trigger, index=index)
        self.b.edge("has", self.card, self.ability, self.side, self.origin(f"rules[{index}]"))

    def rule(self, i: int, rule: Mapping[str, Any]) -> None:
        kind = str(rule.get("kind", ""))
        path = f"rules[{i}]"
        if kind in {"keywordAbility", "keywordAbilityGroup", "rulesMarker"}:
            return
        if kind not in TRIGGER_LABELS:
            self.index = i
            self.missing(f"rule:{kind}", path)
            return
        self.bindings = {}
        self.ability_node(i, kind, kind)
        if kind == "triggeredAbility":
            self.trigger(rule.get("event") or {}, f"{path}.event")
        condition = rule.get("condition")
        if isinstance(condition, Mapping):
            self.condition(condition, f"{path}.condition")
        for decision in (rule.get("declaration") or {}).get("decisions") or []:
            candidates = decision.get("candidates") or {}
            self.bindings[str(decision.get("id", ""))] = {
                "zone": candidates.get("zone"), "where": candidates.get("where"),
                "targets": candidates.get("kind"),
                "count": {"kind": "integer", "value": decision.get("maximum", 1)},
                "chosen": True,
            }
        for c, cost in enumerate(rule.get("costs") or []):
            self.cost(cost, f"{path}.costs[{c}]")
        if kind == "staticAbility":
            for m, modifier in enumerate(rule.get("modifiers") or []):
                self.modifier(modifier, f"{path}.modifiers[{m}]")
            return
        key = "replacement" if kind == "replacementEffect" else "effects"
        self.effects(rule.get(key) or [], f"{path}.{key}")

    def trigger(self, event: Mapping[str, Any], path: str) -> None:
        events = event.get("events") if event.get("kind") == "oneOf" else [event]
        for e, item in enumerate(events or []):
            kind = item.get("kind")
            sub = f"{path}.events[{e}]" if event.get("kind") == "oneOf" else path
            sides = self.sides(item.get("player"))
            shared = None
            if kind == "landPlayed" or (kind == "permanentEntered" and "Land" in _types_in(item.get("where"))):
                shared = ("landEnters", "Un terrain arrive")
            elif kind == "permanentEntered" and "Creature" in _types_in(item.get("where")):
                shared = ("creatureEnters", "Une créature arrive")
            elif kind == "spellCast":
                shared = ("spellCast", "Un sort est lancé")
            if shared is not None:
                for s in sides:
                    node = self.b.node(f"event:{s}:{shared[0]}", "event", shared[1], s, event=shared[0])
                    self.emit("triggersOn", node, self.ability, sub)
            else:
                label = str(kind)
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
        elif kind == "tapPermanentsWithTotalPower":
            self.emit("reads", self.b.resource(self.side, "creatures"), self.ability, path)
        elif kind not in {"tap", "exileSource"}:
            self.missing(f"cost:{kind}", path)

    def modifier(self, modifier: Mapping[str, Any], path: str) -> None:
        kind = str(modifier.get("kind", ""))
        if kind == "noMaximumHandSize":
            perm = self.b.node(f"perm:{self.side}:noMaximumHandSize", "permission", "Pas de taille de main maximale", self.side)
            self.emit("enables", self.ability, perm, path)
            self.emit("affects", perm, f"rule:{self.side}:handSizeCap", path)
        elif kind == "castingPermission":
            free = "withoutPayingManaCost" if modifier.get("withoutPayingManaCost") else "castingPermission"
            for s in self.sides(modifier.get("players")):
                perm = self.b.node(
                    f"perm:{s}:{free}:{self.name}", "permission", f"{self.name} : lancer sans payer", s,
                    filter=modifier.get("where"),
                )
                self.emit("enables", self.ability, perm, path)
                self.emit("affects", perm, self.b.resource(s, "mana"), path)
        elif kind == "reduceCastingCost":
            self.emit("produces", self.ability, self.b.resource(self.side, "mana"), path)
        elif kind == "modifyPowerToughness":
            self.emit("produces", self.ability, self.b.resource(self.side, "creatures"), path, power=modifier.get("power"))
        elif kind not in STATIC_NEUTRAL:
            self.missing(f"modifier:{kind}", path)

    def effects(self, effects: Iterable[Any], path: str, *, optional: bool = False) -> None:
        for e, effect in enumerate(effects):
            if isinstance(effect, Mapping):
                self.effect(effect, f"{path}[{e}]", optional)

    def effect(self, effect: Mapping[str, Any], path: str, optional: bool) -> None:  # noqa: C901
        kind = str(effect.get("kind", ""))
        res = self.b.resource
        me = self.side
        opt = True if optional else None
        if kind in {"optionalAction", "optionalEffects"}:
            key = "actions" if "actions" in effect else "effects"
            self.effects(effect.get(key) or [], f"{path}.{key}", optional=True)
            self.effects(effect.get("onPerformed") or [], f"{path}.onPerformed", optional=True)
        elif kind == "conditional":
            if isinstance(effect.get("condition"), Mapping):
                self.condition(effect["condition"], f"{path}.condition")
            self.effects(effect.get("then") or [], f"{path}.then", optional=optional)
            self.effects(effect.get("else") or [], f"{path}.else", optional=optional)
        elif kind == "forEachPlayer":
            self.players[str(effect.get("bind", ""))] = effect.get("players")
            self.effects(effect.get("effects") or [], f"{path}.effects", optional=optional)
        elif kind == "drawCards":
            for s in self.sides(effect.get("player")):
                kind_edge = "produces" if s == me else "targets"
                self.emit("consumes", res(s, "library"), self.ability, path, quantity=effect.get("count"))
                self.emit(kind_edge, self.ability, res(s, "hand"), path, quantity=effect.get("count"), optional=opt)
        elif kind == "revealFromTopUntilCount":
            self.bindings[str(effect.get("bind", ""))] = {
                "reveal": {"kind": "revealUntil", "count": int((effect.get("count") or {}).get("value", 1)), "stop": effect.get("where")},
                "zone": effect.get("zone"),
            }
        elif kind == "bind":
            value = effect.get("value") or {}
            if value.get("kind") == "cardsInZone":
                self.bindings[str(effect.get("id", ""))] = {"zone": value.get("zone"), "where": value.get("where")}
        elif kind == "chooseCards":
            source = self.bound(effect.get("from") or effect.get("candidates") or {}) or {}
            count = effect.get("count") or effect.get("maximum") or source.get("count")
            if isinstance(count, int):
                count = {"kind": "integer", "value": count}
            raw = effect.get("from") or effect.get("candidates") or {}
            # Picking any matching card of a zone (a search, a hand choice) versus
            # picking among cards already looked at (surveil, Brainstorm).
            chosen = True if raw.get("kind") in {"cards", "cardsInZone"} else source.get("chosen")
            self.bindings[str(effect.get("id", ""))] = {**source, "count": count, "chosen": chosen}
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
                    self.emit("targets", self.ability, res(s, "hand"), path, quantity=effect.get("count"))
        elif kind == "createTokens":
            token = effect.get("token") or {}
            name = "creatures" if "Creature" in (token.get("types") or []) else "artifacts" if "Artifact" in (token.get("types") or []) else "permanents"
            for s in self.sides(effect.get("controller")):
                self.emit("produces", self.ability, res(s, name), path, quantity=effect.get("quantity"), power=token.get("power"), token=True, optional=opt)
        elif kind == "addMana":
            self.emit("produces", self.ability, res(me, "mana"), path, quantity={"kind": "integer", "value": 1})
        elif kind == "dealDamage":
            self.damage(effect, path)
        elif kind in REMOVAL:
            target = self.bindings.get(str((effect.get("permanent") or effect.get("object") or {}).get("id", "")), {})
            name = battlefield_resource(target.get("where"))
            for s in (other(me), me) if target else (other(me),):
                self.emit("targets", self.ability, res(s, name), path, effect=kind, filter=target.get("where"))
        elif kind in COUNTERS:
            self.emit("targets", self.ability, res(other(me), "stack"), path, effect=kind)
        elif kind == "exileTargetCards":
            for resource in self.zone_resources({"kind": "anyGraveyard"}):
                self.emit("targets", self.ability, resource, path, effect=kind)
        elif kind == "gainLife":
            self.emit("produces", self.ability, res(me, "life"), path, quantity=effect.get("amount"))
        elif kind == "loseLife":
            for s in self.sides(effect.get("player")):
                if s == me:
                    self.emit("consumes", res(s, "life"), self.ability, path, quantity=effect.get("amount"))
                else:
                    self.emit("targets", self.ability, res(s, "life"), path, quantity=effect.get("amount"))
        elif kind == "mill":
            for s in self.sides(effect.get("player")):
                self.emit("moves", res(s, "library"), res(s, "graveyard"), path, via=self.ability, quantity=effect.get("count"))
        elif kind in {"putCounters", "modifyPowerToughness"}:
            self.emit("produces", self.ability, res(me, "counters" if kind == "putCounters" else "creatures"), path, quantity=effect.get("count") or effect.get("power"))
        elif kind == "sacrificePermanent":
            self.emit("consumes", res(me, "permanents"), self.ability, path)
        elif kind not in STRUCTURAL:
            self.missing(kind, path)
        for key in ("count", "amount", "quantity", "maximum"):
            if isinstance(effect.get(key), Mapping):
                self.reads(effect[key], f"{path}.{key}")

    def damage(self, effect: Mapping[str, Any], path: str) -> None:
        recipient = effect.get("recipient") or {}
        if recipient.get("kind") in {"boundValue", "controllerOf", "opponentsOf", "eachPlayer"}:
            for s in self.sides(recipient):
                if s == self.side:
                    self.emit("consumes", self.b.resource(s, "life"), self.ability, path, quantity=effect.get("amount"))
                else:
                    self.emit("targets", self.ability, self.b.resource(s, "life"), path, quantity=effect.get("amount"), effect="dealDamage")
            return
        target = self.bindings.get(str(recipient.get("id", "")), {})
        candidates = target.get("targets")
        foe = other(self.side)
        resources = {
            "anyTarget": ["life", "creatures"], "players": ["life"], "opponents": ["life"],
            "creatures": ["creatures"], "permanents": ["creatures"],
        }.get(str(candidates), ["life"] if recipient.get("kind") != "chosenTarget" else [])
        if not resources:
            self.missing(f"dealDamage:{candidates}", path)
        for name in resources:
            self.emit("targets", self.ability, self.b.resource(foe, name), path, quantity=effect.get("amount"), effect="dealDamage")

    def bound(self, cards: Mapping[str, Any]) -> dict[str, Any] | None:
        kind = cards.get("kind")
        if kind == "boundObjects":
            return self.bindings.get(str(cards.get("binding", "")))
        if kind == "decisionResult":
            return self.bindings.get(str(cards.get("decisionId", "")))
        if kind == "chosenTargets":
            return self.bindings.get(str(cards.get("id", "")))
        if kind == "cardsInZone":
            return {"zone": cards.get("zone"), "where": cards.get("where")}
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
        filter_ = where or source.get("where")
        targets = self.zone_resources(to, filter_)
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
        if not origins:
            self.missing("moveCards:zone", path)
            return
        quantity = source.get("count") or {"kind": "all", "of": origins[0].split(":")[-1]}
        for origin in origins:
            for target in targets:
                if origin == target:
                    continue
                self.emit(
                    "moves", origin, target, path, via=self.ability, quantity=quantity,
                    filter=filter_, optional=optional, chosen=source.get("chosen"),
                )


def walk_card(builder: GraphBuilder, side: str, definition: Mapping[str, Any]) -> None:
    CardWalker(builder, side, definition).run()


def ir_excerpt(definition: Mapping[str, Any], index: int) -> str:
    """The IR of one ability, for provenance displays."""
    rules = definition.get("rules") or []
    return json.dumps(rules[index], sort_keys=True) if 0 <= index < len(rules) else ""

"""Net builder, layer 10: activated and triggered abilities.

Owns activated abilities (and their copies on derived and granted kinds), triggers and the
signals that feed them (enter, leave, draw, combat, damage, zone changes), and Sagas.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from .petri_build_casts import MAX_CHOSEN, CastsBuilder
from .petri_ir import (
    EVENT_AMOUNTS,
    LEAVE_EVENTS,
    OPTIONAL_EFFECTS,
    _copies_for_each_target,
    _creature_count_guards,
    _damage_lifegain,
    _destroys_damaged,
    _events_this_turn,
    _is_type,
    _keyword_abilities,
    _mana_added,
    _number,
    _permanent_types,
    _pool_arcs,
    _walk_effects,
)
from .petri_kinds import UNKNOWN_KINDS, in_play_places, lineage, power_of, toughness_of
from .petri_net import (
    AFTER_CHECKS,
    BIG_GUARD,
    ORDER,
    Expr,
    Guard,
    Least,
    Lin,
    Transition,
    Unless,
    _arc_difference,
    _bind_arcs,
    _bind_expr,
    _guard_difference,
    _move_key,
    _renamed_arcs,
    const,
    tokens,
)
from .petri_zones import (
    BATTLEFIELD_ZONES,
    ENGINE_STEPS,
    SACRIFICE_ZONES,
    instant_window,
    sorcery_window,
)

LAND_FILTER = {"kind": "cardTypeContains", "value": "Land"}


def _block_event(item: Any) -> tuple[str, Any, bool] | None:
    """A block event of this permanent's own (an `eventPattern` of the lemma "block" whose subject
    is the permanent itself): ("blockedBy", filter, once) for "whenever this becomes blocked by a
    creature" (one event per blocker, CR 509.3d; `once` for "by one or more"), ("blocks",
    filter, once) for "whenever this blocks (a creature)"; the filter is on the other creature.
    "Whenever this becomes blocked" (`permanentBecameBlocked` of itself, CR 509.3c: once, however
    many creatures block it) is ("blockedBy", None, True). None for another event."""
    if isinstance(item, Mapping) and item.get("kind") == "permanentBecameBlocked" and \
            (item.get("object") or {}).get("kind") == "self" and not item.get("where"):
        return "blockedBy", None, True
    if not isinstance(item, Mapping) or item.get("kind") != "eventPattern" or item.get("lemma") != "block":
        return None
    subject, counterpart = item.get("subject") or {}, item.get("counterpart") or {}
    if (subject.get("object") or {}).get("kind") != "self":
        return None
    if subject.get("role") == "attacker" and counterpart.get("role") == "blocker":
        return "blockedBy", counterpart.get("where"), bool(counterpart.get("oneOrMore"))
    if subject.get("role") == "blocker" and counterpart.get("role") in {None, "attacker"}:
        return "blocks", counterpart.get("where"), True
    return None


def _counterpart_as_player(node: Any, parent: Any = None) -> bool:
    """Whether every `combatCounterpart` in the effects is read for its player only ("that
    creature's controller"): the net does not name the creature."""
    if isinstance(node, Mapping):
        if node.get("kind") == "combatCounterpart":
            return isinstance(parent, Mapping) and parent.get("kind") in {"controllerOf", "ownerOf"}
        return all(_counterpart_as_player(v, node) for v in node.values())
    if isinstance(node, list):
        return all(_counterpart_as_player(v, parent) for v in node)
    return True


def _any_controller(event: Mapping[str, Any]) -> bool:
    """"Whenever a creature enters", under anyone's control (`anyController`, CR 603.2)."""
    return event.get("kind") == "permanentEntered" and bool(event.get("anyController")) and not event.get("player")


def _on_event_controller(effects: Any) -> bool:
    """Effects done to the controller (or owner) of the object the event names ("deals 1 damage
    to that creature's controller")."""
    from .cast_profile import _walk
    from .walker import TRIGGERING_OBJECTS

    return any(node.get("kind") in {"controllerOf", "ownerOf"} and
               (node.get("object") or {}).get("kind") in TRIGGERING_OBJECTS for node in _walk(effects))


PLAYER_EVENTS = {"cardDrawn": "a card drawn", "lifeGained": "life gained", "playerDiscardedCard": "a card discarded"}
"""Player events the net signals (`player_signals`), with their trigger label."""


def _counter_filter(where: Any) -> tuple[Any, str | None]:
    """A filter with "a +1/+1 (or -1/-1) counter on it" (`hasCounter`) split into the filter
    without that test, read on the card, and the counter, read on the kind's counters."""
    if not isinstance(where, Mapping):
        return where, None
    if where.get("kind") == "hasCounter" and where.get("counter") in {"+1/+1", "-1/-1"}:
        return None, str(where.get("counter"))
    if where.get("kind") == "and":
        rest, counter = [], None
        for operand in where.get("operands") or []:
            if isinstance(operand, Mapping) and operand.get("kind") == "hasCounter" and \
                    operand.get("counter") in {"+1/+1", "-1/-1"} and counter is None:
                counter = str(operand.get("counter"))
            else:
                rest.append(operand)
        if counter is not None:
            return ({**where, "operands": rest} if len(rest) > 1 else rest[0] if rest else None), counter
    return where, None


def _delayed_return_step(rule: Mapping[str, Any]) -> str | None:
    """The step of "when this dies, return this card to its owner's hand at the beginning of the
    next <step>": a dies trigger of its own whose one effect installs a delayed step trigger that
    moves the card itself (`self`) to its owner's hand. None otherwise.

    A return of the card that died named as the event's card (`triggeringCard`) is not read: the
    Engine installs that delayed trigger and resolves it, but moves no card (the card stays in the
    graveyard), so a line that counts on the card in hand would not hold there. Read it again once
    the Engine moves the triggering card."""
    event = rule.get("event") or {}
    effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]
    if event.get("kind") != "permanentDied" or (event.get("object") or {}).get("kind") != "self" or \
            len(effects) != 1 or effects[0].get("kind") != "installDelayedStepTrigger":
        return None
    inner = [e for e in effects[0].get("effects") or [] if isinstance(e, Mapping)]
    if len(inner) != 1 or inner[0].get("kind") != "moveCards" or \
            (inner[0].get("cards") or {}).get("kind") != "self" or \
            (inner[0].get("to") or {}).get("kind") != "hand":
        return None  # (`triggeringCard`: the Engine gap above)
    return ENGINE_STEPS.get(str(effects[0].get("step")), str(effects[0].get("step")))


def _optional(rule: Mapping[str, Any]) -> bool:
    """A triggered ability whose effects start with a choice to do them ("you may", "you may
    pay"), with nothing done on a refusal."""
    return any(isinstance(e, Mapping) and e.get("kind") in OPTIONAL_EFFECTS and not e.get("declineEffects")
               for e in rule.get("effects") or [])


def _mana_payments(rule: Mapping[str, Any]) -> tuple[list[str], str | None]:
    """The mana an optional payment of a trigger's effects asks as it resolves ("you may pay {2}.
    If you do, ..."): the mana costs, and the id of the number its controller chooses when the
    amount is that number ("you may pay {X}")."""
    fixed: list[str] = []
    chosen: str | None = None
    for effect in rule.get("effects") or []:
        if not isinstance(effect, Mapping) or effect.get("kind") != "optionalPayCostPerformEffects":
            continue
        if effect.get("declineEffects"):
            continue  # something is done on a refusal: no declined move, both readings stay open
        cost = effect.get("cost") or {}
        for part in cost.get("costs") or [cost]:
            if not isinstance(part, Mapping) or part.get("kind") != "payMana":
                continue
            amount = part.get("genericAmount") or {}
            if isinstance(part.get("manaCost"), str):
                fixed.append(part["manaCost"])
            elif amount.get("kind") == "decisionResult":
                chosen = str(amount.get("decisionId"))
    return fixed, chosen


def _with_number(node: Any, decision: str, value: int) -> Any:
    """`node` with the number chosen for `decision` read as `value`."""
    if isinstance(node, Mapping):
        if node.get("kind") == "decisionResult" and str(node.get("decisionId")) == decision:
            return {"kind": "integer", "value": value}
        return {key: _with_number(item, decision, value) for key, item in node.items()}
    return [_with_number(item, decision, value) for item in node] if isinstance(node, list) else node


def _returns_self_attached(rule: Mapping[str, Any]) -> bool:
    """A trigger whose effects move its own card from the graveyard to the battlefield and attach
    it to the permanent whose entering triggered it."""
    from .cast_profile import _walk

    nodes = list(_walk(rule.get("effects")))
    return any(n.get("kind") == "moveCards" and (n.get("cards") or {}).get("kind") == "self"
               and (n.get("from") or {}).get("kind") == "graveyard" and (n.get("to") or {}).get("kind") == "battlefield"
               for n in nodes) and \
        any(n.get("kind") == "attachPermanent" and (n.get("to") or {}).get("kind") == "observedEventObject"
            for n in nodes)


COPY_EXCEPTIONS = frozenset({"setBasePowerToughness", "removeSupertype", "removeManaCost", "addSubtypes",
                             "addCardTypes"})
"""The exceptions of a token copy the net reads (CR 707.9b): its body, not legendary, no mana cost;
a type or subtype added changes nothing the net reads."""

EVENT_OBJECTS = frozenset({"triggeringCard", "triggeringPermanent"})
"""The object an event names: the card, or the permanent it was as it left (CR 400.7, 707.2: a
copy of the permanent that died is a copy of that card)."""


def _event_card_plan(rule: Any) -> dict[str, Any] | None:
    """A trigger whose every effect acts on the card its event names (`triggeringCard`, CR 400.7):
    it moves the card ("exile it", "return that card to the battlefield", "return it to its
    owner's hand") and/or makes a token copy of it ("create a token that's a copy of it, except
    it's 1/1"), maybe as a choice ("you may ..., if you do ..."). Its plan: where the card goes
    (`to`, None: it stays), the copy's body (`copy`: (power, toughness), None for the card's own
    or for no copy, `copied` telling which), and whether its controller may decline. None for a
    trigger with any other effect (its arcs are read from the effect graph)."""
    if not isinstance(rule, Mapping):
        return None
    plan: dict[str, Any] = {"to": None, "copy": None, "copied": False, "optional": False}

    def visit(effects: Any) -> bool:
        for effect in effects or []:
            if not isinstance(effect, Mapping):
                return False
            kind = effect.get("kind")
            if kind in {"optionalAction", "optionalEffects", "performAction"}:
                if effect.get("declineEffects"):
                    return False
                plan["optional"] = plan["optional"] or kind != "performAction"
                inner = [*(effect.get("effects") or effect.get("actions") or []),
                         *([effect["action"]] if isinstance(effect.get("action"), Mapping) else []),
                         *(effect.get("onPerformed") or [])]
                if not visit(inner):
                    return False
            elif kind == "moveCards" and (effect.get("cards") or {}).get("kind") in EVENT_OBJECTS and \
                    plan["to"] is None and (effect.get("to") or {}).get("kind") in {"exile", "battlefield", "hand"}:
                plan["to"] = (effect.get("to") or {}).get("kind")
            elif kind == "createTokens" and not plan["copied"]:
                token = effect.get("token") or {}
                quantity = effect.get("quantity") or {"kind": "integer", "value": 1}
                if token.get("kind") != "copyOf" or (token.get("object") or {}).get("kind") not in EVENT_OBJECTS or \
                        quantity.get("kind") != "integer" or _number(quantity.get("value")) != 1:
                    return False
                for change in token.get("except") or []:
                    if not isinstance(change, Mapping) or change.get("kind") not in COPY_EXCEPTIONS:
                        return False
                    if change.get("kind") == "setBasePowerToughness":
                        body = [change.get(key) or {} for key in ("power", "toughness")]
                        if any(v.get("kind") != "integer" for v in body):
                            return False
                        plan["copy"] = (_number(body[0].get("value")), _number(body[1].get("value")))
                plan["copied"] = True
            else:
                return False
        return True

    if not visit(rule.get("effects")) or (plan["to"] is None and not plan["copied"]):
        return None
    return plan


def _attached_departure(event: Any) -> tuple[str, ...] | None:
    """"When enchanted creature is put into exile" (a `move` event pattern whose subject is the
    permanent the source is attached to, from the battlefield, CR 603.10a): the zones it fires
    for, as the net names them; None for another event."""
    if not isinstance(event, Mapping) or event.get("kind") != "eventPattern" or event.get("lemma") != "move":
        return None
    moved = (event.get("subject") or {}).get("object") or {}
    if moved.get("kind") != "attachedPermanent" or ((moved.get("attachment") or {"kind": "self"}).get("kind") != "self") \
            or event.get("from") not in (None, "battlefield"):
        return None
    zones = {"graveyard": "gy", "exile": "exile", "hand": "hand", "library": "lib"}
    to = event.get("to")
    if to is None:
        return tuple(zones.values())
    return (zones[str(to)],) if to in zones else None


class AbilitiesBuilder(CastsBuilder):
    """Activated and triggered abilities, and the signals that feed triggers."""

    def activated(self, side: str, name: str, index: int, rule: Mapping[str, Any]) -> None:
        inputs, outputs, reads, generic, _ = self.costs(side, name, rule)
        ins, outs, picks = self.effect_arcs(side, name, index)
        sorcery = any(c.get("kind") == "payLoyalty" for c in rule.get("costs") or [] if isinstance(c, Mapping))
        if not ins and not picks and all(isinstance(c, Mapping) and c.get("kind") == "payMana"
                                         for c in rule.get("costs") or []):
            self.holdable.add((side, name, index))
        t = Transition(
            f"act:{side}:{name}:{index}", "activate", side, name, f"{side} activates {name} ({index})",
            inputs=[*inputs, *ins], outputs=[*outputs, *outs],
            reads=[*reads, ((sorcery_window if sorcery else instant_window)(side), const(1))],
            generic=generic, provenance={"card": name, "ability": index, "path": f"rules[{index}]"},
        )
        t.guards += [Guard(p, "<=", const(0), "prohibition") for p in self.prohibited.get(f"activate:{side}", [])]
        t.guards += self.life_costs(side, rule)
        condition = rule.get("activationCondition")
        if isinstance(condition, Mapping):
            self.activation_conditions.append((side, name, index, condition))
        self.self_pumps(t, side, name, rule)
        added = _mana_added(rule)
        if len(added) == 1 and added[0][0] is None and not any(p.startswith(f"mana:{side}") for p, _ in t.outputs):
            # an ability that adds mana among other effects (it targets: not a mana ability, CR 605.1a)
            t.outputs += _pool_arcs(side, added[0][1])
        untaps = any(isinstance(e, Mapping) and e.get("kind") == "untapPermanent" for e in rule.get("effects") or [])
        if not t.outputs and not untaps:
            self.net.unclassified["activated:noProduct"] += 1
        seen: set[tuple[Any, ...]] = set()
        for chosen, numbers in self.chosen_variants(t, side, [rule], paid_x=True):
            self._chosen = numbers  # the targets' damage reads the chosen number too
            for transition in (each for picked in self.expand_picks(chosen, picks)
                               for aimed in self.player_variants(picked, side, name)
                               for each in self.each_target_player(aimed, side, name, rule)):
                for paid in self.sacrifice_variants(transition, side, name, rule):
                    for discarded in self.discard_variants(paid, side, rule):
                        for countered in self.counter_variants(discarded, side, rule):
                            for variant in (self.untap_variants(countered, side, rule) if untaps else [countered]):
                                for anywhere in self.sacrificed_itself(variant, side, name, rule):
                                    for source in self.untapped_source(anywhere, side, name):
                                        for tapped in self.tap_chosen_variants(source, side, name, rule):
                                            key = _move_key(tapped)
                                            if key in seen:
                                                continue  # the same move by other choices (sacrifices in another order)
                                            seen.add(key)
                                            self.net.add(tapped)
                                            self._derive_target_base(tapped, transition)
            self._chosen = {}

    def derived_abilities(self) -> None:
        """A creature moved to a derived kind (`kind+keyword`: a keyword it gained) keeps its
        activated and mana abilities: each one whose source is the card's own kind gets a copy
        whose source is the derived kind, on the derived kind's places (`^<derived>`). So does one
        that entered or returned with counters (`counted_kind`). Run once every activation is
        built. Not a kind that lost all its abilities (`_blank_kind`). A cost that sacrifices
        another copy of the card (`sacrificesTwin`) keeps the kind it sacrifices: only the source
        is the derived kind."""
        derived: dict[tuple[str, str], list[str]] = defaultdict(list)
        for (q, kind), info in sorted(self.net.kinds.items()):
            if (info.get("parents") or info.get("counted")) and info.get("card") and kind != info.get("card") and not info.get("blank"):
                derived[(q, str(info["card"]))].append(kind)
        if not derived:
            return
        for t in list(self.net.transitions.values()):
            if t.kind not in {"activate", "mana"} or t.side is None or t.card is None or \
                    t.provenance.get("target") == t.card:
                continue
            side, card = str(t.side), str(t.card)
            own = {f"{zone}:{side}:{card}"
                   for zone in (*BATTLEFIELD_ZONES, "done", "struck", "blockedKind", "boostEot", "toughEot")}
            kinds = derived.get((side, card), [])
            twin = bool(t.provenance.get("sacrificesTwin"))
            # the source's own arc comes first: an input when it is tapped, else a read
            source = next((i for i, (p, _) in enumerate(t.inputs) if p in own), None) \
                if twin and not any(p in own for p, _ in t.reads) else None
            if not any(p in own for p, _ in (*t.inputs, *t.reads)) or \
                    any(p.split(":", 2)[2:] == [k] for p, _ in (*([] if twin else t.inputs), *t.reads, *t.outputs)
                        for k in kinds):
                continue  # not from its own kind, or a move that already reaches a derived kind (its grant)
            for kind in kinds:
                to = {p: f"{p.rsplit(':', 1)[0]}:{kind}" for p in own}

                self.net.add(Transition(
                    f"{t.id}^{kind}", t.kind, t.side, t.card, f"{t.label} ({kind})",
                    inputs=[(to.get(p, p) if i == source else p, w) for i, (p, w) in enumerate(t.inputs)] if twin
                    else _renamed_arcs(t.inputs, to),
                    reads=_renamed_arcs(t.reads, to), guards=list(t.guards), outputs=_renamed_arcs(t.outputs, to),
                    resets=list(t.resets), generic=t.generic, max_fires=t.max_fires, urgent=t.urgent,
                    provenance={**t.provenance, "sourceKind": kind}))

    def _derive_target_base(self, variant: Transition, targeted: Transition) -> None:
        """A targeted move's variant made after its targets (its source in another zone, a cost
        paid another way) has as its untargeted move the same variant of the move the target was
        added to: that move with the target's arcs taken out (`held_targets`, `target_bases`)."""
        base = self.target_bases.get(targeted.id)
        if base is None or variant.id == targeted.id or variant.id in self.target_bases or \
                not variant.id.startswith(targeted.id):
            return
        self.target_bases[variant.id] = replace(
            variant, id=f"{base.id}{variant.id[len(targeted.id):]}",
            inputs=_arc_difference(variant.inputs, _arc_difference(targeted.inputs, base.inputs)),
            reads=_arc_difference(variant.reads, _arc_difference(targeted.reads, base.reads)),
            outputs=_arc_difference(variant.outputs, _arc_difference(targeted.outputs, base.outputs)),
            guards=_guard_difference(variant.guards, _guard_difference(targeted.guards, base.guards)),
            provenance={k: v for k, v in variant.provenance.items() if k not in {"target", "effect", "targetId"}})

    def granted_abilities(self) -> None:
        """An activated ability a spell grants a target creature until end of turn (CR 613.1f):
        the cast has a variant per creature kind the target may be (its caster's, and the other
        player's when the candidates allow it), which leaves a `granted` token on the kind; the
        ability, walked as a piece of the creature's controller (who activates it, CR 113.6), is
        activated by a creature of that kind (its {T} taps it) and uses the token up. The tokens go
        at the cleanup step."""
        held: dict[tuple[str, str], list[tuple[str, list[str]]]] = defaultdict(list)
        for holder, granted in self.lent.items():
            for card, pieces in granted.items():
                held[(self.lent_by.get((holder, card), holder), card)].append((holder, pieces))
        for (caster, card), holders in sorted(held.items()):
            for t in [t for t in self.net.transitions.values() if t.kind == "cast" and t.side == caster
                      and t.card == card]:
                variants = []
                for holder, pieces in holders:
                    theirs = "" if holder == caster else ":theirs"
                    for kind in [k for (q, k) in sorted(self.net.kinds) if q == holder and k not in UNKNOWN_KINDS]:
                        for piece in pieces:
                            self.net.place(f"granted:{holder}:{piece}:{kind}", "rule", holder)
                        variants += [Transition(
                            f"{t.id}@granted:{kind}{'' if zone == 'bf' else '@' + zone}{theirs}", t.kind, t.side,
                            t.card, f"{t.label} -> {kind}", inputs=list(t.inputs),
                            reads=[*t.reads, (f"{zone}:{holder}:{kind}", const(1))], guards=list(t.guards),
                            outputs=[*t.outputs, *((f"granted:{holder}:{piece}:{kind}", const(1)) for piece in pieces)],
                            resets=list(t.resets), generic=t.generic, max_fires=t.max_fires,
                            provenance={**t.provenance, "granted": kind}) for zone in BATTLEFIELD_ZONES]
                if variants:
                    del self.net.transitions[t.id]
                    for variant in variants:
                        self.net.add(variant)
        for side, granted in self.lent.items():
            kinds = [kind for (q, kind) in sorted(self.net.kinds) if q == side and kind not in UNKNOWN_KINDS]
            for pieces in granted.values():
                for piece in pieces:
                    for t in [t for t in self.net.transitions.values() if t.card == piece and t.side == side]:
                        del self.net.transitions[t.id]
                        for kind in kinds:
                            mine = {f"{zone}:{side}:{piece}": f"{zone}:{side}:{kind}" for zone in BATTLEFIELD_ZONES}

                            self.net.place(f"granted:{side}:{piece}:{kind}", "rule", side)
                            self.net.add(Transition(
                                f"{t.id}@by:{kind}", t.kind, t.side, t.card, f"{t.label} by {kind}",
                                inputs=[*_renamed_arcs(t.inputs, mine), (f"granted:{side}:{piece}:{kind}", const(1))],
                                reads=_renamed_arcs(t.reads, mine), guards=list(t.guards),
                                outputs=_renamed_arcs(t.outputs, mine),
                                resets=list(t.resets), generic=t.generic, max_fires=t.max_fires,
                                provenance={**t.provenance, "grantedTo": kind}))

    def prowess(self) -> None:
        """Prowess (CR 702.108): each noncreature spell its controller casts gives each creature
        with it +1/+1 until end of turn, on its kind's `boostEot` and `toughEot` while one is on the
        battlefield. Run once every kind is registered (the derived ones included)."""
        kinds: dict[str, list[str]] = defaultdict(list)
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definitions.get(q, {}).get(str(info.get("base") or kind)) or \
                self.definitions.get(q, {}).get(str(info.get("card") or kind))
            if definition is not None and any(a.get("kind") == "prowess" for a in _keyword_abilities(definition)):
                kinds[q].append(kind)
        for t in self.net.transitions.values():
            side = str(t.side)
            definition = self.definitions.get(side, {}).get(str(t.card)) if t.kind == "cast" else None
            if definition is None or _is_type(definition, "Creature"):
                continue
            for kind in kinds.get(side, []):
                there = Lin(0.0, tuple((1.0, f"{zone}:{side}:{kind}", False) for zone in BATTLEFIELD_ZONES))
                t.outputs += [(f"boostEot:{side}:{kind}", Least(const(1.0), there)),
                              (f"toughEot:{side}:{kind}", Least(const(1.0), there))]

    def graveyard_entry(self, place: str, side: str, name: str, index: int, where: Any, sides: list[str],
                        optional: bool) -> None:
        """"Whenever a creature <filter> enters, (you may) return this from your graveyard to the
        battlefield attached to it": the trigger is split per creature kind of the watched sides
        that the filter accepts (`trig:...@kind`, `per_kind`); a kind it refuses fills nothing
        (`filtered`). `graveyard_enter_returns` builds the resolutions."""
        self.per_kind.add(place)
        self.filtered.add(place)
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definitions.get(q, {}).get(str(info.get("card")))
            if q not in sides or kind in UNKNOWN_KINDS or info.get("parents") or kind.startswith("stolen:") or \
                    definition is None or (where and not self.kind_accepts(definition, info, where)):
                continue
            self.net.place(f"{place}@{kind}", "event", side, f"{kind} enters")
        self.graveyard_entries.append((side, name, index, place, where, optional))

    def watch_enters(self) -> None:
        """Every "whenever a <filter> enters" trigger listens (`enter_listeners`) before any move
        is built, so a token a trigger makes fires the triggers read after it too; what enters is
        matched by its card types (`enters_signal`). "Whenever you play a land" listens to lands."""
        for side in ("me", "opponent"):
            for name, definition in self.definitions[side].items():
                rules = [r for r in definition.get("rules") or [] if isinstance(r, Mapping)]
                for index, rule in enumerate(rules):
                    if rule.get("kind") != "triggeredAbility" or _damage_lifegain(rule):
                        continue
                    event = rule.get("event") or {}
                    for item in (event.get("events") if event.get("kind") == "oneOf" else [event]) or []:
                        kind = item.get("kind") if isinstance(item, Mapping) else None
                        if kind not in {"landPlayed", "permanentEntered"}:
                            continue
                        places = self._enter_places(side, name, index, item, rule)
                        if rule.get("triggerZone") == "graveyard":
                            # it works while the card is in its owner's graveyard (CR 113.6k): one token per
                            # copy there
                            self.from_graveyard.update(places.values())
                        where = LAND_FILTER if kind == "landPlayed" else item.get("where")
                        for s, there in places.items():
                            self.enter_listeners[s].append((there, side, name, where))

    def trigger(self, side: str, name: str, index: int, rule: Mapping[str, Any]) -> None:
        """Enter triggers fold into the card's entering; step and event triggers get a token place
        the control net or the signalling transitions fill, and a transition that resolves it."""
        event = rule.get("event") or {}
        events = event.get("events") if event.get("kind") == "oneOf" else [event]
        dying = any(isinstance(e, Mapping) and e.get("kind") in LEAVE_EVENTS and
                    (e.get("object") or {}).get("kind") == "self" for e in events or [])
        self._dying = (side, name) if dying else None
        try:
            self._trigger(side, name, index, rule)
        finally:
            self._dying = None
        place = f"trig:{side}:{name}:{index}"
        if place in self.net.places and rule.get("condition") is None and \
                not (rule.get("declaration") or {}).get("decisions"):
            self.net.open_triggers.add(place)
        if dying:
            self.leaving_triggers.append((f"trig:{side}:{name}:{index}", side, name))

    def leaving_kinds(self) -> None:
        """A leave trigger of a card with several creature kinds that reads its own power or
        toughness (`bound:self:...`, "deals damage equal to its power"): its last-known value
        (CR 608.2h) is that of the kind that left. The trigger's place is split per kind
        (`trig:...@kind`, filled by `zone_change_signals`), and each move that resolves it gets a
        variant per kind reading that kind's power and toughness (its body, boosts and counters).
        Run once every kind exists, before `zone_change_signals`."""
        for place, side, name in self.leaving_triggers:
            self._per_leaving_kind(place, side, name)

    def _per_leaving_kind(self, place: str, side: str, name: str) -> None:
        if place not in self.net.places:
            return
        made = [t for t in self.net.transitions.values() if any(p == place for p, _ in t.inputs)]
        stats_places = {"bound:self:power", "bound:self:toughness"}

        def reads(t: Transition) -> bool:
            return any(stats_places & w.places() for _, w in [*t.inputs, *t.outputs]) or \
                any(stats_places & g.rhs.places() for g in t.guards)

        if not any(reads(t) for t in made):
            return
        own = [kind for (q, kind), info in sorted(self.net.kinds.items())
               if q == side and kind not in UNKNOWN_KINDS and info.get("card") == name]
        if len(own) == 1:
            # one kind: the trigger reads it, no split
            info = self.net.kinds[(side, own[0])]
            stats = {"bound:self:power": power_of(side, own[0], info),
                     "bound:self:toughness": toughness_of(side, own[0], info)}
            for t in made:
                t.inputs, t.outputs = _bind_arcs(t.inputs, stats), _bind_arcs(t.outputs, stats)
                t.guards = [replace(g, rhs=_bind_expr(g.rhs, stats)) for g in t.guards]
            return
        kinds = {kind: self.net.place(f"{place}@{kind}", "event", side, self.net.places[place].label) for kind in own}
        for watcher in self.watchers:
            if watcher["place"] == place and watcher["self"]:
                watcher["kinds"] = kinds
        for t in made:
            del self.net.transitions[t.id]
            for kind, split in kinds.items():
                info = self.net.kinds[(side, kind)]
                stats = {"bound:self:power": power_of(side, kind, info),
                         "bound:self:toughness": toughness_of(side, kind, info)}
                self.net.add(replace(
                    t, id=f"{t.id}@{kind}", label=f"{t.label} ({kind})",
                    inputs=[(split if p == place else p, w) for p, w in _bind_arcs(t.inputs, stats)],
                    outputs=_bind_arcs(t.outputs, stats), reads=list(t.reads),
                    guards=[replace(g, rhs=_bind_expr(g.rhs, stats)) for g in t.guards],
                    resets=list(t.resets), transfers=list(t.transfers),
                    provenance={**t.provenance, "left": kind}))

    def _trigger(self, side: str, name: str, index: int, rule: Mapping[str, Any]) -> None:
        from .graph import other

        event = rule.get("event") or {}
        events = event.get("events") if event.get("kind") == "oneOf" else [event]
        # an enter trigger's arcs fold into the move that brings the permanent in, which reads
        # them before it is there: what counts the permanent counts it too (`devotion`)
        self._entering = (side, name) if any(
            isinstance(e, Mapping) and e.get("kind") == "enterBattlefield" and (e.get("object") or {}).get("kind") == "self"
            for e in events or []) else None
        arcs = self.effect_arcs(side, name, index)
        self._entering = None
        plan = _event_card_plan(rule)
        if plan is None and any(node.get("kind") == "triggeringCard" for node in _walk_effects(rule.get("effects"))):
            # the card its event names, with effects the per-card resolution does not read
            self.net.unclassified["trigger:eventCard:effects"] += 1
        for item in events or []:
            kind = item.get("kind")
            obj = (item.get("object") or {}).get("kind")
            departure = _attached_departure(item)
            block: tuple[str, Any, bool] | None = None
            if kind == "enterBattlefield" and obj == "self":
                if rule.get("condition") is None and _mana_payments(rule) != ([], None):
                    # "when this enters, you may pay {1}. If you do, ...": the trigger waits (CR
                    # 603.3), and its controller pays or declines as it resolves
                    waiting = self.net.place(f"trig:{side}:{name}:{index}", "event", side, "enters")
                    self.etb[f"{side}:{name}"].append(([], [(waiting, const(1))], []))
                    self._trigger_moves(side, name, index, rule, item, waiting, "enters", arcs)
                    continue
                added = _mana_added(rule)
                if len(added) == 1:
                    # mana it adds as it enters (CR 106.4: it stays in the pool until the step ends)
                    arcs = (arcs[0], [*arcs[1], *_pool_arcs(side, added[0][1])], arcs[2])
                elif added:
                    # one mana of a colour chosen as it resolves: the entering leaves the trigger
                    # waiting (`trig:`, put on the stack before its controller acts, CR 603.3),
                    # and one resolution per colour adds that mana (as an "any colour" mana
                    # ability has one move per colour)
                    arcs = (arcs[0], [*arcs[1], (self._enter_mana(side, name, index, added), const(1))], arcs[2])
                condition = rule.get("condition")
                if condition is None:
                    self.etb[f"{side}:{name}"].append(arcs)
                elif (check := _events_this_turn(condition, side)) is not None:
                    self.etb_if[f"{side}:{name}"].append((arcs, check))
                else:
                    # a condition the net does not read: the trigger may do nothing
                    self.net.unclassified[f"condition:{condition.get('kind')}"] += 1
                    self.etb_if[f"{side}:{name}"].append((arcs, (f"unread:{side}:{name}:{index}", 1.0)))
                continue
            # "whenever a player ...": the Engine says it with the event's own flag (`anyPlayer`)
            player = "anyPlayer" if item.get("anyPlayer") else (item.get("player") or {}).get("kind")
            sides = [other(side)] if player in {"opponent", "opponentsOf"} else \
                [side, other(side)] if player in {"eachPlayer", "anyPlayer"} or _any_controller(item) else [side]
            if kind == "spellCast" and isinstance(item.get("targets"), Mapping):
                # "whenever a player casts a spell that targets only this creature": read on the
                # casts aimed at its kind (`copies_for_each_target`), not as a place
                if _copies_for_each_target(rule) is None:
                    self.net.unclassified["trigger:spellCast:targets"] += 1
                else:
                    self.target_cast_triggers.append((side, name, sides, item, rule))
                continue
            if kind == "stepBegan":
                step = ENGINE_STEPS.get(str(item.get("step")), str(item.get("step")))
                label = f"step:{step}"
            elif kind in {"spellCast", "landPlayed"} or (kind == "permanentEntered"):
                label = None
            elif kind in LEAVE_EVENTS and not item.get("damagedBySourceThisTurn"):
                label = "dies" if kind == "permanentDied" else "leaves the battlefield"
            elif kind in PLAYER_EVENTS:
                label = PLAYER_EVENTS[kind]
                if item.get("opponentOfSourceController"):
                    sides = [other(side)]
            elif kind == "declaredAttacker" and obj == "self":
                label = "attacks"
            elif kind == "combatDamageToPlayer" and (item.get("source") or {}).get("kind") == "self":
                label = "deals combat damage to a player"
            elif kind == "attachedPermanentDied":
                label = "the creature it is attached to dies"
            elif departure is not None:
                label = "the creature it is attached to leaves"
            elif (block := _block_event(item)) is not None and _counterpart_as_player(rule.get("effects")):
                label = "becomes blocked" if block[0] == "blockedBy" else "blocks"
            elif kind == "permanentDealtDamage" and obj == "self" and not item.get("firstTimeEachTurn"):
                label = "is dealt damage"
            elif _destroys_damaged(rule):
                continue  # read as its kind's keyword in combat (`DESTROYS_DAMAGED`)
            elif kind == "sagaChapterReached" and obj == "self":
                chapters = {int(_number(c.get("value"))) for c in item.get("chapters") or [] if isinstance(c, Mapping)}
                label = "chapter " + ", ".join(str(c) for c in sorted(chapters))
            else:
                self.net.unclassified[f"trigger:{kind}"] += 1
                continue
            place = self.net.place(f"trig:{side}:{name}:{index}", "event", side, label or str(kind))
            attached = kind == "attachedPermanentDied" or departure is not None
            per_card = plan is not None and obj != "self" and (attached or kind in LEAVE_EVENTS)
            if per_card:
                # it acts on the card that left: one trigger place per card (`card_trigger`)
                self.card_triggers[place] = {"side": side, "card": name, "index": index, "plan": plan}
            if attached:
                zones = self.attached_zones.setdefault(place, set())
                first = not zones
                if first:
                    self.attached_deaths.append((place, side, name))  # `attached_death_signals`
                zones.update(departure or ("gy",))
                if per_card or not first:
                    continue  # its resolution is per card, or made with the first event read
            places = {s: place for s in sides}
            if kind in {"declaredAttacker", "combatDamageToPlayer"}:
                self.combat_triggers.append((place, side, name, str(kind)))
            elif block is not None:
                self.block_triggers.append((place, side, name, block))
            elif kind in PLAYER_EVENTS:
                for s in sides:
                    self.listeners[f"{kind}:{s}"].append((place, side, name))
            elif kind == "spellCast":
                for s in sides:
                    self.listeners[f"spellCast:{s}"].append((place, side, name))
                if item.get("where"):
                    self.cast_filters[place] = item["where"]  # the spells it watches (`cast_signal`)
            elif kind in {"landPlayed", "permanentEntered"}:
                # listening since `watch_enters` (a graveyard trigger zone, `from_graveyard`, too)
                from .walker import _types_in

                places = self._enter_places(side, name, index, item, rule)
                creature_event = kind != "landPlayed" and "Land" not in _types_in(item.get("where"))
                if place in self.from_graveyard and creature_event and _returns_self_attached(rule):
                    if item.get("anyController"):
                        sides = [side, other(side)]
                    optional = _optional(rule) or any(isinstance(e, Mapping) and e.get("kind") == "optionalEffects"
                                                      for e in rule.get("effects") or [])
                    self.graveyard_entry(place, side, name, index, item.get("where"), sides, optional)
                    continue  # resolved by `graveyard_enter_returns`, once the casts made the attachments
            elif attached:
                pass  # registered above
            elif kind == "permanentDealtDamage":
                self.damage_triggers.append((place, side, name, item))  # `damage_signals`
            elif kind == "sagaChapterReached":
                self.saga_chapters[(side, name)] += [(chapter, place) for chapter in sorted(chapters)]  # `sagas`
            elif kind in LEAVE_EVENTS:
                watched = None if obj == "self" else \
                    ([other(side)] if player in {"opponent", "opponentsOf"} else [side] if player in {"controllerOf", "you"}
                     else [side, other(side)])
                self.watchers.append({"place": place, "side": side, "card": name, "self": obj == "self",
                                      "sides": watched, "where": item.get("where"), "another": bool(item.get("excludeSource")),
                                      "died": kind == "permanentDied"})
                if per_card:
                    continue
            inputs, outputs, picks = arcs
            # an effect on "that creature's controller": the trigger of each player's creature
            # entering (its own place) does it to that player only
            aimed = (self._event_arcs.get(f"ability:{side}:{name}:{index}") or []) if len(set(places.values())) > 1 else []
            whose: dict[str, str] = {}
            for s, there in places.items():
                whose.setdefault(there, s)
            for there, s in whose.items():
                kept = [arc for arc in outputs if not any(arc is a for _, a in aimed)
                        or any(arc is a for o, a in aimed if o == s)]
                self._trigger_moves(side, name, index, rule, item, there, label, (inputs, kept, picks),
                                    "" if there == place else f":{s}")

    def _trigger_moves(self, side: str, name: str, index: int, rule: Mapping[str, Any], item: Mapping[str, Any],
                       place: str, label: str | None, arcs: tuple[list[tuple[str, Expr]], list[tuple[str, Expr]],
                                                                    list[tuple[Mapping[str, Any], str, str]]],
                       suffix: str = "") -> None:
        """The moves that resolve a trigger waiting on `place`: its effects (a variant per target,
        player and payment), declining it, its condition failing."""
        kind = item.get("kind")
        inputs, outputs, picks = arcs
        t = Transition(
            f"trigger:{side}:{name}:{index}{suffix}", "trigger", side, name, f"{name} trigger ({label or kind})",
            inputs=[(place, const(1)), *inputs], outputs=list(outputs),
            provenance={"card": name, "ability": index, "path": f"rules[{index}].event",
                        **({"optional": True} if _optional(rule) else {})},
        )
        self.self_pumps(t, side, name, rule)  # "this creature gets +N/+N": on its own kind
        returns = _delayed_return_step(rule)
        if returns is not None:
            # "return it to its owner's hand at the beginning of the next end step": owed
            # until that step comes (`delayed_return_moves`)
            self.delayed_returns.add((side, name, returns))
            t.outputs.append((self.net.place(f"returns:{side}:{name}:{returns}", "rule", side), const(1)))
        counted = _creature_count_guards(rule.get("condition"), side)
        if counted is not None:
            # "if <a player> controls no creatures" (an intervening if, CR 603.4): the trigger
            # resolves only while it holds, and otherwise does nothing
            t.guards += counted[0]
            self.net.add(Transition(
                f"{t.id}:unmet", "trigger", side, name, f"{name} trigger (its condition fails)",
                inputs=[(place, const(1))], guards=counted[1],
                provenance={"card": name, "ability": index, "path": f"rules[{index}].condition"}))
        from .cast_profile import _walk

        attach = [node for node in _walk(rule.get("effects")) if node.get("kind") == "attachPermanent"
                  and (node.get("attachment") or {}).get("kind") == "self"]
        if attach:
            t.outputs += self._attach_request(side, name)  # an Equipment's "attach this to it"
        if attach and kind == "permanentEntered" and (side, name) in self.net.equipment and \
                all((node.get("to") or {}).get("kind") == "observedEventObject" for node in attach):
            self.attach_to_entered(t, place, side, name, index, item.get("where"), _optional(rule))
        if _optional(rule):
            # "you may (pay to) ...": the trigger resolves doing nothing when its controller declines
            self.net.add(Transition(
                f"trigger:{side}:{name}:{index}{suffix}:declined", "trigger", side, name,
                f"{name} trigger declined", inputs=[(place, const(1))],
                provenance={"card": name, "ability": index, "path": f"rules[{index}].effects", "declined": True},
            ))
        fixed, number = _mana_payments(rule)
        for cost in fixed:
            # mana paid as it resolves (CR 118.12), made then: without it, only declining is left
            paid, generic = self.mana_cost_arcs(side, cost)
            t.inputs += paid
            if generic is not None:
                before = t.generic[1].constant() if t.generic is not None else 0.0
                t.generic = (side, const((before or 0.0) + (generic[1].constant() or 0.0)))
        if number is not None:
            self._pay_chosen_number(t, side, number, picks)
            if side == "me" or any(_with_number(pick, number, 0) != pick for pick, _, _ in picks):
                return
        # mana a trigger adds (CR 106.4: it stays in the pool until the step ends), one
        # transition per colour of an "any colour" choice
        colored = [t] if not (added := _mana_added(rule)) else [Transition(
            f"{t.id}{'' if choice is None else ':' + choice}", t.kind, t.side, t.card, t.label,
            inputs=list(t.inputs), reads=list(t.reads), guards=list(t.guards), generic=t.generic,
            outputs=[*t.outputs, *_pool_arcs(side, units)],
            provenance=dict(t.provenance)) for choice, units in added]
        amount = EVENT_AMOUNTS.get(str(kind))
        for one in colored:
            for transition in self.expand_picks(one, picks):
                for aimed in self.player_variants(transition, side, name):
                    for countered in self.counter_variants(aimed, side, rule):
                        for moved in self._leaves_itself(countered, side, name, rule):
                            self.net.add(self._event_amount(moved, place, amount))

    def _pay_chosen_number(self, t: Transition, side: str, number: str,
                           picks: list[tuple[Mapping[str, Any], str, str]]) -> None:
        """"You may pay {X}. When you do, return target creature card with mana value X ...": one
        move per X some card the trigger may pick asks for, paying X. An X read elsewhere (an
        amount) is not: its controller only declines (the opponent keeps the unpaid move, which
        does at least as much)."""
        asking = [edge for edge, _, _ in picks if _with_number(edge, number, 0) != edge]
        if not asking:
            self.net.unclassified["trigger:paysChosenNumber"] += 1
            return
        for n in range(MAX_CHOSEN + 1):
            bound = [(_with_number(edge, number, n), source, target) for edge, source, target in picks]
            wanted = [edge for edge, _, _ in bound if edge not in [e for e, _, _ in picks]]
            if not all(any(self._matches(definition, edge.get("filter")) for definition in
                           self.definitions.get(str(edge.get("from")).split(":")[1], {}).values()) for edge in wanted):
                continue  # no card asks for this X
            paid = replace(t, id=f"{t.id}:n{n}", label=f"{t.label} (pays {n})", inputs=list(t.inputs),
                           outputs=list(t.outputs), guards=list(t.guards), reads=list(t.reads),
                           generic=(side, const(float(n))) if n else t.generic,
                           provenance={**t.provenance, "chosen": n})
            for made in self.expand_picks(paid, bound):
                self.net.add(made)
            # with no card of this mana value to pick, another X is still there to pay
            self.net.transitions.pop(f"{paid.id}:nothing", None)

    def _leaves_itself(self, t: Transition, side: str, name: str, rule: Mapping[str, Any]) -> list[Transition]:
        """A trigger that returns its own permanent to its owner's hand, or exiles it (`self`): one
        variant per place the permanent may be in, and one that does nothing once it has left the
        battlefield (CR 400.7). Where it is is no choice (`forced_triggers`). Not read: a card
        that returns after its exile, a trigger on its own leaving (it is in another zone)."""
        moves = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)
                 and e.get("kind") in {"returnToOwnersHand", "exilePermanent"}
                 and (e.get("permanent") or e.get("object") or {}).get("kind") == "self"]
        if not moves:
            return [t]
        if self._dying is not None or name in self.pieces[side] or any(e.get("bind") or e.get("until") for e in moves):
            self.net.unclassified["trigger:leavesItself"] += 1
            return [t]
        definition = self.definitions[side][name]
        creature = (side, name) in self.net.kinds
        gone = [(f"perms:{side}", const(1)), *([(f"creatures:{side}", const(1))] if creature else []),
                *([(f"lands:{side}", const(1))] if _is_type(definition, "Land") else [])]
        to = [(f"exile:{side}", const(1))] if moves[0]["kind"] == "exilePermanent" else \
            [(self.net.place(f"hand:{side}:{name}", "card", side), const(1)), (f"hand:{side}", const(1))]
        return [
            *(replace(t, id=f"{t.id}~self:{zone}", inputs=[*t.inputs, (f"{zone}:{side}:{name}", const(1)), *gone],
                      outputs=[*t.outputs, *to], reads=list(t.reads), guards=list(t.guards),
                      provenance={**t.provenance, "leaves": name})
              for zone in (SACRIFICE_ZONES if creature else ("bf", "tapped"))),
            replace(t, id=f"{t.id}~self:gone", inputs=list(t.inputs), outputs=list(t.outputs), reads=list(t.reads),
                    guards=[*t.guards, self._presence_guard(side, name, False)], provenance=dict(t.provenance))]

    def _enter_places(self, side: str, name: str, index: int, item: Mapping[str, Any],
                      rule: Mapping[str, Any]) -> dict[str, str]:
        """"Whenever a creature (a land, a <filter>) enters": the players whose permanents entering
        it watches, each with the trigger place it feeds. Under anyone's control (`anyController`,
        or a graveyard trigger's) both players; a trigger whose effect is on "that creature's
        controller" has a place per player (`{place}:{player}` for the other one), so each does
        its effect to the right player."""
        from .graph import other

        player = (item.get("player") or {}).get("kind")
        graveyard = rule.get("triggerZone") == "graveyard"
        sides = [other(side)] if player in {"opponent", "opponentsOf"} else \
            [side, other(side)] if player in {"eachPlayer", "anyPlayer"} or _any_controller(item) or \
            graveyard and item.get("anyController") else [side]
        place = self.net.place(f"trig:{side}:{name}:{index}", "event", side, str(item.get("kind")))
        split = len(sides) > 1 and _on_event_controller(rule.get("effects"))
        return {s: place if s == side or not split else
                self.net.place(f"{place}:{s}", "event", side, f"{item.get('kind')} ({s})") for s in sides}

    def lost_players_triggers(self) -> None:
        """A player who lost has left the game with everything they control (CR 800.4a): their
        triggered abilities no longer resolve. Losses are state-based actions, checked before any
        trigger, so a creature dying in the damage that kills its opponent does not drain its
        controller through the loser's trigger."""
        for t in self.net.transitions.values():
            if t.kind == "trigger" and t.side in self.net.players:
                t.guards = [*t.guards, Guard(f"Lost:{t.side}", "<=", const(0))]

    def forced_triggers(self) -> None:
        """A triggered ability with nothing to choose (one way to resolve it: no target, no
        "you may", no mode) resolves without its controller's say: its transition is urgent, so
        no search can leave it pending (an opponent's "when this dies, each player loses 4 life"
        hits me in the middle of my turn; my own "when this dies, I lose 2" costs me even when a
        plan would rather skip it). It resolves after the state-based actions (CR 704.3: they are
        checked before any player would get priority, so before each trigger resolves): a creature
        the trigger before left without toughness is gone, an Aura with no creature too. Run last,
        once every transition exists."""
        consumers: dict[str, list[Transition]] = defaultdict(list)
        for t in self.net.transitions.values():
            for place, _ in t.inputs:
                if place.startswith("trig:"):
                    consumers[place].append(t)
        for ts in consumers.values():
            ts = [t for t in ts if not t.provenance.get("noTarget")]  # its no-target removal waits on none
            # the card a discard takes (`_named_discards`) is no choice of the trigger's: the
            # discarding player's, which the net leaves to the hand's order
            # (nor is the place its own permanent leaves from: `_leaves_itself`)
            if len({t.id.split("~discard:", 1)[0].split("~self:", 1)[0] for t in ts}) == 1 and \
                    all(t.kind == "trigger" and t.id.startswith("trigger:") for t in ts):
                for t in ts:
                    t.urgent = True
        for ts in consumers.values():
            for t in ts:
                if t.urgent and t.kind == "trigger":
                    t.priority = min(t.priority, AFTER_CHECKS)

    def event_objects_kept(self) -> None:
        """A trigger that moves the card its event names acts on that object only: once it left
        the zone it was put into, the trigger does nothing, even if the card is back there since
        (a new object, CR 400.7) or another card of that name is (CR 603.10a, 608.2h).

        The net counts cards by name, so beside each such trigger place (`event_objects`) it
        counts the cards still there that the waiting triggers name (`there:`): one per card put
        there with a trigger set off, never more than the triggers waiting (once all are resolved
        or declined, none is awaited). Resolving takes one; so does any other move that takes a
        card of that name away. When there are others of that name, the trigger's controller takes
        another one first where the choice is theirs; the other player, and a move of mine with no
        card to choose (a trigger that names its own), take an awaited one. Run once every move is
        built."""
        for at, (side, zone) in self.event_objects.items():
            there = self.net.place(f"there:{at.partition(':')[2]}", "event", side,
                                   f"{self.net.places[at].label}: still there")
            for t in self.net.transitions.values():
                chosen = not t.urgent and (t.kind != "trigger" or "picks" in t.provenance)
                put = int(sum(w.constant() or 1.0 for p, w in t.outputs if p == zone))
                fired = [w for p, w in t.outputs if p == at][:put]
                if any(p == at for p, _ in t.inputs):
                    if not t.provenance.get("declined"):
                        t.inputs.append((there, const(1)))
                    elif t.urgent:  # it does nothing: its card is gone
                        t.guards = [Guard(there, "<=", const(0)) if g.place == zone else g for g in t.guards]
                    else:  # no more cards awaited than triggers left
                        t.inputs.append((there, Lin(1.0, ((1.0, there, False), (-1.0, at, False)))))
                elif taken := [w for p, w in t.inputs if p == zone]:
                    amount = Lin(sum(w.const for w in taken if isinstance(w, Lin)),
                                 tuple(term for w in taken if isinstance(w, Lin) for term in w.terms))
                    if not all(isinstance(w, Lin) for w in taken):
                        if side == "me":  # an amount not read here: all of mine, none of the opponent's
                            t.inputs.append((there, tokens(there)))
                    elif t.side == side and (chosen or side != "me"):
                        t.inputs.append((there, Lin(amount.const, (
                            *amount.terms, (1.0, there, False), (-1.0, zone, False)))))
                    else:
                        t.inputs.append((there, Least(amount, tokens(there))))
                if zone in t.resets or any(source == zone for source, _ in t.transfers):
                    t.resets.append(there)
                t.outputs += [(there, Least(const(1), w)) for w in fired]

    def own_trigger_order(self) -> None:
        """My triggers put on the stack at once resolve in the order I choose (CR 603.3b): in my
        main phases, while one of them asks me something (a "you may", a target: a move of mine),
        those with nothing to choose are moves too (`~ordered`) instead of resolving first.

        The net keeps no order of the stack, so the choice is only there while it is certain that
        none of the forced triggers came after one that asks (it would be above it, CR 405.5):
        `trigAged` marks that a trigger resolved while one that asks was left waiting, and
        `trigLate` that a forced one was set off since; then the forced ones go first, as they do
        outside my main phases. Run last, once every guard is known. For my side only: the
        opponent's forced triggers resolve first."""
        side = "me"
        asking: dict[str, bool] = {}
        forced: list[Transition] = []
        for t in self.net.transitions.values():
            for place, _ in t.inputs:
                if place.startswith(f"trig:{side}:") and t.kind == "trigger" and not t.provenance.get("noTarget"):
                    asking[place] = asking.get(place, False) or not t.urgent
                    if t.urgent:
                        forced.append(t)
        asks = sorted(p for p, asked in asking.items() if asked)
        waits = {p for p, asked in asking.items() if not asked}
        forced = [t for t in forced if any(p in waits for p, _ in t.inputs)]
        if not asks or not forced:
            return
        aged = self.net.place("trigAged", "rule", side, conserved=False)
        late = self.net.place("trigLate", "rule", side, conserved=False)
        window = sorcery_window(side)
        waiting = tuple((1.0, p, False) for p in asks)
        for t in list(self.net.transitions.values()):
            taken = sum(w.constant() or 1.0 for p, w in t.inputs if p in asks)
            if any(p in waits for p, _ in t.outputs):
                # a forced trigger set off: by what a trigger did (a death it caused comes with the
                # others of the same check), or by any other move while one that asks waits
                older = ((1.0, aged, False),) if t.urgent and t.kind != "trigger" else waiting
                already = () if taken else ((-BIG_GUARD, late, False),)  # taking one spends the mark
                t.outputs.append((late, Least(const(1), Lin(-taken if older is waiting else 0.0,
                                                            (*older, *already), floor=0.0))))
            if t.kind == "trigger" or taken:
                t.resets.append(aged)
                t.outputs.append((aged, Least(const(1), Lin(-taken, waiting, floor=0.0))))
            if taken:
                t.resets.append(late)
        rest = tuple((-1.0, p, False) for p in asks[1:])
        for t in forced:
            self.net.add(replace(
                t, id=f"{t.id}~ordered", urgent=False, priority=0, inputs=list(t.inputs), outputs=list(t.outputs),
                resets=list(t.resets), transfers=list(t.transfers), provenance=dict(t.provenance),
                reads=[*t.reads, (window, const(1))],
                guards=[*t.guards, Guard(asks[0], ">=", Lin(1.0, rest, floor=-BIG_GUARD), ORDER),
                        Guard(late, "<=", const(0), ORDER)]))
            # by itself: none that asks waits, or it is late, or this is no main phase of mine
            t.guards.append(Guard(asks[0], "<=", Lin(BIG_GUARD, (
                *rest, (BIG_GUARD, late, False), (-BIG_GUARD, window, False)), floor=-BIG_GUARD), ORDER))

    def _event_amount(self, t: Transition, place: str, amount: str | None) -> Transition:
        """A trigger that reads its event's value ("whenever you gain life, ... that much") takes
        it from a place the event fills with that value beside the trigger's token (`player_signals`):
        the trigger spends what is there. Two copies of the listener: the first takes all of it."""
        placeholder = f"bound:event:{amount}"
        if amount is None or not any(placeholder in w.places() for _, w in [*t.inputs, *t.outputs]):
            return t
        pooled = self.net.place(f"{place}:amount", "event", t.side)
        self.event_amounts[place] = pooled
        stats = {placeholder: tokens(pooled)}
        t.inputs = [*_bind_arcs(t.inputs, stats), (pooled, tokens(pooled))]
        t.outputs = _bind_arcs(t.outputs, stats)
        return t

    def draw_signals(self) -> None:
        """Each card a player draws (CR 121.2) fires the triggers that listen to that player's
        draws: one token per copy of the listening card on the battlefield. Every draw move gets
        it, whichever pass made it (an unseen card, a known top card), and once. Run last."""
        for t in self.net.transitions.values():
            if t.kind != "draw" or t.side not in self.net.players:
                continue
            fed = self.signal(f"cardDrawn:{t.side}")
            if not {p for p, _ in fed} & {p for p, _ in t.outputs}:
                t.outputs += fed

    def player_signals(self) -> None:
        """A player's life gain (each event, CR 119.9) and discard (each card discarded, CR
        701.9a) fire the triggers that listen to that player: one token per copy of the
        listening card on the battlefield, per card discarded. Draws: `draw_signals`."""
        for t in self.net.transitions.values():
            for side in self.net.players:
                gained = [w for p, w in t.outputs if p == f"lifeGained:{side}" and w.constant() != 0]
                if gained:
                    t.outputs += self.signal(f"lifeGained:{side}")
                    # the value, while a listener is there to take it (its trigger token's place)
                    t.outputs += [(self.event_amounts[place], Least(w, Lin(0.0, tuple((1e6, p, h) for _, p, h in self.on_battlefield(s, card).terms))))
                                  for place, s, card in self.listeners.get(f"lifeGained:{side}", [])
                                  if place in self.event_amounts for w in gained]
                for p, w in list(t.outputs):
                    if p != f"discarded:{side}":
                        continue
                    cards = w.constant() if w.constant() is not None else \
                        w.a.constant() if isinstance(w, Least) else None
                    if cards != 0:
                        t.outputs += [(place, Lin(0.0, tuple((c * (cards or 1.0), q, h) for c, q, h in weight.terms)))
                                      if isinstance(weight, Lin) else (place, weight)
                                      for place, weight in self.signal(f"playerDiscardedCard:{side}")]

    def combat_signals(self) -> None:
        """A creature's own combat triggers (CR 508.1m: when it attacks; CR 510.3a: when it deals
        combat damage to a player) get a token from its attack, from each of its unblocked
        hits (one per combat damage step) and from a strike that tramples over its blockers
        (when the excess is not 0); its block triggers from the blocks (`block_signals`)."""
        for place, side, name, event in self.combat_triggers:
            for t in self.net.transitions.values():
                if t.side != side or t.card != name:
                    continue
                if event == "declaredAttacker" and t.kind == "attack" or \
                        event == "combatDamageToPlayer" and t.kind == "hit" and t.id.startswith(f"hit:{side}:"):
                    t.outputs.append((place, const(1)))
                elif event == "combatDamageToPlayer" and t.kind == "strike":
                    # a blocked trampler's excess, or what it tramples over several blockers
                    excess = [w for p, w in t.outputs if p.startswith("lifeLost:") and p != f"lifeLost:{side}"]
                    if excess:
                        t.outputs.append((place, Least(const(1), excess[0])))
        self.block_signals()

    def block_signals(self) -> None:
        """A creature's own block triggers (`_block_event`) get tokens from the blocks: "whenever
        this becomes blocked by a creature" one per creature blocking it (CR 509.3d), from the
        first block (one creature, two with menace) and from each creature that joins it
        (`#help`), "by one or more" once, from the first block; "whenever this blocks" one per
        creature of the card that blocks. A filter on the
        other creature counts only the blockers (or the attacker) it accepts."""
        for place, side, name, (role, where, once) in self.block_triggers:
            for t in self.net.transitions.values():
                if t.kind != "block":
                    continue
                attacker = next((p.split(":", 2) for p, _ in (*t.inputs, *t.reads)
                                 if p.startswith(("atk:", "blockedKind:"))), None)
                if attacker is None:
                    continue
                _, p, a = attacker
                blockers = [(p_b.split(":", 2)[1], p_b.split(":", 2)[2], w.constant() or 0.0)
                            for p_b, w in t.inputs if p_b.startswith("bf:")]
                if role == "blockedBy":
                    if p != side or self.net.kinds.get((p, a), {}).get("card") != name:
                        continue
                    count = sum(n for q, b, n in blockers if self._block_partner(q, b, where))
                    if once:
                        count = min(count, 0.0 if t.id.endswith("#help") else 1.0)
                else:
                    count = sum(n for q, b, n in blockers if q == side and
                                self.net.kinds.get((q, b), {}).get("card") == name)
                    count = count if self._block_partner(p, a, where) else 0.0
                if count:
                    t.outputs.append((place, const(count)))

    def _block_partner(self, side: str, kind: str, where: Any) -> bool:
        """Whether the creature of `kind` passes a block trigger's filter on the other creature
        (no filter: any creature; a kind no list defines: only with no filter)."""
        if not where:
            return True
        info = self.net.kinds.get((side, kind), {})
        definition = self.definitions.get(side, {}).get(str(info.get("card") or kind))
        return definition is not None and self.kind_accepts(definition, info, where)

    def _copies_of(self, side: str, card: str) -> list[str]:
        """The kinds of `side`'s creatures that have the abilities of `card`: its own kind, those
        derived from it (a keyword it gained, counters it entered with) and its token copies (CR
        707.2), not one that lost its abilities. A noncreature card is its own only one."""
        out = [card]
        for (q, kind), info in sorted(self.net.kinds.items()):
            if q != side or kind == card or info.get("blank"):
                continue
            root = lineage(kind, info)[-1]
            while (made := self.net.kinds.get((q, root), {}).get("uncounted")) is not None:
                root = lineage(made, self.net.kinds[(q, made)])[-1]
            if root == card or self.net.kinds.get((q, root), {}).get("copyOf") == card:
                out.append(kind)
        return out

    def zone_change_signals(self) -> None:
        """A permanent leaving the battlefield fires the dies / leaves triggers that watch it.

        Read once every transition is built, from its arcs: a transition that takes a permanent
        off a side's count (`perms`, not given back) moves the permanent it consumes from a
        battlefield place (or, for a combat death, the creature whose damage it reads) to the
        zone its outputs name: the graveyard (a creature there "dies"; a token too), exile, hand
        or library. Each trigger watching that permanent gets a token: its own trigger (one per
        leaving copy) or a watcher (one per copy of the watching card in play; "another" leaves
        the watcher out when it is the one leaving)."""
        if not self.watchers:
            return
        watching: dict[tuple[str, str, int], list[str]] = {}  # `_copies_of`, by the kinds made so far
        for t in list(self.net.transitions.values()):
            for side, kind, zone in self._leaving(t):
                info = self.net.kinds.get((side, kind))
                card = str(info.get("card")) if info and info.get("card") else kind
                creature = info is not None or _is_type(self.definitions.get(side, {}).get(card, {}), "Creature")
                died = zone == "gy" and creature
                for w in self.watchers:
                    if w["died"] and not died:
                        continue
                    leaving_self = side == w["side"] and card == w["card"]
                    if w.get("bare") and info is not None and (info.get("counted") or 0) * (1 if w["bare"] == "+1/+1" else -1) > 0:
                        continue  # it had +1/+1 counters (undying) or -1/-1 counters (persist) on it
                    if w["self"]:
                        if leaving_self:  # split per kind when it reads the kind that left
                            t.outputs.append(((w.get("kinds") or {}).get(kind, w["place"]),
                                              self._died_bare(side, kind, w["bare"]) if w.get("bare") else const(1)))
                        continue
                    where, counter = _counter_filter(w["where"])
                    if side not in w["sides"] or not self._watched(side, card, creature, where):
                        continue
                    # the watcher's copies there as the event began: those that died with it in
                    # the same check too (`dying:`, CR 603.10a)
                    key = (w["side"], w["card"], len(self.net.kinds))
                    copies = watching.get(key) or watching.setdefault(key, self._copies_of(*key[:2]))
                    presence: Expr = Lin(-1.0 if (w["another"] and side == w["side"] and kind in copies) else 0.0,
                                         tuple((1.0, f"{z}:{w['side']}:{k}", False)
                                               for k in copies for z in (*BATTLEFIELD_ZONES, "dying")
                                               if k == w["card"] and z != "dying" or f"{z}:{w['side']}:{k}" in self.net.places),
                                         floor=0.0)
                    if counter is not None:
                        # "a creature with a counter on it": its kind's counters (`ctr:`, `mctr:`)
                        held = f"{'ctr' if counter == '+1/+1' else 'mctr'}:{side}:{kind}"
                        if held not in self.net.places:
                            continue
                        presence = Least(presence, Lin(0.0, ((BIG_GUARD, held, False),), floor=0.0))
                    fired = w["place"]
                    if fired in self.card_triggers:
                        # it acts on the card that left: none for a token (it ceases to exist)
                        if info is not None and (info.get("token") or not info.get("cardCopy")):
                            continue
                        fired = self.card_trigger(fired, side, card, zone)
                        if fired is None:
                            continue
                    t.outputs.append((fired, presence))
                    t.provenance = {**t.provenance, "fires": [*t.provenance.get("fires", []), fired]}

    def _died_bare(self, side: str, kind: str, counter: str) -> Expr:
        """One when the creature of `kind` that dies has no `counter` on it (undying, persist): the
        counters an effect put are counted per kind (`ctr:`, `mctr:`), so with several of the kind
        there, which one holds them is not known. Mine is then taken to hold one, the opponent's not
        to: the case that is worse for me."""
        held = f"{'ctr' if counter == '+1/+1' else 'mctr'}:{side}:{kind}"
        if held not in self.net.places:
            return const(1)
        if side == "me":
            return Unless(held, const(1))
        places = [*in_play_places(self.net, side, kind), *(p for p in (f"dying:{side}:{kind}",) if p in self.net.places)]
        there = tuple((BIG_GUARD, p, False) for p in places)
        return Least(const(1), Lin(1.0 - BIG_GUARD, (*there, (-1.0, held, False)), floor=0.0))

    def damage_signals(self) -> None:
        """"Whenever this creature is dealt damage" (CR 120.3, 603.2): a token on its trigger
        place from each move that deals damage to a creature of its card's kinds on its side:
        combat strikes and assigned shares and fights (marked on `dmg:`), pings and burn (marked,
        or lethal: the variant that takes the creature away), damage to each creature (its fates).
        A `combatOnly` trigger reads only combat damage (`strike`), a `noncombatOnly` one the rest.
        Damage of 0 is no damage dealt (CR 120.8). Run once every move that deals damage is built."""
        for place, side, card, event in self.damage_triggers:
            kinds = {kind for (s, kind), info in self.net.kinds.items()
                     if s == side and str(info.get("card") or kind) == card}
            for t in list(self.net.transitions.values()):
                combat = t.kind == "strike"
                if event.get("combatOnly") and not combat or event.get("noncombatOnly") and combat:
                    continue
                dealt = self._damage_dealt(t, side, kinds)
                if dealt is not None:
                    t.outputs.append((place, dealt))
                    t.provenance = {**t.provenance, "fires": [*t.provenance.get("fires", []), place]}

    def _damage_dealt(self, t: Transition, side: str, kinds: set[str]) -> Expr | None:
        """One when `t` deals damage to a creature of `kinds` of `side` (at most one per move;
        read on the amount when it may be 0), else None."""
        for place, weight in t.outputs:
            zone, _, rest = place.partition(":")
            q, _, kind = rest.partition(":")
            if zone == "dmg" and q == side and kind in kinds:
                amount = weight.constant()
                if amount is not None:
                    return const(1) if amount > 0 else None
                return Least(const(1), weight)
        target = t.provenance.get("target")
        if t.provenance.get("effect") == "dealDamage" and target in kinds and \
                any(p.split(":", 1)[0] in BATTLEFIELD_ZONES and p.split(":", 2)[1:] == [side, str(target)]
                    for p, _ in t.inputs):
            return const(1)  # lethal: the creature it takes away was dealt the damage
        if any(t.id.startswith(f"swept:{side}:{kind}:{fate}") for kind in kinds for fate in ("dies", "finished")):
            return const(1)  # damage to each creature, lethal
        return None

    def sagas(self) -> None:
        """Sagas (CR 714): `lore:side:Saga:n` counts the Sagas of a kind with n lore counters. One
        enters with a counter (its chapter 1 triggers); each precombat main phase of its
        controller adds one (the next chapter triggers); once its last chapter has triggered and
        left the stack, it is sacrificed (CR 714.4)."""
        for (side, name), chapters in sorted(self.saga_chapters.items()):
            definition = self.definitions.get(side, {}).get(name) or {}
            final = max([int(_number((rule.get("finalChapter") or {}).get("value")))
                         for rule in definition.get("rules") or [] if isinstance(rule, Mapping)
                         and rule.get("marker") == "sagaProgression"] or [max(c for c, _ in chapters)])
            lore = [f"lore:{side}:{name}:{n}" for n in range(final + 1)]
            for place in lore[1:]:
                self.net.place(place, "counter", side)

            def fills(n: int, weight: Expr, chapters: list[tuple[int, str]] = chapters) -> list[tuple[str, Expr]]:
                return [(place, weight) for chapter, place in chapters if chapter == n]

            here = {f"{zone}:{side}:{name}" for zone in BATTLEFIELD_ZONES}
            for t in list(self.net.transitions.values()):
                if any(p in here for p, _ in t.inputs) or t.kind == "pass":
                    continue
                entered = [w for p, w in t.outputs if p in here]
                for weight in entered:  # it enters with its first lore counter
                    t.outputs += [(lore[1], weight), *fills(1, weight)]
            passed = self.net.transitions.get(f"pass:{side}:draw")
            if passed is not None:
                # precombat main: a lore counter on each (CR 714.3b), last chapter first so a
                # Saga moves one chapter only
                for n in range(final - 1, 0, -1):
                    passed.outputs += fills(n + 1, tokens(lore[n]))
                    passed.transfers.append((lore[n], lore[n + 1]))
            last = [place for chapter, place in chapters if chapter == final]
            self.net.add(Transition(
                f"saga:{side}:{name}:sacrificed", "sacrifice", side, name, f"{name} is sacrificed (last chapter)",
                urgent=True, guards=[Guard(place, "<=", const(0)) for place in last],
                inputs=[(lore[final], const(1)), (f"bf:{side}:{name}", const(1)), (f"perms:{side}", const(1))],
                outputs=[(f"gy:{side}:{name}", const(1)), (f"gy:{side}", const(1))],
                provenance={"card": name, "saga": final}))

    def attached_death_signals(self) -> None:
        """"When the creature this is attached to dies": every move that puts a creature of a kind
        into the graveyard fires the trigger of each Aura (`enchants:`) or Equipment (`carry:`) of
        that name linked to the kind, once. Which creature of a kind dies is not told apart: with
        a link to the kind, the one that dies may be the one it is attached to. Run once every move
        that takes a creature away is built."""
        if not self.attached_deaths:
            return
        for t in list(self.net.transitions.values()):
            for q, kind, zone in self._leaving(t):
                if (q, kind) not in self.net.kinds:
                    continue
                info = self.net.kinds[(q, kind)]
                for place, side, name in self.attached_deaths:
                    if zone not in self.attached_zones.get(place, {"gy"}):
                        continue
                    links = [p for p in (f"enchants:{side}:{name}:{q}:{kind}",
                                         *([f"carry:{side}:{name}:{kind}"] if q == side else []))
                             if p in self.net.places]
                    if not links:
                        continue
                    fired = place
                    if place in self.card_triggers:
                        # "return that card": the card the creature was (none for a token)
                        split = None if info.get("token") or not info.get("cardCopy") else \
                            self.card_trigger(place, q, str(info.get("card")), zone)
                        if split is None:
                            continue
                        fired = split
                    t.outputs.append((fired, Least(const(1), Lin(0.0, tuple((1.0, p, False) for p in links)))))
                    t.provenance = {**t.provenance, "fires": [*t.provenance.get("fires", []), fired]}

    def copy_token_kinds(self) -> None:
        """The kinds of the token copies a trigger makes of the card its event names ("create a
        token that's a copy of it, except it's 1/1", `_event_card_plan`): one per creature card of
        its controller's the event may name, registered with the cards' own kinds so every move
        that enumerates kinds sees them."""
        for side in ("me", "opponent"):
            for definition in self.definitions[side].values():
                for rule in definition.get("rules") or []:
                    plan = _event_card_plan(rule) if isinstance(rule, Mapping) and \
                        rule.get("kind") == "triggeredAbility" else None
                    if plan is None or not plan["copied"]:
                        continue
                    event = rule.get("event") or {}
                    events = event.get("events") if event.get("kind") == "oneOf" else [event]
                    filters = [item.get("where") for item in events or [] if isinstance(item, Mapping)]
                    for card, copied in self.definitions[side].items():
                        info = self.net.kinds.get((side, card))
                        if info is None or info.get("token") or not _is_type(copied, "Creature") or \
                                not any(not where or self._matches(copied, where) for where in filters or [None]):
                            continue
                        self.copy_kind(side, card, plan["copy"])

    def _enter_triggers(self, side: str, card: str) -> tuple[list[tuple[str, Expr]], list[tuple[str, Expr]]]:
        """The enter triggers of `card` as it enters by a move that is not its cast (as
        `picked_enters` reads them): the arcs of those with nothing to choose, and a place on the
        stack for each with a target or a condition (`_pending_enter`)."""
        inputs: list[tuple[str, Expr]] = []
        outputs: list[tuple[str, Expr]] = []
        for k, (ins, outs, more) in enumerate(self.etb.get(f"{side}:{card}", [])):
            if more:
                outputs.append((self._pending_enter(side, card, k, ins, outs, more), const(1)))
                continue
            inputs += list(ins)
            outputs += list(outs)
        for k, ((ins, outs, more), (place, least)) in enumerate(self.etb_if.get(f"{side}:{card}") or []):
            outputs.append((self._pending_enter(side, card, f"if{k}", ins, outs, more, condition=(place, least)),
                            const(1)))
        return inputs, outputs

    def card_trigger(self, place: str, q: str, card: str, zone: str) -> str | None:
        """The trigger place of `place` (a trigger acting on the card its event names,
        `card_triggers`) for the card `card` of `q` that left the battlefield to `zone`, and its
        resolution, built once: the card moves from that zone ("exile it", "return that card to
        the battlefield" with its enter triggers, "return it to its owner's hand"), then a token
        copy of it enters ("If you do, create a token that's a copy of it", with the card's enter
        triggers, CR 707.2). A move needs that very card still there (`event_objects_kept`); with
        it gone the trigger does nothing. None (not built) for another player's card, a card in
        another zone than the graveyard or exile, or a copy of a noncreature card."""
        spec = self.card_triggers[place]
        side, name, index, plan = spec["side"], spec["card"], spec["index"], spec["plan"]
        definition = self.definitions.get(q, {}).get(card)
        copy = bool(plan["copied"])
        if q != side or definition is None or zone not in {"gy", "exile"} or \
                (copy and not _is_type(definition, "Creature")):
            self.net.unclassified["trigger:eventCard:notBuilt"] += 1
            return None
        at = f"{place}@{card}" + ("" if zone == "gy" else f":{zone}")
        if at in self.net.places:
            return at
        self.net.place(at, "event", side, f"{self.net.places[place].label} ({card})")
        held = [(f"gy:{q}:{card}", const(1)), (f"gy:{q}", const(1))] if zone == "gy" else [(f"exile:{q}", const(1))]
        inputs: list[tuple[str, Expr]] = [(at, const(1))]
        outputs: list[tuple[str, Expr]] = []
        to = plan["to"]
        if to is not None:
            inputs += held
            self.event_objects[at] = (side, held[0][0])
            if to == "exile":
                outputs.append((f"exile:{q}", const(1)))
            elif to == "hand":
                outputs += [(f"hand:{q}:{card}", const(1)), (f"hand:{q}", const(1))]
            else:  # the battlefield, under its controller's control: it enters as itself
                ins, outs = self._enter_triggers(q, card)
                inputs += ins
                outputs += [*self.enter_arcs(q, card, definition), *outs]
        if copy:
            token = self.copy_kind(q, card, plan["copy"])
            info = self.net.kinds[(q, token)]
            ready = "haste" in info["keywords"]
            outputs += [(f"creatures:{q}", const(1)), (f"perms:{q}", const(1)),
                        (f"{'bf' if ready else 'new'}:{q}:{token}", const(1)),
                        *([(f"artifacts:{q}", const(1))] if _is_type(definition, "Artifact") else []),
                        *self._tokens_enter(q, token, const(1), {"Creature", *_permanent_types(definition)})]
            ins, outs = self._enter_triggers(q, card)
            inputs += ins
            outputs += outs
        suffix = f"@{card}" + ("" if zone == "gy" else f":{zone}")
        provenance = {"card": name, "ability": index, "path": f"rules[{index}].effects", "eventCard": card}
        t = self.net.add(Transition(
            f"trigger:{side}:{name}:{index}{suffix}", "trigger", side, name,
            f"{name} trigger ({card}{'' if zone == 'gy' else ', ' + zone})", inputs=inputs, outputs=outputs,
            urgent=not plan["optional"], provenance=provenance))
        if plan["optional"]:
            self.net.add(Transition(
                f"{t.id}:declined", "trigger", side, name, f"{name} trigger declined ({card})",
                inputs=[(at, const(1))], provenance={**provenance, "declined": True}))
        elif to is not None:
            # the card has left the zone it was put into: the trigger does nothing (CR 400.7)
            self.net.add(Transition(
                f"{t.id}:gone", "trigger", side, name, f"{name} trigger ({card} gone)", urgent=True,
                inputs=[(at, const(1))], guards=[Guard(held[0][0], "<=", const(0))],
                provenance={**provenance, "declined": True}))
        return at

    def installed_triggers(self) -> None:
        """The resolution of each trigger an effect created (`_installs`): its effects' arcs (a
        -1/-1 on each other creature shrinks their kinds, `_team_pump`), one variant per target."""
        for listener, spec in list(self.installed.items()):
            side, name, index = spec["side"], spec["card"], spec["index"]
            self._only_path = f"{spec['path']}.effects"
            try:
                inputs, outputs, picks = self.effect_arcs(side, name, index)
            finally:
                self._only_path = None
            provenance = {"card": name, "ability": index, "path": spec["path"], "installed": listener}
            base = Transition(
                f"trigger:{side}:{name}:{index}:{spec['pending'].rsplit(':', 1)[1]}", "trigger", side, name,
                f"{name} created trigger ({self.net.places[spec['pending']].label})",
                inputs=[(spec["pending"], const(1)), *inputs], outputs=list(outputs), provenance=provenance)
            for variant in self.expand_picks(base, picks):
                self.net.add(variant)
            if _optional(spec["effects"]):
                self.net.add(Transition(f"{base.id}:declined", "trigger", side, name, f"{base.label} declined",
                                        inputs=[(spec["pending"], const(1))],
                                        provenance={**provenance, "declined": True}))

    def installed_signals(self) -> None:
        """A permanent leaving the battlefield (a creature dying: destroyed, sacrificed, in combat
        or with no toughness left, `zero_toughness_dies`) fires each created trigger whose event
        it matches, once per listener set (`_installs`). Run once every move that takes a
        permanent away is built."""
        from .graph import other

        for t in list(self.net.transitions.values()):
            for q, kind, zone in self._leaving(t):
                info = self.net.kinds.get((q, kind))
                card = str(info.get("card")) if info and info.get("card") else kind
                creature = info is not None or _is_type(self.definitions.get(q, {}).get(card, {}), "Creature")
                for listener, spec in self.installed.items():
                    event, side = spec["event"], spec["side"]
                    if event.get("kind") == "permanentDied" and not (zone == "gy" and creature):
                        continue
                    player = (event.get("player") or {}).get("kind")
                    sides = [other(side)] if player in {"opponent", "opponentsOf"} else \
                        [side] if player in {"controllerOf", "you"} else [side, other(side)]
                    where, _ = _counter_filter(event.get("where"))
                    if q not in sides or not self._watched(q, card, creature, where) or \
                            (event.get("excludeSource") and q == side and card == spec["card"]):
                        continue
                    t.outputs.append((spec["pending"], tokens(listener)))
                    t.provenance = {**t.provenance, "fires": [*t.provenance.get("fires", []), spec["pending"]]}

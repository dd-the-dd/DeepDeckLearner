"""Net builder, layer 10: activated and triggered abilities.

Owns activated abilities (and their copies on derived and granted kinds), triggers and the
signals that feed them (enter, leave, draw, combat, damage, zone changes), and Sagas.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from .petri_build_attachments import _enchants_own
from .petri_build_casts import CastsBuilder
from .petri_build_effects import _times
from .petri_ir import (
    EVENT_AMOUNTS,
    FLAG_KEYWORDS,
    LEAVE_EVENTS,
    OPTIONAL_EFFECTS,
    OWN_COUNTERS_ELSEWHERE,
    RETURNED_AS,
    WAS_CAST,
    _arrival,
    _copied_keywords,
    _copies_for_each_target,
    _counter_lock,
    _counter_unless,
    _creature_count_guards,
    _damage_lifegain,
    _destroys_damaged,
    _entry_discards,
    _events_this_turn,
    _imprint,
    _is_type,
    _keyword_abilities,
    _keywords,
    _lifted_condition,
    _mana_added,
    _mana_value,
    _moves_itself,
    _number,
    _own_entry,
    _permanent_types,
    _returned_types,
    _swap,
    _threshold_guards,
    _trigger_modes,
    _turns_over,
    _unless_paid,
    _untaps_entered,
    _walk_effects,
)
from .petri_kinds import EARTH, UNKNOWN_KINDS, in_play_places, owner_of, power_of, toughness_of
from .petri_net import (
    APPROX_PREFIX,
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
    carried_const,
    const,
    tokens,
)
from .petri_turn import life_payable
from .petri_zones import (
    BATTLEFIELD_ZONES,
    ENGINE_STEPS,
    IDLE_ZONES,
    IN_PLAY_ZONES,
    PRIORITY_MOVES,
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
    creature's controller"): the net does not name the creature. A token made "blocking that
    creature" enters out of the block (an under-approximation: one blocker fewer)."""
    if isinstance(node, Mapping):
        if node.get("kind") == "combatCounterpart":
            return isinstance(parent, Mapping) and parent.get("kind") in {"controllerOf", "ownerOf"}
        return all(_counterpart_as_player(v, node) for key, v in node.items()
                   if not (key == "blockingAttacker" and node.get("kind") == "createTokens"))
    if isinstance(node, list):
        return all(_counterpart_as_player(v, parent) for v in node)
    return True


def _any_controller(event: Mapping[str, Any]) -> bool:
    """"Whenever a creature enters", under anyone's control (`anyController`, CR 603.2)."""
    return event.get("kind") == "permanentEntered" and bool(event.get("anyController")) and not event.get("player")


def _on_event_controller(effects: Any) -> bool:
    """Effects done to the controller (or owner) of the object the event names ("deals 1 damage
    to that creature's controller"), or to the player it names ("deals 2 damage to that player")."""
    from .cast_profile import _walk
    from .walker import TRIGGERING_OBJECTS

    return any(node.get("kind") == "triggeringPlayer" or node.get("kind") in {"controllerOf", "ownerOf"} and
               (node.get("object") or {}).get("kind") in TRIGGERING_OBJECTS for node in _walk(effects))


PLAYER_EVENTS = {"cardDrawn": "a card drawn", "lifeGained": "life gained", "playerDiscardedCard": "a card discarded",
                 "cardsDiscarded": "one or more cards discarded"}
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


def _sizes_the_team(rule: Mapping[str, Any]) -> list[Any]:
    """The filters of what a rule does until end of turn to each permanent they accept ("creatures you control
    get +X/+X and gain trample"): what it changes, and often its size, depend on who is there as it resolves."""
    return [e["object"].get("where") for e in rule.get("effects") or []
            if isinstance(e, Mapping) and e.get("duration") and (e.get("object") or {}).get("kind") == "eachPermanent"]


def _optional(rule: Mapping[str, Any]) -> bool:
    """A triggered ability whose effects start with a choice to do them ("you may", "you may
    pay"), with nothing done on a refusal."""
    return any(isinstance(e, Mapping) and e.get("kind") in {"optionalEffects", *OPTIONAL_EFFECTS} and not e.get("declineEffects")
               for e in rule.get("effects") or [])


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
    plan: dict[str, Any] = {"to": None, "copy": None, "copied": False, "optional": False, "notLegendary": False}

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
                    if change.get("kind") == "removeSupertype" and "legendary" in repr(change).casefold():
                        plan["notLegendary"] = True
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

    def _imprints(self, side: str, name: str, index: int, where: Mapping[str, Any]) -> None:
        """"When this enters, you may exile a card from your hand" (`_imprint`): the trigger waits, then names the card
        exiled (`held:`, which its mana reads: `imprinted_mana`), or exiles none."""
        from .cast_profile import matches

        waits = self.net.place(f"trig:{side}:{name}:{index}", "event", side, "enters")
        self.etb[f"{side}:{name}"].append(([], [(waits, const(1))], []))
        provenance = {"card": name, "ability": index, "path": f"rules[{index}].effects"}
        self.net.add(Transition(f"trigger:{side}:{name}:{index}:declined", "trigger", side, name, f"{name} trigger declined",
                                inputs=[(waits, const(1))], provenance={**provenance, "declined": True}))
        for card, definition in sorted(self.definitions[side].items()):
            if card in self.pieces[side] or card in self.faces[side] or where and not matches(definition, where):
                continue
            self.net.add(Transition(
                f"trigger:{side}:{name}:{index}:{card}", "trigger", side, name, f"{name} exiles {card}",
                inputs=[(waits, const(1)), (f"hand:{side}:{card}", const(1)), (f"hand:{side}", const(1))],
                outputs=[(f"exile:{side}", const(1)), (self.net.place(f"held:{side}:{name}:{side}:{card}", "rule", side), const(1))],
                provenance={**provenance, "imprints": card}))

    def activated(self, side: str, name: str, index: int, rule: Mapping[str, Any]) -> None:
        inputs, outputs, reads, generic, _ = self.costs(side, name, rule)
        ins, outs, picks = self.effect_arcs(side, name, index)
        reads = [arc for arc in reads if arc not in ins]  # the card it moves is there (`_returns_itself`)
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
        if (swap := _swap(rule)) is not None:
            for variant in self.swap_variants(t, swap):
                for source in self.untapped_source(variant, side, name):
                    self.net.add(source)
            return
        self.self_pumps(t, side, name, rule)
        added = _mana_added(rule)
        # several mana of one colour its controller chooses ("add three mana of any one colour")
        by_color = [(str(c), n) for c, units in added if c is not None for n in units.values() if n > 1]
        if len(added) == 1 and added[0][0] is None and not any(p.startswith(f"mana:{side}") for p, _ in t.outputs):
            # an ability that adds mana among other effects (it targets: not a mana ability, CR 605.1a)
            t.outputs += [*[(f"mana:{side}:{c}", const(n)) for c, n in added[0][1].items()],
                          (f"mana:{side}", const(sum(added[0][1].values())))]
        untaps = any(isinstance(e, Mapping) and e.get("kind") == "untapPermanent" for e in rule.get("effects") or [])
        # "tap it": each copy of its source that is not in combat (one there keeps its place)
        taps = [(f"{zone}:{side}:{kind}", f"tapped:{side}:{kind}") for (q, kind), info in sorted(self.net.kinds.items())
                if q == side and info.get("card") == name for zone in ("bf", "new")] \
            if any(isinstance(e, Mapping) and e.get("kind") == "tapPermanent" and
                   (e.get("permanent") or {}).get("kind") == "self" for e in rule.get("effects") or []) else []
        if not t.outputs and not untaps and not any(p.startswith("pctr:") for p, _ in ins):
            self.net.unclassified["activated:noProduct"] += 1
        seen: set[tuple[Any, ...]] = set()
        colored = [replace(t, id=f"{t.id}:{color}", outputs=[*t.outputs, (f"mana:{side}:{color}", const(n)),
                                                             (f"mana:{side}", const(n))]) for color, n in by_color] or [t]
        for chosen, numbers in [case for one in colored for case in self.chosen_variants(one, side, [rule], paid_x=True)]:
            self._chosen = numbers  # the targets' damage reads the chosen number too
            for transition in (each for picked in self.expand_picks(chosen, picks)
                               for aimed in self.player_variants(picked, side, name)
                               for each in self.each_target_player(aimed, side, name, rule)):
                for paid in (each for returned in self.return_variants(transition, side, rule)
                             for each in self.sacrifice_variants(returned, side, name, rule)):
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
                                            tapped.transfers = [*tapped.transfers, *taps]
                                            self.net.add(tapped)
                                            self._derive_target_base(tapped, transition)
            self._chosen = {}

    def derived_abilities(self) -> None:
        """A creature moved to a derived kind (`kind+keyword`: a keyword it gained) keeps its
        activated and mana abilities: each one whose source is the card's own kind gets a copy
        whose source is the derived kind, on the derived kind's places (`^<derived>`). Run once
        every activation is built. Not a kind that lost all its abilities (`_blank_kind`)."""
        derived: dict[tuple[str, str], list[str]] = defaultdict(list)
        for (q, kind), info in sorted(self.net.kinds.items()):
            if info.get("parents") and info.get("card") and kind != info.get("card") and not info.get("blank"):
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
            anywhere = bool(t.provenance.get("sourceAnywhere"))
            if not (anywhere or any(p in own for p, _ in (*t.inputs, *t.reads))) or \
                    any(p.split(":", 2)[2:] == [k] for p, _ in (*t.inputs, *t.reads, *t.outputs) for k in kinds):
                continue  # not from its own kind, or a move that already reaches a derived kind (its grant)
            for kind in kinds:
                to = {p: f"{p.rsplit(':', 1)[0]}:{kind}" for p in own}
                guards = [g for g in t.guards if not (anywhere and g.place == f"bf:{side}:{card}" and g.op == ">=")]
                if anywhere:
                    guards.append(self._count_guard(side, kind, ">=", 1.0))
                self.net.add(Transition(
                    f"{t.id}^{kind}", t.kind, t.side, t.card, f"{t.label} ({kind})",
                    inputs=_renamed_arcs(t.inputs, to), reads=_renamed_arcs(t.reads, to), guards=guards,
                    outputs=_renamed_arcs(t.outputs, to),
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
                self.definition_of(q, kind, info)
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
            definition = self.definition_of(q, kind, info)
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
                    if _untaps_entered(rule):
                        self.untapped_entries.append((side, name, index))
                        continue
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
        waits_there = any(self._matches(self.definitions[side][name], where) for where in _sizes_the_team(rule))
        self._entering = (side, name) if not waits_there and any(
            isinstance(e, Mapping) and e.get("kind") == "enterBattlefield" and (e.get("object") or {}).get("kind") == "self"
            for e in events or []) else None
        arcs = self.effect_arcs(side, name, index)
        self._entering = None
        modes, copied = _trigger_modes(rule), _copied_keywords(rule)
        plan = _event_card_plan(rule)
        if _returned_types(rule) is not None and name + RETURNED_AS in self.definitions[side]:
            self._returns_as(side, name, index)
            return
        if plan is None and any(node.get("kind") == "triggeringCard" for node in _walk_effects(rule.get("effects"))):
            # the card its event names, with effects the per-card resolution does not read
            self.net.unclassified["trigger:eventCard:effects"] += 1
        for item in events or []:
            kind = item.get("kind")
            obj = (item.get("object") or {}).get("kind")
            departure = _attached_departure(item)
            arrival: dict[str, Any] | None = None
            block: tuple[str, Any, bool] | None = None
            if kind == "enterBattlefield" and obj == "self":
                if (item.get("entryState") or {}).get("tapped") is False and _own_entry(self.definitions[side][name]) is not None:
                    self.ready_etb[f"{side}:{name}"].append((index, arcs, _optional(rule)))
                    continue
                if item.get("fromZone") == "graveyard" and rule.get("condition") is None:
                    self.graveyard_etb[f"{side}:{name}"].append((index, arcs, _optional(rule)))
                    continue
                if (imprinted := _imprint(rule)) is not None and rule.get("condition") is None:
                    self._imprints(side, name, index, imprinted)
                    continue
                added = _mana_added(rule)
                if (self.ability_counters or waits_there) and rule.get("condition") is None and modes is None and copied is None:
                    # a deck here counters triggered abilities (Stifle), or its effect is on each creature there, the
                    # one entering among them: the trigger waits where it can be, and resolves once that one is in play
                    waits = self.net.place(f"trig:{side}:{name}:{index}", "event", side, "enters")
                    self.etb[f"{side}:{name}"].append(([], [(waits, const(1))], []))
                    if len(events or []) == 1:
                        self._trigger_moves(side, name, index, rule, item, waits, "enters", arcs)
                    continue
                if len(added) == 1:
                    # mana it adds as it enters (CR 106.4: it stays in the pool until the step ends)
                    units = added[0][1]
                    arcs = (arcs[0], [*arcs[1], *[(f"mana:{side}:{c}", const(n)) for c, n in units.items()],
                                      (f"mana:{side}", const(sum(units.values())))], arcs[2])
                elif added:
                    # one mana of a colour chosen as it resolves: the entering leaves the trigger
                    # waiting (`trig:`, put on the stack before its controller acts, CR 603.3),
                    # and one resolution per colour adds that mana (as an "any colour" mana
                    # ability has one move per colour)
                    arcs = (arcs[0], [*arcs[1], (self._enter_mana(side, name, index, added), const(1))], arcs[2])
                condition = rule.get("condition")
                if isinstance(condition, Mapping) and condition == {"kind": "sourceOnBattlefield"}:
                    condition = None  # it has just entered, and its trigger is read as it enters
                if condition is None and (modes is not None or copied is not None):
                    # a mode, or what a target gives it, chosen as the trigger goes on the stack
                    # (CR 603.3c, 603.3d): the entering leaves it waiting, one resolution per choice
                    waits = self.net.place(f"trig:{side}:{name}:{index}", "event", side, "enters")
                    self.etb[f"{side}:{name}"].append(([], [(waits, const(1))], []))
                    if modes is not None:
                        self._modal_moves(side, name, index, rule, item, waits, modes)
                    elif len(events or []) == 1:
                        self._trigger_moves(side, name, index, rule, item, waits, "enters", ([], [], []))
                elif condition is None:
                    self.etb[f"{side}:{name}"].append(arcs)
                elif condition.get("kind") == "wasCast" and (condition.get("object") or {}).get("kind") == "self":
                    self.etb_if[f"{side}:{name}"].append((arcs, (WAS_CAST, 1.0)))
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
            if kind == "controlledPermanentManaAbilityActivated":
                continue  # a mana ability: read on the mana moves (`tapped_creature_mana`)
            if kind == "stateConditionMet":
                self._state_trigger(side, name, index, rule, item, arcs)
                continue
            if kind == "stepBegan":
                step = ENGINE_STEPS.get(str(item.get("step")), str(item.get("step")))
                # (`_step_pass` reads whose step it is: its controller's, or `@` the player's)
                label = f"step:{step}" if side in sides else f"step:{step}@{other(side)}"
            elif kind in {"spellCast", "landPlayed"} or (kind == "permanentEntered"):
                label = None
                if kind == "spellCast" and item.get("opponentOfSourceController"):
                    sides = [other(side)]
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
            elif kind == "becameTarget" and obj == "self":
                label = "becomes a target"
            elif _destroys_damaged(rule):
                continue  # read as its kind's keyword in combat (`DESTROYS_DAMAGED`)
            elif kind == "sagaChapterReached" and obj == "self":
                chapters = {int(_number(c.get("value"))) for c in item.get("chapters") or [] if isinstance(c, Mapping)}
                label = "chapter " + ", ".join(str(c) for c in sorted(chapters))
            elif (arrival := _arrival(item)) is not None:
                label = "put into a graveyard"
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
            if len(sides) > 1 and (kind == "stepBegan" or _on_event_controller(rule.get("effects")) and
                                   (kind == "spellCast" or kind in PLAYER_EVENTS)):
                # the other player's own place: "that player" is then known, and whose step it was
                places = {s: place if s == side else self.net.place(f"{place}:{s}", "event", side, f"{label or kind}@{s}")
                          for s in sides}
            if kind in {"declaredAttacker", "combatDamageToPlayer"}:
                self.combat_triggers.append((place, side, name, str(kind)))
            elif block is not None:
                self.block_triggers.append((place, side, name, block))
            elif kind in PLAYER_EVENTS:
                for s in sides:
                    if kind == "cardDrawn" and item.get("drawOrdinal"):
                        self.nth_draws[places[s]] = (s, int(_number(item["drawOrdinal"])))
                    self.listeners[f"{kind}:{s}"].append((places[s], side, name))
            elif kind == "spellCast":
                for s in sides:
                    self.listeners[f"spellCast:{s}"].append((places[s], side, name))
                    if (zone := item.get("fromZone") or item.get("fromZoneNot")) is not None:
                        self.cast_origins[places[s]] = (item.get("fromZone") is not None, str(zone))
                    asked = rule.get("condition") or {}
                    if item.get("where"):
                        self.cast_filters[places[s]] = item["where"]  # the spells it watches (`cast_signal`)
                    if (n := _number(item.get("spellCastOrdinal"))) >= 1:
                        self.nth_casts[places[s]] = (self.count_casts(
                            s, str(item.get("spellCastOrdinalPeriod")), item.get("where")), int(n))
                    elif asked.get("kind") == "spellCastOrdinal" and (asked.get("spell") or {}).get("kind") == "triggeringSpell":
                        # "if it's the second creature spell you cast this turn"
                        if asked.get("where"):
                            self.cast_filters[places[s]] = asked["where"]
                        self.nth_casts[places[s]] = (self.count_casts(
                            s, str(asked.get("period")), asked.get("where")), int(_number(asked.get("ordinal"))))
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
            elif arrival is not None:
                self.arrivals.append({**arrival, "place": place, "side": side, "card": name,
                                      "yard": rule.get("triggerZone") == "graveyard"})
            elif kind == "permanentDealtDamage":
                self.damage_triggers.append((place, side, name, item))  # `damage_signals`
            elif kind == "becameTarget" and _counter_unless(rule) is not None:
                pass  # a payment of the move that targets it (`targeting_paid`)
            elif kind == "becameTarget":
                self.targeted.append((place, side, name, item))  # `targeted_signals`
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

    def _returns_as(self, side: str, name: str, index: int) -> None:
        """"When this dies, if it was a creature, return it; it's an enchantment" (`_returned_types`):
        the card enters from the graveyard as a permanent of its own (`returned_as`), which has its
        other abilities, attacks and blocks no more, and does not come back again."""
        place = self.net.place(f"trig:{side}:{name}:{index}", "event", side, "dies")
        self.watchers.append({"place": place, "side": side, "card": name, "self": True, "sides": None, "where": None,
                              "another": False, "died": True})
        provenance = {"card": name, "ability": index, "path": f"rules[{index}].effects"}
        back = name + RETURNED_AS
        self.net.add(Transition(
            f"trigger:{side}:{name}:{index}", "trigger", side, name, f"{name} returns as no creature", urgent=True,
            inputs=[(place, const(1)), (f"gy:{side}:{name}", const(1)), (f"gy:{side}", const(1))],
            outputs=self.enter_arcs(side, back, self.definitions[side][back]), provenance=provenance))
        self.net.add(Transition(
            f"trigger:{side}:{name}:{index}:gone", "trigger", side, name, f"{name} trigger (the card is gone)", urgent=True,
            inputs=[(place, const(1))], guards=[Guard(f"gy:{side}:{name}", "<=", const(0))],
            provenance={**provenance, "declined": True}))

    def _modal_moves(self, side: str, name: str, index: int, rule: Mapping[str, Any], item: Mapping[str, Any],
                     place: str, modes: tuple[str, list[str]]) -> None:
        """The moves of a "choose one" trigger: those of each mode, with that mode's effects only."""
        for mode in modes[1]:
            self._only_mode = (modes[0], frozenset({mode}))
            try:
                arcs = self.effect_arcs(side, name, index)
                self._trigger_moves(side, name, index, {**rule, "effects": self._chosen_effects(rule)}, item, place,
                                    mode, arcs, f"#{mode}")
            finally:
                self._only_mode = None

    def _keyword_copies(self, t: Transition, side: str, copied: tuple[str, dict[str, str]]) -> list[Transition]:
        """"Choose another target creature. If it has flying and this doesn't, put a flying counter
        on this. Do the same for ..." (`_copied_keywords`): one variant per creature kind with one
        of those keywords, a counter for each this has none of yet (`read_flags` reads them), and
        the plain move for a creature with none. A keyword no flag reads fills `approxKeywords` on
        an opponent's."""
        out = [t]
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = {} if info.get("blank") or info.get("token") else \
                self.definition_of(q, kind, info) or {}
            has = [k for k in copied[1] if k in info["keywords"] or k in _keywords(definition)]
            if not has or kind in UNKNOWN_KINDS or q == side and info.get("card") == t.card:
                continue
            gained: list[tuple[str, Expr]] = []
            for keyword in has:
                place = self.net.place(f"pctr:{side}:{t.card}:{copied[1][keyword]}", "counter", side)
                gained.append((place, Unless(place, const(1))))
            if side != "me" and any(k not in FLAG_KEYWORDS for k in has):
                gained.append((self.net.place(f"{APPROX_PREFIX}Keywords", "rule", None, conserved=False), const(1)))
            out.append(replace(
                t, id=f"{t.id}@{kind}{':mine' if q == side else ''}", label=f"{t.label} -> {kind}", inputs=list(t.inputs),
                reads=list(t.reads), guards=[*t.guards, self._count_guard(q, kind, ">=", 1.0)],
                outputs=[*t.outputs, *gained],
                provenance={**t.provenance, "target": kind, "targetId": copied[0], "effect": "copyKeywords"}))
        return out

    def entry_discards(self) -> None:
        """"As this enters, discard any number of creature cards; it enters with a flying counter if
        one has flying ..." (`_entry_discards`): beside the plain cast, one cast per card of the
        hand whose keywords count, discarded as the cast is made, with its counters and the cards
        "draw a card for each counter on it" draws. One card at most (an under-approximation: more
        cards may add more counters); a keyword no flag reads is a counter that only counts."""
        for side in self.net.players:
            for name, definition in sorted(self.definitions[side].items()):
                found = _entry_discards(definition)
                if found is None:
                    continue
                where, gives = found
                draws = any(r.get("kind") == "triggeredAbility" and (r.get("event") or {}).get("kind") == "enterBattlefield"
                            and any(e.get("kind") == "drawCards" and (e.get("count") or {}).get("kind") == "countCounters"
                                    for e in r.get("effects") or []) for r in definition.get("rules") or []
                            if isinstance(r, Mapping))
                casts = [t for t in self.net.transitions.values() if t.kind == "cast" and t.side == side and t.card == name]
                for card, held in sorted(self.definitions[side].items()):
                    counters = [gives[k] for k in sorted(gives) if k in _keywords(held)]
                    if not counters or f"hand:{side}:{card}" not in self.net.places or \
                            where and not self._matches(held, where):
                        continue
                    outputs: list[tuple[str, Expr]] = [
                        (f"gy:{side}:{card}", const(1)), (f"gy:{side}", const(1)), (f"discarded:{side}", const(1)),
                        *((self.net.place(f"pctr:{side}:{name}:{c}", "counter", side), const(1)) for c in counters),
                        *([(f"drawReq:{side}", const(len(counters)))] if draws else [])]
                    if side != "me":
                        outputs.append((self.net.place(f"{APPROX_PREFIX}Keywords", "rule", None, conserved=False), const(1)))
                    for t in casts:
                        self.net.add(replace(
                            t, id=f"{t.id}~discards:{card}", label=f"{t.label}, discarding {card}",
                            inputs=[*t.inputs, (f"hand:{side}:{card}", const(1)), (f"hand:{side}", const(1))],
                            reads=list(t.reads), guards=list(t.guards), outputs=[*t.outputs, *outputs],
                            resets=list(t.resets), transfers=list(t.transfers),
                            provenance={**t.provenance, "entryDiscard": card}))

    def _trigger_condition(self, condition: Any, side: str, name: str) -> tuple[list[Guard], list[Guard]] | None:
        """A trigger's own condition the net reads, as the guards that hold while it does and while
        it does not: the creatures a player has (`_creature_count_guards`), an event counted this
        turn (`_events_this_turn`), the life gained this turn (since `gainedAtTurn`), the counters
        on the source ("if this has four or more quest counters on it")."""
        found = _creature_count_guards(condition, side)
        if found is not None or not isinstance(condition, Mapping):
            return found
        if (check := _events_this_turn(condition, side)) is not None:
            place, least = check
            if place not in self.net.places:
                self.net.place(place, "counter", None, conserved=False)
            return _threshold_guards(place, ">=", least)
        left, right, where = condition.get("left") or {}, condition.get("right") or {}, condition.get("where") or {}
        if condition.get("kind") == "compare" and left.get("kind") == "lifeGainedThisTurn" and \
                right.get("kind") == "integer" and condition.get("operator") in {">=", ">"}:
            q = self._player_side(left.get("player"), side)
            least = _number(right.get("value")) + (1 if condition.get("operator") == ">" else 0)
            since = ((1.0, self.net.place(f"gainedAtTurn:{q}", "rule", q, conserved=False), False),)
            return ([Guard(f"lifeGained:{q}", ">=", Lin(least, since, floor=-1e9))],
                    [Guard(f"lifeGained:{q}", "<=", Lin(least - 1, since, floor=-1e9))])
        if condition.get("kind") == "objectMatchesFilter" and (condition.get("object") or {}).get("kind") == "self" and \
                where.get("kind") == "hasCounter" and where.get("counter") not in OWN_COUNTERS_ELSEWHERE:
            place = self.net.place(f"pctr:{side}:{name}:{where.get('counter')}", "counter", side)
            return _threshold_guards(place, ">=", _number(where.get("minimum", 1)))
        return None

    def _trigger_moves(self, side: str, name: str, index: int, rule: Mapping[str, Any], item: Mapping[str, Any],
                       place: str, label: str | None, arcs: tuple[list[tuple[str, Expr]], list[tuple[str, Expr]],
                                                                    list[tuple[Mapping[str, Any], str, str]]],
                       suffix: str = "") -> None:
        """The moves that resolve a trigger waiting on `place`: its effects (a variant per target,
        player and payment), declining it, its condition failing."""
        kind = item.get("kind")
        inputs, outputs, picks = arcs
        condition, rule = _lifted_condition(rule)
        t = Transition(
            f"trigger:{side}:{name}:{index}{suffix}", "trigger", side, name, f"{name} trigger ({label or kind})",
            inputs=[(place, const(1)), *inputs], outputs=list(outputs),
            provenance={"card": name, "ability": index, "path": f"rules[{index}].event",
                        **({"mode": "+".join(sorted(self._only_mode[1]))} if self._only_mode else {})},
        )
        self.self_pumps(t, side, name, rule)  # "this creature gets +N/+N": on its own kind
        if (goes := _moves_itself(rule)) is not None and not any(p == f"gy:{side}:{name}" for p, _ in t.inputs):
            # the card itself, if it is still there; gone, nothing happens
            t.inputs += [(f"gy:{side}:{name}", const(1)), (f"gy:{side}", const(1))]
            if goes == "exile":
                t.outputs.append((f"exile:{side}", const(1)))
            else:
                entry = self.enter_arcs(side, name, self.definitions[side][name])
                if any((e.get("to") or {}).get("tapped") for e in _walk_effects(rule.get("effects")) if e.get("kind") == "moveCards"):
                    entry = [(f"tapped:{side}:{name}" if p in {f"new:{side}:{name}", f"bf:{side}:{name}"} else p, w) for p, w in entry]
                t.outputs += entry
                t.provenance = {**t.provenance, "picks": name}
            self.net.add(Transition(
                f"{t.id}:gone", "trigger", side, name, f"{name} trigger (the card is gone)", urgent=True,
                inputs=[(place, const(1))], guards=[Guard(f"gy:{side}:{name}", "<=", const(0))],
                provenance={"card": name, "ability": index, "path": f"rules[{index}].effects", "declined": True}))
        returns = _delayed_return_step(rule)
        if returns is not None:
            # "return it to its owner's hand at the beginning of the next end step": owed
            # until that step comes (`delayed_return_moves`)
            self.delayed_returns.add((side, name, returns))
            t.outputs.append((self.net.place(f"returns:{side}:{name}:{returns}", "rule", side), const(1)))
        if (rule.get("triggerLimit") or {}).get("kind") == "onceEachTurn":
            # "this ability triggers only once each turn": its first resolution of the turn (one
            # per copy in play) does it, the others nothing. A position read in the middle of a
            # turn says so when it is the card's only trigger (its events name the card alone)
            fired = self.net.place(f"fired:{side}:{name}:{index}", "rule", side, conserved=False)
            if sum(isinstance(r, Mapping) and r.get("kind") == "triggeredAbility"
                   for r in self.definitions[side][name].get("rules") or []) == 1:
                self.net.fired_once[fired] = (side, name)
            copies = tuple((1.0, p, False) for _, p, _ in self.on_battlefield(side, name).terms)
            t.guards.append(Guard(fired, "<=", Lin(-1.0, copies, floor=0.0)))
            t.outputs.append((fired, const(1)))
            self.net.add(Transition(
                f"{t.id}:limited", "trigger", side, name, f"{name} trigger (once each turn, already done)",
                urgent=True, inputs=[(place, const(1))], guards=[Guard(fired, ">=", Lin(0.0, copies, floor=1.0))],
                provenance={"card": name, "ability": index, "path": f"rules[{index}].triggerLimit", "declined": True}))
        if isinstance(condition, Mapping) and condition.get("kind") == "sourceNeedsEcho":
            # echo (CR 702.30): at the first upkeep after it came
            owed = f"echo:{side}:{name}"
            t.inputs.append((owed, const(1)))
            self.net.add(Transition(
                f"{t.id}:unmet", "trigger", side, name, f"{name} trigger (its echo was paid)",
                inputs=[(place, const(1))], guards=[Guard(owed, "<=", const(0))],
                provenance={"card": name, "ability": index, "path": f"rules[{index}].condition"}))
        cost = _unless_paid(rule)
        if cost is not None:
            self._paid_instead(t, side, name, cost)
        counted = self._trigger_condition(condition, side, name)
        if counted is not None:
            # "if <a player> controls no creatures" (an intervening if, CR 603.4): the trigger
            # resolves only while it holds, and otherwise does nothing
            t.guards += counted[0]
            self.net.add(Transition(
                f"{t.id}:unmet", "trigger", side, name, f"{name} trigger (its condition fails)",
                inputs=[(place, const(1))], guards=counted[1],
                provenance={"card": name, "ability": index, "path": f"rules[{index}].condition"}))
        if (copied := _copied_keywords(rule)) is not None:
            for variant in self._keyword_copies(t, side, copied):
                self.net.add(variant)
            return
        from .cast_profile import _walk

        attach = [node for node in _walk(rule.get("effects")) if node.get("kind") == "attachPermanent"
                  and (node.get("attachment") or {}).get("kind") == "self"]
        if attach:
            t.outputs += self._attach_request(side, name)  # an Equipment's "attach this to it"
        # an Equipment asked to attach may stay where it is, which declines a "you may" with nothing to pay
        stays = bool(attach) and not any(isinstance(e, Mapping) and e.get("kind") in OPTIONAL_EFFECTS for e in rule.get("effects") or [])
        if attach and kind == "permanentEntered" and (side, name) in self.net.equipment and \
                all((node.get("to") or {}).get("kind") == "observedEventObject" for node in attach):
            self.attach_to_entered(t, place, side, name, index, item.get("where"), _optional(rule) and not stays)
        if _optional(rule) and not stays:
            # "you may (pay to) ...": the trigger resolves doing nothing when its controller declines
            self.net.add(Transition(
                f"trigger:{side}:{name}:{index}{suffix}:declined", "trigger", side, name,
                f"{name} trigger declined", inputs=[(place, const(1))],
                provenance={"card": name, "ability": index, "path": f"rules[{index}].effects", "declined": True},
            ))
        # mana a trigger adds (CR 106.4: it stays in the pool until the step ends), one
        # transition per colour of an "any colour" choice
        colored = [t] if not (added := _mana_added(rule)) else [Transition(
            f"{t.id}{'' if choice is None else ':' + choice}", t.kind, t.side, t.card, t.label,
            inputs=list(t.inputs), reads=list(t.reads), guards=list(t.guards),
            outputs=[*t.outputs, *[(f"mana:{side}:{c}", const(n)) for c, n in units.items()],
                     (f"mana:{side}", const(sum(units.values())))],
            provenance=dict(t.provenance)) for choice, units in added]
        if (how := _turns_over(rule)) is not None and name in self.backs[side]:
            colored = [turned for one in colored for turned in self._other_face(one, side, name, how)]
        amount = EVENT_AMOUNTS.get(str(kind))
        for one in colored:
            for transition in self.expand_picks(one, picks):
                for aimed in self.player_variants(transition, side, name):
                    for countered in self.counter_variants(aimed, side, rule):
                        self.net.add(self._event_amount(countered, place, amount))
        if (pooled := self.event_amounts.get(place)) is not None:
            for t in self.net.transitions.values():  # declined, or nothing to do: the event's value goes with its trigger
                spent = {p for p, _ in t.inputs}
                if t.kind == "trigger" and place in spent and pooled not in spent:
                    t.inputs.append((pooled, tokens(pooled)))

    def _paid_instead(self, t: Transition, side: str, name: str, cost: Mapping[str, Any]) -> None:
        """"Sacrifice this unless you pay ...": beside the trigger that sacrifices, the one whose controller pays."""
        inputs, outputs, guards = list(t.inputs), [arc for arc in t.outputs if not arc[0].startswith("sacReq:")], list(t.guards)
        generic = None
        if cost.get("kind") == "payMana":
            arcs, generic = self.mana_cost_arcs(side, cost.get("manaCost"))
            inputs += arcs
        elif cost.get("kind") == "payPlayerCounters":
            inputs.append((f"counters:{side}", self.quantity(cost.get("count"), side)))
        elif cost.get("kind") == "payLife":
            amount = self.quantity(cost.get("amount"), side)
            outputs.append((f"lifeLost:{side}", amount))
            guards += life_payable(side, [amount])
        else:
            self.net.unclassified[f"unlessPaid:{cost.get('kind')}"] += 1
            return
        self.net.add(Transition(f"{t.id}:paid", "trigger", side, name, f"{name} trigger (its cost paid)", inputs=inputs,
                                outputs=outputs, guards=guards, generic=generic, provenance={**t.provenance, "paid": True}))

    def _state_trigger(self, side: str, name: str, index: int, rule: Mapping[str, Any], item: Mapping[str, Any],
                       arcs: tuple[list[tuple[str, Expr]], list[tuple[str, Expr]], list[tuple[Mapping[str, Any], str, str]]],
                       ) -> None:
        """A state trigger ("when it has no ice counters on it", CR 603.8): it triggers as soon as its condition
        holds, once until it has left the stack."""
        read = self.condition_read(item.get("condition"), side, name, index)
        if read is None:
            self.net.unclassified[f"stateTrigger:{(item.get('condition') or {}).get('kind')}"] += 1
            return
        place = self.net.place(f"trig:{side}:{name}:{index}", "event", side, "its state")
        request = self.net.place(f"sacReq:{side}:{name}", "rule", side)
        creature = (side, name) in self.net.kinds
        there = self._count_guard(side, name, ">=", 1.0) if creature else \
            Guard(f"bf:{side}:{name}", ">=", Lin(1.0, ((-1.0, f"tapped:{side}:{name}", False),), floor=0.0))
        self.net.add(Transition(
            f"state:{side}:{name}:{index}", "trigger", side, name, f"{name} triggers (its state)", urgent=True,
            outputs=[(place, const(1))],
            guards=[there, *read[0], Guard(place, "<=", const(0)), Guard(request, "<=", const(0))],
            provenance={"card": name, "ability": index, "path": f"rules[{index}].event"}))
        self._trigger_moves(side, name, index, rule, item, place, "its state", arcs)

    def sacrifices_asked(self) -> None:
        """A permanent an effect of its own sacrifices ("sacrifice it unless it escaped", "at the beginning of
        the end step, sacrifice this"), as soon as it is asked (`sacReq:`): the one just arrived first, wherever
        it is; none left, nothing happens. An escaped one is not asked."""
        for side, name, index in sorted(self.unless_escaped):
            asked = {f"sacReq:{side}:{name}", f"trig:{side}:{name}:{index}"}
            for t in self.net.transitions.values():
                if t.card == name and t.side == side and t.kind == "cast" and "@escape" in t.id:
                    t.outputs = [arc for arc in t.outputs if arc[0] not in asked]
        for place in sorted(p for p in self.net.places if p.startswith("sacReq:")):
            _, side, name = place.split(":", 2)
            creature = (side, name) in self.net.kinds
            zones = ("new", "bf", "tapped", *(z for z in IN_PLAY_ZONES if z not in {"new", "bf", "tapped"})) if creature \
                else ("bf", "tapped")
            info = self.net.kinds.get((side, name)) or {}
            token = name in self.pieces[side] or bool(info.get("token"))
            owner, card = owner_of(side, name), info.get("card") or name  # (a kind made from a card, or another player's)
            before: list[Guard] = []
            for zone in zones:
                here = f"{zone}:{side}:{name}"
                self.net.add(Transition(
                    f"sacrifice:{side}:{name}@{zone}", "trigger", side, name, f"{name} is sacrificed", urgent=True,
                    inputs=[(place, const(1)), (here, const(1)), (f"perms:{side}", const(1)),
                            *([(f"creatures:{side}", const(1))] if creature else [])],
                    outputs=[] if token else [(f"gy:{owner}:{card}", const(1)), (f"gy:{owner}", const(1))],
                    guards=list(before), provenance={"card": name, "request": place, "from": zone}))
                before.append(Guard(here, "<=", const(0)))
            self.net.add(Transition(
                f"sacrifice:{side}:{name}@none", "trigger", side, name, f"{name} is no longer there", urgent=True,
                inputs=[(place, const(1))], guards=before, provenance={"card": name, "request": place}))

    def land_copies(self) -> None:
        """"This becomes a copy of target land" (Thespian's Stage): it is that land from then on, tapped, without
        the counters that land came with. A legendary one of mine already there: I keep the copy, the other goes to
        the graveyard (CR 704.5j) with its counters."""
        for side in self.net.players:
            for name, definition in sorted(self.definitions[side].items()):
                rules = definition.get("rules") or []
                index = next((i for i, r in enumerate(rules) if isinstance(r, Mapping) and
                              r.get("kind") == "activatedAbility" and
                              any(isinstance(e, Mapping) and e.get("kind") == "becomeCopyOfPermanent" and
                                  (e.get("object") or {}).get("kind") == "self" for e in r.get("effects") or [])), None)
                base = self.net.transitions.get(f"act:{side}:{name}:{index}") if index is not None else None
                if base is None or not any(p == f"tapped:{side}:{name}" for p, _ in base.outputs):
                    continue
                del self.net.transitions[base.id]
                for land, face in sorted(self.definitions[side].items()):
                    if land == name or not _is_type(face, "Land") or _is_type(face, "Creature"):
                        continue
                    legendary = "Legendary" in str(face.get("typeLine") or "").split("—")[0].split()
                    outputs = [(f"tapped:{side}:{land}" if p == f"tapped:{side}:{name}" else p, w) for p, w in base.outputs]
                    for q in self.net.players:
                        if q != side and land not in self.definitions[q]:
                            continue
                        there = Guard(f"bf:{q}:{land}", ">=", Lin(1.0, ((-1.0, f"tapped:{q}:{land}", False),), floor=0.0))
                        if q == side and legendary:
                            for zone in ("bf", "tapped"):
                                self.net.add(replace(
                                    base, id=f"{base.id}@{land}:{zone}", label=f"{name} becomes {land}, the other one leaves",
                                    inputs=[*base.inputs, (f"{zone}:{side}:{land}", const(1)), (f"perms:{side}", const(1))],
                                    outputs=[*outputs, (f"gy:{side}:{land}", const(1)), (f"gy:{side}", const(1))],
                                    reads=list(base.reads), guards=list(base.guards),
                                    resets=[*base.resets, *(p for p in self.net.places if p.startswith(f"pctr:{side}:{land}:"))],
                                    transfers=list(base.transfers), provenance={**base.provenance, "target": land}))
                        else:
                            self.net.add(replace(
                                base, id=f"{base.id}@{land}{'' if q == side else ':theirs'}", label=f"{name} becomes {land}",
                                inputs=list(base.inputs), outputs=list(outputs), reads=list(base.reads),
                                guards=[*base.guards, there], resets=list(base.resets), transfers=list(base.transfers),
                                provenance={**base.provenance, "target": land}))

    def amasses(self) -> None:
        """Amass (CR 701.47): the Army a player controls gets the +1/+1 counters, one created first if there is
        none; one counter at a time, at once (`amassReq:side:Army`). A 0/0 is a kind of toughness 1 (`register_kind`):
        its first counter is that toughness, each further one adds to it."""
        for place in sorted(p for p in self.net.places if p.startswith("amassReq:")):
            _, side, army = place.split(":", 2)
            zones = in_play_places(self.net, side, army)
            grown = [(f"boost:{side}:{army}", carried_const(1)), (f"tough:{side}:{army}", carried_const(1)),
                     (self.net.place(f"ctr:{side}:{army}", "rule", side), const(1))]
            prov = {"card": army, "request": place}
            self.net.add(Transition(
                f"amass:{side}:{army}:new", "trigger", side, army, f"{side} creates {army}", urgent=True, inputs=[(place, const(1))],
                outputs=[(f"creatures:{side}", const(1)), (f"perms:{side}", const(1)), (f"new:{side}:{army}", const(1)),
                         *(arc for arc in grown if not arc[0].startswith("tough:")),
                         *self._tokens_enter(side, army, const(1), {"Creature"})],
                guards=[Guard(z, "<=", const(0)) for z in zones], provenance=dict(prov)))
            self._count_guards.append((there := Guard(zones[0], ">=", const(1)), side, army, 1.0))
            self.net.add(Transition(
                f"amass:{side}:{army}:grows", "trigger", side, army, f"{army} gets a counter", urgent=True,
                inputs=[(place, const(1))], outputs=list(grown), guards=[there], provenance=dict(prov)))

    def earthbends(self) -> None:
        """Earthbend N (`earthReq:side`, `earthSize:side`): a land of its player's, tapped or not, becomes a 0/0
        creature with haste that is still a land (its kind `land+earth`, which keeps its mana and other abilities),
        with N +1/+1 counters; one already bent gets N more."""
        for side in self.net.players:
            request, size = f"earthReq:{side}", f"earthSize:{side}"
            if request not in self.net.places:
                continue
            lands = [str(info["card"]) for (q, kind), info in sorted(self.net.kinds.items()) if q == side and kind.endswith(EARTH)]
            held: list[str] = []
            for land in lands:
                kind = land + EARTH
                grown = [(f"boost:{side}:{kind}", tokens(size)), (f"tough:{side}:{kind}", tokens(size)),
                         (self.net.place(f"ctr:{side}:{kind}", "rule", side), tokens(size))]
                # a 0/0 is a kind of toughness 1 (`register_kind`): the first of its first counters is that one
                first = [(p, Lin(-1.0, ((1.0, size, False),)) if p.startswith("tough:") else w) for p, w in grown]
                for zone in ("bf", "tapped"):
                    here = f"{zone}:{side}:{land}"
                    held.append(here)
                    self.net.add(Transition(
                        f"earthbend:{side}:{land}{'' if zone == 'bf' else '@' + zone}", "trigger", side, None, f"{land} is earthbent",
                        inputs=[(request, const(1)), (here, const(1))], resets=[size],
                        outputs=[(f"{zone}:{side}:{kind}", const(1)), (f"creatures:{side}", const(1)), *first],
                        provenance={"target": land, "request": request}))
                self._count_guards.append((there := Guard(f"bf:{side}:{kind}", ">=", const(1)), side, kind, 1.0))
                held.append(f"bf:{side}:{kind}")
                self.net.add(Transition(
                    f"earthbend:{side}:{kind}", "trigger", side, None, f"{land} is earthbent again", inputs=[(request, const(1))],
                    outputs=list(grown), guards=[there], resets=[size], provenance={"target": land, "request": request}))
                self._earth_moves(side, land)
            self.net.add(Transition(
                f"earthbend:{side}:none", "trigger", side, None, f"{side} has no land to earthbend", urgent=True,
                inputs=[(request, const(1))], resets=[size], guards=[Guard(p, "<=", const(0)) for p in held],
                provenance={"request": request}))
            for t in self.net.transitions.values():
                if t.kind == "pass" or t.kind in PRIORITY_MOVES and t.side is not None:
                    t.guards.append(Guard(request, "<=", const(0), ORDER))

    def _earth_moves(self, side: str, land: str) -> None:
        """The mana and activated abilities of a land, by the creature it is once earthbent."""
        kind = land + EARTH
        to = {f"{zone}:{side}:{land}": f"{zone}:{side}:{kind}" for zone in ("bf", "tapped")}
        for t in list(self.net.transitions.values()):
            if t.kind not in {"mana", "activate"} or t.side != side or t.card != land or \
                    not any(p in to for p, _ in (*t.inputs, *t.reads)):
                continue
            moved = replace(t, id=f"{t.id}^{kind}", label=f"{t.label} (earthbent)", inputs=_renamed_arcs(t.inputs, to),
                            outputs=_renamed_arcs(t.outputs, to), reads=_renamed_arcs(t.reads, to), guards=list(t.guards),
                            resets=list(t.resets), transfers=list(t.transfers), provenance={**t.provenance, "sourceKind": kind})
            if any(p in to.values() for p, _ in moved.inputs) and not any(p in to.values() for p, _ in moved.outputs):
                moved.inputs.append((f"creatures:{side}", const(1)))  # it leaves the battlefield
            self.net.add(moved)

    def earth_returns(self) -> None:
        """An earthbent land that dies or is exiled comes back tapped, a land only."""
        for t in list(self.net.transitions.values()):
            for side, kind, zone in self._leaving(t):
                land = str((self.net.kinds.get((side, kind)) or {}).get("card"))
                if not kind.endswith(EARTH) or zone not in {"gy", "exile"}:
                    continue
                # the lands bent are their player's own (`earthbends`): one another player took comes back
                # to that player
                owner = owner_of(side, kind)
                back = self.net.place(f"earthBack:{owner}:{land}:{zone}", "rule", owner)
                t.outputs.append((back, const(1)))
                if f"{back}:return" in self.net.transitions:
                    continue
                entered = self.enter_arcs(owner, land, self.definitions[owner][land])
                from_zone = [(f"gy:{owner}:{land}", const(1)), (f"gy:{owner}", const(1))] if zone == "gy" else \
                    [(f"exile:{owner}", Least(const(1), tokens(f"exile:{owner}")))]
                self._picked_enter(self.net.add(Transition(
                    f"{back}:return", "return", owner, land, f"{land} returns tapped", urgent=True,
                    inputs=[(back, const(1)), *from_zone],
                    outputs=[(f"tapped:{owner}:{land}" if p == f"bf:{owner}:{land}" else p, w) for p, w in entered],
                    provenance={"card": land, "returns": land, "picks": land})))

    def tapped_creature_mana(self) -> None:
        """"Whenever you tap a creature for mana, add an additional {G}" (a triggered mana ability, CR 605.1b: it
        does not use the stack): each mana move that taps a creature adds it, once per copy of the card in play."""
        for side in self.net.players:
            for name, definition in sorted(self.definitions[side].items()):
                for rule in definition.get("rules") or []:
                    event = rule.get("event") or {} if isinstance(rule, Mapping) else {}
                    if event.get("kind") != "controlledPermanentManaAbilityActivated":
                        continue
                    where, added = event.get("where") or {}, _mana_added(rule)
                    if where != {"kind": "cardTypeContains", "value": "Creature"} or len(added) != 1:
                        self.net.unclassified["trigger:controlledPermanentManaAbilityActivated"] += 1
                        continue
                    copies = self.on_battlefield(side, name).terms
                    for t in self.net.transitions.values():
                        if t.kind == "mana" and t.side == side and any(
                                p.startswith(f"tapped:{side}:") and (side, p.split(":", 2)[2]) in self.net.kinds for p, _ in t.outputs):
                            units = added[0][1]
                            t.outputs += [*((f"mana:{side}:{c}", Lin(0.0, tuple((n, p, False) for _, p, _ in copies))) for c, n in units.items()),
                                          (f"mana:{side}", Lin(0.0, tuple((sum(units.values()), p, False) for _, p, _ in copies)))]

    def counter_locks(self) -> None:
        """"Whenever a player casts a spell with mana value equal to the number of charge counters on this, counter it"
        (`_counter_lock`): one place per mana value a spell here has (`lock:side:card:n`: its copies with n counters);
        no spell of that mana value is cast by anyone while one is there. It would only be lost: the casts made for
        what they trigger are left out."""
        locks = [(side, name) for side in self.net.players for name, definition in sorted(self.definitions[side].items())
                 if any(isinstance(r, Mapping) and _counter_lock(r) is not None for r in definition.get("rules") or [])]
        if not locks:
            return
        most = int(max(_mana_value(d) for side in self.net.players for d in self.definitions[side].values()))
        places = {(lock, n): self.net.place(f"lock:{lock[0]}:{lock[1]}:{n}", "rule", lock[0])
                  for lock in locks for n in range(most + 1)}
        for t in self.net.transitions.values():
            if t.kind == "cast" and (t.side, t.card) in locks and (n := t.provenance.get("x")) is not None and int(n) <= most:
                t.outputs.append((places[((str(t.side), str(t.card)), int(n))], const(1)))
            for side, kind, _ in self._leaving(t):
                if (side, kind) in locks:
                    t.resets += [places[((side, kind), n)] for n in range(most + 1)]
            if t.kind != "cast" or t.side is None or (definition := self.definitions[t.side].get(str(t.card))) is None or \
                    "cantBeCountered" in repr(definition.get("rules")):
                continue
            value = int(_mana_value(definition) + str(definition.get("manaCost") or "").count("{X}") * float(t.provenance.get("x") or 0))
            t.guards += [Guard(places[(lock, value)], "<=", const(0), "prohibition") for lock in locks if value <= most]

    def countered_triggers(self) -> None:
        """A spell that counters a triggered ability (Stifle): one cast per trigger that can wait, which it takes
        away. A trigger with nothing to choose resolves at once (`forced_triggers`) unless its opponent or its
        controller holds such a spell: it then waits, no step ending before it is resolved or countered."""
        if not self.ability_counters:
            return
        waiting: dict[str, list[Transition]] = defaultdict(list)
        for t in self.net.transitions.values():
            for p, _ in t.inputs:
                if p.startswith("trig:") and t.kind == "trigger":
                    waiting[p].append(t)
        answers = [t for t in self.net.transitions.values() if t.kind == "cast" and t.side is not None and
                   (t.side, str(t.card)) in self.ability_counters]
        for t in answers:
            for place in sorted(waiting):
                self.net.add(replace(
                    t, id=f"{t.id}@{place}", label=f"{t.label}, countering {place.split(':', 2)[2]}'s trigger",
                    inputs=[*t.inputs, (place, const(1))], outputs=list(t.outputs), reads=list(t.reads), guards=list(t.guards),
                    resets=list(t.resets), transfers=list(t.transfers), provenance={**t.provenance, "countersTrigger": place}))
        held = [f"hand:{side}:{name}" for side, name in sorted(self.ability_counters)]
        none = Guard(held[0], "<=", Lin(0.0, tuple((-1.0, p, False) for p in held[1:]), floor=-BIG_GUARD))
        some = Guard(held[0], ">=", Lin(1.0, tuple((-1.0, p, False) for p in held[1:]), floor=-BIG_GUARD))
        waits = []
        for place, moves in sorted(waiting.items()):
            waits.append(Guard(place, "<=", const(0), ORDER))
            for t in moves:
                if t.urgent:
                    t.guards.append(none)
                    self.net.add(replace(t, id=f"{t.id}~answerable", urgent=False, guards=[*t.guards[:-1], some],
                                         inputs=list(t.inputs), outputs=list(t.outputs), reads=list(t.reads),
                                         resets=list(t.resets), transfers=list(t.transfers), provenance=dict(t.provenance)))
        for t in self.net.transitions.values():
            if t.kind == "pass":
                t.guards.extend(waits)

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
        plan would rather skip it). Run last, once every transition exists."""
        consumers: dict[str, list[Transition]] = defaultdict(list)
        for t in self.net.transitions.values():
            for place, _ in t.inputs:
                if place.startswith("trig:"):
                    consumers[place].append(t)
        for ts in consumers.values():
            ts = [t for t in ts if not t.provenance.get("noTarget")]  # its no-target removal waits on none
            # the card a discard takes (`_named_discards`) is no choice of the trigger's: the
            # discarding player's, which the net leaves to the hand's order
            if len({t.id.split("~discard:", 1)[0] for t in ts}) == 1 and \
                    all(t.kind == "trigger" and t.id.startswith("trigger:") for t in ts):
                for t in ts:
                    t.urgent = True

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

    def _nth_draw(self, place: str) -> Expr:
        """A gate that holds as the Nth card of the turn is drawn: N - 1 were drawn before it."""
        side, n = self.nth_draws[place]
        return self._nth(f"drawnThisTurn:{side}", n)

    def turn_draws(self) -> None:
        """The place that counts a player's cards drawn this turn, for the triggers on the Nth one (`nth_draws`) and the
        limits (`counted_draws`). Run before the turn is built, whose first step empties it."""
        for side in sorted({side for side, _ in self.nth_draws.values()} | self.counted_draws):
            self.net.place(f"drawnThisTurn:{side}", "counter", side, conserved=False)

    def _other_face(self, t: Transition, side: str, name: str, how: str) -> list[Transition]:
        """The permanent turned to its other face (`_turns_over`), from each place it may be in: a new permanent when it
        was exiled and returned, else the same one, as tapped or ready as it was. Gone already, nothing happens."""
        back = self.backs[side][name]
        after = str(back["name"])
        creature = (side, name) in self.net.kinds
        left = [arc for arc in self.enter_arcs(side, name, self.definitions[side][name]) if arc[0].split(":", 1)[0] in {
            "perms", "creatures", "artifacts", "lands"}]
        came = self.enter_arcs(side, after, back)
        out = [replace(t, id=f"{t.id}:gone", label=f"{t.label} (it is gone)", inputs=list(t.inputs), reads=list(t.reads),
                       outputs=list(t.outputs), guards=[*t.guards, *self._none_left(side, name)], resets=list(t.resets),
                       transfers=list(t.transfers), provenance={**t.provenance, "declined": True})]
        for zone in SACRIFICE_ZONES if creature else ("bf", "tapped"):
            here = f"{zone}:{side}:{name}"
            if here not in self.net.places and zone != "bf":
                continue
            entry = came if how == "returns" else [(f"{zone}:{side}:{after}" if p.split(":", 1)[0] in IDLE_ZONES else p, w)
                                                   for p, w in came]
            out.append(replace(
                t, id=f"{t.id}{'' if zone == 'bf' else '@' + zone}", inputs=[*t.inputs, (here, const(1)), *left],
                outputs=[*t.outputs, *entry], reads=list(t.reads), guards=list(t.guards), resets=list(t.resets),
                transfers=list(t.transfers), provenance={**t.provenance, "turnsOver": after}))
        return out

    def turned_by_digs(self) -> None:
        """The permanent a card looked at turns over (`_turned_by`): done at once, wherever it is on the battlefield."""
        for place in [p for p in self.net.places if p.startswith("turns:")]:
            _, side, name = place.split(":", 2)
            if name in self.backs.get(side, {}):
                for t in self._other_face(Transition(
                        f"turns:{side}:{name}", "clear", side, name, f"{name} transforms", urgent=True,
                        inputs=[(place, const(1))], provenance={"card": name}), side, name, "transforms"):
                    self.net.add(t)

    def damage_dealt(self) -> None:
        """The damage dealt to a player this turn (`damaged:side`), for the abilities that ask how much: from every combat
        hit, and from every spell or ability that deals damage and makes that player lose life no other way."""
        counted = [q for q in self.net.players if f"damaged:{q}" in self.net.places]
        for t in self.net.transitions.values() if counted else ():
            definition = self.definitions.get(str(t.side), {}).get(str(t.card)) or {}
            told = {str(e.get("kind")) for e in _walk_effects(definition.get("rules") or [])}
            if t.kind in {"hit", "strike"} or t.kind != "pass" and "dealDamage" in told and "loseLife" not in told:
                t.outputs += [(f"damaged:{q}", w) for q in counted for p, w in list(t.outputs)
                              if p == f"lifeLost:{q}" and (q != t.side or t.kind in {"hit", "strike"})]

    def _none_left(self, side: str, name: str) -> list[Guard]:
        """No copy of the permanent is on the battlefield."""
        if (side, name) in self.net.kinds:
            return [self._count_guard(side, name, "<=", 0.0)]
        return [Guard(f"{zone}:{side}:{name}", "<=", const(0)) for zone in ("bf", "tapped")]

    def draw_signals(self) -> None:
        """Each card a player draws (CR 121.2) fires the triggers that listen to that player's
        draws: one token per copy of the listening card on the battlefield. Every draw move gets
        it, whichever pass made it (an unseen card, a known top card), and once. Run last."""
        for t in self.net.transitions.values():
            if t.kind != "draw" or t.side not in self.net.players or {"digs", "gives", "exiles", "again"} & set(t.provenance):
                continue
            fed = [(place, Least(weight, self._nth_draw(place)) if place in self.nth_draws else weight)
                   for place, weight in self.signal(f"cardDrawn:{t.side}")]
            if t.side in self.counted_draws or any(q == t.side for q, _ in self.nth_draws.values()):
                t.outputs.append((f"drawnThisTurn:{t.side}", const(1)))
            if not {p for p, _ in fed} & {p for p, _ in t.outputs}:
                t.outputs += fed

    def player_signals(self) -> None:
        """A player's life gain (each event, CR 119.9) and discard (each card discarded, CR
        701.9a) fire the triggers that listen to that player: one token per copy of the
        listening card on the battlefield, per card discarded; "one or more cards" once per move
        that discards (the cards an effect asks a player for are discarded one move each,
        `discard_requests`: such a trigger fires for each of them, more than the rules give it when
        one effect takes several). Draws: `draw_signals`."""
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
                        t.outputs += [(place, weight if w.constant() is not None else Least(weight, w))
                                      for place, weight in self.signal(f"cardsDiscarded:{side}")]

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
                    if place in self.event_amounts and event != "declaredAttacker":
                        t.outputs += [(self.event_amounts[place], w) for p, w in list(t.outputs)
                                      if p.startswith("lifeLost:") and p != f"lifeLost:{side}"]
                elif event == "combatDamageToPlayer" and t.kind == "strike":
                    # a blocked trampler's excess, or what it tramples over several blockers
                    excess = [w for p, w in t.outputs if p.startswith("lifeLost:") and p != f"lifeLost:{side}"]
                    if excess:
                        t.outputs.append((place, Least(const(1), excess[0])))
                        if place in self.event_amounts:
                            t.outputs.append((self.event_amounts[place], excess[0]))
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
        definition = self.definition_of(side, kind, info)
        return definition is not None and self.kind_accepts(definition, info, where)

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
                            held = f"mctr:{side}:{kind}"
                            t.outputs.append(((w.get("kinds") or {}).get(kind, w["place"]), Unless(held, const(1))
                                              if w.get("bare") == "-1/-1" and held in self.net.places else const(1)))
                        continue
                    where, counter = _counter_filter(w["where"])
                    if side not in w["sides"] or not self._watched(side, card, creature, where):
                        continue
                    # the watcher's copies there as the event began: those that died with it in
                    # the same check too (`dying:`, CR 603.10a)
                    dying = f"dying:{w['side']}:{w['card']}"
                    presence: Expr = Lin(-1.0 if (w["another"] and leaving_self) else 0.0,
                                         tuple((1.0, f"{z}:{w['side']}:{w['card']}", False) for z in BATTLEFIELD_ZONES) +
                                         (((1.0, dying, False),) if dying in self.net.places else ()),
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
                        fired = self.card_trigger(fired, side, card, zone, owner_of(side, kind))
                        if fired is None:
                            continue
                    t.outputs.append((fired, presence))
                    t.provenance = {**t.provenance, "fires": [*t.provenance.get("fires", []), fired]}

    def from_elsewhere(self) -> None:
        """"Whenever you cast a spell from anywhere other than your hand" (`cast_origins`): the casts from another zone
        than the one asked do not fire it. Run once every cast is built."""
        for t in self.net.transitions.values() if self.cast_origins else ():
            if t.kind != "cast" or t.side is None:
                continue
            zones = {{"hand": "hand", "gy": "graveyard", "lib": "library", "exile": "exile"}.get(p.split(":", 1)[0])
                     for p, _ in t.inputs if p.split(":", 1)[1:] and p.split(":", 1)[1].startswith(f"{t.side}:{t.card}")}
            t.outputs = [arc for arc in t.outputs if (asked := self.cast_origins.get(arc[0])) is None
                         or (asked[1] in zones) == asked[0]]

    def graveyard_arrivals(self) -> None:
        """Cards put into a graveyard fire the triggers that watch it (`_arrival`): each move that puts one there by name
        (a death, a discard, a sacrifice, a spell that resolved), one token per copy of the watching card. "One or more"
        fires once for the whole move (`:any`). `net.arrivals` says the same for the cards a mill turns over, which the
        order of the library names (`turn_tree`). Run once every move is built, before the forced triggers."""
        from .graph import other

        own: set[str] = set()
        for watch in self.arrivals:
            side, card = str(watch["side"]), str(watch["card"])
            here = tokens(self.net.place(f"gy:{side}:{card}", "card", side)) if watch["yard"] else self.on_battlefield(side, card)
            whose = self.net.players if watch["owner"] is None else \
                (other(side),) if watch["owner"] in {"opponentsOf", "opponent"} else (side,)
            watched = {(q, name) for q in ((side,) if watch["self"] else whose) for name, d in self.definitions.get(q, {}).items()
                       if (name == card if watch["self"] else not watch["where"] or self._matches(d, watch["where"]))}
            place = str(watch["place"])
            fired = place
            if watch["once"]:
                fired = self.net.place(f"{place}:any", "event", side)
                self.net.add(Transition(f"trigger:{side}:{card}:any:{place.rsplit(':', 1)[1]}", "clear", side, card, f"{card} triggers once",
                                        inputs=[(fired, const(1))], outputs=[(place, here)], resets=[fired], urgent=True,
                                        provenance={"card": card, "fires": [place]}))
            weight: Expr = const(1) if watch["self"] or watch["once"] else here
            if watch["self"] and not watch["once"]:
                own.add(fired)
            for q, name in watched:
                self.net.arrivals.setdefault((q, name), []).append((fired, weight, watch["from"]))
        for t in self.net.transitions.values() if self.net.arrivals else ():
            left = {p.split(":", 1)[1] for p, _ in t.inputs if p.startswith("lib:") and p.count(":") >= 2}
            died = {(owner_of(q, kind), str((self.net.kinds.get((q, kind)) or {}).get("card") or kind)) for q, kind, zone in self._leaving(t) if zone == "gy"}
            for p, w in list(t.outputs):
                zone, _, rest = p.partition(":")
                q, _, name = rest.partition(":")
                for fired, weight, origin in self.net.arrivals.get((q, name), []) if zone == "gy" else ():
                    if origin == "library" and rest not in left or origin == "battlefield" and (q, name) not in died:
                        continue
                    if w.constant() != 1.0:  # its own: as many times as there are copies; another's: the watching copies, if any came
                        weight = w if fired in own else Least(_times(w, BIG_GUARD), weight)
                    t.outputs.append((fired, weight))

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
        left the stack, it is sacrificed (CR 714.4). An ability a chapter gave it is used from that chapter on."""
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
            for t in self.net.transitions.values():
                if t.card == name and t.side == side and t.provenance.get("turnsOver"):
                    t.inputs.append((lore[final], const(1)))  # its counters go with it
                # an ability a chapter gave it asks for one that has come that far (`with_chapter_abilities`)
                index = t.provenance.get("ability") if t.card == name and t.side == side and t.kind in ("mana", "activate") else None
                rules = definition.get("rules") or []
                since = rules[index].get("fromChapter") if isinstance(index, int) and index < len(rules) else None
                if isinstance(since, int) and since <= final:
                    t.guards = [*t.guards, Guard(lore[since], ">=", Lin(1.0, tuple((-1.0, p, False) for p in lore[since + 1:]),
                                                                        floor=0.0))]
            last = [place for chapter, place in chapters if chapter == final]
            land = [(f"lands:{side}", const(1))] if _is_type(definition, "Land") else []
            for place in sorted(here & set(self.net.places)):  # (tapped too, once a chapter gave it a use)
                zone = place.split(":", 1)[0]
                self.net.add(Transition(
                    f"saga:{side}:{name}:sacrificed{'' if zone == 'bf' else ':' + zone}", "sacrifice", side, name,
                    f"{name} is sacrificed (last chapter)", urgent=True,
                    guards=[Guard(chapter, "<=", const(0)) for chapter in last],
                    inputs=[(lore[final], const(1)), (place, const(1)), (f"perms:{side}", const(1)), *land],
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
                    if not links or q != side and _enchants_own(self.definitions[side].get(name) or {}):
                        continue  # not attached, or an Aura on its controller's creatures only
                    fired = place
                    if place in self.card_triggers:
                        # "return that card": the card the creature was (none for a token)
                        split = None if info.get("token") or not info.get("cardCopy") else \
                            self.card_trigger(place, q, str(info.get("card")), zone, owner_of(q, kind))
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
                        self.copy_kind(side, card, plan["copy"], legendary=not plan["notLegendary"])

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
            if place == WAS_CAST:
                continue  # (it was not cast)
            outputs.append((self._pending_enter(side, card, f"if{k}", ins, outs, more, condition=(place, least)),
                            const(1)))
        return inputs, outputs

    def card_trigger(self, place: str, q: str, card: str, zone: str, owner: str) -> str | None:
        """The trigger place of `place` (a trigger acting on the card its event names,
        `card_triggers`) for the card `card` of `q` that left the battlefield to `zone` of its `owner`, and its
        resolution, built once: the card moves from that zone ("exile it", "return that card to
        the battlefield" with its enter triggers, "return it to its owner's hand"), then a token
        copy of it enters ("If you do, create a token that's a copy of it", with the card's enter
        triggers, CR 707.2). A move needs the card still there; with it gone the trigger does
        nothing. None (not built) for another player's card, a card in another zone than the
        graveyard or exile, or a copy of a noncreature card."""
        spec = self.card_triggers[place]
        side, name, index, plan = spec["side"], spec["card"], spec["index"], spec["plan"]
        definition = self.definitions.get(q, {}).get(card)
        copy = bool(plan["copied"])
        if q != side or definition is None or zone not in {"gy", "exile"} or \
                (copy and not _is_type(definition, "Creature")) or owner != q and plan["to"] not in {None, "exile", "hand"}:
            if (place, q, card, zone) not in self.not_built:  # once, not per move that reaches it
                self.not_built.add((place, q, card, zone))
                self.net.unclassified["trigger:eventCard:notBuilt"] += 1
            return None
        named = card if owner == q else f"stolen:{card}"
        at = f"{place}@{named}" + ("" if zone == "gy" else f":{zone}")
        if at in self.net.places:
            return at
        self.net.place(at, "event", side, f"{self.net.places[place].label} ({card})")
        held = [(f"gy:{owner}:{card}", const(1)), (f"gy:{owner}", const(1))] if zone == "gy" else [(f"exile:{owner}", const(1))]
        inputs: list[tuple[str, Expr]] = [(at, const(1))]
        outputs: list[tuple[str, Expr]] = []
        to = plan["to"]
        if to is not None:
            inputs += held
            if to == "exile":
                outputs.append((f"exile:{owner}", const(1)))
            elif to == "hand":
                outputs += [(f"hand:{owner}:{card}", const(1)), (f"hand:{owner}", const(1))]
            else:  # the battlefield, under its controller's control: it enters as itself
                ins, outs = self._enter_triggers(q, card)
                inputs += ins
                outputs += [*self.enter_arcs(q, card, definition), *outs]
        if copy:
            token = self.copy_kind(q, card, plan["copy"], legendary=not plan["notLegendary"])
            info = self.net.kinds[(q, token)]
            ready = "haste" in info["keywords"]
            ins, outs = self._enter_triggers(q, card)
            inputs += ins
            outputs += self.times_tokens(q, [
                (f"creatures:{q}", const(1)), (f"perms:{q}", const(1)),
                (f"{'bf' if ready else 'new'}:{q}:{token}", const(1)),
                *([(f"artifacts:{q}", const(1))] if _is_type(definition, "Artifact") else []),
                *self._tokens_enter(q, token, const(1), {"Creature", *_permanent_types(definition)}), *outs])
        suffix = f"@{named}" + ("" if zone == "gy" else f":{zone}")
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
        for t in list(self.net.transitions.values()):
            for q, kind, zone in self._leaving(t):
                info = self.net.kinds.get((q, kind))
                card = str(info.get("card")) if info and info.get("card") else kind
                creature = info is not None or _is_type(self.definitions.get(q, {}).get(card, {}), "Creature")
                for listener, spec in self.installed.items():
                    event, side = spec["event"], spec["side"]
                    if event.get("kind") == "spellCast":
                        continue  # fired by the casts (`cast_signal`)
                    if event.get("kind") == "permanentDied" and not (zone == "gy" and creature):
                        continue
                    sides = self.event_sides(event, side)
                    where, _ = _counter_filter(event.get("where"))
                    if q not in sides or not self._watched(q, card, creature, where) or \
                            (event.get("excludeSource") and q == side and card == spec["card"]):
                        continue
                    t.outputs.append((spec["pending"], tokens(listener)))
                    t.provenance = {**t.provenance, "fires": [*t.provenance.get("fires", []), spec["pending"]]}

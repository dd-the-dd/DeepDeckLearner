"""Net builder, layer 8: Auras and Equipment.

Owns the variants of an Aura cast by what it enchants, the links of an attachment to its
permanent, what happens when either leaves, equip, and the abilities an Aura gives.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from .petri_build_zones import ZonesBuilder
from .petri_ir import _is_type, _number
from .petri_kinds import (
    LIFE_ON_DAMAGE,
    RESTRICTIONS,
    UNKNOWN_KINDS,
    _land_aura_kind,
    _present,
    derive_kind,
    in_play_places,
    lineage,
    protected_colors,
    same_kind,
)
from .petri_net import (
    BIG_GUARD,
    Expr,
    Guard,
    Least,
    Lin,
    PetriNet,
    Transition,
    _renamed_arcs,
    carried_const,
    const,
    expr_reads,
    tokens,
)
from .petri_zones import BATTLEFIELD_ZONES, IDLE_ZONES, sorcery_window


def _sacrifices_when_unattached(definition: Mapping[str, Any]) -> bool:
    """An Equipment or Aura whose own trigger on becoming unattached sacrifices the permanent it
    was attached to (`permanentUnattached` of itself, `sacrificePermanent` of the triggering one)."""
    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("kind") != "triggeredAbility":
            continue
        event = rule.get("event") or {}
        if event.get("kind") == "permanentUnattached" and (event.get("object") or {}).get("kind") == "self" and \
                any(isinstance(e, Mapping) and e.get("kind") == "sacrificePermanent"
                    and (e.get("permanent") or {}).get("kind") == "triggeringPermanent" for e in rule.get("effects") or []):
            return True
    return False


def _enchants_land(definition: Mapping[str, Any]) -> bool:
    """An Aura that may enchant any land ("enchant land")."""
    return "Aura" in str(definition.get("typeLine") or "") and \
        _enchant_filter(definition) == {"kind": "cardTypeContains", "value": "Land"}


def _enchant_filter(definition: Mapping[str, Any]) -> Any:
    """The `where` of an Aura's enchant keyword (what it may enchant)."""
    for rule in definition.get("rules") or []:
        if isinstance(rule, Mapping) and (rule.get("ability") or {}).get("kind") == "enchant":
            return (rule.get("ability") or {}).get("where")
    return None


def _per_attachment(definition: Mapping[str, Any]) -> tuple[float, float]:
    """The power and toughness a creature gains per permanent attached to it, from a static on
    itself whose amount counts the permanents attached to it (`k * count` or `count`)."""
    out = [0.0, 0.0]
    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping) or rule.get("kind") != "staticAbility":
            continue
        for modifier in rule.get("modifiers") or []:
            if not isinstance(modifier, Mapping) or (modifier.get("objects") or {}).get("kind") != "self":
                continue
            for index, key in enumerate(("power", "toughness")):
                out[index] += _per_attached_count(modifier.get(key))
    return out[0], out[1]


def _per_attached_count(quantity: Any) -> float:
    if not isinstance(quantity, Mapping):
        return 0.0
    kind = quantity.get("kind")
    if kind == "countPermanents" and "attachedTo" in str(quantity.get("where")):
        return 1.0
    if kind == "multiply":
        left, right = quantity.get("left") or {}, quantity.get("right") or {}
        for factor, count in ((left, right), (right, left)):
            if isinstance(factor, Mapping) and factor.get("kind") == "integer":
                return _number(factor.get("value")) * _per_attached_count(count)
    return 0.0


def off_side_gains(net: PetriNet) -> None:
    """The Aura moves onto the creatures of the side the Aura is not meant for (`unlikely`: a search
    leaves them out) that the net holds a reason to make. They stay moves of a search, tried after
    the others (provenance `last`, the reason):

    - `count`: an amount counts the Aura itself (devotion, a number of enchantments). The host that
      stays longest keeps the count, whichever side it is on;
    - `trigger`: the move sets off a trigger of its player's;
    - `bonus`: a part of a mixed Aura (+2/-1) helps its player's own creature;
    - `death`: it lowers the toughness of a creature whose death sets off a trigger of its player's.

    Read from the arcs. Run once every move is built."""
    off_side = [t for t in net.transitions.values() if t.provenance.get("unlikely") and "enchants" in t.provenance]
    if not off_side:
        return
    counted: set[str] = set()
    deaths: set[tuple[str, str]] = set()  # (a trigger's side, the place of a creature whose death sets it off)
    for t in net.transitions.values():
        for place, weight in t.outputs:
            if t.kind != "fall" and not place.startswith("leftThisTurn:"):
                counted |= expr_reads(weight)
        if t.urgent and (fed := {p.split(":", 2)[1] for p, _ in t.outputs if p.startswith("trig:")}):
            deaths |= {(side, p) for p, _ in t.inputs if p.startswith("bf:") for side in fed}
    for t in off_side:
        side, kind = str(t.side), str(t.provenance["enchants"])
        change = {p: w.const for p, w in t.outputs if isinstance(w, Lin) and p.startswith(("boost:", "tough:"))}
        reason = None
        if any(p.split(":", 2)[2:] == [str(t.card)] or p.split(":", 2)[2:] == [str(t.provenance.get("returns"))]
               for p, _ in t.outputs if p in counted and p.startswith(f"bf:{side}:")):
            reason = "count"
        elif any(p.startswith(f"trig:{side}:") for p, _ in t.outputs):
            reason = "trigger"
        elif any(change.get(f"{stat}:{side}:{kind}", 0.0) > 0 for stat in ("boost", "tough")):
            reason = "bonus"
        elif any(change.get(f"tough:{q}:{kind}", 0.0) < 0 and (side, f"bf:{q}:{kind}") in deaths for q in net.players):
            reason = "death"
        if reason:
            t.provenance = {**{k: v for k, v in t.provenance.items() if k != "unlikely"}, "last": reason}


class AttachmentsBuilder(ZonesBuilder):
    """Auras and Equipment."""

    def attach_variants(self, base: Transition, side: str, name: str) -> list[Transition]:
        """An Aura that gives the creature it enchants power, toughness or keywords: one cast per
        creature kind it may enchant (mine for a bonus, the opponent's for a malus). Power and
        toughness alone add to the kind's `boost` and `tough`; keywords move one creature to a
        derived kind `kind+keywords` (its body with the bonus), for as long as the Aura stays.
        A creature that grows with each Aura or Equipment attached to it (a static on itself
        counting the permanents attached to it) grows by that much more. The creature may have
        entered this turn (`new`). An Aura that gives nothing the net reads: `_link_variants`."""
        if _enchants_land(self.definitions.get(side, {}).get(name) or {}):
            return self.land_attach_variants(base, side, name)
        attached = getattr(self, "attached", {}).get(f"{side}:{name}")
        if (side, name) in self.net.equipment or _is_type(self.definitions.get(side, {}).get(name) or {}, "Equipment"):
            return [base]  # an Equipment enters attached to nothing (`equipment_moves`)
        if not attached or (not attached["power"] and not attached["toughness"] and not attached["keywords"]
                            and not attached.get("counted")):
            return self._link_variants(base, side, name)
        from .graph import other

        malus = attached["power"] < 0 or attached["toughness"] < 0 or bool(RESTRICTIONS & attached["keywords"])
        # the side it is meant for first; an Aura whose enchant filter names no controller may also
        # go on the other side's creature (a bonus on a creature that cannot block anyway)
        owners = [other(side) if malus else side]
        definition_of_aura = self.definitions.get(side, {}).get(name, {})
        if "controller" not in str(_enchant_filter(definition_of_aura)):
            owners.append(side if malus else other(side))
        # "whenever enchanted creature deals damage, you gain that much life": its controller gains
        # what the creature deals on whichever side it is (`_foreign_lifegain`), a line of its own
        foreign_gain = LIFE_ON_DAMAGE in attached["keywords"]
        out: list[Transition] = []
        for (q, kind), info in sorted(self.net.kinds.items(), key=lambda item: (owners.index(item[0][0])
                                                                               if item[0][0] in owners else 9, item[0][1])):
            if q not in owners or kind in UNKNOWN_KINDS:
                continue
            definition = self.definitions.get(q, {}).get(str(info.get("card")), {})
            more_power, more_toughness = _per_attachment(definition)
            power, toughness = attached["power"] + more_power, attached["toughness"] + more_toughness
            # on the other side's creature (kept only to follow the Engine) the keywords are left
            # out: a derived kind there would add its whole combat to the net; unless the Aura
            # restricts its blocks, which is why it goes there
            # haste is left out too: it only lifts summoning sickness, which the Aura's move onto
            # a creature that entered this turn does (`new` to `bf`), and a derived kind per Aura
            # with haste doubled the combat of the kinds it may enchant
            extra = sorted(attached["keywords"] - set(info["keywords"]) - {"haste"}) \
                if q == owners[0] or RESTRICTIONS & attached["keywords"] else []
            self.net.place(f"enchants:{side}:{name}:{q}:{kind}", "rule", side)  # the reader fills it
            # on a creature that entered this turn (`new`) too: with haste from the Aura, it may attack
            hasty = "haste" in attached["keywords"]
            if extra:
                derived = derive_kind(self.net, q, kind, extra, power=info["power"] + power,
                                      toughness=info["toughness"] + toughness)
                self.net.aura_kinds[(side, name, q, kind)] = derived
                inputs = [(f"bf:{q}:{kind}", const(1))]
                outputs = [(f"bf:{q}:{derived}", const(1))]
                arrived = [([(f"new:{q}:{kind}", const(1))], [(f"{'bf' if hasty else 'new'}:{q}:{derived}", const(1))])]
            else:
                inputs, outputs = [], [(f"boost:{q}:{kind}", carried_const(power)),
                                       (f"tough:{q}:{kind}", carried_const(toughness))]
                arrived = [([(f"new:{q}:{kind}", const(1))], [(f"bf:{q}:{kind}", const(1))])] if hasty else []
            holder = derived if extra else kind
            outputs.append((self.net.place(f"enchants:{side}:{name}:{q}:{holder}", "rule", side), const(1)))
            for counted, target, s, n, per_power, per_toughness in self.count_bonuses_of:
                if (target, s, n) == ("attached", side, name):  # its count bonus as it is now
                    outputs += [(f"boost:{q}:{holder}", Lin(0.0, ((per_power, counted, False),), floor=-1e9)),
                                (f"tough:{q}:{holder}", Lin(0.0, ((per_toughness, counted, False),), floor=-1e9))]
            self.attach_arcs[(side, name)].append(
                (kind, list(inputs), [] if inputs else [(f"bf:{q}:{kind}", const(1))], list(outputs)))
            provenance = {**base.provenance, "enchants": kind,
                          **({"unlikely": True} if q != owners[0] and not foreign_gain else {})}
            out.append(Transition(
                f"{base.id}@{kind}", base.kind, base.side, base.card, f"{base.label} on {kind}",
                inputs=[*base.inputs, *inputs],
                reads=list(base.reads),
                # a creature to enchant: untapped, or (with nothing to move) anywhere on the battlefield
                guards=[*base.guards, *([] if inputs else [_present(q, kind)])],
                outputs=[*base.outputs, *outputs], generic=base.generic, max_fires=base.max_fires,
                provenance=provenance,
            ))
            for moved, put in arrived:
                out.append(Transition(
                    f"{base.id}@{kind}~new", base.kind, base.side, base.card, f"{base.label} on {kind} (entered this turn)",
                    inputs=[*base.inputs, *moved], reads=list(base.reads), guards=list(base.guards),
                    outputs=[*base.outputs, *put, *[arc for arc in outputs if not arc[0].startswith("bf:")]],
                    generic=base.generic, max_fires=base.max_fires, provenance=provenance,
                ))
        return out or [base]

    def _link_variants(self, base: Transition, side: str, name: str) -> list[Transition]:
        """An Aura that gives its creature nothing the net reads but watches it ("when enchanted
        creature dies, return that card to the battlefield", `attached_deaths`): one cast per
        creature kind its enchant filter accepts, on one of them anywhere on the battlefield
        (entered this turn included), which links the Aura to that kind (`enchants:`) so its
        trigger fires as one leaves (`attached_death_signals`). Any other such Aura: its cast
        alone (it falls with no creature, `auras_fall`)."""
        from .graph import other

        definition = self.definitions.get(side, {}).get(name) or {}
        where = _enchant_filter(definition)
        if not any((s, n) == (side, name) for _, s, n in self.attached_deaths) or "Creature" not in str(where):
            return [base]
        owners = [side, *([other(side)] if "controller" not in str(where) else [])]
        out = []
        for (q, kind), info in sorted(self.net.kinds.items(), key=lambda item: (owners.index(item[0][0])
                                                                               if item[0][0] in owners else 9, item[0][1])):
            creature = self.definitions.get(q, {}).get(str(info.get("card")))
            if q not in owners or kind in UNKNOWN_KINDS or not self.kind_accepts(creature, info, where):
                continue
            link = self.net.place(f"enchants:{side}:{name}:{q}:{kind}", "rule", side)
            out.append(replace(
                base, id=f"{base.id}@{kind}", label=f"{base.label} on {kind}", inputs=list(base.inputs),
                reads=list(base.reads), resets=list(base.resets), transfers=list(base.transfers),
                guards=[*base.guards, _present(q, kind)], outputs=[*base.outputs, (link, const(1))],
                provenance={**base.provenance, "enchants": kind, **({"unlikely": True} if q != side else {})}))
        return out or [base]

    def returned_auras(self) -> None:
        """An Aura a move puts onto the battlefield without casting it (returned from a graveyard,
        put from a hand or a library) enters attached to a creature its controller chooses as it
        enters, not targeting (CR 303.4f): the move has one variant per creature kind the Aura may
        enchant, with the arcs of its cast on that kind (`attach_arcs`), the creature ready,
        tapped, just arrived or attacking (it stays so). With no such creature the Aura stays
        where it was (`^none`, CR 303.4g). On the side it is not meant for only when the other
        has no creature for it. Left as it was: an Aura that enchants no creature, one the net
        reads nothing of, and one put with other cards (`returned:aura`, unclassified)."""
        for t in list(self.net.transitions.values()):
            name, side = t.provenance.get("picks"), str(t.side)
            if not isinstance(name, str) or "enchants" in t.provenance:
                continue
            auras = [card for card in self._picked_cards(side, name)
                     if "Aura" in str((self.definitions.get(side, {}).get(card) or {}).get("typeLine") or "")
                     and any(p == f"bf:{side}:{card}" for p, _ in t.outputs)]
            if not auras:
                continue
            hosts = self._aura_hosts(side, name) if auras == [name] else []
            if not hosts:
                self.net.unclassified["returned:aura"] += 1
                continue
            del self.net.transitions[t.id]
            haste = "haste" in (self.attached.get(f"{side}:{name}") or {}).get("keywords", set())
            meant = hosts[0][0]
            for q, kind, inputs, reads, outputs in hosts:
                provenance = {**t.provenance, "returns": name, "enchants": kind,
                              **({"unlikely": True} if q != meant else {})}
                far = [self._no_host(hosts, {meant})] if q != meant else []
                mark = f"^{kind}{'' if q == side else ':' + q}"
                if not inputs:
                    # nothing moves: on one of the kind anywhere on the battlefield
                    self.net.add(replace(
                        t, id=f"{t.id}{mark}", label=f"{t.label} on {kind}", inputs=list(t.inputs),
                        reads=list(t.reads), guards=[*t.guards, *far, _present(q, kind)],
                        outputs=[*t.outputs, *outputs], provenance=provenance))
                for zone in (*IDLE_ZONES, "atk") if inputs else ("new",) if haste else ():
                    if f"{zone}:{q}:{kind}" not in self.net.places:
                        continue
                    if zone == "atk" and any(
                            "vigilance" in self.net.kinds[(q, p.split(":", 2)[2])]["keywords"]
                            for p, _ in outputs if p.startswith(f"bf:{q}:")):
                        continue  # it is tapped already: the net would untap it as combat ends
                    ins, rds, outs = self._attached_in_zone(q, kind, zone, haste, inputs, reads, outputs)
                    self.net.add(replace(
                        t, id=f"{t.id}{mark}{'' if zone == 'bf' else '@' + zone}",
                        label=f"{t.label} on {kind}{'' if zone == 'bf' else ' (' + zone + ')'}",
                        inputs=[*t.inputs, *ins], reads=[*t.reads, *rds], guards=[*t.guards, *far],
                        outputs=[*t.outputs, *outs],
                        # attackers are declared all at once: the haste comes too late for them
                        resets=[*t.resets, *([f"attacks:{q}"] if haste and t.kind == "trigger" else [])],
                        provenance=provenance))
            self._unattached(t, side, name, hosts)

    def _aura_hosts(self, side: str, name: str) -> list[tuple[
            str, str, list[tuple[str, Expr]], list[tuple[str, Expr]], list[tuple[str, Expr]]]]:
        """The creatures the Aura may enchant as it enters: (side, kind, the arcs of its cast on a
        ready one: taken, read, made), the side it is meant for first. A creature with protection
        from its colour is none (CR 702.16c)."""
        from .cast_profile import card_colors

        definition = self.definitions.get(side, {}).get(name) or {}
        where, colors = _enchant_filter(definition), card_colors(definition)
        made: dict[tuple[str, str], tuple[list[tuple[str, Expr]], list[tuple[str, Expr]], list[tuple[str, Expr]]]] = {}
        for kind, inputs, reads, outputs in self.attach_arcs.get((side, name)) or []:
            q = next(p.split(":", 2)[1] for p, _ in [*inputs, *reads] if p.startswith("bf:"))
            made.setdefault((q, kind), (inputs, reads, outputs))
        if not made and "Creature" in str(where):
            # it gives its creature nothing but watches it (`_link_variants`)
            for place in sorted(p for p in self.net.places if p.startswith(f"enchants:{side}:{name}:")):
                q, kind = place.split(":", 4)[3:]
                made[(q, kind)] = ([], [(f"bf:{q}:{kind}", const(1))], [(place, const(1))])
        out = []
        for (q, kind), (inputs, reads, outputs) in made.items():
            info = self.net.kinds.get((q, kind))
            creature = self.definitions.get(q, {}).get(str((info or {}).get("card")))
            if info is None or protected_colors(info["keywords"]) & colors or \
                    where not in (None, {"kind": "cardTypeContains", "value": "Creature"}) and \
                    not self.kind_accepts(creature, info, where):
                continue
            out.append((q, kind, inputs, reads, outputs))
        return sorted(out, key=lambda host: host[0] != out[0][0]) if out else []

    def _no_host(self, hosts: list[Any], sides: set[str]) -> Guard:
        """None of the creatures an Aura may enchant (`_aura_hosts`) is on the battlefield on one
        of `sides`. The pair places of blocked attackers are read once combat is made."""
        kinds = list(dict.fromkeys((q, kind) for q, kind, *_ in hosts if q in sides))
        guard = Guard(f"bf:{kinds[0][0]}:{kinds[0][1]}", "<=", const(0))
        self._host_guards.append((guard, kinds))
        return guard

    def host_guards(self) -> None:
        """Fill the guards of `_no_host` with every place a creature of their kinds may be in."""
        for guard, kinds in self._host_guards:
            others = [p for q, kind in kinds for p in in_play_places(self.net, q, kind) if p != guard.place]
            guard.rhs = Lin(0.0, tuple((-1.0, p, False) for p in others), floor=-BIG_GUARD)

    def _unattached(self, t: Transition, side: str, name: str, hosts: list[Any]) -> None:
        """The move `t` with no creature for the Aura it puts onto the battlefield: the card stays
        in the zone it would have left. Not for a card searched in a library (the search may find
        another), nor an Aura with enter triggers of its own (`picked_enters` added their arcs)."""
        source = next((z for z in ("gy", "hand") if any(p == f"{z}:{side}:{name}" for p, _ in t.inputs)), None)
        if source is None or t.provenance.get("entered"):
            return
        inputs, outputs = list(t.inputs), list(t.outputs)
        for arcs, gone in ((inputs, [(f"{source}:{side}:{name}", const(1)), (f"{source}:{side}", const(1))]),
                           (outputs, self.enter_arcs(side, name, self.definitions[side][name]))):
            for arc in gone:
                if arc not in arcs:
                    return
                arcs.remove(arc)
        self.net.add(replace(
            t, id=f"{t.id}^none", label=f"{t.label}: no creature to enchant", inputs=inputs, outputs=outputs,
            reads=[*t.reads, (f"{source}:{side}:{name}", const(1))],
            guards=[*t.guards, self._no_host(hosts, {q for q, *_ in hosts})], provenance={**t.provenance}))

    def land_attach_variants(self, base: Transition, side: str, name: str) -> list[Transition]:
        """An Aura that enchants a land (`_enchants_land`): one cast per land of its controller's,
        by name, and per state, untapped or tapped. The land it goes on becomes a land of its own,
        `land+Aura` (`_land_aura_kind`, its own `bf:` and `tapped:` places, which the untap step
        untaps), linked to the Aura (`enchants:side:Aura:side:land+Aura`, which the reader also
        fills): the abilities the Aura grants are that land's alone (`aura_abilities`), so one
        Aura lends them to one land, and only while it is untapped. Its own mana abilities are the
        land's. Elsewhere (a land counted, tapped for a cost or destroyed by name) it is no land of
        that name."""
        out = []
        for land, definition in sorted(self.definitions.get(side, {}).items()):
            ready = f"bf:{side}:{land}"
            if land in self.pieces[side] or not _is_type(definition, "Land") or ready not in self.net.places:
                continue
            enchanted = _land_aura_kind(land, name)
            self.enchanted_lands[(side, enchanted)] = land
            link = self.net.place(f"enchants:{side}:{name}:{side}:{enchanted}", "rule", side)
            for zone in ("bf", "tapped"):
                taken = self.net.place(f"{zone}:{side}:{land}", "card", side)
                put = self.net.place(f"{zone}:{side}:{enchanted}", "card", side)
                out.append(replace(
                    base, id=f"{base.id}@{land}" + ("" if zone == "bf" else ":tapped"),
                    label=f"{base.label} on {land}" + ("" if zone == "bf" else " (tapped)"),
                    inputs=[*base.inputs, (taken, const(1))], reads=list(base.reads), guards=list(base.guards),
                    resets=list(base.resets), transfers=list(base.transfers),
                    outputs=[*base.outputs, (put, const(1)), (link, const(1))],
                    provenance={**base.provenance, "enchants": land, "enchantsTapped": zone == "tapped"}))
        return out or [base]

    def animated_variants(self) -> None:
        """A permanent that becomes a creature (`_animation`, its kind `card+creature`):
        - its activation from a tapped permanent too (it stays tapped), unless its cost taps it:
          then the tapped permanent is the one that becomes a creature, and an untapped one pays;
        - a land played this turn (`fresh:`, until the next turn) becomes a summoning-sick
          creature (`new:`, CR 302.6), the others a ready one;
        - its mana abilities while it is a creature (`card+creature` taps for the same mana).
        Run once the activations, the land plays and the mana abilities are built."""
        animated = {(str(info.get("base")), q): kind for (q, kind), info in self.net.kinds.items() if info.get("animated")}
        if not animated:
            return
        for card, q in animated:
            self.net.place(f"fresh:{q}:{card}", "zone", q)
        for t in list(self.net.transitions.values()):
            kind = animated.get((str(t.card), str(t.side)))
            if kind is None:
                continue
            q, card = str(t.side), str(t.card)
            ready, tapped, fresh = f"bf:{q}:{card}", f"tapped:{q}:{card}", f"fresh:{q}:{card}"
            made = f"bf:{q}:{kind}"
            if t.kind == "land":
                t.outputs.append((self.net.place(fresh, "zone", q), const(1)))
            elif t.kind == "mana" and any(p == ready for p, _ in t.inputs):
                swap = {ready: made, tapped: f"tapped:{q}:{kind}"}
                self.net.add(replace(t, id=f"{t.id}@{kind}", inputs=[(swap.get(p, p), w) for p, w in t.inputs],
                                     outputs=[(swap.get(p, p), w) for p, w in t.outputs],
                                     provenance={**t.provenance, "animated": kind}))
            elif t.kind == "activate" and any(p == made for p, _ in t.outputs) and any(p == ready for p, _ in t.inputs):
                if any(p == tapped for p, _ in t.outputs):
                    # its cost taps it: the permanent it tapped becomes the creature, tapped
                    outputs = [(f"tapped:{q}:{kind}" if p == made else p, w) for p, w in t.outputs if p != tapped]
                    inputs = list(t.inputs)
                    inputs.remove(next(arc for arc in inputs if arc[0] == ready))
                    t.outputs, t.inputs = outputs, inputs
                    continue
                self.net.add(replace(
                    t, id=f"{t.id}@tapped", inputs=[(tapped if p == ready else p, w) for p, w in t.inputs],
                    reads=[(tapped if p == ready else p, w) for p, w in t.reads],
                    outputs=[(f"tapped:{q}:{kind}" if p == made else p, w) for p, w in t.outputs],
                    provenance={**t.provenance, "animatedFrom": "tapped"}))
                self.net.add(replace(
                    t, id=f"{t.id}@fresh", inputs=[*t.inputs, (self.net.place(fresh, "zone", q), const(1))],
                    outputs=[(f"new:{q}:{kind}" if p == made else p, w) for p, w in t.outputs],
                    provenance={**t.provenance, "animatedFrom": "fresh"}))
                # a ready one: one of the untapped ones that did not enter this turn
                t.guards = [*t.guards, Guard(ready, ">=", Lin(1.0, ((1.0, fresh, False),)))]

    def aura_abilities(self) -> None:
        """An activated ability an Aura grants the creature it enchants (`aura_lent`): its moves,
        walked as a piece of the creature's controller, are made by each creature kind the Aura
        may enchant (`enchants:` read), the piece's places its; sacrificing "this creature" takes
        the creature. An Aura on a land (`land_attach_variants`) grants it to the enchanted land,
        `land+Aura` (tapping the piece taps it), which also has the land's own mana abilities. The
        piece itself makes none."""
        for (q, enchanted), land in sorted(self.enchanted_lands.items()):
            own = [t for t in self.net.transitions.values() if t.kind == "mana" and t.side == q and t.card == land
                   and not t.provenance.get("grantedTo")]
            to = {f"{zone}:{q}:{land}": f"{zone}:{q}:{enchanted}" for zone in ("bf", "tapped")}
            for t in own:
                self.net.add(replace(
                    t, id=f"{t.id}@{enchanted}", inputs=[(to.get(p, p), w) for p, w in t.inputs],
                    outputs=[(to.get(p, p), w) for p, w in t.outputs], reads=[(to.get(p, p), w) for p, w in t.reads],
                    guards=list(t.guards), resets=list(t.resets), transfers=list(t.transfers),
                    provenance={**t.provenance, "enchantedLand": enchanted}))
        for (side, aura), lent in sorted(self.aura_lent.items()):
            for q, piece in lent:
                moves = [t for t in self.net.transitions.values() if t.card == piece and t.side == q]
                for t in moves:
                    del self.net.transitions[t.id]
                kinds = [kind for (s, kind) in sorted(self.net.kinds) if s == q
                         and f"enchants:{side}:{aura}:{q}:{kind}" in self.net.places]
                lands = {enchanted for (s, enchanted) in self.enchanted_lands
                         if s == q and f"enchants:{side}:{aura}:{q}:{enchanted}" in self.net.places}
                kinds += sorted(lands)
                for t in moves:
                    for kind in kinds:
                        mine = {f"{zone}:{q}:{piece}": f"{zone}:{q}:{kind}"
                                for zone in (*BATTLEFIELD_ZONES, "boostEot", "toughEot")}

                        inputs = _renamed_arcs(t.inputs, mine)
                        if kind not in lands and any(p in mine for p, _ in t.inputs) and \
                                f"creatures:{q}" not in {p for p, _ in inputs}:
                            inputs.append((f"creatures:{q}", const(1)))  # the creature itself is sacrificed
                        made = replace(
                            t, id=f"{t.id}@by:{kind}", inputs=inputs, outputs=_renamed_arcs(t.outputs, mine),
                            reads=[*_renamed_arcs(t.reads, mine), (f"enchants:{side}:{aura}:{q}:{kind}", const(1))],
                            guards=list(t.guards), resets=list(t.resets),
                            provenance={**t.provenance, "grantedTo": kind, "grantedBy": aura})
                        for variant in [made] if kind in lands else self._self_keywords(made, q, kind, piece):
                            self.net.add(variant)

    def _self_keywords(self, t: Transition, q: str, kind: str, piece: str) -> list[Transition]:
        """A granted ability's "this creature gains <keyword> until end of turn": the creature of
        `kind` the move reads as its source moves to its derived kind, in the zone it is in."""
        info = self.net.kinds.get((q, kind))
        rules = (self.definitions.get(q, {}).get(piece) or {}).get("rules") or []
        keywords = [str(e.get("keyword")) for rule in rules if isinstance(rule, Mapping)
                    for e in rule.get("effects") or [] if isinstance(e, Mapping) and e.get("kind") == "grantKeyword"
                    and (e.get("object") or {}).get("kind") == "self" and e.get("keyword")]
        out = [t]
        for keyword in keywords:
            if info is None or keyword in info["keywords"]:
                continue
            nxt = []
            for made in out:
                read = {p for p, _ in made.reads}
                for variant in self._grant_self(made, q, kind, info, keyword):
                    here = next((p for p, _ in variant.inputs[len(made.inputs):]), None)
                    if here in read:  # the source as the move found it
                        variant.reads = [(p, w) for p, w in variant.reads if p != here]
                        nxt.append(variant)
            out = nxt or out
        return out

    def aura_links(self) -> None:
        """Every Aura that may enchant a creature can be read on one (`enchants:side:Aura:q:kind`),
        whatever it does to it: an Aura the net gives no bonus or keyword (a creature that can't
        attack or block) still goes to the graveyard when its creature leaves (`auras_fall`)."""
        for side in self.net.players:
            for name, definition in sorted(self.definitions.get(side, {}).items()):
                where = _enchant_filter(definition)
                if "Aura" not in str(definition.get("typeLine") or "") or where is None or \
                        "Creature" not in str(where):
                    continue
                for (q, kind), info in self.net.kinds.items():
                    if kind in UNKNOWN_KINDS or info.get("card") is None:
                        continue
                    creature = self.definitions.get(q, {}).get(str(info.get("card")))
                    if self.kind_accepts(creature, info, where):
                        self.net.place(f"enchants:{side}:{name}:{q}:{kind}", "rule", side)

    def auras_follow(self) -> None:
        """The Auras on a creature go with it when a move turns it into another kind (CR 613: it is
        the same object). Run by `auras_fall`, and again once every move is made: a move built
        after it (an Aura a trigger returns onto a creature, an Aura leaving a creature that wears
        others, a pump aimed at one creature) would leave the creature's Auras on a kind no
        creature is left in, and they would fall. A move followed already is left as it is."""
        links: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
        for place in [p for p in self.net.places if p.startswith("enchants:")]:
            _, side, aura, q, kind = place.split(":", 4)
            links[(q, kind)].append((side, aura))
        if not links:
            return
        for t in list(self.net.transitions.values()):
            # a blocked attacker sits in its pair place (`pairs`): a move between pairs moves it too
            taken = [(p.split(":", 2)[1], p.split(":", 2)[2]) for p, _ in t.inputs
                     if p.split(":", 1)[0] in BATTLEFIELD_ZONES and p.count(":") >= 2] + \
                [self.net.pairs[p] for p, _ in t.inputs if p in self.net.pairs]
            put = [(p.split(":", 2)[1], p.split(":", 2)[2]) for p, _ in t.outputs
                   if p.split(":", 1)[0] in BATTLEFIELD_ZONES and p.count(":") >= 2] + \
                [self.net.pairs[p] for p, _ in t.outputs if p in self.net.pairs]
            # one creature of a kind changes kind per move: a second of it taken (sacrificed, say)
            # takes no Aura along
            for source in dict.fromkeys(k for k in taken if k in links):
                card = (self.net.kinds.get(source) or {}).get("card")
                target = next((k for k in put if k not in taken and (self.net.kinds.get(k) or {}).get("card") == card),
                              None)  # the same card as another kind: not a creature entering alongside
                if target is None:
                    continue
                for side, aura in links[source]:
                    old = f"enchants:{side}:{aura}:{source[0]}:{source[1]}"
                    if any(p == old for p, _ in t.inputs):
                        continue  # followed already, or the move takes this link itself
                    new = self.net.place(f"enchants:{side}:{aura}:{target[0]}:{target[1]}", "rule", side)
                    t.inputs.append((old, Least(const(1), tokens(old))))
                    t.outputs.append((new, Least(const(1), tokens(old))))
            # a move that turns every creature of a kind into another kind (a keyword granted to
            # each creature) takes all their Auras along
            moved: dict[tuple[str, str], tuple[str, str]] = {}
            for source_place, target_place in t.transfers:
                zone, _, rest = source_place.partition(":")
                to_zone, _, to_rest = target_place.partition(":")
                if zone not in BATTLEFIELD_ZONES or to_zone != zone or ":" not in rest or ":" not in to_rest:
                    continue
                q, kind = rest.split(":", 1)
                to_q, to_kind = to_rest.split(":", 1)
                if kind != to_kind and (q, kind) in links and q == to_q and \
                        (self.net.kinds.get((q, kind)) or {}).get("card") == \
                        (self.net.kinds.get((q, to_kind)) or {}).get("card"):
                    moved.setdefault((q, kind), (q, to_kind))
            for (q, kind), (_, to_kind) in moved.items():
                for side, aura in links[(q, kind)]:
                    old = f"enchants:{side}:{aura}:{q}:{kind}"
                    new = self.net.place(f"enchants:{side}:{aura}:{q}:{to_kind}", "rule", side)
                    if (old, new) not in t.transfers:
                        t.transfers.append((old, new))

    def auras_fall(self) -> None:
        """An Aura attached to a creature that leaves the battlefield goes to its owner's graveyard
        (CR 704.5m), as a state-based check. `enchants:side:Aura:q:kind` counts the Auras of that
        name on creatures of the kind (its casts, the reader). A move that turns a creature of the
        kind into one of another kind (a derived kind, a change of control) takes one of its Auras
        along. While more Auras of a name are on a kind than creatures of the kind are left, one
        goes to the graveyard. Which creature of a kind leaves is not told apart: an Aura falls only
        once no creature of the kind is left to wear it. A kind with protection from the Aura's
        colour sheds it at once (`falls:...:protection`), its bonus taken off. Run after the
        combat net."""
        from .cast_profile import card_colors

        links: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
        for place in [p for p in self.net.places if p.startswith("enchants:")]:
            _, side, aura, q, kind = place.split(":", 4)
            links[(q, kind)].append((side, aura))
        if not links:
            return
        held = (*BATTLEFIELD_ZONES, "struck", "done")
        self.auras_follow()
        pairs: dict[tuple[str, str], list[str]] = defaultdict(list)
        for place, owner in self.net.pairs.items():
            pairs[owner].append(place)
        for place in sorted(p for p in self.net.places if p.startswith("enchants:")):
            _, side, aura, q, kind = place.split(":", 4)
            left = Lin(1.0, tuple((1.0, p, False) for p in (*(f"{zone}:{q}:{kind}" for zone in held),
                                                          *pairs.get((q, kind), []))), floor=-1e9)
            there = Least(const(1), tokens(f"bf:{side}:{aura}"))
            buried = [(f"gy:{side}", there),
                      *([(f"gy:{side}:{aura}", there)] if f"gy:{side}:{aura}" in self.net.places else [])]
            self.net.add(Transition(
                f"falls:{side}:{aura}:{q}:{kind}", "fall", side, aura, f"{aura} falls off {kind}", urgent=True,
                guards=[Guard(place, ">=", left)],
                inputs=[(place, const(1)), (f"bf:{side}:{aura}", there), (f"perms:{side}", there)],
                outputs=list(buried)))
            info = self.net.kinds.get((q, kind))
            if info is None or not protected_colors(info["keywords"]) & card_colors(self.definitions.get(side, {})
                                                                                    .get(aura) or {}):
                continue
            # the creature it enchants has protection from its colour: it can't be enchanted by it
            # (CR 702.16c), so it goes to the graveyard (CR 704.5m) and its bonus with it
            power, toughness = self._aura_bonus(side, aura, q, kind)
            self.net.add(Transition(
                f"falls:{side}:{aura}:{q}:{kind}:protection", "fall", side, aura,
                f"{aura} falls off {kind} (protection from its colour)", urgent=True,
                inputs=[(place, const(1)), (f"bf:{side}:{aura}", there), (f"perms:{side}", there)],
                outputs=[*buried, *([(f"boost:{q}:{kind}", carried_const(-power))] if power else []),
                         *([(f"tough:{q}:{kind}", carried_const(-toughness))] if toughness else [])]))

    def _aura_bonus(self, side: str, aura: str, q: str, kind: str) -> tuple[float, float]:
        """The power and toughness an Aura gives the creature of a kind it enchants: its own
        bonus, and what the creature gains per permanent attached to it."""
        attached = getattr(self, "attached", {}).get(f"{side}:{aura}")
        if not attached:
            return 0.0, 0.0
        definition = self.definitions.get(q, {}).get(str((self.net.kinds.get((q, kind)) or {}).get("card")), {})
        more_power, more_toughness = _per_attachment(definition)
        return attached["power"] + more_power, attached["toughness"] + more_toughness

    def auras_leave(self) -> None:
        """An Aura that leaves the battlefield takes its bonus with it (CR 613): while an Aura of a
        name has more links (`enchants:side:Aura:q:kind`) than copies on the battlefield, one link
        goes, as a state-based check. A creature the Aura moved to a derived kind (its keywords,
        its body with the bonus) goes back to the kind it came from, in the zone it is in; a
        bonus the Aura put on the kind's `boost` and `tough` is taken off. Run after
        `auras_fall`."""
        links: dict[tuple[str, str], list[str]] = defaultdict(list)
        for place in sorted(p for p in self.net.places if p.startswith("enchants:")):
            _, side, aura, _, _ = place.split(":", 4)
            links[(side, aura)].append(place)
        for (side, aura), places in sorted(links.items()):
            attached = getattr(self, "attached", {}).get(f"{side}:{aura}")
            if not attached:
                continue
            # more links than copies of the Aura on the battlefield: one of them has left
            gone = Guard(f"bf:{side}:{aura}", "<=", Lin(-1.0, tuple((1.0, p, False) for p in places), floor=-1e9))
            for place in places:
                q, holder = place.split(":", 4)[3:]
                info = self.net.kinds.get((q, holder))
                if info is None:
                    continue
                parents: tuple[str, ...] = tuple(info.get("parents") or ())
                parent = self.net.kinds.get((q, parents[0])) if parents else None
                gained = set(info["keywords"]) - set(parent["keywords"]) if parent is not None else set()
                label = f"{aura} has left {holder}"
                if parent is not None and gained and gained <= set(attached["keywords"]):
                    for zone in BATTLEFIELD_ZONES:
                        self.net.add(Transition(
                            f"unattach:{side}:{aura}:{q}:{holder}{'' if zone == 'bf' else '@' + zone}", "fall", side,
                            aura, label, urgent=True, guards=[gone],
                            inputs=[(place, const(1)), (f"{zone}:{q}:{holder}", const(1))],
                            outputs=[(f"{zone}:{q}:{parents[0]}", const(1))]))
                    continue
                power, toughness = self._aura_bonus(side, aura, q, holder)
                self.net.add(Transition(
                    f"unattach:{side}:{aura}:{q}:{holder}", "fall", side, aura, label, urgent=True, guards=[gone],
                    inputs=[(place, const(1))],
                    outputs=[(f"boost:{q}:{holder}", carried_const(-power)),
                             (f"tough:{q}:{holder}", carried_const(-toughness))]))

    def attach_to_entered(self, t: Transition, place: str, side: str, name: str, index: int, where: Any,
                          optional: bool) -> None:
        """An Equipment's "whenever a creature you control enters, (you may) attach this to it": a
        trigger per creature kind that may enter, which asks to attach the Equipment to that kind
        only (`equipReq:side:E>kind`), or does nothing when declined. The trigger shared by every
        kind asks for any creature (`equipReq`), a choice the Engine does not offer."""
        self.per_kind.add(place)
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definitions.get(q, {}).get(str(info.get("card")))
            if q != side or kind in UNKNOWN_KINDS or info.get("parents") or kind.startswith("stolen:") or \
                    definition is None or (where and not self._matches(definition, where)):
                continue
            here = self.net.place(f"{place}@{kind}", "event", side, f"{kind} enters")
            request = self.net.place(f"equipReq:{side}:{name}>{kind}", "rule", side, conserved=False)
            self.net.add(Transition(
                f"{t.id}@{kind}", t.kind, side, name, f"{t.label}: attach to {kind}",
                inputs=[(here, const(1)), *t.inputs[1:]], reads=list(t.reads), guards=list(t.guards),
                outputs=[*(arc for arc in t.outputs if not arc[0].startswith("equipReq:")), (request, const(1))],
                provenance={**t.provenance, "attachTo": kind}))
            if optional:
                self.net.add(Transition(f"{t.id}@{kind}:declined", t.kind, side, name, f"{t.label} declined",
                                        inputs=[(here, const(1))], provenance={**t.provenance, "declined": True}))

    def _not_moved_this_turn(self, side: str, name: str) -> list[Guard]:
        """My Equipment moves to a creature once a turn (`equipped:side:E`, cleared at cleanup): a
        second move this turn only puts its bonus on another of my creatures, which the first move
        could have done, unless my cards reward the move itself (`_attach_payoff`). A pruning of
        my own moves only: every proof found still holds."""
        if side != "me" or (side, name) not in self.net.equipment or self._attach_payoff(side):
            return []
        return [Guard(self.net.place(f"equipped:{side}:{name}", "rule", side, conserved=False), "<=", const(0))]

    def _attach_payoff(self, side: str) -> bool:
        """Do the side's cards reward attaching or targeting (a trigger on becoming the target of a
        spell or ability, own or granted; an event of attaching or equipping)?"""
        cache: dict[str, bool] = self.__dict__.setdefault("_payoff", {})
        if side not in cache:
            def rewards(node: Any) -> bool:
                if isinstance(node, Mapping):
                    kind = str(node.get("kind") or "")
                    if kind == "becameTarget" or re.search(r"(?i)(attached|equipped)$", kind) \
                            or isinstance(node.get("event"), str) and re.search(r"(?i)attach|equip", node["event"]):
                        return True
                    return any(rewards(v) for v in node.values())
                return isinstance(node, list) and any(rewards(v) for v in node)
            cache[side] = any(rewards(definition.get("rules")) for definition in self.definitions.get(side, {}).values())
        return cache[side]

    def _attach_request(self, side: str, name: str) -> list[tuple[str, Expr]]:
        if (side, name) not in self.net.equipment:
            return []
        return [(self.net.place(f"equipReq:{side}:{name}", "rule", side, conserved=False), const(1))]

    def equipment_moves(self) -> None:
        """An Equipment asked to attach (`equipReq`, by equip or by its own trigger) moves from
        where it is (attached to nothing, or to a creature kind) to a creature kind of its
        controller's: its power and toughness leave the old kind's `boost` and `tough` for the new
        one's. Or it stays where it is: attaching it to the creature it is on does nothing
        (CR 701.3b). Base kinds only (a derived kind reads its parent's bonus). The keywords it
        gives move with it: the creature it is on is of its kind with those keywords (`worn`),
        and back to its own kind when it moves on. A move that takes the creature it leaves
        (sacrificed, or losing the keywords it gave) is made too from each kind derived from the
        carrier's (a keyword granted this turn, `lineage`) that wears what it gives: the Equipment
        is still carried by the base kind (`carry`)."""
        for (side, name), bonus in sorted(self.net.equipment.items()):
            extra: tuple[str, ...] = tuple(bonus.get("keywords") or ())

            def worn(kind: str, side: str = side, extra: tuple[str, ...] = extra) -> str:
                info = self.net.kinds[(side, kind)]
                if not set(extra) - set(info["keywords"]):
                    return kind  # it has them already
                return derive_kind(self.net, side, kind, extra, power=info["power"], toughness=info["toughness"])

            request = f"equipReq:{side}:{name}"
            if request not in self.net.places:
                continue
            self.net.add(Transition(f"attach:{side}:{name}:stays", "attach", side, name, f"{name} stays",
                                    inputs=[(request, const(1))], provenance={"card": name, "attach": "stays"}))
            kinds = [k for (q, k), info in sorted(self.net.kinds.items())
                     if q == side and k not in UNKNOWN_KINDS and not info.get("parents") and not k.startswith("stolen:")]
            requests = [(request, None), *((f"{request}>{k}", k) for k in kinds if f"{request}>{k}" in self.net.places)]
            once = self._not_moved_this_turn(side, name)
            moved = [(guard.place, const(1)) for guard in once]  # it has moved this turn
            sacrifices = _sacrifices_when_unattached(self.definitions.get(side, {}).get(name) or {})

            def wearers(source: str, side: str = side, extra: tuple[str, ...] = extra,
                        sacrifices: bool = sacrifices) -> list[str]:
                """The kinds the creature carrying it may be in: `source` (worn), and, when leaving
                it takes the creature, each kind derived from `source` that has its keywords."""
                out = [source]
                if sacrifices or worn(source) != source:
                    out += [k for (q, k), info in sorted(self.net.kinds.items())
                            if q == side and k not in {source, worn(source)} and info.get("parents")
                            and lineage(k, info)[-1] == source and set(extra) <= set(info["keywords"])]
                return out

            for targeted, only in requests[1:]:
                # asked to attach to one kind: it moves there, or stays on the creature it is on
                self.net.add(Transition(f"attach:{side}:{name}:stays>{only}", "attach", side, name, f"{name} stays",
                                        inputs=[(targeted, const(1))], provenance={"card": name, "attach": "stays"}))
            carriers: list[tuple[str | None, str | None]] = \
                [(None, None), *((k, wearer) for k in kinds for wearer in wearers(k))]
            for source, wearer in carriers:
                held = f"loose:{side}:{name}" if source is None else \
                    self.net.place(f"carry:{side}:{name}:{source}", "rule", side, conserved=False)
                off = [] if source is None else [(f"boost:{side}:{source}", carried_const(-bonus["power"])),
                                                 (f"tough:{side}:{source}", carried_const(-bonus["toughness"]))]
                # its own trigger on becoming unattached sacrifices the creature it leaves (CR 603.2)
                left: list[tuple[str, list[tuple[str, Expr]], list[tuple[str, Expr]]]] = [("", [], [])]
                # the kind of the creature it is on: its carrier's, wearing it, or one derived from it
                dressed_in = None if source is None else worn(source) if wearer == source else str(wearer)
                if source is not None and dressed_in is not None and sacrifices:
                    info = self.net.kinds[(side, source)]
                    card = str(info.get("card") or source)
                    gone: list[tuple[str, Expr]] = \
                        [] if info.get("token") else [(f"gy:{side}", const(1)), (f"gy:{side}:{card}", const(1))]
                    left = [(f"{'' if where == 'bf' else '@' + where}:sacrificed",
                             [(f"{where}:{side}:{dressed_in}", const(1)), (f"creatures:{side}", const(1)),
                              (f"perms:{side}", const(1))], gone) for where in IDLE_ZONES]
                elif source is not None and dressed_in is not None and worn(source) != source:
                    # the creature it leaves loses the keywords it gave, wherever it is: the kind
                    # of the same body without them
                    info = self.net.kinds[(side, dressed_in)]
                    bare = source if wearer == source else same_kind(
                        self.net, side, info.get("card"), token=bool(info.get("token")), stolen=False,
                        keywords=set(info["keywords"]) - set(extra), power=info["power"],
                        toughness=info["toughness"])
                    left = [] if bare is None else [
                        (f"{'' if where == 'bf' else '@' + where}:off",
                         [(f"{where}:{side}:{dressed_in}", const(1))], [(f"{where}:{side}:{bare}", const(1))])
                        for where in IDLE_ZONES]
                for (ask, only), kind in ((r, k) for r in requests for k in kinds):
                    if kind == source or only not in {None, kind}:
                        continue
                    carry = self.net.place(f"carry:{side}:{name}:{kind}", "rule", side, conserved=False)
                    dressed = worn(kind)
                    for zone in IDLE_ZONES:
                        # the creature it goes to takes the keywords it gives
                        on: tuple[list[tuple[str, Expr]], list[tuple[str, Expr]], list[tuple[str, Expr]]] = \
                            ([], [(f"{zone}:{side}:{kind}", const(1))], []) if dressed == kind else \
                            ([(f"{zone}:{side}:{kind}", const(1))], [], [(f"{zone}:{side}:{dressed}", const(1))])
                        for suffix, taken, dead in left:
                            self.net.add(Transition(
                                f"attach:{side}:{name}:{wearer or 'loose'}{suffix}>{kind}{'' if zone == 'bf' else '@' + zone}"
                                f"{'' if only is None else ':entered'}",
                                "attach", side, name, f"{name} moves to {kind}",
                                inputs=[(ask, const(1)), (held, const(1)), *taken, *on[0]],
                                reads=on[1], guards=list(once),
                                outputs=[(carry, const(1)), *off, *moved, *dead, *on[2],
                                         (f"boost:{side}:{kind}", carried_const(bonus["power"])),
                                         (f"tough:{side}:{kind}", carried_const(bonus["toughness"]))],
                                provenance={"card": name, "attach": kind}))

    def equip(self, side: str, name: str, index: int, ability: Mapping[str, Any]) -> None:
        """Equip (CR 702.6a): at sorcery speed, pay its costs to attach the Equipment to a creature
        of its controller's: the costs here, the move after (`equipment_moves`), so a choice of
        cost and a choice of creature add up rather than multiply."""
        costs = [c for c in [ability.get("cost"), *(ability.get("costs") or [])] if isinstance(c, Mapping)]
        inputs, outputs, reads, generic, _ = self.costs(side, name, {"costs": costs})
        t = Transition(
            f"equip:{side}:{name}", "activate", side, name, f"{side} equips {name}",
            inputs=inputs, outputs=[*outputs, *self._attach_request(side, name)],
            reads=[*reads, (sorcery_window(side), const(1)), (f"creatures:{side}", const(1))],
            guards=[*self._not_moved_this_turn(side, name), *self.life_costs(side, {"costs": costs})],
            generic=generic, provenance={"card": name, "ability": index, "path": f"rules[{index}].ability"},
        )
        out = [t]
        for cost in costs:
            if cost.get("kind") == "sacrificePermanent" and "where" in cost:
                out = [v for one in out for v in self.own_sacrifices(one, side, name, cost.get("where"), False)]
        for variant in out:
            self.net.add(variant)

    def attach_at_once(self) -> None:
        """An Equipment's attach is chosen as its equip or trigger resolves, as the Engine asks
        for it: while a request (`equipReq`) is open, only the moves that answer one (a carrier,
        or staying put) and the urgent ones are enabled. A request left open would let the attach
        fire between any other moves, one search position per order. One prohibition guard per
        request (no request open): the relaxation ignores them, as it ignores every prohibition,
        since it never takes the request's token away and would hold every other move closed for
        good once an equip fired. Run last."""
        requests = sorted(p for p in self.net.places if p.startswith("equipReq:"))
        answered = {p for t in self.net.transitions.values() for p, _ in t.inputs if p in requests}
        if not requests or set(requests) - answered:
            return  # a request nothing answers would hold the game: leave the net as it is
        guards = [Guard(p, "<=", const(0), "prohibition") for p in requests]
        for t in self.net.transitions.values():
            if not t.urgent and not any(p in answered for p, _ in t.inputs):
                t.guards += guards

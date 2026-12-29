"""Net builder, layer 4: mana and payments.

Owns mana costs and their reducers, convoke, delve, the generic part of a cost, life and tap
costs, mana abilities, and the lands an effect untaps.
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import replace
from itertools import combinations_with_replacement, product
from typing import Any

from .graph import other
from .petri_build_effects import EffectsBuilder
from .petri_ir import (
    COLOR_LETTERS,
    GRAVEYARD_CASTS,
    _creatures_may_match,
    _imprint,
    _is_type,
    _keyword_abilities,
    _keywords,
    _land_color,
    _mana_added,
    _mana_value,
    _number,
    _own_counter,
)
from .petri_kinds import UNKNOWN_KINDS, counted_kind, in_play_places
from .petri_net import BIG_GUARD, ORDER, Expr, Guard, Least, Lin, Transition, const, tokens
from .petri_turn import life_payable
from .petri_zones import COLORS, IDLE_ZONES, SACRIFICE_ZONES, phase_place


def _chosen_color_amount(rule: Mapping[str, Any]) -> Any:
    """The amount of an "add X mana of any one colour" (`chooseColor` with an amount), or None."""
    from .cast_profile import _walk

    for node in _walk(rule.get("effects")):
        mana = node.get("mana") if node.get("kind") == "addMana" else None
        if isinstance(mana, Mapping) and mana.get("kind") == "chooseColor" and isinstance(mana.get("amount"), Mapping):
            return mana["amount"]
    return None


def _plus(a: Lin | None, b: Lin | None) -> Lin:
    """The sum of two amounts of mana."""
    a, b = a or Lin(), b or Lin()
    return Lin(a.const + b.const, (*a.terms, *b.terms))


def _to_controller(player: Any) -> bool:
    """Is this player the controller of the object the effect is on?"""
    return isinstance(player, Mapping) and player.get("kind") == "controllerOf" and (player.get("object") or {}).get("kind") == "self"


def _own_graveyard_name(amount: Any) -> bool:
    """A count of the cards of one name in graveyards, the caster's own among them."""
    return isinstance(amount, Mapping) and amount.get("kind") == "countCards" \
        and (amount.get("where") or {}).get("kind") == "nameEquals" \
        and (amount.get("zone") or {}).get("kind") == "graveyard" and _to_controller((amount.get("zone") or {}).get("player"))


def _counts_colors_spent(definition: Mapping[str, Any]) -> bool:
    """Does the card enter with a +1/+1 counter per colour of mana spent to cast it?"""
    from .cast_profile import _walk

    return any(r.get("kind") == "replacementEffect" and (r.get("event") or {}).get("kind") == "wouldEnterBattlefield"
               and any(n.get("kind") == "putEnteringCounters" and n.get("counter") == "+1/+1"
                       and (n.get("count") or {}).get("kind") == "colorsOfManaSpentToCastSource"
                       for n in _walk(r.get("replacement")))
               for r in definition.get("rules") or [] if isinstance(r, Mapping))


def _net_cost(mana_cost: Any) -> dict[str, Any]:
    """A mana cost as the net pays it: {C} is one colourless mana and nothing else (CR 107.4c), a hybrid symbol its
    first colour and a Phyrexian one its colour (the other ways to pay them: `symbol_ways`)."""
    from .cast_profile import parse_cost

    cost = parse_cost(mana_cost)
    pips, generic = dict(cost["pips"]), int(cost["generic"])
    for symbol in re.findall(r"\{([^}]+)\}", str(mana_cost or "")):
        if symbol == "C":
            pips["C"] = pips.get("C", 0) + 1
            generic -= 1
        elif symbol.endswith("/P") and symbol[0] in COLORS:
            pips[symbol[0]] = pips.get(symbol[0], 0) + 1
    return {"generic": generic, "pips": pips, "total": generic + sum(pips.values())}


def _symbol_choices(mana_cost: Any) -> list[tuple[str, list[str]]]:
    """Each symbol of a cost with several ways to pay it: (the colour `_net_cost` pays it with, the other ways: a
    colour, "2" generic, or "life")."""
    out = []
    for symbol in re.findall(r"\{([^}]+)\}", str(mana_cost or "")):
        parts = symbol.split("/")
        if len(parts) < 2 or parts[0] not in COLORS:
            continue
        others = ["life" if p == "P" else p for p in parts[1:] if p in COLORS or p in {"P", "2"}]
        out.append((parts[0], others))
    return out


OUT_OF_PLAY = frozenset({"hand", "gy", "lib", "libSeen", "exile", "known", "discarded"})
"""Places of a card that is not on the battlefield."""


def _delve_counted(definition: Mapping[str, Any]) -> Any:
    """The filter of the cards exiled with delve that a creature enters with a +1/+1 counter for, or None."""
    from .cast_profile import _walk

    return next((n["count"].get("where") or {} for r in definition.get("rules") or [] if isinstance(r, Mapping)
                 and r.get("kind") == "replacementEffect" for n in _walk(r.get("replacement"))
                 if n.get("kind") == "putEnteringCounters" and n.get("counter") == "+1/+1" and
                 (n.get("count") or {}).get("kind") == "countDecisionCardsMatching" and
                 n["count"].get("decisionId") == "delveCards"), None)


def _no_mana_spent(definition: Mapping[str, Any]) -> bool:
    """No mana may be spent to cast this card (`prohibitManaPayment` on itself)."""
    return any(m.get("kind") == "prohibitManaPayment" and (m.get("object") or {}).get("kind") == "self"
               for r in definition.get("rules") or [] if isinstance(r, Mapping) and r.get("kind") == "staticAbility"
               for m in r.get("modifiers") or [] if isinstance(m, Mapping))


class ManaBuilder(EffectsBuilder):
    """Mana costs, payments and mana abilities."""

    _branches: dict[str, bool] = {}
    """The conditions of the spell being built whose side is decided (`spell_mana_arcs`)."""

    def mana_cost_arcs(self, side: str, mana_cost: Any, reducers: Iterable[tuple[float, str, bool]] = (), *,
                       convoke: bool = False) -> tuple[list[tuple[str, Expr]], tuple[str, Expr] | None]:
        """The arcs of a mana cost: each colour's pips, the pool they come out of, and the generic
        part (less the `reducers`). With `convoke` (CR 702.51a), the creatures tapped for the spell
        (`convoke_taps`) pay first: each colour's pips less the creatures of that colour tapped
        for it (`cvk:side:C`), the generic part less the ones tapped for {1} (`cvk:side`). The
        cast spends them all (`convoke_resets`): a creature tapped for more than the cost needs
        pays nothing."""
        cost = _net_cost(mana_cost)
        reducers = tuple(reducers)
        if convoke:
            arcs: list[tuple[str, Expr]] = []
            for c, n in cost["pips"].items():
                credit = self.net.place(f"cvk:{side}:{c}", "mana", side)
                left = Lin(float(n), ((-1.0, credit, False),), floor=0.0)
                arcs += [(f"mana:{side}:{c}", left), (f"mana:{side}", left)]
            self.convoke_colors[side] |= {*cost["pips"], *(c for _, others in _symbol_choices(mana_cost) for c in others if c in COLORS)}
            for c in self.convoke_colors[side]:
                self.net.place(f"cvk:{side}:{c}", "mana", side)
            reducers = (*reducers, (-1.0, self.net.place(f"cvk:{side}", "mana", side), False))
            return arcs, (side, Lin(float(cost["generic"]), reducers, floor=0.0))
        arcs = [(f"mana:{side}:{c}", const(n)) for c, n in cost["pips"].items()]
        pips = float(sum(cost["pips"].values()))
        if pips:
            arcs.append((f"mana:{side}", const(pips)))
        generic = None
        if cost["generic"] or reducers:
            generic = (side, Lin(float(cost["generic"]), reducers, floor=0.0))
        return arcs, generic

    def convoke_guards(self, side: str, mana_cost: Any,
                       reducers: Iterable[tuple[float, str, bool]] = ()) -> list[Guard]:
        """What the creatures tapped for a convoke cast may pay, as the Engine counts them (CR
        702.51a): each creature one mana of the cost, {1} or a pip of its colour. So no more
        credit for {1} (`cvk:side`) than the generic part the `reducers` leave, and no more for a
        colour (`cvk:side:C`) than the spell's pips of it: a creature tapped for a mana the cost
        no longer asks is no payment the Engine offers (its `convokeCount` is at most the cost's
        symbols, each creature it taps paying one), and the follower would ask it for a cast
        with more creatures than the plan's mana leaves to pay. `order` guards: the relaxation,
        where credits only grow, ignores them."""
        cost = _net_cost(mana_cost)
        guards = [Guard(f"cvk:{side}", "<=", Lin(float(cost["generic"]), tuple(reducers), floor=0.0), ORDER)]
        guards += [Guard(f"cvk:{side}:{c}", "<=", const(float(cost["pips"].get(c, 0))), ORDER) for c in "WUBRG"]
        return guards

    def convoke_resets(self, side: str) -> list[str]:
        """The convoke places of a side (`mana_cost_arcs`): what a convoke cast spends, and what
        a step's end empties like the mana pool."""
        return [f"cvk:{side}", *(f"cvk:{side}:{c}" for c in sorted(self.convoke_colors[side]))]

    def convoke_taps(self) -> None:
        """Convoke (CR 702.51a): tapping an untapped creature while casting a convoke spell pays
        {1} or one mana of the creature's colour. Each creature kind of a side with a convoke
        spell gets a tap (kind `mana`, `convoke` in its provenance: a payment of the convoke cast
        only, `Mover.with_mana`) per way it pays: for {1} (`cvk:side`), and for each of its
        colours a convoke spell of the side has pips of (`cvk:side:C`). A summoning-sick
        creature may be tapped (convoke is not a {T} ability, CR 302.6). The credit empties
        with the mana pool, at each step's end."""
        from .cast_profile import card_colors

        for side in sorted(self.convoke_colors):
            places = self.convoke_resets(side)
            for t in self.net.transitions.values():
                if t.kind == "pass":
                    t.resets += places
            for (q, kind), info in sorted(self.net.kinds.items()):
                if q != side or kind in UNKNOWN_KINDS:
                    continue
                definition = self.definition_of(side, kind, info) or {}
                shown = definition.get("colors")
                colors = {COLOR_LETTERS.get(str(c), str(c)) for c in shown} if isinstance(shown, list) \
                    else card_colors(definition)
                ways = [(None, f"cvk:{side}"),
                        *((c, f"cvk:{side}:{c}") for c in sorted(colors & self.convoke_colors[side]))]
                for zone in ("bf", "new"):
                    for color, credit in ways:
                        self.net.add(Transition(
                            f"convoke:{side}:{kind}{'' if color is None else ':' + color}@{zone}", "mana", side,
                            info.get("card") or kind, f"{kind} is tapped for convoke ({color or '1'})",
                            inputs=[(f"{zone}:{side}:{kind}", const(1))],
                            outputs=[(f"tapped:{side}:{kind}", const(1)), (credit, const(1))],
                            provenance={"convoke": kind, "pays": color or "generic", "path": "rules.keywordAbility"}))

    def costs(self, side: str, name: str, rule: Mapping[str, Any]) -> tuple[
            list[tuple[str, Expr]], list[tuple[str, Expr]], list[tuple[str, Expr]], tuple[str, Expr] | None, str]:
        """Inputs, outputs, reads and the generic mana of an ability's costs; and where the card is."""
        inputs: list[tuple[str, Expr]] = []
        outputs: list[tuple[str, Expr]] = []
        reads: list[tuple[str, Expr]] = []
        generic = None
        zone = str(rule.get("activationZone") or "battlefield")
        here = {"hand": "hand", "graveyard": "gy"}.get(zone, "bf")
        tapped = sacrificed = discarded = exiled = False
        for cost in rule.get("costs") or []:
            if not isinstance(cost, Mapping):
                continue
            kind = cost.get("kind")
            own = (cost.get("permanent") or cost.get("object") or {}).get("kind") == "self"
            if kind == "tap" and own:
                tapped = True
            elif kind in {"sacrificePermanent", "exileSource"} and own:
                sacrificed = True
                exiled = exiled or kind == "exileSource"
            elif kind == "payMana":
                arcs, generic = self.mana_cost_arcs(side, cost.get("manaCost"))
                inputs += arcs
            elif kind == "payLife":
                outputs.append((f"lifeLost:{side}", self.quantity(cost.get("amount"), side)))
            elif kind == "discardCard":
                if here == "hand":
                    sacrificed = discarded = True
                # else: the walker's hand -> graveyard move of the cost counts the card (`effect_arcs`)
            elif kind == "millCards":
                # a cost is paid in full (CR 118.3): the library must hold the cards to mill; the
                # walker's library -> graveyard move mills them (`effect_arcs`)
                count = self.quantity(cost.get("count"), side) if cost.get("count") is not None else const(1)
                reads.append((f"lib:{side}", count))
            elif kind == "payLoyalty":
                once = self.net.place(f"once:{side}:{name}", "rule", side)
                inputs.append((once, const(1)))
                amount = float((cost.get("amount") or {}).get("value", 0) or 0)
                loyalty = self.net.place(f"loyalty:{side}:{name}", "counter", side)  # the walker's own
                if amount < 0:
                    inputs.append((loyalty, const(-amount)))
                else:
                    outputs.append((loyalty, const(amount)))
            elif kind == "removeCounters" and (own := _own_counter(cost)):
                # "remove N counters from this permanent": from its own counters (`pctr:`)
                place = self.net.place(f"pctr:{side}:{name}:{own}", "counter", side)
                self.spent_counters.add(place)
                inputs.append((place, self.quantity(cost.get("count"), side)))
            elif kind in {"removeCounters", "payPlayerCounters"}:
                inputs.append((f"counters:{side}", self.quantity(cost.get("count"), side)))
        if rule.get("activationLimit"):
            once = self.net.place(f"once:{side}:{name}", "rule", side)
            if not any(place == once for place, _ in inputs):  # a loyalty cost is once per turn already
                inputs.append((once, const(1)))
        gone = [(f"exile:{side}", const(1))] if exiled else [(f"gy:{side}:{name}", const(1)), (f"gy:{side}", const(1))]
        if here == "bf":
            if tapped:
                inputs.append((f"bf:{side}:{name}", const(1)))
                outputs.append((f"tapped:{side}:{name}", const(1)))
            if sacrificed:
                if not tapped:
                    inputs.append((f"bf:{side}:{name}", const(1)))
                else:
                    outputs.remove((f"tapped:{side}:{name}", const(1)))
                if name not in self.pieces[side]:  # a token ceases to exist (CR 111.7)
                    outputs += gone
                inputs.append((f"perms:{side}", const(1)))
                if name in self.pieces[side] and _is_type(self.definitions[side][name], "Artifact"):
                    inputs.append((f"artifacts:{side}", const(1)))
            if not tapped and not sacrificed:
                reads.append((f"bf:{side}:{name}", const(1)))
        else:
            if sacrificed:
                inputs += [(f"{here}:{side}:{name}", const(1)), (f"{here}:{side}", const(1))]
                outputs += gone if here == "hand" else [(f"exile:{side}", const(1))]
                if discarded:
                    outputs.append((f"discarded:{side}", const(1)))  # cycling discards the card itself
            else:
                reads.append((f"{here}:{side}:{name}", const(1)))
        return inputs, outputs, reads, generic, here

    def life_costs(self, side: str, rule: Mapping[str, Any]) -> list[Guard]:
        """The guard that its controller has the life its rule's life costs pay (`life_payable`)."""
        return life_payable(side, [self.quantity(cost.get("amount"), side) for cost in rule.get("costs") or []
                                   if isinstance(cost, Mapping) and cost.get("kind") == "payLife"])

    def mana_ability(self, side: str, name: str, index: int, rule: Mapping[str, Any],
                     definition: Mapping[str, Any]) -> None:
        inputs, outputs, reads, generic, _ = self.costs(side, name, rule)
        added_by_choice = _mana_added(rule)
        if isinstance(condition := rule.get("activationCondition"), Mapping):
            self.activation_conditions.append((side, name, index, condition))
        if (lent := self._imprinted(side, name, rule)) is not None:
            added_by_choice = [(c, Counter({c: 1})) for c in sorted(lent)]
            if not lent:
                return
        if not added_by_choice:
            self.net.unclassified["manaAbility:noAddMana"] += 1
            return
        # its other effects (a painland's damage to its controller): the ability's own arcs
        ins, outs, _ = self.effect_arcs(side, name, index)
        amount = _chosen_color_amount(rule)
        for choice, added in added_by_choice:
            weights: dict[str, Expr] = {c: const(n) for c, n in added.items()}
            if amount is not None and choice is not None:
                # "add X mana of any one colour": X of the colour chosen (devotion to it, for one)
                weights = {choice: self.devotion(self._player_side(amount.get("player"), side), [choice])
                           if amount.get("kind") == "devotionToChosenColor"
                           else self.quantity(amount, side)}
            t = Transition(
                f"mana:{side}:{name}:{index}{'' if choice is None else ':' + choice}", "mana", side, name,
                f"{name} adds {''.join(c * n for c, n in added.items()) if amount is None else 'X ' + str(choice)}",
                inputs=[*inputs, *ins], reads=list(reads), generic=generic, guards=self.life_costs(side, rule),
                outputs=[*outputs, *outs, *[(f"mana:{side}:{c}", w) for c, w in weights.items()],
                         (f"mana:{side}", weights[choice] if amount is not None and choice is not None
                          else const(sum(added.values())))],
                provenance={"card": name, "ability": index, "path": f"rules[{index}]"},
            )
            if lent is not None:  # one of the cards exiled with it has the colour
                first, *others = lent[str(choice)]
                t.guards.append(Guard(first, ">=", Lin(1.0, tuple((-1.0, p, False) for p in others), floor=0.0)))
            for anywhere in self.sacrificed_itself(t, side, name, rule):
                for source in self.untapped_source(anywhere, side, name):
                    for paid in self.tap_chosen_variants(source, side, name, rule):
                        self.net.add(paid)

    def _imprinted(self, side: str, name: str, rule: Mapping[str, Any]) -> dict[str, list[str]] | None:
        """For "add one mana of any of the exiled card's colors" (Chrome Mox), the places of the cards it may have
        exiled, by colour (`_imprints`); None for another ability. Two of them with cards of different colours are
        not told apart."""
        from .cast_profile import card_colors, matches

        made = [e.get("mana") for e in rule.get("effects") or [] if isinstance(e, Mapping) and e.get("kind") == "addMana"]
        if len(made) != 1 or not isinstance(made[0], Mapping) or made[0].get("kind") != "linkedExiledCardColors":
            return None
        where = next((w for r in (self.definitions[side].get(name) or {}).get("rules") or [] if isinstance(r, Mapping)
                      and (w := _imprint(r)) is not None), None)
        if where is None:
            return None
        found: dict[str, list[str]] = {}
        for card, definition in sorted(self.definitions[side].items()):
            if card in self.pieces[side] or card in self.faces[side] or where and not matches(definition, where):
                continue
            for color in sorted(card_colors(definition) & set("WUBRG")):
                found.setdefault(color, []).append(self.net.place(f"held:{side}:{name}:{side}:{card}", "rule", side))
        return found

    def mana_while(self) -> None:
        """"{T}: Add {C}. If you control an Urza's Mine and an Urza's Tower, add {C}{C}{C} instead": the ability
        as built makes the smaller amount; one more move makes the other while its condition holds. Each part of
        the condition is a count of permanents (`_count_gate`); with one the net does not read, the smaller
        amount stays the only one. Run once every kind is registered."""
        for t in list(self.net.transitions.values()):
            if t.kind != "mana" or t.side is None or not isinstance(index := t.provenance.get("ability"), int):
                continue
            card = str(t.provenance.get("card"))
            rules = (self.definitions[t.side].get(card) or {}).get("rules") or []
            effects = (rules[index].get("effects") or []) if index < len(rules) else []
            mana = effects[0].get("mana") if len(effects) == 1 and isinstance(effects[0], Mapping) else None
            if not isinstance(mana, Mapping) or mana.get("kind") != "conditionalMana":
                continue
            made = self._added_ways(t.side, card, mana.get("then"), every=True)
            if not made:
                self.net.unclassified["manaAbility:conditionalAmount"] += 1
                continue
            condition = mana.get("condition") or {}
            parts = condition.get("operands") or [] if condition.get("kind") == "and" else [condition]
            gates = [self.condition_read(part, t.side, card, index) for part in parts]
            if not gates or None in gates:
                self.net.unclassified["manaAbility:condition"] += 1
                continue
            for added in made:
                colors = "".join(c * int(w.const) for c, w in added.items())
                self.net.add(replace(
                    t, id=f"{t.id}:while{'' if len(made) == 1 else ':' + colors}", label=f"{card} adds {colors}",
                    inputs=list(t.inputs), reads=list(t.reads), resets=list(t.resets), transfers=list(t.transfers),
                    guards=[*t.guards, *(g for gate in gates if gate is not None for g in gate[0])],
                    outputs=[*(o for o in t.outputs if not o[0].startswith("mana:")),
                             *((f"mana:{t.side}:{c}", w) for c, w in added.items()),
                             *((f"mana:{t.side}", w) for w in added.values())]))

    def _activated_mana(self, t: Transition) -> tuple[str, int, Mapping[str, Any]] | None:
        """The mana ability a move activates: its card, its place among the card's rules, the rule."""
        index = t.provenance.get("ability")
        if t.kind != "mana" or t.side is None or not isinstance(index, int):
            return None
        card = str(t.provenance.get("card"))
        rules = (self.definitions[t.side].get(card) or {}).get("rules") or []
        return (card, index, rules[index]) if index < len(rules) and isinstance(rules[index], Mapping) else None

    def mana_counted(self) -> None:
        """"Add {G} for each creature you control", "{C} for each Locus on the battlefield": as much mana as there
        are permanents the ability counts, as it is activated. Run once every kind is registered."""
        for t in self.net.transitions.values():
            found = self._activated_mana(t)
            mana = next((e.get("mana") for e in (found[2].get("effects") or [] if found else [])
                         if isinstance(e, Mapping) and e.get("kind") == "addMana"), None)
            amount = mana.get("amount") if isinstance(mana, Mapping) and mana.get("kind") == "fixedMana" else None
            if found is None or t.side is None or not isinstance(mana, Mapping) or not isinstance(amount, Mapping) or \
                    amount.get("kind") == "integer":
                continue
            if amount.get("kind") != "countPermanents":
                self.net.unclassified[f"manaAbility:amount:{amount.get('kind')}"] += 1
                continue
            sides = self.net.players if amount.get("allPlayers") else [self._player_side(amount.get("player"), t.side)]
            terms = tuple(term for q in sides for term in self.permanent_terms(
                q, amount.get("where"), found[0] if amount.get("excludeSource") else None))
            t.outputs = [*(o for o in t.outputs if not o[0].startswith("mana:")),
                         (f"mana:{t.side}:{mana.get('symbol')}", Lin(0.0, terms)), (f"mana:{t.side}", Lin(0.0, terms))]

    def emptied_sources(self) -> None:
        """"{T}, Remove a counter from this land: Add {G}{G}. If there are no counters on it, sacrifice it": the
        ability leaves the land tapped while a counter is left, and takes it to the graveyard with the last one.
        Each land in play holds one at least, so several copies lose one when their counters are fewer than they are."""
        for t in list(self.net.transitions.values()):
            found = self._activated_mana(t)
            where = next((e["condition"].get("where") or {} for e in (found[2].get("effects") or [] if found else [])
                          if isinstance(e, Mapping) and e.get("kind") == "conditional"
                          and (e.get("condition") or {}).get("kind") == "objectMatchesFilter"
                          and [x.get("kind") for x in e.get("then") or []] == ["sacrificePermanent"]), None)
            if found is None or t.side is None or where is None or where.get("kind") != "hasCounter" or where.get("maximum") != 0:
                continue
            side, card = t.side, found[0]
            counters = f"pctr:{side}:{card}:{where.get('counter')}"
            taken = sum(w.constant() or 0.0 for p, w in t.inputs if p == counters)
            copies = tuple((1.0, f"{zone}:{side}:{card}", False) for zone in ("bf", "tapped") if f"{zone}:{side}:{card}" in self.net.places)
            leaving = {f"perms:{side}", f"lands:{side}", f"artifacts:{side}"}
            inputs = [arc for arc in t.inputs if arc[0] not in leaving]
            gone = {f"leftThisTurn:{side}", f"gy:{side}", f"gy:{side}:{card}"}
            made = [arc for arc in t.outputs if arc[0] not in gone]
            t.inputs, t.outputs = inputs, made
            types = [place for kind, place in (("Land", "lands"), ("Artifact", "artifacts"))
                     if _is_type(self.definitions[side][card], kind)]
            self.net.add(replace(
                t, id=f"{t.id}:emptied", label=f"{t.label}, its last counter", reads=list(t.reads),
                resets=list(t.resets), transfers=list(t.transfers),
                inputs=[*inputs, *((f"{place}:{side}", const(1)) for place in ("perms", *types))],
                outputs=[*(arc for arc in made if arc[0] != f"tapped:{side}:{card}"),
                         *((place, const(1)) for place in sorted(gone))],
                guards=[*t.guards, Guard(counters, "<=", Lin(taken - 1.0, copies, floor=-BIG_GUARD))]))
            t.guards = [*t.guards, Guard(counters, ">=", Lin(taken, copies, floor=-BIG_GUARD))]

    def stay_tapped(self) -> None:
        """"This doesn't untap during your untap step" (Grim Monolith): the untap step leaves its tapped copies
        where they are; only a move of its own untaps them."""
        stay = {(side, name) for side, cards in self.definitions.items() for name, card in cards.items()
                for rule in card.get("rules") or [] if isinstance(rule, Mapping) and rule.get("kind") == "staticAbility"
                and not rule.get("condition") for m in rule.get("modifiers") or []
                if m.get("kind") == "doesNotUntap" and (m.get("objects") or {}).get("kind") == "self"}
        if not stay:
            return
        places = {f"tapped:{side}:{name}" for side, name in stay}
        places |= {f"tapped:{side}:{kind}" for (side, kind), info in self.net.kinds.items()
                   if (side, str(info.get("card") or kind)) in stay}
        untaps = {phase_place(q, "untap") for q in self.net.players}
        for t in self.net.transitions.values():
            if t.kind == "pass" and any(p in untaps for p, _ in t.outputs):
                t.transfers = [x for x in t.transfers if not (x[0] in places and x[1].startswith("bf:"))]

    def basic_mana(self, side: str, name: str, definition: Mapping[str, Any], rules: list[Mapping[str, Any]]) -> None:
        from .cast_profile import LAND_COLORS, subtypes

        if any(r.get("kind") == "manaAbility" for r in rules):
            return
        for color in [LAND_COLORS[t] for t in subtypes(str(definition.get("typeLine", ""))) if t in LAND_COLORS]:
            self.net.add(Transition(
                f"mana:{side}:{name}:type:{color}", "mana", side, name, f"{name} adds {color}",
                inputs=[(f"bf:{side}:{name}", const(1))],
                outputs=[(f"tapped:{side}:{name}", const(1)), (f"mana:{side}:{color}", const(1)),
                         (f"mana:{side}", const(1))],
                provenance={"card": name, "path": "typeLine (basic land type)"},
            ))

    def given_land_types(self) -> None:
        """"Each land is a Swamp in addition to its other land types": while the permanent that says so is in play, each
        land its filter takes also taps for that type's colour (CR 305.6-7), for whoever controls the land."""
        from .cast_profile import LAND_COLORS, subtypes

        for owner in self.net.players:
            for source, definition in sorted(self.definitions.get(owner, {}).items()):
                for index, rule in enumerate(definition.get("rules") or []):
                    for modifier in rule.get("modifiers") or [] if isinstance(rule, Mapping) and rule.get("kind") == "staticAbility" else []:
                        color, objects = _land_color(rule, modifier), modifier.get("objects") or {}
                        if color is None:
                            continue
                        whose = (objects.get("controller") or {}).get("kind")
                        sides = {None: self.net.players, "eachPlayer": self.net.players, "controllerOf": [owner],
                                 "opponentsOf": [other(owner)]}[whose]
                        for side in sides:
                            for land, body in sorted(self.definitions.get(side, {}).items()):
                                if not _is_type(body, "Land") or not self._matches(body, objects.get("where")) or \
                                        color in [LAND_COLORS.get(t) for t in subtypes(str(body.get("typeLine", "")))]:
                                    continue
                                itself = (side, land) == (owner, source)
                                self.net.add(Transition(
                                    f"mana:{side}:{land}:given:{color}:{owner}:{source}", "mana", side, land, f"{land} adds {color}",
                                    inputs=[(f"bf:{side}:{land}", const(1))],
                                    guards=[] if itself else [self._presence_guard(owner, source, True)],
                                    outputs=[(f"tapped:{side}:{land}", const(1)), (f"mana:{side}:{color}", const(1)),
                                             (f"mana:{side}", const(1))],
                                    provenance={"card": source, "ability": index, "path": f"rules[{index}].modifiers"}))

    def tap_chosen_variants(self, t: Transition, side: str, name: str, rule: Mapping[str, Any]) -> list[Transition]:
        """A cost that taps untapped permanents its controller chooses ("tap two untapped
        artifacts you control"): `tap` costs on the chosen objects of a `chooseObjects`. One
        variant per choice of that many ready permanents (the same card may be chosen more than
        once) that the choice's filter accepts, each tapped. No permanent to choose: no activation."""
        decisions = {str(d.get("id")): d for d in ((rule.get("declaration") or {}).get("decisions") or [])
                     if isinstance(d, Mapping) and d.get("kind") == "chooseObjects"}
        counts: Counter[str] = Counter()
        for cost in rule.get("costs") or []:
            obj = (cost.get("object") or {}) if isinstance(cost, Mapping) and cost.get("kind") == "tap" else {}
            chosen = str(obj.get("id", "")).rsplit(":", 1)[0] if obj.get("kind") == "chosenTarget" else ""
            if chosen in decisions:
                counts[chosen] += 1
        if not counts:
            return [t]
        out = [t]
        for chosen, count in counts.items():
            candidates = decisions[chosen].get("candidates") or {}
            names = [n for n, d in sorted(self.definitions.get(side, {}).items())
                     if not (n in self.pieces[side] and _is_type(d, "Ability"))
                     and (not candidates.get("where") or self._matches(d, candidates["where"]))
                     and not (candidates.get("excludeSource") and n == name)]
            if _creatures_may_match(candidates.get("where")):
                # a creature no list names (a card or a token) may be one the filter takes (its
                # subtypes are not known)
                names += [k for k in UNKNOWN_KINDS if (side, k) in self.net.kinds]
            variants: list[Transition] = []
            for base in out:
                for pick in combinations_with_replacement(names, count):
                    taken = Counter(pick)
                    variants.append(Transition(
                        f"{base.id}@tap:{'+'.join(pick)}", base.kind, base.side, base.card,
                        f"{base.label} tapping {', '.join(pick)}",
                        inputs=[*base.inputs, *((f"bf:{side}:{n}", const(k)) for n, k in taken.items())],
                        outputs=[*base.outputs, *((f"tapped:{side}:{n}", const(k)) for n, k in taken.items())],
                        reads=list(base.reads), guards=list(base.guards), resets=list(base.resets),
                        generic=base.generic, max_fires=base.max_fires,
                        provenance={**base.provenance, "tapped": list(pick)}))
            out = variants
        return out

    def untapped_source(self, t: Transition, side: str, name: str) -> list[Transition]:
        """An ability with no {T} in its cost, whose source only has to be on the battlefield:
        the source may as well be tapped, have just arrived (CR 302.6 binds {T} only), attack or
        block, one variant per place it may be in. An attacker blocked is held by its block pair:
        the variant reads that its kind has one (`blockedKind`); a pump on it then reaches the
        power its strike deals (`power_of` reads the kind's bonuses as it strikes). An attacker
        between the two hits of double strike is `struck`."""
        ready = next((arc for arc in t.reads if arc[0] == f"bf:{side}:{name}"), None)
        if ready is None:
            return [t]
        if (side, name) in self.net.kinds and (side, name, t.provenance.get("ability")) not in self.holdable and \
                not any(p.split(":", 2)[1:] == [side, name] and p.split(":", 1)[0] not in (*OUT_OF_PLAY, "once")
                        for arcs in (t.inputs, t.outputs, t.reads) for p, _ in arcs if p != ready[0]):  # (`once`: a use of it)
            # the move does nothing to its source, which only has to be in play: one move that looks for it
            # anywhere (a variant per place made most of a net: places x targets x cards discarded)
            t.reads = [arc for arc in t.reads if arc is not ready]
            t.guards.append(self._count_guard(side, name, ">=", 1.0))
            t.provenance = {**t.provenance, "sourceAnywhere": True}
            return [t]
        zones = [z for z in (*SACRIFICE_ZONES, "struck", "blocking", "blockedKind") if z != "bf"] \
            if (side, name) in self.net.kinds else ["tapped"]
        if "blockedKind" in zones:
            self.net.place(f"blockedKind:{side}:{name}", "combat", side)
        return [t, *(Transition(
            f"{t.id}@source:{zone}", t.kind, t.side, t.card, f"{t.label} ({zone})",
            inputs=list(t.inputs), reads=[(f"{zone}:{side}:{name}", const(1)) if arc is ready else arc for arc in t.reads],
            guards=list(t.guards), outputs=list(t.outputs), resets=list(t.resets), generic=t.generic,
            max_fires=t.max_fires, provenance={**t.provenance, "source": zone}) for zone in zones)]

    def sacrificed_itself(self, t: Transition, side: str, name: str, rule: Mapping[str, Any]) -> list[Transition]:
        """A cost that sacrifices the source itself without tapping it: the source may be tapped
        or have just arrived (only a {T} cost needs it ready, CR 302.6), one variant per zone; a
        creature leaves the creature count too."""
        costs = [c for c in rule.get("costs") or [] if isinstance(c, Mapping)]
        if not any(c.get("kind") == "sacrificePermanent" and (c.get("permanent") or {}).get("kind") == "self"
                   for c in costs) or any(c.get("kind") == "tap" for c in costs):
            return [t]
        ready = next((arc for arc in t.inputs if arc[0] == f"bf:{side}:{name}"), None)
        if ready is None:
            return [t]
        creature = (side, name) in self.net.kinds
        if creature and not any(arc[0] == f"creatures:{side}" for arc in t.inputs):
            t.inputs.append((f"creatures:{side}", const(1)))
        out = [t]
        for zone in [z for z in SACRIFICE_ZONES if z != "bf"] if creature else ("tapped",):
            out.append(Transition(
                f"{t.id}@{zone}", t.kind, t.side, t.card, f"{t.label} ({zone})",
                inputs=[(f"{zone}:{side}:{name}", const(1)) if arc is ready else arc for arc in t.inputs],
                reads=list(t.reads), guards=list(t.guards), outputs=list(t.outputs), resets=list(t.resets),
                generic=t.generic, max_fires=t.max_fires, provenance={**t.provenance, "from": zone}))
        return out

    def spell_mana(self, side: str, card: str, effects: Any) -> list[dict[str, Lin]]:
        """The mana a spell adds to its controller's pool as it resolves (Dark Ritual), by colour,
        one entry per choice of colours ("two mana in any combination of colours", among those the
        side's cards ask for). The amount is fixed, or counts the cards of its own name in its
        controller's graveyard (Rite of Flame) or the opponent's hand (Jeska's Will). A mode gives
        its mana in the cast that chooses it; a condition the net reads makes a cast of its own
        (`spell_mana_arcs`), another counts for the least of its two sides. An amount not read is counted as unread."""
        out: list[dict[str, Lin]] = [{}]
        for effect in effects or []:
            if not isinstance(effect, Mapping):
                continue
            ways: list[dict[str, Lin]] = []
            if effect.get("kind") == "conditional":
                chosen = self._mode_taken(effect.get("condition"))
                if chosen is None:
                    chosen = self._branches.get(json.dumps(effect.get("condition"), sort_keys=True))
                if chosen is not None:
                    ways = self.spell_mana(side, card, effect.get("then" if chosen else "else"))
                else:
                    then, other_side = (self.spell_mana(side, card, effect.get(branch)) for branch in ("then", "else"))
                    if len(then) == len(other_side) == 1:
                        ways = [{c: min(then[0][c], other_side[0][c], key=lambda w: (w.const, len(w.terms)))
                                 for c in then[0].keys() & other_side[0].keys()}]
            elif effect.get("kind") == "addMana" and _to_controller(effect.get("player")):
                ways = self._added_ways(side, card, effect.get("mana"))
                if not ways:
                    self.net.unclassified["spellMana:unread"] += 1
            if ways and ways != [{}]:
                out = [{c: _plus(had.get(c), way.get(c)) for c in sorted(had.keys() | way.keys())} for had in out for way in ways]
        return out

    def _mode_taken(self, condition: Any) -> bool | None:
        """Whether the cast being built chooses the mode this condition asks for; None for another condition."""
        if self._only_mode is None or not isinstance(condition, Mapping) or condition.get("kind") != "selectionContains" \
                or (condition.get("selection") or {}).get("decisionId") != self._only_mode[0]:
            return None
        return str(condition.get("value")) in self._only_mode[1]

    def _added_ways(self, side: str, card: str, mana: Any, *, every: bool = False) -> list[dict[str, Lin]]:
        """The mana an `addMana` adds, one entry per choice of colours (`every` colour, or those its side asks
        for); none when it is not read."""
        if isinstance(mana, str) and re.fullmatch(r"(\{[WUBRGC]\})+", mana):
            return [{c: Lin(float(n)) for c, n in Counter(re.findall(r"[WUBRGC]", mana)).items()}]
        if not isinstance(mana, Mapping):
            return []
        kind, amount = mana.get("kind"), mana.get("amount")
        if kind == "fixedMana" and str(mana.get("symbol")) in COLORS:
            if _own_graveyard_name(amount):
                return [{str(mana["symbol"]): Lin(0.0, ((1.0, f"gy:{side}:{card}", False),))}]
            zone = (amount.get("zone") or {}) if isinstance(amount, Mapping) and amount.get("kind") == "countCards" else {}
            if zone.get("kind") == "hand" and isinstance(amount, Mapping) and not amount.get("where") and (zone.get("player") or {}).get("kind") == "chosenTarget":
                return [{str(mana["symbol"]): Lin(0.0, ((1.0, f"hand:{other(side)}", False),))}]
        if isinstance(amount, Mapping) and amount.get("kind") == "integer":
            amount = amount.get("value")
        if kind == "fixedMana" and str(mana.get("symbol")) in COLORS and isinstance(amount, int) and not isinstance(amount, bool):
            return [{str(mana["symbol"]): Lin(float(amount))}]
        if kind in {"chooseColor", "chooseColors"} and isinstance(amount, int) and not isinstance(amount, bool) and 0 < amount <= 5:
            colors = "WUBRG" if every else self._asked_colors(side)
            picks = combinations_with_replacement(colors, amount) if kind == "chooseColors" else ((c,) * amount for c in colors)
            return [{c: Lin(float(n)) for c, n in Counter(pick).items()} for pick in picks]
        return []

    def _asked_colors(self, side: str) -> str:
        """The colours the cards of a side ask for in a cost; all five when they ask for none. Mana
        of a colour nothing asks for pays no more than one of these does."""
        from .cast_profile import _walk

        asked = {c for d in self.definitions[side].values() for cost in
                 [d.get("manaCost"), *(v for node in _walk(d.get("rules")) for k, v in node.items() if k != "mana")]
                 if isinstance(cost, str) for symbol in re.findall(r"\{([^{}]+)\}", cost) for c in symbol if c in "WUBRG"}
        return "".join(c for c in "WUBRG" if c in asked) or "WUBRG"

    def spell_mana_arcs(self, side: str, card: str, rules: Iterable[Mapping[str, Any]]) -> list[
            tuple[str, list[tuple[str, Expr]], list[Guard]]]:
        """`spell_mana` of a spell's abilities as arcs of its cast: (the colours chosen, the arcs, the guards), one
        per choice, and one per side of a condition the net reads (threshold: five mana or three)."""
        effects = [e for rule in rules for e in rule.get("effects") or []]
        cases: list[tuple[str, dict[str, bool], list[Guard]]] = [("", {}, [])]
        for at, effect in enumerate(effects):
            if not isinstance(effect, Mapping) or effect.get("kind") != "conditional" or \
                    self._mode_taken(effect.get("condition")) is not None or not any(
                        isinstance(e, Mapping) and e.get("kind") == "addMana"
                        for branch in ("then", "else") for e in effect.get(branch) or []):
                continue
            read = self.condition_read(effect.get("condition"), side, card, at)
            if read is None:
                continue
            condition = json.dumps(effect.get("condition"), sort_keys=True)
            cases = [(tag + label, {**taken, condition: holds}, [*guards, *read[0 if holds else 1]])
                     for tag, taken, guards in cases for label, holds in (("+if", True), ("", False))]
        out: list[tuple[str, list[tuple[str, Expr]], list[Guard]]] = []
        for tag, taken, guards in cases:
            self._branches = taken
            try:
                ways = self.spell_mana(side, card, effects)
            finally:
                self._branches = {}
            out += [(tag + ("" if len(ways) == 1 else ":" + "".join(c * int(w.const) for c, w in way.items())),
                     [(place, w) for c, w in way.items() for place in (f"mana:{side}:{c}", f"mana:{side}")], guards)
                    for way in ways]
        return out

    def land_untaps(self, side: str, rule: Mapping[str, Any]) -> list[tuple[str, Expr]]:
        """A spell that untaps up to N lands its controller chooses: N tokens of `untapLands`, each
        spent by `untapLand:side:L` on one tapped land L (no choice made at the cast)."""
        chosen: dict[str, float] = {}
        out: list[tuple[str, Expr]] = []
        for effect in rule.get("effects") or []:
            if not isinstance(effect, Mapping):
                continue
            if effect.get("kind") == "choosePermanents":
                from .walker import _types_in

                where = (effect.get("candidates") or {}).get("where")
                most = effect.get("maximum") or {}
                if "Land" in _types_in(where) and most.get("kind") == "integer":
                    chosen[str(effect.get("id"))] = _number(most.get("value"))
            elif effect.get("kind") == "untapPermanents":
                decision = str((effect.get("objects") or {}).get("decisionId"))
                if decision in chosen:
                    out.append((f"untapLands:{side}", const(chosen[decision])))
                    self.untapped_lands.add(side)
                else:
                    self.net.unclassified["untap:notChosenLands"] += 1
        return out

    def add_land_untaps(self, only: str | None = None) -> None:
        """Each chosen land untaps (`untapLand:side:L`, one `untapLands` token); `untapLands:side:done`
        drops the tokens left, the choice made. All are chosen as the spell resolves
        (`untaps_at_once`): no token waits for a land tapped later."""
        for side in sorted(self.untapped_lands):
            if only not in {None, side} or f"untapLands:{side}:done" in self.net.transitions:
                continue
            self.net.add(Transition(
                f"untapLands:{side}:done", "untap", side, None, f"{side} untaps no more lands",
                guards=[Guard(f"untapLands:{side}", ">=", const(1))], resets=[f"untapLands:{side}"],
                provenance={"path": "untapPermanents"}))
            for card, definition in sorted(self.definitions.get(side, {}).items()):
                if _is_type(definition, "Land"):
                    self.net.add(Transition(
                        f"untapLand:{side}:{card}", "untap", side, card, f"{side} untaps {card}",
                        inputs=[(f"untapLands:{side}", const(1)), (f"tapped:{side}:{card}", const(1))],
                        outputs=[(f"bf:{side}:{card}", const(1))],
                        provenance={"card": card, "path": "untapPermanents"},
                    ))

    def _enter_mana(self, side: str, name: str, index: int, added: list[tuple[str | None, Counter[str]]]) -> str:
        """The place of an enter trigger that adds mana of a colour its controller chooses
        (`trig:side:name:enterMana<index>`) and its resolutions, one per colour (CR 106.4: the
        mana stays in the pool until the step ends)."""
        place = f"trig:{side}:{name}:enterMana{index}"
        if place not in self.net.places:
            self.net.place(place, "event", side, "enters (mana)")
            for choice, units in added:
                self.net.add(Transition(
                    f"trigger:{side}:{name}:enterMana{index}:{choice}", "trigger", side, name,
                    f"{name} trigger (enters, adds {choice})", inputs=[(place, const(1))],
                    outputs=[*[(f"mana:{side}:{c}", const(n)) for c, n in units.items()],
                             (f"mana:{side}", const(sum(units.values())))],
                    provenance={"card": name, "ability": index, "path": f"rules[{index}].effects",
                                "color": choice}))
        return place

    def _choice_symbols(self, t: Transition) -> list[tuple[str, list[str]]]:
        """The symbols of the cost `t` pays that may be paid several ways: its card's own cost for a cast by its
        printed cost, the mana costs of its ability for an activation."""
        definition = self.definitions.get(str(t.side), {}).get(str(t.card)) or {}
        if t.kind == "cast" and t.provenance.get("path") == "manaCost" and not any(
                mark in t.id for mark in ("@alt", "@flashback", "@escape", "@free")):
            return _symbol_choices(str(definition.get("manaCost") or "").split("//")[0])
        rules = definition.get("rules") or []
        index = t.provenance.get("ability")
        if t.kind != "activate" or not isinstance(index, int) or not 0 <= index < len(rules):
            return []
        return [s for cost in rules[index].get("costs") or [] if isinstance(cost, Mapping) and
                cost.get("kind") == "payMana" for s in _symbol_choices(cost.get("manaCost"))]

    def symbol_ways(self) -> None:
        """A hybrid symbol is paid with either of its colours (CR 107.4e), a Phyrexian one with its colour or 2 life
        (CR 107.4f): one variant per way to pay the symbols of a cost, beside the move that pays each with its first
        colour. A creature tapped for convoke pays a hybrid symbol with either of its colours too (CR 702.51a)."""
        for t in list(self.net.transitions.values()):
            symbols = self._choice_symbols(t) if t.side is not None else []
            if not symbols:
                continue
            seen = {tuple(sorted(first for first, _ in symbols))}
            for way in product(*([first, *others] for first, others in symbols)):
                if tuple(sorted(way)) in seen:
                    continue
                seen.add(tuple(sorted(way)))
                if t.provenance.get("convoke"):
                    self._convoked_way(t, Counter(way) - Counter(first for first, _ in symbols),
                                       Counter(first for first, _ in symbols) - Counter(way), "+".join(sorted(way)))
                    continue
                pool, ok = f"mana:{t.side}", True
                less: Counter[str] = Counter()
                more: Counter[str] = Counter()
                for (first, _), paid in zip(symbols, way, strict=True):
                    if paid == first:
                        continue
                    less[f"{pool}:{first}"] += 1
                    if paid == "2":
                        more["generic"] += 2
                        less[pool] += 1
                    elif paid == "life":
                        more["life"] += 2
                        less[pool] += 1
                    else:
                        more[f"{pool}:{paid}"] += 1
                inputs = []
                for place, weight in t.inputs:
                    n = weight.constant()
                    if n is not None and less[place]:
                        gone = min(less[place], n)
                        less[place] -= int(gone)
                        weight = const(n - gone)
                    if weight.constant() != 0:
                        inputs.append((place, weight))
                ok = not any(less.values())
                if not ok:
                    continue  # the cost was changed (a free cast): nothing to choose
                inputs += [(place, const(n)) for place, n in more.items() if place not in {"life", "generic"}]
                generic = t.generic
                if more["generic"]:
                    base = generic[1] if generic is not None else const(0)
                    if not isinstance(base, Lin):
                        continue
                    generic = (str(t.side), Lin(base.const + more["generic"], base.terms, base.floor))
                guards, outputs = list(t.guards), list(t.outputs)
                if more["life"]:
                    outputs.append((f"lifeLost:{t.side}", const(more["life"])))
                    guards += life_payable(str(t.side), [const(more["life"])])
                name = "+".join(sorted(way))
                self.net.add(replace(
                    t, id=f"{t.id}@pay:{name}", label=f"{t.label} (paid {name})", inputs=inputs, generic=generic,
                    guards=guards, outputs=outputs, reads=list(t.reads), resets=list(t.resets),
                    transfers=list(t.transfers), provenance={**t.provenance, "pays": name}))

    def _convoked_way(self, t: Transition, more: Counter[str], less: Counter[str], name: str) -> None:
        """The cast `t` of a convoke spell with `more` pips of some colours and `less` of others: each colour's arcs,
        what its creatures tapped pay left out, and the most they may pay of it (`convoke_guards`)."""
        side = str(t.side)
        if not {*more, *less} <= set(COLORS):
            self.net.unclassified["convoke:symbol"] += 1  # {2/W}, {W/P}
            return
        inputs, guards, asked = [], [], Counter(more)
        for place, weight in t.inputs:
            colour = next((c for c in COLORS if isinstance(weight, Lin) and any(p == f"cvk:{side}:{c}" for _, p, _ in weight.terms)), None)
            if colour is None or not place.startswith(f"mana:{side}"):
                inputs.append((place, weight))
                continue
            assert isinstance(weight, Lin)
            pips = weight.const + more[colour] - less[colour]
            asked.pop(colour, None)
            if pips > 0:
                inputs.append((place, Lin(pips, weight.terms, floor=0.0)))
        for colour, n in asked.items():
            left = Lin(float(n), ((-1.0, f"cvk:{side}:{colour}", False),), floor=0.0)
            inputs += [(f"mana:{side}:{colour}", left), (f"mana:{side}", left)]
        for g in t.guards:
            colour = g.place.rsplit(":", 1)[1] if g.place.startswith(f"cvk:{side}:") else None
            most = g.rhs.constant() if colour is not None and g.op == "<=" else None
            guards.append(g if most is None or colour is None else Guard(g.place, g.op, const(most + more[colour] - less[colour]), g.family))
        self.net.add(replace(
            t, id=f"{t.id}@pay:{name}", label=f"{t.label} (paid {name})", inputs=inputs, guards=guards, outputs=list(t.outputs),
            reads=list(t.reads), resets=list(t.resets), transfers=list(t.transfers), provenance={**t.provenance, "pays": name}))

    def manaless_casts(self) -> None:
        """"You can't spend mana to cast this spell": what is left of its cost once its cards are exiled (delve) is paid
        by the creatures tapped for it (convoke), each for one mana of it; a cost they cannot pay is no way to cast it."""
        for t in list(self.net.transitions.values()):
            if t.kind != "cast" or t.side is None or not _no_mana_spent(self.definitions.get(t.side, {}).get(str(t.card)) or {}):
                continue
            pool, credit = f"mana:{t.side}", f"cvk:{t.side}"
            costs = [(p.replace(pool, credit, 1), w) for p, w in t.inputs if p.startswith(f"{pool}:")]
            costs += [(credit, t.generic[1])] if t.generic is not None else []
            paid: list[tuple[str, Expr]] = []
            for place, weight in costs:
                if isinstance(weight, Lin) and any(p == place for _, p, _ in weight.terms):
                    left = Lin(weight.const, tuple(x for x in weight.terms if x[1] != place), floor=0.0)
                    if left.terms or left.const > 0:
                        paid.append((place, left))
                elif weight.constant() != 0:
                    break
            else:
                t.inputs = [*((p, w) for p, w in t.inputs if p != pool and not p.startswith(f"{pool}:")), *paid]
                t.generic = None
                t.provenance = {**t.provenance, "noMana": True}
                continue
            del self.net.transitions[t.id]

    def _mana_rule(self, t: Transition, key: str) -> list[Mapping[str, Any]]:
        """The `spendRestriction`s with `key` of the mana `t` adds, read in its rule."""
        from .cast_profile import _walk

        rules = (self.definitions.get(str(t.side), {}).get(str(t.card)) or {}).get("rules") or []
        index = t.provenance.get("ability")
        if not isinstance(index, int) or not 0 <= index < len(rules):
            return []
        return [r for n in _walk(rules[index]) if n.get("kind") == "addMana" and
                isinstance(r := n.get("spendRestriction"), Mapping) and r.get(key)]

    def restricted_mana(self) -> None:
        """Mana some moves only may spend ("spend this mana only to cast a creature spell", CR 106.6): it is in the
        pool with the rest, and counted apart (`only:side:n`). A move it may pay for spends it first; any other must
        find its whole cost beside it. It is lost with the pool. And mana kept until end of turn
        (`retained:side:symbol`, `mana_kept`)."""
        filters: dict[str, tuple[str, Mapping[str, Any]]] = {}
        for t in list(self.net.transitions.values()):
            if t.side is None or t.kind not in {"mana", "trigger", "cast", "activate", "resolve"}:
                continue
            pool = f"mana:{t.side}"
            added = [(p, w) for p, w in t.outputs if p == pool or p.startswith(f"{pool}:")]
            if not added:
                continue
            if self._mana_rule(t, "retainedUntilEndOfTurn"):
                t.outputs += [(self.net.place(f"retained:{t.side}:{p.rsplit(':', 1)[1]}", "mana", t.side), w)
                              for p, w in added if p != pool]
            for restriction in self._mana_rule(t, "kind")[:1]:
                if restriction.get("kind") not in {"castSpell", "castSpellOrActivateAbility"}:
                    self.net.unclassified[f"mana:only:{restriction.get('kind')}"] += 1
                    continue
                key = json.dumps([t.side, restriction.get("kind"), restriction.get("where")], sort_keys=True)
                at = next((p for p, (_, r) in filters.items() if json.dumps(
                    [p.split(":")[1], r.get("kind"), r.get("where")], sort_keys=True) == key), None)
                if at is None:
                    at = self.net.place(f"only:{t.side}:{len(filters)}", "mana", t.side)
                    filters[at] = (t.side, restriction)
                t.outputs += [(at, w) for p, w in added if p == pool]
        for at, (side, restriction) in filters.items():
            pool = f"mana:{side}"
            for t in self.net.transitions.values():
                if t.kind == "pass":
                    t.resets.append(at)
                    continue
                paid = [w for p, w in t.inputs if p == pool] + \
                    ([t.generic[1]] if t.generic is not None and t.generic[0] == side else [])
                if not paid:
                    continue
                if any(not isinstance(w, Lin) for w in paid):
                    self.net.unclassified["mana:only:cost"] += 1
                    continue
                parts = [w for w in paid if isinstance(w, Lin)]
                total = Lin(sum(w.const for w in parts), tuple(x for w in parts for x in w.terms), floor=0.0)
                definition = self.definitions.get(side, {}).get(str(t.card))
                spends = definition is not None and self._matches(definition, restriction.get("where")) and (
                    t.kind == "cast" or t.kind == "activate" and restriction.get("kind") == "castSpellOrActivateAbility")
                if spends:
                    t.inputs.append((at, Least(total, tokens(at))))
                else:
                    t.guards.append(Guard(pool, ">=", Lin(total.const, (*total.terms, (1.0, at, False)), floor=0.0)))

    def _made_colors(self) -> dict[str, set[str]]:
        """The colours of mana each player's moves add."""
        makes: dict[str, set[str]] = defaultdict(set)
        for t in self.net.transitions.values():  # a mana ability, a trigger or a spell that adds mana
            for place, _ in t.outputs:
                parts = place.split(":")
                if len(parts) == 3 and parts[0] == "mana" and parts[2] in "WUBRG":
                    makes[parts[1]].add(parts[2])
        return makes

    def converge_targets(self) -> None:
        """"Exile it if its mana value is at most the number of colours of mana spent" ({X}{W}): to exile a permanent
        of mana value N, its caster pays X with as many other colours as it takes, one mana of each; one cast per
        set of them. A permanent no set of colours reaches is not targeted: nothing would happen to it."""
        from itertools import combinations

        makes = self._made_colors()
        for t in list(self.net.transitions.values()):
            source = self.definitions.get(str(t.side), {}).get(str(t.card)) or {}
            if t.kind != "cast" or t.side is None or not t.provenance.get("target") or \
                    "{X}" not in str(source.get("manaCost")) or not any(
                        isinstance(e, Mapping) and (e.get("condition") or {}).get("kind") == "objectMatchesFilter"
                        and ((e["condition"].get("where") or {}).get("right") or {}).get("kind") == "colorsOfManaSpentToCastSource"
                        for rule in source.get("rules") or [] if isinstance(rule, Mapping) for e in rule.get("effects") or []):
                continue
            aimed = str(t.provenance["target"])
            card = aimed.removeprefix("stolen:")
            card = next((str(info["card"]) for (_, kind), info in self.net.kinds.items() if kind == card and info.get("card")), card)
            definition = next((d[card] for d in self.definitions.values() if card in d), None)
            pips = {p.split(":")[2] for p, _ in t.inputs if p.startswith(f"mana:{t.side}:")}
            more = max(0, int(_mana_value(definition)) - len(pips)) if definition is not None else 0
            del self.net.transitions[t.id]
            for added in combinations(sorted(makes[t.side] - pips), more):
                self.net.add(replace(
                    t, id=f"{t.id}@colors:{''.join(added)}" if added else t.id, reads=list(t.reads),
                    inputs=[*t.inputs, *((f"mana:{t.side}:{c}", const(1)) for c in added),
                            *([(f"mana:{t.side}", const(more))] if more else [])],
                    outputs=list(t.outputs), resets=list(t.resets), transfers=list(t.transfers), guards=list(t.guards),
                    provenance={**t.provenance, "colorsSpent": len(pips) + more, "x": more}))

    def colors_spent_counters(self) -> None:
        """A creature that enters with a +1/+1 counter per colour of mana spent to cast it (a
        `putEnteringCounters` counting `colorsOfManaSpentToCastSource`, its own or the one of the
        creature a clone copies, CR 707.2): one cast per set of extra colours its controller's mana
        can make, each paid with one mana of that colour from the generic part. With k colours
        spent it enters as `counted_kind` k, a kind of its own with k counters in its body: two of
        them with different counters are not one kind (one power), as a fight or a block needs."""
        from itertools import combinations

        makes = self._made_colors()
        for t in list(self.net.transitions.values()):
            if t.kind != "cast" or t.side is None or t.generic is None or t.generic[1].constant() is None:
                continue
            side = t.side
            kind = str(t.provenance.get("copies") or t.card or "")
            info = self.net.kinds.get((side, kind))
            definition = self.definitions.get(side, {}).get(str((info or {}).get("card") or kind)) or {}
            if info is None or info.get("parents") or not _counts_colors_spent(definition):
                continue
            # a copy of one that entered with counters copies the card, not its counters (CR 707.2)
            entered = kind
            if info.get("counted") is not None and (side, str(info.get("card"))) in self.net.kinds:
                kind = str(info.get("card"))
            pips = {p.split(":")[2] for p, _ in t.inputs if p.count(":") == 2 and p.startswith(f"mana:{side}:")
                    and p.split(":")[2] in "WUBRG"}
            generic = t.generic[1].constant() or 0.0
            extra = sorted(makes[side] - pips)
            variants: list[Transition] = []
            for size in range(0, min(len(extra), int(generic)) + 1):
                for added in combinations(extra, size):
                    spent = len(pips) + size
                    into = counted_kind(self.net, side, kind, spent) if spent else kind
                    entering = {f"{zone}:{side}:{entered}": f"{zone}:{side}:{into}" for zone in IDLE_ZONES}
                    variants.append(replace(
                        t, id=f"{t.id}@colors:{''.join(added)}" if added else t.id,
                        label=f"{t.label} ({spent} colours)",
                        inputs=[*t.inputs, *((f"mana:{side}:{c}", const(1)) for c in added),
                                *([(f"mana:{side}", const(size))] if size else [])],
                        generic=(side, const(generic - size)), reads=list(t.reads), resets=list(t.resets),
                        transfers=list(t.transfers), guards=list(t.guards),
                        outputs=[(entering.get(p, p), w) for p, w in t.outputs],
                        provenance={**t.provenance, "colorsSpent": spent}))
            del self.net.transitions[t.id]
            for variant in variants:
                self.net.add(variant)

    def sunbursts(self) -> None:
        """Sunburst on a permanent that is not a creature (CR 702.44a): a charge counter for each colour of mana spent
        to cast it. X paid with one mana of each of k colours, one cast per set of colours (the same colour twice, or
        colourless mana, adds to X and nothing else: left out)."""
        from itertools import combinations

        makes = self._made_colors()
        for t in list(self.net.transitions.values()):
            definition = self.definitions.get(str(t.side), {}).get(str(t.card)) or {}
            if t.kind != "cast" or "sunburst" not in _keywords(definition) or _is_type(definition, "Creature") or \
                    str(definition.get("manaCost") or "").count("{X}") != 1:
                continue
            side, colors = str(t.side), sorted(makes[str(t.side)] & set("WUBRG"))
            charges = self.net.place(f"pctr:{side}:{t.card}:charge", "counter", side)
            for size in range(1, len(colors) + 1):
                for spent in combinations(colors, size):
                    self.net.add(replace(
                        t, id=f"{t.id}@colors:{''.join(spent)}", label=f"{t.label} ({size} colours)",
                        inputs=[*t.inputs, *((f"mana:{side}:{c}", const(1)) for c in spent), (f"mana:{side}", const(size))],
                        outputs=[*t.outputs, (charges, const(size))], reads=list(t.reads), resets=list(t.resets),
                        transfers=list(t.transfers), guards=list(t.guards), provenance={**t.provenance, "colorsSpent": size}))

    def delves(self) -> None:
        """Delve (CR 702.66): each card its caster exiles from their graveyard as the spell is cast
        pays for {1} of its generic cost. One variant of each cast per number k of cards exiled,
        from 1 to the generic cost, the generic cost lowered by k; no more than what a cost reducer,
        or the creatures tapped for it (convoke), leave of it. The variant needs k cards in the graveyard and asks k
        exiles (`delveReq`), which come before anything else reads the graveyard or a step ends.
        Mine are my choice: by name for a card with a use there (a move reads it by name, or a rule
        of its own works from the graveyard: a trigger, a cast from it, dredge), unnamed for the
        others (forced when no card with a use is there). The opponent's are forced and unnamed:
        their named cards stay (more moves of theirs, never fewer). The cards an escape exiles (CR 702.138) are asked the
        same way, those it must exile by card type (`delveReq:side:type`) by name, for both players."""
        casts = [t for t in self.net.transitions.values() if t.kind == "cast" and t.side is not None
                 and t.generic is not None and "delve" in {str(a.get("kind")) for a in _keyword_abilities(
                     self.definitions.get(t.side, {}).get(str(t.card)) or {})}]
        sides = sorted({str(t.side) for t in casts} | {q for q in self.net.players if f"delveReq:{q}" in self.net.places})
        used: dict[str, list[str]] = {}
        for side in sides:
            gy = f"gy:{side}:"
            names = {p[len(gy):] for t in self.net.transitions.values()
                     for p in [*(a for a, _ in [*t.inputs, *t.reads]), *(g.place for g in t.guards)]
                     if p.startswith(gy)}
            names |= {name for name, definition in self.definitions.get(side, {}).items()
                      if any(isinstance(r, Mapping) and r.get("triggerZone") == "graveyard"
                             for r in definition.get("rules") or [])
                      or {str(a.get("kind")) for a in _keyword_abilities(definition)} & {*GRAVEYARD_CASTS, "dredge"}}
            used[side] = sorted(n for n in names if f"{gy}{n}" in self.net.places)
        counting: dict[str, list[str]] = {}
        for t in casts:
            generic = t.generic[1] if t.generic else None
            if not isinstance(generic, Lin):
                self.net.unclassified["delve:reducedCost"] += 1
                continue
            if any(c > 0 for c, _, _ in generic.terms):
                self.net.unclassified["delve:raisedCost"] += 1  # (a tax too can be paid so: not more than the printed cost here)
            lowers = next((x for x in generic.terms if x[0] < 0), None)
            side = str(t.side)
            request = self.net.place(f"delveReq:{side}", "rule", side)
            counted = _delve_counted(self.definitions.get(side, {}).get(str(t.card)) or {})
            if counted is not None:
                # what it exiles counts ("a +1/+1 counter for each instant and sorcery card exiled with it"): a request
                # of its own, in which each of those cards is named
                request = self.net.place(f"delveReq:{side}@{t.card}", "rule", side)
                counting[request] = [c for c, d in sorted(self.definitions[side].items())
                                     if self._matches(d, counted) and f"gy:{side}:{c}" in self.net.places]
            for k in range(1, int(generic.const) + 1):
                left = Lin(generic.const - k, generic.terms, floor=0.0)
                there = [Guard(f"gy:{side}", ">=", const(float(k)))]
                if lowers is not None:  # (each card exiled pays for a {1} still asked)
                    there.append(Guard(lowers[1], "<=", Lin(left.const / -lowers[0], tuple(
                        (c / -lowers[0], p, h) for c, p, h in generic.terms if p != lowers[1]), floor=-BIG_GUARD), ORDER))
                self.net.add(replace(
                    t, id=f"{t.id}+delve{k}", label=f"{t.label}, exiling {k} from the graveyard (delve)",
                    inputs=list(t.inputs), reads=list(t.reads), outputs=[*t.outputs, (request, const(float(k)))],
                    resets=list(t.resets), transfers=list(t.transfers),
                    guards=[*t.guards, *there],
                    generic=(side, left) if left.const > 0 or left.terms else None,
                    provenance={**t.provenance, "delve": k}))
        for side in self.net.players:
            for card_type, places in self.graveyard_cards_by_type(side).items():
                self._exiled_by_type(side, card_type, places)
        for request in [*(f"delveReq:{side}" for side in sides), *counting]:
            side, _, spell = request.split(":", 1)[1].partition("@")
            graveyard, counts = f"gy:{side}", counting.get(request, [])
            base = f"delve:{side}{'@' + spell if spell else ''}"
            if request not in self.net.places:
                continue

            def grown(card: str, spell: str = spell, side: str = side, counts: list[str] = counts) -> list[tuple[str, Expr]]:
                """The +1/+1 counter the spell enters with for `card`, exiled as it is cast."""
                return [(f"{on}:{side}:{spell}", const(1)) for on in ("boost", "tough", "ctr")
                        if on != "ctr" or f"ctr:{side}:{spell}" in self.net.places] if card in counts else []

            exile = self.net.place(f"exile:{side}", "zone", side)
            waits = Guard(request, "<=", const(0), ORDER)
            for t in self.net.transitions.values():
                if t.kind == "pass" or any(p == graveyard or p.startswith(f"{graveyard}:")
                                           for p, _ in [*t.inputs, *t.reads]):
                    t.guards.append(waits)
            # each exile is one of the request's (`request`: the relaxation spends its count only)
            unnamed = dict(inputs=[(request, const(1)), (graveyard, const(1))], outputs=[(exile, const(1))],
                           provenance={"request": request})
            if side != "me":
                self.net.add(Transition(base, "delve", side, None, f"{side} exiles a card (delve)", urgent=True,
                                        guards=[Guard(f"{graveyard}:{c}", "<=", const(0)) for c in counts],
                                        **unnamed))  # type: ignore[arg-type]
                for c in counts:  # (those that count first: their creature is the bigger)
                    self.net.add(Transition(
                        f"{base}:{c}", "delve", side, c, f"{side} exiles {c} (delve)", urgent=True,
                        inputs=[(request, const(1)), (graveyard, const(1)), (f"{graveyard}:{c}", const(1))],
                        outputs=[(exile, const(1)), *grown(c)], provenance={"delves": c, "request": request}))
                continue
            shown = sorted({*used[side], *counts})
            kept = tuple((1.0, f"{graveyard}:{c}", False) for c in shown)
            spare = Guard(graveyard, ">=", Lin(1.0, kept))
            self.net.add(Transition(  # no card with a use there: no choice
                f"{base}:spare", "delve", side, None, f"{side} exiles a card with no use there (delve)",
                guards=[spare, *(Guard(p, "<=", const(0)) for _, p, _ in kept)], urgent=True,
                **unnamed))  # type: ignore[arg-type]
            if kept:
                self.net.add(Transition(
                    f"{base}:spare?", "delve", side, None, f"{side} exiles a card with no use there (delve)",
                    guards=[spare], **unnamed))  # type: ignore[arg-type]
            for c in shown:
                self.net.add(Transition(
                    f"{base}:{c}", "delve", side, c, f"{side} exiles {c} (delve)",
                    inputs=[(request, const(1)), (graveyard, const(1)), (f"{graveyard}:{c}", const(1))],
                    outputs=[(exile, const(1)), *grown(c)], provenance={"delves": c, "request": request}))

    def _exiled_by_type(self, side: str, card_type: str, places: list[str]) -> None:
        """The card of this type an escape exiles (`_escape_types`). None left: one exiled for another type had it too."""
        request, graveyard = f"delveReq:{side}:{card_type}", f"gy:{side}"
        if request not in self.net.places:
            return
        for t in self.net.transitions.values():
            if t.kind == "pass" or any(p == graveyard or p.startswith(f"{graveyard}:") for p, _ in [*t.inputs, *t.reads]):
                t.guards.append(Guard(request, "<=", const(0), ORDER))
        exile = self.net.place(f"exile:{side}", "zone", side)
        for place in places:
            card = place.split(":", 2)[2]
            self.net.add(Transition(
                f"delve:{side}:{card_type}:{card}", "delve", side, card, f"{side} exiles {card} ({card_type}, escape)", urgent=side != "me",
                inputs=[(request, const(1)), (graveyard, const(1)), (place, const(1))], outputs=[(exile, const(1))],
                provenance={"delves": card, "request": request}))
        first, *rest = places
        self.net.add(Transition(
            f"delve:{side}:{card_type}:had", "delve", side, None, f"{side} exiled a {card_type} already (escape)", urgent=True,
            inputs=[(request, const(1))], provenance={"request": request},
            guards=[Guard(first, "<=", Lin(0.0, tuple((-1.0, p, False) for p in rest), floor=-BIG_GUARD))]))

    def graveyard_leave_counters(self) -> None:
        """"Whenever a <filter> card leaves your graveyard, put a +1/+1 counter on this creature": every move that takes
        such a card out of that graveyard, by name or with the whole of it, makes the creatures of its kind there as
        much bigger. Those exiled to pay for the creature itself left before it was there."""
        for side in self.net.players:
            for name, definition in self.definitions.get(side, {}).items():
                for rule in definition.get("rules") or []:
                    event = rule.get("event") or {} if isinstance(rule, Mapping) else {}
                    effects = rule.get("effects") or [] if event.get("kind") == "cardsLeftGraveyard" else []
                    if len(effects) != 1 or effects[0].get("kind") != "putCounters" or effects[0].get("counter") != "+1/+1" or \
                            (effects[0].get("permanent") or {}).get("kind") != "self" or rule.get("condition") or \
                            not _to_controller(event.get("player")) or (side, name) not in self.net.kinds:
                        continue
                    each = _number((effects[0].get("count") or {}).get("value"))
                    cards = {f"gy:{side}:{c}" for c, d in self.definitions[side].items()
                             if f"gy:{side}:{c}" in self.net.places and self._matches(d, event.get("where"))}
                    kinds = [k for (q, k), info in self.net.kinds.items() if q == side and info.get("card", k) == name]
                    self.net.unclassified["trigger:cardsLeftGraveyard"] -= 1
                    for t in self.net.transitions.values():
                        if t.provenance.get("request") == f"delveReq:{side}@{name}":
                            continue
                        left = [w for p, w in t.inputs if p in cards] + [tokens(p) for p in t.resets if p in cards]
                        for kind in kinds if left else []:
                            there = Lin(0.0, tuple((BIG_GUARD, p, False) for p in in_play_places(self.net, side, kind)))
                            for on in ("boost", "tough", "ctr"):
                                place = f"{on}:{side}:{kind}"
                                if on == "ctr" and place not in self.net.places:
                                    continue
                                t.outputs += [(place, Least(w, there)) for w in left for _ in range(int(each))]
        self.net.unclassified += Counter()  # (drops what is read after all)

    def untaps_at_once(self) -> None:
        """"Untap up to N lands" is chosen in full as the spell resolves (CR 608.2): while its
        tokens (`untapLands`) are left, the moves of its controller wait but the untaps, the
        `:done` that drops the rest and the urgent ones. A token kept for later would untap a land
        tapped after the spell resolved. Prohibition guards (none left): the relaxation ignores
        them. Run last."""
        for side in sorted(self.untapped_lands):
            place = f"untapLands:{side}"
            guard = Guard(place, "<=", const(0), "prohibition")
            for t in self.net.transitions.values():
                if t.side == side and not t.urgent and not any(p == place for p, _ in t.inputs) and \
                        not any(g.place == place for g in t.guards):
                    t.guards.append(guard)

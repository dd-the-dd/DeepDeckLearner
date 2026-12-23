"""Net builder, layer 5: counters, sacrifices and discards.

Owns the variants of a move that puts counters on a chosen permanent, sacrifices (a cost, an
edict), discards as a cost, proliferate, and the counters that return a creature (undying,
persist).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from itertools import combinations, product
from typing import Any

from .petri_build_mana import ManaBuilder
from .petri_combat import _dies, _to_graveyard
from .petri_ir import _creatures_may_match, _events_this_turn, _is_type, _keyword_abilities, _number
from .petri_kinds import UNKNOWN_KINDS, counted_kind, in_play_places, power_of, toughness_of
from .petri_net import (
    BIG_GUARD,
    Expr,
    Guard,
    Least,
    Lin,
    Transition,
    _bind_arcs,
    _move_key,
    carried_const,
    const,
    tokens,
)
from .petri_zones import BATTLEFIELD_ZONES, IDLE_ZONES, SACRIFICE_ZONES

SHRINK_SETS = 3
"""Kinds of mine a proliferate may shrink in every combination (`proliferate_choices`); past it, one at a time."""


def _target_player_edict(rule: Mapping[str, Any]) -> tuple[Any, int, bool] | None:
    """A spell's "target player sacrifices N creatures": the target player chooses N of their
    creatures (`chooseCards` from their permanents), then sacrifices the cards chosen. (The
    creature filter, N, whether the target may be either player), or None."""
    from .walker import _types_in

    if not isinstance(rule, Mapping):
        return None
    decisions = {str(d.get("id")): d for d in (rule.get("declaration") or {}).get("decisions") or []
                 if isinstance(d, Mapping)}
    effects = [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]
    for choose in effects:
        player = choose.get("player") or {}
        source = choose.get("from") or {}
        decision = decisions.get(str(player.get("id"))) if player.get("kind") == "chosenTarget" else None
        if choose.get("kind") != "chooseCards" or decision is None or source.get("kind") != "eachPermanent" or \
                source.get("player") != player or "Creature" not in _types_in(source.get("where")):
            continue
        sacrificed = any(e.get("kind") == "sacrificePermanents" and e.get("player") == player and
                         (e.get("objects") or {}).get("kind") == "decisionResult" and
                         (e.get("objects") or {}).get("decisionId") == choose.get("id") for e in effects)
        candidates = decision.get("candidates") or {}
        if not sacrificed or candidates.get("kind") != "players":
            continue
        count = int(_number((choose.get("count") or {}).get("value")) or 1)
        either = (candidates.get("where") or {}).get("kind") != "isOpponentOf"
        return source.get("where"), count, either
    return None


def _target_conditions(effects: Any) -> dict[int, tuple[Any, bool, bool]]:
    """Counters put under a condition on their own target ("if target creature is legendary,
    put a +1/+1 counter on it": a `conditional` whose condition is `objectMatchesFilter` of the
    chosen target the `putCounters` names): per such effect (by `id`), the filter, whether it
    must hold (the `then` branch) or not (`else`), and whether the other branch puts no
    counters (a target that does not meet it gets none)."""
    from .cast_profile import _walk

    out: dict[int, tuple[Any, bool, bool]] = {}
    for node in _walk(effects):
        condition = node.get("condition")
        if node.get("kind") not in {"conditional", "conditionalEffect"} or not isinstance(condition, Mapping) or \
                condition.get("kind") != "objectMatchesFilter":
            continue
        aimed = condition.get("object") or {}
        if not isinstance(aimed, Mapping) or aimed.get("kind") != "chosenTarget":
            continue
        for branch, other_branch in (("then", "else"), ("else", "then")):
            alone = not any(x.get("kind") == "putCounters" for x in _walk(node.get(other_branch)))
            for x in _walk(node.get(branch)):
                on = x.get("permanent") or {}
                if x.get("kind") == "putCounters" and on.get("kind") == "chosenTarget" and \
                        str(on.get("id")) == str(aimed.get("id")):
                    out[id(x)] = (condition.get("where"), branch == "then", alone)
    return out


def _condition_guards(condition: Any, side: str) -> tuple[list[Guard], list[Guard]] | None:
    """Guards for a condition holding and for it not holding: a count of events this turn the
    net keeps (`_events_this_turn`), or morbid ("a creature died this turn", any player's:
    `creaturesDied`); None for a condition it does not read."""
    from .graph import other

    if not isinstance(condition, Mapping):
        return None
    check = _events_this_turn(condition, side)
    if check is not None:
        place, least = check
        return [Guard(place, ">=", const(least))], [Guard(place, "<=", const(least - 1))]
    left, right = condition.get("left") or {}, condition.get("right") or {}
    if condition.get("kind") == "compare" and condition.get("operator") in {">=", ">"} and \
            left.get("kind") == "countEventsThisTurn" and left.get("event") == "permanentDied" and \
            not left.get("player") and right.get("kind") == "integer" and \
            (left.get("where") or {}).get("kind") == "cardTypeContains" and \
            (left.get("where") or {}).get("value") == "Creature":
        least = _number(right.get("value")) + (1 if condition.get("operator") == ">" else 0)
        theirs = ((-1.0, f"creaturesDied:{other(side)}", False),)
        return [Guard(f"creaturesDied:{side}", ">=", Lin(least, theirs, floor=-BIG_GUARD))], \
            [Guard(f"creaturesDied:{side}", "<=", Lin(least - 1, theirs, floor=-BIG_GUARD))]
    return None


class CountersBuilder(ManaBuilder):
    """Counters, sacrifices and discards."""

    def kicker_sacrifices(self, t: Transition, side: str, name: str,
                          kicker: tuple[str, bool, Any] | None) -> list[Transition]:
        """A cast whose kicker sacrifices a permanent (CR 702.33a, 601.2h): one variant per
        permanent of its caster's the kicker's filter accepts (a creature dies, its death triggers
        fire, `zone_change_signals`); none there, no kicked cast. Any other cast as it is."""
        if kicker is None or not kicker[1]:
            return [t]
        where = kicker[2]
        out = self.own_sacrifices(t, side, name, where, False, counted=False) \
            if _creatures_may_match(where) else []
        out += self.own_card_sacrifices(t, side, name, where, False)
        for variant in out:
            variant.provenance = {**variant.provenance, "kicked": True}
        return out

    def proliferates(self) -> None:
        """A proliferate request resolves at once: one more poison counter on each opponent who
        has one, one more +1/+1 counter on each of its controller's creature kinds that have one,
        one more -1/-1 counter on each of the opponent's that have one, and one more counter of
        each kind a cost of its controller's removes (`spent_counters`) on each of their
        permanents' counter places that have one. A creature of the opponent's that came back with a
        -1/-1 counter (`counted_kind` below 0: every copy has one) gets one more too. A deliberate
        under-approximation: the player chooses any subset (CR 701.27a); this is the subset that
        helps them, never a counter that hurts them, so a proof that uses it holds. For me, one more
        -1/-1 counter on a creature of mine that came back with one is a choice, and so is one more
        +1/+1 counter on mine (`proliferate_choices`)."""
        from .graph import other

        self.proliferate_choices()
        for side in self.net.players:
            request = f"prolif:{side}"
            if request not in self.net.places:
                continue
            foe = other(side)

            def one(place: str) -> Expr:
                return Least(const(1), tokens(place))

            outputs: list[tuple[str, Expr]] = [(f"poison:{foe}", one(f"poison:{foe}"))]
            for (q, kind) in sorted(self.net.kinds):
                plus, minus = f"ctr:{q}:{kind}", f"mctr:{q}:{kind}"
                if q == side and plus in self.net.places:
                    outputs += [(plus, one(plus)), (f"boost:{q}:{kind}", one(plus)), (f"tough:{q}:{kind}", one(plus))]
                if q == foe and minus in self.net.places:
                    down = Lin(0.0, ((-1.0, minus, False),), floor=-1.0)  # -1 while it has one
                    outputs += [(minus, one(minus)), (f"boost:{q}:{kind}", down), (f"tough:{q}:{kind}", down)]
            for kind in self._returned_shrunk(foe):
                there = Lin(0.0, tuple((-1.0, f"{z}:{foe}:{kind}", False) for z in BATTLEFIELD_ZONES), floor=-1.0)
                more = Least(const(1), Lin(0.0, tuple((1.0, f"{z}:{foe}:{kind}", False) for z in BATTLEFIELD_ZONES)))
                outputs += self._one_more_minus(foe, kind, more, there)
            outputs += [(place, one(place)) for place in sorted(self.spent_counters)
                        if place.startswith(f"pctr:{side}:")]
            self.net.add(Transition(f"proliferate:{side}", "trigger", side, None, f"{side} proliferates",
                                    inputs=[(request, const(1))], outputs=outputs, urgent=True,
                                    provenance={"path": "proliferate"}))
            if f"{request}:spare" in self.net.places:
                own = {f"{zone}:{side}:{kind}" for (q, kind) in self.net.kinds if q == side for zone in ("ctr", "boost", "tough")}
                self.net.add(Transition(
                    f"proliferate:{side}:spare", "trigger", side, None, f"{side} proliferates, not on their grown creatures",
                    inputs=[(f"{request}:spare", const(1))], outputs=[arc for arc in outputs if arc[0] not in own], urgent=True,
                    provenance={"path": "proliferate"}))

    def _returned_shrunk(self, side: str) -> list[str]:
        """The kinds of `side`'s creatures with a -1/-1 counter in their body: every copy has one. A
        kind of an effect's own -1/-1 counters (`mctr:`) is not one: which copies have them is not kept."""
        return sorted(k for (q, k), info in self.net.kinds.items() if q == side and k not in UNKNOWN_KINDS
                      and (info.get("counted") or 0) < 0)

    def _one_more_minus(self, side: str, kind: str, count: Expr, down: Expr) -> list[tuple[str, Expr]]:
        """The arcs of one more -1/-1 counter on a kind that has one in its body: it may leave it no
        toughness (`shrunk`), and leaves with it (`minus_leaves`)."""
        self.shrunk.add((side, kind))
        self.net.place(f"mctr:{side}:{kind}", "rule", side)
        return [(f"mctr:{side}:{kind}", count), (f"boost:{side}:{kind}", down), (f"tough:{side}:{kind}", down)]

    def proliferate_choices(self) -> None:
        """What a plan of mine may want of a proliferate beyond what helps me at once (CR 701.27a: I
        choose any permanents), as twins of each move of mine that proliferates:

        - one more -1/-1 counter on my creatures that came back with one (persist), a twin per set of
          such kinds there (each alone past `SHRINK_SETS` kinds), named in `proliferatesOn`: it can kill
          them, and their death set something off or let them return anew. The counters come with the
          move, as a proliferate resolves at once;
        - no more +1/+1 counters on my creatures (`proliferateSpares`, the request `prolif:me:spare`),
          so that they still die to what follows: all of them or none."""
        request = "prolif:me"
        if request not in self.net.places:
            return
        kinds = self._returned_shrunk("me")
        most = len(kinds) if len(kinds) <= SHRINK_SETS else 1
        sets = [c for n in range(most + 1) for c in combinations(kinds, n)]
        grown = [f"ctr:me:{k}" for (q, k) in sorted(self.net.kinds) if q == "me" and f"ctr:me:{k}" in self.net.places]
        spare = self.net.place(f"{request}:spare", "event", "me") if grown else None
        for t in list(self.net.transitions.values()):
            if t.side != "me" or not any(p == request for p, _ in t.outputs):
                continue
            for chosen, spared in product(sets, (False, True) if spare else (False,)):
                if not chosen and not spared:
                    continue  # the move itself
                present = [self._some([f"{z}:me:{kind}" for z in BATTLEFIELD_ZONES]) for kind in chosen]
                told = [f"on {' and '.join(chosen)}"] if chosen else []
                provenance = {**t.provenance, **({"proliferatesOn": list(chosen)} if chosen else {})}
                outputs = list(t.outputs)
                if spared:
                    present.append(self._some(grown))
                    told.append("not on my grown creatures")
                    provenance["proliferateSpares"] = True
                    outputs = [(spare if p == request else p, w) for p, w in outputs]
                twin = replace(
                    t, id=f"{t.id}{'~shrink:' + '+'.join(chosen) if chosen else ''}{'~spare' if spared else ''}",
                    label=f"{t.label}, proliferating {', '.join(told)}", inputs=list(t.inputs), reads=list(t.reads),
                    guards=[*t.guards, *present], resets=list(t.resets), transfers=list(t.transfers),
                    outputs=[*outputs, *(arc for kind in chosen
                                         for arc in self._one_more_minus("me", kind, const(1), carried_const(-1.0)))],
                    provenance=provenance)
                self.net.add(twin)
                if t.id in self.target_bases:
                    self.target_bases[twin.id] = self.target_bases[t.id]

    @staticmethod
    def _some(places: Sequence[str]) -> Guard:
        """At least one token over `places`."""
        first, *others = places
        return Guard(first, ">=", Lin(1.0, tuple((-1.0, p, False) for p in others), floor=-BIG_GUARD))

    def minus_leaves(self) -> None:
        """The -1/-1 counters put on a kind that has one in its body leave with its last creature: one
        that comes back later is a new object (CR 400.7) without them. Run once every kind and block
        pair exists, before a trigger can return one."""
        for side in self.net.players:
            for kind in self._returned_shrunk(side):
                minus = f"mctr:{side}:{kind}"
                if minus not in self.net.places:
                    continue
                first, *others = in_play_places(self.net, side, kind)
                gone = Guard(first, "<=", Lin(0.0, tuple((-1.0, p, False) for p in others), floor=-BIG_GUARD))
                self.net.add(Transition(
                    f"{minus}:leaves", "clear", side, self.net.kinds[(side, kind)].get("card"),
                    f"the -1/-1 counters on {kind} leave with it", urgent=True, priority=2,
                    guards=[Guard(minus, ">=", const(1e-9)), gone], inputs=[(minus, tokens(minus))],
                    outputs=[(f"{zone}:{side}:{kind}", tokens(minus)) for zone in ("boost", "tough")]))

    def counter_variants(self, base: Transition, side: str, rule: Mapping[str, Any]) -> list[Transition]:
        """Counters put by the effects (`_counter_variants_of`); counters put in the branches of a
        `conditional` ("put a +1/+1 counter; if a creature died this turn, three instead") come
        from the branch that applies, not both: a case where its condition holds (guarded) with
        the `then` counters, and one where it does not with the `else` counters. A condition the
        net cannot read leaves both cases open, one of them to be chosen."""
        from .cast_profile import _walk

        # counters in both branches: one or the other ("... instead"); counters in one branch only
        # (an empty `else`) keep the move as it was
        conditionals = [e for e in _walk(rule.get("effects")) if e.get("kind") == "conditional" and
                        all(any(isinstance(x, Mapping) and x.get("kind") == "putCounters" for x in _walk(e.get(branch)))
                            for branch in ("then", "else"))]
        if not conditionals:
            return self._counter_variants_of(base, side, rule, set())
        out: list[Transition] = []
        for choice in product(("then", "else"), repeat=len(conditionals)):
            guards: list[Guard] = []
            skip: set[int] = set()
            outputs = list(base.outputs)
            for branch, conditional in zip(choice, conditionals, strict=True):
                read = _condition_guards(conditional.get("condition"), side)
                if read is None:
                    self.net.unclassified[f"conditionalCounters:{(conditional.get('condition') or {}).get('kind')}"] += 1
                else:
                    guards += read[0] if branch == "then" else read[1]
                dropped = [x for x in _walk(conditional.get("else" if branch == "then" else "then"))
                           if x.get("kind") == "putCounters"]
                skip |= {id(x) for x in dropped}
                for x in dropped:  # the side's counter count the walker gave the branch left out
                    k = _number((x.get("count") or {}).get("value"))
                    arc = next((a for a in outputs if a[0].startswith("counters:") and a[1].constant() == k), None)
                    if arc is not None:
                        outputs.remove(arc)
            case = replace(base, id=f"{base.id}:{'.'.join(choice)}", guards=[*base.guards, *guards], outputs=outputs)
            out += self._counter_variants_of(case, side, rule, skip)
        return out

    def _counter_variants_of(self, base: Transition, side: str, rule: Mapping[str, Any],
                             skip: set[int]) -> list[Transition]:
        """+1/+1 or -1/-1 counters put on a target creature, or on a creature chosen as the
        effect resolves (`choosePermanents`, at any depth of the effects): one variant per creature
        kind the filter accepts (either side unless the filter names a controller), whose lasting
        `boost` and `tough` change by the count, in place of the side's counter count. A choice
        of the creature with the least (or most) toughness or power (bolster) is guarded: no
        creature of another kind beats the chosen one on the battlefield.

        Counters on a target keep its decision (`countersTarget`, with the side and the count):
        another effect on the same target (a fight) takes the same creature. Counters under a
        condition on that target ("if it is legendary", `_target_conditions`) go only on the
        kinds that meet it; a variant without them (`uncountered`: the kinds that got them) is
        the target that does not."""
        from .cast_profile import _walk
        from .graph import other

        decisions = {str(d.get("id")): d for d in ((rule.get("declaration") or {}).get("decisions") or [])
                     if isinstance(d, Mapping)}
        chosen = {str(e.get("id")): e for e in _walk(rule.get("effects")) if e.get("kind") == "choosePermanents"}
        conditions = _target_conditions(rule.get("effects"))
        out = [base]
        for effect in _walk(rule.get("effects")):
            if effect.get("kind") != "putCounters" or effect.get("counter") not in {"+1/+1", "-1/-1"} or \
                    id(effect) in skip:
                continue
            target = effect.get("permanent") or {}
            count = (effect.get("count") or {})
            sign = 1 if effect.get("counter") == "+1/+1" else -1
            if target.get("kind") == "eachPermanent" and count.get("kind") == "integer":
                n = _number(count.get("value"))
                out = [replace(each, id=f"{each.id}{suffix}", guards=[*each.guards, *guards])
                       for t in out for suffix, extra, guards in self._plus_cases([side, other(side)])
                       for each in [self._each_counters(t, side, target, sign * n, {q: sign * k for q, k in extra.items()})]]
                continue
            decision = decisions.get(str(target.get("id"))) if target.get("kind") == "chosenTarget" else \
                chosen.get(str(target.get("decisionId"))) if target.get("kind") == "decisionResult" else None
            if decision is None or count.get("kind") != "integer":
                continue
            amount = _number(count.get("value")) * sign
            candidates = decision.get("candidates") or {}
            sides = [side] if candidates.get("controller") else [side, other(side)]
            aimed = str(target.get("id")) if target.get("kind") == "chosenTarget" else None
            condition = conditions.get(id(effect)) if aimed is not None else None
            variants = []
            for t in out:
                counted = [arc for arc in t.outputs if arc[0].startswith("counters:")]
                kept = [arc for arc in t.outputs if arc not in counted[:1]]
                if aimed is not None and t.provenance.get("gainedCounters") == aimed:
                    # on the creature the move gains control of, which has them already
                    variants.append(replace(t, inputs=list(t.inputs), outputs=kept))
                    continue
                countered: set[str] = set()
                for suffix, extra, plus in self._plus_cases(sides):
                    variants += self._counters_on_kinds(t, kept, sides, suffix, extra, plus, candidates, amount,
                                                        aimed, condition, countered)
                if condition is not None and condition[2]:
                    # the target does not meet the condition: no counters, on any other kind
                    variants.append(replace(t, id=f"{t.id}#unmet", outputs=kept, provenance={
                        **t.provenance, "countersTarget": aimed, "uncountered": sorted(countered)}))
            out = variants or out
        # a regeneration shield on the same move's target (they share the target's variants)
        return [variant for t in out for variant in self.shield_variants(t, side, rule)]

    def _counters_on_kinds(self, t: Transition, kept: list[tuple[str, Expr]], sides: list[str], suffix: str,
                           extra: Mapping[str, float], plus: list[Guard], candidates: Mapping[str, Any],
                           amount: float, aimed: str | None, condition: tuple[Any, bool, bool] | None,
                           countered: set[str]) -> list[Transition]:
        """`_counter_variants_of`'s variants of `t` for one bonus case: one per kind and zone of
        the creatures that may take the counters (`countered` gets each kind, `side:kind`)."""
        where = candidates.get("where")
        variants = []
        for (q, kind), info in sorted(self.net.kinds.items()):
            if q not in sides or kind in UNKNOWN_KINDS:
                continue
            definition = self.definitions.get(q, {}).get(str(info.get("card")))
            if where and definition is not None and not self.kind_accepts(definition, info, where):
                continue
            if condition is not None and self.kind_accepts(definition, info, condition[0]) != condition[1]:
                continue  # the condition on the target ("if it is legendary") does not hold for it
            if candidates.get("excludeSource") and info.get("card") == t.card:
                continue
            extreme = self._extremum_guards(q, kind, candidates)
            if any(extra.get(s) for s in extra if s != q):
                continue  # a bonus case of the other side: the same as its own case 0
            placed = amount + (1 if amount > 0 else -1) * extra.get(q, 0.0)
            if placed < 0:
                self.shrunk.add((q, kind))  # -1/-1 counters may leave it no toughness
            countered.add(f"{q}:{kind}")
            bound = {} if aimed is None else {"countersTarget": aimed, "countersSide": q, "countersPlaced": placed}
            for zone in IDLE_ZONES:
                variants.append(Transition(
                    f"{t.id}#{q}:{kind}{'' if zone == 'bf' else '@' + zone}{suffix}", t.kind, t.side, t.card,
                    f"{t.label}, counters on {kind}",
                    inputs=list(t.inputs), reads=[*t.reads, (f"{zone}:{q}:{kind}", const(1))],
                    guards=[*t.guards, *extreme, *[g for g in plus if g.place == f"ctrPlus:{q}"]],
                    generic=t.generic, max_fires=t.max_fires,
                    outputs=[*kept, (f"boost:{q}:{kind}", carried_const(placed)),
                             (f"tough:{q}:{kind}", carried_const(placed)),
                             *([(self.net.place(f"ctr:{q}:{kind}", "rule", q), const(placed))]
                               if placed > 0 else
                               [(self.net.place(f"mctr:{q}:{kind}", "rule", q), const(-placed))])],
                    provenance={**t.provenance, "counters": kind, **bound},
                ))
        return variants

    def shield_variants(self, base: Transition, side: str, rule: Mapping[str, Any]) -> list[Transition]:
        """A regeneration shield on a target creature (`installRegenerationShield`, CR 701.15):
        one variant per creature kind the filter accepts, in any battlefield zone, that adds a
        shield to the kind (`shield:{side}:{kind}`, gone at cleanup). The next destruction of a
        creature of that kind uses it up instead (`regenerations`)."""
        from .cast_profile import _walk
        from .graph import other

        decisions = {str(d.get("id")): d for d in ((rule.get("declaration") or {}).get("decisions") or [])
                     if isinstance(d, Mapping)}
        out = [base]
        for effect in _walk(rule.get("effects")):
            if effect.get("kind") != "installRegenerationShield":
                continue
            target = effect.get("object") or {}
            decision = decisions.get(str(target.get("id"))) if target.get("kind") == "chosenTarget" else None
            if decision is None:
                self.net.unclassified[f"regeneration:{target.get('kind')}"] += 1
                continue
            candidates = decision.get("candidates") or {}
            where = candidates.get("where")
            sides = [side] if candidates.get("controller") else [side, other(side)]
            variants = []
            for t in out:
                for (q, kind), info in sorted(self.net.kinds.items()):
                    definition = self.definitions.get(q, {}).get(str(info.get("card")))
                    if q not in sides or kind in UNKNOWN_KINDS or \
                            (where and definition is not None and not self.kind_accepts(definition, info, where)):
                        continue
                    shield = self.net.place(f"shield:{q}:{kind}", "rule", q, conserved=False)
                    for zone in BATTLEFIELD_ZONES:
                        variants.append(replace(
                            t, id=f"{t.id}#shield:{q}:{kind}{'' if zone == 'bf' else '@' + zone}",
                            label=f"{t.label}, regenerating {kind}", inputs=list(t.inputs),
                            reads=[*t.reads, (f"{zone}:{q}:{kind}", const(1))], guards=list(t.guards),
                            outputs=[*t.outputs, (shield, const(1))],
                            provenance={**t.provenance, "shield": kind}))
            out = variants or out
        return out

    def _each_counters(self, t: Transition, side: str, target: Mapping[str, Any], amount: float,
                       extra: Mapping[str, float] | None = None) -> Transition:
        """Counters put on each creature a filter accepts (CR 122.1): each creature kind of the
        players named gets them on its lasting `boost` and `tough`, as the creatures there now
        are the ones affected (none for a kind with no creature on the battlefield), in place of
        the side's counter count."""
        from .graph import other

        player = (target.get("player") or {}).get("kind")
        sides = [side] if player in {"controllerOf", "you"} else [other(side)] if player in {"opponentsOf", "opponent"} \
            else [side, other(side)]
        counted = [arc for arc in t.outputs if arc[0].startswith("counters:")]
        outputs = [arc for arc in t.outputs if arc not in counted[:1]]
        for (q, kind), info in sorted(self.net.kinds.items()):
            definition = self.definitions.get(q, {}).get(str(info.get("card") or kind))
            if q not in sides or kind in UNKNOWN_KINDS or (target.get("where") and definition is not None
                                                           and not self._matches(definition, target["where"])):
                continue
            # amount while the kind is on the battlefield, else 0: max(amount, amount * creatures)
            # for a malus, min(amount, amount * creatures) for a bonus
            placed = amount + (extra or {}).get(q, 0.0)  # a replacement's "plus N" (`_plus_cases`)
            if placed < 0:
                self.shrunk.add((q, kind))  # a malus that lasts: it may leave the kind no toughness
            terms = tuple((placed, f"{zone}:{q}:{kind}", False) for zone in BATTLEFIELD_ZONES)
            there: Expr = Lin(0.0, terms, placed) if placed < 0 else Least(const(placed), Lin(0.0, terms))
            outputs += [(f"boost:{q}:{kind}", there), (f"tough:{q}:{kind}", there)]
        return replace(t, inputs=list(t.inputs), reads=list(t.reads), guards=list(t.guards), outputs=outputs)

    def _extremum_guards(self, side: str, kind: str, candidates: Mapping[str, Any]) -> list[Guard]:
        """For a choice of the creature with the least (or most) toughness or power: no creature
        of another kind on the battlefield beats `kind` (a tie leaves the choice open). Each guard
        bounds a place of the other kind by BIG when it does not beat `kind`, by 0 when it does."""
        extremum = candidates.get("extremum") or {}
        measure = {"toughness": toughness_of, "power": power_of}.get(str(extremum.get("property")))
        if not extremum:
            return []
        if measure is None or extremum.get("direction") not in {"least", "most"}:
            self.net.unclassified[f"extremum:{extremum.get('property')}"] += 1
            return []
        big = 1e6
        mine = measure(side, kind, self.net.kinds[(side, kind)])
        guards = []
        for (q, other_kind), info in sorted(self.net.kinds.items()):
            if q != side or other_kind == kind:
                continue
            theirs = measure(side, other_kind, info)
            # least: theirs - mine + 1 > 0 when it does not beat mine; most: mine - theirs + 1
            high, low = (theirs, mine) if extremum["direction"] == "least" else (mine, theirs)
            margin = Lin(big * (high.const - low.const + 1),
                         (*((big * c, p, h) for c, p, h in high.terms), *((-big * c, p, h) for c, p, h in low.terms)),
                         floor=0.0)
            guards += [Guard(f"{zone}:{side}:{other_kind}", "<=", Least(const(big), margin))
                       for zone in BATTLEFIELD_ZONES]
        return guards

    def discard_variants(self, base: Transition, side: str, rule: Mapping[str, Any]) -> list[Transition]:
        """A cost that discards a card the controller chooses from their hand: one activation per
        card of mine the choice's filter accepts, which goes from my hand to my graveyard by name
        (the count arcs come from `costs`)."""
        decisions = {str(d.get("id")): d for d in ((rule.get("declaration") or {}).get("decisions") or [])
                     if isinstance(d, Mapping)}
        out = [base]
        for cost in rule.get("costs") or []:
            if not isinstance(cost, Mapping) or cost.get("kind") != "discardCard":
                continue
            chosen = cost.get("card") or {}
            decision = decisions.get(str(chosen.get("id"))) if chosen.get("kind") == "chosenObject" else None
            if decision is None or str(rule.get("activationZone") or "battlefield") == "hand":
                continue
            where = (decision.get("candidates") or {}).get("where")
            variants = []
            for t in out:
                for card, definition in sorted(self.definitions.get(side, {}).items()):
                    if where and not self._matches(definition, where):
                        continue
                    outputs = [*t.outputs, (f"gy:{side}:{card}", const(1))]
                    variants.append(Transition(
                        f"{t.id}-{card}", t.kind, t.side, t.card, f"{t.label}, discarding {card}",
                        inputs=[*t.inputs, (f"hand:{side}:{card}", const(1))], reads=list(t.reads),
                        guards=list(t.guards), outputs=outputs, generic=t.generic, max_fires=t.max_fires,
                        provenance={**t.provenance, "discards": card},
                    ))
            out = variants or out
        return out

    def sacrifice_variants(self, base: Transition, side: str, name: str, rule: Mapping[str, Any]) -> list[Transition]:
        """A cost that sacrifices another permanent the controller chooses: one activation per
        creature kind of mine the choice's filter accepts (it leaves the battlefield and dies)."""
        decisions = {str(d.get("id")): d for d in ((rule.get("declaration") or {}).get("decisions") or [])
                     if isinstance(d, Mapping)}
        out = [base]
        for cost in rule.get("costs") or []:
            if not isinstance(cost, Mapping) or cost.get("kind") != "sacrificePermanent":
                continue
            chosen = cost.get("permanent") or {}
            # one of the objects a choice of several picks ("sacrifice two other creatures":
            # `decision:0`, `decision:1`)
            decision = decisions.get(str(chosen.get("id"))) or decisions.get(str(chosen.get("id")).rsplit(":", 1)[0]) \
                if chosen.get("kind") == "chosenObject" else None
            if decision is None:
                continue
            candidates = decision.get("candidates") or {}
            where = candidates.get("where")
            from .walker import _types_in

            if "Creature" not in _types_in(where) and not any(
                    q == side and self._matches(self.definitions.get(q, {}).get(str(info.get("card"))) or {}, where)
                    for (q, _), info in self.net.kinds.items() if info.get("card")):
                # no creature of mine fits: a noncreature permanent of mine ("sacrifice an artifact")
                variants = [v for t in out for v in self.own_card_sacrifices(
                    t, side, name, where, bool(candidates.get("excludeSource")))]
                if not variants:
                    self.net.unclassified["cost:sacrificeAnother:notCreature"] += 1
                    continue
                out = variants
                continue
            out = [v for t in out for v in self.own_sacrifices(t, side, name, where, bool(candidates.get("excludeSource")))]
        # two sacrifices of the same choice: A then B is B then A
        seen: set[tuple[Any, ...]] = set()
        unique = []
        for t in out:
            if (key := _move_key(t)) not in seen:
                seen.add(key)
                unique.append(t)
        return unique

    def each_target_player(self, t: Transition, side: str, name: str, rule: Mapping[str, Any]) -> list[Transition]:
        """"Target players each lose N life and sacrifice a creature" (`forEachPlayer` over the
        chosen target players, its effects performed by each): one move aimed at the opponent and
        one at both players (aiming at its controller alone is left out). Each player aimed at
        loses the life and sacrifices a creature: the controller one of its choice (a variant per
        kind; none when it has none); the opponent one of theirs, a pending `edict:` the
        opponent's urgent moves settle (`edicts`). The walker reads those effects as the
        controller's: their arcs are replaced."""
        from .cast_profile import _walk
        from .graph import other

        loss, sacrifices, where = 0.0, 0, None
        for each in rule.get("effects") or []:
            if not isinstance(each, Mapping) or each.get("kind") != "forEachPlayer" or \
                    (each.get("players") or {}).get("kind") != "chosenTargets":
                continue
            for node in _walk(each.get("effects")):
                performer = node.get("performer") or {}
                if performer.get("kind") != "boundValue" or performer.get("id") != each.get("bind"):
                    continue
                if node.get("kind") == "loseLife" and (amount := self.quantity(node.get("amount"), side).constant()):
                    loss += amount
                elif node.get("kind") == "sacrificePermanents":
                    sacrifices += int(_number((node.get("count") or {}).get("value")) or 1)
                    where = node.get("where")
        if not loss and not sacrifices:
            return [t]
        base = list(t.outputs)
        if loss:
            arc = next((a for a in base if a[0] == f"lifeLost:{side}" and a[1].constant() == loss), None)
            if arc is not None:
                base.remove(arc)
        # the walker's count of the controller's sacrifice: the controller's own sacrifice takes
        # it in its place (`own_sacrifices`), a move that does not aim at the controller drops it
        unaimed = list(t.inputs)
        for _ in range(sacrifices):
            arc = next((a for a in unaimed if a[0] in {f"creatures:{side}", f"perms:{side}"}), None)
            if arc is not None:
                unaimed.remove(arc)
        out: list[Transition] = []
        foe = other(side)
        for aimed in ((foe,), (side, foe)):
            tag = "each" if len(aimed) == 2 else "opponent"
            inputs = list(t.inputs) if side in aimed else unaimed
            owed = [(f"edict:{foe}", const(sacrifices))] if sacrifices else []
            case = replace(t, id=f"{t.id}@{tag}", label=f"{t.label}, aimed at {tag}", inputs=list(inputs),
                           outputs=[*base, *[(f"lifeLost:{q}", const(loss)) for q in aimed if loss], *owed],
                           provenance={**t.provenance, "targetPlayers": list(aimed)})
            if sacrifices:
                self.edict_filters[foe] = where
            if side not in aimed or not sacrifices:
                out.append(case)
                continue
            kinds = self.own_sacrifices(case, side, name, where, False)
            out += [replace(k, id=f"{case.id}~{side}:{k.id[len(case.id) + 1:]}") for k in kinds]
            # the controller has no creature: it sacrifices none
            out.append(replace(case, id=f"{case.id}~{side}:none",
                               guards=[*case.guards, Guard(f"creatures:{side}", "<=", const(0))]))
        return out

    def target_player_edict(self, t: Transition, side: str, name: str,
                            rules: Sequence[Mapping[str, Any]]) -> list[Transition]:
        """"Target player sacrifices a creature" (CR 701.21a: the player chosen picks one of
        theirs, `_target_player_edict`): aimed at the opponent, a pending `edict:` their urgent
        moves settle (`edicts`); aimed at its controller, when the target may be either player,
        a variant per creature kind of theirs it may sacrifice, and one when it has none."""
        from .graph import other

        found = next((e for e in (_target_player_edict(rule) for rule in rules) if e is not None), None)
        if found is None:
            return [t]
        where, count, either = found
        foe = other(side)
        self.edict_filters[foe] = where
        out = [replace(t, id=f"{t.id}>opponent", label=f"{t.label}, aimed at the opponent",
                       inputs=list(t.inputs), outputs=[*t.outputs, (f"edict:{foe}", const(count))],
                       provenance={**t.provenance, "targetPlayer": "opponent"})]
        if not either:
            return out
        mine = replace(t, id=f"{t.id}>me", label=f"{t.label}, aimed at its controller", inputs=list(t.inputs),
                       outputs=list(t.outputs), provenance={**t.provenance, "targetPlayer": "me"})
        out += self.own_sacrifices(mine, side, name, where, False)
        out.append(replace(mine, id=f"{mine.id}:none", guards=[*mine.guards, Guard(f"creatures:{side}", "<=", const(0))]))
        return out

    def edicts(self) -> None:
        """A creature a player owes to an opponent's "each target player sacrifices a creature"
        (`edict:side`): the player sacrifices it at once, their choice. Mine is read as my weakest
        kind first (the order of the urgent moves). The opponent's is theirs to make: their
        sacrifices are not urgent, each one an answer the search must cover (`AndOrSearch`
        branches over them before anything else). One with no creature owes nothing."""
        for side, where in sorted(self.edict_filters.items()):
            owed = f"edict:{side}"
            self.net.place(owed, "rule", side)
            kinds = sorted(((info.get("power") or 0.0, kind, info) for (q, kind), info in self.net.kinds.items()
                            if q == side), key=lambda item: (item[0], item[1]))
            for _, kind, info in kinds:
                definition = self.definitions.get(side, {}).get(str(info.get("card")))
                if where and definition is not None and not self.kind_accepts(definition, info, where):
                    continue
                for zone in (*IDLE_ZONES, "atk"):
                    self.net.add(Transition(
                        f"{owed}:{kind}{'' if zone == 'bf' else '@' + zone}", "sacrifice", side, kind,
                        f"{side} sacrifices {kind}", urgent=side != "opponent",
                        inputs=[(owed, const(1)), (f"{zone}:{side}:{kind}", const(1)), *_dies(side)],
                        outputs=list(_to_graveyard(side, info)), provenance={"card": kind, "edict": True}))
            self.net.add(Transition(
                f"{owed}:none", "clear", side, None, f"{side} has no creature to sacrifice", urgent=True,
                guards=[Guard(owed, ">=", const(1)), Guard(f"creatures:{side}", "<=", const(0))],
                inputs=[(owed, tokens(owed))]))

    def own_card_sacrifices(self, t: Transition, side: str, name: str, where: Any,
                            exclude_source: bool) -> list[Transition]:
        """`t` sacrificing one noncreature permanent of its controller's ("sacrifice an artifact"):
        one variant per such card of theirs the filter accepts, untapped or tapped. It leaves the
        battlefield, with the counts of its types, for its owner's graveyard (a token: nowhere,
        CR 111.7); none there, no activation."""
        variants = []
        for card, definition in sorted(self.definitions.get(side, {}).items()):
            if _is_type(definition, "Creature") or _is_type(definition, "Instant") or \
                    _is_type(definition, "Sorcery") or exclude_source and card == name or \
                    where and not self._matches(definition, where):
                continue
            counts = [(f"{count}:{side}", const(1)) for card_type, count in (("Artifact", "artifacts"), ("Land", "lands"))
                      if _is_type(definition, card_type)]
            token = card in self.pieces.get(side, set()) or "Token" in str(definition.get("typeLine") or "")
            for zone in ("bf", "tapped"):
                place = f"{zone}:{side}:{card}"
                if place not in self.net.places:
                    continue
                variants.append(Transition(
                    f"{t.id}~{card}{'' if zone == 'bf' else '@' + zone}", t.kind, t.side, t.card,
                    f"{t.label}, sacrificing {card}",
                    inputs=[*t.inputs, (place, const(1)), *counts], reads=list(t.reads), guards=list(t.guards),
                    outputs=[*t.outputs, *([] if token else [(f"gy:{side}", const(1)), (f"gy:{side}:{card}", const(1))])],
                    generic=t.generic, max_fires=t.max_fires, provenance={**t.provenance, "sacrifices": card}))
        return variants

    def own_sacrifices(self, t: Transition, side: str, name: str, where: Any, exclude_source: bool, *,
                       counted: bool = True) -> list[Transition]:
        """`t` sacrificing one creature of its controller's: one variant per creature kind of
        theirs the filter accepts, in any zone it may be sacrificed from (it leaves the battlefield
        and dies). A
        quantity read on the sacrificed creature (`bound:power`, `bound:toughness`) becomes the
        power or toughness of the kind. "Another creature" (`exclude_source`) may be another copy
        of the source's card, when its controller may have one: a {T} cost already takes the
        source's own token, any other cost waits for one copy more than it sacrifices."""
        # the sacrifice's own count arc (the walker's `consumes`) is the sacrificed creature's
        # (`counted`: a cost the walker reads; a kicker's is not)
        own = next((arc for arc in t.inputs if arc[0] in {f"creatures:{side}", f"perms:{side}"}), None) \
            if counted else None
        base_inputs = [arc for arc in t.inputs if arc is not own]
        stays = any(place == f"bf:{side}:{name}" for place, _ in t.reads)  # no {T}: its source is only read
        twins = int(t.provenance.get("sacrificesTwin", 0))
        variants = []
        for (q, kind), info in sorted(self.net.kinds.items()):
            if q != side or kind in UNKNOWN_KINDS:
                continue
            twin = exclude_source and info.get("card") == name
            if twin and not self._several(q, kind, info):
                continue
            second = [self._copies_there(q, name, twins + 2)] if twin and stays else []
            definition = self.definitions.get(q, {}).get(str(info.get("card")))
            if where and definition is not None and not self.kind_accepts(definition, info, where):
                continue
            stats = {"bound:power": power_of(q, kind, info), "bound:toughness": toughness_of(q, kind, info)}
            for zone in SACRIFICE_ZONES:
                variants.append(Transition(
                    f"{t.id}~{kind}{'' if zone == 'bf' else '@' + zone}", t.kind, t.side, t.card,
                    f"{t.label}, sacrificing {kind}",
                    inputs=[*_bind_arcs(base_inputs, stats), (f"{zone}:{q}:{kind}", const(1)), *_dies(q)],
                    reads=list(t.reads), guards=[*t.guards, *second],
                    outputs=[*_bind_arcs(t.outputs, stats), *_to_graveyard(q, info)],
                    generic=t.generic, max_fires=t.max_fires,
                    provenance={**t.provenance, "sacrifices": kind,
                                "sacrificed": [*t.provenance.get("sacrificed", []), kind],
                                **({"sacrificesTwin": twins + 1} if twin else {})},
                ))
        return variants

    def _copies_there(self, side: str, card: str, n: int) -> Guard:
        """`n` copies of `card` are on the battlefield, on any of its kinds."""
        guard = Guard(f"bf:{side}:{card}", ">=", self._presence_rhs(side, card, n))
        self._presence_guards.append((guard, side, card, n))
        return guard

    def untap_variants(self, base: Transition, side: str, rule: Mapping[str, Any]) -> list[Transition]:
        """An ability that untaps a target permanent: one activation per tapped land or creature
        kind of its controller the target's filter accepts, which is ready again."""
        decisions = {str(d.get("id")): d for d in ((rule.get("declaration") or {}).get("decisions") or [])
                     if isinstance(d, Mapping)}
        out: list[Transition] = []
        for effect in rule.get("effects") or []:
            if not isinstance(effect, Mapping) or effect.get("kind") != "untapPermanent":
                continue
            target = effect.get("permanent") or {}
            where = ((decisions.get(str(target.get("id"))) or {}).get("candidates") or {}).get("where")
            names = {str(info.get("card")): kind for (q, kind), info in self.net.kinds.items() if q == side}
            for card, definition in sorted(self.definitions.get(side, {}).items()):
                if not (_is_type(definition, "Land") or card in names) or (where and not self._matches(definition, where)):
                    continue
                kind = names.get(card, card)
                out.append(Transition(
                    f"{base.id}^{kind}", base.kind, base.side, base.card, f"{base.label}, untapping {kind}",
                    inputs=[*base.inputs, (f"tapped:{side}:{kind}", const(1))], reads=list(base.reads),
                    guards=list(base.guards), outputs=[*base.outputs, (f"bf:{side}:{kind}", const(1))],
                    generic=base.generic, max_fires=base.max_fires, provenance={**base.provenance, "untaps": kind},
                ))
            if not out:
                self.net.unclassified["untap:noTarget"] += 1
        return out or [base]

    def undying_returns(self) -> None:
        """Undying (CR 702.93a): when a creature with undying dies, if it had no +1/+1 counters on
        it, it returns to the battlefield under its owner's control with a +1/+1 counter. It
        returns as `counted_kind` 1, a kind of its own with the counter in its body; a death of a
        kind with counters (`counted`) fires nothing (`zone_change_signals`). Nothing to choose:
        the return is urgent (`forced_triggers`)."""
        for side in self.net.players:
            for card, definition in self.definitions.get(side, {}).items():
                if (side, card) not in self.net.kinds or self.net.kinds[(side, card)].get("counted") or \
                        not any(a.get("kind") == "undying" for a in _keyword_abilities(definition)):
                    continue
                place = self.net.place(f"trig:{side}:{card}:undying", "event", side, "dies without counters")
                self.watchers.append({"place": place, "side": side, "card": card, "self": True, "sides": None,
                                      "where": None, "another": False, "died": True, "bare": "+1/+1"})
                back = counted_kind(self.net, side, card, 1)
                self.net.add(Transition(
                    f"trigger:{side}:{card}:undying", "trigger", side, card, f"{card} returns (undying)",
                    inputs=[(place, const(1)), (f"gy:{side}:{card}", const(1)), (f"gy:{side}", const(1))],
                    outputs=[(f"new:{side}:{back}", const(1)), (f"perms:{side}", const(1)),
                             (f"creatures:{side}", const(1))], urgent=True,
                    provenance={"card": card, "keyword": "undying", "path": "rules.keywordAbility"}))
                self._returns_itself(place, side, card, "undying")

    def persist_returns(self) -> None:
        """Persist (CR 702.79a): when a creature with persist dies, if it had no -1/-1 counters on
        it, it returns to the battlefield under its owner's control with a -1/-1 counter. Like
        undying (`undying_returns`), it returns as `counted_kind` -1, a kind of its own with the
        counter in its body; a death of that kind fires nothing (`zone_change_signals`), nor one
        of a kind holding -1/-1 counters (`mctr:`) put by an effect. A +1/+1 counter put on the
        returned kind cancels its -1/-1 counter (CR 704.5q, `persist_cancels`): the creature is
        of its card's kind again, and persists again. A card with toughness 1 would return as a
        0/0 and die at once: the net does not build its return (a kind's toughness is at least 1)."""
        for side in self.net.players:
            for card, definition in self.definitions.get(side, {}).items():
                if (side, card) not in self.net.kinds or self.net.kinds[(side, card)].get("counted") or \
                        not any(a.get("kind") == "persist" for a in _keyword_abilities(definition)):
                    continue
                if self.net.kinds[(side, card)]["toughness"] <= 1:
                    self.net.unclassified["persist:toughness1"] += 1
                    continue
                place = self.net.place(f"trig:{side}:{card}:persist", "event", side, "dies without -1/-1 counters")
                self.watchers.append({"place": place, "side": side, "card": card, "self": True, "sides": None,
                                      "where": None, "another": False, "died": True, "bare": "-1/-1"})
                back = counted_kind(self.net, side, card, -1)
                self.net.add(Transition(
                    f"trigger:{side}:{card}:persist", "trigger", side, card, f"{card} returns (persist)",
                    inputs=[(place, const(1)), (f"gy:{side}:{card}", const(1)), (f"gy:{side}", const(1))],
                    outputs=[(f"new:{side}:{back}", const(1)), (f"perms:{side}", const(1)),
                             (f"creatures:{side}", const(1))], urgent=True,
                    provenance={"card": card, "keyword": "persist", "path": "rules.keywordAbility"}))
                self._returns_itself(place, side, card, "persist")
                self.persist_cancels(side, back)
                for q, kind in [key for key, info in self.net.kinds.items() if key[0] != side
                                and key[1].startswith("stolen:") and info.get("card") == card]:
                    self.persist_cancels(q, kind)  # one the other player borrowed

    def _returns_itself(self, place: str, side: str, card: str, keyword: str) -> None:
        """The undying or persist trigger waiting on `place` returns the very card that died
        (`event_objects_kept`): it does nothing once that card left the graveyard (CR 400.7), nor
        for a token, which never came there."""
        zone = f"gy:{side}:{card}"
        self.event_objects[place] = (side, zone)
        self.net.add(Transition(
            f"trigger:{side}:{card}:{keyword}:gone", "trigger", side, card, f"{card} is gone ({keyword})", urgent=True,
            inputs=[(place, const(1))], guards=[Guard(zone, "<=", const(0))],
            provenance={"card": card, "keyword": keyword, "path": "rules.keywordAbility", "declined": True}))

    def persist_cancels(self, side: str, kind: str) -> None:
        """A +1/+1 counter on a creature of a kind with a -1/-1 counter in its body (`counted_kind`
        -1) and a -1/-1 counter cancel (CR 704.5q, a state-based action): the creature moves to
        the kind it was counted from, the +1/+1 counter (`ctr:`) and the bonus it gave (`boost`,
        `tough`) gone with the -1/-1 counter. One creature per firing, in each zone it may be in."""
        info = self.net.kinds[(side, kind)]
        base = str(info.get("uncounted") or "")
        if (side, base) not in self.net.kinds or (info.get("counted") or 0) >= 0:
            return
        plus = self.net.place(f"ctr:{side}:{kind}", "rule", side)
        for zone in IDLE_ZONES:  # in combat, once it leaves it (a block pair holds its kind)
            self.net.add(Transition(
                f"cancel:{side}:{kind}@{zone}", "clear", side, info.get("card"),
                f"a +1/+1 and a -1/-1 counter on {kind} cancel", urgent=True,
                inputs=[(f"{zone}:{side}:{kind}", const(1)), (plus, const(1)),
                        (f"boost:{side}:{kind}", const(1)), (f"tough:{side}:{kind}", const(1))],
                outputs=[(f"{zone}:{side}:{base}", const(1))],
                provenance={"card": info.get("card"), "path": "counterAnnihilation", "kind": kind}))

    def permanent_counters_leave(self) -> None:
        """The counters on a card's permanents (`pctr:side:card:counter`) leave with the last of
        them (a new object, CR 400.7): once no permanent of the card is on the battlefield, in any
        zone or as any creature kind of it."""
        for place in sorted(p for p in self.net.places if p.startswith("pctr:")):
            _, side, rest = place.split(":", 2)
            card = rest.rsplit(":", 1)[0]
            kinds = [kind for (q, kind), info in self.net.kinds.items() if q == side and info.get("card") == card]
            zones = [z for z in (*(f"{zone}:{side}:{card}" for zone in IDLE_ZONES),
                                 *(f"{zone}:{side}:{kind}" for kind in kinds for zone in BATTLEFIELD_ZONES))
                     if z in self.net.places]
            zones = list(dict.fromkeys(zones))
            if not zones:
                continue
            rest_of = tuple((-1.0, z, False) for z in zones[1:])
            self.net.add(Transition(
                f"{place}:leaves", "clear", side, card, f"the counters on {card} leave with it", urgent=True,
                guards=[Guard(place, ">=", const(1e-9)), Guard(zones[0], "<=", Lin(0.0, rest_of, floor=-1e9))],
                inputs=[(place, tokens(place))]))

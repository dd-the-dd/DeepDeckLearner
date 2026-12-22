"""Net builder, layer 12: spells and abilities waiting on the stack.

Owns the moves held on the stack with their targets, the spells kept to be copied, the copies
for each target, and the rule that no step ends while a move waits.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from .cast_steps import TAG, wait
from .petri_build_abilities import _counter_filter
from .petri_build_combat import CombatBuilder
from .petri_ir import (
    _controller_of_self,
    _copies_for_each_target,
    _is_type,
    _keyword_abilities,
    _kicker,
)
from .petri_kinds import UNKNOWN_KINDS, lineage
from .petri_net import (
    BIG_GUARD,
    ORDER,
    Expr,
    Guard,
    Least,
    Lin,
    Transition,
    _arc_difference,
    _bind_arcs,
    _bind_expr,
    _guard_difference,
    _summed,
    _transition_key,
    carried,
    carried_const,
    const,
    expr_reads,
    tokens,
)
from .petri_zones import (
    BATTLEFIELD_ZONES,
    IN_PLAY_ZONES,
    SACRIFICE_ZONES,
    _other,
    holds_priority,
    instant_window,
    sorcery_window,
)

HELD_EFFECTS = frozenset({"drawReq", "lifeLost", "lifeGained", "edict", "mana"})
"""What the effects of a held activation may give (`held_paid_activations`): amounts, no permanent."""
HELD_COSTS = frozenset({"tapped", "gy", "creaturesDied", "leftThisTurn"})
"""What paying its costs gives: the permanents tapped or put in the graveyard, and their counts."""
PAID_WITH = frozenset({*SACRIFICE_ZONES, "creatures", "perms", "mana", "once"})
"""What its costs take."""


def _spell_target_sides(definition: Mapping[str, Any], caster: str) -> set[str]:
    """Whose creatures a spell's target may be (its `chooseTargets` candidates' controller)."""
    for rule in definition.get("rules") or []:
        for decision in ((rule.get("declaration") or {}).get("decisions") or []) if isinstance(rule, Mapping) else []:
            if isinstance(decision, Mapping) and decision.get("kind") == "chooseTargets":
                controller = (decision.get("candidates") or {}).get("controller")
                if not isinstance(controller, Mapping):
                    return {caster, _other(caster)}
                if controller.get("kind") in {"opponent", "opponentsOf"}:
                    return {_other(caster)}
                return {caster} if _controller_of_self(controller) else {caster, _other(caster)}
    return {caster, _other(caster)}


def _no_op(t: Transition) -> bool:
    """Whether firing `t` leaves every marking as it was: constant inputs and outputs that add up
    to the same tokens per place, nothing else moved."""
    if t.transfers or t.resets or t.max_fires is not None:
        return False
    taken, given = _summed(t.inputs), _summed(t.outputs)
    if any(w.constant() is None for _, w in (*taken, *given)):
        return False
    return {p: w.constant() for p, w in taken if w.constant()} == {p: w.constant() for p, w in given if w.constant()}


def _target_zones(variants: Sequence[Transition], base: Transition, q: str, kind: str,
                  pairs: Mapping[str, tuple[str, str]] | None = None) -> list[str]:
    """The battlefield places of the target `q:kind` that the variants of a move take or read, a
    blocked attacker's pair places (`pairs`, `PetriNet.pairs`) included."""
    present = {f"{zone}:{q}:{kind}" for zone in IN_PLAY_ZONES} | \
        {pair for pair, attacker in (pairs or {}).items() if attacker == (q, kind)}
    return sorted({p for t in variants for p, _ in (*_arc_difference(t.inputs, base.inputs),
                                                     *_arc_difference(t.reads, base.reads)) if p in present})


def _zone_suffix(place: str, pairs: Mapping[str, tuple[str, str]]) -> str:
    """The id suffix of a move on a target found at `place`: none on the battlefield, else its
    zone, or the blockers of a blocked attacker's pair."""
    if place.startswith("bf:"):
        return ""
    return f"@blocked:{place.split(':', 3)[3]}" if place in pairs else f"@{place.split(':', 1)[0]}"


def _card_move_place(place: str, side: str, card: str) -> bool:
    """A place an instant's or sorcery's cast moves its own card through, not an effect of it: the
    spell count (storm), the zone it goes to and its card's place there."""
    zone, _, rest = place.partition(":")
    q, _, name = rest.partition(":")
    if zone == "storm":
        return True
    if q != side:
        return False
    return name == card or name.startswith((card + "+", card + " [")) or not name and zone in {"gy", "exile", "adventure"}


def _own_place(place: str, side: str, card: str) -> bool:
    """A place of the move's own card (its zone, its counts, storm): what still happens when the
    move fizzles (CR 608.2b): a permanent enters, an instant goes to the graveyard."""
    zone, _, rest = place.partition(":")
    q, _, name = rest.partition(":")
    if zone == "storm":
        return True
    if q != side:
        return False
    return name in {"", card} or bool(card) and name.startswith((card + "+", card + " ["))  # or counted


def _taken(arcs: Sequence[tuple[str, Expr]], want: Sequence[tuple[str, Expr]]) -> tuple[
        list[tuple[str, Expr]], list[tuple[str, Expr]]]:
    """`want` taken out of the output `arcs`: (what was there of it, the arcs left). A constant arc
    gives as much of its amount as is wanted; any other only a whole equal arc."""
    left, out = list(arcs), []
    for place, amount in want:
        need = amount.constant()
        at = next((i for i, (p, w) in enumerate(left) if p == place and (
            w == amount or need is not None and (w.constant() or 0.0) >= need)), None)
        if at is None:
            continue
        have = left[at][1].constant()
        out.append((place, amount))
        if have is not None and need is not None and have > need:
            left[at] = (place, const(have - need))
        else:
            del left[at]
    return out, left


class StackBuilder(CombatBuilder):
    """Spells and abilities waiting on the stack."""

    def held_targets(self) -> None:
        """A targeted move whose target the other player can take at instant speed waits on the
        stack (CR 601.2, 608.2b): the answer comes between the cast and the resolution. Each such
        variant becomes three transitions, read from the untargeted move it was made from:
        `~cast` pays its costs while the target is there and marks `held:{side}:{move}@{target}`;
        `~resolve` (kind `resolve`) takes the held mark and does the rest, the target included;
        What its cost makes (the card sacrificed, in the graveyard) comes with `~cast`
        (`_costs_paid`); a move whose cost may set off a trigger waits too, whoever can answer it.
        `~fizzle` (kind `resolve`) takes it once no resolution can reach its target, and
        only the move's own card moves (a permanent still enters; an instant goes to the graveyard;
        nothing of its effects). One move waits at a time, and only mine. `PetriNet.resolve_held` fires them;
        the search answers at the AND node after `~cast`. A target nobody can take stays atomic."""
        from .graph import other

        takers: set[tuple[str, str]] = set()  # (side, kind) an instant-speed move of the other player takes
        for u in self.net.transitions.values():
            if u.side is None or u.kind == "resolve" or \
                    not any(p == f"window:instant:{u.side}" for p, _ in (*u.reads, *u.inputs)):
                continue
            for place, _ in u.inputs:
                zone, _, rest = place.partition(":")
                q, _, kind = rest.partition(":")
                if zone in BATTLEFIELD_ZONES and kind and q in self.net.players:
                    takers.add((f"{u.side}>{q}", kind))
        held: dict[tuple[str, str, str], list[Transition]] = defaultdict(list)
        # every targeted variant as built, the held ones included: an enter trigger's new target
        originals = {tid: t for tid, t in self.net.transitions.items() if tid in self.target_bases}
        retarget: dict[str, tuple[Transition, str]] = {}
        for t in self.net.transitions.values() if self.cast_plans else ():  # which of the casts held as steps wait (`cast_steps`)
            if (planned := t.provenance.get(TAG)) is not None:
                found = self._held_mark(t)
                self.cast_plans[planned[0]].classify(planned[1], planned[2], self._cost_sets_off(t), found is not None and (
                    f"{other(str(t.side))}>{found[1]}", found[2]) in takers)
        for t in list(self.net.transitions.values()):
            found = self._held_mark(t)
            if found is None:
                continue
            mark, q, aimed = found
            if (f"{other(str(t.side))}>{q}", aimed) not in takers and not self._cost_sets_off(t):
                continue
            held[(mark, q, aimed)].append(t)
        self._costs_first()  # the moves with no such target
        for (mark, q, kind), variants in held.items():
            first = variants[0]
            base = self.target_bases[first.id]
            paid, variants = self._costs_paid(mark, base, variants)
            self.held_costs[mark] = paid
            side = str(first.side)
            lock = f"stack:{side}"
            waits = wait(self.cast_plans, [first, *variants], base)
            # a sacrifice's: whose target too, for an id that does not depend on the other variants made
            at = f"{q}:{kind}" if first.kind == "cast" and "sacrifices" in first.provenance else kind
            for t in variants:
                del self.net.transitions[t.id]
            zones = _target_zones(variants, base, q, kind, self.net.pairs)
            steps = self._resolutions(mark, variants, base)
            card = str(first.card or "")
            own = [(p, w) for p, w in _taken(base.outputs, paid)[1] if _own_place(p, side, card)]
            # once no resolution can take its target: gone, or somewhere the move cannot reach it
            # (its worst case for me, so a proof that holds with it holds)
            gone = [Guard(place, "<=", const(0)) for place in zones]
            if base.id in self.enter_targets:
                again = f"retarget:{side}:{base.id}"
                steps.append(Transition(
                    f"{base.id}@{at}~fizzle", "resolve", first.side, first.card,
                    f"{base.label}: it enters, its trigger needs another target",
                    inputs=[(mark, const(1)), (lock, const(1))], guards=gone, outputs=[*own, (again, const(1))],
                    provenance={**first.provenance, "held": mark, "fizzle": True}))
                retarget.setdefault(again, (base, side))
            else:
                steps.append(Transition(
                    f"{base.id}@{at}~fizzle", "resolve", first.side, first.card, f"{base.label} -> {kind} (fizzles)",
                    inputs=[(mark, const(1)), (lock, const(1))], guards=gone, outputs=own,
                    provenance={**first.provenance, "held": mark, "fizzle": True}))
            mark = self._waits_as(mark, steps, base, alike=waits is not None)
            # the cast: the costs, the target there now (any zone a variant reads it in)
            for place in zones:
                cast = self.net.add(Transition(
                    f"{base.id}@{at}~cast{_zone_suffix(place, self.net.pairs)}",
                    first.kind, first.side, first.card, f"{base.label} -> {kind} (on the stack)",
                    inputs=list(base.inputs), reads=[*base.reads, (place, const(1))],
                    guards=[*base.guards, Guard(lock, "<=", const(0), ORDER)],
                    outputs=[(mark, const(1)), (lock, const(1)), *paid], generic=base.generic, max_fires=base.max_fires,
                    urgent=first.urgent, priority=first.priority,
                    provenance={**first.provenance, "held": mark}))
                if waits is not None:
                    waits.cast(place, cast)
        # a step does not end while a move waits on the stack (CR 117.4, 500.2): it resolves or
        # fizzles first (`resolve_held`, or its `~resolve` and `~fizzle` moves)
        for lock in sorted({f"stack:{first.side}" for (_, _, _), (first, *_) in held.items()}):
            for t in self.net.transitions.values():
                if t.kind == "pass":
                    t.guards.append(Guard(lock, "<=", const(0), ORDER))
        self._retargets(retarget, originals)

    def _waits_as(self, mark: str, steps: list[Transition], base: Transition, alike: bool = False) -> str:
        """The `held:` place the move waits on, its resolutions registered. Once its cost is paid, a
        spell resolves alike whatever was sacrificed for it: the casts whose resolutions are the
        same wait on one place (none of a net that copies spells: it tells them apart by place).
        `alike`: also a cast held as steps whose cost sets off nothing, on a place of its own: it
        does not wait for my triggers (`PetriNet.waiting`)."""
        key = None
        loud = mark in self.net.cost_held
        if (loud or alike) and not self.stack_copies and base.id not in self.enter_targets:
            key = (loud, *(_transition_key(replace(s, inputs=[a for a in s.inputs if a[0] != mark])) for s in steps))
            if key in self._held_alike:
                self.net.cost_held.discard(mark)
                return self._held_alike[key]
            self._held_alike[key] = mark
        for step in steps:
            self.net.add(step)
        self.net.resolvers[mark] = steps
        return mark

    def _cost_kinds(self, t: Transition) -> tuple[list[str], list[str]]:
        """What paying the costs of `t` puts in its controller's graveyard: the kinds (or cards) of
        the permanents it sacrifices, and the cards it discards. Not what its effect sacrifices or
        discards."""
        side, card = str(t.side), str(t.card)
        definition = self.definitions.get(side, {}).get(card) or {}
        rules = [r for r in definition.get("rules") or [] if isinstance(r, Mapping)]
        if t.kind == "activate":
            index = t.provenance.get("ability")
            if t.provenance.get("grantedTo") or not isinstance(index, int) or not 0 <= index < len(rules):
                return [], []
            costs = rules[index].get("costs") or []
        else:
            costs = [c for r in rules if r.get("kind") == "spellAbility"
                     for c in (r.get("declaration") or {}).get("additionalCosts") or []]
        costs = [c for c in costs if isinstance(c, Mapping)]
        kicker = _kicker(definition) if t.provenance.get("kicked") else None
        others = sum(c.get("kind") == "sacrificePermanent" and (c.get("permanent") or {}).get("kind") == "chosenObject"
                     for c in costs) + bool(kicker is not None and kicker[1])
        named = [str(k) for k in t.provenance.get("sacrificed") or []]
        # the costs' sacrifices are the last ones made (an effect's come first)
        gone = named[-others:] if others and len(named) >= others else \
            [str(t.provenance["sacrifices"])] if others and t.provenance.get("sacrifices") else []
        cards = []
        for c in costs:
            itself = (c.get("permanent") or {}).get("kind") == "self"
            if c.get("kind") == "sacrificePermanent" and itself:
                source = next((p.split(":", 2)[2] for p, _ in t.inputs if p.split(":", 1)[0] in BATTLEFIELD_ZONES
                               and p.split(":")[1:2] == [side] and p.split(":", 2)[2] not in gone
                               and self._card_of(side, p.split(":", 2)[2]) == card), card)
                gone.append(source)
            elif c.get("kind") == "discardCard":
                own = t.kind == "activate" and str(rules[t.provenance["ability"]].get("activationZone")) == "hand"
                if own or t.provenance.get("discards"):
                    cards.append(card if own else str(t.provenance["discards"]))
        return gone, cards

    def _card_of(self, side: str, kind: str) -> str:
        return str((self.net.kinds.get((side, kind)) or {}).get("card") or kind)

    def _cost_sets_off(self, t: Transition) -> bool:
        """Whether paying the costs of `t` (a move of mine) may set off a trigger: one that watches
        a permanent it sacrifices leave or die (its own, another's, an Aura on it, one an effect
        created, undying and persist), or one that watches me discard."""
        side = "me"
        if t.side != side or t.kind not in {"cast", "activate"} or t.provenance.get("hold"):
            return False  # `~hold` pays its costs in a step of its own already
        gone, cards = self._cost_kinds(t)
        if cards and self.listeners.get(f"playerDiscardedCard:{side}"):
            return True
        for kind in gone:
            info, card = self.net.kinds.get((side, kind)), self._card_of(side, kind)
            definition = self.definitions.get(side, {}).get(card) or {}
            creature = info is not None or _is_type(definition, "Creature")
            if creature and any(a.get("kind") in {"undying", "persist"} for a in _keyword_abilities(definition)):
                return True
            for w in self.watchers:
                if w["died"] and not creature:
                    continue
                if w["side"] == side and w["card"] == card if w["self"] else \
                        side in w["sides"] and self._watched(side, card, creature, _counter_filter(w["where"])[0]):
                    return True
            for place, q, name in self.attached_deaths:
                if "gy" in self.attached_zones.get(place, {"gy"}) and any(p in self.net.places for p in (
                        f"enchants:{q}:{name}:{side}:{kind}", f"carry:{q}:{name}:{kind}")):
                    return True
            for spec in self.installed.values():
                if (creature or spec["event"].get("kind") != "permanentDied") and \
                        self._watched(side, card, creature, _counter_filter(spec["event"].get("where"))[0]):
                    return True
        return False

    def _costs_paid(self, mark: str, base: Transition, variants: Sequence[Transition]) -> tuple[
            list[tuple[str, Expr]], list[Transition]]:
        """What paying the costs of a waiting move makes, which comes as it is cast or activated:
        (those arcs, the variants without them). The permanents it sacrifices and the cards it
        discards are in the graveyard, the life is paid and its source tapped (CR 601.2h, 602.2b),
        so the triggers they set off are above the move and resolve first (CR 603.3b). A quantity
        read on a sacrificed creature is kept as it was then (`paid:`, CR 608.2h)."""
        side = str(base.side)
        gone, cards = self._cost_kinds(variants[0])
        want: list[tuple[str, Expr]] = []
        for kind in gone:
            info = self.net.kinds.get((side, kind))
            card = self._card_of(side, kind)
            if not (info or {}).get("token") and card not in self.pieces.get(side, set()):
                want += [(f"gy:{side}", const(1)), (f"gy:{side}:{card}", const(1))]
            if info is not None or _is_type(self.definitions.get(side, {}).get(card, {}), "Creature"):
                want.append((f"creaturesDied:{side}", const(1)))
            want.append((f"leftThisTurn:{side}", const(1)))
        for card in cards:
            want += [(f"gy:{side}", const(1)), (f"gy:{side}:{card}", const(1)), (f"discarded:{side}", const(1))]
        ready = {p.split(":", 1)[1] for p, _ in base.inputs if p.startswith("bf:")}
        want += self._life_paid(base) + [(p, w) for p, w in base.outputs if p.startswith("tapped:") and p.split(":", 1)[1] in ready]
        paid, _ = _taken(variants[0].outputs, want)
        # what the resolution reads on a creature sacrificed for it (its power) is read as it is paid
        lost = {f"{side}:{k}" for kind in gone for k in lineage(kind, self.net.kinds.get((side, kind)) or {})}
        read = {p for t in variants for e in (*(w for _, w in t.inputs), *(w for _, w in t.reads),
                                              *(w for _, w in t.outputs), *(g.rhs for g in t.guards))
                for p in expr_reads(e) if p.partition(":")[2] in lost
                and p.partition(":")[0] not in {*IN_PLAY_ZONES, "gy", "hand"}}
        kept = {p: carried(self.net.place(f"paid:{side}:{p}", "rule", side, conserved=False)) for p in sorted(read)}
        out = []
        for t in variants:
            _, rest = _taken(t.outputs, paid)
            fresh = _guard_difference(t.guards, base.guards)
            out.append(replace(
                t, inputs=[arc if arc in base.inputs else (arc[0], _bind_expr(arc[1], kept)) for arc in t.inputs],
                outputs=_bind_arcs(rest, kept), transfers=list(t.transfers), provenance=dict(t.provenance),
                reads=list(t.reads), resets=[*t.resets, *(f"paid:{side}:{p}" for p in kept)],
                guards=[*(g for g in t.guards if g not in fresh),
                        *(Guard(g.place, g.op, _bind_expr(g.rhs, kept), g.family) for g in fresh)]))
        if self._cost_sets_off(variants[0]):
            self.net.cost_held.add(mark)
        return [*paid, *((f"paid:{side}:{p}", carried(p)) for p in kept)], out

    def _life_paid(self, t: Transition) -> list[tuple[str, Expr]]:
        """The life an activation's costs pay (`costs`: its first life arcs)."""
        side, index = str(t.side), t.provenance.get("ability")
        rules = (self.definitions.get(side, {}).get(str(t.card)) or {}).get("rules") or []
        if t.kind != "activate" or t.provenance.get("grantedTo") or not isinstance(index, int) or index >= len(rules):
            return []
        n = sum(isinstance(c, Mapping) and c.get("kind") == "payLife" for c in rules[index].get("costs") or [])
        return [arc for arc in t.outputs if arc[0] == f"lifeLost:{side}"][:n]

    def _costs_first(self) -> None:
        """A move of mine with no creature target whose cost may set off a trigger (`_cost_sets_off`)
        waits on the stack as a targeted one does (`held_targets`): `~cast` pays, the triggers of
        the cost resolve, then `~resolve` does the rest. Its other choices (a card in a graveyard)
        are taken as it is cast. It may answer an activation held on the stack
        (`held_paid_activations`), and is then above it."""
        lock = "stack:me"
        below = self._held_below()
        for t in list(self.net.transitions.values()):
            if self._held_mark(t) is None and self._cost_sets_off(t):
                if any((q, str(t.provenance.get("target"))) in self.net.kinds for q in self.net.players) or \
                        "fight" in t.provenance or "enchants" in t.provenance:
                    self.net.unclassified["costTriggers:target"] += 1  # a target not read: one step
                    continue
                mark = f"held:me:{t.id}"
                paid, [effect] = self._costs_paid(mark, t, [t])
                del self.net.transitions[t.id]
                planned = effect.provenance.pop(TAG, None)
                mark = self._waits_as(mark, [Transition(
                    f"{t.id}~resolve", "resolve", t.side, t.card, f"{t.label} (resolves)",
                    inputs=[(mark, const(1)), (lock, const(1))], outputs=effect.outputs, transfers=effect.transfers,
                    resets=effect.resets, provenance={**effect.provenance, "held": mark})], t, alike=planned is not None)
                self.net.add(replace(
                    t, id=f"{t.id}~cast", label=f"{t.label} (on the stack)", outputs=[(mark, const(1)), (lock, const(1)), *paid],
                    inputs=list(t.inputs), reads=list(t.reads), transfers=[], resets=[],
                    guards=[*t.guards, Guard(lock, "<=", below, ORDER)], provenance={**t.provenance, "held": mark}))

    def _held_below(self) -> Lin:
        """How many of the moves on my stack (`stack:me`) are activations held for an answer."""
        return Lin(0.0, tuple((1.0, p, False) for p in sorted(self.net.places)
                              if p.startswith("pending:me:") and ":paid" in p))

    def cost_asks(self) -> None:
        """The triggers of mine that ask me something, by place, and the moves that answer
        (`PetriNet.waiting`), once every move has its last id."""
        if not self.net.cost_held:
            return
        for t in self.net.transitions.values():
            if t.kind == "trigger" and t.side == "me" and not t.urgent:
                for place, _ in t.inputs:
                    if place.startswith("trig:me:"):
                        self.net.cost_asks.setdefault(place, []).append(t.id)

    def held_activations(self) -> None:
        """An activated ability whose own effects can reach its source (damage to each creature
        on a creature) may be activated again while it waits on the stack (CR 117.3c: its
        controller holds priority), and it resolves even once its source is gone (CR 113.7a).
        Next to the immediate move (now only while nothing waits), each such activation of mine
        (`holdable`: mana its only cost, no target) gets two transitions:
        `~hold` pays the costs, reads the source and the window as the move does, and adds a token
        to `pending:{side}:{card}:{index}[:n{X}]` (and to the `stack:{side}` lock);
        `~resolve` (kind `resolve`, a choice of mine: `Mover`) takes one token and gives the move's
        outputs, without reading the source. Several may wait at once: the last one held resolves
        first (CR 405.5). `above:{...}` counts, for each waiting activation, those of another kind
        held since: a hold adds one to every other kind that waits, a resolution takes it back, and
        one resolves only with none above it. An activation is not held again under another kind
        (X = 1, X = 2, X = 1): the count would not tell its two copies apart, so the net leaves that
        line out. Nor is a spell kept (`kept_spells`) above one that waits. No step ends, and no
        sorcery-speed move is made, while one waits (CR 117.4, 307.1). An ability that cannot hit its
        own source stays atomic."""
        sources: dict[tuple[str, str], set[str]] = defaultdict(set)  # each card's kinds
        for (q, kind), info in self.net.kinds.items():
            sources[(q, str(info.get("card") or kind))].add(kind)
        made: dict[str, list[tuple[Transition, str]]] = defaultdict(list)
        for t in list(self.net.transitions.values()):
            side, card, index = t.side, t.card, t.provenance.get("ability")
            if t.kind != "activate" or side != "me" or card is None or not isinstance(index, int) or \
                    (side, card, index) not in self.holdable or t.provenance.get("target") is not None:
                continue
            kinds = sources.get((side, str(card)), set())
            hits = [p for p, w in t.outputs if p.split(":", 1)[0] in {"swept", "dmg"}
                    and p.split(":", 2)[1:2] == [side] and p.split(":", 2)[2:] and p.split(":", 2)[2] in kinds
                    and not (isinstance(w, Lin) and not w.terms and w.const <= 0)]
            if not hits:
                continue
            chosen = t.provenance.get("chosen")
            pending = f"pending:{side}:{card}:{index}" + (f":n{chosen}" if chosen is not None else "")
            outputs = sorted(t.outputs, key=repr)
            group = made[pending]
            known = next((p for u, p in group if sorted(u.outputs, key=repr) == outputs), None)
            if known is None:  # the same activation with other effects (a derived kind's self-pump)
                known = pending if not group else f"{pending}#{len(group)}"
            group.append((t, known))
        lock = ""
        waiting = sorted({pending for group in made.values() for _, pending in group})
        above = {p: f"above:{p.split(':', 1)[1]}" for p in waiting} if len(waiting) > 1 else {}
        for place in [*waiting, *above.values()]:
            self.net.place(place, "rule", "me")

        def last(pending: str) -> list[Guard]:
            return [Guard(above[pending], "<=", const(0), ORDER)] if above else []

        def others(pending: str) -> list[tuple[str, Expr]]:
            # one arc per other kind that waits now
            return [(above[p], Least(const(1), tokens(p))) for p in above if p != pending]

        for group in made.values():
            resolved: set[str] = set()
            for t, pending in group:
                side = str(t.side)
                lock = f"stack:{side}"
                self.net.place(lock, "rule", side)
                # on top of one that waits, it is held too (the same as its immediate move, and
                # each step is one the Engine shows: an activation, then a pass that resolves it)
                t.guards.append(Guard(lock, "<=", const(0), ORDER))
                self.net.add(Transition(
                    f"{t.id}~hold", "activate", t.side, t.card, f"{t.label} (on the stack)",
                    inputs=list(t.inputs), reads=list(t.reads), guards=[*t.guards[:-1], *last(pending)],
                    outputs=[(pending, const(1)), (lock, const(1)), *others(pending)],
                    generic=t.generic, max_fires=t.max_fires, priority=t.priority, provenance={**t.provenance, "pending": pending, "hold": True}))
                if pending in resolved:
                    continue
                resolved.add(pending)
                self.net.add(Transition(
                    f"act:{pending.split(':', 1)[1]}~resolve", "resolve",
                    t.side, t.card, f"{t.label} (resolves)",
                    inputs=[(pending, const(1)), (lock, const(1)), *others(pending)],
                    guards=last(pending), outputs=list(t.outputs), transfers=list(t.transfers), resets=list(t.resets),
                    provenance={**t.provenance, "pending": pending}))
        if not lock:
            return
        sorcery = sorcery_window(lock.split(":", 1)[1])
        for t in self.net.transitions.values():
            # nothing ends the step and no sorcery-speed move is made while an activation waits; nor
            # is a spell kept above it, which would have to resolve first
            if t.side == lock.split(":", 1)[1] and (t.kind in {"pass", "attack", "land"} or "kept" in t.provenance or any(
                    p == sorcery for p, _ in (*t.inputs, *t.reads))) and \
                    not any(g.place == lock and g.op == "<=" for g in t.guards):
                t.guards.append(Guard(lock, "<=", const(0), ORDER))

    def held_paid_activations(self) -> None:
        """An activation of mine whose costs take permanents (tap this, sacrifice two others) may wait
        on the stack while I answer it (CR 117.3c), `DEEPDECK_HOLD_PRIORITY`. `~hold` pays the costs
        (the deaths they cause happen now) and adds a token to `pending:{side}:{card}:{index}:paid<n>`
        and to the `stack:{side}` lock; `~resolve` gives the effects. The immediate move stays, and is
        the answer: made while another waits, its triggers, its draw and what the opponent owes are done
        before the first resolves. So one activation at most waits this way, and it resolves last.

        Only where the effects can be told from the costs and depend on nothing that may change: no
        target but the opponent, a constant amount of mana, draws, life or a sacrifice they owe
        (`HELD_EFFECTS`), every other arc one of a cost. `holds_that_matter` then keeps the
        activations an answer can change."""
        if not holds_priority():
            return
        lock = self.net.place("stack:me", "rule", "me")
        resolved: dict[tuple[str, int, str], str] = {}
        for t in list(self.net.transitions.values()):
            effects, taken = self.paid_effects.get(t.id.split("^", 1)[0], ([], 0))
            index = t.provenance.get("ability")
            if not effects or not taken or t.card is None or not isinstance(index, int) or t.transfers or t.resets or \
                    t.provenance.get("target") is not None or "me" in (t.provenance.get("targetPlayers") or ()) or \
                    [p for p, _ in t.reads] != [instant_window("me")]:
                continue
            paid = _arc_difference(t.outputs, effects)
            if len(paid) != len(t.outputs) - len(effects) or \
                    any(p.split(":", 1)[0] not in HELD_EFFECTS or w.constant() is None for p, w in effects) or \
                    any(p.split(":", 1)[0] not in HELD_COSTS for p, _ in paid) or \
                    any(p.split(":", 1)[0] not in PAID_WITH for p, _ in t.inputs) or \
                    sum(1 for p, _ in t.inputs if p.split(":", 1)[0] in SACRIFICE_ZONES) > taken:
                continue
            key = (str(t.card), index, repr(sorted(effects, key=repr)))
            pending = resolved.get(key)
            if pending is None:
                pending = resolved[key] = self.net.place(f"pending:me:{t.card}:{index}:paid{len(resolved)}", "rule", "me")
                self.net.add(Transition(
                    f"act:{pending.split(':', 1)[1]}~resolve", "resolve", t.side, t.card, f"{t.card} resolves",
                    inputs=[(pending, const(1)), (lock, const(1))], outputs=list(effects),
                    provenance={"card": t.card, "ability": index, "path": t.provenance.get("path"), "pending": pending}))
            self.net.add(Transition(
                f"{t.id}~hold", "activate", t.side, t.card, f"{t.label} (on the stack)", inputs=list(t.inputs),
                reads=list(t.reads), guards=[*t.guards, Guard(lock, "<=", const(0), ORDER)],
                outputs=[*paid, (pending, const(1)), (lock, const(1))], generic=t.generic, max_fires=t.max_fires,
                priority=t.priority, provenance={**t.provenance, "pending": pending, "hold": True, "paid": True}))

    def holds_that_matter(self) -> None:
        """Keep a held activation (`held_paid_activations`) only when an answer can change what it
        does: a move that spends what its effects give (a draw, a dredge in its place) needs a card in
        a zone that another instant-speed move of mine can put there, itself or through what it sets
        off (a death trigger that puts a card on top of my library). Those answers are kept by waiting
        place (`net.hold_answers`): the search holds only while one can be made. Else holding is the
        immediate move with more steps. Run once every move is made, before the locks (`stack_waits`)."""
        moves = self.net.transitions
        holds = [t for t in moves.values() if t.provenance.get("hold") and t.provenance.get("paid")]
        if not holds:
            return
        answers = [t for t in moves.values() if t.side == "me" and t.kind in {"cast", "activate"} and
                   not t.provenance.get("hold") and any(p == instant_window("me") for p, _ in t.reads)]
        follow = [t for t in moves.values() if t.urgent or t.side == "me" and t.kind == "trigger"]
        for pending in sorted({str(t.provenance["pending"]) for t in holds}):
            resolve = next(t for t in moves.values() if t.kind == "resolve" and t.provenance.get("pending") == pending)
            given = {p for p, _ in resolve.outputs if not p.startswith("mana:")}
            wanted = {p for t in moves.values() if any(p in given for p, _ in t.inputs)
                      for p, _ in (*t.inputs, *t.reads) if p.startswith(("gy:me:", "top:me:", "hand:me:"))}
            while True:  # what sets off a move that puts such a card there
                more = {p for t in follow if any(p in wanted for p, _ in t.outputs)
                        for p, _ in t.inputs if p.startswith("trig:")} - wanted
                if not more:
                    break
                wanted |= more
            useful = frozenset(t.id for t in answers if any(p in wanted for p, _ in t.outputs))
            if useful:
                self.net.hold_answers[pending] = useful
                continue
            for t in [*(h for h in holds if h.provenance["pending"] == pending), resolve]:
                del moves[t.id]
        if not self.net.hold_answers:
            return
        first = [Guard(p, "<=", const(0), ORDER) for p in sorted(self.net.places)
                 if p.startswith(("kept:me", "drawReq:me", "discardReq:me", "equipReq:me", "delveReq:me", "prolif:me"))
                 or p.startswith("pending:me:") and p not in self.net.hold_answers]
        for t in moves.values():
            if t.kind == "resolve" and t.provenance.get("pending") in self.net.hold_answers:
                # what came after it on the stack resolves before it (CR 405.5)
                t.guards += [*first, Guard("stack:me", "<=", self._held_below(), ORDER)]
            elif t.provenance.get("paid"):
                t.guards += [g for g in first if not g.place.startswith("pending:")]
            elif t.side == "me" and (t.kind in {"attack", "land"} or any(
                    p == sorcery_window("me") for p, _ in (*t.inputs, *t.reads))) and \
                    not any(g.place == "stack:me" and g.op == "<=" for g in t.guards):
                t.guards.append(Guard("stack:me", "<=", const(0), ORDER))

    def copies_for_each_target(self) -> None:
        """"Whenever a player casts an instant or sorcery spell that targets only this creature,
        that player copies that spell for each other creature [a player] controls that the spell
        could target; each copy targets a different one" (`target_cast_triggers`, CR 707.10c). A
        cast of one target aimed at a creature of a kind with that trigger does the copies too,
        with it: its effect on each other creature of the copies' side (the caster's, as the Engine
        does it) that the spell and the copy's filter accept. A change of control takes every such
        creature not the caster's already over (their places
        moved to their stolen kinds, their counts with them); any other effect the spell's own
        single-target variants resolve (damage marked or lethal, a pump, a removal, ...) is one
        copy per other kind, resolved as that kind's variant (`_copy_each`); a spell with no
        variant aimed at any other kind is not built (`copyForEach:` unclassified)."""
        from .graph import other

        for side, name, casters, item, rule in self.target_cast_triggers:
            alternatives = _copies_for_each_target(rule) or []
            only = item.get("targets") or {}
            if not only.get("only") or [a.get("kind") for a in only.get("anyOf") or []] != ["self"]:
                self.net.unclassified["trigger:spellCast:targets"] += 1
                continue
            for t in list(self.net.transitions.values()):
                base = self.target_bases.get(t.id)
                kind = t.provenance.get("target")
                spell = self.definitions.get(str(t.side), {}).get(str(t.card)) or {}
                if t.kind != "cast" or base is None or kind is None or t.provenance.get("targets") or \
                        t.side not in casters or not any(p == f"{z}:{side}:{kind}" for p, _ in (*t.inputs, *t.reads)
                                                         for z in BATTLEFIELD_ZONES) or \
                        str((self.net.kinds.get((side, str(kind))) or {}).get("card") or kind) != name or \
                        item.get("where") and not self._matches(spell, item["where"]):
                    continue
                caster = str(t.side)
                allowed = _spell_target_sides(spell, caster)
                copies: list[tuple[str, str, list[str]]] = []  # (side, kind, its battlefield places)
                for alternative in alternatives:
                    controller = alternative.get("controller")
                    # "each other creature that player controls": the Engine aims the copies at
                    # the casting player's creatures (the copies' controller), whatever player the
                    # IR names (the trigger's controller included); no controller: either side
                    holders = [caster] if isinstance(controller, Mapping) else [side, other(side)]
                    for (q, k), info in sorted(self.net.kinds.items()):
                        definition = self.definitions.get(q, {}).get(str(info.get("card")))
                        if q not in holders or q not in allowed or k in UNKNOWN_KINDS or \
                                alternative.get("where") and not self.kind_accepts(definition, info, alternative["where"]):
                            continue
                        zones = [f"{z}:{q}:{k}" for z in BATTLEFIELD_ZONES if f"{z}:{q}:{k}" in self.net.places]
                        if zones and (q, k) not in [(c[0], c[1]) for c in copies]:
                            copies.append((q, k, zones))
                if not copies:
                    continue
                effect = str(t.provenance.get("effect"))
                if t.provenance.get("pumpedKind") and (side, kind) in [(c[0], c[1]) for c in copies]:
                    # the other creatures of the target's kind get a copy too: the pump is on
                    # each of them, the kind's bonus (the target stays in its kind)
                    self._pump_on_kind(t, side, str(kind), str(t.provenance["pumpedKind"]))
                if effect == "gainControlPermanent":
                    self._steal_each(t, caster, copies)
                elif not self._copy_each(t, base, caster, (side, str(kind)), copies):
                    self.net.unclassified[f"copyForEach:{effect}"] += 1
                    continue
                t.provenance = {**t.provenance, "copiesForEach": name}

    def _pump_on_kind(self, t: Transition, q: str, kind: str, into: str) -> None:
        """A move that pumps one creature of `q`'s `kind` alone (it moves to its pumped kind `into`,
        `_pump_variants`) made a pump on every creature of the kind: the creature stays where it
        is (read, not taken) and the pump goes on the kind's end-of-turn bonus."""
        info, pumped = self.net.kinds[(q, kind)], self.net.kinds[(q, into)]
        at = next((i for i, (p, _) in enumerate(t.inputs) if p.split(":", 2)[1:] == [q, kind]
                   and p.split(":", 1)[0] in BATTLEFIELD_ZONES), None)
        if at is None:
            return
        place = t.inputs[at][0]
        zone = place.split(":", 1)[0]
        t.inputs = [*t.inputs[:at], *t.inputs[at + 1:]]
        t.reads = [*t.reads, (place, const(1))]
        t.outputs = [arc for arc in t.outputs if arc[0] != f"{zone}:{q}:{into}"] + \
            [(f"boostEot:{q}:{kind}", carried_const(pumped["power"] - info["power"])),
             (f"toughEot:{q}:{kind}", carried_const(pumped["toughness"] - info["toughness"]))]
        t.provenance = {**{k: v for k, v in t.provenance.items() if k != "pumpedKind"}, "targetKind": (q, kind)}

    def _kind_wide_copy(self, v: Transition, q: str, kind: str) -> Transition:
        """A pump variant that moves one creature of `kind` to its pumped kind, as the pump on
        every creature of the kind (`_pump_on_kind`), `v` left as it is."""
        w = replace(v, inputs=list(v.inputs), reads=list(v.reads), outputs=list(v.outputs),
                    guards=list(v.guards), provenance=dict(v.provenance))
        self._pump_on_kind(w, q, kind, str(v.provenance["pumpedKind"]))
        return w

    def _copy_each(self, t: Transition, base: Transition, caster: str, aimed: tuple[str, str],
                   copies: Sequence[tuple[str, str, list[str]]]) -> bool:
        """The copies of a cast `t` of one target (`copies_for_each_target`), each its spell's own
        effect on one other creature: per other kind of `copies` that a variant of the same spell
        (`target_bases`) is aimed at, `t` puts a pending copy `copy:{caster}:{base.id}@{q}:{k}`
        while a creature of that kind is there (CR 707.10c), which resolves at once (urgent) as
        one of those variants does on its target: its target arcs and what it adds to its base
        (damage marked or lethal, a pump, a removal, ...), not the spell's costs nor its card's
        moves (a copy is not cast, CR 707.10). One copy per kind: what the net tracks of a kind
        (its marked damage, its bonus) is one creature's. With its target gone, the copy fizzles
        (CR 608.2b). False when no other kind has a variant."""
        variants = [v for v in self.net.transitions.values()
                    if self.target_bases.get(v.id) is base and v.kind == base.kind
                    and not v.provenance.get("targets") and not v.provenance.get("copiesForEach")]
        made = False
        for q, k, zones in copies:
            if (q, k) == aimed:
                continue  # the creature it targets, and the others of its kind with it
            own = [v for v in variants if v.provenance.get("target") == k and any(
                p in zones for p, _ in (*_arc_difference(v.inputs, base.inputs), *_arc_difference(v.reads, base.reads)))]
            if not own:
                continue
            # a pump moves one creature to its pumped kind (`_pump_variants`): every creature of
            # the kind gets a copy, so the copy is the kind's bonus
            own = [self._kind_wide_copy(v, q, k) if v.provenance.get("pumpedKind") else v for v in own]
            pending = f"copy:{caster}:{base.id}@{q}:{k}"
            t.outputs.append((pending, Least(const(1), Lin(0.0, tuple((BIG_GUARD, z, False) for z in zones)))))
            made = True
            if pending in self.net.places:
                continue  # its resolutions made for another variant of the same cast
            self.net.place(pending, "rule", caster)
            for v in own:
                self.net.add(Transition(
                    f"{v.id}~copy", "resolve", caster, base.card, f"{v.label} (a copy)",
                    inputs=[(pending, const(1)), *_arc_difference(v.inputs, base.inputs)],
                    reads=_arc_difference(v.reads, base.reads), guards=_guard_difference(v.guards, base.guards),
                    outputs=_arc_difference(v.outputs, base.outputs),
                    transfers=[m for m in v.transfers if m not in base.transfers],
                    resets=[r for r in v.resets if r not in base.resets], urgent=True,
                    provenance={**v.provenance, "copyOf": base.id}))
            self.net.add(Transition(
                f"{base.id}@{q}:{k}~copy~fizzle", "resolve", caster, base.card, f"{base.label} -> {k} (a copy fizzles)",
                inputs=[(pending, const(1))], guards=[Guard(z, "<=", const(0)) for z in zones], urgent=True,
                provenance={"card": base.card, "copyOf": base.id, "fizzle": True}))
        return made

    def _steal_each(self, t: Transition, caster: str, copies: Sequence[tuple[str, str, list[str]]]) -> None:
        """The copies of a change of control: each other creature of `copies` not the caster's
        goes to the caster's stolen kind, where the cast puts its own target."""
        arrived = next((p.split(":", 1)[0] for p, _ in t.outputs if p.startswith(tuple(
            f"{z}:{caster}:stolen:" for z in BATTLEFIELD_ZONES))), "bf")
        moved: list[tuple[float, str, bool]] = []
        for q, k, zones in copies:
            if q == caster:
                continue  # its controller's already
            stolen = self.stolen_kind(caster, q, k)
            self.net.place(f"{arrived}:{caster}:{stolen}", "zone", caster)
            t.transfers += [(z, f"{arrived}:{caster}:{stolen}") for z in zones]
            moved += [(1.0, z, False) for z in zones]
        if not moved:
            return
        # the counts of the others: all of them, but the target the cast takes itself
        q = next(c[0] for c in copies if c[0] != caster)
        others = Lin(-1.0, tuple(moved), floor=0.0)
        t.inputs += [(f"creatures:{q}", others), (f"perms:{q}", others)]
        t.outputs += [(f"creatures:{caster}", others), (f"perms:{caster}", others)]

    def _held_mark(self, t: Transition) -> tuple[str, str, str] | None:
        """The `held:` mark of a targeted move of mine that may wait on the stack (`held_targets`,
        `kept_spells`): (the mark, the target's side, its kind), or None. Mine only: the search
        answers for the opponent between my move and its resolution; it has no point where I
        answer theirs."""
        base = self.target_bases.get(t.id)
        aimed = t.provenance.get("target")
        if base is None or aimed is None or t.side != "me" or t.kind not in {"cast", "activate", "trigger"}:
            return None
        target = next((p for p, _ in (*_arc_difference(t.inputs, base.inputs), *_arc_difference(t.reads, base.reads))
                       if p.split(":", 2)[2:] == [str(aimed)] and p.split(":", 1)[0] in IN_PLAY_ZONES
                       or self.net.pairs.get(p, ("", ""))[1] == str(aimed)), None)  # a blocked attacker
        if target is None:
            return None
        q = target.split(":", 2)[1]
        return f"held:{t.side}:{base.id}@{q}:{aimed}", q, str(aimed)

    def _resolutions(self, mark: str, variants: Sequence[Transition], base: Transition) -> list[Transition]:
        """A waiting move's resolutions, one per variant: the held mark and the stack's lock
        taken, then what the variant does beyond its base (its target), and all it outputs."""
        lock = f"stack:{base.side}"
        return [Transition(
            f"{t.id}~resolve", "resolve", t.side, t.card, f"{t.label} (resolves)",
            inputs=[(mark, const(1)), (lock, const(1)), *_arc_difference(t.inputs, base.inputs)],
            reads=_arc_difference(t.reads, base.reads), guards=_guard_difference(t.guards, base.guards),
            outputs=list(t.outputs), transfers=list(t.transfers), resets=list(t.resets),
            provenance={**t.provenance, "held": mark}) for t in variants]

    def keepable_spells(self) -> dict[str, tuple[str, str, list[Transition], Transition]]:
        """The targeted casts of mine a copy effect of mine may copy (`stack_copies`): per `held:`
        mark, (the target's side, its kind, the variants, their base). Read before
        `held_targets` takes the variants whose target the opponent may answer."""
        if not self.stack_copies:
            return {}
        groups: dict[str, tuple[str, str, list[Transition], Transition]] = {}
        for t in list(self.net.transitions.values()):
            if t.kind != "cast" or (found := self._held_mark(t)) is None:
                continue
            base = self.target_bases[t.id]
            definition = self.definitions.get(str(t.side), {}).get(str(t.card)) or {}
            if base.id in self.enter_targets or not self._copy_sources(str(t.side), definition):
                continue
            mark, q, aimed = found
            groups.setdefault(mark, (q, aimed, [], base))[2].append(t)
        return groups

    def _copy_sources(self, side: str, definition: Mapping[str, Any]) -> list[str]:
        """The copy trigger places (`stack_copies`) of `side` whose filter accepts a spell of `definition`."""
        return [place for place, (s, _, where, _) in sorted(self.stack_copies.items())
                if s == side and (not where or self._matches(definition, where))]

    def kept_spells(self, groups: Mapping[str, tuple[str, str, list[Transition], Transition]]) -> None:
        """A spell of mine I keep on the stack while I go on acting (CR 117.3c: its caster gets
        priority first), so that a copy effect of mine copies it (`stack_copies`). `~keep` pays its
        costs with its target there and marks `kept:{side}:{move}@{target}` and the lock
        `kept:{side}`; `~release` (my move) turns it into the `held:` mark of the same move, which
        resolves once the opponent passes, as a held move does (`held_targets`, `resolve_held`).
        No step ends while it is kept. Giving the opponent a window between the keep and my next
        move only adds answers of theirs, so a proof through it holds.

        The bound: a keep is offered only for a targeted spell of mine that a copy effect of mine
        accepts (`keepable_spells`), only while a card with that copy effect is in my hand or on
        the battlefield, and one spell kept at a time."""
        for mark, (q, kind, variants, base) in groups.items():
            side = str(base.side)
            kept, lock = mark.replace("held:", "kept:", 1), f"kept:{side}"
            self.net.place(kept, "rule", side)
            self.net.place(lock, "rule", side)
            if mark not in self.net.resolvers:
                # its target nobody answers: atomic casts as before, and the resolutions of the
                # kept one once released
                steps = self._resolutions(mark, variants, base)
                zones = _target_zones(variants, base, q, kind, self.net.pairs)
                own = [(p, w) for p, w in base.outputs if _own_place(p, side, str(base.card or ""))]
                steps.append(Transition(
                    f"{base.id}@{kind}~fizzle", "resolve", side, base.card, f"{base.label} -> {kind} (fizzles)",
                    inputs=[(mark, const(1)), (f"stack:{side}", const(1))],
                    guards=[Guard(place, "<=", const(0)) for place in zones], outputs=own,
                    provenance={**variants[0].provenance, "held": mark, "fizzle": True}))
                for step in steps:
                    self.net.add(step)
                self.net.resolvers[mark] = steps
            definition = self.definitions.get(side, {}).get(str(base.card)) or {}
            cards = sorted({str(self.stack_copies[place][1]) for place in self._copy_sources(side, definition)})
            near = [f"{zone}:{side}:{card}" for card in cards for zone in ("hand", *BATTLEFIELD_ZONES)
                    if f"{zone}:{side}:{card}" in self.net.places]
            if not near:
                continue
            source = Guard(near[0], ">=", Lin(1.0, tuple((-1.0, p, False) for p in near[1:]), floor=-BIG_GUARD))
            for place in _target_zones(variants, base, q, kind, self.net.pairs):
                self.net.add(Transition(
                    f"{base.id}@{kind}~keep{_zone_suffix(place, self.net.pairs)}",
                    base.kind, side, base.card, f"{base.label} -> {kind} (kept on the stack)",
                    inputs=list(base.inputs), reads=[*base.reads, (place, const(1))],
                    guards=[*base.guards, Guard(lock, "<=", const(0), ORDER), source],
                    outputs=[(kept, const(1)), (lock, const(1)), *self.held_costs.get(mark, [])], generic=base.generic, max_fires=base.max_fires,
                    provenance={**variants[0].provenance, "kept": kept}))
            self.net.add(Transition(
                f"{base.id}@{kind}~release", "activate", side, base.card, f"{base.label} -> {kind} (let it resolve)",
                inputs=[(kept, const(1)), (lock, const(1))],
                guards=[Guard(f"stack:{side}", "<=", const(0), ORDER)],
                outputs=[(mark, const(1)), (self.net.place(f"stack:{side}", "rule", side), const(1))],
                provenance={"card": base.card, "release": kept, "held": mark}))
        for lock in sorted({f"kept:{base.side}" for _, _, _, base in groups.values()}):
            for t in self.net.transitions.values():
                if t.kind == "pass":
                    t.guards.append(Guard(lock, "<=", const(0), ORDER))

    def copy_stack_items(self, groups: Mapping[str, tuple[str, str, list[Transition], Transition]]) -> None:
        """"Copy target instant or sorcery spell you control" (`copyStackItem`; its trigger's place
        `trig:{side}:{card}:copy{i}`, `stack_copies`): it copies a spell of mine kept on the stack
        (`kept_spells`), which stays there. One move per kept mark it may read and per variant of
        that spell (a new target, when the copy may choose one; else the kept one's): the variant's
        target arcs and the spell's effects, not its card's own moves (a copy is not cast and goes
        to no zone, CR 707.10, 707.12). The copy resolves as the trigger does. With no kept spell
        it accepts, the trigger does nothing (no target, CR 603.3d)."""
        for place, (side, card, where, new_targets) in sorted(self.stack_copies.items()):
            marks: list[str] = []
            for mark, (_, _, variants, base) in sorted(groups.items()):
                definition = self.definitions.get(side, {}).get(str(base.card)) or {}
                if base.side != side or where and not self._matches(definition, where):
                    continue
                kept = mark.replace("held:", "kept:", 1)
                marks.append(kept)
                cast = {p for p, _, _ in self.listeners.get(f"spellCast:{side}", [])}
                effects = [(p, w) for p, w in base.outputs
                           if p.split("@", 1)[0] not in cast and not _card_move_place(p, side, str(base.card))]
                choices = [v for _, _, vs, b in groups.values() if b is base for v in vs] if new_targets else variants
                for v in {v.id: v for v in choices}.values():
                    copy = Transition(
                        f"trigger:{side}:{card}:copy~{v.id}~{kept}", "trigger", side, card,
                        f"{card} copies {v.label}",
                        inputs=[(place, const(1)), *_arc_difference(v.inputs, base.inputs)],
                        reads=[(kept, const(1)), *_arc_difference(v.reads, base.reads)],
                        guards=_guard_difference(v.guards, base.guards),
                        outputs=[*effects, *_arc_difference(v.outputs, base.outputs)],
                        transfers=list(v.transfers), resets=list(v.resets),
                        provenance={**v.provenance, "card": card, "copies": kept, "path": "copyStackItem"})
                    if not _no_op(copy):  # a copy that gives back all it takes (its own source
                        self.net.add(copy)  # flickered from where it is, for nothing): a cycle
            self.net.add(Transition(
                f"trigger:{side}:{card}:copy~none~{place}", "trigger", side, card, f"{card} has no spell to copy",
                inputs=[(place, const(1))], guards=[Guard(m, "<=", const(0)) for m in marks],
                provenance={"card": card, "path": "copyStackItem", "declined": True}))

    def stack_waits(self) -> None:
        """No step ends while a move of a player waits on the stack (CR 117.4, 500.2), whatever put
        it there: a held move (`held_targets`), a kept spell let go (`kept_spells`), a held
        activation (`held_activations`). Each `stack:{side}` lock guards every pass, so a waiting
        move none of whose resolutions can fire is a line that cannot go on, not a spell that
        stays on the stack, its effect never done, while the turn goes by."""
        locks = sorted(p for p in self.net.places if p.startswith("stack:"))
        if not locks:
            return
        for t in self.net.transitions.values():
            if t.kind != "pass":
                continue
            guarded = {g.place for g in t.guards if g.op == "<="}
            t.guards += [Guard(lock, "<=", const(0), ORDER) for lock in locks if lock not in guarded]

    def _retargets(self, retarget: Mapping[str, tuple[Transition, str]], originals: Mapping[str, Transition]) -> None:
        """An enter trigger whose first target left before it was put on the stack takes another
        (CR 603.3d): one choice of mine per target its card's variants name, the permanent already
        there. It is not optional while one is left (my passes wait for it); with none left, it
        is removed from the stack."""
        for again, (base, side) in retarget.items():
            variants = [t for tid, t in originals.items() if self.target_bases.get(tid) is base]
            places: list[str] = []
            for t in variants:
                taken = _arc_difference(t.inputs, base.inputs)
                read = _arc_difference(t.reads, base.reads)
                places += [p for p, _ in (*taken, *read) if p.split(":", 1)[0] in BATTLEFIELD_ZONES
                           and p.split(":", 2)[2:] == [str(t.provenance.get("target"))]]
                self.net.add(Transition(
                    f"{t.id}~retarget", "trigger", t.side, t.card, f"{t.label} (its trigger's new target)",
                    inputs=[(again, const(1)), *taken], reads=read, guards=_guard_difference(t.guards, base.guards),
                    outputs=_arc_difference(t.outputs, base.outputs), transfers=list(t.transfers),
                    resets=list(t.resets), provenance={**t.provenance, "retarget": again}))
            self.net.add(Transition(
                f"{base.id}~notarget", "trigger", side, base.card, f"{base.label}: its trigger has no target",
                inputs=[(again, const(1))], guards=[Guard(p, "<=", const(0)) for p in sorted(set(places))],
                provenance={"retarget": again}))
            for t in self.net.transitions.values():
                if t.kind == "pass" and t.side == side:
                    t.guards.append(Guard(again, "<=", const(0)))

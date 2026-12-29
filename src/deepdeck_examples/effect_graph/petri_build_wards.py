"""Net builder: a permanent whose opponents pay to target it (ward, CR 702.21; "whenever this creature becomes the
target of a spell an opponent controls, counter that spell unless that player discards a card").

Its trigger resolves before the spell or ability that targets it: so that move costs the payment as well. A player who
cannot pay does not have the move (the Engine offers it, and counters it: a cast for nothing is not in the net). A
trigger that must target there and is not paid for does nothing (`~unpaid`). A payment the net does not read is
reported, and the moves that would owe it are closed: never a target for free.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import replace
from typing import Any

from .petri_build_effects import _times
from .petri_build_lines import _targeting
from .petri_build_processes import ProcessesBuilder
from .petri_ir import ACTIVATED, SPELL, TRIGGERED, _counter_unless, _is_type
from .petri_kinds import lineage
from .petri_net import BIG_GUARD, Expr, Guard, Lin, Transition, const
from .petri_turn import life_payable


def wards(definition: Mapping[str, Any]) -> Iterator[tuple[Mapping[str, Any], frozenset[str]]]:
    """Each payment a card asks of the opponents who target it, and for which of their spells and abilities."""
    for rule in definition.get("rules") or []:
        if not isinstance(rule, Mapping):
            continue
        if rule.get("kind") in {"keywordAbility", "keywordAbilityGroup"} and not rule.get("condition"):
            for ability in rule.get("abilities") or [rule.get("ability") or {}]:
                if isinstance(ability, Mapping) and ability.get("kind") == "ward":
                    yield ability.get("cost") or {}, frozenset({SPELL, ACTIVATED, TRIGGERED})
        elif rule.get("kind") == "triggeredAbility" and (found := _counter_unless(rule)) is not None:
            yield found


class WardsBuilder(ProcessesBuilder):
    """The payments asked of who targets a permanent."""

    def targeting_paid(self) -> None:
        """Run once every targeted move is built, before the discards it asks for are made (`discard_requests`)."""
        for side in self.net.players:
            for name, definition in sorted(self.definitions[side].items()):
                own = {kind for (q, kind), info in self.net.kinds.items() if q == side and str(info.get("card") or kind) == name}
                for cost, watched in wards(definition):
                    self._ward(side, name, cost, watched, own, const(1))
        for side, source, rule in self.statics:
            for modifier in rule.get("modifiers") or []:
                if not isinstance(modifier, Mapping) or modifier.get("kind") != "grantWard":
                    continue
                objects = modifier.get("objects") or {}
                cost, any_of = modifier.get("cost") or {}, frozenset({SPELL, ACTIVATED, TRIGGERED})
                if rule.get("condition"):  # not read: owed as if it held, never a target for free
                    self.net.unclassified["ward:condition"] += 1
                if objects.get("kind") == "attachedPermanent":
                    for q, kinds, there in self._wearers(side, source):
                        self._ward(q, source, cost, any_of, kinds, there)
                    continue
                mine = (objects.get("controller") or {}).get("kind") in {"controllerOf", "you"}
                if objects.get("kind") != "self" and not (objects.get("kind") == "permanents" and mine):
                    self.net.unclassified["ward:granted"] += 1
                    continue
                given = {kind for (q, kind), info in self.net.kinds.items() if q == side and (
                    str(info.get("card") or kind) == source if objects["kind"] == "self" else
                    not (objects.get("excludeSource") and str(info.get("card") or kind) == source)
                    and self.kind_accepts(self.definition_of(side, kind, info), info, objects.get("where")))}
                self._ward(side, source, cost, any_of, given,
                           const(1) if objects["kind"] == "self" else self.on_battlefield(side, source))

    def _wearers(self, side: str, source: str) -> Iterator[tuple[str, set[str], Lin]]:
        """The creatures an Aura or Equipment of `side`'s may be on: whose, their kinds, and how many of it they wear.
        Which creature of a kind wears it is not told apart: each one of the kind is warded while one wears it."""
        extra = set((self.net.equipment.get((side, source)) or {}).get("keywords") or ())
        for place in sorted(self.net.places):
            if place.startswith(f"enchants:{side}:{source}:"):
                q, _, kind = place.removeprefix(f"enchants:{side}:{source}:").partition(":")
                yield q, {kind}, Lin(0.0, ((1.0, place, False),))
            elif place.startswith(f"carry:{side}:{source}:"):  # kept on the base kind, worn by it with what it gives
                kind = place.removeprefix(f"carry:{side}:{source}:")
                worn = {k for (q, k), info in self.net.kinds.items() if q == side and info.get("parents")
                        and lineage(k, info)[-1] == kind and extra <= set(info["keywords"])}
                yield side, {kind, *worn}, Lin(0.0, ((1.0, place, False),))

    def _ward(self, side: str, name: str, cost: Mapping[str, Any], watched: frozenset[str], kinds: set[str], times: Lin) -> None:
        """Every move of `side`'s opponent that targets one of `kinds` pays `cost`, `times` over (the copies in play of the
        permanent that gives the ward)."""
        q = _other_side(side)
        if self._ward_arcs(q, cost, times) is None:
            self.net.unclassified[f"ward:{cost.get('kind')}"] += 1
        for t in list(self.net.transitions.values()):
            aimed = next((k for k in self._aimed_at(t) if k in kinds), None)
            if t.side != q or aimed is None or self._stack_object(t) not in watched or not self._aims_at_kind(t, side, aimed):
                continue
            asks = [arc for arc in t.inputs if arc[0].startswith(("trig:", "retarget:"))]
            if t.kind == "trigger" and asks and f"{t.id}~unpaid" not in self.net.transitions:
                self.net.add(replace(
                    t, id=f"{t.id}~unpaid", label=f"{t.label} (countered: {name} is not paid)", inputs=asks, outputs=[], resets=[],
                    transfers=[], reads=list(t.reads), guards=list(t.guards), generic=None,
                    provenance={"card": t.card, "path": t.provenance.get("path"), "declined": True}))
            if not self._pays_ward(t, cost, times):  # not read: closed while the ward is there
                there = times.terms
                t.guards = [*t.guards, Guard(there[0][1], "<=", Lin(0.0, tuple((-c, p, h) for c, p, h in there[1:]), floor=-BIG_GUARD))
                            if there else Guard(f"perms:{side}", "<=", const(-1))]

    @staticmethod
    def _aimed_at(t: Transition) -> list[str]:
        return [str(k) for k in t.provenance.get("targets") or [t.provenance.get("target")]] \
            if t.kind in {"cast", "activate", "trigger"} else []

    def _stack_object(self, t: Transition) -> str:
        """What targets: the spell, an activated ability, or a triggered one (a permanent spell's enter trigger)."""
        if t.kind == "trigger" or "triggered" in _targeting(t):
            return TRIGGERED
        if t.kind == "activate":
            return ACTIVATED
        definition = self.definitions[str(t.side)].get(str(t.card)) or {}
        return SPELL if any(_is_type(definition, a) for a in ("Instant", "Sorcery", "Aura")) else TRIGGERED

    def _ward_arcs(self, q: str, cost: Mapping[str, Any], times: Lin) -> tuple[
            list[tuple[str, Expr]], tuple[str, Expr] | None, list[tuple[str, Expr]], list[Guard]] | None:
        """(what leaves, the generic mana, what comes, the guards) of the payment by `q`, or None when it is not read."""
        kind = cost.get("kind")
        if kind == "payMana" and "{X}" not in str(cost.get("manaCost")):
            arcs, generic = self.mana_cost_arcs(q, cost.get("manaCost"))
            asked = (generic[1].constant() or 0.0) if generic is not None else 0.0
            return [(p, _times(times, w.constant() or 0.0)) for p, w in arcs], (q, _times(times, asked)) if asked else None, [], []
        if kind == "payLife" and (cost.get("amount") or {}).get("kind") == "integer":
            amount = _times(times, float(cost["amount"]["value"]))
            return [], None, [(f"lifeLost:{q}", amount)], life_payable(q, [amount])
        if kind == "discardCard" and not cost.get("where") and times == const(1):
            return [], None, [(self.net.place(f"discardReq:{q}", "rule", q), const(1))], []
        if kind == "costSequence":
            parts = [self._ward_arcs(q, c, times) for c in cost.get("costs") or [] if c.get("kind") in {"payMana", "payLife"}]
            read = [part for part in parts if part is not None]
            mana = [part[1] for part in read if part[1] is not None]
            if not read or len(read) != len(cost.get("costs") or []) or len(mana) > 1:
                return None
            return ([a for part in read for a in part[0]], mana[0] if mana else None,
                    [a for part in read for a in part[2]], [g for part in read for g in part[3]])
        return None

    def _pays_ward(self, t: Transition, cost: Mapping[str, Any], times: Lin) -> bool:
        """The payment added to `t`; False, and nothing added, when it is not read."""
        q = str(t.side)
        found = self._ward_arcs(q, cost, times)
        if found is None:
            return False
        inputs, generic, outputs, guards = found
        if generic is not None:
            asked, own = generic[1], t.generic[1] if t.generic is not None else const(0)
            if not isinstance(own, Lin) or not isinstance(asked, Lin):
                self.net.unclassified["ward:cost"] += 1
                return False
            t.generic = (q, Lin(own.const + asked.const, (*own.terms, *asked.terms), floor=own.floor + asked.const))
        t.inputs = [*t.inputs, *inputs]
        t.outputs = [*t.outputs, *outputs]
        t.guards = [*t.guards, *guards]
        if cost.get("kind") == "discardCard":  # one more card in hand than the move takes from it
            taken = sum(w.constant() or 0.0 for p, w in t.inputs if p == f"hand:{q}")
            t.guards = [*t.guards, Guard(f"hand:{q}", ">=", const(taken + 1))]
        t.provenance = {**t.provenance, "warded": str(cost.get("kind"))}
        return True


def _other_side(side: str) -> str:
    return "opponent" if side == "me" else "me"

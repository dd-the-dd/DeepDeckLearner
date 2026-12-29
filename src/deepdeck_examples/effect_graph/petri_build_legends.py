"""Net builder: the legend rule (CR 704.5j).

A player who controls two or more legendary permanents with the same name keeps one, their choice; the others go to
their owners' graveyards, as a state-based action. The permanents of one name a player may control are a group: a
card, or every creature kind it is (a derived kind, a stolen one, a token copy that stayed legendary).

A move that puts a copy in while another is there marks where it arrived (`legendIn:<zone place>`) and what counters
it brought (`legendWith:<counter place>`): the net's counters are the card's, not one copy's. Then either the newcomer
leaves with what it brought, or an older one leaves with all the rest. Where neither copy has anything of its own, the
better placed one stays at once: ready rather than just arrived, just arrived rather than tapped. Otherwise it is
their controller's choice (`owes`): nobody has priority before it is made.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from .petri_build_core import BuilderCore
from .petri_ir import _is_type
from .petri_kinds import UNKNOWN_KINDS, in_play_places, owner_of
from .petri_net import BIG_GUARD, ORDER, Expr, Guard, Least, Lin, Transition, const, tokens
from .petri_zones import IDLE_ZONES, PRIORITY_MOVES

Json = Mapping[str, Any]
CREATURE_COUNTERS = ("ctr", "mctr")
CREATURE_MARKS = ("dmg", "dmgEach", "boostEot", "toughEot")
"""What a creature has until end of turn, or until its damage is removed."""
BONUSES = ("boost", "tough")
ARRIVED = ("new", "bf", "tapped")
LEAVES_FROM = ("tapped", "new", "done", "atk", "bf")
"""Where an older copy may leave from, the least useful first. One that blocks or is blocked stays."""


def is_legendary(definition: Json) -> bool:
    front = str(definition.get("typeLine") or "").split(" // ")[0]
    return "Legendary" in front.split("—")[0].split()


@dataclass
class Legend:
    """The permanents of one name `side` may control."""

    side: str
    name: str
    definition: Json
    kinds: list[str] = field(default_factory=list)

    def of(self, place: str) -> str | None:
        """The kind of a place of an idle zone of the group; None for another place."""
        zone, _, rest = place.partition(":")
        return rest[len(self.side) + 1:] if zone in IDLE_ZONES and rest.startswith(f"{self.side}:") and \
            rest[len(self.side) + 1:] in self.kinds else None


class LegendsBuilder(BuilderCore):
    """The legend rule (the module's docstring)."""

    legends: list[Legend]
    legend_swaps: dict[str, tuple[list[str], str]]
    """Per move where an older copy leaves for the newcomer: the counter places that empty, and its `side:kind`."""
    legend_plain: dict[str, tuple[str, str]]
    """The moves made at once while neither copy has anything of its own, with the kinds of both."""
    legend_choices: dict[str, tuple[str, str | None]]
    """Their controller's choices: the newcomer's kind, and that of the older one that leaves (None: the newcomer does)."""

    def _permanent_of(self, side: str, kind: str, info: Json) -> tuple[str, Json] | None:
        """The name and the definition of the card a creature of `kind` is: the face it shows, a stolen one's in its
        owner's list."""
        if info.get("notLegendary") or any((self.net.kinds.get((side, p)) or {}).get("notLegendary") for p in info.get("parents") or ()):
            return None
        root = str((info.get("parents") or (info.get("base") or kind,))[-1])
        root = str((self.net.kinds.get((side, root)) or {}).get("base") or root)
        cards = self.definitions.get(owner_of(side, kind), {})
        for name in (root.removeprefix("stolen:"), str(info.get("card") or "")):
            if (definition := cards.get(name)) is not None:
                return name, definition
        return None

    def _groups(self) -> list[Legend]:
        found: dict[tuple[str, str], Legend] = {}
        for side in self.net.players:
            for name, definition in sorted(self.definitions.get(side, {}).items()):
                if is_legendary(definition) and not _is_type(definition, "Creature") and f"bf:{side}:{name}" in self.net.places \
                        and not _is_type(definition, "Instant") and not _is_type(definition, "Sorcery"):
                    found[side, name] = Legend(side, name, definition, [name])
        for (side, kind), info in sorted(self.net.kinds.items()):
            shown = None if kind in UNKNOWN_KINDS else self._permanent_of(side, kind, info)
            if shown is not None and is_legendary(shown[1]):
                group = found.setdefault((side, shown[0]), Legend(side, shown[0], shown[1]))
                if kind not in group.kinds:
                    group.kinds.append(kind)
        return list(found.values())

    def _there(self, group: Legend) -> list[str]:
        """Every place a permanent of the group is in while on the battlefield."""
        out: list[str] = []
        for kind in group.kinds:
            out += in_play_places(self.net, group.side, kind) if (group.side, kind) in self.net.kinds else \
                [p for zone in IDLE_ZONES if (p := f"{zone}:{group.side}:{kind}") in self.net.places]
        return list(dict.fromkeys(out))

    def _waived(self, group: Legend) -> list[Guard]:
        """No "the legend rule doesn't apply" for the group is in play (`legendRuleDoesNotApply`)."""
        out: list[Guard] = []
        for side, source, rule in self.statics:
            for modifier in rule.get("modifiers") or []:
                kind = modifier.get("kind") if isinstance(modifier, Mapping) else None
                if kind not in {"legendRuleDoesNotApply", "ignoreLegendRuleForSubtype"}:
                    continue
                objects = modifier.get("objects") or {}
                who = (objects.get("controller") or {}).get("kind")
                mine = kind == "ignoreLegendRuleForSubtype" or who in {"controllerOf", "you"}
                where = {"kind": "subtypeContains", "value": modifier.get("subtype")} if modifier.get("subtype") else objects.get("where")
                if mine and side != group.side or who in {"opponentsOf", "opponent"} and side == group.side or \
                        where and not self._matches(group.definition, where):
                    continue
                kinds = [k for (q, k), info in self.net.kinds.items() if q == side and info.get("card") == source] or [source]
                there = self._there(Legend(side, source, {}, kinds))
                if there:
                    out.append(_at_most(there, 0))
        return out

    def _counters(self, group: Legend, kind: str) -> list[str]:
        """The places of what one copy may have of its own: counters, loyalty, damage, a bonus until end of turn."""
        card = str((self.net.kinds.get((group.side, kind)) or {}).get("card") or kind)
        named = [f"{p}:{group.side}:{n}" for p in ("loyalty", "loyaltyKnown", "echo") for n in dict.fromkeys((group.name, card))]
        of_kind = [f"{p}:{group.side}:{kind}" for p in (*CREATURE_COUNTERS, *CREATURE_MARKS)]
        return [p for p in (*sorted(p for p in self.net.places if p.startswith((f"pctr:{group.side}:{card}:", f"lore:{group.side}:{card}:"))), *named, *of_kind)
                if p in self.net.places]

    def legend_rule(self) -> None:
        """The state-based action, for each group. Run once every kind and the combat exist, before the passes that
        read what each move takes off the battlefield."""
        self.legends, self.legend_swaps, self.legend_plain, self.legend_choices = self._groups(), {}, {}, {}
        for group in self.legends:
            there = self._there(group)
            several = _at_least(there, 2)
            owed = self.net.place(f"owed:legend:{group.side}", "rule", group.side)
            free = self._waived(group)
            marks = [self.net.place(f"legendIn:{zone}:{group.side}:{kind}", "rule", group.side)
                     for kind in group.kinds for zone in ARRIVED if f"{zone}:{group.side}:{kind}" in self.net.places]
            for mark in marks:
                self._newcomer(group, mark, there, [several, *free], owed)
                for i, guard in enumerate([_at_most(there, 1), *(Guard(g.place, ">=", _more(g)) for g in free)]):
                    self.net.add(Transition(
                        f"{mark}:alone{i or ''}", "clear", group.side, group.name, f"{group.name} is the only one, or may be several",
                        urgent=True, inputs=[(mark, tokens(mark)), (owed, tokens(mark))],
                        guards=[Guard(mark, ">=", const(1)), guard]))
            # several with no newcomer (a card that became a copy, a control change, a permission that ended)
            for zone in LEAVES_FROM:
                for kind in group.kinds:
                    if f"{zone}:{group.side}:{kind}" in self.net.places:
                        self.net.add(self._leaves(group, f"{zone}:{group.side}:{kind}", "", urgent=True,
                                                  guards=[several, *free, Guard(owed, "<=", const(0)), *(
                                                      Guard(p, "<=", const(0)) for p in marks)]))

    def _leaves(self, group: Legend, place: str, tag: str, *, urgent: bool, guards: list[Guard],
                inputs: tuple[tuple[str, Expr], ...] = (), outputs: tuple[tuple[str, Expr], ...] = (),
                resets: tuple[str, ...] = (), provenance: Json | None = None) -> Transition:
        """The copy at `place` goes to its owner's graveyard."""
        zone, side, kind = place.split(":", 2)
        info = self.net.kinds.get((side, kind))
        count: list[tuple[str, Expr]] = [(f"perms:{side}", Least(const(1), tokens(f"perms:{side}")))]
        if info is not None:
            count.append((f"creatures:{side}", Least(const(1), tokens(f"creatures:{side}"))))
        token = info.get("token") if info is not None else kind in self.pieces[side]
        owner, card = owner_of(side, kind), str((info or {}).get("card") or kind)
        grave: list[tuple[str, Expr]] = [] if token else [(f"gy:{owner}", const(1)), (f"gy:{owner}:{card}", const(1))]
        return Transition(
            f"legend:{side}:{kind}@{zone}{tag}", "fall" if urgent else "trigger", side, card,
            f"{group.name} leaves ({'the legend rule' if not tag else 'the new one stays' if ':old' in tag else 'the one there stays'})",
            urgent=urgent, inputs=[(place, const(1)), *count, *inputs], outputs=[*grave, *outputs], guards=guards,
            resets=list(resets), provenance={"card": card, "legend": group.name, **(provenance or {})})

    def _newcomer(self, group: Legend, mark: str, there: list[str], guards: list[Guard], owed: str) -> None:
        """A copy arrived at the place `mark` names: it leaves, or an older one does."""
        place = mark.split(":", 1)[1]
        zone, side, kind = place.split(":", 2)
        taken: tuple[tuple[str, Expr], ...] = ((mark, const(1)), (owed, const(1)))
        kept = f":new@{zone}"
        # the newcomer leaves with what it brought: at once when an older one is at least as well placed and neither
        # has anything of its own, or when no other may leave (`legend_arrivals` writes these conditions)
        ready = [place, *(p for k in group.kinds if (p := f"bf:{side}:{k}") != place)]
        if zone == "tapped":
            ready += [f"new:{side}:{k}" for k in group.kinds]
        for i, other in enumerate(p for p in ready if p in there):
            t = self.net.add(self._leaves(group, place, f"{kept}#{i}", urgent=True, inputs=taken, guards=[
                *guards, Guard(other, ">=", const(2 if other == place else 1))]))
            self.legend_plain[t.id] = (kind, other.split(":", 2)[2])
        movable = {f"{z}:{side}:{k}" for z in LEAVES_FROM for k in group.kinds}
        fixed = [p for p in there if p not in movable] + sorted(
            p for p in self.net.places if p.startswith(f"carry:{side}:{group.name}:"))
        for i, other in enumerate(fixed):
            self.net.add(self._leaves(group, place, f"{kept}!{i}", urgent=True, inputs=taken,
                                      guards=[*guards, Guard(other, ">=", const(1))]))
        # an older one leaves, and what is left is what the newcomer has
        for z in LEAVES_FROM:
            for old in group.kinds:
                other = f"{z}:{side}:{old}"
                if other not in there:
                    continue
                t = self.net.add(self._leaves(
                    group, other, f":old@{zone}:{kind}", urgent=False, inputs=taken, provenance={"owes": owed},
                    guards=[*guards, *([Guard(other, ">=", const(2))] if other == place else []),
                            *(Guard(p, "<=", const(0)) for p in fixed)]))
                self.legend_choices[t.id] = (kind, old)
                if z == "tapped" and zone != "tapped":
                    t = self.net.add(self._leaves(group, other, f":old@{zone}:{kind}#", urgent=True, inputs=taken, guards=[
                        *guards, *(Guard(p, "<=", const(0)) for p in fixed)]))
                    self.legend_plain[t.id] = (kind, old)
        t = self.net.add(self._leaves(group, place, kept, urgent=False, inputs=taken, guards=list(guards), provenance={"owes": owed}))
        self.legend_choices[t.id] = (kind, None)

    def _once(self, group: Legend) -> list[str]:
        return [p for p in (f"once:{group.side}:{group.name}",) if p in self.net.places]

    def _conditions(self, group: Legend) -> None:
        """What the moves of the group ask of the counters, once every counter place is known."""
        side, once = group.side, self._once(group)
        own = {kind: self._counters(group, kind) for kind in group.kinds}
        choice = bool(once or any(own.values()) or any((side, k) in self.net.kinds for k in group.kinds)
                      or any(p.startswith(f"carry:{side}:{group.name}:") for p in self.net.places))
        for t in [t for t in self.net.transitions.values() if t.provenance.get("legend") == group.name and t.side == side]:
            if t.id in self.legend_plain:
                counters = list(dict.fromkeys(p for kind in self.legend_plain[t.id] for p in own[kind]))
                t.guards += [*(Guard(p, ">=", const(1)) for p in once), *(Guard(p, "<=", const(0)) for p in counters), *(
                    Guard(p, ">=", const(0)) for p in counters if p.startswith(("boostEot:", "toughEot:")))]
            elif t.id in self.legend_choices:
                kind, old = self.legend_choices[t.id]
                if not choice:
                    del self.net.transitions[t.id]
                elif old is not None:
                    gone = [p for p in own[old] if old == kind or not p.endswith(f":{side}:{old}")]
                    t.resets += [*gone, *once]
                    t.outputs += [(p, const(1)) for p in once]
                    self.legend_swaps[t.id] = (gone, f"{side}:{old}")

    def legend_arrivals(self) -> None:
        """Mark each copy a move puts in while another is there, with the counters it brings, and hold every step and
        every move until a choice between them is made. Run once every move is built."""
        seen: set[str] = set()
        brought: dict[str, set[str]] = {}
        for group in self.legends:
            self._conditions(group)
            there = set(self._there(group))
            for t in self.net.transitions.values():
                if t.provenance.get("legend") or t.kind == "pass":
                    continue
                entering = [(p, w) for p, w in t.outputs if group.of(p) is not None]
                if not entering or any(p in there for p, _ in t.inputs):
                    continue
                while_there = Lin(0.0, tuple((BIG_GUARD, p, False) for p in sorted(there)))
                for place, w in entering:
                    amount: Expr = Least(w, while_there)
                    mark = f"legendIn:{place}"
                    seen.add(mark)
                    t.outputs += [(mark, amount), (f"owed:legend:{group.side}", amount)]
                    own = {*self._counters(group, str(group.of(place))), *(
                        f"{b}:{group.side}:{group.of(place)}" for b in (*BONUSES, "loose"))}
                    for p, n in list(t.outputs):
                        if p in own and (n.constant() or 0.0) >= 0:
                            fresh = self.net.place(f"legendWith:{p}", "rule", group.side, conserved=False)
                            brought.setdefault(mark, set()).add(p)
                            t.outputs.append((fresh, Least(n, while_there)))
        for t in list(self.net.transitions.values()):
            marked = next((p for p, _ in t.inputs if p.startswith("legendIn:")), None)
            if marked is None:
                continue
            if marked not in seen:
                del self.net.transitions[t.id]
                continue
            counted = brought.get(marked, set())
            t.resets = [*t.resets, *(f"legendWith:{p}" for p in sorted(counted))]
            if t.id in self.legend_swaps:
                t.outputs = [*t.outputs, *self._newcomers_own(t.id, counted)]
            elif ":new@" in t.id:
                t.outputs = [*t.outputs, *((p, Lin(0.0, ((-1.0, f"legendWith:{p}", False),), floor=-BIG_GUARD)) for p in sorted(counted))]
        self._legends_first()

    def _newcomers_own(self, swap: str, fresh: set[str]) -> list[tuple[str, Expr]]:
        """What the card holds once the older copy is gone: the newcomer's counters, and a size without the others."""
        gone, body = self.legend_swaps[swap]
        out: list[tuple[str, Expr]] = [(p, tokens(f"legendWith:{p}")) for p in gone if p in fresh]
        lost: list[tuple[float, str, bool]] = []
        for sign, held in ((-1.0, f"ctr:{body}"), (1.0, f"mctr:{body}")):
            if held in gone:
                lost.append((sign, held, False))
                if held in fresh:
                    lost.append((-sign, f"legendWith:{held}", False))
        return out + [(f"{bonus}:{body}", Lin(0.0, tuple(lost), floor=-BIG_GUARD)) for bonus in BONUSES if lost]

    def _legends_first(self) -> None:
        waits = [Guard(owed, "<=", const(0), ORDER) for owed in sorted({str(t.provenance["owes"]) for t in self.net.transitions.values()
                                                                       if t.provenance.get("legend") and t.provenance.get("owes")})]
        for t in self.net.transitions.values() if waits else ():
            if t.kind == "pass" or t.kind in PRIORITY_MOVES and t.side is not None:
                t.guards.extend(waits)


def _at_least(places: list[str], n: int) -> Guard:
    return Guard(places[0], ">=", Lin(float(n), tuple((-1.0, p, False) for p in places[1:]), floor=-BIG_GUARD))


def _at_most(places: list[str], n: int) -> Guard:
    return Guard(places[0], "<=", Lin(float(n), tuple((-1.0, p, False) for p in places[1:]), floor=-BIG_GUARD))


def _more(guard: Guard) -> Expr:
    """The least that breaks a guard `<=` on whole numbers."""
    rhs = guard.rhs
    assert isinstance(rhs, Lin)
    return replace(rhs, const=rhs.const + 1)

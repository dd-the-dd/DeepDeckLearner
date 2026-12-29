"""Net builder: what a permanent forbids or asks for while it is on the battlefield (CR 604.2, 611.3a): no second spell
in a turn, no activated ability of an artifact, no spell from a graveyard, sorcery timing, a cost made larger.

Such a static reads the board: `inPlay:side:card` (or `ready:side:card`, untapped) stands in a guard or in a cost for
the copies of the card on the battlefield, and becomes their places once every kind is known (`sources_in_play`). So it
holds for each player it names as long as one copy is there, in whatever zone of combat, a second copy forbids nothing
more, and it ends as the last one leaves or loses its abilities (`blank` kinds).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from .graph import other
from .petri_build_statics import IN_PLAY, READY
from .petri_build_wards import WardsBuilder
from .petri_ir import _is_type, _mana_value
from .petri_kinds import in_play_places
from .petri_net import BIG_GUARD, Expr, Guard, Least, Lin, Transition, Unless, const, tokens
from .petri_zones import STEPS, phase_place, sorcery_window

FAMILY = "prohibition"
ZONES = {"hand": "hand", "graveyard": "gy", "library": "lib", "exile": "exile"}


class LocksBuilder(WardsBuilder):
    """The prohibitions of statics, on the moves they close."""

    def locks(self) -> None:
        """Put each prohibition (`bans`) on the casts, activations and arrivals it names. Run once every move is built."""
        for kind, there, side, modifier in self.bans:
            player = (modifier.get("players") or modifier.get("player") or {}).get("kind")
            sides = [other(side)] if player in {"opponentsOf", "opponent"} else [side] if player in {"controllerOf", "you"} \
                else list(self.net.players)
            for t in list(self.net.transitions.values()):
                if t.side in sides or kind.startswith(("prohibitEnter", "prohibitUncast")):
                    self._lock(t, kind, there, side, modifier)

    def _lock(self, t: Transition, kind: str, there: str, side: str, modifier: Mapping[str, Any]) -> None:
        if kind == "prohibitActivation":
            abilities = modifier.get("abilities") or {}
            whose = (abilities.get("sourceController") or {}).get("kind")
            if t.kind not in {"activate", "mana"} or t.card is None or t.provenance.get("convoke") or \
                    whose in {"opponentsOf", "opponent"} and t.side == side or whose == "controllerOf" and t.side != side or \
                    t.kind == "mana" and "isManaAbility" in repr(abilities.get("where")):
                return
            source = self._source_of(t)
            where = abilities.get("sourceWhere") or (abilities.get("sources") or {}).get("where")
            if source is not None and self._matches(source, where):
                t.guards = [*t.guards, Guard(there, "<=", const(0), FAMILY)]
            return
        if kind in {"prohibitEnterBattlefieldFromZones", "prohibitUncastBattlefieldEntry"}:
            zones = [ZONES[z] for z in modifier.get("zones") or ZONES if z in ZONES]
            if any(self._matches(d, modifier.get("where")) for d in self._put_there(t, zones)):
                self._stays(t, there)
            return
        if t.kind != "cast" or t.card is None:
            return
        spell = self.definitions[str(t.side)].get(t.card)
        if spell is None or _is_type(spell, "Land"):
            return
        where, more = _board_test(modifier.get("where"))
        if where is not None and not self._matches(spell, where):
            return
        if kind == "prohibitCast":
            if more:  # "with mana value greater than the number of lands that player controls"
                value = _mana_value(spell) + str(spell.get("manaCost") or "").count("{X}") * float(t.provenance.get("x") or 0)
                t.guards = [*t.guards, Guard(f"lands:{t.side}", ">=", Least(const(value), tokens(there, BIG_GUARD)), FAMILY)]
                return
            whose = (modifier.get("duringTurnOf") or {}).get("kind")
            lifted = tuple((float(BIG_GUARD), self.net.place(phase_place(q, step), "phase", q), False) for q in self.net.players
                           if q != side for step in STEPS) if whose == "controllerOf" else ()
            t.guards = [*t.guards, Guard(there, "<=", Lin(0.0, lifted), FAMILY)]
        elif kind == "castLimitPerTurn":
            most = float((modifier.get("maximum") or {}).get("value") or 0)
            cast = self.count_casts(str(t.side), "turn", modifier.get("where"))
            if not any(p == cast for p, _ in t.outputs):  # (a cast built after the others)
                t.outputs = [*t.outputs, (cast, const(1))]
            t.guards = [*t.guards, Guard(cast, "<=", Lin(most - 1 + BIG_GUARD, ((-float(BIG_GUARD), there, False),), floor=most - 1),
                                         FAMILY)]
        elif kind == "prohibitCastFromZones":
            zones = modifier.get("zones") or []
            named = {ZONES.get(str(z)) for z in (zones.get("zones") or [] if isinstance(zones, Mapping) else zones)}
            came = next((p.split(":", 1)[0] for p, _ in t.inputs if p.split(":", 1)[0] in ZONES.values()), None)
            if came is not None and (came in named) != isinstance(zones, Mapping):
                t.guards = [*t.guards, Guard(there, "<=", const(0), FAMILY)]
        elif kind == "castOnlyAtSorceryTiming":
            t.guards = [*t.guards, Guard(there, "<=", Lin(0.0, ((float(BIG_GUARD), sorcery_window(str(t.side)), False),)), FAMILY)]
        elif kind == "minimumCastingMana":
            self._at_least(t, there, float((modifier.get("amount") or {}).get("value") or 0))

    def _at_least(self, t: Transition, there: str, least: float) -> None:
        """"Each spell that would cost less than three mana to cast costs three": a cast of its own while it holds."""
        pips = sum(w.constant() or 0.0 for p, w in t.inputs if p == f"mana:{t.side}")
        cost = t.generic[1] if t.generic is not None else const(0)
        if not isinstance(cost, Lin):
            self.net.unclassified["cost:minimumCastingMana"] += 1
            return
        if cost.constant() is not None and pips + (cost.constant() or 0.0) >= least:
            return
        self.net.add(replace(
            t, id=f"{t.id}@atLeast", inputs=list(t.inputs), reads=list(t.reads), outputs=list(t.outputs), resets=list(t.resets),
            transfers=list(t.transfers), guards=[*t.guards, Guard(there, ">=", const(1))], provenance=dict(t.provenance),
            generic=(str(t.side), replace(cost, floor=max(cost.floor, least - pips)))))
        t.guards = [*t.guards, Guard(there, "<=", const(0), FAMILY)]

    def _source_of(self, t: Transition) -> Mapping[str, Any] | None:
        """The permanent whose ability a move activates; None for one that is not on the battlefield (cycling)."""
        side, held = str(t.side), str(t.provenance.get("grantedTo") or t.provenance.get("sourceKind") or t.card)
        card = str((self.net.kinds.get((side, held)) or {}).get("card") or held)
        used = {p for p, _ in (*t.inputs, *t.reads)}
        if used & {f"hand:{side}:{t.card}", f"gy:{side}:{t.card}"} and not t.provenance.get("grantedTo") and \
                not used & {f"{zone}:{side}:{t.card}" for zone in ("bf", "tapped", "new")}:
            return None
        return self.definitions.get(side, {}).get(card)

    def _put_there(self, t: Transition, zones: Sequence[str]) -> list[Mapping[str, Any]]:
        """The cards a move puts onto the battlefield from one of these zones, but the spell it casts."""
        out = []
        for place, _ in t.inputs:
            zone, _, rest = place.partition(":")
            owner, _, card = rest.partition(":")
            if zone not in zones or not card or t.kind == "cast" and card == t.card:
                continue
            definition = self.definitions.get(owner, {}).get(card)
            arrives = any(p.startswith((f"bf:{q}:", f"new:{q}:", f"tapped:{q}:", f"atk:{q}:")) and
                          str((self.net.kinds.get((q, p.split(":", 2)[2])) or {}).get("card") or p.split(":", 2)[2]) == card
                          for q in self.net.players for p, _ in t.outputs)
            if definition is not None and arrives:
                out.append(definition)
        return out

    def _stays(self, t: Transition, there: str) -> None:
        """A move that would put such a card there is not made; one that waits to be answered does nothing instead."""
        waiting = [(p, w) for p, w in t.inputs if p.startswith(("trig:", "stack:", "pick:", "owed"))]
        if waiting:
            self.net.add(Transition(f"{t.id}@stays", t.kind, t.side, t.card, f"{t.label} (nothing enters)", inputs=waiting,
                                    guards=[Guard(there, ">=", const(1))], provenance={**t.provenance, "declined": True}))
        t.guards = [*t.guards, Guard(there, "<=", const(0), FAMILY)]

    def sources_in_play(self) -> None:
        """Replace `inPlay:side:card` and `ready:side:card` by the places its copies on the battlefield are in."""
        found: dict[str, tuple[str, ...]] = {}

        def places(marker: str) -> tuple[str, ...]:
            if marker not in found:
                word, side, name = marker.split(":", 2)
                kinds = [kind for (q, kind), info in self.net.kinds.items()
                         if q == side and not info.get("blank") and str(info.get("card") or kind) == name] or [name]
                zones = [p for kind in kinds for p in in_play_places(self.net, side, kind)]
                zones += [p for p in (f"tapped:{side}:{name}", f"new:{side}:{name}") if p in self.net.places]
                found[marker] = tuple(self.net.place(p, "card", side) for p in dict.fromkeys(zones)
                                      if word == IN_PLAY or p.startswith(("bf:", "new:", "blocking:")))
            return found[marker]

        def asked(place: str) -> bool:
            return place.startswith((f"{IN_PLAY}:", f"{READY}:"))

        def read(expr: Any) -> Any:
            if isinstance(expr, Lin) and any(asked(p) for _, p, _ in expr.terms):
                return replace(expr, terms=tuple((c, q, h) for c, p, h in expr.terms for q in (places(p) if asked(p) else (p,))))
            if isinstance(expr, Least):
                return Least(read(expr.a), read(expr.b))
            return Unless(expr.place, read(expr.inner)) if isinstance(expr, Unless) else expr

        def arcs(held: list[tuple[str, Expr]]) -> list[tuple[str, Expr]]:
            return [(p, read(w)) for p, w in held]

        for t in list(self.net.transitions.values()):
            t.inputs, t.outputs = arcs(t.inputs), arcs(t.outputs)
            if t.generic is not None:
                t.generic = (t.generic[0], read(t.generic[1]))
            for n, guard in enumerate(t.guards):
                if asked(guard.place):
                    first, *rest = places(guard.place)
                    rhs = read(guard.rhs)
                    t.guards[n] = Guard(first, guard.op, Lin(rhs.const, (*rhs.terms, *((-1.0, p, False) for p in rest)),
                                                             floor=-float(BIG_GUARD)), guard.family)
                else:
                    guard.rhs = read(guard.rhs)


def _board_test(where: Any) -> tuple[Any, bool]:
    """A spell filter without its comparison with the caster's lands (asked as the spell is cast), and whether it had one."""
    parts = where.get("operands") or [] if isinstance(where, Mapping) and where.get("kind") == "and" else [where]
    live = [p for p in parts if isinstance(p, Mapping) and p.get("kind") == "compare" and p.get("operator") == ">" and
            (p.get("left") or {}).get("kind") == "manaValueOf" and (p.get("right") or {}).get("kind") == "countPermanents" and
            p["right"].get("where") == {"kind": "cardTypeContains", "value": "Land"}]
    if len(live) != 1:
        return where, False
    return {"kind": "and", "operands": [p for p in parts if p is not live[0]]}, True

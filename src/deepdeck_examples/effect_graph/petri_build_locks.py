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
from .petri_ir import _free_lock, _is_type, _mana_value
from .petri_kinds import in_play_places
from .petri_net import (
    BIG_GUARD,
    ORDER,
    Expr,
    Guard,
    Least,
    Lin,
    Transition,
    Unless,
    const,
    paid_first,
    tokens,
)
from .petri_zones import PRIORITY_MOVES, STEPS, phase_place, sorcery_window

FAMILY = "prohibition"
ZONES = {"hand": "hand", "graveyard": "gy", "library": "lib", "exile": "exile"}


class LocksBuilder(WardsBuilder):
    """The prohibitions of statics, on the moves they close."""

    def locks(self) -> None:
        """Put each prohibition (`bans`) on the casts, activations and arrivals it names. Run once every move is built."""
        for kind, there, side, modifier in self.bans:
            sides = self._whose(side, modifier)
            for t in list(self.net.transitions.values()):
                if t.side in sides or kind.startswith(("prohibitEnter", "prohibitUncast")):
                    self._lock(t, kind, there, side, modifier)

    def free_locks(self) -> None:
        """"If no mana was spent to cast it, counter that spell" (`_free_lock`): a cast that spends none is not made while
        such a permanent is there. It would only be lost: the casts made for what they trigger are left out, as under
        Chalice (`counter_locks`). Run once each cast has its cost, taxes included."""
        for side in self.net.players:
            for name, definition in sorted(self.definitions[side].items()):
                for rule in definition.get("rules") or []:
                    asked = _free_lock(rule) if isinstance(rule, Mapping) else None
                    if asked is None:
                        continue
                    self.net.families[f"counter:{asked}ManaSpent"] += 1
                    casters = [other(side)] if rule["event"].get("opponentOfSourceController") else \
                        list(self.net.players) if rule["event"].get("anyPlayer") else self.event_sides(rule["event"], side)
                    for t in list(self.net.transitions.values()):
                        if t.side in casters:
                            self._counter_free(t, f"{IN_PLAY}:{side}:{name}", asked)

    def _counter_free(self, t: Transition, there: str, asked: str) -> None:
        if t.kind != "cast":
            if any(p == f"storm:{t.side}" for p, _ in t.outputs):  # a spell cast by what another one does
                self.net.unclassified["counter:manaSpent:castByAnEffect"] += 1
            return
        spell = self.definitions[str(t.side)].get(str(t.card))
        if spell is None or _is_type(spell, "Land") or "cantBeCountered" in repr(spell.get("rules")):
            return
        paid = {f"mana:{t.side}:{c}" for c in "WUBRG"} if asked == "colored" else {f"mana:{t.side}"}
        pips = [w for p, w in t.inputs if p in paid]
        cost = t.generic[1] if t.generic is not None else const(0)
        if any((w.constant() or 0.0) > 0 for w in pips) or asked == "any" and (cost.constant() or 0.0) > 0:
            return
        none = Guard(there, "<=", const(0), FAMILY)
        if any(w.constant() is None for w in pips) or not isinstance(cost, Lin) or asked == "colored" and cost.constant() is None:
            self.net.unclassified["counter:manaSpent:amount"] += 1
            return
        if asked == "any":  # a cost that depends on the board counts as it is
            least = float(BIG_GUARD)
            t.guards = [*t.guards, none if cost.constant() is not None else Guard(there, "<=", Lin(
                cost.const * least, tuple((k * least, p, False) for k, p, _ in cost.terms), floor=cost.floor * least), FAMILY)]
            return
        for color in "WUBRG" if (cost.constant() or 0.0) > 0 else "":  # a generic cost, paid with a colour
            if (way := paid_first(t, color)) is not None:
                self.net.add(replace(way, id=f"{t.id}@with{color}", guards=[*way.guards, Guard(there, ">=", const(1))]))
        t.guards = [*t.guards, none]

    def _whose(self, side: str, modifier: Mapping[str, Any]) -> list[str]:
        """The players a static of `side`'s names, every one when it names none."""
        player = (modifier.get("players") or modifier.get("player") or {}).get("kind")
        return [other(side)] if player in {"opponentsOf", "opponent"} else [side] if player in {"controllerOf", "you"} \
            else list(self.net.players)

    def untap_locks(self) -> None:
        """What an untap step leaves tapped (CR 502.3): the permanents a static names ("Islands don't untap during their
        controllers' untap steps"), and all but N of those it limits ("players can't untap more than one land"), the
        ones that untap chosen by their controller (`untapOwed:side:card`) before the step ends."""
        limited: set[tuple[str, str]] = set()
        for q in self.net.players:
            steps = [t for t in self.net.transitions.values() if t.kind == "pass" and any(p == phase_place(q, "untap") for p, _ in t.outputs)]
            held: dict[str, list[str]] = {}
            for kind, there, _, _, _, modifier in self.holds:
                if kind == "doesNotUntap":
                    for k in self._tappable(q, (modifier.get("objects") or {}).get("where")):
                        held.setdefault(k, []).append(there)
            owed: list[str] = []
            free = dict(held)
            for kind, there, side, name, _, modifier in self.holds:
                if kind != "untapLimitPerUntapStep" or q not in self._whose(side, modifier):
                    continue
                kinds = [k for k in self._tappable(q, (modifier.get("objects") or {}).get("where")) if any(
                    a == f"tapped:{q}:{k}" for t in steps for a, _ in t.transfers)]
                if any((q, k) in limited for k in kinds):
                    self.net.unclassified["prohibition:untapLimitPerUntapStep:another"] += 1
                    continue
                if not kinds:
                    continue
                limited |= {(q, k) for k in kinds}
                most = float((modifier.get("maximum") or {}).get("value") or 0)
                place = self.net.place(f"untapOwed:{q}:{name}", "rule", q)
                owed.append(place)
                there_now = Least(const(most), tokens(there, BIG_GUARD))
                for t in steps:
                    t.outputs.append((place, Least(there_now, Lin(0.0, tuple((1.0, f"tapped:{q}:{k}", False) for k in kinds)))))
                for k in kinds:
                    free[k] = [*free.get(k, []), there]
                    self.net.add(Transition(
                        f"untapOwed:{q}:{name}:{k}", "trigger", q, name, f"{q} untaps {k}",
                        inputs=[(place, const(1)), (f"tapped:{q}:{k}", const(1))], outputs=[(self.net.place(f"bf:{q}:{k}", "card", q), const(1))],
                        guards=[Guard(ban, "<=", const(0), FAMILY) for ban in held.get(k, [])],
                        provenance={"card": name, "path": "staticAbility", "owes": place}))
                choices = [f"tapped:{q}:{k}" for k in kinds if k not in held]
                nothing = [Guard(choices[0], "<=", Lin(0.0, tuple((-1.0, p, False) for p in choices[1:]), floor=-float(BIG_GUARD)))] \
                    if choices else []
                self.net.add(Transition(f"untapOwed:{q}:{name}:none", "trigger", q, name, f"{q} untaps nothing more", inputs=[(place, const(1))],
                                        guards=nothing, provenance={"card": name, "path": "staticAbility", "owes": place}))
            for t in steps:
                for k, places in free.items():
                    move = (f"tapped:{q}:{k}", f"bf:{q}:{k}")
                    if move in t.transfers:
                        t.transfers.remove(move)
                        loose: Expr = tokens(move[0])
                        for ban in places:
                            loose = Least(loose, Lin(float(BIG_GUARD), ((-float(BIG_GUARD), ban, False),)))
                        t.inputs.append((move[0], loose))
                        t.outputs.append((move[1], loose))
            waits = [Guard(place, "<=", const(0), ORDER) for place in owed]
            for t in self.net.transitions.values() if waits else ():
                if t.kind == "pass" or t.kind in PRIORITY_MOVES and t.side is not None:
                    t.guards = [*t.guards, *waits]

    def draw_locks(self) -> None:
        """Cards not drawn: more than N in a turn ("each opponent can't draw more than one card each turn", CR 121.2a),
        and draws replaced by something else (CR 614.11). Each request to draw (`drawReq`) asks for what is left, and a
        replaced one does the effects of the static instead, once per card. Run once every request is made."""
        for kind, there, side, name, index, modifier in self.holds:
            if kind in {"doesNotUntap", "untapLimitPerUntapStep"}:
                continue
            effects = [e for e in modifier.get("effects") or [] if isinstance(e, Mapping)]
            if kind == "replaceDraw" and [e.get("kind") for e in effects] == ["winGame"]:
                self._wins_with_no_library(there, side, name)
                continue
            instead: list[tuple[str, Expr]] = []
            if effects:
                taken, instead, picks = self._effect_arcs(side, name, index)
                if taken or picks or any(w.constant() != 1 for p, w in instead if not p.startswith("trig:")) or not instead:
                    self.net.unclassified[f"prohibition:{kind}"] += 1
                    continue
            most = float((modifier.get("maximum") or {}).get("value") or 0) if kind == "drawLimitPerTurn" else 0.0
            absent = Lin(float(BIG_GUARD), ((-float(BIG_GUARD), there, False),))
            for q in self._whose(side, modifier):
                request = f"drawReq:{q}"
                for t in list(self.net.transitions.values()):
                    if any(p == request for p, _ in t.inputs) or not any(p == request for p, _ in t.outputs) or \
                            modifier.get("exceptFirstInDrawStep") and t.kind == "pass":
                        continue
                    outputs: list[tuple[str, Expr]] = []
                    for place, asked in t.outputs:
                        if place != request:
                            outputs.append((place, asked))
                            continue
                        outputs.append((request, Least(asked, absent)))
                        present = Least(asked, tokens(there, BIG_GUARD))
                        if kind == "drawLimitPerTurn":
                            left = Lin(most, ((-1.0, f"drawnThisTurn:{q}", False), (-1.0, request, False)))
                            outputs.append((request, Least(present, left)))
                        for made, one in instead:
                            outputs.append((made, Least(present, tokens(there, BIG_GUARD)) if one.constant() == 1 else Least(present, one)))
                    t.outputs = outputs

    def _wins_with_no_library(self, there: str, side: str, name: str) -> None:
        """"If you would draw a card while your library has no cards in it, you win the game instead"."""
        loses = self.net.transitions.get(f"lose:{side}:library")
        if loses is None:
            return
        self.net.add(Transition(
            f"win:{side}:{name}:library", "win", side, name, f"{side} wins ({name}, an empty library)", inputs=list(loses.inputs),
            guards=[g for g in loses.guards if not g.place.startswith("Lost:")] + [Guard(there, ">=", const(1))],
            outputs=[(self.net.place(f"wins:{side}", "victory", side), const(1))], urgent=True, provenance={"card": name}))
        loses.guards = [*loses.guards, Guard(there, "<=", const(0), FAMILY)]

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
        special = bool(t.provenance.get("special"))  # suspend: only when its card could be cast (CR 702.62a)
        if t.kind != "cast" and not special or t.card is None:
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
            if not special and not any(p == cast for p, _ in t.outputs):  # (a cast built after the others)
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
        elif kind == "minimumCastingMana" and not special:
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

    def land_mana_replaced(self) -> None:
        """"If a land is tapped for two or more mana, it produces {C} instead of any other type and amount" (CR 106.6a):
        while such a static is there, a land tapped for mana makes the mana it says. An amount that depends on the board is
        compared with the least it asks for as the land is tapped. Run once every mana ability is built."""
        for there, modifier in self.land_mana:
            symbol, least = str(modifier["mana"]["symbol"]), float(modifier.get("minimumAmount") or 1)
            for t in list(self.net.transitions.values()):
                made = [w for p, w in t.outputs if p == f"mana:{t.side}"]
                land = self.definitions.get(str(t.side), {}).get(str(t.card)) or {}
                if t.kind != "mana" or not made or not _is_type(land, "Land") or not self._taps_for_mana(t) or \
                        not self._matches(land, modifier["objects"].get("where")):
                    continue
                if not all(isinstance(w, Lin) and all(c > 0 for c, _, _ in w.terms) for w in made):
                    self.net.unclassified["mana:landReplaced:amount"] += 1
                    continue
                terms = tuple(term for w in made for term in w.terms)  # type: ignore[attr-defined]
                total = Lin(sum(w.const for w in made), terms)  # type: ignore[attr-defined]
                one = const(1) if modifier["quantity"] == "one" else total
                if not terms and total.const < least:
                    continue
                holds, fails = Guard(there, ">=", const(1)), Guard(there, "<=", const(0), FAMILY)
                kept, enough = [(t, [fails])], []
                if terms and total.const < least:
                    (k, first, _), *rest = terms  # (the total, against `least`, said of its first place)
                    others = tuple((-c / k, p, False) for c, p, _ in rest)
                    enough = [Guard(first, ">=", Lin((least - total.const) / k, others, floor=-float(BIG_GUARD)))]
                    few = Guard(first, "<=", Lin((least - 1 - total.const) / k, others, floor=-float(BIG_GUARD)))
                    kept.append((self._again(t, ":few"), [holds, few]))
                other_mana = self._again(t, f":as{symbol}")
                other_mana.outputs = [*(o for o in t.outputs if not o[0].startswith("mana:")),
                                      (f"mana:{t.side}:{symbol}", one), (f"mana:{t.side}", one)]
                for way, guards in [*kept, (other_mana, [holds, *enough])]:
                    way.guards = [*way.guards, *guards]
                    if way is not t:
                        self.net.add(way)

    @staticmethod
    def _again(t: Transition, suffix: str) -> Transition:
        """A move like `t`, with lists of its own."""
        return replace(t, id=f"{t.id}{suffix}", inputs=list(t.inputs), reads=list(t.reads), outputs=list(t.outputs),
                       guards=list(t.guards), resets=list(t.resets), transfers=list(t.transfers), provenance=dict(t.provenance))

    def _taps_for_mana(self, t: Transition) -> bool:
        """Is {T} in the cost of this mana ability? (a basic land type's has no rule of its own)"""
        found = self._activated_mana(t)
        return found is None or any(isinstance(c, Mapping) and c.get("kind") == "tap" for c in found[2].get("costs") or [])

    def taxes_per_spell(self) -> None:
        """"Each spell costs {1} more for each other spell that player has cast this turn": a cost reads one place, so the
        copies in play times the spells cast is kept in one (`net.per_cast`) by each move that changes either."""
        for product, (count, there) in self.net.per_cast.items():
            zones = set(there)
            for t in self.net.transitions.values():
                if count in t.resets:
                    t.resets = [*t.resets, product]
                    continue
                cast = sum(w.constant() or 0.0 for p, w in t.outputs if p == count)
                goes = [w for p, w in t.inputs if p in zones]
                comes = sum(w.constant() or 0.0 for p, w in t.outputs if p in zones) + sum(
                    b in zones and a not in zones for a, b in t.transfers)
                if zones & set(t.resets) or any(w.constant() is None for w in goes) or \
                        any(a in zones and b not in zones for a, b in t.transfers):  # all of them leave
                    t.resets = [*t.resets, product]
                    continue
                change = comes - sum(w.constant() or 0.0 for w in goes)
                grows = Lin(cast * change, (*((cast, p, False) for p in there if cast), *(
                    ((change, count, False),) if change > 0 else ())))
                if cast or change > 0:
                    t.outputs = [*t.outputs, (product, grows)]
                if change < 0:
                    t.inputs = [*t.inputs, (product, Least(Lin(0.0, ((-change, count, False),)), tokens(product)))]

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

        for product, (count, marker) in sorted(self.taxed_per_cast.items()):
            self.net.per_cast[product] = (count, places(marker))
        self.taxes_per_spell()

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

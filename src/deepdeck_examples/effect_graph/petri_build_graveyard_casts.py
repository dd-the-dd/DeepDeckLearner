"""Net builder: casts from the graveyard whose means come from elsewhere.

Owns the flashback an effect gives until end of turn (one card chosen, or every card of the graveyard), and the
permanents offered one by one for a graveyard cast that sacrifices several.
"""

from __future__ import annotations

from dataclasses import replace

from .petri_build_lines import LinesBuilder
from .petri_combat import _dies, _to_graveyard
from .petri_ir import _flashback_grants, _is_type
from .petri_kinds import UNKNOWN_KINDS, owner_of
from .petri_net import ORDER, Expr, Guard, Least, Lin, Transition, const, tokens
from .petri_zones import IDLE_ZONES, PRIORITY_MOVES, instant_window, sorcery_window


class GraveyardCastsBuilder(LinesBuilder):
    """Flashback given by an effect, and the sacrifices offered for a flashback."""

    def granted_flashbacks(self) -> None:
        """The casts of the cards an effect lets be cast from the graveyard. Those it may give flashback to ("target instant or sorcery card in your graveyard gains
        flashback until end of turn. The flashback cost is equal to its mana cost"): from the graveyard, at the mana cost
        and the timing of the card, once per card marked (`flash:side:card`), exiled after (CR 702.34a). Those it only permits to cast ("you may
        cast that card this turn"): the same, `mayCast:side:card`, and they go where they would."""
        from .cast_profile import cast_profile

        for side in self.net.players:
            given = [(where, mark) for d in self.definitions[side].values() for i, r in enumerate(d.get("rules") or [])
                     for _, where, _, mark in _flashback_grants(d, i) or []]
            for way, suffix, after in (("flash", "@flashback:granted", "exile"), ("mayCast", "@permitted", "graveyard")):
                wheres = [where for where, mark in given if mark == way]
                for card, definition in sorted(self.definitions[side].items()) if wheres else ():
                    if card in self.pieces[side] or card in self.faces[side] or card in self.borrowed[side] or \
                            not definition.get("manaCost") or _is_type(definition, "Land") or \
                            way == "flash" and not (_is_type(definition, "Instant") or _is_type(definition, "Sorcery")) or \
                            not any(not w or self._matches(definition, w) for w in wheres):
                        continue
                    mark = self.net.place(f"{way}:{side}:{card}", "rule", side)
                    window = instant_window(side) if cast_profile(definition)["timing"] == "instant" else sorcery_window(side)
                    self.cast(side, card, definition, suffix, [(window, const(1))], [(mark, const(1))],
                              definition.get("manaCost"), zone="gy", after=after)

    def flashback_targets(self) -> None:
        """Which card gains flashback, or may be cast (`flashReq:`): one variant of the move per card of the graveyard it may
        name, and one with none there (but an ability a player activates: it must have its target, CR 602.2b). All of them: each card there as the effect resolves. Run once every move is built."""
        for request, (side, where, each, mark) in sorted(self.flash_requests.items()):
            cards = [c for c, d in sorted(self.definitions[side].items())
                     if f"{mark}:{side}:{c}" in self.net.places and (not where or self._matches(d, where))]
            for t in list(self.net.transitions.values()):
                asked = next((w for p, w in t.outputs if p == request), None)
                if asked is None:
                    continue
                kept = [(p, w) for p, w in t.outputs if p != request]
                if each:
                    t.outputs = [*kept, *((f"{mark}:{side}:{c}", tokens(f"gy:{side}:{c}")) for c in cards)]
                    continue
                del self.net.transitions[t.id]
                for c in cards:
                    self.net.add(replace(
                        t, id=f"{t.id}>{c}", label=f"{t.label}, {c} {'gains flashback' if mark == 'flash' else 'may be cast'}", inputs=list(t.inputs),
                        reads=[*t.reads, (f"gy:{side}:{c}", const(1))], outputs=[*kept, (f"{mark}:{side}:{c}", asked)],
                        guards=list(t.guards), resets=list(t.resets), transfers=list(t.transfers),
                        provenance={**t.provenance, "flashback": c, **({} if t.provenance.get("picks") else {"picks": c})}))
                if t.kind != "activate":
                    self.net.add(replace(t, outputs=kept, guards=[
                        *t.guards, *(Guard(f"gy:{side}:{c}", "<=", const(0), ORDER) for c in cards)]))
            self.net.places.pop(request, None)

    def offered_sacrifices(self) -> None:
        """The permanents given up one by one for a cast that sacrifices several (`offered:side:card`, `graveyard_cast`):
        a move per creature kind and zone, in one order of the kinds since they are given up together: a creature with a
        trigger goes last, so that it sees the others leave with it (CR 603.10a). Each remembers its card (`offers:owner:card`): the spell's targets were chosen before its costs
        were paid (CR 601.2c, 601.2h), so it takes none of the cards it sacrificed."""
        for offered, (side, name, where, count) in sorted(self.offered.items()):
            kinds = [(kind, info, self.definition_of(side, kind, info) or {}) for (q, kind), info in sorted(self.net.kinds.items())
                     if q == side and kind not in UNKNOWN_KINDS]
            kinds = sorted((k for k in kinds if self.kind_accepts(k[2], k[1], where)), key=lambda k: not any(
                r.get("kind") == "triggeredAbility" for r in k[2].get("rules") or []))
            before: list[Guard] = []
            there: tuple[tuple[float, str, bool], ...] = ()  # what may still be given up once this kind is
            for kind, info, _ in kinds:
                there += tuple((-1.0, f"{zone}:{side}:{kind}", False) for zone in IDLE_ZONES if f"{zone}:{side}:{kind}" in self.net.places)
                turn = self.net.place(f"offers:{side}:{name}:{kind}", "rule", side)
                for zone in IDLE_ZONES:
                    place = f"{zone}:{side}:{kind}"
                    if place not in self.net.places:
                        continue
                    self.net.add(Transition(
                        f"offer:{side}:{name}:{kind}{'' if zone == 'bf' else '@' + zone}", "offer", side, kind,
                        f"{side} sacrifices {kind} for {name}", inputs=[(place, const(1)), *_dies(side)],
                        outputs=[*_to_graveyard(side, kind, info), (offered, const(1)), (turn, const(1))],
                        guards=[Guard(offered, "<=", const(count - 1), ORDER),
                                Guard(offered, ">=", Lin(float(count), there, floor=0.0)), *before],
                        provenance={"card": name, "offers": info.get("card") or kind, "zone": zone}))
                before = [*before, Guard(turn, "<=", const(0), ORDER)]

    def offers_paid(self) -> None:
        """An offer is only made for a cast that can follow (what every way to cast the spell needs is there, and a target
        for one of them), and nothing else happens before that cast. Run once every move is built."""
        for offered, (side, name, _, _) in sorted(self.offered.items()):
            casts = [t for t in self.net.transitions.values() if any(p == offered for p, _ in t.inputs)]
            offers = [t for t in self.net.transitions.values() if t.kind == "offer" and any(p == offered for p, _ in t.outputs)]
            if not casts:
                self.net.unclassified["flashback:sacrifices"] += 1
                for t in offers:
                    del self.net.transitions[t.id]
                continue
            mark = f"offers:{side}:{name}:"
            turns = [p for p in self.net.places if p.startswith(mark)]
            gone: dict[str, list[str]] = {}
            for turn in turns:
                info = self.net.kinds.get((side, turn[len(mark):])) or {}
                if info.get("cardCopy"):
                    gone.setdefault(f"gy:{owner_of(side, turn[len(mark):])}:{info['card']}", []).append(turn)
            own = f"gy:{side}:{name}"
            named = [{p for p, _ in t.inputs if p.startswith("gy:") and p.count(":") >= 2 and p != own} for t in casts]
            shared: list[tuple[str, Expr]] = [(p, w) for p, w in (*casts[0].inputs, *casts[0].reads) if p != offered and all(
                any(p == q and repr(w) == repr(v) for q, v in (*t.inputs, *t.reads)) for t in casts)]
            common = [g for g in casts[0].guards if all(any(repr(g) == repr(h) for h in t.guards) for t in casts)]
            aims = sorted(set().union(*named)) if all(named) else []
            for t in casts:
                for place, weight in list(t.inputs):
                    if place in gone:
                        t.guards.append(Guard(place, ">=", _plus(weight, gone[place])))
                t.resets += turns
            for t in offers:
                t.reads += shared
                t.guards += common
                if aims:
                    left = tuple((-1.0, p, False) for p in aims[1:]) + tuple((1.0, p, False) for a in aims for p in gone.get(a, ()))
                    t.guards.append(Guard(aims[0], ">=", Lin(1.0, left)))
            waits = Guard(offered, "<=", const(0), ORDER)
            for t in self.net.transitions.values():
                if t.kind == "pass" or t.kind in PRIORITY_MOVES and t.side is not None and t not in casts:
                    t.guards.append(waits)


def _plus(weight: Expr, places: list[str]) -> Expr:
    """`weight` cards more than those the places hold."""
    more = tuple((1.0, p, False) for p in places)
    if isinstance(weight, Lin):
        return Lin(weight.const, (*weight.terms, *more), floor=weight.floor)
    return Lin(1.0, more) if isinstance(weight, Least) else weight

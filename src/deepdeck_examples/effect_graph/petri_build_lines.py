"""Net builder, layer 12: what a line of play across several cards needs the net to say.

Owns six readings a card gives another one: a library searched this turn (`searched:side`, the
free cost of Archive Trap), a dig that goes on until a card stops it (`hunt:side:card`, Treasure
Hunt), mana that is not lost (`keep:side:symbol`, Omnath), a hand whose lands all enter at once
(Manabond, `EffectsBuilder._lands_enter`), the different land names a player
controls (`landNames:side`, Field of the Dead), and what targets a permanent that has a trigger on it
(`targeted_signals`, Cephalid Illusionist).
"""

from __future__ import annotations

from dataclasses import replace

from .petri_build_flags import FlagsBuilder
from .petri_ir import _is_type
from .petri_net import BIG_GUARD, Expr, Guard, Least, Lin, Transition, Unless, const, tokens
from .petri_zones import COLORS, IN_PLAY_ZONES


class LinesBuilder(FlagsBuilder):
    """The passes of these readings; the arcs themselves are read with the other effects."""

    def targeted_signals(self) -> None:
        """"Whenever this creature becomes the target of a spell or ability" (`becameTarget`): every move aimed at a kind of
        its card makes it trigger: a spell, an activated ability, the target of another trigger, an Equipment that goes to
        it or stays on it. A move whose only effect on its target is one the net does not read (a prevention) has a variant
        aimed there. "For the first time each turn": the first of them only."""
        for place, side, name, item in self.targeted:
            kinds = [kind for (q, kind), info in sorted(self.net.kinds.items()) if q == side and str(info.get("card") or kind) == name]
            by = item.get("targetingStackObject") or {}
            who = (by.get("controller") or {}).get("kind")
            players = {"controllerOf": {side}, "you": {side}, "opponentsOf": {_other(side)}}.get(str(who), {side, _other(side)})
            asked = {n for n in ("isSpell", "isActivatedAbility", "isTriggeredAbility") if f"'{n}'" in repr(by.get("where"))}
            for t in list(self.net.transitions.values()):
                if t.kind == "attach" and "activated" in _targeting(t) and t.provenance.get("attach") == "stays" and t.side == side and \
                        side in players and (not asked or "isActivatedAbility" in asked):
                    for kind in kinds:
                        if (carried := f"carry:{side}:{t.card}:{kind}") in self.net.places:
                            self.net.add(replace(t, id=f"{t.id}>{kind}", reads=[*t.reads, (carried, const(1))],
                                                 provenance={**t.provenance, "attach": kind}))
            for t in list(self.net.transitions.values()):
                if t.side not in players or t.kind not in {"cast", "activate", "trigger", "attach"}:
                    continue
                as_a = "isTriggeredAbility" if "triggered" in _targeting(t) else "isActivatedAbility" \
                    if t.kind in {"activate", "attach"} else "isSpell"
                if t.kind == "cast" and not any(_is_type(self.definitions[str(t.side)].get(str(t.card)) or {}, a)
                                                for a in ("Instant", "Sorcery", "Aura")):
                    as_a = "isTriggeredAbility"  # the target of its enter trigger
                if asked and as_a not in asked:
                    continue
                aimed = [str(k) for k in t.provenance.get("targets") or [t.provenance.get("target") or t.provenance.get("attach")]]
                hit = [k for k in kinds if k in aimed]
                if hit and self._aims_at_kind(t, side, hit[0]):
                    self._targeted_by(t, place, bool(item.get("turnOrdinal")))
                elif not hit and t.kind in {"activate", "cast"} and "target" not in t.provenance:
                    for kind in self._unread_aims(t, side, kinds):
                        there = tuple((-1.0, f"{zone}:{side}:{kind}", False) for zone in IN_PLAY_ZONES[1:]
                                      if f"{zone}:{side}:{kind}" in self.net.places)
                        variant = replace(
                            t, id=f"{t.id}@{kind}:targeted{':mine' if t.side == side else ''}", label=f"{t.label} -> {kind}",
                            inputs=list(t.inputs), reads=list(t.reads), outputs=list(t.outputs), resets=list(t.resets),
                            transfers=list(t.transfers), provenance={**t.provenance, "target": kind},
                            guards=[*t.guards, Guard(f"bf:{side}:{kind}", ">=", Lin(1.0, there, floor=-BIG_GUARD))])
                        self._targeted_by(variant, place, bool(item.get("turnOrdinal")))
                        self.net.add(variant)

    def _targeted_by(self, t: Transition, place: str, first: bool) -> None:
        """`t` makes the trigger of `place` go on the stack, only the first time each turn with `first` (forgotten
        at cleanup; a position read in the middle of a turn does not say it was targeted before)."""
        if not first:
            t.outputs = [*t.outputs, (place, const(1))]
            return
        once = self.net.place(f"targetedOnce:{place.split(':', 1)[1]}", "rule", place.split(":")[1], conserved=False)
        for end in self.net.transitions.values():
            if once not in end.resets and any(p.startswith("storm:") for p in end.resets):
                end.resets.append(once)
        t.outputs = [*t.outputs, (place, Unless(once, const(1))), (once, Unless(once, const(1)))]

    def _aims_at_kind(self, t: Transition, side: str, kind: str) -> bool:
        """The kind a move targets is `side`'s: each player may have one of the same name."""
        where = t.provenance.get("targetKind")
        if isinstance(where, tuple):
            return str(where[0]) == side
        touched = {p.split(":")[1] for p in [*(p for p, _ in (*t.inputs, *t.reads, *t.outputs)), *(g.place for g in t.guards)]
                   if p.split(":", 2)[2:] == [kind]}
        return side in touched if touched else t.side == side

    def _unread_aims(self, t: Transition, side: str, kinds: list[str]) -> list[str]:
        """The kinds the ability or the spell `t` may target though the net reads nothing it does to them."""
        definition = self.definitions[str(t.side)].get(str(t.card)) or {}
        rules = definition.get("rules") or []
        index = t.provenance.get("ability")
        mine = [rules[index]] if isinstance(index, int) and index < len(rules) else \
            [r for r in rules if r.get("kind") == "spellAbility"] if t.kind == "cast" and str(t.card) in t.id else []
        if any(o.card == t.card and o.side == t.side and o.kind == t.kind and o.provenance.get("ability") == index
               and o.provenance.get("target") in kinds and ":targeted" not in o.id for o in self.net.transitions.values()):
            return []
        found: list[str] = []
        for rule in mine:
            for decision in ((rule.get("declaration") or {}).get("decisions") or []):
                candidates = decision.get("candidates") or {}
                who = (candidates.get("controller") or {}).get("kind")
                if decision.get("kind") != "chooseTargets" or candidates.get("kind") != "permanents" or \
                        who in {"controllerOf", "you"} and t.side != side or who == "opponentsOf" and t.side == side:
                    continue
                found += [k for k in kinds if k not in found and self.kind_accepts(
                    self.definition_of(side, k, self.net.kinds[side, k]), self.net.kinds[side, k], candidates.get("where"))]
        return found

    def searches_forgotten(self) -> None:
        """A library searched "this turn": forgotten with the spells cast this turn."""
        places = [p for p in (f"searched:{q}" for q in self.net.players) if p in self.net.places]
        for t in self.net.transitions.values():
            if places and any(p.startswith("storm:") for p in t.resets):
                t.resets += [p for p in places if p not in t.resets]

    def hunts_go_on(self) -> None:
        """"Reveal cards from the top of your library until you reveal a nonland card, then put all
        cards revealed this way into your hand" (`hunts`): one card taken as a draw is, by chance or
        known on top, and another one for as long as the card taken does not stop the dig. Those
        cards are not drawn (CR 121.6): no "whenever you draw" trigger, and an empty library ends
        the dig without a loss."""
        for q in self.net.players:
            places = {p: stop for p, (side, stop) in self.hunts.items() if side == q}
            if not places:
                continue
            request = f"drawReq:{q}"
            for t in list(self.net.transitions.values()):
                if t.id == f"lose:{q}:library":
                    for hunt in places:
                        self.net.add(Transition(
                            f"{hunt}:empty", "clear", q, None, "the dig ends with the library", urgent=True,
                            inputs=[(request, const(1))], guards=[t.guards[0], Guard(hunt, ">=", const(1))],
                            resets=[hunt]))
                        t.guards.append(Guard(hunt, "<=", const(0)))
                if t.kind != "draw" or t.side != q or {"digs", "gives", "exiles", "again"} & set(t.provenance):
                    continue
                definition = self.definitions[q].get(str(t.card))
                for hunt, stop in places.items():
                    t.outputs = [(p, Unless(hunt, w) if p.startswith("trig:") else w) for p, w in t.outputs]
                    if definition is None or self._matches(definition, stop):
                        t.resets.append(hunt)
                    else:
                        t.outputs.append((request, Least(const(1), tokens(hunt))))

    def mana_kept(self) -> None:
        """Mana is lost as each step ends (CR 500.4), unless a permanent says it is not (Omnath, Locus of
        Mana; Upwelling): the passes then take the mana no `keep:side:symbol` holds, instead of all of it."""
        for q in self.net.players:
            if not any(p.startswith((f"keep:{q}:", f"retained:{q}:")) for p in self.net.places):
                continue
            pool = f"mana:{q}"
            colors = [f"{pool}:{c}" for c in COLORS]

            def lost(symbol: str, amount: Expr, last: bool, q: str = q) -> Expr:
                keep, retained = f"keep:{q}:{symbol}", f"retained:{q}:{symbol}"
                if not last and retained in self.net.places and isinstance(amount, Lin):
                    amount = Lin(amount.const, (*amount.terms, (-1.0, retained, False)), floor=0.0)
                return Unless(keep, amount) if keep in self.net.places else amount

            for t in self.net.transitions.values():
                if t.kind != "pass" or pool not in t.resets:
                    continue
                t.resets = [p for p in t.resets if p != pool and p not in colors]
                last = any(p.startswith("phase:") and p.endswith(":untap") for p, _ in t.outputs)  # the turn ends
                # what has no colour first: it is read from the whole pool
                t.inputs.append((pool, lost("C", Lin(0.0, ((1.0, pool, False), *((-1.0, p, False) for p in colors))), last)))
                for color, place in zip(COLORS, colors, strict=True):
                    t.inputs += [(place, lost(color, tokens(place), last)), (pool, lost(color, tokens(place), last))]
                    retained = f"retained:{q}:{color}"
                    if retained in self.net.places:
                        # kept until end of turn: what was spent of it is no longer there to keep
                        if last:
                            t.resets.append(retained)
                        else:
                            t.inputs.append((retained, Lin(0.0, ((1.0, retained, False), (-1.0, place, False)), floor=0.0)))

    def land_names(self) -> None:
        """How many lands with different names a player controls, kept as lands come and go."""
        for q in self.net.players:
            count = f"landNames:{q}"
            if count not in self.net.places:
                continue
            for name, definition in self.definitions[q].items():
                if not _is_type(definition, "Land"):
                    continue
                ready, tapped = f"bf:{q}:{name}", f"tapped:{q}:{name}"
                for t in self.net.transitions.values():
                    taken = any(p in {ready, tapped} for p, _ in t.inputs)
                    given = [w for p, w in t.outputs if p in {ready, tapped}]
                    if given and not taken:
                        one: Expr = const(1) if given[0].constant() is not None else Least(const(1), given[0])
                        t.outputs.append((count, Unless(ready, Unless(tapped, one))))
                    elif taken and not given:
                        last = Lin(2.0, ((-1.0, ready, False), (-1.0, tapped, False)), floor=0.0)
                        t.inputs.append((count, Least(const(1), last)))


def _other(side: str) -> str:
    return "opponent" if side == "me" else "me"


def _targeting(t: Transition) -> str:
    """How a move targets: a "triggered" ability (an Equipment's own trigger included), or an "activated" one."""
    return "triggered" if t.kind == "trigger" or t.kind == "attach" and any(">" in p for p, _ in t.inputs if p.startswith("equipReq:")) \
        else "activated"

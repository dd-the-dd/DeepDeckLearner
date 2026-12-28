"""Net builder, layer 12: what a line of play across several cards needs the net to say.

Owns five readings a card gives another one: a library searched this turn (`searched:side`, the
free cost of Archive Trap), a dig that goes on until a card stops it (`hunt:side:card`, Treasure
Hunt), mana that is not lost (`keep:side:symbol`, Omnath), a hand whose lands all enter at once
(Manabond, `EffectsBuilder._lands_enter`), and the different land names a player
controls (`landNames:side`, Field of the Dead).
"""

from __future__ import annotations

from .petri_build_flags import FlagsBuilder
from .petri_ir import _is_type
from .petri_net import Expr, Guard, Least, Lin, Transition, Unless, const, tokens
from .petri_zones import COLORS


class LinesBuilder(FlagsBuilder):
    """The passes of these readings; the arcs themselves are read with the other effects."""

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
                if t.kind != "draw" or t.side != q or {"digs", "gives", "exiles"} & set(t.provenance):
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

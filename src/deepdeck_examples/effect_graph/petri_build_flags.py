"""Net builder, layer 13: keywords read as flags, and what a permanent's state adds late.

A keyword a creature gains usually moves it to a kind of its own (`derive_kind`), and combat is built
per pair of kinds. A keyword a whole team gains, a keyword counter, or a keyword that changes no
block is a flag instead: a place read by the moves it changes, which adds no kind. Owns the flags
(`keyword_flags`), indestructible, creatures entering tapped, the events counted this turn.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from .petri_build_stack import StackBuilder
from .petri_ir import KEYWORD_COUNTERS, _is_type, _keywords, _own_entry
from .petri_kinds import UNKNOWN_KINDS, in_play_places, power_of, toughness_of
from .petri_net import BIG_GUARD, ORDER, Expr, Guard, Least, Lin, Transition, Unless, const, tokens
from .petri_turn import life_payable
from .petri_zones import BATTLEFIELD_ZONES, IDLE_ZONES, PRIORITY_MOVES, sorcery_window

INDESTRUCTIBLE = "indestructible"
Kind = tuple[str, str]


def _counted_entry(definition: Mapping[str, Any]) -> list[tuple[Mapping[str, Any], int]]:
    """The +1/+1 (1) or -1/-1 (-1) counters a permanent always enters with, when their number is counted on the board."""
    out = []
    for rule in definition.get("rules") or []:
        event = (rule.get("event") or {}) if isinstance(rule, Mapping) and rule.get("kind") == "replacementEffect" else {}
        if event.get("kind") != "wouldEnterBattlefield" or (event.get("object") or {}).get("kind") != "self" or rule.get("condition"):
            continue
        for effect in rule.get("replacement") or []:
            if isinstance(effect, Mapping) and effect.get("kind") == "putEnteringCounters" and \
                    effect.get("counter") in {"+1/+1", "-1/-1"} and \
                    any(k in repr(effect.get("count")) for k in ("'countCards'", "'countPermanents'")):
                out.append((effect["count"], 1 if effect["counter"] == "+1/+1" else -1))
    return out


def _reads_places(count: Any) -> bool:
    """Whether a number is only counts of what the net keeps, and numbers."""
    if not isinstance(count, Mapping):
        return False
    if count.get("kind") in {"add", "multiply", "subtract"}:
        left, right = count.get("left"), count.get("right")
        return _reads_places(left) and _reads_places(right) and \
            (count["kind"] != "multiply" or "integer" in {(left or {}).get("kind"), (right or {}).get("kind")})
    return count.get("kind") == "integer" or count.get("kind") in {"countCards", "countPermanents"} and _of_types(count.get("where"))


def _of_types(where: Any) -> bool:
    """Whether a filter reads types and subtypes only."""
    if not where:
        return True
    if where.get("kind") in {"and", "or"}:
        return all(_of_types(o) for o in where.get("operands") or [])
    return where.get("kind") in {"cardTypeContains", "subtypeContains"}


class FlagsBuilder(StackBuilder):
    """The late passes that read the keyword flags."""

    def _flags_of(self) -> dict[str, dict[Kind, list[str]]]:
        """Per keyword, the creature kinds each flag reaches and its places: a team's
        (`team_flags`), one static's or one creature's (`keyword_flags`), and the keyword counters
        on a card (`pctr:side:card:<keyword>`, CR 122.1b), on every kind of the card."""
        flags = list(self.keyword_flags)
        for place in sorted(self.net.places):
            if place.startswith("pctr:"):
                q, _, rest = place[len("pctr:"):].partition(":")
                card, _, counter = rest.rpartition(":")
                if counter in KEYWORD_COUNTERS:
                    flags.append((place, KEYWORD_COUNTERS[counter], q, None, card, None))
        out: dict[str, dict[Kind, list[str]]] = defaultdict(lambda: defaultdict(list))
        for (side, kind) in self.net.kinds:
            if f"indestEot:{side}:{kind}" in self.net.places:  # one creature's (`_grant_indestructible`)
                out[INDESTRUCTIBLE][(side, kind)].append(f"indestEot:{side}:{kind}")
        for place, keyword, q, where, only, but in flags:
            for (side, kind), info in sorted(self.net.kinds.items()):
                card = str(info.get("card") or kind)
                if side != q or kind in UNKNOWN_KINDS or keyword in info["keywords"] or \
                        only is not None and card != only or card == but:
                    continue
                definition = self.definitions.get(q, {}).get(card)
                if where and definition is not None and not self.kind_accepts(definition, info, where):
                    continue
                if place not in out[keyword][(side, kind)]:
                    out[keyword][(side, kind)].append(place)
        return out

    def read_flags(self) -> None:
        """Each flag on the moves it changes:
        - flying: a creature without flying or reach does not block a flagged attacker;
        - lifelink: its strikes and its unblocked hits gain its controller that much life;
        - deathtouch: its strikes mark a lethal damage;
        - haste: it is ready as soon as it is there;
        - indestructible: `_indestructible`.
        First strike, double strike, menace, trample, reach and vigilance change which steps and
        blocks exist: a flag does not read them (`FLAG_KEYWORDS`), an under-approximation that
        fills `approxKeywords` when the creature is the opponent's."""
        flags = self._flags_of()
        flying, lifelink, deathtouch = (flags.get(k) or {} for k in ("flying", "lifelink", "deathtouch"))
        for t in self.net.transitions.values() if flying or lifelink or deathtouch else ():
            if t.kind == "block" and flying:
                attacker = next((p.split(":", 2)[1:] for p, _ in (*t.inputs, *t.reads)
                                 if p.startswith(("atk:", "blockedKind:"))), None)
                blockers = [self.net.kinds.get((p.split(":", 2)[1], p.split(":", 2)[2])) for p, _ in t.inputs
                            if p.startswith("bf:")]
                if attacker is not None and any(b is not None and not {"flying", "reach"} & b["keywords"] for b in blockers):
                    t.guards += [Guard(place, "<=", const(0), "prohibition")
                                 for place in flying.get((attacker[0], attacker[1]), [])]
            elif t.kind in {"hit", "strike"}:
                striker = self._striker(t)
                if striker is None:
                    continue
                if places := lifelink.get(striker):
                    t.outputs.append((f"lifeGained:{striker[0]}", Least(
                        power_of(*striker, self.net.kinds[striker]), _while(places))))
                if places := deathtouch.get(striker):
                    for place, _ in [arc for arc in t.outputs if arc[0].startswith("dmg:")]:
                        q, struck = place.split(":", 2)[1:]
                        t.outputs.append((place, Least(toughness_of(q, struck, self.net.kinds[(q, struck)]),
                                                       _while(places))))
        for (q, kind), places in sorted((flags.get("haste") or {}).items()):
            for n, place in enumerate(places):
                self.net.add(Transition(
                    f"haste:{q}:{kind}:{n}", "clear", q, self.net.kinds[(q, kind)].get("card"), f"{kind} has haste",
                    urgent=True, guards=[Guard(place, ">=", const(1))], inputs=[(f"new:{q}:{kind}", const(1))],
                    outputs=[(f"bf:{q}:{kind}", const(1))], provenance={"card": kind, "path": "haste"}))
        self._indestructible(flags.get(INDESTRUCTIBLE) or {})

    def _striker(self, t: Transition) -> Kind | None:
        """The creature kind whose damage a `hit` or a `strike` deals."""
        for place, _ in (*t.reads, *t.inputs):
            zone = place.split(":", 1)[0]
            if t.kind == "strike" and zone == "blocking" or t.kind == "hit" and zone in {"atk", "struck"}:
                q, kind = place.split(":", 2)[1:]
                return (q, kind) if (q, kind) in self.net.kinds else None
        return next((self.net.pairs[p] for p, _ in t.reads if p in self.net.pairs), None) if t.kind == "strike" else None

    def _indestructible(self, flagged: Mapping[Kind, list[str]]) -> None:
        """Indestructible (CR 702.12b): no destroy effect and no lethal damage destroys the
        creature; it still dies of no toughness, is sacrificed, exiled or returned to a hand. On a
        kind whose card has it printed, those moves are dropped; on a flagged kind they wait until
        the flag is gone. What waited to destroy it (a sweep's damage, a pending destruction, a
        move held on the stack) is spent. A flag is on the kind: a second creature of the kind has
        it too while it is there. A "destroy each permanent" move takes a flagged one all the same."""
        printed = {(q, kind) for (q, kind), info in self.net.kinds.items() if not info.get("blank") and
                   not info.get("token") and kind not in UNKNOWN_KINDS and
                   INDESTRUCTIBLE in _keywords(self.definition_of(q, kind, info) or {})}
        if not printed and not flagged:
            return
        waiting: dict[str, tuple[Transition, Kind]] = {}
        for t in list(self.net.transitions.values()):
            if printed and t.transfers:
                kept = [(a, b) for a, b in t.transfers if not (b.startswith("gy:") and self._kind_in(a) in printed)]
                if len(kept) != len(t.transfers):
                    spared = {a for a, _ in t.transfers} - {a for a, _ in kept}
                    t.transfers = kept
                    t.inputs = [(p, _without(w, spared)) for p, w in t.inputs]
                    t.outputs = [(p, _without(w, spared)) for p, w in t.outputs]
            kind = self._destroyed(t)
            if kind is None or kind not in printed and kind not in flagged:
                continue
            if kind in printed:
                del self.net.transitions[t.id]
                if t.kind == "resolve" and (steps := self.net.resolvers.get(str(t.provenance.get("held")))):
                    self.net.resolvers[str(t.provenance["held"])] = [s for s in steps if s is not t]
            else:
                t.guards += [Guard(place, "<=", const(0)) for place in flagged[kind]]
            if t.kind in {"resolve", "trigger"}:
                waiting.setdefault(str(t.provenance.get("held") or t.inputs[0][0]), (t, kind))
        for mark, (t, kind) in waiting.items():
            guards = [Guard(place, ">=", const(1)) for place in flagged.get(kind, [])[:1]]
            if t.kind == "resolve":
                fizzle = next((s for s in self.net.resolvers.get(mark, []) if s.provenance.get("fizzle")), None)
                if fizzle is not None:
                    self.net.resolvers[mark].append(self.net.add(replace(
                        fizzle, id=f"{fizzle.id}~{INDESTRUCTIBLE}", guards=guards, inputs=list(fizzle.inputs),
                        outputs=list(fizzle.outputs), label=f"{t.label} (it is indestructible)")))
            else:
                self.net.add(Transition(
                    f"{t.id}~{INDESTRUCTIBLE}", "trigger", t.side, t.card, f"{t.label} (it is indestructible)",
                    inputs=[t.inputs[0]], guards=[*guards, Guard(f"creatures:{kind[0]}", ">=", const(1))],
                    provenance={**t.provenance, "declined": True}))
        for q, name in sorted({*printed, *flagged}):
            card = self.net.kinds[(q, name)].get("card")
            while_on = [Guard(place, ">=", const(1)) for place in flagged.get((q, name), [])[:1]]
            for mark in ("swept", "doom", "fought"):
                place = f"{mark}:{q}:{name}"
                if place in self.net.places:
                    self.net.add(Transition(
                        f"{place}:{INDESTRUCTIBLE}", "sweep", q, card, f"{name} is indestructible", urgent=True,
                        priority=-1, guards=[*while_on, Guard(place, ">=", const(1e-9))],
                        inputs=[(place, tokens(place))]))
            own = f"indestEot:{q}:{name}"
            if own in self.net.places:
                there = in_play_places(self.net, q, name)
                self.net.add(Transition(
                    f"{own}:leaves", "clear", q, card, f"{name} is gone", urgent=True,
                    guards=[Guard(own, ">=", const(1)), Guard(there[0], "<=", Lin(
                        0.0, tuple((-1.0, p, False) for p in there[1:]), floor=-BIG_GUARD))],
                    inputs=[(own, tokens(own))]))

    def _kind_in(self, place: str) -> Kind | None:
        if place in self.net.pairs:
            return self.net.pairs[place]
        parts = place.split(":", 2)
        kind = (parts[1], parts[2]) if len(parts) == 3 and parts[0] in (*BATTLEFIELD_ZONES, "struck", "done") else None
        return kind if kind in self.net.kinds else None

    def _destroyed(self, t: Transition) -> Kind | None:
        """The creature kind a move destroys: a death of marked damage or of a pending
        destruction, a destroy or a damage spell's variant that takes its target away."""
        if t.kind == "die":
            marked = next((p for p, _ in t.inputs if p.startswith(("dmg:", "doom:"))), None)
            return None if marked is None else self._kind_in(f"bf:{marked.split(':', 1)[1]}")
        if t.provenance.get("effect") not in {"destroyPermanent", "dealDamage"} or t.provenance.get("regenerated") or \
                t.provenance.get("fizzle"):
            return None
        target = str(t.provenance.get("target"))
        return next((k for p, _ in t.inputs if (k := self._kind_in(p)) is not None and k[1] == target
                     and any(place.startswith(f"gy:{k[0]}") for place, _ in t.outputs)), None)

    def own_entries(self) -> None:
        """"You may pay 2 life. If you don't, it enters tapped", "it enters tapped unless you control ..." (`_own_entry`):
        each move that puts the card there tapped has a second one where it enters untapped, the life paid or the
        condition met, and its triggers that ask for that ("when it enters untapped", `ready_etb`). Run once every
        move that puts a card onto the battlefield is made."""
        asked = {(q, name): asks for q, cards in self.definitions.items() for name, d in cards.items()
                 if _is_type(d, "Land") and (asks := _own_entry(d)) is not None}
        read: dict[tuple[str, str], tuple[list[Guard], list[Guard]] | None] = {}
        for t in list(self.net.transitions.values()) if asked else ():
            for place, _ in list(t.outputs):
                zone, _, rest = place.partition(":")
                q, _, name = rest.partition(":")
                if zone != "tapped" or (q, name) not in asked or not any(p == f"perms:{q}" for p, _ in t.outputs) or \
                        any(p.split(":", 1)[-1] == rest and p.split(":", 1)[0] in IDLE_ZONES for p, _ in t.inputs):
                    continue
                tapped: list[Guard]
                ready: list[Guard]
                how, what = asked[q, name]
                paid = [(f"lifeLost:{q}", const(what))] if how == "life" else []
                if how == "life":
                    tapped, ready = [], life_payable(q, [const(what)])
                else:
                    if (q, name) not in read:
                        read[q, name] = self.condition_read(what, q, name, 0)
                        if read[q, name] is None:
                            self.net.unclassified["entersTapped:condition"] += 1
                    if (found := read[q, name]) is None:
                        continue
                    tapped, ready = found
                waits = [(self._pending_enter(q, name, f"ready{index}", ins, outs, more, optional=optional), const(1))
                         for index, (ins, outs, more), optional in self.ready_etb.get(f"{q}:{name}", [])]
                self.net.add(replace(
                    t, id=f"{t.id}:untapped", inputs=list(t.inputs), reads=list(t.reads), resets=list(t.resets),
                    transfers=list(t.transfers), guards=[*t.guards, *ready],
                    outputs=[*((f"bf:{rest}" if p == place else p, x) for p, x in t.outputs), *paid, *waits],
                    provenance={**t.provenance, "untapped": name}))
                t.guards = [*t.guards, *tapped]
                if how == "life":
                    t.provenance = {**t.provenance, "tapped": name}
                break

    def counted_entries(self) -> None:
        """"This enters with a +1/+1 counter on it for each creature card in your graveyard": each move that puts it onto
        the battlefield puts as many as there are then, the cards the same move puts there (its costs) included, and
        itself when it comes from there. Run once every move that puts a card onto the battlefield is made."""
        for side in self.net.players:
            for name, definition in sorted(self.definitions[side].items()):
                for count, sign in _counted_entry(definition):
                    if (side, name) not in self.net.kinds or not _reads_places(count):
                        self.net.unclassified["entersWith:counters"] += 1
                        continue
                    amount = self._board_number(count, side)
                    here = {f"{zone}:{side}:{name}" for zone in IDLE_ZONES}
                    for t in self.net.transitions.values():
                        if not any(p in here for p, _ in t.outputs) or \
                                not any(p == f"perms:{side}" for p, _ in t.outputs) or any(p in here for p, _ in t.inputs):
                            continue
                        own = {f"gy:{side}", f"gy:{side}:{name}"}
                        added = sum(c * (w.constant() or 0.0) for c, place, _ in amount.terms for p, w in t.outputs
                                    if p == place and place.startswith("gy:"))
                        gone = sum(c * (w.constant() or 0.0) for c, place, _ in amount.terms for p, w in t.inputs
                                   if p == place and p not in own)
                        n = Lin(amount.const + added - gone, amount.terms, floor=0.0)
                        size = Lin(sign * n.const, tuple((sign * c, p, h) for c, p, h in n.terms), floor=0.0 if sign > 0 else -BIG_GUARD)
                        t.outputs = [*t.outputs, (f"boost:{side}:{name}", size), (f"tough:{side}:{name}", size),
                                     (self.net.place(f"{'ctr' if sign > 0 else 'mctr'}:{side}:{name}", "rule", side), n)]

    def _board_number(self, count: Mapping[str, Any], side: str) -> Lin:
        """A number `_reads_places` accepts, as the board stands before the permanent is there."""
        kind = count.get("kind")
        if kind == "integer":
            return Lin(float(count.get("value") or 0))
        if kind in {"add", "multiply", "subtract"}:
            left, right = self._board_number(count["left"], side), self._board_number(count["right"], side)
            if kind == "multiply":
                by, n = (left.const, right) if not left.terms else (right.const, left)
                return Lin(by * n.const, tuple((by * c, p, h) for c, p, h in n.terms))
            by = -1.0 if kind == "subtract" else 1.0
            return Lin(left.const + by * right.const, (*left.terms, *((by * c, p, h) for c, p, h in right.terms)))
        read = {k: v for k, v in count.items() if k != "excludeSource"}
        if kind == "countPermanents" or not count.get("allPlayers"):
            found = [self.quantity(read, side)]
        else:
            found = [self.quantity({**read, "allPlayers": False}, q) for q in self.net.players]
        return Lin(sum(n.const for n in found if isinstance(n, Lin)), tuple(t for n in found if isinstance(n, Lin) for t in n.terms))

    def enters_tapped(self) -> None:
        """"Creatures your opponents control enter tapped" (`permanentsEnterTapped`, CR 614.13):
        while a source is there (`entersTapped:`), what the filter accepts enters on its `tapped`
        place rather than ready or just arrived. A creature entering attacking keeps its place."""
        reached: dict[str, list[str]] = {}
        for place, q, where in self.enter_tapped:
            cards = {(q, name): definition for name, definition in self.definitions.get(q, {}).items()
                     if not _is_type(definition, "Creature")}
            for (side, kind), info in self.net.kinds.items():
                if side == q and kind not in UNKNOWN_KINDS:
                    cards[(q, kind)] = self.definitions[q].get(str(info.get("card") or kind)) or {}
            for (_, name), definition in cards.items():
                body = self.net.kinds.get((q, name))
                if where and not (self._matches(definition, where) if body is None or not definition else
                                  self.kind_accepts(definition, body, where)):
                    continue
                for zone in ("bf", "new"):
                    if f"{zone}:{q}:{name}" in self.net.places:
                        reached.setdefault(f"{zone}:{q}:{name}", []).append(place)
        for t in self.net.transitions.values() if reached else ():
            if t.kind in {"clear", "pass"}:
                continue
            if not any(p in reached for p, _ in t.outputs):
                continue
            entering = {q for p, _ in t.outputs for q in self.net.players if p == f"perms:{q}"}
            outputs: list[tuple[str, Expr]] = []
            for p, w in t.outputs:
                places = reached.get(p)
                if not places:
                    outputs.append((p, w))
                    continue
                q, _, name = p.partition(":")[2].partition(":")
                here = any(a.split(":", 2)[1:] == [q, name] and a.split(":", 1)[0] in IDLE_ZONES for a, _ in t.inputs)
                if q not in entering or here and not t.provenance.get("picks"):
                    outputs.append((p, w))
                    continue
                untapped: Expr = w
                for place in places:
                    untapped = Unless(place, untapped)
                outputs += [(p, untapped), (f"tapped:{q}:{name}", Least(w, _while(places)))]
            t.outputs = outputs

    def untaps_entered(self) -> None:
        """"Whenever a permanent enters tapped and under your control, untap it" (`untapped_entries`): each move that
        puts one there tapped asks for one untap per copy of the card (`untapOwed:side:kind`). Each resolves in its
        turn: between two, the permanent may be tapped again for its mana (CR 603.3, 117.1b), but no land is played,
        nothing is cast at sorcery speed and no step ends. Run once every entry's zone is known."""
        for side in self.net.players:
            sources = [(name, index) for q, name, index in self.untapped_entries if q == side]
            if not sources:
                continue
            present = Lin(0.0, tuple(term for name, _ in sources for term in self.on_battlefield(side, name).terms))
            owed: dict[str, str] = {}
            for t in self.net.transitions.values():
                if not any(p == f"perms:{side}" for p, _ in t.outputs):
                    continue
                left = {p.split(":", 2)[2] for p, _ in t.inputs if p.count(":") >= 2 and p.startswith(
                    tuple(f"{zone}:{side}:" for zone in IDLE_ZONES))}
                for p, w in list(t.outputs):
                    zone, _, rest = p.partition(":")
                    kind = rest.partition(":")[2]
                    if zone != "tapped" or not rest.startswith(f"{side}:") or kind in left and not t.provenance.get("picks"):
                        continue
                    owed[kind] = self.net.place(f"untapOwed:{side}:{kind}", "rule", side)
                    t.outputs.append((owed[kind], Least(present, _wherever(w))))
            waits = [Guard(place, "<=", const(0), ORDER) for place in sorted(owed.values())]
            for t in self.net.transitions.values() if waits else ():
                if t.kind == "pass" or t.side == side and (t.kind == "land" or t.kind in PRIORITY_MOVES and any(
                        p == sorcery_window(side) for p, _ in t.reads)):
                    t.guards.extend(waits)
            name, index = sources[0]
            for kind, place in sorted(owed.items()):
                body = self.net.kinds.get((side, kind))
                sick = body is not None and "haste" not in (body.get("keywords") or ())
                there = Least(const(1), tokens(f"tapped:{side}:{kind}"))
                self.net.add(Transition(
                    f"trigger:{side}:{name}:{index}:{kind}", "trigger", side, name, f"{name} untaps {kind}",
                    inputs=[(place, const(1)), (f"tapped:{side}:{kind}", there)],
                    outputs=[(self.net.place(f"{'new' if sick else 'bf'}:{side}:{kind}", "card", side), there)],
                    provenance={"card": name, "ability": index, "path": f"rules[{index}]", "owes": place}))

    def draws_replaced(self) -> None:
        """"As long as you have one or fewer cards in hand, if you would draw one or more cards, you draw that many
        cards plus one instead" (`more_drawn`, CR 614.11): every request to draw asks for one more, the hand counted
        as the request is made (what the move takes from it and puts into it included). Run last."""
        for side, name, more, most in self.more_drawn:
            request, hand = f"drawReq:{side}", f"hand:{side}"
            for t in self.net.transitions.values():
                asked = [w for p, w in t.outputs if p == request]
                if not asked or any(p == request for p, _ in t.inputs):
                    continue
                here = self.on_battlefield(side, name)
                arriving = sum(w.constant() or 0.0 for p, w in t.outputs if p in {f"{z}:{side}:{name}" for z in IDLE_ZONES})
                held = sum(w.constant() or 0.0 for p, w in t.outputs if p == hand) - \
                    sum(w.constant() or 0.0 for p, w in t.inputs if p == hand)
                small = Lin(BIG_GUARD * (most + 1 - held), ((-BIG_GUARD, hand, False),), floor=0.0)
                one = Lin(more * (here.const + arriving), tuple((more * c, p, h) for c, p, h in here.terms))
                t.outputs.append((request, Least(Least(one, small), _wherever(asked[0]))))

    def exiles_counted(self) -> None:
        """"If a card was put into exile this turn" (`cardEnteredExile`): every move that puts
        cards into exile counts them (`exiledThisTurn`, reset as a turn starts), one that returns
        at once included. Only when a rule reads it."""
        counted = "exiledThisTurn"
        if counted not in self.net.places:
            return
        zones = {f"exile:{q}" for q in self.net.players}
        for t in self.net.transitions.values():
            put = [w for p, w in t.outputs if p in zones] + [tokens(a) for a, b in t.transfers if b in zones]
            if not put and t.provenance.get("effect") == "exilePermanent" and t.provenance.get("picks"):
                put = [const(1)]
            t.outputs += [(counted, w) for w in put]


def _wherever(weight: Expr) -> Expr:
    """Without bound where a weight is one or more, 0 where it is 0."""
    if isinstance(weight, Least):
        return Least(_wherever(weight.a), _wherever(weight.b))
    if isinstance(weight, Unless):
        return Unless(weight.place, _wherever(weight.inner))
    assert isinstance(weight, Lin)
    return Lin(BIG_GUARD * weight.const, tuple((BIG_GUARD * c, p, h) for c, p, h in weight.terms), floor=0.0)


def _while(places: list[str]) -> Lin:
    """Without bound while one of these places holds a token, 0 otherwise."""
    return Lin(0.0, tuple((BIG_GUARD, p, False) for p in places))


def _without(weight: Expr, spared: set[str]) -> Expr:
    """A count of what a sweep takes, less the places it spares."""
    return replace(weight, terms=tuple(term for term in weight.terms if term[1] not in spared)) \
        if isinstance(weight, Lin) and weight.terms else weight

"""Net builder: the triggered abilities waiting on the stack, batch by batch.

Triggers set off at once are put on the stack together, above whatever waits there, and the last
object put there resolves first (CR 405.5, 603.3b). So the newest batch resolves completely before an
older one. Inside a batch my triggers resolve in the order I choose, after those of the player who is
not active have.

`trig:` places hold the newest batch. Only where a resolution (or an answer of the opponent) may set
off a trigger while another waits does the net keep the older batches, in levels: `below:1:<trig
place>`, `below:2:...`, and how many triggers each level holds in `below:<level>`. Such a move pushes
what is left one level down (transfers); an urgent step brings the next batch back up once the newest
is empty and everything it asked for is done."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace

from .petri_build_riot import RiotBuilder
from .petri_net import (
    AFTER_CHECKS,
    BIG_GUARD,
    ORDER,
    Expr,
    Guard,
    Lin,
    Transition,
    const,
    expr_reads,
    tokens,
)
from .petri_zones import instant_window, sorcery_window

LEVELS = 3
"""The older batches told apart. A trigger that would push a fourth one does not resolve: the line
stops there (`below:1` holds every move of mine back), so nothing is proved through it."""
REQUESTS = ("drawReq:", "discardReq:", "edict:", "owed:", "prolif:", "retarget:")
"""What a resolution asks for and is still part of it, or comes before any older trigger."""
OWN_MOVES = frozenset({"cast", "activate", "land", "attack", "pass"})


def _below(level: int, place: str) -> str:
    return f"below:{level}:{place}" if level else place


class BatchBuilder(RiotBuilder):
    """The order of the waiting triggers."""

    def trigger_batches(self) -> None:
        """Run last, once every guard is known: the levels where two batches can wait together,
        then the order inside a batch (`_order_in_batch`)."""
        asking: dict[str, bool] = {}
        for t in self.net.transitions.values():
            if t.kind == "trigger" and not t.provenance.get("noTarget"):
                for place, _ in t.inputs:
                    if place.startswith("trig:"):
                        asking[place] = asking.get(place, False) or not t.urgent
        # an opponent's trigger with a choice is one of their answers: it waits for no batch of mine
        mine = sorted(p for p in asking if p.startswith("trig:me:"))
        theirs = sorted(p for p, asked in asking.items() if p.startswith("trig:opponent:") and not asked)
        asks = [p for p in mine if asking[p]]
        pushing = self._pushing({*mine, *theirs}, bool(asks))
        if len(mine) + len(theirs) > 1 and pushing:
            self._levels([*mine, *theirs], pushing)
        self._order_in_batch(mine, asks, theirs)

    def _pushing(self, waiting: set[str], asks: bool) -> list[Transition]:
        """The moves that may set off a trigger while another waits: the resolution of a trigger,
        and, while one asks me something, what the opponent does at instant speed. A trigger of
        mine put on the stack with its target (`held_targets`) is above the others of its batch."""
        # what follows by itself (a death, a draw asked for), by the changes that may enable it
        readers: dict[tuple[str, bool], list[Transition]] = defaultdict(list)
        for t in self.net.transitions.values():
            if t.kind != "trigger" and (t.urgent or any(p.startswith(REQUESTS) for p, _ in t.inputs)):
                for change in _enabled_by(t):
                    readers[change].append(t)
        window = instant_window("opponent")

        def sets_off(t: Transition) -> bool:
            seen: set[tuple[str, bool]] = set()
            todo, done = [t], {t.id}
            while todo:
                step = todo.pop()
                if any(p in waiting for p, _ in step.outputs):
                    return True
                for change in _changes(step) - seen:
                    seen.add(change)
                    for r in readers.get(change, ()):
                        if r.id not in done:
                            done.add(r.id)
                            todo.append(r)
            return False

        return [t for t in self.net.transitions.values()
                if (t.kind == "trigger" and any(p in waiting for p, _ in t.inputs)
                    and (t.provenance.get("held") or t.outputs and sets_off(t)))
                or asks and t.side == "opponent" and t.kind in {"cast", "activate"} and not t.urgent
                and any(p == window for p, _ in (*t.reads, *t.inputs)) and sets_off(t)]

    def _levels(self, places: list[str], pushing: list[Transition]) -> None:
        net = self.net
        held = [mark for mark in net.resolvers if mark.startswith("held:me:")]
        if held:
            # a move of mine waiting on the stack is one of its objects: it resolves from the top
            net.held_top = net.place("trigHeld", "rule", "me", conserved=False)
            places = [*places, net.held_top]
        # the amount an event gave its triggers goes with them (`_event_amount`)
        carried = [*places, *(self.event_amounts[p] for p in places if p in self.event_amounts)]
        for level in range(1, LEVELS + 1):
            net.place(f"below:{level}", "rule", None, conserved=False)
            for place in carried:
                net.place(_below(level, place), "rule", net.places[place].side, conserved=False)

        def shift(source: int) -> list[tuple[str, str]]:
            """The batch of level `source` goes to the level above it."""
            counts = [(f"below:{source}", f"below:{source - 1}")] if source > 1 else []
            return [*counts, *((_below(source, p), _below(source - 1, p)) for p in carried)]

        push = [arc for level in range(LEVELS - 1, -1, -1) for arc in (
            *([(f"below:{level}", f"below:{level + 1}")] if level else []),
            *((_below(level, p), _below(level + 1, p)) for p in carried))]
        listed = set(places)
        total = tuple((1.0, p, False) for p in places)
        empty = Guard(places[0], "<=", Lin(0.0, tuple((-1.0, p, False) for p in places[1:]), floor=-BIG_GUARD), ORDER)
        room = Guard(f"below:{LEVELS}", "<=", const(0), ORDER)
        for t in pushing:
            taken = sum(w.constant() or 1.0 for p, w in t.inputs if p in listed)
            t.transfers = [*t.transfers, *push]
            t.outputs = [*t.outputs, ("below:1", Lin(-taken, total, floor=0.0))]
            t.guards = [*t.guards, room]
        clear = Guard("below:1", "<=", const(0), ORDER)
        for t in net.transitions.values():
            mark = t.provenance.get("held")
            if held and mark in net.resolvers:
                if t.kind == "resolve":
                    t.inputs = [*t.inputs, (net.held_top, const(1))]
                elif t.kind == "trigger":  # above what is left of its batch, which it has pushed
                    t.outputs = [*t.outputs, (net.held_top, const(1))]
                else:  # below the triggers its cost sets off
                    t.outputs = [*t.outputs, (_below(1, net.held_top), const(1)), ("below:1", const(1))]
            if t.side == "me" and t.kind in OWN_MOVES and not t.urgent or t.kind == "pass":
                t.guards = [*t.guards, clear]
            # the cards the waiting triggers name, whatever batch they are in (`event_objects_kept`)
            t.inputs = [(p, _all_levels(w, listed) if p.startswith("there:") else w) for p, w in t.inputs]
        requests = [Guard(p, "<=", const(0), ORDER) for p in sorted(net.places) if p.startswith(REQUESTS)]
        order = AFTER_CHECKS - 1

        def step(name: str, label: str, level: int, guards: list[Guard], *, merged: bool = False) -> None:
            """The batches from `level` on go up one level."""
            net.add(Transition(
                f"batch:{name}", "clear", None, None, label, urgent=True, priority=order, guards=guards,
                inputs=[(f"below:{level}", tokens(f"below:{level}"))] if level == 1 else [],
                transfers=[arc for source in range(level, LEVELS + 1) for arc in shift(source)],
                provenance={"batch": level, "merged": merged}))

        step("up", "the next batch of triggers is on top", 1, [Guard("below:1", ">=", const(1)), empty, *requests])
        for level in range(2, LEVELS + 1):
            here, over = f"below:{level}", f"below:{level - 1}"
            step(f"gap{level}", "no batch between two others", level,
                 [Guard(here, ">=", const(1)), Guard(over, "<=", const(0))])
            # two batches of one trigger each way are one: no order to tell apart
            for place in places:
                step(f"same{level}:{place}", "two batches of the same trigger", level,
                     [Guard(here, ">=", const(1)), Guard(over, ">=", const(1)),
                      Guard(_below(level, place), ">=", tokens(here)),
                      Guard(_below(level - 1, place), ">=", tokens(over))], merged=True)

    def _order_in_batch(self, mine: list[str], asks: list[str], theirs: list[str]) -> None:
        """The triggers of the newest batch: those of the player who is not active are above
        (CR 603.3b). Mine resolve in the order I choose: in my main phases, while one of them asks
        me something (a "you may", a target: a move of mine), those with nothing to choose are moves
        too (`~ordered`) instead of resolving first. Otherwise they resolve first, one of the
        orders I may choose."""
        forced = [p for p in mine if p not in asks]
        turn = {q: tuple((BIG_GUARD, p, False) for p in sorted(self.net.places) if p.startswith(f"phase:{q}:"))
                for q in ("me", "opponent")}
        mover = {place: [t for t in self.net.transitions.values() if t.kind == "trigger" and t.urgent
                         and any(p == place for p, _ in t.inputs)] for place in (*forced, *theirs)}
        if forced and theirs:
            for own, other, active in ((forced, theirs, "opponent"), (theirs, forced, "me")):
                # while the other player's wait, unless it is that player's turn
                wait = Guard(other[0], "<=", Lin(0.0, (*((-1.0, p, False) for p in other[1:]), *turn[active]),
                                                 floor=-BIG_GUARD), ORDER)
                for t in {t.id: t for p in own for t in mover[p]}.values():
                    t.guards = [*t.guards, wait]
        if not asks or not forced:
            return
        window = sorcery_window("me")
        rest = tuple((-1.0, p, False) for p in asks[1:])
        for t in {t.id: t for p in forced for t in mover[p]}.values():
            self.net.add(replace(
                t, id=f"{t.id}~ordered", urgent=False, priority=0, inputs=list(t.inputs), outputs=list(t.outputs),
                resets=list(t.resets), transfers=list(t.transfers), provenance=dict(t.provenance),
                reads=[*t.reads, (window, const(1))],
                guards=[*t.guards, Guard(asks[0], ">=", Lin(1.0, rest, floor=-BIG_GUARD), ORDER)]))
            # by itself: none that asks waits, or this is no main phase of mine
            t.guards = [*t.guards, Guard(asks[0], "<=", Lin(BIG_GUARD, (*rest, (-BIG_GUARD, window, False)),
                                                            floor=-BIG_GUARD), ORDER)]


def _changes(t: Transition) -> set[tuple[str, bool]]:
    """What `t` changes: (place, whether it grows), both ways when that depends on the position."""
    out = {(p, False) for p in (*(p for p, _ in t.inputs), *t.resets, *(a for a, _ in t.transfers))}
    out |= {(b, True) for _, b in t.transfers}
    for place, weight in (*t.outputs, *t.inputs):
        amount, taken = weight.constant(), (place, weight) not in t.outputs
        if amount is None:
            signed = not isinstance(weight, Lin) or weight.floor < 0
            out |= {(place, not taken), *([(place, taken)] if signed else [])}
        elif amount:
            out.add((place, (amount > 0) != taken))
    return out


def _enabled_by(t: Transition) -> set[tuple[str, bool]]:
    """The changes that may enable `t`: (place, whether it grows)."""
    out = {(p, True) for p, w in (*t.inputs, *t.reads) if w.constant() is None and isinstance(w, Lin) and w.const > 0
           or (w.constant() or 0.0) > 0}
    for guard in t.guards:
        above = guard.op == ">="
        out.add((guard.place, above))
        if isinstance(guard.rhs, Lin):
            out |= {(p, (c < 0) == above) for c, p, _ in guard.rhs.terms}
        else:
            out |= {(p, way) for p in expr_reads(guard.rhs) for way in (True, False)}
    return out


def _all_levels(weight: Expr, places: set[str]) -> Expr:
    """`weight` reading the triggers of every batch where it read those of the newest."""
    if not isinstance(weight, Lin):
        return weight
    more = tuple((c, _below(level, p), h) for c, p, h in weight.terms if p in places for level in range(1, LEVELS + 1))
    return Lin(weight.const, (*weight.terms, *more), weight.floor) if more else weight

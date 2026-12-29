"""What happens in a proved combo, as facts: who does what, to what, at what cost, and what one lap leaves.

The detector proves a loop by playing it (`combo_machine`). `account` has the same machine play the same loop
again and writes down every change of position, effect by effect, as plain data. Nothing is read from the
machine's sentences, and nothing is guessed: a proof that does not come out the same gives no account, and a
change with no name here is kept as `other`, which no sentence can be made of (`combo_text`).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

from .combo_machine import (
    BATTLEFIELD,
    EXILE,
    EXTRAS,
    GAINS,
    HAND,
    IGNORED,
    LANDS,
    MAX_OBJECTS,
    ME,
    OPPONENT,
    STACK,
    STASH,
    SYMBOLS,
    TOP,
    Item,
    Log,
    Loop,
    Machine,
    Obj,
    Unknown,
    World,
    _kind,
    parse_mana,
    walk,
)

Fact = dict[str, Any]
FUSED = frozenset({"simultaneous", "optionalEffects", "chooseOneEffect", "conditional", "conditionalEffect", "bind",
                   "forEachPlayer", "forEachObject", "forEach", "optionalPayCostPerformEffects", "optionalAction",
                   "chooseCards", "choosePermanents", "sacrificePermanents"})
"""Effects made of others, or choices: what they change is told by the effects inside them."""


class Trail(tuple[str, ...]):
    """A log of the machine that also carries what each effect changed."""

    facts: tuple[tuple[str, Mapping[str, Any], World, World], ...] = ()

    @classmethod
    def of(cls, log: Sequence[str], facts: Sequence[Any]) -> Trail:
        out = cls(log)
        out.facts = tuple(facts)
        return out

    def __add__(self, other: Any) -> Trail:
        return Trail.of(tuple(self) + tuple(other), self.facts + getattr(other, "facts", ()))

    def __radd__(self, other: Any) -> Trail:
        return Trail.of(tuple(other) + tuple(self), getattr(other, "facts", ()) + self.facts)


class Witness(Machine):
    """The machine, remembering the path of its proof; `retell` plays one step of it again and says what it did."""

    path: list[tuple[World, World | None, Log]]
    first = 0
    _trail: Any = ()
    _actor: tuple[str, Any, int] = ("", None, -1)

    def _proof(self, nodes: Any, first: int, last: int, end: World, log: Log, gain: dict[str, float],
               names: Sequence[str]) -> Loop:
        line, index = [], last
        while index >= 0:
            line.append(index)
            index = nodes[index].parent
        line.reverse()
        worlds = [nodes[i].world for i in line] + [end]
        logs = [nodes[i].log for i in line] + [log]
        # A line that begins with an opening has it as its root: the position before it is the start itself.
        root = None if line[0] == 0 else nodes[0].world
        self.path = [(worlds[0], root, logs[0])] + [(w, worlds[i], logs[i + 1]) for i, w in enumerate(worlds[1:])]
        self.first = line.index(first)
        return super()._proof(nodes, first, last, end, log, gain, names)

    # -- one step, with its changes ------------------------------------------------------------------------------

    def effect(self, world: World, effect: Mapping[str, Any], context: dict[str, Any]) -> Iterator[Any]:
        kind = _kind(effect)
        if kind == "discardCards":
            effect = {**effect, "who": tuple(self.side(effect.get("player"), context)), "n": int(self.number(world, effect.get("count"), context))}
        for after, bound, log in super().effect(world, effect, context):
            if kind in FUSED or getattr(log, "facts", None):
                yield after, bound, log if isinstance(log, Trail) else Trail(log)
            else:
                yield after, bound, Trail.of(log, [(kind, effect, world, after)])

    def _do_optionalPayCostPerformEffects(self, world: World, effect: Any, context: Any) -> Iterator[Any]:
        """As the machine does it, the payment kept as a fact of its own."""
        self._mine(effect, context)
        cost = effect.get("cost") or {}
        for paid, bound, log in self.pay_cost(world, cost, context, None):
            text = () if log else (f"pay {cost.get('manaCost')}",)
            told = Trail.of((*log, *text), [("payment", cost, world, paid)])
            for after, last, more in self.run(paid, effect.get("effects") or [], bound):
                yield after, last, told + more
        yield from self.run(world, effect.get("declineEffects") or [], context)

    def run(self, world: World, effects: Any, context: Any) -> Iterator[Any]:
        for final, last, log in super().run(world, effects, context):
            self._trail = log
            yield final, last, log

    def _activate(self, world: World, source: Obj, index: int) -> Iterator[tuple[World, Log]]:
        for out in super()._activate(world, source, index):
            self._actor = ("activate", source.id, index)
            yield out

    def _cast(self, world: World, source: Obj, free: bool, once: int | None) -> Iterator[tuple[World, Log]]:
        for out in super()._cast(world, source, free, once):
            self._actor = ("cast", source.id, -1 if once is None else once)
            yield out

    def settle(self, world: World, log: Log) -> Iterator[tuple[World, Log]]:
        trail = self._trail
        for after, said in super().settle(world, log):
            self._settled = (world, trail)
            yield after, said

    def retell(self, before: World, after: World, log: Log) -> tuple[str, Any, int, World, Any] | None:
        """(what was done, by which object, with which ability or permission, the position before state-based
        actions, the trail of effects) of the step that leads from one position to the other."""
        self._trail = ()
        if before.stack:
            try:
                for world, said in self._resolve(before):
                    if world == after and said == log:
                        return ("resolve", before.stack[-1].source, before.stack[-1].program, *self._settled)
            except Unknown:
                pass
        for world, said in self.moves(before):
            if world == after and said == log and self._actor[0]:
                return (*self._actor, *self._settled)
        return None


def _permission(world: World, machine: Machine, card: str, zone: str) -> str | None:
    """The permanent that lets the card be cast from there, or free."""
    for modifier, giver in machine.statics(world, "castingPermission", "playCardsFromTopLibrary"):
        where = TOP if modifier["kind"] == "playCardsFromTopLibrary" else str(_kind(modifier.get("sourceZone")) or modifier.get("sourceZone"))
        if where == zone and machine.fits(world, Obj(-1, card, zone), modifier.get("where"), {}):
            return giver.card
    return None


class _Teller:
    """Turns the steps of a proof into facts. Objects are named by their card and by what tells them apart."""

    def __init__(self, machine: Witness) -> None:
        self.machine = machine
        self.born: dict[int, int] = {}
        """Token -> the step that made it."""
        self.now = 0

    def ref(self, world: World, index: Any) -> Fact:
        if index in {ME, OPPONENT}:
            return {"is": "you" if index == ME else "opponent"}
        if index == LANDS:
            return {"is": "lands"}
        target = self.machine.get(world, index)
        if target is None:
            return {"is": "gone"}
        info = self.machine.info(target.card)
        out: Fact = {"is": "card", "card": self.machine.title(target.card), "id": index, "zone": target.zone}
        if target.card in EXTRAS:
            return {**out, "is": "extra", "card": target.card}
        if target.token and "tokenColors" in info.definition:
            out["is"] = "token"
        same = [o for o in world.objects if o.card == target.card and o.id != index and o.zone == target.zone]
        if target.token and index in self.born and out["is"] == "card":
            twins = sum(1 for o in same if self.born.get(o.id) == self.born[index])
            out["which"] = "a new" if twins else "new"
        elif same and not target.token:
            out["which"] = "first" if all(o.token for o in same) else "one"
        return out

    # -- what changed between two positions ------------------------------------------------------------------------

    def changes(self, old: World, new: World, kind: str = "", effect: Any = None) -> list[Fact]:
        out: list[Fact] = []
        if kind == "discardCards":
            out += [{"t": "discard", "n": effect["n"], "to": {"is": "you" if who == ME else "opponent"}} for who in effect["who"]]
        if kind == "installDelayedStepTrigger":
            ends = {_kind(e) for e in effect.get("effects") or []}
            way = "sacrifice" if "sacrificePermanent" in ends else "exile" if ends & {"exilePermanent", "moveCards"} else None
            out.append({"t": "ends", "way": way, "step": effect.get("step")} if way and effect.get("step") == "endStep" else {"t": "other", "kind": kind})
        if kind == "createTokens":
            out += [_ends(e.get("ability") or {}) for e in (effect.get("token") or {}).get("except") or [] if _kind(e) == "grantAbility"]
        before, after = {o.id: o for o in old.objects}, {o.id: o for o in new.objects}
        made: dict[tuple[str, bool, bool, bool], list[int]] = {}
        for index, target in after.items():
            if index not in before and target.token:
                self.born[index] = self.now
                copied = "tokenColors" not in self.machine.info(target.card).definition
                made.setdefault((target.card, copied, "haste" in target.flags, target.tapped), []).append(index)
        for (card, copied, haste, tapped), ids in made.items():
            creature = "Creature" in self.machine.info(card).type_line
            out.append({"t": "make", "card": self.machine.title(card), "copy": copied, "n": len(ids), "haste": haste,
                        "tapped": tapped, "creature": creature})
        for index, was in before.items():
            here = after.get(index)
            if here is None or here.zone != was.zone:
                out.append({"t": "move", "ref": self.ref(old, index), "from": was.zone,
                            "to": here.zone if here else "gone", "tapped": bool(here and here.tapped),
                            "counters": dict(here.counters) if here else {}})
                continue
            if here.tapped != was.tapped:
                out.append({"t": "tap" if here.tapped else "untap", "ref": self.ref(old, index)})
            if here.counters != was.counters:
                a, b = Counter(dict(was.counters)), Counter(dict(here.counters))
                out += [{"t": "counters", "ref": self.ref(old, index), "counter": c, "n": b[c] - a[c]}
                        for c in sorted({*a, *b}) if a[c] != b[c]]
            if here.host != was.host and here.host is not None:
                out.append({"t": "attach", "ref": self.ref(old, index), "to": self.ref(new, here.host)})
            if here.flags != was.flags:
                out += [{"t": "colour" if f.startswith("colour:") else "keyword", "ref": self.ref(old, index), "is": f.removeprefix("colour:")}
                        for f in sorted(here.flags - was.flags)]
            if here.damage != was.damage:
                out.append({"t": "damage", "to": self.ref(old, index), "n": here.damage - was.damage})
        boosted = [e for e in new.events[len(old.events):] if e and e[0] == "boosted"]
        out += [{"t": "boost", "ref": self.ref(new, e[1]), "p": e[2], "n": e[3]} for e in boosted]
        out += [c for c in self._totals(old, new, kind) if not (boosted and c["t"] == "power")]
        if kind and not out and kind not in IGNORED and kind not in FUSED and old._replace(events=(), links=()) != new._replace(events=(), links=()):
            out.append({"t": "other", "kind": kind})
        return out

    def _totals(self, old: World, new: World, kind: str) -> list[Fact]:
        out: list[Fact] = []
        for name, a, b in zip(GAINS, old.gain, new.gain, strict=True):
            if b == a or name == "casts":
                continue
            what = {"damage": "lose" if kind == "loseLife" else "damage", "selfMill": "selfmill", "draws": "draw", "turns": "turn",
                    "ventures": "venture"}.get(name, name)
            out.append({"t": what, "n": b - a, **({"to": {"is": "opponent"}} if name == "damage" else {})})
        if new.life != old.life:
            out.append({"t": "life", "n": new.life - old.life})
        mana = {s: n - o for s, n, o in zip(SYMBOLS, new.mana, old.mana, strict=True) if n != o}
        if mana:
            out.append({"t": "mana", "of": mana, "n": sum(mana.values()),
                        "lands": "back" if kind.startswith("move") else "untap" if kind.startswith("untap") else None})
        for item in new.stack[len(old.stack):]:
            program = self.machine.programs[item.program] if item.program >= 0 else None
            out.append({"t": "copyspell", "card": program.card if program else "", "cast": new.gain != old.gain,
                        "targets": [self.ref(new, i) for i in self.machine._aimed(item)]})
        return out

    # -- a step --------------------------------------------------------------------------------------------------

    def opening(self, start: World, world: World, log: Log) -> Fact:
        words = {"You draw a card in any way": "draw", "You gain 1 life in any way": "gain", "The opponent loses 1 life in any way": "lose"}
        said = log[0] if log else ""
        if said in words:
            return {"do": "opening", "how": words[said], "changes": [], "after": []}
        card = next((o for o in start.objects if self.machine.name(start, o.id) + " enters the battlefield" == said), None)
        return {"do": "opening", "how": "enter" if card else "other", "actor": self.ref(start, card.id) if card else None,
                "changes": [], "after": []}

    def step(self, before: World, after: World, log: Log) -> Fact | None:
        """One step as facts, None when it could not be played again."""
        self.now += 1
        told = self.machine.retell(before, after, log)
        if told is None:
            return None
        do, index, program, settled, trail = told
        source = self.machine.get(before, index)
        out: Fact = {"do": do, "actor": self.ref(before, index), "changes": [], "after": [],
                     "program": program if do != "cast" else None}
        effects = list(getattr(trail, "facts", ()))
        if do == "resolve":
            item = before.stack[-1]
            self._resolved(out, item, before)
            opened = before._replace(stack=before.stack[:-1])
        elif do == "cast" and source is not None:
            self._was_cast(out, source, program, before, settled)
            effects = []
        else:
            out["ability"] = program
            text = self.machine.programs[program]
            out["mana"] = text.mana
            if source is not None and text.card != source.card:
                out["granted"] = self.machine.title(text.card)
            effects = effects if text.mana else []
            paid = effects[0][2] if effects else settled
            out["cost"] = self._costs(text.costs, before, paid, index)
            if not text.mana and len(settled.stack) > len(before.stack):
                out["targets"] = self._targets(settled.stack[-1], settled)
            # A mana ability whose effect gives something back to its own cost: the mana is told apart.
        if do != "cast":
            for kind, effect, old, new in effects:
                found = self.changes(old, new, kind, effect)
                for change in found:
                    change["by"] = kind
                    if change["t"] == "mana" and _per_creature(effect):
                        change["each"] = "Creature"
                out["changes"] += found
        if do == "resolve":
            if before.stack[-1].kind == "permanent":
                out["changes"] = [{"t": "move", "ref": self.ref(before, index), "from": STACK, "to": BATTLEFIELD, "by": "resolve",
                                   "tapped": False, "counters": {}}]
            del opened
            self._whole(before, out["changes"])
        out["after"] = self._state_based(settled, after)
        out["renewed"] = self._renewed(before, after)
        self._fuse(out)
        return out

    def _whole(self, before: World, changes: list[Fact]) -> None:
        """A copy of each creature I have, no more, no less."""
        mine = Counter(self.machine.title(o.card) for o in before.objects
                       if o.zone == BATTLEFIELD and "Creature" in self.machine.info(o.card).type_line)
        made: Counter[str] = Counter()
        copies = [c for c in changes if c["t"] == "make" and c["copy"]]
        for change in copies:
            made[change["card"]] += change["n"]
        if len(mine) > 1 and mine == made:
            for change in copies:
                change["all"] = True

    def _targets(self, item: Item, world: World) -> list[Fact]:
        return [self.ref(world, i) for i in self.machine._aimed(item)]

    def _resolved(self, out: Fact, item: Item, before: World) -> None:
        source = self.machine.get(before, item.source)
        out["item"], out["zone"] = item.kind, source.zone if source is not None else "gone"
        if item.kind == "permanent":
            return
        text = self.machine.programs[item.program]
        out["card"] = self.machine.title(text.card)
        out["targets"] = self._targets(item, before)
        if text.event is not None or item.program in {self.machine.info(text.card).persists, self.machine.info(text.card).undies}:
            out["item"] = "trigger"
            event = dict(item.binds).get("event") or ()
            pattern = text.event or {"kind": "comesBack"}
            out["when"] = {"kind": _kind(pattern), "self": tuple(event) == (item.source,) or _kind(pattern.get("object")) == "self",
                           "object": self.ref(before, event[0]) if event else None,
                           "events": sorted({_kind(n) for n in walk(pattern) if _kind(n)})}

    def _was_cast(self, out: Fact, source: Obj, once: int, before: World, settled: World) -> None:
        machine, info = self.machine, self.machine.info(source.card)
        spent = sum(before.mana) - sum(settled.mana)
        out["free"] = spent == 0 and info.mana_value > 0
        out["from"] = source.zone
        out["cost"] = {"mana": spent, "pips": self._pips(info.cost)} if spent else {}
        giver = machine.get(before, once)
        if giver is not None:
            out["with"], out["once"] = self.ref(before, giver.id), True
        elif out["free"] or source.zone != HAND:
            by = _permission(before, machine, source.card, source.zone)
            if by is not None and by != source.card:
                out["with"] = {"is": "card", "card": machine.title(by)}
        out["spell"] = info.spell
        moved = settled._replace(stack=before.stack, mana=before.mana, gain=before.gain)
        extra = self._costs(getattr(machine.programs[info.spells[0]], "extra", ()) if info.spell and info.spells else (), before, moved, source.id)
        out["cost"].update(extra)
        if info.spell and settled.stack:
            out["targets"] = self._targets(settled.stack[-1], settled)
            out["untargeted"] = not out["targets"] and any(_kind(n) == "target" or "target" in _kind(n).lower() for n in walk(info.definition.get("rules")))

    @staticmethod
    def _pips(cost: Any) -> dict[str, int]:
        return dict(Counter(p[0] for p in (cost or (0, ()))[1] if len(p) == 1))

    def _costs(self, costs: Sequence[Mapping[str, Any]], before: World, paid: World, own: int) -> Fact:
        out: Fact = {}
        generic, pips = 0, Counter[str]()
        for cost in (c for one in costs for c in (one, *(one.get("then") or []))):
            kind = _kind(cost)
            if kind == "payMana":
                more, colours = parse_mana(cost.get("manaCost"))
                generic += more + len(colours)
                pips.update(p[0] for p in colours if len(p) == 1)
            elif kind in {"tap", "untap"} and _kind(cost.get("object")) == "self":
                out[kind] = True
            elif kind == "discardHand":
                out["discard hand"] = True
            elif kind == "putCountersOnSource":
                had, has = before.objects, paid.objects
                if [o.counters for o in had if o.id == own] == [o.counters for o in has if o.id == own]:
                    out["prevented"] = str(cost.get("counter"))
            elif kind == "payLoyalty":
                out["loyalty"] = int(self.machine.number(before, cost.get("amount"), {}))
        if generic:
            out["mana"], out["pips"] = generic, dict(pips)
        if paid.life < before.life:
            out["life"] = before.life - paid.life
        names = {_kind(c) for one in costs for c in (one, *(one.get("then") or []))}
        after = {o.id: o for o in paid.objects}
        for was in before.objects:
            here = after.get(was.id)
            if (here.zone if here else None) != was.zone and not (here and here.zone == STACK):
                verb = "exile" if here and here.zone == EXILE else "return" if here and here.zone == HAND else \
                    "discard" if was.zone == HAND else "sacrifice"
                out.setdefault(verb, []).append({"is": "self"} if was.id == own else self.ref(before, was.id))
            elif here and here.tapped != was.tapped and was.id != own:
                out.setdefault("tap others" if here.tapped else "untap others", []).append(self.ref(before, was.id))
            elif here and here.counters != was.counters and "payLoyalty" not in names:
                a, b = Counter(dict(was.counters)), Counter(dict(here.counters))
                out.setdefault("counters", []).extend(
                    {"counter": c, "n": b[c] - a[c], "ref": {"is": "self"} if was.id == own else self.ref(before, was.id)}
                    for c in sorted({*a, *b}) if a[c] != b[c])
        return out

    def _state_based(self, settled: World, after: World) -> list[Fact]:
        """What the rules did on their own: a second legendary permanent, a creature with no toughness left."""
        out = []
        kept = {o.id: o for o in after.objects}
        for was in settled.objects:
            here = kept.get(was.id)
            if was.zone != BATTLEFIELD or (here is not None and here.zone == BATTLEFIELD):
                continue
            twin = next((o for o in after.objects if o.card == was.card and o.zone == BATTLEFIELD), None)
            legend = twin is not None and "Legendary" in self.machine.info(was.card).type_line
            out.append({"t": "legend" if legend else "dies", "ref": self.ref(settled, was.id),
                        "keep": self.ref(after, twin.id) if legend and twin is not None else None,
                        "fresh": bool(legend and twin is not None and was.used - twin.used)})
        return out

    def _renewed(self, before: World, after: World) -> list[Fact]:
        """Once-per-turn uses that came back, because the permanent left and entered again."""
        now = {o.id: o for o in after.objects}
        return [self.ref(after, o.id) for o in before.objects
                if "permission" in o.used and (here := now.get(o.id)) is not None and here.zone == BATTLEFIELD and not here.used]

    def _fuse(self, out: Fact) -> None:
        """A permanent exiled and returned by one text left and came back; a token given haste as it is made is a
        hasty token."""
        changes = out["changes"]
        for made in [c for c in changes if c["t"] == "make" and c["n"] == 1 and not c["haste"]]:
            given = next((c for c in changes if c["t"] == "keyword" and c["is"] == "haste" and c["ref"].get("card") == made["card"]
                          and c["ref"].get("which") == "new"), None)
            if given is not None:
                changes.remove(given)
                made["haste"] = True
        for back in [c for c in changes if c["t"] == "move" and c["to"] == BATTLEFIELD and c["from"] == EXILE]:
            gone = next((c for c in changes if c["t"] == "move" and c["to"] == EXILE and c["from"] == BATTLEFIELD
                         and c["ref"].get("card") == back["ref"].get("card")), None)
            if gone is not None:
                changes.remove(gone)
                back.update({"t": "blink"})


def _signature(step: Fact) -> tuple[Any, ...]:
    """What a step is, whatever the numbers and the copies."""
    return (step["do"], (step.get("actor") or {}).get("card"), step.get("ability"), step.get("item"), step.get("free"),
            tuple(sorted({(c["t"], (c.get("ref") or {}).get("card") or c.get("card"), c.get("from"), c.get("to") if isinstance(c.get("to"), str) else None)
                          for c in step["changes"]}, key=repr)),
            tuple(sorted({(t["is"], t.get("card")) for t in step.get("targets") or []}, key=repr)))


def _idle(step: Fact) -> bool:
    return step["do"] == "resolve" and not step["changes"] and not step["after"]


def _acts(step: Fact) -> bool:
    return bool(step["do"] in {"cast", "activate"})


def _mana_needed(steps: Sequence[Fact]) -> dict[str, Any]:
    """Mana to have before the first step: each cost is paid with what the line has made, and what is missing had
    to be there. Mana of any colour pays the colours first."""
    pool: Counter[str] = Counter()
    pips: Counter[str] = Counter()
    total = 0

    def spend(amount: int, order: Sequence[str]) -> int:
        for kind in order:
            used = min(amount, pool[kind])
            pool[kind] -= used
            amount -= used
        return amount

    for step in steps:
        cost = step.get("cost") or {}
        coloured = {k: int(v) for k, v in (cost.get("pips") or {}).items()}
        for kind, amount in coloured.items():
            missing = spend(amount, (kind, "*"))
            pips[kind] += missing
            total += missing
        total += spend(int(cost.get("mana") or 0) - sum(coloured.values()), "CrWUBRG*")
        for change in step["changes"]:
            if change["t"] == "mana" and change["n"] < 0:
                total += spend(-int(change["n"]), "CrWUBRG*")
            elif change["t"] == "mana":
                pool.update({k: int(v) for k, v in change["of"].items()})
    return {"n": total, "pips": {k: v for k, v in sorted(pips.items()) if v and k != "C"}}


def _per_creature(effect: Mapping[str, Any]) -> bool:
    """Mana for each creature you control."""
    mana = effect.get("mana")
    amount = mana.get("amount") if isinstance(mana, Mapping) else None
    if not isinstance(amount, Mapping) or _kind(amount) != "countPermanents":
        return False
    where = amount.get("where") or {}
    return _kind(where) == "cardTypeContains" and where.get("value") == "Creature" and _kind(amount.get("player")) == "controllerOf"


def _place(teller: _Teller, world: World) -> Fact:
    """Where each card has to be."""
    machine = teller.machine
    out: Fact = {"battlefield": [], "hand": [], "graveyard": [], "library": [], "under": [], "attached": [], "others": []}
    linked = {i: s for s, ids in world.links for i in ids}
    for target in world.objects:
        name = machine.title(target.card)
        if target.card in EXTRAS:
            out["others"].append(name)
        elif target.zone == EXILE and target.id in linked:
            out["under"].append([name, machine.name(world, linked[target.id])])
        elif target.host is not None:
            out["attached"].append([name, machine.name(world, target.host)])
        elif target.zone in out:
            out[target.zone].append(name)
        else:
            out["others"].append(name)
    return {k: v for k, v in out.items() if v}


def _loose(place: Fact, steps: Sequence[Fact], types: Mapping[str, str]) -> Fact:
    """An Equipment the line itself attaches does not have to be attached first."""
    own = {s["actor"]["card"] for s in steps if s["do"] == "activate" and s.get("targets")}
    pairs = place.get("attached") or []
    free = [a for a, _ in pairs if a in own and "Equipment" in types.get(a, "")]
    out = {**place, "battlefield": [*place.get("battlefield", []), *free], "attached": [p for p in pairs if p[0] not in free]}
    return {k: v for k, v in out.items() if v}


def account(definitions: Mapping[str, Mapping[str, Any]], names: Sequence[str], positions: int = 20_000,
            beyond: frozenset[str] = frozenset(), commander: bool = False, stash: int = STASH, objects: int = MAX_OBJECTS) -> Fact | None:
    """The facts of the loop of these cards (a card twice: two copies), None when it is not proved again."""
    machine = Witness(definitions)
    machine.commander, machine.stash, machine.most_objects = commander, stash, objects
    loop = machine.loop(names, positions, beyond)
    if loop is None:
        return None
    teller = _Teller(machine)
    (root, start, opened), *rest = machine.path
    setup: list[Fact] = [] if start is None else [teller.opening(start, root, opened)]
    origin = start or root
    steps: list[Fact] = []
    worlds = [root]
    for number, (after, before, log) in enumerate(rest, 1):
        fact = teller.step(before or root, after, log)
        if fact is None:
            return None
        worlds.append(after)
        (setup if number <= machine.first else steps).append(fact)
    opening = worlds[machine.first]
    setup, steps, begins = _from_the_top(setup, steps, worlds, machine.first)
    needs, times = origin, 1
    setup = [s for s in setup if not _idle(s)]
    first_lap = steps = [s for s in steps if not _idle(s)]
    more = _growth(steps)
    lapped = [s for s in setup if s["do"] != "opening"]
    if setup and setup[0]["do"] == "opening" and _settled(begins) and (len(setup) == 1 or setup[0]["how"] == "enter"):
        setup, needs = [], begins  # The loop can begin from there: how the card first got there does not matter.
    if lapped and [_signature(s) for s in lapped] == [_signature(s) for s in steps] and len(lapped) == len(setup):
        first_lap, more, setup = setup, _growth(setup, steps), []
    del opening
    half = len(steps) // 2
    if len(steps) % 2 == 0 and first_lap is steps and [_signature(s) for s in steps[:half]] == [_signature(s) for s in steps[half:]]:
        first_lap, times = steps[:half], 2  # Twice the same thing: told once.
    # A card with a tap cost has to have been there since the turn began, unless it has haste.
    ready = {o.id: o for o in needs.objects if o.zone == BATTLEFIELD}
    awake = sorted({s["actor"]["card"] for s in [*setup, *first_lap] if s["do"] == "activate" and ((s.get("cost") or {}).get("tap") or (s.get("cost") or {}).get("untap"))
                    and (o := ready.get(s["actor"].get("id"))) is not None and o.card not in EXTRAS
                    and "Creature" in machine.info(o.card).type_line and "haste" not in machine.info(o.card).keywords})
    waiting = [machine.title(machine.programs[i.program].card) for i in begins.stack if i.program >= 0 and i.kind == "spell"]
    cards = {n: definitions[n] for n in dict.fromkeys(names)}
    swells = any(c.get("all") for s in first_lap for c in s["changes"])  # my creatures double: no lap gives as little as this one
    if swells:
        first_lap = [{**s, "changes": [{**c, "more": True} if c.get("each") else c for c in s["changes"]]} for s in first_lap]
    return {
        "cards": list(loop.cards), "copies": dict(loop.copies), "start": _loose(_place(teller, needs), [*setup, *first_lap], {n: str(c.get("typeLine") or "") for n, c in cards.items()}), "setup": setup, "loop": first_lap, "growth": more,
        "gain": {k: v / times for k, v in dict(loop.gain).items()}, "swells": swells, "hasty": loop.hasty, "waiting": waiting, "lands": loop.lands,
        "awake": awake, "yours": _my_turn(machine, [*setup, *first_lap]), "mana": _mana_needed([*setup, *first_lap]),
        "costs": {n: machine.info(n).mana_value for n in cards if machine.info(n).cost is not None},
        "dungeon": _dungeon(cards) if dict(loop.gain).get("ventures") else None,
        "roles": _roles(machine, cards, [*setup, *first_lap], begins),
        "types": {n: str(c.get("typeLine") or "") for n, c in cards.items()},
    }


def proved(definitions: Mapping[str, Mapping[str, Any]], evidence: Mapping[str, Any], commander: bool = False) -> Fact | None:
    """The facts of a combo the detector found, from the evidence it left: the very same proof."""
    how = evidence["replay"]
    facts = account(definitions, how["names"], beyond=frozenset(how["beyond"]), commander=commander, stash=how["stash"], objects=how["objects"])
    if facts is not None and "dungeon" in evidence:
        facts["rooms"] = evidence["dungeon"]
    return facts


def _dungeon(cards: Mapping[str, Mapping[str, Any]]) -> str | None:
    """The dungeon that must not be finished: a card stops working once it is."""
    for card in cards.values():
        for rule in card.get("rules") or []:
            condition = (rule.get("condition") or {}) if isinstance(rule, Mapping) else {}
            inner = condition.get("operand") or {}
            if _kind(condition) == "not" and _kind(inner) == "completedDungeon":
                return str(inner.get("name"))
    return None


def _settled(world: World) -> bool:
    """A position a player can simply have: nothing waiting, no token, nothing tapped or used."""
    return not world.stack and not any(o.token or o.tapped or o.used or o.counters for o in world.objects)


def _from_the_top(setup: list[Fact], steps: list[Fact], worlds: list[World], first: int) -> tuple[list[Fact], list[Fact], World]:
    """The same endless line, cut where the player acts: what resolves at the head of the loop is done once
    before it, and then at its end."""
    shift = next((i for i, s in enumerate(steps) if _acts(s)), 0)
    return setup + steps[:shift], steps[shift:] + steps[:shift], worlds[first + shift]


def _growth(steps: Sequence[Fact], later: Sequence[Fact] = ()) -> Fact | None:
    """Creature tokens made by the first lap and by the next, when the next makes more."""
    def made(line: Sequence[Fact]) -> int:
        return sum(c["n"] for s in line for c in s["changes"] if c["t"] == "make" and c["creature"])
    return {"first": made(steps), "next": made(later)} if made(later) > made(steps) else None


def _roles(machine: Witness, cards: Mapping[str, Any], steps: Sequence[Fact], world: World) -> dict[str, list[Fact]]:
    """What each card does in the line: its own actions, the permission it gives, or what it is there for."""
    out: dict[str, list[Fact]] = {n: [] for n in cards}
    for step in steps:
        giver = (step.get("with") or {}).get("card")
        if giver in out:
            out[giver].append({"r": "permission", "kinds": _allowed(machine, giver), "free": step.get("free", False), "from": step.get("from"), "of": step["actor"]["card"]})
        owner = step.get("granted") or step.get("card") or (step.get("actor") or {}).get("card")
        if owner in out and step["changes"] and not (step["do"] == "resolve" and step.get("item") == "permanent"):
            out[owner].append({"r": "does", "step": step})
    for step in steps:
        owner = step["actor"]["card"] if step.get("actor") else None
        if owner in out and not out[owner] and step["do"] in {"activate", "cast"}:
            out[owner].append({"r": "used", "step": step})
        for given in (step.get("cost") or {}).get("sacrifice") or []:
            if (name := owner if given["is"] == "self" else given.get("card")) in out and not any(r["r"] == "given" for r in out[name]):
                out[name].append({"r": "given", "to": owner, "again": any(s["do"] == "cast" and (s.get("actor") or {}).get("card") == name for s in steps)})
    for name, roles in out.items():
        info = machine.info(name)
        if any(s.get("granted") == name for s in steps):
            roles.insert(0, {"r": "grants"})
        for modifier, _, _ in info.statics:
            counter = modifier.get("counter") or (modifier.get("event") or {}).get("counter")
            if modifier.get("kind") == "reduceCastingCost" or modifier.get("kind") in {"preventCounters", "replaceEventQuantity"} and counter:
                roles.append({"r": "static", "kind": modifier["kind"], "counter": counter})
        if not roles:
            roles += _counted(machine, name, steps, world)
    return out


def _ends(ability: Mapping[str, Any]) -> Fact:
    """An ability given to copies that takes them away at the end of the turn."""
    ends = {_kind(e) for e in ability.get("effects") or []}
    way = "sacrifice" if ends == {"sacrificePermanent"} else "exile" if ends and ends <= {"moveCards", "exilePermanent"} else None
    condition = ability.get("condition")
    if way is None or (ability.get("event") or {}).get("step") != "endStep":
        return {"t": "other", "kind": "ability of a copy"}
    if condition is not None:
        count = condition.get("left") or {}
        where = count.get("where") or {}
        none = condition.get("operator") == "<=" and (condition.get("right") or {}).get("value") == 0
        if not (none and _kind(count) == "countPermanents" and where == {"kind": "cardTypeContains", "value": "Planeswalker"}):
            return {"t": "other", "kind": "condition of a copy"}
        way += " planeswalker"
    return {"t": "ends", "way": way, "step": "endStep"}


def _allowed(machine: Witness, giver: str) -> list[str]:
    """The card types the permanent lets me cast, when it names them and nothing else."""
    wheres = [m.get("where") for m, _, _ in machine.info(giver).statics if m.get("kind") == "castingPermission"]
    nodes = [n for w in wheres for n in walk(w) if _kind(n)]
    return [str(n["value"]) for n in sorted(nodes, key=lambda n: str(n.get("value"))) if _kind(n) == "cardTypeContains"] if all(_kind(n) in {"or", "cardTypeContains"} for n in nodes) else []


def _my_turn(machine: Witness, steps: Sequence[Fact]) -> bool:
    """One of these is only allowed on my own turn."""
    for step in steps:
        card = (step.get("actor") or {}).get("card")
        if card is None:
            continue
        kinds = machine.info(card).type_line if step["do"] in {"cast", "activate"} and step["actor"]["is"] == "card" else ""
        if step["do"] == "cast":
            free = step.get("with") and not step.get("once")
            flash = "flash" in machine.info(card).keywords
            if step.get("once") or not free and not flash and "Instant" not in kinds:
                return True
        elif step["do"] == "activate" and ("loyalty" in (step.get("cost") or {}) or "Equipment" in kinds and step.get("targets")):
            return True
    return False


def _counted(machine: Witness, name: str, steps: Sequence[Fact], world: World) -> list[Fact]:
    """The card does nothing itself: the abilities and spells that count permanents it is one of."""
    here = next((o for o in world.objects if o.card == name), None)
    for step in steps:
        if here is None or step.get("program") is None or step["program"] < 0:
            continue
        text = machine.programs[step["program"]]
        for node in (*walk(text.active), *walk(text.effects)):
            sides = [node[s] for s in ("left", "right") if s in node] if _kind(node) == "compare" else [node]
            counted = next((n for n in sides if _kind(n) == "countPermanents"), None)
            if counted is None or not machine.fits(world, here, counted.get("where"), {}):
                continue
            wanted = next((n for n in sides if _kind(n) in {"", "integer"}), None)
            kinds = [str(n.get("value")) for n in walk(counted.get("where")) if _kind(n) == "cardTypeContains"]
            return [{"r": "counted", "for": step.get("card") or step["actor"]["card"], "type": kinds[0] if len(kinds) == 1 else "",
                     "n": None if wanted is None else int(machine.number(world, wanted, {}))}]
    return []

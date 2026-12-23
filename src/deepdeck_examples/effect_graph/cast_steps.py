"""A cast that aims at one permanent and sacrifices another, held in the net as steps.

One transition per (target, sacrificed creature) is a product: most of a large net can be the casts
of one card. With `DEEPDECK_CAST_STEPS=1` such a cast of mine is held as three kinds of transitions,
a sum (`SplitCast`):

- `<cast>~pay`: what every variant of the cast does (its card, its mana, its own effects);
- `<cast>~sac<creature>`: what sacrificing that creature adds (it leaves, its death triggers);
- `<cast>~aim<n>`: what that target adds.

They are chained through two bookkeeping places (`castPaid:`, `castSac:`), so the relaxation, the
cone of influence and the pruning read them as they read any transition. A guard that never holds
closes each of them: no marking ever has a cast half done, whoever asks. (It is an `order` guard:
the relaxation ignores those.) A cast is played as one move: `SplitCast.move` adds up the arcs of the
three steps into the transition the net would have held, with the same id, and `Mover` offers those
the position can play. `MoveTable`, the net's transitions, finds one by its id.

How the steps are read, and why they are exact. The builder makes the variants of a few pairs only
(`Plan`): enough for each target and each creature to show in several, and for each target of mine
with the sacrifice of its own kind. Every pass of the builder treats those as the moves they are.

A cast that waits on the stack (`StackBuilder.held_targets`: the opponent can answer on its target, or
paying for it sets off a trigger) is a cast of its own here, since it only pays and names its target.
Whether a pair waits depends on its creature ("loud": its sacrifice sets off a trigger) or on its
target ("taken": the opponent can take it), so the pairs fall into three whole products: any target
and a loud creature, a taken target and a quiet one (both wait), and the others (done at once). The
variants are chosen in each of them. The casts at one target whose resolution is the same wait on one
place, the loud and the quiet on two: a loud one also waits for my own triggers.
At the end (`split`), each step is the difference between them, and each variant made must be exactly
the sum of its steps, arcs, guards, provenance, label and id. One that is not (a pass ties this
target to this creature) stays in the net as it is, when every variant it may stand for was made too
(`_explained`). When some were not, the cast is not split: the net is built again with all of it.
`differences` compares every variant with the net built whole.
"""

from __future__ import annotations

import copy
import os
from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from .petri_net import (
    ORDER,
    Guard,
    PetriNet,
    Transition,
    _transition_key,
    carried_const,
    const,
    merge_duplicates,
)
from .petri_zones import BATTLEFIELD_ZONES, IN_PLAY_ZONES

TAG = "castPlan"
"""Provenance of a variant made for a `Plan`: (the plan's name, the target's `Unit`, the sacrifice's tag)."""
STEP = "castStep"
"""Provenance of a step: `PAY`, `SACRIFICE` or `TARGET`."""
PAY, SACRIFICE, TARGET = "pay", "sacrifice", "target"
WORTH = 0.7
"""A cast is split only when the variants its plan makes are at most this share of all of them."""

Unit = int | str
"""A target of a plan: the index of the aim, or, for a cast that waits, its group and where it is."""
Classes = tuple[frozenset[str], frozenset[tuple[str, str]]]
"""(The tags of the sacrifices that set off a trigger, the (side, kind) of the targets the opponent
can take)."""
Item = tuple[str, Any]
"""One arc of a transition: (the list it is in, its value)."""


def cast_steps_on() -> bool:
    """`DEEPDECK_CAST_STEPS`: off by default."""
    return os.environ.get("DEEPDECK_CAST_STEPS", "").strip().lower() in {"1", "on", "true"}


# -- a transition as a bag of arcs ----------------------------------------------------------------


def _items(t: Transition) -> list[Item]:
    out: list[Item] = [("inputs", arc) for arc in t.inputs]
    out += [("reads", arc) for arc in t.reads]
    out += [("guards", (g.place, g.op, g.rhs, g.family)) for g in t.guards]
    out += [("outputs", arc) for arc in t.outputs]
    out += [("resets", place) for place in t.resets]
    out += [("transfers", pair) for pair in t.transfers]
    return out


def _arcs(items: Iterable[Item]) -> dict[str, Any]:
    out: dict[str, Any] = {k: [] for k in ("inputs", "reads", "guards", "outputs", "resets", "transfers")}
    for key, value in items:
        out[key].append(Guard(*value) if key == "guards" else value)
    return out


def _take(items: Sequence[Item], wanted: Counter[Item]) -> list[Item]:
    """The items of `wanted`, in the order of `items`."""
    left = Counter(wanted)
    out = []
    for item in items:
        if left[item] > 0:
            left[item] -= 1
            out.append(item)
    return out


def _fixed(t: Transition) -> tuple[Any, ...]:
    """What every variant of a split cast shares besides its arcs."""
    return (t.kind, t.side, t.card, repr(t.generic), t.max_fires, t.urgent, t.priority, t.batch)


def _provenance(t: Transition) -> dict[str, Any]:
    return {k: v for k, v in t.provenance.items() if k != TAG}


def _joined(target: Mapping[str, Any], sacrifice: Mapping[str, Any], corner: Mapping[str, Any]) -> dict[str, Any]:
    """The provenance of a target's variant (`target`: with the reference creature) with another
    creature sacrificed (`sacrifice`: with the reference target; `corner`: both references)."""
    out = dict(target)
    for key, value in sacrifice.items():
        if key == "fires":
            continue
        if key not in corner or corner[key] != value:
            out[key] = value
    fires = Counter(target.get("fires", []))
    fires.update(sacrifice.get("fires", []))
    fires.subtract(corner.get("fires", []))
    if "fires" in target or "fires" in sacrifice:
        out["fires"] = sorted(fires.elements())
    return out


def _same_provenance(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    return {**a, "fires": sorted(a.get("fires", []))} == {**b, "fires": sorted(b.get("fires", []))}


# -- a split cast ---------------------------------------------------------------------------------


@dataclass
class Step:
    """One step of a split cast: what it adds, and its transition's id in the net."""

    id: str
    items: list[Item]
    provenance: dict[str, Any]
    label: str = ""
    head: str = ""
    """A target's: the id of the cast aimed at it, before the sacrifice."""
    number: str = ""
    """A target's: what its variants' ids hold after the sacrifice (the `#<n>` of several casts with
    one `head`, what a pass of the builder added: where a blocked target is, the colour paid first)."""
    tag: str = ""
    """A sacrifice's: `~<creature>[@<zone>]`, as its variants' ids hold it."""


@dataclass
class SplitCast:
    """The variants of one cast (one payment of its generic part): `targets` times `sacrifices`."""

    name: str
    model: Transition
    """The transition of `~pay`: whose cast it is, of which card, its generic mana."""
    pay: Step
    targets: list[Step]
    sacrifices: list[Step]
    corner: dict[str, Any]
    """The provenance of the reference variant (`_joined`)."""
    apart: frozenset[tuple[str, str]] = frozenset()
    """The (target, sacrifice) steps whose variant is no sum: a transition of the net by itself."""
    made: dict[tuple[str, str], tuple[Transition, Any]] = field(default_factory=dict, repr=False)

    def __getstate__(self) -> dict[str, Any]:
        return {**self.__dict__, "made": {}}

    @property
    def side(self) -> str | None:
        return self.model.side

    def move(self, target: Step, sacrifice: Step) -> tuple[Transition, Any]:
        """The whole cast, and a key equal for two casts that do the same."""
        done = self.made.get((target.id, sacrifice.id))
        if done is None:
            items = [*self.pay.items, *target.items, *sacrifice.items]
            provenance = _joined(target.provenance, sacrifice.provenance, self.corner)
            move = replace(
                self.model, id=f"{target.head}{sacrifice.tag}{target.number}",
                label=_relabelled(target.label, self.corner, sacrifice.provenance), provenance=provenance, **_arcs(items))
            key = (frozenset(Counter(items).items()), repr(move.generic), bool(provenance.get("unlikely")),
                   provenance.get("approximate"))
            done = self.made[(target.id, sacrifice.id)] = (move, key)
        return done

    def moves(self) -> Iterator[Transition]:
        for target in self.targets:
            for sacrifice in self.sacrifices:
                if (target.id, sacrifice.id) not in self.apart:
                    yield self.move(target, sacrifice)[0]

    def find(self, tid: str) -> Transition | None:
        """The whole cast of id `tid`, None when it is none of this cast's."""
        for target in self.targets:
            end = target.number
            if not tid.startswith(target.head) or not tid.endswith(end):
                continue
            tag = tid[len(target.head):len(tid) - len(end)]
            sacrifice = next((s for s in self.sacrifices if s.tag == tag), None)
            if sacrifice is not None and (target.id, sacrifice.id) not in self.apart:
                return self.move(target, sacrifice)[0]
        return None

    def partial(self, step: Step) -> Transition:
        """`step` with what the cast pays, as an ordinary transition of the step's id: for a reader
        that asks what one move takes and gives, never to be fired."""
        items = [*self.pay.items, *(step.items if step is not self.pay else [])]
        return replace(self.model, id=step.id, provenance=dict(step.provenance), **_arcs(items))

    def steps(self) -> list[Step]:
        return [self.pay, *self.sacrifices, *self.targets]

    def within(self, live: Iterable[str]) -> SplitCast | None:
        """The cast with only the steps of `live`, None when no whole cast is left."""
        kept = set(live)
        targets = [s for s in self.targets if s.id in kept]
        sacrifices = [s for s in self.sacrifices if s.id in kept]
        if self.pay.id not in kept or not targets or not sacrifices:
            return None
        return replace(self, targets=targets, sacrifices=sacrifices, made={})


def _relabelled(label: str, corner: Mapping[str, Any], sacrifice: Mapping[str, Any]) -> str:
    return label.replace(f", sacrificing {corner['sacrifices']}", f", sacrificing {sacrifice['sacrifices']}", 1)


class MoveTable(dict[str, Transition]):
    """A net's transitions when some casts are split. Iterated, it gives the steps; asked for an id
    (`[]`, `get`, `in`), it also knows the whole casts. Compiled code reads `get` and `in` on a
    `dict` without asking its class: it goes through `find_move`."""

    def __init__(self, transitions: Mapping[str, Transition], casts: Iterable[SplitCast]) -> None:
        super().__init__(transitions)
        kept = (cast.within(transitions) for cast in casts)
        self.casts: list[SplitCast] = [cast for cast in kept if cast is not None]

    def __missing__(self, tid: str) -> Transition:
        found = self._whole(tid)
        if found is None:
            raise KeyError(tid)
        return found

    def _whole(self, tid: object) -> Transition | None:
        if not isinstance(tid, str):
            return None
        return next((found for cast in self.casts if (found := cast.find(tid)) is not None), None)

    def get(self, tid: str, default: Any = None) -> Any:
        found = super().get(tid)
        if found is None:
            found = self._whole(tid)
        return default if found is None else found

    def __contains__(self, tid: object) -> bool:
        return super().__contains__(tid) or self._whole(tid) is not None


def split_casts(net: PetriNet) -> list[SplitCast]:
    """The casts `net` holds as steps."""
    return net.transitions.casts if isinstance(net.transitions, MoveTable) else []


def find_move(net: PetriNet, tid: str) -> Transition | None:
    """The transition or whole cast of id `tid`, None when the net has none."""
    try:
        return net.transitions[tid]
    except KeyError:
        return None


def steps_of(net: PetriNet, tid: str) -> list[str]:
    """The net's own transitions behind the move `tid`: its steps for a split cast, else itself."""
    for cast in split_casts(net):
        for target in cast.targets:
            if tid.startswith(target.head):
                for sacrifice in cast.sacrifices:
                    if tid == f"{target.head}{sacrifice.tag}{target.number}":
                        return [cast.pay.id, sacrifice.id, target.id]
    return [tid]


def with_transitions(net: PetriNet, transitions: Mapping[str, Transition]) -> dict[str, Transition]:
    """`transitions` as the table of a net cut from `net` (`prune.pruned`)."""
    casts = split_casts(net)
    return MoveTable(transitions, casts) if casts else dict(transitions)


def plain_moves(net: PetriNet) -> list[Transition]:
    """The net's transitions, each step with what its cast pays (`SplitCast.partial`)."""
    partial = {step.id: cast.partial(step) for cast in split_casts(net) for step in cast.steps()}
    return [partial.get(t.id, t) for t in net.transitions.values()] if partial else list(net.transitions.values())


def whole_net(net: PetriNet) -> PetriNet:
    """`net` with every variant of its split casts and no step: for a reader that fires the net's
    transitions one by one. `net` itself when it has no split cast."""
    casts = {cast.pay.id: cast for cast in split_casts(net)}
    if not casts:
        return net
    transitions: dict[str, Transition] = {}
    for tid, t in net.transitions.items():
        if tid in casts:
            for move in casts[tid].moves():
                transitions[move.id] = replace(move)
        elif STEP not in t.provenance:
            transitions[tid] = t
    out = copy.copy(net)
    out.transitions = transitions
    out.hold_answers = {place: frozenset(tid for tid in ids if tid in transitions) | {
        cast.move(target, sacrifice)[0].id for cast in casts.values() for target in cast.targets
        for sacrifice in cast.sacrifices if (target.id in ids or sacrifice.id in ids)
        and (target.id, sacrifice.id) not in cast.apart} for place, ids in net.hold_answers.items()}
    out._urgent = (-1, [])
    out._anchors = {}
    out.mana_class_cache, out.dead_cache, out.compiled_cache = {}, {}, {}
    out.kernel = None
    merge_duplicates(out)
    return out


def _renamed(t: Transition, names: Mapping[str, str]) -> Transition:
    def arcs(pairs: Iterable[tuple[str, Any]]) -> list[tuple[str, Any]]:
        return [(names.get(p, p), w) for p, w in pairs]

    return replace(t, inputs=arcs(t.inputs), reads=arcs(t.reads), outputs=arcs(t.outputs),
                   guards=[Guard(names.get(g.place, g.place), g.op, g.rhs, g.family) for g in t.guards])


def held_names(net: PetriNet) -> dict[str, str]:
    """Each place where a move of mine waits on the stack, named by what it does there (how it
    resolves, and whether it waits for my triggers): two nets that do the same may have named it
    after another cast, or one place per cast."""
    return {mark: f"held:{mark in net.cost_held}:" + repr(sorted(
        repr(_transition_key(_renamed(t, {mark: "held"}))) for t in steps)) for mark, steps in net.resolvers.items()}


def differences(whole: PetriNet, steps: PetriNet) -> list[str]:
    """The ids of the moves one net has and the other has not, or that do not do the same, every
    whole cast of `steps` included; the ways to resolve only one has (`held_names`); and the moves
    that only one net takes for an answer to an ability of mine held on the stack
    (`PetriNet.hold_answers`). `whole` was built with the switch off. Empty: the same moves."""
    keys, names = [], []
    for net in (whole, whole_net(steps)):
        held = held_names(net)
        resolutions = {t.id for resolved in net.resolvers.values() for t in resolved}
        keys.append({tid: _transition_key(_renamed(t, held)) for tid, t in net.transitions.items() if tid not in resolutions})
        names.append(set(held.values()))
    old, new = keys
    out = {tid for tid in {*old, *new} if old.get(tid) != new.get(tid)} | names[0] ^ names[1]
    answers = whole_net(steps).hold_answers
    for place in {*whole.hold_answers, *answers}:
        out |= {tid for tid in whole.hold_answers.get(place, frozenset()) ^ answers.get(place, frozenset()) if tid in new}
    return sorted(out)


# -- the variants the builder makes, and the steps read from them ---------------------------------


@dataclass
class Plan:
    """The variants of one cast the builder makes: `pairs` of (a target's index, a sacrifice's tag)."""

    name: str
    heads: list[str]
    """Each aim's id, before the sacrifice."""
    groups: list[tuple[str, str]]
    """Each aim's target: (side, kind), whatever zone it is in; the aim alone when it has none."""
    pairs: list[tuple[int, str]]
    shapes: dict[tuple[str, str], Any]
    """What each target gets (`_shape` of its aims, and whether the opponent can take it)."""
    own: frozenset[tuple[tuple[str, str], str]]
    """The (target, sacrifice) where both are of one kind."""
    doubtful: frozenset[tuple[tuple[str, str], str]]
    """Pairs a pass may tie together: `own`, and those that take a second permanent of mine."""
    classes: Classes
    """What the variants were chosen by."""
    ids: dict[tuple[Unit, str], str] = field(default_factory=dict)
    """Each variant's id as it was added to the net."""
    where: dict[str, tuple[str, tuple[str, str]]] = field(default_factory=dict)
    """A waiting cast's target: (the cast's id before the sacrifice, the target's group)."""
    waiting: set[tuple[Unit, str]] = field(default_factory=set)
    """The pairs made that wait on the stack: other transitions stand for them."""
    loud: dict[str, bool] = field(default_factory=dict)
    taken: dict[tuple[str, str], bool] = field(default_factory=dict)
    why: str = ""
    """Why the variants made do not tell what the others do: the first reason found, none if they do."""

    def fails(self, why: str) -> None:
        self.why = self.why or why

    @property
    def found(self) -> Classes:
        """The classes this build found (`classify`), those it was made by when it found none."""
        if not self.loud:
            return self.classes
        return frozenset(t for t, yes in self.loud.items() if yes), frozenset(k for k, yes in self.taken.items() if yes)

    def group(self, unit: Unit) -> tuple[str, str]:
        return self.groups[unit] if isinstance(unit, int) else self.where[unit][1]

    def head(self, unit: Unit) -> str:
        return self.heads[unit] if isinstance(unit, int) else self.where[unit][0]

    def tags(self, loud: bool, unit: Unit | None = None) -> set[str]:
        """The sacrifices of one class made, those with the target of `unit` alone."""
        return {tag for i, tag in self.pairs if self.loud.get(tag, False) == loud
                and (unit is None or self.groups[i] == self.group(unit))}

    def covers(self) -> bool:
        """Whether every target was made with a sacrifice of each class there is (the class was not
        the one foreseen): its row would be missing from that product."""
        return all(self.tags(loud, i) for loud in (False, True) if self.tags(loud) for i in range(len(self.heads)))

    def classify(self, unit: int, tag: str, loud: bool, taken: bool) -> None:
        """Whether a variant's sacrifice sets off a trigger, and whether its target can be taken:
        each must be the same with every other choice."""
        group = self.groups[unit]
        if self.loud.setdefault(tag, loud) != loud or self.taken.setdefault(group, taken) != taken:
            self.fails(f"whether it waits depends on more than one choice: {self.heads[unit]}{tag}")


@dataclass
class Waiting:
    """The casts of a plan at one target with one sacrifice, as they are made to wait (`wait`)."""

    plan: Plan
    group: tuple[str, str]
    tag: str
    head: str

    def cast(self, place: str, t: Transition) -> None:
        """`t`, the cast that names its target at `place`."""
        unit = f"{':'.join(self.group)}@{place}"
        if self.plan.where.setdefault(unit, (self.head, self.group)) != (self.head, self.group):
            self.plan.fails(f"two casts at one target: {t.id}")
        self.plan.ids[unit, self.tag] = t.id
        t.provenance = {**t.provenance, TAG: (self.plan.name, unit, self.tag)}


def wait(plans: Mapping[str, Plan], variants: Sequence[Transition], base: Transition) -> Waiting | None:
    """The variants of a plan that become one waiting cast (`base`: without their target), None when
    they are none of a plan's. They must be all the aims at that target: a zone left out would be
    missing from its resolutions."""
    tags = {t.provenance.get(TAG) for t in variants}
    if tags == {None}:
        return None
    for t in variants:
        t.provenance = _provenance(t)
    planned = [tag for tag in tags if tag is not None]
    p, tag = plans[planned[0][0]], planned[0][2]
    units = {unit for _, unit, _ in planned}
    group = p.group(planned[0][1])
    p.waiting |= {(unit, tag) for unit in units}
    if None in tags or {(name, s) for name, _, s in planned} != {(p.name, tag)} or \
            units != {i for i, other in enumerate(p.groups) if other == group} or not base.id.endswith(tag):
        p.fails(f"not every way to aim at the target: {base.id} at {group}")
    return Waiting(p, group, tag, base.id[:len(base.id) - len(tag)])


def _shape(t: Transition) -> Any:
    """What kind of effect a target gets: the places it fills and guards by zone and side, and
    whether a permanent leaves the battlefield."""
    return (frozenset(tuple(p.split(":", 2)[:2]) for p, _ in t.outputs), frozenset(g.place.split(":", 1)[0] for g in t.guards),
            sum(1 for p, _ in t.inputs if p.startswith("perms:")))


def _target(aim: Transition, i: int) -> tuple[str, str]:
    """The (side, kind) `aim` targets, a group of its own when it is no permanent."""
    kind = aim.provenance.get("target")
    side = next((p.split(":", 2)[1] for p, _ in (*aim.inputs, *aim.reads)
                 if kind is not None and p.split(":", 2)[2:] == [str(kind)] and p.split(":", 1)[0] in IN_PLAY_ZONES), None)
    if side is None:
        known = aim.provenance.get("targetKind")
        return (str(known[0]), str(known[1])) if isinstance(known, tuple) and len(known) == 2 else ("", str(i))
    return side, str(kind)


def plan(name: str, aims: Sequence[Transition], sacrifices: Sequence[Transition], cards: Mapping[tuple[str, str], Any],
         side: str, loud: Collection[str], taken: Collection[tuple[str, str]]) -> Plan | None:
    """The variants to make of a cast with `aims` (one per target and zone) and `sacrifices` (the
    first aim's variants). A target is made in every zone or not at all. Among the sacrifices that
    set off a trigger (`loud`) and among the others: every target with two creatures, and every
    creature with one target per `_shape` (those the opponent can take, `taken`, apart), not of its
    own kind if there is one. Also each target of mine with the creatures of its own kind and card,
    and each move that takes a permanent of mine with every creature past its combat damage (the
    builder reads which permanents leave from their zones, `_leaving`). None when that is hardly
    fewer than all of them. `cards`: each kind's card."""
    tags = [t.id[len(aims[0].id):] for t in sacrifices]
    if not tags or len(set(tags)) < len(tags):
        return None
    kinds = {tag: str(t.provenance["sacrifices"]) for tag, t in zip(tags, sacrifices, strict=True)}

    def zone(tag: str) -> str:
        return tag[1 + len(kinds[tag]):]

    pairs: list[tuple[str, ...]] = []
    for part in ([t for t in tags if t not in loud], [t for t in tags if t in loud]):
        if part:
            first = part[0]
            pairs.append((first, next((t for t in part if kinds[t] != kinds[first] and zone(t) != zone(first)), part[-1])))
    groups = [_target(aim, i) for i, aim in enumerate(aims)]
    members: dict[tuple[str, str], list[Transition]] = {}
    for group, aim in zip(groups, aims, strict=True):
        members.setdefault(group, []).append(aim)
    shapes = {g: (frozenset(map(_shape, found)), g in taken) for g, found in members.items()}
    late = [tag for tag in tags if zone(tag) and zone(tag)[1:] not in BATTLEFIELD_ZONES]
    own = {(g, tag) for g in members for tag in tags if g == (side, kinds[tag])}
    second = {(g, tag) for g, found in members.items() for tag in late
              if any(p == f"perms:{side}" for aim in found for p, _ in aim.inputs)}  # (not the sacrifice's: not there yet)
    wanted = own | second | {(g, tag) for g in members for pair in pairs for tag in pair}
    wanted |= {(g, tag) for g in members if g[0] == side for tag in tags
               if not zone(tag) and cards.get((side, kinds[tag])) == cards.get(g, g[1])}
    for shape in dict.fromkeys(shapes.values()):
        alike = [g for g in members if shapes[g] == shape]
        wanted |= {(next((g for g in alike if (g, tag) not in own), alike[0]), tag) for tag in tags}
        wanted |= {(alike[0], tag) for tag in tags}
    chosen = [(i, tag) for i, g in enumerate(groups) for tag in tags if (g, tag) in wanted]
    if len(chosen) > WORTH * len(aims) * len(tags):
        return None
    return Plan(name, [t.id for t in aims], groups, chosen, shapes, frozenset(own), frozenset(own | second),
                (frozenset(loud), frozenset(taken)))


def reads_the_sacrifice(t: Transition) -> bool:
    """A weight of `t` reads the creature sacrificed (its power): the target's arcs then depend on it."""
    return any("bound:" in place for _, w in (*t.inputs, *t.reads, *t.outputs) for place in w.places()) or \
        any("bound:" in place for g in t.guards for place in g.rhs.places()) or \
        t.generic is not None and any("bound:" in place for place in t.generic[1].places())


Key = tuple[str, str, str]
"""One whole product of a plan: (its name, its class, what a pass added to the id of its first
variant, when that pass changed more than arcs: what is paid with generic mana)."""
Row = tuple[Unit, str]
"""One target of a product: (its unit, what a pass added to its variants' ids: the same target
found blocked, or between its strikes)."""


def split(net: PetriNet, plans: Mapping[str, Plan]) -> set[str]:
    """Replace the variants made for `plans` by their steps, once every pass has read them. Returns
    the names of the plans whose variants are not the sum of their steps: the net is then left as
    it is, incomplete, and must be built again with those casts whole."""
    if not plans:
        return set()
    groups: dict[Key, dict[tuple[Row, str], Transition]] = defaultdict(dict)
    fixed: dict[Key, tuple[Any, ...]] = {}
    made: dict[str, Plan] = {}
    for p in plans.values():
        for tid in p.ids.values():
            if made.setdefault(tid, p) is not p:
                p.fails(f"one id for two casts: {tid}")
    resolutions = {id(t) for steps in net.resolvers.values() for t in steps}
    for t in net.transitions.values():
        planned = t.provenance.get(TAG)
        if planned is None:
            # a move made from a variant that does not say so (its resolution is known by its place)
            if id(t) not in resolutions:
                for name, p in plans.items():
                    if name in t.id and any(tid in t.id for tid in p.ids.values()):
                        p.fails(f"a move made from a variant: {t.id}")
            continue
        name, unit, tag = planned
        p, first = plans[name], plans[name].ids.get((unit, tag))
        if first is None or t.kind != "cast" or not t.id.startswith(first) or t.max_fires is not None:
            p.fails(f"no longer the cast it was: {t.id} ({t.kind})")
            continue
        kind = ("" if isinstance(unit, int) else "~waits") + ("~loud" if p.loud.get(tag) else "")
        row = (unit, t.id[len(first):])
        key = next((k for k, same in fixed.items() if k[:2] == (name, kind) and same == _fixed(t)), (name, kind, row[1]))
        if (row, tag) in groups[key] or fixed.setdefault(key, _fixed(t)) != _fixed(t):
            p.fails(f"two variants of one pair: {t.id}")
        groups[key][row, tag] = t
    for name, p in plans.items():
        there = {(unit, tag) for (of, _, _), group in groups.items() if of == name for (unit, _), tag in group}
        if not p.covers():
            p.fails("a target made with no creature of one class")
        if (gone := next((p.ids[pair] for pair in p.ids if (pair in there) == (pair in p.waiting)), None)) is not None:
            p.fails(f"a variant is gone, or there twice: {gone}")
    failed = {name for name, p in plans.items() if p.why}
    casts: dict[str, tuple[SplitCast, list[Transition]]] = {}
    apart: set[str] = set()
    for key, group in groups.items():
        if key[0] in failed:
            continue
        cast = _fit(plans[key[0]], key, group)
        if cast is None:
            failed.add(key[0])
        else:
            casts[next(iter(group.values())).id] = (cast, _transitions(net, cast))
            for target in cast.targets:
                for step in cast.sacrifices:
                    if (target.id, step.id) in cast.apart:
                        apart.add(f"{target.head}{step.tag}{target.number}")
    answers = _answers(net, groups, casts) if not failed else {}
    if answers is None:
        for p in plans.values():
            p.fails("whether it answers what waits depends on both choices")
        return set(plans)
    if failed or not casts:
        return failed
    net.hold_answers = answers
    transitions: dict[str, Transition] = {}
    for tid, t in net.transitions.items():
        if tid in casts:
            transitions.update((step.id, step) for step in casts[tid][1])
        if tid in apart:
            t.provenance = _provenance(t)
        if TAG not in t.provenance:
            transitions[tid] = t
    net.transitions = transitions
    merge_duplicates(net)  # two targets that do the same are one
    # but not in a cast with variants apart: the step merged away may have another set of them
    kept = {step.id for cast, _ in casts.values() if cast.apart for step in cast.steps()}
    net.transitions = MoveTable({tid: t for tid, t in transitions.items() if tid in kept or tid in net.transitions},
                                [cast for cast, _ in casts.values()])
    return failed


def _answers(net: PetriNet, groups: Mapping[Key, Mapping[tuple[Row, str], Transition]],
             casts: Mapping[str, tuple[SplitCast, list[Transition]]]) -> dict[str, frozenset[str]] | None:
    """`net.hold_answers` by step: a cast answers when its target's step or its creature's is listed
    (or its own id, for a variant apart). None when a variant made says otherwise."""
    out: dict[str, frozenset[str]] = {}
    for place, ids in net.hold_answers.items():
        listed = set(ids)
        for group in groups.values():
            cast = casts[next(iter(group.values())).id][0]
            useful = {pair for pair, t in group.items() if t.id in ids}
            targets = {i for i, _ in group} - {i for i, tag in group if (i, tag) not in useful}
            tags = {tag for _, tag in group} - {tag for i, tag in group if (i, tag) not in useful}
            if useful != {(i, tag) for i, tag in group if i in targets or tag in tags}:
                return None
            listed |= {f"{cast.name}~aim{unit}{added}" for unit, added in targets} | {f"{cast.name}~sac{tag}" for tag in tags}
        out[place] = frozenset(listed)
    return out


def _explained(p: Plan, row: Row, tag: str) -> bool:
    """Whether every variant that may be no sum for the reason this one is none was made: it
    sacrifices the target's own kind (all of those are made), or every target of its shape was
    made with that creature. Else a variant nobody made may be tied too."""
    group = p.group(row[0])
    made = {p.groups[i] for i, other in p.pairs if other == tag}
    return (group, tag) in p.own or all(g in made for g, shape in p.shapes.items() if shape == p.shapes[group])


@dataclass
class _Side:
    """A target or a creature as `_fit` reads it: its arcs less those of the first one, and the
    provenance and label of its variant with the first choice of the other side."""

    bag: Counter[Item]
    provenance: dict[str, Any]
    label: str
    seen: Transition
    """The variant it was read from."""


def _fit(p: Plan, key: Key, group: Mapping[tuple[Row, str], Transition]) -> SplitCast | None:
    """The steps the variants of `group` are the sums of, but those kept `apart`; None when they
    are not. Each target and each creature is read from a variant with one already read, starting
    from the first; from a pair a pass may have tied (`Plan.doubtful`) only when there is no other.
    Every variant is then checked."""
    _, kind, added = key
    loud = kind.endswith("~loud")
    units = list(dict.fromkeys(row for row, _ in group))
    tags = list(dict.fromkeys(tag for _, tag in group))
    # every creature of the class, each target with all those it was made with: a pass kept or
    # changed whole rows, or the variants are no product
    if set(tags) != p.tags(loud) or any({tag for row, tag in group if row == u} != p.tags(loud, u[0]) for u in units):
        p.fails(f"{kind}{added}: a pass changed some variants of a target and not the others: {sorted(t.id for t in group.values())[:3]}")
        return None
    items = {pair: _items(t) for pair, t in group.items()}
    bags = {pair: Counter(found) for pair, found in items.items()}
    provenances = {pair: _provenance(t) for pair, t in group.items()}
    order = sorted(group, key=lambda pair: (p.group(pair[0][0]), pair[1]) in p.doubtful)  # (stable)
    u0, j0 = order[0]
    corner, base = group[u0, j0], provenances[u0, j0]
    aims = {u0: _Side(Counter(bags[u0, j0]), base, corner.label, corner)}
    paid = {j0: _Side(Counter(), base, corner.label, corner)}
    while len(aims) < len(units) or len(paid) < len(tags):
        pair = next(((u, j) for u, j in order if (u in aims) != (j in paid)), None)
        if pair is None:
            p.fails(f"{kind}{added}: two parts with nothing in common")
            return None
        u, j = pair
        if (p.group(u[0]), j) in p.doubtful and not all(
                (u, other) in group if j in paid else (other, j) in group for other in (tags if j in paid else units)):
            # it would be read from a pair that may be tied, and some others were not made
            p.fails(f"{kind}{added}: only seen in a pair that may be tied: {group[pair].id}")
            return None
        bag, seen = Counter(bags[pair]), group[pair]
        if j in paid:
            bag.subtract(paid[j].bag)
            aims[u] = _Side(bag, _joined(provenances[pair], base, paid[j].provenance),
                            _relabelled(seen.label, paid[j].provenance, base), seen)
        else:
            bag.subtract(aims[u].bag)
            paid[j] = _Side(bag, _joined(base, provenances[pair], aims[u].provenance), seen.label, seen)
    low_aim, low_paid = _least([s.bag for s in aims.values()]), _least([s.bag for s in paid.values()])
    pay = Counter(low_aim)
    pay.update(low_paid)
    if any(n < 0 for n in pay.values()):
        p.fails(f"{kind}{added}: no common cost")
        return None

    def own(side: _Side, low: Counter[Item]) -> list[Item]:
        rest = Counter(side.bag)
        rest.subtract(low)
        return _take(_items(side.seen), rest)

    shared = {k: v for k, v in base.items() if k != "fires" and all(k in q and q[k] == v for q in provenances.values())}
    name = f"{p.name}{kind}{added}"
    seen_heads: Counter[str] = Counter()
    numbers = []
    for head in p.heads:
        seen_heads[head] += 1
        numbers.append(f"#{seen_heads[head]}" if seen_heads[head] > 1 else "")

    def number(row: Row) -> str:
        """What follows the sacrifice in the ids of the variants of `row`."""
        unit, end = row
        if isinstance(unit, int):
            return numbers[unit] + end
        tag = next(j for u, j in group if u == row)
        return p.ids[unit, tag][len(p.head(unit)) + len(tag):] + end

    cast = SplitCast(
        name=name, model=replace(corner, id=f"{name}~pay", label=f"{corner.card}: its cost", provenance=shared),
        pay=Step(f"{name}~pay", _take(items[u0, j0], pay), {**shared, STEP: PAY}),
        targets=[Step(f"{name}~aim{u[0]}{u[1]}", own(aims[u], low_aim), aims[u].provenance, aims[u].label, p.head(u[0]), number(u))
                 for u in units],
        sacrifices=[Step(f"{name}~sac{j}", own(paid[j], low_paid), paid[j].provenance, tag=j) for j in tags],
        corner=base)
    at = dict(zip(units, cast.targets, strict=True))
    of = {s.tag: s for s in cast.sacrifices}
    apart: set[tuple[str, str]] = set()
    for (u, j), t in group.items():
        move, _ = cast.move(at[u], of[j])
        if move.id != t.id:
            p.fails(f"{kind}{added}: {t.id} is not named {move.id}")
            return None
        if Counter(_items(move)) != bags[u, j] or move.transfers != t.transfers or move.label != t.label or \
                not _same_provenance(move.provenance, provenances[u, j]):
            if not _explained(p, u, j):
                p.fails(f"{kind}{added}: {t.id} is not the sum of its steps")
                return None
            apart.add((at[u].id, of[j].id))
    return replace(cast, apart=frozenset(apart), made={})


def _least(bags: Sequence[Counter[Item]]) -> Counter[Item]:
    """The least count of each item over `bags` (some counts may be negative)."""
    return Counter({item: least for item in dict.fromkeys(i for bag in bags for i in bag)
                    if (least := min(bag[item] for bag in bags))})


def _transitions(net: PetriNet, cast: SplitCast) -> list[Transition]:
    """The steps as the net holds them: chained (paid, then sacrificed, then aimed), each closed."""
    side = cast.side
    paid = net.place(f"castPaid:{cast.name}", "rule", side)
    sacrificed = net.place(f"castSac:{cast.name}", "rule", side)
    closed = net.place(f"castStep:{cast.name}", "rule", side)

    def step(s: Step, role: str, label: str, takes: str | None, gives: str | None) -> Transition:
        arcs = _arcs(s.items)
        if takes is not None:
            arcs["inputs"].append((takes, const(1)))
        if gives is not None:
            arcs["outputs"].append((gives, const(1)))
        arcs["guards"].append(Guard(closed, "<=", carried_const(-1), ORDER))
        return replace(cast.model, id=s.id, label=label, generic=cast.model.generic if role == PAY else None,
                       provenance={**s.provenance, STEP: role}, **arcs)

    return [step(cast.pay, PAY, cast.model.label, None, paid),
            *(step(s, SACRIFICE, f"{cast.model.card}: sacrifices {s.provenance['sacrifices']}", paid, sacrificed)
              for s in cast.sacrifices),
            *(step(s, TARGET, f"{cast.model.card}: aims at {s.provenance.get('target')}", sacrificed, None)
              for s in cast.targets)]

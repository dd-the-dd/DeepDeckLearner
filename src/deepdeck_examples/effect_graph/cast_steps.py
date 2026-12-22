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
from collections.abc import Iterable, Iterator, Mapping, Sequence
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
from .petri_zones import BATTLEFIELD_ZONES

TAG = "castPlan"
"""Provenance of a variant made for a `Plan`: (the plan's name, the target's index, the sacrifice's tag)."""
STEP = "castStep"
"""Provenance of a step: `PAY`, `SACRIFICE` or `TARGET`."""
PAY, SACRIFICE, TARGET = "pay", "sacrifice", "target"
WORTH = 0.7
"""A cast is split only when the variants its plan makes are at most this share of all of them."""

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
    """A target's: the `#<n>` its variants' ids hold when several casts have one `head`."""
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
    suffix: str = ""
    """What a pass of the builder added to the variants' ids (the colour paid first)."""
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
                self.model, id=f"{target.head}{sacrifice.tag}{target.number}{self.suffix}",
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
            end = target.number + self.suffix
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
                    if tid == f"{target.head}{sacrifice.tag}{target.number}{cast.suffix}":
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


def differences(whole: PetriNet, steps: PetriNet) -> list[str]:
    """The ids of the moves one net has and the other has not, or that do not do the same, every
    whole cast of `steps` included; and those that only one net takes for an answer to an ability of
    mine held on the stack (`PetriNet.hold_answers`). `whole` was built with the switch off. Empty:
    the same moves."""
    summed = whole_net(steps)
    moves = summed.transitions
    out = {tid for tid in {*whole.transitions, *moves}
           if tid not in moves or tid not in whole.transitions
           or _transition_key(moves[tid]) != _transition_key(whole.transitions[tid])}
    for place in {*whole.hold_answers, *summed.hold_answers}:
        out |= {tid for tid in whole.hold_answers.get(place, frozenset()) ^ summed.hold_answers.get(place, frozenset())
                if tid in moves}
    return sorted(out)


# -- the variants the builder makes, and the steps read from them ---------------------------------


@dataclass
class Plan:
    """The variants of one cast the builder makes: `pairs` of (a target's index, a sacrifice's tag)."""

    name: str
    heads: list[str]
    pairs: list[tuple[int, str]]
    shapes: list[Any]
    """Each target's `_shape`."""
    own: frozenset[tuple[int, str]]
    """The pairs that sacrifice a creature of the target's own kind."""
    ids: dict[tuple[int, str], str] = field(default_factory=dict)
    """Each variant's id as it was added to the net."""


def _shape(t: Transition) -> Any:
    """What kind of effect a target gets: the places it fills and guards by zone and side, and
    whether a permanent leaves the battlefield."""
    return (frozenset(tuple(p.split(":", 2)[:2]) for p, _ in t.outputs), frozenset(g.place.split(":", 1)[0] for g in t.guards),
            sum(1 for p, _ in t.inputs if p.startswith("perms:")))


def plan(name: str, aims: Sequence[Transition], sacrifices: Sequence[Transition],
         cards: Mapping[tuple[str, str], Any], side: str) -> Plan | None:
    """The variants to make of a cast with `aims` (one per target) and `sacrifices` (the first
    aim's variants): every target with two creatures, every creature with one target per `_shape`,
    each target of mine with the creatures of its own kind and card, and each move that takes a
    permanent of mine with every creature past its combat damage (the builder reads which permanents
    leave from their zones, `_leaving`). None when that is hardly fewer than all of them. `cards`:
    each kind's card."""
    tags = [t.id[len(aims[0].id):] for t in sacrifices]
    if not tags or len(set(tags)) < len(tags):
        return None
    kinds = {tag: str(t.provenance["sacrifices"]) for tag, t in zip(tags, sacrifices, strict=True)}

    def zone(tag: str) -> str:
        return tag[1 + len(kinds[tag]):]

    first = tags[0]
    second = next((t for t in tags if kinds[t] != kinds[first] and zone(t) != zone(first)), tags[-1])
    wanted: dict[tuple[int, str], None] = {}
    shapes = [_shape(aim) for aim in aims]
    own: set[tuple[int, str]] = set()
    late = [tag for tag in tags if zone(tag) and zone(tag)[1:] not in BATTLEFIELD_ZONES]
    for i, aim in enumerate(aims):
        wanted[i, first] = wanted[i, second] = None
        if shapes[i] not in shapes[:i]:
            wanted.update(((i, tag), None) for tag in tags)
        if any(p == f"perms:{side}" for p, _ in aim.inputs):  # (the sacrifice's own is not there yet)
            wanted.update(((i, tag), None) for tag in late)
        target = str(aim.provenance.get("target"))
        if any(p.split(":", 2)[1:] == [side, target] for p, _ in (*aim.inputs, *aim.reads)):
            card = cards.get((side, target))
            wanted.update(((i, tag), None) for tag in tags
                          if kinds[tag] == target or not zone(tag) and cards.get((side, kinds[tag])) == card)
            own.update((i, tag) for tag in tags if kinds[tag] == target)
    if len(wanted) > WORTH * len(aims) * len(tags):
        return None
    return Plan(name, [t.id for t in aims], list(wanted), shapes, frozenset(own))


def reads_the_sacrifice(t: Transition) -> bool:
    """A weight of `t` reads the creature sacrificed (its power): the target's arcs then depend on it."""
    return any("bound:" in place for _, w in (*t.inputs, *t.reads, *t.outputs) for place in w.places()) or \
        any("bound:" in place for g in t.guards for place in g.rhs.places()) or \
        t.generic is not None and any("bound:" in place for place in t.generic[1].places())


def split(net: PetriNet, plans: Mapping[str, Plan]) -> set[str]:
    """Replace the variants made for `plans` by their steps, once every pass has read them. Returns
    the names of the plans whose variants are not the sum of their steps: the net is then left as
    it is, incomplete, and must be built again with those casts whole."""
    groups: dict[tuple[str, str], dict[tuple[int, str], Transition]] = defaultdict(dict)
    failed: set[str] = set()
    made = {tid: name for name, p in plans.items() for tid in p.ids.values()}
    for t in net.transitions.values():
        tag = t.provenance.get(TAG)
        if tag is None:
            # a move made from a variant that does not say so
            failed |= {name for name, p in plans.items() if p.name in t.id and name not in failed
                       and any(tid in t.id for tid in p.ids.values())}
            continue
        name, i, sacrifice = tag
        first = plans[name].ids[i, sacrifice]
        suffix = t.id[len(first):]
        if t.kind != "cast" or not t.id.startswith(first) or t.max_fires is not None or \
                (i, sacrifice) in groups[name, suffix]:
            failed.add(name)
            continue
        groups[name, suffix][i, sacrifice] = t
    if len(made) < sum(len(p.ids) for p in plans.values()):
        failed |= set(plans)
    casts: dict[str, tuple[SplitCast, list[Transition]]] = {}
    apart: set[str] = set()
    for (name, suffix), group in groups.items():
        cast = _fit(plans[name], suffix, group)
        if cast is None:
            failed.add(name)
        else:
            casts[next(iter(group.values())).id] = (cast, _transitions(net, cast))
            for target in cast.targets:
                for sacrifice in cast.sacrifices:
                    if (target.id, sacrifice.id) in cast.apart:
                        apart.add(f"{target.head}{sacrifice.tag}{target.number}{cast.suffix}")
    answers = _answers(net, plans, groups, casts) if not failed else {}
    if answers is None:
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


def _answers(net: PetriNet, plans: Mapping[str, Plan], groups: Mapping[tuple[str, str], Mapping[tuple[int, str], Transition]],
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
            listed |= {f"{cast.name}~aim{i}" for i in targets} | {f"{cast.name}~sac{tag}" for tag in tags}
        out[place] = frozenset(listed)
    return out


def _explained(p: Plan, pair: tuple[int, str]) -> bool:
    """Whether every variant that may be no sum for the reason `pair` is none was made: it sacrifices
    the target's own kind (all of those are made), or every target of its shape was made with
    that creature. Else a variant nobody made may be tied too."""
    i, tag = pair
    made = set(p.pairs)
    return pair in p.own or all((j, tag) in made for j, shape in enumerate(p.shapes) if shape == p.shapes[i])


def _fit(p: Plan, suffix: str, group: Mapping[tuple[int, str], Transition]) -> SplitCast | None:
    """The steps the variants of `group` are the sums of, but those kept `apart`; None when they
    are not. The reference target is the one, of those made with every creature, that leaves the
    fewest apart."""
    targets = sorted({i for i, _ in group})
    tags = [tag for tag in dict.fromkeys(tag for _, tag in p.pairs) if any(tag == other for _, other in group)]
    # a pass made this suffix for some variants only: for whole rows and columns, or it is no product
    if any(((i, tag) in group) != (i in targets and tag in tags) for i, tag in p.pairs):
        return None
    j0 = max(tags, key=lambda tag: sum(1 for _, other in group if other == tag))
    if any((i, j0) not in group for i in targets) or len({_fixed(t) for t in group.values()}) > 1:
        return None
    items = {key: _items(t) for key, t in group.items()}
    bags = {key: Counter(found) for key, found in items.items()}
    best: SplitCast | None = None
    for i0 in targets:
        if best is not None and not best.apart:
            break
        if all((i0, tag) in group for tag in tags):
            cast = _fit_from(p, suffix, group, items, bags, targets, tags, i0, j0)
            if cast is not None and (best is None or len(cast.apart) < len(best.apart)):
                best = cast
    return best


def _fit_from(p: Plan, suffix: str, group: Mapping[tuple[int, str], Transition],
              items: Mapping[tuple[int, str], list[Item]], bags: Mapping[tuple[int, str], Counter[Item]],
              targets: Sequence[int], tags: Sequence[str], i0: int, j0: str) -> SplitCast | None:
    """`_fit` with target `i0` and creature `j0` as references."""
    corner = group[i0, j0]
    row, column = Counter(bags[i0, j0]), Counter(bags[i0, j0])
    for i in targets:
        row &= bags[i, j0]
    for tag in tags:
        column &= bags[i0, tag]
    pay = Counter(bags[i0, j0])
    pay.subtract(bags[i0, j0] - row)
    pay.subtract(bags[i0, j0] - column)
    if any(n < 0 for n in pay.values()):
        return None
    provenances = {key: _provenance(t) for key, t in group.items()}
    base = provenances[i0, j0]
    shared = {k: v for k, v in base.items() if k != "fires" and all(k in q and q[k] == v for q in provenances.values())}
    name = f"{p.name}{suffix}"
    seen: Counter[str] = Counter()
    numbers = []
    for head in p.heads:
        seen[head] += 1
        numbers.append(f"#{seen[head]}" if seen[head] > 1 else "")
    cast = SplitCast(
        name=name, model=replace(corner, id=f"{name}~pay", label=f"{corner.card}: its cost", provenance=shared),
        pay=Step(f"{name}~pay", _take(items[i0, j0], pay), {**shared, STEP: PAY}),
        targets=[Step(f"{name}~aim{i}", _take(items[i, j0], bags[i, j0] - row), provenances[i, j0],
                      group[i, j0].label, p.heads[i], numbers[i]) for i in targets],
        sacrifices=[Step(f"{name}~sac{tag}", _take(items[i0, tag], bags[i0, tag] - column), provenances[i0, tag],
                         tag=tag) for tag in tags],
        corner=base, suffix=suffix)
    at = dict(zip(targets, cast.targets, strict=True))
    of = {s.tag: s for s in cast.sacrifices}
    apart: set[tuple[str, str]] = set()
    for (i, tag), t in group.items():
        move, _ = cast.move(at[i], of[tag])
        if move.id != t.id:
            return None
        if Counter(_items(move)) != bags[i, tag] or move.transfers != t.transfers or move.label != t.label or \
                not _same_provenance(move.provenance, provenances[i, tag]):
            if not _explained(p, (i, tag)):
                return None
            apart.add((at[i].id, of[tag].id))
    return replace(cast, apart=frozenset(apart), made={})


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

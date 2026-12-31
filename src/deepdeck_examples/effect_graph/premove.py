"""A chosen line as a plan: what I do at each of my decisions, and the position each expects.

Owns `Plan` and `make_plan`. A plan is the line of a `ScenarioSearch` choice played out on the net,
move by move and pass by pass, through my turn and the opponent's as the line's reading with no
intervention has it, up to the next card I draw. Each of my decisions on the way is a `Point`: the
net's marking there and my steps. At a decision, `Plan.find` looks for the point whose view is the
Engine's (`comparator.compare`, the check the v3.1 line follower uses): found, its steps are the
answer and nothing is searched. Not found, something the plan did not expect has happened, and
`Plan.surprise` says what.

A plan ends early where its line did only because the search looks a few plays ahead: its last
point then has no steps (`END`), and the search goes on from that point's marking, in the same tree.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace

from .comparator import Divergence, compare, favourable, view
from .petri import STEPS, PetriNet
from .scenarios import PLAYS, Line
from .search import Step
from .win_share import ATTACK, ATTACKS, BLOCKED, MAIN, Event, WinShare

PLAY, PASS, ATTACKING, BLOCKING, END = "play", "pass", "attack", "block", "end"
DECISIONS = {"priority": frozenset({PLAY, PASS, END}), "attackers": frozenset({ATTACKING}),
             "blockers": frozenset({BLOCKING})}
"""The points each kind of Engine decision may be at."""
BLOCKS = STEPS.index("declareBlockers")
SECOND_MAIN = STEPS.index("main2")
MAX_POINTS = 6 * len(STEPS)


@dataclass
class Point:
    """One of my decisions on the plan: the position it expects and the steps I answer with."""

    kind: str
    marking: dict[str, float]
    steps: tuple[Step, ...] = ()


@dataclass
class Plan:
    """A line to play without searching (the module's docstring)."""

    net: PetriNet
    origin: Mapping[str, float]
    """The stable position its values count from."""
    label: str
    value: float
    points: list[Point]
    baseline: tuple[Mapping[str, float], Mapping[str, float]]
    """The net's and the Engine's view of the position it starts from."""
    index: int = 0
    """The first point not played yet."""
    sure: bool = False
    """Whether the line wins in every scenario (`Line.sure`)."""
    refused: set[str] = field(default_factory=set)
    """The policy's moves this plan was already preferred to, in the position it is in now: a play of the
    plan changes that position, so it ends them (`played`)."""

    def find(self, kind: str, observed: Mapping[str, float], skip: Iterable[str] = ()) -> Point | None:
        """The next point of the plan that is this decision, None when the position is not one the plan
        expects. The points before it are done (the Engine does not ask at every step)."""
        skipped = tuple(skip)
        for i in range(self.index, len(self.points)):
            point = self.points[i]
            if point.kind in DECISIONS.get(kind, ()) and not self._off(point, observed, skipped):
                self.index = i
                return point
        return None

    def played(self, floated: str | None = None) -> None:
        """The point found last is done, or only the mana move `floated` its steps begin with: the rest of them is then
        still to do, with that mana there. Once it is a play, nothing is refused any more: a move put off for
        it (a land after a creature) may be as good as a pass now, and is weighed again if the policy
        still wants it. A move refused for a pass stays refused, since a pass brings nothing new."""
        if self.index < len(self.points) and self.points[self.index].kind == PLAY:
            self.refused.clear()
            point = self.points[self.index]
            at = next((i for i, step in enumerate(point.steps) if step.transition == floated), None)
            if floated is not None and at is not None and self.net.enabled(point.marking, self.net.transitions[floated]):
                step = point.steps[at]
                left = (replace(step, times=step.times - 1),) if step.times > 1 else ()
                self.points[self.index] = Point(PLAY, self.net.settle(self.net.fire(point.marking, floated)),
                                                (*point.steps[:at], *left, *point.steps[at + 1:]))
                return
        self.index += 1

    def _off(self, point: Point, observed: Mapping[str, float], skip: tuple[str, ...]) -> list[Divergence]:
        """What differs from the point; more mana left than planned (another land tapped) does not."""
        return [d for d in compare(view(self.net, point.marking), observed, baseline=self.baseline, skip=skip)
                if not (d.quantity.startswith("manaLeft:me") and favourable(d))]

    def surprise(self, kind: str, observed: Mapping[str, float], skip: Iterable[str] = ()) -> str:
        """Why no point fits, from the closest one left: "opponent" (its cards or its declaration are not
        the ones expected), "cards" (my hand is not: a card drawn or found), "result" (anything else)."""
        skipped = tuple(skip)
        fits = [p for p in self.points[self.index:] if p.kind in DECISIONS.get(kind, ())]
        if not fits:
            return "ended"
        off = min((self._off(p, observed, skipped) for p in fits), key=len)
        names = [d.quantity.split(":") for d in off]
        if any(n[0] == "hand" and n[1:2] == ["me"] for n in names):
            return "cards"
        if any(n[1:2] == ["opponent"] for n in names):
            return "opponent"
        return "result"


def fire(net: PetriNet, marking: Mapping[str, float], steps: Sequence[Step]) -> dict[str, float]:
    """`marking` once `steps` are made and have resolved. Raises ValueError when the net does not allow one."""
    current = dict(marking)
    for step in steps:
        for _ in range(step.times):
            current = net.fire(current, step.transition)
    current = net.settle(current)
    return net.resolve_held(current) if net.waiting(current) else current


def make_plan(evaluator: WinShare, line: Line, root: Mapping[str, float], *, origin: Mapping[str, float] | None = None,
              cap: int | None = None, observed: Mapping[str, float] | None = None) -> Plan:
    """`line` (weighed from `root`) as a plan. `cap`: the plays a line may make (`ScenarioSearch.moves`):
    a line that made them all in my main phase is planned up to the last one only, since what follows was
    not looked at. `observed`: the Engine's view of `root` (None: the net's)."""
    net = evaluator.net
    points: list[Point] = []
    marking = net.settle(root)
    seen = view(net, marking)
    plan = Plan(net, marking if origin is None else origin, line.label, line.value, points,
                (seen, seen if observed is None else observed), sure=line.sure)
    with contextlib.suppress(ValueError):  # a step the net does not allow in this order: the plan stops before it
        _walk(evaluator, line, marking, points, cap)
    return plan


def _walk(e: WinShare, line: Line, marking: dict[str, float], points: list[Point], cap: int | None) -> None:
    net = e.net
    me = e.player
    current = marking
    left = line.plays if cap is not None and line.plays >= cap and e.where(marking)[0] == me else -1
    move: list[Step] = []
    declaring: list[Step] = []
    for step in line.steps:
        t = net.transitions[step.transition]
        if t.kind == "draw":
            return
        if t.kind == "attack":
            declaring.append(step)
            continue
        if t.kind == "pass":
            if t.id == f"pass:{me}:declareAttackers":
                points.append(Point(ATTACKING, current, tuple(declaring)))
                current = fire(net, current, declaring)
            points.append(Point(PASS, current, (step,)))
            current = fire(net, current, [step])
            continue
        move.append(step)
        if t.kind in PLAYS:
            points.append(Point(PLAY, current, tuple(move)))
            current = fire(net, current, move)
            move = []
            left -= 1
            if left == 0:
                points.append(Point(END, current))
                return
    _follow(e, list(line.base.events) if line.base is not None else [], current, points)


def _follow(e: WinShare, events: list[Event], current: dict[str, float], points: list[Point]) -> None:
    """The rest of the line's reading, to my next draw: the other side does what the reading has it do."""
    net, me = e.net, e.player

    def take(what: str, side: str, window: str | None = None) -> Event | None:
        event = events[0] if events else None
        if event is None or event.what != what or event.side != side or \
                window is not None and (event.answer is None or event.answer.window != window):
            return None
        return events.pop(0)

    declared: tuple[str | None, int] | None = None
    late: Event | None = None
    """My answer to an attack they do not make: the Engine then skips that step, so it waits for their second main phase."""
    while len(points) < MAX_POINTS:
        owner, index = e.where(current)
        if owner is None or e.result(current, me) is not None:
            return
        other = e.other(owner)
        if (owner, index) != declared:
            declared = (owner, index)
            if index == ATTACKS and (attack := take("attack", owner)) is not None:
                steps = tuple(s for s in attack.steps if net.transitions[s.transition].kind == "attack")
                if owner == me:
                    points.append(Point(ATTACKING, current, steps))
                current = fire(net, current, steps)
                # my answer to an attack is made while I have priority there, before the blocks
                if owner != me and (answer := take("answer", me, ATTACK)) is not None and not steps:
                    late = answer
                elif owner != me and answer is not None:
                    points.append(Point(PLAY, current, answer.steps))
                    current = fire(net, current, answer.steps)
            elif index == BLOCKS:
                if (answer := take("answer", other, ATTACK)) is not None:
                    current = fire(net, current, answer.steps)
                block = take("block", other)
                steps = block.steps if block is not None else ()
                if other == me:
                    points.append(Point(BLOCKING, current, steps))
                current = fire(net, current, steps)
                if (trick := take("answer", owner, BLOCKED)) is not None:
                    if owner == me:
                        points.append(Point(END, current))
                        return  # (which one, and on what, is weighed again once their blocks are there)
                    current = fire(net, current, trick.steps)
            elif index < ATTACKS and (answer := take("answer", owner, MAIN)) is not None:
                if owner == me:
                    points.append(Point(PLAY, current, answer.steps))
                current = fire(net, current, answer.steps)
            elif index == SECOND_MAIN and late is not None:
                points.append(Point(PLAY, current, late.steps))
                current, late = fire(net, current, late.steps), None
        stepped = e.advance(current)
        if stepped is None:
            return
        t = net.transitions[stepped[0].transition]
        if t.kind == "draw" and t.side == me:
            return  # a new card: a new plan
        if t.kind == "pass":
            points.append(Point(PASS, current, (stepped[0],)))
        current = stepped[1]

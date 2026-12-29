"""My candidate lines, each weighed over the opponent's scenarios: probability x win share.

Owns `ScenarioSearch`: at a position it lists my lines to a small horizon (the rest of my turn,
then the opponent's next combat), values each with `win_share.WinShare` under every scenario,
and returns the line with the best expected value (`Choice`), with what it weighed
(`Choice.explain`, a plain dict).

**Lines.** On my turn: up to `moves` plays (a cast, a land, an activation, each resolved), then,
when my declare-attackers step is still ahead, every attack declaration the net allows (so many
of each kind, at most `max_attacks`; holding back is one of them). On the opponent's turn: a
pass, or one of my moves the net allows there. Every move comes from the net's own generators
(`Mover.moves`): a line is a firing sequence, never a guess. A spell that must have a target and has
none here is no move of either side (`PetriNet.aimless`): the stack is empty where a line is listed, so
a spell that counters one cannot be cast.

**Scenarios**, in this order, for each line:

1. *no intervention*: both combats as they stand (`WinShare.read`);
2. *an instant-speed answer*: the opponent makes one move once my attackers are declared, before
   its blocks;
3. *an answer on its turn*: the opponent makes one move in its main phase, before its attack
   (what takes my last blocker away).

An answer is a card the marking shows in its hand or a move of a permanent it controls
(probability 1), or a card it may hold (`Holdings.p_holds`). The net decides where each is
legal (a sorcery is no answer in my turn) and whether its mana pays for it. A card usable at
both windows is one scenario: the window that is worse for me. In every scenario I may answer
its attack with one move of my own that the marking shows (a card in my hand, an ability), when
that is better for me.

**The decision.** The scenarios of a line are sorted worst for me first and each gets the
probability that the opponent holds it and none of the worse ones (as `Expectimax._answer`
does); "no intervention" is always available, so it takes what is left. The line's value is the
sum of probability x value. A line worth +1 in every scenario is `sure`.

**The order of the work.** Every line is read with no intervention first. "No intervention" is
always available to the opponent, so that value is an upper bound of the line's; the scenarios are
then read from the highest bound down, and a line whose bound is no better than the best expected
value found needs none (`Line.weighed` off, its value the bound). The clock stops a reading, it
never shortens one (`win_share.OutOfTime`): a line not read by then is left out, not misjudged.
Among equal values the line that has dealt the most is played, then the first.

**A creature that dies as it enters**, with no toughness at my position (`_spent`), is a card spent for
nothing: its line costs what a card of my deck is worth (`Potential.card_lost`). Without it the play
would be worth a pass, and a policy that wants it would be followed.

A wide board has more block declarations than a decision can play out, so the lines are read in
passes (`WIDTHS`): every line against the natural blocks of each combat (`win_share.NATURAL`), then, while there is
time, every line against more. All the lines compared were read at the same width, the widest one
finished; a position with few declarations is read in full by the first pass.

**A choice compares like with like.** When the clock stops a pass, the lines it leaves may not have been
read alike: one weighed over the opponent's answers and its rivals not, or one read and its rivals not.
The first are compared with no intervention, which all of them have (`_level`); the second is no
comparison, and no line is chosen (`Choice.best` is None).

No card is named and no tactic is written here: which moves exist, when they are legal and what
they do are the net's.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from .holdings import Holdings
from .petri import sorcery_window
from .petri_kinds import toughness_of
from .search import Step, marking_key
from .win_share import (
    ATTACK,
    ATTACKS,
    BLOCKED,
    EPS,
    MAIN,
    MODEL,
    NATURAL,
    OPEN,
    Answer,
    OutOfTime,
    Reading,
    WinShare,
)

PLAYS = frozenset({"cast", "land", "activate"})
"""My moves a line may start with (the Engine's priority actions)."""
ANSWERS = frozenset({"cast", "activate"})
"""Moves that may answer a line."""
THEIRS = (ATTACK, MAIN)
"""When the opponent may answer a line of my turn."""
OWN = (ATTACK, BLOCKED)
"""When I may: to its attack, and in my own combat once its blocks are declared."""
CAPS = {"answers": "max_answers", "lines": "max_lines", "attacks": "max_attacks"}
"""The caps more time may raise (`ScenarioSearch._widen`), as `Choice.limits` names them."""
LISTING = 0.35
"""The share of the time that listing the lines may take: the rest is for reading them."""
WIDTHS = (NATURAL, 8, 32)
"""Block declarations played out per combat in each pass before the full one
(`WinShare.block_sets`), the best-first order's first ones."""
WIDER = 3
"""A wider pass is begun when this many times the last one's time is left."""
HORIZON = "my turn, then the opponent's next combat"
NAMES = {1: "no intervention", 2: "instant-speed answer", 3: "answer on their turn"}


@dataclass
class Scenario:
    """One scenario of a line: `holds` is the probability that the opponent can make the
    answer, `probability` the weight it got in the line's value."""

    order: int
    answer: str | None
    holds: float
    value: float
    reading: Reading
    probability: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {"scenario": self.order, "name": NAMES[self.order], "answer": self.answer,
                "holds": round(self.holds, 4), "probability": round(self.probability, 4),
                "value": round(self.value, 4), "line": self.reading.line()}


@dataclass
class Line:
    """A line of mine: its steps on the net, the position they reach, its expected value."""

    steps: tuple[Step, ...]
    position: dict[str, float]
    label: str
    value: float = 0.0
    sure: bool = False
    bounded: bool = False
    settled: bool = False
    """The line stays in the step it started in, and that step's declaration was made already
    (`WinShare.read`)."""
    plays: int = 0
    """My plays (casts, lands, activations) before the attack."""
    weighed: bool = False
    """Read under every scenario; off: `value` is the one with no intervention, an upper bound."""
    early: bool = True
    """Read among the first: holding back and the widest attack of each position, before the attacks
    in between."""
    taken: float = 0.0
    """The share of the win I took by the end of it, with no intervention: what orders equal values."""
    spent: int = 0
    """My creatures its plays cast that died at once with no toughness (`ScenarioSearch._spent`)."""
    start: Mapping[str, float] | None = None
    """The position its shares count from, when its own plays moved it (`ScenarioSearch.investment`) or a
    card was drawn on the way (`walked`)."""
    walked: tuple[tuple[Mapping[str, float], tuple[Step, dict[str, float]]], ...] = ()
    """The draws made between its plays and its attack: (the position before, the step and the one after)."""
    scenarios: list[Scenario] = field(default_factory=list)

    @property
    def base(self) -> Reading | None:
        """The line's reading with no intervention."""
        return next((s.reading for s in self.scenarios if s.order == 1), None)

    def to_dict(self) -> dict[str, Any]:
        return {"line": self.label, "value": round(self.value, 4), "sure": self.sure,
                "scenarios": [s.to_dict() for s in self.scenarios]}


@dataclass
class _Group:
    """One answer of a side, at each window it may be made at."""

    label: str
    holds: float
    answers: list[Answer]
    hand: str | None


@dataclass
class _Done:
    """The last complete pass of a `choose` (or what a first one, cut, had read)."""

    reach: dict[str, int]
    read: list[Line] = field(default_factory=list)
    passes: int = 0
    deeper: bool = False


@dataclass
class _Source:
    """A card in hand, or a permanent's ability, that a side may answer with: its moves' ids."""

    label: str
    hand: str | None
    """The place of the card in hand; None for an ability."""
    any: list[str] = field(default_factory=list)
    instant: list[str] = field(default_factory=list)
    """The ones that do not need the sorcery window."""


@dataclass
class Choice:
    """The lines weighed at one position, the best one first in `best` (None: nothing was read, or one
    line alone while the clock left its rivals out: there is nothing it is better than)."""

    player: str
    lines: list[Line]
    best: Line | None
    seconds: float = 0.0
    readings: int = 0
    standing: float = 0.0
    """The value of the position the shares count from, before anything is done."""
    root: Mapping[str, float] = field(default_factory=dict)
    """The settled position the lines start from."""
    width: int = 0
    """The block declarations per combat the lines were read against (`WIDTHS`)."""
    cut: bool = False
    """The clock left something out that more time would read (a wider pass included)."""
    limits: frozenset[str] = frozenset()
    """What left something out: "clock", or a cap: "lines", "attacks", "answers" (`ScenarioSearch`; only
    `widen` lifts them), "blocks" (more declarations than `width`)."""
    passes: int = 0
    """The complete passes over all the lines listed; the last of them gave the lines (0: a cut one did)."""
    reach: Mapping[str, int] = field(default_factory=dict)
    """What the pass that gave the lines was allowed: `width`, `moves`, `answers`, `lines`, `attacks`."""
    deeper: bool = False
    """A line made all the plays it may: with one play more there may be others."""

    @property
    def out_of_time(self) -> bool:
        """The clock left something out."""
        return "clock" in self.limits

    @property
    def at_cap(self) -> bool:
        """A cap left something out."""
        return bool(self.limits - {"clock"})

    @property
    def truncated(self) -> bool:
        """The clock or a cap left something out."""
        return bool(self.limits)

    @property
    def open(self) -> bool:
        """More time would read more: what the clock cut, or what `widen` adds."""
        return self.cut or self.deeper or not self.limits.isdisjoint(CAPS)

    @staticmethod
    def rank(line: Line) -> tuple[float, float]:
        return round(line.value, 9), round(line.taken, 9)

    def best_of(self, wanted: Callable[[Line], bool]) -> Line | None:
        """The best line among the wanted ones; one whose value is only a bound counts when no wanted
        line was weighed."""
        own = [line for line in self.lines if wanted(line)]
        return max([line for line in own if line.weighed] or own, key=self.rank, default=None)

    def explain(self, top: int = 6) -> dict[str, Any]:
        """What was weighed, as a plain dict (JSON): the move, its expected value, its scenarios
        (probability, value, line), my best line and the opponent's best line with no
        intervention, and the other lines' values."""
        ranked = sorted(self.lines, key=lambda line: -line.value)
        out: dict[str, Any] = {
            "model": MODEL, "horizon": HORIZON, "truncated": self.truncated,
            "outOfTime": self.out_of_time, "atCap": self.at_cap, "passes": self.passes, "reach": dict(self.reach),
            "ms": round(1000 * self.seconds, 2), "readings": self.readings, "width": self.width,
            "lines": [{"line": line.label, "value": round(line.value, 4), "sure": line.sure} for line in ranked[:top]],
        }
        best = self.best
        if best is not None:
            base = best.base
            events = base.events if base is not None else []
            out.update({
                "move": best.label, "value": round(best.value, 4), "sure": best.sure,
                "gain": round(best.value - self.standing, 4),
                "bounded": best.bounded, "scenarios": [s.to_dict() for s in best.scenarios],
                "myLine": [best.label, *(e.label for e in events if e.side == self.player)],
                "theirLine": [e.label for e in events if e.side != self.player],
            })
        return out


class ScenarioSearch:
    own: tuple[str, ...] = (ATTACK,)
    """The windows my own answers are read at (`OWN`: my combat's too)."""

    """My lines at a position, each weighed over the opponent's scenarios (`choose`)."""

    def __init__(self, evaluator: WinShare, *, moves: int = 2, max_lines: int = 64, max_attacks: int = 32,
                 max_answers: int = 6, investment: bool = False) -> None:
        self.e = evaluator
        self.moves = moves
        """Plays of mine a line may make before its attack."""
        self.max_lines = max_lines
        self.max_attacks = max_attacks
        """Attack declarations listed per position (holding back and attacking with everything
        always among them)."""
        self._played: list[Mapping[str, float]] = []
        """The position each listed line's plays reach, before its attack."""
        self._moved: dict[Any, list[tuple[tuple[Step, ...], dict[str, float]]]] = {}
        """The moves of the positions one `choose` lists its lines from."""
        self.max_answers = max_answers
        """Answers weighed per side, the likeliest first."""
        self.investment = investment
        """What my own plays cost me (life paid, cards drawn out of my library) is not counted as damage
        the opponent dealt (`WinShare.invested`); off: it is, like any other life lost."""
        self._answer_sources: dict[str, list[_Source]] = {}
        self._end: float | None = None
        """When `choose` must be over."""
        self.truncated = False
        self._limits: set[str] = set()
        """`Choice.limits`, so far."""
        self._cut = False
        """The clock stopped something (`Choice.cut`)."""

    def choose(self, marking: Mapping[str, float], holdings: Holdings | None = None, *, settled: bool = False,
               moves: int | None = None, replies: bool = True, max_seconds: float = 1.0,
               origin: Mapping[str, float] | None = None, prefer: Callable[[Line], bool] | None = None,
               lone: bool = True, early: bool = False, widen: bool = False) -> Choice:
        """The best line at `marking`. `holdings`: what the opponent may hold (None: its hand is
        in the marking). `settled`: a player has priority at `marking`, so what its step declares
        (attackers, blockers) is declared already; off: that declaration is still to make.
        `moves`: plays per line (None: `self.moves`). `replies`: on the opponent's turn, my
        moves there are lines too (off: the pass alone, as when I declare blocks). `origin`: the
        position the shares count from, when `marking` is further along a plan made there (None:
        `marking`). `prefer`: lines read first, the best of which is weighed too (the policy's
        move). `lone` off: a position with one line only is not read, there is nothing to choose.
        `early`: before the lines are all listed, read a preferred one and its simplest rivals
        (`_early`), so that a clock that stops the listing leaves something to compare. `widen`:
        when all of it is read and time is left, read again with higher caps, then a play more
        (`_widen`)."""
        e = self.e
        started = time.perf_counter()
        before = e.readings
        deadline = self._end = started + max_seconds
        if e.potential is not None:
            e.potential.tick = e.check
        e.deadline = started + LISTING * max_seconds
        self.truncated = False
        lines: list[Line] = []
        first: list[Line] = []
        self._cut = False
        self._limits.clear()
        self._moved.clear()
        full = e.block_sets
        most = self.moves if moves is None else moves
        done = _Done(reach=self._reach(most, full))
        standing = 0.0
        root: dict[str, float] = dict(marking)
        try:
            root = e.net.settle(marking)
            start = root if origin is None else origin
            standing = e.standing(start)
            if early and most > 0 and e.where(root)[0] == e.player:
                e.deadline = deadline
                first = self._early(root, settled, start, prefer)
                now = time.perf_counter()
                e.deadline = now + LISTING * (deadline - now)
            lines, theirs, mine = self._listed(root, start, settled, most, replies, holdings)
            e.deadline = deadline
            if len(lines) == 1 and not lone:
                return Choice(e.player, lines, lines[0], time.perf_counter() - started, 0, standing, root,
                              cut=self._cut, limits=self._limited(lines), reach=done.reach)
            listed = not self._cut
            for wide in [*(w for w in WIDTHS if w < full), full]:
                e.block_sets = wide
                began = time.perf_counter()
                out, finished = self._pass(lines, prefer, start, theirs, mine)
                if finished or not done.read:
                    done.read, done.reach = out, self._reach(most, wide)
                if not finished:
                    self._cut = True
                    break
                done.passes += listed
                done.deeper = self._deeper(root, out, most)
                now = time.perf_counter()
                if not any(line.bounded for line in out):
                    break  # (nothing was left out)
                if WIDER * (now - began) > deadline - now:
                    self._cut = wide < full
                    break  # (a wider pass would not end in time)
            if widen and not self._cut:
                e.block_sets = full
                self._widen(done, root, most, now - began, prefer, start,
                            lambda plays: self._listed(root, start, settled, plays, replies, holdings))
        except OutOfTime:
            self.truncated = self._cut = True
        finally:
            e.deadline = None
            e.block_sets = full
        if len(done.read) < len(first):
            # the clock stopped the pass before it was back where `_early` was
            done.read, done.reach = first, self._reach(1, WIDTHS[0])
        choice = Choice(e.player, done.read, None, time.perf_counter() - started, e.readings - before, standing, root,
                        done.reach["width"], self._cut, self._limited(done.read), done.passes, done.reach, done.deeper)
        if len(done.read) != 1 or len(lines) == 1:
            choice.best = choice.best_of(lambda line: True)
        return choice

    def _listed(self, root: dict[str, float], start: Mapping[str, float], settled: bool, moves: int, replies: bool,
                holdings: Holdings | None) -> tuple[list[Line], list[_Group], list[_Group]]:
        """The lines at `root`, the opponent's answers and mine, under the present caps."""
        e = self.e
        theirs: list[_Group] = []
        mine: list[_Group] = []
        if e.where(root)[0] == e.player:
            lines = self._my_lines(root, settled, moves)
            theirs = self._answers(e.opponent, root, holdings, THEIRS)
            mine = self._answers(e.player, root, None, self.own)
        else:
            lines = self._replies(root, settled) if replies else [Line((), root, "pass", settled=settled)]
            self._played = [line.position for line in lines]
        self._invest(lines, start, root)
        return lines, theirs, mine

    def _widen(self, done: _Done, root: Mapping[str, float], moves: int, took: float,
               prefer: Callable[[Line], bool] | None, start: Mapping[str, float],
               listed: Callable[[int], tuple[list[Line], list[_Group], list[_Group]]]) -> None:
        """Read all of it again with more allowed, one step at a time while there is time: twice the
        answers while some are left out, then twice the lines and the attacks, then one play more a line.
        `done`, the last complete pass (`took` seconds), changes only when a step is complete: the clock
        may cut its listing or its reading, and what it leaves is not the answer. A step begins when
        `WIDER` times the last one's time is left."""
        end = self._end
        assert end is not None
        caps = {name: getattr(self, name) for name in CAPS.values()}
        plays, limits = moves, set(self._limits)
        try:
            while True:
                raised = ["answers"] if "answers" in limits else [name for name in ("lines", "attacks") if name in limits]
                if not raised and (plays > moves or not done.deeper):
                    return  # (nothing is left out that this may add)
                began = time.perf_counter()
                if WIDER * took > end - began:
                    self._cut = True
                    return
                for name in raised:
                    setattr(self, CAPS[name], max(1, 2 * getattr(self, CAPS[name])))
                if not raised:
                    plays += 1
                self.truncated = False
                self._limits.clear()
                lines, theirs, mine = listed(plays)
                if self._cut:
                    return
                read, finished = self._pass(lines, prefer, start, theirs, mine)
                if not finished:
                    self._cut = True
                    return
                limits, took = set(self._limits), time.perf_counter() - began
                done.read, done.reach = read, self._reach(plays, self.e.block_sets)
                done.passes += 1
                done.deeper = self._deeper(root, read, plays)
        except OutOfTime:
            self._cut = True
        finally:
            self._limits = limits
            for name, cap in caps.items():
                setattr(self, name, cap)

    def _reach(self, moves: int, width: int) -> dict[str, int]:
        return {"width": width, "moves": moves, **{name: getattr(self, cap) for name, cap in CAPS.items()}}

    def _deeper(self, root: Mapping[str, float], lines: list[Line], moves: int) -> bool:
        """Whether a line of my turn made all the plays it may."""
        return self.e.where(root)[0] == self.e.player and 0 < moves <= max((line.plays for line in lines), default=0)

    def _limited(self, lines: list[Line]) -> frozenset[str]:
        return frozenset(self._limits | ({"clock"} if self._cut else set())
                         | ({"blocks"} if any(line.bounded for line in lines) else set()))

    def _invest(self, lines: list[Line], start: Mapping[str, float], root: Mapping[str, float]) -> None:
        """Set the position each line's shares count from: `start`, moved by what its plays cost me
        (`investment`) and by the cards drawn before its attack (`WinShare.rebased`)."""
        for line, played in zip(lines, self._played, strict=True):
            if self.investment:
                line.start = self.e.invested(start, root, played)
            for before, stepped in line.walked:
                line.start = self.e.rebased(start if line.start is None else line.start, before, stepped)

    def _early(self, root: dict[str, float], settled: bool, start: Mapping[str, float],
               prefer: Callable[[Line], bool] | None) -> list[Line]:
        """The lines that say most, read with no intervention at the narrowest width before the others
        are listed: a preferred one of one play (or none), then holding back and the widest attack.
        What they read stays in the evaluator's tables, so the first pass has them for nothing."""
        e = self.e
        full, truncated, cut = e.block_sets, self.truncated, self._cut
        read: list[Line] = []
        e.block_sets = min(full, WIDTHS[0])
        try:
            lines = self._my_lines(root, settled, 1)
            self._invest(lines, start, root)
            simple = [line for line in lines if line.early]
            wanted = [line for line in simple if prefer is not None and prefer(line)][:2]
            for line in [*wanted, *(line for line in simple if line.plays == 0 and line not in wanted)]:
                self._read_alone(line, start, [])
                read.append(line)
        except OutOfTime:
            pass
        finally:
            e.block_sets, self.truncated, self._cut = full, truncated, cut
        return read

    def _pass(self, lines: list[Line], prefer: Callable[[Line], bool] | None, root: Mapping[str, float],
              theirs: list[_Group], mine: list[_Group]) -> tuple[list[Line], bool]:
        """The lines read at the evaluator's present width, in the order they were listed (among equals,
        the first is played), and whether all of it was done in time. What is read first (`_order`) is
        what a choice needs at least: a preferred line and its simplest rivals."""
        fresh = [replace(line, scenarios=[], weighed=False, bounded=False) for line in lines]
        wanted = [prefer is not None and prefer(line) for line in fresh]
        read: set[int] = set()
        finished = True
        try:
            for i in self._order(fresh, wanted):
                self._read_alone(fresh[i], root, mine)
                read.add(i)
            for group in ([line for line, own in zip(fresh, wanted, strict=True) if own], fresh):
                self._weigh_best(group, root, theirs, mine)
        except OutOfTime:
            finished = False
            self._level(fresh, wanted)
        return [line for i, line in enumerate(fresh) if i in read], finished

    @staticmethod
    def _order(lines: list[Line], wanted: list[bool]) -> list[int]:
        """The places of `lines` in the order to read them: a preferred line or two of one play at most,
        holding back and the widest attack with no play (what `_early` read), then the other preferred
        lines, the early ones and the rest."""
        early = [i for i, line in enumerate(lines) if line.early]
        first = [i for i in early if wanted[i] and lines[i].plays <= 1][:2]
        first += [i for i in early if lines[i].plays == 0 and i not in first]
        rest = [i for i in range(len(lines)) if i not in first]
        return [*first, *sorted(rest, key=lambda i: (not wanted[i], not lines[i].early))]

    @staticmethod
    def _level(lines: list[Line], wanted: list[bool]) -> None:
        """After the clock stopped the weighing: unless a line and a rival of it were both weighed (a
        preferred line and another, when some are preferred), every line goes back to its value with no
        intervention. A weighed value only goes down from there, so the one line weighed would be
        compared with bounds the others may not keep, or win for want of a rival."""
        done = [own for line, own in zip(lines, wanted, strict=True) if line.weighed]
        if len(done) > 1 and (len(set(done)) > 1 or not any(wanted)):
            return
        for line in lines:
            if line.weighed and (base := line.base) is not None:
                line.value, line.sure, line.weighed = base.value, False, False
                line.scenarios = [Scenario(1, None, 1.0, base.value, base, probability=1.0)]

    def _weigh_best(self, lines: list[Line], root: Mapping[str, float], theirs: list[_Group],
                    mine: list[_Group]) -> None:
        """Read the scenarios of `lines`, the highest value with no intervention first, until no line
        left can be better than the best one weighed."""
        best = max((Choice.rank(line) for line in lines if line.weighed), default=None)
        for line in sorted((line for line in lines if not line.weighed), key=Choice.rank, reverse=True):
            if best is not None and Choice.rank(line) <= best:
                break
            self._weigh(line, root, theirs, mine)
            best = Choice.rank(line) if best is None else max(best, Choice.rank(line))

    # -- my lines

    def _my_lines(self, root: dict[str, float], settled: bool, moves: int) -> list[Line]:
        e = self.e
        net = e.net
        mover = e.s.all_my_moves
        mover.tick = e.check
        positions: list[tuple[tuple[Step, ...], dict[str, float], int]] = [((), root, 0)]
        plays = {0: 0}  # each position's plays, by its place in the list
        seen = {marking_key(root)}
        frontier = positions[:]
        for depth in range(1, moves + 1):
            reached: list[tuple[tuple[Step, ...], dict[str, float], int]] = []
            for steps, marking, spent in frontier:
                if e.result(marking, e.player) is not None:
                    continue
                if e.late():
                    self.truncated = self._cut = True
                    break
                here = marking_key(marking)
                if here not in self._moved:
                    try:
                        self._moved[here] = list(mover.moves(marking, greedy_only=True))
                    except OutOfTime:
                        self.truncated = self._cut = True
                        break
                for move, child in self._moved[here]:
                    if net.transitions[move[-1].transition].kind not in PLAYS or move[-1].transition in net.aimless:
                        continue
                    if net.waiting(child):
                        child = net.resolve_held(child)  # the opponent passes: it resolves
                    key = marking_key(child)
                    if key not in seen:
                        seen.add(key)
                        reached.append(((*steps, *move), child, spent + self._spent(marking, move, child)))
            plays.update({len(positions) + i: depth for i in range(len(reached))})
            positions += reached
            frontier = reached
        lines: list[Line] = []
        self._played = []
        listing, e.deadline = e.deadline, self._end  # (the root's own lines have all the time there is)
        try:
            for place, (steps, marking, spent) in enumerate(positions):
                if len(lines) >= self.max_lines:
                    self.truncated = True
                    self._limits.add("lines")
                    break
                found = self._attack_lines(steps, marking, settled, plays[place])
                for line in found:
                    line.spent = spent
                lines += found
                self._played += [marking] * (len(lines) - len(self._played))
                e.deadline = listing
        except OutOfTime:
            self.truncated = self._cut = True
        return lines

    def _spent(self, before: Mapping[str, float], move: tuple[Step, ...], after: Mapping[str, float]) -> int:
        """The creatures of mine `move` cast that are not in play `after` it because they had no toughness
        there (CR 704.5f). One that left for another reason (a sacrifice it asks for) is not counted:
        that is what the card does."""
        e = self.e
        if e.potential is None or e.potential.card_lost() <= 0:
            return 0
        out = 0
        for step in move:
            t = e.net.transitions[step.transition]
            info = e.net.kinds.get((e.player, str(t.card))) if t.kind == "cast" and t.side == e.player else None
            if info is None:
                continue
            was, now = (sum(n for kind, n in e.potential.in_play(m, e.player).items()
                            if e.potential.card(e.player, kind) == t.card) for m in (before, after))
            left = float(info["toughness"]) + sum(
                c * after.get(place, 0.0) for c, place, _ in toughness_of(e.player, str(t.card), info).terms)
            out += now <= was and left <= 0
        return out

    def _attack_lines(self, steps: tuple[Step, ...], marking: dict[str, float], settled: bool,
                      plays: int) -> list[Line]:
        """The lines that go on from one position of my turn: one per attack declaration while that
        step is ahead, else the position as it is."""
        e = self.e
        net = e.net
        owner, index = e.where(marking)
        passes: list[Step] = []
        walked: list[tuple[Mapping[str, float], tuple[Step, dict[str, float]]]] = []
        current = marking
        while owner == e.player and index < ATTACKS and e.result(current, e.player) is None:
            stepped = e.advance(current)
            if stepped is None:
                break
            passes.append(stepped[0])
            if net.transitions[stepped[0].transition].kind == "draw":
                walked.append((current, stepped))
            current = stepped[1]
            owner, index = e.where(current)
        if owner == e.player and index == ATTACKS and (passes or not settled):
            attacks = self._attacks(current)
            widest = max((len(attack) for attack, _ in attacks), default=0)
            return [Line(whole := (*steps, *passes, *attack), declared, e.label(whole) or "no attack", plays=plays,
                         early=i == 0 or len(attack) == widest, walked=tuple(walked)) for i, (attack, declared) in enumerate(attacks)]
        if owner == e.player and index == ATTACKS:
            # the attack is declared already: the line goes on from it
            passing = net.transitions.get(f"pass:{e.player}:declareAttackers")
            if passing is not None and net.enabled(current, passing):
                passes.append(Step(passing.id))
                current = net.settle(net.fire(current, passing))
        whole = (*steps, *passes)
        return [Line(whole, current, e.label(whole) or "pass", settled=settled and not passes, plays=plays,
                     walked=tuple(walked))]

    def _attacks(self, marking: dict[str, float]) -> list[tuple[tuple[Step, ...], dict[str, float]]]:
        """Every attack declaration the net allows at my declare-attackers step, each followed by
        the pass that ends the declaration: (the steps, the position after the pass). So many of
        each kind (two creatures of a kind are one place), in the transitions' order; holding
        back first."""
        e = self.e
        net = e.net
        passing = net.transitions.get(f"pass:{e.player}:declareAttackers")
        attacks = e.seat(e.player).attack_moves()
        out: list[tuple[tuple[Step, ...], dict[str, float]]] = []
        seen: set[Any] = set()

        def offer(steps: tuple[Step, ...], current: Mapping[str, float]) -> None:
            e.check()
            if passing is None or not net.enabled(current, passing):
                return  # (an attack requirement unmet: not a legal declaration)
            declared = net.settle(net.fire(current, passing))
            key = marking_key(declared)
            if key not in seen:
                seen.add(key)
                out.append(((*steps, Step(passing.id)), declared))

        def walk(current: Mapping[str, float], first: int, steps: tuple[Step, ...]) -> None:
            if len(out) >= self.max_attacks:
                self.truncated = True
                self._limits.add("attacks")
                return
            offer(steps, current)
            for j in range(first, len(attacks)):
                if net.enabled(current, attacks[j]):
                    walk(net.fire(current, attacks[j]), j, (*steps, Step(attacks[j].id)))

        walk(marking, 0, ())
        if self.truncated:
            everything = e.seat(e.player).all_out_attack(marking)
            if everything is not None and marking_key(everything[1]) not in seen:
                out.append(everything)
        return out

    def _replies(self, root: dict[str, float], settled: bool) -> list[Line]:
        """On the opponent's turn: the pass, and each move of mine the net allows here."""
        e = self.e
        lines = [Line((), root, "pass", settled=settled)]
        seen = {marking_key(root)}
        mover = e.replies(e.player)
        choices = [t for t in mover.choices if t.kind in ANSWERS and t.id not in e.net.aimless]
        for move, child in mover.moves(root, choices=choices, forced=False):
            if e.net.waiting(child):
                child = e.net.resolve_held(child)
            key = marking_key(child)
            if key in seen:
                continue
            if len(lines) >= self.max_lines:
                self.truncated = True
                self._limits.add("lines")
                break
            seen.add(key)
            lines.append(Line(move, child, e.label(move) or "pass", settled=settled, plays=1,
                              spent=self._spent(root, move, child)))
        return lines

    # -- the answers a side may make

    def _answers(self, side: str, root: Mapping[str, float], holdings: Holdings | None,
                 windows: tuple[str, ...]) -> list[_Group]:
        """`side`'s answers, one per card (or per ability's source): a card the marking shows in
        its hand, a move from elsewhere (an ability of a permanent), or a card the opponent may
        hold (`holdings`). In the other player's turn only the moves that do not need the
        sorcery window (read from their arcs)."""
        groups: list[_Group] = []
        for source in self._sources(side):
            holds, hidden = 1.0, None
            if source.hand is not None and root.get(source.hand, 0.0) < 1:  # not shown in hand: a card it may hold
                if holdings is None or side != self.e.opponent:
                    continue
                holds, hidden = holdings.p_holds(source.label), source.hand
                if holds <= 0:
                    continue
            answers = []
            for window in windows:
                # a move of a permanent is weighed at the first window only
                ids = source.instant if window != MAIN else source.any if source.hand is not None else []
                if ids:
                    answers.append(Answer(side, window, tuple(ids), source.label, hidden))
            if answers:
                groups.append(_Group(source.label, holds, answers, source.hand))
        groups.sort(key=lambda g: (-g.holds, g.label))
        if len(groups) > self.max_answers:
            self.truncated = True
            self._limits.add("answers")
        return groups[:self.max_answers]

    def _sources(self, side: str) -> list[_Source]:
        """What `side` may answer with, whatever the position: the net's moves gone through once."""
        known = self._answer_sources.get(side)
        if known is not None:
            return known
        e = self.e
        sorcery = sorcery_window(side)
        found: dict[tuple[str, bool], _Source] = {}
        for t in e.replies(side).choices:
            if t.kind not in ANSWERS or t.id in e.net.aimless:
                continue
            hand = f"hand:{side}:{t.card}" if t.card else None
            from_hand = hand is not None and any(place == hand for place, _ in t.inputs)
            source = found.setdefault((str(t.card or t.id), from_hand),
                                      _Source(str(t.card or t.label or t.id), hand if from_hand else None))
            source.any.append(t.id)
            if not any(place == sorcery for place, _ in (*t.inputs, *t.reads)):
                source.instant.append(t.id)
        self._answer_sources[side] = list(found.values())
        return self._answer_sources[side]

    # -- probability x value

    def _read(self, line: Line, root: Mapping[str, float], script: tuple[Answer, ...], mine: list[_Group]) -> Reading:
        """The line under `script`, with my best known answer to their attack (or none)."""
        e = self.e
        root = root if line.start is None else line.start
        reading = e.read(line.position, root, script, settled=line.settled)
        for group in mine:
            if group.hand is not None and line.position.get(group.hand, 0.0) < 1:
                continue  # the line spent the card
            for answer in group.answers:
                tried = e.read(line.position, root, (*script, answer), settled=line.settled)
                if tried.used(answer) and tried.value > reading.value + EPS:
                    reading = tried
        line.bounded = line.bounded or reading.bounded
        if line.spent and e.potential is not None and abs(reading.value) <= OPEN + EPS:
            # (a game that is over is worth the same whatever was spent)
            reading = replace(reading, value=max(-1.0, reading.value - line.spent * e.potential.card_lost()))
        return reading

    def _read_alone(self, line: Line, root: Mapping[str, float], mine: list[_Group]) -> None:
        """The line with no intervention: an upper bound of its value."""
        base = self._read(line, root, (), mine)
        line.value = base.value
        line.taken = base.taken
        line.sure = False
        line.scenarios = [Scenario(1, None, 1.0, base.value, base, probability=1.0)]

    def _weigh(self, line: Line, root: Mapping[str, float], theirs: list[_Group], mine: list[_Group]) -> None:
        e = self.e
        base = line.base
        assert base is not None  # (`_read_alone` ran)
        scenarios = [Scenario(1, None, 1.0, base.value, base)]
        for group in theirs:
            worst: tuple[Reading, Answer] | None = None
            for answer in group.answers:
                if answer.window == ATTACK and not e.ways(answer, line.position):
                    continue  # not legal at that window, or its mana does not pay for it
                reading = self._read(line, root, (answer,), mine)
                if reading.used(answer) and (worst is None or reading.value < worst[0].value - EPS):
                    worst = (reading, answer)
            if worst is not None:
                scenarios.append(Scenario(2 if worst[1].window == ATTACK else 3, group.label, group.holds,
                                          worst[0].value, worst[0]))
        self.expected(line, scenarios)

    @staticmethod
    def expected(line: Line, scenarios: list[Scenario]) -> None:
        """The line's value over `scenarios`, the one with no intervention among them."""
        # worst for me first: each answer weighs P(they hold it and none of the worse ones); what
        # they surely have (no intervention among it) ends the sum
        left, total = 1.0, 0.0
        for scenario in sorted(scenarios, key=lambda s: s.value):
            scenario.probability = left * scenario.holds
            total += scenario.probability * scenario.value
            left *= 1.0 - scenario.holds
        line.value = total + 0.0
        line.sure = all(s.value > OPEN + EPS for s in scenarios)  # (won, this turn or later)
        line.weighed = True
        line.scenarios = sorted(scenarios, key=lambda s: s.order)

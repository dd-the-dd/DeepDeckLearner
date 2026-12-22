"""My candidate lines, each weighed over the opponent's scenarios: probability x win share.

Owns `ScenarioSearch`: at a position it lists my lines to a small horizon (the rest of my turn,
then the opponent's next combat), values each with `win_share.WinShare` under every scenario,
and returns the line with the best expected value (`Choice`), with what it weighed
(`Choice.explain`, a plain dict).

**Lines.** On my turn: up to `moves` plays (a cast, a land, an activation, each resolved), then,
when my declare-attackers step is still ahead, every attack declaration the net allows (so many
of each kind, at most `max_attacks`; holding back is one of them). On the opponent's turn: a
pass, or one of my moves the net allows there. Every move comes from the net's own generators
(`Mover.moves`): a line is a firing sequence, never a guess.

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

No card is named and no tactic is written here: which moves exist, when they are legal and what
they do are the net's.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .holdings import Holdings
from .petri import sorcery_window
from .search import Step, marking_key
from .win_share import ATTACK, ATTACKS, EPS, MAIN, MODEL, Answer, Reading, WinShare

PLAYS = frozenset({"cast", "land", "activate"})
"""My moves a line may start with (the Engine's priority actions)."""
ANSWERS = frozenset({"cast", "activate"})
"""Moves that may answer a line."""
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
class Choice:
    """The lines weighed at one position, the best one first in `best`."""

    player: str
    lines: list[Line]
    best: Line | None
    truncated: bool = False
    seconds: float = 0.0
    readings: int = 0

    def explain(self, top: int = 6) -> dict[str, Any]:
        """What was weighed, as a plain dict (JSON): the move, its expected value, its scenarios
        (probability, value, line), my best line and the opponent's best line with no
        intervention, and the other lines' values."""
        ranked = sorted(self.lines, key=lambda line: -line.value)
        out: dict[str, Any] = {
            "model": MODEL, "horizon": HORIZON, "truncated": self.truncated,
            "ms": round(1000 * self.seconds, 2), "readings": self.readings,
            "lines": [{"line": line.label, "value": round(line.value, 4), "sure": line.sure} for line in ranked[:top]],
        }
        best = self.best
        if best is not None:
            base = best.base
            events = base.events if base is not None else []
            out.update({
                "move": best.label, "value": round(best.value, 4), "sure": best.sure,
                "bounded": best.bounded, "scenarios": [s.to_dict() for s in best.scenarios],
                "myLine": [best.label, *(e.label for e in events if e.side == self.player)],
                "theirLine": [e.label for e in events if e.side != self.player],
            })
        return out


class ScenarioSearch:
    """My lines at a position, each weighed over the opponent's scenarios (`choose`)."""

    def __init__(self, evaluator: WinShare, *, moves: int = 2, max_lines: int = 64, max_attacks: int = 32,
                 max_answers: int = 6) -> None:
        self.e = evaluator
        self.moves = moves
        """Plays of mine a line may make before its attack."""
        self.max_lines = max_lines
        self.max_attacks = max_attacks
        """Attack declarations listed per position (holding back and attacking with everything
        always among them)."""
        self.max_answers = max_answers
        """Answers weighed per side, the likeliest first."""
        self.truncated = False

    def choose(self, marking: Mapping[str, float], holdings: Holdings | None = None, *, settled: bool = False,
               moves: int | None = None, replies: bool = True, max_seconds: float = 1.0) -> Choice:
        """The best line at `marking`. `holdings`: what the opponent may hold (None: its hand is
        in the marking). `settled`: a player has priority at `marking`, so what its step declares
        (attackers, blockers) is declared already; off: that declaration is still to make.
        `moves`: plays per line (None: `self.moves`). `replies`: on the opponent's turn, my
        moves there are lines too (off: the pass alone, as when I declare blocks)."""
        e = self.e
        started = time.perf_counter()
        before = e.readings
        e.deadline = started + max_seconds
        self.truncated = False
        try:
            root = e.net.settle(marking)
            theirs: list[_Group] = []
            mine: list[_Group] = []
            if e.where(root)[0] == e.player:
                lines = self._my_lines(root, settled, self.moves if moves is None else moves)
                theirs = self._answers(e.opponent, root, holdings, (ATTACK, MAIN))
                mine = self._answers(e.player, root, None, (ATTACK,))
            else:
                lines = self._replies(root, settled) if replies else [Line((), root, "pass", settled=settled)]
            valued: list[Line] = []
            for line in lines:
                if valued and e.late():
                    self.truncated = True
                    break
                self._weigh(line, root, theirs, mine)
                valued.append(line)
        finally:
            e.deadline = None
        best = max(valued, key=lambda line: round(line.value, 9)) if valued else None  # the first among equals
        return Choice(e.player, valued, best, self.truncated or any(line.bounded for line in valued),
                      time.perf_counter() - started, e.readings - before)

    # -- my lines

    def _my_lines(self, root: dict[str, float], settled: bool, moves: int) -> list[Line]:
        e = self.e
        net = e.net
        mover = e.s.all_my_moves
        positions: list[tuple[tuple[Step, ...], dict[str, float]]] = [((), root)]
        seen = {marking_key(root)}
        frontier = positions[:]
        for _ in range(moves):
            reached: list[tuple[tuple[Step, ...], dict[str, float]]] = []
            for steps, marking in frontier:
                if e.result(marking, e.player) is not None:
                    continue
                for move, child in mover.moves(marking, greedy_only=True):
                    if net.transitions[move[-1].transition].kind not in PLAYS:
                        continue
                    if net.waiting(child):
                        child = net.resolve_held(child)  # the opponent passes: it resolves
                    key = marking_key(child)
                    if key not in seen:
                        seen.add(key)
                        reached.append(((*steps, *move), child))
            positions += reached
            frontier = reached
        lines: list[Line] = []
        for steps, marking in positions:
            if len(lines) >= self.max_lines:
                self.truncated = True
                break
            owner, index = e.where(marking)
            passes: list[Step] = []
            current = marking
            while owner == e.player and index < ATTACKS and e.result(current, e.player) is None:
                stepped = e.advance(current)
                if stepped is None:
                    break
                passes.append(stepped[0])
                current = stepped[1]
                owner, index = e.where(current)
            if owner == e.player and index == ATTACKS and (passes or not settled):
                for attack, declared in self._attacks(current):
                    whole = (*steps, *passes, *attack)
                    lines.append(Line(whole, declared, e.label(whole) or "no attack"))
                continue
            if owner == e.player and index == ATTACKS:
                # the attack is declared already: the line goes on from it
                passing = net.transitions.get(f"pass:{e.player}:declareAttackers")
                if passing is not None and net.enabled(current, passing):
                    passes.append(Step(passing.id))
                    current = net.settle(net.fire(current, passing))
            whole = (*steps, *passes)
            lines.append(Line(whole, current, e.label(whole) or "pass", settled=settled and not passes))
        return lines

    def _attacks(self, marking: dict[str, float]) -> list[tuple[tuple[Step, ...], dict[str, float]]]:
        """Every attack declaration the net allows at my declare-attackers step, each followed by
        the pass that ends the declaration: (the steps, the position after the pass). So many of
        each kind (two creatures of a kind are one place), in the transitions' order; holding
        back first."""
        e = self.e
        net = e.net
        passing = net.transitions.get(f"pass:{e.player}:declareAttackers")
        attacks = sorted((t for t in net.transitions.values() if t.kind == "attack" and t.side == e.player),
                         key=lambda t: t.id)
        out: list[tuple[tuple[Step, ...], dict[str, float]]] = []
        seen: set[Any] = set()

        def offer(steps: tuple[Step, ...], current: Mapping[str, float]) -> None:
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
        mover = e.seat(e.opponent)._reply_mover()  # every move of mine
        choices = [t for t in mover.choices if t.kind in ANSWERS]
        for move, child in mover.moves(root, choices=choices, forced=False):
            if e.net.waiting(child):
                child = e.net.resolve_held(child)
            key = marking_key(child)
            if key in seen:
                continue
            if len(lines) >= self.max_lines:
                self.truncated = True
                break
            seen.add(key)
            lines.append(Line(move, child, e.label(move) or "pass", settled=settled))
        return lines

    # -- the answers a side may make

    def _answers(self, side: str, root: Mapping[str, float], holdings: Holdings | None,
                 windows: tuple[str, ...]) -> list[_Group]:
        """`side`'s answers, one per card (or per ability's source): a card the marking shows in
        its hand, a move from elsewhere (an ability of a permanent), or a card the opponent may
        hold (`holdings`). In the other player's turn only the moves that do not need the
        sorcery window (read from their arcs)."""
        e = self.e
        mover = e.seat(e.other(side))._reply_mover()
        sorcery = sorcery_window(side)
        found: dict[tuple[str, bool], dict[str, Any]] = {}
        for t in mover.choices:
            if t.kind not in ANSWERS:
                continue
            hand = f"hand:{side}:{t.card}" if t.card else None
            from_hand = hand is not None and any(place == hand for place, _ in t.inputs)
            holds, hidden = 1.0, None
            if from_hand and root.get(str(hand), 0.0) < 1:  # not shown in hand: a card it may hold
                if holdings is None or side != e.opponent:
                    continue
                holds, hidden = holdings.p_holds(str(t.card)), hand
                if holds <= 0:
                    continue
            entry = found.setdefault((str(t.card or t.id), from_hand), {
                "label": str(t.card or t.label or t.id), "holds": holds, "hidden": hidden,
                "hand": hand if from_hand else None, "any": [], "instant": []})
            entry["any"].append(t.id)
            if not any(place == sorcery for place, _ in (*t.inputs, *t.reads)):
                entry["instant"].append(t.id)
        groups: list[_Group] = []
        for (_, from_hand), entry in found.items():
            answers = []
            for window in windows:
                # a move of a permanent is weighed at the first window only
                ids = entry["instant"] if window == ATTACK else entry["any"] if from_hand else []
                if ids:
                    answers.append(Answer(side, window, tuple(ids), entry["label"], entry["hidden"]))
            if answers:
                groups.append(_Group(entry["label"], entry["holds"], answers, entry["hand"]))
        groups.sort(key=lambda g: (-g.holds, g.label))
        if len(groups) > self.max_answers:
            self.truncated = True
        return groups[:self.max_answers]

    # -- probability x value

    def _weigh(self, line: Line, root: Mapping[str, float], theirs: list[_Group], mine: list[_Group]) -> None:
        e = self.e
        bounded = False

        def read(script: tuple[Answer, ...]) -> Reading:
            """The line under `script`, with my best known answer to their attack (or none)."""
            nonlocal bounded
            reading = e.read(line.position, root, script, settled=line.settled)
            for group in mine:
                if group.hand is not None and line.position.get(group.hand, 0.0) < 1:
                    continue  # the line spent the card
                for answer in group.answers:
                    tried = e.read(line.position, root, (*script, answer), settled=line.settled)
                    if tried.used(answer) and tried.value > reading.value + EPS:
                        reading = tried
            bounded = bounded or reading.bounded
            return reading

        base = read(())
        scenarios = [Scenario(1, None, 1.0, base.value, base)]
        for group in theirs:
            worst: tuple[Reading, Answer] | None = None
            for answer in group.answers:
                if answer.window == ATTACK and not e.ways(answer, line.position):
                    continue  # not legal at that window, or its mana does not pay for it
                reading = read((answer,))
                if reading.used(answer) and (worst is None or reading.value < worst[0].value - EPS):
                    worst = (reading, answer)
            if worst is not None:
                scenarios.append(Scenario(2 if worst[1].window == ATTACK else 3, group.label, group.holds,
                                          worst[0].value, worst[0]))
        # worst for me first: each answer weighs P(they hold it and none of the worse ones); what
        # they surely have (no intervention among it) ends the sum
        left, total = 1.0, 0.0
        for scenario in sorted(scenarios, key=lambda s: s.value):
            scenario.probability = left * scenario.holds
            total += scenario.probability * scenario.value
            left *= 1.0 - scenario.holds
        line.value = total + 0.0
        line.sure = all(s.value >= 1.0 - EPS for s in scenarios)
        line.bounded = bounded
        line.scenarios = sorted(scenarios, key=lambda s: s.order)

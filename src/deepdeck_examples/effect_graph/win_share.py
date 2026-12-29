"""The win share of a position: one signed scale for every line (`win-share-v1`).

Owns `WinShare`, an `Evaluator` (`components.EVALUATORS["win-share-v1"]`), and the reading of a
position it is made of (`WinShare.read`).

**The scale.** A player's *share of the win* is how far it has pushed the other player toward a
loss, from 0 to 1: 10 damage on 20 life is 0.5, 12 damage on 10 life is 1 (capped). The value of
a position is my share less the opponent's, in [-1, +1]. A game that is over is worth exactly +1
(I won) or -1 (I lost), whatever was dealt before: the side that dies first has lost.

**The routes come from the net.** Nothing here names life, poison or the library. Each loss of
a player is a `lose` transition of the net with a threshold guard (`place >= bound`): the life
lost against the starting life and the life gained, the poison counters against ten, the cards
out of the library against its size. The share taken on a route is the part of the gap to that
threshold that was closed since the root position; a player's share is its best route. A card drawn
on the way (a turn's own, or one a spell of the line asked for) is no damage and counts in no
share (`rebased`), as long as the library outlasts the turns ahead (`_outlasts`).

**Combat is read in two steps**, each played out on the net with the proof search's own
building blocks (`block_order.py`, `block_answers.py`: `all_out_attack`, the block declarations,
and `_combat_outcome`'s walk to the end of combat, here `fight`):

1. the active player's attack against the defender's best block;
2. the defender's swing back on its own turn, with everything it can attack with, against the
   blockers the first player kept untapped and alive (the net untaps, wears damage off and keeps
   a vigilant attacker untapped: none of that is written here).

A block is "best" by this same value, read at the end of the second combat: the defender of
each combat takes the declaration that leaves the attacker the least. Among equal values it
keeps the most material (`BlockOrder.block_value`). Where the declarations are too many to play
out (`block_sets`), the best-first order of `block_order.py` gives the first ones and the
reading says it is `bounded`: the cheap order chooses which declarations are played out, the
net still gives each one's result.

On its own (`value`, `win_probability`) the evaluator lets the active player choose between
holding back and attacking with everything. An agent that wants every attack declaration valued
declares it on the net first and reads the position after it (`scenarios.py`).

**Only stable positions are valued.** The end of a line is the end of the second player's turn,
after its cleanup: the stack is empty, combat is over, the mana pools have emptied and what lasts
"until end of turn" has ended (`stable`, the net's own passes). So mana made and not used is worth
nothing, mana kept open is worth the answer it pays for, and both are read on the same scale.

**What is still coming** (`potential`, off unless given; `deck_lines.Potential`): each side's share
is `1 - (1 - dealt) x (1 - coming)`, the damage dealt and what its permanents and lines will still
do as independent ways to win. A permanent is then worth what the deck's plan loses with it, and
damage is worth little to a deck that wins sooner another way.

**Answers.** `read` takes a script of `Answer`s: a move one side makes at one window of the
line (the defender once attackers are declared, a player in its own main phase before it
attacks), a card it is known to hold or one it may hold (`Answer.hidden`). The net says whether
the move is legal there (timing, mana, targets); when it is not, nothing happens. Among the
ways to make it (targets, modes), the side takes the one that is best for it.

The value is antisymmetric between the two seats by construction: both combats are read through
the same code, from the attacker's side, and negated for the other player.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .deck_lines import TURNS, Potential
from .landmarks import Landmarks
from .mover import Mover
from .petri import STEPS, Expr, Transition, phase_place, sorcery_window
from .petri_kinds import power_of, toughness_left
from .proof_search import AndOrSearch
from .proof_tree import Node
from .search import Step, marking_key

MODEL = "win-share-v1"
ATTACKS = STEPS.index("declareAttackers")
DRAWS = STEPS.index("draw")
BLOCK_SETS = 256
"""Block declarations played out per combat; past it, the first ones of the best-first order."""
VARIANTS = 6
"""Ways to make one answer (targets, modes, payments) played out at its window."""
WALK = 3 * len(STEPS)
"""Passes from a position to the next declare-attackers step, at most."""
EPS = 1e-9
LATER = 0.001
"""What a win loses for each turn it takes, and a loss each turn it is put off: of two wins as likely, the first
is taken (a win always due next turn is never made), and of two losses the last."""
OPEN = 1.0 - 10 * LATER
"""The most a game that goes on is worth: less than one won in the turns read ahead."""
ATTACK, MAIN, BLOCKED = "attack", "main", "blocked"
"""An answer's window: once the other player has declared its attackers, before blocks; in the
player's own main phase, before its attack; or in its own combat, once the blocks are declared."""


NATURAL = 2
"""At this many block declarations or fewer, the search's natural ones are played out (every blocker
on the biggest attacker it can stop, with and without chump blocks): ordering them all costs more
than playing a few."""
NO_LANDMARKS = Landmarks()
MEMO = 20_000
"""Positions kept per table (`WinShare._turns`, `_steps`, `_leaves`); a full table is cleared."""


class OutOfTime(Exception):
    """The deadline passed while a position was being read: the reading is dropped, never cut short
    (a half-read line would look worse, or better, than it is)."""


@dataclass(frozen=True)
class Answer:
    """A move `side` makes at `window` of a line: any of `transitions` (the ways to make it:
    targets, modes), whichever is best for `side`. `hidden`: the hand place of a card it may
    hold, given one token for the try."""

    side: str
    window: str
    transitions: tuple[str, ...]
    label: str = ""
    hidden: str | None = None


@dataclass(frozen=True)
class Event:
    """One thing that happens on a line: `what` is "attack", "block" or "answer"."""

    side: str
    what: str
    label: str
    steps: tuple[Step, ...] = ()
    answer: Answer | None = None

    def to_dict(self) -> dict[str, str]:
        return {"side": self.side, "what": self.what, "move": self.label}


@dataclass
class Reading:
    """A position read to the end of the second combat: `value` for the reader's player, the
    principal line (`events`), and whether a cap or the clock cut something (`bounded`)."""

    value: float
    events: list[Event] = field(default_factory=list)
    bounded: bool = False
    taken: float = 0.0
    """The share of the win the reader's player took on the line, what is still coming left out."""

    def used(self, answer: Answer) -> bool:
        return any(e.answer == answer for e in self.events)

    def line(self) -> list[dict[str, str]]:
        return [e.to_dict() for e in self.events]


_Out = tuple[float, tuple[Event, ...], bool, float]
"""(the value for the attacker of the combat being read, the line, bounded, the share the reader's
player took)."""


def put_off(value: float, turns: int = 1) -> float:
    """The value of a line whose rest is read `turns` later: a game over by then is worth that much less (`LATER`)."""
    return value * (1.0 - LATER * turns) if abs(value) > OPEN + EPS else value


class WinShare:
    """`Evaluator` `win-share-v1`: my share of the win less the opponent's, in [-1, +1]
    (`value`), or as P(win) in [0, 1] (`win_probability`: 0.5 is an even position)."""

    divides = False
    """Whether every division of a blocked attacker's damage is read (`_divisions`): Playbook v5. Off, the first
    blocker takes it all."""

    def __init__(self, search: AndOrSearch, potential: Potential | None = None) -> None:
        self.s = search
        self.potential = potential
        """What each side still has coming, added to the damage dealt (None: the damage alone)."""
        self.net = search.net
        self.player = search.player
        self.opponent = search.opponent
        self._seats: dict[str, AndOrSearch] = {search.player: search}
        self.routes: dict[str, list[tuple[str, Expr]]] = {
            q: [(g.place, g.rhs) for t in self.net.transitions.values() if t.kind == "lose" and t.side == q
                for g in t.guards if g.op == ">="]
            for q in self.net.players}
        """Each player's loss thresholds, read from the net's `lose` transitions: (the place
        that grows, the bound it must reach)."""
        self._drawn: dict[str, frozenset[str]] = {
            q: frozenset(p for t in self.net.transitions.values() if t.kind == "draw" and t.side == q
                         for p, _ in t.outputs)
            for q in self.net.players}
        """The places a draw of each player fills."""
        self._turn_steps = [t for kind in ("look", "draw", "pass") for t in self.net.transitions.values()
                            if t.kind == kind and not t.urgent and (kind != "look" or t.provenance.get("keeps"))]
        """What a turn does when nobody acts, a draw before a pass (`advance`)."""
        self._shares: dict[str, dict[str, list[Transition]]] = {q: {} for q in self.net.players}
        """The lethal damage each attacker kind may assign to one of its blockers, by its side and kind."""
        for t in self.net.transitions.values():
            if t.kind == "assign" and t.provenance.get("lethal") and t.side is not None:
                self._shares[t.side].setdefault(str(t.provenance["attacker"]), []).append(t)
        self._legends = [t for t in self.net.transitions.values() if t.provenance.get("legend") and not t.urgent]
        """The choices of the copy of a legendary permanent to keep (`legend_kept`)."""
        self._in_step: dict[str | None, list[Transition]] = {}
        for t in self._turn_steps:
            step = next((p for p, w in [*t.inputs, *t.reads] if p.startswith("phase:") and (w.constant() or 0) > 0), None)
            self._in_step.setdefault(step, []).append(t)
        """The same, by the step each needs (None: any)."""
        self._order = {t.id: i for i, t in enumerate(self._turn_steps)}
        self.block_sets = BLOCK_SETS
        """Block declarations played out per combat; past it the best-first order's first ones are, and
        the reading says `bounded` (`ScenarioSearch.choose` widens it as time allows)."""
        self.deadline: float | None = None
        """`time.perf_counter()` after which a reading stops (`OutOfTime`)."""
        self.halted: Callable[[], bool] | None = None
        """Says that whoever reads must stop, before the deadline too (a reading made beside the
        decisions, `net_ahead.Ahead.think`)."""
        self.readings = 0
        """Positions read (`read`) since the evaluator was built."""
        self.hits = 0
        """Turns found in the table instead of played out."""
        self._turns: dict[Any, _Out] = {}
        """The search tree, kept from one line, scenario and decision to the next: the value of a turn
        by its position, the root the shares count from and the answers left to make."""
        self._steps: dict[Any, tuple[Step, dict[str, float]] | None] = {}
        self._leaves: dict[Any, tuple[float, float]] = {}

    # -- the two seats

    def seat(self, player: str) -> AndOrSearch:
        """The search's layers from `player`'s side (its attack, the other side's blocks). The
        opponent's is built once, on the same net and the same two relaxations."""
        found = self._seats.get(player)
        if found is None:
            found = self._seats[player] = AndOrSearch(self.net, player, relaxation=self.s.them,
                                                      opponent_relaxation=self.s.me, classes=self.s.classes)
        return found

    def replies(self, side: str) -> Mover:
        """Every move `side` may make in the other player's turn, or as an answer in its own. It looks at
        the clock as it goes (`check`)."""
        mover = self.seat(self.other(side))._reply_mover()
        mover.tick = self.check
        return mover

    def other(self, player: str) -> str:
        return self.opponent if player == self.player else self.player

    # -- the scale

    def taken(self, root: Mapping[str, float], marking: Mapping[str, float], loser: str) -> float:
        """The share of the win taken from `loser` between `root` and `marking`, in [0, 1]: on its
        best route, the part of the gap to the loss threshold that was closed."""
        if marking.get(f"Lost:{loser}", 0.0) >= 1:
            return 1.0
        best = 0.0
        for place, bound in self.routes[loser]:
            gap = bound.value(root) - root.get(place, 0.0)
            if gap <= 0:
                continue
            left = bound.value(marking) - marking.get(place, 0.0)
            best = max(best, min(1.0, (gap - left) / gap))
        return best

    def result(self, marking: Mapping[str, float], player: str) -> float | None:
        """+1 when `player` has won, -1 when it has lost, 0 when both have; None while the game
        goes on."""
        def lost(q: str) -> bool:
            return marking.get(f"Lost:{q}", 0.0) >= 1 or any(
                marking.get(f"Victory:{o}", 0.0) >= 1 for o in self.net.players if o != q)

        mine, theirs = lost(player), lost(self.other(player))
        if mine or theirs:
            return 0.0 if mine and theirs else -1.0 if mine else 1.0
        return None

    def signed(self, root: Mapping[str, float], marking: Mapping[str, float], player: str) -> float:
        """`player`'s share since `root` less the other's; a game that is over is +1 or -1."""
        over = self.result(marking, player)
        if over is not None:
            return over
        ahead = self.side_share(root, marking, player) - self.side_share(root, marking, self.other(player))
        return max(-OPEN, min(OPEN, ahead))

    def legend_kept(self, root: Mapping[str, float], marking: Mapping[str, float]) -> Mapping[str, float]:
        """`marking` once each player who controls two copies of a legendary permanent that are not alike keeps the one
        worth the most to them (`petri_build_legends`): a position where that choice waits holds one copy too many."""
        for player in self.net.players:
            while marking.get(f"owed:legend:{player}", 0.0) >= 1:
                left = [(self.signed(root, after, player), t.id, after) for t in self._legends if t.side == player and
                        self.net.enabled(marking, t) for after in [self.net.settle(self.net.fire(marking, t))]]
                if not left:
                    break
                marking = max(left, key=lambda x: x[:2])[2]
        return marking

    def side_share(self, root: Mapping[str, float], marking: Mapping[str, float], player: str) -> float:
        """`player`'s share of the win at a stable position: what it took since `root`, and what it
        still has coming (`potential`), as independent ways to win."""
        dealt = self.taken(root, marking, self.other(player))
        if self.potential is None:
            return dealt
        return 1.0 - (1.0 - dealt) * (1.0 - self.potential.share(marking, root, player))

    def standing(self, root: Mapping[str, float], player: str | None = None) -> float:
        """The value of `root` itself, nothing dealt yet: a line's gain is its value less this."""
        return self.signed(root, root, player or self.player)

    def stable(self, marking: Mapping[str, float], root: Mapping[str, float]) -> tuple[
            dict[str, float], Mapping[str, float]]:
        """(the position once the turn of `marking` is over, its cleanup made, nobody acting; the
        root its shares count from)."""
        current = dict(self.legend_kept(root, marking))
        turn = self.where(current)[0]
        for _ in range(WALK):
            if self.result(current, self.player) is not None or self.where(current)[0] != turn:
                break
            stepped = self.advance(current)
            if stepped is None:
                break
            root = self.rebased(root, current, stepped)
            current = stepped[1]
        return current, root

    def _leaf(self, root: Mapping[str, float], marking: Mapping[str, float], player: str,
              events: tuple[Event, ...] = (), bounded: bool = False) -> _Out:
        """The end of a line: its value for `player`, read at the stable position after it."""
        key = (marking_key(marking), self._root_key(root))
        found = self._leaves.get(key)
        if found is None:
            end, start = self.stable(marking, root)
            if len(self._leaves) >= MEMO:
                self._leaves.clear()
            found = self._leaves[key] = (self.signed(start, end, self.player), self.taken(start, end, self.opponent))
        value, taken = found
        return value if player == self.player else -value, events, bounded, taken

    def _over(self, root: Mapping[str, float], marking: Mapping[str, float], player: str) -> _Out | None:
        """The end of a line where the game is over; None while it goes on."""
        value = self.result(marking, player)
        return None if value is None else (value, (), False, self.taken(root, marking, self.opponent))

    def _root_key(self, root: Mapping[str, float]) -> tuple[float, ...]:
        """What a value reads of the root: each player's loss thresholds and how far it is from them."""
        return tuple(x for q in self.net.players for place, bound in self.routes[q]
                     for x in (bound.value(root), root.get(place, 0.0), root.get(f"lib:{q}", 0.0)))

    # -- the evaluator

    def value(self, marking: Mapping[str, float], root: Mapping[str, float] | None = None) -> float:
        return self.read(marking, root).value

    def win_probability(self, marking: Mapping[str, float], root: Mapping[str, float]) -> float:
        return (1.0 + self.value(marking, root)) / 2.0

    def read(self, marking: Mapping[str, float], root: Mapping[str, float] | None = None,
             script: Sequence[Answer] = (), *, settled: bool = False) -> Reading:
        """`marking` read through the two combats ahead (the active player's, then the other's),
        shares counted from `root` (None: from `marking`), with the `script`'s answers made at
        their windows. `settled`: what the step of `marking` declares is declared already (a
        player has priority in it): no attacker and no blocker is added there."""
        self.readings += 1
        current = self.net.settle(marking)
        current = dict(self.legend_kept(current if root is None else root, current))
        start = current if root is None else root
        over = self.result(current, self.player)
        if over is not None:
            return Reading(over, taken=self.taken(start, current, self.opponent))
        attacker = self.where(current)[0] or self.player
        value, events, bounded, taken = self._turn(attacker, current, start, 2, tuple(script), settled)
        return Reading((value if attacker == self.player else -value) + 0.0, list(events), bounded, taken)

    # -- the walk through a turn

    def where(self, marking: Mapping[str, float]) -> tuple[str | None, int]:
        """(the active player, the index of its step in `STEPS`); (None, -1) with no phase token."""
        for player in self.net.players:
            for index, step in enumerate(STEPS):
                if marking.get(phase_place(player, step), 0.0) >= 1:
                    return player, index
        return None, -1

    def advance(self, marking: Mapping[str, float]) -> tuple[Step, dict[str, float]] | None:
        """One step of a turn nobody acts in: a draw that waits is made, else the pass. None when
        the net offers neither."""
        self.check()
        key = marking_key(marking)
        if key in self._steps:
            return self._steps[key]
        here = [t for p, v in marking.items() if v > 0 and p in self._in_step for t in self._in_step[p]]
        step = next((t for t in sorted([*self._in_step.get(None, ()), *here], key=lambda t: self._order[t.id])
                     if self.net.enabled(marking, t)), None)
        found = None if step is None else \
            (Step(step.id), self._unnamed(marking, step, self.net.settle(self.net.fire(marking, step))))
        if len(self._steps) >= MEMO:
            self._steps.clear()
        self._steps[key] = found
        return found

    @staticmethod
    def _unnamed(before: Mapping[str, float], step: Transition, after: dict[str, float]) -> dict[str, float]:
        """`after`, a card drawn by name put back among the unseen ones: which one it is, nobody
        knows yet. The hand and the library keep their counts."""
        if step.kind != "draw" or step.card is None:
            return after
        out = dict(after)
        hand, library = f"hand:{step.side}:{step.card}", f"lib:{step.side}:{step.card}"
        if out.get(hand, 0.0) > before.get(hand, 0.0):
            out[hand] -= 1
            if before.get(library, 0.0) > out.get(library, 0.0):
                out[library] = out.get(library, 0.0) + 1
        elif step.provenance.get("exiles"):
            # exiled to be played from there: one more card to play, for as long, which one is not known either
            for zone in ("playable", "playableNext"):
                place = f"{zone}:{step.side}:{step.card}"
                if out.get(place, 0.0) > before.get(place, 0.0):
                    out[place] -= 1
                    out[f"{zone}:{step.side}"] = out.get(f"{zone}:{step.side}", 0.0) + 1
            out[library] = out.get(library, 0.0) + 1
        return {place: count for place, count in out.items() if count != 0.0}

    def fight(self, attacker: str, marking: dict[str, float], root: Mapping[str, float]) -> tuple[
            dict[str, float], Mapping[str, float]]:
        """From a block declaration, nobody acts until combat is over (the pass out of the
        end-of-combat step), the turn is, or the game is. An attacker blocked by several creatures
        divides its damage the way that leaves its side the best position (`_divisions`).
        Gives the position then, and the root its shares count from (`rebased`)."""
        for kind in self._shares[attacker] if self.divides else ():
            ways = self._divisions(attacker, kind, marking)
            if len(ways) == 1:
                marking = ways[0]
            elif ways:
                ends = [(self._fought(attacker, way, root), way) for way in ways]
                marking = max(ends, key=lambda x: self.signed(x[0][1], x[0][0], attacker))[1]
        return self._fought(attacker, marking, root)

    def _divisions(self, attacker: str, kind: str, marking: Mapping[str, float]) -> list[dict[str, float]]:
        """The positions after each division of the damage of `attacker`'s `kind` among the creatures that block it
        (CR 510.1c), those that would kill one more left out: what matters is who dies, and damage short of that
        kills nobody. Empty when one creature blocks it, or when it kills none of them. Several attackers of a kind
        share their damage (`petri_combat._add_helper`); the kinds divide theirs one after the other."""
        net = self.net
        if marking.get(f"helped:{attacker}:{kind}", 0.0) < 1 or marking.get(f"split:{attacker}:{kind}", 0.0) > 0:
            return []
        shares = [t for t in self._shares[attacker][kind] if net.enabled(marking, t)]
        info, q = net.kinds[(attacker, kind)], self.other(attacker)
        power = power_of(attacker, kind, info).value(marking) * max(1.0, marking.get(f"blockedKind:{attacker}:{kind}", 1.0))

        def lethal(t: Transition) -> float:
            blocker = str(t.provenance["blocker"])
            left = 1.0 if "deathtouch" in info["keywords"] else toughness_left(q, blocker, net.kinds[(q, blocker)]).value(marking)
            return max(1.0, left)

        needs = [lethal(t) for t in shares]
        out: list[dict[str, float]] = []

        def give(current: dict[str, float], first: int, left: float) -> None:
            self.check()
            for i in range(first, len(shares)):
                if needs[i] <= left and net.enabled(current, shares[i]):
                    give(net.fire(current, shares[i]), i, left - needs[i])
            if current is not marking and not any(
                    need <= left and net.enabled(current, t) for t, need in zip(shares, needs, strict=True)):
                out.append(net.settle(current))

        give(dict(marking) if not isinstance(marking, dict) else marking, 0, power)
        return out

    def _fought(self, attacker: str, marking: dict[str, float], root: Mapping[str, float]) -> tuple[
            dict[str, float], Mapping[str, float]]:
        """`fight` once the damage is divided: the walk of `BlockOrder._combat_outcome`, without its check that the
        opponent could only pass."""
        end = phase_place(attacker, "endCombat")
        current = marking
        for _ in range(len(STEPS)):
            if self.result(current, attacker) is not None or self.where(current)[0] != attacker:
                break
            ending = current.get(end, 0.0) >= 1
            stepped = self.advance(current)
            if stepped is None:
                break
            root = self.rebased(root, current, stepped)
            current = stepped[1]
            if ending:
                break
        return current, root

    def rebased(self, root: Mapping[str, float], before: Mapping[str, float],
                stepped: tuple[Step, dict[str, float]]) -> Mapping[str, float]:
        """`root` after a step of `advance`: a card drawn is no damage, so what the draw itself adds
        to the drawer's loss thresholds (a card out of its library) is added to the root too, and
        counts in no one's share. What it sets off (life lost to a trigger) does count, and so does
        a draw an effect asked for once the library no longer outlasts the turns ahead (`_outlasts`);
        the turn's own draw comes whatever the line does."""
        t = self.net.transitions[stepped[0].transition]
        if t.kind != "draw" or t.side is None:
            return root
        own = self.where(before) == (t.side, DRAWS)
        moved = dict(root)
        for place, bound in self.routes.get(t.side, ()):
            grown = stepped[1].get(place, 0.0) - before.get(place, 0.0)
            if grown > 0 and place in self._drawn[t.side] and (own or self._outlasts(stepped[1], place, bound)):
                moved[place] = moved.get(place, 0.0) + grown
        return moved

    @staticmethod
    def _outlasts(marking: Mapping[str, float], place: str, bound: Expr) -> bool:
        """Whether a library (`place` counts the cards out of it, `bound` its size) still has a card for
        each of the turns ahead the lines are read over (`deck_lines.TURNS`). One that has not is a
        real way to lose: drawing from it is progress toward that loss."""
        return bound.value(marking) - marking.get(place, 0.0) >= TURNS

    def invested(self, start: Mapping[str, float], before: Mapping[str, float],
                 after: Mapping[str, float]) -> Mapping[str, float]:
        """`start` (the position shares count from) after my own plays led from `before` to `after`: the
        life I paid and the cards I drew are my doing, no progress of the other side's, so they are in
        its share of the win only through what is left to take (`rebased` does the same for the draws
        still to be made). Cards drawn from a library that runs out (`_outlasts`) count, and a play
        that costs me the game still loses it (`result`)."""
        moved = dict(start)
        for place, bound in self.routes.get(self.player, ()):
            # (never past where I stand: `start` may be the origin of a plan that had it paid already)
            held = min(start.get(place, 0.0), before.get(place, 0.0))
            forgiven = place not in self._drawn[self.player] or self._outlasts(after, place, bound)
            moved[place] = held + (max(0.0, after.get(place, 0.0) - before.get(place, 0.0)) if forgiven else 0.0)
        return moved

    def label(self, steps: Sequence[Step]) -> str:
        """The steps in words, passes left out."""
        return self.s._label([s for s in steps if self.net.transitions[s.transition].kind != "pass"])

    def late(self) -> bool:
        return self.deadline is not None and (time.perf_counter() >= self.deadline
                                              or self.halted is not None and self.halted())

    def warm(self) -> None:
        """Build now what the first reading would: the opponent's seat and both sides' reply movers."""
        for player in (self.player, self.opponent):
            self.replies(player)

    def check(self) -> None:
        if self.late():
            raise OutOfTime

    def _turn(self, attacker: str, marking: dict[str, float], root: Mapping[str, float], depth: int,
              script: tuple[Answer, ...], settled: bool = False) -> _Out:
        """`_played`, once per position, root and answers that can still be made."""
        if depth == 1:  # the last turn: only its own two windows are left
            script = tuple(a for a in script if (a.window != ATTACK) == (a.side == attacker))
        key = (attacker, marking_key(marking), self._root_key(root), depth, script, settled)
        # what no cap cut is the value at any width
        out = self._turns.get((key, None)) or self._turns.get((key, self.block_sets))
        if out is None:
            out = self._played(attacker, marking, root, depth, script, settled)
            if len(self._turns) >= MEMO:
                self._turns.clear()
            self._turns[key, self.block_sets if out[2] else None] = out
        else:
            self.hits += 1
        return out

    def _played(self, attacker: str, marking: dict[str, float], root: Mapping[str, float], depth: int,
              script: tuple[Answer, ...], settled: bool = False) -> _Out:
        """`attacker`'s combat from `marking` (in its turn, or before it), then at `depth` 2 the
        other player's: the value for `attacker` at the end. `settled`: see `read` (it holds
        only while the walk has not left the step of `marking`)."""
        seat = self.seat(attacker)
        current = marking
        for _ in range(WALK):
            if self.result(current, attacker) is not None:
                break
            owner, index = self.where(current)
            if owner is None or (owner == attacker and index >= ATTACKS):
                break
            if owner == attacker and current.get(sorcery_window(attacker), 0.0) >= 1:
                answer = next((a for a in script if a.side == attacker and a.window == MAIN), None)
                if answer is not None:
                    rest = tuple(a for a in script if a is not answer)
                    return self._answered(answer, current, True, self._resumed(attacker, root, depth, rest))
            stepped = self.advance(current)
            if stepped is None:
                break
            root = self.rebased(root, current, stepped)
            current = stepped[1]
            settled = False
        over = self._over(root, current, attacker)
        if over is not None:
            return over
        owner, index = self.where(current)
        if owner != attacker:
            return self._leaf(root, current, attacker, bounded=True)  # the walk did not get there
        options: list[tuple[tuple[Step, ...], dict[str, float]]] = []
        if index == ATTACKS:
            passing = self.net.transitions.get(f"pass:{attacker}:declareAttackers")
            if passing is not None and self.net.enabled(current, passing):
                options.append(((), self.net.settle(self.net.fire(current, passing))))
            everything = None if settled else seat.all_out_attack(current)
            if everything is not None and all(marking_key(everything[1]) != marking_key(m) for _, m in options):
                options.append(everything)
        if not options:
            options = [((), current)]
        best: _Out | None = None
        for steps, declared in options:
            value, events, bounded, taken = self._declared(attacker, declared, root, depth, script,
                                                           settled and index > ATTACKS)
            if index == ATTACKS:
                events = (Event(attacker, "attack", self.label(steps) or "no attack", steps), *events)
            if best is None or value > best[0] + EPS:  # among equals, the first: holding back
                best = (value, events, bounded, taken)
        assert best is not None
        return best

    def _resumed(self, attacker: str, root: Mapping[str, float], depth: int,
                 script: tuple[Answer, ...]) -> Callable[[dict[str, float]], _Out]:
        """`attacker`'s turn going on from the position an answer of its own left."""
        return lambda marking: self._turn(attacker, marking, root, depth, script)

    def _declared(self, attacker: str, marking: dict[str, float], root: Mapping[str, float], depth: int,
                  script: tuple[Answer, ...], blocked: bool = False) -> _Out:
        """After `attacker`'s declaration: the defender's answer at that window, then its blocks
        (`blocked`: they are declared already)."""
        defender = self.other(attacker)
        answer = next((a for a in script if a.side == defender and a.window == ATTACK), None)
        if answer is not None:
            rest = tuple(a for a in script if a is not answer)
            return self._answered(answer, marking, False,
                                  lambda m: self._declared(attacker, m, root, depth, rest, blocked))
        return self._blocks(attacker, marking, root, depth, script, blocked)

    def _answered(self, answer: Answer, marking: dict[str, float], maximise: bool,
                  then: Callable[[dict[str, float]], _Out]) -> _Out:
        """`answer` made at `marking`, the way that is best for its side (`maximise`: its side is
        the attacker `then` values for); where the net allows no way, nothing happens."""
        ways = self.ways(answer, marking)
        if not ways:
            return then(marking)
        best: _Out | None = None
        for steps, child in ways:
            value, events, bounded, taken = then(child)
            better = best is None or (value > best[0] + EPS if maximise else value < best[0] - EPS)
            if better:
                label = self.label(steps) or answer.label
                best = (value, (Event(answer.side, "answer", label, steps, answer), *events), bounded, taken)
        assert best is not None
        return best[0], best[1], best[2] or len(ways) >= VARIANTS, best[3]

    def ways(self, answer: Answer, marking: Mapping[str, float]) -> list[tuple[tuple[Step, ...], dict[str, float]]]:
        """The ways the net allows `answer` at `marking` (its mana, its timing, its targets),
        each resolved, at most `VARIANTS`: (the steps, the position after it)."""
        self.check()
        mover = self.replies(answer.side)
        tried = dict(marking)
        if answer.hidden is not None:
            tried[answer.hidden] = tried.get(answer.hidden, 0.0) + 1  # one of its hidden cards
        choices = [self.net.transitions[t] for t in answer.transitions if t in self.net.transitions]
        seen = {marking_key(tried)}
        out: list[tuple[tuple[Step, ...], dict[str, float]]] = []
        for steps, child in mover.moves(tried, choices=choices, forced=False):
            if self.net.waiting(child):
                child = self.net.resolve_held(child)
            key = marking_key(child)
            if key in seen:
                continue
            seen.add(key)
            out.append((steps, child))
            if len(out) >= VARIANTS:
                break
        return out

    def _blocks(self, attacker: str, marking: dict[str, float], root: Mapping[str, float], depth: int,
                script: tuple[Answer, ...], blocked: bool = False) -> _Out:
        """The defender's best block declaration (no block included), each played out to the end
        of combat on the net and valued at the end of the line. `blocked`: the blocks are
        declared already, combat is played out as it stands."""
        over = self._over(root, marking, attacker)
        if over is not None:
            return over
        seat = self.seat(attacker)
        defender = seat.opponent
        bounded = False
        sets = [] if blocked else seat._every_block_set(marking, seat._blocks, limit=self.block_sets)
        if sets is None:
            # too many to play out: the best-first order's first ones (it orders, the net values)
            bounded = True
            sets = []
        if bounded and self.block_sets <= NATURAL:
            sets = seat._natural_block_sets(marking, NO_LANDMARKS, seat._blocks)
        elif bounded:
            walk = seat._best_walk(Node(dict(marking), mine=False, blocks_ok=True))
            while len(sets) < self.block_sets and (found := seat._next_best_block_set(walk)) is not None:
                self.check()
                sets.append(found)
        candidates: list[tuple[tuple[Step, ...], dict[str, float]]] = [((), marking), *sets]
        if seat._must_block:
            # a declaration that leaves a block requirement unmet is not legal (CR 509.1c)
            candidates = [c for c in candidates if all(g.holds(c[1]) for g in seat._must_block)] or candidates
        # what the attacker does once they are declared: the defender does not know of it when it blocks
        trick = next((a for a in script if a.side == attacker and a.window == BLOCKED), None)
        script = tuple(a for a in script if a is not trick)
        best: _Out | None = None
        best_key: Any = None
        chosen: tuple[tuple[Event, ...], dict[str, float]] = ((), marking)
        for steps, child in candidates:
            end, start = self.fight(attacker, child, root)
            value, events, cut, taken = self._after(attacker, end, start, depth, script)
            # the least for the attacker; among equals, what the defender has left and has coming, then the most material
            key: Any = (round(value, 9),)
            if best is None or key <= best_key[:1]:
                key = (*key, -round(self.signed(start, end, defender), 9), tuple(-x for x in seat.block_value(marking, end)))
            if best is None or key < best_key:
                block = (Event(defender, "block", self.label(steps) or "no block", steps),) if sets else ()
                best, best_key, chosen = (value, (*block, *events), cut, taken), key, (block, child)
        assert best is not None
        for steps, child in self.ways(trick, chosen[1]) if trick is not None else ():
            assert trick is not None
            end, start = self.fight(attacker, child, root)
            value, events, cut, taken = self._after(attacker, end, start, depth, script)
            if value > best[0] + EPS:
                made = Event(attacker, "answer", self.label(steps) or trick.label, steps, trick)
                best = (value, (*chosen[0], made, *events), cut, taken)
        return best[0], best[1], best[2] or bounded, best[3]

    def _after(self, attacker: str, marking: dict[str, float], root: Mapping[str, float], depth: int,
               script: tuple[Answer, ...]) -> _Out:
        """Once `attacker`'s combat is over: the other player's swing back (at `depth` 2), or the
        end of the line."""
        over = self._over(root, marking, attacker)
        if over is not None:
            return over
        if depth > 1:
            value, events, bounded, taken = self._turn(self.other(attacker), marking, root, depth - 1, script)
            return put_off(-value), events, bounded, taken
        return self._leaf(root, marking, attacker)

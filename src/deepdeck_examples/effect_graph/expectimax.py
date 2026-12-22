"""Expectimax (*-minimax, Ballard 1983) over the same tree: an estimated P(win) for real games.

Owns `Expectimax`: my nodes take the max, a draw is a chance node (each card by its copies left
in the library), the opponent takes its strongest answer among those it may hold (each hidden
answer weighted by `Holdings.p_holds`, `hypotheses`), and a leaf is a race between the two
clocks plus the cards in hand and in play (`win_probability`). It reads its children and its
relaxed h from an `AndOrSearch`.
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping
from typing import Any

from ..equity import NO_CLOCK, race_equity
from .landmarks import Landmarks
from .petri_net import by_chance
from .proof_search import AndOrSearch
from .proof_tree import AdversarialResult, Node
from .relaxed import INF
from .search import Step

H_CAP = 999.0
"""An unreachable goal (h = inf) ranks as this many actions (h counts the passes too: a round of
two players is 26)."""
HYPOTHESES = 3
"""Hidden answers searched per opponent window: the most damaging ones it may hold."""


class Expectimax:
    """*-minimax (Ballard 1983) over the AND-OR tree: my nodes take the max, a draw is a chance
    node (each card weighted by its copies left in the library), and the opponent picks its
    strongest answer among those it may hold. A leaf is an estimated P(win), not a distance; h
    only prunes (a branch where I can no longer win), ranks the opponent's answers, and bounds a
    clock from below."""

    def __init__(self, search: AndOrSearch) -> None:
        self.s = search

    # -- leaf: P(win) from the race between the two clocks, plus the cards in hand

    def _life(self, marking: Mapping[str, float], side: str) -> float:
        return marking.get(f"startLife:{side}", 20.0) + marking.get(f"lifeGained:{side}", 0.0) \
            - marking.get(f"lifeLost:{side}", 0.0)

    def _damage(self, marking: Mapping[str, float], side: str) -> float:
        net = self.s.net
        total = 0.0
        for (q, kind), info in net.kinds.items():
            if q != side:
                continue
            count = sum(marking.get(f"{zone}:{q}:{kind}", 0.0) for zone in ("bf", "tapped", "new", "atk", "blocking"))
            if count > 0:
                power = float(info.get("power", 0.0)) + marking.get(f"anthem:{q}", 0.0) \
                    + marking.get(f"boost:{q}:{kind}", 0.0) + marking.get(f"boostEot:{q}:{kind}", 0.0)
                total += count * max(0.0, power) * (2 if "doubleStrike" in info.get("keywords", ()) else 1)
        return total

    def _turns(self, marking: Mapping[str, float], side: str, other: str, h: float) -> float:
        """Turns to win: the board's clock (life over damage, NO_CLOCK with no damage), never
        fewer than the relaxed h in rounds (h is a lower bound: it never makes a clock faster
        than the board shows, only slower)."""
        damage = self._damage(marking, side)
        board = max(1.0, math.ceil(max(1.0, self._life(marking, other)) / damage)) if damage > 0 else NO_CLOCK
        return max(board, math.ceil(h / self.s.pass_turn)) if h != INF else NO_CLOCK

    def win_probability(self, marking: Mapping[str, float], root: Mapping[str, float]) -> float:
        end = self.s.terminal(marking, horizon=False)
        if end is not None:
            return 1.0 if end == "win" else 0.0
        me, them = self.s.player, self.s.opponent
        h_me = self.s.h(marking).h
        h_opp = self.s.h(marking, theirs=True).h
        if h_me == INF and h_opp == INF:
            return 0.5
        ours = NO_CLOCK if h_me == INF else self._turns(marking, me, them, h_me)
        theirs = NO_CLOCK if h_opp == INF else self._turns(marking, them, me, h_opp)
        equity = race_equity(ours, theirs, our_turn=self.s.my_turn(marking))

        def cards(m: Mapping[str, float], side: str) -> float:
            # in hand or in play: a land played or a creature cast moves a card, it does not spend it
            return m.get(f"hand:{side}", 0.0) + m.get(f"perms:{side}", 0.0)

        cards_up = (cards(marking, me) - cards(root, me)) - (cards(marking, them) - cards(root, them))
        equity = max(-1.0, min(1.0, equity + self.s.card_value * cards_up))
        return (1.0 + equity) / 2.0

    # -- the search

    def run(self, marking: Mapping[str, float], *, depth: int = 2, max_seconds: float = 0.3,
            max_nodes: int = 400) -> AdversarialResult:
        s = self.s
        started = time.perf_counter()
        s.evaluations = 0
        s.h_me_ms, s.h_opp_ms = [], []
        root_marking = s.net.settle(marking)
        self.root_marking = root_marking
        their_plan = frozenset(s.h(root_marking, theirs=True).plan)
        root = Node(root_marking, mine=True)
        state: dict[str, Any] = {"nodes": 1, "deadline": started + max_seconds, "max_nodes": max_nodes, "cut": False}
        children = s.my_children(root, every=True, averaged=True)
        # a move after which I can still win first; h orders, it does not value
        children.sort(key=lambda sc: s.h(sc[1].marking).h)
        moves: list[dict[str, Any]] = []
        for steps, child in children:
            if state["cut"] and moves:
                break
            value, feared = self._value(child, depth if child.mine else depth - 1, their_plan, state)
            moves.append({"steps": steps, "value": value, "feared": feared})
        result = AdversarialResult("expectimax", "budget" if state["cut"] else "done", root=root,
                                   nodes=int(state["nodes"]), evaluations=s.evaluations,
                                   seconds=time.perf_counter() - started,
                                   h_me_ms=list(s.h_me_ms), h_opp_ms=list(s.h_opp_ms))
        moves.sort(key=lambda m: -m["value"])
        result.moves = [{"move": s._label(m["steps"]) or "pass", "value": round(m["value"], 3),
                         "feared": m["feared"], "_steps": m["steps"]} for m in moves]
        if moves:
            result.value = round(moves[0]["value"], 3)
            result.line = [(moves[0]["steps"], "me")]
        return result

    def _leaf(self, node: Node, depth: int, state: dict[str, Any]) -> float | None:
        end = self.s.terminal(node.marking, horizon=False)
        if end is not None:
            return 1.0 if end == "win" else 0.0
        if depth <= 0 or time.perf_counter() >= state["deadline"] or state["nodes"] >= state["max_nodes"]:
            if depth > 0:
                state["cut"] = True
            return self.win_probability(node.marking, self.root_marking)
        return None

    def _value(self, node: Node, depth: int, their_plan: frozenset[str],
               state: dict[str, Any]) -> tuple[float, dict[str, Any] | None]:
        leaf = self._leaf(node, depth, state)
        if leaf is not None:
            return leaf, None
        state["nodes"] += 1
        s = self.s
        if node.mine:
            children = s.my_children(node, averaged=True)
            if not children:
                return self.win_probability(node.marking, self.root_marking), None
            draws = [(steps, child) for steps, child in children
                     if by_chance(s.net.transitions[steps[0].transition])]
            if draws:
                return self._chance(draws, depth, their_plan, state), None
            # prune: a move after which my relaxed h is infinite cannot win; keep it only if all are
            alive = [(st, c) for st, c in children if s.h(c.marking).h != INF] or children
            best = 0.0
            for _, child in alive:
                # a move the opponent cannot answer (a land, an attack declaration) is no ply
                value, _ = self._value(child, depth if child.mine else depth - 1, their_plan, state)
                best = max(best, value)
                if best >= 1.0:
                    break  # a sure win: nothing beats it
            return best, None
        return self._answer(node, depth, their_plan, state)

    def _chance(self, draws: list[tuple[tuple[Step, ...], Node]], depth: int, their_plan: frozenset[str],
                state: dict[str, Any]) -> float:
        """Each draw weighted by its card's copies left in the library before it (the child has
        one less): the hypergeometric law of one draw. A card discarded at random the same way, by its
        copies in hand. An unnamed card has weight 1."""
        weighted = []
        for steps, child in draws:
            t = self.s.net.transitions[steps[0].transition]
            zone = "lib" if t.kind == "draw" else "hand"
            weighted.append((1.0 if t.card is None else child.marking.get(f"{zone}:{t.side}:{t.card}", 0.0) + 1.0, child))
        total = sum(w for w, _ in weighted)
        value = 0.0
        for w, child in weighted:
            v, _ = self._value(child, depth, their_plan, state)  # a draw is no ply
            value += w / total * v
        return value

    def _answer(self, node: Node, depth: int, their_plan: frozenset[str],
                state: dict[str, Any]) -> tuple[float, dict[str, Any] | None]:
        """The opponent's strongest answer it may hold: answers sorted worst-for-me first, each
        weighted by P(it holds it and none of the worse ones); what it surely has (a pass, a
        block, a card seen in hand) has probability 1 and ends the sum."""
        s = self.s
        landmarks = s.landmarks_at(node.marking)
        entries: list[tuple[float, float, str]] = []
        for steps, child in s.their_children(node, landmarks, their_plan):
            v, _ = self._value(child, depth if steps else depth - 1, their_plan, state)
            entries.append((v, 1.0, s._label(steps) or "pass"))
        if s.holdings is not None and node.after is None:
            for p, steps, child in self.hypotheses(node, landmarks, their_plan):
                v, _ = self._value(child, depth, their_plan, state)
                entries.append((v, p, s._label(steps)))
        entries.sort(key=lambda e: e[0])
        value, left = 0.0, 1.0
        feared: dict[str, Any] | None = None
        for v, p, label in entries:
            weight = left * p
            if weight > 0 and feared is None:
                feared = {"answer": label, "probability": round(weight, 3), "value": round(v, 3)}
            value += weight * v
            left *= 1.0 - p
            if left <= 0:
                break
        return value, feared

    def hypotheses(self, node: Node, landmarks: Landmarks,
                   their_plan: frozenset[str]) -> list[tuple[float, tuple[Step, ...], Node]]:
        """Answers from the opponent's hidden hand: a card of its deck it may hold (P > 0, the
        hypergeometric `Holdings.p_holds`), cast from hand where the marking can pay for it
        (mana and colours from the net, else P = 0), and touching my landmarks or on its own
        route. Ranked by the damage they do (my h after them), the HYPOTHESES worst kept."""
        s = self.s
        holdings = s.holdings
        if holdings is None or holdings.hand <= 0:
            return []
        out: list[tuple[float, float, tuple[Step, ...], Node]] = []
        for t in s.their_moves.choices:
            if t.kind in {"block", "attack"} or not t.card:
                continue
            place = f"hand:{s.opponent}:{t.card}"
            if not any(p == place for p, _ in t.inputs):
                continue
            p_holds = holdings.p_holds(t.card)
            if p_holds <= 0 or not (t.id in their_plan or landmarks.touches(*s.their_arcs[t.id])):
                continue
            marking = dict(node.marking)
            marking[place] = marking.get(place, 0.0) + 1  # one of its hidden cards
            for steps, child in s.their_moves.moves(marking, choices=[t], forced=False):
                h = s.h(child).h
                out.append((-(H_CAP if h == INF else h), p_holds, steps, Node(child, mine=False, after=t.id)))
        out.sort(key=lambda e: e[0])
        return [(p, steps, child) for _, p, steps, child in out[:HYPOTHESES]]

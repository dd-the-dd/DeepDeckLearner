"""AND-OR search over the v2 Petri net: my moves (OR nodes) against the opponent's responses (AND).

Playbook v3's A* (`search.py`) assumes a passive opponent: it never blocks or activates. This
module adds the opponent's side, on the same net, in two modes on one move generator:

- **Proof-number search** (Allis 1994), binary: is there a move of mine such that for every
  response I win before the turn ends? A proof is a tree (one move per OR node, every response at
  each AND node); a disproof says no line wins against every response considered.
- **Depth-limited minimax with alpha-beta**, for real games: the leaves are valued
  `h_opp - h_me` (the opponent's relaxed distance to its `Victory` less mine, both read from the
  same net with `relaxed.py`, each side's own resources), plus half an action for the side that
  moves next (who holds priority).

The opponent's branching is cut with landmarks (Hoffmann, Porteous and Sebastia 2004): the places
my relaxed plan uses at that node (`plan_landmarks`). A response is searched only if it consumes
or destroys one of them (takes its tokens: a block takes an attacker, a removal takes a creature),
or grows a place that hurts one of the plan's transitions (a life gain raises the loss threshold),
or is a step of the opponent's own relaxed plan (its route to steal the `Victory` token); "pass"
is always a response. A landmark in the strict sense (`verified_landmarks`) is a place whose
tokens no other route replaces: emptied, the relaxed goal is unreachable.

Moves: one of my actions (a batch counted once per number of repeats), with the mana it needs
made in the same move (`mana_macro`: the mana abilities that pay for it, greedily), so mana never
branches on its own. The opponent answers after each move of mine except an attack declaration
(declarations are one batch, answered after the pass); it may answer with several responses in a
row (in one canonical order, so a set of blocks is one branch), then passes. Blocks are answered
only right after the pass into the declare-blockers step. Draws stay as in `search.py` (the best
draw, optimistic): chance nodes are next, and so is determinization for hidden hands (here the
opponent's hand is what the net knows of it: full information).
"""

from __future__ import annotations

import math
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .petri import STEPS, PetriNet, Transition, phase_place
from .relaxed import CHOICES, INF, HResult, Relaxation
from .search import MAX_BATCH, MAX_CHAIN, PLENTY, Step, marking_key

WIN = 1000.0
H_CAP = 999.0
"""An unreachable goal (h = inf) reads as this many actions in a leaf's value (h counts the
passes too: a round of two players is 26)."""
PRIORITY_EDGE = 0.5
"""The side that moves next at a leaf is half an action closer."""
LOSS_PLACES = ("lifeLost", "poison", "libOut")


# -- landmarks ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Landmarks:
    """What an opponent response must touch to matter to my plan."""

    places: frozenset[str] = frozenset()
    """Places my relaxed plan uses: consumed, read or guarded by its transitions (plan landmarks)."""
    harmful: frozenset[str] = frozenset()
    """Places whose growth hurts a transition of the plan: a guard's threshold that rises with
    them (life gained against a loss), a tax term, a prohibition's inhibitor."""
    plan: frozenset[str] = frozenset()
    """The relaxed plan's transitions."""

    def touched_by(self, t: Transition) -> bool:
        taken = {p for p, w in t.inputs if (w.constant() or 1.0) > 0} | set(t.resets) | {a for a, _ in t.transfers}
        if taken & self.places:
            return True
        return bool({p for p, _ in t.outputs} & self.harmful)


def plan_landmarks(relaxation: Relaxation, result: HResult) -> Landmarks:
    """The places of `result`'s relaxed plan (`relaxation.evaluate`)."""
    net = relaxation.net
    places: set[str] = {relaxation.goal}
    harmful: set[str] = set()
    for tid in result.plan:
        t = net.transitions[tid]
        for p, w in [*t.inputs, *t.reads]:
            places.add(p)
            harmful |= _harmful_terms(w)
        if t.generic is not None:
            places.add(f"mana:{t.generic[0]}")
        for g in t.guards:
            if g.op == ">=":
                places.add(g.place)
                harmful |= g.rhs.helpful(True)
            else:
                harmful.add(g.place)
                harmful |= g.rhs.helpful(False)
            if g.family != "structural":
                harmful.add(g.place)
        for _, w in t.outputs:
            harmful |= _inhibitors(w)
    return Landmarks(frozenset(places), frozenset(harmful - places), frozenset(result.plan))


def _harmful_terms(weight: Any) -> set[str]:
    out = {place for coef, place, harmful in getattr(weight, "terms", ()) if harmful or coef > 0}
    for part in ("inner", "a", "b"):
        if hasattr(weight, part):
            out |= _harmful_terms(getattr(weight, part))
    if hasattr(weight, "place") and hasattr(weight, "inner"):
        out.add(weight.place)  # an inhibitor
    return out


def _inhibitors(weight: Any) -> set[str]:
    out: set[str] = set()
    if hasattr(weight, "place") and hasattr(weight, "inner"):
        out.add(weight.place)
    for part in ("inner", "a", "b"):
        if hasattr(weight, part):
            out |= _inhibitors(getattr(weight, part))
    return out


def verified_landmarks(relaxation: Relaxation, marking: Mapping[str, float],
                       candidates: Iterable[str], *, limit: int = 40) -> list[str]:
    """The candidates that are landmarks in the strict sense: with the place emptied the relaxed
    goal is unreachable (Hoffmann et al.'s verification test, on the tokens held now). Only places
    holding tokens are tried (the ones a response can destroy), at most `limit` of them."""
    if relaxation.evaluate(marking).h == INF:
        return []
    out: list[str] = []
    for place in sorted(p for p in candidates if marking.get(p, 0.0) > 0)[:limit]:
        if place == relaxation.goal or place.startswith(("phase:", "window:", "Alive:")):
            continue
        emptied = {k: v for k, v in marking.items() if k != place}
        if relaxation.evaluate(emptied).h == INF:
            out.append(place)
    return out


# -- moves of one side ----------------------------------------------------------------------------


class Mover:
    """The moves of one player in the net: its choices (`allowed` filters them) and, for the side
    that runs the search, the transitions that are nobody's choice (passes, draws)."""

    def __init__(self, net: PetriNet, player: str, *, relevant: set[str] | None, own_turn_moves: bool) -> None:
        self.net = net
        self.player = player
        self.choices = [t for t in net.transitions.values()
                        if not t.urgent and t.kind in CHOICES and t.side == player and t.kind != "mana"
                        and (relevant is None or t.id in relevant or t.kind == "block")]
        self.forced = [t for t in net.transitions.values() if not t.urgent and t.kind not in CHOICES] \
            if own_turn_moves else []
        self.mana = sorted((t for t in net.transitions.values()
                            if not t.urgent and t.kind == "mana" and t.side == player), key=lambda t: t.id)
        self.mana_places = [p for p in net.places if p == f"mana:{player}"
                            or p.startswith(f"mana:{player}:") and len(p.split(":")) == 3]
        self.banned: set[str] = set()
        """Transitions the Engine refused (no legal action for them where the net had them
        enabled): left out of the search."""
        self.needs = {t.id: tuple(p for p, w in [*t.inputs, *t.reads]
                                  if (w.constant() or 0.0) > 0 and not p.startswith("mana:"))
                      for t in [*self.choices, *self.forced]}
        """Places (other than mana) each move needs a token from: a quick test before its arcs."""

    def with_mana(self, marking: Mapping[str, float], t: Transition) -> list[Step] | None:
        """`t` with the mana it needs made first: [] when enabled as is, None when no mana makes
        it enabled. Mana abilities that make a colour `t` takes go first, then the others."""
        if self.net.enabled(marking, t):
            return []
        if t.kind not in {"cast", "activate"} or not self.mana:
            return None
        rich = dict(marking)
        for place in self.mana_places:
            rich[place] = PLENTY
        if not self.net.enabled(rich, t):
            return None
        wanted = {p for p, _ in t.inputs if p.startswith(f"mana:{self.player}")}
        order = sorted(self.mana, key=lambda m: (not any(p in wanted for p, _ in m.outputs), len(m.inputs), m.id))
        current = dict(marking)
        steps: list[Step] = []
        for m in order:
            while self.net.enabled(current, m) and len(steps) < 40:
                current = self.net.fire(current, m)
                steps.append(Step(m.id))
                if self.net.enabled(current, t):
                    return steps
        return None

    def moves(self, marking: Mapping[str, float], *, choices: Sequence[Transition] | None = None,
              forced: bool = True, after: str | None = None) -> list[tuple[tuple[Step, ...], dict[str, float]]]:
        """Each enabled move: its steps (mana first) and the settled marking after it. A batch
        transition gives one move per number of repeats. `after`: only choices whose id sorts
        after it (a canonical order for several responses in a row)."""
        out: list[tuple[tuple[Step, ...], dict[str, float]]] = []
        pool = list(self.choices if choices is None else choices) + (self.forced if forced else [])
        for t in pool:
            if t.id in self.banned:
                continue
            if after is not None and t.kind in CHOICES and t.id <= after:
                continue
            if any(marking.get(p, 0.0) <= 0 for p in self.needs.get(t.id, ())):
                continue
            mana = self.with_mana(marking, t)
            if mana is None:
                continue
            current = dict(marking)
            for s in mana:
                current = self.net.fire(current, s.transition)
            current = self.net.fire(current, t)
            out.append(((*mana, Step(t.id)), self.net.settle(current)))
            if t.batch and not mana:
                for times in range(2, MAX_BATCH + 1):
                    if not self.net.enabled(current, t):
                        break
                    current = self.net.fire(current, t)
                    out.append(((Step(t.id, times),), self.net.settle(current)))
        return out


# -- the AND-OR tree ------------------------------------------------------------------------------


@dataclass
class Node:
    marking: dict[str, float]
    mine: bool
    """An OR node (I move) or an AND node (the opponent answers)."""
    blocks_ok: bool = False
    """AND node right after the pass into the declare-blockers step: blocks may be declared."""
    after: str | None = None
    """AND node: the last response fired in this window (the next ones sort after it)."""
    pn: float = 1.0
    dn: float = 1.0
    evaluated: bool = False
    children: list[tuple[tuple[Step, ...], Node]] | None = None
    h_me: float | None = None
    terminal: str | None = None
    """"win", "loss" or "horizon" (the turn ended without a win)."""

    @property
    def proven(self) -> bool:
        return self.pn == 0

    @property
    def disproven(self) -> bool:
        return self.dn == 0


@dataclass
class AdversarialResult:
    mode: str
    """"pns" or "minimax"."""
    status: str
    """pns: "proven", "disproven", "budget"; minimax: "done" or "budget" (best line so far)."""
    line: list[tuple[tuple[Step, ...], str]] = field(default_factory=list)
    """The principal line: (steps, "me" or "them"), the opponent's moves being the responses the
    line was checked against (a pass when it passes)."""
    responses: list[dict[str, Any]] = field(default_factory=list)
    """At the first AND node of the line: every response considered, with its value or status."""
    root: Node | None = None
    value: float | None = None
    moves: list[dict[str, Any]] = field(default_factory=list)
    """minimax: each root move with its value after the opponent's best response."""
    nodes: int = 0
    evaluations: int = 0
    seconds: float = 0.0
    h_me_ms: list[float] = field(default_factory=list)
    h_opp_ms: list[float] = field(default_factory=list)
    landmarks: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"mode": self.mode, "status": self.status, "nodes": self.nodes, "evaluations": self.evaluations,
                "ms": round(1000 * self.seconds, 2), "value": self.value,
                "line": [[side, [f"{s.transition}x{s.times}" if s.times > 1 else s.transition for s in steps]]
                         for steps, side in self.line],
                "responses": self.responses,
                "moves": [{k: v for k, v in m.items() if not k.startswith("_")} for m in self.moves[:12]], "landmarks": self.landmarks[:20]}


class AndOrSearch:
    """Both modes over one net, for one player against one opponent; reuse it across decisions."""

    def __init__(self, net: PetriNet, player: str = "me", *, relaxation: Relaxation | None = None,
                 opponent_relaxation: Relaxation | None = None) -> None:
        self.net = net
        self.player = player
        self.opponent = next(p for p in net.players if p != player)
        self.goal = f"Victory:{player}"
        self.their_goal = f"Victory:{self.opponent}"
        self.me = relaxation or Relaxation(net, player, budgets=True)
        self.them = opponent_relaxation or Relaxation(net, self.opponent, budgets=True)
        # my relevant choices (toward my goal) and my interaction: what takes the opponent's
        # tokens (a removal, a tap): the relaxation ignores blocks, so it never needs a removal
        self.interaction = {t.id for t in net.transitions.values()
                            if t.kind in CHOICES and t.side == player
                            and any(p.split(":")[1:2] == [self.opponent] and p.startswith(("bf:", "new:"))
                                    for p, _ in t.inputs)}
        self.my_moves = Mover(net, player, relevant=set(self.me.compiled) | self.interaction, own_turn_moves=True)
        self.all_my_moves = Mover(net, player, relevant=None, own_turn_moves=True)
        """Every choice of mine, relevant to my goal or not: the minimax's root (so a move of
        Playbook v2's that does not lead to my goal is valued too)."""
        self.their_moves = Mover(net, self.opponent, relevant=None, own_turn_moves=False)
        self._h: dict[tuple[str, tuple[tuple[str, float], ...]], HResult] = {}
        self.h_me_ms: list[float] = []
        self.h_opp_ms: list[float] = []
        self.evaluations = 0

    # -- evaluations, cached per marking

    def h(self, marking: Mapping[str, float], *, theirs: bool = False) -> HResult:
        key = ("them" if theirs else "me", marking_key(marking))
        if key not in self._h:
            started = time.perf_counter()
            self._h[key] = (self.them if theirs else self.me).evaluate(marking)
            (self.h_opp_ms if theirs else self.h_me_ms).append(1000 * (time.perf_counter() - started))
            self.evaluations += 1
            if len(self._h) > 20000:
                self._h.clear()
        return self._h[key]

    def leaf_value(self, marking: Mapping[str, float]) -> float:
        """`h_opp - h_me`, half an action to the side that moves next; a won game is +-WIN."""
        if marking.get(self.goal, 0.0) >= 1:
            return WIN
        if marking.get(self.their_goal, 0.0) >= 1 or marking.get(f"Lost:{self.player}", 0.0) >= 1:
            return -WIN
        mine = min(self.h(marking).h, H_CAP)
        theirs = min(self.h(marking, theirs=True).h, H_CAP)
        edge = PRIORITY_EDGE if self.my_turn(marking) else -PRIORITY_EDGE
        return theirs - mine + edge

    def my_turn(self, marking: Mapping[str, float]) -> bool:
        return any(marking.get(phase_place(self.player, s), 0.0) >= 1 for s in STEPS)

    def terminal(self, marking: Mapping[str, float], *, horizon: bool) -> str | None:
        if marking.get(self.goal, 0.0) >= 1:
            return "win"
        if marking.get(self.their_goal, 0.0) >= 1 or marking.get(f"Lost:{self.player}", 0.0) >= 1:
            return "loss"
        if horizon and not self.my_turn(marking):
            return "horizon"
        return None

    # -- children

    def ban(self, transitions: Iterable[str]) -> None:
        self.my_moves.banned = set(transitions)
        self.all_my_moves.banned = set(transitions)

    def my_children(self, node: Node, *, every: bool = False) -> list[tuple[tuple[Step, ...], Node]]:
        out: list[tuple[tuple[Step, ...], Node]] = []
        for steps, child in (self.all_my_moves if every else self.my_moves).moves(node.marking):
            action = self.net.transitions[steps[-1].transition].kind  # mana first, then the action
            if action == "attack":
                out.append((steps, Node(child, mine=True)))  # declarations are one batch
                continue
            steps, child = self._follow(steps, child)
            last_kind = self.net.transitions[steps[-1].transition].kind
            into_blocks = last_kind == "pass" and child.get(phase_place(self.player, "declareBlockers"), 0.0) >= 1
            out.append((steps, Node(child, mine=False, blocks_ok=into_blocks)))
        return out

    def _follow(self, steps: tuple[Step, ...], child: dict[str, float]) -> tuple[tuple[Step, ...], dict[str, float]]:
        """Forced passes: while my only move is a pass and the turn goes on, take it."""
        chain = list(steps)
        for _ in range(MAX_CHAIN):
            if child.get(self.goal, 0.0) >= 1 or not self.my_turn(child):
                break
            if self.net.transitions[chain[-1].transition].kind != "pass":
                break
            after = self.my_moves.moves(child)
            if len(after) != 1 or self.net.transitions[after[0][0][-1].transition].kind != "pass":
                break
            if child.get(phase_place(self.player, "declareBlockers"), 0.0) >= 1:
                break  # the opponent blocks here
            chain += after[0][0]
            child = after[0][1]
        return tuple(chain), child

    def responses(self, node: Node, landmarks: Landmarks, their_plan: frozenset[str]) -> list[Transition]:
        """The opponent's responses worth searching at an AND node (see the module docstring)."""
        out = []
        for t in self.their_moves.choices:
            if t.kind == "block" and not node.blocks_ok:
                continue
            if t.kind == "attack":
                continue
            if landmarks.touched_by(t) or t.id in their_plan:
                out.append(t)
        return out

    def their_children(self, node: Node, landmarks: Landmarks,
                       their_plan: frozenset[str]) -> list[tuple[tuple[Step, ...], Node]]:
        out: list[tuple[tuple[Step, ...], Node]] = [((), Node(dict(node.marking), mine=True))]  # pass
        relevant = [t for t in self.responses(node, landmarks, their_plan) if t.kind != "block"]
        if node.blocks_ok:
            seen = {marking_key(node.marking)}
            for steps, child in self.block_sets(node.marking, landmarks):
                key = marking_key(child)
                if key not in seen:
                    seen.add(key)
                    out.append((steps, Node(child, mine=False)))  # then their other answers, if any
        for steps, child in self.their_moves.moves(node.marking, choices=relevant, forced=False, after=node.after):
            out.append((steps, Node(child, mine=False, after=steps[-1].transition)))
        return out

    def block_sets(self, marking: Mapping[str, float],
                   landmarks: Landmarks) -> list[tuple[tuple[Step, ...], dict[str, float]]]:
        """The defender's block declarations worth searching, each one response (a set of blocks
        is one choice): every blocker on the biggest attacker it can stop (greedy, chump blocks
        included); the same without chump blocks (a blocker that neither survives nor kills stays
        home); and for each attacking kind my plan uses, that kind blocked by its best blocker
        alone. Enumerating every assignment grows as attackers^blockers; these are the defender's
        natural answers to a lethal attack."""
        blocks = [t for t in self.their_moves.choices if t.kind == "block"]
        if not blocks:
            return []
        out: list[tuple[tuple[Step, ...], dict[str, float]]] = []
        for chump in (True, False):
            current = dict(marking)
            steps: list[Step] = []
            for _ in range(64):
                options = [t for t in blocks if self.net.enabled(current, t)
                           and (chump or self._block_trade(t) > 0)]
                if not options:
                    break
                t = max(options, key=lambda t: (self._attacker_power(current, t), self._block_trade(t), t.id))
                current = self.net.fire(current, t)
                steps.append(Step(t.id))
            if steps:
                out.append((tuple(steps), self.net.settle(current)))
        attackers = {t.id.split(":")[2] for t in blocks if f"atk:{self.player}:{t.id.split(':')[2]}" in landmarks.places}
        for a in sorted(attackers):
            options = [t for t in blocks if t.id.split(":")[2] == a and self.net.enabled(marking, t)]
            if options:
                t = max(options, key=lambda t: (self._block_trade(t), t.id))
                out.append(((Step(t.id),), self.net.settle(self.net.fire(marking, t))))
        return out

    def _attacker_power(self, marking: Mapping[str, float], t: Transition) -> float:
        kind = t.id.split(":")[2]
        info = self.net.kinds.get((self.player, kind), {})
        return float(info.get("power", 0.0)) + marking.get(f"anthem:{self.player}", 0.0) \
            + marking.get(f"boost:{self.player}:{kind}", 0.0)

    def _block_trade(self, t: Transition) -> int:
        """2 when the blockers kill the attacker and one survives, 1 when either, 0 for a chump."""
        _, p, a, q, label = t.id.split(":", 4)
        attacker = self.net.kinds.get((p, a), {})
        blockers = [self.net.kinds.get((q, b), {}) for b in label.split("#")[0].split("+")]
        power = sum(float(b.get("power", 0.0)) for b in blockers)
        kills = power >= float(attacker.get("toughness", 1.0)) or any("deathtouch" in b.get("keywords", ()) for b in blockers)
        survives = any(float(b.get("toughness", 1.0)) > float(attacker.get("power", 0.0)) for b in blockers) \
            and "deathtouch" not in attacker.get("keywords", ())
        return int(kills) + int(survives)

    def landmarks_at(self, marking: Mapping[str, float]) -> Landmarks:
        result = self.h(marking)
        if result.h == INF:
            return Landmarks()
        return plan_landmarks(self.me, result)

    # -- proof-number search

    def prove(self, marking: Mapping[str, float], *, max_nodes: int = 300, max_seconds: float = 0.5,
              horizon: bool = True) -> AdversarialResult:
        """Is there a move such that for every response considered I win before the turn ends?"""
        started = time.perf_counter()
        self.evaluations = 0
        self.h_me_ms, self.h_opp_ms = [], []
        root_marking = self.net.settle(marking)
        their_plan = frozenset(self.h(root_marking, theirs=True).plan)
        root = Node(root_marking, mine=True)
        self._table: dict[Any, Node] = {self._key(root): root}
        nodes = 0
        self._init(root, horizon)
        while not root.proven and not root.disproven:
            if nodes >= max_nodes or time.perf_counter() - started >= max_seconds:
                break
            path = [root]
            on_path = {id(root)}
            current = root
            while current.children is not None and current.evaluated:
                pick = self._most_proving(current, on_path)
                if pick is None:
                    current.pn, current.dn = (INF, 0.0)  # only cycles left: no progress here
                    break
                current = pick
                path.append(current)
                on_path.add(id(current))
            if not current.evaluated:
                self._init(current, horizon)
            elif current.children is None:
                nodes += 1
                self._expand(current, their_plan, horizon)
            for n in reversed(path):
                self._update(n)
        status = "proven" if root.proven else "disproven" if root.disproven else "budget"
        result = AdversarialResult("pns", status, root=root, nodes=nodes, evaluations=self.evaluations,
                                   seconds=time.perf_counter() - started, h_me_ms=list(self.h_me_ms),
                                   h_opp_ms=list(self.h_opp_ms))
        if root.proven:
            result.line, result.responses = self.proof_line(root)
            result.landmarks = sorted(self.landmarks_at(root_marking).places)
        return result

    def _init(self, node: Node, horizon: bool) -> None:
        node.evaluated = True
        node.terminal = self.terminal(node.marking, horizon=horizon)
        if node.terminal == "win":
            node.pn, node.dn = 0.0, INF
            return
        if node.terminal is not None:
            node.pn, node.dn = INF, 0.0
            return
        h = self.h(node.marking).h
        node.h_me = h
        if h == INF:
            node.pn, node.dn = INF, 0.0  # not even the relaxed world wins: a safe cut
            return
        node.pn, node.dn = (max(1.0, h), 1.0) if node.mine else (1.0, 1.0)

    @staticmethod
    def _key(node: Node) -> Any:
        return (marking_key(node.marking), node.mine, node.blocks_ok, node.after)

    def _expand(self, node: Node, their_plan: frozenset[str], horizon: bool) -> None:
        if node.mine:
            children = self.my_children(node)
        else:
            children = self.their_children(node, self.landmarks_at(node.marking), their_plan)
        node.children = []
        for steps, child in children:
            # transpositions: one node per position (moves in another order reach the same one)
            node.children.append((steps, self._table.setdefault(self._key(child), child)))
        if not node.children:
            node.pn, node.dn = (INF, 0.0) if node.mine else (0.0, INF)

    @staticmethod
    def _most_proving(node: Node, on_path: set[int]) -> Node | None:
        children = [c for _, c in node.children or [] if id(c) not in on_path]
        if not children:
            return None
        if node.mine:
            open_ = [c for c in children if not c.disproven]
            return min(open_, key=lambda c: c.pn) if open_ else None
        open_ = [c for c in children if not c.proven]
        return min(open_, key=lambda c: c.dn) if open_ else None

    @staticmethod
    def _update(node: Node) -> None:
        if node.children is None or node.terminal is not None:
            return
        if not node.children:
            return
        pns = [c.pn for _, c in node.children]
        dns = [c.dn for _, c in node.children]
        if node.mine:
            node.pn = min(pns)
            node.dn = INF if any(d == INF for d in dns) else sum(dns)
        else:
            node.pn = INF if any(p == INF for p in pns) else sum(pns)
            node.dn = min(dns)

    def proof_line(self, root: Node) -> tuple[list[tuple[tuple[Step, ...], str]], list[dict[str, Any]]]:
        """The proven line where the opponent passes, and every response the proof answers (an AND
        node's other children), each with my proven answer to it."""
        line: list[tuple[tuple[Step, ...], str]] = []
        node = root
        for _ in range(200):
            if node.children is None or node.terminal is not None:
                break
            if node.mine:
                pick = self.proven_move(node)
                if pick is None:
                    break
                line.append((pick[0], "me"))
                node = pick[1]
            else:
                steps, node = node.children[0]  # the pass
                line.append((steps, "them"))
        responses: list[dict[str, Any]] = []
        for and_node in self.proof_nodes(root, mine=False):
            for steps, child in (and_node.children or [])[1:]:
                answer = self._next_answer(child)
                responses.append({"response": self._label(steps), "answer": answer or "the line goes on"})
        return line, responses

    def _next_answer(self, node: Node) -> str | None:
        for _ in range(20):
            if node.children is None:
                return None
            if node.mine:
                pick = self.proven_move(node)
                return self._label(pick[0]) if pick else None
            node = node.children[0][1]
        return None

    @staticmethod
    def proven_move(node: Node) -> tuple[tuple[Step, ...], Node] | None:
        """My proven move at a proven OR node: the shortest proof first (fewest steps)."""
        proven = [(s, c) for s, c in node.children or [] if c.proven]
        return min(proven, key=lambda sc: sum(st.times for st in sc[0])) if proven else None

    def proof_nodes(self, root: Node, *, mine: bool | None = None, limit: int = 400) -> list[Node]:
        """The proof tree's nodes, breadth first: my proven move at OR nodes, every child at AND."""
        out: list[Node] = []
        queue = [root]
        while queue and len(out) < limit:
            node = queue.pop(0)
            if mine is None or node.mine == mine:
                out.append(node)
            if node.children is None or node.terminal is not None:
                continue
            if node.mine:
                pick = self.proven_move(node)
                if pick is not None:
                    queue.append(pick[1])
            else:
                queue += [c for _, c in node.children]
        return out

    def _label(self, steps: Sequence[Step]) -> str:
        shown = [self.net.transitions[s.transition].label + (f" x{s.times}" if s.times > 1 else "")
                 for s in steps if self.net.transitions[s.transition].kind != "mana"]
        return "; ".join(shown)

    # -- depth-limited minimax with alpha-beta

    def minimax(self, marking: Mapping[str, float], *, depth: int = 2, max_seconds: float = 0.4,
                max_nodes: int = 400) -> AdversarialResult:
        """Each of my moves against the opponent's best response, leaves valued `h_opp - h_me`."""
        started = time.perf_counter()
        self.evaluations = 0
        self.h_me_ms, self.h_opp_ms = [], []
        root_marking = self.net.settle(marking)
        their_plan = frozenset(self.h(root_marking, theirs=True).plan)
        root = Node(root_marking, mine=True)
        state = {"nodes": 0, "deadline": started + max_seconds, "max_nodes": max_nodes, "cut": False}
        children = self.my_children(root, every=True)
        state["nodes"] += 1
        # order: the moves whose child is closest to my goal first
        children.sort(key=lambda sc: self.h(sc[1].marking).h)
        moves: list[dict[str, Any]] = []
        best: tuple[float, tuple[Step, ...], Node] | None = None
        alpha = -math.inf
        for steps, child in children:
            if state["cut"]:
                break
            value, reply = self._value(child, depth - 1, alpha, math.inf, their_plan, state)
            moves.append({"steps": steps, "value": value, "reply": reply})
            if best is None or value > best[0]:
                best = (value, steps, child)
                alpha = max(alpha, value)
        result = AdversarialResult("minimax", "budget" if state["cut"] else "done", root=root, nodes=state["nodes"],
                                   evaluations=self.evaluations, seconds=time.perf_counter() - started,
                                   h_me_ms=list(self.h_me_ms), h_opp_ms=list(self.h_opp_ms))
        result.moves = [{"move": self._label(m["steps"]) or "pass", "value": round(m["value"], 2),
                         "reply": m["reply"], "_steps": m["steps"]} for m in moves]
        if best is not None:
            result.value = round(best[0], 2)
            result.line = [(best[1], "me")]
        return result

    def _value(self, node: Node, depth: int, alpha: float, beta: float, their_plan: frozenset[str],
               state: dict[str, Any]) -> tuple[float, str | None]:
        end = self.terminal(node.marking, horizon=False)
        if end is not None:
            return (WIN if end == "win" else -WIN), None
        if depth <= 0 or time.perf_counter() >= state["deadline"] or state["nodes"] >= state["max_nodes"]:
            if depth > 0:
                state["cut"] = True
            return self.leaf_value(node.marking), None
        state["nodes"] += 1
        if node.mine:
            children = self.my_children(node)
            if not children:
                return self.leaf_value(node.marking), None
            best = -math.inf
            for _, child in children:
                value, _ = self._value(child, depth - 1, alpha, beta, their_plan, state)
                best = max(best, value)
                alpha = max(alpha, value)
                if alpha >= beta:
                    break
            return best, None
        children = self.their_children(node, self.landmarks_at(node.marking), their_plan)
        worst = math.inf
        reply: str | None = None
        for steps, child in children:
            # another answer stays in this window (same depth); the pass ends the ply
            value, _ = self._value(child, depth if steps else depth - 1, alpha, beta, their_plan, state)
            if value < worst:
                worst, reply = value, (self._label(steps) or "pass")
            beta = min(beta, value)
            if alpha >= beta:
                break
        return worst, reply

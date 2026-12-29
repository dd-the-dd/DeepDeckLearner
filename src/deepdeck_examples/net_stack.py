"""The stack as the net plays it: what is worth passing, or acting, while objects wait on it (Playbook v5).

Passing lets the top object resolve, then the others, each player with priority in between: that position, not the
one in front of the player, is what a pass is worth. Acting now is weighed against it, and against acting later,
once some of the objects have resolved: priority comes back after each one (CR 117.3b), so what is as good later
waits. An object is read by the net's own moves (a spell, a trigger, an activated ability), else by what its
Engine rules say it does to the players (`pending_stack.told`).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from .effect_graph.petri_net import Transition, const
from .effect_graph.search import Step
from .effect_graph.turn_tree import TurnTree
from .net_planner import _names
from .pending_stack import told

LEAST_GAIN = 0.01
"""What an answer must add, as everywhere in the playouts (`TurnTree.parole`)."""
SOURCE_ZONES = ("bf", "tapped", "new", "gy", "exile", "perms", "lands", "creatures", "artifacts")
"""Where the source of an ability on the stack was, or went, as its cost was paid."""


@dataclass(frozen=True)
class Pending:
    """An object of the stack: what is left to do when it resolves (`TurnTree.resout`)."""

    side: str
    name: str
    obj: tuple[Any, ...]
    read: bool = True


@dataclass
class Act:
    """Something I may do with the stack as it is: a move of the net, `times` in a row, or a counterspell."""

    key: str
    name: str
    steps: tuple[Step, ...] = ()
    counter: str | None = None
    times: int = 1


@dataclass
class Weighed:
    """What passing and acting are worth on a few deals, the other player answering when it is worth it."""

    passing: float
    after: tuple[Act, int] | None = None
    """What passing leaves me to do later, and once how many objects have resolved."""
    acts: list[tuple[float, Act]] = field(default_factory=list)
    wins: bool = False
    """The stack wins as it is, on each deal."""


def _aimed(ways: list[Transition], item: Mapping[str, Any], cards: Mapping[str, str]) -> list[Transition]:
    """The ways on the target the object has, when the net tells them apart."""
    at = {cards.get(str(t.get("instanceId")), "") for t in (item.get("targets") or {}).values()
          if isinstance(t, Mapping) and t.get("instanceId")} - {""}
    names = {n for card in at for n in _names(card)}
    hit = [t for t in ways if names & set(_names(str(t.provenance.get("target") or "").split("+")[0]))]
    return hit or ways


def _paid(tree: TurnTree, way: Transition, rule: Mapping[str, Any]) -> Transition:
    """An activated ability once its cost is paid: only what it does is left. Its source was tapped, sacrificed or
    discarded as it was activated, and what it was counted among with it."""
    effect: Transition = tree.coupe(way)[1]
    side, card = str(way.side), str(way.card)
    mine = {f"{z}:{side}" for z in SOURCE_ZONES} | {f"{z}:{side}:{card}" for z in SOURCE_ZONES}
    life = {(c.get("amount") or {}).get("value") for c in rule.get("costs") or [] if isinstance(c, Mapping) and c.get("kind") == "payLife"}
    source = any(p in mine for p, _ in effect.inputs)
    outputs = [(p, w) for p, w in effect.outputs if not (source and p in mine) and
               not (p == f"lifeLost:{side}" and w.constant() in life)]
    return replace(effect, inputs=[(p, w) for p, w in effect.inputs if p not in mine], outputs=outputs)


def _rule_index(item: Mapping[str, Any]) -> int | None:
    rule = item.get("abilityRule")
    rules = ((item.get("card") or {}).get("definition") or {}).get("rules") or []
    return next((i for i, r in enumerate(rules) if r == rule), None) if isinstance(rule, Mapping) else None


def _ways(tree: TurnTree, marking: Mapping[str, float], item: Mapping[str, Any], side: str) -> list[tuple[Transition, Transition]]:
    """The net's moves that may be this object, each with what it has left to do."""
    name = str(((item.get("card") or {}).get("definition") or {}).get("name") or "")
    names = set(_names(name))
    mine = [t for t in tree.net.transitions.values() if t.side == side and names & set(_names(str(t.card or "")))]
    kind = item.get("abilityKind")
    if not kind:
        casts = [t for t in mine if t.kind == "cast"]
        casts += [t for (player, card), t in tree.lance.items() if player == side and names & set(_names(card)) and t not in casts]
        return [(t, tree.coupe(t)[1]) for t in casts]
    index = _rule_index(item)
    if index is None:
        return []
    if kind == "activatedAbility":
        return [(t, _paid(tree, t, item["abilityRule"])) for t in mine if t.kind == "activate" and t.provenance.get("ability") == index]
    places = {f"trig:{side}:{t.card}:{index}" for t in mine}
    out = []
    for t in mine:
        if t.kind != "trigger" or not (waits := [p for p, _ in t.inputs if p in places]):
            continue
        if tree.net.enabled({**marking, waits[0]: marking.get(waits[0], 0.0) + 1}, t):
            out.append((t, replace(t, id=f"{t.id}~stack", inputs=[a for a in t.inputs if a[0] != waits[0]], urgent=False)))
    return out


def read_stack(tree: TurnTree, marking: Mapping[str, float], raw: Mapping[str, Any], me: str) -> list[Pending] | None:
    """The objects of the stack, the next to resolve first; None when one of the opponent's says nothing that is read
    (what it does could change everything). One of mine that is not read does nothing: what I have is not overstated."""
    seats = [str(p.get("id")) for p in raw.get("players") or [] if isinstance(p, Mapping)]
    cards = {str(c.get("instanceId")): str((c.get("definition") or {}).get("name") or "") for p in raw.get("players") or []
             for zone in ("battlefield", "graveyard", "exile", "hand") for c in p.get(zone) or [] if isinstance(c, Mapping)}
    tree.root = marking
    known: dict[str, Pending | None] = {}
    out = []
    for item in reversed(raw.get("stack") or []):
        side = "me" if str(item.get("controller")) == me else "opponent"
        name = str(((item.get("card") or {}).get("definition") or {}).get("name") or "?")
        key = repr((side, name, item.get("abilityKind"), item.get("abilityRule"), item.get("targets")))
        if key not in known:
            known[key] = _read(tree, marking, item, side, name, seats, me, cards)
        found = known[key]
        if found is None:
            return None
        out.append(found)
    return out


def _read(tree: TurnTree, marking: Mapping[str, float], item: Mapping[str, Any], side: str, name: str,
          seats: Sequence[str], me: str, cards: Mapping[str, str]) -> Pending | None:
    kind = {"triggeredAbility": "trigger", "activatedAbility": "activate"}.get(str(item.get("abilityKind") or ""), "cast")
    ways = _ways(tree, marking, item, side)
    kept = _aimed([t for t, _ in ways], item, cards)
    found = []
    for way, effect in ways:
        if way not in kept:
            continue
        obj = ("effet", way, effect)
        try:
            found.append((tree.note(marking, tree.resout(marking, obj), side), way.id, obj))
        except (KeyError, ValueError):
            continue
    if found:
        return Pending(side, name, max(found, key=lambda x: x[:2])[2])
    says = told(item, seats)
    if not says.does and not says.whole:
        if side != "me":
            return None
    elif not says.whole and side != "me":
        return None
    sides = {seat: "me" if seat == me else "opponent" for seat in seats}
    places = {"loseLife": "lifeLost", "gainLife": "lifeGained", "drawCards": "drawReq"}
    outputs: list[tuple[str, Any]] = [(f"{places[what]}:{sides[seat]}", const(n)) for (what, seat), n in says.does.items() if n > 0]
    move = Transition(f"stack:{side}:{name}:{item.get('abilityKind')}", kind, side, name, name, outputs=outputs)
    return Pending(side, name, ("effet", move, move), read=says.whole)


def _again(tree: TurnTree, m: Mapping[str, float], act: Act) -> tuple[Any, Any] | None:
    """My move announced and paid from this position: the position, and what it has left to do. None: not possible."""
    last = act.steps[-1].transition
    for steps, _ in tree.coups_rapides("me", m):
        if steps[-1].transition == last:
            paid, obj = tree.paye(m, steps)
            return None if paid is None else (paid, obj)
    return None


def play_out(tree: TurnTree, root: Mapping[str, float], deal: Any, objects: Sequence[Pending], act: Act | None,
             later: int = 0) -> tuple[Any, Any] | None:
    """The position and the libraries' order once the stack is empty: `later` objects resolve, I act, the rest
    resolves. None when the act is not possible by then."""
    m, order = tree.melange(root, deal)
    objs = [p.obj for p in objects]
    turn = tree.e.where(root)[0]
    tree.root = root
    if objs and (act is None or later) and objects[0].side != "me":
        # passing is letting this one resolve: I may still answer the next ones
        m = tree.pioche(tree.resout(m, objs[0]), order)
        rest, first = objs[1:], 1
    else:
        rest, first = objs, 0
    done_first = max(0, later - first)
    m = tree.pile(m, rest[:done_first], root, order)
    rest = rest[done_first:]
    if act is not None and tree.e.result(m, "me") is None:
        if act.counter is not None:
            m2 = _countered(tree, root, m, act.counter, rest[0], turn) if rest else None
            if m2 is None:
                return None
            m, rest = m2, rest[1:]
        else:
            mine: list[Any] = []
            for _ in range(act.times):
                done = _again(tree, m, act)
                if done is None:
                    if mine:
                        break
                    return None
                m = done[0]
                mine.append(done[1])
            rest = [*reversed(mine), *rest]
    return tree.pile(m, rest, root, order), order


def _countered(tree: TurnTree, root: Mapping[str, float], m: Mapping[str, float], card: str, obj: Any, turn: str) -> Any:
    paid = tree.facon(m, "me", card, turn)
    if paid is None or not tree.vise("me", card, obj[1]):
        return None
    tax = tree.contres["me"][card]["taxe"]
    payer = tree.taxe(paid, "opponent", tax) if tax else None
    if payer is not None:
        return tree.resout(payer, obj)
    return tree.parole_contre("opponent", paid, tree.lance["me", card], obj, root, 1)


def _enough(tree: TurnTree, root: Mapping[str, float], objects: Sequence[Pending], act: Act) -> int:
    """How many times in a row the move must be made for the stack to win, nobody answering; 1 when no number does.
    It is counted as long as each one adds something of its own."""
    def resolved(m: Any, objs: Sequence[Any]) -> Any:
        for obj in objs:
            m = tree.resout(m, obj)
        return m

    m: Any = dict(root)
    mine: list[Any] = []
    alone = tree.loin(root, m, "me")
    while True:
        tree.e.check()
        done = _again(tree, m, act)
        if done is None:
            return 1
        m = done[0]
        mine.insert(0, done[1])
        own = resolved(m, mine)
        if (tree.e.result(resolved(own, [p.obj for p in objects]), "me") or 0) > 0:
            return len(mine)
        value = tree.loin(root, own, "me")
        if value <= alone + 1e-6:
            return 1
        alone = value


def boundaries(objects: Sequence[Pending]) -> list[int]:
    """After how many objects acting may be worth something else: where a run of like objects ends."""
    return [i for i in range(1, len(objects) + 1) if i == len(objects) or objects[i].obj is not objects[i - 1].obj]


def weigh(tree: TurnTree, root: Mapping[str, float], objects: Sequence[Pending], acts: Sequence[Act],
          deals: Sequence[Any]) -> Weighed:
    """Passing and each act, on these deals. An act counts when it beats passing, whatever I may do later included."""
    def worth(act: Act | None, later: int = 0) -> tuple[float, bool] | None:
        total, won = 0.0, True
        for deal in deals:
            found = play_out(tree, root, deal, objects, act, later)
            if found is None:
                return None
            total += tree.loin(root, found[0], "me")
            won = won and (tree.e.result(found[0], "me") or 0) > 0
        return total / len(deals), won

    whole = worth(None)
    assert whole is not None
    out = Weighed(whole[0], wins=whole[1])
    if out.wins:
        return out
    for act in acts:
        if act.counter is None and (times := _enough(tree, root, objects, act)) > 1:
            act = replace(act, times=times)
        now = worth(act)
        if now is None:
            continue
        out.acts.append((now[0], act))
        if act.counter is None and now[0] > out.passing + LEAST_GAIN:
            for later in boundaries(objects):
                then = worth(act, later)
                if then is not None and then[0] > out.passing:
                    out.passing, out.after = then[0], (act, later)
    out.acts = sorted((a for a in out.acts if a[0] > out.passing + LEAST_GAIN), key=lambda a: -a[0])
    return out


def nothing_new(objects: Sequence[Pending]) -> bool:
    """Whether the stack brings nothing to choose from that is not known yet: each object is read, none draws or
    finds a card."""
    return all(p.read and not any("Req:" in place for place, _ in p.obj[2].outputs) for p in objects if len(p.obj) > 2)


def seen_on(objects: Sequence[Pending]) -> str:
    """The stack in words: "x19 Name, Other"."""
    return ", ".join(f"{name} x{n}" if n > 1 else name for name, n in Counter(p.name for p in objects).items())

"""Dead transitions: the ones no marking reachable from a position can ever enable.

The net is built from the decks, so it holds transitions for every kind of either list: combat
pairs, keyword sets and target variants of creatures that may never reach the battlefield in this
game. They never fire, but the relaxed heuristic and the move generators still read them.

`closure` is an over-approximate reachability over places. A transition may fire once every
place it needs a token from (an input or read whose weight is a positive constant) is markable,
and then every place it outputs is markable, and every place it transfers to once the
transfer's source is. Guards, inhibitions (`Unless`),
variable weights, the generic mana cost and token removal are ignored, so the closure only grows
the set of fireable transitions: a transition outside it can never fire from the seeds, by any
sequence. Dropping it changes no enabled set, firing or settle on any reachable marking, so a
proof or a disproof in the pruned net is one in the full net.

Hidden cards are seeds too (`hidden_seeds`): while a player's library holds cards, every card
place of that library may be marked (a draw the net cannot see yet, G68/G104), and while a hand
holds more cards than the ones named, every card place of that hand (the opponent's hidden hand,
which `AndOrSearch.hypotheses` may put a card into).

`prune(net, markings)` returns the pruned net (a shallow copy sharing places, cards and kinds)
and the closed place set. A later position whose seeds are all inside that set reaches nothing
new (the set is closed), so the same pruned net serves it (`covers`). The decoder can pass every
snapshot of a game as the seeds.
"""

from __future__ import annotations

import copy
from collections import defaultdict
from collections.abc import Iterable, Mapping

from .numbers import Numbers
from .pace import breathe
from .petri import PetriNet, Transition
from .petri_net import Moves


def _needs(t: Transition) -> set[str]:
    return {place for place, weight in [*t.inputs, *t.reads] if (weight.constant() or 0.0) > 0}


def hidden_seeds(net: PetriNet, marking: Mapping[str, float]) -> set[str]:
    """Card places a hidden card may mark: each `lib:<p>:<card>` while p's library holds cards,
    each `hand:<p>:<card>` while p's hand holds more cards than the named ones."""
    out: set[str] = set()
    for player in net.players:
        lib, hand = f"lib:{player}:", f"hand:{player}:"
        library = marking.get(f"lib:{player}", 0.0) > 0
        named = sum(v for k, v in marking.items() if k.startswith(hand))
        hidden_hand = marking.get(f"hand:{player}", 0.0) > named
        if not library and not hidden_hand:
            continue
        for place in net.places:
            if library and place.startswith(lib) or hidden_hand and place.startswith(hand):
                out.add(place)
    return out


def seeds(net: PetriNet, markings: Iterable[Mapping[str, float]]) -> set[str]:
    """The places marked in any of `markings`, and the ones their hidden cards may mark."""
    out: set[str] = set()
    for marking in markings:
        out |= {place for place, v in marking.items() if v > 0}
        out |= hidden_seeds(net, marking)
    return out


def closure(net: PetriNet, marked: Iterable[str]) -> tuple[set[str], set[str]]:
    """(the transitions that may fire, the places that may be marked) from the `marked` places,
    guards and inhibitions ignored (the module's docstring)."""
    missing: dict[str, int] = {}
    waiting: dict[str, list[str]] = defaultdict(list)
    ready: list[str] = []
    for tid, t in net.transitions.items():
        breathe()
        needs = _needs(t)
        missing[tid] = len(needs)
        for place in needs:
            waiting[place].append(tid)
        if not needs:
            ready.append(tid)
    reached: set[str] = set()
    stack: list[str] = []
    for place in marked:
        if place not in reached:
            reached.add(place)
            stack.append(place)
    live: set[str] = set()
    moved: dict[str, list[str]] = defaultdict(list)  # a live transfer's target, until its source is markable

    def mark(place: str) -> None:
        if place not in reached:
            reached.add(place)
            stack.append(place)

    while stack or ready:
        while stack:
            place = stack.pop()
            for tid in waiting.get(place, ()):
                missing[tid] -= 1
                if missing[tid] == 0:
                    ready.append(tid)
            for target in moved.pop(place, ()):
                mark(target)
        while ready:
            tid = ready.pop()
            live.add(tid)
            t = net.transitions[tid]
            for place, _ in t.outputs:
                mark(place)
            for source, target in t.transfers:
                if source in reached:
                    mark(target)
                else:
                    moved[source].append(target)
    return live, reached


def pruned(net: PetriNet, live: set[str]) -> PetriNet:
    """A copy of `net` with only the `live` transitions. Places, cards, kinds and the builder's
    tables are shared (the reader may add places to the full net later); the caches built from
    the transitions start empty, and the copy gets its own kernel. `full` is the net it was
    pruned from, which the reader reads a position through."""
    out = copy.copy(net)
    out.transitions = Moves({tid: t for tid, t in net.transitions.items() if tid in live})
    if net.transitions.numbers is not None:
        out.transitions.numbers = Numbers(out)
    out.resolvers = {place: [t for t in steps if t.id in live] for place, steps in net.resolvers.items()}
    out._urgent = (-1, [])
    out._anchors = {}
    out.kernel = None
    out.full = net.full or net  # the reader reads the full net (`marking_from_decision`)
    return out


class Pruned:
    """A net pruned for some positions: the pruned net, the full net's transition count it was
    pruned from, and the closed set of places it may reach."""

    def __init__(self, base: PetriNet, markings: Iterable[Mapping[str, float]], *, strangers: bool = False) -> None:
        self.base = base
        self.size = len(base.transitions)
        live, self.reached = closure(base, seeds(base, markings))
        self.net = pruned(base, live)
        self.dropped = self.size - len(live)
        self._felt: set[str] | None = None
        """With `strangers`: every place some move of the full net needs or moves tokens from. A place
        outside it (a card the net does not know, in play) enables nothing, so `covers` allows it."""
        if strangers:
            self._felt = {place for t in base.transitions.values() for place in _needs(t)}
            self._felt |= {source for t in base.transitions.values() for source, _ in t.transfers}

    def covers(self, marking: Mapping[str, float]) -> bool:
        """The full net has not grown and every seed of `marking` is inside the closed place set:
        nothing outside the pruned net can fire from it."""
        if len(self.base.transitions) != self.size:
            return False
        outside = seeds(self.base, [marking]) - self.reached
        return not outside or self._felt is not None and self._felt.isdisjoint(outside)


def prune(net: PetriNet, markings: Iterable[Mapping[str, float]], *, strangers: bool = False) -> Pruned:
    """The net with the transitions none of `markings` (one search root, or every snapshot of a
    game for the decoder) can ever fire dropped."""
    return Pruned(net, markings, strangers=strangers)

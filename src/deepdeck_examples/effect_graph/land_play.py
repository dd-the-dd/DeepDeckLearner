"""Land engines: the land-deck play-out, and every line evaluated with it.

The line odds count one land a turn and one card a turn. Land decks break both rules with primitives
the graph carries: extra land drops (`landDrops`: Exploration each turn, Summer Bloom this turn), lands
put from hand at end of turn (Manabond: a triggered hand -> lands move, the rest of the hand discarded),
reveal-until and reveal-N-take-the-lands digs (Treasure Hunt, Mulch, Winding Way), draws, a land that
puts an instant or sorcery from the graveyard on top of the library when it enters (Mystic Sanctuary:
the dig is drawn again next turn; "enters untapped" is read from its replacement's condition), a land
that becomes a copy of another without entering (Thespian's Stage) next to a land whose threat waits for
its own counters to be gone (Dark Depths), and a payoff that needs N land names (Field of the Dead).
The cards are read from the graph by those primitives, never by name.

An exact chain over (hand, library, battlefield) was tried first: its state space explodes (a 61-card
list with ten card classes loses 43 % of the probability mass by turn 4 at a 1e-5 pruning threshold).
So `LandPlay.play` plays one library order out turn by turn with a fixed greedy policy and returns its
`Trace`: per turn, the cards usable (seen, drawn or dug, minus the ones discarded or milled), how many
lands can be in play (in play at the start of the turn plus its land drops), the lands and names on the
battlefield, the copy combo's and the names payoff's turns.

`LandEngine` keeps one trace per library order (the orders are shared by every line: common random
numbers) and evaluates a line's exact predicate (`LineModel.possible`) on it, with the trace's cards and
land count. A line's first turn is the better of the one-land-a-turn play and the engine play (the
pilot chooses), so an engine never makes a line slower. Every number it gives is `monteCarlo`.

The policy, each turn: assemble the copy combo as soon as the mana is there; play the land that lets an
uncast land engine (extra drops, the end-step dump) be cast now, else the land that completes the copy
combo, else Field of the Dead, else a new name that gives mana now; cast extra-drop spells, then digs,
then the end-of-turn accelerator; at end of turn put the lands from hand onto the battlefield if the
accelerator is out (with two lands or more in hand, or nothing else to cast). A rebuy puts back the best
engine spell in the graveyard (a dig first). It keeps every opening seven (no mulligan).
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .cast_profile import matches, parse_cost
from .cast_report import card_condition, card_effect
from .line_odds import SEED, DeckView, LineModel, cost_key, first_possible
from .line_sim import spend

ACTIONS = ("drops", "bloom", "reveal", "take", "draw", "dump")
ENGINE = ("drops", "bloom", "dump", "reveal", "take")
"""The primitives that make a deck's land play an engine (a plain draw does not)."""
LAND_COUNT = {"drops", "bloom", "dump"}
REBUY = ("reveal", "take", "bloom", "draw", "drops")
SAMPLES = 3000
TRACE_HORIZON = 10
"""Turns a trace is played out: the lethal horizon."""
MAX_CACHE = 20000


def _value(quantity: Any, default: int = 1) -> int:
    if isinstance(quantity, Mapping) and quantity.get("kind") == "integer":
        return int(quantity.get("value", default))
    if isinstance(quantity, Mapping) and quantity.get("kind") == "minimum":
        values = [int(o["value"]) for o in quantity.get("operands") or [] if o.get("kind") == "integer"]
        return min(values) if values else default
    return default


def card_behaviour(graph: Mapping[str, Any], side: str, name: str) -> dict[str, Any]:
    """What a card does for the land play-out, read from its edges."""
    nodes = {n["id"]: n for n in graph["nodes"]}
    hand, lands, drops = f"res:{side}:hand", f"res:{side}:lands", f"res:{side}:landDrops"
    found: dict[str, dict[str, Any]] = {}
    copy_costs: dict[str, int] = {}
    for edge in graph["edges"]:
        if edge["side"] != side or (edge.get("provenance") or {}).get("card") != name:
            continue
        quantity = edge.get("quantity") or {}
        via = nodes.get(str(edge.get("via")), {})
        source = nodes.get(str(edge.get("from")), {}).get("abilityType") or via.get("abilityType")
        if edge["type"] == "produces" and edge["to"] == hand and source in {"triggeredAbility", "activatedAbility"}:
            continue  # a creature's trigger or activation (Borborygmos, Griselbrand) is not a spell to cast
        if edge["type"] == "produces" and edge["to"] == drops:
            found.setdefault("drops" if edge.get("perTurn") else "bloom", {"amount": _value(quantity)})
        elif edge["type"] == "moves" and edge["from"] == hand and edge["to"] == lands \
                and via.get("abilityType") == "triggeredAbility":
            found.setdefault("dump", {})
        elif edge["type"] == "moves" and edge["from"] == f"res:{side}:graveyard" \
                and edge["to"] == f"res:{side}:library" and edge.get("position") == "top":
            found.setdefault("rebuy", {"filter": edge.get("filter"), "untapped": bool(via.get("entersUntapped"))})
        elif edge["type"] == "produces" and edge["to"] == hand and quantity.get("kind") == "revealUntil" \
                and "track" not in quantity:
            found.setdefault("reveal", {"amount": int(quantity.get("count", 1)), "stop": quantity.get("stop")})
        elif edge["type"] == "produces" and edge["to"] == hand and quantity.get("kind") == "revealTake":
            found.setdefault("take", {"amount": _value(quantity.get("count"), 0), "take": quantity.get("take"),
                                      "cap": _value(quantity["atMost"]) if quantity.get("atMost") else None})
        elif edge["type"] == "produces" and edge["to"] == hand and quantity.get("kind") == "integer" \
                and "filter" not in edge and not edge.get("impulse"):
            found.setdefault("draw", {"amount": _value(quantity)})
        elif edge["type"] == "copies":
            found.setdefault("copier" if edge.get("entering") else "enabler", {"ability": edge["from"]})
        elif edge["type"] == "consumes" and edge["from"] == f"res:{side}:mana" and edge.get("manaCost"):
            copy_costs[edge["to"]] = int(parse_cost(edge["manaCost"])["total"])
    if "enabler" in found:
        found["enabler"]["cost"] = copy_costs.get(found["enabler"]["ability"], 0)
    if "reveal" in found and any(
            (e.get("provenance") or {}).get("card") == name and e["side"] == side and e["type"] == "produces"
            and e["to"] != hand and (e.get("quantity") or {}).get("kind") == "revealUntil" for e in graph["edges"]):
        # The other revealed cards are exiled or binned (Spoils of the Vault): a tutor, not a dig for lands.
        del found["reveal"]
    condition = card_condition(graph, f"{side}:{name}")
    power = card_effect(graph, nodes, f"{side}:{name}")["power"]
    return {
        "actions": found,
        "gate": bool(condition and condition["kind"] == "counterGate" and power > 0),
        "names": condition["atLeast"] if condition and condition["kind"] == "distinctLandNames" else None,
    }


def _usable(seen: Counter[str], lost: Counter[str]) -> Counter[str]:
    """`seen - lost`, fast when nothing was lost."""
    if not lost or not any(lost.values()):
        return Counter(seen)
    return seen - lost


@dataclass
class Trace:
    """One library order played out with the deck's land engines; index t - 1 is turn t."""

    visible: list[Counter[str]]
    """Cards usable on turn t (after its draw): seen, drawn or dug, not discarded or milled."""
    after: list[Counter[str]]
    """The same at the end of turn t (digs and dumps of that turn included)."""
    caps: list[int]
    """Lands that can be in play on turn t: on the battlefield at its start plus its land drops."""
    lands: list[int]
    """Lands on the battlefield at the end of turn t."""
    names: list[int]
    marit: int | None = None
    """The turn the copy combo makes its threat."""
    field: int | None = None
    """The turn the land-names payoff is active."""
    rebuys: int = 0

    def without(self, cards: Iterable[str]) -> Trace:
        """The trace with these cards blanked, when they play no part in the engine."""
        gone = set(cards)

        def drop(counts: Counter[str]) -> Counter[str]:
            return Counter({k: v for k, v in counts.items() if k not in gone})

        return Trace([drop(c) for c in self.visible], [drop(c) for c in self.after], self.caps, self.lands,
                     self.names, self.marit, self.field, self.rebuys)


class LandPlay:
    """The play-out for one deck: `play(order)` gives one `Trace`, `run(horizon, on_the_play)` the laws."""

    def __init__(self, graph: Mapping[str, Any], side: str, deck: DeckView) -> None:
        self.deck = deck
        self.behaviour = {name: card_behaviour(graph, side, name) for name in deck.copies if name in deck.cards}
        self.costs = {name: cost_key(deck.cards[name]["profile"]["cost"]) for name in self.behaviour}
        self.gates = {n for n, b in self.behaviour.items() if b["gate"]}
        self.enablers = {n: b["actions"]["enabler"]["cost"] for n, b in self.behaviour.items()
                         if "enabler" in b["actions"] and n in deck.lands}
        self.copiers = {n for n, b in self.behaviour.items() if "copier" in b["actions"] and n in deck.lands}
        self.fields = {n: b["names"] for n, b in self.behaviour.items() if b["names"] and n in deck.lands}
        self.spells = {n: next(a for a in ACTIONS if a in b["actions"]) for n, b in self.behaviour.items()
                       if n not in deck.lands and any(a in b["actions"] for a in ACTIONS)}
        self.by_action = [(a, sorted(n for n, x in self.spells.items() if x == a)) for a in ACTIONS]
        self.rebuyers = {n: b["actions"]["rebuy"] for n, b in self.behaviour.items()
                         if "rebuy" in b["actions"] and n in deck.lands}
        self.sorceries = {n for n, c in deck.cards.items()
                          if "Instant" in str(c.get("typeLine", "")) or "Sorcery" in str(c.get("typeLine", ""))}
        self.untapped_with = {n: ((c.get("profile") or {}).get("mana") or {}).get("untappedWith")
                              for n, c in deck.cards.items() if n in deck.lands}
        self._matches: dict[tuple[str, str], bool] = {}

    @property
    def combo(self) -> bool:
        return bool(self.gates and self.enablers)

    def used_cards(self) -> dict[str, list[str]]:
        """The deck's cards by the primitive the play-out uses them for."""
        out: dict[str, list[str]] = {}
        for name, action in sorted(self.spells.items()):
            out.setdefault(action, []).append(name)
        for key, names in (("gate", self.gates), ("copyEnabler", self.enablers), ("copier", self.copiers),
                           ("namesPayoff", self.fields), ("rebuy", self.rebuyers)):
            if names:
                out[key] = sorted(names)
        return out

    def _match(self, name: str, where: Any) -> bool:
        key = (name, str(where))
        if key not in self._matches:
            self._matches[key] = name in self.deck.cards and matches(self.deck.cards[name], where)
        return self._matches[key]

    def enters_tapped(self, name: str, in_play: Sequence[str]) -> bool:
        if name not in self.deck.tapped:
            return False
        condition = self.untapped_with.get(name)
        if not condition:
            return True
        return sum(1 for n in in_play if self._match(n, condition.get("where"))) < int(condition.get("atLeast", 0))

    # -- one game --------------------------------------------------------------------------

    def play(self, order: Sequence[str], horizon: int = TRACE_HORIZON, on_the_play: bool = True,
             hand_size: int = 7) -> Trace:
        deck = self.deck
        hand = Counter(order[:hand_size])
        seen = Counter(hand)
        lost: Counter[str] = Counter()
        grave: Counter[str] = Counter()
        stack: list[str] = []
        top = hand_size
        played: list[list[Any]] = []  # [name, turn entered, copied name]
        extra = 0
        dumper = False
        trace = Trace([], [], [], [], [])

        def next_card() -> str | None:
            nonlocal top
            if stack:
                return stack.pop()
            if top < len(order):
                card = order[top]
                top += 1
                seen[card] += 1
                return card
            return None

        def draw(n: int = 1) -> None:
            for _ in range(n):
                card = next_card()
                if card is not None:
                    hand[card] += 1

        def names() -> set[str]:
            return {copy or name for name, _, copy in played}

        def enter(name: str, turn: int) -> bool:
            """Put a land onto the battlefield; True when it enters untapped."""
            in_play = [copy or n for n, _, copy in played]
            copy = None
            if name in self.copiers and played:
                enabler = next((p[2] or p[0] for p in played if (p[2] or p[0]) in self.enablers), None)
                copy = enabler or max((p[2] or p[0] for p in played), key=lambda n: len(deck.lands.get(n, ())))
            untapped = not self.enters_tapped(name, in_play)
            played.append([name, turn, copy])
            rebuy = self.rebuyers.get(name)
            if rebuy and (untapped or not rebuy["untapped"]):
                options = [c for c, k in grave.items() if k > 0 and c in self.spells and self._match(c, rebuy["filter"])]
                if options:
                    card = min(options, key=lambda c: (REBUY.index(self.spells[c]) if self.spells[c] in REBUY else 9, c))
                    grave[card] -= 1
                    if lost[card] > 0:
                        lost[card] -= 1
                    stack.append(card)
                    trace.rebuys += 1
            return untapped

        def to_grave(card: str, milled: bool) -> None:
            if card in self.sorceries:
                grave[card] += 1
            if milled:
                lost[card] += 1

        for turn in range(1, horizon + 1):
            if turn > 1 or not on_the_play:
                draw()
            drops = 1 + extra
            trace.visible.append(_usable(seen, lost))
            trace.caps.append(len(played) + drops)
            pool = [u for name, _, copy in played for u in deck.lands.get(copy or name, ())]
            spent_enablers = 0
            while True:
                in_play = [copy or name for name, _, copy in played]
                ready = sum(1 for name, t, copy in played if (copy or name) in self.enablers
                            and not (name in self.copiers and t == turn)) - spent_enablers
                if self.combo and trace.marit is None and any(n in self.gates for n in in_play) and ready > 0:
                    cost = min(self.enablers.values())
                    if len(pool) >= cost + 1:  # its activation, and the copy land taps itself
                        pool = sorted(pool, key=len)[cost + 1:]
                        spent_enablers += 1
                        trace.marit = turn
                        continue
                land = self._land(hand, in_play, pool, dumper) if drops > 0 else None
                if land is not None:
                    hand[land] -= 1
                    drops -= 1
                    if enter(land, turn) and land not in self.copiers:
                        pool += list(deck.lands.get(land, ()))
                    continue
                spell = self._spell(hand, pool, drops, dumper)
                if spell is None:
                    break
                pool = spend(self.costs[spell], pool) or []
                hand[spell] -= 1
                to_grave(spell, False)
                action = self.spells[spell]
                detail = self.behaviour[spell]["actions"][action]
                if action == "drops":
                    extra += detail["amount"]
                    drops += detail["amount"]
                elif action == "bloom":
                    drops += detail["amount"]
                elif action == "dump":
                    dumper = True
                elif action == "draw":
                    draw(detail["amount"])
                elif action == "reveal":
                    found = 0
                    while found < detail["amount"]:
                        seen_card = next_card()
                        if seen_card is None:
                            break
                        hand[seen_card] += 1
                        stops = seen_card not in deck.cards or self._match(seen_card, detail.get("stop"))
                        found += 1 if stops else 0
                elif action == "take":
                    room = detail["cap"] if detail.get("cap") is not None else detail["amount"]
                    looked = [c for c in (next_card() for _ in range(detail["amount"])) if c is not None]
                    for seen_card in sorted(looked, key=lambda n: n not in deck.lands):
                        if room > 0 and self._match(seen_card, detail.get("take")):
                            hand[seen_card] += 1
                            room -= 1
                        else:
                            to_grave(seen_card, True)
            if dumper:
                in_hand = [n for n in hand.elements() if n in deck.lands]
                castable = sum(k for n, k in hand.items() if n in self.spells and k > 0)
                # Hold the dump one turn while a dig for lands in hand can be cast next turn (the lands in
                # play plus next turn's land drop): the dump discards the hand, the dig would fill it.
                untapped = [u for name, _, copy in played for u in deck.lands.get(copy or name, ())]
                if in_hand:  # next turn's land drop, from the hand
                    best: list[str] = []
                    for n in in_hand:
                        if len(deck.lands.get(n, ())) > len(best):
                            best = list(deck.lands.get(n, ()))
                    untapped += best
                dig_next = turn < TRACE_HORIZON and any(
                    k > 0 and self.spells.get(n) in {"reveal", "take"} and spend(self.costs[n], list(untapped)) is not None
                    for n, k in hand.items())
                if in_hand and not dig_next and (len(in_hand) >= 2 or not castable):
                    for name in in_hand:
                        hand[name] -= 1
                        enter(name, turn)
                    for name in list(hand.elements()):
                        to_grave(name, True)
                    hand.clear()
            current = names()
            if trace.field is None and any((p[2] or p[0]) in self.fields for p in played) \
                    and len(current) >= min(self.fields.values()):
                trace.field = turn
            trace.after.append(_usable(seen, lost))
            trace.lands.append(len(played))
            trace.names.append(len(current))
        return trace

    def _land(self, hand: Counter[str], in_play: Sequence[str], pool: Sequence[str], dumper: bool) -> str | None:
        deck = self.deck
        held = sorted(n for n, k in hand.items() if k > 0 and n in deck.lands)
        if not held:
            return None
        gate_on = any(n in self.gates for n in in_play)
        enabler_on = any(n in self.enablers for n in in_play)
        gate_known = gate_on or any(n in self.gates for n in held)
        names = set(in_play)
        waiting = [s for s, k in hand.items() if k > 0 and s in self.spells and self.spells[s] in LAND_COUNT
                   and not (self.spells[s] == "dump" and dumper) and spend(self.costs[s], list(pool)) is None]

        def enables(name: str) -> bool:
            if name in deck.tapped or name in self.copiers or not deck.lands.get(name):
                return False
            more = [*pool, *deck.lands[name]]
            return any(spend(self.costs[s], more) is not None for s in waiting)

        def rank(name: str) -> tuple[int, ...]:
            if waiting and enables(name):
                return (-1,)
            if self.combo and name in self.enablers and not enabler_on and gate_known:
                return (0,)
            if self.combo and name in self.gates and not gate_on and enabler_on:
                return (1,)
            if name in self.fields and not any(n in self.fields for n in in_play):
                return (2,)
            fresh = 0 if name not in names else 1
            untapped = 0 if name not in deck.tapped and deck.lands.get(name) else 1
            return (3, untapped, fresh, -len(deck.lands.get(name, ())))

        return min(held, key=rank)

    def _spell(self, hand: Counter[str], pool: list[str], drops: int, dumper: bool) -> str | None:
        lands_in_hand = sum(k for n, k in hand.items() if n in self.deck.lands)
        for action, names in self.by_action:
            for name in names:
                if hand[name] <= 0:
                    continue
                if action == "bloom" and lands_in_hand <= drops:
                    continue
                if action == "dump" and dumper:
                    continue
                if spend(self.costs[name], pool) is not None:
                    return name
        return None

    # -- the laws ----------------------------------------------------------------------------

    def run(self, horizon: int, on_the_play: bool, *, samples: int = SAMPLES, seed: int = SEED,
            traces: Sequence[Trace] | None = None) -> dict[str, Any]:
        """The laws by turn; `traces`: already played orders (shared with the lines)."""
        if traces is None:
            rng = random.Random(seed)
            library = [n for n, k in self.deck.copies.items() for _ in range(k)]
            played = []
            for _ in range(samples):
                rng.shuffle(library)
                played.append(self.play(library, horizon, on_the_play))
            traces = played
        n = max(1, len(traces))
        lands = [Counter[int]() for _ in range(horizon)]
        names = [Counter[int]() for _ in range(horizon)]
        marit = [0] * horizon
        field = [0] * horizon
        rebuys = 0
        for game in traces:
            rebuys += 1 if game.rebuys else 0
            for t in range(horizon):
                lands[t][game.lands[t]] += 1
                names[t][game.names[t]] += 1
                if game.marit is not None and game.marit <= t + 1:
                    marit[t] += 1
                if game.field is not None and game.field <= t + 1:
                    field[t] += 1

        def law(counter: Counter[int]) -> list[float]:
            top = max(counter, default=0)
            return [round(counter.get(k, 0) / n, 4) for k in range(top + 1)]

        return {
            "method": "monteCarlo",
            "samples": len(traces),
            "lands": [law(c) for c in lands],
            "names": [law(c) for c in names],
            "maritLage": [round(m / n, 4) for m in marit] if self.combo else None,
            "field": [round(f / n, 4) for f in field] if self.fields else None,
            "rebuys": round(rebuys / n, 4) if self.rebuyers else None,
            "cards": self.used_cards(),
        }


class LandEngine:
    """A deck's land engines over library orders: one trace per order, every line evaluated on it."""

    def __init__(self, graph: Mapping[str, Any], side: str, deck: DeckView, on_the_play: bool) -> None:
        self.play_out = LandPlay(graph, side, deck)
        self.deck = deck
        self.on_the_play = on_the_play
        used = self.play_out.used_cards()
        self.active = any(k in used for k in ENGINE)
        self.cards = sorted({c for k in (*ENGINE, "rebuy") for c in used.get(k, [])})
        self._cache: dict[tuple[Any, ...], Trace] = {}
        self._temp: dict[tuple[Any, ...], Trace] = {}
        self._orders: dict[tuple[int, int], list[list[str]]] = {}
        self._curves: dict[tuple[Any, ...], list[float]] = {}

    def relevant(self, cards: Iterable[str]) -> bool:
        """Whether blanking these cards needs the orders played out again: an engine spell or a land the
        play-out treats apart (copy combo, names payoff, rebuy). A plain land keeps each order's trace minus
        that card (its copies no longer count among the lands seen)."""
        play = self.play_out
        special = set(play.gates) | set(play.enablers) | play.copiers | set(play.fields) | set(play.rebuyers)
        return any(c in play.spells or c in special for c in cards)

    def trace(self, order: Sequence[str], *, cache: bool = True, hand_size: int = 7, temporary: bool = False) -> Trace:
        """The order's trace. `cache`: keep it (the shared orders); `temporary`: keep it in a bounded side cache
        (a changed order replayed turn after turn, then dropped)."""
        key = (hand_size, *order)
        found = self._cache.get(key) or self._temp.get(key)
        if found is None:
            found = self.play_out.play(order, TRACE_HORIZON, self.on_the_play, hand_size)
            if temporary:
                if len(self._temp) >= MAX_CACHE:
                    self._temp.clear()
                self._temp[key] = found
            elif cache:
                self._cache[key] = found
        return found

    def orders(self, samples: int, seed: int = SEED) -> list[list[str]]:
        key = (samples, seed)
        if key not in self._orders:
            rng = random.Random(seed)
            library = [n for n, k in self.deck.copies.items() for _ in range(k)]
            out = []
            for _ in range(samples):
                rng.shuffle(library)
                out.append(list(library))
            self._orders[key] = out
        return self._orders[key]

    def first(self, model: LineModel, trace: Trace, until: int, goal: Sequence[str] = ()) -> int | None:
        """First turn the line is online in this trace (the engine play only)."""
        delay = model.delay
        best: int | None = None
        prev = model.capped([0] * len(model.classes))
        for turn in range(1, min(until, len(trace.caps)) - delay + 1):
            new = model.capped(model.counts_of(trace.visible[turn - 1]))
            caps = (trace.caps[turn - 2] if turn > 1 else 0, trace.caps[turn - 1])
            if model.possible(turn, prev, new, caps):
                best = turn + delay
                break
            prev = new
        if goal and goal[0] in self.play_out.gates and trace.marit is not None and trace.marit + delay <= until:
            best = min(best or trace.marit + delay, trace.marit + delay)
        return best

    def names_first(self, trace: Trace, payoff: str, until: int) -> int | None:
        if payoff in self.play_out.fields and trace.field is not None and trace.field <= until:
            return trace.field
        return None

    def combined(self, model: LineModel, order: Sequence[str], until: int, goal: Sequence[str] = (),
                 natural: int | None = None, trace: Trace | None = None) -> int | None:
        """The better of one land a turn (`natural`, computed when not given) and the engine play."""
        if natural is None:
            natural = first_possible(model, order, until, self.on_the_play)
        engine = self.first(model, trace or self.trace(order), until, goal)
        return min((t for t in (natural, engine) if t is not None), default=None)

    def curve(self, model: LineModel, horizon: int, samples: int, goal: Sequence[str] = (), *,
              exact: Sequence[float] | None = None, names: bool = False) -> list[float]:
        """P(online by T), T = 1..horizon, with the engines.

        `exact`: the line's one-land-a-turn curve; the result is that exact curve plus the engine's gain
        measured on the shared orders (P(better of the two by T) - P(one land a turn by T), same samples:
        a control variate, so the sampling noise is only the gain's). `names`: a land-names condition, the
        trace's own turn (every engine of the deck plays for it)."""
        key = (model.groups, horizon, samples, tuple(goal), names, tuple(exact or ()))
        if key in self._curves:
            return self._curves[key]
        both = [0] * horizon
        alone = [0] * horizon
        orders = self.orders(samples)
        for order in orders:
            trace = self.trace(order)
            natural: int | None = None
            if names:
                turn = self.names_first(trace, goal[0], horizon)
            else:
                natural = first_possible(model, order, horizon, self.on_the_play)
                boosted = self.first(model, trace, horizon, goal)
                turn = min((t for t in (natural, boosted) if t is not None), default=None)
            for hits, t in ((both, turn), (alone, natural)):
                if t is not None and t <= horizon:
                    for k in range(t - 1, horizon):
                        hits[k] += 1
        n = max(1, len(orders))
        if exact is not None and not names:
            out = [round(min(1.0, max(e, e + (b - a) / n)), 4) for e, b, a in zip(exact, both, alone, strict=True)]
        else:
            out = [round(b / n, 4) for b in both]
        self._curves[key] = out
        return out

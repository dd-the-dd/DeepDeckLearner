"""Land-deck play-out: lands in play, land names, a copy combo and a name condition, turn by turn.

The line search counts one land a turn. Land decks break that rule with
primitives the graph now carries: extra land drops (`landDrops`: Exploration
each turn, Summer Bloom this turn), lands put from hand at end of turn
(Manabond), reveal-until and reveal-N-take-the-lands digs (Treasure Hunt,
Mulch, Winding Way), draws, a land that becomes a copy of another without
entering (Thespian's Stage) next to a land whose threat waits for its own
counters to be gone (Dark Depths), and a payoff that needs N land names
(Field of the Dead). The cards are read from the graph by those primitives,
never by name.

An exact chain over (hand, library, battlefield) was tried first: its state
space explodes (a 61-card list with ten card classes loses 43 % of the
probability mass by turn 4 at a 1e-5 pruning threshold, and takes minutes at
1e-7 by turn 3). So this extends the labelled Monte Carlo of `line_sim`
(same seed, same `spend` for the mana) with those primitives and records the
laws by turn; every number it gives is marked `monteCarlo`. Each single dig
still has its exact law in `distributions`.

The policy, each turn: assemble the copy combo as soon as the mana is there;
play the land that completes it, else Field of the Dead, else a new name that
gives mana now; cast extra-drop spells, then digs, then the end-of-turn
accelerator; at end of turn put the lands from hand onto the battlefield if
the accelerator is out (with two lands or more in hand, or nothing else to
cast). It keeps every opening seven (no mulligan).
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from .cast_profile import matches, parse_cost
from .cast_report import card_condition, card_effect
from .line_odds import SEED, DeckView, cost_key
from .line_sim import spend

ACTIONS = ("drops", "bloom", "reveal", "take", "draw", "dump")
SAMPLES = 3000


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
        if edge["type"] == "produces" and edge["to"] == drops:
            found.setdefault("drops" if edge.get("perTurn") else "bloom", {"amount": _value(quantity)})
        elif edge["type"] == "moves" and edge["from"] == hand and edge["to"] == lands \
                and nodes.get(str(edge.get("via")), {}).get("abilityType") == "triggeredAbility":
            found.setdefault("dump", {})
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
    condition = card_condition(graph, f"{side}:{name}")
    power = card_effect(graph, nodes, f"{side}:{name}")["power"]
    return {
        "actions": found,
        "gate": bool(condition and condition["kind"] == "counterGate" and power > 0),
        "names": condition["atLeast"] if condition and condition["kind"] == "distinctLandNames" else None,
    }


class LandPlay:
    """The play-out for one deck; `run(horizon, on_the_play)` gives the laws by turn."""

    def __init__(self, graph: Mapping[str, Any], side: str, deck: DeckView) -> None:
        self.deck = deck
        self.behaviour = {name: card_behaviour(graph, side, name) for name in deck.copies}
        self.costs = {name: cost_key(deck.cards[name]["profile"]["cost"]) for name in deck.copies}
        self.gates = {n for n, b in self.behaviour.items() if b["gate"]}
        self.enablers = {n: b["actions"]["enabler"]["cost"] for n, b in self.behaviour.items()
                         if "enabler" in b["actions"] and n in deck.lands}
        self.copiers = {n for n, b in self.behaviour.items() if "copier" in b["actions"] and n in deck.lands}
        self.fields = {n: b["names"] for n, b in self.behaviour.items() if b["names"] and n in deck.lands}
        self.spells = {n: next(a for a in ACTIONS if a in b["actions"]) for n, b in self.behaviour.items()
                       if n not in deck.lands and any(a in b["actions"] for a in ACTIONS)}

    @property
    def combo(self) -> bool:
        return bool(self.gates and self.enablers)

    def used_cards(self) -> dict[str, list[str]]:
        """The deck's cards by the primitive the play-out uses them for."""
        out: dict[str, list[str]] = {}
        for name, action in sorted(self.spells.items()):
            out.setdefault(action, []).append(name)
        for key, names in (("gate", self.gates), ("copyEnabler", self.enablers), ("copier", self.copiers),
                           ("namesPayoff", self.fields)):
            if names:
                out[key] = sorted(names)
        return out

    # -- one game --------------------------------------------------------------------------

    def play(self, order: Sequence[str], horizon: int, on_the_play: bool, hand_size: int = 7
             ) -> dict[str, Any]:
        deck = self.deck
        hand = Counter(order[:hand_size])
        top = hand_size
        played: list[list[Any]] = []  # [name, turn entered, copied name]
        extra = 0
        dumper = False
        lands_by_turn: list[int] = []
        names_by_turn: list[int] = []
        marit = field = None

        def draw(n: int = 1) -> None:
            nonlocal top
            for _ in range(n):
                if top < len(order):
                    hand[order[top]] += 1
                    top += 1

        def names() -> set[str]:
            return {copy or name for name, _, copy in played}

        def enter(name: str, turn: int) -> None:
            copy = None
            if name in self.copiers and played:
                enabler = next((p[2] or p[0] for p in played if (p[2] or p[0]) in self.enablers), None)
                copy = enabler or max((p[2] or p[0] for p in played), key=lambda n: len(deck.lands.get(n, ())))
            played.append([name, turn, copy])

        for turn in range(1, horizon + 1):
            if turn > 1 or not on_the_play:
                draw()
            drops = 1 + extra
            pool = [u for name, t, copy in played for u in deck.lands.get(copy or name, ())
                    if not ((copy or name) in deck.tapped and t == turn) and not (name in self.copiers and t == turn)]
            spent_enablers = 0
            while True:
                in_play = [copy or name for name, _, copy in played]
                ready = sum(1 for name, t, copy in played if (copy or name) in self.enablers
                            and not (name in self.copiers and t == turn)) - spent_enablers
                if self.combo and marit is None and any(n in self.gates for n in in_play) and ready > 0:
                    cost = min(self.enablers.values())
                    enabler_units = 1
                    if len(pool) >= cost + enabler_units:
                        pool = sorted(pool, key=len)[cost + enabler_units:]
                        spent_enablers += 1
                        marit = turn
                        continue
                land = self._land(hand, in_play) if drops > 0 else None
                if land is not None:
                    hand[land] -= 1
                    drops -= 1
                    enter(land, turn)
                    if land not in deck.tapped and land not in self.copiers:
                        pool += list(deck.lands.get(land, ()))
                    continue
                spell = self._spell(hand, pool, drops, dumper)
                if spell is None:
                    break
                pool = spend(self.costs[spell], pool) or []
                hand[spell] -= 1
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
                    while top < len(order) and found < detail["amount"]:
                        seen = order[top]
                        top += 1
                        hand[seen] += 1
                        found += 1 if matches(deck.cards[seen], detail.get("stop")) else 0
                elif action == "take":
                    looked = list(order[top:top + detail["amount"]])
                    top += len(looked)
                    room = detail["cap"] if detail.get("cap") is not None else len(looked)
                    for seen in sorted(looked, key=lambda n: n not in deck.lands):
                        if room > 0 and matches(deck.cards[seen], detail.get("take")):
                            hand[seen] += 1
                            room -= 1
            if dumper:
                in_hand = [n for n in hand.elements() if n in deck.lands]
                castable = sum(k for n, k in hand.items() if n in self.spells)
                if in_hand and (len(in_hand) >= 2 or not castable):
                    for name in in_hand:
                        enter(name, turn)
                    hand.clear()
            current = names()
            if field is None and any((p[2] or p[0]) in self.fields for p in played) \
                    and len(current) >= min(self.fields.values()):
                field = turn
            lands_by_turn.append(len(played))
            names_by_turn.append(len(current))
        return {"lands": lands_by_turn, "names": names_by_turn, "marit": marit, "field": field}

    def _land(self, hand: Counter[str], in_play: Sequence[str]) -> str | None:
        deck = self.deck
        held = sorted(n for n, k in hand.items() if k > 0 and n in deck.lands)
        if not held:
            return None
        gate_on = any(n in self.gates for n in in_play)
        enabler_on = any(n in self.enablers for n in in_play)
        gate_known = gate_on or any(n in self.gates for n in held)
        names = set(in_play)

        def rank(name: str) -> tuple[int, ...]:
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
        for action in ACTIONS:
            for name in sorted(n for n, a in self.spells.items() if a == action and hand[n] > 0):
                if action == "bloom" and lands_in_hand <= drops:
                    continue
                if action == "dump" and dumper:
                    continue
                if spend(self.costs[name], pool) is not None:
                    return name
        return None

    # -- the laws ----------------------------------------------------------------------------

    def run(self, horizon: int, on_the_play: bool, *, samples: int = SAMPLES, seed: int = SEED) -> dict[str, Any]:
        rng = random.Random(seed)
        library = [n for n, k in self.deck.copies.items() for _ in range(k)]
        lands = [Counter[int]() for _ in range(horizon)]
        names = [Counter[int]() for _ in range(horizon)]
        marit = [0] * horizon
        field = [0] * horizon
        for _ in range(samples):
            rng.shuffle(library)
            game = self.play(library, horizon, on_the_play)
            for t in range(horizon):
                lands[t][game["lands"][t]] += 1
                names[t][game["names"][t]] += 1
                if game["marit"] is not None and game["marit"] <= t + 1:
                    marit[t] += 1
                if game["field"] is not None and game["field"] <= t + 1:
                    field[t] += 1

        def law(counter: Counter[int]) -> list[float]:
            top = max(counter, default=0)
            return [round(counter.get(k, 0) / samples, 4) for k in range(top + 1)]

        return {
            "method": "monteCarlo",
            "samples": samples,
            "lands": [law(c) for c in lands],
            "names": [law(c) for c in names],
            "maritLage": [round(m / samples, 4) for m in marit] if self.combo else None,
            "field": [round(f / samples, 4) for f in field] if self.fields else None,
            "cards": self.used_cards(),
        }

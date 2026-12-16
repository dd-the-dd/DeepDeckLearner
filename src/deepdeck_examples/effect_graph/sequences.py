"""Land sequences: when a land-names payoff (Field of the Dead) comes online, and through what chain.

Everything is read from the graph's resource edges, through `land_play`'s classification of the
deck. That classification has no card names:

- **diggers** put lands into the hand ("reveal" until a nonland, "take" the lands of the top N);
- **accelerators** turn lands in hand into lands in play: extra land drops ("drops"), a spell of
  extra drops ("bloom"), or all the lands in hand at once ("dump");
- the **payoff** is active at N distinct land names ("namesPayoff").

`chain` writes the resulting resource chain, with the exact law of each dig. `payoff_turns`
plays the deck's own shuffles out (`land_play`, a labelled Monte Carlo). `given_hand` conditions
on an opening hand by rejection, `without` blanks a group of cards, and `opening_odds` gives the
exact chance of a starting combination.
"""

from __future__ import annotations

import math
import random
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .line_odds import SEED

ACCELERATORS = ("drops", "bloom", "dump")
DIGGERS = ("reveal", "take")
BLANK = "(blank)"


def roles(search: Any) -> dict[str, list[str]]:
    """The deck's cards by land-engine role, as `land_play` read them from the graph."""
    used = search.land_engine().play_out.used_cards()
    out = {"accelerators": sorted({c for k in ACCELERATORS for c in used.get(k, [])}),
           "diggers": sorted({c for k in DIGGERS for c in used.get(k, [])}),
           "payoff": sorted(used.get("namesPayoff", [])),
           "rebuy": sorted(used.get("rebuy", []))}
    return out


def chain(search: Any, digs: Sequence[Mapping[str, Any]]) -> list[str]:
    """The resource chain in words, with the means of the exact dig laws."""
    play = search.land_engine().play_out
    used = play.used_cards()
    lines = []
    for law in digs:
        lines.append(f"{law['card']} → +{law['mean']:g} lands in hand on average (P(≥ 2) "
                     f"{round(100 * law['atLeast'].get('2', 0))}%, P(≥ 3) {round(100 * law['atLeast'].get('3', 0))}%)")
    if used.get("dump"):
        lines.append(f"{' / '.join(used['dump'])} → every land in hand onto the battlefield at end of turn")
    if used.get("drops") or used.get("bloom"):
        lines.append(f"{' / '.join(sorted(set(used.get('drops', []) + used.get('bloom', []))))} → extra land drops")
    for name, need in sorted(play.fields.items()):
        lines.append(f"lands in play with {need} different names → {name} active: a token for each land after")
    for name in used.get("rebuy", []):
        lines.append(f"{name} → a dig back on top of the library → drawn again")
    return lines


def payoff_turns(search: Any, orders: Iterable[Sequence[str]]) -> list[int | None]:
    engine = search.land_engine()
    return [engine.trace(order, cache=False).field for order in orders]


def curve(turns: Sequence[int | None], horizon: int) -> list[float]:
    n = max(1, len(turns))
    return [round(sum(1 for t in turns if t is not None and t <= turn) / n, 4) for turn in range(1, horizon + 1)]


def shuffles(search: Any, samples: int, seed: int = SEED) -> list[list[str]]:
    orders: list[list[str]] = search.land_engine().orders(samples, seed)
    return orders


def given_hand(search: Any, cards: Sequence[str], samples: int, seed: int = SEED, hand_size: int = 7) -> list[list[str]]:
    """Shuffles whose opening hand holds each of `cards` (rejection sampling, same seed)."""
    rng = random.Random(seed)
    library = [n for n, k in search.deck.copies.items() for _ in range(k)]
    out: list[list[str]] = []
    tries = 0
    while len(out) < samples and tries < 400 * samples:
        tries += 1
        rng.shuffle(library)
        hand = library[:hand_size]
        if all(c in hand for c in cards):
            out.append(list(library))
    return out


def without(orders: Iterable[Sequence[str]], cards: Iterable[str]) -> list[list[str]]:
    """The same shuffles with these cards blanked (they do nothing, the deck keeps its size)."""
    gone = set(cards)
    return [[BLANK if c in gone else c for c in order] for order in orders]


def opening_odds(copies: Mapping[str, int], groups: Sequence[Sequence[str]], size: int, hand: int = 7) -> float:
    """Exact P(the opening hand holds at least one card of each group), groups disjoint."""
    counts = [sum(copies.get(c, 0) for c in group) for group in groups]
    rest = size - sum(counts)
    total = 0.0

    def walk(i: int, taken: int, ways: int) -> None:
        nonlocal total
        if i == len(counts):
            if taken <= hand:
                total += ways * math.comb(rest, hand - taken)
            return
        for k in range(1, min(counts[i], hand - taken) + 1):
            walk(i + 1, taken + k, ways * math.comb(counts[i], k))

    walk(0, 0, 1)
    return total / math.comb(size, hand)


# -- hand-size finishers --------------------------------------------------------------------------


def hand_finishers(search: Any) -> list[str]:
    """Cards whose damage to the opponent counts the cards in their caster's hand (Spiraling Embers)."""
    side = search.side
    found = set()
    for edge in search.graph["edges"]:
        quantity = edge.get("quantity") or {}
        zone = (quantity.get("zone") or {}).get("kind")
        if (edge["side"] == side and edge["type"] == "targets" and edge["to"] == f"res:{other(side)}:life"
                and quantity.get("kind") == "countCards" and zone == "hand"):
            found.add(str((edge.get("provenance") or {}).get("card")))
    return sorted(found & set(search.deck.copies))


def hand_guards(search: Any) -> list[str]:
    """Cards that lift the maximum hand size (Reliquary Tower)."""
    side = search.side
    return sorted({str((e.get("provenance") or {}).get("card")) for e in search.graph["edges"]
                   if e["side"] == side and e["type"] == "enables" and e["to"] == f"perm:{side}:noMaximumHandSize"}
                  & set(search.deck.copies))


def other(side: str) -> str:
    return "opponent" if side == "me" else "me"


def hand_kill_turns(search: Any, orders: Iterable[Sequence[str]], *, life: int = 20, horizon: int = 8,
                    mulligan_for: Sequence[str] = (), max_mulligans: int = 0,
                    damage: Any = None, finishers: Sequence[str] | None = None,
                    rebuy: bool = True) -> list[int | None]:
    """The turn a hand-size finisher deals `life` damage, per shuffle (no opponent, colours ignored).

    Policy: play the hand-size guard first, other lands until the finisher is castable, cast land
    digs whenever possible (their reveal or take read from the graph), keep every other card;
    discard down to seven at end of turn unless a guard is in play. A rebuy land (Mystic Sanctuary)
    is played when it would enter untapped with a dig in the graveyard: the dig goes back on top
    (`rebuy=False` plays it as a plain land). `mulligan_for`: take London
    mulligans, up to `max_mulligans`, until one of these cards is in the seven (the extra cards go
    to the bottom, lands first). `damage(hand)` and `finishers` override the graph's reading (a what-if for
    an effect the IR does not carry yet)."""
    from .line_odds import cost_total

    play = search.land_engine().play_out
    deck = search.deck
    finishers = list(finishers) if finishers is not None else hand_finishers(search)
    guards = set(hand_guards(search))
    diggers = {n for n, a in play.spells.items() if a in {"reveal", "take"}}
    cost = {n: cost_total(search.cost(n)) for n in set(finishers) | diggers}
    need = max((cost[f] for f in finishers), default=0)
    out: list[int | None] = []
    for order in orders:
        order = list(order)
        mulligans = 0
        if mulligan_for:
            rng = random.Random(hash(tuple(order[:10])) & 0xFFFF)
            while mulligans < max_mulligans and not any(c in order[:7] for c in mulligan_for):
                rng.shuffle(order)
                mulligans += 1
        hand = order[:7]
        top = 7
        for _ in range(mulligans):  # bottom the extra cards, lands first
            worst = next((c for c in hand if c in deck.lands), hand[-1])
            hand.remove(worst)
        lands: list[str] = []
        grave: list[str] = []
        kill = None
        for turn in range(1, horizon + 1):
            if (turn > 1 or not search.on_the_play) and top < len(order):
                hand.append(order[top])
                top += 1
            held = [c for c in hand if c in deck.lands]
            pick = next((c for c in held if c in guards and c not in lands), None)
            if pick is None and grave and rebuy:
                pick = next((c for c in held if c in play.rebuyers and not play.enters_tapped(c, lands)
                             and any(play._match(g, play.rebuyers[c]["filter"]) for g in grave)), None)
            waiting = [c for c in held if c in play.rebuyers] if rebuy and grave else []
            if pick is None and waiting:  # build toward the rebuy land's untapped condition
                pick = next((c for c in held if c not in play.rebuyers
                             and any(not play.enters_tapped(w, [c] * 3) for w in waiting)), None)
            if pick is None and held and len(lands) < need:
                pick = held[0]
            if pick is not None:
                hand.remove(pick)
                untapped = not play.enters_tapped(pick, lands)
                lands.append(pick)
                rebuyer = play.rebuyers.get(pick) if rebuy else None
                back = next((g for g in grave if rebuyer and play._match(g, rebuyer["filter"])), None)
                if rebuyer and back and (untapped or not rebuyer["untapped"]):
                    grave.remove(back)
                    order.insert(top, back)
            mana = len(lands)
            for name in sorted((c for c in hand if c in diggers), key=lambda n: cost[n]):
                if name not in hand or cost[name] > mana:
                    continue
                mana -= cost[name]
                hand.remove(name)
                grave.append(name)
                detail = play.behaviour[name]["actions"][play.spells[name]]
                if play.spells[name] == "reveal":
                    while top < len(order):
                        card = order[top]
                        top += 1
                        hand.append(card)
                        if card not in deck.cards or play._match(card, detail.get("stop")):
                            break
                else:
                    looked = order[top:top + detail["amount"]]
                    top += len(looked)
                    hand += [c for c in looked if play._match(c, detail.get("take"))]
            for name in finishers:
                if name in hand and cost[name] <= mana:
                    rest = list(hand)
                    rest.remove(name)
                    if (damage(rest) if damage else len(rest)) >= life:
                        kill = turn
                        break
            if kill:
                break
            if not any(g in lands for g in guards) and len(hand) > 7:
                hand = sorted(hand, key=lambda c: (c in finishers or c in diggers, c not in deck.lands))[-7:]
        out.append(kill)
    return out


# -- the names payoff as an army ----------------------------------------------------------


def payoff_token_power(search: Any) -> int:
    """Power of the token the names payoff makes for each land entering, read from the graph."""
    payoff = set(roles(search)["payoff"])
    side = search.side
    return max((int((e.get("power") or {}).get("value") or 0) for e in search.graph["edges"]
                if e["side"] == side and e["type"] == "produces" and e.get("token")
                and e["to"] == f"res:{side}:creatures" and (e.get("provenance") or {}).get("card") in payoff),
               default=0)


def army_kill_turns(search: Any, orders: Iterable[Sequence[str]], *, life: int = 20) -> list[int | None]:
    """The turn the payoff's tokens have dealt `life` combat damage, per shuffle: no opponent, no
    blocker. One token for each land entering once the payoff is active; on the turn it turns on,
    only the lands past the seventh name count; a token attacks from the next turn on. One payoff
    copy counted: a second one in play doubles the tokens (a lower bound)."""
    engine = search.land_engine()
    power = payoff_token_power(search)
    out: list[int | None] = []
    for order in orders:
        trace = engine.trace(order, cache=False)
        if trace.field is None or power <= 0:
            out.append(None)
            continue
        need = min(engine.play_out.fields.values())
        army = dealt = 0
        kill = None
        for turn in range(1, len(trace.lands) + 1):
            dealt += army * power
            if dealt >= life:
                kill = turn
                break
            if turn >= trace.field:
                entered = trace.lands[turn - 1] - (trace.lands[turn - 2] if turn > 1 else 0)
                if turn == trace.field:
                    before = trace.names[turn - 2] if turn > 1 else 0
                    entered = max(0, entered - max(0, need - before))
                army += entered
        out.append(kill)
    return out

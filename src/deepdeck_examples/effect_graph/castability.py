"""When can a route happen: a seeded Monte Carlo over the decklist, no Engine.

Each sample shuffles the deck, draws seven on the play and one card a turn,
plays one land a turn (the land-drop rule) in draw order, and taps every land
already in play (a land entering tapped waits a turn). One-shot mana (Lotus
Petal, Simian Spirit Guide) and rituals (Dark Ritual: B -> BBB) seen so far
add to that turn's pool. A route is ready on turn T when its pieces have been
seen and the pools pay it: all on turn T, or its setup (bin the card, cast the
enabler permanent) on T-1 and the rest on T.

A pitch cost (Force of Will: exile a blue card from your hand) needs another
matching card still in hand: the cards seen but the routed copy and its pieces,
minus `spent_by(T)` of them cast before (one a turn from T2; the first ones seen,
which is a uniform pick by exchangeability).
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .cast_profile import LAND_COLORS, matches, subtypes

TURNS = 10
SAMPLES = 250
SEED = 20261211
RELIABLE = 0.8
ANY = "WUBRG"


def spent_by(turn: int) -> int:
    """Cards I cast from hand before my turn `turn`: one a turn from turn 2 (the land drop aside)."""
    return max(0, turn - 1)


@dataclass
class TurnState:
    seen: Counter[str]
    units: list[str]
    lands: list[str]
    fetches: int


@dataclass
class Sample:
    turns: list[TurnState] = field(default_factory=list)
    order: list[str] = field(default_factory=list)
    """The library order the sample draws from."""
    given: Counter[str] = field(default_factory=Counter)
    """Cards put in hand on top of the draws (castability given the pieces)."""


def can_pay(cost: Mapping[str, Any], units: Sequence[str], rituals: int = 0, extra_generic: int = 0) -> bool:
    """Pay coloured pips with the most constrained sources first, then generic."""
    pool = list(units)
    for _ in range(rituals):
        black = sorted((u for u in pool if "B" in u), key=len)
        if not black:
            break
        pool.remove(black[0])
        pool += ["B", "B", "B"]
    pips = sorted(cost["pips"].items(), key=lambda kv: sum(kv[0] in u for u in pool))
    for color, count in pips:
        for _ in range(count):
            options = sorted((u for u in pool if color in u), key=len)
            if not options:
                return False
            pool.remove(options[0])
    return bool(len(pool) >= int(cost["generic"]) + extra_generic)


def _add(a: Mapping[str, Any], b: Mapping[str, Any] | None) -> dict[str, Any]:
    if not b:
        return dict(a)
    pips = dict(a["pips"])
    for color, n in b["pips"].items():
        pips[color] = pips.get(color, 0) + n
    return {"generic": a["generic"] + b["generic"], "pips": pips, "total": a["total"] + b["total"]}


def fetch_colors(cards: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """Fetch land name -> the colours of the deck's lands it can find ("" for none)."""
    land_types = {
        t: "".join(sorted({LAND_COLORS[x] for x in subtypes(str(c.get("typeLine") or "")) if x in LAND_COLORS}))
        for c in cards for t in subtypes(str(c.get("typeLine") or "")) if c["profile"]["isLand"]
    }
    return {
        c["name"]: "".join(sorted({ch for t in c["profile"]["mana"]["fetch"] for ch in land_types.get(t, "")}))
        for c in cards if c["profile"]["isLand"] and c["profile"]["mana"].get("fetch")
    }


class Simulator:
    def __init__(
        self,
        cards: Sequence[Mapping[str, Any]],
        *,
        samples: int = SAMPLES,
        turns: int = TURNS,
        seed: int = SEED,
        deny_land: Callable[[Mapping[str, Any]], bool] | None = None,
        land_accelerators: Sequence[Mapping[str, Any]] = (),
        assume_accelerators: bool = False,
    ) -> None:
        """`cards`: graph card entries (name, typeLine, profile, copies)."""
        self.by_name = {c["name"]: c for c in cards}
        self.deck = [c["name"] for c in cards for _ in range(int(c.get("copies", 1)))]
        self.turns = turns
        self.deny_land = deny_land
        self.accelerators = list(land_accelerators)
        self.assume_accelerators = assume_accelerators
        self.fetch_colors = fetch_colors(cards)
        self.spell_mana = {
            c["name"]: c["profile"]["mana"] for c in cards
            if not c["profile"]["isLand"] and c["profile"].get("mana")
        }
        self.permanent = {c["name"]: bool(c["profile"]["permanent"]) for c in cards}
        rng = random.Random(seed)
        self.samples = [self._sample(rng) for _ in range(samples)]

    def profile(self, name: str) -> Mapping[str, Any]:
        profile: Mapping[str, Any] = self.by_name[name]["profile"]
        return profile

    def _land_units(self, name: str) -> list[str]:
        if name in self.fetch_colors:
            return [self.fetch_colors[name] or "C"]
        return list(self.profile(name)["mana"]["units"])

    def _sample(self, rng: random.Random) -> Sample:
        order = list(self.deck)
        rng.shuffle(order)
        sample = Sample(order=order)
        played: list[tuple[str, int]] = []
        hand_lands: list[str] = []
        for turn in range(1, self.turns + 1):
            seen = Counter(order[: min(len(order), 6 + turn)])
            new = order[6 + turn - 1] if turn > 1 and 6 + turn - 1 < len(order) else None
            if turn == 1:
                hand_lands = [n for n in order[:7] if self.profile(n)["isLand"]]
            elif new is not None and self.profile(new)["isLand"]:
                hand_lands.append(new)
            if hand_lands:
                played.append((hand_lands.pop(0), turn))
            lands = [name for name, _ in played]
            if self.accelerators and turn > 1:
                previous = sample.turns[-1]
                for acc in self.accelerators:
                    if (previous.seen[acc["card"]] or self.assume_accelerators) and can_pay(acc["mana"], previous.units):
                        lands += hand_lands
                        break
            if self.deny_land is not None and turn >= 2:
                for i, name in enumerate(lands):
                    if self.deny_land(self.by_name[name]):
                        lands = lands[:i] + lands[i + 1:]
                        break
            units: list[str] = []
            for name in lands:
                entered = next((t for n, t in played if n == name), 0)
                if self.profile(name)["mana"].get("tapped") and entered == turn:
                    continue
                units += self._land_units(name)
            fetches = sum(1 for n in lands if n in self.fetch_colors)
            sample.turns.append(TurnState(seen, units, lands, fetches))
        return sample

    # -- one turn ---------------------------------------------------------------

    def _extras(self, state: TurnState, exclude: Counter[str]) -> tuple[list[str], int]:
        units: list[str] = []
        rituals = 0
        for name, mana in self.spell_mana.items():
            available = state.seen[name] - exclude[name]
            if available <= 0:
                continue
            if mana["kind"] == "oneShot":
                units += [ANY if u == "*" else u for u in mana["units"]] * available
            elif mana["kind"] == "ritual":
                rituals += available
        return units, rituals

    def _pieces_ok(self, state: TurnState, needed: Counter[str]) -> bool:
        return all(state.seen[name] >= n for name, n in needed.items())

    def pitch_in_hand(self, where: Mapping[str, Any], sample: Sample, turn: int, card: str,
                      needed: Counter[str]) -> bool:
        """Another card matching `where` still in hand on `turn`: the cards seen but the ones the route
        uses (the routed copy, its pieces), the first `spent_by(turn)` of the rest cast before."""
        uses = needed | Counter({card: 1})
        given = sample.given - uses
        uses -= sample.given
        others = list(sample.order[: min(len(sample.order), 6 + turn)])
        for name in uses.elements():
            if name in others:
                others.remove(name)
        hand = others[spent_by(turn):] + list(given.elements())
        return any(matches(self.by_name[name], where) for name in set(hand))

    def ready(self, route: Mapping[str, Any], sample: Sample, turn: int, start: str, tax: int = 0) -> bool:
        state = sample.turns[turn - 1]
        card = str(route["card"])
        needed: Counter[str] = Counter(route.get("pieces") or [])
        kind = route["routeKind"]
        if kind == "landDrop":
            return card in state.lands or (start == "hand" and bool(state.lands))
        if start == "graveyard" and route.get("start") != "graveyard":
            return False
        if route.get("start") == "hand" and start != "hand":
            needed[card] += 1
        units, rituals = self._extras(state, needed)
        pool = state.units + units
        deploy = route["deploy"]
        if route.get("pitch") is not None and not self.pitch_in_hand(route["pitch"], sample, turn, card, needed):
            return False
        if route.get("returnLand") is not None and not any(
            matches(self.by_name[n], route["returnLand"]) or (n in self.fetch_colors and "U" in self.fetch_colors[n])
            for n in state.lands
        ):
            return False
        extra = 0
        if route.get("delve"):
            spells = sum(n for name, n in sample.turns[max(0, turn - 2)].seen.items() if not self.permanent[name])
            extra = -min(deploy["generic"], state.fetches + max(0, spells - 1))
        if not self._pieces_ok(state, needed):
            return False
        setup = route.get("setup")
        setup_cost = setup["mana"] if setup else None
        if kind == "reanimation" and start != "graveyard":
            return self._binned(route, sample, turn, start, needed, deploy, setup_cost, tax)
        total = _add(deploy, setup_cost)
        if setup is None:
            return can_pay(total, pool, rituals, extra + tax)
        if can_pay(total, pool, rituals, tax):
            return True
        if turn < 2 or not self._pieces_ok(sample.turns[turn - 2], Counter({setup["card"]: 1})):
            return False
        before = sample.turns[turn - 2]
        b_units, b_rituals = self._extras(before, Counter())
        assert setup_cost is not None
        return can_pay(setup_cost, before.units + b_units, b_rituals) and can_pay(deploy, state.units, 0, tax)

    def _binned(self, route: Mapping[str, Any], sample: Sample, turn: int, start: str, needed: Counter[str],
                deploy: Mapping[str, Any], setup: Mapping[str, Any] | None, tax: int) -> bool:
        state = sample.turns[turn - 1]
        card = str(route["card"])
        for binner in route.get("binners") or []:
            pieces = Counter(needed)
            pieces[binner["card"]] += 1
            if binner["kind"] == "outlet" and start != "hand":
                pieces[card] += 1
            if binner["kind"] == "search" and start == "hand" and int(self.by_name[card].get("copies", 1)) < 2:
                continue  # the only copy is in hand: a search cannot find it
            if not self._pieces_ok(state, pieces):
                continue
            first = _add(binner["mana"], setup)
            units, rituals = self._extras(state, pieces)
            if can_pay(_add(first, deploy), state.units + units, rituals, tax):
                return True
            if turn >= 2:
                before = sample.turns[turn - 2]
                if self._pieces_ok(before, Counter({binner["card"]: 1})):
                    b_units, b_rituals = self._extras(before, Counter())
                    if can_pay(first, before.units + b_units, b_rituals) and can_pay(deploy, state.units + units, rituals, tax):
                        return True
        return False

    # -- curves -----------------------------------------------------------------

    def curve(self, route: Mapping[str, Any], *, start: str = "library", tax: int = 0) -> list[float]:
        """P(route ready by turn T) for T = 1..turns."""
        counts = [0] * self.turns
        pieces: Counter[str] = Counter()
        if start == "given":
            # Castability given the pieces: the card, its enablers and binners are in hand.
            pieces.update(route.get("pieces") or [])
            pieces[str(route["card"])] += 1
            for binner in route.get("binners") or []:
                pieces[binner["card"]] += 1
            start = "hand"
        for sample in self.samples:
            if pieces:
                order = list(sample.order)
                for name in pieces.elements():
                    if name in order:
                        order.remove(name)  # the given copies come out of the library
                sample = Sample([TurnState(t.seen + pieces, t.units, t.lands, t.fetches) for t in sample.turns],
                                order, pieces)
            for turn in range(1, self.turns + 1):
                if self.ready(route, sample, turn, start, tax):
                    for t in range(turn - 1, self.turns):
                        counts[t] += 1
                    break
        return [round(c / len(self.samples), 3) for c in counts]

    def pieces_curve(self, route: Mapping[str, Any]) -> list[float]:
        """P(the route's other pieces, and one way to bin the card, seen by turn T)."""
        needed = Counter(route.get("pieces") or [])
        binners = [b["card"] for b in route.get("binners") or []]
        counts = [0] * self.turns
        for sample in self.samples:
            for turn, state in enumerate(sample.turns, start=1):
                if self._pieces_ok(state, needed) and (not binners or any(state.seen[b] for b in binners)):
                    for t in range(turn - 1, self.turns):
                        counts[t] += 1
                    break
        return [round(c / len(self.samples), 3) for c in counts]

    def threshold_curve(self, condition: Mapping[str, Any], card_route_curve: Sequence[float]) -> list[float]:
        """P(enough distinct land names) by turn, times the card being in play."""
        counts = [0] * self.turns
        need = int(condition.get("atLeast", 0))
        for sample in self.samples:
            for turn, state in enumerate(sample.turns, start=1):
                if len(set(state.lands)) >= need:
                    for t in range(turn - 1, self.turns):
                        counts[t] += 1
                    break
        land = [c / len(self.samples) for c in counts]
        return [round(min(a, b), 3) for a, b in zip(land, card_route_curve, strict=True)]


def reliable_turn(curve: Sequence[float], threshold: float = RELIABLE) -> int | None:
    return next((t for t, p in enumerate(curve, start=1) if p >= threshold), None)


def mean_turn(curve: Sequence[float]) -> float:
    """Expected first turn, counting never-by-the-horizon as horizon + 1."""
    previous, total = 0.0, 0.0
    for turn, p in enumerate(curve, start=1):
        total += (p - previous) * turn
        previous = p
    return round(total + (1 - previous) * (len(curve) + 1), 2)

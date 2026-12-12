"""Exact distributions of the simple card primitives, from a library composition.

Means hide the lucky draws that win games. These are the full laws:

- `hypergeometric(total, matching, draws)`: draw N, or reveal N and take the
  matching cards (Mulch, Winding Way): P(k matching among the cards).
- `reveal_until(stop, others, count)`: reveal until `count` cards match a stop
  filter (Treasure Hunt: until a nonland). The number of other cards revealed
  first follows the negative hypergeometric law:
  P(X = x) = C(x + c - 1, x) * C(M - x + K - c, K - c) / C(M + K, K)
  with K stop cards and M others. For c = 1, P(X >= k) = C(M, k) / C(M + K, k).
- `tracked_reveal_until(...)`: the tracked cards (lands) among everything a
  reveal-until puts in hand, when the tracked filter cuts across the stop one.
- `take_matching(...)`: reveal N, take the matching ones, at most `cap`.
- `quantity_distribution(quantity, library, track)`: the law of the tracked
  cards an effect-graph quantity puts in hand, or None when it has none.
- `at_least(pmf, k)`, `shift(pmf, n)` and `add(pmf_a, pmf_b)` compose them.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from math import comb
from typing import Any


def hypergeometric(total: int, matching: int, draws: int) -> list[float]:
    """P(k matching cards among `draws` cards of a library of `total`), k = 0..draws."""
    draws = max(0, min(draws, total))
    whole = comb(total, draws)
    return [comb(matching, k) * comb(total - matching, draws - k) / whole for k in range(draws + 1)]


def reveal_until(stop: int, others: int, count: int = 1) -> list[float]:
    """P(x other cards revealed before the `count`-th stop card), x = 0..others."""
    if stop < count:
        # Every card is revealed: all the others come out.
        return [0.0] * others + [1.0]
    whole = comb(others + stop, stop)
    return [comb(x + count - 1, x) * comb(others - x + stop - count, stop - count) / whole for x in range(others + 1)]


def tracked_reveal_until(stop: int, stop_tracked: int, others: int, others_tracked: int,
                         count: int = 1) -> list[float]:
    """P(t tracked cards among all the revealed ones): the others before the stops, then the stops.

    The others revealed are a uniform subset of the others (thinned hypergeometrically), the
    `min(count, stop)` stop cards a uniform subset of the stop cards.
    """
    before = reveal_until(stop, others, count)
    stops = hypergeometric(stop, stop_tracked, min(count, stop)) if stop else [1.0]
    law = [0.0] * (others_tracked + 1)
    for x, p in enumerate(before):
        if p:
            for t, q in enumerate(hypergeometric(others, others_tracked, x)):
                if q:
                    law[t] += p * q
    return add(law, stops)


def take_matching(total: int, matching: int, looked: int, cap: int | None = None) -> list[float]:
    """P(k cards taken): the matching ones among the top `looked`, at most `cap`."""
    law = hypergeometric(total, matching, looked)
    if cap is None or cap >= len(law) - 1:
        return law
    return law[:cap] + [sum(law[cap:])]


def _cap(value: Any) -> int | None:
    if isinstance(value, Mapping) and value.get("kind") == "integer":
        return int(value.get("value", 0))
    if isinstance(value, Mapping) and value.get("kind") == "minimum":
        values = [int(o["value"]) for o in value.get("operands") or [] if o.get("kind") == "integer"]
        return min(values) if values else None
    return None


def quantity_distribution(quantity: Mapping[str, Any] | None, library: Sequence[Mapping[str, Any]],
                          track: Mapping[str, Any] | None = None) -> list[float] | None:
    """The law of the `track` cards (all cards when None) an effect puts in hand.

    Exact for draw N (`integer`), reveal-until and reveal-N-take-matching; None otherwise.
    """
    from .cast_profile import matches

    if not isinstance(quantity, Mapping):
        return None
    total = len(library)
    tracked = sum(matches(c, track) for c in library) if track else total
    kind = quantity.get("kind")
    if kind == "integer":
        return hypergeometric(total, tracked, int(quantity.get("value", 0)))
    if kind == "revealUntil":
        stop_filter = quantity.get("stop") or {"kind": "any"}
        stops = [c for c in library if matches(c, stop_filter)]
        others = [c for c in library if not matches(c, stop_filter)]
        stop_tracked = sum(matches(c, track) for c in stops) if track else len(stops)
        others_tracked = sum(matches(c, track) for c in others) if track else len(others)
        return tracked_reveal_until(len(stops), stop_tracked, len(others), others_tracked,
                                    int(quantity.get("count", 1)))
    if kind == "revealTake":
        looked = _cap(quantity.get("count")) or 0
        take = quantity.get("take")
        both = sum(matches(c, take) and (not track or matches(c, track)) for c in library)
        return take_matching(total, both, looked, _cap(quantity.get("atMost")))
    return None


def at_least(pmf: Sequence[float], k: int) -> float:
    return float(sum(pmf[max(0, k):]))


def shift(pmf: Sequence[float], n: int) -> list[float]:
    """The law of X + n."""
    return [0.0] * n + list(pmf)


def add(a: Sequence[float], b: Sequence[float]) -> list[float]:
    """The law of X + Y for independent X and Y."""
    out = [0.0] * (len(a) + len(b) - 1)
    for i, p in enumerate(a):
        if p:
            for j, q in enumerate(b):
                out[i + j] += p * q
    return out


def mean(pmf: Sequence[float]) -> float:
    return float(sum(k * p for k, p in enumerate(pmf)))


def rounded(pmf: Sequence[float], digits: int = 4) -> list[float]:
    """Rounded, with the negligible tail dropped."""
    out = [round(p, digits) for p in pmf]
    while len(out) > 1 and out[-1] == 0:
        out.pop()
    return out

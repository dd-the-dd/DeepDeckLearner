"""Confirm a comparator verdict with a small paired Engine batch (subject deck vs a variant list).

    python scripts/science_bench.py run --work WORK --label e3-control --games 10 --opponent ...
    python scripts/science_bench.py run --work WORK --label e3-surgical4 --deck dimir-surgical4 ...
    python scripts/science_confirm.py --work WORK --control e3-control --variant e3-surgical4 \\
        --deck dimir-surgical4

The model's predicted change is a plain net of the comparator's numbers, in "points of games":
what our new answers take from their path (P(held) x cut), minus what their answers gain on us,
minus what our own path loses. It overlaps answers and ignores the late game: read it for its
sign and rough size only.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from science_bench import BENCH, paired_difference, sign_test, wilson  # noqa: E402

from deepdeck_examples.comparator import Deck, compare  # noqa: E402


def predicted(base: Deck, variant: Deck, them: Deck) -> float:
    def values(us: Deck) -> tuple[float, float, float]:
        found = compare(us, them, sideboard=False, top=99)  # every hit, not the top four
        ours = sum(h.value for h in found.strengths + found.blanks)
        theirs = sum(h.value for h in found.weaknesses)
        return ours, theirs, max((d.p for d in us.paths), default=0.0)

    (o0, t0, p0), (o1, t1, p1) = values(base), values(variant)
    return (o1 - o0) - (t1 - t0) + (p1 - p0)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--control", required=True, help="run label of the subject's own list")
    parser.add_argument("--variant", required=True, help="run label of the variant list")
    parser.add_argument("--deck", required=True, help="the variant list in WORK/cache/cards")
    args = parser.parse_args()

    def rows(label: str) -> list[dict[str, Any]]:
        path = args.work / "results" / f"reference.{label}.jsonl"
        return [r for r in map(json.loads, path.read_text("utf-8").splitlines()) if "error" not in r]

    def cards(deck: str) -> list[dict[str, Any]]:
        loaded: list[dict[str, Any]] = json.loads((args.work / "cache" / "cards" / f"{deck}.json").read_text("utf-8"))
        return loaded

    control, variant = rows(args.control), rows(args.variant)
    base = Deck.read(BENCH["subject"]["name"], cards(BENCH["subject"]["id"]))
    other = Deck.read(args.deck, cards(args.deck))
    for opponent in BENCH["opponents"]:
        c = {r["index"]: r["result"] for r in control if r["opponent"] == opponent["id"]}
        v = {r["index"]: r["result"] for r in variant if r["opponent"] == opponent["id"]}
        both = sorted(set(c) & set(v))
        if not both:
            continue
        diffs = [v[i] - c[i] for i in both]
        mean, low, high = paired_difference(diffs)
        better, worse = sum(d > 0 for d in diffs), sum(d < 0 for d in diffs)
        model = predicted(base, other, Deck.read(opponent["name"], cards(opponent["id"])))
        cw, vw = sum(c[i] for i in both), sum(v[i] for i in both)
        clo, chi = wilson(cw, len(both))
        vlo, vhi = wilson(vw, len(both))
        print(f"{opponent['name']}: control {cw:g}/{len(both)} [{clo:.0%}-{chi:.0%}], variant {vw:g}/{len(both)} "
              f"[{vlo:.0%}-{vhi:.0%}]; Engine change {mean:+.2f} [{low:+.2f}, {high:+.2f}] "
              f"({better} better, {worse} worse, sign p={sign_test(better, worse):.2f}); model {model:+.3f}; "
              f"model inside the Engine interval: {'yes' if low <= model <= high else 'no'}")


if __name__ == "__main__":
    main()

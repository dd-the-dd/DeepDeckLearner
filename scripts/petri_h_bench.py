"""Time the v2 effect graph's relaxed heuristic on decision states recorded by the science bench.

    python scripts/science_bench.py run --work WORK --label petri --games 5 \
        --opponent "Eldrazi Aggro" --opponent Reanimator --dump-states WORK/petri-states
    python scripts/petri_h_bench.py --work WORK --states WORK/petri-states --results WORK/results/reference.petri.jsonl

Per game: the net's build time (once per pair of lists) and the relaxation's compile time. Per
state: the marking time, h with budgets and without (the plain delete relaxation), its time, the
share of states where h = inf and the size of the relevant-card set. The Engine's time per decision
step comes from the bench rows (`engineMsPerStep`: wall time less both agents' thinking, per
decision). Writes `petri-h.json` (summary) and `petri-h-states.jsonl` next to the states.
"""

from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path
from typing import Any

from deepdeck_examples.effect_graph.petri import build_petri_net, marking_from_decision, net_summary
from deepdeck_examples.effect_graph.relaxed import Relaxation

SUBJECT = "localdeck-536c6f981a49"


def quantile(values: list[float], q: float) -> float:
    if not values:
        return math.nan
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))]


def describe(values: list[float]) -> dict[str, float]:
    return {"n": len(values), "median": round(quantile(values, 0.5), 3), "p95": round(quantile(values, 0.95), 3),
            "max": round(max(values), 3) if values else math.nan}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--states", type=Path, required=True)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--repeat", type=int, default=3, help="h timings per state (the best is kept)")
    arguments = parser.parse_args()
    cards = arguments.work / "cache" / "cards"
    subject = json.loads((cards / f"{SUBJECT}.json").read_text("utf-8"))
    rows: list[dict[str, Any]] = []
    games: list[dict[str, Any]] = []
    for path in sorted(arguments.states.glob("*.jsonl")):
        opponent_id = path.stem.split("-", 1)[1].rsplit("-", 1)[0]
        opponent = json.loads((cards / f"{opponent_id}.json").read_text("utf-8"))
        started = time.perf_counter()
        net = build_petri_net(subject, opponent)
        built = time.perf_counter() - started
        started = time.perf_counter()
        relaxations = {"budgets": Relaxation(net, "me", budgets=True), "delete": Relaxation(net, "me", budgets=False)}
        compiled = time.perf_counter() - started
        summary = net_summary(net)
        games.append({"game": path.stem, "buildMs": round(1000 * built, 1), "compileMs": round(1000 * compiled, 1),
                      "places": summary["places"], "transitions": summary["transitions"],
                      "relevantTransitions": len(relaxations["budgets"].compiled),
                      "unclassified": summary["unclassified"], "staticFamilies": summary["staticFamilies"]})
        for index, line in enumerate(path.read_text("utf-8").splitlines()):
            state = json.loads(line)
            started = time.perf_counter()
            marking = marking_from_decision(net, state, decks={"me": subject})
            marked = time.perf_counter() - started
            row: dict[str, Any] = {"game": path.stem, "index": index, "markingMs": 1000 * marked,
                                   "step": state["observation"].get("step"),
                                   "turn": state["observation"].get("turnNumber")}
            for mode, relaxation in relaxations.items():
                best = math.inf
                result = None
                for _ in range(arguments.repeat):
                    result = relaxation.evaluate(marking)
                    best = min(best, result.seconds)
                assert result is not None
                row[mode] = {"ms": 1000 * best, "h": result.h, "hmax": result.hmax, "actions": result.actions,
                             "relevant": len(result.relevant_cards), "cards": result.relevant_cards,
                             "layers": result.layers, "jumps": result.jumps}
            rows.append(row)
    engine = [json.loads(line) for line in arguments.results.read_text("utf-8").splitlines() if line.strip()]
    engine_ms = [r["engineMsPerStep"] for r in engine if "engineMsPerStep" in r]
    report: dict[str, Any] = {
        "states": len(rows), "games": games,
        "buildMs": describe([g["buildMs"] for g in games]),
        "compileMs": describe([g["compileMs"] for g in games]),
        "markingMs": describe([r["markingMs"] for r in rows]),
        "engineMsPerStep": describe(engine_ms),
        "engineGames": len(engine),
    }
    for mode in ("budgets", "delete"):
        finite = [r for r in rows if math.isfinite(r[mode]["h"])]
        report[mode] = {
            "hMs": describe([r[mode]["ms"] for r in rows]),
            "infShare": round(1 - len(finite) / max(1, len(rows)), 3),
            "h": describe([r[mode]["h"] for r in finite]),
            "actions": describe([r[mode]["actions"] for r in finite]),
            "hmax": describe([r[mode]["hmax"] for r in finite]),
            "relevantCards": describe([r[mode]["relevant"] for r in finite]),
            "layers": describe([r[mode]["layers"] for r in rows]),
        }
    out = arguments.states.parent
    (out / "petri-h.json").write_text(json.dumps(report, indent=1), "utf-8")
    with (out / "petri-h-states.jsonl").open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k != "games"}, indent=1))


if __name__ == "__main__":
    main()

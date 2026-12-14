"""Which Engine IR primitives the Learner's graph layers read, and which it skips.

Two sources, both honest about what they prove:

* **Inventory** (`--inventory`): the Engine's classified list of every IR `kind` observed in its
  compiled corpus (`docs/deepdeck-oracle-ir-classified.json` in DeepDeckEngine): kind, class,
  occurrences, example cards.
* **Readers** (static): the string literals of each `effect_graph` module. A kind named in a module
  is *mentioned* there, which means that layer branches on it; it does not prove every field is read.
* **Unmapped** (dynamic): `build_effect_graph` over compiled cards (the test fixture by default, or
  `--cards` JSON `{"cards": {name: card}}`, or `--deck` files) records the IR kinds the walker met and
  could not map. That is the proof of a gap.

Usage (from the Learner root, `PYTHONPATH=src`):

    python scripts/ir_primitive_coverage.py --inventory ../DeepDeckEngine/docs/deepdeck-oracle-ir-classified.json
    python scripts/ir_primitive_coverage.py --inventory ... --json out.json --markdown out.md
"""

from __future__ import annotations

import argparse
import ast
import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
GRAPH = ROOT / "src" / "deepdeck_examples" / "effect_graph"
FIXTURE = ROOT / "tests" / "fixtures" / "card_ir.json"

LAYERS = {
    "walker": "resource graph edges (produces / consumes / moves / reads)",
    "cast_profile": "costs, alternative costs, mana supply",
    "routes": "cast routes (hard cast, pitch, delve, reanimation, permissions)",
    "factors": "value factors: event rates, counts, conditions, cost reductions, targets, zones, states",
    "loops": "free infinite loops (state search)",
    "lethal": "lethal clock (damage, poison, mill, growth)",
    "win": "win axes",
    "cuts": "route cuts / interaction",
    "interaction": "interaction between the two decks",
    "locks": "locks",
    "quantities": "numeric expressions",
}


def literals(path: Path) -> set[str]:
    """Every string constant of a module: the IR kinds it branches on, among other strings."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)}


def readers() -> dict[str, set[str]]:
    return {name: literals(GRAPH / f"{name}.py") for name in LAYERS if (GRAPH / f"{name}.py").exists()}


def kinds_in(value: Any) -> Iterable[str]:
    if isinstance(value, Mapping):
        if isinstance(value.get("kind"), str):
            yield value["kind"]
        for item in value.values():
            yield from kinds_in(item)
    elif isinstance(value, list):
        for item in value:
            yield from kinds_in(item)


def load_cards(paths: list[Path]) -> list[Mapping[str, Any]]:
    cards: list[Mapping[str, Any]] = []
    for path in paths or [FIXTURE]:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, Mapping) and isinstance(data.get("cards"), Mapping):
            cards.extend(data["cards"].values())
        elif isinstance(data, Mapping) and isinstance(data.get("cards"), list):
            cards.extend(data["cards"])
        elif isinstance(data, list):
            cards.extend(data)
    return [c for c in cards if isinstance(c, Mapping)]


def unmapped(cards: list[Mapping[str, Any]]) -> tuple[Counter[str], Counter[str], dict[str, list[str]]]:
    """(kinds seen in the cards' rules, kinds the walker left unmapped, example cards per unmapped kind)."""
    from deepdeck_examples.effect_graph import build_effect_graph

    seen: Counter[str] = Counter()
    for card in cards:
        seen.update(set(kinds_in(card.get("rules") or [])))
    graph = build_effect_graph(cards)
    missing: Counter[str] = Counter()
    examples: dict[str, list[str]] = defaultdict(list)
    for item in graph.get("unmapped", []):
        missing[item["kind"]] += 1
        name = str((item.get("provenance") or item).get("card", ""))
        if name and name not in examples[item["kind"]] and len(examples[item["kind"]]) < 3:
            examples[item["kind"]].append(name)
    return seen, missing, examples


def report(inventory: list[Mapping[str, Any]], cards: list[Mapping[str, Any]]) -> dict[str, Any]:
    by_layer = readers()
    seen, missing, examples = unmapped(cards)
    rows = []
    names = {str(item["kind"]) for item in inventory} | set(seen)
    meta = {str(item["kind"]): item for item in inventory}
    for kind in sorted(names):
        item = meta.get(kind, {})
        layers = sorted(layer for layer, strings in by_layer.items() if kind in strings)
        rows.append({
            "kind": kind,
            "class": item.get("primaryClass", "notInInventory"),
            "engineAbilities": item.get("nativeAbilityCount", 0),
            "layers": layers,
            "sampleCards": seen.get(kind, 0),
            "unmapped": missing.get(kind, 0),
            "unmappedExamples": examples.get(kind, []),
            "engineExamples": [e.get("card") for e in (item.get("examples") or [])[:2]],
        })
    rows.sort(key=lambda r: (-int(r["engineAbilities"]), r["kind"]))
    unread = [r for r in rows if not r["layers"]]
    return {
        "layers": LAYERS,
        "summary": {
            "kinds": len(rows),
            "mentioned": len(rows) - len(unread),
            "unmentioned": len(unread),
            "unmentionedAbilities": sum(int(r["engineAbilities"]) for r in unread),
            "sampleCards": len(cards),
            "unmappedInSample": dict(missing.most_common()),
        },
        "rows": rows,
    }


def markdown(data: Mapping[str, Any]) -> str:
    s = data["summary"]
    lines = [
        "# IR primitive coverage",
        "",
        f"{s['kinds']} kinds; {s['mentioned']} mentioned by a graph layer, {s['unmentioned']} by none "
        f"({s['unmentionedAbilities']} Engine abilities contain one). Sample: {s['sampleCards']} cards.",
        "",
        "| Kind | Class | Engine abilities | Layers | Unmapped in sample |",
        "|---|---|---:|---|---|",
    ]
    for r in data["rows"]:
        gap = f"{r['unmapped']} ({', '.join(r['unmappedExamples'])})" if r["unmapped"] else ""
        lines.append(f"| `{r['kind']}` | {r['class']} | {r['engineAbilities']} | {', '.join(r['layers']) or '—'} | {gap} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--inventory", type=Path, help="DeepDeckEngine docs/deepdeck-oracle-ir-classified.json")
    parser.add_argument("--cards", type=Path, action="append", default=[], help="compiled cards JSON (default: test fixture)")
    parser.add_argument("--json", type=Path)
    parser.add_argument("--markdown", type=Path)
    parser.add_argument("--top", type=int, default=25, help="unmentioned kinds to print")
    args = parser.parse_args()
    inventory = []
    if args.inventory:
        inventory = json.loads(args.inventory.read_text(encoding="utf-8")).get("kinds", [])
    data = report(inventory, load_cards(args.cards))
    if args.json:
        args.json.write_text(json.dumps(data, indent=1), encoding="utf-8")
    if args.markdown:
        args.markdown.write_text(markdown(data), encoding="utf-8")
    s = data["summary"]
    print(f"kinds {s['kinds']}: mentioned {s['mentioned']}, unmentioned {s['unmentioned']} "
          f"({s['unmentionedAbilities']} engine abilities); sample {s['sampleCards']} cards")
    print("unmapped in sample:", s["unmappedInSample"])
    print("largest unmentioned kinds:")
    for r in [r for r in data["rows"] if not r["layers"]][: args.top]:
        print(f"  {r['kind']:<40} {r['class']:<32} {r['engineAbilities']:>5}  {', '.join(map(str, r['engineExamples']))}")


if __name__ == "__main__":
    main()

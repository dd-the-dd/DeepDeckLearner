"""Nothing a static ability gives, forbids or taxes outlives its source: every card of the test fixtures that has one is
returned to its owner's hand, and each place its presence fills must be taken back by that move. A new kind of static is
checked as soon as a fixture holds a card that has it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from deepdeck_examples.effect_graph.petri import build_petri_net

FIXTURES = Path(__file__).parent / "fixtures"
FOREST = {"name": "Forest", "typeLine": "Basic Land — Forest", "manaCost": "", "rules": []}
BEAR = {"name": "Bear", "typeLine": "Creature — Bear", "manaCost": "{1}{G}", "power": "2", "toughness": "2", "rules": []}


def _with_statics() -> dict[str, dict[str, Any]]:
    """One card per kind of modifier and presence of a condition, the first by name."""
    held: dict[str, dict[str, Any]] = {}
    for path in sorted(FIXTURES.glob("*_ir.json")):
        cards = json.loads(path.read_text(encoding="utf-8")).get("cards")
        held |= cards if isinstance(cards, dict) else {}
    seen: dict[tuple[Any, bool], str] = {}
    for name, card in sorted(held.items()):
        line = str(card.get("typeLine"))
        if not any(word in line for word in ("Creature", "Artifact", "Enchantment", "Planeswalker")) or "Land" in line:
            continue
        for rule in card.get("rules") or []:
            for modifier in (rule.get("modifiers") or []) if isinstance(rule, dict) and rule.get("kind") == "staticAbility" else []:
                seen.setdefault((modifier.get("kind"), bool(rule.get("condition"))), name)
    return {name: held[name] for name in sorted(set(seen.values()))}


BOOMERANG = json.loads((FIXTURES / "locks_ir.json").read_text(encoding="utf-8"))["cards"]["Boomerang"]
CARDS = _with_statics()


def left_behind(card: dict[str, Any]) -> list[str]:
    """The places a permanent fills as it enters that a move returning it to a hand leaves filled."""
    net = build_petri_net([card, FOREST] * 4, [BOOMERANG, BEAR, FOREST] * 4)
    name = card["name"]
    filled = {p for p, w in net.cards[f"me:{name}"]["presence"] if w.constant()}
    returns = [t for t in net.transitions.values() if t.card == "Boomerang" and any(p.startswith(f"bf:me:{name}") for p, _ in t.inputs)]
    if not returns:
        pytest.skip(f"{name} cannot be the target of this spell")
    out = set()
    for t in returns:
        back = {p for p, _ in t.inputs} | set(t.resets) | {p for p, w in t.outputs if (w.constant() or 0) < 0 or w.constant() is None}
        out |= filled - back
    return sorted(out)


@pytest.mark.parametrize("name", list(CARDS))
def test_what_a_static_does_ends_with_its_source(name: str) -> None:
    assert left_behind(CARDS[name]) == []

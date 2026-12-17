"""Card scores weighted by regime (grid step 6, `docs/science-journal.md`).

``score(card) = Σ over regimes P(regime) × effect(card, regime)``, every term in points of win
chance so the sum reads as one number, and every term kept for the explanation.

The regime weights come from the matchup sheet (`matchup_sheet.build_sheet`): combo imminent,
race, attrition. The effects come from the effect-graph matchup report's card rows, each the
measure that matters in that regime:

- **combo imminent**: the early plan, by the combo side's turn 3. For a card of the side facing
  the combo, the points of the combo plan it cuts by then (``cutEarly``); for a card of the combo
  side, the points of its own plan its copies carry by then (``dropEarly``).
- **race**: the speed of both clocks. Points of our own plan the card carries early
  (``dropEarly``, best of turns 2–4), its shift of our mean lethal turn (``turnShift``, a turn
  worth ``TURN_POINTS``), plus points of the opponent's win chance it removes by the horizon
  (``cutValue``).
- **attrition**: the long game, where answers and cards decide: the opponent's win chance the
  card removes (``cutValue``) plus the cards it gains in its exchange (``exchange.cards``, a card
  worth ``CARD_POINTS``).

The conversions of turns and cards into points (``TURN_POINTS``, ``CARD_POINTS``) are the
named assumptions to calibrate against the Engine.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

TURN_POINTS = 0.05
"""Points of win chance one turn of our lethal-turn shift is worth in a race."""
CARD_POINTS = 0.05
"""Points of win chance one card of card advantage is worth in the late game."""
COMBO_INDEX = 1
"""`cutEarly` and `dropEarly` hold turns 2, 3, 4: index 1 is turn 3."""


@dataclass(frozen=True)
class CardScore:
    card: str
    total: float
    terms: dict[str, tuple[float, float]]
    """regime -> (weight, effect)."""
    plain: float
    """The report's own value, unweighted, for comparison."""

    def explain(self) -> str:
        words = {"comboImminent": "combo", "race": "race", "attrition": "late game"}
        parts = [f"{words[r]} {round(100 * w)}% × {round(100 * e, 1)}" for r, (w, e) in self.terms.items() if w and e]
        return f"{self.card}: {round(100 * self.total, 1)} pts = " + (" + ".join(parts) if parts else "0")


def _early(values: Any, index: int | None = None) -> float:
    seq = [float(v) for v in values or []]
    if not seq:
        return 0.0
    return seq[min(index, len(seq) - 1)] if index is not None else max(seq)


def effects(row: Mapping[str, Any], *, combo_side: bool, facing_combo: bool) -> dict[str, float]:
    """The card's effect in each regime, in points of win chance."""
    drop_early = max(0.0, _early(row.get("dropEarly")))
    exchange = row.get("exchange") or {}
    combo = 0.0
    if facing_combo:
        combo = _early(row.get("cutEarly"), COMBO_INDEX)
    elif combo_side:
        combo = max(0.0, _early(row.get("dropEarly"), COMBO_INDEX))
    return {
        "comboImminent": combo,
        "race": drop_early + abs(float(row.get("turnShift") or 0.0)) * TURN_POINTS + float(row.get("cutValue") or 0.0),
        "attrition": float(row.get("cutValue") or 0.0) + max(0.0, float(exchange.get("cards") or 0.0)) * CARD_POINTS,
    }


def plain_value(row: Mapping[str, Any]) -> float:
    return max(_early(row.get("dropEarly")), float(row.get("cutValue") or 0.0))


def card_scores(rows: Sequence[Mapping[str, Any]], regimes: Mapping[str, float], *, combo_side: bool,
                facing_combo: bool) -> list[CardScore]:
    out = []
    for row in rows:
        eff = effects(row, combo_side=combo_side, facing_combo=facing_combo)
        terms = {r: (float(regimes.get(r, 0.0)), eff[r]) for r in eff}
        total = sum(w * e for w, e in terms.values())
        out.append(CardScore(str(row["card"]), total, terms, plain_value(row)))
    return sorted(out, key=lambda s: -s.total)


def rank_changes(scores: Sequence[CardScore], top: int = 5) -> list[tuple[str, int, int]]:
    """(card, rank by regime score, rank by plain value) for the cards whose rank moved most."""
    plain = {s.card: i for i, s in enumerate(sorted(scores, key=lambda s: -s.plain), start=1)}
    moved = [(s.card, i, plain[s.card]) for i, s in enumerate(scores, start=1)]
    return sorted(moved, key=lambda m: -abs(m[1] - m[2]))[:top]

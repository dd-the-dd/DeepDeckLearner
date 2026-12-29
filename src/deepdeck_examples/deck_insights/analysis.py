"""One deck's whole analysis: its lines with their odds, combos, synergies and what beats it (`analyse`).

The combos found by `combos` become plans: combos that differ by one card are one line with cards that
replace each other, and `threats` reads those plans too, so hate against a combo is found.

Two odds are kept apart. A line of the effect graph says "ready": its threat is in play by turn T, mana
counted. A combo says "drawn": its pieces are among the cards seen by turn T on the play, no search card
and no mana counted. Neither is a chance to win.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from ..dependency import assembled
from ..effect_graph import build_effect_graph
from ..effect_graph.analysis import GraphIndex, chains
from ..effect_graph.lines import line_label, run_lines
from .combos import combos
from .plans import _returns, _yard_cast
from .synergies import synergies
from .threats import threats

TURNS = 6
OPENING = 7
LINE_SAMPLES = 300
MOST_LINES = 5


def merged(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The deck's own combos, those with the same gain and all cards but one in common made one: a slot per
    piece, the cards of a slot replacing each other."""
    out: list[dict[str, Any]] = []
    for item in items:
        if item["missing"] or item.get("sideboard"):
            continue
        cards, gain = frozenset(item["cards"]), frozenset(item["evidence"].get("gain_per_loop") or ())
        need = Counter(item["evidence"].get("copies") or dict.fromkeys(cards, 1))
        for known in out:
            shared = known["fixed"] & cards
            if known["gain"] == gain and known["size"] == len(cards) and len(shared) == len(cards) - 1 and set(need.values()) == {1} \
                    and (known["free"] is None or shared == known["fixed"] - known["free"]):
                if known["free"] is None:
                    known["free"] = known["fixed"] - shared
                known["slots"] = [*({c} for c in sorted(shared)), {*known["alternatives"], *(cards - shared)}] \
                    if known["alternatives"] else [*({c} for c in sorted(shared)), {*(known["fixed"] - shared), *(cards - shared)}]
                known["alternatives"] = known["slots"][-1]
                known["items"].append(item)
                break
        else:
            out.append({"fixed": cards, "free": None, "alternatives": set(), "gain": gain, "size": len(cards),
                        "slots": [{c} for c in item["cards"]], "need": need, "items": [item]})
    return out


def drawn(slots: Sequence[Iterable[str]], need: Mapping[str, int], copies: Mapping[str, int], size: int) -> list[float]:
    """P(a card of every slot is among the cards seen) by turn 1 to `TURNS`, on the play."""
    have = tuple(sum(copies[c] for c in slot) for slot in slots)
    wanted = tuple(max(need.get(c, 1) for c in slot) for slot in slots)
    return [round(assembled(have, wanted, 0, size, OPENING + turn - 1), 4) for turn in range(1, TURNS + 1)]


def _zones(card: str, item: Mapping[str, Any]) -> list[str]:
    start = str((item.get("why") or [""])[0])
    after = start.split(card, 1)[1][:40] if card in start else ""
    if "graveyard" in after.split(",")[0]:
        return ["hand", "graveyard", "battlefield"]
    return ["hand", "stack"] if "hand" in after.split(",")[0] else ["hand", "battlefield"]


def combo_plans(found: Sequence[Mapping[str, Any]], cards: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The combos as `threats` takes plans. A deck that mills itself wins with what works from the graveyard."""
    out = []
    for combo in found:
        item = combo["items"][0]
        uses: dict[str, set[str]] = {}
        for each in combo["items"]:
            if "uses" in each["evidence"]:
                for name in each["cards"]:
                    uses.setdefault(name, set()).update(each["evidence"]["uses"].get(name, ()))
        pieces = [{"cards": sorted(slot), "uses": {n: sorted(uses[n]) for n in sorted(slot) if n in uses}, "need": max(combo["need"].get(c, 1) for c in slot),
                   "zones": _zones(sorted(slot)[0], next(i for i in combo["items"] if sorted(slot)[0] in i["cards"]))}
                  for slot in combo["slots"]]
        if "selfMill" in combo["gain"]:
            payoffs = sorted(n for n, c in cards.items() if _returns(c) or _yard_cast(c))
            if payoffs:
                pieces.append({"cards": payoffs, "need": 1, "zones": ["library", "graveyard", "battlefield"]})
        out.append({"label": "combo", "turn": 4, "order": list(item["why"]), "pieces": pieces})
    return out


def lines(cards: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The effect graph's ways to win made of several steps, the strongest first, with P(ready by turn T)."""
    graph = build_effect_graph(cards)
    _, found, _ = run_lines(graph, chains=chains(GraphIndex(graph)), samples=LINE_SAMPLES, definitions=cards)
    out: list[dict[str, Any]] = []
    for line in found:
        steps = [sorted(group.cards()) for group in line.groups]
        if len(steps) < 2 or line.family == "hardCast" or not any(line.curve):
            continue
        out.append({"source": "line", "title": line_label(line), "steps": steps, "impact": round(line.impact, 3),
                    "odds": {"kind": "ready", "byTurn": [round(p, 4) for p in line.curve[:TURNS]]}, "level": "estimated"})
    out.sort(key=lambda row: -row["impact"] * max(row["odds"]["byTurn"]))
    return out[:MOST_LINES]


def analyse(cards: Sequence[Mapping[str, Any]], pool: Iterable[Mapping[str, Any]] = (), *,
            met: Mapping[str, Mapping[str, Any]] | None = None, everyone: Mapping[str, float] | None = None) -> dict[str, Any]:
    """`cards`: the compiled main deck, one entry per copy. `pool`, `met`, `everyone`: as `threats` takes them."""
    began = time.perf_counter()
    # Tokens and reminder cards of a list are not drawn.
    singles = [{**card, "quantity": 1} for card in cards if not (card.get("isToken") or card.get("isGamePiece"))]
    by_name = {str(card["name"]): card for card in singles}
    copies = Counter(str(card["name"]) for card in singles)
    found = combos(singles)
    together = merged(found["items"])
    combo_lines = [{
        "source": "combo", "title": combo["items"][0]["title"], "steps": [sorted(slot) for slot in combo["slots"]],
        "why": combo["items"][0]["why"], "odds": {"kind": "drawn", "byTurn": drawn(combo["slots"], combo["need"], copies, len(singles))},
        "level": "proven"} for combo in together]
    links = synergies(singles)
    danger = threats(singles, pool, met=met, everyone=everyone, plans=combo_plans(together, by_name))
    return {"kind": "analysis", "version": 1, "lines": [*combo_lines, *lines(singles)], "combos": found, "synergies": links,
            "threats": danger, "unread": sorted({*found["unread"], *links["unread"], *danger["unread"]} & by_name.keys()),
            "ms": round((time.perf_counter() - began) * 1000, 1)}

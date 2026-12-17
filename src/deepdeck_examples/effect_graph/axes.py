"""Synergy axes: what a deck piles up, who pays it off, which cards feed it best.

Some decks win without a two-card combo: they play the best cards of a few synergies. An **axis** is
read from the effect graph alone (no card names): a quantity the deck's cards produce, with a
**payoff** that turns it into a win, and the cards ranked by what they add to it. Two axes so far
(`docs/science-synergy-plan.md`):

- **spell count** (storm-like): payoffs read `spellsCastThisTurn`; a card adds itself, plus its net
  mana converted into more spells, plus the cards it gives access to (impulse draw, draws);
- **board width** (go wide): cards add bodies on the battlefield over the first turns (the card
  itself, tokens on entry, tokens every turn), against the format's baseline for their mana value;
  payoffs turn bodies into damage (a sacrifice outlet that pings) or grow with each body; cheap
  removal on the opponent's creatures clears the few blockers.

Every number comes with the edges it rests on. Assumptions are named constants.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

HORIZON = 3
"""Turns a body-maker is counted for (the early game, before removal and sweepers matter)."""
CONDITION_ODDS = 0.5
"""A trigger under a condition the graph cannot price yet is counted as holding half the time."""
FLIP_BODY = 1.0
"""A creature that flips into a planeswalker counts one more threat when it flips."""
LATER_SPELLS = 4
"""Spells a cost reducer discounts in a combo turn after it lands."""
CHEAP = 2
"""Mana value of removal that clears a blocker for the price of a body."""
SPELL_FEEDERS = 12
"""Copies of spell-count feeders (net mana, access, reducers) for a spell-count axis."""
BODY_CARDS = 18
"""Copies of cheap body-makers (mana value 3 or less) for a board-width axis."""
BODY_COST = 2.5
"""Highest mean mana value of the body-makers for a board-width axis."""
RECURRING = ("step:", "declaredAttacker", "controlledCreaturesAttacked", "attacks")
"""Trigger events that come back every turn."""


@dataclass
class AxisCard:
    name: str
    copies: int
    role: str
    value: float
    """What one copy adds, in the axis unit (spells in a turn, bodies over `HORIZON` turns)."""
    above_curve: float | None = None
    """Bodies over the format baseline of the same mana value (board width)."""
    reasons: list[str] = field(default_factory=list)
    edges: list[str] = field(default_factory=list)


@dataclass
class Axis:
    kind: str
    unit: str
    score: float
    feeders: int
    """Copies of the cards that feed the axis."""
    redundancy: float
    """Effective number of distinct feeder cards (inverse Simpson on copies × value)."""
    cards: list[AxisCard]
    payoffs: list[AxisCard]
    enablers: list[AxisCard]
    explanation: list[str]


# -- card features -----------------------------------------------------------------------------


@dataclass
class _Card:
    name: str
    copies: int
    mana_value: int
    types: str
    edges: list[dict[str, Any]]
    triggers: dict[str, list[str]]
    conditional: set[str]
    colors: tuple[str, ...] = ()

    @property
    def land(self) -> bool:
        return "Land" in self.types


def _integer(quantity: Any) -> float | None:
    if isinstance(quantity, Mapping) and quantity.get("kind") == "integer":
        return float(quantity.get("value") or 0)
    if isinstance(quantity, int | float):
        return float(quantity)
    return None


def _cards(graph: Mapping[str, Any], definitions: Sequence[Mapping[str, Any]], side: str) -> dict[str, _Card]:
    copies = Counter(str(d.get("name")) for d in definitions)
    first = {str(d.get("name")): d for d in definitions}
    by_card: dict[str, list[dict[str, Any]]] = defaultdict(list)
    triggers: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    conditional: dict[str, set[str]] = defaultdict(set)
    for edge in graph["edges"]:
        card = str((edge.get("provenance") or {}).get("card") or "")
        if edge.get("side") != side or card not in copies:
            continue
        by_card[card].append(edge)
        if edge["type"] == "triggersOn":
            triggers[card][edge["to"]].append(str(edge["from"]))
        elif edge["type"] == "requires":
            conditional[card].add(str(edge["to"]))
    return {name: _Card(name, copies[name], int(first[name].get("manaValue") or 0), str(first[name].get("typeLine") or ""),
                        by_card[name], triggers[name], conditional[name],
                        tuple(str(c) for c in first[name].get("colors") or ())) for name in copies}


def _ref(edge: Mapping[str, Any]) -> str:
    return f"{edge.get('id')}:{edge['type']} {edge['from']} -> {edge['to']}"


# -- spell count -------------------------------------------------------------------------------


def _spell_features(card: _Card, side: str) -> dict[str, Any]:
    mana = f"res:{side}:mana"
    made = 0.0
    reduction = None
    access = 0.0
    payoff: dict[str, Any] = {}
    tutor = False
    edges = []
    for e in card.edges:
        if e["type"] == "produces" and e["to"] == mana:
            amount = _integer(e.get("quantity"))
            if e.get("costReduction"):
                reduction = (amount or 1.0, e.get("filter"))
            elif amount is not None:
                made += amount
            edges.append(_ref(e))
        elif e["type"] == "produces" and e["to"] == f"res:{side}:hand":
            access += _integer(e.get("quantity")) or 1.0
            edges.append(_ref(e))
        elif e["type"] == "reads" and e.get("expression") == "spellsCastThisTurn":
            payoff["counts"] = True
            edges.append(_ref(e))
        elif e["type"] == "moves" and e["from"] in {f"res:{side}:sideboard", f"res:{side}:library"} \
                and e["to"] == f"res:{side}:hand" and e.get("chosen"):
            tutor = True
            edges.append(_ref(e))
    if payoff:
        for e in card.edges:
            if e["type"] == "targets" and e["to"].endswith(":life") and not e["to"].startswith(f"res:{side}:"):
                payoff["damage"] = payoff.get("damage", 0.0) + (_integer(e.get("quantity")) or 1.0)
            elif e["type"] == "produces" and e["to"] == f"res:{side}:creatures" and e.get("token"):
                payoff["bodies"] = payoff.get("bodies", 0.0) + (_integer(e.get("quantity")) or 1.0)
            elif e["type"] == "moves" and e["to"] == f"res:{side}:stack" and e.get("free"):
                payoff["recasts"] = payoff.get("recasts", 0.0) + (_integer(e.get("quantity")) or 1.0)
    return {"made": made, "reduction": reduction, "access": access, "payoff": payoff, "tutor": tutor, "edges": edges}


def _matches(card: _Card, where: Any) -> bool:
    if not isinstance(where, Mapping):
        return True
    kind, value = where.get("kind"), str(where.get("value") or "")
    if kind == "colorContains":
        return any(c.lower() in {value.lower(), value[:1].lower()} for c in card.colors)
    if kind == "cardTypeContains":
        return value in card.types
    if kind in {"or", "and"}:
        parts = [_matches(card, w) for w in where.get("operands") or []]
        return any(parts) if kind == "or" else all(parts)
    return True


def spell_count_axis(cards: Mapping[str, _Card], side: str = "me", sideboard: Mapping[str, _Card] | None = None) -> Axis | None:
    """`sideboard`: cards a wish can fetch (moves from the sideboard to the hand); their payoffs count."""
    spells = [c for c in cards.values() if not c.land]
    if not spells:
        return None
    copies_spells = sum(c.copies for c in spells)
    total = sum(c.copies for c in cards.values())
    mean_cost = max(1.0, sum(c.mana_value * c.copies for c in spells) / copies_spells)
    playable = copies_spells / max(1, total)
    feats = {c.name: _spell_features(c, side) for c in spells}
    rows, payoffs = [], []
    for card in spells:
        f = feats[card.name]
        if f["payoff"] and not any(f["payoff"].get(k) for k in ("damage", "bodies", "recasts")):
            continue  # it counts spells but wins nothing (a storm counterspell): not a payoff
        if f["payoff"]:
            p = f["payoff"]
            outputs = [f"{p['damage']:g} damage" if p.get("damage") else "", f"{p['bodies']:g} bodies" if p.get("bodies") else "",
                       f"recasts {p['recasts']:g} spell" if p.get("recasts") else ""]
            said = ", ".join(o for o in outputs if o) or "a copy"
            payoffs.append(AxisCard(card.name, card.copies, "payoff", p.get("damage", 0.0) + p.get("bodies", 0.0)
                                    + p.get("recasts", 0.0), reasons=[f"copied once per spell cast before it: {said} per copy"],
                                    edges=f["edges"]))
            continue
        net = f["made"] - card.mana_value
        # One spell for the count, minus the spells its net cost would have bought.
        value = 1.0 + net / mean_cost
        reasons = []
        role = "spell"
        if f["made"]:
            reasons.append(f"makes {f['made']:g} mana for {card.mana_value}: net {net:+g}, a spell that pays for itself"
                           if net >= 0 else f"makes {f['made']:g} mana for {card.mana_value}: net {net:+g}")
            role = "mana" if net >= 0 else role
        if f["reduction"] is not None:
            amount, where = f["reduction"]
            share = sum(c.copies for c in spells if _matches(c, where)) / copies_spells
            saved = amount * share * LATER_SPELLS
            value += saved / mean_cost
            reasons.append(f"cuts {amount:g} mana off {share:.0%} of the spells: about {saved:.1f} mana over"
                           f" {LATER_SPELLS} later spells")
            role = "reducer"
        if f["access"]:
            value += f["access"] * playable
            reasons.append(f"gives access to {f['access']:g} card{'s' if f['access'] != 1 else ''},"
                           f" {playable:.0%} of them spells")
            role = "access" if role == "spell" else role
        if f["tutor"]:
            reasons.append("finds a chosen card (it can fetch the payoff)")
            role = "tutor" if role == "spell" else role
        if value >= 1.0 or role in {"reducer", "tutor"}:
            rows.append(AxisCard(card.name, card.copies, role, round(value, 2), reasons=reasons, edges=f["edges"]))
    wishes = [c for c in spells if any(e["type"] == "moves" and e["from"] == f"res:{side}:sideboard" for e in c.edges)]
    for card in (sideboard or {}).values() if wishes else ():
        if card.name in cards or card.land:
            continue
        p = _spell_features(card, side)["payoff"]
        if p and any(p.get(k) for k in ("damage", "bodies")):
            said = ", ".join(x for x in (f"{p['damage']:g} damage" if p.get("damage") else "",
                                         f"{p['bodies']:g} bodies" if p.get("bodies") else "") if x)
            payoffs.append(AxisCard(card.name, 0, "payoff", p.get("damage", 0.0) + p.get("bodies", 0.0),
                                    reasons=[f"in the sideboard, fetched by {wishes[0].name}: {said} per copy"]))
    feeders = sum(r.copies for r in rows)
    if not payoffs or feeders < SPELL_FEEDERS:
        return None
    rows.sort(key=lambda r: (-r.value, -r.copies, r.name))
    payoffs.sort(key=lambda r: (-r.value, r.name))
    score = round(sum(r.copies * r.value for r in rows) / max(1, total) * 7, 2)
    explanation = [
        f"Spell count: {feeders} cards feed the turn's spell count; an opening hand holds about {score:g} spells that pay"
        f" for themselves (a spell costs {mean_cost:.1f} on average, so a card counts 1 spell plus its net mana / {mean_cost:.1f}"
        " plus the spells it gives access to).",
        "Best feeders: " + "; ".join(f"{r.name} ({r.role}, {r.value:g} spells: {r.reasons[0] if r.reasons else ''})"
                                     for r in rows[:4]) + ".",
        "Payoff: " + "; ".join(f"{p.name}, {p.reasons[0]}" for p in payoffs) + ".",
    ]
    return Axis("spellCount", "spells this turn", score, feeders, _redundancy(rows), rows, payoffs, [], explanation)


# -- board width -------------------------------------------------------------------------------


def body_features(card: _Card, side: str = "me", horizon: int = HORIZON, body_share: float = 0.0) -> dict[str, Any]:
    """Bodies and power one copy puts on the battlefield over `horizon` turns, with the edges."""
    creatures = f"res:{side}:creatures"
    bodies = power = 0.0
    reasons, edges = [], []
    events = {ability: evs for ability, evs in card.triggers.items()}
    temporary = {e["to"] for e in card.edges if e["type"] == "consumes" and e.get("temporary")}
    for e in card.edges:
        if e["type"] == "produces" and e["to"] == creatures and not e.get("token") and str(e["from"]).endswith(":-2"):
            if "Creature" in card.types:
                bodies += 1
                power += _integer(e.get("power")) or 0.0
                reasons.append("is a body itself")
                edges.append(_ref(e))
        elif e["type"] == "produces" and e["to"] == creatures and e.get("token"):
            count = _integer(e.get("quantity")) or 1.0
            each = _integer(e.get("power")) or 0.0
            evs = events.get(e["from"], [])
            again = any(any(k in ev for k in RECURRING) for ev in evs)
            odds = CONDITION_ODDS if e["from"] in card.conditional else 1.0
            times = horizon if again else 1
            kept = e["to"] if e["from"] not in temporary else None
            add = count * times * odds
            bodies += add if kept else add * 0.5
            power += add * each
            when = "every turn" if again else "once"
            reasons.append(f"makes {count:g} token{'s' if count != 1 else ''} {when}"
                           + (f" (if its condition holds, counted {odds:.0%})" if odds < 1 else "")
                           + ("" if kept else " that leave at end of turn (half a body)"))
            edges.append(_ref(e))
        elif e["type"] == "moves" and e["to"] == f"res:{side}:stack" and e["from"] == f"res:{side}:exile" \
                and "Creature" in card.types and body_share:
            # It casts a card exiled from the library for free (Amped Raptor): a random nonland card's bodies.
            bodies += body_share
            reasons.append(f"casts a free card from the library ({body_share:.2f} bodies on average)")
            edges.append(_ref(e))
        elif e["type"] == "produces" and e.get("flip"):
            bodies += FLIP_BODY * CONDITION_ODDS
            reasons.append("can flip into a planeswalker (one more threat, counted half)")
            edges.append(_ref(e))
    return {"bodies": round(bodies, 2), "power": round(power, 2), "reasons": reasons, "edges": edges}


def body_baseline(decks: Iterable[Mapping[str, _Card]], side: str = "me") -> dict[int, float]:
    """The format's bodies over `HORIZON` turns per mana value: the mean over every creature or
    body-maker of the given decks (the corpus), copies counted."""
    sums: dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for cards in decks:
        for card in cards.values():
            if card.land:
                continue
            f = body_features(card, side)
            if f["bodies"] <= 0:
                continue
            sums[card.mana_value][0] += f["bodies"] * card.copies
            sums[card.mana_value][1] += card.copies
    return {mv: round(s / n, 3) for mv, (s, n) in sums.items() if n}


def _converts(card: _Card, side: str) -> list[str]:
    out = []
    eats = any(e["type"] == "consumes" and e["from"] in {f"res:{side}:permanents", f"res:{side}:creatures"}
               and not e.get("temporary") for e in card.edges)
    hits = any(e["type"] == "targets" and e["to"].endswith(":life") and not e["to"].startswith(f"res:{side}:")
               for e in card.edges)
    if eats and hits:
        out.append("turns each body into damage (a sacrifice outlet that hits the opponent)")
    if any(e["type"] == "triggersOn" and "creatureEnters" in e["from"] for e in card.edges):
        out.append("grows with each body that enters")
    if any(e["type"] == "produces" and e["to"] == f"res:{side}:creatures" and e.get("power") and not e.get("token")
           and not str(e["from"]).endswith(":-2") for e in card.edges):
        out.append("pumps the board")
    return out


def board_width_axis(cards: Mapping[str, _Card], side: str = "me", baseline: Mapping[int, float] | None = None) -> Axis | None:
    spells = [c for c in cards.values() if not c.land]
    rows, payoffs, enablers = [], [], []
    nonland = sum(c.copies for c in spells)
    makers = sum(c.copies for c in spells if body_features(c, side)["bodies"] > 0)
    share = makers / nonland if nonland else 0.0
    for card in spells:
        f = body_features(card, side, body_share=share)
        converts = _converts(card, side)
        if converts:
            payoffs.append(AxisCard(card.name, card.copies, "payoff", f["bodies"], reasons=converts, edges=f["edges"]))
        if f["bodies"] > 0 and card.mana_value <= 3:
            base = (baseline or {}).get(card.mana_value)
            above = round(f["bodies"] - base, 2) if base is not None else None
            reasons = list(f["reasons"])
            if above is not None:
                reasons.append(f"{above:+.2f} bodies against the format's {base:.2f} for {card.mana_value} mana")
            rows.append(AxisCard(card.name, card.copies, "body", f["bodies"], above, reasons, f["edges"]))
        removal = [e for e in card.edges if e["type"] == "targets" and e["to"] == f"res:{_foe(side)}:creatures"]
        if removal and card.mana_value <= CHEAP and "Creature" not in card.types:
            enablers.append(AxisCard(card.name, card.copies, "removal", 1.0 / max(1, card.mana_value),
                                     reasons=[f"clears a blocker for {card.mana_value} mana"], edges=[_ref(removal[0])]))
    body_copies = sum(r.copies for r in rows)
    mean_cost = sum(cards[r.name].mana_value * r.copies for r in rows) / body_copies if body_copies else 99.0
    if body_copies < BODY_CARDS or mean_cost > BODY_COST:
        return None
    rows.sort(key=lambda r: (-(r.above_curve if r.above_curve is not None else r.value), -r.copies, r.name))
    total = sum(c.copies for c in cards.values())
    score = round(sum(r.copies * r.value for r in rows) / max(1, total) * 7, 2)
    removal_copies = sum(e.copies for e in enablers)
    explanation = [
        f"Board width: {body_copies} cheap body-makers (mana value {mean_cost:.1f} on average); an opening hand holds"
        f" about {score:g} bodies over {HORIZON} turns.",
        "Best bodies for their mana: " + "; ".join(
            f"{r.name} ({r.value:g} bodies{'' if r.above_curve is None else f', {r.above_curve:+g} over the curve'}:"
            f" {', '.join(r.reasons[:2])})" for r in rows[:4]) + ".",
        ("Payoff: " + "; ".join(f"{p.name} {p.reasons[0]}" for p in payoffs) + "." if payoffs
         else "Payoff: the attack itself, once the bodies outnumber the blockers."),
        (f"Blockers: {removal_copies} cheap removal spells clear them (" + ", ".join(e.name for e in enablers) + ")."
         if enablers else "Blockers: no cheap removal; the board must outnumber them."),
    ]
    return Axis("boardWidth", "bodies over the first turns", score, body_copies, _redundancy(rows), rows,
                payoffs, enablers, explanation)


def _foe(side: str) -> str:
    return "opponent" if side == "me" else "me"


def _redundancy(rows: Sequence[AxisCard]) -> float:
    weights = [r.copies * max(r.value, 0.01) for r in rows]
    total = sum(weights)
    return round(total * total / sum(w * w for w in weights), 2) if total else 0.0


# -- entry point -------------------------------------------------------------------------------


def deck_cards(definitions: Sequence[Mapping[str, Any]], graph: Mapping[str, Any] | None = None,
               side: str = "me") -> dict[str, _Card]:
    from . import build_effect_graph

    deck = [{**d, "isSideboard": False, "section": "main"} for d in definitions if d.get("name")]  # a sideboard read on its own
    return _cards(graph if graph is not None else build_effect_graph(deck), deck, side)


def read_axes(definitions: Sequence[Mapping[str, Any]], baseline: Mapping[int, float] | None = None,
              sideboard: Sequence[Mapping[str, Any]] = ()) -> list[Axis]:
    """The synergy axes of one deck (its main deck, one entry per physical card; the sideboard only
    for what a wish fetches)."""
    cards = deck_cards(definitions)
    side_cards = deck_cards(sideboard) if sideboard else {}
    found = [spell_count_axis(cards, sideboard=side_cards), board_width_axis(cards, baseline=baseline)]
    return [a for a in found if a is not None]

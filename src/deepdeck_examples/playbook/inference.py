"""Which deck the opponent plays: a posterior over the decks a playbook was compiled for.

Saved copies and near-identical lists are one *family* (Jaccard on main-deck copies
at least `FAMILY_SIMILARITY`); the prior is uniform over families, the likelihood of
the cards the opponent revealed is hypergeometric, and a revealed card a list does
not hold counts `OUTSIDE_LIST` instead of ruling that list out.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from deepdeck_agent import Card, Game

FAMILY_SIMILARITY = 0.8
OUTSIDE_LIST = 0.02
HIDDEN_NAMES = frozenset({"Unknown card", "Hidden card", ""})


def deck_counts(cards: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Main-deck copies by name. Engine cards come one entry per copy (their `quantity`, when
    present, repeats the snapshot's count); a decklist has one entry per name with `quantity`."""
    entries: list[tuple[str, int]] = []
    for card in cards:
        definition = card.get("definition")
        source = definition if isinstance(definition, Mapping) else card
        if (card.get("isSideboard") or card.get("isToken") or card.get("isGamePiece")
                or source.get("isSideboard") or card.get("section") in {"sideboard", "considering"}):
            continue
        name = str(source.get("name") or "")
        if name:
            quantity = card.get("quantity")
            entries.append((name, int(quantity) if isinstance(quantity, int) and quantity > 0 else 1))
    names = Counter(name for name, _ in entries)
    one_per_copy = any(n > 1 for n in names.values())
    counts: Counter[str] = Counter()
    for name, quantity in entries:
        counts[name] += 1 if one_per_copy else quantity
    return dict(counts)


def list_similarity(a: Mapping[str, int], b: Mapping[str, int]) -> float:
    shared = sum(min(n, b.get(name, 0)) for name, n in a.items())
    union = sum(a.values()) + sum(b.values()) - shared
    return shared / union if union else 0.0


def deck_families(pool: Mapping[str, Mapping[str, int]], *,
                  similarity: float = FAMILY_SIMILARITY) -> dict[str, str]:
    """Deck id -> family id (the family's smallest deck id): lists linked by a chain of
    pairs at least `similarity` alike are one family."""
    ids = sorted(deck_id for deck_id, counts in pool.items() if counts)
    parent = {deck_id: deck_id for deck_id in ids}

    def root(deck_id: str) -> str:
        while parent[deck_id] != deck_id:
            parent[deck_id] = parent[parent[deck_id]]
            deck_id = parent[deck_id]
        return deck_id

    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            if list_similarity(pool[a], pool[b]) >= similarity:
                ra, rb = root(a), root(b)
                parent[max(ra, rb)] = min(ra, rb)
    return {deck_id: root(deck_id) for deck_id in ids}


class DeckPosterior:
    """P(opponent plays deck d | the cards they revealed), over a pool of lists."""

    def __init__(self, pool: Mapping[str, Mapping[str, int]], *, outside: float = OUTSIDE_LIST,
                 families: Mapping[str, str] | None = None) -> None:
        self.pool = {deck_id: dict(counts) for deck_id, counts in pool.items() if counts}
        self.families = {deck_id: (families or {}).get(deck_id, deck_id) for deck_id in self.pool}
        sizes = Counter(self.families.values())
        self.prior = {deck_id: -math.log(sizes[family]) for deck_id, family in self.families.items()}
        self.outside = math.log(outside)
        self.revealed: Counter[str] = Counter()
        self.revision = 0
        self._cache: tuple[int, dict[str, float]] | None = None

    def observe(self, visible: Mapping[str, int]) -> bool:
        """Raise each name's count to what is visible now; True when it changed."""
        changed = False
        for name, count in visible.items():
            if name not in HIDDEN_NAMES and count > self.revealed[name]:
                self.revealed[name] = count
                changed = True
        if changed:
            self.revision += 1
        return changed

    def log_likelihood(self, deck_id: str) -> float:
        counts = self.pool[deck_id]
        size = sum(counts.values())
        total = sum(self.revealed.values())
        value = 0.0
        for name, k in self.revealed.items():
            copies = counts.get(name, 0)
            value += math.log(math.comb(copies, min(k, copies))) + max(0, k - copies) * self.outside
        return value - math.log(math.comb(size, min(total, size))) if size else value

    def probabilities(self) -> dict[str, float]:
        if self._cache is not None and self._cache[0] == self.revision:
            return self._cache[1]
        if not self.pool:
            return {}
        logs = {deck_id: self.log_likelihood(deck_id) + self.prior[deck_id] for deck_id in self.pool}
        top = max(logs.values())
        weights = {deck_id: math.exp(value - top) for deck_id, value in logs.items()}
        total = sum(weights.values())
        result = {deck_id: w / total for deck_id, w in weights.items()}
        self._cache = (self.revision, result)
        return result

    def family_probabilities(self) -> dict[str, float]:
        totals: dict[str, float] = defaultdict(float)
        for deck_id, p in self.probabilities().items():
            totals[self.families[deck_id]] += p
        return dict(totals)

    def top_family(self) -> tuple[str, float] | None:
        ranked = sorted(self.family_probabilities().items(), key=lambda item: (-item[1], item[0]))
        return ranked[0] if ranked else None

    def outside_share(self, family: str) -> float:
        """Share of the revealed copies no list of `family` holds: a high share means the
        opponent plays none of the pool's decks, whatever the posterior says."""
        total = sum(self.revealed.values())
        if not total:
            return 0.0
        lists = [counts for deck_id, counts in self.pool.items() if self.families[deck_id] == family]
        held = sum(min(k, max((c.get(name, 0) for c in lists), default=0)) for name, k in self.revealed.items())
        return 1.0 - held / total


def on_the_play(game: Game) -> bool:
    """The starting player is the active one during mulligans and turn 1."""
    starting = game.raw.get("startingPlayer")
    if isinstance(starting, int) and 0 <= starting < len(game.players):
        return game.players[starting].id == game.player_id
    active = game.active_player
    return active is None or active.id == game.player_id


def opponent_visible(game: Game) -> Counter[str]:
    """Non-token cards of the opponents the player can see (battlefield, graveyard, exile,
    revealed hand cards, their spells on the stack)."""
    visible: Counter[str] = Counter()
    for player in game.opponents:
        for zone in ("battlefield", "graveyard", "exile", "hand"):
            for card in player.zone(zone):
                if not card.raw.get("isToken") and not card.definition.get("isToken"):
                    visible[card.name] += 1
    opponents = {p.id for p in game.opponents}
    for item in game.stack:
        raw = item.get("card")
        if isinstance(raw, dict) and str(item.get("controller") or raw.get("controller") or "") in opponents:
            visible[Card(raw).name] += 1
    for name in HIDDEN_NAMES:
        visible.pop(name, None)
    return visible

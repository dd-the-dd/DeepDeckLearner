"""A Forge reference agent steered by the effect-graph line analysis (proof of concept).

`LineAgent` subclasses `ForgeReferenceAgent` and changes three levers only;
every other decision, and every lever whose analysis is missing, is the
reference's own:

1. Mulligan: one value per choice, in line-odds units: keeping is worth the
   hand's P(some line online by turns 4 and 6) (`effect_graph.lethal.Clock.row`) plus the
   card a mulligan loses; mulliganing is worth the same odds after one more
   mulligan (sampled baselines cached with the analysis). The reference's own
   verdict votes, by its confidence, so the lever overrides it only when the
   lines clearly disagree. The card to bottom keeps the pieces of the hand's
   best line; the reference ranks the rest.
2. Play order: among the legal actions the reference scores, prefer the one
   that advances the best still-reachable line (a setup piece before a deploy
   piece, the land the line needs), within a margin of the reference's score,
   and never spend a piece of that line as a cost or in a lesser role.
3. Opponent adaptation: a posterior over the deck families of the pool (saved
   copies and near-identical lists are one family; uniform prior over families,
   hypergeometric likelihood of the opponent's revealed cards, cards outside a
   list rule it out softly) weights each pool deck's line-card weights; the
   targets of removal, land destruction, counters and hand discard go to the
   opponent card that carries the most line weight, skipping cuts that cannot
   work (damage below toughness, destroy on an indestructible permanent).

The line analysis (5-70 s per deck) is computed once, before games, by
`scripts/line_agent_benchmark.py prepare`, and read here from its cache
(`LineLibrary`). Nothing here recomputes legal actions: the agent only ranks
the Engine's options.
"""

from __future__ import annotations

import math
import pickle
import random
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from deepdeck_agent import Action, Card, Decision, DecisionResult, Game

from .forge_reference import ForgeReferenceAgent, ForgeReferenceProfile
from .strategic_graph import ActionScore, WeightedDecisionGraph

if TYPE_CHECKING:
    from .effect_graph.hands import HandEvaluator
    from .effect_graph.lines import FoundLine, LineSearch

KEEP_TURNS = (4, 6)
"""The keep rule compares the mean of P(some line by these turns)."""
CARD_VALUE = 0.12
"""What the card a mulligan loses is worth, in line-odds units. A London mulligan sees seven
cards, so the line odds of a six barely drop: without this, lines alone over-mulligan."""
REFERENCE_VOTE = (0.10, 0.15, 100.0)
"""The reference's verdict counts base + up to extra (by |score - threshold| / scale) in
line-odds units: overriding it takes a clear disagreement."""
FAMILY_SIMILARITY = 0.8
"""Lists this close (Jaccard on main-deck copies) are one family: saved copies of a deck."""
LEVERS = frozenset({"mulligan", "play", "target"})
LINES_USED = 8
"""As `effect_graph.hands`: the union of the best eight lines."""
MULLIGAN_SAMPLES = 600
KEPT_HAND_SAMPLES = 400
OUTSIDE_LIST = 0.02
"""Likelihood factor of one revealed card a deck's list does not hold (a soft rule-out)."""
PLAY_MARGIN = 40.0
"""A line action may replace the reference's choice when it scores at most this much lower."""
SETUP, DEPLOY = 3, 2
COST_KEY_WORDS = ("exile", "discard", "sacrific", "delve", "escape", "pitch", "cost")
"""An action's `decisions` key naming cards it spends (Force of Will's exiled card, delve)."""
SPENDING_ROLES = {"inHand", "pitch"}
"""Roles where a piece is used by staying in hand: casting it is a lesser use."""


# -- deck lists and line weights ----------------------------------------------------------------


def deck_counts(cards: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Main-deck copies by name: Engine cards come one entry per copy (their `quantity`, when
    present, repeats the snapshot's count); a decklist has one entry per name with `quantity`."""
    entries: list[tuple[str, int]] = []
    for card in cards:
        definition = card.get("definition")
        source = definition if isinstance(definition, Mapping) else card
        if card.get("isSideboard") or card.get("isToken") or card.get("isGamePiece")                 or source.get("isSideboard") or card.get("section") in {"sideboard", "considering"}:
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


def line_card_weights(lines: Sequence[FoundLine]) -> dict[str, float]:
    """How much of a deck's line value rests on each card: the sum of the scores
    (impact x mean P by turn) of the lines it is a piece of, split among a group's
    alternatives (cutting one of three interchangeable pieces costs a third)."""
    weights: dict[str, float] = defaultdict(float)
    for line in lines[:LINES_USED]:
        for group in line.groups:
            cards = group.cards()
            for card in cards:
                weights[card] += line.score / len(cards)
    return {card: round(value, 5) for card, value in weights.items()}


def online_turn(evaluator: HandEvaluator, order: Sequence[str], hand_size: int) -> int | None:
    """First turn some line is online for this library order (land engines included), up to the
    evaluator's horizon. Not `HandEvaluator.first_turn`, which is the turn the opponent is dead:
    the keep rule reads the plan coming online (`KEEP_TURNS`), not the clock it installs."""
    return min((t for t in evaluator.clock.row(order, hand_size) if t is not None), default=None)


def online_value(evaluator: HandEvaluator, order: Sequence[str], hand_size: int) -> list[float]:
    """Per turn T, the size of the plan online by then: the largest impact (`win.impact`) of a line
    online by T. A 1/1 online is 0.15 of a plan, the combo 1: small threats do not pass for the plan."""
    row = evaluator.clock.row(order, hand_size)
    lines = evaluator.clock.lines
    out = []
    for turn in range(1, evaluator.horizon + 1):
        out.append(max((lines[i].impact for i, t in enumerate(row) if t is not None and t <= turn and i < len(lines)),
                       default=0.0))
    return out


def mulligan_baseline(evaluator: HandEvaluator, size: int, *, samples: int = MULLIGAN_SAMPLES,
                      seed: int = 20261212) -> list[float]:
    """The expected plan online by turn T (`online_value`) after a London mulligan to `size` cards,
    sampled: draw seven, bottom 7 - size cards with `HandEvaluator.bottom`, play the rest."""
    deck = evaluator.deck
    library = [n for n, k in deck.copies.items() for _ in range(k)]
    rng = random.Random(seed + size)
    hits = [0.0] * evaluator.horizon
    for _ in range(samples):
        rng.shuffle(library)
        hand = library[:7]
        bottomed: list[str] = []
        while len(hand) > size:
            bottomed.append(hand.pop(evaluator.bottom(hand)))
        for t, value in enumerate(online_value(evaluator, hand + library[7:] + bottomed, size)):
            hits[t] += value
    return [round(h / samples, 4) for h in hits]


def kept_hand_curve(evaluator: HandEvaluator, kept: Sequence[str], seen: Sequence[str], *,
                    samples: int = KEPT_HAND_SAMPLES, seed: int = 7) -> list[float]:
    """The expected plan online by turn T (`online_value`) with these `kept` cards, the other `seen`
    cards on the bottom."""
    rest = Counter(evaluator.deck.copies) - Counter(seen)
    library = list(rest.elements())
    bottom = [card for card in (Counter(seen) - Counter(kept)).elements()]
    rng = random.Random(seed)
    hits = [0.0] * evaluator.horizon
    for _ in range(samples):
        rng.shuffle(library)
        for t, value in enumerate(online_value(evaluator, [*kept, *library, *bottom], len(kept))):
            hits[t] += value
    return [round(h / samples, 4) for h in hits]


# -- the opponent's deck, inferred ----------------------------------------------------------------


class DeckPosterior:
    """P(opponent plays deck d | the cards they revealed), over a pool of lists.

    Uniform prior over families (`families`: deck id -> family id; a family's lists
    share its prior), so three saved copies of one deck do not outweigh another
    deck. The likelihood of the revealed multiset is hypergeometric,
    prod_n C(c_n, k_n) / C(N, K); a revealed card beyond a list's copies counts
    `OUTSIDE_LIST` instead of zero, so a misread or a sideboard card does not
    rule a deck out for good. Cards no pool deck holds (tokens) are ignored.
    """

    def __init__(self, pool: Mapping[str, Mapping[str, int]], *, outside: float = OUTSIDE_LIST,
                 families: Mapping[str, str] | None = None) -> None:
        self.pool = {deck_id: dict(counts) for deck_id, counts in pool.items() if counts}
        self.families = {deck_id: (families or {}).get(deck_id, deck_id) for deck_id in self.pool}
        sizes = Counter(self.families.values())
        self.prior = {deck_id: -math.log(sizes[family]) for deck_id, family in self.families.items()}
        self.known = {name for counts in self.pool.values() for name in counts}
        self.outside = math.log(outside)
        self.revealed: Counter[str] = Counter()

    def observe(self, visible: Mapping[str, int]) -> bool:
        """Raise each name's count to what is visible now; True when it changed."""
        changed = False
        for name, count in visible.items():
            if name in self.known and count > self.revealed[name]:
                self.revealed[name] = count
                changed = True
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
        if not self.pool:
            return {}
        logs = {deck_id: self.log_likelihood(deck_id) + self.prior[deck_id] for deck_id in self.pool}
        top = max(logs.values())
        weights = {deck_id: math.exp(value - top) for deck_id, value in logs.items()}
        total = sum(weights.values())
        return {deck_id: w / total for deck_id, w in weights.items()}

    def top(self, count: int = 1) -> list[tuple[str, float]]:
        ranked = sorted(self.probabilities().items(), key=lambda item: (-item[1], item[0]))
        return ranked[:count]

    def family_probabilities(self) -> dict[str, float]:
        totals: dict[str, float] = defaultdict(float)
        for deck_id, p in self.probabilities().items():
            totals[self.families[deck_id]] += p
        return dict(totals)

    def top_family(self, count: int = 1) -> list[tuple[str, float]]:
        ranked = sorted(self.family_probabilities().items(), key=lambda item: (-item[1], item[0]))
        return ranked[:count]


def deck_families(pool: Mapping[str, Mapping[str, int]], *,
                  similarity: float = FAMILY_SIMILARITY) -> dict[str, str]:
    """Deck id -> family id (the family's smallest deck id): lists linked by a chain of
    pairs at least `similarity` alike (Jaccard on copies) are one family."""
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


def list_similarity(a: Mapping[str, int], b: Mapping[str, int]) -> float:
    shared = sum(min(n, b.get(name, 0)) for name, n in a.items())
    union = sum(a.values()) + sum(b.values()) - shared
    return shared / union if union else 0.0


# -- cached analyses ---------------------------------------------------------------------------


@dataclass
class SideAnalysis:
    """One deck's lines on the play or on the draw, ready to evaluate hands."""

    search: LineSearch
    lines: list[FoundLine]
    baselines: dict[int, list[float]]
    _evaluator: HandEvaluator | None = None

    @property
    def evaluator(self) -> HandEvaluator:
        from .effect_graph.hands import HandEvaluator

        if self._evaluator is None:
            self._evaluator = HandEvaluator(self.search, self.lines[:LINES_USED])
        return self._evaluator


class LineLibrary:
    """The cache written by `scripts/line_agent_benchmark.py prepare`:
    `pool.json` (every deck's list and line weights) and `lines/<deck id>.pkl`."""

    def __init__(self, cache: Path | None = None, *, pool: Mapping[str, Mapping[str, Any]] | None = None) -> None:
        self.cache = cache
        if pool is None:
            import json

            path = cache / "pool.json" if cache else None
            pool = json.loads(path.read_text("utf-8")) if path and path.is_file() else {}
        self.pool: dict[str, Mapping[str, Any]] = dict(pool)
        self._sides: dict[tuple[str, bool], SideAnalysis | None] = {}
        self._families: dict[str, str] | None = None

    def lists(self) -> dict[str, dict[str, int]]:
        return {deck_id: dict(entry.get("main") or {}) for deck_id, entry in self.pool.items()}

    def families(self) -> dict[str, str]:
        if self._families is None:
            self._families = deck_families(self.lists())
        return self._families

    def posterior(self) -> DeckPosterior:
        return DeckPosterior(self.lists(), families=self.families())

    def weights(self, deck_id: str) -> Mapping[str, float]:
        return dict((self.pool.get(deck_id) or {}).get("lineWeights") or {})

    def identify(self, counts: Mapping[str, int]) -> str | None:
        """The pool deck whose main list is this one (the closest when none is equal); among
        identical lists (saved copies of one deck), one whose analysis is cached."""
        best: tuple[float, bool, str] | None = None
        for deck_id, entry in self.pool.items():
            score = list_similarity(counts, entry.get("main") or {})
            key = (score, self.analysed(deck_id), deck_id)
            if best is None or key > best:
                best = key
        return best[2] if best and best[0] >= 0.8 else None

    def analysed(self, deck_id: str) -> bool:
        if any(key[0] == deck_id and value is not None for key, value in self._sides.items()):
            return True
        return bool(self.cache and (self.cache / "lines" / f"{deck_id}.pkl").is_file())

    def side(self, deck_id: str, on_the_play: bool) -> SideAnalysis | None:
        key = (deck_id, on_the_play)
        if key not in self._sides:
            self._sides[key] = self._load(deck_id, on_the_play)
        return self._sides[key]

    def put(self, deck_id: str, on_the_play: bool, analysis: SideAnalysis | None) -> None:
        self._sides[(deck_id, on_the_play)] = analysis

    def _load(self, deck_id: str, on_the_play: bool) -> SideAnalysis | None:
        path = self.cache / "lines" / f"{deck_id}.pkl" if self.cache else None
        if path is None or not path.is_file():
            return None
        with path.open("rb") as handle:
            data = pickle.load(handle)  # our own cache file, written by the prepare step
        entry = data.get("play" if on_the_play else "draw")
        if not entry or not entry.get("lines"):
            return None
        return SideAnalysis(entry["search"], list(entry["lines"]), dict(entry.get("baselines") or {}))


# -- per game state and diagnostics -------------------------------------------------------------


@dataclass
class LineStats:
    counters: Counter[str] = field(default_factory=Counter)
    inference: list[dict[str, Any]] = field(default_factory=list)
    mulligans: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"counters": dict(self.counters), "inference": self.inference, "mulligans": self.mulligans}


@dataclass
class _GameState:
    deck_id: str | None
    posterior: DeckPosterior
    history: list[dict[str, Any]]
    on_the_play: bool | None = None
    games: int = 0


@dataclass(frozen=True)
class _Piece:
    line: int
    group: int
    role: str
    phase: str
    land: bool


# -- feasibility of a cut ------------------------------------------------------------------------


def _walk(value: Any) -> list[Mapping[str, Any]]:
    found: list[Mapping[str, Any]] = []
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, Mapping):
            found.append(item)
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return found


def _is_indestructible(card: Card) -> bool:
    for node in _walk(card.rules) + _walk(card.raw.get("keywords")):
        if any(isinstance(v, str) and v.casefold() == "indestructible" for v in node.values()):
            return True
    return any(isinstance(v, str) and v.casefold() == "indestructible"
               for v in card.raw.get("keywords", []) or [])


def cut_feasible(source: Card | None, target: Card) -> bool:
    """False when the source's only effect on its target cannot remove it: fixed damage
    below the target's toughness, or destroy against an indestructible permanent."""
    if source is None:
        return True
    effects = [node for node in _walk(source.rules) if isinstance(node.get("kind"), str)]
    kinds = {str(node["kind"]) for node in effects}
    removal = {k for k in kinds if "exile" in k.casefold() or k in {
        "destroyPermanent", "returnToHand", "moveToLibrary", "sacrificePermanent", "counterStackObject"}}
    damage = [node for node in effects if node["kind"] == "dealDamage"]
    if damage and not removal and target.is_type("Creature"):
        amounts = [node.get("amount") for node in damage]
        fixed = [int(a["value"]) for a in amounts if isinstance(a, Mapping) and a.get("kind") == "integer"
                 and isinstance(a.get("value"), int)]
        if fixed and len(fixed) == len(amounts) and max(fixed) < target.toughness:
            return False
    destroys = "destroyPermanent" in kinds
    other_removal = removal - {"destroyPermanent"}
    return not (destroys and not other_removal and not damage and _is_indestructible(target))


# -- the agent ------------------------------------------------------------------------------------


class LineAgent(ForgeReferenceAgent):
    """`ForgeReferenceAgent` with line-driven mulligans, play order and targets."""

    def __init__(self, library: LineLibrary, profile: ForgeReferenceProfile | str = ForgeReferenceProfile.BALANCED,
                 *, levers: Sequence[str] = tuple(LEVERS), **kwargs: Any) -> None:
        super().__init__(profile, **kwargs)
        unknown = set(levers) - LEVERS
        if unknown:
            raise ValueError(f"unknown levers: {sorted(unknown)}")
        self.library = library
        self.levers = frozenset(levers)
        self.stats = LineStats()
        self._games: dict[str, _GameState] = {}

    # -- game state ------------------------------------------------------------------------------

    async def on_game_start(self, game: Game, known_deck: list[dict[str, object]]) -> None:
        await super().on_game_start(game, known_deck)
        counts = deck_counts(known_deck)
        state = _GameState(self.library.identify(counts) if counts else None, self.library.posterior(), [])
        self._games[game.player_id] = state
        self.stats.inference.append({"myDeck": state.deck_id, "game": 1, "history": state.history})

    def _state(self, game: Game) -> _GameState | None:
        return self._games.get(game.player_id)

    async def on_observation(self, game: Game) -> None:
        await super().on_observation(game)
        state = self._state(game)
        if state is None:
            return
        if state.posterior.observe(_opponent_visible(game)):
            top = state.posterior.top_family(1)
            if top and (not state.history or state.history[-1]["top"] != top[0][0]):
                state.history.append({"turn": game.turn, "top": top[0][0], "p": round(top[0][1], 3),
                                      "revealed": sum(state.posterior.revealed.values())})

    def _new_game(self, game: Game) -> None:
        """A best-of-three match is one context: a new game starts at its first mulligan
        decision. Who starts is read again; what the opponent revealed is remembered."""
        state = self._state(game)
        if state is None:
            return
        state.on_the_play = None
        state.games += 1
        if state.games > 1:
            state.history = []
            top = state.posterior.top_family(1) if state.posterior.revealed else []
            if top:
                state.history.append({"turn": 0, "top": top[0][0], "p": round(top[0][1], 3),
                                      "revealed": sum(state.posterior.revealed.values())})
            self.stats.inference.append({"myDeck": state.deck_id, "game": state.games, "history": state.history})

    def _side(self, decision: Decision) -> SideAnalysis | None:
        state = self._state(decision.game)
        if state is None or state.deck_id is None:
            return None
        if state.on_the_play is None:
            state.on_the_play = _on_the_play(decision.game)
        return self.library.side(state.deck_id, state.on_the_play)

    # -- lever 1: mulligan ---------------------------------------------------------------------

    async def choose_mulligan(self, decision: Decision) -> DecisionResult:
        reference = await super().choose_mulligan(decision)
        explained = dict(self.last_decision_explanation or {})
        if self._mulligan_count(decision) == 0:
            self._new_game(decision.game)
        if "mulligan" not in self.levers:
            return reference
        side = self._side(decision)
        hand = [card.name for card in decision.game.me.hand]
        keep_action, mull_action = decision.first("keepHand"), decision.first("takeMulligan")
        if side is None or keep_action is None or mull_action is None or len(hand) != 7 \
                or any(name not in side.search.deck.copies for name in hand):
            self.stats.counters["mulligan.fallback"] += 1
            return reference
        taken = self._mulligan_count(decision)
        size = 7 - taken
        if size <= 4:
            # As the reference: a four-card hand is kept.
            return reference
        evaluator = side.evaluator
        kept = list(hand)
        while len(kept) > size:
            kept.pop(self._bottom_index(side, kept))
        curve = kept_hand_curve(evaluator, kept, hand)
        target = side.baselines.get(size - 1)
        if not target:
            self.stats.counters["mulligan.fallback"] += 1
            return reference
        reference_id = reference.id if isinstance(reference, Action) else str(getattr(reference, "action_id", reference))
        reference_keeps = reference_id == keep_action.id
        p_keep, p_next = line_odds(curve), line_odds(target)
        margin = keep_margin(p_keep, p_next, reference_keeps, explained.get("score"), explained.get("threshold"))
        keep = margin >= 0
        chosen = keep_action if keep else mull_action
        self.stats.counters["mulligan.decisions"] += 1
        if chosen.id != reference_id:
            self.stats.counters["mulligan.override"] += 1
            self.stats.counters["mulligan.override." + ("keep" if keep else "mulligan")] += 1
        self.stats.mulligans.append({"size": size, "p": round(p_keep, 4), "next": round(p_next, 4),
                                     "margin": round(margin, 4), "keep": keep, "referenceKeep": reference_keeps})
        self.last_decision_explanation = {
            "kind": "mulligan", "lever": "lines", "handSize": size, "pLine": round(p_keep, 4),
            "afterMulligan": round(p_next, 4), "cardValue": CARD_VALUE, "margin": round(margin, 4),
            "referenceKeeps": reference_keeps, "choice": chosen.kind,
        }
        return chosen

    def _bottom_index(self, side: SideAnalysis, hand: Sequence[str]) -> int:
        """The card to put back: never a piece of the hand's best line."""
        protected = _best_line_pieces(side, hand)
        evaluator = side.evaluator
        spare = [i for i, card in enumerate(hand) if i not in protected]
        if not spare:
            return evaluator.bottom(hand)
        # `HandEvaluator.bottom` ranks the spare cards (extra land first, then non-pieces).
        rest = [hand[i] for i in spare]
        return spare[evaluator.bottom(rest)]

    async def choose_mulligan_bottom(self, decision: Decision) -> DecisionResult:
        reference = await super().choose_mulligan_bottom(decision)
        side = self._side(decision) if "mulligan" in self.levers else None
        candidates = decision.actions_of("bottomCard")
        if side is None or not candidates:
            return reference
        hand_cards = decision.game.me.hand
        names = [card.name for card in hand_cards]
        if any(name not in side.search.deck.copies for name in names):
            return reference
        protected = {hand_cards[i].id for i in _best_line_pieces(side, names)}
        reference_card = decision.card_for(reference) if isinstance(reference, Action) else None
        if reference_card is None or reference_card.id not in protected:
            return reference
        # The reference would bottom a piece of the best line: take its best-ranked other card.
        open_actions = [a for a in candidates if (card := decision.card_for(a)) is not None
                        and card.id not in protected]
        if not open_actions:
            return reference
        policy = self._policy_for(decision)
        from .strategic_graph import mulligan_bottom_value

        selected = min(open_actions, key=lambda a: (
            mulligan_bottom_value(decision.card_for(a), decision.game.me.hand, policy), a.id))  # type: ignore[arg-type]
        self.stats.counters["bottom.override"] += 1
        self.last_decision_explanation = {"kind": "mulliganBottom", "lever": "lines", "choice": selected.id,
                                          "kept": sorted(c.name for c in hand_cards if c.id in protected)}
        return selected

    # -- lever 2 and 3: priority -----------------------------------------------------------------

    async def choose_priority(self, decision: Decision) -> DecisionResult:
        graph = WeightedDecisionGraph(self._policy_for(decision))
        scores = [self._apply_preferences(decision, graph.score_priority(decision, action))
                  for action in self._strategic_actions(decision)]
        if not scores:
            return self._safe_default(decision)
        reference = self._choose_scored(decision, scores, kind="priority")
        by_id = {s.action_id: s for s in scores}
        actions = {a.id: a for a in decision.actions}
        selected = reference
        if "target" in self.levers:
            selected = self._target_lever(decision, reference, scores, actions)
        if selected is reference and "play" in self.levers:
            selected = self._line_lever(decision, reference, by_id, actions)
        return selected

    def _target_lever(self, decision: Decision, reference: Action, scores: Sequence[ActionScore],
                      actions: Mapping[str, Action]) -> Action:
        """Same card, same kind, other target: the opponent card carrying the most line weight."""
        threat = self._threats(decision.game)
        targets = _opponent_targets(decision, reference)
        if not threat or not targets:
            return reference
        source = decision.card_for(reference)
        siblings = [a for a in decision.actions if a.kind == reference.kind
                    and a.card_instance_id == reference.card_instance_id and _opponent_targets(decision, a)]
        reference_score = {s.action_id: s.total for s in scores}

        def value(action: Action) -> tuple[int, float, float]:
            cards = _opponent_targets(decision, action)
            feasible = all(cut_feasible(source, card) for card in cards)
            weight = sum(threat.get(card.name, 0.0) for card in cards)
            return int(feasible), weight, reference_score.get(action.id, -1e9)

        best = max(siblings, key=lambda a: (*value(a), a.id))
        current, best_value = value(reference), value(best)
        if not current[0] and not best_value[0]:
            # No target of this card can be removed: take the reference's best other action.
            others = sorted((s for s in scores if (a := actions.get(s.action_id)) is not None
                             and a.card_instance_id != reference.card_instance_id),
                            key=lambda s: (s.total, s.action_id), reverse=True)
            if others:
                self.stats.counters["target.infeasibleSkipped"] += 1
                return actions[others[0].action_id]
            return reference
        if best.id == reference.id or best_value[:2] <= current[:2]:
            return reference
        self.stats.counters["target.override"] += 1
        self.last_decision_explanation = {
            "kind": "priority", "lever": "targets", "choice": best.id, "reference": reference.id,
            "targets": [c.name for c in _opponent_targets(decision, best)],
            "lineWeight": round(best_value[1], 4), "referenceWeight": round(current[1], 4),
        }
        return best

    def _line_lever(self, decision: Decision, reference: Action, by_id: Mapping[str, ActionScore],
                    actions: Mapping[str, Action]) -> Action:
        game = decision.game
        if not game.is_my_turn or game.stack or "main" not in game.step.casefold():
            return reference
        side = self._side(decision)
        if side is None:
            return reference
        line = _best_reachable_line(side, game)
        if line is None:
            return reference
        pieces = _line_pieces(side, line)
        lands = side.search.deck.lands
        have = {c for card in game.me.battlefield for u in lands.get(card.name, ()) for c in u}
        # Colours the line needs that no land in play gives yet.
        needed = _line_colors(side.lines[line]) - have
        reference_score = by_id[reference.id].total if reference.id in by_id else 0.0
        setup_done = _setup_done(side.lines[line], game)

        def progress(action: Action) -> int:
            card = decision.card_for(action)
            if card is None or action.kind == "passPriority":
                return 0
            piece = pieces.get(card.name)
            if action.kind == "playLand":
                if piece is not None and piece.land:
                    return SETUP
                units = lands.get(card.name, ())
                return 1 if needed and any(set(u) & needed for u in units) else 0
            if piece is None or piece.role in SPENDING_ROLES or piece.land:
                return 0
            if not _in_hand(game, card):
                return 0
            if piece.phase == "setup":
                return SETUP
            # A deploy piece cast before its setup is done is wasted (Reanimate before Entomb).
            return DEPLOY if setup_done else 0

        def spends_piece(action: Action) -> bool:
            card = decision.card_for(action)
            if card is not None and action.kind not in {"playLand", "passPriority"}:
                piece = pieces.get(card.name)
                if piece is not None and piece.role in SPENDING_ROLES:
                    return True
            for instance_id in _cost_cards(action):
                used = game.card(instance_id)
                if used is not None and used.name in pieces and (card is None or used.id != card.id):
                    return True
            return False

        current = progress(reference)
        candidates = [a for a in actions.values() if a.id in by_id and progress(a) > current
                      and not spends_piece(a) and by_id[a.id].total >= reference_score - PLAY_MARGIN
                      and (reference.kind == "playLand") == (a.kind == "playLand")]
        if candidates:
            best = max(candidates, key=lambda a: (progress(a), by_id[a.id].total, a.id))
            self.stats.counters["play.override"] += 1
            self.stats.counters[f"play.override.{best.kind}"] += 1
            self._explain_line(side, line, best, reference, "advance")
            return best
        if spends_piece(reference):
            alternatives = sorted((s for s in by_id.values() if s.action_id in actions
                                   and not spends_piece(actions[s.action_id])),
                                  key=lambda s: (s.total, s.action_id), reverse=True)
            if alternatives:
                best = actions[alternatives[0].action_id]
                self.stats.counters["play.keepPiece"] += 1
                self._explain_line(side, line, best, reference, "keep a line piece")
                return best
        return reference

    def _explain_line(self, side: SideAnalysis, line: int, action: Action, reference: Action, why: str) -> None:
        self.last_decision_explanation = {
            "kind": "priority", "lever": "lines", "reason": why, "choice": action.id, "reference": reference.id,
            "line": list(side.lines[line].goal), "family": side.lines[line].family,
        }

    # -- lever 3: staged targets and the opponent's hand ---------------------------------------------

    def _choose_casting_targets(self, decision: Decision, choice: dict[str, Any],
                                cards: list[tuple[str, Card]]) -> DecisionResult:
        reference = super()._choose_casting_targets(decision, choice, cards)
        if "target" not in self.levers:
            return reference
        return self._reorder_targets(decision, choice, cards, reference, self._threats(decision.game))

    def _reorder_targets(self, decision: Decision, choice: Mapping[str, Any], cards: list[tuple[str, Card]],
                         reference: DecisionResult, threat: Mapping[str, float]) -> DecisionResult:
        me = decision.game.me.id
        opposing = [(i, c) for i, c in cards if (c.controller or c.owner) not in {"", me}]
        selected = self._explained_selection()
        if not threat or not opposing or not selected:
            return reference
        source_id = str(choice.get("decisionId", "")).split(":")[1] if ":" in str(choice.get("decisionId", "")) else ""
        source = decision.game.card(source_id)
        count = sum(1 for i in selected if any(i == j for j, _ in opposing))
        if not count:
            return reference
        ranked = sorted(opposing, key=lambda item: (-int(cut_feasible(source, item[1])),
                                                     -threat.get(item[1].name, 0.0),
                                                     selected.index(item[0]) if item[0] in selected else 99,
                                                     item[0]))
        if not any(threat.get(c.name, 0.0) for _, c in ranked) and all(cut_feasible(source, c) for _, c in ranked):
            return reference
        chosen = [i for i, _ in ranked[:count]] + [i for i in selected if not any(i == j for j, _ in opposing)]
        if sorted(chosen) != sorted(selected):
            self.stats.counters["target.override"] += 1
            self.stats.counters["target.override.staged"] += 1
            self.last_decision_explanation = {"kind": "resolutionChoice", "lever": "targets",
                                              "choice": "castingTargets", "selectedCardIds": chosen,
                                              "reference": selected}
        return decision.choose_cards(*chosen)

    async def choose_resolution(self, decision: Decision) -> DecisionResult:
        reference = await super().choose_resolution(decision)
        choice = decision.choice or {}
        if "target" not in self.levers or choice.get("kind") != "cardSelection" or str(choice.get("decisionId", "")).startswith("castingTargets:"):
            return reference
        threat = self._threats(decision.game)
        ids = [str(v) for v in choice.get("candidateCardInstanceIds", []) or []]
        cards = [c for i in ids if (c := decision.game.card(i)) is not None]
        me = decision.game.me.id
        minimum, maximum = int(choice.get("minimum", 0)), int(choice.get("maximum", 0))
        hand_ids = {c.id for p in decision.game.opponents for c in p.hand}
        if not threat or not cards or len(cards) != len(ids) or minimum != maximum or minimum < 1 \
                or any((c.controller or c.owner) in {"", me} or c.id not in hand_ids for c in cards):
            return reference
        # Taking from the opponent's hand (discard, exile): the cards carrying their lines first.
        ranked = sorted(cards, key=lambda c: (-threat.get(c.name, 0.0), ids.index(c.id)))
        if not threat.get(ranked[0].name, 0.0):
            return reference
        chosen = [c.id for c in ranked[:minimum]]
        previous = self._explained_selection()
        if sorted(chosen) != sorted(previous):
            self.stats.counters["target.override"] += 1
            self.stats.counters["target.override.hand"] += 1
        self.last_decision_explanation = {"kind": "resolutionChoice", "lever": "targets", "choice": "opponentHand",
                                          "selectedCardIds": chosen, "reference": previous}
        return decision.choose_cards(*chosen)

    def _explained_selection(self) -> list[str]:
        """The card ids the reference just selected (it records them in its explanation)."""
        value = (self.last_decision_explanation or {}).get("selectedCardIds")
        return [str(v) for v in value] if isinstance(value, list) else []

    def _threats(self, game: Game) -> dict[str, float]:
        """Line weight of each opponent card, averaged over the deck posterior.
        Empty until an opponent card has been seen: no guess from the prior alone."""
        state = self._state(game)
        if state is None or not state.posterior.revealed:
            return {}
        threat: dict[str, float] = defaultdict(float)
        for deck_id, p in state.posterior.probabilities().items():
            if p < 0.01:
                continue
            for card, weight in self.library.weights(deck_id).items():
                threat[card] += p * weight
        return dict(threat)


# -- helpers ----------------------------------------------------------------------------------------


def line_odds(curve: Sequence[float]) -> float:
    """Mean P(some line by turn T) over `KEEP_TURNS` (the curve's last turn when shorter)."""
    if not curve:
        return 0.0
    return sum(curve[min(turn, len(curve)) - 1] for turn in KEEP_TURNS) / len(KEEP_TURNS)


def keep_margin(p_keep: float, p_next: float, reference_keeps: bool,
                score: object = None, threshold: object = None) -> float:
    """Value of keeping minus value of mulliganing, in line-odds units; keep iff >= 0.

    Keeping is worth the hand's line odds plus the card a mulligan loses; mulliganing,
    the odds after it. The reference's verdict adds its vote for its side, larger the
    further its hand score is from its threshold."""
    base, extra, scale = REFERENCE_VOTE
    confidence = 0.0
    if isinstance(score, (int, float)) and isinstance(threshold, (int, float)):
        confidence = min(extra, abs(float(score) - float(threshold)) / scale)
    vote = base + confidence
    return p_keep + CARD_VALUE - p_next + (vote if reference_keeps else -vote)


def _on_the_play(game: Game) -> bool:
    """The starting player is the active one during mulligans and turn 1."""
    raw = game.raw
    starting = raw.get("startingPlayer")
    if isinstance(starting, int) and 0 <= starting < len(game.players):
        return game.players[starting].id == game.player_id
    active = game.active_player
    return active is None or active.id == game.player_id


def _opponent_visible(game: Game) -> Counter[str]:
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
    visible.pop("Unknown card", None)
    visible.pop("Hidden card", None)
    return visible


def _opponent_targets(decision: Decision, action: Action) -> list[Card]:
    opponents = {p.id for p in decision.game.opponents}
    found = [c for c in decision.target_permanents(action) if c.controller in opponents]
    for stack_id in action.target_stack_ids:
        for item in decision.game.stack:
            if str(item.get("id") or item.get("stackId") or "") == stack_id and isinstance(item.get("card"), dict) \
                    and str(item.get("controller") or "") in opponents:
                found.append(Card(item["card"]))
    return found


def _cost_cards(action: Action) -> list[str]:
    """Card instances an action spends as a cost (exiled, discarded, sacrificed)."""
    decisions = action.raw.get("decisions")
    if not isinstance(decisions, dict):
        return []
    found: list[str] = []
    for key, value in decisions.items():
        if not any(word in key.casefold() for word in COST_KEY_WORDS):
            continue
        if isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    found.append(item)
                elif isinstance(item, Mapping) and isinstance(item.get("instanceId"), str):
                    found.append(str(item["instanceId"]))
    return found


def _in_hand(game: Game, card: Card) -> bool:
    return any(c.id == card.id for c in game.me.hand)


def _line_pieces(side: SideAnalysis, index: int) -> dict[str, _Piece]:
    line = side.lines[index]
    pieces: dict[str, _Piece] = {}
    for g, group in enumerate(line.groups):
        for card in group.cards():
            pieces.setdefault(card, _Piece(index, g, group.role, group.phase, group.land))
    return pieces


def _line_colors(line: FoundLine) -> set[str]:
    return {c for g in line.groups for a in g.alternatives for cost in (a.cost, a.then) for c, _ in cost[1]}


def _setup_done(line: FoundLine, game: Game) -> bool:
    """Every setup group is used (on the battlefield or resolved into the graveyard),
    or, for a piece that works from the hand, held."""
    me = game.me
    used = {c.name for zone in ("battlefield", "graveyard", "exile") for c in me.zone(zone)}
    held = {c.name for c in me.hand}
    for group in line.groups:
        if group.phase != "setup":
            continue
        zone = held if group.role in SPENDING_ROLES else used
        if not any(card in zone for card in group.cards()):
            return False
    return True


def _best_line_pieces(side: SideAnalysis, hand: Sequence[str]) -> set[int]:
    """Indexes of hand cards that fill a group of the hand's best line (one card per group)."""
    best: tuple[float, int] | None = None
    for i, line in enumerate(side.lines[:LINES_USED]):
        filled = sum(1 for g in line.groups if any(card in hand for card in g.cards()))
        value = (filled / len(line.groups)) * line.score if line.groups else 0.0
        if best is None or value > best[0]:
            best = (value, i)
    if best is None or best[0] <= 0:
        return set()
    protected: set[int] = set()
    for group in side.lines[best[1]].groups:
        for i, card in enumerate(hand):
            if i not in protected and card in group.cards():
                protected.add(i)
                break
    return protected


def _best_reachable_line(side: SideAnalysis, game: Game) -> int | None:
    """The line with the best value given what is already in hand or in play;
    a line some group of which has no copy left (all used or exiled) is out."""
    me = game.me
    hand = Counter(c.name for c in me.hand)
    board = Counter(c.name for c in me.battlefield)
    gone = Counter(c.name for zone in ("graveyard", "exile") for c in me.zone(zone))
    copies = side.search.deck.copies
    best: tuple[float, int] | None = None
    for i, line in enumerate(side.lines[:LINES_USED]):
        value = line.score
        complete = True
        reachable = True
        for group in line.groups:
            cards = group.cards()
            if any(board[c] for c in cards):
                continue
            complete = False
            if group.phase == "setup" and any(gone[c] for c in cards):
                continue  # a setup spell already resolved (Entomb in the graveyard)
            if any(hand[c] for c in cards):
                continue
            left = sum(copies.get(c, 0) - hand[c] - board[c] - gone[c] for c in cards)
            if left <= 0:
                reachable = False
                break
            value *= 0.35
        if not reachable or complete:
            continue
        if best is None or value > best[0]:
            best = (value, i)
    return best[1] if best else None

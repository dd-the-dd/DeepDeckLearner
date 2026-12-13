"""Read compiled playbooks during a game: blend them by what the opponent revealed, keep the
playbook's tracked statistics, and answer the reference agent's plug points by lookup.

- `PlaybookLibrary.load(directory)`: every `<my deck>__<opponent|generic>.json` of a folder,
  with the manual overlays of `overlays.json` merged on top (`apply_overlay`).
- `PlaybookState`: one per game context. A posterior over the opponent decks the
  playbooks know (`inference.DeckPosterior`, families of near-identical lists) and the
  `GameStats` the playbooks declare, both updated from observations.
- `PlaybookView`: the tables blended by the posterior: the generic playbook until the
  opponent is known, `(1 - c) x generic + c x matchup` while the top family has
  probability `c`, the top family alone once `c >= SWITCH`.
- `PlaybookAdvisor`: the view and the stats for one decision, in the strategy graph's
  units (`strategic_graph.GraphAdvisor`).

Multiplayer (Commander, four seats): the generic playbook alone. There is no matchup to infer
with three opponents, so the posterior is never fed and the view never mixes matchup books;
instead, targets and counters lean toward the most threatening opponent (`threat`). The
commander is a card always in hand (`HandModel.always`, the command zone in `_best_line`), whose
line is only reachable this turn when its mana value plus commander tax is affordable.

Nothing here recomputes the effect-graph analysis or the legal actions.
"""

from __future__ import annotations

import copy
import json
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from deepdeck_agent import Action, Card, Decision, Game

from ..strategic_graph import ScoreContribution, permanent_value
from .hand_model import CUT_CAP, HandModel, cut_bonus
from .inference import DeckPosterior, deck_families, list_similarity, on_the_play, opponent_visible
from .threat import opponent_threats

OVERLAY_SCHEMA = "deepdeck-playbook-overlays/v1"
OVERLAY_FILE = "overlays.json"
LEVERS = frozenset({"weights", "priority", "targets", "sequencing", "mulligan", "roles", "choices"})
SWITCH = 0.8
"""The top family's probability from which its playbook is used alone."""
OUTSIDE_MAX = 0.3
"""Above this share of revealed copies outside every list of the top family, the opponent is unknown."""
IDENTIFY = 0.8
"""My deck is the playbook deck whose main list is at least this alike (Jaccard on copies)."""

# Plug-point scales, in the strategy graph's points.
TARGET_POINTS = 400.0
"""Points per unit of threat (a piece worth 0.15 of their line odds: +60)."""
INFEASIBLE = 0.25
"""An answer the IR says cannot remove a target keeps this share of the target's value."""
URGENT = 0.25
"""Urgency per line partner of the target already in play (at most two)."""
PRIORITY_POINTS = 300.0
PRIORITY_CAP = 40.0
SETUP_POINTS = 35.0
DEPLOY_POINTS = 20.0
EARLY_DEPLOY = -20.0
SPEND_PIECE = -50.0
LAND_PIECE = 30.0
MULLIGAN_POINTS = 250.0
MULLIGAN_AWAY = 0.3
"""A mulligan vote needs the hand this far below the next hand's baseline."""
MULLIGAN_DEADZONE = 0.1
"""The hand's value must differ from a mulligan's by this much before the playbook votes."""
CARD_VALUE = 0.12
"""What the card a mulligan loses is worth, in line-odds units."""
BOTTOM_POINTS = 300.0
PIECE_SHARE = 0.25
"""A line piece's bottom value counts this share of its best line's score."""
CHOICE_RATIO = 2.0
CHOICE_MARGIN = 0.5
"""An option dominates when it brings at least twice the cards of the next and half a card more."""
COST_KEY_WORDS = ("exile", "discard", "sacrific", "delve", "escape", "pitch", "cost")
MY_ZONES = ("hand", "battlefield", "graveyard", "exile", "commandZone")
THREAT_FLOOR = 0.5
"""Multiplayer: a permanent of the least threatening opponent keeps this share of its target value
(the most threatening one keeps all of it)."""
THREAT_POINTS = 40.0
"""Multiplayer: points for hitting (or countering) the most threatening opponent, the same
negative for one with no threat at all (`2 x share - 1`)."""
COMMANDER_TAX = 2
"""Extra generic mana per earlier cast of a commander from the command zone."""
LATER = 0.35
"""A line's value per piece it still waits for (drawn, or the mana for the commander)."""


# -- overlays ---------------------------------------------------------------------------------


def _merge(base: Any, patch: Any) -> Any:
    if isinstance(base, dict) and isinstance(patch, Mapping):
        out = dict(base)
        for key, value in patch.items():
            out[key] = _merge(base.get(key), value) if key in base else copy.deepcopy(value)
        return out
    return copy.deepcopy(patch)


OVERLAY_FIELDS = frozenset({"weights", "cards", "targets", "cuts", "choices", "levers"})


def validate_overlay(patch: Any) -> dict[str, Any]:
    """An overlay patches the tables a user edits: node weights, card values, target threats,
    cut feasibility, choices and lever switches. Numbers only where the tables hold numbers."""
    if not isinstance(patch, Mapping):
        raise ValueError("An overlay must be an object.")
    unknown = set(patch) - OVERLAY_FIELDS
    if unknown:
        raise ValueError(f"Unknown overlay fields: {', '.join(sorted(unknown))}.")
    out: dict[str, Any] = {}
    weights = patch.get("weights") or {}
    if not isinstance(weights, Mapping) or not all(isinstance(v, (int, float)) and 0 <= v <= 2
                                                   for v in weights.values()):
        raise ValueError("Overlay weights must be numbers between 0 and 2.")
    if weights:
        out["weights"] = {str(k): float(v) for k, v in weights.items()}
    for name in ("cards", "targets", "cuts", "choices"):
        table = patch.get(name) or {}
        if not isinstance(table, Mapping) or not all(isinstance(v, Mapping) for v in table.values()):
            raise ValueError(f"Overlay {name} must map card names to objects.")
        if table:
            out[name] = json.loads(json.dumps(table))
    levers = patch.get("levers") or {}
    if not isinstance(levers, Mapping) or set(levers) - LEVERS or not all(isinstance(v, bool) for v in levers.values()):
        raise ValueError(f"Overlay levers must switch {', '.join(sorted(LEVERS))} on or off.")
    if levers:
        out["levers"] = dict(levers)
    return out


def apply_overlay(playbook: Mapping[str, Any], *patches: Mapping[str, Any] | None) -> dict[str, Any]:
    """The playbook with manual edits on top. Overlays live in their own file: recompiling a
    playbook never loses them."""
    out = dict(playbook)
    for patch in patches:
        if patch:
            out = _merge(out, patch)
    return out


def read_overlays(directory: Path) -> dict[str, Any]:
    path = directory / OVERLAY_FILE
    try:
        data = json.loads(path.read_text("utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return {}
    entries = data.get("entries") if isinstance(data, Mapping) else None
    return dict(entries) if isinstance(entries, Mapping) else {}


# -- the library -------------------------------------------------------------------------------------


@dataclass
class DeckPlaybooks:
    deck_id: str
    main: dict[str, int]
    generic: dict[str, Any] | None = None
    opponents: dict[str, dict[str, Any]] = field(default_factory=dict)


class PlaybookLibrary:
    def __init__(self, decks: Mapping[str, DeckPlaybooks] | None = None, *, directory: Path | None = None,
                 levers: Iterable[str] = LEVERS) -> None:
        self.decks = dict(decks or {})
        self.directory = directory
        self.levers = frozenset(levers) & LEVERS

    @classmethod
    def from_playbooks(cls, playbooks: Iterable[Mapping[str, Any]], overlays: Mapping[str, Any] | None = None,
                       *, directory: Path | None = None, levers: Iterable[str] = LEVERS) -> PlaybookLibrary:
        overlays = overlays or {}
        decks: dict[str, DeckPlaybooks] = {}
        for playbook in playbooks:
            mine = playbook.get("myDeck") or {}
            deck_id = str(mine.get("id") or "")
            if not deck_id:
                continue
            opponent = (playbook.get("opponent") or {}).get("id")
            merged = apply_overlay(playbook, overlays.get("*"), overlays.get(str(opponent or "generic")))
            entry = decks.setdefault(deck_id, DeckPlaybooks(deck_id, dict(mine.get("main") or {})))
            if opponent:
                entry.opponents[str(opponent)] = merged
            else:
                entry.generic = merged
        return cls(decks, directory=directory, levers=levers)

    @classmethod
    def load(cls, directory: Path, *, levers: Iterable[str] = LEVERS,
             shared: Sequence[Path] = ()) -> PlaybookLibrary:
        """The playbooks of `directory` (an agent's folder, with its overlays), then those of the
        `shared` per-deck folders, which replace an agent's playbook of the same deck and opponent."""
        playbooks = []
        for folder in [directory, *shared]:
            if folder.is_dir():
                for path in sorted(folder.glob("*__*.json")):
                    try:
                        playbooks.append(json.loads(path.read_text("utf-8")))
                    except (OSError, ValueError):
                        continue
        return cls.from_playbooks(playbooks, read_overlays(directory), directory=directory, levers=levers)

    def identify(self, counts: Mapping[str, int]) -> DeckPlaybooks | None:
        best: tuple[float, str] | None = None
        for deck_id, entry in self.decks.items():
            score = list_similarity(counts, entry.main)
            if best is None or (score, deck_id) > best:
                best = (score, deck_id)
        return self.decks[best[1]] if best and best[0] >= IDENTIFY else None

    def start(self, known_deck: Sequence[Mapping[str, Any]]) -> PlaybookState | None:
        from .inference import deck_counts

        counts = deck_counts(known_deck)
        entry = self.identify(counts) if counts else None
        if entry is None or (entry.generic is None and not entry.opponents):
            return None
        return PlaybookState(entry, self.levers)


# -- statistics ---------------------------------------------------------------------------------------


@dataclass
class GameStats:
    """The statistics the playbooks declare (`compiler.tracked_stats`), kept as counters."""

    declared: frozenset[str]
    library: dict[str, int] = field(default_factory=dict)
    """library.composition: copies left by card type."""
    library_size: int = 0
    seen: Counter[str] = field(default_factory=Counter)
    """My cards out of the library (hand, battlefield, graveyard, exile, stack)."""
    opponent_pieces: Counter[str] = field(default_factory=Counter)
    """opponent.linePieces: the opponent's line pieces in play, by name."""
    revision: int = 0

    def snapshot(self, view: PlaybookView | None = None) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if "library.composition" in self.declared:
            out["library.composition"] = {**self.library, "size": self.library_size}
        if "opponent.linePieces" in self.declared:
            out["opponent.linePieces"] = sum(self.opponent_pieces.values())
        if view is not None and "opponent.family" in self.declared:
            out["opponent.family"] = {"top": view.top, "confidence": round(view.confidence, 3)}
        return out


# -- the blended view ------------------------------------------------------------------------------------


def _num(value: Any, default: float = 0.0) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default


class PlaybookView:
    """The playbook tables blended by the opponent posterior (see the module doc)."""

    def __init__(self, generic: Mapping[str, Any] | None, mix: Sequence[tuple[Mapping[str, Any], float]],
                 confidence: float, top: str | None, levers: frozenset[str]) -> None:
        self.generic = generic or {}
        self.mix = [(p, w) for p, w in mix if w > 0]
        self.confidence = confidence if self.mix else 0.0
        self.top = top
        disabled = {k for book in [self.generic, *(p for p, _ in self.mix)]
                    for k, on in (book.get("levers") or {}).items() if on is False}
        self.levers = levers - disabled
        c = self.confidence
        self.weights = self._blend_numbers("weights", default=1.0)
        self.line_value = self._blend_field("cards", "lineValue")
        self.cut_value = {k: c * v for k, v in self._mix_field("cards", "cutValue").items()}
        self.threat = {k: c * v for k, v in self._mix_field("targets", "threat").items()}
        self.line_turn: dict[str, int] = {}
        for book, _ in sorted(self.mix, key=lambda item: -item[1]):
            for name, row in (book.get("targets") or {}).items():
                if isinstance(row.get("lineTurn"), int):
                    self.line_turn.setdefault(name, int(row["lineTurn"]))
        self.cuts: dict[str, dict[str, Any]] = {}
        for book, _ in sorted(self.mix, key=lambda item: -item[1]):
            for source, row in (book.get("cuts") or {}).items():
                merged = self.cuts.setdefault(source, {})
                for target, entry in row.items():
                    merged.setdefault(target, entry)
        self.roles_mine = self._roles("mine")
        self.roles_theirs = self._roles("theirs") if c >= 0.5 else {}
        self.choices = dict(self.generic.get("choices") or {})
        self.types = {k: frozenset(v) for k, v in (self.generic.get("types") or {}).items()}
        self._models: dict[bool, HandModel | None] = {}

    @property
    def books(self) -> list[Mapping[str, Any]]:
        return [self.generic, *(p for p, _ in self.mix)] if self.generic else [p for p, _ in self.mix]

    def _mix_field(self, table: str, key: str) -> dict[str, float]:
        out: dict[str, float] = {}
        for book, w in self.mix:
            for name, row in (book.get(table) or {}).items():
                out[name] = out.get(name, 0.0) + w * _num(row.get(key))
        return out

    def _blend_field(self, table: str, key: str) -> dict[str, float]:
        c = self.confidence
        base = {name: _num(row.get(key)) for name, row in (self.generic.get(table) or {}).items()}
        if not self.mix:
            return base
        mixed = self._mix_field(table, key)
        return {name: (1 - c) * base.get(name, mixed.get(name, 0.0)) + c * mixed.get(name, base.get(name, 0.0))
                for name in set(base) | set(mixed)}

    def _blend_numbers(self, table: str, default: float) -> dict[str, float]:
        c = self.confidence
        base = {k: _num(v, default) for k, v in (self.generic.get(table) or {}).items()}
        names = set(base) | {k for book, _ in self.mix for k in book.get(table) or {}}
        out = {}
        for name in names:
            mixed = sum(w * _num((book.get(table) or {}).get(name), default) for book, w in self.mix)
            out[name] = (1 - c) * base.get(name, default) + c * mixed if self.mix else base.get(name, default)
        return out

    def _roles(self, side: str) -> dict[str, frozenset[str]]:
        out: dict[str, set[str]] = {}
        books = [self.generic] if side == "mine" else []
        if self.confidence >= 0.5:
            books += [book for book, w in self.mix if w >= 0.2]
        for book in books:
            for name, roles in ((book.get("roles") or {}).get(side) or {}).items():
                out.setdefault(name.casefold(), set()).update(str(r) for r in roles)
        return {k: frozenset(v) for k, v in out.items()}

    def lines(self, play: bool) -> list[Mapping[str, Any]]:
        seat = "play" if play else "draw"
        base = list((self.generic.get("sequencing") or {}).get(seat) or [])
        exposure: dict[str, float] = {}
        for book, w in self.mix:
            for line in (book.get("sequencing") or {}).get(seat) or []:
                exposure[str(line.get("id"))] = exposure.get(str(line.get("id")), 0.0) + w * _num(line.get("exposure"))
        if not exposure:
            return base
        c = self.confidence
        return [{**line, "exposure": c * exposure.get(str(line.get("id")), 0.0)} for line in base]

    def hand_model(self, play: bool) -> HandModel | None:
        if play not in self._models:
            table = (self.generic.get("mulligan") or {}).get("play" if play else "draw")
            self._models[play] = HandModel.from_json(table, play) if isinstance(table, Mapping) else None
        return self._models[play]

    def mulligan_baseline(self, play: bool, size: int) -> tuple[float, float] | None:
        """(line value, cut bonus) of a hand after a mulligan to `size`, blended like the tables."""
        seat = "play" if play else "draw"

        def of(book: Mapping[str, Any]) -> tuple[float, float] | None:
            table = (book.get("mulligan") or {}).get(seat) or {}
            value = (table.get("baseline") or {}).get(str(size))
            return None if value is None else (_num(value), _num((table.get("cutBaseline") or {}).get(str(size))))

        base = of(self.generic)
        if base is None:
            return None
        c = self.confidence
        cut = sum(w * (of(book) or (0.0, 0.0))[1] for book, w in self.mix)
        return base[0], c * cut

    def should_concede(self, game: Game) -> bool:
        """TODO(concession): concede when one of their `locks` (playbook, with its `pieces`) is
        assembled on the battlefield and the `outs` to it left in my library are below 2% by the
        horizon. Off until the runtime tracks assembled locks and the outs left."""
        return False


# -- per game ------------------------------------------------------------------------------------------


class PlaybookState:
    def __init__(self, entry: DeckPlaybooks, levers: frozenset[str]) -> None:
        self.entry = entry
        self.levers = levers
        pool = {opp: dict((book.get("opponent") or {}).get("main") or {}) for opp, book in entry.opponents.items()}
        self.posterior = DeckPosterior(pool, families=deck_families(pool))
        declared = {str(s.get("id")) for book in [entry.generic or {}, *entry.opponents.values()]
                    for s in book.get("stats") or [] if isinstance(s, Mapping)}
        self.stats = GameStats(frozenset(declared))
        self.on_the_play: bool | None = None
        self.multiplayer = False
        """More than one opponent at the start (Commander): the generic playbook alone."""
        self.games = 0
        self._view: tuple[int, PlaybookView] | None = None
        self._policies: dict[int, tuple[int, Any]] = {}
        self._pieces = {name for book in entry.opponents.values() for name in book.get("targets") or {}}
        self._typed = {k: frozenset(v) for k, v in ((entry.generic or {}).get("types") or {}).items()}

    def new_game(self, game: Game) -> None:
        self.games += 1
        self.on_the_play = on_the_play(game)
        self.multiplayer = len(game.opponents) > 1

    def observe(self, game: Game) -> None:
        if len(game.opponents) > 1:
            self.multiplayer = True
        if self.posterior.pool and not self.multiplayer:
            self.posterior.observe(opponent_visible(game))
        declared = self.stats.declared
        if "library.composition" in declared:
            seen: Counter[str] = Counter()
            for zone in MY_ZONES:
                for card in game.me.zone(zone):
                    seen[card.name] += 1
            for item in game.stack:
                raw = item.get("card")
                if isinstance(raw, dict) and str(item.get("controller") or raw.get("controller") or "") == game.player_id:
                    seen[Card(raw).name] += 1
            if seen != self.stats.seen:
                self.stats.seen = seen
                main = self.entry.main
                left = {name: max(0, n - seen[name]) for name, n in main.items()}
                types: Counter[str] = Counter()
                for name, n in left.items():
                    for card_type in self._typed.get(name, ()):
                        types[card_type] += n
                self.stats.library = dict(types)
                self.stats.library_size = sum(left.values())
                self.stats.revision += 1
        if "opponent.linePieces" in declared:
            pieces: Counter[str] = Counter(card.name for player in game.opponents for card in player.battlefield
                                           if card.name in self._pieces)
            if pieces != self.stats.opponent_pieces:
                self.stats.opponent_pieces = pieces
                self.stats.revision += 1

    def view(self) -> PlaybookView:
        revision = self.posterior.revision
        if self._view is not None and self._view[0] == revision:
            return self._view[1]
        confidence, top, mix = 0.0, None, []
        if self.posterior.revealed and self.posterior.pool and not self.multiplayer:
            ranked = self.posterior.top_family()
            if ranked is not None and self.posterior.outside_share(ranked[0]) <= OUTSIDE_MAX:
                top, confidence = ranked
                probabilities = self.posterior.probabilities()
                if confidence >= SWITCH:
                    members = {d: p for d, p in probabilities.items() if self.posterior.families[d] == top}
                    total = sum(members.values()) or 1.0
                    mix = [(self.entry.opponents[d], p / total) for d, p in members.items()]
                    confidence = 1.0
                else:
                    kept = {d: p for d, p in probabilities.items() if p >= 0.02}
                    total = sum(kept.values()) or 1.0
                    mix = [(self.entry.opponents[d], p / total) for d, p in kept.items()]
        view = PlaybookView(self.entry.generic, mix, confidence, top, self.levers)
        self._view = (revision, view)
        return view

    def policy(self, base: Any) -> Any:
        """The base strategy policy with the view's node weights and IR roles (cached per view)."""
        from ..strategic_graph import CardRoleTable, StrategyPolicy

        view = self.view()
        key = id(base)
        cached = self._policies.get(key)
        if cached is not None and cached[0] == self.posterior.revision:
            return cached[1]
        weights = dict(base.weights)
        if "weights" in view.levers:
            for node, factor in view.weights.items():
                weights[node] = max(0.0, min(2.0, weights.get(node, 1.0) * factor))
        patterns = tuple(p for p in base.patterns if not isinstance(p, CardRoleTable))
        if "roles" in view.levers:
            table: dict[str, frozenset[str]] = {}
            for name, roles in view.roles_mine.items():
                table[name] = roles
            for name, roles in view.roles_theirs.items():
                table[name] = table.get(name, frozenset()) | roles
            if table:
                patterns = (*patterns, CardRoleTable("playbook-roles", roles=table))
        policy = StrategyPolicy(version=base.version, archetype_mix=base.archetype_mix, weights=weights,
                                deck_adaptation=base.deck_adaptation, temperature=base.temperature,
                                seed=base.seed, patterns=patterns, custom_nodes=base.custom_nodes)
        self._policies[key] = (self.posterior.revision, policy)
        return policy


# -- the advisor (one decision) ------------------------------------------------------------------------------


def _cost_cards(action: Action) -> list[str]:
    """Card instances an action spends as a cost (exiled, discarded, sacrificed)."""
    decisions = action.raw.get("decisions")
    if not isinstance(decisions, dict):
        return []
    found: list[str] = []
    for key, value in decisions.items():
        if not any(word in key.casefold() for word in COST_KEY_WORDS) or not isinstance(value, list):
            continue
        for item in value:
            # Engine activation costs wrap the card: {"card": {"instanceId": ...}}.
            inner = item.get("card", item) if isinstance(item, Mapping) else item
            if isinstance(inner, str):
                found.append(inner)
            elif isinstance(inner, Mapping) and isinstance(inner.get("instanceId"), str):
                found.append(str(inner["instanceId"]))
    return found


@dataclass
class _Line:
    index: int
    value: float
    setup_done: bool
    pieces: dict[str, Mapping[str, Any]]


class PlaybookAdvisor:
    """The plug points of the strategy graph and the reference agent, for one decision."""

    def __init__(self, state: PlaybookState, game: Game) -> None:
        self.state = state
        self.view = state.view()
        self.game = game
        self.levers = self.view.levers
        self._line: _Line | None | bool = False
        self._threats: dict[str, float] | None = None
        self.used: Counter[str] = Counter()
        """Levers whose contribution was non-zero in this decision."""

    @property
    def threats(self) -> dict[str, float]:
        """Multiplayer: each opponent's threat relative to the top one (`threat.opponent_threats`);
        empty in a two-player game."""
        if self._threats is None:
            self._threats = opponent_threats(self.game) if "targets" in self.levers else {}
        return self._threats

    def _threat_factor(self, target: Card) -> float | None:
        share = self.threats.get(target.controller or target.owner)
        return None if share is None else THREAT_FLOOR + (1.0 - THREAT_FLOOR) * share

    def player_threat(self, player_id: str) -> float | None:
        """Multiplayer: points for aiming at (or countering) `player_id`, from +THREAT_POINTS for the
        most threatening opponent down to -THREAT_POINTS for a harmless one; None in a two-player
        game, for myself, or with the `targets` lever off."""
        share = self.threats.get(player_id)
        if share is None:
            return None
        self.used["targets"] += 1
        return THREAT_POINTS * (2.0 * share - 1.0)

    @property
    def play(self) -> bool:
        return self.state.on_the_play if self.state.on_the_play is not None else on_the_play(self.game)

    # -- targets -----------------------------------------------------------------------------------

    def target_value(self, target: Card, source: Card | None) -> float | None:
        """The value of removing an opposing permanent: its reference value plus its threat to the
        matchup (urgent when its line partners are in play); a small share of it when the IR says
        the source cannot remove it. None: no playbook knowledge, the reference value stands."""
        if "targets" not in self.levers:
            return None
        value = self._matchup_target_value(target, source)
        factor = self._threat_factor(target)
        if factor is None:
            return value
        # Multiplayer: the same permanent is worth more on the most threatening opponent's side.
        self.used["targets"] += 1
        return (permanent_value(target) if value is None else value) * factor

    def _matchup_target_value(self, target: Card, source: Card | None) -> float | None:
        base = permanent_value(target)
        cut = (self.view.cuts.get(source.name) or {}).get(target.name) if source is not None else None
        if cut is not None and not cut.get("ok", True):
            self.used["targets"] += 1
            return base * INFEASIBLE
        threat = self.view.threat.get(target.name, 0.0)
        if threat <= 0:
            return None
        partners = sum(self.state.stats.opponent_pieces.values()) - self.state.stats.opponent_pieces.get(target.name, 0)
        urgency = 1.0 + URGENT * min(2, max(0, partners))
        self.used["targets"] += 1
        return base + TARGET_POINTS * threat * urgency

    def stack_threat(self, card: Card) -> float | None:
        """Points for countering `card` when it is a piece of the opponent's line (`targets`
        threat); 0 when their pieces are known and it is not one; None without them."""
        if "targets" not in self.levers or not any(v > 0 for v in self.view.threat.values()):
            return None
        threat = self.view.threat.get(card.name, 0.0)
        if threat <= 0:
            return 0.0
        self.used["targets"] += 1
        return TARGET_POINTS * threat

    def target_order(self, cards: Sequence[Card], source: Card | None) -> list[float]:
        return [v if (v := self.target_value(c, source)) is not None else permanent_value(c) for c in cards]

    # -- priority: card values and sequencing -------------------------------------------------------

    def _best_line(self) -> _Line | None:
        if self._line is not False:
            return self._line  # type: ignore[return-value]
        me = self.game.me
        hand = Counter(c.name for c in me.hand)
        board = Counter(c.name for c in me.battlefield)
        gone = Counter(c.name for zone in ("graveyard", "exile") for c in me.zone(zone))
        copies = self.state.entry.main
        # The commander waits in the command zone like a card in hand, at its mana value plus tax.
        commanders = self.commander_costs()
        mana_now = me.available_mana_count + (1 if any(c.is_type("Land") for c in me.hand) else 0)
        best: _Line | None = None
        for index, line in enumerate(self.view.lines(self.play)):
            value = _num(line.get("score")) * (1.0 - 0.5 * _num(line.get("exposure")))
            complete, reachable, setup_done = True, True, True
            pieces: dict[str, Mapping[str, Any]] = {}
            for group in line.get("groups") or []:
                cards = [str(c) for c in group.get("cards") or []]
                for card in cards:
                    pieces.setdefault(card, group)
                if any(board[c] for c in cards):
                    continue
                complete = False
                if group.get("phase") == "setup":
                    if any(gone[c] for c in cards):
                        continue
                    if group.get("role") in {"inHand", "pitch"}:
                        setup_done = setup_done and any(hand[c] for c in cards)
                    else:
                        setup_done = False
                if any(hand[c] for c in cards):
                    continue
                waiting = [commanders[c] for c in cards if c in commanders]
                if waiting:
                    if min(waiting) > mana_now:
                        value *= LATER  # Castable on a later turn: the tax grows with each cast.
                    continue
                left = sum(copies.get(c, 0) - hand[c] - board[c] - gone[c] for c in cards)
                if left <= 0:
                    reachable = False
                    break
                value *= LATER
            if reachable and not complete and (best is None or value > best.value):
                best = _Line(index, value, setup_done, pieces)
        self._line = best
        return best

    def commander_costs(self) -> dict[str, int]:
        """My commanders in the command zone by name: mana value plus commander tax (2 per earlier
        cast from the command zone, `state.commanders[].castsFromCommandZone` in the Engine view)."""
        from ..strategic_graph import mana_value

        casts: dict[str, int] = {}
        for entry in self.game.raw.get("commanders") or []:
            if isinstance(entry, Mapping) and isinstance(entry.get("cardInstanceId"), str):
                casts[entry["cardInstanceId"]] = int(_num(entry.get("castsFromCommandZone")))
        costs: dict[str, int] = {}
        for card in self.game.me.command_zone:
            cost = mana_value(card) + COMMANDER_TAX * casts.get(card.id, 0)
            costs[card.name] = min(cost, costs.get(card.name, cost))
        return costs

    def priority_contributions(self, decision: Decision, action: Action, source: Card | None,
                               tags: set[str]) -> list[ScoreContribution]:
        out: list[ScoreContribution] = []
        game = self.game
        if source is None or action.kind not in {"castSpell", "playLand", "activateAbility"}:
            return out
        main_phase = game.is_my_turn and not game.stack and "main" in game.step.casefold()
        # The commander is cast from the command zone: a card in hand for the playbook.
        in_hand = any(c.id == source.id for c in [*game.me.hand, *game.me.command_zone])
        line = self._best_line() if "sequencing" in self.levers and main_phase else None
        piece = line.pieces.get(source.name) if line is not None else None
        early = piece is not None and piece.get("phase") != "setup" and not line.setup_done  # type: ignore[union-attr]
        if "priority" in self.levers and action.kind == "castSpell" and main_phase and in_hand and not early:
            value = self.view.line_value.get(source.name, 0.0)
            if value > 0:
                out.append(ScoreContribution("card_value", min(PRIORITY_CAP, PRIORITY_POINTS * value), 1.0,
                                             f"Playbook: {source.name} carries {value:.0%} of our line odds."))
                self.used["priority"] += 1
        if line is None:
            return out
        if action.kind == "playLand":
            if piece is not None and (piece.get("land") or piece.get("role") in {"land", "supportLand"}):
                out.append(ScoreContribution("combo_progress", LAND_PIECE, 1.0,
                                             "Playbook: play the land our best line needs."))
                self.used["sequencing"] += 1
            return out
        spent = [game.card(i) for i in _cost_cards(action)]
        # The line's outlet is meant to spend its "inHand" pieces (the target a discard outlet bins).
        feeds_outlet = (line.pieces.get(source.name) or {}).get("role") == "outlet"
        if any(c is not None and c.id != source.id and c.name in line.pieces
               and not (feeds_outlet and line.pieces[c.name].get("role") == "inHand") for c in spent):
            out.append(ScoreContribution("combo_progress", SPEND_PIECE, 1.0,
                                         "Playbook: this cost spends a piece of our best line."))
            self.used["sequencing"] += 1
        if piece is None or not in_hand:
            return out
        role, phase = piece.get("role"), piece.get("phase")
        if role in {"inHand", "pitch"}:
            out.append(ScoreContribution("combo_progress", SPEND_PIECE, 1.0,
                                         f"Playbook: {source.name} works from our hand in our best line."))
        elif phase == "setup":
            out.append(ScoreContribution("combo_progress", SETUP_POINTS, 1.0,
                                         f"Playbook: {source.name} sets up our best line."))
        elif line.setup_done:
            out.append(ScoreContribution("combo_progress", DEPLOY_POINTS, 1.0,
                                         f"Playbook: {source.name} deploys our best line."))
        else:
            out.append(ScoreContribution("combo_progress", EARLY_DEPLOY, 1.0,
                                         f"Playbook: set up our best line before casting {source.name}."))
        self.used["sequencing"] += 1
        return out

    # -- mulligan -----------------------------------------------------------------------------------------

    def mulligan_delta(self, hand: Sequence[str], taken: int) -> dict[str, float] | None:
        """Keeping minus mulliganing in line-odds units: the kept cards' line value and answers plus
        the card a mulligan loses, against the baseline after one more mulligan."""
        if "mulligan" not in self.levers or taken > 1 or len(hand) != 7:
            return None
        model = self.view.hand_model(self.play)
        if model is None or not model.lines or any(name not in model.copies for name in hand):
            return None
        size = 7 - taken
        baseline = self.view.mulligan_baseline(self.play, size - 1)
        if baseline is None:
            return None
        kept = model.bottom(hand, taken)
        keep = model.value(kept, hand)
        cut = cut_bonus(kept, self.view.cut_value) if self.view.cut_value else 0.0
        delta = keep + cut + CARD_VALUE - baseline[0] - baseline[1]
        return {"keep": round(keep, 4), "cut": round(min(cut, CUT_CAP), 4), "next": baseline[0],
                "nextCut": baseline[1], "delta": round(delta, 4)}

    def mulligan_contribution(self, hand: Sequence[Card], taken: int) -> ScoreContribution | None:
        result = self.mulligan_delta([c.name for c in hand], taken)
        # Throwing a hand away needs a wider margin: the line model misses tutors and engines.
        if result is None or -MULLIGAN_AWAY < result["delta"] < MULLIGAN_DEADZONE:
            return None
        self.used["mulligan"] += 1
        return ScoreContribution(
            "mulligan_plan", MULLIGAN_POINTS * result["delta"], 1.0,
            f"Playbook: the hand's line odds {result['keep']:.0%} (+answers {result['cut']:.0%}) against"
            f" {result['next']:.0%} after a mulligan.")

    def bottom_value(self, card: Card, hand: Sequence[Card]) -> float:
        if "mulligan" not in self.levers:
            return 0.0
        model = self.view.hand_model(self.play)
        names = [c.name for c in hand]
        if model is None or not model.lines or any(n not in model.copies for n in names):
            return 0.0
        index = next((i for i, c in enumerate(hand) if c.id == card.id), None)
        if index is None:
            return 0.0
        marginal = model.marginal(names).get(index, 0.0)
        marginal += self.view.cut_value.get(card.name, 0.0) if names.count(card.name) == 1 else 0.0
        # Saturated odds (any of several lines is likely) still keep a line's pieces over spares.
        marginal += PIECE_SHARE * max((_num(line.get("score")) for line in self.view.lines(self.play)
                                       for group in line.get("groups") or [] if card.name in (group.get("cards") or [])),
                                      default=0.0)
        if marginal:
            self.used["mulligan"] += 1
        return BOTTOM_POINTS * marginal

    # -- obvious choices ------------------------------------------------------------------------------------

    def choice_values(self, card_name: str) -> dict[str, float] | None:
        """Expected cards each option brings, from the live library composition."""
        if "choices" not in self.levers:
            return None
        choice = self.view.choices.get(card_name)
        stats = self.state.stats
        if not choice or choice.get("kind") != "cardTypeToHand":
            return None
        size = stats.library_size
        if not size:
            library = len(self.game.me.zone("library"))
            size = library or sum(self.state.entry.main.values())
        count = int(_num(choice.get("count")))
        return {str(o): count * stats.library.get(str(o), 0) / size for o in choice.get("options") or []}

    def choose_option(self, decision: Decision) -> tuple[Action, dict[str, float]] | None:
        choice = decision.choice or {}
        decision_id = str(choice.get("decisionId") or "")
        if not decision_id.startswith("chooseOption:"):
            return None
        stack_id = decision_id.removeprefix("chooseOption:").rsplit(":", 1)[0]
        item = next((s for s in self.game.stack if str(s.get("id") or s.get("stackId") or "") == stack_id), None)
        raw = item.get("card") if item else None
        if not isinstance(raw, dict):
            return None
        values = self.choice_values(Card(raw).name)
        if not values or len(values) < 2:
            return None
        ranked = sorted(values.items(), key=lambda kv: -kv[1])
        (best, top), (_, second) = ranked[0], ranked[1]
        if top < CHOICE_RATIO * second or top - second < CHOICE_MARGIN:
            return None
        for action in decision.actions:
            chosen = action.raw.get("decisions")
            options = [v for value in (chosen.values() if isinstance(chosen, dict) else [])
                       for v in (value if isinstance(value, list) else [value])]
            if best in options or (not options and best.casefold() in action.label.casefold()):
                self.used["choices"] += 1
                return action, values
        return None


# -- diagnostics ------------------------------------------------------------------------------------------------


TRACE_LIMIT = 300


@dataclass
class PlaybookStats:
    counters: Counter[str] = field(default_factory=Counter)
    decisions: int = 0
    decision_seconds: float = 0.0
    diagnostic_seconds: float = 0.0
    trace: list[dict[str, Any]] = field(default_factory=list)

    def record(self, entry: dict[str, Any]) -> None:
        if len(self.trace) < TRACE_LIMIT:
            self.trace.append(entry)

    def as_dict(self) -> dict[str, Any]:
        return {"counters": dict(self.counters), "decisions": self.decisions,
                "decisionSeconds": round(self.decision_seconds, 4),
                "diagnosticSeconds": round(self.diagnostic_seconds, 4), "trace": self.trace}


def lever_of(used: Mapping[str, int]) -> str:
    return max(used, key=lambda k: (used[k], k)) if used else "weights"

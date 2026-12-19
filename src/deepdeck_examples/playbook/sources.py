"""The analyses a playbook is compiled from, computed from Engine-compiled decks.

Pure (no Learner, no Engine call): the effect graph of each deck, its line search on
the play and on the draw, the card values of its lines (`drops`), and the matchup
report of two decks, all through the effect graph's public functions. The Learner
(`deepdeck_learner.playbooks`) and the benchmark script both compile through here.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .compiler import compile_playbook, graph_cards, is_stale, playbook_key
from .inference import deck_counts

SEATS = (("play", True), ("draw", False))


@dataclass
class DeckAnalysis:
    """One deck's lines on the play and on the draw, ready for matchup reports."""

    cards: list[dict[str, Any]]
    sides: dict[str, Any] = field(default_factory=dict)
    """seat -> `matchup_report.Side` (for reports)."""
    inputs: dict[str, dict[str, Any]] = field(default_factory=dict)
    """seat -> {"lines": [line_dict...], "drops": {card: [drop4, drop6]}} (for the compiler)."""


def analyse_deck(cards: Sequence[Mapping[str, Any]]) -> DeckAnalysis:
    from ..effect_graph import build_effect_graph
    from ..effect_graph.analysis import GraphIndex, chains
    from ..effect_graph.lines import line_dict, run_lines
    from ..effect_graph.matchup_report import build_side
    from ..effect_graph.win import WinTargets

    compiled = graph_cards(cards)
    graph = build_effect_graph(compiled)
    found = chains(GraphIndex(graph))
    analysis = DeckAnalysis(compiled)
    # A Commander deck (`isCommander`) plays against 40 life and 21 commander damage.
    commanders = sorted({str(c.get("name")) for c in cards if c.get("isCommander") and c.get("name")})
    size = sum(int(c.get("copies", 1)) for c in compiled if not c.get("isSideboard"))
    win = WinTargets.for_deck(size, commanders)
    for seat, on_the_play in SEATS:
        search, lines, _ = run_lines(graph, chains=found, on_the_play=on_the_play, definitions=compiled, win=win)
        side = build_side("me", search, lines, compiled)
        analysis.sides[seat] = side
        base = side.odds.base
        drops: dict[str, list[float]] = {}
        if lines:
            for name in search.deck.copies:
                curve = side.odds.without_cards({name})
                drops[name] = [round(base[min(3, len(base) - 1)] - curve[min(3, len(curve) - 1)], 4),
                               round(base[-1] - curve[-1], 4)]
        analysis.inputs[seat] = {"lines": [line_dict(line, search.deck, i) for i, line in
                                           enumerate(side.lines, start=1)], "drops": drops}
    return analysis


def matchup_reports(me: DeckAnalysis, opponent: DeckAnalysis) -> dict[str, dict[str, Any]]:
    """The matchup report of `me` against `opponent`, me on the play and on the draw."""
    from dataclasses import replace

    from ..effect_graph import analyze_effect_graph, build_effect_graph
    from ..effect_graph.matchup_report import matchup_report

    analysis = analyze_effect_graph(build_effect_graph(me.cards, opponent.cards))
    reports = {}
    for seat, _ in SEATS:
        other = "draw" if seat == "play" else "play"
        sides = {"me": me.sides[seat], "opponent": replace(opponent.sides[other], key="opponent")}
        reports[seat] = json.loads(json.dumps(matchup_report(sides, analysis), default=str))
    return reports


def swap_report(report: Mapping[str, Any]) -> dict[str, Any]:
    """The same matchup report seen from the other deck: `me` and `opponent` exchange places
    (top-level tables keyed by side, and the `side` of list entries), the seat flips. One pair
    of reports (me on the play, me on the draw) thus serves both decks' playbooks."""
    swap = {"me": "opponent", "opponent": "me"}
    out: dict[str, Any] = {}
    for key, value in report.items():
        if isinstance(value, Mapping) and set(value) == {"me", "opponent"}:
            out[key] = {"me": value["opponent"], "opponent": value["me"]}
        elif isinstance(value, list):
            out[key] = [{**item, "side": swap[item["side"]]} if isinstance(item, Mapping)
                        and item.get("side") in swap else item for item in value]
        else:
            out[key] = value
    if isinstance(report.get("onThePlay"), bool):
        out["onThePlay"] = not report["onThePlay"]
    return out


def _deck(deck_id: str, cards: Sequence[Mapping[str, Any]], names: Mapping[str, str]) -> dict[str, Any]:
    return {"id": deck_id, "name": names.get(deck_id, deck_id), "main": deck_counts(cards)}


def playbook_path(directory: Path, my_deck: str, opponent: str | None) -> Path:
    return directory / f"{my_deck}__{opponent or 'generic'}.json"


def _fresh(path: Path, key: Mapping[str, Any]) -> bool:
    try:
        return path.is_file() and not is_stale(json.loads(path.read_text("utf-8")), key)
    except (OSError, ValueError):
        return False


def replace_atomically(temporary: Path, path: Path, *, attempts: int = 40, delay: float = 0.05) -> None:
    """Move a fully written file over `path` in one step: a reader sees the old playbook or the
    new one, never a part. On Windows the replace fails while a reader has `path` open (a match
    loading its playbook): wait for the read to end, then retry (two seconds at most)."""
    for attempt in range(attempts):
        try:
            os.replace(temporary, path)
            return
        except PermissionError:
            if attempt == attempts - 1:
                temporary.unlink(missing_ok=True)
                raise
            time.sleep(delay)


def _write(path: Path, playbook: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Never `*.json`: the runtime loads every `*__*.json` of the folder.
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(playbook, separators=(",", ":"), ensure_ascii=False), "utf-8")
    replace_atomically(temporary, path)


class PlaybookCompiler:
    """Compiles and writes playbooks for decks given by id, reusing every deck analysis and
    matchup report it computed; a playbook whose key did not change is kept as it is."""

    def __init__(self, decks: Mapping[str, Sequence[Mapping[str, Any]]], *,
                 names: Mapping[str, str] | None = None, log: Callable[[str], None] | None = None) -> None:
        self.decks = decks
        self.names = names or {}
        self.log = log
        self.analyses: dict[str, DeckAnalysis] = {}
        self.reports: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}

    def analysis(self, deck_id: str) -> DeckAnalysis:
        if deck_id not in self.analyses:
            self.analyses[deck_id] = analyse_deck(self.decks[deck_id])
        return self.analyses[deck_id]

    def report(self, deck_id: str, opponent_id: str) -> dict[str, dict[str, Any]]:
        if (deck_id, opponent_id) not in self.reports:
            if (opponent_id, deck_id) in self.reports:
                theirs = self.reports[(opponent_id, deck_id)]
                # Their report on the draw is mine on the play, seen from the other side.
                self.reports[(deck_id, opponent_id)] = {"play": swap_report(theirs["draw"]),
                                                        "draw": swap_report(theirs["play"])}
            else:
                self.reports[(deck_id, opponent_id)] = matchup_reports(self.analysis(deck_id),
                                                                       self.analysis(opponent_id))
        return self.reports[(deck_id, opponent_id)]

    def compile(self, deck_id: str, opponent_id: str | None, path: Path) -> Path:
        cards = self.decks[deck_id]
        opponent_cards = self.decks[opponent_id] if opponent_id is not None else None
        key = playbook_key(deck_id, opponent_id, cards, opponent_cards)
        if _fresh(path, key):
            return path
        me = self.analysis(deck_id)
        # A Commander deck's commander starts in the command zone (`isCommander`, Learner decks).
        commander = sorted({str(c.get("name")) for c in cards if c.get("isCommander") and c.get("name")})
        playbook = compile_playbook(
            key=key, my_deck=_deck(deck_id, cards, self.names), my_sides=me.inputs, my_cards=me.cards,
            opponent=_deck(opponent_id, opponent_cards, self.names) if opponent_id and opponent_cards else None,
            opponent_cards=None if opponent_cards is None else graph_cards(opponent_cards),
            reports=self.report(deck_id, opponent_id) if opponent_id else None, commander=commander)
        _write(path, playbook)
        if self.log:
            self.log(f"compiled {path.name}")
        return path


def compile_deck_playbooks(deck_id: str, cards: Sequence[Mapping[str, Any]],
                           opponents: Mapping[str, Sequence[Mapping[str, Any]]], directory: Path, *,
                           names: Mapping[str, str] | None = None,
                           log: Callable[[str], None] | None = None) -> list[Path]:
    """Write the generic playbook of `deck_id` and one per opponent into `directory`."""
    compiler = PlaybookCompiler({deck_id: cards, **opponents}, names=names, log=log)
    return [compiler.compile(deck_id, opponent, playbook_path(directory, deck_id, opponent))
            for opponent in [None, *sorted(opponents)]]

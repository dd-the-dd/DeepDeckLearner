"""Compile the effect-graph analysis of a deck, alone or against one opponent, into a playbook.

A playbook is a JSON document of small tables the reference agent reads in a few
microseconds per decision (`runtime.PlaybookView`):

- `weights`: multipliers of the strategy-graph nodes for this matchup;
- `cards`: my cards' values (`lineValue`: points of P(some line by turn 4/6) without
  the card; `cutValue`: points of the opponent's win chance its cuts remove);
- `targets`: the opponent's cards worth removing (`threat`) and when their line comes;
- `cuts`: which of my answers can remove which opponent card (IR feasibility);
- `sequencing`: my lines (setup and deploy pieces, pieces kept in hand) and how much
  of each the opponent can cut (`exposure`);
- `mulligan`: the hand model of `hand_model` and its baselines, play and draw;
- `roles`: IR roles of both sides' cards (tags for the strategy graph);
- `locks`, `outs`, `concession`: placeholders for the win model (see `win_model`).

The compiler reads only structured fields of the line analysis (`lines.line_dict`)
and of the matchup report (`matchup_report.matchup_report`), with defaults, so new
fields of those reports never break it. A *generic* playbook (no opponent) uses my
lines alone: it is what the agent plays until it knows the opponent's deck.
"""

from __future__ import annotations

import ast
import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from statistics import mean
from typing import Any

from .hand_model import KEEP_TURNS, HandModel

SCHEMA = "deepdeck-playbook/v1"
LINES_USED = 8
"""As `effect_graph.hands`: the best eight lines."""
WEIGHT_RANGE = (0.7, 1.4)
MUST_ANSWER_SHARE = 0.2
"""An opponent card carrying this share of their line value (or more) is tagged `must_answer`."""
MUST_PROTECT_VALUE = 0.08
"""A deploy piece worth this many points of my line odds (or more) is tagged `must_protect`."""
KEEP_ROLES = frozenset({"inHand", "pitch"})
"""Line roles where a card works by staying in hand: casting or spending it is a lesser use."""
MANA_ROLES = frozenset({"land", "supportLand"})
GRAPH_FIELDS = ("name", "typeLine", "manaCost", "power", "toughness", "rules", "isSideboard")


PACKAGE = Path(__file__).resolve().parent.parent
"""`deepdeck_examples`: the package whose modules a playbook's output can depend on."""
CODE_ROOTS = ("playbook/compiler.py", "playbook/sources.py", "playbook/hand_model.py")
"""Where a compile starts: `sources` analyses the decks, `compiler` builds the tables, `hand_model`
computes the mulligan baselines."""
CODE_BOUNDARY = frozenset({"strategic_graph.py"})
"""Where the closure stops: the agents' heuristics. `rule_language` imports it for one card-cost
helper (`mana_value`); following its own imports would key every playbook on the pilot's decision
nodes, targets and equity, which agent tuning edits every week and no compile runs."""
CODE_MODULES = (
    "card_fields.py", "rule_language.py",
    "effect_graph/__init__.py", "effect_graph/analysis.py", "effect_graph/cast_profile.py",
    "effect_graph/cast_report.py", "effect_graph/castability.py", "effect_graph/cuts.py",
    "effect_graph/distributions.py", "effect_graph/factors.py", "effect_graph/game_pieces.py", "effect_graph/graph.py",
    "effect_graph/hands.py", "effect_graph/interaction.py", "effect_graph/land_play.py",
    "effect_graph/lethal.py", "effect_graph/line_odds.py", "effect_graph/line_sim.py",
    "effect_graph/lines.py", "effect_graph/locks.py", "effect_graph/loops.py",
    "effect_graph/matchup_report.py", "effect_graph/quantities.py", "effect_graph/routes.py",
    "effect_graph/spell_loops.py", "effect_graph/versus.py", "effect_graph/walker.py",
    "effect_graph/win.py",
    "own_subtypes.py",
    "playbook/compiler.py", "playbook/hand_model.py", "playbook/inference.py", "playbook/sources.py",
)
"""The modules a compiled playbook depends on, so the only ones in its code key: the compile's
entry points (`CODE_ROOTS`) and every `deepdeck_examples` module they import, directly or not, lazy
imports included, up to `CODE_BOUNDARY` (`import_closure`; a test keeps this list equal to it).

A module outside it (the playbook runtime, the Petri net, the effect-graph search, comparator,
adversary and relaxed solvers, the agents) never runs during a compile: editing it cannot change a
playbook, so it no longer makes every deck's playbook stale. The list is fixed rather than computed
at each key, which would parse some forty files (about a second) in every match worker."""


def _imported_modules(path: Path) -> set[Path]:
    """The `deepdeck_examples` modules `path` imports, at module level or inside a function."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[Path] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                base = path.parent
                for _ in range(node.level - 1):
                    base = base.parent
                parts = node.module.split(".") if node.module else []
            elif node.module and node.module.split(".")[0] == PACKAGE.name:
                base, parts = PACKAGE, node.module.split(".")[1:]
            else:
                continue
            target = base.joinpath(*parts)
            for alias in node.names:
                # `from .pkg import module` names a module; `from .module import name` a symbol.
                for candidate in (target / f"{alias.name}.py", target / alias.name / "__init__.py",
                                  target.with_suffix(".py") if parts else None, target / "__init__.py"):
                    if candidate is not None and candidate.is_file():
                        found.add(candidate.resolve())
                        break
        elif isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] == PACKAGE.name:
                    for candidate in (PACKAGE.joinpath(*parts[1:]).with_suffix(".py"),
                                      PACKAGE.joinpath(*parts[1:], "__init__.py")):
                        if candidate.is_file():
                            found.add(candidate.resolve())
                            break
    return {p for p in found if PACKAGE in p.parents}


def import_closure() -> list[str]:
    """`CODE_ROOTS` and every package module they import, directly or not, short of
    `CODE_BOUNDARY` (paths relative to the package): what `CODE_MODULES` must list."""
    seen: set[Path] = set()
    todo = [(PACKAGE / root).resolve() for root in CODE_ROOTS]
    while todo:
        path = todo.pop()
        if path in seen or not path.is_file() or path.relative_to(PACKAGE).as_posix() in CODE_BOUNDARY:
            continue
        seen.add(path)
        todo.extend(_imported_modules(path) - seen)
    return sorted(p.relative_to(PACKAGE).as_posix() for p in seen)


CODE_DATA = ("effect_graph/game_pieces.json",)
"""Data files the modules in `CODE_MODULES` read during a compile (the Engine's predefined tokens)."""


def code_modules() -> list[Path]:
    return [PACKAGE / name for name in sorted(CODE_MODULES + CODE_DATA)]


_digests: dict[tuple[tuple[str, int, int], ...], str] = {}


def _digest(paths: Iterable[Path]) -> str:
    """The content digest of `paths`, read again only when one of them changed (size or time):
    every playbook key and status needs it, and the files sit on a slow disk."""
    files = []
    for path in paths:
        try:
            stat = path.stat()
        except OSError:
            continue  # A packaged build ships no sources.
        files.append((path, stat.st_mtime_ns, stat.st_size))
    stamp = tuple((str(path), mtime, size) for path, mtime, size in files)
    cached = _digests.get(stamp)
    if cached is not None:
        return cached
    digest = hashlib.sha256()
    for path, _mtime, _size in files:
        digest.update(path.relative_to(PACKAGE).as_posix().encode("utf-8") + b"\0")
        digest.update(path.read_bytes())
    _digests[stamp] = value = digest.hexdigest()[:16]
    return value


def compiler_version() -> str:
    """The code version of compiled playbooks outside the effect graph: the compiler, the hand
    model, the sources and the other package modules they use (`code_modules`)."""
    effect_graph = PACKAGE / "effect_graph"
    return _digest(p for p in code_modules() if effect_graph not in p.parents)


def effect_graph_version() -> str:
    """The code version of the effect-graph analysis the playbook is compiled from: only the
    effect-graph modules a compile imports (`code_modules`), not the whole folder."""
    effect_graph = PACKAGE / "effect_graph"
    return _digest(p for p in code_modules() if effect_graph in p.parents)


def graph_cards(cards: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [{k: c.get(k) for k in GRAPH_FIELDS} for c in cards]


def rules_digest(*decks: Sequence[Mapping[str, Any]]) -> str:
    """The compiled rules of the decks: a new Engine build or rule fix changes it (the same
    digest as the Learner's matchup report cache)."""
    text = json.dumps([graph_cards(d) for d in decks], sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def card_rules(*decks: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """The compiled rules of each card by name (every copy and both decks together): the
    aggregate `rules` digest says *that* the rules changed, this says *which* cards did."""
    by_name: dict[str, set[str]] = {}
    for deck in decks:
        for card in graph_cards(deck):
            fields = {k: v for k, v in card.items() if k != "isSideboard"}
            by_name.setdefault(str(card.get("name")), set()).add(
                json.dumps(fields, sort_keys=True, default=str))
    return {name: hashlib.sha256("\n".join(sorted(texts)).encode("utf-8")).hexdigest()[:12]
            for name, texts in sorted(by_name.items())}


def changed_cards(stored: Mapping[str, Any], key: Mapping[str, Any]) -> list[str]:
    """The cards whose compiled rules differ between a stored playbook key and a new one (added
    and removed cards included); empty when either key has no per-card digests."""
    before, after = stored.get("cardRules"), key.get("cardRules")
    if not isinstance(before, Mapping) or not isinstance(after, Mapping):
        return []
    return sorted(name for name in set(before) | set(after) if before.get(name) != after.get(name))


def playbook_key(my_deck: str, opponent: str | None, my_cards: Sequence[Mapping[str, Any]],
                 opponent_cards: Sequence[Mapping[str, Any]] | None) -> dict[str, Any]:
    """What a playbook depends on: both deck versions, their compiled rules (in aggregate and
    per card) and the code."""
    decks = [my_cards] + ([opponent_cards] if opponent_cards is not None else [])
    return {"myDeck": my_deck, "opponent": opponent, "rules": rules_digest(*decks),
            "cardRules": card_rules(*decks),
            "effectGraph": effect_graph_version(), "compiler": compiler_version()}


def is_stale(playbook: Mapping[str, Any], key: Mapping[str, Any]) -> bool:
    stored = playbook.get("key") or {}
    return playbook.get("schema") != SCHEMA or any(stored.get(k) != key.get(k) for k in key)


def stale_reason(playbook: Mapping[str, Any] | None, key: Mapping[str, Any]) -> str | None:
    """Why a playbook no longer matches `key`: `missing`, `code` (schema, effect graph or
    compiler), `deck` (another deck version) or `rules` (compiled card rules); None if current."""
    if not playbook:
        return "missing"
    stored = playbook.get("key") or {}
    if playbook.get("schema") != SCHEMA or any(stored.get(k) != key.get(k) for k in ("effectGraph", "compiler")):
        return "code"
    if any(stored.get(k) != key.get(k) for k in ("myDeck", "opponent")):
        return "deck"
    if stored.get("rules") != key.get("rules"):
        return "rules"
    if stored.get("cardRules") != key.get("cardRules"):
        # Same rules, no per-card digests yet: an older playbook format.
        return "code" if not isinstance(stored.get("cardRules"), Mapping) else "rules"
    return "code" if is_stale(playbook, key) else None


# -- small helpers ------------------------------------------------------------------------------


def _num(value: Any, default: float = 0.0) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _avg(values: Iterable[float]) -> float:
    items = list(values)
    return mean(items) if items else 0.0


def _by_seat(data: Mapping[str, Any] | None) -> list[Mapping[str, Any]]:
    """The play and draw entries of a `{"play": ..., "draw": ...}` mapping that are present."""
    return [data[seat] for seat in ("play", "draw") if data and isinstance(data.get(seat), Mapping)]


def _committed_mana(line: Mapping[str, Any]) -> int:
    steps = line.get("steps") or []
    return max((int(_num((s.get("committed") or {}).get("mana"))) for s in steps), default=0)


def _groups(line: Mapping[str, Any]) -> list[dict[str, Any]]:
    groups = []
    for piece in line.get("pieces") or []:
        cards = list(dict.fromkeys(str(a.get("card")) for a in piece.get("alternatives") or [] if a.get("card")))
        if cards:
            groups.append({"cards": cards, "phase": str(piece.get("phase") or "deploy"),
                           "role": str(piece.get("role") or ""), "land": bool(piece.get("land"))})
    return groups


# -- the tables ---------------------------------------------------------------------------------


def node_weights(reports: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    """Strategy-node multipliers from the matchup verdicts: race the faster deck, answer the
    lines my cards can cut, protect the lines theirs can cut."""
    if not reports:
        return {}
    weights: dict[str, list[float]] = {}
    for report in reports:
        verdict = report.get("verdict") or {}
        me, them = verdict.get("me") or {}, verdict.get("opponent") or {}
        horizon = int(_num(report.get("horizon"), 6))
        race = _clamp(_num(them.get("speed"), horizon + 1) - _num(me.get("speed"), horizon + 1), -2.0, 2.0)
        interaction = _num((me.get("interaction") or {}).get("share"))
        exposed = _num((me.get("vulnerability") or {}).get("share"))
        consistency = _num(me.get("consistency"))
        values = {
            "clock_pressure": 1 + 0.08 * race,
            "combat_pressure": 1 + 0.06 * race,
            "timing_patience": 1 - 0.06 * race,
            "interaction": 1 + 0.4 * interaction + 0.05 * max(0.0, -race),
            "clock_disruption": 1 + 0.3 * interaction + 0.08 * max(0.0, -race),
            "combo_disruption": 1 + 0.4 * interaction,
            "protect_advantage": 1 + 0.4 * exposed,
            "combo_progress": 1 + 0.25 * consistency,
        }
        for node, value in values.items():
            weights.setdefault(node, []).append(value)
    return {node: round(_clamp(_avg(v), *WEIGHT_RANGE), 3) for node, v in weights.items()}


def card_rows(reports: Sequence[Mapping[str, Any]], side: str) -> dict[str, dict[str, Any]]:
    """One side's card values (the matchup page's Cards tab), averaged over play and draw."""
    collected: dict[str, list[Mapping[str, Any]]] = {}
    for report in reports:
        for row in (report.get("cards") or {}).get(side) or []:
            if row.get("card"):
                collected.setdefault(str(row["card"]), []).append(row)
    out: dict[str, dict[str, Any]] = {}
    for name, rows in collected.items():
        line_value = _avg(max(_num(r.get("drop4")), _num(r.get("drop6"))) for r in rows)
        cut_value = _avg(_num(r.get("cutValue")) for r in rows)
        exchanges = [r["exchange"] for r in rows if isinstance(r.get("exchange"), Mapping)]
        out[name] = {
            "lineValue": round(line_value, 4), "cutValue": round(cut_value, 4),
            "tone": str(rows[0].get("tone") or "neutral"),
            "lines": sorted({str(i) for r in rows for i in r.get("lines") or []}),
            "cutBy": sorted({str(c) for r in rows for c in r.get("cutBy") or []}),
            **({"exchange": {"cards": round(_avg(_num(e.get("cards")) for e in exchanges), 3),
                             "mana": round(_avg(_num(e.get("mana")) for e in exchanges), 3)}} if exchanges else {}),
        }
    return out


def generic_card_rows(sides: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """My cards' line values without an opponent (`drops` of the sources: card -> [drop4, drop6])."""
    collected: dict[str, list[float]] = {}
    lines: dict[str, set[str]] = {}
    for side in sides:
        for name, drops in (side.get("drops") or {}).items():
            values = [_num(d) for d in drops] if isinstance(drops, Sequence) else [0.0]
            collected.setdefault(str(name), []).append(max(values, default=0.0))
        for line in (side.get("lines") or [])[:LINES_USED]:
            for group in _groups(line):
                for card in group["cards"]:
                    lines.setdefault(card, set()).add(str(line.get("id")))
    return {name: {"lineValue": round(_avg(v), 4), "cutValue": 0.0, "tone": "neutral",
                   "lines": sorted(lines.get(name, set())), "cutBy": []}
            for name, v in collected.items()}


def target_rows(reports: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """The opponent's cards worth removing: their line value plus what their cuts remove of mine,
    and the turn their fastest line using the card usually comes."""
    rows = card_rows(reports, "opponent")
    turns: dict[str, list[int]] = {}
    for report in reports:
        for plan in (report.get("plans") or {}).get("opponent") or []:
            turn = plan.get("typicalTurn")
            if isinstance(turn, int):
                for card in plan.get("cards") or []:
                    turns.setdefault(str(card), []).append(turn)
    out = {}
    for name, row in rows.items():
        threat = row["lineValue"] + row["cutValue"]
        if threat <= 0:
            continue
        out[name] = {"threat": round(threat, 4), "lineValue": row["lineValue"], "cutValue": row["cutValue"],
                     "lineTurn": min(turns[name]) if name in turns else None}
    return out


def cut_matrix(my_cards: Sequence[Mapping[str, Any]], opponent_cards: Sequence[Mapping[str, Any]],
               reports: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, dict[str, Any]]]:
    """For each of my cards with an answer, the opponent cards it can (`ok`) or cannot remove,
    from the IR (`effect_graph.cuts.feasible`), with the report's weight and timing when the
    cut removes one of their lines."""
    from ..effect_graph.cuts import answers_of, feasible, targets_of

    mine = {str(c["name"]): c for c in my_cards if not c.get("isSideboard")}
    theirs = {str(c["name"]): c for c in opponent_cards if not c.get("isSideboard")}
    best_power = max((float(c["power"]) for c in mine.values() if str(c.get("power") or "").isdigit()), default=0.0)
    target_sets = {name: targets_of(card) for name, card in theirs.items()}
    rows: dict[str, dict[str, dict[str, Any]]] = {}
    for name, card in sorted(mine.items()):
        answers = [a for a in answers_of(card) if a.once]
        if not answers:
            continue
        row: dict[str, dict[str, Any]] = {}
        for target_name, targets in target_sets.items():
            effect = None
            for answer in answers:
                if any(feasible(answer, t, best_power=best_power)[0] for t in targets):
                    effect = answer.effect
                    break
            if targets:
                row[target_name] = {"ok": effect is not None, **({"effect": effect} if effect else {})}
        if row:
            rows[name] = row
    for report in reports:
        for cut in report.get("cuts") or []:
            if cut.get("side") != "me":
                continue
            for piece in cut.get("pieces") or []:
                entry = rows.setdefault(str(cut.get("card")), {}).setdefault(str(piece), {"ok": True})
                entry["ok"] = True
                entry["weight"] = round(max(_num(entry.get("weight")), _num(cut.get("weight"))), 4)
                entry["inTime"] = bool(entry.get("inTime")) or bool(cut.get("inTime"))
                if isinstance(cut.get("lineTurn"), int):
                    entry["lineTurn"] = min(int(entry.get("lineTurn") or 99), int(cut["lineTurn"]))
                entry.setdefault("effect", str(cut.get("effect") or ""))
    return rows


def sequencing(side: Mapping[str, Any], reports: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """My lines as the agent follows them: groups of interchangeable cards with their phase and
    role, the line's value (score), and the share the opponent's cuts remove (`exposure`)."""
    exposure: dict[str, float] = {}
    for report in reports:
        for cut in report.get("cuts") or []:
            if cut.get("side") == "opponent" and cut.get("line"):
                line = str(cut["line"])
                exposure[line] = max(exposure.get(line, 0.0), _num(cut.get("weight")))
    out = []
    for line in (side.get("lines") or [])[:LINES_USED]:
        groups = _groups(line)
        if not groups:
            continue
        line_id = str(line.get("id"))
        curve = [_num(p) for p in line.get("curve") or []]
        out.append({"id": line_id, "label": str(line.get("label") or ""),
                    "score": round(_num(line.get("score")), 4), "p": round(curve[-1], 4) if curve else 0.0,
                    "exposure": round(exposure.get(line_id, 0.0), 4), "groups": groups})
    return out


def hand_lines(side: Mapping[str, Any]) -> list[dict[str, Any]]:
    out = []
    for line in (side.get("lines") or [])[:LINES_USED]:
        groups = [{"cards": g["cards"]} for g in _groups(line)]
        if groups:
            earliest = line.get("earliestTurn")
            out.append({"id": str(line.get("id")), "mana": _committed_mana(line),
                        "earliest": int(earliest) if isinstance(earliest, int) else 1, "groups": groups})
    return out


def mulligan_table(side: Mapping[str, Any], on_the_play: bool, copies: Mapping[str, int], lands: Iterable[str],
                   cut_values: Mapping[str, float], *, samples: int, commander: Iterable[str] = ()) -> dict[str, Any]:
    """`commander`: the Commander deck's commander, in every hand and never in the library
    (`HandModel.always`); left out of `copies`."""
    always = sorted(set(commander))
    copies = {name: n for name, n in copies.items() if name not in always}
    data = {"copies": dict(copies), "lands": sorted(set(lands) & set(copies)), "turns": list(KEEP_TURNS),
            "lines": hand_lines(side), **({"commander": always} if always else {})}
    model = HandModel.from_json(data, on_the_play)
    baselines = model.baselines(samples=samples, extra=cut_values or None) if model.lines else \
        {"value": {}, "cut": {}}
    return {**data, "baseline": baselines["value"], "cutBaseline": baselines["cut"]}


def roles(sides: Sequence[Mapping[str, Any]], my_rows: Mapping[str, Mapping[str, Any]],
          targets: Mapping[str, Mapping[str, Any]], cuts: Mapping[str, Mapping[str, Mapping[str, Any]]],
          reports: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, list[str]]]:
    """IR roles of the cards. Mine: `line_setup`, `line_deploy`, `line_mana`, `line_keep` (held,
    not cast), `cut` (it removes a piece of their lines), `must_protect`. Theirs: `line_piece`,
    `must_answer`, `cut` (it removes a piece of my lines). `lock_piece` comes with the win model."""
    mine: dict[str, set[str]] = {}
    for side in sides:
        for line in (side.get("lines") or [])[:LINES_USED]:
            for group in _groups(line):
                role = ("line_keep" if group["role"] in KEEP_ROLES else
                        "line_mana" if group["land"] or group["role"] in MANA_ROLES else
                        "line_setup" if group["phase"] == "setup" else "line_deploy")
                for card in group["cards"]:
                    mine.setdefault(card, set()).add(role)
    for name, row in my_rows.items():
        if "line_deploy" in mine.get(name, set()) and _num(row.get("lineValue")) >= MUST_PROTECT_VALUE:
            mine[name].add("must_protect")
    for name, row in cuts.items():
        if any(entry.get("weight") for entry in row.values()):
            mine.setdefault(name, set()).add("cut")
    theirs: dict[str, set[str]] = {}
    total = sum(_num(t.get("lineValue")) for t in targets.values()) or 1.0
    for name, row in targets.items():
        tags = theirs.setdefault(name, set())
        if _num(row.get("lineValue")) > 0:
            tags.add("line_piece")
        if _num(row.get("lineValue")) / total >= MUST_ANSWER_SHARE:
            tags.add("must_answer")
    for report in reports:
        for cut in report.get("cuts") or []:
            if cut.get("side") == "opponent" and cut.get("card"):
                theirs.setdefault(str(cut["card"]), set()).add("cut")
    for name in lock_pieces(reports):
        theirs.setdefault(name, set()).add("lock_piece")
    return {"mine": {k: sorted(v) for k, v in sorted(mine.items())},
            "theirs": {k: sorted(v) for k, v in sorted(theirs.items()) if v}}


def verdict_summary(reports: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for seat, report in reports.items():
        verdict = report.get("verdict") or {}
        out[seat] = {side: {"speed": (verdict.get(side) or {}).get("speed"),
                            "consistency": round(_num((verdict.get(side) or {}).get("consistency")), 4),
                            "interaction": round(_num(((verdict.get(side) or {}).get("interaction") or {}).get("share")), 4),
                            "vulnerability": round(_num(((verdict.get(side) or {}).get("vulnerability") or {}).get("share")), 4)}
                     for side in ("me", "opponent")}
    return out


# -- obvious choices ----------------------------------------------------------------------------

CARD_TYPES = ("Artifact", "Battle", "Creature", "Enchantment", "Instant", "Kindred", "Land", "Planeswalker",
              "Sorcery")


def _effects(rule: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [e for e in rule.get("effects") or [] if isinstance(e, Mapping)]


def _top_cards(effects: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Bindings of a fixed number of cards from the top of the controller's library."""
    found = {}
    for effect in effects:
        # A binding's value is any IR expression: a mapping, or a bare integer or boolean.
        value = effect.get("value")
        count = value.get("count") if isinstance(value, Mapping) else None
        if (effect.get("kind") == "bind" and isinstance(value, Mapping) and value.get("kind") == "libraryTopCards"
                and isinstance(count, Mapping) and count.get("kind") == "integer" and isinstance(count.get("value"), int)):
            found[str(effect.get("id"))] = int(count["value"])
    return found


def choice_table(cards: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    """Choices whose payoff is a count of my library: a `chooseOption` among card types, read by a
    `chosenCardType` filter that moves those of N top cards to my hand (Winding Way). The value of an
    option is the expected number of cards it brings, N x (copies of the type left / library), from
    the live library composition; options that are not card types are left to the reference.
    TODO: modes (`chooseModes`), numbers (`chooseNumber`) and reveal-until digs once a lever reads them."""
    table: dict[str, dict[str, Any]] = {}
    for card in cards:
        if card.get("isSideboard"):
            continue
        for rule in card.get("rules") or []:
            if not isinstance(rule, Mapping):
                continue
            effects = _effects(rule)
            tops = _top_cards(effects)
            for effect in effects:
                options = effect.get("options")
                if effect.get("kind") != "chooseOption" or not isinstance(options, list) \
                        or not options or not all(o in CARD_TYPES for o in options):
                    continue
                decision = str(effect.get("id"))
                for move in effects:
                    chosen = move.get("cards")
                    where = chosen.get("where") if isinstance(chosen, Mapping) else None
                    objects = chosen.get("objects") if isinstance(chosen, Mapping) else None
                    to = move.get("to") or {}
                    if (move.get("kind") == "moveCards" and isinstance(where, Mapping)
                            and where.get("kind") == "chosenCardType" and where.get("decisionId") == decision
                            and isinstance(objects, Mapping) and str(objects.get("binding")) in tops
                            and isinstance(to, Mapping) and to.get("kind") == "hand"):
                        table[str(card["name"])] = {"decision": decision, "kind": "cardTypeToHand",
                                                    "options": [str(o) for o in options],
                                                    "count": tops[str(objects["binding"])]}
    return table


def card_types(cards: Sequence[Mapping[str, Any]], wanted: Iterable[str]) -> dict[str, list[str]]:
    """Main-deck card name -> the wanted card types it has (what `library.composition` counts)."""
    wanted = set(wanted)
    out: dict[str, list[str]] = {}
    for card in cards:
        if card.get("isSideboard"):
            continue
        types = [t for t in CARD_TYPES if t in wanted and t.casefold() in str(card.get("typeLine") or "").casefold()]
        if types:
            out[str(card["name"])] = types
    return out


# -- tracked statistics --------------------------------------------------------------------------


def tracked_stats(*, choices: Mapping[str, Mapping[str, Any]], sequencing_lines: bool, targets: bool,
                  matchup: bool) -> list[dict[str, Any]]:
    """The game statistics the runtime keeps for this playbook, each read by an implemented lever
    (`runtime.GameStats` updates them from observations)."""
    stats: list[dict[str, Any]] = []
    if matchup:
        stats.append({"id": "opponent.family", "readBy": ["weights", "priority", "targets", "roles", "mulligan",
                                                          "sequencing"],
                      "definition": "Posterior over the opponent decks the playbooks know, from the opponent's"
                                    " revealed cards (battlefield, graveyard, exile, revealed hand, stack); its"
                                    " confidence blends the generic and the matchup tables."})
    if choices:
        filters = sorted({o for c in choices.values() for o in c["options"]})
        stats.append({"id": "library.composition", "readBy": ["choices"], "filters": filters,
                      "definition": "My library's copies left by card type (" + ", ".join(filters) + "): the main"
                                    " deck minus my cards seen in hand, battlefield, graveyard, exile and stack."})
    if sequencing_lines:
        stats.append({"id": "lines.progress", "readBy": ["sequencing"],
                      "definition": "For each of my lines, which groups are in play, in hand or gone, and the"
                                    " copies left: the line to advance is the best one still reachable."})
    if targets:
        stats.append({"id": "opponent.linePieces", "readBy": ["targets"],
                      "definition": "The opponent's cards in play that are pieces of their lines (matchup"
                                    " target table): a piece whose line partners are in play is more urgent."})
    return stats


# -- the win model (placeholders) ------------------------------------------------------------------


def _plan_cards(plan: Mapping[str, Any]) -> list[str]:
    """The cards of a report plan (`matchup_report` plans: `cards`, else the pieces' alternatives)."""
    cards = [str(c) for c in plan.get("cards") or [] if isinstance(c, str)]
    for piece in plan.get("pieces") or []:
        if isinstance(piece, Mapping):
            cards.extend(str(a["card"]) for a in piece.get("alternatives") or []
                         if isinstance(a, Mapping) and isinstance(a.get("card"), str))
    return sorted(set(cards))


def _lock_entries(report: Mapping[str, Any], seat: str, side: str) -> list[dict[str, Any]]:
    """`verdict[side].locks` (`matchup_report.opposed`): the locks and engines `side` faces. `side` "me":
    their locks against my plan; "opponent": mine against theirs."""
    owner = "opponent" if side == "me" else "me"
    plans = {str(p.get("id")): p for p in (report.get("plans") or {}).get(owner) or [] if isinstance(p, Mapping)}
    out = []
    for item in ((report.get("verdict") or {}).get(side) or {}).get("locks") or []:
        if not isinstance(item, Mapping):
            continue
        line = str(item.get("line"))
        out.append({
            "seat": seat, "owner": "theirs" if side == "me" else "mine", "line": line,
            "label": item.get("label"), "kind": item.get("kind"), "effects": list(item.get("effects") or []),
            "pieces": _plan_cards(plans.get(line) or {}), "assembled": item.get("assembled"),
            "wins": _num(item.get("wins")), "outs": item.get("outs"), "hurt": item.get("hurt"),
        })
    return out


def _out_entries(report: Mapping[str, Any], seat: str) -> list[dict[str, Any]]:
    """My outs to their locks (`outLines`): a clock line searched under the lock or an answer line that
    removes a piece, with P(by the horizon)."""
    out = []
    for item in ((report.get("verdict") or {}).get("me") or {}).get("locks") or []:
        if not isinstance(item, Mapping):
            continue
        for line in item.get("outLines") or []:
            if not isinstance(line, Mapping):
                continue
            curve = [_num(v) for v in line.get("curve") or []]
            lethal = line.get("lethal") if isinstance(line.get("lethal"), Mapping) else {}
            lethal_curve = [_num(v) for v in (lethal or {}).get("curve") or []]
            out.append({"seat": seat, "lock": str(item.get("line")), "kind": line.get("out"),
                        "card": line.get("card"), "cards": _plan_cards(line), "label": line.get("label"),
                        "p": round((lethal_curve or curve or [0.0])[-1], 4)})
    return out


def lock_pieces(reports: Sequence[Mapping[str, Any]]) -> list[str]:
    """Their lock and engine pieces that win games against me."""
    return sorted({c for seat, r in enumerate(reports) for lock in _lock_entries(r, str(seat), "me")
                   if lock["wins"] > 0 for c in lock["pieces"]})


def win_model_fields(reports: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Locks and outs per seat from the matchup report (`effect_graph.locks` via `verdict.*.locks`):
    `locks` their locks and engines against me and mine against them; `outs` my out lines to theirs.
    TODO(concession): `runtime.PlaybookView.should_concede` stays off until the runtime tracks which lock
    is assembled on the battlefield and the outs left (concede when outs < 2% by the horizon)."""
    locks = [lock for seat, r in reports.items() for side in ("me", "opponent") for lock in _lock_entries(r, seat, side)]
    outs = [entry for seat, r in reports.items() for entry in _out_entries(r, seat)]
    return {"locks": locks, "outs": outs, "concession": None}


# -- the playbook ---------------------------------------------------------------------------------


def compile_playbook(*, key: Mapping[str, Any], my_deck: Mapping[str, Any], my_sides: Mapping[str, Any],
                     my_cards: Sequence[Mapping[str, Any]], opponent: Mapping[str, Any] | None = None,
                     opponent_cards: Sequence[Mapping[str, Any]] | None = None,
                     reports: Mapping[str, Any] | None = None, samples: int = 600,
                     commander: Sequence[str] = ()) -> dict[str, Any]:
    """`my_deck`/`opponent`: `{"id", "name", "main": {card: copies}}`. `my_sides`: `{"play": side,
    "draw": side}` with `side = {"lines": [lines.line_dict...], "drops": {card: [drop4, drop6]}}`.
    `reports`: `{"play": matchup_report, "draw": matchup_report}` (me on the play / on the draw);
    none for the generic playbook. `commander`: a Commander deck's commander (card names), always
    available from the command zone: in every hand of the mulligan table, never drawn."""
    seats = {seat: my_sides[seat] for seat in ("play", "draw") if isinstance(my_sides.get(seat), Mapping)}
    report_list = _by_seat(reports)
    report_by_seat = {seat: reports[seat] for seat in ("play", "draw")
                      if reports and isinstance(reports.get(seat), Mapping)}
    copies = {str(k): int(v) for k, v in (my_deck.get("main") or {}).items()}
    lands = {str(c["name"]) for c in my_cards if "land" in str(c.get("typeLine") or "").casefold()}
    my_rows = card_rows(report_list, "me") if report_list else generic_card_rows(list(seats.values()))
    targets = target_rows(report_list) if report_list else {}
    cuts = cut_matrix(my_cards, opponent_cards, report_list) if opponent_cards is not None else {}
    cut_values = {name: row["cutValue"] for name, row in my_rows.items() if row.get("cutValue")}
    mulligan = {seat: mulligan_table(side, seat == "play", copies, lands, cut_values, samples=samples,
                                     commander=commander)
                for seat, side in seats.items()}
    choices = choice_table(my_cards)
    sequence = {seat: sequencing(side, [report_by_seat[seat]] if seat in report_by_seat else [])
                for seat, side in seats.items()}
    return {
        "schema": SCHEMA,
        "key": dict(key),
        "myDeck": {"id": my_deck.get("id"), "name": my_deck.get("name"), "main": copies},
        **({"commander": sorted(set(commander))} if commander else {}),
        "opponent": None if opponent is None else {"id": opponent.get("id"), "name": opponent.get("name"),
                                                   "main": dict(opponent.get("main") or {})},
        "weights": node_weights(report_list),
        "cards": my_rows,
        "targets": targets,
        "cuts": cuts,
        "sequencing": sequence,
        "choices": choices,
        "types": card_types(my_cards, {o for c in choices.values() for o in c["options"]}),
        "stats": tracked_stats(choices=choices, sequencing_lines=any(sequence.values()), targets=bool(targets),
                               matchup=opponent is not None),
        "mulligan": {**mulligan, "cutValues": cut_values},
        "roles": roles(list(seats.values()), my_rows, targets, cuts, report_list),
        "verdict": verdict_summary(report_by_seat),
        **win_model_fields(report_by_seat),
    }

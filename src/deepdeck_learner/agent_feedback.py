"""Feedback tools for the agent copilot: compile rules, read what an agent did.

An LLM that writes card roles needs two things it could not do before:
turn a sentence into the Engine's canonical JSON (the Oracle parser already
does this), and see what the agent actually chose in its games and why, so
it can check a rule instead of only claiming it helps.
"""

from __future__ import annotations

import json
import urllib.request
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from deepdeck_examples.rule_language import validate_card_filter, validate_condition

from .agent_studio import find_agent

MAX_REPLAYS = 50
MAX_ITEMS = 60


def _walk(value: Any, key: str) -> Iterator[Any]:
    if isinstance(value, Mapping):
        for name, item in value.items():
            if name == key:
                yield item
            yield from _walk(item, key)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item, key)


def _check(validate: Any, value: Any) -> str | None:
    try:
        validate(value)
    except ValueError as error:
        return str(error)
    return None


def compile_oracle_text(engine_url: str, text: str, *, timeout: float = 20.0) -> dict[str, Any]:
    """Compile Oracle English with the Engine parser and pick out role-ready pieces.

    The sentence is parsed as a static ability of a placeholder card, so write it
    the way a card would ("As long as there are four or more card types among
    cards in your graveyard, this creature gets +1/+1.").
    """
    text = text.strip()
    if not 0 < len(text) <= 1000:
        raise ValueError("Oracle text must contain 1-1000 characters.")
    body = json.dumps(
        {"cardName": "Rule Probe", "typeLine": "Creature — Probe", "oracleText": text}
    ).encode()
    request = urllib.request.Request(
        engine_url.rstrip("/") + "/oracle/rules",
        data=body,
        headers={"content-type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - local Engine
        parsed = json.load(response)
    rules = parsed.get("rules", [])
    conditions = [
        {"condition": item, "usableAsWhen": (error := _check(validate_condition, item)) is None}
        | ({"reason": error} if error else {})
        for item in _walk(rules, "condition")
    ]
    filters = [
        {"filter": item, "usableAsCard": (error := _check(validate_card_filter, item)) is None}
        | ({"reason": error} if error else {})
        for item in _walk(rules, "where")
    ]
    return {
        "status": parsed.get("status"),
        "rules": rules,
        "conditions": conditions,
        "cardFilters": filters,
        "note": (
            "Paste a usable condition as a card role's 'when' and a usable filter as its "
            "'card'. Rewrite 'controllerOf self' players as needed: in a role they mean us."
        ),
    }


def _label(selected: Mapping[str, Any]) -> str:
    if selected.get("label"):
        return str(selected["label"])
    cards = selected.get("cardInstanceIds")
    if isinstance(cards, list):
        return f"selected {len(cards)} card(s)"
    return str(selected.get("kind") or "")


def _card_names(state: Mapping[str, Any]) -> dict[str, str]:
    names: dict[str, str] = {}
    for player in state.get("players", []):
        for zone in ("hand", "battlefield", "graveyard", "library", "exile"):
            for card in player.get(zone) or []:
                if isinstance(card, Mapping) and card.get("instanceId"):
                    names[str(card["instanceId"])] = str(card.get("name", ""))
    return names


def _explanation(strategy: Mapping[str, Any]) -> dict[str, Any]:
    keep = (
        "kind",
        "choice",
        "reason",
        "equityCost",
        "valueModel",
        "appliedCardRoles",
        "score",
        "threshold",
        "keepValue",
        "candidates",
        "meanDraw",
        "castEquity",
    )
    result = {key: strategy[key] for key in keep if key in strategy}
    selected = strategy.get("selected")
    if isinstance(selected, Mapping):
        result["selected"] = {
            "actionId": selected.get("actionId"),
            "score": selected.get("score"),
            "reasons": [c.get("reason") for c in selected.get("contributions", [])][:4],
        }
        result["alternatives"] = [
            {"actionId": a.get("actionId"), "score": a.get("score")}
            for a in strategy.get("alternatives", [])[:3]
        ]
    return result


def explain_agent_decisions(
    root: Path,
    agent_id: str,
    *,
    decision_kinds: list[str] | None = None,
    contains: str = "",
    limit: int = 20,
) -> dict[str, Any]:
    """Recent decisions of an agent with the explanation it recorded, newest replays first.

    `decision_kinds` filters on the Engine decision kind (mulligan, priority,
    resolutionChoice, discard, attackers, blockers...); `contains` keeps
    decisions whose id or chosen label contains the text (a card name, 'surveil').
    """
    directory, _ = find_agent(root, agent_id)
    limit = max(1, min(MAX_ITEMS, int(limit)))
    kinds = {kind.casefold() for kind in decision_kinds or []}
    needle = contains.strip().casefold()
    replays = sorted(
        (directory / "replays").glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True
    )[:MAX_REPLAYS]
    items: list[dict[str, Any]] = []
    for path in replays:
        try:
            frames = json.loads(path.read_text(encoding="utf-8")).get("frames", [])
        except (OSError, ValueError):
            continue
        for frame in frames:
            decision = frame.get("decision") or {}
            strategy = frame.get("strategy")
            if not decision or not isinstance(strategy, Mapping):
                continue
            if kinds and str(decision.get("kind", "")).casefold() not in kinds:
                continue
            selected = frame.get("selectedAction") or {}
            names = _card_names(frame.get("state") or {})
            chosen_cards = [
                names.get(str(card), str(card)) for card in selected.get("cardInstanceIds", [])
            ]
            if any(name not in names.values() for name in chosen_cards):
                # Hidden zones (a searched or surveilled library) are not in the
                # spectator state; the agent recorded the candidates' names.
                recorded = [
                    str(item.get("name"))
                    for item in strategy.get("candidates") or []
                    if isinstance(item, Mapping) and item.get("selected")
                ]
                if len(recorded) == len(chosen_cards):
                    chosen_cards = recorded
            label = _label(selected)
            haystack = f"{decision.get('id', '')} {label} {' '.join(chosen_cards)}".casefold()
            if needle and needle not in haystack:
                continue
            state = frame.get("state") or {}
            items.append(
                {
                    "replay": path.stem,
                    "turn": state.get("turnNumber"),
                    "playerId": decision.get("playerId"),
                    "decisionId": decision.get("id"),
                    "kind": decision.get("kind"),
                    "chose": label,
                    "chosenCards": chosen_cards,
                    "explanation": _explanation(strategy),
                }
            )
            if len(items) >= limit:
                return {"agentId": agent_id, "decisions": items, "truncated": True}
    return {"agentId": agent_id, "decisions": items, "truncated": False}

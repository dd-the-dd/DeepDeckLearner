from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import random
import time
from collections import Counter
from collections.abc import Callable, Sequence
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import psutil
from deepdeck_agent import (
    Agent,
    AgentRunner,
    Decision,
    DecisionResponse,
    DeckPolicy,
    Event,
    Game,
    PlaySpeed,
    ServerTarget,
)
from deepdeck_agent.protocol import DecisionResolvedRequest

from deepdeck_learner import card_images, deck_legality
from deepdeck_learner.competition_names import seat_title
from deepdeck_learner.decision_audit import summarize_decisions
from deepdeck_learner.experience import ReplayStorageError, write_replay
from deepdeck_learner.formats import engine_mode
from deepdeck_learner.local_seats import local_player_ids
from deepdeck_learner.memory_guard import match_memory_limit_bytes
from deepdeck_learner.play_settings import TREE_VARIANTS, game_seed
from deepdeck_learner.replay_summary import replay_match_summary
from deepdeck_learner.statistics_metrics import ProfileCollector
from deepdeck_learner.statistics_store import (
    note_engine_analytics,
    note_storage_error,
    tracking_targets,
    write_match_results,
)

from .configuration import programmatic_config
from .deadlines import pass_deadlines
from .programmatic import attach_playbook, load_programmatic_agent
from .session_errors import RefusedActions
from .session_errors import engine_error as _engine_error
from .session_errors import recovered_error as _recovered_error

TERMINAL_STATUSES = frozenset(
    {"complete", "completed", "gameOver", "turnLimitReached", "error", "failed"}
)
REPLAY_ZONES = ("library", "hand", "battlefield", "graveyard", "exile", "commandZone")


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="Run a local batch between programmatic agents.")
    result.add_argument("--root", type=Path, required=True)
    result.add_argument("--spec", type=Path, required=True)
    result.add_argument("--engine-url", default="http://127.0.0.1:8787")
    return result


def _read_object(path: Path, *, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ValueError(f"Unable to read {label}: {error}") from error
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object.")
    return value


class DecisionRecorder:
    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []
        self.unmatched_feedback = 0
        self.metrics: ProfileCollector | None = None

    def reset(self) -> None:
        self.frames = []
        self.unmatched_feedback = 0
        self.metrics = None

    def summary(self) -> dict[str, Any]:
        return summarize_decisions(self.frames, unmatched_feedback=self.unmatched_feedback)


# Against a person, the AI leaves this long between two of its own plays that change the table.
# Time the person took to answer counts: a click never waits for this pause on top.
HUMAN_TABLE_HOLD_MS = 900
# The longest the Engine accepts between two decisions of a person.
PERSON_WAIT_MS = 600_000


def _table_shown(game: Game) -> tuple[Any, ...]:
    """What a person sees change on the table: life, hand sizes, public zones, stack, combat."""
    return (
        game.raw.get("turnNumber"),
        deepcopy(game.raw.get("stack")),
        deepcopy(game.raw.get("combat")),
        [
            (
                player.get("life"),
                len(player.get("hand") or []),
                *(deepcopy(player.get(zone)) for zone in ("battlefield", "graveyard", "exile")),
            )
            for player in game.raw.get("players") or []
        ],
    )


class Preparation:
    """The agents studying their decks before a game, as the page shows them while they do."""

    def __init__(self) -> None:
        self.pending = 0
        self.ready = 0
        self.started_at = 0

    def expect(self, agents: int) -> None:
        """A game starts. The Engine asks its agents one after the other: all are counted from here,
        so that the page waits once, for the last of them."""
        self.pending, self.ready, self.started_at = agents, 0, round(time.time() * 1000)
        self._tell()

    def one_ready(self) -> None:
        if self.pending:
            self.pending -= 1
            self.ready += 1
            self._tell()

    def over(self) -> None:
        """The game is under way or ended: nobody waits for an agent the Engine never asked."""
        if self.pending:
            self.pending = 0
            self._tell()

    def _tell(self) -> None:
        told = {"pending": self.pending, "ready": self.ready, "startedAtUnixMs": self.started_at}
        print("DEEPDECK_PLAYTEST_SESSION " + json.dumps({"preparation": told}), flush=True)


PREPARATION = Preparation()


class RecordingAgent(Agent):
    """Observe SDK decisions without changing the policy or legal-action selection."""

    def __init__(
        self,
        delegate: Agent,
        recorder: DecisionRecorder,
        *,
        decision_interval_ms: int = 0,
        table_hold_ms: int = 0,
    ) -> None:
        self.table_hold_ms = table_hold_ms
        self._shown: tuple[Any, ...] | None = None
        self._played_at: float | None = None
        self.delegate = delegate
        self.recorder = recorder
        self.decision_interval_ms = decision_interval_ms

    def _interval_ms(self, decision: Decision) -> float:
        """The shortest this decision may take: longer when its own turn just changed the table."""
        if not self.table_hold_ms or not decision.game.is_my_turn:
            return self.decision_interval_ms
        shown = _table_shown(decision.game)
        changed, self._shown = shown != self._shown, shown
        if not changed:
            return self.decision_interval_ms
        since = 0.0 if self._played_at is None else (time.monotonic() - self._played_at) * 1000
        hold = max(0.0, self.table_hold_ms - since)
        deadline = decision.deadline_unix_ms
        if deadline is not None:  # Never lose a decision to its pause.
            hold = min(hold, max(0.0, (deadline - time.time() * 1000) / 2))
        return max(hold, self.decision_interval_ms)

    async def analyze_starting_situation(
        self, observation: dict[str, object], known_deck: list[dict[str, object]]
    ) -> None:
        try:
            await self.delegate.analyze_starting_situation(observation, known_deck)
        finally:
            PREPARATION.one_ready()

    async def on_game_start(self, game: Game, known_deck: list[dict[str, object]]) -> None:
        await self.delegate.on_game_start(game, known_deck)

    async def on_observation(self, game: Game) -> None:
        if self.recorder.metrics:
            self.recorder.metrics.observe({"state": game.raw})
        await self.delegate.on_observation(game)

    async def on_event(self, event: Event, game: Game) -> None:
        await self.delegate.on_event(event, game)

    async def on_game_end(self, outcome: dict[str, object]) -> None:
        await self.delegate.on_game_end(outcome)

    async def on_decision_resolved(self, result: DecisionResolvedRequest) -> None:
        for frame in reversed(self.recorder.frames):
            if (
                (frame.get("decision") or {}).get("id") == result.request_id
                and isinstance(frame.get("agentDecision"), dict)
                and not frame["agentDecision"].get("resolution")
            ):
                proposed = deepcopy(frame.get("selectedAction"))
                if result.action_id:
                    selected = frame.get("selectedAction") or {}
                    if selected.get("id") != result.action_id:
                        selected = {"id": result.action_id, "label": "Engine fallback"}
                    frame["selectedAction"] = selected
                if result.fallback_reason:
                    frame["fallbackReason"] = result.fallback_reason
                    frame["agentResponse"] = proposed
                    frame["selectedAction"] = {
                        "id": result.action_id,
                        "label": "Engine fallback"
                        if result.action_id
                        else "Engine fallback · exact choice not supplied",
                    }
                frame["agentDecision"]["resolution"] = (
                    "fallback" if result.fallback_reason else "confirmed"
                )
                break
        else:
            self.recorder.unmatched_feedback += 1
        await self.delegate.on_decision_resolved(result)

    async def make_decision(self, decision: Decision) -> DecisionResponse:
        if self.recorder.metrics:
            self.recorder.metrics.observe({"state": decision.game.raw})
        started = time.perf_counter()
        interval_ms = self._interval_ms(decision)
        frame = compact_view(
            {
                "state": decision.game.raw,
                "revision": len(self.recorder.frames) + 1,
                "decision": {
                    "id": decision.request_id,
                    "kind": decision.kind,
                    # Its own seat, unless the agent answers for a player it controls.
                    "playerId": decision.raw.get("playerId") or decision.player_id,
                    "decidedByPlayerId": decision.raw.get("decidedByPlayerId"),
                },
            }
        )
        diagnostics: dict[str, Any] = {"status": "pending", "resolution": None}
        frame["agentDecision"] = diagnostics
        # Keep cancelled/error attempts too. Appending only after a successful
        # return made missing decisions look like a complete healthy trace.
        self.recorder.frames.append(frame)
        policy_started = time.perf_counter()
        try:
            response = await self.delegate.make_decision(decision)
        except asyncio.CancelledError:
            diagnostics.update(status="cancelled", error="The SDK cancelled this decision handler.")
            raise
        except Exception as error:
            diagnostics.update(status="error", error=str(error)[:300])
            raise
        finally:
            diagnostics["policyDurationMs"] = round(
                (time.perf_counter() - policy_started) * 1000, 3
            )
            diagnostics["durationMs"] = round((time.perf_counter() - started) * 1000, 3)
        action = next(
            (candidate for candidate in decision.actions if candidate.id == response.action_id),
            None,
        )
        frame["selectedAction"] = {
            **(deepcopy(action.raw) if action is not None else {}),
            **response.model_dump(by_alias=True, exclude_none=True),
            "id": response.action_id,
            "label": action.label if action else decision.kind,
        }
        explanation = getattr(self.delegate, "last_decision_explanation", None)
        if isinstance(explanation, dict):
            frame["strategy"] = deepcopy(explanation)
        # Local pacing is independent of the League SDK's transport clock. Do
        # not cancel a useful policy merely because it needs more than 1ms.
        remaining = interval_ms / 1000 - (time.perf_counter() - started)
        if remaining > 0:
            try:
                await asyncio.sleep(remaining)
            except asyncio.CancelledError:
                diagnostics.update(status="cancelled", error="Local decision pacing was cancelled.")
                diagnostics["durationMs"] = round((time.perf_counter() - started) * 1000, 3)
                raise
        self._played_at = time.monotonic()
        diagnostics["status"] = "returned"
        diagnostics["durationMs"] = round((time.perf_counter() - started) * 1000, 3)
        return response


def _runner(
    policy_path: Path,
    engine_url: str,
    recorder: DecisionRecorder | None = None,
    *,
    namespace: str = "",
    speed: PlaySpeed = PlaySpeed.SECOND_1,
    decision_interval_ms: int = 0,
    table_hold_ms: int = 0,
    shared_playbooks: Sequence[Path] | None = None,
    cast_equity: bool = False,
    net_planner: bool | str = False,
    on_agent: Callable[[Any], None] | None = None,
    extra_formats: Sequence[str] = (),
) -> AgentRunner:
    agent, policy = load_programmatic_agent(
        policy_path, shared_playbooks=shared_playbooks, cast_equity=cast_equity,
        net_planner=net_planner,
    )
    submits = getattr(agent, "submits", False) is True
    if on_agent is not None:  # The pilot itself, to load the playbooks later games need.
        on_agent(agent)
    if recorder is not None:
        agent = RecordingAgent(
            agent, recorder, decision_interval_ms=decision_interval_ms, table_hold_ms=table_hold_ms
        )
    config = programmatic_config(policy)
    if submits:
        config = replace(config, priority_submissions=True)
    if namespace:
        config = replace(config, agent_id=f"{config.agent_id}.local.{namespace}")
    if extra_formats:
        # A set position plays in the Engine's free-form game mode, with the position's own
        # cards rather than one of the agent's decks.
        config = replace(
            config,
            formats=tuple(dict.fromkeys((*config.formats, *extra_formats))),
            decks=DeckPolicy.all(),
        )
    return pass_deadlines(AgentRunner(
        agent=agent,
        config=config,
        target=ServerTarget.local(engine_url),
        speed=speed,
    ), agent)


def seat_variant(seat: dict[str, Any]) -> str | None:
    """A seat's `playbook` field: True is the Playbook variant (as stored before v2 existed),
    "v2" Playbook v2 (the same shared playbook, plus the cast scorer), "v3" Playbook v3 (a search
    in the card effect net, Playbook v2 as its fallback), "v3.1" Playbook v3.1 (v3 against an
    opponent who answers), "v3.2" Playbook v3.2 (the line with the best expected win share), "v4"
    Playbook v4 (the same search, valued by who wins first), "v5-..." Playbook v5 (`net_tree`); else
    the plain pilot."""
    if seat.get("playbook") in ("v2", "v3", "v3.1", "v3.2", "v4", *TREE_VARIANTS):
        return f"playbook-{seat['playbook']}"
    return "playbook" if seat.get("playbook") else None


def _tree_variant(variant: str | None) -> str | None:
    """The Playbook v5 setting of a `seat_variant` ("v5-known-10s"); None for another variant."""
    return variant.removeprefix("playbook-") if variant and variant.startswith("playbook-v5-") else None


def _deck_library(root: Path, game_format: str, engine_url: str) -> list[Any]:
    """The saved decks of a format, for Playbook v5 to guess the opponent's from. The cards of a deck get
    their rules when it is first guessed."""
    from deepdeck_learner.card_models import (
        CardModelError,
        card_identifier,
        compile_oracle_rules,
        enrich_card_characteristics,
    )

    from .net_tree import deck_list

    def with_rules(cards: Sequence[Any]) -> list[Any]:
        # (the saved decks have no printed power: its creatures would be read as harmless)
        with contextlib.suppress(CardModelError):
            cards = enrich_card_characteristics(root, [dict(c) for c in cards])
        rules = compile_oracle_rules(root, engine_url, [dict(c) for c in cards])
        return [{**c, "rules": rules.get(card_identifier(c), c.get("rules") or [])} for c in cards]

    decks = []
    for path in sorted((root / ".deepdeck" / "decks").glob("*.json")):
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(saved, dict) and saved.get("format") == game_format and saved.get("cards"):
            decks.append(deck_list(path.stem, saved["cards"], counted=True, load=with_rules))
    return decks


def _variant_field(seat: dict[str, Any]) -> dict[str, str]:
    variant = seat_variant(seat)
    return {"variant": variant} if variant else {}


def runner_key(seat: dict[str, Any]) -> str:
    """One runner per agent, and another per Playbook variant (a mirror can seat each); a variant that keeps
    the net of its deck has one per seat (`number_copies`)."""
    variant = seat_variant(seat)
    copy = f"@{seat['runnerCopy']}" if seat.get("runnerCopy") else ""
    return f"{seat['agentId']}#{variant}{copy}" if variant else str(seat["agentId"])


NET_VARIANTS = {"playbook-v3": "v3", "playbook-v3.1": "v3.1", "playbook-v3.2": "v3.2", "playbook-v4": "v4"}


def _net_planner(variant: str | None) -> str | None:
    return NET_VARIANTS.get(variant or "") or _tree_variant(variant)


def number_copies(seats: Sequence[dict[str, Any]]) -> None:
    """Seats of one net agent at the same setting get an agent each: it holds the net of one deck, so one
    agent in two seats played the second with the first one's cards."""
    taken: dict[str, int] = {}
    for seat in seats:
        seat.pop("runnerCopy", None)
        if seat.get("kind") == "human" or not _net_planner(seat_variant(seat)):
            continue
        key = runner_key(seat)
        taken[key] = taken.get(key, 0) + 1
        if taken[key] > 1:
            seat["runnerCopy"] = taken[key]


def prepare_playbooks(
    root: Path,
    spec: dict[str, Any],
    decks: Sequence[dict[str, Any]],
    ensure: Callable[..., dict[str, Any]] | None = None,
    *,
    cache: dict[str, dict[str, Any]] | None = None,
) -> None:
    """Compile (or reuse) the shared generic playbook of the deck each Playbook seat plays in
    this match: `spec` is the match's spec (random agents drawn) and `decks` the decks drawn for
    it, one per seat. A random deck is drawn first, so only the playbooks of the decks that
    play are prepared, never those of a whole pool. `cache` keeps each deck's result for the
    later games of the batch. A deck whose playbook fails is played by the plain pilot, noted in
    the seat's `playbookVariant` (and so in replays)."""
    cache = {} if cache is None else cache
    seats = [(seat, deck) for seat, deck in zip(spec["seats"], decks, strict=True)
             if seat.get("kind") != "human" and seat.get("playbook")]
    if not seats:
        return
    if ensure is None:
        from deepdeck_learner.deck_playbooks import ensure_deck_playbook

        ensure = ensure_deck_playbook
    # A table someone waits at never compiles a playbook stale only by code, nor a missing one:
    # it plays the stale one (or the plain pilot) and the Learner recompiles it in the background
    # (`recompile` in the progress marker). Batches and competitions keep compiling first.
    defer = {"defer": True} if spec.get("interactive") else {}
    needed = {str(deck["id"]): deck for _seat, deck in seats}
    todo = [deck_id for deck_id in needed if deck_id not in cache]
    recompile: list[str] = []
    for index, deck_id in enumerate(todo, start=1):
        deck = needed[deck_id]
        name = str(deck.get("name") or deck_id)
        _playbook_progress(state="preparing", deck=name, index=index, total=len(todo))
        started = time.perf_counter()
        try:
            status = ensure(root, deck_id, name, deck["cards"],
                            log=lambda line: print(line, flush=True), **defer)
            deferred = status.get("deferred")
            if deferred:
                recompile.append(deck_id)
            if deferred == "missing":
                cache[deck_id] = {"ok": False, "deferred": deferred,
                                  "error": "Not compiled yet: it compiles in the background for the next game."}
            else:
                cache[deck_id] = {"ok": True, "folder": status["folder"], "compiled": status["compiled"],
                                  "seconds": round(time.perf_counter() - started, 1),
                                  **({"deferred": deferred} if deferred else {})}
        except Exception as error:  # A playbook never stops the match: play the plain pilot.
            print(f"The playbook of {name} could not be prepared: {error}", flush=True)
            cache[deck_id] = {"ok": False, "error": f"{type(error).__name__}: {error}"[:300]}
    failed = [str(needed[d].get("name") or d) for d in needed if not cache[d]["ok"]
              and not cache[d].get("deferred")]
    waiting = [str(needed[d].get("name") or d) for d in needed if not cache[d]["ok"] and cache[d].get("deferred")]
    notes = ([f"Playing without a playbook for {', '.join(failed)}: it could not be prepared."] if failed else []) + (
        [f"Playing without a playbook for {', '.join(waiting)}: it is compiling in the background for the next game."]
        if waiting else [])
    note = " ".join(notes) or None
    for seat, deck in seats:
        # Every playbook this seat's pilot has needed so far, so its runner keeps them all.
        pool = {str(d["id"]) for d in seat.get("decks") or []} | {str(deck["id"])}
        mine = {d: result for d, result in cache.items() if d in pool}
        seat["playbookFolders"] = [r["folder"] for r in mine.values() if r["ok"]]
        seat["playbookVariant"] = {"decks": {d: {k: v for k, v in r.items() if k != "folder"}
                                             for d, r in mine.items()}, "note": note}
    if todo:
        _playbook_progress(state="fallback" if note else "ready", total=len(todo), note=note,
                           compiled=sum(bool(cache[d].get("compiled")) for d in todo),
                           **({"recompile": recompile} if recompile else {}))


def _playbook_progress(**fields: Any) -> None:
    print("DEEPDECK_PLAYBOOK_PROGRESS " + json.dumps(fields), flush=True)


def playbook_selection(seat: dict[str, Any], deck_id: str) -> dict[str, Any] | None:
    """What a replay records of a seat's Playbook variant for the deck it played."""
    if not seat.get("playbook"):
        return None
    deck = ((seat.get("playbookVariant") or {}).get("decks") or {}).get(deck_id) or {}
    return {"requested": True, "used": bool(deck.get("ok")),
            **({"note": deck["error"]} if deck.get("error") else {})}


def _chosen_values(definition: dict[str, Any]) -> list[dict[str, str]]:
    """What a permanent named or chose as it entered (CR 614.12, 607.2: public)."""
    rules = definition.get("rules")
    return [
        {"decisionId": str(rule.get("decisionId") or ""), "value": rule["value"]}
        for rule in (rules if isinstance(rules, list) else [])
        if isinstance(rule, dict)
        and rule.get("kind") == "storedDecisionValue"
        and isinstance(rule.get("value"), str)
        and rule["value"]
    ]


def _compact_card(card: Any) -> dict[str, Any] | None:
    if not isinstance(card, dict):
        return None
    definition = card.get("definition")
    definition = definition if isinstance(definition, dict) else {}
    return {
        key: value
        for key, value in {
            **{
                key: deepcopy(value)
                for key, value in card.items()
                if key not in {"definition", "rules"}
            },
            "instanceId": card.get("instanceId"),
            "name": definition.get("name", card.get("name")),
            "cardId": definition.get("id", card.get("cardId")),
            "controllerId": card.get("controllerId", card.get("controller")),
            "ownerId": card.get("ownerId", card.get("owner")),
            "tapped": card.get("tapped"),
            "manaCost": definition.get("manaCost", card.get("manaCost")),
            "typeLine": definition.get("typeLine", card.get("typeLine")),
            "power": card.get("power", definition.get("power")),
            "toughness": card.get("toughness", definition.get("toughness")),
            "counters": card.get("counters"),
            "keywords": definition.get("keywords", card.get("keywords")),
            "chosenValues": _chosen_values(definition) or card.get("chosenValues"),
        }.items()
        if value not in (None, [], {})
    }


LINKED_EXILE_KINDS = frozenset({"exiledWith", "exiledWithSource"})
PLAYER_MARKER_KINDS = frozenset(
    {"dungeonPosition", "initiative", "monarch", "cityBlessing", "ringEmblem"}
)
"""What the table draws as a player's marker card (`PIXI_MARKER_MODIFIERS` in Pixi)."""


def _linked_exile_records(modifiers: Any) -> list[dict[str, Any]]:
    """The links of exiled cards to their source (CR 607.2a), and nothing else.

    The table draws an imprinted card (Chrome Mox, Isochron Scepter) tucked
    under its source from these records; the other rule modifiers stay out of
    the compact frame.
    """
    if not isinstance(modifiers, list):
        return []
    return [
        {
            "kind": modifier["kind"],
            "sourceCardInstanceId": modifier["sourceCardInstanceId"],
            "cardInstanceId": modifier["cardInstanceId"],
        }
        for modifier in modifiers
        if isinstance(modifier, dict)
        and modifier.get("kind") in LINKED_EXILE_KINDS
        and modifier.get("sourceCardInstanceId")
        and modifier.get("cardInstanceId")
    ]


def _player_markers(modifiers: Any) -> list[dict[str, Any]]:
    """The dungeon rooms and designations of the players, for their marker cards."""
    return [
        deepcopy(modifier)
        for modifier in (modifiers if isinstance(modifiers, list) else [])
        if isinstance(modifier, dict)
        and modifier.get("kind") in PLAYER_MARKER_KINDS
        and modifier.get("playerId")
    ]


def _hide_libraries(state: dict[str, Any]) -> None:
    """A recording holds no library card, not even the top one a player may look at."""
    for player in state.get("players") or []:
        for zone in ("library", "sideboard"):
            if isinstance(player, dict) and isinstance(player.get(zone), list):
                player[zone] = [None] * len(player[zone])


def compact_view(view: dict[str, Any]) -> dict[str, Any]:
    state = view.get("state", {})
    state = state if isinstance(state, dict) else {}
    compact_state = {
        key: deepcopy(value)
        for key, value in state.items()
        if key
        in {
            "activePlayer",
            "priorityPlayer",
            "activePlayerId",
            "priorityPlayerId",
            "turnNumber",
            "step",
            "status",
            "outcome",
            "winnerIds",
            "combat",
            "gameMode",
            "phase",
        }
    }
    shown = [
        *_linked_exile_records(state.get("ruleModifiers")),
        *_player_markers(state.get("ruleModifiers")),
    ]
    if shown:
        compact_state["ruleModifiers"] = shown
    compact_players: list[dict[str, Any]] = []
    for player in state.get("players", []):
        if not isinstance(player, dict):
            continue
        compact_player = {
            key: deepcopy(player.get(key))
            for key in (
                "id",
                "name",
                "life",
                "poisonCounters",
                "hasLost",
                "energyCounters",
                "manaPool",
                "commanderDamageTaken",
                "landsPlayedThisTurn",
            )
            if player.get(key) is not None
        }
        for zone in REPLAY_ZONES:
            cards = player.get(zone, [])
            if isinstance(cards, list):
                compact_player[zone] = [_compact_card(card) for card in cards]
        compact_players.append(compact_player)
    compact_state["players"] = compact_players
    compact_state["stack"] = []
    for item in state.get("stack", []):
        if not isinstance(item, dict):
            continue
        card = _compact_card(item.get("card"))
        if card is not None:
            compact_state["stack"].append(
                {
                    key: deepcopy(value)
                    for key, value in {
                        "id": item.get("id"),
                        "controller": item.get("controller"),
                        "abilityKind": item.get("abilityKind"),
                        "targets": item.get("targets"),
                        "cantBeCountered": item.get("cantBeCountered"),
                        "card": card,
                    }.items()
                    if value is not None
                }
            )
    decision = view.get("decision")
    compact_decision = None
    if isinstance(decision, dict):
        compact_decision = {
            key: deepcopy(decision.get(key))
            for key in (
                "id",
                "kind",
                "playerId",
                "decidedByPlayerId",
                "choice",
                "sourceCardInstanceId",
            )
            if decision.get(key) is not None
        }
    return {
        "schemaVersion": view.get("schemaVersion", "mtg-game-session/v1"),
        "revision": view.get("revision"),
        "state": compact_state,
        "decision": compact_decision,
        "matchState": deepcopy(view.get("matchState")),
    }


LOOP_SHORTCUT_SUMMARY_KEYS = (
    "loopingPlayerId",
    "requestedIterations",
    "performedIterations",
    "stopReason",
    "breakpoint",
    "bodyLength",
    "firstEventSequence",
    "lastEventSequence",
)


CHOICE_EVENT_KEYS = {
    "activatedAbilityPutOnStack": ("cardName", "targets", "modes", "xValue"),
    "basicLandTypeChosen": ("decisionId", "landType"),
    "cardNameChosen": ("decisionId", "name", "sourceName"),
    "colorChosen": ("decisionId", "color"),
    "colorsChosen": ("decisionId", "colors"),
    "creatureTypeChosen": ("decisionId", "creatureType"),
    "entryChoiceMade": ("decisionId", "value", "sourceName"),
    "optionalActionChosen": ("chosen",),
    "resolutionChoiceMade": ("decisionId", "selected"),
    "spellCast": ("cardName", "targets", "modes", "xValue"),
    "triggeredAbilityPutOnStack": ("cardName",),
    "triggeredAbilityTargetsChosen": ("targets", "modes"),
}
"""What the table's story says of each choice (`pixiChoiceNarrator` in Pixi).

Names, types, colours, targets and modes are public when they are chosen. The
cards chosen while an effect resolves may not be: see `_shown_selection`.
"""

HIDDEN_CHOICE = "hidden:card:0"
"""Stands for a chosen card the frame does not show; the table says "a card"."""


def _shown_card_ids(state: dict[str, Any]) -> set[str]:
    cards = [
        card
        for player in state.get("players", [])
        if isinstance(player, dict)
        for zone in REPLAY_ZONES
        for card in player.get(zone) or []
    ]
    cards += [item.get("card") for item in state.get("stack", []) if isinstance(item, dict)]
    return {str(card["instanceId"]) for card in cards if isinstance(card, dict) and card.get("instanceId")}


def _shown_selection(selected: Any, shown: set[str]) -> Any:
    """The chosen options, with the cards this frame does not show left unnamed.

    A card's instance id carries its identity ("<owner>:<definition>:<index>").
    """
    if not isinstance(selected, list):
        return selected
    return [
        HIDDEN_CHOICE
        if isinstance(value, str) and value.count(":") >= 2 and value not in shown
        else value
        for value in selected
    ]


def _choice_detail(event: dict[str, Any], shown: set[str]) -> dict[str, Any]:
    """The public words of a choice event: only `CHOICE_EVENT_KEYS`, never its whole payload."""
    detail = event.get("detail")
    if not isinstance(detail, dict):
        return {}
    decisions = detail.get("decisions")
    decisions = decisions if isinstance(decisions, dict) else {}
    said = {
        "modes": decisions.get("chosenModes"),
        "xValue": decisions.get("xValue"),
        **detail,
    }
    return {
        key: _shown_selection(said[key], shown) if key == "selected" else deepcopy(said[key])
        for key in CHOICE_EVENT_KEYS.get(str(event.get("kind")), ())
        if said.get(key) not in (None, {})
    }


def _spectator_event_summaries(state: dict[str, Any], after: int) -> list[dict[str, Any]]:
    """Keep visual/audio event identities, never arbitrary private event payloads.

    Choices and targets keep the words the table's story needs (`_choice_detail`).

    New events are stored once. A quiet frame repeats only its latest event so
    the renderer's sequence cursor does not appear to seek backwards.
    """
    events = [event for event in state.get("events", []) if isinstance(event, dict)]
    fresh = [
        event
        for event in events
        if isinstance(event.get("sequence"), int) and event["sequence"] > after
    ]
    shown = _shown_card_ids(state)
    result = []
    for event in fresh or events[-1:]:
        summary = {
            key: deepcopy(event[key])
            for key in ("sequence", "kind", "turnNumber", "step", "playerId", "cardInstanceId")
            if key in event
        }
        detail = event.get("detail")
        if isinstance(detail, dict) and isinstance(detail.get("stackId"), str):
            summary["detail"] = {"stackId": detail["stackId"]}
        if choice := _choice_detail(event, shown):
            summary["detail"] = {**summary.get("detail", {}), **choice}
        if isinstance(detail, dict) and event.get("kind") == "loopShortcutCompleted":
            # Public loop summary: replays collapse the replayed event range.
            summary["detail"] = {
                key: deepcopy(detail[key])
                for key in LOOP_SHORTCUT_SUMMARY_KEYS
                if key in detail
            }
        result.append(summary)
    return result


# AI-only tables only need the session view to notice the end of the game and
# to page the Engine's spectator buffer (512 frames, up to 4 x 128 per pass), so
# a slower poll loses no frames. Tables with a human keep a responsive cadence.
AI_TABLE_OBSERVATION_SECONDS = 0.25
HUMAN_TABLE_OBSERVATION_SECONDS = 0.05
HUMAN_DECISION_OBSERVATION_SECONDS = 0.25


def _observation_interval(view: dict[str, Any], human_ids: Sequence[str]) -> float:
    if not human_ids:
        return AI_TABLE_OBSERVATION_SECONDS
    decision = view.get("decision") or {}
    # Under a control (Mindslaver), the controller answers, not the player asked.
    if (decision.get("decidedByPlayerId") or decision.get("playerId")) in human_ids:
        return HUMAN_DECISION_OBSERVATION_SECONDS
    return HUMAN_TABLE_OBSERVATION_SECONDS


def _terminal(view: dict[str, Any]) -> bool:
    state = view.get("state", {})
    if not isinstance(state, dict):
        return False
    match_state = view.get("matchState")
    if isinstance(match_state, dict) and match_state.get("winnerPlayerId"):
        return True
    if view.get("error") and not view.get("decision"):
        return True  # (with a decision pending, the turn was restored and the match goes on)
    if isinstance(match_state, dict):
        # A Legacy session continues through sideboarding. Do not cancel the
        # remaining rounds when the first game has an outcome but no choice yet.
        if match_state.get("phase") == "sideboarding":
            return False
        if isinstance(state.get("outcome"), dict) and state["outcome"].get("winner"):
            return match_state.get("phase") == "complete"
    status = str(state.get("status", ""))
    return view.get("decision") is None and (
        bool(state.get("outcome")) or status in TERMINAL_STATUSES
    )


class RoundLog:
    """Rebuild each game of a match from the Engine's running score.

    The Engine reports only the current game number and wins per player, so
    a round's winner is the player whose win count went up. A game number
    that advances without a new win was a draw.
    """

    def __init__(self) -> None:
        self.rounds: list[dict[str, Any]] = []
        self._wins: dict[str, int] = {}

    def observe(self, view: dict[str, Any]) -> None:
        match_state = view.get("matchState")
        if not isinstance(match_state, dict):
            return
        wins = match_state.get("winsByPlayerId")
        if isinstance(wins, dict):
            for player_id, count in sorted(wins.items()):
                for _ in range(int(count or 0) - self._wins.get(str(player_id), 0)):
                    self._add(str(player_id))
                self._wins[str(player_id)] = max(self._wins.get(str(player_id), 0), int(count or 0))
        while len(self.rounds) < int(match_state.get("gameNumber") or 1) - 1:
            self._add(None)

    def finish(self, view: dict[str, Any]) -> list[dict[str, Any]]:
        self.observe(view)
        if not self.rounds:
            # A single-game format has no match state: the game is the match.
            self._add(_winner(view))
        return [dict(item) for item in self.rounds]

    def _add(self, winner: str | None) -> None:
        self.rounds.append({"gameNumber": len(self.rounds) + 1, "winnerPlayerId": winner})


def _live_score(view: dict[str, Any]) -> dict[str, Any] | None:
    """The games won so far by each player of a running match, and the current game number."""
    match_state = view.get("matchState")
    wins = match_state.get("winsByPlayerId") if isinstance(match_state, dict) else None
    if not isinstance(match_state, dict) or not isinstance(wins, dict):
        return None
    return {"wins": wins, "gameNumber": int(match_state.get("gameNumber") or 1)}


def _winner(view: dict[str, Any]) -> str | None:
    match_state = view.get("matchState")
    if isinstance(match_state, dict) and match_state.get("winnerPlayerId"):
        return str(match_state["winnerPlayerId"])
    state = view.get("state", {})
    outcome = state.get("outcome", {}) if isinstance(state, dict) else {}
    return str(outcome["winner"]) if isinstance(outcome, dict) and outcome.get("winner") else None


def _selected_decks(spec: dict[str, Any], randomizer: random.Random) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    for seat in spec["seats"]:
        decks = seat.get("decks", [])
        if not isinstance(decks, list) or not decks:
            raise ValueError(f"{seat.get('name', 'An agent')} has no playable deck.")
        selected.append(randomizer.choice(decks) if seat.get("randomDeck") else decks[0])
    return selected


def _legal_decks(
    root: Path, decks: list[dict[str, Any]], game_format: str
) -> list[dict[str, Any]]:
    result = []
    for deck in decks:
        if game_format == "commander":
            size = deck_legality.commander_size(deck["cards"])
            if size < deck_legality.COMMANDER_SIZE:
                raise ValueError(
                    f"{deck.get('name', deck['id'])} cannot be played: Commander needs exactly "
                    f"{deck_legality.COMMANDER_SIZE} cards including the commander, and this deck "
                    f"has {size}."
                )
        cards, report = deck_legality.enforce(root, deck["cards"], game_format)
        if report["status"] == "adjusted":
            print(
                f"Adjusted {deck.get('name', deck['id'])} for this match: "
                f"{deck_legality.describe(report)}",
                flush=True,
            )
            deck = {**deck, "cards": cards}
        result.append(deck)
    return result


def _selected_match_spec(spec: dict[str, Any], randomizer: random.Random) -> dict[str, Any]:
    """Draw each random seat again, from its frozen eligible agent/deck pool."""
    seats: list[dict[str, Any]] = []
    for seat in spec["seats"]:
        pool = seat.get("agentPool")
        if pool is not None:
            if (
                not isinstance(pool, list)
                or not pool
                or any(not isinstance(item, dict) for item in pool)
            ):
                raise ValueError("A random agent seat has no valid frozen candidate pool.")
            seats.append(dict(randomizer.choice(pool)))
        else:
            seats.append(dict(seat))
    return {**spec, "seats": seats}


def _starting_player(spec: dict[str, Any], game_index: int, randomizer: random.Random) -> int:
    setting = spec.get("startingSeat")
    seats = len(spec["seats"])
    if setting == "random":
        return randomizer.randrange(seats)
    if setting == "rotate":
        return (game_index - 1) % seats
    if type(setting) is int and 1 <= setting <= seats:
        if (spec.get("series") or {}).get("alternate"):  # The seat of the first game, then the others.
            return (int(setting) + game_index - 2) % seats
        return int(setting) - 1
    return game_index % seats  # Preserve old saved batch specifications.


def series_over(spec: dict[str, Any], games: Sequence[dict[str, Any]]) -> bool:
    """Whether a playoff series stops after these games: a player has the wins it takes, or a game
    had no winner (the competition decides what a draw means)."""
    series = spec.get("series")
    if not series:
        return False
    if any(game.get("winner") is None for game in games):
        return True
    wins = Counter({str(player): int(n) for player, n in series["wins"].items()})
    wins.update(str(game["winner"]) for game in games)
    return max(wins.values(), default=0) >= int(series["winsNeeded"])


def _memory_is_high() -> bool:
    """Whether this process holds so much that another game could reach its limit: the series then goes on
    in a new process."""
    limit = match_memory_limit_bytes()
    return bool(limit) and int(psutil.Process().memory_info().rss) > limit * SERIES_MEMORY_SHARE


SERIES_MEMORY_SHARE = 0.6


def _write_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(path.suffix + ".pending")
    pending.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    pending.replace(path)


def _append_results(root: Path, rows: list[tuple[dict[str, Any], dict[str, Any]]]) -> None:
    try:
        write_match_results(
            root, [(seat, row, row.pop("advancedProfile", None)) for seat, row in rows]
        )
    except OSError as error:
        note_storage_error(root, error)
        print(f"DEEPDECK_STATISTICS_STORAGE_ERROR {error}", flush=True)


def _save_replay(
    root: Path,
    batch_id: str,
    game_index: int,
    spec: dict[str, Any],
    decks: list[dict[str, Any]],
    frames: list[dict[str, Any]],
    final_view: dict[str, Any],
    duration_seconds: float | None = None,
    *,
    capture_status: str | None = None,
    capture_error: str | None = None,
    decision_audit: dict[str, Any] | None = None,
    refused_actions: RefusedActions | None = None,
) -> str:
    replay_id = f"batch-{batch_id}-{game_index:04d}"
    state = final_view.get("state", {})
    state = state if isinstance(state, dict) else {}
    replay: dict[str, Any] = {
        "schemaVersion": "deepdeck-replay/v1",
        "id": replay_id,
        "createdAtUnixMs": int(time.time() * 1000),
        "metadata": {
            "source": "local-table" if spec.get("interactive") else "local-batch",
            "batchId": batch_id,
            "episode": game_index,
            "competitionId": spec.get("competitionId"),
            "competitionMatchId": spec.get("competitionMatchId"),
            "seed": game_seed(spec, game_index),
            "startingSeat": spec.get("resolvedStartingSeat"),
            "playSettings": spec.get("playSettings"),
            "agentTiming": spec.get("agentTiming", []),
            "decisionAudit": decision_audit or summarize_decisions(frames),
            "captureError": str(capture_error or _engine_error(final_view) or "")[:2000] or None,
            "recoveredError": _recovered_error(final_view),
            **(refused_actions or RefusedActions()).report(),
            "matchupId": " vs ".join(str(seat["name"]) for seat in spec["seats"]),
            "decks": [str(deck["id"]) for deck in decks],
            "deckNames": [str(deck.get("name", deck["id"])) for deck in decks],
            "participants": [
                {
                    "name": seat["name"],
                    "kind": seat.get("kind", "agent"),
                    "agentId": seat.get("agentId"),
                    "deckId": deck["id"],
                    **(
                        {"displayName": seat["displayName"], "persona": seat.get("persona")}
                        if seat.get("displayName")
                        else {}
                    ),
                    **(
                        {"playbook": selection}
                        if (selection := playbook_selection(seat, str(deck["id"])))
                        else {}
                    ),
                    "playerId": local_player_ids(
                        item.get("kind", "agent") for item in spec["seats"]
                    )[index],
                }
                for index, (seat, deck) in enumerate(zip(spec["seats"], decks, strict=True))
            ],
            "gameMode": spec["format"],
            "gameStatus": capture_status
            or ("error" if _engine_error(final_view) else state.get("status", "complete")),
            "roundNumber": (final_view.get("matchState") or {}).get("gameNumber", 1),
            "matchState": deepcopy(final_view.get("matchState")),
            "seatSelection": [
                {
                    **(seat.get("selection") or {}),
                    "selectedAgent": seat["agentId"],
                    "selectedDeck": deck["id"],
                    **_variant_field(seat),
                }
                for seat, deck in zip(spec["seats"], decks, strict=True)
            ],
            "gameDurationSeconds": duration_seconds,
            "captureMode": "decision-trace"
            if any(frame.get("selectedAction") for frame in frames)
            else "session-summary",
            "spectatorCapture": spec.get("spectatorCapture", "player-observations"),
            "outcome": {
                "winner": None if capture_status or _engine_error(final_view) else _winner(final_view)
            },
            "agents": [
                str(seat["agentId"]) for seat in spec["seats"] if seat.get("kind") != "human"
            ],
            "agentVersions": list(
                {
                    runner_key({**seat, "runnerCopy": None}): {
                        "agentId": seat["agentId"],
                        "name": seat["name"],
                        "revision": seat.get("policyRevision"),
                        **_variant_field(seat),
                    }
                    for seat in spec["seats"]
                    if seat.get("kind") != "human"
                }.values()
            ),
        },
        "frames": frames,
    }
    saved_copies = 0
    replay["metadata"]["matchSummary"] = replay_match_summary(replay)
    agent_ids = list(
        dict.fromkeys(str(seat["agentId"]) for seat in spec["seats"] if seat.get("kind") != "human")
    )
    replay_roots = [root / ".deepdeck" / "agents" / agent_id for agent_id in agent_ids]
    if not replay_roots:
        replay["metadata"]["source"] = "local-human-table"
        replay_roots = [root / ".deepdeck" / "local-tables"]
    for replay_root in replay_roots:
        replay_path = replay_root / "replays" / f"{replay_id}.json"
        try:
            write_replay(root, replay_path, replay)
            saved_copies += 1
        except ReplayStorageError as error:
            spec["replayStorageError"] = str(error)
            print(f"DEEPDECK_REPLAY_STORAGE_ERROR {error}", flush=True)
    spec["replaySaved"] = saved_copies > 0
    # A recording is independent from a completed match. Publish its handle
    # before any later Engine/statistics error can skip batch progress.
    print(
        "DEEPDECK_RECORDING_STATUS "
        + json.dumps(
            {
                "schemaVersion": "deepdeck-recording-status/v1",
                "batchId": batch_id,
                "gameIndex": game_index,
                "saved": saved_copies > 0,
                "replayId": replay_id if saved_copies else None,
                "gameStatus": replay["metadata"]["gameStatus"],
            }
        ),
        flush=True,
    )
    return replay_id


async def _one_game(
    client: httpx.AsyncClient,
    root: Path,
    batch_id: str,
    game_index: int,
    spec: dict[str, Any],
    runners: dict[str, AgentRunner],
    randomizer: random.Random,
    recorder: DecisionRecorder | None = None,
    *,
    decks: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """`decks`: the decks drawn for this game, one per seat (drawn here when omitted)."""
    if recorder is not None:
        recorder.reset()
    frames = recorder.frames if recorder is not None else []
    started_at = time.monotonic()
    position = spec.get("position")
    decks = decks if decks is not None else _selected_decks(spec, randomizer)
    if position is None:
        # Also repairs tables frozen before decks were checked, so a paused
        # competition can resume. The saved deck is left as it is.
        decks = _legal_decks(root, decks, spec["format"])
    # Warm card art (main + sideboard) off the event loop; never blocks or fails a table.
    if any(seat.get("kind") == "human" for seat in spec["seats"]):
        card_images.prefetch_in_background(root, decks)
    metrics = ProfileCollector(tracking_targets(root, spec["seats"], decks))
    round_log = RoundLog()
    refused_actions = RefusedActions()
    if recorder:
        recorder.metrics = metrics
    starting_player = _starting_player(spec, game_index, randomizer)
    spec = {**spec, "resolvedStartingSeat": starting_player + 1}
    starting_life = 40 if spec["format"] == "commander" else 20
    players = []
    controllers: dict[str, str] = {}
    analytics_decks: dict[str, str] = {}
    analytics_pilots: dict[str, str] = {}
    human_ids = []
    player_ids = local_player_ids(seat.get("kind", "agent") for seat in spec["seats"])
    for index, (seat, deck) in enumerate(zip(spec["seats"], decks, strict=True), start=1):
        player_id = player_ids[index - 1]
        players.append(
            {
                "id": player_id,
                # A competition entrant plays under its character's name at the table.
                "name": str(seat.get("displayName") or seat["name"]),
                "startingLife": starting_life,
                "cards": deck["cards"],
            }
        )
        if seat.get("kind") == "human":
            human_ids.append(player_id)
        else:
            controllers[player_id] = runners[runner_key(seat)].controller_id
        analytics_decks[player_id] = str(deck["id"])
        analytics_pilots[player_id] = str(seat["agentId"])
    payload = {
        "setup": {
            "openingHandSize": 7,
            "startingPlayer": starting_player,
            "players": players,
        },
        "seed": game_seed(spec, game_index),
        "gameMode": engine_mode(spec["format"]),
        "maxTurns": int(spec.get("maxTurns", 200)),
        "humanPlayerIds": human_ids,
        # A person is told which cards can be used, and opens one to learn how.
        "playableCardPlayerIds": human_ids,
        "aiControllerByPlayerId": controllers,
        "analyticsDeckSessionByPlayerId": analytics_decks,
        "analyticsPilotByPlayerId": analytics_pilots,
        "analyticsContextId": "learner-local",
        "recordAnalytics": False,
        "mulliganEnabled": True,
        "freeMulligans": 1 if spec["format"] == "commander" else 0,
    }
    if position is not None:
        # A set position (`game_positions`): a free-form single game, no shuffle or mulligan.
        payload.update(gameMode="free", bestOf=1, position=position, mulliganEnabled=False)
        payload.pop("freeMulligans")
    idle_seconds = spec.get("humanDecisionTimeoutSeconds")
    if human_ids and idle_seconds is not None:
        payload["humanDecisionTimeoutMs"] = int(idle_seconds) * 1000
    waiting: dict[str, Any] = {}
    if human_ids:
        # The Engine drops the whole game when the AIs keep a person waiting longer than this
        # (30 s unless asked): a thinking agent needs more over several decisions.
        payload["waitTimeoutMs"] = PERSON_WAIT_MS
        waiting["timeout"] = PERSON_WAIT_MS / 1000 + 10
    PREPARATION.expect(len(controllers))
    response = await client.post("/game/sessions", json=payload, **waiting)
    if response.is_error:
        try:
            detail = response.json().get("error", response.text)
        except ValueError:
            detail = response.text
        raise ValueError(f"The Engine could not start this table: {str(detail)[:2000]}")
    response.raise_for_status()
    view = response.json()
    if not isinstance(view, dict) or not view.get("sessionId"):
        raise RuntimeError("The Engine returned an invalid game session.")
    session_id = str(view["sessionId"])
    spectator_frames: list[dict[str, Any]] = []
    spectator_cursor = 0
    spectator_event_cursor = 0
    spectator_round: int | None = None
    spectator_supported = True

    async def collect_spectator() -> None:
        nonlocal spectator_cursor, spectator_supported, spectator_event_cursor, spectator_round
        if not spectator_supported:
            return
        try:
            for _ in range(4):
                observed = await client.get(
                    f"/game/sessions/{session_id}/spectator/{spectator_cursor}", timeout=0.5
                )
                if observed.status_code in {403, 404}:
                    spectator_supported = False
                    return
                observed.raise_for_status()
                packet = observed.json()
                if not isinstance(packet, dict) or not isinstance(packet.get("frames", []), list):
                    return
                if packet.get("truncated"):
                    spec["spectatorCaptureGap"] = True
                for item in packet.get("frames", []):
                    if not isinstance(item, dict):
                        continue
                    sequence = item.get("sequence", 0)
                    if (
                        not isinstance(sequence, int)
                        or sequence <= spectator_cursor
                        or not isinstance(item.get("state"), dict)
                    ):
                        continue
                    _hide_libraries(item["state"])
                    frame = compact_view(item)
                    round_number = (item.get("matchState") or {}).get("gameNumber")
                    if round_number != spectator_round:
                        spectator_event_cursor = 0
                        spectator_round = round_number
                    frame["state"]["events"] = _spectator_event_summaries(
                        item["state"], spectator_event_cursor
                    )
                    spectator_event_cursor = max(
                        (event.get("sequence", 0) for event in frame["state"]["events"]),
                        default=spectator_event_cursor,
                    )
                    frame.update(
                        spectatorSequence=sequence,
                        selectedAction=deepcopy(item.get("selectedAction")),
                    )
                    spectator_frames.append(frame)
                    spectator_cursor = sequence
                if not packet.get("hasMore"):
                    break
        except (httpx.HTTPError, ValueError, TypeError):
            # Observation must not change policy input, results, or match progress.
            return

    def recorded_frames() -> list[dict[str, Any]]:
        if not spectator_frames:
            return frames
        spec["spectatorCapture"] = "partial" if spec.get("spectatorCaptureGap") else "all-hands"
        decisions: dict[str, list[dict[str, Any]]] = {}
        for frame in frames:
            if isinstance(frame.get("agentDecision"), dict):
                decisions.setdefault(str((frame.get("decision") or {}).get("id")), []).append(frame)
        result = deepcopy(spectator_frames)
        for frame in result:
            candidates = decisions.get(str((frame.get("decision") or {}).get("id")), [])
            if candidates:
                audit = candidates.pop(0)
                for key in ("agentDecision", "strategy", "fallbackReason", "agentResponse"):
                    if key in audit:
                        frame[key] = deepcopy(audit[key])
        # Keep the final match result/sideboard phase even if completion followed
        # the last decision before the observer read the new match state.
        # An interrupted table may hold a stale player view (older revision
        # than the spectator feed): appending it would rewind the replay to
        # an earlier turn and read as a second game.
        newest_revision = result[-1].get("revision") if result else None
        if (
            type(view.get("revision")) is int
            and type(newest_revision) is int
            and view["revision"] < newest_revision
        ):
            return result
        final = compact_view(view)
        final["state"]["events"] = _spectator_event_summaries(
            view.get("state") or {}, spectator_event_cursor
        )
        _hide_libraries(final["state"])
        final["spectatorSequence"] = spectator_cursor + 1
        result.append(final)
        return result

    # The session marker first: the Learner opens the table as soon as it reads it, and the
    # analytics flag below may wait for a lock and a disk flush.
    print(
        "DEEPDECK_PLAYTEST_SESSION "
        + json.dumps(
            {
                "sessionId": session_id,
                "gameStartedAt": datetime.now(timezone.utc).isoformat(),
                "engineUrl": str(client.base_url).rstrip("/"),
                "deckVersionIds": [deck["id"] for deck in decks],
                "deckNames": [deck["name"] for deck in decks],
                "participantNames": [seat["name"] for seat in spec["seats"]],
                "participantCountries": [
                    (seat.get("persona") or {}).get("country") for seat in spec["seats"]
                ],
                "playerIds": player_ids,
                "sessionStatus": "playing",
                "liveScore": None,
                "humanPlayerIds": human_ids,
                "currentMatchIndex": game_index,
                "matchup": f"Position · {spec['positionSummary']['name']}"
                if position is not None
                # A player at the table must guess what the others brought: people, never decks.
                else " vs ".join(seat_title(seat) for seat in spec["seats"])
                if human_ids
                else f"{len(decks)} players · "
                + " vs ".join(dict.fromkeys(deck["name"] for deck in decks)),
            }
        ),
        flush=True,
    )
    note_engine_analytics(root, view.get("analyticsRecording") is False)
    last_revision: int | None = None
    live_score: dict[str, Any] | None = None
    interrupted = False
    stop_path = root / ".deepdeck" / "batches" / batch_id / "stop.request"
    timeout_seconds = spec.get("gameTimeoutSeconds", 600)
    deadline = (
        None
        if timeout_seconds is None
        else asyncio.get_running_loop().time() + float(timeout_seconds)
    )
    try:
        while True:
            await collect_spectator()
            metrics.observe(view)
            round_log.observe(view)
            refused_actions.observe(view)
            if _terminal(view) or ((view.get("state") or {}).get("turnNumber") or 0) > 1:
                PREPARATION.over()
            score = _live_score(view)
            if score is not None and score != live_score:
                # Merged into the job's details: a competition page shows the running set.
                live_score = score
                print("DEEPDECK_PLAYTEST_SESSION " + json.dumps({"liveScore": score}), flush=True)
            revision = int(view.get("revision", 0) or 0)
            if revision != last_revision and (
                recorder is None or view.get("decision") or _terminal(view) or not frames
            ):
                frames.append(compact_view(view))
                last_revision = revision
            if _terminal(view):
                break
            if stop_path.is_file():
                interrupted = True
                break
            if deadline is not None and asyncio.get_running_loop().time() >= deadline:
                raise TimeoutError("The local table reached its configured match safety limit.")
            await asyncio.sleep(_observation_interval(view, human_ids))
            response = await client.get(f"/game/sessions/{session_id}")
            response.raise_for_status()
            view = response.json()
        replay_id = _save_replay(
            root,
            batch_id,
            game_index,
            spec,
            decks,
            recorded_frames(),
            view,
            time.monotonic() - started_at,
            capture_status="interrupted" if interrupted else None,
            decision_audit=recorder.summary() if recorder else None,
            refused_actions=refused_actions,
        )
        available_replay_id = replay_id if spec.get("replaySaved", True) else None
        if interrupted:
            # No result rows: a closed table is not a draw, loss or completed
            # match, even if one round of its best-of-three had already ended.
            return {
                "sessionId": session_id,
                "replayId": available_replay_id,
                "winner": None,
                "decks": [deck["id"] for deck in decks],
                "status": "stopped",
            }
        if engine_error := _engine_error(view):
            recording = (
                f"replay saved as {available_replay_id}"
                if available_replay_id
                else "replay could not be saved"
            )
            raise RuntimeError(f"Engine match failed; {recording}: {engine_error}")
        winner = _winner(view)
        rounds = round_log.finish(view)
        profiles = metrics.finish(time.monotonic() - started_at, recorded_frames())
        result_rows: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for index, (seat, deck) in enumerate(zip(spec["seats"], decks, strict=True), start=1):
            player_id = player_ids[index - 1]
            result_rows.append(
                (
                    seat,
                    {
                        "schemaVersion": "deepdeck-local-result/v1",
                        "createdAt": datetime.now(timezone.utc).isoformat(),
                        "batchId": batch_id,
                        "replayId": available_replay_id,
                        "gameIndex": game_index,
                        "format": spec["format"],
                        "agentId": seat["agentId"],
                        **_variant_field(seat),
                        "playerId": player_id,
                        "advancedProfile": profiles.get(player_id),
                        "agentRevision": seat.get("policyRevision"),
                        "decisionAudit": recorder.summary()
                        if recorder
                        else summarize_decisions(frames),
                        "actorKind": "player" if seat.get("kind") == "human" else "agent",
                        "actorName": seat["name"],
                        "deckVersionId": deck["id"],
                        "opponents": [
                            other["agentId"] for other in spec["seats"] if other is not seat
                        ],
                        "result": (
                            "win" if winner == player_id else "draw" if winner is None else "loss"
                        ),
                        "winnerPlayerId": winner,
                        "turnNumber": (view.get("state") or {}).get("turnNumber"),
                        "rounds": rounds,
                    },
                )
            )
        if position is None:  # A set position is a study, not a match for the statistics.
            _append_results(root, result_rows)
        return {
            "sessionId": session_id,
            "replayId": available_replay_id,
            "replayStorageError": spec.get("replayStorageError"),
            "winner": winner,
            "decks": [deck["id"] for deck in decks],
            "agents": [seat["agentId"] for seat in spec["seats"]],
            "seed": game_seed(spec, game_index),
            "winsByPlayerId": (view.get("matchState") or {}).get("winsByPlayerId"),
            "rounds": rounds,
            "refusedActionCount": refused_actions.report()["refusedActionCount"],
        }
    except (TimeoutError, httpx.HTTPError, asyncio.CancelledError) as error:
        interrupted = True
        _save_replay(
            root,
            batch_id,
            game_index,
            spec,
            decks,
            recorded_frames(),
            view,
            time.monotonic() - started_at,
            capture_status="timeout"
            if isinstance(error, TimeoutError)
            else "interrupted"
            if isinstance(error, asyncio.CancelledError)
            else "error",
            capture_error=str(error) or "The local table was interrupted.",
            decision_audit=recorder.summary() if recorder else None,
            refused_actions=refused_actions,
        )
        raise
    finally:
        if not spec.get("interactive") or interrupted:
            with contextlib.suppress(httpx.HTTPError):
                await client.delete(f"/game/sessions/{session_id}")


async def run(arguments: argparse.Namespace) -> None:
    root = arguments.root.resolve()
    spec = _read_object(arguments.spec.resolve(), label="batch specification")
    seats = spec.get("seats")
    if not isinstance(seats, list) or not 2 <= len(seats) <= 4:
        raise ValueError("A local AI batch requires between two and four seats.")
    batch_id = str(spec.get("id") or arguments.spec.parent.name)
    recorder = DecisionRecorder()
    runners: dict[str, Any] = {}
    serve_tasks: list[asyncio.Task[Any]] = []
    requested_rhythm = str(spec.get("aiSpeed", "1ms"))
    local_interval_ms = {"1ms": 1, "10ms": 10, "100ms": 100}.get(requested_rhythm, 0)
    transport_speed = PlaySpeed.MS_100 if local_interval_ms else PlaySpeed(requested_rhythm)

    # Each Playbook runner's pilot and the playbook folders it has loaded: a later game whose
    # random deck brings a new playbook reloads them between games.
    pilots: dict[str, tuple[Any, Path, frozenset[str]]] = {}

    async def connect_selected(match_spec: dict[str, Any]) -> None:
        missing = []
        number_copies(match_spec["seats"])
        for seat in match_spec["seats"]:
            if seat.get("kind") == "human":
                continue
            folders = seat.get("playbookFolders") if seat.get("playbook") else None
            key = runner_key(seat)
            if key in runners:
                pilot = pilots.get(key)
                if folders and pilot is not None and frozenset(folders) != pilot[2]:
                    attach_playbook(pilot[0], {}, pilot[1], [Path(str(f)) for f in folders])
                    pilots[key] = (pilot[0], pilot[1], frozenset(folders))
                continue
            variant = seat_variant(seat)
            policy_path = Path(str(seat["policyPath"]))
            directory = policy_path if policy_path.is_dir() else policy_path.parent

            def keep(agent: Any, key: str = key, directory: Path = directory,
                     folders: frozenset[str] = frozenset(folders or [])) -> None:
                pilots[key] = (agent, directory, folders)

            runner = _runner(
                policy_path,
                arguments.engine_url,
                recorder,
                namespace=f"{batch_id}.{variant}{'.seat' + str(seat['runnerCopy']) if seat.get('runnerCopy') else ''}"
                if variant else batch_id,
                # Playbook v5 may think for 20 seconds, v3.2 and v4 for a turn's time when they are given one:
                # the Engine waits 30 at this rhythm.
                speed=PlaySpeed.SECONDS_10 if _tree_variant(variant) or variant in ("playbook-v3.2", "playbook-v4")
                and os.environ.get("DEEPDECK_NET_VALUE_TURN_MS") else transport_speed,
                decision_interval_ms=local_interval_ms,
                table_hold_ms=HUMAN_TABLE_HOLD_MS
                if any(item.get("kind") == "human" for item in match_spec["seats"])
                else 0,
                # No folder ready: the variant falls back to the plain pilot.
                shared_playbooks=[Path(str(f)) for f in folders] if folders else None,
                cast_equity=variant in ("playbook-v2", "playbook-v3", "playbook-v3.1", "playbook-v3.2",
                                         "playbook-v4") or bool(_tree_variant(variant)),
                net_planner=_net_planner(variant) or False,
                on_agent=keep if variant else None,
                extra_formats=("free",) if match_spec.get("position") is not None else (),
            )
            runners[key] = runner
            serve_tasks.append(asyncio.create_task(runner.serve()))
            missing.append(runner.wait_until_connected(timeout=30))
        await asyncio.gather(*missing)
        match_spec["agentTiming"] = [
            {
                "agentId": agent_id,
                "controllerId": runner.controller_id,
                "requestedSpeed": requested_rhythm,
                "localDecisionIntervalMs": local_interval_ms,
                "transportSpeed": runner.speed.value if runner.speed else transport_speed.value,
                "decisionTimeoutMs": registration.decision_timeout_ms,
                "startingAnalysisTimeoutMs": registration.starting_analysis_timeout_ms,
            }
            for agent_id in dict.fromkeys(
                runner_key(seat) for seat in match_spec["seats"] if seat.get("kind") != "human"
            )
            if (runner := runners[agent_id]) is not None
            and (registration := getattr(getattr(runner, "client", None), "registration", None))
            is not None
        ]

    try:
        playbooks: dict[str, dict[str, Any]] = {}
        library: list[Any] | None = None
        randomizer = random.Random(int(spec["seed"]))
        completed: list[dict[str, Any]] = []
        interrupted_game: dict[str, Any] | None = None
        stop_path = arguments.spec.parent / "stop.request"
        # A paused competition: the game being played is the last one of this process.
        last_game_path = arguments.spec.parent / "last-game.request"
        async with httpx.AsyncClient(
            base_url=arguments.engine_url.rstrip("/"), timeout=45
        ) as client:
            for game_index in range(1, int(spec["games"]) + 1):
                if stop_path.is_file():
                    break
                if completed and spec.get("series") and (last_game_path.is_file() or _memory_is_high()):
                    break
                if spec.get("selectionVersion") == "per-match/v1":
                    # Selection and shuffling for one match can be reproduced
                    # from the seed recorded in that match's replay.
                    randomizer = random.Random(game_seed(spec, game_index))
                match_spec = _selected_match_spec(spec, randomizer)
                # Draw the decks first (the same draw the game made before), then prepare only
                # their playbooks: random vs random prepares two, never the whole pool.
                drawn: dict[str, Any] = {}
                if any(seat.get("playbook") and seat.get("kind") != "human"
                       for seat in match_spec["seats"]):
                    drawn["decks"] = _selected_decks(match_spec, randomizer)
                    await asyncio.to_thread(
                        prepare_playbooks, root, match_spec, drawn["decks"], cache=playbooks
                    )
                await connect_selected(match_spec)
                if drawn and match_spec.get("position") is None:
                    if library is None and any("-discover-" in str(seat.get("playbook")) for seat in match_spec["seats"]):
                        library = await asyncio.to_thread(_deck_library, root, str(match_spec["format"]),
                                                          arguments.engine_url)
                    ids = local_player_ids(seat.get("kind", "agent") for seat in match_spec["seats"])
                    lists = {p: deck["cards"] for p, deck in zip(ids, drawn["decks"], strict=True)}
                    for pilot, _, _ in pilots.values():
                        if callable(face := getattr(pilot, "face", None)):
                            face(lists, library or [], again=bool(completed and spec.get("series")))
                result = await _one_game(
                    client, root, batch_id, game_index, match_spec, runners, randomizer, recorder,
                    **drawn,
                )
                if result.get("status") == "stopped":
                    interrupted_game = result
                else:
                    completed.append(result)
                print(
                    "DEEPDECK_BATCH_PROGRESS "
                    + json.dumps(
                        {
                            "batchId": batch_id,
                            "completed": len(completed),
                            "total": int(spec["games"]),
                            **result,
                        }
                    ),
                    flush=True,
                )
                if interrupted_game or series_over(spec, completed):
                    break
        summary = {
            "schemaVersion": "deepdeck-local-batch/v1",
            "id": batch_id,
            "completed": len(completed),
            "total": int(spec["games"]),
            "games": completed,
            # A stop that arrives after the last game ended does not undo it.
            "status": "completed"
            if len(completed) == int(spec["games"])
            else "stopped"
            if stop_path.is_file()
            else "completed",
            "interruptedGame": interrupted_game,
            "finishedAt": datetime.now(timezone.utc).isoformat(),
        }
        _write_json(arguments.spec.parent / "summary.json", summary)
    finally:
        for task in serve_tasks:
            task.cancel()
        await asyncio.gather(*serve_tasks, return_exceptions=True)


def main() -> None:
    asyncio.run(run(parser().parse_args()))


if __name__ == "__main__":
    main()

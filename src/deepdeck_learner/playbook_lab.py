"""The playbook lab: run each step of the playbook agent by hand and time it.

Three steps, each through the real code, each timed with `time.perf_counter` on this server:

1. `compile_lab`: my deck and the possible opponent decks are compiled by the Engine (card rules),
   then `PlaybookCompiler` writes the generic playbook and one per opponent into
   `.deepdeck/playbook-lab/<my deck>/` (a playbook whose key did not change is kept), and
   `PlaybookLibrary.load` reads them back as the agent does.
2. `infer`: the cards the opponent revealed, one at a time, through `PlaybookState` (its
   `DeckPosterior` and `view()`): families, probabilities, and the generic/matchup blend.
3. `capture_game` then `decide`: the Engine is the only source of legal actions, so the lab plays
   a short real game (my playbook agent against the reference agent) and keeps every decision the
   Engine sent my seat, with its observation. `decide` replays one of them through a fresh
   `ForgeReferenceAgent` with the lab's playbooks and returns every legal action's score,
   contribution by contribution (`ActionScore.contributions`; the rest of the total is the graph's
   hash tie-break, at most 0.001).

Lab sessions live in memory (a few at a time); the compiled playbooks stay on disk.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import secrets
import shutil
import threading
import time
from collections import Counter, OrderedDict
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from deepdeck_agent import Decision, DecisionResponse, Game

from deepdeck_examples.forge_reference import ForgeReferenceAgent
from deepdeck_examples.playbook.inference import (
    FAMILY_SIMILARITY,
    OUTSIDE_LIST,
    deck_counts,
    list_similarity,
)
from deepdeck_examples.playbook.runtime import (
    LEVERS,
    OUTSIDE_MAX,
    SWITCH,
    PlaybookLibrary,
    PlaybookState,
)
from deepdeck_examples.playbook.sources import PlaybookCompiler, playbook_path
from deepdeck_examples.session_errors import session_failure
from deepdeck_examples.strategic_graph import STRATEGY_NODES

from . import deck_legality
from .deck_playbooks import deck_playbook_directory
from .formats import engine_mode
from .jobs import JobManager, JobValidationError, is_loopback_url
from .matchup_analysis import _compiled_deck

MAX_OPPONENTS = 8
MAX_SESSIONS = 4
MAX_REVEALED = 60
CAPTURE_DECISIONS = 60
"""Decisions of my seat kept by a capture game before it stops."""
CAPTURE_TURNS = 8
CAPTURE_SECONDS = 120.0
ME, OPPONENT = "lab-me", "lab-opponent"

NODE_LABELS = {
    "card_value": "Qualité des cartes",
    "mana_efficiency": "Efficacité du mana",
    "board_development": "Développement du board",
    "interaction": "Interaction",
    "combat_pressure": "Pression en combat",
    "combat_survival": "Survie en combat",
    "card_advantage": "Avantage de cartes",
    "card_selection": "Sélection de cartes",
    "clock_pressure": "Avancer notre horloge",
    "clock_disruption": "Freiner leur horloge",
    "combo_progress": "Assembler notre plan",
    "combo_disruption": "Retirer leurs pièces de combo",
    "protect_advantage": "Protéger un avantage",
    "timing_patience": "Timing et patience",
    "resource_preservation": "Préserver les ressources",
    "mulligan_plan": "Main de départ fonctionnelle",
}
NODE_IDS = {node.id for node in STRATEGY_NODES}


def _ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 3)


# -- step 1: compile ---------------------------------------------------------------------------------


def _lines(book: Mapping[str, Any], seat: str) -> list[dict[str, Any]]:
    return [{"id": line.get("id"), "label": line.get("label"), "score": line.get("score"),
             "p": line.get("p"), "exposure": line.get("exposure"),
             "groups": [{"cards": list(g.get("cards") or []), "phase": g.get("phase"), "role": g.get("role")}
                        for g in line.get("groups") or []]}
            for line in (book.get("sequencing") or {}).get(seat) or []]


def summarize_playbook(book: Mapping[str, Any]) -> dict[str, Any]:
    """What a playbook holds, in the order the agent reads it."""
    cards = book.get("cards") or {}
    mulligan = book.get("mulligan") or {}
    return {
        "opponent": None if not book.get("opponent") else
        {"id": book["opponent"].get("id"), "name": book["opponent"].get("name")},
        "lines": {seat: _lines(book, seat) for seat in ("play", "draw")},
        "roles": {"mine": (book.get("roles") or {}).get("mine") or {},
                  "theirs": (book.get("roles") or {}).get("theirs") or {}},
        "cardValues": sorted(({"name": name, "lineValue": row.get("lineValue", 0.0), "cutValue": row.get("cutValue", 0.0),
                               "lines": row.get("lines") or []} for name, row in cards.items()
                              if row.get("lineValue") or row.get("cutValue")),
                             key=lambda row: -(row["lineValue"] + row["cutValue"])),
        "targets": sorted(({"name": name, "threat": row.get("threat", 0.0), "lineTurn": row.get("lineTurn")}
                           for name, row in (book.get("targets") or {}).items()), key=lambda row: -row["threat"]),
        "cuts": {source: sorted(target for target, entry in row.items() if entry.get("ok", True))
                 for source, row in (book.get("cuts") or {}).items()},
        "weights": book.get("weights") or {},
        "handModel": {seat: {"lines": len((table or {}).get("lines") or []), "cards": len((table or {}).get("copies") or {})}
                      for seat, table in mulligan.items() if seat in {"play", "draw"}},
        "mulliganBaseline": {seat: {"value": (table or {}).get("baseline"), "cut": (table or {}).get("cutBaseline")}
                             for seat, table in mulligan.items() if seat in {"play", "draw"}},
        "verdict": book.get("verdict") or {},
        "stats": [s.get("id") for s in book.get("stats") or [] if isinstance(s, Mapping)],
    }


@dataclass
class LabSession:
    id: str
    deck_id: str
    deck_name: str
    game_format: str
    folder: Path
    library: PlaybookLibrary
    names: dict[str, str]
    pools: dict[str, dict[str, int]]
    """Opponent deck id -> main-deck copies (the lists the posterior knows)."""
    game_cards: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    """Engine-ready decks (my deck and each opponent), loaded at the first capture game."""
    capture: dict[str, Any] | None = None


class PlaybookLab:
    def __init__(self, manager: JobManager) -> None:
        self.manager = manager
        self.sessions: OrderedDict[str, LabSession] = OrderedDict()
        self._lock = threading.Lock()

    def session(self, lab_id: str) -> LabSession:
        with self._lock:
            found = self.sessions.get(lab_id)
        if found is None:
            raise KeyError("This lab session has expired: compile the playbook again (step 1).")
        return found

    def compile(self, payload: Mapping[str, Any], engine_url: str) -> dict[str, Any]:
        deck_id = str(payload.get("deck") or "").strip()
        if not deck_id:
            raise JobValidationError("Choose your deck.")
        deck_playbook_directory(self.manager.root, deck_id)  # Rejects an invalid id.
        raw = payload.get("opponents") or []
        if not isinstance(raw, list) or not all(isinstance(o, str) for o in raw):
            raise JobValidationError("opponents must be a list of deck version ids.")
        opponents = [o for o in dict.fromkeys(o.strip() for o in raw) if o and o != deck_id]
        if len(opponents) > MAX_OPPONENTS:
            raise JobValidationError(f"Choose at most {MAX_OPPONENTS} possible opponent decks.")
        if not is_loopback_url(engine_url):
            raise JobValidationError("The lab requires a loopback Engine URL.")
        game_format = str(payload.get("format") or "legacy").casefold()
        if game_format == "commander":
            opponents = []  # Four seats: the generic playbook alone (see playbook.runtime).
        timings: list[dict[str, Any]] = []
        decks: dict[str, list[dict[str, Any]]] = {}
        names: dict[str, str] = {}
        for index, version in enumerate([deck_id, *opponents]):
            started = time.perf_counter()
            names[version], decks[version] = _compiled_deck(self.manager, version, game_format, engine_url)
            timings.append({"step": "engineRules", "deck": names[version], "mine": index == 0, "ms": _ms(started)})
        folder = self.manager.root / ".deepdeck" / "playbook-lab" / deck_id
        folder.mkdir(parents=True, exist_ok=True)
        shared = playbook_path(deck_playbook_directory(self.manager.root, deck_id), deck_id, None)
        generic = playbook_path(folder, deck_id, None)
        if shared.is_file() and not generic.is_file():
            # The deck's shared generic playbook, kept when its key is still the current one.
            shutil.copyfile(shared, generic)
        compiler = PlaybookCompiler(decks, names=names)
        for opponent in [None, *opponents]:
            path = playbook_path(folder, deck_id, opponent)
            before = path.stat().st_mtime_ns if path.is_file() else None
            started = time.perf_counter()
            compiler.compile(deck_id, opponent, path)
            timings.append({"step": "compile", "opponent": names.get(opponent or "") if opponent else None,
                            "reused": before is not None and path.stat().st_mtime_ns == before, "ms": _ms(started)})
        started = time.perf_counter()
        books = [json.loads(playbook_path(folder, deck_id, o).read_text("utf-8")) for o in [None, *opponents]]
        library = PlaybookLibrary.from_playbooks(books, directory=folder, levers=sorted(LEVERS))
        timings.append({"step": "load", "ms": _ms(started)})
        pools = {o: deck_counts(decks[o]) for o in opponents}
        lab = LabSession(secrets.token_hex(6), deck_id, names[deck_id], game_format, folder, library, names, pools)
        with self._lock:
            self.sessions[lab.id] = lab
            while len(self.sessions) > MAX_SESSIONS:
                self.sessions.popitem(last=False)
        entry = library.decks.get(deck_id)
        return {
            "labId": lab.id,
            "deck": {"id": deck_id, "name": names[deck_id], "main": deck_counts(decks[deck_id])},
            "format": game_format,
            "opponents": [{"id": o, "name": names[o], "main": pools[o]} for o in opponents],
            "timings": timings,
            "totalMs": round(sum(t["ms"] for t in timings), 3),
            "generic": summarize_playbook(entry.generic) if entry and entry.generic else None,
            "matchups": [summarize_playbook(entry.opponents[o]) for o in opponents if entry and o in entry.opponents],
            "constants": {"switch": SWITCH, "familySimilarity": FAMILY_SIMILARITY, "outsideList": OUTSIDE_LIST,
                          "outsideMax": OUTSIDE_MAX},
        }

    # -- step 2: infer ---------------------------------------------------------------------------------

    def _state(self, lab: LabSession) -> PlaybookState:
        entry = lab.library.decks.get(lab.deck_id)
        if entry is None:
            raise JobValidationError("The lab has no playbook for this deck.")
        return PlaybookState(entry, frozenset(LEVERS))

    def infer(self, lab_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        lab = self.session(lab_id)
        revealed = payload.get("revealed") or []
        if not isinstance(revealed, list) or not all(isinstance(n, str) and n.strip() for n in revealed):
            raise JobValidationError("revealed must be a list of card names.")
        if len(revealed) > MAX_REVEALED:
            raise JobValidationError(f"Reveal at most {MAX_REVEALED} cards.")
        started = time.perf_counter()
        state = self._state(lab)
        setup_ms = _ms(started)
        posterior = state.posterior
        ids = sorted(posterior.pool)
        similarity = [{"a": a, "b": b, "jaccard": round(list_similarity(posterior.pool[a], posterior.pool[b]), 4)}
                      for i, a in enumerate(ids) for b in ids[i + 1:]]
        families: dict[str, list[str]] = {}
        for deck_id, family in posterior.families.items():
            families.setdefault(family, []).append(deck_id)
        steps = [self._step(state, None, 0.0)]
        counts: Counter[str] = Counter()
        for name in revealed:
            counts[name.strip()] += 1
            started = time.perf_counter()
            posterior.observe(counts)
            view = state.view()
            probabilities = posterior.probabilities()
            elapsed = _ms(started)
            steps.append(self._step(state, name.strip(), elapsed, view=view, probabilities=probabilities))
        return {"setupMs": setup_ms, "decks": [{"id": d, "name": lab.names.get(d, d)} for d in ids],
                "families": [{"id": f, "decks": sorted(m)} for f, m in sorted(families.items())],
                "similarity": similarity, "steps": steps}

    @staticmethod
    def _step(state: PlaybookState, card: str | None, elapsed: float, *, view: Any = None,
              probabilities: Mapping[str, float] | None = None) -> dict[str, Any]:
        posterior = state.posterior
        view = view if view is not None else state.view()
        probabilities = probabilities if probabilities is not None else posterior.probabilities()
        held = {deck_id: (counts.get(card, 0) if card else None) for deck_id, counts in posterior.pool.items()}
        top = posterior.top_family() if posterior.revealed else None
        outside = posterior.outside_share(top[0]) if top else 0.0
        mode = "generic" if not view.mix else "matchup" if view.confidence >= 1.0 else "blend"
        return {
            "card": card, "ms": elapsed,
            "outsideAllLists": bool(card) and all(not n for n in held.values()),
            "copiesInList": held if card else None,
            "logLikelihood": {d: round(posterior.log_likelihood(d), 4) for d in posterior.pool} if card else None,
            "probabilities": {d: round(p, 4) for d, p in probabilities.items()},
            "families": {f: round(p, 4) for f, p in posterior.family_probabilities().items()},
            "topFamily": top[0] if top else None,
            "topProbability": round(top[1], 4) if top else 0.0,
            "outsideShare": round(outside, 4),
            "view": {"mode": mode, "confidence": round(view.confidence, 4), "top": view.top,
                     "mix": [{"deck": (book.get("opponent") or {}).get("id"), "weight": round(w, 4)} for book, w in view.mix]},
        }

    # -- step 3: capture a real game, then decide ------------------------------------------------------

    def _game_decks(self, lab: LabSession, opponent: str, engine_url: str) -> list[list[dict[str, Any]]]:
        for version in (lab.deck_id, opponent):
            if version not in lab.game_cards:
                _, cards = self.manager._cached_playtest_deck(version, lab.game_format)
                cards = self.manager._refresh_playtest_deck_rules(engine_url, version, cards)
                lab.game_cards[version], _ = deck_legality.enforce(self.manager.root, cards, lab.game_format)
        return [lab.game_cards[lab.deck_id], lab.game_cards[opponent]]

    async def capture_game(self, lab_id: str, payload: Mapping[str, Any], engine_url: str) -> dict[str, Any]:
        lab = self.session(lab_id)
        opponent = str(payload.get("opponent") or "").strip()
        if opponent not in lab.pools:
            raise JobValidationError("Choose the opponent among the possible opponent decks.")
        try:
            seed = int(payload.get("seed", 1))
        except (TypeError, ValueError) as error:
            raise JobValidationError("The seed must be a whole number.") from error
        if not is_loopback_url(engine_url):
            raise JobValidationError("The lab requires a loopback Engine URL.")
        on_the_play = bool(payload.get("onThePlay", True))
        started = time.perf_counter()
        decks = await asyncio.to_thread(self._game_decks, lab, opponent, engine_url)
        decks_ms = _ms(started)
        started = time.perf_counter()
        captured = await play_capture_game(engine_url, lab, decks, seed=seed, on_the_play=on_the_play)
        lab.capture = {"opponent": opponent, "seed": seed, "onThePlay": on_the_play, **captured}
        return {"opponent": {"id": opponent, "name": lab.names.get(opponent, opponent)}, "seed": seed,
                "onThePlay": on_the_play, "decksMs": decks_ms, "gameMs": _ms(started),
                "stopReason": captured["stopReason"],
                "decisions": [decision_summary(i, item) for i, item in enumerate(captured["decisions"])]}

    async def decide(self, lab_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        lab = self.session(lab_id)
        if not lab.capture or not lab.capture.get("decisions"):
            raise JobValidationError("Play a capture game first.")
        decisions = lab.capture["decisions"]
        try:
            index = int(payload.get("index", 0))
        except (TypeError, ValueError) as error:
            raise JobValidationError("Choose a captured decision.") from error
        if not 0 <= index < len(decisions):
            raise JobValidationError("Choose a captured decision.")
        revealed = payload.get("revealed") or []
        if not isinstance(revealed, list) or not all(isinstance(n, str) for n in revealed):
            raise JobValidationError("revealed must be a list of card names.")
        edits = payload.get("edits") or {}
        if not isinstance(edits, Mapping):
            raise JobValidationError("edits must be an object.")
        item = decisions[index]
        observation, raw = edit_decision(item["observation"], item["decision"], edits)
        return await evaluate_decision(lab, observation, raw, item["requestId"],
                                       [d["observation"] for d in decisions[:index]],
                                       lab.capture.get("knownDeck") or lab.game_cards.get(lab.deck_id) or [],
                                       [n.strip() for n in revealed if n.strip()])


# -- the capture game ------------------------------------------------------------------------------------


class CaptureAgent:
    """Wraps my playbook agent: keeps each decision the Engine sends (observation, legal actions)."""

    def __init__(self, delegate: ForgeReferenceAgent, limit: int) -> None:
        self.delegate = delegate
        self.limit = limit
        self.decisions: list[dict[str, Any]] = []
        self.known_deck: list[dict[str, Any]] = []
        self.full = asyncio.Event()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.delegate, name)

    async def on_game_start(self, game: Game, known_deck: list[dict[str, Any]]) -> None:
        self.known_deck = deepcopy(known_deck)
        await self.delegate.on_game_start(game, known_deck)

    async def make_decision(self, decision: Decision) -> DecisionResponse:
        self.decisions.append({"requestId": decision.request_id, "playerId": decision.player_id,
                               "observation": deepcopy(decision.game.raw), "decision": deepcopy(decision.raw)})
        if len(self.decisions) >= self.limit:
            self.full.set()
        return await self.delegate.make_decision(decision)


async def play_capture_game(engine_url: str, lab: LabSession, decks: Sequence[list[dict[str, Any]]], *,
                            seed: int, on_the_play: bool, limit: int = CAPTURE_DECISIONS,
                            max_turns: int = CAPTURE_TURNS, timeout: float = CAPTURE_SECONDS) -> dict[str, Any]:
    import httpx
    from deepdeck_agent import Agent, AgentConfig, AgentRunner, PlaySpeed, ServerTarget

    mine = ForgeReferenceAgent(playbook=lab.library)
    capture = CaptureAgent(mine, limit)

    class Proxy(Agent):  # The SDK expects an Agent subclass.
        async def on_game_start(self, game: Game, known_deck: list[dict[str, object]]) -> None:
            await capture.on_game_start(game, [dict(card) for card in known_deck])

        async def on_observation(self, game: Game) -> None:
            await mine.on_observation(game)

        async def on_decision_resolved(self, result: Any) -> None:
            await mine.on_decision_resolved(result)

        async def make_decision(self, decision: Decision) -> DecisionResponse:
            return await capture.make_decision(decision)

    def config(role: str) -> AgentConfig:
        return AgentConfig(agent_id=f"com.deepdeck.local.playbook-lab.{lab.id}.{role}",
                           name=f"Playbook lab ({role})", version="0.1.0", author="Local DeepDeckLearner user",
                           formats=(engine_mode(lab.game_format),), agent_type="rules_engine", speeds=(PlaySpeed.MS_100,))

    target = ServerTarget.local(engine_url)
    runners = [AgentRunner(agent=Proxy(), config=config("me"), target=target, speed=PlaySpeed.MS_100),
               AgentRunner(agent=ForgeReferenceAgent(), config=config("opponent"), target=target,
                           speed=PlaySpeed.MS_100)]
    tasks = [asyncio.create_task(runner.serve()) for runner in runners]
    session_id: str | None = None
    stop = "turnLimit"
    try:
        await asyncio.gather(*(runner.wait_until_connected(timeout=30) for runner in runners))
        life = 40 if lab.game_format == "commander" else 20
        payload = {
            "setup": {"openingHandSize": 7, "startingPlayer": 0 if on_the_play else 1,
                      "players": [{"id": ME, "name": lab.deck_name, "startingLife": life, "cards": decks[0]},
                                  {"id": OPPONENT, "name": "Adversaire", "startingLife": life, "cards": decks[1]}]},
            "seed": seed, "gameMode": engine_mode(lab.game_format), "maxTurns": max_turns, "humanPlayerIds": [],
            "aiControllerByPlayerId": {ME: runners[0].controller_id, OPPONENT: runners[1].controller_id},
            "analyticsContextId": "learner-playbook-lab", "recordAnalytics": False,
            "mulliganEnabled": True, "freeMulligans": 1 if lab.game_format == "commander" else 0,
        }
        async with httpx.AsyncClient(base_url=engine_url.rstrip("/"), timeout=30) as client:
            response = await client.post("/game/sessions", json=payload)
            if response.is_error:
                raise JobValidationError(f"The Engine could not start the capture game: {response.text[:500]}")
            session_id = str(response.json().get("sessionId") or "")
            deadline = time.monotonic() + timeout
            while True:
                if capture.full.is_set():
                    stop = "decisionLimit"
                    break
                if time.monotonic() > deadline:
                    stop = "timeout"
                    break
                view = (await client.get(f"/game/sessions/{session_id}")).json()
                state = view.get("state") or {}
                if session_failure(view) or (isinstance(state, Mapping) and (state.get("outcome") or str(
                        state.get("status", "")) in {"completed", "turnLimitReached", "abandoned"})):
                    stop = "gameOver"
                    break
                with contextlib.suppress(asyncio.TimeoutError):
                    await asyncio.wait_for(capture.full.wait(), timeout=0.25)
            if session_id:
                with contextlib.suppress(httpx.HTTPError):
                    await client.delete(f"/game/sessions/{session_id}")
    except httpx.HTTPError as error:
        raise JobValidationError(f"The local Engine is unavailable: {error}") from error
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    return {"decisions": capture.decisions, "knownDeck": capture.known_deck, "stopReason": stop}


def _card_name(card: Any) -> str:
    if not isinstance(card, Mapping):
        return ""
    definition = card.get("definition")
    return str(card.get("name") or (definition.get("name") if isinstance(definition, Mapping) else "") or "")


def _player(observation: Mapping[str, Any], player_id: str) -> Mapping[str, Any]:
    return next((p for p in observation.get("players") or [] if isinstance(p, Mapping) and p.get("id") == player_id), {})


def decision_summary(index: int, item: Mapping[str, Any]) -> dict[str, Any]:
    observation = item["observation"]
    me = _player(observation, item["playerId"])
    actions = item["decision"].get("options") or []
    return {"index": index, "kind": item["decision"].get("kind"), "turn": observation.get("turnNumber"),
            "step": observation.get("step"), "myTurn": _active_id(observation) == item["playerId"],
            "hand": [_card_name(c) for c in me.get("hand") or []], "actions": len(actions),
            "labels": [str(a.get("label") or a.get("kind") or "") for a in actions[:6] if isinstance(a, Mapping)]}


def _active_id(observation: Mapping[str, Any]) -> str | None:
    active = observation.get("activePlayer")
    players = observation.get("players") or []
    if isinstance(active, int) and 0 <= active < len(players) and isinstance(players[active], Mapping):
        return str(players[active].get("id"))
    return str(active) if isinstance(active, str) else None


def edit_decision(observation: Mapping[str, Any], raw: Mapping[str, Any],
                  edits: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Life totals and removed cards (by instance id). A removed card takes its legal actions with
    it; the Engine is not asked again, so the lab never invents a legal action."""
    edited: dict[str, Any] = deepcopy(dict(observation))
    options: dict[str, Any] = deepcopy(dict(raw))
    removed = {str(i) for i in edits.get("remove") or [] if isinstance(i, str)}
    lives = edits.get("life") or {}
    for player in edited.get("players") or []:
        if not isinstance(player, dict):
            continue
        value = lives.get(str(player.get("id"))) if isinstance(lives, Mapping) else None
        if isinstance(value, int) and -100 <= value <= 1000:
            player["life"] = value
        for zone in ("hand", "battlefield", "graveyard", "exile"):
            if isinstance(player.get(zone), list):
                player[zone] = [c for c in player[zone] if not (isinstance(c, Mapping) and str(c.get("instanceId")) in removed)]
    if removed:
        options["options"] = [a for a in options.get("options") or []
                              if isinstance(a, Mapping) and not removed & _strings(a)]
    return edited, options


def _strings(value: Any) -> set[str]:
    """Every string inside an action (its card, source, targets and costs, by instance id)."""
    if isinstance(value, str):
        return {value}
    if isinstance(value, Mapping):
        return {s for item in value.values() for s in _strings(item)}
    if isinstance(value, list):
        return {s for item in value for s in _strings(item)}
    return set()


class LabAgent(ForgeReferenceAgent):
    """The real agent, with two read-only hooks: every scored action and the decision's advisor."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.scored: list[Any] = []
        self.last_advisor: Any = None

    def _choose_scored(self, decision: Decision, scores: Any, *, kind: str) -> Any:
        self.scored = list(scores)
        return super()._choose_scored(decision, scores, kind=kind)

    def _advisor(self, decision: Decision) -> Any:
        self.last_advisor = super()._advisor(decision)
        return self.last_advisor


def _contribution(item: Any, weights: Mapping[str, float]) -> dict[str, Any]:
    reason = str(item.reason)
    playbook = reason.startswith("Playbook:")
    if playbook and item.node == "card_value":
        source, table = "playbook", "cards.lineValue (levier priority)"
    elif playbook and item.node == "combo_progress":
        source, table = "playbook", "sequencing (ligne visée)"
    elif playbook:
        source, table = "playbook", "playbook"
    elif reason.startswith("Playbook") or "matchup" in reason.casefold():
        source, table = "playbook", "targets"
    else:
        source, table = "graph", None
    factor = weights.get(item.node)
    return {"node": item.node, "label": NODE_LABELS.get(item.node, item.node), "raw": round(item.raw, 6),
            "weight": round(item.weight, 6), "score": round(item.score, 6), "reason": reason, "source": source,
            "table": table, "playbookWeight": round(factor, 4) if factor is not None and item.node in NODE_IDS else None}


async def evaluate_decision(lab: LabSession, observation: dict[str, Any], raw: dict[str, Any], request_id: str,
                            history: Sequence[dict[str, Any]], known_deck: list[dict[str, Any]],
                            revealed: Sequence[str]) -> dict[str, Any]:
    timings: list[dict[str, Any]] = []
    started = time.perf_counter()
    agent = LabAgent(playbook=lab.library)
    game = Game(observation, ME)
    await agent.on_game_start(Game(history[0] if history else observation, ME), known_deck)
    state = agent._playbook_states.get(ME)
    if state is not None:
        state.new_game(Game(history[0] if history else observation, ME))
    timings.append({"step": "gameStart", "ms": _ms(started)})
    started = time.perf_counter()
    for earlier in history:
        await agent.on_observation(Game(earlier, ME))
    await agent.on_observation(game)
    if state is not None and revealed:
        state.posterior.observe(Counter(revealed))
    timings.append({"step": "observe", "observations": len(history) + 1, "ms": _ms(started)})
    decision = Decision(request_id, ME, raw, game)
    started = time.perf_counter()
    response = await agent.make_decision(decision)
    decision_ms = _ms(started)
    timings.append({"step": "decision", "ms": decision_ms})
    view = state.view() if state is not None else None
    weights = view.weights if view is not None else {}
    actions = {a.id: a for a in decision.actions}
    ranked = []
    for score in sorted(agent.scored, key=lambda s: (s.total, s.action_id), reverse=True):
        parts = [_contribution(c, weights) for c in score.contributions]
        summed = sum(c.score for c in score.contributions)
        action = actions.get(score.action_id)
        ranked.append({"actionId": score.action_id, "label": action.label if action else score.action_id,
                       "kind": action.kind if action else None, "total": round(score.total, 6),
                       "contributionSum": round(summed, 6), "tieBreak": round(score.total - summed, 6),
                       "playbookPoints": round(sum(p["score"] for p in parts if p["source"] == "playbook"), 6),
                       "contributions": sorted(parts, key=lambda p: -abs(p["score"])),
                       "selected": score.action_id == response.action_id})
    chosen = actions.get(response.action_id or "")
    advisor = agent.last_advisor
    line = None
    if advisor is not None and view is not None:
        best = advisor._best_line()
        if best is not None:
            lines = view.lines(advisor.play)
            entry = lines[best.index] if best.index < len(lines) else {}
            line = {"id": entry.get("id"), "label": entry.get("label"), "value": round(best.value, 4),
                    "setupDone": best.setup_done, "pieces": sorted(best.pieces)}
    me, them = _player(observation, ME), _player(observation, OPPONENT)
    return {
        "kind": decision.kind,
        "chosen": {"actionId": response.action_id, "label": chosen.label if chosen else response.action_id,
                   "kind": chosen.kind if chosen else None,
                   "card": source.name if chosen and (source := decision.card_for(chosen)) is not None else None},
        "ranked": ranked,
        "explanation": agent.last_decision_explanation if not ranked else None,
        "timings": timings, "decisionMs": decision_ms,
        "view": None if view is None else {
            "mode": "generic" if not view.mix else "matchup" if view.confidence >= 1.0 else "blend",
            "confidence": round(view.confidence, 4), "top": view.top,
            "mix": [{"deck": (b.get("opponent") or {}).get("id"), "weight": round(w, 4)} for b, w in view.mix],
            "levers": sorted(view.levers)},
        "leversUsed": dict(advisor.used) if advisor is not None else {},
        "line": line,
        "playbookFound": state is not None,
        "state": {
            "turn": observation.get("turnNumber"), "step": observation.get("step"),
            "myTurn": _active_id(observation) == ME,
            "me": _side(me), "opponent": _side(them),
            "availableMana": game.me.available_mana_count,
            "revealed": dict(state.posterior.revealed) if state is not None else {},
        },
    }


def _side(player: Mapping[str, Any]) -> dict[str, Any]:
    def cards(zone: str) -> list[dict[str, Any]]:
        return [{"id": c.get("instanceId"), "name": _card_name(c), "tapped": bool(c.get("tapped"))}
                for c in player.get(zone) or [] if isinstance(c, Mapping) and _card_name(c)]

    return {"id": player.get("id"), "life": player.get("life"), "hand": cards("hand"),
            "battlefield": cards("battlefield"), "graveyard": cards("graveyard"), "exile": cards("exile"),
            "handSize": len(player.get("hand") or [])}

"""Frozen Legacy bench for the science journal (`docs/science-journal.md`).

One subject deck (Dimir Tempo: 4 Brainstorm, 4 Force of Will, 4 Daze) against a fixed panel of
Legacy archetypes, best-of-one games, fixed seeds. The opponent is always the Forge reference
agent; the subject seat plays a *variant* (the reference itself is the control). Every variant
plays the same deals, so a variant is compared with the control game by game (paired design).

    python scripts/science_bench.py prepare --deepdeck-root ROOT --work WORK --engine-url URL
    python scripts/science_bench.py run --work WORK --engine-url URL --variant reference --games 20
    python scripts/science_bench.py report --work WORK --variant reference [--against reference]

`WORK` holds the compiled decks (`cache/`) and one JSONL of games per variant and run label.
Each game records the winner, the turn count, the mulligans, a hash of every decision the
subject made (to find where two variants part ways), and an audit of every decision that
involves a watched card (`WATCHED`).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import re
import shutil
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import httpx
from deepdeck_agent import Agent, Decision, DecisionResponse, Game
from deepdeck_agent.protocol import DecisionResolvedRequest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import line_agent_benchmark as lab  # noqa: E402

from deepdeck_examples.forge_reference import ForgeReferenceAgent  # noqa: E402
from deepdeck_examples.session_errors import engine_error, recovered_error  # noqa: E402
from deepdeck_examples.stack_threat import payable_mana  # noqa: E402

BENCH: dict[str, Any] = {
    "id": "legacy-bench-v1",
    "format": "legacy",
    "subject": {"id": "localdeck-536c6f981a49", "name": "Dimir Tempo"},
    "opponents": [
        {"id": "localdeck-1b5d20a30042", "name": "Reanimator", "role": "combo"},
        {"id": "1a8e8160-dc8a-4698-b59b-6bcbdb6c034d", "name": "Eldrazi Aggro", "role": "aggro"},
        {"id": "localdeck-ba7eb0d042e0", "name": "Maverick", "role": "midrange"},
        {"id": "localdeck-a94f9c14032e", "name": "UWx Control", "role": "control"},
    ],
    "seed": 20261215,
    "bestOf": 1,
    "maxTurns": 25,
    "timeoutSeconds": 600,
}
"""The frozen bench. Never edit it in place: a new panel is `legacy-bench-v2`."""

WATCHED = ("Brainstorm", "Force of Will", "Daze", "Surgical Extraction",
           # Dune Bullies' assembled threat: the stoppers, the threat and its tutor
           "Karn, Argent Defender", "Torpor Orb", "Phyrexian Dreadnought", "Urza's Saga")
FETCHES = frozenset({"Polluted Delta", "Flooded Strand", "Marsh Flats", "Scalding Tarn",
                     "Misty Rainforest", "Bloodstained Mire", "Verdant Catacombs", "Arid Mesa",
                     "Windswept Heath", "Wooded Foothills", "Prismatic Vista"})


def game_seed(opponent_index: int, index: int) -> int:
    return BENCH["seed"] + 1000 * index + opponent_index


# -- variants ---------------------------------------------------------------------------------

VARIANTS: dict[str, Callable[[], Agent]] = {
    "reference": ForgeReferenceAgent,
    # E1: hold Daze-like "counter unless they pay" spells when the opponent can pay.
    "soft-counter": lambda: ForgeReferenceAgent(soft_counters=True),
    # E2: Brainstorm puts back the cards worth least in hand and keeps a shuffle outlet.
    "put-back": lambda: ForgeReferenceAgent(put_back_equity=True),
    "guards": lambda: _guarded(),
    # Combat regime, PR 1: the attack plan is on by default; this is the agent before it.
    "no-attack-plan": lambda: ForgeReferenceAgent(combat_plan=False),
    # Combat regime, PR 2: the block plan alone added (attack plan on); the control is the agent of PR 1.
    "no-block-plan": lambda: _without_block_plan(),
    # Combat regime, PR 3: the plans without the race (trades by profile, chumps only at lethal).
    "no-race": lambda: ForgeReferenceAgent(combat_race=False),
    # The Learner's own agents (bench v0 against the main pilot, Eldrazi Aggro).
    "bench-v0": lambda: _learner_agent(BENCH_V0),
    "main-pilot": lambda: _main_pilot(),
    "main-pilot-no-playbook": lambda: _main_pilot(playbook=False),
    "main-pilot-plans": lambda: _main_pilot(plans=True),
    # Playbook v2 as the app runs it: the main pilot, its playbook, combat plans and cast equity.
    "main-pilot-v2": lambda: _main_pilot_v2(),
    # Playbook v3: A* in the card effect net picks the action, Playbook v2 as its fallback.
    "main-pilot-v3": lambda: _main_pilot_v3(),
    # Playbook v3.1: AND-OR search (proof numbers, then minimax veto) against the opponent's answers.
    "main-pilot-v31": lambda: _main_pilot_v31(),
    # Playbook v3.2: the line with the best expected win share. DEEPDECK_NET_VALUE_<OPTION>=0 or 1 sets one
    # of its switches for a run (`net_value.OPTIONS`); give each run its own --label.
    "main-pilot-v32": lambda: _main_pilot_v32(),
    # Playbook v4: v3.2's search, its lines valued by who wins first.
    "main-pilot-v4": lambda: _main_pilot_v4(),
}
"""Subject-seat agents. An experiment adds its variant here (and its switch in the agent)."""


# -- audit ------------------------------------------------------------------------------------


def _names(cards: Any) -> list[str]:
    return [card.name for card in cards]


def mana_value(cost: str | None) -> int:
    """Mana value of a printed cost such as `{3}{U}{U}` (X counts 0)."""
    total = 0
    for symbol in re.findall(r"\{([^}]*)\}", cost or ""):
        if symbol.isdigit():
            total += int(symbol)
        elif symbol not in {"X", "Y", "Z"}:
            total += 1
    return total


def _stack_item(game: Game, me: str, item: dict[str, Any]) -> dict[str, Any]:
    card = item.get("card") if isinstance(item.get("card"), dict) else {}
    definition = card.get("definition") if isinstance(card.get("definition"), dict) else card
    return {
        "name": definition.get("name") or card.get("name"),
        "mine": item.get("controller") == me,
        "manaValue": mana_value(definition.get("manaCost")),
        "typeLine": definition.get("typeLine"),
        "ability": isinstance(item.get("abilityRule"), dict),
    }


CARD_KEYS = frozenset({"name", "typeLine", "manaCost", "power", "toughness", "isToken"})


def _light(value: Any) -> Any:
    """A decision or observation without card text: a definition keeps only what a marking reads."""
    if isinstance(value, dict):
        if "definition" in value and isinstance(value["definition"], dict):
            return {**{k: _light(v) for k, v in value.items() if k != "definition"},
                    "definition": {k: v for k, v in value["definition"].items() if k in CARD_KEYS}}
        return {k: _light(v) for k, v in value.items() if k not in {"rules", "faces", "oracleText"}}
    if isinstance(value, list):
        return [_light(v) for v in value]
    return value


class Auditor(Agent):
    """Wraps an agent; changes nothing. Hashes every decision, audits watched cards."""

    def __init__(self, delegate: Agent, shadow: Agent | None = None) -> None:
        self.delegate = delegate
        self.shadow = shadow
        """Asked the same attack and block decisions (its answer is recorded, never played)."""
        self.combat: list[dict[str, Any]] = []
        self.trace: list[str] = []
        self.audit: list[dict[str, Any]] = []
        self.mulligans = 0
        self.turn = 0
        self.fallbacks = 0
        self.seconds = 0.0
        self._brainstorm: dict[str, Any] | None = None
        self.snapshots: list[dict[str, Any]] = []
        """One per turn (the first decision seen in it): both sides' hand, battlefield and graveyard."""
        self.weighed: list[dict[str, Any]] = []
        """What each decision did, for an agent that says so (`NetValueAgent.decision_record`), by its place in `trace`."""
        self.states: list[dict[str, Any]] | None = None
        """With `--dump-states`: every decision as the agent received it (card text stripped), timed."""

    def _agents(self) -> list[Agent]:
        return [self.delegate] if self.shadow is None else [self.delegate, self.shadow]

    async def on_game_start(self, game: Game, known_deck: list[dict[str, object]]) -> None:
        for agent in self._agents():
            await agent.on_game_start(game, known_deck)

    async def analyze_starting_situation(self, observation: dict[str, object],
                                         known_deck: list[dict[str, object]]) -> None:
        for agent in self._agents():
            await agent.analyze_starting_situation(observation, known_deck)

    async def on_observation(self, game: Game) -> None:
        self.turn = max(self.turn, game.turn)
        for agent in self._agents():
            await agent.on_observation(game)

    async def on_game_end(self, outcome: dict[str, object]) -> None:
        for agent in self._agents():
            await agent.on_game_end(outcome)

    async def on_decision_resolved(self, result: DecisionResolvedRequest) -> None:
        if result.fallback_reason:
            self.fallbacks += 1
        await self.delegate.on_decision_resolved(result)

    async def make_decision(self, decision: Decision) -> DecisionResponse:
        started = time.perf_counter()
        response = await self.delegate.make_decision(decision)
        self.seconds += time.perf_counter() - started
        record = getattr(self.delegate, "decision_record", None)
        if callable(record) and (weighed := record()) is not None:
            self.weighed.append({"at": len(self.trace), **weighed})
        if self.states is not None:
            self.states.append({"playerId": decision.player_id, "decision": _light(decision.raw),
                                "observation": _light(decision.game.raw), "receivedAt": started,
                                "thinkSeconds": time.perf_counter() - started})
        if self.shadow is not None and decision.kind in ("attackers", "blockers"):
            other = await self.shadow.make_decision(decision)
            label = {a.id: a.label for a in decision.actions}
            self.combat.append({"turn": decision.game.turn, "kind": decision.kind,
                                "life": [decision.game.me.life,
                                         decision.game.opponents[0].life if decision.game.opponents else None],
                                "options": len(decision.actions),
                                "played": label.get(response.action_id), "shadow": label.get(other.action_id)})
        chosen = next((a for a in decision.actions if a.id == response.action_id), None)
        picked = [decision.game.card(i) for i in response.card_instance_ids or []]
        label = (chosen.label if chosen is not None
                 else "cards: " + ", ".join(sorted(c.name for c in picked if c is not None))
                 if response.card_instance_ids is not None else f"number: {response.number_value}")
        self.trace.append(hashlib.blake2s(f"{decision.kind}|{label}".encode(), digest_size=4).hexdigest())
        if decision.kind == "mulligan" and chosen is not None and chosen.kind == "takeMulligan":
            self.mulligans += 1
        self._note(decision, chosen, label)
        self._snapshot(decision.game)
        choice = decision.choice or {}
        if self._brainstorm is not None and choice.get("decisionId") == "chosenZoneCards" \
                and choice.get("minimum") == 2 and choice.get("maximum") == 2:
            # Brainstorm's "put two cards from your hand on top": what went back.
            self._brainstorm["putBack"] = [c.name for c in picked if c is not None]
            self._brainstorm["handAfterDraw"] = _names(decision.game.me.hand)
            self.audit.append(self._brainstorm)
            self._brainstorm = None
        return response

    def _snapshot(self, game: Game) -> None:
        if self.snapshots and self.snapshots[-1]["turn"] == game.turn:
            return
        opponent = game.opponents[0] if game.opponents else None

        def side(player: Any) -> dict[str, Any]:
            return {"battlefield": _names(player.battlefield),
                    "graveyard": [c.name for c in player.zone("graveyard")],
                    "exile": [c.name for c in player.zone("exile")],
                    "creatures": [f"{c.name} {c.power}" for c in player.battlefield if c.is_type("Creature")],
                    "life": player.life}

        self.snapshots.append({"turn": game.turn, "myTurn": game.is_my_turn, "hand": _names(game.me.hand),
                               "me": side(game.me), "them": side(opponent) if opponent else None})

    def _note(self, decision: Decision, chosen: Any, label: str) -> None:
        game = decision.game
        me = decision.player_id
        chosen_card = decision.card_for(chosen) if chosen is not None else None
        if chosen_card is not None and chosen_card.name == "Brainstorm" and chosen.kind != "playLand":
            battlefield = [c for c in game.me.battlefield if c.is_type("Land")]
            self._brainstorm = {
                "kind": "brainstormResolution", "turn": game.turn, "step": game.step,
                "myTurn": game.is_my_turn, "lands": len(battlefield),
                "shuffleReady": sum(c.name in FETCHES and not c.tapped for c in battlefield),
                "fetchInHand": sum(c.name in FETCHES for c in game.me.hand),
                "offered": {}, "resolving": "Brainstorm", "stack": [], "chosen": "",
            }
        offered: dict[str, int] = Counter()
        for action in decision.actions:
            card = decision.card_for(action)
            if card is not None and card.name in WATCHED and action.kind != "playLand":
                offered[card.name] += 1
        stack = [_stack_item(game, me, item) for item in game.stack]
        resolving = [s["name"] for s in stack[-1:] if s["name"] in WATCHED]
        if not offered and not resolving:
            return
        opponent = game.opponents[0] if game.opponents else None
        self.audit.append({
            "turn": game.turn, "step": game.step, "myTurn": game.is_my_turn,
            "kind": decision.kind, "choice": (decision.choice or {}).get("kind"),
            "offered": dict(offered), "resolving": resolving[0] if resolving else None,
            "chosen": label[:160], "chosenKind": chosen.kind if chosen is not None else None,
            "chosenCard": chosen_card.name if chosen_card is not None else None,
            "chosenRaw": {k: v for k, v in (chosen.raw if chosen is not None else {}).items()
                          if k in {"decisions", "selectedCardIds", "order"}} or None,
            "stack": stack[-3:],
            "hand": _names(game.me.hand),
            "life": [game.me.life, opponent.life if opponent else None],
            "myMana": game.me.available_mana_count,
            "theirMana": opponent.available_mana_count if opponent else None,
            "theirPayable": payable_mana(game, opponent.id) if opponent else None,
            "actions": [a.label[:120] for a in decision.actions[:16]],
        })


LEARNER_AGENTS = Path(os.environ.get("DEEPDECK_DATA", "D:/User/Documents/Projet/DeepDeckLearner/.deepdeck"))
"""The installed Learner's data (``DEEPDECK_DATA``): its agents and playbooks, read as they are."""
BENCH_V0 = "programmatic-c963727910e4"
"""Bench Opponent v0 (frozen): the reference agent's code as of 2026-12-10, balanced, no playbook."""
MAIN_PILOT = "programmatic-aabfc6d1c6a5"
"""Legacy pilot: the same policy as Bench v0, run by today's code."""


def _learner_agent(agent_id: str, playbook_decks: tuple[str, ...] = ()) -> Agent:
    """A Learner agent loaded the way the app loads it; ``playbook_decks``: the Play tab's
    "Playbook" variant with these decks' compiled playbooks."""
    from deepdeck_examples.programmatic import load_programmatic_agent

    folders = [LEARNER_AGENTS / "playbooks" / deck for deck in playbook_decks]
    agent, _ = load_programmatic_agent(LEARNER_AGENTS / "agents" / agent_id,
                                       shared_playbooks=folders or None)
    return agent


def _main_pilot(*, playbook: bool = True, plans: bool = False) -> Agent:
    """The main pilot on Eldrazi Aggro. ``plans`` off: today's main branch (no combat plans)."""
    agent = _learner_agent(MAIN_PILOT, ("1a8e8160-dc8a-4698-b59b-6bcbdb6c034d",) if playbook else ())
    if not plans:
        agent._attack_planner = None  # type: ignore[attr-defined]
        agent._block_planner = None  # type: ignore[attr-defined]
    return agent


def _main_pilot_v2() -> Agent:
    agent = _main_pilot(plans=True)
    agent.enable_cast_equity()  # type: ignore[attr-defined]
    return agent


def _main_pilot_v31() -> Agent:
    from deepdeck_examples.net_adversary import AdversarialPlannerAgent

    return AdversarialPlannerAgent(_main_pilot_v2())


def _main_pilot_v32() -> Agent:
    from deepdeck_examples.net_value import NetValueAgent

    return NetValueAgent(_main_pilot_v2())


def _main_pilot_v4() -> Agent:
    from deepdeck_examples.net_value import FirstToWinAgent

    return FirstToWinAgent(_main_pilot_v2())


def _main_pilot_v3() -> Agent:
    from deepdeck_examples.net_planner import NetPlannerAgent

    return NetPlannerAgent(_main_pilot_v2())


def _without_block_plan() -> Agent:
    agent = ForgeReferenceAgent()
    agent._block_planner = None
    return agent


def _guarded() -> Agent:
    from deepdeck_examples.line_guards import GuardedAgent

    return GuardedAgent()


# -- prepare ----------------------------------------------------------------------------------


def prepare(arguments: argparse.Namespace) -> None:
    """Copy the bench's deck snapshots into a scratch root and compile them (no live writes)."""
    source = arguments.deepdeck_root.resolve() / ".deepdeck"
    work: Path = arguments.work.resolve()
    root = work / "root"
    (root / ".deepdeck" / "decks").mkdir(parents=True, exist_ok=True)
    ids = [BENCH["subject"]["id"], *(o["id"] for o in BENCH["opponents"])]
    for deck_id in ids:
        shutil.copy2(source / "decks" / f"{deck_id}.json", root / ".deepdeck" / "decks")
    for name in ("card-legalities.json",):
        if (source / name).is_file():
            shutil.copy2(source / name, root / ".deepdeck" / name)
    lab.prepare(argparse.Namespace(root=root, cache=work / "cache", engine_url=arguments.engine_url,
                                   analyze=[], refresh=arguments.refresh))
    manifest = {}
    for deck_id in ids:
        cards = json.loads((work / "cache" / "cards" / f"{deck_id}.json").read_text("utf-8"))
        main = sorted(f"{c['name']}" for c in cards if not c.get("isSideboard"))
        manifest[deck_id] = {
            "cards": len(main),
            "sha256": hashlib.sha256("\n".join(main).encode()).hexdigest()[:16],
            "watched": {n: main.count(n) for n in WATCHED if n in main},
        }
    (work / "manifest.json").write_text(json.dumps(manifest, indent=1), "utf-8")
    print(json.dumps(manifest, indent=1))


# -- run --------------------------------------------------------------------------------------


async def _play(spec: dict[str, Any]) -> dict[str, Any]:
    from deepdeck_examples.local_batch import _terminal, _winner

    cache = Path(spec["cache"])
    subject_agent = VARIANTS[spec["variant"]]()
    if hasattr(subject_agent, "use_deck"):  # the graph's guards, read from the subject's compiled list
        deck_id = spec.get("subjectDeck") or BENCH["subject"]["id"]
        subject_agent.use_deck(json.loads((cache / "cards" / f"{deck_id}.json").read_text("utf-8")))
    shadow = VARIANTS[spec["shadow"]]() if spec.get("shadow") else None
    opponent_agent = VARIANTS[spec["opponentVariant"]]() if spec.get("opponentVariant") else ForgeReferenceAgent()
    auditors = [Auditor(subject_agent, shadow), Auditor(opponent_agent)]
    if spec.get("dumpStates"):
        auditors[0].states = []
    runners = [lab._runner(a, spec["engineUrl"], f"science{i}") for i, a in enumerate(auditors)]
    tasks = [asyncio.create_task(r.serve()) for r in runners]
    started = time.monotonic()
    try:
        await asyncio.gather(*(r.wait_until_connected(timeout=60) for r in runners))
        players = []
        subject_deck = spec.get("subjectDeck") or BENCH["subject"]["id"]
        for index, deck_id in enumerate((subject_deck, spec["opponent"]), start=1):
            cards = json.loads((cache / "cards" / f"{deck_id}.json").read_text("utf-8"))
            players.append({"id": f"batch-seat-{index}", "name": f"seat {index}",
                            "startingLife": 20, "cards": cards})
        payload = {
            "setup": {"openingHandSize": 7, "startingPlayer": 0 if spec["subjectStarts"] else 1,
                      "players": players},
            "seed": spec["seed"], "gameMode": BENCH["format"], "bestOf": BENCH["bestOf"],
            "maxTurns": BENCH["maxTurns"], "humanPlayerIds": [],
            "aiControllerByPlayerId": {f"batch-seat-{i}": r.controller_id
                                       for i, r in enumerate(runners, start=1)},
            "recordAnalytics": False, "mulliganEnabled": True, "freeMulligans": 0,
        }
        async with httpx.AsyncClient(base_url=spec["engineUrl"], timeout=45) as client:
            response = await client.post("/game/sessions", json=payload)
            response.raise_for_status()
            view = response.json()
            session_id = view["sessionId"]
            try:
                deadline = time.monotonic() + BENCH["timeoutSeconds"]
                while not _terminal(view):
                    if time.monotonic() > deadline:
                        raise TimeoutError("game timeout")
                    await asyncio.sleep(lab.POLL_SECONDS)
                    view = (await client.get(f"/game/sessions/{session_id}")).json()
            finally:
                await client.delete(f"/game/sessions/{session_id}")
        if error := engine_error(view):
            raise RuntimeError(error[:500])
        wall = time.monotonic() - started
        winner = _winner(view)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    subject, opponent = auditors
    steps = len(subject.trace) + len(opponent.trace)
    if subject.states is not None:
        out = Path(spec["dumpStates"]) / f"{spec['variant']}-{spec['opponent']}-{spec['index']}.jsonl"
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as handle:
            for state in subject.states:
                handle.write(json.dumps(state) + "\n")
    return {
        **{k: v for k, v in spec.items() if k not in {"cache", "engineUrl"}},
        "result": 1.0 if winner == "batch-seat-1" else 0.0 if winner else 0.5,
        "turn": max(subject.turn, opponent.turn),
        **({"recoveredError": gap} if (gap := recovered_error(view)) else {}),
        "mulligans": [subject.mulligans, opponent.mulligans],
        "decisions": len(subject.trace), "trace": subject.trace,
        "opponentTrace": hashlib.blake2s("".join(opponent.trace).encode(), digest_size=6).hexdigest(),
        "audit": subject.audit, "opponentAudit": opponent.audit, "snapshots": subject.snapshots,
        "guards": ([subject.delegate.held, subject.delegate.unlocked, subject.delegate.searched,
                    subject.delegate.relanded, *subject.delegate.combat_moves]
                   if hasattr(subject.delegate, "held") else None),
        "msPerDecision": round(1000 * subject.seconds / max(1, len(subject.trace)), 1),
        # The Engine's share of a decision step: wall time less both agents' thinking, per decision.
        "engineMsPerStep": round(1000 * (wall - subject.seconds - opponent.seconds) / max(1, steps), 1),
        "fallbacks": [subject.fallbacks, opponent.fallbacks],
        **({"netPlanner": subject.delegate.summary()} if type(subject.delegate).__name__ in ("NetPlannerAgent", "AdversarialPlannerAgent",
                                                                                              "NetValueAgent", "FirstToWinAgent") else {}),
        **({"weighed": subject.weighed} if subject.weighed else {}),
        **({"combat": subject.combat} if subject.shadow is not None else {}),
        "seconds": round(time.monotonic() - started, 1),
    }


def _play_sync(spec: dict[str, Any]) -> dict[str, Any]:
    sys.setrecursionlimit(10000)
    try:
        return asyncio.run(_play(spec))
    except Exception as error:
        return {**{k: v for k, v in spec.items() if k not in {"cache", "engineUrl"}},
                "error": f"{type(error).__name__}: {error}"[:500]}


def results_path(work: Path, variant: str, label: str) -> Path:
    return work / "results" / f"{variant}{'.' + label if label else ''}.jsonl"


def run(arguments: argparse.Namespace) -> None:
    work: Path = arguments.work.resolve()
    out = results_path(work, arguments.variant, arguments.label)
    out.parent.mkdir(parents=True, exist_ok=True)
    opponents = [(i, o) for i, o in enumerate(BENCH["opponents"])
                 if not arguments.opponent or o["name"] in arguments.opponent]
    specs = [{"bench": BENCH["id"], "variant": arguments.variant, "opponent": o["id"],
              "opponentName": o["name"], "index": index, "seed": game_seed(i, index),
              "subjectStarts": index % 2 == 0, "cache": str(work / "cache"),
              "engineUrl": arguments.engine_url,
              **({"subjectDeck": arguments.deck} if arguments.deck else {}),
              **({"opponentVariant": arguments.opponent_variant} if arguments.opponent_variant else {}),
              **({"shadow": arguments.shadow} if arguments.shadow else {}),
              **({"dumpStates": str(arguments.dump_states.resolve())} if arguments.dump_states else {})}
             for index in range(arguments.start, arguments.start + arguments.games)
             for i, o in opponents]
    done = set()
    if out.is_file():
        for line in out.read_text("utf-8").splitlines():
            row = json.loads(line)
            if "error" not in row:
                done.add((row["opponent"], row["index"]))
    specs = [s for s in specs if (s["opponent"], s["index"]) not in done]
    print(f"{len(specs)} games to play into {out} ({len(done)} done)", flush=True)
    with ProcessPoolExecutor(arguments.parallel) as pool, out.open("a", encoding="utf-8") as handle:
        for row in pool.map(_play_sync, specs):
            handle.write(json.dumps(row) + "\n")
            handle.flush()
            status = row.get("error") or {1.0: "win", 0.0: "loss", 0.5: "draw"}[row["result"]]
            print(f"{row['opponentName'][:14]:14} #{row['index']:3} {status} T{row.get('turn')}"
                  f" {row.get('seconds')}s", flush=True)


# -- statistics -------------------------------------------------------------------------------


def wilson(wins: float, total: int, z: float = 1.96) -> tuple[float, float]:
    return lab.wilson(wins, total, z)


def paired_difference(diffs: list[float], z: float = 1.96) -> tuple[float, float, float]:
    """Mean of per-deal differences (variant - control) with a normal 95% interval."""
    n = len(diffs)
    if not n:
        return 0.0, 0.0, 0.0
    mean = sum(diffs) / n
    var = sum((d - mean) ** 2 for d in diffs) / (n - 1) if n > 1 else 0.0
    half = z * math.sqrt(var / n)
    return mean, mean - half, mean + half


def sign_test(better: int, worse: int) -> float:
    """Two-sided exact sign test (McNemar) on the discordant deals."""
    n = better + worse
    if not n:
        return 1.0
    k = min(better, worse)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return min(1.0, 2 * tail)


def games_needed(delta: float, p: float = 0.5, discordant: float | None = None,
                 z_alpha: float = 1.96, z_beta: float = 0.84) -> int:
    """Games to detect a win-rate change `delta` (80% power, 5% two-sided).

    Unpaired: two independent samples of p. Paired (common seeds), with a share `discordant`
    of deals whose results differ: n = (za + zb)^2 * discordant / delta^2."""
    if discordant is None:
        return math.ceil(2 * (z_alpha + z_beta) ** 2 * p * (1 - p) / delta ** 2)
    return math.ceil((z_alpha + z_beta) ** 2 * discordant / delta ** 2)


def load(work: Path, variant: str, label: str = "") -> list[dict[str, Any]]:
    path = results_path(work, variant, label)
    rows = [json.loads(line) for line in path.read_text("utf-8").splitlines() if line.strip()]
    # The last finished copy of each deal wins.
    keyed = {(r["opponent"], r["index"]): r for r in rows if "error" not in r}
    errors = [r for r in rows if "error" in r and (r["opponent"], r["index"]) not in keyed]
    return [*keyed.values(), *errors]


def card_kpis(rows: list[dict[str, Any]], lands: frozenset[str] = frozenset()) -> dict[str, Any]:
    """Decision-level measures of the watched cards (the subject seat). `lands`: land names."""
    kpi: dict[str, Any] = {}
    for name in WATCHED:
        offered = cast = 0
        on_minor = on_my_spell = their_mana_up = 0
        my_turn = 0
        for row in rows:
            for event in row.get("audit", []):
                if event["kind"] != "priority" or name not in event["offered"]:
                    continue
                offered += 1
                if event.get("chosenCard") != name:
                    continue
                cast += 1
                my_turn += bool(event["myTurn"])
                top = event["stack"][-1] if event["stack"] else None
                if top and top["mine"]:
                    on_my_spell += 1
                if top and (top["ability"] or top.get("manaValue", 0) <= 1):
                    on_minor += 1
                # Exact payable mana when recorded (fetchlands excluded), else every untapped land.
                if (event.get("theirPayable", event.get("theirMana")) or 0) > 0:
                    their_mana_up += 1
        kpi[name] = {"priorityOffers": offered, "casts": cast, "castRate": cast / offered if offered else None,
                     "castOnMyTurn": my_turn, "onOwnStackObject": on_my_spell,
                     "onCheapOrAbility": on_minor, "opponentHadMana": their_mana_up,
                     "games": len(rows)}
    # Brainstorm: when it is cast and what goes back.
    resolutions = [e for row in rows for e in row.get("audit", []) if e["kind"] == "brainstormResolution"]
    back: Counter[str] = Counter(n for e in resolutions for n in e.get("putBack", []))
    fetch_back = short_back = 0
    for event in resolutions:
        put_back = event.get("putBack", [])
        kept = list(event.get("handAfterDraw", []))
        for name in put_back:
            if name in kept:
                kept.remove(name)
        fetch_back += any(n in FETCHES for n in put_back)
        lands_back = sum(n in lands for n in put_back)
        # A land went back although lands in play plus lands kept stay under three.
        short_back += bool(lands_back) and event["lands"] + sum(n in lands for n in kept) < 3
    kpi["Brainstorm"].update({
        "resolutions": len(resolutions),
        "castInUpkeepOrDraw": sum(e["myTurn"] and e["step"] in {"upkeep", "draw"} for e in resolutions),
        "castOnTheirTurn": sum(not e["myTurn"] for e in resolutions),
        "shuffleReadyAtCast": sum(e["shuffleReady"] > 0 for e in resolutions),
        "fetchPutBack": fetch_back,
        "landPutBackWhileShort": short_back,
        "putBack": back.most_common(12),
    })
    return kpi


def weighed_kpis(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """What the decisions that say so did (`Auditor.weighed`): how many of each outcome by decision kind,
    the first words of the moves an override chose and replaced, and the time by phase."""
    did: dict[str, Counter[str]] = defaultdict(Counter)
    swaps: Counter[str] = Counter()
    phases: Counter[str] = Counter()
    ms: dict[str, list[float]] = defaultdict(list)
    for item in (w for row in rows for w in row.get("weighed", [])):
        did[item["kind"]].update(["decisions", *item["did"]])
        phases.update(item["phases"])
        ms["planned" if "planned" in item["did"] else "other"].append(item["ms"])
        if "override" in item["did"] and item.get("best") and item.get("policy"):
            swaps[f"{item['policy'][0][:40]} -> {item['best'][0][0][:40]}"] += 1
    if not did:
        return {}
    return {"did": {kind: dict(c.most_common()) for kind, c in did.items()}, "overrides": swaps.most_common(20),
            "medianMs": {how: sorted(v)[len(v) // 2] for how, v in ms.items()},
            "totalMsByPhase": {k: round(v) for k, v in phases.most_common()}}


def report(arguments: argparse.Namespace) -> None:
    work: Path = arguments.work.resolve()
    rows = load(work, arguments.variant, arguments.label)
    ok = [r for r in rows if "error" not in r]
    out: dict[str, Any] = {"variant": arguments.variant, "label": arguments.label,
                           "games": len(ok), "errors": len(rows) - len(ok)}
    by_opp: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in ok:
        by_opp[r["opponentName"]].append(r)
    table = []
    for name, items in [("all", ok), *sorted(by_opp.items())]:
        score = sum(r["result"] for r in items)
        low, high = wilson(score, len(items))
        table.append({"opponent": name, "games": len(items), "score": score,
                      "winRate": score / len(items) if items else None, "ci": [low, high],
                      "draws": sum(r["result"] == 0.5 for r in items),
                      "mulliganRate": sum(r["mulligans"][0] > 0 for r in items) / len(items) if items else None,
                      "avgTurn": sum(r["turn"] for r in items) / len(items) if items else None,
                      "msPerDecision": sum(r["msPerDecision"] for r in items) / len(items) if items else None})
    out["winRates"] = table
    cards = json.loads((work / "cache" / "cards" / f"{BENCH['subject']['id']}.json").read_text("utf-8"))
    lands = frozenset(c["name"] for c in cards if "Land" in (c.get("typeLine") or ""))
    out["cards"] = card_kpis(ok, lands)
    if weighed := weighed_kpis(ok):
        out["weighed"] = weighed
    if arguments.against:
        base = {(r["opponent"], r["index"]): r for r in load(work, arguments.against, arguments.against_label)
                if "error" not in r}
        pairs = [(r, base[(r["opponent"], r["index"])]) for r in ok if (r["opponent"], r["index"]) in base]
        diffs = [a["result"] - b["result"] for a, b in pairs]
        mean, low, high = paired_difference(diffs)
        identical = sum(a["trace"] == b["trace"] for a, b in pairs)
        first_split = []
        for a, b in pairs:
            split = next((i for i, (x, y) in enumerate(zip(a["trace"], b["trace"], strict=False)) if x != y),
                         None if len(a["trace"]) == len(b["trace"]) else min(len(a["trace"]), len(b["trace"])))
            if split is not None:
                first_split.append(split)
        out["paired"] = {
            "against": arguments.against + (f".{arguments.against_label}" if arguments.against_label else ""),
            "pairs": len(pairs), "better": sum(d > 0 for d in diffs), "worse": sum(d < 0 for d in diffs),
            "sameResult": sum(d == 0 for d in diffs), "identicalTrace": identical,
            "meanDiff": mean, "ci": [low, high],
            "signTestP": sign_test(sum(d > 0 for d in diffs), sum(d < 0 for d in diffs)),
            "medianFirstSplit": sorted(first_split)[len(first_split) // 2] if first_split else None,
        }
    text = json.dumps(out, indent=1)
    if arguments.json:
        Path(arguments.json).write_text(text, "utf-8")
    print(text)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--deepdeck-root", type=Path, required=True, help="folder holding .deepdeck/decks")
    p.add_argument("--work", type=Path, required=True)
    p.add_argument("--engine-url", default="http://127.0.0.1:8811")
    p.add_argument("--refresh", action="store_true")
    r = sub.add_parser("run")
    r.add_argument("--work", type=Path, required=True)
    r.add_argument("--engine-url", default="http://127.0.0.1:8811")
    r.add_argument("--variant", choices=sorted(VARIANTS), default="reference")
    r.add_argument("--label", default="", help="a second run of the same variant (e.g. replay)")
    r.add_argument("--games", type=int, default=10, help="deals per opponent")
    r.add_argument("--start", type=int, default=0)
    r.add_argument("--opponent", action="append", help="restrict to these opponent names")
    r.add_argument("--parallel", type=int, default=4)
    r.add_argument("--dump-states", type=Path,
                   help="write every subject decision (observation, card text stripped) to DIR, one JSONL a game")
    r.add_argument("--deck", help="a variant list of the subject in WORK/cache/cards (default: the bench's)")
    r.add_argument("--opponent-variant", choices=sorted(VARIANTS),
                   help="the opponent seat's agent (default: the reference agent)")
    r.add_argument("--shadow", choices=sorted(VARIANTS),
                   help="also ask this agent every attack and block decision of the subject (recorded only)")
    s = sub.add_parser("report")
    s.add_argument("--work", type=Path, required=True)
    s.add_argument("--variant", default="reference")
    s.add_argument("--label", default="")
    s.add_argument("--against")
    s.add_argument("--against-label", default="")
    s.add_argument("--json")
    arguments = parser.parse_args()
    {"prepare": prepare, "run": run, "report": report}[arguments.command](arguments)


if __name__ == "__main__":
    main()

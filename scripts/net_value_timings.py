"""What Playbook v3.2 pays before it can read a line: its net, its tables, its first reading.

    python scripts/net_value_timings.py [--profile]

A game is imitated on the fixture decks (`tests/fixtures/card_ir.json`): the opponent's cards show one
after the other and each new one asks for a net. For each deck pair and each number of cards seen, the
milliseconds of every phase: `net` (`build_petri_net`), `prune`, `search` (the search object), `kernel`,
`first` (the first position read, which builds the tables left for it) and `second` (the same reading of
another position).

Then the same imitated game is decided by the agent itself, a new card of the opponent's before every
second decision and `PAUSE` seconds between two (the Engine and the opponent): the time of each decision and what
it read, with the work beside the decisions and without (`ASIDE`). No Engine runs and Playbook v2 is a stub
that passes: these are times and counts, never strength.

CI prints all of it (`tests/test_net_value_timings.py`), so nobody has to time anything on a machine that
is playing games.
"""

from __future__ import annotations

import argparse
import asyncio
import cProfile
import hashlib
import io
import json
import pstats
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from deepdeck_agent import Agent, Decision, Game

from deepdeck_examples.effect_graph import netkernel
from deepdeck_examples.effect_graph.adversarial import AndOrSearch
from deepdeck_examples.effect_graph.petri import PetriNet, build_petri_net, initial_marking
from deepdeck_examples.effect_graph.prune import prune
from deepdeck_examples.effect_graph.relaxed import Relaxation
from deepdeck_examples.effect_graph.win_share import WinShare
from deepdeck_examples.net_value import NetValueAgent

FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "card_ir.json"
PAIRS = (("Izzet Delver", "Eldrazi"), ("Eldrazi", "Reanimator"), ("Reanimator", "Izzet Delver"))
SEEN = (0, 4, 8, 12)
ASIDE = ("background", "stale", "ponder", "early")
"""The agent's switches for the work beside its decisions."""
PAUSE = 0.8
TURNS = 12


def fixture_deck(name: str) -> list[dict[str, Any]]:
    known = json.loads(FIXTURE.read_text("utf-8"))
    return [known["cards"][card] for card in known["decks"][name]]


def position(net: PetriNet, lands: int = 3) -> dict[str, float]:
    """My main phase, a few of each side's cards in play and in my hand."""
    marking = initial_marking(net, active="me", step="main1")
    for side in net.players:
        cards = [(key.split(":", 1)[1], info) for key, info in net.cards.items() if key.startswith(side + ":")]
        for name, _ in [c for c in cards if c[1]["land"]][:lands]:
            marking[f"bf:{side}:{name}"] = 1
            marking[f"lands:{side}"] = marking.get(f"lands:{side}", 0) + 1
        for name, _ in [c for c in cards if c[1]["creature"] and (side, c[0]) in net.kinds][:2]:
            marking[f"bf:{side}:{name}"] = 1
            marking[f"creatures:{side}"] = marking.get(f"creatures:{side}", 0) + 1
        if side == "me":
            for name, _ in [c for c in cards if not c[1]["land"]][:4]:
                marking[f"hand:me:{name}"] = 1
                marking["hand:me"] = marking.get("hand:me", 0) + 1
    return marking


def timed(times: dict[str, float], name: str, work: Callable[[], Any]) -> Any:
    started = time.perf_counter()
    out = work()
    times[name] = round(1000 * (time.perf_counter() - started), 1)
    return out


def one(mine: list[dict[str, Any]], theirs: list[dict[str, Any]]) -> dict[str, Any]:
    """Every phase of the first decision that needs the net of these two lists."""
    times: dict[str, float] = {}
    full = timed(times, "net", lambda: build_petri_net(mine, theirs))
    marking = position(full)
    net = timed(times, "prune", lambda: prune(full, [marking])).net
    search = timed(times, "search", lambda: AndOrSearch(
        net, "me", relaxation=Relaxation(net, "me", compiled=False),
        opponent_relaxation=Relaxation(net, "opponent", compiled=False)))
    timed(times, "kernel", lambda: netkernel.attach(net, wanted=True))
    evaluator = WinShare(search)
    evaluator.block_sets = 2
    timed(times, "first", lambda: evaluator.read(marking))
    timed(times, "second", lambda: evaluator.read({**marking, "lifeLost:opponent": 1.0}))
    times["total"] = round(sum(times.values()), 1)
    return {"transitions": len(full.transitions), "pruned": len(net.transitions), "digest": digest(full), **times}


def digest(net: PetriNet) -> str:
    """The whole net as one hash, the order of its places, moves and kinds included: two builds of one
    net, whatever the code, have the same."""
    resolvers = {mark: [t.id for t in steps] for mark, steps in net.resolvers.items()}
    told = json.dumps([net.to_dict(), resolvers, list(net.pairs.items()), sorted(net.cards)], default=lambda x: sorted(x) if isinstance(x, (set, frozenset)) else repr(x))
    return hashlib.blake2s(told.encode(), digest_size=6).hexdigest()


class Passes(Agent):
    """Playbook v2's place: the first legal action."""

    last_decision_explanation: dict[str, object] | None = None

    async def choose_priority(self, decision: Decision) -> Any:
        return decision.actions[0]


def turn(deck: list[dict[str, Any]], theirs: list[dict[str, Any]], number: int) -> Decision:
    """My main phase: three lands, a creature and four spells of mine, `theirs` in play or used."""
    def held(cards: list[dict[str, Any]], who: str) -> list[dict[str, Any]]:
        return [{"instanceId": f"{who}{c['name']}", "controller": who, "tapped": False, "summoningSick": False,
                 "definition": c} for c in cards]

    def of(kind: str) -> list[dict[str, Any]]:
        return [c for c in deck if kind in str(c.get("typeLine"))]

    spells = [c for c in deck if "Land" not in str(c.get("typeLine"))]
    hand = held(spells[-4:], "me")
    stays = [c for c in theirs if not any(k in str(c.get("typeLine")) for k in ("Instant", "Sorcery"))]
    raw = {"turnNumber": number, "step": "precombatMain", "activePlayer": 0, "combat": {"attackers": []}, "players": [
        {"id": "me", "life": 20, "libraryCount": 45, "hand": hand, "graveyard": [], "landPlaysRemaining": 0,
         "battlefield": held([*of("Land")[:3], *of("Creature")[:1]], "me")},
        {"id": "them", "life": 20, "libraryCount": 45, "handCount": 4, "battlefield": held(stays, "them"),
         "graveyard": held([c for c in theirs if c not in stays], "them")}]}
    options = [{"id": "pass", "kind": "passPriority", "label": "Pass priority"},
               *({"id": f"cast{i}", "kind": "castSpell", "cardInstanceId": c["instanceId"],
                  "label": f"Cast {c['definition']['name']} from hand"} for i, c in enumerate(hand))]
    return Decision(f"d{number}", "me", {"id": f"d{number}", "kind": "priority", "playerId": "me", "options": options},
                    Game(raw, "me"))


def played(deck: list[dict[str, Any]], theirs: list[dict[str, Any]], aside: bool) -> dict[str, Any]:
    agent = NetValueAgent(Passes(), premove=False, **dict.fromkeys(ASIDE, aside))
    agent.use_deck(deck)
    time.sleep(PAUSE)
    ms, read, phases = [], [], Counter[str]()
    for number in range(TURNS):
        asyncio.run(agent.make_decision(turn(deck, theirs[:number // 2], number + 1)))
        told = agent.decision_record() or {}
        ms.append(round(told["ms"]))
        read.append(told.get("lines", 0))
        phases.update({k: round(v) for k, v in told["phases"].items()})
        time.sleep(PAUSE)
    agent.ahead.clear()
    nets = {k: n for k, n in agent.value_counters.items() if k.startswith(("net.", "fallback.", "noTime"))}
    return {"ms": ms, "linesRead": read, "phases": dict(phases), "counts": nets, "ponderMs": round(agent.ahead.thought_ms),
            "buildMs": [round(m) for m in agent.ahead.job_ms], "errors": agent.value_errors}


def profiled(work: Callable[[], Any], top: int = 45) -> str:
    profile = cProfile.Profile()
    profile.runcall(work)
    out = io.StringIO()
    stats = pstats.Stats(profile, stream=out)
    stats.sort_stats("tottime").print_stats(top)
    stats.sort_stats("cumulative").print_stats(top)
    return out.getvalue()


def report(say: Callable[[str], None], profile: bool = False) -> None:
    for mine, theirs in PAIRS:
        for aside in (False, True):
            say(f"{mine} v {theirs}, decided {'with' if aside else 'without'} work beside: "
                f"{json.dumps(played(fixture_deck(mine), fixture_deck(theirs), aside))}")
    for mine, theirs in PAIRS:
        deck, other = fixture_deck(mine), fixture_deck(theirs)
        for seen in SEEN:
            say(f"{mine} v {theirs}, {seen} seen: {json.dumps(one(deck, other[:seen]))}")
        if profile:
            say(profiled(lambda deck=deck, other=other: one(deck, other[:SEEN[-1]])))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--profile", action="store_true", help="profile the largest net of each pair")
    report(print, parser.parse_args().profile)


if __name__ == "__main__":
    main()

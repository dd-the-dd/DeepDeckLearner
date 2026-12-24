"""Projected bracket: who should fill the playoff slots that are not decided yet.

The rest of the event is simulated on a copy with the competition's own rules (`advance`),
each open match going to the better-placed entrant (the playoff seed in playoffs, the
current rank before). The simulation never touches the stored competition.

Names are only estimated when a qualifying stage (round robin, groups, season) hands over to
the playoff bracket: before the playoffs exist, the bracket is drawn from the current
standings. Inside the bracket, a later round only names entrants who already won their way
there; a slot whose winner is not known yet stays open.

Every projected slot says how sure it is:

- `locked`: the entrant has this slot for good (its feeder match is decided);
- `qualified`: a reseeded winner whose table no pending result can move ("seed confirmed");
- `clinched`: a season entrant sure to make the cut; their playoff seed can still move;
- `projected`: an estimate (a season entrant inside the current cut, or a reseeded winner
  whose table depends on matches still playing: "seed estimated");
- `open`: nobody has won this slot yet.
"""

from __future__ import annotations

import copy
from typing import Any

from .competitions import (
    PLAYOFF_STAGES,
    advance,
    playoff_seed,
    qualifying_stage,
    standings,
    withdrawn,
)

OPEN = {"ready", "playing", "dispatching", "error"}
DECIDED = {"done", "bye"}
# Formats whose later rounds depend on the results only through a bracket or a cut.
PROJECTED_TYPES = {
    "single", "double", "round_robin_cut", "swiss_cut", "groups_cut", "random_season_cut"
}
CLINCH_TYPES = {"round_robin_cut", "swiss_cut", "random_season_cut"}
MAX_STEPS = 256


def projected_bracket(c: dict[str, Any]) -> list[dict[str, Any]]:
    """The playoff matches whose entrants are not all known yet, with projected entrants."""
    if c.get("status") == "completed" or c.get("type") not in PROJECTED_TYPES:
        return []
    real = {m["id"]: m for m in c["matches"]}
    simulated = _simulate(c)
    if simulated is None:
        return []
    clinched = clinched_entrants(c)
    # Before the playoffs exist, the whole first round is drawn from the standings.
    from_standings = not any(m["stage"] in PLAYOFF_STAGES for m in c["matches"])
    projected = []
    for m in simulated["matches"]:
        if m["stage"] not in PLAYOFF_STAGES or m["status"] == "skipped":
            continue
        known = real.get(m["id"])
        if known is not None and known["status"] != "pending":
            continue
        players = list(m["players"])
        if known is not None:
            sources = known.get("sources", [])
            states = [_source_state(c, real, s) for s in sources]
            states += ["open"] * (len(players) - len(states))
        elif from_standings:
            states = ["clinched" if p in clinched else "projected" for p in players]
        else:
            states = [
                ("qualified" if _table_is_fixed(c, m, p) else "projected")
                if p and _won_previous_round(c, m, p)
                else "open"
                for p in players
            ]
        # Every box of a later round is shown, empty until someone wins their way into it.
        players = [p if state != "open" else None for p, state in zip(players, states, strict=False)]
        projected.append(
            {
                "id": m["id"],
                "stage": m["stage"],
                "round": m["round"],
                "sources": m.get("sources", []),
                "resetAfter": m.get("resetAfter"),
                "players": players,
                "slotStates": states[: len(players)]
                + ["projected"] * (len(players) - len(states)),
                "status": "bye" if m["status"] == "bye" else "pending",
                "projected": True,
            }
        )
    return projected


def _simulate(c: dict[str, Any]) -> dict[str, Any] | None:
    sim = copy.deepcopy(c)
    for _ in range(MAX_STEPS):
        open_matches = [m for m in sim["matches"] if m["status"] in OPEN]
        if not open_matches or sim.get("status") == "completed":
            return sim
        rank = {row["id"]: row["rank"] for row in standings(sim)}
        for m in open_matches:
            players = [p for p in m["players"] if p]
            if not players:
                m["status"] = "bye"
                continue
            playoff = m["stage"] in PLAYOFF_STAGES
            winner = min(
                players,
                key=lambda p: (playoff_seed(sim, p) if playoff else rank.get(p, 10**6)),
            )
            m.update(
                status="done",
                winner=winner,
                loser=next((p for p in players if p != winner), None)
                if len(players) == 2
                else None,
                score=[1 if p == winner else 0 for p in m["players"]],
            )
        try:
            advance(sim)
        except Exception:
            return None
    return sim


def _source_state(c: dict[str, Any], real: dict[str, dict[str, Any]], source: Any) -> str:
    if not isinstance(source, dict):
        return "locked"
    feeder = real.get(str(source.get("match")))
    return "locked" if feeder is not None and feeder["status"] in DECIDED else "open"


def _table_is_fixed(c: dict[str, Any], match: dict[str, Any], player: str) -> bool:
    """A reseeded winner keeps its table when every match still playing in its round pits
    entrants who are all seeded above it, or all below it: its rank among the survivors,
    hence its pairing, cannot change."""
    seed = playoff_seed(c, player)
    for m in c["matches"]:
        if m["stage"] != match["stage"] or m["round"] != match["round"] - 1:
            continue
        if m["status"] in DECIDED | {"skipped"}:
            continue
        seeds = [playoff_seed(c, p) for p in m["players"] if p]
        if any(s < seed for s in seeds) and any(s > seed for s in seeds):
            return False
    return True


def _won_previous_round(c: dict[str, Any], match: dict[str, Any], player: str) -> bool:
    """A reseeded round: the entrant already won its match of the round before."""
    return any(
        m["stage"] == match["stage"]
        and m["round"] == match["round"] - 1
        and m["status"] in DECIDED
        and m.get("winner") == player
        for m in c["matches"]
    )


def clinched_entrants(c: dict[str, Any]) -> set[str]:
    """Season entrants sure to make the cut whatever the remaining matches give.

    An entrant clinches when fewer than `cut` others can still reach its points; a tie
    counts as a threat, since a tiebreaker could go either way.
    """
    if c.get("type") not in CLINCH_TYPES or c.get("playoffSeeds"):
        return set()
    stage = qualifying_stage(c["type"])
    cut = int(c["parameters"]["cut"])
    out = withdrawn(c)
    rows = [row for row in standings(c, stage) if row["id"] not in out]
    remaining = {row["id"]: 0 for row in rows}
    for m in c["matches"]:
        if m["stage"] == stage and m["status"] not in DECIDED | {"skipped"}:
            for p in m["players"]:
                if p in remaining:
                    remaining[p] += 1
    # Rounds not drawn yet: one match (or bye) each for every entrant.
    if c["type"].startswith("random_season") or c["type"] == "swiss_cut":
        played_rounds = max((m["round"] for m in c["matches"] if m["stage"] == stage), default=0)
        future = max(0, int(c["parameters"].get("rounds", played_rounds)) - played_rounds)
        for key in remaining:
            remaining[key] += future
    best = {row["id"]: row["points"] + 3 * remaining[row["id"]] for row in rows}
    return {
        row["id"]
        for row in rows
        if sum(1 for other in rows if other["id"] != row["id"] and best[other["id"]] >= row["points"])
        < cut
    }

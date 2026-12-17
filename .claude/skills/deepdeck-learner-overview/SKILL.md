---
name: deepdeck-learner-overview
description: Plain-language map of DeepDeck Learner (FastAPI app + React UI + Python agents + training) and a routing table from a task to the one area, skill and files it touches. Load first for any Learner task, before reading code, to pick the narrow place to work.
---

# DeepDeck Learner: the map

This is the **first level** of detail. Read only the area skill your task
needs; do not explore the repository.

## What the Learner does, in one paragraph

The Learner is the player's local lab around the Engine. It stores decks,
lets you build and tune **agents** (programs that play Magic through the Engine
API), runs **jobs** (benchmarks, local competitions, League play, training) in
worker processes, records replays and statistics, and shows it all in a React
web app. The Engine (Rust, port 8787) owns the rules and legal actions; the
Learner (Python, port 8765) never re-implements them.

```
React UI (apps/learner-web) ──HTTP──► FastAPI app (src/deepdeck_learner/app.py)
     │                                      │ jobs.py: worker processes
     │                                      ▼
     └──────── Pixi board ◄──── Engine (external/deepdeck-engine, :8787) ◄── agents (src/deepdeck_examples)
```

## Where things live

| Part | Path | Area skill |
|---|---|---|
| Example and reference agents (how the AI plays) | `src/deepdeck_examples/` | `deepdeck-learner-agents` |
| Backend app, decks, jobs, benchmarks, competitions, League | `src/deepdeck_learner/` | `deepdeck-learner-backend` |
| Neural training, world models, self-play | `src/oracle_ai/` | `deepdeck-learner-training` |
| Web UI | `apps/learner-web/src/` | `deepdeck-learner-web` |
| Submodules (do not edit here) | `external/deepdeck-engine`, `external/deepdeck-agent` (Agent SDK), `external/deepdeck-pixi` | — |
| Tests | `tests/` (pytest), `apps/learner-web/src/*.test.ts` (vitest) | each area skill |
| Docs | `docs/` (`forge-reference-agents.md`, `local-competitions.md`, `oracle-ai.md`…) | — |

Engine rules work belongs in the Engine repository (its own skills start at
`deepdeck-engine-overview`).

## Route the task

| The task says... | Go to |
|---|---|
| "the agent plays X badly" / Ponder, Scry, attacks, mulligans | `deepdeck-learner-agents` |
| "benchmark / competition / job fails", deck legality, deck import | `deepdeck-learner-backend` |
| "train / self-play / world model / V15" | `deepdeck-learner-training` |
| "the screen shows / button / replay viewer" | `deepdeck-learner-web` |
| "the agent does not see a card" (hidden info) | Engine: `src/http.rs` `project_session_view` |

## Budget discipline (every agent, every task)

Every call re-reads the agent's context, so context size is the cost.

- Name the files you own, then read **only line ranges** found with `grep -n`.
  Large files: `jobs.py` (2,800 lines), `strategic_graph.py`, `league.py`,
  `PlayerApp.tsx`, `LocalPixiRenderer.tsx`, `scripts/verify_player_app.py` (4,700). The project hook
  `.claude/hooks/guard_large_read.py` refuses whole reads above 400 lines.
- Run one test file or one test (`pytest tests/test_x.py -q -k name`), not the
  suite; print only the summary.
- Never print replays, job logs or deck JSON whole; extract the few fields you need.
- Spawning subagents: follow the budget rules in the Engine skill
  `deepdeck-lean-agents` (~5M real tokens per batch, parent locates, child edits).

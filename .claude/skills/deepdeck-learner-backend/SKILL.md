---
name: deepdeck-learner-backend
description: Second-level map of the DeepDeck Learner backend (src/deepdeck_learner) - FastAPI routes, job workers, benchmarks, local competitions, League, decks, legality, replays, statistics and LLM gateway. Use when a task touches the Learner server, a job type, deck handling or stored data.
---

# Learner backend

Second level of detail. For the whole Learner, see `deepdeck-learner-overview`.

| Area | Files (`src/deepdeck_learner/`) |
|---|---|
| HTTP API (all routes) | `app.py` (1,400 lines: grep the route path), `cli.py` (entry: `python -m deepdeck_learner.cli --port 8765`) |
| Jobs and workers | `jobs.py` (`JobManager`, `Job`; 2,800 lines). Workers get an allow-listed environment only (`_child_environment`): custom env vars do not reach them |
| Benchmarks | `benchmarks.py` |
| Game positions (start a table from a position file of the user's folder) | `game_positions.py`, `jobs._position_command`, `local_batch` (`spec["position"]`); doc `docs/game-positions.md` |
| Local competitions | `competitions.py`, `competition_recordings.py`, `commander_season.py` (doc `docs/local-competitions.md`) |
| League | `league_queue.py`, `league_lifecycle.py`, `league_replays.py`, `league_connection.py`, `league_account.py`, `league_capacity.py`, `league_rotation_io.py`, `league_mcp.py` |
| Decks | `deck_import.py`, `deck_sync.py`, `deck_workshop.py`, `deck_inspection.py`, `deck_legality.py`, `deck_edits.py`, `deck_visuals.py`, `catalogs.py`, `card_models.py`, `matchup_analysis.py` (`POST /api/v1/analysis/matchup`: effect graph of two decks) |
| Agents in the app | `agent_studio.py`, `agent_feedback.py`, `decision_audit.py` |
| Replays and stats | `replay_summary.py`, `replay_lock.py`, `statistics_store.py`, `statistics_metrics.py`, `local_statistics.py` |
| Training jobs | `training_platform.py`, `experience.py`, `research.py` |
| LLM helpers | `llm_gateway.py`, `llm_providers.py`, `chatgpt_model.py` |
| Settings, storage, status | `settings.py`, `runtime.py`, `resources.py`, `dependencies.py`, `status.py`, `desktop.py` |

## Things that bite

- Saved deck entries are expanded into one card per copy for the Engine; each
  copy keeps `quantity` plus `isSideboard`/`isCommander`. Count copies, not
  `quantity`, on expanded lists (`deck_legality._is_expanded_copy`).
- `.deepdeck/` under the data root holds credential files. Never open or print them.
- The data root is `DEEPDECK_LEARNER_ROOT`; never delete a data root recursively.

## Test

`pytest tests/test_<area>.py -q -k <name>` (e.g. `test_learner_jobs.py`,
`test_benchmarks.py`, `test_deck_legality.py`, `test_local_competitions.py`).
Before pushing: `ruff check .`, `mypy`, `pytest` (CI order). The repository is
public: do not commit local data or credentials.

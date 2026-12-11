---
name: deepdeck-learner-training
description: Second-level map of DeepDeck neural training (src/oracle_ai) - encodings and models by version, the training core, league training, world models, V13 RL and V15 self-play, configs and checkpoints. Use when a task trains, evaluates or changes a learned model or its encoding.
---

# Neural training (`src/oracle_ai/`)

Second level of detail. For the whole Learner, see `deepdeck-learner-overview`.
Normal play does not need this stack (PyTorch is an optional extra).

| Area | Files |
|---|---|
| Versioned encodings (game state → tensors) | `encoding.py`, `encoding_v2.py` … `encoding_v15.py` (one per model generation) |
| Versioned models | `model.py`, `model_v2.py` … `model_v15.py`, `architectures.py` |
| Training core and CLI | `training/core.py`, `training/cli.py`, `training/contracts.py`, `training/seeds.py` |
| League training (many agents) | `training/league.py` (3,300 lines: grep), `training/matchmaking.py`, `training/plackett_luce.py` |
| Curriculum and behavior | `training/curriculum.py`, `training/behavior.py`, `training/anchor_calibration.py` |
| World models | `training/world_model.py`, `training/world_model_v15.py`, `training/staging_v13.py` |
| RL and self-play | `training/rl_v13.py`, `training/self_play_v15.py` |
| Evaluation and metrics | `training/evaluation.py`, `training/gameplay_metrics.py`, `training/future_features.py` |
| Environments (Engine games for training) | `training/environments.py` |
| Agents/clients for models | `agents/` (`model_agent.py`, `client.py`, `protocol.py`, `v12_clients.py`, `mixed_model_rotation.py`) |
| Ground truth, checkpoints, app | `ground_truth.py`, `checkpoints.py`, `app.py`, `decision_choices.py` |

Configs: `configs/oracle-ai/*.yaml` (e.g. `v15-self-play.yaml`; `*-smoke.yaml`
for quick runs). Docs: `docs/oracle-ai.md`, `docs/deep-learning.md`,
`docs/v13-graph-belief-world-model.md`, `docs/v15-typed-latent-planner.md`,
`docs/training-curriculum.md`.

## Work cheaply

- Change one model generation at a time: its `encoding_vN.py`, `model_vN.py`
  and its training file; do not read the others.
- Prove with a smoke config and one test module:
  `pytest tests/oracle_ai/test_v15_typed_latent.py -q` (`test_training.py` is 4,400 lines: use `-k`).
- Long runs go in the background with logs written to a file; read only the
  last lines or the metrics summary.

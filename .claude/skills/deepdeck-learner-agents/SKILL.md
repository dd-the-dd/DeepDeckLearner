---
name: deepdeck-learner-agents
description: Second-level map of the DeepDeck playing agents (src/deepdeck_examples) - the Forge reference agent, the equity/zone valuation model, the strategic graph agent and how to test one decision. Use when a task changes how an agent chooses actions, targets, card orders, mulligans or shuffles.
---

# Playing agents

Second level of detail. For the whole Learner, see `deepdeck-learner-overview`.

An agent receives a **decision** from the Engine (legal actions, choices,
the visible game state) and returns one answer. Agents use the Agent SDK
(`external/deepdeck-agent`, package `deepdeck_agent`).

| File | Role |
|---|---|
| `forge_reference.py` | `ForgeReferenceAgent`: the rule-based reference agent (profiles in `ForgeReferenceProfile`). One method per decision kind; large file: grep the decision kind (`"cardOrder"`, `"scry"`, `mulligan`, `attack`…) |
| `effect_graph/` | Card effects as a resource graph read from the Engine IR: `build_effect_graph(deck_a, deck_b)` (pure, JSON; `walker.py` maps IR kinds, unknown ones go to `unmapped`), `analyze_effect_graph` (synergies, chains, anti-synergies, interactions, coverage), `evaluate_quantity`. Cast layer: `cast_profile.py` (costs, alternative costs, mana supply from IR), `routes.py` (hard cast, pitch, delve, reanimation, from hand, permissions), `castability.py` (seeded Monte Carlo: land drop, colours, one-shot mana), `cast_report.py` (intended route, earliest win turn, route cuts). Tests `tests/test_effect_graph_cast.py`. Doc `docs/card-effect-graph.md`, tests `tests/test_effect_graph.py` (fixture `tests/fixtures/card_ir.json`) |
| `equity.py` | Common value scale: `race_equity` (who wins the damage race), `DeckPlan`, `ZoneValuer` (`on_top`, `mean_draw`, `keep_on_top`), `DRAW_DISCOUNT` |
| `cast_scorer.py` | `CastScorer`: equity of casting each card now vs holding it (advance, slow, resilience, timing, role); opt-in (`ForgeReferenceAgent(cast_equity=True)` / `enable_cast_equity()`, the "Playbook v2" variant: seat `playbook: "v2"`), then a heavy term in `choose_priority`, explained under `castEquity` |
| `net_value.py` | `NetValueAgent` ("Playbook v3.2", seat `playbook: "v3.2"`, not a default): plays the line with the best expected win share, probability × value over the opponent's scenarios, read from the Petri net (`effect_graph/win_share.py`, `effect_graph/scenarios.py`) with the exact odds of the deck's lines (`effect_graph/deck_lines.py`), then follows it as a plan without searching until something unexpected shows (`effect_graph/premove.py`); Playbook v2 as its fallback. Doc `docs/net-value-agent.md`, tests `tests/test_net_value.py`, `tests/test_effect_graph_win_share.py`, `tests/test_effect_graph_deck_lines.py` |
| `strategic_graph.py` | Weighted decision-graph agents personalised in Agent Studio (2,400 lines) |
| `decision_nodes.py`, `rule_language.py` | Custom decision nodes and the rule language for them |
| `alexios.py`, `programmatic.py`, `random_baseline.py` | Other example agents |
| `v13_agent.py`, `v15_agent.py`, `oracle_checkpoint_agent.py`, `deep_learning/` | Agents backed by trained models (see `deepdeck-learner-training`) |
| `run.py`, `local_batch.py` | Run an agent against the Engine, local batches of games |
| `engine_targets.py`, `configuration.py` | Target helpers, agent configuration |

Docs: `docs/forge-reference-agents.md`, `docs/programmatic-agent-meta-model.md`,
`docs/strategy-graph-changelog.md`.

## Change a decision safely

1. Find the branch: `grep -n '"<choiceKind>"' src/deepdeck_examples/forge_reference.py`.
2. Prefer values from `ZoneValuer`/`race_equity` over new ad-hoc scores, so every
   decision compares in the same unit.
3. Unit-test with a hand-built decision: see `tests/test_forge_reference.py`
   and `tests/test_equity.py` (helpers build `Decision` dicts). Run
   `pytest tests/test_forge_reference.py -q -k <name>`.
4. Measure in real games only after unit tests, with a fixed opponent and
   50–100 matches; a handful of games says nothing about win rate.

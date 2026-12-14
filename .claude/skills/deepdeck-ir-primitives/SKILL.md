---
name: deepdeck-ir-primitives
description: Reverse-engineer the Engine's IR primitives and map them to what the Learner's effect graph can extract (resource edges, cast routes, value factors, loops, lethal clock, interactions). Use when a card or deck is misread by playbooks, when adding support for a new IR shape, or when asked what the graph can or cannot see.
---

# Engine IR primitives → effect graph

Second level of detail. For the playing agents, see `deepdeck-learner-agents`.

**Rule:** every conclusion comes from the IR (`rules` compiled by the Engine), never from
card names or Oracle-text regex. A reference card is a *test case*, never a code path.

## 1. See a card's IR

The Engine runs on `http://127.0.0.1:8787`:

```
POST /oracle/rules  {"cardName": "...", "oracleText": "...", "typeLine": "..."}
→ {"rules": [...], "abilities": [{"diagnostics": [{"code", "automaton", "message"}]}]}
```

An empty `rules` with `oracle_machine_failure` is an Engine gap: report the automaton and the
message to the Engine (card-coverage session/PR), do not work around it in the Learner.
Real IR for tests goes in `tests/fixtures/card_ir.json` (`{"cards": {name: card}}`).

## 2. See what the graph reads

```
PYTHONPATH=src python scripts/ir_primitive_coverage.py \
  --inventory <DeepDeckEngine>/docs/deepdeck-oracle-ir-classified.json [--cards compiled.json] [--markdown out.md]
```

- **Inventory**: every IR `kind` in the Engine corpus, its class, how many abilities use it.
- **Layers**: which `effect_graph` modules mention the kind (static: they branch on it; not proof
  that every field is read).
- **Unmapped**: kinds the walker met in the sample cards and could not map (proof of a gap).
Keywords and structural kinds (`castingDeclaration`, `vigilance`…) often show as unmentioned
because they are read generically; check before treating them as gaps.

## 3. Where a primitive belongs

| What the IR says | Layer (`src/deepdeck_examples/effect_graph/`) | Gives |
|---|---|---|
| moves / produces / consumes a resource (draw, mill, discard, tokens, mana, removal) | `walker.py` | resource edges per side |
| costs, alternative costs, mana abilities | `cast_profile.py`, `routes.py`, `castability.py` | how and when a card is cast |
| value depends on a variable: event rate, count, condition, cost reduction, targets, zone, state | `factors.py` | deck stats (generic keys from the IR filter), payoffs, feeders, goals, negators |
| tap/untap, return, copy, ETB/LTB triggers that can repeat | `loops.py` | free loops with a gain (impact 1) |
| damage, poison, mill, win the game | `win.py`, `lethal.py` | win axes, lethal clock |
| answers to a line (counter, removal, hate) | `cuts.py`, `interaction.py`, `locks.py` | cuts, interactions |
| numeric expressions | `quantities.py` | evaluated quantities |

## 4. How a line is judged (and what each primitive must feed)

1. **Probability**: the line's pieces and odds (`lines.py`, `line_odds.py`: exact hypergeometric).
2. **Strength**: impact on a win axis (`win.impact`, absolute; loops = 1).
3. **Interactions**: what the opponent's IR can cut, and when (`cuts.py`, `interaction.py`).
4. **Exposure / knowledge** (planned): how many opponent windows the line leaves between a piece
   becoming visible and the win (summoning sickness, haste, flash, "wins the turn it enters"), and
   the opponent's odds of finding an answer in those windows with its own card selection.
   Timing value from the IR: a flash payoff whose trigger reads an opponent event (e.g. extra draws)
   is worth more cast in response to that event.
5. **When to play it** (planned, from `factors.py`): the goal of the whole reverse engineering.
   A payoff's factor has a *window* (e.g. "while on the battlefield") and *feeders*; the card is
   best played **just before** the events it reads. A creature that grows when permanent cards hit
   my graveyard goes down before the fetch is cracked; a flash creature that pings on an opponent's
   extra draws comes in **in response to** the draw spell (its IR says how many draws are coming).
   Rule shape: "with payoff P able to enter now, delay feeder F / respond to event E", valued by the
   factor's unit × the events gained.

## 5. Add support for a primitive

1. Get the real IR (step 1); add it to the fixture.
2. Pick the layer (step 3); branch on the IR shape and its filter, never on the card name.
3. Test with fixture IR: one positive case, one negative case (a near-miss shape must not match).
4. Run `PYTHONPATH=src pytest -q tests/test_effect_graph*.py tests/test_win_conditions.py`
   (without `PYTHONPATH=src` pytest imports the installed package and tests the wrong code).
5. Rerun the coverage script; say which shapes are still approximate.

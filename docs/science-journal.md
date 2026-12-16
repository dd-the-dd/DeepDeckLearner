# Science journal: deck measurement and agent play

This journal records every experiment on deck strength and agent play, failures included.
Each entry states its hypothesis, its bench, its numbers with 95% intervals and its decision
(keep or discard). The bench and the protocol below stay fixed: a change to either is a new
version, never an edit in place.

The bench code is `scripts/science_bench.py`. Its raw results (JSONL, one game per line) stay
outside the repository, in the bench's work folder.

## Current direction: game regimes and graph gaps

**Match experiments are paused.** The protocol, the frozen bench and entries E0 to E2 below stay
as they are, and nothing is thrown away. Full matches come back only at the end, to confirm
what positions and unit tests have already shown.

The main axis is **game regimes**. Players feel the state of a game ("this is a race", "the
board is stalled, whoever finds the removal wins") and change their short-term goal to match.
The work turns that feeling into small, explainable models:

1. **Regime taxonomy**, built from the combat pass (`docs/strategy-graph-changelog.md`, the
   combat code in `strategic_graph.py`). For each regime: observable signals, short-term goal,
   card families it raises and lowers, entry and exit transitions, marking those combat causes.
2. **Regime detector** on positions, with one plain sentence of explanation, validated on
   hand-built annotated positions and tests.
3. **Regime-conditioned objectives**: in a stall, draw and search come before adding pressure.
4. **Regime probabilities from the deck's composition**, then a per-card score weighted by
   regime, with the reason for each card.
5. **Phase plan and combos** (Zaffai) stay in scope: "combo imminent" and "value engine" are
   regimes. The plan counts the damage to deal by format: 20 in a duel, 120 against three
   Commander opponents at 40.

KPIs:

- regimes with a tested detector;
- accuracy on the annotated position set;
- decks with a regime profile and explained card scores.

The Engine stays the authority on rules. A card the Engine does not know is noted and worked
around, never patched here.

### Graph gaps per deck (Engine pin `4402cd52`)

Inventory read from the effect graph (`build_effect_graph` + `analyze_effect_graph`) on the
Commander deck Izzet Zaffai and the five bench decks. "Lines" are the graph's threat lines
(hard cast, delve, reanimation, land drop). "Loops" are the free unbounded loops `find_loops`
returns.

| Deck | Expected plan (early / mid / late) | Engines and combos a player sees | What the graph expresses | Missing |
|---|---|---|---|---|
| Izzet Zaffai (Commander, 100) | Ramp and cheap cantrips / land Zaffai or a spell engine, chain spells / copy and recast spells, burn 3 opponents | Zaffai free-casts an instant or sorcery each turn; Talrand, Young Pyromancer (tokens per spell); Guttersnipe (2 to **each** opponent per spell); Kiln Fiend, Blistercoil Weird, Erratic Cyclops (pump per spell); Archaeomancer/Scrivener + Ghostly Flicker or Peel from Reality (recursion, mana-bounded); Cackling Counterpart, Stolen Identity (token copies) | 3 lines (single hard-cast threats: Tenacious Tomeseeker, Lavaleaper, Talrand); 40 pairwise spell→trigger synergies; 0 loops | No spell-engine line; no token-copy line; no bounded loop (blink/recursion with a mana cost); no Zaffai free-cast plan; no multiplayer damage (Guttersnipe counted once, not ×3); no phase plan. Engine gap: Repeated Reverberation has no rules. Unmapped IR: `prepareSpell` ×3, `installDelayedSpellCastTrigger`, `exchangeControl`, `installCreatedTrigger`, `modifyMaximumHandSize` |
| Dimir Tempo (subject) | Cheap threat + cantrips / protect the threat with Daze, Force of Will, removal / close the race | No engine; tempo: one threat, many cheap answers | 9 lines (threats, Reanimate) | No tempo plan (protect one threat, deny mana); counters are not tied to the threat they protect |
| Reanimator | Bin a fatty early / reanimate or Show and Tell on turns 1–2 / win with Griselbrand, Atraxa or Koma | Stitcher's Supplier, Chain of Smog → Reanimate, Animate Dead, Goryo's Vengeance; Show and Tell; Griselbrand draws 7 per activation | 7 lines, reanimation route found | No backup plan when the graveyard is hated; Griselbrand as an engine was invisible to combat (keyword group, fixed below) |
| Eldrazi Aggro | Sol lands, a 3-drop on turn 1–2 / Thought-Knot Seer, Reality Smasher / race | Mana acceleration, not an engine | 7 hard-cast lines | Ramp tempo not in a phase plan; Reality Smasher's trample + haste invisible to combat (fixed below) |
| Maverick | Mana dorks, hate bears (Thalia, Gaddock Teeg, Collector Ouphe) / Green Sun's Zenith toolbox / Knight of the Reliquary, Natural Order into Atraxa | GSZ toolbox; Knight of the Reliquary land engine; Sylvan Library card flow | 12 lines | No toolbox plan (GSZ fetches the answer the regime needs); hate bears not read as locks. Unmapped: `repeatableProcess`, `moveCards:boundObjects` |
| UWx Control | Counters and cantrips / answer every threat / win late with Jace or Entreat | Jace draw/brainstorm; card advantage | 2 lines (Entreat the Angels, Jace) | No control plan (answer, then win late); no attrition reading |

Common to all six decks: **0 loops** and **no per-phase plan**. The graph knows what can kill,
not when or in what regime the deck wants to be.

### Regime taxonomy (`src/deepdeck_examples/regimes.py`)

Eight regimes. "C" marks a transition combat causes.

| Regime | Short-term goal | Cards it raises | Cards it lowers | Enters when | Leaves when |
|---|---|---|---|---|---|
| Development | Land drops, mana, card flow; no threat matters yet | land, ramp, card flow, cheap threat | removal, counter | the game starts | a creature or engine lands; a turn passes on empty boards |
| Open race | Deal damage faster than you take it | threat, haste, evasion, burn, blocker removal | card flow, slow value | attackers outnumber or outsize blockers (C) | blockers absorb most damage (C); a side dies (C) |
| Race through blockers | Win the exchanges, remove the key blocker | removal, evasion, pump, bigger threat | small ground creature | blockers arrive, some damage still gets through (C) | the last attacker is walled (C); the blockers fall (C) |
| Ground stall | First to find a breaker wins | **card draw, search**, removal, evasion, alternate win | ground creature, cheap threat | both sides' attackers are walled (C) | an evasive threat, a removal or a mass pump breaks the wall (C) |
| Waiting for an answer | Find the specific answer, buy time | removal, search, card draw, chump blocker, life gain | slow value, own threat | an evasive or oversized threat hits us (C); a lock resolves | the threat is answered; we race it after all (C) |
| Combo imminent | The combo side assembles and protects; the other disrupts now | counter, discard, piece removal, protection, search | threat, slow value | the last piece but one lands | a piece is answered; the combo resolves |
| Value engine | Feed the engine, or remove it or race it | engine fuel, protection, engine removal | one-shot value | a repeating engine resolves | the engine is removed; a race starts (C) |
| Attrition | Card advantage and sticky threats decide | card advantage, resilient threat, two-for-one | narrow answer | both boards traded off or swept (C) | a threat sticks |

Combat causes 12 of the 23 transitions.

**Signals.** The detector reads only the visible position:

- **Pressure**, per side. Each attacker is held by a defender that survives it or trades with
  it (trample, deathtouch and indestructible counted). Leftover defenders chump the biggest
  hitters once. The result is the damage through per turn and the number of turns to kill.
  This replaces the combat pass's assumption that a blocker stops an attacker every turn.
- **The damage to deal**: the sum of the opponents' life, 20 in a duel and 120 against three
  Commander opponents.
- **Engines read from the IR** (`engine_of`): a trigger on a repeating event (spell cast or
  copied, upkeep, attack, landfall…) that makes tokens, draws, or damages opponents; an
  activated draw that does not sacrifice; a free-cast permission (Zaffai).
- **Combo pieces** from `find_loops`.

Order of checks: combo imminent → waiting for an answer (us, then them) → race (open if every
racing side pushes at least half its power, else contested) → value engine → ground stall →
development (rounds 1–2) → attrition (empty boards).

**Combat fix that came with it.** `combat_keywords` in `strategic_graph.py` ignored keywords
printed on one line (`keywordAbilityGroup`): Griselbrand had no flying or lifelink, and Reality
Smasher no trample or haste. The fix changes the reference agent everywhere, so **any later
bench run must replay the E0 control first** (agent revision 2) before it is compared with
E0 to E2.

### Results so far

| KPI | Value |
|---|---|
| Regimes with a tested detector | **8 / 8** |
| Annotated positions classified right (regime and side) | **17 / 17** (`tests/test_regimes.py`) |
| Decks with a regime profile and explained card scores | 0 / 6 (step 4) |

The 17 positions cover every regime, both sides where it applies, a Commander table (3 × 40
life, 120 damage to deal) and the Zaffai table with Talrand. Sample sentences:

- *Our Bear 3/3 and their Bear 3/3 wall each other: nobody can attack. The first to find a
  breaker (removal, a flier, more cards) wins, so draw and search gain value.*
- *Their Griselbrand deals 7 a turn that our blockers cannot hold, and kill us in 2 turns,
  before we can win the race: we need an answer, and cards that find one are worth more.*
- *We are one piece (Splinter Twin) short of an unbounded loop: Pestermite, Splinter Twin.*

17 positions is a small set chosen by the person who wrote the detector: 17/17 shows the
detector does what its rules say, not that it agrees with players. The next accuracy figure
needs positions from replays, annotated before the detector sees them.

### Next steps

1. **Regime-conditioned objectives**: the graph reads the regime and reweights its objectives
   (in a stall, draw and search before pressure). Test: one hand-built decision per regime
   where the choice flips.
2. **Regime profile per deck**: the probability of each regime from the composition (creature
   sizes, evasion, engines, answers), then a card score weighted by regime with its reason.
   Start with Zaffai and the five bench decks.
3. **Combos and phase plan**: spell-trigger engines as lines, token copies, bounded loops
   (blink or recursion with a mana cost), Zaffai's free cast, multiplayer damage (Guttersnipe
   ×3), and an early / switch / win plan per deck.
4. **Deck diagnostic**: "this deck has / has no global plan; its engines; its holes".
5. **Annotated replay positions**, to give accuracy a real denominator.
6. Only then, matches: replay the E0 control (agent revision 2), then E3 to E6.


## 1. Diagnostic (main at `73348ef`, Engine pin `4402cd52`)

### What already measures something reliably

- **`scripts/line_agent_benchmark.py`** (`docs/line-agent-benchmark.md`). It has sound pieces:
  - fixed seeds per match index;
  - a reference-vs-reference control on the same decks, seeds and starts;
  - 95% Wilson intervals;
  - errors left out of the counts rather than scored as losses;
  - per-decision timing and mulligan rates.
- **The Forge reference agent is deterministic**: the policy temperature defaults to 0. Two runs
  of the same seed can therefore replay the same game. Experiment E0 below confirms it.
- **Local Insights telemetry** (`docs/local-statistics.md`) records results and optional
  per-seat measurements without inventing missing values. It is product telemetry, not an
  experiment tool: it has no fixed deals and no controls.
- **Unit tests of single decisions** (`tests/test_stack_strategy.py`, `tests/test_forge_reference.py`)
  pin a decision on a hand-built position. They show a mechanism works; they say nothing about
  its effect on games.

### What is missing

- **Sample sizes that can decide anything.** The line-agent runs used 9 to 20 matches per cell.
  A Wilson interval on 10 matches is about ±28 points wide, so only effects of about 30 points
  could show. Detecting a 5-point change in win rate at 50% takes about 1,570 independent games
  per arm (80% power, 5% two-sided); a 10-point change takes about 390.
- **Paired analysis.** The line benchmark plays the control on the same seeds but compares the
  two marginal win rates. Game-by-game pairing (same deal, same start) removes the deal's luck
  from the comparison. When a change touches few games, the paired test needs several times
  fewer games (section 2.4).
- **Decision-level measures.** Win rate is the only outcome. A card such as Daze is cast in a
  minority of games, so a fix to how it is cast moves the win rate by a few points at most,
  which is invisible at these sizes. Nothing counted *how* Brainstorm, Force of Will or Daze
  were played.
- **A frozen bench.** Each run changed something: the turn cap (200, then 25), the timeout,
  the parallelism, best-of-three with sideboarding. A new control was needed each time, and
  iteration 2 was stopped before its control was complete. No two runs are comparable.
- **Pilot and deck kept apart.** The line benchmark changes the pilot on a deck; the
  effect-graph rank study (`K6` in the direction report) values cards with no pilot at all.
  No tool varies one card with the pilot and the deals held fixed.
- **Reproducible code.** Most research scripts live outside the repository (about 200
  one-off files in the scratch folder), and the decks are read from a live `.deepdeck` folder.

### Why the science did not advance

1. **Noise beats signal at the sizes run.** With best-of-three matches of 1 to 4 minutes, the
   runs stopped at 10 to 20 matches per cell, and their intervals overlap almost entirely.
2. **The bench moved under the experiments**: Engine performance work, turn-cap changes and
   new limits made every earlier control obsolete.
3. **Only outcomes were measured.** The questions asked ("does the agent misplay Daze?") are
   about decisions. Win rate answers them slowly and indirectly.
4. **Interruptions**: the previous session's work was repeatedly preempted by Oracle-migration
   coordination. That is outside this journal's scope.

## 2. Standard experiment protocol

### 2.1 Before running: write the entry

Each experiment entry fixes, before any game is played:

- **Hypothesis**: one sentence about one change, with the decision measure it should move and
  in which direction.
- **Variant**: the subject-seat agent (`VARIANTS` in `scripts/science_bench.py`). The
  change sits behind a switch that is off by default, so the control does not change.
- **Bench and size**: the frozen bench (section 3) and the number of deals per opponent.
- **Decision rule**: the thresholds of section 2.3.

### 2.2 Measures

- **Unit**: one best-of-one game. A *deal* is (opponent, index). Its seed and starting player
  depend only on the deal, so every variant plays the same deals.
- **Outcome**: win = 1, draw (turn cap) = 0.5, loss = 0. Errors (timeouts, Engine failures) are
  counted and reported, never scored.
- **Win rate** per opponent and overall, with 95% Wilson intervals.
- **Paired difference** against the control: the mean of (variant − control) over shared deals,
  with a 95% normal interval, the number of better / worse / same deals, and an exact sign test
  (McNemar) on the discordant deals.
- **Divergence**: each game stores a hash of every subject decision. A deal whose two traces
  are identical cannot differ in result. The first differing decision shows where the variant
  acts.
- **Decision measures** per watched card (Brainstorm, Force of Will, Daze):
  - times offered at priority;
  - times cast;
  - casts on our own stack object;
  - casts on a cheap spell (mana value 1 or less) or an ability;
  - casts while the opponent had mana available.

  For Brainstorm:
  - the cards put back;
  - whether a fetchland was ready to shuffle them away;
  - whose turn it was.
- **Tempo and mulligans**: average game length in turns, mulligan rate, ms per decision.

### 2.3 Decision rule

Two gates, in order:

1. **Mechanism gate.** The predicted decision measure moves in the predicted direction on the
   bench. If it does not, the change does not do what it claims: discard (or fix and rerun as
   a new entry).
2. **Outcome gate** on the paired difference over all shared deals:
   - **keep, proven gain**: the interval's lower bound is above 0;
   - **keep, neutral**: the interval contains 0 and its lower bound is at or above −3 points.
     The mechanism is right and the play is no worse. This is the expected verdict for narrow
     fixes;
   - **extend**: the lower bound is below −3 points but the upper bound is above 0. Double the
     deals once, then decide;
   - **discard**: the upper bound is below 0, or the lower bound is still below −3 points after
     extending.

A kept switch becomes the default in its own pull request. The control is then replayed and
the bench's agent revision is bumped in this journal.

### 2.4 How many games

| Question | Design | Games for 80% power, 5% two-sided |
|---|---|---|
| Win-rate change of 10 points at 50% | independent samples | about 390 per arm |
| Win-rate change of 5 points at 50% | independent samples | about 1,570 per arm |
| Change of 5 points; 20% of deals end differently | paired deals | about 630 deals |
| Change of 5 points; 5% of deals end differently | paired deals | about 160 deals |
| Rate of a decision (for example Daze into open mana): from 40% to 0% | per decision | about 20 offers |

`games_needed()` in the bench computes these: the paired formula is n = (1.96 + 0.84)² × D / δ²,
where D is the share of deals whose results differ and δ the change to detect. A narrow fix that
changes few games is cheap to test paired, and costly to test any other way.

### 2.5 Pilot versus deck

- **Deck strength** is always measured with a constant pilot: the reference agent on both
  seats. A deck's win rate against a panel is then a property of the deck, given that pilot.
- **Pilot strength** is measured on fixed decks and fixed deals: a variant against the
  control, paired. This is every agent experiment in this journal.
- **Card value** is measured by changing one card in the deck (for example −1 Daze, +1 Ponder),
  with the pilot and the deals held fixed, paired against the unchanged deck. This waits until
  the pilot plays the card correctly. Otherwise the number would measure the pilot's mistake,
  not the card.
- **Mirror control**: the reference against itself with the same deck on both seats should win
  50% of the time. A significant gap measures the bias of the starting player, or of the seat.

## 3. Frozen bench `legacy-bench-v1`

| Role | Deck | Deck id | Main-deck hash | Watched cards |
|---|---|---|---|---|
| Subject | Dimir Tempo (26-12) | `localdeck-536c6f981a49` | `23825e843d0e596d` | 4 Brainstorm, 4 Force of Will, 4 Daze |
| Combo | Reanimator | `localdeck-1b5d20a30042` | `d141eea615353368` | — |
| Aggro | Eldrazi | `1a8e8160-dc8a-4698-b59b-6bcbdb6c034d` | `b784b17a0e2847cf` | — |
| Midrange | Maverick (26-12) | `localdeck-ba7eb0d042e0` | `6a78d368c5c3ecfe` | — |
| Control | Azorius Control (26-12) | `localdeck-a94f9c14032e` | `1eded5644a09eb12` | 4 Brainstorm, 4 Force of Will (and Spell Pierce) |

- **Deals**: seed = 20261215 + 1000 × index + opponent position (0 to 3). The subject starts on even
  indices. Best-of-one, opening hand 7, London mulligan with no free mulligan.
- **Limits**: a game reaching turn 25 is a draw; 600-second timeout per game; 4 games at
  once at most.
- **Pilots**: the opponent seat is always `ForgeReferenceAgent()` (balanced, temperature 0).
  The subject seat is the experiment's variant; `reference` is the control.
- **Environment**:
  - Engine `4402cd52`, built locally into a private server on its own port;
  - agent SDK `deepdeck-agent` 5e9b268 (Oct 3, 2026);
  - Learner code from this branch.
- **Deck lists**: compiled through the Engine from the local Learner snapshots by
  `science_bench.py prepare`. The hash is over the sorted main-deck card names, so a changed
  list is detected.

The first panel had Death & Taxes as the midrange deck. Its snapshot keeps all 95 cards in the
main deck, with no sideboard section, so it was replaced by Maverick before any game counted.

Commands (the work folder is on D:, outside the repository):

```sh
python scripts/science_bench.py prepare --deepdeck-root <Learner folder> --work <work> --engine-url http://127.0.0.1:8811
python scripts/science_bench.py run --work <work> --engine-url http://127.0.0.1:8811 --variant reference --games 25
python scripts/science_bench.py run --work <work> --engine-url http://127.0.0.1:8811 --variant soft-counter --games 25
python scripts/science_bench.py report --work <work> --variant soft-counter --against reference
```

## 4. Experiments

<!-- results are appended below -->

### E0 — Control and reproducibility (2026-12-15)

- **Hypothesis**: the bench is deterministic. Replaying a deal with the same agents gives the
  same decisions and the same result, so variants can be compared deal by deal.
- **Run**:
  - `reference`: 25 deals per opponent, 100 games, 0 errors;
  - `reference.replay`: the first 5 deals per opponent again, 20 games.
- **Reproducibility**: 20 of 20 replayed deals have the same result and the same hash for every
  subject decision. **Kept**: from here on, a deal where the two traces are identical cannot
  differ, and the paired comparison is exact.
- **Baseline** (Dimir Tempo piloted by the reference):

  | Opponent | Games | Score | Win rate (95% CI) | Draws (turn 25) | Avg. turns |
  |---|---|---|---|---|---|
  | All | 100 | 52 | 52% (42–62) | 16 | 16.5 |
  | Eldrazi Aggro | 25 | 9 | 36% (20–56) | 2 | 14.6 |
  | Maverick | 25 | 10.5 | 42% (25–61) | 1 | 16.7 |
  | Reanimator | 25 | 16.5 | 66% (46–81) | 1 | 13.7 |
  | UWx Control | 25 | 16 | 64% (45–80) | 12 | 20.8 |

  The mulligan rate is 13% and the subject spends about 20 ms per decision.
- **How the reference plays the watched cards** (100 games):
  - **Brainstorm** is cast 81 times out of 97 priority offers, always on our own turn.
    - 67 of the 79 resolutions come in our upkeep or draw step, before the land drop.
    - None comes at the end of the opponent's turn.
    - None has a fetchland on the battlefield ready to shuffle the cards put back.
    - A fetchland is put back in 35 of 79 resolutions (44%).
    - A land is put back while lands in play plus lands kept stay under three in 44 of 79 (56%).
  - **Force of Will** is cast 62 times out of 220 offers.
    - 9 casts go on top of our own Daze, at the spell Daze already targets: two cards spent
      where one sufficed.
    - 21 casts go at a spell of mana value 1 or less, or at an ability.
  - **Daze** is cast 95 times out of 248 offers.
    - 42 casts come while the opponent has an untapped land. This counts fetchlands too, so it is
      an upper bound.
    - The exact count, mana the opponent can pay with, is only in the replayed deals: 12 of 22
      casts (55%).
- **Diagnosis**: the agent treats Daze as a hard counter. Its Brainstorm put-back keeps the
  cards it values *least* in hand: the generic selection branch reads a choice as "take the
  best", and the IR chain (`chooseCards` → `chooseOrder` → `moveCards` to the top of the
  library) was not followed. These are E1 and E2.

### E1 — Daze is no counter when they can pay (2026-12-15)

- **Hypothesis**: a "counter unless its controller pays {N}" spell, read from the IR, is held
  when the opponent can pay N with untapped mana sources. Daze casts into payable mana fall to
  near zero, and the paired win rate is no worse.
  - The IR shape is a `tryPayCost` of mana by the controller of the chosen target, followed by
    a counter.
  - Mana sources are lands with a basic land type or a mana ability. Fetchlands do not count.
- **Variant**: `soft-counter` (`ForgeReferenceAgent(soft_counters=True)`). The switch is in
  `stack_threat.soft_counter_tax` and `payable_mana`, and in `WeightedDecisionGraph(soft_counters=...)`:
  −320 to the counter, the same weight as an uncounterable target.
- **Bench**: `legacy-bench-v1`, the same 100 deals as E0.
- **Mechanism gate: passed.**
  - Daze casts into payable mana fall from 55% (12 of 22, control replay) to 3% (2 of 74).
  - Against any untapped land (the upper bound) they fall from 44% (42 of 95) to 7% (5 of 74).
  - Daze is cast 74 times instead of 95.
- **Outcome**:
  - 27 of the 100 deals diverge from the control; most are against UWx Control (15).
  - Paired difference: **+2.0 points, 95% CI −1.7 to +5.7**, with 4 better, 1 worse and 95
    the same (sign test p = 0.38).
  - Win rate 54% (44–63) against 52% (42–62).
- **Decision: keep (neutral).** The mechanism works and the play is no worse: the lower bound
  of −1.7 is above −3. The switch is to become the default in its own pull request.

### E2 — Brainstorm puts back what is worth least in hand (2026-12-15)

- **Hypothesis**: when a selection moves cards from our hand to the top of our library (read
  from the IR, through `chooseOrder` when the order is chosen separately), putting back the
  cards worth least in hand (`ZoneValuer.in_hand`) stops Brainstorm from putting back its
  lands and fetchlands.
  - A card whose permanent ability shuffles our library (`shuffleZone` of the library: a
    fetchland) is worth one fresh draw more, since it turns the put-back cards into new draws.
  - Prediction: fetchlands put back and lands put back while short both fall; the paired win
    rate is no worse.
- **Variant**: `put-back` (`ForgeReferenceAgent(put_back_equity=True)`). The switch is in
  `_puts_hand_on_library_top` and `_shuffles_our_library`. The resolving Brainstorm has left
  the stack, so it is read from the decision's `sourceCard`.
- **Bench**: `legacy-bench-v1`, the same 100 deals as E0.
- **Mechanism gate: passed.**

  | Measure | Control | `put-back` |
  |---|---|---|
  | Resolutions where a fetchland went back | 35 / 79 (44%) | 13 / 82 (16%) |
  | Resolutions where a land went back although lands in play plus lands kept stay under three | 44 / 79 (56%) | 20 / 82 (24%) |
- **Outcome**:
  - 43 of the 100 deals diverge from the control, at a median of decision 12.
  - Paired difference: **+1.0 point, 95% CI −2.7 to +4.7**, with 3 better, 2 worse and 95 the
    same (sign test p = 1.0).
  - Win rate 53% (43–63) against 52% (42–62).
- **Decision: keep (neutral).** The lower bound of −2.7 is above −3.
- **What it still gets wrong**:
  - It now puts back Force of Will (21 times) and Daze (21 times) most often. `ZoneValuer`
    values a counterspell in hand at almost nothing when the opponent shows no threat, which is
    the "interaction is worth zero without an opponent model" gap of the direction report.
  - Brainstorm is still cast in our upkeep or draw step (71 of 82) and never at the end of the
    opponent's turn, nor with a fetchland ready.

### What E0 to E2 say about measurement

- **Decisions change far more often than results.** E1 changes the play in 27 of 100 deals,
  and E2 in 43 of 100. Yet only 5 deals in each end with a different result.
- At that discordance (D ≈ 0.05), proving a 2-point gain takes about 2.8² × 0.05 / 0.02² ≈ 980
  paired deals. A 5-point gain takes about 160.
- So narrow fixes are judged by their decision measure, with the outcome gate as a guard
  against harm. Win-rate claims wait for stacked fixes, or for bigger runs once the Engine is
  faster.

### Next experiments (in order)

1. **E3 — make E1 and E2 the default** in their own pull request. Replay the bench with both
   switches on: this is the new control (`legacy-bench-v1`, agent revision 2). Gate: the paired
   difference of the two together against revision 1 has its lower bound at or above −3 points.
2. **E4 — Force of Will does not double a counter.** Hold Force of Will when our own
   unanswered counter already targets the same spell and the opponent cannot pay or answer it
   (9 of 62 Force casts in E0). Decision measure: Force casts on top of our own Daze, expected
   to reach 0.
3. **E5 — counter reserve in hand.** Value a counterspell in hand by the opponent's remaining
   threats (their deck's playbook pieces), so that Brainstorm stops putting Force of Will back.
   Decision measure: Force of Will and Daze put back by Brainstorm.
4. **E6 — Brainstorm timing.** Cast Brainstorm at the end of the opponent's turn, or with a
   shuffle ready, unless it is needed now. Decision measure: share cast in our upkeep or draw
   step (about 85% today).
5. **Measurement**: run the mirror control (Dimir Tempo against itself) to measure the
   starting-player bias, and add the swap-one-card tool (−1 Daze, +1 Ponder) once E4 to E6 have
   made the pilot play the card correctly.

# Science journal: deck measurement and agent play

This journal records every experiment on deck strength and agent play, failures included.
Each entry states its hypothesis, its bench, its numbers with 95% intervals and its decision
(keep or discard). The bench and the protocol below stay fixed: a change to either is a new
version, never an edit in place.

The bench code is `scripts/science_bench.py`. Its raw results (JSONL, one game per line) stay
outside the repository, in the bench's work folder.

## Guiding principle

> Magic is Turing-complete, but as we restrict ourselves to one precise matchup at a time, that
> gives us more power to predict the outcome of a match, the strong cards and the weak cards.
> — the user

Consequences for every model in this journal:

- models are built **per matchup**, from regimes and local simplifications, not for Magic in
  general;
- **a card's value is relative to the matchup**;
- the **gap between a model's prediction and paired Engine matches is a discovery tool**: a
  large gap points at a missing regime or interaction. Every matchup sheet reports that gap.

**Match experiments are paused.** The protocol, the frozen bench and entries E0 to E2 below stay
as they are, and nothing is thrown away. Full matches come back only at the end, to confirm
what positions, unit tests and fast models have already shown. The Engine stays the authority
on rules: a card it does not know is noted and worked around, never patched here.

## Regime grid (validated by the user)

Players feel the state of a game ("this is a race", "the board is stalled, whoever finds the
removal wins") and change their short-term goal to match. The grid turns that feeling into
quantities and regimes that can be computed and checked.

### Base quantities (m = me, a = the opponent)

| Symbol | Meaning | Status |
|---|---|---|
| **D** | Damage per turn against the opponent's best blocks: the value of a small min-max game, attackers against blocks | built (`combat_game.best_blocks`, `combat_clock`) |
| **T = ⌈V_opp / D⌉** | The clock in turns. V = 20 in a duel, 120 against three Commander opponents. T = ∞ when D = 0 | built; simulated turn by turn (trades, chump blocks) |
| **k, P_combo(t)** | Distance to a known winning line, and the chance to assemble it within t turns, tutors included | k from `find_loops` pieces in play; P_combo to do |
| **P_answer = 1 − C(N−a, n) / C(N, n)** | Chance to draw one of a answers in n draws, before dying | built (`combat_game.p_answer`) |
| **R** | Resource differential: hand, useful permanents, mana | to do |
| **M** | Available mana against the costs in hand | to do |

### Regimes

| Regime | Definition in the grid | Status |
|---|---|---|
| **Race** | T_m and T_a both finite, with who plays first counted; attack and defense coupled (below) | built: `open_race`, `contested_race`, `coupled_race` |
| **Stall** | The combat game is worth ≤ 0 for both sides | built: `ground_stall` (D = 0 both ways) |
| **Lock / race to the answer** | D = 0 because of one specific permanent; the value is exactly P_answer before T_a | built for creature walls: `lock`; non-creature locks (Ensnaring Bridge, Moat) need their IR read |
| **Combo imminent** | P_combo(1 or 2 turns) above a threshold | built on pieces in play (k ≤ 1); P_combo to do |
| **Attrition** | Both clocks beyond a horizon H; R decides | built on empty boards; R to do |
| **Mana problem** | Shortage or flood | odds per deck built (`deck_profile`); in-game detector to do |

**Card score** = Σ over regimes of P(regime) × the card's effect (on T, P_answer, P_combo or R),
with the explanation in plain words.

### The user's additions

1. **Forced defense.** A side can win the exchanges and still have too little life to attack
   without keeping enough blockers for every enemy creature. The counterattack clock is T_a
   recomputed with my attackers tapped: attackers stay tapped through the opponent's next turn
   unless they have vigilance. **Forced defense** = every profitable attack makes T_a ≤ 1, while
   staying home does not. The race regime includes this coupling. *Built*: `forced_defense`,
   `coupled_race`, regime `forced_defense`.
2. **Several ways to win.** The opponent can ignore combat and play only its combo. The
   effective clock is the minimum over paths: combat, combo, burn, mill… The regime follows each
   player's fastest path. *Built*: `side_clocks` (combat, repeated damage to every opponent,
   combo given by the caller); mill and poison to do.
3. **Structural weaknesses.** Few lands make a deck weak to Wasteland and land destruction, and
   not only by slowing the plan: **every later draw goes dead** for lack of mana.
   - **Mana resilience**: the chance of a mana shortage, from land density, basics, the
     opponent's land destruction count and draws;
   - its cost: the share of future draws that go dead;
   - more generally a **vulnerability profile** per deck: mana, graveyard (graveyard hate), a
     single way to win…

   *Built* from the composition alone: `deck_profile.profile_deck` (below, "Deck profiles").
4. **Rational matchups.** For a pair of decks:
   - the distribution of each side's clocks;
   - the probability of each regime;
   - **who should be the aggressor** ("who's the beatdown?"): the side whose clock wins the
     comparison and whose R loses the attrition;
   - the **key cards** of the matchup: those with the largest effect on the likely regimes;
   - cross vulnerabilities (my Wastelands against their mana base).

   The deliverable is an explainable, numbered **matchup sheet**, checked afterwards by paired
   matches, with the model-versus-Engine gap reported.

### Control decks: an economy of threats and answers

- **Coverage matrix**: each kind of enemy threat (creature, ritual or combo, enchantment or
  artifact, planeswalker, spell on the stack) is covered by some kinds of answer (counter,
  targeted removal, sweeper, discard, graveyard hate).
- **Coverage probability on turn t**: the chance to hold a fitting answer *and* the mana for it
  when the threat lands (hypergeometric, with draws and card filtering).
- **Card balance**: what an answer returns in cards (1 for 1, 2 for 1 with a sweeper) against
  the tempo it costs.
- **Control's win condition**: cover the threats until the opponent runs out (attrition, R),
  then win with a finisher.

The **control** regime exists while coverage holds. It breaks on an uncovered threat or a mana
lag.

### A model of ideal deck proportions

Players set the number of lands, threats, answers by kind, card draw and counters by feel. The
goal is to find simplifications that give the ideal proportions per archetype (aggro, control,
combo, tempo, midrange), or at least for one matchup.

- A **fast simplified model without the Engine**: a Markov chain or an abstract simulation whose
  state is (clocks, mana, hand by card kind, threats in play).
- Cards reduced to their kinds and their effects on clocks, P_answer, P_combo and R.
- Then an **optimisation of the proportions** by kind, to maximise the chance to win against one
  opponent or a weighted metagame.
- **Precedent to recover first**: the hypergeometric count of lands and coloured sources is a
  special case of this model; the model must reproduce its known results before anything else.

Deliverables, after the matchup sheets:

- the **marginal value curve of each kind** (what the 9th answer is worth against the 10th
  threat);
- the optimal proportions per archetype and per matchup;
- the comparison with the real Legacy lists of the bench, with the gaps explained in plain
  words;
- the key predictions validated by paired Engine matches.

### Reuse, options, timing

1. **Card reuse** (flashback, blink, return from the graveyard, copies): the number of
   **effective uses** of a card, u ≥ 1, from the engines in the deck. R counts uses, not cards.
   A reuse synergy multiplies the value of the cards it touches; it is the basis of value
   engines (Zaffai, blink) and of attrition. Graveyard hate brings u back to 1: a vulnerability
   for the profile.
2. **Option advantage**: having more useful choices than the opponent. Its measure is the
   **option value**: the expected maximum over the available options minus the maximum of the
   expectations, over the likely future states. A simple first indicator: the number of
   distinct relevant actions per turn for each player, counting only actions that change the
   regime or the clocks.
3. **Timing and information**: acting in response rather than at sorcery speed. The **value of
   information** is the value of acting after seeing the opponent's action minus the value of
   acting before. Sub-cases:
   - flash and instants at the end of the opponent's turn;
   - open mana that threatens a counter, bluff included (the opponent plays around a
     distribution);
   - priority in response on the stack.

   The timing advantage is the share of my decisions taken with more information than the
   opponent.

These come after the matchup sheets and the proportions model, unless one is needed earlier.
Reuse is: the Zaffai diagnostic needs it.

### Order of work

1. Combat game with the counterattack (attack-defense coupling). **Done.**
2. Multi-path clocks. **Done** for combat, repeated damage and combo pieces in play; mill,
   poison and P_combo to do.
3. Regime detectors on built positions, with tests. **Done** for race, forced defense, stall,
   lock, waiting for an answer, combo imminent, value engine, attrition, development.
4. Mana resilience and the vulnerability profile, from the composition alone (fast, no match).
   **Done**: `deck_profile.py`, 6/6 decks profiled with a plain sentence.
5. Matchup sheets for the bench decks, with the model-versus-Engine gap. **Done**:
   `matchup_sheet.py`, 4 sheets in `docs/science-matchups.md`; gap within the Engine interval in
   2 of 4.
6. Card scores weighted by regime, and regime-conditioned objectives in the agent's graph (in a
   stall, draw and search before pressure).
   **Done for the scores** (`regime_scores.py`, 5/6 decks); the objectives in the agent's graph
   are to do.
7. The ideal-proportions model (control economy included).
8. Reuse (earlier for Zaffai), option value, value of information.

The Zaffai work carried over from the first round (spell engines as lines, token copies, bounded
loops such as blink or recursion with a mana cost, Zaffai's free cast, a phase plan, the deck
diagnostic) is done alongside steps 4 and 8. Full matches only confirm, starting with a replay
of the E0 control (agent revision 2).

### Combat game: what is built (`src/deepdeck_examples/combat_game.py`)

- **Exchanges** read first strike, double strike, deathtouch, trample and indestructible.
- **Best blocks**: an exact assignment by dynamic programming. The defender first takes the
  blocks that cost nothing (the blocker survives, or it kills the attacker), taking the most
  damage off and then the best trades. Chump blocks come in only when the damage would be
  lethal.
- **D and T**: the attacker picks, each turn, the attack with the most damage among those that
  lose no material (or are lethal); trades and chumps change the boards from turn to turn. D
  leaves chump blocks out: they delay the clock once, they do not slow it.
- **Counterattack and forced defense**: every attack subset is tried up to 7 attackers, then
  nested subsets. The counterattack is the opponent's all-out attack against the creatures left
  home (vigilant attackers included).
- **Coupled race**: both sides attack in turn, each holding back what it needs not to die; the
  winner depends on who starts.
- **Multi-path clocks**: combat, repeated damage to every opponent (Guttersnipe counts ×3 at a
  Commander table), combo.
- Named simplifications: one blocker per attacker (menace counts as unblockable), no pump or
  combat tricks, no summoning sickness, greedy attack choice per turn, opponents' creatures and
  life pooled at a multiplayer table.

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

Ten regimes. "C" marks a transition combat causes.

| Regime | Short-term goal | Cards it raises | Cards it lowers | Enters when | Leaves when |
|---|---|---|---|---|---|
| Development | Land drops, mana, card flow; no threat matters yet | land, ramp, card flow, cheap threat | removal, counter | the game starts | a creature or engine lands; a turn passes on empty boards |
| Open race | Deal damage faster than you take it | threat, haste, evasion, burn, blocker removal | card flow, slow value | attackers outnumber or outsize blockers (C) | blockers absorb most damage (C); a side dies (C) |
| Race through blockers | Win the exchanges, remove the key blocker | removal, evasion, pump, bigger threat | small ground creature | blockers arrive, some damage still gets through (C) | the last attacker is walled (C); the blockers fall (C) |
| Forced defense | Hold the ground until an attack is safe | blocker, life gain, removal, fog, vigilance | haste, card flow | our life falls below what our home blockers protect (C) | a removal or new blocker makes an attack safe; their attackers die in blocks (C) |
| Lock | Race to an answer to the one permanent that walls us | piece removal, search, card draw, evasion | ground creature, slow value | a blocker or lock piece walls every attacker (C) | the piece is removed; we find a way around it |
| Ground stall | First to find a breaker wins | **card draw, search**, removal, evasion, alternate win | ground creature, cheap threat | both sides' attackers are walled (C) | an evasive threat, a removal or a mass pump breaks the wall (C) |
| Waiting for an answer | Find the specific answer, buy time | removal, search, card draw, chump blocker, life gain | slow value, own threat | an evasive or oversized threat hits us (C); a lock resolves | the threat is answered; we race it after all (C) |
| Combo imminent | The combo side assembles and protects; the other disrupts now | counter, discard, piece removal, protection, search | threat, slow value | the last piece but one lands | a piece is answered; the combo resolves |
| Value engine | Feed the engine, or remove it or race it | engine fuel, protection, engine removal | one-shot value | a repeating engine resolves | the engine is removed; a race starts (C) |
| Attrition | Card advantage and sticky threats decide | card advantage, resilient threat, two-for-one | narrow answer | both boards traded off or swept (C) | a threat sticks |

Combat causes 15 of the 29 transitions.

**Combat fix that came with it.** `combat_keywords` in `strategic_graph.py` ignored keywords
printed on one line (`keywordAbilityGroup`): Griselbrand had no flying or lifelink, and Reality
Smasher no trample or haste. The fix changes the reference agent everywhere, so **any later
bench run must replay the E0 control first** (agent revision 2) before it is compared with
E0 to E2.

### Regime detector: order and results

Order of checks:

1. combo imminent;
2. waiting for an answer, from each side's **fastest path**, with initiative (on equal clocks
   the side whose turn it is strikes first);
3. forced defense (us, then them);
4. race (open if every racing side pushes at least half its power, else contested; the
   sentence gives the coupled-race winner);
5. value engine;
6. stall (D = 0 both ways);
7. lock (one side walled by one permanent);
8. development (rounds 1–2);
9. attrition (empty boards).

With `answers` and `library`, the waiting-for-an-answer and lock sentences give P_answer.

| KPI | Value |
|---|---|
| Regimes with a tested detector | **10 / 10** |
| Annotated positions classified right (regime and side) | **24 / 24** (`tests/test_regimes.py`) |
| Combat-game unit tests | 6 (`tests/test_combat_game.py`), including P_answer against the classic 4-of in 7 cards from 60 (39.95%) |
| Decks with a regime profile and explained card scores | 5 / 6 (see "Card scores weighted by regime") |

The 24 positions cover every regime, both sides where it applies, a Commander table, the Zaffai
table with Talrand, initiative on equal clocks and a walled Guttersnipe that kills through its
triggers. Sample sentences:

- *Attacking with 3 Bear 3/3 would deal 9, but their counterattack of 8 would then kill us at 4
  life: we keep blockers home until a removal or a new blocker makes the attack safe.*
- *Their Guttersnipe deals 2 to each opponent per spell, killing us in 2 turns, while our clock
  needs 8 turns: we need an answer, and cards that find one are worth more.*
- *Their Bear 0/5 Defender stops every attack we have; without it 3 would get through. The game
  is a race to an answer before their clock (in 20 turns). We have 93% to draw one of our 4
  answers in the 19 draws before then.*

These positions were built by the person who wrote the detector: 24/24 shows the detector does
what its rules say, not that it agrees with players. A real accuracy figure needs positions
from replays, annotated before the detector sees them.

### Deck profiles from composition (`src/deepdeck_examples/deck_profile.py`)

Grid step 4. No match and no Engine: exact hypergeometric odds over the decklist, each card read
from its Engine IR. All six decks are profiled in under a second.

**Quantities.**

- **Land kinds**: the mana a land adds (0, 1 or 2: Ancient Tomb, Eldrazi Temple), whether
  Wasteland can hit it (a basic, or a fetch that can find one of the deck's basics, is safe),
  whether it is a fetch (a Stifle target).
- **K, the key mana**: the 95th percentile of the cheapest way to cast each spell copy (hard
  cost, alternative cost, delve, miracle, an ability from hand), among copies costing at most 6.
  Bigger cards are meant to be cheated in and counted as such.
- **Mana on turn t**: one land a turn, best lands first; 7 cards plus one a turn, the first draw
  skipped on the play. The odds are exact sums over the multivariate hypergeometric law of the
  lands seen.
- **Land disruption**: P(K mana by turn K + 1) after one hit. Wasteland destroys the best
  nonbasic land in play; Rishadan Port taps the best land; Daze asks for one more mana; Stifle
  counters one fetch. The baseline is the same odds untouched (column "K by K+1").
- **Surplus lands**: the lands beyond K + 1 among the first 12 cards (turn 6 on the play).
- **Ways to win**: combat (creatures cast normally, evasive ones), reanimation (spells that move
  a card from a graveyard onto the battlefield, and the creatures above 6 mana they target),
  tokens, planeswalkers, repeated damage, burn spells, an alternative win (`winGame` in the IR).

**Validation**: the land odds of an all-basic deck equal the closed-form hypergeometric sums
(24 lands in 60, 3 lands by turn 3 on the play and on the draw; 17 in 40, 2 in the opening
seven). This is the precedent the ideal-proportions model must recover first (step 7).
`tests/test_deck_profile.py` also checks the land kinds, cheapest costs and ways to win on the
IR of real cards (Polluted Delta, Ancient Tomb, Force of Will, Daze, Murktide Regent, Simian
Spirit Guide, Reanimate, Goryo's Vengeance, Griselbrand).

| Deck | Lands (fetch/basic/2-mana) | K | K on turn K | K by K+1 | Wasteland | Port | Daze | Stifle | Stuck <2 on T2 | Surplus lands | Ways to win |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Dimir Tempo | 18 (8/3/0) | 2 | 76% | 83% | 65% | 55% | 55% | 63% | 24% | 8% | combat 16 |
| Reanimator | 14 (8/2/0) | 2 | 59% | 67% | 50% | 34% | 34% | 39% | 41% | 3% | reanimate: 12 spells for 11 targets; combat 8 |
| Eldrazi Aggro | 24 (0/0/10) | 5 | 68% | 75% | 44% | 44% | 60% | 75% | 9% | 2% | combat 21, tokens 8 |
| Maverick | 21 (8/1/0) | 3 | 68% | 76% | 51% | 49% | 49% | 55% | 15% | 6% | combat 25, tokens 4, 1 planeswalker |
| UWx Control | 20 (8/5/0) | 3 | 64% | 72% | 51% | 44% | 44% | 50% | 18% | 5% | Jace's alternative win, 3 planeswalkers, Entreat |
| Zaffai (Commander, 99 + 1) | 29 (2/21/1) | 6 | 12% | 17% | 6% | 4% | 6% | 13% | 25% | 0% | combat 22, tokens 11, Guttersnipe ×3, burn 5 |

**What the numbers say, in plain words.**

- **Eldrazi Aggro is the deck Wasteland hurts most**: 10 of its 24 lands make 2 mana and none is
  basic, so one Wasteland on a Temple or a Tomb takes its 5-mana turn from 75% to 44%. Stifle
  does nothing to it (no fetch). Players know this; the profile finds it from the list alone.
- **Reanimator runs the fewest lands (14)** and misses 2 mana on turn 2 from lands alone 41% of
  the time; its 4 Lotus Petals and 4 Dark Rituals fill that gap and are not in the odds, so this
  is an upper bound on its risk. A Port or a Daze cuts it to 34%; 16 of its cards feed on the
  graveyard, its other structural weakness.
- **Dimir Tempo** can fetch basics (11 of 18 lands are Wasteland-safe), yet Wasteland still
  costs it 18 points: its own Wastelands and its duals are the lands in play. Its cheap curve
  (K = 2) keeps surplus lands at 8% of its first 12 cards.
- **Maverick** has a single basic: Wasteland costs it 25 points, the most after Eldrazi. Its 6
  mana creatures are not counted, so its real odds are higher.
- **UWx Control** has no creature: it wins through Jace, Wielder of Mysteries, two other
  planeswalkers and Entreat the Angels. Few ways to win is its structural weakness (an answer to
  Jace or a counter war on it).
- **Zaffai** reaches 6 mana on turn 6 from lands only 12% of the time (29 lands for a deck that
  wants 6). Its 3 rocks, 2 rituals and many cantrips are not counted, but this already points to
  the **mana problem** regime as the first thing the Zaffai diagnostic must measure.

Sample sentence (generated, `describe`):

- *Eldrazi Aggro plays 24 lands (10 lands making 2 mana, 3 making none) for spells that need up
  to 5 mana: on the play it has 5 mana on turn 5 in 68% of games (10 one-shot mana spells not
  counted). Against a Wasteland it still has 5 mana by turn 6 in 44% of games, its worst land
  disruption (untouched: 75%); 2% of its first 12 cards are surplus lands. It wins by combat
  (21 creatures, 7 evasive) and tokens (8 cards).*

| KPI | Value |
|---|---|
| Bench decks with a profile and a plain sentence | **6 / 6** |
| Hypergeometric precedents recovered exactly | 3 / 3 (`tests/test_deck_profile.py`) |

**Limits, named.** No mulligan. No card draw or selection: Brainstorm and Ponder find lands the
odds do not see, so cantrip decks look worse than they are. Mana creatures, rocks, one-shot
mana and lands entering tapped are counted and named, not in the odds. `{C}` costs count as
generic. Each disruption hits once and early, and we play our best lands first without hiding
them from Wasteland. The Animate Dead IR in the test fixture is older than the bench's (a static
ability only); the bench cache reads it as reanimation.

### Matchup sheets (`src/deepdeck_examples/matchup_sheet.py`)

Grid step 5. One sheet per bench matchup, Dimir Tempo against each opponent, with Dimir on the
play and on the draw. Every number is computed without the Engine but the last column.

- **Clocks**: each side's lethal curve from the effect-graph matchup report, P(its lines kill by
  its turn t ≤ 10). The opponent's removal, counters and locks are already applied.
- **The race**: both kill turns are drawn independently from the two curves. The side that kills
  first wins; on equal turns the side on the play kills first. If neither kills by turn 10, the
  game is the **late game**, counted as a coin flip. Model score = P(Dimir kills first) +
  P(late) / 2.
- **The beatdown** is the side that kills first more often.
- **Regime weights**:
  - combo imminent: P(the combo side's best line is online by its turn 3);
  - race and attrition: the rest, split in the race's proportions.
- **Key cards** come from the report's card values, each with its reason.
- **Cross vulnerabilities**: for each disruption a deck carries (read from the IR:
  `deck_profile.disruptor_kind`), the chance to hold one by turn 2, times what one hit costs the
  victim according to its deck profile.
- **The gap** is the model score minus the score of the E0 control (25 paired games per
  opponent, a draw counting half), with the Engine's 95% interval (Wilson).

| Opponent | P(Dimir kills first) | P(they kill first) | P(late game) | Model score | Engine score [95%] | Gap | Inside |
|---|---|---|---|---|---|---|---|
| Reanimator (combo) | 49% | 10% | 41% | 70% | 66% [46–81] | +4 | yes |
| Eldrazi Aggro | 29% | 16% | 55% | 57% | 36% [20–55] | +21 | no |
| Maverick | 28% | 1% | 71% | 63% | 42% [25–61] | +21 | no |
| UWx Control | 31% | 0% | 69% | 66% | 64% [45–80] | +2 | yes |

**What the gap says.** The model is right where the coin flip on the late game is right. Reading
the Engine score backwards gives the share of late games Dimir actually takes: (Engine score −
P(Dimir kills first)) / P(late).

| Opponent | Late games Dimir takes (implied) |
|---|---|
| Reanimator | 41% |
| UWx Control | 47% |
| Maverick | 20% |
| Eldrazi Aggro | 13% |

Against the two creature decks, Dimir loses four late games in five. Players say the same: a
tempo deck with one threat at a time loses the long game to a deck with more and bigger
threats. The missing quantity is **R**, the attrition balance (threats left, card advantage),
which the grid already names. The model also barely sees Maverick's clock (1%): its lines are
single threats, while Maverick wins by adding many small creatures, which the combat game reads
on a board but the effect-graph lines do not.

**Other readings**:

- Daze is the disruption that hurts Reanimator most: with 14 lands and a 2-mana plan, one Daze
  costs it 33 points of having 2 mana by turn 3.
- Dimir's Wastelands cost Eldrazi 32 points (its 2-mana lands), and Eldrazi's and Maverick's
  Wastelands cost Dimir 18.
- Dimir is the beatdown in all four matchups.

| KPI | Value |
|---|---|
| Bench matchups with a sheet | **4 / 4** (`docs/science-matchups.md`) |
| Model within the Engine's 95% interval | **2 / 4** (Reanimator, UWx) |
| Mean absolute gap | 12 points |

**Limits, named.**

- The clocks are independent: no blocking between the two clocks.
- The late game is a coin flip: this is the bias found above.
- The combo regime uses the combo line's curve before interaction.
- The Engine score is from agent revision 1, before the `combat_keywords` fix, and each matchup
  has 25 games, so the intervals are wide (±18 points).
- Zaffai has no Commander opponent on the bench, so it has no sheet.

### Card scores weighted by regime (`src/deepdeck_examples/regime_scores.py`)

Grid step 6. Score = Σ over regimes P(regime) × effect, each effect in points of win chance from
the report's card rows:

- **combo imminent**: for the side facing the combo, the points of the combo plan the card cuts
  by turn 3; for the combo side, the points of its own plan its copies carry by turn 3;
- **race**: the points of our plan the card carries early, plus its shift of our lethal turn
  (0.05 per turn), plus the points of the opponent's win chance it removes;
- **attrition**: the points of the opponent's win chance it removes, plus the cards it gains in
  its exchange (0.05 per card).

Every score prints its terms, for example *Fatal Push: 22.6 pts = combo 18% × 19.5 + race 49%
× 23.3 + late game 33% × 23.3* (against Reanimator). The scores and the moves against the plain
report ranking are in `docs/science-matchups.md`. What the weights change:

- **Against Maverick and UWx** (70% late game), cards that answer threats or gain cards move up,
  and fetchlands move down. For Maverick: Grist (17th to 6th), Karakas (8th to 3rd),
  Prismatic Ending (10th to 5th). For Dimir against UWx: Wasteland (9th to 5th), Fatal Push
  (11th to 7th).
- **Against Reanimator** (18% combo imminent), Force of Will gains from the combo term, and
  Reanimator's big targets (Griselbrand, Atraxa) move up three to five places. Orcish Bowmasters
  moves from 9th to 5th for Dimir.
- **Fatal Push** leads Dimir's scores against Reanimator, Eldrazi and Maverick, both plain and
  weighted. Against UWx, which has no creature, Death's Shadow leads instead (9.6 points, all
  from the race).

| KPI | Value |
|---|---|
| Decks with explained card scores in at least one matchup | **5 / 6** (Dimir in 4, each opponent in 1; Zaffai has no bench opponent) |
| Card-score unit tests | 2 (`tests/test_regime_scores.py`) |

**Limits, named.**

- The conversions of turns and cards into points (0.05 each) are assumptions to calibrate against
  the Engine.
- The regime weights inherit the late-game bias of the sheets.
- The regime-conditioned objectives in the agent's graph (in a stall, draw and search before
  pressure) are not done: the scores are not used by any agent yet.

### Fast comparator: dependency, fragility, cross hits (`dependency.py`, `comparator.py`)

User's long-term goal: compare our deck to several metagame decks quickly and in depth, to
explain in videos why a deck is good or not. Example from the user: removing a key piece from
the opponent's deck is very good against combo, but against tempo there is so much redundancy
that it is not effective.

**Dependency profile** (`dependency.py`). A deck's ways to win are **paths** made of **roles**,
sets of interchangeable cards:

- combat: the creatures it casts, power 2 or more;
- reanimation: a reanimation spell plus a creature too big to cast;
- combo: the free loops `find_loops` finds. Two cards share a role when swapping one for the
  other in a loop gives another loop (Splinter Twin / Kiki-Jiki; Deceiver Exarch / Pestermite);
- alternative win: a card that says "you win the game".

A path is **assembled by turn t** when every role has its pieces among the cards seen, tutors
filling the gaps (exact multivariate hypergeometric). **Fragility** = the share of that chance
one answer removes, when the answer hits the role that hurts most. **Naming a card** removes
every copy of the worst card.

**Comparator** (`comparator.py`, `scripts/science_compare.py`). For each opponent, from the lists
alone:

- regime outlook;
- both sides' paths;
- what each kind of our answers (creature removal, counterspells, hand disruption, graveyard
  hate, cards that name a card) really takes from their main path, and the reverse;
- our land disruption against their mana base (the deck profiles);
- Maze of Ith against their combat path;
- the sideboard answers apart.

A hit is **strong** when it leaves at most 60% of the path and **weak** at 85% or more. "Low
value here" lists our answers that barely touch them. Answers are read from the IR. The output
is in `docs/science-comparator.md`.

**Golden cases** (`tests/test_comparator.py`, on the real IR of the test fixture):

| Case | The comparator finds | Verdict |
|---|---|---|
| Removing a key piece (Surgical Extraction) against combo vs tempo | Twin: naming Splinter Twin takes the combo from 41% to 12% by turn 3 (fragility 0.74). Twelve interchangeable threats: naming one leaves 81% of 89% (fragility 0.35) | strong vs combo, weak vs tempo ✔ |
| Same, on the bench | Surgical as graveyard hate cuts Reanimator from 75% to 44% (strong). As a named card it only leaves Eldrazi at 97% of 99% and Maverick at 95% of 98% (weak) | ✔ |
| 40-land deck against Wasteland and Stifle | One Wasteland or Stifle moves its key mana by turn 3 by under 1 point (weak). One Wasteland costs a 2-mana-land deck over 25 points (bench Eldrazi: 75% → 44%, strong) | ✔ |
| Maze of Ith against aggression | A lone Reality Smasher never connects (`clock_under_maze`: lock), four bears still kill. Against a deck of six big creatures the clock is off in 62% of games by turn 4 (strong); against 32 bears in 0.3% (weak) | ✔ |

Hand disruption ("Chancellor" in the user's example, read here as Thoughtseize-type discard) is
the same "one answer" hit. Against the bench: Thoughtseize hits Twin's combo hard (strong) but
leaves Eldrazi's 21 threats at 90% (weak).

| KPI | Value |
|---|---|
| Time to compare our deck to 6 decks (4 bench, 2 built from real IR), reading included | **1.6 s**, no Engine, no match |
| Golden cases found with the right conclusion and a sentence | **3 / 3** (4 tests) |
| Agreement with the Engine on a small match sample | **2 / 2** predictions inside the Engine's 95% interval (40 paired games, below) |

**Limits, named.**

- Mana is outside the paths. It is in the deck profile.
- A tutor fills any missing piece of a path it can find a card of.
- A reanimation target in hand counts as already binned.
- Answers hit once and in time. Their own mana and timing are not modelled.
- Damage removal ignores toughness: Orcish Bowmasters counts as removal against a 7/7
  Griselbrand. Plague Engineer (a static -1/-1) is not read.
- The Lands deck's way to win (Dark Depths + Thespian's Stage) is not read as a loop.
- The bench Death & Taxes list mixes its sideboard into its main deck (95 cards), so it is left
  out.

**Answers read since** (`answer_kinds`, tests on the real IR now in the fixture):

- damage to any target (Lightning Bolt, Orcish Bowmasters);
- sweepers that destroy each creature (Wrath of the Skies, Mogg Infestation);
- edicts (Sheoldred's Edict) and -X/-X to each creature (Massacre);
- **Chalice-type locks**: a spell of the chosen mana value never resolves. The comparator sets
  Chalice on 0, 1 or 2, wherever it cuts the path most. Those cards stay in the deck, dead. The
  sentence also counts the spells it turns off on both sides.

New finding on the bench. Eldrazi's Chalice set on 1 is its best hit on Dimir: it takes the
combat path from 93% to 64% by turn 3 (Death's Shadow, Cecil) and turns off 24 of Dimir's spells,
against 0 of its own. The composition alone thus names one cause of the Eldrazi gap of the
matchup sheets (model 57% against Engine 36%).

**Dark Depths with Thespian's Stage, read as a combo path.** Two IR shapes:

- `counter_gated_token`: a card that enters with counters and, once none are left, makes a token
  of power 10 or more (Marit Lage);
- `copies_a_land_in_play`: a land that *becomes* a copy of a land already in play, so the copy
  has no counters.

Vesuva *enters* as a copy and so gets the ten ice counters. It does not complete the combo; the
IR reading and the rules agree. The path needs Depths, Stage and two more lands for the {2}, so
it is read at turn 4. What breaks it is land destruction, ability counters (Stifle on the trigger
or the Stage ability) and naming a card. Counterspells and hand disruption do not touch lands.

Bench result. Against the constructed Lands list, Dimir's Wasteland is **weak against its mana**
(100% → 100%) but **strong against its win** (it needs a second Dark Depths). This is the kind of
split a video can show.

The constructed list (1 Depths, 2 Stage, no land tutors such as Crop Rotation) assembles it by
turn 4 in only 5% of games. A real list with tutors would read higher. Answers to the 20/20
token itself (Swords to Plowshares, bounce) are not read; Marit Lage is indestructible, so
destroy effects do not count anyway.

**Card scores weighted by regime, fast version** (`comparator.card_scores`). Each card of ours,
all its copies, in points of games, sums three terms:

- **answer**: P(a copy is held by the turn their main path needs) × the points one answer of its
  best kind cuts from that path;
- **threat**: the points our own path loses without it, × the share of games that are races,
  that is 1 − P(their combo or reanimation is on time); a clock matters only in a race;
- **mana**: P(a copy by turn 2) × the points one hit costs their key mana on time.

Card flow (Brainstorm, Ponder) and late-game value are not scored. Each sheet of
`docs/science-comparator.md` lists the five best cards, with the sum behind each, and the main
deck cards read as doing nothing; a table gives every card across the six decks.

Dimir's mean ranks Daze first: its counter on the opponent's key spell plus its tax on their
mana. Next come Force of Will and Thoughtseize, then the threats. Against UWx, Fatal Push,
Snuff Out and Bowmasters score 0 (no creature path to hit). Against the Lands deck, Daze, Force
and Thoughtseize score 0.

**Disagreement with the slow scores (step 6, effect graph).** Over the 21 cards both score, the
two rankings correlate at Spearman 0.22 (Reanimator), 0.24 (Eldrazi), 0.25 (Maverick) and −0.10
(UWx). They measure different things:

- the slow one reads in-game lines (removal in a race, fetchlands paying for Death's Shadow);
- the fast one reads what a card takes from the opponent's path and mana.

Neither has been checked against the Engine card by card. Settling it takes an ablation batch:
one variant per card under test (for example −4 Daze, −3 Fatal Push) against the bench, about 80
games, so it needs a go-ahead.

Known misreads:

- Street Wraith counts as a threat; it is played as a free cycler;
- Bowmasters counts as removal against 7/7s.

### Engine confirmation of a comparator verdict: Surgical Extraction (`scripts/science_confirm.py`)

Question: the comparator says that removing a piece is strong against Reanimator and weak
against Eldrazi. Do full games agree?

Method:

- Dimir with **4 Surgical Extraction in place of the 4 Street Wraith** (`--deck dimir-surgical4`)
  against its own list (`e3-control`);
- 10 deals per opponent, on the play in half;
- same seeds on both sides (the libraries differ, so the pairing is loose);
- reference agent on both seats, private Engine, 4 games at a time, $0.

Determinism check: 18 of the 20 control games repeat E0 exactly (same result, same decisions).

The agent does cast Surgical: 9 times against Reanimator (most on turn 1, against a binned
creature) and 5 against Eldrazi.

The model's predicted change is a plain net of comparator numbers, in points of games: what our
new answers take from their path (P(held) × cut), minus what their answers gain on us, minus what
our own path loses (14 threats become 10).

| Opponent | Own list | With 4 Surgical | Engine change [95%] | Model | Inside the interval |
|---|---|---|---|---|---|
| Reanimator | 6 / 10 | 7.5 / 10 | +0.15 [−0.26, +0.56] (3 better, 2 worse) | +0.00 | yes |
| Eldrazi Aggro | 4 / 10 | 1 / 10 | −0.30 [−0.60, −0.00] (0 better, 3 worse) | −0.27 | yes |

Reading:

- Against Eldrazi the model and the Engine agree in sign and size. Surgical takes nothing from
  21 threats, the deck loses four bodies, and Chalice on 1 hurts more.
- Against Reanimator the Engine leans positive, but 10 deals do not separate +0.15 from 0. The
  model says neutral: the graveyard hate gained (+0.15) is paid for by the threats lost and by
  Reanimator's hand disruption hitting a thinner path.
- To separate them takes far more deals (`games_needed`). Keep it as a confirmation, not a
  measure.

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

## Comparator on the effect graph's lines (2026-12-16)

`dependency.deck_paths` no longer has a Dark Depths reader. `graph_paths` turns each fast kill
line of the effect graph's line search into a path:

- the line's pieces become roles, with their alternatives pooled;
- each role's answers depend on what the piece is: land (land destruction, ability counter),
  creature (its removals), spell (counter, discard);
- the path's turn is the line's typical kill turn, capped at 6.

A graph line whose cards all sit inside a path already read is dropped. Without this, Splinter
Twin's loop came out again as "Exarch + Twin" and "Pestermite + Twin", with the substitutes
lost: a false positive ("naming Exarch leaves 0%").

**Removed:** `counter_gated_token`, `copies_a_land_in_play`, `LAND_COMBO_TURN`, `BIG_TOKEN`.
Dark Depths + Thespian's Stage is now found by the graph's copy line. It is assembled by turn 6
in 7% of games (the old reader gave 5% by turn 4). Vesuva alone still gives no combo.

**Kept:** `_mana_value_lock` (Chalice). It reads an IR shape, not a card name. The graph has
Chalice's `counterSpell` edge on the opponent's stack, but drops the mana-value condition of its
trigger, so the generic search cannot use it as a lock yet. The fix is a guard on the
`triggersOn` edge.

**Cost:** the comparator report takes 38 s instead of 2.5 s. Nearly all of it is one deck's line
search (17 s); the keep/mulligan profiles are not computed.

## Gold cases on lists the search was never tuned on (2026-12-16)

`deck_paths` was run on every compiled list in the work cache: 14 lists, the user's, the
bench's and other local lists. Nothing card-specific is left in the path readers except the
Chalice IR-shape reader. Assembled threats are a new path kind, `giantThreat`: a clock line with
two pieces or more by turn 6. They set a "single giant threat" regime in the outlook.

| Gold case | List | Found automatically | Path, P(by its turn) |
|---|---|---|---|
| Marit Lage (Dark Depths + Thespian's Stage) | Final land decks | yes | combo, 17% by turn 6 |
| Bullies A (Karn / Torpor Orb + Dreadnought) | Dune Bullies | yes | giantThreat, 44% by turn 6 |
| Bullies A via Urza's Saga | Dune Bullies | yes | giantThreat, 27% by turn 6 |
| Bullies C (Scamp + Shoal + pitched red card) | Mono red Blazing scamp | yes | combo, 24% by turn 6 (needs the attack unblocked) |
| Bullies B (Shoal on Dreadnought) | none of the lists holds both cards | n/a | |
| Field of the Dead | Final land decks | as a land sequence (`sequences.py`), not as a path | typical turn 9 as a clock |
| Splinter Twin loop | constructed Twin | yes, by `find_loops`; the graph's split lines are dropped | combo |
| Hand-size burn (Lightning Storm) | Funny lands | **no**: Storm's discard ability is not in the IR | |

**KPI.** Six of the seven gold cases present in the lists are found automatically, or seven of
eight counting the Saga route on its own. The one missed is the hand-size burn, blocked by an
IR gap (Lightning Storm).

**False positives:**

- Before the subset rule: 2, the Twin loop split by substitute. After it: 0.
- Self-Destruct → Dreadnought (12 damage) and Life's Legacy → Dreadnought (cards) are lines, but
  not win paths, so they are rightly not counted.
- One duplicate, not a false positive: on a Reanimator list the graph's "Goryo's Vengeance /
  Reanimate + Cabal Therapy / Unmask + Atraxa" line comes in beside the reader's reanimation
  path. It is the same plan with its discard outlet named.
- The other lists (combat decks) get no combo path.

### Comparator speed (2026-12-16)

The profile showed that 58 of the 60 profiled seconds were the exact curves of lines that never
become paths:

- single creatures cast from hand (`hardCast`), which the combat path already covers;
- reanimation lines, which the reanimation path already covers. They were also the source of
  the Reanimator duplicate.

`run_lines(..., skip_families=...)` does not start those families, and `graph_paths` skips them.

**Result:** the report goes from 37.4 s to **5.1 s** for the 6 decks. Every gold case is still
found, and the Reanimator duplicate is gone.

**Still slow:** a 100-card list outside the comparator takes 34 s. It was not profiled.

### Chalice read from the graph (2026-12-16)

The walker now keeps a triggered event's own filter as a `guard` on the `triggersOn` edge.
Chalice of the Void's guard is "a spell whose mana value equals its charge counters".
`dependency.mana_value_lock` reads the lock from the graph: an ability that counters the
opponent's spells, triggered by a spell cast under a guard on its mana value.

**Removed:** the dedicated IR reader `_mana_value_lock`.

**Checked:** across the 196 cards of the fixture, only Chalice of the Void reads as a lock, so
no false positives. The comparator's Chalice tests pass unchanged.

### Field of the Dead as a win path (2026-12-16)

**How it is read.** The token comes from the graph: Field's `produces` edge to creatures has
`token` and power 2.

**How it is measured.** `sequences.army_kill_turns` plays the deck's lands out. Every land
entering once Field is active makes a token; on the turn Field turns on, only the lands past
the seventh name count. A token attacks from the next turn on. The opponent has no blockers. A
second Field in play would double the tokens, which this lower bound does not count.

**The path.** `dependency.army_paths` turns this into an "army" path with two roles:

- Field (land answers);
- the accelerators (spell answers).

Its `win` curve is the measured P(20 damage by turn t). The outlook reads "land engine: it wins
late".

**Final land decks, P(20 damage by turn t):**

| | T6 | T7 | T8 | T9 | T10 |
|---|---|---|---|---|---|
| On the play | 5.4% | 14% | 27% | 43% | 56% |
| On the draw | 9.8% | 21% | 37% | 52% | 65% |

Field is active by turn 6 in 53% of games on the play, so the army needs about three more turns
to deal twenty.

**Funny lands:** 3% by turn 6, 11% by turn 8, 27% by turn 10.

### Engine confirmation: Dune Bullies, the assembled threat (2026-12-16)

**Setup.** Dune Bullies as the subject against UWx Control and Maverick: 20 deals each, 4 games
at a time, the Forge reference agent on both seats. Results are in
`results/reference.bullies.jsonl` under the work folder.

- One game timed out, against UWx Control.
- The Engine's `turnNumber` counts both players' turns, so game turn 12 is Bullies' turn 6.

**Results** (39 games without error):

| Opponent | Games | Wins | Draws | Losses | Win game turns |
|---|---|---|---|---|---|
| Maverick | 20 | 5 | 1 | 14 | 12, 15, 18, 19, 21 |
| UWx Control | 19 | 8 | 5 | 6 | 12, 13, 13, 15, 15, 17, 17, 19 |

**Model against Engine, P(Bullies has won by its own turn t):**

| t | Model (goldfish, Karn / Torpor Orb → Dreadnought line, no blocker) | Engine (both opponents, 39 games) |
|---|---|---|
| 6 | 30% | 5% (2) |
| 8 | 42% | 18% (7) |
| 10 | 52% | 31% (12) |

**Reading.** The goldfish curve is an upper bound: no answers, no blockers, and the opponent
never wins first. Against Maverick, Bullies loses by game turn 12–13 in half its games. The gap
is too large to blame on interaction alone, but this run cannot say whether the reference agent
plays the line, that is, puts the stopper down before Dreadnought. The bench records no card
names for those plays.

The next confirmation should add Karn, Torpor Orb, Dreadnought and Urza's Saga to the bench's
watched cards, then replay the same deals. That gives P(line deployed by turn t) in the Engine,
against the model's 15% / 24% / 30% online by turns 2 / 3 / 4.

### The 100-card list (2026-12-16)

The 34 s on Zaffai and the Tempests (100 cards, 81 names) came from a single line: Pigment
Wrangler // Striking Palette, family "permission". Its exact curve has 12 card classes and a
staged predicate, which checks every (previous, new) pair once per designated class.

`line_odds` now samples such a line with the same predicate, 4,000 shuffles, once count vectors
× (classes + 1) passes `MAX_STAGED_WORK = 200,000`. This is the existing fallback for state
spaces that are too large.

**Result:** the list goes from 34 s to **1.5 s**. The sweep of the 14 lists gives the same
paths as before.

### Engine replay with the line watched: the gap is the agent (2026-12-16)

**Turn counting, checked in the Engine source.** `turnNumber` is one global counter.
`players.rs::next_turn_number_for_player` adds 1 for each next live player, and `extra_turn.rs`
reads `afterTurn == turn + 1`. The snapshots agree: Bullies on the play acts on game turns 1, 3,
5… So game turn 12 is each player's turn 6.

**Setup.** The same 40 deals were replayed with Karn, Torpor Orb, Phyrexian Dreadnought and
Urza's Saga watched. The bench also took a snapshot on each turn: both sides' hand, battlefield,
graveyard and exile. The replay is deterministic: all 40 decision traces and results match the
first run. One game times out again; 39 are read.

**Per game, by Bullies' own turn** (39 games):

| Own turn | Pair held (a stopper and Dreadnought) | Reachable (+ Saga, + Mosswort Bridge) | Stopper in play | Line deployed (Dreadnought in play with a stopper) |
|---|---|---|---|---|
| 2 | 11 | 14 | 1 | 0 |
| 3 | 12 | 17 | 6 | 0 |
| 4 | 12 | 17 | 12 | 0 |
| 6 | 13 | 19 | 16 | 1 |
| 8 | 13 | 19 | 19 | 2 |

**What stopped the line:**

- **The agent, in nearly every game.** In 31 of 39 games it casts Dreadnought without a stopper
  in play and declines the sacrifice payment, so Dreadnought dies on entering. In 12 of them a
  stopper (Karn, {2}) was in hand at that moment.
  - Example, Maverick #1: on the draw, Karn and two Dreadnoughts in the opening hand. Both
    Dreadnoughts are cast on turn 1 with one mana open and sacrificed. Karn stays in hand
    while the agent casts Hexing Squelcher and Slumbering Trudge. The Saga then fetches the
    third Dreadnought, which is sacrificed too.
  - On 6 more priority decisions, the agent cast something else while a stopper was castable
    and Dreadnought sat in hand.
- **Opposing interaction: not seen.** The line was deployed in 4 games, all against Maverick,
  on own turns 5, 8, 9 and 11. In every one Dreadnought stayed: no removal and no counter, even
  with 5–7 Maverick creatures able to block. Bullies won 3 of the 4.
- **The model: one small gap.** Mosswort Bridge's hideaway exiles Dreadnought under it in 9
  games, a route the graph does not count.

**Conclusion.** The gap between the model (30% won by own turn 6) and the Engine (5%) comes from
the agent. It holds the pair by turn 2 in 11 of 39 games (28%), in line with the model's 15–20%
online including mana, but deploys it by turn 6 in 1 of 39. When the line is on the board, it
wins 3 times in 4.

**First concrete agent task:** play the lines the graph discovered.

- Never let a piece the line needs die for nothing: here, decline casting Dreadnought until a
  stopper is in play.
- Cast the stopper first.

### The agent plays the graph's guards (2026-12-16)

**What it does.** `line_guards.read_guards` reads, from the line search's rider lines:

- each card that loses itself as it enters (here Phyrexian Dreadnought);
- its unlockers, in play first: stoppers and death-trigger converters (Karn, Torpor Orb);
- its helpers, cast in response: fling or draw (Self-Destruct, Life's Legacy, Momentous Fall).

`GuardedAgent` is the reference agent with two changes, and no card is named in the code:

1. It never casts a guarded card while no unlocker is in play and no helper can follow it with
   the mana left.
2. Holding a guarded card with no unlocker in play, it casts an unlocker as soon as it can,
   unless it plays its land first.

It is bench variant `guards`.

**Same 40 deals** (38 read; 2 Engine timeouts, one more than before):

| | Reference (39) | Guards (38) |
|---|---|---|
| Line deployed by own turn 3 / 4 / 6 / 8 | 0 / 0 / 1 / 2 | 4 / 5 / 8 / 9 |
| Stopper in play by own turn 4 | 12 | 17 |
| Dreadnought sacrificed on entering | 31 games | 16 games |
| Wins (Maverick / UWx Control) | 5 / 8 | 11 / 11 |
| Won by own turn 6 / 8 / 10 | 5% / 18% / 31% | 26% / 34% / 53% |
| Games where the line is deployed: results | 3 W, 1 L | 12 W, 1 D |

**Model against Engine.** By turns 6 and 8, the model (goldfish, unblocked) says 30% and 42%.
The Engine now says 26% and 34% against real opponents, down from 5% and 18%. Most of the gap
was the agent.

**No regression.** On 8 bench deals (Dimir Tempo against the four opponents), every decision
trace is identical to the reference. No other bench deck has a rider card, so the guards are
empty and the agent is the reference.

**Still lost:**

- 8 Dreadnoughts are searched onto the battlefield by Urza's Saga chapter III with no stopper
  in play. The tutor's choice is not guarded yet; that is the next lever.
- 4 come from deliberate fling lines (Self-Destruct in response).

**Mosswort Bridge.** Its hideaway is in the IR, and the graph has the edges: library → exile
(look at 4, keep 1), then exile → stack without paying, under the condition "creatures with total
power 10 or more". This is not an IR gap. For Bullies the route cannot reach Dreadnought, since
it needs ten power in play before it. Hiding Dreadnought (9 reference games) takes a piece of the
line away.

### Guarding the tutor's choice (2026-12-16)

When a card selection comes from one of a guarded card's tutors (Urza's Saga chapter III, read
by `LineSearch.tutors`) and the guard is not ready, the agent picks something else. It takes an
unlocker if one is offered, else another card, else nothing when the choice allows it. The
source card comes from the decision's `sourceCard`.

**Same 40 deals** (38 read):

| | Guards | Guards + tutor choice |
|---|---|---|
| Dreadnought sacrificed on entering | 16 games | 8 games |
| Tutor choices turned away | 0 | 9 |
| Wins (Maverick / UWx Control) | 11 / 11 | 11 / 12 |
| Won by own turn 6 / 8 / 10 | 26% / 34% / 53% | 32% / 39% / 55% |

The model (goldfish) says 30% and 42% by turns 6 and 8, so the Engine now matches it within
3 points.

### Extending the guards: land drops (Final Land) and the unblocked guard (Scamp) (2026-12-16)

**What it does.** For a deck whose land model has a names payoff, a rebuy land or a copy combo,
`GuardedAgent` now plays the land drop the land model picks (`line_guards.pick_land`):

- a rebuy land that enters untapped with a target in the graveyard comes first;
- a rebuy land that would enter tapped, losing its trigger, comes last;
- otherwise it is `LandPlay`'s own rule: fresh names for the payoff, untapped lands first.

**Final land decks, paired deals.** Reference against guards, 10 deals each against Maverick
and UWx Control, 40 games, no errors:

| | Reference | Guards |
|---|---|---|
| Wins / draws / losses vs Maverick | 0 / 1 / 9 | 1 / 0 / 9 |
| Wins / draws / losses vs UWx Control | 5 / 4 / 1 | 4 / 5 / 1 |
| Land drops changed | 0 | 71 |
| Games with Zombie tokens | 4 | 7 |
| Field with 8 names in play by own turn 8 | 3 | 4 |

**Reading.** No measurable effect at this size: 5 wins against 5. The land pick changes 19 of
the 20 decision traces, but the deck's engine still waits on how the reference casts Manabond,
Exploration and the digs. Nothing points to a regression.

**Mono Red Blazing Scamp.** No guard or land model applies, so the agent is the reference. The
"unblocked" guard of path C is not implemented. It needs the pump (Shoal) held until blockers
are declared and the Scamp is unblocked, which is combat timing the guard layer does not reach
yet.

**CI.** The branch had failed CI since commit 3e4616e on one mypy error in `land_play.py`.
Fixed in 6bf1137.

### The "unblocked" guard: combat timing in the guard layer (2026-12-16)

**What it does.**

- **Graph.** The attack-sacrifice pump line now carries `Node.timing = "unblocked"`. It is read
  from the edge where the creature's own combat damage triggers its sacrifice.
- **Agent.** `GuardedAgent` plays such a line in combat, with no card named in the code:
  - the creature attacks while the pump and a pitch card worth it are in hand;
  - the pump is held until the blockers step, then cast on an unblocked attacker of the line, with
    the biggest pitch (only a card the line lists as worth it);
  - the sacrifice is taken once the creature is pumped.
- **Engine data used.** Combat comes from the observation's `combat.attackers` and
  `combat.blockers`. A cast action names its target and its pitched card
  (`alternativeExiledManaValue`).
- **SDK detail.** In live games `Action.targets` returned no target id, so the agent reads the
  target ids from the raw action.

**Mono Red Blazing Scamp, paired deals.** Reference against guards, 10 deals each against Maverick
and UWx Control, 40 games, no errors:

| | Reference | Guards |
|---|---|---|
| Wins / draws / losses vs Maverick | 1 / 0 / 9 | 2 / 0 / 8 |
| Wins / draws / losses vs UWx Control | 3 / 6 / 1 | 4 / 5 / 1 |
| Won by own turn 8 / 10 | 0 / 2 | 1 / 4 |
| Games where the line was armed (Scamp in play, Shoal and an 11–12 pitch in hand) | 0 | 2 |
| Pumps cast / attacks added | — | 2 / 2 |

**Reading.**

- The guard works when the line is there: deal Maverick 8 won on the pump, its combat damage was
  lethal before the sacrifice.
- The line is rarely armed: 2 games in 20. This matches the model's 3–9% by turns 2–4.
- The 6 wins against 4 come from 20 deals per arm, so they are not significant.
- The other changed games come from holding Shoal: the reference no longer pitches it for X = 1 or 2.

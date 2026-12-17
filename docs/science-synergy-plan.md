# Synergy decks: axes, best cards, finisher

**Goal.** Some decks do not win with a two-card combo. They play the best cards of a few synergies
and let the synergy win. Two examples from the user:

- **Ruby Storm.** Exile cards to play them (card access) and make more mana than you spend (net
  mana). Both feed one count, the spells cast this turn. Storm turns that count into a win.
- **Naya / Mardu Energy.** Play so many creatures that the opponent cannot block them all. Clear
  the few blockers with cheap removal (Swords to Plowshares).

From the Oracle IR alone, with no card names in the code, the effect graph must:

1. find a deck's **synergy axes**;
2. score each card by **what it adds to its axis**, and measure redundancy along the axis;
3. name the **payoff** that turns the axis into a win;
4. explain all of it in plain language.

Ruby Storm and the two Energy lists are gold acceptance cases. They are tests, never code paths.

## Model

**An axis is a resource with many producers and a payoff that reads it.** It is read from the
graph that already exists (`effect_graph`: producer → resource → reader or consumer), one level
above the pairwise synergies of `analysis.synergies`.

- **Producers.** Cards whose abilities add to the resource. Each one counts by its net amount per
  card, after its own cost. A ritual that costs 2 and adds 3 adds 1 net. A card that exiles the
  top card and lets you play it adds one card of access.
- **Feeders.** Resources that turn into the axis resource. Mana and card access both turn into
  spells cast. A small chain of resources is one axis (storm: mana + access → spells cast).
- **Payoff.** A reader on the axis whose path reaches a win resource: damage, life loss, or a board
  that attacks. Storm copies a spell once per spell cast. Goblin Bombardment converts bodies into
  damage. A wide board converts into damage when blockers run out.
- **Enablers against the opponent.** Cross-side edges that clear what stops the axis. Removal on
  `res:them:creatures` clears blockers for a board axis. This is the removal-for-blockers economy
  of the regime grid.
- **Card contribution.** What a card adds to its axis per card, in the axis unit: net mana, cards
  of access, bodies or power on board, blockers removed. Then it is weighed by cost and timing.
- **Redundancy.** The effective number of cards that fill the same role on an axis (copies × share).
  "Best card of the synergy" means the highest contribution per card among redundant roles.

**Link with the regime grid.** A board axis is the "overwhelm the blockers" regime: our width W
against their blockers B. The removal count R lowers B. A storm axis is a turn-based combo regime
whose size is the expected spell count.

- **Card rate above the curve.** How much a card produces for its mana value, compared with the
  format's baseline for that mana value. The user's example: Ocelot Pride and Ajani, Nacatl Pariah
  are exceptional for one mana. The parts are read from the IR:
  - tokens per turn;
  - card advantage;
  - a second body;
  - a planeswalker flip.

  Each part is valued on turns 1–2, when a one-drop's lead compounds.

## Steps, with gates and KPIs

**Step R: community research, before any model.**

- **What.** Read public primers, deck guides, tournament reports and theory articles on Energy
  aggro, Ruby Storm, card rate, snowball threats, removal against threats, and storm math.
- **Output.** Each player intuition is written as a candidate model, with variables and a source
  (`docs/science-synergy-research.md`). Sources are summarized, never copied.
- **Gate.** Each axis in this plan has at least one sourced intuition. Then check which intuitions
  the graph can already express and list the gaps.
- **KPI.** Intuitions found, expressible today, and gaps.

**Step 0: data and IR coverage.**

- **What.** Compile the gold lists and the other Legacy lists on a private Engine at the main pin.
  Inventory the IR of each axis's key effects:
  - net mana (rituals, cost reducers);
  - exile-and-play permission (impulse draw);
  - storm copies;
  - tokens and creature count;
  - removal of opposing creatures.
- **Gate.** Go if the key effects of both gold axes are in the IR. A missing effect goes to the
  Oracle compiler as a gap. Go anyway if a workaround keeps the axis readable.
- **KPI.** IR coverage of each axis's cards: known, partly read, missing.

**Step 1: axes from the graph (gold decks).**

- **What.** Resource hubs: producers, feeders, payoff, enablers. Count them per deck and keep
  hubs with enough distinct producers and a payoff that reaches a win.
- **Gate.** Go if:
  - Ruby Storm shows mana + access → spells cast → storm payoff;
  - Naya and Mardu Energy show a creature-count / width axis with its payoff, plus removal on
    their creatures.
- **KPI.** Gold axes found (3 of 3 decks) and their payoffs named.

**Step 2: unseen Legacy lists.**

- **What.** Expected axes are written down **before** the run, per archetype:
  - storm and other spell-count decks;
  - go-wide creature decks (Elves, Goblins, Initiative, Merfolk, D&T);
  - control, Lands, Reanimator, Sneak and Show as negatives for both axes.
- **Gate.** Go if recall ≥ 80% on the pre-registered axes and false positives ≤ 10% of decks.
- **KPI.** Recall and false-positive rate per axis type. Each miss is classified as an IR gap or
  a gap in our reader.

**Step 3: best cards of each synergy.**

- **What.** Rank the cards of each axis by contribution and redundancy.
- **Truth.** Compare with what real lists play: copies across the lists of the same archetype in
  the saved 26-12 snapshots and the user's own lists.
- **Gate.** Go if the model's core cards (top of each axis) overlap the real 4-ofs at ≥ 70%, and
  the copies ranking correlates positively.
- **KPI.** Core overlap and rank correlation per deck. Disagreements are listed with the reason
  the model gives.

**Step 4: explanation.**

- **What.** One paragraph per deck, built from the graph's own items:
  - the axis and its resource;
  - the best producers and why;
  - the payoff;
  - what the removal clears.
- **Gate.** Each sentence cites the edges it rests on. No card value claim the model did not
  compute.

**Step 5: small paired Engine bench (last).**

- **What.** On the gold decks, swap a top-ranked axis card for a bottom-ranked one on the same
  paired deals. Start at 10 deals per opponent, 4 matches at once.
- **Gate.** The ranking is confirmed if losing the top card costs more win rate than losing the
  bottom card.
- **KPI.** Win-rate difference with the deals paired.

## Rules kept

- No card names in the code. Gold decks appear only in tests and docs.
- Local runs and the private Engine only, $0. At most 4 matches at once. Rust builds use
  `CARGO_TARGET_DIR` on D:.
- No time estimates: steps, gates and KPIs only.

## Step 0 results (2026-12-16)

**Data.**

- Private Engine at the main pin (e3fb1a0a), on 127.0.0.1:8811.
- 143 of 149 saved Legacy lists compiled. The 6 left out are empty decks: "Untitled" and
  Selesnya Depths.
- Gold lists compiled: Ruby Storm (2 lists), Naya Energy (2), Mardu Energy (2), Boros Energy.
- Lists to compare against: the saved 26-12 snapshots. Storm: Beseech, EPIC, Saga Storm, High
  Tide. Go-wide: Elves, Merfolk, Initiative, D&T, Goblins. Negatives: control, Lands, Reanimator,
  Sneak and Show.

**What the graph already sees on the gold decks.**

| Effect | Ruby Storm | Energy |
|---|---|---|
| Storm payoff | yes: Grapeshot, Empty the Warrens and Storm of Memories read `spellsCastThisTurn` and copy themselves | — |
| Exile-to-play access | yes: Reckless Impulse, Wrenn's Resolve, Hex Magic and Ral's ultimate (`impulse` edges) | — |
| Rituals | produce mana, **but always 1** (gap W1) | — |
| Cost reducer | Ruby Medallion's `reduceCastingCost` is read as mana with no amount (gap W3) | — |
| Bodies and tokens | Empty the Warrens: 2 per copy | Ocelot's end-step token (under its condition), Ajani's Cat token, Voice's 2 tokens, Sand Scout's token |
| Life gain and energy | — | Guide of Souls: life and energy per creature that enters; Ocelot's condition |
| Removal of blockers | Grapeshot on creatures | Swords to Plowshares and Goblin Bombardment on `res:opponent:creatures` |
| Planeswalker flip | — | Ajani's transform on a Cat's death is **not read** (gap W4) |

**Gaps, all in our walker (the IR has the data).**

- **W1.** `addMana` always emits 1 mana. It must count the symbols: Seething Song makes 5,
  Dark Ritual 3.
- **W2.** Impulse draw emits 1 card. It must use the bound count: 2 for Reckless Impulse.
- **W3.** A casting-cost reducer must be its own edge: amount, filter, and generic mana only.
- **W4.** The transform that exiles Ajani and returns him (`moveCards:boundObjects`) stays
  unmapped.
- **W5.** Voice of Victory's end-step sacrifice of its own tokens is read as a sacrifice by the
  opponent. To check.

**Gate.** Go. Each gold axis has its payoff and its feeders in the graph. The quantity gaps W1–W5
come first in Step 1.

## Step 2 pre-registration (written before the axis reader ran on any unseen list)

Truth is set by archetype name, from general Legacy knowledge, before any score is computed.
Decks not listed here are **negatives** for both axes. Ambiguous decks are left out of recall and
false-positive counts, and their scores are only shown.

**Spell-count axis (storm-like: many cheap spells in one turn, a payoff that counts them).**

- **Gold, Step 1:** Ruby storm.
- **Unseen positives:** Beseech Storm, The EPIC storm, The EPIC Gamble, Saga Storm.
- **Ambiguous:** High Tide, Doomsday, Necrodominance Combo, Mystic Forge Combo, Oops! All Spells,
  U-B-R-G Oops! All Spells, LED dredge, Izzet Affinity, Izzet Artifacts.

**Board-width axis (go wide with cheap bodies, overwhelm the blockers, clear the few left).**

- **Gold, Step 1:** Naya Energy and Mardu Energy.
- **Unseen positives:**
  - Boros energy;
  - Elves and W-U-B-G Elves;
  - Merfolk;
  - Jund goblins;
  - Mono-White Initiative (both lists), Naya Initiative and Gruul Initiative;
  - D&T, Death and Taxes (Yorion) and its Mono-White list;
  - Ocelot pride midrange.
- **Ambiguous:**
  - Maverick, Eldrazi, Red Stompy, Mono B Stompy and Helm/Leyline Stompy;
  - Ninjas, Burn, Rakdos and Golgari;
  - the Delver and Tempo lists;
  - Power creep and Power creep creature based;
  - Dune Bullies, Mono red bullies and Mono red Blazing scamp;
  - Cradle Control, Nic Fit and Painter.

**Gates.** Recall ≥ 80% on unseen positives. False positives ≤ 10% of negatives.

## Steps 1–4 results (2026-12-16)

**Reader.** `effect_graph/axes.py` reads two axes from the graph's edges, with no card names:

- **Spell count.** A payoff reads `spellsCastThisTurn` and has a win output: damage, bodies, or
  free recasts. A storm counterspell is not a payoff. A card counts for 1 spell, plus its net mana
  divided by the mean spell cost, plus the cards it gives access to times the share of spells in
  the deck. A cost reducer counts the mana it saves over `LATER_SPELLS` later spells. Payoffs in
  the sideboard count when a wish can fetch them.
- **Board width.** A card counts the bodies it puts on the battlefield over `HORIZON = 3` turns:
  - itself;
  - tokens on entry;
  - tokens every turn. A token under an unpriced condition counts 50%, and a token that leaves at
    end of turn counts half;
  - a free cast from the library, at the deck's share of body-makers;
  - a planeswalker flip, counted half.

  This is then compared with the 143-list corpus baseline for the same mana value. A payoff turns
  bodies into damage (a sacrifice outlet) or grows with each body. Enablers are removal on their
  creatures at mana value ≤ 2.
- **Fixed constants.** The detection thresholds `SPELL_FEEDERS = 12`, `BODY_CARDS = 18` and
  `BODY_COST = 2.5` were set before the unseen run.

**Fixed along the way.** Both were implementation bugs against the written definition, and both
are disclosed:

1. A payoff without a win output (Flusterstorm) was counted as a payoff.
2. Sideboard payoffs reached by a wish were not read.

**Step 1, gold decks: go.**

- **Ruby Storm.** Mana + access → spell count. The payoffs are Grapeshot (1 damage per copy),
  Empty the Warrens (2 bodies per copy) and Storm of Memories (recasts a spell). 41 feeder copies,
  redundancy 9.7 distinct cards.
- **Naya and Mardu Energy.** Board width, 24–26 cheap body-makers at mana value 1.7. The payoffs
  are Goblin Bombardment (bodies into damage) and Guide of Souls (grows with each body). Swords
  to Plowshares and Bombardment clear blockers.

**Step 2, unseen lists, with the pre-registered truth and thresholds:**

| Axis | Recall | False positives | Gate |
|---|---|---|---|
| Spell count | 5/5 (100%) | 0/127 | **go** |
| Board width | 10/15 (67%) | 8/84 (9.5%) | **no-go on recall** |

- **Misses.** All 5 board-width misses are Initiative lists. Their bodies cost 3–4 mana, and the
  plan is the Initiative plus a few big threats, not width. The pre-registration likely mislabeled
  them, but they stay counted as misses.
- **False positives.** Hogaak, Landfall, Cephalid Breakfast and Sew-Cam have cheap creatures or
  tokens with another plan.
- **Scores.** Positives score 2.2–6.7 and false positives 2.1–2.7, so no score threshold separates
  them.
- **Next.** Tie width to a plan reader: an attack or count payoff, and the share of the deck that
  feeds it.

**Step 3, best cards against real lists.**

| List | Model top-k against its own 4-ofs |
|---|---|
| Ruby Storm (2 lists) | 90%, 100% |
| Mardu Energy | 100% |
| Boros Energy | 80% |
| Ocelot Pride midrange | 75% |
| Naya Energy | 60% |
| **Mean** | **84%** |

- **Gate.** Overlap ≥ 70%: **go**. Rank correlation: not informative, because real lists play
  almost every axis card at 4 copies (ties).
- **Reading.**
  - Ocelot Pride (+1.36 bodies over the one-drop baseline) and Ajani (+1.26) are 2nd and 3rd above
    the curve in every Energy list, which matches the user's intuition.
  - Voice of Victory ranks first: its attack tokens come back every turn, even counted half.
  - Guide of Souls and Thalia rank low on bodies, because their value is elsewhere: the engine and
    the tax. The width axis does not yet price them.
  - In Ruby Storm, the one miss is Jeska's Will, a 1-of ranked first for 3 cards of access.

**Step 4, explanation.** Each axis gives 3–4 plain sentences built from its own numbers: the
feeders, the best cards and why, the payoff, and what the removal clears. Example (Naya Energy):

> Board width: 26 cheap body-makers (mana value 1.7 on average); an opening hand holds about 6.16
> bodies over 3 turns. Best bodies for their mana: Voice of Victory (…makes 2 tokens every turn
> that leave at end of turn), Ocelot Pride (…makes 1 token every turn, if its condition holds,
> counted 50%), Ajani (…makes 1 token once, can flip into a planeswalker)… Payoff: Goblin
> Bombardment turns each body into damage… Blockers: 6 cheap removal spells clear them.

**Step 5, paired Engine bench: not run yet.** It comes after the board-width recall is fixed.

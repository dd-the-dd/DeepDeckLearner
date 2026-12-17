# Effect-graph audit on the user's lists (gold cases before any change)

This audit checks what the existing effect graph finds on the user's three lists, with no code
written for any card. The graph is `build_effect_graph`, read from the Engine IR, followed by
`run_lines` and `analyze_lines`. The lists come from `.deepdeck/decks`, compiled by the private
Engine.

| List | Main deck | Graph | Line search |
|---|---|---|---|
| Final land decks (05631589) | 61 cards, 39 lands | 159 nodes, 196 edges, 0.9 s | 12.4 s |
| Mono red Blazing scamp (572f6c08) | 61 cards | 111 nodes, 124 edges, 0.7 s | 7.0 s |
| Dune Bullies (7e74ded1) | 60 cards | 172 nodes, 214 edges, 1.3 s | 16.0 s |

The user's "Mono Red Bullies" plan B (a 1-drop, then Dreadnought, then Blazing Shoal) needs
Dreadnought and Shoal in the same list. None of the three lists has both:

- **Dune Bullies** is the Dreadnought list (Karn, Torpor Orb, Self-Destruct, Life's Legacy). It
  has no Scamp and no Shoal.
- **Mono red Blazing scamp** is the Shoal list. It has no Dreadnought.

Plan B is therefore audited on its closest lines in each list.

## What the existing search already finds, unaided

| Gold case | Found? | Line and P(online by turn 1…6), on the play | Where it breaks |
|---|---|---|---|
| Bullies A: Karn or Torpor Orb, then Dreadnought | **yes** (stopper family) | Stopper → Dreadnought: 2.2%, 15%, 24%, 30%, 36%, 42%. A 12/12 trample: lethal turn 5 unopposed (2 hits) | The Saga search was not a route (gap T1, fixed; timing O1 open) |
| Bullies B analogue (Dreadnought's trigger as a sacrifice outlet) | **partly** | Self-Destruct → Dreadnought: 12 damage once, "never lethal alone". Life's Legacy / Momentous Fall → Dreadnought: draws 12 | The fling is found. Combining it with the combat of another creature is not (gap L1) |
| Bullies C: a 1-drop, Blazing Shoal, then Blood for the Blood God! or Volcanic Salvo pitched | **partly** (pumpToDamage family) | Scamp / Fireblade Charger / Hero → Shoal pitching an 11–12 card: assembled 7%, 13%, 19%, 25% (turns 1–4) | Counted as "12 damage once, never lethal": the attack before the sacrifice was missed (gap L1, fixed). After the fix: Scamp attacks, then sacrifices itself, 24 damage, lethal; online 3.1%, 6.1%, 9.3% by turns 2–4, if unblocked |
| Dark Depths + Thespian's Stage (Marit Lage) | **yes** (copy family) | 0%, 1.4%, 4.1%, 18%, 24%, 31% with the land engines (Monte Carlo); one land a turn: 17% by turn 6 | none. Vesuva is rightly not a copy combo |
| Field of the Dead early | **yes** (names payoff, land engines simulated) | Field active: 0%, 0.6%, 4.7%, 18%, 33%, 51% (turns 1–6). One land a turn: 0% by turn 6 | Field by turn 5 in 33%: the user's "easy on turn 4 or 5" does not hold on this list. P(turn ≤ 3 given Manabond + Treasure Hunt in hand) is not yet asked of the search (step 3) |
| Treasure Hunt → lands in hand | **yes** | Exact law of lands revealed: mean 1.77, P(≥ 2) 42%, P(≥ 3) 27%, plus the nonland card (2.70 cards in all) | Manabond's edge (hand → lands in play) is in the graph, and the land simulation plays it |
| Mystic Sanctuary rebuy | **partly** | "Puts a dig back on top by turn 6": 25.5% | `find_loops` finds no loop: Loam + Sanctuary + Wasteland is an engine of one land drop a turn, not a free loop (gap S1) |
| Mana explosion (Lands) | yes | ≥ 4 lands on turn 2: 36%; ≥ 6 on turn 3: 37% | — |

Treasure Hunt's law is weaker than a quick guess suggests: with 39 lands to 21 nonlands left,
P(no land revealed) is 35%.

The other Mulch-type digs (Mulch, Winding Way) reveal four cards and give a mean of 2.6 lands.

## Gaps, classified

Correction. A first reading of the graph used the wrong edge keys and reported Saga chapters,
Manabond and Scamp's sacrifice as missing. Rebuilt card by card, the graph has all three edges:

- Urza's Saga's chapter III: library → artifacts, filtered on mana cost {0}/{1};
- Manabond: hand → lands in play, all the land cards in hand;
- Cacophony Scamp: combat damage to a player → its own ability, which consumes a permanent (the
  sacrifice).

The gaps were in what the line search does with those edges.

**Gaps in our classifier and search.** These are ours to fix.

- **T1. Tutors as a threat route.** A search that puts the threat onto the battlefield was not
  an alternative way to get the threat. **Fixed:** `LineSearch.tutors` reads every library →
  battlefield move whose filter the threat matches. The filter matcher learned
  `manaCostEquals`. A Saga's delay is read from its chapter number.
- **L1. Power spent twice.** A creature that sacrifices itself on combat damage (an edge from
  `combatDamageToPlayer` to an ability consuming a permanent) and deals its power as it dies
  now gives an attack variant of the pump line. It is cast on one turn, attacks on the next,
  and deals 2 × (pump + power). **Fixed.**
- **C1. Alternative cost "sacrifice a creature" is unmapped in `cast_profile`.** Flare of
  Duplication's alternative cost shows `unmapped: ["sacrificePermanent"]`. Open: it is a free
  sacrifice outlet, Heartfire Hero's way to die after the pump.
- **G1. Granted abilities.** `grantAbility` changes no resource in the walker, so Urza's Saga
  chapters I and II (a mana ability, a Construct maker) are not read. Open.
- **O1. Per-alternative timing.** In the Saga route, the stopper and the Saga are both needed
  on the deploy turn, while in play the stopper may come up to two turns later. The graph's
  Saga line therefore underestimates.
  - Graph: 0.2% by turn 3.
  - Independent Monte Carlo of the union of both routes, 200,000 shuffles, on the play: 2.2%,
    14%, 31%, 38% by turns 1–4. The hand route alone gives 2.2%, 14%, 22%, 29%, so the Saga
    adds about 8 points from turn 3.
  - On the draw: 3.9%, 20%, 38%, 45%.
  - Open.
- **S1. Per-turn engines.** Repeatable value that costs one land drop a turn (Loam plus a
  self-binning land, Sanctuary re-entering) is not a free loop, so `find_loops` is right to miss
  it. The search needs an "engine per turn" class. Open.

**IR gaps, for the Oracle compiler.**

- **Glyph of Destruction**: no rules compiled.
- **The Last Agni Kai**: no rules compiled.
- Spider-Punk's riot choice (`applyRiotChoice`) is unmapped by our walker. It is IR the walker
  does not read yet, not a compiler gap.

The basic lands carry no rules. They are read through their land types, as expected.

**What the Oracle texts say about the user's sequences.**

- Blood for the Blood God! ({8}{B}{B}{R}, mana value 11) and Volcanic Salvo ({10}{R}{R}, mana
  value 12) do not sacrifice anything. They are the red cards Blazing Shoal exiles for X = 11 or
  12.
- The sacrifice comes from elsewhere:
  - Cacophony Scamp's own trigger when it deals combat damage (path C);
  - Phyrexian Dreadnought's entering trigger, "sacrifice creatures with total power 12" (path B);
  - Flare of Duplication's alternative cost.
- Heartfire Hero gets +1 from valiant when Shoal targets it, and deals its power to each opponent
  as it dies. Without one of the outlets above, it does not die after combat.
- Path B (Scamp pumped, then sacrificed to Dreadnought's trigger) works under the Oracle text,
  but it needs Dreadnought and Shoal in the same list. None of the user's three lists has both.

## Plan that follows

1. Fix W1–W3 in the walker, generically, by IR kind.
2. Fix L1 in the lethal layer, generically, for power spent twice.
3. Add S1 to the line search.
4. Have the comparator read the lines (pieces, alternatives, P(turn)) in place of the dedicated
   readers of `dependency.py`.
5. Keep these gold cases as acceptance tests.

## Land sequence: Field of the Dead early (`effect_graph/sequences.py`)

The resource chain is read from the graph. `land_play` classifies the deck's cards by role, with
no card names:

```
Mulch → +2.6 lands in hand on average (P(≥ 2) 88%, P(≥ 3) 56%)
Winding Way → +2.6 lands in hand on average (P(≥ 2) 88%, P(≥ 3) 56%)
Treasure Hunt → +1.77 lands in hand on average (P(≥ 2) 42%, P(≥ 3) 27%)
Manabond → every land in hand onto the battlefield at end of turn
Exploration / Summer Bloom → extra land drops
lands in play with 7 different names → Field of the Dead active: a token for each land after
Mystic Sanctuary → a dig back on top of the library → drawn again
```

**P(Field active by turn t)** on the user's list: Monte Carlo of 4,000 shuffles (2,000 when the
hand is conditioned), the deck's own greedy play, no opponent.

| Case | T2 | T3 | T4 | T5 | T6 |
|---|---|---|---|---|---|
| On the play | 0.5% | 5.6% | 20% | 36% | 52% |
| On the draw | 1.4% | 9.5% | 27% | 45% | 61% |
| On the play, accelerators blanked (Manabond, Exploration, Summer Bloom) | 0 | 0 | 0 | 0 | 0 |
| On the play, digs blanked (Treasure Hunt, Mulch, Winding Way) | 0.1% | 0.9% | 4.6% | 10% | 19% |
| Opening hand holds Manabond + Treasure Hunt (11.1% of hands), on the play | 0.7% | 7.8% | 23% | 42% | 60% |
| Opening hand holds Manabond (31.1%) | 1.6% | 11% | 26% | 41% | 56% |
| Opening hand holds Exploration (31.1%) | 0.7% | 6.8% | 26% | 42% | 56% |

**The user's hypotheses, with numbers.**

- "Field easy on turn 4 or 5": **does not hold**. It comes by turn 5 in 36% of games on the play
  and 45% on the draw.
- "Field on turn 2 or 3 with Manabond and Treasure Hunt": **does not hold**. Given both in hand,
  it comes by turn 3 in 7.8% of games.

**Where it breaks.** Given Manabond + Treasure Hunt in hand, on the play, by turn 3:

- 19% of games have 7 lands in play;
- 13% have 7 different names;
- Field itself has been seen in 53%.

So two things hold it back:

1. **The count of lands.** A dump on turn 2 puts down what the hand holds, about 2–4 lands.
2. **The names.** The list has 17 land names for 39 lands, with four copies each of Breeding
   Pool, Field, Maze and Wasteland, so the names lag the lands by 6 to 15 points.

Holding Treasure Hunt with Manabond is not better than Manabond alone by turn 3 (7.8% against
11%). Two spells in the opening hand leave fewer lands in it.

Without the accelerators Field never comes by turn 6: one land a turn gives seven lands on turn
7 at best. The digs bring about a third of the curve (20% against 4.6% by turn 4).

**Policy fix found on the way.** The play-out used to fire Manabond at the first end step, which
discards the hand, Treasure Hunt included. It now holds the dump one turn while a dig for lands
in hand can be cast next turn, counting the lands in play plus next turn's land drop. This is
role-based, not tied to a card name, and adds 3–7 points from turn 3 given those cards.

**Open:**

- Mystic Sanctuary's "three other Islands" condition is read from the IR as entering untapped,
  and the rebuy metric uses it: 25.5% by turn 6. P(≥ 3 other Islands by turn t) is not reported
  separately yet.
- The Loam + Sanctuary + self-binning land engine is gap S1.

## Funny lands (localdeck-fa9a61ca7db6, 61 cards, 42 lands): hand size as a resource

The list has no Fateful Showdown. Its red spells are 2 Lightning Storm ({1}{R}{R}: 3 damage, plus
2 for each land card discarded while it is on the stack) and 1 Spiraling Embers ({3}{R}: damage
equal to the cards in hand). Its tutor is 4 Gamble.

**What the graph reads, unaided:**

- Spiraling Embers: damage to the opponent's life = the count of cards in hand. A reads-hand
  edge; `sequences.hand_finishers` finds it.
- Reliquary Tower: enables "No maximum hand size" over the hand-size cap rule;
  `sequences.hand_guards` finds it.
- Boseiju, Who Shelters All and Mistrise Village: a `protects` edge on instant and sorcery spells
  (can't be countered). The guard against counterspells is in the graph.
- Treasure Hunt: a land dig into hand. Gamble: a tutor to hand. Mystic Sanctuary: a rebuy to the
  top of the library.

**IR gap for the Oracle compiler. This one decides the plan.** Lightning Storm's IR has only its
spell ability (3 + charge counters). The activated ability "Discard a land card: put two charge
counters on Lightning Storm", usable by any player while the spell is on the stack, is **not
compiled**. Without it, nothing can find the "lands in hand → damage" line.

**Gaps of ours:**

- Echoing Deeps (enters as a copy of a land card in a graveyard) has no copy edge.
- The line search has no hand-size burn family. `sequences.hand_kill_turns` is a first,
  generic play-out of it.

**P(20 damage by turn t)**, on the play, 3,000 shuffles, colours ignored (optimistic), no
opponent, Sanctuary's rebuy not played:

| Case | T3 | T4 | T5 | T6 | T8 |
|---|---|---|---|---|---|
| Spiraling Embers (the finisher in the IR), keep 7 | 0 | 0 | 0.07% | 0.07% | 0.27% |
| Same, mulligan up to twice for Treasure Hunt | 0 | 0.03% | 0.1% | 0.1% | 0.4% |
| **What-if** Lightning Storm as printed (3 + 2 per land in hand), keep 7 | 0.4% | 1.5% | 2.7% | 3.9% | 8.7% |
| What-if, mulligan up to twice for Treasure Hunt or Gamble | 0.5% | 1.5% | 3.1% | 4.4% | 8.3% |

The what-if rows are a manual measurement written from the Oracle text, in a scratch script.
They are not a discovery: the search cannot see Lightning Storm's discard ability until it is
compiled.

Mulligans for Treasure Hunt: P(in the opening 7) = 39.4%, then 63%, 78% and 87% after 1, 2 and 3
London mulligans. Each mulligan bottoms a card, a land first.

**Reading.**

- Twenty damage from Storm needs 9 lands in hand at once.
- Without Reliquary Tower in play, the end-of-turn discard to seven caps the hand.
- Even with Treasure Hunt cast every turn it can be, the plan reaches 20 damage by turn 4 in
  about 1.5% of games in this model.
- Two things are not modelled yet and may raise it: Sanctuary's rebuy of Treasure Hunt, and
  keeping lands rather than playing them.
- The opponent can redirect Storm by discarding their own lands, which this model ignores.

### Round 8: Echoing Deeps, and the Sanctuary rebuy in the hand play-out

- **Echoing Deeps is an IR gap, not a walker gap.** Its compiled rules hold only `{T}: Add {C}`;
  "enter as a copy of a land card in a graveyard" is not in the IR. The walker already maps
  `copyEnteringPermanent`, so the edge will appear once the compiler emits the replacement.
- **Sanctuary rebuy in `hand_kill_turns`.** Once a land dig is in the graveyard, the play-out
  plays lands that count toward the rebuy land's untapped condition. That test is read through
  `enters_tapped`, with no land types in the code. The rebuy land is played as soon as it would
  enter untapped, and the dig goes back on top of the library. `rebuy=False` turns this off.
- **What-if Lightning Storm, mulligan for Treasure Hunt or Gamble:**

  | Case | T4 | T5 | T6 | T8 |
  |---|---|---|---|---|
  | Without the rebuy | 1.5% | 3.0% | 4.2% | 8.6% |
  | With the rebuy | 1.1% | 1.9% | 2.9% | 7.3% |

- **The rebuy costs the hand plan.** Each Island played to turn on Sanctuary is 2 damage taken
  out of the hand. A recast Treasure Hunt returns about 1.8 lands, so 3.5 damage. The user's
  fallback, "play a Maze or a Wasteland and recast Treasure Hunt", is the better line in this
  model. For the Field plan (`land_play`), the rebuy fires by turn 10 in 28.5% of games.

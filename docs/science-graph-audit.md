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
| Bullies A: Karn or Torpor Orb, then Dreadnought | **yes** (stopper family) | Stopper → Dreadnought: 2.2%, 15%, 24%, 30%, 36%, 42%. A 12/12 trample: lethal turn 5 unopposed (2 hits) | Urza's Saga does not tutor Dreadnought: its chapter abilities have **no edge** (gap W1) |
| Bullies B analogue (Dreadnought's trigger as a sacrifice outlet) | **partly** | Self-Destruct → Dreadnought: 12 damage once, "never lethal alone". Life's Legacy / Momentous Fall → Dreadnought: draws 12 | The fling is found. Combining it with the combat of another creature is not (gap L1) |
| Bullies C: a 1-drop, Blazing Shoal, then Blood for the Blood God! or Volcanic Salvo pitched | **partly** (pumpToDamage family) | Scamp / Fireblade Charger / Hero → Shoal pitching an 11–12 card: assembled 7%, 13%, 19%, 25% (turns 1–4) | Counted as "12 damage once, never lethal". The 12 combat damage of the attack before the sacrifice is missed (gap L1), and Scamp's "sacrifice on combat damage" is not read as the outlet (gap W3) |
| Dark Depths + Thespian's Stage (Marit Lage) | **yes** (copy family) | 0%, 1.4%, 4.1%, 18%, 24%, 31% with the land engines (Monte Carlo); one land a turn: 17% by turn 6 | none. Vesuva is rightly not a copy combo |
| Field of the Dead early | **yes** (names payoff, land engines simulated) | Field active: 0%, 0.6%, 4.7%, 18%, 33%, 51% (turns 1–6). One land a turn: 0% by turn 6 | Field by turn 5 in 33%: the user's "easy on turn 4 or 5" does not hold on this list. P(turn ≤ 3 given Manabond + Treasure Hunt in hand) is not yet asked of the search (step 3) |
| Treasure Hunt → lands in hand | **yes** | Exact law of lands revealed: mean 1.77, P(≥ 2) 42%, P(≥ 3) 27%, plus the nonland card (2.70 cards in all) | Manabond has **no edge** (gap W2), although the land simulation plays it |
| Mystic Sanctuary rebuy | **partly** | "Puts a dig back on top by turn 6": 25.5% | `find_loops` finds no loop: Loam + Sanctuary + Wasteland is an engine of one land drop a turn, not a free loop (gap S1) |
| Mana explosion (Lands) | yes | ≥ 4 lands on turn 2: 36%; ≥ 6 on turn 3: 37% | — |

Treasure Hunt's law is weaker than a quick guess suggests: with 39 lands to 21 nonlands left,
P(no land revealed) is 35%.

The other Mulch-type digs (Mulch, Winding Way) reveal four cards and give a mean of 2.6 lands.

## Gaps, classified

**Gaps in our classifier.** These are ours to fix. The IR is complete for each of them.

- **W1. Saga chapters.** `sagaChapterReached` triggers that grant abilities, and a chapter that
  searches the library with `chooseCards` then moves the card to the battlefield, give no edge.
  As a result Urza's Saga is neither a mana source nor a tutor for {0}/{1} artifacts
  (Dreadnought).
- **W2. Actions nested in `optionalAction`.** Manabond's "put all lands from hand onto the
  battlefield" and Scamp's "sacrifice it" produce no edge. This leaves two consumers missing:
  lands in hand → lands in play, and a self-sacrifice outlet.
- **W3. The combat-damage trigger (`combatDamageToPlayer`)** is not an event a line can chain on.
- **L1. Lethal layer: power spent twice.** A creature that attacks for its power and then dies
  for its power (Scamp, Fireblade Charger, Heartfire Hero) should count combat damage plus death
  damage. Today pumpToDamage lines count the death damage only, so 12 + 12 = 24 reads as "12,
  never lethal".
- **S1. Per-turn engines.** Repeatable value that costs one land drop a turn (Loam plus a
  self-binning land, Sanctuary re-entering) is not a free loop, so `find_loops` is right to miss
  it. The search needs an "engine per turn" class with its yield per turn.

**IR gaps, for the Oracle compiler.**

- **Glyph of Destruction**: no rules compiled.
- **The Last Agni Kai**: no rules compiled.
- Spider-Punk's riot choice (`applyRiotChoice`) is unmapped by our walker. It is IR the walker
  does not read yet, not a compiler gap.

The basic lands (Forest, Island, Mountain, Swamp) carry no rules. They are read through their
land types, so this is expected and not a gap.

## Plan that follows

1. Fix W1–W3 in the walker, generically, by IR kind.
2. Fix L1 in the lethal layer, generically, for power spent twice.
3. Add S1 to the line search.
4. Have the comparator read the lines (pieces, alternatives, P(turn)) in place of the dedicated
   readers of `dependency.py`.
5. Keep these gold cases as acceptance tests.

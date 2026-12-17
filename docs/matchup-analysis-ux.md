# Matchup analysis: readable for players

This is the vision and plan for the Learner's matchup analysis page (`apps/learner-web`, `MatchupAnalysis.tsx` and the `Matchup*.tsx` views). The goal is that a Friday-night player opens a matchup and understands, in plain words, what each deck wants to do, what stops it, and which cards matter.

The page is a reading aid. It never fixes a wrong number. Where the analysis is wrong, the page shows it as it is, and the fix goes to the science work (see "Not a UI problem" below).

## The user's verdict, December 2026

- **Plans:** the user likes this section a lot. It is the reference.
- **Graph:** "cool, but not very readable."
- **Details:** "could be much better presented."
- **Interactions:** "good but unreadable"; the presentation of the information needs real work.
- **Hands:** the user calls it bad, at least for Ruby Storm. "Hands to keep" will become a tab of its own later, not in this pass.

## Audit (Ruby Storm vs Azorius Tempo, Reanimator vs Death and Taxes, Dune Bullies vs Elves, 1440×900)

| Section | What a player sees first | What is unreadable or low-value |
|---|---|---|
| Plans | One card per line: its name in card names, a kind badge, a turn-by-turn bar chart, the opponent's answers as chips. The steps sit behind "Steps". | Little. The meta line under the title is dense ("lethal alone 0% by T10 · 49% online by T6 (typical T2) · exact odds"). |
| Interactions | A four-column table per side: Card, Cuts the line, How, When. | One row per (card, line) pair, so the same answer repeats once per line: Ruby Storm has 20 rows for 8 answering cards. The table overflows to the right at 1440 px. "When" reads "T4 vs line T2 · late", which needs decoding. Nothing says how much an answer matters, though the report already computes it. |
| Graph | A force-directed cloud of 60 to 72 nodes and 109 to 152 edges, five edge colours. | Every card and resource is placed by physics, so related cards are not near each other and edges cross everywhere. Long double-faced names ("Ral, Monsoon Mage // Ral, Leyline Prodigy") overlap. Five edge kinds is too many to tell apart. Clicking a card helps, but there is no way to follow a whole line. |
| Details | A list of "Resource: A, B → C, D (consumes, moves, reads)". | Engine words (consumes, moves, reads, condition), arrows with no subject or verb, no order of importance, and both decks mixed in one list. Small one-to-one links (for example "Life: Swords to Plowshares → Flooded Strand") weigh as much as the deck's main engine. |
| Hands | Keep and mulligan profiles, a hand tester, explosive starts. | It ignores the opponent: it is a deck analysis inside a matchup page. For Ruby Storm, the profiles are wrong because the line search does not see storm (see below). |

## Why Plans works

1. **One object, one card.** A line is one card on screen, never a row scattered across a table.
2. **The headline is a name a player knows.** The title is the cards of the line, with images on hover.
3. **A number has a picture.** The turn bars show "by when" without reading a percentage.
4. **The answer sits on the thing it answers.** The opponent's cuts are chips on the line they cut.
5. **The rest waits behind a click.** Steps, mana and notes are behind "Steps".
6. **Both decks side by side,** in the deck's colour (blue for me, orange for the opponent).

Every other section follows the same six rules.

## Decisions

### Interactions: one card per answer

- Group by the answering card, not by (card, line).
- The headline is a sentence: "**Force of Will** counters Ral, Empty the Warrens and Grapeshot: 3 of your 3 lines."
- The first line under it is why it matters, from numbers the server already computes (`cutEarly`): "Takes up to 17 points off your chance to be ready by T4." The cards are sorted by that number.
- Timing is a word: "in time", "too late" (castable T4, your line comes T2), or "sometimes late".
- The raw table moves behind "All answers, one row per line".

### Details becomes "Synergies": short statements

- One statement per resource and deck, in plain words: "**Grapeshot, Empty the Warrens and Storm of Memories** count the spells you cast this turn. 4 cards add to the count."
- Each resource has a plain noun and two verbs (one for what adds to it, one for what uses it). An unknown resource falls back to "add to / use".
- Sorted by size (cards that add × cards that use). Links with one card on each side go behind "Smaller links".
- The engine relation names (consumes, moves, reads, condition) are shown only in the expand.

### Graph: layered, one line at a time

What exists, and the choice:

| Technique | Verdict |
|---|---|
| Hierarchical or layered layout instead of force-directed | **Yes.** The graph is bipartite (every edge goes from a card to a resource), so four fixed columns read left to right: my cards, my resources, their resources, their cards. The order inside each column minimizes crossings (barycentre ordering), and the same matchup always draws the same picture. |
| Highlighted path for one line at a time (focus + context) | **Yes.** A row of line chips, taken from Plans: clicking "Ral" lights up Ral's cards, the resources they touch, the other cards on those resources, and the answers that hit them. The rest fades. Clicking a card still works. |
| Grouping by resource or axis | **Yes, through the columns:** resources are the middle columns, so cards that share one sit next to it. |
| Fewer edge kinds | **Yes.** Five colours become three plain words: "makes" (produces), "uses" (consumes and reads), "stops" (targets and cuts). |
| Progressive disclosure | **Yes:** the page opens on the whole picture, and a line chip or a card narrows it. |
| Edge bundling | No: with fixed columns, the edges between two columns are already parallel; bundling would hide which card goes where. |
| Small-multiples story of one line | Later, if the chips are not enough. It needs a step order that the graph does not carry yet. |
| Text or table alternative | Already there: Synergies is the text form of the same graph. The graph links to it. |

Card names show their front face only ("Ral, Monsoon Mage"); the full name and image stay on hover.

### Hands: hidden

The Hands tab leaves the matchup page. It analyses one deck without the opponent, and for Ruby Storm its numbers are wrong. The code stays (`MatchupHands.tsx`) for the future "Hands to keep" tab, which is not part of this pass.

### Tab order

Plans first (it is the reference and opens by default), then Cards, Interactions, Synergies, Graph.

## Not a UI problem: notes for the science work

Seen in Ruby Storm vs Azorius Tempo, on the play, Engine e3fb1a0a:

- The line search reads Ruby Storm's lines as single cards: "Grapeshot" alone is a burn line, "Empty the Warrens" alone makes one Goblin, "Ral" is a clock that kills on T22 in 20 hits. Storm count is not modelled, so the deck's speed shows "not by T10" and its consistency 0%.
- The best cards are Mountain, Ral and Sandstone Needle, because they are the mana of single-card lines. Rituals, Manamorphose and the cost reducers do not show as the engine.
- In the Hands tab, every keep and mulligan profile reads "lethal 0.0% by turn 10", and a random seven is 0% on every turn: the profiles follow from the same single-card lines.
- Details shows the right axis ("Spells on the stack": Grapeshot, Empty the Warrens and Storm of Memories read it), so the graph sees the synergy; the line search does not use it.

- Azorius Tempo's synergies read "Swords to Plowshares gains life" and pair it with the fetchlands that pay life. Swords gives life to the exiled creature's controller, the other player, so this link should not exist. That is an effect-graph reading gap, not a wording problem.

The storm gaps are the walker gaps the science team is fixing for rituals, impulse count and cost reducers (Learner draft PR #181). The page will show the fixed numbers once they land; nothing in the UI hides or patches them.

## Plan: ordered steps with go/no-go gates

Each step is one small PR, stacked on the previous one. No time estimates.

| Step | PR | Done when | Gate to go on |
|---|---|---|---|
| 1 | This document; Plans first and open by default; Hands hidden | Tests pass; the page opens on Plans | The user agrees with the six rules and the graph choice |
| 2 | Interactions as answer cards | Every answering card shows once, headline + why it matters; raw table behind an expand | Ruby Storm's answers fit above the fold at 1440×900 |
| 3 | Details → Synergies statements | No engine relation name in the first view; sorted by size | The user reads the Ruby Storm list without asking what a word means |
| 4 | Graph: layered layout, line chips, three edge words | Same matchup draws the same picture; a line chip lights up its line | The user finds a line's cards and its answers in the graph without help |
| 5 (later) | "Hands to keep" tab | Out of this pass | After the science fixes for synergy decks land |

### KPIs

- **Sections a new player understands without help:** the user reads each visible tab once, cold, and says yes or no. Before: 1 of 5 (Plans). Target: 4 of 4 visible tabs.
- **Sections whose first line is a plain sentence:** before 1 of 5, target 4 of 4.
- **Information above the fold** (1440×900, below the verdict): the number of distinct answering cards visible in Interactions without scrolling. Ruby Storm vs Azorius Tempo before: 0 (the table starts below the fold and overflows sideways); target: every answering card of the first deck.
- **Unreadable elements removed:** duplicated (card, line) rows in Interactions (Ruby Storm: 20 rows → 8 cards); engine relation words in the first view of Details (4 kinds → 0); graph edge kinds (5 → 3); a sideways-scrolling table (1 → 0).

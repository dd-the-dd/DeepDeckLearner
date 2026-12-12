# Line agent benchmark (proof of concept)

`LineAgent` (`src/deepdeck_examples/line_agent.py`) against `ForgeReferenceAgent`, played by
`scripts/line_agent_benchmark.py` on a private Engine. Best-of-three matches. In the 10 matches
of a seat the subject pilots that deck; the starter alternates. The control is the reference
against itself on the same decks, seeds and starts. Errors (timeouts, Engine failures) are left
out of the win counts. Intervals are 95% Wilson intervals.

## Iteration 1: all three levers, line-odds mulligan

- 80 matches per run, 4 in parallel, 30-minute timeout, no turn cap (Engine `maxTurns` 200).
- In this run the mulligan kept a hand iff P(line by T4) was at least the odds after one more
  mulligan.

| Matchup | Line agent pilots | Line agent: matches won (95% CI) | Reference on that seat (control) | Mulligan rate line / control | Avg winning turn line / control | ms per decision line / control | Errors line / control |
|---|---|---|---|---|---|---|---|
| Mill and surgical vs Izzet Delver | both seats | 9/20 (45%, 26-66) | 9/20 (45%, 26-66) | 55% / 38% | 13.1 / 12.8 | 14.4 / 10.1 | 0 / 0 |
| Mill and surgical vs Izzet Delver | Izzet Delver | 8/10 (80%, 49-94) | 9/10 (90%, 60-98) | 32% / 38% | 12.6 / 12.6 | 15.4 / 11.1 | 0 / 0 |
| Mill and surgical vs Izzet Delver | Mill and surgical | 1/10 (10%, 2-40) | 0/10 (0%, 0-28) | 77% / 38% | 15.7 / 17.0 | 13.1 / 8.1 | 0 / 0 |
| Dune Bullies vs Final land decks | both seats | 10/19 (53%, 32-73) | 10/20 (50%, 30-70) | 37% / 48% | 12.7 / 13.8 | 24.7 / 15.3 | 1 / 0 |
| Dune Bullies vs Final land decks | Final land decks | 0/9 (0%, 0-30) | 1/10 (10%, 2-40) | 62% / 57% | 17.0 / 20.5 | 28.6 / 18.7 | 1 / 0 |
| Dune Bullies vs Final land decks | Dune Bullies | 10/10 (100%, 72-100) | 9/10 (90%, 60-98) | 14% / 38% | 12.1 / 13.1 | 17.4 / 8.7 | 0 / 0 |
| Mono red bullies vs Mono-Green Lands | both seats | 8/18 (44%, 25-66) | 10/17 (59%, 36-78) | 68% / 34% | 20.0 / 21.1 | 21.5 / 7.9 | 2 / 3 |
| Mono red bullies vs Mono-Green Lands | Mono-Green Lands | 2/9 (22%, 6-55) | 5/8 (62%, 31-86) | 67% / 53% | 26.2 / 25.4 | 15.6 / 10.5 | 1 / 2 |
| Mono red bullies vs Mono-Green Lands | Mono red bullies | 6/9 (67%, 35-88) | 5/9 (56%, 27-81) | 70% / 18% | 17.8 / 17.2 | 28.2 / 5.7 | 1 / 1 |
| Death and Taxes (Yorion) vs Mono-Green Lands | both seats | 10/20 (50%, 30-70) | 8/18 (44%, 25-66) | 50% / 37% | 19.2 / 20.6 | 47.9 / 15.9 | 0 / 2 |
| Death and Taxes (Yorion) vs Mono-Green Lands | Mono-Green Lands | 0/10 (0%, 0-28) | 0/10 (0%, 0-28) | 64% / 59% | 25.0 / 25.0 | 21.5 / 15.1 | 0 / 0 |
| Death and Taxes (Yorion) vs Mono-Green Lands | Death and Taxes (Yorion) | 10/10 (100%, 72-100) | 8/8 (100%, 68-100) | 36% / 6% | 18.6 / 20.0 | 63.8 / 16.4 | 0 / 2 |

## Iteration 2: card-valued mulligan (partial, stopped early)

- Mulligan rule: keep iff (P(line by T4 and T6) + 0.12 for the card a mulligan loses)
  minus (the odds after one more mulligan), plus the reference's vote, is at least 0.
  - The vote is +/-0.10 to 0.25 by the reference's confidence.
- Inference is now over deck families: copies and lists at Jaccard >= 0.8 count as one deck.

### Mulligan-only lever

- Same limits as iteration 1, so it is compared with iteration 1's control: 29 of 40 matches
  played, 4 of them errors.
- The Mono-Green Lands seat of D&T vs Mono-Green Lands was not reached.

| Mode | Matchup | Subject pilots | Subject won (95% CI) | Control won (95% CI) | Mulligan rate subject / control | Overrides | ms/decision subject / control | Errors |
|---|---|---|---|---|---|---|---|---|
| line:mulligan | Dune Bullies vs Final land decks | Final land decks | 0/7 (0%, 0-35) | 1/10 (10%, 2-40) | 40% / 57% | mull 3/21 (keep 3, mull 0), bottom 3, play 0, target 0 | 31.9 / 18.7 | 3 |
| line:mulligan | Dune Bullies vs Final land decks | Dune Bullies | 9/10 (90%, 60-98) | 9/10 (90%, 60-98) | 38% / 38% | mull 0/29 (keep 0, mull 0), bottom 0, play 0, target 0 | 21.3 / 8.7 | 0 |
| line:mulligan | Death and Taxes (Yorion) vs Mono-Green Lands | Death and Taxes (Yorion) | 8/8 (100%, 68-100) | 8/8 (100%, 68-100) | 6% / 6% | mull 0/17 (keep 0, mull 0), bottom 0, play 0, target 0 | 65.3 / 16.4 | 1 |

### Not measured

- The play-order-only, targeting-only and all-three runs under the card-valued mulligan were
  not run: the run was stopped for upcoming Engine-performance and win-model changes.
- A control under new limits was started: 25-turn cap as a draw, 10-minute timeout, 2 in
  parallel. 12 of its 40 matches were played, and it has no line-agent run to compare against.
  - The Engine's `maxTurns` ends the whole session, not one game: a capped game is a draw and
    the match is scored on the games played.

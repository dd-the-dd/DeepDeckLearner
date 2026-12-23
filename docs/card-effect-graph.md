# Card effects as a resource graph: what the Engine exposes

This is a findings document, not a design. It answers one question: can the agents
build a graph of resources (cards in hand, lands, mana, creature power, graveyard, life,
the opponent's clock) from the Engine's own rules language, instead of reading English
text? Short answer: yes for most cards. The IR is precise, it reaches the agent at
decision time, and the main work is following bindings between choices and moves.

## 1. Where the IR comes from and who sees it

- **Compiler.** `POST /oracle/rules` (`external/deepdeck-engine/src/http.rs`) takes
  `{cardName, typeLine, oracleText}` and returns `rules` (executable rules only),
  `candidateRules` (all rules, executable or not), and per-ability `status` and
  `diagnostics`. It also returns `ruleCoverage` and `functionCoverage`. The schema is
  `canonical-rule-ir/v1`.
- **Learner decks.** When the Learner prepares a deck for a game
  (`jobs.py` `_refresh_playtest_deck_rules`, which calls `card_models.refresh_playtest_deck`
  and then `compile_oracle_rules`), every card gets its `rules`.
- **At game start.** `on_game_start(game, known_deck)` receives those definitions with
  `rules`. `DeckPlan.library` already holds them.
- **At decision time.** The Engine serialises `CardDefinition.rules`
  (`crates/deepdeck-engine-state/src/state.rs`, field `pub rules: Vec<Value>`), so every
  visible `Card` in an observation carries `card.rules` in the SDK. Hidden cards stay
  hidden. Nothing new is needed for our own deck or for visible permanents.
- **What can be missing.** If a deck reaches the Engine without compiled rules (another
  launcher, an old snapshot), `rules` is `[]`. A cheap safeguard would be to compile any
  definition with empty rules at `on_game_start` through `/oracle/rules`. That is an HTTP
  call, so it is better done when the deck is saved.
- **Before any game.** The IR depends only on the decklist, so a deck graph can be a pure
  function of the deck definitions. It can be computed and cached when a deck is saved,
  then shown to the user and to the agent studio's LLM as an automatic deck analysis:
  engines, converters, win paths and gaps. In a game, only the quantities need
  evaluating against the remaining library and the visible state.

## 2. Real IR excerpts

The JSON below is lightly compacted. `controllerOf(self)` stands for
`{"kind":"controllerOf","object":{"kind":"self"}}`.

**Treasure Hunt.** "Reveal cards until you reveal a nonland card, put them all into your
hand" compiles to two nodes. The stop condition is an explicit filter:

```json
{"kind": "spellAbility", "effects": [
  {"kind": "revealFromTopUntilCount", "bind": "revealedCards",
   "count": {"kind": "integer", "value": 1},
   "where": {"kind": "not", "operand": {"kind": "cardTypeContains", "value": "Land"}},
   "zone": {"kind": "library", "player": "controllerOf(self)"}},
  {"kind": "moveCards", "cards": {"kind": "boundObjects", "binding": "revealedCards"},
   "to": {"kind": "hand", "player": "controllerOf(self)"}}]}
```

From the remaining library, with K cards matching `where` and M others, the expected
number of cards is `count * M / (K + 1) + count`. For Treasure Hunt that gives
`L / (K + 1) + 1`.

**Manabond.** An end-step trigger. The "you may" is an `optionalAction`, and "if you do,
discard your hand" is a separate `onPerformed` list:

```json
{"kind": "triggeredAbility",
 "event": {"kind": "stepBegan", "step": "endStep", "player": "controllerOf(self)"},
 "effects": [{"kind": "optionalAction", "player": "controllerOf(self)",
   "actions": [
     {"kind": "bind", "id": "revealedHand",
      "value": {"kind": "cardsInZone", "zone": {"kind": "hand", "player": "controllerOf(self)"}}},
     {"kind": "revealCards", "cards": {"kind": "boundObjects", "binding": "revealedHand"}},
     {"kind": "moveCards", "bind": "movedOntoBattlefield",
      "cards": {"kind": "filterObjects",
                "objects": {"kind": "boundObjects", "binding": "revealedHand"},
                "where": {"kind": "cardTypeContains", "value": "Land"}},
      "to": {"kind": "battlefield", "player": "controllerOf(self)", "tapped": false}}],
   "onPerformed": [{"kind": "discardHand", "player": "controllerOf(self)"}]}]}
```

**Field of the Dead.** The distinct-name condition is a typed quantity, and the trigger
is a `oneOf` over "this enters" and "another land enters":

```json
{"kind": "triggeredAbility",
 "event": {"kind": "oneOf", "events": [
   {"kind": "enterBattlefield", "object": {"kind": "self"}},
   {"kind": "permanentEntered", "excludeSource": true, "player": "controllerOf(self)",
    "where": {"kind": "cardTypeContains", "value": "Land"}}]},
 "condition": {"kind": "compare", "operator": ">=",
   "left": {"kind": "countDistinctPermanentNames", "player": "controllerOf(self)",
            "where": {"kind": "cardTypeContains", "value": "Land"}},
   "right": {"kind": "integer", "value": 7}},
 "effects": [{"kind": "createTokens", "controller": "controllerOf(self)",
   "quantity": {"kind": "integer", "value": 1},
   "token": {"types": ["Creature"], "subtypes": ["Zombie"], "colors": ["Black"],
             "power": {"kind": "integer", "value": 2},
             "toughness": {"kind": "integer", "value": 2}, "abilities": []}}]}
```

The card also has a `replacementEffect` (`setEnteringState tapped`) and a `manaAbility`
(`addMana {C}`).

**Reanimate.** The target is declared up front, in a `castingDeclaration`. The life loss
reads the target's mana value through a binding:

```json
{"kind": "spellAbility",
 "declaration": {"kind": "castingDeclaration", "decisions": [
   {"kind": "chooseTargets", "id": "targetGraveyardCard", "minimum": 1, "maximum": 1,
    "candidates": {"kind": "cards", "zone": {"kind": "anyGraveyard"},
                   "where": {"kind": "cardTypeContains", "value": "Creature"}}}]},
 "effects": [
   {"kind": "bind", "id": "targetManaValue",
    "value": {"kind": "manaValueOf", "object": {"kind": "chosenTarget", "id": "targetGraveyardCard"}}},
   {"kind": "moveCards", "cards": {"kind": "chosenTargets", "id": "targetGraveyardCard"},
    "to": {"kind": "battlefield", "player": "controllerOf(self)", "tapped": false}},
   {"kind": "loseLife", "player": "controllerOf(self)",
    "amount": {"kind": "boundValue", "id": "targetManaValue"}}]}
```

**Brainstorm.** The put-back count is `minimum(2, cards in hand)`. The cards flow through
`chooseCards`, then `chooseOrder`, then `moveCards`, linked by decision ids:

```json
{"kind": "spellAbility", "effects": [
  {"kind": "drawCards", "player": "controllerOf(self)", "count": {"kind": "integer", "value": 3}},
  {"kind": "chooseCards", "id": "chosenZoneCards", "player": "controllerOf(self)",
   "from": {"kind": "cardsInZone", "zone": {"kind": "hand", "player": "controllerOf(self)"}},
   "count": {"kind": "minimum", "operands": [
     {"kind": "integer", "value": 2},
     {"kind": "countObjects", "objects": {"kind": "cardsInZone",
       "zone": {"kind": "hand", "player": "controllerOf(self)"}}}]}},
  {"kind": "chooseOrder", "id": "remainderOrder",
   "objects": {"kind": "decisionResult", "decisionId": "chosenZoneCards"}},
  {"kind": "moveCards", "cards": {"kind": "decisionResult", "decisionId": "remainderOrder"},
   "order": {"kind": "decisionOrder", "decisionId": "remainderOrder"},
   "to": {"kind": "library", "player": "controllerOf(self)", "position": "top"}}]}
```

**Lightning Bolt.** This is the simplest shape:

```json
{"kind": "spellAbility",
 "declaration": {"kind": "castingDeclaration", "decisions": [
   {"kind": "chooseTargets", "id": "targetDamageable", "minimum": 1, "maximum": 1,
    "candidates": {"kind": "anyTarget"}}]},
 "effects": [{"kind": "dealDamage", "amount": {"kind": "integer", "value": 3},
   "recipient": {"kind": "chosenTarget", "id": "targetDamageable"}, "source": {"kind": "self"}}]}
```

**Aluren.** A static `castingPermission` modifier that applies to each player, with a
filter on the candidate card:

```json
{"kind": "staticAbility",
 "activeWhile": {"kind": "inZone", "object": {"kind": "self"}, "zone": {"kind": "battlefield"}},
 "modifiers": [{"kind": "castingPermission", "players": {"kind": "eachPlayer"},
   "sourceZone": "hand", "withoutPayingManaCost": true, "asThoughFlash": true,
   "where": {"kind": "and", "operands": [
     {"kind": "cardTypeContains", "value": "Creature"},
     {"kind": "compare", "left": {"kind": "manaValueOf", "object": {"kind": "candidate"}},
      "operator": "<=", "right": {"kind": "integer", "value": 3}}]}}]}
```

Reliquary Tower likewise compiles to a static modifier:
`{"kind": "noMaximumHandSize", "player": "controllerOf(self)"}`.

## 3. Kinds used in our fixture decks

**Corpus.** The 80 unique cards of the three benchmark decks (Izzet Delver, Eldrazi,
Reanimator), compiled by the Engine at the submodule commit. The counts are the number of
cards whose rules contain the kind, so one card counts once per kind. Kinds that appear
only in the excerpt cards above are marked "outside the decks".

- **Rule kinds:** spellAbility 27, triggeredAbility 18, activatedAbility 16,
  keywordAbility 16, staticAbility 10, manaAbility 10, replacementEffect 7,
  keywordAbilityGroup 4, rulesMarker 2.
- **Effect actions:** moveCards 26, chooseCards 21, addMana 14, shuffleZone 10,
  lookAtTopCards 10, recordLibrarySearch 9, chooseOrder 9, drawCards 7, conditional 7,
  dealDamage 6, createTokens 6, emitAbilitySignal 6, bind 5, exilePermanent 4,
  destroyPermanent 4, counterSpell 4, counterStackObject 4, optionalEffects 4, revealHand 3,
  revealCards 3, discardCards 3, loseLife 3, modifyPowerToughness 3, grantKeyword 3,
  exileTargetCards 3, chooseColor 3, setEnteringState 3, tryPayCost 2, putEnteringCounters 2,
  installDelayedStepTrigger 2, forEachPlayer 2, chooseCardName 2, storeDecision 2,
  castSpell 2, and 1 each: revealFromTopUntilCount, mill, gainLife, putCounters,
  returnToOwnersHand, sacrificePermanent(s), copyResolvingStackObject, attachPermanent,
  addCardType.
- **Trigger events:** wouldEnterBattlefield 7 (replacements), spellCast 6,
  enterBattlefield 6, combatDamageToPlayer 2, oneOf 2, and 1 each: stepBegan, landPlayed,
  permanentEntered, permanentDied, permanentLeftBattlefield, cardsLeftGraveyard,
  becameTarget, spellCopied.
- **Static modifiers:** modifyPowerToughness 4, grantKeyword 3, additionalCastingCost 2,
  prohibitActivation 2, and 1 each: reduceCastingCost, cantBeCountered,
  setBasePowerToughness, attackEachCombatIfAble. Outside the decks: noMaximumHandSize
  (Reliquary Tower) and castingPermission (Aluren).
- **Costs:** tap 17, sacrificePermanent 15, payLife 8, discardCard 3, payMana 2, exileSource 1,
  tapPermanentsWithTotalPower 1.
- **Quantities:** integer 41, then references that need bindings (boundObjects 11,
  decisionResult 10), countObjects 5, minimum 4, colorCountOf 4, countDistinctCardTypes 2,
  countCards 2, manaValueOf 2, and 1 each: multiply, kickCount, countPermanents,
  countDecisionCardsMatching, countCounters, conditionalValue. Outside the decks:
  countDistinctPermanentNames (Field of the Dead).
- **Keywords:** alternativeCost 4, flying 2, trample 2, and 1 each: flash, flashback, delve,
  kicker, replicate, splice, prowess, equip, devoid, changeling.
- **No rules at all:** 7 of 80 cards. Basic and dual lands (Island, Swamp, Bayou,
  Underground Sea, Volcanic Island) have their mana implied by their land subtypes.
  Urza's Bauble and Koma's Coil (a token) have no executable rule.

**Throwaway prototype.** A walker built only to measure this (not committed) mapped every
node of a card into resource edges for: Eldrazi 24/27 cards, Izzet Delver 20/29,
Reanimator 16/27. Most of the gaps are `moveCards` whose cards come from a
`setDifference`, a `chosenCardName` filter or a surveil decision id, plus
`installDelayedStepTrigger` and `copyResolvingStackObject`.

## 4. Easy, ambiguous, missing

**Easy (direct mapping from IR to an edge):**
- **Into the hand.** `drawCards` gives hand +count.
  `revealFromTopUntilCount` + `moveCards(boundObjects to hand)` gives hand +E(stop filter,
  remaining library).
- **Mana.** `addMana` gives mana. `castingPermission withoutPayingManaCost` gives a mana
  edge with a card filter (Aluren). `reduceCastingCost` gives mana.
- **Clock.** `createTokens` gives creature power `quantity * token.power`; the creature
  type and power are in the token. `dealDamage` and `loseLife` (opponent) give damage.
- **Interaction.** `destroyPermanent`, `exilePermanent` and `returnToOwnersHand` give
  removal. `counterSpell`, `counterStackObject` and `counterStackObjectUnlessPays` give
  counter.
- **Converters.** `noMaximumHandSize` lifts the hand cap. `moveCards(filter Land) from
  hand to battlefield` turns hand lands into lands on the battlefield (Manabond).
  `discardHand` moves the hand to the graveyard.
- **Conditions and triggers.** `countDistinctPermanentNames`, `countDistinctCardTypes`
  and `countCards` are typed quantities: delirium and Field of the Dead can be evaluated
  against visible state. Triggers are typed events: `stepBegan endStep`, `landPlayed`,
  `permanentEntered where Land`, `spellCast`.
- **Costs.** Costs are explicit (`payLife`, `sacrificePermanent`, `discardCard`), so a
  fetchland's or Griselbrand's consumption is readable.

**Ambiguous (needs a convention):**
- **Card flow through bindings.** Cards move through bindings: `bind`, `chooseCards`
  (sometimes `from`, sometimes `candidates`), `chooseOrder`, `chooseTargets` in the
  `castingDeclaration`, `decisionResult` and `chosenTargets`. A walker must carry ids
  across steps; it cannot read a move in isolation.
- **Set algebra and named choices.** Atraxa and Spoils of the Vault move a
  `setDifference` of bound sets. Spoils also filters by `chosenCardName`. These are
  exact, but the quantity depends on a choice the agent makes later.
- **Optional effects.** `optionalAction` and `optionalEffects` (Manabond, Ponder's
  shuffle) say "may". A value model must take the best of using the effect or not.
- **Upper bounds.** `minimum` and `countObjects` (Brainstorm) are evaluable only with the
  current state. Without it, only an upper bound is known.
- **Split rules.** Some cards are split into several `spellAbility` rules (Ponder:
  look-and-order, then draw), so a card's effect is the sequence of its rules.
- **Generic removal edges.** Who controls a removal target is a declaration
  (`chosenTarget`), so a removal edge is "any permanent" until the actual target is known.

**Missing or outside the IR:**
- **Implied mana.** Basic and dual land mana is not in `rules`; it comes from the subtypes.
- **Parser gaps.** Urza's Bauble, Koma's Coil and some delayed or copy effects
  (`installDelayedStepTrigger`, `copyResolvingStackObject`) have no executable mapping.
- **Rules of the game itself.** Maximum hand size 7, the cleanup discard and the one land
  per turn are not in any card. The graph must add them as built-in edges.
- **Value.** The IR says what a card does, not what it is worth. Converting
  "lands on the battlefield" into "equity" still needs the clock model (`equity.py`) and
  the probability that each converter is available (battlefield, hand, draws from the
  remaining library).

## Implementation

`src/deepdeck_examples/effect_graph/` builds the graph from these findings:

- `build_effect_graph(deck_a, deck_b)` is a pure function of two compiled decklists
  (each card with its Engine `rules`) and returns JSON. Side "me" is `deck_a`.
- Nodes: `card`, `ability` (one per IR rule, plus implicit ones for a creature's body
  and a basic land's mana), `resource` per side (hand, library, graveyard, exile,
  lands, creatures, permanents, artifacts, mana, life, counters, stack), `event`,
  `condition`, `permission`, and `rule` for the game rules no card states (draw step,
  land drop, maximum hand size 7).
- Edges: `has`, `produces`, `consumes`, `moves` (with `via` the ability), `reads`
  (with `facet: distinctNames` for name-count conditions), `triggersOn`, `requires`,
  `enables`, `affects`, `targets` and `signals` (a resource announces its event).
- Every node and edge carries its side; every edge carries `provenance`
  (card, ability index, IR path). IR the walker does not know goes to `unmapped`
  with its path: nothing is guessed and no card text is read.
- Quantities stay IR expressions; `revealUntil` (Treasure Hunt) and `all` are added.
  Produce edges also carry `expected`, evaluated against their side's decklist.
- `analyze_effect_graph(graph)` lists synergies, chains of up to 5 abilities ending
  where a clock advances, anti-synergies, cross-side interactions and coverage.

The Learner serves it at `POST /api/v1/analysis/matchup` (`deckA`, `deckB`: deck version
ids) and shows it under Insights, "Analyse de matchup".

## Cast layer

Every card gets a `cast` node fed by `route` nodes, one per way to deploy it:

- **The card's own cost.** The hard cast uses `manaCost` (amount and colours) and the
  timing (instant or flash, else sorcery speed). Alternative costs come from the IR's
  `alternativeCost` keyword: pitch (`exileCard` from hand, life), Daze's
  `returnPermanentToOwnersHand`, and delve.
- **Routes through other cards of the same side.** These are found in the graph:
  - reanimation (`moves` graveyard → battlefield, with the card's filter), plus the
    ways to bin the card first: a chosen search to the graveyard (Entomb) or a discard
    outlet;
  - "put from hand onto the battlefield" (Show and Tell, Sneak Attack);
  - casting permissions (Aluren).

`castability.py` simulates the decklist with a seeded Monte Carlo and no Engine:

- seven cards on the play, then one draw and one land drop per turn;
- land colours come from basic types, the IR's `addMana`, and fetch targets;
- one-shot mana (Lotus Petal, Simian Spirit Guide) and rituals (Dark Ritual);
- the mana pool is per turn, and land accelerators (Manabond) bypass the land drop.

**Per route:**
- `turn80` is the turn by which it can be cast 80% of the time, given its pieces;
- `readyCurve` and `piecesCurve` give the natural odds;
- `tempo` is the effect per mana.

**Per card:**
- the intended route is the most reliable route whose pieces show up by turn 4 at least
  25% of the time;
- the hard cast is the fallback;
- zone values follow the routes;
- redundancy counts the cheap routes.

**Per deck:** a curve and tempo summary, and an earliest win turn from a simple clock.
Chains get `achievableTurn`.

**Interactions** are weighted by route cutting:
- graveyard hate removes graveyard routes;
- a counter removes the intended route's spell;
- Daze taxes;
- Wasteland and Stifle deny lands.

The weight is the mean delay, in turns, of the opponent's key threats.

**Limits:**
- Animate Dead's IR has no reanimation, so it is not a route.
- Random mill (Stitcher's Supplier, surveil) does not count as binning.
- The clock is deterministic and optimistic: one threat a turn, with no blockers or removal.

## Line analysis

`lines.py`, `line_odds.py`, `line_sim.py` and `hands.py` answer "which lines does this deck
have in the first turns, how likely is each, and which opening hands should it keep?".

**A line** is a goal plus the steps that reach it, read from the graph:

- **The goal.** A threat that advances the clock (power or damage at least 30% of the deck's best
  threat). Its impact is between 0.5 and 1, scaled by that clock.
- **The steps.**
  - the threat's cast routes: hard cast, alternative cost (no pitch), delve, land drop;
  - reanimation, followed by a way to bin the creature: a search (Entomb) or an outlet, with the
    creature in hand;
  - "put from hand" (Show and Tell);
  - casting permissions (Aluren);
  - for a condition (Field of the Dead's seven land names), the analysis chains that feed it.
- **Piece groups.** Each step is a piece group: any one of its alternatives, each with its own
  mana. Enablers that reach the same threats share a group, so "a reanimation spell" is Reanimate
  or Goryo's Vengeance.
- **Setup steps.** Binning, or an enabler permanent cast earlier, are paid on the turn before the
  deploy turn, or on the same turn.

**Exact odds** (`line_odds.py`). P(line possible by turn T) is a sum over the capped count vectors
of the cards seen by T: 7 + T - 1 on the play, 7 + T on the draw.

- **Weights.** The weights are the multivariate hypergeometric. A dynamic programme over the
  classes computes them. The classes are:
  - one per piece card (interchangeable alternatives share one);
  - one per kind of land, by the colours it gives the line and whether it enters tapped;
  - one per kind of one-shot mana;
  - rituals;
  - "other".
- **Mana.** With L lands seen by T, min(T, L) are in play: one drop a turn, and at most one new card
  a turn. So the mana on turn T is the best set of those lands plus the fast mana seen. The OR over
  mana plans needs no special case: Ancient Tomb on turn 1, or two lands on turn 2 with one more
  card seen, both fall out of the same sum.
- **Setup turn.** A line with a setup turn also needs the cards seen by T - 1. The last card seen is
  uniform among the n seen (exchangeability), so P(first n - 1 = a, n-th = j) =
  P(n seen = a + e_j) * (a_j + 1) / n. Each designated class is one more pass of the programme.
- **Cross-check.** `monte_carlo_curve` samples the same predicate.

**Monte Carlo, flagged as such** (`method: "monteCarlo"`):

- **Land-name condition.** A distinct-land-names condition depends on which lands are seen, not on
  how many, so `line_sim.py` plays it out turn by turn. It uses one land a turn and the supports'
  effects from the graph: an accelerator (Manabond), a reveal-until (Treasure Hunt) or a draw. An
  effect it does not know is noted, and only the card's presence counts.
- **Union over lines with such a condition.** The union over lines in a hand, when one of them has
  such a condition.
- **Baselines.** The baselines: a random seven, and a London mulligan to six that bottoms a card no
  line uses.

**The search** (`LineSearch`) is a best-first (A*) search:

- **Nodes.** A node is a partial line: its goal, the groups chosen so far, and the open
  requirements ("bin the creature", "meet the condition"). Each open requirement branches on the
  graph's options.
- **Priority.** The priority is impact × mean P(by turn 1..H) of the committed groups. This is an
  upper bound, because adding a piece or mana can only lower the odds. Turns before the earliest
  turn the line's mana allows (best lands plus all the fast mana) count as zero.
- **Pruning.**
  - A node below the threshold by the horizon (default 2% by turn 4) is pruned. Its reason says
    whether the pieces ("4 pièce(s), dont 4 à un seul exemplaire : 0,0 %"), the mana or the
    condition kill it.
  - Lines with the same pieces and mana are merged.
  - The search stops after 12 lines, 400 nodes or 20 seconds.

**Hands** (`hands.py`):

- **Evaluate a hand.** `HandEvaluator.evaluate(hand)` gives P(some line by T | these seven cards).
  It enumerates every multiset of the few remaining draws over "union classes": cards no line tells
  apart are merged.
- **Keep profiles.** A keep profile is the smallest set of pieces plus k lands that gives a line its
  earliest turn at 50%.
- **Mulligan profiles.** These are typical hands with no line, compared with the mulligan-to-six
  baseline.

**Endpoints.** The Learner serves the analysis at two endpoints:

- `POST /api/v1/analysis/lines` takes `deck`, plus optional `format`, `horizon`, `threshold` and
  `onThePlay`.
- `POST /api/v1/analysis/hand` takes `deck` and `hand` (seven names).

The search is cached per deck and parameters. The matchup page shows the lines of both decks in
"Lignes de jeu".

**Approximate:**
- no opponent and no mulligan inside the line curves;
- delve counts one graveyard card per turn;
- tapped lands: only an all-tapped set of lands loses one land's mana;
- fast mana is split greedily between the setup and the deploy turn;
- Reanimate's life loss is ignored;
- an Entomb route assumes a copy of the creature is still in the library;
- with land engines (extra drops, lands put from hand, digs, rebuys), lines are simulated: see "Land engines in
  every line".

### Later phases: design hooks

- **Lethal interaction and commitment.**
  - Every step already carries `committed`: the cards and mana spent up to it.
  - The weight of an opponent's answer at a step will be P(opponent has it by then) × the committed
    value. For example, Echoes of Eternity countered after Lion's Eye Diamond emptied the hand.
  - The opponent's odds come from the matchup graph's interactions and their own exact odds:
    the same `LineModel` with the answer as a piece.
  - Ordering the steps to test the opponent first means comparing the committed value at each
    vulnerable step across the orderings the setup/deploy phases allow.
- **Information leaked.**
  - Every step carries `reveals` (empty for now).
  - It will list what the step shows: a fetched basic type, a searched card (Entomb), a revealed
    hand (Manabond's `revealCards`), a cast spell.
  - The graph already has these as `revealCards`, `recordLibrarySearch` and `chooseCards` from a
    library. A line's leak is the union of its steps' reveals, with the turn.
- **Protection.**
  - A protection piece (Force of Will, Veil of Summer, Duress) is one more optional group on a line.
  - P(line survives) = Σ over the opponent's interaction count × P(our protection covers it).
  - Both sides' counts come from the exact hypergeometric over the two decklists. The matchup
    graph's interactions say which answer hits which step.

## Engine primitives across our decks (iteration 2)

Measured read-only over the 30 distinct main decks stored in the Learner (2002 card copies), each card compiled by
the Engine (`canonical-rule-ir/v1`). "Copies" weights a primitive by how many cards use it in the main decks;
"decks" counts the decks it appears in. A primitive is any `kind` inside rules, effects, costs, modifiers or events.

| Primitive | Copies | Decks | Cards |
|---|---:|---:|---:|
| `cost:tap` | 561 | 28 | 129 |
| `rule:triggeredAbility` | 546 | 29 | 199 |
| `effect:moveCards` | 515 | 29 | 148 |
| `rule:spellAbility` | 468 | 27 | 148 |
| `effect:addMana` | 439 | 28 | 107 |
| `effect:chooseCards` | 423 | 28 | 107 |
| `rule:keywordAbility` | 408 | 29 | 150 |
| `rule:manaAbility` | 373 | 28 | 84 |
| `rule:activatedAbility` | 355 | 28 | 104 |
| `rule:staticAbility` | 293 | 26 | 122 |
| `cost:sacrificePermanent` | 269 | 28 | 52 |
| `event:enterBattlefield` | 249 | 28 | 85 |
| `cost:payMana` | 237 | 25 | 103 |
| `effect:shuffleZone` | 231 | 25 | 63 |
| `effect:dealDamage` | 174 | 23 | 46 |
| `effect:drawCards` | 161 | 24 | 62 |
| `effect:lookAtTopCards` | 137 | 26 | 27 |
| `keyword:alternativeCost` | 100 | 19 | 13 |

Unmapped primitives before this iteration (copies / decks): `castAnyNumber` 59/12, `suppressTriggerCreation` 43/6,
`grantAbility` 39/13, `reduceOwnGenericCastingCost` 37/11, `installDelayedStepTrigger` 31/10,
`installDelayedZoneChangeTrigger` 25/4, `removeCounters` 22/6, `untapPermanent` 21/10, `copyStackItem` 20/7,
`addPlayerCounters` 19/3, `becomeCreature` 17/2, `additionalLandPlay` 10/5. All are now mapped. What is left:
`moveCards:boundObjects` 9/2 (Flickerwisp, Shallow Grave), `modifySubtypeSet` 9/3, `exileFromTopUntil` 8/2,
`takeInitiative`, `grantPermission` (Ragavan), `chooseOneEffect`, `ceaseToExist`, `ventureDungeon`, `goadPermanents`,
`cost:payLoyalty`.

### Coverage per deck (copies whose card maps with no unmapped primitive)

| Deck | Before | After |
|---|---|---|
| Final land decks | 38/61 (62 %) | 61/61 (100 %) |
| Mono-Green Lands | 28/60 (47 %) | 60/60 (100 %) |
| Mono red bullies | 26/60 (43 %) | 60/60 (100 %) |
| Mono red Blazing scamp | 25/61 (41 %) | 55/61 (90 %) |
| Dune Bullies | 37/60 (62 %) | 60/60 (100 %) |
| Power creep | 40/72 (56 %) | 72/72 (100 %) |
| Izzet | 32/60 (53 %) | 45/60 (75 %) |
| Toph (commander) | 61/100 (61 %) | 87/100 (87 %) |
| Reanimator | 56/61 (92 %) | 61/61 (100 %) |
| All 30 decks | 1431/2002 (71 %) | 1833/2002 (92 %) |

### New mappings (generic, by primitive)

- `additionalLandPlay` (Exploration, per turn) and `grantAdditionalLandPlays` (Summer Bloom, once) → resource
  `landDrops`, edge attributes `perTurn`, `landDrop`.
- `bind libraryTopCards` + `chooseCards` (Mulch, Winding Way, Malevolent Rumble) → quantity
  `{"kind": "revealTake", "count", "take", "atMost"}`; the rest moves as `revealRest`.
- `playLandsFromGraveyard`, graveyard→hand/library moves (Life from the Loam, Mystic Sanctuary) → `recurs` edges
  (with `position`).
- `cantBeCountered` (static, one-shot or mana spend restriction: Boseiju, Mistrise Village), `grantWard`,
  `preventDamage` → `protects` edges.
- `becomeCopyOfPermanent` / `copyEnteringPermanent` (Thespian's Stage / Vesuva) → `copies` with `entering`.
  Dark Depths: `countCounters(self) == 0` is a `counterGate` condition, so Depths is never online by itself; the
  `copy` line family plays a copier that does not enter (Stage) on it.
- `suppressTriggerCreation` caused by `enterBattlefield` (Torpor Orb, Karn) → `perm:{side}:stopsEnterTriggers`
  with `enables … stops="enterTriggers"`.
- `dealDamage` / `drawCards` amounts read from a power: `powerOf` = `triggering` (Stalking Vengeance), `self`
  (Heartfire Hero, Cacophony Scamp), `ownCreature` (Self-Destruct), `sacrificed` (a sacrifice paid as an additional
  cost that binds `bindPowerAs`: Life's Legacy, Momentous Fall, Fling-likes).
- Alternative cost "exile a card from hand, X = its mana value" (Blazing Shoal) → `alternativeCosts[].pitchX`.

### Power that does not stay (Phyrexian Dreadnought)

A triggered ability on entering (or upkeep) that sacrifices its own card unless a cost is paid is a **rider**
(`loseSelf`): the card's power is kept as `riderPower` and its clock power is 0. A lone Dreadnought is never a
threat, and the cast layer never plans it. Lines convert the 12 power instead:

- `stopper`: Torpor Orb / Karn stop the trigger → a 12/12 (Mono red bullies: 14.6 % T2, 44.7 % T6 on the play);
- `deathTrigger`: Stalking Vengeance converts the death into 12 damage;
- `fling`: Self-Destruct sacrifices it in response, damage = power;
- `powerToCards`: Life's Legacy / Momentous Fall sacrifice it in response, draw 12. Weighted as card advantage
  (half the weight of a clock), never as a win. Dune Bullies: 4.9 % T2, 8.5 % T3, 21.7 % T6 on the play.
- `pumpToDamage`: a creature dealing its own power when it dies (Scamp, Hero) + Blazing Shoal pitching a red card.
  **Shoal cannot pitch Dreadnought**: it is colourless and Shoal exiles a red card. In Mono red bullies the real
  fodder is Blood for the Blood God! (MV 11, red) and Volcanic Salvo (MV 12). 10.5 % T2, 31.2 % T6 on the play.
  The death itself (sacrifice, block) is assumed, as noted on the line.

Why Scamp and Heartfire Hero appeared in a "Power creep" plan: they were the opponent row (Mono red Blazing scamp)
of that matchup; the cast layer lists both sides.

### Exact laws and explosive starts

`distributions.py` gives exact laws: draw N (hypergeometric), reveal until a stop card (negative hypergeometric,
P(X ≥ k) = C(M, k) / C(M + K, k)), reveal N and take the matching ones (with a cap). Treasure Hunt with 40 lands and
20 nonlands: P(≥ 2, 3, 4, 5, 6 lands) = 44.1 / 28.9 / 18.7 / 12.0 / 7.7 %. The report shows, per draw or dig card,
the exact law of lands it brings (`digs`).

The whole land engine (extra land drops, Manabond dumping the hand, digs, Stage on Depths, Field of the Dead names)
is a joint state over hand, library and battlefield. The exact Markov chain lost 43 % of its mass by turn 4 at
ε = 1e-5 and took minutes at 1e-7, so `land_play.py` plays it out by **Monte Carlo** (3000 games, fixed seed,
labelled `monteCarlo`): lands and distinct names per turn, P(≥ 6 lands by T3), P(Field active by T4),
P(Marit Lage by T2 / T3). Final land decks on the play: 30.0 %, 16.8 %, 0.17 %, 1.8 %; on the draw: 37.3 %,
22.2 %, 0.33 %, 2.3 %. The line search also runs both on the play and on the draw (horizon 6 by default).

Still approximate: the explosive play-out (Monte Carlo, greedy policy); Field of the Dead's names condition (Monte
Carlo); the death of the `pumpToDamage` creature is assumed. Line odds of decks *without* land engines ignore the
extra cards seen by draws (they count only the natural draws); with land engines, see below.

### Land engines in every line

The explosive starts used to be a side report: the lines kept one land a turn, so Final land decks' Stage → Depths
line showed 0 % by T3 even though Forest, Manabond with Depths and Stage in hand makes Marit Lage on turn 2.
`land_play.LandEngine` now applies the deck's land engines to **every** line, read from the graph's primitives:

| Primitive (graph) | Cards | In the play-out |
|---|---|---|
| `produces → landDrops`, `perTurn` | Exploration | one more land drop each turn from the next turn (and this turn) |
| `produces → landDrops` | Summer Bloom | extra drops this turn |
| triggered `moves hand → lands` | Manabond | end step: every land in hand onto the battlefield, the rest discarded |
| `produces → hand`, `revealUntil` (others to hand) | Treasure Hunt | reveal until a nonland, all to hand; a reveal whose other cards go to exile (Spoils of the Vault) is a tutor, not a dig |
| `produces → hand`, `revealTake` | Mulch, Winding Way | take the matching ones, the rest milled |
| `moves graveyard → library`, `position: top` | Mystic Sanctuary | puts the best engine spell back on top (a dig first), drawn next turn; only when it enters untapped if its trigger says so (`entersUntapped` on the ability node), untapped when its replacement's condition holds (`untappedWith`: three other Islands) |
| non-entering `copies` + counter gate | Thespian's Stage + Dark Depths | the copy combo as soon as {2} and the Stage are free |

**Trace.** `LandPlay.play(order)` plays one library order out turn by turn (fixed greedy policy, see the module) and
returns, per turn, the cards usable (seen, drawn or dug, minus discarded or milled), `caps` (lands that can be in play:
on the battlefield at the start of the turn plus the turn's land drops), lands and names on the battlefield, and the
copy combo's and names payoff's turns. A land that lets an uncast extra-drop or dump spell be cast is played first
(Forest before Stage when Manabond waits).

**Lines.** `LineModel.possible(turn, prev, new, lands=(cap T-1, cap T))` is the exact predicate with the land count
given; the engine play evaluates it on the trace's cards and caps (the engine's own spells are paid on earlier turns,
nothing dug this turn counts until next turn; the copy combo and the names payoff also take the trace's own turns).
A line's first turn in an order is the **better of one land a turn and the engine play** (the pilot chooses: Manabond's
discard or Mulch's mill never makes a line slower). One trace per order, shared by every line (common random
numbers): the line search (2000 shuffles, seed `SEED`), the matchup's `UnionOdds` (1500), the lethal clock, the
card values (a blanked card that is neither a land nor an engine spell reuses the order's trace), the opponent's
replays (a destroyed land is one land fewer in play for the engine play) and my answers' timing. A line's curve is
its exact one-land-a-turn curve **plus the engine's gain** measured on the shared shuffles (P(better of the two by T)
− P(one land a turn by T), same samples: a control variate, so only the gain carries sampling noise); it is
labelled `monteCarlo`, keeps the exact curve as `exactCurve` and says so in a note. A names condition (Field of the
Dead) is the trace's own turn. With engines, a condition's support chains all reach that same turn, so one line per
condition is kept (the others named in its notes). Decks without these primitives (a plain draw, a creature's
trigger or a tutor's reveal do not count) are unchanged and exact.

**Interaction.** `availability` of my answers uses the engine (dug Wastelands and Mazes count, their mana from the
engine's lands); an attack tax counts the copies drawn or dug by each of their turns (`copies_in_play`); a utility
land's row says how often the extra drops leave room for it by my turn 2 without costing the plan its land drop
(`spare_drop`).

**Explosive starts** now read the same traces and add P(≥ 4 lands by T2) and the rebuy rate.

Still approximate: a greedy policy (no sequencing search, Winding Way always names lands and creatures together),
the dump discards the rest of the hand whenever two lands or more wait, the engine's own mana is not shared with the
line on the turn it is cast, Sanctuary's Islands are counted from type lines (a fetch land is not an Island), hand
evaluation per line (`known` hand) stays exact, Mole Man's and Field's token rates do not grow with extra lands, and
Life from the Loam / Crop Rotation are not simulated.

### Engine parser gaps found

- The Tabernacle at Pendrell Vale: the upkeep tax is granted to *creatures* instead of lands.
- 16 cards fail to compile (all modal double-faced or split cards: Brazen Borrower, Tamiyo, Expansion // Explosion,
  Give // Take, Sea Gate Restoration…), and 95 compile to no rules.
- Slumbering Trudge with X = 0 is a castable 6/6 on turn 1: stun counters do not appear in the IR as a gate.

## Matchup interaction values

`effect_graph/interaction.py`, used by `matchup_report.card_values` (the Cards tab). An answer's value is
the opponent's win chance it removes — the drop of their P(dead by T6 / T10) — and that depends on how
their plan is built. Every family replays the opponent's lines on the sampled library orders of their
`UnionOdds` (common random numbers) with a changed predicate, then weights the drop by my odds of having
the answer in time. All of it is read from the Rule IR, never from card names.

| Family | Read from the IR | Model |
|---|---|---|
| Land denial (Wasteland, Ghost Quarter, Boseiju) | targeted `destroyPermanent`/`exile*` whose filter names `Land`; a `chooseCards` in the target controller's library + `moveCards` to their battlefield is a replacement | from T2 (or when a paid one is ready), I destroy the legal land among the ones they have seen that hurts most (`∀` targets): the land is removed *and* a land drop is lost, i.e. `LineModel.possible(T − 1, counts − land)`; a replacement gives them a land of the filter back while their library holds one (deck thinning). Two copies: a second land at T3. Weighted by P(I can use it by then). |
| Attack tax (Maze of Ith) | a non-sacrificing activated/triggered ability on a permanent whose target filter has `isAttacking` and that prevents the target's combat damage (`recipientAlsoSource`) or removes it from combat | with N in play their creature lines need N + 1 attackers before the clock starts (legendary threats count once, repeated token makers one per turn online, other creatures per copy seen). Non-combat families (`fling`, `pumpToDamage`, …) and hexproof/shroud/protection threats are untaxed; indestructible or huge ones are taxed (it does not kill). Mixed over P(N = n in play by their turn T). |
| Counter | `counterSpell`/`counterStackObject`; `counterTax` (Daze) is a soft counter | a line is stopped only on a group every alternative of which is cast as a spell the counter can target (roles `inHand`, `pitch`, `land`, `supportLand`, `copy` are not cast); they then need a second copy of that piece. Lands, abilities, put-onto-the-battlefield routes keep their odds ("can't stop … don't use the stack"). A soft counter delays a line one turn at most. Per sample, weighted by P(I can cast it at their first line's turn). |

**Timing.** `use_of` reads how the answer is used (spell: its cost or a free alternative cost; land
ability: a land drop + activation; channel: from hand, so that copy is no mana) and `availability` gives
P(I can use it during their turn T) from the exact line odds of a one-piece "line". A removal cut now
counts a sample only when the answer is usable by the turn their first line comes
(`matchup_report.timed_removed`); when that keeps less than half of the untimed value the reason says so
("mostly a land: bounces at 4 mana (rarely ready by T6) comes after their T3 lines"), and a land with an
answer is never shown as a bad card for it: it is a mana source first.

**Exchanges.** For each cut, cards and mana I spend (`Use`: Force of Will = 2 cards, 0 mana; a permanent
that repeats it = 0 cards) against what the opponent loses (`invested`): the removed goal takes with it the
spells the line spent on it (Show and Tell + Griselbrand = 2 cards, 3 mana), another piece only itself, a
bounce gives the card back, a counter takes the spell only. Value already banked on entering or casting
(`banked`: draws, cards put into hand — a choice among cards looked at counts half — cards taken from my
hand; minus cards its leaving gives back) is no longer theirs to lose. The card's exchange is averaged over
its cuts by line odds, and scales its removal and counter value by `1 + 0.1 × (cards + mana / 2)`, clamped
to [0.5, 1.5] (`EXCHANGE_WEIGHT`): win chance removed stays the main metric.

**Early turns.** The Cards tab reads a card's own value where an opening hand can foresee the game: T2, T3
and T4 (`lethal.EARLY_TURNS`). `dropEarly` is the drop of P(the plan is online by T) — some line assembled,
land-engine play-outs included (`UnionOdds.online`) — with the card's copies blanked, on the same shuffles
(`UnionOdds.blank`); the interchangeable-cards table uses the same three turns. The long-term effect stays a
tag: `turnShift`, how much later the mean lethal turn comes without its copies. Answers add `cutEarly`, the
points of the opponent's plan by T2–T4 they stop in time: removal counts the samples whose plan is online by T
only through the cut lines, when the answer is usable by the turn the first one comes (`timed_early`); land
denial and counters replay the online turns with the answer (`Replay.union_online`); an attack tax has none (it
slows their damage, not their plan). Labels: **good** from 3 points of the early plan carried, or 3 points of
`cutValue` or `cutEarly`; **bad** when under 1.5 points of all of them, out of the lines or under half a point
of the plan, and moving the lethal turn by less than a quarter turn (`LATE`; a card that only matters late is
neutral and says so). Rows sort by the best early drop plus the larger of `cutValue` and the best `cutEarly`.

Rows carry `interactions` (`removal`, `denial`, `tax`, `counter`: value, `dropEarly`, sentence) and `exchange`
(`cards`, `mana`, `against`); `cutValue` is their sum. Approximate: one counter per card, my own land lost
to Wasteland is not charged, a pitch card is assumed available, condition lines (Field of the Dead) lose the
destroyed land but not the land drop, and the verdict's interaction share is still untimed.

## Lethal turn, clocks and locks

A line coming online is not a win: it installs a threat. The verdict, the plans, the card values and the
hands now use the turn the opponent is dead (`lethal.py`), on a 10-turn horizon (`LETHAL_HORIZON`); the line
search keeps its 6-turn deploy horizon.

**Threats.** Each line's goal is read from the IR (`threat_of`): its bodies (power, toughness, keywords from
`keywordAbility` and `keywordAbilityGroup`, tokens), a token it keeps making (Field of the Dead, Mole Man), damage
on arrival (`fling`, death triggers: `burn`), cards drawn (`powerToCards`: an `advantage`, no damage), or a lock
piece. The first hit comes the turn after it is online unless it has haste (its own or an enabler's), plus the
stun delay. `offset` = turns from online to 20 damage; a `kill` is lethal on its first hit (Marit Lage: made on
turn T, lethal T+1), a `clock` needs several (Phyrexian Dreadnought: 2 hits; Wastescape Battlemage: 10).

**Exact and simulated.** One line alone, unopposed: its exact online curve shifted by its offset
(`alone_curve`). The deck: Monte Carlo over shared library orders (`Clock.lethal`), one new threat a turn (the
one that adds most damage by the horizon; a kill first), copies counted only as seen, legendary and token makers
once, then combat. The goldfish curve (unopposed) is the upper bound.

**Opposed.** `defense_for` gives the opponent, per sample, their own creatures as blockers on the turns their
lines put them in play (all held back to block: pessimistic for the attacker), their removal and counters from
the cut layer on the turn each is ready (weighted by its odds), and their attack taxes (Maze of Ith: the biggest
attacker it can target). Blocks: fliers only by flying/reach, menace needs two, trample carries the excess,
chump blockers die. That is the `speed` and `consistency` of the verdict.

**Advantages.** A clock is reported with card and mana advantage: "clock installed T2: Thought-Knot Seer, 4
dmg/turn → lethal T7 unopposed (5 hits)".

**Locks.** `locks.py` reads static abilities: activation prohibitions by type (Collector Ouphe, Stony Silence,
Null Rod), type changes (Mycosynth Lattice), land subtype setting (Blood Moon), minimum and extra costs
(Trinisphere, Thorn of Amethyst). A lock line is a piece class alone, or a type change with the prohibition it
extends. `plan_lock` applies the lock to my deck (`locked_view`: dead lands, Moon lands make only {R}, mana from
permanents stops, from hand does not), searches my lines again under it (same A*, exact odds) and my answer lines
(a card of mine that removes a piece and can still be paid for under the lock, exact). In each sample, from the
turn the lock is in play my new threats come only from those out lines, my creatures already in play keep
attacking, and an answer ends the lock. If I am not dead-ahead by the horizon, the lock wins on its assembly
turn. Out lines are structured (`outLines`: groups, costs, curve) so an agent can recompute them from a game
state. A free-casting engine (Aluren: static `castingPermission` without paying mana) wins on assembly unless I
see an answer in time.

**Cost.** Validation pairs on 1500 samples: a matchup report went from 35–72 s to 100–156 s (lethal rows over 10
turns, opposed simulation, lock searches of ~10 s each at most).

**Approximate.** Blockers always block (no racing decisions); removal hits the biggest legal target; one new
threat a turn; pump spells and equipment are not added to the clock (except a line's own rider); life gain,
poison and mill are not modelled; locks are read only from compiled statics (Karn, the Great Creator's static
does not compile yet).

## v2: the effect graph as an executable Petri net (`deepdeck-effect-graph/v2`)

v1 says which resources a card touches. v2 makes the graph *executable*: a marking (tokens per
place) can be read from a live decision, transitions fire, and a relaxed reachability over the
net estimates how far `Victory(me)` is. It is the base of Playbook v3 and the heuristic of the
planned A* (later AO\*/expectimax) over cloned Engine states. Code:
`src/deepdeck_examples/effect_graph/petri.py` (the net, its semantics, the marking; it re-exports the
`petri_*.py` modules, one per rule family, listed in its docstring) and
`relaxed.py` (h). The net is read from the v1 graph (`build_effect_graph`, `walker.py`): no IR
reading is forked, except three fields v1 does not keep (activation costs such as tap and
sacrifice itself, mana colours, the statics' modifiers). No card is named in the code.

### The net

- **Places, per side.** Cards by name and zone (`hand:me:Brainstorm`, `lib:`, `bf:` untapped,
  `tapped:`, `new:` summoning sick, `gy:`), zone counts (hand, library, graveyard, exile, lands,
  creatures, artifacts, permanents), mana by colour and in total, the anthem bonus (`anthem`) and
  the pumps until end of turn (`powerEot`), the storm count, counters that only grow (`lifeLost`,
  `lifeGained`, `poison`, `libOut` = cards removed from the library, `wins`), and the rule
  parameters: land drops left, extra-land permissions, hand-size limit, "no maximum hand size",
  attacks left, draw requests, once-per-turn uses (`once:`), starting life and library size. The
  combat places per creature kind are listed under *Combat* below.
- **Transitions.** A cast per card (plus a flash variant when a timing static allows it, and one
  per alternative cost), a land play (from the graveyard too with that permission), one per mana
  ability and colour choice, one per activated ability, one per non-enter trigger (enter triggers
  fold into the entering), a cast from the graveyard per graveyard keyword (flashback, escape,
  jump-start, retrace), a draw per library card (all outcomes kept), the combat transitions, and
  the control net's passes. Storm multiplies a spell's outputs by `1 + storm count`. Costs are weighted input arcs; the generic part of a mana cost is an arc
  expression of the marking (a reducer subtracts its tokens, affinity subtracts the artifacts, a
  tax adds). A move that takes a card by name (tutor, fetch, reanimation) becomes one transition
  per matching card.
- **Control net.** One phase token per game runs through the 13 steps of every player's turn
  (the first-strike damage step included);
  `pass` moves it. Casts read (do not consume) a window place: `window:sorcery:p` in p's main
  phases, `window:instant:p` in every step with priority.
- **Reset and transfer arcs on passes.** Every pass resets the mana pools. The pass into a
  player's untap transfers `tapped:` to `bf:` and `new:` to `bf:`, resets the land drops to
  `1 + extraLand`, refills `once:` places. The pass into the draw step adds a draw request. The
  pass out of cleanup discards the hand count down to the limit (an arc weight
  `max(0, hand − limit)`, zero with "no maximum hand size"), resets `powerEot`, the storm count and
  every creature's DamageMarked (like the mana pool). The combat passes are under *Combat*.
- **Statics, four families** (counted per net in `staticFamilies`): *permission* (tokens added
  while the source stays: extra land drop, no maximum hand size, lands from the graveyard);
  *prohibition* (an inhibitor guard on the targeted side's casts, activations, draws, ...);
  *cost* (a term of the generic arc weight: a reducer, or a tax); *timing* (a flash cast reading
  the instant window and the permission, or an inhibitor on instant-speed casts). Anthems
  (`modifyPowerToughness`) add to `anthem:p`, which every attacker of p adds to its power.
- **End of the game.** Each player starts with one `Alive` token. A loss (urgent, fires once: a
  state-based action) resets the loser's `Alive` and gives +1 to every player still alive; `claim`
  trades n `Alive` (n players) for `Victory`. "You win the game" makes each opponent lose. Losses
  are thresholds on counters that only grow: `lifeLost ≥ startLife + lifeGained`, `poison ≥ 10`,
  `libOut ≥ libSize` and then a draw request. If everyone left loses at once, nobody reaches n: a
  draw, with no special rule.
- **Marking from a decision.** `marking_from_decision(net, {"playerId", "observation"})` reads the
  same observation the agents get: hands (the opponent's as a count), battlefields (tapped,
  summoning sick, live power with modifiers and counters), graveyards, exile, mana pool, step and
  active player, `landPlaysRemaining`, `maxHandSize`. My library is my list less what is visible.
  Thresholds are set from now: life lost 0 against the current life, cards removed 0 against the
  current library.

### Combat

Creatures are coloured tokens grouped by **kind**: a card name, a token a card makes
(`token:{card}:{index}`), or `unlisted` per side for a creature no list names (power 0, its live
power carried by the kind's `boost`). A kind has its power, toughness and combat keywords; its
tokens move through `bf` (Untapped), `tapped`, `new` (summoning sick), `atk` (Attacking), `struck`
(between the two hits of double strike), `done`, `blocking`, and the pair places
`pair:p:a:q:b` (BlockedBy: an attacker kind and the blocker kinds on it). `dmg` is DamageMarked.
Identical creatures are interchangeable: the choice is how many of a kind attack (k + 1 options),
not which subset, so a swarm of 50 tokens is one attack transition fired up to 50 times.

- **Attack** (`attack:p:a`, batch): `bf → atk`, spending one of `attacks:p`, read in p's
  declare-attackers step. `attacks:p` is set to the creatures on board when that step begins and
  reset when it ends; summoning-sick creatures sit in `new` and cannot attack.
- **Block** (`block:p:a:q:b`, the defender's choice, batch): `atk:p:a` plus the blocker tokens
  `bf:q:b` into the pair, in the declare-blockers step. Flying needs a blocker with flying or
  reach; menace needs two (pairs of kinds `b1+b2`). Each kind blocks one attacker.
- **Damage**, per damage step of the kind (first strike: the first-strike step; double strike:
  both; else the regular step). An unblocked attacker (`hit`) adds `power + anthem + boost` to the
  defender's `lifeLost`; lifelink adds the same to its controller's `lifeGained`. A blocked pair
  (`strike`) adds the power to the first blocker's `dmg`; deathtouch marks its whole toughness;
  trample marks only what is lethal (`min(power, lethal)`) and sends the excess to `lifeLost`.
  The blockers strike back the same way. Hits and strikes are urgent with a higher priority than
  state-based actions: all of a step's damage is dealt before any death is checked, so the damage
  is simultaneous, and first strike kills before the regular step's blocker strikes.
- **Death** (`die`, urgent): `dmg ≥ toughness` sends the creature to the graveyard (a token or an
  unlisted creature only to the graveyard count).
- **End of combat**: attackers go to `tapped` (to `bf` with vigilance), blockers back to `bf`,
  `unblockedHits` and the owed strikes reset. Pumps until end of turn (`powerEot`) land with the
  first unblocked hit. Cleanup resets `dmg`.

The defender is the next player (the opponent with two). The agent's combat plans
(`combat_plan.py`, `combat_game.py`) are untouched; this is the net's model for the coming search,
where blocks become an opponent (min) node with identical creatures grouped.

### h, the relaxed heuristic

Tokens are never removed (consumption, resets ignored); prohibition guards and tax terms are
ignored; a weight that reads the marking takes its optimistic value between `lo` (initial tokens)
and `hi` (all tokens ever received). A transfer moves what entered its source and was not moved
yet. The opponents' own actions (casts, abilities, attacks, **blocks**) are left out of my h: they
are their choices (a relaxed opponent paying 7 life into my win is no plan); the search's opponent
nodes handle them. Every attacker is unblocked in h, so h stays optimistic and admissible whatever
blockers the opponent has. A batch transition (an attack, a hit) fired k times in one layer costs
one action: declaring 20 goblins is one decision.

- **The opponent's unseen draws** (`Relaxation._moves`): one move with what every card they may draw gives,
  that is a card less in the library, one more in hand and the triggers on the draw, never a card of my
  choice. So a win by a draw from the empty library has a finite `h`; it was cut as lost before. The
  draws of the opponent's own turns are left out: decking it turn after turn is no plan.
- **Plain delete relaxation** (`budgets=False`): each layer fires every applicable transition once.
- **Budgets** (`budgets=True`, default): a transition that spends a *conserved* place (a card, a
  land drop, the phase token, mana, a draw request) may spend only the tokens that place ever got;
  in a layer every consumer may spend what is free (all outcomes of a draw at once) and the layer
  spends the largest claim. Still a relaxation, much tighter: turns cost their passes, a card in
  hand is cast once.

`hmax` is the first layer where `Victory(me)` holds. `h` is an FF-style relaxed plan extracted
backwards: a sub-goal "place ≥ k" takes the earliest achievers, repeated `ceil(k / output)` times;
an output that reads the marking (the attack deals the power on board) asks its places for their
share. `h = inf` when no transition that never fired can become applicable (a safe cut, checked
after a whole round of the turn with nothing new; the round's growth is extrapolated linearly to
skip the waiting). The relevant cards (the outs) are the cards of the plan's transitions.

Unit tests (`tests/test_effect_graph_petri.py`; combat in
`tests/test_effect_graph_petri_combat.py`): land drop and Exploration (real IR), mana
emptying between steps, the hand limit with and without Reliquary Tower (through a marking read
from an observation), the 2- and 4-player death cascades (exact firing and h), a simultaneous loss
(no claim, `h = inf` for both), a mill win reachable through `libOut ≥ libSize` and unreachable
through the zero test `lib ≤ 0`, and budgets making turns cost passes. Combat: flying and reach,
menace, trample (the excess and the blocker's strike back), deathtouch both ways, lifelink, first
strike, vigilance and the cleanup reset of DamageMarked, an unlisted creature dying as a count, a
swarm of 50 goblins (two attack transitions, the plan attacks with 20, 4 actions, under 10 layers)
and h unchanged by the opponent's potential blockers.

### Measure (10 bench games, 456 decision states)

`scripts/science_bench.py run --label petri --games 5 --opponent "Eldrazi Aggro" --opponent
Reanimator --dump-states DIR` (reference agent, Dimir Tempo, private Engine on :8811, at most 4
games at once), then `scripts/petri_h_bench.py`. Each h is the best of 3 runs of that state.

| Quantity | Median | p95 |
|---|---|---|
| Net build (once per pair of lists: 335–358 places, 171–214 transitions) | 43.5 ms | 61.0 ms |
| Relaxation compile (relevance pruning: 115–120 transitions kept) | 3.7 ms | 4.8 ms |
| Marking from a decision | 0.54 ms | 0.65 ms |
| **h with budgets** | **3.75 ms** | **6.36 ms** (max 10.1) |
| h, plain delete relaxation | 4.68 ms | 11.36 ms (max 17.6) |
| **Engine time per decision step** (wall time less both agents' thinking, per decision) | **160 ms** | 2060 ms (one game played while the Engine was contended) |

| Over the 456 states | Budgets | Delete |
|---|---|---|
| Share with h = inf | 0 % | 0 % |
| h (relaxed actions, passes included), median / p95 | 51 / 82 | 25 / 37 |
| Actions without passes, median / p95 | 8 / 34 | 9 / 14 |
| hmax (layers), median / p95 | 48 / 72 | 19 / 29 |
| Relevant cards, median / p95 / max | 3 / 5 / 8 | 2 / 3 / 7 |

Most frequent outs with budgets: Death's Shadow, the black and blue lands, Brainstorm, Orcish
Bowmasters, Murktide Regent, Ponder, Reanimate.

**With combat** (same 456 states, same Engine numbers): the nets grow to 744–970 places and
638–890 transitions (339–482 relevant), and h stays two orders of magnitude under an Engine step.

| Quantity | Before combat, median / p95 | With combat, median / p95 |
|---|---|---|
| Net build | 43.5 / 61.0 ms | 55.7 / 83.3 ms |
| Relaxation compile | 3.7 / 4.8 ms | 18.8 / 55.0 ms |
| Marking from a decision | 0.54 / 0.65 ms | 0.64 / 0.87 ms |
| **h with budgets** | **3.75 / 6.36 ms** | **5.00 / 8.08 ms** (max 12.5) |
| h, plain delete relaxation | 4.68 / 11.36 ms | 8.85 / 15.87 ms |
| Share with h = inf (both modes) | 0 % | 0 % |
| h with budgets / delete (actions) | 51 / 82, 25 / 37 | 56 / 87, 31 / 54 |
| Actions without passes, budgets / delete | 8 / 34, 9 / 14 | 10 / 20, 8 / 22 |
| hmax with budgets / delete (layers) | 48 / 72, 19 / 29 | 51 / 79, 23 / 32 |
| Relevant cards with budgets | 3 / 5 | 2 / 6 |

h grows by the combat it now plays (an attack and its hit in each of the turns before the kill,
the extra damage step) and loses the extra actions of the old single attack with all the power.

**Looseness: pending.** The gap between h and the true remaining action count needs the puzzle
bench (a session started from a position, then solved). A proxy only: on the 253 states of the
4 won games, `hmax / 13` (player turns, 13 steps each) never exceeds the turns actually left; it
is short by a median of 2.9 player turns with budgets (p90 10.9) and 4.8 without (p90 12.5).
Before combat (`hmax / 12`, 12 steps): 3.0 (p90 11) and 4.8 (p90 12.6).

**Verdict.** h costs about 1/30 of an Engine decision step (5.0 ms against 160 ms with combat,
p95 8.1 ms; 3.75 ms before):
the DNN criterion's first branch (h costs more than one Engine step) is far from met, so a learned
h is not worth it for speed. The second branch (h too loose) stays open until the puzzle bench
measures the gap. Budgets are both tighter and faster than the plain delete relaxation; they are
the default.

### IR shapes not classified (per net: Dimir vs Eldrazi Aggro / vs Reanimator)

Not turned into arcs, listed by `net.unclassified`:

- Interaction aimed at the other side: `targets` creatures (11 / 8), stack (6 / 4), lands (4 / 2),
  permanents (3 / 2), hand (1 / 5 with combat, 4 before: the flashback cast of a discard spell
  counts its effect again), graveyard (2 / 0). The search handles answers; the net
  only counts what each side can do for itself.
- Moves: library → library (4 / 0, Brainstorm's put-back), hand → library (1 / 1), graveyard →
  creatures across sides (1 / 2, Reanimate on the opponent's graveyard), a library pick with no
  matching card (1 / 0).
- Quantities read as 1: `decisionResult` (3 / 1), `countObjects` outside the tracked zones (3 / 3),
  `boundValue` (2 / 2), `all` (2 / 0), `revealRest` (0 / 1).
- Triggers with no token place yet: `eventPattern`, `declaredAttacker`, `cardDrawn`,
  `cardsLeftGraveyard`, `permanentLeftBattlefield` (1 each in both), `becameTarget` (1 / 0),
  `combatDamageToPlayer` (0 / 2), `permanentDied` (0 / 1).
- Statics outside the four families: `cantBeCountered` (0 / 1).

Covered since: storm copies, casts from the graveyard (flashback and kin), vigilance and blockers,
damage marked on creatures. Still left to later: which card a cleanup discard takes (the hand
count is exact, the card places are not); in multiplayer the defender is always the next player;
damage and boosts are aggregated per kind (a kind's DamageMarked is shared by its tokens, a boost
is the kind's average); a marking read in the middle of combat is best effort (attackers and
blockers are read into Attacking and Blocking, but the BlockedBy pairs are not rebuilt, so a
blocked attacker reads as unblocked).

## Playbook v3: plan in the net, then verify in the Engine

Code: `src/deepdeck_examples/effect_graph/search.py` (A* over the net) and
`src/deepdeck_examples/net_planner.py` (the agent). Seat variant `playbook: "v3"` ("Playbook v3",
`play_settings.py`; `playbook-v3` in local batches; `main-pilot-v3` in `scripts/science_bench.py`).

At each priority, attack or block decision:

1. **Marking.** The decision's marking in the net of my list and the opponent's cards seen so far
   (their rules read from my list when I play the same card, otherwise only the visible body; the
   net is rebuilt when a new card shows).
2. **A\*** from that marking to `Victory(me)`: g = actions taken, h = the budgeted relaxed h, a
   transposition table on the marking (best g per marking). h is evaluated lazily (a child waits
   with its parent's h less its actions, and pays for its own h when popped), so the budget counts
   the nodes that paid for an h. Budget per decision: 200 nodes and 300 ms; both are recorded.
   - Only my choices branch, plus what is nobody's choice (passes, draws, the cascade). My choices
     outside the relaxation's relevant set are pruned, except blocks (they keep me alive).
   - Mana is made only when one of my spells or abilities lacks nothing but mana, and mana
     abilities fire in one canonical order between two other actions (no permutations).
   - A node with a single move is followed at once: a chain of forced passes costs its actions but
     no h.
   - A batch transition fired k times in a row (k attackers of one kind) is one action, as in h.
3. **Mapping.** The plan's first action (mana, triggers and draws are done by the Engine):
   a cast, a land or an activation picks the card, and Playbook v2 picks how (payment, targets)
   among that card's legal actions; a pass is "pass priority". Attacks and blocks are decided once
   per combat from the plan's steps before its first pass, then declared one creature at a time
   (a named kind by its card, a token or unlisted kind as any creature no list names).
4. **Fallback** to Playbook v2 (the main pilot with its playbook, combat plans and cast equity):
   no plan within the budget, a dead end, no list with rules, or a plan step with no legal action.
   Every fallback is counted by reason; a combat with no plan falls back for its whole length.
5. **Explanation.** The audit records "<action>, because this plan wins in n actions: <its steps>
   (k passes)" with the search's status, nodes, time and plan (`netPlan`).

Opponent actions stay outside the search (they never cast, attack or block, as in h), and every
draw outcome is a separate move (the search picks the best draw). The chance and opponent (min)
nodes of AO\* plug into `NetSearch.successors`.

### Measure: Eldrazi mirror, 10 deals, paired

`scripts/science_bench.py run --variant main-pilot-v3 --label mirror-v3 --games 10 --opponent
"Eldrazi Aggro" --deck 1a8e8160-dc8a-4698-b59b-6bcbdb6c034d --opponent-variant main-pilot-v2`, and
the control `main-pilot-v2` against `main-pilot-v2` on the same deals (seats alternate; at most 4
games at once, so the time budget is spent on a shared CPU).

| | Playbook v3 | Playbook v2 (control) |
|---|---|---|
| Score (Eldrazi seat) | 3 / 10 (95 % CI 11–60 %) | 4 / 10 |
| Paired | 9 same result, 0 better, 1 worse; 8 identical decision traces | |
| Agent ms per decision (all kinds) | 283 | 39–87 per game |
| Engine ms per decision step, median game | 231 | 295 |

Over the 245 priority, attack and block decisions of v3:

| | |
|---|---|
| Search status | 6 plans found, 197 out of budget, 4 dead ends (the rest are later declarations of a planned or fallen-back combat) |
| **Fallback rate** | **94 %** (222 budget, 8 dead end, 0 unmapped) |
| Decision time (search + mapping + fallback), median / p95 | 355 / 660 ms |
| Plan length (actions, passes included), median / p95 | 6 / 37 |

Reading: the budgeted search finds plans only when the win is a turn or two away (on the dumped
states of the h measure it solves those with a root h of 6 to 11, against a median h of 56).
Elsewhere v3 plays Playbook v2, which is why 8 of 10 traces are identical to the control. In the
one worse deal v3 found a single plan (6 actions); the search ignores the opponent's actions and
blocks, so a plan it calls lethal can fail. That is the AO\* step's job (the opponent's min nodes).

### Measure: win-this-turn positions from an external puzzle set (local only)

38 positions played from a set position against a scripted defender (Engine sessions started from
a position; the set itself stays off the repository). Aggregates only:

| | Playbook v3 | Reference agent |
|---|---|---|
| Solved | 4 / 38 | 4 / 38 |
| Failed / timed out / Engine error | 30 / 2 / 2 | 30 / 2 / 2 |
| Solved by one agent only | 1 | 1 |
| Decisions planned (no fallback) | 263 / 300 (88 %) | |
| Fallbacks | 25 out of budget, 12 unmapped | |
| Decision time, median of the per-position medians | 51 ms | |
| Plan length, median of the per-position medians | 9 actions | |

Reading: on short positions the search does find plans (at 239 of the 300 decisions), but they do not
turn into more wins. The plans are optimistic (the defender never acts, every draw is the best
one), and the net still reads a share of the IR as unclassified (interaction aimed at the other
side, some quantities read as 1), so many "lethal" plans are not lethal in the Engine. Next steps:
the opponent's min nodes (AO\*), and the unclassified shapes these positions use.


## Playbook v3.1: AND-OR search against the opponent's answers

Code: `src/deepdeck_examples/effect_graph/adversarial.py` (the search's front door: its docstring
maps the modules behind it, from `mover.py` and `proof_tree.py` up to `proof_search.py` and
`expectimax.py`) and
`src/deepdeck_examples/net_adversary.py` (the agent, on top of Playbook v3). Seat variant
`playbook: "v3.1"` ("Playbook v3.1"; `playbook-v3.1` in local batches; `main-pilot-v31` in
`scripts/science_bench.py`).

Playbook v3 searched as if the opponent never acted, so a plan it called lethal often was not.
v3.1 searches a game tree in the net in which the opponent answers:

- **OR nodes** are my moves: a cast, a land, an activation or an attack, with the mana it needs
  made inside the move (mana never branches), then the forced moves (passes, triggers, draws)
  up to the next choice.
- **AND nodes** are the opponent's answers when I pass priority or declare attackers.
- **Chance nodes** are draws.

The relaxed heuristics h_me and h_opp tell whether a winning branch exists and which of the
opponent's answers hurt most. They do not score a move: what decides between moves is the
probability of the draws and of the opponent actually holding the answer. Two modes run on the
same tree:

1. **Proof-number search** (Allis, van der Meulen and van den Herik 1994) for "win this turn":
   proof and disproof numbers, with every evaluated node (mine and the opponent's) started at
   h_me instead of 1, so the cheaper line is expanded first. A transposition table is keyed on the marking and who is to move, and
   cycles are excluded on the current path. The horizon is the end of my turn. Budget: 3,000
   nodes and 400 ms (1,500 ms for the turn's first search).
   - A position is won once every opponent has lost and I have not (CR 104.2a): the line needs
     no `claim` move. A child that ends the game is evaluated as soon as its parent is expanded,
     so a winning move is never left behind its siblings by the tie of unevaluated children
     (pn = dn = 1).
   In a puzzle every card is known, so each probability is 0 or 1: the proof search is the right
   mode there (exact as far as the net reads the cards).
2. **Expectimax** (*-minimax, Ballard 1983) for real games, when no proof exists:
   - My nodes take the max.
   - A draw is a chance node: each card is weighted by its copies left in the library (the
     hypergeometric law of one draw; probability 1 when one card is left), never the best card.
   - The opponent takes its strongest answer among those it may hold. Answers are sorted from
     worst for me to best, and each is weighted by P(it holds that answer and none of the worse
     ones). What it surely has (pass, blocks, a hand it has shown) has probability 1.
   - A hidden answer is a card of its deck: P(at least one in hand) is hypergeometric over its
     unseen cards (its list less the cards seen, its library and hidden hand). An answer it
     cannot pay for in the net (mana, colours) has probability 0. The 3 most damaging are kept
     (ranked by my h after them). Its list is not known: a card seen counts the copies of my
     list when I play it, else a playset of 4, and the cards are treated as independent.
   - A **leaf** is an estimated P(win) = (1 + equity) / 2. The equity is
     `equity.race_equity(my turns, their turns)`: turns = life left over the board's damage per
     turn (12, "no clock", with no damage). Each card gained, in hand or in play, adds
     `ZoneValuer.mean_draw` of my library; one the opponent gains takes it off. A land played or a
     creature cast moves a card, it does not spend it.
   - h **prunes** the branches where I can no longer win (h_me = ∞), ranks the answers, and
     bounds a clock from below (h / 26 passes per round): it can slow a clock, never speed it up.
     An earlier version took h as the clock of a side with no creature. Casting a first creature
     then looked worse than holding it, because h promised a faster route than the board.
   - A land or an attack declaration costs no ply: the opponent cannot answer it there.

   The expectimax does not choose the move on its own: it may **veto** Playbook v2's move when
   another move's P(win) is at least 5 points higher, or when another wins whatever the opponent
   holds. Budget: depth 2, 300 ms.

### Which answers the opponent gets

The opponent has more legal moves than a search can visit, so its answers are cut by
**landmarks** (Hoffmann, Porteous and Sebastia 2004): places that every relaxed plan to my win
must use. They are read from the relaxed plan (the places its transitions consume) and verified
by emptying each candidate and checking that h_me becomes infinite. The opponent's answers are:

- **pass**;
- **blocks**, as whole sets for the declared attackers: the greedy set with chump blocks, the
  greedy set without them, and a single blocker on each attacker kind that is a landmark. Blocks
  are never cut by landmarks, because a block on an attacker outside my relaxed plan still
  changes the damage;
- **other choices** (casts, activations) that consume a landmark or lie on the opponent's own
  relaxed route to its win, in a fixed order.

### Interaction the net now reads from the IR

- Damage to a player is life lost; "any target" gets both a face variant and a creature variant.
  The creature may be the caster's own: one variant per own creature kind for marked damage, on
  any creature of the kind there.
- "Target attacking or blocking creature" (`isAttacking`, `isBlocking` in the filter) has variants
  only on creatures in those places (`atk`, `blocking`), so the move exists only in combat. "If it
  was a <filter>" after the target left (`departedObjectMatches`) is done only on the variants
  whose target's card the filter accepts.
- "Exile ... until this leaves the battlefield" (`until: sourceLeavesBattlefield`) holds the card
  in a `held:` place; an urgent move returns it under its owner's control as soon as no copy of
  the source is on the battlefield, whatever took it away, and its enter triggers fire. A trigger
  or ability resolving after its source left exiles nothing (CR 610.3c).
- "Whenever this creature is dealt damage" (`permanentDealtDamage`) is fed by every move that
  deals it damage: combat strikes and assigned shares, fights, pings and burn (marked or lethal),
  damage to each creature. `combatOnly` and `noncombatOnly` split combat strikes from the rest.
- "Whenever a creature enters" under anyone's control (`anyController`) listens to both players.
  An effect on "that creature's controller" gets one trigger place per player, so the damage goes
  to whoever controls the creature that entered. Every such listener is registered before any
  move is read, so tokens and returns made by triggers feed it too. "That creature" may be named
  through the event the trigger observes (`observedEventObject`).
- "Creatures entering don't cause abilities to trigger" (`suppressTriggerCreation` caused by
  `enterBattlefield`) gives a `prohibit:trigger:` place per player it names (every player when it
  names none). While one holds a token, an entering permanent its filter accepts feeds no listener
  of that player, and a cast, land play or return of a permanent with enter triggers has a `~quiet`
  variant without them (the other variant waits for no suppression). The suppressor's own entry
  triggers nothing: the event is checked with its static already there (CR 603.2, 603.6d; enter
  triggers are not among the look-back exceptions of CR 603.10). The place loses its source's token
  on every move that takes the source off the battlefield, as "players can't gain life" does
  (`prohibitPlayerAction` of `gainLife`), which stops every life gain and its "whenever you gain
  life" signals, lifelink included.
- A creature entering with X +1/+1 counters puts them on its side's counters (a cost that removes
  one can be paid) and its kind's `ctr`; its toughness is read over its kind's, so with X = 1 it is
  a 1/1 that stays.
- A blocked attacker (its `pair:` place), one between its strikes (`struck`) and one that has dealt
  its damage (`done`) is still on the battlefield and still attacking: a guard that a source is
  there counts them, and an `:attacking` target variant has one variant per such place.
- A targeted creature on the other side that is destroyed, exiled, bounced, tapped, stolen or dealt
  lethal constant damage gives one variant per creature kind the IR's target filter accepts. A
  creature that is removed may also be attacking, and then deals no combat damage. An ability that
  chooses among its controller's own permanents is not removal.
- A keyword granted until end of turn (haste, flying, trample, first strike, can't be blocked,
  can't block, …) to a chosen creature or to the source. Haste readies a summoning-sick creature,
  can't block takes a blocker out, and any other keyword moves one creature to a derived kind
  with that keyword. The derived kind reverts to its base kind in the cleanup step.
- An Aura's power, toughness and keywords go to the creature it enchants, one cast variant per
  creature kind, instead of to all creatures. An Aura with a malus enchants the opponent's
  creatures. An Aura whose enchant filter names no controller may also go on the other side's
  creature. A creature whose static counts the permanents attached to it ("+2/+2 for each Aura
  and Equipment attached to it") grows by that much more per Aura.
- **Power and toughness per kind.** A kind has a lasting bonus (`boost` for power, `tough` for
  toughness: an Aura, counters, the live difference the Engine shows), read from the observation
  as each kind's average. It also has a bonus until end of turn (`boostEot`, `toughEot`: a pump an
  ability puts on its own creature), reset in the cleanup step. Lethal damage, deathtouch and
  trample read the live toughness.
- **A pump** (`modifyPowerToughness` in a spell or ability) is power: on the ability's own
  creature it goes to that kind, on a target to the side's `powerEot`. Before, the walker's edge
  made it a token creature, one per point of power.
- **A control change** moves the creature to a `stolen:` kind on the other side, with the live
  bonus or malus of its kind (counters, Auras, effects). The reader maps a creature controlled by
  its non-owner to that kind.
- **Costs that choose:** a cost that sacrifices another creature gives one activation per creature
  kind the choice accepts, ready, tapped or just arrived. A cost that discards a chosen card gives
  one per card, by name.
- **Untaps:** an ability that untaps a target land or creature, and a spell that untaps up to N
  chosen lands (N `untapLands` tokens, each spent on one tapped land).
- **Counters on a target:** +1/+1 and -1/-1 counters change that kind's lasting power and
  toughness, on either side unless the filter names a controller.
- **Conditions and options:** an enter trigger gated on an attack this turn (raid) splits the
  entering into "condition met" (guarded by `attacked:side`, which counts the attacks this turn
  and is read from the Engine's events) and "not met". A trigger whose effects are a "you may"
  choice, with nothing done on a refusal, may be declined. Any other condition on an enter
  trigger makes the trigger optional.
- **Mana a trigger asks as it resolves** ("you may pay {2}. If you do, ..."): paid by the move that
  accepts, never by the event that triggered it; without the mana only the declined move is left.
  "You may pay {X}" where X is the mana value of the card then returned: one move per X that some
  card of the graveyard's owner has. Another use of X is not read (the trigger is only declined). An
  enter trigger with its own condition still reads its payment as free.
- **A trigger that returns or exiles its own permanent** moves that permanent, from wherever it is
  on the battlefield, and does nothing once it has left. It targets nothing.
- **Subtypes in an enter trigger** ("whenever a Goblin enters") are read on the entering card's type
  line, unless a rule in either list changes subtypes: then any permanent may be one.
- `{S}` (snow) in a cost is one more mana.
- **Dies and leaves-the-battlefield triggers** (`permanentDied`, `permanentLeftBattlefield`) are
  read once the whole net is built (`NetBuilder.zone_change_signals`), from the arcs of each
  transition:
  - **Which transitions:** any transition that takes a permanent off its side's count (`perms`,
    not given back). That covers removal, bounce, a sacrifice cost and a combat death alike.
  - **Which permanent:** the one it consumes from a battlefield place (ready, tapped,
    summoning-sick, attacking or blocking), or, for a combat death, the creature whose damage it
    reads.
  - **Where it goes:** the zone the outputs name. A creature that goes to the graveyard (a token
    too) dies; exile, hand or library is only leaving.
  - **What it fires:** its own trigger, one token per copy that leaves, and every watcher whose IR
    matches. A watcher checks the controller (its own side, the opponents', anyone's), the
    `where` filter and `excludeSource` ("another"). It gets one token per copy of the watching
    card in play, minus the one leaving when it says "another".
  - **Not read:** "dies after this source damaged it this turn", the death of the permanent an
    Aura or Equipment is attached to, and "whenever you sacrifice".

#### Riot (`petri_build_riot.py`)

A creature with riot (CR 702.136), printed or granted by a permanent, enters with a +1/+1 counter or
haste. `riots` gives each move it enters through one variant per choice, for either player: `~haste`
enters ready (`bf`, haste only lifts summoning sickness), `~plus<n>` enters as the counted kind
`X [n]`. A granted riot is a case per number of copies of its source there as the creature enters;
at most `MAX_RIOTS` riot abilities of one creature are told apart. A return nobody chooses (an urgent
move) takes haste for me, the counter for the opponent. The follower answers the Engine's
replacement choice (`riotChoice`, `grantedRiotChoice:...`) from the step's provenance `riot`.

A cost that sacrifices "another creature" may take another copy of its source's card
(`sacrificesTwin`), and a creature on a counted kind keeps its activated abilities.

#### State-based actions between two triggers

A trigger with nothing to choose resolves by itself (`forced_triggers`, urgent). It does so after every
state-based action (`AFTER_CHECKS`, CR 704.3): with two "-1/-1 on each creature" waiting, the creatures
the first one kills are dead, and what their deaths make is there, before the second one resolves.

Triggers set off at once are one batch on the stack, above whatever waits there: the newest batch resolves
completely before an older one (CR 405.5, 603.3b; `petri_build_batches.py`). `trig:` places hold the newest
batch. Where a resolution, or an answer of the opponent, may set off a trigger while another waits
(`_pushing`, read from the arcs), the net keeps the older ones in levels, `below:<level>:<trig place>`, with
the number each level holds in `below:<level>`:

- a move that may set off a trigger pushes what is left of the batch one level down; what it sets off, and
  the deaths that follow, land on top;
- once the top batch is empty and all it asked for is done (a draw, a discard), `batch:up` brings the next
  one back; `batch:gap` closes an empty level, `batch:same` joins two batches of one same trigger, which
  have no order to tell apart;
- a move of mine on the stack (`held:`) is one of its objects (`trigHeld`): it resolves from the top;
- while an older batch waits, no other move of mine and no pass is made. `LEVELS` older batches are told
  apart; a trigger that would push one more does not resolve, so nothing is proved through it.

Inside a batch, the triggers of the player who is not active resolve first, then mine in the order I choose.
In my main phases, while one that asks me something (a "you may", a target) waits, those with nothing to
choose are moves too (`~ordered`); otherwise they go first. An opponent's trigger with a choice is one of
their answers and belongs to no batch.

A bonus or malus until end of turn is kept per creature kind. It is spent once no creature of the kind is
left (`turn_bonuses_leave`), so a creature that enters or comes back later does not have it. One entering
while another of its kind is there still shares it.

A creature that watches others die ("whenever another creature you control dies") is counted in every kind
that has its abilities (`_copies_of`): its own, one derived from it and its token copies, those dying in the
same check included.

#### A trigger acts on the very card its event names (`event_objects_kept`)

"Exile it", "return that card": the trigger names one object. Once that card left the zone it was put
into, the trigger does nothing, even when the card has died again since (CR 400.7). The net counts cards
by name, so beside each such trigger place it counts the cards still there that the waiting triggers name
(`there:`), never more than the triggers waiting. Resolving needs one and takes it; any other move that
takes a card of that name away takes one too, unless the trigger's controller can choose another.

Undying and persist return their own card the same way, and only if it died without the counter: with
several creatures of the kind there and a counter an effect put on one, the net does not know which died,
and takes the case that is worse for me (mine does not return, the opponent's does). A creature that
returned keeps its counter when it gains a keyword or changes controller (`counters_in`): it does not return
twice. A borrowed one returns under its owner's control. What is not read is flagged, so no proof rests on it:
the order of the return of a creature of mine the opponent borrowed, another trigger of a borrowed creature
that moves its own card (`approxBorrowedReturn`).

"Destroy each", "exile each" and "return each to hand" count what they take (`taken:`), then each permanent
leaves by an urgent move of its own (`taken_leave`), so each sets off its triggers. Permanents that leave in
one event or one check see each other leave (CR 603.10a): a copy of a card that watches others leave counts
as dying (`dying:`) until the check is over (`dying_together`). Flagged: which copy stays when "each other"
has several copies of its source to choose from (`approxEachOther`), and the return of cards exiled together
(`approxEachReturns`).

| What takes several permanents | How it is read | Triggers |
|---|---|---|
| destroy, exile, return to hand each | counted, then one urgent move each | all, together |
| damage to each, -X/-X or -1/-1 counters on each | marked, then one urgent death each | all, together |
| deaths of one combat | one urgent death each | all, together |
| each player (each opponent) sacrifices N creatures | owed (`edict:`), my weakest first, the opponent's choice | all; mine resolve before theirs is paid |
| the same with another permanent, a number that varies or the rest of a choice | not read, flagged when I am one of the players (`approxSacrifice`) | none |
| tap each | in the move | "becomes tapped" is not read |
| another effect of the opponent's on each permanent | read on one, flagged (`approxEach`) | those of that one |

#### What cannot be destroyed (`petri_spared`)

Indestructible is a keyword of a creature's kind: printed, gained until end of turn, given by an Aura or an
Equipment. An effect that destroys such a creature, or the damage marked on it (deathtouch included), leaves it
where it is (CR 702.12b). No toughness, a sacrifice, exile and the legend rule still take it, and so do -1/-1
counters dealt in combat (infect, wither). The order of blocks counts no kill of one. A creature that lost all
its abilities is of a kind without the keyword. A regeneration shield does not save from "can't be regenerated".

What else keeps a permanent from being destroyed is not read, and is flagged (`approxIndestructible`):

| Not read | What is flagged |
|---|---|
| a static that gives indestructible to other permanents, umbra armor | each destruction it could prevent, while its source is in play |
| the opponent gives it to its own creature in combat (a blocker keeps its kind) | that move |
| another grant, a shield counter, another regeneration of the opponent's | that move |
| the opponent takes the keyword off my creature | that move |
| indestructible or a shield counter the Engine shows on a creature whose kind has not got it | the position |

#### The legend rule (`petri_build_legends`)

A player who controls two legendary permanents of one name keeps one, and the other goes to its owner's
graveyard in the state-based check (CR 704.5j), before any trigger resolves. It is no destruction
(indestructible does not help) and no sacrifice, but what watches a death or a departure sees it. The moves
exist only for a name a player may have twice: two cards in the list, a token, a copy, a card of the other
player's they may take. A copy that "isn't legendary" does not count.

| Case | How it is read |
|---|---|
| mine | a fixed choice, which the follower makes too: a tapped copy goes first, then one that has just arrived, then the weaker |
| my planeswalkers | the new one stays, with its printed loyalty and an ability to activate |
| the opponent's, both alike (one kind, one place, nothing on either) | one goes: their choice changes nothing |
| the opponent's, not alike, or more than two | flagged (`approxLegend`) |
| mine, while a counter, an Aura or a bonus is on their kind or card | read, and flagged: the net does not say which copy has it |
| Equipment, Auras, Sagas, a static with a condition, the opponent's planeswalkers | flagged |
| "the legend rule doesn't apply" to a player's permanents | read, while its source is in play; any other exemption is flagged |

#### The triggers of a cost resolve before the effect (`held_targets`, `_costs_first`)

Paying for a spell or an ability (a creature sacrificed, a card discarded) may set off triggers. They go
on the stack above it and resolve first (CR 601.2h, 603.3b). Such a move of mine waits on the stack, as a
targeted move the opponent can answer does: `~cast` pays, and what the cost makes (the card in the
graveyard, the life paid, the source tapped) comes with it; the triggers resolve; `~resolve` does the
effect, or `~fizzle` if the target is gone. While one of my triggers asks me something the move does not
resolve (`PetriNet.waiting`). The power of a sacrificed creature is kept as it was when it was sacrificed
(`paid:`). A move waits only if a trigger of a card in the net watches what its cost does
(`_cost_sets_off`); any other stays one step. Not covered: the opponent's own moves.

A cast of mine that feeds a "whenever a player casts a spell" trigger waits the same way: the
triggers resolve before the spell and count it among the spells cast, while its own storm copies
do not. What its effect takes (cards off the library, the creatures a sweep destroys) is taken as
it resolves. A spell of mine that sets off prowess waits too, so the opponent may answer while the
creature is still small. Not read this way: my Aura spells and a creature that counts the colours of
mana spent on it. The opponent's cast is one step: what it reads of a prowess creature's power counts
the bonus, and a proof through a cast whose trigger reads what its effect changes says so
(`approxCastOrder`).

#### An approximation is no proof (`unsure_places`, `petri_unread.py`)

A position reached through an approximation that may favour me is cut: the search never wins it, and
looks for a line that does without. A disproof resting on such a cut is `UNPROVEN`, and the agent
counts each one by name (`disproof.source.approx...`). Only the approximations known never to favour
me are left out (`HARMLESS_APPROX`). One of them is an answer of the opponent's the net leaves unread
(`approxUnread<Effect>`): an ability or a spell of theirs that would change nothing but what its costs
do, or that prevents damage. It counts only while they can use it: with the mana spent, the permanent
tapped or the timing wrong, a proof stands. Effects that only look at cards, order or choose them flag
nothing. Not covered: a triggered or static ability of theirs left unread, and a move of theirs of
which only a part is unread (other than the prevention of damage).

#### Casting a card held in exile (`permission_casts`)

A permanent that exiles another until it leaves, and lets its controller cast that card while it stays
in exile (`grantPermission` of a `cast`), gives either player one cast per way the card may be cast:
its normal timing and costs, with mana of any type when the permission says so (the colours are then
paid as generic). The card leaves exile, so it does not return when the source leaves. The caster
controls it: its enter triggers are the caster's, aimed from their side. It stays its owner's: a spell
goes to its owner's graveyard, and so does a creature that dies (`owners_zones`, for every creature
its controller does not own). Not covered: a card with two faces, a noncreature permanent of another
player's that later leaves the battlefield, and a sweep that takes a creature its controller does not
own (both go to the controller's graveyard).

#### Their damage prevention (`petri_ward.py`)

"The next time a source of your choice would deal damage to you this turn, prevent that damage" is read
for the opponent, with the price any player may pay to stop it (`offerAction`). Their activation asks me
first (`ask:me:...`: I pay or not, before anything else resolves), then they choose one of my creatures
in play (`wardPick:opponent`), and `ward:opponent:<card>` stops its next combat damage to them, with the
life and the triggers of mine that damage would have given. The shields the Engine shows are read back.
Damage outside combat is not modelled: once I have dealt some, a ward they can still make counts as an
answer left unread. A win is asked the same question wherever the search reaches it (`ProofTable._init`,
`ChildGenerator._answerable`): a spell of mine that resolves once they pass, a trigger set off by a land,
an attack, or a choice or an answer of theirs. So does any other prevention of damage (a fixed amount, all combat damage, a source
of one colour).

#### An Aura put onto the battlefield without being cast (`returned_auras`)

An Aura a move returns from a graveyard (or puts from a hand or a library) enters attached to a
creature its controller chooses then, without targeting it (CR 303.4f). The move has one variant per
creature kind the Aura may enchant, with the arcs of its cast on that kind: `^kind` for a ready
creature, `^kind@tapped`, `@new` and `@atk` where the creature moves to a derived kind. So an attacking
creature gets the bonus and the keyword at once, before blocks. An Aura that moves nothing (power and
toughness alone) has one variant per kind, wherever the creature is. Hexproof does not matter, a filter
of the Aura's enchant ability and protection from its colour do. The other side's creatures only when
its own side has none for it. With no creature it stays in its zone (`^none`, CR 303.4g). An Aura
returned by a trigger folded into a cast cannot go on the creature being cast; one returned by a trigger
that waits on the stack can.

The card a waiting enter trigger returns has its own enter triggers too (`picked_enters` reads the
moves it makes until none is new).

Size: about four moves per return and creature kind of the Aura's side, one per kind of the other side. Not read: vigilance
gained by a creature that attacks already.

#### Tokens created tapped and attacking

A token an attack trigger of its source creates "tapped and attacking" enters in `atk`: it hits and may
be blocked in that combat. It was not declared as an attacker (CR 508.4), so it pays no attack tax, sets
off no attack trigger and does not count as an attack this turn. Any other such token (another event, a
token with vigilance, one exiled at the end of combat) enters as an ordinary one
(`createTokens:attacking`, unclassified).

#### "A permanent you controlled left the battlefield this turn"

`leftThisTurn:side` counts them in the net (`left_this_turn`) and guards the enter triggers with that
condition. The reader fills it from the turn's `permanentLeftBattlefield` events, so a position read
later in the turn still has the condition met, as it does for `creaturesDied`.

#### Effects another player performs (`performers.py`)

"They shuffle, then draw a card for each card exiled from their hand": the IR names the acting player
in the effect's `performer` and may leave its `player` as the source's controller. The Engine runs
the effect as the performer's own. `with_performers` writes that player into the effect where a deck
enters the graph and the net, so the walker and the net builders, which read `player`, see it. It
covers the effects done to that player (draw, discard, mill, life, counters, tokens, shuffle), not a
choice of cards or permanents another player makes: that one stays unread.

#### A gain of control on a creature I already have (`_gained_extras`)

"Gain control of target creature, untap it, it gains haste": on a creature its controller already
has, control does not change and the rest is done. `_gained_extras` reads the untap, the haste and
the +1/+1 counters on the same target, the counters of another paragraph of the spell included when
it names the same target decision. `_own_gained` makes the variants aimed at my own creatures (a
tapped one ready again, one just arrived ready, a ready one with its counters), and `_gained_each`
does the same to each creature of the caster's when the spell is copied for each of them. A spell
with any other effect on that target is not read on my own creatures (`gainControl:otherEffects`,
`copyForEach:gainControl:own`). Counters on "each of up to N targets" that no gain of control shares
are not read (`counters:severalTargets`); they were counted as energy before.

A copy also does what the spell does to a player (`_repeat_player_effects`): "+3/+3, and you get two
energy" copied for four creatures gives the energy five times. Player counters, draws and life
gained of a constant amount are repeated, once per creature a copy is made for; any other effect that
names no target is counted (`copyForEach:repeat:`), not repeated.

#### Cards looked at on top of a player's library

"Whenever this deals combat damage to a player, look at the top three cards of that player's library,
exile one, put the rest into their graveyard": `triggeringPlayer` is an opponent of the trigger's
controller when the event says so (combat damage by the source itself, a trigger on opponents'
events). The cards looked at (`looked` on the `moves` edges) leave the library together: three
from the top, one to exile and two to the graveyard, never more than the library holds. "The rest"
counts the cards looked at less those chosen, when the number chosen is fixed. Which card is exiled
is a choice the net does not make: with the top cards known, none is named in the graveyard.

#### Cards the opponent draws from a library I have not seen (`unseen_draws`)

Each such draw is a chance node: a proof answers every card of the opponent's list and one more
outcome, a card the list does not hold (`draw:opponent@unseen`, a card in hand with no name), because
the list may only be the cards seen so far. The draw is never mine to choose, even when I know my own
library whole, and a dredge the opponent may make instead is one of the outcomes. What was drawn stays
hidden from me: a move that names a card does not count the copies drawn this way
(`drawnUnseen:opponent:<card>`).

When the opponent's library is shown to me, its cards are in the net like the cards seen in the other
zones, so each is drawn by name, in order. A shown card the net has no place for (a net built from a
list that lacks it) counts as unseen, with every card under it: otherwise nobody could draw it, the
draw would wait for ever and the step could not end.

The same goes for a hand shown to me: without its cards in the net the opponent could not answer with
them. A card of mine that my list lacks (from outside the game) is in the net too, once it shows in my
hand, library, graveyard or exile. Not read: a card that is only on the stack or in the command zone,
and a card in exile that a player other than its owner may play.

A draw that waits comes before any other move of mine: the proof search divides no damage and casts
nothing until it is made (`ChildGenerator._chance`). Only my other attackers may still be declared,
since a trigger of the attack resolves after them, and a dredge of mine may take the draw's place.
With `DEEPDECK_HOLD_PRIORITY` on, I may first make a move at instant speed. The rule is written once
(`Mover.legal`, `Mover.beside_a_draw`), for the proof search and for the subgoal planner.

A request that waits (cards to draw, to discard, a choice owed) with nothing in the net able to serve
it is a gap of the net: the rules always go on. The search never takes it for a proof of the loss. It
counts such a leaf as `unserved` (`AndOrSearch.unserved`) and its verdict is at most `unproven`.

Not covered: in the branch of each card drawn, my other moves may still differ from those of the other
branches, although I could not tell them apart in the game.

#### A removal aimed at a creature that blocks (`removed_blockers`)

Once blocks are declared, an instant that destroys, exiles or returns a creature may take one that
blocks my attacker: it leaves combat with its strikes, and the attacker stays blocked. The variants
(`...@blocking:<attacker>:<way>`) say how it was blocking: `help` for a creature that joined, `only`
for the one blocker (the attacker then deals no damage), `first>c` for the first of several, whose
place another blocker `c` takes, so the attacker still strikes the blockers left. It comes before
the attacker's damage is divided. Not covered: a blocker of a menace pair, the only blocker of a
trampler, two blocked attackers of one kind for `first>c`, and a player saving their own blocker.

#### Acting while my own trigger waits (`DEEPDECK_HOLD_PRIORITY`, off by default)

While a trigger of mine waits (`trig:`), my only moves are its resolutions (`triggers_first`). With
the switch on, `Mover.answers` adds my instant-speed moves that may change what the trigger reads as
it resolves: they grow a place it needs or counts, themselves or through the urgent moves that follow
(a creature dies, and the trigger may return it). It removes no move. Conditions, for soundness:

- every waiting trigger of mine chooses nothing when put on the stack (`net.open_triggers`: no
  target, no mode, no intervening condition);
- the move leaves nothing else waiting (`WAITING`): it would resolve first, an order the net does
  not keep.

A spell of mine kept on the stack for a copy effect is another mechanism, always on (`kept_spells`).

### Checking in the Engine

- At the root, a net move with no legal Engine action (a cast the Engine does not offer at that
  moment) is banned for the turn before the search starts.
- A proven line is followed decision by decision. The Engine's position is matched against the
  proof tree's OR nodes on the comparator's whole view (next section), not on a few counters. A
  granted keyword counts as its base kind, since the Engine's position does not show it.
- What a trigger of mine asks is answered from the plan's steps right after the move that set it off:
  the card it returns, its target, the creature a returned Aura enchants, a payment or a "you may"
  the plan declines. Once the attackers are declared, the attack triggers of the whole declaration
  are read together (`_attack_triggers`), their order from the plan's.
- The line is followed in the net it was proven in, even when the cards seen since would build
  another net (a creature stolen from the opponent leaves its zones). Before, such a line was
  dropped silently and a fresh search could give up.
- A divergence in my favour keeps the line: more power, toughness or life on my side than the
  proof predicted, or less on the opponent's (poison the other way round); more of the
  opponent's permanents tapped, or fewer of mine. The net's arcs only grow with power, toughness
  and life, and a tapped permanent only loses options, so a proof against every answer still
  holds; the divergence is recorded for the audit
  (`line.favourable`). Any other divergence drops the line.
- A mismatch drops the line. The net was wrong somewhere, so the agent stops trusting it for the
  rest of that turn: no proof search runs, so no "disproven" verdict can make it give up, and
  Playbook v2 decides under the expectimax's veto until the next turn. The audit records the
  divergences of the closest proof node, each blamed on a transition of the line and its IR
  primitive (`netPlan.distrust`, `summary()["divergences"]`).
- With the opponent's hand hidden, a proof covers only the answers it surely has. The proof's move
  is also valued by the expectimax, and the line is followed only if that move is within 5 points
  of the best expected move.
- The net has no stack. When the stack holds only my own objects, or a line is waiting, the agent
  passes priority so that they resolve, then searches the position they leave. The opponent's
  objects are answered by Playbook v2.
- The plan's target narrows the Engine's actions to that creature: for a removal, a keyword
  or an Aura, it is the creature the proof chose.

### Comparing the net with the Engine (`effect_graph/comparator.py`)

The comparator answers two questions on one view of a position.

- **The view** (`view`, `observed_view`) is what both a net marking and an Engine observation can
  state, per side:
  - life, poison, and the counts per zone: hand, graveyard, exile, library, permanents,
    creatures, lands, artifacts;
  - each card in hand and in the graveyard;
  - each permanent kind on the battlefield, with how many are tapped, attacking and blocking (a
    blocked attacker still attacks), and the damage marked;
  - the mana left: the pool plus the untapped lands. The net makes its mana before a cast and
    the Engine as it pays, and which lands get tapped is the Engine's choice;
  - the creatures' total power and toughness, the triggers waiting to resolve, and the step.

  The Engine's live power and toughness and its triggers on the stack are compared as changes
  from a baseline position, so a static effect that both sides already count does not show.
  What the observation holds and the net has no place for (other counters, attachments, spells
  and abilities on the stack) is listed by `unmodeled`, never as a divergence. A hidden hand's
  cards are skipped.
- **Divergence** (`compare`, `blame`): the quantities on which a predicted marking and the
  Engine's position disagree. Each one names the last transition of the line that wrote it and
  the IR primitive behind that transition: its ability's effect kinds, `event:<kind>` for a
  trigger, `cast:permanent`, or the control net's own transition kind (`net:pass`, combat).
- **Soundness** (`reach`): can the net produce what the Engine did? A best-first search from the
  first position's marking, over every player's moves (mana made as each move needs it, urgent
  transitions settled after each), looks for a marking whose view matches the next position.
  - Cards a hidden hand reveals in that step are put back into it first (`complete_hidden`).
  - A step the net cannot reach within its depth is the worst kind of divergence: the net misses
    a possibility, so a proof that relies on the net there can be false.
  - When the search stops on its budget instead, the step is left undecided, not unreachable.
  - `engine_primitives` reads, from the Engine's event log, which primitives the Engine resolved
    in the step, so coverage can be counted per primitive.
- **Proven by tests on hand-built IR** (`tests/test_effect_graph_comparator.py`):
  - steps where the net and the Engine agree report nothing;
  - an injected mistranslation (a life loss read as 2 instead of 3) is flagged on `life`, on the
    cast transition and on `loseLife`, and makes the step unreachable;
  - a removed dies trigger makes the Engine's step unreachable;
  - a hidden card the step reveals is put back in the hand, and the step is reached;
  - a block is reached, and the blocked attacker still counts as attacking.

### Explanations

The audit says: "<action>, because this line wins this turn against every response considered
(proved | line followed): <steps>. Responses checked: n; if they <answer>, <my reply>". `netPlan`
records the proof's responses. With a hidden hand, the proof's audit also gives its expected
P(win). Without a proof, the audit gives each candidate move's expected P(win) and the answer it
fears most, with that answer's probability and the P(win) after it: "Playbook v2's choice stands:
expected P(win) 62% (feared: they cast X -> Bear, P = 50%, then 25%); moves: …".

### Measure: win-this-turn positions from an external puzzle set (local only)

The same 38 positions and scripted defender as for Playbook v3. Aggregates only:

| | Playbook v3.1 | Playbook v3 | Reference agent |
|---|---|---|---|
| Solved | **7 / 38** | 4 / 38 | 4 / 38 |
| Failed / timed out / Engine error | 27 / 0 / 4 | 30 / 2 / 2 | 30 / 2 / 2 |
| Solved by this agent only (vs the reference) | 3 | 1 | |
| Decision time, median of the per-position medians | 68 ms | 51 ms | |
| Proof search time, median of the per-position medians | 372 ms | | |
| h_me / h_opp per evaluation, median | 1.2 / 1.8 ms | | |

Reading: the target was 10. Every position the reference solves is solved, plus three.
The rest fail on what the net does not read: equipping, triggers on a permanent dying or leaving
play, edicts, fights, and quantities read from a decision. A proof found on a misread card was
unsound, and the checks against the Engine catch it: a refused move is banned, and a position
the proof did not foresee drops the line.

### Measure: Eldrazi mirror, 10 deals, paired

`scripts/science_bench.py run --variant main-pilot-v31 --label mirror-v31 --games 10 --opponent
"Eldrazi Aggro" --deck 1a8e8160-dc8a-4698-b59b-6bcbdb6c034d --opponent-variant main-pilot-v2`,
compared with the control (`main-pilot-v2` against itself on the same deals), at most 4 games at
once.

| | Playbook v3.1 | Playbook v2 (control) |
|---|---|---|
| Score (Eldrazi seat) | **5 / 10** | 4 / 10 |
| Paired | 1 better, 0 worse; 4 identical decision traces | |
| Decision time (priority, attack, block), median of the per-game medians | 312 ms (89–1,025) | |
| Decision time, p95 per game | 0.9–2.5 s (the turn's first proof search has 1.5 s) | |
| Agent ms per decision, all kinds, median game | 409 | 49 |
| Expectimax, median of the per-game medians | 21 ms | |
| h_me / h_opp per evaluation, median of the per-game medians | 5.4 / 4.4 ms | |
| Vetoes of Playbook v2's move | 30 overridden, 102 kept, 44 unmapped | |

Two earlier designs, on the same deals:

| | Score | Paired |
|---|---|---|
| Minimax with h_opp − h_me at the leaves (13-point veto) | 4 / 10 | 0 better, 0 worse |
| Expectimax, first P(win) leaf (h as the clock of a side with no creature; cards in hand only) | 2 / 10 | 1 better, 3 worse (85 vetoes) |

The first P(win) leaf preferred passing to playing a land, since a land left the hand. It also
preferred holding a creature to casting it, since h promised a faster clock than the board.
Counting cards in hand and in play, and using h only as a lower bound on a clock, removed both
biases. On replayed states, the vetoes dropped from 27 to 1 in 42 decisions.

### Not yet

- **Determinization.** Hidden cards are weighed one by one, as if independent. Sampling whole
  hands (their size fixed) and voting would keep their correlation.
- **The opponent's deck list.** It is guessed from the cards seen, at 4 copies.
- **Draws beyond the turn**, for both players, at depth 2.
- **IR shapes the net still misses**: equipping, edicts, fights, quantities read from a decision,
  and the dies triggers listed as not read above. Among the positions of an external puzzle set,
  it also misses:
  - "sacrifice unless you pay";
  - attack triggers (`eventPattern`; a creature's own block triggers are read, `_block_event`);
  - regeneration shields;
  - a planeswalker's loyalty;
  - counters put on several creatures at once;
  - a sacrifice cost of a noncreature artifact;
  - the abilities of named tokens (Clue, Treasure): the Engine's IR names them without their
    rules.

### Compiled search (optional)

`python scripts/build_mypyc.py` compiles `relaxed.py`, `search.py` and the adversarial search's
modules (`adversarial.py` and those it re-exports, the script's `MODULES`) with mypyc, in place. It needs the dev extra (mypy) and a C compiler (MSVC Build Tools on Windows).
Python then loads the compiled modules instead of the sources; `--clean` removes them. Without
them, everything runs as plain Python, as in CI. The package warns when a compiled module is
older than its source: rebuild after editing one.

On the bench positions' nets, offline, the results are the same: the same h on the recorded
markings, and the same tree at a fixed node budget. In CPU time, a relaxed evaluation runs
×1.8–2.0 faster and the proof search ×1.35–1.65. `petri.py` and its `petri_*.py` modules stay in Python. The net builder
picks an arc and then drops it by identity (`arc is not own`), and mypyc copies small tuples,
so that test would fail.

### Search components (`effect_graph/components.py`)

Each moving part of the v3.1 search is a named `typing.Protocol`, with a registry from a name to
a factory. The defaults reproduce today's wiring exactly; `tests/test_search_golden.py` pins
today's verdicts, node counts, lines and values on small positions so a refactor cannot drift.

| Part | Computes (units) | Default | Today's code | Heuristic it uses |
|---|---|---|---|---|
| `Heuristic` | h of one side (actions to its `Victory`, passes included; `inf` out of reach), the relaxed plan, the plan's landmarks | `relaxed` (`py-relaxed`, `kernel-relaxed` pin one implementation) | `relaxed.Relaxation`, one per side, read through `AndOrSearch.h` / `landmarks_at` | itself: the delete relaxation with firing budgets, in Python or the compiled kernel (`DEEPDECK_NET_KERNEL`) |
| `Search` | a verdict (`proven`, `disproven`, `unproven`, `budget`) and the proof tree, for a node and time budget | `pn-andor` | `adversarial.AndOrSearch.prove` | my h (proof numbers, landmarks that filter replies, K of a loop step without pumps); their h (their plan, `threatened`) |
| `Evaluator` | the expectimax's leaf, P(win) in [0, 1] | `race-v1` | `adversarial.Expectimax.win_probability` | both h as clocks (h / passes per round, never faster than the board's damage), `equity.race_equity`, plus `card_value` × cards up |
| `MovePolicy` | the Engine action when nothing is proven | `playbook-v2` | `ForgeReferenceAgent` with `CastScorer` | no net h: `CastScorer` uses `equity.race_equity` on `ZoneValuer`'s own clocks |
| `Arbiter` | whose move is played: proof, policy or expectimax | `veto-margin` (0.05) | `AdversarialPlannerAgent._overrides` / `_hidden_risk` | none: it compares the evaluator's P(win) |

The expectimax that serves the evaluator also reads my h: it orders my moves by it, prunes a
move after which it is infinite, and ranks the opponent's hidden-hand answers by it.

#### The combat bound (`combat_bound.py`, `damage_through.py`)

How much damage does the defender take if it blocks to take the least? The bound answers
without playing the combat out, as a sum of contributions, each read from how the net encodes
one block primitive. It only orders the search's work: every reply is still played on the net.

| Primitive | Read from the net | Function |
|---|---|---|
| unblocked attacker | its `hit` transitions (power to the defender's life lost) | `unblocked` |
| evasion (flying without a flier or reach in front, unblockable, protection, a kind that can't block) | the `block` transitions that exist for the pair | `evasion` |
| one blocker | a `block` taking the attacker and one creature | `single_block` |
| menace | a `block` taking the attacker and two creatures | `menace` |
| more blockers on one attacker | a `block` that reads the kind as blocked and takes one creature (`#help`) | `join` |
| at most one blocker | no join for the attacker, or a join guarded on its counter place | `blocker_cap` |
| can't block for now | a `prohibition` guard on a block | `cant_block` |
| trample | the blocked attacker's `strike` on the defender: power less the toughness left of every blocker | `trample` |
| first strike, double strike | a `hit` or a `strike` in the first-strike damage step; a double striker has one per step | `unblocked`, `trample` |
| a blocker's first strike | its `strike` in that step: a blocked attacker it kills deals nothing in the next one | `first_strikes` |
| a creature that must be blocked, or that all must block | the guards on the pass out of the blocks: only declarations that obey them are listed | `CombatModel.unmet` |
| a blocker that gains its controller life | its `strike` adds to the defender's life gained | `lifelink` |
| a trigger a block feeds | a forced move that changes power, adds toughness, puts counters or moves the defender's life | `combat_effects.py`, `block_trigger` |
| an effect on a blocked attacker | a move of mine is an option I may leave; one that writes nothing the damage reads contributes nothing | `combat_effects.py`, `blocked_effect` |

The number is the damage dealt when both players only pass after the blocks, less the life a block
trigger or a blocker with lifelink gives the defender (under 0 when it gains more than it takes).
Infect gives the defender poison counters, so there are two totals, life and poison, which never add up
(`CombatModel.dealt`). As one number, poison is scaled to reach the life left when it reaches the
counters missing to 10 (those already there count), and the larger of the two is taken. It is kept low where it is not exact: a double striker's second strike
counts the blockers as if the first had left no damage on them.

**Unknown primitive, no bound.** A combat that involves anything else gives no bound, and the
search does there what it does without one. The reasons are counted by name
(`AdversarialResult.verify["boundAbstained"]`, the agent's `bound.abstained.<primitive>`):
`mixed` (a creature that deals both life loss and poison), `lifelink` (a blocker gains life in the regular
damage step while an attacker of mine strikes in the first one, and may win or kill it before the gain), `blockCost` (a block with a cost or a limit), `guard:<place>`
(a guard of another shape on a block), `damage` (a damage weight that is not linear), `mustBlock`
(no declaration found obeys the block requirements), `block` (a block of another shape), and three families that say why:

- `blockTrigger:<why>`, a block feeds a trigger that is not bounded: `choice` (a player chooses),
  `cost`, `shrink` (toughness lost: a creature may die before damage), `notLinear`, `unread` (an
  effect the net does not have), or the place it writes;
- `blockedEffect:<why>`, a move on a blocked attacker that is not mine to leave out: `removed`
  (out of combat), `moved` (to another kind), `unread`, the place it writes, `pending` (its trigger
  waits already) or `step` (a step of this combat feeds it);
- `firstStrike:<why>`: a `death` or a `hit` in the first-strike step changes the damage of the
  next one (a trigger, a bonus that leaves), or several blocked tramplers of one kind face first
  strikers (`shared`: the net marks damage per kind).

Three switches use it, each off by default (constructor argument of `AdversarialPlannerAgent`,
attribute of `AndOrSearch`, registry in `components.py`, environment variable):

| Switch | On | What changes |
|---|---|---|
| `attack_order`, `ATTACK_ORDERS`, `DEEPDECK_ATTACK_ORDER` | `guaranteed-damage` | a node's first proof number is its relaxed h times (1 − v), never under 1; v is the share of the defender's life an all-out attack from that position takes against the best block, capped at 1. Lines that get more damage through are tried first. The value is read at the position as it is (the stack resolves, I pass to combat): moves not made yet are not assumed to commute |
| `reply_order`, `REPLY_ORDERS`, `DEEPDECK_REPLY_ORDER` | `strongest` | where the search took the natural blocks only, the verification first adds the `strongest_replies` (8) declarations that let the least damage through, then walks the others as before. An order: no declaration is left out |
| `proof_gate`, `PROOF_GATES`, `DEEPDECK_PROOF_GATE` | k (`on`: 3) | before `prove` reports a proof, and before the agent plays the move closest to a proof (`play_most_proving`), the proof must survive the k strongest declarations at each of its combat nodes. One that does not is unproven again, the search goes on with those replies, and the root move it went through is not played as "closest to a proof" |

The gate's counts are in `AdversarialResult.verify` (`gateChecked`, `gateRejected`, `gateRanks`:
the rank of the reply that beat each rejected proof, 1 being the strongest) and in the agent's
counters (`gate.checked`, `gate.rejected`, `gate.rank.<n>`, `gate.noMove`).

#### The subgoal planner (`subgoal.py`, `subgoal_sources.py`)

Off by default. When the opponent has no answer before combat, the search for a win is cut in
two: *how do I reach X?*, a best-first search over my own main-phase moves with no opponent in
it, then *having X, do I win?*, the proof search from the position reached. X is not
sufficient, so this is generate and test: a position the proof search refuses is dropped and the
next one is tried. A position it proves is joined to the root by its moves in the same proof tree
(`graft`), and the whole tree is verified against every reply the net allows. The line is then
followed like any other.

**Where X comes from.** The combat bound says what an all-out attack from here lacks against the
block that lets the least through. One generator per block primitive reads, from the net's
arcs and guards, what would close that gap:

| Primitive | Subgoal |
|---|---|
| `unblocked` | the attacker strong enough and nothing left able to block it, or enough of the pumps that land with the first unblocked hit |
| `evasion` | the same for a kind of its card that fewer creatures can block |
| `menace` | the same for a kind that takes two blockers, at most one of them left |
| `single_block` | so few creatures able to block that the attackers left alone are lethal |
| `trample` | enough power over the toughness of all its possible blockers, or of each one alone when only one may block it |
| `blocker_cap` | the guard that lets a second creature join closed, and enough power over each blocker alone |
| `cant_block` | a prohibition guard on a block made false, when that alone makes the attack lethal; else a set of them that does, with none to spare |
| `kept_home` | a creature that stays home may attack, when the attack with it is lethal: a prohibition on its attack lifted, or enough mana kept for an attack tax (or the tax gone) |
| `direct_damage` | the opponent's life down to what the attack takes through every block, by losses outside combat; and down to nothing, with no attack at all |
| `empty_library` | the opponent's library down to what the attack and the sources I keep still take out of it, a draw among them |

**An attack tax.** An attack that costs mana is paid from my untapped sources. When they cannot pay for
every creature, the attack read is the best of a few (`TAXED_ATTACKS`): the strongest first, then one
that starts with each other kind. The number may be under the best attack's, so it is an estimate
(`subgoal.estimated.attackTax`) and the position is never called short. Every condition on the attack
also asks for the mana that attack costs, so a line that spends it does not reach the subgoal.

**Life lost outside combat.** Where a move of mine or a trigger can take the opponent's life before
combat (a ping, a drain, burn), it counts with combat damage: the conditions on an attacker's damage
read the life lost since the root too, so a pump and a ping add up. `direct_damage` is also proposed
where there is no attack to read, or where the bound abstains on it.

**Poison.** Each condition aims at the total its attacker deals to: the poison counters missing for a
creature with infect (or one that gains it), the life left for the others. Counters given outside combat
count with infect as a ping does with life, and `direct_damage` has the same two subgoals for them.
Proliferate counts once the opponent has a counter.

**The library.** A player who draws from an empty library loses: a third total, the cards left plus one
draw. `LibrarySources` (`library_total.py`) reads from the net's arcs what takes cards out of the
opponent's library: draws asked of that player, mill, exile. A trigger or a spell that waits is worth
what it does once it resolves, so the value goes back to the move, the blocker or the unblocked hit
behind it. Moves that spend the same things (the targets of one spell) are one source, counted
as often as what it spends (cards, taps, loyalty) allows. Cards milled count, but at least one draw must follow.
Where all the sources together, at the most they can take and with mana left out, do not reach the total,
nothing is proposed and nothing more is computed. Otherwise there is one subgoal per set of
sources to keep that the mana pays for (`library_goals`): each still there, the mana for them, and
the cards already out with those still to come enough. What a kept source takes may depend on the
position ("a card for each one exiled from their hand"), so adding to that count is progress.
`after_combat` and the choice of the attack compare the cards left in the library too, when it can be emptied.

Some moves only count once blocks are declared. When the judge does not prove a block at once
(`_by_cases`), the library's subgoals are read again there (`_after_blocks`) and searched for with my moves of
that step, for `AFTER_BLOCKS` (64) expansions. The first `AFTER_BLOCKS_JUDGED` (2) positions reached get
`JUDGE_AT_ONCE` expansions in the same tree. Counters: `subgoal.proposed.after_blocks`,
`subgoal.reached.after_blocks`, `subgoal.proven.after_blocks`.

The planner makes the draws that wait before its next move, taking an unknown card when there may be
one. The moves it plans after a draw are then followed from each card the draw may bring, up to
`OUTCOMES` (128) positions, and each of them has to be proven (`subgoal.outcomes`). A planned move joins the
proof only where the judge's own rules allow it (`ChildGenerator.planned_child`): not before a trigger of
mine or a draw that waits, not while the opponent owes a choice, not when the Engine refused it, and with
the same answers for the opponent. This is order only: every line is still
proven by the judge. Not read: a permanent untapped to be used again, and a creature that dies of damage.

First and double strike and the bounded block triggers change the numbers in these conditions.
Where the bound abstains because it cannot read the damage or the blocks there is no subgoal on the attack. Where
it abstains for an effect on top of a combat it does read (`ESTIMATED`: a block requirement nothing obeys, a
blocker's lifelink after a first strike, a move or a trigger on a blocked attacker, deaths in the first-strike step), the
subgoals are read as if that effect did nothing: a gate needs the right number, a subgoal only has to
point somewhere, and the proof search judges what it leads to. The position is never called short
there, so the judge gives it its full look. `join` has no generator of its own. Subgoals are
read once, from the root: one that needs two primitives at once (one blocker fewer *and* a pump)
is not proposed as such, though the proof search may still find the second half from the first.
A guard that my own pass out of the main phase has too is no prohibition on blocks: it is a choice
that waits and holds every move (where an Equipment goes), and nothing is proposed from it.

**Attack first, finish after.** The table asks for an attack that is lethal by itself. Another kind of
win keeps cards for later: the attack forces blocks, and what is left (burn for the last points, a
small damage spell on a blocker already damaged, a creature of mine whose death deals damage) ends
the turn. `after_combat` values a position for that: everything attacks, the block that lets the
least through is declared, both sides pass to the end of combat, and the relaxed plan from there
must win before my cleanup step. Where it cannot, the plan is read once more with the blocks just
declared, for a finish that only works before the damage, and counts `IN_COMBAT` (4) moves more, so it comes
after most finishes after combat. `SubgoalSearch.after_combat` orders my main-phase positions by the
casts and activations left in that plan, then by the life left, starting with the root: attack at
once and keep every card. The judge starts at the beginning of combat. The root's attack gets
`JUDGE_AT_ONCE` (4000) expansions, the others `JUDGE_NODES`. The search gives up when its first
`BARREN` (300) positions have no such plan. The relaxed plan is optimistic, so it only orders.

**One block at a time.** A finish after combat has to beat every block. The proof numbers of an
opponent's node add up over its children, so with many blocks the attack looks dearer than any
move that puts it off, and the budget is spent on those. The judge therefore takes these positions by
cases first (`SubgoalPlanner._by_cases`). It values the attack with everything and the attacks that
keep one or two kinds home (`finish`, against the first block the search orders), and takes the best
`ATTACKS_TRIED` (3) in turn. Each block gets `JUDGE_NODES` expansions of its own, and the first one that
holds ends that attack. Blocks that held are looked at first in the next one. The blocks are nodes of
the judge's own tree, and the proof is then verified against every reply like any other. When no
attack passes, the judge searches as before. `subgoal.byCases` counts the attacks proven this way.

**Choices still open.** A subgoal may hold while a trigger of mine waits, or while a spell of mine is
kept on the stack for a copy to read. Where that is a loop, the judge can spend its whole budget going
round it. So the position is finished up first (`SubgoalSearch.finish_up`): the fewest moves that empty
what keeps me from going on to combat, the subgoal still holding, among at most `FINISHING` (64)
positions. The judge gets that position, then the one reached. Draws are left to the judge.

**Whose turn it is.** Each subgoal has its own search. The next one to expand a position is the one
with the least `made × 4^closest` (`Effort`): the positions it made and the nodes its rejected positions
cost the judge, four times lighter per action its closest position is nearer to its subgoal. A
search that comes nearer gets most of the work, none waits for ever, and the order does not depend
on the clock.

**What the judge spends.** Before the proof search looks at a position reached, the combat bound
does. Where neither an all-out attack nor the attackers of one kind alone are lethal, it gets
`JUDGE_SHORT` (40) expansions instead of `JUDGE_NODES` (400), since a win may still be one the
bound does not read. Nothing is dropped unseen.

**The distance** orders the positions. It estimates actions: a failing condition costs its gap
over the most one transition moves it, so a removal is one action and a pump is one action. A
lever several conditions share (one attacker's power against each blocker) is counted once. It
looks one step back: the cheapest of my moves that helps, with its own failing conditions and
the mana it lacks. Ties go to the position with the most mana still to be made. It is an
estimate, not a bound: it only orders. There is no dead-end cut on mana, since a later move may
untap a source or a trigger may help for free; such positions go to the back.

**The switch.** `AdversarialPlannerAgent(subgoal_planner="combat-bound")`, `SUBGOAL_PLANNERS` in
`components.py`, or `DEEPDECK_SUBGOAL_PLANNER=1`. The planner makes at most `subgoal_nodes` (4000)
expansions, and has a proof search of its own, so it changes nothing in the main search.

- With worker processes (`workers` > 1), the main search starts at once on the whole budget and the
  planner runs beside it, in the parent process, which would only wait. The first line found wins. The
  planner gives up (`subgoal.stopped`) once the workers have a verified proof or a real disproof, or,
  when they ended without an answer, once `subgoal_share` (0.25) of the budget is spent. It uses one more
  core, and the memory budget is shared between one more process (`default_memory_mb(workers + 1)`).
- With one process it goes first, on `subgoal_share` of the budget, and the main search has the time left.

The planner's nodes are never charged to the main search. `pns_nodes` is a limit for each worker, while
a parallel result's `nodes` is their sum: a sum over the limit does not mean the limit was met.

The planner does not run outside my first main phase, against a hidden hand, or when the
opponent has a move to make at once (`subgoal.skipped.<reason>`). The other counters:
`subgoal.proposed.<primitive>`, `subgoal.abstained.<primitive>`, `subgoal.estimated.<primitive>`
(subgoals read where the bound abstains), `subgoal.reached.after_combat`, `subgoal.unreachable`,
`subgoal.nodes`, `subgoal.generated`, `subgoal.lost` (moves left out because I lose by making them: a
subgoal reached there is worth nothing), `subgoal.reached`, `subgoal.hopeless` (positions the judge
rejects without an expansion, since not even the relaxed game wins from them), `subgoal.short` (the bound called the
position reached short), `subgoal.rejected`, `subgoal.proven`,
`subgoal.proven.<primitive>`, `subgoal.judgeNodes`, `subgoal.ms`.

## Hypothesis verifier (`effect_graph/hypothesis_verifier.py`)

A hypothesis is a set of linear constraints on the marking at the end of named steps of the
turn: `Victory(me) >= 1`, the power of a creature kind `>= 10` at declare blockers, life lost
`>= 20` with every non-combat producer forbidden. `Verifier(net, marking).verify(h)` answers:

- **infeasible**, with the facts that conflict: initial counts (`bf:me:Mountain = 2`), "these
  places are empty now" (one fact for every empty place of the problem), the hypothesis, the
  forbidden transitions, the bounds the verifier derived (an attacker adds 5..8 per hit) and the
  opponent's best block. The set is irreducible (drop one fact and the rest is feasible).
  `Verdict.rule()` turns it into a rule: any position with these counts (and the same
  `context`: phase, starting life, the places only the passes change) makes the hypothesis
  infeasible;
- **feasible**, with how often each transition fires per step in a plan with the fewest choices,
  and for each constraint its best value over every plan (`tight` when the best only just meets
  the right side: the quantity that must be reached).

`routes()` lists the families of `Victory`: each opponent's loss that hands over an `Alive`
token and, for a counter threshold (life lost), each family of its producers alone (combat
damage, casts, activations, triggers). `landmarks(h)` lists the transitions every plan needs
(forbidding one makes `h` infeasible).

**Method: the state equation by step.** `sigma[k][t]` counts the firings of t in step k; the
marking at the end of step k is `E_k = M_k + C sigma_k >= 0`. The pass to the next step is the
control net's own `pass` transition applied to `E_k`: its resets, transfers and outputs are
linear, so the places a boundary empties (the mana pool, CR 106.4; damage and "until end of
turn" at cleanup) come from the net, with no list kept here. Only the order inside a step is
dropped: every cost is kept. A read or a guard holds at some moment of the step when its
transition fires (an indicator, big-M from the bounds); a once-only transition guarded by a
threshold on a counter that only grows (`lifeLost >= startLife + lifeGained`) also gets the cut
"if it fires, the counter meets the threshold by the end of the turn", which keeps the LP
relaxation tight. A weight that reads the marking (an attacker's power) makes a product
`sigma * E`, bounded by McCormick envelopes; the bounds come from a first, looser problem
(one LP per bound, cached per position and relevant set). Solver: HiGHS through SciPy
(`milp`, integer firings; `linprog` for the Farkas certificate of a refutation, then
QuickXplain for an irreducible subset).

**Small problems.** A transition enters only if it is backward-relevant: a place wanted up keeps
all its producers, a place wanted down all its consumers; transitions that can never fire this
turn (forward reachability) and places no live transition touches (constants of each step,
read from the passes) are left out. On the largest test net (4 attacker kinds, 3 blocker kinds,
lands and a pump) the problem has 28 transitions, 50 places and 343 variables over 9 steps.

**Blocks.** The opponent's best block is a max-weight assignment of its untapped blockers to the
attackers over the net's block transitions: flying and reach decide which pairs exist, menace
needs a pair of blockers, an attacker takes one block group (the net's pair). The weight is the
damage prevented: the power, or with trample the first blocker's lethal share. For each choice
of attackers the blockers could meet (how many of each kind), the block is fixed in the state
equation and recomputed once with the powers of the plan found (pumps before blocks are seen);
a block whose blocker or attacker left before blocks is dropped (each leaver costs one block).
The hypothesis is refuted only if every choice of attackers meets a block that refutes it.

**Soundness.** Every firing sequence of the net, with the search's opponent (it only blocks),
satisfies the constraints, so *infeasible* is sound; *feasible* may be optimistic (the order
inside a step, the per-step estimates of a weight that reads the marking). Assumptions: no place
holds more than 10^4 tokens in a turn (big-M), and the opponent blocks at the start of the
declare-blockers step.

**Measured** (hand-built nets, `tests/test_hypothesis_verifier.py`, one desktop core): on the
largest test net, `Victory` feasible at 9 life 0.1-0.25 s; refuted at 10 life after all 36
choices of attackers 1.1-1.6 s; "power >= 8" (feasible, tight) and "power >= 9" (refuted)
0.03-0.05 s; "life lost >= 9" 0.1-0.2 s. Cases tested: mana made in one step cannot pay in the
next; a flying route refuted by a flying or reach blocker, not by a ground one; trample over one
blocker (3 of 5 through, tight); a power reached only with all three lands (tight at 8, refuted
at 9 with the land count as the reason); forbidding a pump makes a win infeasible (a landmark);
routes split by family (neither combat nor the ability alone wins, both together do).

**What the net does not say yet.** "Can't be blocked by more than one creature" is not among
the net's combat keywords; a creature that joins a block (`#help`) absorbs damage only if the
attacker chooses to assign it some (`assign`), so the assignment leaves helpers out.

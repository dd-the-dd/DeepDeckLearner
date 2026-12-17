# Synergy decks: player intuitions turned into candidate models

Web research, December 2026. Scope: Legacy Energy aggro (Boros / Mardu / Naya) and
Legacy Ruby Storm, plus classic Magic theory on aggro, card rate, tempo, threats and
answers, and storm arithmetic. All text below is a paraphrase. Each source gets at
most one short quote. Card rules are summarized from memory of the Oracle text and
must be checked against the Engine's parsed rules before any model uses them (the
Learner reads effects from the Engine IR, not from this file).

## How to read this file

Each intuition has four parts:

1. **Intuition**: what players believe, in one or two sentences.
2. **Sources**: URL, site and author.
3. **Candidate model**: a formula with every variable defined.
4. **Card features needed**: what the effect graph must extract from the rules.

Shared notation, used throughout:

| Symbol | Meaning |
|---|---|
| `t` | turn index, counted from the turn the card is cast (t = 0) |
| `H` | horizon in turns (2 to 4 for the early game in Legacy) |
| `MV(c)` | mana value of card `c` |
| `L` | opponent life total (20 at game start) |
| `S(t)` | probability that a permanent is still on the battlefield at turn `t` |
| `r` | opponent's removal rate: chance per turn that a given threat is answered |
| `d` | "damage per card" exchange rate, 2 in the Philosophy of Fire |

A simple survival model, used whenever a model needs `S(t)`:
`S(t) = (1 - r)^t`, where `r` is estimated from the opponent deck's count of cheap
answers that hit this card type (creature removal, planeswalker removal, sweepers).

---

## Part A. General theory

### A1. Role assignment: who is the beatdown

1. **Intuition.** In most matchups one deck must race and the other must survive and
   win the long game. A player who picks the wrong role loses. Signals: more damage
   means beatdown; more removal, counters and card draw mean control.
2. **Source.** Mike Flores, "Who's the Beatdown?", Star City Games (reprint of a 1999
   article), https://articles.starcitygames.com/articles/whos-the-beatdown/.
   Quote: "The player who misassigns himself is inevitably the loser."
   Also Reid Duke, "Role Assignment", Wizards Level One (listed in search, not read).
3. **Candidate model.** Let `T_us` be our expected turn to kill (goldfish clock, no
   interaction) and `T_opp` the opponent's, each computed with the other deck's
   interaction applied. Define the role score
   `R = (T_opp - T_us) / max(T_us, T_opp)`.
   `R > 0`: we are the beatdown (spend resources on damage, ignore card parity).
   `R < 0`: we are control (spend removal on threats, trade, aim for card advantage).
   Flores's three signals become the features of a fallback estimate when the clocks
   are uncertain: damage density, removal density, and permission plus draw density.
4. **Card features.** Damage per turn of each card (power, burn, drain), removal and
   counter counts, card draw counts, and the goldfish clock of the whole deck.

### A2. Philosophy of Fire: cards are worth damage

1. **Intuition.** Life is a finite resource and every way of dealing damage can be
   priced in cards. The unit is Shock: one card, one mana, two damage. A card that
   deals more than two is worth more than a card. A creature that keeps attacking is
   a burn spell that repeats.
2. **Sources.** Adrian Sullivan (1999 idea) as retold by Mike Flores:
   "2-3-4: The Philosophy Of Fire And The High-Water Mark", Star City Games, 2012,
   https://articles.starcitygames.com/articles/2-3-4-the-philosophy-of-fire-and-the-high-water-mark/
   (quote: "What if we consider every card worth two life points?") and
   "Life and Cards I: Philosophy of Fire", Wizards Making Magic, 2014,
   https://magic.wizards.com/en/news/making-magic/life-and-cards-i-philosophy-fire-2014-04-28
   (quote: "any method of killing an opponent can be associated with some number of cards").
3. **Candidate model.**
   - Damage-equivalent of a card: `D(c) = sum over t=0..H of dmg_t(c) * S(t)`, where
     `dmg_t(c)` is the damage the card deals at turn `t` if it is still present
     (power if it connects, burn, drain, sacrifice damage).
   - Card-equivalent: `E(c) = D(c) / d`, with `d = 2`. `E(c) > 1` means the card is
     "worth more than a card" in the race.
   - Cards needed to win: `N = ceil(L / dbar)`, where `dbar` is the deck's average
     `D(c)` over the cards it expects to cast. With seven cards in hand and one draw
     per turn, the kill turn is roughly `T = max(0, N - 7) + (mana gate)`.
   - Life gain reverses the ratio: each life point we gain cancels `1/d` of an
     opponent burn card.
   - High-water mark: the format's common damage numbers set the toughness a creature
     needs to survive. Let `k` be the most common cheap damage amount (3 for
     Lightning Bolt, 1 to 2 for Orcish Bowmasters pings). A creature with toughness
     above `k` costs the opponent two cards to remove; at or below `k`, one card.
4. **Card features.** Power, damage effects and their targets, recurring attack value,
   lifelink and life gain amounts, toughness compared with the format's common damage.

### A3. Rate: value per mana compared with a baseline

1. **Intuition.** Rate is effect divided by cost. A card is good if it gives more than
   the baseline for its mana value, then adjusted for synergy and for what opponents
   play. Vanilla stats set the baseline: a one-mana creature should be about a 2/1, a
   two-mana creature about a 2/2 (3/2 or 3/3 with colored costs). Abilities add value
   in tiers: minor (about half a mana: trample, vigilance), medium (half to one mana:
   first strike, flying, haste), major (one mana or more: double strike, lifelink,
   hexproof, indestructible).
2. **Source.** Patrick Chapin, "How To Evaluate Magic Cards", Star City Games, 2016,
   https://articles.starcitygames.com/articles/how-to-evaluate-magic-cards/.
   Quote: "Rate is a way of looking at a card's efficiency."
3. **Candidate model.**
   - Value in mana-equivalents: `V(c) = V_stats(c) + sum_k a_k(c) + V_etb(c) + V_rec(c)`,
     where `V_stats` reads the vanilla table backwards (stats to the mana that buys
     them), `a_k` are ability bonuses from Chapin's tiers, `V_etb` the one-off value
     of enter triggers, and `V_rec` the discounted recurring value
     (`sum over t=1..H of g_t * S(t)`, with `g_t` the value produced at turn `t`).
   - Rate: `rate(c) = V(c) / MV(c)`.
   - Rate above format curve: `RAC(c) = V(c) / B(MV(c))`, where `B(m)` is the mean
     `V` of the playable cards of mana value `m` in the format's top decks. Using
     the format mean instead of the vanilla table captures Chapin's point that rate is
     format-relative (Counterspell is strong in one format and weak in another).
   - Interaction correction: `V_int(c) = V(c) * S_bar(c)`, where `S_bar(c)` is the
     card's average survival against the expected removal suite (a card that dies to
     every common removal spell keeps less of its recurring value).
4. **Card features.** Power and toughness, keyword list, enter triggers, recurring
   triggers (upkeep, end step, attack), colored versus generic cost, and the format
   baseline per mana value (computed from the meta decks the Learner already holds).

### A4. Tempo: board presence and mana efficiency

1. **Intuition.** Tempo is the board-presence lead and the pace it gives. Wasted mana
   is lost tempo. Cheap creatures are weak in a fair fight, so the cheap deck must keep
   its lead and win before the opponent's more powerful cards matter. Removing a
   blocker cheaply so the attack continues is a tempo play. Tempo and card advantage
   compete early; cards matter more late.
2. **Sources.** Reid Duke, "Tempo", Wizards, 2014,
   https://magic.wizards.com/en/news/feature/tempo-2014-09-22
   (quote: "I choose not to measure tempo in any kind of numeric way.");
   Reid Duke, "Tempo & Card Advantage: A Delicate Balance", Wizards, 2014,
   https://magic.wizards.com/en/news/feature/tempo-card-advantage-delicate-balance-2014-11-17;
   Reid Duke, "Aggro Decks", Wizards, 2014,
   https://magic.wizards.com/en/news/feature/aggro-decks-2014-09-29
   (quote: "win every game by turn five.").
3. **Candidate model.** Duke declines to give a number; the following proposals fill
   that gap.
   - Mana deployed: `M_us(t)` is the sum of MV of our permanents on the battlefield at
     turn `t` (tokens count at the MV of the cheapest card that makes one such token).
     Tempo lead: `tau(t) = M_us(t) - M_opp(t)`.
   - Mana efficiency: `eta(t) = mana spent at turn t / mana available at turn t`.
   - Tempo swing of a removal spell on a blocker: `delta_tau = MV(blocker) - MV(removal)`,
     plus the damage the freed attackers deal before the opponent rebuilds.
   - Stage weight: a game value of `W = w(t) * tau + (1 - w(t)) * card_adv`, with
     `w(t)` decreasing in `t` (tempo weighs most early, cards weigh most late).
4. **Card features.** MV of permanents and tokens, mana available per turn, cost of
   removal versus cost of its target, enters-tapped lands, haste.

### A5. Threats and answers: there are no wrong threats

1. **Intuition.** A threat is low-risk: either the opponent has an answer and the
   trade is about even, or they do not and the threat wins. Answers can be wrong
   (no target, wrong type). Cheap threats exploit the gap between one- or two-mana
   threats and three- to five-mana answers. Aggro still needs a few answers, tailored
   to the blockers it expects.
2. **Source.** Reid Duke, "Threats and Answers", Wizards, 2014,
   https://magic.wizards.com/en/news/feature/threats-and-answers-2014-09-08.
   Quote: "While there are wrong answers, there are no wrong threats."
3. **Candidate model.**
   - Bodies per card: `b(c)` (Ajani makes 2, Ocelot can make 1 + a token per turn).
   - Threat units presented by turn `t`: `U_T(t) = sum of b(c)` over cast threats.
   - Answers the opponent can deploy by turn `t`: `U_A(t)`, drawn from a hypergeometric
     model of their answers in library and hand, capped by their mana.
   - Surviving threats: `U_T(t) - min(U_T(t), U_A(t) * e)`, where `e` is bodies removed
     per answer (1 for spot removal, all X/1s for a sweeper of size 1).
   - Answer correctness: `p_hit(a)` is the fraction of our threats an answer `a` can hit.
     A one-for-one answer against a two-body card has an effective card exchange of
     `1 / b(c)`.
   - Cost gap: `gap = mean MV(opp answers) - mean MV(our threats)`. A positive gap
     means we deploy faster than they answer.
4. **Card features.** Number of bodies per card (including tokens and delayed
   tokens), card types for removal matching, opponent answer counts per type and
   their MV, sweeper damage amounts.

### A6. Snowball and must-answer threats

1. **Intuition.** Some cheap permanents grow the board every turn they survive, so
   the opponent must spend an answer quickly or fall behind for good. Duke's Xenagos
   example: early tempo turns into card advantage because each surviving turn leaves
   a body behind even if the source dies later. Dexerto and MTG Rocks describe Ocelot
   Pride the same way (see section C).
2. **Sources.** Duke, "Tempo & Card Advantage", above; Jack Bye, Dexerto, 2024 and
   Nathan Ball, MTG Rocks, 2024 (section C).
3. **Candidate model.**
   - Snowball value: `SB(c) = sum over t=1..H of g_t(c) * S(t)`, where `g_t` is the
     value of what the card leaves behind at turn `t` (tokens, counters, cards).
     Values left behind stay after the source dies, which is what separates a
     snowball card from a plain beater.
   - Compounding: if output grows with the board (token copiers, anthem effects),
     use `g_t = g_0 * (1 + rho)^t`, with `rho` the growth rate (for example token
     doubling once a threshold is reached).
   - Must-answer index: `MA(c) = SB(c) / C_ans(c)`, where `C_ans` is the opponent's
     cheapest cost (mana plus cards) to answer `c`. `MA > 1` means not answering it
     is worse for them than spending the answer.
   - Answer pressure: the opponent's optimal response turn is the first `t` where
     the accumulated snowball exceeds `C_ans`.
4. **Card features.** Recurring token makers and their conditions, value left after
   the source leaves, growth or copy effects, thresholds (ascend: ten permanents).

### A7. Going wide against blockers, and removal per blocker

1. **Intuition.** A wide board of small creatures beats a few blockers: the opponent
   can block only some attackers, so cheap removal on the few blockers that matter
   keeps damage flowing. A sacrifice outlet turns surplus or doomed creatures into
   damage. Duke mentions removing a blocker so the attack continues; the CardsRealm
   Energy guide describes outnumbering the opponent's answers.
2. **Sources.** Duke, "Tempo" and "Aggro Decks", above; Eltinho, CardsRealm Legacy
   Boros Energy guide (section B1).
3. **Candidate model.**
   - Attackers `A` with powers `p_1 >= p_2 >= ...`; opponent blockers `B`. With
     single blocks, the opponent blocks the largest attackers it can kill or trade
     with. Damage through: `D_through = sum of the A - B smallest powers` (a lower
     bound; first strike and evasion raise it).
   - A spot removal at mana cost `m` that removes the blocker raises damage by about
     the power of one more unblocked attacker: removal yield
     `y = (p_(B) * turns remaining) / m` damage per mana.
   - Removal per blocker economy: `rho_rem = (our cheap removal count) / (blockers the
     opponent can present by turn H)`. If `rho_rem >= 1`, the opponent has no lasting
     block; if it is well below 1, go-wide width must make up the difference.
   - Sacrifice outlet (Goblin Bombardment): each creature is worth at least one damage
     at any time, so blocking or removing it gives the opponent at most
     `power - 1` of value. Total reach from the outlet: `R_sac = number of creatures`.
   - Clock: `T_kill = min t such that sum over turns of (D_through + burn + R_sac at the
     end) >= L`.
4. **Card features.** Power, first strike, flying and other evasion, tokens per card,
   removal cost and target type, sacrifice outlets and their damage, opponent blocker
   counts and toughness.

---

## Part B. Energy aggro (Boros / Mardu / Naya, Legacy 2025-2026)

### Sources read for this deck

- Eltinho (translated by Antonio Carlos), "Legacy Boros Energy: Deck Tech and
  Sideboard Guide", CardsRealm, 2025,
  https://mtg.cardsrealm.com/en-us/articles/legacy-boros-energy-deck-tech-sideboard-guide.
  Quote: "it was only a matter of time" (porting the Modern deck to Legacy).
- Joe Dyer, "This Week in Legacy: Energy!", MTGGoldfish, July 2026,
  https://www.mtggoldfish.com/articles/this-week-in-legacy-energy.
  Quote: "grossly absurd when it gets going".
- Wizards, "Banned and Restricted Announcement, December 16, 2024" (Modern, Amped
  Raptor), https://magic.wizards.com/en/news/announcements/banned-and-restricted-december-16-2024.
  Quote: "allows for some of the deck's most explosive starts".
- Card pages on Scryfall for the rules (for example https://scryfall.com/card/mh3/38/ocelot-pride).
- Decklist aggregators (mtgdecks.net, Hareruya) were seen only through search
  snippets: recent lists share four Ajani, four Ocelot Pride, four Guide of Souls,
  four Amped Raptor and often four Voice of Victory, with Swords to Plowshares and
  Galvanic Discharge as removal, and Goblin Bombardment or Thalia depending on the
  build.

### Summary of the community's view

The deck ports Modern's Energy core to Legacy. Boros is the fast version (Thalia,
Goblin Bombardment). Mardu adds hand disruption (Thoughtseize, Cabal Therapy) and
Orcish Bowmasters, and is more controlling. Voice of Victory and Hexing Squelcher gave
it ways to fight blue decks that hold up counters and removal. Dyer notes that it is a
real aggressive deck that does not need fast mana such as Ancient Tomb, which is rare
in Legacy. Its bad matchups are fast combo (Sneak and Show, Reanimator) and, for
Boros, Dimir Tempo. Boros can run on basics, which helps against Wasteland. Against
fair decks the guide calls the games attrition wars that Energy wins through card
advantage without losing tempo.

### B1. Cheap bodies that make more bodies (card-count advantage in creatures)

1. **Intuition.** Most of the deck's cards produce two or more bodies over a few turns
   (Ajani: two at once; Ocelot: a token per turn; Voice of Victory: two attacking
   tokens per attack). One-for-one removal therefore loses the card exchange, and the
   board outgrows the opponent's answers.
2. **Sources.** CardsRealm guide; Dyer (MTGGoldfish); Duke "Threats and Answers".
3. **Candidate model.** Bodies per card over horizon `H`:
   `b_H(c) = b_0(c) + sum over t=1..H of tok_t(c) * S(t) * q_t(c)`,
   where `b_0` is the bodies on entry, `tok_t` the tokens made at turn `t` if the
   trigger condition holds, and `q_t` the probability the condition holds (for Ocelot:
   the chance we gained life that turn). The card exchange against spot removal is
   `X(c) = b_H(c) / 1`; the deck-level overload ratio is
   `O(t) = sum of b_H over cast threats / U_A(t)` (see A5).
4. **Card features.** Enter tokens, recurring tokens and their conditions, temporary
   tokens (mobilize tokens are sacrificed at end of turn, so they count for attacks
   and triggers but not for blockers), token creature types.

### B2. Life gain as an engine condition, not only as a race tool

1. **Intuition.** Guide of Souls and Ocelot Pride keep the life race in our favor
   (CardsRealm). More importantly, the life gain switches on Ocelot's token: every
   creature entering with Guide of Souls in play gains life, and lifelink damage
   does too, so the condition is almost always met.
2. **Sources.** CardsRealm guide; Dexerto (section C).
3. **Candidate model.** Let `q_t` be the probability that we gain life during turn `t`.
   With independent sources: `q_t = 1 - product over sources s of (1 - P(s fires at t))`.
   Sources: lifelink creature deals damage (attack connects or blocks), Guide of Souls
   sees another creature enter (each token, each creature cast), Swords to Plowshares
   on our own creature (rare). Ocelot's expected tokens over `H` turns:
   `E[tok] = sum over t=0..H of q_t * S_ocelot(t)` (the cast turn counts if a source
   fires that turn, since the trigger checks at end step).
   Race value: life gained `G` cancels `G / d` opponent burn cards (A2).
4. **Card features.** Life gain triggers and their causes, lifelink, "if you gained
   life this turn" conditions, end-step trigger timing, creature-enter triggers.

### B3. Energy as a second mana pool

1. **Intuition.** Energy is banked from cheap creatures entering and spent on burst
   effects: Galvanic Discharge's damage scales with stored energy, Guide of Souls turns
   three energy into a flying +2/+2 attack, Amped Raptor spends its energy to cast the
   top card of the library for free. Wizards banned Amped Raptor in Modern because its
   free casting gives explosive starts, often adding one to four mana early.
2. **Sources.** Wizards B&R December 2024; CardsRealm guide.
3. **Candidate model.**
   - Energy income per turn: `e_t = sum over sources of energy granted at t`.
     Guide of Souls: one per other creature entering, so `e_t ~ creatures_entering_t`.
   - Energy stock: `E_t = E_(t-1) + e_t - spent_t`.
   - Exchange rates: Galvanic Discharge turns `x` energy into `x` damage to a creature
     (plus three energy it brings itself), so one creature removed costs
     `max(0, toughness - 3)` banked energy. Guide's attack trigger turns three energy
     into two power and flying for that creature.
   - Amped Raptor free-cast value: `V_raptor = P(top card nonland and MV <= energy) *
     E[MV of that card]` mana saved, plus one card of access.
   - Total effective mana at turn `t`: `M_eff(t) = lands(t) + V_raptor + energy spent
     as mana substitute`.
4. **Card features.** Energy gained and paid per effect, scaling damage by energy, top
   of library casting, mana values of the deck's nonland cards.

### B4. Ajani: two bodies, then a planeswalker for free

1. **Intuition.** Ajani is a two-mana card that already puts two creatures on the
   board. When another Cat dies (the Cat token in combat, an Ocelot token, Ocelot
   itself), Ajani flips into a planeswalker that makes more Cats, pumps them, or deals
   damage equal to the number of creatures we control if we have a red permanent. Any
   removal or block on our Cats therefore "pays" us.
2. **Sources.** CardsRealm guide (Bombardiers and Bombardment enable the flip);
   Scryfall card page https://scryfall.com/card/mh3/237. A Pojo review and a skeptical
   Tapped Out comment were seen only in search snippets and are not relied on.
3. **Candidate model.**
   `V(Ajani) = V(1/2 body) + V(2/1 token) + P_flip(H) * V_pw`, where
   `P_flip(H)` is the chance another Cat dies while Ajani is on the battlefield within
   `H` turns, and `V_pw` the value of the planeswalker side (its starting loyalty plus
   its first activation: a new 2/1 Cat, or damage equal to our creature count, or a
   +1/+1 counter on each Cat).
   `P_flip(H) = 1 - product over t of (1 - P(a Cat dies at t))`, where a Cat dies by
   our choice (sacrifice to Goblin Bombardment, attack into a blocker) or by the
   opponent's removal or blocks. Because we control a sacrifice outlet in Boros,
   `P_flip` is close to 1 whenever Ajani and Bombardment are both on the battlefield.
   Punishment term: opponent removal on a Cat token yields `V_pw` for us, so the
   effective value of their answer is `V(token) - V_pw`, which can be negative.
4. **Card features.** Enter token with its creature types, "whenever another Cat you
   control dies" trigger, transform to planeswalker, planeswalker loyalty and
   abilities, the red-permanent condition, creature-type tags on tokens.

### B5. Voice of Victory and Thalia: switching off the opponent's interaction

1. **Intuition.** Voice of Victory stops the opponent from casting spells during our
   turn, so counters, instant removal and flash blockers cannot stop the attack, and
   its mobilize tokens add attackers that also trigger Guide of Souls. Thalia makes
   every noncreature spell cost one more, which taxes removal and cripples spell-heavy
   combo. Dyer credits Voice of Victory and Hexing Squelcher with letting Energy fight
   blue decks.
2. **Sources.** Dyer (MTGGoldfish); CardsRealm guide (Thalia better against some
   decks, a liability against Bowmasters).
3. **Candidate model.**
   - Interaction lockout: `LO = fraction of the opponent's interactive cards that are
     only useful at instant speed on our turn` (counters, instant removal, flash
     creatures). With Voice on the battlefield, the opponent's effective answers on our
     turn drop to `U_A * (1 - LO)` and the rest must be cast on their own turn at
     sorcery timing.
   - Tax: Thalia adds `+1` to each opponent noncreature spell. For a fair deck the
     cost is `n_ncs(t)` mana per turn, with `n_ncs` their noncreature spells per turn.
     For storm, the cost of a chain of `S` noncreature spells rises by `S` mana, which
     usually breaks the chain (see Part C).
   - Thalia's value against a deck: `V_tax = min(n_ncs(t), spare mana of opponent)`
     mana-equivalents per turn, times `S_thalia(t)`.
4. **Card features.** Static "opponents can't cast spells during your turn", cost
   increase effects and what they apply to, mobilize tokens (tapped and attacking,
   sacrificed at end step), opponent card timing (instant, flash, sorcery speed).

### B6. Cheap premium removal on the few blockers

1. **Intuition.** Swords to Plowshares (one mana, exiles any creature) and Galvanic
   Discharge (one mana, energy-scaled damage) clear the one or two blockers that
   would stop the wide board, and also handle the opponent's big threats (the guide
   names Murktide Regent). The life Swords gives the opponent matters little when the
   board is wide.
2. **Sources.** CardsRealm guide; Duke "Tempo" (removing a blocker keeps the attack
   going).
3. **Candidate model.** For a removal spell `a` against blocker `x`:
   `gain(a, x) = (MV(x) - MV(a))` tempo `+ p_(x) * T_rem` damage freed over the
   remaining turns `T_rem` `- lifegiven(a, x) / d` cards (Swords gives life equal to
   power). The deck's removal coverage is `rho_rem` from A7. A removal spell is best
   spent when `gain` is highest, which ties targeting to the attack plan.
4. **Card features.** Removal cost, legal targets, exile versus damage, damage amount
   (fixed or scaled by energy), life given to the opponent.

### B7. Goblin Bombardment: every creature is reach and insurance

1. **Intuition.** Bombardment turns each token or doomed creature into one damage,
   gives inevitability at the end of a race, removes X/1 creatures, and flips Ajani on
   demand. Dyer notes Mardu still ends games quickly through it with Ocelot and
   Bowmasters tokens.
2. **Sources.** Dyer (MTGGoldfish); CardsRealm guide.
3. **Candidate model.** Reach `R_sac(t) = creatures(t)` damage available at instant
   speed. Kill condition with Bombardment: `L_opp(t) <= D_through(t) + R_sac(t)`.
   Floor value under removal: a creature targeted by removal still delivers one
   damage if we sacrifice it in response, so its removed-state value is 1 damage
   instead of 0. In the survival-weighted sums, replace `V * S(t)` with
   `V * S(t) + 1 * (1 - S(t))` damage.
4. **Card features.** Sacrifice outlets (cost, damage, speed), "dies" triggers they
   enable (Ajani flip), creature counts.

---

## Part C. Why Ocelot Pride and Ajani are above the curve

### What the community says

- **Ocelot Pride.** Dexerto (Jack Bye, 2024,
  https://www.dexerto.com/magic-the-gathering/modern-horizons-3-reveals-one-of-mtgs-strongest-one-drops-in-history-2748151/)
  points out that a one-mana 1/1 with first strike and lifelink already handles early
  attackers and gains life, that its end-step token comes almost for free because its
  own lifelink meets the condition, and that once we control ten permanents it copies
  every token that entered that turn. Quote: "one of the most pushed, low-cost cards
  in Magic's history". MTG Rocks (Nathan Ball, 2024, https://mtgrocks.com/ocelot-pride-mtg/)
  ranks it beside Ragavan as the deck's premium one-drop, stresses its synergy with
  Guide of Souls and Ajani, and notes that it shows up in most aggressive white decks.
  Quote: "may actually be the better card overall". The CardsRealm guide calls
  turn-one Ocelot into turn-two Ajani a very strong start worth keeping.
- **Ajani.** Wizards listed Ajani among the cards it considered banning in Modern in
  December 2024 and spared it only because it is played outside Energy too. The draw
  is two bodies for two mana, a Cat type that links with Ocelot's tokens, and a free
  planeswalker when a Cat dies.
- **Why they are better together.** Ocelot's tokens are Cats, so they flip Ajani when
  they die. Ajani's token entering gives Guide of Souls a life trigger, which turns on
  Ocelot. Bombardment lets us kill our own Cats at will. Each card raises the others'
  trigger probabilities.

### Worked comparison for the first two turns (illustrative, not a value claim)

Baseline (Chapin's vanilla table): turn one a 2/1, turn two a 2/2. End of turn two:
2 bodies, 4 power, 3 damage dealt at most (the 2/1 attacks on turn two).

Ocelot on turn one, Ajani on turn two, no removal:

- Turn one: Ocelot. No life gained on the cast turn (unless Guide is out), so no token.
- Turn two: Ocelot attacks; if it connects, lifelink gains 1 life. Cast Ajani: 1/2 plus a
  2/1 Cat token. End step: life was gained, so Ocelot makes a 1/1 Cat.
- End of turn two: 4 bodies (Ocelot 1/1, Ajani 1/2, Cat Warrior 2/1, Cat 1/1),
  5 power. All four are Cats (Ajani is a Cat Warrior), so the death of any of the
  other three now flips Ajani.

Bodies double and power rises by a quarter from the same two cards and the same
mana, and the board is resilient to one-for-one removal. This is the shape the
"rate above curve" measure must capture.

### Proposed measure: rate above curve for turns 1-2 (RAC-12)

Definitions:

- `c` a card of mana value `m` cast on turn `t_c` (1 or 2).
- `H` the horizon in turns after casting (proposal: through our turn 4).
- `V_imm(c)`: immediate value in mana-equivalents (stats through Chapin's table plus
  keyword tiers plus enter tokens).
- `g_t(c)`: value created at turn `t` (tokens, counters, cards, energy converted to
  damage), conditional on the card's trigger condition.
- `q_t(c)`: probability the trigger condition holds at `t`, computed from the deck's
  other cards (for Ocelot, from the deck's life gain sources, see B2).
- `S(t)`: survival against the format's expected cheap removal (`(1 - r)^t`, with `r`
  from the opponent's removal density).
- `F(c)`: flip or conditional upside, `P_flip * V_pw` for Ajani (B4).
- `B(m)`: the same quantity computed for the average one- or two-mana card in the
  format's top aggressive decks, over the same horizon.

Measure:

```
V_H(c)   = V_imm(c) + sum over t=1..H of q_t(c) * g_t(c) * S(t) + F(c)
RAC12(c) = V_H(c) / B(m)
```

Reading: `RAC12 = 1` is an average card for its cost in Legacy, `RAC12 > 1.5` marks a
card the community would call "very strong for one mana". Two refinements:

- **Leave-behind split.** Split `V_H` into what disappears with the card and what
  stays after it is removed (tokens). The stay-behind share measures resilience:
  `LB(c) = (value left after removal) / V_H(c)`. Ocelot and Ajani score high; a plain
  2/1 scores 0.
- **Synergy lift.** Compute `q_t` and `P_flip` twice: inside the real deck and inside
  a neutral deck of vanilla creatures. `lift(c) = RAC12_deck(c) / RAC12_neutral(c)`
  separates raw power (Ocelot's lifelink body alone already beats the baseline) from
  the deck's synergy (Guide of Souls and Bombardment raising `q_t` and `P_flip`).

---

## Part D. Ruby Storm (Legacy 2025-2026)

### Sources read for this deck

- Pedro Braga (translated and revised by Joey), "Modern Deck Tech: Ruby Storm",
  CardsRealm, 2026, https://mtg.cardsrealm.com/en-us/articles/modern-deck-tech-ruby-storm.
  Modern, not Legacy, but the engine cards are the same. Quote: "Each match with it
  is a puzzle that I must solve".
- Ari Lax, "Storming Through The Details", Star City Games, 2013,
  https://articles.starcitygames.com/articles/storming-through-the-details/
  (Legacy TES and ANT, the classic storm accounting). Quote: "Add. Don't subtract."
- Carsten Kotter, "Storm Sequencing", Star City Games, 2014,
  https://articles.starcitygames.com/articles/storm-sequencing/ (bookkeeping as
  tuples of storm count, mana and life; decision trees against responses).
- Decklist aggregators seen through search snippets only (mtgdecks.net and MTGGoldfish
  pages returned errors when read directly). Recent Legacy lists (late 2025 to 2026)
  show four Ral, Monsoon Mage, four Ruby Medallion, three or four Desperate Ritual,
  four Manamorphose, three or four Rite of Flame, Reckless Impulse and Wrenn's Resolve,
  Lotus Petal, some Storm of Memories, Burning Wish with Grapeshot and Empty the
  Warrens, and a land base of Ancient Tomb plus about a dozen Mountains. Treat the
  exact counts as approximate.
- No dedicated Legacy Ruby Storm primer was found on the free web (The Source and
  Reddit threads did not surface in search).

### Summary of the community's view

Cost reducers (Ruby Medallion for red spells, Ral for instants and sorceries) turn
each ritual from roughly mana-neutral into a mana engine and make the impulse-draw
spells cost one mana. The impulse spells (exile the top two cards, play them until the
end of next turn) dig through the deck while adding to the storm count. Grapeshot,
found directly or with Burning Wish, is the main kill; Empty the Warrens is the backup
when the opponent can answer Grapeshot or the chain falls short. Lax's rule for
counting: track mana added, not net balances, except when planning around a
counterspell, where the ritual's cost becomes a real loss.

Rules notes to check against the Engine: cost reducers only remove generic mana, so
Rite of Flame (cost `{R}`) gains nothing from them, while Desperate Ritual (`{1}{R}`),
Seething Song (`{2}{R}`), Manamorphose (`{1}{R/G}`), the impulse spells (`{1}{R}`),
Burning Wish and Grapeshot (`{1}{R}`) all do. Storm of Memories' exact text was not
verified in this research; it is a storm card that recasts cheap instants or sorceries
from the graveyard, so its copies add spells and reuse rituals.

### D1. Net mana per spell under cost reducers

1. **Intuition.** With one reducer, Desperate Ritual nets two mana instead of one, and
   every cheap spell in the chain gets cheaper, so the chain can go much longer. A
   reducer pays for itself after two discounted spells.
2. **Sources.** Braga (CardsRealm): a ritual costing one red and making three nets two
   with a reducer; Lax (SCG): ritual accounting.
3. **Candidate model.** For spell `c` with total cost `cost(c)`, colored part
   `col(c)`, mana produced `prod(c)`, and `k(c)` applicable reducers:
   `paid(c, k) = max(col(c), cost(c) - k)`
   `net(c, k) = prod(c) - paid(c, k)`.
   Examples (`k = 0, 1, 2`): Desperate Ritual 1, 2, 2; Seething Song 2, 3, 4; Rite of
   Flame 1 + (Rites in graveyards) at any `k`; Manamorphose 0, 1, 1 plus a card.
   Reducer value over a chain: `V_red = sum over chain spells c of
   [paid(c, k_before) - paid(c, k_before + 1)] - cost(reducer)`. With `n_d` spells that
   have at least one generic mana left to remove, `V_red ~ n_d - 2` for Medallion.
   Ral adds the same discount to instants and sorceries but has `S_ral(t)` (it is a
   1/3 creature and dies to cheap removal), and may flip into a planeswalker on a won
   coin flip.
4. **Card features.** Generic and colored cost split, mana produced and its colors,
   cost-reduction statics and the spell types they cover, scaling rituals (Rite of
   Flame counts copies in graveyards), card draw riders.

### D2. Exile-to-play access: cards accessed per impulse spell

1. **Intuition.** Reckless Impulse and Wrenn's Resolve turn one card into two cards
   that can be played until the end of next turn, so they extend the chain and can be
   cast on the turn before the combo turn to stock up. Lands found this way are mostly
   wasted beyond the one land drop.
2. **Sources.** Braga (CardsRealm, near-duplicates in the deck); search snippets of the
   same Modern article noted that fewer lands in the library is better for these spells.
3. **Candidate model.** Library of `N` cards with `n_land` lands. An impulse spell
   exiles `x` cards (2 here). Let `l` be the number of land drops still unused in the
   window (this turn plus next, if cast before the combo turn).
   `E[usable](x) = x - E[max(0, lands exiled - l)]`, with lands exiled
   hypergeometric(`N`, `n_land`, `x`).
   Further discount for spells that are uncastable with the mana at hand:
   `E[usable_mana](x) = sum over exiled nonland c of P(paid(c, k) <= M_after)`.
   Card gain per impulse: `A_imp = E[usable] - 1` (the impulse itself is spent).
   Manamorphose and cantrips: `A = 0` (replace themselves) but add one to storm.
   Timing value: an impulse cast on the set-up turn keeps its cards until the end of
   the combo turn, so it moves `E[usable]` cards from the set-up turn to the combo turn
   at a cost of `paid(c, k)` mana on the set-up turn.
4. **Card features.** Exile `x` with "you may play them until end of your next turn",
   draw counts, land count and composition of the library, land drops available.

### D3. Expected storm count from mana and access

1. **Intuition.** A storm turn keeps going while there is both mana and a playable
   card. Rituals feed mana, impulse spells and Manamorphose feed cards, and every spell
   adds one to the count. The kill needs a count near the opponent's life for
   Grapeshot. Lax: bookkeeping is mostly addition; Kotter: track storm, mana and life
   at every step.
2. **Sources.** Lax (SCG); Kotter (SCG); Braga (CardsRealm).
3. **Candidate model.** State `(M, Hd, S)`: floating mana, playable cards (hand plus
   exiled-and-playable), storm count. Casting card `c` moves the state by
   `(net(c, k), A(c) - 1, +1)`. The chain is a random walk that stops when no playable
   card has `paid(c, k) <= M`.
   - Drift form (for a quick estimate): let `mu_M = E[net]` and `mu_H = E[A] - 1` over
     the deck's nonland spells, conditional on the reducers in play. If both drifts are
     at least 0, the chain is "supercritical" and usually runs until the library or the
     finisher is reached. If one drift is negative, Wald's identity gives the expected
     length
     `E[S] ~ min( (M_0 + lands_untapped) / (-mu_M), Hd_0 / (-mu_H) )`, taking only the
     negative terms.
   - Exact form: Monte Carlo over shuffles, with the greedy policy "cast the spell that
     keeps the most future options" (Kotter's decision tree). The Learner can run this
     on the Engine directly.
   - Kill conditions: Grapeshot deals `S + 1` damage when cast as spell number `S + 1`
     (copies equal the spells cast before it), so one Grapeshot needs `S >= L - 1`;
     two Grapeshots in the chain deal `(S_1 + 1) + (S_2 + 1)`. Empty the Warrens makes
     `2 (S + 1)` Goblins, which win next turn if the opponent has no sweeper:
     `P_win(ETW) = P(no sweeper or blocker wall) * P(2 (S + 1) power is lethal over
     their life)`. Burning Wish costs one spell slot and its mana, adds one to storm,
     and converts into whichever finisher fits the state.
   - Go-off decision: go off at turn `t` if `P(E[S] reaches L - 1 | state) >= p*`,
     where `p*` rises with the opponent's clock (wait if they are slow, go now if
     they are fast; this is role assignment, A1, from the combo side).
4. **Card features.** Per spell: `paid(c, k)`, `net(c, k)`, cards accessed `A(c)`, storm
   keyword, tutor-from-sideboard, graveyard recast effects (Storm of Memories), Lotus
   Petal (zero-cost mana), lands and land drops, reducers in play.

### D4. Ruby Medallion and Ral as the engine, not the kill

1. **Intuition.** Players treat the reducers as the deck's real engine: resolving one
   early (and keeping Ral alive) decides whether the combo turn reaches lethal.
   Search snippets of the Modern deck tech add that, in the mirror, countering
   Medallion buys a lot of time.
2. **Sources.** Braga (CardsRealm); mtgdecks Modern guide (search snippet only; the
   page itself was blocked).
3. **Candidate model.** Engine value of a reducer `r` on the combo turn:
   `V_eng(r) = E[S | r in play] - E[S | r not in play]`, computed with D3. A deck-level
   "engine readiness" at turn `t`:
   `ER(t) = P(at least one reducer in play at turn t) * S_red(t)`, with
   `S_red` = 1 for Medallion against decks without artifact removal, and `(1 - r)^t`
   for Ral against creature removal. Mulligan rule candidate: keep if
   `P(reach lethal storm by turn T_opp - 1 | hand) >= p*`.
4. **Card features.** Static cost reducers and their scope (color, card type), artifact
   versus creature (which removal hits it), transform conditions.

### D5. Interaction against storm (for the opponent's side)

1. **Intuition.** Taxing effects (Thalia), "can't cast spells" effects (Voice of
   Victory on the Energy side), counters, and discard hit storm hardest, because every
   extra mana per spell is paid `S` times. This is why Energy's Thalia and Voice of
   Victory matter in this matchup.
2. **Sources.** Kotter (life and mana bookkeeping against responses); Lax (counters
   turn ritual cost into a real loss); CardsRealm Energy guide (Thalia).
3. **Candidate model.** With a tax of `+tx` per noncreature spell, the mana drift in D3
   becomes `mu_M - tx`. The break point is the smallest `tx` for which `mu_M - tx < 0`
   and `E[S] < L - 1`. With Thalia, `tx = 1` against reducers that only offset it;
   Medallion plus Ral can restore the drift.
4. **Card features.** Cost increases and their scope, "can't cast" statics and their
   timing, counter density of the opponent.

---

## Part E. Mapping to effect-graph features (checklist)

| Feature to extract from rules | Used by |
|---|---|
| Power, toughness, keyword tiers (first strike, lifelink, flying, haste) | A3, C |
| Bodies on entry, recurring tokens, token creature types, temporary tokens | A5, A6, B1, B4 |
| Trigger conditions as probabilities (life gained this turn, another Cat died) | B2, B4, C |
| Life gain sources and lifelink | A2, B2 |
| Energy gained and paid; damage scaled by energy | B3, B6 |
| Transform to planeswalker, loyalty and abilities | B4, D4 |
| Sacrifice outlets and their damage | A7, B7 |
| Removal cost, target types, exile vs damage, life given | A5, B6 |
| Static "opponents can't cast spells during your turn", cost increases | B5, D5 |
| Generic vs colored cost split, mana produced, scaling rituals | D1 |
| Cost reducers and their scope (color, type) | D1, D4 |
| Exile-to-play with window length, draw counts | D2 |
| Storm keyword, storm payoffs (damage per copy, tokens per copy) | D3 |
| Tutor from outside the game, graveyard recast | D3 |
| Format baseline per mana value (from meta decks) | A3, C |
| Opponent removal and answer density per card type | A5, A6, all `S(t)` |

## Limits of this research

- About twenty pages were read. Several useful sites (mtgdecks.net, deck pages on
  MTGGoldfish, Aetherhub, TCGplayer, ChannelFireball) refused automated reading or
  returned empty pages. Decklist counts above come from search-result snippets.
- No Legacy-specific Ruby Storm primer, Reddit thread or forum thread on The Source
  was found through free search. The Ruby Storm intuitions rest on a Modern deck tech
  plus classic Legacy storm articles; the card engine is the same, but the Legacy
  speed and interaction differ (Force of Will, Daze, Thalia).
- Community statements on Ajani's power come mostly from the Wizards ban discussion and
  deck guides; no in-depth Ajani article was read.
- The numbers in the worked example in Part C are illustrative and assume no removal
  and a connecting attack. They are not card-value claims; the Learner should compute
  them from the Engine rules and real opponent decks.

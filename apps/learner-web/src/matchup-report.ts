/**
 * Types and formatting helpers for the matchup page (POST /api/v1/analysis/matchup and
 * /analysis/matchup/report). The server computes every number and every sentence; these helpers
 * only format them.
 */

export type Side = 'me' | 'opponent';
export const SIDES: Side[] = ['me', 'opponent'];
export const SIDE_TITLE: Record<Side, string> = { me: 'Me', opponent: 'Opponent' };

export type PlanStep = { phase: 'setup' | 'deploy'; text: string; cards?: string[] };
/** What a line's threat does: `kill` (the first hit is lethal), `clock` (an advantage that kills in n turns),
 * `burn`, `advantage` (cards, no damage) or `lock` (stops the other deck's plan). */
export type ThreatKind = 'kill' | 'clock' | 'burn' | 'advantage' | 'lock';
/** The line alone, unopposed: `curve` is P(it has killed by T) (its online curve shifted by the hits it needs). */
export type PlanLethal = {
  kind: ThreatKind; goal: string; bodies: string[]; perTurn: number; burn: number; cards: number; firstHit: number;
  offset: number | null; curve: number[]; method: string; turn50: number | null; typicalTurn: number | null; text: string;
};
export type Plan = {
  id: string; rank: number; label: string; curve: number[]; firstTurn: number | null; turn50: number | null;
  typicalTurn: number | null; method: string; cards: string[]; steps: PlanStep[];
  mana: { setup: string; deploy: string }; notes: string[];
  kind?: ThreatKind; lethal?: PlanLethal; versus?: PlanVersus;
};
/** How an answer ends for the line: `big` = a losing trade for the line, `small` = a cut it shrugs off,
 * `slow` = only delays it, `none` = it cannot cut it (see `reason`). */
export type VersusOutcome = 'big' | 'small' | 'slow' | 'none';
export type VersusCut = {
  /** `before`: a setup piece cut before the next piece is cast. */
  card: string; target: string; timing: 'response' | 'before' | 'after'; outcome: VersusOutcome; curve: number[]; text: string; reason?: string;
};
/** An answer of theirs that cannot cut this line, and why. */
export type VersusMiss = { card: string; reason: string };
/** All of a side's lines together, over its sampled library orders: `anyFatal` = P(some line has killed by T),
 * `allCut` = P(some line landed by T and every landed line is cut by T). `unread` = the other deck's answers the model
 * does not read yet (sweepers, edicts), blind on every line. */
export type VersusTotals = { horizon: number; anyFatal: number[]; allCut: number[]; samples: number; unread: VersusMiss[] };
export type VersusProtection = { cards: string[]; text: string; curve: number[]; converts: string };
/** The line against the other deck's answers, T1 to `horizon`. `drop` = P(in play by T) (plan.curve cut to the horizon),
 * `fatal` = P(opponent dead by T despite their answers), null for a line with no lethal (a lock or an engine), `cut` = P(cut by T), `bigCut` = the losing-trade part of `cut`. */
export type PlanVersus = {
  horizon: number; drop: number[]; fatal: number[] | null; cut: number[]; bigCut: number[];
  delay: number | null; delayText: string | null; cuts: VersusCut[]; misses?: VersusMiss[]; protections: VersusProtection[];
};
export type Reach = { share: number; points: number; cut: number; of: number };
export type Advantage = { kind: 'clock' | 'cards' | 'mana'; line: string | null; turn: number | null; p: number; text: string };
export type OutLine = { id: string; out: 'clock' | 'answer'; label: string; curve: number[]; method: string };
export type Lock = {
  line: string; label: string; kind: 'lock' | 'engine'; effects?: string[]; assembled: number | null; wins: number;
  outs: number | null; hurt?: number; outLines: OutLine[]; text: string;
};
export type Verdict = {
  /** First turn the opponent is dead half of the time, opposed (blockers, removal, taxes; locks count). */
  speed: number | null; lethalCurve: number[]; consistency: number;
  goldfish: { speed: number | null; curve: number[]; method: string };
  deploy: { speed: number | null; curve: number[] };
  bestLine: { id: string; label: string; kind?: ThreatKind; p: number; turn50: number | null; text: string } | null;
  advantages: Advantage[];
  /** The other side's locks and engines against this side (`wins`: share of games they win that way). */
  locks: Lock[];
  interaction: Reach; vulnerability: Reach;
};
export type CardTone = 'good' | 'neutral' | 'bad';
/** One way a card removes the opponent's win chance; `value` is already in the card's `cutValue`. */
export type InteractionKind = 'removal' | 'denial' | 'tax' | 'counter' | 'lock';
/** `dropEarly`: points of their P(plan online by T) it removes, per `earlyTurns` (null: it only slows their damage). */
export type Interaction = { kind: InteractionKind; value: number; dropEarly: number[] | null; text: string };
/** The card's average exchange in this matchup: cards and mana up (+) or down (−) vs the pieces it removes. */
export type Exchange = { cards: number; mana: number; against: string };
/** `dropEarly`: points of P(the deck's plan is online by T) lost without its copies, one per `earlyTurns` (T2, T3, T4);
 * `turnShift`: how many turns later the lethal turn comes on average without them; `cutValue`: the opponent's
 * win chance it removes; `cutEarly`: points of their plan by each early turn it answers in time. */
export type CardValue = {
  card: string; copies: number; dropEarly: number[]; turnShift: number; cutValue: number; cutEarly?: number[];
  lines: string[]; cuts: string[]; cutBy: string[]; tone: CardTone; reason: string;
  interactions?: Interaction[]; exchange?: Exchange | null;
};
export type Slot = { cards: string[]; dropEarly: number[]; lines: string[] };
export type Cut = {
  side: Side; card: string; line: string; lineLabel: string; pieces: string[]; target: string; effect: string;
  weight: number; text: string; castTurn: number | null; lineTurn: number | null; inTime: boolean;
};
export type MatchupReport = {
  decks: Record<Side, { id: string; name: string }>;
  onThePlay: boolean;
  /** The lethal horizon (turn 10); `earlyTurns` the turns card values read (2, 3, 4); `deployHorizon` the line search's. */
  horizon: number;
  earlyTurns: number[];
  deployHorizon: number;
  verdict: Record<Side, Verdict>;
  plans: Record<Side, Plan[]>;
  cards: Record<Side, CardValue[]>;
  slots: Record<Side, Slot[]>;
  cuts: Cut[];
  /** One side's lines together against the other deck's answers (see VersusTotals). */
  versus?: Partial<Record<Side, VersusTotals>>;
  cached?: boolean;
};

export type DetailGroup = { side: Side; resource: string; from: string[]; to: string[]; relations: string[] };
export type GraphNode = { id: string; label: string; kind: 'card' | 'resource'; side: Side };
export type EdgeKind = 'produces' | 'consumes' | 'reads' | 'targets' | 'cuts';
export type GraphEdge = { source: string; target: string; kind: EdgeKind };
export type MatchupView = { graph: { nodes: GraphNode[]; edges: GraphEdge[] }; details: DetailGroup[]; images: Record<string, string> };
export type Coverage = { cards: number; mapped: number; unmapped: number; noRules: string[] };
/** The graph stage: both decks compiled, the effect graph folded for the page. */
export type MatchupGraph = {
  decks: Array<{ id: string; name: string; side: Side }>;
  view: MatchupView;
  analysis: { coverage: { bySide: Partial<Record<Side, Coverage>> } };
};

/** 0.0034 -> "0.3%", 0.68 -> "68%". */
export function percent(p: number): string {
  const value = p * 100;
  return `${value > 0 && value < 10 ? value.toFixed(1) : Math.round(value)}%`;
}

/** A drop in probability: 0.163 -> "−16 pts"; drops under half a point read as "—". */
export function dropText(p: number): string {
  if (p < 0.005) return '—';
  const points = Math.round(p * 100);
  return `−${points} pt${points === 1 ? '' : 's'}`;
}

export const INTERACTION_LABEL: Record<InteractionKind, string> = {
  removal: 'removal', denial: 'land denial', tax: 'attack tax', counter: 'counter', lock: 'lock',
};

export const KIND_LABEL: Record<ThreatKind, string> = {
  kill: 'kill', clock: 'clock', burn: 'burn', advantage: 'advantage', lock: 'lock',
};

/** The parts of a card's cut value worth naming: "land denial −10 pts", largest first. */
export function interactionTags(row: CardValue): string[] {
  return (row.interactions ?? [])
    .filter(i => i.value >= 0.005)
    .sort((a, b) => b.value - a.value)
    .map(i => `${INTERACTION_LABEL[i.kind]} ${dropText(i.value)}`);
}

/** "their T4 plan −12 pts": the most of the opponent's early plan a card answers in time, or null. */
export function earlyCutTag(row: CardValue, earlyTurns: number[]): string | null {
  const early = row.cutEarly ?? [];
  if (early.length === 0) return null;
  let best = 0;
  early.forEach((v, i) => { if (v > early[best]) best = i; });
  return early[best] >= 0.005 ? `their T${earlyTurns[best]} plan ${dropText(early[best])}` : null;
}

/** "+1 card, −2 mana": a signed exchange, one decimal at most. */
export function exchangeText(exchange: Exchange | null | undefined): string {
  if (!exchange) return '';
  const signed = (v: number, unit: string) => {
    const r = Math.round(v * 10) / 10;
    const sign = r > 0 ? '+' : r < 0 ? '−' : '±';
    return `${sign}${Math.abs(r)} ${unit}${unit === 'card' && Math.abs(r) !== 1 ? 's' : ''}`;
  };
  return `${signed(exchange.cards, 'card')}, ${signed(exchange.mana, 'mana')}`;
}

export function turnText(turn: number | null | undefined, horizon = 6): string {
  return turn == null ? `not by T${horizon}` : `T${turn}`;
}

/** "62% of their win chance" with the line count as secondary text. */
export function reachText(reach: Reach): { main: string; detail: string } {
  return { main: percent(reach.share), detail: `${reach.cut} / ${reach.of} line${reach.of === 1 ? '' : 's'}` };
}

/** Who is ahead on a verdict row: the lower turn or the higher value wins; a missing value loses. */
export function leader(me: number | null, opponent: number | null, lowerWins = false): Side | null {
  if (me == null && opponent == null) return null;
  if (me == null) return 'opponent';
  if (opponent == null) return 'me';
  if (me === opponent) return null;
  return (lowerWins ? me < opponent : me > opponent) ? 'me' : 'opponent';
}

/** The opponent's cuts on one of a side's lines, the most reliable first. */
export function cutsOn(report: MatchupReport, side: Side, line: string): Cut[] {
  const byCard = new Map<string, Cut>();
  for (const cut of report.cuts) {
    if (cut.side === side || cut.line !== line) continue;
    const seen = byCard.get(cut.card);
    if (!seen || cut.weight > seen.weight) byCard.set(cut.card, cut);
  }
  return [...byCard.values()].sort((a, b) => b.weight - a.weight || a.card.localeCompare(b.card));
}

/** A line label split into card names and separators, so each name can show its card. */
export function labelParts(label: string): Array<{ text: string; card: boolean }> {
  return label.split(/( → | \/ )/).filter(Boolean).map(text => ({ text, card: !/^( → | \/ )$/.test(text) }));
}

export const EDGE_LABEL: Record<EdgeKind, string> = {
  produces: 'produces', consumes: 'consumes', reads: 'reads', targets: 'targets', cuts: 'cuts',
};

/** "Ral, Monsoon Mage // Ral, Leyline Prodigy" -> "Ral, Monsoon Mage": the front face, for tight places. */
export function shortName(name: string): string {
  return name.split(' // ')[0];
}

/** "a", "a and b", "a, b and c". */
export function listText(items: string[]): string {
  if (items.length <= 1) return items.join('');
  return `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`;
}

/** One answering card, all its cuts together: what it does, to which lines, in time or not, and how much it matters. */
export type Answer = {
  card: string;
  side: Side;
  /** "counters" -> the cards it counters, in order of first appearance. */
  actions: Array<{ verb: string; targets: string[] }>;
  lines: Array<{ id: string; label: string; inTime: boolean; castTurn: number | null; lineTurn: number | null }>;
  /** How many lines the other deck has. */
  of: number;
  timing: 'in time' | 'too late' | 'sometimes late';
  /** The most of the other deck's early plan it answers in time (`cutEarly`), and by which turn. */
  impact: number;
  impactTurn: number | null;
  /** The best chance it works (1 unless it needs the other player's help). */
  weight: number;
};

/** The answers of `side` to the other deck's lines: one entry per card, the most damaging first. */
export function answersBy(report: MatchupReport, side: Side): Answer[] {
  const other: Side = side === 'me' ? 'opponent' : 'me';
  const values = new Map(report.cards[side].map(c => [c.card, c]));
  const byCard = new Map<string, Cut[]>();
  for (const cut of report.cuts) {
    if (cut.side !== side) continue;
    byCard.set(cut.card, [...(byCard.get(cut.card) ?? []), cut]);
  }
  const answers = [...byCard.entries()].map(([card, cuts]): Answer => {
    const actions: Answer['actions'] = [];
    for (const cut of cuts) {
      const verb = cut.text.split(' ')[0] || cut.effect;
      const target = shortName(cut.target);
      const action = actions.find(a => a.verb === verb);
      if (!action) actions.push({ verb, targets: [target] });
      else if (!action.targets.includes(target)) action.targets.push(target);
    }
    const lines = new Map<string, Answer['lines'][number]>();
    for (const cut of cuts) {
      const seen = lines.get(cut.line);
      if (!seen || (cut.inTime && !seen.inTime)) {
        lines.set(cut.line, { id: cut.line, label: cut.lineLabel, inTime: cut.inTime, castTurn: cut.castTurn, lineTurn: cut.lineTurn });
      }
    }
    const list = [...lines.values()];
    const inTime = list.filter(l => l.inTime).length;
    const early = values.get(card)?.cutEarly ?? [];
    let best = -1;
    early.forEach((v, i) => { if (best < 0 || v > early[best]) best = i; });
    return {
      card, side, actions, lines: list, of: report.plans[other].length,
      timing: inTime === list.length ? 'in time' : inTime === 0 ? 'too late' : 'sometimes late',
      impact: best < 0 ? 0 : early[best],
      impactTurn: best < 0 ? null : report.earlyTurns[best] ?? null,
      weight: Math.max(...cuts.map(c => c.weight)),
    };
  });
  return answers.sort((a, b) => b.impact - a.impact || b.lines.length - a.lines.length || a.card.localeCompare(b.card));
}

/** "Takes 17 points off your chance to be ready by T4." — the answer's weight in words. */
export function answerImpactText(answer: Answer): string {
  const whose = answer.side === 'me' ? 'their' : 'your';
  if (answer.impact < 0.005 || answer.impactTurn == null) return `Barely slows ${whose} early plan.`;
  const points = Math.round(answer.impact * 100);
  return `Takes ${points} point${points === 1 ? '' : 's'} off ${whose} chance to be ready by T${answer.impactTurn}.`;
}

/** "In time: castable T1, the line comes T2." */
export function answerTimingText(answer: Answer, horizon: number): string {
  const first = answer.lines.find(l => (answer.timing === 'too late' ? !l.inTime : l.inTime)) ?? answer.lines[0];
  if (!first) return '';
  const when = `castable ${turnText(first.castTurn, horizon)}, the line comes ${turnText(first.lineTurn, horizon)}`;
  if (answer.timing === 'in time') return `In time: ${when}.`;
  if (answer.timing === 'too late') return `Too late: ${when}.`;
  const inTime = answer.lines.filter(l => l.inTime).length;
  return `In time against ${inTime} of these ${answer.lines.length} lines.`;
}

/** A resource in plain words: its name, what the cards that add to it do, and what the cards that use it do
 * (plural verb, singular verb). Keyed by the server's resource label. */
type Phrase = { noun: string; make: [string, string]; use: [string, string] };
const RESOURCE_PHRASE: Record<string, Phrase> = {
  'Hand': { noun: 'Cards in hand', make: ['put cards in hand', 'puts cards in hand'], use: ['need cards in hand', 'needs cards in hand'] },
  'Library': { noun: 'The top of the library', make: ['set up the top of the library', 'sets up the top of the library'], use: ['dig into the library', 'digs into the library'] },
  'Graveyard': { noun: 'The graveyard', make: ['fill the graveyard', 'fills the graveyard'], use: ['use the graveyard', 'uses the graveyard'] },
  'Exile': { noun: 'Exiled cards', make: ['exile cards', 'exiles cards'], use: ['play or use exiled cards', 'plays or uses exiled cards'] },
  'Lands in play': { noun: 'Lands in play', make: ['put lands into play', 'puts lands into play'], use: ['count or use your lands', 'counts or uses your lands'] },
  'Creatures (clock)': { noun: 'Creatures', make: ['make creatures', 'makes creatures'], use: ['use your creatures', 'uses your creatures'] },
  'Permanents': { noun: 'Permanents', make: ['put permanents into play', 'puts permanents into play'], use: ['use your permanents', 'uses your permanents'] },
  'Artifacts': { noun: 'Artifacts', make: ['make artifacts', 'makes artifacts'], use: ['use your artifacts', 'uses your artifacts'] },
  'Mana': { noun: 'Mana', make: ['make extra mana', 'makes extra mana'], use: ['spend it', 'spends it'] },
  'Life': { noun: 'Life', make: ['gain life', 'gains life'], use: ['pay life', 'pays life'] },
  'Counters': { noun: 'Counters', make: ['put counters', 'puts counters'], use: ['use those counters', 'uses those counters'] },
  'Spells on the stack': { noun: 'Spells cast this turn', make: ['add to the spell count', 'adds to the spell count'], use: ['count the spells cast this turn', 'counts the spells cast this turn'] },
  'Extra land drops': { noun: 'Extra land drops', make: ['give extra land drops', 'gives extra land drops'], use: ['use them', 'uses them'] },
  'Extra turns': { noun: 'Extra turns', make: ['give extra turns', 'gives extra turns'], use: ['use them', 'uses them'] },
  'Wins the game': { noun: 'Winning the game', make: ['win on the spot', 'wins on the spot'], use: ['need it', 'needs it'] },
  'Cards outside the game': { noun: 'Cards outside the game', make: ['set aside cards', 'sets aside cards'], use: ['fetch cards from outside the game', 'fetches cards from outside the game'] },
};

/** How a synergy reads: a title, then "<users> <use verb>" and "<feeders> <make verb>", with verbs agreeing with the list. */
export function synergyPhrase(group: DetailGroup): { title: string; use: string; make: string } {
  const phrase = RESOURCE_PHRASE[group.resource]
    ?? { noun: group.resource, make: [`add to ${group.resource.toLowerCase()}`, `adds to ${group.resource.toLowerCase()}`], use: ['use it', 'uses it'] } satisfies Phrase;
  return {
    title: phrase.noun,
    use: phrase.use[group.to.length === 1 ? 1 : 0],
    make: phrase.make[group.from.length === 1 ? 1 : 0],
  };
}

/** A synergy's weight: cards that add to it times cards that use it. One-to-one links are "small". */
export function synergySize(group: DetailGroup): number {
  return group.from.length * group.to.length;
}

// ---- Lines against their answers (plan.versus) ----

export const OUTCOME_LABEL: Record<VersusOutcome, string> = { big: 'big cut', small: 'small cut', slow: 'slows', none: 'no cut' };
const OUTCOME_WEIGHT: Record<VersusOutcome, number> = { big: 1, small: 0.5, slow: 0.25, none: 0 };
const CONVERTED: Record<string, string> = { big: 'big cut', small: 'small cut', slow: 'slowed', none: 'no cut' };
/** "big>none" -> "big cut → no cut": what a protection turns an answer's outcome into. */
export function convertText(converts: string): string {
  const [from, to] = converts.split('>');
  return `${CONVERTED[from] ?? from} → ${CONVERTED[to] ?? to}`;
}

/** P by turn `turn` (1-based); past the end of the curve, its last value. */
export function at(curve: number[], turn: number): number {
  return curve[Math.min(turn, curve.length) - 1] ?? 0;
}

/** "T1 earliest · T3 typical": the first turn with any chance, and the first turn with half the chance at the horizon
 * (the same rule as plan.typicalTurn). */
export function spanText(curve: number[], horizon: number): string {
  const first = curve.findIndex(p => p >= 0.0005);
  if (first < 0) return `not by T${horizon}`;
  const half = at(curve, horizon) / 2;
  const typical = curve.findIndex(p => p >= half);
  return `T${first + 1} earliest · T${Math.max(first, typical) + 1} typical`;
}

export function delayText(delay: number | null): string {
  if (delay == null) return "doesn't kill alone";
  if (delay === 0) return 'same turn';
  return `+${delay} turn${delay === 1 ? '' : 's'}`;
}

/** Fatal minus cut at the horizon, in probability (0.12 = 12 points); in play minus cut for a line with no lethal. */
export function versusMargin(v: PlanVersus): number {
  return at(v.fatal ?? v.drop, v.horizon) - at(v.cut, v.horizon);
}

export function marginText(margin: number): string {
  const points = Math.round(margin * 100);
  return points === 0 ? '±0 pts' : `${points > 0 ? '+' : '−'}${Math.abs(points)} pt${Math.abs(points) === 1 ? '' : 's'}`;
}

function cutScore(cut: VersusCut, turn: number): number {
  return OUTCOME_WEIGHT[cut.outcome] * at(cut.curve, turn);
}

/** Real cuts first, likeliest at `turn` first (outcome breaks ties); the answers that cannot cut last. */
export function rankCuts(cuts: VersusCut[], turn: number): VersusCut[] {
  const real = cuts.filter(c => c.outcome !== 'none')
    .sort((a, b) => at(b.curve, turn) - at(a.curve, turn) || OUTCOME_WEIGHT[b.outcome] - OUTCOME_WEIGHT[a.outcome] || a.card.localeCompare(b.card));
  return [...real, ...cuts.filter(c => c.outcome === 'none')];
}

/** The answer that hurts the line most by the horizon: chance × how bad the outcome is. */
export function worstCut(v: PlanVersus): VersusCut | null {
  let worst: VersusCut | null = null;
  for (const cut of v.cuts) {
    if (cut.outcome === 'none') continue;
    if (!worst || cutScore(cut, v.horizon) > cutScore(worst, v.horizon)) worst = cut;
  }
  return worst;
}

/** True when the report carries the lines-against-answers data (plan.versus) for some line. */
export function hasVersus(report: MatchupReport): boolean {
  return SIDES.some(side => report.plans[side].some(plan => plan.versus));
}

export type VersusLine = { plan: Plan; versus: PlanVersus; margin: number };

/** The lines that carry `versus`: the lines that kill first, best margin first; then the ones with no kill of their own. */
export function versusLines(plans: Plan[]): VersusLine[] {
  return plans.flatMap(plan => plan.versus ? [{ plan, versus: plan.versus, margin: versusMargin(plan.versus) }] : [])
    .sort((a, b) => Number(!a.versus.fatal) - Number(!b.versus.fatal) || b.margin - a.margin || a.plan.rank - b.plan.rank);
}

export type VersusSummary = {
  horizon: number;
  /** P(some line fatal by the horizon); null when no line kills. */
  anyFatal: number | null;
  /** P(every line that landed is cut by the horizon). */
  allCut: number;
  /** False when the report has no VersusTotals: then anyFatal is a lower bound (the best line alone) and allCut an upper bound. */
  exact: boolean;
  best: { card: string; lines: number; of: number; p: number } | null;
};

export function versusSummary(lines: VersusLine[], totals?: VersusTotals): VersusSummary | null {
  if (lines.length === 0) return null;
  const horizon = totals?.horizon ?? Math.max(...lines.map(l => l.versus.horizon));
  const byCard = new Map<string, { lines: Set<string>; p: number }>();
  for (const { plan, versus } of lines) {
    for (const cut of versus.cuts) {
      if (cut.outcome === 'none') continue;
      const entry = byCard.get(cut.card) ?? { lines: new Set<string>(), p: 0 };
      entry.lines.add(plan.id);
      entry.p = Math.max(entry.p, at(cut.curve, versus.horizon));
      byCard.set(cut.card, entry);
    }
  }
  const best = [...byCard.entries()]
    .sort(([a, x], [b, y]) => y.lines.size - x.lines.size || y.p - x.p || a.localeCompare(b))[0];
  return {
    horizon,
    anyFatal: !lines.some(l => l.versus.fatal) ? null
      : totals ? at(totals.anyFatal, horizon) : Math.max(...lines.flatMap(l => l.versus.fatal ? [at(l.versus.fatal, l.versus.horizon)] : [])),
    allCut: totals ? at(totals.allCut, horizon) : Math.min(...lines.map(l => at(l.versus.cut, l.versus.horizon))),
    exact: Boolean(totals),
    best: best ? { card: best[0], lines: best[1].lines.size, of: lines.length, p: best[1].p } : null,
  };
}

/** A miss read as a cut that cannot cut, so lists and the grid show it greyed with its reason. */
export function missAsCut(miss: VersusMiss): VersusCut {
  return { card: miss.card, target: '', timing: 'after', outcome: 'none', curve: [], text: miss.reason, reason: miss.reason };
}

export type GridRow = { card: string; cells: Array<VersusCut | null>; unread?: string };

/** One row per answer card, one cell per line: the worst outcome that card has on that line (a miss reads `none`), or null.
 * The cards the model does not read yet come last, one row each, blind on every line. */
export function answerGrid(lines: VersusLine[], unread: VersusMiss[] = []): GridRow[] {
  const cards = [...new Set(lines.flatMap(l => [...l.versus.cuts, ...(l.versus.misses ?? [])].map(c => c.card)))];
  const rows = cards.map(card => ({
    card,
    cells: lines.map(({ versus }) => {
      const mine = versus.cuts.filter(c => c.card === card);
      if (mine.length === 0) {
        const miss = versus.misses?.find(m => m.card === card);
        return miss ? missAsCut(miss) : null;
      }
      const real = mine.filter(c => c.outcome !== 'none');
      if (real.length === 0) return mine[0];
      return real.reduce((a, b) => cutScore(b, versus.horizon) > cutScore(a, versus.horizon) ? b : a);
    }),
  }));
  const hits = (row: GridRow) => row.cells.filter(c => c && c.outcome !== 'none').length;
  const top = (row: GridRow) => Math.max(0, ...row.cells.map((c, i) => c ? cutScore(c, lines[i].versus.horizon) : 0));
  const sorted: GridRow[] = rows.sort((a, b) => hits(b) - hits(a) || top(b) - top(a) || a.card.localeCompare(b.card));
  const seen = new Set(cards);
  return [...sorted, ...unread.filter(u => !seen.has(u.card)).map(u => ({ card: u.card, cells: lines.map(() => null), unread: u.reason }))];
}

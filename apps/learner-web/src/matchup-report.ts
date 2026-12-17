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
  kind?: ThreatKind; lethal?: PlanLethal;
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

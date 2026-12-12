/**
 * Types and formatting helpers for the matchup page (POST /api/v1/analysis/matchup and
 * /analysis/matchup/report). The server computes every number and every sentence; these helpers
 * only format them.
 */

export type Side = 'me' | 'opponent';
export const SIDES: Side[] = ['me', 'opponent'];
export const SIDE_TITLE: Record<Side, string> = { me: 'Me', opponent: 'Opponent' };

export type PlanStep = { phase: 'setup' | 'deploy'; text: string; cards?: string[] };
export type Plan = {
  id: string; rank: number; label: string; curve: number[]; firstTurn: number | null; turn50: number | null;
  typicalTurn: number | null; method: string; cards: string[]; steps: PlanStep[];
  mana: { setup: string; deploy: string }; notes: string[];
};
export type Reach = { share: number; points: number; cut: number; of: number };
export type Verdict = {
  speed: number | null; anyCurve: number[]; consistency: number;
  bestLine: { id: string; label: string; p6: number; turn50: number | null } | null;
  interaction: Reach; vulnerability: Reach;
};
export type CardTone = 'good' | 'neutral' | 'bad';
/** One way a card removes the opponent's win chance; `value` is already in the card's `cutValue`. */
export type InteractionKind = 'removal' | 'denial' | 'tax' | 'counter';
export type Interaction = { kind: InteractionKind; value: number; drop4: number | null; drop6: number | null; text: string };
/** The card's average exchange in this matchup: cards and mana up (+) or down (−) vs the pieces it removes. */
export type Exchange = { cards: number; mana: number; against: string };
export type CardValue = {
  card: string; copies: number; drop4: number; drop6: number; cutValue: number;
  lines: string[]; cuts: string[]; cutBy: string[]; tone: CardTone; reason: string;
  interactions?: Interaction[]; exchange?: Exchange | null;
};
export type Slot = { cards: string[]; drop4: number; drop6: number; lines: string[] };
export type Cut = {
  side: Side; card: string; line: string; lineLabel: string; pieces: string[]; target: string; effect: string;
  weight: number; text: string; castTurn: number | null; lineTurn: number | null; inTime: boolean;
};
export type MatchupReport = {
  decks: Record<Side, { id: string; name: string }>;
  onThePlay: boolean;
  horizon: number;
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
  removal: 'removal', denial: 'land denial', tax: 'attack tax', counter: 'counter',
};

/** The parts of a card's cut value worth naming: "land denial −10 pts", largest first. */
export function interactionTags(row: CardValue): string[] {
  return (row.interactions ?? [])
    .filter(i => i.value >= 0.005)
    .sort((a, b) => b.value - a.value)
    .map(i => `${INTERACTION_LABEL[i.kind]} ${dropText(i.value)}`);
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

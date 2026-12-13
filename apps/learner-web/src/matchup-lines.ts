/**
 * Types and pure helpers for one deck's line analysis (POST /api/v1/analysis/lines and
 * /analysis/hand), shown in the Hands tab. The backend computes every number; these only format them.
 */

export type Verdict = 'keep' | 'mulligan';
export type KeepProfile = { line: string; cards: string[]; lands: number; curve: number[]; turn: number | null; text: string };
export type MulliganProfile = { label: string; hand: string[]; curve: number[]; method: string; verdict: Verdict; text: string };
export type Baseline = { random7: number[]; mulligan6: number[]; method: string; samples: number };
export type ExplosiveMetric = { id: string; label: string; p: number; kind?: 'kill' | 'clock' | 'advantage'; lethalTurn?: number };
export type Explosive = {
  method: string; samples: number; metrics: ExplosiveMetric[];
  lands: number[][]; names: number[][]; comboCurve: number[] | null; namesPayoffCurve: number[] | null;
  cards: Record<string, string[]>; note: string;
};
export type DigLaw = { card: string; kind: string; law: number[]; mean: number; atLeast: Record<string, number>; method: string };
export type LineAnalysis = {
  params: { horizon: number; threshold: number; onThePlay: boolean; lethalHorizon?: number };
  profiles: { keep: KeepProfile[]; mulligan: MulliganProfile[]; baseline: Baseline | null };
  seconds: number;
  approximations: string[];
  explosive: Explosive | null;
  digs: DigLaw[];
};
export type LineReport = { deck: { id: string; name: string }; onThePlay: LineAnalysis; onTheDraw: LineAnalysis };
export type HandReport = {
  deck: { id: string; name: string };
  hand: string[]; curve: number[]; method: string; verdict: Verdict; text: string;
  lines: Array<{ id: string; label: string; curve: number[] }>;
  best: { id: string; label: string; curve: number[] } | null;
  baseline: Baseline | null;
};

/**
 * A hand typed by the user: one card per line or comma-separated, with an
 * optional count ("2 Swamp", "Swamp x2").
 */
export function parseHand(text: string): string[] {
  const cards: string[] = [];
  for (const raw of text.split(/[\n,;]+/)) {
    const entry = raw.trim();
    if (!entry) continue;
    const before = entry.match(/^(\d+)\s*x?\s+(.+)$/i);
    const after = entry.match(/^(.+?)\s+x\s*(\d+)$/i) ?? entry.match(/^(.+?)\s*×\s*(\d+)$/);
    const [name, count] = before ? [before[2], Number(before[1])] : after ? [after[1], Number(after[2])] : [entry, 1];
    for (let i = 0; i < count; i += 1) cards.push(name.trim());
  }
  return cards;
}

/** "P(≥k)" cells of a law: k = 1.. while the tail is at least 0.05%. */
export function atLeastRows(law: number[]): Array<{ k: number; p: number }> {
  const rows: Array<{ k: number; p: number }> = [];
  for (let k = 1; k < law.length; k += 1) {
    const p = law.slice(k).reduce((a, b) => a + b, 0);
    if (p < 0.0005) break;
    rows.push({ k, p });
  }
  return rows;
}

/** Mean of a law given as P(0), P(1), ... */
export function lawMean(law: number[]): number {
  return law.reduce((sum, p, k) => sum + p * k, 0);
}

export const ROLE_TITLE: Record<string, string> = {
  drops: 'Extra land drops', bloom: 'Extra land drops this turn', dump: 'Lands from hand at end of turn',
  reveal: 'Reveal until', take: 'Look at N, take the lands', draw: 'Draw', gate: 'Threat held back by its counters',
  copyEnabler: 'Copy without entering', copier: 'Enters as a copy', namesPayoff: 'Land-names condition',
  rebuy: 'Puts a spell back on top of the library',
};

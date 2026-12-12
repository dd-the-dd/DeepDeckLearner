/**
 * Types and pure helpers for the line analysis (POST /api/v1/analysis/lines and
 * /analysis/hand). The backend computes every number; these only format them.
 */

export type LineAlternative = { card: string; copies: number; cost: string };
export type LinePiece = { role: string; label: string; phase: 'setup' | 'deploy'; land: boolean; copies: number; alternatives: LineAlternative[] };
export type LineStep = { phase: 'setup' | 'deploy'; text: string; committed: { cards: number; mana: number } };
export type Line = {
  id: string; label: string; goal: string[]; family: string; impact: number;
  steps: LineStep[]; pieces: LinePiece[]; mana: { setup: string; deploy: string; text: string };
  curve: number[]; earliestTurn: number | null; score: number; method: 'exact' | 'monteCarlo';
  notes: string[]; reason?: string;
};
export type KeepProfile = { line: string; cards: string[]; lands: number; curve: number[]; turn: number | null; text: string };
export type MulliganProfile = { label: string; hand: string[]; curve: number[]; method: string; verdict: Verdict; text: string };
export type Baseline = { random7: number[]; mulligan6: number[]; method: string; samples: number };
export type Verdict = 'garder' | 'mulligan';
export type ExplosiveMetric = { id: string; label: string; p: number };
export type Explosive = {
  method: string; samples: number; metrics: ExplosiveMetric[];
  lands: number[][]; names: number[][]; comboCurve: number[] | null; namesPayoffCurve: number[] | null;
  cards: Record<string, string[]>; note: string;
};
export type DigLaw = { card: string; kind: string; law: number[]; mean: number; atLeast: Record<string, number>; method: string };
export type LineAnalysis = {
  params: { horizon: number; threshold: number; onThePlay: boolean };
  lines: Line[];
  pruned: Line[];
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

/** 0.0034 -> "0,3 %", 0.68 -> "68 %". */
export function percentText(p: number): string {
  const value = p * 100;
  const text = value < 10 ? value.toFixed(1) : Math.round(value).toString();
  return `${text.replace('.', ',')} %`;
}

/** One bar per turn, width in percent of the track. */
export function turnBars(curve: number[]): Array<{ turn: number; width: number; label: string }> {
  return curve.map((p, i) => ({ turn: i + 1, width: Math.max(0, Math.min(100, p * 100)), label: percentText(p) }));
}

export const METHOD_LABEL: Record<string, string> = { exact: 'exact', monteCarlo: 'Monte Carlo' };
export const PHASE_LABEL: Record<string, string> = { setup: 'préparation', deploy: 'déploiement' };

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

/** "Préparation" / "Déploiement" groups of a line's pieces, as a sentence of alternatives. */
export function pieceText(piece: LinePiece): string {
  const copies = piece.alternatives.map(a => `${a.card} ×${a.copies}`).join(' ou ');
  return `${copies} (${piece.copies} exemplaire${piece.copies > 1 ? 's' : ''})`;
}

/** "P(≥k)" cells of a law: k = 1.. while the tail is at least 0,05 %. */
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
  drops: 'Terrains supplémentaires', bloom: 'Terrains supplémentaires ce tour', dump: 'Terrains depuis la main en fin de tour',
  reveal: 'Révéler jusqu’à', take: 'Regarder N, prendre les terrains', draw: 'Pioche', gate: 'Menace bloquée par ses marqueurs',
  copyEnabler: 'Copie sans arriver', copier: 'Arrive en copie', namesPayoff: 'Condition de noms de terrains',
};

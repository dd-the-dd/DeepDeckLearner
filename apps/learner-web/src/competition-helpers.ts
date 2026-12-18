import type { CompetitionMatch, DeckSummary, ProgrammaticAgent } from './api';
import { agentChoices } from './agent-choices';
import type { PlaybookChoice } from './playbook-variant';

/** One AI entry option: a pilot, or one of its Playbook variants, optionally with a fixed deck. */
export type EntrantOption = { agent: ProgrammaticAgent; playbook: PlaybookChoice; deck?: DeckSummary };

/** Every pilot and, where the format offers them, its Playbook, Playbook v2 and v3.1 variants: the
 * AgentPicker's own list (`agentChoices`), so "Add all agents" adds what the picker shows. */
export function agentOptions(agents: ProgrammaticAgent[]): EntrantOption[] {
  return agentChoices(agents).map(({agent, playbook}) => ({agent, playbook}));
}

/** A small seeded generator (mulberry32), so "Add N random decks" repeats with a fixed seed. */
export function seededRandom(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6D2B79F5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** N distinct options drawn without replacement (all of them when fewer remain). */
export function drawDistinct<T>(options: T[], count: number, random: () => number): T[] {
  const pool = [...options];
  for (let i = pool.length - 1; i > 0; i--) {
    const j = Math.floor(random() * (i + 1));
    [pool[i], pool[j]] = [pool[j], pool[i]];
  }
  return pool.slice(0, Math.max(0, count));
}

export type BracketNode = {key: string; column: number; index: number; match: CompetitionMatch | null; children: BracketNode[]; parent?: BracketNode; start: number; end: number;
  /** The seat of the parent match this node's winner takes, when known. */
  slot?: number};

/** Lays a fixed bracket stage out as a tree on a grid: each first-round match takes one row, and
 * every later match spans the rows of the matches that feed it, so it sits midway between them.
 * Feeders come from the match sources (fixed brackets), the reset link of a grand final, or the
 * previous-round matches whose winners it hosts. Each feeder records the seat it fills (`slot`).
 * A first-appearance bye takes no row; when it sits beside one real feeder, a spacer row takes its
 * side, so the match it feeds can line its fed seat up with that feeder.
 * Playoff rounds not generated yet appear as placeholders when `extend` is set. */
export function bracketLayout(matches: CompetitionMatch[], {tableSize = 2, extend = false}: {tableSize?: number; extend?: boolean} = {}) {
  const rounds = [...new Set(matches.map(m => m.round))].sort((a, b) => a - b);
  const columns: BracketNode[][] = rounds.map((round, column) => matches.filter(m => m.round === round)
    .map((match, index) => ({key: match.id, column, index, match, children: [], start: 0, end: 0})));
  for (let column = 1; column < columns.length; column++) {
    for (const node of columns[column]) {
      const m = node.match!;
      const sources = m.sources ?? [];
      const refs = sources.flatMap(source => source && typeof source === 'object' ? [source] : []);
      for (const prior of columns[column - 1]) {
        if (prior.parent) continue;
        const seat = sources.findIndex(source => !!source && typeof source === 'object' && source.match === prior.key && source.outcome === 'winner');
        const hosted = !refs.length && !!prior.match?.winner && m.players.includes(prior.match.winner);
        if (seat >= 0 || m.resetAfter === prior.key || hosted) {
          prior.parent = node; node.children.push(prior);
          prior.slot = seat >= 0 ? seat : hosted ? m.players.indexOf(prior.match!.winner!) : undefined;
        }
      }
    }
  }
  const rest = (size: number) => tableSize === 2 ? Math.ceil(size / 2) : Math.max(1, Math.floor(size / tableSize));
  while (extend && columns.length && columns[columns.length - 1].length > 1) {
    const last = columns[columns.length - 1];
    const column = columns.length;
    const next: BracketNode[] = Array.from({length: rest(last.length)}, (_, index) => ({key: `upcoming-${column}-${index}`, column, index, match: null, children: [], start: 0, end: 0}));
    last.forEach((node, i) => { const target = next[Math.min(next.length - 1, Math.floor(i / tableSize))]; node.parent = target; node.slot = i % tableSize; target.children.push(node); });
    columns.push(next);
  }
  let cursor = 0;
  const hidden = (node: BracketNode) => node.match?.status === 'bye' && !node.children.length;
  const seatOf = (node: BracketNode) => node.slot ?? node.index;
  const place = (node: BracketNode) => {
    const shown = node.children.filter(child => !hidden(child));
    if (!shown.length) { node.start = cursor; cursor += 1; node.end = cursor; return; }
    const bye = tableSize === 2 && shown.length === 1 ? node.children.find(hidden) : undefined;
    const before = !!bye && seatOf(bye) < seatOf(shown[0]);
    const after = !!bye && !before;
    const start = cursor;
    if (before) cursor += 1;
    shown.sort((a, b) => seatOf(a) - seatOf(b) || a.index - b.index).forEach(place);
    if (after) cursor += 1;
    node.start = Math.min(start, ...shown.map(c => c.start));
    node.end = Math.max(cursor, ...shown.map(c => c.end));
  };
  columns.flat().filter(node => !node.parent && !hidden(node)).sort((a, b) => b.column - a.column || a.index - b.index).forEach(place);
  return {columns, rounds: columns.map((_, i) => rounds[i] ?? (rounds[rounds.length - 1] ?? 0) + i - rounds.length + 1), rows: cursor};
}

/** A reseeded playoff, where nobody knows the next pairing before a round ends: no tree, so the
 * rounds are laid out by position. Byes are left out. The round with the most matches sets the
 * rows; every later round spreads its matches evenly over them, so each box sits level with the
 * boxes it follows, and a smaller round before it (a play-in) stacks from the top. Matches run
 * best seed first, so the k-th box is the k-th best surviving seed against the k-th worst.
 * Rounds still to come appear as placeholders when `extend` is set. */
export function reseededLayout(matches: CompetitionMatch[], {seedOf, tableSize = 2, extend = false}: {seedOf: (player: string) => number; tableSize?: number; extend?: boolean}) {
  const best = (m: CompetitionMatch) => Math.min(...m.players.filter((p): p is string => !!p).map(seedOf), Infinity);
  const played = [...new Set(matches.map(m => m.round))].sort((a, b) => a - b)
    .map(round => ({round, matches: matches.filter(m => m.round === round && m.status !== 'bye').sort((a, b) => best(a) - best(b))}))
    .filter(column => column.matches.length);
  const counts = played.map(column => column.matches.length);
  while (extend && counts.length && counts[counts.length - 1] > 1) counts.push(tableSize === 2 ? Math.ceil(counts[counts.length - 1] / 2) : Math.max(1, Math.floor(counts[counts.length - 1] / tableSize)));
  const rows = Math.max(1, ...counts);
  const base = counts.indexOf(rows);
  const lastRound = played[played.length - 1]?.round ?? 0;
  const columns: BracketNode[][] = counts.map((count, column) => Array.from({length: count}, (_, index) => {
    const match = played[column]?.matches[index] ?? null;
    const start = column < base ? index : Math.round(index * rows / count);
    const end = column < base ? index + 1 : Math.round((index + 1) * rows / count);
    return {key: match?.id ?? `upcoming-${column}-${index}`, column, index, match, children: [], start, end};
  }));
  return {columns, rounds: counts.map((_, i) => played[i]?.round ?? lastRound + i - played.length + 1), rows};
}

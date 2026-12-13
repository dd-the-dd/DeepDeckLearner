import type { CompetitionMatch, DeckSummary, ProgrammaticAgent } from './api';
import { PLAYBOOK_VARIANTS, supportsPlaybookVariant, type PlaybookChoice } from './playbook-variant';

/** One AI entry option: a pilot, or one of its Playbook variants, optionally with a fixed deck. */
export type EntrantOption = { agent: ProgrammaticAgent; playbook: PlaybookChoice; deck?: DeckSummary };

/** Every pilot and, where the format offers them, its Playbook and Playbook v2 variants. */
export function agentOptions(agents: ProgrammaticAgent[]): EntrantOption[] {
  return agents.flatMap(agent => [{agent, playbook: false}, ...(supportsPlaybookVariant(agent) ? PLAYBOOK_VARIANTS.map(playbook => ({agent, playbook})) : [])]);
}

/** A small seeded generator (mulberry32), so "Add N random agents" repeats with a fixed seed. */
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

export type BracketNode = {key: string; column: number; index: number; match: CompetitionMatch | null; children: BracketNode[]; parent?: BracketNode; start: number; end: number};

/** Lays a bracket stage out as a tree on a grid: each first-round match takes one row, and every
 * later match spans the rows of the matches that feed it, so it sits midway between them.
 * Feeders come from the match sources (fixed brackets), the reset link of a grand final, or,
 * for reseeded playoffs, the previous-round matches whose winners it hosts. Playoff rounds not
 * generated yet (reseeding waits for results) appear as placeholders when `extend` is set. */
export function bracketLayout(matches: CompetitionMatch[], {tableSize = 2, extend = false}: {tableSize?: number; extend?: boolean} = {}) {
  const rounds = [...new Set(matches.map(m => m.round))].sort((a, b) => a - b);
  const columns: BracketNode[][] = rounds.map((round, column) => matches.filter(m => m.round === round)
    .map((match, index) => ({key: match.id, column, index, match, children: [], start: 0, end: 0})));
  for (let column = 1; column < columns.length; column++) {
    for (const node of columns[column]) {
      const m = node.match!;
      const refs = (m.sources ?? []).flatMap(source => source && typeof source === 'object' ? [source] : []);
      for (const prior of columns[column - 1]) {
        if (prior.parent) continue;
        const feeds = refs.some(source => source.match === prior.key && source.outcome === 'winner') || m.resetAfter === prior.key
          || (!refs.length && !!prior.match?.winner && m.players.includes(prior.match.winner));
        if (feeds) { prior.parent = node; node.children.push(prior); }
      }
    }
  }
  const rest = (size: number) => tableSize === 2 ? Math.ceil(size / 2) : Math.max(1, Math.floor(size / tableSize));
  while (extend && columns.length && columns[columns.length - 1].length > 1) {
    const last = columns[columns.length - 1];
    const column = columns.length;
    const next: BracketNode[] = Array.from({length: rest(last.length)}, (_, index) => ({key: `upcoming-${column}-${index}`, column, index, match: null, children: [], start: 0, end: 0}));
    last.forEach((node, i) => { const target = next[Math.min(next.length - 1, Math.floor(i / tableSize))]; node.parent = target; target.children.push(node); });
    columns.push(next);
  }
  let cursor = 0;
  // A first-appearance bye draws nothing, so it takes no row: its entrant's next match
  // sits in its place instead of beside an empty gap.
  const hidden = (node: BracketNode) => node.match?.status === 'bye' && !node.children.length;
  const place = (node: BracketNode) => {
    const shown = node.children.filter(child => !hidden(child));
    if (!shown.length) { node.start = cursor; cursor += 1; node.end = cursor; return; }
    shown.sort((a, b) => a.index - b.index).forEach(place);
    node.start = Math.min(...shown.map(c => c.start));
    node.end = Math.max(...shown.map(c => c.end));
  };
  columns.flat().filter(node => !node.parent && !hidden(node)).sort((a, b) => b.column - a.column || a.index - b.index).forEach(place);
  return {columns, rounds: columns.map((_, i) => rounds[i] ?? (rounds[rounds.length - 1] ?? 0) + i - rounds.length + 1), rows: cursor};
}

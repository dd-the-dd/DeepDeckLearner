import type { DeckPlaybookStatus, Job, ProgrammaticAgent } from './api';
import { DECK_FORMATS } from './deck-search';

/** Formats whose pilots get the Playbook variant (the server's `PLAYBOOK_FORMATS`). In Commander
 * the generic playbook leans toward the most threatening opponent; there is no matchup. */
export const PLAYBOOK_FORMATS: readonly string[] = DECK_FORMATS;

/** The Play tab offers "<pilot> · Playbook" next to every pilot: the same
 * agent steered by its deck's shared generic playbook. Benchmark opponents stay frozen, and a pilot
 * that already plays with its own playbook needs no variant. */
export function supportsPlaybookVariant(agent: ProgrammaticAgent): boolean {
  return PLAYBOOK_FORMATS.includes(agent.format) && !(agent.tags ?? []).includes('benchmark-opponent') && !agent.strategyGraph?.playbook?.enabled;
}

/** Every Play mode (table, batch, competition) lists the agents of the format. An agent whose
 * mastered decks are all unavailable stays listed but disabled, so it never silently vanishes. */
export function formatAgents(agents: ProgrammaticAgent[], format: string): ProgrammaticAgent[] {
  return agents.filter(agent => agent.format === format);
}

export function agentUnavailable(agent: ProgrammaticAgent): boolean {
  return !agent.decks.some(deck => !deck.unavailable);
}

/** A seat's or entrant's `playbook` field (the server's `playbook_variant`): false is the plain
 * pilot, true the Playbook variant (as stored before v2 existed), 'v2' Playbook v2, the same shared
 * playbook plus the cast scorer, 'v3.1' Playbook v3.1, Playbook v2 steered by a search of the card
effect net against an opponent who answers. Each variant is a distinct entrant with its own stats. */
export type PlaybookChoice = boolean | 'v2' | 'v3.1' | 'v3.2' | TreeChoice;

/** Playbook v5, an experiment: v3.2's moves played out over four turns, with a stack and answers. It
 * knows the opponent's list (never its hand) or discovers it from the cards seen, and thinks for so
 * many seconds at most per decision that is new. */
export const TREE_SECONDS = ['0.4', '1', '2', '5', '10', '20'] as const;
export type TreeSeconds = typeof TREE_SECONDS[number];
export type TreeChoice = `v5-${'known' | 'discover'}-${TreeSeconds}s`;
const TREE = /^v5-(known|discover)-(0\.4|1|2|5|10|20)s$/;
export const isTree = (playbook?: PlaybookChoice): playbook is TreeChoice => typeof playbook === 'string' && TREE.test(playbook);
export const treeSeconds = (playbook: TreeChoice) => TREE.exec(playbook)![2] as TreeSeconds;
export const withTreeSeconds = (playbook: TreeChoice, seconds: TreeSeconds): TreeChoice => `v5-${TREE.exec(playbook)![1] as 'known' | 'discover'}-${seconds}s`;

/** The Playbook variants offered next to every pilot that supports them, in picker order. */
export const PLAYBOOK_VARIANTS: readonly Exclude<PlaybookChoice, false>[] = [true, 'v2', 'v3.1', 'v3.2', 'v5-known-10s', 'v5-discover-10s'];

/** The variant a seat or entrant gets by default (Default agent). Playbook v3.1 stays opt-in until
 * a measure larger than 10 deals shows it beats Playbook v2. */
export const DEFAULT_PLAYBOOK: Exclude<PlaybookChoice, false> = 'v2';

const LABELS: Record<'v2' | 'v3.1' | 'v3.2', string> = { v2: ' · Playbook v2', 'v3.1': ' · Playbook v3.1', 'v3.2': ' · Playbook v3.2' };

export function playbookSuffix(playbook?: PlaybookChoice): string {
  if (isTree(playbook)) return ` · Playbook v5 ${playbook.startsWith('v5-known') ? 'known deck' : 'guessed deck'} ${treeSeconds(playbook)}s`;
  return playbook === 'v2' || playbook === 'v3.1' || playbook === 'v3.2' ? LABELS[playbook] : playbook ? ' · Playbook' : '';
}

export function agentChoiceLabel(agent: ProgrammaticAgent, playbook: PlaybookChoice = false): string {
  return `${agent.name}${playbookSuffix(playbook)} · r${agent.revision}${agentUnavailable(agent) ? ' · unavailable' : ''}`;
}

const SUFFIX = '::playbook';
const SUFFIX_V2 = '::playbook-v2';
const SUFFIX_V31 = '::playbook-v3.1';
const SUFFIX_V32 = '::playbook-v3.2';

export function agentOptionValue(agentId: string, playbook?: PlaybookChoice): string {
  if (!playbook || !agentId || agentId === 'random') return agentId;
  if (isTree(playbook)) return `${agentId}${SUFFIX}-${playbook}`;
  return `${agentId}${playbook === 'v3.2' ? SUFFIX_V32 : playbook === 'v3.1' ? SUFFIX_V31 : playbook === 'v2' ? SUFFIX_V2 : SUFFIX}`;
}

export function parseAgentOption(value: string): { agentId: string; playbook: PlaybookChoice } {
  const at = value.lastIndexOf(`${SUFFIX}-v5-`);
  const tree = at < 0 ? '' : value.slice(at + SUFFIX.length + 1);
  if (TREE.test(tree)) return { agentId: value.slice(0, at), playbook: tree as TreeChoice };
  if (value.endsWith(SUFFIX_V32)) return { agentId: value.slice(0, -SUFFIX_V32.length), playbook: 'v3.2' };
  if (value.endsWith(SUFFIX_V31)) return { agentId: value.slice(0, -SUFFIX_V31.length), playbook: 'v3.1' };
  if (value.endsWith(SUFFIX_V2)) return { agentId: value.slice(0, -SUFFIX_V2.length), playbook: 'v2' };
  return value.endsWith(SUFFIX) ? { agentId: value.slice(0, -SUFFIX.length), playbook: true } : { agentId: value, playbook: false };
}

function day(iso: string | null | undefined): string {
  return iso ? iso.slice(0, 10) : 'an unknown date';
}

export function playbookStatusLabel(status: DeckPlaybookStatus): string {
  const cards = status.rulesChange?.cards ?? [];
  const changed = cards.length ? `: ${cards.slice(0, 6).join(', ')}${cards.length > 6 ? ` and ${cards.length - 6} more` : ''}` : '';
  switch (status.state) {
    case 'missing': return 'No playbook yet. It is compiled at the first Playbook match (about a minute).';
    case 'code': return 'Compiled by an older analysis. It is recompiled at the next Playbook match.';
    case 'rules': return `Rules changed on ${day(status.rulesChange?.at)}${changed}. It is recompiled at the next Playbook match.`;
    default: return `Up to date${status.checkedAt ? ` (rules checked ${day(status.checkedAt)})` : ''}.${status.rulesChange ? ` Last rules change on ${day(status.rulesChange.at)}${changed}.` : ''}`;
  }
}

/** What a running Playbook table or batch is doing before its first game. */
export function playbookProgressLabel(job: Job): string {
  const progress = job.details?.playbook;
  if (!progress) return '';
  if (progress.state === 'preparing') return `Preparing the playbook…${progress.deck ? ` ${progress.deck}` : ''}${progress.total && progress.total > 1 ? ` (${progress.index}/${progress.total})` : ''}`;
  return progress.note ?? '';
}

import type { DeckSummary } from './api';
import { formatLabel } from './deck-search';

/** Why a deck may fail where it is sent. An error means the target refuses it (the picker
 * disables it); a warning means it is accepted but risky or needs a step first. */
export type DeckIssue = { level: 'error' | 'warning'; reason: string };

/** Where the deck goes. `league`: the League admits a public, legal deck with a server snapshot
 * (`connected`: a League API key is saved, so the Learner can publish a local draft when the agent joins). `local`: a local
 * table or competition, which plays the Engine-adjusted list. */
export type DeckTarget = { kind: 'league'; connected: boolean } | { kind: 'local' };

const ERROR = '⛔';
const WARNING = '⚠';

/** Why the Learner leaves a card out of a match (`deck_legality.py` reasons). */
function changeLabel(reason: string, format: string): string {
  switch (reason) {
    case 'banned': return `Banned in ${format}`;
    case 'not_legal': return `Not legal in ${format}`;
    case 'copy_limit': return 'Over the copy limit';
    case 'sideboard_limit': return 'Sideboard over 15 cards, left out';
    case 'color_identity': return "Outside the commander's colors";
    case 'commander_to_main': return 'Commander marker moved to the main deck';
    case 'deck_size': return 'Over 100 cards, left out';
    default: return `Left out (${reason})`;
  }
}

/** The changes grouped by reason, a few card names each: "Banned in Legacy: Mana Drain". */
export function adjustmentText(changes: Array<{ name: string; reason: string }>, format: string): string {
  const byReason = new Map<string, string[]>();
  for (const change of changes) {
    const names = byReason.get(change.reason) ?? [];
    if (!names.includes(change.name)) names.push(change.name);
    byReason.set(change.reason, names);
  }
  return [...byReason].map(([reason, cards]) =>
    `${changeLabel(reason, format)}: ${cards.slice(0, 3).join(', ')}${cards.length > 3 ? ` and ${cards.length - 3} more` : ''}`).join('; ');
}

/** The one source of a deck's warnings and errors, from what the library knows: availability,
 * the format legality the Learner checks (`deck_legality.py`), and the League sync state. The
 * Engine's card support is only known by the League server, so it is not checked here. */
export function deckIssues(deck: DeckSummary, target: DeckTarget): DeckIssue[] {
  const issues: DeckIssue[] = [];
  const format = formatLabel(deck.format);
  if (deck.unavailable) issues.push({ level: 'error', reason: 'Not on this computer' });
  if (deck.format !== 'legacy' && deck.format !== 'commander') issues.push({ level: 'error', reason: `${format} is not played here` });
  const legality = deck.legality;
  if (legality?.status === 'illegal') issues.push({ level: 'error', reason: `Not legal in ${format}${legality.problems[0] ? `: ${legality.problems[0]}` : ''}` });
  else if (legality?.status === 'adjusted') {
    // Each change by its own reason: a card cut to bring a sideboard back to 15 or a fifth copy
    // down to four is legal, and must not read "not legal" (Wasteland, legal in Legacy, did).
    const text = adjustmentText(legality.changes, format);
    // A local table plays the adjusted list; the League receives the deck as it is and refuses it.
    issues.push(target.kind === 'league'
      ? { level: 'error', reason: text }
      : { level: 'warning', reason: `Plays an adjusted copy · ${text}` });
  }
  if (target.kind === 'league') {
    if (!legality) issues.push({ level: 'warning', reason: 'Legality not checked yet' });
    if (isLocalDraft(deck)) issues.push(target.connected
      ? { level: 'warning', reason: deck.syncStatus?.publishedVersionId ? 'Changed since publication: published again when it joins' : 'Private: published when it joins' }
      : { level: 'error', reason: 'Private: add your League API key to publish it' });
  }
  return issues;
}

/** A deck built on this computer that the League has not received in its current version
 * (a downloaded League deck is already public). */
export const isLocalDraft = (deck: DeckSummary) => deck.id.startsWith('localdeck-') && deck.syncStatus?.needsPublishing !== false;

/** The picker's text for a deck's issues: errors first, each with its icon. */
export function issueText(issues: DeckIssue[]): string | undefined {
  const sorted = [...issues].sort((a, b) => (a.level === b.level ? 0 : a.level === 'error' ? -1 : 1));
  return sorted.length ? sorted.map(issue => `${issue.level === 'error' ? ERROR : WARNING} ${issue.reason}`).join(' · ') : undefined;
}

/** A deck with warnings or errors: its legality is not clean (adjusted or illegal). Deck pickers
 * hide these by default, and "Add all decks" and random decks skip them, until the player asks to
 * include them. */
export const isFlaggedDeck = (deck: DeckSummary) => !!deck.legality && deck.legality.status !== 'ok';

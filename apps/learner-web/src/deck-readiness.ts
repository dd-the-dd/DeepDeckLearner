import type { DeckSummary } from './api';
import { formatLabel } from './deck-search';

/** Why a deck may fail where it is sent. An error means the target refuses it (the picker
 * disables it); a warning means it is accepted but risky or needs a step first. */
export type DeckIssue = { level: 'error' | 'warning'; reason: string };

/** Where the deck goes. `league`: the League admits a public, legal deck with a server snapshot
 * (`signedIn`: the Learner can publish a local draft when the agent joins). `local`: a local
 * table or competition, which plays the Engine-adjusted list. */
export type DeckTarget = { kind: 'league'; signedIn: boolean } | { kind: 'local' };

const ERROR = '⛔';
const WARNING = '⚠';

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
    const cards = legality.changes.map(change => change.name);
    const list = `${cards.slice(0, 3).join(', ')}${cards.length > 3 ? ` and ${cards.length - 3} more` : ''}`;
    // A local table plays the adjusted list; the League receives the deck as it is and refuses it.
    issues.push(target.kind === 'league'
      ? { level: 'error', reason: `Cards not legal in ${format}: ${list}` }
      : { level: 'warning', reason: `Plays without cards not legal in ${format}: ${list}` });
  }
  if (target.kind === 'league') {
    if (!legality) issues.push({ level: 'warning', reason: 'Legality not checked yet' });
    if (isLocalDraft(deck)) issues.push(target.signedIn
      ? { level: 'warning', reason: deck.syncStatus?.publishedVersionId ? 'Changed since publication: published again when it joins' : 'Private: published when it joins' }
      : { level: 'error', reason: 'Private: sign in to the League site to publish it' });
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

import {expect, test} from 'vitest';
import type {DeckSummary} from './api';
import {adjustmentText, deckIssues} from './deck-readiness';

const deck = (changes: Array<{name: string; reason: string}>) => ({id: 'd', name: 'Lands', format: 'legacy', version: 1, colors: [], playableCardCount: 60,
  legality: {status: 'adjusted', problems: [], changes: changes.map(change => ({...change, section: 'sideboard', quantity: 1}))}}) as DeckSummary;

test('a legal card cut to bring the sideboard back to 15 is never called not legal', () => {
  const [issue] = deckIssues(deck([{name: 'Wasteland', reason: 'sideboard_limit'}]), {kind: 'local'});
  expect(issue).toEqual({level: 'warning', reason: 'Plays an adjusted copy · Sideboard over 15 cards, left out: Wasteland'});
  expect(issue.reason).not.toMatch(/not legal/i);
  const [league] = deckIssues(deck([{name: 'Wasteland', reason: 'copy_limit'}]), {kind: 'league', connected: true});
  expect(league).toEqual({level: 'error', reason: 'Over the copy limit: Wasteland'});
});

test('an Open deck of any size is played here, a Vintage one is not', () => {
  const open = {...deck([]), format: 'open', playableCardCount: 40, legality: {status: 'ok', problems: [], changes: []}} as DeckSummary;
  expect(deckIssues(open, {kind: 'local'})).toEqual([]);
  expect(deckIssues({...open, format: 'vintage'} as unknown as DeckSummary, {kind: 'local'})[0].level).toBe('error');
});

test('each change is named by its own reason, a few cards each', () => {
  expect(adjustmentText([{name: 'Mana Drain', reason: 'banned'}, {name: 'Wasteland', reason: 'sideboard_limit'}, {name: 'A', reason: 'sideboard_limit'},
    {name: 'B', reason: 'sideboard_limit'}, {name: 'C', reason: 'sideboard_limit'}, {name: 'Wasteland', reason: 'sideboard_limit'}], 'Legacy'))
    .toBe('Banned in Legacy: Mana Drain; Sideboard over 15 cards, left out: Wasteland, A, B and 1 more');
});

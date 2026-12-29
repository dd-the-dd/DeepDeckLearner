import { expect, test } from 'vitest';
import type { DeckWorkspace, DeckWorkspaceCard } from './api';
import { cardDifferences, combineCopies, deckCurve, deckListText, formatShare, landOdds, organizeCards, spellColors } from './deck-page';

const card = (name: string, quantity: number, more: Partial<DeckWorkspaceCard> = {}): DeckWorkspaceCard => ({ name, quantity, section: 'main', tags: [], ...more });
const cards = [
  card('Island', 20, { typeLine: 'Basic Land — Island' }),
  card('Delver of Secrets', 4, { typeLine: 'Creature — Human Wizard // Creature — Human Insect', manaValue: 1, colors: ['U'], tags: ['threat'] }),
  card('Murktide Regent', 2, { typeLine: 'Creature — Dragon', manaValue: 7, colors: ['U'] }),
  card('Force of Will', 1, { typeLine: 'Instant', manaValue: 5, section: 'sideboard' }),
];

test('cards are grouped and sorted, and keep their place in the saved list', () => {
  const groups = organizeCards(cards.map((item, index) => ({ card: item, index })), 'type', 'mana');
  expect(groups.map((group) => [group.label, group.total, group.items.map((item) => item.index)])).toEqual([['Creature', 6, [1, 2]], ['Instant', 1, [3]], ['Land', 20, [0]]]);
  expect(organizeCards([{ card: cards[1], index: 1 }], 'tag', 'name')[0].label).toBe('threat');
});

test('the curve leaves out lands and the sideboard', () => {
  expect(deckCurve(cards)).toMatchObject({ cards: 26, lands: 20, curve: [0, 4, 0, 0, 0, 0, 0, 2], average: 3 });
  expect(landOdds(60, 24, 7, 0, 7)).toBeCloseTo(1);
  expect(landOdds(60, 24, 7, 0, 1)).toBeCloseTo(0.1428, 3);
});

test('each bar is shared between the colours of its spells, and the shares add up to its cards', () => {
  const stats = deckCurve([
    ...cards,
    card('Crystalline Sliver', 3, { typeLine: 'Creature — Sliver', manaValue: 2, manaCost: '{W}{U}' }),
    card('Kitchen Finks', 1, { typeLine: 'Creature — Ouphe', manaValue: 2, manaCost: '{1}{G/W}{G/W}' }),
    card('Sliver Hivelord', 1, { typeLine: 'Creature — Sliver', manaValue: 5, manaCost: '{W}{U}{B}{R}{G}' }),
    card('Grindstone', 4, { typeLine: 'Artifact', manaValue: 1, manaCost: '{1}' }),
  ]);
  expect(stats.curveColors[1]).toEqual({ W: 0, U: 4, B: 0, R: 0, G: 0, C: 4 });
  expect(stats.curveColors[2]).toEqual({ W: 2, U: 1.5, B: 0, R: 0, G: 0.5, C: 0 });
  expect(stats.curveColors[5]).toEqual({ W: 0.2, U: 0.2, B: 0.2, R: 0.2, G: 0.2, C: 0 });
  stats.curve.forEach((count, bucket) => expect(Object.values(stats.curveColors[bucket]).reduce((sum, share) => sum + share, 0)).toBeCloseTo(count));
});

test('a spell takes the colours of its front cost, then its printed colours', () => {
  expect(spellColors({ manaCost: '{1}{R}{W}' })).toEqual(['W', 'R']);
  expect(spellColors({ manaCost: '{2/U}{B/P}' })).toEqual(['U', 'B']);
  expect(spellColors({ manaCost: '{3}{C}', colors: [] })).toEqual(['C']);
  expect(spellColors({ manaCost: '', colors: ['U'], typeLine: 'Sorcery' })).toEqual(['U']);
  expect(spellColors({ manaCost: '{2}', colors: ['R'], typeLine: 'Artifact // Creature' })).toEqual(['C']);
  expect(formatShare(4 / 3)).toBe('1.33');
  expect(formatShare(4)).toBe('4');
});

test('the list is copied zone by zone, without game pieces', () => {
  expect(deckListText([...cards, card('Soldier', 1, { isToken: true })])).toBe('Deck\n20 Island\n4 Delver of Secrets\n2 Murktide Regent\n\nSideboard\n1 Force of Will');
});

test('two copies are compared by zone and combined from the chosen lines only', () => {
  const site = { name: 'Site', description: '', format: 'legacy' as const, cards: [card('Island', 18), card('Delver of Secrets', 4), card('Force of Will', 1), card('Ponder', 4, { tags: ['draw'] })] };
  expect(cardDifferences(cards, site.cards).map((row) => [row.section, row.name, row.local, row.site])).toEqual([
    ['main', 'Force of Will', 0, 1], ['main', 'Island', 20, 18], ['main', 'Murktide Regent', 2, 0], ['main', 'Ponder', 0, 4], ['sideboard', 'Force of Will', 1, 0],
  ]);
  const deck = { name: 'Here', description: '', format: 'legacy', cards } as unknown as DeckWorkspace;
  const combined = combineCopies(deck, site, new Set(['name', 'main:island', 'main:murktide regent', 'main:ponder']));
  expect(combined.name).toBe('Site');
  expect(combined.cards?.map((item) => [item.name, item.quantity, item.section])).toEqual([['Island', 18, 'main'], ['Delver of Secrets', 4, 'main'], ['Force of Will', 1, 'sideboard'], ['Ponder', 4, 'main']]);
  expect(combineCopies(deck, site, new Set(['name']))).toEqual({ name: 'Site' });
});

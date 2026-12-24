import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';

import DeckKeyCards from './DeckKeyCards';
import DeckTagSeries from './DeckTagSeries';
import type { DeckSummary, DeckWorkspaceCard } from './api';

afterEach(cleanup);

const deck = (id: string, name: string, tags: string[]): DeckSummary => ({ id, name, tags, version: 1, format: 'legacy', colors: [], playableCardCount: 60 });
const decks = [deck('a', 'Esper', ['meta']), deck('b', 'Storm', ['contender']), deck('c', 'Brew', ['contender', 'draft']), deck('d', 'Orphan', ['meta']), deck('e', 'Entered', ['meta'])];

test('a tag series adds every meta and contender deck, never a draft one, each with its pilot', () => {
  const onAdd = vi.fn();
  render(<DeckTagSeries decks={decks} entered={new Set(['e'])} pilotName={(id) => (id === 'd' ? null : 'Format pilot')} onAdd={onAdd} />);
  expect(screen.getByTitle(/Draft decks stay out/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /meta/ }));
  fireEvent.click(screen.getByRole('button', { name: /contender/ }));
  expect(screen.getByText('3 decks match · 2 will enter')).toBeInTheDocument();
  expect(screen.getByText('No agent masters this deck')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('checkbox', { name: 'Include Storm' }));
  fireEvent.click(screen.getByRole('button', { name: 'Add 1 deck' }));
  expect(onAdd).toHaveBeenCalledWith([decks[0]]);
});

test('key cards: the commander first, at most the remaining slots starred', () => {
  const card = (name: string, section: DeckWorkspaceCard['section'] = 'main') => ({ name, section, quantity: 1, tags: [] }) as DeckWorkspaceCard;
  const onChange = vi.fn();
  render(<DeckKeyCards cards={[card('Kellan', 'commander'), card('Rhystic Study'), card('Sol Ring'), card('Tithe')]} value={['Rhystic Study', 'Sol Ring']} onChange={onChange} />);
  expect(screen.getByText('commander')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Star Tithe as a key card' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Star Sol Ring as a key card' }));
  expect(onChange).toHaveBeenCalledWith(['Rhystic Study']);
});

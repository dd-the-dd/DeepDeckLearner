import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import type { Job } from './api';
import Pregame, { preparing, quizCards } from './Pregame';

afterEach(() => { cleanup(); vi.useRealTimers(); });

const card = (name: string, extra = {}) => ({ name, imageUrl: `https://cards.test/${name}.jpg`, ...extra });
const cards = quizCards([{ versionId: 'd', name: 'Deck', cards: [card('Brainstorm'), card('Ponder'), card('Daze'), card('Island'), card('Soldier', { isToken: true }), card('Brainstorm')] }]);

test('basic lands, tokens and copies are not guessed', () => {
  expect(cards.map(item => item.name)).toEqual(['Brainstorm', 'Ponder', 'Daze']);
});

test('the preparation counts the agents, not the person', () => {
  const details = (extra: object) => ({ playerIds: ['a', 'b'], ...extra }) as unknown as Job['details'];
  expect(preparing(details({ preparation: { pending: 1, ready: 0, startedAtUnixMs: 5 } }))).toEqual({ ready: 0, total: 2, startedAt: 5 });
  expect(preparing(details({ humanPlayerIds: ['a'], preparation: { pending: 1, ready: 0, startedAtUnixMs: 5 } }))?.total).toBe(1);
  expect(preparing(details({ preparation: { pending: 0, ready: 2, startedAtUnixMs: 5 } }))).toBeNull();
  expect(preparing(details({}))).toBeNull();
});

test('it says who prepares, for how long, and keeps the score of the guesses', () => {
  vi.useFakeTimers();
  render(<Pregame players={[{ name: 'Ana', deck: 'Storm' }, { name: 'Bo', deck: 'Delver' }]} cards={cards} preparation={{ ready: 1, total: 2, startedAt: Date.now() }} vote />);
  expect(screen.getByText('The agents are preparing for the game')).toBeVisible();
  expect(screen.getByText('Preparing player 2 of 2')).toBeVisible();
  act(() => { vi.advanceTimersByTime(65_000); });
  expect(screen.getByText('1:05')).toBeVisible();
  const wanted = screen.getByAltText('Artwork of the card to guess').getAttribute('src')!.split('/').at(-1)!.replace('.jpg', '');
  fireEvent.click(screen.getByRole('button', { name: wanted }));
  expect(screen.getByText('Right!')).toBeVisible();
  expect(screen.getByText('1 right out of 1')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Next card' }));
  expect(screen.getByAltText('Artwork of the card to guess')).toBeVisible();
  fireEvent.click(screen.getAllByRole('button', { name: 'Pick to win' })[1]);
  expect(screen.getByRole('button', { name: 'Your pick' })).toHaveAttribute('aria-pressed', 'true');
});

test('at your own table it names the opponent alone, never a deck', () => {
  render(<Pregame players={[]} cards={cards} preparation={{ ready: 0, total: 1, startedAt: Date.now() }} />);
  expect(screen.getByText('Your opponent is preparing for the game')).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Pick to win' })).toBeNull();
});

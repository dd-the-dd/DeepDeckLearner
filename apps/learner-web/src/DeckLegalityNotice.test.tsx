import { render, screen } from '@testing-library/react';
import { expect, test } from 'vitest';
import DeckLegalityNotice from './DeckLegalityNotice';

test('stays quiet for a legal deck', () => {
  const { container } = render(<DeckLegalityNotice legality={{ status: 'ok', problems: [], changes: [] }} />);
  expect(container).toBeEmptyDOMElement();
});

test('warns in yellow about cards left out and in red about an unfixable deck', () => {
  render(<DeckLegalityNotice name="Bullies" legality={{ status: 'adjusted', problems: [], changes: [{ name: 'Veil of Summer', section: 'sideboard', reason: 'sideboard_limit', quantity: 1 }] }} />);
  expect(screen.getByRole('status').className).toContain('adjusted');
  expect(screen.getByText(/Veil of Summer left out of the sideboard/)).toBeTruthy();
  render(<DeckLegalityNotice legality={{ status: 'illegal', problems: ['Only 40 cards.'], changes: [] }} />);
  expect(screen.getByRole('alert').className).toContain('illegal');
});

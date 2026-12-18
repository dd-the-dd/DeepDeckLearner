import { render, screen } from '@testing-library/react';
import { renderToStaticMarkup } from 'react-dom/server';
import { expect, test } from 'vitest';
import { CountryFlag, EntrantBadge, FLAGS, PlayerPortrait } from './PlayerPortrait';

test('a portrait is drawn from its seed: the same seed, the same face; another seed, another one', () => {
  const draw = (seed: number) => renderToStaticMarkup(<PlayerPortrait seed={seed} />);
  expect(draw(42)).toBe(draw(42));
  const faces = new Set(Array.from({ length: 20 }, (_, seed) => draw(seed)));
  expect(faces.size).toBe(20);
  expect(draw(7)).not.toMatch(/<image|href=/);
});

test('an entrant shows its portrait, name and flag; without a persona, its name only', () => {
  const { rerender } = render(<EntrantBadge name="Gontran « Gobelin Comptable »" persona={{ country: 'fr', portrait: 12 }} />);
  expect(screen.getByRole('img', { name: 'Portrait of Gontran « Gobelin Comptable »' })).toBeInTheDocument();
  expect(screen.getByRole('img', { name: 'France' })).toBeInTheDocument();
  rerender(<EntrantBadge name="You" />);
  expect(screen.queryByRole('img')).toBeNull();
  expect(screen.getByText('You')).toBeInTheDocument();
});

test('every country the server draws has a flag', () => {
  // Keep in step with competition_names.COUNTRIES.
  const server = ['fr', 'be', 'it', 'ie', 'de', 'nl', 'at', 'pl', 'ua', 'ee', 'lt', 'hu', 'ro', 'co', 'jp', 'se', 'no', 'fi', 'dk', 'is', 'ch', 'ca'];
  expect(Object.keys(FLAGS).sort()).toEqual([...server].sort());
  expect(renderToStaticMarkup(<CountryFlag code="zz" />)).toBe('');
});

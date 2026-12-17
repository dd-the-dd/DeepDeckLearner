import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';

import FormatPicker from './FormatPicker';
import { formatLabel } from './deck-search';

afterEach(cleanup);

test('format names are written the same way everywhere', () => {
  expect(formatLabel('legacy')).toBe('Legacy');
  expect(formatLabel('commander')).toBe('Commander');
  expect(formatLabel(undefined)).toBe('Magic');
});

test('the drop-down lists every format by name, with an optional note', () => {
  const change = vi.fn();
  render(<FormatPicker ariaLabel="Game format" value="legacy" describe={item => item === 'legacy' ? '1 vs 1' : '4 players'} onChange={change} />);
  const select = screen.getByRole('combobox', { name: 'Game format' });
  expect(within(select).getAllByRole('option').map(option => option.textContent)).toEqual(['Legacy · 1 vs 1', 'Commander · 4 players']);
  fireEvent.change(select, { target: { value: 'commander' } });
  expect(change).toHaveBeenCalledWith('commander');
});

test('the segmented filter marks the chosen format and can offer “All”', () => {
  const change = vi.fn();
  render(<FormatPicker variant="segmented" ariaLabel="Format filter" value="" allLabel="All" onChange={change} />);
  const group = screen.getByRole('group', { name: 'Format filter' });
  expect(within(group).getAllByRole('button').map(button => button.textContent)).toEqual(['All', 'Legacy', 'Commander']);
  expect(screen.getByRole('button', { name: 'All' })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByRole('button', { name: 'Commander' })).toHaveAttribute('aria-pressed', 'false');
  fireEvent.click(screen.getByRole('button', { name: 'Commander' }));
  expect(change).toHaveBeenCalledWith('commander');
});

test('a filter can be limited to the formats that have decks', () => {
  render(<FormatPicker variant="segmented" ariaLabel="Format filter" value="" allLabel="All" formats={['commander']} onChange={() => undefined} />);
  expect(screen.queryByRole('button', { name: 'Legacy' })).not.toBeInTheDocument();
});

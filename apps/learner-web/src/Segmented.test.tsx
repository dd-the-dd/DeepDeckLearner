import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, expect, test, vi } from 'vitest';

import EmptyState from './EmptyState';
import Segmented from './Segmented';

afterEach(cleanup);

const OPTIONS = [{ value: 'all', label: 'All games' }, { value: 'league', label: 'League' }, { value: 'local', label: 'Local' }] as const;

function Source({ onChange = () => undefined }: { onChange?: (value: string) => void }) {
  const [value, setValue] = useState<'all' | 'league' | 'local'>('all');
  return <Segmented ariaLabel="Replay source" value={value} options={OPTIONS} onChange={next => { setValue(next); onChange(next); }} />;
}

test('a segmented control is a radio group with the chosen segment checked', () => {
  render(<Source />);
  expect(screen.getByRole('radiogroup', { name: 'Replay source' })).toBeInTheDocument();
  expect(screen.getByRole('radio', { name: 'All games' })).toHaveAttribute('aria-checked', 'true');
  expect(screen.getByRole('radio', { name: 'League' })).toHaveAttribute('aria-checked', 'false');
  fireEvent.click(screen.getByRole('radio', { name: 'Local' }));
  expect(screen.getByRole('radio', { name: 'Local' })).toHaveAttribute('aria-checked', 'true');
  expect(screen.getByRole('radio', { name: 'Local' })).toHaveClass('active');
});

test('only the chosen segment is in the tab order; arrows, Home and End move the choice', () => {
  const change = vi.fn();
  render(<Source onChange={change} />);
  const all = screen.getByRole('radio', { name: 'All games' });
  expect(all).toHaveAttribute('tabindex', '0');
  expect(screen.getByRole('radio', { name: 'League' })).toHaveAttribute('tabindex', '-1');
  fireEvent.keyDown(all, { key: 'ArrowRight' });
  expect(change).toHaveBeenLastCalledWith('league');
  expect(screen.getByRole('radio', { name: 'League' })).toHaveFocus();
  fireEvent.keyDown(screen.getByRole('radio', { name: 'League' }), { key: 'End' });
  expect(change).toHaveBeenLastCalledWith('local');
  fireEvent.keyDown(screen.getByRole('radio', { name: 'Local' }), { key: 'ArrowRight' });
  expect(change).toHaveBeenLastCalledWith('all');
  fireEvent.keyDown(screen.getByRole('radio', { name: 'All games' }), { key: 'ArrowLeft' });
  expect(change).toHaveBeenLastCalledWith('local');
  fireEvent.keyDown(screen.getByRole('radio', { name: 'Local' }), { key: 'Home' });
  expect(change).toHaveBeenLastCalledWith('all');
});

test('clicking the segment already chosen changes nothing', () => {
  const change = vi.fn();
  render(<Source onChange={change} />);
  fireEvent.click(screen.getByRole('radio', { name: 'All games' }));
  expect(change).not.toHaveBeenCalled();
});

test('an empty state gives a title, the next step, and its action', () => {
  const create = vi.fn();
  render(<EmptyState icon="◇" title="Start with an idea" action={<button type="button" onClick={create}>Create my first deck</button>}>Create a blank deck.</EmptyState>);
  expect(screen.getByRole('heading', { name: 'Start with an idea' })).toBeInTheDocument();
  expect(screen.getByText('Create a blank deck.')).toBeInTheDocument();
  expect(screen.getByText('◇')).toHaveAttribute('aria-hidden', 'true');
  fireEvent.click(screen.getByRole('button', { name: 'Create my first deck' }));
  expect(create).toHaveBeenCalledOnce();
});

import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';

import DeckPicker, { listPlacement } from './DeckPicker';
import * as api from './api';
import type { DeckFolders, DeckSummary } from './api';
import { refreshDeckFolders } from './deck-search';

vi.mock('./api', async (original) => ({ ...await original<typeof import('./api')>(), loadDeckFolders: vi.fn(), searchDeckPage: vi.fn() }));

const deck = (id: string, name: string, format = 'legacy', extra: Partial<DeckSummary> = {}): DeckSummary =>
  ({ id, name, format, version: 1, colors: ['U'], playableCardCount: 60, coverCard: null, ...extra });
const delver = deck('delver', 'Delver');
const delver2 = deck('delver-2', 'Delver v2', 'legacy', { tags: ['tempo'] });
const burn = deck('burn', 'Burn', 'legacy', { colors: ['R'] });
const edgar = deck('edgar', 'Edgar', 'commander');
const decks = [delver, delver2, burn, edgar];
const variant = (deckId: string, name: string, cards: string[]) => ({ deckId, name, createdAt: null, added: [], removed: [], addedCount: 0, removedCount: 0, cards: cards.map((card) => ({ name: card, quantity: 4 })) });
const folders: DeckFolders = { similarity: 0.75, formats: [
  { format: 'legacy', groups: [
    { id: 'auto:legacy:delver', name: 'Delver', renamed: false, manual: false, format: 'legacy', deckIds: ['delver', 'delver-2'], core: [], coreCount: 56,
      variants: [variant('delver', 'Delver', ['Brainstorm', 'Ponder']), variant('delver-2', 'Delver v2', ['Brainstorm', 'Daze'])] },
    { id: 'auto:legacy:burn', name: 'Burn', renamed: false, manual: false, format: 'legacy', deckIds: ['burn'], core: [], coreCount: 60, variants: [variant('burn', 'Burn', ['Lightning Bolt'])] },
  ] },
  { format: 'commander', groups: [] },
] };

beforeEach(async () => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value: function (this: HTMLDialogElement) { this.open = true; } });
  vi.mocked(api.loadDeckFolders).mockResolvedValue(folders); await refreshDeckFolders(); });
afterEach(cleanup);

function optionNames() { return screen.getAllByRole('option').map((option) => option.querySelector('strong')?.textContent); }

test('compact shows groups as headings, searches deck and card names, and keeps extra choices first', async () => {
  const onChange = vi.fn();
  render(<DeckPicker variant="compact" label="Deck" decks={decks} value="" onChange={onChange} extraOptions={[{ value: 'random', label: 'Random deck' }]} />);
  const input = screen.getByRole('combobox', { name: 'Deck' });
  fireEvent.focus(input);
  await waitFor(() => expect(screen.getByText('Other decks')).toBeInTheDocument());
  const list = screen.getByRole('listbox');
  expect(within(list).getAllByRole('presentation').map((item) => item.textContent)).toEqual(['Delver', 'Other decks']);
  expect(optionNames()).toEqual(['Random deck', 'Delver', 'Delver v2', 'Burn', 'Edgar']);
  expect(within(list).getAllByText('Commander')).toHaveLength(1);

  fireEvent.change(input, { target: { value: 'daze' } });
  expect(optionNames()).toEqual(['Delver v2']);
  fireEvent.click(screen.getByRole('option', { name: /Delver v2/ }));
  expect(onChange).toHaveBeenCalledWith('delver-2');
  expect(screen.queryByRole('listbox')).toBeNull();
});

test('compact keyboard choice skips nothing but refuses disabled decks; notes and filters apply', async () => {
  const onChange = vi.fn();
  render(<DeckPicker variant="compact" label="Deck" decks={decks} value="burn" onChange={onChange} filters={{ format: 'legacy' }}
    disabledReason={(item) => item.id === 'delver' ? 'Already seated' : undefined} note={(item) => item.id === 'burn' ? 'Switches table' : undefined} />);
  const input = screen.getByRole('combobox', { name: 'Deck' });
  expect(input).toHaveValue('Burn');
  fireEvent.focus(input);
  await waitFor(() => expect(screen.getByRole('option', { name: /Delver v2/ })).toBeInTheDocument());
  expect(screen.queryByRole('option', { name: /Edgar/ })).toBeNull();
  expect(screen.getByRole('option', { name: /^Delver.*Already seated/ })).toHaveAttribute('aria-disabled', 'true');
  expect(screen.getByRole('option', { name: /Burn/ })).toHaveTextContent('Switches table');
  fireEvent.keyDown(input, { key: 'Enter' });
  expect(onChange).not.toHaveBeenCalled();
  fireEvent.keyDown(input, { key: 'ArrowDown' });
  fireEvent.keyDown(input, { key: 'Enter' });
  expect(onChange).toHaveBeenCalledWith('delver-2');
});

test('compact hides decks with warnings or errors until shown; the chosen one always shows; an error stays disabled', async () => {
  const adjusted = deck('trimmed', 'Trimmed', 'legacy', { legality: { status: 'adjusted', problems: [], changes: [{ name: 'Wasteland', section: 'sideboard', reason: 'sideboard_limit', quantity: 1 }] } });
  const illegal = deck('banned', 'Banned', 'legacy', { legality: { status: 'illegal', problems: ['Too few cards'], changes: [] } });
  const { rerender } = render(<DeckPicker variant="compact" label="Deck" decks={[delver, adjusted, illegal]} onChange={vi.fn()} issues={(item) => item.legality?.status === 'illegal' ? [{ level: 'error', reason: 'Not legal' }] : []} />);
  fireEvent.focus(screen.getByRole('combobox', { name: 'Deck' }));
  expect(optionNames()).toEqual(['Delver']);
  fireEvent.click(screen.getByRole('button', { name: 'Show 2 decks with warnings or errors' }));
  expect([...optionNames()].sort()).toEqual(['Banned', 'Delver', 'Trimmed']);
  expect(screen.getByRole('option', { name: /^Banned/ })).toHaveAttribute('aria-disabled', 'true');
  expect(screen.getByRole('option', { name: /^Trimmed/ })).not.toHaveAttribute('aria-disabled');
  // The caller's own "Include decks with warnings or errors" choice wins; the chosen deck shows either way.
  rerender(<DeckPicker variant="compact" label="Deck" decks={[delver, adjusted, illegal]} value="trimmed" onChange={vi.fn()} includeFlagged={false} />);
  expect([...optionNames()].sort()).toEqual(['Delver', 'Trimmed']);
  expect(screen.getByText('1 deck with warnings or errors hidden.')).toBeInTheDocument();
});

test('compact Browse opens the gallery dialog and picks from it', async () => {
  const onChange = vi.fn();
  render(<DeckPicker variant="compact" label="Deck" decks={decks} value="" onChange={onChange} browse={{ format: 'legacy', onImported: vi.fn() }} />);
  fireEvent.click(screen.getByRole('button', { name: 'Browse' }));
  const dialog = screen.getByRole('dialog');
  expect(within(dialog).queryByText('Edgar')).toBeNull();
  const row = within(dialog).getByText('Burn').closest('article')!;
  fireEvent.click(within(row).getByRole('button', { name: 'Use deck' }));
  await waitFor(() => expect(onChange).toHaveBeenCalledWith('burn'));
  expect(screen.queryByRole('dialog')).toBeNull();
});

test('list and gallery share the search, filters and group headings', async () => {
  const onChange = vi.fn();
  const view = render(<DeckPicker variant="list" decks={decks} value="delver" onChange={onChange} selectedIds={['burn']} />);
  await waitFor(() => expect(screen.getByRole('heading', { name: /Delver/ })).toBeInTheDocument());
  expect(document.querySelector('.deck-chooser.list .deck-chooser-cover')).not.toBeNull();
  expect(screen.getByText('Delver', { selector: 'strong' }).closest('article')).toHaveClass('selected');
  expect(within(screen.getByText('Burn', { selector: 'strong' }).closest('article')!).getByRole('button')).toHaveTextContent('Already selected');
  fireEvent.click(screen.getByRole('radio', { name: 'Commander' }));
  expect(screen.getAllByRole('button', { name: 'Use deck' })).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: 'Use deck' }));
  expect(onChange).toHaveBeenCalledWith('edgar');

  view.rerender(<DeckPicker variant="gallery" decks={decks} onChange={onChange} />);
  expect(document.querySelector('.deck-chooser.gallery')).not.toBeNull();
  fireEvent.click(screen.getByRole('radio', { name: 'All' }));
  fireEvent.change(screen.getByLabelText('Search decks or cards'), { target: { value: 'bolt' } });
  expect(screen.getAllByRole('article').map((item) => item.querySelector('strong')?.textContent)).toEqual(['Burn']);
  fireEvent.change(screen.getByLabelText('Search decks or cards'), { target: { value: '' } });
  fireEvent.change(screen.getByLabelText('Deck tag'), { target: { value: 'tempo' } });
  expect(screen.getAllByRole('article').map((item) => item.querySelector('strong')?.textContent)).toEqual(['Delver v2']);
});

test('compact list is portaled out of a clipping container and fixed to the field', async () => {
  const { container } = render(<div className="agent-pool-grid" style={{ overflow: 'hidden', height: 122 }}>
    <DeckPicker variant="compact" label="Deck" decks={decks} value="" onChange={vi.fn()} /></div>);
  const input = screen.getByRole('combobox', { name: 'Deck' });
  fireEvent.focus(input);
  const list = screen.getByRole('listbox');
  expect(container.contains(list)).toBe(false);
  expect(list.parentElement).toBe(document.body);
  expect(input).toHaveAttribute('aria-controls', list.id);
  expect(list.style.position).toBe('fixed');
  fireEvent.keyDown(input, { key: 'ArrowDown' });
  expect(input.getAttribute('aria-activedescendant')).toBe(screen.getAllByRole('option')[1].id);
  fireEvent.blur(input);
  expect(screen.queryByRole('listbox')).toBeNull();
});

test('compact list opens in the open dialog that holds the field', () => {
  render(<dialog open><DeckPicker variant="compact" label="Deck" decks={decks} value="" onChange={vi.fn()} /></dialog>);
  fireEvent.focus(screen.getByRole('combobox', { name: 'Deck' }));
  expect(screen.getByRole('listbox').parentElement?.tagName).toBe('DIALOG');
});

test('the list flips above the field when there is no room below, within the viewport', () => {
  const rect = (top: number, left = 20, width = 200) => ({ top, bottom: top + 36, left, right: left + width, width, height: 36, x: left, y: top, toJSON: () => ({}) }) as DOMRect;
  const viewport = { width: 1000, height: 800 };
  expect(listPlacement(rect(100), viewport)).toMatchObject({ position: 'fixed', top: 140, maxHeight: 320, width: 340 });
  const up = listPlacement(rect(700), viewport);
  expect(up).toMatchObject({ bottom: 104 });
  expect(up.top).toBeUndefined();
  expect(listPlacement(rect(300, 20, 200), { width: 1000, height: 560 }).maxHeight).toBe(212);
  expect(listPlacement(rect(100, 900), viewport).left).toBe(1000 - 340 - 8);
});

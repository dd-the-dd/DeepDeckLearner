import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';

import DeckLibrary from './DeckLibrary';
import * as api from './api';
import type { DeckLibrary as LeagueLibrary, DeckWorkspaceSummary } from './api';
import { filterRows, libraryRows, NO_FILTERS, sortRows, tagSeries, tagState, keptKeyCards } from './deck-library';

vi.mock('./api', async (importOriginal) => ({
  ...await importOriginal<typeof import('./api')>(),
  tagDecks: vi.fn(async () => ({ tags: {} })), moveDecksToFolder: vi.fn(async () => ({ moved: 1 })),
  deleteDeckWorkspaces: vi.fn(async () => ({ deleted: [], refused: [] })), deleteLeagueDecks: vi.fn(async () => ({ deleted: [], refused: [] })),
  pullDecks: vi.fn(async () => ({ pulled: [], skipped: [] })), createDeckFolder: vi.fn(),
}));

const league: LeagueLibrary = {
  folders: [{ id: 'f-legacy', name: 'Legacy', parentId: null }, { id: 'f-storm', name: 'Storm', parentId: 'f-legacy' }],
  decks: [
    { id: 'L1', name: 'Ruby storm', format: 'legacy', colors: ['R', 'B'], folderId: 'f-storm', mainCardCount: 60, sideboardCardCount: 15, rating: { value: 31.2, games: 48 }, keyCards: [{ name: 'Medallion', imageUri: null }], tags: ['contender', 'combo'], localDeckId: 'localdeck-aaaaaaaaaaaa', localChanged: false, updatedAt: '2026-12-18T10:00:00Z' },
    { id: 'L2', name: 'Esper control', format: 'legacy', colors: ['W', 'U', 'B'], folderId: 'f-legacy', mainCardCount: 60, sideboardCardCount: 15, rating: { value: 27.9, games: 36 }, keyCards: [], tags: ['meta'], localDeckId: null, localChanged: false, updatedAt: '2026-12-17T10:00:00Z' },
    { id: 'L3', name: 'Tempo brew', format: 'legacy', colors: ['U'], folderId: 'f-legacy', mainCardCount: 60, sideboardCardCount: 15, rating: null, keyCards: [], tags: ['draft', 'contender'], localDeckId: null, localChanged: false, updatedAt: '2026-12-21T10:00:00Z' },
  ],
};
const workspaces = [
  { id: 'localdeck-aaaaaaaaaaaa', name: 'Ruby storm', format: 'legacy', version: 1, colors: ['R'], playableCardCount: 75, description: '', readyForPlay: true, workspace: true, sectionCounts: { main: 60, sideboard: 15 }, updatedAt: '2026-12-18', tags: ['contender'] },
  { id: 'localdeck-bbbbbbbbbbbb', name: 'Offline idea', format: 'commander', version: 1, colors: ['G'], playableCardCount: 100, description: '', readyForPlay: true, workspace: true, sectionCounts: { main: 99, commander: 1 }, updatedAt: '2026-12-19', tags: ['draft'], keyCards: ['Sol Ring'] },
] as DeckWorkspaceSummary[];

beforeEach(() => window.localStorage.clear());
afterEach(cleanup);

function renderLibrary(connected = true) {
  const props = { league, connected, workspaces, downloaded: [], onOpenLocal: vi.fn(), onOpenDownloaded: vi.fn(), onCreate: vi.fn(), onChanged: vi.fn(async () => undefined) };
  render(<DeckLibrary {...props} />);
  return props;
}

test('rows: the League leads, a linked copy is not listed twice, a deck never sent sits outside the League folders', () => {
  const { rows, folders } = libraryRows({ league, workspaces, downloaded: [] });
  expect(rows.map((row) => row.name)).toEqual(['Ruby storm', 'Esper control', 'Tempo brew', 'Offline idea']);
  expect(rows[0]).toMatchObject({ leagueId: 'L1', localId: 'localdeck-aaaaaaaaaaaa', here: true, main: 60, rating: 31.2 });
  expect(rows[3]).toMatchObject({ folderId: null, main: 100, side: 0, keyCards: [{ name: 'Sol Ring' }] });
  expect(folders.map((folder) => folder.name)).toEqual(['Legacy', 'Storm']);
  // Offline, the decks here are filed by format.
  expect(libraryRows({ league: null, workspaces, downloaded: [] }).folders.map((folder) => folder.name)).toEqual(['Commander', 'Legacy']);
});

const download = (id: string, deckId: string, name: string) => ({ id, deckId, name, format: 'legacy', version: 1, colors: [], playableCardCount: 75 });

test('a League deck also downloaded as a list is one deck; other downloads are shown on request', () => {
  const downloaded = [download('v-old', 'L1', 'Ruby storm'), download('v-other', 'X9', 'Someone else')];
  render(<DeckLibrary league={league} connected workspaces={workspaces} downloaded={downloaded} onOpenLocal={vi.fn()} onOpenDownloaded={vi.fn()} onCreate={vi.fn()} onChanged={vi.fn(async () => undefined)} />);
  expect(screen.getAllByRole('button', { name: /^Open folder/ }).map((item) => item.getAttribute('aria-label'))).toEqual(['Open folder Legacy, 2 decks']);
  expect(screen.queryByText('Someone else')).toBeNull();
  expect(screen.getByText(/1 downloaded deck not in your League library/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Show' }));
  expect(screen.getByText('Someone else')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('radio', { name: 'All decks' }));
  expect(screen.getAllByRole('button', { name: 'Ruby storm' })).toHaveLength(1);
});

test('while the League listing loads, the page says so instead of looking empty', () => {
  render(<DeckLibrary league={null} loading connected={false} workspaces={[]} downloaded={[]} onOpenLocal={vi.fn()} onOpenDownloaded={vi.fn()} onCreate={vi.fn()} onChanged={vi.fn(async () => undefined)} />);
  expect(screen.getByRole('status')).toHaveTextContent('Loading your League decks');
  expect(screen.queryByText(/Connect your League account/)).toBeNull();
  expect(screen.queryByText('Start with an idea')).toBeNull();
});

test('sorting, filters, tri-state tags and tag series', () => {
  const { rows, folders } = libraryRows({ league, workspaces, downloaded: [] });
  expect(sortRows(rows, 'rating', 'desc').map((row) => row.name).slice(0, 2)).toEqual(['Ruby storm', 'Esper control']);
  expect(sortRows(rows, 'name', 'asc')[0].name).toBe('Esper control');
  expect(filterRows(rows, '', { ...NO_FILTERS, folder: 'f-legacy' }, folders).map((row) => row.leagueId)).toEqual(['L1', 'L2', 'L3']);
  expect(filterRows(rows, 'medallion', NO_FILTERS).map((row) => row.name)).toEqual(['Ruby storm']);
  expect(filterRows(rows, '', { ...NO_FILTERS, here: 'no' }).map((row) => row.name)).toEqual(['Esper control', 'Tempo brew']);
  expect(tagState(rows.slice(0, 3), 'contender')).toBe('mixed');
  expect(tagState(rows.slice(1, 2), 'meta')).toBe('true');
  // Every meta and every contender deck, never a draft one.
  expect(tagSeries(rows, ['meta', 'contender']).map((row) => row.name)).toEqual(['Ruby storm', 'Esper control']);
  expect(tagSeries(rows, ['meta', 'contender'], 'all')).toEqual([]);
  expect(keptKeyCards(['A', 'Gone', 'Cmd', 'B', 'C'], [{ name: 'A', section: 'main' }, { name: 'B', section: 'main' }, { name: 'C', section: 'main' }, { name: 'Cmd', section: 'commander' }])).toEqual(['A', 'B', 'C']);
});

test('folders open, the selection bar tags the whole selection tri-state', async () => {
  renderLibrary();
  expect(screen.getByText('Tick decks or folders, then tag, move or delete them together. Click a deck to open it.')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /Open folder Legacy/ }));
  expect(screen.getByRole('button', { name: /Open folder Storm/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select Esper control' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select Tempo brew' }));
  expect(screen.getByText('2 decks selected')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Tags ▾' }));
  const menu = screen.getByRole('menu', { name: 'Tag 2 decks' });
  expect(within(menu).getByRole('menuitemcheckbox', { name: /contender/ })).toHaveAttribute('aria-checked', 'mixed');
  fireEvent.click(within(menu).getByRole('menuitemcheckbox', { name: /contender/ }));
  await waitFor(() => expect(api.tagDecks).toHaveBeenCalledWith({ leagueIds: ['L2', 'L3'], localIds: [], add: ['contender'], remove: [] }));
});

test('a click opens a deck: yours in the editor, copied here first if needed, another player\'s to read', async () => {
  const onOpenDownloaded = vi.fn(); const onOpenLocal = vi.fn();
  vi.mocked(api.pullDecks).mockResolvedValueOnce({ pulled: [{ id: 'L2', localDeckId: 'localdeck-cccccccccccc', name: 'Esper control' }], skipped: [] });
  const other = download('v-other', 'X9', 'Someone else');
  render(<DeckLibrary league={league} connected workspaces={workspaces} downloaded={[other]} onOpenLocal={onOpenLocal} onOpenDownloaded={onOpenDownloaded} onCreate={vi.fn()} onChanged={vi.fn(async () => undefined)} />);
  fireEvent.click(screen.getByRole('button', { name: 'Show' }));
  fireEvent.click(screen.getByText('Someone else').closest('li')!);
  expect(onOpenDownloaded).toHaveBeenCalledWith(other);
  fireEvent.click(screen.getByRole('radio', { name: 'All decks' }));
  fireEvent.click(screen.getByRole('button', { name: 'Ruby storm' }));
  expect(onOpenLocal).toHaveBeenLastCalledWith('localdeck-aaaaaaaaaaaa');
  fireEvent.click(screen.getByRole('button', { name: 'Esper control' }));
  await waitFor(() => expect(onOpenLocal).toHaveBeenLastCalledWith('localdeck-cccccccccccc'));
});

test('an open folder closes with a visible button', () => {
  renderLibrary();
  fireEvent.click(screen.getByRole('button', { name: /Open folder Legacy/ }));
  fireEvent.click(screen.getByRole('button', { name: /Open folder Storm/ }));
  fireEvent.click(screen.getByRole('button', { name: /Back to Legacy/ }));
  fireEvent.click(screen.getByRole('button', { name: /Close folder/ }));
  expect(screen.getByRole('button', { name: /Open folder Legacy/ })).toBeInTheDocument();
});

test('the stamp puts a tag on each deck clicked, takes it off on a second click, and undoes a failure', async () => {
  const props = renderLibrary();
  fireEvent.click(screen.getByRole('radio', { name: 'All decks' }));
  fireEvent.click(screen.getByRole('button', { name: 'Tag stamp ▾' }));
  fireEvent.click(within(screen.getByRole('dialog', { name: 'Choose the tag to stamp' })).getByRole('button', { name: 'meta' }));
  const deck = () => screen.getByRole('checkbox', { name: 'Stamp Ruby storm' });
  fireEvent.click(screen.getByRole('button', { name: 'Ruby storm' }));
  expect(deck()).toHaveAttribute('aria-checked', 'true');
  expect(props.onOpenLocal).not.toHaveBeenCalled();
  await waitFor(() => expect(api.tagDecks).toHaveBeenLastCalledWith({ leagueIds: ['L1'], localIds: [], add: ['meta'], remove: [] }));
  fireEvent.click(deck());
  await waitFor(() => expect(api.tagDecks).toHaveBeenLastCalledWith({ leagueIds: ['L1'], localIds: [], add: [], remove: ['meta'] }));
  vi.mocked(api.tagDecks).mockRejectedValueOnce(new Error('The League is unavailable.'));
  fireEvent.click(deck());
  expect(await screen.findByText(/Ruby storm was not tagged: The League is unavailable/)).toBeInTheDocument();
  expect(deck()).toHaveAttribute('aria-checked', 'false');
  fireEvent.click(screen.getByRole('button', { name: 'Done' }));
  await waitFor(() => expect(props.onChanged).toHaveBeenCalled());
  expect(screen.getByRole('checkbox', { name: 'Select Ruby storm' })).toBeInTheDocument();
});

test('every heading sorts the list and a second click reverses it; filters sit under the headings', () => {
  renderLibrary();
  fireEvent.click(screen.getByRole('radio', { name: 'All decks' }));
  fireEvent.click(screen.getByRole('radio', { name: 'List' }));
  const heading = screen.getByRole('button', { name: /^Rating/ });
  fireEvent.click(heading);
  const names = () => screen.getAllByRole('row').slice(2).map((row) => row.querySelector('.dl-cell-name')?.firstChild?.textContent);
  expect(names()[0]).toBe('Ruby storm');
  fireEvent.click(heading);
  expect(screen.getByRole('columnheader', { name: /Rating/ })).toHaveAttribute('aria-sort', 'ascending');
  fireEvent.change(screen.getByRole('combobox', { name: 'Filter by tag' }), { target: { value: 'meta' } });
  expect(names()).toEqual(['Esper control']);
});

test('move to a folder and delete after one confirmation', async () => {
  const props = renderLibrary();
  fireEvent.click(screen.getByRole('radio', { name: 'All decks' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select Ruby storm' }));
  fireEvent.click(screen.getByRole('button', { name: 'Move to ▾' }));
  fireEvent.click(within(screen.getByRole('menu', { name: 'Move to' })).getByRole('menuitem', { name: 'Legacy' }));
  await waitFor(() => expect(api.moveDecksToFolder).toHaveBeenCalledWith(['L1'], 'f-legacy', []));
  expect(props.onChanged).toHaveBeenCalled();
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select Ruby storm' }));
  fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
  const dialog = screen.getByRole('alertdialog', { name: 'Delete 1 deck?' });
  fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(api.deleteLeagueDecks).toHaveBeenCalledWith(['L1'], []));
  expect(api.deleteDeckWorkspaces).toHaveBeenCalledWith(['localdeck-aaaaaaaaaaaa']);
});

test('pull from the League by tag leaves draft decks out unless draft is ticked', async () => {
  renderLibrary();
  fireEvent.click(screen.getByRole('button', { name: 'Pull from League ▾' }));
  const dialog = screen.getByRole('dialog', { name: 'Pull decks by tag' });
  expect(within(dialog).getByRole('button', { name: 'Pull 2 decks' })).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole('button', { name: /draft/ }));
  fireEvent.click(within(dialog).getByRole('button', { name: 'Pull 3 decks' }));
  await waitFor(() => expect(api.pullDecks).toHaveBeenCalledWith({ tags: ['meta', 'contender', 'draft'], match: 'any' }));
});

test('offline, the decks here are filed by format and Move to is off', () => {
  renderLibrary(false);
  expect(screen.getByText(/Connect your League account/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /Open folder Commander/ }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select Offline idea' }));
  expect(screen.getByRole('button', { name: 'Move to ▾' })).toBeDisabled();
});

test('without a website sign-in, a deck is deleted only on this computer, with a warning', async () => {
  vi.mocked(api.deleteLeagueDecks).mockResolvedValueOnce({ deleted: [], refused: [{ id: 'L1', reason: 'Not deleted on the League.', signInRequired: true }] });
  vi.mocked(api.deleteDeckWorkspaces).mockResolvedValueOnce({ deleted: [{ id: 'localdeck-aaaaaaaaaaaa', name: 'Ruby storm' }], refused: [] });
  renderLibrary();
  fireEvent.click(screen.getByRole('radio', { name: 'All decks' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Select Ruby storm' }));
  fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
  fireEvent.click(within(screen.getByRole('alertdialog', { name: 'Delete 1 deck?' })).getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(api.deleteDeckWorkspaces).toHaveBeenCalledWith(['localdeck-aaaaaaaaaaaa']));
  expect(await screen.findByText(/Deleted only on this computer: Ruby storm\. The League copy is unchanged, because syncing with the League was not possible: you are not signed in/)).toBeInTheDocument();
});

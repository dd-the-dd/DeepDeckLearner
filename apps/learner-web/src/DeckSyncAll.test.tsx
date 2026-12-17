import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';

import DeckFolderBrowser from './DeckFolders';
import { DeckPlaybookPanel } from './DeckPlaybookStatus';
import DeckSyncAll from './DeckSyncAll';
import * as api from './api';
import type { DeckSummary, SyncAllPlan } from './api';

vi.mock('./api', async (importOriginal) => {
  const original = await importOriginal<typeof import('./api')>();
  return { ...original, loadSyncAllPlan: vi.fn(), applySyncAll: vi.fn(), loadDeckFolders: vi.fn(), loadDeckPlaybookStatus: vi.fn() };
});

const plan: SyncAllPlan = {
  items: [
    { key: 'ws-new', action: 'toLocal', name: 'Site Reanimator', workspaceId: 'ws-new' },
    { key: 'localdeck-aaaaaaaaaaaa', action: 'toLeague', name: 'Local Tempo', deckId: 'localdeck-aaaaaaaaaaaa' },
    { key: 'localdeck-bbbbbbbbbbbb', action: 'conflict', name: 'Both Sides', deckId: 'localdeck-bbbbbbbbbbbb', workspaceId: 'ws-2' },
    { key: 'localdeck-cccccccccccc', action: 'unchanged', name: 'Quiet', deckId: 'localdeck-cccccccccccc', workspaceId: 'ws-3' },
  ],
  counts: { toLocal: 1, toLeague: 1, conflict: 1, unchanged: 1, skip: 0 },
};

beforeEach(() => {
  vi.clearAllMocks();
  window.localStorage.clear();
  vi.mocked(api.loadDeckFolders).mockResolvedValue({ similarity: 0.8, formats: [] } as Awaited<ReturnType<typeof api.loadDeckFolders>>);
  vi.mocked(api.loadDeckPlaybookStatus).mockResolvedValue({ deckId: 'x', state: 'missing' } as Awaited<ReturnType<typeof api.loadDeckPlaybookStatus>>);
});
afterEach(cleanup);

test('sync all shows the server plan, writes nothing before confirmation, then sends the conflict choice', async () => {
  vi.mocked(api.loadSyncAllPlan).mockResolvedValue(plan);
  vi.mocked(api.applySyncAll).mockResolvedValue({ toLocal: [{ key: 'ws-new', name: 'Site Reanimator' }], toLeague: [{ key: 'localdeck-aaaaaaaaaaaa', name: 'Local Tempo' }, { key: 'localdeck-bbbbbbbbbbbb', name: 'Both Sides' }], skipped: [], failed: [] });
  const synced = vi.fn();
  render(<DeckSyncAll onSynced={synced} />);
  fireEvent.click(screen.getByRole('button', { name: /Sync all/ }));
  const summary = await screen.findByRole('dialog', { name: 'Sync all summary' });
  expect(within(summary).getByText(/1 to this computer · 1 to the League · 1 unchanged · 1 conflict/)).toBeInTheDocument();
  expect(within(summary).getByText('Site Reanimator')).toBeInTheDocument();
  expect(api.applySyncAll).not.toHaveBeenCalled();
  fireEvent.change(within(summary).getByLabelText('Keep which copy of Both Sides'), { target: { value: 'local' } });
  fireEvent.click(within(summary).getByRole('button', { name: 'Confirm sync' }));
  await waitFor(() => expect(api.applySyncAll).toHaveBeenCalledWith(plan, { 'localdeck-bbbbbbbbbbbb': 'local' }));
  expect(await screen.findByText(/1 copied to this computer · 2 copied to the League/)).toBeInTheDocument();
  expect(synced).toHaveBeenCalled();
});

test('cancelling the sync summary applies nothing', async () => {
  vi.mocked(api.loadSyncAllPlan).mockResolvedValue(plan);
  render(<DeckSyncAll onSynced={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: /Sync all/ }));
  fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(api.applySyncAll).not.toHaveBeenCalled();
});

const decks: DeckSummary[] = [
  { id: 'localdeck-aaaaaaaaaaaa', name: 'Imported Delver', format: 'legacy', version: 1, colors: ['U'], playableCardCount: 60, playbook: { offered: true, compiled: true } },
  { id: 'localdeck-bbbbbbbbbbbb', name: 'Local Burn', format: 'legacy', version: 1, colors: ['R'], playableCardCount: 60, playbook: { offered: true, compiled: false } },
  { id: 'localdeck-dddddddddddd', name: 'Atraxa', format: 'commander', version: 1, colors: ['W'], playableCardCount: 100, playbook: { offered: false } },
];

test('several decks are deleted after a confirmation that names them and keeps the site copy', async () => {
  const onDelete = vi.fn().mockResolvedValue({ deleted: [{ id: 'localdeck-aaaaaaaaaaaa', name: 'Imported Delver' }], refused: [{ id: 'localdeck-bbbbbbbbbbbb', reason: 'Unlink this deck from Burn pilot first.' }] });
  render(<DeckFolderBrowser decks={decks} busyId="" onOpen={vi.fn()} onCreate={vi.fn()} onDelete={onDelete} linkedIds={new Set(['localdeck-aaaaaaaaaaaa'])} />);
  fireEvent.click(screen.getByRole('button', { name: 'Select decks' }));
  fireEvent.click(screen.getByLabelText('Select Imported Delver'));
  fireEvent.click(screen.getByLabelText('Select Local Burn'));
  fireEvent.click(screen.getByRole('button', { name: 'Delete selected' }));
  const dialog = screen.getByRole('alertdialog', { name: /^Delete .*local decks?\?$/ });
  expect(within(dialog).getByText('Delete 2 local decks?')).toBeInTheDocument();
  expect(within(dialog).getByText(/copy on the League site is kept/)).toBeInTheDocument();
  expect(within(dialog).queryByRole('checkbox')).not.toBeInTheDocument();
  expect(onDelete).not.toHaveBeenCalled();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(onDelete).toHaveBeenCalledWith(['localdeck-aaaaaaaaaaaa', 'localdeck-bbbbbbbbbbbb'], { deleteSiteDrafts: false }));
  expect(await screen.findByText(/Local Burn kept: Unlink this deck/)).toBeInTheDocument();
});

test('deleting the League site drafts too is an unchecked choice and each deck reports its site draft', async () => {
  const onDelete = vi.fn().mockResolvedValue({ deleted: [
    { id: 'localdeck-aaaaaaaaaaaa', name: 'Imported Delver', site: { status: 'deleted' } },
    { id: 'localdeck-bbbbbbbbbbbb', name: 'Local Burn', site: { status: 'kept', reason: 'This deck is published on the League' } },
  ], refused: [] });
  render(<DeckFolderBrowser decks={decks} busyId="" onOpen={vi.fn()} onCreate={vi.fn()} onDelete={onDelete} siteSyncAvailable linkedIds={new Set(['localdeck-aaaaaaaaaaaa', 'localdeck-bbbbbbbbbbbb'])} />);
  fireEvent.click(screen.getByRole('button', { name: 'Select decks' }));
  fireEvent.click(screen.getByLabelText('Select Imported Delver'));
  fireEvent.click(screen.getByLabelText('Select Local Burn'));
  fireEvent.click(screen.getByRole('button', { name: 'Delete selected' }));
  const dialog = screen.getByRole('alertdialog', { name: /^Delete .*local decks?\?$/ });
  const box = within(dialog).getByRole('checkbox', { name: 'Also delete the draft on the League site' });
  expect(box).not.toBeChecked();
  fireEvent.click(box);
  expect(within(dialog).getByText(/A published deck stays published on the League/)).toBeInTheDocument();
  fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));
  await waitFor(() => expect(onDelete).toHaveBeenCalledWith(['localdeck-aaaaaaaaaaaa', 'localdeck-bbbbbbbbbbbb'], { deleteSiteDrafts: true }));
  expect(await screen.findByText('Imported Delver: site draft deleted')).toBeInTheDocument();
  expect(screen.getByText(/Local Burn: site draft kept \(This deck is published/)).toBeInTheDocument();
});

test('the site draft choice is not offered when no selected deck is linked', () => {
  render(<DeckFolderBrowser decks={decks} busyId="" onOpen={vi.fn()} onCreate={vi.fn()} onDelete={vi.fn()} siteSyncAvailable linkedIds={new Set()} />);
  fireEvent.click(screen.getByRole('button', { name: 'Select decks' }));
  fireEvent.click(screen.getByLabelText('Select Local Burn'));
  fireEvent.click(screen.getByRole('button', { name: 'Delete selected' }));
  expect(within(screen.getByRole('alertdialog', { name: /^Delete .*local decks?\?$/ })).queryByRole('checkbox')).not.toBeInTheDocument();
});

test('every Legacy and Commander deck shows its Playbook status', async () => {
  render(<DeckFolderBrowser decks={decks} busyId="" onOpen={vi.fn()} onCreate={vi.fn()} onDelete={vi.fn()} />);
  const tree = screen.getByRole('navigation', { name: 'Deck folders' });
  expect(within(tree).getAllByText('Playbook')).toHaveLength(2);
  cleanup();
  render(<DeckPlaybookPanel deckId="localdeck-dddddddddddd" format="commander" />);
  expect(await screen.findByLabelText('Deck playbook')).toBeInTheDocument();
  expect(api.loadDeckPlaybookStatus).toHaveBeenCalledWith('localdeck-dddddddddddd');
  cleanup();
  render(<DeckPlaybookPanel deckId="localdeck-aaaaaaaaaaaa" format="Legacy" />);
  expect(await screen.findByLabelText('Deck playbook')).toBeInTheDocument();
  expect(api.loadDeckPlaybookStatus).toHaveBeenCalledWith('localdeck-aaaaaaaaaaaa');
});

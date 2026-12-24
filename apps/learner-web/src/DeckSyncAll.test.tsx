import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';

import { DeckPlaybookPanel } from './DeckPlaybookStatus';
import DeckSyncAll from './DeckSyncAll';
import * as api from './api';
import type { SyncAllPlan } from './api';

vi.mock('./api', async (importOriginal) => {
  const original = await importOriginal<typeof import('./api')>();
  return { ...original, loadSyncAllPlan: vi.fn(), applySyncAll: vi.fn(), setSyncExcluded: vi.fn(), loadDeckFolders: vi.fn(), loadDeckPlaybookStatus: vi.fn() };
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
  vi.mocked(api.setSyncExcluded).mockResolvedValue(undefined);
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

test('an unchecked deck is remembered, left out of the sync, and comes back unchecked', async () => {
  const [site, local] = plan.items;
  vi.mocked(api.loadSyncAllPlan).mockResolvedValue({ ...plan, items: [{ ...site, excluded: true }, ...plan.items.slice(1)] });
  vi.mocked(api.applySyncAll).mockResolvedValue({ toLocal: [], toLeague: [], skipped: [], failed: [] });
  render(<DeckSyncAll onSynced={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: /Sync all/ }));
  // Unchecked at an earlier sync.
  expect(await screen.findByRole('checkbox', { name: 'Site Reanimator' })).not.toBeChecked();
  expect(screen.getByText(/0 to this computer · 1 to the League/)).toHaveTextContent('1 unchecked');
  fireEvent.click(screen.getByRole('checkbox', { name: 'Local Tempo' }));
  await waitFor(() => expect(api.setSyncExcluded).toHaveBeenCalledWith([expect.objectContaining({ key: local.key })], true));
  expect(screen.getByRole('button', { name: 'Confirm sync' })).toBeDisabled();
  fireEvent.click(screen.getByRole('checkbox', { name: 'Site Reanimator' }));
  fireEvent.click(screen.getByRole('button', { name: 'Confirm sync' }));
  await waitFor(() => expect(api.applySyncAll).toHaveBeenCalledOnce());
  const sent = vi.mocked(api.applySyncAll).mock.calls[0][0].items;
  expect(sent.filter((item) => item.excluded).map((item) => item.key)).toEqual([local.key]);
});

test('a choice that could not be saved is put back and explained', async () => {
  vi.mocked(api.loadSyncAllPlan).mockResolvedValue(plan);
  vi.mocked(api.setSyncExcluded).mockRejectedValue(new Error('The disk is full.'));
  render(<DeckSyncAll onSynced={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: /Sync all/ }));
  fireEvent.click(await screen.findByRole('checkbox', { name: 'Local Tempo' }));
  expect(await screen.findByText('The disk is full.')).toBeInTheDocument();
  expect(screen.getByRole('checkbox', { name: 'Local Tempo' })).toBeChecked();
});

test('cancelling the sync summary applies nothing', async () => {
  vi.mocked(api.loadSyncAllPlan).mockResolvedValue(plan);
  render(<DeckSyncAll onSynced={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: /Sync all/ }));
  fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(api.applySyncAll).not.toHaveBeenCalled();
});

test('a Legacy and a Commander deck show their Playbook panel', async () => {
  render(<DeckPlaybookPanel deckId="localdeck-dddddddddddd" format="commander" />);
  expect(await screen.findByLabelText('Deck playbook')).toBeInTheDocument();
  expect(api.loadDeckPlaybookStatus).toHaveBeenCalledWith('localdeck-dddddddddddd');
  cleanup();
  render(<DeckPlaybookPanel deckId="localdeck-aaaaaaaaaaaa" format="Legacy" />);
  expect(await screen.findByLabelText('Deck playbook')).toBeInTheDocument();
  expect(api.loadDeckPlaybookStatus).toHaveBeenCalledWith('localdeck-aaaaaaaaaaaa');
});

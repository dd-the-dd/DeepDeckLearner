import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import DeckWorkshop from './DeckWorkshop';
import * as api from './api';

const listing = {
  folders: [{ id: 'f1', name: 'Legacy', parentId: null }],
  decks: [{ id: 'd1', name: 'Merfolk', format: 'legacy', folderId: 'f1', tags: [], localDeckId: null, localChanged: false }],
} as unknown as api.DeckLibrary;
const account = (valid: boolean | null) => ({ configured: true, valid, reason: '' });
const page = (valid: boolean | null | undefined) => <DeckWorkshop downloaded={[]} revisionKey={0} onImported={async () => undefined} openAssistant={() => undefined} account={valid === undefined ? null : account(valid)} openSettings={() => undefined} />;

beforeEach(() => {
  window.localStorage.clear();
  vi.spyOn(api, 'loadDeckWorkspaces').mockResolvedValue([]);
  vi.spyOn(api, 'loadServerDeckWorkspaces').mockResolvedValue([]);
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it('keeps an opened folder on screen when the League does not answer an account check', async () => {
  const load = vi.spyOn(api, 'loadDeckLibrary').mockResolvedValue(listing);
  const view = render(page(true));
  fireEvent.click(await screen.findByRole('button', { name: /Open folder Legacy/ }));
  expect(screen.getByRole('button', { name: 'Merfolk' })).toBeTruthy();
  view.rerender(page(null));
  expect(screen.getByRole('button', { name: 'Merfolk' })).toBeTruthy();
  view.rerender(page(true));
  expect(screen.getByRole('button', { name: 'Merfolk' })).toBeTruthy();
  await waitFor(() => expect(load).toHaveBeenCalledTimes(2));
});

it('shows the last listing at once on the next visit, and forgets it when the key is refused', async () => {
  vi.spyOn(api, 'loadDeckLibrary').mockResolvedValueOnce(listing).mockReturnValue(new Promise(() => undefined));
  const first = render(page(true));
  await screen.findByRole('button', { name: /Open folder Legacy/ });
  first.unmount();
  const second = render(page(undefined));
  expect(screen.getByRole('button', { name: /Open folder Legacy/ })).toBeTruthy();
  expect(screen.queryByText(/Loading your League decks/)).toBeNull();
  second.rerender(page(false));
  await waitFor(() => expect(screen.queryByRole('button', { name: /Open folder Legacy/ })).toBeNull());
});

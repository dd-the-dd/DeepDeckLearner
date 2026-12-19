import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import type { Job, PositionFolder, ProgrammaticAgent } from './api';

const api = vi.hoisted(() => ({
  loadPositions: vi.fn(),
  browsePositionFolders: vi.fn(),
  setPositionsFolder: vi.fn(),
  startPosition: vi.fn(),
}));
vi.mock('./api', () => api);

import PositionLoader, { PositionBanner, turnLimitLabel } from './PositionLoader';

const agents = [
  { id: 'programmatic-aaaaaaaaaaaa', name: 'Tempo', format: 'legacy', revision: 2, tags: ['format-pilot'], decks: [{ id: 'd', name: 'Delver', format: 'legacy', version: 1 }] },
] as ProgrammaticAgent[];

// Hand-built positions only.
const folder: PositionFolder = {
  folder: 'D:\\positions',
  positions: [
    { file: 'broken.json', name: 'broken', error: 'This position file is not valid JSON.' },
    { file: 'lethal.json', name: 'Lethal on board', goal: 'Win this turn.', turnLimit: 1 },
    { file: 'race.json', name: 'Race', goal: 'Survive', turnLimit: 3 },
  ],
};

afterEach(cleanup);
beforeEach(() => {
  vi.clearAllMocks();
});

test('chooses the folder with the folder picker while none is set', async () => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value: function (this: HTMLDialogElement) { this.open = true; } });
  api.loadPositions.mockResolvedValue({ folder: null, positions: [] });
  api.browsePositionFolders.mockResolvedValue({ path: 'D:\\positions', parent: 'D:\\', positions: 3, folders: [] });
  api.setPositionsFolder.mockResolvedValue(folder);
  render(<PositionLoader agents={agents} engineUrl="http://127.0.0.1:8787" ready onStarted={vi.fn()} onBack={vi.fn()} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Browse…' }));
  expect(await screen.findByText('3 position files here')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Use this folder' }));
  await waitFor(() => expect(api.setPositionsFolder).toHaveBeenCalledWith('D:\\positions'));
  expect(await screen.findByText('Lethal on board')).toBeInTheDocument();
});

test('lists the positions with goal and turn limit and starts the chosen one', async () => {
  api.loadPositions.mockResolvedValue(folder);
  const job = { id: 'job', kind: 'playtest.table' } as Job;
  api.startPosition.mockResolvedValue(job);
  const onStarted = vi.fn();
  render(<PositionLoader agents={agents} engineUrl="http://127.0.0.1:8787" ready onStarted={onStarted} onBack={vi.fn()} />);
  expect(await screen.findByText('Win this turn. · Turn limit: This turn')).toBeInTheDocument();
  expect(screen.getByText('Survive · Turn limit: 3 turns')).toBeInTheDocument();
  expect(screen.getByRole('radio', { name: /broken/ })).toBeDisabled();
  expect(screen.getByText('This position file is not valid JSON.')).toBeInTheDocument();
  const start = screen.getByRole('button', { name: 'Start position' });
  expect(start).toBeDisabled();
  fireEvent.click(screen.getByRole('radio', { name: /Lethal on board/ }));
  // Seat 2 defaults to the latest general agent; seat 1 may become an agent too.
  expect(screen.getByLabelText('Seat 2 agent')).toHaveValue('programmatic-aaaaaaaaaaaa');
  fireEvent.click(start);
  await waitFor(() => expect(api.startPosition).toHaveBeenCalledWith(
    'lethal.json', [{ kind: 'human' }, { kind: 'agent', agent_id: 'programmatic-aaaaaaaaaaaa' }], 'http://127.0.0.1:8787'));
  expect(onStarted).toHaveBeenCalledWith(job);
});

test('the table banner shows the goal and the turn limit', () => {
  render(<PositionBanner position={{ file: 'lethal.json', name: 'Lethal on board', goal: 'Win this turn.', turnLimit: 2 }} />);
  expect(screen.getByRole('note', { name: 'Position goal' })).toHaveTextContent('Lethal on boardWin this turn.Turn limit: 2 turns');
  expect(turnLimitLabel(1)).toBe('This turn');
});

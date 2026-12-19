import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import type { Job, PositionFolder, ProgrammaticAgent } from './api';

const api = vi.hoisted(() => ({
  loadPositions: vi.fn(),
  browsePositionFolders: vi.fn(),
  setPositionsFolder: vi.fn(),
  startPosition: vi.fn(),
}));
vi.mock('./api', () => api);

import PositionLoader, { nextPosition, PositionBanner, turnLimitLabel } from './PositionLoader';

const agents = [
  { id: 'programmatic-aaaaaaaaaaaa', name: 'Tempo', format: 'legacy', revision: 2, tags: ['format-pilot'], decks: [{ id: 'd', name: 'Delver', format: 'legacy', version: 1 }] },
] as ProgrammaticAgent[];

// Hand-built positions only.
const folder: PositionFolder = {
  folder: 'D:\\positions',
  positions: [
    { file: 'broken.json', name: 'broken', error: 'This position file is not valid JSON.' },
    { file: 'lethal.json', name: 'Lethal on board', goal: 'Win this turn.', turnLimit: 1, players: [{ name: 'Me', life: 3 }, { name: 'Them', life: 5 }], solved: { player: 2, agent: 0 } },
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

test('lists the positions in a table and starts the chosen one', async () => {
  api.loadPositions.mockResolvedValue(folder);
  const job = { id: 'job', kind: 'playtest.table' } as Job;
  api.startPosition.mockResolvedValue(job);
  const onStarted = vi.fn();
  render(<PositionLoader agents={agents} engineUrl="http://127.0.0.1:8787" ready onStarted={onStarted} onBack={vi.fn()} />);
  const lethal = (await screen.findByRole('radio', { name: 'Lethal on board' })).closest('tr')!;
  expect(lethal).toHaveTextContent('Win this turn.');
  expect(lethal).toHaveTextContent('This turn');
  expect(lethal).toHaveTextContent('Me 3');
  expect(within(lethal).getByRole('img', { name: 'Solved by you 2×' })).toBeInTheDocument();
  expect(screen.getByText('2 positions · 1 solved')).toBeInTheDocument();
  // An invalid file stays listed, with its reason, and cannot be chosen.
  expect(screen.getByText('Cannot be used: This position file is not valid JSON.')).toBeInTheDocument();
  expect(screen.queryByRole('radio', { name: 'broken' })).toBeNull();
  const start = screen.getByRole('button', { name: 'Start position' });
  expect(start).toBeDisabled();
  expect(screen.getByText('Choose a position above.')).toBeInTheDocument();
  fireEvent.click(lethal);
  // Seat 2 defaults to the latest general agent; seat 1 may become an agent too.
  expect(screen.getByLabelText('Seat 2 agent')).toHaveValue('programmatic-aaaaaaaaaaaa');
  fireEvent.click(start);
  await waitFor(() => expect(api.startPosition).toHaveBeenCalledWith(
    'lethal.json', [{ kind: 'human' }, { kind: 'agent', agent_id: 'programmatic-aaaaaaaaaaaa' }], 'http://127.0.0.1:8787'));
  expect(onStarted).toHaveBeenCalledWith(job);
});

test('says why Start is disabled while the engine is not ready', async () => {
  api.loadPositions.mockResolvedValue(folder);
  render(<PositionLoader agents={agents} engineUrl="http://127.0.0.1:8787" ready={false} onStarted={vi.fn()} onBack={vi.fn()} />);
  fireEvent.click(await screen.findByRole('radio', { name: 'Race' }));
  expect(screen.getByText('Start the game engine from Play a game first.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Start position' })).toBeDisabled();
});

test('an empty folder says so', async () => {
  api.loadPositions.mockResolvedValue({ folder: 'D:\\empty', positions: [] });
  render(<PositionLoader agents={agents} engineUrl="http://127.0.0.1:8787" ready onStarted={vi.fn()} onBack={vi.fn()} />);
  expect(await screen.findByText('No position in this folder')).toBeInTheDocument();
});

test('the table banner shows the goal and the turn limit', () => {
  render(<PositionBanner position={{ file: 'lethal.json', name: 'Lethal on board', goal: 'Win this turn.', turnLimit: 2 }} />);
  expect(screen.getByRole('region', { name: 'Position goal' })).toHaveTextContent('Lethal on board · Win this turn. · Turn limit: 2 turns');
  expect(screen.queryByRole('button', { name: /Replay/ })).toBeNull();
  expect(turnLimitLabel(1)).toBe('This turn');
});

const seats = [{ kind: 'human' as const, playerId: 'p1' }, { kind: 'agent' as const, agent_id: 'programmatic-aaaaaaaaaaaa', playerId: 'p2' }];
const lethal = folder.positions[1];

test('Replay starts the same position with the same seats, and the end says it was solved', async () => {
  api.loadPositions.mockResolvedValue(folder);
  const job = { id: 'again', kind: 'playtest.table' } as Job;
  api.startPosition.mockResolvedValue(job);
  const onStarted = vi.fn();
  render(<PositionBanner position={lethal} seats={seats} engineUrl="http://e" finished winner="p1" onStarted={onStarted} />);
  expect(screen.getByRole('region', { name: 'Position goal' })).toHaveTextContent('Solved');
  fireEvent.click(screen.getByRole('button', { name: 'Replay' }));
  await waitFor(() => expect(api.startPosition).toHaveBeenCalledWith(
    'lethal.json', [{ kind: 'human' }, { kind: 'agent', agent_id: 'programmatic-aaaaaaaaaaaa' }], 'http://e'));
  expect(onStarted).toHaveBeenCalledWith(job);
});

test('Next opens the next valid position, and is disabled on the last one', async () => {
  api.loadPositions.mockResolvedValue(folder);
  api.startPosition.mockResolvedValue({ id: 'next', kind: 'playtest.table' } as Job);
  const { unmount } = render(<PositionBanner position={lethal} seats={seats} engineUrl="http://e" finished winner="p2" onStarted={vi.fn()} />);
  expect(screen.getByRole('region', { name: 'Position goal' })).toHaveTextContent('Not solved');
  const next = screen.getByRole('button', { name: 'Next →' });
  await waitFor(() => expect(next).toBeEnabled());
  fireEvent.click(next);
  await waitFor(() => expect(api.startPosition).toHaveBeenCalledWith('race.json', expect.any(Array), 'http://e'));
  unmount();
  render(<PositionBanner position={folder.positions[2]} seats={seats} engineUrl="http://e" onStarted={vi.fn()} />);
  await waitFor(() => expect(api.loadPositions).toHaveBeenCalledTimes(2));
  expect(screen.getByRole('button', { name: 'Next →' })).toBeDisabled();
  expect(nextPosition(folder.positions, 'race.json')).toBeUndefined();
});

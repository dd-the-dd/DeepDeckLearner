import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import * as api from './api';
import type { MatchContextResponse, SavedReplay } from './api';
import { MATCH_CONTEXT_DELAYS, buildMatchContext, liveSeats, replaySeats, useMatchContext, type MatchSeat } from './matchContext';

vi.mock('./api', async (original) => ({ ...await original<typeof import('./api')>(), loadMatchContext: vi.fn() }));

const deck = (id: string, name: string) => ({
  deckVersionId: id, deckName: name, archetype: null, colors: ['R'],
  main: [{ name: 'Goblin Guide', count: 4, imageUrl: '/api/scryfall-images/a.jpg', tone: 'good' as const, rank: 1 }],
  sideboard: [], top: [{ name: 'Goblin Guide', imageUrl: '/api/scryfall-images/a.jpg', reason: 'Carries 33% of the plan online by turn 4' }],
  plans: [{ id: 'line-1', label: 'Beats', kind: 'clock', typicalTurn: 3, share: 1, pieces: ['Goblin Guide'] }],
  answers: [],
});
const response = (status: MatchContextResponse['status'] = 'ready'): MatchContextResponse => ({
  status,
  decks: { aggro: deck('aggro', 'Aggro'), reanimator: deck('reanimator', 'Reanimator') },
  favourite: { deckVersionId: 'reanimator', winRate: 0.62, samples: 40, source: 'results' },
  event: null,
});
const seats: MatchSeat[] = [
  { playerId: 'batch-seat-1', deckVersionId: 'aggro', pilot: { label: 'IA v12', kind: 'ai' } },
  { playerId: 'local-human', deckVersionId: 'reanimator', pilot: null },
];

beforeEach(() => { vi.mocked(api.loadMatchContext).mockReset(); });
afterEach(() => { vi.useRealTimers(); });

test('replay seats come from the recorded participants, else from the first frame in deck order', () => {
  const recorded = { id: 'r', frames: [], metadata: { participants: [
    { name: 'IA v12', kind: 'agent', playerId: 'batch-seat-1', deckId: 'aggro' },
    { name: 'Bea', kind: 'human', playerId: 'local-human', deckId: 'reanimator' },
  ] } } as unknown as SavedReplay;
  expect(replaySeats(recorded, [])).toEqual([
    { playerId: 'batch-seat-1', deckVersionId: 'aggro', pilot: { label: 'IA v12', kind: 'ai' } },
    { playerId: 'local-human', deckVersionId: 'reanimator', pilot: { label: 'Bea', kind: 'human' } },
  ]);
  const older = { id: 'r', metadata: {}, frames: [{ state: { players: [{ id: 'p1' }, { id: 'p2' }] } }] } as unknown as SavedReplay;
  expect(replaySeats(older, ['aggro', 'reanimator']).map(seat => [seat.playerId, seat.deckVersionId])).toEqual([['p1', 'aggro'], ['p2', 'reanimator']]);
  expect(replaySeats(older, ['aggro'])).toHaveLength(1);
});

test('live seats pair the job decks with the session players in seat order', () => {
  expect(liveSeats({ deckVersionIds: ['aggro', 'reanimator'], participantNames: ['IA v12', 'Bea'], humanPlayerIds: ['local-human'] }, ['batch-seat-1', 'local-human'])).toEqual([
    { playerId: 'batch-seat-1', deckVersionId: 'aggro', pilot: { label: 'IA v12', kind: 'ai' } },
    { playerId: 'local-human', deckVersionId: 'reanimator', pilot: { label: 'Bea', kind: 'human' } },
  ]);
  expect(liveSeats({ deckVersionIds: ['aggro'] }, [])).toEqual([]);
});

test('the context is keyed by player id, with the favourite seat and the event seats', () => {
  const context = buildMatchContext({ ...response(), event: { label: 'Legacy Challenge', stage: 'Grand final', score: '1-0', seats: [
    { deckVersionId: 'aggro', pilot: { label: 'Alpha', kind: 'ai' }, record: { wins: 3, losses: 1, draws: 1 }, rank: 2 },
    { deckVersionId: 'reanimator', pilot: null, record: null },
  ] } }, seats);
  expect(Object.keys(context!.players)).toEqual(['batch-seat-1', 'local-human']);
  expect(context!.players['batch-seat-1']).toMatchObject({ deckName: 'Aggro', pilot: { label: 'Alpha', kind: 'ai' }, record: { wins: 3, losses: 1, draws: 1 }, rank: 2, rating: null });
  expect(context!.players['local-human'].pilot).toEqual({ label: 'AI', kind: 'ai' });
  expect(context!.favourite).toEqual({ playerId: 'local-human', winRate: 0.62, samples: 40, source: 'results' });
  expect(context!.event).toEqual({ label: 'Legacy Challenge', stage: 'Grand final', score: '1-0' });
  expect(buildMatchContext(null, seats)).toBeNull();
  expect(buildMatchContext(response(), [])).toBeNull();
  const mirror = buildMatchContext({ ...response(), favourite: { deckVersionId: 'aggro', winRate: 0.5, samples: 1, source: 'estimate' } },
    [{ ...seats[0] }, { ...seats[1], deckVersionId: 'aggro' }]);
  expect(mirror!.favourite).toBeNull();
});

test('a pending context is polled with backoff until ready, then polling stops', async () => {
  vi.useFakeTimers();
  vi.mocked(api.loadMatchContext)
    .mockResolvedValueOnce(response('pending'))
    .mockResolvedValueOnce(response('pending'))
    .mockResolvedValueOnce(response('ready'));
  const { result } = renderHook(() => useMatchContext(seats));
  await act(async () => { await Promise.resolve(); });
  expect(result.current?.status).toBe('pending');
  expect(api.loadMatchContext).toHaveBeenCalledTimes(1);
  expect(vi.mocked(api.loadMatchContext).mock.calls[0][0]).toEqual(['aggro', 'reanimator']);
  await act(async () => { await vi.advanceTimersByTimeAsync(MATCH_CONTEXT_DELAYS[0] - 1); });
  expect(api.loadMatchContext).toHaveBeenCalledTimes(1);
  await act(async () => { await vi.advanceTimersByTimeAsync(1); });
  expect(api.loadMatchContext).toHaveBeenCalledTimes(2);
  await act(async () => { await vi.advanceTimersByTimeAsync(MATCH_CONTEXT_DELAYS[1]); });
  expect(api.loadMatchContext).toHaveBeenCalledTimes(3);
  expect(result.current?.status).toBe('ready');
  expect(result.current?.players['batch-seat-1'].top[0].name).toBe('Goblin Guide');
  await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
  expect(api.loadMatchContext).toHaveBeenCalledTimes(3);
});

test('polling stops on unmount and gives up after repeated failures', async () => {
  vi.useFakeTimers();
  vi.mocked(api.loadMatchContext).mockResolvedValue(response('pending'));
  const pending = renderHook(() => useMatchContext(seats));
  await act(async () => { await Promise.resolve(); });
  pending.unmount();
  await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
  expect(api.loadMatchContext).toHaveBeenCalledTimes(1);

  vi.mocked(api.loadMatchContext).mockReset().mockRejectedValue(new Error('offline'));
  const failing = renderHook(() => useMatchContext(seats));
  await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
  expect(api.loadMatchContext).toHaveBeenCalledTimes(3);
  expect(failing.result.current).toBeNull();
});

test('no decks, no request', async () => {
  const { result } = renderHook(() => useMatchContext([]));
  await act(async () => { await Promise.resolve(); });
  expect(api.loadMatchContext).not.toHaveBeenCalled();
  expect(result.current).toBeNull();
});

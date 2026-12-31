import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useEffect } from 'react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import LiveMatchViewer, { nextTournamentJob } from './LiveMatchViewer';
import * as api from './api';
import type { Job, LocalCompetition } from './api';
const rendererState = vi.hoisted(() => ({fail: false, mounts: 0}));

vi.mock('./api', async (original) => ({ ...await original<typeof import('./api')>(), loadJob: vi.fn(), loadLocalCompetition: vi.fn(), stopJob: vi.fn() }));
vi.mock('./LocalPixiRenderer', () => ({ default: function Table({ view, mode, onAction, playbackControls, live }: { live?: unknown; view: { sessionId: string; revision:number; decision: unknown }; mode: string; onAction: (id: string) => void; playbackControls?: import('react').ReactNode }) {
  if (rendererState.fail) throw new Error('Fixture projection failure');
  useEffect(() => { rendererState.mounts += 1; }, []);
  return <div>{playbackControls}<span>Table {view.sessionId}</span><span>Frame {view.revision}</span><span>Decision {view.decision === null ? 'removed' : 'actionable'}</span><span>Mode {mode}</span><span data-testid="live">{JSON.stringify(live ?? null)}</span><button type="button" onClick={() => onAction('not-allowed')}>Simulated action</button></div>;
} }));
const job = { id: 'live-batch', kind: 'playtest.batch', label: 'AI batch', status: 'running', details: { sessionId: 'game-session:1', sessionStatus: 'playing', currentMatchIndex: 1, completed: 0, total: 3, engineUrl: 'http://127.0.0.1:8787', deckNames: ['Tempo', 'Combo'] } } as Job;

beforeEach(() => {
  vi.clearAllMocks();
  rendererState.fail = false;
  rendererState.mounts = 0;
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value: function (this: HTMLDialogElement) { this.open = true; } });
  vi.mocked(api.loadJob).mockResolvedValue(job);
  vi.stubGlobal('fetch', vi.fn(async (url: string) => ({ ok: true, status: 200, json: async () => ({ sessionId: url.split('/').at(-1), revision: 1, decision: { id: 'ai-decision', options: [{ id: 'cast' }] }, state: { turnNumber: 1, players: [] } }) })));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); vi.restoreAllMocks(); });

test('a Pixi failure stays inside the live viewer; retry and back never restart gameplay', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
  rendererState.fail = true;
  const close = vi.fn();
  render(<LiveMatchViewer initialJob={job} onClose={close} />);
  expect(await screen.findByRole('button', {name:'Retry live display'})).toBeVisible();
  expect(screen.getByRole('button', {name:/Back to app/})).toBeVisible();
  rendererState.fail = false;
  fireEvent.click(screen.getByRole('button', {name:'Retry live display'}));
  expect(await screen.findByText('Table game-session:1')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name:/Back to app/}));
  expect(close).toHaveBeenCalledOnce();
  expect(api.stopJob).not.toHaveBeenCalled();
  expect(vi.mocked(fetch).mock.calls.every(call => !call[1]?.method || call[1].method === 'GET')).toBe(true);
});

test('live viewer is read-only and leaving never stops or deletes a match', async () => {
  const close = vi.fn();
  render(<LiveMatchViewer initialJob={job} onClose={close} />);
  await screen.findByText('Table game-session:1');
  expect(screen.getByText('Decision removed')).toBeVisible();
  expect(screen.getByText('Mode replay')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Simulated action' }));
  fireEvent.click(screen.getByRole('button', { name: /Back to app/ }));
  expect(close).toHaveBeenCalledOnce();
  expect(api.stopJob).not.toHaveBeenCalled();
  expect(vi.mocked(fetch).mock.calls.every((call) => !call[1]?.method || call[1].method === 'GET')).toBe(true);
});

test('an open viewer follows the next match in the same batch automatically', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  render(<LiveMatchViewer initialJob={job} onClose={vi.fn()} />);
  await screen.findByText('Table game-session:1');
  vi.mocked(api.loadJob).mockResolvedValue({ ...job, details: { ...job.details, sessionId: 'game-session:2', currentMatchIndex: 2, completed: 1 } });
  await act(async () => { await vi.advanceTimersByTimeAsync(1500); });
  await screen.findByText('Table game-session:2');
  expect(screen.getByText('1/3 completed')).toBeVisible();
  expect(screen.queryByText('Table game-session:1')).toBeNull();
});

test('a deleted session between matches is waiting, not a fake failed batch', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => ({ status: 404, ok: false })));
  render(<LiveMatchViewer initialJob={job} onClose={vi.fn()} />);
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Waiting for the next one'));
  expect(screen.queryByRole('alert')).toBeNull();
  expect(api.stopJob).not.toHaveBeenCalled();
});

test('viewer refuses remote engines instead of reading an untrusted destination', async () => {
  vi.mocked(api.loadJob).mockResolvedValue({ ...job, details: { ...job.details, engineUrl: 'https://other.test' } });
  render(<LiveMatchViewer initialJob={job} onClose={vi.fn()} />);
  await screen.findByRole('alert');
  expect(fetch).not.toHaveBeenCalled();
});

test('joins at the latest frame then buffers, pauses and paces fast AI actions without changing play', async () => {
  vi.useFakeTimers({shouldAdvanceTime:true});
  const calls:string[]=[];
  vi.stubGlobal('fetch',vi.fn(async (url:string) => {
    calls.push(url);
    const sequences = url.endsWith('/spectator') ? [40] : url.endsWith('/40') ? [41,42,43] : [];
    return {ok:true,status:200,json:async()=>({frames:sequences.map(sequence=>({sequence,revision:sequence,state:{turnNumber:sequence,players:[]},decision:{id:'private-action'}})),hasMore:false})};
  }));
  render(<LiveMatchViewer initialJob={job} onClose={vi.fn()} />);
  await screen.findByText('Frame 40');
  expect(calls[0]).toMatch(/\/spectator$/);
  fireEvent.click(screen.getByRole('button',{name:'Pause viewing'}));
  await act(async()=>{await vi.advanceTimersByTimeAsync(850);});
  expect(screen.getByText('3 actions buffered')).toBeVisible();
  expect(screen.getByText('Frame 40')).toBeVisible();
  fireEvent.click(screen.getByRole('button',{name:'Resume viewing'}));
  await act(async()=>{await vi.advanceTimersByTimeAsync(710);});
  expect(screen.getByText('Frame 41')).toBeVisible();
  expect(screen.getByText('2 actions buffered')).toBeVisible();
  vi.mocked(api.loadJob).mockResolvedValue({...job,status:'completed'});
  await act(async()=>{await vi.advanceTimersByTimeAsync(1500);});
  expect(screen.getByText('Frame 43')).toBeVisible();
  expect(screen.getByText('0 actions buffered')).toBeVisible();
  expect(screen.getByText('Decision removed')).toBeVisible();
  expect(api.stopJob).not.toHaveBeenCalled();
});

test('always says who the Engine waits for, with how far behind the table is, except while paused', async () => {
  vi.useFakeTimers({shouldAdvanceTime:true});
  const activity = {phase:'computing',startedAtUnixMs:7,elapsedMs:900};
  vi.stubGlobal('fetch',vi.fn(async (url:string) => {
    const sequences = url.endsWith('/spectator') ? [40] : url.endsWith('/40') ? [41,42] : [];
    return {ok:true,status:200,json:async()=>({activity,frames:sequences.map(sequence=>({sequence,revision:sequence,state:{turnNumber:sequence,players:[]}})),hasMore:false})};
  }));
  render(<LiveMatchViewer initialJob={job} onClose={vi.fn()} />);
  await screen.findByText('Frame 40');
  const live = () => JSON.parse(screen.getByTestId('live').textContent ?? 'null');
  expect(live()).toMatchObject({activity});
  fireEvent.click(screen.getByRole('button',{name:'Pause viewing'}));
  expect(live()).toBeNull();
  await act(async()=>{await vi.advanceTimersByTimeAsync(850);});
  fireEvent.click(screen.getByRole('button',{name:'Resume viewing'}));
  expect(screen.getByText('2 actions buffered')).toBeVisible();
  expect(live()).toMatchObject({activity, behind: 2});
  await act(async()=>{await vi.advanceTimersByTimeAsync(1500);});
  expect(screen.getByText('Frame 42')).toBeVisible();
  expect(live()).toMatchObject({activity, behind: 0});
  vi.mocked(api.loadJob).mockResolvedValue({...job,status:'completed'});
  await act(async()=>{await vi.advanceTimersByTimeAsync(800);});
  expect(live()).toBeNull();
});

test('watch dock controls: summary, speed radios with arrow keys, and jump to live all still drive playback', async () => {
  vi.useFakeTimers({shouldAdvanceTime:true});
  vi.stubGlobal('fetch',vi.fn(async (url:string) => {
    const sequences = url.endsWith('/spectator') ? [40] : url.endsWith('/40') ? [41,42,43,44] : [];
    return {ok:true,status:200,json:async()=>({frames:sequences.map(sequence=>({sequence,revision:sequence,state:{turnNumber:sequence,players:[]}})),hasMore:false})};
  }));
  render(<LiveMatchViewer initialJob={job} onClose={vi.fn()} />);
  await screen.findByText('Frame 40');
  fireEvent.click(screen.getByRole('button',{name:'Pause viewing'}));
  await act(async()=>{await vi.advanceTimersByTimeAsync(850);});
  expect(screen.getByText('Paused · 1× · 4 buffered')).toBeInTheDocument();
  const speed = screen.getByRole('radiogroup',{name:'Live playback speed'});
  expect(screen.getByRole('radio',{name:'1×'})).toHaveAttribute('aria-checked','true');
  fireEvent.keyDown(speed,{key:'ArrowRight'});
  expect(screen.getByRole('radio',{name:'2×'})).toHaveAttribute('aria-checked','true');
  expect(screen.getByRole('radio',{name:'2×'})).toHaveFocus();
  fireEvent.click(screen.getByRole('radio',{name:'4×'}));
  expect(screen.getByRole('radio',{name:'4×'})).toHaveAttribute('aria-checked','true');
  expect(screen.getByRole('radio',{name:'1×'})).toHaveAttribute('tabindex','-1');
  fireEvent.click(screen.getByRole('button',{name:'Resume viewing'}));
  // 4× paces one buffered action every 175 ms.
  await act(async()=>{await vi.advanceTimersByTimeAsync(190);});
  expect(screen.getByText('Frame 41')).toBeVisible();
  expect(screen.getByText('Live · 4× · 3 buffered')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button',{name:'Jump to live'}));
  expect(screen.getByText('Frame 44')).toBeVisible();
  expect(screen.getByText('0 actions buffered')).toBeVisible();
  expect(screen.getByRole('button',{name:'Jump to live'})).toBeDisabled();
});

test('a match streamed to its last frame is not downloaded again from the saved replay', async () => {
  vi.useFakeTimers({shouldAdvanceTime:true});
  const calls:string[]=[];
  const batch = {...job, details: {...job.details, batchId: 'b1', agents: ['programmatic-a']}} as Job;
  vi.mocked(api.loadJob).mockResolvedValue(batch);
  vi.stubGlobal('fetch',vi.fn(async (url:string) => {
    calls.push(url);
    const sequences = url.endsWith('/spectator') ? [40] : url.endsWith('/40') ? [41] : [];
    return {ok:true,status:200,json:async()=>({frames:sequences.map(sequence=>({sequence,revision:sequence,state:{turnNumber:sequence,players:[],...(sequence === 41 ? {status:'complete',outcome:{winner:'p1'}} : {})}})),hasMore:false})};
  }));
  render(<LiveMatchViewer initialJob={batch} onClose={vi.fn()} />);
  await screen.findByText('Frame 40');
  await act(async()=>{await vi.advanceTimersByTimeAsync(800);});
  vi.mocked(api.loadJob).mockResolvedValue({...batch,status:'completed',details:{...batch.details,completed:1}} as Job);
  await act(async()=>{await vi.advanceTimersByTimeAsync(1600);});
  expect(screen.getByText(/Session finished/)).toBeVisible();
  expect(calls.filter(url => url.includes('/replays/'))).toEqual([]);
});

test('joining a game that already finished shows its saved replay, not an empty table', async () => {
  const calls: string[] = [];
  // The job still reads "running" (its last state could not be saved) but its only game is over.
  const finished = {...job, details: {...job.details, batchId: 'e5dbfa67fcca484c', agents: ['programmatic-izzet'], sessionStatus: 'finished', completed: 1, total: 1}} as Job;
  vi.mocked(api.loadJob).mockResolvedValue(finished);
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    calls.push(url);
    if (url.includes('/replays/')) return {ok: true, status: 200, json: async () => ({id: 'batch-e5dbfa67fcca484c-0001', frames: [1, 2].map(sequence => ({spectatorSequence: sequence, state: {turnNumber: sequence, players: []}}))})};
    return {ok: false, status: 404, json: async () => ({})};
  }));
  render(<LiveMatchViewer initialJob={finished} onClose={vi.fn()} />);
  expect(await screen.findByText(/Table saved-game-1/)).toBeVisible();
  expect(calls).toContain('/api/v1/models/programmatic-izzet/replays/batch-e5dbfa67fcca484c-0001');
  expect(await screen.findByText(/showing its saved replay/)).toBeVisible();
  expect(calls.some(url => url.includes('/game/sessions/'))).toBe(false);
});

const match = (id: string, status: string, jobId?: string, players = ['p1', 'p2']) => ({ id, status, jobId, players });
const tournament = (matches: unknown[], entrants = [{ id: 'p1', kind: 'agent' }, { id: 'p2', kind: 'agent' }, { id: 'me', kind: 'human' }]) => ({ id: 'cup', status: 'running', entrants, matches }) as unknown as LocalCompetition;

test('the next tournament job is the same match first, then another one, never a human match', () => {
  const watched = { jobId: 'game-1', matchId: 'm1' };
  expect(nextTournamentJob(tournament([match('m1', 'playing', 'game-2'), match('m2', 'playing', 'other')]), watched)).toEqual({ jobId: 'game-2', sameMatch: true });
  expect(nextTournamentJob(tournament([match('m1', 'done', 'game-1'), match('m2', 'playing', 'other')]), watched)).toEqual({ jobId: 'other', sameMatch: true });
  expect(nextTournamentJob(tournament([match('m1', 'ready'), match('m2', 'playing', 'other')]), watched)).toEqual({ jobId: 'other', sameMatch: false });
  expect(nextTournamentJob(tournament([match('m1', 'done'), match('m2', 'playing', 'mine', ['me', 'p2'])]), watched).jobId).toBeNull();
});

test('a tournament viewer moves on to the next match when the watched one ends', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const details = { ...job.details, competitionId: 'cup', competitionMatchId: 'm1', completed: 0, total: 1 };
  const second = { ...job, id: 'second', details: { ...details, competitionMatchId: 'm2', sessionId: 'game-session:9' } } as Job;
  let first = { ...job, details } as Job;
  vi.mocked(api.loadJob).mockImplementation(async (id) => id === 'second' ? second : first);
  vi.mocked(api.loadLocalCompetition).mockResolvedValue(tournament([match('m1', 'done', job.id), match('m2', 'playing', 'second')]));
  const follow = vi.fn();
  render(<LiveMatchViewer initialJob={first} onClose={vi.fn()} onFollow={follow} />);
  await screen.findByText('Table game-session:1');
  first = { ...first, status: 'completed' } as Job;
  // One step per stage: the match ends, the viewer follows, the new table loads.
  for (const ms of [1500, 5000, 1500, 1500]) await act(async () => { await vi.advanceTimersByTimeAsync(ms); });
  await screen.findByText('Table game-session:9');
  expect(follow).toHaveBeenCalledExactlyOnceWith(second);
});

test.each([2, 4])('%i agents preparing one after the other show one loading screen, then one table', async (count) => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  const seats = Array.from({ length: count }, (_, index) => index);
  const waiting = (ready: number) => ({ ...job, details: { ...job.details, playerIds: seats.map(String), deckNames: seats.map(seat => `Deck ${seat}`), participantNames: seats.map(seat => `Player name ${seat}`), preparation: { pending: count - ready, ready, startedAtUnixMs: 1 } } }) as Job;
  // Each agent that is ready keeps its hand: the Engine publishes a frame, which must not open the table.
  let ready = 0;
  vi.stubGlobal('fetch', vi.fn(async (url: string) => ({ ok: true, status: 200, json: async () => url.includes('/spectator')
    ? { frames: Array.from({ length: ready + 1 }, (_, index) => ({ sequence: index + 1, state: { turnNumber: 1, players: [] } })) }
    : { decks: {}, cards: [] } })));
  vi.mocked(api.loadJob).mockImplementation(async () => waiting(ready));
  render(<LiveMatchViewer initialJob={waiting(0)} onClose={() => {}} />);
  for (; ready < count; ready += 1) {
    for (let step = 0; step < 8; step += 1) {
      await act(async () => { await vi.advanceTimersByTimeAsync(300); });
      expect(screen.getByText('The agents are preparing for the game')).toBeVisible();
      expect(rendererState.mounts).toBe(0);
    }
    expect(screen.getByText(`Preparing player ${ready + 1} of ${count}`)).toBeVisible();
  }
  for (const seat of seats) expect(screen.getByText(`Player name ${seat}`)).toBeVisible();
  await act(async () => { await vi.advanceTimersByTimeAsync(800); });
  expect(await screen.findByText('Table game-session:1')).toBeVisible();
  // Nothing played unseen: the table opens on the first frame.
  expect(screen.getByText('Frame 1')).toBeVisible();
  await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
  expect(screen.queryByText('The agents are preparing for the game')).toBeNull();
  expect(rendererState.mounts).toBe(1);
});

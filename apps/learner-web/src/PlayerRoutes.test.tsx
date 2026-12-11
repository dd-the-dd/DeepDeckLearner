import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { useEffect } from 'react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';

import PlayerApp from './PlayerApp';
import * as api from './api';
import type { CapabilityStatus, ExperienceSettings, Job } from './api';

let finishedOnLeave = false;
vi.mock('./LocalPixiTable', () => ({
  default: function TableDouble({ onClose, leaveRequest = 0 }: { onClose: (finished: boolean) => Promise<void>; leaveRequest?: number }) {
    useEffect(() => { if (leaveRequest) void onClose(finishedOnLeave).catch(() => undefined); }, [leaveRequest, onClose]);
    return <section><h1>Your actual table</h1><button onClick={() => void onClose(finishedOnLeave)}>Leave this table</button></section>;
  },
}));
vi.mock('./LiveMatchViewer', () => ({ default: ({ onClose }: { onClose: () => void }) => <section><h1>Watching live</h1><button onClick={onClose}>Leave live viewer</button></section> }));
vi.mock('./DeckWorkshop', () => ({ default: ({ deckId }: { deckId?: string }) => <section><h2>Deck workshop</h2><p>Open deck: {deckId ?? 'none'}</p></section> }));
vi.mock('./AgentWorkspace', () => ({ default: ({ agentId }: { agentId?: string }) => <section><p>Open agent: {agentId ?? 'none'}</p></section> }));
vi.mock('./LocalCompetitions', async original => ({ ...await original<typeof import('./LocalCompetitions')>(), default: ({ initialId, onWatch }: { initialId?: string; onWatch: (job: Job) => void }) => <section><p>Competition: {initialId ?? 'all'}</p><button onClick={() => onWatch(table)}>Open competition table</button></section> }));
vi.mock('./api', async (original) => ({ ...await original<typeof import('./api')>(),
  loadStatus: vi.fn(), loadAccountStatus: vi.fn(), loadLeagueAccount: vi.fn(), loadLeagueConnection: vi.fn(),
  loadProgrammaticAgents: vi.fn(), loadDownloadedDecks: vi.fn(), loadJobs: vi.fn(), loadJob: vi.fn(),
  loadActiveGames: vi.fn(), loadExperienceSettings: vi.fn(), loadLlmSettings: vi.fn(),
  startJob: vi.fn(), stopJob: vi.fn(),
}));

const table: Job = { id: 'table-1', kind: 'playtest.table', status: 'running', label: 'Table', details: { sessionId: 'session-1' }, logs: [], argv: [], created_at: '', started_at: null, finished_at: null, exit_code: null, artifact_path: null };

function back(path: string) {
  act(() => { window.history.replaceState(null, '', path); window.dispatchEvent(new PopStateEvent('popstate')); });
}

beforeEach(() => {
  vi.clearAllMocks(); window.localStorage.clear(); finishedOnLeave = false;
  vi.mocked(api.loadStatus).mockResolvedValue({ engine: { healthy: true, url: 'http://127.0.0.1:8897' } } as CapabilityStatus);
  vi.mocked(api.loadAccountStatus).mockResolvedValue({ configured: false, valid: false, reason: 'Sign in' });
  vi.mocked(api.loadLeagueAccount).mockResolvedValue({ configured: false, valid: false, reason: 'Sign in' });
  vi.mocked(api.loadLeagueConnection).mockResolvedValue({ environment: 'production', reachable: false, apiUrl: 'https://www.deepdeckleague.com/api/v1', siteUrl: 'https://www.deepdeckleague.com', releaseProfile: 'unknown', capabilities: [], naturalCardSearchEnabled: false, reason: 'Offline' });
  vi.mocked(api.loadProgrammaticAgents).mockResolvedValue([]); vi.mocked(api.loadDownloadedDecks).mockResolvedValue([]);
  vi.mocked(api.loadJobs).mockResolvedValue([]); vi.mocked(api.loadActiveGames).mockResolvedValue([]);
  vi.mocked(api.loadExperienceSettings).mockResolvedValue({ replayStorageLimitBytes: 1, replayStorageUsedBytes: 0, replayPollSeconds: 600, autoCollectLeagueReplays: true } as ExperienceSettings);
  vi.mocked(api.loadLlmSettings).mockResolvedValue({ configured: true, providerName: 'Local fixture', model: 'fixture', baseUrl: 'http://127.0.0.1:11434/v1', hasApiKey: false, leagueMcpEnabled: false });
  vi.mocked(api.loadJob).mockResolvedValue(table);
  vi.mocked(api.stopJob).mockResolvedValue({ ...table, status: 'stopped' });
  HTMLDialogElement.prototype.showModal = function () { this.setAttribute('open', ''); };
});
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

test('each screen and sub-view has its own URL and survives reload, back and forward', async () => {
  window.history.replaceState(null, '', '/decks/localdeck-7');
  render(<PlayerApp />);
  expect(screen.getByText('Open deck: localdeck-7')).toBeInTheDocument();
  const navigation = within(screen.getByRole('navigation', { name: 'Main navigation' }));
  fireEvent.click(navigation.getByRole('button', { name: /^Agents/ }));
  expect(window.location.pathname).toBe('/agents');
  back('/agents/programmatic-a');
  expect(screen.getByText('Open agent: programmatic-a')).toBeInTheDocument();
  back('/competitions/c1');
  expect(screen.getByText('Competition: c1')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Settings Accounts & storage' }));
  expect(window.location.pathname).toBe('/settings');
  expect(api.startJob).not.toHaveBeenCalled();
});

test('a table URL reconnects to the running match and never starts or stops one', async () => {
  window.history.replaceState(null, '', '/competitions/c1/matches/table-1');
  render(<PlayerApp />);
  await screen.findByRole('heading', { name: 'Your actual table' });
  expect(api.loadJob).toHaveBeenCalledWith('table-1');
  expect(api.startJob).not.toHaveBeenCalled();
  expect(api.stopJob).not.toHaveBeenCalled();
});

test('opening a competition table gives it a URL; browser back leaves like the leave button', async () => {
  window.history.replaceState(null, '', '/competitions/c1');
  render(<PlayerApp />);
  fireEvent.click(screen.getByRole('button', { name: 'Open competition table' }));
  await screen.findByRole('heading', { name: 'Your actual table' });
  expect(window.location.pathname).toBe('/competitions/c1/matches/table-1');
  back('/competitions/c1');
  await waitFor(() => expect(screen.queryByRole('heading', { name: 'Your actual table' })).toBeNull());
  expect(api.stopJob).toHaveBeenCalledWith('table-1');
  expect(screen.getByText('Competition: c1')).toBeInTheDocument();
});

test('browser back from a finished match never stops it', async () => {
  finishedOnLeave = true;
  window.history.replaceState(null, '', '/play');
  render(<PlayerApp />);
  act(() => { window.history.pushState(null, '', '/tables/table-1'); window.dispatchEvent(new PopStateEvent('popstate')); });
  await screen.findByRole('heading', { name: 'Your actual table' });
  back('/play');
  await waitFor(() => expect(screen.queryByRole('heading', { name: 'Your actual table' })).toBeNull());
  expect(api.stopJob).not.toHaveBeenCalled();
});

test('an ended table URL returns to the lab without touching the job', async () => {
  vi.mocked(api.loadJob).mockResolvedValue({ ...table, status: 'completed' });
  window.history.replaceState(null, '', '/tables/table-1');
  render(<PlayerApp />);
  await screen.findByText('That table has ended. Its recording, if any, is in Replays.');
  expect(window.location.pathname).toBe('/play');
  expect(api.startJob).not.toHaveBeenCalled();
  expect(api.stopJob).not.toHaveBeenCalled();
});

test('a live viewer URL opens the viewer and closing it keeps the batch running', async () => {
  vi.mocked(api.loadJob).mockResolvedValue({ ...table, id: 'batch-1', kind: 'playtest.batch' });
  window.history.replaceState(null, '', '/live/batch-1');
  render(<PlayerApp />);
  await screen.findByRole('heading', { name: 'Watching live' });
  fireEvent.click(screen.getByRole('button', { name: 'Leave live viewer' }));
  expect(window.location.pathname).toBe('/play');
  expect(api.stopJob).not.toHaveBeenCalled();
});

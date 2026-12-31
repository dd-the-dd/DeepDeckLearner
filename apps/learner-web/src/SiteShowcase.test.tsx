import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import * as api from './api';
import type { CompetitionMatch, LocalCompetition, SavedReplay, SiteShowcase } from './api';
import CompetitionPage from './CompetitionPage';
import { partOf } from './competition-test-parts';
import { siteReplayView } from './site-replay';

vi.mock('@deepdeck/pixi', () => ({ gameSessionCardCatalogFromDeckSelections: (decks: Array<{ cards: Array<{ id: string; name: string }> }>) => Object.fromEntries(decks.flatMap(deck => deck.cards.map(card => [card.id, card]))) }));
vi.mock('./LocalPixiRenderer', () => ({ default: () => null }));
vi.mock('./api', async original => ({ ...await original<typeof import('./api')>(), loadCompetitionPart: vi.fn(), loadSavedReplay: vi.fn(), loadSiteShowcase: vi.fn(), sendMatchToSite: vi.fn(), watchRoute: (_path: string, _interval: number, load: () => Promise<unknown>, _parse: unknown, onValue: (value: unknown) => void) => { void load().then(onValue); return () => undefined; } }));

const match = (id: string, extra: Partial<CompetitionMatch>): CompetitionMatch => ({ id, stage: 'winners', round: 1, players: ['p1', 'p2'], status: 'ready', winner: null, loser: null, score: null, replayId: null, attempts: [], ...extra });
const competition = (): LocalCompetition => ({
  id: 'c1', name: 'Demo cup', type: 'single', format: 'legacy', status: 'running', createdAt: '2026-10-19T00:00:00Z', updatedAt: '', standings: [], champion: null, activeJobId: null, error: null, parallelMatches: 1,
  entrants: [1, 2, 3, 4].map(n => ({ id: `p${n}`, name: `Player ${n}`, seed: n, agent_id: `agent-${n}`, deck_id: `d${n}` })),
  matches: [match('m1', { status: 'done', winner: 'p1', loser: 'p2', score: [2, 1], replayId: 'replay-1' }), match('m2', { players: ['p3', 'p4'] })],
  parameters: { legs: 1, rounds: 1, cut: 0, losses: 0, playoffWins: 1, reseed: false }, playSettings: { firstSeed: 1, seedSource: 'fixed', aiSpeed: '1ms', matchTimeoutSeconds: 1200 },
} as LocalCompetition);
const replay = { schemaVersion: 'deepdeck-replay/v1', id: 'replay-1', createdAtUnixMs: 0, metadata: { seed: 7 }, frames: [
  { strategy: { plan: 'win' }, state: { turnNumber: 1, players: [{ id: 'batch-seat-1', hand: [{ instanceId: 'a', cardId: 'elf', name: 'Elf' }] }, { id: 'batch-seat-2' }] } },
] } as unknown as SavedReplay;
let site: SiteShowcase;
beforeEach(() => {
  localStorage.clear();
  site = { available: true, reason: '', url: null, matches: {} };
  vi.mocked(api.loadCompetitionPart).mockImplementation(async (_id, part) => partOf(competition(), part) as never);
  vi.mocked(api.loadSiteShowcase).mockImplementation(async () => site);
  vi.mocked(api.loadSavedReplay).mockResolvedValue(replay);
  vi.mocked(api.sendMatchToSite).mockReset().mockResolvedValue({ match: 'm1', state: 'draft', url: 'https://league.test/tournaments/demo' });
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ versionId: 'd', name: 'Deck', cards: [{ id: 'elf', name: 'Elf' }] }))));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const show = () => render(<CompetitionPage id="c1" english={false} onEnglish={vi.fn()} onBack={vi.fn()} onDeleted={vi.fn()} onWatch={vi.fn()} onReplays={vi.fn()} />);

test('a finished match is sent as a draft, once per click, and says so', async () => {
  show();
  const buttons = await screen.findAllByRole('button', { name: 'Send to the site' });
  // The match still to play has nothing to send.
  expect(buttons).toHaveLength(1);
  fireEvent.click(buttons[0]);
  expect(await screen.findByText(/Draft on the site/)).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'open' })).toHaveAttribute('href', 'https://league.test/tournaments/demo');
  expect(screen.getByRole('button', { name: 'Send again' })).toBeEnabled();
  expect(api.loadSavedReplay).toHaveBeenCalledWith('agent-1', 'replay-1');
  expect(api.sendMatchToSite).toHaveBeenCalledTimes(1);
  expect(vi.mocked(api.sendMatchToSite).mock.calls[0].slice(0, 2)).toEqual(['c1', 'm1']);
});

test('a refusal is shown beside the match, which can be sent again', async () => {
  vi.mocked(api.sendMatchToSite).mockRejectedValue(new Error('This match is public.'));
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'Send to the site' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('This match is public.');
  expect(screen.getByRole('button', { name: 'Send to the site' })).toBeEnabled();
});

test('a public match cannot be replaced from here', async () => {
  site.matches = { m1: { state: 'public', sentAt: '2026-12-30T00:00:00Z' } };
  show();
  expect(await screen.findByText(/Public on the site/)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Send/ })).toBeNull();
});

test('a player who does not administer the site sees nothing about it', async () => {
  site = { available: false };
  show();
  await screen.findAllByText('Player 1');
  await waitFor(() => expect(api.loadSiteShowcase).toHaveBeenCalled());
  expect(screen.queryByText(/the site/)).toBeNull();
});

test('the view sent is the replay player\'s: states with their card definitions, and the art', async () => {
  const view = await siteReplayView('agent-1', 'replay-1', ['d1', 'd2']);
  expect(Object.keys(view)).toEqual(['states', 'cardCatalog']);
  expect(view.states[0]).toMatchObject({ turnNumber: 1, players: [{ hand: [{ definition: { id: 'elf', name: 'Elf' } }] }, {}] });
  expect(JSON.stringify(view)).not.toContain('plan');
  expect(view.cardCatalog).toHaveProperty('elf');
});

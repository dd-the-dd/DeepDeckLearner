import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';

import { PlayHub } from './PlayerApp';
import { ReplayPlaySettings, aiRhythmLabel } from './PlaySettings';
import * as api from './api';
import type { CapabilityStatus, DeckSummary, Job, ProgrammaticAgent } from './api';
import { agentChoices } from './agent-choices';

vi.mock('./api', async (original) => ({ ...await original<typeof import('./api')>(), startJob: vi.fn(), loadDeckPlaybookStatus: vi.fn(), loadDeckFolders: vi.fn(async () => ({ similarity: 0.75, formats: [] })) }));
const human: DeckSummary = { id: 'human', name: 'My local deck', format: 'legacy', version: 1, colors: ['U'], playableCardCount: 60 };
const mastered: DeckSummary = { ...human, id: 'mastered', name: 'Mastered combo' };
const commander: DeckSummary = { ...human, id: 'commander', name: 'Commander deck', format: 'commander', playableCardCount: 100 };
const agent = { id: 'programmatic-123456789abc', name: 'Legacy pilot', format: 'legacy', profile: 'balanced', revision: 2, deckVersionIds: [mastered.id], decks: [mastered] } as ProgrammaticAgent;
const commanderAgent = { ...agent, id: 'programmatic-23456789abcd', name: 'Commander pilot', format: 'commander', deckVersionIds: [commander.id], decks: [commander] } as ProgrammaticAgent;
const status = { engine: { healthy: true, url: 'http://127.0.0.1:8897' } } as CapabilityStatus;
function props() { return { status, agents: [agent, commanderAgent], decks: [human, mastered, commander], jobs: [], onStarted: vi.fn(), refresh: vi.fn(), openAgents: vi.fn() }; }
const deckField = (seat: Element) => within(seat as HTMLElement).getByRole('combobox', { name: 'Deck' });
/** The seat's open deck list: a portal on document.body, found through the field's aria-controls. */
const deckList = (seat: Element) => within(document.getElementById(deckField(seat).getAttribute('aria-controls')!)!);
/** The seat's compact DeckPicker: open its typeahead and click the deck. */
function chooseDeck(seat: Element, name: string) { fireEvent.focus(deckField(seat)); fireEvent.click(deckList(seat).getByRole('option', { name: new RegExp(`^${name}`) })); }
const chooseAgent = (seat: Element, agentId: string) => fireEvent.change(within(seat as HTMLElement).getByRole('combobox', { name: 'Agent' }), { target: { value: agentId } });
const seatAt = (index: number) => document.querySelectorAll('.seat-card')[index];
function pickHumanDeck() { chooseDeck(document.querySelector('.seat-card.human')!, human.name); }

beforeEach(() => { vi.clearAllMocks(); vi.mocked(api.startJob).mockResolvedValue({ id: 'new-table', kind: 'playtest.table', status: 'running' } as Job); });
afterEach(cleanup);

test('a casual human table sends untimed defaults and preserves the human deck outside the AI pool', async () => {
  const callbacks = props(); render(<PlayHub {...callbacks} />); pickHumanDeck();
  const aiSeat = document.querySelector('.seat-card.agent') as HTMLElement;
  fireEvent.focus(deckField(aiSeat));
  expect(deckList(aiSeat).queryByRole('option', { name: /^My local deck/ })).toBeNull();
  expect(deckList(aiSeat).getByRole('option', { name: /^Mastered combo/ })).toBeInTheDocument();
  fireEvent.blur(deckField(aiSeat));
  fireEvent.click(screen.getByRole('button', { name: 'Start game' }));
  await waitFor(() => expect(api.startJob).toHaveBeenCalledWith(expect.objectContaining({ kind: 'playtest.table', engine_url: status.engine.url, ai_speed: '1ms', max_turns: 60, starting_seat: 'rotate', human_decision_timeout_seconds: null, match_timeout_seconds: null, seats: [{ kind: 'human', agent_id: '', deck_id: human.id }, { kind: 'agent', agent_id: agent.id, deck_id: mastered.id }] })));
  expect(callbacks.onStarted).toHaveBeenCalledOnce();
});

test('local play exposes the requested fast rhythms, match durations and turn presets',()=>{
  render(<PlayHub {...props()} />);
  const rhythm=screen.getByLabelText('Local AI rhythm');
  expect(rhythm).toHaveValue('1ms');
  expect(within(rhythm).getAllByRole('option').map(option=>option.getAttribute('value'))).toEqual(['1ms','10ms','100ms']);
  const turns=screen.getByLabelText('Turn limit per game');
  expect(turns).toHaveValue('60');
  expect(within(turns).getAllByRole('option').map(option=>option.getAttribute('value'))).toEqual(['20','30','40','60','100','120','160','200']);
  const durations=within(screen.getByLabelText('Match safety limit')).getAllByRole('option').map(option=>option.getAttribute('value'));
  expect(durations.filter(Boolean)).toEqual(['60','180','600','1200','1800','3600']);
});

test('advanced setup sends the exact seed, opening seat and explicit safety limits', async () => {
  render(<PlayHub {...props()} />); pickHumanDeck(); fireEvent.click(screen.getByText('Playtest settings'));
  fireEvent.change(screen.getByLabelText(/^Shuffle seed/), { target: { value: '42' } });
  fireEvent.change(screen.getByLabelText(/^Opening seat/), { target: { value: '2' } });
  fireEvent.change(screen.getByLabelText(/^Turn limit per game/), { target: { value: '100' } });
  fireEvent.change(screen.getByLabelText(/^Human inactivity limit/), { target: { value: '180' } });
  fireEvent.change(screen.getByLabelText(/^Match safety limit/), { target: { value: '180' } });
  fireEvent.click(screen.getByRole('button', { name: 'Start game' }));
  await waitFor(() => expect(api.startJob).toHaveBeenCalledWith(expect.objectContaining({ seed: 42, starting_seat: 2, max_turns: 100, human_decision_timeout_seconds: 180, match_timeout_seconds: 180 })));
});

test('Commander batches remain all AI, bounded and limited to mastered decks', async () => {
  render(<PlayHub {...props()} initialBatchSize={20} />);
  expect(screen.queryByLabelText('Format')).toBeNull();
  chooseAgent(seatAt(0), commanderAgent.id);
  expect(screen.getByText('Commander · 4 seats')).toBeInTheDocument();
  await waitFor(() => expect(document.querySelectorAll('.seat-card.agent')).toHaveLength(4));
  expect(document.querySelectorAll('.seat-card.human')).toHaveLength(0);
  expect(screen.queryByLabelText(/^Human inactivity limit/)).toBeNull();
  fireEvent.change(screen.getByLabelText('Matches'), { target: { value: '7' } });
  fireEvent.click(screen.getByRole('button', { name: 'Run batch' }));
  await waitFor(() => expect(api.startJob).toHaveBeenCalledWith(expect.objectContaining({ kind: 'playtest.batch', format: 'commander', games: 7, match_timeout_seconds: 1200, seats: Array(4).fill({ kind: 'agent', agent_id: commanderAgent.id, deck_id: 'random' }) })));
});

test('each seat can independently become human without replacing another player', async () => {
  render(<PlayHub {...props()} />); pickHumanDeck();
  const second = document.querySelectorAll('.seat-card')[1] as HTMLElement;
  fireEvent.click(within(second).getByRole('button', { name: 'Player' }));
  expect(document.querySelectorAll('.seat-card.human')).toHaveLength(2);
  fireEvent.click(screen.getByRole('button', { name: 'Start game' }));
  await waitFor(() => expect(api.startJob).toHaveBeenCalledWith(expect.objectContaining({ seats: [{ kind: 'human', agent_id: '', deck_id: human.id }, { kind: 'human', agent_id: '', deck_id: mastered.id }] })));
  expect(vi.mocked(api.startJob).mock.calls[0][0]).not.toHaveProperty('model_id');
});

test('choosing a Commander agent switches the table and clears a human deck that cannot play it', async () => {
  render(<PlayHub {...props()} />); pickHumanDeck();
  const aiSeat = document.querySelector('.seat-card.agent')!;
  expect(within(aiSeat as HTMLElement).getByRole('option', { name: /^Commander pilot(?! · Playbook).*Switches to a Commander table \(4 seats\)/ })).toBeInTheDocument();
  chooseAgent(aiSeat, commanderAgent.id);
  await waitFor(() => expect(document.querySelectorAll('.seat-card')).toHaveLength(4));
  expect(deckField(document.querySelector('.seat-card.human')!)).toHaveValue('');
  fireEvent.click(screen.getByRole('button', { name: 'Start game' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Choose or import a deck');
  expect(api.startJob).not.toHaveBeenCalled();
});

test('reducing a four-seat table preserves displaced humans in available AI seats', async () => {
  render(<PlayHub {...props()} preferredAgentId={commanderAgent.id} />);
  await waitFor(() => expect(document.querySelectorAll('.seat-card')).toHaveLength(4));
  const last = document.querySelectorAll('.seat-card')[3] as HTMLElement;
  fireEvent.click(within(last).getByRole('button', { name: 'Player' }));
  chooseDeck(last, commander.name);
  // A Legacy deck in the first seat switches the table back to two seats.
  fireEvent.focus(deckField(seatAt(0)));
  expect(deckList(seatAt(0)).getByRole('option', { name: /^My local deck/ })).toHaveTextContent('Switches to a Legacy table (2 seats)');
  chooseDeck(seatAt(0), human.name);
  await waitFor(() => expect(document.querySelectorAll('.seat-card')).toHaveLength(2));
  expect(document.querySelectorAll('.seat-card.human')).toHaveLength(2);
  expect(seatAt(0)).toHaveClass('human');
  expect(deckField(seatAt(0))).toHaveValue(human.name);
  expect(deckField(seatAt(1))).toHaveValue('');
});

test('a missing agent offers an explicit route to the workshop', () => {
  const callbacks = props(); render(<PlayHub {...callbacks} agents={[commanderAgent]} />);
  expect(screen.getByText('No Legacy agent yet')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Start game' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Open Agents' }));
  expect(callbacks.openAgents).toHaveBeenCalledOnce();
});

test('an all-human table can start from the selector with no agent installed',async()=>{
  render(<PlayHub {...props()} agents={[]}/>); pickHumanDeck();
  const second=document.querySelectorAll('.seat-card')[1] as HTMLElement;
  fireEvent.click(within(second).getByRole('button',{name:'Player'}));
  chooseDeck(second, mastered.name);
  expect(screen.getByRole('button',{name:'Start game'})).toBeEnabled();
  fireEvent.click(screen.getByRole('button',{name:'Start game'}));
  await waitFor(()=>expect(api.startJob).toHaveBeenCalledOnce());
  expect(vi.mocked(api.startJob).mock.calls[0][0].seats).toEqual([
    {kind:'human',agent_id:'',deck_id:human.id},
    {kind:'human',agent_id:'',deck_id:mastered.id},
  ]);
});

test('an unavailable mastered deck is explained before a game starts', async () => {
  render(<PlayHub {...props()} agents={[{ ...agent, decks: [{ ...mastered, unavailable: true }] }]} />); pickHumanDeck();
  fireEvent.click(screen.getByRole('button', { name: 'Start game' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Re-import it in Decks');
  expect(api.startJob).not.toHaveBeenCalled();
});

test('invalid seeds and fractional batch sizes are rejected without launching', async () => {
  const view = render(<PlayHub {...props()} />); pickHumanDeck();
  fireEvent.change(screen.getByLabelText(/^Shuffle seed/), { target: { value: 'not-a-seed' } });
  fireEvent.click(screen.getByRole('button', { name: 'Start game' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('whole-number seed');
  view.unmount(); render(<PlayHub {...props()} initialBatchSize={10} />);
  fireEvent.change(screen.getByLabelText('Matches'), { target: { value: '1.5' } });
  fireEvent.click(screen.getByRole('button', { name: 'Run batch' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('whole number of matches');
  expect(api.startJob).not.toHaveBeenCalled();
});

test('replays expose actual setup and saved agent versions, without inventing settings for older games', () => {
  const view = render(<ReplayPlaySettings metadata={{ seed: 42, startingSeat: 2, agentVersions: [{ name: 'Combo pilot', revision: 7 }], playSettings: { maxTurns: 80, humanDecisionTimeoutSeconds: null, matchTimeoutSeconds: 1800 } }} />);
  fireEvent.click(screen.getByText('Match setup & limits'));
  expect(screen.getByText('42')).toBeVisible(); expect(screen.getByText('Seat 2')).toBeVisible();
  expect(screen.getByText('Combo pilot · v7')).toBeVisible(); expect(screen.getByText('None')).toBeVisible();
  view.rerender(<ReplayPlaySettings metadata={{ source: 'league' }} />);
  expect(screen.queryByText('Match setup & limits')).toBeNull();
});

const openBatch = () => fireEvent.click(screen.getByRole('radio', {name: /AI batch Run matches/}));
const openTable = () => fireEvent.click(screen.getByRole('radio', {name: /Play a game You or your agents/}));

test('returning from a Commander batch restores the human Legacy table and its untimed setup', async () => {
  render(<PlayHub {...props()} />); pickHumanDeck();
  fireEvent.change(screen.getByLabelText(/^Shuffle seed/), {target: {value: '42'}});
  fireEvent.change(screen.getByLabelText(/^Human inactivity limit/), {target: {value: '180'}});
  fireEvent.change(screen.getByLabelText(/^Turn limit per game/), {target: {value: '100'}});
  openBatch();
  expect(document.querySelectorAll('.seat-card.human')).toHaveLength(0);
  chooseAgent(seatAt(0), commanderAgent.id);
  fireEvent.change(screen.getByLabelText(/^Shuffle seed/), {target: {value: '99'}});
  fireEvent.change(screen.getByLabelText(/^Match safety limit/), {target: {value: '180'}});
  openTable();
  expect(screen.getByText('Legacy · 2 seats')).toBeInTheDocument();
  expect(document.querySelectorAll('.seat-card')).toHaveLength(2);
  expect(document.querySelectorAll('.seat-card.human')).toHaveLength(1);
  expect(deckField(document.querySelector('.seat-card.human')!)).toHaveValue(human.name);
  expect(screen.getByLabelText(/^Shuffle seed/)).toHaveValue('42');
  expect(screen.getByLabelText(/^Human inactivity limit/)).toHaveValue('180');
  expect(screen.getByLabelText(/^Match safety limit/)).toHaveValue('');
  expect(screen.getByLabelText(/^Turn limit per game/)).toHaveValue('100');
  fireEvent.click(screen.getByRole('button', {name: 'Start game'}));
  await waitFor(() => expect(api.startJob).toHaveBeenCalledWith(expect.objectContaining({
    format: 'legacy', seed: 42, max_turns: 100, human_decision_timeout_seconds: 180, match_timeout_seconds: null,
    seats: [{kind: 'human', agent_id: '', deck_id: human.id}, {kind: 'agent', agent_id: agent.id, deck_id: mastered.id}],
  })));
});

test('batch remembers its own seats, format, match count and limits through table and competition menus', async () => {
  render(<PlayHub {...props()} initialBatchSize={10} />);
  chooseAgent(seatAt(0), commanderAgent.id);
  fireEvent.change(screen.getByLabelText('Matches'), {target: {value: '7'}});
  fireEvent.change(screen.getByLabelText(/^Shuffle seed/), {target: {value: '99'}});
  fireEvent.change(screen.getByLabelText(/^Match safety limit/), {target: {value: '180'}});
  chooseDeck(seatAt(3), commander.name);
  openTable();
  expect(screen.getByText('Legacy · 2 seats')).toBeInTheDocument();
  expect(document.querySelectorAll('.seat-card.human')).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', {name: /Organize a competition/}));
  fireEvent.click(screen.getByRole('button', {name: 'Simple AI batch'}));
  expect(screen.getByText('Commander · 4 seats')).toBeInTheDocument();
  expect(document.querySelectorAll('.seat-card.agent')).toHaveLength(4);
  expect(screen.getByLabelText('Matches')).toHaveValue(7);
  expect(screen.getByLabelText(/^Shuffle seed/)).toHaveValue('99');
  expect(screen.getByLabelText(/^Match safety limit/)).toHaveValue('180');
  expect(deckField(seatAt(3))).toHaveValue(commander.name);
  fireEvent.click(screen.getByRole('button', {name: 'Run batch'}));
  await waitFor(() => expect(api.startJob).toHaveBeenCalledWith(expect.objectContaining({format: 'commander', games: 7, seed: 99, match_timeout_seconds: 180,
    seats: [0,1,2,3].map(i => ({kind: 'agent', agent_id: commanderAgent.id, deck_id: i === 3 ? commander.id : 'random'})),
  })));
});

test('remembered seats are revalidated after their decks and agents disappear in the background', () => {
  const callbacks = props();
  const view = render(<PlayHub {...callbacks} />); pickHumanDeck();
  openBatch();
  view.rerender(<PlayHub {...callbacks} agents={[commanderAgent]} decks={[commander]} />);
  openTable();
  expect(deckField(document.querySelector('.seat-card.human')!)).toHaveValue('');
  expect(screen.getByRole('button', {name: 'Start game'})).toBeDisabled();
  expect(api.startJob).not.toHaveBeenCalled();
});

test('a mode switch clears stale launch errors without overwriting the other mode settings', async () => {
  render(<PlayHub {...props()} />); pickHumanDeck();
  fireEvent.change(screen.getByLabelText(/^Shuffle seed/), {target: {value: 'invalid'}});
  fireEvent.click(screen.getByRole('button', {name: 'Start game'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('whole-number seed');
  openBatch();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(screen.getByLabelText(/^Shuffle seed/)).toHaveValue('');
  openTable();
  expect(screen.getByLabelText(/^Shuffle seed/)).toHaveValue('invalid');
});

function labelledPool() {
  const tempo={...mastered,tags:['tempo'],collections:['test']};
  const combo={...mastered,id:'combo-deck',name:'Combo deck',tags:['combo'],collections:['test']};
  const blue={...agent,tags:['blue'],collections:['club'],decks:[tempo]};
  const red={...agent,id:'red-pilot',name:'Red combo pilot',tags:['red'],collections:['club'],deckVersionIds:[combo.id],decks:[combo]};
  return {agents:[blue,red],decks:[{...human,tags:['human-only'],collections:[]},tempo,combo],blue,red};
}

test('random selection preview counts only agents who can play a deck matching the current filters', async()=>{
  const pool=labelledPool();render(<PlayHub {...props()} agents={pool.agents} decks={pool.decks}/>);pickHumanDeck();
  const seat=document.querySelector('.seat-card.agent') as HTMLElement;
  fireEvent.change(within(seat).getByRole('combobox',{name:'Agent'}),{target:{value:'random'}});
  const preview=within(seat).getByLabelText('Seat 2 random selection');
  expect(preview).toHaveTextContent('2 playable agents · 2 available decks');
  fireEvent.change(within(seat).getByRole('combobox',{name:'Deck tag'}),{target:{value:'combo'}});
  expect(preview).toHaveTextContent('1 playable agent · 1 available deck');
  expect(within(preview).getByText('Red combo pilot')).toBeInTheDocument();
  expect(within(preview).queryByText(agent.name)).toBeNull();
  fireEvent.click(screen.getByRole('button',{name:'Start game'}));
  await waitFor(()=>expect(api.startJob).toHaveBeenCalledWith(expect.objectContaining({seats:[
    {kind:'human',agent_id:'',deck_id:human.id},
    {kind:'agent',agent_id:'random',deck_id:'random',deck_tags:['combo']},
  ]})));
});

test('an empty joint pool is explained before launch and filters are cleared only on explicit request',()=>{
  const pool=labelledPool();render(<PlayHub {...props()} agents={pool.agents} decks={pool.decks}/>);pickHumanDeck();
  const seat=document.querySelector('.seat-card.agent') as HTMLElement;
  fireEvent.change(within(seat).getByRole('combobox',{name:'Agent'}),{target:{value:'random'}});
  fireEvent.change(within(seat).getByRole('combobox',{name:'Deck tag'}),{target:{value:'combo'}});
  fireEvent.change(within(seat).getByRole('combobox',{name:'Agent tag'}),{target:{value:'blue'}});
  const preview=within(seat).getByLabelText('Seat 2 random selection');
  expect(preview).toHaveAttribute('open');
  expect(within(preview).getByRole('status')).toHaveTextContent('No available mastered deck matches this pool');
  expect(within(preview).getByRole('status')).toHaveTextContent('not widened automatically');
  expect(screen.getByRole('button',{name:'Start game'})).toBeDisabled();
  expect(screen.getByText('Seat 2 needs a playable pool')).toBeInTheDocument();
  expect(within(seat).getByRole('combobox',{name:'Agent tag'})).toHaveValue('blue');
  expect(within(seat).getByRole('combobox',{name:'Deck tag'})).toHaveValue('combo');
  expect(within(seat).getByRole('option',{name:'combo · not in current pool'})).toBeInTheDocument();
  expect(api.startJob).not.toHaveBeenCalled();
  fireEvent.click(within(preview).getByRole('button',{name:'Clear selection filters'}));
  expect(within(seat).getByRole('combobox',{name:'Agent tag'})).toHaveValue('');
  expect(within(seat).getByRole('combobox',{name:'Deck tag'})).toHaveValue('');
  expect(preview).toHaveTextContent('2 playable agents · 2 available decks');
  expect(screen.getByRole('button',{name:'Start game'})).toBeEnabled();
});

test('human random preview can include a local deck no agent masters and preserves its filter in the request',async()=>{
  const pool=labelledPool();render(<PlayHub {...props()} agents={pool.agents} decks={pool.decks}/>);
  const humanSeat=document.querySelector('.seat-card.human') as HTMLElement;
  fireEvent.change(within(humanSeat).getByRole('combobox',{name:'Deck tag'}),{target:{value:'human-only'}});
  const preview=within(humanSeat).getByLabelText('Seat 1 random selection');
  expect(preview).toHaveTextContent('Random deck · 1 available deck');
  expect(within(preview).getByText(human.name)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button',{name:'Start game'}));
  await waitFor(()=>expect(api.startJob).toHaveBeenCalledWith(expect.objectContaining({seats:[
    {kind:'human',agent_id:'',deck_id:'random',deck_tags:['human-only']},
    {kind:'agent',agent_id:agent.id,deck_id:mastered.id},
  ]})));
});

test('every Legacy pilot has a Playbook variant that is sent as a flag on the seat', async () => {
  vi.mocked(api.loadDeckPlaybookStatus).mockResolvedValue({ deckId: mastered.id, state: 'rules', compiledAt: null, checkedAt: null, rulesChange: { at: '2026-12-01T10:00:00+00:00', cards: ['Bolt'] } });
  const bench = { ...agent, id: 'programmatic-3456789abcde', name: 'Bench Opponent v0 (frozen)', tags: ['benchmark-opponent'] } as ProgrammaticAgent;
  render(<PlayHub {...props()} agents={[agent, bench, commanderAgent]} />); pickHumanDeck();
  const aiSeat = document.querySelector('.seat-card.agent') as HTMLElement;
  const picker = within(aiSeat).getByRole('combobox', { name: 'Agent' });
  expect(within(picker).getByRole('option', { name: 'Legacy pilot · Playbook · r2' })).toBeInTheDocument();
  expect(within(picker).queryByRole('option', { name: /Bench Opponent.*Playbook/ })).toBeNull();
  // The seat lists the shared list: this format's agents, then the other format's.
  expect((within(picker).getAllByRole('option') as HTMLOptionElement[]).map(o => o.value).filter(v => v && v !== 'random')).toEqual(agentChoices([agent, bench, commanderAgent], { format: ['legacy', 'commander'] }).map(choice => choice.value));

  fireEvent.change(picker, { target: { value: `${agent.id}::playbook` } });
  chooseDeck(aiSeat, mastered.name);
  expect(await within(aiSeat).findByText(/Rules changed on 2026-12-01: Bolt/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Start game' }));
  await waitFor(() => expect(api.startJob).toHaveBeenCalledWith(expect.objectContaining({ seats: [{ kind: 'human', agent_id: '', deck_id: human.id }, { kind: 'agent', agent_id: agent.id, deck_id: mastered.id, playbook: true }] })));
});

test('a Legacy pilot also offers Playbook v2, sent as playbook "v2" on the seat', async () => {
  vi.mocked(api.loadDeckPlaybookStatus).mockResolvedValue({ deckId: mastered.id, state: 'current', compiledAt: null, checkedAt: null, rulesChange: null });
  render(<PlayHub {...props()} agents={[agent, commanderAgent]} />); pickHumanDeck();
  const aiSeat = document.querySelector('.seat-card.agent') as HTMLElement;
  const picker = within(aiSeat).getByRole('combobox', { name: 'Agent' });
  expect(within(picker).getByRole('option', { name: 'Legacy pilot · Playbook v2 · r2' })).toBeInTheDocument();

  fireEvent.change(picker, { target: { value: `${agent.id}::playbook-v2` } });
  chooseDeck(aiSeat, mastered.name);
  fireEvent.click(screen.getByRole('button', { name: 'Start game' }));
  await waitFor(() => expect(api.startJob).toHaveBeenCalledWith(expect.objectContaining({ seats: [{ kind: 'human', agent_id: '', deck_id: human.id }, { kind: 'agent', agent_id: agent.id, deck_id: mastered.id, playbook: 'v2' }] })));
});

test('the AI rhythm says when it paces decisions and when it is only a decision budget', () => {
  expect(aiRhythmLabel('100ms')).toBe('100 ms minimum per decision');
  expect(aiRhythmLabel('10s')).toBe('10 s decision budget · no pacing');
  expect(aiRhythmLabel(undefined)).toBe('Not recorded');
  render(<ReplayPlaySettings metadata={{ playSettings: { aiSpeed: '10s', maxTurns: 60, humanDecisionTimeoutSeconds: null, matchTimeoutSeconds: 600 } }} />);
  fireEvent.click(screen.getByText('Match setup & limits'));
  expect(screen.getByText('10 s decision budget · no pacing')).toBeVisible();
});

test('an AI seat chooses its deck first, then the agents that master it', async () => {
  const burn: DeckSummary = { ...human, id: 'burn', name: 'Burn deck' };
  const burnPilot = { ...agent, id: 'programmatic-burn00000000', name: 'Burn pilot', deckVersionIds: [burn.id], decks: [burn] } as ProgrammaticAgent;
  render(<PlayHub {...props()} agents={[agent, burnPilot, commanderAgent]} decks={[human, mastered, burn, commander]} />); pickHumanDeck();
  const aiSeat = document.querySelector('.seat-card.agent') as HTMLElement;
  const deckField = within(aiSeat).getByRole('combobox', { name: 'Deck' });
  const agentField = within(aiSeat).getByRole('combobox', { name: 'Agent' });
  expect(deckField.compareDocumentPosition(agentField) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  chooseDeck(aiSeat, burn.name);
  // The deck's pilot follows the deck, and the Legacy agents listed are the ones that master it.
  expect(agentField).toHaveValue(burnPilot.id);
  const legacy = (within(agentField).getAllByRole('option') as HTMLOptionElement[]).map(o => o.value).filter(v => v && v !== 'random' && !v.startsWith(commanderAgent.id));
  expect(legacy).toEqual(agentChoices([burnPilot], { format: 'legacy' }).map(choice => choice.value));
});

test('AI seats offer the decks of every format, and both keep their agent version when the table switches', async () => {
  const cats: DeckSummary = { ...human, id: 'cats', name: 'Cats and dogs', format: 'open', playableCardCount: 40 };
  const reanimator: DeckSummary = { ...cats, id: 'reanimator', name: 'Reanimator' };
  const openPilot = { ...agent, id: 'programmatic-0123456789ab', name: 'Open pilot', format: 'open', deckVersionIds: [cats.id, reanimator.id], decks: [cats, reanimator] } as ProgrammaticAgent;
  render(<PlayHub {...props()} agents={[agent, openPilot]} decks={[mastered, cats, reanimator]} initialBatchSize={5} />);
  const v2 = agentChoices([agent], { format: 'legacy' }).find(choice => choice.value.includes('v2'))!.value;
  chooseAgent(seatAt(0), v2); chooseAgent(seatAt(1), v2);
  chooseDeck(seatAt(0), cats.name);
  expect(screen.getByText('Open · 2 seats')).toBeInTheDocument();
  chooseDeck(seatAt(1), reanimator.name);
  fireEvent.click(screen.getByRole('button', { name: 'Run batch' }));
  await waitFor(() => expect(api.startJob).toHaveBeenCalledWith(expect.objectContaining({ kind: 'playtest.batch', format: 'open', games: 5, seats: [
    { kind: 'agent', agent_id: openPilot.id, deck_id: cats.id, playbook: 'v2' }, { kind: 'agent', agent_id: openPilot.id, deck_id: reanimator.id, playbook: 'v2' }] })));
});

test('a game with only AI seats starts as one watched match, not as a table waiting for a player', async () => {
  render(<PlayHub {...props()} />);
  fireEvent.click(within(seatAt(0) as HTMLElement).getByRole('button', { name: 'AI' }));
  expect(document.querySelectorAll('.seat-card.agent')).toHaveLength(2);
  fireEvent.click(screen.getByRole('button', { name: 'Start game' }));
  await waitFor(() => expect(api.startJob).toHaveBeenCalledWith(expect.objectContaining({ kind: 'playtest.batch', games: 1 })));
});

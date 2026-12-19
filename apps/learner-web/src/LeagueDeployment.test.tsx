import {cleanup, fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {afterEach, beforeEach, expect, test, vi} from 'vitest';
import {LeagueHub} from './PlayerApp';
import {leaguePoolDecks,poolAgentStatus} from './AgentLeaguePool';
import * as api from './api';
import {agentChoices} from './agent-choices';

vi.mock('./api', async original => ({
  ...await original<typeof import('./api')>(),
  syncDeckWorkspace:vi.fn(), prepareLeagueDecks:vi.fn(), startJob:vi.fn(),
  loadLeagueQueue:vi.fn(), saveLeagueQueue:vi.fn(), appendLeagueQueueEntry:vi.fn(),
  controlLeagueQueue:vi.fn(), removeLeagueQueueEntry:vi.fn(),
}));
const account={configured:true,valid:true,reason:'Connected'};
const competition={versionId:'legacy-v1',name:'Legacy League',status:'active',format:'Legacy',timeControl:'1s'};
const deck:api.DeckSummary={id:'published-v1',name:'Tempo',format:'legacy',version:1,colors:['U'],playableCardCount:60};
const agent:api.ProgrammaticAgent={
  schemaVersion:'deepdeck-programmatic-agent/v1',id:'pilot-1',name:'Tempo pilot',description:'',format:'legacy',profile:'balanced',
  deckVersionIds:[deck.id],decks:[deck],heuristics:{},
  strategyGraph:{version:'v1',archetypeMix:{aggro:0,tempo:1,midrange:0,control:0,combo:0},deckAdaptation:1,weights:{},temperature:0,seed:0,patterns:[]},
  cardPreferences:{prefer:[],avoid:[],holdForInteraction:[]},strategyNotes:'',revisionReason:'',revision:1,createdAt:'',updatedAt:'',
};
let queue:api.LeagueQueue;
const entry=(id='pilot-1'):api.LeagueQueueEntry=>({id:`entry-${id}`,agentId:id,name:id==='pilot-1'?'Tempo pilot':'Second pilot',format:'legacy',competitionVersionId:competition.versionId,deckVersionIds:[deck.id],lease:{mode:'continuous'},completedMatches:0,elapsedSeconds:0,state:'queued',error:null,turn:null});
function show(overrides:Partial<React.ComponentProps<typeof LeagueHub>>={}) {
  return render(<LeagueHub account={account} siteAccount={null} agents={[agent]} competitions={[competition]} jobs={[]} refresh={vi.fn()} openSettings={vi.fn()} {...overrides}/>);
}
/** Deck first: open the Deck field and click the deck's option. */
async function pickDeck(name:RegExp=/^Tempo/) {
  await waitFor(()=>expect(screen.getByText('Adds automatically')).toBeInTheDocument());
  fireEvent.focus(screen.getByRole('combobox',{name:'Deck'}));
  fireEvent.click(within(screen.getByRole('listbox',{name:'Deck choices'})).getByRole('option',{name}));
}
async function choose(id=agent.id,league=competition.versionId) {
  await pickDeck();
  await waitFor(()=>expect(screen.getByLabelText('Agent')).toBeEnabled());
  fireEvent.change(screen.getByLabelText('Agent'),{target:{value:id}});
  fireEvent.change(screen.getByLabelText('League'),{target:{value:league}});
}
beforeEach(()=>{
  vi.resetAllMocks();
  queue={id:'queue',revision:0,status:'paused',strategy:'round_robin',entries:[],history:[],capacity:null,message:null};
  vi.mocked(api.loadLeagueQueue).mockImplementation(async()=>queue);
  vi.mocked(api.prepareLeagueDecks).mockResolvedValue({deckVersionIds:[deck.id]});
  vi.mocked(api.appendLeagueQueueEntry).mockImplementation(async(revision,draft)=>{
    expect(revision).toBe(queue.revision);
    queue={...queue,revision:revision+1,entries:[...queue.entries,{...entry(draft.agentId),...draft}]};return queue;
  });
  vi.mocked(api.controlLeagueQueue).mockImplementation(async(action,revision)=>{
    expect(revision).toBe(queue.revision);
    queue={...queue,revision:revision+1,status:action==='resume'?'running':'paused'};return queue;
  });
});
afterEach(cleanup);

test('first row is blank and mounting never publishes, appends or launches',async()=>{
  show();await waitFor(()=>expect(screen.getByText('Adds automatically')).toBeInTheDocument());
  // Deck first: the agent waits for a deck.
  expect(screen.getByLabelText('Agent')).toHaveValue('');expect(screen.getByLabelText('Agent')).toBeDisabled();
  expect(screen.getByLabelText('League')).toBeDisabled();
  expect(screen.getByRole('button',{name:'Resume pool'})).toBeDisabled();
  expect(api.appendLeagueQueueEntry).not.toHaveBeenCalled();expect(api.syncDeckWorkspace).not.toHaveBeenCalled();expect(api.startJob).not.toHaveBeenCalled();
  expect(screen.queryByText('Limit replay storage')).toBeNull();expect(screen.queryByLabelText('Deployment duration')).toBeNull();
});
test('selecting agent and League appends once, then resumes using acknowledged revision',async()=>{
  show();await choose();
  await waitFor(()=>expect(api.controlLeagueQueue).toHaveBeenCalledWith('resume',1));
  expect(api.appendLeagueQueueEntry).toHaveBeenCalledExactlyOnceWith(0,{agentId:agent.id,competitionVersionId:competition.versionId,deckVersionIds:[deck.id],lease:{mode:'continuous'}});
  expect(await screen.findByText('Waiting for a local worker')).toBeInTheDocument();
  expect(screen.getByLabelText('Agent')).toHaveValue('');expect(api.startJob).not.toHaveBeenCalled();expect(api.saveLeagueQueue).not.toHaveBeenCalled();
});
test('full account can append another agent without replacing its existing pool',async()=>{
  queue={...queue,status:'running',revision:8,entries:[entry()]};
  const second={...agent,id:'pilot-2',name:'Second pilot'};
  show({agents:[agent,second],capacity:{status:'ready',limit:1,used:1,available:0,reason:'Server'}});
  await choose(second.id);
  await waitFor(()=>expect(api.appendLeagueQueueEntry).toHaveBeenCalledOnce());
  expect(queue.entries.map(e=>e.agentId)).toEqual(['pilot-1','pilot-2']);
  expect(screen.getAllByText('Waiting for a local worker')).toHaveLength(2);
  expect(api.controlLeagueQueue).not.toHaveBeenCalled();expect(api.startJob).not.toHaveBeenCalled();
});
test('choosing a deck lists the agents that master it, with every Playbook variant, and says why one cannot join',async()=>{
  queue={...queue,entries:[{...entry(),state:'blocked',error:'This turn stopped without a confirmed receipt.'}]};
  const second={...agent,id:'pilot-2',name:'Second pilot'};
  const other={...agent,id:'pilot-4',name:'Other pilot',decks:[{...deck,id:'other-deck',name:'Burn'}],deckVersionIds:['other-deck']};
  const connected={...agent,id:'pilot-3',name:'Connected pilot'};
  const job={id:'job-1',kind:'matchmaking.agent',status:'running',model_id:'pilot-3'} as api.Job;
  const library=[agent,second,other,connected];
  show({agents:library,jobs:[job]});
  await pickDeck();
  const picker=screen.getByLabelText('Agent');
  // The free pilot of the deck is preselected; Other pilot does not master Tempo.
  expect(picker).toHaveValue('pilot-2');
  const option=(name:RegExp)=>within(picker).getByRole('option',{name}) as HTMLOptionElement;
  expect(option(/^Tempo pilot · r1.*already in the pool/).disabled).toBe(true);
  expect(option(/^Connected pilot · r1.*already connected/).disabled).toBe(true);
  expect(option(/^Second pilot · Playbook v2 · r1$/).disabled).toBe(false);
  expect(within(picker).queryByRole('option',{name:/Other pilot/})).toBeNull();
  // The same entries as every other agent picker, for the same library and deck.
  expect((within(picker).getAllByRole('option') as HTMLOptionElement[]).map(item=>item.value).filter(Boolean)).toEqual(agentChoices(library,{masters:deck.id}).map(choice=>choice.value));
});
test('the chosen Playbook variant is sent with the League entry',async()=>{
  show();await pickDeck();
  fireEvent.change(screen.getByLabelText('Agent'),{target:{value:`${agent.id}::playbook-v2`}});
  fireEvent.change(screen.getByLabelText('League'),{target:{value:competition.versionId}});
  await waitFor(()=>expect(api.appendLeagueQueueEntry).toHaveBeenCalledExactlyOnceWith(0,{agentId:agent.id,competitionVersionId:competition.versionId,deckVersionIds:[deck.id],lease:{mode:'continuous'},playbook:'v2'}));
});
test('the deck list marks League errors and warnings before anything is sent',async()=>{
  const illegal={...deck,id:'illegal',name:'Banned',legality:{status:'illegal' as const,problems:['Too many copies of Brainstorm'],changes:[]}};
  const adjusted={...deck,id:'adjusted',name:'Trimmed',legality:{status:'adjusted' as const,problems:[],changes:[{name:'Mana Drain',section:'main',reason:'banned',quantity:1}]}};
  const draft={...deck,id:'localdeck-new',name:'Draft',legality:{status:'ok' as const,problems:[],changes:[]}};
  const orphan={...deck,id:'orphan',name:'Orphan',legality:{status:'ok' as const,problems:[],changes:[]}};
  const pilot={...agent,decks:[deck,illegal,adjusted,draft],deckVersionIds:[deck.id,'illegal','adjusted','localdeck-new']};
  show({agents:[pilot],decks:[orphan]});
  await waitFor(()=>expect(screen.getByText('Adds automatically')).toBeInTheDocument());
  fireEvent.focus(screen.getByRole('combobox',{name:'Deck'}));
  const list=screen.getByRole('listbox',{name:'Deck choices'});
  // Decks with warnings or errors are hidden until the player shows them.
  expect(within(list).queryByRole('option',{name:/^Banned|^Trimmed/})).toBeNull();
  fireEvent.click(within(list).getByRole('button',{name:'Show 2 decks with warnings or errors'}));
  const row=(name:string)=>within(list).getByRole('option',{name:new RegExp(`^${name}`)});
  expect(row('Banned')).toHaveAttribute('aria-disabled','true');expect(row('Banned')).toHaveTextContent('⛔ Not legal in Legacy: Too many copies of Brainstorm');
  expect(row('Trimmed')).toHaveAttribute('aria-disabled','true');expect(row('Trimmed')).toHaveTextContent('⛔ Banned in Legacy: Mana Drain');
  expect(row('Draft')).toHaveAttribute('aria-disabled','true');expect(row('Draft')).toHaveTextContent('⛔ Private: sign in to the League site to publish it');
  expect(row('Orphan')).toHaveAttribute('aria-disabled','true');expect(row('Orphan')).toHaveTextContent('⛔ No agent masters this deck');
  expect(row('Tempo')).not.toHaveAttribute('aria-disabled');expect(row('Tempo')).toHaveTextContent('⚠ Legality not checked yet');
  fireEvent.click(row('Banned'));
  expect(screen.getByLabelText('Agent')).toBeDisabled();expect(api.appendLeagueQueueEntry).not.toHaveBeenCalled();
});
test('the library legality wins over the summary an agent saved when the deck was assigned',async()=>{
  // The agent's copy has no legality report; the library's has one, so nothing reads "not checked yet".
  show({agents:[agent],decks:[{...deck,legality:{status:'ok',problems:[],changes:[]}}]});
  await waitFor(()=>expect(screen.getByText('Adds automatically')).toBeInTheDocument());
  fireEvent.focus(screen.getByRole('combobox',{name:'Deck'}));
  const option=within(screen.getByRole('listbox',{name:'Deck choices'})).getByRole('option',{name:/^Tempo/});
  expect(option).not.toHaveTextContent('Legality not checked yet');
  expect(leaguePoolDecks([{...deck,legality:{status:'ok',problems:[],changes:[]}}],[agent])[0].legality?.status).toBe('ok');
});
test('League dropdown uses the selected agent format, case-insensitively',async()=>{
  show({competitions:[competition,{...competition,versionId:'cmd',name:'Commander League',format:'Commander'},{...competition,versionId:'closed',name:'Closed League',status:'closed'}]});
  await pickDeck();
  expect(screen.getByLabelText('Agent')).toHaveValue(agent.id);
  expect(screen.getByRole('option',{name:/Legacy League/})).toBeInTheDocument();
  expect(screen.queryByRole('option',{name:/Commander League|Closed League/})).toBeNull();
});
test('sending an unpublished deck publishes it first, then sends its agent',async()=>{
  const draft={...agent,deckVersionIds:['localdeck-abc'],decks:[{...deck,id:'localdeck-abc'}]};
  let published:()=>void=()=>{};
  vi.mocked(api.syncDeckWorkspace).mockImplementation(()=>new Promise(resolve=>{published=()=>resolve({} as api.DeckWorkspace);}));
  show({agents:[draft],siteAccount:account});
  await pickDeck();
  expect(screen.getByText('Publishes the deck, then adds')).toBeInTheDocument();
  await waitFor(()=>expect(screen.getByLabelText('League')).toBeEnabled());
  fireEvent.change(screen.getByLabelText('League'),{target:{value:competition.versionId}});
  expect(await screen.findByText('Publishing deck…')).toBeInTheDocument();
  // The deck's own Publish path, which never replaces a conflicting site version.
  expect(api.syncDeckWorkspace).toHaveBeenCalledExactlyOnceWith('localdeck-abc','publish',false,1);
  expect(api.prepareLeagueDecks).not.toHaveBeenCalled();expect(api.appendLeagueQueueEntry).not.toHaveBeenCalled();
  published();
  await waitFor(()=>expect(api.appendLeagueQueueEntry).toHaveBeenCalledOnce());
  expect(api.prepareLeagueDecks).toHaveBeenCalledWith(['localdeck-abc']);
  expect(vi.mocked(api.appendLeagueQueueEntry).mock.calls[0][1].deckVersionIds).toEqual(['localdeck-abc']);
});
test('a failed publication names the deck, sends nothing and leaves the row retryable',async()=>{
  const draft={...agent,deckVersionIds:['localdeck-abc'],decks:[{...deck,id:'localdeck-abc'}]};
  vi.mocked(api.syncDeckWorkspace).mockRejectedValueOnce(new api.ApiError('The site draft changed since your last sync. Download its changes or explicitly replace it with this local version.',409));
  show({agents:[draft],siteAccount:account});await choose();
  expect(await screen.findByRole('alert')).toHaveTextContent('Tempo could not be published: The site draft changed since your last sync.');
  expect(screen.getByRole('alert')).not.toHaveTextContent('Refresh');
  expect(api.prepareLeagueDecks).not.toHaveBeenCalled();expect(api.appendLeagueQueueEntry).not.toHaveBeenCalled();
  expect(screen.queryByText('Refresh to reconcile')).toBeNull();
  // No refresh: choosing the League again retries, and still never forces the site version.
  expect(screen.getByLabelText('League')).toHaveValue('');
  await waitFor(()=>expect(screen.getByLabelText('League')).toBeEnabled());
  vi.mocked(api.syncDeckWorkspace).mockResolvedValueOnce({} as api.DeckWorkspace);
  fireEvent.change(screen.getByLabelText('League'),{target:{value:competition.versionId}});
  await waitFor(()=>expect(api.appendLeagueQueueEntry).toHaveBeenCalledOnce());
  expect(vi.mocked(api.syncDeckWorkspace).mock.calls.map(call=>call[2])).toEqual([false,false]);
});
test('only the selected deck is checked and sent, not the agent\'s other decks',async()=>{
  // The pilot also masters an unpublished draft; sending its published deck never touches it.
  const draft={...deck,id:'localdeck-mill',name:'Mono blue mill'};
  const pilot={...agent,deckVersionIds:['localdeck-mill',deck.id],decks:[draft,deck]};
  show({agents:[pilot],siteAccount:account});await choose();
  await waitFor(()=>expect(api.appendLeagueQueueEntry).toHaveBeenCalledOnce());
  expect(api.prepareLeagueDecks).toHaveBeenCalledExactlyOnceWith([deck.id]);
  expect(api.syncDeckWorkspace).not.toHaveBeenCalled();
  expect(vi.mocked(api.appendLeagueQueueEntry).mock.calls[0][1].deckVersionIds).toEqual([deck.id]);
});
test('API key alone does not authorize publication of private drafts',async()=>{
  show({agents:[{...agent,deckVersionIds:['localdeck-abc'],decks:[{...deck,id:'localdeck-abc'}]}]});
  await waitFor(()=>expect(screen.getByText('Adds automatically')).toBeInTheDocument());
  fireEvent.focus(screen.getByRole('combobox',{name:'Deck'}));
  const draft=within(screen.getByRole('listbox',{name:'Deck choices'})).getByRole('option',{name:/^Tempo/});
  expect(draft).toHaveAttribute('aria-disabled','true');expect(draft).toHaveTextContent('sign in to the League site');
  fireEvent.click(draft);
  expect(api.appendLeagueQueueEntry).not.toHaveBeenCalled();expect(api.syncDeckWorkspace).not.toHaveBeenCalled();
});
test('missing mastered deck blocks append and publication',async()=>{
  show({agents:[{...agent,decks:[{...deck,unavailable:true}]}]});
  await waitFor(()=>expect(screen.getByText('Adds automatically')).toBeInTheDocument());
  fireEvent.focus(screen.getByRole('combobox',{name:'Deck'}));
  expect(within(screen.getByRole('listbox',{name:'Deck choices'})).getByRole('option',{name:/^Tempo/})).toHaveTextContent('⛔ Not on this computer');
  expect(api.appendLeagueQueueEntry).not.toHaveBeenCalled();expect(api.syncDeckWorkspace).not.toHaveBeenCalled();
});
test('deck preparation failure does not append and leaves the row retryable without a refresh',async()=>{
  vi.mocked(api.prepareLeagueDecks).mockRejectedValueOnce(new api.ApiError('Deck changed on site',409));
  show({siteAccount:account});await choose();
  expect(await screen.findByRole('alert')).toHaveTextContent('Deck changed on site');
  expect(api.appendLeagueQueueEntry).not.toHaveBeenCalled();
  expect(screen.queryByText('Refresh to reconcile')).toBeNull();
  await waitFor(()=>expect(screen.getByLabelText('League')).toBeEnabled());
  expect(screen.getByLabelText('Agent')).toHaveValue(agent.id);
  fireEvent.change(screen.getByLabelText('League'),{target:{value:competition.versionId}});
  await waitFor(()=>expect(api.appendLeagueQueueEntry).toHaveBeenCalledOnce());
});
test('uncertain append never retries automatically, even after error dismissal',async()=>{
  vi.mocked(api.appendLeagueQueueEntry).mockRejectedValueOnce(new TypeError('Connection lost'));
  show();await choose();
  expect(await screen.findByRole('alert')).toHaveTextContent('could not be confirmed');
  expect(screen.getByLabelText('Agent')).toBeDisabled();
  fireEvent.click(screen.getByRole('button',{name:'Dismiss League pool error'}));
  expect(screen.getByLabelText('Agent')).toBeDisabled();expect(api.appendLeagueQueueEntry).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole('button',{name:'Refresh League'}));
  await waitFor(()=>expect(screen.getByLabelText('Agent')).toBeEnabled());
  expect(api.appendLeagueQueueEntry).toHaveBeenCalledOnce();
});
test('accepted append stays visible if resume cannot be confirmed',async()=>{
  vi.mocked(api.controlLeagueQueue).mockRejectedValueOnce(new TypeError('Lost response'));
  show();await choose();
  expect(await screen.findByRole('alert')).toHaveTextContent('Agent added; pool activation could not be confirmed');
  expect(screen.getByText('Paused')).toBeInTheDocument();expect(api.appendLeagueQueueEntry).toHaveBeenCalledOnce();
});
test('library refresh failure never turns acknowledged addition into a resubmission',async()=>{
  show({refresh:()=>Promise.reject(new Error('Library unavailable'))});await choose();
  expect(await screen.findByText(/The library could not refresh/)).toBeInTheDocument();
  expect(api.appendLeagueQueueEntry).toHaveBeenCalledOnce();expect(screen.getByText('Waiting for a local worker')).toBeInTheDocument();
});
test('server alone defines places and no editable local cap exists',async()=>{
  show({capacity:{status:'ready',limit:37,used:7,available:30,reason:'Server quota'}});
  expect(screen.getByRole('status',{name:'League places'})).toHaveTextContent('7 / 37 used');
  expect(screen.queryByRole('spinbutton')).toBeNull();
});
test('unverified capacity is never advertised as a plan limit',()=>{
  show({capacity:{status:'unsupported',limit:null,used:null,available:null,reason:'Capacity not reported'}});
  expect(screen.getByRole('status',{name:'League places'})).toHaveTextContent('Not verified');
  expect(screen.getByRole('status',{name:'League places'})).not.toHaveTextContent('Compare Patreon plans');
});
test('active agent cannot be removed or offered again',async()=>{
  queue={...queue,status:'running',entries:[{...entry(),state:'playing',turn:{dispatchId:'d',sequence:1,jobId:'job',createdAt:''}}]};show();
  expect(await screen.findByRole('button',{name:'Remove Tempo pilot'})).toBeDisabled();
  expect((screen.getByRole('option',{name:/^Tempo pilot · r1 · already in the pool/}) as HTMLOptionElement).disabled).toBe(true);
  expect(api.removeLeagueQueueEntry).not.toHaveBeenCalled();
});
test('removal is a scoped revision-checked entry operation, not pool replacement',async()=>{
  queue={...queue,entries:[entry()]};vi.mocked(api.removeLeagueQueueEntry).mockResolvedValue({...queue,entries:[],revision:1});show();
  fireEvent.click(await screen.findByRole('button',{name:'Remove Tempo pilot'}));
  await waitFor(()=>expect(api.removeLeagueQueueEntry).toHaveBeenCalledWith('entry-pilot-1',0));
  expect(api.saveLeagueQueue).not.toHaveBeenCalled();
});
test('a pausing pool does not get automatically resumed by an addition',async()=>{
  queue={...queue,status:'pausing'};show();await choose();
  await waitFor(()=>expect(api.appendLeagueQueueEntry).toHaveBeenCalledOnce());
  expect(api.controlLeagueQueue).not.toHaveBeenCalled();
});
test('local turn is not confused with server admission or competition',()=>{
  const playing={...entry(),state:'playing' as const,turn:{dispatchId:'d',sequence:1,jobId:'job',createdAt:''}};
  const worker={id:'job',kind:'matchmaking.agent',status:'running',details:{leagueRun:{activeEntries:0,completedEntries:0,maxMatches:null,durationSeconds:null}}} as api.Job;
  expect(poolAgentStatus(playing,[])).toBe('Checking local worker');
  expect(poolAgentStatus(playing,[worker])).toBe('Connecting to League');
  expect(poolAgentStatus(playing,[{...worker,details:{leagueRun:{...worker.details!.leagueRun!,serverRegistered:true}}}])).toBe('Connected — checking tournament');
  expect(poolAgentStatus(playing,[{...worker,details:{leagueRun:{...worker.details!.leagueRun!,activeEntries:1}}}])).toBe('Competition status unavailable');
});

test('one grid distinguishes paused, local worker, registration, running match and between-round waits',async()=>{
  const playing={...entry(),state:'playing' as const,turn:{dispatchId:'d',sequence:1,jobId:'job',createdAt:''}};
  const report={completedEntries:0,activeEntries:1,maxMatches:null,durationSeconds:null,serverRegistered:true,eventRegistered:true,phase:'registration' as const};
  const worker={id:'job',kind:'matchmaking.agent',status:'running',details:{leagueRun:report}} as api.Job;
  expect(poolAgentStatus(entry(),[],queue)).toBe('Paused');
  expect(poolAgentStatus(playing,[{...worker,status:'queued'}])).toBe('Waiting for a local worker');
  expect(poolAgentStatus(playing,[worker])).toBe('Queued for tournament');
  for(const [patch,label] of [
    [{phase:'season',matchStatus:'running'},'Playing — season'],
    [{phase:'playoffs',matchStatus:'running'},'Playing — playoffs'],
    [{phase:'season',matchStatus:'scheduled'},'Waiting for a match worker'],
    [{phase:'season',matchStatus:null},'Waiting for the next match'],
    [{eventRegistered:false,phase:null,waitingForRegistration:true},'Waiting for the next Legacy tournament'],
    [{interventionRequired:true},'Tournament needs intervention'],
    [{serverRegistered:false},'Reconnecting to League'],
  ] as const)expect(poolAgentStatus(playing,[{...worker,details:{leagueRun:{...report,...patch}}}])).toBe(label);
  queue={...queue,status:'running',entries:[playing]};show({jobs:[worker]});
  expect(await screen.findByText('Queued for tournament')).toBeInTheDocument();
  expect(screen.getAllByRole('table')).toHaveLength(1);
  expect(screen.queryByText('Waiting pool')).toBeNull();expect(screen.queryByText('Connected to League')).toBeNull();
});

test('registration countdown uses server clock rather than the viewer clock',async()=>{
  queue={...queue,status:'running',entries:[{...entry(),state:'playing',turn:{dispatchId:'d',sequence:1,jobId:'job',createdAt:''}}]};
  const worker={id:'job',kind:'matchmaking.agent',status:'running',details:{leagueRun:{completedEntries:0,activeEntries:1,maxMatches:null,durationSeconds:null,serverRegistered:true,eventRegistered:true,phase:'registration',serverNow:'2000-01-01T12:00:00Z',registrationClosesAt:'2000-01-01T12:30:00Z'}}} as api.Job;
  show({jobs:[worker]});
  expect(await screen.findByRole('timer')).toHaveTextContent('30:00 until registration closes');
});

test('an explicit maintenance hold preserves the place without a misleading start countdown',async()=>{
  const reason='Engine maintenance: correcting section-only sideboards.';
  queue={...queue,status:'running',entries:[{...entry(),state:'playing',turn:{dispatchId:'d',sequence:1,jobId:'job',createdAt:''}}]};
  const worker={id:'job',kind:'matchmaking.agent',status:'running',details:{leagueRun:{completedEntries:0,activeEntries:1,maxMatches:null,durationSeconds:null,serverRegistered:true,eventRegistered:true,phase:'registration',interventionRequired:true,statusReason:reason,serverNow:'2000-01-01T12:00:00Z',registrationClosesAt:'2000-01-01T12:30:00Z'}}} as api.Job;
  show({jobs:[worker]});
  expect(await screen.findByText('League maintenance — place reserved')).toBeInTheDocument();
  expect(screen.getByText(reason)).toBeInTheDocument();
  expect(screen.queryByRole('timer')).toBeNull();
  expect(api.controlLeagueQueue).not.toHaveBeenCalled();
});
test('older controllers are never offered unsupported format rotation',async()=>{
  show();await waitFor(()=>expect(screen.getByLabelText('Rotation')).toBeEnabled());
  expect(screen.queryByRole('option',{name:'Respect format'})).toBeNull();
});
test('format-capable controllers preserve allocation when changing rotation',async()=>{
  queue={...queue,formatSeats:{legacy:2,commander:2}};
  vi.mocked(api.saveLeagueQueue).mockImplementation(async value=>({...queue,...value} as api.LeagueQueue));
  show();await waitFor(()=>expect(screen.getByLabelText('Rotation')).toBeEnabled());
  fireEvent.change(screen.getByLabelText('Rotation'),{target:{value:'respect_format'}});
  await waitFor(()=>expect(api.saveLeagueQueue).toHaveBeenCalledWith({revision:0,strategy:'respect_format',entries:[],formatSeats:{legacy:2,commander:2}}));
});
test('format allocation is checked against authoritative account capacity',async()=>{
  queue={...queue,formatSeats:{legacy:1,commander:1}};
  show({capacity:{status:'ready',limit:2,used:0,available:2,reason:'Server'}});
  await waitFor(()=>expect(screen.getByLabelText('Rotation')).toBeEnabled());
  fireEvent.click(screen.getByText('Places by format'));
  fireEvent.change(screen.getByLabelText('legacy places'),{target:{value:'2'}});
  fireEvent.blur(screen.getByLabelText('legacy places'));
  expect(screen.getByRole('alert')).toHaveTextContent('cannot exceed');
  expect(api.saveLeagueQueue).not.toHaveBeenCalled();
});

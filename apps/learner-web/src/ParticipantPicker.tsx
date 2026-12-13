import type { DeckSummary, ProgrammaticAgent } from './api';
import AgentPicker, { type AgentChoice } from './AgentPicker';
import DeckPicker from './DeckPicker';

export function ParticipantKindPicker({kind, onChange, humanDisabled = false}: {kind: 'human' | 'agent'; onChange: (kind: 'human' | 'agent') => void; humanDisabled?: boolean}) {
  return <div className="seat-kind" aria-label="Participant type"><button type="button" className={kind === 'human' ? 'active' : ''} aria-pressed={kind === 'human'} disabled={humanDisabled} onClick={() => onChange('human')}>Player</button><button type="button" className={kind === 'agent' ? 'active' : ''} aria-pressed={kind === 'agent'} onClick={() => onChange('agent')}>AI</button></div>;
}

export function ParticipantDeckPicker({kind, agentId, playbook = false, deckId, agents, decks, format, onAgent, onDeck, onImported, prefix = ''}: {
  kind: 'human' | 'agent'; agentId: string; playbook?: boolean; deckId: string; agents: ProgrammaticAgent[]; decks: DeckSummary[]; format: 'legacy' | 'commander';
  onAgent: (choice: AgentChoice) => void; onDeck: (id: string) => void; onImported: () => void | Promise<void>; prefix?: string;
}) {
  return <>
    {kind === 'agent' && <AgentPicker ariaLabel={`${prefix}agent`} help="Choose a saved programmatic AI that supports this game format. Its mastered decks determine the choices below. A Playbook variant plays the same pilot steered by its deck's shared playbook." agents={agents} agentId={agentId} playbook={playbook} onChange={onAgent} />}
    <DeckPicker variant="compact" ariaLabel={`${prefix}deck`} decks={decks} value={deckId} onChange={onDeck} filters={kind === 'human' ? {format} : undefined}
      help={kind === 'human' ? 'Choose a local or imported deck, or Browse the local and League library.' : 'Choose a mastered deck, or draw a random mastered deck separately for every match, including matches in a playoff series.'}
      extraOptions={kind === 'agent' ? [{value: 'random', label: 'Random from mastered decks · each match'}] : []}
      browse={kind === 'human' ? {format, onImported} : undefined} />
  </>;
}

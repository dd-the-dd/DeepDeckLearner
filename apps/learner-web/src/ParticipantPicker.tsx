import type { DeckSummary, ProgrammaticAgent } from './api';
import AgentPicker, { type AgentChoice } from './AgentPicker';
import DeckPicker from './DeckPicker';
import { deckIssues } from './deck-readiness';
import type { DeckFormat } from './deck-search';
import type { PlaybookChoice } from './playbook-variant';

export function ParticipantKindPicker({kind, onChange, humanDisabled = false}: {kind: 'human' | 'agent'; onChange: (kind: 'human' | 'agent') => void; humanDisabled?: boolean}) {
  return <div className="seat-kind" aria-label="Participant type"><button type="button" className={kind === 'human' ? 'active' : ''} aria-pressed={kind === 'human'} disabled={humanDisabled} onClick={() => onChange('human')}>Player</button><button type="button" className={kind === 'agent' ? 'active' : ''} aria-pressed={kind === 'agent'} onClick={() => onChange('agent')}>AI</button></div>;
}

/** Competition entrant pickers, deck first. `agents` is the whole library; the picker keeps the
 * format's agents. `decks` for an AI entrant: every deck an available agent masters. A random agent or deck is drawn once, from the tournament seed,
 * when the competition starts and kept for all its matches. "Every deck" asks the caller to
 * expand the entrant into one entrant per mastered deck. */
export function ParticipantDeckPicker({kind, agentId, playbook = false, deckId, agents, decks, format, onAgent, onDeck, onImported, prefix = '', includeFlagged}: {
  kind: 'human' | 'agent'; agentId: string; playbook?: PlaybookChoice; deckId: string; agents: ProgrammaticAgent[]; decks: DeckSummary[]; format: DeckFormat;
  onAgent: (choice: AgentChoice) => void; onDeck: (id: string) => void; onImported: () => void | Promise<void>; prefix?: string;
  /** The field's "Include decks with warnings or errors" choice; omitted, the picker offers its own. */
  includeFlagged?: boolean;
}) {
  const randomAgent = agentId === 'random';
  // Deck first: once a deck is fixed, the agent picker lists only the agents that master it.
  const fixedDeck = kind === 'agent' && deckId && deckId !== 'random' && deckId !== 'every' ? deckId : undefined;
  return <>
    <DeckPicker variant="compact" ariaLabel={`${prefix}deck`} decks={randomAgent ? [] : decks} value={deckId} onChange={onDeck} filters={kind === 'human' ? {format} : undefined}
      help={kind === 'human' ? 'Choose a local or imported deck, or Browse the local and League library.' : 'Choose a mastered deck, or a random mastered deck drawn once when the competition starts and kept for all its matches. Every deck enters this pilot once per mastered deck.'}
      issues={deck => deckIssues(deck, {kind: 'local'})} extraOptions={kind === 'agent' ? [{value: 'random', label: 'Random from mastered decks · drawn at start'}, ...(!randomAgent && decks.length > 1 ? [{value: 'every', label: 'Every deck · one entrant per mastered deck'}] : [])] : []}
      browse={kind === 'human' ? {format, onImported} : undefined} includeFlagged={includeFlagged} />
    {kind === 'agent' && <AgentPicker className="entrant-agent" ariaLabel={`${prefix}agent`} help="Choose a saved programmatic AI that supports this game format, or a random one drawn once when the competition starts. Its mastered decks determine the choices below. A Playbook variant plays the same pilot steered by its deck's shared playbook; Playbook v2 also scores each cast in equity." agents={agents} format={format} masters={fixedDeck} agentId={agentId} playbook={playbook} onChange={onAgent} randomLabel="Random agent · drawn at start" />}
  </>;
}

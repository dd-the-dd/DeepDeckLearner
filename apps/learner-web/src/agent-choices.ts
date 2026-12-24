import type { ProgrammaticAgent } from './api';
import { agentChoiceLabel, agentOptionValue, agentUnavailable, DEFAULT_PLAYBOOK, PLAYBOOK_VARIANTS, supportsPlaybookVariant, type PlaybookChoice } from './playbook-variant';

/** The one list every agent picker shows (Play seats, competition entrants and Default agent,
 * the League pool). Each screen describes its context; the agents, their order, their Playbook
 * variants, labels and availability all come from here, so two screens given the same inputs
 * list the same agents. */
export type AgentChoiceContext = {
  /** Keep only these formats, in this order (one optgroup each when more than one is listed). Omit for every format. */
  format?: string | readonly string[];
  /** Keep only the agents that master this deck (an available copy): the deck is chosen first. */
  masters?: string;
  /** An extra screen filter, for example the Play seat's tag and collection filters. */
  include?: (agent: ProgrammaticAgent) => boolean;
  /** true lists the Playbook, Playbook v2 and Playbook v3.1 variants next to each pilot that supports them; false hides them;
   * a string lists them disabled with that reason (where they cannot run yet, such as the League). */
  variants?: boolean | string;
  /** A reason this screen cannot use the choice now ("already in the pool"): the option stays listed, disabled, with the reason. */
  disabledReason?: (agent: ProgrammaticAgent, playbook: PlaybookChoice) => string | undefined;
  /** A note that does not disable the option ("Switches to a Commander table"). */
  note?: (agent: ProgrammaticAgent) => string | undefined;
  /** An agent listed even when it is not a general agent: the screen's current choice, so a saved
   * deck pilot still shows what it is. */
  keep?: string;
};

export type AgentChoiceOption = {
  /** The `<option>` value: the agent id, with `::playbook`, `::playbook-v2` or `::playbook-v3.1` for a variant. */
  value: string;
  agent: ProgrammaticAgent;
  playbook: PlaybookChoice;
  label: string;
  disabled: boolean;
  /** Why the option is disabled, when it is. */
  reason?: string;
};

const UNAVAILABLE = 'unavailable';

/** The agent can pilot this deck: it masters an available copy of it. */
export const mastersDeck = (agent: ProgrammaticAgent, deckId: string) => agent.decks.some(deck => deck.id === deckId && !deck.unavailable);
/** A general agent plays many decks: its format pilot, or an agent that masters several decks
 * (a frozen benchmark opponent is not one).
 * The pickers list only these (a deck's own "X Pilot" stays saved, not offered); a format, or a
 * deck, that no general agent covers lists its other agents, so a choice is never a dead end. */
export const isGeneralAgent = (agent: ProgrammaticAgent) => (agent.tags ?? []).includes(FORMAT_PILOT_TAG) || (agent.decks.length > 1 && !(agent.tags ?? []).includes('benchmark-opponent'));
const formatsOf = (format: AgentChoiceContext['format']) => format === undefined ? undefined : typeof format === 'string' ? [format] : format;

/** Every pilot of the context and its variants, grouped by format in the context's order (else the
 * library's), each format keeping the library's agent order. */
export function agentChoices(agents: ProgrammaticAgent[], context: AgentChoiceContext = {}): AgentChoiceOption[] {
  const { masters, include, variants = true, disabledReason, note, keep } = context;
  const wanted = formatsOf(context.format);
  const formats = wanted ?? [...new Set(agents.map(agent => agent.format))];
  return formats.flatMap(format => {
    const listed = agents.filter(agent => agent.format === format && (!masters || mastersDeck(agent, masters)) && (!include || include(agent)));
    const general = listed.some(agent => isGeneralAgent(agent) && !agentUnavailable(agent));
    return listed.filter(agent => !general || isGeneralAgent(agent) || agent.id === keep);
  }).flatMap(agent => {
    const playbooks: PlaybookChoice[] = [false, ...(variants !== false && supportsPlaybookVariant(agent) ? PLAYBOOK_VARIANTS : [])];
    return playbooks.map(playbook => {
      const reason = (agentUnavailable(agent) ? UNAVAILABLE : undefined)
        ?? (playbook && typeof variants === 'string' ? variants : undefined)
        ?? disabledReason?.(agent, playbook);
      // "unavailable" is already in the base label; other reasons and notes follow it.
      const extra = [reason !== UNAVAILABLE ? reason : undefined, note?.(agent)].filter(Boolean).map(text => ` · ${text}`).join('');
      return { value: agentOptionValue(agent.id, playbook), agent, playbook, label: `${agentChoiceLabel(agent, playbook).replace(/(Playbook v5 [a-z ]+) 10s/, '$1')}${extra}`, disabled: !!reason, reason };
    });
  });
}

/** The server tags its automatic "Legacy pilot" / "Commander pilot" (`format_pilots.py`) this way. */
export const FORMAT_PILOT_TAG = 'format-pilot';

/** The latest general agent of the agents given (pass one format's agents): its format pilot, the
 * agent that masters every imported deck, most recently updated first, in its default Playbook
 * variant, `DEFAULT_PLAYBOOK` (or the plain pilot where `variants` is false). Null when there is none available. */
export function latestGeneralAgent(agents: ProgrammaticAgent[], variants = true): { agent: ProgrammaticAgent; playbook: PlaybookChoice } | null {
  const agent = agents.filter(a => (a.tags ?? []).includes(FORMAT_PILOT_TAG) && !agentUnavailable(a))
    .sort((a, b) => String(b.updatedAt ?? '').localeCompare(String(a.updatedAt ?? '')) || (b.revision ?? 0) - (a.revision ?? 0))[0];
  return agent ? { agent, playbook: variants && supportsPlaybookVariant(agent) ? DEFAULT_PLAYBOOK : false } : null;
}

/** The agent a seat or entrant gets when it switches to AI: the latest general agent, else the
 * first available general agent, else the first available pilot (plain). Pass one format's agents. */
export function defaultAgentChoice(agents: ProgrammaticAgent[]): { agent: ProgrammaticAgent; playbook: PlaybookChoice } | null {
  const usable = agents.filter(agent => !agentUnavailable(agent));
  const first = usable.find(isGeneralAgent) ?? usable[0];
  return latestGeneralAgent(agents) ?? (first ? { agent: first, playbook: false } : null);
}

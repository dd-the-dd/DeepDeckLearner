import type { ReactNode } from 'react';
import type { ProgrammaticAgent } from './api';
import HelpTip from './HelpTip';
import { agentChoiceLabel, agentOptionValue, agentUnavailable, parseAgentOption, supportsPlaybookVariant } from './playbook-variant';

export type AgentChoice = { agentId: string; playbook: boolean };

/** The agent select shared by table seats, batch seats and competition entrants: each pilot,
 * then its "· Playbook" variant where the format supports one. `children` adds leading options
 * (for example "Local player"); `randomLabel` adds the random-agent option; `note` annotates an
 * agent (for example "Switches to a Commander table"). */
export default function AgentPicker({ label = 'Agent', ariaLabel, help, agents, agentId, playbook = false, onChange, placeholder = 'Choose an agent', randomLabel, note, children }: {
  label?: string; ariaLabel?: string; help?: string; agents: ProgrammaticAgent[]; agentId: string; playbook?: boolean;
  onChange: (choice: AgentChoice) => void; placeholder?: string; randomLabel?: string; note?: (agent: ProgrammaticAgent) => string | undefined; children?: ReactNode;
}) {
  return <label>{label}{help && <HelpTip label={ariaLabel ?? label}>{help}</HelpTip>}<select aria-label={ariaLabel} value={agentOptionValue(agentId, playbook)} onChange={event => onChange(parseAgentOption(event.target.value))}>
    <option value="">{placeholder}</option>
    {randomLabel && <option value="random">{randomLabel}</option>}
    {children}
    {agents.flatMap(agent => {
      const suffix = note?.(agent) ? ` · ${note(agent)}` : '';
      return [
        <option key={agent.id} value={agent.id} disabled={agentUnavailable(agent)}>{agentChoiceLabel(agent)}{suffix}</option>,
        ...(supportsPlaybookVariant(agent) ? [<option key={`${agent.id}:playbook`} value={agentOptionValue(agent.id, true)} disabled={agentUnavailable(agent)}>{agentChoiceLabel(agent, true)}{suffix}</option>] : []),
      ];
    })}
  </select></label>;
}

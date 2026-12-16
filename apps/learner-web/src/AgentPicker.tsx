import type { ReactNode } from 'react';
import type { ProgrammaticAgent } from './api';
import HelpTip from './HelpTip';
import { agentChoiceLabel, agentOptionValue, agentUnavailable, parseAgentOption, PLAYBOOK_VARIANTS, supportsPlaybookVariant, type PlaybookChoice } from './playbook-variant';

export type AgentChoice = { agentId: string; playbook: PlaybookChoice };

/** The agent select shared by table seats, batch seats and competition entrants: each pilot,
 * then its "· Playbook" and "· Playbook v2" variants where the format supports them. `children` adds leading options
 * (for example "Local player"); `randomLabel` adds the random-agent option; `note` annotates an
 * agent (for example "Switches to a Commander table"). `blocked` disables an agent this caller
 * cannot use, and `variants={false}` hides Playbook variants where only the plain pilot runs
 * (the League). Every agent stays listed so none silently vanishes. */
export default function AgentPicker({ label = 'Agent', ariaLabel, help, agents, agentId, playbook = false, onChange, placeholder = 'Choose an agent', randomLabel, note, blocked, variants = true, disabled = false, children }: {
  label?: string; ariaLabel?: string; help?: string; agents: ProgrammaticAgent[]; agentId: string; playbook?: PlaybookChoice;
  onChange: (choice: AgentChoice) => void; placeholder?: string; randomLabel?: string; note?: (agent: ProgrammaticAgent) => string | undefined;
  blocked?: (agent: ProgrammaticAgent) => boolean; variants?: boolean; disabled?: boolean; children?: ReactNode;
}) {
  const off = (agent: ProgrammaticAgent) => agentUnavailable(agent) || !!blocked?.(agent);
  return <label>{label}{help && <HelpTip label={ariaLabel ?? label}>{help}</HelpTip>}<select aria-label={ariaLabel} disabled={disabled} value={agentOptionValue(agentId, playbook)} onChange={event => onChange(parseAgentOption(event.target.value))}>
    <option value="">{placeholder}</option>
    {randomLabel && <option value="random">{randomLabel}</option>}
    {children}
    {agents.flatMap(agent => {
      const suffix = note?.(agent) ? ` · ${note(agent)}` : '';
      return [
        <option key={agent.id} value={agent.id} disabled={off(agent)}>{agentChoiceLabel(agent)}{suffix}</option>,
        ...(variants && supportsPlaybookVariant(agent) ? PLAYBOOK_VARIANTS.map(variant => <option key={agentOptionValue(agent.id, variant)} value={agentOptionValue(agent.id, variant)} disabled={off(agent)}>{agentChoiceLabel(agent, variant)}{suffix}</option>) : []),
      ];
    })}
  </select></label>;
}

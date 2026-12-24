import type { ProgrammaticAgent } from './api';
import { agentChoices, type AgentChoiceContext } from './agent-choices';
import { formatLabel } from './deck-search';
import HelpTip from './HelpTip';
import { agentOptionValue, isTree, parseAgentOption, TREE_SECONDS, treeSeconds, withTreeSeconds, type PlaybookChoice, type TreeSeconds } from './playbook-variant';

export type AgentChoice = { agentId: string; playbook: PlaybookChoice };

/** The one agent picker of the app: Play seats, competition entrants and Default agent, and the
 * League pool. Pass the whole agent library as `agents` and describe the screen with the
 * `AgentChoiceContext` props (`format`, `include`, `variants`, `disabledReason`, `note`); the list
 * itself comes from `agentChoices`, so every screen lists the same agents for the same context.
 * Only general agents are offered (a deck's own pilot stays saved, and stays shown while it is the
 * current choice); one this screen cannot use is disabled and says why.
 *
 * The `<select>` carries `data-testid="agent-picker"` and each option's value is the agent id
 * (see `agentOptionValue`): the release browser check (`scripts/verify_player_app.py`) drives it
 * by these, never by visible text.
 *
 * - `label` / `ariaLabel` / `help`: the field's visible label, accessible name and HelpTip.
 * - `placeholder`: the empty option's text ("Choose an agent").
 * - `leading`: options before the agents, such as "Local player".
 * - `automaticLabel`: adds the "automatic" option (each deck keeps the first agent that masters it).
 * - `randomLabel`: adds the "random" option (an agent drawn from the eligible pool). */
export default function AgentPicker({ className, label = 'Agent', ariaLabel, help, agents, agentId, playbook = false, onChange, placeholder = 'Choose an agent', leading = [], automaticLabel, randomLabel, disabled = false, ...context }: {
  className?: string; label?: string; ariaLabel?: string; help?: string; agents: ProgrammaticAgent[]; agentId: string; playbook?: PlaybookChoice;
  onChange: (choice: AgentChoice) => void; placeholder?: string; leading?: Array<{ value: string; label: string }>;
  automaticLabel?: string; randomLabel?: string; disabled?: boolean;
} & AgentChoiceContext) {
  const choices = agentChoices(agents, {keep: agentId, ...context});
  const formats = [...new Set(choices.map(choice => choice.agent.format))];
  const options = (format: string) => choices.filter(choice => choice.agent.format === format)
    .map(choice => <option key={choice.value} value={choice.value} disabled={choice.disabled}>{choice.label}</option>);
  const seconds = isTree(playbook) ? treeSeconds(playbook) : undefined;
  const listed = isTree(playbook) ? withTreeSeconds(playbook, '10') : playbook;
  const chosen = (value: string) => {
    const choice = parseAgentOption(value);
    onChange(isTree(choice.playbook) && seconds ? {...choice, playbook: withTreeSeconds(choice.playbook, seconds)} : choice);
  };
  return <><label className={className}>{label}{help && <HelpTip label={ariaLabel ?? label}>{help}</HelpTip>}<select data-testid="agent-picker" aria-label={ariaLabel} disabled={disabled} value={agentOptionValue(agentId, listed)} onChange={event => chosen(event.target.value)}>
    <option value="">{placeholder}</option>
    {leading.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}
    {automaticLabel && <option value="automatic">{automaticLabel}</option>}
    {randomLabel && <option value="random">{randomLabel}</option>}
    {formats.length > 1 ? formats.map(format => <optgroup key={format} label={formatLabel(format)}>{options(format)}</optgroup>) : formats.flatMap(options)}
  </select></label>
  {isTree(playbook) && <label className={className}>Thinking time<select data-testid="agent-thinking-time" aria-label={`${ariaLabel ?? label} thinking time`} disabled={disabled} value={seconds} onChange={event => onChange({agentId, playbook: withTreeSeconds(playbook, event.target.value as TreeSeconds)})}>
    {TREE_SECONDS.map(value => <option key={value} value={value}>{value} s per decision</option>)}
  </select></label>}</>;
}

import { fireEvent, render, screen } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import AgentPicker from './AgentPicker';
import { agentChoiceLabel, formatAgents } from './playbook-variant';
import type { ProgrammaticAgent } from './api';

const agents = [
  {id: 'a', name: 'Tempo', format: 'legacy', revision: 2, decks: [{id: 'd', name: 'Delver', format: 'legacy', version: 1}]},
  {id: 'b', name: 'Gone', format: 'legacy', revision: 1, decks: [{id: 'x', name: 'Missing', format: 'legacy', version: 1, unavailable: true}]},
  {id: 'c', name: 'Bench', format: 'legacy', revision: 4, tags: ['benchmark-opponent'], decks: [{id: 'e', name: 'Burn', format: 'legacy', version: 1}]},
  {id: 'k', name: 'Cmdr', format: 'commander', revision: 1, decks: [{id: 'f', name: 'Edgar', format: 'commander', version: 1}]},
] as ProgrammaticAgent[];

test('lists the agents of the format with Playbook variants and disables unavailable ones', () => {
  const onChange = vi.fn();
  render(<AgentPicker ariaLabel="Seat agent" agents={formatAgents(agents, 'legacy')} agentId="" onChange={onChange} randomLabel="Random agent" />);
  const labels = screen.getAllByRole('option').map(option => option.textContent);
  expect(labels).toEqual(['Choose an agent', 'Random agent', 'Tempo · r2', 'Tempo · Playbook · r2', 'Tempo · Playbook v2 · r2', 'Tempo · Playbook v3.1 · r2', 'Tempo · Playbook v3.2 · r2', 'Tempo · Playbook v5 known deck · r2', 'Tempo · Playbook v5 guessed deck · r2', 'Gone · r1 · unavailable', 'Gone · Playbook · r1 · unavailable', 'Gone · Playbook v2 · r1 · unavailable', 'Gone · Playbook v3.1 · r1 · unavailable', 'Gone · Playbook v3.2 · r1 · unavailable', 'Gone · Playbook v5 known deck · r1 · unavailable', 'Gone · Playbook v5 guessed deck · r1 · unavailable', 'Bench · r4']);
  expect(screen.getByRole('option', {name: 'Gone · r1 · unavailable'})).toBeDisabled();
  // The release browser check drives every picker by this hook and by agent ids, not labels.
  expect(screen.getByTestId('agent-picker')).toBe(screen.getByLabelText('Seat agent'));
  expect(screen.getByRole('option', {name: 'Tempo · r2'})).toHaveValue('a');
  fireEvent.change(screen.getByLabelText('Seat agent'), {target: {value: 'a::playbook'}});
  expect(onChange).toHaveBeenCalledWith({agentId: 'a', playbook: true});
  fireEvent.change(screen.getByLabelText('Seat agent'), {target: {value: 'a::playbook-v2'}});
  expect(onChange).toHaveBeenLastCalledWith({agentId: 'a', playbook: 'v2'});
  fireEvent.change(screen.getByLabelText('Seat agent'), {target: {value: 'a::playbook-v3.1'}});
  expect(onChange).toHaveBeenLastCalledWith({agentId: 'a', playbook: 'v3.1'});
  expect(agentChoiceLabel(agents[3])).toBe('Cmdr · r1');
});

test('shows the selected Playbook variant and extra leading options', () => {
  render(<AgentPicker ariaLabel="Entrant" agents={agents.slice(0, 1)} agentId="a" playbook onChange={vi.fn()} leading={[{value: 'human', label: 'Local player'}]} />);
  expect(screen.getByLabelText('Entrant')).toHaveValue('a::playbook');
  expect(screen.getByRole('option', {name: 'Local player'})).toBeInTheDocument();
});

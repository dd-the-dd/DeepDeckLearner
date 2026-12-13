import { useEffect, useState } from 'react';

import { loadAgentPlaybooks, type AgentPlaybooks, type PlaybookSummary, type ProgrammaticAgent } from './api';
import { playbookLabel, topEntries } from './agent-playbook';

/** Read-only view of the agent's compiled matchup playbooks (weights, card priorities, targets,
 * obvious choices and the statistics the agent tracks during a game). */
export default function AgentPlaybook({ agent }: { agent: ProgrammaticAgent }) {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<AgentPlaybooks | null>(null);
  const [selected, setSelected] = useState(0);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!open) return;
    let active = true;
    setError('');
    void loadAgentPlaybooks(agent.id).then((value) => { if (active) { setData(value); setSelected(0); } })
      .catch((reason) => { if (active) setError(reason instanceof Error ? reason.message : 'Playbooks could not be loaded.'); });
    return () => { active = false; };
  }, [open, agent.id]);
  const items = data?.items ?? [];
  const book = items[Math.min(selected, items.length - 1)];
  return <details className="agent-advanced agent-playbook" open={open} onToggle={(event) => setOpen(event.currentTarget.open)}>
    <summary><span>Matchup playbooks</span><small>{data ? `${items.length} compiled · ${data.config.enabled ? 'in use' : 'not in use'}` : 'Read only'}</small></summary>
    <p>Compiled offline from the effect-graph matchup analysis. The agent starts from the generic playbook and blends in a matchup as it recognises the opponent.</p>
    {error && <p className="inline-error" role="alert">{error}</p>}
    {data && !items.length && <p className="agent-pattern-empty">No playbook compiled for this agent yet.</p>}
    {book && <>
      <label>Matchup <select value={selected} onChange={(event) => setSelected(Number(event.target.value))}>{items.map((item, index) => <option key={index} value={index}>{playbookLabel(item)}</option>)}</select></label>
      {book.stale && <p className="inline-notice">Compiled with older code; it is recompiled automatically on the next compile.</p>}
      <PlaybookTables book={book} />
    </>}
  </details>;
}

function PlaybookTables({ book }: { book: PlaybookSummary }) {
  const weights = Object.entries(book.weights);
  const cards = topEntries(book.cards, (row) => (row.lineValue ?? 0) + (row.cutValue ?? 0));
  const targets = topEntries(book.targets, (row) => row.threat ?? 0);
  const choices = Object.entries(book.choices);
  return <div className="agent-playbook-tables">
    <section aria-label="Node weights"><h4>Node weights</h4>{weights.length ? <ul>{weights.map(([id, value]) => <li key={id}><span>{id}</span><output>×{value.toFixed(2)}</output></li>)}</ul> : <p>Unchanged (generic playbook).</p>}</section>
    <section aria-label="Card priorities"><h4>Card priorities</h4><ul>{cards.map(([name, row]) => <li key={name}><span>{name}</span><output>{(row.lineValue ?? 0).toFixed(2)} line · {(row.cutValue ?? 0).toFixed(2)} cut</output></li>)}</ul></section>
    <section aria-label="Opponent targets"><h4>Opponent targets</h4>{targets.length ? <ul>{targets.map(([name, row]) => <li key={name}><span>{name}</span><output>{(row.threat ?? 0).toFixed(2)}{row.lineTurn ? ` · turn ${row.lineTurn}` : ''}</output></li>)}</ul> : <p>Known once the opponent is recognised.</p>}</section>
    {choices.length > 0 && <section aria-label="Obvious choices"><h4>Obvious choices</h4><ul>{choices.map(([name, row]) => <li key={name}><span>{name}</span><output>{row.options.join(' / ')} by library count</output></li>)}</ul></section>}
    <section aria-label="Tracked statistics"><h4>Tracked statistics</h4><ul>{book.stats.map((stat) => <li key={stat.id}><span><strong>{stat.id}</strong> <small>{stat.definition}</small></span><output>{stat.readBy.join(', ')}</output></li>)}</ul></section>
  </div>;
}

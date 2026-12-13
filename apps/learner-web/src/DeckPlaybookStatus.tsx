import { useEffect, useState } from 'react';

import { checkDeckPlaybook, loadDeckPlaybookStatus, type DeckPlaybookStatus as Status } from './api';
import AsyncActionButton from './AsyncActionButton';
import { playbookStatusLabel } from './playbook-variant';

/** Every Legacy deck, local, forked or imported from the League, has a shared playbook and is played
 * by any of its pilots' "· Playbook" variant. Commander has no playbook yet. */
export function DeckPlaybookPanel({ deckId, format }: { deckId: string; format?: string }) {
  const kind = (format ?? '').toLowerCase();
  if (kind === 'commander') return <div className="deck-playbook-status" aria-label="Deck playbook"><strong>Playbook</strong><small>Playbook not offered for Commander yet.</small></div>;
  if (kind !== 'legacy') return null;
  return <>
    <DeckPlaybookStatus deckId={deckId} format="legacy" />
    <small className="muted">Play it with any pilot of this deck as “&lt;pilot&gt; · Playbook”.</small>
  </>;
}

/** The deck list's small Playbook marker; the full status is on the deck panel. */
export function DeckPlaybookBadge({ playbook }: { playbook?: { offered: boolean; compiled?: boolean } }) {
  if (!playbook?.offered) return null;
  return <span className={`deck-playbook-badge${playbook.compiled ? ' compiled' : ''}`} title={playbook.compiled ? 'Playbook compiled' : 'Playbook offered: compiled at the first Playbook match'}>Playbook</span>;
}

/** The shared generic playbook of a deck: read without the Engine; "Check rules" compiles the deck
 * through the Engine and names the cards whose rules changed since the playbook was compiled. */
export default function DeckPlaybookStatus({ deckId, format, compact = false }: { deckId: string; format: string; compact?: boolean }) {
  const [status, setStatus] = useState<Status | null>(null);
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    setStatus(null); setError('');
    void loadDeckPlaybookStatus(deckId).then((value) => { if (active) setStatus(value); })
      .catch((reason) => { if (active) setError(reason instanceof Error ? reason.message : 'The playbook status is unavailable.'); });
    return () => { active = false; };
  }, [deckId]);
  async function check() {
    setChecking(true); setError('');
    try { setStatus(await checkDeckPlaybook(deckId, format)); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'The rules could not be checked.'); }
    finally { setChecking(false); }
  }
  const text = status ? playbookStatusLabel(status) : error ? '' : 'Reading the playbook status…';
  return <div className={`deck-playbook-status${compact ? ' compact' : ''}`} aria-label="Deck playbook">
    {!compact && <strong>Playbook</strong>}
    <small role="status" data-state={status?.state}>{text}</small>
    {error && <small className="inline-error" role="alert">{error}</small>}
    {!compact && <AsyncActionButton type="button" className="secondary-action" loading={checking} loadingLabel="Checking rules…" onClick={() => void check()}>Check rules</AsyncActionButton>}
  </div>;
}

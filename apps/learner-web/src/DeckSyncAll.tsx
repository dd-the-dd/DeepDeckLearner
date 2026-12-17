import { useState } from 'react';

import AsyncActionButton from './AsyncActionButton';
import { applySyncAll, loadSyncAllPlan, type SyncAllItem, type SyncAllPlan, type SyncAllReport } from './api';
import Notice from './Notice';

type Choice = 'local' | 'league' | 'skip';

const GROUPS: Array<{ action: SyncAllItem['action']; title: string }> = [
  { action: 'toLocal', title: 'Copy from the League to this computer' },
  { action: 'toLeague', title: 'Copy from this computer to the League' },
  { action: 'conflict', title: 'Changed on both sides' },
  { action: 'skip', title: 'Left out' },
];

/** "Sync all" in both directions. The server computes the plan (a dry run) and applies it; this
 * component only shows the summary, collects a choice per conflict and reports the result. */
export default function DeckSyncAll({ onSynced }: { onSynced: () => void | Promise<void> }) {
  const [plan, setPlan] = useState<SyncAllPlan | null>(null);
  const [choices, setChoices] = useState<Record<string, Choice>>({});
  const [report, setReport] = useState<SyncAllReport | null>(null);
  const [busy, setBusy] = useState<'plan' | 'apply' | ''>('');
  const [error, setError] = useState('');

  async function preview() {
    setBusy('plan'); setError(''); setReport(null);
    try { setPlan(await loadSyncAllPlan()); setChoices({}); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'The sync summary could not be prepared.'); }
    finally { setBusy(''); }
  }

  async function confirm() {
    if (!plan) return;
    setBusy('apply'); setError('');
    try { setReport(await applySyncAll(plan, choices)); setPlan(null); await onSynced(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Sync all failed. Nothing else was changed.'); }
    finally { setBusy(''); }
  }

  const work = plan ? plan.counts.toLocal + plan.counts.toLeague + plan.items.filter((item) => item.action === 'conflict' && (choices[item.key] ?? 'skip') !== 'skip').length : 0;
  return <div className="deck-sync-all">
    {!plan && <AsyncActionButton type="button" className="secondary-action" loading={busy === 'plan'} loadingLabel="Comparing…" onClick={() => void preview()}>⇅ Sync all</AsyncActionButton>}
    {plan && <section className="deck-sync-all-plan" role="dialog" aria-label="Sync all summary">
      <strong>Sync all · summary</strong>
      <p>{plan.counts.toLocal} to this computer · {plan.counts.toLeague} to the League · {plan.counts.unchanged} unchanged · {plan.counts.conflict} conflict{plan.counts.conflict === 1 ? '' : 's'}. Nothing is written until you confirm.</p>
      {GROUPS.map(({ action, title }) => {
        const items = plan.items.filter((item) => item.action === action);
        if (!items.length) return null;
        return <div key={action} className={`deck-sync-all-group ${action}`}><h4>{title} ({items.length})</h4><ul>{items.map((item) => <li key={item.key}>
          <span>{item.name}{item.siteName && item.siteName !== item.name ? ` (site: ${item.siteName})` : ''}</span>
          {item.reason && action === 'skip' && <small> · {item.reason}</small>}
          {action === 'conflict' && <select aria-label={`Keep which copy of ${item.name}`} value={choices[item.key] ?? 'skip'} onChange={(event) => setChoices((current) => ({ ...current, [item.key]: event.target.value as Choice }))}>
            <option value="skip">Skip for now</option>
            <option value="local">Keep this computer's copy</option>
            <option value="league">Keep the League copy</option>
          </select>}
        </li>)}</ul></div>;
      })}
      {plan.counts.conflict > 0 && <small>The replaced copy is backed up first.</small>}
      <div className="deck-sync-all-actions">
        <AsyncActionButton type="button" className="primary-action" loading={busy === 'apply'} loadingLabel="Syncing…" disabled={!work} onClick={() => void confirm()}>Confirm sync</AsyncActionButton>
        <button type="button" className="secondary-action" disabled={busy === 'apply'} onClick={() => setPlan(null)}>Cancel</button>
      </div>
    </section>}
    {report && <section className="deck-sync-all-report" role="status">
      <strong>Sync all done</strong>
      <p>{report.toLocal.length} copied to this computer · {report.toLeague.length} copied to the League · {report.skipped.length} skipped · {report.failed.length} failed.</p>
      {[...report.failed.map((item) => ({ ...item, label: 'Failed' })), ...report.skipped.filter((item) => item.reason).map((item) => ({ ...item, label: 'Skipped' }))].map((item) => <small key={`${item.label}:${item.key}`}>{item.label}: {item.name}{item.reason ? ` · ${item.reason}` : ''}</small>)}
      <button type="button" className="link-button" onClick={() => setReport(null)}>Close</button>
    </section>}
    {error && <Notice tone="error">{error}</Notice>}
  </div>;
}

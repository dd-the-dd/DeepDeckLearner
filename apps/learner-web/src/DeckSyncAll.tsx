import { useRef, useState } from 'react';

import AsyncActionButton from './AsyncActionButton';
import { applySyncAll, loadSyncAllPlan, setSyncExcluded, type SyncAllItem, type SyncAllPlan, type SyncAllReport } from './api';
import Notice from './Notice';
import './deck-sync-all.css';

type Choice = 'local' | 'league' | 'skip';

const GROUPS: Array<{ action: SyncAllItem['action']; title: string }> = [
  { action: 'toLocal', title: 'Copy from the League to this computer' },
  { action: 'toLeague', title: 'Copy from this computer to the League' },
  { action: 'conflict', title: 'Changed on both sides' },
  { action: 'skip', title: 'Left out' },
];

function label(item: SyncAllItem): string {
  return item.siteName && item.siteName !== item.name ? `${item.name} (site: ${item.siteName})` : item.name;
}

/** "Sync all" in both directions. The server computes the plan (a dry run) and applies it; this
 * component only shows the summary, collects a choice per conflict and reports the result. A deck
 * the player unchecks is left alone now and next time: the server keeps that on this computer. */
export default function DeckSyncAll({ onSynced }: { onSynced: () => void | Promise<void> }) {
  const [plan, setPlan] = useState<SyncAllPlan | null>(null);
  const [choices, setChoices] = useState<Record<string, Choice>>({});
  const [report, setReport] = useState<SyncAllReport | null>(null);
  const [busy, setBusy] = useState<'plan' | 'apply' | ''>('');
  const [error, setError] = useState('');
  /** The last checkbox save: a sync starts only once the choices are stored. */
  const saving = useRef<Promise<unknown>>(Promise.resolve());

  async function preview() {
    setBusy('plan'); setError(''); setReport(null);
    try { setPlan(await loadSyncAllPlan()); setChoices({}); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'The sync summary could not be prepared.'); }
    finally { setBusy(''); }
  }

  function mark(items: SyncAllItem[], excluded: boolean) {
    const keys = new Set(items.map((item) => item.key));
    setPlan((current) => current && { ...current, items: current.items.map((item) => keys.has(item.key) ? { ...item, excluded } : item) });
  }

  function choose(items: SyncAllItem[], excluded: boolean) {
    setError('');
    mark(items, excluded);
    // One save after the other, so the last click wins.
    saving.current = saving.current.then(() => setSyncExcluded(items, excluded)).catch((reason: unknown) => {
      mark(items, !excluded);
      setError(reason instanceof Error ? reason.message : 'Your choice could not be saved.');
    });
  }

  async function confirm() {
    if (!plan) return;
    setBusy('apply'); setError('');
    try { await saving.current; setReport(await applySyncAll(plan, choices)); setPlan(null); await onSynced(); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'Sync all failed. Nothing else was changed.'); }
    finally { setBusy(''); }
  }

  const chosen = plan?.items.filter((item) => !item.excluded) ?? [];
  const count = (action: SyncAllItem['action']) => chosen.filter((item) => item.action === action).length;
  const left = plan?.items.filter((item) => item.excluded && item.action !== 'unchanged' && item.action !== 'skip').length ?? 0;
  const work = count('toLocal') + count('toLeague') + chosen.filter((item) => item.action === 'conflict' && (choices[item.key] ?? 'skip') !== 'skip').length;
  return <div className="deck-sync-all">
    {!plan && <AsyncActionButton type="button" className="secondary-action" loading={busy === 'plan'} loadingLabel="Comparing…" onClick={() => void preview()}>⇅ Sync all</AsyncActionButton>}
    {plan && <section className="deck-sync-all-plan" role="dialog" aria-label="Sync all summary">
      <strong>Sync all · summary</strong>
      <p>{count('toLocal')} to this computer · {count('toLeague')} to the League · {plan.counts.unchanged} unchanged · {count('conflict')} conflict{count('conflict') === 1 ? '' : 's'}{left > 0 && ` · ${left} unchecked`}. Nothing is written until you confirm.</p>
      <small>Uncheck a deck to leave it as it is. This computer remembers it for the next syncs.</small>
      {GROUPS.map(({ action, title }) => {
        const items = plan.items.filter((item) => item.action === action);
        if (!items.length) return null;
        const checked = items.filter((item) => !item.excluded).length;
        const selectable = action !== 'skip';
        return <div key={action} className={`deck-sync-all-group ${action}`}><header><h4>{title} ({selectable && checked < items.length ? `${checked} of ${items.length}` : items.length})</h4>
          {selectable && items.length > 1 && <button type="button" className="link-button" disabled={busy === 'apply'} aria-label={`${checked ? 'Uncheck' : 'Check'} all: ${title}`} onClick={() => choose(items.filter((item) => Boolean(item.excluded) !== checked > 0), checked > 0)}>{checked ? 'Uncheck all' : 'Check all'}</button>}</header><ul>{items.map((item) => <li key={item.key} className={item.excluded ? 'unchecked' : undefined}>
          {selectable ? <label><input type="checkbox" checked={!item.excluded} disabled={busy === 'apply'} onChange={(event) => choose([item], !event.target.checked)} /><span>{label(item)}</span></label> : <span>{label(item)}</span>}
          {item.reason && action === 'skip' && <small> · {item.reason}</small>}
          {action === 'conflict' && !item.excluded && <select aria-label={`Keep which copy of ${item.name}`} value={choices[item.key] ?? 'skip'} onChange={(event) => setChoices((current) => ({ ...current, [item.key]: event.target.value as Choice }))}>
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

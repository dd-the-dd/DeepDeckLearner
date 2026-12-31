import { useEffect, useRef, useState } from 'react';

import AsyncActionButton from './AsyncActionButton';
import { loadJob, stopJob, watchRoute, type Job } from './api';
import { playbookProgressLabel } from './playbook-variant';
import Notice from './Notice';
import { preparing, preparingLabel } from './Pregame';

export function mergeObservedJob(current: Job, incoming: Job): Job {
  if (current.id !== incoming.id) return incoming;
  const progress = (job: Job) => job.status === 'queued' ? 0 : job.status === 'running' ? 1 : 2;
  if (progress(current) > progress(incoming)) return current;
  return { ...incoming, details: { ...current.details, ...incoming.details } };
}

/** How often the job is read while its table is being prepared, then once its session exists. */
const SESSION_POLL_MS = 250;
const TABLE_POLL_MS = 1000;

/** Observe the existing job; reconnecting must never launch another match. */
export default function TableLaunch({ job, onUpdate, onClose }: {
  job: Job; onUpdate: (job: Job) => void; onClose: () => void;
}) {
  const [error, setError] = useState('');
  const [stopping, setStopping] = useState(false);
  const stopRequested = useRef(false);
  const pending = ['queued', 'running'].includes(job.status);
  // Read often while the player waits for the session, which the parent then swaps
  // this view for; a finished, failed or stopped job is no longer watched at all.
  const interval = job.details?.sessionId ? TABLE_POLL_MS : SESSION_POLL_MS;
  useEffect(() => {
    if (!pending || stopping) return;
    let disposed = false;
    // Pushed over the live socket (short polls if it is down) until the session
    // exists: the parent then swaps this view for the table and this stops.
    const stop = watchRoute(`/api/v1/jobs/${encodeURIComponent(job.id)}`, interval, () => loadJob(job.id), raw => raw as Job, (latest) => {
      if (disposed || stopRequested.current) return;
      setError('');
      onUpdate(latest);
    }, (reason) => {
      if (disposed || stopRequested.current) return;
      setError(`Reconnecting to your existing table. ${reason.message || 'The local controller is unavailable.'}`);
    });
    return () => { disposed = true; stop(); };
  }, [job.id, pending, stopping, interval, onUpdate]);

  async function cancel() {
    stopRequested.current = true;
    setStopping(true); setError('');
    try { await stopJob(job.id); onClose(); }
    catch (reason) {
      stopRequested.current = false;
      setError(reason instanceof Error ? reason.message : 'The table could not be stopped.');
    } finally { setStopping(false); }
  }
  const preparation = preparing(job.details);
  const title = pending ? 'Opening your table…' : job.status === 'failed'
    ? job.details?.sessionId ? 'The table stopped with an error.' : 'Your table could not start.'
    : job.status === 'stopped' ? 'The table was stopped.' : 'This table has finished.';
  const setupIssue = !pending && job.status === 'failed'
    ? [...(job.logs ?? [])].reverse().find((line) => line.includes('The Engine could not start this table:'))
      ?.split('The Engine could not start this table:')[1]?.trim().replace(/^illegal game setup:\s*/, '').replace(/\[[a-z0-9-]+\]:\s*/g, '· ')
    : '';
  return <main className="table-launch-page"><section aria-labelledby="table-launch-title">
    <div className="table-launch-brand" aria-hidden="true">DD</div>
    <span className="page-eyebrow">DeepDeck · local play</span>
    <h1 id="table-launch-title">{title}</h1>
    <p>{pending ? 'Connecting the saved agents and opening the game on your computer. You do not need to start it again.' : 'Your saved decks and strategies are still available. Any available recording is in Replays.'}</p>
    {pending && <ol className="table-launch-steps" aria-label="Table preparation" role="status">
      <li className="done"><span aria-hidden="true">✓</span><div><strong>Setup accepted</strong><small>Your seats, decks and settings are saved.</small></div></li>
      <li className="current"><span className="async-button-spinner" aria-hidden="true" /><div><strong>{job.status === 'queued' ? 'Waiting for the local worker' : job.details?.playbook?.state === 'preparing' ? playbookProgressLabel(job) : preparation ? preparingLabel(preparation) : 'Connecting agent & Engine'}</strong><small>The table will open here as soon as it is ready.</small></div></li>
    </ol>}
    <p className="table-launch-match">{job.label}</p>
    {job.details?.playbook?.state === 'fallback' && job.details.playbook.note && <Notice role="note">{job.details.playbook.note}</Notice>}
    {error && <Notice tone="error">{error}</Notice>}
    {setupIssue && <Notice tone="error">{setupIssue}</Notice>}
    {!pending && job.logs?.length > 0 && <details><summary>Technical details</summary><pre>{job.logs.slice(-8).join('\n')}</pre></details>}
    <div className="table-launch-actions">{pending ? <>
      <AsyncActionButton type="button" loading={stopping} loadingLabel="Stopping & saving trace…" onClick={() => void cancel()}>Cancel launch</AsyncActionButton>
      <button type="button" disabled={stopping} onClick={onClose}>Keep preparing in background</button>
    </> : <button type="button" onClick={onClose}>Return to app</button>}</div>
    {pending && <small>Background tables can be reopened from Play. Cancelling stops only this table.</small>}
  </section></main>;
}

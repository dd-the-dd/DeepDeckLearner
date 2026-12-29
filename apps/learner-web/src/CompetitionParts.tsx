import { useId, useState, type ReactNode } from 'react';
import type { CompetitionMatch } from './api';
import Notice from './Notice';

/** Grey rows of the size of what is coming, so the page does not jump when it arrives. */
export function Skeleton({ label, rows, height = 44 }: { label: string; rows: number; height?: number }) {
  return <div className="part-skeleton" role="status"><span className="sr-only">Loading {label}…</span>
    {Array.from({ length: rows }, (_, i) => <i key={i} aria-hidden="true" style={{ height }} />)}</div>;
}

export function PartError({ what, error, stale, retry }: { what: string; error: string; stale: boolean; retry: () => void }) {
  return error ? <Notice tone="error" onRetry={retry}>{error} {stale ? `The ${what} shown may be out of date.` : `The ${what} could not be loaded; the rest of the page still works.`}</Notice> : null;
}

/** A section behind its title: a real button, so the keyboard and screen readers know it. */
export function Fold({ title, summary, open, onToggle, level = 4, className = '', children }: { title: ReactNode; summary?: ReactNode; open: boolean; onToggle: (open: boolean) => void; level?: 3 | 4; className?: string; children: ReactNode }) {
  const id = useId();
  const Heading = `h${level}` as 'h3' | 'h4';
  return <div className={`fold ${open ? 'is-open' : ''} ${className}`.trim()}>
    <Heading className="fold-heading"><button type="button" aria-expanded={open} aria-controls={open ? id : undefined} onClick={() => onToggle(!open)}>
      <svg viewBox="0 0 10 10" aria-hidden="true" focusable="false"><path d="M3 1.5 L7 5 L3 8.5" /></svg>
      <span className="fold-title">{title}</span>{summary && <span className="fold-summary">{summary}</span>}
    </button></Heading>
    {open && <div id={id} className="fold-body">{children}</div>}
  </div>;
}

/** A "⋯" that opens on one action, so the action never reads as a status. */
export function MoreAction({ name, action, title, className = '', children, onAct }: { name: string; action: string; title: string; className?: string; children: ReactNode; onAct: () => void }) {
  const [open, setOpen] = useState(false);
  if (!open) return <button type="button" className="standing-options" aria-label={`Options for ${name}`} aria-expanded={false} title="Options" onClick={() => setOpen(true)}>⋯</button>;
  return <button type="button" autoFocus className={`standing-disqualify ${className}`.trim()} aria-label={action} title={title} onBlur={() => setOpen(false)} onKeyDown={event => { if (event.key === 'Escape') setOpen(false); }} onClick={() => { setOpen(false); onAct(); }}>{children}</button>;
}

export const ReplayIcon = () => <svg viewBox="0 0 10 10" aria-hidden="true" focusable="false"><path d="M2.5 1.5 L8.5 5 L2.5 8.5 Z" /></svg>;

/** The score to show for a seat: series wins, else the running or final games. */
export const seatScore = (m: CompetitionMatch, seat: number): ReactNode => {
  const player = m.players[seat];
  return m.seriesWins?.[seat] ?? m.liveScore?.wins[seat] ?? m.score?.[seat] ?? (player && player === m.winner ? '✓' : '–');
};

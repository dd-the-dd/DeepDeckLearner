import { useCallback, useId, useRef, useState, type ReactNode } from 'react';
import AsyncActionButton from './AsyncActionButton';
import './confirm-panel.css';
import Notice from './Notice';

export type ConfirmPanelProps = {
  /** The question, as a sentence ("Delete “My tournament”?"). It names the dialog. */
  title: ReactNode;
  /** What will happen and what is kept. */
  children?: ReactNode;
  /** The confirm button names the action ("Delete permanently"), never just "OK". */
  confirmLabel: ReactNode;
  /** Shown on the confirm button while `busy` ("Deleting…"). */
  busyLabel?: ReactNode;
  busy?: boolean;
  /** Red confirm button, for what cannot be undone. Default true. */
  danger?: boolean;
  /** Shown inside the panel as an alert, for example why the deletion failed. */
  error?: ReactNode;
  cancelLabel?: ReactNode;
  onConfirm: () => void;
  onCancel: () => void;
  className?: string;
};

/** The app's one confirmation: an inline alertdialog next to the action it confirms, never the
 * browser's dialog. Cancel comes first and the confirm button names the action. Use it as is for
 * a confirmation with its own state (delete decks, delete a competition), or through `useConfirm`
 * to ask from inside a handler. */
export default function ConfirmPanel({ title, children, confirmLabel, busyLabel = 'Working…', busy = false, danger = true, error, cancelLabel = 'Cancel', onConfirm, onCancel, className = '' }: ConfirmPanelProps) {
  const id = useId();
  return <section className={`confirm-panel ${danger ? 'danger-zone' : ''} ${className}`.trim()} role="alertdialog" aria-labelledby={`${id}-title`} aria-describedby={children ? `${id}-text` : undefined}>
    <strong id={`${id}-title`}>{title}</strong>
    {children && <div id={`${id}-text`} className="confirm-panel-text">{children}</div>}
    {error && <Notice tone="error">{error}</Notice>}
    <div className="confirm-panel-actions">
      <button type="button" className="secondary-action" disabled={busy} onClick={onCancel}>{cancelLabel}</button>
      <AsyncActionButton type="button" className={danger ? 'danger' : 'primary-action'} loading={busy} loadingLabel={busyLabel} onClick={onConfirm}>{confirmLabel}</AsyncActionButton>
    </div>
  </section>;
}

type Question = Omit<ConfirmPanelProps, 'onConfirm' | 'onCancel' | 'busy' | 'busyLabel' | 'error'>;

/** Ask from inside a handler: `if (!await confirm.ask({title, confirmLabel})) return;`, and render
 * `{confirm.panel}` where the question belongs. One question at a time; a new one cancels the last. */
export function useConfirm(): { ask: (question: Question) => Promise<boolean>; panel: ReactNode } {
  const [question, setQuestion] = useState<Question | null>(null);
  const resolve = useRef<((value: boolean) => void) | null>(null);
  const answer = useCallback((value: boolean) => { resolve.current?.(value); resolve.current = null; setQuestion(null); }, []);
  const ask = useCallback((next: Question) => {
    resolve.current?.(false);
    setQuestion(next);
    return new Promise<boolean>((done) => { resolve.current = done; });
  }, []);
  return { ask, panel: question ? <ConfirmPanel {...question} onConfirm={() => answer(true)} onCancel={() => answer(false)} /> : null };
}

/** The one exception: a navigation guard must answer at once (browser back, opening a table), so
 * it uses the browser's dialog. Only route guards call this; everything else uses ConfirmPanel. */
export function confirmDiscard(message: string): boolean {
  return window.confirm(message);
}

import { createElement, type ReactNode, type Ref } from 'react';

import './notice.css';

export type NoticeTone = 'error' | 'warn' | 'info' | 'success';

const TONE_CLASS: Record<NoticeTone, string> = {
  error: 'inline-error',
  warn: 'inline-notice',
  info: 'inline-notice',
  success: 'inline-success',
};

const TONE_ROLE: Record<NoticeTone, 'alert' | 'status' | undefined> = {
  error: 'alert',
  warn: 'status',
  info: undefined,
  success: 'status',
};

/**
 * The one banner for errors, warnings, information and confirmations.
 *
 * Errors are announced (`role="alert"`), warnings and successes are polite
 * (`role="status"`), information is plain text. Pass `role={false}` for a line
 * inside a list that must not be announced on every render. With `onRetry` or
 * `onDismiss` the banner becomes a row: the text, then its buttons.
 */
export default function Notice({
  tone = 'info',
  children,
  as = 'p',
  role,
  label,
  onDismiss,
  onRetry,
  retryLabel = 'Retry',
  retryDisabled = false,
  className,
  ref,
  tabIndex,
}: {
  tone?: NoticeTone;
  children: ReactNode;
  as?: 'p' | 'div' | 'small';
  role?: 'alert' | 'status' | 'note' | false;
  label?: string;
  onDismiss?: () => void;
  onRetry?: () => void;
  retryLabel?: string;
  retryDisabled?: boolean;
  className?: string;
  ref?: Ref<HTMLElement>;
  tabIndex?: number;
}) {
  const actions = !!(onRetry || onDismiss);
  const classes = ['ui-notice', `ui-notice-${tone}`, TONE_CLASS[tone], actions && 'ui-notice-row', className].filter(Boolean).join(' ');
  const resolvedRole = role === false ? undefined : role ?? TONE_ROLE[tone];
  const props = { className: classes, role: resolvedRole, 'aria-label': label, ref, tabIndex };
  if (!actions) return createElement(as, props, children);
  return <div {...props} ref={ref as Ref<HTMLDivElement>}>
    <span className="ui-notice-text">{children}</span>
    {onRetry && <button type="button" className="ui-notice-retry" disabled={retryDisabled} onClick={onRetry}>{retryLabel}</button>}
    {onDismiss && <button type="button" className="ui-notice-dismiss" aria-label={`Dismiss ${label ?? 'notice'}`} title="Dismiss notification" onClick={onDismiss}>
      <span aria-hidden="true">×</span>
    </button>}
  </div>;
}

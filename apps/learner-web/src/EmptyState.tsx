import type { ReactNode } from 'react';

/**
 * The one "nothing here yet" panel: a title, one sentence on what to do next,
 * and optionally a symbol and the action that fills it.
 */
export default function EmptyState({ title, children, icon, action, className }: {
  title: ReactNode;
  children?: ReactNode;
  icon?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  return <div className={['dd-empty', className].filter(Boolean).join(' ')}>
    {icon && <span aria-hidden="true">{icon}</span>}
    <h3>{title}</h3>
    {children && <p>{children}</p>}
    {action}
  </div>;
}

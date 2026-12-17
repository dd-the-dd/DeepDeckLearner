import { useRef, type KeyboardEvent, type ReactNode } from 'react';

export type SegmentedOption<T extends string> = { value: T; label: ReactNode; ariaLabel?: string };

const STEP: Record<string, number> = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 };

/**
 * The one row of mutually exclusive choices (a view, a source, a mode).
 *
 * It is a radio group: the chosen segment is the only one in the tab order, and
 * the arrow keys, Home and End move the choice, as screen-reader users expect.
 */
export default function Segmented<T extends string>({
  options,
  value,
  onChange,
  ariaLabel,
  compact = true,
  className,
  disabled = false,
}: {
  options: readonly SegmentedOption<T>[];
  value: T;
  onChange: (value: T) => void;
  ariaLabel: string;
  compact?: boolean;
  className?: string;
  disabled?: boolean;
}) {
  const buttons = useRef<Array<HTMLButtonElement | null>>([]);
  const current = Math.max(0, options.findIndex(option => option.value === value));
  const choose = (index: number) => {
    const next = (index + options.length) % options.length;
    buttons.current[next]?.focus();
    if (options[next].value !== value) onChange(options[next].value);
  };
  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const target = event.key in STEP ? index + STEP[event.key] : event.key === 'Home' ? 0 : event.key === 'End' ? options.length - 1 : null;
    if (target === null) return;
    event.preventDefault();
    choose(target);
  };
  return <div className={['segmented', compact && 'compact', className].filter(Boolean).join(' ')} role="radiogroup" aria-label={ariaLabel}>
    {options.map((option, index) => <button key={option.value} ref={element => { buttons.current[index] = element; }} type="button" role="radio"
      aria-checked={option.value === value} aria-label={option.ariaLabel} tabIndex={index === current ? 0 : -1} disabled={disabled}
      className={option.value === value ? 'active' : ''} onClick={() => option.value !== value && onChange(option.value)} onKeyDown={event => onKeyDown(event, index)}>
      {option.label}
    </button>)}
  </div>;
}

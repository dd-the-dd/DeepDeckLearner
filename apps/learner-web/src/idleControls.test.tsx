import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';

import { CONTROLS_IDLE_MS, useIdleControls } from './idleControls';

afterEach(() => { cleanup(); vi.useRealTimers(); });

function Table({ spectator }: { spectator: boolean }) {
  const { idle, handlers } = useIdleControls(spectator);
  return <div data-testid="table" className={idle ? 'controls-idle' : ''} {...handlers} />;
}

test('the spectator dock steps aside after idle seconds and comes back on input', () => {
  vi.useFakeTimers();
  render(<Table spectator />);
  const table = screen.getByTestId('table');
  expect(table).not.toHaveClass('controls-idle');
  act(() => { vi.advanceTimersByTime(CONTROLS_IDLE_MS); });
  expect(table).toHaveClass('controls-idle');
  fireEvent.pointerMove(table);
  expect(table).not.toHaveClass('controls-idle');
  act(() => { vi.advanceTimersByTime(CONTROLS_IDLE_MS - 1); });
  fireEvent.keyDown(table, { key: 'ArrowRight' });
  act(() => { vi.advanceTimersByTime(CONTROLS_IDLE_MS - 1); });
  expect(table).not.toHaveClass('controls-idle');
});

test('a player table never hides its controls', () => {
  vi.useFakeTimers();
  render(<Table spectator={false} />);
  act(() => { vi.advanceTimersByTime(CONTROLS_IDLE_MS * 3); });
  expect(screen.getByTestId('table')).not.toHaveClass('controls-idle');
});

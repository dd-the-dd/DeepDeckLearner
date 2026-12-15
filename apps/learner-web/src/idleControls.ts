import { useCallback, useEffect, useRef, useState } from 'react';

/** How long the viewer controls stay after the last mouse or keyboard input. */
export const CONTROLS_IDLE_MS = 3000;

/**
 * Spectator tables only: the watch dock steps out of the way after a few
 * seconds without input, so it never covers the bottom player for long, and
 * comes back on any pointer or keyboard activity over the table.
 */
export function useIdleControls(enabled: boolean) {
  const [idle, setIdle] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const wake = useCallback(() => {
    clearTimeout(timer.current);
    setIdle(false);
    if (enabled) timer.current = setTimeout(() => setIdle(true), CONTROLS_IDLE_MS);
  }, [enabled]);
  useEffect(() => {
    wake();
    return () => clearTimeout(timer.current);
  }, [wake]);
  return {
    idle: enabled && idle,
    handlers: { onPointerMove: wake, onPointerDown: wake, onKeyDown: wake, onFocus: wake, onWheel: wake },
  };
}

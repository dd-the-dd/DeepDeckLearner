import { useEffect, useState } from "react";

/**
 * Rendered height of an element, kept current while it resizes (for example
 * when Pixi's bottom toolbar wraps onto a second line). 0 when there is no
 * element or the browser has no ResizeObserver.
 */
export function useObservedHeight(element: Element | null): number {
  const [height, setHeight] = useState(0);
  useEffect(() => {
    if (!element || typeof ResizeObserver === "undefined") {
      setHeight(0);
      return;
    }
    const measure = () => setHeight(Math.ceil(element.getBoundingClientRect().height));
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [element]);
  return height;
}

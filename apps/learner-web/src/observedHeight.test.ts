import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, test, vi } from "vitest";

import { useObservedHeight } from "./observedHeight";

class FakeResizeObserver {
  static instances: FakeResizeObserver[] = [];
  observed: Element[] = [];
  disconnect = vi.fn();
  constructor(readonly callback: () => void) { FakeResizeObserver.instances.push(this); }
  observe(element: Element) { this.observed.push(element); }
}

function elementWithHeight(height: { value: number }) {
  const element = document.createElement("div");
  element.getBoundingClientRect = () => ({ height: height.value } as DOMRect);
  return element;
}

afterEach(() => {
  FakeResizeObserver.instances = [];
  vi.unstubAllGlobals();
});

describe("useObservedHeight", () => {
  test("follows the toolbar height when it wraps onto another line", () => {
    vi.stubGlobal("ResizeObserver", FakeResizeObserver);
    const height = { value: 52.2 };
    const toolbar = elementWithHeight(height);
    const { result, unmount } = renderHook(() => useObservedHeight(toolbar));
    expect(result.current).toBe(53);
    expect(FakeResizeObserver.instances[0].observed).toEqual([toolbar]);

    height.value = 96;
    act(() => FakeResizeObserver.instances[0].callback());
    expect(result.current).toBe(96);

    unmount();
    expect(FakeResizeObserver.instances[0].disconnect).toHaveBeenCalled();
  });

  test("is 0 without an element, so panels keep their CSS fallback offset", () => {
    vi.stubGlobal("ResizeObserver", FakeResizeObserver);
    const { result } = renderHook(() => useObservedHeight(null));
    expect(result.current).toBe(0);
    expect(FakeResizeObserver.instances).toHaveLength(0);
  });
});

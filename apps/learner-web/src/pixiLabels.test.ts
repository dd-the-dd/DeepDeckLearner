import { describe, expect, test, vi } from "vitest";

vi.mock("@deepdeck/pixi", () => ({}));

import { PIXI_HOST_PROPS } from "./LocalPixiRenderer";
import { PIXI_LABELS } from "./pixiLabels";
// The renderer's French defaults, read from source: the package itself is mocked above.
import { defaultPixiLabels } from "../../../external/deepdeck-pixi/src/helpers/PixiLabels.mjs";

function missingKeys(defaults: unknown, ours: unknown, path = ""): string[] {
  if (typeof defaults !== "object" || defaults === null) return [];
  return Object.entries(defaults).flatMap(([key, value]) => {
    const at = path ? `${path}.${key}` : key;
    const own = (ours as Record<string, unknown> | undefined)?.[key];
    return own === undefined ? [at] : missingKeys(value, own, at);
  });
}

function texts(value: unknown): string[] {
  if (typeof value === "string") return [value];
  return Object.values(value as Record<string, unknown>).flatMap(texts);
}

describe("Pixi table text", () => {
  test("is written in the app's language, with no French left from the renderer defaults", () => {
    for (const text of texts(PIXI_LABELS)) {
      expect(text).not.toMatch(/[àâçéèêëîïôûùü]|BATTLEFIELD|Retour|Passer|Joueur|Continuer|Rust/u);
    }
    expect(PIXI_LABELS.exitToMenu).toBe("Back to lab");
  });

  test("has an English value for every label key of the pinned renderer", () => {
    expect(missingKeys(defaultPixiLabels, PIXI_LABELS)).toEqual([]);
  });

  test("hides developer text from players", () => {
    expect(PIXI_LABELS.liveHint).toBe("");
    expect(PIXI_LABELS.replayHint).toBe("");
    expect(PIXI_HOST_PROPS.showDiagnostics).toBe(false);
    expect(PIXI_HOST_PROPS.labels).toBe(PIXI_LABELS);
  });
});

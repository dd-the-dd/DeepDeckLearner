import { describe, expect, test, vi } from "vitest";

vi.mock("@deepdeck/pixi", () => ({}));

import { PIXI_HOST_PROPS } from "./LocalPixiRenderer";
import { PIXI_LABELS } from "./pixiLabels";
// The renderer's French defaults, read from source: the package itself is mocked above.
import { defaultPixiLabels } from "../../../external/deepdeck-pixi/src/helpers/PixiLabels.mjs";
import { defaultBroadcastLabels } from "../../../external/deepdeck-pixi/src/helpers/PixiBroadcastLabels.mjs";

/** `{name}`, `{de:name}` and `{count|one|other}` placeholders of a template. */
const placeholders = (text: string) => [...new Set([...text.matchAll(/\{(?:[a-z]+:)?([A-Za-z]+)(?:\|[^}]*)?\}/g)].map((m) => m[1]))].sort();

/** Templates whose English text asks for a value the renderer does not give, or drops one it gives. */
function mismatched(defaults: unknown, ours: unknown, path = ""): string[] {
  if (typeof defaults === "string") {
    return typeof ours === "string" && placeholders(defaults).join() !== placeholders(ours).join() ? [path] : [];
  }
  if (typeof defaults !== "object" || defaults === null) return [];
  return Object.entries(defaults).flatMap(([key, value]) =>
    mismatched(value, (ours as Record<string, unknown> | undefined)?.[key], path ? `${path}.${key}` : key));
}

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
    // A name never takes "'s": "Boros Humains's wins" reads wrong, so templates say "the wins for {deck}".
    expect(texts(PIXI_LABELS).filter((text) => /\}['’]s\b/u.test(text))).toEqual([]);
  });

  test("has an English value for every label key of the pinned renderer", () => {
    expect(missingKeys(defaultPixiLabels, PIXI_LABELS)).toEqual([]);
    expect(missingKeys(defaultBroadcastLabels, PIXI_LABELS.broadcast)).toEqual([]);
  });

  test("fills the same values as the renderer's templates, so no reason comes out half empty", () => {
    expect(mismatched(defaultPixiLabels, PIXI_LABELS)).toEqual([]);
    expect(mismatched(defaultBroadcastLabels, PIXI_LABELS.broadcast, "broadcast")).toEqual([]);
  });

  test("hides developer text from players", () => {
    expect(PIXI_LABELS.liveHint).toBe("");
    expect(PIXI_LABELS.prototypeHint).toBe("");
    expect(PIXI_LABELS.replayHint).toBe("");
    expect(PIXI_HOST_PROPS.showDiagnostics).toBe(false);
    expect(PIXI_HOST_PROPS.labels).toBe(PIXI_LABELS);
    // F-08: images and mana symbols only through the Learner's proxies.
    expect(PIXI_HOST_PROPS.cardBackUrl).toBe("/api/scryfall-backs/normal/0/a/0aeebaf5-8c7d-4636-9e82-8c27447861f7.jpg");
    expect(PIXI_HOST_PROPS.manaSymbolBaseUrl).toBe("/api/scryfall-symbols/card-symbols/");
  });
});

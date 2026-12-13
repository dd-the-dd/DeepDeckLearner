import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, test } from "vitest";

const styles = readFileSync(resolve(process.cwd(), "src/styles.css"), "utf8");
const playerStyles = readFileSync(resolve(process.cwd(), "src/player-app.css"), "utf8");

describe("Pixi game notes layout", () => {
  test("replay caption values keep their case and a readable size", () => {
    const value = styles.match(/\.pixi-replay-caption b\s*\{([^}]*)\}/u)?.[1] ?? "";
    expect(value).toMatch(/text-transform:\s*none/u);
    const size = Number(value.match(/font-size:\s*(\d+)px/u)?.[1] ?? 0);
    expect(size).toBeGreaterThanOrEqual(12);
  });
  test('replay header keeps a row axis when legacy mobile headers become columns', () => {
    const rule = playerStyles.match(/\.replay-theater-header\s*\{([^}]*)\}/u)?.[1] ?? '';
    expect(rule).toMatch(/flex-direction:\s*row\s*;/u);
  });
  test('saved replay allocates its flexible first row to the board, with controls below', () => {
    const rule=playerStyles.match(/\.replay-stage\s+\.pixi-replay\s*\{([^}]*)\}/u)?.[1]??'';
    // Seat/audio now live inside Pixi's bottom toolbar, not as preceding grid rows.
    expect(rule).toMatch(/grid-template-rows:\s*minmax\(0,\s*1fr\)\s+auto\s*;/u);
    expect(rule).not.toMatch(/grid-template-rows:\s*auto/u);
  });
  test("keeps the collapsed notes trigger compact on the left edge", () => {
    const notesRule = styles.match(/\.pixi-game-notes\s*\{(?<declarations>[^}]*)\}/u)
      ?.groups?.declarations ?? "";

    expect(notesRule).toMatch(/position:\s*fixed/u);
    expect(notesRule).toMatch(/left:\s*\.7rem/u);
    expect(notesRule).toMatch(/right:\s*auto/u);
    expect(notesRule).toMatch(/width:\s*auto/u);
    expect(notesRule).toMatch(/height:\s*auto/u);
    expect(notesRule).toMatch(/padding:\s*0/u);
    expect(notesRule).toMatch(/border:\s*0/u);
    expect(notesRule).toMatch(/box-shadow:\s*none/u);
  });

  test("limits the full-height sidebar treatment to the application sidebar", () => {
    expect(styles).not.toMatch(/(?:^|\n)aside\s*\{/u);
    expect(styles.match(/\.app-shell\s*>\s*aside\s*\{/gu)).toHaveLength(2);
  });

  test.each([".pixi-card-name-choice", ".pixi-target-prompt", ".pixi-action-palette"])(
    "anchors %s above the measured Pixi toolbar, which hosts the sound controls",
    (selector) => {
      const escaped = selector.replace(/[.]/gu, "\\.");
      const rules = [...styles.matchAll(new RegExp(`(?:^|[\\n{}])\\s*${escaped}\\s*\\{([^}]*)\\}`, "gu"))]
        .map((match) => match[1].match(/(?:^|;|\s)bottom:\s*([^;]+);/u)?.[1])
        .filter(Boolean);
      expect(rules.length).toBeGreaterThan(0);
      for (const bottom of rules) expect(bottom).toContain("var(--pixi-toolbar-height");
    },
  );
});

describe("Deck folders on narrow screens", () => {
  const folders = readFileSync(resolve(process.cwd(), "src/deck-folders.css"), "utf8");
  test("the folder grid stacks through an ancestor container, never its own", () => {
    // A container query cannot restyle its own container: the two-column grid
    // stayed on mobile, giving the deck detail 0px and overflowing the page.
    expect(folders).toMatch(/\.deck-library-card\s*\{[^}]*container-type:\s*inline-size/u);
    expect(folders).toMatch(/@container \(max-width: 640px\)\s*\{\s*\.deck-folders\s*\{\s*grid-template-columns:\s*1fr/u);
    expect(folders).toMatch(/@media \(max-width: 720px\)\s*\{\s*\.deck-folders\s*\{\s*grid-template-columns:\s*1fr/u);
  });
});

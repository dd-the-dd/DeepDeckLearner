import { readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, test } from 'vitest';

/**
 * One implementation per UI concept (docs/ui-components.md). Each rule names the
 * shared component and the hand-written pattern it replaced; only the owner file
 * may contain that pattern. A failure here means a copy came back: use the
 * shared component, or extend it, instead.
 */
const RULES: Array<{ concept: string; use: string; owners: string[]; pattern: RegExp }> = [
  { concept: 'confirmation', use: 'ConfirmPanel / useConfirm (confirmDiscard for route guards)', owners: ['ConfirmPanel.tsx'], pattern: /window\.confirm\(/ },
  { concept: 'notice or error banner', use: 'Notice', owners: ['Notice.tsx'], pattern: /\binline-(?:error|notice|success)\b/ },
  { concept: 'empty state', use: 'EmptyState', owners: ['EmptyState.tsx'], pattern: /\b(?:dd-empty|zone-empty)\b/ },
  { concept: 'toggle row', use: 'Segmented (FormatPicker variant="segmented" for formats)', owners: ['Segmented.tsx'], pattern: /className=["'`{]+segmented\b/ },
  { concept: 'format name', use: 'formatLabel from deck-search', owners: ['deck-search.ts'], pattern: /['"](?:Legacy|Commander)['"]\s*:\s*['"](?:Commander|Legacy)['"]/ },
  { concept: 'agent or deck list', use: 'AgentPicker (agent-choices) or DeckPicker', owners: ['AgentPicker.tsx', 'DeckPicker.tsx'], pattern: /(?:agents?|decks?)\w*(?:\??\.filter\([^)]*\))?\??\.map\(\(?\w+\)?\s*=>\s*<option/i },
];

const SOURCE = resolve(process.cwd(), 'src');
const files = readdirSync(SOURCE).filter(name => /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name));

describe('one implementation per UI concept', () => {
  test('the guard reads the app sources', () => {
    expect(files).toContain('PlayerApp.tsx');
    expect(files.length).toBeGreaterThan(50);
  });

  test.each(RULES)('$concept goes through $use', ({ owners, pattern }) => {
    const copies = files
      .filter(name => !owners.includes(name))
      .flatMap(name => readFileSync(resolve(SOURCE, name), 'utf8').split(/\r?\n/).flatMap((line, index) => pattern.test(line) ? [`${name}:${index + 1}`] : []));
    expect(copies).toEqual([]);
  });

  test.each([
    ['<p className="inline-error" role="alert">x</p>', 1],
    ['window.confirm("Leave?")', 0],
    ["{format === 'legacy' ? 'Legacy' : 'Commander'}", 4],
    ['<div className="segmented compact">', 3],
    ['{agents.map((agent) => <option key={agent.id}>', 5],
  ] as const)('each rule recognises the copy it forbids: %s', (sample, rule) => {
    expect(RULES[rule].pattern.test(sample)).toBe(true);
  });
});

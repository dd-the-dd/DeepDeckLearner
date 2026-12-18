import { describe, expect, test } from 'vitest';
import { autoMusicTheme, deckProfile, resolveMusicTheme, type ThemeCard } from './music-theme-choice';
import { MUSIC_THEME_IDS } from './music-themes';

const card = (typeLine: string, manaCost: string, quantity = 4): ThemeCard => ({ typeLine, manaCost, quantity });
const lands = (name: string) => card(`Basic Land — ${name}`, '', 20);

const DECKS: Record<string, ThemeCard[]> = {
  elves: [card('Creature — Elf Druid', '{G}'), card('Creature — Elf Warrior', '{1}{G}'), card('Creature — Elf', '{G}{G}'), card('Sorcery', '{2}{G}'), lands('Forest')],
  affinity: [card('Artifact Creature — Construct', '{4}'), card('Artifact Creature — Thopter', '{1}'), card('Artifact', '{1}'), card('Artifact — Equipment', '{2}'), card('Instant', '{U}'), card('Artifact Land', '', 12)],
  cats: [card('Creature — Cat Soldier', '{1}{W}'), card('Creature — Cat Warrior', '{1}{G}'), card('Creature — Cat', '{G}{W}'), card('Instant', '{W}'), lands('Plains')],
  zombies: [card('Creature — Zombie', '{B}'), card('Creature — Zombie Wizard', '{1}{B}'), card('Creature — Skeleton', '{B}'), card('Instant', '{1}{B}'), lands('Swamp')],
  dragons: [card('Creature — Dragon', '{4}{R}{R}'), card('Creature — Dragon', '{3}{R}'), card('Instant', '{R}'), card('Sorcery', '{1}{R}'), lands('Mountain')],
  merfolk: [card('Creature — Merfolk Wizard', '{U}'), card('Creature — Merfolk', '{U}{U}'), card('Instant', '{U}{U}'), lands('Island')],
  goblins: [card('Creature — Goblin', '{R}'), card('Creature — Goblin Warrior', '{1}{R}'), card('Creature — Goblin Shaman', '{R}'), card('Instant', '{R}'), lands('Mountain')],
  angels: [card('Creature — Angel', '{3}{W}{W}'), card('Creature — Human Cleric', '{W}'), card('Creature — Human Soldier', '{1}{W}'), card('Enchantment', '{W}'), lands('Plains')],
  monoBlueControl: [card('Instant', '{U}{U}'), card('Sorcery', '{2}{U}'), card('Creature — Sphinx', '{4}{U}{U}', 2), lands('Island')],
  burn: [card('Instant', '{R}', 12), card('Sorcery', '{R}', 8), card('Creature — Human Monk', '{R}', 4), lands('Mountain')],
};

describe('the automatic music theme', () => {
  test.each([
    ['elves', 'sylvan'], ['affinity', 'artifice'], ['cats', 'savanna'], ['zombies', 'crypt'], ['dragons', 'dragonfire'],
    ['merfolk', 'tides'], ['goblins', 'goblin'], ['angels', 'celestial'], ['monoBlueControl', 'tides'],
  ])('%s → %s', (deck, theme) => {
    expect(autoMusicTheme([DECKS[deck]])).toBe(theme);
  });

  test('two decks: a creature type outweighs a colour alone', () => {
    expect(autoMusicTheme([DECKS.goblins, DECKS.monoBlueControl])).toBe('goblin');
    expect(autoMusicTheme([DECKS.elves, DECKS.burn])).toBe('sylvan');
  });

  test('no decks, or only lands, play the Arena theme', () => {
    expect(autoMusicTheme([])).toBe('arena');
    expect(autoMusicTheme([[lands('Wastes')]])).toBe('arena');
  });

  test('the profile reads colours from mana costs and creature types from type lines, by copies', () => {
    const profile = deckProfile([card('Creature — Elf Druid', '{G/W}', 3), card('Legendary Creature — Elf Warrior // Elf Druid', '{1}{G}', 1), card('Token Creature — Elf', '', 9), { ...card('Creature — Cat', '{W}', 9), isToken: true }]);
    expect(profile.tribes.get('elf')).toBe(4 + 9);
    expect(profile.tribes.get('cat')).toBeUndefined();
    expect(profile.colors.G).toBeCloseTo(4 / 7);
    expect(profile.colors.W).toBeCloseTo(3 / 7);
  });
});

describe('the theme setting', () => {
  test('Auto follows the decks, a named theme stays, Shuffle varies by game but not within one', () => {
    expect(resolveMusicTheme('auto', 'crypt', 'game-1')).toBe('crypt');
    expect(resolveMusicTheme('tides', 'crypt', 'game-1')).toBe('tides');
    expect(resolveMusicTheme('shuffle', 'crypt', 'game-1')).toBe(resolveMusicTheme('shuffle', 'crypt', 'game-1'));
    const picked = new Set(Array.from({ length: 60 }, (_, index) => resolveMusicTheme('shuffle', 'arena', `session-${index}`)));
    expect(picked.size).toBeGreaterThanOrEqual(6);
    for (const theme of picked) expect(MUSIC_THEME_IDS).toContain(theme);
  });
});

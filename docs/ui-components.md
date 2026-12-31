# Learner UI components: one per concept

The Learner web app (`apps/learner-web/src`) has **one component for each UI concept**. Choosing an agent works the same way in the League, Competitions and Play. Every error banner looks and sounds the same. A confirmation is always the same panel. When a screen needs one of these concepts, use the shared component. If the component lacks something, add an option to it. Do not copy its markup.

A test enforces this: `src/ui-components.guard.test.ts` (see [The guard](#the-guard)).

## The shared components

| Concept | Use | File | What it covers |
|---|---|---|---|
| Choose an agent | `AgentPicker` | `AgentPicker.tsx`, `agent-choices.ts` | Every agent drop-down. It takes the full agent library and a context: `format`, `masters` (a deck the agent must master), `include`, `variants` (Playbook v1/v2), `disabledReason`, `note`. `agentChoices()` gives the same list to code that is not a drop-down. It offers only general agents (`isGeneralAgent`: the format pilot, or an agent that masters several decks); a deck's own pilot stays saved and stays shown only while it is the current choice, or where no general agent covers the format or deck. `defaultAgentChoice()` preselects the latest general agent (tag `format-pilot`). |
| Choose a deck | `DeckPicker` | `DeckPicker.tsx`, `deck-readiness.ts` | Every deck chooser: compact drop-down, list, gallery and browse dialog. `issues={deck => deckIssues(deck, target)}` marks decks with an error (not selectable, with the reason) or a warning (selectable, with the reason). League rules: public, legal, supported, on this computer. The compact list opens in a portal (`document.body`, or the field's `<dialog>`), fixed under the field or flipped above it, so a clipping container never hides it. |
| Tick several decks | `DeckChecklist` | `DeckChecklist.tsx` | The deck grid of a competition. It holds no selection of its own: the caller says which decks are in (`entered`) and why one cannot enter (`entryOf`). |
| Deck first, then agent | `DeckPicker` then `AgentPicker` with `masters={deckId}` | League pool, Play seats, competition entrants | The deck is chosen first. The agent list then shows only agents that master that deck, with the latest general agent preselected. |
| Confirm an action | `ConfirmPanel`, `useConfirm()` | `ConfirmPanel.tsx` | An in-page `alertdialog` with Cancel first and the action second (danger by default), showing busy and error states. `useConfirm().ask(question)` returns a promise. `confirmDiscard()` wraps `window.confirm` for synchronous route guards only. |
| Error, warning, information, success | `Notice` | `Notice.tsx`, `notice.css` | `tone` is `error` (read out at once), `warn` or `success` (polite), or `info` (plain). `onRetry` and `onDismiss` put their buttons inside the banner. Use `role={false}` for lines inside lists. `ref` and `tabIndex` let a failed action take focus. |
| Format name | `formatLabel(format)` | `deck-search.ts` | "Legacy" or "Commander" (else "Magic"). Never print `deck.format` raw and never write a Legacy/Commander ternary. `DECK_FORMATS` lists the formats. |
| Choose a format | `FormatPicker` | `FormatPicker.tsx` | `variant="select"` for forms, `variant="segmented"` for filters. `allLabel` adds an "All" choice; `describe` adds a note ("Legacy · 1 vs 1"); `formats` limits the list. |
| Nothing here yet | `EmptyState` | `EmptyState.tsx` | A title, one sentence on what to do next, and an optional symbol (`icon`) and `action` button. |
| A row of mutually exclusive choices | `Segmented` | `Segmented.tsx` | A radio group. Only the chosen segment is in the tab order; the arrows, Home and End move the choice. `compact={false}` gives the large two-line buttons (Play game mode). |
| Choose the music theme | `MusicThemePicker` | `MusicThemePicker.tsx` | Settings › Sound and the table's sound controls. Auto (from the decks), Shuffle each game, or one theme from Pixi's `helpers/audio/musicThemes.mjs`; `playing` shows the theme the table resolved to. |
| A competition entrant | `EntrantBadge` | `PlayerPortrait.tsx`, `player-portrait.css` | Portrait, name and flag of an entrant wherever it shows (standings, results, matrix, replays). `PlayerPortrait` draws the face from the persona's seed in SVG (no image file); `CountryFlag` draws the flag in SVG, since Windows shows flag emoji as letters. The server's `competition_names.COUNTRIES` and `FLAGS` stay in step. |
| Choose a folder | `FolderPicker`, `FolderBrowserDialog` | `FolderPicker.tsx` | Every folder setting. Never a free-text path field: a browser cannot hand a page an absolute path, so the dialog walks the folders through a server route (drives first on Windows; Up, breadcrumbs, "Use this folder"; `countLabel` shows what each folder holds). In the packaged Player app it opens the system dialog (`desktop.NativeDialogs`). The server still validates the chosen folder. |
| A deck tag | `DeckTag` | `DeckTag.tsx`, `deck-library.ts` (`tagClass`, `TAG_HINTS`) | The owner tags look as on the site: meta (wine), contender (blue), draft (dashed); any other tag is plain. Used by the Decks page, the deck tag series of a tournament and the pull menu. |
| A button that waits | `AsyncActionButton` | `AsyncActionButton.tsx` | Busy label and spinner while a request runs. |

## Adding to a concept

1. Look for the concept in the table before writing markup. Most screens need an option, not a new component.
2. Add the option to the shared component, with a test in its own test file (`Notice.test.tsx`, `Segmented.test.tsx`, …).
3. If you create a new concept, add a row here. If the old hand-written pattern is easy to recognise, add a rule to the guard.

## The guard

`src/ui-components.guard.test.ts` reads every non-test source file in `src`. It fails when a pattern that a shared component replaced appears outside that component's own file:

| Rule | Forbidden outside the owner |
|---|---|
| confirmation | `window.confirm(` (owner: `ConfirmPanel.tsx`) |
| notice | the `inline-error`, `inline-notice` and `inline-success` classes (owner: `Notice.tsx`) |
| empty state | the `dd-empty` and `zone-empty` classes (owner: `EmptyState.tsx`) |
| toggle row | `className="segmented…"` (owner: `Segmented.tsx`) |
| format name | a `'Legacy' : 'Commander'` ternary (owner: `deck-search.ts`) |
| agent or deck list | `agents.map(… => <option` or `decks.map(… => <option` (owners: `AgentPicker.tsx`, `DeckPicker.tsx`) |

The failure message lists each `file:line`. Each rule also has a sample of the copy it must catch, so a rule that stops matching fails too.

## Not yet unified

These concepts still have more than one hand-written version. Each is a candidate for its own small PR, with tests, before/after screenshots and a guard rule:

- the watch-live button and the live job row;
- League deck search and the deck summary row;
- card hover preview and the card image proxy;
- status pills, data tables, and the playback speed picker (the live match speed control);
- number and date formatting (`format.ts`);
- dead CSS left by removed screens (for example `.delete-agent-confirm` and `.recent-league-run*`).

The matchup analysis views (`Matchup*.tsx`) keep their own `matchup-empty` style for now. They are being redesigned separately (see `matchup-analysis-ux.md`).

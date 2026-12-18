---
name: deepdeck-learner-web
description: Second-level map of the DeepDeck Learner web UI (apps/learner-web, React + Vite + Pixi) - which component owns decks, agents, play, replays, League and insights screens, the API client, and how to test one component. Use when a task changes what the Learner app shows or how the user interacts with it.
---

# Learner web UI (`apps/learner-web/src/`)

Second level of detail. For the whole Learner, see `deepdeck-learner-overview`.

Flat folder: one component per `.tsx`, its logic in a lower-case `.ts`, and
its test in `*.test.ts(x)` next to it.

| Screen / concern | Files |
|---|---|
| Shell, navigation | `main.tsx`, `PlayerApp.tsx` (the app shell: grep the screen name), `PlayerFlow.tsx`, `AppErrorBoundary.tsx`, `app-recovery.ts` |
| API client (all calls to the backend) | `api.ts` (1,400 lines: grep the route) |
| Decks | `DeckWorkshop`, `DeckPicker`, `DeckSync`, `DeckVisuals`, `DeckStudies`, `DeckInspectionSummary`, `DeckLegalityNotice` (+ `deck-legality.ts`), `CardResearch`, `ColorIdentityFilter` |
| Agents | `AgentWorkspace`, `AgentDecisionNodes` (+ `agent-decision-nodes.ts`), `AgentPatterns`, `AgentHistory`, `AgentLeaguePool`, `StrategyDiagram` |
| Play and table | `PlayHub`, `PlaySettings`, `TableLaunch`, `PlayPoolPreview` (+ `play-pool.ts`, `play-preparation.ts`), `PositionLoader` (Load a position + table banner), `LocalPixiTable`, `LocalPixiRenderer`, `pixiInteraction.ts`, `pixiLabels.ts`, `gameLog.ts` |
| Replays | `ReplayLibrary`, `ReplayPlayback`, `ReplayInbox`, `ReplayMatchFacts`, `LocalPixiReplay`, `LiveMatchViewer`, `SpectatorPerspective`, `ReplayStorage*` |
| Competitions and League | `LocalCompetitions`, `ParticipantPicker`, `League*` components, `league-agent-grid.css` |
| Insights | `LocalInsights`, `AdvancedInsights`, `InsightsGuide`, `LocalDiagnostics`, `MatchupAnalysis` (+ `matchup-analysis.ts`, `MatchupCastLayer` + `matchup-cast.ts`, route `/insights/matchup/:a/:b`) |
| Assistant (LLM chat) | `Assistant`, `AssistantMessage`, `AssistantToolEvents`, `assistant-stream.ts`, `assistant-rich-content.ts`, `global-copilot.ts`, `DeckChatFlow` |

The board renderer comes from `external/deepdeck-pixi` (`@deepdeck/pixi`);
change it there, not here.

## Shared components

One component per UI concept: `AgentPicker`, `DeckPicker` (+ `deckIssues`),
`ConfirmPanel`, `Notice`, `formatLabel` / `FormatPicker`, `EmptyState`,
`Segmented`. Read `docs/ui-components.md` before writing a picker, banner,
confirmation, empty panel or toggle row; `src/ui-components.guard.test.ts`
fails on a hand-written copy.

## Test

From `apps/learner-web`: `npx vitest run src/<File>.test.ts` for one file;
`npm run lint`, `npm test`, `npm run build` before pushing (CI order).

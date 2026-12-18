import { useEffect, useId, useLayoutEffect, useRef, useState, type CSSProperties, type FormEvent, type KeyboardEvent, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";

import AsyncActionButton from "./AsyncActionButton";
import { DeckArtwork, ManaColors } from "./DeckVisuals";
import HelpTip from "./HelpTip";
import { downloadDeck, searchDeckPage, type DeckSummary } from "./api";
import { isFlaggedDeck, issueText, type DeckIssue } from "./deck-readiness";
import { formatLabel, refreshDeckFolders, useDeckSearch, type DeckFormat, type DeckSearchFilters } from "./deck-search";
import "./deck-picker.css";
import Notice from './Notice';
import FormatPicker from "./FormatPicker";
import EmptyState from "./EmptyState";
import Segmented from "./Segmented";

export type DeckPickerVariant = "compact" | "list" | "gallery";
/** A leading choice that is not a deck, such as "Random from mastered decks". */
export type DeckPickerExtra = { value: string; label: string };
export type DeckBrowseOptions = {
  format?: DeckFormat; onImported: () => void | Promise<void>; title?: string; description?: string;
};

type Shared = {
  decks: DeckSummary[];
  value?: string;
  onChange: (deckId: string) => void;
  filters?: DeckSearchFilters;
  /** Why a deck cannot be chosen; the deck shows disabled with this note. */
  disabledReason?: (deck: DeckSummary) => string | undefined;
  /** A note that does not disable the deck (for example "Switches to a Commander table"). */
  note?: (deck: DeckSummary) => string | undefined;
  /** The deck's errors and warnings for where it is sent (`deckIssues` in deck-readiness.ts):
   * an error disables the deck with ⛔ and its reason, a warning shows ⚠ and its reason. */
  issues?: (deck: DeckSummary) => DeckIssue[];
  selectedIds?: string[];
};

/** One deck chooser for the whole app. The caller picks the variant:
 * `compact` (typeahead field, groups as headings, optional Browse dialog),
 * `list` (rows with a small cover) or `gallery` (tiles with a large cover). */
export default function DeckPicker(props: Shared & {
  variant: DeckPickerVariant;
  label?: string; ariaLabel?: string; help?: string; placeholder?: string;
  extraOptions?: DeckPickerExtra[]; browse?: DeckBrowseOptions; actionLabel?: (deck: DeckSummary) => string;
  /** compact only: list the decks with warnings or errors too. Omitted, the picker hides them
   * (the chosen deck excepted) behind its own "Show N decks with warnings or errors" choice. */
  includeFlagged?: boolean;
}) {
  if (props.variant === "compact") return <CompactDeckPicker {...props} />;
  return <DeckCollection {...props} variant={props.variant} />;
}

function unavailableReason(deck: DeckSummary, disabledReason?: (deck: DeckSummary) => string | undefined, issues?: (deck: DeckSummary) => DeckIssue[]) {
  const found = issues?.(deck) ?? [];
  return disabledReason?.(deck) ?? (found.some((issue) => issue.level === "error") ? issueText(found) : deck.unavailable ? "Unavailable" : undefined);
}

/** The text under a deck: its disabling reason, else its warnings and note. */
function deckHint(deck: DeckSummary, reason: string | undefined, note?: (deck: DeckSummary) => string | undefined, issues?: (deck: DeckSummary) => DeckIssue[]) {
  return reason ?? ([issueText(issues?.(deck) ?? []), note?.(deck)].filter(Boolean).join(" · ") || undefined);
}

const GAP = 4;
const MARGIN = 8;
const MAX_LIST_HEIGHT = 320;
const MIN_LIST_WIDTH = 340;

/** Where the open list goes: fixed to the viewport under the field, or above it when there is more
 * room there, never taller than the room on that side. The list lives in a portal on
 * `document.body`, so a scrolling or `overflow: hidden` ancestor (the League pool grid, the
 * "Build your field" card) can no longer clip it. */
export function listPlacement(anchor: DOMRect, viewport: { width: number; height: number }): CSSProperties {
  const below = viewport.height - anchor.bottom - GAP - MARGIN;
  const above = anchor.top - GAP - MARGIN;
  const up = below < Math.min(MAX_LIST_HEIGHT, 160) && above > below;
  const width = Math.min(Math.max(anchor.width, Math.min(MIN_LIST_WIDTH, viewport.width - 2 * MARGIN)), viewport.width - 2 * MARGIN);
  const left = Math.max(MARGIN, Math.min(anchor.left, viewport.width - width - MARGIN));
  return {
    position: "fixed", left, width, margin: 0,
    maxHeight: Math.max(80, Math.min(MAX_LIST_HEIGHT, up ? above : below)),
    ...(up ? { bottom: viewport.height - anchor.top + GAP } : { top: anchor.bottom + GAP }),
  };
}

/** Follows the field while the list is open: on scroll of any ancestor and on resize. */
function useListPlacement(anchor: RefObject<HTMLElement | null>, open: boolean): CSSProperties | undefined {
  const [style, setStyle] = useState<CSSProperties>();
  useLayoutEffect(() => {
    if (!open) { setStyle(undefined); return; }
    let frame = 0;
    const place = () => { const field = anchor.current; if (field) setStyle(listPlacement(field.getBoundingClientRect(), { width: window.innerWidth, height: window.innerHeight })); };
    const schedule = () => { cancelAnimationFrame(frame); frame = requestAnimationFrame(place); };
    place();
    window.addEventListener("scroll", schedule, true);
    window.addEventListener("resize", schedule);
    return () => { cancelAnimationFrame(frame); window.removeEventListener("scroll", schedule, true); window.removeEventListener("resize", schedule); };
  }, [anchor, open]);
  return style;
}

function CompactDeckPicker({ decks: allDecks, value = "", onChange, filters, disabledReason, note, issues, label = "Deck", ariaLabel, help, placeholder = "Choose a deck", extraOptions = [], browse, selectedIds, includeFlagged }: Shared & {
  label?: string; ariaLabel?: string; help?: string; placeholder?: string; extraOptions?: DeckPickerExtra[]; browse?: DeckBrowseOptions; includeFlagged?: boolean;
}) {
  // Decks with warnings or errors stay out of the list until the player includes them; the chosen
  // deck always shows. Included, a warning shows with its reason and an error stays disabled.
  const [showFlagged, setShowFlagged] = useState(false);
  const flaggedShown = includeFlagged ?? showFlagged;
  const hidden = allDecks.filter((deck) => deck.id !== value && isFlaggedDeck(deck)).length;
  const decks = flaggedShown ? allDecks : allDecks.filter((deck) => deck.id === value || !isFlaggedDeck(deck));
  const search = useDeckSearch(decks, filters);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [browsing, setBrowsing] = useState(false);
  const listId = useId();
  const field = useRef<HTMLDivElement>(null);
  const placement = useListPlacement(field, open);
  // The list goes to document.body, or to the field's <dialog>: a modal's top layer would hide it.
  const listHost = open ? field.current?.closest("dialog") ?? document.body : undefined;
  const selected = decks.find((deck) => deck.id === value);
  const selectedText = selected?.name ?? extraOptions.find((item) => item.value === value)?.label ?? "";
  const extras = search.query ? extraOptions.filter((item) => item.label.toLowerCase().includes(search.query.toLowerCase())) : extraOptions;
  const choices = [...extras.map((item) => ({ value: item.value, disabled: false })),
    ...search.sections.flatMap((section) => section.decks.map((deck) => ({ value: deck.id, disabled: Boolean(unavailableReason(deck, disabledReason, issues)) })))];
  function choose(next: string) { onChange(next); setOpen(false); search.setQuery(""); }
  function keyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault(); setOpen(true);
      if (choices.length) setActive((current) => (current + (event.key === "ArrowDown" ? 1 : -1) + choices.length) % choices.length);
    } else if (event.key === "Enter" && open) {
      event.preventDefault();
      const choice = choices[active];
      if (choice && !choice.disabled) choose(choice.value);
    } else if (event.key === "Escape") { setOpen(false); search.setQuery(""); }
  }
  let position = -1;
  const option = (key: string, content: ReactNode, choice: string, disabled: boolean, title?: string) => {
    position += 1;
    const index = position;
    return <li key={key} id={`${listId}-${index}`} role="option" aria-selected={value === choice} aria-disabled={disabled || undefined} title={title}
      className={`${index === active ? "active" : ""} ${disabled ? "disabled" : ""}`}
      onMouseDown={(event) => event.preventDefault()} onClick={() => { if (!disabled) choose(choice); }}>{content}</li>;
  };
  return <div className="deck-chooser compact">
    <span className="deck-chooser-label">{label}{help && <HelpTip label={ariaLabel ?? label}>{help}</HelpTip>}</span>
    <div className="deck-chooser-field" ref={field}>
      {selected && !open && <ManaColors colors={selected.colors ?? []} />}
      <input role="combobox" aria-label={ariaLabel ?? label} aria-expanded={open} aria-controls={listId} aria-autocomplete="list"
        aria-activedescendant={open && choices.length ? `${listId}-${active}` : undefined}
        value={open ? search.query : selectedText} placeholder={selectedText || placeholder}
        onFocus={() => { setOpen(true); setActive(0); }} onBlur={() => { setOpen(false); search.setQuery(""); }}
        onChange={(event) => { search.setQuery(event.target.value); setOpen(true); setActive(0); }} onKeyDown={keyDown} />
      {browse && <button type="button" className="deck-chooser-browse" onClick={() => setBrowsing(true)}>Browse</button>}
    </div>
    {open && listHost && createPortal(<ul className="deck-chooser-options" id={listId} role="listbox" aria-label={`${ariaLabel ?? label} choices`} style={placement}
      // The field keeps the focus (and the list stays open) while the list is scrolled or clicked.
      onMouseDown={(event) => event.preventDefault()}>
      {extras.map((item) => option(`extra-${item.value}`, <strong>{item.label}</strong>, item.value, false))}
      {search.sections.map((section) => [
        section.name ? <li key={`heading-${section.key}`} role="presentation" className="deck-chooser-heading">{section.name}</li> : null,
        ...section.decks.map((deck) => {
          const reason = unavailableReason(deck, disabledReason, issues);
          const hint = deckHint(deck, reason, note, issues);
          return option(deck.id, <><strong>{deck.name}</strong><ManaColors colors={deck.colors ?? []} /><small>{formatLabel(deck.format)}{hint ? ` · ${hint}` : ""}</small></>, deck.id, Boolean(reason), hint);
        }),
      ])}
      {!choices.length && <li role="presentation" className="deck-chooser-empty">No deck matches “{search.query}”.</li>}
      {hidden > 0 && (includeFlagged === undefined
        ? <li role="presentation" className="deck-chooser-flagged"><button type="button" onMouseDown={(event) => event.preventDefault()} onClick={() => setShowFlagged((current) => !current)}>{showFlagged ? "Hide the decks with warnings or errors" : `Show ${hidden} deck${hidden === 1 ? "" : "s"} with warnings or errors`}</button></li>
        : !includeFlagged && <li role="presentation" className="deck-chooser-empty">{hidden} deck{hidden === 1 ? "" : "s"} with warnings or errors hidden.</li>)}
    </ul>, listHost)}
    {browsing && browse && <DeckBrowseDialog decks={decks} filters={filters} format={browse.format} title={browse.title} description={browse.description}
      selectedIds={selectedIds} disabledReason={disabledReason} note={note} issues={issues} onImported={browse.onImported} onClose={() => setBrowsing(false)}
      onPick={(deckId) => { onChange(deckId); setBrowsing(false); }} />}
  </div>;
}

function DeckCollection({ variant, decks, value, onChange, filters, disabledReason, note, issues, selectedIds = [], actionLabel, ariaLabel = "Decks" }: Shared & {
  variant: "list" | "gallery"; ariaLabel?: string; actionLabel?: (deck: DeckSummary) => string;
}) {
  const search = useDeckSearch(decks, filters);
  return <div className={`deck-chooser ${variant}`}>
    <div className="deck-chooser-toolbar">
      <input aria-label="Search decks or cards" value={search.query} onChange={(event) => search.setQuery(event.target.value)} placeholder="Search a deck or a card…" />
      {search.formats.length > 1 && <FormatPicker variant="segmented" ariaLabel="Format filter" value={search.format} onChange={search.setFormat} formats={search.formats} allLabel="All" />}
      {search.tags.length > 0 && <select aria-label="Deck tag" value={search.tag} onChange={(event) => search.setTag(event.target.value)}><option value="">All tags</option>{search.tags.map((tag) => <option key={tag} value={tag}>{tag}</option>)}</select>}
      {search.collections.length > 0 && <select aria-label="Deck collection" value={search.collection} onChange={(event) => search.setCollection(event.target.value)}><option value="">All collections</option>{search.collections.map((item) => <option key={item} value={item}>{item}</option>)}</select>}
    </div>
    <div className="deck-chooser-sections" role="list" aria-label={ariaLabel}>
      {search.sections.map((section) => <section key={section.key} role="listitem">
        {section.name && <h3 className="deck-chooser-heading">{section.name}<small>{section.decks.length}</small></h3>}
        <div className="deck-chooser-items">{section.decks.map((deck) => {
          const reason = unavailableReason(deck, disabledReason, issues);
          const already = selectedIds.includes(deck.id);
          const hint = deckHint(deck, reason, note, issues);
          return <article key={deck.id} className={`deck-chooser-item ${value === deck.id ? "selected" : ""}`}>
            <DeckArtwork deck={deck} className="deck-chooser-cover" />
            <div className="deck-chooser-text"><strong>{deck.name}</strong><small>{formatLabel(deck.format)}{deck.creator ? ` · by ${deck.creator}` : ""} · {deck.playableCardCount} cards</small><ManaColors colors={deck.colors ?? []} />{hint && <small className="deck-chooser-note">{hint}</small>}</div>
            <button type="button" disabled={Boolean(reason) || already} onClick={() => onChange(deck.id)}>{already ? "Already selected" : actionLabel?.(deck) ?? "Use deck"}</button>
          </article>;
        })}</div>
      </section>)}
      {!search.results.length && <EmptyState title="No matching deck">Try another deck or card name.</EmptyState>}
    </div>
  </div>;
}

/** The Browse dialog: the gallery of local decks, plus the League library to import from. */
export function DeckBrowseDialog({ decks, format, filters, onPick, onClose, onImported, title = "Choose your deck", description = "Use a local list or bring a deck home from the League.", selectedIds = [], disabledReason, note, issues }: {
  decks: DeckSummary[];
  format?: DeckFormat;
  filters?: DeckSearchFilters;
  onPick: (deckId: string) => void | Promise<void>;
  onClose: () => void;
  onImported: () => void | Promise<void>;
  title?: string;
  description?: string;
  selectedIds?: string[];
  disabledReason?: (deck: DeckSummary) => string | undefined;
  issues?: (deck: DeckSummary) => DeckIssue[];
  note?: (deck: DeckSummary) => string | undefined;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [source, setSource] = useState<"local" | "league">("local");
  const [leagueFormat, setLeagueFormat] = useState<DeckFormat>(format ?? "legacy");
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<DeckSummary[]>([]);
  const [loading, setLoading] = useState(false);
  const [importing, setImporting] = useState("");
  const [error, setError] = useState("");
  const [page, setPage] = useState(1);
  const [hasMore, setHasMore] = useState(false);
  const [offline, setOffline] = useState(false);
  useEffect(() => { dialog.current?.showModal?.(); }, []);
  async function search(event?: FormEvent, nextPage = 1, searchFormat = leagueFormat) {
    event?.preventDefault();
    setLoading(true); setError("");
    try {
      const result = await searchDeckPage(query, searchFormat, nextPage);
      setResults(result.items); setPage(nextPage); setHasMore(result.items.length >= 12);
      setOffline(Boolean(result.offline));
    } catch (reason) { setError(reason instanceof Error ? reason.message : "League decks could not be loaded."); }
    finally { setLoading(false); }
  }
  async function choose(deck: DeckSummary) {
    setImporting(deck.id); setError("");
    try {
      if (!decks.some((item) => item.id === deck.id)) { await downloadDeck(deck.id); await onImported(); void refreshDeckFolders(); }
      await onPick(deck.id);
    }
    catch (reason) { setError(reason instanceof Error ? reason.message : "This deck could not be imported."); }
    finally { setImporting(""); }
  }
  const scope = { ...filters, ...(format ? { format } : {}) };
  return <dialog ref={dialog} className="deck-picker" aria-labelledby="deck-picker-title" onCancel={(event) => { event.preventDefault(); onClose(); }}>
    <header><div><span className="section-kicker">Deck library{format ? ` · ${formatLabel(format)}` : ""}</span><h2 id="deck-picker-title">{title}</h2><p>{description}</p></div><button type="button" onClick={onClose} aria-label="Close deck picker">×</button></header>
    <Segmented ariaLabel="Deck source" value={source} onChange={(next) => { setSource(next); if (next === "league") void search(); else setError(""); }} options={[{ value: "local", label: "On this computer" }, { value: "league", label: "League library" }]} />
    {source === "local" && <DeckPicker variant="gallery" decks={decks} filters={scope} selectedIds={selectedIds} disabledReason={disabledReason} note={note} issues={issues} onChange={(deckId) => { const deck = decks.find((item) => item.id === deckId); if (deck) void choose(deck); }} />}
    {source === "league" && <>
      {!format && <FormatPicker variant="segmented" ariaLabel="League format" value={leagueFormat} onChange={(item) => { setLeagueFormat(item); void search(undefined, 1, item); }} />}
      <form className="prominent-search" onSubmit={(event) => void search(event)}><input aria-label="Search decks" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search deck name or creator…" /><button type="submit" disabled={loading}>{loading ? "Searching…" : "Search"}</button></form>
      {offline && <p className="offline-deck-notice" role="status">The League is unavailable. These downloaded lists are still ready to play.</p>}
      <div className="deck-picker-results">{results.map((deck) => <article key={deck.id}><DeckArtwork deck={deck} /><div><strong>{deck.name}</strong><small>{deck.creator ? `by ${deck.creator} · ` : ""}Version {deck.version} · {deck.playableCardCount} cards</small><ManaColors colors={deck.colors ?? []} /></div><AsyncActionButton loading={importing === deck.id} disabled={Boolean(importing) || selectedIds.includes(deck.id)} loadingLabel="Preparing…" onClick={() => void choose(deck)}>{selectedIds.includes(deck.id) ? "Already selected" : decks.some((item) => item.id === deck.id) ? "Use deck" : "Import & use"}</AsyncActionButton></article>)}{!results.length && !loading && <EmptyState title="No matching League deck">Try a deck name, creator, or another search.</EmptyState>}</div>
      <footer><button type="button" disabled={loading || page <= 1} onClick={() => void search(undefined, page - 1)}>Previous</button><span>Page {page}</span><button type="button" disabled={loading || !hasMore} onClick={() => void search(undefined, page + 1)}>Next</button></footer>
    </>}
    {error && <Notice tone="error">{error}</Notice>}
  </dialog>;
}

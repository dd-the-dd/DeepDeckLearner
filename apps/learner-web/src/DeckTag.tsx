import { TAG_HINTS, tagClass } from './deck-library';

/** A deck tag, as the site shows it: meta, contender and draft have their own look. */
export default function DeckTag({ tag }: { tag: string }) {
  return <span className={tagClass(tag)} title={TAG_HINTS[tag] ?? 'Your own tag'}>{tag}</span>;
}

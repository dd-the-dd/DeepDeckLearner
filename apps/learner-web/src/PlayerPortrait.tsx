import { isValidElement, type ReactNode } from 'react';
import { seededRandom } from './competition-helpers';
import './player-portrait.css';

/** A competition entrant's character (`competition_names.entrant_persona` on the server): its
 * country, for a small flag, and the seed of its drawn portrait. */
export type Persona = { country?: string; portrait?: number; firstName?: string; lastName?: string; nickname?: string;
  /** The official language of the country the names are in, and the whole name read in English. */
  language?: string; englishName?: string };

const SKIN = ['#f6d7c3', '#eac09c', '#d9a47a', '#b97f55', '#8d5a3b', '#5f3b26'];
const HAIR = ['#2b1d16', '#4a3020', '#7a4a26', '#b5763a', '#d8b26a', '#9a9a9a', '#b8452f', '#3b4f8f'];
const BACKDROP = ['#d9e4ec', '#e8dccb', '#dfe7d6', '#ead6dc', '#e2dcee', '#f0e3c2', '#d6e6e4', '#e9d9cf'];
const SHIRT = ['#2f4858', '#8a3b4f', '#3f6b4a', '#6a4f8a', '#b0683a', '#36536f', '#7b6d3a', '#4a4a4a'];

/** A player portrait drawn from a seed: no image file, nothing downloaded. The same seed always
 * draws the same face, hair, colors and one Magic player's accessory (a cap, a d20, card
 * sleeves, a headset or a beanie). */
export function PlayerPortrait({ seed, size = 32, title }: { seed: number; size?: number; title?: string }) {
  const random = seededRandom(seed);
  const pick = <T,>(items: readonly T[]): T => items[Math.floor(random() * items.length)];
  const backdrop = pick(BACKDROP); const skin = pick(SKIN); const hair = pick(HAIR); const shirt = pick(SHIRT);
  const hairStyle = Math.floor(random() * 6);
  const glasses = random() < 0.35;
  const moustache = random() < 0.25;
  const smile = Math.floor(random() * 3);
  const accessory = Math.floor(random() * 6);
  const hairShape: ReactNode = [
    null,
    <path key="short" d="M19 27c0-9 6-14 13-14s13 5 13 14c-3-4-7-6-13-6s-10 2-13 6z" fill={hair} />,
    <g key="bun" fill={hair}><circle cx="32" cy="11" r="5" /><path d="M19 27c0-9 6-14 13-14s13 5 13 14c-3-4-7-6-13-6s-10 2-13 6z" /></g>,
    <path key="long" d="M17 44c-2-15 2-31 15-31s17 16 15 31c-2-6-3-14-4-19-3-2-7-3-11-3s-8 1-11 3c-1 5-2 13-4 19z" fill={hair} />,
    <path key="crest" d="M29 9h6l2 15h-10z" fill={hair} />,
    <g key="curls" fill={hair}>{[[22, 19], [27, 15], [32, 14], [37, 15], [42, 19], [44, 25], [20, 25]].map(([x, y]) => <circle key={`${x}-${y}`} cx={x} cy={y} r="5" />)}</g>,
  ][hairStyle];
  const accessoryShape: ReactNode = [
    null,
    <g key="cap"><path d="M18 24c1-8 7-12 14-12s13 4 14 12z" fill={shirt} /><path d="M30 24h20c0 2-2 3-4 3H30z" fill={shirt} opacity=".85" /></g>,
    <g key="d20" transform="translate(46 44)"><polygon points="0,-9 8,-4.5 8,4.5 0,9 -8,4.5 -8,-4.5" fill="#c43c3c" stroke="#7d1f1f" strokeWidth="1" /><text x="0" y="3" fontSize="7" fontWeight="700" textAnchor="middle" fill="#fff">20</text></g>,
    <g key="sleeves" transform="translate(42 40) rotate(12)"><rect x="0" y="0" width="11" height="15" rx="1.5" fill="#3b4f8f" /><rect x="3" y="-3" width="11" height="15" rx="1.5" fill="#8a3b4f" stroke="#fff" strokeWidth=".8" /></g>,
    <g key="headset" fill="none" stroke="#333" strokeWidth="2.5"><path d="M18 30c0-10 6-16 14-16s14 6 14 16" /><rect x="15" y="28" width="5" height="9" rx="2" fill="#333" /><rect x="44" y="28" width="5" height="9" rx="2" fill="#333" /></g>,
    <g key="beanie"><path d="M19 25c0-9 6-14 13-14s13 5 13 14z" fill={shirt} /><rect x="18" y="23" width="28" height="4" rx="2" fill={backdrop} opacity=".6" /><circle cx="32" cy="10" r="3" fill={shirt} /></g>,
  ][accessory];
  const mouth = ['M28 37q4 3 8 0', 'M28 37h8', 'M28 36q4 4 8 0q-4 2-8 0z'][smile];
  return <svg className="player-portrait" width={size} height={size} viewBox="0 0 64 64" role="img" aria-label={title ?? 'Player portrait'}>
    {title && <title>{title}</title>}
    <circle cx="32" cy="32" r="32" fill={backdrop} />
    <path d="M10 64c2-12 11-18 22-18s20 6 22 18z" fill={shirt} />
    <rect x="28" y="38" width="8" height="9" fill={skin} />
    {hairStyle === 3 && hairShape}
    <ellipse cx="32" cy="29" rx="12" ry="14" fill={skin} />
    {hairStyle !== 3 && accessory !== 1 && accessory !== 5 && hairShape}
    <circle cx="27.5" cy="29" r="1.6" fill="#2b2b2b" /><circle cx="36.5" cy="29" r="1.6" fill="#2b2b2b" />
    {glasses && <g fill="none" stroke="#2b2b2b" strokeWidth="1.2"><circle cx="27.5" cy="29" r="3.6" /><circle cx="36.5" cy="29" r="3.6" /><path d="M31 29h2" /></g>}
    {moustache && <path d="M27 34.5q5-3 10 0q-5 1.5-10 0z" fill={hair} />}
    <path d={mouth} fill={smile === 2 ? '#8a3b3b' : 'none'} stroke="#7a3a2e" strokeWidth="1.3" strokeLinecap="round" />
    {accessoryShape}
  </svg>;
}

type Flag = { name: string; draw: ReactNode };
const bands = (colors: string[], vertical: boolean, weights = colors.map(() => 1)): ReactNode => {
  const total = weights.reduce((sum, value) => sum + value, 0);
  let at = 0;
  return colors.map((color, index) => {
    const start = at; at += weights[index] / total;
    return vertical ? <rect key={index} x={start * 24} y="0" width={weights[index] / total * 24 + 0.1} height="16" fill={color} />
      : <rect key={index} x="0" y={start * 16} width="24" height={weights[index] / total * 16 + 0.1} fill={color} />;
  });
};
const nordic = (field: string, cross: string, inner?: string): ReactNode => <>
  <rect width="24" height="16" fill={field} /><rect x="7" width="4" height="16" fill={cross} /><rect y="6" width="24" height="4" fill={cross} />
  {inner && <><rect x="8" width="2" height="16" fill={inner} /><rect y="7" width="24" height="2" fill={inner} /></>}
</>;
/** The small flags a persona's country can show (the server's `COUNTRIES`), drawn in SVG because
 * Windows shows flag emoji as two letters. */
export const FLAGS: Record<string, Flag> = {
  fr: { name: 'France', draw: bands(['#0055a4', '#fff', '#ef4135'], true) },
  be: { name: 'Belgium', draw: bands(['#000', '#fdda24', '#ef3340'], true) },
  it: { name: 'Italy', draw: bands(['#009246', '#fff', '#ce2b37'], true) },
  ie: { name: 'Ireland', draw: bands(['#169b62', '#fff', '#ff883e'], true) },
  ro: { name: 'Romania', draw: bands(['#002b7f', '#fcd116', '#ce1126'], true) },
  de: { name: 'Germany', draw: bands(['#000', '#dd0000', '#ffce00'], false) },
  nl: { name: 'Netherlands', draw: bands(['#ae1c28', '#fff', '#21468b'], false) },
  at: { name: 'Austria', draw: bands(['#c8102e', '#fff', '#c8102e'], false) },
  pl: { name: 'Poland', draw: bands(['#fff', '#dc143c'], false) },
  ua: { name: 'Ukraine', draw: bands(['#0057b7', '#ffd700'], false) },
  ee: { name: 'Estonia', draw: bands(['#0072ce', '#000', '#fff'], false) },
  lt: { name: 'Lithuania', draw: bands(['#fdb913', '#006a44', '#c1272d'], false) },
  hu: { name: 'Hungary', draw: bands(['#ce2939', '#fff', '#477050'], false) },
  co: { name: 'Colombia', draw: bands(['#fcd116', '#003893', '#ce1126'], false, [2, 1, 1]) },
  jp: { name: 'Japan', draw: <><rect width="24" height="16" fill="#fff" /><circle cx="12" cy="8" r="4.8" fill="#bc002d" /></> },
  se: { name: 'Sweden', draw: nordic('#006aa7', '#fecc00') },
  no: { name: 'Norway', draw: nordic('#ba0c2f', '#fff', '#00205b') },
  fi: { name: 'Finland', draw: nordic('#fff', '#002f6c') },
  dk: { name: 'Denmark', draw: nordic('#c8102e', '#fff') },
  is: { name: 'Iceland', draw: nordic('#02529c', '#fff', '#dc1e35') },
  ch: { name: 'Switzerland', draw: <><rect width="24" height="16" fill="#da291c" /><rect x="10.5" y="3.5" width="3" height="9" fill="#fff" /><rect x="7.5" y="6.5" width="9" height="3" fill="#fff" /></> },
  ca: { name: 'Canada', draw: <>{bands(['#d80621', '#fff', '#d80621'], true, [1, 2, 1])}<path d="M12 3.5l1 2 1.5-.6-.6 2.6 1.6-1-.3 1.6 1.3.4-2.6 1.6.3 1.2H12.6v1.6h-1.2v-1.6H9.8l.3-1.2-2.6-1.6 1.3-.4-.3-1.6 1.6 1-.6-2.6 1.5.6z" fill="#d80621" /></> },
};

function svgText(node: ReactNode): string {
  if (Array.isArray(node)) return node.map(svgText).join('');
  if (!isValidElement<Record<string, unknown> & { children?: ReactNode }>(node)) return '';
  const { children, ...attributes } = node.props;
  if (typeof node.type !== 'string') return svgText(children);
  return `<${node.type}${Object.entries(attributes).map(([key, value]) => ` ${key}="${String(value)}"`).join('')}/>`;
}

/** A flag as an image, for the table: Pixi draws the players' names itself. */
// eslint-disable-next-line react-refresh/only-export-components -- shared with the table.
export function flagImage(code?: string | null): { name: string; url: string } | undefined {
  const flag = code ? FLAGS[code.toLowerCase()] : undefined;
  return flag && { name: flag.name, url: `data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" width="24" height="16" viewBox="0 0 24 16">${svgText(flag.draw)}</svg>`)}` };
}

/** A small country flag, for fun; nothing for a country it cannot draw. */
export function CountryFlag({ code, language }: { code?: string; language?: string }) {
  const flag = code ? FLAGS[code.toLowerCase()] : undefined;
  if (!flag) return null;
  return <svg className="country-flag" width="18" height="12" viewBox="0 0 24 16" role="img" aria-label={flag.name}><title>{language ? `${flag.name} · ${language}` : flag.name}</title>{flag.draw}</svg>;
}

/** A competition entrant as the app shows it: portrait, name and flag. Without a persona (a
 * human, an older competition), just the name. A line never breaks between a quote mark and the nickname. */
export function EntrantBadge({ name, persona, size = 28, children }: { name: string; persona?: Persona | null; size?: number; children?: ReactNode }) {
  if (!persona || typeof persona.portrait !== 'number') return <>{name}{children}</>;
  return <span className="entrant-badge">
    <PlayerPortrait seed={persona.portrait} size={size} title={`Portrait of ${name}`} />
    <span className="entrant-badge-text"><span className="entrant-badge-name"><span className="entrant-badge-label">{name.replace('« ', '«\u00a0').replace(' »', '\u00a0»')}</span><CountryFlag code={persona.country} language={persona.language} /></span>{children}</span>
  </span>;
}

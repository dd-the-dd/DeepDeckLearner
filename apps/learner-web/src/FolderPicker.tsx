import { useEffect, useRef, useState } from 'react';
import type { FolderListing } from './api';
import AsyncActionButton from './AsyncActionButton';
import EmptyState from './EmptyState';
import Notice from './Notice';

/** The packaged Player app (pywebview) exposes the system's folder dialog to the page. */
type NativeBridge = { pywebview?: { api?: { choose_folder?: () => Promise<string | null> } } };

/** The system folder dialog when the page runs inside the packaged Player app, else null. */
export function nativeFolderChooser(): (() => Promise<string | null>) | null {
  const chooser = (window as unknown as NativeBridge).pywebview?.api?.choose_folder;
  return typeof chooser === 'function' ? () => chooser() : null;
}

/** "D:\a\b" → D:\, D:\a, D:\a\b; "/home/me" → /, /home, /home/me. */
export function folderCrumbs(path: string): Array<{ name: string; path: string }> {
  const separator = path.includes('\\') ? '\\' : '/';
  const parts = path.split(/[\\/]/).filter(Boolean);
  const unix = path.startsWith('/');
  const crumbs = unix ? [{ name: '/', path: '/' }] : [];
  let current = unix ? '/' : '';
  parts.forEach((part, index) => {
    if (!unix && index === 0) current = `${part}${separator}`;
    else current = current.endsWith(separator) ? `${current}${part}` : `${current}${separator}${part}`;
    crumbs.push({ name: part, path: current });
  });
  return crumbs;
}

function countText(count: number | null, countLabel: (count: number) => string): string {
  return count === null ? 'cannot be read' : countLabel(count);
}

/** A modal that walks the computer's folders through the Learner server (a browser cannot
 * give a page an absolute path): Up, breadcrumbs, open a folder, "Use this folder". */
export function FolderBrowserDialog({ title, start, browse, countLabel, onChoose, onClose }: {
  title: string;
  start?: string | null;
  browse: (path?: string | null) => Promise<FolderListing>;
  countLabel: (count: number) => string;
  onChoose: (path: string) => void | Promise<void>;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [listing, setListing] = useState<FolderListing | null>(null);
  const [error, setError] = useState('');
  const [choosing, setChoosing] = useState(false);
  useEffect(() => { dialog.current?.showModal?.(); }, []);

  async function open(path?: string | null) {
    setError('');
    try { setListing(await browse(path)); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'This folder cannot be opened.'); }
  }
  useEffect(() => {
    // An unreadable starting folder falls back to the starting places.
    void browse(start).then(setListing, () => open(null));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function choose() {
    if (!listing?.path) return;
    setChoosing(true); setError('');
    try { await onChoose(listing.path); }
    catch (reason) { setError(reason instanceof Error ? reason.message : 'This folder could not be used.'); }
    finally { setChoosing(false); }
  }

  const here = listing?.path;
  return <dialog ref={dialog} className="folder-picker-dialog" aria-label={title} onCancel={event => { event.preventDefault(); onClose(); }}>
    <header><h2>{title}</h2><button type="button" onClick={onClose} aria-label="Close">×</button></header>
    <nav className="folder-crumbs" aria-label="Folder path">
      <button type="button" onClick={() => void open(null)}>This computer</button>
      {here && folderCrumbs(here).map(crumb => <span key={crumb.path}>› <button type="button" onClick={() => void open(crumb.path)} aria-current={crumb.path === here ? 'location' : undefined}>{crumb.name}</button></span>)}
    </nav>
    <div className="folder-picker-toolbar">
      <button type="button" disabled={!here} onClick={() => void open(listing?.parent || null)}>↑ Up</button>
      {here && listing && <span role="status">{countText(listing.positions, countLabel)} here</span>}
    </div>
    {error && <Notice tone="error">{error}</Notice>}
    {!listing ? <p role="status">Reading folders…</p> : !listing.folders.length
      ? <EmptyState title="No subfolder">{here ? 'Use this folder, or go up.' : 'No folder can be read.'}</EmptyState>
      : <ul className="folder-list" aria-label="Folders">{listing.folders.map(folder => <li key={folder.path}>
        <button type="button" onClick={() => void open(folder.path)}><span aria-hidden="true">📁</span> <strong>{folder.name}</strong> <small>{countText(folder.positions, countLabel)}</small></button>
      </li>)}</ul>}
    <footer>
      <button type="button" onClick={onClose}>Cancel</button>
      <AsyncActionButton type="button" className="primary-action" loading={choosing} loadingLabel="Checking…" disabled={!here} onClick={() => void choose()}>Use this folder</AsyncActionButton>
    </footer>
  </dialog>;
}

/** The one way to choose a folder: the system dialog in the packaged Player app, else the
 * Learner's folder browser. Never a free-text path field. */
export default function FolderPicker({ label, value, title, browse, countLabel, onChoose }: {
  label: string;
  value: string | null;
  title: string;
  browse: (path?: string | null) => Promise<FolderListing>;
  countLabel: (count: number) => string;
  onChoose: (path: string) => void | Promise<void>;
}) {
  const [browsing, setBrowsing] = useState(false);
  const [error, setError] = useState('');
  async function start() {
    setError('');
    const native = nativeFolderChooser();
    if (!native) { setBrowsing(true); return; }
    try {
      const chosen = await native();
      if (chosen) await onChoose(chosen);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'This folder could not be used.');
    }
  }
  return <div className="folder-picker">
    <span>{label}</span>
    {value ? <code>{value}</code> : <em>No folder chosen</em>}
    <button type="button" onClick={() => void start()}>{value ? 'Change folder…' : 'Browse…'}</button>
    {error && <Notice tone="error">{error}</Notice>}
    {browsing && <FolderBrowserDialog title={title} start={value} browse={browse} countLabel={countLabel}
      onChoose={async path => { await onChoose(path); setBrowsing(false); }} onClose={() => setBrowsing(false)} />}
  </div>;
}

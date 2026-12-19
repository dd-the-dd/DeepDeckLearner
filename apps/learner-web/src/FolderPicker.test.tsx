import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, expect, test, vi } from 'vitest';
import type { FolderListing } from './api';
import FolderPicker, { folderCrumbs } from './FolderPicker';

beforeAll(() => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', { configurable: true, value: function (this: HTMLDialogElement) { this.open = true; } });
});
afterEach(() => { cleanup(); delete (window as unknown as { pywebview?: unknown }).pywebview; });

const listings: Record<string, FolderListing> = {
  '': { path: null, parent: null, positions: null, folders: [{ name: 'D:\\', path: 'D:\\', positions: 0 }] },
  'D:\\': { path: 'D:\\', parent: '', positions: 0, folders: [{ name: 'Studies', path: 'D:\\Studies', positions: 3 }, { name: 'Locked', path: 'D:\\Locked', positions: null }] },
  'D:\\Studies': { path: 'D:\\Studies', parent: 'D:\\', positions: 3, folders: [] },
};
const browse = vi.fn(async (path?: string | null) => listings[path ?? '']);
const countLabel = (count: number) => `${count} files`;

test('browses from the drives into a folder and uses it', async () => {
  const onChoose = vi.fn();
  render(<FolderPicker label="Folder" value={null} title="Choose a folder" browse={browse} countLabel={countLabel} onChoose={onChoose} />);
  expect(screen.getByText('No folder chosen')).toBeInTheDocument();
  expect(screen.queryByRole('textbox')).toBeNull(); // never a free-text path field
  fireEvent.click(screen.getByRole('button', { name: 'Browse…' }));
  fireEvent.click(await screen.findByRole('button', { name: /D:\\/ }));
  expect(await screen.findByText('cannot be read')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /Studies/ }));
  expect(await screen.findByText('3 files here')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Studies', current: 'location' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '↑ Up' }));
  expect(await screen.findByRole('button', { name: /Locked/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /Studies/ }));
  await screen.findByText('3 files here');
  fireEvent.click(screen.getByRole('button', { name: 'Use this folder' }));
  await waitFor(() => expect(onChoose).toHaveBeenCalledWith('D:\\Studies'));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
});

test('shows the server refusal and keeps the dialog open', async () => {
  const onChoose = vi.fn().mockRejectedValue(new Error('This folder does not exist.'));
  render(<FolderPicker label="Folder" value="D:\Studies" title="Choose a folder" browse={browse} countLabel={countLabel} onChoose={onChoose} />);
  fireEvent.click(screen.getByRole('button', { name: 'Change folder…' }));
  await screen.findByText('3 files here');
  fireEvent.click(screen.getByRole('button', { name: 'Use this folder' }));
  expect(await screen.findByText('This folder does not exist.')).toBeInTheDocument();
  expect(screen.getByRole('dialog')).toBeInTheDocument();
});

test('the packaged app uses the system folder dialog', async () => {
  const chooseFolder = vi.fn().mockResolvedValue('E:\\Picked');
  (window as unknown as { pywebview: unknown }).pywebview = { api: { choose_folder: chooseFolder } };
  const onChoose = vi.fn();
  browse.mockClear();
  render(<FolderPicker label="Folder" value={null} title="Choose a folder" browse={browse} countLabel={countLabel} onChoose={onChoose} />);
  fireEvent.click(screen.getByRole('button', { name: 'Browse…' }));
  await waitFor(() => expect(onChoose).toHaveBeenCalledWith('E:\\Picked'));
  expect(browse).not.toHaveBeenCalled();
});

test('breadcrumbs for Windows and Unix paths', () => {
  expect(folderCrumbs('D:\\a\\b').map(crumb => crumb.path)).toEqual(['D:\\', 'D:\\a', 'D:\\a\\b']);
  expect(folderCrumbs('/home/me').map(crumb => crumb.path)).toEqual(['/', '/home', '/home/me']);
});

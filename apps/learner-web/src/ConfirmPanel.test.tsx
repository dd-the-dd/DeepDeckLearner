import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import ConfirmPanel, { useConfirm } from './ConfirmPanel';

afterEach(cleanup);

test('the panel is a named alertdialog: Cancel first, then the named action, and its error', () => {
  const onConfirm = vi.fn(), onCancel = vi.fn();
  render(<ConfirmPanel title="Delete “Cup”?" confirmLabel="Delete permanently" error="Nothing was deleted." onConfirm={onConfirm} onCancel={onCancel}><p>This cannot be undone.</p></ConfirmPanel>);
  const panel = screen.getByRole('alertdialog', { name: 'Delete “Cup”?' });
  expect(panel).toHaveAccessibleDescription('This cannot be undone.');
  expect(screen.getAllByRole('button').map((button) => button.textContent)).toEqual(['Cancel', 'Delete permanently']);
  expect(screen.getByRole('button', { name: 'Delete permanently' })).toHaveClass('danger');
  expect(screen.getByRole('alert')).toHaveTextContent('Nothing was deleted.');
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' })); expect(onCancel).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole('button', { name: 'Delete permanently' })); expect(onConfirm).toHaveBeenCalledOnce();
});

test('useConfirm asks from a handler and resolves with the answer; a new question cancels the last', async () => {
  const answers: boolean[] = [];
  let ask!: ReturnType<typeof useConfirm>['ask'];
  function Host() { const confirm = useConfirm(); ask = confirm.ask; return <>{confirm.panel}</>; }
  render(<Host />);
  let first!: Promise<boolean>, second!: Promise<boolean>;
  act(() => { first = ask({ title: 'First?', confirmLabel: 'Yes' }); });
  act(() => { second = ask({ title: 'Second?', confirmLabel: 'Discard', danger: false }); });
  answers.push(await first);
  expect(screen.getByRole('alertdialog', { name: 'Second?' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Discard' })).toHaveClass('primary-action');
  fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
  answers.push(await second);
  expect(answers).toEqual([false, true]);
  expect(screen.queryByRole('alertdialog')).toBeNull();
});

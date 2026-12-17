import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { createRef } from 'react';
import { afterEach, expect, test, vi } from 'vitest';

import Notice from './Notice';

afterEach(cleanup);

test.each([
  ['error', 'alert', 'inline-error'],
  ['success', 'status', 'inline-success'],
  ['warn', 'status', 'inline-notice'],
] as const)('a %s notice is announced as %s and keeps the shared look', (tone, role, look) => {
  render(<Notice tone={tone}>Something happened.</Notice>);
  const notice = screen.getByRole(role);
  expect(notice).toHaveTextContent('Something happened.');
  expect(notice).toHaveClass('ui-notice', `ui-notice-${tone}`, look);
});

test('information is plain text, and a line inside a list can stay silent', () => {
  render(<><Notice>Tokens do not count.</Notice><Notice tone="error" as="small" role={false}>Last download failed.</Notice></>);
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  expect(screen.getByText('Tokens do not count.').tagName).toBe('P');
  expect(screen.getByText('Last download failed.').tagName).toBe('SMALL');
});

test.each([false, true])('a dismissible notice keeps its name and closes only on an explicit click (error=%s)', error => {
  const dismiss = vi.fn();
  render(<Notice tone={error ? 'error' : 'success'} label="League result" onDismiss={dismiss}>The controller result.</Notice>);
  expect(screen.getByRole(error ? 'alert' : 'status', { name: 'League result' })).toHaveTextContent('The controller result.');
  expect(dismiss).not.toHaveBeenCalled();
  const button = screen.getByRole('button', { name: 'Dismiss League result' });
  expect(button).toHaveAttribute('type', 'button');
  fireEvent.click(button);
  expect(dismiss).toHaveBeenCalledOnce();
});

test('a retry button sits inside the error and can be disabled while busy', () => {
  const retry = vi.fn();
  const { rerender } = render(<Notice tone="error" onRetry={retry} retryLabel="Retry loading">Could not load.</Notice>);
  const alert = screen.getByRole('alert');
  fireEvent.click(screen.getByRole('button', { name: 'Retry loading' }));
  expect(retry).toHaveBeenCalledOnce();
  expect(alert).toContainElement(screen.getByRole('button', { name: 'Retry loading' }));
  rerender(<Notice tone="error" onRetry={retry} retryLabel="Retry loading" retryDisabled>Could not load.</Notice>);
  expect(screen.getByRole('button', { name: 'Retry loading' })).toBeDisabled();
});

test('an error can take focus so a failed action is read out', () => {
  const ref = createRef<HTMLElement>();
  render(<Notice tone="error" ref={ref} tabIndex={-1}>Launch failed.</Notice>);
  ref.current?.focus();
  expect(screen.getByRole('alert')).toHaveFocus();
});

import '@testing-library/jest-dom/vitest';
import { afterEach } from 'vitest';

// The app keeps its screen in the URL: start every test from the home page.
afterEach(() => { window.history.replaceState(null, '', '/'); });

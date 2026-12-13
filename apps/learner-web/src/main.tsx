import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';

import App from './PlayerApp';
import AppErrorBoundary from './AppErrorBoundary';
import 'mana-font/css/mana.css';
import './styles.css';
import './player-app.css';
import { installFetchGuard, openLongLivedRequests } from './request-guard';
import { installStaleBuildRecovery } from './stale-build';
import { liveSocket } from './api';

// Before the first request: no fetch may hold a connection forever, and a
// rebuilt frontend must not leave this tab requesting chunks that are gone.
installFetchGuard();
installStaleBuildRecovery();
// Leaving the page ends every live subscription at once.
window.addEventListener('pagehide', () => liveSocket.close());
if (import.meta.env.DEV) {
  // Dev check: with the live socket up, the page holds no long-lived HTTP request.
  Object.assign(window, { __deepdeckConnections: () => ({ liveSocket: liveSocket.state, subscriptions: liveSocket.subscriptionCount, longLivedHttp: openLongLivedRequests() }) });
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <AppErrorBoundary><App /></AppErrorBoundary>
  </StrictMode>,
);

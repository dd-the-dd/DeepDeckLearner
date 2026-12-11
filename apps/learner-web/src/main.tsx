import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';

import App from './PlayerApp';
import AppErrorBoundary from './AppErrorBoundary';
import 'mana-font/css/mana.css';
import './styles.css';
import './player-app.css';
import { closeStreamsOnPageHide, installFetchGuard } from './request-guard';
import { installStaleBuildRecovery } from './stale-build';

// Before the first request: no fetch may hold a connection forever, and a
// rebuilt frontend must not leave this tab requesting chunks that are gone.
installFetchGuard();
closeStreamsOnPageHide();
installStaleBuildRecovery();

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <AppErrorBoundary><App /></AppErrorBoundary>
  </StrictMode>,
);

import { useEffect, useState } from 'react';
import { PanelSkeleton } from '@ux-kit/react';
import { api, SignInNeeded } from './api';
import type { AppConfig } from './api';
import { Shell } from './components/Shell';
import { useRoute } from './router';
import { Matters } from './screens/Matters';
import { MatterWorkspace } from './screens/MatterWorkspace';
import { SignIn } from './screens/SignIn';

export interface Me {
  email: string;
  shared: boolean;
}

export function App() {
  const route = useRoute();
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [needsSignIn, setNeedsSignIn] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    api.config().then(setConfig, (e: Error) => setError(e.message));
    api.whoami().then(setMe, (e: Error) => {
      if (e instanceof SignInNeeded) setNeedsSignIn(true);
      else setError(e.message);
    });
    const onSignIn = () => setNeedsSignIn(true);
    window.addEventListener('exhibit-dock:signin', onSignIn);
    return () => window.removeEventListener('exhibit-dock:signin', onSignIn);
  }, []);

  if (route.page === 'signin' || needsSignIn) {
    const next = route.page === 'signin' ? '/' : window.location.hash.replace(/^#/, '') || '/';
    return <SignIn reason={route.page === 'signin' ? route.reason : ''} next={next} />;
  }
  if (!me && !error) {
    return (
      <div className="ed-page" aria-busy="true">
        <span className="ux-sr-only">Loading</span>
        <div aria-hidden="true">
          <PanelSkeleton />
        </div>
      </div>
    );
  }
  if (route.page === 'matter') {
    return <MatterWorkspace key={route.matterId} route={route} config={config} configError={error} me={me} />;
  }
  return (
    <Shell me={me}>
      <Matters />
    </Shell>
  );
}

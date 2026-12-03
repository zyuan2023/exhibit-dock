import { useCallback, useEffect, useState } from 'react';
import { PanelSkeleton } from '@ux-kit/react';
import { api } from '../api';
import type { AppConfig, Matter } from '../api';
import { Shell } from '../components/Shell';
import { ErrorNote } from '../components/Page';
import type { Route } from '../router';
import type { Me } from '../App';
import { Activity } from './Activity';
import { BriefScreen } from './Brief';
import { ExportScreen } from './Export';
import { ProductionScreen } from './Production';
import { RedactScreen } from './Redact';
import { Review } from './Review';
import { SearchScreen } from './Search';
import { Sources } from './Sources';

type MatterRoute = Extract<Route, { page: 'matter' }>;

export function MatterWorkspace({
  route,
  config,
  configError,
  me,
}: {
  route: MatterRoute;
  config: AppConfig | null;
  configError: string;
  me: Me | null;
}) {
  const [matter, setMatter] = useState<Matter | null>(null);
  const [error, setError] = useState('');

  const reload = useCallback(() => {
    api.matter(route.matterId).then(setMatter, (e: Error) => setError(e.message));
  }, [route.matterId]);

  useEffect(reload, [reload]);

  let body;
  if (error) {
    body = <ErrorNote message={error} />;
  } else if (!matter) {
    body = (
      <div className="ed-page" aria-busy="true">
        <span className="ux-sr-only">Loading the matter</span>
        <div aria-hidden="true">
          <PanelSkeleton />
        </div>
      </div>
    );
  } else if (route.tab === 'brief') {
    body = <BriefScreen matter={matter} onSaved={setMatter} />;
  } else if (route.tab === 'sources') {
    body = <Sources matter={matter} config={config} configError={configError} connect={route.query.get('connect')} />;
  } else if (route.tab === 'review') {
    body = <Review matter={matter} />;
  } else if (route.tab === 'search') {
    body = <SearchScreen matter={matter} config={config} />;
  } else if (route.tab === 'export') {
    body = <ExportScreen matter={matter} />;
  } else if (route.tab === 'production') {
    body = <ProductionScreen matter={matter} />;
  } else if (route.tab === 'redact') {
    const docId = route.query.get('doc');
    body = docId ? (
      <RedactScreen key={docId} matter={matter} config={config} docId={docId} />
    ) : (
      <ErrorNote message="Choose a document to redact from Review." />
    );
  } else {
    body = <Activity matter={matter} />;
  }

  return (
    <Shell matterId={route.matterId} matterName={matter?.name} tab={route.tab} me={me}>
      {body}
    </Shell>
  );
}
